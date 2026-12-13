#!/usr/bin/env bash
# Builds BolKhata-debug.apk from mobile/android.
#
#   1. exports the web app (with this computer's LAN address baked in)
#   2. copies it into the Android project
#   3. runs Gradle while a watchdog watches the free space on C:
#
# The build is killed if free space drops below 1 GB. Exit codes:
#   0 = APK ready, 1 = something is missing or failed, 3 = stopped to protect the disk
#
# Usage:
#   bash tools/build-android-apk.sh
#   bash tools/build-android-apk.sh --self-test
#   MIN_FREE_KB=2097152 CHECK_EVERY=2 bash tools/build-android-apk.sh
set -euo pipefail

MIN_FREE_KB="${MIN_FREE_KB:-1048576}"   # 1 GB
CHECK_EVERY="${CHECK_EVERY:-4}"         # seconds between disk checks

die() { echo "ERROR: $*" >&2; exit 1; }

case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) ;;
  *) die "this script builds the APK on Windows (Git Bash). Use Android Studio elsewhere." ;;
esac

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLS="$(cygpath -u "${LOCALAPPDATA:-$HOME}/BolKhataBuild")"
SDK="$TOOLS/android-sdk"
ANDROID_DIR="$ROOT/mobile/android"
GRADLE_LOG="$TOOLS/gradle-build.log"

# ---------------------------------------------------------------- helpers
free_kb() { df -k /c | awk 'NR > 1 && $4 ~ /^[0-9]+$/ {print $4; exit}'; }
mb() { echo "$(( ${1:-0} / 1024 )) MB"; }

# Git Bash PID -> Windows PID (taskkill needs the Windows one).
windows_pid() { ps -W 2>/dev/null | awk -v p="${1:-}" '$1 == p {print $4; exit}'; }

kill_tree() {
  [ -n "${1:-}" ] || return 0
  # MSYS2_ARG_CONV_EXCL stops Git Bash from turning /F into a path.
  MSYS2_ARG_CONV_EXCL='*' taskkill /F /T /PID "$1" >/dev/null 2>&1 || true
}

# Watches the disk while Gradle runs. It already knows the PIDs, so it can never
# act before it has something to kill.
#   $1 = Windows PID (for taskkill), $2 = Git Bash PID (for the liveness check)
#   returns 0 = Gradle finished, 1 = build stopped, 2 = cannot read disk space
watchdog() {
  local win_pid="$1" bash_pid="$2" kb
  while kill -0 "$bash_pid" 2>/dev/null; do
    kb="$(free_kb)"
    [ -n "$kb" ] || { echo "ERROR: cannot read free disk space" >&2; return 2; }
    if [ "$kb" -lt "$MIN_FREE_KB" ]; then
      echo ""
      echo "STOP: only $(mb "$kb") free, under the $(mb "$MIN_FREE_KB") limit."
      if [ -n "$win_pid" ]; then kill_tree "$win_pid"; else kill "$bash_pid" 2>/dev/null || true; fi
      return 1
    fi
    sleep "$CHECK_EVERY"
  done
  return 0
}

# ---------------------------------------------------------------- self-test
if [ "${1:-}" = "--self-test" ]; then
  echo "[self-test] free now: $(mb "$(free_kb)")"
  MIN_FREE_KB=999999999   # above any real free space, so the guard must trip

  sleep 60 &
  DUMMY=$!
  DUMMY_WIN="$(windows_pid "$DUMMY")"
  [ -n "$DUMMY_WIN" ] || die "cannot read the Windows PID of the test process"

  if watchdog "$DUMMY_WIN" "$DUMMY"; then
    die "[self-test] FAIL: the guard did not stop the build"
  fi
  sleep 1
  if kill -0 "$DUMMY" 2>/dev/null; then
    kill "$DUMMY" 2>/dev/null || true
    die "[self-test] FAIL: the test process is still alive"
  fi
  echo "[self-test] PASS: guard stopped the process"

  MIN_FREE_KB=1   # never triggers
  sleep 1 &
  QUICK=$!
  if watchdog "$(windows_pid "$QUICK")" "$QUICK"; then
    echo "[self-test] PASS: guard stays quiet when the build ends by itself"
  else
    die "[self-test] FAIL: guard stopped a build that should have finished"
  fi
  exit 0
fi

# ------------------------------------------------------------- pre-flight
JAVA_HOME="$(ls -d "$TOOLS"/jdk-21.* 2>/dev/null | head -1 || true)"
[ -x "${JAVA_HOME:-/nonexistent}/bin/java" ] \
  || die "JDK 21 not found. Run: bash tools/install-android-toolchain.sh"
[ -d "$SDK/platforms/android-36" ] && [ -d "$SDK/build-tools" ] \
  || die "Android SDK packages missing. Run: bash tools/install-android-toolchain.sh"
[ -f "$ANDROID_DIR/gradle/wrapper/gradle-wrapper.jar" ] \
  || die "Gradle wrapper missing. Run: cd mobile && npx cap add android"
[ -x "$ROOT/mobile/node_modules/.bin/cap" ] \
  || die "mobile packages missing. Run: cd mobile && npm install"
command -v node >/dev/null || die "node not found. Install Node.js 18+."

export JAVA_HOME ANDROID_HOME="$SDK" ANDROID_SDK_ROOT="$SDK"
echo "[jdk] $JAVA_HOME"
echo "[space] $(mb "$(free_kb)") free, limit $(mb "$MIN_FREE_KB")"
[ "$(free_kb)" -ge "$MIN_FREE_KB" ] \
  || die "only $(mb "$(free_kb)") free. Free some space before building."

# The phone cannot reach 127.0.0.1, so bake this computer's LAN address in.
LAN_IP="$(ipconfig 2>/dev/null | grep -m1 -a "IPv4" | awk -F': ' '{print $2}' | tr -d '\r ' || true)"
API_BASE="${BOLKHATA_API_BASE:-http://${LAN_IP:-127.0.0.1}:8000}"
echo "[config] app will call $API_BASE"
[ -n "$LAN_IP" ] || echo "[config] no LAN address found, so the phone cannot reach this app"

# ------------------------------------------------------------ export + sync
cd "$ROOT/mobile"
NEXT_PUBLIC_API_BASE="$API_BASE" node scripts/build-web.mjs >/dev/null \
  || die "web export failed. Run: cd frontend && npm run build"
./node_modules/.bin/cap sync android > "$TOOLS/cap-sync.log" 2>&1 \
  || die "cap sync failed. See $TOOLS/cap-sync.log"
echo "[space] $(mb "$(free_kb)") free after export"

# ----------------------------------------------------------------- gradle
echo "[gradle] building, log: $GRADLE_LOG"
(
  cd "$ANDROID_DIR"
  exec "$JAVA_HOME/bin/java" -classpath "$ANDROID_DIR/gradle/wrapper/gradle-wrapper.jar" \
    org.gradle.wrapper.GradleWrapperMain assembleDebug --no-daemon --console=plain
) > "$GRADLE_LOG" 2>&1 &
RUNNER=$!

WIN_PID=""
for _ in 1 2 3 4 5 6 7 8; do
  WIN_PID="$(windows_pid "$RUNNER")"
  [ -n "$WIN_PID" ] && break
  sleep 0.25
done

watchdog "$WIN_PID" "$RUNNER" &
WATCHDOG=$!

if wait "$RUNNER"; then GRADLE_EXIT=0; else GRADLE_EXIT=$?; fi
if wait "$WATCHDOG"; then GUARD=0; else GUARD=$?; fi

if [ "$GUARD" = "1" ]; then
  echo "[cleanup] deleting build folders to get the space back"
  rm -rf "$ANDROID_DIR/build" "$ANDROID_DIR/app/build" "$ANDROID_DIR/.gradle"
  echo "Build stopped on purpose. Free space now: $(mb "$(free_kb)")"
  exit 3
fi
[ "$GRADLE_EXIT" = "0" ] || {
  echo "Gradle failed (exit $GRADLE_EXIT). Last 20 lines of $GRADLE_LOG:"
  tail -20 "$GRADLE_LOG" || true
  exit 1
}

# ------------------------------------------------------------------- apk
APK="$ANDROID_DIR/app/build/outputs/apk/debug/app-debug.apk"
[ -f "$APK" ] || die "Gradle finished but $APK is missing"
cp -f "$APK" "$ROOT/BolKhata-debug.apk"
echo
echo "APK ready: $ROOT/BolKhata-debug.apk"
echo "Size: $(( $(stat -c %s "$ROOT/BolKhata-debug.apk") / 1024 )) KB"
echo "Free space now: $(mb "$(free_kb)")"

# Check the port, not the page: a stale dev server can take 10s to answer.
if (exec 3<>/dev/tcp/127.0.0.1/3000) 2>/dev/null; then
  echo
  echo "Note: a server is running on port 3000. Restart it before you use the web"
  echo "      app again: the Next.js dev cache goes stale after a build."
fi
