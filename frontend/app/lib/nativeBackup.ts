/**
 * Backup save and share for the Android app.
 *
 * In a normal browser the page downloads the file itself. In the Android
 * app the WebView does not save a download link, so the page asks the
 * native plugin to put the file in the phone Download folder and to open
 * the share sheet.
 */
type BackupFileNative = {
  saveBackup: (options: {
    filename: string;
    content: string;
  }) => Promise<{ filename: string }>;
  shareBackup: (options: { filename: string; content: string }) => Promise<void>;
};

let holderPromise: Promise<{ plugin: BackupFileNative } | null> | null = null;

async function loadHolder(): Promise<{ plugin: BackupFileNative } | null> {
  try {
    const core = await import("@capacitor/core");
    if (!core.Capacitor.isNativePlatform()) return null;
    // Keep the plugin inside a plain holder object and only take it out
    // after the await. Awaiting the plugin proxy itself calls "then" as a
    // native method and fails.
    return { plugin: core.registerPlugin<BackupFileNative>("BackupFile") };
  } catch {
    return null;
  }
}

function getHolder() {
  if (!holderPromise) holderPromise = loadHolder();
  return holderPromise;
}

/** Save to the phone Download folder. Returns the saved name, or null in a browser. */
export async function saveBackupNatively(filename: string, content: string) {
  const holder = await getHolder();
  if (!holder) return null;
  return holder.plugin.saveBackup({ filename, content });
}

/** Open the share sheet. Returns false in a browser, where there is no sheet. */
export async function shareBackupNatively(filename: string, content: string) {
  const holder = await getHolder();
  if (!holder) return false;
  await holder.plugin.shareBackup({ filename, content });
  return true;
}
