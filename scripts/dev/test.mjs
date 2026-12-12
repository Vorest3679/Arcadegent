import {
  REPO_ROOT,
  WEB_DIR,
  findPython,
  pnpmCommand,
  runSyncOrExit,
} from "./common.mjs";

function main() {
  const py = findPython({ preferVenv: true });
  if (!py || py.tooOld) {
    console.error("[error] Python >= 3.11 not found. Run `pnpm run bootstrap` first.");
    process.exit(1);
  }

  console.log("=== 1/2 Backend tests (pytest) ===\n");
  runSyncOrExit(py.cmd, [...py.args, "-m", "pytest", "-q"], {
    cwd: REPO_ROOT,
    label: "pytest",
  });

  console.log("\n=== 2/2 Frontend build (apps/web) ===\n");
  runSyncOrExit(pnpmCommand(), ["run", "build"], {
    cwd: WEB_DIR,
    label: "frontend build",
  });

  console.log("\n[ok] Backend tests and frontend build passed.");
  console.log("     To run Playwright E2E tests: pnpm --dir apps/web run test:e2e");
}

main();
