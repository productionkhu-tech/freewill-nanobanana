# -*- coding: utf-8 -*-
"""Nano Banana 3 (gemini-nano-banana-3, 2026-12). What changed against Nano Banana 2.1, from the docs
(aistudio.google.com/docs/models/gemini-nano-banana-3) and free checks (countTokens parses every field,
2026-12-09):
  - 1K / 2K / 4K and 8K (no 512). The window starts it at 4K, 8K is picked by hand (user, 12/09).
  - native transparency: generationConfig.imageConfig.background AUTO | TRANSPARENT | OPAQUE
    (AI Studio v1beta and Vertex v1/v1beta1 both know it; google-genai 2.8 does not -> extra_body).
  - an opaque picture comes back as JPEG unless asked: generationConfig.responseFormat.image.mimeType
    IMAGE_PNG. imageConfig.outputMimeType / imageOutputOptions are refused by AI Studio ("Cannot find field").
  - thinking minimal / medium (API default) / high - the app sends high, like 2.1.
  - the same 14 ratios as 2.1, up to 14 references.
Image search grounding is left out on purpose (user, 12/09).
usage: python tests/t_nb3.py   (no network, no money: a stand-in HTTP transport answers)"""
import base64
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "personal"))
from _h import check, done, isolate  # noqa: E402

P = isolate("company")
import httpx  # noqa: E402
from google import genai  # noqa: E402
from google.genai import types  # noqa: E402
from PIL import Image  # noqa: E402

import app as A  # noqa: E402

A._init_keys = lambda: None
A.init_app()
A.shared.session_restoring = False
NB3, NB21, PRO = "gemini-nano-banana-3", "gemini-nano-banana-2.1", "gemini-3-pro-image"

# ---------------------------------------------------------------- 1. the server's tables
check("NB3 is a known model", NB3 in A._ALL_MODEL_IDS)
check("NB3 tiers 1K/2K/4K/8K (no 512)", A._GEMINI_IMAGE_SIZES.get(NB3) == {"1K", "2K", "4K", "8K"},
      A._GEMINI_IMAGE_SIZES.get(NB3))
check("8K is a resolution the model settings may keep", "8K" in A._RES_TOKENS)
mp = A._sanitize_model_prefs({"default_res": {NB3: "8K"}})
check("model settings keep 'NB3 starts at 8K'", mp["default_res"].get(NB3) == "8K", mp)
check("NB3 takes the extended ratios (1:8, 8:1, 1:4, 4:1)",
      all(A._gemini_aspect_ok(NB3, a) for a in ("1:8", "8:1", "1:4", "4:1", "21:9", "4:5")))
check("NB3 refuses a GPT-only ratio", not A._gemini_aspect_ok(NB3, "9:21"))
st = A.current_project()
tc = st.get_default_thinking_config(NB3)
check("NB3 thinks at high (like 2.1)", tc is not None and str(tc.thinking_level).upper().endswith("HIGH"), tc)
for _m in A._GEMINI_IMAGE_SIZES:
    if _m not in (PRO, "gemini-2.5-flash-image"):      # these two have no level to pick
        _t = st.get_default_thinking_config(_m)
        check("%s thinks at high, not the API's lower default" % _m, _t is not None and str(_t.thinking_level).upper().endswith("HIGH"), _t)
check("Pro still sends no thinking config", st.get_default_thinking_config(PRO) is None)
check("NB3 takes the transparent box; 2.1 does not",
      NB3 in A.BG_TRANSPARENT_MODEL_IDS and NB21 not in A.BG_TRANSPARENT_MODEL_IDS)
check("NB3 takes 14 references", st.get_ref_limit(NB3) == 14)
check("NB3 files are named like the other Gemini models", A._model_file_prefix(NB3) == "nano")


# ---------------------------------------------------------------- 2. the size block
def cfg(model, aspect, res, bg=False):
    return A._gen_img_cfg(model, aspect, res, "", 0, 0, bg, [])


c = cfg(NB3, "16:9", "8K")
check("NB3 16:9 8K, box off -> background auto", c == {"aspect_ratio": "16:9", "image_size": "8K", "background": "auto"}, c)
c = cfg(NB3, "1:1", "1K", bg=True)
check("NB3 box on -> background transparent", c.get("background") == "transparent" and c.get("image_size") == "1K", c)
c = cfg(NB3, "auto", "4K")
check("NB3 auto ratio -> no aspect sent, 4K kept", "aspect_ratio" not in c and c.get("image_size") == "4K", c)
c = cfg(NB3, "16:9", "512px")
check("NB3 512 (not offered) -> size left out, not a 400", "image_size" not in c, c)
c = cfg(NB21, "16:9", "4K", bg=True)
check("2.1 unchanged: no background even with the box on", c == {"aspect_ratio": "16:9", "image_size": "4K"}, c)


# ---------------------------------------------------------------- 3. what goes over the wire
def png_b64(mode, size=(64, 36)):
    im = Image.new(mode, size, (200, 30, 30, 0) if mode == "RGBA" else (200, 30, 30))
    if mode == "RGBA":
        for x in range(size[0] // 2):
            for y in range(size[1]):
                im.putpixel((x, y), (200, 30, 30, 255))
    b = io.BytesIO()
    im.save(b, format="PNG")
    return base64.b64encode(b.getvalue()).decode("ascii")


class Wire:
    """A stand-in for AI Studio / Vertex: records the request, answers with one picture."""

    def __init__(self, parts):
        self.reqs = []
        self.parts = parts

    def __call__(self, request):
        body = json.loads(request.content or b"{}")
        self.reqs.append((str(request.url), body))
        out = {"candidates": [{"content": {"role": "model", "parts": self.parts}, "finishReason": "STOP"}],
               "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 1120, "totalTokenCount": 1130,
                                 "candidatesTokensDetails": [{"modality": "IMAGE", "tokenCount": 1120}]}}
        return httpx.Response(200, json=out)


def studio(w):
    return genai.Client(api_key="test-key", http_options=types.HttpOptions(
        client_args={"transport": httpx.MockTransport(w)}))


def vertex(w):
    from google.oauth2.credentials import Credentials
    return genai.Client(vertexai=True, project="p-test", location="global", credentials=Credentials(token="t"),
                        http_options=types.HttpOptions(client_args={"transport": httpx.MockTransport(w)}))


def run(model, img_cfg, parts, provider="studio"):
    w = Wire(parts)
    p = A.current_project()
    A.shared.client_studio = studio(w) if provider == "studio" else None
    A.shared.client_vertex = vertex(w) if provider == "vertex" else None
    job = {"index": 0, "total": 1, "seed": 7, "preferred_provider": provider}
    r = p.generate_one_image(job, "a red apple", [], model, img_cfg, ["IMAGE"])
    return r, (w.reqs[0] if w.reqs else ("", {}))


def gen_cfg(body):
    return body.get("generationConfig") or {}


def think(g):
    """google-genai 2.8 writes thinking_level in snake_case; the API takes either spelling."""
    t = g.get("thinkingConfig") or {}
    return t.get("thinkingLevel") or t.get("thinking_level")


alpha = [{"inlineData": {"mimeType": "image/png", "data": png_b64("RGBA")}}]
opaque = [{"inlineData": {"mimeType": "image/png", "data": png_b64("RGB")}}]

r, (url, body) = run(NB3, cfg(NB3, "16:9", "8K", bg=True), alpha)
g = gen_cfg(body)
check("wire: NB3 goes to its own model id", "models/gemini-nano-banana-3:generateContent" in url, url)
check("wire: imageConfig = ratio + 8K + TRANSPARENT",
      g.get("imageConfig") == {"aspectRatio": "16:9", "imageSize": "8K", "background": "TRANSPARENT"}, g.get("imageConfig"))
check("wire: PNG asked for (responseFormat.image.mimeType)",
      g.get("responseFormat") == {"image": {"mimeType": "IMAGE_PNG"}}, g.get("responseFormat"))
check("wire: thinking HIGH", think(g) == "HIGH", g.get("thinkingConfig"))
flat = json.dumps(body)
check("wire: no field AI Studio refuses (outputMimeType / imageOutputOptions)",
      "outputMimeType" not in flat and "imageOutputOptions" not in flat and "output_mime_type" not in flat)
check("wire: one generationConfig, no snake_case twin", "generation_config" not in body and "image_config" not in flat)
check("NB3 cut-out: generated, alpha kept", r.get("status") == "success" and r["image"].mode in ("RGBA", "LA"),
      (r.get("status"), r.get("error"), getattr(r.get("image"), "mode", None)))
check("NB3 cut-out: says it came back transparent (gallery checkerboard)", r.get("background") == "transparent",
      r.get("background"))
check("NB3: usage counted", (r.get("usage") or {}).get("out_tokens") == 1120 and (r.get("usage") or {}).get("images") == 1,
      r.get("usage"))

r, (url, body) = run(NB3, cfg(NB3, "1:1", "1K"), opaque)
g = gen_cfg(body)
check("wire: box off -> background AUTO (the model decides, said out loud)",
      (g.get("imageConfig") or {}).get("background") == "AUTO", g.get("imageConfig"))
check("wire: box off still asks PNG (no JPEG by default)", g.get("responseFormat") == {"image": {"mimeType": "IMAGE_PNG"}})
check("NB3 opaque answer -> background opaque", r.get("status") == "success" and r.get("background") == "opaque",
      (r.get("status"), r.get("background")))

r, (url, body) = run(NB3, cfg(NB3, "auto", "2K"), opaque)
g = gen_cfg(body)
check("wire: auto ratio sends no aspectRatio, keeps the extras",
      g.get("imageConfig") == {"imageSize": "2K", "background": "AUTO"} and "responseFormat" in g, g)

r, (url, body) = run(NB3, cfg(NB3, "16:9", "4K", bg=True), alpha, provider="vertex")
g = gen_cfg(body)
check("wire (Vertex): same background + PNG fields", "aiplatform" in url
      and (g.get("imageConfig") or {}).get("background") == "TRANSPARENT"
      and g.get("responseFormat") == {"image": {"mimeType": "IMAGE_PNG"}}, (url[:60], g))
check("Vertex: generated", r.get("status") == "success", r.get("error"))

r, (url, body) = run(NB21, cfg(NB21, "16:9", "4K"), opaque)
g = gen_cfg(body)
check("2.1 wire unchanged: no background, no responseFormat, thinking HIGH",
      "background" not in json.dumps(g) and "responseFormat" not in g
      and think(g) == "HIGH", g)
check("2.1 answer has no background claim (gallery keeps its old rule)", not r.get("background"), r.get("background"))
r, (url, body) = run(PRO, cfg(PRO, "16:9", "4K"), opaque)
g = gen_cfg(body)
check("Pro wire unchanged: no thinking, no responseFormat, no background",
      "thinkingConfig" not in g and "responseFormat" not in g and "background" not in json.dumps(g), g)

# a thought picture (sent only when thoughts are asked for) is never taken for the answer
thought_then_real = [{"inlineData": {"mimeType": "image/png", "data": png_b64("RGB", (8, 8))}, "thought": True},
                     {"inlineData": {"mimeType": "image/png", "data": png_b64("RGB", (64, 36))}}]
r, _ = run(NB3, cfg(NB3, "16:9", "1K"), thought_then_real)
check("a thought picture is skipped, the real one kept", r.get("status") == "success" and r["image"].size == (64, 36),
      getattr(r.get("image"), "size", None))

# ---------------------------------------------------------------- 4. agents (MCP)
check("agent: NB3 8K accepted", A._agent_settings_problem(NB3, "16:9", "8K", "") is None,
      A._agent_settings_problem(NB3, "16:9", "8K", ""))
pr = A._agent_settings_problem(NB3, "16:9", "512px", "")
check("agent: NB3 512 refused with the allowed list",
      pr and pr.get("error") == "bad_resolution" and pr.get("allowed") == ["1K", "2K", "4K", "8K"], pr)
check("agent: resolution left out -> 4K (the window's start, not 8K)", A._agent_default_resolution(NB3) == "4K",
      A._agent_default_resolution(NB3))
check("agent: Pro still defaults to 4K", A._agent_default_resolution(PRO) == "4K")

# ---------------------------------------------------------------- 5. the window (static/app.js)
JS = os.path.join(os.path.dirname(A.__file__), "static", "app.js")
js = open(JS, encoding="utf-8").read()
spec = js[js.index('"gemini-nano-banana-3": {'):]
spec = spec[:spec.index("},")]
check("app.js: NB3 spec 1K/2K/4K/8K", 'resolutions: ["1K","2K","4K","8K"]' in spec, spec[:300])
check("app.js: NB3 starts at 4K", 'startResolution: "4K"' in spec)
check("app.js: NB3 shows the transparent box", "showBackground: true" in spec)
check("app.js: NB3 refLimit 14 (connector reads it)", "refLimit: 14" in spec)
check("app.js: NB3 extended ratios", '"1:8"' in spec and '"8:1"' in spec)
sota = re.search(r"const SOTA_MODELS = \[([^\]]*)\]", js).group(1)
check("app.js: Google's star is on NB3, not on 3 Pro (user 2026-12-25)",
      '"gemini-nano-banana-3"' in sota and '"gemini-3-pro-image"' not in sota and sota.count('"') == 14, sota)
order = re.search(r"const _MODEL_MENU_ORDER = \[([^\]]*)\]", js, re.S).group(1)
check("app.js: NB3 is first in the Google group, 3 Pro right below", re.findall(r'"([^"]+)"', order)[:2] == [NB3, PRO],
      order[:120])
check("app.js: gallery / mini name", '"gemini-nano-banana-3": "Nano Banana 3"' in js)
check("mini window reads the same name", A._mini_model_name(NB3) == "Nano Banana 3", A._mini_model_name(NB3))
check("app.js: 8K ranks above 4K", re.search(r'_RES_RANK = \{[^}]*"8K": 4', js) is not None)


# ---------------------------------------------------------------- 6. the default model (user 2026-12-25)
tab = A.create_project()
check("a new tab starts on NB3, 16:9 4K, not transparent",
      (tab.model, tab.aspect, tab.resolution, tab.openai_bg_transparent) == (NB3, "16:9", "4K", False), tab.model)
tab.model, tab.resolution, tab.openai_bg_transparent = NB21, "1K", True
r = A.app.test_client().post("/api/project/new", headers={"X-NB-Token": A.CSRF_TOKEN}).get_json()
check("New project: NB3 4K, transparent off again",
      r.get("ok") and (tab.model, tab.resolution, tab.openai_bg_transparent) == (NB3, "4K", False), (r, tab.model, tab.resolution))
check("app.js says the same default", 'const DEFAULT_MODEL = "%s"' % A.DEFAULT_MODEL in js and A.DEFAULT_MODEL == NB3)
check("a retired model in an old file still becomes 3 Pro", A._live_model_name("reve-create") == PRO)

# the start rule itself, run in node: app.js evaluated with a stand-in page
node = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const stub = new Proxy(function () {}, { get: (t, k) => k === Symbol.toPrimitive ? (() => '') : stub,
  apply: () => stub, construct: () => stub });
global.window = stub; global.document = stub; global.localStorage = stub; global.navigator = stub;
global.location = stub; global.fetch = () => new Promise(() => {}); global.setInterval = () => 0;
global.setTimeout = () => 0; global.requestAnimationFrame = () => 0;
global.ResizeObserver = global.IntersectionObserver = global.MutationObserver = function () { return stub; };
global.matchMedia = () => stub;
global.addEventListener = () => {}; global.Image = function () {}; global.performance = { now: () => 0 };
let out;
try {
  (0, eval)(src + `
  ;out = {
    start: preferredResolution("gemini-nano-banana-3"),
    best: bestResolution(getModelSpec("gemini-nano-banana-3")),
    pro: preferredResolution("gemini-3-pro-image"),
    sd55: preferredResolution("seedream-5-5-261028"),
  };
  _modelPrefs.default_res = { "gemini-nano-banana-3": "8K" };
  out.pref8k = preferredResolution("gemini-nano-banana-3");
  _modelPrefs.default_res = {}; _modelPrefs.keep_panel = true; _panelWant.resolution = null;
  out.keepNoWant = preferredResolution("gemini-nano-banana-3");
  _panelWant.resolution = "4K";
  out.keepFrom4k = preferredResolution("gemini-nano-banana-3");
  out.keepLoaded512 = preferredResolution("gemini-nano-banana-3", "512px");
  out.near8k = _nearestByRank(["1K","2K","4K"], "8K", _RES_RANK);
  `);
} catch (e) { out = { error: String(e && e.stack || e).slice(0, 400) }; }
console.log(JSON.stringify(out));
"""
res = subprocess.run(["node", "-e", node, JS], capture_output=True, text=True, encoding="utf-8", timeout=60)
try:
    o = json.loads((res.stdout or "").strip().splitlines()[-1])
except Exception:
    o = {"error": (res.stderr or res.stdout or "")[-400:]}
check("window: switching to NB3 starts at 4K", o.get("start") == "4K", o)
check("window: NB3's top tier is still 8K", o.get("best") == "8K", o)
check("window: Pro / Seedream 5.5 start where they did (4K)", o.get("pro") == "4K" and o.get("sd55") == "4K", o)
check("window: a chosen 'start at 8K' wins", o.get("pref8k") == "8K", o)
check("window: switch off, nothing chosen -> 4K, not 8K", o.get("keepNoWant") == "4K", o)
check("window: switch off keeps the panel's 4K", o.get("keepFrom4k") == "4K", o)
check("window: switch off, a loaded 512px lands on the nearest (1K) as before", o.get("keepLoaded512") == "1K", o)
check("window: 8K carried to a 4K model lands on 4K", o.get("near8k") == "4K", o)
done()
