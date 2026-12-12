import fs from "node:fs";
import path from "node:path";
import {
  BACKEND_DIR,
  ENV_PATH,
  WEB_DIR,
  WEB_ENV_PATH,
  canRun,
  findPython,
  mergedEnv,
  parseEnvFile,
  pnpmCommand,
  spawnPrefixed,
} from "./common.mjs";

const HEALTH_POLL_INTERVAL_MS = 500;
const HEALTH_WAIT_TIMEOUT_MS = 60_000;

async function waitForHealth(healthUrl, signal) {
  const deadline = Date.now() + HEALTH_WAIT_TIMEOUT_MS;
  while (Date.now() < deadline && !signal.aborted) {
    try {
      const resp = await fetch(healthUrl, { signal: AbortSignal.timeout(1500) });
      if (resp.ok) {
        return await resp.json();
      }
    } catch {
      // Backend still starting.
    }
    await new Promise((resolve) => setTimeout(resolve, HEALTH_POLL_INTERVAL_MS));
  }
  return null;
}

function terminateChild(child) {
  if (!child || child.exitCode !== null || child.killed) return;
  try {
    child.kill("SIGTERM");
  } catch {
    // Ignore if already gone.
  }
}

async function main() {
  const py = findPython({ preferVenv: true });
  if (!py || py.tooOld) {
    console.error("[error] Python >= 3.11 not found. Run `pnpm run bootstrap` first.");
    process.exit(1);
  }
  if (!canRun(py.cmd, [...py.args, "-c", "import uvicorn"])) {
    console.error("[error] Backend dependencies are not installed. Run `pnpm run bootstrap` first.");
    process.exit(1);
  }
  if (!fs.existsSync(path.join(WEB_DIR, "node_modules"))) {
    console.error("[error] Frontend dependencies are not installed. Run `pnpm run bootstrap` first.");
    process.exit(1);
  }

  const env = mergedEnv();
  const host = env.HOST || "0.0.0.0";
  const port = Number(env.PORT || 8000);
  const probeHost = host === "0.0.0.0" || host === "::" ? "127.0.0.1" : host;
  const healthUrl = `http://${probeHost}:${port}/health`;

  console.log(`[dev] Starting backend (${py.cmd}) on port ${port} and web (Vite) on port 5173...`);

  const backend = spawnPrefixed(
    py.cmd,
    [...py.args, "-m", "uvicorn", "app.main:app", "--reload", "--host", host, "--port", String(port), "--access-log"],
    { cwd: BACKEND_DIR, prefix: "backend", colorCode: "36" },
  );

  // Forward only VITE_* variables from root .env to Vite when not overridden by
  // shell env or apps/web/.env.local; never expose backend secrets to Vite.
  const rootEnvFile = parseEnvFile(ENV_PATH);
  const webLocalEnv = parseEnvFile(WEB_ENV_PATH);
  const webEnv = { ...process.env, BACKEND_PROXY_TARGET: `http://${probeHost}:${port}` };
  for (const [key, value] of Object.entries(rootEnvFile)) {
    if (!key.startsWith("VITE_")) continue;
    if (process.env[key] !== undefined) continue;
    if (webLocalEnv[key] !== undefined && String(webLocalEnv[key]).trim() !== "") continue;
    if (String(value).trim() !== "") {
      webEnv[key] = value;
    }
  }

  const web = spawnPrefixed(pnpmCommand(), ["run", "dev"], {
    cwd: WEB_DIR,
    env: webEnv,
    prefix: "web",
    colorCode: "35",
  });

  const abortController = new AbortController();
  let shuttingDown = false;

  const shutdown = (exitCode = 0) => {
    if (shuttingDown) return;
    shuttingDown = true;
    abortController.abort();
    terminateChild(backend);
    terminateChild(web);
    setTimeout(() => {
      if (backend.exitCode === null) {
        try { backend.kill("SIGKILL"); } catch {}
      }
      if (web.exitCode === null) {
        try { web.kill("SIGKILL"); } catch {}
      }
      process.exit(exitCode);
    }, 3000).unref();
  };

  process.on("SIGINT", () => {
    console.log("\n[dev] Stopping backend and frontend...");
    shutdown(0);
  });
  process.on("SIGTERM", () => {
    console.log("\n[dev] Received SIGTERM, stopping backend and frontend...");
    shutdown(0);
  });

  const onChildExit = (name) => (code, sig) => {
    if (shuttingDown) {
      if (backend.exitCode !== null && web.exitCode !== null) {
        process.exit(0);
      }
      return;
    }
    const reason = sig ? `signal ${sig}` : `code ${code ?? 1}`;
    console.error(`[dev] ${name} exited unexpectedly (${reason}); stopping all processes.`);
    shutdown(code && code !== 0 ? code : 1);
  };

  backend.on("exit", onChildExit("backend"));
  web.on("exit", onChildExit("web"));

  const health = await waitForHealth(healthUrl, abortController.signal);
  if (shuttingDown) return;

  if (health) {
    console.log("\n=== Arcadegent is ready ===");
    console.log("  Chat UI:         http://localhost:5173");
    console.log("  Arcade Explorer: http://localhost:5173/arcades");
    console.log(`  Backend Health:  http://localhost:${port}/health`);
    console.log(`  Backend Swagger: http://localhost:${port}/docs`);
    const storeRows = health?.store?.loaded_rows;
    if (typeof storeRows === "number") {
      console.log(`  Arcade Data:     ${health.store.backend} (${storeRows} shops loaded)`);
    }
    if (health?.session_store?.ephemeral) {
      console.log("  Session Storage: memory (ephemeral — sessions are cleared when backend restarts)");
    } else if (health?.session_store?.backend) {
      console.log(`  Session Storage: ${health.session_store.backend}`);
    }
    console.log("  Press Ctrl+C to stop both services.\n");
  } else {
    console.warn(`[dev] Backend did not respond at ${healthUrl} within ${HEALTH_WAIT_TIMEOUT_MS / 1000}s; check [backend] logs above.`);
  }
}

main();
