import fs from "node:fs";
import path from "node:path";
import {
  DATASET_MANIFEST_PATH,
  DEFAULT_DATASET_REL,
  ENV_PATH,
  REPO_ROOT,
  WEB_DIR,
  WEB_ENV_PATH,
  canRun,
  findPython,
  findSupabaseCli,
  isPortInUse,
  isSupabaseLinked,
  isVersionAtLeast,
  mergedEnv,
  parseEnvFile,
  parseSemver,
  pnpmCommand,
  probeCommand,
  resolveRepoPath,
} from "./common.mjs";

const failures = [];
const warnings = [];

function ok(label, detail) {
  console.log(`[OK]   ${label}: ${detail}`);
}

function warn(label, detail, hint) {
  warnings.push({ label, detail, hint });
  console.log(`[WARN] ${label}: ${detail}`);
  if (hint) console.log(`       -> ${hint}`);
}

function fail(label, detail, hint) {
  failures.push({ label, detail, hint });
  console.log(`[FAIL] ${label}: ${detail}`);
  if (hint) console.log(`       -> ${hint}`);
}

function isSet(value) {
  return Boolean(String(value || "").trim());
}

async function main() {
  console.log("=== Arcadegent Doctor ===\n");

  // 1. Tooling
  const nodeVer = parseSemver(process.versions.node);
  if (isVersionAtLeast(nodeVer, 22, 0)) {
    ok("Node.js", process.versions.node);
  } else if (isVersionAtLeast(nodeVer, 20, 0)) {
    warn("Node.js", process.versions.node, "Node.js >= 22 is recommended to match CI/Docker.");
  } else {
    fail("Node.js", process.versions.node, "Upgrade to Node.js >= 22.");
  }

  const pnpmVer = parseSemver(probeCommand(pnpmCommand(), ["--version"]));
  if (pnpmVer) {
    ok("pnpm", pnpmVer.raw);
  } else {
    fail("pnpm", "not found", "Install pnpm: https://pnpm.io/installation");
  }

  const py = findPython({ preferVenv: true });
  if (!py || py.tooOld) {
    fail("Python", py ? `${py.version.raw} (< 3.11)` : "not found", "Install Python >= 3.11 and run `pnpm run bootstrap`.");
  } else if (!py.isVenv) {
    warn("Python", `${py.version.raw} (${py.cmd}, no backend/.venv)`, "Run `pnpm run bootstrap` to create backend/.venv.");
  } else {
    const hasFastapi = canRun(py.cmd, ["-c", "import fastapi, uvicorn"]);
    if (hasFastapi) {
      ok("Python (.venv)", `${py.version.raw} (backend dependencies installed)`);
    } else {
      fail("Python (.venv)", `${py.version.raw} (backend dependencies missing)`, "Run `pnpm run bootstrap`.");
    }
  }

  if (fs.existsSync(path.join(WEB_DIR, "node_modules"))) {
    ok("Frontend deps", "apps/web/node_modules present");
  } else {
    fail("Frontend deps", "apps/web/node_modules missing", "Run `pnpm run bootstrap` or `pnpm --dir apps/web install`.");
  }

  const supaCli = findSupabaseCli();
  if (supaCli) {
    ok("Supabase CLI", `${supaCli.version.raw} (${supaCli.source})`);
  } else {
    warn("Supabase CLI", "not installed", "Run `pnpm run bootstrap` (or `pnpm install`) if you plan to use `pnpm run supabase:init`.");
  }

  // 2. Env files & data source
  console.log("");
  if (fs.existsSync(ENV_PATH)) {
    ok(".env", "present");
  } else {
    warn(".env", "missing (defaults will be used)", "Run `pnpm run bootstrap` or `cp backend/.env.example .env`.");
  }
  if (fs.existsSync(WEB_ENV_PATH)) {
    console.log("[INFO] apps/web/.env.local: present (optional frontend-only override)");
  }

  const env = mergedEnv(ENV_PATH);
  const webEnv = parseEnvFile(WEB_ENV_PATH);

  const dataSource = (env.ARCADE_DATA_SOURCE || "jsonl").trim().toLowerCase();
  const dataPathRaw = (env.ARCADE_DATA_JSONL || DEFAULT_DATASET_REL).trim() || DEFAULT_DATASET_REL;
  const dataPath = resolveRepoPath(dataPathRaw);
  if (dataSource === "jsonl") {
    if (fs.existsSync(dataPath)) {
      let manifestNote = "";
      if (path.resolve(dataPath) === path.resolve(REPO_ROOT, DEFAULT_DATASET_REL) && fs.existsSync(DATASET_MANIFEST_PATH)) {
        try {
          const manifest = JSON.parse(fs.readFileSync(DATASET_MANIFEST_PATH, "utf8"));
          const rows = manifest?.files?.["arcades.jsonl"]?.rows;
          if (rows) manifestNote = `, ${rows} shops in manifest`;
        } catch {}
      }
      const sizeMb = (fs.statSync(dataPath).size / (1024 * 1024)).toFixed(1);
      ok("Arcade data", `jsonl -> ${path.relative(REPO_ROOT, dataPath) || dataPath} (${sizeMb} MB${manifestNote})`);
    } else {
      fail("Arcade data", `jsonl file not found: ${dataPathRaw}`, `Set ARCADE_DATA_JSONL=${DEFAULT_DATASET_REL} or ARCADE_DATA_SOURCE=supabase.`);
    }
  } else if (dataSource === "supabase") {
    const hasKey = isSet(env.SUPABASE_ANON_KEY) || isSet(env.SUPABASE_SERVICE_ROLE_KEY);
    if (isSet(env.SUPABASE_URL) && hasKey) {
      ok("Arcade data", "supabase (credentials configured)");
    } else {
      fail("Arcade data", "ARCADE_DATA_SOURCE=supabase but SUPABASE_URL or key is missing", "Set SUPABASE_URL and SUPABASE_ANON_KEY (or SUPABASE_SERVICE_ROLE_KEY) in .env.");
    }
  } else {
    fail("Arcade data", `invalid ARCADE_DATA_SOURCE=${dataSource}`, "Use `jsonl` or `supabase`.");
  }

  // 3. Session storage
  const sessionMode = (env.SESSION_STORAGE || "auto").trim().toLowerCase();
  const hasSupaSession = isSet(env.SUPABASE_URL) && isSet(env.SUPABASE_SERVICE_ROLE_KEY);
  if (sessionMode === "memory") {
    warn("Session storage", "memory (ephemeral — sessions lost on restart)", "Set SUPABASE_URL + SUPABASE_SERVICE_ROLE_KEY and SESSION_STORAGE=supabase for persistence.");
  } else if (sessionMode === "supabase") {
    if (hasSupaSession) {
      ok("Session storage", "supabase (persistent)");
    } else {
      fail("Session storage", "SESSION_STORAGE=supabase but SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY is missing", "Configure Supabase credentials or switch to SESSION_STORAGE=memory.");
    }
  } else if (sessionMode === "auto") {
    if (hasSupaSession) {
      ok("Session storage", "auto -> supabase (persistent)");
    } else {
      warn("Session storage", "auto -> memory (ephemeral — sessions lost on restart)", "Normal for quickstart; configure Supabase later if you want persistent server sessions.");
    }
  } else {
    fail("Session storage", `invalid SESSION_STORAGE=${sessionMode}`, "Use `auto`, `memory`, or `supabase`.");
  }

  // 4. API Keys (presence only; never print values)
  console.log("");
  const llmBase = env.LLM_BASE_URL || "https://api.deepseek.com";
  const llmModel = env.LLM_MODEL || "deepseek-flash";
  if (isSet(env.LLM_API_KEY)) {
    ok("LLM_API_KEY", `set (model=${llmModel}, base_url=${llmBase})`);
  } else {
    warn("LLM_API_KEY", "not set (arcade explorer works, AI chat cannot call a model)", "Set LLM_API_KEY in .env (e.g. DeepSeek or OpenAI-compatible API).");
  }

  if (isSet(env.AMAP_API_KEY)) {
    ok("AMAP_API_KEY", "set (mainland China routing & geocoding)");
  } else {
    warn("AMAP_API_KEY", "not set (optional; mainland China routing/geocoding disabled)");
  }

  if (isSet(webEnv.VITE_AMAP_WEB_KEY) || isSet(env.VITE_AMAP_WEB_KEY)) {
    const source = isSet(webEnv.VITE_AMAP_WEB_KEY) ? "apps/web/.env.local" : ".env";
    ok("VITE_AMAP_WEB_KEY", `set via ${source} (embedded mainland AMap in web UI)`);
  } else {
    warn("VITE_AMAP_WEB_KEY", "not set (optional; mainland map falls back to list + AMap link)");
  }

  const globalKeys = [
    isSet(env.TOMTOM_API_KEY) ? "TOMTOM_API_KEY" : null,
    isSet(env.GEOAPIFY_API_KEY) ? "GEOAPIFY_API_KEY" : null,
  ].filter(Boolean);
  if (globalKeys.length > 0) {
    ok("Global map keys", `${globalKeys.join(", ")} set`);
  } else {
    console.log("[INFO] Global map keys: not set (optional; needed only for overseas routing/geocoding)");
  }

  const supaStatus = [
    `SUPABASE_URL=${isSet(env.SUPABASE_URL) ? "set" : "missing"}`,
    `ANON_KEY=${isSet(env.SUPABASE_ANON_KEY) ? "set" : "missing"}`,
    `SERVICE_ROLE_KEY=${isSet(env.SUPABASE_SERVICE_ROLE_KEY) ? "set" : "missing"}`,
    `DB_LINK=${isSet(env.SUPABASE_DB_URL) ? "db_url" : isSupabaseLinked() ? "linked" : "none"}`,
  ].join(", ");
  console.log(`[INFO] Supabase: ${supaStatus}`);

  // 5. Ports & /health
  console.log("");
  const port = Number(env.PORT || 8000);
  const backendInUse = await isPortInUse(port);
  const webInUse = await isPortInUse(5173);

  if (backendInUse) {
    try {
      const headers = env.INTERNAL_HEALTH_TOKEN
        ? { Authorization: `Bearer ${env.INTERNAL_HEALTH_TOKEN}` }
        : undefined;
      let resp = await fetch(`http://127.0.0.1:${port}/internal/health`, {
        headers,
        signal: AbortSignal.timeout(2000),
      });
      if (!resp.ok) {
        resp = await fetch(`http://127.0.0.1:${port}/health`, { signal: AbortSignal.timeout(2000) });
      }
      if (resp.ok) {
        const health = await resp.json();
        const details = health?.store
          ? ` (store=${health?.store?.backend}:${health?.store?.loaded_rows ?? "?"}, sessions=${health?.session_store?.backend ?? "?"})`
          : "";
        ok(`Backend :${port}`, `running & healthy${details}`);
      } else {
        warn(`Backend :${port}`, `port in use, /health returned HTTP ${resp.status}`);
      }
    } catch {
      warn(`Backend :${port}`, "port is in use by another process (not responding to /health)");
    }
  } else {
    console.log(`[INFO] Port ${port}: available (backend not running)`);
  }

  if (webInUse) {
    ok("Frontend :5173", "listening");
  } else {
    console.log("[INFO] Port 5173: available (frontend not running)");
  }

  console.log(`\nSummary: ${failures.length} error(s), ${warnings.length} warning(s).`);
  if (failures.length > 0) {
    process.exit(1);
  }
}

main();
