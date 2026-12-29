# -*- coding: utf-8 -*-
"""
NanoBanana Launcher - Native window via pywebview
"""

import os
import sys

# ============================================================
# CRITICAL: make print() unkillable on Korean Windows BEFORE anything
# else imports. Two layers:
#
#   1. Reconfigure sys.stdout/stderr to UTF-8. On a --windowed PyInstaller
#      build the streams can still be cp949 or NoneType even after this
#      (the bootloader initializes them oddly), so we try reconfigure, then
#      fall back to wrapping .buffer with io.TextIOWrapper, then finally
#      redirecting to os.devnull.
#   2. Wrap builtins.print with a try/except that silently swallows
#      UnicodeEncodeError. This is the belt under the reconfigure suspenders
#      — even if step 1 somehow fails on a user's machine, a log string
#      containing an em-dash or curly quote will no longer crash the app.
#
# Pre-v1722 builds crashed here with "'cp949' codec can't encode '\u2014'"
# whenever the single-instance mutex caught a second launch, because the
# "Another instance is already running —" print contained U+2014.
# ============================================================

def _fix_std_stream(attr):
    s = getattr(sys, attr, None)
    # First choice: reconfigure the existing stream.
    try:
        if s is not None and hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
            return
    except Exception:
        pass
    # Second choice: rewrap the binary buffer as UTF-8 text.
    try:
        import io as _io
        if s is not None and getattr(s, "buffer", None) is not None:
            setattr(sys, attr, _io.TextIOWrapper(
                s.buffer, encoding="utf-8", errors="replace", line_buffering=True))
            return
    except Exception:
        pass
    # Last resort: send the output into a hole. Any cp949 path is dead.
    try:
        setattr(sys, attr, open(os.devnull, "w", encoding="utf-8", errors="replace"))
    except Exception:
        pass

_fix_std_stream("stdout")
_fix_std_stream("stderr")

# Belt under the suspenders: wrap print so UnicodeEncodeError can never
# propagate out. Worst case we drop the log line; we never crash the app
# because of a debug message.
import builtins as _builtins
_real_print = _builtins.print
def _safe_print(*args, **kwargs):
    try:
        _real_print(*args, **kwargs)
    except UnicodeEncodeError:
        try:
            safe = [str(a).encode("ascii", "replace").decode("ascii") for a in args]
            _real_print(*safe, **kwargs)
        except Exception:
            pass
    except Exception:
        # Any other I/O error on stdout (closed handle, broken pipe) — ignore.
        pass
_builtins.print = _safe_print

if getattr(sys, 'frozen', False):
    os.environ['PATH'] = sys._MEIPASS + os.pathsep + os.environ.get('PATH', '')

import time
import threading
import socket

# PyInstaller: force-include
import flask  # noqa: F401
import jinja2  # noqa: F401
import markupsafe  # noqa: F401
import werkzeug  # noqa: F401
from google import genai  # noqa: F401
from PIL import Image  # noqa: F401
import webview  # noqa: F401

# GPU flags for crisper text
os.environ.setdefault(
    "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
    "--enable-gpu-rasterization --enable-zero-copy",
)

# DPI awareness so Windows scaling is respected - before pywebview, whose own
# SetProcessDPIAware() (system-aware: a 150% bitmap stretched onto a 100% monitor,
# blurry) then fails harmlessly. Per-monitor v2 first (each monitor at its own
# scale; the mini window's placement was tested in this mode, 2026-11-16), then
# the per-monitor v1 this always used.
if sys.platform == "win32":
    try:
        import ctypes
        if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

import edition as _ed

# Every per-edition name comes from edition.py (company app or personal edition).
PORT = _ed.PORT
APP_URL = f"http://127.0.0.1:{PORT}"

if getattr(sys, 'frozen', False):
    BUNDLE_DIR = sys._MEIPASS
    EXE_DIR = os.path.dirname(sys.executable)
else:
    BUNDLE_DIR = os.path.dirname(os.path.abspath(__file__))
    EXE_DIR = BUNDLE_DIR

BASE_DIR = BUNDLE_DIR
ICON_PATH = os.path.join(BASE_DIR, "app.ico")
if not os.path.isfile(ICON_PATH):
    ICON_PATH = None

# Clean up any leftover overlay dir from older versions. The updater no
# longer uses this approach — we swap the whole EXE instead.
try:
    from updater import cleanup_legacy_overlay
    cleanup_legacy_overlay()
except Exception:
    pass

# Clean up stale NanoBanana.new.exe / NanoBanana.exe.old orphans left
# behind by a failed or interrupted auto-update swap. These files sit
# next to the real EXE and are pure dead weight - the user sees them,
# asks what they are, and we have to apologize. We only delete our own
# named orphans, never anything else in the folder.
try:
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        _exe_dir = os.path.dirname(sys.executable)
        from updater import temp_names as _temp_names
        for _orphan in _temp_names(_exe_dir):
            if os.path.isfile(_orphan):
                try:
                    os.remove(_orphan)
                except Exception:
                    pass
except Exception as _e:
    print(f"  orphan cleanup: {_e}")

# NOTE: _MEI* temp folder sweep was moved OUT of module-init into a
# deferred background thread (see _sweep_stale_mei below). Running shutil
# operations on temp at the exact moment PyInstaller is still finishing
# its own runtime extraction caused intermittent ModuleNotFoundError
# crashes on launch (imports like `_socket` failed because the sweep was
# racing the extractor). The sweep is pure housekeeping — it doesn't need
# to happen before the app starts.
_sweep_stale_mei_done = False
def _sweep_stale_mei(temp_dir=None, our_mei=None, now=None, force=False):
    """Remove other runs' leftover _MEI folders. Returns the paths removed.

    A folder another RUNNING onefile app is using must survive whole (v2026-11-23): rmtree with
    ignore_errors used to leave its loaded DLLs but delete its templates / static files, so the company
    app and the personal edition running at once broke each other's viewer and mini window. So a folder is
    left alone when its pythonXY.dll cannot be deleted (a running app has it loaded) or when it cannot be
    renamed to <name>.nbdel (a file inside is open); only the renamed one is deleted. A .nbdel left by a
    sweep that died half-way is removed too. `force` (tests) skips the frozen / once-only checks."""
    global _sweep_stale_mei_done
    removed = []
    if _sweep_stale_mei_done and not force:
        return removed
    _sweep_stale_mei_done = True
    try:
        if not force and not (getattr(sys, "frozen", False) and sys.platform == "win32"):
            return removed
        import tempfile as _tempfile
        import shutil as _shutil
        import re as _re
        import time as _time
        _temp = temp_dir or _tempfile.gettempdir()
        _our_mei = os.path.normcase(our_mei or getattr(sys, "_MEIPASS", "") or "")
        if not _our_mei:
            return removed  # belt-and-suspenders: never sweep when we can't identify ourselves
        now = _time.time() if now is None else now
        # Skip any _MEI folder modified in the last 5 minutes. A concurrent
        # NanoBanana launch is actively extracting into its own _MEI and any
        # rmtree we do there will corrupt its runtime (e.g. "ModuleNotFoundError:
        # No module named 'unicodedata'" mid-import). 5 minutes is well past
        # any reasonable PyInstaller extraction + run-to-stable window.
        FRESH_WINDOW_SEC = 300
        for _name in os.listdir(_temp):
            _half_done = bool(_re.match(r"^_MEI[0-9a-fA-F]+\.nbdel$", _name))
            if not (_half_done or _re.match(r"^_MEI[0-9a-fA-F]+$", _name)):
                continue
            _path = os.path.join(_temp, _name)
            if os.path.normcase(_path) == _our_mei:
                continue
            if not os.path.isdir(_path):
                continue
            try:
                mtime = os.path.getmtime(_path)
                if now - mtime < FRESH_WINDOW_SEC:
                    # Might be another live NanoBanana process - leave alone.
                    continue
            except OSError:
                continue
            _gone = _path
            if not _half_done:
                # In use? Every running onefile app has its pythonXY.dll loaded from its own folder, and
                # Windows refuses to delete a loaded DLL. A rename alone does not tell: a loaded DLL with no
                # open file handle does not stop it (reviewed 2026-11-24 - it only worked because pywebview
                # keeps .NET files open). Only the versioned DLL is tried: python3.dll may be unloaded in a
                # live app that needs it later. Deleting it from a dead folder costs nothing - it goes anyway.
                _in_use = False
                try:
                    for _dll in os.listdir(_path):
                        if _re.match(r"^python3\d+\.dll$", _dll, _re.I):
                            try:
                                os.remove(os.path.join(_path, _dll))
                            except OSError:
                                _in_use = True
                            break
                except OSError:
                    _in_use = True
                if _in_use:
                    continue
                _gone = _path + ".nbdel"
                try:
                    os.rename(_path, _gone)
                except OSError:
                    continue      # a running app holds it - leave the whole folder alone
            try:
                _shutil.rmtree(_gone, ignore_errors=True)
                if not os.path.exists(_gone):
                    removed.append(_path)
            except Exception:
                pass
    except Exception as _e:
        print(f"  _MEI sweep: {_e}")
    return removed


# --- Auto-update attempt bookkeeping ---------------------------------------
# The boot check applies an available update AUTOMATICALLY (the user only has
# to close and reopen the app). That convenience needs a loop guard: if a swap
# keeps failing for reasons we cannot control (AV quarantine, a sync client
# holding the file, read-only folder), a blind auto-apply would re-download and
# restart on every launch forever. So we count attempts per target version:
#   - attempt 1..MAX  -> auto-apply silently
#   - beyond MAX      -> stop auto-applying, fall back to the manual dialog
#   - reached target  -> state cleared, budget resets for the next version
#
# The state itself lives in updater.py so app.py can refund an attempt that was
# spent on a non-fault outcome (asset still uploading) without importing this
# module - launcher is the frozen entry point and re-importing it would re-run
# its module-level side effects.
def _auto_update_attempts(target):
    from updater import auto_update_attempts
    return auto_update_attempts(target)


def _bump_auto_update_attempts(target):
    from updater import bump_auto_update_attempts
    return bump_auto_update_attempts(target)


def _clear_auto_update_state():
    from updater import clear_auto_update_state
    clear_auto_update_state()


def _auto_update_max_attempts():
    try:
        from updater import AUTO_UPDATE_MAX_ATTEMPTS as _m
        return _m
    except Exception:
        return 2


# --- Close flow state ---
_force_close = False
_window = None


def _slow_start_trace(after_s=15):
    """A start that hangs left nothing to look at (2026-12-29: 30 s without CPU while loading the app, then it gave
    up; the next start was fine). When it takes longer than after_s, write where every thread stands into
    slow_start.txt in the data folder. Returns the function to call once the server answers."""
    try:
        import faulthandler
        folder = os.environ.get("NANOBANANA_DATA_DIR") or os.path.join(os.path.expanduser("~"), _ed.DATA_DIRNAME)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "slow_start.new")
        f = open(path, "w", encoding="utf-8")
        f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
        f.flush()
        head = os.path.getsize(path)
        faulthandler.dump_traceback_later(after_s, repeat=True, file=f)
    except Exception:
        return lambda: None

    def finish():
        try:
            faulthandler.cancel_dump_traceback_later()
            f.close()
            if os.path.getsize(path) > head:
                os.replace(path, os.path.join(folder, "slow_start.txt"))
            else:
                os.remove(path)
        except Exception:
            pass
    return finish


def is_port_in_use(port):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.bind(("127.0.0.1", port))
        s.close()
        return False
    except OSError:
        return True


# --- Single-instance guard via a named Win32 mutex.
# If another NanoBanana is already running, focus its window and exit silently.
_instance_mutex_handle = None

_VIEWER_SEQ = [0]


def _window_url(path):
    """Every window this launcher makes opens app.window_url(path): in the personal edition it carries the
    window token in the address fragment - the only way a page there gets it."""
    import app as _a
    return _a.window_url(path)


def _ask_running_app_back_to_main():
    """The running instance shows only its mini window: ask it, over its own HTTP API, to bring the main window
    back (the same route as the main window's button). Print strings stay ASCII (rule 11)."""
    try:
        import json as _json
        import re as _re
        import urllib.request as _u
        if _ed.PERSONAL:
            # No token in the page there: the one route that only brings the main window back.
            req = _u.Request(APP_URL + "/api/back-to-main", method="POST", data=b"{}",
                             headers={"Content-Type": "application/json"})
            return bool(_json.loads(_u.urlopen(req, timeout=5).read()).get("shown"))
        st = _json.loads(_u.urlopen(APP_URL + "/api/mini/visible", timeout=3).read())
        if not st.get("visible"):
            return False
        html = _u.urlopen(APP_URL + "/", timeout=3).read().decode("utf-8", "replace")
        m = _re.search(r'name="nb-csrf" content="([^"]+)"', html)
        if not m:
            return False
        req = _u.Request(APP_URL + "/api/mini/toggle", method="POST", data=b"{}",
                         headers={"Content-Type": "application/json", "X-NB-Token": m.group(1)})
        _u.urlopen(req, timeout=5).read()
        return True
    except Exception as e:
        print(f"  ask running app for its main window: {e}")
        return False


def _focus_existing_nanobanana_window():
    """Bring any already-running NanoBanana window to the front.

    History:
      - FindWindowW(None, "NanoBanana") required an EXACT title match; the
        JS side mutates the title on project load ("NanoBanana - foo.json *"),
        so the exact match missed the window. Switched to EnumWindows +
        startswith("NanoBanana") title check.
      - SetForegroundWindow + AllowSetForegroundWindow(ASFW_ANY) alone
        still fails silently when the running instance is minimized /
        covered / on another virtual desktop. Windows' foreground-stealing
        rules require the calling process to either own the current
        foreground or share an input queue with whoever does. v2206 uses
        the classic AttachThreadInput trick: attach our thread's input
        queue to the foreground window's thread, then the focus calls
        succeed; detach afterward. Also runs a multi-step focus sequence
        (ShowWindow / SetWindowPos / BringWindowToTop / SetForegroundWindow /
        SetActiveWindow / SetFocus) because different Windows builds
        respect different members of that list.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        found_hwnd = [0]

        def _cb(hwnd, _lparam):
            try:
                # IsWindowVisible is False for windows explicitly hidden via
                # ShowWindow(SW_HIDE). Minimized windows still return True,
                # which is what we want. But guard with IsWindow too in case
                # the handle is stale.
                if not user32.IsWindow(hwnd):
                    return True
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                # Not the mini window: it is topmost, so it comes first in the
                # enumeration and would be "focused" instead of the app.
                if _ed.is_own_main_title(buf.value):
                    found_hwnd[0] = hwnd
                    return False  # stop enumeration
            except Exception:
                pass
            return True

        user32.EnumWindows(EnumWindowsProc(_cb), 0)
        hwnd = found_hwnd[0]
        if not hwnd:
            # No main window on screen: the running app may be showing only its
            # mini window (the main window is hidden, taskbar too). Ask it to
            # bring the main window back - launching the app again means "show me
            # the app", and NanoBanana has no tray icon to do that from.
            return _ask_running_app_back_to_main()

        SW_RESTORE = 9
        SW_SHOW = 5
        HWND_TOP = 0
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_SHOWWINDOW = 0x0040

        # If minimized or hidden, unminimize / show first.
        try:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            else:
                user32.ShowWindow(hwnd, SW_SHOW)
        except Exception:
            pass

        # Belt-and-suspenders: permit any caller to steal foreground.
        try:
            user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
        except Exception:
            pass

        # AttachThreadInput bypass for foreground-stealing rules. We attach
        # our input queue to the current foreground window's owning thread,
        # which lets SetForegroundWindow actually succeed. Without this
        # step, on a cold-click from Explorer the focus calls silently
        # fail when the target is buried / minimized / on another desktop.
        fg_hwnd = user32.GetForegroundWindow()
        fg_pid = wintypes.DWORD(0)
        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(fg_pid)) if fg_hwnd else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
            # Multi-step focus. Each Win32 release picks a different subset
            # of these to honor; running all of them is the empirically
            # reliable approach pywebview / Qt / Electron use.
            try:
                user32.SetWindowPos(
                    hwnd, HWND_TOP, 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW,
                )
            except Exception:
                pass
            try:
                user32.BringWindowToTop(hwnd)
            except Exception:
                pass
            try:
                user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
            try:
                user32.SetActiveWindow(hwnd)
            except Exception:
                pass
            try:
                user32.SetFocus(hwnd)
            except Exception:
                pass
        finally:
            if attached:
                try:
                    user32.AttachThreadInput(fg_tid, cur_tid, False)
                except Exception:
                    pass

        # Final fallback: if the target is still not foreground (e.g. the
        # user switched desktops mid-call), flash the taskbar button so
        # they at least SEE that we tried to open it.
        try:
            if user32.GetForegroundWindow() != hwnd:
                FLASHW_ALL = 0x00000003
                FLASHW_TIMERNOFG = 0x0000000C
                class FLASHWINFO(ctypes.Structure):
                    _fields_ = [
                        ("cbSize", wintypes.UINT),
                        ("hwnd", wintypes.HWND),
                        ("dwFlags", wintypes.DWORD),
                        ("uCount", wintypes.UINT),
                        ("dwTimeout", wintypes.DWORD),
                    ]
                info = FLASHWINFO(
                    ctypes.sizeof(FLASHWINFO), hwnd,
                    FLASHW_ALL | FLASHW_TIMERNOFG, 5, 0,
                )
                user32.FlashWindowEx(ctypes.byref(info))
        except Exception:
            pass
        return True
    except Exception as e:
        print(f"  focus existing window failed: {e}")
        return False


def acquire_single_instance():
    global _instance_mutex_handle
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        ERROR_ALREADY_EXISTS = 183
        # CRITICAL: use_last_error=True + ctypes.get_last_error() is the
        # only reliable way to read Windows' last-error from ctypes. The
        # default ctypes.windll.kernel32 doesn't preserve GetLastError()
        # across the Python<->C boundary, so ERROR_ALREADY_EXISTS could
        # come back as 0 and we'd treat a second launch as the first.
        # That's what caused the "two windows + port-5656-in-use error"
        # symptom on a second double-click.
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        _instance_mutex_handle = kernel32.CreateMutexW(
            None, False, _ed.MUTEX_NAME
        )
        err = ctypes.get_last_error()
        if err == ERROR_ALREADY_EXISTS:
            # RETRY WINDOW: the first instance may have already acquired the
            # mutex but not yet created its pywebview window (PyInstaller
            # extraction + Flask + WebView2 init takes 3-5s on first launch).
            # Without this loop, the second click during that window would
            # silently exit because EnumWindows couldn't find a
            # "NanoBanana..." titled window yet. Poll every 200ms for up
            # to 4 seconds so the user's second click eventually focuses
            # the original once its window appears.
            for _ in range(20):  # 20 * 200ms = 4.0s
                if _focus_existing_nanobanana_window():
                    return False
                time.sleep(0.2)
            # Still no visible window after 4s — original is stuck or
            # dying. Exit silently either way.
            return False
        return True
    except Exception as e:
        print(f"  single-instance check failed: {e}")
        return True  # don't block launch on Win32 errors


def check_webview2_installed():
    """WebView2 Evergreen Runtime is required on Win10. Detect via registry
    (matches Microsoft's own recommended check). Returns True if installed."""
    if sys.platform != "win32":
        return True
    try:
        import winreg
        paths = [
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
            (winreg.HKEY_CURRENT_USER,
             r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
        ]
        for hive, path in paths:
            try:
                with winreg.OpenKey(hive, path) as k:
                    v, _ = winreg.QueryValueEx(k, "pv")
                    if v and v != "0.0.0.0":
                        return True
            except OSError:
                continue
        return False
    except Exception:
        return True  # if we can't tell, assume OK


def wait_for_server(host, port, timeout=30, alive=None):
    """alive: tells whether the server thread still runs - once it has died there is nothing to wait for."""
    start = time.time()
    while time.time() - start < timeout:
        if alive is not None and not alive():
            return False
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except (ConnectionRefusedError, OSError):
            time.sleep(0.3)
    return False


def show_error_and_exit(title, message):
    """Show an error messagebox and exit."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)  # MB_ICONERROR
    except Exception:
        print(f"ERROR: {title}\n{message}")
    sys.exit(1)


# There is no "API credentials missing" check here any more. Keys come from the
# key server after the window is up (app._init_keys), and a PC without them shows
# its approval number on screen. The old check aborted before the window — and
# before the update check — so a PC without environment keys could never start,
# let alone update itself out of the problem.


class JsApi:
    """Bridge exposed to JavaScript via window.pywebview.api"""
    def force_close(self):
        global _force_close, _window
        print("  JS -> force_close()")
        _force_close = True
        try:
            from app import cleanup as app_cleanup
            app_cleanup()
        except Exception as e:
            print(f"  cleanup error: {e}")
        if _window is not None:
            try:
                _window.destroy()
            except Exception as e:
                print(f"  destroy error: {e}")

    def cleanup_temp(self):
        try:
            from app import cleanup as app_cleanup
            app_cleanup()
        except Exception as e:
            print(f"  cleanup_temp error: {e}")

    def open_viewer(self, filepath, cmp=None):
        """Open the image viewer as a SINGLE reusable pywebview window.
        If a viewer window is already open, swap its content to the new image
        (load_url) instead of stacking another window. Dead handles (user
        closed the window; pywebview keeps them listed) are skipped.
        cmp: optional second image path -> the viewer boots in split-compare
        mode (two panes, same scale)."""
        print(f"  JS -> open_viewer({filepath!r})")
        try:
            import urllib.parse
            encoded = urllib.parse.quote(filepath, safe="")
            viewer_path = f"/viewer?path={encoded}"
            # Pin the viewer to the project that opened it. Without this it
            # reads whichever tab is active, so switching tabs in the main
            # window would swap the viewer's image list mid-review.
            try:
                from app import shared as _shared
                if _shared.active_pid:
                    viewer_path += "&pid=" + urllib.parse.quote(_shared.active_pid, safe="")
            except Exception:
                pass
            title = os.path.basename(filepath) or "Image Viewer"
            if cmp:
                viewer_path += "&cmp=" + urllib.parse.quote(cmp, safe="")
                title = f"{title} vs {os.path.basename(cmp)}"
            if _ed.PERSONAL:
                # The personal address ends in the token fragment (#nbt=), which nb_token.js takes off: the
                # same picture again would differ only in the fragment and WebView2 would not reload. A
                # one-off value makes every open a real load (the company address has no fragment).
                _VIEWER_SEQ[0] += 1
                viewer_path += "&_r=%d" % _VIEWER_SEQ[0]
            # The whole query first, the fragment last: anything after #nbt= never reaches the page's query.
            viewer_url = _window_url(viewer_path)
            for w in list(webview.windows):
                if w is _window:
                    continue
                try:
                    if not getattr(w, "_nb_viewer", False):
                        continue
                    # ALWAYS reload: the viewer navigates internally (wheel /
                    # arrows), so _nb_filepath goes stale — comparing it can
                    # skip the load and leave the WRONG image on screen.
                    w.load_url(viewer_url)
                    w._nb_filepath = filepath
                    try:
                        w.set_title(title)
                    except Exception:
                        pass
                    # Keep the window EXACTLY as the user left it — a
                    # maximized viewer must STAY maximized (restore() knocked
                    # it out of fullscreen and changed the canvas ratio).
                    # Only un-minimize, then just bring it to the front.
                    _wstate = ""
                    try:
                        _wstate = str(getattr(w.native, "WindowState", ""))
                    except Exception:
                        _wstate = ""
                    if "Minimized" in _wstate:
                        w.restore()
                    try:
                        w.native.Activate()
                    except Exception:
                        try:
                            w.show()
                        except Exception:
                            pass
                    return
                except Exception:
                    # Window is dead — move on and open a fresh one.
                    continue
            # Fresh preview window; the real geometry (90% of the main
            # window, centered over it) is applied post-show in PHYSICAL
            # pixels — DPI/monitor-proof.
            new_win = webview.create_window(
                title=title, url=viewer_url,
                width=1200, height=800,
                min_size=(600, 400),
                resizable=True,
            )
            try:
                new_win._nb_viewer = True
                new_win._nb_filepath = filepath
                new_win.events.shown += (lambda *a, w=new_win: _place_viewer_over_main(w))
            except Exception:
                pass
        except Exception as e:
            print(f"  open_viewer error: {e}")

    def open_prompt_popup(self, prompt, filename):
        """Open prompt text in a new pywebview window."""
        try:
            import urllib.parse, base64
            b64 = base64.b64encode((prompt or "").encode("utf-8")).decode("ascii")
            safe_name = urllib.parse.quote(filename or "prompt", safe="")
            url = _window_url(f"/prompt-popup?b64={b64}&name={safe_name}")
            webview.create_window(
                title=f"Prompt - {filename or ''}",
                url=url,
                width=600, height=420,
                resizable=True,
            )
        except Exception as e:
            print(f"  open_prompt_popup error: {e}")

def _place_viewer_over_main(win):
    """Size/position the freshly SHOWN viewer window to 90% of the MAIN
    window, centered over it — done post-creation with Win32 physical
    coordinates (GetWindowRect -> SetWindowPos). Doing this in logical units
    before creation broke on mixed-DPI/multi-monitor setups (viewer larger
    than the app on 4K, mis-placed on 2K)."""
    try:
        import ctypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)

        class RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        def _hwnd(w):
            h = w.native.Handle
            return h.ToInt32() if hasattr(h, "ToInt32") else int(h)

        r = RECT()
        if not user32.GetWindowRect(_hwnd(_window), ctypes.byref(r)):
            return
        mw, mh = r.right - r.left, r.bottom - r.top
        if mw < 300 or mh < 200:
            return
        vw = max(600, int(mw * 0.9))
        vh = max(420, int(mh * 0.9))
        x = r.left + (mw - vw) // 2
        y = r.top + (mh - vh) // 2
        SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
        user32.SetWindowPos(_hwnd(win), 0, x, y, vw, vh,
                            SWP_NOZORDER | SWP_NOACTIVATE)
    except Exception:
        pass


def _set_close_requested_flag():
    try:
        from app import state
        state.close_requested = True
    except Exception as e:
        print(f"  flag set error: {e}")


def on_closing():
    global _force_close
    print(f"  on_closing fired, force={_force_close}")
    if _force_close:
        return True
    _set_close_requested_flag()
    return False


def start_flask_server(port):
    from app import app, init_app
    import logging
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    threading.Thread(target=init_app, daemon=True).start()
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True, use_reloader=False)


def _run_as_updater(target_path):
    """Run as the updater child process. We were spawned as
    `NanoBanana.new.exe --updater <target_path>`. Our job:
      1. Wait for the old NanoBanana.exe at target_path to release its
         file handle (old process exiting)
      2. Atomically copy our own bytes to target_path
      3. Launch target_path as a normal app
      4. Exit — our extraction folder gets cleaned up naturally

    Because we're a separately-spawned process with our OWN PyInstaller
    extraction, we don't inherit the parent's _MEIPASS2 env var, we're
    not running from a bat script, and we can use Python's full
    shutil/subprocess toolbox instead of fighting cmd.exe quirks.
    """
    import time
    import shutil
    import subprocess as _sub
    our_path = sys.executable
    log_path = os.path.join(
        os.environ.get("TEMP", os.path.expanduser("~")),
        _ed.UPDATE_LOG,
    )

    def _log(msg):
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
        except Exception:
            pass
        print(msg)

    _log(f"=== --updater start ===")
    _log(f"  our_path={our_path}")
    _log(f"  target  ={target_path}")

    # Wait for target to be unlocked. CRITICAL: on Windows, a running EXE
    # can still be RENAMED (os.replace source), but it CANNOT be OVERWRITTEN
    # by os.replace as the destination. An earlier version probed with
    # `os.replace(target, probe)` which always succeeded and gave a false
    # "it's unlocked" signal — then the real replace call to OVERWRITE
    # the running EXE hit AccessDenied.
    #
    # The correct probe: attempt to open target_path in append-write mode.
    # If the EXE is currently executing, Windows denies write access; once
    # the parent has truly exited the open succeeds.
    target_dir = os.path.dirname(target_path)
    target_unlocked = False
    for i in range(30):
        try:
            if not os.path.exists(target_path):
                target_unlocked = True
                break
            with open(target_path, "ab"):
                pass
            target_unlocked = True
            break
        except (OSError, PermissionError):
            time.sleep(1)

    if not target_unlocked:
        _log("  target still locked after 30s - force-killing by name")
        try:
            _sub.run(
                ["taskkill", "/F", "/IM", os.path.basename(target_path)],
                timeout=5, creationflags=0x08000000,  # CREATE_NO_WINDOW
            )
        except Exception as e:
            _log(f"  taskkill failed: {e}")
        time.sleep(2)

    # Copy ourselves to target via a temp file + atomic replace.
    # Retry the os.replace specifically on AccessDenied — even after our
    # probe confirmed writability, the OS sometimes takes a beat longer to
    # fully release the image handle after a process exits.
    tmp = target_path + ".replacing"
    try:
        _log(f"  copy self -> {tmp}")
        shutil.copy2(our_path, tmp)
        replaced = False
        for attempt in range(20):
            try:
                _log(f"  os.replace attempt {attempt+1}: {tmp} -> {target_path}")
                os.replace(tmp, target_path)
                replaced = True
                break
            except PermissionError as pe:
                _log(f"  replace denied (attempt {attempt+1}): {pe}")
                if attempt < 19:
                    time.sleep(1)
                    # After a few tries, escalate to taskkill
                    if attempt == 5:
                        _log("  escalating to taskkill")
                        try:
                            _sub.run(
                                ["taskkill", "/F", "/IM", os.path.basename(target_path)],
                                timeout=5, creationflags=0x08000000,
                            )
                        except Exception:
                            pass
                        time.sleep(2)
        if not replaced:
            raise RuntimeError("os.replace never succeeded after 20 retries")
    except Exception as e:
        _log(f"  FAIL copy/replace: {e}")
        try: os.remove(tmp)
        except Exception: pass
        # The existing target was not touched, so launching it should work.
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                0,
                f"업데이트 적용 실패:\n{e}\n\n기존 버전으로 실행합니다.",
                _ed.APP_TITLE, 0x10,
            )
        except Exception: pass
        try:
            _sub.Popen(
                [target_path],
                cwd=target_dir,
                creationflags=0x00000008 | 0x08000000,  # DETACHED | NO_WINDOW
                close_fds=True,
            )
        except Exception: pass
        sys.exit(1)

    # Clean up our own file (NanoBanana.new.exe) — we can't delete ourselves
    # while running, but the launched target's next startup will do it via
    # orphan cleanup. Just launch and exit.
    _log(f"  launching {target_path}")
    try:
        _sub.Popen(
            [target_path],
            cwd=target_dir,
            creationflags=0x00000008 | 0x08000000,  # DETACHED | NO_WINDOW
            close_fds=True,
        )
        _log("  launched OK")
    except Exception as e:
        _log(f"  launch failed: {e}")
    sys.exit(0)


def main():
    global _window

    # --updater mode: we were invoked as NanoBanana.new.exe to do the swap.
    # Check BEFORE any UI / Flask / mutex work — this is a short-lived
    # headless helper process.
    if len(sys.argv) >= 3 and sys.argv[1] == "--updater":
        return _run_as_updater(sys.argv[2])

    print("=" * 50)
    print("  NanoBanana - AI Image Studio")
    print("=" * 50)

    # Single-instance guard - silently focus existing window if one is running.
    # NOTE: keep the log strings ASCII-only. On Korean Windows a --windowed
    # PyInstaller build can leave sys.stdout stuck on cp949 even after we
    # reconfigure, and a single em-dash in this print used to crash the
    # EXE before main() could hand off to the webview window.
    if not acquire_single_instance():
        print("  Another instance is already running - focused and exiting.")
        sys.exit(0)

    # Warn (don't abort) if installed under Program Files. The auto-updater
    # can't overwrite the EXE there without UAC, so a user stuck there would
    # silently stay on an old version forever.
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        try:
            exe_real = os.path.realpath(sys.executable)
            for root in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
                if not root:
                    continue
                try:
                    if os.path.commonpath([exe_real, os.path.realpath(root)]) == os.path.realpath(root):
                        import ctypes
                        ctypes.windll.user32.MessageBoxW(
                            0,
                            "NanoBanana이 Program Files에 설치되어 있어요.\n\n"
                            "이 위치에서는 자동 업데이트가 작동하지 않습니다.\n"
                            "바탕화면 같은 일반 폴더로 EXE를 옮긴 뒤 다시 실행해주세요.",
                            _ed.APP_TITLE, 0x30,
                        )
                        break
                except ValueError:
                    continue
        except Exception as e:
            print(f"  Program Files check: {e}")

    # WebView2 presence check — friendly message if absent.
    if not check_webview2_installed():
        try:
            import ctypes
            MB_OK = 0x00
            MB_ICONWARN = 0x30
            result = ctypes.windll.user32.MessageBoxW(
                0,
                "Microsoft Edge WebView2 런타임이 필요합니다.\n\n"
                "https://go.microsoft.com/fwlink/p/?LinkId=2124703 에서\n"
                "다운로드해 설치한 뒤 앱을 다시 실행해주세요.",
                _ed.APP_TITLE,
                MB_OK | MB_ICONWARN,
            )
        except Exception:
            pass
        sys.exit(1)

    # Port collision fallback. If the single-instance mutex check somehow
    # missed (ctypes GetLastError quirk, session isolation, etc.), the port
    # being in use is an equally valid signal that another NanoBanana is
    # running. Focus its window and exit quietly instead of showing a
    # scary "port 5656 in use" error to the user.
    if is_port_in_use(PORT):
        print("  Port busy - assuming another instance is running; focusing it.")
        try:
            _focus_existing_nanobanana_window()
        except Exception:
            pass
        sys.exit(0)

    # Async update check — all it does now is PUSH the result to the frontend
    # event queue. The UI (app.js) handles showing the prompt, confirming
    # with the user, and triggering /api/apply-update. Getting out of the
    # Win32 MessageBox business entirely means no more "why didn't the
    # popup appear?" flakiness — the check result always lands on the
    # event stream that the frontend polls every 800ms.
    def _bg_update_check():
        try:
            _sweep_stale_mei()
        except Exception:
            pass
        try:
            time.sleep(2)
            from updater import check_for_update
            has_update, current, remote = check_for_update()
            print(f"  Local={current}  Remote={remote}  HasUpdate={has_update}")
            try:
                from app import state
                auto = False
                if not remote:
                    msg = f"Update check failed (local {current}) - network blocked?"
                    kind = "error"
                elif remote == current:
                    msg = f"Already on latest version ({current})"
                    kind = "current"
                    # We are ON the target -> a previous auto-apply succeeded
                    # (or none was needed). Reset the attempt budget.
                    _clear_auto_update_state()
                elif has_update:
                    msg = f"Update available: {current} -> {remote}"
                    kind = "available"
                    tried = _auto_update_attempts(remote)
                    _max = _auto_update_max_attempts()
                    if tried < _max:
                        n = _bump_auto_update_attempts(remote)
                        auto = True
                        state.log(f"Auto-installing update (attempt {n}/{_max})")
                    else:
                        # Auto path already failed twice for this version - stop
                        # restarting the user in a loop and let them decide.
                        state.log(f"Auto-install gave up after {tried} tries - asking the user")
                else:
                    msg = f"Local {current} >= remote {remote} (no update)"
                    kind = "ahead"
                    _clear_auto_update_state()
                state.log(msg)
                state.push_event({
                    # App-level, not project-level. During boot the project ids
                    # churn (starter tab created, session restored, starter
                    # removed) and the window's idea of the active project can
                    # disagree with the server's for a few seconds. A stamped
                    # update event lost that race and was silently dropped by
                    # the frontend pid filter - the auto-update then simply
                    # never happened (reproduced 2026-08-31, flaky since 0701).
                    "pid": None,
                    "type": "update_status",
                    "kind": kind,
                    "message": msg,
                    "current": current,
                    "remote": remote,
                    "has_update": bool(has_update),
                    # Frontend applies without asking when this is set.
                    "auto": bool(auto),
                })
            except Exception as e:
                print(f"  update_status push: {e}")
        except Exception as e:
            print(f"  Update check: {e}")

    # Auto-update check at every boot. This line was accidentally commented
    # out for a "NanoGPT prototype" in v2026-06-1201 and shipped that way
    # until v2026-07-2001 — every user on those builds got NO update popup
    # (manual footer-click still worked). Do not disable on main again.
    threading.Thread(target=_bg_update_check, daemon=True).start()

    # Start Flask server
    print(f"  Starting server on {APP_URL}")
    trace_done = _slow_start_trace()
    server = threading.Thread(target=start_flask_server, args=(PORT,), daemon=True)
    server.start()

    print("  Waiting for server...")
    # 60 s, not 15: on a slow or busy PC loading alone can take longer than 15 s, and giving up looked like
    # "the app does not start" (2026-12-29).
    ready = wait_for_server("127.0.0.1", PORT, timeout=60, alive=server.is_alive)
    trace_done()
    if not ready:
        show_error_and_exit(_ed.APP_TITLE, "앱을 시작하지 못했습니다. 잠시 뒤 다시 켜 주세요.")
    print("  Server ready!")

    print("  Opening window...")
    js_api = JsApi()
    window_kwargs = dict(
        title=_ed.APP_TITLE,
        url=_window_url("/"),
        width=1500, height=920,
        min_size=(1000, 600),
        js_api=js_api,
    )
    _window = webview.create_window(**window_kwargs)
    _window.events.closing += on_closing

    # The mini window (v2026-11-1601): created hidden; the button beside the pin
    # shows it, and it shows by itself when this window is minimised and new work
    # comes in. It must close with this window - pywebview only ends the app
    # when every window is gone.
    # Made by US once this window is on screen (v2026-11-1901), not before
    # webview.start(): pywebview makes every window after the first from a thread
    # that gives the first one only 10 s to show (webview/__init__.py
    # _create_children, "Main window failed to load"). On a busy PC the start
    # took longer, the strip was silently never made, and its button then hung
    # 20 s and failed (2026-11-18 release smoke, twice; reproduced 11/19 with the
    # main window held back 12 s). Waiting for "shown" here has no deadline.
    if sys.platform == "win32":
        try:
            import app as _app_module
            import mini_window
            _window.events.closed += (lambda *a: mini_window.close())

            def _make_mini():
                try:
                    _window.events.shown.wait()
                    mini_window.start(_app_module, _window_url("/mini"), main_window=_window)
                except Exception as e:
                    print(f"  mini window: {e}")
            threading.Thread(target=_make_mini, daemon=True).start()
        except Exception as e:
            print(f"  mini window: {e}")

    # Force the pywebview window + taskbar icon on Windows.
    # `webview.start(icon=...)` is unreliable on WebView2; use Win32 instead.
    def _set_window_icon():
        if sys.platform != "win32" or not ICON_PATH:
            return
        try:
            import ctypes
            # Set AppUserModelID so Windows groups windows under our icon
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                _ed.APP_USER_MODEL_ID
            )
            # Find and set icon on the window handle
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x00000010
            LR_DEFAULTSIZE = 0x00000040
            WM_SETICON = 0x0080
            ICON_SMALL = 0
            ICON_BIG = 1

            user32 = ctypes.windll.user32
            # Load large (32x32) and small (16x16) icons
            hicon_big = user32.LoadImageW(
                None, ICON_PATH, IMAGE_ICON, 32, 32,
                LR_LOADFROMFILE | LR_DEFAULTSIZE
            )
            hicon_small = user32.LoadImageW(
                None, ICON_PATH, IMAGE_ICON, 16, 16,
                LR_LOADFROMFILE | LR_DEFAULTSIZE
            )

            def apply():
                try:
                    # Find our window by title
                    hwnd = user32.FindWindowW(None, _ed.APP_TITLE)
                    if hwnd:
                        if hicon_small:
                            user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, hicon_small)
                        if hicon_big:
                            user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, hicon_big)
                        return True
                except Exception as e:
                    print(f"  icon apply error: {e}")
                return False

            # Retry for up to 5s since window may not exist yet
            def retry_loop():
                for _ in range(50):
                    if apply():
                        print("  Window icon set")
                        return
                    time.sleep(0.1)
                print("  Could not find window to set icon")

            threading.Thread(target=retry_loop, daemon=True).start()
        except Exception as e:
            print(f"  icon setup error: {e}")

    _set_window_icon()
    webview.start(icon=ICON_PATH if ICON_PATH else None)
    print("  Goodbye!")


if __name__ == "__main__":
    main()
