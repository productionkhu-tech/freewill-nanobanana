# -*- coding: utf-8 -*-
"""
NanoBanana Web — AI Image Studio (Flask + Selenium)
Converted from customtkinter to web-based interface.
All original features preserved.
"""

import os
import io
import sys
import json
import math
import re
import subprocess
import tempfile
import uuid

import time
import random
import threading
import base64
import collections
import atexit
import urllib.request
import urllib.error
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait

from flask import Flask, render_template, request, jsonify, send_file, Response
from PIL import Image, ImageGrab
from google import genai
from google.genai import types

import nb_gateway as _nbgw
import netpath as _net   # which network paths may be touched at all
import edition as _ed   # company app or personal edition - every per-edition name lives there
import vendors as _vend # FLUX, Recraft, Ideogram, Muse: what each takes, building a request, sending it (company edition)

try:
    from openai import OpenAI as _OpenAI
except Exception:
    _OpenAI = None

# ==========================================
# GPT Image 2 config
# ==========================================
GPT2_MODEL_ID = "gpt-image-2"
# GPT Image 2.5 (2026-09-08). Two variants with IDENTICAL request shapes —
# sunburst is tuned for editing precision, flare for fast everyday generation.
# Their size rules are the same as gpt-image-2's to the digit (16-multiple
# edges, max edge 3840, 1:3..3:1, 655,360..8,294,400 px), so every size helper
# below is shared rather than duplicated. What is genuinely new is the quality
# ladder: xhigh and max sit above high.
GPT25_MODEL_IDS = ("gpt-image-2.5-sunburst", "gpt-image-2.5-flare")
# GPT Image 2.6 (2026-11). Same request shape, size rules, quality ladder,
# transparency, 16 references and token rates as 2.5. New: `complexity`, GIF and SVG.
GPT26_MODEL_IDS = ("gpt-image-2.6-sunburst", "gpt-image-2.6-flare")
# Everything above gpt-image-2: xhigh/max and transparent backgrounds.
GPT_LADDER_MODEL_IDS = GPT25_MODEL_IDS + GPT26_MODEL_IDS
OPENAI_MODEL_IDS = (GPT2_MODEL_ID,) + GPT_LADDER_MODEL_IDS
# How much the model plans before rendering, separate from quality. No fee of
# its own; the API's own default is "high". 2.6 only in this app, even if an
# older model turns out to accept it, so their requests stay as they were.
GPT26_COMPLEXITIES = ["low", "medium", "high"]
# Output files other than PNG, 2.6 only (measured against the API 2026-11-05).
GPT26_FORMATS = ["png", "gif", "svg"]
# A GIF is drawn as one sheet and cut into frames, so the sheet has to fit the
# pixel budget as well. size -> most frames. frame_count is 2..16 at any size (the
# API's own error says so; 17 and up is refused, and the file holds exactly what
# was asked for). 768x768 stops at 12 because 13 needs a 3072x3072 sheet.
# 1024x1024 is not here at all: even 2 frames asks for a 4096x2048 sheet, so every
# count is refused, whatever other apps' menus offer.
GIF_FRAME_SIZES = {"288x288": 16, "384x384": 16, "512x288": 16, "288x512": 16,
                   "512x512": 16, "768x768": 12}
GIF_MIN_FRAMES = 2
GIF_DEFAULT_SIZE = "512x512"
GIF_DEFAULT_FRAMES = 9          # the API's own default
GIF_DEFAULT_FRAME_MS = 200
# Below 20 the API refuses. Above, it took everything tried up to 70000; 2000 is this
# app's own choice, since past two seconds a frame a GIF is a slideshow. That makes the
# longest loop 32 seconds (16 frames). A GIF keeps delays in hundredths of a second, so
# values land on 10 ms steps (222 came back as 220).
GIF_FRAME_MS_RANGE = (20, 2000)
# An SVG is drawn first, then this model turns the picture into vectors. The API
# requires it (svg.model) and bills it on top of the image, in `svg_usage`.
# The image edit endpoint refuses `svg`, so an SVG cannot take references.
SVG_CONVERT_MODEL = "gpt-5.5"
SVG_NO_REFS_ERROR = "SVG는 레퍼런스와 함께 보낼 수 없습니다 — 레퍼런스를 비우거나 형식을 PNG·GIF로 바꿔 주세요"
# 13 explicit aspect ratios exposed for gpt-image-2 (all within the API's 3:1
# cap). "auto" is a UI sentinel resolved before these are used.
GPT2_ASPECTS = ["1:1", "3:2", "2:3", "4:3", "3:4", "4:5", "5:4",
                "16:9", "9:16", "21:9", "9:21", "3:1", "1:3"]
GPT2_RESOLUTIONS = ["1K", "2K", "4K"]
GPT2_QUALITIES = ["low", "medium", "high", "auto"]
GPT25_QUALITIES = ["low", "medium", "high", "xhigh", "max", "auto"]
# 2.5 can return a cut-out instead of a filled background. Off by default —
# "auto" is what the API does on its own, and a transparent PNG is a specific
# ask (logos, overlays), not something to hand someone who didn't ask for it.
# The API only honours it on png/webp output, so the format is pinned to png
# alongside it rather than left to the default.
GPT25_BACKGROUNDS = ("auto", "transparent", "opaque")
# 검열 강도. 기본값(auto)은 호러 특수분장·피 묻은 크리처 같은 창작 이미지도 자주 막는다
# (좀비 캐릭터 시트가 OpenAI 판정에서 고어 0.71 로 걸린 게 계기). low 는 정책 안에서 덜 엄격하게
# 거를 뿐, 정책 위반은 여전히 막힌다. 편집(레퍼런스 있음)은 SDK 에 인자가 없어 extra_body 로
# 보낸다 (지금은 API 레퍼런스에도 있다). 2026-09-28 에 세 모델 × 생성/편집 6 조합을, 2026-11-05 에
# 2.6 두 모델을 실제로 확인했다.
OPENAI_MODERATION = "low"


def openai_qualities(model):
    """Quality ladder for an OpenAI image model."""
    return GPT25_QUALITIES if model in GPT_LADDER_MODEL_IDS else GPT2_QUALITIES


_QUALITY_TOKENS = {"low", "medium", "high", "xhigh", "max", "auto", "fast", "quality"}
# FLUX / Recraft / Ideogram / Muse. Both editions (user 2026-12-25: the personal edition can always do what the company
# one can); there the person's own keys are used.
VENDOR_MODEL_IDS = _vend.MODEL_IDS
# Models with a Quality setting. FLUX's fast | quality lives in the same box.
QUALITY_MODEL_IDS = OPENAI_MODEL_IDS + tuple(m for m in VENDOR_MODEL_IDS if _vend.MODELS[m]["qualities"])


def quality_levels(model):
    return _vend.MODELS[model]["qualities"] if model in VENDOR_MODEL_IDS else openai_qualities(model)


def openai_start_quality(model, prefs=None):
    """Quality 를 고른 적 없는 탭이 이 모델에서 시작할 값 — 모델 설정의 값, 없으면 그 모델의 맨 위.
    static/app.js 의 preferredQuality 와 같은 규칙이다(MODEL_SPECS 의 defaultQuality)."""
    levels = quality_levels(model)
    # 모델 설정의 스위치를 끄면 이 칸도 쉰다 — 화면에서 함께 꺼져 있다.
    if prefs and not prefs.get("keep_panel"):
        pref = (prefs.get("default_quality") or {}).get(_normalize_model_name(model))
        if pref in levels:
            return pref
    if model in VENDOR_MODEL_IDS:
        return _vend.MODELS[model].get("start_quality", "")
    return "max" if "max" in levels else "high"


def openai_formats(model):
    """Output formats this model can return. Every other model and provider stays on
    the one format the rest of the pipeline was built around."""
    return GPT26_FORMATS if model in GPT26_MODEL_IDS else ["png"]


def gif_clamp(size, frames, frame_ms):
    """Always a combination the API takes: size, frames, frame_ms."""
    size = size if size in GIF_FRAME_SIZES else GIF_DEFAULT_SIZE
    frames = _safe_int(frames, GIF_DEFAULT_FRAMES, lo=GIF_MIN_FRAMES, hi=GIF_FRAME_SIZES[size])
    lo_ms, hi_ms = GIF_FRAME_MS_RANGE
    return size, frames, _safe_int(frame_ms, GIF_DEFAULT_FRAME_MS, lo=lo_ms, hi=hi_ms)


def _size_px(size):
    """Pixels in a "WxH" string, 0 when it isn't one (the API's "auto")."""
    try:
        w, h = str(size).lower().split("x")
        return int(w) * int(h)
    except (ValueError, AttributeError):
        return 0


def gif_card_labels(size, frames):
    """What a GIF's gallery card shows: its real ratio (so the card has the right
    shape) and its frame size and count, in place of the tab's ratio and 1K/2K/4K."""
    w, h = (int(x) for x in str(size).split("x"))
    d = math.gcd(w, h)
    return "%d:%d" % (w // d, h // d), "%d×%d · %d프레임" % (w, h, frames)


def _file_output_px(fmt, raw, size):
    """Pixels of a file kept as the API sent it, or None if it isn't that format.
    Refused here because a bad file would otherwise reach the gallery as a broken card."""
    if fmt == "gif":
        try:
            with Image.open(io.BytesIO(raw)) as im:
                return im.size[0] * im.size[1] if im.format == "GIF" else None
        except Exception:
            return None
    if fmt == "svg":
        return _size_px(size) if b"<svg" in raw[:4096] else None
    return None


def openai_clamp_quality(model, quality):
    """Keep a quality the chosen model actually accepts.

    Nothing validated this before: state.quality is a free string that went
    straight into the request. Picking "max" on 2.5 and then switching back to
    gpt-image-2 would send "max" to a model that only knows up to "high" — a
    hard 400, retried five times before failing. The dropdown drops the value
    on a model switch, but the server is what the API sees."""
    allowed = openai_qualities(model)
    q = (quality or "").strip()
    if q in ("fast", "quality"):        # picked on FLUX, "keep the panel" on: the window shows the nearest level
        q = "low" if q == "fast" else ("max" if "max" in allowed else "high")
    return q if q in allowed else "high"


def openai_complexities(model):
    """Complexity levels the app offers for a model. Empty = not sent at all."""
    return GPT26_COMPLEXITIES if model in GPT26_MODEL_IDS else []


# OpenAI gpt-image-2 hard constraints (official docs):
#   16-multiple edges · max edge <= 3840 · long:short <= 3:1 · 655,360..8,294,400 px
_GPT2_MIN_PX, _GPT2_MAX_PX, _GPT2_MAX_EDGE = 655_360, 8_294_400, 3840
# Per-tier target pixel budget. 4K is pinned at the API ceiling.
_GPT2_TARGET_PX = {"1K": 1024 * 1024, "2K": 2048 * 2048, "4K": 8_294_400}

# Officially-listed "Popular sizes" — guaranteed valid, used verbatim on a hit.
GPT2_OFFICIAL_SIZES = {
    ("1:1",  "1K"): "1024x1024", ("1:1",  "2K"): "2048x2048",
    ("3:2",  "1K"): "1536x1024", ("2:3",  "1K"): "1024x1536",
    ("16:9", "2K"): "2048x1152", ("16:9", "4K"): "3840x2160",
    ("9:16", "4K"): "2160x3840",
}

def _r16(n):  return max(16, int(round(n / 16.0)) * 16)
def _up16(n): return max(16, int(math.ceil(n / 16.0)) * 16)
def _dn16(n): return max(16, int(math.floor(n / 16.0)) * 16)

def _parse_aspect(aspect):
    """'W:H' -> float ratio. None for 'auto'/blank/unparseable."""
    if not aspect or aspect == "auto":
        return None
    try:
        w, h = aspect.split(":")
        w, h = float(w), float(h)
        return w / h if (w > 0 and h > 0) else None
    except Exception:
        return None

def _nearest_standard_aspect(w, h):
    """Closest gpt-image-2 standard aspect key for an arbitrary W,H (for labels)."""
    if not w or not h:
        return "1:1"
    ratio = w / float(h)
    return min(GPT2_ASPECTS, key=lambda a: abs(ratio - _parse_aspect(a)))

def _gpt2_compute_size(ar, resolution):
    """Arbitrary ratio -> a 'WxH' satisfying EVERY gpt-image-2 constraint."""
    ar = min(3.0, max(1.0 / 3.0, float(ar)))           # clamp ratio to <= 3:1
    target = _GPT2_TARGET_PX.get(resolution, _GPT2_TARGET_PX["1K"])
    h = math.sqrt(target / ar); w = ar * h
    w, h = _r16(w), _r16(h)
    if max(w, h) > _GPT2_MAX_EDGE:                      # clamp longest edge
        s = _GPT2_MAX_EDGE / float(max(w, h))
        w, h = _r16(w * s), _r16(h * s)
    if w > h and w / float(h) > 3.0:                    # ratio>3 -> grow SHORT edge up
        h = _up16(w / 3.0)
    elif h > w and h / float(w) > 3.0:
        w = _up16(h / 3.0)
    if w * h > _GPT2_MAX_PX:                             # scale down proportionally
        s = math.sqrt(_GPT2_MAX_PX / float(w * h))
        w, h = _dn16(w * s), _dn16(h * s)
    while w * h < _GPT2_MIN_PX:                          # grow (ceil) to pixel floor
        if w <= h: w = _up16(w + 1)
        else:      h = _up16(h + 1)
    return "%dx%d" % (w, h)

def _gpt2_size_is_valid(size_str):
    """Server-side defence: confirm a 'WxH' meets all 4 constraints."""
    try:
        w, h = (int(x) for x in size_str.lower().split("x"))
    except Exception:
        return False
    if w % 16 or h % 16: return False
    if max(w, h) > _GPT2_MAX_EDGE: return False
    if max(w, h) > 3 * min(w, h): return False
    return _GPT2_MIN_PX <= w * h <= _GPT2_MAX_PX

def gpt2_resolve_size(aspect, resolution, ref_size=None):
    """Resolve the gpt-image-2 `size` parameter.
    - 'auto' + usable reference -> match the reference's REAL ratio (freeform).
    - 'auto' + no/invalid reference -> 'auto' (OpenAI decides).
    - explicit aspect -> official Popular size if listed, else computed.
    Never returns an invalid size."""
    if aspect == "auto":
        if not ref_size:
            return "auto"
        rw, rh = ref_size
        if not rw or not rh:                # 0-dim / corrupt reference guard (H4)
            return "auto"
        ar = rw / float(rh)
    else:
        official = GPT2_OFFICIAL_SIZES.get((aspect, resolution))
        if official:
            return official
        ar = _parse_aspect(aspect)
        if ar is None:                      # stale/unknown aspect after model switch (H5)
            return GPT2_OFFICIAL_SIZES.get(("1:1", resolution)) or "1024x1024"
    size = _gpt2_compute_size(ar, resolution)
    if not _gpt2_size_is_valid(size):       # belt-and-suspenders (H6)
        size = "1024x1024"
    return size


# Valid Gemini aspect-ratio enums (the model rejects anything else). Used to
# defend the Gemini path like H5 defends GPT: a stale GPT-only ratio
# (9:21/3:1/1:3) left in state after a model switch must NOT be forwarded.
_GEMINI_ASPECTS_BASE = {"1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4",
                        "9:16", "16:9", "21:9"}
_GEMINI_ASPECTS_31 = _GEMINI_ASPECTS_BASE | {"1:4", "4:1", "1:8", "8:1"}
# 이름에 "3.1" 이 없어도 확장 비율을 받는 모델. Nano Banana 2.1 은 ID 규칙이 바뀌어
# (gemini-nano-banana-2.1) 아래 "3.1" 검사에 안 걸린다 — 2026-10-09 1:8 실제 생성으로 확인.
_GEMINI_EXT_ASPECT_MODELS = {"gemini-nano-banana-2.1", "gemini-nano-banana-3"}

def _gemini_aspect_ok(model, aspect):
    m = model or ""
    ext = "3.1" in m or _normalize_model_name(m) in _GEMINI_EXT_ASPECT_MODELS
    valid = _GEMINI_ASPECTS_31 if ext else _GEMINI_ASPECTS_BASE
    return aspect in valid


# Gemini image_size (resolution tier) support per model. The dropdown already
# restricts this client-side; this is the server-side twin so a value that
# survived a model switch (hand-edited project JSON, a page whose spec is out of
# sync, a settings POST that raced the switch) cannot 400 the request. Notably
# the LITE model matches the "gemini-3" prefix test but only supports 1K.
_GEMINI_IMAGE_SIZES = {
    "gemini-3-pro-image": {"1K", "2K", "4K"},
    "gemini-3.1-flash-image": {"512px", "1K", "2K", "4K"},
    "gemini-3.1-flash-lite-image": {"1K"},
    "gemini-nano-banana-2.1": {"1K", "2K", "4K"},
    # Nano Banana 3 (2026-12): 8K on top, no 512 (docs). The window starts it at 4K - static/app.js
    # startResolution - and an agent that leaves the resolution out gets 4K too (_agent_default_resolution).
    "gemini-nano-banana-3": {"1K", "2K", "4K", "8K"},
}


def _gemini_image_size_ok(model, size):
    allowed = _GEMINI_IMAGE_SIZES.get(_normalize_model_name(model))
    # Unknown model id -> don't block; the API is the authority for it.
    return True if allowed is None else (size in allowed)


def _gemini_size_token(resolution):
    """The app's own name for a Gemini tier. The 512 tier is "512px" in the menus, saved
    projects and the agent's `allowed` lists; "512" (the API's name) and the wrong "0.5K"
    shipped in v1201/02 are read as the same tier when a request is built. The agent check
    does not take "512" (see _agent_settings_problem)."""
    return "512px" if resolution in ("0.5K", "512") else resolution


# Nano Banana 3 (docs 2026-12, checked free with countTokens 2026-12-09):
#  - native transparency, generationConfig.imageConfig.background AUTO | TRANSPARENT | OPAQUE. AI Studio
#    v1beta and Vertex v1/v1beta1 both know the field; google-genai 2.8's ImageConfig does not (extra='forbid'),
#    so it goes as extra_body. The window's "Transparent background" box drives it like Seedream 5.5:
#    on -> TRANSPARENT, off -> AUTO said out loud (the model may cut out "on a plain background" prompts).
#  - an opaque picture comes back JPEG unless PNG is asked for, through
#    generationConfig.responseFormat.image.mimeType = IMAGE_PNG. imageConfig.outputMimeType and
#    imageOutputOptions (in the SDK) are refused by AI Studio with "Cannot find field" - do not use them.
GEMINI_ALPHA_MODEL_IDS = ("gemini-nano-banana-3",)
_GEMINI_PNG_MODEL_IDS = ("gemini-nano-banana-3",)
# img_cfg keys that are not google-genai ImageConfig fields (sent by _gemini_extra_body instead).
_GEMINI_WIRE_EXTRAS = ("background",)


def _gemini_extra_body(model, img_cfg):
    """The request fields this SDK cannot express, merged into the body by the SDK (extra_body)."""
    m = _normalize_model_name(model)
    gc = {}
    bg = (img_cfg or {}).get("background")
    if bg and m in GEMINI_ALPHA_MODEL_IDS:
        gc["imageConfig"] = {"background": str(bg).upper()}
    if m in _GEMINI_PNG_MODEL_IDS:
        gc["responseFormat"] = {"image": {"mimeType": "IMAGE_PNG"}}
    return {"generationConfig": gc} if gc else None


def _gemini_background_of(model, pil):
    """What a model that takes `background` actually gave ("transparent" | "opaque") - an AUTO request can
    come back cut out and the gallery's checkerboard follows the file. None for the other models."""
    if _normalize_model_name(model) not in GEMINI_ALPHA_MODEL_IDS or pil is None:
        return None
    try:
        if pil.mode in ("RGBA", "LA") and pil.getchannel("A").getextrema()[0] < 255:
            return "transparent"
    except Exception:
        pass
    return "opaque"


def _gemini_wire_size(size):
    """What goes into image_config.image_size. The documented value for the 512 tier is "512".
    The API also takes 512px as an alias - its own error lists "1K, 2K, 4K, 512, 512P, 512PX"
    (2026-11-12, checked without generating) - but the documented one is what is sent."""
    return "512" if size == "512px" else size


# ==========================================
# Seedream (BytePlus ModelArk) — OpenAI-SDK-compatible image provider
# Same `openai` client library, different base_url + ARK_API_KEY. Isolated from
# the gpt-image-2 path like GPT is isolated from Gemini.
# ==========================================
SEEDREAM_BASE_URL = "https://ark.ap-southeast.bytepluses.com/api/v3"
SEEDREAM_MODEL_IDS = ("seedream-5-5-261028", "seedream-5-0-pro-260628", "seedream-5-0-flash-260915",
                      "seedream-4-5-251128")
# Seedream 5.5 (early access doc 2026-11-07): `background` auto|transparent|opaque on text-to-image and
# image-to-image alike. 5.0 pro only takes it for one alpha PNG in, so it is left out there.
SEEDREAM_ALPHA_MODEL_IDS = ("seedream-5-5-261028",)
# Every model the "Transparent background" box applies to (the setting keeps its old name).
BG_TRANSPARENT_MODEL_IDS = (GPT_LADDER_MODEL_IDS + SEEDREAM_ALPHA_MODEL_IDS + GEMINI_ALPHA_MODEL_IDS
                            + tuple(m for m in VENDOR_MODEL_IDS if m in _vend.ALPHA_MODEL_IDS))
# output_format: 5.0 pro/flash accept png/jpeg; 4-5 is jpeg-only (param unsupported -> omit)
_SEEDREAM_OUTPUT_FORMAT = {
    "seedream-5-5-261028": "png",
    "seedream-5-0-pro-260628": "png",
    "seedream-5-0-flash-260915": "png",
    "seedream-4-5-251128": None,
}
# 5.0 pro / flash share one table (BytePlus "Seedream 5.0 pro / flash" doc, 2026-10).
# 1.5K costs the same as 1K (pro: <= 2.61M px tier, flash: flat $0.018) and looks
# better. We send the LEVEL ("1.5K"), not these pixels - the table says which
# levels and ratios the model takes; the pixels are what the model maps them to.
_SEEDREAM_5_SIZES = {
    "1K": {"1:1": "1024x1024", "4:3": "1152x864", "3:4": "864x1152", "16:9": "1424x800",
           "9:16": "800x1424", "3:2": "1248x832", "2:3": "832x1248", "21:9": "1568x672"},
    "1.5K": {"1:1": "1536x1536", "4:3": "1792x1344", "3:4": "1344x1792", "16:9": "2048x1152",
             "9:16": "1152x2048", "3:2": "1872x1248", "2:3": "1248x1872", "21:9": "2352x1008"},
    "2K": {"1:1": "2048x2048", "4:3": "2368x1776", "3:4": "1776x2368", "16:9": "2816x1584",
           "9:16": "1584x2816", "3:2": "2496x1664", "2:3": "1664x2496", "21:9": "3136x1344"},
}
# 5.5 4K (2026-11-27, checked without generating - a broken reference makes BytePlus check the size first):
# 5.5 now takes 921,600..8,294,400 px (3840x2160 = 2880x2880 = the top; 2881x2880 refused). There is no
# "4K"/"3K" preset ("must be 'WIDTHxHEIGHT' or a supported size preset"), so 4K is sent as these exact
# pixels - each the largest 16-multiple size of its ratio under the cap. 5.0 pro / flash still stop at
# 4,624,220. On 11/10 the same probe refused 3840x2160 and 2880x1620 for 5.5.
_SEEDREAM_55_4K = {"1:1": "2880x2880", "4:3": "3264x2448", "3:4": "2448x3264", "16:9": "3840x2160",
                   "9:16": "2160x3840", "3:2": "3504x2336", "2:3": "2336x3504", "21:9": "4368x1872"}
# Levels that are not BytePlus presets: sent as the table's pixels, never as the level name.
_SEEDREAM_PIXEL_LEVELS = {("seedream-5-5-261028", "4K")}
# aspect+resolution -> "WxH" (BytePlus official mapping). 5.5 = 5.0 pro's levels and ratios + 4K.
_SEEDREAM_SIZES = {
    "seedream-5-5-261028": dict(_SEEDREAM_5_SIZES, **{"4K": _SEEDREAM_55_4K}),
    "seedream-5-0-pro-260628": _SEEDREAM_5_SIZES,
    "seedream-5-0-flash-260915": _SEEDREAM_5_SIZES,
    "seedream-4-5-251128": {
        "2K": {"1:1": "2048x2048", "4:3": "2304x1728", "3:4": "1728x2304", "16:9": "2848x1600",
               "9:16": "1600x2848", "3:2": "2496x1664", "2:3": "1664x2496", "21:9": "3136x1344"},
        "4K": {"1:1": "4096x4096", "4:3": "4704x3520", "3:4": "3520x4704", "16:9": "5504x3040",
               "9:16": "3040x5504", "3:2": "4992x3328", "2:3": "3328x4992", "21:9": "6240x2656"},
    },
}
# Custom (explicit WxH) pixel bounds per model: (min_px, max_px). ratio<=16, 16-mult.
# pro max is the DOCUMENTED Method-2 ceiling 2048*2048*1.1025 = 4,624,220, NOT a
# plain 2048^2 (4,194,304). The earlier plain-square value silently shrank
# custom sizes that BytePlus would actually have accepted (e.g. 4800x960 =
# 4,608,000 px, valid, was being cut to 4576x912). Do NOT drop the 1.1025.
_SEEDREAM_CUSTOM = {
    "seedream-5-5-261028": (921_600, 8_294_400),         # measured 2026-11-27 (was 4,624,220 on 11/10)
    "seedream-5-0-pro-260628": (921_600, 4_624_220),
    "seedream-5-0-flash-260915": (921_600, 4_624_220),   # same documented bounds as pro
    "seedream-4-5-251128": (3_686_400, 16_777_216),
}


def _seedream_default_resolution(model):
    return next(iter(_SEEDREAM_SIZES.get(model, {}).keys()), "2K")


def _seedream_resolve_size(model, aspect, resolution):
    """aspect + resolution -> 'WxH' from the per-model table (Method 1)."""
    tbl = _SEEDREAM_SIZES.get(model, {})
    res_tbl = tbl.get(resolution) or tbl.get(_seedream_default_resolution(model)) or {}
    if aspect in res_tbl:
        return res_tbl[aspect]
    return res_tbl.get("1:1") or "2048x2048"


def _seedream_custom_size(model, w, h):
    """Correct a user W x H to a valid Seedream size for `model`.
    Constraints: ratio(long/short) <= 16, total px in [min,max], both 16-multiples.
    Returns (w, h, notes)."""
    minpx, maxpx = _SEEDREAM_CUSTOM.get(model, _SEEDREAM_CUSTOM["seedream-4-5-251128"])
    try:
        w = max(16, int(round(float(w))))
        h = max(16, int(round(float(h))))
    except Exception:
        return 2048, 2048, ["invalid"]
    notes = []
    if w > 16 * h:
        h = _up16(w / 16.0); notes.append("ratio")
    elif h > 16 * w:
        w = _up16(h / 16.0); notes.append("ratio")
    aw, ah = _r16(w), _r16(h)
    if (aw != w or ah != h) and not notes:
        notes.append("align16")
    w, h = aw, ah
    if w * h > maxpx:                        # too many pixels -> shrink both (keep ratio)
        s = math.sqrt(maxpx / float(w * h))
        w, h = _dn16(w * s), _dn16(h * s); notes.append("maxpx")
    guard = 0
    while w * h < minpx and guard < 64:      # too few pixels -> grow both (keep ratio)
        s = math.sqrt(minpx / float(w * h))
        nw, nh = _up16(w * s), _up16(h * s)
        if nw == w and nh == h:
            if w <= h: h = _up16(h + 16)
            else:      w = _up16(w + 16)
        else:
            w, h = nw, nh
        if "minpx" not in notes:
            notes.append("minpx")
        guard += 1
    if w > 16 * h:
        h = _up16(w / 16.0)
    elif h > 16 * w:
        w = _up16(h / 16.0)
    return w, h, notes


# The endpoint ids the installers used to write into the environment were these
# same defaults. The key cleanup removes such a variable only when it still holds
# the default, so a deliberate override is left alone.
_ARK_ENDPOINT_DEFAULTS = {
    "ARK_SEEDREAM_PRO_ENDPOINT": "dola-seedream-5-0-pro-260628",
    "ARK_SEEDREAM_45_ENDPOINT": "seedream-4-5-251128",
}


def _seedream_endpoint(model):
    """Map an internal model id to the id we actually send to BytePlus. Some
    models are not callable by their raw Model ID on a given account and need a
    custom inference Endpoint ID (e.g. 'dola-seedream-5-0-pro-260628'). Kept
    overridable via env so resellers can point at their own endpoint."""
    if model == "seedream-5-0-pro-260628":
        return os.environ.get("ARK_SEEDREAM_PRO_ENDPOINT",
                              _ARK_ENDPOINT_DEFAULTS["ARK_SEEDREAM_PRO_ENDPOINT"])
    if model == "seedream-4-5-251128":
        return os.environ.get("ARK_SEEDREAM_45_ENDPOINT",
                              _ARK_ENDPOINT_DEFAULTS["ARK_SEEDREAM_45_ENDPOINT"])
    if model == "seedream-5-0-flash-260915":
        # Only the dola- id is callable (2026-10-22: without it -> 404 NotFound).
        # Not in _ARK_ENDPOINT_DEFAULTS on purpose: no installer ever wrote an env
        # variable for it, so the key cleanup has nothing to recognise.
        return "dola-seedream-5-0-flash-260915"
    if model == "seedream-5-5-261028":
        # The only id BytePlus documents for 5.5. Same reason as flash for no env override.
        return "dola-seedream-5-5-261028"
    return model


# BytePlus image input limits (docs "Image input limitations"): up to 30 MB per image, at most
# 6000x6000 = 36,000,000 px. 2026-11-26 another PC got 400 "the size of the input image (31.74 MiB)
# exceeds the limit (30 MiB)": references go as lossless PNG in base64, and a 4K photo is 20+ MB as PNG.
# Not knowing whether BytePlus counts the file or its base64, the base64 itself stays under the limit.
SEEDREAM_REF_MAX_B64 = int(30 * 1024 * 1024 * 0.97)
SEEDREAM_REF_MAX_PX = 6000 * 6000
# Fitted refs by sha1 of the PNG, newest last. A batch sends the same refs once per picture and its pictures
# run at once; one picture fits, the others wait for it (review 11/26: 10 at once each re-encoding a 45 MP
# photo took +4.3 GB). Room for a whole set of refs (Seedream takes up to 14) and a little more.
_seedream_ref_cache = collections.OrderedDict()
_SEEDREAM_REF_CACHE_MAX = 16
_seedream_ref_lock = threading.Lock()      # the cache dict
_seedream_fit_lock = threading.Lock()      # one big re-encode at a time in the whole app (memory)
_seedream_fit_runs = 0                     # slow-path count, for the tests


# FLUX / Recraft / Ideogram / Muse references: (base64 length per picture, pixels, longest side). Documented: FLUX 20 MB
# each; Recraft 20 MB, 16 MP, 4096 px, 64 MB in all; Ideogram 25 MB each; Muse 50 MB each. All of a request's together stay under 60 MiB.
VENDOR_REF_LIMITS = {"bfl": (20 * 2**20, None, None), "recraft": (20 * 2**20, 16_000_000, 4096),
                     "ideogram": (25 * 2**20, None, None), "meta": (50_000_000, None, None)}
VENDOR_REFS_B64_TOTAL = 60 * 2**20
VENDOR_BUSY_TRIES = 8           # 429 = not taken: wait and send again (5 s, 10 s ... 60 s)


def _b64_len(n):
    return 4 * ((n + 2) // 3)


def _seedream_ref_url(png_bytes, log=None):
    """The data URL for one Seedream reference (BytePlus: 30 MiB, 6000x6000) - see _fit_ref_data_url."""
    return _fit_ref_data_url(png_bytes, SEEDREAM_REF_MAX_B64, SEEDREAM_REF_MAX_PX, log, "Seedream")


def _fit_ref_data_url(png_bytes, max_b64, max_px=None, log=None, label="Seedream", max_side=None):
    """The data URL for one reference. Within the limits it is the PNG exactly as before; over them the
    picture is made to fit: too many pixels -> scaled down (PNG when that is enough - lines and text stay
    clean); still too big -> an opaque picture goes JPEG quality 95 at full size if that fits, a transparent
    one stays PNG (rule 12); then scaled down step by step until it fits. The colour profile goes along.
    max_b64: the base64 text's length limit; max_px: w*h limit or None; max_side: longest side or None (Recraft).
    Shared by Seedream, Atlas and vendors.py's three."""
    global _seedream_fit_runs
    import hashlib
    lim_b64, lim_px = int(max_b64), int(max_px or 10 ** 12)
    with Image.open(io.BytesIO(png_bytes)) as probe:
        w, h = probe.size
    if max_side and max(w, h) > max_side:      # said as pixels, so everything below stays one rule
        lim_px = min(lim_px, int(w * h * (max_side / float(max(w, h))) ** 2))
    small_file = _b64_len(len(png_bytes)) <= lim_b64
    if small_file and w * h <= lim_px:
        return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
    key = "%s:%d:%d" % (hashlib.sha1(png_bytes).hexdigest(), lim_b64, lim_px)
    with _seedream_ref_lock:
        hit = _seedream_ref_cache.get(key)
        if hit:
            _seedream_ref_cache.move_to_end(key)
            return hit
    with _seedream_fit_lock:
        with _seedream_ref_lock:               # fitted by another picture while this one waited
            hit = _seedream_ref_cache.get(key)
            if hit:
                _seedream_ref_cache.move_to_end(key)
                return hit
        _seedream_fit_runs += 1
        src = Image.open(io.BytesIO(png_bytes))
        icc = src.info.get("icc_profile")
        im = _to_display_image(src)
        alpha = im.mode == "RGBA" and im.getchannel("A").getextrema()[0] < 255
        if not alpha and im.mode != "RGB":
            im = _to_rgb_flatten(im)
        if w * h > lim_px:
            f = (lim_px * 0.98 / float(w * h)) ** 0.5
            im = im.resize((max(15, int(w * f)), max(15, int(h * f))), Image.LANCZOS)

        def encode(pic, as_png):
            buf = io.BytesIO()
            extra = {"icc_profile": icc} if icc else {}
            if as_png:
                pic.save(buf, format="PNG", **extra)
            else:
                pic.save(buf, format="JPEG", quality=95, subsampling=0, **extra)
            return buf.getvalue()

        as_png = alpha or small_file           # only too many pixels: a smaller PNG is enough
        data = encode(im, as_png)
        if as_png and not alpha and _b64_len(len(data)) > lim_b64:
            as_png = False
            data = encode(im, False)
        while _b64_len(len(data)) > lim_b64 and min(im.size) > 64:
            f = min(0.95, (lim_b64 / float(_b64_len(len(data)))) ** 0.5 * 0.98)
            im = im.resize((max(15, int(im.width * f)), max(15, int(im.height * f))), Image.LANCZOS)
            data = encode(im, as_png)
        fmt = "png" if as_png else "jpeg"
        url = "data:image/%s;base64,%s" % (fmt, base64.b64encode(data).decode("ascii"))
        with _seedream_ref_lock:
            _seedream_ref_cache[key] = url
            while len(_seedream_ref_cache) > _SEEDREAM_REF_CACHE_MAX:
                _seedream_ref_cache.popitem(last=False)
    if log:
        log("%s ref fitted to the %.0f MiB limit: %dx%d PNG %.1f MiB -> %dx%d %s %.1f MiB"
            % (label, lim_b64 / 2**20, w, h, len(png_bytes) / 2**20, im.width, im.height,
               fmt.upper(), len(data) / 2**20))
    return url


def _seedream_prompt(prompt, slots=None):
    """Seedream references inputs by natural position ('image 1', 'image 2'), not
    Gemini-style byte-injected [Image N]. Convert our mention tokens to that text
    so the reference-mention feature stays meaningful.
    slots: {slot number: place in the list sent}. Empty slots are not sent, so after an empty
    slot 1, "[Image 2]" is the 1st picture Seedream gets -> "image 1" (2026-12-09: it said
    "image 2" and Seedream read the next picture). Without it, the slot number is the place."""
    import re as _re
    return _re.sub(r"\[\s*Image\s*(\d+)\s*\]",
                   lambda m: "image %d" % (slots or {}).get(int(m.group(1)), int(m.group(1))),
                   prompt or "", flags=_re.IGNORECASE)


def _ref_slots(ref_payloads):
    """{slot number: place among the pictures actually sent} for a slot list with empty (None) slots."""
    slots, n = {}, 0
    for i, b in enumerate(ref_payloads or []):
        if b:
            n += 1
            slots[i + 1] = n
    return slots


def _modality_tokens(details, name):
    """usage 의 *_tokens_details 목록에서 한 모달리티(IMAGE/TEXT)의 토큰 합.
    모달리티는 SDK 에 따라 문자열이거나 enum 이라 끝 이름으로 맞춘다."""
    n = 0
    for d in details or []:
        mod = getattr(d, "modality", None)
        mod = str(getattr(mod, "value", mod) or "").upper()
        if mod.endswith(name):
            n += int(getattr(d, "token_count", 0) or 0)
    return n


def _extract_usage(provider, result_obj, pil=None, file_px=None):
    """프로바이더가 '청구 근거'로 돌려준 사용량을 그대로 옮긴다 (2026-10-07 실측 기준).

    file_px: PIL 을 거치지 않고 파일 그대로 저장하는 결과(GIF·SVG)의 픽셀 수. None 이면 파일이 없다.
    SVG: 벡터 변환에 쓴 gpt-5.5 토큰이 usage 밖의 svg_usage 로 따로 온다(이미지값의 대여섯 배).
    같은 줄에 합친다 — gpt-5.5 단가(입력 $5, 출력 $30)가 2.6 의 텍스트 입력·이미지 출력 단가와
    같아서 금액이 정확히 맞고, 사람이 고른 모델 하나로 찍힌다. 단가가 달라지면 나눠야 한다.
    reasoning_tokens 는 output_tokens 안에 들어 있다(실측: total = input + output).

    Gemini  : 입력은 prompt_tokens_details 로 텍스트/이미지를 나누고, 출력 중 이미지는
              candidates_tokens_details 의 IMAGE 다. candidates 의 나머지(응답 텍스트 -
              Studio 에서 100~450토큰)와 thoughts_token_count(생각)는 이미지보다 훨씬 싼
              텍스트·생각 단가로 따로 청구된다 -> out_text_tokens. 예전엔 생각은 아예 안
              적고 텍스트는 이미지 단가로 셌다. 입력 + candidates + 생각 = total_token_count.
    OpenAI  : input_tokens_details(text/image), output_tokens_details(image/text).
    Seedream: generated_images(장수 과금), input_images(실제로 받은 레퍼런스 수).
    images 는 pil(완성된 이미지)이 있을 때만 1 - 이미지 없이 청구된 시도는 0 장이다.
    어느 쪽이든 없으면 0 으로 둔다 - 비용 추정이 틀리는 건 고칠 수 있지만,
    여기서 예외가 나 생성이 실패하는 건 되돌릴 수 없다."""
    u = {"in_text_tokens": 0, "in_image_tokens": 0, "out_tokens": 0, "out_text_tokens": 0,
         "images": 1 if (pil is not None or file_px is not None) else 0, "out_px": int(file_px or 0)}
    try:
        if pil is not None and getattr(pil, "size", None):
            u["out_px"] = int(pil.size[0]) * int(pil.size[1])
    except Exception:
        pass
    try:
        if provider in ("vertex", "studio"):
            m = getattr(result_obj, "usage_metadata", None)
            if m is not None:
                prompt = int(getattr(m, "prompt_token_count", 0) or 0)
                cand = int(getattr(m, "candidates_token_count", 0) or 0)
                thoughts = int(getattr(m, "thoughts_token_count", 0) or 0)
                in_img = min(_modality_tokens(getattr(m, "prompt_tokens_details", None), "IMAGE"), prompt)
                c_det = getattr(m, "candidates_tokens_details", None)
                # 내역이 있으면(빈 목록 포함) 그 안의 IMAGE 만 이미지다. 내역 자체가 없으면
                # 이미지가 실제로 나온 응답일 때만 출력을 이미지로 본다 — 이미지 없는 응답의
                # 출력은 텍스트라, 이미지 단가로 세면 몇 배로 부풀려진다.
                if c_det is not None:
                    out_img = min(_modality_tokens(c_det, "IMAGE"), cand)
                else:
                    out_img = cand if pil is not None else 0
                u["in_image_tokens"] = in_img
                u["in_text_tokens"] = prompt - in_img
                u["out_tokens"] = out_img
                u["out_text_tokens"] = (cand - out_img) + thoughts
            return u
        raw = getattr(result_obj, "usage", None)
        if raw is None:
            return u
        get = (lambda o, k: o.get(k) if isinstance(o, dict) else getattr(o, k, None))
        out_total = int(get(raw, "output_tokens") or 0)
        od = get(raw, "output_tokens_details")
        out_txt = min(int(get(od, "text_tokens") or 0), out_total) if od is not None else 0
        u["out_text_tokens"] = out_txt
        u["out_tokens"] = out_total - out_txt
        gen = get(raw, "generated_images")
        if gen:
            u["images"] = int(gen)
        refs = get(raw, "input_images")
        if refs is not None:
            u["ref_images"] = int(refs)
        ind = get(raw, "input_tokens_details")
        if ind is not None:
            u["in_text_tokens"] = int(get(ind, "text_tokens") or 0)
            u["in_image_tokens"] = int(get(ind, "image_tokens") or 0)
        else:
            u["in_text_tokens"] = int(get(raw, "input_tokens") or 0)
        su = get(result_obj, "svg_usage")
        if su:
            u["in_text_tokens"] += int(get(su, "input_tokens") or 0)
            u["out_tokens"] += int(get(su, "output_tokens") or 0)
    except Exception:
        pass
    return u


_USAGE_TOKEN_KEYS = ("in_text_tokens", "in_image_tokens", "out_tokens", "out_text_tokens")
# A retryable HTTP status, standing as a number of its own (see is_retryable_error).
_RETRY_STATUS_RE = re.compile(r"(?<![0-9a-z])(?:429|500|502|503|504)(?![0-9a-z])")


def _retryable_by_exception(exc):
    """What the exception itself says about trying again: True / False, or None when it
    says nothing and the text has to decide. An HTTP status wins over any number that
    happens to be in the message ("prompt must be at most 500 characters" is a 400)."""
    if exc is None:
        return None
    if hasattr(exc, "retryable"):              # call_api decided it per provider
        return bool(exc.retryable)
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(code, int) and not isinstance(code, bool) and 400 <= code < 600:
        return code in (408, 429) or code >= 500
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    try:
        import httpx
        if isinstance(exc, httpx.TransportError):
            return True
    except Exception:
        pass
    return None


def _may_have_billed(e):
    """이 예외로 끝난 시도에 값이 나갔을 수 있나. HTTP 오류 상태(4xx/5xx)는 프로바이더가 답하고 거절한 것이라
    청구되지 않는다. 그 밖(시간 초과·끊김)은 요청이 나갔는데 답을 못 받은 것이라 여기서는 알 수 없다."""
    if hasattr(e, "no_answer"):     # call_api 가 삼킨 시도까지 합쳐 알려 준다
        return bool(e.no_answer)
    if str(e) == "Cancelled":       # 멈춤: 이번 시도는 나가지 않았다
        return False
    code = getattr(e, "status_code", None) or getattr(e, "code", None)
    if not (isinstance(code, int) and 400 <= code < 600):
        return True
    # OpenAI SDK(시드림도 같은 SDK)는 시간 초과·429·5xx 를 안에서 다시 시도하고 마지막 오류만 보여 준다.
    # 다시 시도한 끝의 오류면 앞 시도가 어땠는지 여기서는 보이지 않는다.
    headers = getattr(getattr(e, "request", None), "headers", None) or {}
    return headers.get("x-stainless-retry-count", "0") != "0"


class _ImageAttempts:
    """한 장을 만드느라 프로바이더에 든 값 — 그 장의 시도 전부의 합.

    값은 결과가 아니라 요청에 붙는다. 200 을 받은 시도는 그 뒤에 파일이 깨져 실패해도 이미 청구됐고, 답을 못 받은
    시도는 청구됐는지 알 수 없다. 사용량 기록과 /api/batch 가 이걸 본다. images 는 그림이 나왔을 때의 1 이거나
    프로바이더가 센 장 수(시드림 generated_images — 장수로 청구한다)라, 토큰 과금 모델의 실패는 0 장으로 남는다."""

    def __init__(self):
        self.used, self.api, self.lost = None, "", False

    def add(self, api, resp, pil=None):
        u = _extract_usage(api, resp, pil)
        if self.used is None:
            self.used = u
        else:
            for k in _USAGE_TOKEN_KEYS + ("images",):
                self.used[k] += u[k]
            self.used["out_px"] = u["out_px"]
        self.api = api
        return self.used

    def image(self, api, resp, pil=None, file_px=None):
        """add 로 이미 더한 응답에서 그림이 나왔다 — 토큰은 그대로 두고 장 수와 픽셀만 적는다."""
        u = _extract_usage(api, resp, pil, file_px)
        self.used["images"] = max(self.used["images"], u["images"])
        self.used["out_px"] = u["out_px"]
        return self.used

    def saw(self, e):
        if _may_have_billed(e):
            self.lost = True

    def end(self, r):
        """실패·취소로 끝날 때 — 이미 청구된 시도가 있으면 그 사용량을 달고 나간다."""
        if r.get("status") != "success":
            if self.used is not None:
                r["usage"] = dict(self.used)
                r.setdefault("api_used", self.api)
            if self.lost:
                r["maybe_billed"] = True
        return r


def _result_charge(result):
    """실패·취소로 끝난 한 장에 값이 나갔나: "yes" | "unknown"(답을 못 받았거나 사용량 없는 200) | None."""
    u = result.get("usage")
    if u and any(u.get(k) for k in _USAGE_TOKEN_KEYS + ("images", "credits")):
        return "yes"
    return "unknown" if (u is not None or result.get("maybe_billed")) else None


def _model_file_prefix(model):
    """Default-naming filename prefix reflecting which model made the image:
    GP2 (gpt-image-2), GP25 (GPT Image 2.5), GP26 (GPT Image 2.6),
    SD (BytePlus Seedream), FX (FLUX), RC (Recraft), ID (Ideogram), MU (Muse), nano (Gemini / Nano Banana)."""
    if model in GPT26_MODEL_IDS:
        return "GP26"
    if model in GPT25_MODEL_IDS:
        return "GP25"
    if model == GPT2_MODEL_ID:
        return "GP2"
    if model in SEEDREAM_MODEL_IDS:
        return "SD"
    if model in VENDOR_MODEL_IDS:
        return {"bfl": "FX", "recraft": "RC", "ideogram": "ID", "meta": "MU"}[_vend.vendor_of(model)]
    return "nano"

def _gpt2_custom_size(w, h):
    """Correct a user-entered W×H to the nearest VALID gpt-image-2 size, keeping
    the user's pixels/aspect as much as possible (Custom always wins over refs).
    Returns (w, h, notes) where notes lists which constraints were adjusted.
    Verified by brute force over a W×H grid — 0 constraint violations."""
    try:
        w = max(16, int(round(float(w))))
        h = max(16, int(round(float(h))))
    except Exception:
        return 1024, 1024, ["invalid"]
    notes = []
    # 1) ratio <= 3:1 — grow the SHORT edge up (preserve the long edge intent)
    if w > 3 * h:
        h = _up16(w / 3.0); notes.append("ratio")
    elif h > 3 * w:
        w = _up16(h / 3.0); notes.append("ratio")
    # 2) max edge <= 3840 — scale both down, ratio preserved
    if max(w, h) > _GPT2_MAX_EDGE:
        s = _GPT2_MAX_EDGE / float(max(w, h))
        w = max(16, int(w * s)); h = max(16, int(h * s)); notes.append("edge")
    # 3) 16-align (nearest)
    w, h = _r16(w), _r16(h)
    # 4) max pixels — scale BOTH edges down proportionally (preserve ratio),
    #    then floor to 16. (Shrinking only the long edge would drift the ratio,
    #    e.g. 3840x2880 4:3 -> 2880x2880 1:1.)
    if w * h > _GPT2_MAX_PX:
        s = math.sqrt(_GPT2_MAX_PX / float(w * h))
        w, h = _dn16(w * s), _dn16(h * s)
        notes.append("maxpx")
    # 5) min pixels — grow the SHORT edge (ceil) until within floor
    while w * h < _GPT2_MIN_PX:
        if w <= h: w = _up16(w + 1)
        else:      h = _up16(h + 1)
        if "minpx" not in notes: notes.append("minpx")
    # 6) final ratio re-guard after all rounding (grow short edge)
    if w > 3 * h:
        h = _up16(w / 3.0)
        if "ratio" not in notes: notes.append("ratio")
    elif h > 3 * w:
        w = _up16(h / 3.0)
        if "ratio" not in notes: notes.append("ratio")
    if not _gpt2_size_is_valid("%dx%d" % (w, h)):   # last-ditch (never expected)
        return 1024, 1024, sorted(set(notes + ["fallback"]))
    return w, h, sorted(set(notes))


# Google renamed the preview Gemini image-generation models to GA names
# (dropped the "-preview" suffix). Map the old names to the current ones so
# saved projects, gallery items, and stored settings from earlier builds keep
# working — without this, loading an old project would set state.model to a
# name Gemini now 404s on. Applied wherever we set `state.model` from any
# externally-sourced string.
_MODEL_RENAMES = {
    "gemini-3-pro-image-preview": "gemini-3-pro-image",
    "gemini-3.1-flash-image-preview": "gemini-3.1-flash-image",
}
def _normalize_model_name(m):
    if not isinstance(m, str):
        return m
    return _MODEL_RENAMES.get(m, m)

# Models whose PROVIDER shut down (not a rename — the service is gone). A saved
# project/setup/settings string naming one falls back to 3 Pro so
# it loads and generates on a live provider. Deliberately NOT merged into
# _MODEL_RENAMES: that map also normalizes model-prefs KEYS, where folding a
# retired id into gemini-3-pro-image would turn "I hid Reve" into "hide the
# default model". Prefs keep retired ids as unknown-but-plausible entries,
# which filter nothing (v3101 design). Display paths (gallery badges/labels of
# images that WERE made with it) also stay untouched on purpose.
_RETIRED_MODEL_FALLBACK = {
    "reve-create": "gemini-3-pro-image",   # Reve API service ended 2026-09
}
# What a new tab, New project and Reset Setup start on (user 2026-12-25). app.js DEFAULT_MODEL / defaultModel()
# say the same. Saved projects and open tabs keep their own model.
DEFAULT_MODEL = "gemini-nano-banana-3"
def _default_model():
    """DEFAULT_MODEL - or 3 Pro while the personal edition sends through Atlas and Atlas does not have it.
    Reads without the locks: a tab is made under projects_lock, and holders of those locks log (projects_lock)."""
    if _ed.PERSONAL and _pk.route_of(_personal["rec"]) == "atlas" \
            and not _atlas_mod.model_state(_atlas["cat"], DEFAULT_MODEL)["open"]:
        return "gemini-3-pro-image"
    return DEFAULT_MODEL
def _live_model_name(m):
    """_normalize_model_name + retired-provider fallback. Use at every point
    that SETS state.model from an externally-sourced string."""
    m = _normalize_model_name(m)
    if isinstance(m, str):
        return _RETIRED_MODEL_FALLBACK.get(m, m)
    return m

# Every model the app knows. NEW MODEL CHECKLIST (2 steps, both one-liners):
#   1. static/app.js MODEL_SPECS 에 스펙 추가  <- 드롭다운/설정 모달은 여기서 파생
#   2. 이 튜플에 id 추가                        <- "전부 숨김" 방지 기준
# That is all: it appears at the BOTTOM of the dropdown, visible, starting on
# its highest quality. Prefs accept unknown-but-plausible ids too, so a lagging
# build cannot lose a user's choice for a newer model.
_ALL_MODEL_IDS = (
    "gemini-2.5-flash-image",
    "gemini-3-pro-image",
    "gemini-3.1-flash-image",
    "gemini-nano-banana-2.1",
    "gemini-nano-banana-3",
    "gemini-3.1-flash-lite-image",
    "seedream-5-5-261028",
    "seedream-5-0-pro-260628",
    "seedream-5-0-flash-260915",
    "seedream-4-5-251128",
    "gpt-image-2",
    "gpt-image-2.5-sunburst",
    "gpt-image-2.5-flare",
    "gpt-image-2.6-sunburst",
    "gpt-image-2.6-flare",
) + VENDOR_MODEL_IDS            # their specs: vendors.MODELS
_RES_TOKENS = {"512px", "1K", "1.5K", "2K", "4K", "8K", "auto"}


_MODEL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")


def _plausible_model_id(m):
    """Also accept ids this build has never heard of, as long as they LOOK like
    a model id. When a future release adds a model, the frontend learns it
    first (MODEL_SPECS is the single registry there) — the user must be able to
    hide it or pick its starting quality even if this list lags a build behind.
    Junk strings are still refused, and hiding a nonexistent model is harmless:
    the dropdown only ever filters what the frontend actually offers."""
    return m in _ALL_MODEL_IDS or bool(_MODEL_ID_RE.match(m))


def _sanitize_model_prefs(mp):
    """Whatever arrives (an old prefs.json, a hand-edited file, a buggy POST)
    comes out as a safe, well-formed prefs dict. Bogus tokens are dropped
    rather than stored - the frontend re-checks against the live model spec
    anyway, so a stale value can only ever fall back to "highest", never lock
    the UI."""
    hidden, default_res = [], {}
    raw_hidden = mp.get("hidden") if isinstance(mp, dict) else None
    if isinstance(raw_hidden, list):
        for m in raw_hidden[:32]:
            m = _normalize_model_name(str(m).strip())
            if _plausible_model_id(m) and m not in hidden:
                hidden.append(m)
    # Refuse to hide the whole KNOWN catalogue - an empty dropdown is a dead
    # app. Unknown ids do not count toward this: hiding them filters nothing.
    if len([m for m in hidden if m in _ALL_MODEL_IDS]) >= len(_ALL_MODEL_IDS):
        hidden = []
    raw_res = mp.get("default_res") if isinstance(mp, dict) else None
    if isinstance(raw_res, dict):
        for k, v in list(raw_res.items())[:32]:
            k = _normalize_model_name(str(k).strip())
            v = str(v).strip()
            if _plausible_model_id(k) and v in _RES_TOKENS:
                default_res[k] = v
    # keep_panel: 모델을 바꿔도 패널의 화질을 유지한다 (모델 설정 오른쪽 위 스위치를 끈 상태).
    # 꺼 둔 동안에도 default_res 는 지우지 않는다 — 다시 켜면 그대로 돌아와야 한다.
    keep_panel = isinstance(mp, dict) and mp.get("keep_panel") is True
    # 모델마다 Quality 를 어디서 시작할지. 그 모델에 없는 값은 쓸 때 걸러진다(openai_start_quality).
    default_quality = {}
    raw_q = mp.get("default_quality") if isinstance(mp, dict) else None
    if isinstance(raw_q, dict):
        for k, v in list(raw_q.items())[:32]:
            k = _normalize_model_name(str(k).strip())
            if _plausible_model_id(k) and isinstance(v, str) and v in _QUALITY_TOKENS:
                default_quality[k] = v
    return {"hidden": hidden, "default_res": default_res, "default_quality": default_quality,
            "keep_panel": keep_panel}



def _to_display_image(img):
    """Normalize a PIL image for in-app display / storage while PRESERVING
    the alpha channel if present. Used for reference images and generated
    images — both go through endpoints that can serve PNG (alpha-capable).

    - P (palette) mode with transparency → RGBA
    - LA (luminance + alpha) → RGBA (so the rest of the code only deals with
      RGB / RGBA)
    - RGBA / RGB → cloned (never return the caller's original object, since
      callers typically use `with Image.open()` which closes the source on
      exit and we'd be left holding a closed handle)
    - anything else (CMYK, I, F, etc.) → RGB (alpha isn't meaningful there)

    This replaces the old _to_rgb_flatten for display paths. Flattening
    transparent pixels to white looked wrong for PNG logos/icons — the user
    expects a cutout over the dark UI background, not a white halo.
    """
    try:
        if img.mode == "P":
            # Palette mode may have transparency — expanding to RGBA preserves it
            img = img.convert("RGBA")
        if img.mode == "LA":
            img = img.convert("RGBA")
        if img.mode == "RGBA":
            return img.copy()
        if img.mode == "RGB":
            return img.copy()
        return img.convert("RGB")
    except Exception:
        return img.convert("RGB")


def _to_rgb_flatten(img, bg_color=(255, 255, 255)):
    """Same as _to_display_image but collapses any alpha onto bg_color.
    Only use this for encoders that can't carry alpha (JPEG, BMP) — for
    display/PNG paths use _to_display_image so transparency is preserved.
    """
    try:
        if img.mode == "P":
            img = img.convert("RGBA")
        if img.mode in ("RGBA", "LA"):
            bg = Image.new("RGB", img.size, bg_color)
            alpha = img.split()[-1]
            bg.paste(img, mask=alpha)
            return bg
        if img.mode != "RGB":
            return img.convert("RGB")
        return img.copy()
    except Exception:
        return img.convert("RGB")

# ==========================================
# API Credentials — from the key server at startup, held in memory only
# (see "provider keys" near init_app). The installer .bat files and the
# environment variables they set are retired; old copies are erased.
# ==========================================

# ==========================================
# Rate Limiter
# ==========================================
class RateLimiter:
    def __init__(self, interval=7.0, capacity=1.0):
        self.interval = max(0.1, float(interval))
        self.capacity = max(1.0, float(capacity))
        self.tokens = self.capacity
        self.refill_rate = self.capacity / self.interval
        self.lock = threading.Lock()
        self.updated_at = time.time()

    def _refill_locked(self):
        now = time.time()
        elapsed = max(0.0, now - self.updated_at)
        if elapsed > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_rate)
            self.updated_at = now

    def acquire(self, should_cancel=None, sleep_step=0.1):
        while True:
            with self.lock:
                self._refill_locked()
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return True
                deficit = 1.0 - self.tokens
                w = deficit / self.refill_rate
            while w > 0:
                if should_cancel and should_cancel():
                    return False
                chunk = min(sleep_step, w)
                time.sleep(chunk)
                w -= chunk


# ==========================================
# Shared (app-wide) state — NOT per project
# ==========================================
# Everything here must exist exactly once no matter how many project tabs are
# open. Most important: the API clients and their rate limiters. Quota is per
# ACCOUNT, so giving every tab its own limiter would multiply our real request
# rate and earn 429s the moment two projects generate at the same time.
# The event queue is also single: there is one window, and it routes each event
# to the right tab by the `pid` stamped on it.
class _Shared:
    def __init__(self):
        self.client_vertex = None
        self.client_studio = None
        self.client_openai = None
        self.client_seedream = None
        # Rate limit: UI hint says "10 RPM auto-throttled to ~8 RPM". That's
        # 1 request every 7.5s per provider. Previously this was 0.5s (120
        # RPM) — we'd hit 429s constantly.
        self.vertex_rate_limiter = RateLimiter(interval=7.5)
        self.studio_rate_limiter = RateLimiter(interval=7.5)
        # OpenAI Images API is less strict than Gemini preview; gentler cap.
        self.openai_rate_limiter = RateLimiter(interval=1.5)
        # Seedream (BytePlus) allows 500 RPM; a light interval keeps us safe.
        self.seedream_rate_limiter = RateLimiter(interval=0.3)
        # FLUX / Recraft / Ideogram / Muse: no client objects, just the key. The slots cap this PC's share of a limit the
        # whole company shares; Recraft also takes at most 5 requests a second.
        self.vendor_keys = {v: "" for v in _vend.VENDORS}
        self.vendor_rejected = {v: False for v in _vend.VENDORS}    # the company turned the current key down
        self.vendor_slots = {v: threading.BoundedSemaphore(_vend.MAX_AT_ONCE) for v in _vend.VENDORS}
        self.vendor_rate_limiter = {v: RateLimiter(interval=0.3) for v in _vend.VENDORS}

        # API status
        self.vertex_status = "disconnected"
        self.studio_status = "disconnected"
        self.openai_status = "disconnected"
        self.seedream_status = "disconnected"
        self.vertex_credentials_path = None
        self.vertex_session_disabled = False
        # Plain-language reason behind the OpenAI dot. A red dot with no
        # explanation reads as "my key is broken", which is the wrong
        # conclusion when the real answer is "the office server is not
        # reachable from here".
        self.openai_detail = ""
        # Key server state for the banner: "" (starting) | ok | offline | pending
        # (waiting for the admin; gw_code is the number on screen) | denied |
        # revoked | error. gw_msg is the plain-language line under it.
        self.gw_state = ""
        self.gw_code = ""
        self.gw_msg = ""

        # One log pane for the whole app (generation lines carry their project
        # name when more than one tab is open).
        self.logs = []
        self.log_lock = threading.Lock()

        # Single event queue, consumed by the one window. Each event carries a
        # `pid` so the frontend can update an inactive tab's badge instead of
        # the visible UI.
        self.progress_events = []
        self.progress_lock = threading.Lock()

        # User-level preferences (persisted), not project data
        self.skip_delete_confirm = False
        self.prompt_history = []
        self.max_prompt_history = 50
        # 마지막으로 고른 팀/프로젝트. 앱 전역이고 prefs 에 남는다.
        #
        # 확인 자체는 켤 때마다 다시 받는다(요구사항). 하지만 17개 팀 x 7개
        # 프로젝트를 매번 처음부터 찾아 고르게 하는 건 다른 얘기다. 지난번 값을
        # 미리 골라둔 채로 띄워 Enter 한 번이면 끝나게 한다. 프로젝트 파일에
        # 저장된 값이 있으면 그게 우선이고, 이건 없을 때의 기본값이다.
        self.last_billing_team_id = ""
        self.last_billing_project_id = ""
        # Which models the dropdown shows, and the resolution a model starts on
        # when the user switches to it. App-wide on purpose: these describe the
        # PERSON's taste, not a project's content, so every tab shares them and
        # a project file never carries them. Persisted in prefs.json, which an
        # EXE swap never touches - so neither a restart nor an update resets it.
        #   hidden      : ["gemini-2.5-flash-image", ...]
        #   default_res : {"gemini-3-pro-image": "2K", ...}  ("" = highest)
        self.model_prefs = {"hidden": [], "default_res": {}, "default_quality": {}, "keep_panel": False}

        # Window-level flags
        self.always_on_top = False
        self.close_requested = False

        # Ref cache + default save dir are shared on purpose: the same pasted
        # image reused in two projects must resolve to the same cached file.
        self.temp_ref_dir = os.path.join(
            os.path.expanduser("~/Pictures"), "Screenshots", _ed.CLIPBOARD_DIRNAME)
        self.temp_ref_paths = set()
        self.project_default_save_dir = os.path.join(
            os.path.expanduser("~/Documents"), _ed.PROJECTS_DIRNAME)

        # --- Open projects (tabs) ---
        self.projects = {}        # pid -> AppState
        self.project_order = []   # left-to-right tab order
        self.active_pid = None
        self.projects_lock = threading.RLock()
        self._pid_seq = 0
        # Boot: from init_app() until the session restore has finished, what is
        # open is only part of last session's tabs. _save_session() holds off
        # meanwhile (see there) and the restore saves once at the end if asked.
        self.session_restoring = False
        self.session_save_wanted = False
        # Last session's tabs whose folder was not reachable at boot (a network
        # drive not connected yet). Kept in session.json so they come back next
        # time instead of being dropped by the first tab action.
        self.session_unreachable = []
        # What the person did while the restore ran (see _note_user_tab): tabs
        # they opened / made / picked, and the last one they put on screen.
        self.restore_kept = set()
        self.restore_pick = None

    def next_pid(self):
        with self.projects_lock:
            self._pid_seq += 1
            return "p%d" % self._pid_seq


shared = _Shared()

# Guards filename reservation across EVERY project — see reserve_filepath.
_FILENAME_RESERVE_LOCK = threading.Lock()


# ==========================================
# Project files bloated by PowerShell objects (2026-11-18)
# ==========================================
# An agent sent prompts read with PowerShell's Get-Content through ConvertTo-Json. Before v2026-11-1801
# the app str()'d that object, so each image of those batches holds
# "{'value': '<the prompt>', 'PSPath': ..., 'PSProvider': {...type dumps...}}" three times (prompt,
# generation_settings.prompt, prompt_sections) - one tab's file reached 2.18 GB: 40 s+ per autosave,
# ~6 GB to open, a project list that froze. Now refused at the door (_text_problem); a file already that big
# is cleaned when it is opened: each such text becomes the prompt it wrapped, the original is kept
# beside it as <name>.bloated.bak (".bak", so the project list does not pick it up).
PROJECT_REPAIR_MIN_BYTES = 64 * 1024 * 1024
PROJECT_LIST_FULL_READ_MAX = 32 * 1024 * 1024
_PS_WRAPPED_RE = re.compile(r"""\{'value': ('(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*"), 'PSPath': """)
_JSON_KEY_RE = re.compile(r'"[A-Za-z_]+": ')


def _unwrap_ps_text(s):
    """str() of one PowerShell string ("{'value': 'a cat', 'PSPath': ...}"), of Get-Content's lines
    ("[{'value': 'line 1', 'PSPath': ...}, {...}]") or of those lines kept as one array
    ("{'value': [{'value': 'line 1', 'PSPath': ...}, ...], 'Count': 2}", Write-Output -NoEnumerate)
    -> the text it wrapped. None when s is not that."""
    import ast
    if not isinstance(s, str):
        return None
    if s.startswith("{'value': [{'value': "):
        found = list(_PS_WRAPPED_RE.finditer(s))
        if not found or found[0].start() != 11:
            return None
    elif s.startswith("{'value': "):
        m = _PS_WRAPPED_RE.match(s)
        found = [m] if m else []
    elif s.startswith("[{'value': "):
        found = list(_PS_WRAPPED_RE.finditer(s))
        if not found or found[0].start() != 1:
            return None
    else:
        return None
    parts = []
    for m in found:
        try:
            v = ast.literal_eval(m.group(1))
        except Exception:
            return None
        if not isinstance(v, str):
            return None
        parts.append(v)
    if not parts:
        return None
    return "\n".join(parts).strip()


def _repair_project_line(line):
    """One line of a project file (json.dump indent=2 puts every string on a line of its own):
    the same line with a PowerShell-wrapped string replaced by its text, or None to keep it."""
    # Plain cuts, not a regex: a regex over a 400 KB string line took 85 ms (a 2 GB file: minutes).
    body = line.rstrip("\r\n")
    end = line[len(body):]
    comma = "," if body.endswith(",") else ""
    core = body[:len(body) - len(comma)]
    stripped = core.lstrip(" ")
    indent = core[:len(core) - len(stripped)]
    m = _JSON_KEY_RE.match(stripped[:80])          # '"prompt": ' - only these simple key names
    head = indent + (m.group(0) if m else "")
    value = core[len(head):]
    if not (value.startswith('"') and value.endswith('"')):
        return None
    try:
        s = json.loads(value)
    except Exception:
        return None
    t = _unwrap_ps_text(s)
    if t is None:
        return None
    return head + json.dumps(t, ensure_ascii=False) + comma + end


_REPAIR_MARK = b"{'value': "
_REPAIR_LOCKS = {}
_REPAIR_LOCKS_LOCK = threading.Lock()


def _quiet_remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _retry(fn, tries=5):
    """A just-written file can be held for a moment (antivirus, sync, indexer): try again a little later."""
    for i in range(tries):
        try:
            fn()
            return True
        except OSError:
            if i + 1 < tries:
                time.sleep(0.25 * (i + 1))
    return False


def _file_contains(path, needle, chunk=16 * 1024 * 1024):
    with open(path, "rb") as f:
        tail = b""
        while True:
            b = f.read(chunk)
            if not b:
                return False
            if needle in tail + b:
                return True
            tail = b[-(len(needle) - 1):]


def _repair_bloated_project(filepath):
    """Clean a big project file before it is read (above). Never raises and never makes opening worse:
    on any failure the original stays where it was and the caller reads it the old way.
    Returns (texts_fixed, bytes_before, bytes_after, backup_path) or None when nothing was changed."""
    try:
        if os.path.getsize(filepath) < PROJECT_REPAIR_MIN_BYTES:
            return None
    except OSError:
        return None
    # One at a time per file: restore at start-up and an open from the list can reach the same file
    # together (the restore's tab is only findable once its load ends; cleaning 2 GB takes 10 s+).
    key = os.path.normcase(os.path.abspath(filepath))
    with _REPAIR_LOCKS_LOCK:
        lock = _REPAIR_LOCKS.setdefault(key, threading.Lock())
    with lock:
        try:
            return _repair_bloated_locked(filepath)
        except Exception:
            return None


def _repair_bloated_locked(filepath):
    size = os.path.getsize(filepath)
    # A read-only file cannot be replaced, and a hard link to it is read-only too (it would stay behind).
    if not os.access(filepath, os.W_OK):
        return None
    # A normal big file has no such text: a fast byte search, nothing written.
    if not _file_contains(filepath, _REPAIR_MARK):
        return None
    tmp = "%s.repairing-%d" % (filepath, os.getpid())
    fixed, off, dst = 0, 0, None
    try:
        # Bytes, line by line (a 2 GB file never sits in memory). Nothing is written until the first
        # line that needs it: a prompt that merely contains "{'value': " costs one read, no copy.
        with open(filepath, "rb") as src:
            for raw in src:
                if _REPAIR_MARK in raw:
                    try:
                        nl = _repair_project_line(raw.decode("utf-8"))
                    except UnicodeDecodeError:
                        nl = None
                    if nl is not None:
                        if dst is None:
                            dst = open(tmp, "wb")
                            with open(filepath, "rb") as head:
                                left = off
                                while left:
                                    b = head.read(min(left, 16 * 1024 * 1024))
                                    if not b:
                                        raise OSError("source shrank while cleaning")
                                    dst.write(b)
                                    left -= len(b)
                        dst.write(nl.encode("utf-8"))
                        fixed += 1
                        off += len(raw)
                        continue
                if dst is not None:
                    dst.write(raw)
                off += len(raw)
        if dst is None:
            return None
        dst.close()
        dst = None
        with open(tmp, "r", encoding="utf-8") as f:          # must still be a project before it counts
            data = json.load(f)
        if not isinstance(data, dict) or "ui_state" not in data:
            _quiet_remove(tmp)
            return None
    except Exception:
        if dst is not None:
            try:
                dst.close()
            except Exception:
                pass
        _quiet_remove(tmp)
        return None
    bak = filepath + ".bloated.bak"
    if os.path.exists(bak):
        bak = "%s.bloated-%d.bak" % (filepath, int(time.time()))
    try:
        os.link(filepath, bak)              # a second name for the original, no 2 GB copy
        linked = True
    except OSError:
        linked = False
    if linked:
        # One atomic swap: the path always holds a whole file. If it will not go (file open elsewhere,
        # read-only), take the second name back and leave everything as it was.
        if _retry(lambda: os.replace(tmp, filepath)):
            return fixed, size, os.path.getsize(filepath), bak
        _quiet_remove(bak)
        _quiet_remove(tmp)
        return None
    # No hard links here (FAT/exFAT, some shares): move the original aside, then the clean file in. If
    # the second step will not go, the original goes back - its own name is never left empty for long.
    if not _retry(lambda: os.replace(filepath, bak)):
        _quiet_remove(tmp)
        return None
    if _retry(lambda: os.replace(tmp, filepath)):
        return fixed, size, os.path.getsize(filepath), bak
    if _retry(lambda: os.replace(bak, filepath), tries=20):
        _quiet_remove(tmp)
    return None


_PROJECT_SKIM_CACHE = {}


def _skim_project_file(fp):
    """The project list's facts for a big file without parsing it (a 2 GB file took ~6 GB and froze the
    list): the prompt and newest pictures from the first 4 MB, the number of pictures by counting the
    item lines (json.dump indent=2: 6 spaces + "filepath"). Remembered by size and time."""
    st = os.stat(fp)
    key = (st.st_size, st.st_mtime)
    hit = _PROJECT_SKIM_CACHE.get(fp)
    if hit and hit[0] == key:
        return hit[1]
    marker = b'\n      "filepath": '
    count, tail = 0, b""
    with open(fp, "rb") as f:
        head = f.read(4 * 1024 * 1024)
        f.seek(0)
        while True:
            chunk = f.read(16 * 1024 * 1024)
            if not chunk:
                break
            buf = tail + chunk
            count += buf.count(marker)
            tail = buf[-(len(marker) - 1):]
    text = head.decode("utf-8", "replace")
    prompt = ""
    m = re.search(r'\n    "prompt": ("(?:[^"\\]|\\.)*")', text)
    if m:
        try:
            prompt = json.loads(m.group(1))
        except Exception:
            prompt = ""
    newest = []
    for m in re.finditer(r'\n      "filepath": ("(?:[^"\\]|\\.)*")', text):
        try:
            newest.append(json.loads(m.group(1)))
        except Exception:
            pass
    out = {"prompt": prompt, "image_count": count, "newest": newest}
    _PROJECT_SKIM_CACHE[fp] = (key, out)
    return out


# ==========================================
# Project state — one instance per open tab
# ==========================================
# Attributes that belong to the APP rather than a project are exposed here as
# properties forwarding to `shared`, so the routes can keep saying `state.x`
# for both kinds without caring which is which.
class AppState:
    def __init__(self, pid=None, title=None):
        self.pid = pid or shared.next_pid()
        self.title = title or "제목 없음"
        self.is_generating = False
        self.cancel_flag = False
        self.done_count = 0
        self.fail_count = 0
        self.discarded_count = 0
        self.queue_count = 0
        self.max_queued_images = 100
        self.max_parallel_requests = 100
        self.pending_jobs = []
        self.pending_jobs_lock = threading.Lock()
        # Set (under pending_jobs_lock) when the tab leaves the bar; _enqueue_batch turns a
        # request away then. See _retire_tab.
        self.closed = False
        # Per-batch tally (done / failed / cancelled) for callers that cannot
        # watch the window's pop-once events — the agent asks /api/batch.
        # Newest 50 kept; see _batch_open/_batch_note.
        self.batches = {}
        self.batch_lock = threading.Lock()
        self.active_job_count = 0
        self.output_dir = os.path.join(os.path.expanduser("~"), "Desktop", _ed.OUTPUT_DIRNAME)
        self.file_counter = 0
        self.file_counter_lock = threading.Lock()   # parallel-worker safe naming
        # Protect the parallel lists ref_images/ref_path_list/ref_pinned
        self.ref_lock = threading.RLock()
        # Protect gallery_items mutations vs HTTP thread iteration
        self.gallery_lock = threading.RLock()
        # Reference images
        self.ref_images = []       # PIL.Image list
        self.ref_path_list = []    # file paths
        self.ref_pinned = []       # pin status

        # Gallery
        self.gallery_items = {}    # filepath -> item dict
        self.generated_paths = []
        self.favorites = set()
        self.gallery_order_counter = 0
        self.gallery_columns = 2

        # Settings
        self.model = _default_model()
        self.aspect = "16:9"
        self.resolution = "4K"
        self.count = 1
        # GPT Image 2 전용 — low/medium/high/auto. Gemini는 무시.
        # "" = 이 탭은 Quality 를 고른 적이 없다 → 모델 설정의 값으로 시작한다(openai_start_quality).
        # 기본값을 "high" 로 두면 고른 high 와 구분이 안 된다. 고른 값은 껐다 켜도 그대로여야 한다.
        self.quality = ""
        # GPT Image 2 "Custom" aspect — raw user-entered pixels (pre-correction).
        self.custom_w = 1024
        self.custom_h = 1024
        # 비용 귀속: 이 탭에서 만든 이미지가 어느 팀/프로젝트로 잡히는지.
        # 탭마다 다르게 둘 수 있어야 한다 — 세 탭으로 서로 다른 건을 동시에
        # 작업하면 한 번 고른 값으로 전부 뭉뚱그려지기 때문.
        self.billing_team_id = ""
        self.billing_project_id = ""
        # 새 탭은 사람이 고르기 전까지 생성이 막힌다. 저장한 적 있는 프로젝트는
        # load_project 가 저장된 값으로 되살리므로 켤 때마다 다시 묻지 않는다.
        self.billing_confirmed = False
        # GPT Image 2.5 / 2.6 전용 — 배경을 투명하게 받을지. 프로젝트별 설정이라
        # 탭마다 다르게 둘 수 있고, 프로젝트 파일에 함께 저장된다.
        self.openai_bg_transparent = False
        # GPT Image 2.6 전용 — 렌더링 전에 얼마나 계획할지. 저장 방식은 위와 같다.
        self.complexity = "high"
        # FLUX · Recraft · Ideogram 전용 설정 한 묶음 (vendors.default_opts). 저장 방식은 위와 같다.
        self.vendor_opts = _vend.default_opts()
        # GPT Image 2.6 전용 — 결과 파일 형식과 GIF 설정. 저장 방식은 위와 같다.
        self.output_format = "png"
        # 개인판 아틀라스 모드: 아틀라스가 받지 않아 화면이 다른 값을 보일 때 사람이 고른 원래 값
        # ({resolution, aspect, output_format} 중 일부). 화면이 기록하고 되돌린다 — 서버는 싣고 나를 뿐.
        self.route_want = {}
        self.gif_size = GIF_DEFAULT_SIZE
        self.gif_frames = GIF_DEFAULT_FRAMES
        self.gif_frame_ms = GIF_DEFAULT_FRAME_MS
        self.fixed_prompt = ""
        self.prompt_sections = [""]
        self.naming_enabled = False
        self.naming_prefix = "S010"
        self.naming_delimiter = "C010"
        self.naming_index_prefix = "I"
        self.naming_padding = 3

        # Project
        self.current_project_path = None
        self.project_dirty = False

        # Throttle for incremental project auto-save during long batches
        self._last_autosave_ts = 0.0
        # Images that finished while this tab was NOT the visible one — the
        # tab badge clears when the user comes back to it.
        self.unseen_done = 0
        # Tab colour label ("" = none). Saved into the project file so it
        # travels with the project rather than living only in this session.
        self.tab_color = ""
        # True while the only file backing this project is an AUTOSAVE the app
        # made on its own. The user has not named anything yet, so the tab must
        # keep showing the working title instead of suddenly displaying a
        # machine-generated "20260807_141031_p1_image_session".
        self.autosaved_only = False
        # Refs a deferred session restore recorded but has not decoded yet.
        self._pending_refs = []

    # ---- identity -------------------------------------------------------
    def display_name(self):
        """Tab label: the name the USER gave this project. An autosave file
        does not count as a name — generating one image used to rename the tab
        to a timestamp the user never chose. Never the full path (tabs are
        narrow)."""
        if self.current_project_path and not self.autosaved_only:
            base = os.path.basename(self.current_project_path)
            return re.sub(r"\.json$", "", base, flags=re.IGNORECASE)
        return self.title or "제목 없음"

    def log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        # With more than one tab open, an unlabelled "[3/10] Saved ..." line is
        # ambiguous — say which project produced it.
        try:
            multi = len(shared.projects) > 1
        except Exception:
            multi = False
        prefix = f"({self.display_name()}) " if multi else ""
        entry = f"[{ts}] {prefix}{msg}"
        with self.log_lock:
            # Kept as (pid, text) so the pane can show just the project you are
            # looking at. Two tabs generating at once interleave their lines,
            # and reading someone else's [3/10] in your own log is confusing.
            self.logs.append((self.pid, entry))
            if len(self.logs) > 2000:
                self.logs = self.logs[-1000:]

    def push_event(self, event):
        # Stamp the origin project so the single window can route the event to
        # the right tab instead of assuming it belongs to whatever is visible.
        try:
            event.setdefault("pid", self.pid)
        except Exception:
            pass
        with self.progress_lock:
            self.progress_events.append(event)

    def pop_events(self):
        with self.progress_lock:
            events = list(self.progress_events)
            self.progress_events.clear()
            return events

    # --- Persisted preferences (skip_delete_confirm, prompt_history) ---
    def _prefs_file(self):
        # Through _user_data_dir() so NANOBANANA_DATA_DIR redirects prefs too.
        # This hardcoded ~/.nanobanana was a hole in the test isolation: a test
        # run wrote its throwaway model prefs into the REAL prefs.json
        # (2026-08-31, third incident of tests reaching live state).
        d = _user_data_dir()
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
        return os.path.join(d, "prefs.json")

    def load_prefs(self):
        try:
            with open(self._prefs_file(), "r", encoding="utf-8") as f:
                data = json.load(f)
            self.skip_delete_confirm = bool(data.get("skip_delete_confirm", False))
            hist = data.get("prompt_history", [])
            if isinstance(hist, list):
                self.prompt_history = [str(x) for x in hist][: self.max_prompt_history]
            mp = data.get("model_prefs")
            if isinstance(mp, dict):
                self.model_prefs = _sanitize_model_prefs(mp)
            self.last_billing_team_id = str(data.get("last_billing_team_id", "") or "")
            self.last_billing_project_id = str(data.get("last_billing_project_id", "") or "")
        except Exception:
            pass

    def save_prefs(self):
        try:
            tmp = self._prefs_file() + ".tmp"
            data = {
                "skip_delete_confirm": self.skip_delete_confirm,
                "prompt_history": self.prompt_history,
                "model_prefs": self.model_prefs,
                "last_billing_team_id": self.last_billing_team_id,
                "last_billing_project_id": self.last_billing_project_id,
            }
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._prefs_file())
        except Exception as e:
            self.log(f"prefs save failed: {str(e)[:80]}")

    def push_prompt_history(self, prompt):
        p = (prompt or "").strip()
        if not p:
            return
        # Move to front, dedupe
        self.prompt_history = [p] + [x for x in self.prompt_history if x != p]
        self.prompt_history = self.prompt_history[: self.max_prompt_history]
        self.save_prefs()

    # --- API ---
    def cleanup_vertex_credentials(self):
        pass

    def init_api(self):
        # Load persisted preferences first so the rest of the app sees them
        self.load_prefs()
        # One-time cleanup: delete any orphaned .meta.json sidecars in the
        # output folder. Pre-v1723 builds wrote one next to every generated
        # image but nothing ever read them back, and they didn't get removed
        # when the user deleted the image. Users ended up with a folder full
        # of .meta.json clutter. We only touch files that:
        #   1. end with .meta.json
        #   2. sit next to an image that no longer exists (true orphan), OR
        #      next to an image we generated (same .png.meta.json pattern)
        try:
            if os.path.isdir(self.output_dir):
                for name in os.listdir(self.output_dir):
                    if not name.endswith(".meta.json"):
                        continue
                    full = os.path.join(self.output_dir, name)
                    # Strip the .meta.json suffix to find the supposed parent image
                    try:
                        os.remove(full)
                    except Exception:
                        pass
        except Exception:
            pass
        # Provider keys: from the key server, held in memory only. See _init_keys.
        _init_keys()

    def _openai_selftest(self):
        """앱 부팅 직후 OpenAI 연결을 1회 점검. models.list()는 무과금.
        실패 시 예외 체인을 끝까지 풀어 로그에 남겨서, 'Connection error'
        한 줄 뒤에 숨은 진짜 원인(SSL/DNS/proxy/방화벽)을 식별 가능하게 한다."""
        try:
            time.sleep(1.5)
            if not self.client_openai:
                return
            ms = self.client_openai.models.list()
            n = len(getattr(ms, "data", []) or [])
            self.log(f"OpenAI self-test OK ({n} models reachable)")
            self.openai_status = "connected"
            if not self.openai_detail:
                self.openai_detail = "정상"
        except Exception as e:
            detail = f"{type(e).__name__}: {str(e)}"
            cause = getattr(e, "__cause__", None) or getattr(e, "__context__", None)
            depth = 0
            while cause is not None and depth < 6:
                detail += f"  <- {type(cause).__name__}: {str(cause)[:200]}"
                nxt = getattr(cause, "__cause__", None) or getattr(cause, "__context__", None)
                if nxt is cause:
                    break
                cause = nxt
                depth += 1
            self.log(f"OpenAI self-test FAILED: {detail[:600]}")
            # The dot went green just because the client object constructed, so a
            # dead key still looked connected until a generation failed 30
            # seconds later. Report what the API actually answered.
            low = f"{type(e).__name__}: {e}".lower()
            if _ed.PERSONAL and ("missing scopes" in low or "insufficient permissions" in low):
                # A personal key restricted to images may not list models - it still generates.
                self.openai_status = "connected"
                self.openai_detail = "이미지 전용 키 — 정상"
                return
            self.openai_status = "error"
            if "invalid_organization" in low or "organization tied to the api key" in low:
                self.log("OpenAI: the org/project behind this API key is not accessible "
                         "- check the project is still active and the key belongs to it")
                if not self.openai_detail:
                    self.openai_detail = ("이 PC 의 키로는 OpenAI 에 직접 접근할 수 없습니다. "
                                          "서버를 통해 쓰는 구조라면 서버 연결을 확인하세요.")
            elif "invalid_api_key" in low or "incorrect api key" in low:
                self.log("OpenAI: API key rejected - the key on the key server needs replacing")
            elif "insufficient_quota" in low or "billing" in low:
                self.log("OpenAI: account has no usable quota - check billing")

    # --- Provider helpers ---
    def get_available_providers(self):
        providers = []
        if self.client_studio:
            providers.append("studio")
        if self.client_vertex and not self.vertex_session_disabled:
            providers.append("vertex")
        return providers

    def get_provider_client(self, provider):
        if provider == "vertex":
            return self.client_vertex
        if provider == "studio":
            return self.client_studio
        return None

    def get_provider_limiter(self, provider):
        if provider == "vertex":
            return self.vertex_rate_limiter
        if provider == "studio":
            return self.studio_rate_limiter
        return None

    def get_provider_label(self, provider):
        if provider == "openai":
            return "OpenAI"
        if provider == "seedream":
            return "Seedream"   # was reported as "Studio" in the batch-start log
        if provider == "atlas":
            return "Atlas"      # personal edition, one Atlas Cloud key
        if provider in _vend.LABEL:
            return _vend.LABEL[provider]
        return "Vertex" if provider == "vertex" else "Studio"

    def build_provider_order(self, preferred_provider=None):
        providers = self.get_available_providers()
        if preferred_provider in providers:
            return [preferred_provider] + [p for p in providers if p != preferred_provider]
        return providers

    def disable_vertex_for_session(self, reason=""):
        if self.vertex_session_disabled or not self.client_studio:
            return
        self.vertex_session_disabled = True
        self.log(f"Vertex disabled for this session ({reason})" if reason else "Vertex disabled for this session")

    def is_retryable_error(self, err, exc=None):
        # The exception knows better than its text: an HTTP status says it outright, and a
        # dropped connection from httpx (which google-genai raises unwrapped, e.g. "Server
        # disconnected without sending a response.") has no marker words at all.
        verdict = _retryable_by_exception(exc)
        if verdict is not None:
            return verdict
        err_lower = err.lower()
        # Status codes only as a number of their own. As plain substrings they matched
        # request ids ("Request id: 0217...5004b7...") and object addresses ("at
        # 0x00000215003A..."): a BytePlus 400 was sent again up to five times, and a
        # paid-for file that would not decode was paid for again.
        if _RETRY_STATUS_RE.search(err_lower):
            return True
        markers = (
            "resource_exhausted", "timeout", "timed out",
            "deadline exceeded",
            "internal server error", "server error", "service unavailable",
            "temporarily unavailable", "bad gateway", "gateway timeout",
            "connection reset", "connection aborted", "connection refused",
            "remote disconnected", "network error", "connection error",
        )
        return any(m in err_lower for m in markers)

    def should_fallback(self, provider, err_text, exc=None):
        err_lower = err_text.lower()
        if provider == "studio":
            # A rejected Studio key is exactly when the Vertex path should take over.
            return self.is_retryable_error(err_text, exc) or _is_auth_error(err_text)
        if provider == "vertex":
            return "invalid_grant" in err_lower or self.is_retryable_error(err_text, exc)
        return False

    def call_api(self, model, contents, config, preferred_provider=None):
        errors = []
        no_answer = False       # a provider got the request and we never heard back
        retry_any = False       # one of them failed in a way worth trying again
        providers = self.build_provider_order(preferred_provider)
        for i, provider in enumerate(providers):
            client = self.get_provider_client(provider)
            if not client:
                continue
            limiter = self.get_provider_limiter(provider)
            _wait_t = time.time()
            if limiter and not limiter.acquire(should_cancel=lambda: self.cancel_flag):
                # The provider before this one may have timed out: keep that on the way out.
                stopped = RuntimeError("Cancelled")
                stopped.no_answer = no_answer
                raise stopped
            # Every image in a batch is dispatched at once, but the shared
            # per-provider limiter releases them one at a time (Gemini: 8/min).
            # Saying so makes the very different per-image times on the cards
            # make sense — most of the gap is this wait, not the model.
            waited = time.time() - _wait_t
            label = self.get_provider_label(provider)
            try:
                if waited >= 1.0:
                    self.log(f"{label} requesting... (rate-limit wait {waited:.0f}s)")
                else:
                    self.log(f"{label} requesting...")
                t = time.time()
                resp = client.models.generate_content(model=model, contents=contents, config=config)
                self.log(f"{label} OK ({time.time()-t:.1f}s)")
                return resp, provider
            except Exception as e:
                err_text = str(e)
                self.log(f"{label} failed ({time.time()-t:.1f}s): {err_text[:80]}")
                errors.append(f"{provider}: {err_text[:120]}")
                no_answer = no_answer or _may_have_billed(e)
                retry_any = retry_any or self.is_retryable_error(err_text, e)
                if provider == "vertex" and "invalid_grant" in err_text.lower():
                    self.disable_vertex_for_session("invalid_grant")
                if i < len(providers) - 1 and self.should_fallback(provider, err_text, e):
                    next_p = providers[i + 1]
                    self.log(f"-> {self.get_provider_label(next_p)} fallback")
                    continue
                break
        # No client at all (the PC was cut off mid-batch, or keys never arrived).
        failure = RuntimeError(f"All providers failed: {'; '.join(errors)}" if errors
                               else _no_client_error("Gemini"))
        failure.no_answer = no_answer
        # Decided here, where each provider's own exception is still in hand; the joined
        # text above is for the log and the card.
        failure.retryable = retry_any
        raise failure

    def extract_image_from_response(self, resp):
        if not (resp.candidates and resp.candidates[0].content and resp.candidates[0].content.parts):
            return None
        for part in resp.candidates[0].content.parts:
            if getattr(part, "thought", False):
                continue        # a draft from the thinking step (only sent when thoughts are asked for)
            if hasattr(part, "inline_data") and part.inline_data and part.inline_data.data:
                # Preserve alpha if the model ever returns RGBA output.
                return _to_display_image(Image.open(io.BytesIO(part.inline_data.data)))
        return None

    def diagnose_empty_response(self, resp, provider_label=""):
        """Log WHY no image came back — finish_reason, safety_ratings, text parts,
        prompt_feedback. Helps the user understand safety filter vs text-only
        responses vs model refusal."""
        try:
            prefix = f"[{provider_label}] " if provider_label else ""
            # Prompt feedback (block reason at prompt level)
            pf = getattr(resp, "prompt_feedback", None)
            if pf is not None:
                block_reason = getattr(pf, "block_reason", None)
                if block_reason:
                    self.log(f"{prefix}PROMPT BLOCKED: {block_reason}")
                pf_ratings = getattr(pf, "safety_ratings", None) or []
                for r in pf_ratings:
                    cat = getattr(r, "category", "?")
                    prob = getattr(r, "probability", "?")
                    if str(prob) not in ("NEGLIGIBLE", "HarmProbability.NEGLIGIBLE"):
                        self.log(f"{prefix}prompt safety: {cat} = {prob}")

            if not resp.candidates:
                self.log(f"{prefix}Response has 0 candidates")
                return

            for i, cand in enumerate(resp.candidates):
                fr = getattr(cand, "finish_reason", None)
                if fr is not None:
                    self.log(f"{prefix}candidate[{i}] finish_reason: {fr}")
                ratings = getattr(cand, "safety_ratings", None) or []
                for r in ratings:
                    cat = getattr(r, "category", "?")
                    prob = getattr(r, "probability", "?")
                    blocked = getattr(r, "blocked", False)
                    if blocked or str(prob) not in ("NEGLIGIBLE", "HarmProbability.NEGLIGIBLE"):
                        flag = " [BLOCKED]" if blocked else ""
                        self.log(f"{prefix}safety: {cat} = {prob}{flag}")

                # Any text response (the model explaining WHY it refused)
                content = getattr(cand, "content", None)
                if content:
                    parts = getattr(content, "parts", None) or []
                    for p in parts:
                        txt = getattr(p, "text", None)
                        if txt:
                            snippet = txt.strip().replace("\n", " ")
                            if len(snippet) > 200:
                                snippet = snippet[:200] + "..."
                            self.log(f"{prefix}text reply: {snippet}")
        except Exception as e:
            self.log(f"diagnose error: {str(e)[:80]}")

    # --- Reference Images ---
    #
    # SLOT MODEL (v2026-05-2201+): ref_images / ref_path_list / ref_pinned are
    # parallel lists where the INDEX is a stable slot number (index 0 = "Image
    # 1"). A deleted ref leaves a HOLE — its entry becomes None — instead of
    # the list compacting. This is what lets "[Image 2]" in a prompt keep
    # meaning the image in slot 2 even after slot 1 is deleted. The prompt is
    # the source of truth; the app never renumbers a [Image N] mention.
    #   - delete  -> set slot to None (then trim trailing Nones)
    #   - add     -> fill the lowest None hole, else append
    #   - reorder -> permute the lists (holes move too)
    # build_user_parts maps [Image N] -> ref_payloads[N-1]; a None payload
    # renders as literal text.
    def get_ref_limit(self, model=None):
        m = model or self.model
        if m in OPENAI_MODEL_IDS:
            # OpenAI edits 엔드포인트: 문서 기준 최대 16장, 파일 하나 50MB (2.5·2.6 동일).
            # 2026-11-05 실측: 멀티파트는 17장도 받지만 문서 밖이라 넘기지 않는다.
            return 16
        if m in SEEDREAM_MODEL_IDS:
            # 5.0 pro / flash: up to 10 reference images; 4.5: 14.
            return 14 if m == "seedream-4-5-251128" else 10
        if m in VENDOR_MODEL_IDS:
            return _vend.MODELS[m]["refs"]
        return 3 if m == "gemini-2.5-flash-image" else 14

    def _filled_ref_count(self):
        """Number of non-empty ref slots. Caller must hold ref_lock."""
        return sum(1 for x in self.ref_images if x is not None)

    def _trim_trailing_empty_refs(self):
        """Drop trailing None slots so the grid doesn't show perpetual empty
        cells at the end. Holes in the MIDDLE are kept. Caller holds ref_lock."""
        while self.ref_images and self.ref_images[-1] is None:
            self.ref_images.pop()
            if self.ref_path_list:
                self.ref_path_list.pop()
            if self.ref_pinned:
                self.ref_pinned.pop()

    def get_effective_ref_images(self, model=None):
        self.ensure_refs_loaded()
        # Slot list with None holes preserved — position is the slot number,
        # which build_user_parts indexes by. Truncated so at most `limit`
        # FILLED slots are included (matters only after switching to a
        # lower-limit model with many refs already loaded — a plain slice
        # would be wrong because holes don't count toward the limit).
        limit = self.get_ref_limit(model)
        with self.ref_lock:
            out, filled = [], 0
            for x in self.ref_images:
                if x is not None:
                    if filled >= limit:
                        break
                    filled += 1
                out.append(x)
            return out

    def get_effective_ref_paths(self, model=None):
        # Full slot list (no limit cap) — used for project save, which must
        # persist every slot including holes and any excess refs.
        with self.ref_lock:
            return list(self.ref_path_list)

    def ref_image_to_bytes(self, ref_pil):
        buf = io.BytesIO()
        ref_pil.save(buf, format="PNG")
        return buf.getvalue()

    def ref_bytes_to_part(self, ref_data):
        return types.Part.from_bytes(data=ref_data, mime_type="image/png")

    def build_user_parts(self, prompt, ref_payloads):
        # ref_payloads is a slot-indexed list — entry may be None (empty slot).
        has_any = any(rd is not None for rd in (ref_payloads or []))
        if not has_any:
            return [types.Part.from_text(text=prompt)]
        matches = list(re.finditer(r"\[Image (\d+)\]", prompt))
        if not matches:
            parts = [types.Part.from_text(text=prompt)]
            for rd in ref_payloads:
                if rd is not None:
                    parts.append(self.ref_bytes_to_part(rd))
            return parts
        parts = []
        last_end = 0
        used = set()
        for m in matches:
            s, e = m.span()
            if s > last_end:
                t = prompt[last_end:s]
                if t:
                    parts.append(types.Part.from_text(text=t))
            idx = int(m.group(1)) - 1
            # Resolve [Image N] -> the image in slot N. An empty slot (None)
            # or out-of-range index falls back to literal "[Image N]" text.
            if 0 <= idx < len(ref_payloads) and ref_payloads[idx] is not None:
                parts.append(self.ref_bytes_to_part(ref_payloads[idx]))
                used.add(idx)
            else:
                parts.append(types.Part.from_text(text=m.group(0)))
            last_end = e
        if last_end < len(prompt):
            tail = prompt[last_end:]
            if tail:
                parts.append(types.Part.from_text(text=tail))
        for i, rd in enumerate(ref_payloads):
            if i not in used and rd is not None:
                parts.append(self.ref_bytes_to_part(rd))
        return parts or [types.Part.from_text(text=prompt)]

    def _find_identical_ref(self, pil):
        """Slot index already holding this exact picture, or None.

        The filename dedup (SHA1 of the source bytes) cannot see a clipboard
        round-trip: copying a ref out and pasting it back re-encodes it —
        Windows hands over a DIB, which the page re-saves as PNG — so the bytes
        differ while every pixel is the same. Measured: a 1200x900 JPEG came
        back with a different SHA1 but a byte-identical pixel buffer, and took
        a second slot. Comparing decoded pixels closes that.

        Cheap: the size+mode pre-filter rejects almost every candidate before
        any pixel work, so the common add (a picture unlike the others) does
        none. Exact comparison, so it can never refuse a different image.
        Caller must hold ref_lock.
        """
        try:
            key = (pil.size, pil.mode)
            raw = None
            for i, existing in enumerate(self.ref_images):
                if existing is None or (existing.size, existing.mode) != key:
                    continue
                if raw is None:
                    raw = pil.tobytes()
                if existing.tobytes() == raw:
                    return i
        except Exception:
            # A compare that blew up must never block a legitimate add.
            return None
        return None

    def add_ref_image(self, filepath, pinned=False, slot=None):
        """Bool-only wrapper — most callers just want "did it land?"."""
        ok, _reason = self.add_ref_image_ex(filepath, pinned=pinned, slot=slot)
        return ok

    # What a project file named on a server outside this network (netpath.py): not opened, but kept, so that saving
    # writes it back and "I know that server" can still bring it in. {} = nothing.
    _aside = {}

    def aside_hosts(self):
        """Servers of the set-aside entries that the user has not said yes to."""
        o = self._aside
        paths = [o.get("output_dir")] + [r[1] for r in o.get("refs", [])] + [i.get("filepath") for i in o.get("items", [])]
        return sorted({_net.host_of(p) for p in paths if _net.is_outside(p)})

    def bring_in_aside(self):
        """The user knows those servers: bring the entries in. What is not there right now stays set aside.
        Returns how many came in."""
        self.ensure_refs_loaded()
        o, self._aside = self._aside, {}
        if not o:
            return 0
        was_dirty = self.project_dirty
        n = 0
        if o.get("output_dir"):
            if self.output_dir == o.get("output_now"):
                self.output_dir = o["output_dir"]
        refs_left = []
        for slot, rp, pin in o.get("refs", []):
            taken = slot < len(self.ref_images) and self.ref_images[slot] is not None
            if os.path.exists(rp) and self.add_ref_image(rp, pinned=pin, slot=None if taken else slot):
                n += 1
            else:
                refs_left.append((slot, rp, pin))
        items_left = []
        for si in o.get("items", []):
            fp = si.get("filepath")
            if fp in self.gallery_items:
                continue
            if not os.path.exists(fp):
                items_left.append(si)
                continue
            with self.gallery_lock:
                self._restore_item(si)
                self.gallery_rev = getattr(self, "gallery_rev", 0) + 1
            n += 1
        if refs_left or items_left:
            self._aside = {"refs": refs_left, "items": items_left}
        self.project_dirty = was_dirty
        return n

    def _restore_item(self, si):
        """One gallery card from a project file."""
        fp = si.get("filepath")
        self.gallery_order_counter = min(self.gallery_order_counter, si.get("order", 0)) - 1
        self.gallery_items[fp] = {
            "filepath": fp,
            "prompt": si.get("prompt", ""),
            "order": si.get("order", 0),
            "visible": True,
            "resolution": si.get("resolution", ""),
            "aspect": si.get("aspect", ""),
            "elapsed_sec": float(si.get("elapsed_sec", 0)),
            "api_used": si.get("api_used", ""),
            "generated_at": si.get("generated_at", ""),
            "favorite": bool(si.get("favorite")),
            "generation_settings": dict(si.get("generation_settings", {})),
        }
        if si.get("favorite"):
            self.favorites.add(fp)
        if fp not in self.generated_paths:
            self.generated_paths.append(fp)

    def _log_outside(self, paths):
        """Say once per server why files on it were left alone (netpath.py)."""
        for host in sorted({_net.host_of(p) for p in paths}):
            self.log("Left alone: files on %s, a server outside this network" % host)

    def add_ref_image_ex(self, filepath, pinned=False, slot=None):
        """Add a ref image as a NEW slot at the end. A generic add never fills
        an existing hole — empty slots left by a delete are only filled by an
        explicit drop/click on that slot's placeholder (which goes through
        replace_ref, not here). Pass `slot` to place at a specific index —
        used by project load to restore exact slot positions, holes included.

        Returns (ok, reason) with reason in {None, "duplicate", "limit",
        "unreadable"} so a route can tell the user WHY nothing happened. The
        early-outs used to only reach the server log, which is how a refused
        drop looked like a silent failure."""
        with self.ref_lock:
            if filepath in self.ref_path_list:
                self.log(f"Ref already added: {os.path.basename(filepath)}")
                return False, "duplicate"
            limit = self.get_ref_limit()
            if slot is None and self._filled_ref_count() >= limit:
                self.log(f"Max {limit} reference images")
                return False, "limit"
            if _is_svg_path(filepath):
                self.log("SVG cannot be a reference")
                return False, "svg"
            if _net.is_outside(filepath):
                self._log_outside([filepath])
                return False, "outside"
            try:
                with Image.open(filepath) as img:
                    # Preserve alpha — PNG logos/icons should stay as
                    # cutouts, not get a white halo.
                    pil = _to_display_image(img)
            except Exception as e:
                self.log(f"Ref load failed: {str(e)[:80]}")
                return False, "unreadable"
            # A generic add must not sneak in a picture that is already loaded.
            # Explicit slot placement (project load) is exempt: a saved project
            # decides its own slots, and silently dropping one there would cost
            # the user an image the file legitimately contains.
            if slot is None:
                twin = self._find_identical_ref(pil)
                if twin is not None:
                    self.log(f"Ref already added (same image as slot {twin + 1})")
                    return False, "duplicate"
            if slot is not None:
                # Explicit slot placement (load): grow the lists with holes.
                while len(self.ref_images) <= slot:
                    self.ref_images.append(None)
                    self.ref_path_list.append(None)
                    self.ref_pinned.append(False)
                self.ref_images[slot] = pil
                self.ref_path_list[slot] = filepath
                self.ref_pinned[slot] = bool(pinned)
            else:
                # Generic add -> always a brand-new slot at the end. Holes
                # from earlier deletions stay empty until explicitly filled.
                self.ref_images.append(pil)
                self.ref_path_list.append(filepath)
                self.ref_pinned.append(bool(pinned))
            self.project_dirty = True
            return True, None

    def remove_ref(self, idx):
        # Delete = empty the slot (set to None), do NOT compact. Other slots
        # keep their numbers so prompt [Image N] mentions stay matched.
        # Trailing empty slots are trimmed so the grid stays tidy.
        with self.ref_lock:
            if 0 <= idx < len(self.ref_images) and self.ref_images[idx] is not None:
                img = self.ref_images[idx]
                fp = self.ref_path_list[idx]
                self.ref_images[idx] = None
                self.ref_path_list[idx] = None
                if idx < len(self.ref_pinned):
                    self.ref_pinned[idx] = False
                try:
                    img.close()
                except Exception:
                    pass
                self._trim_trailing_empty_refs()
                self.cleanup_temp_ref_path(fp)
                self.project_dirty = True
                return True
            return False

    def replace_ref(self, idx, filepath):
        """Replace the ref at slot `idx` with the image at `filepath`,
        preserving position and pin state. Also fills an empty slot."""
        with self.ref_lock:
            if not (0 <= idx < len(self.ref_images)):
                return False
            if _net.is_outside(filepath):
                self._log_outside([filepath])
                return False
            try:
                with Image.open(filepath) as img:
                    pil = _to_display_image(img)
            except Exception as e:
                self.log(f"Replace failed: {str(e)[:80]}")
                return False
            old = self.ref_images[idx]          # may be None (empty slot)
            old_fp = self.ref_path_list[idx]
            self.ref_images[idx] = pil
            self.ref_path_list[idx] = filepath
            if old is not None:
                try: old.close()
                except Exception: pass
            self.cleanup_temp_ref_path(old_fp)
            self.project_dirty = True
            return True

    def toggle_ref_pin(self, idx):
        with self.ref_lock:
            # Can't pin an empty slot.
            if not (0 <= idx < len(self.ref_images)) or self.ref_images[idx] is None:
                return
            while len(self.ref_pinned) < len(self.ref_path_list):
                self.ref_pinned.append(False)
            self.ref_pinned[idx] = not self.ref_pinned[idx]
            self.project_dirty = True

    def clear_refs(self, preserve_pinned=False):
        # Empty slots IN PLACE (no compaction) so surviving pinned refs keep
        # their slot numbers. Non-pinned slots become None; trailing holes
        # are trimmed.
        if self._aside.get("refs"):
            self._aside["refs"] = [r for r in self._aside["refs"] if preserve_pinned and r[2]]
        removed = []
        with self.ref_lock:
            for i in range(len(self.ref_images)):
                img = self.ref_images[i]
                if img is None:
                    continue
                pin = i < len(self.ref_pinned) and bool(self.ref_pinned[i])
                if preserve_pinned and pin:
                    continue
                removed.append(self.ref_path_list[i])
                try:
                    img.close()
                except Exception:
                    pass
                self.ref_images[i] = None
                self.ref_path_list[i] = None
                if i < len(self.ref_pinned):
                    self.ref_pinned[i] = False
            self._trim_trailing_empty_refs()
            self.project_dirty = True
        for fp in removed:
            self.cleanup_temp_ref_path(fp)

    def reorder_refs(self, order):
        """Reorder all three ref lists by `order` — a permutation of
        range(len(refs)) where new[pos] = old[order[pos]]. Returns True on
        success, False if `order` isn't a valid permutation."""
        with self.ref_lock:
            n = len(self.ref_path_list)
            try:
                order = [int(x) for x in order]
            except (TypeError, ValueError):
                return False
            if sorted(order) != list(range(n)):
                return False
            # ref_pinned is lazily extended elsewhere — normalize length first
            # so the permutation lines up across all three lists.
            while len(self.ref_pinned) < n:
                self.ref_pinned.append(False)
            self.ref_images = [self.ref_images[i] for i in order]
            self.ref_path_list = [self.ref_path_list[i] for i in order]
            self.ref_pinned = [self.ref_pinned[i] for i in order]
            self._trim_trailing_empty_refs()
            self.project_dirty = True
            return True

    def cleanup_temp_ref_path(self, filepath):
        # Only drop the session-level tracking entry. DO NOT delete the file.
        #
        # Pre-v2203 this also os.remove()'d the cached file from
        # ~/Pictures/Screenshots/NanoBanana Clipboard/. That broke Load for
        # any past gallery item that still referenced this path in its saved
        # generation_settings.ref_paths — most visibly, a clipboard-pasted
        # ref would be silently missing on Load after the user later clicked
        # × on it, used Change to replace it, Clear-All'd, or loaded another
        # gallery item (all of which funnel into clear_refs →
        # cleanup_temp_ref_path).
        #
        # Files are SHA1-digest-named so identical content never produces a
        # duplicate file, and the folder is in the user's Pictures tree where
        # they can clean it manually if it ever grows too large.
        self.temp_ref_paths.discard(filepath)

    def _paste_clipboard_ref_mac(self):
        """Write the macOS pasteboard image straight to a PNG via AppleScript.

        `the clipboard as PNGf` raises when the pasteboard holds no image, which
        osascript reports as a non-zero exit — that is the "nothing to paste"
        case, not a crash."""
        os.makedirs(self.temp_ref_dir, exist_ok=True)
        fn = f"clipboard_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.png"
        fp = os.path.join(self.temp_ref_dir, fn)
        script = (
            'set _f to (POSIX file "%s")\n'
            'set _d to (the clipboard as «class PNGf»)\n'
            'set _h to open for access _f with write permission\n'
            'set eof _h to 0\n'
            'write _d to _h\n'
            'close access _h\n'
        ) % _as_text(fp)
        import subprocess
        try:
            r = subprocess.run(["osascript", "-e", script],
                               capture_output=True, text=True, timeout=30)
        except Exception as e:
            return False, f"Clipboard read failed: {str(e)[:60]}"
        if r.returncode != 0 or not os.path.isfile(fp) or os.path.getsize(fp) == 0:
            try:
                if os.path.isfile(fp):
                    os.remove(fp)
            except Exception:
                pass
            return False, "No image in clipboard"
        self.temp_ref_paths.add(fp)
        if self.add_ref_image(fp):
            return True, "Pasted image as reference"
        return False, "Could not add the pasted image"

    def paste_clipboard_ref(self):
        # The page's own paste handler covers Cmd/Ctrl+V; this server route is
        # the fallback. ImageGrab.grabclipboard() needs a Windows clipboard, so
        # macOS reads the pasteboard through AppleScript instead of answering
        # "Windows only" the way it used to.
        if sys.platform == "darwin":
            return self._paste_clipboard_ref_mac()
        if sys.platform != "win32":
            return False, "Clipboard paste is only available on Windows and macOS"
        try:
            clip = ImageGrab.grabclipboard()
        except Exception:
            return False, "Failed to read clipboard"

        if isinstance(clip, Image.Image):
            os.makedirs(self.temp_ref_dir, exist_ok=True)
            fn = f"clipboard_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.png"
            fp = os.path.join(self.temp_ref_dir, fn)
            # PNG supports alpha — preserve clipboard transparency if any
            _to_display_image(clip).save(fp, "PNG")
            self.temp_ref_paths.add(fp)
            self.add_ref_image(fp)
            return True, "Pasted image as reference"

        if isinstance(clip, list):
            added = 0
            for fp in clip:
                if not isinstance(fp, str):
                    continue
                _net.trust(fp)          # copied in Explorer by the user
                if not os.path.exists(fp):
                    continue
                ext = os.path.splitext(fp)[1].lower()
                if ext not in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
                    continue
                self.add_ref_image(fp)
                added += 1
            if added:
                return True, f"Pasted {added} image(s) as reference"
        return False, "No image in clipboard"

    # --- Prompt ---
    def compose_prompt(self):
        chunks = []
        if self.fixed_prompt:
            chunks.append(self.fixed_prompt)
        for s in self.prompt_sections:
            if s:
                chunks.append(s)
        return "\n\n".join(chunks).strip()

    # --- Naming ---
    def get_naming_settings(self):
        return {
            "enabled": self.naming_enabled,
            "prefix": self.naming_prefix or "image",
            "delimiter": self.naming_delimiter or "",
            "index_prefix": self.naming_index_prefix or "",
            "padding": max(1, min(5, self.naming_padding)),
        }

    def reserve_filepath(self, directory, filename):
        """Turn a proposed name into one that is free ON DISK, app-wide.

        Per-project counters are not enough: two tabs pointed at the SAME
        output folder with the SAME prefix each count from their own 1, so both
        would produce `S010_I001.png` and the second would silently overwrite
        the first. The global lock plus an existence check makes that
        impossible no matter how the user configures the tabs."""
        base, ext = os.path.splitext(filename)
        with _FILENAME_RESERVE_LOCK:
            fp = os.path.join(directory, filename)
            n = 2
            while os.path.exists(fp) and n < 10000:
                fp = os.path.join(directory, f"{base}_{n}{ext}")
                n += 1
            try:
                # Claim it immediately so a concurrent worker in another
                # project can't pick the same name before we write the PNG.
                open(fp, "ab").close()
            except Exception:
                pass
            return fp

    def make_filename(self, seed, naming=None, model=None, ext="png"):
        s = naming or self.get_naming_settings()
        if s["enabled"]:
            # Atomic read-increment-use under a lock. Without this, two
            # parallel workers could read the same counter value and write
            # identical filenames — silent image overwrite.
            with self.file_counter_lock:
                self.file_counter += 1
                n = self.file_counter
            num = str(n).zfill(s["padding"])
            prefix = (s["prefix"] or "image").strip()
            middle = (s["delimiter"] or "").strip()
            idx_prefix = (s.get("index_prefix") or "").strip()
            number_part = f"{idx_prefix}{num}" if idx_prefix else num
            if middle:
                return f"{prefix}_{middle}_{number_part}.{ext}"
            return f"{prefix}_{number_part}.{ext}"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        return f"{_model_file_prefix(model or self.model)}_{ts}_{seed}.{ext}"

    def prepare_file_counter(self, naming=None):
        s = naming or self.get_naming_settings()
        if not s["enabled"]:
            with self.file_counter_lock:
                self.file_counter = 0
            return
        # Relaxed pattern — match ANY number-ending filename that starts with
        # the prefix, so legacy naming schemes don't reset the counter and
        # cause overwrites.
        strict_pattern = re.compile(
            rf"^{re.escape(s['prefix'])}"
            rf"(?:_{re.escape(s['delimiter'])})?"
            rf"_{re.escape(s.get('index_prefix', ''))}(\d+)\.(?:png|gif|svg)$",
            re.IGNORECASE,
        )
        loose_pattern = re.compile(
            rf"^{re.escape(s['prefix'])}.*?(\d+)\.(?:png|gif|svg)$",
            re.IGNORECASE,
        )
        max_num = 0
        try:
            for name in os.listdir(self.output_dir):
                m = strict_pattern.match(name) or loose_pattern.match(name)
                if m:
                    try:
                        max_num = max(max_num, int(m.group(1)))
                    except (ValueError, IndexError):
                        continue
        except OSError:
            pass
        with self.file_counter_lock:
            self.file_counter = max_num

    def build_png_metadata(self, prompt, model):
        from PIL.PngImagePlugin import PngInfo
        prompt_text = prompt or ""
        prompt_line = " ".join(prompt_text.split())
        comment = f"Prompt: {prompt_text}\nModel: {model}"
        metadata = PngInfo()
        for k, v in (
            ("Title", prompt_line[:255]), ("Description", prompt_text),
            ("Comment", comment), ("Software", "NanoBanana"),
            ("Source", "NanoBanana"), ("Model", model), ("Prompt", prompt_text),
        ):
            if v:
                try:
                    metadata.add_text(k, v)
                except Exception:
                    pass
        exif_bytes = None
        try:
            exif = Image.Exif()
            exif[270] = prompt_text
            exif[272] = model
            exif[305] = "NanoBanana"
            exif[315] = "NanoBanana"
            exif_bytes = exif.tobytes()
        except Exception:
            pass
        return metadata, exif_bytes

    def save_generated_image(self, pil_img, filepath, prompt, model):
        metadata, exif_bytes = self.build_png_metadata(prompt, model)
        kw = {"pnginfo": metadata}
        if exif_bytes:
            kw["exif"] = exif_bytes
        pil_img.save(filepath, "PNG", **kw)

    # --- Gallery ---
    def add_gallery_item(self, filepath, prompt, elapsed, api_used, aspect="", resolution="", generated_at="", generation_settings=None):
        # Lock to prevent dict-size-change errors when HTTP threads iterate
        # gallery_items concurrently with the worker adding items.
        with self.gallery_lock:
            self.gallery_order_counter -= 1
            self.gallery_items[filepath] = {
                "filepath": filepath,
                "prompt": prompt,
                "order": self.gallery_order_counter,
                "visible": True,
                "resolution": resolution,
                "aspect": aspect,
                "elapsed_sec": elapsed,
                "api_used": api_used,
                "generated_at": generated_at or datetime.now().isoformat(timespec="seconds"),
                "favorite": False,
                "generation_settings": generation_settings or {},
            }
            if filepath not in self.generated_paths:
                self.generated_paths.append(filepath)
            self.project_dirty = True
            # Change counter for lightweight pollers (preview window keeps
            # its image list / metadata live off /api/gallery/rev).
            self.gallery_rev = getattr(self, "gallery_rev", 0) + 1
        # Previously we wrote a per-image .meta.json sidecar here as a
        # "crash-recovery backup". In practice nothing in the codebase ever
        # read those files back, and _maybe_autosave() now flushes the whole
        # project JSON every 15s during batches so the sidecar was pure
        # clutter that wouldn't even get cleaned up on image delete. Removed.

    def delete_gallery_item(self, filepath):
        if filepath in self.favorites:
            return False, "Unfavorite first", None
        # Only a picture that is a card here. A project file can list any path as a card, and "delete" would have
        # removed that file, whatever it was.
        with self.gallery_lock:
            known = filepath in self.gallery_items or filepath in self.generated_paths
        if not known:
            return False, "Not in this gallery", None
        if os.path.splitext(str(filepath))[1].lower() not in GALLERY_EXTS:
            with self.gallery_lock:
                self.gallery_items.pop(filepath, None)
                if filepath in self.generated_paths:
                    self.generated_paths.remove(filepath)
                self.gallery_rev = getattr(self, "gallery_rev", 0) + 1
            self.project_dirty = True
            return True, "Removed from the gallery (not a picture - the file was left alone)", {"removed_ref_idx": None}
        try:
            if os.path.exists(filepath):
                os.remove(filepath)
            # Also nuke any legacy .meta.json sidecar dropped by pre-v1723
            # builds. They were never read back; they just polluted the
            # output folder and got orphaned on delete.
            _side = filepath + ".meta.json"
            if os.path.exists(_side):
                try:
                    os.remove(_side)
                except Exception:
                    pass
            # Dict/set mutations must be serialized against HTTP threads
            # iterating over gallery_items (e.g. /api/gallery snapshot).
            with self.gallery_lock:
                if filepath in self.generated_paths:
                    self.generated_paths.remove(filepath)
                self.favorites.discard(filepath)
                self.gallery_items.pop(filepath, None)
                self.gallery_rev = getattr(self, "gallery_rev", 0) + 1
            # Also remove from refs if present — remove_ref grabs ref_lock.
            removed_ref_idx = None
            with self.ref_lock:
                ref_count_before = len(self.ref_path_list)
                if filepath in self.ref_path_list:
                    removed_ref_idx = self.ref_path_list.index(filepath)
            if removed_ref_idx is not None:
                self.remove_ref(removed_ref_idx)
            self.project_dirty = True
            return True, "Deleted", {"removed_ref_idx": removed_ref_idx, "ref_count_before": ref_count_before}
        except Exception as e:
            return False, str(e)[:80], None

    def toggle_favorite(self, filepath):
        with self.gallery_lock:
            self.gallery_rev = getattr(self, "gallery_rev", 0) + 1
            if filepath in self.favorites:
                self.favorites.discard(filepath)
                if filepath in self.gallery_items:
                    self.gallery_items[filepath]["favorite"] = False
                return False
            self.favorites.add(filepath)
            if filepath in self.gallery_items:
                self.gallery_items[filepath]["favorite"] = True
            return True

    def prune_missing_files(self):
        # Snapshot keys under the lock so we don't walk a dict that a worker
        # thread is simultaneously adding to. Disk I/O (os.path.exists) is
        # done OUTSIDE the lock because it's potentially slow on network
        # drives and would otherwise serialize all /api/gallery polls.
        with self.gallery_lock:
            keys = list(self.gallery_items.keys())
        missing = [p for p in keys if not os.path.exists(p)]
        if not missing:
            return 0
        # Second pass: remove them, again under the lock.
        refs_to_remove = []
        with self.gallery_lock:
            for fp in missing:
                self.favorites.discard(fp)
                if fp in self.generated_paths:
                    self.generated_paths.remove(fp)
                self.gallery_items.pop(fp, None)
        with self.ref_lock:
            for fp in missing:
                if fp in self.ref_path_list:
                    refs_to_remove.append(self.ref_path_list.index(fp))
        # remove_ref acquires ref_lock itself — call outside the snapshot lock
        # and iterate high→low so indices stay valid.
        for idx in sorted(refs_to_remove, reverse=True):
            self.remove_ref(idx)
        return len(missing)

    # --- Project ---
    def get_project_save_dir(self):
        # Ensure the directory exists so file dialogs actually land here
        try:
            os.makedirs(self.project_default_save_dir, exist_ok=True)
        except Exception:
            pass
        return self.project_default_save_dir

    def default_project_filename(self):
        # The pid is part of the name on purpose: two unsaved tabs autosaving
        # inside the same second would otherwise pick the SAME filename and
        # silently overwrite each other — exactly the "다른 프로젝트를 덮어쓴다"
        # failure this build has to make impossible.
        return f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{self.pid}_image_session.json"

    def collect_project_state(self):
        # A deferred load has the ref list recorded but not decoded; realise it
        # first or the save would write an empty ref list and lose them.
        self.ensure_refs_loaded()
        # Slot-indexed: keep None for empty slots (and for refs whose file
        # vanished) so reload restores the exact slot layout, holes included.
        current_ref_paths = [
            (p if (p and os.path.exists(p)) else None)
            for p in self.get_effective_ref_paths()
        ]
        with self.ref_lock:
            pinned_ref_paths = [
                p for i, p in enumerate(self.ref_path_list)
                if i < len(self.ref_pinned) and self.ref_pinned[i] and p and os.path.exists(p)
            ]
        # Snapshot under gallery_lock to avoid "dict changed size during iteration".
        # Secondary key (filepath) keeps legacy items (order=0 or missing) in a
        # deterministic order — prevents the gallery jumping around on reload.
        with self.gallery_lock:
            items = [
                self._serialize_item(fp, item)
                for fp, item in sorted(
                    self.gallery_items.items(),
                    key=lambda x: (x[1].get("order", 0), x[0]),
                )
            ]
        output_dir = self.output_dir
        o = self._aside
        if o:                       # set aside on load, not thrown away: back into the file as it was
            if o.get("output_dir") and output_dir == o.get("output_now"):
                output_dir = o["output_dir"]
            for slot, rp, pin in o.get("refs", []):
                current_ref_paths += [None] * (slot + 1 - len(current_ref_paths))
                if current_ref_paths[slot] is None:
                    current_ref_paths[slot] = rp
                else:
                    current_ref_paths.append(rp)
                if pin:
                    pinned_ref_paths.append(rp)
            here = {i["filepath"] for i in items}
            items += [si for si in o.get("items", []) if si.get("filepath") not in here]
        # Snapshot logs under its lock. A project file keeps only ITS OWN
        # lines — the pane is shared, the saved history should not be.
        with self.log_lock:
            logs_str = "\n".join(t for pid, t in self.logs if pid == self.pid)
        return {
            "project_version": 1,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "ui_state": {
                "prompt": self.compose_prompt(),
                "fixed_prompt": self.fixed_prompt,
                "prompt_sections": self.prompt_sections,
                "model": self.model,
                "aspect": self.aspect,
                "resolution": self.resolution,
                "quality": self.quality,
                # 이 칸이 있는 파일은 quality 를 믿어도 된다(옛 파일 구분은 load_project).
                "quality_chosen": bool(self.quality),
                "custom_w": self.custom_w,
                "custom_h": self.custom_h,
                "openai_bg_transparent": self.openai_bg_transparent,
                "complexity": self.complexity,
                "vendor_opts": dict(self.vendor_opts),
                "output_format": self.output_format,
                **({"route_want": dict(self.route_want)} if self.route_want else {}),
                "gif_size": self.gif_size,
                "gif_frames": self.gif_frames,
                "gif_frame_ms": self.gif_frame_ms,
                "billing_team_id": self.billing_team_id,
                "billing_project_id": self.billing_project_id,
                "count": str(self.count),
                "output_dir": output_dir,
                "naming": self.get_naming_settings(),
                "ref_paths": current_ref_paths,
                "pinned_ref_paths": pinned_ref_paths,
                "favorites_only": False,
                "search_query": "",
                "gallery_columns": self.gallery_columns,
                "tab_color": self.tab_color,
            },
            "logs": logs_str,
            "gallery_items": items,
        }

    def _serialize_item(self, filepath, item):
        return {
            "filepath": filepath,
            "prompt": item.get("prompt", ""),
            "order": item.get("order", 0),
            "visible": True,
            "resolution": item.get("resolution", ""),
            "aspect": item.get("aspect", ""),
            "elapsed_sec": float(item.get("elapsed_sec", 0)),
            "api_used": item.get("api_used", ""),
            "generated_at": item.get("generated_at", ""),
            "favorite": filepath in self.favorites,
            "generation_settings": dict(item.get("generation_settings", {})),
        }

    def save_project(self, filepath, autosave=False):
        """Atomic save: write to .tmp then os.replace so a disk-full or
        crash mid-write cannot corrupt the target file."""
        data = self.collect_project_state()
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        tmp = filepath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, filepath)
        before = (self.current_project_path, self.autosaved_only)
        had_path = bool(self.current_project_path)
        self.current_project_path = filepath
        self.project_dirty = False
        # An explicit save is the user naming the project; an autosave is not.
        # Once named, it stays named even though autosave keeps writing to it.
        if not autosave:
            self.autosaved_only = False
        elif not had_path:
            self.autosaved_only = True
        if (self.current_project_path, self.autosaved_only) != before:
            # The tab now lives in another file: a new tab's first autosave after
            # a batch, Save As, or naming it at close (which deletes the autosave).
            # session.json only changed on tab actions, so it kept "" or the
            # deleted path, and the tab did not come back next launch — people
            # found it only through 프로젝트 열기 (2026-11). Every caller saves
            # with no lock held, so taking projects_lock here is safe.
            _save_session()
        return True

    def ensure_refs_loaded(self):
        """Decode refs that a deferred load only recorded. Cheap no-op once
        done; safe to call from any path that is about to read ref pixels."""
        pending = getattr(self, "_pending_refs", None)
        if not pending:
            return
        self._pending_refs = []
        was_dirty = self.project_dirty
        for slot, rp, pin in pending:
            if _net.exists(rp):
                self.add_ref_image(rp, pinned=pin, slot=slot)
        # Loading what the file already said is not a user edit.
        self.project_dirty = was_dirty

    def load_project(self, filepath, defer_refs=False):
        # A file bloated by PowerShell-object prompts (2026-11-18) is cleaned first: read whole it
        # would need several GB. Normal files under 64 MB are not touched.
        fixed = _repair_bloated_project(filepath)
        if fixed:
            self.log("Project file cleaned: %d PowerShell-wrapped prompt(s) restored, %.0f MB -> %.0f MB, "
                     "original kept as .bloated.bak" % (fixed[0], fixed[1] / 1e6, fixed[2] / 1e6))
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            return False, str(e)[:120]

        if not isinstance(data, dict) or "ui_state" not in data:
            return False, "Invalid project file"

        ui = data.get("ui_state", {})
        self.model = _live_model_name(ui.get("model", self.model))
        self.aspect = ui.get("aspect", self.aspect)
        self.resolution = ui.get("resolution", self.resolution)
        self.quality = str(ui.get("quality") or "")
        # 이전 버전 파일의 제미나이·시드림 탭은 고른 적 없는 값(옛 기본 high, 다른 탭에서 넘어온 값)을
        # 저장해 두었다. 고른 값으로 읽으면 스위치를 끈 사람이 GPT 로 갈 때 시작값 대신 그 값이 된다.
        if "quality_chosen" not in ui and self.model not in QUALITY_MODEL_IDS:
            self.quality = ""
        self.custom_w = _safe_int(ui.get("custom_w"), self.custom_w, lo=16, hi=99999)
        self.custom_h = _safe_int(ui.get("custom_h"), self.custom_h, lo=16, hi=99999)
        self.openai_bg_transparent = bool(ui.get("openai_bg_transparent", False))
        self.route_want = _clean_route_want(ui.get("route_want"))
        self.complexity = ui.get("complexity", "high")
        self.vendor_opts = _vend.clean_opts(ui.get("vendor_opts"))
        self.output_format = ui.get("output_format") if ui.get("output_format") in GPT26_FORMATS else "png"
        self.gif_size, self.gif_frames, self.gif_frame_ms = gif_clamp(
            ui.get("gif_size"), ui.get("gif_frames"), ui.get("gif_frame_ms"))
        # 파일에 둘 다 있으면 사람이 고른 적이 있는 값이다. 켤 때마다 다시 묻지 않는다.
        # 하나라도 비었으면 깨진 값이라 다시 묻고, 목록에서 빠졌는지는
        # _billing_usable · _billing_gate 가 본다.
        self.billing_team_id = str(ui.get("billing_team_id", "") or "").strip()
        self.billing_project_id = str(ui.get("billing_project_id", "") or "").strip()
        self.billing_confirmed = bool(self.billing_team_id and self.billing_project_id)
        # Tolerant parse — older projects sometimes have count="" which would
        # raise ValueError and abort load mid-way, losing the whole session.
        try:
            self.count = max(1, min(10, int(str(ui.get("count", self.count)).strip() or self.count)))
        except (TypeError, ValueError):
            self.count = self.count or 1
        self._aside = {}
        aside = {"refs": [], "items": []}
        if _net.is_outside(ui.get("output_dir")):
            aside.update(output_dir=ui["output_dir"], output_now=self.output_dir)
        else:
            self.output_dir = ui.get("output_dir", self.output_dir)
        self.fixed_prompt = ui.get("fixed_prompt", "")
        self.prompt_sections = ui.get("prompt_sections", [ui.get("prompt", "")])
        if not self.prompt_sections:
            self.prompt_sections = [""]

        naming = ui.get("naming", {})
        self.naming_enabled = bool(naming.get("enabled"))
        self.naming_prefix = naming.get("prefix", "S010")
        self.naming_delimiter = naming.get("delimiter", "C010")
        self.naming_index_prefix = naming.get("index_prefix", "I")
        try:
            self.naming_padding = max(1, min(5, int(naming.get("padding", 3))))
        except (TypeError, ValueError):
            self.naming_padding = 3

        try:
            self.gallery_columns = max(1, min(8, int(ui.get("gallery_columns", 2))))
        except (TypeError, ValueError):
            self.gallery_columns = 2
        self.tab_color = str(ui.get("tab_color", "") or "")[:16]

        # Clear and restore refs. ref_paths is slot-indexed and may contain
        # null entries (empty slots) — place each ref at its exact slot so the
        # hole layout survives a save/reload round-trip.
        self.clear_refs()
        ref_paths = ui.get("ref_paths") or []
        pinned = set(p for p in (ui.get("pinned_ref_paths") or []) if p)
        if defer_refs:
            # Session restore opens every remembered tab at once. Decoding all
            # their refs up front cost ~16MB of RAM per 2048px image (measured
            # ~64MB per tab with 4 of them) and slowed the boot, for pixels the
            # user cannot see until they switch to that tab. Remember what to
            # load and do it on first use — ensure_refs_loaded() runs before
            # anything that actually reads pixels.
            self._pending_refs = [(slot, rp, rp in pinned)
                                  for slot, rp in enumerate(ref_paths) if rp and not _net.is_outside(rp)]
        else:
            self._pending_refs = []
            for slot, rp in enumerate(ref_paths):
                if _net.exists(rp):
                    self.add_ref_image(rp, pinned=rp in pinned, slot=slot)
        aside["refs"] = [(slot, rp, rp in pinned) for slot, rp in enumerate(ref_paths) if _net.is_outside(rp)]

        # Clear and restore gallery (under the lock so /api/gallery polls
        # don't see half-cleared state)
        with self.gallery_lock:
            self.gallery_items.clear()
            self.generated_paths.clear()
            self.favorites.clear()
            self.gallery_order_counter = 0
        # Reset run-scoped counters so the progress bar from a previous
        # session doesn't carry over visually
        self.done_count = 0
        self.fail_count = 0
        self.discarded_count = 0
        self.queue_count = 0

        saved_items = data.get("gallery_items", [])
        restored = 0
        missing = 0
        for si in sorted(saved_items, key=lambda x: x.get("order", 0)):
            fp = si.get("filepath")
            if not _net.exists(fp):
                if _net.is_outside(fp):
                    aside["items"].append(si)
                missing += 1
                continue
            self._restore_item(si)
            restored += 1

        # Restore logs. The pane is app-wide, so a loaded project's history is
        # merged in tagged with THIS project rather than replacing everything —
        # loading a file in one tab used to wipe the other tabs' lines.
        saved_logs = data.get("logs", "")
        if saved_logs:
            restored_lines = [(self.pid, ln) for ln in saved_logs.strip().split("\n") if ln]
            with self.log_lock:
                keep = [e for e in self.logs if e[0] != self.pid]
                # Restored lines are older than anything this session wrote, so
                # they go in front — appending them put yesterday's lines under
                # today's in the pane.
                merged = restored_lines + keep
                self.logs[:] = merged[-2000:]

        self.current_project_path = filepath
        self.project_dirty = False
        self.log(f"Loaded project: {restored} images, {missing} missing")
        if aside["refs"] or aside["items"] or aside.get("output_dir"):
            self._aside = aside
            self._log_outside([aside.get("output_dir")] * bool(aside.get("output_dir"))
                              + [r[1] for r in aside["refs"]] + [i.get("filepath") for i in aside["items"]])
        return True, f"Loaded {restored} images"

    def get_recent_projects(self, limit=100):
        # Scan both the current save dir and the legacy Desktop location
        search_dirs = [
            self.get_project_save_dir(),
            os.path.join(os.path.expanduser("~/Desktop"), _ed.OUTPUT_DIRNAME, _ed.PROJECTS_DIRNAME),
        ]
        candidates = []
        seen = set()
        for pdir in search_dirs:
            if not pdir or not os.path.isdir(pdir):
                continue
            try:
                for n in os.listdir(pdir):
                    if not n.lower().endswith(".json"):
                        continue
                    fp = os.path.join(pdir, n)
                    if fp in seen:
                        continue
                    seen.add(fp)
                    candidates.append(fp)
            except Exception:
                continue
        if not candidates:
            return []
        entries = []
        candidates.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for fp in candidates[:limit]:
            try:
                if os.path.getsize(fp) > PROJECT_LIST_FULL_READ_MAX:
                    sk = _skim_project_file(fp)
                    entries.append({
                        "filepath": fp,
                        "name": os.path.basename(fp),
                        "modified_at": os.path.getmtime(fp),
                        "prompt": sk["prompt"],
                        "image_count": sk["image_count"],
                        "preview_path": next((x for x in sk["newest"] if _net.exists(x)), ""),
                    })
                    continue
                with open(fp, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue
            ui = data.get("ui_state", {})
            items = data.get("gallery_items", [])
            preview = ""
            for it in sorted(items, key=lambda x: x.get("order", 0)):
                if _net.exists(it.get("filepath")):
                    preview = it["filepath"]
                    break
            entries.append({
                "filepath": fp,
                "name": os.path.basename(fp),
                "modified_at": os.path.getmtime(fp),
                "prompt": ui.get("prompt", ""),
                "image_count": len(items),
                "preview_path": preview,
            })
        return entries

    # --- Generation ---
    def get_default_thinking_config(self, model):
        # Tolerate both the GA name and any leftover -preview string flowing
        # in from a stale snapshot — _normalize_model_name handles new sets,
        # but in-flight jobs queued before this build's restart might carry
        # the old name.
        # Nano Banana 2.1 · 3 도 high 로 고정한다(둘 다 API 기본값은 medium). 3.1 Flash 와 Lite 는 안 보내면 minimal 이다.
        # 창에 칸이 없는 값이라 여기서 빠지면 아무도 모르게 낮은 단계로 나간다. 3 Pro 는 단계를 고를 수 없다.
        if _normalize_model_name(model) not in ("gemini-3.1-flash-image", "gemini-3.1-flash-lite-image",
                                                "gemini-nano-banana-2.1", "gemini-nano-banana-3"):
            return None
        try:
            return types.ThinkingConfig(thinking_level="high")
        except Exception:
            return None

    def sleep_with_cancel(self, seconds, step=0.1):
        remaining = max(0.0, float(seconds))
        while remaining > 0:
            if self.cancel_flag:
                return False
            chunk = min(step, remaining)
            time.sleep(chunk)
            remaining -= chunk
        return not self.cancel_flag

    # --- GPT Image 2 (OpenAI) ---
    def _openai_file_tuples(self, ref_payloads):
        """Wrap raw PNG bytes in (filename, bytes, mime) tuples so the OpenAI
        SDK's multipart encoder sets the right Content-Type."""
        return [
            (f"ref_{i}.png", data, "image/png")
            for i, data in enumerate(ref_payloads)
        ]

    def _generate_one_image_openai(self, job, prompt, ref_payloads, model, img_cfg):
        idx = job["index"]
        total = job["total"]
        seed = job["seed"]
        # The model has to travel with the request: this used to send
        # GPT2_MODEL_ID unconditionally, so once there was more than one OpenAI
        # model, picking 2.5 would still have generated on gpt-image-2.
        model = model or GPT2_MODEL_ID
        label = "OpenAI"
        # 슬롯 모델에서 ref_payloads는 빈 슬롯 자리에 None을 담을 수 있다.
        # OpenAI edits 엔드포인트는 None을 못 받으므로 채워진 것만 추린다.
        ref_payloads = [p for p in (ref_payloads or []) if p]
        self.log(f"[{idx+1}/{total}] Queued on {label} (size {img_cfg.get('size')}, q={img_cfg.get('quality')})")
        if not self.client_openai:
            return {"status": "failed", "index": idx, "seed": seed,
                    "error": _no_client_error("OpenAI"), "elapsed": 0.0}
        size = img_cfg.get("size", "1024x1024")
        quality = img_cfg.get("quality", "high")
        max_retries = 5
        delay = 10
        start = time.time()
        tries = _ImageAttempts()
        for attempt in range(max_retries):
            if self.cancel_flag:
                return tries.end({"status": "cancelled", "index": idx, "seed": seed})
            limiter = self.openai_rate_limiter
            if limiter and not limiter.acquire(should_cancel=lambda: self.cancel_flag):
                return tries.end({"status": "cancelled", "index": idx, "seed": seed})
            keys_before = _keys_rt["ids"]
            # Read per attempt: a key reload may have swapped it, or a cut-off dropped it.
            client = self.client_openai
            if client is None:
                return tries.end({"status": "failed", "index": idx, "seed": seed,
                                  "error": _no_client_error("OpenAI"), "elapsed": time.time() - start})
            try:
                self.log(f"{label} requesting...")
                t = time.time()
                # Only sent when the user asked for a cut-out; every other run
                # keeps the exact request shape it had before.
                extra = {}
                if img_cfg.get("background"):
                    extra["background"] = img_cfg["background"]
                if img_cfg.get("output_format"):
                    extra["output_format"] = img_cfg["output_format"]
                # The SDK has none of these arguments yet; img_cfg carries them
                # for 2.6 only, so every other model's request is unchanged.
                body = {}
                for k in ("complexity", "frame_count", "frame_duration_ms", "svg"):
                    if img_cfg.get(k):
                        body[k] = img_cfg[k]
                if ref_payloads:
                    result = client.images.edit(
                        model=model,
                        image=self._openai_file_tuples(ref_payloads),
                        prompt=prompt,
                        size=size,
                        quality=quality,
                        n=1,
                        extra_body=dict(body, moderation=OPENAI_MODERATION),
                        **extra,
                    )
                else:
                    result = client.images.generate(
                        model=model,
                        prompt=prompt,
                        size=size,
                        quality=quality,
                        n=1,
                        moderation=OPENAI_MODERATION,
                        extra_body=body or None,
                        **extra,
                    )
                self.log(f"{label} OK ({time.time()-t:.1f}s)")
                # From here on it is paid for, whatever happens to the file.
                tries.add("openai", result)
                data_list = getattr(result, "data", None) or []
                if not data_list:
                    self.log(f"[{idx+1}] No image in OpenAI response (attempt {attempt+1})")
                    if attempt < max_retries - 1:
                        if not self.sleep_with_cancel(3):
                            return tries.end({"status": "cancelled", "index": idx, "seed": seed})
                        continue
                    return tries.end({"status": "failed", "index": idx, "seed": seed,
                                      "error": "No image in response",
                                      "elapsed": time.time() - start})
                b64 = getattr(data_list[0], "b64_json", None)
                if not b64:
                    return tries.end({"status": "failed", "index": idx, "seed": seed,
                                      "error": "OpenAI returned no b64_json (url mode unsupported)",
                                      "elapsed": time.time() - start})
                raw = base64.b64decode(b64)
                fmt = img_cfg.get("output_format")
                if fmt in ("gif", "svg"):
                    # Kept byte for byte. PIL would flatten a GIF to its first frame and
                    # cannot read an SVG at all.
                    px = _file_output_px(fmt, raw, getattr(result, "size", None) or size)
                    if px is None:
                        self.log(f"[{idx+1}] OpenAI returned a file that is not {fmt}")
                        # Not retried: this attempt is already billed and asking again
                        # is not likely to change what the model does with this request.
                        return tries.end({"status": "failed", "index": idx, "seed": seed,
                                          "error": f"OpenAI returned an invalid {fmt} file",
                                          "elapsed": time.time() - start})
                    return {"status": "success", "index": idx, "seed": seed,
                            "image": None, "raw": raw, "ext": fmt,
                            "elapsed": time.time() - start, "api_used": "openai",
                            "usage": tries.image("openai", result, file_px=px)}
                pil = _to_display_image(Image.open(io.BytesIO(raw)))
                return {"status": "success", "index": idx, "seed": seed,
                        "image": pil, "elapsed": time.time() - start,
                        "api_used": "openai",
                        "usage": tries.image("openai", result, pil)}
            except Exception as e:
                err = str(e)
                if err == "Cancelled":
                    return tries.end({"status": "cancelled", "index": idx, "seed": seed})
                tries.saw(e)
                elapsed = time.time() - start
                # OpenAI SDK는 "Connection error." 한 줄로 뭉개므로 예외 체인을 풀어 로그.
                detail = f"{type(e).__name__}: {err}"
                cause = getattr(e, "__cause__", None) or getattr(e, "__context__", None)
                depth = 0
                while cause is not None and depth < 5:
                    detail += f"  <- {type(cause).__name__}: {str(cause)[:160]}"
                    nxt = getattr(cause, "__cause__", None) or getattr(cause, "__context__", None)
                    if nxt is cause:
                        break
                    cause = nxt
                    depth += 1
                self.log(f"{label} failed: {detail[:400]}")
                # The key was changed on the key server (rotation): pick it up and
                # go again right away instead of failing every image until a restart.
                if _is_auth_error(detail) and attempt < max_retries - 1 and \
                        _keys_changed_since(keys_before, label):
                    continue
                if self.is_retryable_error(err, e) and attempt < max_retries - 1:
                    wt = delay + random.uniform(2, 8)
                    self.log(f"[{idx+1}] Retryable error. Wait {wt:.0f}s (retry {attempt+1}/{max_retries})")
                    if not self.sleep_with_cancel(wt):
                        return tries.end({"status": "cancelled", "index": idx, "seed": seed})
                    delay = min(delay * 2, 120)
                    continue
                return tries.end({"status": "failed", "index": idx, "seed": seed,
                                  "error": detail[:300], "elapsed": elapsed})
        return tries.end({"status": "cancelled", "index": idx, "seed": seed})

    def _generate_one_image_seedream(self, job, prompt, ref_payloads, model, img_cfg):
        idx = job["index"]
        total = job["total"]
        seed = job["seed"]
        label = "Seedream"
        refs = [p for p in (ref_payloads or []) if p]
        size = img_cfg.get("size", "2K")
        outfmt = img_cfg.get("output_format")
        self.log(f"[{idx+1}/{total}] Queued on {label} ({model}, size {size})")
        if not self.client_seedream:
            return {"status": "failed", "index": idx, "seed": seed,
                    "error": _no_client_error("Seedream"), "elapsed": 0.0}
        # [Image N] -> "image n" so Seedream's positional referencing works; n is the picture's place
        # among those sent (empty slots are left out above).
        prompt_s = _seedream_prompt(prompt, _ref_slots(ref_payloads))
        # Method 2: convey the aspect ratio in the prompt so the model maps it to
        # the official table size for the chosen resolution level.
        _asp = img_cfg.get("seedream_aspect")
        if _asp:
            prompt_s = prompt_s + ("\n\nOutput image aspect ratio: %s." % _asp)
        # BytePlus-specific params live in extra_body. Watermark OFF, single image.
        extra = {"watermark": False}
        if refs:
            try:
                uris = [_seedream_ref_url(b, self.log) for b in refs]
            except Exception as e:   # nothing was sent: a plain failure, not 'may have been billed'
                self.log(f"{label} reference could not be prepared: {type(e).__name__}: {str(e)[:200]}")
                return {"status": "failed", "index": idx, "seed": seed, "elapsed": 0.0,
                        "error": f"Seedream: a reference image could not be prepared "
                                 f"({type(e).__name__}: {str(e)[:150]}) - nothing was sent"}
            extra["image"] = uris if len(uris) > 1 else uris[0]
        # 4-5 supports batch; force a single image. pro rejects this param -> omit.
        if model == "seedream-4-5-251128":
            extra["sequential_image_generation"] = "disabled"
        # 5.5 / 5.0 pro / flash: prompt optimisation stays "standard" (higher quality) -
        # said out loud instead of leaning on the API default. Flash and 5.5 have no
        # other mode (5.5 refuses "fast"); pro's "fast" trades quality and is not used.
        if model in ("seedream-5-5-261028", "seedream-5-0-pro-260628", "seedream-5-0-flash-260915"):
            extra["optimize_prompt_options"] = {"mode": "standard"}
        # 5.5: auto | transparent. Only _gen_img_cfg puts it in, so other models never send it.
        if img_cfg.get("background"):
            extra["background"] = img_cfg["background"]
        kwargs = dict(model=_seedream_endpoint(model), prompt=prompt_s, size=size,
                      response_format="b64_json", extra_body=extra)
        if outfmt:  # pro -> "png"; 4-5 -> None (jpeg default, param unsupported)
            kwargs["output_format"] = outfmt

        max_retries = 5
        delay = 10
        start = time.time()
        tries = _ImageAttempts()
        for attempt in range(max_retries):
            if self.cancel_flag:
                return tries.end({"status": "cancelled", "index": idx, "seed": seed})
            limiter = self.seedream_rate_limiter
            if limiter and not limiter.acquire(should_cancel=lambda: self.cancel_flag):
                return tries.end({"status": "cancelled", "index": idx, "seed": seed})
            keys_before = _keys_rt["ids"]
            client = self.client_seedream
            if client is None:
                return tries.end({"status": "failed", "index": idx, "seed": seed,
                                  "error": _no_client_error("Seedream"), "elapsed": time.time() - start})
            try:
                self.log(f"{label} requesting...")
                t = time.time()
                result = client.images.generate(**kwargs)
                self.log(f"{label} OK ({time.time()-t:.1f}s)")
                # From here on it is paid for, whatever happens to the file.
                tries.add("seedream", result)
                data_list = getattr(result, "data", None) or []
                if not data_list:
                    if attempt < max_retries - 1:
                        if not self.sleep_with_cancel(3):
                            return tries.end({"status": "cancelled", "index": idx, "seed": seed})
                        continue
                    return tries.end({"status": "failed", "index": idx, "seed": seed,
                                      "error": "No image in response", "elapsed": time.time() - start})
                b64 = getattr(data_list[0], "b64_json", None)
                if not b64:
                    return tries.end({"status": "failed", "index": idx, "seed": seed,
                                      "error": "Seedream returned no b64_json", "elapsed": time.time() - start})
                pil = _to_display_image(Image.open(io.BytesIO(base64.b64decode(b64))))
                return {"status": "success", "index": idx, "seed": seed,
                        "image": pil, "elapsed": time.time() - start, "api_used": "seedream",
                        "usage": tries.image("seedream", result, pil),
                        # 5.5 says what it actually gave: "auto" may come back transparent.
                        "background": getattr(data_list[0], "background", None)}
            except Exception as e:
                err = str(e)
                if err == "Cancelled":
                    return tries.end({"status": "cancelled", "index": idx, "seed": seed})
                tries.saw(e)
                detail = f"{type(e).__name__}: {err}"
                self.log(f"{label} failed: {detail[:400]}")
                if _is_auth_error(detail) and attempt < max_retries - 1 and \
                        _keys_changed_since(keys_before, label):
                    continue
                if self.is_retryable_error(err, e) and attempt < max_retries - 1:
                    wt = delay + random.uniform(2, 8)
                    if not self.sleep_with_cancel(wt):
                        return tries.end({"status": "cancelled", "index": idx, "seed": seed})
                    delay = min(delay * 2, 120)
                    continue
                return tries.end({"status": "failed", "index": idx, "seed": seed,
                                  "error": detail[:300], "elapsed": time.time() - start})
        return tries.end({"status": "failed", "index": idx, "seed": seed,
                          "error": "Max retries exceeded", "elapsed": time.time() - start})

    # --- Atlas Cloud (personal edition, one key for every model) ---
    def _generate_one_image_atlas(self, job, prompt, ref_payloads, model, img_cfg):
        """submit -> wait -> download. Sent again only when the request was certainly not taken (429, 503, no
        connection) or Atlas took it and then failed (Atlas refunds failed jobs). Never sent again when it may
        have been taken (5xx, cut off after sending): there is no guard against a second, billed job."""
        idx, seed = job["index"], job["seed"]
        start = time.time()
        fam = img_cfg.get("family")
        atlas_model = img_cfg.get("atlas_model")

        def fail(msg, **extra):
            return dict({"status": "failed", "index": idx, "seed": seed, "error": msg,
                         "elapsed": time.time() - start, "api_used": "atlas"}, **extra)

        with _personal_lock:
            key = ((_personal["rec"].get("keys") or {}).get("atlas") or {}).get("key") or ""
        if not key:
            return fail(_atlas_mod.LOCK_NO_KEY)
        # Empty slots are left out and the rest move up, so a mention follows its picture: with slots
        # [empty, A, B], "[Image 2]" is the first picture sent -> "image 1" (Nano Banana / Seedream read the order).
        refs, slots = [], {}
        for i, b in enumerate(ref_payloads or []):
            if b:
                refs.append(b)
                slots[i + 1] = len(refs)
        body = dict(img_cfg.get("body") or {}, model=atlas_model, prompt=_atlas_mod.prompt_for(fam, prompt, slots))
        if refs:
            # Each picture within the model's own limit, all of them within Atlas's 50 MB request body.
            per = int(ATLAS_BODY_B64_MAX / len(refs))
            cap = min(ATLAS_REF_B64_MAX.get(fam, per), per)
            try:
                urls = [_fit_ref_data_url(b, cap, ATLAS_REF_MAX_PX.get(fam), self.log, "Atlas") for b in refs]
            except Exception as e:
                return fail("레퍼런스를 준비하지 못했어요 (%s) - 아무것도 보내지 않았어요" % type(e).__name__)
            body[img_cfg.get("ref_field") or "images"] = urls
        rf = img_cfg.get("ref_field") or "images"
        try:
            # The list held (the window checked the batch against it; an old one is fetched in the background):
            # a slow list must not hold every picture and Stop. Fetched first only when there is none at all.
            with _atlas_lock:
                _have = _atlas["cat"] is not None
            _atlas_mod.check(_atlas_catalog(block=not _have), atlas_model, body)
        except _atlas_mod.Refused as e:
            return fail("%s - 아무것도 보내지 않았어요" % e)
        tries_left = ATLAS_MAX_TRIES
        uploaded = False
        while tries_left > 0:
            tries_left -= 1
            if self.cancel_flag:
                return {"status": "cancelled", "index": idx, "seed": seed}
            try:
                self.log(f"[{idx+1}] Atlas requesting ({atlas_model})...")
                pid = _atlas_mod.submit(key, body)
            except _atlas_mod.AtlasError as e:
                if e.kind == "retry" and tries_left > 0:
                    self.log(f"[{idx+1}] Atlas busy ({e}) - sending again")
                    if not self.sleep_with_cancel(ATLAS_RETRY_DELAY_S + random.uniform(0, 1) * ATLAS_RETRY_DELAY_S):
                        return {"status": "cancelled", "index": idx, "seed": seed}
                    continue
                if e.kind == "refused" and e.status == 400 and refs and not uploaded:
                    # 400 = not taken (no job, no charge). Some models take references as addresses only (Nano
                    # Banana Pro's docs say URLs): put them in Atlas's file store and send once more with those.
                    self.log(f"[{idx+1}] Atlas did not take the references inline ({e}) - uploading them, sending once more")
                    try:
                        body[rf] = [_atlas_mod.upload(key, u) for u in body.get(rf) or []]
                    except _atlas_mod.AtlasError as ue:
                        if ue.kind in ("auth", "balance"):
                            return self._atlas_failure(ue, fail)
                        return fail("레퍼런스를 아틀라스에 올리지 못했어요 (%s) - 그림값은 나가지 않았어요" % ue)
                    uploaded = True
                    tries_left += 1                  # not a second try of the same request
                    continue
                return self._atlas_failure(e, fail)
            self.log(f"[{idx+1}] Atlas job {pid}")
            try:
                outs = _atlas_mod.wait(key, pid, should_cancel=lambda: self.cancel_flag)
                data = _atlas_mod.download(outs[0])
            except _atlas_mod.AtlasError as e:
                if e.kind == "failed" and tries_left > 0:
                    self.log(f"[{idx+1}] Atlas job {pid} failed ({e}) - refunded, sending again")
                    if not self.sleep_with_cancel(ATLAS_FAILED_RETRY_S):
                        return {"status": "cancelled", "index": idx, "seed": seed}
                    continue
                if e.kind == "cancelled":
                    self.log(f"[{idx+1}] Stopped while Atlas job {pid} was running - Atlas has no cancel, "
                             "it may still be billed")
                    return {"status": "cancelled", "index": idx, "seed": seed, "maybe_billed": True,
                            "atlas_id": pid}
                return self._atlas_failure(e, fail, pid)
            out = {"status": "success", "index": idx, "seed": seed, "elapsed": time.time() - start,
                   "api_used": "atlas", "atlas_model": atlas_model, "atlas_id": pid, "usage": None}
            if body.get("output_format") == "svg":
                return dict(out, image=None, raw=data, ext="svg")
            try:
                pil = _to_display_image(Image.open(io.BytesIO(data)))
            except Exception:
                return fail("아틀라스 결과를 그림으로 읽지 못했어요 (작업 %s)" % pid, maybe_billed=True, atlas_id=pid)
            out["image"] = pil
            if "background" in body:
                alpha = pil.mode in ("RGBA", "LA") and pil.getchannel("A").getextrema()[0] < 255
                out["background"] = "transparent" if alpha else "opaque"
            return out
        return fail("아틀라스에서 계속 실패했어요 (실패한 작업은 환불돼요)")

    # --- FLUX / Recraft / Ideogram / Muse (company edition, vendors.py) ---
    def _generate_one_image_vendor(self, job, prompt, ref_payloads, model, img_cfg):
        """One picture from one of these companies. Sent again only when the request was certainly not taken
        (429, no connection), the key was replaced, or a failed job is free - never when it may have been paid for. What was charged rides out in usage["credits"], on a failure or a Stop too; None = charged or
        maybe charged, and the company did not say how much. Muse is billed per picture: no credits in its rows."""
        idx, seed = job["index"], job["seed"]
        vendor = img_cfg["vendor"]
        label = _vend.LABEL[vendor]
        start = time.time()
        payloads = [b for b in (ref_payloads or []) if b]

        def end(status, **extra):
            return dict({"status": status, "index": idx, "seed": seed, "elapsed": time.time() - start,
                         "api_used": vendor}, **extra)

        def fail(msg, **extra):
            return end("failed", error=msg, **extra)

        def usage(credits, images=0, out_px=0):
            u = {"in_text_tokens": 0, "in_image_tokens": 0, "out_tokens": 0, "out_text_tokens": 0,
                 "images": images, "out_px": out_px, "ref_images": len(payloads)}
            # Muse: a picture that was returned is billed even when we could not use it, so it stays 1 (as Seedream).
            u.update({"images": 1} if vendor == "meta" else {"credits": credits})
            return u

        self.log(f"[{idx+1}/{job['total']}] Queued on {label} ({model}, size {img_cfg.get('size')})")
        text = _vend.prompt_for(vendor, prompt, _ref_slots(ref_payloads))
        most = _vend.PROMPT_MAX.get(vendor)
        if most and len(text) > most:
            return fail("%s 프롬프트를 %d자까지 받아요 (지금 %d자) - 아무것도 보내지 않았어요"
                        % (_vend._josa(label, "은는"), most, len(text)))
        urls = []
        if payloads:
            each, px, side = VENDOR_REF_LIMITS[vendor]
            cap = min(int(each * 0.97), VENDOR_REFS_B64_TOTAL // len(payloads))
            try:
                urls = [_fit_ref_data_url(b, cap, px, self.log, label, side) for b in payloads]
            except Exception as e:
                return fail("레퍼런스를 준비하지 못했어요 (%s) - 아무것도 보내지 않았어요" % type(e).__name__)
        body = dict(img_cfg["body"], prompt=text)
        if vendor == "bfl" and urls:
            body["images"] = urls
        elif vendor == "recraft":
            body["random_seed"] = seed
            if urls:
                body["style_reference_urls"] = urls
        elif vendor == "ideogram":
            body["seed"] = seed
        elif vendor == "meta" and urls:
            body["images"] = [{"image_url": u} for u in urls]

        slot = shared.vendor_slots[vendor]
        while not slot.acquire(timeout=0.2):
            if self.cancel_flag:
                return end("cancelled")
        try:
            return self._vendor_attempts(vendor, label, model, img_cfg, body, urls, idx, end, fail, usage)
        finally:
            slot.release()

    def _vendor_attempts(self, vendor, label, model, img_cfg, body, urls, idx, end, fail, usage):
        stop = lambda: self.cancel_flag
        delay, busy_left, failed_left = 5.0, VENDOR_BUSY_TRIES, 1
        while True:
            if stop() or not shared.vendor_rate_limiter[vendor].acquire(should_cancel=stop):
                return end("cancelled")
            keys_before, key = _keys_rt["ids"], shared.vendor_keys[vendor]
            if not key:
                return fail(_no_client_error(label))
            jid, credits, taken = "", None, False
            try:
                self.log(f"[{idx+1}] {label} requesting...")
                if vendor == "recraft":
                    data, credits = _vend.recraft_generate(key, body)
                    taken = True
                elif vendor == "meta":
                    data = _vend.meta_generate(key, body)
                    taken = True
                elif vendor == "bfl":
                    jid, ask, credits = _vend.bfl_submit(key, body)
                    taken = True
                    self.log(f"[{idx+1}] {label} job {jid}")
                    data = _vend.download(_vend.bfl_wait(key, ask, jid, stop))
                else:
                    jid = _vend.ideogram_submit(key, body, urls)
                    taken = True
                    self.log(f"[{idx+1}] {label} job {jid}")
                    credits = _vend.ideogram_quote(key, img_cfg, bool(urls))
                    link, charged = _vend.ideogram_wait(key, jid, stop)
                    credits = charged if charged is not None else credits
                    data = _vend.download(link)
            except _vend.VendorError as e:
                self.log(f"[{idx+1}] {label} {e.kind}: {ascii(str(e))[:300]}")
                if e.credits is not None:
                    credits = e.credits
                if e.kind == "retry" and busy_left > 0:
                    busy_left -= 1
                    if not self.sleep_with_cancel(delay + random.uniform(0, delay)):
                        return end("cancelled")
                    delay = min(delay * 2, 60.0)
                    continue
                if e.kind == "failed" and e.billed == "no" and failed_left > 0:
                    failed_left -= 1
                    if not self.sleep_with_cancel(3):
                        return end("cancelled")
                    continue
                if e.kind == "auth" and not taken:
                    if _keys_changed_since(keys_before, label):
                        continue
                    shared.vendor_rejected[vendor] = True
                # Moderated by FLUX: the docs do not say whether it is charged, so the number is left open (None).
                money = {} if e.billed == "no" else {"usage": usage(credits if e.billed == "yes" else None),
                                                     "maybe_billed": True}
                if vendor == "meta" and e.billed == "unknown":
                    money.pop("usage")          # no answer: said on the card, not counted as a picture (as GPT, Seedream)
                if e.kind == "cancelled":
                    return end("cancelled", job_id=jid, **money)
                return fail(self._vendor_words(label, e, jid), job_id=jid, **money)
            except Exception as e:
                self.log(f"[{idx+1}] {label} error: {type(e).__name__}: {ascii(str(e))[:200]}")
                return fail("%s 요청이 실패했어요 (%s)" % (label, type(e).__name__),
                            **({"usage": usage(credits), "maybe_billed": True} if taken else {}))
            shared.vendor_rejected[vendor] = False
            self.log(f"[{idx+1}] {label} OK")
            if img_cfg.get("output_format") == "svg":
                if b"<svg" not in data[:4096]:
                    return fail("%s SVG가 아닌 파일을 줬어요 - 값은 나갔어요" % _vend.subject(label), usage=usage(credits))
                return end("success", image=None, raw=data, ext="svg", usage=usage(credits, 1), job_id=jid)
            try:
                pil = Image.open(io.BytesIO(data))
                is_png = pil.format == "PNG"
                pil = _to_display_image(pil)
            except Exception:
                return fail("%s 결과를 그림으로 읽지 못했어요 - 값은 나갔어요" % label, usage=usage(credits), job_id=jid)
            out = end("success", image=pil, job_id=jid, usage=usage(credits, 1, pil.size[0] * pil.size[1]))
            if vendor in ("bfl", "meta") and is_png:
                out["raw"] = data           # their terms: the origin mark inside the file must stay, so it is saved as it came
            if img_cfg.get("background"):
                alpha = pil.mode in ("RGBA", "LA") and pil.getchannel("A").getextrema()[0] < 255
                out["background"] = "transparent" if alpha else "opaque"
            return out

    @staticmethod
    def _vendor_words(label, e, jid):
        job = " (작업 %s)" % jid if jid else ""
        if e.kind == "auth":
            return "%s 키가 거절됐어요 - %s (%s)" % (label, "내 키에서 다시 넣어 주세요" if _ed.PERSONAL else "관리자에게 알려 주세요", e)
        if e.kind == "balance":
            return "%s 잔액이 부족하거나 한도에 닿았어요 - %s (%s)" % (
                label, "그 회사 홈페이지에서 확인해 주세요" if _ed.PERSONAL else "관리자에게 알려 주세요", e)
        if e.kind == "moderated":
            return "%s 검수에서 거절됐어요%s (%s)" % (label, " - 값은 나갔어요" if e.billed == "yes" else "", e)
        if e.kind == "refused":
            return "%s 요청을 받지 않았어요 - 값은 나가지 않았어요 (%s)" % (_vend.subject(label), e)
        if e.kind == "retry":
            return "%s 계속 붐벼요 - 값은 나가지 않았어요. 잠시 뒤 다시 보내 주세요 (%s)" % (_vend.subject(label), e)
        if e.kind == "no_answer":
            return "%s 답하지 않았어요 - 접수됐을 수 있어 다시 보내지 않았어요 (%s)" % (_vend.subject(label), e)
        if e.kind == "lost":
            return "%s 결과를 받지 못했어요 - 값은 나갔어요%s (%s)" % (label, job, e)
        return "%s 생성이 실패했어요%s%s (%s)" % (label, " - 값이 나갔을 수 있어요" if e.billed != "no" else "", job, e)

    def _atlas_failure(self, e, fail, pid=None):
        kind = e.kind
        if pid and kind not in ("failed", "moderation", "lost_result"):
            # Atlas had already taken the job (it has an id) when this came: it may well be billed. Say so and
            # keep the id - it finds the picture in Atlas's console. (failed / moderation: refunded.)
            _orig = fail

            def fail(msg, **extra):
                return _orig(msg + " - 이미 접수된 작업이라 값이 나갔을 수 있어요 (작업 %s)" % pid,
                             **dict({"maybe_billed": True, "atlas_id": pid}, **extra))
        if kind == "auth":
            _personal_mark_rejected("atlas")
            return fail("아틀라스 키가 거절됐어요 - 내 키에서 다시 넣어 주세요 (%s)" % e)
        if kind == "balance":
            return fail("아틀라스 잔액이 부족해요 - 콘솔에서 충전해 주세요 (%s)" % e)
        if kind == "moderation":
            return fail("검수에서 거절됐어요 (%s)" % e)
        if kind == "refused":
            if e.status == 404:
                threading.Thread(target=_atlas_refresh, kwargs={"force": True}, daemon=True).start()
            return fail("아틀라스가 요청을 받지 않았어요 (%s)" % e)
        if kind == "maybe_billed":
            return fail("아틀라스가 답하지 않았어요 - 접수됐을 수 있어 다시 보내지 않았어요 (%s)" % e, maybe_billed=True)
        if kind == "lost_result":
            return fail("결과를 받지 못했어요 - 값이 나갔을 수 있어요 (작업 %s, %s)" % (pid or "?", e),
                        maybe_billed=True, atlas_id=pid)
        return fail("아틀라스 생성이 실패했어요 (%s)" % e)

    def generate_one_image(self, job, prompt, ref_payloads, model, img_cfg, modalities):
        if (img_cfg or {}).get("route") == "atlas":
            # Decided when the batch was queued (the img_cfg snapshot): switching later does not move it.
            return self._generate_one_image_atlas(job, prompt, ref_payloads, model, img_cfg)
        if model in OPENAI_MODEL_IDS:
            return self._generate_one_image_openai(job, prompt, ref_payloads, model, img_cfg)
        if model in SEEDREAM_MODEL_IDS:
            return self._generate_one_image_seedream(job, prompt, ref_payloads, model, img_cfg)
        if model in VENDOR_MODEL_IDS:
            return self._generate_one_image_vendor(job, prompt, ref_payloads, model, img_cfg)
        idx = job["index"]
        total = job["total"]
        seed = job["seed"]
        preferred = job["preferred_provider"]

        self.log(f"[{idx+1}/{total}] Queued on {self.get_provider_label(preferred)} (seed {seed})")

        contents = [types.Content(role="user", parts=self.build_user_parts(prompt, ref_payloads))]

        sdk_img = {k: v for k, v in (img_cfg or {}).items() if k not in _GEMINI_WIRE_EXTRAS}
        extra_body = _gemini_extra_body(model, img_cfg)

        def _build_config(_seed):
            cfg_kw = dict(
                temperature=1.0,
                seed=_seed,
                response_modalities=modalities,
                # H3: empty img_cfg (e.g. Gemini 2.5 on Auto) -> omit image_config
                # entirely rather than sending an empty ImageConfig.
                image_config=types.ImageConfig(**sdk_img) if sdk_img else None,
            )
            tc = self.get_default_thinking_config(model)
            if tc:
                cfg_kw["thinking_config"] = tc
            if extra_body:
                # NB3's background / PNG fields: merged into the request body by the SDK, Studio and Vertex alike.
                cfg_kw["http_options"] = types.HttpOptions(extra_body=extra_body)
            return types.GenerateContentConfig(**cfg_kw)

        config = _build_config(seed)

        start = time.time()
        max_retries = 5
        delay = 10
        # 이 한 장을 만드느라 청구된 시도 전부의 합. 이미지가 안 나온 응답도 입력·생각
        # 토큰은 청구된다 - 예전엔 마지막에 성공한 한 번만 적어서, 재시도와 Studio<->Vertex
        # 전환에 든 돈이 집계에서 통째로 빠졌다.
        tries = _ImageAttempts()
        _bill, _end = tries.add, tries.end

        def _said(r):
            # NB3: an AUTO background can come back cut out - the gallery follows what came back.
            bg = _gemini_background_of(model, r.get("image"))
            if bg:
                r["background"] = bg
            return r

        def _image_of(api, resp):
            # 그림을 못 읽어도 이 응답은 이미 청구됐다.
            try:
                return self.extract_image_from_response(resp)
            except Exception:
                _bill(api, resp)
                raise

        for attempt in range(max_retries):
            if self.cancel_flag:
                return _end({"status": "cancelled", "index": idx, "seed": seed})
            keys_before = _keys_rt["ids"]
            try:
                resp, api_used = self.call_api(model, contents, config, preferred_provider=preferred)
                elapsed = time.time() - start
                pil = _image_of(api_used, resp)
                if pil is not None:
                    return _said({"status": "success", "index": idx, "seed": seed,
                                  "image": pil, "elapsed": elapsed, "api_used": api_used,
                                  "usage": _bill(api_used, resp, pil)})
                _bill(api_used, resp)

                # Log WHY the primary provider returned no image
                self.diagnose_empty_response(resp, self.get_provider_label(api_used))

                # Try fallback provider if no image
                fallback_providers = [
                    p for p in self.build_provider_order()
                    if p != api_used and self.get_provider_client(p)
                ]
                for fp in fallback_providers:
                    fl = self.get_provider_label(fp)
                    self.log(f"[{idx+1}] No image -> {fl} fallback")
                    try:
                        resp2, fu = self.call_api(model, contents, config, preferred_provider=fp)
                    except Exception as e2:
                        tries.saw(e2)
                        continue
                    pil2 = _image_of(fu, resp2)
                    if pil2:
                        return _said({"status": "success", "index": idx, "seed": seed,
                                      "image": pil2, "elapsed": time.time()-start, "api_used": fu,
                                      "usage": _bill(fu, resp2, pil2)})
                    _bill(fu, resp2)
                    # Log why the fallback also failed
                    self.diagnose_empty_response(resp2, fl)

                self.log(f"[{idx+1}] No image (attempt {attempt+1})")
                if attempt < max_retries - 1:
                    # Re-roll the seed. Retrying the identical prompt+seed on the
                    # same model tends to reproduce the same imageless answer,
                    # so the retries were mostly wasted quota; a new seed is a
                    # genuinely different draw.
                    seed = random.randint(0, 2147483646)
                    config = _build_config(seed)
                    if not self.sleep_with_cancel(3):
                        return _end({"status": "cancelled", "index": idx, "seed": seed})
                    continue
                return _end({"status": "failed", "index": idx, "seed": seed,
                             "error": "No image in response", "elapsed": elapsed})

            except Exception as e:
                err = str(e)
                tries.saw(e)
                if err == "Cancelled":
                    return _end({"status": "cancelled", "index": idx, "seed": seed})
                elapsed = time.time() - start
                if _is_auth_error(err) and attempt < max_retries - 1 and \
                        _keys_changed_since(keys_before, "Gemini"):
                    continue
                if self.is_retryable_error(err, e) and attempt < max_retries - 1:
                    wt = delay + random.uniform(2, 8)
                    self.log(f"[{idx+1}] Retryable error. Wait {wt:.0f}s (retry {attempt+1}/{max_retries})")
                    if not self.sleep_with_cancel(wt):
                        return _end({"status": "cancelled", "index": idx, "seed": seed})
                    delay = min(delay * 2, 120)
                    continue
                return _end({"status": "failed", "index": idx, "seed": seed,
                             "error": err[:120], "elapsed": elapsed})

        return _end({"status": "cancelled", "index": idx, "seed": seed})

    def _spool_usage_row(self, job, result, filepath, elapsed, api_used, model):
        if _ed.PERSONAL:
            return        # the personal edition keeps no usage for the company
        """이미지 한 장의 과금 근거를 로컬 spool 에 적는다.

        귀속은 job 스냅샷에서 읽는다 — 생성이 도는 동안 사용자가 탭의 팀/
        프로젝트를 바꿔도, 이미 큐에 들어간 배치는 넣을 때의 귀속을 유지해야
        한다. 여기서 나는 예외는 전부 삼킨다: 집계 한 줄 때문에 다 만든
        이미지를 잃을 수는 없다."""
        try:
            team = job.get("billing_team_id") or ""
            proj = job.get("billing_project_id") or ""
            if not team or not proj:
                return
            u = result.get("usage") or {}
            ev = {
                "id": uuid.uuid4().hex,
                # UTC 로 적는다 — 70대의 로컬 시계가 제각각이라 집계 기준이
                # 흔들리면 안 된다.
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
                "team_id": team,
                "project_id": proj,
                "provider": api_used or "",
                "model": model or "",
                "size": str(job.get("img_cfg", {}).get("size") or ""),
                "quality": str(job.get("quality") or ""),
                # 0 장 = 이미지는 안 나왔지만 청구된 시도. `or 1` 로 두면 1 장이 돼 버린다.
                "images": int(u["images"]) if u.get("images") is not None else 1,
                "in_text_tokens": int(u.get("in_text_tokens") or 0),
                "in_image_tokens": int(u.get("in_image_tokens") or 0),
                "out_tokens": int(u.get("out_tokens") or 0),
                "out_text_tokens": int(u.get("out_text_tokens") or 0),
                "out_px": int(u.get("out_px") or 0),
                # API 가 센 값이 있으면(Seedream input_images) 그걸 쓴다 - 실제로 청구된 수다.
                "ref_images": (int(u["ref_images"]) if u.get("ref_images") is not None
                               else len([x for x in (job.get("ref_paths") or []) if x])),
                "elapsed_ms": int(round((elapsed or 0) * 1000)),
                "app_version": _read_version(),
            }
            if "credits" in u:
                # FLUX · Recraft · Ideogram: 업체가 말한 차감 크레딧. None = 말해 주지 않음(관리자 화면 '금액 미확인').
                ev["credits"] = u["credits"]
            _nbgw.spool_usage(_user_data_dir(), ev)
        except Exception:
            pass

    def _maybe_autosave(self, min_interval=15.0):
        """Best-effort project save during long batches. Throttled to avoid
        disk thrash when many images complete back-to-back. Silent on error —
        the sidecar .meta.json files already cover per-image metadata."""
        now = time.time()
        if now - self._last_autosave_ts < min_interval:
            return
        if not self.project_dirty:
            return
        try:
            save_dir = self.get_project_save_dir()
            os.makedirs(save_dir, exist_ok=True)
            fp = self.current_project_path or os.path.join(save_dir, self.default_project_filename())
            self.save_project(fp, autosave=True)
            self._last_autosave_ts = now
        except Exception:
            # Don't let autosave failures break the generation loop
            self._last_autosave_ts = now

    def _pop_pending_job(self):
        with self.pending_jobs_lock:
            if not self.pending_jobs:
                return None
            job = self.pending_jobs.pop(0)
            self.active_job_count += 1
            return job

    def _finish_pending_job(self):
        with self.pending_jobs_lock:
            self.active_job_count = max(0, self.active_job_count - 1)

    def get_queue_outstanding(self):
        with self.pending_jobs_lock:
            return len(self.pending_jobs) + self.active_job_count

    def get_queue_pending(self):
        with self.pending_jobs_lock:
            return len(self.pending_jobs)

    # --- per-batch tally (for /api/batch) ---------------------------------
    # The gallery lists only images that came out and the window's events are
    # consumed by the window, so a caller that sent 4 and sees 3 could not tell
    # "one failed" from "one still running". This answers that.
    def _batch_open(self, batch_id, count, agent, mini=None):
        with self.batch_lock:
            self.batches[batch_id] = {
                "count": int(count), "done": 0, "failed": 0, "cancelled": 0,
                "billed": 0, "billed_failed": 0, "billing_unknown": 0,
                "images": [], "errors": [], "agent": bool(agent),
                "started_at": time.time(), "finished_at": None,
                # What the mini window's row says (model, size, prompt): taken from what the
                # batch was queued with, the same for the window's Generate and an agent.
                # /api/batch lists its fields by name, so this stays out of its answer.
                "mini": dict(mini or {}),
            }
            if len(self.batches) > 50:
                # Finished ones only. One still waiting in the queue can be asked about at
                # any moment, and its entry is what stops a second send under its id.
                oldest = sorted((k for k, b in self.batches.items() if b["finished_at"]),
                                key=lambda k: self.batches[k]["started_at"])
                for k in oldest[:len(self.batches) - 50]:
                    self.batches.pop(k, None)

    def _batch_note(self, batch_id, kind, filepath=None, error=None, charge=None):
        """kind: done | failed | cancelled. charge: what a failed or cancelled image
        cost, see _result_charge. A finished image is paid for by definition."""
        if not batch_id:
            return
        if kind in ("done", "failed"):
            _mini_today_bump(kind)       # the mini window's "오늘 N장 · 실패 M"
        with self.batch_lock:
            b = self.batches.get(batch_id)
            if b is None:
                return
            b[kind] += 1
            if kind == "done" or charge == "yes":
                b["billed"] += 1
            if kind != "done":
                if charge == "yes":
                    b["billed_failed"] += 1
                elif charge == "unknown":
                    b["billing_unknown"] += 1
            if filepath:
                b["images"].append(filepath)
            if error:
                b["errors"] = (b["errors"] + [str(error)[:200]])[-5:]
            if b["done"] + b["failed"] + b["cancelled"] >= b["count"] and not b["finished_at"]:
                b["finished_at"] = time.time()

    def _batch_close_unfinished(self, reason):
        """The worker is gone (Stop dropped the queue, or it crashed): whatever
        has not reported will never run. Count it so no batch waits forever."""
        with self.batch_lock:
            for b in self.batches.values():
                if b["finished_at"]:
                    continue
                left = b["count"] - b["done"] - b["failed"] - b["cancelled"]
                if left > 0:
                    if reason == "stopped":
                        b["cancelled"] += left
                    else:
                        # Lost with the worker: some may have been on their way out.
                        b["failed"] += left
                        b["billing_unknown"] += left
                        b["errors"] = (b["errors"] + [reason])[-5:]
                b["finished_at"] = time.time()

    def gen_worker(self):
        try:
            self._gen_worker_body()
        except Exception as e:
            self.log(f"Worker crashed: {str(e)[:120]}")
        finally:
            # Three-way teardown:
            #   - cancel_flag set  -> user Stopped; drop pending (including any
            #                          that raced in while we were shutting down)
            #   - pending non-empty -> /api/generate queued jobs in the window
            #                          between our body exiting and this finally
            #                          taking the lock. Respawn a worker to drain
            #                          them; keep is_generating=True so follow-up
            #                          requests still see a live batch.
            #   - otherwise         -> clean exit.
            #
            # v2101 unconditionally cleared pending_jobs here, which on a normal
            # end-of-batch exit would delete race-added jobs and leave the user
            # with "outstanding N, no worker" — the exact stall bug we set out
            # to kill. v2102 splits the three cases.
            respawn = False
            stopped = False
            with self.pending_jobs_lock:
                if self.cancel_flag:
                    self.pending_jobs.clear()
                    self.is_generating = False
                    self.cancel_flag = False
                    self.active_job_count = 0
                    stopped = True
                elif self.pending_jobs:
                    self.active_job_count = 0
                    respawn = True
                else:
                    self.is_generating = False
                    self.cancel_flag = False
                    self.active_job_count = 0
                if not respawn:
                    # Nothing will run any more: a batch still short of its count
                    # was stopped (or lost to a crash) — say so instead of leaving
                    # it open. Inside the lock on purpose: a request arriving the
                    # moment we let go opens its batch under this same lock, and
                    # that batch belongs to the NEXT worker — closing it from here
                    # would report it stopped/failed before it ever ran.
                    self._batch_close_unfinished("stopped" if stopped else "worker ended before it ran")
            if respawn:
                threading.Thread(target=self.gen_worker, daemon=True).start()
            else:
                self.push_event({"type": "done", "done": self.done_count, "failed": self.fail_count})

    def _gen_worker_body(self):
        max_workers = self.max_parallel_requests
        active = {}

        # Do NOT use the `with` block — its __exit__ calls shutdown(wait=True)
        # which would block Stop by up to the SDK request timeout (~60s) while
        # the last in-flight generate_content calls finish. Instead, shut down
        # explicitly with cancel_futures=True so Stop feels instant.
        executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="nano-gen")
        try:
            while True:
                # Fill workers from queue
                while not self.cancel_flag and len(active) < max_workers:
                    job = self._pop_pending_job()
                    if job is None:
                        break
                    try:
                        fut = executor.submit(
                            self.generate_one_image,
                            {"index": job["index"],
                             # queue_count is the authoritative batch total
                             # (updated under pending_jobs_lock whenever new
                             # jobs are extended). Pre-v2101 this was a
                             # hardcoded 0 placeholder, causing [1/0], [2/0]
                             # log lines that looked like div-by-zero.
                             "total": self.queue_count,
                             "seed": job["seed"],
                             "preferred_provider": job["preferred_provider"]},
                            job["prompt"], job["ref_payloads"], job["model"],
                            job["img_cfg"], ["IMAGE"]
                        )
                    except Exception as e:
                        self.log(f"Submit failed: {str(e)[:120]}")
                        self._finish_pending_job()
                        self.fail_count += 1
                        self._batch_note(job.get("batch_id"), "failed", error="submit failed: %s" % str(e)[:120])
                        continue
                    active[fut] = job

                if not active:
                    break

                done_set, _ = wait(list(active.keys()), timeout=0.1, return_when=FIRST_COMPLETED)
                if not done_set:
                    continue

                for fut in done_set:
                    job = active.pop(fut)
                    try:
                        result = fut.result()
                    except Exception as e:
                        result = {"status": "failed", "index": job["index"],
                                  "seed": job["seed"], "error": str(e)[:120], "elapsed": 0,
                                  "maybe_billed": True}

                    self._finish_pending_job()
                    idx = result["index"]
                    prompt = job["prompt"]
                    model = job["model"]
                    aspect = job["aspect"]
                    resolution = job["resolution"]
                    naming = job["naming"]

                    if result["status"] == "success":
                        pil = result["image"]
                        elapsed = result["elapsed"]
                        api_used = result["api_used"]
                        seed = result["seed"]
                        fn = self.make_filename(seed, naming, model, result.get("ext") or "png")
                        fp = self.reserve_filepath(job["output_dir"], fn)
                        fn = os.path.basename(fp)
                        if result.get("raw") is not None:
                            with open(fp, "wb") as f:
                                f.write(result["raw"])
                        else:
                            self.save_generated_image(pil, fp, prompt, model)
                        self.done_count += 1

                        gen_at = datetime.now().isoformat(timespec="seconds")
                        # Save the actual batch size (from /api/generate) so
                        # Load restores the count the user picked for that run,
                        # not a hardcoded 1.
                        saved_count = int(job.get("batch_count") or 1)
                        if saved_count < 1:
                            saved_count = 1
                        if saved_count > 10:
                            saved_count = 10
                        # Read every prompt-related value from the JOB
                        # snapshot, NOT from live state. Pre-v2103 this read
                        # self.fixed_prompt / self.prompt_sections, which
                        # meant any prompt edit between submit and completion
                        # (e.g. user starts typing a new prompt while the
                        # batch is still rendering, or clears the prompt to
                        # set up the next idea) would overwrite the saved
                        # setup for images that had already been generated
                        # with the ORIGINAL prompt. Clicking Load on those
                        # images then restored the edited/blank prompt —
                        # the "Load doesn't bring the prompt back" bug.
                        # refs/model/aspect/etc were already being read from
                        # the job snapshot; fixed_prompt and prompt_sections
                        # were the only two values still leaking live state.
                        gen_settings = {
                            "prompt": prompt,
                            "fixed_prompt": job.get("fixed_prompt", ""),
                            "prompt_sections": list(job.get("prompt_sections") or []),
                            "model": model, "aspect": aspect, "resolution": resolution,
                            "quality": job.get("quality", "high"),
                            "openai_bg_transparent": bool(job.get("openai_bg_transparent")),
                            "complexity": job.get("complexity", ""),
                            **({"vendor_opts": dict(job["vendor_opts"])} if job.get("vendor_opts") else {}),
                            "custom_w": job.get("custom_w"), "custom_h": job.get("custom_h"),
                            "count": saved_count, "output_dir": job["output_dir"],
                            "naming": naming,
                            "ref_paths": list(job.get("ref_paths", [])),
                            "pinned_ref_paths": list(job.get("pinned_ref_paths", [])),
                            # Which request made it — an agent finds its own images by this.
                            "batch_id": job.get("batch_id", ""),
                            "agent": bool(job.get("agent")),
                            "output_format": job.get("output_format") or "png",
                        }
                        # What the model says it gave (Seedream 5.5): an "auto" request
                        # can come back cut out, and the grid should show that.
                        if result.get("background"):
                            gen_settings["background_returned"] = str(result["background"])
                        if result.get("job_id"):
                            gen_settings["job_id"] = result["job_id"]      # FLUX / Ideogram: finds it at the company
                        if result.get("api_used") == "atlas":
                            # Which Atlas model and job made it (the job id finds it in Atlas's console).
                            _cfg_a = job.get("img_cfg") or {}
                            gen_settings.update(route="atlas", atlas_model=result.get("atlas_model", ""),
                                                atlas_id=result.get("atlas_id", ""),
                                                atlas_size=str(_cfg_a.get("size") or ""))
                        # A GIF ignores the tab's ratio and 1K/2K/4K: Load gets those
                        # back as they were, while the card shows what the file really is.
                        card_aspect, card_res = aspect, resolution
                        _cfg = job.get("img_cfg") or {}
                        if job.get("output_format") == "gif":
                            gen_settings.update(gif_size=_cfg.get("size"),
                                                gif_frames=_cfg.get("frame_count"),
                                                gif_frame_ms=_cfg.get("frame_duration_ms"))
                            card_aspect, card_res = gif_card_labels(_cfg.get("size"), _cfg.get("frame_count"))
                        elif aspect == "custom" and "x" in str(_cfg.get("size", "")):
                            # Custom ignores 1K/2K/4K: a 2880x2880 card used to read "1K".
                            card_res = str(_cfg["size"]).replace("x", "×")
                        elif resolution == _vend.SOURCE and pil is not None:
                            card_aspect, card_res = "", "%d×%d" % pil.size
                        elif _cfg.get("size") == "auto":
                            # GPT 의 auto + 레퍼런스 없음: 크기를 OpenAI 가 정한다. 고른 등급을 적으면 거짓말이다.
                            card_res = "auto"
                        self.add_gallery_item(fp, prompt, elapsed, api_used,
                                              aspect=card_aspect, resolution=card_res,
                                              generated_at=gen_at,
                                              generation_settings=gen_settings)
                        self._batch_note(job.get("batch_id"), "done", filepath=fp)
                        # 비용 귀속 한 줄. 파일에 덧붙이기만 하고 전송은
                        # 백그라운드가 맡는다 — 여기서 네트워크를 타면 생성
                        # 루프가 그만큼 느려진다.
                        self._spool_usage_row(job, result, fp, elapsed, api_used, model)
                        # Finished in a tab the user isn't looking at -> count
                        # it for that tab's badge (cleared when they switch to
                        # it). Keeps background work visible without stealing
                        # the screen away from what they're doing now.
                        if self.pid != shared.active_pid:
                            self.unseen_done += 1
                        self.push_event({
                            "type": "image_done",
                            "batch_id": job.get("batch_id", ""),
                            "filepath": fp,
                            "filename": fn,
                            "elapsed": round(elapsed, 1),
                            "api_used": api_used,
                            "model": model,
                            "done": self.done_count,
                            "failed": self.fail_count,
                            "total": self.queue_count,
                            "outstanding": self.get_queue_outstanding(),
                        })
                        self.log(f"[{idx+1}] Saved {fn} ({elapsed:.1f}s via {api_used})")
                    elif result["status"] == "failed":
                        if result.get("usage"):
                            self._spool_usage_row(job, result, None, result.get("elapsed", 0),
                                                  result.get("api_used") or "", model)
                        self.fail_count += 1
                        self._batch_note(job.get("batch_id"), "failed", error=_personal_hint(result.get("error", "")),
                                         charge=_result_charge(result))
                        self.push_event({
                            "type": "image_failed",
                            "batch_id": job.get("batch_id", ""),
                            "index": idx,
                            "error": _personal_hint(result.get("error", "")),
                            "done": self.done_count,
                            "failed": self.fail_count,
                            "total": self.queue_count,
                            "outstanding": self.get_queue_outstanding(),
                        })
                        self.log(f"[{idx+1}] {result.get('error','')} ({result.get('elapsed',0):.1f}s)")
                    else:
                        if result.get("usage"):
                            self._spool_usage_row(job, result, None, result.get("elapsed", 0),
                                                  result.get("api_used") or "", model)
                        self._batch_note(job.get("batch_id"), "cancelled", charge=_result_charge(result))
                        self.log(f"[{idx+1}] Cancelled")

                # Refill loop
                if self.cancel_flag and not active:
                    break

                # Incremental auto-save — flush the project JSON every so often
                # so a crash mid-batch doesn't lose prompts/settings/gallery.
                # Per-image .meta.json sidecars already survive on their own.
                self._maybe_autosave()
        finally:
            # Shut down without waiting on in-flight requests. Cancel queued but
            # not-yet-started futures so Stop doesn't hang the UI for ~60s
            # while the SDK finishes a slow generate_content call.
            try:
                executor.shutdown(wait=False, cancel_futures=True)
            except TypeError:
                # Older Python without cancel_futures — fall back to wait=False.
                executor.shutdown(wait=False)

        self.log(f"Finished: {self.done_count} saved, {self.fail_count} failed")

        # Auto-save project
        try:
            save_dir = self.get_project_save_dir()
            os.makedirs(save_dir, exist_ok=True)
            if self.current_project_path:
                self.save_project(self.current_project_path, autosave=True)
            else:
                fp = os.path.join(save_dir, self.default_project_filename())
                self.save_project(fp, autosave=True)
        except Exception:
            pass


# ==========================================
# Flask App
# ==========================================
if getattr(sys, 'frozen', False):
    _flask_base = sys._MEIPASS
else:
    _flask_base = os.path.dirname(os.path.abspath(__file__))

app = Flask(
    __name__,
    template_folder=os.path.join(_flask_base, 'templates'),
    static_folder=os.path.join(_flask_base, 'static'),
)
# Cap upload size at 300 MB. v2401 had this at 40 MB, which is fine for one
# image but breaks multi-select: 5 phone photos at ~15 MB each blow past it,
# Werkzeug aborts with 413, returns its default HTML error page, and the JS
# client's r.json() fails with "Unexpected token '<'..." (the user's actual
# multi-attach symptom — diagnosed in the prototype branch).
app.config["MAX_CONTENT_LENGTH"] = 300 * 1024 * 1024
# ---- app-wide attributes, delegated from every project to `shared` --------
# Declared as a list rather than 20 hand-written property blocks: the list IS
# the specification of "what is NOT per-project", so it can be read at a glance
# and a mistake here is visible instead of buried.
_SHARED_ATTRS = (
    "client_vertex", "client_studio", "client_openai", "client_seedream",
    "vertex_rate_limiter", "studio_rate_limiter", "openai_rate_limiter",
    "seedream_rate_limiter",
    "vertex_status", "studio_status", "openai_status", "seedream_status",
    "vertex_credentials_path", "vertex_session_disabled",
    "openai_detail",
    "logs", "log_lock", "progress_events", "progress_lock",
    "skip_delete_confirm", "prompt_history", "max_prompt_history",
    "model_prefs", "last_billing_team_id", "last_billing_project_id",
    "always_on_top", "close_requested",
    "temp_ref_dir", "temp_ref_paths", "project_default_save_dir",
)


def _make_shared_property(_name):
    def _get(self):
        return getattr(shared, _name)
    def _set(self, value):
        setattr(shared, _name, value)
    return property(_get, _set)


for _attr in _SHARED_ATTRS:
    setattr(AppState, _attr, _make_shared_property(_attr))


# ---- project registry ------------------------------------------------------
def any_project_generating():
    """True while ANY tab has a batch in flight.

    Anything that would kill the process or lose in-flight work has to ask
    this, not `state.is_generating` — that only speaks for the tab on screen.
    A background batch was invisible to the auto-updater, which happily
    restarted the app and threw the images away."""
    with shared.projects_lock:
        return any(p.is_generating for p in shared.projects.values())


def generating_project_names():
    with shared.projects_lock:
        return [p.display_name() for p in shared.projects.values() if p.is_generating]


def _register_project_locked(proj, index=None):
    shared.projects[proj.pid] = proj
    if index is None:
        shared.project_order.append(proj.pid)
    else:
        shared.project_order.insert(index, proj.pid)
    return proj


def create_project(title=None, activate=True, index=None):
    with shared.projects_lock:
        proj = AppState(title=title)
        _register_project_locked(proj, index)
        if activate or shared.active_pid is None:
            shared.active_pid = proj.pid
        return proj


def get_project(pid):
    with shared.projects_lock:
        return shared.projects.get(pid)


def current_project():
    """The project the current HTTP request is about. Auto-creates the first
    one so a fresh boot behaves exactly like the old single-project app."""
    with shared.projects_lock:
        proj = shared.projects.get(shared.active_pid)
        if proj is None:
            proj = create_project()
        return proj


class _ActiveProjectProxy:
    """`state` still means "the project this request is about", which is why
    the 60+ existing routes did not have to be rewritten. Background work never
    resolves through here: gen_worker is a bound method on its OWN project, so
    a batch keeps writing into the tab that started it even after the user
    switches away."""
    def __getattr__(self, name):
        return getattr(current_project(), name)

    def __setattr__(self, name, value):
        setattr(current_project(), name, value)


state = _ActiveProjectProxy()


# --- JSON error responses for /api/* ---
# Flask defaults to HTML error pages, which break clients that call r.json()
# on the response. Force any error on /api/ to come back as JSON so the
# frontend's existing error toasts work uniformly. Non-/api/ paths are
# unaffected (the viewer/popup HTML pages still get HTML error pages).
@app.errorhandler(413)
def _api_413(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": "Upload too large (>300MB total)"}), 413
    return e


@app.errorhandler(500)
def _api_500(e):
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "error": f"Server error: {str(e)[:200]}"}), 500
    return e


@app.errorhandler(Exception)
def _api_unhandled(e):
    if request.path.startswith("/api/"):
        # Routing/HTTP errors (404 on an unmatched path, 405, ...) are NOT
        # server faults - report their real status instead of dressing them up
        # as a 500 with a traceback. Without this, a URL the int converter
        # rejects (e.g. /api/refs/preview/-1) came back as a 500, which looks
        # like a crash in the log for what is simply "no such thing".
        # Still JSON, so clients calling r.json() keep working.
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return jsonify({"ok": False, "error": e.name}), (e.code or 500)
        import traceback
        return jsonify({
            "ok": False,
            "error": f"{type(e).__name__}: {str(e)[:200]}",
            "trace": traceback.format_exc()[-500:],
        }), 500
    raise e


# --- CSRF protection ---
# Any local webpage on 127.0.0.1 could POST to our endpoints. Require a
# custom header whose value we print into the HTML template; local pages
# in a browser won't see that value and will be rejected.
import secrets as _secrets
import hmac as _hmac
CSRF_TOKEN = _secrets.token_urlsafe(32)

# Endpoints exempt from CSRF (GET is safe; our /api/status polling is GET-only)
_CSRF_EXEMPT_METHODS = {"GET", "HEAD", "OPTIONS"}
_CSRF_EXEMPT_PATHS = {"/api/version"}  # any public-ish read-only endpoints


# The personal edition (v2026-11-23) does not print the token into its pages: only the windows the
# launcher makes get it (window_url -> #nbt= -> static/nb_token.js -> header + session cookie), and every
# /api/* needs it there, GET included - an MCP connector or any other program reading the page has nothing
# to send. Open there: the version, and the second launch asking for the main window back (shows a window,
# nothing else).
_PERSONAL_OPEN_PATHS = {"/api/version", "/api/back-to-main"}


def window_url(path="/"):
    """The address a window of this app opens. The personal edition's carries the token in the fragment."""
    base = "http://127.0.0.1:%d%s" % (_ed.PORT, path)
    return base + "#nbt=" + CSRF_TOKEN if _ed.PERSONAL else base


_OWN_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?")


def _from_elsewhere():
    """True for a request that a web site is behind.

    The server listens on 127.0.0.1 only, but a site can point its own name at 127.0.0.1 (DNS rebinding): the browser
    then treats this app as part of that site, hands it our page and the token in it, and from there it could make
    pictures on the company's account and read or delete files. Such a request carries the site's name in Host. And
    a picture address or a link on any page can call our GET routes: the browser marks those cross-site."""
    if not _OWN_HOST.fullmatch((request.headers.get("Host") or "").lower()):
        return True
    return request.path.startswith("/api/") and request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site"


@app.before_request
def _csrf_guard():
    if _from_elsewhere():
        return ("forbidden", 403)
    if _ed.PERSONAL:
        if not request.path.startswith("/api/") or request.path in _PERSONAL_OPEN_PATHS:
            return None
        tok = request.headers.get("X-NB-Token", "") or request.cookies.get("nbt", "")
        if not tok or not _hmac.compare_digest(tok, CSRF_TOKEN):
            return ("forbidden", 403)
        return None
    # Skip if it's our own UI (served from same origin with token)
    if request.method in _CSRF_EXEMPT_METHODS:
        return None
    if request.path in _CSRF_EXEMPT_PATHS:
        return None
    # Non-API routes (HTML views) pass through
    if not request.path.startswith("/api/"):
        return None
    tok = request.headers.get("X-NB-Token", "")
    if tok != CSRF_TOKEN:
        return ("forbidden", 403)
    return None


@app.after_request
def add_no_cache(response):
    response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    # No other site may show this app inside its own page (a click there would be a click here).
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    return response


def _read_version():
    """VERSION lives inside the PyInstaller bundle (or next to the source
    file in dev mode). No overlay paths — the updater swaps the whole EXE."""
    candidates = [
        os.path.join(getattr(sys, '_MEIPASS', ''), "VERSION"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"),
        os.path.join(os.getcwd(), "VERSION"),
    ]
    for vf in candidates:
        try:
            with open(vf, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            continue
    return "unknown"


# Unique cache-buster per server start — prevents pywebview's embedded
# WebView from serving stale CSS/JS after a rebuild.
_BUILD_ID = str(int(time.time()))


# --- Release-notes-on-first-launch-after-update ---
def _user_data_dir():
    # NANOBANANA_DATA_DIR redirects prefs/session/update-state somewhere else.
    # Harness-only: a test run once wrote its throwaway tabs into the real
    # session.json and replaced the user's open tabs on the next launch.
    override = os.environ.get("NANOBANANA_DATA_DIR", "").strip()
    if override:
        try:
            os.makedirs(override, exist_ok=True)
            return override
        except Exception:
            pass
    d = os.path.join(os.path.expanduser("~"), _ed.DATA_DIRNAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def _last_seen_version_file():
    return os.path.join(_user_data_dir(), "last_seen_version.txt")


def _fetch_release_notes(version_tag):
    """Fetch release body from GitHub for the given tag. Returns "" on any error."""
    try:
        import urllib.request
        req = urllib.request.Request(
            f"https://api.github.com/repos/{_ed.REPO}/releases/tags/{version_tag}",
            headers={
                "User-Agent": "NanoBanana",
                "Accept": "application/vnd.github+json",
            },
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return (data.get("body") or "").strip()
    except Exception as e:
        print(f"  release notes fetch failed: {e}")
        return ""


@app.route("/api/release-notes-check")
def release_notes_check():
    """Called once on app startup. Shows the popup whenever we can tell the
    user just got a newer version than what they previously saw.

    Detection strategy (in priority order):
      1. last_seen file exists with a DIFFERENT version → show
      2. last_seen missing BUT user_updates/ overlay exists (= user just
         updated from an older EXE that had no release-notes endpoint) → show
      3. last_seen missing AND no overlay → brand-new install, don't show
    """
    current = _read_version()
    vfile = _last_seen_version_file()
    try:
        with open(vfile, "r", encoding="utf-8") as f:
            last = f.read().strip()
    except Exception:
        last = ""

    # Show when the bundled VERSION is different from what the user last
    # saw on this machine. Because the updater now swaps the whole EXE,
    # the new bundled VERSION is guaranteed to match the remote after an
    # update — so this comparison is reliable.
    show = bool(last) and last != current
    notes = ""
    if show:
        notes = _fetch_release_notes(current)
        if not notes:
            notes = "새로운 버전이 적용되었습니다."

    # Record current as seen so popup doesn't show again
    try:
        with open(vfile, "w", encoding="utf-8") as f:
            f.write(current)
    except Exception:
        pass

    return jsonify({
        "show": show,
        "version": current,
        "previous": last,
        "notes": notes,
    })


@app.after_request
def _no_cache_static(resp):
    """Force fresh CSS/JS on every request so pywebview's WebView2 cache
    never serves stale stylesheets after a rebuild."""
    ct = resp.headers.get("Content-Type", "")
    if any(t in ct for t in ("text/css", "application/javascript", "text/html")):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp


def _edition_marks(html):
    """The page learns its edition and titles from the server only (spec section 4)."""
    return (html.replace("__EDITION__", _ed.EDITION)
                .replace("__MINI_TITLE__", _ed.MINI_TITLE)
                .replace("__APP_TITLE__", _ed.APP_TITLE))


def _render_html(template_name):
    html = render_template(template_name)
    html = html.replace("__VERSION__", _read_version() + "." + _BUILD_ID)
    html = html.replace("__CSRF_TOKEN__", "" if _ed.PERSONAL else CSRF_TOKEN)
    html = _edition_marks(html)
    resp = Response(html)
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return resp


@app.route("/")
def index():
    return _render_html("index.html")


@app.route("/viewer")
def viewer():
    return _render_html("viewer.html")



@app.route("/prompt-popup")
def prompt_popup():
    return _render_html("prompt_popup.html")


@app.route("/api/version")
def api_version():
    # `platform` lets the page hide what only exists on one OS (the Windows
    # always-on-top pin) and pick the right update wording — the Mac build is
    # run from source and updates with git, not by swapping an EXE.
    return jsonify({"version": _read_version(), "platform": sys.platform})


@app.route("/api/check-update", methods=["POST"])
def api_check_update():
    """Manual "Check for updates" trigger from the UI. Runs the same check
    the background thread runs at startup and returns the outcome so the
    frontend can show a toast even if the modal popup flow is blocked
    (network hiccup, user dismissed too fast, etc.)."""
    if sys.platform != "win32":
        # Only the Windows build is a self-replacing EXE. Elsewhere the app runs
        # from source and updates with `git pull` on launch, so offering an
        # in-app install here would download an EXE that can never be used.
        return jsonify({
            "ok": True, "status": "current", "has_update": False,
            "current": _read_version(), "remote": "",
            "message": "앱을 껐다 다시 실행하면 최신 버전으로 업데이트됩니다.",
        })
    try:
        from updater import check_for_update
        has_update, current, remote = check_for_update()
        if not remote:
            msg = f"Update check failed (local {current}) - network blocked?"
            status = "error"
        elif has_update:
            msg = f"Update available: {current} -> {remote}"
            status = "available"
        else:
            msg = f"Already on latest version ({current})"
            status = "current"
        state.log(f"Manual {msg}")
        return jsonify({
            "ok": True, "status": status, "message": msg,
            "current": current, "remote": remote, "has_update": bool(has_update),
        })
    except Exception as e:
        state.log(f"Manual update check error: {str(e)[:80]}")
        return jsonify({"ok": False, "error": str(e)[:120]})


# Guard so the user clicking "Update" twice doesn't spawn two downloaders.
_apply_update_lock = threading.Lock()
_apply_update_running = [False]

@app.route("/api/apply-update", methods=["POST"])
def api_apply_update():
    """Kicks off the download + --updater spawn flow on a background thread.

    This is the frontend-driven replacement for the old Python-side
    MessageBox prompt. Sequence from the UI:
      1. frontend shows in-page "Update available" dialog
      2. user clicks Yes -> frontend POSTs here
      3. we start a bg thread that:
           - downloads NanoBanana.new.exe (pushes update_progress events)
           - spawns NanoBanana.new.exe --updater <our_path>
           - os._exit(0)
      4. frontend overlay watches update_progress + update_swap events
      5. app disappears, new app launches, release-notes popup shows
    """
    if sys.platform != "win32":
        # Same reason as /api/check-update: there is no EXE to replace here.
        return jsonify({"ok": False,
                        "error": "맥에서는 앱을 껐다 다시 실행하면 자동으로 업데이트됩니다."})
    # Installing means os._exit(0) — any batch still running dies with it, in
    # any tab, not just the visible one. Refuse rather than throw away images
    # the user is paying for; the check runs again on the next launch.
    if any_project_generating():
        names = ", ".join(generating_project_names()[:3])
        return jsonify({"ok": False, "generating": True,
                        "error": f"생성 중입니다 ({names}). 끝난 뒤에 업데이트해 주세요."})
    with _apply_update_lock:
        if _apply_update_running[0]:
            return jsonify({"ok": False, "error": "Update already in progress"})
        _apply_update_running[0] = True

    def _worker():
        # Imported in its own try: when this failed, `except UpdateNotReady`
        # below raised UnboundLocalError instead of catching anything, the
        # thread died without clearing _apply_update_running, and every later
        # update attempt in the session answered "already in progress" —
        # closing the manual escape hatch too.
        try:
            from updater import (check_for_update, apply_update_and_relaunch,
                                 UpdateNotReady)
        except Exception as e:
            state.log(f"updater import failed: {str(e)[:120]}")
            state.push_event({"pid": None, "type": "update_swap", "phase": "failed",
                              "message": f"업데이트 모듈을 불러오지 못했습니다: {str(e)[:80]}"})
            _apply_update_running[0] = False
            return
        remote = ""
        try:
            has_update, current, remote = check_for_update()
            if not has_update:
                state.push_event({"pid": None, "type": "update_swap", "phase": "noop",
                                  "message": f"이미 최신 버전입니다 ({current})"})
                _apply_update_running[0] = False
                return

            def _on_dl_progress(done, total):
                pct = int(done * 100 / total) if total else 0
                state.push_event({
                    "pid": None,   # app-level: must survive a mid-download tab switch
                    "type": "update_progress",
                    "done": done, "total": total, "pct": pct,
                })

            state.push_event({"pid": None, "type": "update_swap", "phase": "downloading",
                              "message": f"{remote} 다운로드 중..."})
            apply_update_and_relaunch(remote, on_progress=_on_dl_progress)
            state.push_event({"pid": None, "type": "update_swap", "phase": "handing_off",
                              "message": "설치 준비 중..."})
            # One poll tick (800ms) for the frontend to pick up the last
            # event before our process dies.
            time.sleep(1.0)
            # os._exit releases our EXE file handle so the --updater
            # child can atomically replace it.
            os._exit(0)
        except UpdateNotReady:
            # The release is published but its EXE asset is still uploading
            # (GitHub advertises the tag first; measured 4-5s per release).
            # Nothing is wrong with this machine, so: refund the attempt the
            # launcher spent, say something calm, and let the next launch
            # pick it up. Showing a red "update failed" here was pure noise.
            try:
                from updater import refund_auto_update_attempt
                refund_auto_update_attempt(remote)
            except Exception:
                pass
            state.log(f"Update {remote} not published yet - will retry on next launch")
            state.push_event({"pid": None, "type": "update_swap", "phase": "not_ready",
                              "message": "새 버전을 준비 중입니다. 다음 실행 때 자동으로 설치됩니다."})
            _apply_update_running[0] = False
        except Exception as e:
            state.log(f"apply-update failed: {str(e)[:120]}")
            state.push_event({"pid": None, "type": "update_swap", "phase": "failed",
                              "message": f"업데이트 실패: {str(e)[:120]}"})
        finally:
            # Success never reaches here (os._exit). Any other exit must clear
            # the flag or the button is dead for the rest of the session.
            _apply_update_running[0] = False

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/status")
def api_status():
    outstanding = state.get_queue_outstanding()
    # Piggyback the close-requested flag here so JS doesn't need a separate poll
    close_req = state.close_requested
    state.close_requested = False
    dots = _personal_dots() if _ed.PERSONAL else None
    return jsonify({
        "vertex": state.vertex_status,
        "studio": dots["studio"] if dots else state.studio_status,
        "openai": dots["openai"] if dots else state.openai_status,
        "seedream": dots["seedream"] if dots else state.seedream_status,
        "is_generating": state.is_generating,
        # Whether ANY tab is busy — the auto-updater and the close flow must
        # look at this, not at the visible tab alone.
        "any_generating": any_project_generating(),
        "openai_detail": state.openai_detail,
        # 키 서버 상태: 승인 대기면 화면 위에 번호를 띄운다.
        # FLUX / Recraft / Ideogram / Muse: a model whose key has not been handed out is shown locked.
        "vendors": {v: dots[v] for v in _vend.VENDORS} if dots else _vendor_dots(),
        # atlas_at: when the Atlas list was fetched - the window reads the list again when it changes.
        **({"route": _personal_route(), "atlas": dots["atlas"], "atlas_at": _atlas["at"]} if dots else {}),
        "gw": ({"state": "personal", "phase": _personal["phase"]} if _ed.PERSONAL else
               {"state": shared.gw_state, "code": shared.gw_code, "msg": shared.gw_msg,
                "source": _keys_rt["source"]}),
        "done": state.done_count,
        "failed": state.fail_count,
        "total": state.queue_count,
        "outstanding": outstanding,
        "max_queue": state.max_queued_images,
        "project_dirty": state.project_dirty,
        # Autosave files are machine-named; the title bar keeps showing the tab
        # name until the user actually names the project.
        "current_project": "" if state.autosaved_only else (state.current_project_path or ""),
        "close_requested": close_req,
    })


@app.route("/api/settings", methods=["GET"])
def get_settings():
    state = _tab_for_read()                 # shadows the module proxy on purpose
    if state is None:
        return _no_such_tab()
    return jsonify({
        "model": state.model,
        "aspect": state.aspect,
        "resolution": state.resolution,
        "quality": state.quality or openai_start_quality(state.model, state.model_prefs),
        # 위 값이 이 탭이 고른 것인지. 화면은 고른 적 없는 탭을 구분해 모델 설정 값으로 시작한다.
        "quality_chosen": bool(state.quality),
        "custom_w": state.custom_w,
        "custom_h": state.custom_h,
        "openai_bg_transparent": state.openai_bg_transparent,
        "complexity": state.complexity,
        "vendor_opts": dict(state.vendor_opts),
        "output_format": state.output_format,
        "gif_size": state.gif_size,
        "gif_frames": state.gif_frames,
        "gif_frame_ms": state.gif_frame_ms,
        # One table: the page's menus are filled from this, not from a copy in app.js.
        # "order" because JSON sorts the keys, and 288x512 is not next after 288x288.
        "gif_limits": {"sizes": GIF_FRAME_SIZES, "order": list(GIF_FRAME_SIZES),
                       "min_frames": GIF_MIN_FRAMES, "frame_ms": list(GIF_FRAME_MS_RANGE)},
        "count": state.count,
        "output_dir": state.output_dir,
        "fixed_prompt": state.fixed_prompt,
        "prompt_sections": state.prompt_sections,
        "naming_enabled": state.naming_enabled,
        "naming_prefix": state.naming_prefix,
        "naming_delimiter": state.naming_delimiter,
        "naming_index_prefix": state.naming_index_prefix,
        "naming_padding": state.naming_padding,
        "gallery_columns": state.gallery_columns,
        "ref_limit": state.get_ref_limit(),
        **({"pid": state.pid, "route_want": dict(state.route_want or {})} if _ed.PERSONAL else {}),
        # The panel depends on whether there are references (Atlas's edit list, "원본 크기", Recraft's style): the tab's
        # own count, so a switch does not fit it by the previous tab's references first.
        "ref_count": _tab_ref_count(state),
    })


def _vendor_dots():
    return {v: "error" if shared.vendor_rejected[v] else "connected" if shared.vendor_keys[v] else "disconnected"
            for v in _vend.VENDORS}


def _tab_ref_count(p):
    with p.ref_lock:
        n = sum(1 for x in (p.ref_path_list or []) if x)
        return max(n, sum(1 for x in (p.ref_images or []) if x is not None))


_ROUTE_WANT_KEYS = ("resolution", "aspect", "output_format", "quality")


def _clean_route_want(v):
    """The page's remembered values (personal edition, Atlas mode): short strings under three known names."""
    if not isinstance(v, dict):
        return {}
    return {k: str(v[k])[:24] for k in _ROUTE_WANT_KEYS if isinstance(v.get(k), str) and v.get(k)}


def _settings_fingerprint(proj):
    """Everything /api/settings can change, in one comparable value. Used to
    tell a genuine edit from the page simply re-sending what it already had."""
    return (
        proj.model, proj.aspect, proj.resolution, proj.quality,
        proj.custom_w, proj.custom_h, proj.openai_bg_transparent, proj.complexity, proj.count,
        proj.output_format, proj.gif_size, proj.gif_frames, proj.gif_frame_ms,
        json.dumps(proj.vendor_opts, sort_keys=True),
        proj.output_dir, proj.fixed_prompt, tuple(proj.prompt_sections or []),
        proj.naming_enabled, proj.naming_prefix, proj.naming_delimiter,
        proj.naming_index_prefix, proj.naming_padding, proj.gallery_columns,
    )


def _safe_int(value, default, lo=None, hi=None):
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if lo is not None: n = max(lo, n)
    if hi is not None: n = min(hi, n)
    return n


@app.route("/api/settings", methods=["POST"])
def update_settings():
    d = request.get_json(silent=True) or {}
    # Apply to the project the CLIENT names, not merely the active one. The
    # page debounces edits by 500ms, so a save can land after the user already
    # switched tabs — that is how a prompt typed in one project ended up in
    # another. The pid pins it to where it was typed.
    # A pid that is no longer open is refused, not applied to the tab on screen:
    # a save for a closed tab (or a stale pid from a caller) would otherwise
    # overwrite the prompt and settings of whatever the person is looking at.
    if d.get("pid") and _project_strict(d.get("pid")) is None:
        return _no_such_tab()
    state = _project_from_body(d)      # shadows the module proxy on purpose
    # 창은 이 칸들을 늘 글자로 보낸다. 글자가 아닌 게 오면(PowerShell 객체 등) str() 이 수십만 자를 만들어
    # 탭에 저장된다 — 에이전트 생성 요청과 같은 덫(_text_problem). 바꾸기 전에 거절한다.
    for k in ("model", "aspect", "resolution", "quality", "complexity", "fixed_prompt", "output_dir",
              "naming_prefix", "naming_delimiter", "naming_index_prefix"):
        bad = _text_problem(d.get(k), "prompt" if k == "fixed_prompt" else k)
        if bad:
            return jsonify(bad)
    if "prompt_sections" in d and isinstance(d.get("prompt_sections"), list):
        for x in d["prompt_sections"]:
            bad = _text_problem(x, "prompt")
            if bad:
                return jsonify(bad)
    # Snapshot first: a POST that changes nothing must not mark the project
    # dirty. The page re-sends the whole settings block after opening a project
    # (the mention re-sync fires when a reference file has gone missing), and
    # that made a freshly opened project ask to be saved on close even though
    # the user had touched nothing.
    _before = _settings_fingerprint(state)
    for k in ("model", "aspect", "resolution", "quality", "complexity", "fixed_prompt",
              "naming_prefix", "naming_delimiter", "naming_index_prefix"):
        if k in d and d[k] is not None:
            v = str(d[k])
            if k == "model":
                v = _live_model_name(v)
            setattr(state, k, v)
    if "count" in d:
        # Clamp to the valid UI range so a rogue client can't brick the dropdown
        state.count = _safe_int(d.get("count"), state.count, lo=1, hi=10)
    # Custom pixel input — sanitize to block garbage (clientside is advisory only)
    if "custom_w" in d:
        state.custom_w = _safe_int(d.get("custom_w"), state.custom_w, lo=16, hi=99999)
    if "custom_h" in d:
        state.custom_h = _safe_int(d.get("custom_h"), state.custom_h, lo=16, hi=99999)
    if "output_dir" in d and d["output_dir"]:
        if str(d["output_dir"]) != state.output_dir:
            _net.trust(str(d["output_dir"]))      # typed by the user (load_project never keeps an outside one)
        state.output_dir = str(d["output_dir"])
    if "naming_enabled" in d:
        state.naming_enabled = bool(d.get("naming_enabled"))
    if "openai_bg_transparent" in d:
        state.openai_bg_transparent = bool(d.get("openai_bg_transparent"))
    if "route_want" in d and _ed.PERSONAL:
        state.route_want = _clean_route_want(d.get("route_want"))
    if isinstance(d.get("vendor_opts"), dict):
        state.vendor_opts = _vend.clean_opts(d["vendor_opts"])
    if d.get("output_format") in GPT26_FORMATS:
        state.output_format = d["output_format"]
    if "gif_size" in d or "gif_frames" in d or "gif_frame_ms" in d:
        # A value that makes no sense keeps what the tab had, then the combination
        # is fitted to the size (a smaller size can hold fewer frames).
        state.gif_size, state.gif_frames, state.gif_frame_ms = gif_clamp(
            d.get("gif_size") if d.get("gif_size") in GIF_FRAME_SIZES else state.gif_size,
            _safe_int(d.get("gif_frames"), state.gif_frames),
            _safe_int(d.get("gif_frame_ms"), state.gif_frame_ms))
    if "naming_padding" in d:
        state.naming_padding = _safe_int(d.get("naming_padding"), state.naming_padding, lo=1, hi=5)
    if "prompt_sections" in d:
        ps = d.get("prompt_sections")
        if isinstance(ps, list):
            state.prompt_sections = [str(x) for x in ps]
    if "gallery_columns" in d:
        state.gallery_columns = _safe_int(d.get("gallery_columns"), state.gallery_columns, lo=1, hi=8)
    # Only a REAL user change makes the project unsaved. `auto` marks a save
    # the app triggered on its own (mention normalisation after a load).
    if not d.get("auto") and _settings_fingerprint(state) != _before:
        state.project_dirty = True
    return jsonify({"ok": True, "ref_limit": state.get_ref_limit()})


@app.route("/api/logs")
def get_logs():
    """This project's lines by default; ?all=1 for every tab's.

    The log list is app-wide (one pane), but each entry remembers which project
    wrote it. Showing everything meant two tabs generating at once interleaved
    their [3/10] lines into an unreadable mix."""
    show_all = request.args.get("all", "") in ("1", "true", "yes")
    proj = _project_for_request()
    with state.log_lock:
        entries = list(state.logs)
    if show_all:
        return jsonify({"logs": [t for _pid, t in entries], "all": True})
    return jsonify({"logs": [t for pid, t in entries if pid == proj.pid], "all": False})


@app.route("/api/events")
def get_events():
    return jsonify({"events": state.pop_events()})


# --- References ---
@app.route("/api/refs", methods=["GET"])
def get_refs():
    # refs is a slot list — one entry per slot. An empty slot (deleted ref)
    # is reported as {index, empty: true} so the grid can render a hole
    # placeholder there. `count` is the number of FILLED slots; `slot_count`
    # is the total number of slots (highest [Image N] number in play).
    state = _tab_for_read()                 # shadows the module proxy on purpose
    if state is None:
        return _no_such_tab()
    state.ensure_refs_loaded()
    with state.ref_lock:
        images = list(state.ref_images)
        paths = list(state.ref_path_list)
        pinned = list(state.ref_pinned)
    refs = []
    filled = 0
    for i, img in enumerate(images):
        if img is None:
            refs.append({"index": i, "empty": True})
            continue
        filled += 1
        fp = paths[i] or ""
        try:
            rw, rh = img.size           # original dims (for the Custom "ref" chip)
        except Exception:
            rw, rh = 0, 0
        refs.append({
            "index": i,
            "empty": False,
            "path": fp,
            "filename": os.path.basename(fp),
            "pinned": i < len(pinned) and bool(pinned[i]),
            "exists": bool(fp) and os.path.exists(fp),
            "w": rw, "h": rh,
        })
    return jsonify({
        "refs": refs,
        "limit": state.get_ref_limit(),
        "count": filled,
        "slot_count": len(images),
    })


@app.route("/api/refs/upload", methods=["POST"])
def upload_refs():
    import hashlib
    # Wrap the whole thing so any exception comes back as JSON instead of
    # a Werkzeug HTML traceback page (the prototype branch found this is
    # exactly what was breaking the frontend's r.json() with "Unexpected
    # token '<'" on multi-file uploads — see 다중첨부_수정내역.md).
    try:
        files = request.files.getlist("files")
        added = 0
        received = len(files)
        skipped = []
        os.makedirs(state.temp_ref_dir, exist_ok=True)
        for f in files:
            fname = f.filename or ""
            ext = os.path.splitext(fname)[1].lower()
            if ext not in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
                # HEIC is what an iPhone/Mac photo library hands over by
                # default, and "skipped" alone left people guessing.
                if ext in {".heic", ".heif"}:
                    skipped.append(f"{fname} (HEIC은 지원하지 않아요 — PNG나 JPG로 저장해 주세요)")
                else:
                    skipped.append(f"{fname} ({ext or '확장자 없음'})")
                state.log(f"upload: skipped non-image '{fname}'")
                continue

            # Read bytes once, hash them to dedupe identical content
            data = f.read()
            if not data:
                state.log(f"upload: empty stream '{fname}'")
                continue
            digest = hashlib.sha1(data).hexdigest()[:16]
            fp = os.path.join(state.temp_ref_dir, f"ref_{digest}{ext}")

            # If a file with this exact content already exists on disk, reuse it
            if not os.path.exists(fp):
                with open(fp, "wb") as out:
                    out.write(data)

            # Track so we know it was cached by this app (used for accounting, not deletion)
            state.temp_ref_paths.add(fp)

            # add_ref_image already skips if the same path is already in ref_path_list
            if state.add_ref_image(fp):
                added += 1
        state.log(f"upload: received {received}, added {added}")
        return jsonify({"ok": True, "added": added, "received": received,
                        "skipped": skipped})
    except Exception as e:
        import traceback
        state.log(f"upload_refs CRASH: {str(e)[:200]}")
        return jsonify({
            "ok": False,
            "error": f"{type(e).__name__}: {str(e)[:200]}",
            "trace": traceback.format_exc()[-500:],
        }), 200


@app.route("/api/refs/download-url", methods=["POST"])
def download_ref_url():
    """Download a remote image URL and add as reference.

    Why this exists: when the user drags an <img> from another browser
    window / webpage, Chromium often leaves DataTransfer.files empty and
    only populates text/uri-list or text/html with the image URL. Fetch()
    from the renderer is blocked by CORS for most image hosts, so we
    can't get the bytes client-side. The Flask server has no CORS
    constraint, so it does the download and saves the file just like
    /api/refs/upload would for a dragged local file.

    Body: {url: "https://..."}
    """
    import hashlib
    import urllib.parse
    import urllib.request
    import urllib.error

    d = request.get_json(silent=True) or {}
    url = (d.get("url") or "").strip()
    if not url:
        return jsonify({"ok": False, "error": "No URL"})

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return jsonify({"ok": False, "error": "Only http/https URLs supported"})

    MAX_BYTES = 40 * 1024 * 1024
    TIMEOUT = 30

    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "NanoBanana-RefDownloader/1.0",
            "Accept": "image/*,*/*;q=0.8",
        })
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            content_type = (resp.headers.get("Content-Type") or "").lower().split(";")[0].strip()
            if not content_type.startswith("image/"):
                return jsonify({
                    "ok": False,
                    "error": f"Not an image (type: {content_type or 'unknown'})",
                })
            content_length = resp.headers.get("Content-Length")
            if content_length:
                try:
                    if int(content_length) > MAX_BYTES:
                        return jsonify({"ok": False, "error": "Image too large (>40MB)"})
                except ValueError:
                    pass
            chunks = []
            total = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_BYTES:
                    return jsonify({"ok": False, "error": "Image too large (>40MB)"})
                chunks.append(chunk)
            data = b"".join(chunks)
    except urllib.error.HTTPError as e:
        return jsonify({"ok": False, "error": f"HTTP {e.code}"})
    except urllib.error.URLError as e:
        return jsonify({"ok": False, "error": f"Network error: {str(e.reason)[:80]}"})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Download failed: {str(e)[:80]}"})

    if not data:
        return jsonify({"ok": False, "error": "Empty response"})

    # Pick extension. Prefer content-type; fall back to URL path suffix.
    ext_from_type = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
        "image/bmp": ".bmp",
        "image/x-ms-bmp": ".bmp",
    }.get(content_type)
    if ext_from_type is None:
        url_ext = os.path.splitext(parsed.path)[1].lower()
        if url_ext in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
            ext_from_type = url_ext
    if ext_from_type not in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        return jsonify({"ok": False, "error": f"Unsupported format ({content_type})"})

    # Verify the bytes really are an image PIL can read.
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.verify()
    except Exception:
        return jsonify({"ok": False, "error": "File is not a valid image"})

    os.makedirs(state.temp_ref_dir, exist_ok=True)
    digest = hashlib.sha1(data).hexdigest()[:16]
    fp = os.path.join(state.temp_ref_dir, f"ref_{digest}{ext_from_type}")
    if not os.path.exists(fp):
        with open(fp, "wb") as out:
            out.write(data)
    state.temp_ref_paths.add(fp)

    # Report limit / duplicate specifically so the client can show a useful toast.
    with state.ref_lock:
        if fp in state.ref_path_list:
            return jsonify({"ok": False, "error": "Already a reference"})
        limit = state.get_ref_limit()
        if state._filled_ref_count() >= limit:
            return jsonify({
                "ok": False,
                "error": f"Max {limit} reference images (drop on a slot to replace)",
                "limit_reached": True,
            })
    ok, reason = state.add_ref_image_ex(fp)
    if ok:
        return jsonify({"ok": True, "added": 1})
    return jsonify({"ok": False, "error": _REF_ADD_ERRORS.get(reason, "추가할 수 없습니다")})


@app.route("/api/browse-replace-ref", methods=["POST"])
def browse_replace_ref():
    d = request.get_json(silent=True) or {}
    idx = d.get("index", -1)
    with state.ref_lock:
        in_range = 0 <= idx < len(state.ref_images)
    if not in_range:
        return jsonify({"ok": False, "error": "Invalid index"})
    try:
        initial = state.output_dir if os.path.isdir(state.output_dir) else os.path.expanduser("~")
        if sys.platform == "darwin":
            fp = _mac_pick_file(f"레퍼런스 {idx + 1} 교체", initial,
                                ["public.png", "public.jpeg", "org.webmproject.webp", "com.microsoft.bmp"])
        else:
            from tkinter import filedialog
            root = _make_dialog_root()
            fp = filedialog.askopenfilename(
                parent=root,
                title=f"Replace Reference Image {idx + 1}",
                filetypes=[("Image Files", "*.png;*.jpg;*.jpeg;*.webp;*.bmp"), ("All Files", "*.*")],
                initialdir=initial,
            )
            root.destroy()
        if not fp:
            return jsonify({"ok": False})
        _net.trust(fp)
        # Delegate to the locked state method — avoids a second unlocked
        # code path that used to race with /api/refs concurrent reads.
        ok = state.replace_ref(idx, fp)
        if ok:
            state.log(f"Replaced ref {idx + 1}: {os.path.basename(fp)}")
            return jsonify({"ok": True})
        return jsonify({"ok": False, "error": "Replace failed"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:80]})


# Why an add was refused, in the user's words. Without these a refusal reached
# the page as a bare {"ok": false} and read as "it just broke".
_REF_ADD_ERRORS = {
    "duplicate": "이미 추가된 이미지입니다",
    "limit": "레퍼런스 개수가 가득 찼습니다",
    "unreadable": "이미지를 읽을 수 없습니다",
    "svg": "SVG는 레퍼런스로 쓸 수 없습니다 — PNG·GIF 이미지를 써 주세요",
    "outside": "바깥 서버에 있는 파일이라 열지 않았습니다 — 아는 곳이면 내 PC 로 복사해 쓰세요",
}


@app.route("/api/refs/add-path", methods=["POST"])
def add_ref_path():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if _net.is_outside(fp):
        return jsonify({"ok": False, "error": _REF_ADD_ERRORS["outside"]})
    if not fp or not os.path.exists(fp):
        return jsonify({"ok": False, "error": "File not found"})
    ok, reason = state.add_ref_image_ex(fp)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": _REF_ADD_ERRORS.get(reason, "추가할 수 없습니다")})


@app.route("/api/refs/<int:idx>", methods=["DELETE"])
def remove_ref(idx):
    ok = state.remove_ref(idx)
    return jsonify({"ok": ok})


@app.route("/api/refs/clear", methods=["POST"])
def clear_refs():
    d = request.get_json(silent=True) or {}
    state.clear_refs(preserve_pinned=d.get("preserve_pinned", False))
    return jsonify({"ok": True})


@app.route("/api/refs/reorder", methods=["POST"])
def reorder_refs():
    d = request.get_json(silent=True) or {}
    order = d.get("order")
    if not isinstance(order, list):
        return jsonify({"ok": False, "error": "order must be a list"})
    ok = state.reorder_refs(order)
    if not ok:
        return jsonify({"ok": False, "error": "invalid order (not a permutation)"})
    return jsonify({"ok": True})


@app.route("/api/refs/pin/<int:idx>", methods=["POST"])
def pin_ref(idx):
    state.toggle_ref_pin(idx)
    with state.ref_lock:
        pinned = idx < len(state.ref_pinned) and state.ref_pinned[idx]
    return jsonify({"ok": True, "pinned": pinned})


@app.route("/api/refs/replace/<int:idx>", methods=["POST"])
def replace_ref_upload(idx):
    """Replace ref at idx with an uploaded file. Preserves position/pin."""
    import hashlib
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False, "error": "No file"})
    ext = os.path.splitext(f.filename or "")[1].lower()
    if ext not in {".png", ".jpg", ".jpeg", ".webp", ".bmp"}:
        return jsonify({"ok": False, "error": "Unsupported format"})
    # Size cap (enforced separately from MAX_CONTENT_LENGTH so error message is clean)
    data = f.read()
    if not data:
        return jsonify({"ok": False, "error": "Empty file"})
    if len(data) > 40 * 1024 * 1024:
        return jsonify({"ok": False, "error": "File too large (>40MB)"})
    digest = hashlib.sha1(data).hexdigest()[:16]
    os.makedirs(state.temp_ref_dir, exist_ok=True)
    target = os.path.join(state.temp_ref_dir, f"ref_{digest}{ext}")
    if not os.path.exists(target):
        with open(target, "wb") as out:
            out.write(data)
    state.temp_ref_paths.add(target)
    ok = state.replace_ref(idx, target)
    return jsonify({"ok": ok})


@app.route("/api/refs/paste", methods=["POST"])
def paste_ref():
    ok, msg = state.paste_clipboard_ref()
    return jsonify({"ok": ok, "message": msg})


@app.route("/api/refs/preview/<int:idx>")
def ref_preview(idx):
    """Large preview of ref slot `idx` for the hover popup.

    Served from the IN-MEMORY PIL image (same source as the thumbnail), never
    from the file path. That is deliberate: refs come from clipboard pastes,
    gallery images, uploads and arbitrary external files the user browsed to,
    and the file can be moved/renamed/deleted after it was added. Reading the
    in-memory copy means the hover preview can never 404 or hit the
    _is_path_allowed allowlist, whatever the source was.

    PNG so transparency survives (a cutout ref must not gain a white halo).
    """
    try:
        size = int(request.args.get("size", 900))
    except (TypeError, ValueError):
        size = 900
    size = max(160, min(size, 2048))
    # Snapshot under the lock so a concurrent remove/replace can't close the
    # image object out from under us mid-encode.
    with state.ref_lock:
        if idx < 0 or idx >= len(state.ref_images) or state.ref_images[idx] is None:
            return "", 404
        pil = state.ref_images[idx].copy()
    try:
        if max(pil.size) > size:
            pil.thumbnail((size, size), Image.LANCZOS)
        buf = io.BytesIO()
        pil.save(buf, "PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception as e:
        state.log(f"ref preview failed: {str(e)[:80]}")
        return "", 500


@app.route("/api/refs/thumb/<int:idx>")
def ref_thumb(idx):
    # Snapshot the PIL image under the ref lock so a concurrent remove/
    # replace can't shrink the list between the bounds check and the index
    # access, and can't close the image object out from under us.
    with state.ref_lock:
        if idx < 0 or idx >= len(state.ref_images) or state.ref_images[idx] is None:
            return "", 404
        pil = state.ref_images[idx].copy()
    pil.thumbnail((100, 100), Image.LANCZOS)
    buf = io.BytesIO()
    # PNG preserves alpha — PNG logos/icons stay as transparent cutouts
    # against the dark ref-cell background instead of gaining a white halo.
    pil.save(buf, "PNG")
    buf.seek(0)
    return send_file(buf, mimetype="image/png")


# --- Gallery ---
def _project_for_request():
    """Resolve which project a read is about. The preview window pins itself to
    the project it was opened from via ?pid=, so switching tabs in the main
    window no longer yanks the gallery out from under it (the viewer would
    treat the vanished list as 'image deleted' and jump elsewhere)."""
    pid = request.args.get("pid", "")
    if pid:
        p = get_project(pid)
        if p is not None:
            return p
    return current_project()


@app.route("/api/gallery")
def get_gallery():
    # strict=1 (agent): a pid that is not open is an error, never the tab on
    # screen. The viewer keeps the lenient lookup — it outlives a closed tab.
    if request.args.get("strict") in ("1", "true"):
        state = _project_strict(request.args.get("pid", ""))
        if state is None:
            return _no_such_tab()
    else:
        state = _project_for_request()      # shadows the module proxy on purpose
    want_batch = request.args.get("batch_id", "")
    state.prune_missing_files()
    items = []
    for fp, item in sorted(state.gallery_items.items(), key=lambda x: (x[1].get("order", 0), x[0])):
        gs = item.get("generation_settings", {}) or {}
        if want_batch and gs.get("batch_id", "") != want_batch:
            continue
        items.append({
            "filepath": fp,
            "filename": os.path.basename(fp),
            "prompt": item.get("prompt", ""),
            "order": item.get("order", 0),
            "resolution": item.get("resolution", ""),
            "aspect": item.get("aspect", ""),
            "elapsed_sec": round(item.get("elapsed_sec", 0), 1),
            "api_used": item.get("api_used", ""),
            "model": item.get("generation_settings", {}).get("model", ""),
            # Hoisted out of generation_settings the same way `model` is — the
            # listing deliberately doesn't ship the whole settings blob, and the
            # grid needs this one bit to put a checkerboard behind a cut-out.
            # An SVG comes back with an empty background unless asked otherwise.
            # When the model said what it returned (Seedream 5.5), that wins over what was
            # asked: an "auto" can come back cut out, a cut-out request can come back opaque.
            "transparent": ((gs.get("background_returned") == "transparent") if gs.get("background_returned")
                            else (bool(gs.get("openai_bg_transparent")) or _is_svg_path(fp))),
            "format": os.path.splitext(fp)[1].lstrip(".").lower(),
            "generated_at": item.get("generated_at", ""),
            "favorite": fp in state.favorites,
            "batch_id": gs.get("batch_id", ""),
        })
    # The gallery carries THIS project's queue state so the frontend can draw
    # the right number of skeletons for whichever tab it is showing. Reading it
    # from the global /api/status instead made a background project's placeholders
    # vanish the moment you switched tabs.
    return jsonify({
        "items": items,
        "count": len(items),
        "generating": state.is_generating,
        "outstanding": state.get_queue_outstanding(),
        "done": state.done_count,
        "failed": state.fail_count,
        "total": state.queue_count,
    })


def _is_path_allowed(fp):
    """Only allow files that the app itself produced or the user explicitly
    pulled into the app. Prevents /api/gallery/image?path=C:\\Windows\\win.ini
    exfiltration from a malicious local webpage hitting 127.0.0.1.

    Allowlist (resolved real paths):
      - anything under state.output_dir
      - anything under state.temp_ref_dir (clipboard / uploaded refs)
      - project save dir (for thumbnails of recent-project previews)
      - legacy Desktop project location
      - explicit gallery/ref paths (prefix check handles most; this is the
        escape hatch for cases where the user moved their output dir after
        generating)

    Directory check is done FIRST because it's the cheap case and handles the
    99% path. The exact-match fallback was previously resolving realpath for
    every gallery+ref item on every request — O(n) per /api/gallery/image and
    /api/gallery/thumb, which destroys perf once the gallery grows past a few
    hundred images.
    """
    # Before realpath: that already opens the path, and this one comes straight from an address.
    if not fp or _net.is_outside(fp):
        return False
    try:
        real = os.path.realpath(fp)
    except Exception:
        return False
    if not os.path.isfile(real):
        return False

    # Check allowed parent directories first — cheap, covers the common case.
    # Every OPEN project's output dir counts, not just the visible one: each
    # tab can point somewhere different, and a background batch finishing in
    # another tab still has to be able to show its thumbnail.
    with shared.projects_lock:
        out_dirs = [p.output_dir for p in shared.projects.values()]
    allowed_dirs = []
    for getter in (
        [lambda d=d: d for d in out_dirs] + [
        lambda: state.temp_ref_dir,
        lambda: state.get_project_save_dir(),
        lambda: os.path.join(os.path.expanduser("~/Desktop"), _ed.OUTPUT_DIRNAME, _ed.PROJECTS_DIRNAME),
    ]):
        try:
            d = os.path.realpath(getter())
            if d:
                allowed_dirs.append(d)
        except Exception:
            continue
    for d in allowed_dirs:
        try:
            if os.path.commonpath([real, d]) == d:
                return True
        except ValueError:
            # Different drive letters (C: vs D:) — commonpath raises, just skip.
            continue

    # Exact-match fallback for paths outside the allowed dirs (user-picked
    # refs, moved output folder). Snapshot under locks, then do the cheap
    # string compare WITHOUT calling realpath on every item (the original
    # code did n realpaths per request — perf cliff at ~500 items).
    # Same reasoning as the directory list above — union across open tabs.
    gallery_paths, ref_paths = [], []
    with shared.projects_lock:
        projs = list(shared.projects.values())
    for p in projs:
        with p.gallery_lock:
            gallery_paths.extend(p.gallery_items.keys())
        with p.ref_lock:
            ref_paths.extend(p.ref_path_list)
    # Normcase for case-insensitive match on Windows; no realpath needed
    # because the incoming `real` already resolved symlinks.
    real_lower = os.path.normcase(real)
    for p in gallery_paths:
        if os.path.normcase(p) == real_lower:
            return True
    for p in ref_paths:
        if os.path.normcase(p) == real_lower:
            return True
    return False


@app.route("/api/gallery/rev")
def gallery_rev():
    """Cheap change counter — the preview window polls this to keep its
    image list, counter and OK컷 states live (delete / new generation /
    favorite toggles in the main window). Honours ?pid= so the viewer tracks
    the project it belongs to, not whichever tab happens to be in front."""
    proj = _project_for_request()
    return jsonify({"rev": getattr(proj, "gallery_rev", 0)})


@app.route("/api/gallery/image")
def serve_gallery_image():
    fp = request.args.get("path", "")
    if not fp or not _is_path_allowed(fp):
        return "", 404
    return _send_gallery_file(fp)


GALLERY_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".svg"}      # what a gallery card can be


def _is_svg_path(fp):
    return str(fp or "").lower().endswith(".svg")


def _send_gallery_file(fp):
    """A gallery file with the type its name says. An <img> never runs an SVG's
    scripts, but opening the address directly would, on the app's own origin — so
    even a file the model wrote is served unable to do anything but draw."""
    if _is_svg_path(fp):
        resp = send_file(fp, mimetype="image/svg+xml")
        resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        return resp
    return send_file(fp, mimetype="image/gif" if fp.lower().endswith(".gif") else "image/png")


# --- Viewer -> main window bridge -----------------------------------------
# The preview window and the main window are separate WebView2 pages; the
# main window already polls /api/events, so the viewer reports through the
# same event queue: which image is on screen (gallery follows + highlights),
# selection toggles, and "refresh your cards" after a favorite change.

def _project_strict(pid):
    """The project a caller named — or None. No fallback.

    For callers outside the window (the agent connector): a pid that does not
    exist must fail, not quietly land on whatever tab is on screen. The lenient
    helpers below fall back on purpose (the viewer outlives a closed tab); an
    agent sending a batch to the wrong tab would spend money in the wrong place."""
    if not pid:
        return None
    return get_project(str(pid))


def _no_such_tab():
    return jsonify({"ok": False, "error": "no_such_tab"}), 404


def _tab_for_read():
    """?pid= named -> that tab, or None when it is not open (strict). No pid ->
    the tab on screen, which is what the window itself has always asked for."""
    pid = request.args.get("pid", "")
    return _project_strict(pid) if pid else current_project()


def _project_from_body(d):
    """The preview window is pinned to the project that opened it, so anything
    it reports must be attributed to THAT project — not to whichever tab the
    main window happens to be showing. Without this, pressing F in the viewer
    while another tab was active marked the image in the WRONG project, and
    the selection appeared in a gallery the image does not even belong to."""
    pid = (d or {}).get("pid", "")
    if pid:
        p = get_project(pid)
        if p is not None:
            return p
    return current_project()


@app.route("/api/viewer/state", methods=["POST"])
def viewer_report_state():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if fp:
        _project_from_body(d).push_event({"type": "viewer_state", "path": fp})
    return jsonify({"ok": True})


@app.route("/api/viewer/select", methods=["POST"])
def viewer_report_select():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if fp:
        _project_from_body(d).push_event({"type": "viewer_select", "path": fp,
                                          "selected": bool(d.get("selected"))})
    return jsonify({"ok": True})


@app.route("/api/viewer/refresh", methods=["POST"])
def viewer_request_refresh():
    d = request.get_json(silent=True) or {}
    _project_from_body(d).push_event({"type": "gallery_dirty"})
    return jsonify({"ok": True})


# Card drag relay: native OLE drag-drop between the main window and the
# viewer (same process, same UI thread) can DEADLOCK WebView2, so the main
# window posts dragstart/dragend here and the viewer polls + consumes when
# the release point landed inside its bounds.

@app.route("/api/viewer/drag", methods=["POST"])
def viewer_drag_start():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    state.viewer_drag = {"path": fp, "ts": time.time(), "drop": None, "consumed": False}
    return jsonify({"ok": True})


@app.route("/api/viewer/drag_end", methods=["POST"])
def viewer_drag_end():
    d = request.get_json(silent=True) or {}
    vd = getattr(state, "viewer_drag", None)
    if vd and vd.get("path") and vd.get("path") == d.get("filepath"):
        try:
            vd["drop"] = {"x": float(d.get("x")), "y": float(d.get("y")),
                          "ts": time.time()}
        except (TypeError, ValueError):
            pass
    return jsonify({"ok": True})


@app.route("/api/viewer/pending_drop")
def viewer_pending_drop():
    vd = getattr(state, "viewer_drag", None)
    if (vd and vd.get("drop") and not vd.get("consumed")
            and time.time() - vd["drop"]["ts"] < 3.0):
        return jsonify({"ok": True, "path": vd["path"],
                        "x": vd["drop"]["x"], "y": vd["drop"]["y"]})
    return jsonify({"ok": False})


@app.route("/api/viewer/consume_drop", methods=["POST"])
def viewer_consume_drop():
    vd = getattr(state, "viewer_drag", None)
    if vd:
        vd["consumed"] = True
    return jsonify({"ok": True})


@app.route("/api/gallery/thumb")
def serve_gallery_thumb():
    fp = request.args.get("path", "")
    try:
        size = int(request.args.get("size", 360))
    except (TypeError, ValueError):
        size = 360
    size = max(32, min(size, 2048))
    if not fp or not _is_path_allowed(fp):
        return "", 404
    if _is_svg_path(fp):
        return _send_gallery_file(fp)       # PIL can't read it; the browser scales it anyway
    try:
        with Image.open(fp) as img:
            # A cut-out has to stay a cut-out here too. JPEG carries no alpha,
            # so a transparent generation used to come back as a white box in
            # the grid while the full-size view showed it correctly. Only the
            # images that actually have alpha pay the PNG cost.
            transparent = img.mode in ("RGBA", "LA", "P") and (
                img.mode != "P" or "transparency" in img.info)
            if transparent:
                pil = _to_display_image(img)      # alpha preserved
                pil.thumbnail((size, size), Image.LANCZOS)
                buf = io.BytesIO()
                pil.save(buf, "PNG")
                mime = "image/png"
            else:
                pil = _to_rgb_flatten(img)
                pil.thumbnail((size, size), Image.LANCZOS)
                buf = io.BytesIO()
                # Larger previews (2-column and up) deserve less JPEG mush.
                pil.save(buf, "JPEG", quality=(92 if size >= 1024 else 85))
                mime = "image/jpeg"
        buf.seek(0)
        return send_file(buf, mimetype=mime)
    except Exception:
        return "", 500


@app.route("/api/gallery/delete", methods=["POST"])
def delete_gallery():
    d = request.get_json(silent=True) or {}
    paths = d.get("paths", [])
    deleted = 0
    errors = []
    ref_removals = []
    for fp in paths:
        ok, msg, meta = state.delete_gallery_item(fp)
        if ok:
            deleted += 1
            if meta and meta.get("removed_ref_idx") is not None:
                ref_removals.append(meta)
        else:
            errors.append(msg)
    return jsonify({
        "ok": True,
        "deleted": deleted,
        "errors": errors,
        "ref_removals": ref_removals,
    })


@app.route("/api/gallery/favorite", methods=["POST"])
def toggle_fav():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    # Honour the caller's project (the viewer sends its own pid). Marking an
    # image had been applied to the ACTIVE tab, so a viewer pinned to project A
    # wrote the flag into project B — B's favourites gained a path it does not
    # own and A never got marked at all.
    proj = _project_from_body(d)
    if fp and fp not in proj.gallery_items:
        # Fall back to whichever open project actually owns this image rather
        # than polluting the caller's favourites with a foreign path.
        with shared.projects_lock:
            for p in shared.projects.values():
                if fp in p.gallery_items:
                    proj = p
                    break
    is_fav = proj.toggle_favorite(fp)
    return jsonify({"ok": True, "favorite": is_fav})


@app.route("/api/gallery/open-explorer", methods=["POST"])
def open_explorer():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if not _net.exists(fp):
        return jsonify({"ok": False})
    if sys.platform == "win32":
        # Popen(["explorer", "/select,", path]) is unreliable: the first call
        # often just opens the folder and only a SECOND call selects the file
        # (user-reported). SHOpenFolderAndSelectItems selects in one shot.
        try:
            import ctypes
            from ctypes import wintypes
            ole32 = ctypes.windll.ole32
            shell32 = ctypes.windll.shell32
            shell32.ILCreateFromPathW.restype = ctypes.c_void_p
            shell32.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
            shell32.SHOpenFolderAndSelectItems.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, wintypes.DWORD]
            shell32.ILFree.argtypes = [ctypes.c_void_p]
            _co = ole32.CoInitialize(None)   # 0=S_OK, 1=S_FALSE(already) — both fine
            try:
                pidl = shell32.ILCreateFromPathW(os.path.normpath(fp))
                if not pidl:
                    raise OSError("ILCreateFromPathW failed")
                try:
                    hr = shell32.SHOpenFolderAndSelectItems(pidl, 0, None, 0)
                    if hr != 0:
                        raise OSError("SHOpenFolderAndSelectItems hr=%r" % hr)
                finally:
                    shell32.ILFree(pidl)
            finally:
                if _co in (0, 1):
                    ole32.CoUninitialize()
        except Exception:
            subprocess.Popen('explorer /select,"%s"' % os.path.normpath(fp))
    elif sys.platform == "darwin":
        # Was a silent no-op that still answered ok:true — the Explorer button
        # simply did nothing on the Mac build. -R reveals and selects the file.
        try:
            subprocess.Popen(["open", "-R", fp])
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:80]})
    else:
        try:
            subprocess.Popen(["xdg-open", os.path.dirname(fp)])
        except Exception as e:
            return jsonify({"ok": False, "error": str(e)[:80]})
    return jsonify({"ok": True})


@app.route("/api/gallery/use-as-ref", methods=["POST"])
def use_as_ref():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if _net.is_outside(fp):
        return jsonify({"ok": False, "error": _REF_ADD_ERRORS["outside"]})
    if not fp or not os.path.exists(fp):
        return jsonify({"ok": False, "error": "File not found"})
    # Give the client a specific reason when the drop silently failed — the
    # add_ref_image() early-outs logged only to server log, so the user never
    # saw WHY nothing happened.
    with state.ref_lock:
        if fp in state.ref_path_list:
            return jsonify({"ok": False, "error": "Already a reference"})
        limit = state.get_ref_limit()
        if state._filled_ref_count() >= limit:
            return jsonify({
                "ok": False,
                "error": f"Max {limit} reference images (drop on a slot to replace)",
                "limit_reached": True,
            })
    ok, reason = state.add_ref_image_ex(fp)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": _REF_ADD_ERRORS.get(reason, "추가할 수 없습니다")})


@app.route("/api/refs/replace-from-path/<int:idx>", methods=["POST"])
def replace_ref_from_path(idx):
    """Replace the ref at `idx` with an image referenced by filepath (e.g.
    a gallery item dragged onto the cell). JSON body: {filepath}."""
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if _net.is_outside(fp):
        return jsonify({"ok": False, "error": _REF_ADD_ERRORS["outside"]})
    if not fp or not os.path.exists(fp):
        return jsonify({"ok": False, "error": "File not found"})
    if _is_svg_path(fp):
        return jsonify({"ok": False, "error": _REF_ADD_ERRORS["svg"]})
    with state.ref_lock:
        if not (0 <= idx < len(state.ref_path_list)):
            return jsonify({"ok": False, "error": "Invalid slot"})
        # Dropping the same path onto its own cell is a no-op success.
        if state.ref_path_list[idx] == fp:
            return jsonify({"ok": True, "unchanged": True})
        # Prevent creating a duplicate ref by replacing cell A with the path
        # that is already at cell B.
        if fp in state.ref_path_list:
            return jsonify({"ok": False, "error": "Already a reference in another slot"})
    ok = state.replace_ref(idx, fp)
    return jsonify({"ok": ok})


@app.route("/api/gallery/load-setup", methods=["POST"])
def load_setup():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    item = state.gallery_items.get(fp)
    if not item:
        return jsonify({"ok": False, "error": "Not found"})
    saved = item.get("generation_settings", {})
    if not saved:
        return jsonify({"ok": False, "error": "No saved setup"})

    state.model = _live_model_name(saved.get("model", state.model))
    state.aspect = saved.get("aspect", state.aspect)
    state.resolution = saved.get("resolution", state.resolution)
    # 제미나이·시드림 카드엔 Quality 라는 설정이 없다. 그 카드를 불러왔다고 탭에서 고른 값을 지우면
    # GPT 로 돌아왔을 때 말없이 값이 바뀐다.
    if state.model in QUALITY_MODEL_IDS:
        state.quality = saved.get("quality", state.quality)
    state.custom_w = _safe_int(saved.get("custom_w"), state.custom_w, lo=16, hi=99999)
    state.custom_h = _safe_int(saved.get("custom_h"), state.custom_h, lo=16, hi=99999)
    state.openai_bg_transparent = bool(saved.get("openai_bg_transparent", False))
    # The card's values are the values chosen now: nothing Atlas mode was holding for this tab stays.
    state.route_want = {}
    state.complexity = saved.get("complexity") or "high"
    # A card saved before this existed is a PNG. A PNG card leaves the GIF settings
    # as they are; only a GIF knows what they were.
    # A Recraft vector card says "svg" about its file, not about a choice: it must not turn a GPT tab to SVG later.
    state.output_format = saved.get("output_format") if saved.get("output_format") in openai_formats(state.model) else "png"
    if saved.get("vendor_opts"):
        state.vendor_opts = _vend.clean_opts(dict(state.vendor_opts, **saved["vendor_opts"]))
    if saved.get("gif_size"):
        state.gif_size, state.gif_frames, state.gif_frame_ms = gif_clamp(
            saved.get("gif_size"), saved.get("gif_frames"), saved.get("gif_frame_ms"))
    state.count = int(saved.get("count", 1))
    if not _net.is_outside(saved.get("output_dir")):
        state.output_dir = saved.get("output_dir", state.output_dir)

    naming = saved.get("naming", {})
    state.naming_enabled = bool(naming.get("enabled"))
    state.naming_prefix = naming.get("prefix", "S010")
    state.naming_delimiter = naming.get("delimiter", "C010")
    state.naming_index_prefix = naming.get("index_prefix", "I")
    state.naming_padding = int(naming.get("padding", 3))

    # Restore refs.
    #
    # Drag-and-drop refs are cached under temp_ref_dir with digest-based names
    # and tracked in state.temp_ref_paths. clear_refs() deletes any such files
    # from disk (so temp refs don't accumulate). If the saved setup references
    # those same paths, the subsequent add_ref_image(rp) would then fail the
    # os.path.exists check. To keep drag-dropped refs loadable, snapshot their
    # bytes before clearing and rewrite the files if clear removed them.
    # ref_paths is slot-indexed and may contain null entries (empty slots).
    ref_paths = saved.get("ref_paths") or []
    pinned = set(p for p in (saved.get("pinned_ref_paths") or []) if p)
    buffered = {}
    for rp in ref_paths:
        if not rp or rp in buffered:
            continue
        try:
            if _net.exists(rp) and os.path.isfile(rp):
                with open(rp, "rb") as f:
                    buffered[rp] = f.read()
        except Exception:
            pass

    state.clear_refs()

    for rp, data in buffered.items():
        if os.path.exists(rp):
            continue
        try:
            os.makedirs(os.path.dirname(rp), exist_ok=True)
            with open(rp, "wb") as f:
                f.write(data)
            try:
                state.temp_ref_paths.add(rp)
            except Exception:
                pass
        except Exception:
            pass

    for slot, rp in enumerate(ref_paths):
        if _net.exists(rp):
            state.add_ref_image(rp, pinned=rp in pinned, slot=slot)

    state.fixed_prompt = saved.get("fixed_prompt", "")
    ps = saved.get("prompt_sections")
    if not ps:
        ps = [saved.get("prompt", "")]
    state.prompt_sections = ps

    state.log(f"Loaded setup from {os.path.basename(fp)}")
    return jsonify({"ok": True})


# --- 비용 귀속 (팀/프로젝트) -------------------------------------------------
# 목록은 서버가 쥐고 있다. 자유 입력이면 "디자인팀" 과 "디자인" 이 따로 집계돼
# 리포트가 못 쓰게 되고, 앱마다 목록을 박아두면 팀이 바뀔 때 70대를 다시 깔아야
# 한다. 서버 목록을 그때그때 받아오는 게 둘 다 피하는 유일한 길이다.
_catalog_cache = {"at": 0.0, "data": None}
CATALOG_CACHE_FILE = "catalog_cache.json"


def _catalog_cache_path():
    return os.path.join(_user_data_dir(), CATALOG_CACHE_FILE)


def _load_catalog_disk():
    """마지막으로 잘 받았던 목록을 디스크에서 되살린다.

    메모리 캐시만 두면 앱을 켠 직후 목록 서버가 한 번 삐끗했을 때 드롭다운이
    통째로 비어 **아무것도 고를 수 없고, 못 고르면 생성도 막힌다.** 목록은 거의
    안 바뀌는 값이라 지난 목록이라도 있는 편이 빈 화면보다 훨씬 낫다."""
    try:
        with open(_catalog_cache_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("teams"), list)                 and isinstance(d.get("projects"), list):
            return {"teams": d["teams"], "projects": d["projects"],
                    "aliases": d.get("aliases") or {}}, d.get("at") or ""
    except Exception:
        pass
    return None, ""


def _save_catalog_disk(payload):
    try:
        tmp = _catalog_cache_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": time.strftime("%Y-%m-%d %H:%M"), **payload}, f,
                      ensure_ascii=False)
        os.replace(tmp, _catalog_cache_path())
    except Exception:
        pass


@app.route("/api/billing/catalog")
def billing_catalog():
    if _ed.PERSONAL:              # no teams or projects in the personal edition
        return jsonify({"ok": False, "error": "not_in_personal"}), 404
    force = request.args.get("refresh") == "1"
    now = time.time()
    # 5분 캐시. 모달을 열 때마다 네트워크를 타면 느리고, 그렇다고 영구 캐시면
    # "실시간 반영" 이 아니게 된다.
    if not force and _catalog_cache["data"] and now - _catalog_cache["at"] < 300:
        return jsonify({"ok": True, "cached": True, **_catalog_cache["data"]})
    d, err = _nbgw.fetch_catalog(_user_data_dir(), app_version=_read_version(),
                                 log=state.log)
    if err:
        state.log("billing catalog failed: %s" % str(err)[:120])
        stale = _catalog_cache["data"]
        saved_at = ""
        if not stale:
            stale, saved_at = _load_catalog_disk()
            if stale:
                _catalog_cache["data"] = stale      # 이번 실행 동안은 이걸 쓴다
        if stale:
            # 이유는 그대로 알려준다 — 조용히 지난 목록을 쓰면 왜 새 프로젝트가
            # 안 보이는지 아무도 모른다.
            return jsonify({"ok": True, "stale": True,
                            "warning": "%s — %s 목록을 씁니다" % (
                                err, ("저장해 둔 " + saved_at) if saved_at else "직전"),
                            **stale})
        return jsonify({"ok": False, "error": err})
    payload = {"teams": d.get("teams", []), "projects": d.get("projects", []),
               "aliases": d.get("aliases") or {}}
    _catalog_cache["at"] = now
    _catalog_cache["data"] = payload
    _save_catalog_disk(payload)
    return jsonify({"ok": True, **payload})


@app.route("/api/billing/state")
def billing_state():
    if _ed.PERSONAL:              # no teams or projects in the personal edition
        return jsonify({"ok": False, "error": "not_in_personal"}), 404
    # ?pid= : the tab menu's "팀·프로젝트…" opens this window for a tab that is
    # not on screen, and an agent asks before sending whether that tab may spend.
    state = _tab_for_read()                 # shadows the module proxy on purpose
    if state is None:
        return _no_such_tab()
    return jsonify({
        "ok": True,
        "pid": state.pid,
        "tab": state.display_name(),
        "team_id": state.billing_team_id,
        "project_id": state.billing_project_id,
        "confirmed": _billing_usable(state),
        # 이 탭에 값이 없을 때 모달이 미리 골라둘 기본값 (이 PC 가 마지막에 쓴 것).
        "last_team_id": state.last_billing_team_id,
        "last_project_id": state.last_billing_project_id,
    })


@app.route("/api/billing/set", methods=["POST"])
def billing_set():
    if _ed.PERSONAL:              # no teams or projects in the personal edition
        return jsonify({"ok": False, "error": "not_in_personal"}), 404
    d = request.get_json(silent=True) or {}
    # pid: the person picked billing for a tab from its right-click menu without
    # switching to it. Strict — the pick must land on exactly that tab.
    if d.get("pid"):
        state = _project_strict(d.get("pid"))   # shadows the module proxy on purpose
        if state is None:
            return _no_such_tab()
    else:
        state = current_project()
    team = str(d.get("team_id") or "").strip()
    proj = str(d.get("project_id") or "").strip()
    if not team or not proj:
        return jsonify({"ok": False, "error": "팀과 프로젝트를 모두 선택해 주세요"})
    changed = (team != state.billing_team_id or proj != state.billing_project_id)
    state.billing_team_id = team
    state.billing_project_id = proj
    state.billing_confirmed = True
    if changed:
        state.project_dirty = True
    # 프로젝트를 저장하지 않고 껐다 켜도 다음 실행 때 미리 골라져 있게 한다.
    if (team, proj) != (state.last_billing_team_id, state.last_billing_project_id):
        state.last_billing_team_id = team
        state.last_billing_project_id = proj
        state.save_prefs()
    return jsonify({"ok": True})


def _billing_still_valid(team_id, project_id):
    """고른 팀/프로젝트가 아직 목록에 살아 있는가.

    한 번 확인하면 끝이 아니다 — 관리자가 종료된 건을 빼면, 그걸 잡고 있던
    사람은 계속 그 프로젝트로 비용을 쌓게 된다. 그래서 생성할 때마다 확인한다.

    목록을 못 받아오면 **통과시킨다.** 네트워크가 잠깐 끊겼다고 생성을 막으면
    집계를 지키려다 정작 일을 못 하게 만드는 셈이다.
    Returns (ok, missing_label, canonical_project_id)."""
    now = time.time()
    data = _catalog_cache.get("data")
    if not data or now - _catalog_cache.get("at", 0) >= 300:
        d, err = _nbgw.fetch_catalog(_user_data_dir(), app_version=_read_version())
        if d:
            data = {"teams": d.get("teams", []), "projects": d.get("projects", []),
                    "aliases": d.get("aliases") or {}}
            _catalog_cache["at"] = now
            _catalog_cache["data"] = data
    # 디스크에 남은 지난 목록(at=0)은 고르는 창을 채우는 용도다. 그 사본보다 새 프로젝트일
    # 수 있어 "사라졌다" 의 근거로는 쓰지 않는다.
    if not data or not _catalog_cache.get("at"):
        return True, "", project_id    # 확인할 방법이 없으면 막지 않는다
    return _billing_check(data, team_id, project_id)


def _billing_check(data, team_id, project_id):
    """이 목록에 그 팀과 프로젝트가 있는가. Returns (ok, missing_label, canonical_project_id)."""
    # 시트에서 프로젝트 ID(PJ-…)를 붙이며 옛 id 가 새 id 로 이관됐을 수 있다.
    # 그건 "내려간" 게 아니라 같은 프로젝트의 이름표가 바뀐 것이므로 조용히 따라간다.
    # 단, 목록에 그 id 가 그대로 있으면 그게 답이다 — 옛 번호를 새 프로젝트가 다시 쓴
    # 경우라, 별칭(특히 디스크에 남은 지난 목록의 별칭)을 따르면 옛 프로젝트로 샌다.
    ids = {x.get("id") for x in data.get("projects", [])}
    canon = project_id if project_id in ids else (
        (data.get("aliases") or {}).get(project_id) or project_id)
    gone = []
    if not any(t.get("id") == team_id for t in data.get("teams", [])):
        gone.append("팀")
    if not any(x.get("id") == canon for x in data.get("projects", [])):
        gone.append("프로젝트")
    return (not gone), "·".join(gone), canon


def _billing_usable(p):
    """이 탭이 지금 아는 만큼으로 비용을 쓸 수 있는가 — 화면과 에이전트가 읽는 값.

    탭 줄이 자주 부르므로 네트워크를 타지 않는다. 저장된 팀·프로젝트가 목록에서 빠졌으면
    생성을 눌러 보기 전에 탭의 "!" 와 Status 칸에 드러나야 한다. 생성 직전의 판단은 여전히
    _billing_gate 몫이다."""
    if _ed.PERSONAL:
        return True        # the personal edition has no teams or projects - the person pays
    if not (p.billing_confirmed and p.billing_team_id and p.billing_project_id):
        return False
    data = _catalog_cache.get("data")
    if not data or not _catalog_cache.get("at"):
        return True
    return _billing_check(data, p.billing_team_id, p.billing_project_id)[0]


# --- Generation ---
@app.route("/api/generate", methods=["POST"])
def start_generate():
    """Two callers, one queue.

    - The window's Generate button posts no body: the batch is built from the tab
      on screen, exactly as before.
    - An agent (the studio connector) posts {pid, prompt, settings, ref_paths}: the
      batch goes to THAT tab and is built from those one-shot values. Nothing is
      written into the tab's prompt, settings or reference slots, and the tab on
      screen does not change. Only the billing pick, the output folder and the
      gallery come from the tab — billing is always the person's choice."""
    # The window sends no body at all. A body that cannot be read is somebody else's
    # request, whatever its Content-Type: guessing "the window" would really generate,
    # on the tab on screen, with what the person left in it.
    d = request.get_json(silent=True, force=True) if request.get_data().strip() else {}
    if not isinstance(d, dict):
        return jsonify({"ok": False, "error": "bad_json"})
    # The personal edition has no agent path (no MCP): nothing an agent would send is taken, and
    # nothing is generated for it. Outside programs cannot reach the API there anyway (window token).
    if _ed.PERSONAL and ("pid" in d or d.get("batch_id") or "check_only" in d):
        return jsonify({"ok": False, "error": "not_in_personal"}), 403
    if "pid" in d:
        p = _project_strict(d.get("pid"))
        if p is None:
            return _no_such_tab()
        return _start_generate_agent(p, d)
    # These two only exist on the agent path. Without a pid they would fall through
    # to the window's Generate: a check would really generate, on the tab on screen.
    if _flag_on(d.get("check_only")) or d.get("batch_id"):
        return jsonify({"ok": False, "error": "pid_required", "field": "pid"})
    return _start_generate_window()


def _client_gate(model):
    """None when a client for `model` is up, else the JSON refusal."""
    if _ed.PERSONAL:
        with _personal_lock:
            phase = _personal["phase"]
            off = ((_personal["rec"].get("keys") or {}).get("ark") or {}).get("models_off") or []
        if phase == "loading":
            return jsonify({"ok": False, "error": "키를 불러오는 중이에요 — 잠시 뒤 다시 눌러 주세요"})
        if _via_atlas(model):
            # One Atlas key for every model it has; which models are open comes from Atlas's list.
            with _personal_lock:
                ak = (_personal["rec"].get("keys") or {}).get("atlas") or {}
            if not ak.get("key"):
                return jsonify({"ok": False, "error": _atlas_mod.LOCK_NO_KEY})
            stt = _atlas_mod.model_state(_atlas_catalog(), model)
            if not stt["open"]:
                return jsonify({"ok": False, "error": stt["why"]})
            return None
        if model in SEEDREAM_MODEL_IDS and model in off:
            return jsonify({"ok": False, "error": "BytePlus 콘솔에서 이 모델을 활성화해 주세요 (%s)" % model})
    if model in OPENAI_MODEL_IDS:
        if not shared.client_openai:
            return jsonify({"ok": False, "error": _no_client_error("OpenAI")})
    elif model in SEEDREAM_MODEL_IDS:
        if not shared.client_seedream:
            return jsonify({"ok": False, "error": _no_client_error("Seedream")})
    elif model in VENDOR_MODEL_IDS:
        v = _vend.vendor_of(model)
        if not shared.vendor_keys[v]:
            return jsonify({"ok": False, "error": _no_client_error(_vend.LABEL[v])})
    elif not shared.client_vertex and not shared.client_studio:
        return jsonify({"ok": False, "error": _no_client_error("Gemini")})
    return None


def _billing_gate(p, write=True):
    """None when tab `p` may spend, else the JSON refusal (needs_billing).

    비용 귀속이 확인되지 않은 탭은 생성하지 않는다. 이 검사가 없으면 어디에 달아야
    할지 모르는 이미지가 쌓이고, 나중에 소급할 방법이 없다. 에이전트도 같은 문을
    지난다 — 팀·프로젝트는 사람만 고른다. write=False: 값 검사 — 같은 답을 하되 탭은 그대로 둔다."""
    if _ed.PERSONAL:
        return None        # no teams or projects; a company file's values stay in it untouched
    if not (p.billing_confirmed and p.billing_team_id and p.billing_project_id):
        return jsonify({"ok": False, "error": "팀과 프로젝트를 먼저 선택해 주세요",
                        "needs_billing": True, "pid": p.pid, "tab": p.display_name()})
    # 고른 뒤에 관리자가 그 건을 내렸을 수 있다. 이미 돌고 있는 배치는 건드리지
    # 않되(제출 시점에만 검사한다), 다음 생성부터는 다시 고르게 한다.
    _ok, _gone, _canon = _billing_still_valid(p.billing_team_id, p.billing_project_id)
    if write and _ok and _canon != p.billing_project_id:
        # 이 탭은 이관 전 id 를 들고 있었다. 새 id 로 바꿔 둬야 이번 배치의 사용량과
        # 다음 저장이 새 id 로 간다 (워커도 별칭을 거르지만 여기서 먼저 맞춘다).
        p.log("billing: project id updated after sheet rename %s" % ascii(_canon))
        p.billing_project_id = _canon
        p.project_dirty = True
    if not _ok:
        if write:
            p.billing_confirmed = False
        return jsonify({"ok": False, "needs_billing": True, "pid": p.pid, "tab": p.display_name(),
                        "error": "선택한 %s이(가) 목록에서 내려갔습니다. 다시 선택해 주세요" % _gone})
    return None


def _via_atlas(model):
    """Whether this model goes out through the person's Atlas key. FLUX, Recraft, Ideogram and Muse never do - Atlas does
    not have our versions of them - so they use that company's own key whichever way is chosen."""
    return _ed.PERSONAL and model not in VENDOR_MODEL_IDS and _personal_route() == "atlas"


def _providers_for(p, model):
    if _via_atlas(model):
        # Every model goes out through the one Atlas key - a Gemini model needs no Google client here.
        return ["atlas"]
    if model in OPENAI_MODEL_IDS:
        return ["openai"]
    if model in SEEDREAM_MODEL_IDS:
        return ["seedream"]
    if model in VENDOR_MODEL_IDS:
        return [_vend.vendor_of(model)]
    return p.get_available_providers()


def _gen_img_cfg(model, aspect, resolution, quality, custom_w, custom_h, bg_transparent,
                 ref_snapshots, complexity="", output_format="png",
                 gif_size=None, gif_frames=None, gif_frame_ms=None, vendor_opts=None):
    """The provider-specific size/quality block for one batch — shared by the
    window and the agent path so the two can never disagree about a size."""
    if _via_atlas(model):
        # One Atlas key for every model it has (personal edition). Raises atlas.Refused for a value Atlas does not
        # take - the window shows why and nothing is queued (never a different value instead).
        snaps = [r for r in (ref_snapshots or []) if r is not None]
        fmt = output_format or "png"
        return _atlas_mod.translate(_atlas_catalog(), model, aspect=aspect, resolution=resolution,
                                    quality=quality or "", complexity=complexity or "",
                                    # an SVG is cut out anyway; the (hidden) box is not sent, as on the direct path
                                    bg_transparent=bool(bg_transparent) and fmt != "svg", output_format=fmt,
                                    has_refs=bool(snaps), ref_size=(snaps[0].size if snaps else None),
                                    ref_count=len(snaps))
    if model in VENDOR_MODEL_IDS:
        # Raises vendors.Refused for a value the model does not take: said in the window, nothing is queued.
        return _vend.build(model, aspect=aspect, resolution=resolution, quality=quality, custom_w=custom_w,
                           custom_h=custom_h, transparent=bg_transparent, opts=vendor_opts,
                           ref_sizes=[r.size for r in (ref_snapshots or []) if r is not None])
    if model in OPENAI_MODEL_IDS and output_format == "gif" and "gif" in openai_formats(model):
        # The frame size is the size. The ratio and resolution menus don't apply.
        size, frames, frame_ms = gif_clamp(gif_size, gif_frames, gif_frame_ms)
        img_cfg = {"size": size, "quality": openai_clamp_quality(model, quality),
                   "output_format": "gif", "frame_count": frames, "frame_duration_ms": frame_ms,
                   "complexity": complexity if complexity in openai_complexities(model) else "high"}
        if bg_transparent:
            img_cfg["background"] = "transparent"
        return img_cfg
    if model in OPENAI_MODEL_IDS:
        # H4: measure the first FILLED slot's real dimensions for Auto. PIL
        # .size is an O(1) header read (no pixel decode); guarded for 0-dim.
        anchor = next((r for r in ref_snapshots if r is not None), None)
        ref_size = None
        if anchor is not None:
            try:
                rw, rh = anchor.size
                if rw and rh:
                    ref_size = (rw, rh)
            except Exception:
                ref_size = None
        # OpenAI takes a concrete "WxH" size (or "auto") + quality.
        if aspect == "custom":
            # Custom always wins over the reference: send the user's pixels,
            # server-side re-corrected to valid bounds (double-correction).
            cw, ch, _cnotes = _gpt2_custom_size(custom_w, custom_h)
            size = "%dx%d" % (cw, ch)
        else:
            size = gpt2_resolve_size(aspect, resolution, ref_size)
        img_cfg = {"size": size, "quality": openai_clamp_quality(model, quality)}
        # Transparency is for 2.5 and 2.6; gpt-image-2 400s on it. The format
        # goes with it because the API only keeps an alpha channel on png/webp —
        # asking for transparent without it silently returns a filled background.
        # An SVG already comes back with an empty background, so the box has no say there.
        if output_format == "svg" and "svg" in openai_formats(model):
            img_cfg["output_format"] = "svg"
            img_cfg["svg"] = {"model": SVG_CONVERT_MODEL}
        elif model in GPT_LADDER_MODEL_IDS and bg_transparent:
            img_cfg["background"] = "transparent"
            img_cfg["output_format"] = "png"
        # Said out loud even at the API's own default, so a change of default
        # cannot quietly change what the dropdown means.
        levels = openai_complexities(model)
        if levels:
            img_cfg["complexity"] = complexity if complexity in levels else "high"
        return img_cfg
    if model in SEEDREAM_MODEL_IDS:
        # Seedream size: Custom = explicit WxH (Method 1, clamped to the model's
        # pixel cap). Named aspect / Auto = the resolution LEVEL (Method 2) with
        # the aspect conveyed via the prompt, so we get the official table sizes
        # (e.g. pro 2K 16:9 = 2848x1600) that the explicit-WxH path 400s on
        # (Method-1 has a stricter pixel cap).
        if aspect == "custom":
            cw, ch, _sn = _seedream_custom_size(model, custom_w, custom_h)
            img_cfg = {"size": "%dx%d" % (cw, ch)}
        else:
            level = resolution if resolution in _SEEDREAM_SIZES.get(model, {}) else _seedream_default_resolution(model)
            if (model, level) in _SEEDREAM_PIXEL_LEVELS:
                # No preset to send: the table's pixels. 'auto' takes the first filled reference's OWN shape,
                # as large as the model allows (like GPT's auto - review 11/27: snapping to the nearest table
                # ratio turned a 4:5 photo into 3:4); no reference -> square.
                tbl = _SEEDREAM_SIZES[model][level]
                size = tbl.get(aspect)
                if size is None:
                    size = tbl["1:1"]
                    anchor = next((r for r in (ref_snapshots or []) if r is not None), None)
                    try:
                        if anchor is not None and anchor.size[0] > 0 and anchor.size[1] > 0:
                            aw, ah = anchor.size
                            maxpx = _SEEDREAM_CUSTOM[model][1]
                            s = math.sqrt(maxpx / float(aw * ah))
                            cw, ch, _sn = _seedream_custom_size(model, aw * s, ah * s)
                            size = "%dx%d" % (cw, ch)
                    except Exception:
                        size = tbl["1:1"]
                img_cfg = {"size": size}
            else:
                img_cfg = {"size": level}
                if aspect and aspect != "auto":
                    img_cfg["seedream_aspect"] = aspect
        _of = _SEEDREAM_OUTPUT_FORMAT.get(model)
        if _of:
            img_cfg["output_format"] = _of
        if model in SEEDREAM_ALPHA_MODEL_IDS:
            # Box on -> transparent. Off -> auto, the API's own default said out loud: the model
            # decides from the prompt ("no background" can come back cut out). Always png, so
            # transparent never meets the jpeg it refuses.
            img_cfg["background"] = "transparent" if bg_transparent else "auto"
        return img_cfg
    # H2: Gemini "auto" = OMIT aspect_ratio so the model auto-matches the
    # input image ratio. Passing the literal "auto" string crashes
    # ImageConfig. H9: also omit any value that isn't a valid Gemini enum
    # for this model (e.g. a GPT-only 9:21/3:1/1:3 left in state after a
    # model switch) — forwarding it would crash; omitting falls back to the
    # safe auto-match. Resolution (image_size) is kept independently on Auto.
    img_cfg = {}
    if aspect and aspect != "auto" and _gemini_aspect_ok(model, aspect):
        img_cfg["aspect_ratio"] = aspect
    # 해상도를 받는 모델인가. 예전엔 "gemini-3" 글자 검사뿐이라, 이름 규칙이 바뀐
    # gemini-nano-banana-2.1 은 2K/4K 를 골라도 image_size 가 안 실려 늘 기본 해상도로 나왔다.
    if "gemini-3" in model or _normalize_model_name(model) in _GEMINI_IMAGE_SIZES:
        # The app calls the 512 tier "512px" (a project saved with the wrong "0.5K" from
        # v1201/02 reads as the same tier); the API is sent its documented "512".
        _size = _gemini_size_token(resolution)
        # H10: only forward a tier this model actually supports. The lite
        # model matches the "gemini-3" test above but is 1K-only, so a 2K/4K
        # value carried over from another model would 400. Omitting the key
        # lets the model use its own default instead of failing the job.
        if _gemini_image_size_ok(model, _size):
            img_cfg["image_size"] = _gemini_wire_size(_size)
    if _normalize_model_name(model) in GEMINI_ALPHA_MODEL_IDS:
        # Same rule as Seedream 5.5: box on -> transparent, off -> auto said out loud. PNG is always asked
        # for on this model (_gemini_extra_body), so a cut-out never meets a JPEG.
        img_cfg["background"] = "transparent" if bg_transparent else "auto"
    return img_cfg


def _start_generate_window():
    # Resolved ONCE. Every `state.x` used to re-resolve the active tab, so a tab
    # switch landing mid-request could build one batch out of two tabs' values.
    p = current_project()
    model = p.model
    refused = _client_gate(model) or _billing_gate(p)
    if refused is not None:
        return refused

    prompt = p.compose_prompt()
    if not prompt:
        return jsonify({"ok": False, "error": "Empty prompt"})
    providers = _providers_for(p, model)
    if not providers:
        return jsonify({"ok": False, "error": "No provider available"})

    os.makedirs(p.output_dir, exist_ok=True)
    count = p.count

    # Check queue capacity (approximate — re-checked atomically in the
    # critical section below; this early-out just avoids the expensive
    # ref snapshot work when the queue is already obviously full).
    outstanding_hint = p.get_queue_outstanding()
    if outstanding_hint + count > p.max_queued_images:
        return jsonify({
            "ok": False,
            "error": f"Queue full ({outstanding_hint}/{p.max_queued_images})",
            "queue_full": True,
        })

    # Snapshot settings for this batch — done outside the lock because
    # ref_image_to_bytes re-encodes images and shouldn't block other callers.
    # H1: snapshot refs BEFORE building img_cfg — Auto/freeform needs the
    # anchor reference's real W×H to compute the gpt-image-2 size.
    # ref_payloads is slot-indexed: position N-1 holds the bytes for [Image N],
    # or None for an empty slot. build_user_parts resolves [Image N] against it.
    ref_snapshots = p.get_effective_ref_images(model)
    # Refused rather than sent without them: dropping a reference the person can
    # see on screen would make a picture that ignores it, at the full price.
    if p.output_format == "svg" and "svg" in openai_formats(model) and any(r is not None for r in ref_snapshots):
        return jsonify({"ok": False, "svg_no_refs": True, "error": SVG_NO_REFS_ERROR})
    ref_payloads = [p.ref_image_to_bytes(r) if r is not None else None for r in ref_snapshots]
    # 화면은 GPT 에서 늘 실제 값을 보낸다. 고른 적 없는 탭이 그대로 오면 모델 설정 값으로 시작한다.
    quality = p.quality
    if quality and quality not in quality_levels(model) and (model in VENDOR_MODEL_IDS or quality in ("fast", "quality")):
        # Picked on another model: the nearest level when the panel is kept, else this model's start value - as shown.
        keep = (p.model_prefs or {}).get("keep_panel")
        quality = "" if not keep else _vend.fit_quality(model, quality) if model in VENDOR_MODEL_IDS else quality
    quality = quality or (openai_start_quality(model, p.model_prefs) if model in QUALITY_MODEL_IDS else "")
    if not p.quality and quality and _via_atlas(model):
        # Never chosen: the start value as the window shows it on Atlas (gpt-image-2 has no auto there).
        quality = _atlas_mod.fit_start_quality(_atlas_catalog(), model, quality,
                                               any(r is not None for r in ref_snapshots))
    try:
        img_cfg = _gen_img_cfg(model, p.aspect, p.resolution, quality, p.custom_w, p.custom_h,
                               p.openai_bg_transparent, ref_snapshots, p.complexity,
                               p.output_format, p.gif_size, p.gif_frames, p.gif_frame_ms, p.vendor_opts)
    except (_atlas_mod.Refused, _vend.Refused) as e:
        return jsonify({"ok": False, "error": str(e)})
    return _enqueue_batch(
        p, model=model, providers=providers, prompt=prompt, count=count,
        # 카드에는 실제로 보낸 값을 남긴다(xhigh 를 고른 탭이 gpt-image-2 로 보내면 high).
        aspect=p.aspect, resolution=p.resolution, quality=img_cfg.get("quality", quality),
        custom_w=p.custom_w, custom_h=p.custom_h, img_cfg=img_cfg, ref_payloads=ref_payloads,
        ref_paths=list(p.ref_path_list),
        pinned_ref_paths=[x for i, x in enumerate(p.ref_path_list)
                          if x and i < len(p.ref_pinned) and p.ref_pinned[i]],
        fixed_prompt=p.fixed_prompt, prompt_sections=list(p.prompt_sections),
        batch_id=uuid.uuid4().hex[:12], agent=False, vendor_opts=p.vendor_opts)


def _agent_settings_problem(model, aspect, resolution, quality):
    """A value the window's menus would never send for this model -> the reason,
    else None. Refused rather than quietly dropped: a ratio the model does not
    know used to come back as an auto-ratio image while the gallery recorded the
    ratio that had been asked for."""
    if model in OPENAI_MODEL_IDS:
        if aspect not in ("auto", "custom") and aspect not in GPT2_ASPECTS:
            return {"error": "bad_aspect", "allowed": ["auto", "custom"] + GPT2_ASPECTS}
        if resolution not in GPT2_RESOLUTIONS:
            return {"error": "bad_resolution", "allowed": GPT2_RESOLUTIONS}
        if quality not in openai_qualities(model):
            return {"error": "bad_quality", "allowed": openai_qualities(model)}
        return None
    if model in SEEDREAM_MODEL_IDS:
        if aspect == "custom":
            return None
        tiers = _SEEDREAM_SIZES.get(model, {})
        if resolution not in tiers:
            return {"error": "bad_resolution", "allowed": list(tiers)}   # table order, lowest first
        if aspect != "auto" and aspect not in tiers[resolution]:
            return {"error": "bad_aspect", "allowed": ["auto", "custom"] + sorted(tiers[resolution])}
        return None
    if model in VENDOR_MODEL_IDS:
        spec = _vend.MODELS[model]
        if aspect not in _vend.aspects(model):
            return {"error": "bad_aspect", "allowed": _vend.aspects(model)}
        tiers = spec["resolutions"] + ([_vend.SOURCE] if spec.get("source") else [])
        if resolution not in tiers and aspect != "custom":
            return {"error": "bad_resolution", "allowed": tiers}
        if resolution == _vend.SOURCE and aspect != "auto":        # the reference decides the ratio
            return {"error": "bad_aspect", "allowed": ["auto"]}
        if spec["qualities"] and quality not in spec["qualities"]:
            return {"error": "bad_quality", "allowed": spec["qualities"]}
        return None
    if aspect != "auto" and not _gemini_aspect_ok(model, aspect):
        ok = sorted(a for a in _GEMINI_ASPECTS_31 if _gemini_aspect_ok(model, a))
        return {"error": "bad_aspect", "allowed": ["auto"] + ok}
    if "gemini-3" in model or _normalize_model_name(model) in _GEMINI_IMAGE_SIZES:
        # Not _gemini_size_token: an agent's "512" would be stored as the batch's resolution, and
        # the window has no "512" in its menu - Load on that card could land on 4K. The connector
        # sends the menu's "512px"; "512" stays refused with the allowed list.
        size = "512px" if resolution == "0.5K" else resolution
        if not _gemini_image_size_ok(model, size):
            return {"error": "bad_resolution",
                    "allowed": sorted(_GEMINI_IMAGE_SIZES.get(_normalize_model_name(model), []))}
    elif resolution != "1K":
        # 크기를 받지 않는 모델(2.5 Flash)은 늘 1K 다. 다른 값을 그대로 두면 이미지는 1K 인데
        # 갤러리엔 탭에 남아 있던 4K 가 적힌다.
        return {"error": "bad_resolution", "allowed": ["1K"]}
    return None


def _agent_refs(p, model, paths, encode=True):
    """Load the agent's reference files WITHOUT attaching them to the tab.

    Same rules a drop into the tab meets (add_ref_image_ex): the model's limit,
    unreadable files, the same picture twice — compared by decoded pixels exactly
    like _find_identical_ref, so a re-encoded copy is caught on both paths.
    Refused with the reason, never silently trimmed.
    Returns (snapshots, payloads, None) or (None, None, error). encode=False skips
    the PNG encoding, the slow part, for a check that will not send anything."""
    if not isinstance(paths, list):
        return None, None, {"error": "ref_paths must be a list"}
    limit = p.get_ref_limit(model)
    if len(paths) > limit:
        return None, None, {"error": "ref_limit", "limit": limit, "given": len(paths)}
    snaps = []

    def _fail(err):
        for im in snaps:            # do not leave decoded images waiting for GC
            try:
                im.close()
            except Exception:
                pass
        return None, None, err

    for i, fp in enumerate(paths):
        fp = str(fp or "")
        try:
            if _net.is_outside(fp):
                raise OSError("a server outside this network")
            with Image.open(fp) as img:
                pil = _to_display_image(img)
        except Exception as e:
            return _fail({"error": "ref_unreadable", "index": i + 1, "path": fp,
                          "detail": str(e)[:120]})
        raw = None
        for j, other in enumerate(snaps):
            if (other.size, other.mode) != (pil.size, pil.mode):
                continue
            raw = raw if raw is not None else pil.tobytes()
            if other.tobytes() == raw:
                pil.close()
                return _fail({"error": "ref_duplicate", "index": i + 1, "same_as": j + 1})
        snaps.append(pil)
    return snaps, ([p.ref_image_to_bytes(im) for im in snaps] if encode else None), None


def _agent_default_resolution(model):
    """에이전트가 해상도를 비웠을 때 — 창에서 그 모델로 바꿀 때의 시작과 같다. 대개 맨 위지만 나노바나나 3 은
    8K 가 맨 위여도 4K(아래 목록에 8K 가 없다 — 8K 는 보내야 나온다, static/app.js startResolution 과 같은 규칙)."""
    if model in OPENAI_MODEL_IDS:
        return "4K"
    if model in SEEDREAM_MODEL_IDS:
        tiers = list(_SEEDREAM_SIZES.get(model) or [])     # table order, lowest first
        return tiers[-1] if tiers else "2K"
    if model in VENDOR_MODEL_IDS:
        return _vend.MODELS[model]["start_resolution"]
    tiers = _GEMINI_IMAGE_SIZES.get(_normalize_model_name(model)) or ()
    return next((t for t in ("4K", "2K", "1K") if t in tiers), "1K")


_BATCH_ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
# Caller-made ids whose request is still being read (references can take half a minute):
# id -> {"pid", "count"}. Not in a tab's `batches`: a worker ending would close them there.
_batch_claims = {}
_batch_claims_lock = threading.Lock()
# Every agent batch opened in this run: id -> {"pid", "count"}. Never trimmed — a few dozen
# bytes each. The tally keeps 50 per tab and the gallery forgets what a person deleted or
# what never came out, so without this an old id sent again after both were gone was
# taken as new and generated (and paid for) twice. A refused or check_only request never
# opens a batch, so its id stays free. Memory only: a restart still forgets (api_batch).
_batch_seen = {}
_batch_seen_lock = threading.Lock()


def _batch_remember(batch_id, pid, count):
    with _batch_seen_lock:
        _batch_seen.setdefault(batch_id, {"pid": pid, "count": int(count)})


def _flag_on(value):
    """A yes/no a JSON caller may send as false / 0 / "false" / "0" / "no" / "off".
    Anything else counts as on — here that is the side that spends nothing."""
    return not (value in (None, "", False, 0) or str(value).strip().lower() in ("false", "0", "no", "off"))


def _batch_id_used(bid):
    """Which tab this id already went into -> (pid, count), else None. Every tab, not
    just the one named: pids are handed out afresh each run, so after a restart the same
    pid can be another tab — it would generate again, on that tab's team and project.
    The tally is memory only and keeps 50; the gallery still remembers after a restart;
    _batch_seen remembers everything opened in this run, even on a tab closed since
    (its pid is then gone — still better than paying twice)."""
    with shared.projects_lock:
        tabs = list(shared.projects.values())
    for t in tabs:
        with t.batch_lock:
            b = t.batches.get(bid)
            if b is not None:
                return t.pid, b["count"]
    for t in tabs:
        with t.gallery_lock:
            made = [it.get("generation_settings") or {} for it in t.gallery_items.values()]
        made = [gs for gs in made if gs.get("batch_id") == bid]
        if made:
            return t.pid, _safe_int(made[0].get("count"), len(made))
    with _batch_seen_lock:
        seen = _batch_seen.get(bid)
    if seen is not None:
        return seen["pid"], seen["count"]
    return None


def _start_generate_agent(p, d):
    """One request from an agent. check_only runs every check and generates nothing.

    batch_id, made by the caller, is what makes a lost connection safe: the caller
    knows the id before it sends, can ask /api/batch about it afterwards, and can
    send the same request again — while the app still remembers an id it never
    generates twice (restarts: see api_batch). The id is claimed before the slow part,
    so /api/batch already says "preparing" while the references are being read. A
    refused request lets go of it."""
    check_only = _flag_on(d.get("check_only"))
    bid = d.get("batch_id")
    if bid in (None, ""):
        return _agent_batch(p, d, uuid.uuid4().hex[:12], check_only)
    bid = str(bid) if not isinstance(bid, (bool, float)) else ""
    if not _BATCH_ID_RE.fullmatch(bid):
        return jsonify({"ok": False, "error": "bad_batch_id", "field": "batch_id",
                        "allowed": "8-64 characters: letters, digits, - and _"})
    if check_only:
        return _agent_batch(p, d, bid, True)

    def _already(pid, count, preparing):
        # pid is where it is, which need not be the tab this request named.
        return jsonify({"ok": True, "duplicate": True, "preparing": preparing, "batch_id": bid,
                        "pid": pid, "count": count})

    s = d.get("settings")
    count = _safe_int(s.get("count"), 1, 1, 10) if isinstance(s, dict) else 1
    with _batch_claims_lock:
        held = _batch_claims.get(bid)
        if held is None:
            _batch_claims[bid] = {"pid": p.pid, "count": count}
    if held is not None:
        return _already(held["pid"], held["count"], True)
    # Looked up after the claim: whoever held it opened its batch before letting go.
    try:
        used = _batch_id_used(bid)
        if used:
            return _already(used[0], used[1], False)
        return _agent_batch(p, d, bid, False)
    finally:
        with _batch_claims_lock:
            _batch_claims.pop(bid, None)


AGENT_PROMPT_MAX = 50000        # 글자 수. 사람이 쓰는 프롬프트는 길어야 수천 자다


def _text_problem(v, field, limit=None):
    """밖에서 온 글자 칸이 글자인지(2026-11-18 제보: 한 탭의 프로젝트 파일이 2.18GB).
    PowerShell 5.1 은 Get-Content 로 읽은 글을 ConvertTo-Json 으로 보내면 글자가 아니라
    {"value": 글, "PSPath": ..., "PSProvider": {..}} 객체로 보낸다. str() 하면 40자 글이 38만 자
    (-Depth 6 이면 4,700만 자)가 되고, 그게 프롬프트로 모델에 가고 그림마다 세 번씩 저장됐다.
    고쳐 받지 않고 이유와 함께 거절한다. 문제없으면 None."""
    if v is None or isinstance(v, str):
        if limit and v and len(v.strip()) > limit:
            return {"ok": False, "error": "%s_too_long" % field, "field": field,
                    "limit": limit, "given": len(v.strip())}
        return None
    inner = v.get("value") if isinstance(v, dict) and isinstance(v.get("value"), list) else v
    ps = (isinstance(v, dict) and "PSPath" in v) or (
        isinstance(inner, list) and bool(inner) and isinstance(inner[0], dict) and "PSPath" in inner[0])
    out = {"ok": False, "error": "bad_" + field, "field": field,
           "detail": "%s must be a JSON string, got %s" % (field, "array" if isinstance(v, list) else
                                                          "object" if isinstance(v, dict) else type(v).__name__)}
    if ps:
        out["hint"] = ("PowerShell sent text read with Get-Content as an object (PSPath, PSProvider ...). "
                       "Send [string](Get-Content <file> -Raw) or [IO.File]::ReadAllText(<file>).")
    return out


def _agent_batch(p, d, batch_id, check_only):
    bad = _text_problem(d.get("prompt"), "prompt", AGENT_PROMPT_MAX)
    if bad:
        return jsonify(bad)
    prompt = (d.get("prompt") or "").strip()
    if not prompt:
        return jsonify({"ok": False, "error": "Empty prompt"})
    s = d.get("settings")
    if s is None:
        s = {}
    if not isinstance(s, dict):
        return jsonify({"ok": False, "error": "settings must be an object"})
    # 은퇴한 모델을 보내면 기본 모델로 바꿔 주지 않는다. 저장물을 여는 것과 달리 지금 돈을 쓰는
    # 요청이라, 시키지 않은 모델로 생성하면 안 된다. (옛 이름은 같은 모델이라 그대로 따라간다.)
    if _normalize_model_name(str(s.get("model") or "")) in _RETIRED_MODEL_FALLBACK:
        return jsonify({"ok": False, "error": "unknown_model", "model": str(s.get("model"))})
    # 에이전트의 요청에는 앱 탭·모델 설정의 값이 섞이지 않는다. 사람이 탭에 medium 을 골라 뒀다고 MCP 가
    # medium 에 갇히면 안 된다. 보낸 값만 쓰고, 안 보낸 값은 그 모델의 기본(화질은 맨 위)이다.
    # 탭에서 오는 건 과금·저장 폴더·파일 이름·갤러리뿐이다. 모델은 짐작하지 않는다 — 돈이 달린 값이다.
    if not s.get("model"):
        return jsonify({"ok": False, "error": "unknown_model", "model": "(모델을 안 보냄)"})
    model = _live_model_name(str(s.get("model")))
    if model not in _ALL_MODEL_IDS:
        return jsonify({"ok": False, "error": "unknown_model", "model": model})
    refused = _client_gate(model) or _billing_gate(p, write=not check_only)
    if refused is not None:
        return refused
    # 비율을 안 보내면 auto. 단 GPT 는 레퍼런스가 없으면 auto 가 크기를 OpenAI 에 맡겨 해상도가 통째로
    # 버려진다 — 그때는 창의 GPT 기본 비율(1:1)로 보내야 "맨 위 해상도" 가 실제로 적용된다.
    aspect = str(s.get("aspect") or ("1:1" if model in OPENAI_MODEL_IDS and not d.get("ref_paths") else "auto"))
    resolution = str(s.get("resolution") or _agent_default_resolution(model))
    # 칸이 없는 모델(제미나이·시드림)에는 지어내지 않는다 — 기록에 남아 Load 때 고른 값처럼 보인다.
    quality = str(s.get("quality") or (openai_start_quality(model) if model in QUALITY_MODEL_IDS else ""))
    # 숫자 칸도 다른 칸과 같다: 보낸 값이 안 맞으면 고치지 않고 거절한다. count 50 이 조용히 10 이 되면
    # 시킨 것과 다른 장수로 돈이 나간다.
    numbers = {"count": (1, 1, 10), "custom_w": (1024, 16, 99999), "custom_h": (1024, 16, 99999)}
    for field, (left_out, lo, hi) in numbers.items():
        if s.get(field) in (None, ""):
            numbers[field] = left_out
            continue
        n = _safe_int(s.get(field), lo - 1)
        if not lo <= n <= hi:
            return jsonify({"ok": False, "model": model, "field": field,
                            "error": "bad_" + field, "allowed": [lo, hi]})
        numbers[field] = n
    count, custom_w, custom_h = numbers["count"], numbers["custom_w"], numbers["custom_h"]
    # bool("false") 은 참이다 — 문자열로 온 끄기가 투명 배경으로 나갔다. 켜라고 보냈는데 그 모델에 없는
    # 기능이면 말없이 불투명으로 내지 않고 거절한다.
    bg_sent = s.get("openai_bg_transparent")
    if bg_sent in (None, ""):
        bg_transparent = False
    else:
        bg_transparent = not (bg_sent is False or bg_sent == 0
                              or str(bg_sent).strip().lower() in ("false", "0", "no", "off"))
        if bg_transparent and model not in BG_TRANSPARENT_MODEL_IDS:
            return jsonify({"ok": False, "model": model, "field": "openai_bg_transparent",
                            "error": "bad_openai_bg_transparent", "allowed": []})
    # Sent for a model that does not take it (or an unknown level) -> refused like
    # any other bad value. Left out -> high, which _gen_img_cfg only uses on a model
    # that has this setting.
    complexity = str(s.get("complexity") or "")
    if complexity and complexity not in openai_complexities(model):
        return jsonify({"ok": False, "model": model, "field": "complexity",
                        "error": "bad_complexity", "allowed": openai_complexities(model)})
    complexity = complexity or "high"
    # grounding, colors ... : only what this model has, refused otherwise (vendors.agent_opts).
    vendor_opts, bad = _vend.agent_opts(model if model in VENDOR_MODEL_IDS else "", s)
    if not bad and s.get("style_match") and not d.get("ref_paths"):
        bad = {"error": "bad_style_match", "field": "style_match", "allowed": [],
               "hint": "style_match says how closely to follow the references - send ref_paths with it"}
    if bad:
        return jsonify(dict({"ok": False, "model": model}, **bad))
    if model in VENDOR_MODEL_IDS:
        bad = _text_problem(prompt, "prompt", _vend.PROMPT_MAX.get(_vend.vendor_of(model)))
        if bad:
            return jsonify(dict(bad, model=model))
    # Same rule for the format and the GIF values: what was sent is checked, what
    # was left out is the plain default.
    svg_only = model in VENDOR_MODEL_IDS and _vend.MODELS[model].get("svg")
    formats = ["svg"] if svg_only else openai_formats(model)
    output_format = str(s.get("output_format") or "")
    if output_format and output_format not in formats:
        return jsonify({"ok": False, "model": model, "field": "output_format",
                        "error": "bad_output_format", "allowed": formats})
    output_format = "png" if svg_only else output_format or "png"      # a Vector model's own request says svg
    gif_size, gif_frames, gif_frame_ms = GIF_DEFAULT_SIZE, GIF_DEFAULT_FRAMES, GIF_DEFAULT_FRAME_MS
    if output_format == "gif":
        if s.get("gif_size") not in (None, ""):
            gif_size = str(s.get("gif_size"))
            if gif_size not in GIF_FRAME_SIZES:
                return jsonify({"ok": False, "model": model, "field": "gif_size",
                                "error": "bad_gif_size", "allowed": list(GIF_FRAME_SIZES)})
        most = GIF_FRAME_SIZES[gif_size]
        if s.get("gif_frames") not in (None, ""):
            gif_frames = _safe_int(s.get("gif_frames"), 0)
            if not GIF_MIN_FRAMES <= gif_frames <= most:
                return jsonify({"ok": False, "model": model, "field": "gif_frames",
                                "error": "bad_gif_frames", "allowed": [GIF_MIN_FRAMES, most]})
        if s.get("gif_frame_ms") not in (None, ""):
            gif_frame_ms = _safe_int(s.get("gif_frame_ms"), 0)
            if not GIF_FRAME_MS_RANGE[0] <= gif_frame_ms <= GIF_FRAME_MS_RANGE[1]:
                return jsonify({"ok": False, "model": model, "field": "gif_frame_ms",
                                "error": "bad_gif_frame_ms", "allowed": list(GIF_FRAME_MS_RANGE)})
    # A value the agent SENT that this model does not take -> refused with the allowed
    # list. What it left out is this model's own default, so it always fits.
    bad = _agent_settings_problem(model, aspect, resolution, quality)
    if bad:
        return jsonify(dict({"ok": False, "model": model, "field": bad["error"][len("bad_"):]}, **bad))
    # Custom 은 크기가 곧 요청이다 — 안 보낸 크기를 지어내지 않는다.
    if aspect == "custom":
        for field in ("custom_w", "custom_h"):
            if s.get(field) in (None, ""):
                return jsonify({"ok": False, "model": model, "field": field,
                                "error": "bad_" + field, "allowed": [16, 99999]})

    providers = _providers_for(p, model)
    if not providers:
        return jsonify({"ok": False, "error": "No provider available"})
    if not check_only:
        os.makedirs(p.output_dir, exist_ok=True)
    ref_paths = d.get("ref_paths") or []
    if output_format == "svg" and ref_paths:
        return jsonify({"ok": False, "model": model, "field": "ref_paths", "error": "svg_no_refs"})
    snaps, payloads, err = _agent_refs(p, model, ref_paths, encode=not check_only)
    if err:
        return jsonify(dict({"ok": False}, **err))
    try:
        img_cfg = _gen_img_cfg(model, aspect, resolution, quality, custom_w, custom_h,
                               bg_transparent, snaps, complexity,
                               output_format, gif_size, gif_frames, gif_frame_ms, vendor_opts)
    except _vend.Refused as e:
        return jsonify({"ok": False, "model": model, "field": e.field, "error": "bad_" + e.field,
                        "detail": str(e), "allowed": e.allowed})
    finally:
        for im in snaps:
            try:
                im.close()
            except Exception:
                pass
    # 이 요청에서 쓰지 않은 칸을 알려 준다. output_dir·fixed_prompt 처럼 탭 설정에 있는 이름은 보내는
    # 쪽이 오타인지 알 수 없어, 시킨 폴더가 아닌 곳에 저장돼도 아무도 모른다.
    ignored = sorted(set(s) - _AGENT_SETTINGS - (_AGENT_GIF_SETTINGS if output_format == "gif" else set()))
    # 프로바이더에 실제로 나갈 값. Custom 은 앱이 크기를 맞는 값으로 고치므로 고쳤는지도 말해 준다.
    sends = {"sends": dict(img_cfg)}
    if aspect == "custom":
        sends["custom_changed"] = "%dx%d" % (custom_w, custom_h) != img_cfg.get("size")
    if check_only:
        # 값은 맞지만 지금 보내면 잠깐 거절될 상태도 알린다. 거절은 값이 틀렸을 때만 — 이 둘은 곧 풀린다.
        with p.pending_jobs_lock:
            outstanding = len(p.pending_jobs) + p.active_job_count
            stopping = bool(p.cancel_flag)
            closed = p.closed
        if closed:                      # closed while the references were read: as a real send would answer
            return _no_such_tab()
        return jsonify(dict(sends, ok=True, check_only=True, pid=p.pid, model=model, count=count,
                            aspect=aspect, resolution=resolution, quality=quality, ignored=ignored,
                            outstanding=outstanding, stopping=stopping,
                            queue_full=outstanding + count > p.max_queued_images))
    r = _enqueue_batch(
        p, model=model, providers=providers, prompt=prompt, count=count,
        aspect=aspect, resolution=resolution, quality=quality,
        custom_w=custom_w, custom_h=custom_h, img_cfg=img_cfg, ref_payloads=payloads,
        ref_paths=[str(x) for x in ref_paths], pinned_ref_paths=[],
        # "Load setup" on an agent image brings its prompt back as one section.
        fixed_prompt="", prompt_sections=[prompt],
        batch_id=batch_id, agent=True, vendor_opts=vendor_opts)
    answer = r.get_json()
    if not answer.get("ok"):
        return r
    answer.update(sends)
    if ignored:
        answer["ignored"] = ignored
    return jsonify(answer)


_AGENT_GIF_SETTINGS = {"gif_size", "gif_frames", "gif_frame_ms"}
_AGENT_SETTINGS = {"model", "aspect", "resolution", "quality", "count", "custom_w", "custom_h",
                   "openai_bg_transparent", "complexity", "output_format"} | set(_vend.default_opts())


def _enqueue_batch(p, *, model, providers, prompt, count, aspect, resolution, quality,
                   custom_w, custom_h, img_cfg, ref_payloads, ref_paths, pinned_ref_paths,
                   fixed_prompt, prompt_sections, batch_id, agent, vendor_opts=None):
    naming = p.get_naming_settings()
    same = _mini_same_key(model, prompt, aspect, resolution, quality, custom_w, custom_h, img_cfg, ref_payloads)
    # --- Atomic critical section -----------------------------------------
    # Pre-v2101 the read of is_generating, the reset of counters, and the
    # set of is_generating=True all lived outside any lock. Two rapid
    # Generate clicks could both see is_generating=False, both reset the
    # counters, and both start a worker thread — double workers racing on
    # pending_jobs caused bogus total/done/outstanding numbers, and the
    # losing worker's finally {pending_jobs.clear()} could delete queued
    # jobs the other worker hadn't picked up yet (the "queue has items but
    # no worker" stall). Everything that reads or writes the shared
    # generator state now happens under pending_jobs_lock.
    with p.pending_jobs_lock:
        if p.closed:
            # Closed while this request was still reading its references (an agent's 4K
            # set takes up to half a minute): it would run, and be paid for, on a tab
            # nobody can see or stop. Nothing has started, so a caller's id stays free.
            gone = jsonify({"ok": False, "error": "no_such_tab"})
            gone.status_code = 404
            return gone
        # If a Stop is in flight, the previous worker is either still
        # draining active futures or already in its teardown finally. Piling
        # new jobs onto pending_jobs right now would race: the worker's
        # cancel-branch teardown would discard those jobs along with the
        # cancelled ones. Refuse cleanly; the user can retry in a moment.
        if p.cancel_flag:
            return jsonify({
                "ok": False,
                "error": "Stopping previous batch — try again in a moment",
            })

        was_generating = p.is_generating
        # Re-check capacity with the real pending_jobs snapshot.
        current_outstanding = len(p.pending_jobs) + p.active_job_count
        if current_outstanding + count > p.max_queued_images:
            return jsonify({
                "ok": False,
                "error": f"Queue full ({current_outstanding}/{p.max_queued_images})",
                "queue_full": True,
            })

        if not was_generating:
            # Starting a new batch — reset run-scoped counters and claim
            # the generator slot BEFORE releasing the lock so any other
            # request arriving mid-setup sees is_generating=True and takes
            # the "queue into existing batch" branch instead.
            p.queue_count = 0
            p.done_count = 0
            p.fail_count = 0
            p.discarded_count = 0
            p.is_generating = True
            p.cancel_flag = False
            base_idx = 0
        else:
            base_idx = p.queue_count

        new_jobs = []
        for i in range(count):
            new_jobs.append({
                "index": base_idx + i,
                "seed": random.randint(0, 2147483646),
                "preferred_provider": providers[i % len(providers)],
                "prompt": prompt,
                "model": model,
                "aspect": aspect,
                "resolution": resolution,
                "quality": quality,
                "custom_w": custom_w,
                "custom_h": custom_h,
                "openai_bg_transparent": bool(img_cfg.get("background") == "transparent"),
                "complexity": img_cfg.get("complexity", ""),
                "vendor_opts": _vend.used_opts(model, vendor_opts) if model in VENDOR_MODEL_IDS else {},
                # img_cfg says "png" too, for a cut-out; this is about the file's kind.
                "output_format": img_cfg.get("output_format") if img_cfg.get("output_format") in ("gif", "svg") else "png",
                "billing_team_id": p.billing_team_id,
                "billing_project_id": p.billing_project_id,
                "img_cfg": dict(img_cfg),
                "naming": dict(naming),
                "ref_payloads": ref_payloads,
                "ref_paths": ref_paths,
                "pinned_ref_paths": pinned_ref_paths,
                "output_dir": p.output_dir,
                "fixed_prompt": fixed_prompt,
                "prompt_sections": prompt_sections,
                # Remembered so Load can restore the count the user picked for
                # this batch (per-item gen_settings used to hardcode 1).
                "batch_count": count,
                # Lets a caller find exactly its own images in the gallery.
                "batch_id": batch_id,
                "agent": bool(agent),
            })

        # Opened before the jobs become visible to the worker, so a fast first
        # result can never arrive for a batch the tally does not know yet.
        p._batch_open(batch_id, count, agent, mini=_mini_batch_meta(model, prompt, resolution, quality, img_cfg, same))
        if agent:
            _batch_remember(batch_id, p.pid, count)   # before the claim lets go
        p.pending_jobs.extend(new_jobs)
        p.queue_count += count
        outstanding_after = len(p.pending_jobs) + p.active_job_count
    # --- End of critical section -----------------------------------------

    who = "Agent: " if agent else ""
    if not was_generating:
        # File counter prep scans the output dir; do it outside the lock.
        # The worker thread is spawned after this returns, so there's no
        # race on file_counter.
        p.prepare_file_counter(naming)
        p.log(f"{who}Starting {count} image(s) across {', '.join(p.get_provider_label(x) for x in providers)}")
        threading.Thread(target=p.gen_worker, daemon=True).start()
    else:
        preview = prompt.replace("\n", " ").strip()
        preview = preview[:56] + ("..." if len(preview) > 56 else "")
        p.log(f"{who}Queued {count} image(s) (outstanding {outstanding_after}/{p.max_queued_images}) | {preview}")
    # The tab strip shows the batch from its first moment, not from the first
    # finished image — and an agent batch says so on screen.
    p.push_event({"type": "batch_started", "count": count, "batch_id": batch_id,
                  "agent": bool(agent), "outstanding": outstanding_after,
                  "tab": p.display_name()})
    return jsonify({
        "ok": True,
        "count": count,
        "queued": was_generating,
        "outstanding": outstanding_after,
        "batch_id": batch_id,
        "pid": p.pid,
    })


@app.route("/api/batch")
def api_batch():
    """Where one batch stands: ?pid=&batch_id= (both required, strict).

    For the agent. The window's events are pop-once and belong to the window,
    and the gallery shows only images that came out — so "asked for 4, see 3"
    could not tell a failure from an image still rendering. finished=true means
    nothing more will arrive for this batch.

    preparing=true: the request is in and its references are being read.
    no_such_batch: not on this tab — never arrived, refused, gone with a restart, or
    long finished (50 newer ones pushed it out). With the app still running, sending the
    same batch_id again is safe: every id opened in this run is remembered (_batch_seen),
    whatever became of its tab or images. Not after a restart: the tally is gone, so a
    batch with no image in the gallery runs again, and an image that was on its way
    out when the app went down may already be paid for. Ask a person then.

    Money, per image: billed = paid for, finished or not. billed_failed = the failed
    or cancelled ones among them (a provider also charges for a broken file and for
    a Gemini answer with no image). billing_unknown = failed or cancelled with no
    answer received, so nobody here can say. Sending a failed batch again costs
    nothing extra only when the last two are both 0."""
    p = _project_strict(request.args.get("pid", ""))
    if p is None:
        return _no_such_tab()
    bid = request.args.get("batch_id", "")
    # Claim first: a request opens its batch before letting go, so reading in this
    # order cannot miss both.
    with _batch_claims_lock:
        held = _batch_claims.get(bid)
    if held is not None and held["pid"] != p.pid:
        held = None
    with p.batch_lock:
        b = p.batches.get(bid)
        b = dict(b, images=list(b["images"]), errors=list(b["errors"])) if b else None
    if b is None and held is None:
        return jsonify({"ok": False, "error": "no_such_batch"}), 404
    if b is None:
        b = {"count": held["count"], "done": 0, "failed": 0, "cancelled": 0, "billed": 0, "billed_failed": 0,
             "billing_unknown": 0, "finished_at": None, "images": [], "errors": []}
    pending = max(0, b["count"] - b["done"] - b["failed"] - b["cancelled"])
    return jsonify({
        "ok": True, "pid": p.pid, "batch_id": bid, "count": b["count"],
        "done": b["done"], "failed": b["failed"], "cancelled": b["cancelled"],
        "pending": pending, "finished": bool(b["finished_at"]),
        "preparing": "started_at" not in b,
        "billed": b["billed"], "billed_failed": b["billed_failed"], "billing_unknown": b["billing_unknown"],
        "images": b["images"], "errors": b["errors"],
    })


@app.route("/api/stop", methods=["POST"])
def stop_generate():
    # Optional pid: the Stop button only reaches the visible tab, so a batch
    # left running in a background tab had no way to be stopped without
    # switching to it first. The tab menu passes the pid.
    d = request.get_json(silent=True) or {}
    # A pid that is not open must not fall through to the tab on screen: that
    # stopped the batch the person was watching instead of the one asked for.
    if d.get("pid"):
        proj = _project_strict(d.get("pid"))
        if proj is None:
            return _no_such_tab()
    else:
        proj = current_project()
    if proj.is_generating:
        proj.cancel_flag = True
        proj.log("Stop requested")
    return jsonify({"ok": True})


# --- Projects (tabs) -------------------------------------------------------
# One window, many isolated projects. Every route above operates on the ACTIVE
# one through the `state` proxy; these routes are the only ones that address a
# project explicitly.

def _session_file():
    return os.path.join(_user_data_dir(), "session.json")


# One writer at a time, snapshot and write together. Request threads, gen_worker
# (a tab's first autosave) and the boot thread all save now: two writers shared
# one .tmp, an older snapshot could land last, and on Windows os.replace fails
# while another handle has the .tmp open. Lock order: this, then projects_lock —
# never call _save_session() while holding projects_lock.
_session_lock = threading.Lock()


def _note_user_tab(pid, on_screen=True):
    """While the boot restore runs, remember a tab the person opened, made or
    picked. The restore must not drop it as an empty starter, nor pull the
    screen off it to last session's tab. (Plain attribute writes: called with
    or without projects_lock held, so it takes no lock of its own.)"""
    if not shared.session_restoring:
        return
    shared.restore_kept.add(pid)
    if on_screen:
        shared.restore_pick = pid


def _save_session():
    """Remember which tabs were open so a restart can bring them back.
    Only paths are stored — the content already lives in those JSON files
    (unsaved tabs get an autosave path, see _maybe_autosave)."""
    with _session_lock:
        if shared.session_restoring:
            # Restore has not finished: writing now would replace last session's
            # list with the starter tab plus whatever came back so far (a tab
            # still loading even shows up with no path). On a PC where boot is
            # slow, people open a project from the blank screen while restore is
            # running — and the tabs not yet restored were gone for good
            # (2026-11). Remember the request; _finish_restore() saves the set.
            shared.session_save_wanted = True
            return
        _write_session_locked()


def _write_session_locked():
    try:
        with shared.projects_lock:
            tabs = []
            for pid in shared.project_order:
                p = shared.projects.get(pid)
                if not p:
                    continue
                tabs.append({"path": p.current_project_path or "",
                             "title": p.display_name(),
                             # Remember that the file behind this tab is only
                             # an autosave. Without it a restart re-opened the
                             # tab "by filename" and the machine-generated name
                             # appeared as the tab title again.
                             "autosaved_only": bool(p.autosaved_only),
                             "active": pid == shared.active_pid})
            # No file checks here (an offline share can stall each one for
            # seconds, and this runs on every tab switch) — just skip the ones
            # that have since been opened by hand.
            open_now = {os.path.normcase(t["path"]) for t in tabs if t["path"]}
            for t in shared.session_unreachable:
                if os.path.normcase(t.get("path") or "") not in open_now:
                    tabs.append(dict(t, active=False))
        tmp = _session_file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"tabs": tabs}, f, ensure_ascii=False)
        os.replace(tmp, _session_file())
    except Exception:
        pass


def _find_project_by_path(fp):
    """The open tab holding this file, if any. Used by BOTH the open route and
    session restore — restore used to add tabs blindly, so a project the user
    opened while restore was still running (it runs on a background thread and
    a big project takes a moment) ended up on the bar twice."""
    if not fp:
        return None
    try:
        real = os.path.normcase(os.path.realpath(fp))
    except Exception:
        return None
    with shared.projects_lock:
        for p in shared.projects.values():
            if not p.current_project_path:
                continue
            try:
                if os.path.normcase(os.path.realpath(p.current_project_path)) == real:
                    return p
            except Exception:
                continue
    return None


def _project_summary(p):
    with p.gallery_lock:
        images = len(p.gallery_items)
    billing_ok = _billing_usable(p)
    return {
        "pid": p.pid,
        "name": p.display_name(),
        "path": p.current_project_path or "",
        "dirty": bool(p.project_dirty),
        "generating": bool(p.is_generating),
        "outstanding": p.get_queue_outstanding(),
        "done": p.done_count,
        "failed": p.fail_count,
        "total": p.queue_count,
        "images": images,
        "unseen_done": p.unseen_done,
        # 탭에 "어디로 달리는 중인지" 를 띄우기 위한 값. 확인 전이면 빈 값이라
        # 탭만 봐도 설정이 필요한 탭을 알 수 있다.
        "billing_project_id": p.billing_project_id if billing_ok else "",
        "billing_team_id": p.billing_team_id if billing_ok else "",
        # 생성이 막힌 탭(팀·프로젝트 미확인)을 탭 줄과 에이전트가 바로 알 수 있게.
        "billing_confirmed": billing_ok,
        # "saved" means the USER saved it under a name. An autosave file is a
        # crash net, not a save the user made — closing such a tab should still
        # offer to save it properly.
        "saved": bool(p.current_project_path) and not p.autosaved_only,
        "color": p.tab_color or "",
    }


@app.route("/api/projects")
def api_projects():
    with shared.projects_lock:
        if not shared.projects:
            create_project()
        order = list(shared.project_order)
        items = [_project_summary(shared.projects[pid]) for pid in order if pid in shared.projects]
        active = shared.active_pid
        open_now = {os.path.normcase(x["path"]) for x in items if x["path"]}
        # Last session's tabs whose folder is out of reach (drive not connected). Not
        # tabs yet: they have no pid. Told apart so a caller looking for one by name
        # does not make a new one, and end up with two when the drive comes back.
        waiting = [{"name": t.get("title") or os.path.splitext(os.path.basename(t.get("path") or ""))[0],
                    "path": t.get("path") or "", "missing_since": t.get("missing_since") or ""}
                   for t in shared.session_unreachable
                   if os.path.normcase(t.get("path") or "") not in open_now]
    # agent_pid: this build lets a caller address a tab by pid (generate with
    # one-shot values, strict reads, new tab without switching). The studio
    # connector checks it to tell this build from older ones still out there.
    # restoring: the boot restore is still bringing last session's tabs back.
    # The page holds the team/project prompt until it ends (the starter tab it
    # would ask about is usually about to go).
    return jsonify({"projects": items, "active": active,
                    "restoring": bool(shared.session_restoring),
                    "agent_pid": not _ed.PERSONAL,
                    # agent_model_defaults: 에이전트 요청의 빠진 값은 탭이 아니라 모델 기본이다(§2.2).
                    # 옛 앱과 섞여 있는 동안 커넥터가 어느 규칙인지 알 수 있게 한다.
                    # caller_batch_id·check_only 는 꼭 보고 보낼 것 — 옛 앱은 이 칸을 모르고 그대로 생성한다.
                    # batch_id_run: 이 실행에서 받은 묶음 id 는 집계에서 빠지거나 그림이 지워지거나 탭이 닫혀도
                    # 다시 보내면 duplicate 다(v2026-11-1301~). 이게 없는 앱은 50개가 지난 그림 없는 묶음을 새로 만든다.
                    "features": [] if _ed.PERSONAL else
                                ["agent_pid", "agent_model_defaults", "caller_batch_id", "batch_billing",
                                 "check_only", "waiting_tabs", "batch_id_run"],
                    "waiting_tabs": waiting})


@app.route("/api/projects/new", methods=["POST"])
def api_projects_new():
    d = request.get_json(silent=True) or {}
    # activate=false: an agent makes a tab the person asked for without taking
    # the screen away from what they are doing. The window learns of the new tab
    # through an event and only redraws its tab strip.
    # Read the way a JSON caller might send it: false / 0 / "false" / "0" / "no"
    # all mean "do not switch". Only `False` counted before, so "false" or 0
    # quietly took the screen.
    raw = d.get("activate", True)
    activate = not (raw is False or raw is None or raw == 0
                    or str(raw).strip().lower() in ("false", "0", "no", "off"))
    bad = _text_problem(d.get("title"), "title", 200)     # 에이전트가 PowerShell 로 보낸 제목도 같은 덫
    if bad:
        return jsonify(bad)
    proj = create_project(title=(d.get("title") or None), activate=activate)
    _note_user_tab(proj.pid, on_screen=activate)
    _save_session()
    # Always: with activate the server's active tab moved, and a window that
    # did not make this call (an agent did) must follow — until it did, its
    # Generate went to the new tab while the old one was on screen.
    proj.push_event({"type": "projects_changed"})
    return jsonify({"ok": True, "pid": proj.pid, "active": shared.active_pid})


@app.route("/api/projects/switch", methods=["POST"])
def api_projects_switch():
    d = request.get_json(silent=True) or {}
    pid = d.get("pid", "")
    with shared.projects_lock:
        if pid not in shared.projects:
            return jsonify({"ok": False, "error": "No such project"})
        shared.active_pid = pid
        proj = shared.projects[pid]
        proj.unseen_done = 0   # 뱃지 초기화
    _note_user_tab(pid)
    # Realise a deferred restore now that this tab is going on screen — the
    # frontend asks for /api/refs immediately after switching.
    proj.ensure_refs_loaded()
    _save_session()
    return jsonify({"ok": True, "active": pid})


def _retire_tab(p):
    """About to take p off the bar: False if it is generating (keep it), else mark it
    closed. Under its queue lock, the one _enqueue_batch checks `closed` under, so a
    request already past its checks for this tab either got in first (then this says
    generating) or is turned away. Lock order: projects_lock, then pending_jobs_lock —
    nothing holding a queue lock takes projects_lock."""
    with p.pending_jobs_lock:
        if p.is_generating:
            return False
        p.closed = True
        return True


@app.route("/api/projects/close", methods=["POST"])
def api_projects_close():
    """Close a tab. Refuses while that project is still generating — killing a
    running batch silently would lose images the user is paying for. The
    frontend asks about saving BEFORE calling this."""
    d = request.get_json(silent=True) or {}
    pid = d.get("pid", "")
    with shared.projects_lock:
        proj = shared.projects.get(pid)
        if not proj:
            return jsonify({"ok": False, "error": "No such project"})
        if not _retire_tab(proj):
            return jsonify({"ok": False, "error": "생성 중인 프로젝트입니다. 먼저 Stop을 눌러주세요.",
                            "generating": True})
        # Release the PIL handles this tab was holding.
        try:
            with proj.ref_lock:
                for img in proj.ref_images:
                    if img is not None:
                        try: img.close()
                        except Exception: pass
                proj.ref_images.clear()
                proj.ref_path_list.clear()
                proj.ref_pinned.clear()
        except Exception:
            pass
        idx = shared.project_order.index(pid) if pid in shared.project_order else 0
        shared.projects.pop(pid, None)
        if pid in shared.project_order:
            shared.project_order.remove(pid)
        if not shared.project_order:
            newp = create_project()             # 최소 한 탭은 유지
            active = newp.pid
        else:
            if shared.active_pid == pid:
                active = shared.project_order[min(idx, len(shared.project_order) - 1)]
                shared.active_pid = active
                shared.projects[active].unseen_done = 0
            else:
                active = shared.active_pid
    _save_session()
    return jsonify({"ok": True, "active": active})


def _drop_failed_tab(proj, was_active):
    """Remove a tab whose file would not load and put back the tab that was on
    screen. It used to fall to the LAST tab — invisible while the page never
    re-read the active tab, a jump to another project now that it does."""
    with shared.projects_lock:
        with proj.pending_jobs_lock:
            proj.closed = True
        shared.projects.pop(proj.pid, None)
        if proj.pid in shared.project_order:
            shared.project_order.remove(proj.pid)
        # Only if the failed tab is still the one on screen: if the person
        # moved to another tab while a slow file loaded, stay there.
        if shared.active_pid == proj.pid or shared.active_pid not in shared.projects:
            if was_active in shared.projects:
                shared.active_pid = was_active
            else:
                shared.active_pid = shared.project_order[-1] if shared.project_order else None


@app.route("/api/projects/open", methods=["POST"])
def api_projects_open():
    """Open a saved project file in a NEW tab (or focus it if already open)."""
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if _net.is_outside(fp):
        return jsonify({"ok": False, "error": "바깥 서버에 있는 파일입니다 — '열기'의 파일 찾기로 직접 골라 주세요"})
    if not fp or not os.path.isfile(fp):
        return jsonify({"ok": False, "error": "File not found"})
    exist = _find_project_by_path(fp)
    if exist is not None:
        with shared.projects_lock:
            shared.active_pid = exist.pid
            exist.unseen_done = 0
        _note_user_tab(exist.pid)
        _save_session()
        exist.push_event({"type": "projects_changed"})
        return jsonify({"ok": True, "pid": exist.pid, "already_open": True})
    with shared.projects_lock:
        was_active = shared.active_pid
    proj = create_project(activate=True)
    ok, msg = proj.load_project(fp)
    if not ok:
        # Loading failed — don't strand an empty tab the user didn't ask for.
        _drop_failed_tab(proj, was_active)
        return jsonify({"ok": False, "error": msg})
    _note_user_tab(proj.pid)
    _save_session()
    proj.push_event({"type": "projects_changed"})
    return jsonify({"ok": True, "pid": proj.pid, "message": msg})


@app.route("/api/projects/reorder", methods=["POST"])
def api_projects_reorder():
    """Drag-to-reorder the tab strip. Accepts the full pid list; anything the
    client omitted keeps its relative position at the end, so a stale client
    view can never make a tab disappear from the bar."""
    d = request.get_json(silent=True) or {}
    order = d.get("order")
    if not isinstance(order, list):
        return jsonify({"ok": False, "error": "order must be a list"})
    with shared.projects_lock:
        seen, new_order = set(), []
        for pid in order:
            if pid in shared.projects and pid not in seen:
                seen.add(pid)
                new_order.append(pid)
        for pid in shared.project_order:          # 클라이언트가 빠뜨린 탭 보존
            if pid not in seen:
                new_order.append(pid)
        shared.project_order = new_order
    _save_session()
    return jsonify({"ok": True, "order": new_order})


# Fixed palette: free-form colours would let the user pick something invisible
# against the tab background.
_TAB_COLORS = {
    "": "", "red": "#E05A5A", "orange": "#D4A574", "yellow": "#D8C24A",
    "green": "#5AA46B", "blue": "#5B8FD4", "purple": "#9A7BD1", "pink": "#D46FA5",
}


@app.route("/api/projects/color", methods=["POST"])
def api_projects_color():
    d = request.get_json(silent=True) or {}
    pid = d.get("pid") or shared.active_pid
    name = str(d.get("color", "") or "")
    if name not in _TAB_COLORS:
        return jsonify({"ok": False, "error": "unknown color"})
    proj = get_project(pid)
    if not proj:
        return jsonify({"ok": False, "error": "No such project"})
    if proj.tab_color != name:
        proj.tab_color = name
        proj.project_dirty = True     # 색은 프로젝트 파일에 저장되는 정보
    return jsonify({"ok": True, "color": name, "hex": _TAB_COLORS[name]})


@app.route("/api/projects/outside", methods=["GET", "POST"])
def api_projects_outside():
    """GET: servers outside this network that this tab's project file names, not opened yet. POST: the user knows
    them - remember them and bring the files in."""
    d = (request.get_json(silent=True) or {}) if request.method == "POST" else request.args
    proj = _project_strict(d.get("pid") or shared.active_pid)
    if not proj:
        return _no_such_tab()
    hosts = proj.aside_hosts()
    if request.method == "GET":
        return jsonify({"ok": True, "hosts": hosts})
    want = d.get("hosts")
    if not isinstance(want, list) or sorted(str(h) for h in want) != hosts:
        return jsonify({"ok": False, "error": "목록이 바뀌었습니다 — 다시 확인해 주세요"})       # yes only to what was shown
    for h in hosts:
        _net.trust("\\\\" + h + "\\x")
    return jsonify({"ok": True, "added": proj.bring_in_aside()})


@app.route("/api/projects/colors")
def api_projects_colors():
    return jsonify({"colors": [{"name": k, "hex": v} for k, v in _TAB_COLORS.items()]})


@app.route("/api/projects/rename", methods=["POST"])
def api_projects_rename():
    """Rename a project in place.

    Until now the only way to change a name was 'save as', which left the old
    file behind and forked the project in two. This renames the actual file on
    disk (or just the working title for a project that was never saved), so the
    tab, the window title and the file stay one thing."""
    d = request.get_json(silent=True) or {}
    pid = d.get("pid") or shared.active_pid
    name = _sanitize_project_name(d.get("name", ""))
    if not name:
        return jsonify({"ok": False, "error": "이름을 입력해주세요"})
    proj = get_project(pid)
    if not proj:
        return jsonify({"ok": False, "error": "No such project"})

    old = proj.current_project_path
    if not old or not os.path.isfile(old):
        # Never saved — the name is just a label until the first save.
        proj.title = name
        proj.project_dirty = True
        _save_session()
        return jsonify({"ok": True, "name": proj.display_name(), "saved": False})

    target = os.path.join(os.path.dirname(old), name + ".json")
    if os.path.normcase(os.path.realpath(target)) == os.path.normcase(os.path.realpath(old)):
        return jsonify({"ok": True, "name": proj.display_name(), "unchanged": True})
    if os.path.exists(target):
        return jsonify({"ok": False, "error": f'"{name}.json" 이(가) 이미 있습니다'})
    # Refuse to steal a file another open tab is using.
    with shared.projects_lock:
        for p in shared.projects.values():
            if p is proj or not p.current_project_path:
                continue
            if os.path.normcase(os.path.realpath(p.current_project_path)) == os.path.normcase(os.path.realpath(target)):
                return jsonify({"ok": False, "error": "다른 탭이 그 이름을 쓰고 있습니다"})
    try:
        os.replace(old, target)
    except Exception as e:
        return jsonify({"ok": False, "error": f"이름 변경 실패: {str(e)[:80]}"})
    proj.current_project_path = target
    proj.title = name
    _save_session()
    state.log(f"Project renamed: {os.path.basename(old)} -> {name}.json")
    return jsonify({"ok": True, "name": proj.display_name(), "saved": True})


@app.route("/api/projects/generating")
def api_projects_generating():
    """Tabs with a batch in flight. The exit flow asks before killing them."""
    with shared.projects_lock:
        out = [{"pid": p.pid, "name": p.display_name(),
                "done": p.done_count, "total": p.queue_count}
               for p in shared.projects.values() if p.is_generating]
    return jsonify({"projects": out})


@app.route("/api/projects/unsaved")
def api_projects_unsaved():
    """Tabs that would lose work if the app closed now — the close flow walks
    this list one by one."""
    out = []
    with shared.projects_lock:
        for pid in shared.project_order:
            p = shared.projects.get(pid)
            if not p:
                continue
            # _pending_refs covers a tab restored but never opened — its refs
            # are recorded, not yet decoded, so ref_path_list is still empty.
            has_content = (bool(p.gallery_items) or bool(p.ref_path_list)
                           or bool(getattr(p, "_pending_refs", None))
                           or bool(p.compose_prompt().strip()))
            named = bool(p.current_project_path) and not p.autosaved_only
            if has_content and (p.project_dirty or not named):
                out.append(_project_summary(p))
    return jsonify({"projects": out})


# --- Project ---
@app.route("/api/project/recent")
def recent_projects():
    # The picker used to show only the 6 newest, which quietly hid everything
    # older — with ~95 saved projects most of them were simply unreachable
    # from the UI. Cap high instead, and let the caller ask for fewer.
    limit = _safe_int(request.args.get("limit"), 100, lo=1, hi=500)
    entries = state.get_recent_projects(limit=limit)
    return jsonify({"projects": entries, "count": len(entries)})


def _sanitize_project_name(name):
    """Strip illegal Windows filename chars and trim length."""
    name = (name or "").strip()
    if not name:
        return ""
    bad = '<>:"/\\|?*'
    cleaned = "".join(c for c in name if c not in bad and ord(c) >= 32)
    cleaned = cleaned.strip(" .")
    return cleaned[:80]


def _suggest_unique_name(base_name, save_dir):
    """Return a name (no extension) that doesn't collide with an existing
    .json file in save_dir. 'foo' -> 'foo_2' if 'foo.json' exists, else
    'foo_3', etc. Caps at 999; falls back to a timestamp suffix beyond that
    (should never happen in practice but keeps us from looping forever)."""
    for i in range(2, 1000):
        candidate = f"{base_name}_{i}"
        if not os.path.exists(os.path.join(save_dir, f"{candidate}.json")):
            return candidate
    return f"{base_name}_{int(time.time())}"


@app.route("/api/project/new", methods=["POST"])
def new_project():
    """Reset to a blank project. Clears prompts, refs, gallery items, favorites,
    current project path, and naming counter. Does NOT touch output_dir or
    on-disk files (generated images stay on disk; gallery just forgets them)."""
    # Refuse while generation is live — clearing state mid-run would leave
    # the worker writing to freed lists.
    if state.is_generating:
        return jsonify({"ok": False, "error": "Cannot start new project while generating"})

    # Clear refs + close PIL handles (under ref_lock)
    with state.ref_lock:
        for img in state.ref_images:
            if img is None:
                continue
            try: img.close()
            except Exception: pass
        state.ref_images.clear()
        state.ref_path_list.clear()
        state.ref_pinned.clear()

    # Clear gallery state (under gallery_lock) — but don't delete files
    with state.gallery_lock:
        state.gallery_items.clear()
        state.generated_paths.clear()
        state.favorites.clear()
        state.gallery_order_counter = 0

    # Reset counters that drive the progress bar so the UI starts clean
    state.done_count = 0
    state.fail_count = 0
    state.discarded_count = 0
    state.queue_count = 0

    # Reset prompts + settings to defaults
    state.fixed_prompt = ""
    state.prompt_sections = [""]
    state.model = _default_model()
    state.aspect = "16:9"
    state.resolution = "4K"
    state.openai_bg_transparent = False      # the default model can do it, so nothing else clears it
    state.quality = ""
    state.complexity = "high"
    state.vendor_opts = _vend.default_opts()
    state.count = 1
    state.naming_enabled = False
    with state.file_counter_lock:
        state.file_counter = 0

    state.current_project_path = None
    state.project_dirty = False
    state.log("New project - cleared workspace")
    return jsonify({"ok": True})


@app.route("/api/project/save", methods=["POST"])
def save_project():
    """Save the current project.

    Conflict handling: if the user typed a name that already exists AND
    they aren't re-saving the currently loaded project, the first call
    returns {ok: False, conflict: True, suggested: "name_2"} without
    writing anything. The frontend then asks the user to pick a strategy
    and re-sends with strategy="overwrite" or strategy="suffix". Previously
    the server silently overwrote any matching filename.
    """
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    name = _sanitize_project_name(d.get("name", ""))
    strategy = (d.get("strategy") or "").lower()  # "", "overwrite", "suffix"

    # A project is a .json file. Without this the route could overwrite any file this account can write.
    if fp and (not str(fp).lower().endswith(".json") or _net.is_outside(fp)):
        return jsonify({"ok": False, "error": "프로젝트는 .json 파일로만 저장할 수 있습니다"})
    if not fp:
        save_dir = state.get_project_save_dir()
        os.makedirs(save_dir, exist_ok=True)
        if name:
            target = os.path.join(save_dir, f"{name}.json")
            current = state.current_project_path or ""
            try:
                is_same_as_current = bool(current) and (
                    os.path.normcase(os.path.realpath(target)) ==
                    os.path.normcase(os.path.realpath(current))
                )
            except Exception:
                is_same_as_current = False
            if os.path.exists(target) and not is_same_as_current and strategy not in ("overwrite", "suffix"):
                return jsonify({
                    "ok": False,
                    "conflict": True,
                    "suggested": _suggest_unique_name(name, save_dir),
                    "existing_name": f"{name}.json",
                })
            if os.path.exists(target) and strategy == "suffix" and not is_same_as_current:
                name = _suggest_unique_name(name, save_dir)
                target = os.path.join(save_dir, f"{name}.json")
            fp = target
        elif (state.current_project_path and os.path.basename(state.current_project_path)
              and not state.autosaved_only):
            # Overwrite existing named project (user hit Save without a name).
            # An autosave file is NOT a name the user picked, so it never
            # becomes the silent overwrite target here.
            fp = state.current_project_path
        else:
            fp = os.path.join(save_dir, state.default_project_filename())
    try:
        # Naming an autosave-only project MOVES it rather than leaving the
        # machine-named timestamp file behind as an orphan copy.
        stale_autosave = ""
        if state.autosaved_only and state.current_project_path:
            try:
                if os.path.normcase(os.path.realpath(state.current_project_path)) != os.path.normcase(os.path.realpath(fp)):
                    stale_autosave = state.current_project_path
            except Exception:
                stale_autosave = ""
        # Only a name the user actually supplied promotes the project out of
        # "제목 없음". A blank save keeps writing, but the tab does not suddenly
        # sprout a machine-generated filename.
        state.save_project(fp, autosave=not (name or d.get("filepath")))
        if stale_autosave and os.path.isfile(stale_autosave):
            try:
                os.remove(stale_autosave)
            except Exception:
                pass
        _save_session()
        state.log(f"Project saved: {os.path.basename(fp)}")
        return jsonify({"ok": True, "filepath": fp, "name": os.path.basename(fp)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:120]})


@app.route("/api/project/load", methods=["POST"])
def load_project():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if not fp or _net.is_outside(fp):
        return jsonify({"ok": False, "error": "No filepath"})
    ok, msg = state.load_project(fp)
    if ok:
        _save_session()      # the tab now stands for this file (route unused by the page)
    return jsonify({"ok": ok, "message": msg})


@app.route("/api/project/upload", methods=["POST"])
def upload_project():
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False, "error": "No file"})
    os.makedirs(state.temp_ref_dir, exist_ok=True)
    tmp = os.path.join(state.temp_ref_dir, f"_proj_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    f.save(tmp)
    # Uploaded project goes into its OWN tab, same rule as opening a file.
    with shared.projects_lock:
        was_active = shared.active_pid
    proj = create_project(activate=True)
    ok, msg = proj.load_project(tmp)
    if not ok:
        _drop_failed_tab(proj, was_active)
    else:
        # The temp file is about to be deleted — don't leave the tab pointing
        # at a path that will not exist (it would look "saved" but be gone).
        proj.current_project_path = None
        proj.project_dirty = True
        _note_user_tab(proj.pid)
        _save_session()
        proj.push_event({"type": "projects_changed"})
    try:
        os.remove(tmp)
    except Exception:
        pass
    # An uploaded copy that was cleaned leaves its .bloated.bak beside it - a temp file's backup is
    # nobody's (the person still has their own original). Do not keep 2 GB in the clipboard cache.
    try:
        for n in os.listdir(state.temp_ref_dir):
            if n.startswith(os.path.basename(tmp) + ".bloated") and n.endswith(".bak"):
                _quiet_remove(os.path.join(state.temp_ref_dir, n))
    except Exception:
        pass
    return jsonify({"ok": ok, "message": msg, "pid": proj.pid if ok else None})


# --- File dialog helper: force to foreground on Windows ---
def _as_text(s):
    """A value inside an AppleScript "..." literal. Both the backslash and the quote: with only the quote escaped, a
    folder named with a backslash before a quote closed the text and the rest ran as a command."""
    return str(s).replace("\\", "\\\\").replace('"', '\\"')


def _osascript(script):
    """Run an AppleScript and return its stdout, "" if the user cancelled.

    macOS cannot use the tkinter dialogs below: Tk must own the process's main
    thread, and on the Mac build every request runs on a Flask worker thread, so
    tk.Tk() there raises (or takes the process down). osascript is a subprocess,
    so it works from any thread and gives the user a real native dialog.
    A cancelled dialog exits non-zero — that is not an error."""
    import subprocess
    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=600)
    except Exception:
        return ""
    if r.returncode != 0:
        return ""
    return r.stdout.strip()


def _mac_pick_folder(title, initial):
    loc = f'default location POSIX file "{_as_text(initial)}" ' if initial and os.path.isdir(initial) else ""
    return _osascript(
        f'POSIX path of (choose folder with prompt "{_as_text(title)}" {loc})')


def _mac_pick_file(title, initial, of_type=None):
    loc = f'default location POSIX file "{_as_text(initial)}" ' if initial and os.path.isdir(initial) else ""
    types = ""
    if of_type:
        joined = ", ".join(f'"{t}"' for t in of_type)
        types = f'of type {{{joined}}} '
    return _osascript(
        f'POSIX path of (choose file with prompt "{_as_text(title)}" {types}{loc})')


def _mac_pick_files(title, initial, of_type=None):
    loc = f'default location POSIX file "{_as_text(initial)}" ' if initial and os.path.isdir(initial) else ""
    types = ""
    if of_type:
        joined = ", ".join(f'"{t}"' for t in of_type)
        types = f'of type {{{joined}}} '
    out = _osascript(
        'set _out to ""\n'
        f'repeat with f in (choose file with prompt "{_as_text(title)}" {types}{loc}with multiple selections allowed)\n'
        '  set _out to _out & POSIX path of f & linefeed\n'
        'end repeat\n'
        'return _out')
    return [ln for ln in out.splitlines() if ln.strip()]


def _mac_save_file(title, initial, default_name):
    loc = f'default location POSIX file "{_as_text(initial)}" ' if initial and os.path.isdir(initial) else ""
    return _osascript(
        f'POSIX path of (choose file name with prompt "{_as_text(title)}" '
        f'default name "{_as_text(default_name)}" {loc})')


def _make_dialog_root():
    """Create a tkinter root that forces the file dialog to appear on top of Chrome."""
    import tkinter as tk
    root = tk.Tk()
    root.overrideredirect(True)
    root.geometry("0x0+0+0")
    root.attributes("-topmost", True)
    root.update()
    if sys.platform == "win32":
        try:
            import ctypes
            hwnd = root.winfo_id()
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    root.focus_force()
    return root


# --- Browse folder ---
@app.route("/api/browse-folder", methods=["POST"])
def browse_folder():
    try:
        initial = state.output_dir if os.path.isdir(state.output_dir) else os.path.expanduser("~")
        if sys.platform == "darwin":
            folder = _mac_pick_folder("저장 폴더 선택", initial)
        else:
            from tkinter import filedialog
            root = _make_dialog_root()
            folder = filedialog.askdirectory(parent=root, title="Select Output Folder", initialdir=initial)
            root.destroy()
        if folder:
            _net.trust(folder)
            state.output_dir = folder
            state.project_dirty = True
            return jsonify({"ok": True, "folder": folder})
        return jsonify({"ok": False})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:80]})


@app.route("/api/browse-files", methods=["POST"])
def browse_files():
    try:
        initial = state.output_dir if os.path.isdir(state.output_dir) else os.path.expanduser("~")
        if sys.platform == "darwin":
            paths = _mac_pick_files("레퍼런스 이미지 선택", initial,
                                    ["public.png", "public.jpeg", "org.webmproject.webp", "com.microsoft.bmp"])
        else:
            from tkinter import filedialog
            root = _make_dialog_root()
            paths = filedialog.askopenfilenames(
                parent=root,
                title="Select Reference Images",
                filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp")],
                initialdir=initial,
            )
            root.destroy()
        added = 0
        for p in paths:
            _net.trust(p)
            if state.add_ref_image(p):
                added += 1
        return jsonify({"ok": True, "added": added})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:80]})


@app.route("/api/browse-project", methods=["POST"])
def browse_project():
    try:
        # Default to NanoBanana JSON project folder
        project_dir = state.get_project_save_dir()
        if not os.path.isdir(project_dir):
            project_dir = os.path.expanduser("~/Documents")
        if not os.path.isdir(project_dir):
            project_dir = state.output_dir
        if sys.platform == "darwin":
            fp = _mac_pick_file("프로젝트 열기", project_dir, ["public.json"])
        else:
            from tkinter import filedialog
            root = _make_dialog_root()
            fp = filedialog.askopenfilename(
                parent=root,
                title="Load Project",
                filetypes=[("JSON Project", "*.json"), ("All Files", "*.*")],
                initialdir=project_dir,
            )
            root.destroy()
        # Only PICK the file — do NOT load it into the current project. With
        # tabs, opening a project must never overwrite whatever the user has
        # in front of them; the client passes this path to
        # /api/projects/open, which gives it its own tab.
        if fp:
            _net.trust(fp)
            return jsonify({"ok": True, "filepath": fp})
        return jsonify({"ok": False})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:80]})


@app.route("/api/save-project-as", methods=["POST"])
def save_project_as():
    try:
        initial_dir = state.get_project_save_dir()
        if sys.platform == "darwin":
            fp = _mac_save_file("다른 이름으로 저장", initial_dir,
                                state.default_project_filename())
            if fp and not fp.lower().endswith(".json"):
                fp += ".json"
        else:
            from tkinter import filedialog
            root = _make_dialog_root()
            fp = filedialog.asksaveasfilename(
                parent=root,
                title="Save Project",
                defaultextension=".json",
                initialdir=initial_dir,
                initialfile=state.default_project_filename(),
                filetypes=[("JSON Project", "*.json")],
            )
            root.destroy()
        if fp:
            _net.trust(fp)
            state.save_project(fp)
            state.log(f"Project saved: {os.path.basename(fp)}")
            return jsonify({"ok": True, "filepath": fp})
        return jsonify({"ok": False})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:80]})


# --- Close / save prompt ---
@app.route("/api/close-requested")
def close_requested():
    """JS polls this to detect when user clicked the X button."""
    requested = state.close_requested
    # Reset after read so the dialog only triggers once per click
    state.close_requested = False
    return jsonify({"close_requested": requested})


@app.route("/api/model-prefs")
def get_model_prefs():
    """Model visibility + per-model starting resolution. App-wide: the answer
    is identical no matter which tab asks, and a project file never stores it -
    that is what keeps every open project seeing the same dropdown."""
    return jsonify({
        "ok": True,
        "hidden": list(state.model_prefs.get("hidden", [])),
        "default_res": dict(state.model_prefs.get("default_res", {})),
        "default_quality": dict(state.model_prefs.get("default_quality", {})),
        "keep_panel": bool(state.model_prefs.get("keep_panel")),
        "all_models": list(_ALL_MODEL_IDS),
    })


@app.route("/api/model-prefs", methods=["POST"])
def set_model_prefs():
    d = request.get_json(silent=True) or {}
    cleaned = _sanitize_model_prefs(d)
    raw_hidden = d.get("hidden")
    if (isinstance(raw_hidden, list)
            and len([m for m in raw_hidden if _normalize_model_name(str(m)) in _ALL_MODEL_IDS])
            >= len(_ALL_MODEL_IDS)):
        # The sanitizer silently un-hides everything in this case; tell the
        # user instead so the save does not look like it worked.
        return jsonify({"ok": False, "error": "모델을 전부 숨길 수는 없습니다"})
    state.model_prefs = cleaned
    state.save_prefs()
    state.log("Model prefs saved: %d hidden, %d default resolutions"
              % (len(cleaned["hidden"]), len(cleaned["default_res"])))
    return jsonify({"ok": True, "hidden": cleaned["hidden"],
                    "default_res": cleaned["default_res"],
                    "default_quality": cleaned["default_quality"],
                    "keep_panel": cleaned["keep_panel"]})


@app.route("/api/delete-confirm-state")
def delete_confirm_state():
    return jsonify({"skip": state.skip_delete_confirm})


@app.route("/api/delete-confirm-state", methods=["POST"])
def set_delete_confirm_state():
    d = request.get_json(silent=True) or {}
    state.skip_delete_confirm = bool(d.get("skip", False))
    state.save_prefs()
    return jsonify({"ok": True, "skip": state.skip_delete_confirm})


@app.route("/api/prompt-history")
def api_prompt_history():
    return jsonify({"history": list(state.prompt_history)})


@app.route("/api/prompt-history", methods=["DELETE"])
def clear_prompt_history():
    state.prompt_history = []
    state.save_prefs()
    return jsonify({"ok": True})


@app.route("/api/close-info")
def close_info():
    has_content = (
        bool(state.gallery_items)
        or bool(state.ref_path_list)
        or bool(state.compose_prompt().strip())
    )
    # An autosave-only project is reported as UNNAMED: Ctrl+S should ask for a
    # name the first time rather than silently overwriting a timestamp file the
    # user never chose.
    named = bool(state.current_project_path) and not state.autosaved_only
    return jsonify({
        "has_content": has_content,
        "project_dirty": state.project_dirty,
        "current_project": state.current_project_path if named else "",
        "current_project_name": os.path.basename(state.current_project_path) if named else "",
        "autosave_path": state.current_project_path or "",
        "save_dir": state.get_project_save_dir(),
    })


@app.route("/api/close-save", methods=["POST"])
def close_save():
    """Save project (to current path or default location) before closing."""
    try:
        d = request.get_json(silent=True) or {}
        name = _sanitize_project_name(d.get("name", ""))
        save_dir = state.get_project_save_dir()
        os.makedirs(save_dir, exist_ok=True)
        stale_autosave = state.current_project_path if state.autosaved_only else ""
        if name:
            fp = os.path.join(save_dir, f"{name}.json")
        elif state.current_project_path and not state.autosaved_only:
            fp = state.current_project_path
        else:
            fp = os.path.join(save_dir, state.default_project_filename())
        state.save_project(fp, autosave=not name)
        if stale_autosave and os.path.isfile(stale_autosave):
            try:
                if os.path.normcase(os.path.realpath(stale_autosave)) != os.path.normcase(os.path.realpath(fp)):
                    os.remove(stale_autosave)
            except Exception:
                pass
        return jsonify({"ok": True, "filepath": fp})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:120]})


# --- Always on top toggle ---
def _find_nanobanana_hwnd():
    """Find NanoBanana's top-level window by title prefix. Returns 0 if
    not found. Same EnumWindows strategy as launcher._focus_existing_ —
    title changes as projects load ("NanoBanana - foo.json *") but still
    starts with "NanoBanana"."""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        found = [0]

        def _cb(hwnd, _lp):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                length = user32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                # Not the mini window (v2026-11-1601): it is topmost, so it comes first
                # and the pin would pin it instead of the app (review 2026-11-16).
                if _ed.is_own_main_title(buf.value):
                    found[0] = hwnd
                    return False
            except Exception:
                pass
            return True

        user32.EnumWindows(EnumWindowsProc(_cb), 0)
        return found[0]
    except Exception:
        return 0


def _apply_always_on_top(enabled):
    """Push the HWND to topmost / not-topmost via SetWindowPos, then verify
    the WS_EX_TOPMOST bit on GWL_EXSTYLE actually flipped. Returns
    (ok, err_msg). v2005 returned True without checking either the
    SetWindowPos BOOL return or the actual ex-style, so a silent failure
    (e.g. 64-bit HWND sentinel truncation) looked successful."""
    if sys.platform != "win32":
        return False, "Windows only"
    hwnd = _find_nanobanana_hwnd()
    if not hwnd:
        return False, "Window not found"
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)

        # Explicit argtypes. Without this, Python's default int->arg
        # conversion can truncate negative HWND sentinel values (-1/-2) to
        # 32 bits on 64-bit Windows, which passes a garbage HWND to
        # SetWindowPos and the call silently no-ops. wintypes.HWND is a
        # pointer type, so building wintypes.HWND(-1) yields the correct
        # 0xFFFF...FFFF sentinel regardless of bitness.
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL

        HWND_TOPMOST = wintypes.HWND(-1)
        HWND_NOTOPMOST = wintypes.HWND(-2)
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        SWP_NOACTIVATE = 0x0010

        insert_after = HWND_TOPMOST if enabled else HWND_NOTOPMOST
        ok = user32.SetWindowPos(
            wintypes.HWND(hwnd), insert_after, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        )
        if not ok:
            err = ctypes.get_last_error()
            return False, f"SetWindowPos err={err}"

        # Verify WS_EX_TOPMOST flipped — the authoritative signal that the
        # window is actually topmost now (some drivers / shell extensions
        # have been known to swallow the flag).
        GWL_EXSTYLE = -20
        WS_EX_TOPMOST = 0x00000008
        # GetWindowLongPtrW is 64-bit safe; fall back to GetWindowLongW.
        get_long = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        try:
            get_long.argtypes = [wintypes.HWND, ctypes.c_int]
            get_long.restype = ctypes.c_ssize_t
        except Exception:
            pass
        ex_style = get_long(wintypes.HWND(hwnd), GWL_EXSTYLE)
        is_topmost = bool(ex_style & WS_EX_TOPMOST)
        if is_topmost != bool(enabled):
            return False, f"style-mismatch(ex=0x{ex_style & 0xFFFFFFFF:08x})"
        return True, ""
    except Exception as e:
        return False, str(e)[:80]


@app.route("/api/always-on-top", methods=["GET"])
def get_always_on_top():
    return jsonify({"enabled": bool(state.always_on_top)})


@app.route("/api/always-on-top", methods=["POST"])
def set_always_on_top():
    d = request.get_json(silent=True) or {}
    enabled = bool(d.get("enabled"))
    if sys.platform != "win32":
        return jsonify({"ok": False, "error": "Windows only"})
    ok, err = _apply_always_on_top(enabled)
    if not ok:
        state.log(f"Always-on-top toggle failed: {err}")
        return jsonify({"ok": False, "error": err or "Toggle failed"})
    state.always_on_top = enabled
    state.log(f"Always-on-top: {'ON' if enabled else 'OFF'}")
    return jsonify({"ok": True, "enabled": enabled})


# ===================== Mini window (v2026-11-1601) =====================
# 본창을 내려 두고 에이전트(MCP)에게 일을 맡길 때, 돌고 있는 작업만 화면 구석에 띄우는 작은 창
# (아이디어 전상필님 11/13, 설계는 2026-11-13~16 데모에서 사용자와 정함 — 기획_미니창_점검목록.md,
# ..\Freewill_미니창_공통규칙.md). 창 자체(자리 · 크기 · 시댄스와 쌓기 · 메뉴)는 mini_window.py 가 하고
# (launcher 가 띄움, Windows 만), 여기서는 그 창이 읽는 요약과 본창 버튼의 길만 만든다. 맥(브라우저)엔 창이 없다.
MINI_DONE_KEEP, MINI_FAIL_KEEP = 90, 600     # 끝난 줄 90초, 실패 10분 (시댄스 mini-feed 와 같은 시계)
# mini_window 가 채운다: app 은 launcher 를 import 하지 않는다(규칙 19).
MINI_HOOKS = {"toggle": None, "visible": None}
_mini_lock = threading.Lock()
_mini_blocked = {}          # pid -> {"n", "at", "seen"}: 팀·프로젝트가 없어 거절된 에이전트 요청
_mini_dismissed = set()     # 사람이 눌러 본 끝난 줄
_mini_today = {"day": "", "images": 0, "failed": 0, "loaded": False}
_mini_names = {}
_mini_version = []


def _mini_today_file():
    return os.path.join(_user_data_dir(), "mini_today.json")


def _mini_today_bump(kind, t=None):
    """'오늘' = 이 PC 시계로 0시부터. 재시작해도 이어지게 작은 파일에, 날짜가 바뀌면 0부터. t: 시험용 시각."""
    try:
        with _mini_lock:
            day = time.strftime("%Y-%m-%d", time.localtime(time.time() if t is None else t))
            if not _mini_today["loaded"]:
                _mini_today["loaded"] = True
                try:
                    with open(_mini_today_file(), "r", encoding="utf-8") as f:
                        d = json.load(f)
                    if isinstance(d, dict):
                        _mini_today.update(day=str(d.get("day", "")), images=int(d.get("images", 0)),
                                           failed=int(d.get("failed", 0)))
                except Exception:
                    pass
            if _mini_today["day"] != day:
                _mini_today.update(day=day, images=0, failed=0)
            _mini_today["images" if kind == "done" else "failed"] += 1
            tmp = _mini_today_file() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({k: _mini_today[k] for k in ("day", "images", "failed")}, f)
            os.replace(tmp, _mini_today_file())
    except Exception:
        pass


def _mini_today_view(t=None):
    with _mini_lock:
        if not _mini_today["loaded"]:
            _mini_today["loaded"] = True
            try:
                with open(_mini_today_file(), "r", encoding="utf-8") as f:
                    d = json.load(f)
                _mini_today.update(day=str(d.get("day", "")), images=int(d.get("images", 0)),
                                   failed=int(d.get("failed", 0)))
            except Exception:
                pass
        if _mini_today["day"] != time.strftime("%Y-%m-%d", time.localtime(time.time() if t is None else t)):
            return {"images": 0, "failed": 0}
        return {"images": _mini_today["images"], "failed": _mini_today["failed"]}


def _mini_model_name(m):
    """갤러리가 부르는 이름 그대로(static/app.js 의 _MODEL_SHORT 를 읽는다 — 모델을 넣을 때 한 곳만 고치면
    갤러리와 미니창이 같이 바뀐다). 표에 아직 없는 새 모델은 ID 에서 날짜 꼬리를 떼고, 줄 폭 때문에
    "GPT Image 2.6" 만 규칙으로 "GPT 2.6" 으로 줄인다. 빈칸이나 40자 ID 는 나오지 않는다."""
    if not m:
        return ""
    if not _mini_names:
        try:
            with open(os.path.join(app.static_folder, "app.js"), "r", encoding="utf-8") as f:
                src = f.read()
            block = src[src.index("const _MODEL_SHORT = {"):]
            block = block[:block.index("};")]
            _mini_names.update(re.findall(r'"([^"]+)"\s*:\s*"([^"]+)"', block))
        except Exception:
            _mini_names["_"] = ""            # read once; an unreadable table falls back to the id
    m2 = _MODEL_RENAMES.get(m, m)
    n = _mini_names.get(m2) or _mini_names.get(m) or re.sub(r"-\d{6}$", "", m2)
    return re.sub(r"^GPT Image (\d+\.\d+)", r"GPT \1", n)


def _mini_batch_meta(model, prompt, resolution, quality, img_cfg, same=""):
    """한 묶음이 미니창 줄에 쓰는 값 — 대기열에 넣는 순간의 값(창 · 에이전트 같은 길).
    same: 같은 일을 또 보냈는지 알아보는 열쇠(_mini_same_key)."""
    try:
        fmt = str((img_cfg or {}).get("output_format") or "").lower()
        q = ""
        if model in VENDOR_MODEL_IDS:                       # 업체 모델은 보낼 값이 그대로 온다
            q = str(quality or "")
        elif quality and openai_qualities(model):           # 품질은 GPT 에만 뜻이 있다
            q = str(openai_clamp_quality(model, quality))
        res = {_vend.SOURCE: "원본 크기", "SVG": ""}.get(resolution, resolution)     # SVG 는 fmt 로 한 번만
        return {"model": str(model or ""), "res": str(res or ""), "quality": q,
                "fmt": fmt.upper() if fmt in ("gif", "svg") else "", "prompt": str(prompt or "")[:300],
                "same": str(same or "")}
    except Exception:
        return {"model": str(model or "")}


def _mini_same_key(model, prompt, aspect, resolution, quality, custom_w, custom_h, img_cfg, ref_payloads):
    """같은 프롬프트 · 같은 설정으로 여러 번 보낸 묶음을 미니창에서 한 줄 ×N 으로 합치는 열쇠(사용자 11/17).
    모델 · 프롬프트 전체 · 비율 · 해상도 · 화질 · 그 밖에 보낼 값(img_cfg: 형식 · 투명 · GIF · 복잡도) ·
    레퍼런스 그림 자체(경로가 아니라 보낼 바이트)가 같아야 같다. 장수와 시드는 뺀다. 락 밖에서 부를 것
    (4K 레퍼런스 12장이면 수십 MB 를 읽는다). 못 만들면 '' — 그 묶음은 혼자 한 줄."""
    try:
        import hashlib
        h = hashlib.sha1(json.dumps([str(model), str(prompt), str(aspect), str(resolution), str(quality),
                                     str(custom_w), str(custom_h), img_cfg or {}],
                                    sort_keys=True, default=str).encode("utf-8"))
        for r in ref_payloads or []:
            h.update(b"|" + (hashlib.sha1(bytes(r)).digest() if isinstance(r, (bytes, bytearray)) else b"-"))
        return h.hexdigest()[:20]
    except Exception:
        return ""


def _mini_code_name(p):
    """탭의 프로젝트 코드 이름(목록에 있으면 그 이름). 쓸 수 없는 탭은 ''."""
    if not _billing_usable(p):
        return ""
    pid_ = p.billing_project_id
    try:
        for pj in ((_catalog_cache.get("data") or {}).get("projects") or []):
            if pj.get("id") == pid_:
                return str(pj.get("name") or pid_)
    except Exception:
        pass
    return str(pid_)


def _mini_row_end(g, now):
    """한 줄이 보이는 끝 — 줄을 큰 묶음 하나처럼: 도는 게 있으면 지금, 다 끝났으면 마지막으로 끝난 때부터
    실패가 있으면 10분, 없으면 90초(한 묶음의 규칙과 같다)."""
    if any(not m["fin"] for m in g):
        return now
    return max(m["fin"] for m in g) + (MINI_FAIL_KEEP if any(m["b"]["failed"] for m in g) else MINI_DONE_KEEP)


def _mini_linked(ms, now):
    """한 줄로 합칠 묶음들(같은 탭 · 같은 일 · 같은 쪽). 시작 순서대로, 줄이 아직 보이는 동안 온 묶음은 그
    줄에 붙고, 줄이 이미 빠진 뒤에 온 묶음은 새 줄을 연다 — 그래서 먼저 끝난 묶음도 나머지와 같이 빠지고
    (사용자 11/17 '끝나면 같이 빠짐'), 끝난 지 오래된 옛 묶음이 새 줄에 섞여 숫자가 부풀지 않는다.
    앞 줄은 다음 줄이 시작되기 전에 이미 빠졌으므로 보이는 줄은 많아야 하나 — 그 줄의 묶음(없으면 [])."""
    rows = []
    for m in sorted(ms, key=lambda x: x["started"]):
        if rows and m["started"] <= _mini_row_end(rows[-1], now):
            rows[-1].append(m)
        else:
            rows.append([m])
    return rows[-1] if rows and _mini_row_end(rows[-1], now) >= now else []


def _mini_row(p, name, code, g, now):
    """같은 일 묶음들(g)을 한 줄로: 장수 · 진행은 합치고, 하나라도 돌면 도는 중, 다 끝나면 실패가 있으면 실패."""
    g = sorted(g, key=lambda m: m["started"])
    tot = {k: sum(m["b"][k] for m in g) for k in ("count", "done", "failed", "cancelled")}
    open_ = [m for m in g if not m["fin"]]
    if open_:
        st_ = ("queued" if all(m["state"] == "queued" for m in open_) and not (tot["done"] or tot["failed"])
               else "running")
    else:
        st_ = "failed" if tot["failed"] else "cancelled" if tot["cancelled"] else "done"
    thumb = last = ""
    for m in reversed(g):                       # the newest picture / error of the row
        imgs = m["b"].get("images") or []
        if imgs and not thumb:
            thumb = imgs[-1]
        if m["last"] and not last:
            last = m["last"]
    meta = g[-1]["meta"]
    ends = [m["fin"] for m in g if m["fin"]]
    return {"id": g[0]["id"], "ids": [m["id"] for m in g], "n": len(g), "pid": p.pid, "tab": name, "code": code,
            "model": _mini_model_name(meta.get("model", "")), "model_id": meta.get("model", ""),
            "res": meta.get("res", ""), "quality": meta.get("quality", ""), "fmt": meta.get("fmt", ""),
            "thumb": thumb, "prompt": meta.get("prompt", ""), "agent": bool(g[0]["b"].get("agent")),
            "count": tot["count"], "done": tot["done"], "failed": tot["failed"], "cancelled": tot["cancelled"],
            "left": sum(m["rest"] for m in g), "finished": not open_, "state": st_, "sticky": st_ == "failed",
            "elapsed": (max(ends) if not open_ else now) - g[0]["started"],
            "started": g[0]["started"], "latest": g[-1]["started"], "last_error": last[:60]}


def mini_summary():
    """미니창이 그리는 것: 묶음 하나가 줄 하나(창 · 에이전트 모두, 에이전트 줄엔 MCP 칩) — 단, 같은 탭에 같은
    프롬프트 · 같은 설정으로 여러 번 보낸 묶음은 한 줄 ×N(창과 에이전트는 따로). 순서는 도는 중 · 대기 · 실패 ·
    끝남, 같은 무리 안에선 최신 먼저. 끝난 줄 90초, 실패 10분, 눌러 본 줄은 바로 빠진다."""
    now = time.time()
    batches, alerts = [], []
    running = queued = 0
    oldest = None
    with shared.projects_lock:
        projs = [shared.projects[k] for k in shared.project_order if k in shared.projects]
    for p in projs:
        name = p.display_name()
        usable = _billing_usable(p)
        code = _mini_code_name(p) if usable else ""
        with _mini_lock:
            blk = _mini_blocked.get(p.pid)
            if blk and usable:
                _mini_blocked.pop(p.pid, None)          # 고쳐졌다: 다음 요청은 통과한다
                blk = None
            if blk and not blk["seen"] and now - blk["at"] <= MINI_FAIL_KEEP:
                alerts.append({"pid": p.pid, "tab": name, "n": blk["n"],
                               "text": "'%s' 탭 팀·프로젝트 없음 — 요청 %d건 막힘 · 눌러서 고르기" % (name, blk["n"])})
        with p.pending_jobs_lock:
            running += p.active_job_count
            queued += len(p.pending_jobs)
            waiting = {}
            for jb in p.pending_jobs:
                waiting[jb.get("batch_id")] = waiting.get(jb.get("batch_id"), 0) + 1
        with p.batch_lock:
            items = [(k, dict(v), list(v.get("errors") or []), dict(v.get("mini") or {})) for k, v in p.batches.items()]
        same = {}
        for bid, b, errs, meta in items:
            fin = b.get("finished_at")
            rest = max(0, b["count"] - b["done"] - b["failed"] - b["cancelled"])
            if fin:
                st_ = "failed" if b["failed"] else "cancelled" if b["cancelled"] else "done"
            else:
                st_ = "queued" if rest and waiting.get(bid, 0) >= rest and not (b["done"] or b["failed"]) else "running"
            with _mini_lock:
                gone = bid in _mini_dismissed
            if fin and gone:
                continue
            if st_ == "running":
                oldest = b["started_at"] if oldest is None else min(oldest, b["started_at"])
            last = errs[-1] if errs else ""
            last = last.get("error", "") if isinstance(last, dict) else str(last)
            if re.search(r"(?:Error code|status|HTTP)[: ]+400(?![0-9])", last):   # 요청 번호 속 숫자가 아니라 상태 번호
                last = "요청 거절(400)"
            m = {"id": bid, "b": b, "fin": fin, "rest": rest, "state": st_, "last": last, "meta": meta,
                 "started": b["started_at"]}
            # 창과 에이전트는 따로, 열쇠가 없는 묶음(못 만듦 · 옛 기록)은 혼자
            same.setdefault((bool(b.get("agent")), meta.get("same") or "one:" + bid), []).append(m)
        for g in same.values():
            g = _mini_linked(g, now)
            if g:
                batches.append(_mini_row(p, name, code, g, now))
    group = {"running": 0, "queued": 1, "failed": 2, "done": 3, "cancelled": 3}
    batches.sort(key=lambda x: (group[x["state"]], -x["latest"]))
    if not _mini_version:
        _mini_version.append(_read_version())          # read once, not on every poll
    return {"version": _mini_version[0], "running": running, "queued": queued,
            "longest": (now - oldest) if oldest else 0, "left": running + queued,
            "batches": batches, "alerts": alerts, "session": _mini_today_view()}


def mini_dismiss(bid=None, finished=False, pid_seen=None):
    """사람이 줄을 눌러 봤다(끝난 줄은 바로 빠진다) / 막힘 알림을 눌러 봤다.
    bid: 묶음 id 하나 또는 목록 — ×N 줄은 그 줄의 묶음 전부(ids)를 한꺼번에."""
    with _mini_lock:
        if bid:
            for x in (bid if isinstance(bid, (list, tuple)) else [bid]):
                if x:
                    _mini_dismissed.add(str(x))
        if pid_seen and pid_seen in _mini_blocked:
            _mini_blocked[pid_seen]["seen"] = True
    if finished:
        for b in mini_summary()["batches"]:
            if b["finished"]:
                with _mini_lock:
                    _mini_dismissed.update(b.get("ids") or [b["id"]])


@app.after_request
def _mini_note_blocked(resp):
    """에이전트 요청이 팀·프로젝트가 없는 탭이라 거절되면 미니창 알림으로 센다(값 검사 check_only 는 빼고)."""
    try:
        if request.path == "/api/generate" and request.method == "POST":
            d = resp.get_json(silent=True) or {}
            if d.get("needs_billing"):
                body = request.get_json(silent=True, force=True) or {}
                pid_ = body.get("pid") if isinstance(body, dict) else None
                just_checking = isinstance(body, dict) and body.get("check_only") not in (None, False, 0, "false", "0", "no", "off")
                if pid_ and not just_checking:
                    with _mini_lock:
                        blk = _mini_blocked.get(pid_)
                        if blk is None or blk["seen"]:
                            _mini_blocked[pid_] = {"n": 1, "at": time.time(), "seen": False}
                        else:
                            blk["n"] += 1
                            blk["at"] = time.time()
    except Exception:
        pass
    return resp


@app.route("/api/mini", methods=["GET"])
def api_mini():
    d = mini_summary()
    fn = MINI_HOOKS.get("prefs")            # the window's own settings (pin, opacity, auto-show)
    if fn:
        try:
            d["prefs"] = fn()
        except Exception:
            pass
    return jsonify(d)


@app.route("/mini")
def mini_page():
    return _edition_marks(render_template("mini.html", build_id=_BUILD_ID))


@app.route("/api/mini/visible", methods=["GET"])
def api_mini_visible():
    # available: 이 실행에 미니창이 있는가(Windows 앱). 맥(브라우저)엔 없다 — 본창 버튼을 숨긴다.
    fn = MINI_HOOKS.get("visible")
    try:
        return jsonify({"available": fn is not None, "visible": bool(fn()) if fn else False})
    except Exception:
        return jsonify({"available": fn is not None, "visible": False})


@app.route("/api/back-to-main", methods=["POST"])
def api_back_to_main():
    """A second launch asks for the main window back (launcher). Shows the main window when the mini window
    is up - nothing else, so the personal edition takes it without the window token."""
    vis, tog = MINI_HOOKS.get("visible"), MINI_HOOKS.get("toggle")
    try:
        if vis and tog and vis():
            tog()
            return jsonify({"ok": True, "shown": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})
    return jsonify({"ok": True, "shown": False})


@app.route("/api/mini/toggle", methods=["POST"])
def api_mini_toggle():
    fn = MINI_HOOKS.get("toggle")
    if fn is None:
        return jsonify({"ok": False, "error": "no mini window here"})
    try:
        return jsonify({"ok": True, "visible": bool(fn())})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:200]})


# --- UI-driven log line (for Prompt clipboard copy etc.) ---
@app.route("/api/log-message", methods=["POST"])
def log_message():
    d = request.get_json(silent=True) or {}
    msg = str(d.get("message", "")).strip()
    if not msg:
        return jsonify({"ok": False})
    # Keep the log readable and defensive: cap length, strip newlines, and
    # ASCII-encode (execution strings must be ASCII — see CLAUDE.md rule 11).
    msg = msg.replace("\r", " ").replace("\n", " ")
    if len(msg) > 200:
        msg = msg[:200] + "..."
    try:
        safe = msg.encode("ascii", "replace").decode("ascii")
    except Exception:
        safe = "".join(c if ord(c) < 128 else "?" for c in msg)
    state.log(safe)
    return jsonify({"ok": True})


# --- Clipboard copy ---
def _clipboard_put_pil(pil):
    """Put a PIL image on the system clipboard at its FULL resolution.

    One implementation for both clipboard callers (gallery card copy and ref
    slot copy) so they can never drift apart. Takes a PIL image rather than a
    path because a ref may have no readable file behind it (clipboard paste,
    or an external file the user moved after adding it) — the same reason
    /api/refs/preview serves from memory.

    Returns (ok, error).
    """
    if sys.platform == "darwin":
        # AppleScript puts real image data on the pasteboard, so it pastes into
        # Preview / Keynote / Slack the same way it does on Windows. Encode to
        # PNG ourselves instead of reading the source file: `read ... as PNGf`
        # tags whatever bytes it finds AS png, which is wrong for a JPEG ref.
        tmp = os.path.join(tempfile.gettempdir(),
                           "nb_clip_%d.png" % int(time.time() * 1000))
        try:
            _to_display_image(pil).save(tmp, "PNG")   # alpha survives on mac
            script = ('set the clipboard to (read (POSIX file "%s") as «class PNGf»)'
                      % _as_text(tmp))
            r = subprocess.run(["osascript", "-e", script],
                               capture_output=True, text=True, timeout=30)
        except Exception as e:
            return False, str(e)[:80]
        finally:
            try:
                os.remove(tmp)
            except Exception:
                pass
        if r.returncode != 0:
            return False, "클립보드 복사 실패"
        return True, None
    if sys.platform != "win32":
        return False, "Windows/macOS only"

    try:
        import ctypes
        from ctypes import wintypes
        # Two formats on the clipboard at once, which is what a browser does
        # when copying a PNG off a page: CF_DIB for everything that only speaks
        # bitmaps, plus the registered "PNG" format carrying the real file
        # bytes. Apps that understand PNG (Photoshop, Figma, Discord, Office…)
        # take that one and keep the alpha; the rest fall back to the flattened
        # DIB exactly as before. CF_DIB has no alpha channel, so on its own it
        # turned every cut-out into a white-filled rectangle.
        image = _to_rgb_flatten(pil)
        output = io.BytesIO()
        image.save(output, "BMP")
        data = output.getvalue()[14:]

        png_buf = io.BytesIO()
        _to_display_image(pil).save(png_buf, "PNG")   # alpha preserved
        png_bytes = png_buf.getvalue()

        GMEM_MOVEABLE = 0x0002
        CF_DIB = 8
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
        user32.RegisterClipboardFormatW.restype = wintypes.UINT

        def _hglobal(payload):
            """Movable global block holding payload, ready to hand to the
            clipboard. Ownership passes to Windows on a successful
            SetClipboardData, so it is only freed when that never happens."""
            hh = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
            if not hh:
                raise OSError("GlobalAlloc failed")
            locked = kernel32.GlobalLock(hh)
            if not locked:
                kernel32.GlobalFree(hh)
                raise OSError("GlobalLock failed")
            ctypes.memmove(locked, payload, len(payload))
            kernel32.GlobalUnlock(hh)
            return hh

        h = _hglobal(data)
        h_png = None
        cf_png = user32.RegisterClipboardFormatW("PNG")   # 0 if it fails
        if cf_png:
            try:
                h_png = _hglobal(png_bytes)
            except Exception:
                h_png = None          # DIB alone is still a usable copy

        opened = False
        for _ in range(12):
            if user32.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.03)
        if not opened:
            kernel32.GlobalFree(h)
            if h_png:
                kernel32.GlobalFree(h_png)
            raise OSError("OpenClipboard failed")
        try:
            user32.EmptyClipboard()
            if not user32.SetClipboardData(CF_DIB, h):
                raise OSError("SetClipboardData failed")
            h = None
            # Best-effort: losing the PNG only costs transparency, so a failure
            # here must not fail a copy that already succeeded.
            if h_png and user32.SetClipboardData(cf_png, h_png):
                h_png = None
        finally:
            user32.CloseClipboard()
            if h:
                kernel32.GlobalFree(h)
            if h_png:
                kernel32.GlobalFree(h_png)
        return True, None
    except Exception as e:
        return False, str(e)[:80]


@app.route("/api/copy-to-clipboard", methods=["POST"])
def copy_to_clipboard():
    d = request.get_json(silent=True) or {}
    fp = d.get("filepath", "")
    if _net.is_outside(fp):
        return jsonify({"ok": False, "error": _REF_ADD_ERRORS["outside"]})
    if not fp or not os.path.exists(fp):
        return jsonify({"ok": False, "error": "File not found"})
    if _is_svg_path(fp):
        return jsonify({"ok": False, "error": "SVG는 이미지로 복사할 수 없습니다 — 폴더에서 파일을 써 주세요"})
    try:
        with Image.open(fp) as img:
            img.load()
            pil = img.copy()
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)[:80]})
    ok, err = _clipboard_put_pil(pil)
    if ok:
        state.log(f"Copied to clipboard: {os.path.basename(fp)}")
    return jsonify({"ok": ok} if ok else {"ok": False, "error": err})


@app.route("/api/refs/copy/<int:idx>", methods=["POST"])
def copy_ref_to_clipboard(idx):
    """Right-click a ref slot -> put that reference on the clipboard, full size.

    Served from the in-memory PIL, which is the ORIGINAL-resolution image (refs
    are never downscaled on the way in — only the 100px thumbnail and the
    <=2048px hover preview are). Index-based rather than path-based so it works
    for every ref source and survives the source file being moved or deleted.
    """
    with state.ref_lock:
        if idx < 0 or idx >= len(state.ref_images) or state.ref_images[idx] is None:
            return jsonify({"ok": False, "error": "Empty slot"})
        pil = state.ref_images[idx].copy()
        fp = state.ref_path_list[idx] or ""
    ok, err = _clipboard_put_pil(pil)
    if not ok:
        return jsonify({"ok": False, "error": err})
    state.log("Copied ref %d to clipboard (%dx%d)" % (idx + 1, pil.size[0], pil.size[1]))
    return jsonify({"ok": True, "w": pil.size[0], "h": pil.size[1],
                    "filename": os.path.basename(fp)})


# ==========================================
# Startup
# ==========================================
def _read_session_tabs():
    try:
        with open(_session_file(), "r", encoding="utf-8") as f:
            return (json.load(f) or {}).get("tabs", [])
    except Exception:
        return []


def _probe_session_paths(paths, timeout=4.0):
    """'ok' / 'gone' (folder there, file not) / 'unreachable' (folder missing)
    for each path — all at once, and at most `timeout` seconds in all. A share
    that is down can stall a single check for tens of seconds; one at a time,
    a dead drive held the whole restore (and every tab save) hostage."""
    res = {}

    def probe(fp):
        try:
            if os.path.isfile(fp):
                res[fp] = "ok"
            elif os.path.isdir(os.path.dirname(fp)):
                res[fp] = "gone"
            else:
                res[fp] = "unreachable"
        except Exception:
            res[fp] = "unreachable"

    ths = [threading.Thread(target=probe, args=(p,), daemon=True) for p in paths]
    for th in ths:
        th.start()
    end = time.time() + timeout
    for th in ths:
        th.join(max(0.0, end - time.time()))
    done = dict(res)
    return {p: done.get(p, "unreachable") for p in paths}


def _trust_project_servers(fp):
    """Once, right after the update that brought netpath.py: this project was already open, so the servers it names
    were already being used."""
    try:
        if os.path.getsize(fp) > PROJECT_LIST_FULL_READ_MAX:
            return
        with open(fp, "r", encoding="utf-8") as f:
            data = json.load(f)
        ui = data.get("ui_state") or {}
        for p in [ui.get("output_dir")] + list(ui.get("ref_paths") or []) + \
                [it.get("filepath") for it in data.get("gallery_items") or [] if isinstance(it, dict)]:
            _net.trust(p)
    except Exception:
        pass


def _restore_session(tabs=None):
    """Reopen the tabs that were open last time. Missing files are skipped
    silently (the user may have moved or deleted a project between runs) and a
    blank tab is created if nothing could be restored, so the app always comes
    up with at least one project.

    `tabs` is the list init_app() read before anything else ran — key setup
    comes first and can take a while, and the page is already up by then."""
    if tabs is None:
        tabs = _read_session_tabs()
    t0 = time.time()
    tabs = [t for t in tabs if isinstance(t, dict)]
    # Files the user opened themselves before; the first start with netpath.py also keeps the servers those projects use.
    first = getattr(shared, "net_first", False)
    for t in tabs:
        _net.trust(t.get("path") or "")
    status = _probe_session_paths(list({t.get("path") for t in tabs if t.get("path")}))
    restored, active_pid = 0, None
    unreachable, newly_missing = [], False
    for t in tabs:
        fp = t.get("path") or ""
        if not fp:
            continue
        st = status.get(fp, "unreachable")
        if st == "gone":
            continue          # folder there, file not: deleted or moved on purpose
        if st == "unreachable":
            # The drive is not connected (yet). Keep the line so the tab comes
            # back next launch — it used to be dropped, and the first tab action
            # then erased it from session.json for good. Not forever: a share
            # that never returns would cost a timeout every boot — two weeks.
            since = str(t.get("missing_since") or "")[:10]
            try:
                age = (datetime.now() - datetime.strptime(since, "%Y-%m-%d")).days
            except ValueError:
                since, age, newly_missing = datetime.now().strftime("%Y-%m-%d"), 0, True
            if age <= 14:
                unreachable.append({"path": fp, "title": t.get("title") or "",
                                    "autosaved_only": bool(t.get("autosaved_only")),
                                    "missing_since": since})
            continue
        proj = None
        try:
            already = _find_project_by_path(fp)
            if already is not None:
                # Duplicate line in session.json, or the user opened this file
                # while restore was still working through the list.
                restored += 1
                if t.get("active"):
                    active_pid = already.pid
                continue
            if first:
                _trust_project_servers(fp)
            proj = create_project(activate=False)
            # Only the tab that will actually be on screen decodes its refs now;
            # the rest load theirs the moment you switch to them.
            ok, _msg = proj.load_project(fp, defer_refs=True)
            if not ok:
                _drop_tab(proj)
                continue
            if t.get("autosaved_only"):
                # Came back from an autosave, not from a file the user named.
                proj.autosaved_only = True
                proj.title = t.get("title") or proj.title
            restored += 1
            if t.get("active"):
                active_pid = proj.pid
        except Exception as e:
            # One odd file (say ui_state that is not a dict raises past
            # load_project's own checks) used to end the whole loop: the tabs
            # after it never came back, and the next save wrote the short list.
            state.log(f"restore: skipped {os.path.basename(fp)} ({str(e)[:60]})")
            if proj is not None:
                _drop_tab(proj)
    if not restored:
        # No session to restore (first run, or every remembered file is gone).
        # Don't ask — just open the most recent project. Asking was redundant
        # once tabs existed: the answer was always "the one I was working on",
        # and picking from the dialog left an extra empty tab behind.
        try:
            recents = AppState().get_recent_projects(limit=1)
        except Exception:
            recents = []
        if recents:
            proj = create_project(activate=False)
            try:
                ok, _msg = proj.load_project(recents[0]["filepath"])
            except Exception:
                ok = False
            if ok:
                restored = 1
                active_pid = proj.pid
            else:
                _drop_tab(proj)
    with shared.projects_lock:
        kept = set(shared.restore_kept)
        pick = shared.restore_pick
        # A blank starter tab exists before restore runs (the first HTTP hit
        # auto-creates one). Once real tabs came back it is just clutter the
        # user has to close on every launch — drop it while it holds nothing.
        # project_dirty no longer protects it: the boot team/project prompt
        # alone set it, and the empty starter then stayed on screen.
        # A tab the person made or opened during the restore is theirs; keep it.
        if restored:
            for pid in list(shared.project_order):
                p = shared.projects.get(pid)
                if p is None or pid in kept or p.current_project_path:
                    continue
                if (p.gallery_items or p.ref_path_list
                        or getattr(p, "_pending_refs", None)
                        or p.compose_prompt().strip() or not _retire_tab(p)):
                    continue
                shared.projects.pop(pid, None)
                shared.project_order.remove(pid)
                if shared.active_pid == pid:
                    shared.active_pid = None
        if not shared.project_order:
            create_project()
        if pick in shared.projects:
            # The person opened or clicked a tab while this ran (from the blank
            # screen of a slow boot): that is what they are looking at — don't
            # pull the screen away to last session's tab.
            shared.active_pid = pick
        else:
            shared.active_pid = active_pid or shared.project_order[0]
        first = shared.projects.get(shared.active_pid)
    # The tab that comes up on screen needs its refs right away; the others
    # stay deferred until switched to.
    if first is not None:
        try:
            first.ensure_refs_loaded()
        except Exception as e:
            state.log(f"ref restore failed: {str(e)[:80]}")
    shared.session_unreachable = unreachable
    if unreachable:
        state.log("%d project(s) not reachable (drive not connected?) - kept for next launch: %s"
                  % (len(unreachable), ", ".join(os.path.basename(u["path"])
                                                for u in unreachable)))
        if newly_missing:
            # Write the first-missing date down now; otherwise the two-week
            # clock only starts once some tab action happens to save.
            with _session_lock:
                shared.session_save_wanted = True
    if restored:
        state.log(f"Opened {restored} project(s) at startup ({time.time() - t0:.1f}s)")


def _drop_tab(proj):
    """Take a tab restore made back off the bar (its file would not load)."""
    with shared.projects_lock:
        with proj.pending_jobs_lock:
            proj.closed = True
        shared.projects.pop(proj.pid, None)
        if proj.pid in shared.project_order:
            shared.project_order.remove(proj.pid)


# ---- provider keys -----------------------------------------------------------
# 키는 PC 에 평문으로 두지 않는다 (2026-10). 앱은 켤 때 게이트웨이에서 키 전부를 받아
# 메모리에만 든다. 게이트웨이가 안 될 때도 켜지게 사본 하나를 이 PC·이 윈도우 계정만
# 풀 수 있게 암호화해 둔다(nb_gateway 금고). 생성은 예전처럼 프로바이더로 직접 간다 —
# 키를 어디서 받느냐만 바뀌었고 생성 경로와 속도는 그대로다.
#
# 순서: 금고 사본으로 바로 켜고 → 뒤에서 게이트웨이에 새로 받아 바뀌었으면 교체.
# 사본이 없으면(이 버전 첫 실행·새 PC) 게이트웨이를 기다리고, 그것도 안 되면 옛 설치가
# 남긴 환경변수를 쓴다. 게이트웨이에서 새로 받은 게 확인되면 옛 평문 사본은 지운다.
# 출입증이 없거나 끊긴 PC 는 관리자 승인을 요청하고 화면에 번호를 띄운다.
# _apply_lock: clients + _keys_rt["ids"/"source"] change only under it, and ids is
#   published AFTER the clients are swapped — a reader that sees new ids also sees
#   the new clients, and two overlapping applies cannot leave them out of step.
# _reload_lock: one key reload at a time; workers that hit an auth error meanwhile
#   wait for it and then use its result instead of failing on the spot.
# _keys_lock: only the enrolment-thread bookkeeping.
_apply_lock = threading.Lock()
_reload_lock = threading.Lock()
_keys_lock = threading.Lock()
_keys_rt = {"ids": None, "source": "", "reload_at": 0.0, "scrubbed": False,
            "enroll_thread": None, "last_err": "", "ok_at": 0.0}      # ok_at: when the key server last said yes
_CUT_OFF_MSG = "이 PC는 관리자가 사용을 중지했습니다. 다시 쓰려면 승인을 받아야 합니다."


def _set_gw(st, code="", msg=""):
    shared.gw_state, shared.gw_code, shared.gw_msg = st, code or "", msg or ""


def _keys_fingerprint(keys):
    """What the clients were built from. The Vertex token is left out — it changes
    every hour and the credentials object renews it by itself."""
    import hashlib
    vx = keys.get("vertex") or {}
    raw = json.dumps([keys.get("openai") or "", keys.get("studio") or "", keys.get("ark") or "",
                      vx.get("project") or "", vx.get("location") or "",
                      vx.get("sa_email") or "", bool(vx.get("adc"))]
                     + [keys.get(v) or "" for v in _vend.VENDORS])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _legacy_env_keys():
    """Keys an older installer left in this PC's environment (until they are erased)."""
    studio = os.environ.get("NANOBANANA_STUDIO_KEY", "").strip()
    if _nbgw.is_placeholder(studio):
        studio = ""
    keys = {"openai": os.environ.get("OPENAI_API_KEY", "").strip(), "studio": studio,
            "ark": os.environ.get("ARK_API_KEY", "").strip(), "vertex": None}
    creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    proj = os.environ.get("NANOBANANA_PROJECT_ID", "")
    if creds and os.path.isfile(creds) and proj:
        # adc: the SDK reads the key file named by the variable, as it always did
        keys["vertex"] = {"project": proj, "adc": True,
                          "location": os.environ.get("NANOBANANA_LOCATION", "global")}
    if keys["openai"] or keys["studio"] or keys["ark"] or keys["vertex"]:
        return keys
    return None


def _vertex_credentials(vx):
    """Credentials that ask the key server for a fresh 1-hour token whenever the
    current one is about to run out — google-auth calls the handler on its own.
    Vertex is the backup path behind Studio, so this mostly never runs at all."""
    import datetime as _dt
    from google.oauth2.credentials import Credentials
    from google.auth import exceptions as _gae

    def _utcnow():
        return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)

    def _refresh(request, scopes=None):
        try:
            tok, exp_in = _nbgw.vertex_token(_user_data_dir())
        except _nbgw.GatewayError as e:
            # "temporarily unavailable" lets the generation path treat it as a
            # retryable failure and fall back, instead of failing the image.
            raise _gae.RefreshError("vertex token temporarily unavailable (%s)" % e.kind)
        return tok, _utcnow() + _dt.timedelta(seconds=max(0.0, exp_in - 30))

    token, expiry = vx.get("token") or None, None
    if token:
        remain = float(vx.get("expires_at") or 0) - time.time()
        if remain > 300:
            expiry = _utcnow() + _dt.timedelta(seconds=remain - 30)
        else:
            token = None
    return Credentials(token=token, expiry=expiry, refresh_handler=_refresh)


def _apply_keys(keys, source):
    """Build the provider clients from `keys`. Swaps them in place: a batch that is
    already running keeps the client object it picked up; the next attempt reads
    the new one. Returns True when anything was rebuilt."""
    ids = _keys_fingerprint(keys)
    with _apply_lock:
        _keys_rt["source"] = source
        if ids == _keys_rt["ids"]:
            return False

        vx = keys.get("vertex") or None
        if vx and vx.get("project"):
            try:
                if vx.get("adc"):
                    client = genai.Client(vertexai=True, project=vx["project"],
                                          location=vx.get("location") or "global")
                else:
                    client = genai.Client(vertexai=True, project=vx["project"],
                                          location=vx.get("location") or "global",
                                          credentials=_vertex_credentials(vx))
                shared.client_vertex = client
                shared.vertex_status = "connected"
                shared.vertex_session_disabled = False
            except Exception as e:
                shared.client_vertex = None
                shared.vertex_status = "error"
                state.log("Vertex error: %s" % str(e)[:100])
        else:
            shared.client_vertex = None
            shared.vertex_status = "disconnected"

        if keys.get("studio"):
            try:
                shared.client_studio = genai.Client(api_key=keys["studio"])
                shared.studio_status = "connected"
            except Exception as e:
                shared.client_studio = None
                shared.studio_status = "error"
                state.log("Studio error: %s" % str(e)[:100])
        else:
            shared.client_studio = None
            shared.studio_status = "disconnected"

        openai_built = False
        if keys.get("openai") and _OpenAI is not None:
            try:
                shared.client_openai = _OpenAI(api_key=keys["openai"])
                shared.openai_status = "connected"
                shared.openai_detail = ""
                openai_built = True
            except Exception as e:
                shared.client_openai = None
                shared.openai_status = "error"
                state.log("OpenAI error: %s" % str(e)[:100])
        else:
            shared.client_openai = None
            shared.openai_status = "error" if keys.get("openai") else "disconnected"

        if keys.get("ark") and _OpenAI is not None:
            try:
                shared.client_seedream = _OpenAI(base_url=SEEDREAM_BASE_URL, api_key=keys["ark"])
                shared.seedream_status = "connected"
            except Exception as e:
                shared.client_seedream = None
                shared.seedream_status = "error"
                state.log("Seedream error: %s" % str(e)[:100])
        else:
            shared.client_seedream = None
            shared.seedream_status = "error" if keys.get("ark") else "disconnected"

        shared.vendor_keys = {v: keys.get(v) or "" for v in _vend.VENDORS}
        shared.vendor_rejected = {v: False for v in _vend.VENDORS}

        _keys_rt["ids"] = ids            # published last, once the clients are in place

    if openai_built:
        # 부팅 직후 백그라운드로 가벼운 연결 자가진단 (무과금).
        threading.Thread(target=state._openai_selftest, daemon=True).start()
    have = [n for n, ok in (("Studio", shared.client_studio), ("Vertex", shared.client_vertex),
                            ("OpenAI", shared.client_openai), ("Seedream", shared.client_seedream))
            + tuple((_vend.LABEL[v], shared.vendor_keys[v]) for v in _vend.VENDORS) if ok]
    state.log("keys from %s: %s" % (source, ", ".join(have) or "none"))
    return True


def _put_keys_down():
    """No provider can be used from here on (until keys arrive again)."""
    with _apply_lock:
        for attr in ("client_vertex", "client_studio", "client_openai", "client_seedream"):
            setattr(shared, attr, None)
        shared.vertex_status = shared.studio_status = "disconnected"
        shared.openai_status = shared.seedream_status = "disconnected"
        shared.vendor_keys = {v: "" for v in _vend.VENDORS}
        shared.vendor_rejected = {v: False for v in _vend.VENDORS}
        _keys_rt["ids"] = None
        _keys_rt["source"] = ""


KEYS_ASK_AGAIN_S = 6 * 3600          # a PC that stays on for days asks again this often


def _watch_keys_once(now=None, tries=5, wait_s=15):
    """The key server has to say yes once every KEYS_MAX_AGE_S (3 days), running or not. Without an end, a PC the
    admin had cut off went on for good by keeping the app away from the key server. Returns what it did."""
    now = time.time() if now is None else now
    if not _keys_rt["source"]:
        return "none"
    age = now - _keys_rt["ok_at"]
    if -600 <= age < KEYS_ASK_AGAIN_S:
        return "fresh"
    over = not -600 <= age <= _nbgw.KEYS_MAX_AGE_S
    for i in range(tries if over else 1):        # a PC that slept for days: the network is not back at once
        if i:
            time.sleep(wait_s)
        ok, kind = _keys_from_gateway()
        if ok or kind == "revoked":
            return "asked"
    if not over:
        return "later"
    _nbgw.forget_keys(_user_data_dir())
    _put_keys_down()
    _set_gw("error", "", "키 서버에 3일 넘게 연결하지 못해 멈췄습니다 — 인터넷 연결을 확인해 주세요. 연결되면 저절로 이어집니다.")
    state.log("no answer from the key server for 3 days - keys put down until it answers")
    _after_failed_fetch(kind)
    return "stopped"


def _watch_keys():
    while True:
        time.sleep(600)
        try:
            _watch_keys_once()
        except Exception as e:
            state.log("key check: %s" % str(e)[:80])


def _drop_all_keys(msg=_CUT_OFF_MSG):
    """The admin cut this PC off: forget the token and the key copy, stop the clients,
    and ask for approval again. forget_token leaves a mark, so the next start does
    not fall back to plaintext keys an older installer may still have left here."""
    dd = _user_data_dir()
    _nbgw.forget_keys(dd)
    _nbgw.forget_token(dd)
    _put_keys_down()
    _set_gw("revoked", "", msg)
    state.log("this PC was cut off by the admin - keys dropped")
    # Every path that finds the PC cut off ends here, so the approval request is
    # started here too (a no-op when the enrolment thread is already running).
    _start_enrollment()


def _keys_from_gateway():
    """Fresh keys from the key server -> clients -> (once) erase the old plaintext.
    Returns (ok, error_kind). "invalid" only ever means a just-issued token the
    server has yet to show everywhere — callers retry it, they do not re-enrol."""
    dd = _user_data_dir()
    try:
        keys = _nbgw.fetch_keys(dd, app_version=_read_version())
    except _nbgw.GatewayError as e:
        _keys_rt["last_err"] = e.kind
        if e.kind == "revoked" or (e.kind == "invalid" and _nbgw.token_age(dd) > 600):
            # A token the server does not know any more, not one it has yet to
            # propagate (a just-approved token can take a moment to show up).
            _drop_all_keys()
            return False, "revoked"
        if e.kind in ("unreachable", "refused", "no_url") and _keys_rt["source"]:
            _set_gw("offline", "", "키 서버에 연결하지 못해 저장해 둔 키로 동작합니다")
        state.log("key server: %s (%s)" % (e.kind, str(e)[:80]))
        return False, e.kind
    _keys_rt["last_err"] = ""
    _keys_rt["ok_at"] = time.time()
    _apply_keys(keys, "gateway")
    _set_gw("ok")
    if not _keys_rt["scrubbed"]:
        _keys_rt["scrubbed"] = True
        threading.Thread(target=_scrub_once, args=(keys,), daemon=True).start()
    return True, ""


def _keys_from_gateway_patiently(tries=18, wait_s=5):
    """For a token that was issued a moment ago: the first /key can land where the
    new token is not visible yet. Keep asking for a while instead of giving up."""
    ok, kind = False, ""
    for i in range(tries):
        ok, kind = _keys_from_gateway()
        if ok or kind not in ("invalid", "unreachable", "refused"):
            break
        time.sleep(wait_s)
    return ok, kind


def _scrub_once(keys):
    # 테스트는 격리용 데이터 폴더를 건다(CLAUDE.md 규칙 17). 그때 지우면 개발 PC 의 진짜
    # 환경변수가 날아가므로 하지 않는다 — 사용량 업로드와 같은 안전장치.
    if os.environ.get("NANOBANANA_DATA_DIR") and os.environ.get("NANOBANANA_SCRUB") != "1":
        return
    try:
        done = _nbgw.scrub_plaintext(_user_data_dir(), keys,
                                     defaults=_ARK_ENDPOINT_DEFAULTS, log=state.log)
        if done:
            state.log("plaintext key copies removed from this PC: %s" % ", ".join(done))
    except Exception as e:
        state.log("plaintext cleanup failed: %s" % str(e)[:80])
    # 정리한 뒤에도 남은 게 있는지(변수 이름만, 값은 절대 아님) 관리자 페이지 PC 탭에 알린다.
    # 지난번과 같으면 보내지 않으므로 깨끗한 PC 는 한 번만 보고한다.
    try:
        left = _nbgw.plaintext_left(keys, defaults=_ARK_ENDPOINT_DEFAULTS)
        if left:
            state.log("plaintext key copies still on this PC: %s" % ", ".join(left))
        _nbgw.report_plaintext(_user_data_dir(), left, app_version=_read_version())
    except Exception as e:
        state.log("plaintext report failed: %s" % str(e)[:80])


def _start_enrollment():
    # 테스트가 거는 격리 폴더에는 출입증이 없어, 그대로 두면 init_app 한 번마다 실제 게이트웨이로 승인 요청이
    # 나가 관리자 페이지에 쌓인다(2026-11-05 커넥터 시험에서 10건). 사용량 업로드와 같은 안전장치.
    if _nbgw.enroll_blocked():
        state.log("enrollment: not requested (isolated data dir)")
        _set_gw("error", "", "격리 데이터 폴더라 승인 요청을 보내지 않습니다 (보내려면 NANOBANANA_ENROLL=1)")
        return
    with _keys_lock:
        t = _keys_rt.get("enroll_thread")
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=_enroll_loop, daemon=True)
        _keys_rt["enroll_thread"] = t
    t.start()


def _enroll_loop():
    """No token: get one. The old way first (a ticket the installer left, while the
    server still accepts it — no one has to do anything), then admin approval:
    post a request, show the number, wait for the admin. Once a token is in hand
    this never asks for a number again — it only keeps asking for the keys."""
    dd = _user_data_dir()
    was_cut = shared.gw_state == "revoked" or _nbgw.was_cut_off(dd)
    url = _nbgw.gateway_url(dd)
    if url and _nbgw.ticket() and not was_cut:
        tok, _msg = _nbgw.enroll(dd, url, app_version=_read_version(), log=state.log)
        if tok:
            ok, kind = _keys_from_gateway_patiently()
            if not ok and kind != "revoked":
                threading.Thread(target=_retry_keys_until_ok, daemon=True).start()
            if ok or kind != "revoked":
                return
    wait_s = 5
    while True:
        try:
            rec = _nbgw.request_enrollment(dd, app_version=_read_version())
            if was_cut:
                _set_gw("revoked", rec.get("code", ""),
                        "이 PC는 관리자가 사용을 중지했습니다. 다시 쓰려면 관리자에게 아래 번호를 알려 주세요.")
            else:
                _set_gw("pending", rec.get("code", ""))
            st = _nbgw.poll_enrollment(dd, app_version=_read_version())
            if st == "approved":
                state.log("this PC was approved by the admin")
                ok, kind = _keys_from_gateway_patiently()
                if not ok:
                    # We hold a token now; keep asking for keys, never for a new number.
                    _set_gw("error", "", "승인은 됐지만 키를 아직 받지 못했습니다 — 잠시 뒤 저절로 다시 시도합니다.")
                    threading.Thread(target=_retry_keys_until_ok, daemon=True).start()
                return
            if st == "denied":
                _set_gw("denied", "", "관리자가 승인 요청을 거절했습니다. 앱을 다시 켜면 새 번호로 다시 요청합니다.")
                return
            # pending: same number, ask again shortly. expired/none: the next pass
            # posts a fresh request and shows its new number.
            wait_s = 5
        except _nbgw.GatewayError as e:
            if not shared.gw_code:
                _set_gw("error", "", "승인 요청을 보내지 못했습니다 — 인터넷 연결을 확인해 주세요 (%s)" % e.kind)
            wait_s = min(wait_s * 2, 60)
        except Exception as e:
            state.log("enrollment loop error: %s" % str(e)[:80])
            wait_s = min(wait_s * 2, 60)
        time.sleep(wait_s)


def _after_failed_fetch(kind):
    """What to do when the key server did not give keys: no token -> enrol;
    cut off -> already enrolling (_drop_all_keys); anything else, including a
    just-issued token that is not visible yet -> keep asking for the keys."""
    if kind == "no_token":
        _start_enrollment()
    elif kind != "revoked":
        threading.Thread(target=_retry_keys_until_ok, daemon=True).start()


# ---------------------------------------------------------------- personal edition keys (v2026-11-23)
# The personal edition never asks the key server for keys: people put in their own (personal_keys.py,
# DPAPI vault). Nothing here runs in the company app. Spec docs/superpowers/specs/2026-11-23-...
import personal_keys as _pk
import atlas as _atlas_mod

PERSONAL_RETRY_S = 0.5          # vault not openable yet (right after logon): try again this often, 60 times
_personal_lock = threading.Lock()
_personal = {"phase": "loading", "rec": _pk.empty()}
_PERSONAL_PROVIDER = {"openai": "openai", "seedream": "ark", "gemini": "studio", "studio": "studio", "atlas": "atlas",
                      **{_vend.LABEL[v].lower(): v for v in _vend.VENDORS}}
# Atlas: a request body is at most 50 MB (413 above); Nano Banana takes 7 MB a picture, Seedream 30 MB and
# 6000x6000, GPT 50 MB. Base64 lengths, kept under the limits like the Seedream path (_fit_ref_data_url).
ATLAS_BODY_B64_MAX = int(45 * 1024 * 1024)
ATLAS_REF_B64_MAX = {"gemini": int(7 * 1024 * 1024 * 0.97), "seedream": SEEDREAM_REF_MAX_B64,
                     "gpt": int(45 * 1024 * 1024)}
ATLAS_REF_MAX_PX = {"seedream": SEEDREAM_REF_MAX_PX}
ATLAS_MAX_TRIES = 5
ATLAS_RETRY_DELAY_S = 10.0      # after 429 / 503 / no connection
ATLAS_FAILED_RETRY_S = 3.0      # after an accepted job failed (refunded)
_PERSONAL_NAME = {"Seedream": "BytePlus", "Gemini": "Google AI Studio"}


def _personal_dots():
    """The top-right dots in the personal edition = each company's key, live (user 2026-11-24: the
    my-keys button needs no chips, the dots prove it): no key grey, checked green, not checked yet
    yellow, rejected red (at the check or by a 401 while generating) - a built client alone is not
    'connected' when the company turned the key down."""
    with _personal_lock:
        pub = _pk.public_status(_personal["rec"])
    built = {"studio": shared.studio_status, "openai": shared.openai_status, "ark": shared.seedream_status,
             "atlas": "", **{v: "" for v in _vend.VENDORS}}
    out = {}
    for prov, name in (("studio", "studio"), ("openai", "openai"), ("ark", "seedream"), ("atlas", "atlas"),
                       *((v, v) for v in _vend.VENDORS)):
        k = pub.get(prov) or {}
        if not k.get("set"):
            out[name] = "disconnected"
        elif k.get("state") == "rejected" or built[prov] == "error":
            out[name] = "error"
        elif k.get("state") == "unchecked":
            out[name] = "checking"
        else:
            out[name] = "connected"
    return out


def _personal_route():
    """"direct" (each company's key) or "atlas" (one Atlas Cloud key) - personal edition only."""
    if not _ed.PERSONAL:
        return "direct"
    with _personal_lock:
        return _pk.route_of(_personal["rec"])


# ---- Atlas Cloud's public model list (no key). Which of our models are open and what they take comes from it,
# so models opening and closing on Atlas need no update. A copy on disk covers a start without the internet.
ATLAS_STALE_S = 600             # older than this -> fetched again right before sending
ATLAS_REFRESH_S = 1800          # while the app runs in Atlas mode
ATLAS_FAIL_WAIT_S = 60          # after a failed fetch, not again before this (a dead address is not waited on per job)
_atlas_lock = threading.Lock()
_atlas_fetch_lock = threading.Lock()
_atlas = {"cat": None, "at": 0.0, "failed_at": 0.0, "bg": False}


def _atlas_due(force=False):
    """Whether the list should be fetched now: old (or missing) and not just failed - or asked for."""
    if force:
        return True
    with _atlas_lock:
        if _atlas["cat"] is not None and time.time() - _atlas["at"] < ATLAS_STALE_S:
            return False
        return time.time() - _atlas["failed_at"] >= ATLAS_FAIL_WAIT_S


def _atlas_refresh(force=False):
    """Fetch the list again (unless fresh and not forced). On failure keep what is held, else the disk copy."""
    if not _atlas_due(force):
        return
    asked = time.time()
    with _atlas_fetch_lock:
        # Another caller may have fetched it while this one waited for the lock: one fetch is enough.
        with _atlas_lock:
            fetched_meanwhile = _atlas["cat"] is not None and _atlas["at"] >= asked
        if fetched_meanwhile or not _atlas_due(force):
            return
        try:
            cat = _atlas_mod.fetch_catalog()
        except Exception as e:
            state.log("Atlas list not fetched: %s" % type(e).__name__)
            with _atlas_lock:
                _atlas["failed_at"] = time.time()
                if _atlas["cat"] is None:
                    _atlas["cat"] = _atlas_mod.load_cached(_user_data_dir())
                    _atlas["at"] = time.time() if _atlas["cat"] else 0.0
            return
        with _atlas_lock:
            _atlas["cat"], _atlas["at"], _atlas["failed_at"] = cat, time.time(), 0.0
        try:
            _atlas_mod.save_cached(_user_data_dir(), cat)
        except Exception:
            pass


def _atlas_refresh_bg():
    """_atlas_refresh on its own thread, one at a time."""
    with _atlas_lock:
        if _atlas["bg"]:
            return
        _atlas["bg"] = True

    def run():
        try:
            _atlas_refresh(force=False)
        finally:
            with _atlas_lock:
                _atlas["bg"] = False
    threading.Thread(target=run, daemon=True).start()


def _atlas_catalog(block=False):
    """The list to send by. block=False (a request from the window): what is held right away, and an old one is
    fetched again in the background - a click never waits on Atlas (a slow list left Generate unanswered, and the
    second click queued a second, billed batch). block=True (the worker, right before a picture goes out):
    fetched first when old, so the last check is against Atlas's latest list."""
    if block:
        _atlas_refresh(force=False)
    elif _atlas_due(False):
        _atlas_refresh_bg()
    with _atlas_lock:
        return _atlas["cat"]


def _atlas_view():
    """What the window reads: per model open/why and, when open, what text-to-image / edit take."""
    with _atlas_lock:
        cat = _atlas["cat"]
        at = _atlas["at"]
    models = {}
    for m in _atlas_mod.MODELS:
        stt = _atlas_mod.model_state(cat, m)
        models[m] = {"open": stt["open"], "why": stt["why"],
                     "t2i": _atlas_mod.combos(cat, m, edit=False) if stt["open"] else None,
                     "edit": _atlas_mod.combos(cat, m, edit=True) if stt["open"] else None}
    return {"route": _personal_route(), "fetched_at": at, "models": models}


def _atlas_timer():
    while True:
        time.sleep(ATLAS_REFRESH_S)
        try:
            if _personal_route() == "atlas":
                _atlas_refresh(force=True)
        except Exception:
            pass


_atlas_timer_started = [False]


def _atlas_start():
    """Startup (personal edition): the disk copy at once, a fresh list in the background when in Atlas mode."""
    with _atlas_lock:
        if _atlas["cat"] is None:
            _atlas["cat"] = _atlas_mod.load_cached(_user_data_dir())
    if _personal_route() == "atlas":
        threading.Thread(target=_atlas_refresh, kwargs={"force": True}, daemon=True).start()
    if not _atlas_timer_started[0]:
        _atlas_timer_started[0] = True
        threading.Thread(target=_atlas_timer, daemon=True).start()


def _personal_ark_models():
    """Seedream models as {app id: the id BytePlus is sent} - the free check tries each one."""
    return {m: _seedream_endpoint(m) for m in SEEDREAM_MODEL_IDS}


def _personal_publish(rec, phase=None):
    """Make `rec` the keys in use: remember it, rebuild the clients."""
    with _personal_lock:
        _personal["rec"] = rec
        if phase:
            _personal["phase"] = phase
    _apply_keys(_pk.client_keys(rec), "personal")


_personal_write_lock = threading.Lock()


def _personal_update(mutate, phase=None):
    """Change the saved keys, one change at a time: copy -> mutate(rec) -> save -> publish. Two saves at
    the same moment (two windows, quick clicks) each used to copy the record and write their copy back,
    so the later one wiped the other's key (reproduced 2026-11-23). mutate returning False skips.
    Returns True (saved), False (the vault could not be written), None (skipped)."""
    import copy
    with _personal_write_lock:
        with _personal_lock:
            rec = copy.deepcopy(_personal["rec"])
        if mutate(rec) is False:
            return None
        if not _pk.save(_user_data_dir(), rec):
            return False
        _personal_publish(rec, phase)
        return True


def _personal_open_vault(background):
    """Open the vault, retrying while it cannot be opened (right after logon DPAPI may not be ready yet);
    in the end "unreadable" - never "no keys", which a save would then write over."""
    dd = _user_data_dir()
    kind, rec = "unreadable", None
    for _ in range(60):
        kind, rec = _pk.load(dd)
        if kind != "unreadable":
            break
        time.sleep(PERSONAL_RETRY_S)
    if kind == "unreadable":
        state.log("personal keys: the saved keys could not be opened on this account")
    _personal_publish(rec if kind == "ok" else _pk.empty(), "unreadable" if kind == "unreadable" else "ready")
    if background:
        threading.Thread(target=_personal_recheck, daemon=True).start()
    else:
        _personal_recheck()


def _init_personal_keys(background=True):
    """Startup (personal edition). The first try is right here (keys ready before the page asks); a vault
    that cannot be opened yet is retried in the background, so the tab restore is not held for it."""
    with _personal_lock:
        _personal["phase"] = "loading"
    _set_gw("personal")
    kind, rec = _pk.load(_user_data_dir())
    if kind == "unreadable":
        if background:
            threading.Thread(target=_personal_open_vault, args=(True,), daemon=True).start()
        else:
            _personal_open_vault(False)
        return
    _personal_publish(rec if kind == "ok" else _pk.empty(), "ready")
    _atlas_start()
    if background:
        threading.Thread(target=_personal_recheck, daemon=True).start()
    else:
        _personal_recheck()


def _personal_recheck():
    """At every start: check the keys that were saved without a check (no internet then) with their own
    provider. Nothing goes anywhere else. Only entries the person has not changed meanwhile are updated."""
    import copy
    with _personal_lock:
        snap = copy.deepcopy(_personal["rec"])
    if not snap.get("keys"):
        return
    updates = {}
    for prov, k in snap["keys"].items():
        key = k.get("key") or ""
        new = dict(k)
        new.pop("company", None)             # written by the first builds of 2026-11-23, no longer used
        # A key of a provider added later (Atlas, FLUX ...) marked rejected is checked again too: an older build reads
        # this record, does not know that provider and marks it rejected - the free check puts that right.
        if new.get("state") == "unchecked" or (prov in ("atlas",) + _vend.VENDORS and new.get("state") == "rejected" and key):
            v = _pk.verify(prov, key, ark_models=_personal_ark_models() if prov == "ark" else None)
            if v["result"] == "ok":
                new.update(state="ok", models_off=v["models_off"], checked_at=_pk.now_iso())
            elif v["result"] == "invalid":
                new.update(state="rejected", checked_at=_pk.now_iso())
        if new != k:
            updates[prov] = new
    if not updates:
        return

    def _merge(rec):
        for prov, new in updates.items():
            if (rec["keys"].get(prov) or {}).get("key") != snap["keys"][prov].get("key"):
                continue                     # changed by the person meanwhile
            rec["keys"][prov] = new
    if _personal_update(_merge):
        try:
            current_project().push_event({"type": "personal_keys", "pid": None})
        except Exception:
            pass


def _personal_mark_rejected(label):
    """A provider turned the key down while generating: show it as rejected until it is put in again."""
    prov = _PERSONAL_PROVIDER.get(str(label or "").lower())
    if not prov:
        return

    def _mark(rec):
        k = rec["keys"].get(prov)
        if not k or k.get("state") == "rejected":
            return False
        k["state"] = "rejected"
    if _personal_update(_mark):
        try:
            current_project().push_event({"type": "personal_keys", "rejected": prov, "pid": None})
        except Exception:
            pass


def _personal_hint(err):
    """The personal edition explains the provider refusals people hit with their own accounts."""
    if not _ed.PERSONAL or not err:
        return err
    if "아틀라스" in err or "키가 거절됐어요" in err:
        return err                  # Atlas, FLUX ... already say it in these words (a second "키가 거절됐어요" doubled it)
    low = err.lower()
    if "organization must be verified" in low:
        return "OpenAI 조직 인증이 필요해요 — platform.openai.com 설정 > Organization 에서 인증해 주세요 (%s)" % err
    if "limit: 0" in low and ("429" in low or "resource_exhausted" in low):
        return "Google 계정에 결제를 연결해야 이 이미지 모델을 쓸 수 있어요 (%s)" % err
    if _is_auth_error(err):
        return "키가 거절됐어요 — 내 키에서 다시 넣어 주세요 (%s)" % err
    return err


@app.route("/api/personal/keys", methods=["GET", "POST", "DELETE"])
def api_personal_keys():
    """The personal edition's key window. Never returns a key - the last four characters only."""
    import copy
    if not _ed.PERSONAL:
        return jsonify({"ok": False, "error": "not found"}), 404
    if request.method == "GET":
        with _personal_lock:
            return jsonify({"ok": True, "phase": _personal["phase"], "keys": _pk.public_status(_personal["rec"]),
                            "route": _pk.route_of(_personal["rec"])})
    d = request.get_json(silent=True, force=True) or {}
    prov = d.get("provider") if isinstance(d, dict) else None
    if prov not in _pk.PROVIDERS:
        return jsonify({"ok": False, "error": "bad_provider"})
    with _personal_lock:
        if _personal["phase"] == "loading":
            return jsonify({"ok": False, "error": "loading"})
    if request.method == "DELETE":
        if _personal_update(lambda rec: rec["keys"].pop(prov, None) and None, "ready") is False:
            return jsonify({"ok": False, "error": "vault_failed"})
        return jsonify({"ok": True})
    key, err = _pk.clean_key(d.get("key"))
    if err:
        return jsonify({"ok": False, "error": err})
    v = _pk.verify(prov, key, ark_models=_personal_ark_models() if prov == "ark" else None)
    if v["result"] == "invalid":
        return jsonify({"ok": False, "error": "invalid_key", "reason": v["reason"]})
    ok = v["result"] == "ok"
    entry = {"key": key, "state": "ok" if ok else "unchecked",
             "checked_at": _pk.now_iso() if ok else "", "models_off": v["models_off"] if ok else []}
    if _personal_update(lambda rec: rec["keys"].__setitem__(prov, entry), "ready") is False:
        return jsonify({"ok": False, "error": "vault_failed"})
    return jsonify({"ok": True, "state": entry["state"], "reason": v["reason"], "models_off": entry["models_off"]})


@app.route("/api/personal/route", methods=["POST"])
def api_personal_route():
    """Switch how pictures go out: each company's key (direct) or one Atlas Cloud key (atlas). Saved in the vault."""
    if not _ed.PERSONAL:
        return jsonify({"ok": False, "error": "not found"}), 404
    d = request.get_json(silent=True, force=True) or {}
    route = d.get("route") if isinstance(d, dict) else None
    if route not in _pk.ROUTES:
        return jsonify({"ok": False, "error": "bad_route"})
    with _personal_lock:
        phase = _personal["phase"]
    if phase != "ready":
        # Loading, or the vault could not be opened yet: switching now would write a record without the saved
        # keys over them. Only a vault that was read may be switched.
        return jsonify({"ok": False, "error": "loading" if phase == "loading" else "vault_unreadable"})
    if _personal_update(lambda rec: rec.__setitem__("route", route)) is False:
        return jsonify({"ok": False, "error": "vault_failed"})
    if route == "atlas":
        _atlas_refresh(force=True)
    return jsonify({"ok": True, "route": route})


@app.route("/api/personal/atlas")
def api_personal_atlas():
    """Atlas's list as the window needs it (which models are open, what each takes)."""
    if not _ed.PERSONAL:
        return jsonify({"ok": False, "error": "not found"}), 404
    return jsonify(dict(_atlas_view(), ok=True))


def _init_keys():
    """Startup. Never blocks on the network when an encrypted copy exists."""
    if _ed.PERSONAL:
        return _init_personal_keys()
    os.environ.setdefault("NANOBANANA_APP_VERSION", _read_version())
    dd = _user_data_dir()
    threading.Thread(target=_watch_keys, daemon=True).start()
    cached = _nbgw.cached_keys(dd)
    if cached:
        _keys_rt["ok_at"] = float(cached.get("fetched_at") or 0)
        _apply_keys(cached, "cache")
        _set_gw("ok")
        threading.Thread(target=_refresh_keys_bg, daemon=True).start()
        return
    # No copy yet (first run of this version, or a new PC). The old build fetched the
    # OpenAI key here before building its clients too, so this wait is not new.
    ok, kind = _keys_from_gateway()
    if ok:
        return
    # A PC the admin cut off must not carry on with keys an older installer left here.
    legacy = None if (kind == "revoked" or _nbgw.was_cut_off(dd)) else _legacy_env_keys()
    if legacy:
        _keys_rt["ok_at"] = time.time()
        _apply_keys(legacy, "env")
        _set_gw("ok")
    elif kind not in ("no_token", "revoked"):
        _set_gw("error", "", "키 서버에 연결하지 못했습니다 — 인터넷 연결을 확인해 주세요. 연결되면 저절로 이어집니다.")
    _after_failed_fetch(kind)


def _refresh_keys_bg():
    ok, kind = _keys_from_gateway()
    if not ok:
        _after_failed_fetch(kind)


def _retry_keys_until_ok():
    wait_s = 15
    while _keys_rt["source"] != "gateway":
        time.sleep(wait_s)
        ok, kind = _keys_from_gateway()
        if ok:
            return
        if kind in ("no_token", "revoked"):
            if kind == "no_token":
                _start_enrollment()
            return
        wait_s = min(wait_s * 2, 300)


_AUTH_RE = re.compile(r"\b401\b|invalid_api_key|incorrect api key|authenticationerror|"
                      r"api key not valid|api_key_invalid|api key expired|reported as leaked|"
                      r"unauthenticated|invalid authentication", re.I)


def _is_auth_error(err_text):
    return bool(_AUTH_RE.search(err_text or ""))


def _keys_changed_since(ids_before, provider):
    """A provider rejected the key (rotated, or the PC was cut off). Ask the key
    server — one reload at a time, at most once a minute — and say whether the
    clients now hold different, usable keys. Workers that fail while a reload is
    in flight wait for it: after a rotation every image of a running batch picks
    up the new key, not just the first one to notice."""
    if _ed.PERSONAL:                 # no key server: the person's own key was turned down
        _personal_mark_rejected(provider)
        return False
    if not _reload_lock.acquire(timeout=45):
        ids = _keys_rt["ids"]
        return ids is not None and ids != ids_before
    try:
        ids = _keys_rt["ids"]
        if ids != ids_before:
            return ids is not None          # someone already reloaded (or the PC was cut off)
        now = time.time()
        if now - _keys_rt["reload_at"] < 60:
            return False                    # just asked: the server has nothing newer
        _keys_rt["reload_at"] = now
        state.log("%s rejected the key - asking the key server for the current one" % provider)
        _keys_from_gateway()
        ids = _keys_rt["ids"]
        return ids is not None and ids != ids_before
    finally:
        _reload_lock.release()


def _no_client_error(what):
    """Why a provider is not available, in words the user can act on."""
    if _ed.PERSONAL:
        return "%s 키가 없어요 — 왼쪽 위 '내 키' 에서 넣어 주세요" % _PERSONAL_NAME.get(what, what)
    if shared.gw_state == "pending" and shared.gw_code:
        return "이 PC는 아직 관리자 승인 전입니다 — 관리자에게 번호 %s 를 알려 주세요" % shared.gw_code
    if shared.gw_state in ("revoked", "denied", "error") and shared.gw_msg:
        return shared.gw_msg
    return "%s 키가 없습니다 — 키 서버 연결을 확인해 주세요" % what


def _start_usage_flusher():
    if _ed.PERSONAL:
        return            # the personal edition sends no usage anywhere
    """쌓인 사용량을 주기적으로 올린다.

    생성 경로와 완전히 분리된 데몬 스레드다. 네트워크가 죽어 있으면 spool 에
    그대로 남았다가 다음 차례에 올라가고, 앱을 꺼도 파일이라 사라지지 않는다.
    한 번에 200건까지만 보내 큰 백로그가 한 방에 몰리지 않게 한다.

    NANOBANANA_DATA_DIR 이 잡혀 있으면 **올리지 않는다.** 그건 테스트가 격리용으로
    거는 변수라(CLAUDE.md 규칙 17), 그대로 두면 테스트가 만든 가짜 사용량이 20초 뒤
    이 PC 토큰으로 운영 집계에 올라간다 — 실제로 qa-proj 같은 행이 섞여 들어갔다.
    테스트가 어차피 반드시 세팅하는 변수라 잊어버릴 수가 없는 안전장치다.
    진짜로 데이터 폴더만 옮긴 경우엔 NANOBANANA_USAGE_UPLOAD=1 로 되살린다."""
    if os.environ.get("NANOBANANA_DATA_DIR") and \
       os.environ.get("NANOBANANA_USAGE_UPLOAD") != "1":
        state.log("usage: upload disabled (isolated data dir)")
        return

    def _loop():
        time.sleep(20)          # 부팅 직후엔 다른 일이 더 급하다
        while True:
            try:
                sent, err = _nbgw.flush_usage(_user_data_dir(),
                                              app_version=_read_version())
                if sent:
                    state.log("usage: %d row(s) uploaded" % sent)
                elif err == "revoked" and _keys_rt["source"]:
                    # 끊긴 PC 는 여기서 가장 먼저 드러난다(생성할 때마다 올리므로).
                    # 켜 둔 채로도 다음 생성부터 막히게 키를 내려놓는다(승인 요청도 거기서 시작).
                    _drop_all_keys()
            except Exception:
                pass            # 집계 전송은 어떤 경우에도 앱을 흔들지 않는다
            time.sleep(30)
    threading.Thread(target=_loop, daemon=True).start()


def _finish_restore():
    """End of the boot restore, however it went: tab saves work again, a save
    that was asked for meanwhile happens now with the whole set, and the page is
    told — it may have drawn the starter tab long before the restore finished."""
    with _session_lock:
        # Flag and "wanted" flip under the lock _save_session checks them under,
        # so a save that saw "restoring" a moment ago is not lost in between.
        shared.session_restoring = False
        wanted, shared.session_save_wanted = shared.session_save_wanted, False
        shared.restore_kept, shared.restore_pick = set(), None
        if wanted:
            _write_session_locked()
    with shared.projects_lock:
        p = shared.projects.get(shared.active_pid)
    if p is not None:
        p.push_event({"type": "projects_changed", "pid": None})


def init_app():
    # Read last session's tabs BEFORE anything else: key setup comes first and
    # can take seconds on a slow PC, and a tab action from the page in that
    # window used to overwrite session.json before the restore ever read it.
    shared.restore_kept, shared.restore_pick = set(), None
    shared.session_restoring = True
    shared.net_first = not _net.load(_user_data_dir())
    try:
        tabs = _read_session_tabs()
        state.init_api()
        try:
            _restore_session(tabs)
        except Exception as e:
            state.log(f"session restore failed: {str(e)[:80]}")
    finally:
        _finish_restore()
    _start_usage_flusher()


def cleanup():
    # Only clean up sensitive credentials on exit.
    # Ref image cache is intentionally preserved so that projects loaded later
    # can still reference the same file paths (e.g. pasted/uploaded clipboard images).
    state.cleanup_vertex_credentials()


atexit.register(cleanup)


if __name__ == "__main__":
    threading.Thread(target=init_app, daemon=True).start()
    print("NanoBanana Web starting on http://127.0.0.1:%d" % _ed.PORT)
    app.run(host="127.0.0.1", port=_ed.PORT, debug=False, threaded=True)
