-- FLUX 3.1 Image · Recraft V4.1 · Ideogram 4.6 · Muse Image 2 단가 (2026-12-25, 각 업체 공식 가격표). prices4.sql 을 먼저 넣을 것.
INSERT INTO prices (model, effective_from, provider, mode, per_credit, verified, note, updated_at) VALUES
 ('flux-3.1-image', '2000-01-01', 'bfl', 'credit', 0.01, 1, 'BFL 응답 cost (1크레딧 $0.01). 정가 품질 1K $0.03 2K $0.06 4K $0.28 / 빠름 $0.015 $0.04 $0.11. 할인은 크레딧에 반영', strftime('%Y-%m-%dT%H:%M:%S','now')),
 ('recraftv4_1', '2000-01-01', 'recraft', 'credit', 0.001, 1, 'Recraft 응답 credits (1유닛 $0.001). 장당 $0.035', strftime('%Y-%m-%dT%H:%M:%S','now')),
 ('recraftv4_1_pro', '2000-01-01', 'recraft', 'credit', 0.001, 1, 'Recraft 응답 credits (1유닛 $0.001). 장당 $0.21', strftime('%Y-%m-%dT%H:%M:%S','now')),
 ('recraftv4_1_vector', '2000-01-01', 'recraft', 'credit', 0.001, 1, 'Recraft 응답 credits (1유닛 $0.001). 장당 $0.08', strftime('%Y-%m-%dT%H:%M:%S','now')),
 ('recraftv4_1_pro_vector', '2000-01-01', 'recraft', 'credit', 0.001, 1, 'Recraft 응답 credits (1유닛 $0.001). 장당 $0.30', strftime('%Y-%m-%dT%H:%M:%S','now')),
 ('ideogram-4-6', '2000-01-01', 'ideogram', 'credit', 0.01, 1, 'Ideogram 무료 견적(dry_run) usd_micros / 10000 = 센트. 1K·2K 낮음 $0.03 보통 $0.06 높음 $0.10, 4K 두 배', strftime('%Y-%m-%dT%H:%M:%S','now'))
ON CONFLICT(model, effective_from) DO UPDATE SET provider=excluded.provider, mode=excluded.mode,
  per_credit=excluded.per_credit, verified=1, note=excluded.note, updated_at=excluded.updated_at;

-- Muse 는 크레딧이 아니라 받은 장수로 청구한다. 크기 · 레퍼런스와 관계없이 한 값.
INSERT INTO prices (model, effective_from, provider, mode, per_image, verified, note, updated_at) VALUES
 ('muse-image-2.0', '2000-01-01', 'meta', 'image', 0.01, 1, 'Meta 공식 가격표(2026-12-25): 받은 이미지 한 장 $0.01, 크기 무관. 레퍼런스 추가 요금은 문서에 없음', strftime('%Y-%m-%dT%H:%M:%S','now'))
ON CONFLICT(model, effective_from) DO UPDATE SET provider=excluded.provider, mode=excluded.mode,
  per_image=excluded.per_image, verified=1, note=excluded.note, updated_at=excluded.updated_at;
