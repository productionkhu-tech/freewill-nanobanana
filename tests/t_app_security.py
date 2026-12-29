# -*- coding: utf-8 -*-
"""What a web page, a project file or a cut-off PC must not be able to do to the app (2026-12-29).
usage: python tests/t_app_security.py [company|personal]   (both when left out; no network, no money)"""
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "personal"))
if len(sys.argv) < 2:
    rcs = []
    ps = [(e, subprocess.Popen([sys.executable, os.path.abspath(__file__), e], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)) for e in ("company", "personal")]
    for e, p in ps:
        out = p.communicate(timeout=300)[0].decode("utf-8", "replace")
        print("== %s\n%s" % (e, out if p.returncode else "\n".join(out.strip().splitlines()[-2:])))
        rcs.append(p.returncode)
    sys.exit(max(rcs))

from _h import FakeHTTP, check, done, isolate  # noqa: E402

ED = sys.argv[1]
P = isolate(ED)
from PIL import Image  # noqa: E402

import app as A  # noqa: E402
import atlas  # noqa: E402
import nb_gateway as G  # noqa: E402
import netpath as N  # noqa: E402
import updater as U  # noqa: E402
import vendors as V  # noqa: E402

A._init_keys = lambda: None
A.init_app()
A.shared.session_restoring = False
c = A.app.test_client()
tok = {"X-NB-Token": A.CSRF_TOKEN}


def req(path, method="GET", host="127.0.0.1:5656", token=True, body=None, **h):
    hd = dict(tok if token else {}, Host=host)
    hd.update({k.replace("_", "-"): v for k, v in h.items()})
    return c.open(path, method=method, headers=hd, json=body)


# ---------------------------------------------------------------- 1. a web site behind the request
for host in ("evil.example:5656", "127.0.0.1.evil.example:5656", "rebind.example", "0.0.0.0:5656", "[::1].evil.example"):
    for path in ("/", "/mini", "/api/version", "/viewer?path=x"):
        r = req(path, host=host)
        check("refused: Host %s %s" % (host, path), r.status_code == 403 and tok["X-NB-Token"].encode() not in r.data, r.status_code)
for host in ("127.0.0.1:5656", "localhost:5656", "127.0.0.1:35657", "[::1]:5656"):
    check("own address works: " + host, req("/", host=host).status_code == 200)
check("cross-site GET to /api is refused", req("/api/version", Sec_Fetch_Site="cross-site").status_code == 403)
check("cross-site with the right token is refused too", req("/api/project/save", "POST", body={}, Sec_Fetch_Site="cross-site").status_code == 403)
for v in ("same-origin", "same-site", "none"):
    check("Sec-Fetch-Site %s passes" % v, req("/api/version", Sec_Fetch_Site=v).status_code == 200)
check("no Sec-Fetch-Site (the connector, node) passes", req("/api/version").status_code == 200)
r = req("/")
check("no other site can frame the app", r.headers.get("X-Frame-Options") == "SAMEORIGIN"
      and "frame-ancestors 'self'" in (r.headers.get("Content-Security-Policy") or ""))
check("a write without the token is still refused", req("/api/project/save", "POST", token=False, body={}).status_code == 403)

# ---------------------------------------------------------------- 2. where a project may be written
victim = os.path.join(P["work"], "notes.txt")
open(victim, "w").write("mine")
for bad in (victim, os.path.join(P["work"], "x.bat"), victim + ":a.txt"):
    r = req("/api/project/save", "POST", body={"filepath": bad}).get_json()
    check("save refuses %s" % os.path.basename(bad), r.get("ok") is False and not os.path.exists(os.path.join(P["work"], "x.bat")))
check("the other file is untouched", open(victim).read() == "mine")
good = os.path.join(P["work"], "p1.json")
check("a .json is saved", req("/api/project/save", "POST", body={"filepath": good}).get_json().get("ok") and os.path.exists(good))

# ---------------------------------------------------------------- 3. network paths
OUT = ["\\\\evil.example\\s\\a.png", "//evil.example/s/a.png", "\\\\?\\UNC\\evil.example\\s\\a.png", "\\\\8.8.8.8\\s\\a.png",
       "\\??\\UNC\\evil.example\\s\\a", "\\\\evil.example@SSL\\DavWWWRoot\\a.png", "\\\\evil.example@8080\\a\\b.png",
       "\\\\134744072\\s\\a.png", "\\\\0x08080808\\s\\a", "\\\\.\\pipe\\x", "/\\evil.example\\s\\a.png", "\\\\evil.example.\\s\\a",
       "\\\\2001-4860-4860--8888.ipv6-literal.net\\s\\a", "\\\\;LanmanRedirector\\evil.example\\s\\a.png",
       "\\\\;LanmanRedirector\\;Z:0\\evil.example\\s\\a", "\\\\?\\UNC\\;LanmanRedirector\\evil.example\\s\\a",
       "\\\\evil\u3002example\\s\\a", "\\\\evil\uff0eexample\\s\\a"]
OK_ = ["C:\\a\\b.png", "D:/a/b.png", "\\\\NAS\\share\\a.png", "\\\\192.168.0.20\\s\\a.png", "\\\\10.1.2.3\\s\\a", "\\\\100.90.1.2\\s\\a",
       "\\\\?\\C:\\long\\a.png", "\\\\RaiDrive-user\\SFTP\\a.png", "\\\\nas.local\\s\\a", "\\\\\uae40\ub300\ub9ac-PC\\s\\a", "\\\\wsl.localhost\\Ubuntu\\a", "relative\\a.png", "/Users/me/a.png", "", None]
if sys.platform == "win32":
    for p in OUT:
        check("outside: " + p, N.is_outside(p))
    for p in OK_:
        check("fine: " + repr(p), not N.is_outside(p))
    # everything below must not even ask Windows about the path
    asked = []
    for mod, name in ((os.path, "exists"), (os.path, "isfile"), (os.path, "isdir"), (os.path, "realpath"), (os.path, "getsize"), (os.path, "getmtime"), (os, "stat"), (os, "makedirs")):
        real = getattr(mod, name)

        def spy(p, *a, _real=real, _name=name, **k):
            if isinstance(p, (str, os.PathLike)) and "evil" in str(p):
                asked.append((_name, str(p)))
                raise OSError("a test path was touched")
            return _real(p, *a, **k)
        setattr(mod, name, spy)
    real_open = Image.open
    Image.open = lambda fp, *a, **k: (asked.append(("Image.open", str(fp))) if "evil" in str(fp) else None) or real_open(fp, *a, **k)
    ev = OUT[0]
    q = "%5C%5Cevil.example%5Cs%5Ca.png"
    for path in ("/api/gallery/image?path=" + q, "/api/gallery/thumb?size=256&path=" + q):
        check("GET %s refused" % path.split("?")[0], req(path).status_code in (403, 404))
    for path, body in (("/api/refs/add-path", {"path": ev, "filepath": ev}), ("/api/gallery/use-as-ref", {"filepath": ev}),
                       ("/api/refs/replace-from-path/0", {"filepath": ev}), ("/api/projects/open", {"filepath": "\\\\evil.example\\s\\p.json"}),
                       ("/api/project/load", {"filepath": "\\\\evil.example\\s\\p.json"}), ("/api/gallery/open-explorer", {"filepath": ev}),
                       ("/api/copy-to-clipboard", {"filepath": ev}), ("/api/project/save", {"filepath": "\\\\evil.example\\s\\p.json"})):
        r = req(path, "POST", body=body)
        d = r.get_json(silent=True) or {}
        check("POST %s with an outside path" % path, r.status_code in (200, 400) and d.get("ok") is False, (r.status_code, str(d)[:80]))
    pic = os.path.join(P["work"], "pic.png")
    Image.new("RGB", (32, 32), "red").save(pic)
    proj = json.load(open(good, encoding="utf-8"))
    before_dir = A.state.output_dir
    proj.setdefault("ui_state", {}).update({"output_dir": "\\\\evil.example\\out", "ref_paths": [ev, pic]})
    proj["gallery_items"] = [{"filepath": ev}, {"filepath": pic, "gen_settings": {}}, {"filepath": victim}]
    bad_proj = os.path.join(P["work"], "sent.json")
    json.dump(proj, open(bad_proj, "w", encoding="utf-8"))
    ok, _ = A.state.load_project(bad_proj)
    check("a project with outside paths still opens", ok)
    check("its outside output folder is not taken", "evil" not in A.state.output_dir, A.state.output_dir)
    check("its own pictures are there", pic in A.state.gallery_items)
    check("its outside picture is not", ev not in A.state.gallery_items)
    check("the recent list answers", req("/api/project/recent").status_code == 200)
    check("no outside path was touched", not asked, asked[:4])
    # ... and what was left alone is still in the file after a save
    st = A.state
    check("the page is told which server", st.aside_hosts() == ["evil.example"], st.aside_hosts())
    again = os.path.join(P["work"], "again.json")
    st.save_project(again)
    d2 = json.load(open(again, encoding="utf-8"))
    check("saving keeps the outside card", ev in [i["filepath"] for i in d2["gallery_items"]] and pic in [i["filepath"] for i in d2["gallery_items"]])
    check("and the outside reference in its place", d2["ui_state"]["ref_paths"] == [ev, pic], d2["ui_state"]["ref_paths"])
    check("and the output folder", d2["ui_state"]["output_dir"] == "\\\\evil.example\\out")
    r = req("/api/projects/outside", "POST", body={"hosts": ["other.example"]}).get_json()
    check("yes counts only for the servers that were shown", r.get("ok") is False and N.is_outside(ev), r)
    check("still not touched", not asked, asked[:4])
    # a server the user says yes to (a local folder stands in for it)
    far = os.path.join(P["work"], "far")
    os.makedirs(far)
    f1, f2, gone = (os.path.join(far, x) for x in ("card.png", "ref.png", "gone.png"))
    Image.new("RGB", (24, 24), "blue").save(f1), Image.new("RGB", (24, 24), "green").save(f2)
    real_net = N.is_outside, N.host_of, N.trust
    known = []
    N.is_outside = lambda p: (not known) if far in str(p) else real_net[0](p)
    N.host_of = lambda p: "nas.example" if far in str(p) else real_net[1](p)
    N.trust = lambda p: known.append(p) if "nas.example" in str(p) else None
    d2["ui_state"].update(output_dir=far, ref_paths=[f2, pic], pinned_ref_paths=[f2])
    d2["gallery_items"] = [{"filepath": f1, "order": -5, "prompt": "far one"}, {"filepath": pic, "order": -2}, {"filepath": gone, "order": -1}]
    json.dump(d2, open(again, "w", encoding="utf-8"))
    A.state.load_project(again, defer_refs=True)
    check("asked about that server", req("/api/projects/outside").get_json().get("hosts") == ["nas.example"])
    r = req("/api/projects/outside", "POST", body={"hosts": ["nas.example"]}).get_json()
    check("yes brings its card and reference in", r.get("added") == 2 and f1 in st.gallery_items and st.gallery_items[f1]["prompt"] == "far one", r)
    check("  the reference in its slot, pinned", st.ref_path_list[:2] == [f2, pic] and st.ref_pinned[0] is True, st.ref_path_list)
    check("  the output folder too", st.output_dir == far)
    check("  not counted as an edit", st.project_dirty is False)
    check("  asked only once", req("/api/projects/outside").get_json().get("hosts") == [])
    check("  what was not there stays in the file", gone in [i["filepath"] for i in st.collect_project_state()["gallery_items"]])
    known.clear()
    st.load_project(again)
    req("/api/refs/clear", "POST", body={})
    check("clearing the references clears the hidden one too", not any(st.collect_project_state()["ui_state"]["ref_paths"]))
    N.is_outside, N.host_of, N.trust = real_net
    # picking it makes it fine, and that is remembered
    N.trust("\\\\evil.example\\s")
    check("a folder the user picked is fine", not N.is_outside(ev))
    N._picked.clear()
    N.load(A._user_data_dir())
    check("and stays fine after a restart", not N.is_outside(ev))
    N._picked.clear()

# ---------------------------------------------------------------- 4. delete only what is a card here
r = req("/api/gallery/delete", "POST", body={"paths": [good]}).get_json()
check("a file that is no card is not deleted", os.path.exists(good) and r.get("deleted") == 0, r)
with A.state.gallery_lock:
    A.state.gallery_items[victim] = {"filepath": victim}
r = req("/api/gallery/delete", "POST", body={"paths": [victim]}).get_json()
check("a card that is no picture: card goes, file stays", os.path.exists(victim) and victim not in A.state.gallery_items, r)

# ---------------------------------------------------------------- 5. results come from https and from outside
B = "http://127.0.0.1:"
for u in ("file:///C:/Windows/win.ini", "http://cdn.example/a.png", "https://127.0.0.1/a", "https://192.168.0.1/a", "https://localhost/a", "https://nas/a",
          "https://nas.local/a", "https://[::1]/a", "https://169.254.169.254/latest", "ftp://a.example/a", B + "9/a", "", "https://"):
    check("result address refused: " + u, not V.result_url_ok(u))
for u in ("https://delivery-eu1.bfl.ai/x.png?sig=1", "https://img.recraft.ai/a", "https://8.8.8.8/a"):
    check("result address fine: " + u, V.result_url_ok(u))
srv = FakeHTTP({("GET", "/pic"): lambda q: (200, b"PNGDATA", "image/png")})
check("a stand-in server works in tests", V.open_result(srv.base + "/pic", 5, srv.base) == b"PNGDATA")
try:
    V.open_result(srv.base + "/pic", 5)
    check("local address refused without the stand-in", False)
except ValueError:
    check("local address refused without the stand-in", True)

import http.server  # noqa: E402
import threading  # noqa: E402

hits = []


class _Cut(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        hits.append(1)
        body = b"x" * 200000
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body if len(hits) % 2 == 0 else body[:90000])      # every first answer is cut off


cs = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Cut)
threading.Thread(target=cs.serve_forever, daemon=True).start()
cb = "http://127.0.0.1:%d" % cs.server_address[1]
os.environ["NANOBANANA_TEST_ATLAS_BASE"] = cb
os.environ["NANOBANANA_TEST_BFL_BASE"] = cb
check("a picture cut off on the way is fetched again (Atlas)", len(atlas.download(cb + "/a", sleep=lambda s: None)) == 200000 and len(hits) == 2, hits)
hits.clear()
check("a picture cut off on the way is fetched again (vendors)", len(V.download(cb + "/a")) == 200000 and len(hits) == 2, hits)
del os.environ["NANOBANANA_TEST_ATLAS_BASE"], os.environ["NANOBANANA_TEST_BFL_BASE"]
cs.shutdown()

# ---------------------------------------------------------------- 6. the key server's address, the ticket
for u in ("http://gw.example.dev", "http://127.0.0.1.evil.example", "http://localhost.evil.example/", "ftp://x", "gw.example.dev"):
    check("gateway address refused: " + u, G._valid_url(u) == "")
for u in ("https://gw.example.dev", "http://127.0.0.1:8799", "http://localhost:8799/"):
    check("gateway address fine: " + u, G._valid_url(u) == u.rstrip("/"))
os.environ.pop("NANOBANANA_TICKET", None)
os.environ["OPENAI_API_KEY"] = "sk-persons-own-key-000000000000000000000000"
check("the person's own OpenAI key is no ticket", not G.ticket())
del os.environ["OPENAI_API_KEY"]

# ---------------------------------------------------------------- 7. the kept keys have an end
if ED == "company":
    dd = A._user_data_dir()
    base = {"openai": "sk-x", "studio": "", "ark": "", "vertex": None}
    now = time.time()
    for age, want in ((60, True), (2.9 * 86400, True), (3.1 * 86400, False), (-3600, False)):
        G.vault_put(dd, G.KEYS_VAULT, dict(base, fetched_at=now - age))
        check("kept keys %.1f days old: %s" % (age / 86400, "used" if want else "not used"), bool(G.cached_keys(dd)) == want)
    G.vault_put(dd, G.KEYS_VAULT, dict(base, fetched_at=now - 4 * 86400))
    G.cached_keys(dd)
    check("an old copy is erased", G.vault_get(dd, G.KEYS_VAULT) is None)
    answers, tries = [], []
    A._keys_from_gateway = lambda: (tries.append(1), answers.pop(0))[1]
    A._after_failed_fetch = lambda kind: tries.append("retry:%s" % kind)
    downs = []
    real_down, A._put_keys_down = A._put_keys_down, lambda: (downs.append(1), real_down())
    A._keys_rt.update(source="gateway", ok_at=now)
    check("fresh: the server is not asked", A._watch_keys_once(now + 3600) == "fresh" and not tries)
    A.time = type("T", (), {"sleep": staticmethod(lambda s: tries.append("wait")), "__getattr__": lambda s, n: getattr(time, n)})()
    answers[:] = [(False, "network")]
    check("a day without an answer: goes on", A._watch_keys_once(now + 86400) == "later" and not downs)
    answers[:] = [(True, "")]
    check("an answer: goes on", A._watch_keys_once(now + 86400) == "asked" and not downs)
    A._keys_rt.update(source="gateway", ok_at=now)
    A.shared.client_openai, tries[:], answers[:] = object(), [], [(False, "network"), (False, "network"), (True, "")]
    check("over 3 days, but the network comes back in a moment (sleep): goes on", A._watch_keys_once(now + 3 * 86400 + 60) == "asked" and A.shared.client_openai is not None)
    tries[:], answers[:] = [], [(False, "network")] * 5
    check("over 3 days without an answer: stops", A._watch_keys_once(now + 3 * 86400 + 60) == "stopped" and A.shared.client_openai is None)
    check("and keeps trying by itself", "retry:network" in tries, tries)
    A.time = time

# ---------------------------------------------------------------- 8. AppleScript text, updates without a checksum
check("AppleScript text is closed properly", A._as_text('a\\" & (do shell script "x") & "') == 'a\\\\\\" & (do shell script \\"x\\") & \\"')
import hashlib  # noqa: E402

exe = os.path.join(P["work"], "inst", "NanoBanana.exe")
os.makedirs(os.path.dirname(exe))
open(exe, "wb").write(b"old")
blob = b"n" * 1_100_000
started = []


class _Popen:
    def __init__(self, args, *a, **k):
        started.append(args)


keep = (sys.executable, U._find_release_assets, U._download_with_retry, subprocess.Popen)
sys.frozen, sys.executable, subprocess.Popen = True, exe, _Popen
fetched = []
U._download_with_retry = lambda url, dest, **k: (fetched.append(url), open(dest, "wb").write(blob))
try:
    for name, sha, runs in (("no checksum", "", False), ("another checksum", "0" * 64, False), ("the right checksum", hashlib.sha256(blob).hexdigest(), True)):
        started.clear()
        U._find_release_assets = lambda tag, _s=sha: ("https://x.example/a.exe", _s)
        try:
            fetched.clear()
            U.apply_update_and_relaunch("v2099-01-0101")
            err = ""
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, e)
        check("update with %s: %s" % (name, "installed" if runs else "never started"), bool(started) == runs, err[:60])
        if not sha:
            check("  not even fetched, and the attempt is given back", not fetched and err.startswith("UpdateNotReady"), err)
        check("  and the file is %s" % ("there" if runs else "removed"), os.path.exists(U.temp_names(os.path.dirname(exe))[0]) == runs)
finally:
    del sys.frozen
    sys.executable, U._find_release_assets, U._download_with_retry, subprocess.Popen = keep
# ---------------------------------------------------------------- 9. a slow start (launcher)
import launcher as L  # noqa: E402

dd2 = A._user_data_dir()
done1 = L._slow_start_trace(5)
done1()
check("a normal start leaves no trace file", not [n for n in os.listdir(dd2) if n.startswith("slow_start")])
done1 = L._slow_start_trace(0.3)
time.sleep(0.8)
done1()
check("a slow start says where it stood", "File " in open(os.path.join(dd2, "slow_start.txt"), encoding="utf-8").read())
t0 = time.time()
check("a dead server thread is not waited for", L.wait_for_server("127.0.0.1", 9, timeout=30, alive=lambda: False) is False and time.time() - t0 < 1)
check("Atlas: a redirect counts as refused, not as billed", atlas._kind_for(302) == "refused")
done()
