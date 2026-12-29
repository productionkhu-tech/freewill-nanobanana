# -*- coding: utf-8 -*-
"""FLUX 3.1 Image (Black Forest Labs), Recraft V4.1, Ideogram 4.6, Muse Image 2 (Meta) - both editions (2026-12-25).

What each model takes, how the panel's values become a request, and sending it. Knows nothing of Flask or the
app's state. Setup notes and sources: docs/2026-12-25_이미지_모델_추가_준비.md.

Money: the first three bill credits and say how many (BFL `cost`, Recraft `credits`; Ideogram's free `dry_run` quote).
The app records that number and the gateway multiplies it by the price of one credit, so no price table lives here.
Meta bills per picture returned, one price for every size: its rows carry the picture count and no credits.

Sending twice is paying twice, and none of them has a guard against it. A request goes out again only when it was
certainly not taken (VendorError.kind == "retry") or the company says a failed job is free (kind "failed", billed "no").
"""
import base64
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib

LABEL = {"bfl": "FLUX", "recraft": "Recraft", "ideogram": "Ideogram", "meta": "Muse"}
VENDORS = tuple(LABEL)


def _josa(label, pair):
    """The company's name with the right particle: pair "이가" or "은는"."""
    return label + (pair[0] if label == "Ideogram" else pair[1])


def subject(label):
    return _josa(label, "이가")


# At once per PC. The limits are the whole company's (FLUX 24 running jobs, Ideogram 40, Recraft 100 pictures a
# minute, Muse 150 requests a minute), shared by about 70 PCs; over them the answer is 429, which is not taken and simply sent again.
MAX_AT_ONCE = 4

_ASPECTS = ["1:1", "3:2", "2:3", "4:3", "3:4", "4:5", "5:4", "16:9", "9:16", "21:9", "9:21", "2:1", "1:2"]
_FLUX_ASPECTS = _ASPECTS + ["7:5", "5:7"]
_RECRAFT_ASPECTS = [a for a in _ASPECTS if a not in ("21:9", "9:21")] + ["14:10", "10:14", "6:10"]    # their spelling of 7:5
_RECRAFT_OPTS = ("colors", "background_color", "style_match")

# The same facts as static/app.js MODEL_SPECS (t_vendors.py compares the two).
MODELS = {
    "flux-3.1-image": {
        "vendor": "bfl", "aspects": _FLUX_ASPECTS, "resolutions": ["1K", "2K", "4K"], "start_resolution": "2K",
        "qualities": ["fast", "quality"], "start_quality": "quality", "refs": 10, "source": True,
        "custom": {"align": 1, "min_px": 250_000, "max_px": 16_822_272, "min_side": 177, "max_side": 11_600, "ratio": 8},
        "opts": ("grounding",)},
    "recraftv4_1": {
        "vendor": "recraft", "aspects": _RECRAFT_ASPECTS, "resolutions": ["1K"], "start_resolution": "1K",
        "qualities": [], "refs": 10, "opts": _RECRAFT_OPTS},
    "recraftv4_1_pro": {
        "vendor": "recraft", "aspects": _RECRAFT_ASPECTS, "resolutions": ["2K"], "start_resolution": "2K",
        "qualities": [], "refs": 10, "opts": _RECRAFT_OPTS},
    "recraftv4_1_vector": {
        "vendor": "recraft", "aspects": _RECRAFT_ASPECTS, "resolutions": ["SVG"], "start_resolution": "SVG",
        "qualities": [], "refs": 10, "svg": True, "opts": _RECRAFT_OPTS},
    "recraftv4_1_pro_vector": {
        "vendor": "recraft", "aspects": _RECRAFT_ASPECTS, "resolutions": ["SVG"], "start_resolution": "SVG",
        "qualities": [], "refs": 10, "svg": True, "opts": _RECRAFT_OPTS},
    "ideogram-4-6": {
        "vendor": "ideogram", "aspects": _ASPECTS, "resolutions": ["1K", "2K", "4K"], "start_resolution": "2K",
        "qualities": ["low", "medium", "high"], "start_quality": "high", "refs": 5, "source": True,
        "transparent": True,
        "custom": {"align": 32, "min_px": 65_536, "max_px": 16_777_216, "min_side": 256, "max_side": 8192, "ratio": 6},
        "opts": ("magic_prompt",)},
    "muse-image-2.0": {
        # Every size costs the same. grid: the pixel limits count each side rounded up to 16, the picture still comes
        # back at exactly the size asked for.
        "vendor": "meta", "aspects": _ASPECTS, "resolutions": ["1K", "2K"], "start_resolution": "2K",
        "qualities": [], "refs": 10,
        "custom": {"align": 1, "grid": 16, "min_px": 262_144, "max_px": 4_608_000, "min_side": 256, "max_side": 4288, "ratio": 4},
        "opts": ()},
}
MODEL_IDS = tuple(MODELS)
ALPHA_MODEL_IDS = tuple(m for m, s in MODELS.items() if s.get("transparent"))
PROMPT_MAX = {"recraft": 10_000, "ideogram": 10_000}    # characters; the other two name no limit
SOURCE = "source"               # the Resolution menu's "same size as the first reference"

# Ideogram takes exact pixels, both sides a multiple of 32. Largest per ratio within 1024² / 2048² / 4096² - the
# price steps at exactly those areas, so a size one step over would bill the next tier.
_IDEO_SIZES = {
    "1K": {"1:1": (1024, 1024), "2:3": (832, 1248), "3:4": (864, 1152), "4:5": (896, 1120), "9:16": (736, 1312),
           "9:21": (640, 1504), "1:2": (704, 1408)},
    "2K": {"1:1": (2048, 2048), "2:3": (1664, 2496), "3:4": (1728, 2304), "4:5": (1792, 2240), "9:16": (1472, 2624),
           "9:21": (1312, 3072), "1:2": (1440, 2880)},
    "4K": {"1:1": (4096, 4096), "2:3": (3328, 4992), "3:4": (3456, 4608), "4:5": (3584, 4480), "9:16": (3040, 5408),
           "9:21": (2592, 6048), "1:2": (2880, 5760)},
}
_TIER_PX = {"1K": 1024 * 1024, "2K": 2048 * 2048, "4K": 4096 * 4096}

GROUNDINGS = ["off", "auto", "force"]
STYLE_MATCHES = ["flexible", "precise"]
COLORS_MAX = 10
_HEX_RE = re.compile(r"#[0-9a-f]{6}\Z")


def vendor_of(model):
    return (MODELS.get(model) or {}).get("vendor")


class Refused(Exception):
    """A value this model does not take. Raised before anything is sent. The text is for the person."""

    def __init__(self, field, message, allowed=None):
        self.field, self.allowed = field, allowed
        super().__init__(message)


# ------------------------------------------------------------------ the extra settings
def default_opts():
    return {"grounding": "off", "magic_prompt": False, "colors": [], "background_color": "", "style_match": "flexible"}


def clean_color(v):
    """"#RRGGBB" in lower case, or "" when it is not one."""
    v = v.strip().lower() if isinstance(v, str) else ""
    v = v if v.startswith("#") else "#" + v
    return v if _HEX_RE.match(v) else ""


def clean_opts(d):
    """Whatever a project file or the page holds -> a complete, valid set. Junk becomes the default."""
    out = default_opts()
    if not isinstance(d, dict):
        return out
    if d.get("grounding") in GROUNDINGS:
        out["grounding"] = d["grounding"]
    if d.get("style_match") in STYLE_MATCHES:
        out["style_match"] = d["style_match"]
    out["magic_prompt"] = d.get("magic_prompt") is True
    for c in d["colors"] if isinstance(d.get("colors"), list) else []:
        c = clean_color(c)
        if c and c not in out["colors"] and len(out["colors"]) < COLORS_MAX:
            out["colors"].append(c)
    out["background_color"] = clean_color(d.get("background_color")) if d.get("background_color") else ""
    return out


def agent_opts(model, s):
    """The extra settings an agent sent, checked: (opts, None) or (None, {error, field, allowed}). What it did not send
    is the plain default; what this model does not have is refused, like every other setting."""
    takes = (MODELS.get(model) or {}).get("opts") or ()
    out = default_opts()

    def bad(field, allowed):
        return None, {"error": "bad_" + field, "field": field, "allowed": allowed}

    for field in out:
        v = s.get(field)
        if v in (None, "") or v == []:
            continue
        if field not in takes:
            return bad(field, [])
        if field in ("grounding", "style_match"):
            allowed = GROUNDINGS if field == "grounding" else STYLE_MATCHES
            if v not in allowed:
                return bad(field, allowed)
            out[field] = v
        elif field == "magic_prompt":
            if v not in (True, False):
                return bad(field, [True, False])
            out[field] = bool(v)
        elif field == "colors":
            got = [clean_color(c) for c in v] if isinstance(v, list) else [""]
            if not all(got) or len(got) > COLORS_MAX:
                return bad(field, "1-%d colors as #RRGGBB" % COLORS_MAX)
            out[field] = got
        else:
            if not clean_color(v):
                return bad(field, "#RRGGBB")
            out[field] = clean_color(v)
    return out, None


def used_opts(model, opts):
    """Only the settings this model has - what a gallery card keeps."""
    return {k: opts[k] for k in (MODELS.get(model) or {}).get("opts") or () if k in (opts or {})}


# ------------------------------------------------------------------ sizes
def fit_custom(w, h, rule):
    """Any W x H -> the nearest size the model takes, keeping the shape: (w, h, changed).
    static/app.js _vendorFitCustom is the same arithmetic; t_vendors.py runs both over a grid."""
    a, r, g = rule["align"], float(rule["ratio"]), rule.get("grid", 1)
    try:
        w0, h0 = max(1, int(round(float(w)))), max(1, int(round(float(h))))
    except (TypeError, ValueError, OverflowError):
        w0, h0 = 1024, 1024
    fw, fh = float(w0), float(h0)
    if fw > r * fh:
        fh = fw / r
    elif fh > r * fw:
        fw = fh / r

    def scale(s):
        return fw * s, fh * s

    def px(x, y):                       # the pixels the company counts
        return -(-x // g) * g * -(-y // g) * g

    if max(fw, fh) > rule["max_side"]:
        fw, fh = scale(rule["max_side"] / max(fw, fh))
    if fw * fh > rule["max_px"]:
        fw, fh = scale(math.sqrt(rule["max_px"] / (fw * fh)))
    while g > 1 and px(int(math.floor(fw + 0.5)), int(math.floor(fh + 0.5))) > rule["max_px"]:
        fw, fh = scale(0.9995)          # both sides together, so the shape stays
    if min(fw, fh) < rule["min_side"]:
        fw, fh = scale(rule["min_side"] / min(fw, fh))
    if fw * fh < rule["min_px"]:
        fw, fh = scale(math.sqrt(rule["min_px"] / (fw * fh)))
    iw, ih = int(math.floor(fw / a + 0.5)) * a, int(math.floor(fh / a + 0.5)) * a
    # Rounding can step over a limit by one unit: take the long side in, or the short side out.
    for _ in range(64):
        if px(iw, ih) > rule["max_px"] or max(iw, ih) > rule["max_side"]:
            if iw >= ih:
                iw -= a
            else:
                ih -= a
        elif min(iw, ih) < rule["min_side"] or px(iw, ih) < rule["min_px"] or max(iw, ih) > r * min(iw, ih):
            if iw <= ih:
                iw += a
            else:
                ih += a
        else:
            break
    return iw, ih, (iw, ih) != (w0, h0)


def ideogram_size(aspect, tier):
    t = _IDEO_SIZES[tier]
    if aspect in t:
        return t[aspect]
    a, b = aspect.split(":")
    w, h = t["%s:%s" % (b, a)]
    return h, w


def muse_size(aspect, tier):
    """The largest size of exactly this ratio within the tier, both sides a multiple of 16 (16:9 -> 1280x720, 2560x1440)."""
    a, b = (int(x) for x in aspect.split(":"))
    g = math.gcd(a, b)
    a, b = a // g * 16, b // g * 16
    k = math.isqrt(_TIER_PX[tier] // (a * b))
    return a * k, b * k


def _tier_of(px):
    return next((t for t in ("1K", "2K") if px <= _TIER_PX[t]), "4K")


# ------------------------------------------------------------------ the panel's values -> a request
def build(model, aspect="auto", resolution="", quality="", custom_w=0, custom_h=0, transparent=False, opts=None,
          ref_sizes=()):
    """The request for one picture, minus the prompt, the references and the seed. Raises Refused.
    size / quality / background / output_format are the names the rest of the app reads (cards, usage rows)."""
    s = MODELS[model]
    name, opts = _josa(LABEL[s["vendor"]], "은는"), clean_opts(opts)
    refs = [(int(w), int(h)) for w, h in ref_sizes]
    if len(refs) > s["refs"]:
        raise Refused("ref_paths", "%s 레퍼런스를 %d장까지 받아요" % (name, s["refs"]), s["refs"])
    custom = aspect == "custom" and bool(s.get("custom"))
    source = resolution == SOURCE and bool(s.get("source")) and not custom
    if aspect != "auto" and not custom and aspect not in s["aspects"]:
        raise Refused("aspect", "%s %s 비율을 받지 않아요" % (name, aspect), aspects(model))
    if source and not refs:
        raise Refused("resolution", "원본 크기는 레퍼런스가 있을 때만 쓸 수 있어요 — 해상도를 골라 주세요", s["resolutions"])
    if not source and not custom and resolution not in s["resolutions"]:
        raise Refused("resolution", "%s %s 해상도를 받지 않아요" % (name, resolution or "(없음)"), s["resolutions"])
    if s["qualities"] and quality not in s["qualities"]:
        raise Refused("quality", "%s %s 품질을 받지 않아요" % (name, quality or "(없음)"), s["qualities"])
    return _BUILD[s["vendor"]](model, s, aspect, resolution, quality, custom, source, custom_w, custom_h,
                               bool(transparent), opts, refs)


_QUALITY_RANK = {"low": 0, "fast": 0, "medium": 1, "high": 2, "xhigh": 3, "max": 4, "quality": 4}


def fit_quality(model, quality):
    """The level nearest to one picked on another model, higher on a tie; "" when it says nothing here. The window shows
    the same one (static/app.js _nearestByRank) - agents are refused instead (agent path)."""
    levels = MODELS[model]["qualities"]
    if quality in levels:
        return quality
    r = _QUALITY_RANK.get(quality)
    if r is None or not levels:
        return ""
    return min(levels, key=lambda q: (abs(_QUALITY_RANK[q] - r), -_QUALITY_RANK[q]))


def aspects(model):
    s = MODELS[model]
    return ["auto"] + (["custom"] if s.get("custom") else []) + s["aspects"]


def _build_bfl(model, s, aspect, resolution, quality, custom, source, cw, ch, transparent, opts, refs):
    body = {"mode": quality, "grounding": opts["grounding"], "output_format": "png"}
    if custom:
        w, h, _ = fit_custom(cw, ch, s["custom"])
        body.update(width=w, height=h)
        size = "%dx%d" % (w, h)
    elif source:
        body.update(aspect_ratio="match_first_image", resolution="match_first_image")
        size = SOURCE
    else:
        body.update(aspect_ratio=aspect, resolution=resolution.lower())
        size = resolution
    return {"vendor": "bfl", "body": body, "size": size, "quality": quality}


def _build_recraft(model, s, aspect, resolution, quality, custom, source, cw, ch, transparent, opts, refs):
    for i, (w, h) in enumerate(refs):
        # At least 256 px on the short side, measured after the shrink to 4096 px / 16 MP that happens before sending.
        if min(w, h) * min(1.0, 4096.0 / max(w, h), (16e6 / (w * h)) ** 0.5) < 256:
            raise Refused("ref_paths", "Recraft는 짧은 변이 256px보다 작은 레퍼런스를 받지 않아요 (%d번째)" % (i + 1))
    body = {"model": model, "n": 1, "response_format": "b64_json"}
    if aspect != "auto":
        body["size"] = aspect
    controls = {}
    if opts["colors"]:
        controls["colors"] = [{"rgb": _rgb(c)} for c in opts["colors"]]
    if opts["background_color"]:
        controls["background_color"] = {"rgb": _rgb(opts["background_color"])}
    if controls:
        body["controls"] = controls
    if refs:
        body["style_match"] = opts["style_match"]    # the references ride along as the style; that rules zdr out
    else:
        body["zdr"] = True                           # the prompt is not stored or logged
    cfg = {"vendor": "recraft", "body": body, "size": resolution}
    if s.get("svg"):
        cfg["output_format"] = "svg"
    else:
        body["image_format"] = "png"
    return cfg


def _rgb(c):
    return [int(c[i:i + 2], 16) for i in (1, 3, 5)]


def _build_ideogram(model, s, aspect, resolution, quality, custom, source, cw, ch, transparent, opts, refs):
    for i, (w, h) in enumerate(refs):
        if max(w, h) > 6 * min(w, h):
            raise Refused("ref_paths", "Ideogram은 비율이 6:1을 넘는 레퍼런스를 받지 않아요 (%d번째)" % (i + 1))
    if custom:
        w, h, _ = fit_custom(cw, ch, s["custom"])
        size, tier = "%dx%d" % (w, h), _tier_of(w * h)
    elif source:
        size, tier = SOURCE, _tier_of(refs[0][0] * refs[0][1])
    elif aspect != "auto":
        size, tier = "%dx%d" % ideogram_size(aspect, resolution), resolution
    elif resolution == "1K":
        # There is no "auto" at 1K (auto bills as 2K): the first reference's own shape, else a square.
        w, h = refs[0] if refs else (1, 1)
        f = math.sqrt(_TIER_PX["1K"] / float(w * h))
        w, h, _ = fit_custom(w * f, h * f, dict(s["custom"], max_px=_TIER_PX["1K"]))
        size, tier = "%dx%d" % (w, h), "1K"
    else:
        size, tier = "auto_" + resolution.lower(), resolution
    body = {"size": size, "quality": quality, "background": "transparent" if transparent else "auto",
            "magic_prompt": "on" if opts["magic_prompt"] else "off", "async": True}
    return {"vendor": "ideogram", "body": body, "size": size, "quality": quality, "background": body["background"],
            "price_tier": tier}


def _build_meta(model, s, aspect, resolution, quality, custom, source, cw, ch, transparent, opts, refs):
    if custom:
        size = "%dx%d" % fit_custom(cw, ch, s["custom"])[:2]
    elif aspect != "auto":
        size = "%dx%d" % muse_size(aspect, resolution)
    elif refs:
        # Its own "auto" picks the pixels too. The first reference's shape at the tier on screen instead, as on GPT.
        w, h = refs[0]
        f = math.sqrt(_TIER_PX[resolution] / float(w * h))
        size = "%dx%d" % fit_custom(w * f, h * f, dict(s["custom"], max_px=_TIER_PX[resolution]))[:2]
    else:
        size = "auto"
    return {"vendor": "meta", "body": {"model": model, "n": 1, "size": size, "output_format": "png"}, "size": size}


_BUILD = {"bfl": _build_bfl, "recraft": _build_recraft, "ideogram": _build_ideogram, "meta": _build_meta}


def prompt_for(vendor, prompt, slots=None):
    """[Image N] in the company's own words. slots: {slot number: place among the pictures sent}.
    Recraft reads its references as one style and cannot be pointed at a single one."""
    if vendor == "meta":
        return _muse_prompt(prompt, slots or {})

    def one(m):
        n = int(m.group(1))
        return "the style reference" if vendor == "recraft" else "image %d" % (slots or {}).get(n, n)
    return re.sub(r"\[\s*Image\s*(\d+)\s*\]", one, prompt or "", flags=re.IGNORECASE)


def _muse_prompt(prompt, slots):
    """Meta names a reference @Image1 and refuses the request when a tag has no picture, or when mentions + unnamed
    pictures pass 10 (every mention counts). So a tag goes out only while there is room; the rest is said as "image 1"."""
    room, named = MODELS["muse-image-2.0"]["refs"] - len(slots), set()

    def one(m):
        nonlocal room
        n = int(m.group(1) or m.group(2))
        place = slots.get(n)
        if place is None:
            return "image %d" % n
        if place in named:
            if room <= 0:
                return "image %d" % place
            room -= 1
        named.add(place)
        return "@Image%d" % place
    return re.sub(r"\[\s*Image\s*(\d+)\s*\]|@Image\s?(\d+)", one, prompt or "", flags=re.IGNORECASE)


# ------------------------------------------------------------------ sending
class VendorError(Exception):
    """kind: retry (certainly not taken) | refused | moderated | auth | balance | failed (taken, then failed)
    | no_answer (may have been taken) | lost (taken, result not received) | cancelled.
    billed: "no" | "yes" | "unknown". The text is the company's own words; the key is never in it."""

    def __init__(self, kind, message="", billed="no", status=None, job=None):
        self.kind, self.billed, self.status, self.job = kind, billed, status, job
        self.credits = None             # what the answer said was charged, when it said so
        super().__init__(message or kind)


_BASE = {"bfl": "https://api.bfl.ai", "recraft": "https://external.api.recraft.ai", "ideogram": "https://api.ideogram.ai",
         "meta": "https://api.meta.ai"}
_UA = "NanoBanana"


def _base(vendor):
    """The company's address. NANOBANANA_TEST_<VENDOR>_BASE works from source only - an installed app always talks to
    the real one."""
    if not getattr(sys, "frozen", False):
        v = (os.environ.get("NANOBANANA_TEST_%s_BASE" % vendor.upper()) or "").strip().rstrip("/")
        if v:
            return v
    return _BASE[vendor]


def _auth(vendor, key):
    if vendor == "bfl":
        return {"x-key": key}
    return {"Api-Key": key} if vendor == "ideogram" else {"Authorization": "Bearer " + key}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib repeats every header, the key included, to wherever a redirect points."""

    def redirect_request(self, *a, **k):
        return None


def _open_keyed(req, timeout):
    return urllib.request.build_opener(_NoRedirect).open(req, timeout=timeout)


def _hide(text, key):
    text = " ".join(str(text or "").split())
    return (text.replace(key, "***") if key else text)[:300]


def _json(raw):
    try:
        o = json.loads(raw or b"{}")
        return o if isinstance(o, dict) else {}
    except ValueError:
        return {}


def _words(raw):
    """What the company said, from any of the shapes they use (JSON, FastAPI's detail list, plain text)."""
    o = _json(raw)
    for k in ("error", "message", "detail", "msg", "code"):
        v = o.get(k)
        if isinstance(v, dict):
            v = v.get("message") or v.get("code")
        if isinstance(v, list):
            v = "; ".join("%s: %s" % (".".join(str(x) for x in (d.get("loc") or [])[1:]), d.get("msg"))
                          for d in v if isinstance(d, dict))
        if v:
            return str(v)
    return "" if o else (raw or b"").decode("utf-8", "replace")


_NOT_SENT = (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError)


def _status_kind(vendor, status, reason=""):
    """(kind, billed) for an HTTP error answered to a request that makes a picture."""
    if reason and reason != "inflight_limit":       # Ideogram: insufficient_funds, daily_limit ... - waiting does not help
        return "balance", "no"
    if status == 429 or reason:
        return "retry", "no"
    if status == 503 and vendor != "recraft":
        # The submit of an async job: "temporarily unavailable" means it was not taken. Recraft answers when the
        # picture is done, so a 503 there says nothing about whether it ran. Meta does too, but bills only pictures it
        # returned and says to send a 503 again.
        return "retry", "no"
    if status == 500 and vendor == "meta":
        return "failed", "no"
    if status == 401 or (status == 403 and vendor == "bfl"):
        return "auth", "no"
    if status == 402:
        return "balance", "no"
    if status == 422 and vendor == "ideogram":
        return "moderated", "no"
    if 300 <= status < 500:
        return "refused", "no"
    return "no_answer", "unknown"


def _send(vendor, key, path, data, ctype, timeout):
    """One POST that may cost money. The answer's JSON, or VendorError. Never repeats by itself."""
    req = urllib.request.Request(_base(vendor) + path, data=data, method="POST",
                                 headers=dict(_auth(vendor, key), **{"Content-Type": ctype, "User-Agent": _UA,
                                                                     "Accept": "application/json"}))
    try:
        with _open_keyed(req, timeout) as r:
            return _json(r.read())
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
        except Exception:
            raw = b""
        o = _json(raw)
        kind, billed = _status_kind(vendor, e.code, str(o.get("reject_reason") or ""))
        said = _words(raw)
        # Meta has a code for it; its words can say "safety_identifier", a plain missing field.
        code = o["error"].get("code") if isinstance(o.get("error"), dict) else None
        if kind == "refused" and (code == "content_policy_violation" if vendor == "meta" else
                                  re.search(r"moderat|content.policy|safety|nsfw", said, re.I)):
            kind = "moderated"
        raise VendorError(kind, "HTTP %d %s" % (e.code, _hide(said, key)), billed, e.code)
    except Exception as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, _NOT_SENT):
            raise VendorError("retry", "no connection: %s" % type(reason).__name__)
        raise VendorError("no_answer", "no answer: %s" % type(reason).__name__, "unknown")


def check_key(vendor, key, timeout=15):
    """Is this key good? ("ok" | "invalid" | "net", the company's words, dollars left or None). Free: nothing is made.

    BFL / Recraft: the balance call. Ideogram: the dry_run price. Meta: the model list - Meta looks at the key before
    the address (a made-up address answers 401 to a made-up key too, tried 2026-12-25), so any other answer means the
    key passed. BFL says 422 to a key of the wrong shape."""
    if vendor == "ideogram":
        data, ctype = _ideogram_body({"prompt": "price check", "size": "1024x1024", "quality": "low"}, [])
        try:
            o = _send("ideogram", key, _IDEO_PATH + "?dry_run=true", data, ctype, timeout)
        except VendorError as e:
            if e.kind == "balance":
                return "ok", str(e), 0.0
            return ("invalid" if e.status in (401, 403) else "net"), str(e), None
        return ("ok", "", None) if o.get("object") == "price_quote" else ("net", "no price in the answer", None)
    path = {"bfl": "/v1/credits", "recraft": "/v1/users/me", "meta": "/v1/models"}[vendor]
    req = urllib.request.Request(_base(vendor) + path, headers=dict(_auth(vendor, key), Accept="application/json",
                                                                    **{"User-Agent": _UA}))
    try:
        with _open_keyed(req, timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            status, raw = e.code, e.read()
        except Exception:
            status, raw = e.code, b""
    except Exception as e:
        return "net", type(getattr(e, "reason", e)).__name__, None
    said = "HTTP %d %s" % (status, _hide(_words(raw), key))
    if status in (401, 403) or (vendor == "bfl" and status == 422):
        return "invalid", said, None
    if vendor == "meta":
        return ("ok", "", None) if status < 500 and status != 429 and not 300 <= status < 400 else ("net", said, None)
    left = _number(_json(raw).get("credits")) if status == 200 else None
    if left is None:
        return "net", said, None
    return "ok", "", left * {"bfl": 0.01, "recraft": 0.001}[vendor]


def _number(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None


def bfl_submit(key, body, timeout=120):
    """-> (job id, address to ask, credits or None)."""
    o = _send("bfl", key, "/v1/flux-3.1-image", json.dumps(body).encode("utf-8"), "application/json", timeout)
    if not o.get("id"):
        raise VendorError("no_answer", "answer without a job id", "unknown")
    jid = str(o["id"])
    ask = str(o.get("polling_url") or "")
    u = urllib.parse.urlsplit(ask)
    # The key goes with every question, so only to BFL itself (it hands out regional hosts: api.eu2.bfl.ai).
    ours = u.scheme == "https" and (u.hostname or "").endswith((".bfl.ai", ".bfl.ml"))
    if not ours and not ask.startswith(_base("bfl") + "/"):
        ask = _base("bfl") + "/v1/get_result?id=" + urllib.parse.quote(jid, safe="")
    return jid, ask, _number(o.get("cost"))


def _nap(seconds, should_cancel):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if should_cancel():
            return
        time.sleep(min(0.2, max(0.0, end - time.monotonic())))


def _poll(vendor, key, url, job, read, should_cancel, max_s):
    """Ask until `read(answer)` gives something. Asking costs nothing, so trouble on the way is just asked again;
    a job that stays unknown (or a key that stops working) for a while is given up as lost."""
    start, gap, misses = time.monotonic(), 1.0, 0
    while True:
        _nap(gap, should_cancel)
        if should_cancel():
            raise VendorError("cancelled", "stopped while job %s was running - it cannot be called back" % job, "yes", job=job)
        if time.monotonic() - start > max_s:
            raise VendorError("lost", "still not finished after %d s" % max_s, "yes", job=job)
        gap = min(3.0, gap + 0.25)
        try:
            req = urllib.request.Request(url, headers=dict(_auth(vendor, key), **{"User-Agent": _UA}))
            with _open_keyed(req, 30) as r:
                got = read(_json(r.read()))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                misses += 1
                if misses >= 8:
                    raise VendorError("lost", "HTTP %d while waiting" % e.code, "yes", e.code, job)
            continue
        except VendorError as e:
            if e.kind == "missing":
                misses += 1
                if misses < 8:
                    continue
                e = VendorError("lost", str(e), "yes")
            e.job = job
            raise e
        except Exception:
            continue
        if got is not None:
            return got


def bfl_wait(key, ask, job, should_cancel=lambda: False, max_s=900):
    """The finished picture's address."""
    def read(o):
        st = str(o.get("status") or "")
        if st == "Ready":
            url = (o.get("result") or {}).get("sample") if isinstance(o.get("result"), dict) else None
            if not url:
                raise VendorError("lost", "finished without a picture", "yes")
            return str(url)
        if st in ("Request Moderated", "Content Moderated"):
            why = (o.get("details") or {}).get("Moderation Reasons") if isinstance(o.get("details"), dict) else None
            why = ", ".join(str(x) for x in why) if isinstance(why, list) else ""
            raise VendorError("moderated", (st + (": " + why if why else ""))[:200], "unknown")
        if st == "Task not found":
            raise VendorError("missing", st)
        if st in ("Error", "No Card Generated"):       # the second is in their list of answers without a word on it
            raise VendorError("failed", _hide(json.dumps(o.get("details") or o.get("result") or st), key), "unknown")
        return None
    return _poll("bfl", key, ask, job, read, should_cancel, max_s)


def recraft_generate(key, body, timeout=300):
    """One call that answers when the picture is done: (file bytes, credits or None)."""
    o = _send("recraft", key, "/v1/images/generations", json.dumps(body).encode("utf-8"), "application/json", timeout)
    credits = _number(o.get("credits"))
    d = o.get("data")
    d = d[0] if isinstance(d, list) and d and isinstance(d[0], dict) else {}
    try:
        if d.get("b64_json"):
            return base64.b64decode(d["b64_json"]), credits
        if d.get("url"):
            return download(str(d["url"])), credits
    except (ValueError, VendorError):
        pass
    e = VendorError("lost", "answer without a picture", "yes")
    e.credits = credits
    raise e


def meta_generate(key, body, timeout=300):
    """One call that answers when the picture is done: the file's bytes. JSON for references too (their multipart form
    is closed to accounts with zero data retention)."""
    path = "/v1/images/edits" if body.get("images") else "/v1/images/generations"
    o = _send("meta", key, path, json.dumps(body).encode("utf-8"), "application/json", timeout)
    d = o.get("data")
    d = d[0] if isinstance(d, list) and d and isinstance(d[0], dict) else {}
    if not d.get("b64_json"):
        raise VendorError("failed", "answer without a picture", "no")       # billed per picture returned
    try:
        return base64.b64decode(d["b64_json"])
    except ValueError:
        raise VendorError("lost", "the picture could not be read", "yes")


def _multipart(fields, files):
    b = "----NanoBanana" + uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        v = ("true" if v else "false") if isinstance(v, bool) else str(v)
        out.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n' % (b, k, v)).encode("utf-8"))
    for i, (mime, raw) in enumerate(files):
        ext = {"image/jpeg": "jpg", "image/webp": "webp"}.get(mime, "png")
        out.append(('--%s\r\nContent-Disposition: form-data; name="images"; filename="image%d.%s"\r\n'
                    'Content-Type: %s\r\n\r\n' % (b, i + 1, ext, mime)).encode("ascii") + raw + b"\r\n")
    out.append(("--%s--\r\n" % b).encode("ascii"))
    return b"".join(out), "multipart/form-data; boundary=" + b


def _ideogram_body(fields, urls):
    if not urls:
        return json.dumps(fields).encode("utf-8"), "application/json"
    files = []
    for u in urls:                      # "data:image/png;base64,...."
        head, _, b64 = u.partition(",")
        files.append((head[5:].split(";")[0], base64.b64decode(b64)))
    return _multipart(fields, files)


_IDEO_PATH = "/v2/image/generate/ideogram-4-6"


def ideogram_submit(key, body, urls=(), timeout=180):
    data, ctype = _ideogram_body(body, urls)
    o = _send("ideogram", key, _IDEO_PATH, data, ctype, timeout)
    if not o.get("generation_id"):
        raise VendorError("no_answer", "answer without a job id: " + _hide(o.get("error"), key), "unknown")
    return str(o["generation_id"])


def ideogram_wait(key, job, should_cancel=lambda: False, max_s=900):
    """(the picture's address, credits or None). Credits only when the answer carries the charge itself."""
    def read(o):
        st = str(o.get("status") or "")
        if st == "completed":
            micros = _number(o.get("usage_cost_usd_micros"))
            credits = micros / 10000.0 if micros is not None else None
            d = o.get("data")
            d = d[0] if isinstance(d, list) and d and isinstance(d[0], dict) else {}
            if d.get("url") and d.get("is_image_safe") is not False:
                return str(d["url"]), credits
            e = VendorError("moderated", "the finished picture did not pass the safety check", "yes")
            e.credits = credits
            raise e
        if st == "failed":
            why = str(o.get("failure_reason") or "generation_failed")
            raise VendorError("moderated" if "content_policy" in why else "failed", why, "no")
        return None
    url = _base("ideogram") + "/v2/generations/" + urllib.parse.quote(job, safe="")
    return _poll("ideogram", key, url, job, read, should_cancel, max_s)


def _tiny_png(side=256):
    row = b"\x00" + b"\x80\x80\x80" * side

    def chunk(tag, d):
        return struct.pack(">I", len(d)) + tag + d + struct.pack(">I", zlib.crc32(tag + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * side)) + chunk(b"IEND", b""))


_quotes = {}                    # (quality, tier, with references, background) -> (credits or None, good until)
_quotes_lock = threading.Lock()
QUOTE_KEEP_S = 6 * 3600
QUOTE_FAIL_S = 120              # after a failed ask: the rest of the batch does not wait for it one by one
_TIER_SQUARE = {"1K": "1024x1024", "2K": "2048x2048", "4K": "4096x4096"}


def ideogram_quote(key, cfg, with_refs, timeout=30):
    """What this kind of request costs, in cents, from Ideogram's free price check (makes nothing, bills nothing).
    Asked once per kind and kept for some hours. None when it cannot be had - the row is then shown as unknown."""
    body = cfg["body"]
    kind = (body["quality"], cfg["price_tier"], bool(with_refs), body["background"])
    with _quotes_lock:                  # the others of a batch wait here and use the first one's answer
        hit = _quotes.get(kind)
        if hit and time.monotonic() < hit[1]:
            return hit[0]
        fields = dict(body, prompt="price check", size=_TIER_SQUARE[cfg["price_tier"]])
        urls = ["data:image/png;base64," + base64.b64encode(_tiny_png()).decode("ascii")] if with_refs else []
        data, ctype = _ideogram_body(fields, urls)
        try:
            o = _send("ideogram", key, _IDEO_PATH + "?dry_run=true", data, ctype, timeout)
        except VendorError:
            o = {}
        micros = _number(o.get("usd_micros")) if o.get("object") == "price_quote" else None
        credits = None if micros is None else micros / 10000.0
        _quotes[kind] = (credits, time.monotonic() + (QUOTE_FAIL_S if credits is None else QUOTE_KEEP_S))
        return credits


MAX_RESULT_BYTES = 400 * 1024 * 1024


def result_url_ok(url, test_base=""):
    """May a company's answer send us here for the picture? https to a real host name or a public address only: an
    answer that says file: or names a machine inside the office would make this PC open it."""
    if test_base.startswith("http://127.0.0.1:") and url.startswith(test_base):
        return True                                  # our own stand-in server (tests, source runs only)
    try:
        u = urllib.parse.urlsplit(url)
        host = (u.hostname or "").rstrip(".").lower()
    except ValueError:
        return False
    if u.scheme != "https" or not host:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return "." in host and not host.endswith((".local", ".lan", ".internal", ".localhost", ".home.arpa"))


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, test_base):
        self.test_base = test_base

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not result_url_ok(newurl, self.test_base):
            raise ValueError("redirect to an address that is not allowed")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_result(url, timeout, test_base=""):
    """The bytes behind a result address (checked, redirects too, up to MAX_RESULT_BYTES)."""
    if not result_url_ok(url, test_base):
        raise ValueError("result address is not allowed")
    op = urllib.request.build_opener(_CheckedRedirect(test_base))
    with op.open(urllib.request.Request(url, headers={"User-Agent": _UA}), timeout=timeout) as r:
        data = r.read(MAX_RESULT_BYTES + 1)
        left = r.length
    if len(data) > MAX_RESULT_BYTES:
        raise ValueError("result is too large")
    if left:
        # read(n) hands over a cut-off body without a word (read() would raise). The picture is paid for: ask again.
        raise http.client.IncompleteRead(data, left)
    return data


def _test_base():
    """The stand-in server of a test, when every company points at it."""
    for w in VENDORS:
        b = _base(w)
        if b.startswith("http://127.0.0.1:"):
            return "/".join(b.split("/")[:3])
    return ""


def download(url, tries=4, timeout=180):
    """The finished picture. The address is a plain signed link: the key does not go with it."""
    last = None
    for i in range(tries):
        try:
            data = open_result(url, timeout, _test_base())
            if data:
                return data
        except ValueError as e:         # an address that is not allowed, or too large: the same next time
            last = e
            break
        except Exception as e:
            last = e
        if i + 1 < tries:
            time.sleep(1.5 * (i + 1))
    raise VendorError("lost", "could not download the picture: %s" % type(last).__name__, "yes")
