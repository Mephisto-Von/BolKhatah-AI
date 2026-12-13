/** @type {import('next').NextConfig} */
const isNative = process.env.BUILD_TARGET === "native";

const nextConfig = {
  reactStrictMode: true,
  // `npm run build` -> normal PWA (needs `npm start`).
  // `BUILD_TARGET=native npm run build` -> static `out/` folder that Capacitor
  // bundles into the Android / iOS app (no server needed inside the app).
  ...(isNative
    ? { output: "export", trailingSlash: true, images: { unoptimized: true } }
    : {}),
  async headers() {
    if (isNative) return [];
    return [
      {
        source: "/sw.js",
        headers: [
          { key: "Cache-Control", value: "public, max-age=0, must-revalidate" },
          { key: "Service-Worker-Allowed", value: "/" },
        ],
      },
    ];
  },
};

export default nextConfig;
