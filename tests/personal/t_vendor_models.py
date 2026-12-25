# -*- coding: utf-8 -*-
"""FLUX / Recraft / Ideogram / Muse in the personal edition, with the person's own keys (2026-12-25).

The rule (user 2026-12-25): the personal edition can always do what the company one can. So the two editions must know the
same models with the same settings, these four must work with a key the person put in - also while everything else goes
out through Atlas, which does not have them - and nothing may point the person at a company admin.
Fake companies only: no network, no real key, no money. usage: python tests/personal/t_vendor_models.py"""
import base64
import io
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _h import FakeHTTP, check, done, isolate, run_py  # noqa: E402

P = isolate("personal")
from PIL import Image  # noqa: E402

KEY = {"bfl": "bfl-own-key-1111", "recraft": "rc-own-key-2222", "ideogram": "id-own-key-3333", "meta": "LLM_own_key_4444", "atlas": "atlas-own-5555"}
MODEL = {"bfl": "flux-3.1-image", "recraft": "recraftv4_1_pro", "ideogram": "ideogram-4-6", "meta": "muse-image-2.0"}
NAME = {"bfl": "FLUX", "recraft": "Recraft", "ideogram": "Ideogram", "meta": "Muse"}
turned_down, down = set(), set()


def pic():
    b = io.BytesIO()
    Image.new("RGB", (1280, 720), (200, 60, 40)).save(b, format="PNG")
    return b.getvalue()


def who(r):
    k = r.headers.get("x-key") or r.headers.get("api-key") or r.headers.get("authorization", "")[7:]
    return next((v for v, x in KEY.items() if x == k), None)


def keyed(v, fn):
    def go(r):
        if v in down:
            return 500, {"error": "down"}
        if who(r) != v or v in turned_down:
            return 401, {"error": {"message": "bad key"}}
        return fn(r)
    return go


def images(r):
    v = "meta" if str((r.body or {}).get("model")).startswith("muse") else "recraft"
    return keyed(v, lambda r: (200, {"credits": 210, "data": [{"b64_json": base64.b64encode(pic()).decode()}]}))(r)


srv = FakeHTTP({
    ("GET", "/v1/credits"): keyed("bfl", lambda r: (200, {"credits": 120.0})),
    ("GET", "/v1/users/me"): keyed("recraft", lambda r: (200, {"credits": 9000, "email": "me@example.com"})),
    ("GET", "/v1/models"): keyed("meta", lambda r: (404, {"error": {"message": "no such address"}})),
    ("POST", "/v2/image/generate/ideogram-4-6"): keyed("ideogram", lambda r: (200, {"object": "price_quote", "usd_micros": 60000}
                                                       if r.query.get("dry_run") else {"generation_id": "g"})),
    ("GET", "/v2/generations/g"): keyed("ideogram", lambda r: (200, {"status": "completed", "data": [{"url": srv.base + "/pic", "is_image_safe": True}]})),
    ("POST", "/v1/flux-3.1-image"): keyed("bfl", lambda r: (200, {"id": "j", "polling_url": srv.base + "/poll", "cost": 6})),
    ("GET", "/poll"): lambda r: (200, {"status": "Ready", "result": {"sample": srv.base + "/pic"}}),
    ("POST", "/v1/images/generations"): images,
    ("GET", "/pic"): lambda r: (200, pic(), "image/png"),
    ("GET", "/api/v1/models"): lambda r: (200, {"data": []}),
})
for n in ("BFL", "RECRAFT", "IDEOGRAM", "META", "ATLAS"):
    os.environ["NANOBANANA_TEST_%s_BASE" % n] = srv.base
import app as A  # noqa: E402
import personal_keys as K  # noqa: E402

A._init_keys = lambda: None
A.init_app()
A.shared.session_restoring = False
A._init_personal_keys(background=False)
c = A.app.test_client()
H = {"X-NB-Token": A.CSRF_TOKEN}
post = lambda path, body=None: c.post(path, json=body, headers=H).get_json() if body is not None else c.post(path, headers=H).get_json()
get = lambda path: c.get(path, headers=H).get_json()
making = lambda: [x for x in srv.calls if x.method == "POST" and not x.query.get("dry_run")]
out = os.path.join(P["work"], "out")
os.makedirs(out)


def generate(vendor):
    """The window's Generate on this model -> (its answer, the cards that came)."""
    srv.calls.clear()
    before = {id(g) for g in A.current_project().gallery_items.values()}
    post("/api/settings", {"model": MODEL[vendor], "aspect": "16:9", "resolution": "2K" if vendor != "recraft" else "2K",
                           "count": 1, "fixed_prompt": "a red apple", "output_dir": out})
    r = post("/api/generate")
    end = time.time() + 20
    while r.get("ok") and time.time() < end and (get("/api/status")["is_generating"] or get("/api/status")["outstanding"]):
        time.sleep(0.05)
    return r, [g for g in A.current_project().gallery_items.values() if id(g) not in before]


# ------------------------------------------------------------------ 1. the two editions know the same models
code = ("import app as A\nprint(json.dumps({'all': A._ALL_MODEL_IDS, 'quality': A.QUALITY_MODEL_IDS, 'alpha': sorted(A.BG_TRANSPARENT_MODEL_IDS),\n"
        " 'levels': {m: list(A.quality_levels(m)) for m in A.QUALITY_MODEL_IDS}, 'live': [A._live_model_name(m) for m in A._ALL_MODEL_IDS],\n"
        " 'start': A.DEFAULT_MODEL}))")
own, company = run_py("personal", code), run_py("company", code)
check("both editions: the same models, qualities, transparency, start model", own == company and len(own.get("all", [])) >= 22, own if own != company else "")
js = open(os.path.join(os.path.dirname(A.__file__), "static", "app.js"), encoding="utf-8").read()
check("the page takes no model away from the personal edition", not re.search(r"PERSONAL[^\n]*delete MODEL_SPECS", js))
check("the page: every company has its row in my keys", all(re.search(r'\{ p: "%s", vendor: true' % v, js) for v in MODEL))
check("the page sends the tab's own settings in both editions", re.search(r"^\s*vendor_opts: _vendorOpts,", js, re.M) is not None)

# ------------------------------------------------------------------ 2. putting keys in
for v in MODEL:
    r, cards = generate(v)
    check("%s without a key: said in the personal edition's words, nothing sent" % NAME[v],
          r.get("ok") is False and "내 키" in r["error"] and NAME[v] in r["error"] and not srv.calls, r)
for v in MODEL:
    srv.calls.clear()
    r = post("/api/personal/keys", {"provider": v, "key": "wrong-key-000000"})
    check("%s: a wrong key is not kept" % NAME[v], r.get("error") == "invalid_key" and not get("/api/personal/keys")["keys"][v]["set"], r)
    r = post("/api/personal/keys", {"provider": v, "key": " %s " % KEY[v]})
    check("%s: a good key is checked and kept" % NAME[v], r.get("ok") and r.get("state") == "ok", r)
    check("%s: the check makes nothing" % NAME[v], making() == [], [x.raw_path for x in making()])
check("the page gets the last four only", all(get("/api/personal/keys")["keys"][v]["tail"] == KEY[v][-4:] for v in MODEL)
      and not any(KEY[v] in json.dumps(get("/api/personal/keys")) for v in MODEL))
check("dots: all four green", get("/api/status")["vendors"] == {v: "connected" for v in MODEL}, get("/api/status")["vendors"])
check("kept only encrypted", not any(KEY[v].encode() in open(os.path.join(d, n), "rb").read()
                                     for v in MODEL for d, _, ns in os.walk(P["data"]) for n in ns))

# ------------------------------------------------------------------ 3. making pictures, both ways of sending
def all_four(way):
    for v in MODEL:
        r, cards = generate(v)
        sent = making()
        check("%s, %s: made with the person's own key" % (NAME[v], way), r.get("ok") and len(cards) == 1 and len(sent) == 1 and who(sent[0]) == v,
              (r, len(cards), [x.raw_path for x in sent]))


all_four("direct")
check("no usage is kept or sent", not os.path.exists(os.path.join(P["data"], "usage_spool.jsonl")))
check("switch to Atlas", post("/api/personal/keys", {"provider": "atlas", "key": KEY["atlas"]}).get("ok")
      and post("/api/personal/route", {"route": "atlas"}).get("route") == "atlas")
all_four("Atlas chosen")
check("Atlas chosen: Google / GPT / Seedream still go through Atlas", all(A._via_atlas(m) for m in A._ALL_MODEL_IDS if m not in A.VENDOR_MODEL_IDS))
r = post("/api/settings", {"model": "gemini-3-pro-image"}) and post("/api/generate")
check("Atlas chosen: a model Atlas has is still asked of Atlas's list", r.get("ok") is False and "아틀라스" in r["error"], r)
post("/api/personal/route", {"route": "direct"})

# ------------------------------------------------------------------ 4. a key that stops working
for v in MODEL:
    turned_down.add(v)
    r, cards = generate(v)

    check("%s turned down while making: red dot, others unchanged" % NAME[v],
          get("/api/status")["vendors"] == {x: "error" if x in turned_down else "connected" for x in MODEL}, get("/api/status")["vendors"])
    check("%s turned down: no picture" % NAME[v], cards == [])
words = [A.AppState._vendor_words(NAME[v], A._vend.VendorError(k, "HTTP 4xx"), "") for v in MODEL for k in ("auth", "balance")]
check("the words never send the person to an admin", not any("관리자" in w for w in words), words[:2])
check("the hint does not say it twice", all(A._personal_hint(w) == w for w in words[::2]), A._personal_hint(words[0]))
turned_down.clear()
A._personal_recheck()
check("a key marked rejected (also by an older build that does not know it) is checked again at the next start",
      get("/api/status")["vendors"] == {v: "connected" for v in MODEL}, get("/api/status")["vendors"])

# ------------------------------------------------------------------ 5. no internet, and taking a key out
down.update(MODEL)
r = {v: post("/api/personal/keys", {"provider": v, "key": KEY[v] + "x"}) for v in MODEL}
check("the company does not answer: kept as not checked yet", all(x.get("state") == "unchecked" for x in r.values()), r)
check("dots: yellow", set(get("/api/status")["vendors"].values()) == {"checking"}, get("/api/status")["vendors"])
down.clear()
for v in MODEL:
    c.delete("/api/personal/keys", json={"provider": v}, headers=H)
check("taken out: grey, gone from memory", set(get("/api/status")["vendors"].values()) == {"disconnected"} and not any(A.shared.vendor_keys.values()))

# ------------------------------------------------------------------ 6. the company edition is as it was
r = run_py("company", "import app as A\nA._init_keys = lambda: None\nA.init_app()\nA.shared.vendor_keys['bfl'] = 'k'\n"
           "c = A.app.test_client(); s = c.get('/api/status').get_json()\n"
           "w = [A.AppState._vendor_words('FLUX', A._vend.VendorError(k, 'x'), '') for k in ('auth', 'balance')]\n"
           "print(json.dumps({'v': s['vendors'], 'route': 'route' in s, 'atlas': any(A._via_atlas(m) for m in A._ALL_MODEL_IDS), 'admin': all('관리자' in x for x in w)}))")
check("company edition: its own dots, no Atlas, its own words",
      r == {"v": {"bfl": "connected", "recraft": "disconnected", "ideogram": "disconnected", "meta": "disconnected"}, "route": False, "atlas": False, "admin": True}, r)
srv.stop()
done()
