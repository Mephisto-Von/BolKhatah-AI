/**
 * Backup save for the Android app.
 *
 * In a normal browser the page downloads the file. In the Android app the
 * WebView does not save a download link, so the page calls a small native
 * helper. The helper puts the file in the phone Download folder and can open
 * the share sheet so the shopkeeper can send the file on WhatsApp or email.
 */
export type BackupSaveResult = {
  filename: string;
  uri: string;
  location: string;
};

type BackupFileNative = {
  saveBackup: (options: { filename: string; content: string }) => Promise<BackupSaveResult>;
  shareBackup: (options: { filename: string; content: string }) => Promise<void>;
};

let nativePromise: Promise<{ plugin: BackupFileNative } | null> | null = null;

async function loadNative(): Promise<{ plugin: BackupFileNative } | null> {
  if (typeof window === "undefined") return null;
  const capacitor = (window as unknown as { Capacitor?: unknown }).Capacitor;
  if (!capacitor) return null;
  try {
    const core = await import("@capacitor/core");
    if (!core.Capacitor.isNativePlatform()) return null;
    const plugin = core.registerPlugin<BackupFileNative>("BackupFile");
    // Wrap the plugin in an object. The plugin proxy answers to every
    // property name, so awaiting the proxy itself calls "then" as a
    // native method and fails.
    return { plugin };
  } catch {
    return null;
  }
}

export function isNativeBackup(): boolean {
  if (typeof window === "undefined") return false;
  const capacitor = (window as unknown as { Capacitor?: unknown }).Capacitor;
  return Boolean(capacitor);
}

export async function saveBackupNatively(
  filename: string,
  content: string
): Promise<BackupSaveResult | null> {
  if (!nativePromise) nativePromise = loadNative();
  const loaded = await nativePromise;
  const plugin = loaded?.plugin ?? null;
  if (!plugin) return null;
  return plugin.saveBackup({ filename, content });
}

export async function shareBackupNatively(filename: string, content: string): Promise<boolean> {
  if (!nativePromise) nativePromise = loadNative();
  const loaded = await nativePromise;
  const plugin = loaded?.plugin ?? null;
  if (!plugin) return false;
  await plugin.shareBackup({ filename, content });
  return true;
}
