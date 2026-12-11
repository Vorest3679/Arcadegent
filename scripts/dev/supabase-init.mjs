import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import {
  DATASET_MANIFEST_PATH,
  DEFAULT_DATASET_REL,
  ENV_PATH,
  IS_WINDOWS,
  REPO_ROOT,
  canRun,
  findPython,
  findSupabaseCli,
  isSupabaseLinked,
  mergedEnv,
  resolveRepoPath,
} from "./common.mjs";

function printUsage() {
  console.log(
    "Usage: pnpm run supabase:init [--local] [--start] [--data-only] [--dry-run] [--shops-path <path>]\n" +
      "\n" +
      "Modes:\n" +
      "  (default)      Push migrations to remote Supabase (SUPABASE_DB_URL or `supabase link`) and import dataset\n" +
      "  --local        Target a local Docker/Podman Supabase stack (reads local URL & service_role key automatically)\n" +
      "  --start        With --local: automatically run `supabase start` if the local stack is not running\n" +
      "  --data-only    Skip `supabase db push` and only import the local JSONL dataset via PostgREST (alias: --skip-push)\n" +
      "  --dry-run      Validate preflight, preview migrations/payloads, and verify row count without writing\n" +
      "  --shops-path   Custom local JSONL path (default: datasets/arcades/arcades.jsonl)",
  );
}

function parseArgs(argv) {
  const args = {
    dryRun: false,
    local: false,
    autoStart: false,
    dataOnly: false,
    shopsPath: DEFAULT_DATASET_REL,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token === "--") {
      continue;
    } else if (token === "--dry-run") {
      args.dryRun = true;
    } else if (token === "--local") {
      args.local = true;
    } else if (token === "--start") {
      args.autoStart = true;
    } else if (token === "--data-only" || token === "--skip-push") {
      args.dataOnly = true;
    } else if (token === "--shops-path" && i + 1 < argv.length) {
      args.shopsPath = argv[++i];
    } else if (token.startsWith("--shops-path=")) {
      args.shopsPath = token.slice("--shops-path=".length);
    } else if (token === "--help" || token === "-h") {
      printUsage();
      process.exit(0);
    } else {
      console.error(`[error] Unknown option: ${token}`);
      printUsage();
      process.exit(1);
    }
  }
  return args;
}

function readExpectedManifestRows(shopsPath) {
  if (!fs.existsSync(DATASET_MANIFEST_PATH)) return null;
  const resolvedShops = path.resolve(shopsPath);
  const resolvedDefault = path.resolve(REPO_ROOT, DEFAULT_DATASET_REL);
  if (resolvedShops !== resolvedDefault) return null;
  try {
    const manifest = JSON.parse(fs.readFileSync(DATASET_MANIFEST_PATH, "utf8"));
    const rows = manifest?.files?.["arcades.jsonl"]?.rows ?? manifest?.counts?.total;
    return typeof rows === "number" ? rows : null;
  } catch {
    return null;
  }
}

function parseEnvOutput(text) {
  const values = {};
  for (const line of String(text || "").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const eqIdx = trimmed.indexOf("=");
    if (eqIdx <= 0) continue;
    const key = trimmed.slice(0, eqIdx).trim();
    let val = trimmed.slice(eqIdx + 1).trim();
    if (
      (val.startsWith('"') && val.endsWith('"')) ||
      (val.startsWith("'") && val.endsWith("'"))
    ) {
      val = val.slice(1, -1);
    }
    values[key] = val;
  }
  return values;
}

function readLocalSupabaseStatus(supaCli) {
  const res = spawnSync(supaCli.cmd, ["status", "-o", "env"], {
    cwd: REPO_ROOT,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    shell: IS_WINDOWS && supaCli.cmd.endsWith(".cmd"),
  });
  if (res.error || res.status !== 0) {
    return null;
  }
  const parsed = parseEnvOutput(res.stdout);
  const apiUrl = parsed.API_URL || parsed.SUPABASE_URL || "";
  const serviceRoleKey = parsed.SERVICE_ROLE_KEY || parsed.SUPABASE_SERVICE_ROLE_KEY || parsed.SECRET_KEY || "";
  if (!apiUrl || !serviceRoleKey) {
    return null;
  }
  return { apiUrl, serviceRoleKey };
}

function hasContainerRuntime() {
  return (
    canRun(IS_WINDOWS ? "docker.exe" : "docker", ["--version"]) ||
    canRun(IS_WINDOWS ? "podman.exe" : "podman", ["--version"])
  );
}

function buildDbPushArgs(cliVersion, { local, dbUrl, dryRun }) {
  const args = ["db", "push"];
  if (local) {
    if (cliVersion.major < 3) {
      args.push("--local");
    }
    // CLI 3.x targets the local Supabase stack by default when --remote is omitted.
  } else if (cliVersion.major >= 3) {
    if (dbUrl) {
      args.push(`--remote=${dbUrl}`);
    } else {
      args.push("--remote");
    }
  } else {
    if (dbUrl) {
      args.push("--db-url", dbUrl);
    } else {
      args.push("--linked");
    }
  }
  if (dryRun) {
    args.push("--dry-run");
  }
  return args;
}

function runCapture(cmd, args, { env = process.env, streamOutput = true } = {}) {
  const res = spawnSync(cmd, args, {
    cwd: REPO_ROOT,
    env,
    encoding: "utf8",
    stdio: ["inherit", "pipe", "pipe"],
    shell: IS_WINDOWS && (cmd.endsWith(".cmd") || cmd.endsWith(".bat")),
  });
  if (streamOutput) {
    if (res.stdout) process.stdout.write(res.stdout);
    if (res.stderr) process.stderr.write(res.stderr);
  }
  return res;
}

async function querySupabaseShopCount(supabaseUrl, serviceRoleKey) {
  const baseUrl = supabaseUrl.replace(/\/+$/, "");
  const resp = await fetch(`${baseUrl}/rest/v1/arcade_shops?select=catalog_id`, {
    method: "GET",
    headers: {
      apikey: serviceRoleKey,
      Authorization: `Bearer ${serviceRoleKey}`,
      Prefer: "count=exact",
      Range: "0-0",
    },
    signal: AbortSignal.timeout(15_000),
  });
  if (!resp.ok) {
    throw new Error(`PostgREST count query failed with HTTP ${resp.status}`);
  }
  const contentRange = resp.headers.get("content-range") || "";
  const match = contentRange.match(/\/(\d+)$/);
  return match ? Number(match[1]) : null;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const env = mergedEnv(ENV_PATH);
  const shopsPath = resolveRepoPath(opts.shopsPath);

  const modeTags = [
    opts.local ? "local" : "remote",
    opts.dataOnly ? "data-only" : null,
    opts.dryRun ? "dry-run" : null,
  ].filter(Boolean);
  console.log(`=== Arcadegent Supabase Init (${modeTags.join(", ")}) ===\n`);

  // 1. Preflight checks
  const missing = [];
  const supaCli = findSupabaseCli();
  if ((!opts.dataOnly || opts.local) && !supaCli) {
    missing.push("Supabase CLI: run `pnpm install` (or `pnpm run bootstrap`) at repo root to install the pinned CLI.");
  }

  const py = findPython({ preferVenv: true });
  if (!py || py.tooOld) {
    missing.push("Python >= 3.11: run `pnpm run bootstrap` to create backend/.venv.");
  }

  if (!fs.existsSync(shopsPath)) {
    missing.push(`Dataset file not found: ${shopsPath}`);
  }

  const migrationsDir = path.join(REPO_ROOT, "supabase", "migrations");
  const migrationFiles = fs.existsSync(migrationsDir)
    ? fs.readdirSync(migrationsDir).filter((f) => f.endsWith(".sql")).sort()
    : [];
  if (!opts.dataOnly && migrationFiles.length === 0) {
    missing.push("No SQL migrations found under supabase/migrations/.");
  }

  let supabaseUrl = (env.SUPABASE_URL || "").trim();
  let serviceRoleKey = (env.SUPABASE_SERVICE_ROLE_KEY || "").trim();
  const dbUrl = (env.SUPABASE_DB_URL || "").trim();
  const linked = isSupabaseLinked();

  if (opts.local) {
    if (!hasContainerRuntime()) {
      missing.push(
        "Docker (or Podman) is required for `--local` mode. Install and start Docker Desktop / Podman, then retry.",
      );
    } else if (supaCli) {
      let localStatus = readLocalSupabaseStatus(supaCli);
      if (!localStatus && opts.autoStart && !opts.dryRun) {
        console.log("[info] Local Supabase stack is not running; starting via `supabase start`...");
        const startRes = spawnSync(supaCli.cmd, ["start"], {
          cwd: REPO_ROOT,
          env: { ...process.env, ...env },
          stdio: "inherit",
          shell: IS_WINDOWS && supaCli.cmd.endsWith(".cmd"),
        });
        if (startRes.error || startRes.status !== 0) {
          console.error(`[error] supabase start failed (exit ${startRes.status ?? 1}).`);
          process.exit(startRes.status ?? 1);
        }
        localStatus = readLocalSupabaseStatus(supaCli);
      }
      if (!localStatus) {
        missing.push(
          "Local Supabase stack is not running. Start it with `pnpm exec supabase start` " +
            "(or pass `--start` to `pnpm run supabase:init:local -- --start`).",
        );
      } else {
        supabaseUrl = localStatus.apiUrl;
        serviceRoleKey = localStatus.serviceRoleKey;
      }
    }
  } else {
    if (!supabaseUrl) {
      missing.push("SUPABASE_URL: set your Supabase project URL in .env (or use `--local` for local Docker Supabase).");
    }
    if (!serviceRoleKey) {
      missing.push(
        "SUPABASE_SERVICE_ROLE_KEY: set your Supabase service_role key in .env (or use `--local` for local Docker Supabase).",
      );
    }
    if (!opts.dataOnly && !dbUrl && !linked) {
      missing.push(
        "Database push target: set SUPABASE_DB_URL in .env, link a project via `pnpm exec supabase link --project-ref <ref>`, " +
          "or pass `--data-only` if you already applied SQL migrations manually.",
      );
    }
  }

  if (missing.length > 0) {
    console.error("[error] Supabase init preflight failed:\n");
    for (const item of missing) {
      console.error(`  - ${item}`);
    }
    console.error("\nFix the items above and rerun `pnpm run supabase:init`.");
    process.exit(1);
  }

  const expectedRows = readExpectedManifestRows(shopsPath);
  if (supaCli) {
    console.log(`[ok]   Supabase CLI ${supaCli.version.raw} (${supaCli.source})`);
  }
  if (!opts.dataOnly) {
    console.log(`[ok]   Migrations: ${migrationFiles.length} SQL files (requires postgis & pg_trgm extensions)`);
  }
  const targetLabel = opts.local
    ? `local Supabase (${supabaseUrl})`
    : opts.dataOnly
      ? "remote PostgREST (data-only, skipping db push)"
      : dbUrl
        ? "remote SUPABASE_DB_URL"
        : "linked remote Supabase project";
  console.log(`[ok]   Target: ${targetLabel}`);
  console.log(
    `[ok]   Dataset: ${path.relative(REPO_ROOT, shopsPath) || shopsPath}${expectedRows ? ` (manifest expects ${expectedRows} shops)` : ""}`,
  );

  // 2. Apply migrations via supabase db push (unless --data-only)
  const totalSteps = opts.dataOnly ? 1 : 2;
  let step = 1;
  if (!opts.dataOnly) {
    console.log(`\n--- Step ${step}/${totalSteps}: Pushing Supabase migrations${opts.dryRun ? " (dry-run)" : ""} ---`);
    const pushArgs = buildDbPushArgs(supaCli.version, {
      local: opts.local,
      dbUrl,
      dryRun: opts.dryRun,
    });
    const pushRes = spawnSync(supaCli.cmd, pushArgs, {
      cwd: REPO_ROOT,
      env: { ...process.env, ...env },
      stdio: "inherit",
      shell: IS_WINDOWS && supaCli.cmd.endsWith(".cmd"),
    });
    if (pushRes.error || pushRes.status !== 0) {
      console.error(`[error] supabase db push failed (exit ${pushRes.status ?? 1}).`);
      process.exit(pushRes.status ?? 1);
    }
    step += 1;
  }

  // 3. Import dataset via scripts.etl.sync_supabase
  console.log(`\n--- Step ${step}/${totalSteps}: Importing arcade dataset${opts.dryRun ? " (dry-run)" : ""} ---`);
  const syncArgs = [
    ...py.args,
    "-m",
    "scripts.etl.sync_supabase",
    "--merged",
    "--shops-path",
    shopsPath,
    "--skip-geo-cache",
  ];
  if (opts.dryRun) {
    syncArgs.push("--dry-run");
  }
  const syncEnv = {
    ...process.env,
    ...env,
    SUPABASE_URL: supabaseUrl,
    SUPABASE_SERVICE_ROLE_KEY: serviceRoleKey,
  };
  const syncRes = runCapture(py.cmd, syncArgs, { env: syncEnv });
  if (syncRes.error || syncRes.status !== 0) {
    console.error(`[error] sync_supabase failed (exit ${syncRes.status ?? 1}).`);
    process.exit(syncRes.status ?? 1);
  }

  // 4. Verify row count against manifest.json
  const match = (syncRes.stdout || "").match(/\bshops=(\d+)\b/);
  const syncedShops = match ? Number(match[1]) : null;
  if (expectedRows !== null && syncedShops !== null) {
    if (syncedShops !== expectedRows) {
      console.error(`[error] Synced shop count (${syncedShops}) does not match manifest.json (${expectedRows}).`);
      process.exit(1);
    }
    console.log(`[ok]   Verified payload shop count matches manifest.json: ${syncedShops}`);
  }

  if (!opts.dryRun) {
    try {
      const liveCount = await querySupabaseShopCount(supabaseUrl, serviceRoleKey);
      if (liveCount !== null) {
        console.log(`[ok]   Verified Supabase arcade_shops total rows: ${liveCount}`);
        if (expectedRows !== null && liveCount < expectedRows) {
          console.error(`[error] Supabase arcade_shops has ${liveCount} rows, expected at least ${expectedRows}.`);
          process.exit(1);
        }
      }
    } catch (err) {
      console.warn(`[warn] Could not verify live row count via PostgREST: ${err.message}`);
    }
  }

  console.log("\n=== Supabase Init Complete ===");
  if (opts.dryRun) {
    console.log("Dry-run succeeded. Remove `--dry-run` to apply migrations and import data.");
  } else if (opts.local) {
    console.log("Next step (manual — your .env was not modified automatically):");
    console.log("  1. Run `pnpm exec supabase status` to view your local API_URL, ANON_KEY, and SERVICE_ROLE_KEY");
    console.log("  2. Put them into .env and set:");
    console.log("       ARCADE_DATA_SOURCE=supabase");
    console.log("       SESSION_STORAGE=supabase");
  } else {
    console.log("Next step (manual — your .env was not modified automatically):");
    console.log("  In .env, set:");
    console.log("    ARCADE_DATA_SOURCE=supabase");
    console.log("    SUPABASE_ANON_KEY=<your-anon-key>   # if not already set");
    console.log("    SESSION_STORAGE=supabase            # optional, auto-enabled when service_role key is set");
  }
}

main();
