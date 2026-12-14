# Mobile builds: Android APK and iOS app

The phone apps are thin native shells (Capacitor) around the same Next.js app.
The shopkeeper gets an installed app with a real icon and microphone permission,
instead of a browser tab.

```
frontend/   the web app (unchanged, also still a PWA)
mobile/     Capacitor project
├── android/  Android Studio project  -> APK / AAB
├── ios/      Xcode project           -> IPA / TestFlight
└── scripts/  web export + gradle helpers
```

## 0. The phone needs a login

The API is locked. The app opens on a login screen: username and password of the
shop account (`python -m app.seed` creates it, values from `SHOP_USERNAME` /
`SHOP_PASSWORD` in `backend/.env`). The token is kept on the phone for 7 days
(`TOKEN_TTL_HOURS=168` by default), so the shopkeeper logs in about once a week.

## 1. Point the app at a reachable backend

On a phone, `127.0.0.1` means the phone itself. Set your computer's LAN IP or your
hosted API **before** building:

```bash
# frontend/.env.local
NEXT_PUBLIC_API_BASE=http://192.168.1.14:8000
```

For release, use an HTTPS URL (`https://api.yourshop.pk`). Plain `http://` works on
Android through `allowMixedContent`, and on iOS only for local networks
(`NSAllowsLocalNetworking` is already set in `ios/App/App/Info.plist`).

## 2. Install the mobile tooling

```bash
cd mobile
npm install
npm run sync      # exports frontend -> copies it into android/ and ios/
```

## 3. Android APK

Needs: **JDK 21** and the **Android SDK** (platform 36, build-tools 36). The easiest
way is to install Android Studio once, or use the command line tools:

```bash
# Android Studio: open mobile/android, then Run > Run 'app'
# or with the SDK on PATH:
cd mobile
npm run apk        # debug APK
npm run aab        # signed release bundle for Play Store
```

Output:

```
mobile/android/app/build/outputs/apk/debug/app-debug.apk
mobile/android/app/build/outputs/bundle/release/app-release.aab
```

Install the debug APK on a connected phone:

```bash
adb install -r mobile/android/app/build/outputs/apk/debug/app-debug.apk
```

### Release signing (GitHub Release builds)

`app/build.gradle` has a `release` signing config. It reads four environment
variables and nothing secret is in the repo (`.gitignore` drops `*.jks` and
`*.keystore`). The Release Android APK workflow fills the variables from GitHub
secrets and runs when you push a version tag.

Make the keystore **once**. Keep this file safe: Android only installs an update
to the app if the signature is the same.

```bash
cd mobile/android
keytool -genkeypair -v \
  -keystore bolkhata-release.jks -alias bolkhata \
  -keyalg RSA -keysize 2048 -validity 10000 \
  -storetype PKCS12
# It asks for a store password, a key password and your name/organisation.
```

Store the passwords in a password manager. Then make the base64 text for the secret:

```bash
# Git Bash on Windows:
base64 -w0 mobile/android/bolkhata-release.jks > keystore.b64
# macOS:
base64 -i mobile/android/bolkhata-release.jks -o keystore.b64
```

Add these four secrets in GitHub: **Settings > Secrets and variables > Actions >
New repository secret**.

| Secret | Value |
| --- | --- |
| `BOLKHATA_KEYSTORE_BASE64` | the whole text in `keystore.b64` (one long line) |
| `BOLKHATA_KEYSTORE_PASSWORD` | the store password you typed for `-keystore` |
| `BOLKHATA_KEY_ALIAS` | `bolkhata` (the `-alias` value, or whatever you chose) |
| `BOLKHATA_KEY_PASSWORD` | the key password (same as the store password for PKCS12) |

Then delete the local copies of the base64 file. Do not commit the keystore.

Test the signs locally before you push (same four variables):

```bash
export BOLKHATA_KEYSTORE_FILE="$PWD/mobile/android/bolkhata-release.jks"
export BOLKHATA_KEYSTORE_PASSWORD='your-store-password'
export BOLKHATA_KEY_ALIAS='bolkhata'
export BOLKHATA_KEY_PASSWORD='your-key-password'
cd mobile && npm run sync
cd android && ./gradlew assembleRelease
# -> app/build/outputs/apk/release/app-release.apk
```

The release build needs all four variables. If one is missing, Gradle stops with an
error instead of writing an unsigned APK. To publish, bump `versionCode` and
`versionName` in `app/build.gradle` and push a tag such as `v1.1.0`. The workflow
runs only on a version tag, and it attaches `BolKhata-release.apk` to the release.

## 4. iOS app

Needs: **macOS**, **Xcode 15+** and an Apple developer account for a device or
TestFlight build. There is no way to build an IPA on Windows or Linux.

```bash
cd mobile
npm run sync
npm run open:ios      # opens Xcode
```

In Xcode: select the `App` target → Signing & Capabilities → choose your team →
set the bundle identifier (`pk.bolkhata.app`) to one you own → Run on a device, or
Product → Archive → Distribute for TestFlight / App Store.

`Info.plist` already contains:

- `NSMicrophoneUsageDescription` (iOS shows this text when the app asks for the mic)
- `NSAllowsLocalNetworking` (so `http://192.168.x.x` works while testing)

Android already declares `android.permission.RECORD_AUDIO` in
`android/app/src/main/AndroidManifest.xml`.

## 5. After each web change

```bash
cd mobile && npm run sync
```

Then rebuild in Android Studio / Xcode. The web assets are copied, not linked.

## 6. What was built on this machine

Installed into `%LOCALAPPDATA%\BolKhataBuild` (no admin rights, safe to delete):

- **Temurin JDK 21** (`jdk-21.0.13.1+2`). Capacitor 9's Android library compiles with
  Java 21, so Java 17 fails with `invalid source release: 21`.
- **Android command-line SDK** with `platform-tools`, `platforms;android-36` and
  `build-tools;36.0.0`.

Built and checked:

- **`BolKhata-debug.apk`** — 10.3 MB (10,342,089 bytes), in the project root.
  Built from the current `main` (versionCode 2, versionName 1.1).
  `aapt` shows `package: pk.bolkhata.app`, minSdk 29, targetSdk 36 and
  `RECORD_AUDIO`. `apksigner verify` passes with the Android debug certificate, so
  the file installs on a phone (local development only).
- **`BolKhata-release.apk`** (from GitHub Releases) — about 8.5 MB (8,489,718 bytes).
  minSdk 29, targetSdk 36, signed with the release keystore. Install over the
  debug build or v1.0.0 to update. Needs the four GitHub secrets (see section 3).
- The APK calls `http://192.168.1.11:8000` (this computer's LAN address at build time).
- `mobile/ios/` is generated and configured, but an `.ipa` cannot be built on Windows.

Install it on a phone in the same Wi-Fi:

```bash
adb install -r BolKhata-debug.apk
# or copy the file to the phone and open it (allow "install unknown apps")
```

The phone can only reach the backend if the backend listens on the network. By
default it listens on `127.0.0.1` (this computer only). To let the phone in, start it
like this **and** allow it in the Windows firewall:

```bash
cd backend
.venv/Scripts/python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Only do that on a network you trust. For a real shop, host the API behind HTTPS and
rebuild with `BOLKHATA_API_BASE=https://api.example.pk npm run ...`.

Rebuild any time:

```bash
bash tools/install-android-toolchain.sh   # only if the tools are gone
bash tools/build-android-apk.sh           # writes BolKhata-debug.apk
bash tools/build-android-apk.sh --self-test   # check the disk guard only
```

### Disk guard during the build

The build starts a watchdog. Every 4 seconds it reads free space on `C:`. If free
space drops under 1 GB, it kills Gradle, deletes `android/build`, `android/app/build`
and `android/.gradle`, and stops with exit code 3. Change the limit or the interval:

```bash
MIN_FREE_KB=2097152 CHECK_EVERY=2 bash tools/build-android-apk.sh   # 2 GB, every 2s
```

The guard is checked with `--self-test`. It starts a dummy process, sets a limit
above the real free space and confirms that the guard kills that process. Then it
checks the other side: a build that ends by itself must not trip the guard.

Gradle runs as a plain Java process started by the script. The script passes Gradle's
Git Bash PID and Windows PID straight to the watchdog, so the watchdog can always kill
the whole tree with `taskkill /T`, and it exits as soon as Gradle exits.

The script checks the tools before it starts. If the JDK, the SDK packages, the Gradle
wrapper or `mobile/node_modules` are missing, it stops at once with the command that
fixes it, and exits with code 1.

After a build, restart `npm run dev` if it was running: Next.js keeps a dev cache
that goes stale after a production export. The build prints a reminder.

Space: the Gradle cache and build folders take about 1.5 GB. A normal build keeps
them, so the next build is fast. Delete `mobile/android/.gradle`,
`mobile/android/build`, `mobile/android/app/build` or the whole
`%LOCALAPPDATA%\BolKhataBuild` folder to get that space back (the next build
downloads it again). If the guard stops a build, it deletes the build folders itself.

### Letting the phone reach the backend (Windows firewall)

Windows blocks incoming connections by default. This PC already has an inbound
**Allow** rule for `python.exe` on the Private profile, but it points at the
uv-managed Python, not the Microsoft Store Python that the project venv uses.

So start the API with the script. It uses the uv Python and listens on all
interfaces, which the existing rule already allows:

```bash
bash tools/run-backend-lan.sh      # http://192.168.1.11:8000 for the phone
```

Check from the phone's browser: `http://192.168.1.11:8000/api/health` must show
`{"status":"ok"}`. The server must listen on `0.0.0.0`, not `127.0.0.1`.

If you prefer the venv Python, add a port rule once in an **Administrator**
PowerShell, then run `uvicorn app.main:app --host 0.0.0.0 --port 8000` as usual:

```powershell
netsh advfirewall firewall add rule name="BolKhata API 8000" dir=in action=allow protocol=TCP localport=8000 profile=private
```

Remove a rule with `netsh advfirewall firewall delete rule name="BolKhata API 8000"`.

Only do this on a network you trust, and never expose port 8000 to the internet.

CORS: the app runs in a WebView with the origin `https://localhost` (Android) or
`capacitor://localhost` (iOS). Both are in the default `CORS_ORIGINS`.

## 7. Keeping the native shell honest

- Bump `versionCode` / `versionName` in `android/app/build.gradle`, and
  `MARKETING_VERSION` / `CURRENT_PROJECT_VERSION` in Xcode, for every store upload.
- The app needs internet for voice and for the ledger. A queue for offline entries is
  not implemented yet; the UI tells the shopkeeper when the backend is unreachable.
