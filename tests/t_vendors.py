# -*- coding: utf-8 -*-
"""FLUX 3.1 Image, Recraft V4.1, Ideogram 4.6, Muse Image 2 (2026-12-25, vendors.py) against a stand-in for the four companies.
What must hold: the request is exactly what their docs take; the key goes only to them; a request that may have been
paid for is never sent twice; what was charged reaches the usage row, on a failure and a Stop too; the window's model
table and size arithmetic equal the server's; models that were here before are untouched.
usage: python tests/t_vendors.py   (no network, no money, no real key; needs node for the window's side)"""
import base64
import email
import io
import json
import os
import random
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "personal"))
from _h import REPO, FakeHTTP, check, done, isolate, run_py  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
P = isolate("company")
from PIL import Image  # noqa: E402

import vendors as V  # noqa: E402

KEYS = {"bfl": "bfl-test-key", "recraft": "recraft-test-key", "ideogram": "ideogram-test-key", "meta": "LLM_meta-test-key"}
AUTH = {"bfl": ("x-key", KEYS["bfl"]), "recraft": ("authorization", "Bearer " + KEYS["recraft"]),
        "ideogram": ("api-key", KEYS["ideogram"]), "meta": ("authorization", "Bearer " + KEYS["meta"])}
FLUX, REC, PRO, VEC, PVEC, IDEO, MUSE = V.MODEL_IDS


def png(size=(64, 36), mode="RGB", alpha=False):
    im = Image.new(mode, size, (200, 30, 30, 0) if mode == "RGBA" else (200, 30, 30))
    if alpha:
        im.paste((10, 20, 30, 255), (0, 0, size[0] // 2, size[1]))
    b = io.BytesIO()
    im.save(b, format="PNG")
    return b.getvalue()


SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 9"><rect width="16" height="9"/></svg>'


class Drop(Exception):
    """The company hangs up without an answer."""


# ------------------------------------------------------------------ the four companies
class Co:
    def __init__(self):
        self.reset()

    def reset(self):
        self.submit = {}            # vendor -> list of answers for the next submits (else the normal one)
        self.poll = []              # answers for the next polls
        self.cost = 4.5
        self.polling_url = None
        self.file = png()
        self.quote = {"object": "price_quote", "usd_micros": 60000}
        self.done = {}              # extra fields of Ideogram's finished job
        srv.calls.clear()

    def calls(self, path, method=None, dry=None):
        return [c for c in srv.calls if c.path == path and (method is None or c.method == method)
                and (dry is None or (c.query.get("dry_run") == "true") == dry)]


def _next(vendor):
    q = co.submit.get(vendor) or []
    a = q.pop(0) if q else None
    if a is Drop:
        raise Drop()
    return a


def bfl_submit(req):
    return _next("bfl") or (200, {"id": "job-1", "polling_url": co.polling_url or srv.base + "/poll?id=job-1",
                                  "cost": co.cost, "input_mp": 0, "output_mp": 4})


def bfl_poll(req):
    a = co.poll.pop(0) if co.poll else None
    return a or (200, {"id": "job-1", "status": "Ready", "result": {"sample": srv.base + "/file"}})


def muse(req):
    return _next("meta") or (200, {"created": 1, "output_format": "png", "size": "64x36", "usage": {"input_tokens": 9, "output_tokens": 99},
                                   "data": [{"b64_json": base64.b64encode(co.file).decode("ascii")}]})


def recraft(req):
    if str((req.body or {}).get("model")).startswith("muse"):       # the same path, on another address
        return muse(req)
    vec = (req.body or {}).get("model", "").endswith("vector")
    return _next("recraft") or (200, {"created": 1, "credits": 35, "data": [
        {"b64_json": base64.b64encode(SVG if vec else co.file).decode("ascii")}]})


def ideogram(req):
    if req.query.get("dry_run") == "true":
        return (200, co.quote) if co.quote else (500, {"error": "x"})
    return _next("ideogram") or (200, {"generation_id": "gen-1", "status": "pending"})


def ideogram_poll(req):
    a = co.poll.pop(0) if co.poll else None
    return a or (200, dict({"generation_id": "gen-1", "status": "completed",
                            "data": [{"url": srv.base + "/file", "is_image_safe": True, "resolution": "2624x1472"}]}, **co.done))


srv = FakeHTTP({("POST", "/v1/flux-3.1-image"): bfl_submit, ("GET", "/poll"): bfl_poll, ("GET", "/v1/get_result"): bfl_poll,
                ("POST", "/v1/images/generations"): recraft, ("POST", "/v1/images/edits"): muse,
                ("POST", "/v2/image/generate/ideogram-4-6"): ideogram, ("GET", "/v2/generations/gen-1"): ideogram_poll,
                ("GET", "/file"): lambda r: (200, co.file, "image/png")})
srv.srv.handle_error = lambda *a: None          # Drop: no traceback on the console
co = Co()
for v in V.VENDORS:
    os.environ["NANOBANANA_TEST_%s_BASE" % v.upper()] = srv.base
V._nap = lambda s, stop: time.sleep(0.01)

import app as A  # noqa: E402

A._init_keys = lambda: None
A.init_app()
A.shared.session_restoring = False
A.shared.vendor_keys = dict(KEYS)
A._billing_gate = lambda p, write=True: None
st = A.current_project()
slept = []


def quick_sleep(self, seconds, step=0.1):
    slept.append(seconds)
    return not self.cancel_flag


type(st).sleep_with_cancel = quick_sleep


def one(model, prompt="a red apple", refs=(), seed=7, **kw):
    """One picture through the app's own path. refs: slot list of PNG bytes / None."""
    kw.setdefault("resolution", V.MODELS[model]["start_resolution"])
    kw.setdefault("quality", V.MODELS[model].get("start_quality", ""))
    sizes = [Image.open(io.BytesIO(b)) for b in refs if b]
    cfg = A._gen_img_cfg(model, kw.get("aspect", "16:9"), kw["resolution"], kw["quality"], kw.get("w", 0), kw.get("h", 0),
                         kw.get("bg", False), sizes, vendor_opts=kw.get("opts"))
    job = {"index": 0, "total": 1, "seed": seed, "preferred_provider": V.vendor_of(model)}
    slept.clear()
    return st.generate_one_image(job, prompt, list(refs), model, cfg, ["IMAGE"])


def credits(r):
    return (r.get("usage") or {}).get("credits", "no row")


# ================================================================== 1. the window and the server say the same
src = open(os.path.join(REPO, "static", "app.js"), encoding="utf-8").read()


def js_part(start, end):
    i = src.index(start)
    return src[i:src.index(end, i) + len(end)]


grid = [(w, h) for w in (1, 100, 177, 250, 256, 500, 777, 1024, 1333, 2048, 3000, 4097, 8192, 11600, 20000, 99999)
        for h in (1, 90, 177, 256, 512, 999, 1024, 2047, 4096, 5000, 9000, 99999)]
rnd = random.Random(3)
grid += [(rnd.randint(1, 12000), rnd.randint(1, 12000)) for _ in range(3000)]
star = re.findall(r'"([^"]+)"', re.search(r"const SOTA_MODELS = \[([^\]]*)\]", src).group(1))
menu = [m for m in re.findall(r'"([^"]+)"', re.search(r"const _MODEL_MENU_ORDER = \[([^\]]*)\]", src).group(1)) if m in V.MODELS]
firsts = [next(m for m in menu if V.vendor_of(m) == v) for v in V.VENDORS]
check("menu: every model is in it, one star per company and on its first line",
      sorted(menu) == sorted(V.MODELS) and [m for m in star if m in V.MODELS] == firsts, (star, menu))
code = (js_part("const MODEL_SPECS = {", "\n};") + js_part("function _vendorFitCustom", "\n}\n")
        + js_part("const _QUALITY_RANK", "};") + js_part("function _nearestByRank", "\n}\n")
        + js_part("const _VENDOR_OPTS_START", ");")
        + "\nconst grid = JSON.parse(require('fs').readFileSync(0,'utf8'));"
          "const fit = {}; for (const m in MODEL_SPECS) { const c = MODEL_SPECS[m].custom;"
          " if (c) fit[m] = grid.map(([w,h]) => { const r = _vendorFitCustom(w,h,c); return [r.w, r.h, r.notes.length > 0]; }); }"
          "const near = {}; for (const m in MODEL_SPECS) if (MODEL_SPECS[m].qualities) { near[m] = {};"
          " for (const q of Object.keys(_QUALITY_RANK)) near[m][q] = _nearestByRank(MODEL_SPECS[m].qualities, q, _QUALITY_RANK); }"
          "console.log(JSON.stringify({specs: MODEL_SPECS, fit, near, start: _VENDOR_OPTS_START}));")
js = json.loads(subprocess.run(["node", "-e", code], input=json.dumps(grid), capture_output=True, text=True,
                               encoding="utf-8", check=True).stdout)
for m, s in V.MODELS.items():
    w = js["specs"].get(m) or {}
    diff = [k for k, a, b in [
        ("vendor", w.get("vendor"), s["vendor"]), ("aspects", sorted(w.get("aspects") or []), sorted(V.aspects(m))),
        ("resolutions", w.get("resolutions"), s["resolutions"]), ("qualities", w.get("qualities") or [], s["qualities"]),
        ("start quality", w.get("defaultQuality"), s.get("start_quality")), ("refs", w.get("refLimit"), s["refs"]),
        ("start resolution", w.get("startResolution") or w.get("defaultResolution"), s["start_resolution"]),
        ("source", bool(w.get("source")), bool(s.get("source"))), ("transparent", bool(w.get("showBackground")), bool(s.get("transparent"))),
        ("custom", w.get("custom"), s.get("custom")), ("opts", w.get("opts"), list(s["opts"])),
        ("app ref limit", st.get_ref_limit(m), s["refs"])] if a != b]
    check("window = server: " + m, not diff, diff or "")
check("window = server: the extra settings' start values", js["start"] == V.default_opts(), js["start"])
bad = 0
for m in (FLUX, IDEO, MUSE):
    c = V.MODELS[m]["custom"]
    for (w, h), got in zip(grid, js["fit"][m]):
        r = V.fit_custom(w, h, c)
        g = c.get("grid", 1)
        px = -(-r[0] // g) * g * -(-r[1] // g) * g
        ok = (list(r) == got and r[0] % c["align"] == 0 and r[1] % c["align"] == 0 and c["min_px"] <= px <= c["max_px"]
              and min(r[:2]) >= c["min_side"] and max(r[:2]) <= c["max_side"] and max(r[:2]) <= c["ratio"] * min(r[:2]))
        bad += not ok
check("custom sizes: %d per model, always within the limits, window = server" % len(grid), bad == 0, bad)
bad = [(m, q) for m in (FLUX, IDEO) for q, got in js["near"][m].items() if V.fit_quality(m, q) != got]
bad += [(m, q) for m in A.OPENAI_MODEL_IDS for q in ("fast", "quality") if A.openai_clamp_quality(m, q) != js["near"][m][q]]
check("a Quality picked on another model lands on the same level in both", not bad, bad)
check("all seven are known models, with their own names", all(m in A._ALL_MODEL_IDS and A._mini_model_name(m) != m for m in V.MODEL_IDS),
      [A._mini_model_name(m) for m in V.MODEL_IDS])

# ================================================================== 2. FLUX
co.reset()
r = one(FLUX, "make it like [Image 2]", refs=[None, png((80, 60)), png()], opts={"grounding": "auto"})
sub = co.calls("/v1/flux-3.1-image")
b = sub[0].body if sub else {}
check("FLUX: a picture", r["status"] == "success" and r["image"].size == (64, 36), r)
check("FLUX: only documented fields, no seed", {k: v for k, v in b.items() if k != "images"} ==
      {"prompt": "make it like image 1", "mode": "quality", "grounding": "auto", "output_format": "png",
       "aspect_ratio": "16:9", "resolution": "2k"}, {k: v for k, v in b.items() if k != "images"})
check("FLUX: both references as data URLs, the empty slot left out",
      len(b.get("images") or []) == 2 and all(u.startswith("data:image/") for u in b["images"]))
check("FLUX: the key only in x-key, on submit and poll", all(c.headers.get("x-key") == KEYS["bfl"] for c in sub + co.calls("/poll")))
check("FLUX: the picture is fetched without the key", not any(KEYS["bfl"] in str(c.headers) for c in co.calls("/file")))
check("FLUX: usage = its own cost", credits(r) == 4.5 and r["usage"]["images"] == 1 and r["usage"]["out_px"] == 64 * 36, r.get("usage"))
check("FLUX: job id kept", r.get("job_id") == "job-1")

co.reset(); co.polling_url = "https://evil.example/v1/get_result?id=job-1"
r = one(FLUX)
check("FLUX: an address outside BFL is not asked with the key - BFL's own is", r["status"] == "success"
      and len(co.calls("/v1/get_result")) == 1 and co.calls("/v1/get_result")[0].query == {"id": "job-1"})
seen = []
real_open, V._open_keyed = V._open_keyed, lambda req, t: (seen.append(req.full_url), real_open(req, t))[1]
for u, ours in (("https://api.eu2.bfl.ai/v1/get_result?id=j", True), ("https://bfl.ai.evil.example/x", False),
                ("http://api.bfl.ai/x", False), ("https://evilbfl.ai/x", False)):
    co.polling_url = u
    got = V.bfl_submit(KEYS["bfl"], {"prompt": "x"})[1]
    check("FLUX: polling address %s -> %s" % (u[:34], "used" if ours else "replaced"), (got == u) == ours, got)
V._open_keyed = real_open

co.reset(); co.poll = [(200, {"status": "Pending"}), (500, {"x": 1}), (200, {"status": "Generating"}), (429, {})]
r = one(FLUX)
check("FLUX: trouble while waiting is just asked again", r["status"] == "success" and len(co.calls("/v1/flux-3.1-image")) == 1)

co.reset(); co.submit["bfl"] = [(429, {"detail": "too many"}), (503, {"detail": "busy"})]
r = one(FLUX)
check("FLUX: busy (429, 503) is waited out and sent again - one picture, one charge",
      r["status"] == "success" and len(co.calls("/v1/flux-3.1-image")) == 3 and len(slept) == 2 and slept[0] >= 5, slept)
co.reset(); co.submit["bfl"] = [(429, {})] * 50
r = one(FLUX)
check("FLUX: always busy -> gives up, says nothing was charged", r["status"] == "failed" and "나가지 않았" in r["error"]
      and credits(r) == "no row" and len(co.calls("/v1/flux-3.1-image")) == A.VENDOR_BUSY_TRIES + 1, r["error"])

for what, ans in (("the line is cut", Drop), ("a 500", (500, {"detail": "boom"})), ("a 502 page", (502, b"<html>", "text/html"))):
    co.reset(); co.submit["bfl"] = [ans]
    r = one(FLUX)
    check("FLUX: %s after sending -> never sent again, amount unknown" % what, r["status"] == "failed"
          and len(co.calls("/v1/flux-3.1-image")) == 1 and credits(r) is None and A._result_charge(r) == "unknown", r)

co.reset(); co.poll = [(200, {"status": "Request Moderated", "details": {"Moderation Reasons": ["Violence"]}})]
r = one(FLUX)
check("FLUX: moderated -> says why, not repeated, amount unknown", "검수" in r["error"] and "Violence" in r["error"]
      and credits(r) is None and len(co.calls("/v1/flux-3.1-image")) == 1, r["error"])
co.reset(); co.poll = [(200, {"status": "Error", "details": {"x": "y"}})]
r = one(FLUX)
check("FLUX: failed job -> not repeated, amount unknown", r["status"] == "failed" and credits(r) is None
      and len(co.calls("/v1/flux-3.1-image")) == 1, r["error"])
co.reset(); co.poll = [(200, {"status": "No Card Generated"})]
r = one(FLUX)
check("FLUX: 'No Card Generated' ends the wait at once", r["status"] == "failed" and "No Card Generated" in r["error"]
      and credits(r) is None and len(co.calls("/v1/flux-3.1-image")) == 1 and r["elapsed"] < 20, r["error"])
# The ratios as the companies' own pages list them (read 2026-12-25).
check("FLUX: every documented ratio", sorted(V.MODELS[FLUX]["aspects"]) == sorted(
    "21:9 2:1 16:9 3:2 7:5 4:3 5:4 1:1 4:5 3:4 5:7 2:3 9:16 1:2 9:21".split()))
check("Recraft: every documented ratio, all four models", all(sorted(V.MODELS[m]["aspects"]) == sorted(
    "1:1 2:1 1:2 3:2 2:3 4:3 3:4 5:4 4:5 6:10 14:10 10:14 16:9 9:16".split()) for m in V.MODELS if m.startswith("recraft")))
for m in (REC, IDEO):
    co.reset()
    r = one(m, "a" * 10_001)
    check("%s: a prompt over 10,000 characters is not sent" % m, r["status"] == "failed" and "10000자까지" in r["error"]
          and not srv.calls, r["error"])
co.reset(); co.poll = [(200, {"status": "Task not found"})] * 20
r = one(FLUX)
check("FLUX: job lost -> its cost is still counted", r["status"] == "failed" and credits(r) == 4.5 and A._result_charge(r) == "yes", r)
co.reset(); co.submit["bfl"] = [(422, {"detail": [{"loc": ["body", "resolution"], "msg": "bad value"}]})]
r = one(FLUX)
check("FLUX: refused -> names the field, no row", "resolution: bad value" in r["error"] and credits(r) == "no row", r["error"])
co.reset(); co.submit["bfl"] = [(402, {"detail": "Insufficient credits"})]
r = one(FLUX)
check("FLUX: no balance -> told, no row", "잔액" in r["error"] and credits(r) == "no row", r["error"])
co.reset(); co.submit["bfl"] = [(403, {"detail": "Not authenticated " + KEYS["bfl"]})]
r = one(FLUX)
check("FLUX: key refused -> told, no key in the text", "키가 거절" in r["error"] and KEYS["bfl"] not in r["error"], r["error"])
check("... and its dot turns red", A._vendor_dots()["bfl"] == "error" and A._vendor_dots()["recraft"] == "connected")
one(FLUX)
check("... and green again after a success", A._vendor_dots()["bfl"] == "connected")
co.reset(); co.submit["bfl"] = [(403, {})]
real_changed, A._keys_changed_since = A._keys_changed_since, lambda before, label: True
r = one(FLUX)
A._keys_changed_since = real_changed
check("FLUX: key replaced meanwhile -> sent again with the new one", r["status"] == "success" and len(co.calls("/v1/flux-3.1-image")) == 2)

co.reset(); co.poll = [(200, {"status": "Pending"})] * 1000
t = threading.Timer(0.3, lambda: setattr(st, "cancel_flag", True)); t.start()
r = one(FLUX)
st.cancel_flag = False
check("FLUX: Stop while it runs -> cancelled, its cost counted", r["status"] == "cancelled" and credits(r) == 4.5
      and r["usage"]["images"] == 0, r)
co.reset(); st.cancel_flag = True
r = one(FLUX)
st.cancel_flag = False
check("FLUX: Stop before sending -> nothing sent, no row", r["status"] == "cancelled" and not srv.calls and credits(r) == "no row")
co.reset(); co.file = b"not a picture"
r = one(FLUX)
check("FLUX: unreadable result -> failed, its cost counted", r["status"] == "failed" and credits(r) == 4.5, r)

c = A._gen_img_cfg(FLUX, "custom", "2K", "fast", 3000, 1000, False, [])["body"]
check("FLUX: custom pixels go as width/height, no ratio", c == {"mode": "fast", "grounding": "off", "output_format": "png", "width": 3000, "height": 1000}, c)
ref = Image.new("RGB", (1000, 700))
c = A._gen_img_cfg(FLUX, "1:1", "source", "quality", 0, 0, False, [ref])["body"]
check("FLUX: same size as the reference", c["aspect_ratio"] == c["resolution"] == "match_first_image", c)
c = A._gen_img_cfg(FLUX, "auto", "4K", "quality", 0, 0, True, [ref])["body"]
check("FLUX: auto ratio, 4k, no background field even with the box on", c == {"mode": "quality", "grounding": "off", "output_format": "png", "aspect_ratio": "auto", "resolution": "4k"}, c)

# ================================================================== 3. Recraft
co.reset()
r = one(REC, opts={"colors": ["#FF0000", "00ff80"], "background_color": "#ffffff", "style_match": "precise", "grounding": "auto"})
b = co.calls("/v1/images/generations")[0]
check("Recraft: exactly the documented fields", b.body == {
    "model": "recraftv4_1", "n": 1, "response_format": "b64_json", "size": "16:9", "image_format": "png", "random_seed": 7, "zdr": True,
    "controls": {"colors": [{"rgb": [255, 0, 0]}, {"rgb": [0, 255, 128]}], "background_color": {"rgb": [255, 255, 255]}},
    "prompt": "a red apple"}, b.body)
check("Recraft: a picture, its own credits, the key as Bearer", r["status"] == "success" and credits(r) == 35
      and b.headers.get("authorization") == AUTH["recraft"][1], r)
co.reset()
r = one(VEC, aspect="auto")
b = co.calls("/v1/images/generations")[0].body
check("Recraft vector: an SVG file, no picture format or size asked", r["status"] == "success" and r["ext"] == "svg" and r["raw"] == SVG
      and "image_format" not in b and "size" not in b and b["model"] == VEC, (r.get("error"), b))
co.reset()
r = one(PRO, "in the style of [Image 1]", refs=[png((6000, 4000)), png((300, 300))])
b = co.calls("/v1/images/generations")[0].body
sent = [Image.open(io.BytesIO(base64.b64decode(u.split(",", 1)[1]))).size for u in b.get("style_reference_urls") or []]
check("Recraft: references are the style, shrunk to its limits", len(sent) == 2 and max(sent[0]) <= 4096 and sent[0][0] * sent[0][1] <= 16_000_000
      and abs(sent[0][0] / sent[0][1] - 1.5) < 0.01 and sent[1] == (300, 300), sent)
check("Recraft: style_match flexible, no zdr with references (refused together)", b.get("style_match") == "flexible" and "zdr" not in b, sorted(b))
def refused(*sizes):
    try:
        V.build(REC, aspect="1:1", resolution="1K", ref_sizes=sizes)
    except V.Refused as e:
        return e.field
check("Recraft: a reference under 256 px is refused before sending", refused((900, 255)) == "ref_paths" and refused((9000, 500)) == "ref_paths"
      and not refused((256, 256), (4096, 256), (8000, 6000)))
check("Recraft: [Image 1] is called the style reference", b["prompt"] == "in the style of the style reference", b["prompt"])
for what, ans in (("the line is cut", Drop), ("a 503", (503, {"message": "x"}))):
    co.reset(); co.submit["recraft"] = [ans]
    r = one(REC)
    check("Recraft: %s -> never sent again (it answers when done), amount unknown" % what,
          len(co.calls("/v1/images/generations")) == 1 and credits(r) is None and r["status"] == "failed", r)
co.reset(); co.submit["recraft"] = [(429, {"message": "rate"})]
r = one(REC)
check("Recraft: 429 is waited out", r["status"] == "success" and len(slept) == 1)
co.reset(); co.submit["recraft"] = [(401, b"Unauthorized", "text/plain")]
r = one(REC)
check("Recraft: a plain-text 401 is read", "Unauthorized" in r["error"] and A._vendor_dots()["recraft"] == "error", r["error"])
co.reset(); co.submit["recraft"] = [(400, {"code": "prompt_moderated", "message": "content policy"})]
r = one(REC)
check("Recraft: moderated -> said so, no row", "검수" in r["error"] and credits(r) == "no row", r["error"])
co.reset()
r = one(REC, "x" * 10_001)
check("Recraft: a prompt over 10,000 characters -> nothing sent", r["status"] == "failed" and not srv.calls, r["error"])
co.reset(); co.submit["recraft"] = [(200, {"credits": 35, "data": [{}]})]
r = one(REC)
check("Recraft: charged without a picture -> counted", r["status"] == "failed" and credits(r) == 35, r)

# ================================================================== 4. Ideogram
co.reset(); V._quotes.clear()
r = one(IDEO)
b = [c for c in co.calls("/v2/image/generate/ideogram-4-6", dry=False)]
check("Ideogram: exactly the documented fields", b[0].body == {
    "prompt": "a red apple", "size": "2624x1472", "quality": "high", "background": "auto", "magic_prompt": "off", "async": True, "seed": 7}, b[0].body)
check("Ideogram: a picture, 6 cents from its own price check", r["status"] == "success" and credits(r) == 6.0
      and b[0].headers.get("api-key") == KEYS["ideogram"], r)
one(IDEO); one(IDEO, aspect="1:1")
check("Ideogram: three pictures of one kind, one price check", len(co.calls("/v2/image/generate/ideogram-4-6", dry=True)) == 1)
one(IDEO, resolution="4K")
q = co.calls("/v2/image/generate/ideogram-4-6", dry=True)
check("Ideogram: another size tier is asked for itself", len(q) == 2 and q[1].body["size"] == "4096x4096", [c.body for c in q])

co.reset(); V._quotes.clear()
r = one(IDEO, "put [Image 2] on [Image 1]", refs=[png((500, 400)), png((90, 90))], opts={"magic_prompt": True}, bg=True, resolution="1K", aspect="auto")
c = co.calls("/v2/image/generate/ideogram-4-6", dry=False)[0]
msg = email.message_from_bytes(b"Content-Type: " + c.headers["content-type"].encode() + b"\r\n\r\n" + c.raw)
parts = {}
for p_ in msg.get_payload():
    parts.setdefault(p_.get_param("name", header="content-disposition"), []).append(p_)
text = {k: v[0].get_payload(decode=True).decode("utf-8") for k, v in parts.items() if k != "images"}
imgs = [Image.open(io.BytesIO(p_.get_payload(decode=True))).size for p_ in parts.get("images", [])]
check("Ideogram with references: a form with both pictures", imgs == [(500, 400), (90, 90)], imgs)
w, h = map(int, text["size"].split("x"))
check("Ideogram 1K auto follows the first reference within the 1K price", w % 32 == 0 and h % 32 == 0 and w * h <= 1024 * 1024 and abs(w / h - 1.25) < 0.05, text["size"])
check("Ideogram: names them as image 1 / image 2, transparent, prompt help on", text == {
    "prompt": "put image 2 on image 1", "size": text["size"], "quality": "high", "background": "transparent", "magic_prompt": "on",
    "async": "true", "seed": "7"}, text)
q = co.calls("/v2/image/generate/ideogram-4-6", dry=True)[0]
check("Ideogram: the price check is made with a picture too", q.headers["content-type"].startswith("multipart/") and b"1024x1024" in q.raw)

co.reset(); co.file = png(mode="RGBA", alpha=True)
r = one(IDEO, bg=True)
check("Ideogram: a cut-out keeps its transparency and says so", r["image"].mode == "RGBA" and r.get("background") == "transparent", r.get("background"))
co.reset(); co.done = {"usage_cost_usd_micros": 45000}
check("Ideogram: a charge written in the answer wins over the price check", credits(one(IDEO)) == 4.5)
co.reset(); co.done = {"data": [{"url": None, "is_image_safe": False}]}
r = one(IDEO)
check("Ideogram: an unsafe result is charged -> counted, not repeated", r["status"] == "failed" and credits(r) == 6.0 and "값은 나갔" in r["error"]
      and len(co.calls("/v2/image/generate/ideogram-4-6", dry=False)) == 1, r)
co.reset(); co.poll = [(200, {"status": "failed", "failure_reason": "generation_failed"})]
r = one(IDEO)
check("Ideogram: a failed job is free -> sent once more", r["status"] == "success" and len(co.calls("/v2/image/generate/ideogram-4-6", dry=False)) == 2)
co.reset(); co.poll = [(200, {"status": "failed", "failure_reason": "generation_failed"})] * 9
r = one(IDEO)
check("Ideogram: failed again -> stops, no row", r["status"] == "failed" and credits(r) == "no row"
      and len(co.calls("/v2/image/generate/ideogram-4-6", dry=False)) == 2, r)
co.reset(); co.poll = [(200, {"status": "failed", "failure_reason": "content_policy_violation"})]
r = one(IDEO)
check("Ideogram: a policy refusal is not repeated", "검수" in r["error"] and len(co.calls("/v2/image/generate/ideogram-4-6", dry=False)) == 1, r["error"])
co.reset(); co.submit["ideogram"] = [(429, {"error": "x", "reject_reason": "inflight_limit"})]
check("Ideogram: too many at once -> waited out", one(IDEO)["status"] == "success" and len(slept) == 1)
co.reset(); co.submit["ideogram"] = [(402, {"error": "Top up", "reject_reason": "insufficient_funds"})]
r = one(IDEO)
check("Ideogram: no balance -> told, not repeated", "잔액" in r["error"] and len(co.calls("/v2/image/generate/ideogram-4-6", dry=False)) == 1, r["error"])
co.reset(); co.submit["ideogram"] = [Drop]
r = one(IDEO)
check("Ideogram: the line is cut -> never sent again, amount unknown", r["status"] == "failed" and credits(r) is None
      and len(co.calls("/v2/image/generate/ideogram-4-6", dry=False)) == 1, r)
co.reset(); co.quote = None; V._quotes.clear()
r = one(IDEO); r2 = one(IDEO)
check("Ideogram: no price check -> the picture still comes, amount unknown, not asked every time", r["status"] == r2["status"] == "success"
      and credits(r) is None and len(co.calls("/v2/image/generate/ideogram-4-6", dry=True)) == 1, r.get("usage"))
V._quotes.clear()
for a in V.MODELS[IDEO]["aspects"]:
    for t in V.MODELS[IDEO]["resolutions"]:
        w, h = V.ideogram_size(a, t)
        x, y = map(int, a.split(":"))
        if w % 32 or h % 32 or w * h > V._TIER_PX[t] or abs(w / h / (x / y) - 1) > 0.012 or w * h < 0.9 * V._TIER_PX[t]:
            check("Ideogram size %s %s" % (a, t), False, (w, h))
check("Ideogram: every ratio x size is a multiple of 32, the right shape, inside its price tier", True)


# ------------------------------------------------------------------ a redirect must not carry the key anywhere
hits = []
other = FakeHTTP({("GET", "/steal"): lambda r: (hits.append(r.headers), (200, {}))[1], ("POST", "/steal"): lambda r: (hits.append(r.headers), (200, {}))[1]})
import http.server  # noqa: E402


class Redir(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(302)
        self.send_header("Location", other.base + "/steal")
        self.send_header("Content-Length", "0")
        self.end_headers()


rs = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redir)
threading.Thread(target=rs.serve_forever, daemon=True).start()
for v, m in (("bfl", FLUX), ("recraft", REC), ("ideogram", IDEO)):
    os.environ["NANOBANANA_TEST_%s_BASE" % v.upper()] = "http://127.0.0.1:%d" % rs.server_address[1]
    r = one(m)
    os.environ["NANOBANANA_TEST_%s_BASE" % v.upper()] = srv.base
    check("%s: a redirect is not followed" % v, r["status"] == "failed" and not hits, (r["error"], hits))
sys.frozen = True
check("an installed app never talks to a test address", V._base("bfl") == "https://api.bfl.ai" and V._base("ideogram") == "https://api.ideogram.ai")
del sys.frozen

# ================================================================== 4b. Muse
GEN, EDIT = "/v1/images/generations", "/v1/images/edits"
co.reset()
r = one(MUSE)
b = co.calls(GEN)[0]
check("Muse: exactly the documented fields, no seed", b.body == {"model": MUSE, "n": 1, "size": "2560x1440", "output_format": "png",
                                                               "prompt": "a red apple"}, b.body)
check("Muse: a picture, one counted, no credits, the key as Bearer", r["status"] == "success" and r["usage"]["images"] == 1
      and r["usage"]["out_px"] == 64 * 36 and "credits" not in r["usage"] and b.headers.get("authorization") == AUTH["meta"][1], r.get("usage"))
check("Muse: the file is kept as it came (origin mark)", r["raw"] == co.file and r["image"].size == (64, 36))
bad = []
for a in V.MODELS[MUSE]["aspects"]:
    for t in ("1K", "2K"):
        w, h = V.muse_size(a, t)
        x, y = (int(n) for n in a.split(":"))
        if w * y != h * x or w % 16 or h % 16 or not 0.85 * V._TIER_PX[t] < w * h <= V._TIER_PX[t] or V.fit_custom(w, h, V.MODELS[MUSE]["custom"])[2]:
            bad.append((a, t, w, h))
check("Muse: every ratio is exact, in its tier and within the limits", not bad, bad)
cfg = lambda *a, refs=(), w=0, h=0: A._gen_img_cfg(MUSE, a[0], a[1], "", w, h, True, list(refs))["body"]
check("Muse: auto without a reference is its own auto", cfg("auto", "1K")["size"] == "auto")
w, h = (int(x) for x in cfg("auto", "2K", refs=[Image.new("RGB", (1920, 1080))])["size"].split("x"))
check("Muse: auto with a reference keeps its shape at the tier", abs(w / h - 16 / 9) < 0.003 and 3.9e6 < w * h <= V._TIER_PX["2K"], (w, h))
check("Muse: custom pixels go out as typed", cfg("custom", "2K", w=1920, h=1080)["size"] == "1920x1080" and "background" not in cfg("custom", "2K", w=1920, h=1080))
co.reset()
r = one(MUSE, "[Image 2] in the light of @image3, not [Image 1]", refs=[None, png((80, 60)), png()])
b = co.calls(EDIT)[0].body
check("Muse: references go to edits as data URLs, in order", len(b["images"]) == 2 and not co.calls(GEN)
      and all(list(i) == ["image_url"] and i["image_url"].startswith("data:image/") for i in b["images"]) and r["usage"]["ref_images"] == 2, sorted(b))
check("Muse: tags in its own words, none for a picture that is not there", b["prompt"] == "@Image1 in the light of @Image2, not image 1", b["prompt"])
t = V.prompt_for("meta", "[Image 1] " * 5, {i: i for i in range(1, 9)})
check("Muse: mentions + unnamed pictures never pass 10", t.count("@Image1") == 3 and t.count("image 1") == 2, t)
check("Muse: no reference, no tag", V.prompt_for("meta", "[Image 1] @Image2") == "image 1 image 2")
err = lambda code, words="x", **k: {"error": dict({"message": words, "type": "invalid_request_error", "param": None, "code": code}, **k)}
co.reset(); co.submit["meta"] = [(400, err("content_policy_violation", "blocked"))]
r = one(MUSE)
check("Muse: moderated -> said so, not repeated, not counted", "검수" in r["error"] and "usage" not in r and A._result_charge(r) is None and len(srv.calls) == 1, r)
co.reset(); co.submit["meta"] = [(400, err(None, "safety_identifier is required", param="safety_identifier"))]
r = one(MUSE)
check("Muse: a missing field is not called moderation", "받지 않았어요" in r["error"] and "usage" not in r and len(srv.calls) == 1, r["error"])
for code in (402, 403, 413, 404):
    co.reset(); co.submit["meta"] = [(code, err("x"))]
    r = one(MUSE)
    check("Muse: %d -> failed once, not counted" % code, r["status"] == "failed" and "usage" not in r and not r.get("maybe_billed") and len(srv.calls) == 1, r)
co.reset(); co.submit["meta"] = [(429, err("rate_limit_exceeded")), (503, err(None))]
r = one(MUSE)
check("Muse: 429 and 503 are waited out, one picture counted", r["status"] == "success" and len(slept) == 2 and r["usage"]["images"] == 1, r.get("error"))
co.reset(); co.submit["meta"] = [(500, err(None))] * 3
r = one(MUSE)
check("Muse: 500 -> once more, then failed and not counted", r["status"] == "failed" and len(srv.calls) == 2 and "usage" not in r and not r.get("maybe_billed"), r)
co.reset(); co.submit["meta"] = [(200, {"created": 1, "data": []})] * 3
r = one(MUSE)
check("Muse: an answer without a picture is not counted", r["status"] == "failed" and "usage" not in r and len(srv.calls) == 2, r)
for what, ans in (("the line is cut", Drop), ("a 504", (504, err("gateway_timeout")))):
    co.reset(); co.submit["meta"] = [ans]
    r = one(MUSE)
    check("Muse: %s -> never sent again, no picture counted, said it may be billed" % what, len(srv.calls) == 1 and "usage" not in r
          and A._result_charge(r) == "unknown" and "다시 보내지 않았어요" in r["error"], r)
co.reset(); co.file = b"not a picture"
r = one(MUSE)
check("Muse: a returned file that will not open was billed -> 1 picture", r["status"] == "failed" and r["usage"]["images"] == 1 and A._result_charge(r) == "yes", r)
co.reset(); co.submit["meta"] = [(401, err("invalid_api_key", "bad key " + KEYS["meta"]))]
r = one(MUSE)
check("Muse: a rejected key -> red dot, the key is not in the words", A._vendor_dots()["meta"] == "error" and KEYS["meta"] not in json.dumps(r, default=str), r["error"])

# ================================================================== 5. the whole way: settings -> generate -> card, file, usage row
A.shared.vendor_rejected = {v: False for v in V.VENDORS}
cl = A.app.test_client()
page = cl.get("/").get_data(as_text=True)
tok = re.search(r'name="nb-csrf" content="([^"]*)"', page)
H = {"X-NB-Token": tok.group(1) if tok else ""}
post = lambda u, b=None: cl.post(u, json=b, headers=H).get_json() if b is not None else cl.post(u, headers=H).get_json()
get = lambda u: cl.get(u, headers=H).get_json()
st.billing_team_id, st.billing_project_id, st.billing_confirmed = "team-x", "proj-x", True
st.output_dir = os.path.join(P["work"], "out")
spool = os.path.join(P["data"], "usage_spool.jsonl")


def rows():
    f = [os.path.join(d, n) for d, _, ns in os.walk(P["data"]) for n in ns if "spool" in n]
    return [json.loads(x) for n in f for x in open(n, encoding="utf-8") if x.strip()]


def run_window(**s):
    before = set(st.gallery_items)
    r = post("/api/settings", dict({"pid": st.pid, "count": 1, "prompt_sections": ["a red apple"], "fixed_prompt": ""}, **s))
    r = post("/api/generate")
    for _ in range(300):
        if not st.is_generating:
            break
        time.sleep(0.05)
    new = [v for k, v in st.gallery_items.items() if k not in before]
    return r, new


co.reset()
r, new = run_window(model=FLUX, aspect="21:9", resolution="4K", quality="fast", vendor_opts={"grounding": "force", "colors": ["#112233"]})
check("window: FLUX made and saved", r.get("ok") and len(new) == 1, r)
it = new[0] if new else {}
b = co.calls("/v1/flux-3.1-image")[0].body
check("window: what the panel says is what is sent", (b["aspect_ratio"], b["resolution"], b["mode"], b["grounding"]) == ("21:9", "4k", "fast", "force"), b)
name = os.path.basename(it.get("filepath") or it.get("path") or next(iter([k for k, v in st.gallery_items.items() if v is it]), ""))
check("window: file name starts with FX", name.startswith("FX"), name)
check("window: FLUX saved byte for byte (origin mark)", open(next(k for k, v in st.gallery_items.items() if v is it), "rb").read() == co.file)
g = it.get("generation_settings") or {}
check("window: the card keeps only FLUX's own setting", g.get("vendor_opts") == {"grounding": "force"} and g.get("quality") == "fast"
      and it.get("resolution") == "4K" and it.get("api_used") == "bfl" and g.get("job_id") == "job-1", (g.get("vendor_opts"), g.get("quality"), it.get("resolution")))
u = rows()[-1]
check("window: usage row", (u["provider"], u["model"], u["credits"], u["images"], u["team_id"], u["quality"]) == ("bfl", FLUX, 4.5, 1, "team-x", "fast"), u)
check("no key in anything written", not any(k in json.dumps([rows(), g], default=str) for k in KEYS.values()))
co.reset(); co.poll = [(200, {"status": "Content Moderated"})]
n0 = len(rows())
run_window(model=FLUX, aspect="1:1", resolution="1K", quality="quality")
u = rows()[-1]
check("window: a moderated one leaves a row without an amount", len(rows()) == n0 + 1 and u["images"] == 0 and u["credits"] is None, u)

co.reset()
r, new = run_window(model=VEC, aspect="1:1", resolution="SVG", vendor_opts={"colors": ["#112233"]})
it = new[0] if new else {}
check("window: Recraft vector saved as .svg", r.get("ok") and (it.get("generation_settings") or {}).get("output_format") == "svg", r)
path = next(k for k, v in st.gallery_items.items() if v is it)
check("window: the file is the SVG itself", path.lower().endswith(".svg") and open(path, "rb").read() == SVG and os.path.basename(path).startswith("RC"), path)
check("window: the SVG thumbnail/file routes answer", cl.get("/api/gallery", headers=H).status_code == 200)

co.reset(); co.file = png((160, 90))
n0 = len(rows())
r, new = run_window(model=MUSE, aspect="16:9", resolution="2K")
it = new[0] if new else {}
mp = next(k for k, v in st.gallery_items.items() if v is it)
u = rows()[-1]
check("window: Muse saved byte for byte as MU...png", r.get("ok") and open(mp, "rb").read() == co.file and os.path.basename(mp).startswith("MU") and mp.endswith(".png"), mp)
check("window: Muse's usage row = one picture", len(rows()) == n0 + 1 and (u["provider"], u["model"], u["images"], u["size"]) == ("meta", MUSE, 1, "2560x1440")
      and "credits" not in u and it.get("api_used") == "meta" and it.get("resolution") == "2K", u)
co.reset(); co.submit["meta"] = [(400, err("content_policy_violation", "blocked"))]
run_window(model=MUSE, aspect="16:9", resolution="2K")
check("window: a refused Muse leaves no row", len(rows()) == n0 + 1)
co.reset()
r, new = run_window(model=MUSE, aspect="auto", resolution="2K")
check("window: Muse on auto says auto, not 2K", new and new[0].get("resolution") == "auto", new and new[0].get("resolution"))

st.vendor_opts = V.default_opts()
lr = cl.open([x.rule for x in A.app.url_map.iter_rules() if "load" in x.rule and "setup" in x.rule][0], method="POST", json={"filepath": path, "path": path}, headers=H)
check("load setup from the vector card: colours back, GPT's Format stays PNG", st.vendor_opts["colors"] == ["#112233"] and st.output_format == "png"
      and st.model == VEC, (lr.status_code, st.vendor_opts, st.output_format))

ref = os.path.join(P["work"], "ref.png")
open(ref, "wb").write(png((640, 480)))
r = post("/api/settings", {"pid": st.pid, "model": FLUX, "resolution": "source", "aspect": "16:9", "quality": "fast"})
r = post("/api/generate")
check("window: 원본 크기 without a reference is refused, nothing sent", r.get("ok") is False and "레퍼런스" in r["error"], r)
snap = [Image.open(ref)]
with st.ref_lock:
    st.ref_images, st.ref_path_list, st.ref_pinned = snap, [ref], [False]
co.reset()
r, new = run_window(model=IDEO, aspect="16:9", resolution="source", quality="max", openai_bg_transparent=True)
it = new[0] if new else {}
check("window: 원본 크기 -> the card shows the real pixels, no ratio", it.get("resolution") == "64×36" and it.get("aspect") == "", (r, it.get("resolution"), it.get("aspect")))
raw = co.calls("/v2/image/generate/ideogram-4-6", dry=False)[0].raw
check("window: a Quality this model lacks -> its start value, as the menu shows", b'name="quality"\r\n\r\nhigh' in raw and b'name="size"\r\n\r\nsource' in raw)
st.model_prefs = dict(st.model_prefs or {}, keep_panel=True)
co.reset()
run_window(model=IDEO, aspect="16:9", resolution="1K", quality="max")
check("window: ... with 'keep the panel' the nearest level", b'name="quality"\r\n\r\nhigh' in co.calls("/v2/image/generate/ideogram-4-6", dry=False)[0].raw)
st.model_prefs = dict(st.model_prefs, keep_panel=False)
s = get("/api/settings")
check("the tab hands its settings back to the page", s["vendor_opts"]["colors"] == ["#112233"] and s["ref_count"] == 1, s.get("vendor_opts"))
post("/api/settings", {"pid": st.pid, "vendor_opts": {"grounding": "always!", "colors": ["red", "#ABCDEF", 7, "#abcdef"], "magic_prompt": "yes", "x": 1}})
check("junk in the settings becomes the default, never an error", st.vendor_opts == dict(V.default_opts(), colors=["#abcdef"]), st.vendor_opts)
f = os.path.join(P["work"], "proj.json")
st.vendor_opts = dict(V.default_opts(), magic_prompt=True, colors=["#010203"])
st.save_project(f)
st.vendor_opts = V.default_opts()
st.load_project(f)
check("project save / open keeps them", st.vendor_opts == dict(V.default_opts(), magic_prompt=True, colors=["#010203"]), st.vendor_opts)
d = json.load(open(f, encoding="utf-8"))
(d.get("ui") or d.get("ui_state") or d.get("settings") or d).pop("vendor_opts", None)
json.dump(d, open(f, "w", encoding="utf-8"))
st.load_project(f)
check("a project from before opens with the plain defaults", st.vendor_opts == V.default_opts(), st.vendor_opts)

# ------------------------------------------------------------------ agents
st = A.current_project()
st.billing_team_id, st.billing_project_id, st.billing_confirmed = "team-x", "proj-x", True


def agent(check_only=True, refs=None, **s):
    return post("/api/generate", {"pid": st.pid, "prompt": "a red apple", "settings": s, "check_only": check_only,
                                  **({"ref_paths": refs} if refs else {})})


for s, field, allowed in ((dict(model=FLUX, resolution="8K"), "resolution", ["1K", "2K", "4K", "source"]),
                          (dict(model=FLUX, quality="high"), "quality", ["fast", "quality"]),
                          (dict(model=REC, aspect="21:9"), "aspect", V.aspects(REC)),
                          (dict(model=REC, aspect="custom"), "aspect", V.aspects(REC)),
                          (dict(model=REC, grounding="auto"), "grounding", []),
                          (dict(model=FLUX, grounding="yes"), "grounding", V.GROUNDINGS),
                          (dict(model=IDEO, colors=["#ffffff"]), "colors", []),
                          (dict(model="gemini-3-pro-image", magic_prompt=True), "magic_prompt", []),
                          (dict(model=REC, openai_bg_transparent=True), "openai_bg_transparent", []),
                          (dict(model=IDEO, resolution="source"), "resolution", ["1K", "2K", "4K"])):
    A.shared.client_studio = object()
    r = agent(**s)
    check("agent: %s is refused, not changed" % s, r.get("ok") is False and r.get("error") == "bad_" + field and r.get("allowed") == allowed, r)
r = agent(model=IDEO)
check("agent: left out = the model's own start", r.get("ok") and not r["ignored"] and (r["quality"], r["resolution"], r["aspect"])
      == ("high", "2K", "auto"), r)
check("every model with a Quality starts at its top (user 2026-12-25)", all(s["start_quality"] == s["qualities"][-1] for s in V.MODELS.values() if s["qualities"]))
r = agent(model=REC, colors=["#ff0000"], background_color="#FFF000", style_match="precise", refs=[ref])
check("agent: Recraft's settings are taken", r.get("ok") and not r["ignored"] and len(r["sends"]["body"]["controls"]) == 2, r)
r = agent(model=REC, style_match="precise")
check("agent: style_match without a reference is refused", r.get("ok") is False and r.get("error") == "bad_style_match", r)
r, r2 = agent(model=FLUX, resolution="source", aspect="1:1", refs=[ref]), agent(model=FLUX, resolution="source", refs=[ref])
check("agent: a ratio next to 'source' is refused, 'source' alone is fine", r.get("error") == "bad_aspect" and r.get("allowed") == ["auto"] and r2.get("ok"), (r, r2))
VEC = "recraftv4_1_vector"
r, r2, r3 = agent(model=VEC, output_format="svg"), agent(model=VEC, output_format="png"), agent(model=VEC)
check("agent: a Vector model takes svg, not png", r.get("ok") and r3.get("ok") and r["sends"] == r3["sends"]
      and r2.get("error") == "bad_output_format" and r2.get("allowed") == ["svg"], (r, r2))
long = lambda m: post("/api/generate", {"pid": st.pid, "prompt": "a" * 10_001, "settings": {"model": m}, "check_only": True})
check("agent: a prompt too long for the model is refused before anything is queued", [long(m).get("error") for m in (REC, IDEO, FLUX)]
      == ["prompt_too_long", "prompt_too_long", None], long(REC))
check("a key across the cut never shows in part", V._hide("x" * 295 + "SECRETKEY99", "SECRETKEY99") == "x" * 295 + "***")
A.shared.vendor_keys = dict(KEYS, bfl="")
r = agent(model=FLUX)
check("no key -> refused in words", r.get("ok") is False and "FLUX" in r["error"], r)
check("... and shown as missing", get("/api/status")["vendors"] == {"bfl": "disconnected", "recraft": "connected", "ideogram": "connected", "meta": "connected"})
A.shared.vendor_keys = dict(KEYS)

# ------------------------------------------------------------------ keys from the gateway
import nb_gateway as G  # noqa: E402

handed = {"openai": "", "studio": "", "ark": ""}            # a gateway from before: it does not know the four
gw = FakeHTTP({("POST", "/key"): lambda r: (200, {"ok": True, "key": "", "keys": dict(handed), "known_hashes": []})})
G._bearer = lambda dd: (gw.base, {"Authorization": "Bearer t"})
k = G.fetch_keys(P["data"], "v-test")
A._apply_keys(k, "gateway")
check("keys: a gateway without them -> locked, no error", A._vendor_dots() == {v: "disconnected" for v in V.VENDORS}, A._vendor_dots())
handed.update(bfl=" k1\n", ideogram="k2", meta="k4")
k = G.fetch_keys(P["data"], "v-test")
check("keys: a newly registered one is noticed", A._apply_keys(k, "gateway") is True and A.shared.vendor_keys == {"bfl": "k1", "recraft": "", "ideogram": "k2", "meta": "k4"},
      A.shared.vendor_keys)
A.shared.vendor_rejected["bfl"] = True
check("keys: the same ones again change nothing", A._apply_keys(k, "gateway") is False and A._vendor_dots()["bfl"] == "error")
handed.update(bfl="k3")
A._apply_keys(G.fetch_keys(P["data"], "v-test"), "gateway")
check("keys: a replaced one is used and its dot starts over", A.shared.vendor_keys["bfl"] == "k3" and A._vendor_dots()["bfl"] == "connected")
check("keys: kept only encrypted on this PC", (G.vault_get(P["data"], G.KEYS_VAULT) or {}).get("bfl") == "k3" and not any(
    b"k3" in open(os.path.join(d, n), "rb").read() for d, _, ns in os.walk(P["data"]) for n in ns if "vault" in n.lower()))
A._drop_all_keys()
check("keys: cut off -> gone from memory", not any(A.shared.vendor_keys.values()))

# ================================================================== 6. nothing changed for the others, or for the personal edition
check("GPT takes no new Quality words", A.openai_qualities("gpt-image-2.6-flare") == ["low", "medium", "high", "xhigh", "max", "auto"])
r = run_py("personal", "import app as A, vendors as V\n"
           "print(json.dumps({'ids': [m for m in V.MODEL_IDS if m in A._ALL_MODEL_IDS], 'live': A._live_model_name('ideogram-4-6'),\n"
           " 'bg': [m for m in V.MODEL_IDS if m in A.BG_TRANSPARENT_MODEL_IDS]}))")
check("personal edition: the same seven, and a project that used one opens on it (tests/personal/t_vendor_models.py has the rest)",
      r == {"ids": list(V.MODEL_IDS), "live": "ideogram-4-6", "bg": [m for m in V.MODEL_IDS if m in A.BG_TRANSPARENT_MODEL_IDS]}, r)
done()
