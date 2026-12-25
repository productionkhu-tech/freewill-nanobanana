-- 단가표 v4 (2026-12-25): 업체가 응답에 적어 준 차감 크레딧으로 계산하는 방식.
-- FLUX(BFL) · Recraft · Ideogram 은 화소 · 품질 · 레퍼런스에 따라 단가가 갈라지고 할인도 붙는다. 표를 옮겨 적는 대신
-- 응답의 크레딧을 그대로 적고(usage_events.credits), 조회할 때 1크레딧 값(prices.per_credit)을 곱한다.
-- credits 가 NULL = 업체가 알려 주지 않음 → 관리자 화면의 '금액 미확인'. 0 과 다르다.
-- 순서: 이 파일 → worker 배포 → prices_credit.sql → 앱 배포. worker 가 먼저 나가면 없는 칸에 적으려다 모든 사용량 기록이 실패한다
-- (앱은 못 보낸 줄을 spool 에 두고 다시 보내므로 잃지는 않는다).
ALTER TABLE usage_events ADD COLUMN credits REAL;
ALTER TABLE prices ADD COLUMN per_credit REAL NOT NULL DEFAULT 0;
-- 공개 트래커(GET /tracker/usage, 5분마다)용. 새 네 회사 줄만 담는 색인이라 기존 기록은 들어가지 않는다. worker.js 의 TRACKER_WHERE 와 글자가 같아야 쓰인다.
CREATE INDEX IF NOT EXISTS idx_usage_tracker ON usage_events(day) WHERE provider IN ('bfl','recraft','ideogram','meta');
