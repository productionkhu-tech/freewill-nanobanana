# -*- coding: utf-8 -*-
"""Personal edition + Atlas Cloud, the window: in Atlas mode the panel offers only what Atlas takes for the model
(direct spec ∩ Atlas's list, the ratio menu per resolution, text-to-image vs edit by references), locked models say
why, a value Atlas does not take moves to the nearest and the chosen one is remembered (and comes back in direct
mode / where it fits), Load setup and saved tabs keep the app's values. Direct mode and the company edition: the
specs are MODEL_SPECS exactly. app.js runs in node on a small stand-in page; the Atlas list is the server's own
answer built from the real 2026-12-09 schemas. No money.
usage: python tests/personal/t_atlas_ui.py"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _h import FakeHTTP, REPO, check, done, isolate  # noqa: E402

P = isolate("personal")
FIX = os.path.join(HERE, "fixtures", "atlas")
JS = os.path.join(REPO, "static", "app.js")

fake = FakeHTTP({})
LIST = json.load(open(os.path.join(FIX, "models.json"), encoding="utf-8"))
for it in LIST["data"]:
    name = it["model"].replace("/", "__") + ".json"
    it["schema"] = fake.base + "/schemas/" + name
    fake.routes[("GET", "/schemas/" + name)] = (lambda b: (lambda req: (200, b)))(
        json.load(open(os.path.join(FIX, "schemas", name), encoding="utf-8")))
fake.routes[("GET", "/api/v1/models")] = lambda req: (200, LIST)
os.environ["NANOBANANA_TEST_ATLAS_BASE"] = fake.base

import app as A  # noqa: E402
import personal_keys as PK  # noqa: E402

A._init_keys = lambda: None
A.init_app()
A.shared.session_restoring = False
PK.save(A._user_data_dir(), {"v": 1, "route": "atlas", "keys": {}})
A._init_personal_keys(background=False)
A._atlas_refresh(force=True)
VIEW = A._atlas_view()

# ---------------------------------------------------------------- the window, in node
STAGE = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const ATLAS = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const EDITION = process.argv[3];
const stub = new Proxy(function () {}, { get: (t, k) => k === Symbol.toPrimitive ? (() => '') : stub,
  apply: () => stub, construct: () => stub });
const els = {};
class El {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase(); this.children = []; this.style = {}; this.dataset = {};
    this._v = ''; this._sel = null; this.className = ''; this._text = ''; this.title = ''; this.hidden = false;
    this.disabled = false; this.checked = false; this.parentNode = null; this.handlers = {}; this.id = '';
    const self = this;
    this.classList = {
      add: (...c) => { c.forEach(x => { if (!self.classList.contains(x)) self.className = (self.className + ' ' + x).trim(); }); },
      remove: (...c) => { self.className = self.className.split(/\s+/).filter(x => !c.includes(x)).join(' '); },
      toggle: (c, on) => { const has = self.classList.contains(c); const want = on === undefined ? !has : !!on;
        if (want && !has) self.classList.add(c); if (!want && has) self.classList.remove(c); return want; },
      contains: c => self.className.split(/\s+/).includes(c),
    };
  }
  _all() { const out = []; const walk = e => e.children.forEach(c => { if (c.tagName === 'OPTION') out.push(c); else walk(c); }); walk(this); return out; }
  get options() { return this._all(); }
  get value() {
    if (this.tagName !== 'SELECT') return this._v;
    const all = this._all();
    if (this._sel && all.includes(this._sel)) return this._sel._v;
    return all.length ? all[0]._v : '';
  }
  set value(v) {
    if (this.tagName !== 'SELECT') { this._v = String(v); return; }
    this._sel = this._all().find(o => o._v === String(v)) || null;
  }
  set innerHTML(v) { this.children = []; this._sel = null; }
  get innerHTML() { return ''; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); if (v === '') { this.children = []; this._sel = null; } }
  appendChild(c) { if (c && typeof c === 'object' && c instanceof El) { c.parentNode = this; this.children.push(c); } return c; }
  append(...cs) { cs.forEach(c => this.appendChild(c)); }
  insertBefore(c, ref) { c.parentNode = this; const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c); return c; }
  remove() { if (this.parentNode) this.parentNode.children = this.parentNode.children.filter(x => x !== this); }
  get nextElementSibling() { const p = this.parentNode; if (!p) return null; return p.children[p.children.indexOf(this) + 1] || null; }
  addEventListener(ev, fn) { (this.handlers[ev] = this.handlers[ev] || []).push(fn); }
  fire(ev) { (this.handlers[ev] || []).forEach(fn => fn({ target: this })); if (this['on' + ev]) this['on' + ev]({ target: this }); }
}
const wrap = e => new Proxy(e, { get: (t, k) => (k in t) ? t[k] : (typeof k === 'symbol' ? undefined : stub),
  set: (t, k, v, recv) => { t[k] = v; if (k === 'id' && v) els[v] = recv; return true; } });
// ids the page itself makes (personal edition): found only once made, like a real page
const MADE_BY_PAGE = new Set(['atlasDot', 'myKeysRoute']);
const byId = id => {
  if (MADE_BY_PAGE.has(id)) return els[id] || null;
  if (!els[id]) {
    const tag = /Select$/.test(id) ? 'select' : /^custom[WH]$/.test(id) ? 'input' : 'div';
    const e = new El(tag); e.id = id; if (tag === 'input') e._v = '1024';
    els[id] = wrap(e);
  }
  return els[id];
};
const document = {
  getElementById: id => byId(id),
  createElement: tag => wrap(new El(tag)),
  createTextNode: t => wrap(new El('#text')),
  querySelector: s => s.includes('nb-edition') ? { content: EDITION } : s === '.api-status' ? byId('__apiStatus') : stub,
  querySelectorAll: () => [],
  addEventListener: () => {}, body: wrap(new El('body')),
};
global.document = document;
global.window = stub; global.localStorage = stub; global.navigator = stub;
global.location = stub; global.fetch = () => new Promise(() => {}); global.setInterval = () => 0;
global.setTimeout = () => 0; global.requestAnimationFrame = () => 0;
global.ResizeObserver = global.IntersectionObserver = global.MutationObserver = function () { return stub; };
global.matchMedia = () => stub;
global.addEventListener = () => {}; global.Image = function () {}; global.performance = { now: () => 0 };
// the format menu as in index.html
const fmt = byId('outputFormatSelect');
['png', 'gif', 'svg'].forEach(v => { const o = document.createElement('option'); o.value = v; fmt.appendChild(o); });
let out;
try {
  (0, eval)(src + "\n;" + fs.readFileSync(process.argv[4], 'utf8'));
} catch (e) { out = { error: String(e && e.stack || e).slice(0, 600) }; }
if (out) console.log(JSON.stringify(out));
"""

CASES = r"""
const toasts = [];
showToast = (m) => { toasts.push(m); };
const R = {};
const $ = id => document.getElementById(id);
const opts = id => [...$(id).options].filter(o => !o.hidden).map(o => o.value);
const KEYS = { studio: { set: true, tail: "aaaa", state: "ok", models_off: [] }, openai: { set: true, tail: "bbbb", state: "ok", models_off: [] },
  ark: { set: true, tail: "cccc", state: "ok", models_off: [] }, atlas: { set: true, tail: "0003", state: "ok", models_off: [] } };
_myKeys = { ok: true, phase: "ready", route: "atlas", keys: JSON.parse(JSON.stringify(KEYS)) };
function show(model, res, aspect, format) {
  _routeWant = {};                              // a fresh tab with these values
  rebuildModelSelect(model);
  $("modelSelect").value = model;
  applyModelSpec(model, { resolution: res, aspect, count: "1", quality: "", complexity: "high", output_format: format || "png" });
  return { res: $("resolutionSelect").value, aspect: $("aspectSelect").value, fmt: $("outputFormatSelect").value };
}
function toggle(route) { _route = route; _atlas = route === "atlas" ? ATLAS : _atlas; _reapplyPanel(); }

if (EDITION === "company") {
  _atlas = ATLAS; _route = "atlas";            // even with the values set, the company page never uses them
  R.same = Object.keys(MODEL_SPECS).every(m => getModelSpec(m) === MODEL_SPECS[m]);
  R.shown = show("gpt-image-2.6-sunburst", "1K", "16:9", "gif");
  R.atlasDot = $("__apiStatus").children.some(c => c.id === "atlasDot");
  applyEditionUI();
  R.atlasDotAfter = $("__apiStatus").children.some(c => c.id === "atlasDot");
  R.lock = _modelLock("gemini-nano-banana-3");
  R.def = [DEFAULT_MODEL, defaultModel()];

  // the default model: Reset Setup from an 8K / transparent NB3 panel, and from another model
  show("gemini-nano-banana-3", "8K", "1:1");
  $("bgTransparentChk").checked = true;
  resetSetup();
  R.reset_nb3 = { model: $("modelSelect").value, res: $("resolutionSelect").value, bg: $("bgTransparentChk").checked };
  show("seedream-5-5-261028", "2K", "16:9");
  resetSetup();
  R.reset_sd = { model: $("modelSelect").value, res: $("resolutionSelect").value };
  { const was = _modelPrefs.keep_panel; _modelPrefs.keep_panel = true;
    show("gemini-nano-banana-3", "8K", "1:1"); resetSetup();
    R.reset_keep = $("resolutionSelect").value; _modelPrefs.keep_panel = was; }
} else {
  applyEditionUI();
  R.atlasDotMade = $("__apiStatus").children.some(c => c.id === "atlasDot");
  // direct mode: the specs are MODEL_SPECS themselves
  _atlas = ATLAS; _route = "direct";
  R.direct_same = Object.keys(MODEL_SPECS).every(m => getModelSpec(m) === MODEL_SPECS[m] && getModelSpec(m, "1K") === MODEL_SPECS[m]);
  R.direct_lock_nb3 = _modelLock("gemini-nano-banana-3");
  R.def_direct = defaultModel();

  // the default model: Reset Setup from an 8K / transparent NB3 panel, and from another model
  show("gemini-nano-banana-3", "8K", "1:1");
  $("bgTransparentChk").checked = true;
  resetSetup();
  R.reset_nb3 = { model: $("modelSelect").value, res: $("resolutionSelect").value, bg: $("bgTransparentChk").checked };
  show("seedream-5-5-261028", "2K", "16:9");
  resetSetup();
  R.reset_sd = { model: $("modelSelect").value, res: $("resolutionSelect").value };
  { const was = _modelPrefs.keep_panel; _modelPrefs.keep_panel = true;
    show("gemini-nano-banana-3", "8K", "1:1"); resetSetup();
    R.reset_keep = $("resolutionSelect").value; _modelPrefs.keep_panel = was; }
  // an empty tab on the default model moves to one Atlas has; a tab with something in it stays, locked
  const onNb3 = () => { _route = "direct"; show("gemini-nano-banana-3", "4K", "16:9"); _route = "atlas"; };
  const moved = () => { _blankTabToOpenModel(); return $("modelSelect").value; };
  R.def_atlas = (_route = "atlas", defaultModel());
  onNb3(); R.blank = moved();
  onNb3(); $("fixedPrompt").value = "a cat"; R.blank_prompt = moved(); $("fixedPrompt").value = "";
  onNb3(); allGalleryPaths = ["x.png"]; R.blank_gallery = moved(); allGalleryPaths = [];
  onNb3(); refCount = 1; R.blank_ref = moved(); refCount = 0;
  onNb3(); _localTabOps = 1; R.blank_switching = moved(); _localTabOps = 0;
  onNb3(); resetSetup(); R.reset_atlas = $("modelSelect").value;
  _route = "direct"; show("gemini-nano-banana-3", "4K", "16:9"); R.blank_direct = moved();
  _route = "atlas"; _atlas = { ...ATLAS, models: { ...ATLAS.models, "gemini-nano-banana-3": { open: true } } };
  R.def_atlas_opened = defaultModel();
  _atlas = ATLAS; _routeWant = {};
  const g = getModelSpec("gpt-image-2.6-sunburst");
  R.gpt_res = g.resolutions;
  R.gpt_aspects_1K = getModelSpec("gpt-image-2.6-sunburst", "1K").aspects;
  R.gpt_aspects_4K = getModelSpec("gpt-image-2.6-sunburst", "4K").aspects;
  R.gpt_formats = g.formats;
  R.gpt2_qualities = getModelSpec("gpt-image-2").qualities;
  R.pro_aspects = getModelSpec("gemini-3-pro-image", "2K").aspects;
  R.nb21_aspects = getModelSpec("gemini-nano-banana-2.1", "2K").aspects;
  R.pro_bg = !!getModelSpec("gemini-3-pro-image").showBackground;
  R.sd55_bg = !!getModelSpec("seedream-5-5-261028").showBackground;
  R.sd50pro_1k = getModelSpec("seedream-5-0-pro-260628", "1K").aspects;
  R.sd_custom = getModelSpec("seedream-5-5-261028", "2K").aspects.includes("custom");
  R.lock_nb3 = _modelLock("gemini-nano-banana-3");
  R.lock_open = _modelLock("gpt-image-2");
  _myKeys.keys.atlas = { set: false, tail: "", state: "", models_off: [] };
  R.lock_nokey = _modelLock("gpt-image-2");
  _myKeys.keys = JSON.parse(JSON.stringify(KEYS));
  refCount = 0;
  R.flare_1k_11_t2i = getModelSpec("gpt-image-2.6-flare", "1K").aspects.includes("1:1");
  R.flare_svg_t2i = (getModelSpec("gpt-image-2.6-flare").formats || []).includes("svg");
  refCount = 1;
  R.flare_1k_11_edit = getModelSpec("gpt-image-2.6-flare", "1K").aspects.includes("1:1");
  R.pro_refs = getModelSpec("gemini-3-pro-image").refLimit;
  refCount = 0;

  // the switch: 4K 16:9 GPT stays as it is
  _route = "direct"; _routeWant = {};
  show("gpt-image-2.6-sunburst", "4K", "16:9");
  toggle("atlas");
  R.after_toggle_4k = { res: $("resolutionSelect").value, aspect: $("aspectSelect").value, want: { ..._routeWant } };
  // 1K 16:9 -> the nearest ratio Atlas has at 1K (3:2), 16:9 remembered, said once
  toggle("direct");
  show("gpt-image-2.6-sunburst", "1K", "16:9");
  toasts.length = 0; _routeSaveQueued = false;
  toggle("atlas");
  R.after_toggle = { res: $("resolutionSelect").value, aspect: $("aspectSelect").value };
  R.want = { ..._routeWant };
  R.toast = toasts.slice();
  R.save_queued = _routeSaveQueued;
  R.aspect_menu = opts("aspectSelect");
  toasts.length = 0;
  _reapplyPanel();
  R.toast_again = toasts.length;
  // back to direct: 16:9 comes back, nothing remembered
  toggle("direct");
  R.after_back = { res: $("resolutionSelect").value, aspect: $("aspectSelect").value };
  R.want_after_back = { ..._routeWant };
  // another resolution that has 16:9 brings it back
  toggle("atlas");
  $("resolutionSelect").value = "2K"; $("resolutionSelect").fire("change");
  R.res_change = { res: $("resolutionSelect").value, aspect: $("aspectSelect").value, want: { ..._routeWant } };
  // ... and back to 1K: 16:9 is gone again (the person picked 16:9 at 2K)
  $("resolutionSelect").value = "1K"; $("resolutionSelect").fire("change");
  R.res_back_1k = { aspect: $("aspectSelect").value, want: { ..._routeWant } };
  // a ratio picked by hand: nothing to bring back
  $("aspectSelect").value = "1:1"; $("aspectSelect").fire("change");
  R.want_after_manual = { ..._routeWant };
  toggle("direct");
  R.manual_then_direct = $("aspectSelect").value;
  // GIF: not offered on Atlas -> PNG shown, GIF remembered, GIF hidden in the menu
  show("gpt-image-2.6-flare", "1K", "1:1", "gif");
  toggle("atlas");
  R.gif = { fmt: $("outputFormatSelect").value, want: _routeWant.output_format, menu: opts("outputFormatSelect") };
  toggle("direct");
  R.gif_back = { fmt: $("outputFormatSelect").value, menu: opts("outputFormatSelect") };
  // references -> the edit list: Flare 1K 1:1 has no edit size on Atlas
  toggle("atlas");
  show("gpt-image-2.6-flare", "1K", "1:1");
  R.refs_before = $("aspectSelect").value;
  refCount = 1; _reapplyPanel();
  R.refs_after = { aspect: $("aspectSelect").value, want: { ..._routeWant } };
  refCount = 0; _reapplyPanel();
  R.refs_gone = { aspect: $("aspectSelect").value, want: { ..._routeWant } };
  // Nano Banana Pro: no auto on Atlas; Custom on Seedream moves to the box's shape
  show("gemini-3-pro-image", "2K", "auto");
  R.pro_auto = { aspect: $("aspectSelect").value, want: _routeWant.aspect };
  $("customW").value = "1920"; $("customH").value = "1080";
  show("seedream-5-5-261028", "2K", "custom");
  R.sd_custom_shown = { aspect: $("aspectSelect").value, want: _routeWant.aspect };
  // a model change keeps the remembered ratio, not the remembered resolution
  _routeWant = {};
  show("gpt-image-2.6-sunburst", "1K", "16:9");
  $("modelSelect").value = "gpt-image-2"; onModelChange();
  R.model_change = { res: $("resolutionSelect").value, aspect: $("aspectSelect").value, want: { ..._routeWant } };

  // ---- review fixes (2026-12-09)
  const qv = () => ({ shown: $("qualitySelect").value, pick: _qualityPick, want: _routeWant.quality });
  // a chosen Quality Atlas lacks (gpt-image-2 auto): shown = sent = high, auto remembered, back in direct mode
  _modelPrefs = { hidden: [], default_res: {}, default_quality: {}, keep_panel: false };
  toggle("direct");
  show("gpt-image-2", "1K", "1:1");
  _qualityPick = "auto";
  applyModelSpec("gpt-image-2", { resolution: "1K", aspect: "1:1", count: "1", quality: "auto", complexity: "high", output_format: "png" });
  R.q1_direct = qv();
  toggle("atlas");
  R.q1_atlas = qv();
  toggle("direct");
  R.q1_back = qv();
  // never chosen, the model setting starts gpt-image-2 on auto: Atlas pins high, direct goes back to "never chosen"
  _modelPrefs.default_quality = { "gpt-image-2": "auto" };
  _qualityPick = "";
  show("gpt-image-2", "1K", "1:1");
  R.q3_direct = qv();
  toggle("atlas");
  R.q3_atlas = qv();
  toggle("direct");
  R.q3_back = qv();
  _modelPrefs.default_quality = {};
  // "keep panel": 2.6 at max -> gpt-image-2 shows and sends high, max remembered -> back to 2.6 at max
  _modelPrefs.keep_panel = true;
  toggle("atlas");
  _qualityPick = "max";
  show("gpt-image-2.6-sunburst", "4K", "16:9");
  $("modelSelect").value = "gpt-image-2"; onModelChange();
  R.q2 = qv();
  $("modelSelect").value = "gpt-image-2.6-sunburst"; onModelChange();
  R.q2_back = qv();
  _modelPrefs.keep_panel = false; _qualityPick = "";
  // re-review: a Quality picked by hand in Atlas mode stays through a refit; a model change (keep off) starts over
  toggle("direct");
  show("gpt-image-2", "1K", "1:1");
  _qualityPick = "auto";
  applyModelSpec("gpt-image-2", { resolution: "1K", aspect: "1:1", count: "1", quality: "auto", complexity: "high", output_format: "png" });
  toggle("atlas");
  $("qualitySelect").value = "medium"; $("qualitySelect").fire("change");
  $("resolutionSelect").value = "2K"; $("resolutionSelect").fire("change");
  R.q_hand = qv();
  toggle("direct");
  R.q_hand_direct = qv();
  show("gpt-image-2", "1K", "1:1");
  _qualityPick = "auto";
  applyModelSpec("gpt-image-2", { resolution: "1K", aspect: "1:1", count: "1", quality: "auto", complexity: "high", output_format: "png" });
  toggle("atlas");
  $("modelSelect").value = "gpt-image-2.6-flare"; onModelChange();
  R.q_model = qv();
  _qualityPick = ""; _routeWant = {};
  // mid tab switch (activePid already the new tab, its values not in yet): no refit, nothing saved
  show("gpt-image-2.6-flare", "1K", "1:1");
  _routeSaveQueued = false; _panelPid = "A"; activePid = "B"; refCount = 1;
  _reapplyPanel();
  R.switch_gap = { saved: _routeSaveQueued, aspect: $("aspectSelect").value };
  _panelPid = null; activePid = null; refCount = 0;
  // the model settings window lists the direct values even in Atlas mode (saving it keeps them)
  openModelPrefs();
  const rowOf = m => $("modelPrefsRows").children.find(r => r.children[2] && r.children[2].dataset.model === m);
  R.prefs_nb2_512 = [...rowOf("gemini-3.1-flash-image").children[2].options].map(o => o.value).includes("512px");
  R.prefs_gpt2_auto = [...rowOf("gpt-image-2").children[3].options].map(o => o.value).includes("auto");

  // Load setup / a saved tab (Task 7): the tab's values come back, fitted, the route is not touched
  let settings = null;
  api = async (url) => url === "/api/settings" ? settings : { ok: true };
  const base = { quality: "low", quality_chosen: true, count: 1, complexity: "high", output_format: "png", custom_w: 1024, custom_h: 1024,
    output_dir: "x", prompt_sections: ["a"], fixed_prompt: "", naming_enabled: false, gallery_columns: 2 };
  settings = { ...base, model: "gpt-image-2.6-sunburst", aspect: "16:9", resolution: "1K", route_want: {} };
  _routeWant = {}; toasts.length = 0; _routeSaveQueued = false;
  (async () => {
    try {
      await loadSettings();
      R.load = { res: $("resolutionSelect").value, aspect: $("aspectSelect").value, want: { ..._routeWant }, route: _route,
                 toast: toasts.length, save_queued: _routeSaveQueued };
      // a saved tab that already remembers 16:9: shown 3:2, kept, not said again
      settings = { ...base, model: "gpt-image-2.6-sunburst", aspect: "3:2", resolution: "1K", route_want: { aspect: "16:9" } };
      toasts.length = 0; _routeSaveQueued = false;
      await loadSettings();
      R.load_saved = { aspect: $("aspectSelect").value, want: { ..._routeWant }, toast: toasts.length, save_queued: _routeSaveQueued };
      // the same tab opened in direct mode: 16:9 again, and the tab is saved with it
      _route = "direct"; _routeSaveQueued = false;
      await loadSettings();
      R.load_saved_direct = { aspect: $("aspectSelect").value, want: { ..._routeWant }, save_queued: _routeSaveQueued };
      // an Atlas-made card opened in direct mode: as saved
      settings = { ...base, model: "gpt-image-2.6-sunburst", aspect: "3:2", resolution: "1K", route_want: {} };
      await loadSettings();
      R.load_direct = { res: $("resolutionSelect").value, aspect: $("aspectSelect").value, want: { ..._routeWant } };
      // a tab without references opened after one with them: fitted by its own count (the server says it)
      _route = "atlas"; refCount = 1; toasts.length = 0;
      settings = { ...base, model: "gpt-image-2.6-flare", aspect: "1:1", resolution: "1K", route_want: {}, ref_count: 0 };
      await loadSettings();
      R.own_refs = { aspect: $("aspectSelect").value, toasts: toasts.length, refCount };
    } catch (e) { R.error = String(e && e.stack || e).slice(0, 600); }
    console.log(JSON.stringify(R));
  })();
}
if (EDITION === "company") console.log(JSON.stringify(R));
"""


def node(edition):
    with tempfile.TemporaryDirectory() as td:
        av = os.path.join(td, "atlas.json")
        cs = os.path.join(td, "cases.js")
        open(av, "w", encoding="utf-8").write(json.dumps(VIEW))
        open(cs, "w", encoding="utf-8").write(CASES)
        res = subprocess.run(["node", "-e", STAGE, JS, av, edition, cs], capture_output=True, text=True,
                             encoding="utf-8", timeout=120)
    try:
        return json.loads((res.stdout or "").strip().splitlines()[-1])
    except Exception:
        return {"error": (res.stderr or res.stdout or "")[-800:]}


o = node("personal")
if o.get("error"):
    print("node:", o["error"])
check("personal page makes the Atlas dot (hidden until Atlas mode)", o.get("atlasDotMade") is True, o.get("error", ""))
check("direct mode: every spec is MODEL_SPECS itself", o.get("direct_same") is True)
N3, P3 = "gemini-nano-banana-3", "gemini-3-pro-image"
check("default model: NB3 in direct mode, 3 Pro while Atlas lacks NB3, NB3 once Atlas opens it",
      [o.get(k) for k in ("def_direct", "def_atlas", "def_atlas_opened")] == [N3, P3, N3], o.get("error", ""))
check("Reset Setup: NB3 at 4K, transparent off (8K and the box are not carried over)",
      o.get("reset_nb3") == {"model": N3, "res": "4K", "bg": False}, o.get("reset_nb3"))
check("Reset Setup with the panel kept: 8K is still not carried over, both editions",
      o.get("reset_keep") == "4K" and node("company").get("reset_keep") == "4K", o.get("reset_keep"))
check("Reset Setup from Seedream 2K: NB3, the 2K stays", o.get("reset_sd") == {"model": N3, "res": "2K"}, o.get("reset_sd"))
check("Reset Setup in Atlas mode: 3 Pro", o.get("reset_atlas") == P3, o.get("reset_atlas"))
check("switched to Atlas: an empty tab on NB3 moves to 3 Pro", o.get("blank") == P3, o.get("blank"))
check("...a tab with a prompt / pictures / a reference, or mid tab switch, keeps NB3",
      [o.get(k) for k in ("blank_prompt", "blank_gallery", "blank_ref", "blank_switching")] == [N3] * 4,
      [o.get(k) for k in ("blank_prompt", "blank_gallery", "blank_ref", "blank_switching")])
check("direct mode: nothing is moved", o.get("blank_direct") == N3, o.get("blank_direct"))
check("direct mode: NB3 not locked for Atlas", o.get("direct_lock_nb3") == "", o.get("direct_lock_nb3"))
check("atlas: GPT 2.6 resolutions 1K/2K/4K, 1K has no 16:9", o.get("gpt_res") == ["1K", "2K", "4K"]
      and "16:9" not in (o.get("gpt_aspects_1K") or ["16:9"]), (o.get("gpt_res"), o.get("gpt_aspects_1K")))
check("atlas: no Custom, no GIF", "custom" not in (o.get("gpt_aspects_4K") or ["custom"]) and o.get("gpt_formats") == ["png", "svg"],
      (o.get("gpt_aspects_4K"), o.get("gpt_formats")))
check("atlas: gpt-image-2 quality without auto (Atlas has none)", o.get("gpt2_qualities") == ["low", "medium", "high"], o.get("gpt2_qualities"))
check("atlas: Nano Banana Pro has no auto ratio, 2.1 keeps it", "auto" not in (o.get("pro_aspects") or ["auto"])
      and "auto" in (o.get("nb21_aspects") or []), (o.get("pro_aspects"), o.get("nb21_aspects")))
check("atlas: transparency only where Atlas takes it", o.get("pro_bg") is False and o.get("sd55_bg") is True)
check("atlas: Seedream 5.0 Pro 1K is 1:1 (+ auto = the reference's shape) only, no Custom", o.get("sd50pro_1k") == ["auto", "1:1"] and o.get("sd_custom") is False, o.get("sd50pro_1k"))
check("atlas: NB3 locked with the text", o.get("lock_nb3") == "아틀라스에 아직 없음", o.get("lock_nb3"))
check("atlas: open model not locked", o.get("lock_open") == "", o.get("lock_open"))
check("atlas: no key -> 아틀라스 키 필요", o.get("lock_nokey") == "아틀라스 키 필요", o.get("lock_nokey"))
check("edit vs text-to-image follows the references", o.get("flare_1k_11_t2i") is True and o.get("flare_1k_11_edit") is False)
check("SVG offered without references only", o.get("flare_svg_t2i") is True)
check("reference limit: Atlas's maxItems (Nano Banana Pro edit 10)", o.get("pro_refs") == 10, o.get("pro_refs"))
check("switch: 4K 16:9 GPT stays, nothing remembered", o.get("after_toggle_4k") == {"res": "4K", "aspect": "16:9", "want": {}},
      o.get("after_toggle_4k"))
check("switch: 1K 16:9 -> nearest 3:2, 16:9 remembered", o.get("after_toggle") == {"res": "1K", "aspect": "3:2"}
      and o.get("want") == {"aspect": "16:9"}, (o.get("after_toggle"), o.get("want")))
check("switch: a toast says what moved, the tab is saved", len(o.get("toast") or []) == 1 and "16:9" in o["toast"][0]
      and "3:2" in o["toast"][0] and o.get("save_queued") is True, o.get("toast"))
check("the ratio menu holds only what Atlas has at 1K", "16:9" not in (o.get("aspect_menu") or ["16:9"]), o.get("aspect_menu"))
check("refitting the same values does not say it again", o.get("toast_again") == 0, o.get("toast_again"))
check("back to direct restores 16:9, nothing remembered", o.get("after_back") == {"res": "1K", "aspect": "16:9"}
      and o.get("want_after_back") == {}, (o.get("after_back"), o.get("want_after_back")))
check("resolution with 16:9 brings it back", o.get("res_change") == {"res": "2K", "aspect": "16:9", "want": {}}, o.get("res_change"))
check("back to 1K moves it again and remembers it", o.get("res_back_1k") == {"aspect": "3:2", "want": {"aspect": "16:9"}},
      o.get("res_back_1k"))
check("a ratio picked by hand clears the remembered one", o.get("want_after_manual") == {},
      o.get("want_after_manual"))
check("...so direct mode keeps the hand-picked ratio", o.get("manual_then_direct") == "1:1", o.get("manual_then_direct"))
check("GIF -> PNG on Atlas, GIF remembered and hidden", o.get("gif") == {"fmt": "png", "want": "gif", "menu": ["png", "svg"]}, o.get("gif"))
check("GIF comes back in direct mode, menu whole again", o.get("gif_back") == {"fmt": "gif", "menu": ["png", "gif", "svg"]}, o.get("gif_back"))
check("references: Flare 1K 1:1 -> edit list (no 1:1), 1:1 remembered; gone -> back",
      o.get("refs_before") == "1:1" and (o.get("refs_after") or {}).get("aspect") != "1:1"
      and (o.get("refs_after") or {}).get("want") == {"aspect": "1:1"} and o.get("refs_gone") == {"aspect": "1:1", "want": {}},
      (o.get("refs_after"), o.get("refs_gone")))
check("Nano Banana Pro auto -> a ratio, auto remembered", (o.get("pro_auto") or {}).get("want") == "auto"
      and (o.get("pro_auto") or {}).get("aspect") not in ("auto", None), o.get("pro_auto"))
check("Seedream Custom 1920x1080 -> 16:9, custom remembered", o.get("sd_custom_shown") == {"aspect": "16:9", "want": "custom"},
      o.get("sd_custom_shown"))
check("model change: the resolution follows the new model (gpt-image-2 starts at 4K), where the wanted 16:9 fits again",
      o.get("model_change") == {"res": "4K", "aspect": "16:9", "want": {}}, o.get("model_change"))
check("Load setup of a direct 1K 16:9 GPT picture in Atlas mode -> 1K 3:2 shown, 16:9 kept, route unchanged, said, saved",
      o.get("load") == {"res": "1K", "aspect": "3:2", "want": {"aspect": "16:9"}, "route": "atlas", "toast": 1, "save_queued": True},
      o.get("load") or o.get("error"))
check("a saved tab that remembers 16:9: kept, not said again, nothing to save",
      o.get("load_saved") == {"aspect": "3:2", "want": {"aspect": "16:9"}, "toast": 0, "save_queued": False}, o.get("load_saved"))
check("...opened in direct mode: 16:9 again and saved", o.get("load_saved_direct") == {"aspect": "16:9", "want": {}, "save_queued": True},
      o.get("load_saved_direct"))
check("an Atlas card in direct mode: as saved", o.get("load_direct") == {"res": "1K", "aspect": "3:2", "want": {}}, o.get("load_direct"))

# review fixes (2026-12-09)
check("Quality chosen auto (gpt-image-2) -> Atlas shows and sends high, auto remembered",
      o.get("q1_direct", {}).get("shown") == "auto" and o.get("q1_atlas") == {"shown": "high", "pick": "high", "want": "auto"},
      (o.get("q1_direct"), o.get("q1_atlas")))
check("...back in direct mode: auto again, nothing remembered", o.get("q1_back") == {"shown": "auto", "pick": "auto"}, o.get("q1_back"))
check("never chosen, start value auto: Atlas pins high (sent), direct goes back to 'never chosen'",
      o.get("q3_direct", {}).get("shown") == "auto" and o.get("q3_atlas") == {"shown": "high", "pick": "high", "want": "*"}
      and o.get("q3_back") == {"shown": "auto", "pick": ""}, (o.get("q3_direct"), o.get("q3_atlas"), o.get("q3_back")))
check("keep panel: max carried to gpt-image-2 -> high shown and sent, max remembered; back on 2.6 -> max",
      o.get("q2") == {"shown": "high", "pick": "high", "want": "max"} and o.get("q2_back") == {"shown": "max", "pick": "max"},
      (o.get("q2"), o.get("q2_back")))
check("a Quality picked by hand on Atlas stays through a refit, and is kept in direct mode",
      o.get("q_hand") == {"shown": "medium", "pick": "medium"} and o.get("q_hand_direct") == {"shown": "medium", "pick": "medium"},
      (o.get("q_hand"), o.get("q_hand_direct")))
check("model change (keep off): Quality starts over on the new model, nothing carried",
      o.get("q_model") == {"shown": "max", "pick": ""}, o.get("q_model"))
check("mid tab switch: no refit, nothing saved into the new tab", o.get("switch_gap") == {"saved": False, "aspect": "1:1"}, o.get("switch_gap"))
check("model settings window keeps the direct start values in Atlas mode (512px, auto)",
      o.get("prefs_nb2_512") is True and o.get("prefs_gpt2_auto") is True, (o.get("prefs_nb2_512"), o.get("prefs_gpt2_auto")))
check("a tab is fitted by its own references (no wrong toast from the previous tab's)",
      o.get("own_refs") == {"aspect": "1:1", "toasts": 0, "refCount": 0}, o.get("own_refs"))

c = node("company")
if c.get("error"):
    print("node:", c["error"])
check("company page: the default is NB3 whatever the Atlas values, Reset Setup drops 8K and transparent",
      c.get("def") == [N3, N3] and c.get("reset_nb3") == {"model": N3, "res": "4K", "bg": False}
      and c.get("reset_sd") == {"model": N3, "res": "2K"}, (c.get("def"), c.get("reset_nb3"), c.get("reset_sd")))
check("company page: specs are MODEL_SPECS even with Atlas values set", c.get("same") is True, c.get("error", ""))
check("company page: 1K 16:9 GIF shown as is", c.get("shown") == {"res": "1K", "aspect": "16:9", "fmt": "gif"}, c.get("shown"))
check("company page: no Atlas dot, no Atlas lock", c.get("atlasDotAfter") is False and c.get("lock") == "", (c.get("atlasDotAfter"), c.get("lock")))
html = open(os.path.join(REPO, "templates", "index.html"), encoding="utf-8").read().lower()
check("index.html has no Atlas controls (made by the personal page only)", "atlas" not in html)

# ---------------------------------------------------------------- the server keeps the tab's remembered values
cl = A.app.test_client()
H = {"X-NB-Token": A.CSRF_TOKEN}
st = A.current_project()
cl.post("/api/settings", headers=H, json={"model": "gpt-image-2.6-sunburst", "aspect": "3:2", "resolution": "1K",
                                          "route_want": {"aspect": "16:9", "bogus": "x", "resolution": 5}})
g = cl.get("/api/settings", headers=H).get_json()
check("/api/settings keeps route_want (known names, strings only)", g.get("route_want") == {"aspect": "16:9"}, g.get("route_want"))
proj = os.path.join(P["work"], "p.json")
st.save_project(proj)
uis = (json.load(open(proj, encoding="utf-8")).get("ui_state") or {}) if os.path.exists(proj) else {}
check("route_want saved with the project", uis.get("route_want") == {"aspect": "16:9"}, sorted(uis)[:8])
st.route_want = {}
st.load_project(proj)
check("...and read back when the project opens", st.route_want == {"aspect": "16:9"}, st.route_want)
st.route_want = {}
st.save_project(proj)
uis = json.load(open(proj, encoding="utf-8")).get("ui_state") or {}
check("nothing remembered -> no route_want in the file (files as before)", "route_want" not in uis)
# Load setup: the card's values are the chosen ones - nothing held back stays
st.route_want = {"aspect": "16:9"}
fp = os.path.join(P["work"], "card.png")
open(fp, "wb").write(b"x")
st.gallery_items[fp] = {"order": 1, "generation_settings": {"model": "gpt-image-2.6-sunburst", "aspect": "3:2",
                                                            "resolution": "1K", "count": 1}}
r = cl.post("/api/gallery/load-setup", headers=H, json={"filepath": fp}).get_json() or {}
check("Load setup clears what the tab was holding", r.get("ok") and st.route_want == {}, (r, st.route_want))
done()
