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
    return handle ? dlsym(handle, name) : NULL;
}

static void request_permissions(bool stop_app) {
    if (stop_app) {
        return; /* Stopping needs no permissions. */
    }
    void *app_services = dlopen(
        "/System/Library/Frameworks/ApplicationServices.framework/"
        "ApplicationServices", RTLD_NOW | RTLD_GLOBAL);
    void *core_graphics = dlopen(
        "/System/Library/Frameworks/CoreGraphics.framework/"
        "CoreGraphics", RTLD_NOW | RTLD_GLOBAL);
    void *core_foundation = dlopen(
        "/System/Library/Frameworks/CoreFoundation.framework/"
        "CoreFoundation", RTLD_NOW | RTLD_GLOBAL);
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

    if (ax_trusted && ax_trusted()) {
        log_line("Permiso de Accesibilidad concedido.");
    } else if (ax_trusted_options && cf_dict_create &&
               prompt_key && cf_true) {
        const void *keys[] = {*prompt_key};
        const void *values[] = {*cf_true};
        CFTypeRef options = cf_dict_create(
            NULL, keys, values, 1,
            key_callbacks, value_callbacks);
        bool trusted = ax_trusted_options(options);
        if (options && cf_release) {
            cf_release(options);
        }
        log_line(trusted
            ? "Permiso de Accesibilidad concedido."
            : "Permiso de Accesibilidad solicitado a macOS: "
              "«Minibia Assist» debe aparecer en Privacidad y "
              "seguridad > Accesibilidad; activa su interruptor "
              "y reabre la app.");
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

    request_permissions(stop_app);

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
    while (waitpid(child, &status, 0) < 0) {
        if (errno != EINTR) {
            break;
        }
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
