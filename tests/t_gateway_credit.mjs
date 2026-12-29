// Billing of FLUX, Recraft, Ideogram (credits) and Muse (per picture) in the real gateway/worker.js (2026-12-25): the SQL files in their deploy
// order, POST /usage, GET /admin/usage, GET /tracker/usage and POST /admin/prices through the worker's own fetch(), on an in-memory
// SQLite standing in for D1. usage: node tests/t_gateway_credit.mjs   (no network; node 22.5+)
import { DatabaseSync } from "node:sqlite";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const GW = new URL("../gateway/", import.meta.url);
// As a data: URL - a package.json somewhere above can make node read a .js file as CommonJS.
const worker = (await import("data:text/javascript;base64," + readFileSync(new URL("worker.js", GW)).toString("base64"))).default;
// The rows below are dated: the gateway files anything older than 90 days under the day it arrived, so the clock stands still.
const RealDate = Date, NOW = RealDate.parse("2026-12-29T03:00:00Z");
globalThis.Date = class extends RealDate { constructor(...a) { super(...(a.length ? a : [NOW])); } static now() { return NOW; } };
let n = 0, bad = 0;
const check = (name, ok, extra) => {
  n++;
  if (!ok) bad++;
  console.log((ok ? "ok   " : "FAIL ") + name + (extra !== undefined && !ok ? "  " + JSON.stringify(extra) : ""));
};

const db = new DatabaseSync(":memory:");
for (const f of ["schema", "prices", "prices2", "usage2", "usage3", "prices3", "enroll", "pc_names", "pc_plain",
                 "pj_ids", "sheetsync", "sync_hash", "decouple", "prices_nb3", "prices4", "prices_credit", "token_state"]) {
  try { db.exec(readFileSync(new URL(f + ".sql", GW), "utf8")); }
  catch (e) { console.log("     (" + f + ".sql: " + e.message + ")"); }
}
const stmt = (sql, args = []) => ({
  bind: (...a) => stmt(sql, a),
  run: async () => ({ meta: db.prepare(sql).run(...args) }),
  first: async () => db.prepare(sql).get(...args) || null,
  all: async () => ({ results: db.prepare(sql).all(...args) }),
});
const token = "test-token";
const id = createHash("sha256").update(token).digest("hex").slice(0, 16);
const kv = new Map([["tok:" + id, JSON.stringify({ token, token_id: id, user: "u", machine: "PC", ident: "i" })]]);
const env = {
  ADMIN_KEY: "admin", SETUP_KEY: "setup", OPENAI_KEY: "o-key", STUDIO_KEY: "s-key", ARK_KEY: "a-key",
  NB_TOKENS: { get: async k => kv.get(k) ?? null, put: async (k, v) => void kv.set(k, v), list: async () => ({ keys: [] }) },
  USAGE_DB: { prepare: s => stmt(s), batch: async l => { for (const s of l) await s.run(); } },
};
const ctx = { waitUntil: p => p.catch(() => {}) };
const call = async (path, { method = "GET", body, admin } = {}) => {
  const r = await worker.fetch(new Request("https://gw.test" + path, {
    method, body: body && JSON.stringify(body),
    headers: { Authorization: "Bearer " + token, ...(admin ? { "X-Admin-Key": "admin", "X-Setup-Key": "setup" } : {}) } }), env, ctx);
  return r.json();
};
const usage = async rows => call("/usage", { method: "POST", body: { events: rows.map((r, i) => ({
  id: "e" + (n * 100 + i), ts: "2026-12-26T01:00:00", team_id: "t", project_id: "p", images: 1, ...r })) } });
const by = async () => Object.fromEntries((await call("/admin/usage?group_by=model", { admin: true })).rows.map(r => [r.label, r]));
const near = (a, b) => Math.abs(a - b) < 1e-9;

// ---- 1. what each company says it charged x the price of one credit
let r = await usage([
  { model: "flux-3.1-image", provider: "bfl", credits: 4.5, out_px: 4e6 },
  { model: "flux-3.1-image", provider: "bfl", credits: 28 },
  { model: "recraftv4_1_pro", provider: "recraft", credits: 210 },
  { model: "recraftv4_1_vector", provider: "recraft", credits: 85 },
  { model: "ideogram-4-6", provider: "ideogram", credits: 22 },
  { model: "muse-image-2.0", provider: "meta", out_px: 4556800, ref_images: 10, size: "2848x1600" },
  { model: "muse-image-2.0", provider: "meta", out_px: 1048576 },
  { model: "seedream-5-5-261028", provider: "seedream", out_px: 8294400, ref_images: 2 },
  { model: "gpt-image-2.6-flare", provider: "openai", in_text_tokens: 100, out_tokens: 5000 },
]);
check("the gateway takes the rows", r.ok && r.accepted === 9, r);
let m = await by();
check("FLUX 4.5 + 28 credits = $0.325", near(m["flux-3.1-image"].cost_usd, 0.325), m["flux-3.1-image"]);
check("Recraft Pro 210 units = $0.21", near(m["recraftv4_1_pro"].cost_usd, 0.21));
check("Recraft Vector + style 85 units = $0.085", near(m["recraftv4_1_vector"].cost_usd, 0.085));
check("Ideogram 22 cents = $0.22", near(m["ideogram-4-6"].cost_usd, 0.22));
check("Muse: $0.01 a picture at any size, with any references, never 'amount unknown'",
  near(m["muse-image-2.0"].cost_usd, 0.02) && !m["muse-image-2.0"].no_credit, m["muse-image-2.0"]);
check("none of them is 'no price'", ["muse-image-2.0", "flux-3.1-image", "recraftv4_1_pro", "recraftv4_1_vector", "ideogram-4-6"].every(k => !m[k].unpriced));
check("models billed by size / tokens never count as 'amount unknown'",
  !m["seedream-5-5-261028"].no_credit && !m["gpt-image-2.6-flare"].no_credit, m["seedream-5-5-261028"]);

// ---- 2. charged but not told how much: unknown, not free
r = await usage([
  { model: "flux-3.1-image", provider: "bfl", credits: null, images: 0 },
  { model: "flux-3.1-image", provider: "bfl", images: 0 },
  { model: "ideogram-4-6", provider: "ideogram", credits: 0 },
  { model: "ideogram-4-6", provider: "ideogram", credits: -3 },
  { model: "recraftv4_1", provider: "recraft", credits: 35, images: 0 },
]);
m = await by();
check("null / missing credits are counted as unknown", m["flux-3.1-image"].no_credit === 2, m["flux-3.1-image"]);
check("... and leave the amount alone", near(m["flux-3.1-image"].cost_usd, 0.325));
check("0 credits is free, a negative number is unknown", m["ideogram-4-6"].no_credit === 1, m["ideogram-4-6"]);
check("a lost picture that was charged adds its amount and no picture",
  near(m["recraftv4_1"].cost_usd, 0.035) && m["recraftv4_1"].images === 0 && near(m["recraftv4_1"].failed_usd, 0.035), m["recraftv4_1"]);
const all = await call("/admin/usage?group_by=team", { admin: true });
check("the total says how many rows have no amount", all.no_credit_rows === 3, all.no_credit_rows);

// ---- 2b. what the public cost page may read
const track = async (q, key) => {
  const r = await worker.fetch(new Request("https://gw.test/tracker/usage" + q, { headers: key ? { "X-Tracker-Key": key } : {} }), env, ctx);
  return { st: r.status, b: await r.json() };
};
const span = "?from=2026-12-01&to=2026-12-31";
check("tracker: closed while the gateway has no key for it", (await track(span, "")).st === 401 && (await track(span, "undefined")).st === 401);
env.TRACKER_KEY = "t-key\n";
check("tracker: a wrong key or the admin key does not open it", (await track(span, "admin")).st === 401 && (await track(span)).st === 401);
let t = await track(span, "t-key");
let tb = Object.fromEntries((t.b.rows || []).map(x => [x.model, x]));
check("tracker: the same amounts as the admin page", t.st === 200 && Object.entries(tb).every(([k, x]) =>
  near(x.cost_usd, m[k].cost_usd) && x.images === m[k].images) && near(tb["muse-image-2.0"].cost_usd, 0.02), t.b);
check("tracker: only the companies whose bill it cannot read itself",
  [...new Set(t.b.rows.map(x => x.provider))].sort().join() === "bfl,ideogram,meta,recraft", t.b.rows);
check("tracker: rows without an amount are counted", tb["flux-3.1-image"].unknown === 2 && tb["muse-image-2.0"].unknown === 0);
check("tracker: a charged failure is in the amount", near(tb["recraftv4_1"].cost_usd, 0.035) && tb["recraftv4_1"].images === 0);
check("tracker: nothing about people, teams or PCs", t.b.rows.every(x =>
  Object.keys(x).sort().join() === "cost_usd,day,images,model,provider,unknown") && Object.keys(t.b).sort().join() === "day_basis,from,ok,rows,to", Object.keys(t.b));
check("tracker: other days are left out, odd dates refused", (await track("?from=2026-11-01&to=2026-11-30", "t-key")).b.rows.length === 0
  && (await track("?from=x&to=2026-12-31", "t-key")).st === 400 && (await track("", "t-key")).st === 400);
const adm = await worker.fetch(new Request("https://gw.test/admin/usage", { headers: { "X-Tracker-Key": "t-key", "X-Admin-Key": "t-key" } }), env, ctx);
check("tracker: its key does not open the admin side", adm.status === 401 || adm.status === 403, adm.status);

// ---- 3. the price of a credit is editable, from a date on
r = await call("/admin/prices", { method: "POST", admin: true, body: { model: "flux-3.1-image", effective_from: "2026-12-26", mode: "credit", per_credit: 0.02, verified: 1 } });
check("a new credit price is saved", r.ok, r);
m = await by();
check("... and applies from its day", near(m["flux-3.1-image"].cost_usd, 0.65), m["flux-3.1-image"].cost_usd);

// ---- 4. keys: only what is registered, blank for the rest
r = await call("/key", { method: "POST", body: { v: 2 } });
check("companies without a key come out blank", r.ok && r.keys.bfl === "" && r.keys.ideogram === "" && r.keys.meta === "", Object.keys(r.keys || {}));
env.BFL_KEY = "﻿ b-key\n"; env.RECRAFT_KEY = "r-key"; env.IDEOGRAM_KEY = "i-key"; env.META_KEY = "m-key";
r = await call("/key", { method: "POST", body: { v: 2 } });
check("registered ones come out clean", r.keys.bfl === "b-key" && r.keys.recraft === "r-key" && r.keys.ideogram === "i-key" && r.keys.meta === "m-key");
const h = k => createHash("sha256").update(k).digest("hex");
check("the app can recognise them as company keys", ["b-key", "r-key", "i-key", "m-key"].every(k => r.known_hashes.includes(h(k))));
r = await call("/key", { method: "POST", body: {} });
check("old apps still get only the OpenAI key", r.key === "o-key" && !r.keys);

console.log(`\nchecks ${n}, failed ${bad}`);
process.exit(bad ? 1 : 0);
