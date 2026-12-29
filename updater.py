# -*- coding: utf-8 -*-
"""
NanoBanana Auto-Updater — whole-EXE swap approach.

Strategy:
  1. On launch, compare local VERSION (embedded in the EXE bundle) with the
     VERSION file on the main branch on GitHub.
  2. If newer, download the new NanoBanana.exe from the matching GitHub
     Release asset, save it next to the current EXE as `NanoBanana.new.exe`.
  3. Write a tiny .bat next to the EXE that: waits for the current EXE to
     exit, deletes old EXE, renames new EXE in its place, then launches it.
  4. Spawn that .bat detached, then sys.exit(0) so the EXE handle is released.
  5. The .bat does the swap and starts the fresh EXE. On next launch the
     bundled VERSION inside the new EXE matches the remote → no more prompt.

Why this replaces the old overlay approach:
  - No more <EXE_dir>/user_updates/ directory to manage or migrate
  - VERSION lives in exactly one place: inside the EXE
  - No "last_seen" migration hacks, no path-priority chain
  - Helper script survives after python exits, so we don't need os.execv
"""

import os
import re
import sys
import json
import time
import hashlib
import shutil
import tempfile
import urllib.request
import urllib.error

import edition as _ed

# Where this edition updates from (the personal EXE has its own public release repo).
REPO = _ed.REPO
BRANCH = "main"
REMOTE_VERSION_URL = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/VERSION"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases"


class UpdateNotReady(Exception):
    """The release exists but its EXE asset is not downloadable yet.

    GitHub publishes a release the moment it is created, so /releases/latest
    starts advertising the new tag SECONDS BEFORE the 36MB asset finishes
    uploading (measured 4-5s per release on 2026-07-30). An app that checks in
    that window downloads from a URL that does not exist yet and gets a 404.
    That is not a broken update - it is an update that is not ready. Callers
    should stay quiet, keep the attempt budget intact, and simply try again on
    the next launch. (The publish procedure now uploads assets to a DRAFT
    release first, which closes the window at the source; this class keeps
    already-shipped clients safe regardless.)
    """


# --- Auto-update attempt bookkeeping ---------------------------------------
# Lives here (not in launcher.py) so BOTH the launcher (which decides whether
# to auto-apply) and app.py (which runs the install and may need to refund a
# non-fault attempt) can reach it without importing the launcher module - the
# launcher is the frozen entry point and re-importing it would re-run its
# module-level side effects.
AUTO_UPDATE_MAX_ATTEMPTS = 2


def auto_update_state_file():
    d = os.path.join(os.path.expanduser("~"), _ed.DATA_DIRNAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return os.path.join(d, "auto_update_state.json")


def auto_update_attempts(target):
    try:
        with open(auto_update_state_file(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if str(data.get("target", "")) != str(target):
            return 0
        return int(data.get("attempts", 0))
    except Exception:
        return 0


def _write_auto_update_attempts(target, n):
    try:
        p = auto_update_state_file()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"target": str(target), "attempts": int(n)}, f)
        os.replace(tmp, p)
    except Exception:
        pass


def bump_auto_update_attempts(target):
    n = auto_update_attempts(target) + 1
    _write_auto_update_attempts(target, n)
    return n


def refund_auto_update_attempt(target):
    """Give back an attempt consumed by a NON-fault outcome (asset not
    uploaded yet). Without this, two unlucky launches during publish windows
    would exhaust the budget and push the user to the manual dialog for a
    version that was never actually broken."""
    n = auto_update_attempts(target)
    if n > 0:
        _write_auto_update_attempts(target, n - 1)
    return max(0, n - 1)


def clear_auto_update_state():
    try:
        p = auto_update_state_file()
        if os.path.isfile(p):
            os.remove(p)
    except Exception:
        pass


def _version_tuple(v):
    """Turn a version string into a tuple of ints for robust comparison.
    String comparison of 'v2026-04-17' > 'v2026-04-9' happens to work today
    only because every segment is zero-padded. If the format ever shifts
    (e.g. a 3-digit NN suffix) string compare quietly breaks; tuple compare
    keeps doing the right thing."""
    nums = re.findall(r"\d+", v or "")
    try:
        return tuple(int(n) for n in nums)
    except ValueError:
        return tuple()


def _bundle_version_file():
    """VERSION inside the PyInstaller bundle — the only source of truth."""
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "VERSION")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")


def get_current_version():
    try:
        with open(_bundle_version_file(), "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return "v0000-00-0000"


def get_remote_version(max_attempts=3):
    """Fetch the latest release tag from the GitHub Releases API.

    PREVIOUSLY: we read raw.githubusercontent.com/.../main/VERSION. That
    endpoint goes through Fastly's CDN which can serve a STALE version of
    the file for several minutes after a push. Symptom: we push v1736,
    upload its release asset, a user clicks "check update" seconds later,
    the raw file still returns v1735, our app says "Already on latest
    version" even though we literally just released a new one.

    The Releases API (/releases/latest) is consistent with reality
    immediately after the upload completes, so that's what we use now.
    Falls back to the raw URL only if the API is unreachable.
    """
    last_err = None
    urls = [
        # Primary: the Releases API — authoritative, no CDN caching.
        (f"https://api.github.com/repos/{REPO}/releases/latest", "api"),
        # Fallback: the raw VERSION file. May be stale but better than
        # nothing if api.github.com is blocked.
        (REMOTE_VERSION_URL, "raw"),
    ]
    for i in range(max_attempts):
        for url, kind in urls:
            try:
                headers = {
                    "User-Agent": "NanoBanana-Updater",
                    "Cache-Control": "no-cache",
                    "Pragma": "no-cache",
                }
                if kind == "api":
                    headers["Accept"] = "application/vnd.github+json"
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=15) as resp:
                    body = resp.read().decode("utf-8")
                    if kind == "api":
                        data = json.loads(body)
                        tag = (data.get("tag_name") or "").strip()
                        if tag:
                            return tag
                        raise IOError("empty tag in release API response")
                    else:
                        v = body.strip()
                        if v:
                            return v
                        raise IOError("empty raw VERSION response")
            except Exception as e:
                last_err = e
                print(f"  remote version fetch attempt {i+1}/{max_attempts} via {kind} failed: {e}")
        if i < max_attempts - 1:
            time.sleep(2 ** i)  # 1s, 2s, 4s
    raise last_err if last_err else IOError("remote version fetch failed")


def check_for_update():
    """Returns (has_update, current, remote).
    On fetch failure returns (False, current, "") so the launcher can log
    the difference between "up to date" and "couldn't even reach GitHub"."""
    current = get_current_version()
    try:
        remote = get_remote_version()
    except Exception as e:
        print(f"  remote version fetch failed: {e}")
        # Signal "unknown" (not "same") with an empty remote so the caller
        # can distinguish a network failure from genuinely being up to date.
        return False, current, ""
    if not remote or remote == current:
        return False, current, remote
    cur_t = _version_tuple(current)
    rem_t = _version_tuple(remote)
    has_update = bool(rem_t) and rem_t > cur_t
    return has_update, current, remote


def asset_names():
    """This edition's release assets: (exe, sha256 sidecar)."""
    return _ed.EXE_STEM + ".exe", _ed.EXE_STEM + ".exe.sha256"


def temp_names(exe_dir):
    """Where the swap puts the downloaded EXE and the replaced one (next to the running EXE).
    Company: NanoBanana.new.exe / NanoBanana.exe.old, exactly as before."""
    return (os.path.join(exe_dir, _ed.EXE_STEM + ".new.exe"),
            os.path.join(exe_dir, _ed.EXE_STEM + ".exe.old"))


def _find_release_assets(version_tag):
    """Return (exe_url, expected_sha256) for the release at `version_tag`.
    If the release body contains a line like "sha256: <hex>" or there's a
    NanoBanana.exe.sha256 asset, that hash is returned and verified after
    download. Otherwise returns empty sha — size-only validation."""
    exe_url = ""
    sha_url = ""
    inline_sha = ""
    exe_name, sha_name = asset_names()
    try:
        req = urllib.request.Request(
            f"{RELEASES_API}/tags/{version_tag}",
            headers={
                "User-Agent": "NanoBanana-Updater",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for asset in data.get("assets", []):
            name = asset.get("name", "").lower()
            if name == exe_name.lower():
                exe_url = asset.get("browser_download_url", "")
            elif name == sha_name.lower():
                sha_url = asset.get("browser_download_url", "")
        # Inline sha256 in release body (preferred, no second asset needed)
        body = (data.get("body") or "")
        m = re.search(r"(?:sha-?256|hash)\s*[:=]\s*([0-9a-fA-F]{64})", body, re.IGNORECASE)
        inline_sha = m.group(1).lower() if m else ""
    except Exception as e:
        # api.github.com can 403 on shared IPs (unauthenticated rate limit:
        # 60 req/hour PER IP — corporate NAT burns through it). The actual
        # release files live on /releases/download/ which has NO such limit,
        # and the URL is fully determined by the tag — construct it.
        print(f"  release API lookup failed ({e}); using constructed asset URLs")
    if not exe_url:
        exe_url = f"https://github.com/{REPO}/releases/download/{version_tag}/{exe_name}"
    if not sha_url and not inline_sha:
        sha_url = f"https://github.com/{REPO}/releases/download/{version_tag}/{sha_name}"
    # Fetch sidecar sha256 file if present
    remote_sha = ""
    for wait_s in (0, 2, 5):            # without this value the update is not installed, so one hiccup must not decide it
        if remote_sha or inline_sha or not sha_url:
            break
        time.sleep(wait_s)
        try:
            with urllib.request.urlopen(
                urllib.request.Request(sha_url, headers={"User-Agent": "NanoBanana-Updater"}),
                timeout=10,
            ) as r:
                txt = r.read().decode("utf-8", errors="replace").strip().split()
                if txt and re.fullmatch(r"[0-9a-fA-F]{64}", txt[0]):
                    remote_sha = txt[0].lower()
        except Exception:
            pass
    return exe_url, (inline_sha or remote_sha)


def _download_with_retry(url, dest_path, attempts=3, on_progress=None):
    """Stream download with retry. Calls on_progress(bytes_done, total)
    periodically so the UI can show a real progress bar during the ~10s
    download instead of just a spinner."""
    last_err = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "NanoBanana-Updater"})
            try:
                resp_cm = urllib.request.urlopen(req, timeout=120)
            except urllib.error.HTTPError as he:
                # 404 = the asset is not there (yet). Do not burn the remaining
                # retries on it: either we are inside the publish window, in
                # which case the next launch succeeds, or the release genuinely
                # has no EXE and retrying cannot help.
                if he.code == 404:
                    raise UpdateNotReady("asset not published yet (404)")
                raise
            with resp_cm as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                chunk_size = 1 << 15  # 32KB
                last_reported = 0
                with open(dest_path, "wb") as f:
                    while True:
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        # Throttle callbacks to ~20 updates over the whole
                        # download — calling into the Flask event queue
                        # every 32KB would spam the frontend.
                        if on_progress and (done - last_reported >= 512 * 1024 or done == total):
                            try:
                                on_progress(done, total)
                            except Exception:
                                pass
                            last_reported = done
            got = os.path.getsize(dest_path)
            if total and got != total:
                raise IOError(f"Short read: got {got}, expected {total}")
            return
        except UpdateNotReady:
            # Not a failure to retry - propagate so the caller can stay quiet
            # and keep the attempt budget intact.
            try:
                os.remove(dest_path)
            except Exception:
                pass
            raise
        except Exception as e:
            last_err = e
            print(f"  download attempt {i+1}/{attempts} failed: {e}")
            try:
                os.remove(dest_path)
            except Exception:
                pass
            time.sleep(min(2 ** i, 5))
    raise last_err if last_err else IOError("download failed")


def _sha256_of(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def apply_update_and_relaunch(version_tag, on_progress=None):
    """Download the new EXE, then spawn it in --updater mode so IT does
    the swap from a clean Python process. Returns True on success
    (caller must immediately os._exit(0)).

    This is a ground-up rewrite vs the pre-v1732 batch-script approach.
    Old design: write a .bat, rely on cmd.exe to rename/move/start the
    new EXE. That had endless problems on Korean Windows:
      - cp949 codepage mangling paths
      - _MEIPASS2 env var leaking through cmd to the new EXE
      - AV interrupting `start`, no real way to recover
      - visible cmd/find windows from tasklist checks
      - orphaned .old/.new.exe files when any step silently failed

    New design: the newly-downloaded EXE itself IS the updater. We spawn
    it with `NanoBanana.new.exe --updater <old_path>`, it waits for the
    old process to exit, atomically replaces the old file with its own
    bytes, and launches the result. No bat, no environment tricks, pure
    Python. Because the updater process has its own fresh _MEI extraction
    folder, the _MEIPASS2 issue can't exist.
    """
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Auto-update is only supported on the frozen EXE.")

    exe_path = sys.executable
    exe_dir = os.path.dirname(exe_path)

    # Program Files installs need UAC to overwrite themselves — refuse.
    pf1 = os.environ.get("ProgramFiles", "")
    pf2 = os.environ.get("ProgramFiles(x86)", "")
    exe_real = os.path.realpath(exe_path)
    for root in (pf1, pf2):
        if root and os.path.commonpath([exe_real, os.path.realpath(root)]) == os.path.realpath(root):
            raise RuntimeError(
                "Program Files에 설치되어 있어 자동 업데이트를 적용할 수 없습니다.\n"
                "바탕화면 같은 일반 폴더로 NanoBanana.exe를 옮긴 뒤 다시 실행해주세요."
            )

    url, expected_sha = _find_release_assets(version_tag)
    if not url:
        raise RuntimeError(f"No {asset_names()[0]} asset found for {version_tag}")
    if not expected_sha:
        # Without the value to compare with, the file is not installed - so it is not fetched either. Nothing is
        # wrong with this PC: the caller says "next time" and gives the attempt back.
        raise UpdateNotReady("no sha256 to check the download against")

    new_exe_path = temp_names(exe_dir)[0]
    print(f"  Downloading {version_tag} EXE...")
    _download_with_retry(url, new_exe_path, on_progress=on_progress)
    size = os.path.getsize(new_exe_path)
    if size < 1_000_000:
        try: os.remove(new_exe_path)
        except Exception: pass
        raise RuntimeError(f"Downloaded file too small ({size} bytes)")
    got_sha = _sha256_of(new_exe_path)
    if got_sha.lower() != expected_sha.lower():
        try: os.remove(new_exe_path)
        except Exception: pass
        raise RuntimeError(
            f"Hash mismatch: expected {expected_sha[:12]}..., got {got_sha[:12]}..."
        )
    print(f"  SHA256 verified")
    print(f"  Downloaded {size/1024/1024:.1f} MB")

    # Spawn the fresh EXE in --updater mode. Its own bootloader extracts
    # its own _MEI folder independently of ours. Pass a cleaned env so
    # even if something re-introduces _MEIPASS2 elsewhere, the new process
    # doesn't inherit it.
    DETACHED_PROCESS = 0x00000008
    CREATE_NO_WINDOW = 0x08000000
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    import subprocess
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith("_MEI")}
    print(f"  Spawning updater: {new_exe_path} --updater {exe_path}")
    subprocess.Popen(
        [new_exe_path, "--updater", exe_path],
        creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
        env=clean_env,
        cwd=exe_dir,
    )
    return True


# --- Back-compat helper ---
def run_update_check():
    """Legacy API — the launcher now calls check_for_update / apply_update_and_relaunch
    directly so it can show a Yes/No dialog. This remains only to keep any
    external callers working. Returns False (no silent auto-apply)."""
    has, _, _ = check_for_update()
    return has


# --- One-time cleanup: the old overlay directory ---
def cleanup_legacy_overlay():
    """Earlier releases populated <EXE_dir>/user_updates/ with a partial
    overlay. That directory is obsolete now — nuke it on every launch so
    the old code paths don't resurrect old files."""
    if not getattr(sys, "frozen", False):
        return
    try:
        overlay = os.path.join(os.path.dirname(sys.executable), "user_updates")
        if os.path.isdir(overlay):
            shutil.rmtree(overlay, ignore_errors=True)
            print("  removed legacy user_updates/")
    except Exception as e:
        print(f"  legacy cleanup error: {e}")
