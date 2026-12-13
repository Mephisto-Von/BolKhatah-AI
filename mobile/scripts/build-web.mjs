// Builds the frontend as a static export that Capacitor can bundle.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const frontendDir = path.resolve(here, "..", "..", "frontend");
const npmCmd = process.platform === "win32" ? "npm.cmd" : "npm";

console.log(`[build:web] building ${frontendDir} with BUILD_TARGET=native`);
const result = spawnSync(npmCmd, ["run", "build"], {
  cwd: frontendDir,
  env: { ...process.env, BUILD_TARGET: "native" },
  stdio: "inherit",
  shell: process.platform === "win32",
});

process.exit(result.status ?? 1);
