# -*- coding: utf-8 -*-
"""Personal edition + Atlas Cloud, the app side: the Atlas key and the direct/Atlas switch in the key vault, the
model list the window reads, the top-right dot, and the gate before generating. Stand-in Atlas server built from
the real 2026-12-09 list and schemas. No money; nothing goes to the company.
usage: python tests/personal/t_atlas_app.py"""
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _h import FakeHTTP, check, done, isolate, run_py  # noqa: E402

P = isolate("personal")
FIX = os.path.join(HERE, "fixtures", "atlas")
K = "apikey-test0000000000000000000000000002"

fake = FakeHTTP({})
LIST = json.load(open(os.path.join(FIX, "models.json"), encoding="utf-8"))
for it in LIST["data"]:
    name = it["model"].replace("/", "__") + ".json"
    it["schema"] = fake.base + "/schemas/" + name
    fake.routes[("GET", "/schemas/" + name)] = (lambda b: (lambda req: (200, b)))(
        json.load(open(os.path.join(FIX, "schemas", name), encoding="utf-8")))
fake.routes[("GET", "/api/v1/models")] = lambda req: (200, LIST)
fake.routes[("GET", "/public/v1/balance")] = lambda req: (
    (200, {"object": "balance", "available": {"value": "0.000000"}}) if req.headers.get("authorization") == "Bearer " + K
    else (401, {"error": {"code": "invalid_api_key", "message": "invalid api key"}}))
os.environ["NANOBANANA_TEST_ATLAS_BASE"] = fake.base

opened = []
_real_open = urllib.request.OpenerDirector.open      # urlopen and every opener of our own (no redirects) end here


def _spy(self, req, *a, **k):
    opened.append(req.full_url if hasattr(req, "full_url") else str(req))
    return _real_open(self, req, *a, **k)


urllib.request.OpenerDirector.open = _spy

import app as A  # noqa: E402
import personal_keys as PK  # noqa: E402

A._init_keys = lambda: None
A.init_app()
A.shared.session_restoring = False
c = A.app.test_client()
H = {"X-NB-Token": A.CSRF_TOKEN}
dd = A._user_data_dir()


def models_calls():
    return sum(1 for r in fake.calls if r.path == "/api/v1/models")


# an old vault record (before Atlas) opens as direct, keys intact
PK.save(dd, {"v": 1, "keys": {"studio": {"key": "AIza-demo-1111", "state": "ok", "checked_at": "", "models_off": []}}})
A._init_personal_keys(background=False)
r = c.get("/api/personal/keys", headers=H).get_json()
check("old vault record (no route) reads as direct", r.get("route") == "direct" and r["keys"]["studio"]["set"], r)
check("the atlas row exists, empty", r["keys"].get("atlas", {}).get("set") is False, r["keys"].get("atlas"))

r = c.post("/api/personal/keys", headers=H, json={"provider": "atlas", "key": "apikey-wrong-000000000000000"}).get_json()
check("wrong atlas key refused (401 on the free balance call)", r.get("error") == "invalid_key", r)
r = c.post("/api/personal/keys", headers=H, json={"provider": "atlas", "key": "  Bearer " + K + " "}).get_json()
check("atlas key checked and saved", r.get("ok") and r.get("state") == "ok", r)
pub = c.get("/api/personal/keys", headers=H).get_json()["keys"]["atlas"]
vault = open(os.path.join(dd, PK.VAULT_NAME + ".vault"), "rb").read()
check("only the last 4 shown; the vault is not plain text", pub["tail"] == K[-4:] and K.encode() not in vault, pub)
check("the studio key is still there", c.get("/api/personal/keys", headers=H).get_json()["keys"]["studio"]["set"])

# the switch
n0 = models_calls()
r = c.post("/api/personal/route", headers=H, json={"route": "atlas"}).get_json()
check("route switched to atlas", r.get("ok") and r.get("route") == "atlas", r)
check("switching to atlas fetched the list once", models_calls() - n0 == 1, models_calls() - n0)
check("bad route refused", c.post("/api/personal/route", headers=H, json={"route": "x"}).get_json().get("ok") is False)
check("a new tab in atlas mode starts on 3 Pro (Atlas has no NB3)", A.create_project(activate=False).model == "gemini-3-pro-image")
A._init_personal_keys(background=False)
check("the switch survives a restart", c.get("/api/personal/keys", headers=H).get_json().get("route") == "atlas")

at = c.get("/api/personal/atlas", headers=H).get_json()
check("/api/personal/atlas: route + per-model state + combos", at.get("route") == "atlas"
      and at["models"]["seedream-5-5-261028"]["open"] and at["models"]["seedream-5-5-261028"]["edit"]["max_refs"] == 10
      and at["models"]["gemini-nano-banana-3"] == {"open": False, "why": "아틀라스에 아직 없음", "t2i": None, "edit": None}, at.get("route"))
check("/api/personal/atlas needs the window token", c.get("/api/personal/atlas").status_code == 403)
check("the catalog copy is on disk", os.path.isfile(os.path.join(dd, "atlas_catalog.json")))

# the dot
st = c.get("/api/status", headers=H).get_json()
check("atlas mode: status says route atlas, atlas dot green", st.get("route") == "atlas" and st.get("atlas") == "connected", st.get("atlas"))


def gate(model):
    with A.app.test_request_context():
        res = A._client_gate(model)
        return None if res is None else res.get_json().get("error", "")


check("gate: atlas mode, open model, key ok -> passes", gate("seedream-5-5-261028") is None, gate("seedream-5-5-261028"))
check("gate: atlas mode, NB3 -> 아틀라스에 아직 없음", "아틀라스에 아직 없음" in (gate("gemini-nano-banana-3") or ""))
c.delete("/api/personal/keys", headers=H, json={"provider": "atlas"})
check("gate: atlas mode, no atlas key -> 아틀라스 키 필요", "아틀라스 키 필요" in (gate("gpt-image-2") or ""))
check("no atlas key: dot grey", c.get("/api/status", headers=H).get_json().get("atlas") == "disconnected")

c.post("/api/personal/route", headers=H, json={"route": "direct"})
check("a new tab in direct mode starts on NB3", A.create_project(activate=False).model == "gemini-nano-banana-3")
st = c.get("/api/status", headers=H).get_json()
check("direct mode: the three company dots as before", st.get("route") == "direct"
      and st.get("studio") == "connected" and st.get("openai") == "disconnected", (st.get("studio"), st.get("openai")))
check("gate: direct mode unchanged (studio key -> gemini passes, no openai key -> refused)",
      gate("gemini-3-pro-image") is None and gate("gpt-image-2"), (gate("gemini-3-pro-image"), gate("gpt-image-2")))

# the list cannot be fetched: the copy is used; with no copy everything is locked
c.post("/api/personal/keys", headers=H, json={"provider": "atlas", "key": K})
c.post("/api/personal/route", headers=H, json={"route": "atlas"})
os.environ["NANOBANANA_TEST_ATLAS_BASE"] = "http://127.0.0.1:9"
A._atlas_refresh(force=True)
at = c.get("/api/personal/atlas", headers=H).get_json()
check("list unreachable -> the last copy is used", at["models"]["gpt-image-2"]["open"], at["models"]["gpt-image-2"].get("why"))
os.remove(os.path.join(dd, "atlas_catalog.json"))
with A._atlas_lock:
    A._atlas["cat"] = None
A._atlas_refresh(force=True)
at = c.get("/api/personal/atlas", headers=H).get_json()
check("no list and no copy -> all locked with the text",
      all((not v["open"]) and v["why"] == "아틀라스 목록을 받지 못했어요" for v in at["models"].values()))
os.environ["NANOBANANA_TEST_ATLAS_BASE"] = fake.base

check("nothing went anywhere but the stand-in Atlas",
      all(u.startswith(fake.base) or u.startswith("http://127.0.0.1:9") for u in opened), [u for u in opened if not u.startswith(fake.base)][:3])

# review fixes (2026-12-09)
# the vault could not be opened yet: switching would have written a record without the keys over them
before = sorted((PK.load(dd)[1] or {}).get("keys") or {})
with A._personal_lock:
    A._personal["phase"] = "unreadable"
r = c.post("/api/personal/route", headers=H, json={"route": "direct"}).get_json()
with A._personal_lock:
    A._personal["phase"] = "ready"
after = sorted((PK.load(dd)[1] or {}).get("keys") or {})
check("vault not opened: the switch is refused and the saved keys stay", r.get("ok") is False and r.get("error") == "vault_unreadable"
      and before == after and "atlas" in after, (r, before, after))


# a build from before the switch marks the Atlas key rejected (it does not know "atlas"): checked again at start
def _reject(rec):
    rec["keys"]["atlas"]["state"] = "rejected"


A._personal_update(_reject)
A._personal_recheck()
check("an Atlas key marked rejected is checked again at start (free) -> ok",
      c.get("/api/personal/keys", headers=H).get_json()["keys"]["atlas"]["state"] == "ok")

r = run_py("company", "import app as A\nA._init_keys = lambda: None\nA.init_app()\n"
           "cl = A.app.test_client()\n"
           "print(json.dumps([cl.post('/api/personal/route', json={'route': 'atlas'}, headers={'X-NB-Token': A.CSRF_TOKEN}).status_code,"
           " cl.get('/api/personal/atlas').status_code, 'route' in cl.get('/api/status').get_json()]))")
check("company edition: no switch, no list, no route in status", r == [404, 404, False], r)
done()
