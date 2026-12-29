-- 출입증 상태와 비밀번호 시도 기록 (2026-12-29 보안 점검 뒤).
--
-- **워커보다 먼저 돌릴 것.** 새 워커는 이 표가 없으면 모든 출입증 확인에 503 을 낸다.
--   npx wrangler d1 execute nanobanana-usage --remote --file=token_state.sql --config wrangler.toml
-- 여러 번 돌려도 된다.
--
-- token_state: 끊김의 원본. KV 는 다른 지역에서 1분까지 옛 값을 보여 주고, 전에는 키를 받아 갈 때마다 횟수를
-- 적으려고 출입증 기록 전체를 다시 써서 끊은 PC 가 되살아날 수 있었다. 횟수 · 마지막 실행도 여기로 옮겼다.
-- 2026-12 이전에 끊은 PC 는 KV 기록의 revoked 로 남아 있고, 워커는 둘 중 하나라도 끊김이면 끊긴 것으로 본다.
CREATE TABLE IF NOT EXISTS token_state (
  token_id       TEXT PRIMARY KEY,
  revoked_at     TEXT,
  key_fetches    INTEGER NOT NULL DEFAULT 0,
  last_key_fetch TEXT,
  last_ip        TEXT,
  app_version    TEXT,
  calls          INTEGER NOT NULL DEFAULT 0,
  last_used      TEXT
);

-- auth_tries: 관리자 키(admin) · 변경 비밀번호(setup) 시도. guess 는 비밀값을 섞은 해시 앞부분이라 여기서 되돌릴 수 없다.
-- ok = 0 이 틀린 시도 (한 곳에서 15분에 10번이면 잠김), ok = 1 은 맞게 넣은 곳.
CREATE TABLE IF NOT EXISTS auth_tries (
  src   TEXT NOT NULL,
  kind  TEXT NOT NULL,
  guess TEXT NOT NULL,
  ok    INTEGER NOT NULL DEFAULT 0,
  at    TEXT NOT NULL,
  PRIMARY KEY (src, kind, guess)
);
CREATE INDEX IF NOT EXISTS auth_tries_kind ON auth_tries (kind, ok, at);
