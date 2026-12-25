# -*- coding: utf-8 -*-
"""Atlas Cloud: our panel values -> the request body each Atlas model takes, and the check against its schema.
"What is shown is what is sent": a value Atlas does not take is refused, never swapped for another.
Fixtures = Atlas's real public schemas (2026-12-09). No network, no key, no money.
usage: python tests/personal/t_atlas_translate.py"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _h import check, done, isolate  # noqa: E402

P = isolate("personal")
import atlas  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "atlas")
models = {}
for it in json.load(open(os.path.join(FIX, "models.json"), encoding="utf-8"))["data"]:
    doc = json.load(open(os.path.join(FIX, "schemas", it["model"].replace("/", "__") + ".json"), encoding="utf-8"))
    models[it["model"]] = atlas._fields(doc)
cat = {"fetched_at": 0, "models": models}


def refused(name, fn, field):
    try:
        fn()
    except atlas.Refused as e:
        return check(name, e.field == field and "아틀라스가 이 값을 받지 않아요" in str(e), (e.field, str(e)))
    except Exception as e:
        return check(name, False, "raised %r" % e)
    return check(name, False, "not refused")


t = atlas.translate(cat, "seedream-5-5-261028", aspect="16:9", resolution="4K", has_refs=True, bg_transparent=True)
check("seedream 5.5 edit 4K transparent", t["atlas_model"] == "bytedance/seedream-v5.5/edit" and t["body"]["size"] == "3840*2160"
      and t["body"]["background"] == "transparent" and t["body"]["output_format"] == "png" and t["ref_field"] == "reference_images", t)
t = atlas.translate(cat, "seedream-5-5-261028", aspect="16:9", resolution="2K")
check("seedream 5.5 box off -> background auto said out loud (like direct)", t["body"]["background"] == "auto"
      and t["atlas_model"] == "bytedance/seedream-v5.5/text-to-image", t["body"])
t = atlas.translate(cat, "seedream-5-5-261028", aspect="auto", resolution="2K", has_refs=True, ref_size=(900, 1600))
check("seedream auto + 9:16 ref -> 2K 9:16 preset", t["body"]["size"] == "1584*2816", t["body"])
t = atlas.translate(cat, "seedream-5-5-261028", aspect="auto", resolution="2K")
check("seedream auto, no ref -> 1:1", t["body"]["size"] == "2048*2048", t["body"])
t = atlas.translate(cat, "seedream-5-0-pro-260628", aspect="4:3", resolution="1.5K", has_refs=True)
check("seedream 5.0 pro edit: refs in `images`, no background sent", t["ref_field"] == "images" and "background" not in t["body"]
      and t["body"]["size"] == "1776*1328", t)
t = atlas.translate(cat, "gemini-nano-banana-2.1", aspect="16:9", resolution="4K")
check("NB 2.1 t2i", t["body"] == {"aspect_ratio": "16:9", "resolution": "4k", "thinking_level": "high"}
      and t["atlas_model"] == "google/nano-banana-2.1/text-to-image" and t["size"] == "4K", t)
t = atlas.translate(cat, "gemini-3.1-flash-lite-image", aspect="16:9", resolution="1K")
check("NB2 Lite: Atlas's list has high, and high is sent", "high" in (models["google/nano-banana-2-lite/text-to-image"]["fields"]["thinking_level"]["enum"] or []) and t["body"].get("thinking_level") == "high", t["body"])
t = atlas.translate(cat, "gemini-3-pro-image", aspect="16:9", resolution="2K", has_refs=True)
check("nano banana pro edit: png asked, refs in `images`, no thinking", t["body"].get("output_format") == "png"
      and t["ref_field"] == "images" and "thinking_level" not in t["body"], t)
t = atlas.translate(cat, "gpt-image-2.6-sunburst", aspect="16:9", resolution="4K", quality="max", complexity="high", has_refs=True)
check("gpt 2.6 edit", t["atlas_model"] == "openai/gpt-image-2.6-sunburst/edit" and t["body"]["size"] == "3840x2160"
      and t["body"]["quality"] == "max" and t["body"]["complexity"] == "high" and t["body"]["moderation"] == "low"
      and t["body"]["n"] == 1 and t["ref_field"] == "images" and "background" not in t["body"], t["body"])
t = atlas.translate(cat, "gpt-image-2.6-flare", aspect="1:1", resolution="1K", quality="low", bg_transparent=True)
check("gpt 2.6 transparent", t["body"]["background"] == "transparent" and t["body"]["size"] == "1024x1024", t["body"])
t = atlas.translate(cat, "gpt-image-2.6-flare", aspect="1:1", resolution="1K", quality="low", output_format="svg")
check("gpt 2.6 svg", t["body"]["output_format"] == "svg", t["body"])
t = atlas.translate(cat, "gpt-image-2.5-flare", aspect="auto", resolution="2K", quality="high")
check("gpt auto ratio -> size auto", t["body"]["size"] == "auto", t["body"])

refused("gpt 1K 16:9 is not on Atlas -> refused, not substituted",
        lambda: atlas.translate(cat, "gpt-image-2.6-sunburst", aspect="16:9", resolution="1K", quality="low"), "size")
refused("nano banana pro: auto ratio refused", lambda: atlas.translate(cat, "gemini-3-pro-image", aspect="auto", resolution="2K"), "aspect_ratio")
refused("gif refused", lambda: atlas.translate(cat, "gpt-image-2.6-flare", aspect="1:1", resolution="1K", output_format="gif"), "output_format")
refused("custom refused", lambda: atlas.translate(cat, "gpt-image-2", aspect="custom", resolution="1K", quality="low"), "size")
refused("closed model refused", lambda: atlas.translate(cat, "gemini-nano-banana-3", aspect="1:1", resolution="1K"), "model")
refused("gpt 2: transparency not on Atlas -> refused", lambda: atlas.translate(
    cat, "gpt-image-2", aspect="1:1", resolution="1K", quality="low", bg_transparent=True), "background")
refused("gpt 2: quality max not on Atlas", lambda: atlas.translate(cat, "gpt-image-2", aspect="1:1", resolution="1K", quality="max"), "quality")
refused("svg with references (edit has no svg)", lambda: atlas.translate(
    cat, "gpt-image-2.6-flare", aspect="1:1", resolution="2K", output_format="svg", has_refs=True), "output_format")
refused("seedream 5.0 flash has no 1K", lambda: atlas.translate(cat, "seedream-5-0-flash-260915", aspect="1:1", resolution="1K"), "size")
refused("check: unknown field", lambda: atlas.check(cat, "google/nano-banana-2.1/edit", {
    "model": "google/nano-banana-2.1/edit", "prompt": "x", "reference_images": ["a"], "bogus": 1}), "bogus")
refused("check: 15 refs on NB 2.1", lambda: atlas.check(cat, "google/nano-banana-2.1/edit", {
    "model": "google/nano-banana-2.1/edit", "prompt": "x", "reference_images": ["a"] * 15}), "reference_images")
refused("check: required refs missing on an edit model", lambda: atlas.check(cat, "openai/gpt-image-2/edit", {
    "model": "openai/gpt-image-2/edit", "prompt": "x"}), "images")
check("check passes a good body", atlas.check(cat, "bytedance/seedream-v5.5/edit", {
    "model": "bytedance/seedream-v5.5/edit", "prompt": "x", "reference_images": ["a", "b"], "size": "2048*2048",
    "output_format": "png", "background": "auto"}) is None)
check("prompt mention -> image N for seedream/gemini, kept for gpt",
      atlas.prompt_for("seedream", "[Image 2] cat") == "image 2 cat" and atlas.prompt_for("gemini", "[image 1]x") == "image 1x"
      and atlas.prompt_for("gpt", "[Image 2] cat") == "[Image 2] cat")
done()
