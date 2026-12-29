// The key server's locks, on the real gateway/worker.js through its own fetch(): cut-off PCs, password guessing, closed doors,
// odd input (security check 2026-12-29). In-memory SQLite stands in for D1, a Map for KV - with a "far away" copy that shows an
// old value, as KV does for up to a minute.   usage: node tests/t_gateway_security.mjs [other worker.js]   (no network; node 22.5+)
import { DatabaseSync } from "node:sqlite";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const GW = new URL("../gateway/", import.meta.url);
const file = process.argv[2] ? pathToFileURL(process.argv[2]) : new URL("worker.js", GW);
const worker = (await import("data:text/javascript;base64," + readFileSync(file).toString("base64"))).default;
let n = 0, bad = 0;
const check = (name, ok, extra) => {
  n++; if (!ok) bad++;
  console.log((ok ? "ok   " : "FAIL ") + name + (extra !== undefined && !ok ? "  " + JSON.stringify(extra).slice(0, 300) : ""));
};
const sha = s => createHash("sha256").update(s).digest("hex");

// ---- a fresh gateway for each part
const sqlTrouble = new Set();
function world(vars = {}) {
  const db = new DatabaseSync(":memory:");
  for (const f of ["schema", "prices", "prices2", "usage2", "usage3", "prices3", "enroll", "pc_names", "pc_plain", "decouple",
                   "sheetsync", "sync_hash", "pj_ids", "prices_nb3", "prices4", "prices_credit", "token_state"]) {
    try { db.exec(readFileSync(new URL(f + ".sql", GW), "utf8")); } catch (e) { sqlTrouble.add(f + ".sql: " + e.message); }
  }
  const w = { db, kv: new Map(), stale: null, d1down: false, pending: [] };
  const stmt = (sql, args = []) => {
    const go = how => { if (w.d1down) throw new Error("D1 down"); return db.prepare(sql)[how](...args); };
    return { bind: (...a) => stmt(sql, a), run: async () => { const r = go("run"); return { meta: { changes: Number(r.changes) } }; },
             first: async () => go("get") || null, all: async () => ({ results: go("all") }) };
  };
  w.env = {
    ADMIN_KEY: "admin-key", SETUP_KEY: "setup-key", OPENAI_KEY: "o-key", STUDIO_KEY: "s-key", ARK_KEY: "a-key",
    TICKET_HASHES: sha("old-ticket"), ...vars,
    NB_TOKENS: { get: async k => (w.stale && w.stale.has(k) ? w.stale.get(k) : w.kv.get(k)) ?? null,
                 put: async (k, v) => { const h = w.hold; if (h) await h; w.kv.set(k, v); },
                 list: async ({ prefix }) => ({ keys: [...w.kv.keys()].filter(k => k.startsWith(prefix)).map(name => ({ name })) }) },
    USAGE_DB: { prepare: s => stmt(s), batch: async l => { for (const s of l) await s.run(); } },
  };
  w.ctx = { waitUntil: p => w.pending.push(Promise.resolve(p).catch(() => {})) };
  w.settle = async () => { while (w.pending.length) await w.pending.shift(); };
  w.call = async (path, { method = "GET", body, raw, token, admin, setup, ip = "1.1.1.1" } = {}) => {
    const headers = { "CF-Connecting-IP": ip };
    if (token) headers.Authorization = "Bearer " + token;
    if (admin) headers["X-Admin-Key"] = admin;
    if (setup) headers["X-Setup-Key"] = setup;
    let r;
    try {
      r = await worker.fetch(new Request("https://gw.test" + path, { method, headers,
        body: raw !== undefined ? raw : body && JSON.stringify(body) }), w.env, w.ctx);
    } catch (e) { r = new Response("crash: " + e.message, { status: 500 }); }
    const text = await r.text();
    let b = {}; try { b = JSON.parse(text); } catch {}
    return { st: r.status, b, h: r.headers, text };
  };
  w.add = (token, user = "kim", machine = "PC-1", extra = {}) => {
    const id = sha(token).slice(0, 16), ident = sha(`${user}|${machine}`).slice(0, 16);
    const rec = JSON.stringify({ token, token_id: id, ident, user, machine, issued_at: "2026-10-01T00:00:00", revoked: false, ...extra });
    w.kv.set("tok:" + id, rec); w.kv.set("ident:" + ident, rec);
    return id;
  };
  w.revoke = id => w.call("/admin/revoke", { method: "POST", admin: "admin-key", setup: "setup-key", body: { token_id: id } });
  return w;
}
const key = (w, token) => w.call("/key", { method: "POST", token, body: { v: 2, app_version: "v2026-12-2502", machine: "PC-1" } });

// ---- 1. a PC that is cut off stays cut off
{
  const w = world(); const id = w.add("nbt_a");
  check("a working PC gets its keys", (await key(w, "nbt_a")).b.keys?.studio === "s-key");
  const cat = await w.call("/catalog", { token: "nbt_a" });
  check("... and the team list", cat.st === 200 && cat.b.ok === true && Array.isArray(cat.b.teams), cat.text);
  // KV as another region sees it: still the record from before the cut-off
  w.stale = new Map([...w.kv]);
  check("the cut-off is accepted", (await w.revoke(id)).b.ok === true);
  const r1 = await key(w, "nbt_a"); await w.settle();
  check("cut off: no keys from the very next request, even where KV still shows the old record", r1.st === 401 && /revoked/.test(r1.b.error), r1.b);
  // An app start that was already on its way when the admin pressed the button: it read the old record, and its bookkeeping lands later.
  w.stale = null;
  const r2 = await key(w, "nbt_a"); await w.settle();
  check("... and still cut off once KV has caught up (the counter did not write the old record back)", r2.st === 401, r2.b);
  check("... in the admin list too", (await w.call("/admin/tokens", { admin: "admin-key" })).b.tokens[0].revoked === true);
  for (const p of ["/usage", "/vertex-token", "/report"]) {
    check("... no " + p, (await w.call(p, { method: "POST", token: "nbt_a", body: { events: [] } })).st === 401);
  }
  check("... no /catalog and no proxy", (await w.call("/catalog", { token: "nbt_a" })).st === 401 && (await w.call("/v1/models", { token: "nbt_a" })).st === 401);
}
{
  // the race itself: the cut-off lands between the read and the write of a request that was let in a moment before
  const w = world(); const id = w.add("nbt_a");
  let release; w.hold = new Promise(ok => { release = ok; });
  await key(w, "nbt_a"); await new Promise(ok => setTimeout(ok, 5));
  w.hold = null; await w.revoke(id); release(); await w.settle();
  check("race: bookkeeping that finishes after the cut-off does not bring the PC back", (await key(w, "nbt_a")).st === 401);
}
{
  const w = world(); w.add("nbt_old", "lee", "PC-9", { revoked: true, revoked_at: "2026-11-01T00:00:00" });
  check("a PC cut off before this version is still cut off", (await key(w, "nbt_old")).st === 401);
}
{
  const w = world(); w.add("nbt_a"); w.d1down = true;
  const r = await key(w, "nbt_a");
  check("when it cannot tell whether a PC is cut off it says 'later', not 'yes' and not 'revoked'", r.st === 503 && !r.b.keys, r.b);
}
{
  const w = world(); const id = w.add("nbt_a", "kim", "PC-1", { key_fetches: 5, app_version: "old", last_ip: "9.9.9.9" });
  const kvBefore = w.kv.get("tok:" + id);
  await key(w, "nbt_a"); await key(w, "nbt_a"); await w.settle();
  const t = (await w.call("/admin/tokens", { admin: "admin-key" })).b.tokens[0];
  check("the PC list still counts key fetches, version, address and last start", t.key_fetches === 7 && t.app_version === "v2026-12-2502"
    && t.last_ip === "1.1.1.1" && /^20\d\d-/.test(t.last_key_fetch), t);
  check("using a token never rewrites its record", w.kv.get("tok:" + id) === kvBefore);
}

// ---- 2. guessing the passwords
{
  const w = world(); const codes = [];
  for (let i = 0; i < 14; i++) codes.push((await w.call("/admin/usage", { admin: "guess" + i, ip: "6.6.6.6" })).st);
  check("ten wrong admin keys, then the door stays shut", codes.slice(0, 10).every(c => c === 403) && codes.slice(10).every(c => c === 429), codes);
  check("... for the right key from there too", (await w.call("/admin/tokens", { admin: "admin-key", ip: "6.6.6.6" })).st === 429);
  check("... and not for the admin somewhere else", (await w.call("/admin/tokens", { admin: "admin-key" })).st === 200);
  w.db.exec("UPDATE auth_tries SET at = '2026-01-01T00:00:00' WHERE ok = 0");
  check("... and it opens again by itself later", (await w.call("/admin/tokens", { admin: "admin-key", ip: "6.6.6.6" })).st === 200);
}
{
  const w = world();
  const all = await Promise.all(Array.from({ length: 200 }, (_, i) => w.call("/admin/usage", { admin: "g" + i, ip: "6.6.6.6" })));
  check("200 guesses at once: at most ten are looked at", all.filter(r => r.st === 403).length <= 10, all.filter(r => r.st === 403).length);
  const v6 = [];
  for (let i = 0; i < 14; i++) v6.push((await w.call("/admin/usage", { admin: "h" + i, ip: "2001:db8:0:1::" + i })).st);
  check("changing the end of an IPv6 address does not help", v6.slice(10).every(c => c === 429), v6);
}
{
  const w = world();
  for (let i = 0; i < 40; i++) await w.call("/admin/usage", { admin: "an-old-key" });
  check("a page that keeps sending one old key does not lock the office out", (await w.call("/admin/tokens", { admin: "admin-key" })).st === 200);
  for (let i = 0; i < 40; i++) await w.call("/admin/usage");
  check("... nor does a request without a key", (await w.call("/admin/tokens", { admin: "admin-key" })).st === 200);
  check("nothing readable about the guesses is kept", !JSON.stringify(w.db.prepare("SELECT * FROM auth_tries").all()).includes("an-old-key"));
}
{
  const w = world(); const st = [];
  for (let i = 0; i < 14; i++) st.push(await w.call("/admin/setup-check", { method: "POST", admin: "admin-key", setup: "s" + i, body: {} }));
  check("the second password locks after ten as well", st.slice(0, 10).every(r => r.st === 403 && r.b.need_setup) && st.slice(10).every(r => r.st === 429 && r.b.locked), st.map(r => r.st));
  check("... reading stays open", (await w.call("/admin/tokens", { admin: "admin-key" })).st === 200);
  const w2 = world(); let looked = 0;
  for (let i = 0; i < 60; i++) looked += (await w2.call("/admin/setup-check", { method: "POST", admin: "admin-key", setup: "s" + i, body: {}, ip: "7.7.7." + i })).st === 403;
  check("... and from many addresses it stops at thirty an hour", looked === 30, looked);
  const w3 = world();
  for (let i = 0; i < 20; i++) await w3.call("/admin/setup-check", { method: "POST", admin: "nope" + (i % 3), setup: "s" + i, body: {} });
  check("... it cannot be tried at all without the admin key", w3.db.prepare("SELECT COUNT(*) AS n FROM auth_tries WHERE kind = 'setup'").get().n === 0);
}

// ---- 3. every action that changes something asks for the second password
{
  const w = world(); const id = w.add("nbt_a");
  const acts = [["/admin/revoke", { token_id: id }], ["/admin/enroll/approve", { code: "1234" }], ["/admin/enroll/deny", { req_id: "x" }],
                ["/admin/team", { name: "T" }], ["/admin/project", { name: "[26P01] X" }], ["/admin/sync", {}],
                ["/admin/prices", { model: "gpt-image-2", mode: "token", out_per_m: 1 }]];
  for (const [p, body] of acts) {
    const r = await w.call(p, { method: "POST", admin: "admin-key", body });
    check("second password: " + p, r.st === 403 && r.b.need_setup === true, r.b);
  }
  const ok = { method: "POST", admin: "admin-key", setup: "setup-key" };
  check("a price can be saved with it", (await w.call("/admin/prices", { ...ok, body: { model: "x-model", mode: "image", per_image: 0.02 } })).b.ok === true);
  check("... but not below zero", (await w.call("/admin/prices", { ...ok, body: { model: "x-model", mode: "image", per_image: -1 } })).st === 400);
}

// ---- 4. the way in
{
  const w = world();                                    // ENROLL_OPEN is not set at all
  const t = { method: "POST", body: { ticket: "old-ticket", user: "x", machine: "Y" } };
  check("the old ticket door is shut when nobody says otherwise", (await w.call("/enroll", t)).st === 423);
  w.env.ENROLL_OPEN = "0"; check("... and when it says 0", (await w.call("/enroll", t)).st === 423);
}
{
  const w = world(); const id = w.add("nbt_a", "kim", "PC-1", { last_ip: "5.5.5.5" });
  const ask = (user, machine, ip) => w.call("/enroll/request", { method: "POST", body: { user, machine }, ip });
  const ok = { method: "POST", admin: "admin-key", setup: "setup-key" };
  const a = (await ask("kim", "PC-1")).b, b = (await ask("park", "PC-2")).b;
  const pa = (await w.call("/admin/enroll/approve", { ...ok, body: { code: a.code } })).b;
  const pb = (await w.call("/admin/enroll/approve", { ...ok, body: { code: b.code } })).b;
  check("approving a name that is already in use says so first", pa.preview && pa.existing?.last_ip === "5.5.5.5" && pb.preview && !pb.existing, [pa, pb]);
  const done = (await w.call("/admin/enroll/approve", { ...ok, body: { code: b.code, confirm: true } })).b;
  const got = (await w.call("/enroll/poll", { method: "POST", body: { req_id: b.req_id } })).b;
  check("a new PC still gets in by its number", done.ok && got.status === "approved" && (await key(w, got.token)).b.ok === true, [done, got.status]);
  // cut off, approved again right away while KV still shows the old record: a new token, not the dead one
  const old = new Map([...w.kv]); await w.revoke(id); w.stale = old;
  await w.call("/admin/enroll/approve", { ...ok, body: { code: a.code, confirm: true } });
  const again = (await w.call("/enroll/poll", { method: "POST", body: { req_id: a.req_id } })).b;
  w.stale = null;
  check("a cut-off PC that is approved again gets a new, working token", again.token && again.token !== "nbt_a" && (await key(w, again.token)).b.ok === true, again);
  check("... and the old one stays dead", (await key(w, "nbt_a")).st === 401);
  w.db.exec("INSERT INTO enroll_requests (req_id, code, user, machine, ip, created_at, status) SELECT 'r1','4321','u','A','1',strftime('%Y-%m-%dT%H:%M:%S','now'),'pending' UNION ALL SELECT 'r2','4321','u','B','2',strftime('%Y-%m-%dT%H:%M:%S','now'),'pending'");
  check("two PCs with one number: neither is approved", (await w.call("/admin/enroll/approve", { ...ok, body: { code: "4321", confirm: true } })).st === 409);
}
{
  const w = world(); let took = 0;
  for (let i = 0; i < 40; i++) took += (await w.call("/enroll/request", { method: "POST", body: { user: "u", machine: "M" + i }, ip: "2001:db8:0:1::" + i })).st === 200;
  check("one place cannot flood the waiting list", took === 20, took);
  check("... and others still get a number", (await w.call("/enroll/request", { method: "POST", body: { user: "u", machine: "N" }, ip: "3.3.3.3" })).b.code?.length === 4);
  const big = "{\"user\":\"" + "x".repeat(200000) + "\"}";
  check("a huge body is refused", (await w.call("/enroll/request", { method: "POST", raw: big, ip: "4.4.4.4" })).st === 400
    && (await w.call("/enroll/poll", { method: "POST", raw: big, ip: "4.4.4.4" })).st === 400);
  check("a body that is not an object is refused, not a crash", (await w.call("/enroll/poll", { method: "POST", raw: "null" })).st === 400);
}

// ---- 5. usage a PC reports
{
  const w = world(); w.add("nbt_a"); const now = new Date().toISOString().slice(0, 19);
  const row = (id, x) => ({ id, ts: now, team_id: "t", project_id: "p", model: "gpt-image-2", provider: "openai", images: 1, ...x });
  const r = await w.call("/usage", { method: "POST", token: "nbt_a", body: { events: [
    row("a", { out_tokens: 5000, in_text_tokens: 100, credits: 4.5 }), row("b", { out_tokens: -9e9, images: -5, in_image_tokens: -1, credits: -2 }),
    row("c", { out_tokens: 1e300, images: 1e9 }), row("d", { ts: "2099-01-01T00:00:00" }), row("e", { ts: "2020-01-01T00:00:00" }), row("f", { ts: "x" }), null, "str"] } });
  const g = Object.fromEntries(w.db.prepare("SELECT * FROM usage_events").all().map(x => [x.id, x]));
  check("a normal row is kept as it is", g.a?.ts === now && g.a.out_tokens === 5000 && g.a.in_text_tokens === 100 && g.a.credits === 4.5, [r.b, g.a]);
  check("a negative count cannot lower a team's bill", g.b?.out_tokens === 0 && g.b.images === 0 && g.b.in_image_tokens === 0 && g.b.credits === null, g.b);
  check("an absurd count is cut down", g.c?.out_tokens <= 1e8 && g.c.images <= 100, g.c);
  check("odd dates become the day it arrived", ["d", "e", "f"].every(k => g[k]?.day === new Date().toISOString().slice(0, 10)), [g.d?.day, g.e?.day, g.f?.day]);
}

// ---- 6. the admin page
{
  const w = world(); const r = await w.call("/admin"); const csp = r.h.get("Content-Security-Policy") || "";
  check("the admin page cannot be framed and talks only to its own server", /frame-ancestors 'none'/.test(csp) && /connect-src 'self'/.test(csp) && r.h.get("X-Frame-Options") === "DENY");
  const js = r.text.match(/<script>([\s\S]*)<\/script>/)[1];
  let fine = true; try { new Function(js); } catch (e) { fine = String(e); }
  check("its script is valid", fine === true, fine);
  check("cutting off a PC reminds the admin of the keys it already has", /퇴사 · 분실/.test(js));
  w.add("nbt_a"); check("a reply with keys is never stored on the way", (await key(w, "nbt_a")).h.get("Cache-Control") === "no-store");
}
for (const t of sqlTrouble) console.log("     (" + t + ")");
console.log(`\nchecks ${n}, failed ${bad}`);
process.exit(bad ? 1 : 0);
