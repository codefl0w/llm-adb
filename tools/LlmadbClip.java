import android.content.ClipData;
import android.os.IBinder;
import android.os.SystemClock;
import android.util.Base64;
import android.view.InputDevice;
import android.view.InputEvent;
import android.view.KeyCharacterMap;
import android.view.KeyEvent;
import java.io.ByteArrayOutputStream;
import java.io.FileInputStream;
import java.lang.reflect.Method;

/**
 * Lightweight on-device clipboard and paste helper executed via Android app_process.
 *
 * Uses reflection against android.os.ServiceManager and android.content.IClipboard so a
 * single compiled DEX adapts dynamically to IClipboard signatures across Android 5-17+.
 */
public class LlmadbClip {
    private static Object getClipboardService() throws Exception {
        Class<?> smClass = Class.forName("android.os.ServiceManager");
        Method getService = smClass.getMethod("getService", String.class);
        IBinder binder = (IBinder) getService.invoke(null, "clipboard");
        if (binder == null) {
            throw new IllegalStateException("clipboard binder service unavailable");
        }
        Class<?> stubClass = Class.forName("android.content.IClipboard$Stub");
        Method asInterface = stubClass.getMethod("asInterface", IBinder.class);
        Object service = asInterface.invoke(null, binder);
        if (service == null) {
            throw new IllegalStateException("IClipboard interface unavailable");
        }
        return service;
    }

    private static Object[] buildArgs(Class<?>[] pts, ClipData clip) {
        Object[] args = new Object[pts.length];
        boolean seenPkg = false;
        for (int i = 0; i < pts.length; i++) {
            Class<?> t = pts[i];
            if (t == ClipData.class) {
                args[i] = clip;
            } else if (t == String.class) {
                if (!seenPkg) {
                    args[i] = "com.android.shell";
                    seenPkg = true;
                } else {
                    args[i] = null;
                }
            } else if (t == int.class) {
                args[i] = Integer.valueOf(0);
            } else if (t == boolean.class) {
                args[i] = Boolean.FALSE;
            } else {
                args[i] = null;
            }
        }
        return args;
    }

    private static Method findMethod(Object service, String name, boolean expectClipParam) {
        for (Method m : service.getClass().getMethods()) {
            if (!name.equals(m.getName())) {
                continue;
            }
            Class<?>[] pts = m.getParameterTypes();
            if (expectClipParam) {
                if (pts.length > 0 && pts[0] == ClipData.class) {
                    return m;
                }
            } else {
                if (m.getReturnType() == ClipData.class) {
                    return m;
                }
            }
        }
        throw new UnsupportedOperationException("method not found: " + name);
    }

    private static void injectCtrlV() throws Exception {
        Object im;
        try {
            Class<?> imGlobal = Class.forName("android.hardware.input.InputManagerGlobal");
            im = imGlobal.getMethod("getInstance").invoke(null);
        } catch (ClassNotFoundException e) {
            Class<?> imClass = Class.forName("android.hardware.input.InputManager");
            im = imClass.getMethod("getInstance").invoke(null);
        }
        Method inject = im.getClass().getMethod("injectInputEvent", InputEvent.class, int.class);
        long now = SystemClock.uptimeMillis();
        int meta = KeyEvent.META_CTRL_ON | KeyEvent.META_CTRL_LEFT_ON;
        // Full Ctrl+V sequence with Linux scan codes (29=LeftCtrl, 47=V) and proper metaState so
        // Native EditText, Jetpack Compose, WebView, and Flutter HardwareKeyboard all paste cleanly.
        KeyEvent cDown = new KeyEvent(now, now, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_CTRL_LEFT, 0, meta,
                KeyCharacterMap.VIRTUAL_KEYBOARD, 29, 0, InputDevice.SOURCE_KEYBOARD);
        KeyEvent vDown = new KeyEvent(now, now + 10, KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_V, 0, meta,
                KeyCharacterMap.VIRTUAL_KEYBOARD, 47, 0, InputDevice.SOURCE_KEYBOARD);
        KeyEvent vUp = new KeyEvent(now, now + 20, KeyEvent.ACTION_UP, KeyEvent.KEYCODE_V, 0, meta,
                KeyCharacterMap.VIRTUAL_KEYBOARD, 47, 0, InputDevice.SOURCE_KEYBOARD);
        KeyEvent cUp = new KeyEvent(now, now + 30, KeyEvent.ACTION_UP, KeyEvent.KEYCODE_CTRL_LEFT, 0, 0,
                KeyCharacterMap.VIRTUAL_KEYBOARD, 29, 0, InputDevice.SOURCE_KEYBOARD);
        inject.invoke(im, cDown, Integer.valueOf(2));
        inject.invoke(im, vDown, Integer.valueOf(2));
        inject.invoke(im, vUp, Integer.valueOf(2));
        inject.invoke(im, cUp, Integer.valueOf(2));
    }

    private static String readFileTrimmed(String path) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (FileInputStream fis = new FileInputStream(path)) {
            byte[] buf = new byte[4096];
            int n;
            while ((n = fis.read(buf)) != -1) {
                out.write(buf, 0, n);
            }
        }
        return new String(out.toByteArray(), "UTF-8").trim();
    }

    private static String readStdinTrimmed() throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        int n;
        while ((n = System.in.read(buf)) != -1) {
            out.write(buf, 0, n);
        }
        return new String(out.toByteArray(), "UTF-8").trim();
    }

    private static String readPayloadArg(String[] args) throws Exception {
        if (args.length >= 2 && args[1].startsWith("@")) {
            return readFileTrimmed(args[1].substring(1));
        }
        if (args.length >= 2 && !"-".equals(args[1])) {
            return args[1];
        }
        return readStdinTrimmed();
    }

    private static void setPrimaryClipText(Object service, String b64) throws Exception {
        byte[] raw = b64.isEmpty() ? new byte[0] : Base64.decode(b64, Base64.DEFAULT);
        String text = new String(raw, "UTF-8");
        ClipData clip = ClipData.newPlainText("llmadb", text);
        Method m = findMethod(service, "setPrimaryClip", true);
        m.invoke(service, buildArgs(m.getParameterTypes(), clip));
    }

    public static void main(String[] args) {
        try {
            if (args.length == 0) {
                System.err.println("usage: LlmadbClip get | set [base64|@path|-] | set-paste [base64|@path|-]");
                System.exit(2);
            }
            Object service = getClipboardService();
            String op = args[0];
            if ("get".equals(op)) {
                Method m = findMethod(service, "getPrimaryClip", false);
                ClipData clip = (ClipData) m.invoke(service, buildArgs(m.getParameterTypes(), null));
                String text = "";
                if (clip != null && clip.getItemCount() > 0) {
                    ClipData.Item item = clip.getItemAt(0);
                    CharSequence cs = item.getText();
                    if (cs != null) {
                        text = cs.toString();
                    } else if (item.getHtmlText() != null) {
                        text = item.getHtmlText();
                    } else if (item.getUri() != null) {
                        text = item.getUri().toString();
                    }
                }
                String b64 = Base64.encodeToString(text.getBytes("UTF-8"), Base64.NO_WRAP);
                System.out.println("LLMADB_B64:" + b64);
            } else if ("set".equals(op)) {
                setPrimaryClipText(service, readPayloadArg(args));
                System.out.println("LLMADB_OK");
            } else if ("set-paste".equals(op)) {
                setPrimaryClipText(service, readPayloadArg(args));
                try {
                    injectCtrlV();
                    System.out.println("LLMADB_OK");
                } catch (Throwable pasteErr) {
                    System.out.println("LLMADB_CLIP_ONLY");
                }
            } else {
                System.err.println("unknown op: " + op);
                System.exit(2);
            }
        } catch (Throwable t) {
            Throwable cause = t.getCause() != null ? t.getCause() : t;
            System.err.println("LLMADB_ERR:" + cause.getClass().getSimpleName() + ": " + cause.getMessage());
            System.exit(1);
        }
    }
}
