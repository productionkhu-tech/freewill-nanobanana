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
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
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
