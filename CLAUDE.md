# NanoBanana — 개발/배포 가이드

멀티 프로바이더 AI 이미지 생성 데스크톱 앱 (Flask + pywebview + PyInstaller).
이 문서 하나로 **구조 · 원리 · 규칙 · 배포 · 관리**를 파악할 수 있게 씁니다. 낡은 내용을 발견하면 즉시 고칠 것.

> 최종 갱신: 2026-12-25 (v2026-12-2502: Ideogram 시작 화질과 나노바나나 2 Lite 생각 단계를 high 로 — §6.1. v2026-12-2501: 새 이미지 모델 FLUX · Recraft · Ideogram · Muse 두 판 같이, 기본 모델은 나노바나나 3 — §6.1. 새 게이트웨이도 배포됨(9cd81529). 회사 키 넷도 등록됨 — 2501 회사판에서 새 모델이 열려 있다. 실제 생성 17장 시험도 끝남(전부 성공, 기록 금액 = 실제 차감액). 12/10 게이트웨이: 관리자 페이지 기간 버튼·'오늘'을 UTC 로 통일, 동기화 시각은 한국 시각, 시트는 3,000행까지 읽고 닿으면 멈춤 — 사용량 날짜는 UTC·수집 유실 없음 §6.1.1. 0902: 개인판 아틀라스 클라우드 토글 — 키 하나로 모든 이미지 모델, 패널은 아틀라스가 받는 값만, 독립 검토 2회 · **개인판 기능·규칙은 [개인판_안내.md](개인판_안내.md) 한 곳에** §2.5. 0901: 나노바나나 3 — 8K·투명 배경·PNG 로 받기, 4K 에서 시작, 메뉴는 3 Pro 바로 아래(별은 3 Pro 그대로) §6.1 · 대시보드 단가 행. 2701: 시드림 5.5 4K — API 가 8,294,400px 까지 받는다, 비율마다 정확한 픽셀로 §6.1 ·  시드림 레퍼런스가 30 MiB(base64)·3600만 화소를 넘으면 앱이 맞춰 보낸다 — 다른 PC 의 400 'input image 31.74 MiB exceeds 30 MiB' §6.1·§7. 2402: 개인판 '내 키' 버튼은 열쇠+개수만, 회사별 키 상태는 오른쪽 위 점이 실시간으로 · 업데이트해도 키가 남는 이름들을 시험으로 고정 §2.5. 2401 개인판 — 같은 소스로 회사와 아무 관련 없는 `NanoBanana-Personal.exe` 를 따로 만들어 공개 저장소로 배포 §2.5·규칙 28~31·§4.6·§7, `_MEI` 청소가 쓰는 중인 폴더를 안 건드림. 1901 — 미니창은 본창이 뜬 뒤 앱이 직접 만든다(pywebview 의 10초 제한 피함) §2.4·규칙 26·§7. 1801: 에이전트 프롬프트는 글자만 · PowerShell 객체로 부푼 프로젝트 파일을 열 때 정리 · 큰 파일은 목록에서 훑기만 §2.2·규칙 27·§7. 1702: 미니창에서 같은 일 여러 번 = 한 줄 ×N §2.4. 1701: 본창과 미니창 둘 중 하나만. 1601: 미니창(작업 상태를 화면 구석에, 시댄스 미니창과 자리 나누기) §2.4·규칙 26, DPI 모니터별 v2. 1301: 묶음 id 를 실행 내내 기억해 두 번 생성 막음 · 레퍼런스 읽는 사이 닫힌 탭엔 생성 안 함 §2.2·규칙 25. 1201: Gemini 512 를 문서 값 "512" 로 §6.1. 1001: 시드림 5.5·투명 배경 §6.1, 재시도 판단을 예외 우선으로 §7)

---

## 0. 빠른 요약 (TL;DR)

- **실행**: onefile PyInstaller EXE (`NanoBanana.exe`) 하나. 키 설치 스크립트는 폐기(v2026-10-0801~)
- **키**: PC 에 평문으로 두지 않는다. 앱이 켤 때 게이트웨이에서 키 전부를 받아 **메모리에만** 들고,
  PC 에는 그 윈도우 계정만 풀 수 있는 암호화 파일(출입증·키 사본)만 남는다. 새 PC 는 관리자 승인(4자리 번호). §2.1
- **프론트**: HTML/CSS/JS를 Flask가 서빙, pywebview(WebView2) 창에서 렌더
- **백엔드**: Flask 127.0.0.1:5656, `app.py` 단일 파일에 상태+라우트 전부
- **프로바이더 7사**: Google Gemini(Vertex/Studio) · OpenAI gpt-image-2 / 2.5 / 2.6 · BytePlus Seedream ·
  FLUX(Black Forest Labs) · Recraft · Ideogram · Muse(Meta) (v2026-12-2501~, 두 판 다, `vendors.py`. 회사판은 게이트웨이에 키를 넣어야 열린다 — §6.1 '크레딧으로 청구하는 세 회사' · 'Muse Image 2')
  (Reve는 2026-09 API 서비스 종료로 제거 — 구 프로젝트의 reve-create는 로드 시 기본 모델로 자동 폴백)
- **멀티 프로젝트 탭**: 앱 상태는 `_Shared`(앱 전역) + 프로젝트별 `AppState` N개.
  `state`는 "이 요청이 다루는 프로젝트"를 가리키는 프록시라 기존 라우트는 그대로 동작
- **에이전트 → 탭 지정 생성** (v2026-10-2001~): `/api/generate` 에 `pid` 를 주면 그 탭에 그 요청의 값으로만 생성.
  화면의 탭도, 그 탭의 입력칸도 안 바뀐다. 모르는 pid 는 404. §2.2
- **미니창** (v2026-11-1601~, Windows): 돌고 있는 작업만 화면 구석에 띄우는 작은 창. 본창 📌 옆 버튼으로 켜고, 본창을 내렸을 때 새 작업이 오면 저절로 뜬다.
  시댄스 미니창과 같은 구석에 오면 겹치지 않게 쌓인다(`%APPDATA%\Freewill\mini-dock`). §2.4
- **개인판** (2026-11-24~, Windows): 같은 소스로 만드는 두 번째 EXE `NanoBanana-Personal.exe`. **회사와 아무 관련 없다**(게이트웨이·팀·프로젝트·사용량·회사 키 확인 전부 없음), 그러나 **할 수 있는 일은 회사판과 항상 같다**(규칙 28) —
  각자 자기 키를 앱의 '내 키' 에 넣어 쓴다(회사별 상태는 오른쪽 위 점). MCP·바깥 프로그램은 못 보낸다. 배포는 공개 저장소 `freewill-nanobanana-personal` 의 릴리스만. §2.5
  12/09~ '내 키' 맨 위 토글로 **아틀라스 클라우드 키 하나**로도 보낸다(`atlas.py`). **개인판 기능·규칙 정리: [개인판_안내.md](개인판_안내.md)**
- **배포**: GitHub Release에 EXE 업로드 → 사용자는 **앱을 껐다 켜기만 하면 자동 설치** (클릭 불필요)
- **버전**: `vYYYY-MM-DDNN` — **오늘 날짜 기준**, 같은 날 재릴리스는 NN 증가, 날짜 바뀌면 01부터
- **맥**: EXE 없이 소스 실행 (`server_mac.py` + `keys.env`), git pull로 업데이트

---

## 1. 프로젝트 구조

```
나노바나나 api/                     # 프로젝트 루트 = 문서 저장 폴더
├── app.py                  # Flask 서버 + AppState(상태·로직 전부), ~6850줄, 라우트 82개
├── launcher.py             # pywebview 창 수명주기 + 단일인스턴스 + --updater 모드 + 부팅 업데이트 체크
├── mini_window.py          # 미니창(Windows): 창 자리·크기·시댄스와 쌓기·메뉴·저절로 뜨기 (v2026-11-1601~, §2.4)
├── updater.py              # 버전 체크 + 자산 다운로드/검증 + EXE 자기교체 + 자동설치 시도 예산
├── nb_gateway.py           # 게이트웨이 클라이언트: 출입증·키 받기, DPAPI 금고, 승인 요청, 평문 정리, 사용량 spool
├── edition.py            # 회사판/개인판 판별 + 판마다 다른 이름(포트·제목·폴더·저장소…). 번들 안 EDITION 파일 하나가 정한다 (§2.5)
├── netpath.py            # 네트워크 경로(\\서버\…)를 건드려도 되는지: 같은 네트워크·연결한 드라이브·사용자가 고른 곳만 (2026-12-29~, 규칙 33)
├── personal_keys.py      # 개인판 '내 키': 다듬기·무료 확인·DPAPI 금고 (회사판에선 안 쓰임)
├── atlas.py              # 개인판 아틀라스 클라우드: 모델 연결표·공개 목록/스키마 동기·옮기기·대조·접수/대기/받기 (Flask 모름, §2.5)
├── vendors.py            # FLUX · Recraft · Ideogram · Muse (두 판 다): 모델 표·키 확인·요청 만들기·보내기·대기·받기 (Flask 모름, §6.1)
├── edition_personal/     # 개인판에만 번들: EDITION ("personal") + app.ico (개인판 아이콘, 바나나)
├── NanoBananaPersonal.spec  # 개인판 PyInstaller 설정 = NanoBanana.spec + edition_personal/
├── gateway/register_keys.py # 새 네 회사 키 · 트래커 비밀번호를 게이트웨이에 등록 (사람이 실행). **이 PC 에만 있다 — 공개 저장소에 올리지 말 것**(시험 tests/t_register_keys.py 도)
├── gateway/worker.js       # Cloudflare Worker (키 배포·승인·사용량 집계·관리자 페이지). wrangler deploy
├── VERSION                 # 현재 버전 (커밋 대상, EXE에 번들됨)
├── NanoBanana.spec         # PyInstaller onefile 설정
├── static/app.js           # 프론트 로직 전부 (~5100줄)   static/style.css
├── static/nb_token.js      # 모든 페이지 맨 앞: 창 토큰 받기 (개인판은 주소 조각 #nbt= → 메모리+쿠키, §2.5)
├── tests/t_vendors.py      # FLUX·Recraft·Ideogram·Muse: 가짜 서버로 (돈 0, 약 30초)   tests/t_gateway_credit.mjs  # 크레딧 집계 (node, 임시 DB)
├── tests/t_app_security.py # 웹 페이지·프로젝트 파일·끊긴 PC 가 못 해야 하는 일 (두 판)   tests/t_gateway_security.mjs  # 같은 걸 워커에 (node, 임시 DB)
├── tests/personal/         # 개인판 시험: run_all.py (소스, 돈 0) · exe_personal.py · exe_both.py (빌드한 EXE)
├── templates/index.html    # 메인 UI
├── templates/viewer.html   # 프리뷰 창 (자체 완결 — 뷰어 로직 전부 이 파일)
├── templates/prompt_popup.html
├── templates/mini.html     # 미니창 화면 (자체 완결, `{% raw %}` 로 감쌈)
├── server_mac.py           # 맥 전용 진입점 (Flask를 브라우저로 띄움)
├── requirements_mac.txt    NanoBanana.command    keys.env.example
├── dist/NanoBanana/        # 배포 산출물
├── _retired/               # 은퇴 소스 (빌드 제외, 절대 src로 복사 금지)
└── .claude/skills/나노바나나api배포/SKILL.md   # 배포 절차 (배포 시 반드시 따를 것)
```

### 빌드 보조 경로 (한글 경로 회피)
```
C:\NanoBanana_build\
├── src\    # 빌드 시 소스를 여기로 복사 (PyInstaller가 읽음)
└── venv\   # 빌드 전용 파이썬 ⚠ `venv` 가 맞음 (과거 표기 venv_build 는 폐기)
```

### 사용자 데이터
```
~/.nanobanana/prefs.json                 # skip_delete_confirm, prompt_history
~/.nanobanana/last_seen_version.txt      # "업데이트 완료" 팝업 판단
~/.nanobanana/auto_update_state.json     # 자동설치 시도 예산 (버전별)
~/.nanobanana/gw_token.vault             # 출입증 (DPAPI — 이 PC·이 계정만 풀림). 맥은 로그인 키체인
~/.nanobanana/gw_keys.vault              # 키 사본 (DPAPI) — 게이트웨이가 안 될 때 켜기용
~/.nanobanana/gateway.json               # 출입증 메타(누구/언제). 토큰 자체는 없음 (옛 버전은 평문으로 뒀다)
~/.nanobanana/usage_spool.jsonl          # 아직 못 올린 사용량 (30초마다 업로드)
~/.nanobanana/mini_window.json           # 미니창 설정 (구석·핀·투명도·저절로 뜨기·마지막 모니터)
~/.nanobanana/mini_today.json            # 미니창 "오늘 N장 · 실패 M" (날짜가 바뀌면 0부터)
%APPDATA%/Freewill/mini-dock/            # 미니창 자리 파일 — 시댄스와 같이 쓰는 폴더 (자기 파일만 쓴다, §2.4)
~/.nanobanana-personal/                  # 개인판 데이터 (personal_keys.vault = 내 키 DPAPI 금고, 그 밖은 회사판과 같은 파일 이름)
~/Documents/NanoBanana Personal JSON/ · ~/Desktop/NanoBanana Personal_Output/ · ~/Pictures/Screenshots/NanoBanana Personal Clipboard/   # 개인판 폴더
~/Documents/NanoBanana JSON/             # 프로젝트 세션 JSON
~/Pictures/Screenshots/NanoBanana Clipboard/  # 클립보드·업로드 ref 캐시 (SHA1 이름)
~/Desktop/NanoBanana_Output/             # 기본 출력 폴더
%TEMP%/_MEI<random>/                     # PyInstaller 런타임 해제 폴더 (런처가 고아 청소)
%TEMP%/nanobanana_update.log             # 스왑 단계별 로그 (실패 진단용)
```

---

## 2. 동작 원리

### 부팅 흐름
```
NanoBanana.exe 실행
  ├── (모듈 로드) stdout UTF-8 재설정 + print 래퍼 + 고아 파일(.new.exe/.exe.old) 청소
  ├── sys.argv[1]=="--updater" 면 → _run_as_updater() 로 분기 (UI/Flask 없이 스왑만)
  ├── 단일 인스턴스 mutex → 이미 실행 중이면 기존 창 포커스 후 종료
  ├── Program Files 경고 / WebView2 존재 확인  (API 키 검사는 없다 — 키는 창이 뜬 뒤 받는다, 규칙 21)
  ├── 포트 5656 점유 시 기존 창 포커스 후 종료 (mutex 놓친 경우 폴백)
  ├── 백그라운드 업데이트 체크 스레드 기동 (2초 지연)  ★ 절대 끄지 말 것 (§3-1)
  ├── Flask 스레드 기동 → 준비 대기(최대 15초)
  └── pywebview 창 생성 → WebView2가 http://127.0.0.1:5656 로드
```

### 2.1 키 — 서버가 원본, PC 엔 암호화 사본만 (v2026-10-0801~)
```
켤 때 (app._init_keys, init_api 안)
  금고 사본(gw_keys.vault) 있으면 → 바로 클라이언트 생성 (네트워크 대기 0) → 뒤에서 /key 로 새로 받아 바뀌었으면 교체
  없으면 → /key (v=2) 를 기다림 → 실패하면 옛 설치가 남긴 환경변수 키(있으면)로 우선 동작
  출입증 없음 → ① 옛 티켓 등록(환경변수의 OpenAI 키) — 2026-10-08 ENROLL_OPEN="0" 으로 닫음, 지금은 늘 거절
               ② 승인 요청 → 화면 위 배너에 4자리 번호 → 관리자 페이지 PC 탭에서 승인 → 5초 폴링으로 받음
게이트웨이에서 새로 받은 게 확인되면(한 번) → nb_gateway.scrub_plaintext: 옛 평문 사본 정리
  → plaintext_left: 그래도 남은 것의 "이름만" → /report → 관리자 페이지 PC 탭 "평문 키" 칸 (0802~)
     (정리됨 / 남음: 무엇 / 확인 전. 지난번과 같으면 안 보냄 → 깨끗한 PC 는 한 번만. 워커는 대문자 변수 이름 꼴만 저장)
생성 중 프로바이더가 "키 무효"(401·API key not valid·leaked) → 게이트웨이에 다시 묻고(60초 스로틀) 바뀌었으면 즉시 재시도
```
- **생성은 여전히 PC → 프로바이더 직통.** 게이트웨이는 키를 나눠줄 뿐 중계하지 않는다(4K 1~2분 응답이
  워커 제한·지역 차단에 걸리는 걸 피하려고). 속도 변화 0
- **Vertex 는 키 파일이 없다.** 워커가 VERTEX_SA 로 1시간 토큰을 만들어 주고(`/vertex-token`), 앱은
  google-auth `Credentials(refresh_handler=...)` 로 만료 전에 알아서 다시 받는다. Studio 가 먼저라 대개 안 쓰인다
- **평문 정리 규칙** (`scrub_plaintext`): 일반 이름(OPENAI_API_KEY·ARK_API_KEY·REVE_API_KEY)은 값의 sha256 이
  회사 키(`known_hashes` = 현재 + TICKET_HASHES + RETIRED_KEY_HASHES)일 때만 지운다 — 같은 이름을 다른 프로그램이
  쓸 수 있다. NANOBANANA_* 는 이름으로 우리 것. Vertex 키 파일은 client_email 이 게이트웨이 SA 일 때만.
  EXE 옆 .bat 은 회사 키가 들어 있고 setx 가 있을 때만. `NANOBANANA_DATA_DIR` 이 걸린 테스트에선 안 돈다
- **`NANOBANANA_STUDIO_KEY=managed-by-gateway` 는 일부러 남긴 표시다.** 옛 launcher 는 이 값이 비면 시작을
  거부했다 → 정리된 PC 에서 옛 EXE 를 켜도 부팅해서 스스로 업데이트하게 하려는 것. 지우지 말 것(규칙 22)
- **끊기**: 관리자가 PC 탭에서 끊으면 /key·/usage 가 401 "revoked" → 앱이 출입증·사본을 버리고 승인 화면으로.
  끊긴 PC 는 티켓으로 되돌아오지 못한다(워커가 거부) — 다시 쓰려면 새 번호 승인
  - **끊김·횟수 기록은 D1 `token_state` 가 원본이다**(2026-12-29~, `gateway/token_state.sql`). KV 는 지역마다 1분쯤 늦어서, 예전엔 끊은 직후
    그 PC 의 횟수 기록이 옛 값을 도로 써 끊김이 풀릴 수 있었다. **KV 출입증 기록은 발급·끊기 때 말고 다시 쓰지 말 것.** D1 이 답을 못 하면 503(잠시 뒤 다시) — 앱은 저장해 둔 키로 계속 간다
  - **앱의 키 사본은 3일까지만**(`nb_gateway.KEYS_MAX_AGE_S`). 켜 둔 앱은 6시간마다 키 서버에 다시 묻고(`_watch_keys`), 3일 넘게 답을 못 받으면 키를 내려놓고 "키 서버에 3일 넘게 연결하지 못해 멈췄습니다" — 연결되면 저절로 이어진다
  - **퇴사·분실은 끊기 + 업체에서 키 새로 발급이 한 벌이다.** 끊기는 앞으로 못 받게 할 뿐이다
- **관리자·변경 비밀번호는 틀리면 잠긴다**(D1 `auth_tries`): 한 곳에서 15분에 서로 다른 틀린 값 10개, 변경 비밀번호는 모두 합쳐 1시간 30개 → 429 "잠겼습니다". 급하면 D1 에서 `DELETE FROM auth_tries`
- **워커 배포 순서: `gateway/token_state.sql` 을 원격 D1 에 먼저 → 워커.** 반대로 하면 모든 PC 의 키 요청이 503 이 된다(여러 번 돌려도 되는 SQL)
- **재설치**: 같은 윈도우 계정·같은 PC 이름이면 승인할 때 예전 출입증을 그대로 돌려준다(ident 재사용) → PC 기록 이어짐
- **새 PC 온보딩**: 최신 EXE 만 주고(구버전은 환경변수 키 없으면 시작을 거부해 업데이트도 못 받는다) → 번호 승인

### 2.2 에이전트가 탭을 지정해 보내기 (v2026-10-2001~)
설계 원문: `D:\연구\2026.10.02 api mcp\앱 패치 계획 — 탭 이동 없이 보내기.md` §2 (커넥터·시댄스 쪽은 그쪽 세션 몫)
```
원칙
  화면의 탭을 바꾸지 않는다            → switch 없음, 새 탭은 activate:false
  그 탭의 입력칸에 쓰지 않는다          → 프롬프트·모델·비율·레퍼런스는 요청에 실어 그 묶음에만 (1회성)
  pid 는 엄격                          → 모르는 pid 는 404 no_such_tab. 화면 탭으로 폴백 안 함 (규칙 24)
  팀·프로젝트는 사람만 고른다           → 미설정 탭은 needs_billing 으로 거절 → 사람이 탭의 "!" / 우클릭 "팀·프로젝트…"
```
| 요청 | 하는 일 |
|---|---|
| `GET /api/projects` | `agent_pid: true`·`features:["agent_pid","agent_model_defaults","caller_batch_id","batch_billing","check_only","waiting_tabs","batch_id_run"]`(기능 확인), 탭마다 `pid·name·generating·billing_confirmed`, `waiting_tabs:[{name,path,missing_since}]`(드라이브가 안 붙어 못 연 지난 탭 — pid 없음, 같은 이름으로 새로 만들면 둘이 된다) |
| `POST /api/generate` `{pid, prompt, settings:{model,aspect,resolution,quality,complexity,count,custom_w,custom_h,openai_bg_transparent,output_format,gif_size,gif_frames,gif_frame_ms}, ref_paths:[..], batch_id?, check_only?}` | 그 탭에 생성 → `{ok, batch_id, pid, count, queued, outstanding, sends, custom_changed?}`(`sends` = 프로바이더에 실제로 나갈 값). pid 가 없으면 예전 그대로(화면 탭의 입력칸 = 창의 Generate), 단 `batch_id`·`check_only` 를 pid 없이 보내면 `pid_required` |
| `GET /api/batch?pid=&batch_id=` | 그 묶음의 `count·done·failed·cancelled·pending·finished·preparing·billed·billed_failed·billing_unknown·images·errors`. `finished` 면 더 올 것 없음 |
| `GET /api/gallery?pid=&strict=1&batch_id=` | 그 묶음의 이미지 (항목마다 `batch_id`) |
| `GET /api/settings?pid=` · `/api/refs?pid=` · `/api/billing/state?pid=` | 그 탭 읽기 (엄격) |
| `POST /api/stop {pid}` | 그 탭만 멈춤 |
| `POST /api/projects/new {title, activate:false}` | 화면을 안 바꾸고 새 탭 (사람이 시켰을 때만). false·0·"false"·"0"·"no"·"off" 다 "안 바꿈" |

- **에이전트 요청에는 앱 설정이 섞이지 않는다** (2026-11-05 사용자 결정 — "MCP 가 medium 에 갇히면 위험"). 탭의 입력값도, 모델 설정의 시작값·스위치도 읽지 않는다. 보낸 값만 쓰고, 빠진 값은 그 모델의 기본: `quality` 맨 위(2.5·2.6 `max`, gpt-image-2 `high`), `resolution` 맨 위(시드림 5.5 는 2701~ `4K`, 나노바나나 3 은 맨 위가 8K 지만 창과 같은 `4K` — 8K 는 보내야 나온다), `aspect` `auto`(GPT 는 레퍼런스가 없으면 `1:1` — auto 는 크기를 OpenAI 에 맡겨 해상도가 버려진다. 시드림 5.5 4K 도 레퍼런스가 없으면 2880² 정사각 — 4K 엔 모델이 모양을 고르는 이름이 없다. 모양이 있는 프롬프트면 `aspect` 를 보낼 것), `count` 1, `complexity` `high`, `output_format` `png`, 투명 끔, GIF `512x512`·9·200. `model` 을 비우면 `unknown_model`, Custom 인데 크기를 비우면 `bad_custom_w`. 탭에서 오는 건 과금·저장 폴더·파일 이름·갤러리뿐
- **에이전트가 보낸 값**이 안 맞으면
  고치지 않고 거절: `bad_aspect|bad_resolution|bad_quality|bad_complexity|bad_output_format|bad_gif_size|bad_gif_frames|bad_gif_frame_ms|bad_count|bad_custom_w|bad_custom_h|bad_openai_bg_transparent`
  + `field` + `allowed`. 숫자 칸도 같다(`count` 50 이 10 으로, `"abc"` 가 탭 값으로 바뀌던 것을 2026-11-05 에 막음). 투명 배경을 켜라고 보냈는데 그 모델에 없으면 거절, `"false"`·`"0"` 은 끄기. 화면 메뉴가 막는 값과 같은 기준 (`_agent_settings_problem`). 예전 경로는 모르는 비율을 조용히 빼고 갤러리엔 요청한 비율을 적었다.
  `output_format` 을 빼면 그 탭의 형식을 따른다 — 탭이 GIF 면 2.6 요청은 `.gif` 로 나온다(갤러리 항목의 `format` 으로 구분)
- 이 요청에서 쓰지 않은 칸은 답의 `ignored` 에 이름을 적는다(`output_dir`·`fixed_prompt`·오타, GIF 가 아닐 때의 `gif_*`). 탭 설정에 있는 이름은 보내는 쪽이 오타인지 알 수 없어서다
- 그 밖의 거절: `unknown_model`(은퇴한 `reve-create` 도 — 저장물을 열 때와 달리 기본 모델로 바꿔 생성하지 않는다. 옛 이름 `-preview` 는 같은 모델이라 따라간다), `ref_limit`(모델별 장수), `ref_unreadable`, `ref_duplicate`(픽셀 비교 — 다시 저장한
  사본도 잡힘, 드롭과 같은 규칙), `svg_no_refs`(SVG + 레퍼런스), `Empty prompt`, 큐 가득, 멈추는 중. 거절이면 아무것도 생성되지 않는다
- **프롬프트는 글자만** (v2026-11-1801~): 글자가 아니면 `bad_prompt`(+ PowerShell 객체면 `hint`), 5만 자 넘으면 `prompt_too_long`(`AGENT_PROMPT_MAX`). `check_only` 도 같다. 새 탭 제목도 `bad_title`·`title_too_long`(200자).
  **이유(2026-11-18 제보)**: 에이전트가 PowerShell 5.1 에서 `Get-Content` 로 읽은 프롬프트를 `ConvertTo-Json` 으로 보내면 글자가 아니라 `{"value": 글, "PSPath": .., "PSProvider": {..형식 정보..}}` 객체가 간다
  (`-Raw` 없이 읽으면 그런 객체의 배열). 그전 앱은 `str()` 해서 40자 글이 38만 자(`-Depth 6` 이면 4,700만 자)가 됐고, 그게 모델로 가고 그림마다 세 번 저장돼 한 탭 파일이 2.18GB(8,414장)가 됐다 —
  저장 한 번 40초+, 열 때 6GB, 사진이 안 뜨고 멈춤. 보내는 쪽은 `[string](Get-Content f -Raw)` 나 `[IO.File]::ReadAllText(f)` 로 보내면 된다(실측). 판단은 `_text_problem` 하나
- 크기 계산은 창·에이전트 모두 `_gen_img_cfg` 하나. 갤러리 "Load setup" 은 에이전트 프롬프트를 섹션 하나로 돌려준다
- 창 쪽 표시: `batch_started` 이벤트(탭 줄 점이 첫 장이 아니라 시작부터 켜짐. 에이전트 묶음이면 "에이전트가 'X' 탭에서
  N장 생성을 시작했습니다" 토스트), `projects_changed`(탭 줄 다시 그림), 팀·프로젝트 미설정 탭의 "!" 표시
- **호출자가 만드는 `batch_id`** (2026-11-06~, 영문·숫자·`-`·`_` 8~64자, **앱 전체에서 하나**): 연결이 끊겨도 돈이 두 번 안 나가게 하는 칸. 받자마자 `_batch_claims` 로 잡는다(레퍼런스 인코딩 전, 4K 12장이면 30초 가까이 걸린다) — 그동안 `/api/batch` 는 `preparing:true`. 이미 쓴 id 면 생성 없이 `{ok, duplicate:true, preparing, batch_id, pid, count}`. 열린 탭 전부의 집계·갤러리에서 찾는다(재시작하면 pid 가 새로 매겨져 같은 pid 가 다른 탭일 수 있다 — 그 탭 과금으로 또 만들면 안 된다). 답의 `pid` 가 있는 곳. **그리고 이 실행에서 연 에이전트 묶음 id 를 전부 따로 기억한다**(`_batch_seen`, 지우지 않는다 — 한 줄에 수십 바이트, v2026-11-1301~ `features` 의 `batch_id_run`): 집계 50개에서 밀려나고 그림이 지워졌거나 다 실패했어도, 탭이 닫혔어도 duplicate. 그 전엔 이 경우 새 요청으로 받아 두 번 생성·과금했다(11/13 시뮬레이션에서 재현). 닫힌 탭이면 답의 `pid` 로 `/api/batch` 가 `no_such_tab` 이다. 거절된 요청·`check_only` 는 묶음을 안 열어 id 를 쓰지 않는다 → 앱이 그대로면 `no_such_batch` 일 때 같은 id 로 다시 보내도 안전(만들어졌으면 duplicate, 아니면 생성). **재시작 뒤엔 아니다**: 앱은 재시작 전 묶음을 기억하지 못해 그림이 없으면 새로 만든다. 대기 중이던 장은 사라졌지만 돌던 장은 값이 나갔을 수 있다 → 커넥터가 `CSRF_TOKEN` 이 바뀐 것으로 재시작을 알아채고 사람에게 묻는다(pid 는 재시작 뒤 다른 탭일 수 있어 못 쓴다). **이 토큰을 실행마다 새로 만드는 방식을 바꾸면 커넥터 세션에 먼저 알릴 것.** 잡아 둔 id 를 탭의 `batches` 에 넣지 말 것 — 앞 워커가 끝날 때 닫아 버린다. **안 끝난 묶음은 50개 정리에서 밀어내지 않는다**(`count` 1 묶음 51개가 큐에 있으면 첫 id 를 잃고 두 번 생성됐다). **레퍼런스 인코딩을 큐 뒤로 옮기지는 않았다**(돈 나가는 경로를 건드리는 데 비해 이 칸으로 문제가 이미 풀린다)
- **`/api/batch` 의 돈** (2026-11-06~, 장 단위): `billed` 값이 나간 장, `billed_failed` 그중 실패·취소, `billing_unknown` 실패·취소인데 모르는 장(시간 초과·끊김, 사용량 없는 200, 워커 사고, SDK 가 안에서 다시 시도한 끝의 오류 — 앞 시도가 안 보인다). **실패한 묶음을 다시 보내도 돈이 더 안 나가는 건 뒤의 둘이 모두 0 일 때뿐이다.** PNG 라고 공짜가 아니다 — 제미나이는 이미지 없이 끝나도 청구된다(§6.1.1). 판단은 `_ImageAttempts`·`_result_charge`·`_may_have_billed`. OpenAI SDK 의 자체 재시도(`max_retries` 기본 2)는 그대로 두고 `x-stainless-retry-count` 로 알아본다 — 끄면 재시도 간격이 앱 쪽 10초대로 바뀐다
- **`check_only`** (2026-11-06~): 실제 생성과 같은 검사(거절 답도 똑같다)를 하고 `{ok, check_only:true, pid, model, count, aspect, resolution, quality, sends, custom_changed?, ignored, outstanding, queue_full, stopping}` 만 돌려준다. 생성·큐·묶음·탭·이벤트·과금 선택 전부 그대로(`_billing_gate(write=False)`), 폴더도 안 만들고 PNG 인코딩도 안 한다. `false·0·"false"·"0"·"no"·"off"` 외엔 전부 켬(돈이 안 나가는 쪽으로 읽는다). 큐가 찼거나 멈추는 중이면 값은 맞으니 거절하지 않고 `queue_full`·`stopping` 으로 알린다 — 그 상태로 보내면 잠깐 거절된다
- **본문을 못 읽으면 `bad_json`** (2026-11-06~). 창은 본문 없이 보낸다. 예전엔 깨진 JSON·`text/plain` 이 빈 요청으로 읽혀 창의 Generate 로 떨어졌다 — 화면 탭에서 진짜 생성된다. Content-Type 은 안 본다(`force=True`)
- **커넥터는 `features` 를 보고 보낼 것.** 옛 앱은 `batch_id`·`check_only` 를 모르고 **그대로 생성해 돈이 나간다**
- **묶음 집계는 메모리에만** (탭마다 최근 50개, 재시작하면 사라짐 → 그땐 갤러리 `batch_id` 로). `_batch_open` 은
  `pending_jobs_lock` 안에서(일이 워커에 보이기 전에). 워커가 끝날 때 못 끝난 묶음 닫기(Stop → cancelled, 사고 →
  failed)도 **같은 락 안에서** — 밖에서 하면 그 틈에 들어온 다음 묶음까지 닫아 버린다
- **에이전트가 부르면 안 되는 것** (서버가 막지 않는다 — 커넥터 정책으로 막는다): `/api/billing/set`(짐작 금지. 커넥터 `--set-billing` 은 사용자가 대화에서 고른 값만 넣는다, 2026-11-04 사용자 결정),
  `/api/projects/switch`, `POST /api/settings`(입력칸 쓰기), `/api/events`(pop 방식이라 화면 팝업을 가로챈다),
  `/api/status`(화면 탭 기준)

### 2.3 탭의 팀·프로젝트 (Status 칸) — 저장한 값은 유지 (2026-11-05 변경)
예전엔 켤 때마다 다시 확인받았다(2026-09-16 규칙). 번거롭다는 요청으로 바꿨다.
```
파일에 팀·프로젝트 둘 다 있음 → load_project 가 확인된 것으로 되살림 (수동·자동 저장 구분 없음)
다시 묻는 경우    → 둘 중 하나라도 빔 · 받은 목록에 없음(내려감·삭제) · 새 탭 · 저장 전 탭
못 받은 목록      → 묻지도 막지도 않음. 디스크 사본(catalog_cache.json, at=0)은 창을 채우는 용도일 뿐,
                    그 사본에 없다고 "사라졌다" 하지 않는다 (사본보다 새 프로젝트일 수 있다)
```
- 판단은 `_billing_check` 하나. 화면·에이전트가 읽는 값은 `_billing_usable`(네트워크 안 탐, 탭 줄이 자주 부른다),
  생성 직전은 `_billing_gate`(5분 넘은 목록이면 새로 받음). `refreshBillingBar` 는 목록을 먼저 받고 상태를 물어야 한다 —
  순서가 바뀌면 켤 때 사라진 건을 멀쩡하다고 듣고 묻지 않는다
- 에이전트: 저장된 탭은 재시작 뒤에도 사람의 재확인 없이 생성된다. **고르는 건 여전히 사람만**, 새 탭은 `needs_billing`
- 탭 파일을 건네받아 열면 파일에 적힌 팀·프로젝트로 바로 잡힌다(Status 칸에 보인다)

### 2.4 미니창 (v2026-11-1601~, Windows)
아이디어 전상필님 11/13, 설계는 11/13~16 격리 데모에서 사용자와 정함. 정리: `기획_미니창_점검목록.md`, 두 앱 공통 규칙: `..\Freewill_미니창_공통규칙.md`.
```
launcher  → 본창이 화면에 뜬 뒤(shown) 스레드에서 mini_window.start() — 숨긴 채 만든다. 본창이 닫히면 mini_window.close() (규칙 26)
           1901~: webview.start() 전에 만들면 pywebview 가 둘째 창부터 '첫 창이 10초 안에 떠야' 만든다(`_create_children`) — 느린·바쁜 PC 에선
           미니창이 조용히 안 생기고 버튼이 20초 멈춘 뒤 실패했다(11/18 시험 2회, 11/19 본창을 12초 늦춰 재현)
둘 중 하나 → 1701~ 작업관리자 '간단히 보기' 처럼 본창과 미니창 중 하나만 보인다(사용자 11/17 "미니창을 띄우면 당연히 본창은 없어져야"):
           본창 📌 옆 버튼(/api/mini/toggle) → 미니창이 뜨고 본창은 숨는다(작업표시줄에서도). 미니창의 ↗ · 줄 클릭 · × · Alt+F4 →
           본창이 먼저 돌아오고 미니창이 들어간다(창이 하나도 없는 순간이 없게). 작업표시줄에서 본창을 되살려도 미니창은 들어간다.
           미니창 우클릭 '앱 종료' = 본창을 띄우고 평소대로 닫기(저장 확인). 앱을 한 번 더 실행하면(두 번째 실행) 떠 있는 앱에
           /api/mini/toggle 로 본창을 돌려 달라고 한다(launcher._ask_running_app_back_to_main) — 트레이가 없어서 이게 돌아오는 길이다
저절로    → 본창을 내렸을 때(최소화, 작업표시줄엔 남음) 새 묶음/막힌 요청이 오면 미니창이 뜬다(설정에서 끌 수 있음). 목록이 비면 저절로 닫힌다
읽는 것   → app.mini_summary() (/api/mini): 묶음 하나 = 줄 하나(창·에이전트 모두, 에이전트 줄엔 MCP 칩), 끝난 줄 90초·실패 10분·눌러 본 줄은 바로 빠짐,
           팀·프로젝트 없는 탭으로 온 에이전트 요청(needs_billing)은 노란 알림, "오늘 N장 · 실패 M"
같은 일 ×N → 1702~ 같은 탭에 같은 일을 여러 번 보낸 묶음은 한 줄 + 오른쪽 ×N(사용자 11/17 "낭비하지 않고"): 장수·진행 합산, 하나라도 돌면 도는 중,
           다 끝나면 완료(실패가 있으면 실패 N장). 창과 에이전트는 따로. 누르면 그 줄의 묶음 전부(`ids`)가 빠진다
```
- **같은 일의 열쇠는 `_mini_same_key`** — 모델·프롬프트 전체·비율·해상도·화질·img_cfg(형식·투명·GIF·복잡도)·**레퍼런스 그림의 바이트**(경로 아님). 장수·시드는 뺀다. `_enqueue_batch` 가 락 밖에서 만들어 묶음 기록 `mini.same` 에 둔다.
  어느 묶음끼리 한 줄인지는 `_mini_linked`: 시작 순서대로, **줄이 아직 보이는 동안 온** 묶음은 그 줄에 붙고 줄이 빠진 뒤 온 묶음은 새 줄을 연다. 줄은 **큰 묶음 하나**처럼 빠진다(`_mini_row_end`: 도는 게 있으면 계속,
  다 끝나면 마지막으로 끝난 때부터 실패가 있으면 10분 · 없으면 90초) — 그래서 먼저 끝난 묶음도 나머지와 같이 빠지고, 끝난 지 오래된 옛 묶음이 새 줄에 섞여 숫자가 부풀지 않는다.
  (처음엔 묶음마다 제 시계로 빠지게 했다가, 앞 묶음이 실패하고 뒤 묶음이 성공하면 '실패' 줄이 10분을 못 채우고 사라져 부하 시험에 걸렸다.)
  줄의 `id` 는 첫 묶음(줄이 이어지는 동안 그대로 — 화면이 줄을 다시 안 그린다), `ids`·`n` 이 묶음 전부. 미니창의 "새 일" 판단(`mini_window._auto`)은 줄이 아니라 묶음 id 로 본다(같은 줄에 붙은 새 묶음도 새 일)
- **줄의 모델·해상도·프롬프트는 대기열에 넣는 순간의 값**(`_batch_open(..., mini=)` → 묶음 기록의 `mini`). 요청 본문에서 읽으면 창의 Generate 줄이 빈다(데모에서 겪음). `/api/batch` 는 칸을 이름으로 골라 답하므로 이 칸은 안 나간다
- **모델 이름은 갤러리 이름표(`static/app.js` 의 `_MODEL_SHORT`)를 서버가 읽어 쓴다** — 새 모델은 거기 하나만 넣으면 갤러리·미니창이 같이 바뀐다. 표에 없으면 ID 에서 날짜 꼬리를 뗀다. "GPT Image 2.x" 만 줄 폭 때문에 "GPT 2.x"
- 크기 세 단계(알약·카드·펼침), 폭은 모두 300, 높이는 단계마다 고정(줄이 오가도 창이 안 움직인다 — 사용자 "점잖게"). 머리줄 단추 하나가 펼침→카드→알약을 돈다. 핀: 구석 고정 / 자유 위치
- **시댄스와 자리 나누기**: 각 앱이 `mini-dock\<앱>.json` 자기 파일만 쓴다. 같은 모니터·구석이면 먼저 켜진 쪽(`since`)이 구석, 나중 쪽이 앞 카드의 **실제 자리** 22 바깥에 앉는다(카드 사이 22 = 화면 끝에서 22).
  좌표는 '실제 픽셀 ÷ 그 모니터 배율' + `px`(실제 픽셀). 커질 때 뒤 창이 있으면 커질 자리를 먼저 적고 비킨 뒤 커진다(최대 1.3초). 읽다 실패하면 마지막으로 읽은 기록을 쓴다.
  `NANOBANANA_DATA_DIR` 시험에선 데이터 폴더 안의 `mini-dock` 을 쓴다(진짜 폴더에 쓰면 시댄스가 진짜 창으로 본다). `NANOBANANA_MINI_DOCK_DIR` 로 바꿀 수 있다
- 창은 작업표시줄·Alt+Tab 에 안 나온다(도구 창). 항상 위가 빠지면 되건다. 우클릭은 Windows 기본 메뉴(작은 창 안에 잘리지 않게)
- **DPI**: launcher 가 모니터별 v2 를 먼저 켠다(안 되면 예전 v1). 창 좌표 = 화면 실제 픽셀이라는 전제를 미니창의 자리 계산이 쓴다
- 시험(격리, 돈 안 듦): `mini_harness.py`(데모 가짜 생성기·시험용 시댄스 + 진짜 app.py·mini_window.py) 위에서 크기·부하·두 모니터·모델별 4종 — 스크래치에 있다. 실제 시댄스 시험판과의 측정은 `qa_live.py`

### 2.5 개인판 (설계 2026-11-23, 첫 릴리스 2026-11-24)
**한눈에 보는 정리: [개인판_안내.md](개인판_안내.md)** — 개인판 기능을 바꾸면 그 문서도 같이 고칠 것.
설계서 `docs/superpowers/specs/2026-11-23-nanobanana-personal-design.md` · 계획 `docs/superpowers/plans/2026-11-23-nanobanana-personal.md`.
사용자: **"개인판은 회사랑 아무 관련이 없고 그냥 자기 키 넣어두면 쓸 수 있다는 거임.. 그거 이하 이상 없어"** (11/23).
사용자: **"개인판도 회사판이랑 할 수 있는 건 같아야하지 항상"** (12/25) — 없는 건 회사 것(키 서버·승인·팀/프로젝트·사용량)·에이전트 길·맥뿐.
```
판 정하기   frozen 이면 sys._MEIPASS\EDITION 이 정확히 "personal" 일 때만 개인판 — 환경변수는 무시(회사 PC 에서 섞이지 않게).
            소스 실행만 NANOBANANA_EDITION=personal (시험용). 분기는 edition.PERSONAL 하나
이름표      회사 / 개인: 포트 5656 / 35657 · 잠금 이름 · 창 제목 NanoBanana / NanoBanana Personal (미니 "… mini") · 데이터 ~/.nanobanana / ~/.nanobanana-personal ·
            프로젝트·출력·클립보드 폴더 · 미니 자리 nanobanana 1 / nanobanana-personal 1.5 · 저장소 · 교체 로그 · AppUserModelID — 전부 edition.py 상수
회사 것 0   게이트웨이(키·승인·사용량·카탈로그·Vertex 토큰)·환경변수 키·~/.nanobanana 를 읽지도 부르지도 않는다. nb_gateway 는 DPAPI 도우미(vault_get/put)만.
            회사 키 막기도 없다 — 키 지문 앞 8글자로 게이트웨이에 묻는 길을 만들어 배포까지 했다가 위 결정으로 같은 날 뺐다(워커도 되돌림)
내 키       왼쪽 위 '내 키 N/7' (열쇠 타일 + 개수, 키가 0개면 강조색 테두리). 회사마다의 상태는 버튼이 아니라 오른쪽 위 점이 실시간으로 보인다
            (사용자 11/24 "우측 상단 색이 증명할 텐데"): `_personal_dots` — 키 없음 회색 · 확인됨 초록 · 확인 전 노랑(.dot.checking) · 거절됨 빨강
            (클라이언트만 있다고 초록이 아니다 — 생성 중 401 이면 바로 빨강). 점에 툴팁, 누르면 '내 키' 창. 회사판 점은 예전 그대로.
            업데이트는 EXE 만 바꾼다 — 키는 ~/.nanobanana-personal/personal_keys.vault(DPAPI, 고정 entropy). 이 이름들을 바꾸면 모두의 키가 사라진다(t_keys_status.py 가 고정).
            붙여 넣은 키 다듬기(공백·따옴표·"Bearer ") → 자기 프로바이더로 무료 확인:
            Gemini 모델 목록(키는 헤더로) · OpenAI 모델 목록(200·403=됨 — 이미지 전용으로 권한을 줄인 키는 목록이 403) ·
            BytePlus 모델마다 size "1x1" 로 보내 400=씀 / 403·404=콘솔에서 활성화 필요 / 401=틀림
            → DPAPI 금고 personal_keys.vault (못 쓰면 저장 안 함, 평문 대체 없음). 화면엔 끝 네 글자만. 인터넷이 없으면 '확인 전' 으로 저장 → 다음에 켤 때 확인.
            저장·삭제·확인 결과 반영은 _personal_update 하나로 차례로(동시에 두 키를 저장하면 하나가 사라지던 것 11/23 재현·수정).
            FLUX·Recraft·Ideogram·Muse 도 같은 창에서 받는다(12/25, vendors.check_key — 잔액·계정·dry_run·모델 목록으로 무료 확인). 아틀라스에 이 모델들이
            없어서 연결 방식과 상관없이 그 회사 키로 보낸다: 아틀라스로 갈지는 _via_atlas(model) 하나로만 물을 것(_personal_route 만 보면 이 넷이 아틀라스로 간다)
            금고를 못 열면(로그인 직후) 뒤에서 다시 시도 — 켜기를 붙잡지 않는다. 생성 중 키가 거절되면 바로 '거절됨'
키 없는 모델 메뉴에서 잠김(회색 + "키 필요"), 생성도 요청을 내보내기 전에 "OO 키가 없어요 — 왼쪽 위 '내 키' 에서 넣어 주세요"
팀·프로젝트 없음: _billing_usable True · _billing_gate 통과 · /api/billing/* 404 · 탭 툴팁·탭 메뉴·Status 칸·새 탭 어디에도 안 나온다
에이전트    /api/generate 에 pid·batch_id·check_only → not_in_personal(403). /api/projects features [] · agent_pid false
창 토큰     HTML 에 없다. launcher 가 모든 창을 app.window_url(path) = 주소 + #nbt=<토큰> 으로 연다 → static/nb_token.js 가 조각 → 메모리 + 세션 쿠키 nbt
            (SameSite=Strict) 로 옮기고 주소에서 지운다. 개인판 서버는 GET 포함 모든 /api/* 에 토큰(헤더·쿠키)을 요구 —
            예외는 /api/version 과 /api/back-to-main(두 번째 실행이 본창을 부르는 길) 둘. 회사판은 예전 그대로(메타에 토큰, GET 열림)
업데이트    productionkhu-tech/freewill-nanobanana-personal (README · VERSION · 릴리스만, 소스 없음 — VERSION 은 api.github.com 이 403 일 때 raw 폴백이 읽는다, 릴리스마다 올릴 것). 자산 NanoBanana-Personal.exe + .sha256.
            받는 고정 링크 …/freewill-nanobanana-personal/releases/latest/download/NanoBanana-Personal.exe
같이 켜기   포트·잠금·창·데이터 따로. 두 번째 실행은 edition.is_own_main_title 로 자기 본창만 찾는다. _MEI 청소는 규칙 31
아틀라스    (2026-12-09, 설계 docs/superpowers/specs/2026-12-09-nanobanana-personal-atlas-design.md · 계획 …/plans/2026-12-09-nanobanana-personal-atlas.md)
            '내 키' 맨 위 연결 방식: 회사별 직통 키 / 아틀라스 클라우드 키 하나. 금고 기록의 route("direct"|"atlas", 없으면 direct) + keys.atlas.
            토글은 앱 전체에 한 값, 쓰지 않는 쪽 줄은 흐리게(지우지 않음). 아틀라스 모드면 오른쪽 위 점은 Atlas 하나(_personal_dots["atlas"]) + 네 회사 점.
            우리 앱의 이미지 모델만 보낸다(atlas.MODELS 연결표, 레퍼런스 있으면 /edit). 열림·닫힘·받는 값은 키 없는 공개 목록
            GET api.atlascloud.ai/api/v1/models + 모델별 schema JSON 에서(켤 때·토글·30분마다·보내기 직전 10분 넘었으면, 사본 atlas_catalog.json).
            잠금 문구: 아틀라스 키 필요 · 아틀라스에 아직 없음(나노바나나 3) · 아틀라스 목록을 받지 못했어요 · 아틀라스 형식이 바뀌어 업데이트가 필요해요 · 아틀라스에서 지금 쓸 수 없어요
            보이는 값 = 보내는 값: getModelSpec(model, res) 이 아틀라스 모드에서 직통 스펙 ∩ 아틀라스 목록(비율 메뉴는 고른 해상도의 것, 레퍼런스면 편집 목록,
            Custom·GIF 없음). 없는 값은 가장 가까운 값으로 보이고 원래 값은 탭의 route_want 에 기억 → 직통·다른 해상도에서 되돌아옴(토스트로 알림).
            서버는 atlas.translate → check(스키마 대조)로 다시 막는다 — 다른 값으로 바꿔 보내지 않고 "아틀라스가 이 값을 받지 않아요: …" 로 거절, 큐에 안 들어간다.
            다시 보내기: 429·503·보내기 전 끊김만, 접수 뒤 failed/timeout(환불됨)도 다시. 500·502·504·응답 전 끊김은 '값이 나갔을 수 있음'으로 끝(중복 청구 방지).
            enable_sync_mode 안 씀. Stop 은 묻기만 멈춘다(아틀라스엔 취소가 없다). 갤러리 기록 route·atlas_model·atlas_id·atlas_size, 배지 [A]
            (12/09 검토 뒤) 창의 요청은 목록을 기다리지 않는다 — 가진 목록으로 답하고 묵은 목록은 뒤에서 받는다(_atlas_catalog(block=False);
            느린 목록 때문에 두 번 눌러 배치가 둘 생겼다). 작업 직전 대조만 block=True. 실패하면 60초 쉰다.
            아틀라스 모드의 providers 는 ["atlas"](구글 키 없이 나노바나나). Quality 도 route_want 로 맞춘다("*" = 고른 적 없음),
            서버도 고른 적 없는 시작값을 fit_start_quality 로 같은 규칙으로. 레퍼런스는 data: 주소로 보내고, 400 이면(접수 안 됨·돈 0)
            uploadMedia(multipart `file` → `url`)로 올려 주소로 한 번 더 — 나노바나나 Pro 문서는 `images` 를 URL 로만 적었다.
            금고를 못 연(unreadable) 동안 연결 방식 전환은 거절(키가 덮였다). 레퍼런스 장수는 큐 전에 대조
```
- 아틀라스 시험(run_all 안): t_atlas_catalog · t_atlas_translate · t_atlas_client · t_atlas_app · t_atlas_generate · t_atlas_ui(node 로 app.js) —
  가짜 아틀라스는 tests/personal/fixtures/atlas(12/09 실제 목록·스키마). 실제 키 시험(돈 듦)은 사용자 승인 뒤에만(계획 Task 8)
- 시험: `tests/personal/run_all.py`(소스·격리·돈 0) · `exe_personal.py`(개인판 EXE 혼자, UI Automation 으로 본창·뷰어·미니창 글자 확인) ·
  `exe_both.py`(두 EXE + 시험용 시댄스 미니창 기록, 5656 이 비어야 한다). EXE 시험은 진짜 앱이 떠 있으면 멈추고, 끌 땐 시험 폴더 경로로만
- 포트 35657 인 이유: 이 개발 PC 는 윈도우 동적 포트 범위가 1024~15000 이라 Hyper-V/WSL 이 켤 때 100개씩 예약하는데 처음 고른 5657 이 그 안에 들었다(WinError 10013).
  35657 은 기본 범위(49152~)에도 이 PC 범위에도 없다. 회사판 5656 도 같은 이유로 막힐 수 있다(§7)
- 맥: 개인판 없음(윈도우만)

### 프론트 ↔ 서버
- 상태는 `AppState` 싱글톤 하나에 전부 (설정·갤러리·ref 슬롯·큐·로그·이벤트)
- 통신은 **폴링**: `/api/status` 500ms, `/api/events` 800ms, `/api/logs` 2s (pagehide에서 clearInterval)
- **이벤트 큐는 pop 방식** — 소비자는 메인 창 하나뿐. 진단 목적으로도 외부에서 `/api/events`를
  폴링하면 **앱 화면의 팝업을 가로챈다.** 로그로 볼 것
- CSRF: GET 제외 모든 `/api/*` 에 `X-NB-Token` 필수 (HTML 메타에 주입, `api()` 헬퍼가 자동 첨부)
- 모든 `/api/*` 응답 no-store (WebView2 캐시 회피). `/api/*` 오류는 항상 JSON
  (404/405는 실제 상태코드로, 나머지는 500+트레이스)

### 생성 파이프라인 (큐)
```
Generate 클릭 → 프론트가 멘션 동기화 + 설정 저장 → POST /api/generate

/api/generate:
  1. 모델별 클라이언트 확인, compose_prompt() (fixed + sections)
  2. 락 밖에서 스냅샷: ref 이미지를 PNG bytes로(빈 슬롯은 None), 모델별 img_cfg 계산
  3. pending_jobs_lock 임계구역:
     - cancel_flag 중이면 거부 / 용량(100) 재확인
     - 새 배치면 카운터 리셋 + is_generating=True 선점, 아니면 기존 배치에 append
     - job N개 생성 — prompt·model·img_cfg·ref_payloads·output_dir·naming 전부 **스냅샷**
       (생성 중 사용자가 설정을 바꿔도 진행 중 job은 영향 없음)
  4. 새 배치면 gen_worker 스레드 1개 기동

gen_worker:
  - ThreadPoolExecutor(max_workers=100) 수동 관리 (with 블록 금지 → Stop 즉시 반응)
  - 완료건마다: 파일명 생성(락) → PNG 저장(메타데이터) → 갤러리 추가 → image_done 이벤트
  - 루프마다 _maybe_autosave() (15초 스로틀)
  - 종료 3분기: cancel이면 pending 폐기 / 레이스로 남은 pending 있으면 워커 재스폰 / 아니면 done

각 워커 generate_one_image:
  - 모델별 분기 → RateLimiter.acquire (Gemini 7.5s=8RPM, OpenAI 1.5s, Seedream 0.3s)
  - 재시도 최대 5회 (백오프 10→120s + 지터), Gemini는 vertex↔studio 폴백 + 무이미지 원인 로깅
```

### 레퍼런스 슬롯 모델
- `ref_images/ref_path_list/ref_pinned` 병렬 리스트, **인덱스 = 슬롯 번호**
- 삭제하면 `None` 구멍이 남고 **재번호 매김 없음** — 프롬프트의 `[Image N]`이 앵커
- 슬롯이 비면 프론트가 `[Image N]` → `@imageN`(회색 텍스트)으로 형태만 전환, 채우면 복원
- 호버 확대는 `/api/refs/preview/<idx>` — **메모리의 PIL 사본에서 서빙**하므로 출처(클립보드/갤러리/
  업로드/외부파일) 무관하고 원본 파일이 사라져도 동작

### 자동 업데이트 (v2026-07-3002 현행)
```
1) 부팅 체크 (launcher._bg_update_check)
   Releases API(1순위) → raw VERSION(폴백) 으로 최신 태그 조회
   업데이트 있으면 시도 예산 확인 후 update_status 이벤트 push (auto 플래그 포함)

2) 프론트 (app.js)
   auto=true 이고 생성 중이 아니면 → 오버레이 띄우고 즉시 POST /api/apply-update (클릭 불필요)
   auto=false (예산 소진) 이거나 생성 중이면 → 기존 확인 다이얼로그

3) 설치 (app.py /api/apply-update → updater)
   자산 URL 확보(API 403이면 조립 URL+사이드카 폴백) → 다운로드(진행률 이벤트) → sha256 검증
   (2026-12-29~ sha256 값을 3번 물어도 못 받으면 내려받지도 않고 다음 실행으로 미룬다 — 시도 예산은 돌려준다)
   → NanoBanana.new.exe 를 `--updater <old_path>` 로 스폰 → os._exit(0)

4) 스왑 (launcher._run_as_updater)
   write-probe로 부모 종료 대기 → copy2 → os.replace(20회 retry, 5회차 taskkill) → 재실행
```

**시도 예산 (무한 재시작 방지)**: `~/.nanobanana/auto_update_state.json` 에 대상 버전별 시도 횟수.
`AUTO_UPDATE_MAX_ATTEMPTS`(2) 초과 시 자동 중단하고 수동 다이얼로그로 폴백. 목표 버전 도달 시 상태 삭제.
**자산 미업로드(404)는 잘못이 아니므로 예산을 환불**하고 "새 버전을 준비 중" 안내만 표시 (§4 참조).

---

## 3. 개발 규칙 — 절대 금지

1. **부팅 업데이트 체크 스레드를 끄지 말 것.** v2026-06-1201에서 주석 처리된 채 6주간 배포돼
   전 사용자가 업데이트 팝업을 못 봤다. 재발 시 사용자는 영원히 구버전에 갇힌다
2. **`setup_env.bat` / `*api key.bat` / `keys.env` / `*-key.json` / `service_account*.json` 커밋 금지.**
   `.gitignore`에 있지만 `git add .` 금지 — **변경 파일을 이름으로만 add**
3. **PyInstaller 캐시 재사용 금지.** 매 빌드 전 `build/` `dist/` 폴더를 지울 것 (`--clean` 만으로 부족)
4. **`os.execv()` / 데몬 스레드에서 `sys.exit(0)` 로 재시작 금지.** 후자는 스레드만 죽고 프로세스가
   살아남아 파일 핸들을 잡아 스왑이 실패한다. 업데이트 경로는 무조건 `os._exit(0)`
5. **swap.bat 부활 금지.** cp949·`_MEIPASS2` 상속·창 노출 등 버그의 온상이었다. `--updater` 서브커맨드로 통일
6. **Win32 MessageBox를 업데이트 플로우에 쓰지 말 것.** frozen windowed EXE에서 안 뜨는 경우가 있다.
   업데이트 UI는 **프론트 DOM만**
7. **업데이트 체크에 raw.githubusercontent 단독 사용 금지.** CDN이 수 분간 스테일. Releases API가 1순위
8. **`os.replace` 락 probe를 rename으로 하지 말 것.** Windows는 running EXE의 rename을 허용해
   거짓 성공한다. 반드시 `open(path, "ab")` write-probe
9. **병렬 워커 공유 상태는 반드시 락.** `file_counter_lock`, `ref_lock`, `gallery_lock`,
   `pending_jobs_lock`, `log_lock`, `progress_lock`
10. **`send_file(user_path)` 금지.** `_is_path_allowed(fp)` allowlist 통과 후에만
11. **실행 문자열(print/로그)에 non-ASCII 금지.** 한국어 Windows 콘솔이 cp949라 크래시한다. 주석은 OK
12. **`Image.convert("RGB")` 를 ref/생성 이미지에 직접 쓰지 말 것.** PNG 투명 픽셀이 검게 된다.
    `_to_display_image()`(알파 보존) 또는 `_to_rgb_flatten()`(JPEG/BMP 전용)
13. **자식 프로세스에 `_MEIPASS*` 환경변수 상속 주의.** onefile EXE 자식이 옛 _MEI를 재사용하려다
    "Failed to load Python DLL"로 죽는다. `env=`에서 `_MEI*` 제거
14. **`.meta.json` 사이드카 부활 금지.** 읽는 코드가 없었고 고아만 쌓였다. `_maybe_autosave()`가 대체
15. **이론만 믿고 배포 종료 금지.** 업데이트 관련 변경은 **실제 구버전 EXE로 E2E 검증**이 의무.
    v1733~v1738은 이 검증 없이 릴리스해 매번 실패했다
16. **"생성 중" 판단에 `state.is_generating` 단독 사용 금지.** 그건 *보이는 탭* 하나뿐이다.
    프로세스를 죽이거나 작업을 잃는 경로(자동 업데이트·종료)는 반드시 `any_project_generating()`.
    v2026-08-0501까지 백그라운드 탭 배치가 자동 업데이트에 통째로 날아갔다
17. **테스트 스크립트로 app.py를 import 할 땐 `NANOBANANA_DATA_DIR` + 임시 프로젝트 폴더 필수.**
    안 하면 `_save_session()`이 사용자의 실제 `~/.nanobanana/session.json`을 덮어써
    다음 실행 때 열려 있던 탭이 전부 바뀐다 (2026-08-07 실제로 발생).
    이 변수가 걸리면 사용량 업로드·평문 정리·**승인 요청**이 꺼진다. 다시 켜는 건 각각 `NANOBANANA_USAGE_UPLOAD=1`·
    `NANOBANANA_SCRUB=1`·`NANOBANANA_ENROLL=1`. 승인 요청은 2026-11-06 부터다(`nb_gateway.enroll_blocked`) — 그 전 빌드에선 격리 시험의 `init_app` 한 번마다
    실제 게이트웨이로 `/enroll/request` 가 나갔다(11/5 커넥터 시험에서 10건, 발급 0건, 1시간 뒤 만료). 그래도 시험에선 `A._init_keys = lambda: None` 을 먼저 걸 것
18. **UI 목록을 `innerHTML = ""`로 통째로 다시 그리지 말 것.** 갤러리·탭 스트립은 이미지가
    완성될 때마다 갱신되므로 전체 재생성은 화면 깜빡임 + 썸네일 재요청 + 드래그 취소를 부른다.
    키(파일경로 / pid) 기반으로 DOM을 재사용할 것
19. **app.py에서 `import launcher` 금지.** launcher는 frozen 진입 모듈이라 재import 시 모듈 레벨
    부작용이 재실행된다. 공유가 필요하면 `updater.py`에 둘 것
20. **프로바이더 키를 환경변수·평문 파일에 쓰지 말 것 (setx 금지).** 2026-10 까지 키 4종이 70대의 환경변수에
    평문으로 있어 `echo` 한 줄이면 보였고, 그 PC 에서 켜는 모든 프로그램이 물려받았다. 키는 게이트웨이에서 받아
    메모리에만, 디스크엔 `nb_gateway.vault_put`(DPAPI/키체인)으로만
21. **launcher 에 "키 없으면 시작 안 함" 검사를 넣지 말 것.** 창이 뜨기 전(=업데이트 체크 전)에 멈추면 그 PC 는
    스스로 빠져나올 길이 없다. 키가 없으면 앱이 승인 번호를 띄우는 게 정답
22. **`NANOBANANA_STUDIO_KEY=managed-by-gateway` 표시를 지우지 말 것.** 옛 버전 launcher 가 이걸 보고 시작한다
    (§2.1). 평문 정리 코드는 이 값을 키로 오인하지 않는다(`is_placeholder`)
23. **평문 정리(`scrub_plaintext`)는 게이트웨이에서 "새로 받은" 키로만, "우리 것"으로 증명된 것만.** 금고 사본이나
    옛 환경변수로 판단해 지우면, 게이트웨이가 못 주는 키를 지워 PC 를 오프라인으로 만든다. 테스트는
    `_env_key`/`_home` 인자로 가짜 레지스트리 키·임시 홈을 쓸 것 — 실제 환경변수를 지운 적은 없지만 지울 수 있는 코드다
24. **pid 가 온 요청을 화면 탭으로 폴백하지 말 것, 에이전트 경로에서 탭 입력칸(state)에 쓰지 말 것.** 폴백하면 사람이
    보고 있는 탭에 생성·저장이 새어 들어간다(닫힌 탭의 늦은 저장이 화면 탭 프롬프트를 덮던 경로도 같은 원인).
    pid 가 오면 읽기(`_tab_for_read`)·쓰기 모두 `_project_strict` → 없으면 404. 예외는 뷰어용 `/api/gallery`(strict 없이) 하나
25. **탭을 `shared.projects` 에서 뺄 땐 `_retire_tab`(생성 중이면 거절) 또는 그 탭의 `pending_jobs_lock` 안에서 `closed = True`.**
    에이전트 요청은 탭을 확인한 뒤 레퍼런스를 읽느라 수 초~30초 걸리고, 그 사이 닫힌 탭에 생성이 들어가면 보이지도
    멈출 수도 없는(Stop → `no_such_tab`) 탭에서 값이 나간다(v2026-11-1201 까지, 4/4 재현). `_enqueue_batch` 가 같은 잠금 안에서
    `closed` 를 보고 `no_such_tab`(404)으로 돌려보낸다 — 이때 호출자 id 는 안 쓴 것. 잠금 순서는 projects_lock → pending_jobs_lock 하나뿐
26. **창을 새로 만들면 본창이 닫힐 때 같이 닫을 것. 그리고 본창을 숨기는 길엔 반드시 돌아오는 길을 둘 것** — 미니창이 본창을 숨기므로
    미니창을 숨기는 모든 길(×·Alt+F4·↗·줄)은 본창을 먼저 띄운다(`back_to_main`). 트레이가 없어 창이 하나도 없으면 앱으로 돌아올 수 없다. pywebview 는 창이 **전부** 닫혀야 앱을 끝낸다(`BrowserView.instances` 가 빌 때).
    숨긴 미니창 하나가 남으면 본창을 닫아도 프로세스가 화면 없이 계속 돈다. launcher 의 `_window.events.closed += mini_window.close()` 를 지우지 말 것.
    미니창은 본창이 뜬 뒤 만들므로(1901~) `start()` 는 본창이 이미 닫히는 중이면 만들지 않고, 만드는 사이 닫혔으면 스스로 닫는다(`CLOSING`). 새 창도 같은 방식으로 —
    `webview.start()` 전에 둘째 창을 만들지 말 것(pywebview 의 10초 제한)
    미니창 제목("NanoBanana mini")은 두 번째 실행이 본창을 찾을 때 빼고 찾는다(항상 위라 먼저 잡힌다)
27. **밖에서 온 글자 칸을 `str()` 로 글자로 만들지 말 것 — `_text_problem` 으로 글자인지 보고 아니면 거절.** 객체가 오면 `str()` 은 그 객체 전체(PowerShell 이면 형식 정보 수십만~수천만 자)를 만든다.
    그게 프롬프트로 모델에 가고(돈) 그림마다 세 번 저장돼 프로젝트 파일이 GB 가 된다(2026-11-18, §2.2·§7). 숫자 칸은 `_safe_int`, 고르는 칸은 `allowed` 목록처럼 칸마다 맞는 검사를 쓸 것
28. **판마다 다른 건 `edition.py` 상수에만, 분기는 `edition.PERSONAL` 하나로 — 회사판 동작은 그대로.** 코드에 "NanoBanana"·5656·`.nanobanana` 를 새로 박지 말 것.
    frozen 에서 판을 환경변수로 바꾸게 하지 말 것(회사 PC 에서 누가 켜면 회사 것과 섞인다)
    **새 모델·새 설정은 두 판에 같이 넣고 같이 배포한다**(사용자 2026-12-25 "개인판도 회사판이랑 할 수 있는 건 같아야하지 항상"). 12/25 에 새 회사 넷을 회사판에만 넣었다가 고쳤다.
    새 회사를 붙이면 `personal_keys.PROVIDERS`·'내 키' 줄(`_MYKEY_ROWS`)·무료 키 확인·점까지 한 벌이고, `tests/personal/t_vendor_models.py` 가 두 판의 모델 목록이 같은지 본다
29. **개인판은 회사 것(게이트웨이 전부 · 환경변수 키 · `~/.nanobanana` · Vertex)을 읽지도 부르지도 않는다.** 사용자 결정 2026-11-23 "회사랑 아무 관련 없다" —
    회사 키 막기도 이 이유로 뺐다. 다시 넣지 말 것. `t_personal_app.py` 가 게이트웨이 요청 0 · nb_gateway 호출은 vault_get/put 만인지 본다
30. **개인판 창 토큰을 HTML·로그·주소(조각 말고)에 두지 말 것, 새 창은 `_window_url` 로만 열 것, 토큰 없는 길을 늘리지 말 것**(지금 `/api/version`·`/api/back-to-main` 둘).
    토큰이 없으면 MCP·다른 프로그램·웹 페이지가 개인 키로 생성할 수 있다
31. **`_MEI` 청소는 쓰는 중인 폴더를 건드리지 않는다** — 먼저 `<이름>.nbdel` 로 바꿔 보고(쓰는 중이면 윈도우가 거절) 바뀐 것만 지운다(`_sweep_stale_mei`).
    예전처럼 `rmtree(ignore_errors=True)` 로 바로 지우면 잠긴 DLL 만 남고 templates/static 이 지워져, 같이 켠 다른 판(또는 다른 버전)의 뷰어·미니창이 빈 화면이 된다
32. **웹 페이지가 뒤에 있는 요청은 받지 않는다**(`_from_elsewhere`, 두 판): Host 가 127.0.0.1·localhost·[::1] 이 아니면 403, `/api/*` 에 `Sec-Fetch-Site: cross-site` 면 403.
    서버가 127.0.0.1 에만 열려 있어도 웹 사이트는 자기 이름을 127.0.0.1 로 돌려 이 PC 의 앱에 닿을 수 있다. 같은 PC 의 다른 포트(시댄스·커넥터 검수 화면)와 브라우저가 아닌 프로그램은 그대로 통과한다
33. **프로젝트 파일·웹에서 끌어온 것·주소로 온 경로는 `_net.exists()`·`_net.is_outside()` 를 먼저 거친다**(`netpath.py`). `\\서버\…` 는 있는지 보기만 해도 윈도우가 그 서버에 접속해
    로그인 정보를 내민다. `os.path.exists`·`realpath`·`Image.open` 을 이런 경로에 바로 쓰지 말 것. 사용자가 직접 고른 경로(파일 창·탐색기 복사)는 `_net.trust()` 로 기억한다
    (`net_hosts.json`). NAS·사설 주소·연결한 드라이브(RaiDrive 포함)는 처음부터 된다. 프로젝트 파일 속 바깥 경로는 버리지 말고 `_aside` 에 따로 두었다가 저장 때 되돌려 쓴다 — 버리면 다음 저장에서 카드가 사라진다
34. **키를 실어 보내는 요청은 넘겨주기(redirect)를 따라가지 않고, 결과 파일은 https 의 바깥 주소에서만 받는다**(`vendors._open_keyed`·`open_result`, `nb_gateway._open`).
    `r.read(크기)` 는 받다가 끊겨도 조용히 앞부분만 준다 — `r.length` 가 남았는지 보고 다시 받을 것(값이 나간 그림을 잃는다)

---

## 4. 배포 — 업데이트를 절대 놓치지 않는 업로드 방법

> 전체 절차·스크립트는 `.claude/skills/나노바나나api배포/SKILL.md`. 여기엔 **원리와 필수 규칙**만.

### 4.1 순서
```
VERSION bump(오늘 날짜) → 문법 체크 → src 동기화 → build/dist 삭제 → 클린 빌드 → sha256
→ 시크릿 스캔 → 이름 지정 add → commit -F 파일 → push → tag → push
→ ★ draft 릴리스 생성 → 자산 2종 업로드 → draft:false 로 공개
→ E2E 검증 → 로컬 재기동 → 인수인계 기록
```

### 4.2 ★ 왜 draft로 올려야 하는가 (2026-07-30 실제 사고)
GitHub은 릴리스를 만드는 **즉시** `/releases/latest`에 새 태그를 노출하는데,
36MB EXE 업로드에는 **4~5초**가 걸린다(전 릴리스 실측). 그 사이에 업데이트를 시도한 앱은
아직 없는 파일을 받으려다 **HTTP 404**를 맞는다. 자동 업데이트가 켜진 지금은 그 창에 걸린
사용자에게 "업데이트 실패"로 보이고, 자동설치 시도 예산까지 잘못 소모된다.

**draft로 만들면 자산이 다 붙기 전엔 누구에게도 안 보이므로 무방비 창이 0초가 된다.**
```
1) POST /releases  {"draft": true, ...}      → latest 는 아직 이전 버전
2) 자산 업로드: NanoBanana.exe + NanoBanana.exe.sha256
3) PATCH /releases/<id>  {"draft": false}    → 이 순간부터 노출 (자산은 이미 준비됨)
```
클라이언트 쪽 안전망도 있다: 자산 404는 `UpdateNotReady`로 구분해 조용히 넘어가고
시도 예산을 환불한다. 하지만 **절차로 막는 게 먼저**다.

### 4.3 자산 2종은 필수
- `NanoBanana.exe`
- `NanoBanana.exe.sha256` (내용: `<hex>  NanoBanana.exe`)
  api.github.com이 403(무인증 IP당 60회/h — 공유망에서 잘 터짐)일 때 업데이터가 조립 URL로
  폴백하는데, 그때 해시를 이 사이드카에서 읽는다. **빼먹으면 무결성 검증이 사라진다**
- 릴리스 body에도 `sha256: <hex>` 한 줄 포함 (프론트가 자동 필터링해 사용자에겐 안 보임)

### 4.4 한국어 릴리스 노트
- **반드시 Python urllib으로 JSON 바이트 POST.** bash/PS 인라인 curl은 cp949로 깨진다
- 톤: 평문 한국어 2~5줄, "뭐가 좋아졌는지"만. 마크다운·백틱·개발 용어 금지
  (`sha256:` 줄만 예외 — 프론트가 필터)
- 기술 상세는 **커밋 메시지**에 (개발자용)

### 4.5 E2E 검증 (업데이트 경로 변경 시 의무)
- **사전조건**: `Get-Process NanoBanana` 0건 + 포트 5656 미점유.
  안 지키면 새로 띄운 테스트 바이너리가 포트 폴백으로 조용히 종료되고
  **남의 앱을 측정**해 가짜 결과가 나온다 (2026-07-30 실제로 당함)
- **판정은 버전 문자열이 아니라 측정 대상 파일의 sha256 우선**
- 핸즈프리 확인: 구버전 EXE를 켜고 **아무 조작 없이** 새 버전이 되는지

---

### 4.6 개인판 릴리스 (회사판과 같은 VERSION 으로 같이)
- 빌드: `NanoBananaPersonal.spec` → `dist\NanoBanana-Personal.exe`. 회사 EXE 엔 `EDITION` 이 없어야 한다(`PyInstaller.archive.readers.CArchiveReader` 로 목록 확인)
- 시험: `tests/personal/run_all.py` → `exe_personal.py` → (5656 이 비면) `exe_both.py`
- 저장소 `productionkhu-tech/freewill-nanobanana-personal` 에 태그(그 저장소의 커밋, 소스 커밋 아님) → **draft** → `NanoBanana-Personal.exe` + `NanoBanana-Personal.exe.sha256` → 공개. 노트는 §4.4 그대로
- E2E: 같은 소스를 옛 VERSION 으로 찍은 개인판 EXE 를 격리 홈에서 켜고 손대지 않고 새 버전이 되는지 + sha256. 고정 링크가 200 이고 sha256 같은지
- 절차 전문은 배포 스킬

## 5. Git 관리

- 저장소: https://github.com/productionkhu-tech/freewill-nanobanana — 브랜치 `main` 단일
- **`git add .` 금지.** 변경 파일을 이름으로 나열
- 커밋 전 시크릿 스캔:
  ```powershell
  git diff --cached | Select-String -Pattern "AIzaSy|sk-|ark-|papi\.|BEGIN PRIVATE KEY"
  ```
  (이 패턴 문자열 자체가 문서에 있으면 오탐 — 실제 **키 값**이 있는지로 판단)
- **커밋 메시지는 `git commit -F <파일>`.** PS 5.1에서 따옴표/한글 인라인은 깨진다.
  메시지 파일은 UTF-8(no BOM)로 작성
- 태그: `git tag -a vYYYY-MM-DDNN -m vYYYY-MM-DDNN` → `git push origin <tag>`
- **이미 공개된 태그/릴리스는 지우지 말 것.** 그 버전을 받은 사용자의 업데이터가 자산을 못 찾는다
- 버전 비교는 숫자 튜플(`_version_tuple`)이라 `(2026,7,3001) > (2026,7,2303)`.
  날짜를 잘못 찍어도 다음에 바로잡으면 정상 인식된다 (문자열 비교 금지)

---

## 6. 관리 (키 · 맥 · 문서)

### 6.1 프로바이더/키
| 프로바이더 | 모델 | 게이트웨이 시크릿 (v2026-10-0801~) | 옛 환경변수 (정리 대상) |
|---|---|---|---|
| Google Vertex | gemini-3-pro-image 등 | `VERTEX_SA` (서비스계정 JSON → 앱엔 1시간 토큰만) | `GOOGLE_APPLICATION_CREDENTIALS` + `NANOBANANA_PROJECT_ID` |
| Google AI Studio | 동일 모델군 | `STUDIO_KEY` | `NANOBANANA_STUDIO_KEY` |
| OpenAI | gpt-image-2 · gpt-image-2.5-sunburst / -flare · gpt-image-2.6-sunburst / -flare | `OPENAI_KEY` | `OPENAI_API_KEY` |
| BytePlus | seedream-5-5(4K) / 5-0-pro / 5-0-flash / 4-5 | `ARK_KEY` | `ARK_API_KEY` |
| Black Forest Labs | flux-3.1-image | `BFL_KEY` | 없음 |
| Recraft | recraftv4_1 / _pro / _vector / _pro_vector | `RECRAFT_KEY` | 없음 |
| Ideogram | ideogram-4-6 | `IDEOGRAM_KEY` | 없음 |
| Meta | muse-image-2.0 | `META_KEY` | 없음 |

- **키 교체(로테이션)**: 콘솔에서 새 키 발급 → `printf '%s' "$NEW" | env -u CLOUDFLARE_API_TOKEN npx wrangler secret put STUDIO_KEY`
  (값이 화면·히스토리에 남지 않게 stdin 으로. 클라우드플레어 대시보드 "변수 및 비밀" 에서 바꿔도 같다) →
  **모델별로 한 장씩 생성해 확인** → 옛 키 폐기. 켜져 있는 앱은 다음 "키 무효" 응답 때, 나머지는 다음 실행 때 따라온다.
  `RETIRED_KEY_HASHES` 에는 PC 에 평문으로 갔던 키가 전부 들어 있다(2026-10-08). 그 뒤 발급한 키는 PC 에 평문으로 간 적이
  없으니 해시를 더할 필요 없다 — 다만 평문으로 나간 적 있는 키를 새로 알게 되면 그 해시는 더할 것(정리가 알아보게)
- 옛 티켓 등록 창구는 **2026-10-08 닫음**(`ENROLL_OPEN="0"`, wrangler.toml — 커밋 안 되는 파일이라 배포 PC 에서
  확인할 것. "1" 로 다시 배포하면 옛 OpenAI 키만으로 승인 없이 등록되는 길이 다시 열린다). 새 PC·출입증 없는 PC 는 번호 승인
- 남은 숙제(2026-10-08 기준): 키 4종 교체 → 업체별 사용 한도. `TICKET_HASHES` 는 지우지 말 것 — 등록엔 안 쓰지만
  옛 OpenAI 평문 사본을 알아보는 `known_hashes` 에 들어간다

- Gemini는 10 RPM → 앱이 8 RPM으로 스로틀. **결제 미연결 시 Studio 429(limit:0) + Vertex 403(BILLING_DISABLED)**
- **GPT Image 2.5 (2026-09-08)**: sunburst(편집 정밀도) / flare(빠른 생성). 크기 규칙은 gpt-image-2와
  자릿수까지 동일해 `_gpt2_*` 헬퍼를 그대로 공유한다. 다른 건 화질 사다리뿐 — `xhigh`, `max` 추가.
  화질 목록은 `openai_qualities()`(서버) + `MODEL_SPECS[].qualities`(프론트) 두 곳이 원본이고,
  `openai_clamp_quality()`가 모델이 모르는 값을 `high`로 눌러 400을 막는다.
  **조직 인증 필수** — 미인증이면 403 `organization must be verified`
  (https://platform.openai.com/settings/organization/general → Verify Organization, 반영까지 최대 15분).
  xhigh/max는 이미지당 토큰이 늘어 비용이 커진다(단가는 gpt-image-2와 동일). 앱은 2.5/2.6 을 `max` 로 시작한다
  (`MODEL_SPECS[].defaultQuality`), 서버가 값을 못 알아볼 때의 폴백만 `high`
- **GPT Image 2.6 (앱 반영 2026-11-05)**: sunburst(세밀한 작업) / flare(빠른 반복). 크기 규칙·화질 사다리·투명 배경·
  레퍼런스 16장·파일 50MB·토큰 단가는 2.5 와 같다. `_gpt2_*` 공유, 2.5·2.6 공통 분기는 `GPT_LADDER_MODEL_IDS`, 파일 접두어 `GP26`.
  **`complexity`(low/medium/high, 기본 high, 추가 요금 없음)는 2.6 전용 — 2.5·gpt-image-2 에 보내면 400.** 그래서
  `openai_complexities()` 가 빈 목록인 모델엔 img_cfg 에 키 자체가 없다. SDK 에 인자가 없어 `extra_body` 로 보낸다.
  **토큰이 2.5 와 다른 곳: low·medium.** 1024² low 823(2.5 는 196), medium 1,449(439). high 이상은 같다(1024² max 7,024).
  에러 메시지의 허용값 목록은 모델 공통이라 믿지 말 것(`none`·`xhigh` 를 나열하지만 2.6 은 400) — 실제로 보내 볼 것.
  응답·헤더에 모델 id 가 없어 어느 모델이 그렸는지는 보낸 본문으로만 확인된다. **앱에 안 넣은 것(API 는 동작, 2026-11-05 실측)**:
  `markup`(2.5·2.6, 그림 그리는 화면 필요), `safety_identifier`(선택)
- **GIF·SVG 출력 (2.6 전용, v2026-11-0502~, 전부 2026-11-05 실측)**: 형식 메뉴는 2.6 에만, 표는 `GIF_FRAME_SIZES` 하나(화면은 `/api/settings` 의
  `gif_limits` 로 받는다). 응답을 **PIL 없이 받은 그대로** `.gif`·`.svg` 로 저장한다(`result["raw"]`, PIL 은 GIF 를 첫 프레임으로 뭉개고 SVG 를 못 읽는다).
  오래된 모델엔 탭에 값이 남아 있어도 안 간다(`openai_formats`).
  **GIF**: `frame_count` 2~16. `frame_duration_ms` 는 20 아래만 400, 위는 70000 까지 통과(상한 못 찾음, 10ms 단위로 반올림). 앱은 프레임당 2초까지(`GIF_FRAME_MS_RANGE`, 슬라이드쇼를 막는 우리 선택)라
  최대 32초. 화면은 전체 길이(초)로 받아 프레임 수로 나눈다(`_gifMs`) — 프레임 수를 바꿔도 길이가 유지되고, 저장·전송은 그대로 ms. 요청한 프레임 수 = 파일의 프레임 수. 내부적으로 시트 한 장이라
  프레임 크기마다 상한이 다르다: 288²·384²·512×288·288×512·512² 는 16, 768² 는 12(13부터 3072² 시트가 한도 초과).
  **1024² 는 2장도 4096×2048 시트라 전부 400** — 힉스필드 메뉴엔 있지만 거기서도 실패·환불. 힉스필드의 64프레임은 실제로 16프레임만 나온다(같은 크레딧).
  레퍼런스(edit)·`background=transparent`(투명 픽셀 93%) 됨. 저화질 288² 2장 $0.011, 고화질 512² 9장 $0.076.
  **SVG**: `svg:{model:"gpt-5.5"}` 필수(`SVG_CONVERT_MODEL`, 화면엔 안 보임). 이미지를 그린 뒤 gpt-5.5 가 벡터로 옮겨 약 1분. **edit 는 `svg` 를 모른다 → 레퍼런스 불가**
  (`svg_no_refs`, 창에서도 거절 — 몰래 빼고 보내면 레퍼런스를 무시한 그림에 값을 치른다). 배경은 안 시켜도 투명으로 온다. 1024² 저·고화질 약 $0.15, max $0.37, 3840×2160 $0.23.
  화면: 갤러리는 GIF 첫 프레임·SVG 는 파일 자체 + 형식 배지, 뷰어는 `ImageDecoder` 로 재생(없는 브라우저는 첫 프레임). SVG 응답엔 `Content-Security-Policy: sandbox`
  (`<img>` 로는 스크립트가 안 돌지만 주소로 직접 열면 돈다). 레퍼런스·복사: GIF 는 첫 프레임, SVG 는 안내 후 거절
- **모델 메뉴의 별표** (v2026-11-0502~): 회사별 그룹 + 회사마다 최고 모델 하나 `SOTA_MODELS`(app.js, 지금 `gemini-nano-banana-3`·`gpt-image-2.6-sunburst`·`seedream-5-5-261028`·`flux-3.1-image`·`recraftv4_1_pro`·`ideogram-4-6`·`muse-image-2.0` — 시드림은 2026-11-10 에 5.0 Pro 에서 옮김. 구글은 2026-12-25 에 3 Pro 에서 나노바나나 3 으로 옮기고 메뉴 맨 위로 — 사용자 "3로 옮겨줘". 12/09 엔 "SOTA 는 아니고 3 Pro 아래" 였다).
  표시는 `★` + 강조색 하나(`--accent`), 화면에 "SOTA" 글자는 쓰지 않는다 — 회사별 색과 글자는 사용자가 빼라고 했다, 회사는 그룹 이름이 말한다. 판단으로 고른 값이다 — 구글은 사용자가 고른 나노바나나 3(구글 문서의 "premium choice" 는 3 Pro),
  2.1 은 "workhorse". 메뉴 순서는 `_MODEL_MENU_ORDER`(OpenAI·시드림은 최신·상위부터). **새 모델을 넣을 때 이 두 목록을 같이 볼 것**(+ 갤러리·미니창 이름표 `_MODEL_SHORT` — 빠지면 미니창엔 ID 에서 날짜를 뗀 이름이 나온다. 앱의 모델 표끼리 대조하는 시험: 스크래치 `t_models.py` A 부분) — `MODEL_SPECS[].refLimit`(커넥터가 보내기 전에 읽는다)도 `get_ref_limit` 과 같게 넣을 것
- **모델 설정의 "모델별 시작 화질" 스위치** (2026-11-05~): 켜짐(기본) = 모델을 바꾸면 그 모델의 시작 화질(`default_res`, 없으면 최고)·Quality 시작값. 꺼짐(`model_prefs.keep_panel=true`) = Ratio·Count 처럼 패널 값 유지 —
  해상도·Quality·Complexity 모두. 그 모델에 없는 값은 가장 가까운 값으로(`_nearestByRank`, 같은 거리면 높은 쪽: 1K 가 없으면 2K, 1.5K → 2K, 4K → 2K) 옮기고 토스트로 알린다. Quality 를 같이 묶은 건 해상도만 고정하면 모델을 바꿀 때마다 max 로 올라가 값이 새기 때문.
  사람이 고른 값은 `_panelWant` 에 따로 둔다 — 4K → 시드림 5.0(2K) → Pro 면 4K 로 돌아온다. `loadSettings`·모델 설정 저장·Reset Setup 때 비운다(재시작·탭 전환·Load 뒤엔 그 값부터). 다른 탭을 닫을 땐 안 비운다. 꺼 둔 동안에도 `default_res` 는 지우지 않는다(다시 켜면 그대로). prefs.json 이라 업데이트해도 유지. 표시 체크박스는 스위치와 무관.
  **숨은 Complexity 칸은 그 탭의 값을 든다**(`_holdHidden`). `saveSettings` 가 숨은 칸도 보내기 때문 — 안 그러면 다른 탭 값이 이 탭에 저장된다. **Quality 는 화면 칸이 아니라 `_qualityPick`(사람이 고른 값)만 저장한다** — 시작값으로 채운 걸 저장하면 고른 값이 되고, 모델에 없어 옮겨 보여 준 값을 저장하면 고른 값이 낮아진다(xhigh → gpt-image-2 의 high 로 굳음).
- **시작 Quality** (2026-11-05~): 모델 설정의 넷째 칸 `model_prefs.default_quality`, 비우면 그 모델의 맨 위(2.5·2.6 `max`, gpt-image-2 `high`). 규칙은 `openai_start_quality`(서버)·`preferredQuality`(화면) 두 곳이 같아야 한다. **`state.quality == ""` 는 "이 탭이 고른 적 없음"** 이다 — 예전 기본값 `high` 는 고른 high 와 구분이 안 됐다. 저장 파일에도 `""` 와 `quality_chosen` 으로 남는다. 이 칸이 없는 옛 파일은 GPT 모델이면 값을 믿고, 제미나이·시드림이면 고른 적 없음으로 읽는다(옛 기본값·다른 탭 값이 들어 있다). 제미나이·시드림 카드 Load 는 Quality 를 건드리지 않는다. `/api/settings` 는 `quality`(실제 쓸 값)와 `quality_chosen` 을 함께 준다. 스위치를 끄면 두 칸 다 쉰다: 고른 값이 먼저, 고른 적 없으면 맨 위(칸의 값은 지우지 않아 다시 켜면 돌아온다). **에이전트는 이 값도 탭 값도 안 본다**(§2.2). 제미나이·시드림엔 지어내지 않는다(`""` 그대로 기록)
- **비교에 GIF 는 못 넣는다**(2026-11-05~): 갤러리 "비교"·끌어다 놓기·외부 파일·`?cmp=` 모두 거절, 비교 중 휠·방향키는 GIF 를 건너뛴다(`_isGif`, `_nextNonGif`). 재생은 보통 미리보기에서
- **GPT 이미지 검열은 `moderation=low`** (`OPENAI_MODERATION`, v2026-09-2801~). 기본값 auto 는 호러 특수분장
  같은 창작물도 자주 막는다. 편집(레퍼런스)은 SDK 에 인자가 없어 `extra_body={"moderation": ...}` 로 보낸다
  (API 레퍼런스에도 있고 다섯 모델 × 생성/편집 실측). low 도 정책 위반은 막는다
- Reve는 2026-09 API 서비스 종료로 v2026-09-0101에서 완전 제거. `_RETIRED_MODEL_FALLBACK`이
  저장물의 reve-create를 기본 모델로 폴백 (개명 맵 `_MODEL_RENAMES`와 다름 — prefs 키는 건드리지 않음).
  과거 Reve 생성물의 갤러리 배지/라벨은 그대로 표시
- Seedream 5.0 Pro 커스텀 크기 상한은 `2048²×1.1025 = 4,624,220px` (그냥 2048²로 두면 통과할 크기가 잘림)
- **Seedream 5.0 Flash** (v2026-10-2201~): 앱 id `seedream-5-0-flash-260915`, **보내는 id 는 `dola-seedream-5-0-flash-260915`**
  (`_seedream_endpoint`. dola- 없이 보내면 404 NotFound — 2026-10-22 확인. Pro 도 앱 id 와 보내는 id 가 다르다).
  앱 id 는 `seedream-` 로 시작해야 한다 — 프론트가 그 접두어로 시드림 커스텀 크기 경로를 고른다.
  Pro 와 같은 크기표(`_SEEDREAM_5_SIZES`)·커스텀 상한·레퍼런스 10장·png. 장당 $0.018(해상도 무관), 레퍼런스 무료.
  **5.0 Pro / Flash 는 1K · 1.5K · 2K** — 1.5K 는 1K 와 같은 값(Pro 는 2.61M px 이하 $0.045 구간, 1.5K 는 전부 그 아래)인데
  화질이 낫다. 4.5 는 2K/4K 그대로. 프롬프트 최적화는 5.0 Pro/Flash 에 `optimize_prompt_options={"mode":"standard"}`
  를 **명시**해서 보낸다(기본값도 standard 지만 바뀌어도 흔들리지 않게. fast 는 Pro 만 되고 화질을 깎는다 — 안 씀).
  **끄는 값은 없다**(2026-11-17, 과금 없는 탐침 — 너무 작은 size 로 보내면 mode 검사가 크기보다 먼저 돈다): 5.5·Flash 는 `standard` 만, Pro 는 `standard, fast` 만 받고
  none·off·disabled·close·"" 는 400. 빼고 보내도 기본 standard. 4.5 는 크기 검사가 먼저라 이 방법으론 못 가른다(문서상 standard 만). 저장소의 `seedream 5-0 ... API` 문서는 Pro 가 fast 를 못 받는다고 하지만 실제로는 받는다
  실측(2026-10-22): Flash 1K 15초·1.5K 16:9 → 2048×1152 15초, Pro 1.5K 1:1 → 1536×1536 38초.
  BytePlus 는 모델마다 콘솔에서 "활성화"가 필요할 수 있다 — 새 모델은 일부러 틀린 size 로 한 번 보내 보면
  400(크기 오류)=쓸 수 있음 / 404=없음·권한 없음을 **과금 없이** 가를 수 있다
- **Seedream 5.5** (앱 반영 2026-11-10, 얼리 액세스 문서 2026-11-07 기준): 앱 id `seedream-5-5-261028`, **보내는 id `dola-seedream-5-5-261028`**, 메뉴 `seedream-5-5`(★).
  비율·레퍼런스 10장은 5.0 Pro 와 같다. **4K (v2026-11-2701~)**: 11/10 엔 API 가 `"4K"`·3840×2160·2880×1620 을 "image area must be at most 4624220 pixels" 로 거절했는데,
  **2026-11-27 다시 재 보니 5.5 만 921,600~8,294,400px**(3840×2160 = 2880² 이 끝, 2881×2880 거절. 5.0 Pro·Flash 는 그대로 4,624,220). 탐침은 생성 없이 — 깨진 레퍼런스를 넣으면 크기 검사가 먼저 돈다
  (`background`·`optimize_prompt_options` 는 크기보다 먼저 검사된다). **"4K"·"3K" 이름은 없다**("must be 'WIDTHxHEIGHT' or a supported size preset") → 4K 는 비율마다 정확한 픽셀로 보낸다:
  `_SEEDREAM_55_4K`(한도 아래 가장 큰 16의 배수 — 16:9 3840×2160, 1:1 2880², 4:3 3264×2448, 3:2 3504×2336, 21:9 4368×1872), `_SEEDREAM_PIXEL_LEVELS` 가 '이름 아닌 픽셀로 보낼 등급' 을 정한다.
  이때는 프롬프트에 비율 문장을 붙이지 않는다. 비율 '자동' + 4K 는 첫 레퍼런스의 원래 비율 그대로 한도까지 크게(4:5 사진 → 2576×3216, 독립 검토 11/27: 표의 가까운 비율로 자르면 4:5 가 3:4 가 됐다), 레퍼런스가 없으면 1:1 2880² — GPT 의 자동과 같은 방식. 직접 크기 상한도 8,294,400(`_SEEDREAM_CUSTOM`·`_SEEDREAM_CUSTOM_JS`).
  메뉴 1K/1.5K/2K/4K, 시작은 맨 위 4K(모델 설정의 시작 화질), 에이전트가 해상도를 비우면 4K. 공식 튜토리얼은 아직 1K/1.5K/2K 만 적고 'superseded 8,294,400' 이란 말도 돈다(ComfyUI PR) — 계정에 따라 다를 수 있다.
  **실제 4K 생성 확인**(사용자 승인 4장, 11/27, 직접 API): 16:9 3840×2160 · 1:1 2880² · 투명(86%) · 레퍼런스 — 모두 요청 크기 그대로, 22~38초, 출력 토큰 32,400(1K 는 4,096 — 장당 과금이라 값엔 무관). 사용자 결정: 4K($0.079) 를 기본으로 둔다(11/27)
  프롬프트 최적화는 `standard` 만(`fast` 는 400). **투명 배경**: `background` auto(기본)|transparent|opaque, 프롬프트만·레퍼런스 모두 된다(5.0 Pro 는 알파 PNG 1장 편집만이라 안 씀).
  앱은 GPT 의 "투명 배경" 칸(`openai_bg_transparent`, 이름은 그대로)을 같이 쓴다 — 켜면 `transparent`, 끄면 `auto` 를 **명시**해서 보낸다(모델이 프롬프트로 정한다).
  다른 시드림 모델엔 `background` 를 절대 안 보낸다(`SEEDREAM_ALPHA_MODEL_IDS`, 칸이 듣는 모델 전체는 `BG_TRANSPARENT_MODEL_IDS`). 응답의 `data[].background` 를 `background_returned` 로 남겨,
  모델이 돌려준 값이 있으면 그게 갤러리 체크무늬를 정한다(`auto` 가 투명으로 와도, 켰는데 불투명으로 와도). 실측(1K, 2026-11-10): 끔 → opaque, 켬 → 투명 픽셀 57%, 레퍼런스에서 오려 내기 → 87%.
  **단가 (BytePlus 5.5 문서 4.2, Lark `[External] Dola-Seedream-5.5`, 11/26 수정본 — 사용자가 11/27 링크로 줌)**: 출력 장당 ≤1536²×1.05²(2.61MP) **$0.020** · ≤2048²×1.05²(4.63MP) **$0.035** · ≤2880²(8.30MP, 4K) **$0.079**, 입력 이미지 장당 **$0.008**(해상도 무관). 레이어 분해 출력도 장당.
  D1 `prices` 의 `seedream-5-5-261028` 행: `mode='image'`·per_image $0.020 / `px_threshold` 2,601,124 초과 `per_image_hi` $0.035 / `px_threshold2` 4,624,220 초과 `per_image_hi2` $0.079 (세 번째 구간은 `gateway/prices3.sql`·`COST_USD` 2026-11-27 — 다른 모델은 0 이라 그대로)·레퍼런스 장당 $0.008·**첫 장 무료**(`in_free_count` 1)·`verified=1`.
  **청구로 확인된 것**(11/10): 1K 는 청구서의 low-res 줄로 장당 $0.020(ta-test 3장), 레퍼런스 1장이 $0 으로 청구 → 첫 장 무료(1건뿐이라 미확정).
  **아직 모르는 것**: 레퍼런스 첫 장 무료 — 문서는 '입력 $0.008' 만 적는다. 11/10 청구 1건이 $0 이라 무료로 두었다. 청구서로 틀리면 `in_free_count` 를 0 으로 '이 행 수정'(`effective_from` 2000-01-01 이라 지난 사용량도 다시 계산된다).
  **`mode='token'` 으로 바꾸지 말 것** — 5.5 응답엔 `output_tokens`(1K 에 4096)도 오고 `_extract_usage` 가 `out_tokens` 로 옮기므로, token 으로 두면 그 토큰에 값이 매겨진다. 워커가 자동으로 만든 행은 provider 가 앱 값(`seedream`)이라 `byteplus` 로 고쳤다.
  **앱에 안 넣은 것**: 레이어 분해(`layer_decomposition`, 이미지 1장 → 최대 100장 투명 레이어 + 글자 인식 `text_recognition`. 요청 1번에 파일 수십 장이라 작업·저장 구조를 따로 설계해야 하고, 분당 한도가 `max_images` 만큼 미리 차감된다.
  **과금은 레이어 한 장마다**(장당 $0.020~0.035, 요청 1번에 최대 100장) — 넣게 되면 사용량의 `images` 에 돌려받은 레이어 수를 넣을 것. 1 로 두면 99장이 공짜로 집계된다), `safety_identifier`(선택)
- **Nano Banana 2.1** = `gemini-nano-banana-2.1` (v2026-10-0701~). **ID 규칙이 바뀌었다** — 이름에 "gemini-3"도
  "3.1"도 없다. 그래서 모델 이름 글자로 기능을 가르면 조용히 틀어진다(예전 `"gemini-3" in model` 검사 때문에
  2K/4K 가 안 실릴 뻔했다). 해상도는 `_GEMINI_IMAGE_SIZES`, 확장 비율(1:4·8:1 등)은 `_GEMINI_EXT_ASPECT_MODELS`
  처럼 **명시 목록**에 넣을 것. 2.1: 1K/2K/4K(512 는 400), NB2 와 같은 비율, 생각 단계는 high 고정(**구글 이미지 모델은 전부 high** — `get_default_thinking_config` · `atlas._THINK_HIGH`. 안 보내면 NB2·Lite 는 minimal, 2.1·3 은 medium 으로 돈다. 창에 칸이 없어 빠져도 아무도 모르니 새 모델을 넣을 때 꼭 볼 것. 3 Pro 만 고를 수 없어 안 보낸다. `tests/t_nb3.py` 가 지킨다)
  (API 기본은 medium). 가격표상 `gemini-2.5-flash-image` 는 2026-10-02 지원 중단 표기
- **Nano Banana 3** = `gemini-nano-banana-3` (v2026-12-0901~, 문서 aistudio.google.com/docs/models/gemini-nano-banana-3 · 2026-12 · AI Studio 와 Vertex 둘 다 있음). 2.1 과 같은 비율 14개·레퍼런스 14장·생각 high 고정(API 기본은 medium).
  **해상도 1K/2K/4K/8K**(512 없음, `_GEMINI_IMAGE_SIZES`). 8K 가 맨 위지만 **4K 에서 시작**(사용자 12/09 — 8K 는 장당 $0.34, 실측 79초, 응답 PNG 119MB·저장 104MB): 창은 `MODEL_SPECS[].startResolution`(→ `startResolution()`, 모델 설정의 빈칸도 "기본 (4K)"), 에이전트는 `_agent_default_resolution` 이 4K. 4K 16:9 = 5440×3060, 8K 1:1 = 8192² (문서 표 그대로 나옴).
  **기본 모델** (사용자 12/25, 그 전엔 3 Pro): 새 탭·새 프로젝트·Reset Setup 이 나노바나나 3 4K 로 시작한다 — app.py `DEFAULT_MODEL`·`_default_model()`, app.js `DEFAULT_MODEL`·`defaultModel()`(두 곳을 같이 고칠 것). 열려 있는 탭·저장된 프로젝트는 쓰던 모델 그대로. 구글 별표도 나노바나나 3 (사용자 12/25 "3로 옮겨줘").
  3 Pro 엔 없던 8K·투명 배경이 기본 모델엔 있어서 Reset Setup·새 프로젝트가 직접 끈다(8K → 시작 화질, 투명 → 끔). 개인판 아틀라스 모드에선 아틀라스에 이 모델이 없거나 닫혔을 때만 3 Pro 로 시작하고(12/25 지금은 열려 있다), 빈 탭은 `_blankTabToOpenModel` 이 옮긴다. 은퇴 모델(`reve-create`)이 적힌 옛 파일은 여전히 3 Pro 로 연다
  **투명 배경**: `generationConfig.imageConfig.background` AUTO|TRANSPARENT|OPAQUE. 창의 "투명 배경" 칸(`openai_bg_transparent`)을 같이 쓴다 — 켜면 TRANSPARENT, 끄면 AUTO 를 명시(시드림 5.5 와 같은 규칙, `GEMINI_ALPHA_MODEL_IDS` ⊂ `BG_TRANSPARENT_MODEL_IDS`). 돌아온 그림의 알파로 `background` 를 적어 갤러리 체크무늬가 따라간다(`_gemini_background_of`). 실측 1K 투명 75%.
  **불투명 그림은 그냥 두면 JPEG 로 온다** → NB3 엔 늘 `generationConfig.responseFormat.image.mimeType = IMAGE_PNG`(`_GEMINI_PNG_MODEL_IDS`). `imageConfig.outputMimeType`·`imageOutputOptions`(SDK 에 있는 칸)는 AI Studio 가 "Cannot find field" 로 거절 — 쓰지 말 것. **google-genai 2.8 의 ImageConfig 엔 background 가 없고 모르는 칸을 막는다(extra='forbid')** → 두 칸은 `_gemini_extra_body` 가 `HttpOptions(extra_body=…)` 로 보내고, `img_cfg` 의 `background` 는 ImageConfig 에 넣기 전에 뺀다(`_GEMINI_WIRE_EXTRAS`). SDK 를 올려 칸이 생기면 이 길을 걷어낼 것. 생각 단계 그림(`thought`)은 결과로 집지 않는다.
  확인 방법(돈 0): `models/…:countTokens` 의 `generateContentRequest.generationConfig` 에 넣으면 칸 이름·값 이름을 검사한다(크기 같은 의미 검사는 안 함). **앱에 안 넣은 것**: 구글 이미지 검색 그라운딩(`tools.googleSearch.searchTypes.imageSearch` — 사용자 12/09 "이번엔 빼기". 넣게 되면 월 5,000회 무료 뒤 1,000회당 $14, 약관상 검색어 표시 의무), 레이어 분해·오브젝트 분리·업스케일(`imageConfig.task` UPSCALE)·SVG 레이어·마스크 편집·깊이/노멀 맵·영상 입력.
  단가(D1 `prices`, `gateway/prices_nb3.sql`): 입력 $1.50 · 이미지 출력 $30 · 텍스트·생각 $7.50 /1M — 2.1 과 같다. 장당 1K 1,120토큰 $0.0336 · 2K 1,680 $0.0504 · 4K 3,780 $0.113 · 8K 11,340 $0.3402(4K 토큰이 2.1 의 2,520 보다 많다). 생각 토큰이 장당 1,000~6,600(실측) 따로 붙는다
- **Gemini 512 해상도** (v2026-11-1201~): 앱 안의 이름은 `"512px"`(메뉴·저장 파일·모델 설정·에이전트 `allowed` — 커넥터가 읽는다), API 로는 문서 값 `"512"` 를 보낸다
  (`_gemini_size_token` → `_gemini_wire_size`). 옛 `"0.5K"` 와 에이전트가 보낸 `"512"` 는 같은 단계로 읽는다. API 는 별칭도 받는다 —
  오류 메시지가 허용값을 "1K, 2K, 4K, 512, 512P, 512PX" 로 밝힌다(2026-11-12, `candidateCount: 2` 를 섞어 생성 없이 확인. 깨진 이미지는 크기보다 먼저 검사돼 이 용도로 못 쓴다)
- **Gemini 는 앱 순서상 AI Studio 가 먼저**, 실패 시 Vertex (`get_available_providers` = studio, vertex)
- **시드림 레퍼런스 크기** (v2026-11-2701~, `_seedream_ref_url`): BytePlus 한도는 이미지 한 장에 30 MB · 6000×6000=3600만 화소(가로×세로 곱).
  레퍼런스는 무손실 PNG 로 다시 만들어 base64 로 보내므로 4K 이상 사진은 PNG 20MB+ · base64 30MB+ 가 되어 요청 전체가 400 이었다(2026-11-26 다른 PC:
  "the size of the input image (31.74 MiB) exceeds the limit (30 MiB)", 거절이라 청구 없음). 파일과 base64 중 어느 쪽을 재는지 몰라 **base64 를 한도의 97% 안으로** 맞춘다.
  한도 안이면 예전과 한 바이트도 다르지 않게 PNG. 넘으면: 화소만 넘침 → 줄인 PNG(선·글자 깨끗하게) / 크기 넘침 → 불투명은 JPEG 95(4:4:4, 원래 크기로 되면 원래 크기) ·
  투명은 PNG 그대로(규칙 12) → 그래도 크면 단계적으로 줄임. 색 프로파일(ICC)은 같이 간다. 묶음의 여러 장이 동시에 돌아도 한 번만 맞춘다(앱 전체 잠금 하나 + 최근 16개 기억 —
  독립 검토 11/26: 45MP 사진 10장 동시 재인코딩 +4.3GB). 맞추다 실패하면 '아무것도 안 보냄' 으로 실패(값이 나갔을 수 있음 아님). 바꾸면 로그에 'Seedream ref fitted …' 한 줄.
  **OpenAI 편집·제미나이 레퍼런스도 같은 종류의 검사가 없다**(무손실 PNG 그대로, OpenAI 는 파일당 50MB, 제미나이는 요청 전체 한도) — 아직 안 고침

- **크레딧으로 청구하는 세 회사 — FLUX 3.1 · Recraft V4.1 · Ideogram 4.6** (2026-12-25 작성, **실제 업체 호출은 아직 한 번도 안 함** — 문서와 가짜 서버로만 확인)
  - **두 판 다**: 회사판은 게이트웨이가 준 키, 개인판은 '내 키' 에 넣은 본인 키로 같은 코드가 보낸다(개인판은 사용량 행을 안 만든다). 모델의 사실(비율·해상도·품질·레퍼런스 수·커스텀 한도)은
    `vendors.MODELS`(서버)와 `MODEL_SPECS`(화면) 두 곳 — `tests/t_vendors.py` 가 둘을 대조한다
  - **키가 없으면 잠금**: 게이트웨이가 "" 를 주면 메뉴에 '— 키 준비 중'(개인판은 '키 필요', 아틀라스 방식이면 '직통 키 필요'). 시크릿을 넣으면 앱이 다음에 키를 받을 때 저절로 풀린다. 상단 점 4개(`/api/status` 의 `vendors`)
  - **전용 설정은 한 묶음** `AppState.vendor_opts` — `grounding`(FLUX, 창의 Web Search) · `colors`·`background_color`·`style_match`(Recraft) · `magic_prompt`(Ideogram).
    탭마다 따로, 모델에 없는 칸은 안 보내고(`used_opts`) 값은 탭에 남는다. 에이전트가 모델에 없는 칸을 보내면 거절(`agent_opts`)
  - **색 고르는 창은 직접 만든 것**(app.js `_openColorPop`) — 브라우저 기본 색 창(`input type=color`)은 앱 디자인과 안 맞아 쓰지 않는다(사용자 12/25).
    첫 선택이 색을 추가하고 그 뒤로는 같은 칸을 바꾼다. 끄는 동안은 화면만, 놓을 때 저장. 탭·모델이 바뀌거나 스크롤하면 닫힌다
  - **원본 크기** = 해상도 메뉴의 `source`, 레퍼런스가 있을 때만(FLUX `match_first_image` 두 칸, Ideogram `size: source`). 레퍼런스를 다 빼면 시작 해상도로 돌아온다
  - **레퍼런스의 뜻이 회사마다 다르다**: FLUX 10장·Ideogram 5장은 편집 대상, **Recraft 10장은 그림체만**(`style_reference_urls`, 짧은 변 256px 미만은 보내기 전에 거절).
    Recraft 는 레퍼런스가 없을 때만 `zdr: true`(입력 미보관) — 같이 보내면 거절된다
  - **Ideogram 크기표**(`_IDEO_SIZES`)는 32의 배수이면서 1024²·2048²·4096² 를 넘지 않는 값. 한 칸만 넘어도 다음 요금 구간이라 손으로 고치지 말 것
  - **다시 보내기는 값이 안 나간 게 확실할 때만**: 429·접속 실패·키 교체·Ideogram 이 무료라고 한 실패. 답이 끊기면 다시 안 보내고 '접수됐을 수 있음'.
    작업 번호는 `gen_settings.job_id` 에 남는다(FLUX·Ideogram)
  - **동시 전송은 PC 당 4개**(`MAX_AT_ONCE`) — 한도는 회사 전체 몫(FLUX 24, Ideogram 40, Recraft 분당 100장)이고 약 70대가 같이 쓴다. 넘치면 429 → 5초부터 늘려 가며 8번까지
  - **해상도 시작값은 2K, Quality 시작값은 그 모델의 맨 위** (FLUX quality, Ideogram high — 2502 부터. 2501 은 medium 이었다). FLUX 4K 는 2K 의 4.7배 값이라 해상도는 맨 위에서 시작하지 않는다
  - 파일 접두어 `FX`·`RC`·`ID`, 배지 [F]·[C]·[I]. Recraft Vector 두 종은 받은 SVG 를 그대로 저장
  - **FLUX·Muse 는 받은 PNG 를 그대로 저장한다** — 두 회사 약관이 파일 안의 출처 표시(C2PA 등)를 지우지 못하게 한다. PIL 로 다시 저장하면 사라진다. 그래서 이 두 회사 파일엔 앱이 넣는 프롬프트 글이 없다(설정은 프로젝트 파일에만)
  - **아직 모르는 것**: FLUX 할인이 응답 `cost` 에 들어 있는지, FLUX 검수 거절이 청구되는지(지금은 '금액 미확인' 으로 남김), Web Search 추가 요금
  - **비율은 회사 문서의 목록 전부**(12/25 다시 대조): FLUX 15종(7:5·5:7 포함), Recraft 14종(같은 모양을 `14:10`·`10:14` 로 적고 6:10 이 더 있다). `t_vendors.py` 가 목록을 못 박아 둔다.
    프롬프트는 Recraft·Ideogram 1만 자까지(`PROMPT_MAX`, 넘으면 보내지 않음). FLUX 의 `No Card Generated` 는 문서에 설명이 없는 끝난 상태 — 실패로 읽는다(안 그러면 15분을 기다린다)
  - **앱에 안 넣은 것**: Ideogram `very_low`(4K 가 안 됨)·`background: opaque`, 칠해서 고치기(mask)·상자로 자리 정하기(칠하는 화면 필요), Recraft 결과 도구(SVG 변환·배경 제거·확대), 시드 입력 칸, FLUX `safety_tolerance`(기본값 2 그대로)

- **Muse Image 2 (Meta, `muse-image-2.0`)** (2026-12-25 작성, **실제 호출은 아직 한 번도 안 함**). 위 세 회사와 같은 틀(`vendors.py`)이고 다른 점만 적는다
  - **값은 받은 장수 × $0.01**, 크기·레퍼런스와 무관. 크레딧이 없어 단가표는 `mode='image'`, 사용량 줄에 `credits` 칸을 안 넣는다
  - 한 번에 끝나는 호출(접수·대기 없음). 레퍼런스가 있으면 `/v1/images/edits` 에 **JSON** 으로(파일 첨부 방식은 자료 미보관 계정에서 막힌다). 시드·투명 배경·품질 칸은 없다 — 모르는 칸을 보내면 400
  - **크기**: 26만~460만 화소(한 변을 16의 배수로 올려 센다 = 규칙의 `grid`), 비율 1:4~4:1. 그 안이면 적은 픽셀 그대로 온다. 비율 메뉴는 정확한 비율로 맞춘 값(`muse_size`, 16:9 = 1280×720 · 2560×1440)
  - **레퍼런스 부르기는 `@Image1`**(대소문자 구분). 없는 번호를 부르거나 '부른 횟수 + 안 부른 장수' 가 10 을 넘으면 400 이라, `_muse_prompt` 가 자리가 남을 때만 `@Image` 로 바꾸고 나머지는 `image 1` 로 쓴다
  - **실패**: 4xx·검수 거절·500·그림 없는 200 은 청구 안 됨 → 기록 없음(500·빈 답은 한 번 더, 429·503 은 기다렸다가). 답이 끊기거나 504 면 다시 안 보내고 카드에 '접수됐을 수 있음', 기록은 없음. 받은 파일이 안 열리면 청구된 것이라 1장으로 남긴다
  - **아직 모르는 것**: 문서가 '안 나온 그림은 청구 안 함' 을 1.0 에만 분명히 적었다(2.0 은 '받은 장수만큼'). 레퍼런스 추가 요금·프롬프트 길이 한도도 문서에 없다. 청구액은 콘솔 Usage 화면으로만 대조된다

### 6.1.1 사용량 기록 = 회사가 청구하는 그대로 (v2026-10-0701~)
- **크레딧 방식** (2026-12-25 작성, 배포 전): 단가표 `mode='credit'` = `usage_events.credits` × `prices.per_credit`. 업체가 알려 준 차감액을 그대로 적는다 —
  FLUX 접수 응답 `cost`(1 = $0.01), Recraft 응답 `credits`(1 = $0.001), Ideogram 무료 견적 `?dry_run=true` 의 `usd_micros` ÷ 10000(1 = $0.01, 조합마다 6시간 재사용).
  **`credits` 가 NULL 이면 '모름'** — 관리자 화면에 '금액 미확인 N건' 으로 뜨고 합계에서 빠진다. 0(공짜)과 섞지 말 것.
  **배포 순서: `gateway/prices4.sql` → 워커 → `gateway/prices_credit.sql` → 시크릿(`BFL_KEY`·`RECRAFT_KEY`·`IDEOGRAM_KEY`·`META_KEY`, 공개 트래커용 `TRACKER_KEY`. 사람이 입력) → 앱.** 워커가 SQL 보다 먼저 나가면 없는 칸 때문에
  모든 모델의 사용량 기록이 실패하고(앱 spool 에는 남는다), 키가 워커보다 먼저 들어가면 `credits` 가 버려져 되살릴 수 없다. 앱은 먼저 나가도 된다 — 키가 없으면 새 모델이 잠겨 있다(2501 이 그 순서였다)
- **키 등록은 `gateway/register_keys.py`** (사람이 실행, 이 PC 에만 있는 파일). 키 정리 파일에서 회사용 칸만 읽어 무료로 확인(잔액·견적)한 뒤 stdin 으로 wrangler 에 넘긴다. 값은 화면·명령줄·파일에 안 남는다.
  `--check` 는 확인만, `--meta` 를 붙여야 Muse 도 등록, `--tracker-repo` 는 새 비밀번호를 만들어 게이트웨이(`TRACKER_KEY`)와 트래커 저장소(`APPGW_TRACKER_KEY`·`APPGW_URL`)에 같이 넣는다
- **공개 트래커가 읽는 주소** `GET /tracker/usage?from=&to=` (2026-12-25 작성, 배포 전): 헤더 `X-Tracker-Key` = 시크릿 `TRACKER_KEY`(관리자 키와 다른 값, `/admin/*` 은 못 연다).
  날짜(UTC)·회사·모델별 장수·금액·금액 모르는 건수만 나간다 — 누구나 보는 페이지로 가는 값이라 **팀·프로젝트·사람·PC·잔액을 넣지 말 것**.
  `TRACKER_PROVIDERS` 는 bfl·recraft·ideogram·meta 만. 구글·OpenAI·시드림은 트래커가 청구서에서 직접 세므로 넣으면 두 번 잡힌다
- 앱 `_extract_usage` 가 응답의 사용량을 모달리티별로 옮긴다: 입력 텍스트/이미지, 출력 **이미지**
  (`out_tokens`), 출력 **텍스트·생각**(`out_text_tokens`). Gemini 는 `candidates` 중 IMAGE 가 아닌 부분(Studio 에서
  100~450토큰)과 `thoughts_token_count`(장당 200~1,500)를 텍스트·생각 단가로 청구한다 — 이미지 단가의 1/4~1/20.
  네 칸의 합 = `total_token_count`. OpenAI 는 `output_tokens_details`, Seedream 은 `input_images`(레퍼런스 수)
- **SVG 의 gpt-5.5 변환비는 `usage` 밖 `svg_usage` 로 온다(이미지값의 대여섯 배).** 같은 줄의 `in_text_tokens`·`out_tokens` 에 합친다 — gpt-5.5 단가(입력 $5, 출력 $30)가
  2.6 의 텍스트 입력·이미지 출력과 같아 금액이 정확히 맞는다(`reasoning_tokens` 는 output 안에 있다). **gpt-5.5 단가가 바뀌거나 모델을 바꾸면 이 합치기를 다시 봐야 한다.**
  OpenAI 청구서엔 `gpt-5.5-2026-04-23, input/output` 줄로 따로 찍힌다. 공개 트래커·주간 리포트는 2026-11-05 부터 이 줄을 `gpt-5.5 (SVG 변환)` 으로 센다(양쪽 `is_counted_line`).
  **이 키는 이미지 전용이 아니다** — 9/24 에 SVG 와 무관한 gpt-5.5 $0.64 가 있어 날짜로 잘랐다. 같은 키로 gpt-5.5 를 다른 데 쓰면 SVG 변환비로 잡히니 다른 키로 할 것
- **이미지 없이 끝난 Gemini 응답도 청구된다.** 한 장을 만들기까지의 모든 시도(무이미지 재시도, Studio↔Vertex
  전환)를 합산하고, 끝내 실패·취소돼도 청구된 토큰은 `images=0` 행으로 남긴다. 오류(4xx/5xx)는 청구 안 됨 → 안 남김
- **OpenAI·시드림도 200 을 받은 뒤의 실패를 남긴다** (2026-11-06~, 셋 다 `_ImageAttempts`). 예전엔 GIF·SVG 파일이 깨진 경우만 남고, 빈 응답·못 읽는 PNG 는 값이 나갔는데 기록이 없었다.
  토큰 과금은 `images=0`, **시드림은 장수 과금이라 `generated_images` 를 그대로 둔다** — 0 으로 두면 공짜로 집계된다(`COST_USD` 가 images × 장당가). 그래서 시드림의 이런 행은 리포트의 `failed` 로 안 잡힌다. 파일을 못 읽어 픽셀을 모르니(`out_px=0`) 5.0 Pro 2K 도 낮은 구간 단가로 잡힌다(장당 $0.045 적게, 드문 경우라 그대로 둠)
- 게이트웨이: `usage_events.out_text_tokens`, `prices.out_text_per_m`(gateway/usage3.sql). `COST_USD` 가 둘을 곱한다.
  워커는 `images=0` 을 1 로 바꾸지 않는다. 리포트의 `failed_attempts`/`failed_cost_*` 는 합계에 이미 들어 있는 몫을 보여줄 뿐
- 새 모델을 넣을 땐 **텍스트·생각 단가까지** 단가표에 넣을 것(가격 페이지의 "text and thinking" 줄)
- **날짜는 UTC 다** — `usage_events.day` 는 앱이 보낸 `ts`(UTC)의 날짜라 한국 시각 오전 9시에 하루가 바뀐다(0~9시 생성 = 전날, 12/09 기준 전체의 4.3%,
  11월 합계 차이 7장/52,510장). 업체 청구서도 UTC 날짜라 그대로 둔다. 관리자 페이지의 기간 버튼·'오늘'도 UTC 로 맞췄다(2026-12-10, 그 전엔 1일 0~9시
  '이번 달' 이 거꾸로 잡혀 빈 화면). 화면에 보이는 '시각'(동기화·PC·승인)은 한국 시각(`kst()`).
- **수집은 사라지지 않는다**: PC 의 `usage_spool.jsonl` 은 올린 만큼만 지우고 기한이 없다, 출입증은 만료가 없다, 같은 id 는 한 번만(INSERT OR IGNORE).
  12/09 실측: 하루 넘게 늦게 온 행 5개(최대 4.7일) 전부 들어옴. 백업은 따로 없고 D1 Time Travel(유료, 지난 30일 아무 시점으로)뿐.
- **시트는 프로젝트 3,000행 · 팀 1,000행까지 읽는다**(`SHEET_PJ_ROWS`/`SHEET_TEAM_ROWS`, 2026-12-10 — 그 전 500·200). 닿으면 동기화를 멈추고 관리자 페이지에
  '실패' 로 띄운다 — 넘친 행을 '시트에서 빠짐' 으로 보고 보관으로 내리는 것보다 낫다. 그때는 상수만 늘려 배포.

### 6.2 맥 (소스 실행)
- `NanoBanana.command` 더블클릭 → `server_mac.py` → Flask를 기본 브라우저로
- 키는 윈도우와 같이 게이트웨이에서 받는다(사본은 로그인 키체인 "NanoBanana"). `keys.env` 는 회사 게이트웨이를 안 쓰는
  설치용으로만 남았고, 회사 맥에선 업데이트 후 키 줄이 자동으로 지워진다(상대경로 서비스계정 JSON 도 해석해서 정리)
- **python.org Python 3.10+ 필수.** Xcode 내장 3.9는 google-genai 1.47까지만 설치돼
  `image_size`(2K/4K)가 없어 Gemini가 즉사한다 → 앱이 시작 시 안내 후 종료
- **SSL**: python.org 파이썬은 `Install Certificates.command` 를 안 돌리면 CA 번들이 비어
  표준 urllib 경로(업데이트 체크 등)가 전부 실패 → `server_mac.py`가 certifi 번들로 자동 보정
- 업데이트: 실행 시 `git pull --ff-only` (clone 설치 한정). **진입 스크립트 특성상 pull 받은 다음 실행부터 적용**

### 6.3 문서 지도
| 문서 | 역할 |
|---|---|
| **CLAUDE.md** (이 문서) | 구조·원리·규칙·배포·관리 — 상시 최신 유지 |
| `.claude/skills/나노바나나api배포/SKILL.md` | 배포 실행 절차 + 스크립트 전문 |
| `docs/superpowers/specs/2026-11-23-nanobanana-personal-design.md` · `plans/…` | 개인판 설계서·계획 (§2.5) |
| `인수인계_2026-07-30_전체.md` | 현행 인수인계 (제품 현황·최근 이력·다음 할 일) |
| `맥_실행_가이드.md` | 맥 고객 배포용 안내 |
| `seedream *.md` / `API_레퍼런스_종횡비.md` | 외부 API 스펙 + 실측 주석 (`Reve API 문서.md`는 서비스 종료로 이력용) |
| `인수인계_2026-07-15/20_*.md`(구) | 과거 스냅샷 — 이력 참고용 |

---

## 7. 자주 만나는 함정

| 증상 | 원인 | 해결 |
|---|---|---|
| 빌드 후 새 코드 반영 안 됨 | WebView2 캐시 | no-cache 헤더 + `?v=` 쿼리 (적용됨) |
| 개인판 아틀라스 생성 실패 읽는 법 | 400 형식(스키마와 다름 — 보내기 전 대조가 놓친 것) · 401 키(경로 오타도 401) · 402 잔액 부족(키는 맞음 — 점 안 바뀜) · 404 모델 없음/미개방(목록 다시 받음) · HTTP 200 인데 status failed + error_code 1039 = 검수 거절 | 402 는 콘솔에서 충전. 500/504 로 끝난 장은 '값이 나갔을 수 있음' — 로그의 시각·작업 id 로 아틀라스 콘솔에서 확인 |
| "업데이트 실패: HTTP 404" | 릴리스 공개~자산 업로드 4~5초 창 | **draft 후 공개** (§4.2). 앱은 조용히 넘어가고 예산 환불 |
| "이미 최신"인데 아님 | raw CDN 스테일 | Releases API 1순위 (적용됨) |
| os.replace AccessDenied | rename probe의 거짓 성공 | write-probe + 20회 retry |
| 업데이트 후 "Failed to load Python DLL" | `_MEIPASS2` 상속 | Popen `env=`에서 `_MEI*` 제거 |
| E2E가 이상한 결과 | 다른 NanoBanana가 포트 점유 | 사전조건 확인 + 해시로 판정 (§4.5) |
| 미니창 버튼이 안 보이거나, 눌러도 20초 멈춘 뒤 'Main window failed to start' (1802 까지, 느린·바쁜 PC 에서 켤 때) | pywebview 가 `webview.start()` 전에 만든 둘째 창은 첫 창이 10초 안에 떠야 만든다. 넘으면 'Main window failed to load' 로 건너뛴다(창 없는 EXE 라 아무 데도 안 보임) | v2026-11-1901: 본창이 뜬 뒤 launcher 가 스레드에서 만든다(§2.4). 재현: 본창을 12초 늦추면 매번(스크래치 `probe_slow_main.py`) |
| 두 번째 실행 시 창 2개 | mutex/포트 체크 레이스(1초 내 동시 기동) | 재현되면 mutex 획득~포트 바인딩 원자화 필요 |
| cp949 UnicodeEncodeError 크래시 | 실행 문자열에 non-ASCII | 규칙 11 |
| 프리뷰 비율이 늘어남 | 푸터 성장으로 캔버스 백킹스토어 불일치 | `#stage` ResizeObserver로 재fit (적용됨) |
| PNG 투명 배경이 검정 | `convert("RGB")` | `_to_display_image` / `_to_rgb_flatten` |
| Stop 눌러도 UI 멈춤 | `with ThreadPoolExecutor`의 wait=True | `shutdown(wait=False, cancel_futures=True)` |
| 병렬 생성 시 파일 덮어쓰기 | file_counter race | `file_counter_lock` + `reserve_filepath()` (탭이 같은 출력 폴더를 써도 안전) |
| 될 리 없는 400 을 수십 초 간격으로 5번 다시 보냄 · 깨진 파일 응답을 다시 요청해 또 청구됨 | 재시도 판단이 "500"·"429" 를 글자 단위로 찾아, 시드림 요청 번호(`Request id: 0217…5004…`)나 메모리 주소(`0x…5003…`)에 걸렸다 | v2026-11-1001: 예외가 먼저 정한다(`_retryable_by_exception` — HTTP 상태 408·429·5xx 만 다시, httpx·`ConnectionError` 끊김은 다시). 제미나이는 `call_api` 가 제공자별 예외로 정해 `retryable` 로 넘긴다(합친 글자는 기록용). 예외가 말이 없을 때만 글자, 상태 코드는 독립된 숫자일 때만(`_RETRY_STATUS_RE`). 같이 고친 것: google-genai 는 httpx 끊김을 감싸지 않아("Server disconnected…", 한국어 WinError 10054) 제미나이가 재시도도 Vertex 전환도 안 했다 |
| 같은 모델인데 장마다 시간이 다름 | 프로바이더별 공유 리미터(제미나이 8 RPM) 대기 시간이 카드의 초에 포함됨 | 정상. 로그의 `rate-limit wait Ns` 로 확인 |
| `finish_reason: NO_IMAGE` 반복 | 모델(특히 Lite)이 이미지를 안 내놓음 | 재시도 때 시드 재발급 + 다른 프로바이더 폴백. 잦으면 Flash/Pro로 |
| 켤 때 빈 탭만 보이거나, 탭은 맞는데 내용이 비어 있다가 다른 탭을 다녀와야 보임 · 다음 실행 때 탭이 사라짐 (느린 PC만) | 세션 복원이 화면보다 늦게 끝남(키 준비가 먼저 돌고, 느린 디스크·PC). 화면은 3초·8초에만 다시 맞췄고, 그 사이 탭 동작(열기·새 탭)이 `session.json` 을 덮어써 복원이 읽을 목록이 지워졌다 | v2026-11-0201 수정: `init_app` 이 맨 먼저 목록을 읽고, 복원이 끝날 때까지 `_save_session` 은 미뤘다가 끝에 한 번 저장 + `projects_changed`(`_session_lock` 하나로 스냅샷+쓰기). 복원 중 사람이 열거나 누른 탭(`_note_user_tab`)은 남기고 화면도 그대로. 경로 확인은 병렬·최대 4초, 탭 하나가 깨져도 나머지는 복원. 프런트는 `_shownPid` ≠ 활성 탭이면 `refreshProjects` 가 다시 그림(스스로 탭을 바꾸는 중엔 `_localTabOps` 로 미룸). 로그 `Opened N project(s) at startup (X.Xs)` |
| 다음 실행 때 탭 하나가 없음 (프로젝트 열기로는 열림) | `session.json` 은 탭 동작 때만 바뀌었다 — 새 탭의 첫 자동저장, 다른 이름으로 저장, 종료 때 이름 붙이기(자동저장 파일은 지움)가 탭의 파일을 바꿔도 세션은 "" 나 지워진 경로를 가리켰다. 종료 때 "저장 안 함" 이면 그대로 사라짐 | v2026-11-0201: `save_project` 가 경로가 바뀌면 `_save_session`. 켤 때 폴더째 안 보이는 프로젝트(네트워크 드라이브 미연결)는 버리지 않고 14일간 목록에 남김(`missing_since`) |
| 다른 탭 갔다 오니 스켈레톤이 사라짐 | 스켈레톤이 프로젝트 소유가 아니었음 | `/api/gallery`의 `outstanding`에서 개수를 유도 (적용됨) |
| `/api/*` 403 | CSRF 토큰 없음, 또는 주소가 127.0.0.1·localhost 가 아님(규칙 32) | `api()` 헬퍼 사용 |
| 프로젝트를 열자 "바깥 서버의 파일이 들어 있어요" | 그 프로젝트가 같은 네트워크가 아닌 서버의 파일을 가리킴(규칙 33) | 아는 서버면 "불러오기" — 그 서버는 기억한다. 안 불러와도 저장할 때 파일에 그대로 남는다(`AppState._aside`) |
| 새 PC 화면 위에 4자리 번호, 생성 안 됨 | 아직 승인 전 (출입증 없음) | 관리자 페이지 PC 탭 → 잠금 해제 → 번호 승인 (§2.1) |
| 옛 EXE 가 "API 자격증명 없음" 으로 안 켜짐 | 0801 이전 launcher 의 환경변수 검사 + 키 없는 PC | 최신 EXE 로 교체 (정리된 PC 는 표시값 덕에 옛 EXE 도 켜진다) |
| 테스트가 개발 PC 환경변수 키를 못 찾음 | 0801 이 이 PC 도 정리함(정상) | 실키 테스트는 게이트웨이 + 일회용 신원(nb-selftest), 끝나면 KV·D1 정리 |
| Program Files 설치 사용자 | UAC로 자기교체 불가 | 일반 폴더로 이동 안내 |
| 저장한 프로젝트인데 켜자 팀·프로젝트를 다시 물음 | 그 팀·프로젝트가 목록에서 빠짐(시트 종료·관리자 보관) 또는 파일에 값 하나가 빔 | 정상. 창의 안내대로 다시 고름 (§2.3) |
| 에이전트 요청이 `needs_billing` | 그 탭 팀·프로젝트 미설정 또는 목록에서 빠짐 | 사람이 탭의 "!" 또는 우클릭 "팀·프로젝트…" (탭을 안 옮기고 고름) |
| 에이전트 요청이 `bad_aspect` 등 | 그 모델이 모르는 값을 보냄 | 응답의 `allowed` 중에서 다시 (§2.2) |
| 탭 하나의 프로젝트 파일이 GB 단위 · 저장마다 멈춤 · 사진이 안 뜸 · 프로젝트 목록이 안 열림 (2026-11-18 제보: 2.18GB, 8,414장) | 에이전트가 PowerShell 객체로 보낸 프롬프트를 `str()` 해서 그림마다 수십만 자를 세 번 저장(규칙 27). 저장은 생성 중 15초마다 파일 전체를 다시 쓰고, 목록은 파일마다 통째로 읽었다 | v2026-11-1801: 입구에서 거절(`bad_prompt`). 64MB 넘는 파일은 열 때 한 줄씩 훑어 그런 글을 원래 글로 되돌린다(`_repair_bloated_project`, 원본은 `<파일>.bloated.bak`(하드 링크 — 2GB 복사 없음), 결과가 프로젝트로 읽혀야 바꾼다 — 실측 1.37GB → 0.7MB 4~14초, 메모리 +16MB).
  **정리는 열기를 절대 더 나쁘게 만들지 않는다**(독립 검토 11/18): 어디서 실패하든 예외를 안 내고 원본을 제자리에 둔 채 예전처럼 읽는다 — 다른 프로그램이 열고 있어 바꿀 수 없으면 링크를 되돌리고, 읽기 전용이면 손대지 않고, 하드 링크가 없는 드라이브(FAT/exFAT)는 옮겼다가 안 되면 원본을 되돌린다.
  같은 파일을 둘이 동시에 열면(켤 때 복원 + 목록에서 열기) 파일마다 잠금으로 한 번만 정리. 이런 글이 없는 큰 파일은 바이트 검색만 하고 아무것도 쓰지 않는다. `Write-Output -NoEnumerate` 꼴(`{'value': [..], 'Count': N}`)도 정리한다.
  남은 한계: 창의 고정 프롬프트 뒤에 붙은 경우(에이전트 그림을 Load setup 한 뒤 창에서 생성)처럼 글 일부만 그런 경우는 안 고친다(드묾, 그 칸의 prompt_sections 는 고쳐진다). 목록은 32MB 넘는 파일을 읽지 않고 훑는다(`_skim_project_file`: 앞 4MB 의 프롬프트·새 그림, 그림 수는 줄 세기, 크기·시각으로 기억). 정상 그림은 한 장 6~11KB(프롬프트 세 벌) — 8,414장이면 90MB 가 정상이다 |
| `/api/batch` 가 `no_such_batch` | 안 들어갔거나 거절됨, 앱 재시작(집계는 메모리), 또는 그 탭의 최근 50개 밖 | 갤러리 `?batch_id=` 로 찾기. 앱이 그대로면 같은 호출자 id 로 다시 보내도 두 번 안 만든다(1301~ 그림이 지워졌거나 탭이 닫혀도 — `batch_id_run`. 그 전 앱은 50개 밖 + 그림 없음이면 새로 만들었다). 재시작 뒤 그림이 없으면 새로 만들고, 돌던 장은 값이 나갔을 수 있다 — 사람에게 물을 것 (§2.2) |
| 시드림이 400 `InvalidParameter` 'the size of the input image (31.74 MiB) exceeds the limit (30 MiB)' (2026-11-26 다른 PC, 큰 레퍼런스) | 레퍼런스를 무손실 PNG + base64 로 보내 4K 이상 사진은 30MB 를 넘었다 | v2026-11-2701: `_seedream_ref_url` 이 한도 안으로 맞춰 보낸다(§6.1). 옛 버전에선 레퍼런스를 작게 저장해 넣으면 된다 |
| 켰는데 창이 안 뜨고 한참 뒤 꺼짐 (2026-12-29 개발 PC, 한 번) | 앱을 읽어 들이다 멈춤 — 원인 못 찾음, 다시 켜니 정상. 예전엔 서버를 15초만 기다리고 포기했다 | 이제 60초 기다린다(서버 스레드가 죽으면 바로 끝). 15초를 넘기면 어디서 멈췄는지 데이터 폴더의 `slow_start.txt` 에 남는다 — 이 파일부터 볼 것 |
| 회사판이 켜자마자 조용히 꺼짐 (창이 안 뜸, 2026-11-23 개발 PC) | 5656 이 윈도우 예약 포트 범위 안 — 동적 포트 범위가 1024~ 로 넓혀진 PC 에서 Hyper-V/WSL 이 켤 때 100개씩 예약한다(`netsh int ipv4 show excludedportrange protocol=tcp`). `is_port_in_use` 가 바인드 실패(10013)를 "이미 켜져 있음" 으로 읽고 끝낸다 | 관리자 PowerShell 에서 `net stop winnat` → `net start winnat`, 또는 재부팅. 앱에서는 아직 안 고침(포트를 바꾸면 커넥터가 따라와야 한다) |
| 회사판과 개인판(또는 두 버전)을 같이 켜면 먼저 켠 쪽 뷰어·미니창이 빈 화면 (11/23 이전 빌드) | 나중에 켠 쪽의 시작 `_MEI` 청소가 남의 폴더를 rmtree — 잠긴 DLL 만 남고 templates/static 이 지워짐 | 2026-11-24 빌드부터 이름 바꾸기로 먼저 확인(규칙 31). 옛 회사판이 개인판 폴더를 지울 수 있으니 회사판도 같이 업데이트 |

---

## 8. 사용자 배포 (재판매)

**Windows**: **최신** `NanoBanana.exe` 하나(릴리스 페이지에서 그날 받은 것). 키 설치 bat 은 폐기.
실행하면 화면 위에 4자리 번호 → 관리자 페이지 PC 탭(잠금 해제) → 번호 입력 → 승인. 몇 초 뒤 사용 가능.
Program Files 아래는 피할 것. 이후 업데이트는 **껐다 켜기만 하면 자동**.
⚠ 옛날 EXE 를 주면 안 된다 — 0801 이전 버전은 환경변수 키가 없으면 시작을 거부해 업데이트도 못 받는다.

**맥**: 저장소 clone + `pip3 install -r requirements_mac.txt` + `keys.env` 배치 →
`NanoBanana.command` 더블클릭. 상세는 `맥_실행_가이드.md`.

---

## 9. 업데이트가 "절대" 실패하지 않는가 — 솔직한 답

자동 복구 경로가 다층으로 있고(재시도·폴백·에스컬레이션·시도 예산), **원본 EXE는 `os.replace`가
원자적이라 실패해도 손상되지 않는다.** 하지만 우리 코드 밖의 변수는 통제 불가:

| 상황 | 결과 |
|---|---|
| 네트워크 blip / GitHub 403 | 재시도 + 조립 URL·사이드카 폴백 |
| 자산 업로드 중 접속 | `UpdateNotReady` → 조용히 넘어가고 다음 실행에 설치 |
| AV가 새 EXE 격리 | 시도 2회 후 수동 다이얼로그로 폴백 |
| OneDrive/Dropbox 동기화 락 | os.replace 재시도, 실패 시 수동 안내 |
| Program Files 설치 | UAC로 불가 — 폴더 이동 안내 |

탈출구는 항상 열려 있다: **푸터 버전 클릭(수동 체크)** 또는
[릴리스 페이지](https://github.com/productionkhu-tech/freewill-nanobanana/releases/latest)에서
EXE 수동 다운로드 후 덮어쓰기. 실패 진단은 `%TEMP%\nanobanana_update.log`.
