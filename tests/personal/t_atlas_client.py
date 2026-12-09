# -*- coding: utf-8 -*-
"""Atlas Cloud transport: submit -> wait -> download, the key check, and how each failure is read.
Shapes copied from real answers (2026-12-09, a zero-balance key): balance 200 {"available": {"value": ...}},
wrong key 401 {"error": {"code": "invalid_api_key"}}, unknown prediction 404 {"code": 404, "msg": "not found"},
submit with no balance 402 {"code": 402, "msg": "insufficient balance"}. Stand-in server, no money.
usage: python tests/personal/t_atlas_client.py"""
import io
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _h import FakeHTTP, check, done, isolate  # noqa: E402

P = isolate("personal")
import atlas  # noqa: E402
from PIL import Image  # noqa: E402

K = "apikey-test0000000000000000000000000001"
buf = io.BytesIO()
Image.new("RGB", (64, 36), (10, 200, 30)).save(buf, format="PNG")
PNG = buf.getvalue()
polls = {}
fake = FakeHTTP({})
R = fake.routes


def authed(req):
    return req.headers.get("authorization") == "Bearer " + K


def submit_route(req):
    if not authed(req):
        return 401, {"code": 401, "msg": "unauthorized"}
    p = (req.body or {}).get("prompt", "")
    if p == "wrap":
        return 200, {"code": 200, "message": "", "data": {"id": "p1", "status": "processing"}}
    if p == "top":
        return 200, {"id": "p2", "status": "processing", "outputs": [], "urls": {}}
    if p == "slow":
        time.sleep(2.5)
        return 200, {"code": 200, "data": {"id": "p9"}}
    if p == "garbled":
        return 200, {"code": 200, "data": {}}
    code = int(p[1:]) if p.startswith("e") else 400
    msg = {402: "insufficient balance", 429: "rate limit"}.get(code, "x")
    return code, {"code": code, "msg": msg, "request_id": "rid-%d" % code}


def prediction(pid, seq):
    def fn(req):
        if not authed(req):
            return 401, {"code": 401, "msg": "unauthorized"}
        n = polls.get(pid, 0)
        polls[pid] = n + 1
        return 200, seq[min(n, len(seq) - 1)]
    return fn


R[("POST", "/api/v1/model/generateImage")] = submit_route
R[("GET", "/api/v1/model/prediction/p1")] = prediction("p1", [
    {"code": 200, "data": {"id": "p1", "status": "created"}},
    {"code": 200, "data": {"id": "p1", "status": "processing"}},
    {"code": 200, "data": {"id": "p1", "status": "completed", "outputs": [fake.base + "/out/p1.png"]}}])
R[("GET", "/api/v1/model/prediction/p2")] = prediction("p2", [
    {"id": "p2", "status": "processing", "outputs": []},
    {"id": "p2", "status": "completed", "outputs": [fake.base + "/out/p1.png"]}])
R[("GET", "/api/v1/model/prediction/pf")] = prediction("pf", [{"code": 200, "data": {"status": "failed", "error": "x", "error_code": 5}}])
R[("GET", "/api/v1/model/prediction/pm")] = prediction("pm", [{"code": 200, "data": {"status": "failed", "error": "nsfw", "error_code": 1039}}])
R[("GET", "/api/v1/model/prediction/pt")] = prediction("pt", [{"code": 200, "data": {"status": "timeout"}}])
R[("GET", "/api/v1/model/prediction/pe")] = prediction("pe", [{"code": 200, "data": {"status": "completed", "outputs": []}}])
R[("GET", "/api/v1/model/prediction/pslow")] = prediction("pslow", [{"code": 200, "data": {"status": "processing"}}])
R[("GET", "/out/p1.png")] = lambda req: (200, PNG, "image/png")
R[("GET", "/public/v1/balance")] = lambda req: (
    (200, {"object": "balance", "available": {"value": "0.000000", "currency": "usd"}}) if authed(req) else
    (401, {"error": {"type": "authentication_error", "code": "invalid_api_key", "message": "invalid api key"}}))
os.environ["NANOBANANA_TEST_ATLAS_BASE"] = fake.base
no_sleep = lambda s: None  # noqa: E731
seen_errors = []


def kind_of(fn):
    try:
        fn()
    except atlas.AtlasError as e:
        seen_errors.append(e)
        return e.kind
    return "no error"


def body(prompt):
    return {"model": "bytedance/seedream-v5.5/text-to-image", "prompt": prompt, "size": "2048*2048"}


check("submit: data-wrapped", atlas.submit(K, body("wrap")) == "p1")
check("submit: top-level shape", atlas.submit(K, body("top")) == "p2")
check("wait: created -> processing -> completed", atlas.wait(K, "p1", sleep=no_sleep) == [fake.base + "/out/p1.png"])
check("wait: top-level shape", atlas.wait(K, "p2", sleep=no_sleep) == [fake.base + "/out/p1.png"])
check("download bytes", atlas.download(fake.base + "/out/p1.png")[:8] == b"\x89PNG\r\n\x1a\n")
dl = [r for r in fake.calls if r.path == "/out/p1.png"]
check("the key never goes to the result address", dl and all("authorization" not in r.headers for r in dl))
for code, kind in ((429, "retry"), (503, "retry"), (500, "maybe_billed"), (502, "maybe_billed"), (504, "maybe_billed"),
                   (401, "auth"), (402, "balance"), (400, "refused"), (403, "refused"), (404, "refused"),
                   (413, "refused"), (451, "refused")):
    check("submit %d -> %s" % (code, kind), kind_of(lambda: atlas.submit(K, body("e%d" % code))) == kind)
e402 = [e for e in seen_errors if e.kind == "balance"][-1]
check("402 keeps Atlas's words and the request id", "insufficient balance" in str(e402) and e402.request_id == "rid-402", str(e402))
check("read timeout after sending -> maybe_billed", kind_of(lambda: atlas.submit(K, body("slow"), timeout=1)) == "maybe_billed")
check("200 without an id -> maybe_billed", kind_of(lambda: atlas.submit(K, body("garbled"))) == "maybe_billed")
check("wrong key on submit -> auth", kind_of(lambda: atlas.submit("apikey-wrong", body("wrap"))) == "auth")
check("status failed -> failed (refunded)", kind_of(lambda: atlas.wait(K, "pf", sleep=no_sleep)) == "failed")
check("error_code 1039 -> moderation", kind_of(lambda: atlas.wait(K, "pm", sleep=no_sleep)) == "moderation")
check("status timeout -> failed", kind_of(lambda: atlas.wait(K, "pt", sleep=no_sleep)) == "failed")
check("completed without outputs -> lost_result", kind_of(lambda: atlas.wait(K, "pe", sleep=no_sleep)) == "lost_result")
check("cancel stops waiting", kind_of(lambda: atlas.wait(K, "pslow", should_cancel=lambda: True, sleep=no_sleep)) == "cancelled")
t0 = [0.0]
check("waiting past the limit -> lost_result",
      kind_of(lambda: atlas.wait(K, "pslow", max_s=10, sleep=lambda s: t0.__setitem__(0, t0[0] + s), clock=lambda: t0[0])) == "lost_result")
check("unknown prediction (404) repeatedly -> lost_result", kind_of(lambda: atlas.wait(K, "nope", sleep=no_sleep)) == "lost_result")
check("key check ok / invalid", atlas.check_key(K)[0] == "ok" and atlas.check_key("apikey-wrong")[0] == "invalid")
fake.stop()
os.environ["NANOBANANA_TEST_ATLAS_BASE"] = "http://127.0.0.1:9"
check("connection refused before sending -> retry", kind_of(lambda: atlas.submit(K, body("wrap"), timeout=3)) == "retry")
check("key check without the internet -> unknown", atlas.check_key(K)[0] == "unknown")
check("the key is never in an error text", all(K not in str(e) and K not in repr(e.__dict__) for e in seen_errors))
check("no enable_sync_mode is ever sent", all("enable_sync_mode" not in (r.body or {}) for r in fake.calls if r.method == "POST"))
done()
