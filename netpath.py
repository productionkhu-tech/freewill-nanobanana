"""Which network paths this app may touch (Windows).

Asking Windows about \\\\server\\share\\x is enough to make it contact `server` and offer the user's sign-in (an
NTLM answer that can be cracked offline). Paths like that arrive in places nobody looks at: a project file
someone sent, a picture dragged in from a web page. So before a path from such a place is checked or opened:

  fine       a local path or drive letter; a computer of this network (a plain name such as \\\\NAS, a private
             address, *.local); a server the user mapped as a drive or picked in a file dialog once
  not fine   anything else - a server somewhere on the internet

Only the text of the path is read here. Nothing in this file touches the network.
"""
import ipaddress
import json
import os
import re
import sys
import threading
import time

_IS_WIN = sys.platform == "win32"
_LAN_SUFFIXES = (".local", ".lan", ".internal", ".home.arpa")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")        # Tailscale and the like
_UNKNOWN = "?"                                        # a device path we cannot read: treated as outside
FILENAME = "net_hosts.json"

_lock = threading.Lock()
_picked = set()
_store = None
_mapped = (0.0, frozenset())


def host_of(path):
    """The server a path points at: "" for a local path, "?" for a device path that cannot be read."""
    if not isinstance(path, str) or not path:
        return ""
    s = path.replace("/", "\\")
    if s[:4] in ("\\\\?\\", "\\\\.\\", "\\??\\"):
        rest = s[4:]
        if rest[:4].upper() == "UNC\\":
            s = "\\\\" + rest[4:]
        elif re.match(r"[A-Za-z]:(\\|$)", rest) or rest[:7].lower() == "volume{":
            return ""
        else:
            return _UNKNOWN
    if not s.startswith("\\\\"):
        return ""
    host = s.lstrip("\\").split("\\", 1)[0]
    # \\server@SSL@5006\DavWWWRoot is WebDAV on that server
    host = host.split("@", 1)[0].strip().rstrip(".").lower()
    # Anything a server name cannot hold is not read as a name: \\;LanmanRedirector\evil.example\s goes to
    # evil.example, and a full-width dot can count as a dot. Letters of any language are fine (Korean PC names).
    return host if host and all(c.isalnum() or c in "-_.$ " for c in host) else _UNKNOWN


def _address(host):
    h = host
    if h.endswith(".ipv6-literal.net"):
        h = h[:-len(".ipv6-literal.net")].replace("-", ":").split("s", 1)[0]
    try:
        return ipaddress.ip_address(h.strip("[]"))
    except ValueError:
        return None


def _of_this_network(host):
    if host == _UNKNOWN:
        return False
    if host in ("localhost", "wsl.localhost"):
        return True
    ip = _address(host)
    if ip is not None:
        return ip.is_private or ip.is_loopback or ip.is_link_local or (ip.version == 4 and ip in _CGNAT)
    if "." not in host:
        # A plain name is only ever looked up here. A plain number (\\3232235777) is an address in disguise.
        return not re.fullmatch(r"0x[0-9a-f]+|\d+", host)
    own = (os.environ.get("USERDNSDOMAIN") or "").strip(".").lower()
    return host.endswith(_LAN_SUFFIXES) or bool(own and host.endswith("." + own))


def _mapped_hosts():
    """Servers behind this PC's mapped drive letters (asked from Windows' own table, not from the network)."""
    global _mapped
    if not _IS_WIN:
        return frozenset()
    at, hosts = _mapped
    if hosts is not None and at and time.monotonic() - at < 60:
        return hosts
    found = set()
    try:
        import ctypes
        get = ctypes.WinDLL("mpr").WNetGetConnectionW
        for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            n = ctypes.c_ulong(1024)
            buf = ctypes.create_unicode_buffer(1024)
            if get(c + ":", buf, ctypes.byref(n)) == 0:
                h = host_of(buf.value)
                if h and h != _UNKNOWN:
                    found.add(h)
    except Exception:
        pass
    _mapped = (time.monotonic(), frozenset(found))
    return _mapped[1]


def is_outside(path):
    """True: this path leads to a server outside this network that the user never picked. Do not touch it."""
    if not _IS_WIN:
        return False
    host = host_of(path)
    if not host or _of_this_network(host):
        return False
    with _lock:
        if host in _picked:
            return False
    return host not in _mapped_hosts()


def exists(path):
    """os.path.exists for a path that came from a file or from a web page."""
    return bool(path) and isinstance(path, str) and not is_outside(path) and os.path.exists(path)


def trust(path):
    """The user chose this path themselves (file dialog, Explorer, typed folder): its server is fine from now on."""
    host = host_of(path) if _IS_WIN else ""
    if not host or host == _UNKNOWN or _of_this_network(host):
        return
    with _lock:
        if host in _picked:
            return
        _picked.add(host)
        _write()


def load(data_dir):
    """Read the remembered servers. False the very first time (no file yet) - the caller may then trust what was
    already open before this check existed."""
    global _store
    with _lock:
        _store = os.path.join(data_dir, FILENAME)
        try:
            with open(_store, "r", encoding="utf-8") as f:
                kept = {str(h).lower() for h in json.load(f) if isinstance(h, str)}
            early = _picked - kept          # picked before this ran
            _picked.update(kept)
            if early:
                _write()
            return True
        except FileNotFoundError:
            _write()
            return False
        except Exception:
            return True


def _write():
    if not _store:
        return
    try:
        os.makedirs(os.path.dirname(_store), exist_ok=True)
        tmp = _store + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sorted(_picked), f)
        os.replace(tmp, _store)
    except Exception:
        pass
