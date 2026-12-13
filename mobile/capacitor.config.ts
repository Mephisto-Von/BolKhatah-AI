import type { CapacitorConfig } from "@capacitor/cli";

/**
 * The Android and iOS apps load the static export of ../frontend.
 * Build it first with:  npm run build:web
 *
 * Point the app at a reachable backend before exporting. On a phone,
 * "127.0.0.1" is the phone itself, so set NEXT_PUBLIC_API_BASE in
 * frontend/.env.local to your LAN IP or your hosted API, for example:
 *   NEXT_PUBLIC_API_BASE=http://192.168.1.14:8000
 */
const config: CapacitorConfig = {
  appId: "pk.bolkhata.app",
  appName: "BolKhata",
  webDir: "../frontend/out",
  android: {
    allowMixedContent: true,
  },
  server: {
    androidScheme: "https",
  },
};

export default config;
