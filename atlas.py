# -*- coding: utf-8 -*-
"""Atlas Cloud (atlascloud.ai) for the personal edition (design 2026-12-09,
docs/superpowers/specs/2026-12-09-nanobanana-personal-atlas-design.md).

One Atlas key instead of a key per company. This module knows WHICH of our models go to which Atlas model and
HOW our panel values are written for it; WHETHER a model is open today and WHICH values it takes come from
Atlas's public list and per-model schemas (no key needed), so models opening and closing need no app update.
Anything a schema does not allow is refused - never sent as a different value.

No Flask, no app import (like personal_keys.py): app.py wires this in, personal edition only. Nothing here
talks to the company gateway."""
import concurrent.futures
import json
import os
import sys
import time
import urllib.error
import urllib.request

import vendors as _vend

# ------------------------------------------------------------------ the model map (the part we decide)
# app model id -> Atlas ids (text-to-image, edit = with references) and how its values are written.
# Nano Banana 3 is not on Atlas yet (2026-12-09 "Coming Soon"): the expected ids are registered so it opens
# by itself the day Atlas lists it with Nano Banana's fields.
MODELS = {
    "gemini-3-pro-image": {"t2i": "google/nano-banana-pro/text-to-image", "edit": "google/nano-banana-pro/edit", "family": "gemini"},
    "gemini-3.1-flash-image": {"t2i": "google/nano-banana-2/text-to-image", "edit": "google/nano-banana-2/edit", "family": "gemini"},
    "gemini-nano-banana-2.1": {"t2i": "google/nano-banana-2.1/text-to-image", "edit": "google/nano-banana-2.1/edit", "family": "gemini"},
    "gemini-3.1-flash-lite-image": {"t2i": "google/nano-banana-2-lite/text-to-image", "edit": "google/nano-banana-2-lite/edit", "family": "gemini"},
    "gemini-2.5-flash-image": {"t2i": "google/nano-banana/text-to-image", "edit": "google/nano-banana/edit", "family": "gemini"},
    "gemini-nano-banana-3": {"t2i": "google/nano-banana-3/text-to-image", "edit": "google/nano-banana-3/edit", "family": "gemini",
                             "expected": True},
    "seedream-5-5-261028": {"t2i": "bytedance/seedream-v5.5/text-to-image", "edit": "bytedance/seedream-v5.5/edit", "family": "seedream"},
    "seedream-5-0-pro-260628": {"t2i": "bytedance/seedream-v5.0-pro/text-to-image", "edit": "bytedance/seedream-v5.0-pro/edit", "family": "seedream"},
    "seedream-5-0-flash-260915": {"t2i": "bytedance/seedream-v5.0-flash/text-to-image", "edit": "bytedance/seedream-v5.0-flash/edit", "family": "seedream"},
    "seedream-4-5-251128": {"t2i": "bytedance/seedream-v4.5", "edit": "bytedance/seedream-v4.5/edit", "family": "seedream"},
    "gpt-image-2": {"t2i": "openai/gpt-image-2/text-to-image", "edit": "openai/gpt-image-2/edit", "family": "gpt"},
    "gpt-image-2.5-flare": {"t2i": "openai/gpt-image-2.5-flare/text-to-image", "edit": "openai/gpt-image-2.5-flare/edit", "family": "gpt"},
    "gpt-image-2.5-sunburst": {"t2i": "openai/gpt-image-2.5-sunburst/text-to-image", "edit": "openai/gpt-image-2.5-sunburst/edit", "family": "gpt"},
    "gpt-image-2.6-flare": {"t2i": "openai/gpt-image-2.6-flare/text-to-image", "edit": "openai/gpt-image-2.6-flare/edit", "family": "gpt"},
    "gpt-image-2.6-sunburst": {"t2i": "openai/gpt-image-2.6-sunburst/text-to-image", "edit": "openai/gpt-image-2.6-sunburst/edit", "family": "gpt"},
}
APP_RATIOS = ["1:1", "4:3", "3:4", "16:9", "9:16", "3:2", "2:3", "21:9", "4:5", "5:4", "9:21", "3:1", "1:3"]
# Where a family's references go is read from each schema (it differs model by model: Seedream 5.5 and
# Nano Banana 2.1 take `reference_images`, the others `images`).
REF_FIELDS = ("reference_images", "images")
# A family's schema must have these to be written the way we write it - otherwise the model stays locked
# ("the format changed, an update is needed") rather than being sent something it may read differently.
_SHAPE = {"gemini": ("aspect_ratio",), "seedream": ("size",), "gpt": ("size",)}

LOCK_NO_LIST = "아틀라스 목록을 받지 못했어요"
LOCK_NOT_YET = "아틀라스에 아직 없음"
LOCK_GONE = "아틀라스에서 지금 쓸 수 없어요"
LOCK_SHAPE = "아틀라스 형식이 바뀌어 업데이트가 필요해요"
LOCK_NO_KEY = "아틀라스 키 필요"

CATALOG_FILE = "atlas_catalog.json"
TIMEOUT_S = 20
_UA = "NanoBanana-Personal"
_DEFAULT_BASE = "https://api.atlascloud.ai"


def api_base():
    """The Atlas address. NANOBANANA_TEST_ATLAS_BASE is for isolated tests and only works from source - an
    installed EXE always talks to the real address."""
    if not getattr(sys, "frozen", False):
        v = (os.environ.get("NANOBANANA_TEST_ATLAS_BASE") or "").strip().rstrip("/")
        if v:
            return v
    return _DEFAULT_BASE


# ------------------------------------------------------------------ the public list and schemas (no key)
def _get_json(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def _input_schema(doc):
    """The request body schema of one model's OpenAPI document."""
    comp = ((doc or {}).get("components") or {}).get("schemas") or {}
    if isinstance(comp.get("Input"), dict):
        return comp["Input"]
    for path in ((doc or {}).get("paths") or {}).values():
        try:
            sch = path["post"]["requestBody"]["content"]["application/json"]["schema"]
        except Exception:
            continue
        ref = sch.get("$ref", "")
        if ref.startswith("#/components/schemas/"):
            return comp.get(ref.rsplit("/", 1)[1])
        return sch
    return None


def _fields(doc):
    inp = _input_schema(doc)
    if not isinstance(inp, dict) or not isinstance(inp.get("properties"), dict):
        return None
    out = {}
    for name, p in inp["properties"].items():
        if not isinstance(p, dict):
            continue
        items = p.get("items") if isinstance(p.get("items"), dict) else {}
        enum = p.get("enum") or items.get("enum")
        out[name] = {"type": p.get("type"), "enum": list(enum) if enum else None,
                     "max_items": p.get("maxItems"), "default": p.get("default")}
    return {"fields": out, "required": [r for r in (inp.get("required") or []) if isinstance(r, str)]}


def fetch_catalog(timeout=TIMEOUT_S):
    """Atlas's public list, our mapped ids only, each with its schema's fields. Raises when the list itself
    cannot be read; a schema that cannot be read marks only that id {"broken": True}."""
    base = api_base()
    lst = _get_json(base + "/api/v1/models", timeout)
    items = lst.get("data") if isinstance(lst, dict) else lst
    if not isinstance(items, list):
        raise ValueError("unexpected model list")
    wanted = {v for m in MODELS.values() for v in (m["t2i"], m["edit"])}
    listed = {}
    for it in items:
        if isinstance(it, dict) and it.get("model") in wanted:
            listed[it["model"]] = it.get("schema")

    def one(mid):
        url = listed[mid]
        if not isinstance(url, str) or not _vend.result_url_ok(url, api_base()):
            return mid, {"broken": True}
        try:
            f = _fields(_get_json(url, timeout))
        except Exception:
            f = None
        return mid, (f if f else {"broken": True})

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        models = dict(ex.map(one, sorted(listed)))
    return {"fetched_at": time.time(), "models": models}


def load_cached(data_dir):
    try:
        with open(os.path.join(data_dir, CATALOG_FILE), encoding="utf-8") as f:
            cat = json.load(f)
        return cat if isinstance(cat, dict) and isinstance(cat.get("models"), dict) else None
    except Exception:
        return None


def save_cached(data_dir, cat):
    os.makedirs(data_dir, exist_ok=True)
    tmp = os.path.join(data_dir, CATALOG_FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(data_dir, CATALOG_FILE))


# ------------------------------------------------------------------ which of our models are open
def _ref_field(spec):
    f = (spec or {}).get("fields") or {}
    for name in REF_FIELDS:
        if name in f and f[name].get("type") == "array":
            return name
    return None


def model_state(cat, model):
    """{"open": bool, "why": lock text or ""} for one of our models, from the catalog alone."""
    m = MODELS.get(model)
    if not m:
        return {"open": False, "why": LOCK_GONE}
    if not cat or not isinstance(cat.get("models"), dict):
        return {"open": False, "why": LOCK_NO_LIST}
    t2i, edit = cat["models"].get(m["t2i"]), cat["models"].get(m["edit"])
    if t2i is None or edit is None:
        return {"open": False, "why": LOCK_NOT_YET if m.get("expected") else LOCK_GONE}
    if t2i.get("broken") or edit.get("broken"):
        return {"open": False, "why": LOCK_SHAPE}
    need = _SHAPE[m["family"]]
    if not all(k in t2i.get("fields", {}) and k in edit.get("fields", {}) for k in need) or not _ref_field(edit):
        return {"open": False, "why": LOCK_SHAPE}
    return {"open": True, "why": ""}


# ------------------------------------------------------------------ sizes -> our tiers and ratios
_TIER_BANDS = {
    "gpt": ((1_600_000, "1K"), (5_500_000, "2K"), (float("inf"), "4K")),
    "seedream": ((1_300_000, "1K"), (3_000_000, "1.5K"), (5_500_000, "2K"), (float("inf"), "4K")),
}


def size_tier(family, w, h):
    px = int(w) * int(h)
    for top, tier in _TIER_BANDS[family]:
        if px <= top:
            return tier
    return _TIER_BANDS[family][-1][1]


def parse_size(s):
    """'2048*2048' / '1536x1024' -> (w, h), or None."""
    s = str(s or "").lower().replace("*", "x")
    try:
        w, h = s.split("x")
        return int(w), int(h)
    except Exception:
        return None


def ratio_of(w, h, tolerance=0.02):
    """The app ratio a size is (within 2%), or None."""
    best, err = None, None
    for r in APP_RATIOS:
        a, b = (int(x) for x in r.split(":"))
        e = abs((w / float(h)) / (a / float(b)) - 1)
        if e <= tolerance and (err is None or e < err):
            best, err = r, e
    return best


def combos(cat, model, edit):
    """What the panel may offer for one model on Atlas, from its schema, or None when the model is closed:
    {"tiers": {tier: {ratio: value sent}}, "res_wire": {tier: value sent} (gemini), "auto": bool,
     "qualities", "complexities", "formats", "background": bool, "ref_field": str|None, "max_refs": int}"""
    if not model_state(cat, model)["open"]:
        return None
    m = MODELS[model]
    spec = cat["models"][m["edit"] if edit else m["t2i"]]
    f = spec["fields"]

    def enum(name):
        return list((f.get(name) or {}).get("enum") or [])

    tiers, res_wire, auto = {}, {}, False
    if m["family"] == "gemini":
        ar = enum("aspect_ratio")
        auto = "auto" in ar
        res = enum("resolution") if "resolution" in f else ["1k"]
        for r in res:
            tier = str(r).upper()
            if tier in ("1K", "2K", "4K", "8K"):
                res_wire[tier] = r
                tiers[tier] = {a: a for a in ar if a != "auto"}
    else:
        for s in enum("size"):
            if s == "auto":
                auto = True
                continue
            wh = parse_size(s)
            if not wh:
                continue
            ratio = ratio_of(*wh)
            if not ratio:
                continue
            tiers.setdefault(size_tier(m["family"], *wh), {}).setdefault(ratio, s)
        if m["family"] == "seedream":
            auto = True                 # 'auto' = the first reference's ratio (or 1:1), chosen from the list
    rf = _ref_field(spec) if edit else None
    return {
        "tiers": tiers, "res_wire": res_wire, "auto": auto,
        "qualities": enum("quality"), "complexities": enum("complexity"),
        "formats": [x for x in enum("output_format") if x in ("png", "svg")],
        "background": "transparent" in enum("background"),
        "ref_field": rf, "max_refs": int((f.get(rf) or {}).get("max_items") or 0) if rf else 0,
    }


# ------------------------------------------------------------------ our panel values -> one Atlas request
class Refused(Exception):
    """Atlas does not take this value. Nothing is sent - and nothing is quietly swapped for another value."""

    def __init__(self, field, value, allowed=None, label=None):
        self.field, self.value, self.allowed = field, value, allowed
        shown = ""
        if isinstance(allowed, (list, tuple)):
            shown = ", ".join(str(a) for a in list(allowed)[:12]) + (" ..." if len(allowed) > 12 else "")
        elif allowed is not None:
            shown = str(allowed)
        super().__init__("아틀라스가 이 값을 받지 않아요: %s %s%s" % (label or field, value,
                                                                  (" (받는 값: %s)" % shown) if shown else ""))


# Thinking: the window sends high on these models directly (app get_default_thinking_config) - same on Atlas.
_THINK_HIGH = ("gemini-3.1-flash-image", "gemini-3.1-flash-lite-image", "gemini-nano-banana-2.1", "gemini-nano-banana-3")
_QUALITY_RANK = {"low": 0, "medium": 1, "high": 2, "xhigh": 3, "max": 4}


def fit_start_quality(cat, model, q, edit):
    """A tab that never chose a Quality starts on the model's start value (the app's direct list). When Atlas
    does not take it, the window shows - and so sends - the nearest one Atlas has (static/app.js _routeFit,
    _nearestByRank: ties go up); 'auto' has no rank and goes to high. Only for the start value: a value the
    person chose is never swapped here (the window does it in sight, and remembers the chosen one)."""
    c = combos(cat, model, edit) if model in MODELS and model_state(cat, model)["open"] else None
    levels = (c or {}).get("qualities") or []
    if not levels or not q or q in levels:
        return q
    if q in _QUALITY_RANK:
        ranked = [x for x in levels if x in _QUALITY_RANK]
        if ranked:
            return min(ranked, key=lambda x: (abs(_QUALITY_RANK[x] - _QUALITY_RANK[q]), -_QUALITY_RANK[x]))
    return "high" if "high" in levels else levels[-1]


def prompt_for(family, prompt, slots=None):
    """Atlas gets the references as a list next to the text. Seedream and Nano Banana read 'image 2' (the app's
    direct Seedream path writes [Image N] the same way); GPT keeps the text as the direct GPT path does.
    slots: {slot number: place in the list sent} - empty slots are not sent, so [Image 3] after an empty slot 1
    is the 2nd picture sent and becomes 'image 2'. Without it, the slot number is the place (no empty slots)."""
    import re as _re
    if family in ("seedream", "gemini"):
        def one(m):
            n = int(m.group(1))
            return "image %d" % ((slots or {}).get(n, n))
        return _re.sub(r"\[\s*Image\s*(\d+)\s*\]", one, prompt or "", flags=_re.IGNORECASE)
    return prompt or ""


def _nearest_ratio(choices, w, h):
    import math
    want = math.log(w / float(h))
    best = None
    for r in choices:
        a, b = (int(x) for x in r.split(":"))
        d = abs(math.log(a / float(b)) - want)
        if best is None or d < best[0]:
            best = (d, r)
    return best[1] if best else None


def translate(cat, model, *, aspect, resolution, quality="", complexity="", bg_transparent=False,
              output_format="png", has_refs=False, ref_size=None, ref_count=None):
    """The body (without prompt and references) for one picture, the Atlas id it goes to, and what was chosen.
    Raises Refused for anything the model does not take on Atlas."""
    st = model_state(cat, model)
    if not st["open"]:
        raise Refused("model", model, st["why"])
    m = MODELS[model]
    fam = m["family"]
    c = combos(cat, model, edit=has_refs)
    atlas_model = m["edit"] if has_refs else m["t2i"]
    fields = cat["models"][atlas_model]["fields"]

    def enum(name):
        return list((fields.get(name) or {}).get("enum") or [])

    body, size = {}, None
    if aspect == "custom":
        raise Refused("size", "custom", sorted({r for t in c["tiers"].values() for r in t}))
    tier = c["tiers"].get(resolution)
    if tier is None:
        raise Refused("resolution" if fam == "gemini" else "size", resolution, list(c["tiers"]))
    if fam == "gemini":
        if aspect == "auto":
            if not c["auto"]:
                raise Refused("aspect_ratio", "auto", list(tier))
            body["aspect_ratio"] = "auto"
        elif aspect in tier:
            body["aspect_ratio"] = aspect
        else:
            raise Refused("aspect_ratio", aspect, list(tier))
        if "resolution" in fields:
            body["resolution"] = c["res_wire"][resolution]
        if model in _THINK_HIGH and "high" in enum("thinking_level"):
            body["thinking_level"] = "high"
        if "png" in enum("output_format"):
            body["output_format"] = "png"
        size = resolution
    else:
        if aspect == "auto" and fam == "gpt" and not ref_size:
            # No reference: Atlas's own "auto", as the direct path sends it
            if not c["auto"]:
                raise Refused("size", "auto", list(tier))
            size = "auto"
        else:
            ratio = aspect
            if aspect == "auto":
                # The first reference's shape at the chosen resolution (the direct GPT path sends that size too;
                # a bare "auto" would drop the 4K shown on screen). Seedream without a reference: square.
                ratio = _nearest_ratio(list(tier), *ref_size) if ref_size else "1:1"
            if ratio not in tier:
                raise Refused("size", "%s %s" % (resolution, ratio), ["%s %s" % (resolution, r) for r in tier])
            size = tier[ratio]
        body["size"] = size
        if "png" in enum("output_format") and output_format == "png":
            body["output_format"] = "png"
    if fam == "gpt":
        if output_format != "png":
            if output_format not in enum("output_format") or output_format == "gif":
                raise Refused("output_format", output_format, c["formats"])
            body["output_format"] = output_format
        if quality and "quality" in fields:      # a model without the field on Atlas: nothing to send
            if quality not in enum("quality"):
                raise Refused("quality", quality, enum("quality"))
            body["quality"] = quality
        if "complexity" in fields and complexity:
            if complexity not in enum("complexity"):
                raise Refused("complexity", complexity, enum("complexity"))
            body["complexity"] = complexity
        if "low" in enum("moderation"):
            body["moderation"] = "low"           # the direct path sends low too (OPENAI_MODERATION)
        if "n" in fields:
            body["n"] = 1
    elif output_format not in ("png", "", None):
        raise Refused("output_format", output_format, ["png"])
    bg = enum("background")
    if bg_transparent:
        if "transparent" not in bg:
            raise Refused("background", "transparent", bg)
        body["background"] = "transparent"
    elif fam == "seedream" and "auto" in bg:
        body["background"] = "auto"              # like the direct Seedream 5.5 path: auto said out loud
    probe = dict(body, model=atlas_model, prompt="x")
    if has_refs:
        # as many as will be sent: too many for the model is refused here, before anything is queued
        probe[c["ref_field"]] = ["x"] * max(1, int(ref_count or 1))
    check(cat, atlas_model, probe)
    return {"route": "atlas", "atlas_model": atlas_model, "family": fam, "body": body, "size": size,
            "background": body.get("background"), "ref_field": c["ref_field"], "max_refs": c["max_refs"],
            # read by the app's queue like the direct img_cfg (file kind, the card's quality)
            "output_format": body.get("output_format", "png"),
            **({"quality": body["quality"]} if "quality" in body else {})}


def check(cat, atlas_model, body):
    """Every field of `body` must be in the model's schema, every value inside its list, every list within its
    count, and every required field present. Raises Refused otherwise; None when the body can be sent."""
    spec = ((cat or {}).get("models") or {}).get(atlas_model)
    if not spec or spec.get("broken"):
        raise Refused("model", atlas_model, LOCK_SHAPE)
    fields = spec["fields"]
    for name, value in body.items():
        if name == "model":
            if value != atlas_model:
                raise Refused("model", value, [atlas_model])
            continue                             # every request names its model; some schemas leave it out
        f = fields.get(name)
        if f is None:
            raise Refused(name, value, sorted(fields))
        if f.get("enum") and not isinstance(value, list) and value not in f["enum"]:
            raise Refused(name, value, f["enum"])
        if isinstance(value, list):
            if f.get("max_items") and len(value) > int(f["max_items"]):
                if name in REF_FIELDS:
                    raise Refused(name, "%d장" % len(value), "%s장까지" % f["max_items"], label="레퍼런스")
                raise Refused(name, "%d" % len(value), "<= %s" % f["max_items"])
            if f.get("enum") and any(v not in f["enum"] for v in value):
                raise Refused(name, value, f["enum"])
    for name in spec.get("required") or []:
        if name not in body:
            raise Refused(name, "(none)", "required")
    return None


# ------------------------------------------------------------------ sending: submit -> wait -> download
class AtlasError(Exception):
    """kind: retry (certainly not accepted - 429, 503, no connection before sending) | refused (400/403/404/413/451)
    | auth (401) | balance (402) | maybe_billed (500/502/504, cut off or timed out after sending, an answer
    without an id) | failed (accepted, then failed - Atlas refunds it) | moderation (error_code 1039)
    | lost_result (finished or still running but no result here - it may have been billed) | cancelled.
    The text is Atlas's own words; the key is never in it."""

    def __init__(self, kind, message="", status=None, request_id=None, code=None):
        self.kind, self.status, self.request_id, self.code = kind, status, request_id, code
        super().__init__(message or kind)


_RETRY_STATUS = (429, 503)
_REFUSED_STATUS = (400, 403, 404, 413, 451)


def _headers(key, with_body=False):
    h = {"Authorization": "Bearer " + key, "User-Agent": _UA, "Accept": "application/json"}
    if with_body:
        h["Content-Type"] = "application/json"
    return h


def _words(obj):
    if not isinstance(obj, dict):
        return ""
    err = obj.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code") or "")
    return str(obj.get("msg") or obj.get("message") or (err if isinstance(err, str) else "") or "")


def _hide(text, key):
    """Atlas's own words, with the key taken out should it ever be echoed back (shown on screen and in the log)."""
    text = str(text or "")
    return text.replace(key, "***") if key and len(key) >= 8 else text


def _kind_for(status):
    if status in _RETRY_STATUS:
        return "retry"
    if status == 401:
        return "auth"
    if status == 402:
        return "balance"
    if status in _REFUSED_STATUS or (300 <= status < 500):       # 3xx: _open_keyed does not follow, nothing was made
        return "refused"
    return "maybe_billed"


def _before_sending(err):
    """True when the connection never carried the request (nothing can have been accepted)."""
    import socket
    reason = getattr(err, "reason", err)
    return isinstance(reason, (ConnectionRefusedError, socket.gaierror))


def submit(key, body, timeout=60):
    """POST generateImage; the prediction id. Never retries by itself - the caller decides, by kind."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(api_base() + "/api/v1/model/generateImage", method="POST", data=data,
                                 headers=_headers(key, True))
    try:
        with _vend._open_keyed(req, timeout) as r:            # the key stays with Atlas: no redirects
            rid = r.headers.get("X-Request-ID")
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            obj = json.loads(e.read() or b"{}")
        except Exception:
            obj = {}
        raise AtlasError(_kind_for(e.code), "HTTP %d %s" % (e.code, _hide(_words(obj), key)), e.code,
                         e.headers.get("X-Request-ID") or (obj.get("request_id") if isinstance(obj, dict) else None))
    except urllib.error.URLError as e:
        raise AtlasError("retry" if _before_sending(e) else "maybe_billed", "no answer: %s" % (e.reason,))
    except Exception as e:                       # read timed out / cut off after sending
        raise AtlasError("maybe_billed", "no answer: %s" % type(e).__name__)
    try:
        obj = json.loads(raw or b"{}")
    except Exception:
        obj = {}
    code = obj.get("code") if isinstance(obj, dict) else None
    if isinstance(code, int) and code != 200 and not (isinstance(obj.get("data"), dict) and obj["data"].get("id")):
        raise AtlasError(_kind_for(code), "code %d %s" % (code, _hide(_words(obj), key)), code, rid)
    p = obj.get("data") if isinstance(obj, dict) and isinstance(obj.get("data"), dict) else obj
    pid = p.get("id") if isinstance(p, dict) else None
    if not pid:
        raise AtlasError("maybe_billed", "answer without a job id", 200, rid)
    return str(pid)


def _intervals():
    for s in (2, 2, 3, 3, 4):
        yield s
    while True:
        yield 5


def wait(key, pid, should_cancel=lambda: False, max_s=600, sleep=time.sleep, clock=time.monotonic):
    """Ask for the job's state until it ends; the result addresses. Reading is safe to repeat."""
    start = clock()
    misses = 0
    url = api_base() + "/api/v1/model/prediction/" + urllib.request.quote(str(pid), safe="")
    for gap in _intervals():
        if should_cancel():
            raise AtlasError("cancelled", "stopped while waiting (Atlas has no cancel - it may still be billed)")
        if clock() - start > max_s:
            raise AtlasError("lost_result", "still not finished after %d s (job %s)" % (max_s, pid))
        try:
            req = urllib.request.Request(url, headers=_headers(key))
            with _vend._open_keyed(req, 30) as r:
                obj = json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise AtlasError("auth", "HTTP 401", 401)
            if e.code == 404:
                misses += 1
                if misses >= 5:
                    raise AtlasError("lost_result", "job %s not found" % pid, 404)
            sleep(gap)
            continue
        except Exception:
            sleep(gap)
            continue
        p = obj.get("data") if isinstance(obj, dict) and isinstance(obj.get("data"), dict) else obj
        status = str((p or {}).get("status") or "")
        if status in ("completed", "succeeded", "success"):
            # addresses as plain strings (the documented shape); an {"url": ...} item is read too
            outs = []
            for o in ((p or {}).get("outputs") or []):
                u = o if isinstance(o, str) else (o.get("url") or o.get("uri") if isinstance(o, dict) else None)
                if u:
                    outs.append(str(u))
            if not outs:
                raise AtlasError("lost_result", "finished without a result (job %s)" % pid)
            return outs
        if status in ("failed", "timeout"):
            code = (p or {}).get("error_code")
            if code is None and isinstance((p or {}).get("error"), dict):
                code = p["error"].get("code")
            msg = (p or {}).get("error")
            msg = msg.get("message") if isinstance(msg, dict) else msg
            kind = "moderation" if str(code) == "1039" else "failed"
            raise AtlasError(kind, "%s %s" % (status, _hide(str(msg or ""), key)), 200, None, code)
        sleep(gap)


def upload(key, data_url, timeout=120):
    """One reference to Atlas's file store; the temporary address it gives back. Documented (docs/upload-files):
    POST /api/v1/model/uploadMedia, multipart/form-data, the file in the `file` field, answer `url`. Used when a
    model does not take the picture inline (Nano Banana Pro's docs describe its `images` as URLs only).
    Uploading makes no job and bills nothing. Anything that is not a data: URL is returned as it is."""
    import base64 as _b64
    import uuid as _uuid
    if not str(data_url).startswith("data:"):
        return data_url
    head, _, b64 = str(data_url).partition(",")
    mime = head[5:].split(";")[0] or "application/octet-stream"
    raw = _b64.b64decode(b64)
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}.get(mime, "bin")
    boundary = "----NanoBanana" + _uuid.uuid4().hex
    body = (("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"reference.%s\"\r\n"
             "Content-Type: %s\r\n\r\n" % (boundary, ext, mime)).encode("ascii") + raw
            + ("\r\n--%s--\r\n" % boundary).encode("ascii"))
    h = _headers(key)
    h["Content-Type"] = "multipart/form-data; boundary=" + boundary
    req = urllib.request.Request(api_base() + "/api/v1/model/uploadMedia", method="POST", data=body, headers=h)
    try:
        with _vend._open_keyed(req, timeout) as r:
            obj = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            eo = json.loads(e.read() or b"{}")
        except Exception:
            eo = {}
        kind = _kind_for(e.code) if e.code in (401, 402) else "upload_failed"
        raise AtlasError(kind, "upload: HTTP %d %s" % (e.code, _hide(_words(eo), key)), e.code)
    except Exception as e:
        raise AtlasError("upload_failed", "upload: no answer: %s" % type(e).__name__)
    found = None
    for place in (obj, obj.get("data") if isinstance(obj, dict) else None):
        if isinstance(place, dict):
            found = place.get("url") or place.get("download_url") or place.get("file_url")
            if found:
                break
    if not found:
        raise AtlasError("upload_failed", "upload: answer without an address")
    return str(found)


def download(url, tries=3, timeout=120, sleep=time.sleep):
    """The finished picture. No key goes with it - the result address is a plain public link."""
    last = None
    for i in range(tries):
        try:
            return _vend.open_result(url, timeout, api_base())
        except ValueError as e:         # an address that is not allowed, or too large: the same next time
            last = e
            break
        except Exception as e:
            last = e
            sleep(2 * (i + 1))
    raise AtlasError("lost_result", "could not download the result: %s" % type(last).__name__)


def check_key(key, timeout=15):
    """Free: the balance call. ("ok"|"invalid"|"unknown", reason)."""
    req = urllib.request.Request(api_base() + "/public/v1/balance", headers=_headers(key))
    try:
        with _vend._open_keyed(req, timeout) as r:
            json.loads(r.read() or b"{}")
            return "ok", ""
    except urllib.error.HTTPError as e:
        try:
            obj = json.loads(e.read() or b"{}")
        except Exception:
            obj = {}
        if e.code in (401, 403):
            return "invalid", _hide(_words(obj), key) or ("HTTP %d" % e.code)
        return "unknown", "HTTP %d" % e.code
    except Exception as e:
        return "unknown", type(e).__name__
