# -*- coding: utf-8 -*-
"""Personal edition + Atlas Cloud, generating: panel values -> Atlas body -> references fitted -> checked ->
submitted -> waited for -> saved, and every failure read the way the design says (resend only when certainly
not accepted, resend accepted-then-failed jobs because Atlas refunds them, never resend what may have been
billed). Stand-in Atlas built from the real 2026-12-09 schemas. No money.
usage: python tests/personal/t_atlas_generate.py"""
import base64
import io
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _h import FakeHTTP, check, done, isolate  # noqa: E402

P = isolate("personal")
FIX = os.path.join(HERE, "fixtures", "atlas")
K = "apikey-test0000000000000000000000000003"
from PIL import Image  # noqa: E402


def png(w, h, mode="RGB", noise=False):
    if noise:
        im = Image.frombytes("RGB", (w, h), os.urandom(w * h * 3))
    else:
        im = Image.new(mode, (w, h), (200, 30, 30, 0) if mode == "RGBA" else (200, 30, 30))
    b = io.BytesIO()
    im.save(b, format="PNG")
    return b.getvalue()


OUT_OPAQUE = png(64, 36)
OUT_ALPHA = png(64, 36, "RGBA")
fake = FakeHTTP({})
LIST = json.load(open(os.path.join(FIX, "models.json"), encoding="utf-8"))
for it in LIST["data"]:
    name = it["model"].replace("/", "__") + ".json"
    it["schema"] = fake.base + "/schemas/" + name
    fake.routes[("GET", "/schemas/" + name)] = (lambda b: (lambda req: (200, b)))(
        json.load(open(os.path.join(FIX, "schemas", name), encoding="utf-8")))
fake.routes[("GET", "/api/v1/models")] = lambda req: (200, LIST)
fake.routes[("GET", "/public/v1/balance")] = lambda req: (200, {"available": {"value": "1.0"}})
fake.routes[("GET", "/out/opaque.png")] = lambda req: (200, OUT_OPAQUE, "image/png")
fake.routes[("GET", "/out/alpha.png")] = lambda req: (200, OUT_ALPHA, "image/png")
fake.routes[("GET", "/out/x.svg")] = lambda req: (200, b"<svg xmlns='http://www.w3.org/2000/svg' width='8' height='8'/>", "image/svg+xml")
os.environ["NANOBANANA_TEST_ATLAS_BASE"] = fake.base

# scripted Atlas: each submit takes the next answer of `plan`; each prediction answers from `preds`
sent, plan, preds = [], [], {}


def submit(req):
    sent.append(req.body)
    step = plan.pop(0) if plan else ("ok", "completed", "/out/opaque.png")
    if step[0] == "http":
        return step[1], {"code": step[1], "msg": step[2]}
    pid = "p%d" % len(sent)
    preds[pid] = step
    return 200, {"code": 200, "data": {"id": pid, "status": "processing"}}


def prediction(req):
    pid = req.path.rsplit("/", 1)[1]
    step = preds.get(pid)
    if not step:
        return 404, {"code": 404, "msg": "not found"}
    _, status, extra = step
    if status == "http401":
        return 401, {"code": 401, "msg": "unauthorized"}
    if status == "completed":
        return 200, {"code": 200, "data": {"id": pid, "status": "completed", "outputs": [fake.base + extra]}}
    if status == "processing":
        return 200, {"code": 200, "data": {"id": pid, "status": "processing"}}
    return 200, {"code": 200, "data": {"id": pid, "status": status, "error": "x", "error_code": extra}}


fake.routes[("POST", "/api/v1/model/generateImage")] = submit


class _PredRoutes(dict):
    def get(self, key, default=None):
        if key[0] == "GET" and key[1].startswith("/api/v1/model/prediction/"):
            return prediction
        return dict.get(self, key, default)


fake.routes = _PredRoutes(fake.routes)

import app as A  # noqa: E402
import personal_keys as PK  # noqa: E402

A._init_keys = lambda: None
A.init_app()
A.shared.session_restoring = False
A.ATLAS_RETRY_DELAY_S = 0.05
A.ATLAS_FAILED_RETRY_S = 0.05
PK.save(A._user_data_dir(), {"v": 1, "route": "atlas",
                             "keys": {"atlas": {"key": K, "state": "ok", "checked_at": "", "models_off": []}}})
A._init_personal_keys(background=False)
A._atlas_refresh(force=True)
c = A.app.test_client()
H = {"X-NB-Token": A.CSRF_TOKEN}
st = A.current_project()


def run(model, aspect, res, refs=(), prompt="[Image 1] a red apple", bg=False, quality="", fmt="png", steps=()):
    sent.clear()
    plan[:] = list(steps)
    snaps = [Image.open(io.BytesIO(r)) if r else None for r in refs]
    cfg = A._gen_img_cfg(model, aspect, res, quality, 0, 0, bg, snaps, "high", fmt)
    job = {"index": 0, "total": 1, "seed": 1, "preferred_provider": "studio"}
    r = st.generate_one_image(job, prompt, list(refs), model, cfg, ["IMAGE"])
    return r, cfg


r, cfg = run("seedream-5-5-261028", "16:9", "2K", refs=[png(320, 180), png(200, 200)])
b = sent[0] if sent else {}
check("seedream 5.5 + 2 refs -> edit id, refs as data URLs in order, prompt 'image 1'",
      b.get("model") == "bytedance/seedream-v5.5/edit" and len(b.get("reference_images", [])) == 2
      and b["reference_images"][0].startswith("data:image/png;base64,") and "image 1" in b.get("prompt", "")
      and b.get("size") == "2816*1584", {k: (v if k != "reference_images" else len(v)) for k, v in b.items()})
check("success: picture, api_used atlas, atlas ids", r.get("status") == "success" and r.get("api_used") == "atlas"
      and r.get("atlas_id") == "p1" and r.get("atlas_model") == "bytedance/seedream-v5.5/edit" and r["image"].size == (64, 36),
      (r.get("status"), r.get("error")))
r, cfg = run("seedream-5-5-261028", "16:9", "2K", refs=[None, png(200, 200)])
check("slot hole [None, ref] -> one ref", len((sent[0] if sent else {}).get("reference_images", [])) == 1)
r, cfg = run("gpt-image-2.6-flare", "1:1", "2K", refs=[png(100, 100)], quality="low")
b = sent[0] if sent else {}
check("gpt refs go in `images`, prompt kept as written", "images" in b and "reference_images" not in b
      and b.get("prompt") == "[Image 1] a red apple", list(b))
r, cfg = run("gpt-image-2.6-flare", "1:1", "1K", quality="low", bg=True, steps=[("ok", "completed", "/out/alpha.png")])
check("gpt transparent: alpha kept, says transparent", r.get("status") == "success" and r.get("background") == "transparent"
      and r["image"].mode in ("RGBA", "LA"), (r.get("status"), r.get("background")))
r, cfg = run("gpt-image-2.6-flare", "1:1", "1K", quality="low", fmt="svg", steps=[("ok", "completed", "/out/x.svg")])
check("svg comes back as the file itself", r.get("status") == "success" and r.get("ext") == "svg" and r.get("raw", b"").startswith(b"<svg")
      and cfg.get("output_format") == "svg", (r.get("status"), r.get("error")))

r, _ = run("seedream-5-5-261028", "1:1", "2K", steps=[("ok", "failed", 5), ("ok", "completed", "/out/opaque.png")])
check("accepted then failed (refunded) -> sent again, success", len(sent) == 2 and r.get("status") == "success", (len(sent), r.get("error")))
r, _ = run("seedream-5-5-261028", "1:1", "2K", steps=[("ok", "failed", 1039)])
check("moderation -> 1 submit, failed, not maybe_billed", len(sent) == 1 and r.get("status") == "failed"
      and not r.get("maybe_billed") and "검수" in r.get("error", ""), (len(sent), r))
r, _ = run("seedream-5-5-261028", "1:1", "2K", steps=[("http", 500, "boom")])
check("500 on submit -> 1 submit, maybe_billed", len(sent) == 1 and r.get("maybe_billed") and r.get("status") == "failed", (len(sent), r))
r, _ = run("seedream-5-5-261028", "1:1", "2K", steps=[("http", 429, "rate limit"), ("ok", "completed", "/out/opaque.png")])
check("429 then ok -> 2 submits, success", len(sent) == 2 and r.get("status") == "success", (len(sent), r.get("error")))
r, _ = run("seedream-5-5-261028", "1:1", "2K", steps=[("http", 402, "insufficient balance")])
dot = c.get("/api/status", headers=H).get_json().get("atlas")
check("402 -> no resend, readable, dot not red", len(sent) == 1 and "잔액" in r.get("error", "") and dot != "error", (r.get("error"), dot))
r, _ = run("seedream-5-5-261028", "1:1", "2K", steps=[("http", 401, "unauthorized")])
dot = c.get("/api/status", headers=H).get_json().get("atlas")
check("401 -> the atlas dot goes red", dot == "error" and len(sent) == 1, dot)
with A._personal_lock:
    A._personal["rec"]["keys"]["atlas"]["state"] = "ok"

big = png(1800, 1800, noise=True)                       # ~9.7 MB PNG: over Nano Banana's 7 MB per picture
r, _ = run("gemini-nano-banana-2.1", "1:1", "1K", refs=[big])
ref = (sent[0] if sent else {}).get("reference_images", [""])[0]
raw_len = len(base64.b64decode(ref.split(",", 1)[1])) if "," in ref else 10 ** 9
check("a big reference is fitted under Nano Banana's 7 MB before sending", r.get("status") == "success" and len(ref) <= 7 * 2 ** 20,
      (len(big), raw_len, len(ref), r.get("error")))

plan[:] = [("ok", "processing", None)]
sent.clear()
t = threading.Timer(0.5, lambda: setattr(st, "cancel_flag", True))
t.start()
cfg = A._gen_img_cfg("seedream-5-5-261028", "1:1", "2K", "", 0, 0, False, [], "", "png")
r = st.generate_one_image({"index": 0, "total": 1, "seed": 1, "preferred_provider": "studio"}, "x", [], "seedream-5-5-261028", cfg, ["IMAGE"])
st.cancel_flag = False
check("Stop while waiting -> cancelled, not sent again, may be billed", r.get("status") == "cancelled" and len(sent) == 1
      and r.get("maybe_billed"), (r.get("status"), len(sent)))

cfg_atlas = A._gen_img_cfg("seedream-5-5-261028", "1:1", "2K", "", 0, 0, False, [], "", "png")
c.post("/api/personal/route", headers=H, json={"route": "direct"})
cfg_direct = A._gen_img_cfg("seedream-5-5-261028", "1:1", "2K", "", 0, 0, False, [], "", "png")
check("toggle during a batch: a queued job keeps its route (img_cfg snapshot)", cfg_atlas.get("route") == "atlas"
      and "route" not in cfg_direct, (cfg_atlas.get("route"), cfg_direct))
check("direct mode img_cfg is the direct one, byte for byte",
      cfg_direct == {"size": "2K", "seedream_aspect": "1:1", "output_format": "png", "background": "auto"}, cfg_direct)
sent.clear()
plan[:] = []
r = st.generate_one_image({"index": 0, "total": 1, "seed": 1, "preferred_provider": "studio"}, "x", [], "seedream-5-5-261028",
                          cfg_atlas, ["IMAGE"])
check("...and is sent to Atlas even after switching to direct", len(sent) == 1 and r.get("api_used") == "atlas", (len(sent), r.get("error")))
c.post("/api/personal/route", headers=H, json={"route": "atlas"})

# through the window: a refused value queues nothing; a good one lands in the gallery with the Atlas record
c.post("/api/settings", headers=H, json={"model": "gpt-image-2.6-flare", "aspect": "16:9", "resolution": "1K", "quality": "low",
                                        "count": 1, "fixed_prompt": "a red apple"})
g = c.post("/api/generate", headers=H, json={"prompt": "a red apple"}).get_json()
check("refused value -> /api/generate refuses, nothing queued", g.get("ok") is False and "아틀라스가 이 값을 받지 않아요" in g.get("error", "")
      and st.get_queue_outstanding() == 0, g)
c.post("/api/settings", headers=H, json={"model": "seedream-5-5-261028", "aspect": "1:1", "resolution": "2K", "count": 1,
                                        "fixed_prompt": "a red apple"})
plan[:] = []
g = c.post("/api/generate", headers=H, json={"prompt": "a red apple"}).get_json()
deadline = time.time() + 60
items = []
while time.time() < deadline:
    items = c.get("/api/gallery", headers=H).get_json().get("items") or []
    if items:
        break
    time.sleep(0.3)
gs = {}
if items:
    gs = st.gallery_items.get(items[0]["filepath"], {}).get("generation_settings", {})
check("window batch saved with route / atlas ids / size", g.get("ok") and items and items[0].get("api_used") == "atlas"
      and gs.get("route") == "atlas" and gs.get("atlas_id") and gs.get("atlas_model") == "bytedance/seedream-v5.5/text-to-image"
      and gs.get("atlas_size") == "2048*2048", (g, gs))
# ---------------------------------------------------------------- review fixes (2026-12-09)
r, _ = run("seedream-5-5-261028", "1:1", "2K", refs=[None, png(64, 64), png(32, 32)], prompt="the cat from [Image 2] in the hat from [Image 3]")
b = sent[0] if sent else {}
check("empty slot: mentions follow their picture ([Image 2] -> image 1, [Image 3] -> image 2)",
      b.get("prompt") == "the cat from image 1 in the hat from image 2" and len(b.get("reference_images", [])) == 2, b.get("prompt"))
r, cfg = run("gpt-image-2.6-flare", "auto", "4K", refs=[png(90, 160)], quality="low")
check("GPT auto + a 9:16 reference at 4K -> the 4K 9:16 size, not a bare auto", cfg["body"].get("size") == "2160x3840", cfg["body"].get("size"))
cfg = A._gen_img_cfg("gpt-image-2.6-flare", "1:1", "1K", "low", 0, 0, True, [], "high", "svg")
check("SVG: the hidden transparency box is not sent", "background" not in cfg["body"] and cfg["body"].get("output_format") == "svg", cfg["body"])
try:
    A._gen_img_cfg("gpt-image-2", "1:1", "2K", "low", 0, 0, False, [Image.new("RGB", (8, 8))] * 12, "high", "png")
    too_many = "queued"
except A._atlas_mod.Refused as e:
    too_many = str(e)
check("more references than Atlas takes -> refused before queueing, in words", "레퍼런스 12장" in too_many and "10장까지" in too_many, too_many)
r, _ = run("seedream-5-5-261028", "1:1", "2K", steps=[("ok", "http401", None)])
check("401 while waiting for an accepted job -> may be billed, job id kept", r.get("status") == "failed" and r.get("maybe_billed")
      and r.get("atlas_id") == "p1" and len(sent) == 1, r)
with A._personal_lock:
    A._personal["rec"]["keys"]["atlas"]["state"] = "ok"
r, _ = run("seedream-5-5-261028", "1:1", "2K", steps=[("http", 400, "bad key " + K)])
check("the key never shows in an error, even when Atlas repeats it", K not in r.get("error", "") and "***" in r.get("error", ""), r.get("error"))
check("start Quality Atlas lacks (gpt-image-2 auto) -> the window's pick (high); a chosen one is left alone",
      A._atlas_mod.fit_start_quality(A._atlas_catalog(), "gpt-image-2", "auto", False) == "high"
      and A._atlas_mod.fit_start_quality(A._atlas_catalog(), "gpt-image-2", "max", False) == "high"
      and A._atlas_mod.fit_start_quality(A._atlas_catalog(), "gpt-image-2.6-flare", "max", False) == "max")

# a stale list is fetched in the background: Generate answers at once (a slow answer made people click twice)
_list_route = fake.routes[("GET", "/api/v1/models")]
list_calls = []


def slow_list(req):
    list_calls.append(1)
    time.sleep(3)
    return 200, LIST


fake.routes[("GET", "/api/v1/models")] = slow_list
with A._atlas_lock:
    A._atlas["at"] = 0.0
    A._atlas["failed_at"] = 0.0
c.post("/api/settings", headers=H, json={"model": "seedream-5-5-261028", "aspect": "1:1", "resolution": "2K", "count": 1,
                                        "fixed_prompt": "a red apple"})
t0 = time.time()
g = c.post("/api/generate", headers=H, json={"prompt": "a red apple"}).get_json()
took = time.time() - t0
check("stale list: /api/generate answers without waiting for Atlas", g.get("ok") and took < 1.5, (round(took, 2), g))
deadline = time.time() + 30
while time.time() < deadline and st.get_queue_outstanding():
    time.sleep(0.2)
time.sleep(3.5)
# a dead list address is not asked again for every call
fake.routes[("GET", "/api/v1/models")] = lambda req: (list_calls.append(1) or (500, {"msg": "down"}))
with A._atlas_lock:
    A._atlas["at"] = 0.0
    A._atlas["failed_at"] = 0.0
list_calls.clear()
for _ in range(5):
    A._atlas_catalog(block=True)
check("list down: one fetch, then a pause (not one per call)", len(list_calls) == 1, len(list_calls))
fake.routes[("GET", "/api/v1/models")] = _list_route
with A._atlas_lock:
    A._atlas["failed_at"] = 0.0
A._atlas_refresh(force=True)

# Nano Banana with only the Atlas key: no Google client needed
c.post("/api/settings", headers=H, json={"model": "gemini-nano-banana-2.1", "aspect": "1:1", "resolution": "1K", "count": 1,
                                        "fixed_prompt": "a red apple"})
plan[:] = []
sent.clear()
g = c.post("/api/generate", headers=H, json={"prompt": "a red apple"}).get_json()
deadline = time.time() + 30
while time.time() < deadline and st.get_queue_outstanding():
    time.sleep(0.2)
check("Nano Banana with only an Atlas key: queued and sent to Atlas", g.get("ok") and any(b.get("model") == "google/nano-banana-2.1/text-to-image" for b in sent),
      (g, [b.get("model") for b in sent]))
# a model that takes references as addresses only (Nano Banana Pro's docs: "List of URLs"): a 400 for the
# inline pictures (no job, no charge) -> uploaded to Atlas's file store (docs/upload-files) -> sent once more
uploads = []


def upload_route(req):
    uploads.append(req)
    return 200, {"url": fake.base + "/up/%d.png" % len(uploads)}


fake.routes[("POST", "/api/v1/model/uploadMedia")] = upload_route
r, _ = run("gemini-3-pro-image", "1:1", "2K", refs=[png(64, 64)], steps=[("http", 400, "invalid images"), ("ok", "completed", "/out/opaque.png")])
up = uploads[0] if uploads else None
check("references refused inline -> uploaded (multipart, field 'file') and sent once more as addresses",
      r.get("status") == "success" and len(sent) == 2 and len(uploads) == 1
      and (sent[1].get("images") or [""])[0] == fake.base + "/up/1.png"
      and up is not None and b'name="file"' in up.raw and b"\x89PNG" in up.raw
      and up.headers.get("content-type", "").startswith("multipart/form-data; boundary=")
      and up.headers.get("authorization") == "Bearer " + K, (r.get("error"), len(sent), len(uploads)))
uploads.clear()
r, _ = run("gemini-3-pro-image", "1:1", "2K", steps=[("http", 400, "bad prompt")])
check("a 400 without references: not sent again, nothing uploaded", len(sent) == 1 and not uploads and r.get("status") == "failed",
      (len(sent), len(uploads)))
fake.routes[("POST", "/api/v1/model/uploadMedia")] = lambda req: (500, {"msg": "down"})
r, _ = run("gemini-3-pro-image", "1:1", "2K", refs=[png(64, 64)], steps=[("http", 400, "invalid images")])
check("upload fails -> says so, nothing billed, not sent again", len(sent) == 1 and "올리지 못했어요" in r.get("error", "")
      and not r.get("maybe_billed"), r.get("error"))
done()
