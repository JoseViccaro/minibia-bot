/*
 * Minibia Assist native bundle executable.
 *
 * Why native: the bundle used to ship a /bin/sh script as
 * CFBundleExecutable.  The kernel execs /bin/sh, the script execs
 * Python, and TCC (Transparency, Consent and Control) never
 * attributes the running process to the "Minibia Assist" bundle:
 * AXIsProcessTrustedWithOptions / CGRequestScreenCaptureAccess
 * were called from a Python process with no bundle identity, so
 * macOS created no entry in Privacy & Security > Accessibility /
 * Screen Recording and Jose had nothing to toggle (2026-12-28,
 * macOS 27.3: "Aqui solo se muestran las apps con una
 * designacion de accesibilidad", empty list, no "+" button).
 *
 * This small Mach-O binary IS the bundle executable, so
 * LaunchServices/TCC see the app itself.  It requests the two
 * permissions (registering the app in both lists), then forks the
 * Python launcher as a child and waits: children inherit the
 * app as their responsible process, so the dashboard's screen
 * capture and key posting are judged against Minibia Assist's
 * grants.  It must NOT exec Python in place -- replacing the
 * image is exactly what lost the bundle identity before.
 *
 * Paths come from ~/Library/Application Support/Minibia Assist/
 * launcher.conf (written by the installer, key=value lines:
 * python=, repo=) so this binary is byte-identical across
 * installs: ad-hoc signing pins the TCC grant to the cdhash, and
 * an unchanged binary keeps the grant Jose already gave.
 *
 * The same binary serves "Parar Minibia Assist.app": if the
 * executable path contains "Parar", it passes --stop.
 */
/* No framework headers on purpose: on Jose's Mac clang found
 * no SDK sysroot and 'ApplicationServices/ApplicationServices.h'
 * was not found (2026-12-28), so compilation failed and the
 * installer degraded to the script bundle TCC never registers.
 * The permission APIs are resolved with dlopen/dlsym at runtime
 * instead, so this file only needs plain C/POSIX headers and
 * links against libSystem alone. */
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <poll.h>
#include <sys/file.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static pid_t g_child = -1;

static void forward_signal(int sig) {
    if (g_child > 0) {
        kill(g_child, sig);
    }
}

static void log_line(const char *message) {
    time_t now = time(NULL);
    struct tm tm;
    char stamp[32];
    localtime_r(&now, &tm);
    strftime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S", &tm);
    fprintf(stderr, "[%s] %s\n", stamp, message);
    fflush(stderr);
}

/* Read "key=value" from launcher.conf; returns malloc'd or NULL. */
static char *read_conf(const char *path, const char *key) {
    FILE *fh = fopen(path, "r");
    if (!fh) {
        return NULL;
    }
    char line[4096];
    size_t key_len = strlen(key);
    char *result = NULL;
    while (fgets(line, sizeof(line), fh)) {
        if (strncmp(line, key, key_len) == 0 && line[key_len] == '=') {
            char *value = line + key_len + 1;
            size_t len = strlen(value);
            while (len > 0 && (value[len - 1] == '\n' ||
                               value[len - 1] == '\r')) {
                value[--len] = '\0';
            }
            result = strdup(value);
            break;
        }
    }
    fclose(fh);
    return result;
}

/* Permission APIs resolved at runtime (see header comment). */
typedef const void *CFTypeRef;
typedef CFTypeRef (*CFDictionaryCreateFn)(
    const void *, const void **, const void **, long,
    const void *, const void *);
typedef void (*CFReleaseFn)(CFTypeRef);
typedef bool (*AXTrustedFn)(void);
typedef bool (*AXTrustedOptionsFn)(CFTypeRef);
typedef bool (*CGAccessFn)(void);

static void *sym(void *handle, const char *name) {
    if (!handle) return NULL;
    dlerror();
    void *result = dlsym(handle, name);
    if (!result) {
        char msg[512];
        snprintf(msg, sizeof(msg),
                 "DIAG dlsym %s fallo: %s", name,
                 dlerror() ? dlerror() : "sin detalle");
        log_line(msg);
    }
    return result;
}
static void *open_framework(const char *path) {
    dlerror();
    void *handle = dlopen(path, RTLD_NOW | RTLD_GLOBAL);
    if (!handle) {
        char msg[1024];
        snprintf(msg, sizeof(msg), "DIAG dlopen %s fallo: %s",
                 path, dlerror() ? dlerror() : "sin detalle");
        log_line(msg);
    }
    return handle;
}

static void request_permissions(bool stop_app) {
    if (stop_app) {
        return; /* Stopping needs no permissions. */
    }
    void *app_services = open_framework(
        "/System/Library/Frameworks/ApplicationServices.framework/"
        "ApplicationServices");
    if (!app_services || !sym(app_services, "AXIsProcessTrusted")) {
        /* AX symbols live in the HIServices subframework; the
         * umbrella binary may not re-export them. */
        void *hi = open_framework(
            "/System/Library/Frameworks/ApplicationServices.framework/"
            "Frameworks/HIServices.framework/HIServices");
        if (hi) app_services = hi;
    }
    void *core_graphics = open_framework(
        "/System/Library/Frameworks/CoreGraphics.framework/"
        "CoreGraphics");
    void *core_foundation = open_framework(
        "/System/Library/Frameworks/CoreFoundation.framework/"
        "CoreFoundation");
    AXTrustedFn ax_trusted = (AXTrustedFn)sym(
        app_services, "AXIsProcessTrusted");
    AXTrustedOptionsFn ax_trusted_options =
        (AXTrustedOptionsFn)sym(
            app_services, "AXIsProcessTrustedWithOptions");
    CGAccessFn cg_preflight = (CGAccessFn)sym(
        core_graphics, "CGPreflightScreenCaptureAccess");
    CGAccessFn cg_request = (CGAccessFn)sym(
        core_graphics, "CGRequestScreenCaptureAccess");
    CFDictionaryCreateFn cf_dict_create =
        (CFDictionaryCreateFn)sym(
            core_foundation, "CFDictionaryCreate");
    CFReleaseFn cf_release = (CFReleaseFn)sym(
        core_foundation, "CFRelease");
    /* Data symbols: dlsym returns their address; the CFString /
     * CFBoolean constants are pointers stored at that address,
     * the callback tables are structs passed by address. */
    const void **prompt_key = (const void **)sym(
        app_services, "kAXTrustedCheckOptionPrompt");
    const void **cf_true = (const void **)sym(
        core_foundation, "kCFBooleanTrue");
    const void *key_callbacks = sym(
        core_foundation, "kCFTypeDictionaryKeyCallBacks");
    const void *value_callbacks = sym(
        core_foundation, "kCFTypeDictionaryValueCallBacks");

    {
        char diag[512];
        snprintf(diag, sizeof(diag),
                 "DIAG ax simbolos trusted=%d options=%d "
                 "prompt_key=%p prompt_value=%p cf_true=%p "
                 "dict=%d",
                 ax_trusted != NULL, ax_trusted_options != NULL,
                 (void *)prompt_key,
                 prompt_key ? (void *)*prompt_key : NULL,
                 cf_true ? (void *)*cf_true : NULL,
                 cf_dict_create != NULL);
        log_line(diag);
    }
    if (ax_trusted && ax_trusted()) {
        log_line("Permiso de Accesibilidad concedido.");
    } else if (ax_trusted_options && cf_dict_create &&
               prompt_key && *prompt_key && cf_true && *cf_true) {
        const void *keys[] = {*prompt_key};
        const void *values[] = {*cf_true};
        CFTypeRef options = cf_dict_create(
            NULL, keys, values, 1,
            key_callbacks, value_callbacks);
        bool trusted = ax_trusted_options(options);
        if (options && cf_release) {
            cf_release(options);
        }
        {
            char diag[256];
            snprintf(diag, sizeof(diag),
                     "DIAG ax prompt options=%p resultado=%d",
                     (void *)options, trusted ? 1 : 0);
            log_line(diag);
        }
        if (trusted) {
            log_line("Permiso de Accesibilidad concedido.");
        } else {
            /* macOS 27.3: the AX prompt shows NOTHING (measured
             * by WinPin on 26C62, Jose's build).  The call only
             * adds the app to a "Recently Requested" list behind
             * the + button on the new Privacy page; the old
             * Accessibility list stays empty with the
             * "designacion de accesibilidad" text and no switch
             * ever appears (Jose, 2026-12-29).  So the app must
             * explain itself: open the right page and say what
             * to click.  Once per process, not on every
             * REQUEST_PERMISSIONS from Python. */
            static bool explained = false;
            log_line("Permiso de Accesibilidad solicitado a "
                     "macOS (en macOS 27.3 no sale aviso: la app "
                     "queda en solicitadas recientemente tras "
                     "el boton + de Privacidad y seguridad).");
            if (!explained) {
                explained = true;
                (void)system(
                    "/usr/bin/open 'x-apple.systempreferences:"
                    "com.apple.settings.PrivacySecurity."
                    "extension?Privacy_Accessibility' "
                    ">/dev/null 2>&1");
                (void)system(
                    "/usr/bin/osascript -e 'display dialog "
                    "\"Falta un permiso y macOS ya no lo pide "
                    "solo. En la pagina que se acaba de abrir: "
                    "1) pulsa el boton +  2) elige Minibia "
                    "Assist (solicitadas recientemente)  "
                    "3) permite que controle todas las apps "
                    "(o Safari y Chrome). Despues reabre "
                    "Minibia Assist.\" buttons {\"Entendido\"} "
                    "default button \"Entendido\" with title "
                    "\"Minibia Assist\"' >/dev/null 2>&1");
            }
        }
    } else {
        log_line("Aviso: no pude solicitar el permiso de "
                 "Accesibilidad (API no disponible).");
    }
    if (cg_preflight && cg_preflight()) {
        log_line("Permiso de Grabación de pantalla concedido.");
    } else if (cg_request) {
        bool granted = cg_request();
        log_line(granted
            ? "Permiso de Grabación de pantalla concedido."
            : "Permiso de Grabación de pantalla solicitado a "
              "macOS: «Minibia Assist» debe aparecer en "
              "Privacidad y seguridad > Grabación de pantalla; "
              "activa su interruptor y reabre la app.");
    } else {
        log_line("Aviso: no pude solicitar el permiso de "
                 "Grabación de pantalla (API no disponible).");
    }
}

/* ---- Native helper server ------------------------------------
 * TCC judges the process that calls the privileged API.  The
 * Python child is judged as Python, not as this bundle, so
 * capture/key posting from Python were denied even with the
 * app granted (Jose, 2026-12-28).  This process therefore stays
 * alive serving a Unix socket: Python asks, the app executes.
 * One request per connection, line protocol (see
 * app/native_helper.py).  Fail closed: unknown -> ERR. */
typedef struct { double x, y; } HPoint;
typedef struct { double width, height; } HSize;
typedef struct { HPoint origin; HSize size; } HRect;
typedef void *(*EventCreateFn)(void *, unsigned short, bool);
typedef void *(*MouseCreateFn)(void *, unsigned int, HPoint, unsigned int);
typedef void (*EventPostFn)(unsigned int, void *);
typedef void (*EventPostPidFn)(int, void *);
typedef void (*EventFlagsFn)(void *, unsigned long long);
typedef void (*EventSetTypeFn)(void *, unsigned int);
typedef void (*EventUnicodeFn)(void *, unsigned long,
                               const unsigned short *);
typedef void *(*CaptureFn)(HRect, unsigned int, unsigned int, unsigned int);
typedef unsigned long (*ImageDimFn)(void *);
typedef void *(*ImageProviderFn)(void *);
typedef void *(*CopyDataFn)(void *);
typedef long (*CFCountFn)(void *);
typedef void *(*CFAtFn)(void *, long);
typedef void *(*CFDictGetFn)(void *, void *);
typedef void *(*CFStrCreateFn)(void *, const char *, unsigned int);
typedef bool (*CFStrGetFn)(void *, char *, long, unsigned int);
typedef bool (*CFNumGetFn)(void *, long, void *);
typedef bool (*CFBoolGetFn)(void *);
typedef const unsigned char *(*CFDataPtrFn)(void *);
typedef long (*CFDataLenFn)(void *);
typedef void *(*WindowInfoFn)(unsigned int, unsigned int);
typedef struct { unsigned int high, low; } ProcessSerialNumber;
typedef int (*GetFrontProcessFn)(ProcessSerialNumber *);
typedef int (*GetProcessPIDFn)(const ProcessSerialNumber *, int *);
typedef int (*GetProcessForPIDFn)(int, ProcessSerialNumber *);
typedef int (*SetFrontProcessFn)(const ProcessSerialNumber *,
                                 unsigned int);

static void *g_cg, *g_cf, *g_as;
static void load_frameworks(void) {
    if (g_cg) return;
    g_as = open_framework("/System/Library/Frameworks/ApplicationServices"
                  ".framework/ApplicationServices");
    if (!g_as || !sym(g_as, "AXIsProcessTrusted")) {
        void *hi = open_framework(
            "/System/Library/Frameworks/ApplicationServices.framework/"
            "Frameworks/HIServices.framework/HIServices");
        if (hi) g_as = hi;
    }
    g_cg = open_framework("/System/Library/Frameworks/CoreGraphics"
                  ".framework/CoreGraphics");
    g_cf = open_framework("/System/Library/Frameworks/CoreFoundation"
                  ".framework/CoreFoundation");
}
static bool ax_trusted_now(void) {
    load_frameworks();
    AXTrustedFn f = (AXTrustedFn)sym(g_as, "AXIsProcessTrusted");
    return f && f();
}
static bool screen_granted_now(void) {
    load_frameworks();
    CGAccessFn f = (CGAccessFn)sym(g_cg, "CGPreflightScreenCaptureAccess");
    return f && f();
}
static void reply_perms(int fd) {
    char diag[256];
    snprintf(diag, sizeof(diag),
             "DIAG permisos pid=%d ax_raw=%d screen_raw=%d",
             (int)getpid(), ax_trusted_now() ? 1 : 0,
             screen_granted_now() ? 1 : 0);
    log_line(diag);
    char buf[64];
    int n = snprintf(buf, sizeof(buf), "OK ax=%d screen=%d\n",
                     ax_trusted_now() ? 1 : 0,
                     screen_granted_now() ? 1 : 0);
    (void)!write(fd, buf, (size_t)n);
}
/* NSF1..NSF12 Unicode for an F-key keycode, else 0.  A physical
 * fn+F3 carries U+F706; Jose verified fn+F3 (and F3 with standard
 * function keys) heals in the Minibia Chrome PWA while the bot's
 * bare F3 -- SecondaryFn flag only, no fn sequence, no Unicode --
 * never arrived (2026-12-29): Safari filled the Unicode in from
 * the keycode, Chrome derives KeyboardEvent.key from the
 * characters and saw an unidentified key. */
static unsigned short function_key_unicode(int keycode) {
    switch (keycode) {
        case 122: return 0xF704; /* F1 */
        case 120: return 0xF705; /* F2 */
        case 99:  return 0xF706; /* F3 */
        case 118: return 0xF707; /* F4 */
        case 96:  return 0xF708; /* F5 */
        case 97:  return 0xF709; /* F6 */
        case 98:  return 0xF70A; /* F7 */
        case 100: return 0xF70B; /* F8 */
        case 101: return 0xF70C; /* F9 */
        case 109: return 0xF70D; /* F10 */
        case 103: return 0xF70E; /* F11 */
        case 111: return 0xF70F; /* F12 */
        default:  return 0;
    }
}
#define FN_KEYCODE 63
#define EVENT_TYPE_FLAGS_CHANGED 12 /* kCGEventFlagsChanged */
#define FLAG_SECONDARY_FN (1ULL << 23)
static bool post_one_key(int pid, int keycode, int down,
                         unsigned long long flags,
                         unsigned short unicode_cp, int event_type) {
    EventCreateFn create = (EventCreateFn)sym(g_cg, "CGEventCreateKeyboardEvent");
    EventFlagsFn set_flags = (EventFlagsFn)sym(g_cg, "CGEventSetFlags");
    EventSetTypeFn set_type = (EventSetTypeFn)sym(g_cg, "CGEventSetType");
    EventUnicodeFn set_unicode = (EventUnicodeFn)sym(
        g_cg, "CGEventKeyboardSetUnicodeString");
    EventPostFn post = (EventPostFn)sym(g_cg, "CGEventPost");
    EventPostPidFn post_pid = (EventPostPidFn)sym(g_cg, "CGEventPostToPid");
    CFReleaseFn release = (CFReleaseFn)sym(g_cf, "CFRelease");
    if (!create || !post || (pid > 0 && !post_pid)) return false;
    void *event = create(NULL, (unsigned short)keycode, down != 0);
    if (!event) return false;
    if (event_type && set_type) set_type(event, (unsigned int)event_type);
    if (set_flags) set_flags(event, flags);
    if (unicode_cp && set_unicode)
        set_unicode(event, 1, &unicode_cp);
    if (pid > 0) post_pid(pid, event); else post(0, event);
    if (release) release(event);
    return true;
}
static bool post_key(int pid, int keycode, int down,
                     unsigned long long flags) {
    load_frameworks();
    unsigned short unicode_cp = function_key_unicode(keycode);
    if (!unicode_cp)
        return post_one_key(pid, keycode, down, flags, 0, 0);
    /* Replicate physical fn+F-key: flagsChanged(fn) around the
     * F-key, SecondaryFn kept so no Dictation/system key fires. */
    flags |= FLAG_SECONDARY_FN;
    if (down) {
        char diag[160];
        snprintf(diag, sizeof(diag),
                 "DIAG tecla keycode=%d flags=0x%llx unicode=U+%04X "
                 "fn_wrap=1 pid=%d", keycode, flags, unicode_cp, pid);
        log_line(diag);
        if (!post_one_key(pid, FN_KEYCODE, 1, FLAG_SECONDARY_FN,
                          0, EVENT_TYPE_FLAGS_CHANGED))
            return false;
        return post_one_key(pid, keycode, 1, flags, unicode_cp, 0);
    }
    bool ok = post_one_key(pid, keycode, 0, flags, unicode_cp, 0);
    return post_one_key(pid, FN_KEYCODE, 0, 0, 0,
                        EVENT_TYPE_FLAGS_CHANGED) && ok;
}
static bool post_click(double x, double y, int down) {
    load_frameworks();
    MouseCreateFn create = (MouseCreateFn)sym(g_cg, "CGEventCreateMouseEvent");
    EventPostFn post = (EventPostFn)sym(g_cg, "CGEventPost");
    CFReleaseFn release = (CFReleaseFn)sym(g_cf, "CFRelease");
    if (!create || !post) return false;
    HPoint point = {x, y};
    void *event = create(NULL, down ? 1u : 2u, point, 0);
    if (!event) return false;
    post(0, event);
    if (release) release(event);
    return true;
}
static bool send_capture(int fd, unsigned int window_id,
                         double x, double y, double w, double h) {
    load_frameworks();
    CaptureFn capture = (CaptureFn)sym(g_cg, "CGWindowListCreateImage");
    ImageDimFn get_w = (ImageDimFn)sym(g_cg, "CGImageGetWidth");
    ImageDimFn get_h = (ImageDimFn)sym(g_cg, "CGImageGetHeight");
    ImageDimFn get_row = (ImageDimFn)sym(g_cg, "CGImageGetBytesPerRow");
    ImageDimFn get_bpp = (ImageDimFn)sym(g_cg, "CGImageGetBitsPerPixel");
    ImageProviderFn provider = (ImageProviderFn)sym(g_cg, "CGImageGetDataProvider");
    CopyDataFn copy_data = (CopyDataFn)sym(g_cg, "CGDataProviderCopyData");
    CFDataPtrFn data_ptr = (CFDataPtrFn)sym(g_cf, "CFDataGetBytePtr");
    CFDataLenFn data_len = (CFDataLenFn)sym(g_cf, "CFDataGetLength");
    CFReleaseFn release = (CFReleaseFn)sym(g_cf, "CFRelease");
    if (!capture || !get_w || !get_h || !get_row || !provider ||
        !copy_data || !data_ptr || !data_len) return false;
    HRect rect = {{x, y}, {w, h}};
    /* IncludingWindow (1<<3) or OnScreenOnly (1<<0) for screen.
       Image options must match mss exactly -- the Terminal path
       that healed live: BoundsIgnoreFraming (1<<0) |
       ShouldBeOpaque (1<<1) | NominalResolution (1<<4).
       Without ShouldBeOpaque the helper frame carries alpha and
       uncomposited/black pixels where mss returned the opaque
       composited screen; Jose's app read every panel as
       unreadable (vitals FAILED) while Terminal healed. */
    unsigned int option = window_id ? (1u << 3) : (1u << 0);
    void *image = capture(rect, option, window_id,
                          (1u << 0) | (1u << 1) | (1u << 4));
    if (!image) return false;
    bool ok = false;
    unsigned long width = get_w(image), height = get_h(image);
    unsigned long row = get_row(image);
    unsigned long bpp = get_bpp ? get_bpp(image) : 32;
    void *prov = provider(image);
    void *data = prov ? copy_data(prov) : NULL;
    if (data && width && height && bpp == 32 && row >= width * 4 &&
        data_len(data) >= (long)(row * height)) {
        char header[96];
        int n = snprintf(header, sizeof(header), "OK %lu %lu %lu\n",
                         width, height, row);
        const unsigned char *bytes = data_ptr(data);
        if (bytes && write(fd, header, (size_t)n) == n) {
            unsigned long total = row * height, sent = 0;
            ok = true;
            while (sent < total) {
                ssize_t chunk = write(fd, bytes + sent, total - sent);
                if (chunk <= 0) { ok = false; break; }
                sent += (unsigned long)chunk;
            }
        }
    }
    if (data && release) release(data);
    if (release) release(image);
    return ok;
}
static void cf_str(void *value, char *out, size_t cap) {
    out[0] = '\0';
    if (!value) return;
    CFStrGetFn get = (CFStrGetFn)sym(g_cf, "CFStringGetCString");
    if (get) get(value, out, (long)cap, 0x08000100u);
    for (char *p = out; *p; p++)
        if (*p == '|' || *p == '\n') *p = ' ';
}
static long cf_int(void *value) {
    long out = 0;
    CFNumGetFn get = (CFNumGetFn)sym(g_cf, "CFNumberGetValue");
    if (value && get) get(value, 4, &out); /* SInt64 */
    return out;
}
static double cf_double(void *value) {
    double out = 0;
    CFNumGetFn get = (CFNumGetFn)sym(g_cf, "CFNumberGetValue");
    if (value && get) get(value, 13, &out); /* Double */
    return out;
}
static bool send_windows(int fd) {
    load_frameworks();
    WindowInfoFn info_fn = (WindowInfoFn)sym(g_cg, "CGWindowListCopyWindowInfo");
    CFCountFn count = (CFCountFn)sym(g_cf, "CFArrayGetCount");
    CFAtFn at = (CFAtFn)sym(g_cf, "CFArrayGetValueAtIndex");
    CFDictGetFn dict_get = (CFDictGetFn)sym(g_cf, "CFDictionaryGetValue");
    CFStrCreateFn str_create = (CFStrCreateFn)sym(g_cf, "CFStringCreateWithCString");
    CFBoolGetFn bool_get = (CFBoolGetFn)sym(g_cf, "CFBooleanGetValue");
    CFReleaseFn release = (CFReleaseFn)sym(g_cf, "CFRelease");
    if (!info_fn || !count || !at || !dict_get || !str_create) return false;
    void *info = info_fn((1u << 4), 0); /* ExcludeDesktopElements */
    if (!info) return false;
    const char *names[] = {"kCGWindowNumber","kCGWindowOwnerPID",
        "kCGWindowOwnerName","kCGWindowName","kCGWindowBounds",
        "kCGWindowIsOnscreen","kCGWindowLayer","X","Y","Width","Height"};
    void *keys[11];
    for (int i = 0; i < 11; i++)
        keys[i] = str_create(NULL, names[i], 0x08000100u);
    char header[32];
    int hn = snprintf(header, sizeof(header), "OK %ld\n", count(info));
    (void)!write(fd, header, (size_t)hn);
    for (long i = 0; i < count(info); i++) {
        void *d = at(info, i);
        if (!d) continue;
        void *bounds = dict_get(d, keys[4]);
        char owner[256], title[512], line[1400];
        cf_str(dict_get(d, keys[2]), owner, sizeof(owner));
        cf_str(dict_get(d, keys[3]), title, sizeof(title));
        void *onscreen = dict_get(d, keys[5]);
        int n = snprintf(line, sizeof(line),
            "%ld|%ld|%s|%s|%.1f|%.1f|%.1f|%.1f|%d|%ld\n",
            cf_int(dict_get(d, keys[0])),
            cf_int(dict_get(d, keys[1])), owner, title,
            bounds ? cf_double(dict_get(bounds, keys[7])) : 0.0,
            bounds ? cf_double(dict_get(bounds, keys[8])) : 0.0,
            bounds ? cf_double(dict_get(bounds, keys[9])) : 0.0,
            bounds ? cf_double(dict_get(bounds, keys[10])) : 0.0,
            (onscreen && bool_get && bool_get(onscreen)) ? 1 : 0,
            cf_int(dict_get(d, keys[6])));
        if (n > 0) (void)!write(fd, line, (size_t)n);
    }
    for (int i = 0; i < 11; i++) if (keys[i] && release) release(keys[i]);
    if (release) release(info);
    return true;
}
/* Activate pid's app, front window only, reporting the pid that
 * was front before.  Safari discards keys posted to its pid
 * while another app is active (Jose nearly died live
 * 2026-12-29: heal posts ok, HP stuck, no heal), so background
 * healing activates the game briefly, posts, and Python then
 * asks ACTIVATE <prev> to restore focus.  Carbon Process
 * Manager via dlsym like every other API here (no headers);
 * kSetFrontProcessFrontWindowOnly = 1.  Fail closed. */
static bool activate_pid(int pid, int *prev_pid, int *already) {
    load_frameworks();
    GetFrontProcessFn get_front = (GetFrontProcessFn)sym(
        g_as, "GetFrontProcess");
    GetProcessPIDFn get_pid = (GetProcessPIDFn)sym(
        g_as, "GetProcessPID");
    GetProcessForPIDFn for_pid = (GetProcessForPIDFn)sym(
        g_as, "GetProcessForPID");
    SetFrontProcessFn set_front = (SetFrontProcessFn)sym(
        g_as, "SetFrontProcessWithOptions");
    *prev_pid = 0;
    *already = 0;
    if (!get_front || !get_pid || !for_pid || !set_front)
        return false;
    ProcessSerialNumber front;
    if (get_front(&front) != 0) return false;
    int front_pid = 0;
    if (get_pid(&front, &front_pid) != 0) return false;
    *prev_pid = front_pid;
    if (front_pid == pid) {
        *already = 1;
        char diag[160];
        snprintf(diag, sizeof(diag),
                 "DIAG activacion pid=%d prev=%d already=1",
                 pid, front_pid);
        log_line(diag);
        return true;
    }
    ProcessSerialNumber target;
    if (for_pid(pid, &target) != 0) return false;
    int err = set_front(&target, 1);
    char diag[192];
    snprintf(diag, sizeof(diag),
             "DIAG activacion pid=%d prev=%d already=0 err=%d",
             pid, front_pid, err);
    log_line(diag);
    return err == 0;
}
static void handle_client(int fd, bool stop_app) {
    char buf[1024];
    ssize_t len = read(fd, buf, sizeof(buf) - 1);
    if (len <= 0) return;
    buf[len] = '\0';
    char cmd[32] = "";
    sscanf(buf, "%31s", cmd);
    bool ok = false;
    if (strcmp(cmd, "PING") == 0) {
        reply_perms(fd); return;
    } else if (strcmp(cmd, "PERMISSIONS") == 0) {
        reply_perms(fd); return;
    } else if (strcmp(cmd, "REQUEST_PERMISSIONS") == 0) {
        request_permissions(stop_app);
        reply_perms(fd); return;
    } else if (strcmp(cmd, "KEY") == 0) {
        int code = 0, down = 0; unsigned long long flags = 0;
        ok = sscanf(buf, "%*s %d %d %llu", &code, &down, &flags) >= 2
             && post_key(0, code, down, flags);
    } else if (strcmp(cmd, "KEYPID") == 0) {
        int pid = 0, code = 0, down = 0; unsigned long long flags = 0;
        ok = sscanf(buf, "%*s %d %d %d %llu", &pid, &code, &down, &flags) >= 3
             && pid > 0 && post_key(pid, code, down, flags);
    } else if (strcmp(cmd, "ACTIVATE") == 0) {
        int pid = 0, prev = 0, already = 0;
        if (sscanf(buf, "%*s %d", &pid) == 1 && pid > 0 &&
            activate_pid(pid, &prev, &already)) {
            char reply[96];
            int n = snprintf(reply, sizeof(reply),
                             "OK prev=%d already=%d\n",
                             prev, already);
            (void)!write(fd, reply, (size_t)n);
            return;
        }
        ok = false;
    } else if (strcmp(cmd, "CLICK") == 0) {
        double x = 0, y = 0; int down = 0;
        ok = sscanf(buf, "%*s %lf %lf %d", &x, &y, &down) == 3
             && post_click(x, y, down);
    } else if (strcmp(cmd, "CAPTURE_SCREEN") == 0) {
        double x = 0, y = 0, w = 0, h = 0;
        ok = sscanf(buf, "%*s %lf %lf %lf %lf", &x, &y, &w, &h) == 4
             && send_capture(fd, 0, x, y, w, h);
        if (ok) return;
    } else if (strcmp(cmd, "CAPTURE_WINDOW") == 0) {
        unsigned int wid = 0; double x = 0, y = 0, w = 0, h = 0;
        ok = sscanf(buf, "%*s %u %lf %lf %lf %lf", &wid, &x, &y, &w, &h) == 5
             && send_capture(fd, wid, x, y, w, h);
        if (ok) return;
    } else if (strcmp(cmd, "LIST_WINDOWS") == 0) {
        if (send_windows(fd)) return;
    }
    const char *reply = ok ? "OK\n" : "ERR\n";
    (void)!write(fd, reply, strlen(reply));
}
static int start_helper_server(const char *support) {
    char path[4096];
    snprintf(path, sizeof(path), "%s/helper.sock", support);
    unlink(path);
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (strlen(path) >= sizeof(addr.sun_path)) { close(fd); return -1; }
    strcpy(addr.sun_path, path);
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0 ||
        listen(fd, 8) != 0) {
        close(fd); return -1;
    }
    chmod(path, 0600);
    setenv("MINIBIA_HELPER_SOCKET", path, 1);
    log_line("Ayudante nativo escuchando (permisos/captura/teclas "
             "con identidad de la app).");
    return fd;
}


int main(int argc, char **argv) {
    const char *home = getenv("HOME");
    if (!home || !*home) {
        fprintf(stderr, "ERROR: HOME no definido.\n");
        return 1;
    }
    char support[4096];
    snprintf(support, sizeof(support),
             "%s/Library/Application Support/Minibia Assist", home);
    /* mkdir -p the support dir (parents exist on any Mac). */
    char tmp[4096];
    snprintf(tmp, sizeof(tmp), "%s", support);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            mkdir(tmp, 0755);
            *p = '/';
        }
    }
    mkdir(support, 0755);

    /* Log from the first line, like the old script did. */
    char log_path[4096];
    snprintf(log_path, sizeof(log_path), "%s/launch.log", support);
    int log_fd = open(log_path, O_WRONLY | O_CREAT | O_APPEND, 0644);
    if (log_fd >= 0) {
        dup2(log_fd, STDOUT_FILENO);
        dup2(log_fd, STDERR_FILENO);
        if (log_fd > STDERR_FILENO) {
            close(log_fd);
        }
    }

    /* LaunchServices passes the full executable path as
     * argv[0]; that is how the same binary knows it is the
     * "Parar Minibia Assist" app. */
    bool stop_app = argc > 0 && argv[0] &&
                    strstr(argv[0], "Parar") != NULL;
    log_line(stop_app ? "Abriendo Parar Minibia Assist..."
                      : "Abriendo Minibia Assist (lanzador nativo)...");
    {
        char diag[4400];
        snprintf(diag, sizeof(diag),
                 "DIAG identidad pid=%d argv0=%s", (int)getpid(),
                 argc > 0 && argv[0] ? argv[0] : "(sin argv0)");
        log_line(diag);
    }
    /* Single instance: a second launch must not steal or
     * unlink helper.sock from the running instance (that left
     * the dashboard talking to a dead socket and falling back
     * to Python-identity permission checks, 2026-12-28). */
    static int lock_fd = -1;
    bool already_running = false;
    if (!stop_app) {
        char lock_path[4096];
        snprintf(lock_path, sizeof(lock_path), "%s/native.lock",
                 support);
        lock_fd = open(lock_path, O_WRONLY | O_CREAT, 0644);
        if (lock_fd >= 0 &&
            flock(lock_fd, LOCK_EX | LOCK_NB) != 0) {
            already_running = true;
            log_line("DIAG ya hay una instancia nativa en marcha: "
                     "esta apertura solo reabre el panel, sin "
                     "tocar el ayudante ni los permisos.");
        }
    }

    char conf_path[4096];
    snprintf(conf_path, sizeof(conf_path), "%s/launcher.conf",
             support);
    char *python = read_conf(conf_path, "python");
    char *repo = read_conf(conf_path, "repo");
    if (!python || !repo) {
        log_line("ERROR: falta launcher.conf (python=/repo=) en "
                 "Application Support/Minibia Assist; reinstala "
                 "Minibia Assist.");
        return 1;
    }

    if (!already_running) request_permissions(stop_app);

    if (chdir(repo) != 0) {
        char msg[4400];
        snprintf(msg, sizeof(msg),
                 "ERROR: no encuentro el runtime en %s.", repo);
        log_line(msg);
        return 1;
    }

    /* Build child argv: python -m app.launcher --repo REPO
       [--stop] [extra args passed to the app, e.g. --no-browser
       from the LaunchAgent]. */
    char **child_argv = calloc((size_t)argc + 6, sizeof(char *));
    int n = 0;
    child_argv[n++] = python;
    child_argv[n++] = "-m";
    child_argv[n++] = "app.launcher";
    child_argv[n++] = "--repo";
    child_argv[n++] = repo;
    if (stop_app) {
        child_argv[n++] = "--stop";
    }
    for (int i = 1; i < argc; i++) {
        /* LaunchServices may pass -psn_... process serial args. */
        if (strncmp(argv[i], "-psn_", 5) == 0) {
            continue;
        }
        child_argv[n++] = argv[i];
    }
    child_argv[n] = NULL;

    signal(SIGTERM, forward_signal);
    signal(SIGINT, forward_signal);
    signal(SIGHUP, forward_signal);

    int helper_fd = (stop_app || already_running)
        ? -1 : start_helper_server(support);
    pid_t child = fork();
    if (child < 0) {
        log_line("ERROR: fork fallo al lanzar el bot.");
        return 1;
    }
    if (child == 0) {
        execv(python, child_argv);
        fprintf(stderr, "ERROR: no pude ejecutar %s: %s\n",
                python, strerror(errno));
        _exit(127);
    }
    g_child = child;

    int status = 0;
    for (;;) {
        pid_t done = waitpid(child, &status, WNOHANG);
        if (done == child) break;
        if (done < 0 && errno != EINTR) break;
        if (helper_fd >= 0) {
            struct pollfd pfd = {helper_fd, POLLIN, 0};
            if (poll(&pfd, 1, 200) > 0 && (pfd.revents & POLLIN)) {
                int client = accept(helper_fd, NULL, NULL);
                if (client >= 0) {
                    handle_client(client, stop_app);
                    close(client);
                }
            }
        } else {
            struct timespec ts = {0, 200000000};
            nanosleep(&ts, NULL);
        }
    }
    if (helper_fd >= 0) {
        char path[4096];
        snprintf(path, sizeof(path), "%s/helper.sock", support);
        close(helper_fd);
        unlink(path);
    }
    int code = WIFEXITED(status) ? WEXITSTATUS(status) : 1;
    char msg[128];
    snprintf(msg, sizeof(msg),
             "Minibia Assist terminó con código %d", code);
    log_line(msg);
    if (code != 0 && !stop_app) {
        char cmd[4600];
        snprintf(cmd, sizeof(cmd),
                 "/usr/bin/osascript -e 'display dialog "
                 "\"Minibia Assist no pudo arrancar. Registro: %s\" "
                 "buttons {\"OK\"} default button \"OK\" "
                 "with title \"Minibia Assist\"' >/dev/null 2>&1",
                 log_path);
        (void)system(cmd);
    }
    return code;
}
