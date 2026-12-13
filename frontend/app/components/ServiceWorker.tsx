"use client";

import { useEffect } from "react";

/** Registers the service worker so the PWA can be installed on the phone. */
export default function ServiceWorker() {
  useEffect(() => {
    if (typeof window === "undefined" || !("serviceWorker" in navigator)) return;
    if (process.env.NODE_ENV !== "production") return;
    navigator.serviceWorker.register("/sw.js").catch(() => {
      /* install is optional, the app still works */
    });
  }, []);

  return null;
}
