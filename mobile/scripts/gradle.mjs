// Runs the Android Gradle wrapper with the OS-correct command.
// Usage: node scripts/gradle.mjs assembleDebug   |   node scripts/gradle.mjs bundleRelease
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const androidDir = path.resolve(here, "..", "android");
const wrapper = process.platform === "win32" ? "gradlew.bat" : "./gradlew";
const tasks = process.argv.slice(2);

if (tasks.length === 0) {
  console.error("Give a Gradle task, e.g. node scripts/gradle.mjs assembleDebug");
  process.exit(2);
}

const result = spawnSync(wrapper, tasks, {
  cwd: androidDir,
  stdio: "inherit",
  shell: process.platform === "win32",
});

process.exit(result.status ?? 1);
