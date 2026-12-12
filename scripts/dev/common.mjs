import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { spawn, spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));

export const REPO_ROOT = path.resolve(__dirname, "..", "..");
export const BACKEND_DIR = path.join(REPO_ROOT, "backend");
export const WEB_DIR = path.join(REPO_ROOT, "apps", "web");
export const BACKEND_VENV_DIR = path.join(BACKEND_DIR, ".venv");
export const DEFAULT_DATASET_REL = path.join("datasets", "arcades", "arcades.jsonl");
export const DEFAULT_DATASET_PATH = path.join(REPO_ROOT, DEFAULT_DATASET_REL);
export const DATASET_MANIFEST_PATH = path.join(REPO_ROOT, "datasets", "arcades", "manifest.json");
export const ENV_PATH = path.join(REPO_ROOT, ".env");
export const BACKEND_ENV_EXAMPLE_PATH = path.join(BACKEND_DIR, ".env.example");
export const WEB_ENV_PATH = path.join(WEB_DIR, ".env.local");
export const WEB_ENV_EXAMPLE_PATH = path.join(WEB_DIR, ".env.example");
export const IS_WINDOWS = process.platform === "win32";

export function venvPythonPath() {
  return IS_WINDOWS
    ? path.join(BACKEND_VENV_DIR, "Scripts", "python.exe")
    : path.join(BACKEND_VENV_DIR, "bin", "python");
}

export function pnpmCommand() {
  return IS_WINDOWS ? "pnpm.cmd" : "pnpm";
}

export function localSupabaseBin() {
  const binName = IS_WINDOWS ? "supabase.cmd" : "supabase";
  return path.join(REPO_ROOT, "node_modules", ".bin", binName);
}

export function parseSemver(raw) {
  const match = String(raw || "").trim().match(/(\d+)\.(\d+)(?:\.(\d+))?/);
  if (!match) {
    return null;
  }
  return {
    major: Number(match[1]),
    minor: Number(match[2]),
    patch: Number(match[3] || 0),
    raw: match[0],
  };
}

export function isVersionAtLeast(ver, minMajor, minMinor = 0) {
  if (!ver) return false;
  if (ver.major !== minMajor) return ver.major > minMajor;
  return ver.minor >= minMinor;
}

export function probeCommand(cmd, args = ["--version"], opts = {}) {
  const res = spawnSync(cmd, args, {
    cwd: opts.cwd || REPO_ROOT,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
    shell: IS_WINDOWS && cmd.endsWith(".cmd"),
  });
  if (res.error || res.status !== 0) {
    return null;
  }
  return (res.stdout || res.stderr || "").trim();
}

export function canRun(cmd, args, opts = {}) {
  return probeCommand(cmd, args, opts) !== null;
}

export function probePython(cmd, prefixArgs = []) {
  const out = probeCommand(cmd, [
    ...prefixArgs,
    "-c",
    "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')",
  ]);
  if (!out) return null;
  const version = parseSemver(out);
  if (!version) return null;
  return { cmd, args: prefixArgs, version };
}

export function findPython({ preferVenv = true, minMajor = 3, minMinor = 11 } = {}) {
  const candidates = [];
  if (preferVenv && fs.existsSync(venvPythonPath())) {
    candidates.push([venvPythonPath(), []]);
  }
  if (IS_WINDOWS) {
    candidates.push(
      ["py", ["-3.14"]],
      ["py", ["-3.13"]],
      ["py", ["-3.12"]],
      ["py", ["-3.11"]],
      ["py", ["-3"]],
      ["python", []],
      ["python3", []],
    );
  } else {
    candidates.push(
      ["python3.14", []],
      ["python3.13", []],
      ["python3.12", []],
      ["python3.11", []],
      ["python3", []],
      ["python", []],
    );
  }

  let fallbackTooOld = null;
  for (const [cmd, prefixArgs] of candidates) {
    const info = probePython(cmd, prefixArgs);
    if (!info) continue;
    if (isVersionAtLeast(info.version, minMajor, minMinor)) {
      return { ...info, isVenv: cmd === venvPythonPath() };
    }
    if (!fallbackTooOld) {
      fallbackTooOld = info;
    }
  }
  return fallbackTooOld ? { ...fallbackTooOld, tooOld: true, isVenv: false } : null;
}

export function findUv() {
  const candidates = [
    IS_WINDOWS ? "uv.exe" : "uv",
    path.join(os.homedir(), ".local", "bin", IS_WINDOWS ? "uv.exe" : "uv"),
    path.join(os.homedir(), ".cargo", "bin", IS_WINDOWS ? "uv.exe" : "uv"),
  ];
  if (!IS_WINDOWS) {
    candidates.push("/opt/homebrew/bin/uv", "/usr/local/bin/uv");
  }
  for (const cmd of candidates) {
    if (cmd.includes(path.sep) && !fs.existsSync(cmd)) continue;
    const out = probeCommand(cmd, ["--version"]);
    if (out) {
      return { cmd, version: parseSemver(out) };
    }
  }
  return null;
}

export function findSupabaseCli() {
  const localBin = localSupabaseBin();
  if (fs.existsSync(localBin)) {
    const out = probeCommand(localBin, ["--version"]);
    const version = parseSemver(out);
    if (version) {
      return { cmd: localBin, version, source: "local" };
    }
  }
  const globalCmd = IS_WINDOWS ? "supabase.exe" : "supabase";
  const out = probeCommand(globalCmd, ["--version"]);
  const version = parseSemver(out);
  if (version) {
    return { cmd: globalCmd, version, source: "global" };
  }
  return null;
}

export function parseEnvFile(filePath) {
  const values = {};
  if (!fs.existsSync(filePath)) {
    return values;
  }
  const content = fs.readFileSync(filePath, "utf8");
  for (const line of content.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const eqIdx = trimmed.indexOf("=");
    if (eqIdx <= 0) continue;
    const key = trimmed.slice(0, eqIdx).trim();
    if (!key) continue;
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

export function mergedEnv(filePath = ENV_PATH) {
  const fromFile = parseEnvFile(filePath);
  const merged = { ...fromFile };
  for (const [key, value] of Object.entries(process.env)) {
    if (value !== undefined) {
      merged[key] = value;
    }
  }
  return merged;
}

export function runSyncOrExit(cmd, args, { cwd = REPO_ROOT, env = process.env, label = cmd } = {}) {
  const res = spawnSync(cmd, args, {
    cwd,
    env,
    stdio: "inherit",
    shell: IS_WINDOWS && (cmd.endsWith(".cmd") || cmd.endsWith(".bat")),
  });
  if (res.error) {
    console.error(`[error] Failed to run ${label}: ${res.error.message}`);
    process.exit(1);
  }
  if (res.status !== 0) {
    console.error(`[error] ${label} exited with code ${res.status}`);
    process.exit(res.status ?? 1);
  }
}

export function spawnPrefixed(cmd, args, { cwd = REPO_ROOT, env = process.env, prefix, colorCode } = {}) {
  const useColor = process.stdout.isTTY && colorCode;
  const tag = useColor ? `\x1b[${colorCode}m[${prefix}]\x1b[0m` : `[${prefix}]`;
  const child = spawn(cmd, args, {
    cwd,
    env,
    stdio: ["ignore", "pipe", "pipe"],
    shell: IS_WINDOWS && (cmd.endsWith(".cmd") || cmd.endsWith(".bat")),
  });

  const forward = (stream, target) => {
    let buffer = "";
    stream.on("data", (chunk) => {
      buffer += chunk.toString("utf8");
      const lines = buffer.split(/\r?\n/);
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        target.write(`${tag} ${line}\n`);
      }
    });
    stream.on("end", () => {
      if (buffer.length > 0) {
        target.write(`${tag} ${buffer}\n`);
        buffer = "";
      }
    });
  };

  forward(child.stdout, process.stdout);
  forward(child.stderr, process.stderr);
  return child;
}

export function isPortInUse(port, host = "127.0.0.1") {
  return new Promise((resolve) => {
    const socket = net.createConnection({ port, host });
    const done = (inUse) => {
      socket.destroy();
      resolve(inUse);
    };
    socket.setTimeout(500);
    socket.once("connect", () => done(true));
    socket.once("timeout", () => done(false));
    socket.once("error", () => done(false));
  });
}

export function resolveRepoPath(pathLike) {
  if (!pathLike) return DEFAULT_DATASET_PATH;
  return path.isAbsolute(pathLike) ? pathLike : path.resolve(REPO_ROOT, pathLike);
}

export function isSupabaseLinked() {
  const tempDir = path.join(REPO_ROOT, "supabase", ".temp");
  return (
    fs.existsSync(path.join(tempDir, "project-ref")) ||
    fs.existsSync(path.join(tempDir, "linked-project.json"))
  );
}
