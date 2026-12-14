// Runs the Android Gradle wrapper with the OS-correct command.
// Usage: node scripts/gradle.mjs assembleDebug   |   node scripts/gradle.mjs bundleRelease
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const androidDir = path.resolve(here, "..", "android");
const isWindows = process.platform === "win32";
const tasks = process.argv.slice(2);

if (tasks.length === 0) {
  console.error("Give a Gradle task, e.g. node scripts/gradle.mjs assembleDebug");
  process.exit(2);
}

// On Windows a .bat file must run through cmd.exe, and the name needs a .\
// prefix. Git for Windows sets NoDefaultCurrentDirectoryInExePath=1, so cmd no
// longer looks in the working folder for a bare name, and npm run apk stopped
// with "'gradlew.bat' is not recognized".
const command = isWindows ? process.env.ComSpec || "cmd.exe" : "./gradlew";
const args = isWindows ? ["/c", ".\\gradlew.bat", ...tasks] : tasks;

const result = spawnSync(command, args, {
  cwd: androidDir,
  stdio: "inherit",
});

process.exit(result.status ?? 1);
