# 개인판 아틀라스 클라우드 토글 Implementation Plan

> **진행 상태 (2026-12-09 저녁):** Task 1~7 완료 → **v2026-12-0902 배포**(커밋 312f445~4ffd327). 아래 체크박스는 갱신하지 않았다 — 이 줄이 기준.
> Task 8: 독립 검토 2회(1차 14건·2차 5건, 모두 재현 후 수정) · 아틀라스 공식 문서 대조 · 실제 공개 목록 대조 · 배포 · 업데이트 E2E 3경로 완료.
> **실제 키 생성 시험(Task 8 Step 1~4)은 못 했다** — 충전된 키 없음(사용자 12/09 "공식 독스랑 똑같이 보내면 됨"). 계획과 다르게 간 것:
> Task 7 의 `exe_personal` 확인은 "새 설치는 직통(회사 점 셋, Atlas 점 없음)" 으로, 레퍼런스는 400 이면 uploadMedia 로 올려 한 번 더(문서 대조에서 추가).
> 정리된 결과는 [개인판_안내.md](../../../개인판_안내.md), 릴리스 기록은 `인수인계_2026-07-30_전체.md` 끝.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 개인판 '내 키' 에 직통 / 아틀라스 클라우드 토글과 아틀라스 키를 넣고, 아틀라스 모드에서 우리 앱의 이미지 모델을 아틀라스로 보낸다 — 열림·닫힘·받는 값은 아틀라스 공개 목록에서 자동으로.

**Architecture:** 새 모듈 `atlas.py`(Flask·app 를 모름 — personal_keys.py 와 같은 꼴)가 모델 연결표·공개 목록/스키마 동기·옮기기(translate)·대조(check)·전송(submit/poll/download)을 맡는다. app.py 는 개인판 분기에서만 이 모듈을 부르고(키·토글 API, 점, 생성 경로), app.js 는 아틀라스 모드일 때 `getModelSpec` 이 아틀라스가 받는 값만 돌려주게 한다. 직통 경로는 건드리지 않는다.

**Tech Stack:** Python 3 (urllib, PIL), Flask, vanilla JS, 기존 시험 도구 `tests/personal/_h.py` (isolate · FakeHTTP · run_py).

**Spec:** `docs/superpowers/specs/2026-12-09-nanobanana-personal-atlas-design.md`

## Global Constraints

- 개인판(`edition.PERSONAL`)에서만 동작. 회사판은 화면·API·동작 그대로(CLAUDE.md 규칙 28). 회사 게이트웨이·회사 키를 읽거나 부르지 않는다(규칙 29).
- 키 금고 이름 `personal_keys`·entropy 그대로. 기록에 `route`(없으면 `"direct"`)와 `keys.atlas` 만 더한다. 옛 기록은 그대로 읽혀야 한다.
- 키는 화면·로그·주소에 남기지 않는다(끝 네 글자만). 런타임 print/로그 문자열은 ASCII 만(규칙 11).
- 아틀라스 주소: API `https://api.atlascloud.ai` (소스 실행에서만 `NANOBANANA_TEST_ATLAS_BASE` 로 바꿀 수 있다 — frozen 이면 무시). 목록 `GET /api/v1/models`(키 없음), 스키마는 목록의 `schema` 주소(키 없음), 키 확인 `GET /public/v1/balance`, 접수 `POST /api/v1/model/generateImage`, 상태 `GET /api/v1/model/prediction/{id}`.
- **보이는 값 = 보내는 값.** 스키마에 없는 칸·목록 밖 값·`maxItems` 초과는 보내지 않고 거절. 다른 크기로 바꿔 보내지 않는다.
- 다시 보내는 건 429 · 503 · 본문을 보내기 전 연결 실패뿐. 500/502/504 · 응답 전 끊김 · 시간 초과는 `maybe_billed` 로 끝(다시 안 보냄). 접수 뒤 `failed`/`timeout` 은 환불되므로 다시(검수 거절 `error_code` 1039 제외).
- `enable_sync_mode` 를 보내지 않는다. 상태 확인 2초 간격 → 5초까지 늘림, 상한 600초. 목록 동기: 시작(아틀라스 모드)·토글 켤 때·30분마다·보내기 직전 600초 넘었으면.
- 화면 문구(정확히): 잠금 `아틀라스 키 필요` · `아틀라스에 아직 없음` · `아틀라스 목록을 받지 못했어요` · `아틀라스 형식이 바뀌어 업데이트가 필요해요` · `아틀라스에서 지금 쓸 수 없어요`. 토글 이름 `회사별 직통 키` / `아틀라스 클라우드 키 하나`.
- GIF 는 아틀라스 모드에서 숨긴다(실제 확인 전). 나노바나나 3 은 예상 id 로 등록, 목록에 있고 gemini 꼴일 때만 연다.
- 시험은 격리(규칙 17): `isolate("personal")` 를 앱 import 전에. 돈이 드는 요청은 사용자 승인 뒤(Task 8)만.

## Review Focus

1. 목록은 받았는데 일부 스키마가 404·깨짐 → 그 모델만 잠기고(`아틀라스 형식이 바뀌어…`), 나머지는 쓸 수 있어야 한다. (Task 1 시험)
2. 묶음이 도는 중에 토글을 바꿈 → 이미 큐에 든 장은 넣을 때의 경로(img_cfg 스냅샷)로 끝나고, 새 묶음만 새 경로. (Task 5 시험)
3. 레퍼런스 슬롯에 구멍(`[None, img]`) → 직통 GPT·시드림처럼 빈칸을 빼고 순서대로 보낸다; 시드림·나노바나나는 프롬프트의 `[Image N]` 을 `image N` 으로(직통 시드림과 같은 함수). (Task 2 시험)
4. 나노바나나에 8K PNG 같은 큰 레퍼런스 → 장당 7MB 안으로 맞춰 보내거나, 못 맞추면 '아무것도 안 보냄' 실패 — 400 을 반복하지 않는다. (Task 5 시험)
5. 키는 맞는데 잔액 0 → 402 는 다시 안 보내고 "아틀라스 잔액이 부족해요" , 점은 빨강이 아니다(키 거절과 구분). (Task 3·5 시험)

---

### Task 1: `atlas.py` — 연결표 · 목록/스키마 동기 · 모델 상태 · 크기 등급

**Files:**
- Create: `atlas.py`
- Create: `tests/personal/fixtures/atlas/models.json` (실제 `/api/v1/models` 에서 연결표의 id 만 남긴 것), `tests/personal/fixtures/atlas/schemas/<id 의 / 를 __ 로>.json` (실제 스키마 그대로 — 스크래치 `atlas/schemas/` 에 받아 둔 것)
- Modify: `tests/personal/_h.py` — `FakeHTTP` 가 라우트가 `(status, bytes, content_type)` 를 돌려주면 그대로 보낸다
- Test: `tests/personal/t_atlas_catalog.py`, `tests/personal/run_all.py` 에 추가

**Interfaces:**
- Produces:
  - `MODELS: dict[str, dict]` — 앱 모델 id → `{"t2i": str, "edit": str, "family": "gemini"|"seedream"|"gpt"}` (스펙 §3 표 그대로, 나노바나나 3 = `google/nano-banana-3/text-to-image`·`/edit`)
  - `api_base() -> str`
  - `fetch_catalog(timeout: float = 20) -> dict` — `{"fetched_at": float, "models": {atlas_id: {"fields": {name: {"type", "enum": list|None, "max_items": int|None, "default"}}, "required": [str]}}}` (연결표에 있는 id 만; 스키마를 못 읽은 id 는 `{"broken": True}`)
  - `load_cached(data_dir: str) -> dict|None`, `save_cached(data_dir: str, cat: dict) -> None` — 파일 `atlas_catalog.json`
  - `model_state(cat: dict|None, model: str) -> {"open": bool, "why": str}` — why 는 Global Constraints 의 잠금 문구 중 하나 또는 `""`
  - `size_tier(family: str, w: int, h: int) -> str` — gpt: ≤1,600,000→`1K`, ≤5,500,000→`2K`, 그 위 `4K` / seedream: ≤1,300,000→`1K`, ≤3,000,000→`1.5K`, ≤5,500,000→`2K`, 그 위 `4K`
  - `APP_RATIOS = ["1:1","4:3","3:4","16:9","9:16","3:2","2:3","21:9","4:5","5:4","9:21","3:1","1:3"]`
  - `combos(cat: dict, model: str, edit: bool) -> dict` — `{"tiers": {tier: {ratio: wire_size}}, "auto": bool, "qualities": list, "complexities": list, "formats": list, "background": bool, "max_refs": int}`; gemini 는 `tiers = {RES.upper(): {ratio: ratio}}`(enum 의 resolution × aspect_ratio, `auto` 는 `"auto"` 키로), seedream/gpt 는 size 목록의 각 크기를 `size_tier` 와 비율(APP_RATIOS 중 ±2% 이내 가장 가까운 것)로 분류, 어느 비율에도 안 맞는 크기는 버림. `formats` 에서 `gif` 는 뺀다.

- [ ] **Step 1: 고정 자료 만들기** — 스크래치의 실제 `models.json`·스키마에서 연결표 id 만 골라 fixtures 로 복사(나노바나나 3 은 목록에 넣지 않는다). FakeHTTP 바이트 응답 지원.
- [ ] **Step 2: 실패하는 시험 쓰기** `tests/personal/t_atlas_catalog.py` (FakeHTTP 가 fixtures 를 내어 줌, `NANOBANANA_TEST_ATLAS_BASE` 로 연결):

```python
cat = atlas.fetch_catalog()
check("only mapped ids", set(cat["models"]) <= {v for m in atlas.MODELS.values() for v in (m["t2i"], m["edit"])})
check("open: seedream 5.5", atlas.model_state(cat, "seedream-5-5-261028") == {"open": True, "why": ""})
check("NB3 not listed -> locked", atlas.model_state(cat, "gemini-nano-banana-3")["why"] == "아틀라스에 아직 없음")
check("no catalog -> locked", atlas.model_state(None, "gpt-image-2")["why"] == "아틀라스 목록을 받지 못했어요")
# NB3 appears with the gemini shape -> opens; with another shape -> locked
check("NB3 listed, gemini shape -> open", atlas.model_state(cat_with_nb3_gemini, "gemini-nano-banana-3")["open"])
check("NB3 listed, other shape -> update needed",
      atlas.model_state(cat_with_nb3_odd, "gemini-nano-banana-3")["why"] == "아틀라스 형식이 바뀌어 업데이트가 필요해요")
check("broken schema locks only that model", atlas.model_state(cat_broken_gpt26, "gpt-image-2.6-flare")["open"] is False
      and atlas.model_state(cat_broken_gpt26, "gpt-image-2")["open"])
check("tiers", atlas.size_tier("seedream", 1776, 1328) == "1.5K" and atlas.size_tier("gpt", 1024, 1536) == "1K"
      and atlas.size_tier("gpt", 2048, 1152) == "2K" and atlas.size_tier("seedream", 2880, 2880) == "4K")
c = atlas.combos(cat, "seedream-5-5-261028", edit=True)
check("seedream 5.5 edit 4K 16:9 = 3840*2160", c["tiers"]["4K"]["16:9"] == "3840*2160")
c = atlas.combos(cat, "gpt-image-2.6-sunburst", edit=False)
check("gpt 2.6: no 1K 16:9, 4K 16:9 = 3840x2160, no gif", "16:9" not in c["tiers"].get("1K", {})
      and c["tiers"]["4K"]["16:9"] == "3840x2160" and "gif" not in c["formats"] and c["auto"])
c = atlas.combos(cat, "gemini-3-pro-image", edit=False)
check("nano banana pro: 1K/2K/4K, no auto", set(c["tiers"]) == {"1K", "2K", "4K"} and not c["auto"])
check("cache round trip", (atlas.save_cached(dd, cat), atlas.load_cached(dd))[1]["models"] == cat["models"])
check("frozen ignores the test base", ...)   # run_py with sys.frozen faked -> api_base() == "https://api.atlascloud.ai"
```

- [ ] **Step 3: 실행해 실패 확인** — `"C:\NanoBanana_build\venv\Scripts\python.exe" tests\personal\t_atlas_catalog.py` → `ModuleNotFoundError: atlas`
- [ ] **Step 4: `atlas.py` 의 위 함수들 구현.** NB3 의 gemini 꼴 판정 = 스키마 칸이 `{model, prompt, aspect_ratio, resolution}` 를 포함하고 편집 쪽에 `reference_images` 가 있음.
- [ ] **Step 5: 실행해 통과 확인** → `checks N, failed 0`
- [ ] **Step 6: Commit** `git add atlas.py tests/personal/t_atlas_catalog.py tests/personal/fixtures/atlas tests/personal/_h.py tests/personal/run_all.py` · 메시지 파일로 `git commit -F`

### Task 2: `atlas.py` — 옮기기(translate)와 대조(check)

**Files:**
- Modify: `atlas.py`
- Test: `tests/personal/t_atlas_translate.py`

**Interfaces:**
- Consumes: Task 1 `MODELS`, `combos`, catalog dict.
- Produces:
  - `class Refused(Exception)` — `.field`, `.value`, `.allowed`, `str()` = `"아틀라스가 이 값을 받지 않아요: {field} {value} (받는 값: …)"`
  - `translate(cat, model, *, aspect, resolution, quality="", complexity="", bg_transparent=False, output_format="png", has_refs=False, ref_size=None) -> dict` — `{"route": "atlas", "atlas_model": id, "family": str, "body": {...프롬프트·레퍼런스 빼고}, "size": "WxH" 또는 tier, "background": "transparent"|"auto"|None}`. 실패는 `Refused`.
  - `prompt_for(family: str, prompt: str) -> str` — seedream·gemini 는 `[Image N]`→`image N`(app 의 `_seedream_prompt` 와 같은 결과), gpt 는 그대로.
  - `ref_field(family) -> str` — gemini/seedream `reference_images`, gpt `images`.
  - `check(cat, atlas_model, body: dict) -> None` — 모르는 칸·enum 밖·maxItems 초과·필수 누락이면 `Refused`.

- [ ] **Step 1: 실패하는 시험** `tests/personal/t_atlas_translate.py`:

```python
t = atlas.translate(cat, "seedream-5-5-261028", aspect="16:9", resolution="4K", has_refs=True, bg_transparent=True)
check("seedream 5.5 edit 4K", t["atlas_model"] == "bytedance/seedream-v5.5/edit" and t["body"]["size"] == "3840*2160"
      and t["body"]["background"] == "transparent" and t["body"]["output_format"] == "png")
t = atlas.translate(cat, "seedream-5-5-261028", aspect="auto", resolution="2K", has_refs=True, ref_size=(900, 1600))
check("seedream auto + 9:16 ref -> 2K 9:16 preset", t["body"]["size"] == "1584*2816")
t = atlas.translate(cat, "seedream-5-5-261028", aspect="auto", resolution="2K")
check("seedream auto, no ref -> 1:1", t["body"]["size"] == "2048*2048")
t = atlas.translate(cat, "gemini-nano-banana-2.1", aspect="16:9", resolution="4K")
check("NB 2.1 t2i", t["body"] == {"aspect_ratio": "16:9", "resolution": "4k", "thinking_level": "high"}
      and t["atlas_model"] == "google/nano-banana-2.1/text-to-image")
t = atlas.translate(cat, "gpt-image-2.6-sunburst", aspect="16:9", resolution="4K", quality="max", complexity="high", has_refs=True)
check("gpt 2.6 edit", t["atlas_model"] == "openai/gpt-image-2.6-sunburst/edit" and t["body"]["size"] == "3840x2160"
      and t["body"]["quality"] == "max" and t["body"]["complexity"] == "high" and t["body"]["moderation"] == "low" and t["body"]["n"] == 1)
expect_refused("gpt 1K 16:9 is not on Atlas -> refused, not substituted",
               lambda: atlas.translate(cat, "gpt-image-2.6-sunburst", aspect="16:9", resolution="1K"), field="size")
expect_refused("nano banana pro auto ratio refused", lambda: atlas.translate(cat, "gemini-3-pro-image", aspect="auto", resolution="2K"), field="aspect_ratio")
expect_refused("gif refused", lambda: atlas.translate(cat, "gpt-image-2.6-flare", aspect="1:1", resolution="1K", output_format="gif"), field="output_format")
expect_refused("custom refused", lambda: atlas.translate(cat, "gpt-image-2", aspect="custom", resolution="1K"), field="size")
expect_refused("closed model refused", lambda: atlas.translate(cat, "gemini-nano-banana-3", aspect="1:1", resolution="1K"), field="model")
expect_refused("check: unknown field", lambda: atlas.check(cat, "google/nano-banana-2.1/edit", {"model": "google/nano-banana-2.1/edit", "prompt": "x", "reference_images": ["a"], "bogus": 1}), field="bogus")
expect_refused("check: 15 refs on NB 2.1", lambda: atlas.check(cat, "google/nano-banana-2.1/edit", {"model": "google/nano-banana-2.1/edit", "prompt": "x", "reference_images": ["a"] * 15}), field="reference_images")
check("prompt mention -> image N for seedream/gemini, kept for gpt",
      atlas.prompt_for("seedream", "[Image 2] cat") == "image 2 cat" and atlas.prompt_for("gpt", "[Image 2] cat") == "[Image 2] cat")
```

- [ ] **Step 2: 실행해 실패 확인** → `AttributeError: module 'atlas' has no attribute 'translate'`
- [ ] **Step 3: 구현.** gemini: aspect·resolution(소문자) + 2.1·3 만 `thinking_level: "high"`(스키마에 칸이 있을 때). seedream: `size` = `combos(...)["tiers"][resolution][ratio]`, `output_format: "png"`, 스키마에 `background` 가 있을 때만 `background`. gpt: `size`(auto 비율이면 `"auto"`), `quality`, `complexity`(스키마에 있을 때), `background`, `output_format`, `moderation: "low"`, `n: 1`. `translate` 끝에서 `check(cat, id, {model, prompt: "x", <ref_field>: ["x"] if has_refs, **body})` 로 스스로 대조.
- [ ] **Step 4: 통과 확인** → `failed 0`
- [ ] **Step 5: Commit**

### Task 3: `atlas.py` — 전송(접수·기다리기·받기·키 확인)

**Files:**
- Modify: `atlas.py`
- Test: `tests/personal/t_atlas_client.py`

**Interfaces:**
- Produces:
  - `class AtlasError(Exception)` — `.kind` ∈ `"retry"`(접수 안 됨이 확실 — 429/503/보내기 전 연결 실패), `"refused"`(400/403/404/413/451), `"auth"`(401), `"balance"`(402), `"maybe_billed"`(500/502/504/응답 전 끊김/시간 초과), `"failed"`(접수 후 실패 — `.code`, 환불됨), `"moderation"`(`error_code` 1039), `"lost_result"`(completed 인데 결과를 못 받음); `.status`, `.request_id`
  - `submit(key: str, body: dict, timeout: float = 60) -> str` — prediction id (두 응답 꼴 모두)
  - `wait(key: str, pid: str, should_cancel=lambda: False, max_s: float = 600, sleep=time.sleep) -> list[str]` — outputs; 취소면 `AtlasError("cancelled")`(`.kind = "cancelled"`)
  - `download(url: str, tries: int = 3) -> bytes`
  - `check_key(key: str) -> ("ok"|"invalid"|"unknown", reason: str)` — `GET /public/v1/balance`: 200 ok, 401 invalid, 그 밖 unknown

- [ ] **Step 1: 실패하는 시험** (FakeHTTP 로 아틀라스 흉내 — 접수·상태·결과 PNG·잔액):

```python
check("submit: data-wrapped", atlas.submit(K, body_sd) == "p1")
check("submit: top-level shape", atlas.submit(K, body_gpt) == "p2")
check("wait: processing -> completed", atlas.wait(K, "p1", sleep=no_sleep) == [base + "/out/p1.png"])
check("download bytes", atlas.download(base + "/out/p1.png")[:8] == b"\x89PNG\r\n\x1a\n")
expect_kind("429 -> retry", 429, "retry"); expect_kind("503 -> retry", 503, "retry")
expect_kind("500 -> maybe_billed", 500, "maybe_billed"); expect_kind("504 -> maybe_billed", 504, "maybe_billed")
expect_kind("401 -> auth", 401, "auth"); expect_kind("402 -> balance", 402, "balance"); expect_kind("404 -> refused", 404, "refused")
expect_kind("read timeout after send -> maybe_billed", "slow", "maybe_billed")
expect_kind("connection refused before send -> retry", "closed_port", "retry")
expect_wait_kind("status failed -> failed (refunded)", {"status": "failed", "error": "x", "error_code": 5}, "failed")
expect_wait_kind("error_code 1039 -> moderation", {"status": "failed", "error": "nsfw", "error_code": 1039}, "moderation")
expect_wait_kind("timeout -> failed", {"status": "timeout"}, "failed")
check("cancel stops waiting", kind_of(lambda: atlas.wait(K, "p_slow", should_cancel=lambda: True, sleep=no_sleep)) == "cancelled")
check("key check", atlas.check_key(K)[0] == "ok" and atlas.check_key("bad")[0] == "invalid")
check("key never in an error text", all(K not in str(e) for e in seen_errors))
check("no enable_sync_mode sent", all("enable_sync_mode" not in r.json() for r in fake.calls if r.method == "POST"))
```

- [ ] **Step 2: 실패 확인** → `AttributeError: ... submit`
- [ ] **Step 3: 구현.** urllib, `Authorization: Bearer`, `User-Agent: NanoBanana-Personal`. 오류 본문의 `msg`/`message` 와 `X-Request-ID` 를 담되 키는 절대 넣지 않는다. 대기 간격 2,2,3,3,4,5,5…초.
- [ ] **Step 4: 통과 확인**
- [ ] **Step 5: Commit**

### Task 4: 개인판 키·토글·목록 API, 오른쪽 위 점, 생성 문(gate)

**Files:**
- Modify: `personal_keys.py` (`PROVIDERS` 에 `"atlas"`, `verify("atlas", key)` → `atlas.check_key`, `public_status` 에 atlas, `route_of(rec) -> str`, `with_route(rec, route) -> dict`)
- Modify: `app.py` 개인판 구역(`# personal edition keys`): `/api/personal/keys` 가 atlas 를 받음, 새 `/api/personal/route` (POST `{route}`), 새 `/api/personal/atlas` (GET), `_personal_dots`, `_client_gate`, 목록 동기(`_atlas_refresh(force: bool) -> None`, 30분 타이머, `_atlas_catalog() -> dict|None` 보내기 직전 600초 넘으면 새로)
- Test: `tests/personal/t_atlas_app.py`

**Interfaces:**
- Consumes: Task 1 `fetch_catalog/load_cached/save_cached/model_state/combos`, Task 3 `check_key`.
- Produces:
  - `GET /api/personal/atlas` → `{"ok": true, "route": "direct"|"atlas", "fetched_at": float, "models": {app_model: {"open": bool, "why": str, "t2i": <combos>, "edit": <combos>}}}` (토큰 필요 — 개인판 규칙 30)
  - `POST /api/personal/route {"route": "atlas"|"direct"}` → `{"ok": true, "route": ...}`; 아틀라스로 바꾸면 그 자리에서 `_atlas_refresh(force=True)`
  - `_personal_route() -> str`
  - `/api/status` 의 개인판 점: 아틀라스 모드면 `{"atlas": "connected"|"checking"|"error"|"disconnected"}` 만, 직통이면 지금 그대로

- [ ] **Step 1: 실패하는 시험** (run_py 로 개인판 격리 앱 + FakeHTTP 아틀라스):

```python
check("old vault record (no route) reads as direct", r_old["route"] == "direct" and r_old["keys"]["studio"]["set"])
check("atlas key saved encrypted, only last 4 shown", r_save["ok"] and r_keys["keys"]["atlas"]["tail"] == K[-4:] and K not in vault_bytes)
check("bad atlas key refused (401)", r_bad["error"] == "invalid_key")
check("route toggles and survives a restart", r_route["route"] == "atlas" and after_restart_route == "atlas")
check("toggle to atlas fetches the list once", fake_models_calls_after_toggle == 1)
check("dots in atlas mode = one atlas dot", set(status_atlas["personal_dots"]) == {"atlas"})
check("dots in direct mode unchanged", set(status_direct["personal_dots"]) == {"studio", "openai", "seedream"})
check("gate: atlas mode, no atlas key -> refused with the lock text", "아틀라스 키 필요" in gate_nokey)
check("gate: atlas mode, NB3 -> 아틀라스에 아직 없음", "아틀라스에 아직 없음" in gate_nb3)
check("gate: direct mode unchanged", gate_direct_ok is None)
check("/api/personal/atlas needs the window token", r_no_token_status == 403)
check("list unreachable -> cached copy used; no copy -> all locked",
      models_from_cache_open and all(not v["open"] for v in no_copy["models"].values()))
check("company edition: no /api/personal/route", company_route_status == 404)
check("no request to the company gateway", gateway_calls == 0)
```

- [ ] **Step 2: 실패 확인**
- [ ] **Step 3: 구현.** 저장·토글은 `_personal_update` 하나로. 목록 사본 위치 `_user_data_dir()`. 키 거절(401)은 `state: "rejected"` → 점 빨강, 잔액(402)은 점을 바꾸지 않는다.
- [ ] **Step 4: 통과 확인**, `tests/personal/run_all.py` 전체 ALL GREEN
- [ ] **Step 5: Commit**

### Task 5: 생성 경로 — 옮기기 → 레퍼런스 맞추기 → 대조 → 접수 → 기다리기 → 저장

**Files:**
- Modify: `app.py`:
  - `_gen_img_cfg(...)`: 개인판 + `_personal_route() == "atlas"` 이면 `atlas.translate(...)` 결과를 img_cfg 로(`Refused` → `/api/generate` 가 `{"ok": false, "error": str(e)}` 로 거절, 아무것도 안 만듦)
  - `_seedream_ref_url` 를 `_fit_ref_data_url(png_bytes, max_b64: int, max_px: int, log=None, label="Seedream") -> str` 로 일반화(시드림은 같은 값으로 부름 — 동작 그대로)
  - `generate_one_image`: `img_cfg.get("route") == "atlas"` 면 `_generate_one_image_atlas(job, prompt, ref_payloads, model, img_cfg)`
  - `_generate_one_image_atlas`: 빈 슬롯 빼기 → `_fit_ref_data_url`(gemini 7MB·`max_px` 없음, seedream 30MB·36MP, gpt 50MB) → `atlas.prompt_for` → 본문 → `atlas.check` → `submit`(kind `retry` 만 앱의 재시도 간격으로) → `wait`(should_cancel = self.cancel_flag) → `download` → PIL(`_to_display_image`) → 결과 `{"status": "success", "api_used": "atlas", "atlas_model", "atlas_id", "image", ...}`; kind `failed` 는 같은 장 다시(앱 재시도 횟수), `moderation`/`refused`/`balance`/`auth`/`maybe_billed`/`lost_result` 는 끝(`maybe_billed`·`lost_result` 는 `maybe_billed: True`), `auth` → `_personal_mark_rejected("atlas")`, 404 → `_atlas_refresh(force=True)`
  - gen_settings 에 `route`, `atlas_model`, `atlas_id`, `atlas_size`(실제 보낸 크기) 기록. 갤러리 배지 `api_used == "atlas"`.
- Modify: `static/app.js` 배지 표(`badgeMap`)에 `atlas: { cls: "atlas", text: " [A]" }`; `static/style.css` 배지 색 1줄
- Test: `tests/personal/t_atlas_generate.py`, `tests/t_seedream_refs.py` 그대로 통과

**Interfaces:**
- Consumes: Task 2 `translate/check/prompt_for/ref_field/Refused`, Task 3 `submit/wait/download/AtlasError`, Task 4 `_personal_route/_atlas_catalog`.
- Produces: 결과 dict 키 `atlas_model`, `atlas_id`; gen_settings 키 `route`, `atlas_model`, `atlas_id`, `atlas_size`.

- [ ] **Step 1: 실패하는 시험** (격리 개인판 앱, 아틀라스 모드, FakeHTTP):

```python
check("seedream 5.5 + 2 refs -> edit id, refs as data URLs in order, prompt image N",
      sent["model"] == "bytedance/seedream-v5.5/edit" and len(sent["reference_images"]) == 2
      and sent["reference_images"][0].startswith("data:image/png;base64,") and "image 1" in sent["prompt"])
check("slot hole [None, ref] -> one ref", len(sent_hole["reference_images"]) == 1)
check("gpt refs go in `images`", "images" in sent_gpt and "reference_images" not in sent_gpt)
check("saved as PNG with the gallery record", r["status"] == "success" and gs["route"] == "atlas" and gs["atlas_id"] == "p1")
check("failed then completed -> 2 submits, success", submits_failed_then_ok == 2 and r2["status"] == "success")
check("moderation -> 1 submit, failed, not maybe_billed", submits_mod == 1 and r_mod["status"] == "failed" and not r_mod.get("maybe_billed"))
check("500 on submit -> 1 submit, maybe_billed", submits_500 == 1 and r_500.get("maybe_billed"))
check("429 then ok -> 2 submits", submits_429 == 2)
check("402 -> no resend, readable, dot not red", submits_402 == 1 and "잔액" in r_402["error"] and dot_after_402 != "error")
check("401 -> atlas dot red", dot_after_401 == "error")
check("refused before sending (8K PNG ref fits under 7MB for nano banana)", len(b64_of(sent_big["reference_images"][0])) <= 7 * 2**20)
check("Stop while waiting -> cancelled, no resend", r_stop["status"] == "cancelled" and submits_stop == 1)
check("toggle during a batch: queued jobs keep their route", routes_of_batch1 == {"atlas"} and routes_of_batch2 == {"direct"})
check("refused value -> /api/generate refuses, nothing queued", gen_refused["ok"] is False and queued_after == 0)
check("direct mode request bytes unchanged", direct_body == direct_body_before_this_task)   # recorded fixture
```

- [ ] **Step 2: 실패 확인**
- [ ] **Step 3: 구현** (위 Files 목록대로)
- [ ] **Step 4: 통과 확인** + `tests/t_seedream_refs.py`(25)·`tests/t_nb3.py`(57)·`tests/t_seedream_55_4k.py`(29) 그대로
- [ ] **Step 5: Commit**

### Task 6: 화면 — '내 키' 토글 · 아틀라스 점 · 모델 잠금 · 아틀라스가 받는 값만 · 기억하는 값

**Files:**
- Modify: `templates/index.html` — 점 줄에 `<span id="atlasDot" class="dot disconnected" style="display:none">` + 라벨 `Atlas`(숨김), '내 키' 창에 `<div id="myKeysRoute"></div>` (행들 위)
- Modify: `static/app.js`:
  - `_atlas = null` (GET `/api/personal/atlas` 결과), `atlasMode() -> bool`, `refreshAtlas()`
  - `_modelLock(m)`: 아틀라스 모드면 `!keys.atlas.set → "아틀라스 키 필요"`, `!_atlas.models[m].open → _atlas.models[m].why`
  - `getModelSpec(model)`: 아틀라스 모드면 직통 스펙의 복사본에서 — `resolutions` = 직통 ∩ `tiers` 키, `aspects` = 지금 해상도 칸의 값에서 되는 비율(+`auto` 가 있으면), `custom` 없음, `qualities`/`complexities`/`formats` 는 교집합(gif 없음), `showBackground` = `background`, `refLimit` = `max_refs`; t2i/edit 는 `refSlotCount > 0` 로 고른다
  - 해상도 칸이 바뀌면 아틀라스 모드에서 비율 목록 다시 채우기(값이 빠지면 가장 가까운 비율 + 토스트)
  - `_routeWant` — 아틀라스 때문에 화면에서 바뀐 값의 원래 값 `{resolution, aspect, output_format}`; 사람이 칸을 바꾸면 그 칸만 지움; 모드가 바뀌거나 탭을 읽을 때 원래 값이 지금 되면 되돌림. 서버에 `route_want` 로 저장(아래)
  - '내 키' 창: 맨 위 두 라디오(`회사별 직통 키` / `아틀라스 클라우드 키 하나`), 아틀라스 키 줄(`_MYKEY_ROWS` 에 `{p: "atlas", name: "Atlas Cloud", what: "모든 모델", url: "https://www.atlascloud.ai/console/api-keys", note: "충전한 잔액에서 나가요"}`), 아틀라스 모드면 직통 세 줄 흐리게
  - 토글: POST `/api/personal/route` → `refreshAtlas()` → `rebuildModelSelect()` → `applyModelSpec(현재 모델, 현재 값)` → 바뀐 칸이 있으면 토스트 "아틀라스에선 {칸} {원래} 대신 {지금} — 직통으로 돌아가면 원래대로"
  - 점: 아틀라스 모드면 studio/openai/seedream 점 숨기고 `atlasDot` 만
- Modify: `app.py` — 탭 상태 `route_want: dict`(기본 `{}`): `/api/settings` GET/POST·프로젝트 저장/열기에 그대로 실음(서버는 해석하지 않음)
- Modify: `static/style.css` — 라디오·흐린 줄·`.dot` 그대로 재사용
- Test: `tests/personal/t_atlas_ui.py` (node 로 app.js 평가 — `tests/t_nb3.py` 의 stand-in page 방식) + `route_want` 저장/열기 서버 시험

**Interfaces:**
- Consumes: Task 4 의 `/api/personal/atlas`·`/api/personal/route` 응답 꼴.
- Produces: 화면 상태만. 서버 탭 필드 `route_want`.

- [ ] **Step 1: 실패하는 시험** (node — `_atlas`·`_myKeys` 를 고정 자료로 채워 평가):

```python
check("atlas: gpt 2.6 resolutions 1K/2K/4K, 1K has no 16:9", o["gpt_res"] == ["1K","2K","4K"] and "16:9" not in o["gpt_aspects_1K"])
check("atlas: no custom / no gif", "custom" not in o["gpt_aspects_4K"] and "gif" not in o["gpt_formats"])
check("atlas: nano banana pro has no auto", "auto" not in o["pro_aspects"])
check("atlas: NB3 locked with the text", o["lock_nb3"] == "아틀라스에 아직 없음")
check("atlas: no key -> 아틀라스 키 필요", o["lock_nokey"] == "아틀라스 키 필요")
check("direct mode: specs identical to MODEL_SPECS", o["direct_same"] is True)
check("edit vs t2i follows refs", o["flare_1k_11_t2i"] and not o["flare_1k_11_edit"])
check("toggle: 4K 16:9 gpt stays; 1K 16:9 -> nearest + want remembered", o["after_toggle"] == {"res": "1K", "aspect": "4:3"} and o["want"]["aspect"] == "16:9")
check("toggle back to direct restores 16:9", o["after_back"]["aspect"] == "16:9" and o["want"] == {})
check("manual change clears the remembered value", o["want_after_manual"].get("aspect") is None)
```
(서버) `check("route_want saved with the project and read back", loaded["route_want"] == {"aspect": "16:9"})`

- [ ] **Step 2: 실패 확인**
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** + `tests/t_nb3.py` 의 node 시험(직통 시작 규칙) 그대로
- [ ] **Step 5: 격리 서버로 화면 확인** — 개인판 소스 실행(격리)에서 '내 키' 토글·잠금·점 스크린샷 1장씩을 사용자에게 보여 준다(메모리: 빌드 전에 화면 먼저)
- [ ] **Step 6: Commit**

### Task 7: 세팅 불러오기 · 저장된 탭 · 회사판 무변화 · 문서

**Files:**
- Modify: `static/app.js` `loadSetup`/`loadSettings` 경로 — 되살린 값을 `applyModelSpec` 이 아틀라스 규칙으로 맞추고 `_routeWant` 기록 + 토스트(모드는 바꾸지 않음)
- Modify: `CLAUDE.md` §2.5(아틀라스 토글 · 파일 · 규칙), §1(파일 목록 `atlas.py`, 시험), §7 함정 1줄(아틀라스 400/402/1039 읽는 법)
- Test: `tests/personal/t_atlas_ui.py` 에 불러오기 시험 추가, `tests/personal/exe_personal.py` 에 "직통 모드에서 Atlas 점·라디오가 기본값으로 보인다" 확인 추가

- [ ] **Step 1: 실패하는 시험**

```python
check("Load setup of a direct 1K 16:9 GPT picture in atlas mode -> shown 1K 4:3, want 16:9, route unchanged",
      o["load_res"] == "1K" and o["load_aspect"] == "4:3" and o["want"]["aspect"] == "16:9" and o["route"] == "atlas")
check("Load setup of an atlas picture in direct mode -> values as saved", o["load_direct"] == {"res": "1K", "aspect": "4:3"})
check("company edition page has no atlas controls", company_html_has_atlas is False)
```

- [ ] **Step 2: 실패 확인** · **Step 3: 구현** · **Step 4: 통과** — `tests/personal/run_all.py` ALL GREEN, `tests/t_nb3.py`·`t_seedream_refs.py`·`t_seedream_55_4k.py` 통과, `exe_personal.py` 통과(5656 이 비어 있을 때 — 아니면 사용자에게 부탁)
- [ ] **Step 5: Commit**

### Task 8: 실제 키 시험 (사용자 승인 뒤) → 독립 검토 → 배포

이 과제는 돈이 들고 사용자 키가 필요하다 — 시작 전에 대화에서 승인받는다.

- [ ] **Step 1:** 격리 개인판(소스)을 띄우고 사용자가 '내 키'에 아틀라스 키를 직접 넣는다(대화에 붙이지 않음). 스크립트는 격리 데이터 폴더의 금고에서 키를 메모리로만 읽는다.
- [ ] **Step 2: 무료 확인** — 잔액 조회, 목록 동기, 모델별 `translate`+`check` 통과.
- [ ] **Step 3: 승인된 장수만 생성** (모두 1K·low): 나노바나나 2.1 글→그림 1 · 편집 1, 시드림 5.5 투명 1 · 편집 1, GPT 2.6 Flare 1(+목록 밖 `WxH` 1회 → 받으면 Task 2 의 GPT 크기 규칙을 넓히는 후속), GIF 1(→ 받는 방식이 확인되면 GIF 여는 후속), 일부러 실패(검수 아닌 실패)시킨 1건의 환불 확인(잔액 전후).
- [ ] **Step 4:** 응답 꼴·결과 주소·실제 크기를 기록하고 시험 자료(fixtures)와 다르면 고친다.
- [ ] **Step 5: 독립 검토 1회**(메모리 규칙 — 코드와 스펙만 주고), 찾은 것은 재현 시험 → 수정.
- [ ] **Step 6: 배포** — 배포 스킬(`.claude/skills/나노바나나api배포/SKILL.md`)대로 두 판(회사판은 바뀐 게 없어도 같은 VERSION 으로 같이 — §4.6), E2E 는 개인판 업데이트 뒤 토글·아틀라스 키가 남는지 포함.
