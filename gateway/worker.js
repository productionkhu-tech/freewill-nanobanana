/**
 * NanoBanana key gateway — Cloudflare Worker edition.
 *
 * Same idea as the Python gateway, with nothing to keep switched on: the
 * provider key lives in Cloudflare's encrypted secret store, the app carries a
 * per-person token, and the address never changes because there is no machine
 * behind it.
 *
 * Enrollment: the app presents a TICKET everyone already has (the retired
 * OpenAI key still in their environment) and gets a token of its own. Tickets
 * are compared by SHA-256, so the ticket value is never stored here.
 *
 * Bodies are streamed straight through in both directions. Buffering a 15MB
 * generation would burn the CPU budget for no reason, and image edits are
 * multipart — re-encoding either is just a second place for bugs to live.
 *
 * Bindings this Worker needs:
 *   KV namespace : NB_TOKENS
 *   Secret       : OPENAI_KEY        the real provider key
 *   Secret       : STUDIO_KEY        Gemini API (AI Studio) key
 *   Secret       : ARK_KEY           BytePlus ModelArk (Seedream) key
 *   Secret       : BFL_KEY / RECRAFT_KEY / IDEOGRAM_KEY / META_KEY   FLUX / Recraft / Ideogram / Muse keys. Not set =
 *                  the app shows those models as locked and everything else works as before.
 *   Secret       : TRACKER_KEY       lets the public cost page read GET /tracker/usage (daily sums, nothing else)
 *   Secret       : VERTEX_SA         Vertex service-account JSON — never leaves here;
 *                                    apps get 1-hour access tokens minted from it
 *   Secret       : RETIRED_KEY_HASHES comma-separated SHA-256 of rotated-out keys, so
 *                                    apps can recognise and erase old plaintext copies
 *   Secret       : TICKET_HASHES     comma-separated SHA-256 of accepted tickets
 *   Secret       : ADMIN_KEY         for the admin routes
 *   Secret       : SETUP_KEY         second password for every admin action that changes something
 *   Variable     : ENROLL_OPEN       "1" opens ticket enrolment; anything else, or nothing at all, keeps it
 *                                    closed (approval enrolment is always available and needs the admin)
 *   D1           : USAGE_DB          usage, and token_state / auth_tries (gateway/token_state.sql must run
 *                                    BEFORE this version is deployed: without the tables every token check
 *                                    answers 503)
 */

const ALLOWED = new Set([
  "/v1/images/generations",
  "/v1/images/edits",
  "/v1/models",
]);

const UPSTREAM = "https://api.openai.com";

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    // no-store: /key 답에는 키가 들어 있다. 중간 어디에도 사본이 남으면 안 된다.
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store",
               "X-Content-Type-Options": "nosniff" },
  });

/**
 * 본문을 크기 제한 안에서 읽는다. request.json() 은 얼마가 오든 끝까지 메모리에 담으므로,
 * 인증 없이 닿는 길에서는 큰 본문 하나로 워커를 세울 수 있었다. 넘거나 JSON 객체가 아니면 던진다.
 */
async function readJson(request, max = 8192) {
  if (Number(request.headers.get("Content-Length") || 0) > max) throw new Error("too large");
  if (!request.body) throw new Error("no body");
  const reader = request.body.getReader();
  const dec = new TextDecoder();
  let n = 0, text = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    n += value.byteLength;
    if (n > max) { try { await reader.cancel(); } catch {} throw new Error("too large"); }
    text += dec.decode(value, { stream: true });
  }
  const obj = JSON.parse(text + dec.decode());
  if (!obj || typeof obj !== "object") throw new Error("not an object");
  return obj;
}

async function sha256Hex(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Comparison that does not finish early on the first wrong character. */
function timingSafeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

/** A paste often drags a BOM or a newline along; those hash to something else. */
const clean = (s) => (s || "").replace(/﻿/g, "").trim();

function bearer(request) {
  const h = request.headers.get("Authorization") || "";
  return h.toLowerCase().startsWith("bearer ") ? h.slice(7).trim() : "";
}

function clientIp(request) {
  return request.headers.get("CF-Connecting-IP") || "?";
}

/** 시도 횟수를 셀 때 "같은 곳" 의 단위. IPv6 는 한 집이 /64 를 통째로 가지므로 앞 네 덩어리로 묶는다. */
function sourceOf(ip) {
  const s = String(ip || "?");
  if (!s.includes(":")) return s;
  const [a, b] = s.split("::");
  const h = a ? a.split(":") : [];
  if (b !== undefined) {
    const t = b ? b.split(":") : [];
    while (h.length + t.length < 8) h.push("0");
    h.push(...t);
  }
  return h.slice(0, 4).map((x) => x.replace(/^0+(?=.)/, "").toLowerCase()).join(":") + "::/64";
}

const AUTH_TRIES = 10;            // 한 곳에서 15분 동안 틀릴 수 있는 횟수 (서로 다른 값 기준)
const AUTH_WINDOW_S = 900;
const SETUP_TRIES_ALL = 30;       // 2차 비밀번호는 전체를 합쳐 한 시간에 이만큼 (관리자 키를 아는 쪽만 닿는다)
const LOCKED_MSG = "비밀번호를 여러 번 틀려 잠겼습니다. 15분 뒤에 다시 해 주세요.";

/**
 * 관리자 키 · 2차 비밀번호 하나를 본다. { ok, locked }
 *
 * 전에는 틀려도 세지 않아 밖에서 끝없이 넣어 볼 수 있었다. 이제 자리를 먼저 잡고(INSERT … WHERE 개수 < 한도,
 * D1 이 한 줄로 처리한다) 그다음에 맞는지 본다 — 순서를 바꾸면 한꺼번에 천 개를 보내 한도를 비켜 갈 수 있다.
 * 같은 틀린 값을 되풀이하는 건 한 번으로 센다: 예전 키가 저장된 관리자 페이지는 요청 여러 개를 동시에 보낸다.
 * 적는 값은 비밀값을 섞은 해시라, 이 표만 봐서는 무엇을 넣었는지 알 수 없다.
 */
async function checkSecret(request, env, kind, header, secret) {
  const got = request.headers.get(header) || "";
  if (!secret || !got) return { ok: false, locked: false };
  const db = env.USAGE_DB;
  const src = sourceOf(clientIp(request));
  const right = timingSafeEqual(got, secret);
  const guess = (await sha256Hex(kind + "|" + secret + "|" + got)).slice(0, 32);
  const since = enrollCutoff(AUTH_WINDOW_S), hour = enrollCutoff(3600);
  const cur = await db.prepare(
    `SELECT (SELECT COUNT(*) FROM auth_tries WHERE src = ?1 AND kind = ?2 AND ok = 0 AND at >= ?3) AS n,
            (SELECT COUNT(*) FROM auth_tries WHERE kind = ?2 AND ok = 0 AND at >= ?4) AS every,
            (SELECT ok FROM auth_tries WHERE src = ?1 AND kind = ?2 AND guess = ?5) AS seen`)
    .bind(src, kind, since, hour, guess).first();
  if (cur.n >= AUTH_TRIES || (kind === "setup" && cur.every >= SETUP_TRIES_ALL)) return { ok: false, locked: true };
  if (right && cur.seen === 1) return { ok: true, locked: false };
  const put = await db.prepare(
    `INSERT INTO auth_tries (src, kind, guess, ok, at)
     SELECT ?1, ?2, ?5, 0, ?6
      WHERE (SELECT COUNT(*) FROM auth_tries WHERE src = ?1 AND kind = ?2 AND ok = 0 AND at >= ?3 AND guess <> ?5) < ?7
        AND (?2 <> 'setup' OR (SELECT COUNT(*) FROM auth_tries WHERE kind = ?2 AND ok = 0 AND at >= ?4) < ?8)
     ON CONFLICT (src, kind, guess) DO UPDATE SET at = excluded.at`)
    .bind(src, kind, since, hour, guess, nowIso(), AUTH_TRIES, SETUP_TRIES_ALL).run();
  if (!(put.meta && put.meta.changes)) return { ok: false, locked: true };
  if (!right) return { ok: false, locked: false };
  await db.prepare("UPDATE auth_tries SET ok = 1 WHERE src = ? AND kind = ? AND guess = ?").bind(src, kind, guess).run();
  await db.prepare("DELETE FROM auth_tries WHERE at < ?").bind(enrollCutoff(30 * 86400)).run().catch(() => {});
  return { ok: true, locked: false };
}

async function ticketOk(ticket, env) {
  const t = clean(ticket);
  if (!t) return false;
  const got = await sha256Hex(t);
  const want = (env.TICKET_HASHES || "").split(",").map((h) => h.trim().toLowerCase()).filter(Boolean);
  for (const h of want) if (timingSafeEqual(got, h)) return true;
  return false;
}

/**
 * Bearer 토큰 하나를 검사해 그 토큰의 등록 기록을 돌려준다.
 *
 * /key 가 인라인으로 하던 것과 같은 검사다. /usage 와 /catalog 도 같은 문을
 * 써야 하는데, 검사를 복사해두면 한쪽만 고쳐지는 날이 온다. 사용량 행에
 * 붙는 user/machine 도 여기서 나온다 — 앱이 자기 이름을 주장하게 두면
 * 남의 팀에 비용을 떠넘길 수 있으니, 신원은 토큰에서만 읽는다.
 */
async function tokenRecord(request, env) {
  const token = bearer(request);
  if (!token) return { ok: false, status: 401, error: "token required" };
  const tokenId = (await sha256Hex(token)).slice(0, 16);
  let raw, cut;
  try {
    [raw, cut] = await Promise.all([env.NB_TOKENS.get(`tok:${tokenId}`), isRevoked(env, tokenId)]);
  } catch {
    // 끊겼는지 확인할 수 없으면 들여보내지 않는다. 앱은 이 답(503)을 "잠시 뒤 다시" 로 읽고 가진 사본으로 돈다.
    return { ok: false, status: 503, error: "try again later" };
  }
  if (!raw) return { ok: false, status: 401, error: "invalid token" };
  const rec = JSON.parse(raw);
  if (cut || rec.revoked || !timingSafeEqual(rec.token, token)) {
    return { ok: false, status: 401, error: "revoked token" };
  }
  return { ok: true, rec, tokenId };
}

/**
 * 끊긴 출입증인가 — 원본은 D1 의 token_state 다.
 *
 * 전에는 끊김 표시가 KV 출입증 기록 안에 있었고, 키를 받아 갈 때마다 횟수를 적으려고 그 기록 전체를 읽어
 * 다시 썼다. KV 는 다른 지역에서 1분까지 옛 값을 보여 주므로, 끊은 직후 앱이 켜지면 끊기 전 기록이 되쓰여
 * 끊은 PC 가 되살아났다(2026-12-29 점검). 그래서 끊김은 늦게 보이는 일이 없는 D1 에 두고, 횟수·마지막 실행도
 * 그 표로 옮겼다. **KV 출입증 기록은 발급과 끊기에서만 쓴다 — 다른 곳에서 다시 쓰지 말 것.**
 */
async function isRevoked(env, tokenId) {
  const r = await env.USAGE_DB.prepare("SELECT revoked_at FROM token_state WHERE token_id = ?").bind(tokenId).first();
  return Boolean(r && r.revoked_at);
}

// ---------------------------------------------------------------- enrollment
async function handleEnroll(request, env) {
  // 값이 없으면 닫힌 것이다. 전에는 열린 것으로 봐서, 설정 한 줄이 빠지면 옛 키로 등록이 열릴 뻔했다.
  if (env.ENROLL_OPEN !== "1") {
    return json({ ok: false, error: "enrollment is closed" }, 423);
  }
  let body;
  try {
    body = await readJson(request);
  } catch {
    return json({ ok: false, error: "bad request" }, 400);
  }
  const user = String(body.user || "unknown").slice(0, 64);
  const machine = String(body.machine || "unknown").slice(0, 64);
  const version = String(body.app_version || "").slice(0, 32);
  const ip = clientIp(request);

  // Slow down anyone hammering the one route reachable without a credential.
  const failKey = `fail:${ip}`;
  const fails = parseInt((await env.NB_TOKENS.get(failKey)) || "0", 10);
  if (fails >= 10) {
    return json({ ok: false, error: "too many attempts, try later" }, 429);
  }

  if (!(await ticketOk(body.ticket, env))) {
    await env.NB_TOKENS.put(failKey, String(fails + 1), { expirationTtl: 600 });
    return json({ ok: false, error: "ticket not accepted" }, 403);
  }

  // 관리자가 끊은 PC 는 티켓으로 되돌아오지 못한다 — 다시 쓰려면 승인을 받아야 한다.
  // 이게 없으면 평문 키가 아직 남은 PC 는 끊겨도 다음 실행에 새 출입증을 받아 갔다.
  const prev = JSON.parse((await env.NB_TOKENS.get(`ident:${(await sha256Hex(`${user}|${machine}`)).slice(0, 16)}`)) || "null");
  if (prev && (prev.revoked || await isRevoked(env, prev.token_id))) {
    return json({ ok: false, error: "this PC was cut off - ask the admin to approve it" }, 403);
  }

  const t = await issueToken(env, user, machine, version, {});
  return json({ ok: true, token: t.token, token_id: t.token_id, reused: t.reused });
}

/**
 * 한 PC 에 출입증 하나. 같은 사람·같은 PC 이름이면 쓰던 걸 그대로 돌려준다 —
 * 재설치할 때마다 새로 찍으면 PC 목록과 사용량이 매번 다른 줄로 갈라진다.
 * 끊긴(revoked) 출입증은 되살리지 않고 새로 만든다.
 */
async function issueToken(env, user, machine, version, extra) {
  const ident = (await sha256Hex(`${user}|${machine}`)).slice(0, 16);
  const existing = await env.NB_TOKENS.get(`ident:${ident}`);
  if (existing) {
    const rec = JSON.parse(existing);
    if (!rec.revoked && !(await isRevoked(env, rec.token_id))) {
      return { token: rec.token, token_id: rec.token_id, reused: true };
    }
  }
  const raw = crypto.getRandomValues(new Uint8Array(24));
  const token = "nbt_" + [...raw].map((b) => b.toString(16).padStart(2, "0")).join("");
  const tokenId = (await sha256Hex(token)).slice(0, 16);
  const rec = {
    token, token_id: tokenId, ident, user, machine,
    app_version: version, issued_at: new Date().toISOString().slice(0, 19),
    calls: 0, revoked: false, ...(extra || {}),
  };
  await env.NB_TOKENS.put(`tok:${tokenId}`, JSON.stringify(rec));
  await env.NB_TOKENS.put(`ident:${ident}`, JSON.stringify(rec));
  return { token, token_id: tokenId, reused: false };
}

// ------------------------------------------------------ enrolment by approval
/**
 * 새 PC 는 관리자 승인으로 들어온다.
 *
 * 티켓 등록은 "예전에 나눠준 OpenAI 키" 를 입장권으로 받았다. 그 키는 70대에 몇 달씩
 * 평문으로 깔려 있었고 퇴사자 PC 에도 남아 있으니, 창구를 열어두는 한 누구든 집에서
 * PC 를 등록해 지금 키를 받아갈 수 있었다. 이 길은 새 PC 에 비밀을 하나도 보내지
 * 않는다: 앱이 요청을 올리면 그 PC 화면에 4자리 번호가 뜨고, 관리자가 그 번호를
 * 관리자 페이지에 넣어야 출입증이 나간다.
 *
 * 번호는 관리자 페이지에 **표시하지 않는다.** 표시하면 "그 PC 화면을 보고 맞는지
 * 확인했다" 는 증명이 사라지고, 비슷한 이름으로 끼어든 요청을 실수로 승인하게 된다.
 * 요청 id(req_id)는 요청한 앱만 아는 128비트 값이라, 승인된 출입증은 그 앱만 받아간다.
 *
 * KV 가 아니라 D1 에 둔다 — KV 는 다른 지역에서 쓴 값이 1분까지 늦게 보일 수 있어,
 * 방금 올라온 요청을 관리자가 못 찾는 일이 생긴다.
 */
const ENROLL_TTL_S = 3600;
const enrollCutoff = (sec = ENROLL_TTL_S) =>
  new Date(Date.now() - sec * 1000).toISOString().slice(0, 19);
const hex = (n) => [...crypto.getRandomValues(new Uint8Array(n))]
  .map((b) => b.toString(16).padStart(2, "0")).join("");

async function handleEnrollRequest(request, env) {
  const ip = clientIp(request);
  const db = env.USAGE_DB;

  // 일주일 지난 요청은 치운다. 실패해도 요청 자체는 받는다.
  await db.prepare("DELETE FROM enroll_requests WHERE created_at < ?")
    .bind(enrollCutoff(7 * 86400)).run().catch(() => {});
  // 인증 없이 닿는 길이라 쏟아붓기만 막는다. 정상 PC 는 요청 하나를 한 시간 동안 다시 쓴다.
  // 사무실 PC 들은 공인 IP 하나를 같이 쓰므로 너무 빡빡하면 신규 여러 대를 한 번에 못 받는다.
  const last = (await db.prepare("SELECT ip, status, created_at FROM enroll_requests WHERE created_at >= ?")
    .bind(enrollCutoff()).all()).results || [];
  const src = sourceOf(ip), tenMin = enrollCutoff(600);
  const mine = last.filter((r) => sourceOf(r.ip) === src);
  if (mine.filter((r) => r.created_at >= tenMin).length >= 20
      || mine.filter((r) => r.status === "pending").length >= 60) {
    return json({ ok: false, error: "too many requests, try later" }, 429);
  }
  // 전체 상한은 표가 끝없이 자라지 않게 하는 용도다. 낮게 잡으면 요청이 몰렸을 때 진짜 새 PC 가
  // 번호를 못 받는다 — 승인은 번호로 하니 목록이 길어져도 일에는 지장이 없다. 한 곳이 60개까지라 혼자 못 채운다.
  if (last.filter((r) => r.status === "pending").length >= 300) {
    return json({ ok: false, error: "too many pending requests" }, 429);
  }
  let body;
  try { body = await readJson(request); } catch { return json({ ok: false, error: "bad request" }, 400); }
  const user = String(body.user || "unknown").slice(0, 64);
  const machine = String(body.machine || "unknown").slice(0, 64);
  const version = String(body.app_version || "").slice(0, 32);

  // 대기 중인 요청끼리는 번호가 겹치지 않게 한다 (D1 이라 바로 보인다).
  let code = "";
  for (let i = 0; i < 30 && !code; i++) {
    const c = String(1000 + (crypto.getRandomValues(new Uint32Array(1))[0] % 9000));
    const dup = await db.prepare(
      "SELECT 1 AS x FROM enroll_requests WHERE code = ? AND status = 'pending' AND created_at >= ?")
      .bind(c, enrollCutoff()).first();
    if (!dup) code = c;
  }
  if (!code) return json({ ok: false, error: "try again" }, 503);

  const reqId = hex(16);
  await db.prepare(
    `INSERT INTO enroll_requests (req_id, code, user, machine, app_version, ip, created_at, status)
     VALUES (?,?,?,?,?,?,?, 'pending')`)
    .bind(reqId, code, user, machine, version, ip, nowIso()).run();
  return json({ ok: true, req_id: reqId, code, expires_in: ENROLL_TTL_S });
}

async function handleEnrollPoll(request, env) {
  let body;
  try { body = await readJson(request); } catch { return json({ ok: false, error: "bad request" }, 400); }
  const reqId = String(body.req_id || "");
  if (!/^[0-9a-f]{32}$/.test(reqId)) return json({ ok: false, error: "bad request" }, 400);
  const db = env.USAGE_DB;
  const row = await db.prepare("SELECT * FROM enroll_requests WHERE req_id = ?").bind(reqId).first();
  if (!row) return json({ ok: true, status: "unknown" });
  if (row.status === "pending") {
    return json({ ok: true, status: row.created_at < enrollCutoff() ? "expired" : "pending" });
  }
  if (row.status === "approved" && row.token) {
    // 한 번만 내준다. 받아간 뒤엔 D1 에 출입증이 남지 않는다.
    await db.prepare("UPDATE enroll_requests SET token = NULL, picked_up_at = ? WHERE req_id = ?")
      .bind(nowIso(), reqId).run();
    return json({ ok: true, status: "approved", token: row.token, token_id: row.token_id });
  }
  return json({ ok: true, status: row.status === "approved" ? "picked_up" : row.status });
}

// ------------------------------------------------------------ provider keys
/**
 * 앱이 쓰는 이미지 키 전부.
 *
 * 예전엔 OpenAI 키만 여기 있었고 나머지(Studio·시드림·Vertex 키 파일)는 PC 환경변수에
 * 평문으로 깔려 있었다 — `echo %키%` 한 줄이면 보였고, 그 PC 에서 켜는 모든 프로그램이
 * 물려받았다. 이제 키는 전부 여기 있고, 앱은 켤 때 받아 메모리에만 둔다. 생성은 여전히
 * 앱이 프로바이더로 직접 한다 — 이건 키를 나눠줄 뿐 중계하지 않는다.
 *
 * Vertex 는 서비스 계정 비밀키(만료 없음)를 내주지 않는다. 그걸로 만든 1시간짜리
 * 액세스 토큰만 나간다.
 */
function vertexSa(env) {
  try {
    const sa = JSON.parse(env.VERTEX_SA || "");
    if (sa && sa.client_email && sa.private_key) return sa;
  } catch {}
  return null;
}

// 격리(isolate) 안에서 먼저 재사용하고, 없으면 KV 를 본다. 15분 넘게 남은 것만 쓴다 —
// 앱의 google-auth 는 만료 3분 45초 전부터 "이미 만료" 로 보고 거부한다.
let _vxMem = null;

async function vertexToken(env) {
  const now = Math.floor(Date.now() / 1000);
  const fresh = (c) => c && c.token && c.exp - now > 900;
  if (fresh(_vxMem)) return _vxMem;
  try {
    const c = await env.NB_TOKENS.get("vx:token", "json");
    if (fresh(c)) { _vxMem = c; return c; }
  } catch {}
  const sa = vertexSa(env);
  if (!sa) throw new Error("vertex not configured");
  const t = await saAccessToken(sa.client_email, sa.private_key,
    "https://www.googleapis.com/auth/cloud-platform");
  const c = { token: t.token, exp: now + Math.max(120, (t.expires_in || 3600) - 60) };
  _vxMem = c;
  try {
    await env.NB_TOKENS.put("vx:token", JSON.stringify(c),
      { expirationTtl: Math.max(60, c.exp - now) });
  } catch {}
  return c;
}

/** 지금 키와 예전 키의 해시. 앱은 이걸로 PC 에 남은 평문 사본이 "우리 것" 인지
 *  알아보고 지운다 — 이름만 보고 지우면 남의 프로그램이 쓰는 같은 이름의 키를 날린다. */
async function knownKeyHashes(env) {
  const out = new Set();
  for (const src of [env.TICKET_HASHES, env.RETIRED_KEY_HASHES]) {
    for (const h of String(src || "").split(",")) {
      const v = h.trim().toLowerCase();
      if (/^[0-9a-f]{64}$/.test(v)) out.add(v);
    }
  }
  for (const k of [env.OPENAI_KEY, env.STUDIO_KEY, env.ARK_KEY, env.BFL_KEY, env.RECRAFT_KEY, env.IDEOGRAM_KEY,
                   env.META_KEY]) {
    if (clean(k)) out.add(await sha256Hex(clean(k)));
  }
  return [...out];
}

async function keyBundle(env) {
  const id = async (k) => (clean(k) ? (await sha256Hex(clean(k))).slice(0, 12) : "");
  let vertex = null;
  const sa = vertexSa(env);
  if (sa) {
    vertex = {
      project: env.VERTEX_PROJECT || sa.project_id || "",
      location: env.VERTEX_LOCATION || "global",
      sa_email: sa.client_email,
    };
    try {
      const t = await vertexToken(env);
      vertex.token = t.token;
      vertex.expires_in = t.exp - Math.floor(Date.now() / 1000);
    } catch (e) {
      // 출입증을 못 만들어도 나머지 키는 나간다. 앱은 나중에 /vertex-token 으로 다시 받는다.
      vertex.error = String((e && e.message) || e).slice(0, 160);
    }
  }
  return {
    v: 2,
    // 옛 앱은 모르는 이름을 읽지 않는다. 없는 키는 "" 로 나가고, 앱은 그 모델을 잠가 보인다.
    keys: { openai: clean(env.OPENAI_KEY), studio: clean(env.STUDIO_KEY), ark: clean(env.ARK_KEY),
            bfl: clean(env.BFL_KEY), recraft: clean(env.RECRAFT_KEY), ideogram: clean(env.IDEOGRAM_KEY),
            meta: clean(env.META_KEY) },
    key_ids: { openai: await id(env.OPENAI_KEY), studio: await id(env.STUDIO_KEY),
               ark: await id(env.ARK_KEY), bfl: await id(env.BFL_KEY),
               recraft: await id(env.RECRAFT_KEY), ideogram: await id(env.IDEOGRAM_KEY),
               meta: await id(env.META_KEY) },
    vertex,
    known_hashes: await knownKeyHashes(env),
  };
}

async function handleVertexToken(request, env) {
  const g = await tokenRecord(request, env);
  if (!g.ok) return json({ ok: false, error: g.error }, g.status);
  try {
    const t = await vertexToken(env);
    return json({ ok: true, token: t.token, expires_in: t.exp - Math.floor(Date.now() / 1000) });
  } catch (e) {
    return json({ ok: false, error: String((e && e.message) || e).slice(0, 160) }, 503);
  }
}

// ----------------------------------------------------------------- key issue
/**
 * Hand back the current provider key to a machine that proves it already has
 * one we recognise.
 *
 * The trade this makes: the key ends up on every machine, so it can be copied.
 * What it buys is that rotating it stops being a visit to 70 desks — change it
 * here and every app picks the new one up the next time it starts. That turns
 * "someone left the company" from a week of work into a one-line edit, which is
 * the thing that actually went wrong.
 *
 * TICKET_HASHES holds the hash of every key that may ask: the retired one to
 * begin with, plus each key that has since been issued, so a machine can always
 * present whatever it currently holds.
 */
async function handleKey(request, env, ctx) {
  // A personal token, not the raw ticket.
  //
  // Handing the key to whoever presents the retired key would promote that key
  // from harmless to as valuable as the real one — and it has been sitting on
  // ~70 machines for months, including ones belonging to people who have since
  // left. A token is issued once, during enrollment, and can be revoked for one
  // machine without touching anyone else. Once enrollment is closed, a leaked
  // ticket is worth nothing.
  const g = await tokenRecord(request, env);
  if (!g.ok) return json({ ok: false, error: g.error }, g.status);
  const tokenId = g.tokenId;
  if (!env.OPENAI_KEY) {
    return json({ ok: false, error: "no key configured" }, 503);
  }

  // The client sends its app_version alongside the fetch; recording it turns
  // the admin list into a live "which build is each machine on" roster —
  // exactly what a staged rollout needs to see who is lagging.
  let ver = "", host = "", want = 1;
  try {
    const b = await readJson(request);
    ver = String(b.app_version || "").slice(0, 32);
    host = String(b.machine || "").trim().slice(0, 64);
    want = Number(b.v) || 1;
  } catch {}

  // 지금 컴퓨터 이름. 앱은 켤 때마다 이 요청에 platform.node() 를 실어 보낸다.
  // 토큰에 박힌 이름은 처음 등록할 때 것이라, PC 이름을 바꿔도 관리자 페이지엔
  // 옛 이름만 남았다. 여기 적어 두면 리포트가 "새 이름 (처음 이름)" 으로 보여준다.
  // 표시용일 뿐이다 — 비용 귀속과 무관하고, 토큰이 증명한 그 PC 의 이름만 바뀐다.
  // 이름이 그대로면 쓰지 않는다(켤 때마다 쓰기가 생기지 않게).
  if (host) {
    ctx.waitUntil(env.USAGE_DB.prepare(
      `INSERT INTO pc_names (token_id, name, updated_at) VALUES (?,?,?)
       ON CONFLICT(token_id) DO UPDATE SET name=excluded.name, updated_at=excluded.updated_at
        WHERE pc_names.name <> excluded.name`)
      .bind(tokenId, host, nowIso()).run().catch(() => {}));
  }

  // Who collected it and when — the only trail there is once a key is out.
  // Through waitUntil: a promise left running loose is killed the moment the
  // response goes out, and the record silently never lands.
  // Into D1, never back into the KV token record - see isRevoked().
  ctx.waitUntil(env.USAGE_DB.prepare(
    `INSERT INTO token_state (token_id, key_fetches, last_key_fetch, last_ip, app_version) VALUES (?,1,?,?,?)
     ON CONFLICT(token_id) DO UPDATE SET key_fetches = token_state.key_fetches + 1,
       last_key_fetch = excluded.last_key_fetch, last_ip = excluded.last_ip,
       app_version = CASE WHEN excluded.app_version <> '' THEN excluded.app_version ELSE token_state.app_version END`)
    .bind(tokenId, nowIso(), clientIp(request), ver).run().catch(() => {}));

  const out = {
    ok: true,
    key: env.OPENAI_KEY,
    key_id: (await sha256Hex(env.OPENAI_KEY)).slice(0, 12),
  };
  // 옛 앱(v1)은 OpenAI 키만 받는다. 나머지 키는 그걸 쓸 줄 아는 앱에만 보낸다 —
  // 읽지도 않을 앱에 키를 실어 보낼 이유가 없다.
  if (want >= 2) Object.assign(out, await keyBundle(env));
  return json(out);
}

// --------------------------------------------------------------------- proxy
async function handleProxy(request, env, ctx, path) {
  const g = await tokenRecord(request, env);
  if (!g.ok) return json({ error: { message: "NanoBanana token: " + g.error, code: "invalid_token" } }, g.status);
  const tokenId = g.tokenId;

  const headers = new Headers();
  headers.set("Authorization", "Bearer " + env.OPENAI_KEY);
  const ct = request.headers.get("Content-Type");
  if (ct) headers.set("Content-Type", ct);

  const isGet = request.method === "GET";
  const init = { method: request.method, headers };
  if (!isGet) {
    init.body = request.body;
    // Required whenever the body is a stream rather than a buffer. Without it
    // the runtime refuses the request outright.
    init.duplex = "half";
  }
  const upstream = new Request(UPSTREAM + path, init);

  const res = await fetch(upstream);

  // Counting is bookkeeping — it must not delay the image on its way back.
  ctx.waitUntil(env.USAGE_DB.prepare(
    `INSERT INTO token_state (token_id, calls, last_used) VALUES (?,1,?)
     ON CONFLICT(token_id) DO UPDATE SET calls = token_state.calls + 1, last_used = excluded.last_used`)
    .bind(tokenId, nowIso()).run().catch(() => {}));

  // Stream the body rather than reading it: a 15MB image never lands in memory
  // and the CPU budget stays untouched.
  const out = new Headers();
  const passthrough = ["content-type", "content-length", "x-request-id"];
  for (const k of passthrough) {
    const v = res.headers.get(k);
    if (v) out.set(k, v);
  }
  return new Response(res.body, { status: res.status, headers: out });
}

// --------------------------------------------------------------------- admin
/**
 * 팀·프로젝트를 **바꾸는** 동작에만 걸리는 2차 잠금.
 *
 * 관리자 키 하나로 조회와 변경을 같이 열어두면, 화면을 띄워둔 채 자리를 비운
 * 사이에 목록이 바뀔 수 있다. 목록이 바뀌면 누가 무엇을 고를 수 있는지가 바뀌고,
 * 그건 집계 전체에 영향을 준다. 조회는 그대로 두고 쓰기만 한 번 더 묻는다.
 *
 * 화면에서만 막으면 소용없다 — 관리자 키를 아는 사람은 요청을 직접 보낼 수 있다.
 * 그래서 서버가 판단한다. SETUP_KEY 가 없으면 잠긴 것으로 본다(열어두지 않는다).
 */
const NEED_SETUP = { ok: false, need_setup: true, error: "변경 비밀번호가 필요합니다" };

async function handleAdmin(request, env, path) {
  let adm, set;
  try {
    adm = await checkSecret(request, env, "admin", "X-Admin-Key", env.ADMIN_KEY);
    // 관리자 키가 맞을 때만 2차 비밀번호를 본다 — 밖에서 두 번째 것을 따로 시험해 볼 수 없게.
    set = adm.ok ? await checkSecret(request, env, "setup", "X-Setup-Key", env.SETUP_KEY) : { ok: false };
  } catch {
    return json({ ok: false, error: "잠시 뒤 다시 해 주세요 (데이터베이스 응답 없음)" }, 503);
  }
  if (adm.locked) return json({ ok: false, locked: true, error: LOCKED_MSG }, 429);
  if (!adm.ok) return json({ ok: false, error: "admin key required" }, 403);
  const needSetup = () => (set.locked
    ? json({ ok: false, need_setup: true, locked: true, error: LOCKED_MSG }, 429) : json(NEED_SETUP, 403));
  if (path === "/admin/tokens") {
    const list = await env.NB_TOKENS.list({ prefix: "tok:" });
    // 지금 PC 이름 (켤 때마다 /key 가 적는다). 표시용 — 처음 등록한 이름은 그대로 둔다.
    const now = {};
    try {
      const r = await env.USAGE_DB.prepare("SELECT token_id, name FROM pc_names").all();
      for (const x of r.results || []) now[x.token_id] = x.name;
    } catch {}
    // 평문 키 정리 상태 (/report). 행이 없으면 아직 새 버전으로 켜지지 않은 PC.
    const plain = {};
    try {
      const r = await env.USAGE_DB.prepare("SELECT token_id, left_json, checked_at FROM pc_plain").all();
      for (const x of r.results || []) {
        let l = [];
        try { l = JSON.parse(x.left_json) || []; } catch {}
        plain[x.token_id] = { left: l, at: x.checked_at };
      }
    } catch {}
    // 끊김 · 횟수 · 마지막 실행의 원본 (isRevoked 참고). KV 기록에 남은 횟수는 2026-12 이전에 센 것이라 더한다.
    // 못 읽으면 목록을 내지 않는다 — 끊은 PC 를 '사용 중' 으로 보여 주면 안 된다.
    const state = {};
    for (const x of (await env.USAGE_DB.prepare("SELECT * FROM token_state").all()).results || []) state[x.token_id] = x;
    const rows = [];
    for (const k of list.keys) {
      const v = await env.NB_TOKENS.get(k.name);
      if (!v) continue;
      const r = JSON.parse(v);
      const st = state[r.token_id] || {};
      rows.push({
        token_id: r.token_id, user: r.user, machine: r.machine,
        current_name: now[r.token_id] || "",
        issued_at: r.issued_at, last_used: st.last_used || r.last_used || null,
        calls: (r.calls || 0) + (st.calls || 0),
        revoked: Boolean(r.revoked || st.revoked_at), revoked_at: st.revoked_at || r.revoked_at || null,
        approved_at: r.approved_at || null,
        app_version: st.app_version || r.app_version || "",
        key_fetches: (r.key_fetches || 0) + (st.key_fetches || 0),
        last_key_fetch: st.last_key_fetch || r.last_key_fetch || null,
        last_ip: st.last_ip || r.last_ip || null,
        plain_left: plain[r.token_id] ? plain[r.token_id].left : null,
        plain_checked_at: plain[r.token_id] ? plain[r.token_id].at : null,
      });
    }
    rows.sort((a, b) => (a.issued_at < b.issued_at ? -1 : 1));
    return json({ ok: true, count: rows.length, tokens: rows });
  }
  // ---- 새 PC 승인 ------------------------------------------------------------
  if (path === "/admin/enroll" && request.method === "GET") {
    const db = env.USAGE_DB;
    // 번호(code)는 내보내지 않는다 — handleEnrollRequest 주석 참고.
    const p = await db.prepare(
      `SELECT req_id, user, machine, app_version, ip, created_at FROM enroll_requests
        WHERE status = 'pending' AND created_at >= ? ORDER BY created_at DESC`)
      .bind(enrollCutoff()).all();
    const d = await db.prepare(
      `SELECT req_id, user, machine, status, token_id, decided_at, picked_up_at FROM enroll_requests
        WHERE status <> 'pending' AND decided_at >= ? ORDER BY decided_at DESC LIMIT 20`)
      .bind(enrollCutoff(86400)).all();
    return json({ ok: true, pending: p.results || [], recent: d.results || [] });
  }
  if (path === "/admin/enroll/approve" && request.method === "POST") {
    if (!set.ok) return needSetup();
    let b;
    try { b = await readJson(request, 65536); } catch { return json({ ok: false, error: "bad request" }, 400); }
    const code = String(b.code || "").replace(/\D/g, "");
    if (code.length !== 4) return json({ ok: false, error: "번호 4자리를 넣어 주세요" }, 400);
    const db = env.USAGE_DB;
    const hit = (await db.prepare(
      "SELECT * FROM enroll_requests WHERE code = ? AND status = 'pending' AND created_at >= ? LIMIT 2")
      .bind(code, enrollCutoff()).all()).results || [];
    // 두 PC 가 거의 동시에 요청하면 같은 번호를 받을 수 있다. 어느 쪽인지 모르니 승인하지 않는다.
    if (hit.length > 1) {
      return json({ ok: false, error: "같은 번호를 받은 PC 가 둘입니다. 둘 다 거절한 뒤, 쓰려는 PC 에서 앱을 "
        + "다시 켜 새 번호를 받으세요." }, 409);
    }
    const row = hit[0];
    if (!row) {
      return json({ ok: false, error: "그 번호로 기다리는 PC 가 없습니다. 번호를 다시 확인하고, "
        + "1시간이 지났으면 그 PC 에서 앱을 다시 켜 새 번호를 받으세요." }, 404);
    }
    const who = { user: row.user, machine: row.machine, created_at: row.created_at, ip: row.ip };
    // 먼저 누구인지 보여주고, 확인을 받은 뒤에만 출입증을 만든다.
    // 같은 이름의 PC 가 이미 쓰는 중이면 그것도 알린다 — 승인하면 그 PC 의 출입증을 같이 쓰게 되므로,
    // 재설치가 아니라 남이 이름을 맞춰 넣은 것이면 여기서 걸러야 한다.
    if (!b.confirm) {
      const ex = JSON.parse((await env.NB_TOKENS.get(
        `ident:${(await sha256Hex(`${row.user}|${row.machine}`)).slice(0, 16)}`)) || "null");
      let existing = null;
      if (ex && !ex.revoked) {
        const st = await db.prepare("SELECT * FROM token_state WHERE token_id = ?").bind(ex.token_id).first() || {};
        if (!st.revoked_at) {
          existing = { last_seen: st.last_key_fetch || ex.last_key_fetch || ex.issued_at,
                       last_ip: st.last_ip || ex.last_ip || "" };
        }
      }
      return json({ ok: true, preview: true, ...who, existing });
    }
    const t = await issueToken(env, row.user, row.machine, row.app_version,
      { approved_at: nowIso(), approved_ip: clientIp(request) });
    await db.prepare(
      `UPDATE enroll_requests SET status = 'approved', token = ?, token_id = ?, decided_at = ?
        WHERE req_id = ? AND status = 'pending'`)
      .bind(t.token, t.token_id, nowIso(), row.req_id).run();
    return json({ ok: true, ...who, token_id: t.token_id, reused: t.reused });
  }
  if (path === "/admin/enroll/deny" && request.method === "POST") {
    if (!set.ok) return needSetup();
    let b;
    try { b = await readJson(request, 65536); } catch { return json({ ok: false, error: "bad request" }, 400); }
    await env.USAGE_DB.prepare(
      "UPDATE enroll_requests SET status = 'denied', decided_at = ? WHERE req_id = ? AND status = 'pending'")
      .bind(nowIso(), String(b.req_id || "")).run();
    return json({ ok: true });
  }
  // ---- 사용량 조회 / 설정 (전부 관리자 키) --------------------------------
  if (path === "/admin/fx") {
    if (new URL(request.url).searchParams.get("refresh") === "1") {
      const r = await fetchFxRate(env);
      if (!r.ok) return json({ ok: false, error: r.error });
    }
    const cur = await latestFx(env);
    return json({ ok: true, day: cur && cur.day, usd_krw: cur && cur.usd_krw });
  }
  if (path === "/admin/usage") {
    return json(await handleAdminUsage(new URL(request.url), env));
  }
  // 입력한 비밀번호가 맞는지만 본다. 틀린 걸 나중에 버튼 눌렀을 때 알게 하면
  // 무엇이 문제인지(키인지 비번인지) 구분이 안 된다.
  if (path === "/admin/setup-check" && request.method === "POST") {
    return set.ok ? json({ ok: true }) : needSetup();
  }
  if (path === "/admin/catalog") {
    return json(await handleCatalog(env, true));   // 보관된 것까지 (되살리기용)
  }
  /**
   * "지금 잘 돌아가고 있나" 한 줄.
   *
   * 집계가 조용히 멈추는 경우가 진짜 문제다 — 화면엔 숫자가 그대로 떠 있어서
   * 며칠 지나서야 알아챈다. 그래서 (1) 시트 동기화가 마지막으로 돈 시각과
   * (2) 사용량이 마지막으로 들어온 시각을 같이 보여준다.
   * 시각 비교는 서버 시간(now)을 같이 내려 클라이언트 시계와 무관하게 한다.
   */
  if (path === "/admin/health") {
    const now = nowIso();
    const today = now.slice(0, 10);
    const sync = await env.USAGE_DB.prepare(
      "SELECT at, ok, detail, changed_at FROM sync_state WHERE id='sheet'").first();
    // created_at 은 워커가 넣을 때 찍으므로 가장 나중에 들어온 행이 곧 마지막 기록이다.
    // 날짜로 훑으면 화면을 열 때마다 1만 행을 읽는다. rowid 끝에서 한 행만 본다.
    const recent = await env.USAGE_DB.prepare(
      "SELECT created_at AS last_at FROM usage_events ORDER BY rowid DESC LIMIT 1").first();
    const td = await env.USAGE_DB.prepare(
      `SELECT COUNT(*) AS rows_n, COALESCE(SUM(images),0) AS images
         FROM usage_events WHERE day = ?`).bind(today).first();
    const fx = await latestFx(env);
    return json({
      ok: true, now,
      sync: sync || null,
      usage: { last_at: (recent && recent.last_at) || null,
               today_images: (td && td.images) || 0,
               today_rows: (td && td.rows_n) || 0 },
      fx: fx ? { day: fx.day, usd_krw: fx.usd_krw } : null,
    });
  }
  // 구글 시트에서 팀/프로젝트를 끌어온다. 크론이 하루 한 번 돌지만, 시트를
  // 방금 고치고 바로 반영하고 싶을 때가 있어서 버튼도 둔다.
  if (path === "/admin/sync") {
    if (request.method === "POST") {
      if (!set.ok) return needSetup();
      // 버튼으로 부른 건 force — 내용이 그대로여도 목록을 시트대로 다시 맞춘다.
      let b = {};
      try { b = await readJson(request, 65536); } catch {}
      return json(await syncSheetsSafe(env, b.force !== false));
    }
    const r = await env.USAGE_DB.prepare(
      "SELECT at, ok, detail, changed_at FROM sync_state WHERE id='sheet'").first();
    return json({ ok: true, last: r || null });
  }
  // 팀·프로젝트 추가/수정. active=0 은 삭제가 아니라 **보관**이다 — 앱 목록에서만
  // 사라지고 과거 사용량 행과 이름은 그대로 남아 리포트에 계속 나온다.
  // 끝난 프로젝트의 지난 비용이 안 보이면 그건 집계가 아니라 구멍이다.
  if (path === "/admin/team" && request.method === "POST") {
    if (!set.ok) return needSetup();
    let b; try { b = await readJson(request, 65536); } catch { return json({ ok: false, error: "bad request" }, 400); }
    const id = slug(b.id || b.name);
    if (!id) return json({ ok: false, error: "name required" }, 400);
    if (b.delete) return json(await dropCatalogRow(env, "teams", "team_id", id));
    await env.USAGE_DB.prepare(
      `INSERT INTO teams (id, name, active, created_at) VALUES (?,?,?,?)
       ON CONFLICT(id) DO UPDATE SET name=excluded.name, active=excluded.active`)
      .bind(id, String(b.name || id).slice(0, 64), b.active === false ? 0 : 1, nowIso()).run();
    return json({ ok: true, id });
  }
  if (path === "/admin/project" && request.method === "POST") {
    if (!set.ok) return needSetup();
    let b; try { b = await readJson(request, 65536); } catch { return json({ ok: false, error: "bad request" }, 400); }
    // 손으로 추가할 때도 **시트 동기화와 같은 규칙**으로 id 를 만든다 — 건 번호.
    // 예전엔 여기만 이름 슬러그를 써서, 같은 [26P53] 건이 손으로 넣은 것
    // (26p53-어쩌고)과 시트에서 온 것(26p53) 두 줄로 갈라져 비용이 쪼개졌다.
    // 이미 있는 행을 가리킬 때(보관·되살리기·삭제)는 받은 id 를 그대로 쓴다.
    // PJ id 는 대문자라 slug 를 거치면 pj-… 라는 없는 행이 새로 생긴다.
    const rawId = String(b.id || "").trim();
    const id = rawId ? (PJ_RE.test(rawId) ? rawId : slug(rawId)) : projectKey(b.name);
    if (!id) return json({ ok: false, error: "name required" }, 400);
    if (b.delete) return json(await dropCatalogRow(env, "projects", "project_id", id));
    if (!rawId) {
      // 이 번호는 이미 시트의 PJ id 로 옮겨졌다. 여기서 새로 만들면 목록엔 두 줄이
      // 보이는데 사용량은 별칭을 따라 PJ 쪽으로만 들어가, 이 줄은 영원히 0 이 된다.
      let a = null;
      try {
        // 이미 같은 id 의 행이 있으면(번호를 다시 쓴 새 건) 그 행을 고치는 것이라 막지 않는다.
        a = await env.USAGE_DB.prepare(
          `SELECT project_id FROM project_aliases
            WHERE alias=? AND alias NOT IN (SELECT id FROM projects)`).bind(id).first();
      } catch {}
      if (a) {
        return json({ ok: false, error: "이 번호는 이미 시트의 " + a.project_id +
                      " 프로젝트로 옮겨졌습니다. 시트에서 관리해 주세요." }, 409);
      }
    }
    // 팀은 선택이다. 한 건을 여러 팀이 같이 하는 게 정상이라, 프로젝트에 팀을
    // 하나 박으면 실제로 작업한 팀이 아닌 쪽으로 비용이 잡힌다.
    const teamId = b.team_id ? slug(b.team_id) : null;
    await env.USAGE_DB.prepare(
      `INSERT INTO projects (id, name, team_id, active, created_at) VALUES (?,?,?,?,?)
       ON CONFLICT(id) DO UPDATE SET name=excluded.name, team_id=excluded.team_id, active=excluded.active`)
      .bind(id, String(b.name || id).slice(0, 64), teamId, b.active === false ? 0 : 1, nowIso()).run();
    return json({ ok: true, id });
  }
  if (path === "/admin/prices") {
    if (request.method === "POST") {
      // 단가를 고치면 지난 집계까지 다시 계산된다 — 다른 변경과 같은 2차 잠금.
      if (!set.ok) return needSetup();
      let b; try { b = await readJson(request, 65536); } catch { return json({ ok: false, error: "bad request" }, 400); }
      if (!b.model) return json({ ok: false, error: "model required" }, 400);
      const model = String(b.model).slice(0, 64);
      const day = (s) => (/^\d{4}-\d{2}-\d{2}$/.test(String(s || "")) ? String(s) : null);
      for (const k of ["in_text_per_m", "in_image_per_m", "out_per_m", "out_text_per_m", "per_image", "per_image_hi",
                       "px_threshold", "per_image_hi2", "px_threshold2", "in_per_image", "in_free_count", "per_credit"]) {
        if (Number(b[k]) < 0) return json({ ok: false, error: "단가는 0보다 작을 수 없습니다" }, 400);
      }

      // 직전 행을 기준으로 삼는다 — provider 같은 건 매번 다시 받을 이유가 없다.
      const prev = await env.USAGE_DB.prepare(
        "SELECT * FROM prices WHERE model=? ORDER BY effective_from DESC LIMIT 1")
        .bind(model).first();

      // effective_from 을 주면 그 시점 행을 만들거나 고친다. 안 주면 가장 최근
      // 행을 고친다(오타 정정). **model 만 보고 UPDATE 하면 과거 시점 행까지
      // 같이 덮여 지난달 집계가 조용히 바뀐다** — 예전 코드가 그랬다.
      const eff = day(b.effective_from) || (prev ? prev.effective_from : "2000-01-01");
      const num = (v, d) => (v === undefined || v === null || v === "" ? (d || 0) : Number(v) || 0);
      await env.USAGE_DB.prepare(
        `INSERT INTO prices
           (model, effective_from, provider, mode, in_text_per_m, in_image_per_m, out_per_m,
            out_text_per_m, per_image, per_image_hi, px_threshold, per_image_hi2, px_threshold2,
            in_per_image, in_free_count, per_credit, verified, note, updated_at)
         VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
         ON CONFLICT(model, effective_from) DO UPDATE SET
           provider=excluded.provider, mode=excluded.mode,
           in_text_per_m=excluded.in_text_per_m, in_image_per_m=excluded.in_image_per_m,
           out_per_m=excluded.out_per_m, out_text_per_m=excluded.out_text_per_m,
           per_image=excluded.per_image,
           per_image_hi=excluded.per_image_hi, px_threshold=excluded.px_threshold,
           per_image_hi2=excluded.per_image_hi2, px_threshold2=excluded.px_threshold2,
           in_per_image=excluded.in_per_image, in_free_count=excluded.in_free_count,
           per_credit=excluded.per_credit,
           verified=excluded.verified, note=excluded.note, updated_at=excluded.updated_at`)
        .bind(model, eff,
              String(b.provider || (prev && prev.provider) || "").slice(0, 24),
              String(b.mode || (prev && prev.mode) || "token"),
              num(b.in_text_per_m, prev && prev.in_text_per_m),
              num(b.in_image_per_m, prev && prev.in_image_per_m),
              num(b.out_per_m, prev && prev.out_per_m),
              // 텍스트·생각 출력 (Gemini 의 thinking, 응답 텍스트). 이미지 출력과 단가가
              // 다르다 — 예: Nano Banana 2.1 은 이미지 $30, 텍스트·생각 $7.50 /1M.
              num(b.out_text_per_m, prev && prev.out_text_per_m),
              num(b.per_image, prev && prev.per_image),
              // 고화소 단가와 레퍼런스 과금도 같이 저장한다. 예전엔 화면에 칸만
              // 있고 저장이 안 돼 고쳐도 조용히 원래 값으로 남았다.
              num(b.per_image_hi, prev && prev.per_image_hi),
              num(b.px_threshold, prev && prev.px_threshold),
              // 두 번째 고화소 구간 (prices3.sql, 2026-11-27: 시드림 5.5 4K $0.079)
              num(b.per_image_hi2, prev && prev.per_image_hi2),
              num(b.px_threshold2, prev && prev.px_threshold2),
              num(b.in_per_image, prev && prev.in_per_image),
              num(b.in_free_count, prev && prev.in_free_count),
              // mode='credit' 의 1크레딧 값 (prices4.sql)
              num(b.per_credit, prev && prev.per_credit),
              b.verified ? 1 : 0, String(b.note || "").slice(0, 200), nowIso()).run();
      return json({ ok: true, model, effective_from: eff });
    }
    const r = await env.USAGE_DB.prepare(
      "SELECT * FROM prices ORDER BY provider, model, effective_from").all();
    return json({ ok: true, prices: r.results || [] });
  }
  if (path === "/admin/revoke" && request.method === "POST") {
    // 끊으면 그 PC 는 키를 못 받는다 — 승인과 같은 무게라 같은 2차 잠금을 건다.
    if (!set.ok) return needSetup();
    let body;
    try { body = await readJson(request); } catch { return json({ ok: false, error: "bad request" }, 400); }
    const key = `tok:${body.token_id}`;
    const v = await env.NB_TOKENS.get(key);
    if (!v) return json({ ok: false, error: "no such token" }, 404);
    const r = JSON.parse(v);
    r.revoked = true;
    r.revoked_at = nowIso();
    // D1 이 먼저다: 여기 적히는 순간 어디서든 끊긴다. KV 쪽은 되돌릴 때(옛 워커)를 위한 사본.
    await env.USAGE_DB.prepare(
      `INSERT INTO token_state (token_id, revoked_at) VALUES (?,?)
       ON CONFLICT(token_id) DO UPDATE SET revoked_at = COALESCE(token_state.revoked_at, excluded.revoked_at)`)
      .bind(r.token_id, r.revoked_at).run();
    await env.NB_TOKENS.put(key, JSON.stringify(r));
    await env.NB_TOKENS.put(`ident:${r.ident}`, JSON.stringify(r));
    return json({ ok: true, token_id: body.token_id });
  }
  return json({ ok: false, error: "not found" }, 404);
}

// ---------------------------------------------------------------- usage / D1
//
// 왜 워커가 이걸 떠안는가: 게이트웨이는 키만 나눠주고 생성은 앱이 직접 한다
// (속도 때문에 그렇게 정했다). 그래서 워커는 생성 트래픽을 볼 수 없고,
// 사용량은 앱이 사후 보고하는 수밖에 없다. 이 파일은 그 수집구와 조회구다.
//
// 금액은 저장하지 않는다. 프로바이더가 준 원본 사용량만 적고 단가는 조회할 때
// 곱한다 — 단가가 바뀌거나 잘못 넣었을 때 과거까지 한 번에 바로잡는 유일한 길이다.

const nowIso = () => new Date().toISOString().slice(0, 19);
const slug = (s) => String(s || "").trim().toLowerCase()
  .replace(/[^a-z0-9가-힣]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48);

/**
 * 프로젝트 id 는 **이름이 아니라 건 번호**로 만든다.
 *
 * 이름은 바뀐다 ("[26P52]...FW" -> "[26P52]...FW 수정"). id 를 이름 슬러그로
 * 잡으면 시트에서 한 글자만 고쳐도 다른 프로젝트가 되어버려, 그때까지 쌓인
 * 비용이 옛 id 에 고아로 남는다. 대괄호 안 번호는 안 바뀌므로 그걸 쓴다.
 * 번호가 없는 건(TA Test 같은)만 이름 슬러그로 떨어진다.
 */
function projectKey(name) {
  const m = String(name || "").match(/^\s*\[([A-Za-z0-9_\-]{2,20})\]/);
  return m ? m[1].toLowerCase() : slug(name);
}

// 시트 H열의 프로젝트 ID. 이게 있으면 위의 건 번호보다 우선한다 (syncSheets 참고).
// 대문자라 slug() 를 거치면 다른 id 가 되므로, 이미 있는 행을 가리킬 때도 그대로 쓴다.
const PJ_RE = /^PJ-[A-Z0-9]{4,20}$/;

/**
 * 옛 id -> PJ id 별칭표. **그 옛 id 로 된 프로젝트 행이 지금 있으면 빼고** 준다.
 *
 * 이관 뒤에 옛 번호를 다른 프로젝트가 다시 쓸 수 있다 ([26P40] 을 [26P10] 으로 고친
 * 뒤 진짜 26P40 이 PJ 없이 시트에 올라오는 경우). 그 id 는 이제 새 프로젝트의 것이다.
 * 별칭을 계속 따르면 새 건의 사용량이 옛 프로젝트로 새서 섞인다.
 * 동기화·목록·사용량 수집이 모두 이 한 곳을 쓴다 — 규칙이 갈라지면 안 된다.
 */
async function liveAliases(env) {
  const out = {};
  try {
    for (const a of ((await env.USAGE_DB.prepare(
        `SELECT alias, project_id FROM project_aliases
          WHERE alias NOT IN (SELECT id FROM projects)`).all()).results || [])) {
      out[a.alias] = a.project_id;
    }
  } catch {}
  return out;
}

// ----------------------------------------------------------- Google Sheets
// 팀과 프로젝트 목록의 원본은 사용자가 매일 쓰는 구글 시트다. 관리자 페이지에서
// 또 한 벌 관리하게 두면 둘이 어긋나고, 어긋나면 비용이 엉뚱한 데 붙는다.

const b64url = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes)))
  .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

/**
 * 서비스 계정 JWT -> 액세스 토큰. 워커에 구글 SDK 를 넣을 수 없으니 직접 만든다.
 * 토큰은 1시간짜리라 KV 에 담아 재사용한다 — 1분마다 도는 동기화가 매번 새로
 * 받으면 그만큼 느리고 구글 쪽 호출도 60배가 된다.
 */
async function googleToken(env) {
  try {
    const c = await env.NB_TOKENS.get("gs:token", "json");
    if (c && c.exp > Date.now() / 1000 + 120) return c.token;
  } catch {}
  const tok = await googleTokenFresh(env);
  try {
    await env.NB_TOKENS.put("gs:token",
      JSON.stringify({ token: tok, exp: Math.floor(Date.now() / 1000) + 3300 }),
      { expirationTtl: 3300 });
  } catch {}
  return tok;
}

async function googleTokenFresh(env) {
  if (!env.GS_SA_KEY || !env.GS_SA_EMAIL) throw new Error("sheet credentials not configured");
  const t = await saAccessToken(env.GS_SA_EMAIL, env.GS_SA_KEY,
    "https://www.googleapis.com/auth/spreadsheets.readonly");
  return t.token;
}

/** 서비스 계정 비밀키로 JWT 를 서명해 액세스 토큰과 남은 초를 받는다 (시트·Vertex 공용). */
async function saAccessToken(email, privateKeyPem, scope) {
  const pem = String(privateKeyPem || "").replace(/\\n/g, "\n");
  const body = pem.replace(/-----(BEGIN|END) PRIVATE KEY-----/g, "").replace(/\s+/g, "");
  if (!body || !email) throw new Error("service account not configured");
  const der = Uint8Array.from(atob(body), (c) => c.charCodeAt(0));
  const key = await crypto.subtle.importKey(
    "pkcs8", der, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["sign"]);

  const now = Math.floor(Date.now() / 1000);
  const enc = new TextEncoder();
  const unsigned = b64url(enc.encode(JSON.stringify({ alg: "RS256", typ: "JWT" }))) + "." +
    b64url(enc.encode(JSON.stringify({
      iss: email,
      scope,
      aud: "https://oauth2.googleapis.com/token",
      iat: now, exp: now + 3600,
    })));
  const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", key, enc.encode(unsigned));
  const assertion = unsigned + "." + b64url(sig);

  const r = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: "grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer&assertion=" +
          encodeURIComponent(assertion),
  });
  const d = await r.json();
  if (!d.access_token) throw new Error("google auth failed: " + JSON.stringify(d).slice(0, 160));
  return { token: d.access_token, expires_in: Number(d.expires_in) || 3600 };
}

/**
 * 시트 -> D1 동기화.
 *
 * 지우지 않는다. 시트에서 빠지거나 '종료' 로 바뀐 건은 **보관**(active=0)으로
 * 내려갈 뿐이고, 그 건에 쌓인 사용량과 이름표는 리포트에 그대로 남는다.
 * 그리고 시트가 만든 행(source='sheet')만 건드린다 — 관리자 페이지에서 손으로
 * 추가한 건 시트에 없다고 해서 조용히 내려가면 안 된다.
 */
/*
 * 시트에서 읽는 행 수의 상한. 예전엔 프로젝트 500행 · 팀 200행이었는데, 그 아래로 넘친 행은
 * "시트에서 빠진 것" 으로 보여 보관으로 내려가고 새 프로젝트는 앱 목록에 안 떴다 — 아무 경고도
 * 없이. 빈 행은 API 가 돌려주지 않으니 넉넉히 잡아도 비용이 없다. 그래도 닿으면 동기화를
 * 멈춘다(관리자 페이지에 빨간 '실패' 로 뜬다): 상한 밖의 건을 보관으로 내리는 것보다 낫다.
 */
const SHEET_PJ_ROWS = 3000;
const SHEET_TEAM_ROWS = 1000;

async function syncSheets(env, force) {
  const token = await googleToken(env);
  const sid = env.GS_SHEET_ID;
  if (!sid) throw new Error("GS_SHEET_ID not set");
  const url = "https://sheets.googleapis.com/v4/spreadsheets/" + sid +
    "/values:batchGet?ranges=" + encodeURIComponent("Project_Status!A2:I" + (SHEET_PJ_ROWS + 1)) +
    "&ranges=" + encodeURIComponent("config_teams!A2:A" + (SHEET_TEAM_ROWS + 1));
  const r = await fetch(url, { headers: { Authorization: "Bearer " + token } });
  const d = await r.json();
  if (!d.valueRanges) throw new Error("sheet read failed: " + JSON.stringify(d).slice(0, 160));

  const projRows = d.valueRanges[0].values || [];
  const teamRows = d.valueRanges[1].values || [];
  if (projRows.length >= SHEET_PJ_ROWS || teamRows.length >= SHEET_TEAM_ROWS) {
    throw new Error("시트 행이 읽는 범위 끝(프로젝트 " + SHEET_PJ_ROWS + " · 팀 " + SHEET_TEAM_ROWS +
                    "행)에 닿아 동기화를 멈췄습니다 - worker.js 의 SHEET_PJ_ROWS/SHEET_TEAM_ROWS 를 늘릴 것");
  }
  const now = nowIso();

  // 시트가 그대로면 D1 에 아무것도 쓰지 않는다. 1분마다 38행씩 덮어쓰면
  // 하루 5만 건이 D1 쓰기 월 포함량에서 그냥 나간다 — 바뀐 날만 쓰면 사실상 0 이다.
  const stamp = (await sha256Hex(JSON.stringify([teamRows, projRows]))).slice(0, 32);
  const prev = await env.USAGE_DB.prepare(
    "SELECT hash, detail, changed_at FROM sync_state WHERE id='sheet'").first();
  // 크론은 안 바뀌었으면 넘어가지만, 사람이 버튼을 누른 경우엔 항상 맞춘다.
  // 시트가 그대로여도 D1 쪽이 틀어져 있을 수 있고(손으로 잘못 보관했다거나),
  // 그걸 되돌릴 방법이 해시 건너뛰기 때문에 없어지면 안 된다.
  if (!force && prev && prev.hash === stamp) {
    await env.USAGE_DB.prepare(
      "UPDATE sync_state SET at=?, ok=1 WHERE id='sheet'").bind(now).run();
    return { ok: true, at: now, unchanged: true, detail: prev.detail || "",
             changed_at: prev.changed_at || null };
  }

  // 팀: 이름 한 칸이 전부다. 시트에 있으면 살아 있는 것.
  const teamIds = [];
  const teamRowsOut = [];             // [id, name]
  for (const row of teamRows) {
    const name = String((row[0] || "")).trim();
    if (!name) continue;
    const id = slug(name);
    if (!id || teamIds.includes(id)) continue;
    teamIds.push(id);
    teamRowsOut.push([id, name.slice(0, 64)]);
  }

  /*
   * 프로젝트 id 는 **시트의 프로젝트 ID(H열, PJ-…)** 가 있으면 그걸 쓴다.
   *
   * 이름에서 id 를 뽑는 방식은 이름이 바뀌면 갈라진다. 건 번호가 있으면 버티지만
   * "26TF04 AFX_UNT TEST" 처럼 대괄호가 없거나 "TA Test" 처럼 번호가 아예 없으면
   * 이름 한 글자에 id 가 흔들렸다. 시트가 고정 키를 주기 시작했으니 그걸 따른다.
   *
   * 넘어가는 순간이 중요하다. 예전 id(26p50, 26tf04-afx-unt-test …)로 쌓인 기록을
   * PJ id 로 **옮겨야** 한 프로젝트가 두 줄로 갈라지지 않는다. 옛 id 후보는
   * 지금 이름과 I열 이전 이름들("|" 로 여러 개)에서 뽑는다. 한 옛 id 를 두 행이
   * 동시에 주장하면(이름이 엇갈린 경우) **옮기지 않는다** — 섞이는 것보다 그대로
   * 두는 게 낫고, 결과에 충돌로 남겨 사람이 보게 한다.
   * 옮긴 옛 id 는 별칭으로 남긴다. 아직 옛 id 를 들고 있는 앱이 보내는 사용량도
   * 이 별칭을 거쳐 새 id 로 들어온다.
   */
  // D1 에 있는 프로젝트 행과 그 이름. 옛 id 는 이름까지 맞아야 가져온다 (아래 참고).
  const rowName = new Map(((await env.USAGE_DB.prepare("SELECT id, name FROM projects").all())
    .results || []).map((x) => [x.id, String(x.name || "").trim()]));
  // 한 번 옮긴 번호는 계속 PJ id 를 가리킨다. H열이 실수로 비어도 그 건이
  // 옛 id 로 되돌아가 두 줄로 갈라지면 안 된다.
  const aliasOf = await liveAliases(env);
  const sheetPj = new Set(projRows.map((r) => String(r[7] || "").trim()).filter((x) => PJ_RE.test(x)));

  // PJ 가 있는 행을 먼저 본다 — 같은 id 로 겹치면 시트가 고정 키를 준 행이 이긴다.
  const hasPjRow = (row) => PJ_RE.test(String(row[7] || "").trim());
  const ordered = [...projRows].sort((a, b) => hasPjRow(b) - hasPjRow(a));

  const projIds = [];
  let live = 0;
  const projRowsOut = [];             // [id, name, active]
  const claims = new Map();           // 옛 id -> Set(PJ id)
  for (const row of ordered) {
    const name = String((row[1] || "")).trim();
    if (!name) continue;
    const pj = String((row[7] || "")).trim();
    const hasPj = PJ_RE.test(pj);
    // H열이 빈 행은 그 번호를 옮겨 간 PJ 로 잇는다 — 단 그 PJ 가 시트 어디에도 없을
    // 때만(= 이 행의 H 가 지워진 것). PJ 가 다른 행에 멀쩡히 있으면 옛 번호를 새
    // 프로젝트가 다시 쓴 것이다. 이으면 두 행이 한 id 로 겹쳐 새 건이 목록에서 사라진다.
    const key = projectKey(name);
    const via = aliasOf[key];
    const id = hasPj ? pj : ((via && !sheetPj.has(via)) ? via : key);
    if (!id || projIds.includes(id)) continue;
    const active = String(row[2] || "").trim() === "진행" ? 1 : 0;
    if (active) live++;
    projIds.push(id);
    projRowsOut.push([id, name.slice(0, 64), active]);
    if (!hasPj) continue;
    /*
     * 옛 id 후보는 지금 이름과 I열 이전 이름들의 건 번호·슬러그인데, **그 id 의 D1 행
     * 이름이 이 이름들 중 하나일 때만** 이 프로젝트의 과거로 본다. 번호만 보면
     * [26P40] 을 [26P10] 으로 고쳤을 때, 예전에 26P10 을 쓰다 시트에서 빠진 다른
     * 프로젝트의 기록까지 끌려와 섞인다. 번호는 고쳐지고 재사용되지만 이름까지 같은
     * 건 같은 프로젝트뿐이다. 못 알아보면 옮기지 않는다 — 갈라진 건 나중에 합칠 수
     * 있어도, 섞인 건 어느 장이 누구 것이었는지 되돌릴 방법이 없다.
     */
    const names = [name, ...String(row[8] || "").split("|").map((x) => x.trim()).filter(Boolean)]
      .map((n) => n.slice(0, 64));
    for (const n of names) {
      for (const k of [projectKey(n), slug(n)]) {
        if (!k || k === id || !rowName.has(k) || !names.includes(rowName.get(k))) continue;
        if (!claims.has(k)) claims.set(k, new Set());
        claims.get(k).add(id);
      }
    }
  }
  if (!teamIds.length && !projIds.length) throw new Error("sheet looked empty - refusing to sync");

  const moves = [];                   // [옛 id, PJ id]
  const conflicts = [];
  for (const [legacy, owners] of claims) {
    if (owners.size > 1) { conflicts.push(legacy); continue; }
    // 옛 id 가 그대로 시트의 다른 행(아직 PJ 가 없는 행)의 id 이기도 하면
    // 그건 살아 있는 별개 프로젝트다 — 가져오면 섞인다.
    if (projIds.includes(legacy)) { conflicts.push(legacy); continue; }
    moves.push([legacy, [...owners][0]]);
  }

  /*
   * 쓰기는 시트가 몇 줄이든 문장 7개 이하로 끝낸다.
   *
   * 처음엔 워커 호출 한 번에 D1 쿼리 50개라는 한도를 기준으로 짰다. 계정은 Workers Paid 라
   * (2026-11-04 Billing 확인) 문서상 호출당 1000개이고 db.batch() 는 한 번으로 세니
   * 지금 이 한도에 걸리는 건 아니다. 행마다 문장을 만들던 예전 방식은
   * 팀 20 + 프로젝트 25 로 이미 50 가까이 와 있었고, 이관까지 얹으면 더 늘어난다.
   * 그래서 행 목록을 JSON 한 덩어리로 넘기고 json_each 로 펼친다. NOT IN (?,?,…)
   * 으로 id 를 늘어놓던 것도 바인딩 100개 한도에 걸릴 수 있어 같이 바꿨다.
   * (INSERT … SELECT 에 ON CONFLICT 를 붙일 땐 SQLite 문법상 WHERE 가 있어야 한다.)
   * 배치는 한 트랜잭션이라 중간에 하나라도 실패하면 이관까지 전부 되돌아간다.
   */
  const J = JSON.stringify;
  const writes = [];
  if (teamRowsOut.length) {
    writes.push(env.USAGE_DB.prepare(
      `INSERT INTO teams (id, name, active, created_at, source)
         SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]'), 1, ?, 'sheet'
           FROM json_each(?) WHERE true
       ON CONFLICT(id) DO UPDATE SET name=excluded.name, active=1, source='sheet'`)
      .bind(now, J(teamRowsOut)));
  }
  if (moves.length) {
    // 별칭 기록 -> 사용 기록 이관 -> 옛 행 삭제. PJ 행은 바로 아래에서 만든다.
    writes.push(env.USAGE_DB.prepare(
      `INSERT INTO project_aliases (alias, project_id, created_at)
         SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]'), ?
           FROM json_each(?) WHERE true
       ON CONFLICT(alias) DO UPDATE SET project_id=excluded.project_id`)
      .bind(now, J(moves)));
    writes.push(env.USAGE_DB.prepare(
      `UPDATE usage_events
          SET project_id = (SELECT json_extract(m.value,'$[1]') FROM json_each(?) AS m
                             WHERE json_extract(m.value,'$[0]') = usage_events.project_id)
        WHERE project_id IN (SELECT json_extract(value,'$[0]') FROM json_each(?))`)
      .bind(J(moves), J(moves)));
    writes.push(env.USAGE_DB.prepare(
      "DELETE FROM projects WHERE id IN (SELECT json_extract(value,'$[0]') FROM json_each(?))")
      .bind(J(moves)));
  }
  if (projRowsOut.length) {
    writes.push(env.USAGE_DB.prepare(
      `INSERT INTO projects (id, name, team_id, active, created_at, source)
         SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]'), NULL,
                json_extract(value,'$[2]'), ?, 'sheet'
           FROM json_each(?) WHERE true
       ON CONFLICT(id) DO UPDATE SET name=excluded.name, active=excluded.active, source='sheet'`)
      .bind(now, J(projRowsOut)));
  }

  // 시트에서 통째로 사라진 건은 보관으로 내린다 (삭제가 아니다).
  if (teamIds.length) {
    writes.push(env.USAGE_DB.prepare(
      "UPDATE teams SET active=0 WHERE source='sheet' AND id NOT IN (SELECT value FROM json_each(?))")
      .bind(J(teamIds)));
  }
  if (projIds.length) {
    writes.push(env.USAGE_DB.prepare(
      "UPDATE projects SET active=0 WHERE source='sheet' AND id NOT IN (SELECT value FROM json_each(?))")
      .bind(J(projIds)));
  }
  await env.USAGE_DB.batch(writes);

  const moved = moves.map(([a, b]) => a + "->" + b);
  const detail = "팀 " + teamIds.length + " · 프로젝트 " + live + " 진행 / " +
                 (projIds.length - live) + " 보관" +
                 (moves.length ? " · " + moves.length + "건 ID 로 이관" : "") +
                 (conflicts.length ? " · 충돌 " + conflicts.length + "건(" + conflicts.join(",") + ")" : "");
  await env.USAGE_DB.prepare(
    `INSERT INTO sync_state (id, at, ok, detail, hash, changed_at)
     VALUES ('sheet',?,1,?,?,?)
     ON CONFLICT(id) DO UPDATE SET at=excluded.at, ok=1, detail=excluded.detail,
                                   hash=excluded.hash, changed_at=excluded.changed_at`)
    .bind(now, detail, stamp, now).run();
  return { ok: true, at: now, changed_at: now, teams: teamIds.length,
           projects: projIds.length, live, detail, moved, conflicts };
}

async function syncSheetsSafe(env, force) {
  try {
    return await syncSheets(env, force);
  } catch (e) {
    const msg = String(e && e.message || e).slice(0, 200);
    try {
      await env.USAGE_DB.prepare(
        `INSERT INTO sync_state (id, at, ok, detail) VALUES ('sheet',?,0,?)
         ON CONFLICT(id) DO UPDATE SET at=excluded.at, ok=0, detail=excluded.detail`)
        .bind(nowIso(), msg).run();
    } catch {}
    return { ok: false, error: msg };
  }
}

// 관리자 페이지. 워커가 직접 서빙하므로 호스팅 비용이 없다.
// 로그인은 관리자 키 하나 — 계정 시스템을 붙일 이유가 없는 1인용 화면이다.
// 관리자 페이지: 다른 사이트가 이 화면을 틀 안에 넣지 못하게 하고(가짜 화면 위에서 '승인' 을 누르게 만드는 수법),
// 이 페이지가 자기 서버 말고 다른 곳으로 값을 보내지 못하게 한다.
const ADMIN_HEADERS = {
  "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
  "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    + "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
  "Strict-Transport-Security": "max-age=31536000",
};

const ADMIN_HTML = `<!DOCTYPE html><html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>이미지 API 사용량</title><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='7' fill='%231e1e23'/%3E%3Crect x='7' y='17' width='4.5' height='9' rx='1.5' fill='%23D4A574'/%3E%3Crect x='13.8' y='12' width='4.5' height='14' rx='1.5' fill='%23D4A574'/%3E%3Crect x='20.6' y='6' width='4.5' height='20' rx='1.5' fill='%23E8C9A0'/%3E%3C/svg%3E"><style>
:root{--bg:#16161a;--surf:#1e1e23;--surf2:#25252b;--line:#2e2e36;--tx:#e9e9ee;--tx2:#9a9aa4;
      --acc:#D4A574;--acc2:#E8C9A0;--warn:#FFD60A;--ok:#7ee08a;--err:#ff8a8a}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--tx);font:13px/1.55 'Malgun Gothic','Segoe UI',system-ui,sans-serif;
     padding:22px;max-width:1180px;margin:0 auto}
h1{font-size:18px;letter-spacing:-.2px}
.top{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:3px}
.sub{color:var(--tx2);font-size:12px}
.tabs{display:flex;gap:4px;margin:16px 0 14px;border-bottom:1px solid var(--line)}
.tabs button{background:none;border:none;color:var(--tx2);padding:9px 15px;cursor:pointer;font:inherit;
             border-bottom:2px solid transparent}
.tabs button.on{color:var(--tx);border-bottom-color:var(--acc)}
.card{background:var(--surf);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:14px}
.card h2{font-size:13px;color:var(--tx2);font-weight:600;margin-bottom:12px;letter-spacing:.2px}
.row{display:flex;gap:9px;align-items:center;flex-wrap:wrap}
label{color:var(--tx2);font-size:12px}
input,select{background:#121216;color:var(--tx);border:1px solid var(--line);border-radius:7px;
             padding:6px 9px;font:inherit}
button.go{background:var(--acc);color:#221a10;border:none;border-radius:7px;padding:7px 15px;
          font-weight:700;cursor:pointer}
button.ghost{background:var(--surf2);color:var(--tx);border:1px solid var(--line);border-radius:7px;
             padding:5px 11px;cursor:pointer;font:inherit;white-space:nowrap}
button.ghost:hover{border-color:var(--acc)}
.chips{display:flex;gap:5px;flex-wrap:wrap}
.chips button{background:none;border:1px solid var(--line);color:var(--tx2);border-radius:999px;
              padding:5px 12px;cursor:pointer;font:inherit;font-size:12px}
.chips button.on{background:var(--acc);border-color:var(--acc);color:#221a10;font-weight:700}

/* 기간을 문장으로 크게 — 이 화면을 남과 같이 볼 때 제일 먼저 물어보는 게 "언제부터?" 다 */
.period{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.period .range{font-size:20px;font-weight:700;letter-spacing:-.3px}
.period .len{color:var(--tx2);font-size:12px}

.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-bottom:14px}
.kpi{background:var(--surf);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.kpi .k{color:var(--tx2);font-size:12px;margin-bottom:5px}
.kpi .v{font-size:25px;font-weight:700;letter-spacing:-.5px;line-height:1.15}
.kpi .s{color:var(--tx2);font-size:12px;margin-top:3px}
.kpi.flag{border-color:#5a4a12}
.kpi.flag .v{color:var(--warn)}

table{width:100%;border-collapse:collapse;margin-top:4px}
th,td{text-align:left;padding:8px 9px;border-bottom:1px solid var(--line);font-size:12px}
th{color:var(--tx2);font-weight:600}
tr:last-child td{border-bottom:none}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
tfoot td{font-weight:700;border-top:1px solid var(--line)}
.pill{display:inline-block;background:#3a2f12;color:var(--warn);border-radius:10px;padding:1px 8px;font-size:11px}
.pill.arch{background:#2b2b33;color:var(--tx2)}
.muted{color:var(--tx2)}.err{color:var(--err)}.ok{color:var(--ok)}
.bar{height:7px;background:var(--surf2);border-radius:4px;overflow:hidden;min-width:60px}
.bar > i{display:block;height:100%;background:var(--acc);border-radius:4px}
.empty{color:var(--tx2);padding:18px 2px}
svg.chart{width:100%;height:160px;display:block}
svg.chart .gl{stroke:var(--line);stroke-width:1}
svg.chart .bb{fill:var(--acc);opacity:.85}
svg.chart .bb:hover{opacity:1;fill:var(--acc2)}
svg.chart text{fill:var(--tx2);font-size:10px}
.legend{color:var(--tx2);font-size:11px;margin-top:6px}
/* 지금 잘 돌고 있나 — 숫자는 멈춰도 그대로 떠 있어서 따로 알려줘야 한다 */
.health{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.hs{display:flex;align-items:center;gap:8px;background:var(--surf);border:1px solid var(--line);
    border-radius:999px;padding:6px 14px;font-size:12px}
.hs b{font-weight:600}
.hs .dot{width:8px;height:8px;border-radius:50%;background:var(--ok);flex:none}
.hs.warn{border-color:#5a4a12}.hs.warn .dot{background:var(--warn)}
.hs.bad{border-color:#5a2020}.hs.bad .dot{background:var(--err)}
.hs .when{color:var(--tx2)}
.split{display:grid;grid-template-columns:1fr 1fr;gap:14px}
/* 팀·프로젝트 목록은 시트가 쌓일수록 길어진다 — 보이는 것은 정해진 높이 안에서 스크롤, 보관은 접어 둔다. */
.catHead{margin-top:12px}
.catScroll{max-height:360px;overflow-y:auto;border:1px solid var(--line);border-radius:9px;padding:0 8px;margin-top:6px}
.catScroll table{margin-top:0}
details.arch{margin-top:12px}
details.arch > summary{cursor:pointer;color:var(--tx2);font-size:12px;padding:6px 2px;list-style:none;user-select:none}
details.arch > summary::-webkit-details-marker{display:none}
details.arch > summary::before{content:"▸";display:inline-block;width:14px;color:var(--tx)}
details.arch[open] > summary::before{content:"▾"}
details.arch > summary:hover{color:var(--tx)}
/* PC 목록도 수십 대라 길다 — 같은 틀에 머리줄을 붙여 둔다. */
.pcScroll{max-height:520px;overflow:auto;border:1px solid var(--line);border-radius:9px;margin-top:6px}
.pcScroll table{margin-top:0}
.pcScroll th{position:sticky;top:0;z-index:1;background:var(--surf);box-shadow:inset 0 -1px 0 var(--line)}
/* 단가표는 칸이 많다 — 접어놓으면 읽을 수 없으니 가로로 밀어서 본다.
   모델이 늘면 세로로도 길어진다 — 정해진 높이 안에서 스크롤하고 머리줄은 위에 붙여 둔다. */
#priceTable{overflow:auto;max-height:520px;border:1px solid var(--line);border-radius:9px}
#priceTable table{min-width:940px;margin-top:0}
#priceTable th{position:sticky;top:0;z-index:1;background:var(--surf);box-shadow:inset 0 -1px 0 var(--line)}
#priceTable td,#priceTable th{white-space:nowrap}
#priceTable input{width:62px;padding:4px 6px}
#priceTable select{padding:4px 6px}
/* 모델명은 한 줄로, 설명만 접힌다 */
#priceTable td:first-child{white-space:nowrap}
#priceTable td:first-child div{white-space:normal;max-width:240px}
/* 이름이 길어도 ID·버튼 칸이 짜불어지지 않게 */
#teamList td:first-child,#projList td:first-child{word-break:keep-all}
#teamList td:nth-child(2),#projList td:nth-child(2){font-size:11px;max-width:150px;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#teamList td:last-child,#projList td:last-child{width:1%;white-space:nowrap}
@media(max-width:860px){.split{grid-template-columns:1fr}}
</style></head><body>

<div class="top"><h1>이미지 API 사용량</h1><span class="sub" id="fxLine"></span></div>
<div class="sub">이미지 한 장마다 팀·프로젝트로 비용이 잡힙니다. 금액은 저장하지 않고, 조회할 때 그 날짜의 단가와 환율을 곱합니다.</div>

<div class="tabs">
  <button id="tb-usage" class="on" onclick="show('usage')">사용량</button>
  <button id="tb-setup" onclick="show('setup')">팀 · 프로젝트</button>
  <button id="tb-price" onclick="show('price')">단가 · 환율</button>
  <button id="tb-pc" onclick="show('pc')">PC</button>
</div>

<div id="pane-usage">
  <div class="card">
    <div class="row" style="justify-content:space-between">
      <div class="chips" id="presets"></div>
      <div class="row">
        <input type="date" id="from"><span class="muted">~</span><input type="date" id="to">
        <button class="go" onclick="loadUsage()">조회</button>
      </div>
    </div>
    <div class="row" style="margin-top:10px;gap:10px">
      <span class="muted" style="font-size:12px">프로젝트 상태</span>
      <div class="chips" id="statusChips"></div>
    </div>
  </div>

  <div class="health" id="health"></div>

  <div class="period"><span class="range" id="periodText">—</span><span class="len" id="periodLen"></span><span class="len" title="사용량의 날짜는 세계 표준시(UTC) 기준입니다. 0시~9시에 만든 이미지는 전날로 잡힙니다. 업체 청구서도 UTC 날짜라 맞춰 보기 쉽습니다.">· 날짜는 한국 시각 오전 9시에 바뀝니다</span></div>
  <div class="kpis" id="kpis"></div>

  <div class="card">
    <h2>날짜별 추이</h2>
    <div id="trend"><div class="empty">불러오는 중…</div></div>
  </div>

  <div class="card">
    <div class="row" style="justify-content:space-between;margin-bottom:10px">
      <h2 style="margin:0">묶어 보기</h2>
      <div class="chips" id="gbChips"></div>
    </div>
    <div id="shareChart"></div>
    <div id="usageTable"><div class="empty">조회를 눌러주세요.</div></div>
  </div>
</div>

<div id="pane-setup" style="display:none">
  <div class="card lockBar"></div>
  <div class="card">
    <div class="row" style="justify-content:space-between">
      <div>
        <b>구글 시트가 원본입니다</b>
        <div class="sub" style="margin-top:4px" id="syncLast">불러오는 중…</div>
      </div>
      <button class="go" onclick="runSync()" id="syncBtn">지금 동기화</button>
    </div>
    <div class="sub" style="margin-top:10px;line-height:1.7">
      Project_Status 시트의 <b>진행</b>인 건만 앱 목록에 보입니다. <b>종료</b>로 바꾸거나 줄을 지우면
      다음 동기화 때 보관으로 내려가고, <b>그 건에 쌓인 비용은 리포트에 그대로 남습니다.</b><br>
      <b>1분마다</b> 자동으로 확인하므로 일과 중에 시트를 고치셔도 곧 반영됩니다. 급하면 위 버튼으로 즉시.
      읽기 전용으로만 연결돼 있어 이쪽에서 시트를 고치는 일은 없습니다.
      아래에서 손으로 추가한 항목(<span class="pill arch">직접</span>)은 동기화가 건드리지 않습니다.
    </div>
  </div>
  <div class="split">
    <div class="card">
      <h2>팀</h2>
      <div class="row">
        <input id="tName" placeholder="예: 11팀" style="flex:1;min-width:140px">
        <button class="go" onclick="addTeam()">추가</button>
      </div>
      <div id="teamList"></div>
    </div>
    <div class="card">
      <h2>프로젝트</h2>
      <div class="row">
        <input id="pName" placeholder="예: [26P53]○○○ 캠페인" style="flex:1;min-width:160px">
        <button class="go" onclick="addProject()">추가</button>
      </div>
      <div id="projList"></div>
    </div>
  </div>
  <div class="card sub" style="line-height:1.7">
    팀과 프로젝트는 각각 따로 고릅니다 &mdash; 한 건을 여러 팀이 같이 할 수 있기 때문입니다.<br>
    <b>보관</b>은 삭제가 아닙니다. 앱의 선택 목록에서만 빠지고 <b>지난 사용량과 비용은 리포트에 그대로 남습니다.</b>
    끝난 프로젝트는 보관해 두면 목록이 깔끔해지고, 나중에 다시 쓸 일이 생기면 되살리면 됩니다.
  </div>
</div>

<div id="pane-price" style="display:none">
  <div class="card lockBar"></div>
  <div class="card">
    <h2>환율</h2>
    <div class="row"><span id="fxNow" class="muted"></span>
      <button class="ghost" onclick="refreshFx()">지금 갱신</button></div>
    <div class="sub" style="margin-top:8px">매일 자동으로 받아옵니다. 리포트는 각 이미지가 만들어진 <b>그 날의 환율</b>로 환산합니다 &mdash; 오늘 환율로 과거를 환산하면 지난달 숫자가 매일 달라집니다.</div>
  </div>
  <div class="card"><h2>모델 단가 (USD)</h2><div id="priceTable"></div>
    <div class="sub" style="margin-top:10px">단가를 고치면 <b>과거 집계까지 다시 계산</b>됩니다. 금액이 아니라 사용량을 저장하기 때문입니다.<br>
      장당가는 출력 픽셀이 기준을 넘으면 고화소 단가로 바뀝니다 (Seedream 5 Pro: 2.61M 픽셀 초과).</div>
  </div>
</div>

<div id="pane-pc" style="display:none">
  <div class="card lockBar"></div>
  <div class="card">
    <h2>새 PC 승인</h2>
    <div class="sub" style="line-height:1.7">
      새 PC 에서 앱을 켜면 화면에 <b>4자리 번호</b>가 뜹니다. 그 번호를 넣고 승인하면 몇 초 안에 그 PC 앱이 쓸 수 있게 됩니다.<br>
      번호는 이 페이지에 나오지 않습니다 &mdash; 그 PC 화면에서 직접 확인하는 것이 확인 절차입니다. 번호는 1시간 동안 유효합니다.
    </div>
    <div class="row" style="margin-top:12px">
      <input id="enrollCode" inputmode="numeric" maxlength="4" placeholder="번호 4자리" style="width:130px"
             onkeydown="if (event.key === 'Enter') approveCode()">
      <button class="go" id="enrollBtn" onclick="approveCode()">승인</button>
    </div>
    <div id="enrollList" style="margin-top:14px"></div>
  </div>
  <div class="card">
    <h2>등록된 PC</h2>
    <div id="pcList"><div class="empty">불러오는 중…</div></div>
    <div class="sub" style="margin-top:10px;line-height:1.7">
      <b>끊기</b>를 누르면 그 PC 는 키를 더 받지 못해 이미지를 만들 수 없습니다(켜져 있던 앱은 다음 생성 때 멈춥니다).
      지난 사용량은 그대로 남습니다. 다시 쓰게 하려면 그 PC 에서 앱을 켜고 새 번호로 승인하세요.<br>
      <b>퇴사 · 분실이면 끊는 것만으로는 부족합니다.</b> 키는 PC 마다 다르지 않아, 그 PC 에서 이미 복사해 둔 키는 끊어도 살아 있습니다.
      업체에서 키를 새로 발급해 바꿔야 막힙니다(다른 PC 들은 앱을 켤 때 새 키를 저절로 받습니다).
    </div>
  </div>
</div>

<script>
const KEY_LS = "nb_admin_key";
let KEY = localStorage.getItem(KEY_LS) || "";
if (!KEY) { KEY = prompt("관리자 키") || ""; if (KEY) localStorage.setItem(KEY_LS, KEY); }
// 팀·프로젝트 변경용 2차 비밀번호. sessionStorage 라 창을 닫으면 다시 묻는다 —
// localStorage 에 두면 "한 번 더 확인" 이 사실상 한 번으로 끝난다.
const SETUP_LS = "nb_setup_key";
let SETUP = sessionStorage.getItem(SETUP_LS) || "";
const H = () => {
  const h = { "X-Admin-Key": KEY, "Content-Type": "application/json" };
  if (SETUP) h["X-Setup-Key"] = SETUP;
  return h;
};
const locked = () => !SETUP;

const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = n => (Number(n) || 0).toLocaleString("ko-KR");
const krw = n => nf(Math.round(Number(n) || 0)) + "원";
// 작은 금액이 전부 $0.00 으로 보이면 아무것도 못 읽는다 — 자리수를 값에 맞춘다.
const usd = n => { const v = Number(n) || 0;
  return "$" + (v === 0 ? "0" : v < 1 ? v.toFixed(4) : v < 1000 ? v.toFixed(2) : nf(Math.round(v))); };
const pct = (a, b) => b > 0 ? (a / b * 100).toFixed(1) + "%" : "0%";
// 2장/16일 을 반올림해 "0장" 으로 보여주면 숫자가 거짓말을 한다.
const avg = n => { const v = Number(n) || 0;
  return v > 0 && v < 10 ? v.toFixed(1) : nf(Math.round(v)); };

let warned = 0;
function warnOnce(msg) {          // 화면 하나가 요청 여러 개를 한꺼번에 보낸다 — 같은 알림이 줄줄이 뜨지 않게
  if (Date.now() - warned < 5000) return;
  warned = Date.now(); alert(msg); warned = Date.now();
}
async function api(path, opt) {
  const r = await fetch(path, { headers: H(), ...(opt || {}) });
  const d = await r.json().catch(() => ({}));
  if (r.status === 429 && d && d.locked) {
    if (d.need_setup) { SETUP = ""; sessionStorage.removeItem(SETUP_LS); renderLock(); }
    else warnOnce(d.error);
  }
  if (r.status === 403) {
    // 같은 403 이라도 관리자 키 문제와 2차 비밀번호 문제는 다른 일이다.
    // 구분하지 않으면 비번 틀린 사람이 관리자 키까지 날리게 된다.
    if (d && d.need_setup) {
      SETUP = ""; sessionStorage.removeItem(SETUP_LS); renderLock();
    } else {
      localStorage.removeItem(KEY_LS);
      warnOnce("관리자 키가 틀렸습니다. 새로고침 후 다시 입력하세요.");
    }
  }
  return d;
}
let pcTimer = null;
function show(which) {
  ["usage", "setup", "price", "pc"].forEach(k => {
    document.getElementById("pane-" + k).style.display = (k === which) ? "" : "none";
    document.getElementById("tb-" + k).className = (k === which) ? "on" : "";
  });
  if (which === "setup") { renderLock(); loadCatalog(); loadSync(); }
  if (which === "price") { renderLock(); loadPrices(); loadFx(); }
  // 승인 대기 목록은 이 탭을 보고 있는 동안만 10초마다 새로 받는다.
  if (pcTimer) { clearInterval(pcTimer); pcTimer = null; }
  if (which === "pc") { renderLock(); loadEnroll(); loadPcs(); pcTimer = setInterval(loadEnroll, 10000); }
}

/* ---- 기간 ---- */
const iso = d => d.toISOString().slice(0, 10);
// 사용량의 day 는 UTC 날짜다(한국 시각 오전 9시에 바뀐다). 그래서 오늘도, 달·해의 첫날도
// 전부 UTC 로 잡는다. 예전엔 달·해만 한국 시각으로 잡아서 1일 0~9시에 '이번 달' 이
// "12월 1일 ~ 11월 30일" 처럼 거꾸로 잡혀 빈 화면이 됐다 (1월 1일 새벽의 '올해' 도).
function presetRange(k) {
  const now = new Date(), y = now.getUTCFullYear(), m = now.getUTCMonth(), d = now.getUTCDate();
  const back = n => iso(new Date(Date.UTC(y, m, d - n)));
  if (k === "thisMonth") return [iso(new Date(Date.UTC(y, m, 1))), iso(now)];
  if (k === "lastMonth") return [iso(new Date(Date.UTC(y, m - 1, 1))), iso(new Date(Date.UTC(y, m, 0)))];
  if (k === "d7")  return [back(6), iso(now)];
  if (k === "d30") return [back(29), iso(now)];
  if (k === "year") return [iso(new Date(Date.UTC(y, 0, 1))), iso(now)];
  return ["2000-01-01", iso(now)];
}
const PRESETS = [["thisMonth", "이번 달"], ["lastMonth", "지난달"], ["d7", "최근 7일"],
                 ["d30", "최근 30일"], ["year", "올해"], ["all", "전체"]];
let curPreset = "thisMonth";
document.getElementById("presets").innerHTML = PRESETS.map(p =>
  '<button data-preset="' + p[0] + '">' + p[1] + '</button>').join("");
function applyPreset(k) {
  curPreset = k;
  const r = presetRange(k);
  document.getElementById("from").value = r[0];
  document.getElementById("to").value = r[1];
  markPreset();
  loadUsage();
}
function markPreset() {
  document.querySelectorAll("#presets button").forEach(b =>
    b.className = (b.dataset.preset === curPreset) ? "on" : "");
}
const KDATE = s => { const p = String(s).split("-");
  return p.length === 3 ? Number(p[0]) + "년 " + Number(p[1]) + "월 " + Number(p[2]) + "일" : s; };
function periodLabel(f, t) {
  document.getElementById("periodText").textContent =
    (f <= "2000-01-01" ? "전체 기간" : KDATE(f)) + " ~ " + KDATE(t);
  const days = Math.round((Date.parse(t) - Date.parse(f)) / 86400000) + 1;
  document.getElementById("periodLen").textContent =
    (f <= "2000-01-01" || !isFinite(days)) ? "" : "(" + nf(days) + "일간)";
  return days;
}

/* ---- 묶기 ---- */
// "사람" 은 뺐다. 윈도우 계정명이라 대부분 그냥 "user" 여서 누가 만들었는지 구분이
// 안 되고(실측: 871장 중 866장이 user/User/USER), 구분되는 척하는 눈금이 제일 나쁘다.
// PC 이름은 본인 이름으로 지어둔 사람이 많아 그나마 사람에 가깝다.
// 전체 / 진행 / 종료. 표시만 접는 게 아니라 합계와 그래프까지 같이 걸린다.
const STATUSES = [["all", "전체"], ["live", "진행 중"], ["archived", "종료"]];
let curStatus = "all";
document.getElementById("statusChips").innerHTML = STATUSES.map(x =>
  '<button data-status="' + x[0] + '">' + x[1] + '</button>').join("");
function markStatus() {
  document.querySelectorAll("#statusChips button").forEach(b =>
    b.className = (b.dataset.status === curStatus) ? "on" : "");
}
const statusName = k => (STATUSES.find(x => x[0] === k) || ["", ""])[1];

const GBS = [["project", "프로젝트"], ["team", "팀"],
             ["model", "모델"], ["machine", "PC"], ["day", "날짜"]];
let curGb = "project";
document.getElementById("gbChips").innerHTML = GBS.map(g =>
  '<button data-gb="' + g[0] + '">' + g[1] + '</button>').join("");
function markGb() {
  document.querySelectorAll("#gbChips button").forEach(b =>
    b.className = (b.dataset.gb === curGb) ? "on" : "");
}
const gbName = k => (GBS.find(g => g[0] === k) || [k, k])[1];

document.addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.preset) { applyPreset(b.dataset.preset); return; }
  if (b.dataset.gb) { curGb = b.dataset.gb; markGb(); loadUsage(); return; }
  if (b.dataset.status) { curStatus = b.dataset.status; markStatus(); loadUsage(); return; }
  if (b.dataset.offTeam) {
    await api("/admin/team", { method: "POST", body: JSON.stringify(
      { id: b.dataset.offTeam, name: b.dataset.name, active: false }) });
    loadCatalog();
  } else if (b.dataset.onTeam) {
    await api("/admin/team", { method: "POST", body: JSON.stringify(
      { id: b.dataset.onTeam, name: b.dataset.name, active: true }) });
    loadCatalog();
  } else if (b.dataset.offProj) {
    await api("/admin/project", { method: "POST", body: JSON.stringify(
      { id: b.dataset.offProj, name: b.dataset.name, active: false }) });
    loadCatalog();
  } else if (b.dataset.onProj) {
    await api("/admin/project", { method: "POST", body: JSON.stringify(
      { id: b.dataset.onProj, name: b.dataset.name, active: true }) });
    loadCatalog();
  } else if (b.dataset.delTeam || b.dataset.delProj) {
    const isTeam = Boolean(b.dataset.delTeam);
    const id = b.dataset.delTeam || b.dataset.delProj;
    if (!confirm('"' + b.dataset.name
               + '" 을(를) 목록에서 완전히 지울까요? 사용 기록이 한 건이라도 있으면 지워지지 않습니다.')) return;
    const d = await api(isTeam ? "/admin/team" : "/admin/project",
      { method: "POST", body: JSON.stringify({ id, name: b.dataset.name, delete: true }) });
    if (!d.ok) alert(d.error || "실패");
    loadCatalog();
  } else if (b.dataset.savePrice) {
    savePrice(b.dataset.savePrice, b.dataset.pid, b.dataset.eff);
  }
});

/* ---- 일별 막대 (라이브러리 없이 SVG 로 직접) ---- */
// 기록이 있는 날만 그리면 빈 날이 접혀 막대 간격이 날짜와 어긋난다 — 기간 전체를 깔아둔다.
// 너무 긴 구간(1년+)은 그대로 두면 막대가 머리카락이 되므로 있는 날만 보여준다.
function fillDays(from, to, rows) {
  const a = Date.parse(from), b = Date.parse(to);
  if (!isFinite(a) || !isFinite(b) || b < a) return rows;
  const n = Math.round((b - a) / 86400000) + 1;
  if (n > 120) return rows;
  const by = {};
  rows.forEach(r => { by[r.day] = r; });
  const out = [];
  for (let i = 0; i < n; i++) {
    const day = new Date(a + i * 86400000).toISOString().slice(0, 10);
    out.push(by[day] || { day, images: 0, cost_usd: 0, cost_krw: 0 });
  }
  return out;
}
function trendSvg(days, useKrw) {
  if (!days.length) return '<div class="empty">이 기간에 기록이 없습니다.</div>';
  const W = 1000, HH = 160, PB = 22, PL = 4;
  const val = d => useKrw ? (d.cost_krw || 0) : (d.cost_usd || 0);
  const max = Math.max.apply(null, days.map(val).concat([0])) || 1;
  const n = days.length, slot = (W - PL * 2) / n, bw = Math.max(2, Math.min(38, slot * 0.68));
  let s = '<svg class="chart" viewBox="0 0 ' + W + ' ' + HH + '" preserveAspectRatio="none">';
  for (let i = 0; i <= 3; i++) {
    const y = PB + (HH - PB * 2) * i / 3;
    s += '<line class="gl" x1="0" y1="' + y.toFixed(1) + '" x2="' + W + '" y2="' + y.toFixed(1) + '"/>';
  }
  days.forEach((d, i) => {
    const v = val(d), h = Math.max(1, (HH - PB * 2) * v / max);
    const x = PL + slot * i + (slot - bw) / 2, y = HH - PB - h;
    s += '<rect class="bb" x="' + x.toFixed(1) + '" y="' + y.toFixed(1) + '" width="' + bw.toFixed(1)
       + '" height="' + h.toFixed(1) + '" rx="2"><title>' + esc(d.day) + '  '
       + (useKrw ? krw(d.cost_krw) : usd(d.cost_usd)) + '  ' + nf(d.images) + '장</title></rect>';
  });
  // 라벨은 첫·중간·끝만. 30일치 날짜를 다 찍으면 읽을 수 없는 띠가 된다.
  [0, Math.floor(n / 2), n - 1].filter((v, i, a) => a.indexOf(v) === i).forEach(i => {
    const x = PL + slot * i + slot / 2;
    s += '<text x="' + x.toFixed(1) + '" y="' + (HH - 6) + '" text-anchor="middle">'
       + esc(days[i].day.slice(5)) + '</text>';
  });
  s += '<text x="2" y="14">' + (useKrw ? krw(max) : usd(max)) + '</text>';
  return s + '</svg><div class="legend">막대 하나가 하루입니다. 올려두면 그 날 금액과 장수가 보입니다.</div>';
}

/* ---- 비중 막대 ---- */
function shareBars(rows, total, useKrw) {
  if (!rows.length) return "";
  const val = r => useKrw ? (r.cost_krw || 0) : (r.cost_usd || 0);
  const top = rows.slice(0, 8);
  const rest = rows.slice(8).reduce((a, r) => a + val(r), 0);
  let h = '<table style="margin-bottom:14px">';
  top.forEach(r => {
    const v = val(r);
    h += '<tr><td style="width:34%">' + esc(r.label)
       + (r.archived ? ' <span class="pill arch">보관</span>' : '')
       + '</td><td><div class="bar"><i style="width:' + (total > 0 ? (v / total * 100) : 0).toFixed(1)
       + '%"></i></div></td><td class="num" style="width:120px">'
       + (useKrw ? krw(v) : usd(v)) + '</td><td class="num muted" style="width:62px">'
       + pct(v, total) + '</td></tr>';
  });
  if (rest > 0) {
    h += '<tr><td class="muted">그 외 ' + (rows.length - top.length) + '개</td>'
       + '<td><div class="bar"><i style="width:' + (total > 0 ? (rest / total * 100) : 0).toFixed(1)
       + '%;background:#4a4a55"></i></div></td><td class="num muted">'
       + (useKrw ? krw(rest) : usd(rest)) + '</td><td class="num muted">' + pct(rest, total) + '</td></tr>';
  }
  return h + '</table>';
}

// "3분 전" 같은 상대 표기. 서버가 내려준 now 를 기준으로 재서 이 PC 시계가
// 틀어져 있어도 "음수 전" 같은 숫자가 안 나온다.
function agoMin(now, then) {
  if (!then) return null;
  const a = Date.parse(String(now).replace(" ", "T") + "Z");
  const b = Date.parse(String(then).replace(" ", "T") + "Z");
  if (!isFinite(a) || !isFinite(b)) return null;
  return Math.max(0, Math.round((a - b) / 60000));
}
function agoText(m) {
  if (m === null) return "기록 없음";
  if (m < 1) return "방금";
  if (m < 60) return m + "분 전";
  if (m < 1440) return Math.floor(m / 60) + "시간 전";
  return Math.floor(m / 1440) + "일 전";
}
function hs(cls, label, value, when) {
  return '<div class="hs ' + cls + '"><span class="dot"></span><b>' + esc(label) + '</b> '
       + esc(value) + (when ? ' <span class="when">' + esc(when) + '</span>' : '') + '</div>';
}

async function loadHealth() {
  const el = document.getElementById("health");
  const d = await api("/admin/health");
  if (!d.ok) { el.innerHTML = hs("bad", "상태", "확인할 수 없습니다"); return; }

  // 동기화는 1분 크론이다. 10분 넘게 소식이 없으면 멈춘 것으로 본다.
  const sy = d.sync || {};
  const sm = agoMin(d.now, sy.at);
  const syncCls = !sy.at ? "bad" : (!sy.ok ? "bad" : (sm > 10 ? "warn" : ""));
  const syncTxt = !sy.at ? "돈 적 없음" : (sy.ok ? "정상" : "실패");

  // 사용량은 밤에 0 인 게 정상이라 '없음' 을 빨갛게 하지 않는다. 시각만 보여준다.
  const um = agoMin(d.now, d.usage.last_at);

  el.innerHTML =
      hs(syncCls, "시트 동기화", syncTxt, agoText(sm) + " 확인")
    + hs("", "사용량 수집", "마지막 기록", agoText(um))
    + hs("", "오늘", nf(d.usage.today_images) + "장", "오전 9시부터")
    + hs(d.fx ? "" : "warn", "환율", d.fx ? (nf(Math.round(d.fx.usd_krw)) + "원") : "없음",
         d.fx ? d.fx.day : "");
}

async function loadUsage() {
  markPreset(); markGb(); markStatus();
  loadHealth();
  const f = document.getElementById("from").value || "2000-01-01";
  const t = document.getElementById("to").value || "2999-12-31";
  const days = periodLabel(f, t);
  // 지금 무엇을 보고 있는지 기간 옆에 붙인다 — 화면을 캡처해 공유할 때
  // "진행 중만 본 숫자" 인지 "전체" 인지가 안 보이면 오해를 부른다.
  const lenEl = document.getElementById("periodLen");
  if (curStatus !== "all") {
    lenEl.textContent = (lenEl.textContent ? lenEl.textContent + " " : "")
      + "· " + statusName(curStatus) + "인 건만";
  }
  document.getElementById("trend").innerHTML = '<div class="empty">불러오는 중…</div>';
  const d = await api("/admin/usage?from=" + f + "&to=" + t + "&group_by=" + curGb
                    + "&status=" + curStatus);
  const tbl = document.getElementById("usageTable");
  if (!d.ok) {
    document.getElementById("kpis").innerHTML = "";
    document.getElementById("trend").innerHTML = "";
    tbl.innerHTML = '<div class="err" style="padding:14px 2px">' + esc(d.error || "조회 실패") + '</div>';
    return;
  }
  const rate = d.usd_krw || 0;
  // 그 날 환율로 이미 SQL 이 환산해 준다. 환율 이력이 아직 없으면(첫 실행) 최신 값으로 메운다.
  const totalKrw = d.total_cost_krw || (d.total_cost_usd * rate);
  const useKrw = totalKrw > 0;
  const rows = (d.rows || []).map(r => ({ ...r, cost_krw: r.cost_krw || (r.cost_usd * rate) }));
  const dayRows = (d.days || []).map(r => ({ ...r, cost_krw: r.cost_krw || (r.cost_usd * rate) }));

  const perDay = days > 0 ? totalKrw / days : 0;
  const busiest = dayRows.slice().sort((a, b) => (b.cost_krw || 0) - (a.cost_krw || 0))[0];
  document.getElementById("kpis").innerHTML =
      kpi("총 비용", useKrw ? krw(totalKrw) : usd(d.total_cost_usd),
          useKrw ? usd(d.total_cost_usd) : "환율을 아직 못 받았습니다")
    + kpi("이미지", nf(d.total_images) + "장",
          (days > 0 ? "하루 평균 " + avg(d.total_images / days) + "장" : "")
          + (d.failed_attempts > 0 ? " · 이미지 없이 청구된 시도 " + nf(d.failed_attempts) + "건("
             + (useKrw ? krw(d.failed_cost_krw) : usd(d.failed_cost_usd)) + ") 포함" : ""))
    + kpi("하루 평균 비용", useKrw ? krw(perDay) : usd(d.total_cost_usd / Math.max(days, 1)),
          busiest ? "가장 많은 날 " + busiest.day + " · " + (useKrw ? krw(busiest.cost_krw) : usd(busiest.cost_usd)) : "")
    + (d.unpriced_images > 0
        ? kpi("단가 미설정", nf(d.unpriced_images) + "장", "단가 탭에서 채우면 이 기간 금액이 다시 계산됩니다", true)
        : kpi("단가 확인", "전부 확인됨", "이 기간의 모든 모델에 단가가 있습니다"))
    + (d.no_credit_rows > 0
        ? kpi("금액 미확인", nf(d.no_credit_rows) + "건", "업체가 차감 크레딧을 알려 주지 않아 합계에 빠진 건입니다", true) : "");

  document.getElementById("trend").innerHTML = trendSvg(fillDays(f, t, dayRows), useKrw);

  if (!rows.length) {
    document.getElementById("shareChart").innerHTML = "";
    tbl.innerHTML = '<div class="empty">이 기간에 기록이 없습니다.</div>';
    return;
  }
  document.getElementById("shareChart").innerHTML = shareBars(rows, totalKrw || d.total_cost_usd, useKrw);

  let h = '<table><tr><th>' + esc(gbName(curGb)) + '</th><th class="num">장수</th>'
        + '<th class="num">비중</th>' + (useKrw ? '<th class="num">비용(원)</th>' : '')
        + '<th class="num">비용(USD)</th><th class="num">기간</th></tr>';
  for (const r of rows) {
    const v = useKrw ? r.cost_krw : r.cost_usd;
    h += '<tr><td>' + esc(r.label)
      + (r.archived ? ' <span class="pill arch">보관</span>' : '')
      + (r.unpriced > 0 ? ' <span class="pill">단가없음</span>' : '')
      + (r.no_credit > 0 ? ' <span class="pill">금액 미확인 ' + nf(r.no_credit) + '</span>' : '') + '</td>'
      + '<td class="num">' + nf(r.images) + '</td>'
      + '<td class="num muted">' + pct(v, useKrw ? totalKrw : d.total_cost_usd) + '</td>'
      + (useKrw ? '<td class="num">' + krw(r.cost_krw) + '</td>' : '')
      + '<td class="num muted">' + usd(r.cost_usd) + '</td>'
      + '<td class="num muted">' + esc(r.first_day === r.last_day ? r.first_day
          : (String(r.first_day).slice(5) + "~" + String(r.last_day).slice(5))) + '</td></tr>';
  }
  h += '<tfoot><tr><td>합계</td><td class="num">' + nf(d.total_images) + '</td><td class="num">100%</td>'
     + (useKrw ? '<td class="num">' + krw(totalKrw) + '</td>' : '')
     + '<td class="num">' + usd(d.total_cost_usd) + '</td><td></td></tr></tfoot></table>';
  tbl.innerHTML = h;
  document.getElementById("fxLine").textContent = d.usd_krw
    ? "1 USD = " + nf(Math.round(d.usd_krw)) + "원 (" + d.fx_day + " 기준)" : "";
}
function kpi(k, v, s, flag) {
  return '<div class="kpi' + (flag ? ' flag' : '') + '"><div class="k">' + esc(k) + '</div>'
       + '<div class="v">' + esc(v) + '</div><div class="s">' + esc(s || "") + '</div></div>';
}

/* ---- 팀 · 프로젝트 ---- */
function catTable(items, kind) {
  const live = items.filter(x => x.active), arch = items.filter(x => !x.active);
  const off = kind === "team" ? "data-off-team" : "data-off-proj";
  const on = kind === "team" ? "data-on-team" : "data-on-proj";
  const del = kind === "team" ? "data-del-team" : "data-del-proj";
  const tag = x => (x.source === "sheet") ? '' : ' <span class="pill arch">직접</span>';
  const mk = (list, btn, cls, withDel) => '<table>' + list.map(x =>
      '<tr><td>' + esc(x.name) + tag(x) + '</td><td class="muted" style="font-size:11px">' + esc(x.id) + '</td>'
    + '<td class="num"><button class="ghost" ' + btn + '="' + esc(x.id) + '" data-name="'
    + esc(x.name) + '">' + cls + '</button>'
    + (withDel ? ' <button class="ghost" ' + del + '="' + esc(x.id) + '" data-name="'
                 + esc(x.name) + '">삭제</button>' : '')
    + '</td></tr>').join("") + '</table>';
  // 앱 목록에 보이는 것은 높이를 정해 스크롤, 보관된 것은 접어 둔다(펼친 상태는 catOpen 이 기억).
  let h = live.length
    ? '<div class="sub catHead">' + (kind === "team" ? "사용 중 " : "진행 중 ") + live.length + '개</div>'
      + '<div class="catScroll" data-scroll="' + kind + '-live">' + mk(live, off, "보관", false) + '</div>'
    : '<div class="empty">아직 없습니다. 추가하면 앱에서 바로 보입니다.</div>';
  if (arch.length) {
    h += '<details class="arch" data-kind="' + kind + '"' + (catOpen[kind] ? ' open' : '') + '>'
       + '<summary>보관됨 ' + arch.length + '개 '
       + '<span class="muted">&mdash; 앱 목록에는 안 보이지만 지난 비용은 리포트에 남아 있습니다</span></summary>'
       + '<div class="catScroll" data-scroll="' + kind + '-arch">' + mk(arch, on, "되살리기", true) + '</div>'
       + '</details>';
  }
  return h;
}
const catOpen = { team: false, proj: false };
async function loadSync() {
  const d = await api("/admin/sync");
  const el = document.getElementById("syncLast");
  const l = d && d.last;
  if (!l) { el.textContent = "아직 동기화한 적이 없습니다."; return; }
  // 서버 시각은 UTC 라 그대로 쓰면 9시간 늦게 보인다. PC 탭처럼 한국 시각으로.
  const when = kst(l.at);
  const chg = kst(l.changed_at);
  if (!l.ok) {
    el.innerHTML = '<span class="err">마지막 시도 ' + esc(when) + ' 실패 &mdash; '
                 + esc(l.detail || "") + '</span>';
    return;
  }
  el.innerHTML = '마지막 확인 ' + esc(when) + ' &middot; ' + esc(l.detail || "")
    + (chg ? '<br><span class="muted">마지막 변경 ' + esc(chg) + '</span>' : '');
}
async function runSync() {
  const b = document.getElementById("syncBtn");
  b.disabled = true; b.textContent = "동기화 중…";
  const d = await api("/admin/sync", { method: "POST", body: "{}" });
  b.disabled = false; b.textContent = "지금 동기화";
  if (!d.ok) alert(d.error || "동기화 실패");
  loadSync(); loadCatalog();
}

/* ---- 변경 잠금 ---- */
function renderLock() {
  // 팀·프로젝트 · 단가 · PC 탭이 같은 잠금을 쓴다.
  document.querySelectorAll(".lockBar").forEach(el => {
    el.innerHTML = locked()
      ? '<div class="row" style="justify-content:space-between">'
        + '<div><b>변경이 잠겨 있습니다</b><div class="sub" style="margin-top:4px">'
        + '목록은 볼 수 있습니다. 추가·보관·되살리기·삭제·동기화, 단가 수정, PC 승인·끊기는 비밀번호를 한 번 더 넣어야 합니다.</div></div>'
        + '<button class="go" onclick="unlockSetup()">잠금 해제</button></div>'
      : '<div class="row" style="justify-content:space-between">'
        + '<div><b class="ok">변경할 수 있습니다</b><div class="sub" style="margin-top:4px">'
        + '이 창을 닫으면 다시 잠깁니다.</div></div>'
        + '<button class="ghost" onclick="lockSetup()">다시 잠그기</button></div>';
  });
  document.querySelectorAll("#pane-pc button[data-deny],#pane-pc button[data-revoke],#pane-price button[data-save-price]")
    .forEach(b => { b.disabled = locked(); });
  ["enrollCode", "enrollBtn"].forEach(id => {
    const x = document.getElementById(id);
    if (x) x.disabled = locked();
  });
  // 잠겨 있으면 버튼을 눌러도 안 되게 미리 막는다 — 눌러보고 실패하는 것보다 낫다.
  document.querySelectorAll("#pane-setup button[data-off-team],#pane-setup button[data-on-team],"
    + "#pane-setup button[data-off-proj],#pane-setup button[data-on-proj],"
    + "#pane-setup button[data-del-team],#pane-setup button[data-del-proj]")
    .forEach(b => { b.disabled = locked(); });
  ["tName", "pName", "syncBtn"].forEach(id => {
    const x = document.getElementById(id);
    if (x) x.disabled = locked();
  });
  document.querySelectorAll("#pane-setup .go").forEach(b => {
    if (b.textContent === "추가") b.disabled = locked();
  });
}
async function unlockSetup() {
  const v = (prompt("변경 비밀번호") || "").trim();
  if (!v) return;
  SETUP = v;
  const d = await api("/admin/setup-check", { method: "POST", body: "{}" });
  if (!d.ok) { SETUP = ""; sessionStorage.removeItem(SETUP_LS); renderLock();
               return alert(d.locked ? d.error : "비밀번호가 맞지 않습니다."); }
  sessionStorage.setItem(SETUP_LS, v);
  renderLock();
}
function lockSetup() {
  SETUP = ""; sessionStorage.removeItem(SETUP_LS); renderLock();
}

async function loadCatalog() {
  const d = await api("/admin/catalog");
  // 보관·되살리기를 누를 때마다 목록을 새로 그린다 — 스크롤이 맨 위로 튀지 않게 자리를 기억해 둔다.
  const pos = {};
  document.querySelectorAll("#pane-setup .catScroll").forEach(el => { pos[el.dataset.scroll] = el.scrollTop; });
  document.getElementById("teamList").innerHTML = catTable(d.teams || [], "team");
  document.getElementById("projList").innerHTML = catTable(d.projects || [], "proj");
  document.querySelectorAll("#pane-setup .catScroll").forEach(el => { el.scrollTop = pos[el.dataset.scroll] || 0; });
  document.querySelectorAll("#pane-setup details.arch").forEach(el =>
    el.addEventListener("toggle", () => { catOpen[el.dataset.kind] = el.open; }));
  renderLock();          // 버튼이 새로 그려졌으니 잠금 상태를 다시 입힌다
}
async function addTeam() {
  const name = document.getElementById("tName").value.trim();
  if (!name) return;
  const d = await api("/admin/team", { method: "POST", body: JSON.stringify({ name }) });
  if (!d.ok) return alert(d.error || "실패");
  document.getElementById("tName").value = "";
  loadCatalog();
}
async function addProject() {
  const name = document.getElementById("pName").value.trim();
  if (!name) return alert("이름을 입력하세요");
  const d = await api("/admin/project", { method: "POST", body: JSON.stringify({ name }) });
  if (!d.ok) return alert(d.error || "실패");
  document.getElementById("pName").value = "";
  loadCatalog();
}

/* ---- 단가 · 환율 ---- */
async function loadPrices() {
  const d = await api("/admin/prices");
  const rows = d.prices || [];
  let h = '<table><tr><th>모델</th><th>적용 시작</th><th>방식</th>'
        + '<th class="num">입력 텍스트 / 이미지 (1M)</th><th class="num">출력 이미지 / 텍스트·생각 (1M)</th>'
        + '<th class="num">장당</th><th class="num">장당(고화소)</th><th class="num">픽셀 기준</th>'
        + '<th class="num">장당(고화소2) / 픽셀 기준2</th>'
        + '<th class="num">레퍼런스 장당 / 무료</th><th class="num">크레딧당</th><th>상태</th><th></th></tr>';
  rows.forEach((p, i) => {
    const id = "p_" + i;
    const latest = !rows.some(q => q.model === p.model && q.effective_from > p.effective_from);
    h += '<tr><td>' + esc(p.model) + '<div class="muted" style="font-size:11px">' + esc(p.note || "") + '</div></td>'
      + '<td class="muted">' + esc(p.effective_from)
      + (latest ? ' <span class="ok" style="font-size:11px">현재</span>' : '') + '</td>'
      + '<td><select id="' + id + '_mode"><option value="token"' + (p.mode === "token" ? " selected" : "") + '>토큰</option>'
      + '<option value="image"' + (p.mode === "image" ? " selected" : "") + '>장수</option>'
      + '<option value="credit"' + (p.mode === "credit" ? " selected" : "") + '>크레딧</option></select></td>'
      + '<td class="num"><input id="' + id + '_it" value="' + p.in_text_per_m + '" size="4"> / '
      + '<input id="' + id + '_ii" value="' + p.in_image_per_m + '" size="4"></td>'
      + '<td class="num"><input id="' + id + '_o" value="' + p.out_per_m + '" size="5"> / '
      + '<input id="' + id + '_ot" value="' + (p.out_text_per_m || 0) + '" size="4"></td>'
      + '<td class="num"><input id="' + id + '_pi" value="' + p.per_image + '" size="5"></td>'
      + '<td class="num"><input id="' + id + '_ph" value="' + p.per_image_hi + '" size="5"></td>'
      + '<td class="num"><input id="' + id + '_px" value="' + p.px_threshold + '" size="8"></td>'
      + '<td class="num"><input id="' + id + '_ph2" value="' + (p.per_image_hi2 || 0) + '" size="5"> / '
      + '<input id="' + id + '_px2" value="' + (p.px_threshold2 || 0) + '" size="8"></td>'
      + '<td class="num"><input id="' + id + '_ip" value="' + p.in_per_image + '" size="5"> / '
      + '<input id="' + id + '_if" value="' + p.in_free_count + '" size="2"></td>'
      + '<td class="num"><input id="' + id + '_pc" value="' + (p.per_credit || 0) + '" size="5"></td>'
      + '<td>' + (p.verified ? '<span class="ok">확인됨</span>' : '<span class="pill">확인 필요</span>') + '</td>'
      + '<td class="num"><button class="ghost" data-save-price="' + esc(p.model) + '" data-pid="' + id
      + '" data-eff="' + esc(p.effective_from) + '">이 행 수정</button>'
      + (latest ? ' <button class="ghost" data-save-price="' + esc(p.model) + '" data-pid="' + id
                  + '" data-eff="today">오늘부터 새 단가</button>' : '')
      + '</td></tr>';
  });
  // 저장하면 표를 새로 그린다 — 고치던 자리에서 맨 위로 튀지 않게 스크롤을 되돌린다.
  const box = document.getElementById("priceTable");
  const top = box.scrollTop, left = box.scrollLeft;
  box.innerHTML = h + '</table>';
  box.scrollTop = top; box.scrollLeft = left;
  renderLock();
}
// "이 행 수정" 은 오타 정정, "오늘부터 새 단가" 는 시점을 새로 여는 것이다.
// 단가가 바뀐 걸 기존 행에 덮어쓰면 지난달 집계까지 새 단가로 다시 계산된다.
async function savePrice(model, id, eff) {
  if (locked()) return alert("먼저 잠금을 해제하세요.");
  const v = k => document.getElementById(id + k).value;
  const when = eff === "today" ? new Date().toISOString().slice(0, 10) : eff;
  if (eff === "today" && !confirm(when + " 부터 적용되는 새 단가로 넣습니다. 그 전 기간은 지금 단가 그대로 남습니다.")) return;
  const d = await api("/admin/prices", { method: "POST", body: JSON.stringify({
    model, effective_from: when, mode: v("_mode"),
    in_text_per_m: v("_it"), in_image_per_m: v("_ii"), out_per_m: v("_o"), out_text_per_m: v("_ot"),
    per_image: v("_pi"), per_image_hi: v("_ph"), px_threshold: v("_px"),
    per_image_hi2: v("_ph2"), px_threshold2: v("_px2"),
    in_per_image: v("_ip"), in_free_count: v("_if"), per_credit: v("_pc"), verified: 1 }) });
  if (!d.ok) return alert(d.error || "실패");
  loadPrices();
}
async function loadFx() {
  const d = await api("/admin/fx");
  document.getElementById("fxNow").textContent = (d.ok && d.usd_krw)
    ? ("1 USD = " + nf(Math.round(d.usd_krw)) + "원  (" + d.day + " 기준)")
    : "아직 받아온 환율이 없습니다";
}
async function refreshFx() { await api("/admin/fx?refresh=1"); loadFx(); loadUsage(); }

/* ---- PC: 새 PC 승인 · 끊기 ---- */
// 이 페이지는 서버 코드의 문자열 안에 들어 있어서 백슬래시·백틱을 쓰지 않는다.
const NL = String.fromCharCode(10);
// 서버 시각(UTC)을 한국 시각으로: "2026-10-08T03:12:00" -> "10-08 12:12"
function kst(s) {
  if (!s) return "";
  const d = new Date(String(s).replace(" ", "T") + (/Z$/.test(String(s)) ? "" : "Z"));
  if (isNaN(d.getTime())) return String(s);
  return new Date(d.getTime() + 9 * 3600 * 1000).toISOString().slice(5, 16).replace("T", " ");
}
async function loadEnroll() {
  const d = await api("/admin/enroll");
  const el = document.getElementById("enrollList");
  if (!el) return;
  const p = d.pending || [], r = d.recent || [];
  let h = p.length
    ? '<div class="sub" style="margin-bottom:6px">승인을 기다리는 PC (번호는 그 PC 화면에 있습니다)</div>'
      + '<table><thead><tr><th>요청 시각</th><th>PC 이름</th><th>윈도우 사용자</th><th>IP</th><th></th></tr></thead><tbody>'
      + p.map(x => '<tr><td>' + esc(kst(x.created_at)) + '</td><td><b>' + esc(x.machine) + '</b></td><td>'
        + esc(x.user) + '</td><td class="muted">' + esc(x.ip) + '</td><td class="num">'
        + '<button class="ghost" data-deny="' + esc(x.req_id) + '">거절</button></td></tr>').join("")
      + '</tbody></table>'
    : '<div class="empty">승인을 기다리는 PC 가 없습니다.</div>';
  if (r.length) {
    const st = { approved: "승인", denied: "거절" };
    h += '<div class="sub" style="margin:12px 0 6px">최근 24시간 처리</div><table><tbody>'
      + r.map(x => '<tr><td class="muted">' + esc(kst(x.decided_at)) + '</td><td>' + esc(x.machine)
        + '</td><td>' + esc(x.user) + '</td><td>' + (st[x.status] || esc(x.status))
        + (x.status === "approved"
            ? (x.picked_up_at ? ' <span class="ok">· 앱이 받아감</span>' : ' <span class="muted">· 앱이 아직 안 받아감</span>')
            : '')
        + '</td></tr>').join("") + '</tbody></table>';
  }
  el.innerHTML = h;
  el.querySelectorAll("button[data-deny]").forEach(b => { b.onclick = () => denyReq(b.dataset.deny); });
  renderLock();
}
async function approveCode() {
  if (locked()) return alert("먼저 잠금을 해제하세요.");
  const box = document.getElementById("enrollCode");
  const code = box.value.replace(/[^0-9]/g, "");
  if (code.length !== 4) return alert("번호 4자리를 넣어 주세요.");
  // 먼저 그 번호가 어느 PC 인지 받아 보여주고, 확인을 받은 뒤에만 승인한다.
  const pv = await api("/admin/enroll/approve", { method: "POST", body: JSON.stringify({ code }) });
  if (!pv.ok) return alert(pv.need_setup ? "먼저 잠금을 해제하세요." : (pv.error || "승인하지 못했습니다."));
  if (!confirm("이 PC 를 승인할까요?" + NL + NL + "PC 이름: " + pv.machine + NL + "윈도우 사용자: " + pv.user
      + NL + "요청 시각: " + kst(pv.created_at) + NL + "접속 IP: " + pv.ip
      + (pv.existing ? NL + NL + "주의: 같은 이름의 PC 가 이미 사용 중입니다 (마지막 실행 " + kst(pv.existing.last_seen)
          + (pv.existing.last_ip ? ", IP " + pv.existing.last_ip : "") + ")." + NL
          + "그 PC 를 다시 설치한 것이면 승인하세요. 아니면 취소하고 누구인지 먼저 확인하세요." : ""))) return;
  const d = await api("/admin/enroll/approve", { method: "POST", body: JSON.stringify({ code, confirm: true }) });
  if (!d.ok) return alert(d.error || "승인하지 못했습니다.");
  box.value = "";
  alert("승인했습니다. " + d.machine + " 의 앱이 몇 초 안에 알아서 쓸 수 있게 됩니다."
    + (d.reused ? NL + NL + "이 PC 가 예전에 쓰던 출입증을 그대로 이어받았습니다 (PC 기록이 이어집니다)." : ""));
  loadEnroll(); loadPcs();
}
async function denyReq(id) {
  if (!confirm("이 요청을 거절할까요? 그 PC 는 앱을 다시 켜서 새 번호를 받아야 합니다.")) return;
  const d = await api("/admin/enroll/deny", { method: "POST", body: JSON.stringify({ req_id: id }) });
  if (!d.ok) return alert(d.need_setup ? "먼저 잠금을 해제하세요." : (d.error || "거절하지 못했습니다."));
  loadEnroll();
}
let pcOpen = false;
async function loadPcs() {
  const d = await api("/admin/tokens");
  const el = document.getElementById("pcList");
  if (!el) return;
  // PC 이름을 바꿨으면 "새 이름 (처음 이름)" — 사용량 탭의 PC 보기와 같은 규칙.
  const name = t => (t.current_name && t.current_name !== t.machine)
    ? (t.current_name + " (" + t.machine + ")") : (t.machine || "?");
  // 평문 키가 남은 PC 를 맨 위로, 끊긴 PC 는 맨 아래로.
  const rank = t => t.revoked ? 2 : (Array.isArray(t.plain_left) && t.plain_left.length) ? 0 : 1;
  const rows = (d.tokens || []).slice().sort((a, b) =>
    (rank(a) - rank(b)) || name(a).localeCompare(name(b), "ko", { numeric: true }));
  if (!rows.length) { el.innerHTML = '<div class="empty">등록된 PC 가 없습니다.</div>'; return; }
  const live = rows.filter(t => !t.revoked);
  const nClean = live.filter(t => Array.isArray(t.plain_left) && !t.plain_left.length).length;
  const nLeft = live.filter(t => Array.isArray(t.plain_left) && t.plain_left.length).length;
  // 어디서 접속하는지: 마지막으로 키를 받아 간 공인 IP(앱을 켤 때마다 갱신). 사무실 PC 들은 보통
  // 같은 주소 하나로 묶이니, 대수가 적은 주소가 집·외부에서 쓰는 PC 다.
  const ipCount = {};
  live.forEach(t => { if (t.last_ip) ipCount[t.last_ip] = (ipCount[t.last_ip] || 0) + 1; });
  const ipTop = Object.keys(ipCount).sort((a, b) => ipCount[b] - ipCount[a]);
  // 사무실은 공인 주소를 여러 개 쓴다(실측: 27·11·11·10대). "제일 많은 주소가 아니면 밖" 으로 보면
  // 사무실 PC 수십 대가 다 걸린다. 그래서 2대 이하만 쓰는 주소만 "다른 곳" 으로 표시한다.
  const rareIp = ip => ipCount[ip] <= 2 && ipTop.length > 1 && ipCount[ipTop[0]] >= 5;
  // 사용 중인 PC 는 정해진 높이 안에서 스크롤(머리줄 고정), 끊긴 PC 는 접어 둔다(펼친 상태는 pcOpen 이 기억).
  const head = '<thead><tr><th>PC</th><th>윈도우 사용자</th><th>앱 버전</th><th>마지막 실행</th><th>IP</th><th>상태</th><th>평문 키</th><th></th></tr></thead>';
  const gone = rows.filter(t => t.revoked);
  const pos = {};
  el.querySelectorAll(".pcScroll").forEach(b => { pos[b.dataset.scroll] = [b.scrollTop, b.scrollLeft]; });
  el.innerHTML = '<div class="sub" style="margin-bottom:6px">사용 중 ' + live.length + '대'
    + (rows.length > live.length ? ' · 끊김 ' + (rows.length - live.length) + '대' : '')
    + ' &nbsp;|&nbsp; 평문 키: <span class="ok">정리됨 ' + nClean + '</span>'
    + (nLeft ? ' · <span class="pill">남음 ' + nLeft + '</span>' : ' · 남음 0')
    + ' · 확인 전 ' + (live.length - nClean - nLeft) + '</div>'
    + (ipTop.length ? '<div class="sub" style="margin-bottom:8px">접속 IP: '
        + ipTop.slice(0, 6).map(ip => esc(ip) + ' ×' + ipCount[ip]).join(" · ")
        + (ipTop.length > 6 ? ' 외 ' + (ipTop.length - 6) + '곳' : '') + '</div>' : '')
    + (live.length ? '<div class="pcScroll" data-scroll="pc-live"><table>' + head + '<tbody>' + live.map(pcRow).join("") + '</tbody></table></div>'
                   : '<div class="empty">사용 중인 PC 가 없습니다.</div>')
    + (gone.length ? '<details class="arch" id="pcGone"' + (pcOpen ? ' open' : '') + '><summary>끊긴 PC ' + gone.length + '대 '
        + '<span class="muted">&mdash; 키를 더 받지 못합니다. 지난 사용량은 리포트에 남아 있습니다</span></summary>'
        + '<div class="pcScroll" data-scroll="pc-gone"><table>' + head + '<tbody>' + gone.map(pcRow).join("") + '</tbody></table></div></details>'
      : '');
  el.querySelectorAll(".pcScroll").forEach(b => { const p = pos[b.dataset.scroll]; if (p) { b.scrollTop = p[0]; b.scrollLeft = p[1]; } });
  const gd = document.getElementById("pcGone");
  if (gd) gd.addEventListener("toggle", () => { pcOpen = gd.open; });
  function pcRow(t) {
    return '<tr' + (t.revoked ? ' class="muted"' : '') + '><td><b>' + esc(name(t)) + '</b></td><td>' + esc(t.user)
      + '</td><td class="muted">' + esc(t.app_version || "") + '</td><td class="muted">'
      + esc(kst(t.last_key_fetch || t.issued_at)) + '</td><td class="muted" style="font-size:12px">'
      + (t.last_ip ? esc(t.last_ip) + (rareIp(t.last_ip) && !t.revoked
          ? ' <span class="pill" title="이 주소로 접속하는 PC 가 2대 이하 — 사무실 밖일 수 있음">다른 곳</span>' : '') : '')
      + '</td><td>'
      + (t.revoked ? '끊김' + (t.revoked_at ? ' <span class="muted">' + esc(kst(t.revoked_at)) + '</span>' : '')
                   : '<span class="ok">사용 중</span>')
      + '</td><td>' + plainCell(t)
      + '</td><td class="num">'
      + (t.revoked ? '' : '<button class="ghost" data-revoke="' + esc(t.token_id) + '" data-name="' + esc(name(t)) + '">끊기</button>')
      + '</td></tr>';
  }
  el.querySelectorAll("button[data-revoke]").forEach(b => { b.onclick = () => revokePc(b.dataset.revoke, b.dataset.name); });
  renderLock();
}
// 평문 키 칸: null = 아직 새 버전(0802+)으로 안 켜짐, [] = 정리됨, [...] = 남은 것의 이름(값은 오지 않는다)
function plainName(x) {
  if (x === "file:service_account.json") return "Vertex 키 파일";
  if (x.indexOf("installer-bat x") === 0) return "키 설치 bat " + x.slice(15) + "개";
  let s = x, tag = "";
  if (s.indexOf("SYSTEM:") === 0) { s = s.slice(7); tag = " (시스템 변수 — 관리자 권한으로 지워야 함)"; }
  if (s.indexOf("keys.env:") === 0) { s = s.slice(9); tag = " (맥 keys.env)"; }
  if (s.slice(-1) === "?") { s = s.slice(0, -1); tag += " (회사 키인지 모르는 값)"; }
  return s + tag;
}
function plainCell(t) {
  if (t.revoked) return "";
  if (t.plain_left == null) {
    return '<span class="muted" title="이 PC 가 새 버전(v2026-10-0802 이상)으로 켜지면 표시됩니다">확인 전</span>';
  }
  if (!t.plain_left.length) return '<span class="ok">정리됨</span>';
  const names = t.plain_left.map(plainName);
  return '<span class="pill">남음 ' + names.length + '</span>'
    + '<div class="muted" style="font-size:11px;margin-top:3px;max-width:260px">' + esc(names.join(", ")) + '</div>';
}
async function revokePc(id, nm) {
  if (!confirm(nm + " 을(를) 끊을까요?" + NL + NL
      + "그 PC 는 키를 더 받지 못해 이미지를 만들 수 없습니다. 지난 사용량은 그대로 남습니다." + NL + NL
      + "퇴사 · 분실이면 업체 키도 새로 바꿔야 합니다. 그 PC 에서 이미 복사해 둔 키는 끊어도 살아 있습니다.")) return;
  const d = await api("/admin/revoke", { method: "POST", body: JSON.stringify({ token_id: id }) });
  if (!d.ok) return alert(d.need_setup ? "먼저 잠금을 해제하세요." : (d.error || "끊지 못했습니다."));
  loadPcs();
}

applyPreset("thisMonth");
</script></body></html>`;

/**
 * USD→KRW 환율. 하루 한 번 크론이 채우고, 리포트는 이벤트 '그 날' 환율로 환산한다.
 *
 * 왜 날짜별로 쌓는가: 오늘 환율로 과거 전체를 환산하면 지난달 리포트 숫자가
 * 매일 조금씩 달라진다. 확정된 숫자가 흔들리면 아무도 그 리포트를 못 믿는다.
 * 무료 소스(ECB 기반, 키 불필요)라 비용도 들지 않는다.
 */
async function fetchFxRate(env) {
  try {
    const r = await fetch("https://api.frankfurter.app/latest?from=USD&to=KRW",
                          { headers: { "User-Agent": "NanoBanana/1.0" } });
    if (!r.ok) return { ok: false, error: "HTTP " + r.status };
    const d = await r.json();
    const rate = d && d.rates && d.rates.KRW;
    if (!rate) return { ok: false, error: "no rate" };
    const day = (d.date || new Date().toISOString().slice(0, 10)).slice(0, 10);
    await env.USAGE_DB.prepare(
      `INSERT INTO fx_rates (day, usd_krw, source, created_at) VALUES (?,?,?,?)
       ON CONFLICT(day) DO UPDATE SET usd_krw=excluded.usd_krw`)
      .bind(day, Number(rate), "frankfurter", nowIso()).run();
    return { ok: true, day, usd_krw: Number(rate) };
  } catch (e) {
    return { ok: false, error: String(e).slice(0, 80) };
  }
}

/** 가장 최근에 알고 있는 환율. 한 번도 못 받았으면 null. */
async function latestFx(env) {
  const r = await env.USAGE_DB.prepare(
    "SELECT day, usd_krw FROM fx_rates ORDER BY day DESC LIMIT 1").first();
  return r || null;
}


/**
 * 목록에서 완전히 지운다 — 오타로 만든 이름을 치우는 용도.
 *
 * 한 장이라도 비용이 잡힌 적이 있으면 거부한다. 지워버리면 그 행의 이름표가
 * 사라져 리포트에 슬러그만 남고, 무엇보다 "끝난 프로젝트의 지난 비용" 이라는
 * 이 집계의 존재 이유가 무너진다. 그런 건 지우는 게 아니라 **보관**하는 것이다.
 */
async function dropCatalogRow(env, table, col, id) {
  const used = await env.USAGE_DB.prepare(
    `SELECT COUNT(*) AS n FROM usage_events WHERE ${col} = ?`).bind(id).first();
  if (used && used.n > 0) {
    return { ok: false, used: used.n,
             error: "사용 기록이 " + used.n + "건 있어 지울 수 없습니다. 보관으로 내려두세요." };
  }
  await env.USAGE_DB.prepare(`DELETE FROM ${table} WHERE id = ?`).bind(id).run();
  if (table === "projects") {
    // 지운 프로젝트를 가리키는 별칭이 남으면 옛 id 로 오는 사용량이 없는 id 에 붙는다.
    try {
      await env.USAGE_DB.prepare("DELETE FROM project_aliases WHERE project_id = ?").bind(id).run();
    } catch {}
  }
  return { ok: true, deleted: id };
}

/**
 * 사람이 읽는 순서로 정렬한다.
 *
 * SQL 의 `ORDER BY name` 은 문자열 비교라 "10팀" 이 "1팀" 보다 앞에 온다. 숫자가
 * 섞인 이름을 고르는 화면에서 그건 그냥 고장난 목록으로 보인다. 숫자 덩어리는
 * 숫자로, 나머지는 코드포인트로 비교한다 — 현대 한글 음절은 코드포인트 순서가
 * 가나다 순서와 같으므로 별도 로케일 데이터 없이도 맞다.
 */
function natCmp(a, b) {
  const re = /(\d+)|(\D+)/g;
  const ax = String(a || "").match(re) || [], bx = String(b || "").match(re) || [];
  for (let i = 0; i < Math.min(ax.length, bx.length); i++) {
    const an = /^\d/.test(ax[i]), bn = /^\d/.test(bx[i]);
    if (an && bn) {
      const d = Number(ax[i]) - Number(bx[i]);
      if (d) return d;
    } else if (ax[i] !== bx[i]) {
      return ax[i] < bx[i] ? -1 : 1;
    }
  }
  return ax.length - bx.length;
}
const byName = (x, y) => natCmp(x.name || x.id, y.name || y.id);

/**
 * 앱이 실행할 때 받아가는 목록. 서버에서 바꾸면 다음 실행에 바로 반영된다.
 * 앱에는 살아 있는 것만 주고, 관리자 화면은 보관된 것까지 받아 되살릴 수 있다.
 */
async function handleCatalog(env, includeArchived) {
  const w = includeArchived ? "" : " WHERE active=1";
  const teams = await env.USAGE_DB.prepare(
    "SELECT id, name, active, source FROM teams" + w).all();
  const projects = await env.USAGE_DB.prepare(
    "SELECT id, name, team_id, active, source FROM projects" + w).all();
  // 앱이 탭에 저장해 둔 옛 id 를 새 id 로 바꿔 읽을 수 있게 별칭표를 같이 준다.
  // 이게 없으면 이관 직후 그 탭은 "목록에서 내려갔습니다" 로 막힌다 — 사실은
  // 이름표만 바뀐 같은 프로젝트인데.
  const aliases = await liveAliases(env);
  return {
    ok: true,
    teams: (teams.results || []).sort(byName),
    projects: (projects.results || []).sort(byName),
    aliases,
  };
}

/**
 * 앱이 모아서 보내는 사용량 배치.
 *
 * id 는 앱이 만든다. 재전송(네트워크 실패 후 재시도)해도 INSERT OR IGNORE 가
 * 같은 행을 두 번 쌓지 않게 막아준다 — 앱 쪽 spool 은 "보냈는지" 를 확신할 수
 * 없으므로 중복 전송이 정상 동작이고, 그걸 서버가 흡수해야 한다.
 */
async function handleUsage(request, env, rec) {
  let body;
  try { body = await readJson(request, 4 * 1024 * 1024); } catch { return { st: 400, b: { ok: false, error: "bad request" } }; }
  const events = Array.isArray(body.events) ? body.events.slice(0, 500) : [];
  if (!events.length) return { st: 200, b: { ok: true, accepted: 0 } };

  // out_px / ref_images 는 앱이 처음부터 보내던 값인데 이 칸이 없어 버려지고
  // 있었다 — 그래서 픽셀 구간제와 레퍼런스 과금이 한 번도 적용되지 않았다.
  const stmt = env.USAGE_DB.prepare(
    `INSERT OR IGNORE INTO usage_events
       (id, ts, day, team_id, project_id, token_id, user, machine,
        provider, model, size, quality, images,
        in_text_tokens, in_image_tokens, out_tokens, out_text_tokens, out_px, ref_images,
        credits, elapsed_ms, app_version, created_at)
     VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`);
  const created = nowIso();
  const batch = [];
  // 옛 프로젝트 id -> 시트 PJ id. 앱의 탭이나 아직 못 보낸 spool 은 이관 전 id 를
  // 들고 있을 수 있다. 그대로 받으면 이관한 프로젝트가 다시 두 줄로 갈라진다.
  const alias = await liveAliases(env);
  // 숫자는 0 이상, 그림 한 장으로 나올 수 없는 크기는 자른다. 음수 하나면 팀 합계가 줄어든다.
  const cnt = (v, max) => Math.min(max, Math.max(0, Number(v) || 0));
  // 날짜가 없거나 앞날이면 받은 시각으로 적는다. 90일 넘은 것도 마찬가지 — 끝난 달의 숫자를 뒤늦게 못 바꾸게.
  const oldest = enrollCutoff(90 * 86400), newest = enrollCutoff(-86400);
  for (const e of events) {
    if (!e || typeof e !== "object") continue;
    if (e.project_id && alias[e.project_id]) e.project_id = alias[e.project_id];
    let ts = String(e.ts || created).slice(0, 19);
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(ts) || ts < oldest || ts > newest) ts = created;
    if (!e.id || !e.team_id || !e.project_id || !e.model) continue;
    batch.push(stmt.bind(
      String(e.id).slice(0, 64), ts, ts.slice(0, 10),
      String(e.team_id).slice(0, 48), String(e.project_id).slice(0, 48),
      rec.token_id || null, rec.user || null, rec.machine || null,
      String(e.provider || "").slice(0, 24), String(e.model).slice(0, 64),
      String(e.size || "").slice(0, 24), String(e.quality || "").slice(0, 16),
      // 0 장은 "이미지는 안 나왔지만 청구된 시도"다. 예전 식(|| 1)은 그걸 1 장으로 바꿨다.
      e.images == null ? 1 : Math.floor(cnt(e.images, 100)),
      cnt(e.in_text_tokens, 1e8), cnt(e.in_image_tokens, 1e8),
      cnt(e.out_tokens, 1e8), cnt(e.out_text_tokens, 1e8),
      cnt(e.out_px, 1e10), cnt(e.ref_images, 1000),
      // 업체가 응답에 적어 준 차감 크레딧 (FLUX · Recraft · Ideogram). 안 적어 줬으면 0 이 아니라 NULL —
      // 0 으로 적으면 "공짜" 와 "모름" 이 구분되지 않는다. 음수·글자는 모름으로 본다.
      e.credits == null || !(Number(e.credits) >= 0) ? null : cnt(e.credits, 1e6),
      e.elapsed_ms == null ? null : cnt(e.elapsed_ms, 1e9),
      String(e.app_version || "").slice(0, 32), created));
  }
  if (!batch.length) return { st: 200, b: { ok: true, accepted: 0 } };
  await env.USAGE_DB.batch(batch);

  // 새 모델이 조용히 $0 으로 집계되는 걸 막는다. 가격을 자동으로 알아낼 방법은
  // 없지만(세 프로바이더 모두 가격 API 가 없다), 빠졌다는 사실은 자동으로
  // 드러나게 할 수 있다 — 관리자 페이지가 이 행들을 '확인 필요' 로 띄운다.
  const seen = [...new Set(events.map((e) => String((e && e.model) || "").slice(0, 64)).filter(Boolean))];
  for (const m of seen.slice(0, 20)) {
    try {
      const hit = await env.USAGE_DB.prepare(
        "SELECT model FROM prices WHERE model=? LIMIT 1").bind(m).first();
      if (!hit) {
        await env.USAGE_DB.prepare(
          `INSERT OR IGNORE INTO prices
             (model, effective_from, provider, mode, verified, note, updated_at)
           VALUES (?,?,?,?,0,?,?)`)
          .bind(m, "2000-01-01",
                String((events.find((e) => e && String(e.model || "").slice(0, 64) === m) || {}).provider || "").slice(0, 24),
                "token", "새 모델 - 단가 미설정", nowIso()).run();
      }
    } catch {}
  }
  return { st: 200, b: { ok: true, accepted: batch.length } };
}

/** 단가표를 붙여 금액까지 계산한 집계. group_by 는 화이트리스트로만 받는다. */
const GROUPS = {
  team: "e.team_id", project: "e.project_id", user: "e.user",
  model: "e.model", day: "e.day",
  // PC 는 이름이 아니라 토큰(= 등록된 PC 하나)으로 묶는다. 이름으로 묶으면 PC 이름을
  // 바꿨을 때 한 대가 두 줄로 갈라지고, 이름이 같은 두 대는 한 줄로 합쳐진다.
  // 이름표는 handleAdminUsage 가 붙인다 ("지금 이름 (처음 이름)").
  machine: "e.token_id",
};

/**
 * 한 묶음의 비용식. e 는 handleAdminUsage 의 묶음(g)이다 — 날짜 · 모델 · 픽셀 · 레퍼런스 수가
 * 같은 행을 모은 것이라, 토큰과 장수는 합을 곱하고 레퍼런스는 행 수(rows_n)를 곱한다.
 *
 * mode='image' 는 장당가인데 출력 픽셀이 px_threshold 를 넘으면 고화소 단가를 쓰고
 * (seedream-5-0-pro: 2.61M px 초과 $0.09), px_threshold2 를 넘으면 두 번째 고화소 단가
 * (seedream-5-5: 4.63M px 초과 = 4K $0.079, prices3.sql), 레퍼런스는 무료 장수를 뺀 만큼만 붙는다.
 *
 * mode='credit' 은 업체가 응답에 적어 준 차감 크레딧의 합에 1크레딧 값을 곱한다 (prices4.sql). 화소·품질·레퍼런스에
 * 따른 단가표를 우리가 들고 있지 않아도 청구액과 맞는다. 크레딧을 못 받은 행은 no_credit 으로 따로 센다.
 */
const COST_USD = `
  COALESCE(
    CASE WHEN p.mode='credit'
         THEN COALESCE(e.credits, 0) * p.per_credit
         WHEN p.mode='image'
         THEN e.images * (CASE WHEN COALESCE(p.px_threshold2, 0) > 0 AND e.out_px > p.px_threshold2
                               THEN p.per_image_hi2
                               WHEN p.px_threshold > 0 AND e.out_px > p.px_threshold
                               THEN p.per_image_hi ELSE p.per_image END)
            + e.rows_n * MAX(e.ref_images - p.in_free_count, 0) * p.in_per_image
         ELSE e.in_text_tokens  * p.in_text_per_m  / 1000000.0
            + e.in_image_tokens * p.in_image_per_m / 1000000.0
            + e.out_tokens      * p.out_per_m      / 1000000.0
            + e.out_text_tokens * p.out_text_per_m / 1000000.0
    END, 0)`;

/**
 * 그 이미지가 만들어진 **날짜에 유효했던** 단가 한 행만 고른다.
 *
 * 단순히 model 로만 조인하면 단가를 한 번이라도 바꾼 모델은 행이 두 벌로 매칭돼
 * 비용이 그대로 두 배가 된다. prices 의 PK 가 (model, effective_from) 이므로
 * 그 날짜 이하 중 가장 최근 것 하나로 못박아야 한다.
 */
const PRICE_JOIN = `
  LEFT JOIN prices p
    ON p.model = e.model
   AND p.effective_from = (SELECT MAX(p2.effective_from) FROM prices p2
                            WHERE p2.model = e.model AND p2.effective_from <= e.day)`;

/**
 * 환산은 **그 날의 환율**로 한다. 오늘 환율로 과거 전체를 환산하면 지난달 리포트가
 * 매일 조금씩 달라져서 아무도 그 숫자를 못 믿는다. 그 날 환율이 없으면(주말·공휴일)
 * 직전 영업일 값을 쓰고, 아예 하나도 없으면 화면이 최신 환율로 대체한다.
 */
const FX_JOIN = `
  LEFT JOIN fx_rates f
    ON f.day = (SELECT MAX(f2.day) FROM fx_rates f2 WHERE f2.day <= e.day)`;

// 환율 수집을 시작하기 전에 만든 이미지는 그 날 환율이 아예 없다. 0 으로 두면
// 원화 합계가 조용히 적게 나온다 — 가진 것 중 가장 오래된 환율로 메운다.
// (오늘 환율로 메우면 지난달 숫자가 매일 달라진다.)
const KRW_RATE = `COALESCE(f.usd_krw, (SELECT usd_krw FROM fx_rates ORDER BY day LIMIT 1), 0)`;

/**
 * 공개 비용 페이지(nanobanana-tracker)가 읽어 가는 하루 합계. 청구서를 직접 읽을 수 없는 회사만 낸다 — Google · OpenAI ·
 * BytePlus 는 그쪽이 청구서에서 이미 세므로 여기 넣으면 두 번 잡힌다. 누구나 보는 페이지로 나가는 값이라 팀 · 프로젝트 ·
 * 사람 · PC · 잔액은 싣지 않는다. unknown = 금액을 모르는 건수(크레딧을 못 받았거나 단가가 없음).
 */
const TRACKER_PROVIDERS = ["bfl", "recraft", "ideogram", "meta"];
// 트래커는 5분마다 두세 달 치를 묻는다. 부분 색인 idx_usage_tracker(prices4.sql)가 이 글자 그대로일 때만 쓰이므로
// 회사를 더하면 색인도 새로 만들 것 — 아니면 부를 때마다 기록 전체를 훑는다.
const TRACKER_WHERE = `provider IN (${TRACKER_PROVIDERS.map((p) => `'${p}'`).join(",")})`;

async function handleTrackerUsage(url, env) {
  const from = url.searchParams.get("from") || "", to = url.searchParams.get("to") || "";
  if (![from, to].every((d) => /^\d{4}-\d{2}-\d{2}$/.test(d)) || from > to) {
    return json({ ok: false, error: "from / to must be YYYY-MM-DD" }, 400);
  }
  const r = await env.USAGE_DB.prepare(`
    WITH g AS (
      SELECT e.day AS day, e.provider AS provider, e.model AS model, e.out_px AS out_px, e.ref_images AS ref_images,
             COUNT(*)               AS rows_n,
             SUM(e.images)          AS images,
             SUM(e.in_text_tokens)  AS in_text_tokens,
             SUM(e.in_image_tokens) AS in_image_tokens,
             SUM(e.out_tokens)      AS out_tokens,
             SUM(e.out_text_tokens) AS out_text_tokens,
             SUM(e.credits)         AS credits,
             SUM(CASE WHEN e.credits IS NULL THEN 1 ELSE 0 END) AS credits_null
      FROM usage_events e
      WHERE e.day >= ? AND e.day <= ? AND e.${TRACKER_WHERE}
      GROUP BY 1, 2, 3, 4, 5
    )
    SELECT e.day AS day, e.provider AS provider, e.model AS model, SUM(e.images) AS images,
           SUM(${COST_USD}) AS cost_usd,
           SUM(CASE WHEN p.model IS NULL OR p.verified=0 THEN e.rows_n
                    WHEN p.mode='credit' THEN e.credits_null ELSE 0 END) AS unknown
    FROM g e
    ${PRICE_JOIN}
    GROUP BY e.day, e.provider, e.model
    ORDER BY e.day, e.provider, e.model`).bind(from, to).all();
  return json({ ok: true, day_basis: "UTC", from, to, rows: r.results || [] });
}

async function handleAdminUsage(url, env) {
  const from = (url.searchParams.get("from") || "0000-01-01").slice(0, 10);
  const to = (url.searchParams.get("to") || "9999-12-31").slice(0, 10);
  const key = url.searchParams.get("group_by") || "project";
  const col = GROUPS[key];
  if (!col) return { ok: false, error: "bad group_by" };

  /**
   * 진행 중인 건만 / 끝난 건만 보기.
   *
   * 행을 거르는 것이지 표시만 접는 게 아니다 — 합계도 그래프도 같이 걸려야
   * "이번 달 진행 건에 얼마 썼나" 라는 질문에 답이 된다.
   *
   * 끝난 건 = "살아 있는 목록에 없는 것" 으로 잡는다. active=0 인 것만 세면
   * 목록에서 아예 지워진 프로젝트의 지난 행이 어느 쪽에도 안 잡혀서
   * 진행 + 종료 가 전체보다 작아진다. 두 눈금을 나란히 놓고 보는 화면에서
   * 그 차이는 바로 "숫자가 안 맞는다" 로 읽힌다.
   */
  const status = url.searchParams.get("status") || "all";
  const LIVE = "e.project_id IN (SELECT id FROM projects WHERE active=1)";
  const statusSql = status === "live" ? " AND " + LIVE
                  : status === "archived" ? " AND NOT " + LIVE
                  : "";

  /**
   * 행마다 단가와 환율을 찾으면 쿼리 한 번에 행 수의 6배를 읽는다 (2026-11-04 전체 기간 251,286행).
   * 행이 쌓일수록 화면이 그만큼 느려지므로, 금액이 달라질 수 있는 칸까지만 먼저 묶고 그 묶음마다
   * 찾는다. 표와 그래프는 이 결과 하나를 나눠 쓴다 — 쿼리가 하나라 둘의 합계도 어긋날 수 없다.
   */
  const sql = `
    WITH g AS (
      SELECT ${col} AS k, e.day AS day, e.model AS model,
             e.out_px AS out_px, e.ref_images AS ref_images,
             CASE WHEN e.images = 0 THEN 1 ELSE 0 END AS failed,
             COUNT(*)               AS rows_n,
             SUM(e.images)          AS images,
             SUM(e.in_text_tokens)  AS in_text_tokens,
             SUM(e.in_image_tokens) AS in_image_tokens,
             SUM(e.out_tokens)      AS out_tokens,
             SUM(e.out_text_tokens) AS out_text_tokens,
             SUM(e.credits)         AS credits,
             SUM(CASE WHEN e.credits IS NULL THEN 1 ELSE 0 END) AS credits_null,
             MAX(e.machine)         AS first_name
      FROM usage_events e
      WHERE e.day >= ? AND e.day <= ?${statusSql}
      GROUP BY 1, 2, 3, 4, 5, 6
    )
    SELECT e.k AS k, e.day AS day,
           SUM(e.rows_n)     AS rows_n,
           SUM(e.images)     AS images,
           SUM(e.out_tokens) AS out_tokens,
           SUM(${COST_USD})  AS cost_usd,
           SUM(${COST_USD} * ${KRW_RATE}) AS cost_krw,
           SUM(CASE WHEN p.model IS NULL OR p.verified=0 THEN e.images ELSE 0 END) AS unpriced,
           SUM(CASE WHEN p.mode='credit' THEN e.credits_null ELSE 0 END) AS no_credit,
           MAX(e.first_name) AS first_name,
           SUM(CASE WHEN e.failed = 1 THEN e.rows_n ELSE 0 END) AS failed_n,
           SUM(CASE WHEN e.failed = 1 THEN ${COST_USD} ELSE 0 END) AS failed_usd,
           SUM(CASE WHEN e.failed = 1 THEN ${COST_USD} * ${KRW_RATE} ELSE 0 END) AS failed_krw
    FROM g e
    ${PRICE_JOIN}
    ${FX_JOIN}
    GROUP BY e.k, e.day`;
  const r = await env.USAGE_DB.prepare(sql).bind(from, to).all();

  const SUMS = ["rows_n", "images", "out_tokens", "cost_usd", "cost_krw", "unpriced", "no_credit",
                "failed_n", "failed_usd", "failed_krw"];
  const byK = new Map(), byDay = new Map();
  for (const x of (r.results || [])) {
    let a = byK.get(x.k);
    if (!a) {
      a = { k: x.k, first_day: x.day, last_day: x.day, first_name: null };
      for (const f of SUMS) a[f] = 0;
      byK.set(x.k, a);
    }
    for (const f of SUMS) a[f] += x[f] || 0;
    if (x.day < a.first_day) a.first_day = x.day;
    if (x.day > a.last_day) a.last_day = x.day;
    if (x.first_name != null && (a.first_name == null || x.first_name > a.first_name)) {
      a.first_name = x.first_name;
    }
    let d = byDay.get(x.day);
    if (!d) byDay.set(x.day, d = { day: x.day, images: 0, cost_usd: 0, cost_krw: 0 });
    d.images += x.images || 0;
    d.cost_usd += x.cost_usd || 0;
    d.cost_krw += x.cost_krw || 0;
  }
  const rows = [...byK.values()].sort((a, b) => b.cost_usd - a.cost_usd);
  const days = [...byDay.values()].sort((a, b) => (a.day < b.day ? -1 : 1));

  const total = rows.reduce((a, x) => a + (x.cost_usd || 0), 0);
  const totalKrw = rows.reduce((a, x) => a + (x.cost_krw || 0), 0);
  const imgs = rows.reduce((a, x) => a + (x.images || 0), 0);
  const unpriced = rows.reduce((a, x) => a + (x.unpriced || 0), 0);
  const noCredit = rows.reduce((a, x) => a + (x.no_credit || 0), 0);
  const failedN = rows.reduce((a, x) => a + (x.failed_n || 0), 0);
  const failedUsd = rows.reduce((a, x) => a + (x.failed_usd || 0), 0);
  const failedKrw = rows.reduce((a, x) => a + (x.failed_krw || 0), 0);

  // 이름과 보관 여부를 붙여 돌려준다. **active 로 거르지 않는다** — 끝난 프로젝트를
  // 목록에서 내렸다고 그 프로젝트가 쓴 돈까지 안 보이면 집계가 아니라 구멍이다.
  let names = {}, archived = {};
  if (key === "team" || key === "project") {
    const t = await env.USAGE_DB.prepare(
      `SELECT id, name, active FROM ${key === "team" ? "teams" : "projects"}`).all();
    for (const x of (t.results || [])) { names[x.id] = x.name; archived[x.id] = !x.active; }
  }
  if (key === "machine") {
    // 처음 이름 = 등록할 때 찍혀 행마다 남은 이름. 지금 이름 = 앱이 켤 때 /key 로 알려 준 이름.
    const now = {};
    try {
      for (const x of ((await env.USAGE_DB.prepare(
          "SELECT token_id AS k, name FROM pc_names").all()).results || [])) now[x.k] = x.name;
    } catch {}
    for (const x of rows) {
      const first = x.first_name || "", cur = now[x.k] || "";
      names[x.k] = cur && first && cur !== first ? cur + " (" + first + ")" : (cur || first || String(x.k || "?"));
    }
    // 이름이 같은 PC 가 둘이면 끝에 토큰 앞 네 자리를 붙여 구분한다.
    const seen = {};
    for (const x of rows) seen[names[x.k]] = (seen[names[x.k]] || 0) + 1;
    for (const x of rows) if (seen[names[x.k]] > 1) names[x.k] += " #" + String(x.k || "").slice(0, 4);
  }
  const fx = await latestFx(env);
  return {
    ok: true, group_by: key, from, to, status,
    total_cost_usd: total, total_cost_krw: totalKrw,
    total_images: imgs, unpriced_images: unpriced, no_credit_rows: noCredit,
    failed_attempts: failedN, failed_cost_usd: failedUsd, failed_cost_krw: failedKrw,
    usd_krw: fx ? fx.usd_krw : 0, fx_day: fx ? fx.day : null,
    days,
    rows: rows.map((x) => ({
      ...x, label: names[x.k] || x.k, archived: Boolean(archived[x.k]),
    })),
  };
}

export default {
  // 하루 한 번 환율을 받아 둔다. 놓친 날은 리포트가 직전 값으로 대체한다.
  /**
   * 1분마다 도는 크론 하나로 두 가지를 한다 (2026-09-16 에 두 번째를 붙이려다 code 10072 로
   * 거부됐다. 사유는 미확인 — 계정은 Workers Paid, 문서상 한도는 계정당 250개).
   *
   * 시트 동기화: 매분. 일과 중에 프로젝트를 '종료' 로 바꾸면 1분 안에 앱 목록에서
   *   내려가야 한다. 내용이 그대로면 D1 에 아무것도 쓰지 않는다.
   * 환율: 오늘 치가 없을 때만. 시각을 못 박으면 그 1분을 놓친 날은 통째로 빈다 —
   *   "없으면 받는다" 로 두면 저절로 따라잡는다.
   */
  async scheduled(event, env, ctx) {
    ctx.waitUntil(syncSheetsSafe(env));
    ctx.waitUntil((async () => {
      try {
        const cur = await latestFx(env);
        const today = new Date().toISOString().slice(0, 10);
        if (!cur || cur.day < today) await fetchFxRate(env);
      } catch {}
    })());
  },

  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    // Nothing here says who this belongs to or what it proxies.
    if (path === "/health") return json({ ok: true });
    if (path === "/") return json({ ok: true }, 404);

    if (path === "/enroll" && request.method === "POST") {
      return handleEnroll(request, env);
    }
    if (path === "/key" && request.method === "POST") {
      return handleKey(request, env, ctx);
    }
    // 새 PC: 승인 요청을 올리고(번호를 받고), 승인됐는지 묻는다.
    if (path === "/enroll/request" && request.method === "POST") {
      return handleEnrollRequest(request, env);
    }
    if (path === "/enroll/poll" && request.method === "POST") {
      return handleEnrollPoll(request, env);
    }
    // Vertex 1시간짜리 출입증. 앱의 google-auth 가 만료 전에 알아서 다시 부른다.
    if (path === "/vertex-token" && request.method === "POST") {
      return handleVertexToken(request, env);
    }
    // 이 PC 에 평문 키가 남았는지 — 이름만 온다. 관리자 페이지 PC 탭의 "평문 키" 칸.
    if (path === "/report" && request.method === "POST") {
      const g = await tokenRecord(request, env);
      if (!g.ok) return json({ ok: false, error: g.error }, g.status);
      let b;
      try { b = await readJson(request, 65536); } catch { return json({ ok: false, error: "bad request" }, 400); }
      // 이름 모양만 받는다(값이 섞여 들어오지 않게). 앱이 보내는 형식: NAME, NAME?, SYSTEM:NAME,
      // keys.env:NAME, file:service_account.json, installer-bat xN
      // 대문자 변수 이름 꼴만 통과 — 키 값(소문자가 섞인 AIza…, sk-…, ark-…)은 모양부터 걸러진다.
      const NAME_RE = /^(SYSTEM:|keys\.env:)?[A-Z][A-Z0-9_]{2,40}\??$|^file:[A-Za-z0-9_.-]{1,40}$|^installer-bat x[0-9]{1,3}$/;
      const left = (Array.isArray(b.plain_left) ? b.plain_left : [])
        .map((x) => String(x))
        .filter((x) => NAME_RE.test(x))
        .slice(0, 40);
      await env.USAGE_DB.prepare(
        `INSERT INTO pc_plain (token_id, left_json, checked_at, app_version) VALUES (?,?,?,?)
         ON CONFLICT(token_id) DO UPDATE SET left_json = excluded.left_json,
           checked_at = excluded.checked_at, app_version = excluded.app_version`)
        .bind(g.tokenId, JSON.stringify(left), nowIso(), String(b.app_version || "").slice(0, 32)).run();
      return json({ ok: true });
    }
    // 앱이 실행 때 받아가는 팀/프로젝트 목록 — 토큰이 있어야 한다.
    if (path === "/catalog" && request.method === "GET") {
      const g = await tokenRecord(request, env);
      if (!g.ok) return json({ ok: false, error: g.error }, g.status);
      return json(await handleCatalog(env));
    }
    // 앱이 모아 보내는 사용량 배치.
    if (path === "/usage" && request.method === "POST") {
      const g = await tokenRecord(request, env);
      if (!g.ok) return json({ ok: false, error: g.error }, g.status);
      const r = await handleUsage(request, env, g.rec);
      return json(r.b, r.st);
    }
    // 공개 비용 페이지용 하루 합계. 관리자 키와 다른 자기 키로만 열리고, 그 키로 /admin/ 은 못 연다.
    if (path === "/tracker/usage" && request.method === "GET") {
      const want = clean(env.TRACKER_KEY);
      if (!want || !timingSafeEqual(request.headers.get("X-Tracker-Key") || "", want)) {
        return json({ ok: false, error: "unauthorized" }, 401);
      }
      return handleTrackerUsage(url, env);
    }
    // 페이지 자체는 키 없이 내려준다 — 안에서 키를 물어보고, 데이터 요청마다
    // 헤더로 검사한다. 주소창으로는 헤더를 붙일 수 없기 때문.
    if (path === "/admin" || path === "/admin/") {
      return new Response(ADMIN_HTML, { headers: ADMIN_HEADERS });
    }
    if (path.startsWith("/admin/")) {
      return handleAdmin(request, env, path);
    }
    if (ALLOWED.has(path)) {
      return handleProxy(request, env, ctx, path);
    }
    return json({ error: { message: "path not allowed: " + path } }, 404);
  },
};
