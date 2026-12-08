-- Nano Banana 3 (gemini-nano-banana-3), Gemini API pricing page 2026-12 (aistudio.google.com/docs/models/gemini-nano-banana-3):
-- input $1.50 / 1M (text, image, video), output images $30 / 1M, text and thinking $7.50 / 1M.
-- Per picture: 1K 1,120 tok $0.0336 / 2K 1,680 $0.0504 / 4K 3,780 $0.113 / 8K 11,340 $0.3402. Token mode:
-- the 8K price follows from the tokens the response reports - no pixel tier needed.
INSERT INTO prices (model, effective_from, provider, mode, in_text_per_m, in_image_per_m, out_per_m, out_text_per_m,
                    per_image, per_image_hi, px_threshold, per_image_hi2, px_threshold2, in_per_image, in_free_count,
                    verified, note, updated_at)
VALUES ('gemini-nano-banana-3', '2000-01-01', 'gemini', 'token', 1.5, 1.5, 30, 7.5, 0, 0, 0, 0, 0, 0, 0, 1,
        'in $1.50 / image out $30 / text+thinking out $7.50 per 1M (Gemini API pricing 2026-12-09). 1K $0.0336 2K $0.0504 4K $0.113 8K $0.3402',
        strftime('%Y-%m-%dT%H:%M:%S','now'))
ON CONFLICT(model, effective_from) DO UPDATE SET provider=excluded.provider, mode=excluded.mode,
  in_text_per_m=excluded.in_text_per_m, in_image_per_m=excluded.in_image_per_m, out_per_m=excluded.out_per_m,
  out_text_per_m=excluded.out_text_per_m, verified=1, note=excluded.note, updated_at=excluded.updated_at;
