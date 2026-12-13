package pk.bolkhata.app;

import android.app.Activity;
import android.content.ContentValues;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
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
 * On Android 10 and above the file goes into the shared Download folder
 * through MediaStore. No storage permission is needed for a file the app
 * creates there itself. On older Android the file goes into the app's
 * Downloads folder; the share sheet still works from the FileProvider path.
 */
@CapacitorPlugin(name = "BackupFile")
public class BackupFilePlugin extends Plugin {

    @PluginMethod
    public void saveBackup(PluginCall call) {
        String filename = call.getString("filename");
        String content = call.getString("content");
        if (filename == null || filename.trim().isEmpty() || content == null) {
            call.reject("Backup file ka naam ya data nahi mila.");
            return;
        }
        // Keep only a safe file name. The name comes from the web page.
        filename = filename.replaceAll("[^A-Za-z0-9._-]", "_");
        if (!filename.toLowerCase().endsWith(".json")) {
            filename = filename + ".json";
        }

        try {
            Uri saved = saveToDownloads(filename, content);
            try {
                File copy = writeAppCopy(filename, content);
                if (copy != null) {
                    FileProvider.getUriForFile(
                        getContext(), getContext().getPackageName() + ".fileprovider", copy);
                }
            } catch (Exception ignored) {
                // The saved file is the main result. The copy only helps sharing.
            }
            JSObject result = new JSObject();
            result.put("filename", filename);
            result.put("uri", saved != null ? saved.toString() : "");
            result.put("location", saved != null ? "Download folder" : "app folder");
            call.resolve(result);
        } catch (Exception error) {
            call.reject("Backup file save nahi hui: " + error.getMessage());
        }
    }

    @PluginMethod
    public void shareBackup(PluginCall call) {
        String filename = call.getString("filename");
        String content = call.getString("content");
        if (filename == null || filename.trim().isEmpty() || content == null) {
            call.reject("Backup file ka naam ya data nahi mila.");
            return;
        }
        filename = filename.replaceAll("[^A-Za-z0-9._-]", "_");
        if (!filename.toLowerCase().endsWith(".json")) {
            filename = filename + ".json";
        }
        try {
            File copy = writeAppCopy(filename, content);
            if (copy == null) {
                call.reject("Backup file tayyar nahi hui.");
                return;
            }
            Uri uri = FileProvider.getUriForFile(
                getContext(), getContext().getPackageName() + ".fileprovider", copy);
            Activity activity = getActivity();
            if (activity == null) {
                call.reject("Screen khuli nahi hai.");
                return;
            }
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

    private Uri saveToDownloads(String filename, String content) throws Exception {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ContentValues values = new ContentValues();
            values.put(MediaStore.Downloads.DISPLAY_NAME, filename);
            values.put(MediaStore.Downloads.MIME_TYPE, "application/json");
            values.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
            Uri uri = getContext().getContentResolver().insert(
                MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
            if (uri == null) {
                throw new IllegalStateException("Download folder mein jagah nahi mili.");
            }
            writeBytes(uri, content);
            return uri;
        }
        File dir = getContext().getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
        if (dir == null) {
            dir = new File(getContext().getFilesDir(), "Download");
        }
        if (!dir.exists()) {
            dir.mkdirs();
        }
        File file = new File(dir, filename);
        try (FileOutputStream out = new FileOutputStream(file)) {
            out.write(content.getBytes(StandardCharsets.UTF_8));
        }
        return Uri.fromFile(file);
    }

    private File writeAppCopy(String filename, String content) throws Exception {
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

    private void writeBytes(Uri uri, String content) throws Exception {
        try (OutputStream out = getContext().getContentResolver().openOutputStream(uri, "w")) {
            if (out == null) {
                throw new IllegalStateException("Backup file khul nahi saki.");
            }
            out.write(content.getBytes(StandardCharsets.UTF_8));
        }
    }
}
