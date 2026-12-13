#!/usr/bin/env bash
# Installs JDK 17 + Android command-line SDK into a user folder (no admin rights).
# Stops at once if the C: drive has less than 1 GB free.
#
# Usage:  bash tools/install-android-toolchain.sh
# Then:   bash tools/build-android-apk.sh
set -euo pipefail

MIN_FREE_KB=1048576   # 1 GB

BUILD_ROOT_WIN="${LOCALAPPDATA:-$HOME}/BolKhataBuild"
if command -v cygpath >/dev/null 2>&1; then
  BUILD_ROOT="$(cygpath -u "$BUILD_ROOT_WIN")"
else
  BUILD_ROOT="$BUILD_ROOT_WIN"
fi
SDK_ROOT="$BUILD_ROOT/android-sdk"
DOWNLOADS="$BUILD_ROOT/downloads"

# Capacitor 9's Android library compiles with Java 21, so 21 is the default.
# Override with:  JDK_MAJOR=17 bash tools/install-android-toolchain.sh
JDK_MAJOR="${JDK_MAJOR:-21}"
JDK_URL="https://api.adoptium.net/v3/binary/latest/${JDK_MAJOR}/ga/windows/x64/jdk/hotspot/normal/eclipse"
CMDLINE_URL="https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip"

free_kb() { df -k /c | awk 'NR==2 {print $4}'; }

require_space() {
  local kb label="$1"
  kb="$(free_kb)"
  echo "[space] ${kb} KB free before ${label}"
  if [ "$kb" -lt "$MIN_FREE_KB" ]; then
    echo "STOP: less than 1 GB free (${kb} KB). Nothing else will be downloaded."
    exit 1
  fi
}

mkdir -p "$DOWNLOADS" "$SDK_ROOT"
echo "Install folder: $BUILD_ROOT"

# ---------------------------------------------------------------- JDK 17
if ls -d "$BUILD_ROOT"/jdk-${JDK_MAJOR}.* >/dev/null 2>&1; then
  echo "[jdk] JDK ${JDK_MAJOR} already installed"
else
  require_space "JDK download"
  echo "[jdk] downloading JDK ${JDK_MAJOR} (~190 MB)"
  curl -L --fail --retry 2 -sS -o "$DOWNLOADS/jdk${JDK_MAJOR}.zip" "$JDK_URL"
  require_space "JDK extract"
  unzip -q -o "$DOWNLOADS/jdk${JDK_MAJOR}.zip" -d "$BUILD_ROOT"
  rm -f "$DOWNLOADS/jdk${JDK_MAJOR}.zip"
fi
JDK_DIR="$(ls -d "$BUILD_ROOT"/jdk-${JDK_MAJOR}.* | head -1)"
echo "[jdk] $JDK_DIR"
"$JDK_DIR/bin/java" -version 2>&1 | head -1

# ------------------------------------------------------- Android cmdline tools
if [ -x "$SDK_ROOT/cmdline-tools/latest/bin/sdkmanager.bat" ]; then
  echo "[sdk] cmdline-tools already installed"
else
  require_space "cmdline-tools download"
  echo "[sdk] downloading cmdline-tools (~150 MB)"
  curl -L --fail --retry 2 -sS -o "$DOWNLOADS/cmdline-tools.zip" "$CMDLINE_URL"
  require_space "cmdline-tools extract"
  rm -rf "$DOWNLOADS/cmdline-unzip"
  unzip -q -o "$DOWNLOADS/cmdline-tools.zip" -d "$DOWNLOADS/cmdline-unzip"
  mkdir -p "$SDK_ROOT/cmdline-tools"
  rm -rf "$SDK_ROOT/cmdline-tools/latest"
  mv "$DOWNLOADS/cmdline-unzip/cmdline-tools" "$SDK_ROOT/cmdline-tools/latest"
  rm -rf "$DOWNLOADS/cmdline-tools.zip" "$DOWNLOADS/cmdline-unzip"
fi

# Accept licences, then install only what this project needs.
# The .bat shim breaks when the user path has spaces ("D E L L"), so call the
# sdkmanager Java class directly.
export JAVA_HOME="$JDK_DIR"
export ANDROID_HOME="$SDK_ROOT"
export ANDROID_SDK_ROOT="$SDK_ROOT"
SDKMANAGER=("$JDK_DIR/bin/java" -classpath "$SDK_ROOT/cmdline-tools/latest/lib/sdkmanager-classpath.jar" com.android.sdklib.tool.sdkmanager.SdkManagerCli)

require_space "SDK packages"
echo "[sdk] accepting licences"
yes | "${SDKMANAGER[@]}" --sdk_root="$SDK_ROOT" --licenses >/dev/null 2>&1 || true

echo "[sdk] installing platform-tools, platform 36, build-tools 36"
"${SDKMANAGER[@]}" --sdk_root="$SDK_ROOT" --install \
  "platform-tools" "platforms;android-36" "build-tools;36.0.0" 2>&1 | tail -4

echo
echo "Toolchain ready."
echo "JAVA_HOME=$JDK_DIR"
echo "ANDROID_HOME=$SDK_ROOT"
echo "Free space: $(free_kb) KB"
