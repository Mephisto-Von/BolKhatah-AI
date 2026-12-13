package pk.bolkhata.app;

import android.app.Activity;
import android.content.ContentValues;
import android.content.Intent;
import android.net.Uri;
import android.os.Environment;
import android.provider.MediaStore;

import androidx.core.content.FileProvider;

import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;

/**
 * Saves the backup JSON so the shopkeeper can find it and share it.
 *
 * Save writes through MediaStore into the shared Download folder. The file
 * is created by this app, so no storage permission is needed. This needs
 * Android 10 or newer (API 29). The app's minimum is API 24, but every
 * phone Android 10 and newer is fine; older phones get a clear error.
 */
@CapacitorPlugin(name = "BackupFile")
public class BackupFilePlugin extends Plugin {

    @PluginMethod
    public void saveBackup(PluginCall call) {
        String filename = safeName(call.getString("filename"));
        String content = call.getString("content");
        if (filename == null || content == null) {
            call.reject("Backup file ka naam ya data nahi mila.");
            return;
        }
        try {
            saveToDownloads(filename, content);
            JSObject result = new JSObject();
            result.put("filename", filename);
            call.resolve(result);
        } catch (Exception error) {
            call.reject("Backup file save nahi hui: " + error.getMessage());
        }
    }

    @PluginMethod
    public void shareBackup(PluginCall call) {
        String filename = safeName(call.getString("filename"));
        String content = call.getString("content");
        if (filename == null || content == null) {
            call.reject("Backup file ka naam ya data nahi mila.");
            return;
        }
        Activity activity = getActivity();
        if (activity == null) {
            call.reject("Screen khuli nahi hai.");
            return;
        }
        try {
            File copy = writeCacheCopy(filename, content);
            Uri uri = FileProvider.getUriForFile(
                getContext(), getContext().getPackageName() + ".fileprovider", copy);
            Intent send = new Intent(Intent.ACTION_SEND);
            send.setType("application/json");
            send.putExtra(Intent.EXTRA_STREAM, uri);
            send.putExtra(Intent.EXTRA_SUBJECT, filename);
            send.putExtra(Intent.EXTRA_TEXT, "BolKhata backup: " + filename);
            send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            Intent chooser = Intent.createChooser(send, "Backup share karen");
            chooser.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            activity.startActivity(chooser);
            call.resolve(new JSObject());
        } catch (Exception error) {
            call.reject("Backup share nahi hua: " + error.getMessage());
        }
    }

    /** Keep a safe file name. The name comes from the web page. */
    private static String safeName(String filename) {
        if (filename == null || filename.trim().isEmpty()) {
            return null;
        }
        filename = filename.trim().replaceAll("[^A-Za-z0-9._-]", "_");
        if (!filename.toLowerCase().endsWith(".json")) {
            filename = filename + ".json";
        }
        return filename;
    }

    private void saveToDownloads(String filename, String content) throws Exception {
        ContentValues values = new ContentValues();
        values.put(MediaStore.Downloads.DISPLAY_NAME, filename);
        values.put(MediaStore.Downloads.MIME_TYPE, "application/json");
        values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
        Uri uri = getContext().getContentResolver().insert(
            MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
        if (uri == null) {
            throw new IllegalStateException("Download folder mein jagah nahi mili.");
        }
        try (OutputStream out = getContext().getContentResolver().openOutputStream(uri, "w")) {
            if (out == null) {
                throw new IllegalStateException("Backup file khul nahi saki.");
            }
            out.write(content.getBytes(StandardCharsets.UTF_8));
        }
    }

    private File writeCacheCopy(String filename, String content) throws Exception {
        File dir = new File(getContext().getCacheDir(), "backup-share");
        if (!dir.exists()) {
            dir.mkdirs();
        }
        File file = new File(dir, filename);
        try (FileOutputStream out = new FileOutputStream(file)) {
            out.write(content.getBytes(StandardCharsets.UTF_8));
        }
        return file;
    }
}
