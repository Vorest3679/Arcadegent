import fs from "node:fs";
import path from "node:path";
import {
  BACKEND_DIR,
  BACKEND_ENV_EXAMPLE_PATH,
  BACKEND_VENV_DIR,
  ENV_PATH,
  REPO_ROOT,
  WEB_DIR,
  canRun,
  findPython,
  findUv,
  isVersionAtLeast,
  localSupabaseBin,
  parseSemver,
  pnpmCommand,
  probeCommand,
  runSyncOrExit,
  venvPythonPath,
} from "./common.mjs";

function copyIfMissing(src, dst, label) {
  if (fs.existsSync(dst)) {
    console.log(`[skip] ${label} already exists (left untouched)`);
    return false;
  }
  fs.copyFileSync(src, dst);
  console.log(`[ok]   Created ${label} from ${path.relative(REPO_ROOT, src)}`);
  return true;
}

function main() {
  console.log("=== Arcadegent Bootstrap ===\n");

  // 1. Check Node & pnpm
  const nodeVer = parseSemver(process.versions.node);
  if (!isVersionAtLeast(nodeVer, 20, 0)) {
    console.error(`[error] Node.js >= 22 is recommended (>= 20 required); found ${process.versions.node}`);
    process.exit(1);
  }
  if (!isVersionAtLeast(nodeVer, 22, 0)) {
    console.warn(`[warn] Node.js ${process.versions.node} detected; Node.js >= 22 is recommended.`);
  } else {
    console.log(`[ok]   Node.js ${process.versions.node}`);
  }

  const pnpm = pnpmCommand();
  const pnpmOut = probeCommand(pnpm, ["--version"]);
  const pnpmVer = parseSemver(pnpmOut);
  if (!pnpmVer) {
    console.error("[error] pnpm not found in PATH. Install pnpm first: https://pnpm.io/installation");
    process.exit(1);
  }
  console.log(`[ok]   pnpm ${pnpmVer.raw}`);

  // 2. Check Python >= 3.11
  const py = findPython({ preferVenv: true });
  if (!py || py.tooOld) {
    const found = py ? py.version.raw : "none";
    console.error(`[error] Python >= 3.11 is required (found: ${found}). Install Python 3.11+ and retry.`);
    process.exit(1);
  }
  console.log(`[ok]   Python ${py.version.raw} (${py.cmd}${py.args.length ? " " + py.args.join(" ") : ""})`);

  // 3. Install root devDependencies (pinned Supabase CLI) if missing
  if (!fs.existsSync(localSupabaseBin())) {
    console.log("\n--- Installing root tooling (Supabase CLI) ---");
    const rootLock = path.join(REPO_ROOT, "pnpm-lock.yaml");
    const installArgs = fs.existsSync(rootLock) ? ["install", "--frozen-lockfile"] : ["install"];
    runSyncOrExit(pnpm, installArgs, { cwd: REPO_ROOT, label: "pnpm install (root)" });
  } else {
    console.log("[ok]   Root tooling already installed (node_modules/.bin/supabase)");
  }

  // 4. Create backend/.venv and install backend dependencies
  const uv = findUv();
  const vpy = venvPythonPath();
  if (!fs.existsSync(vpy)) {
    console.log("\n--- Creating backend/.venv ---");
    if (uv) {
      runSyncOrExit(uv.cmd, ["venv", BACKEND_VENV_DIR, "--python", py.cmd], {
        cwd: REPO_ROOT,
        label: "uv venv",
      });
    } else {
      runSyncOrExit(py.cmd, [...py.args, "-m", "venv", BACKEND_VENV_DIR], {
        cwd: REPO_ROOT,
        label: "python -m venv",
      });
    }
  } else {
    console.log("[ok]   backend/.venv already exists");
  }

  console.log("\n--- Installing backend dependencies ---");
  if (uv) {
    console.log(`[ok]   Using uv ${uv.version?.raw || ""} (${uv.cmd})`);
    runSyncOrExit(uv.cmd, ["pip", "install", "--python", vpy, "-e", "./backend[dev]"], {
      cwd: REPO_ROOT,
      label: "uv pip install",
    });
  } else {
    if (!canRun(vpy, ["-m", "pip", "--version"])) {
      console.log("[info] Bootstrapping pip inside backend/.venv via ensurepip...");
      runSyncOrExit(vpy, ["-m", "ensurepip", "--upgrade"], {
        cwd: REPO_ROOT,
        label: "python -m ensurepip",
      });
    }
    runSyncOrExit(vpy, ["-m", "pip", "install", "-e", "./backend[dev]"], {
      cwd: REPO_ROOT,
      label: "pip install -e ./backend[dev]",
    });
  }

  // 5. Install frontend dependencies in apps/web
  console.log("\n--- Installing frontend dependencies (apps/web) ---");
  runSyncOrExit(pnpm, ["install", "--frozen-lockfile"], {
    cwd: WEB_DIR,
    env: { ...process.env, CI: "true" },
    label: "pnpm install (apps/web)",
  });

  // 6. Generate root .env if missing (both backend and VITE_* can live in root .env)
  console.log("\n--- Preparing environment file ---");
  const createdRootEnv = copyIfMissing(BACKEND_ENV_EXAMPLE_PATH, ENV_PATH, ".env");

  console.log("\n=== Bootstrap Complete ===");
  if (createdRootEnv) {
    console.log("Next steps:");
    console.log("  1. (Recommended) Edit .env and set LLM_API_KEY (plus LLM_BASE_URL / LLM_MODEL if using DeepSeek)");
    console.log("  2. (Optional)    Edit .env to add AMap (AMAP_API_KEY + VITE_AMAP_WEB_KEY), TomTom, or Geoapify keys");
    console.log("  3. Start the full stack: pnpm dev");
    console.log("  4. Check environment diagnostics anytime: pnpm run doctor");
  } else {
    console.log("Run `pnpm dev` to start backend + frontend, or `pnpm run doctor` to verify configuration.");
  }
}

main();
