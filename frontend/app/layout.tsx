import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import ServiceWorker from "./components/ServiceWorker";

export const metadata: Metadata = {
  title: "BolKhata AI - Udhaar Khata",
  description: "Urdu bol kar udhaar, wasooli aur stock likhein. Karyana store ka digital khata.",
  manifest: "/manifest.webmanifest",
  applicationName: "BolKhata",
  appleWebApp: { capable: true, statusBarStyle: "black-translucent", title: "BolKhata" },
  icons: { icon: "/icon.svg", apple: "/icon.svg" },
};

export const viewport: Viewport = {
  themeColor: "#0b1220",
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
  viewportFit: "cover",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        {children}
        <ServiceWorker />
      </body>
    </html>
  );
}
