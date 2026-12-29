// NanoBanana Web — Frontend JavaScript (Complete Rewrite)
"use strict";

let galleryColumns = 2;
let favoritesOnly = false;
let selectedPaths = [];
let _previewPath = null;   // image currently (or last) shown in the preview window
let selectionAnchor = null;
let viewerPath = null;
let viewerState = null;
let pollTimer = null;
let logPollTimer = null;
let promptSectionCount = 0;
let mentionMenu = null;
let mentionTarget = null;
let refCount = 0;                 // number of FILLED ref slots
let refSlotCount = 0;             // total slot count (highest [Image N])
let refFilledSlots = new Set();   // 1-based slot numbers that hold an image
let allGalleryPaths = [];
let isGenerating = false;
// Any tab busy, including ones off screen. Kept apart from isGenerating (which
// is only about the visible tab) because the two answer different questions.
let _anyGenerating = false;
let searchDebounce = null;
let settingsDebounce = null;

// ==========================================
// Init
// ==========================================
document.addEventListener("DOMContentLoaded", async () => {
  _beginTabOp();               // the first load draws a tab itself — no second reload on top
  try {
    await refreshProjects();     // 탭 먼저 — 이후 로드는 활성 프로젝트 기준
    // The page often comes up before the server's session restore is done (key
    // setup runs first; a slow PC or a slow disk takes many seconds), so this
    // first look may be the blank starter tab. The server pushes
    // projects_changed when the restore ends, and refreshProjects() reloads the
    // screen whenever the active tab is not the one drawn. (It used to re-sync
    // only at 3s and 8s: a later restore left the starter on screen for good,
    // and an earlier refresh moved the tab highlight without the content.)
    _shownPid = activePid;
    applyEditionUI();
    // 탭 라벨을 프로젝트 '이름' 으로 보여주려면 목록이 먼저 있어야 한다.
    loadBillingCatalog(false).then(() => refreshProjects());
    await loadModelPrefs();      // 드롭다운을 채우기 전에 숨김/기본화질부터
    if (PERSONAL) await refreshAtlas();   // 아틀라스 모드면 패널이 처음부터 아틀라스가 받는 값으로
    await loadSettings();
    loadVersion();
    refreshRefs();
    await refreshGallery();
  } finally {
    _endTabOp();                 // catches up if the restore moved the tab meanwhile
  }
  _blankTabToOpenModel();
  startPolling();
  setupKeyboardShortcuts();
  setupClipboardPaste();
  setupFixedPromptMention();
  await checkReleaseNotes();   // show "What's new" popup if first launch after update
  // The "최근 프로젝트를 여시겠어요?" prompt is gone from startup: the server
  // already restores the tabs that were open (or opens the most recent one),
  // so asking just duplicated what is already on the tab bar — and answering
  // it left a spare empty tab behind. The picker still exists behind Load.
  initAlwaysOnTopButton();
  initMiniToggle();
  if (PERSONAL) refreshMyKeys();
  wireProjectNameInputs();
  try {
    const d = await api("/api/delete-confirm-state");
    _skipDeleteConfirm = !!d.skip;
  } catch (e) { /* ignore */ }
  // 팀·프로젝트가 없거나 목록에서 빠진 탭만 묻는다. 탭 전환 경로(reloadActiveProject)와
  // 달리 최초 로드는 그 함수를 타지 않아서 여기서 따로 불러야 한다.
  // 업데이트 안내 팝업보다 뒤에 둬서 둘이 겹치지 않게 한다.
  await refreshBillingBar();
  // Not about the starter tab of a restore still running — it is usually about
  // to go. refreshProjects() asks once the restore has ended.
  if (!_serverRestoring && !(await askOutsideServers())) promptBillingIfNeeded();
});

// Enter = primary action, Escape = cancel. The save / close-save modals
// focus their name input on open; without keyboard bindings the user had
// to mouse over to the Save button every time.
function wireProjectNameInputs() {
  const save = document.getElementById("saveProjectName");
  if (save) {
    save.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        confirmSaveProject();
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeSaveModal();
      }
    });
  }
  const close = document.getElementById("closeProjectName");
  if (close) {
    close.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        closeDialogSave();
      } else if (e.key === "Escape") {
        e.preventDefault();
        closeDialogCancel();
      }
    });
  }
}

// Pin-to-top button. Queries server state on load so reloads keep the
// button's visual in sync with what SetWindowPos actually did to the HWND.
async function initAlwaysOnTopButton() {
  try {
    const d = await api("/api/always-on-top");
    const btn = document.getElementById("alwaysOnTopBtn");
    if (btn) btn.classList.toggle("active", !!d.enabled);
  } catch (_) { /* ignore */ }
}

// Mini window (v2026-11-1601): the button beside the pin shows / hides the small
// status strip (mini_window.py). Only the Windows app has one: elsewhere the button
// stays hidden. Polled so it follows the strip's own x and its auto-show.
function _paintMiniToggle(visible) {
  const b = document.getElementById("miniToggleBtn");
  if (!b) return;
  b.classList.toggle("active", !!visible);
  b.title = visible ? "본창으로 돌아오기" : "미니창으로 보기 — 본창은 숨고 작업 상태만 화면 구석에 (미니창의 ↗ 나 × 로 돌아와요)";
}
async function _syncMiniToggle() {
  const b = document.getElementById("miniToggleBtn");
  if (!b) return;
  try {
    const d = await api("/api/mini/visible");
    b.style.display = d.available ? "" : "none";
    _paintMiniToggle(d.visible);
  } catch (_) { /* ignore */ }
}
function initMiniToggle() {
  _syncMiniToggle();
  setInterval(_syncMiniToggle, 1500);
}
async function toggleMiniWindow() {
  const d = await api("/api/mini/toggle", { method: "POST", body: {} });
  if (d.ok) {
    _paintMiniToggle(d.visible);
    if (!d.visible) showToast("본창으로 돌아왔습니다", "success");   // on: this window is gone, nobody sees a toast
  } else {
    showToast(d.error || "미니 창을 바꾸지 못했습니다", "error");
  }
}

async function toggleAlwaysOnTop() {
  const btn = document.getElementById("alwaysOnTopBtn");
  if (!btn) return;
  const nextEnabled = !btn.classList.contains("active");
  const d = await api("/api/always-on-top", { method: "POST", body: { enabled: nextEnabled } });
  if (d.ok) {
    btn.classList.toggle("active", !!d.enabled);
    showToast(d.enabled ? "Pinned on top" : "No longer on top", "success");
  } else {
    showToast(d.error || "Toggle failed", "error");
  }
}

// ==========================================
// Release notes "what's new" popup (first launch after update)
// ==========================================
async function checkReleaseNotes() {
  try {
    const d = await api("/api/release-notes-check");
    if (!d.show) return;
    document.getElementById("rnVersion").textContent = d.version || "";
    const prevEl = document.getElementById("rnPrevious");
    prevEl.textContent = "";  // previous version 표시는 제거 (일반 사용자에겐 불필요)
    document.getElementById("rnNotes").innerHTML = _renderReleaseNotes(d.notes || "");
    document.getElementById("releaseNotesModal").classList.remove("hidden");
  } catch (e) { /* network/server down — skip silently */ }
}

// Render a friendly release-notes block from the raw body string.
// Strips markdown noise (**, ##, backticks) and turns bullet lines into a clean list.
function _renderReleaseNotes(raw) {
  if (!raw) return "<div class='rn-empty'>새 버전이 적용되었어요.</div>";
  const esc = (s) => s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
  const lines = raw.split(/\r?\n/);
  const out = [];
  let inList = false;
  const flushList = () => { if (inList) { out.push("</ul>"); inList = false; } };

  for (let raw_line of lines) {
    // Strip markdown syntax the user called out — **, ##, backticks
    let line = raw_line
      .replace(/`([^`]+)`/g, "$1")   // inline code
      .replace(/\*\*([^*]+)\*\*/g, "$1")  // **bold**
      .replace(/^#{1,6}\s*/, "")      // ## heading → plain
      .trim();
    if (!line) { flushList(); continue; }
    // Hide infrastructure lines meant for the updater, not the user.
    // Covers: "sha256: <hex>", "sha-256:", bare 64-char hex line, size etc.
    if (/^sha-?256\s*[:=]/i.test(line)) continue;
    if (/^[0-9a-fA-F]{64}$/.test(line)) continue;
    if (/^(size|build|commit|hash)\s*[:=]/i.test(line)) continue;
    if (/^[-*]\s+/.test(line)) {
      if (!inList) { out.push("<ul>"); inList = true; }
      out.push(`<li>${esc(line.replace(/^[-*]\s+/, ""))}</li>`);
    } else {
      flushList();
      out.push(`<p>${esc(line)}</p>`);
    }
  }
  flushList();
  return out.join("");
}

function closeReleaseNotes() {
  document.getElementById("releaseNotesModal").classList.add("hidden");
  // 안내를 닫고 나서야 귀속을 묻는다 (겹치지 않게 미뤄둔 것)
  if (_billAfterNotes) {
    _billAfterNotes = false;
    askOutsideServers().then((reloaded) => { if (!reloaded) promptBillingIfNeeded(); });
  }
}

// ==========================================
// Keyboard Shortcuts
// ==========================================
function setupKeyboardShortcuts() {
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (mentionMenu) { closeMentionMenu(); return; }
      if (_colorPop) { _closeColorPop(); return; }
      if (!document.getElementById("viewerModal").classList.contains("hidden")) { closeViewer(); return; }
      const pm = document.getElementById("projectsModal");
      if (pm && !pm.classList.contains("hidden")) { closeProjectsModal(); return; }
      if (selectedPaths.length > 0) { selectedPaths = []; updateSelectionUI(); return; }
      return;
    }
    if (e.ctrlKey && e.key === "Enter") { e.preventDefault(); generate(); return; }
    if (e.ctrlKey && e.shiftKey && (e.key === "r" || e.key === "R")) {
      // Hard reload — bypasses CSS/JS cache by appending new timestamp.
      e.preventDefault();
      location.href = location.pathname + "?_t=" + Date.now();
      return;
    }
    if (e.ctrlKey && (e.key === "s" || e.key === "S")) {
      e.preventDefault();
      // Ctrl+Shift+S = 다른 이름으로 저장, Ctrl+S = 현재 파일에 덮어쓰기
      // (Shift가 눌리면 e.key 가 대문자 "S" 로 오므로 위 조건이 둘 다 받는다)
      if (e.shiftKey) saveProjectAs(); else saveProject();
      return;
    }
    if (e.ctrlKey && (e.key === "n" || e.key === "N")) {
      e.preventDefault();
      newProjectTab();      // 새 탭으로 (기존 작업을 덮지 않음)
      return;
    }
    if (e.ctrlKey && (e.key === "o" || e.key === "O")) {
      e.preventDefault();
      loadProject();
      return;
    }
    // Ctrl+Tab / Ctrl+Shift+Tab — walk the project tabs. Placed BEFORE the
    // text-field guard on purpose: switching projects has to work while the
    // caret sits in a prompt box, which is where you usually are.
    if (e.ctrlKey && e.key === "Tab") {
      e.preventDefault();
      cycleProject(e.shiftKey ? -1 : 1);
      return;
    }
    // Ctrl+W — close the current project. Unsaved work asks first; an
    // already-saved project just closes.
    if (e.ctrlKey && (e.key === "w" || e.key === "W")) {
      e.preventDefault();
      if (activePid) closeProjectTab(activePid);
      return;
    }

    const tag = document.activeElement?.tagName;
    const isText = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";

    if (e.key === "F2" && !isText) {
      e.preventDefault();
      const cur = projectTabs.find(t => t.pid === activePid);
      renameProjectPrompt(activePid, cur ? cur.name : "");
      return;
    }

    if (e.ctrlKey && (e.key === "c" || e.key === "C") && !isText) {
      if (selectedPaths.length === 1) { copyToClipboard(selectedPaths[0]); e.preventDefault(); }
      return;
    }
    if (e.ctrlKey && (e.key === "a" || e.key === "A") && !isText) { selectAll(); e.preventDefault(); return; }
    if (isText) return;

    if (e.key === "Delete") { deleteSelected(); e.preventDefault(); }
    if (e.key === "f" || e.key === "F") { favSelected(); e.preventDefault(); }
    if (e.key === "ArrowLeft") { navigateViewer(-1); e.preventDefault(); }
    if (e.key === "ArrowRight") { navigateViewer(1); e.preventDefault(); }
  });
}

// ==========================================
// Clipboard Paste → Reference Image
// ==========================================
function setupClipboardPaste() {
  document.addEventListener("paste", async (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    let hasImage = false;
    for (const item of items) { if (item.type.startsWith("image/")) { hasImage = true; break; } }
    if (!hasImage) return;
    e.preventDefault();
    for (const item of items) {
      if (item.type.startsWith("image/")) {
        const blob = item.getAsFile();
        if (!blob) continue;
        const form = new FormData();
        form.append("files", blob, `clipboard_${Date.now()}.png`);
        const d = await api("/api/refs/upload", { method: "POST", body: form });
        if (d.added > 0) {
          refreshRefs();
          showToast("Pasted image as reference", "success");
        } else {
          showToast("Same image is already added", "warn");
        }
        return;
      }
    }
  });
}

// Which app this is - the server writes it into the page (v2026-11-23). The personal edition has
// "내 키" instead of teams/projects, no key-server banner, no Vertex.
const PERSONAL = (document.querySelector('meta[name="nb-edition"]')?.content || "") === "personal";

// ==========================================
// API Helper
// ==========================================
// static/nb_token.js sets it (the personal edition's windows get it in the address, not in the page).
const _NB_CSRF = window.NB_TOKEN || document.querySelector('meta[name="nb-csrf"]')?.content || "";
async function api(url, opts = {}) {
  opts.headers = { "X-NB-Token": _NB_CSRF, ...(opts.headers || {}) };
  if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
    opts.headers = { "Content-Type": "application/json", ...opts.headers };
    opts.body = JSON.stringify(opts.body);
  }
  try { const r = await fetch(url, opts); return r.json(); }
  catch (e) { return { ok: false, error: e.message }; }
}

// ==========================================
// Version
// ==========================================
// "win32" | "darwin" | … — the Mac build runs from source in a browser, so a
// few Windows-only controls have nothing to act on there.
let NB_PLATFORM = "win32";
const isWindows = () => NB_PLATFORM === "win32";

async function loadVersion() {
  try {
    const d = await api("/api/version");
    NB_PLATFORM = d.platform || "win32";
    const ver = (d.version || "unknown").replace(/^v/, "").replace(/-/g, ".");
    document.getElementById("versionLabel").textContent = ver;
    if (!isWindows()) {
      // No app window to pin — the page lives in the user's own browser.
      const pin = document.getElementById("alwaysOnTopBtn");
      if (pin) pin.style.display = "none";
    }
  } catch (e) { document.getElementById("versionLabel").textContent = "offline"; }
}

// Manual update check — user clicks the version label in the footer.
async function manualCheckUpdate() {
  showToast("업데이트 확인 중...", "info");
  const r = await api("/api/check-update", { method: "POST" });
  if (!r.ok) {
    showToast(r.error || "Update check failed", "error");
    return;
  }
  if (r.status === "available") {
    showUpdateConfirmModal(r.current, r.remote);
  } else {
    const kind = r.status === "error" ? "warn" : "info";
    showToast(r.message, kind);
  }
}

// In-page "Update available — install?" dialog. Replaces the Win32
// MessageBox that was unreliable in frozen --windowed EXEs. Lives in
// the webview DOM so it's guaranteed visible and reacts to clicks.
let _updateConfirmShown = false;
function showUpdateConfirmModal(current, remote) {
  if (_updateConfirmShown) return;
  if (document.getElementById("nbUpdateConfirm")) return;
  _updateConfirmShown = true;
  const w = document.createElement("div");
  w.id = "nbUpdateConfirm";
  w.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,0.55);z-index:99998;display:flex;align-items:center;justify-content:center;font-family:Malgun Gothic,Segoe UI,sans-serif;";
  w.innerHTML = `
    <div style="background:#2C2C2E;border-radius:14px;padding:24px 28px;min-width:360px;max-width:460px;box-shadow:0 10px 40px rgba(0,0,0,.5);color:#F5F5F7">
      <div style="font-size:17px;font-weight:600;margin-bottom:10px">새 버전이 나왔어요</div>
      <div style="font-size:12px;color:#A1A1A6;line-height:1.7;margin-bottom:18px">
        현재 버전: <strong style="color:#F5F5F7">${current}</strong><br>
        최신 버전: <strong style="color:#D4A574">${remote}</strong><br>
        <span style="color:#636366">지금 설치하면 앱이 자동으로 다시 열립니다.</span>
      </div>
      <div style="display:flex;justify-content:flex-end;gap:8px">
        <button id="nbUpdateNow" style="background:#D4A574;color:#1C1C1E;border:none;border-radius:8px;height:34px;padding:0 18px;font-size:12px;font-weight:700;cursor:pointer">지금 설치</button>
      </div>
    </div>`;
  document.body.appendChild(w);
  document.getElementById("nbUpdateNow").addEventListener("click", async () => {
    w.remove();
    _updateConfirmShown = false;
    showUpdateOverlay();
    const r = await api("/api/apply-update", { method: "POST" });
    if (!r.ok) {
      hideUpdateOverlay();
      showToast(r.error || "업데이트 시작 실패", "error");
    }
  });
}

// Auto-install path: the boot check found an update and the launcher's attempt
// guard says we may apply it without asking. The user experience is simply
// "close and reopen the app and it is up to date" — no dialog, no click. The
// overlay still shows real download progress so a slow connection doesn't look
// like a freeze. Falls back to the confirm dialog while a batch is running, so
// an auto-restart can never kill in-flight generations.
let _autoUpdateStarted = false;
async function startAutoUpdate(current, remote) {
  if (_autoUpdateStarted) return;
  _autoUpdateStarted = true;
  showUpdateOverlay();
  const lbl = document.getElementById("nbUpdateLabel");
  const sub = document.getElementById("nbUpdateSub");
  if (lbl) lbl.textContent = "새 버전으로 업데이트 중…";
  if (sub) sub.textContent = `${current || ""} → ${remote || ""} · 잠시만 기다려 주세요`;
  const r = await api("/api/apply-update", { method: "POST" });
  if (!r.ok) {
    hideUpdateOverlay();
    _autoUpdateStarted = false;
    // Auto path failed at the request stage — let the user drive it instead.
    showUpdateConfirmModal(current, remote);
    showToast(r.error || "자동 업데이트 실패", "warn");
  }
}

function showUpdateOverlay() {
  if (document.getElementById("nbUpdateOverlay")) return;
  const o = document.createElement("div");
  o.id = "nbUpdateOverlay";
  o.style.cssText = "position:fixed;inset:0;background:rgba(12,12,14,0.96);z-index:99999;display:flex;align-items:center;justify-content:center;color:#F5F5F7;font-family:Malgun Gothic,Segoe UI,sans-serif";
  o.innerHTML = `
    <div style="text-align:center;padding:40px;min-width:340px">
      <div id="nbUpdateLabel" style="font-size:22px;font-weight:600;margin-bottom:10px">업데이트 준비 중…</div>
      <div id="nbUpdateSub" style="font-size:13px;color:#A1A1A6;line-height:1.7;margin-bottom:22px">서버에서 새 버전을 받아오고 있습니다.</div>
      <div style="width:280px;height:6px;background:#2C2C2E;border-radius:999px;overflow:hidden;margin:0 auto">
        <div id="nbUpdateBar" style="height:100%;width:0%;background:#D4A574;transition:width .2s linear;border-radius:999px"></div>
      </div>
      <div style="margin-top:18px;font-size:11px;color:#636366">잠시 후 앱이 자동으로 다시 열립니다.</div>
    </div>`;
  document.body.appendChild(o);
}
function hideUpdateOverlay() {
  const o = document.getElementById("nbUpdateOverlay");
  if (o) o.remove();
}

// ==========================================
// Project tabs
// ==========================================
// One window, many fully isolated projects. The server owns each project's
// state; the page just renders whichever one is active, so switching is
// "re-read everything from the server" rather than "remember it in JS" — that
// is what makes cross-contamination structurally impossible.
let projectTabs = [];
let activePid = null;
// The project whose settings / refs / gallery are drawn right now. Usually the
// same as activePid; they part when the server moves the active tab by itself
// (boot restore finishing, a tab an agent opened) — refreshProjects() then
// reloads the screen.
let _shownPid = null;
// >0 while this page is itself switching / opening / making / closing a tab
// (or loading at boot). Those paths reload the screen themselves; a refresh
// landing in the middle must not start a second reload — it read /api/refs
// while the switch was still decoding them and rewrote [Image N] mentions.
let _localTabOps = 0;
let _projSeq = 0;              // only the newest /api/projects answer is applied
let _serverRestoring = false;  // boot restore still running on the server
let _missedMove = false;       // a refresh saw the server move while an op ran
function _beginTabOp() { _localTabOps++; }
function _endTabOp() {
  // Some ops wait on the person (save before close?) — if the server moved
  // the active tab meanwhile (restore ended), catch up once the op is over.
  if (--_localTabOps === 0 && _missedMove) { _missedMove = false; refreshProjects(); }
}
// Fixed palette (mirrors _TAB_COLORS on the server). A free colour picker
// would let the user choose something invisible on the tab background.
const TAB_COLOR_HEX = {
  red: "#E05A5A", orange: "#D4A574", yellow: "#D8C24A", green: "#5AA46B",
  blue: "#5B8FD4", purple: "#9A7BD1", pink: "#D46FA5",
};
const TAB_COLOR_LABEL = {
  "": "없음", red: "빨강", orange: "주황", yellow: "노랑",
  green: "초록", blue: "파랑", purple: "보라", pink: "분홍",
};

// Right-click a tab: colour label, rename, close.
let _tabMenuEl = null;
function hideTabMenu() {
  if (_tabMenuEl) { _tabMenuEl.remove(); _tabMenuEl = null; }
}
function showTabMenu(x, y, p) {
  hideTabMenu();
  const m = document.createElement("div");
  m.className = "tab-menu";
  const swatches = document.createElement("div");
  swatches.className = "tm-colors";
  ["", "red", "orange", "yellow", "green", "blue", "purple", "pink"].forEach(name => {
    const b = document.createElement("button");
    b.className = "tm-swatch" + (p.color === name ? " on" : "") + (name === "" ? " none" : "");
    b.title = TAB_COLOR_LABEL[name];
    if (name) b.style.background = TAB_COLOR_HEX[name];
    b.addEventListener("click", async () => {
      hideTabMenu();
      const r = await api("/api/projects/color", { method: "POST", body: { pid: p.pid, color: name } });
      if (!r.ok) { showToast(r.error || "색 변경 실패", "error"); return; }
      await refreshProjects();
    });
    swatches.appendChild(b);
  });
  m.appendChild(swatches);
  const mk = (label, fn) => {
    const b = document.createElement("button");
    b.className = "tm-item";
    b.textContent = label;
    b.addEventListener("click", () => { hideTabMenu(); fn(); });
    m.appendChild(b);
  };
  mk("이름 변경 (F2)", () => renameProjectPrompt(p.pid, p.name));
  // 이 탭으로 옮겨 가지 않고 이 탭의 팀·프로젝트를 고른다 — 에이전트가 "골라 주세요"
  // 하고 멈춘 탭도 화면을 바꾸지 않고 풀 수 있다.
  if (!PERSONAL) {
    mk(p.billing_confirmed === false ? "팀·프로젝트 고르기… (생성 막힘)" : "팀·프로젝트…",
       () => openBillingModal(p.pid));
  }
  // The Stop button only reaches the visible tab; without this a background
  // batch could only be stopped by switching to it first.
  if (p.generating) {
    mk(`생성 중지 (${p.done}/${p.total})`, async () => {
      await api("/api/stop", { method: "POST", body: { pid: p.pid } });
      showToast(`${p.name} 생성을 중지합니다`, "warn");
      await refreshProjects();
    });
  }
  mk("닫기 (Ctrl+W)", () => closeProjectTab(p.pid));
  document.body.appendChild(m);
  const w = m.offsetWidth, h = m.offsetHeight;
  m.style.left = Math.min(x, window.innerWidth - w - 8) + "px";
  m.style.top = Math.min(y, window.innerHeight - h - 8) + "px";
  _tabMenuEl = m;
}
document.addEventListener("mousedown", (e) => {
  if (_tabMenuEl && !_tabMenuEl.contains(e.target)) hideTabMenu();
});
window.addEventListener("blur", hideTabMenu);

// The tab strip scrolls horizontally, but a vertical wheel does nothing over
// it by default — you had to grab and drag. Map wheel to horizontal scroll,
// and only swallow the event when there is actually something to scroll so a
// short tab bar never eats the page's wheel.
(function setupTabWheel() {
  const bar = document.getElementById("projectTabs");
  if (!bar) return;
  bar.addEventListener("wheel", (e) => {
    const delta = e.deltaY || e.deltaX;
    if (!delta) return;
    if (bar.scrollWidth <= bar.clientWidth) return;
    e.preventDefault();
    bar.scrollLeft += delta;
  }, { passive: false });
})();

async function refreshProjects() {
  const seq = ++_projSeq;
  const d = await api("/api/projects");
  // An older answer arriving after a newer one would put back a stale active tab.
  if (!d.projects || seq !== _projSeq) return;
  // The server moved the active tab on its own. Without a reload the strip
  // highlighted the new tab over the old tab's prompt and gallery — people saw
  // an empty project until they visited another tab and came back.
  const differs = _shownPid !== null && d.active && d.active !== _shownPid;
  if (differs && _localTabOps > 0) _missedMove = true;
  const moved = differs && _localTabOps === 0;
  // Typing still waiting in the debounce belongs to the tab it was typed in;
  // the save reads the form when it fires, so it has to go out before reload.
  if (moved) {
    await flushPendingSettings();
    if (seq !== _projSeq) return;
  }
  const restoreEnded = _serverRestoring && !d.restoring;
  _serverRestoring = !!d.restoring;
  projectTabs = d.projects;
  activePid = d.active;
  renderProjectTabs();
  if (moved && activePid !== _shownPid) await reloadActiveProject();   // asks team/project itself
  else if (restoreEnded && _localTabOps === 0) {                        // held back during restore
    if (!(await askOutsideServers())) promptBillingIfNeeded();
  }
}

// Tab DOM is REUSED across renders, keyed by pid. This used to wipe the strip
// with innerHTML="" on every render — and every finished image triggers a
// render — so the whole bar blinked, hover states dropped, and a drag in
// flight lost the node it was carrying. Now a render only touches what changed.
const _tabEls = new Map();
const TAB_DND = "application/x-nb-tab";
let _tabDragPid = null;        // pid being dragged, or null
let _tabRenderPending = false; // a render arrived mid-drag and was deferred
let _tabScrolledPid = null;

function renderProjectTabs() {
  const bar = document.getElementById("projectTabs");
  if (!bar) return;
  // Never rebuild under a live drag — moving the source node cancels it.
  if (_tabDragPid) { _tabRenderPending = true; return; }

  const live = new Set(projectTabs.map(p => p.pid));
  for (const [pid, el] of [..._tabEls]) {
    if (!live.has(pid)) { el.remove(); _tabEls.delete(pid); }
  }

  let prev = null;
  projectTabs.forEach(p => {
    let tab = _tabEls.get(p.pid);
    if (!tab) { tab = _makeProjectTab(p.pid); _tabEls.set(p.pid, tab); }
    _updateProjectTab(tab, p);
    // Put it in position without recreating anything (insertBefore MOVES).
    const want = prev ? prev.nextSibling : bar.firstChild;
    if (tab !== want) bar.insertBefore(tab, want);
    prev = tab;
  });

  // Scroll to the active tab only when it actually changed, so this never
  // yanks the strip back while the user is scrolling through their tabs.
  if (activePid !== _tabScrolledPid) {
    _tabScrolledPid = activePid;
    const el = _tabEls.get(activePid);
    if (el) setTimeout(() => el.scrollIntoView({ block: "nearest", inline: "nearest" }), 0);
  }
}

function _makeProjectTab(pid) {
  const tab = document.createElement("div");
  tab.className = "proj-tab";
  tab.dataset.pid = pid;
  tab.draggable = true;

  const dot = document.createElement("span"); dot.className = "pt-gen";
  const nm = document.createElement("span"); nm.className = "pt-name";
  const dt = document.createElement("span"); dt.className = "pt-dirty";
  dt.textContent = "*"; dt.title = "저장하지 않은 변경사항";
  // 팀·프로젝트를 안 고른 탭 = 생성이 막힌 탭. 툴팁에만 있던 걸 탭 줄에 띄운다.
  // 누르면 그 탭으로 옮기지 않고 바로 고르는 창이 열린다.
  const bill = document.createElement("span"); bill.className = "pt-bill";
  bill.textContent = "!";
  bill.title = "팀·프로젝트 미설정 — 이 탭은 생성이 막혀 있습니다. 눌러서 고르기";
  bill.addEventListener("click", (e) => { e.stopPropagation(); openBillingModal(pid); });
  // A quick double press on "!" must not also start a rename of the tab.
  bill.addEventListener("dblclick", (e) => { e.stopPropagation(); e.preventDefault(); });
  const bd = document.createElement("span"); bd.className = "pt-badge";
  const x = document.createElement("button"); x.className = "pt-close";
  x.textContent = "×"; x.title = "프로젝트 닫기";
  tab.append(dot, nm, dt, bill, bd, x);

  // Handlers read tab._p, refreshed on every update — capturing the project
  // object here would go stale as soon as its name or dirty flag changed.
  tab.addEventListener("click", (e) => {
    if (e.target.closest(".pt-close")) return;
    switchProject(pid);
  });
  // Double-click renames — renames the actual file, so it does not fork the
  // project the way "save as" does.
  tab.addEventListener("dblclick", (e) => {
    if (e.target.closest(".pt-close") || e.target.closest(".pt-bill")) return;
    e.preventDefault();
    renameProjectPrompt(pid, tab._p ? tab._p.name : "");
  });
  x.addEventListener("click", (e) => { e.stopPropagation(); closeProjectTab(pid); });
  tab.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    if (tab._p) showTabMenu(e.clientX, e.clientY, tab._p);
  });

  tab.addEventListener("dragstart", (e) => {
    e.dataTransfer.setData(TAB_DND, pid);
    e.dataTransfer.effectAllowed = "move";
    _tabDragPid = pid;
    // Applied a frame late: Chromium snapshots the drag ghost during
    // dragstart, and a faded source would make the ghost faded too.
    requestAnimationFrame(() => tab.classList.add("pt-dragging"));
  });
  tab.addEventListener("dragend", () => {
    _tabDragPid = null;
    tab.classList.remove("pt-dragging");
    _paintTabDrop(-1);
    if (_tabRenderPending) { _tabRenderPending = false; renderProjectTabs(); }
  });
  return tab;
}

function _updateProjectTab(tab, p) {
  tab._p = p;
  tab.classList.toggle("active", p.pid === activePid);
  const title = (p.path || p.name) + (p.dirty ? "  (저장 안 됨)" : "");
  // 라벨로 탭을 어지럽히는 대신 툴팁으로 알린다 — 사이드바에 크게 떠 있다.
  // The personal edition has no teams or projects: its tabs never say anything about them.
  const _bill = PERSONAL ? ""
    : p.billing_project_id
    ? "\n" + _billTeamName(p.billing_team_id) + " · " + _billProjectName(p.billing_project_id)
    : "\n팀·프로젝트 미설정 — 이 탭은 생성이 막혀 있습니다";
  if (tab.title !== title + _bill) tab.title = title + _bill;

  const dot = tab.querySelector(".pt-gen");
  dot.style.display = p.generating ? "" : "none";
  if (p.generating) dot.title = `생성 중 (${p.done}/${p.total})`;

  const nm = tab.querySelector(".pt-name");
  if (nm.textContent !== p.name) nm.textContent = p.name;

  tab.querySelector(".pt-dirty").style.display = p.dirty ? "" : "none";
  // Older servers do not send the flag — show nothing rather than guess.
  tab.querySelector(".pt-bill").style.display = p.billing_confirmed === false ? "" : "none";

  const bd = tab.querySelector(".pt-badge");
  const showBadge = p.unseen_done > 0 && p.pid !== activePid;
  bd.style.display = showBadge ? "" : "none";
  if (showBadge) {
    const txt = p.unseen_done > 99 ? "99+" : String(p.unseen_done);
    if (bd.textContent !== txt) bd.textContent = txt;
    bd.title = `이 탭에서 ${p.unseen_done}장 완성됨`;
  }

  const hex = (p.color && TAB_COLOR_HEX[p.color]) || "";
  const border = hex ? "4px solid " + hex : "";
  if (tab.style.borderLeft !== border) {
    tab.style.borderLeft = border;
    tab.style.paddingLeft = hex ? "8px" : "";
  }
}

// ---- Reorder by drag -------------------------------------------------------
// One drop zone for the whole strip instead of per-tab dragenter/dragleave.
// Per-tab listeners fired a `dragleave` every time the pointer crossed into a
// child span (name, ×, badge), so the marker blinked constantly — and because
// a drop always inserted BEFORE the target tab, the last position was
// unreachable. The strip has `flex:1`, so the empty space to the right of the
// tabs is part of it and means "put it at the end".
let _tabDropIdx = -1;

function _tabDropIndexFromX(x) {
  const tabs = [...document.querySelectorAll("#projectTabs .proj-tab")];
  for (let i = 0; i < tabs.length; i++) {
    const r = tabs[i].getBoundingClientRect();
    if (x < r.left + r.width / 2) return i;
  }
  return tabs.length;   // past the midpoint of the last tab => the end
}

function _paintTabDrop(idx) {
  if (idx === _tabDropIdx) return;   // idempotent: no repaint, no blink
  _tabDropIdx = idx;
  const tabs = [...document.querySelectorAll("#projectTabs .proj-tab")];
  tabs.forEach(t => t.classList.remove("pt-over", "pt-over-end"));
  if (idx < 0 || !tabs.length) return;
  if (idx < tabs.length) tabs[idx].classList.add("pt-over");
  else tabs[tabs.length - 1].classList.add("pt-over-end");
}

async function _applyTabDrop(from, idx) {
  const order = projectTabs.map(t => t.pid);
  const cur = order.indexOf(from);
  if (cur < 0 || idx < 0) return;
  if (idx === cur || idx === cur + 1) return;   // dropped where it already sits
  order.splice(cur, 1);
  order.splice(idx > cur ? idx - 1 : idx, 0, from);
  const r = await api("/api/projects/reorder", { method: "POST", body: { order } });
  if (!r.ok) { showToast(r.error || "순서 변경 실패", "error"); return; }
  await refreshProjects();
}

(function setupTabDrag() {
  const bar = document.getElementById("projectTabs");
  if (!bar) return;
  const isTab = (e) => e.dataTransfer && [...e.dataTransfer.types].includes(TAB_DND);
  bar.addEventListener("dragover", (e) => {
    if (!isTab(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    _paintTabDrop(_tabDropIndexFromX(e.clientX));
    // Auto-scroll near the edges — the wheel is not usable mid-drag.
    const r = bar.getBoundingClientRect();
    if (bar.scrollWidth > bar.clientWidth) {
      if (e.clientX - r.left < 44) bar.scrollLeft -= 14;
      else if (r.right - e.clientX < 44) bar.scrollLeft += 14;
    }
  });
  bar.addEventListener("dragleave", (e) => {
    if (e.relatedTarget && bar.contains(e.relatedTarget)) return;  // still inside
    _paintTabDrop(-1);
  });
  bar.addEventListener("drop", async (e) => {
    if (!isTab(e)) return;
    e.preventDefault();
    const from = e.dataTransfer.getData(TAB_DND);
    const idx = _tabDropIndexFromX(e.clientX);
    _paintTabDrop(-1);
    if (from) await _applyTabDrop(from, idx);
  });
})();

// Rename (F2 or double-click the tab). Renames the file itself for a saved
// project; for one that was never saved it just sets the working title.
let _renamePid = null;
function renameProjectPrompt(pid, currentName) {
  _renamePid = pid || activePid;
  const input = document.getElementById("renameProjectName");
  input.value = currentName || "";
  document.getElementById("renameModal").classList.remove("hidden");
  setTimeout(() => { input.focus(); input.select(); }, 50);
}

function closeRenameModal() {
  document.getElementById("renameModal").classList.add("hidden");
  _renamePid = null;
}

async function confirmRenameProject() {
  const name = document.getElementById("renameProjectName").value.trim();
  const pid = _renamePid;
  if (!name || !pid) { closeRenameModal(); return; }
  const r = await api("/api/projects/rename", { method: "POST", body: { pid, name } });
  if (!r.ok) { showToast(r.error || "이름 변경 실패", "error"); return; }
  closeRenameModal();
  await refreshProjects();
  if (pid === activePid) await refreshApiStatus();   // 창 제목도 갱신
  showToast(r.unchanged ? "이름이 같습니다" : `이름 변경: ${r.name}`, "success");
}

// Re-read EVERY project-scoped surface from the server. Anything not reloaded
// here would be the thing that leaks between projects.
// 탭을 열거나 전환했는데 이 탭의 귀속이 아직 확인되지 않았으면 바로 묻는다.
// 생성 버튼을 누를 때까지 미루면, 프롬프트를 다 쓰고 나서야 막히는 꼴이 된다.
// 업데이트 안내 팝업이 떠 있으면 그게 닫힌 뒤에 묻는다. 둘 다 화면 한가운데
// 뜨는 창이라 같이 띄우면 그대로 겹쳐 보인다 — 업데이트 직후 첫 실행에서 매번
// 걸리는 경로다(안내를 먼저 읽게 두는 게 순서상으로도 맞다).
let _billAfterNotes = false;
// 닫기 전에 저장하려고 잠깐 넘어간 탭에는 묻지 않는다 — 곧 닫힐 탭이고, 물으면
// 저장 창 위에 겹쳐 뜬다.
let _closingPid = null;

async function promptBillingIfNeeded() {
  if (PERSONAL) return;              // no teams or projects in the personal edition
  try {
    // Already asking: a second open reset the choice the person was making.
    const bm = document.getElementById("billingModal");
    if (bm && !bm.classList.contains("hidden")) return;
    const pid = activePid;
    if (pid && pid === _closingPid) return;
    const st = await api(pid ? `/api/billing/state?pid=${encodeURIComponent(pid)}` : "/api/billing/state");
    if (!st || !st.ok || st.confirmed) return;
    // 답을 기다리는 사이 탭이 바뀌었으면(빠른 전환·닫기) 지금 화면의 탭이 아니다.
    if (activePid !== pid || (pid && pid === _closingPid)) return;
    const rn = document.getElementById("releaseNotesModal");
    if (rn && !rn.classList.contains("hidden")) { _billAfterNotes = true; return; }
    await openBillingModal();
  } catch (e) { /* 목록 서버가 죽어도 앱은 떠야 한다 */ }
}

async function reloadActiveProject() {
  _shownPid = activePid;     // first, so a refresh landing mid-reload does not start another
  await loadSettings();      // model/aspect/resolution/prompts/naming/output dir
  await refreshRefs();       // reference slots
  await refreshGallery();    // gallery + selection base
  selectedPaths = [];
  selectionAnchor = null;
  _previewPath = null;
  updateSelectionUI();
  await pollLogs();
  await refreshBillingBar();
  if (!(await askOutsideServers())) promptBillingIfNeeded();
}

// The project file names files on a server outside this network (netpath.py). They were not opened - only the user
// can say whether that server is known. True when the project was loaded again (it asks the rest itself).
const _outsideAsked = new Set();
async function askOutsideServers() {
  const pid = activePid;
  if (_serverRestoring || !pid || _confirmResolver) return false;
  const d = await api(`/api/projects/outside?pid=${encodeURIComponent(pid)}`);
  const hosts = (d && d.ok && d.hosts) || [];
  const key = pid + " " + hosts.join(" ");
  if (!hosts.length || _outsideAsked.has(key) || activePid !== pid || _confirmResolver) return false;
  const rn = document.getElementById("releaseNotesModal");
  if (rn && !rn.classList.contains("hidden")) { _billAfterNotes = true; return true; }   // one window at a time
  _outsideAsked.add(key);
  const yes = await askConfirm("바깥 서버의 파일이 들어 있어요",
    `이 프로젝트가 ${hosts.join(", ")} 에 있는 그림이나 폴더를 가리킵니다. 알고 있는 서버일 때만 불러오세요. 모르는 주소라면 불러오지 마세요. 불러오지 않아도 프로젝트 파일에는 그대로 남습니다.`,
    "아는 서버예요, 불러오기", "불러오지 않기");
  if (!yes || activePid !== pid) return false;
  const r = await api("/api/projects/outside", { method: "POST", body: { pid, hosts } });
  if (!r.ok) { showToast(r.error || "불러오지 못했습니다", "error"); return false; }
  showToast(`${r.added}개를 불러왔습니다`, "success");
  await reloadActiveProject();
  return true;
}

async function switchProject(pid) {
  if (pid === activePid) return;
  _beginTabOp();
  try {
    await flushPendingSettings();   // 지금 탭의 미저장 입력을 먼저 확정
    const r = await api("/api/projects/switch", { method: "POST", body: { pid } });
    if (!r.ok) { showToast(r.error || "전환 실패", "error"); return; }
    activePid = r.active;
    await reloadActiveProject();
    await refreshProjects();
  } finally { _endTabOp(); }
}

// Ctrl+Tab / Ctrl+Shift+Tab. Wraps around, and is a no-op with a single tab.
async function cycleProject(dir) {
  if (projectTabs.length < 2) return;
  const i = projectTabs.findIndex(t => t.pid === activePid);
  const next = projectTabs[((i < 0 ? 0 : i) + dir + projectTabs.length) % projectTabs.length];
  if (next) await switchProject(next.pid);
}

async function newProjectTab() {
  _beginTabOp();
  try {
    await flushPendingSettings();
    const r = await api("/api/projects/new", { method: "POST", body: {} });
    if (!r.ok) { showToast(r.error || "새 프로젝트 실패", "error"); return; }
    activePid = r.pid;
    await reloadActiveProject();
    await refreshProjects();
    showToast("새 프로젝트", "success");
  } finally { _endTabOp(); }
}

async function openProjectInTab(filepath) {
  _beginTabOp();
  try {
    await flushPendingSettings();
    const r = await api("/api/projects/open", { method: "POST", body: { filepath } });
    if (!r.ok) { showToast(r.error || "열기 실패", "error"); return false; }
    activePid = r.pid;
    await reloadActiveProject();
    await refreshProjects();
    showToast(r.already_open ? "이미 열려 있는 프로젝트로 이동" : "프로젝트 열기 완료", "success");
    return true;
  } finally { _endTabOp(); }
}

// Closing asks about saving FIRST, then tells the server to drop the tab.
// A tab that is still generating is refused server-side rather than silently
// killing a batch the user is paying for.
async function closeProjectTab(pid) {
  _beginTabOp();
  try { return await _closeProjectTab(pid); } finally { _endTabOp(); }
}

async function _closeProjectTab(pid) {
  await flushPendingSettings();   // 닫기 전에 이 탭의 입력을 확정 (다른 탭으로 새지 않게)
  await refreshProjects();        // dirty 여부를 최신값으로 판단
  const p = projectTabs.find(t => t.pid === pid);
  if (!p) return;
  if (p.generating) {
    showToast("생성 중입니다. Stop 후 닫아주세요.", "warn");
    return;
  }
  const worthSaving = (p.images > 0 || p.dirty) && (p.dirty || !p.saved);
  if (worthSaving) {
    const choice = await askSaveBeforeClose(p.name);
    if (choice === "cancel") return;
    if (choice === "save") {
      const cameFrom = activePid;
      _closingPid = pid;
      try {
        if (activePid !== pid) {
          // A real switch: the form on screen must become THIS tab's before the
          // save reads it. Flipping only the server's active tab (as before) made
          // saveSettings() write the OTHER tab's prompt and settings into the tab
          // being closed — and then into its project file.
          await switchProject(pid);
          if (activePid !== pid) return;   // switch failed -> do not save the wrong form
        }
        const saved = await saveActiveProjectQuiet();
        if (!saved) {
          // 저장 실패·취소 -> 닫지 않음. 저장하려고 넘어왔던 거라면 보던 탭으로 되돌린다
          // (안 그러면 닫으려던 탭 화면에 그대로 남는다).
          if (cameFrom && cameFrom !== pid && projectTabs.some(t => t.pid === cameFrom)) {
            await switchProject(cameFrom);
          }
          return;
        }
      } finally {
        _closingPid = null;
      }
    }
  }
  const r = await api("/api/projects/close", { method: "POST", body: { pid } });
  if (!r.ok) { showToast(r.error || "닫기 실패", "error"); return; }
  // 다른 탭을 닫았을 뿐이면 화면의 탭은 그대로다. 고른 값의 기억도 그대로 둔다.
  const stayed = r.active === activePid;
  const want = _panelWant;
  activePid = r.active;
  await reloadActiveProject();
  if (stayed) _panelWant = want;
  await refreshProjects();
}

// Small 3-way prompt reused by tab close and by the app-close walk.
let _saveAskResolver = null;
function askSaveBeforeClose(name) {
  return new Promise((resolve) => {
    document.getElementById("tabCloseName").textContent = name || "";
    document.getElementById("tabCloseModal").classList.remove("hidden");
    _saveAskResolver = resolve;
  });
}
// Generic yes/no in the app's own DOM. Native confirm() blocks the WebView2
// message loop, which stalls the polling loops behind the dialog.
let _confirmResolver = null;
function askConfirm(title, desc, yesLabel, noLabel) {
  return new Promise((resolve) => {
    document.getElementById("confirmTitle").textContent = title || "";
    document.getElementById("confirmDesc").textContent = desc || "";
    document.getElementById("confirmYesBtn").textContent = yesLabel || "확인";
    document.getElementById("confirmNoBtn").textContent = noLabel || "취소";
    document.getElementById("confirmModal").classList.remove("hidden");
    _confirmResolver = resolve;
  });
}
function answerConfirm(yes) {
  document.getElementById("confirmModal").classList.add("hidden");
  const r = _confirmResolver;
  _confirmResolver = null;
  if (r) r(!!yes);
}

function answerSaveBeforeClose(choice) {
  document.getElementById("tabCloseModal").classList.add("hidden");
  const r = _saveAskResolver;
  _saveAskResolver = null;
  if (r) r(choice);
}

// Save the active project without any dialog when it already has a file.
// Returns true when the project is on disk afterwards.
async function saveActiveProjectQuiet() {
  await saveSettings();
  const info = await api("/api/close-info");
  if (info.current_project) {
    const d = await api("/api/project/save", { method: "POST", body: {} });
    if (d.ok) { showToast(`저장됨: ${d.name || ""}`, "success"); await refreshProjects(); return true; }
    showToast(d.error || "저장 실패", "error");
    return false;
  }
  // Never saved before — needs a name.
  return await new Promise((resolve) => {
    _pendingSaveResolve = resolve;
    openSaveModal(info);
  });
}

// ==========================================
// Settings
// ==========================================
async function loadSettings() {
  const pidAsked = activePid;
  const d = await api("/api/settings");
  if (!d.model) return;
  _panelWant = { ..._PANEL_WANT_EMPTY };   // 이 탭의 값으로 다시 시작한다
  // 개인판: 이 탭이 아틀라스 때문에 붙들고 있던 원래 값(applyModelSpec 이 맞추거나 되돌린다)
  _routeWant = (PERSONAL && d.route_want && typeof d.route_want === "object") ? { ...d.route_want } : {};
  // 이 탭의 레퍼런스 유무로 맞춘다(아틀라스의 편집 목록 · 원본 크기 칸) — 이전 탭의 것으로 먼저 맞추지 않게
  if (typeof d.ref_count === "number") refCount = d.ref_count;
  if (d.vendor_opts) _vendorOpts = { ..._VENDOR_OPTS_START, ...d.vendor_opts };
  _qualityPick = d.quality_chosen === false ? "" : (d.quality || "");
  // 스위치가 켜져 있으면 그 모델에 없는 옛 값을 붙들지 않는다 — 화면과 전송이 시작값으로 맞는다.
  // 직통 목록으로 본다: 아틀라스 목록에 없는 값(gpt-image-2 의 auto)은 지우지 않고 applyModelSpec 이 맞추며 기억한다.
  const _qSpec = MODEL_SPECS[migrateModelId(d.model)] || getModelSpec(d.model);
  if (!_modelPrefs.keep_panel && _qualityPick && _qSpec.showQuality && !(_qSpec.qualities || []).includes(_qualityPick)) _qualityPick = "";
  // Rebuild the dropdown around whatever this project uses. A restored project
  // (or a Load from a gallery card) may reference a model the user has since
  // hidden — setting .value on a missing <option> silently keeps the OLD
  // selection, and every dropdown after it would describe the wrong model.
  rebuildModelSelect(d.model);
  document.getElementById("modelSelect").value = d.model;
  if (d.gif_limits) _gifLimits = d.gif_limits;
  // 저장된 값을 적용하기 전에 모델 스펙으로 드롭다운을 먼저 재구성 — 그래야
  // 저장된 옵션(GPT-2 quality 등)이 <select>에 실제로 존재함.
  applyModelSpec(d.model, {
    aspect: d.aspect,
    resolution: d.resolution,
    count: String(d.count),
    // 고른 적 없는 탭은 "" — applyModelSpec 이 모델 설정의 값으로 시작한다.
    quality: _qualityPick,
    complexity: d.complexity || "high",
    output_format: d.output_format || "png",
    gif_size: d.gif_size,
    gif_frames: d.gif_frames,
    gif_frame_ms: d.gif_frame_ms,
  });
  // The cut-out toggle rides with the project, so a reopened project (or a
  // setup loaded off a gallery card) comes back asking for the same thing.
  // applyModelSpec ran first and has already shown or hidden the row.
  const _bgc = document.getElementById("bgTransparentChk");
  if (_bgc) _bgc.checked = !!d.openai_bg_transparent;
  _syncBgHint();
  // H7: applyModelSpec() above already populated AND selected each dropdown
  // (loaded value, else this model's default). Raw-setting .value here would
  // bypass that fallback and blank out any value the model no longer offers
  // (e.g. an old 2.5-flash project saved at 4K). So we intentionally don't.
  // Restore Custom pixel inputs (raw user values) then re-toggle the wrap.
  const cwEl = document.getElementById("customW"), chEl = document.getElementById("customH");
  if (cwEl) cwEl.value = d.custom_w || 1024;
  if (chEl) chEl.value = d.custom_h || 1024;
  if (typeof toggleCustomWrap === "function") toggleCustomWrap();
  document.getElementById("folderInput").value = d.output_dir;
  document.getElementById("fixedPrompt").value = d.fixed_prompt || "";
  document.getElementById("namingSwitch").checked = d.naming_enabled;
  document.getElementById("namingPrefix").value = d.naming_prefix || "S010";
  document.getElementById("namingDelimiter").value = d.naming_delimiter || "C010";
  document.getElementById("namingIndexPrefix").value = d.naming_index_prefix || "I";
  document.getElementById("namingPadding").value = String(d.naming_padding || 3);
  galleryColumns = d.gallery_columns || 2;
  updateColumnsUI();
  updateNamingControls();
  updateRefLimitHint(d.model);
  const container = document.getElementById("promptSections");
  container.innerHTML = "";
  promptSectionCount = 0;
  (d.prompt_sections?.length ? d.prompt_sections : [""]).forEach(t => addPromptSection(t));
  // Sync fixed prompt highlight (sections are handled inside addPromptSection)
  const fp = document.getElementById("fixedPrompt");
  if (fp && typeof syncPromptHighlight === "function") syncPromptHighlight(fp);
  // 화면이 이제 이 탭의 값이다 — 아틀라스 맞춤 저장(_queueRouteSave)·다시 맞추기는 이 탭일 때만 돈다
  _panelPid = (PERSONAL && d.pid) ? d.pid : pidAsked;
  refreshApiStatus();
}

// The debounced save is bound to the project that was active when it was
// SCHEDULED, not when it fires. Typing in project B and switching within the
// 500ms window used to land B's prompt in project A — the timer fired after
// the switch and wrote into whatever tab was current by then.
let _pendingSavePid = null;
function scheduleSettingsSave() {
  if (settingsDebounce) clearTimeout(settingsDebounce);
  _pendingSavePid = activePid;
  const pid = activePid;
  settingsDebounce = setTimeout(() => {
    settingsDebounce = null;
    _pendingSavePid = null;
    saveSettings({ pid });
  }, 500);
}

// Write a pending edit out NOW, to the project it belongs to. Called before
// anything that changes which project is on screen, so no keystroke is lost
// and none of it leaks into the next project.
async function flushPendingSettings() {
  if (!settingsDebounce) return;
  clearTimeout(settingsDebounce);
  settingsDebounce = null;
  const pid = _pendingSavePid;
  _pendingSavePid = null;
  await saveSettings({ pid });
}

// opts.auto = the app is normalising its own state (not a user edit), so the
// project must NOT become "unsaved" because of it.
async function saveSettings(opts) {
  const sections = [];
  document.querySelectorAll(".prompt-section-box").forEach(el => sections.push(el.value));
  const cx = document.getElementById("complexitySelect");
  const r = await api("/api/settings", { method: "POST", body: {
    auto: !!(opts && opts.auto),
    // Address the project explicitly. A late-firing debounce must not be
    // applied to whichever tab happens to be active when it lands.
    pid: (opts && opts.pid) || activePid || "",
    model: document.getElementById("modelSelect").value,
    aspect: document.getElementById("aspectSelect").value,
    resolution: document.getElementById("resolutionSelect").value,
    quality: _qualityPick,   // 화면 값이 아니라 고른 값 — 위 _qualityPick 설명
    complexity: cx && cx.value ? cx.value : "high",
    vendor_opts: _vendorOpts,
    output_format: document.getElementById("outputFormatSelect").value,
    ...(document.getElementById("gifSizeSelect").value ? {
      gif_size: document.getElementById("gifSizeSelect").value,
      gif_frames: parseInt(document.getElementById("gifFramesSelect").value),
      gif_frame_ms: _gifMs(),
    } : {}),
    custom_w: parseInt(document.getElementById("customW")?.value) || 1024,
    custom_h: parseInt(document.getElementById("customH")?.value) || 1024,
    count: parseInt(document.getElementById("countSelect").value),
    output_dir: document.getElementById("folderInput").value,
    fixed_prompt: document.getElementById("fixedPrompt").value,
    prompt_sections: sections,
    naming_enabled: document.getElementById("namingSwitch").checked,
    naming_prefix: document.getElementById("namingPrefix").value,
    naming_delimiter: document.getElementById("namingDelimiter").value,
    naming_index_prefix: document.getElementById("namingIndexPrefix").value,
    naming_padding: parseInt(document.getElementById("namingPadding").value),
    gallery_columns: galleryColumns,
    ...(PERSONAL ? { route_want: _routeWant } : {}),
  }});
  // no_such_tab: a late save for a tab that has since been closed. The server
  // now refuses it instead of writing it into the tab on screen; there is
  // nothing left to save into, so it is not an error to show.
  if (r && r.ok === false && r.error !== "no_such_tab") {
    // Surface the failure — silent loss of settings is how users end up
    // fighting the UI for 10 minutes before noticing.
    showToast(r.error || "Settings save failed", "error");
  }
}

// ==========================================
// Per-model dropdown spec (GPT Image 2 support)
// ==========================================
// aspects[0] === "auto" is the UI sentinel (shown as "Auto"); its select value
// is the lowercase "auto" the backend keys on. defaultAspect/Resolution are the
// value SELECTED by default and the fallback when a loaded value isn't offered.
// refLimit is the server's get_ref_limit in numbers: the screen asks the server, the
// studio connector reads it from this table before it sends. Keep the two equal.
const MODEL_SPECS = {
  "gemini-2.5-flash-image": {
    aspects: ["auto","1:1","2:3","3:2","3:4","4:3","4:5","5:4","9:16","16:9","21:9"],
    resolutions: ["1K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "1K",
    hint: "10 RPM limit — auto-throttled to ~8 RPM",
    refLimit: 3,
    refHint: "Flash model supports up to 3 reference images.",
  },
  "gemini-3-pro-image": {
    aspects: ["auto","1:1","2:3","3:2","3:4","4:3","4:5","5:4","9:16","16:9","21:9"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "2K",
    hint: "10 RPM limit — auto-throttled to ~8 RPM",
    refLimit: 14,
    refHint: "3rd-gen models support up to 14 reference images.",
  },
  "gemini-3.1-flash-image": {
    aspects: ["auto","1:1","2:3","3:2","3:4","4:3","4:5","5:4","9:16","16:9","21:9","1:4","4:1","1:8","8:1"],
    resolutions: ["512px","1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "2K",
    hint: "10 RPM limit — auto-throttled to ~8 RPM",
    refLimit: 14,
    refHint: "3rd-gen models support up to 14 reference images.",
  },
  // Nano Banana 3 (2026-12). 2.1 과 같은 비율·레퍼런스 14장에 8K 와 투명 배경이 더해졌다(512 없음).
  // 8K 가 맨 위지만 장당 $0.34·몇 분·파일 수십~100MB 라 4K 에서 시작한다(startResolution, 사용자 12/09).
  // 불투명 그림은 PNG 로 받도록 서버가 따로 요청한다(안 하면 JPEG). 생각 단계는 서버가 high 로 고정.
  "gemini-nano-banana-3": {
    aspects: ["auto","1:1","2:3","3:2","3:4","4:3","4:5","5:4","9:16","16:9","21:9","1:4","4:1","1:8","8:1"],
    resolutions: ["1K","2K","4K","8K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    showBackground: true,
    defaultAspect: "16:9", defaultResolution: "4K", startResolution: "4K",
    hint: "Nano Banana 3 — thinking high, up to 8K (8K can take minutes). 10 RPM limit — auto-throttled to ~8 RPM",
    refLimit: 14,
    refHint: "3rd-gen models support up to 14 reference images.",
  },
  // Nano Banana 2.1 (2026-10). NB2 의 후속 — 비율은 NB2 와 같고(1:8 등 확장 포함),
  // 512px 는 없다(API 가 400). 생각 단계는 서버가 high 로 고정한다.
  "gemini-nano-banana-2.1": {
    aspects: ["auto","1:1","2:3","3:2","3:4","4:3","4:5","5:4","9:16","16:9","21:9","1:4","4:1","1:8","8:1"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "2K",
    hint: "Nano Banana 2.1 — thinking high. 10 RPM limit — auto-throttled to ~8 RPM",
    refLimit: 14,
    refHint: "3rd-gen models support up to 14 reference images.",
  },
  "gemini-3.1-flash-lite-image": {
    aspects: ["auto","1:1","2:3","3:2","3:4","4:3","4:5","5:4","9:16","16:9","21:9","1:4","4:1","1:8","8:1"],
    resolutions: ["1K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "1K",
    hint: "Lite — thinking high, low-cost. 1K only (2K/4K unsupported).",
    refLimit: 14,
    refHint: "3rd-gen models support up to 14 reference images.",
  },
  // 5.5 (early access, 2026-11): 5.0 Pro's sizes plus a transparent background on text-to-image and
  // with references. 4K since 2026-11-27 (API up to 8,294,400 px = 3840x2160; sent as exact pixels,
  // there is no "4K" preset - server _SEEDREAM_55_4K). Starts at 4K, the top.
  "seedream-5-5-261028": {
    aspects: ["auto","1:1","4:3","3:4","16:9","9:16","3:2","2:3","21:9","custom"],
    resolutions: ["1K","1.5K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    showBackground: true,
    defaultAspect: "16:9", defaultResolution: "4K",
    hint: "BytePlus Seedream 5.5 - more realistic, steadier edits. 1K/1.5K/2K/4K (4K = 3840x2160 at 16:9), png. Can return a transparent background.",
    refLimit: 10,
    refHint: "Up to 10 reference images. Mention them as 'image 1', 'image 2' in the prompt.",
  },
  // 5.0 Pro / Flash (BytePlus doc 2026-10): 1K / 1.5K / 2K. 1.5K is billed like
  // 1K (Pro's $0.045 tier, Flash's flat $0.018) and looks better.
  "seedream-5-0-pro-260628": {
    aspects: ["auto","1:1","4:3","3:4","16:9","9:16","3:2","2:3","21:9","custom"],
    resolutions: ["1K","1.5K","2K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "2K",
    hint: "BytePlus Seedream 5.0 Pro - high precision. 1K/1.5K/2K, png. 1.5K costs the same as 1K.",
    refLimit: 10,
    refHint: "Up to 10 reference images. Mention them as 'image 1', 'image 2' in the prompt.",
  },
  "seedream-5-0-flash-260915": {
    aspects: ["auto","1:1","4:3","3:4","16:9","9:16","3:2","2:3","21:9","custom"],
    resolutions: ["1K","1.5K","2K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "2K",
    hint: "BytePlus Seedream 5.0 Flash - faster and cheaper than Pro ($0.018/image at any size). 1K/1.5K/2K, png.",
    refLimit: 10,
    refHint: "Up to 10 reference images. Mention them as 'image 1', 'image 2' in the prompt.",
  },
  "seedream-4-5-251128": {
    aspects: ["auto","1:1","4:3","3:4","16:9","9:16","3:2","2:3","21:9","custom"],
    resolutions: ["2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "2K",
    hint: "BytePlus Seedream 4.5 - jpeg. 2K/4K.",
    refLimit: 14,
    refHint: "Up to 14 reference images. Mention them as 'image 1', 'image 2' in the prompt.",
  },
  "gpt-image-2": {
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","21:9","9:21","3:1","1:3","custom"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: true,
    qualities: ["low","medium","high","auto"],
    defaultAspect: "1:1", defaultResolution: "1K", defaultQuality: "high",
    hint: "OpenAI Image API — generation may take up to ~2 min.",
    refLimit: 16,
    refHint: "Auto matches the 1st reference's ratio. [Image N] tags don't work — describe refs in the prompt.",
  },
  // GPT Image 2.5 (2026-09-08). Same size rules as gpt-image-2 to the digit,
  // so the aspect/resolution/custom-pixel machinery is reused untouched. The
  // difference is the quality ladder — xhigh and max above high — and which
  // job each variant is tuned for. Default stays "high": xhigh/max cost more
  // per image, so stepping up is the user's choice, not the default.
  "gpt-image-2.5-flare": {
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","21:9","9:21","3:1","1:3","custom"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: true,
    qualities: ["low","medium","high","xhigh","max","auto"],
    showBackground: true,
    defaultAspect: "1:1", defaultResolution: "1K", defaultQuality: "max",
    hint: "GPT Image 2.5 Fast — quick everyday generation. Starts at max quality.",
    refLimit: 16,
    refHint: "Auto matches the 1st reference's ratio. [Image N] tags don't work — describe refs in the prompt.",
  },
  "gpt-image-2.5-sunburst": {
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","21:9","9:21","3:1","1:3","custom"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: true,
    qualities: ["low","medium","high","xhigh","max","auto"],
    showBackground: true,
    defaultAspect: "1:1", defaultResolution: "1K", defaultQuality: "max",
    hint: "GPT Image 2.5 Heavy — editing precision. Starts at max quality.",
    refLimit: 16,
    refHint: "Auto matches the 1st reference's ratio. [Image N] tags don't work — describe refs in the prompt.",
  },
  // GPT Image 2.6 (2026-11). Everything 2.5 has, measured the same; what it adds
  // here is Complexity, how much it plans before rendering (no extra fee), and
  // GIF and SVG output.
  "gpt-image-2.6-flare": {
    formats: ["png","gif","svg"],
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","21:9","9:21","3:1","1:3","custom"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: true,
    qualities: ["low","medium","high","xhigh","max","auto"],
    showBackground: true,
    complexities: ["low","medium","high"],
    defaultAspect: "1:1", defaultResolution: "1K", defaultQuality: "max", defaultComplexity: "high",
    hint: "GPT Image 2.6 Fast — quick iteration. Starts at max quality.",
    refLimit: 16,
    refHint: "Auto matches the 1st reference's ratio. [Image N] tags don't work — describe refs in the prompt.",
  },
  "gpt-image-2.6-sunburst": {
    formats: ["png","gif","svg"],
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","21:9","9:21","3:1","1:3","custom"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: true,
    qualities: ["low","medium","high","xhigh","max","auto"],
    showBackground: true,
    complexities: ["low","medium","high"],
    defaultAspect: "1:1", defaultResolution: "1K", defaultQuality: "max", defaultComplexity: "high",
    hint: "GPT Image 2.6 Heavy — detailed visual work. Starts at max quality.",
    refLimit: 16,
    refHint: "Auto matches the 1st reference's ratio. [Image N] tags don't work — describe refs in the prompt.",
  },
  // FLUX · Recraft · Ideogram · Muse (2026-12-25, company edition only). The same facts as vendors.py MODELS
  // (tests/t_vendors.py compares the two). opts: which of the extra settings below the grid it has. source: the
  // Resolution menu also offers the first reference's own size. custom: what its Custom pixels must keep to.
  "flux-3.1-image": {
    vendor: "bfl", opts: ["grounding"], source: true,
    custom: { align: 1, min_px: 250000, max_px: 16822272, min_side: 177, max_side: 11600, ratio: 8 },
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","21:9","9:21","2:1","1:2","7:5","5:7","custom"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: true,
    qualities: ["fast","quality"],
    defaultAspect: "16:9", defaultResolution: "2K", startResolution: "2K", defaultQuality: "quality",
    hint: "FLUX 3.1 Image — 4K까지, 레퍼런스 10장. fast는 빠르고 싸고, quality는 더 꼼꼼해요.",
    refLimit: 10,
    refHint: "10장까지. 프롬프트에서 [Image N]으로 가리킬 수 있어요.",
  },
  "recraftv4_1": {
    vendor: "recraft", opts: ["colors","background_color","style_match"],
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","2:1","1:2","14:10","10:14","6:10"],
    resolutions: ["1K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "1K",
    hint: "Recraft V4.1 — 디자인·일러스트용, 1K. 쓸 색을 정해 줄 수 있어요.",
    refLimit: 10,
    refHint: "10장까지. Recraft는 레퍼런스의 그림체만 따라가요 — 무엇을 그릴지는 프롬프트에 적어 주세요.",
  },
  "recraftv4_1_pro": {
    vendor: "recraft", opts: ["colors","background_color","style_match"],
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","2:1","1:2","14:10","10:14","6:10"],
    resolutions: ["2K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "2K",
    hint: "Recraft V4.1 Pro — 디자인·일러스트용, 2K. 쓸 색을 정해 줄 수 있어요.",
    refLimit: 10,
    refHint: "10장까지. Recraft는 레퍼런스의 그림체만 따라가요 — 무엇을 그릴지는 프롬프트에 적어 주세요.",
  },
  "recraftv4_1_vector": {
    vendor: "recraft", opts: ["colors","background_color","style_match"],
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","2:1","1:2","14:10","10:14","6:10"],
    resolutions: ["SVG"],
    showResolution: false,
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "SVG",
    hint: "Recraft V4.1 Vector — 크기를 키워도 깨지지 않는 SVG 파일로 나와요.",
    refLimit: 10,
    refHint: "10장까지. Recraft는 레퍼런스의 그림체만 따라가요 — 무엇을 그릴지는 프롬프트에 적어 주세요.",
  },
  "recraftv4_1_pro_vector": {
    vendor: "recraft", opts: ["colors","background_color","style_match"],
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","2:1","1:2","14:10","10:14","6:10"],
    resolutions: ["SVG"],
    showResolution: false,
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "SVG",
    hint: "Recraft V4.1 Pro Vector — 더 정교한 SVG 파일로 나와요.",
    refLimit: 10,
    refHint: "10장까지. Recraft는 레퍼런스의 그림체만 따라가요 — 무엇을 그릴지는 프롬프트에 적어 주세요.",
  },
  "ideogram-4-6": {
    vendor: "ideogram", opts: ["magic_prompt"], source: true,
    custom: { align: 32, min_px: 65536, max_px: 16777216, min_side: 256, max_side: 8192, ratio: 6 },
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","21:9","9:21","2:1","1:2","custom"],
    resolutions: ["1K","2K","4K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: true,
    qualities: ["low","medium","high"],
    showBackground: true,
    defaultAspect: "16:9", defaultResolution: "2K", startResolution: "2K", defaultQuality: "high",
    hint: "Ideogram 4.6 — 글자가 들어가는 포스터·로고용, 4K까지. 배경을 투명하게 받을 수 있어요.",
    refLimit: 5,
    refHint: "5장까지. 프롬프트에서 [Image N]으로 가리킬 수 있어요.",
  },
  "muse-image-2.0": {
    vendor: "meta", opts: [],
    custom: { align: 1, grid: 16, min_px: 262144, max_px: 4608000, min_side: 256, max_side: 4288, ratio: 4 },
    aspects: ["auto","1:1","3:2","2:3","4:3","3:4","4:5","5:4","16:9","9:16","21:9","9:21","2:1","1:2","custom"],
    resolutions: ["1K","2K"],
    counts: ["1","2","3","4","5","6","7","8","9","10"],
    showQuality: false,
    defaultAspect: "16:9", defaultResolution: "2K", startResolution: "2K",
    hint: "Muse Image 2 — 2K까지, 1K와 2K 값이 같아요. Auto는 레퍼런스가 없으면 크기도 모델이 정해요.",
    refLimit: 10,
    refHint: "10장까지. 프롬프트에서 [Image N]으로 가리킬 수 있어요.",
  },
};
// (Reve 2.1 removed 2026-09-01 — Reve shut down its API service. Old projects
// that still say reve-create are remapped server-side to the default model;
// gallery cards KEEP their Reve badge/label so history stays honest.)

// ==========================================
// Model preferences (which models show + starting resolution per model)
// ==========================================
// App-wide, stored in ~/.nanobanana/prefs.json server-side: survives restarts
// and version updates, and every project tab shares one answer. A project's
// OWN model/resolution still lives in the project — these only shape the
// dropdown and what a model starts on when the user switches to it.
// Derived from MODEL_SPECS, in definition order. Registering a model is ONE
// step — add its spec — and it appears at the bottom of the dropdown and the
// settings modal automatically: visible, starting on its highest quality.
// A second hand-kept list here would be exactly the place a new model gets
// forgotten.
// Menu order. OpenAI and Seedream run newest and heaviest first, so the two models
// of one generation sit together under its SOTA. A model missing from this list
// still shows, at the end of its company's group.
const _MODEL_MENU_ORDER = [
  "gemini-nano-banana-3", "gemini-3-pro-image", "gemini-2.5-flash-image", "gemini-3.1-flash-image",
  "gemini-nano-banana-2.1", "gemini-3.1-flash-lite-image",
  "gpt-image-2.6-sunburst", "gpt-image-2.6-flare",
  "gpt-image-2.5-sunburst", "gpt-image-2.5-flare", "gpt-image-2",
  "seedream-5-5-261028", "seedream-5-0-pro-260628", "seedream-5-0-flash-260915", "seedream-4-5-251128",
  "flux-3.1-image", "recraftv4_1_pro", "recraftv4_1", "recraftv4_1_pro_vector", "recraftv4_1_vector", "ideogram-4-6",
  "muse-image-2.0",
];
const MODEL_ORDER = [..._MODEL_MENU_ORDER.filter(m => MODEL_SPECS[m]), ...Object.keys(MODEL_SPECS).filter(m => !_MODEL_MENU_ORDER.includes(m))];
const MODEL_LABELS = {
  "seedream-5-5-261028": "seedream-5-5",
  "seedream-5-0-pro-260628": "seedream-5-0-pro",
  "seedream-5-0-flash-260915": "seedream-5-0-flash",
  "seedream-4-5-251128": "seedream-4-5",
  "gpt-image-2.5-flare": "gpt-image-2.5 Flare (Fast)",
  "gpt-image-2.5-sunburst": "gpt-image-2.5 Sunburst (Heavy)",
  "gpt-image-2.6-flare": "gpt-image-2.6 Flare (Fast)",
  "gpt-image-2.6-sunburst": "gpt-image-2.6 Sunburst (Heavy)",
  "flux-3.1-image": "flux-3.1",
  "recraftv4_1": "recraft-v4.1",
  "recraftv4_1_pro": "recraft-v4.1 Pro (2K)",
  "recraftv4_1_vector": "recraft-v4.1 Vector (SVG)",
  "recraftv4_1_pro_vector": "recraft-v4.1 Pro Vector (SVG)",
  "ideogram-4-6": "ideogram-4.6",
  "muse-image-2.0": "muse-image-2",
};
// Which company a model belongs to, and the one to reach for at each. A judgement
// call kept in one place so a new release only moves one line here. The mark is the
// app's one accent colour (style.css): the groups already say which company it is.
const MODEL_COMPANIES = [
  { prefix: "gemini-", name: "Google" },
  { prefix: "gpt-image-", name: "OpenAI" },
  { prefix: "seedream-", name: "BytePlus Seedream" },
  { prefix: "flux-", name: "Black Forest Labs" },
  { prefix: "recraftv", name: "Recraft" },
  { prefix: "ideogram-", name: "Ideogram" },
  { prefix: "muse-", name: "Meta" },
];
// What a new tab, New project and Reset Setup start on (app.py _default_model says the same).
const DEFAULT_MODEL = "gemini-nano-banana-3";
function defaultModel() {
  return atlasRoute() && !_atlas?.models?.[DEFAULT_MODEL]?.open ? "gemini-3-pro-image" : DEFAULT_MODEL;
}
const SOTA_MODELS = ["gemini-nano-banana-3", "gpt-image-2.6-sunburst", "seedream-5-5-261028",
  "flux-3.1-image", "recraftv4_1_pro", "ideogram-4-6", "muse-image-2.0"];
function modelCompany(m) {
  return MODEL_COMPANIES.find(c => String(m || "").startsWith(c.prefix)) || null;
}
function isSotaModel(m) {
  return SOTA_MODELS.includes(migrateModelId(m));
}
function modelLabel(m) {
  return (MODEL_LABELS[m] || m) + (isSotaModel(m) ? " ★" : "");
}
let _modelPrefs = { hidden: [], default_res: {}, default_quality: {}, keep_panel: false };
const _readModelPrefs = d => ({ hidden: d.hidden || [], default_res: d.default_res || {}, default_quality: d.default_quality || {}, keep_panel: !!d.keep_panel });

async function loadModelPrefs() {
  try {
    const d = await api("/api/model-prefs");
    if (d && d.ok) _modelPrefs = _readModelPrefs(d);
  } catch (e) { /* 못 읽으면 아무것도 숨기지 않는다 — 기능이 죽는 쪽보다 낫다 */ }
}

// Rebuild #modelSelect from MODEL_ORDER minus the hidden ones. `keepModel` is
// always included even when hidden (tagged), so a project that still uses a
// hidden model keeps working — hiding is a dropdown filter, never a ban.
function rebuildModelSelect(keepModel) {
  const sel = document.getElementById("modelSelect");
  if (!sel) return;
  const keep = migrateModelId(keepModel || sel.value);
  const hidden = new Set(_modelPrefs.hidden || []);
  let ids = MODEL_ORDER.filter(m => !hidden.has(m) || m === keep);
  if (!ids.length) ids = MODEL_ORDER.slice();          // 방어: 전부 숨겨졌으면 무시
  sel.innerHTML = "";
  // One group per company, in MODEL_ORDER, so the menu answers "which one do I use at
  // Google / OpenAI / Seedream" at a glance.
  const groups = new Map();
  ids.forEach(m => {
    const co = modelCompany(m);
    const key = co ? co.name : "";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(m);
  });
  [...MODEL_COMPANIES.map(c => c.name), ""].filter(name => groups.has(name)).forEach(name => {
    let parent = sel;
    if (name) {
      parent = document.createElement("optgroup");
      parent.label = name;
      sel.appendChild(parent);
    }
    groups.get(name).forEach(m => {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = modelLabel(m) + (hidden.has(m) ? " (숨김)" : "");
      const lock = PERSONAL ? _modelLock(m) : _vendorLock(m);
      if (lock) { opt.disabled = true; opt.textContent += " — " + lock; }
      if (isSotaModel(m)) opt.className = "model-sota";
      parent.appendChild(opt);
    });
  });
  if (ids.includes(keep)) sel.value = keep;
  // A closed <select> doesn't take its option's colour, so carry it over; otherwise
  // the mark would vanish the moment a SOTA model is actually picked.
  sel.classList.toggle("model-sota", isSotaModel(sel.value));
}

// What a model starts on when the user switches TO it. The user's per-model
// choice wins when it is valid for that model; otherwise the highest quality
// (the v2026-08-05 rule that fixed "4K 모델인데 하위 화질에 갇힘"). A loaded
// project's own stored resolution always beats this — load paths pass explicit
// values, and this only fills the gaps.
// `from`: 불러온 값이 이 모델에 없을 때 그 값. 스위치를 끈 사람에겐 꺼 둔 시작 화질을 쓰지 않고
// 가장 가까운 값으로 맞춘다.
function preferredResolution(model, from) {
  const spec = getModelSpec(model);
  if (_modelPrefs.keep_panel) {
    return _nearestByRank(_resolutionsOf(spec), from || _panelWant.resolution, _RES_RANK) || startResolution(spec);
  }
  const pref = (_modelPrefs.default_res || {})[migrateModelId(model)];
  if (pref && (spec.resolutions || []).includes(pref)) return pref;
  return startResolution(spec);
}

// What a model starts on when the user switches TO it — its own top tier, the
// same rule resolution follows. This has to be passed explicitly: with no
// preferred value repopulateSelect keeps whatever the previous model was
// showing, so arriving at 2.5 from gpt-image-2 (which stops at high) would sit
// on high and hide the very tiers the model was picked for. A loaded project
// still wins — load paths pass their stored quality.
function preferredQuality(model) {
  return _qualityStart(model, getModelSpec(model));
}

// preferredQuality's rule on a given spec (the direct one or Atlas's cut of it).
function _qualityStart(model, spec) {
  const list = spec.qualities || [];
  if (_modelPrefs.keep_panel && _qualityPick) {
    const q = _nearestByRank(list, _qualityPick, _QUALITY_RANK);
    if (q) return q;
  }
  // 모델 설정의 시작 Quality. 스위치를 껐거나 안 정했으면 그 모델의 맨 위 — 서버의 openai_start_quality 와 같은 규칙.
  const pref = _modelPrefs.keep_panel ? "" : (_modelPrefs.default_quality || {})[migrateModelId(model)];
  if (pref && list.includes(pref)) return pref;
  const d = spec.defaultQuality;
  if (d && list.includes(d)) return d;
  return list.length ? list[list.length - 1] : undefined;
}

// 모델 설정의 스위치를 끈 사람의 방식: Ratio·Count 처럼 패널 값이 모델을 따라가지 않는다.
// 사람이 고른 값을 화면 값과 따로 둔다 — 4K 로 쓰다 4K 없는 모델에서 2K 가 됐어도, 4K 되는
// 모델로 돌아오면 4K 로 돌아와야 "한 해상도로 고정" 이다. 탭·프로젝트를 다시 읽으면 비운다.
const _PANEL_WANT_EMPTY = Object.freeze({ resolution: null, complexity: null });
let _panelWant = { ..._PANEL_WANT_EMPTY };
// 이 탭에서 사람이 고른 Quality. "" = 고른 적 없음 → 모델 설정의 시작값을 쓴다.
// 화면 값과 따로 둔다: 시작값으로 채운 걸 저장하면 고른 값이 되어 버리고, 모델에 없어 옮겨 보여 준
// 값을 저장하면 고른 값이 낮아진다. 그래서 서버에도 이 값만 보낸다.
let _qualityPick = "";
const _QUALITY_RANK = { low: 0, medium: 1, high: 2, xhigh: 3, max: 4, fast: 0, quality: 4 };  // fast | quality: FLUX

// 그 값이 있으면 그 값, 없으면 가장 가까운 값. 같은 거리면 높은 쪽 (1K 가 없으면 2K).
function _nearestByRank(list, want, ranks) {
  if (list.includes(want)) return want;
  const r = ranks[want];
  if (r === undefined) return null;
  let best = null, gap = Infinity, bestRank = -1;
  for (const v of list) {
    const k = ranks[v];
    if (k === undefined) continue;
    const g = Math.abs(k - r);
    if (g < gap || (g === gap && k > bestRank)) { gap = g; best = v; bestRank = k; }
  }
  return best;
}

// 모델을 바꾸기 직전의 패널 값을 잡아 둔다. Complexity 칸은 숨겨진 모델에서도 이 탭의 값을
// 들고 있으므로(_holdHidden) 그대로 읽으면 된다. Quality 는 _qualityPick 이 따로 맡는다.
function _rememberPanel() {
  [["resolution", "resolutionSelect"], ["complexity", "complexitySelect"]].forEach(([key, selId]) => {
    if (!_panelWant[key]) _panelWant[key] = document.getElementById(selId).value;
  });
}

// 칸이 없는 모델이어도 이 탭의 값을 들고 있는다. saveSettings 가 숨은 칸도 함께 보내므로, 안 그러면
// 다른 탭에서 쓰던 값이 이 탭에 저장된다.
function _holdHidden(selId, value) {
  const sel = document.getElementById(selId);
  if (!sel || !value) return;
  if (![...sel.options].some(o => o.value === value)) {
    const o = document.createElement("option");
    o.value = value;
    o.textContent = value;
    sel.appendChild(o);
  }
  sel.value = value;
}

// The app's name for Gemini's 512 tier is "512px" (NOT "0.5K" — 0.5K returns 400). The
// server sends the API's documented "512" (app.py _gemini_wire_size).
// v2026-06-12 01/02 shipped the wrong "0.5K" token; migrate it back here.
const _RES_MIGRATIONS = { "0.5K": "512px" };
function migrateResolution(r) { return _RES_MIGRATIONS[r] || r; }

// 옛 -preview 이름이 들어오면 자동 치환.
const _MODEL_ID_MIGRATIONS = {
  "gemini-3-pro-image-preview":     "gemini-3-pro-image",
  "gemini-3.1-flash-image-preview": "gemini-3.1-flash-image",
};
function migrateModelId(m) {
  return _MODEL_ID_MIGRATIONS[m] || m;
}

// Short human-readable model name for gallery cards (the color badge only tells
// the provider V/S/G/D, not which exact model made the image).
const _MODEL_SHORT = {
  "gemini-3-pro-image": "Gemini 3 Pro",
  "gemini-3.1-flash-image": "Gemini 3.1 Flash",
  "gemini-nano-banana-3": "Nano Banana 3",
  "gemini-nano-banana-2.1": "Nano Banana 2.1",
  "gemini-3.1-flash-lite-image": "Gemini 3.1 Lite",
  "gemini-2.5-flash-image": "Gemini 2.5 Flash",
  "gpt-image-2": "GPT Image 2",
  "gpt-image-2.5-flare": "GPT Image 2.5 Flare",
  "gpt-image-2.5-sunburst": "GPT Image 2.5 Sunburst",
  "gpt-image-2.6-flare": "GPT Image 2.6 Flare",
  "gpt-image-2.6-sunburst": "GPT Image 2.6 Sunburst",
  "seedream-5-5-261028": "Seedream 5.5",
  "seedream-5-0-pro-260628": "Seedream 5 Pro",
  "seedream-5-0-flash-260915": "Seedream 5 Flash",
  "seedream-4-5-251128": "Seedream 4.5",
  "flux-3.1-image": "FLUX 3.1",
  "recraftv4_1": "Recraft V4.1",
  "recraftv4_1_pro": "Recraft V4.1 Pro",
  "recraftv4_1_vector": "Recraft V4.1 Vector",
  "recraftv4_1_pro_vector": "Recraft V4.1 Pro Vector",
  "ideogram-4-6": "Ideogram 4.6",
  "muse-image-2.0": "Muse Image 2",
  "reve-create": "Reve 2.1",
};
function _shortModel(m) {
  if (!m) return "";
  return _MODEL_SHORT[migrateModelId(m)] || m;
}
function _itemModel(item) {
  return item.model || (item.generation_settings && item.generation_settings.model) || "";
}

// ---- FLUX · Recraft · Ideogram: the settings only they have (2026-12-25) ----
// One object per tab, the same keys as the server's vendors.default_opts. It keeps its values on other models
// (they send only what they take), so going to GPT and back does not lose the chosen colours.
const _VENDOR_OPTS_START = Object.freeze({ grounding: "off", magic_prompt: false, colors: [], background_color: "", style_match: "flexible" });
const VENDOR_COLORS_MAX = 10;
let _vendorOpts = { ..._VENDOR_OPTS_START };
let _vendorState = null;        // {vendors: {bfl, recraft, ideogram, meta: dot}, others: any other key is here}

// No key for that company yet: the models are listed but cannot be picked. Said only once this PC has its keys -
// before that (waiting for approval, starting up) nothing works and the banner says why.
function _vendorLock(m) {
  const v = (MODEL_SPECS[m] || {}).vendor;
  return v && _vendorState && _vendorState.others && _vendorState.vendors[v] === "disconnected" ? "키 준비 중" : "";
}

function _syncVendorDots(d) {
  if (!d.vendors) return;
  Object.keys(d.vendors).forEach(v => {
    const dot = document.getElementById(v + "Dot");
    if (dot) dot.className = "dot " + d.vendors[v];
  });
  if (PERSONAL) return;                                  // the locks there come from my keys (_modelLock)
  const now = { vendors: d.vendors, others: [d.vertex, d.studio, d.openai, d.seedream].some(x => x === "connected") };
  const locks = () => Object.keys(MODEL_SPECS).filter(_vendorLock).join();
  const before = locks();
  _vendorState = now;
  if (locks() !== before) rebuildModelSelect();
}

// What the Resolution menu lists: the spec's tiers, and the first reference's own size when there is one.
function _resolutionsOf(spec) {
  return spec.source && (refCount || 0) > 0 ? [...spec.resolutions, "source"] : (spec.resolutions || []);
}
function sourceSizeActive() {
  return document.getElementById("resolutionSelect").value === "source" && !customSizeActive();
}

// A reference came or went: "원본 크기" is there only with one, and so is Recraft's style setting.
function _syncRefSettings() {
  if (_panelPid !== activePid) return;                   // mid tab switch: loadSettings does it for the new tab
  const model = document.getElementById("modelSelect").value;
  const spec = getModelSpec(model);
  if (!spec.vendor) return;
  _syncVendorUI();
  const sel = document.getElementById("resolutionSelect");
  const list = _resolutionsOf(spec);
  if ([...sel.options].map(o => o.value).join() === list.join()) return;
  const was = sel.value;
  repopulateSelect("resolutionSelect", list, was, preferredResolution(model, was));
  toggleCustomWrap();
  if (sel.value !== was) {
    showToast(`레퍼런스가 없어 원본 크기 대신 ${sel.value}로 바꿨어요`, "warn");
    saveSettings();
  }
}

function setVendorOpt(key, value) {
  _vendorOpts = { ..._vendorOpts, [key]: value };
  _syncVendorUI();
  saveSettings();
}

// Which of the settings this model has, and their values.
function _syncVendorUI() {
  const has = new Set(getModelSpec(document.getElementById("modelSelect").value).opts || []);
  const show = (id, on) => { document.getElementById(id).style.display = on ? "" : "none"; };
  show("groundingWrap", has.has("grounding"));
  show("styleMatchWrap", has.has("style_match") && (refCount || 0) > 0);
  show("magicPromptRow", has.has("magic_prompt"));
  show("colorsRow", has.has("colors"));
  document.getElementById("groundingSelect").value = _vendorOpts.grounding;
  document.getElementById("styleMatchSelect").value = _vendorOpts.style_match;
  document.getElementById("magicPromptChk").checked = _vendorOpts.magic_prompt;
  document.getElementById("magicPromptHint").style.display = _vendorOpts.magic_prompt ? "" : "none";
  const colors = _vendorOpts.colors;
  _drawColors(document.getElementById("colorChips"), colors,
    { max: VENDOR_COLORS_MAX, title: "그림에 쓸 색", add: "그림에 쓸 색 추가", empty: "안 고르면 알아서 정해요" }, list => setVendorOpt("colors", list));
  _drawColors(document.getElementById("bgColorChips"), _vendorOpts.background_color ? [_vendorOpts.background_color] : [],
    { max: 1, title: "배경색", add: "배경색 고르기", empty: "안 고르면 알아서 정해요", hex: true }, list => setVendorOpt("background_color", list[0] || ""));
}

const _svgIcon = (d, size = 14, w = 2) => `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;

// One line of the colour field: a square per colour, "+", and a few words while it is empty.
// field: {max, title (what the picker is called), add (the + button), empty (the words), hex (show the code too)}
function _drawColors(box, colors, field, onChange) {
  box._field = { ...field, colors, onChange };
  if (box.dataset.drawn !== colors.join() + "|") {
    box.dataset.drawn = colors.join() + "|";
    const button = (cls, title, inside, onClick) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = cls;
      b.title = title;
      b.setAttribute("aria-label", title);
      b.innerHTML = inside;
      b.addEventListener("click", onClick);
      return b;
    };
    const nodes = colors.map((c, n) => {
      const chip = document.createElement("span");
      chip.className = "color-chip";
      const sw = button("color-swatch", c.toUpperCase() + " 바꾸기", "", () => _openColorPop(box, n));
      sw.style.background = c;
      chip.append(sw, button("color-del", c.toUpperCase() + " 빼기", _svgIcon('<path d="M6 6l12 12M18 6L6 18"/>', 8, 4), () => {
        _closeColorPop();
        onChange(colors.filter((_, k) => k !== n));
      }));
      return chip;
    });
    if (colors.length < field.max) {
      nodes.push(button("color-add", field.add, _svgIcon('<path d="M12 5v14M5 12h14"/>', 12, 2.5), () => _openColorPop(box, colors.length)));
    }
    const words = !colors.length ? field.empty : field.hex ? colors[0].toUpperCase() : "";
    if (words) {
      const note = document.createElement("span");
      note.className = "color-note";
      note.textContent = words;
      nodes.push(note);
    }
    box.replaceChildren(...nodes);
  }
  if (_colorPop && _colorPop.box === box) _syncColorPop();
}

// ---- The colour picker (the browser's own does not look like this app) ----
// It writes straight into the field: the first touch adds the colour, everything after changes that same one, and
// closing keeps it. Only a finished move is saved; while dragging just the square follows.
const _COLOR_PRESETS = [
  ["#ffffff", "흰색"], ["#f5ecd9", "크림"], ["#9a9aa0", "회색"], ["#1a1a1a", "검정"], ["#7a4a2b", "갈색"], ["#e5383b", "빨강"], ["#f77f00", "주황"], ["#ffd23f", "노랑"],
  ["#9bc53d", "연두"], ["#2a9d5c", "초록"], ["#1fa6a2", "청록"], ["#5bc0eb", "하늘"], ["#2563eb", "파랑"], ["#1d2f6f", "남색"], ["#7b4fd6", "보라"], ["#f472a6", "분홍"],
];
let _colorPop = null;           // {el, box, at: which colour (= how many there are: a new one), pid, want, h, s, v, y}

function _hsvToHex(h, s, v) {
  const f = n => { const k = (n + h / 60) % 6; return Math.round(255 * (v - v * s * Math.max(0, Math.min(k, 4 - k, 1)))); };
  return "#" + [f(5), f(3), f(1)].map(x => x.toString(16).padStart(2, "0")).join("");
}
function _hexToHsv(hex) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
  const v = Math.max(r, g, b), d = v - Math.min(r, g, b);
  const h = !d ? 0 : v === r ? ((g - b) / d + 6) % 6 : v === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [h * 60, v ? d / v : 0, v];
}
const _isLight = hex => [.299, .587, .114].reduce((sum, k, i) => sum + k * parseInt(hex.slice(i * 2 + 1, i * 2 + 3), 16), 0) > 150;
// "f50", "#FF5500 " -> "#ff5500"; "" when it is not a colour
function _readHex(text) {
  const t = String(text).trim().replace(/^#/, "").toLowerCase();
  return /^[0-9a-f]{6}$/.test(t) ? "#" + t : /^[0-9a-f]{3}$/.test(t) ? "#" + [...t].map(x => x + x).join("") : "";
}

function _openColorPop(box, at) {
  const same = _colorPop && _colorPop.box === box && _colorPop.at === at;
  _closeColorPop();
  if (same) return;             // the same square again: close
  const f = box._field, el = document.createElement("div");
  el.className = "cpop";
  el.tabIndex = -1;
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-label", f.title);
  el.innerHTML = `
    <div class="cpop-presets">${_COLOR_PRESETS.map(([c, name]) => `<button type="button" data-c="${c}" title="${name}" aria-label="${name}" style="background:${c};color:${_isLight(c) ? "#1c1c1e" : "#fff"}">${_svgIcon('<path d="M5 13l4 4L19 7"/>', 12, 3)}</button>`).join("")}</div>
    <div class="cpop-sv" tabindex="0" role="slider" aria-label="진하기와 밝기" aria-valuenow="0"><i></i></div>
    <input class="cpop-hue" type="range" min="0" max="359" step="1" aria-label="색상">
    <div class="cpop-foot">
      <span class="cpop-now"></span>
      <input type="text" maxlength="9" spellcheck="false" autocomplete="off" placeholder="#FF5500" aria-label="색 코드">
      <button type="button" class="cpop-tool drop" title="화면에서 색 찍기" aria-label="화면에서 색 찍기">${_svgIcon('<path d="M13 7l4 4M4 20l1-4 9-9 3 3-9 9-4 1zM15 6l2-2a2 2 0 0 1 3 3l-2 2"/>')}</button>
      <button type="button" class="cpop-tool del" title="이 색 빼기" aria-label="이 색 빼기">${_svgIcon('<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>')}</button>
    </div>`;
  const has = f.colors[at];
  const [h, s, v] = _hexToHsv(has || "#e0702f");
  const p = _colorPop = { el, box, at, pid: activePid, want: f.colors.join(), h, s, v };
  const sv = el.querySelector(".cpop-sv"), hue = el.querySelector(".cpop-hue"), hex = el.querySelector("input[type=text]");

  const jump = c => { [p.h, p.s, p.v] = _hexToHsv(c); return _pickColor(c); };
  el.querySelector(".cpop-presets").addEventListener("click", e => {
    const b = e.target.closest("button");
    if (b && !b.classList.contains("used")) jump(b.dataset.c);
  });

  const move = e => {
    const r = sv.getBoundingClientRect(), in01 = x => Math.max(0, Math.min(1, x));
    p.s = in01((e.clientX - r.left) / r.width);
    p.v = 1 - in01((e.clientY - r.top) / r.height);
  };
  const now = () => _hsvToHex(p.h, p.s, p.v);
  sv.addEventListener("pointerdown", e => {
    if (e.button || p.drag) return;
    sv.setPointerCapture(e.pointerId);
    p.drag = true;
    move(e);
    _pickColor(now());
  });
  sv.addEventListener("pointermove", e => { if (p.drag) { move(e); _paintColorPop(); } });
  const drop = () => { if (p.drag) { p.drag = false; _pickColor(now()); } };
  sv.addEventListener("pointerup", drop);
  sv.addEventListener("pointercancel", drop);
  sv.addEventListener("keydown", e => {
    const by = e.shiftKey ? .1 : .01, d = { ArrowLeft: [-by, 0], ArrowRight: [by, 0], ArrowUp: [0, by], ArrowDown: [0, -by] }[e.key];
    if (!d) return;
    e.preventDefault();
    p.s = Math.max(0, Math.min(1, p.s + d[0]));
    p.v = Math.max(0, Math.min(1, p.v + d[1]));
    _pickColor(now());
  });
  hue.addEventListener("input", () => { p.h = Number(hue.value); _paintColorPop(); });
  hue.addEventListener("change", () => _pickColor(now()));

  hex.addEventListener("focus", () => hex.select());
  hex.addEventListener("input", () => { const c = _readHex(hex.value); if (c && hex.value.replace(/[#\s]/g, "").length === 6) jump(c); });
  hex.addEventListener("blur", () => { if (_colorPop === p) _paintColorPop(); });
  const typed = () => {
    if (!hex.value.trim()) return true;
    const c = _readHex(hex.value);
    if (c && jump(c)) return true;
    showToast(c ? "이미 넣은 색이에요" : "색 코드는 #FF5500처럼 적어 주세요", "warn");
    return false;
  };

  const dropper = el.querySelector(".drop");
  dropper.hidden = !window.EyeDropper;
  dropper.addEventListener("click", async () => {
    let c = "";
    p.dropping = true;
    try { c = _readHex((await new EyeDropper().open()).sRGBHex); }
    catch (e) { if (e.name !== "AbortError") showToast("화면에서 색을 찍지 못했어요", "warn"); }
    p.dropping = false;
    if (c && _colorPop === p && !jump(c)) showToast("이미 넣은 색이에요", "warn");
  });
  el.querySelector(".del").addEventListener("click", () => {
    const { colors, onChange } = box._field;
    _closeColorPop();
    onChange(colors.filter((_, k) => k !== p.at));
  });
  // The app's own keys (Enter = Generate, Escape = clear the selection) stay out of it.
  el.addEventListener("keydown", e => {
    e.stopPropagation();
    if (e.key === "Escape" || (e.key === "Enter" && !e.isComposing && !e.target.closest("button") && (e.target !== hex || typed()))) {
      e.preventDefault();
      const back = p.at;
      _closeColorPop();
      (box.querySelectorAll(".color-swatch, .color-add")[back] || box.querySelector("button"))?.focus();
    }
  });
  document.body.appendChild(el);
  _syncColorPop();
  el.focus({ preventScroll: true });
}

function _closeColorPop() {
  if (!_colorPop) return;
  const { el, box } = _colorPop;
  _colorPop = null;
  el.remove();
  box.querySelectorAll(".on").forEach(x => x.classList.remove("on"));
}

// false: another square already has this colour, so nothing changed
function _pickColor(hex) {
  const p = _colorPop, { colors, onChange } = p.box._field;
  const free = !colors.some((c, k) => c === hex && k !== p.at);
  if (free && colors[p.at] !== hex) {
    const list = p.at < colors.length ? colors.map((c, k) => (k === p.at ? hex : c)) : [...colors, hex];
    p.want = list.join();
    onChange(list);             // redraws the field, which comes back through _syncColorPop
  } else if (!free && colors[p.at]) {
    [p.h, p.s, p.v] = _hexToHsv(colors[p.at]);          // the picker goes back to the colour this square still has
  }
  if (_colorPop === p) _paintColorPop();
  return free;
}

// The field was drawn again: by the picker itself, or because the colours are other ones now (tab, model, Load) - then
// it has nothing left to edit.
function _syncColorPop() {
  const p = _colorPop, f = p.box._field;
  if (p.pid !== activePid || p.want !== f.colors.join() || !p.box.offsetParent) { _closeColorPop(); return; }
  p.box.querySelectorAll(".color-swatch, .color-add").forEach((b, k) => b.classList.toggle("on", k === p.at));
  p.el.querySelector(".del").hidden = p.at >= f.colors.length;
  p.el.querySelectorAll(".cpop-presets button").forEach(b => b.classList.toggle("used", f.colors.includes(b.dataset.c)));
  // Under the whole field, so the squares stay in sight; above it when there is no room. Always from the first square
  // on: adding one colour after another, the picker stays where it is.
  const at = (p.box.querySelectorAll(".color-swatch, .color-add")[p.at] || p.box).getBoundingClientRect();
  const field = p.box.closest(".colors-box").getBoundingClientRect(), w = p.el.offsetWidth, h = p.el.offsetHeight;
  const left = Math.max(8, Math.min(p.box.getBoundingClientRect().left - 12, innerWidth - w - 8));
  const below = field.bottom + 6 + h <= innerHeight - 8;
  const top = below ? field.bottom + 6 : Math.max(8, field.top - 6 - h);
  p.y = field.top;
  p.el.style.left = left + "px";
  p.el.style.top = top + "px";
  p.el.style.transformOrigin = `${at.left + at.width / 2 - left}px ${below ? "0" : "100%"}`;
  _paintColorPop();
}

function _paintColorPop() {
  const { el, box, at, h, s, v, drag } = _colorPop;
  const hex = _hsvToHex(h, s, v), text = el.querySelector("input[type=text]"), sv = el.querySelector(".cpop-sv");
  const isNew = at >= box._field.colors.length;
  el.style.setProperty("--hue", `hsl(${h} 100% 50%)`);
  sv.firstElementChild.style.cssText = `left:${s * 100}%;top:${(1 - v) * 100}%;background:${hex}`;
  sv.setAttribute("aria-valuetext", hex.toUpperCase());
  el.querySelector(".cpop-hue").value = Math.round(h) % 360;
  el.querySelector(".cpop-now").style.background = hex;
  if (document.activeElement !== text) text.value = isNew ? "" : hex.toUpperCase();
  const sw = box.querySelectorAll(".color-swatch")[at];
  if (sw) sw.style.background = drag || document.activeElement === el.querySelector(".cpop-hue") ? hex : box._field.colors[at];
}

document.addEventListener("pointerdown", e => {
  if (_colorPop && !_colorPop.dropping && !_colorPop.el.contains(e.target) && !e.target.closest(".color-swatch, .color-add")) _closeColorPop();
}, true);
// Closed once its field has really moved from where the picker was put (the panel was scrolled).
document.addEventListener("scroll", () => {
  if (_colorPop && Math.abs(_colorPop.box.closest(".colors-box").getBoundingClientRect().top - _colorPop.y) > 2) _closeColorPop();
}, true);
window.addEventListener("resize", () => _closeColorPop());

// Any W x H -> the nearest size the model takes. The same arithmetic as vendors.py fit_custom, which decides on send.
function _vendorFitCustom(w, h, rule) {
  const a = rule.align, r = rule.ratio, g = rule.grid || 1;
  const px = (x, y) => Math.ceil(x / g) * g * Math.ceil(y / g) * g;     // the pixels the company counts
  const w0 = Math.max(1, Math.round(Number(w) || 0)), h0 = Math.max(1, Math.round(Number(h) || 0));
  let fw = w0, fh = h0;
  if (fw > r * fh) fh = fw / r;
  else if (fh > r * fw) fw = fh / r;
  const scale = s => { fw *= s; fh *= s; };
  if (Math.max(fw, fh) > rule.max_side) scale(rule.max_side / Math.max(fw, fh));
  if (fw * fh > rule.max_px) scale(Math.sqrt(rule.max_px / (fw * fh)));
  while (g > 1 && px(Math.floor(fw + 0.5), Math.floor(fh + 0.5)) > rule.max_px) scale(0.9995);   // both sides, so the shape stays
  if (Math.min(fw, fh) < rule.min_side) scale(rule.min_side / Math.min(fw, fh));
  if (fw * fh < rule.min_px) scale(Math.sqrt(rule.min_px / (fw * fh)));
  let iw = Math.floor(fw / a + 0.5) * a, ih = Math.floor(fh / a + 0.5) * a;
  for (let n = 0; n < 64; n++) {
    if (px(iw, ih) > rule.max_px || Math.max(iw, ih) > rule.max_side) {
      if (iw >= ih) iw -= a; else ih -= a;
    } else if (Math.min(iw, ih) < rule.min_side || px(iw, ih) < rule.min_px || Math.max(iw, ih) > r * Math.min(iw, ih)) {
      if (iw <= ih) iw += a; else ih += a;
    } else break;
  }
  const notes = [];
  if (iw !== w0 || ih !== h0) {
    notes.push(Math.abs(iw - w0) < a && Math.abs(ih - h0) < a ? `${a}배수 정렬` : "모델이 받는 크기로 조정");
  }
  return { w: iw, h: ih, notes };
}

// ---- Personal edition: Atlas Cloud, one key for every model (2026-12-09) ----
// In Atlas mode the panel offers only what Atlas takes for the model: the direct spec ∩ Atlas's public list
// (server /api/personal/atlas). What is shown is what is sent - a value Atlas does not take is never swapped
// for another on the way out, so the menus must not offer it. A value the person chose that Atlas does not
// take is kept in _routeWant (and in the tab) while the panel shows the nearest one; it comes back when it
// can (direct mode, another resolution, another model).
let _atlas = null;              // {route, fetched_at, models: {app model: {open, why, t2i, edit}}}
let _route = "direct";          // "direct" | "atlas" - the personal edition's switch (server-side, app-wide)
let _routeWant = {};            // {resolution?, aspect?, output_format?}: chosen, while Atlas shows another
let _atlasEditShown = false;    // the panel was fitted to the edit list (references) - refs change -> refit
let _panelPid = null;           // the tab whose values the panel holds (set when loadSettings has filled it)
const _ROUTE_FIELD_NAME = { resolution: "해상도", aspect: "비율", output_format: "형식", quality: "Quality" };

function atlasRoute() { return PERSONAL && _route === "atlas"; }
function atlasMode() { return atlasRoute() && !!(_atlas && _atlas.models); }

// What Atlas takes for this model right now: text-to-image without references, edit with them.
function _atlasCombos(model) {
  if (!atlasMode()) return null;
  const m = _atlas.models[migrateModelId(model)];
  if (!m || !m.open) return null;
  return ((refCount || 0) > 0 ? m.edit : m.t2i) || null;
}

function getModelSpec(model, res) {
  model = migrateModelId(model);
  const direct = MODEL_SPECS[model] || MODEL_SPECS["gemini-3-pro-image"];
  const c = _atlasCombos(model);
  return c ? _atlasSpec(direct, c, model, res) : direct;
}

// The direct spec cut down to what Atlas takes. The ratio menu belongs to one resolution (Atlas lists sizes,
// and e.g. GPT has 16:9 at 2K/4K but not at 1K): `res`, else the resolution on screen, else the start one.
function _atlasSpec(direct, c, model, res) {
  const tiers = c.tiers || {};
  const s = { ...direct };
  s.resolutions = (direct.resolutions || []).filter(r => tiers[r] && Object.keys(tiers[r]).length);
  if (!s.resolutions.includes(s.defaultResolution)) s.defaultResolution = s.resolutions[s.resolutions.length - 1];
  if (s.startResolution && !s.resolutions.includes(s.startResolution)) delete s.startResolution;
  const sel = document.getElementById("resolutionSelect");
  const want = res || (sel && sel.value);
  const tier = s.resolutions.includes(want) ? want : startResolution(s);
  const ratios = Object.keys(tiers[tier] || {});
  s.aspects = (direct.aspects || []).filter(a => (a === "auto" ? !!c.auto : ratios.includes(a)));
  if (!s.aspects.includes(s.defaultAspect)) s.defaultAspect = _nearestAspect(s.aspects, direct.defaultAspect);
  if (direct.showQuality) {
    s.qualities = (direct.qualities || []).filter(q => (c.qualities || []).includes(q));
    if (!s.qualities.length) s.showQuality = false;
    else if (!s.qualities.includes(s.defaultQuality)) s.defaultQuality = s.qualities[s.qualities.length - 1];
  }
  if (direct.complexities) {
    const cx = direct.complexities.filter(x => (c.complexities || []).includes(x));
    if (cx.length) {
      s.complexities = cx;
      if (!cx.includes(s.defaultComplexity)) s.defaultComplexity = cx[cx.length - 1];
    } else delete s.complexities;
  }
  if (direct.formats) {
    // Never GIF here: how Atlas reads a GIF's frame size is not known yet (the server leaves it out too).
    const f = direct.formats.filter(x => x === "png" || (c.formats || []).includes(x));
    if (f.length > 1) s.formats = f; else delete s.formats;
  }
  s.showBackground = !!direct.showBackground && !!c.background;
  const edit = _atlas.models[model] && _atlas.models[model].edit;
  if (edit && edit.max_refs) s.refLimit = Math.min(direct.refLimit || edit.max_refs, edit.max_refs);
  return s;
}

function _ratioNum(a) {
  if (a === "custom") {
    const w = parseInt(document.getElementById("customW")?.value), h = parseInt(document.getElementById("customH")?.value);
    return w > 0 && h > 0 ? w / h : null;
  }
  const m = /^(\d+):(\d+)$/.exec(a || "");
  return m ? +m[1] / +m[2] : null;
}

// The ratio in `list` closest in shape to `want` ("custom" = the pixel boxes' shape). `fallback` when `want`
// has no shape (auto) or nothing in the list does.
function _nearestAspect(list, want, fallback) {
  if (list.includes(want)) return want;
  const r = _ratioNum(want);
  const pool = list.filter(a => a !== "custom" && _ratioNum(a));
  if (r === null) return list.includes(fallback) ? fallback : (list.includes("1:1") ? "1:1" : (pool[0] || list[0]));
  let best = null, gap = Infinity;
  pool.forEach(a => {
    const g = Math.abs(Math.log(_ratioNum(a)) - Math.log(r));
    if (g < gap - 1e-9) { gap = g; best = a; }
  });
  return best || list[0];
}

let _routeSaveQueued = false;
// One toast at a time: while the switch runs, what moved is held and said together with the switch.
let _routeHeld = null;
function _routeNotice(msg) {
  if (_routeHeld) _routeHeld.push(msg);
  else showToast(msg, "warn");
}

// The panel values Atlas can take, from the values the person chose. Called first thing by applyModelSpec in
// the personal edition. Direct mode: the remembered values come back and nothing is remembered any more.
// Atlas mode: each of resolution / ratio / format the model does not take on Atlas moves to the nearest one
// and the chosen value is remembered (a toast says so once). Returns `preserved` untouched when nothing applies.
function _routeFit(model, preserved) {
  const direct = MODEL_SPECS[migrateModelId(model)] || MODEL_SPECS["gemini-3-pro-image"];
  const resSel = document.getElementById("resolutionSelect");
  const aspSel = document.getElementById("aspectSelect");
  const fmtSel = document.getElementById("outputFormatSelect");
  const base = () => preserved ? { ...preserved }
    : { quality: document.getElementById("qualitySelect").value, complexity: document.getElementById("complexitySelect").value };
  const before = JSON.stringify(_routeWant);
  if (!_atlasCombos(model)) {
    if (!Object.keys(_routeWant).length) return preserved;
    const p = base();
    Object.keys(_routeWant).forEach(k => { if (k !== "quality") p[k] = _routeWant[k]; });
    if (_routeWant.quality !== undefined) {
      // the Quality chosen before Atlas ("*" = never chosen: the model's start value again)
      _qualityPick = _routeWant.quality === "*" ? "" : _routeWant.quality;
      p.quality = _qualityPick;
    }
    _routeWant = {};
    _queueRouteSave();
    return p;
  }
  const p = base();
  _atlasEditShown = (refCount || 0) > 0;
  const spec0 = getModelSpec(model, null);
  // resolution: the chosen one when the model has it at all (direct list), else as direct mode would pick
  const wantRes = migrateResolution(_routeWant.resolution || p.resolution || resSel.value);
  const appRes = (direct.resolutions || []).includes(wantRes) ? wantRes : null;
  let res = appRes ? _nearestByRank(spec0.resolutions, appRes, _RES_RANK) : null;
  if (!res || !spec0.resolutions.includes(res)) res = preferredResolution(model, appRes || undefined);
  if (!spec0.resolutions.includes(res)) res = startResolution(spec0);
  // ratio: the ones this resolution has on Atlas
  const spec = getModelSpec(model, res);
  const wantAsp = _routeWant.aspect || p.aspect || aspSel.value;
  const appAsp = (direct.aspects || []).includes(wantAsp) ? wantAsp : null;
  const asp = appAsp ? _nearestAspect(spec.aspects, appAsp, spec.defaultAspect) : spec.defaultAspect;
  // file format (GPT 2.6): PNG when Atlas does not take the chosen one
  const wantFmt = _routeWant.output_format || p.output_format || fmtSel.value || "png";
  const appFmt = (direct.formats || ["png"]).includes(wantFmt) ? wantFmt : "png";
  const fmt = (spec.formats || ["png"]).includes(appFmt) ? appFmt : "png";
  const shown = { resolution: res, aspect: asp, output_format: fmt };
  const chosen = { resolution: appRes, aspect: appAsp, output_format: appFmt };
  const prev = _routeWant;
  _routeWant = {};
  Object.keys(shown).forEach(k => { if (chosen[k] && chosen[k] !== shown[k]) _routeWant[k] = chosen[k]; });
  // Quality (GPT). What goes out is _qualityPick, or - never chosen - the model's start value (the server's
  // openai_start_quality, on the direct list). Atlas's list can lack it (gpt-image-2 has no auto; max carried
  // over by "keep panel"): then the shown one is pinned as the value sent, and the chosen one remembered.
  const pickBefore = _qualityPick;
  if (direct.showQuality && (spec.qualities || []).length) {
    const app = prev.quality !== undefined ? (prev.quality === "*" ? "" : prev.quality) : _qualityPick;
    const effective = app || _qualityStart(model, direct);
    const list = spec.qualities || [];
    if (list.includes(effective)) {
      _qualityPick = app;
      p.quality = app;
    } else {
      const q = _nearestByRank(list, effective, _QUALITY_RANK) || _qualityStart(model, spec);
      _routeWant.quality = app || "*";
      _qualityPick = q;
      p.quality = q;
      shown.quality = q;
      chosen.quality = effective;
    }
  } else if (prev.quality !== undefined) {
    _routeWant.quality = prev.quality;          // a model without Quality: keep it for the next GPT model
  }
  const said = Object.keys(_routeWant).filter(k => prev[k] !== _routeWant[k] && shown[k] !== undefined)
    .map(k => `${_ROUTE_FIELD_NAME[k]} ${chosen[k]} 대신 ${shown[k]}`);
  if (said.length) _routeNotice(`아틀라스에선 ${said.join(", ")} — 직통으로 돌아가면 원래대로`);
  p.resolution = res;
  p.aspect = asp;
  p.output_format = fmt;
  const moved = ["resolution", "aspect", "output_format"].some(k => preserved && preserved[k] && preserved[k] !== p[k]);
  if (moved || pickBefore !== _qualityPick || before !== JSON.stringify(_routeWant)) _queueRouteSave();
  return p;
}

// The tab on the server must hold what the panel shows (a batch is sent from the server's values) and what
// is remembered. Saved after the caller has finished filling the page: loadSettings fills the prompt boxes
// after applyModelSpec, and a save in between would write the previous tab's prompt into this one.
function _queueRouteSave() {
  if (_routeSaveQueued) return;
  _routeSaveQueued = true;
  const pid = activePid;
  setTimeout(() => {
    _routeSaveQueued = false;
    // Only while the page holds THIS tab's values: a tab switch changes activePid before the new tab's values
    // arrive, and a save in that gap would write the previous tab's prompt and folder into the new tab.
    if (pid === activePid && _panelPid === activePid) saveSettings({ auto: true, pid });
  }, 0);
}

// The panel again from its own values (Atlas list or references changed, switched route).
function _reapplyPanel() {
  if (_panelPid !== activePid) return;      // mid tab switch: loadSettings fits the new tab's values itself
  const model = document.getElementById("modelSelect").value;
  const cx = document.getElementById("complexitySelect");
  applyModelSpec(model, {
    aspect: document.getElementById("aspectSelect").value,
    resolution: document.getElementById("resolutionSelect").value,
    count: document.getElementById("countSelect").value,
    quality: _qualityPick,
    complexity: (cx && cx.value) || "high",
    output_format: document.getElementById("outputFormatSelect").value,
  });
  if (typeof updateRefLimitHint === "function") updateRefLimitHint(model);
}

function repopulateSelect(id, values, preferred, fallback) {
  const sel = document.getElementById(id);
  if (!sel) return;
  const prev = preferred || sel.value;
  sel.innerHTML = "";
  values.forEach(v => {
    const opt = document.createElement("option");
    opt.value = v;
    opt.textContent = (v === "auto") ? "Auto" : (v === "custom") ? "Custom" : (v === "source") ? "원본 크기" : v;  // sentinels
    sel.appendChild(opt);
  });
  // H7: prefer the loaded value, else the model's sane default, else last.
  if (values.includes(prev)) sel.value = prev;
  else if (fallback && values.includes(fallback)) sel.value = fallback;
  else sel.value = values[values.length - 1];
}

let _lastRefs = [];                // last /api/refs snapshot (Custom auto-fill reads it)

// Cut-out toggle (2.5 and 2.6). Off by default and never implied by anything else —
// a transparent PNG is a specific ask, so it is only ever set by this click or
// restored from a saved project / loaded setup.
function onBgTransparentChange(v) {
  api("/api/settings", { method: "POST", body: { openai_bg_transparent: !!v } });
  _syncBgHint();
}

// The parameter alone does not make a cut-out: measured on gpt-image-2.5, a
// bare subject noun ("사과") returns a full scene with a weak matte over it —
// 0% of pixels fully transparent — while naming an isolated subject returns a
// real cut-out (46-57% fully transparent). So the hint only appears when the
// box is on, where it is the difference between working and not.
function _syncBgHint() {
  const chk = document.getElementById("bgTransparentChk");
  const hint = document.getElementById("bgTransparentHint");
  const row = document.getElementById("bgTransparentRow");
  if (!chk || !hint || !row) return;
  const rowVisible = row.style.display !== "none";
  hint.style.display = (rowVisible && chk.checked) ? "" : "none";
}

// GIF / SVG (2.6). The limits come from the server (/api/settings), so the menus
// and the check on the way out read one table.
let _gifLimits = { sizes: {}, min_frames: 2, frame_ms: [20, 2000] };

function _fillGifSizes(preferred) {
  const sel = document.getElementById("gifSizeSelect");
  const sizes = _gifLimits.order || Object.keys(_gifLimits.sizes || {});
  const keep = preferred || sel.value;
  sel.innerHTML = "";
  sizes.forEach(v => {
    const o = document.createElement("option");
    o.value = v;
    o.textContent = v.replace("x", "×");
    sel.appendChild(o);
  });
  if (sizes.includes(keep)) sel.value = keep;
}

function _fillGifFrames(preferred) {
  const sel = document.getElementById("gifFramesSelect");
  const lo = _gifLimits.min_frames || 2;
  const hi = (_gifLimits.sizes || {})[document.getElementById("gifSizeSelect").value] || lo;
  const want = parseInt(preferred) || parseInt(sel.value) || 9;
  sel.innerHTML = "";
  for (let n = lo; n <= hi; n++) {
    const o = document.createElement("option");
    o.value = String(n);
    o.textContent = String(n);
    sel.appendChild(o);
  }
  // Same fit as the server: a smaller table can hold fewer frames.
  sel.value = String(Math.max(lo, Math.min(hi, want)));
}

function _gifFrameCount() {
  return parseInt(document.getElementById("gifFramesSelect").value) || 0;
}

// People think in how long the loop runs; the API takes a time per frame. The length
// is what stays put when the frame count changes. A GIF keeps delays in hundredths of
// a second, so the per-frame time lands on 10 ms steps and the hint shows the result.
function _gifMs() {
  const frames = _gifFrameCount() || 1;
  const [lo, hi] = _gifLimits.frame_ms || [20, 2000];
  const secs = parseFloat(document.getElementById("gifSecInput").value);
  const ms = secs > 0 ? secs * 1000 / frames : 200;
  return Math.max(lo, Math.min(hi, Math.round(ms / 10) * 10));
}

// The box follows what this many frames can do: a length out of range moves to the edge.
function _fitGifLength() {
  const el = document.getElementById("gifSecInput");
  const frames = _gifFrameCount() || 1;
  const [lo, hi] = _gifLimits.frame_ms || [20, 2000];
  const min = frames * lo / 1000, max = frames * hi / 1000;
  el.max = String(max);
  const secs = parseFloat(el.value);
  if (!(secs > 0)) el.value = String(+(frames * 200 / 1000).toFixed(2));
  else if (secs < min) el.value = String(+min.toFixed(2));
  else if (secs > max) el.value = String(+max.toFixed(2));
  return max;
}

// What the file will be, under the menus. For a GIF, the time per frame and the length
// it really comes to. For an SVG, the two things that differ from every other format
// and can't be seen in the menus.
function _syncFormatHint(fmt) {
  const hint = document.getElementById("formatHint");
  if (!hint) return;
  if (fmt === "gif") {
    const max = _fitGifLength();
    const frames = _gifFrameCount();
    const ms = _gifMs();
    hint.textContent = `${frames}프레임, 프레임당 ${+(ms / 1000).toFixed(2)}초, 한 바퀴 ${+(frames * ms / 1000).toFixed(2)}초. 이 프레임 수로는 최대 ${max}초.`;
    hint.style.display = "";
  } else if (fmt === "svg") {
    hint.textContent = "SVG는 레퍼런스를 함께 보낼 수 없어요. 배경은 기본으로 투명이고, 벡터 변환 비용이 더해져 PNG보다 비싸요.";
    hint.style.display = "";
  } else {
    hint.style.display = "none";
  }
}

// Which menus apply. A GIF's frame size IS its size, so the ratio and resolution
// menus step aside; an SVG is always cut out, so the transparency box does.
function _syncFormatUI() {
  const spec = getModelSpec(document.getElementById("modelSelect").value);
  const sel = document.getElementById("outputFormatSelect");
  // Only the formats this model takes (Atlas mode leaves GIF out). Direct 2.6 lists all three, as before.
  if (spec.formats) [...sel.options].forEach(o => { o.hidden = o.disabled = !spec.formats.includes(o.value); });
  if (!spec.formats || !spec.formats.includes(sel.value)) sel.value = "png";
  const fmt = sel.value;
  const gif = fmt === "gif";
  const show = (id, on) => {
    const el = document.getElementById(id);
    if (el) el.style.display = on ? "" : "none";
  };
  show("formatWrap", !!spec.formats);
  show("gifSizeWrap", gif);
  show("gifFramesWrap", gif);
  show("gifLengthWrap", gif);
  show("aspectWrap", !gif);
  show("resolutionWrap", !gif && spec.showResolution !== false);
  show("bgTransparentRow", !!spec.showBackground && fmt !== "svg");
  _syncBgHint();
  _syncFormatHint(fmt);
  if (typeof toggleCustomWrap === "function") toggleCustomWrap();
}

function onOutputFormatChange() {
  delete _routeWant.output_format;   // picked by hand: nothing to bring back any more
  _syncFormatUI();
  saveSettings();
}

function onGifSizeChange() {
  _fillGifFrames();
  _syncFormatHint("gif");
  saveSettings();
}

function onGifValueChange() {
  _syncFormatHint("gif");
  saveSettings();
}

function applyModelSpec(model, preserved) {
  // Personal edition: fit the chosen values to Atlas (Atlas mode) or bring them back (direct mode) first.
  if (PERSONAL) preserved = _routeFit(model, preserved);
  const spec = getModelSpec(model, preserved && preserved.resolution ? migrateResolution(preserved.resolution) : undefined);
  // H8: migrate the wrong "0.5K" token (shipped v1201/02) back to "512px".
  const prefRes = preserved ? migrateResolution(preserved.resolution) : undefined;
  repopulateSelect("aspectSelect",     spec.aspects,     preserved?.aspect, spec.defaultAspect);
  repopulateSelect("resolutionSelect", _resolutionsOf(spec), prefRes,       preferredResolution(model, prefRes));
  const rw = document.getElementById("resolutionWrap");
  if (rw) rw.style.display = (spec.showResolution === false) ? "none" : "";
  repopulateSelect("countSelect",      spec.counts,      preserved?.count);
  if (spec.showQuality) {
    // From the spec, not a literal here: 2.5 adds xhigh/max, and a hardcoded
    // list would have silently hidden them however the model was registered.
    const quals = spec.qualities || ["low","medium","high","auto"];
    // preserved.quality 가 "" 이면 이 탭은 고른 적 없다. 비워서 넘기면 repopulateSelect 가
    // 칸에 남은 값(다른 탭의 것일 수 있다)을 그대로 쓴다.
    const q = preserved && !preserved.quality ? preferredQuality(model) : preserved?.quality;
    repopulateSelect("qualitySelect", quals, q, preferredQuality(model));
    const qw = document.getElementById("qualityWrap");
    if (qw) qw.style.display = "";
  } else {
    const qw = document.getElementById("qualityWrap");
    if (qw) qw.style.display = "none";
  }
  // Only on models that list levels. The value left behind on other models is
  // harmless: the server sends complexity on 2.6 only.
  const cxw = document.getElementById("complexityWrap");
  if (spec.complexities) {
    repopulateSelect("complexitySelect", spec.complexities, preserved?.complexity, spec.defaultComplexity);
    if (cxw) cxw.style.display = "";
  } else {
    if (cxw) cxw.style.display = "none";
    _holdHidden("complexitySelect", preserved?.complexity);
  }
  // Transparency is for GPT 2.5 / 2.6 and Seedream 5.5 (showBackground). Hiding the row is not enough — a
  // model without it must not keep a checked box alive in the background, or
  // switching away would silently leave the request asking for a cut-out.
  const bgRow = document.getElementById("bgTransparentRow");
  if (bgRow) bgRow.style.display = spec.showBackground ? "" : "none";
  if (!spec.showBackground) {
    const chk = document.getElementById("bgTransparentChk");
    if (chk && chk.checked) {
      chk.checked = false;
      api("/api/settings", { method: "POST", body: { openai_bg_transparent: false } });
    }
  }
  _syncBgHint();
  const hintEl = document.getElementById("modelHint");
  if (hintEl) {
    const co = isSotaModel(model) ? modelCompany(migrateModelId(model)) : null;
    hintEl.textContent = (co ? `★ ${co.name}에서 지금 가장 좋은 모델. ` : "") + spec.hint;
  }
  // Every OpenAI model ignores [Image N] tags, so the warning styling applies
  // to 2.5 as much as to gpt-image-2.
  const isOpenAI = (model || "").indexOf("gpt-image-") === 0;
  const refHintEl = document.getElementById("refLimitHint");
  if (refHintEl) {
    refHintEl.textContent = spec.refHint;
    refHintEl.classList.toggle("hint-warn", isOpenAI || spec.vendor === "recraft");
  }
  // Format and GIF values. Set before _syncFormatUI, which decides what shows
  // (and, by way of toggleCustomWrap, the Custom pixel inputs) from them.
  if (preserved?.output_format) document.getElementById("outputFormatSelect").value = preserved.output_format;
  _fillGifSizes(preserved?.gif_size);
  _fillGifFrames(preserved?.gif_frames);
  if (preserved?.gif_frame_ms) {
    document.getElementById("gifSecInput").value = String(+(_gifFrameCount() * preserved.gif_frame_ms / 1000).toFixed(2));
  }
  _syncFormatUI();
  _syncVendorUI();
}

// "1K/2K/4K"는 모델마다 실제 픽셀이 다른 라벨이므로(GPT 4K=8.29M, Seedream 4.5 4K=4096²,
// Gemini는 또 다름) 이전 모델의 값을 그대로 물고 오면 안 된다. 그렇다고 모델의
// defaultResolution 으로 되돌리면 4K를 지원하는 모델인데도 2K(GPT는 1K)에서 시작해
// "4K 되는 곳에 갔는데 하위 화질에 갇힌다"는 문제가 생긴다. 두 제보를 모두 만족시키는
// 규칙은 하나뿐이다 — **새 모델이 낼 수 있는 최고 화질로 맞춘다.**
const _RES_RANK = { "512px": 0, "1K": 1, "1.5K": 1.5, "2K": 2, "4K": 3, "8K": 4 };
// Where a model starts when nobody chose: its top tier, unless the spec names a lower start because the top
// is too heavy to land on by accident (Nano Banana 3: 8K is $0.34 a picture and minutes - starts at 4K).
function startResolution(spec) {
  const s = spec && spec.startResolution;
  return s && (spec.resolutions || []).includes(s) ? s : bestResolution(spec);
}
function bestResolution(spec) {
  const list = (spec && spec.resolutions) || [];
  if (!list.length) return undefined;
  // 알려진 등급끼리는 순위로 비교하고, 목록에 없는 값(예: "auto")은
  // 배열 순서를 신뢰해 마지막 항목으로 떨어진다.
  let best = null, bestRank = -1;
  for (const r of list) {
    const rank = _RES_RANK[r];
    if (rank === undefined) continue;
    if (rank > bestRank) { bestRank = rank; best = r; }
  }
  return best || list[list.length - 1];
}

// ---- 모델 설정 모달 -------------------------------------------------------
// One screen, one row per model: [show] [name] [starting resolution]. Saved
// server-side into prefs.json, so it holds across restarts, app updates, and
// every project tab at once.
let _mpKeepDraft = false;      // 스위치의 지금 상태. 저장을 눌러야 적용되고 취소하면 버려진다.

function openModelPrefs() {
  const box = document.getElementById("modelPrefsRows");
  if (!box) return;
  box.innerHTML = "";
  _mpKeepDraft = !!_modelPrefs.keep_panel;
  const hidden = new Set(_modelPrefs.hidden || []);
  const cur = migrateModelId(document.getElementById("modelSelect").value);
  MODEL_ORDER.forEach(m => {
    // The direct spec: these start values are the app's own (Atlas mode fits them when they are used), and a
    // row cut to Atlas's list would drop a start value Atlas lacks on save (NB2 512px, gpt-image-2 auto).
    const spec = MODEL_SPECS[m] || getModelSpec(m);
    const row = document.createElement("div");
    row.className = "mp-row";

    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.id = "mp_show_" + m;
    chk.checked = !hidden.has(m);
    chk.dataset.model = m;

    const name = document.createElement("label");
    name.className = "mp-name";
    name.setAttribute("for", chk.id);
    name.textContent = modelLabel(m);
    name.classList.toggle("model-sota", isSotaModel(m));
    if (m === cur) {
      const tag = document.createElement("span");
      tag.className = "mp-current";
      tag.textContent = "사용 중";
      name.appendChild(tag);
    }

    const resSel = document.createElement("select");
    resSel.className = "mp-res";
    resSel.dataset.model = m;
    const resList = (spec.resolutions || []).filter(r => r !== "auto");
    if (spec.showResolution === false || resList.length <= 1) {
      // 화질 선택지가 하나뿐인 모델은 고를 게 없다.
      resSel.dataset.fixed = "1";
      const o = document.createElement("option");
      o.value = ""; o.textContent = resList.length === 1 ? resList[0] + " 고정" : "—";
      resSel.appendChild(o);
    } else {
      const oBest = document.createElement("option");
      oBest.value = ""; oBest.textContent = spec.startResolution ? `기본 (${startResolution(spec)})` : "최고 화질 (기본)";
      resSel.appendChild(oBest);
      resList.forEach(r => {
        const o = document.createElement("option");
        o.value = r; o.textContent = r;
        resSel.appendChild(o);
      });
      const pref = (_modelPrefs.default_res || {})[m] || "";
      resSel.value = resList.includes(pref) ? pref : "";
    }

    // 시작 Quality. 칸이 없는 모델은 고를 게 없다.
    const qSel = document.createElement("select");
    qSel.className = "mp-q";
    qSel.dataset.model = m;
    const qList = spec.showQuality ? (spec.qualities || []) : [];
    if (!qList.length) {
      qSel.dataset.fixed = "1";
      const o = document.createElement("option");
      o.value = ""; o.textContent = "—";
      qSel.appendChild(o);
    } else {
      const oTop = document.createElement("option");
      oTop.value = ""; oTop.textContent = `최대 (${spec.defaultQuality})`;
      qSel.appendChild(oTop);
      qList.forEach(q => {
        const o = document.createElement("option");
        o.value = q; o.textContent = q;
        qSel.appendChild(o);
      });
      const qPref = (_modelPrefs.default_quality || {})[m] || "";
      qSel.value = qList.includes(qPref) ? qPref : "";
    }

    row.append(chk, name, resSel, qSel);
    box.appendChild(row);
  });
  _syncModelStartToggle();
  document.getElementById("modelPrefsModal").classList.remove("hidden");
}

function closeModelPrefs() {
  document.getElementById("modelPrefsModal").classList.add("hidden");
}

function toggleModelStartRes() {
  _mpKeepDraft = !_mpKeepDraft;
  _syncModelStartToggle();
}

// 켜짐 = 모델마다 시작 화질(기본). 꺼짐 = 패널 값 유지. 꺼도 열의 값은 그대로 둔다 —
// 다시 켜면 돌아와야 하므로 저장할 때도 함께 보낸다.
function _syncModelStartToggle() {
  const on = !_mpKeepDraft;
  const t = document.getElementById("mpStartToggle");
  t.classList.toggle("active", on);
  t.setAttribute("aria-checked", String(on));
  document.getElementById("mpResHead").classList.toggle("off", !on);
  document.getElementById("mpQualityHead").classList.toggle("off", !on);
  document.getElementById("mpDesc").textContent = on
    ? "체크를 끄면 목록에서 숨겨지고, 화질·Quality는 그 모델로 바꿀 때 처음 선택될 값입니다."
    : "체크를 끄면 목록에서 숨겨집니다. 모델을 바꿔도 패널의 값을 그대로 쓰고, 그 모델에 없는 값이면 가장 가까운 값으로 옮깁니다 (1K → 2K). Quality를 고른 적 없으면 최대 화질로 시작합니다.";
  document.querySelectorAll("#modelPrefsRows select.mp-res, #modelPrefsRows select.mp-q").forEach(sel => {
    sel.disabled = !on || !!sel.dataset.fixed;
  });
}

async function saveModelPrefs() {
  const box = document.getElementById("modelPrefsRows");
  const hidden = [...box.querySelectorAll("input[type=checkbox]")]
    .filter(c => !c.checked).map(c => c.dataset.model);
  if (hidden.length >= MODEL_ORDER.length) {
    showToast("모델을 전부 숨길 수는 없습니다 — 최소 1개는 남겨주세요", "warn");
    return;
  }
  const default_res = {};
  box.querySelectorAll("select.mp-res").forEach(sel => {
    if (!sel.dataset.fixed && sel.value) default_res[sel.dataset.model] = sel.value;
  });
  const default_quality = {};
  box.querySelectorAll("select.mp-q").forEach(sel => {
    if (!sel.dataset.fixed && sel.value) default_quality[sel.dataset.model] = sel.value;
  });
  const d = await api("/api/model-prefs", { method: "POST", body: { hidden, default_res, default_quality, keep_panel: _mpKeepDraft } });
  if (!d.ok) { showToast(d.error || "저장 실패", "error"); return; }
  _modelPrefs = _readModelPrefs(d);
  _panelWant = { ..._PANEL_WANT_EMPTY };   // 지금 화면의 값에서 다시 시작한다
  // 고른 적 없는 탭은 서버가 시작값을 쓴다 — 방금 바꾼 시작값이 화면에도 보여야 한다.
  if (!_qualityPick && document.getElementById("qualityWrap").style.display !== "none") {
    const _q = preferredQuality(document.getElementById("modelSelect").value);
    if (_q) document.getElementById("qualitySelect").value = _q;
  }
  // The dropdown reflects the change immediately; the model in use stays put
  // even if it was just hidden (tagged), so nothing on screen breaks.
  rebuildModelSelect(document.getElementById("modelSelect").value);
  closeModelPrefs();
  showToast("모델 설정 저장됨 — 모든 프로젝트에 적용", "success");
}

function onModelChange() {
  const model = document.getElementById("modelSelect").value;
  const keep = !!_modelPrefs.keep_panel;
  if (keep) _rememberPanel();
  else _qualityPick = "";   // 스위치 켜짐: 모델을 바꾸면 그 모델의 시작값으로 돌아간다
  // 해상도는 새 모델을 따른다(아래 preferredResolution) — 아틀라스 때문에 붙들고 있던 해상도도 놓는다.
  // keep_panel off: Quality starts over on the new model too - a value remembered for the old one does not follow.
  if (PERSONAL) { delete _routeWant.resolution; if (!keep) delete _routeWant.quality; }
  const shown = {
    resolution: document.getElementById("resolutionSelect").value,
    quality: document.getElementById("qualitySelect").value,
  };
  // 종횡비는 모델과 무관한 '모양'이므로 유지한다(새 모델이 못 받는 값일 때만
  // repopulateSelect가 기본값으로 떨어뜨린다). 해상도·화질은 새 모델 기준으로
  // 다시 잡는다 — 등급 이름이 같아도 모델마다 뜻이 다르기 때문. 단, 모델 설정의
  // 스위치를 끈 사람에겐 패널 값이 먼저다.
  applyModelSpec(model, {
    resolution: preferredResolution(model),
    quality: preferredQuality(model),
    complexity: (keep && _panelWant.complexity) || getModelSpec(model).defaultComplexity,
  });
  if (keep) _toastPanelMoved(model, shown);
  saveSettings();
  // 숨김 모델에서 빠져나왔으면 "(숨김)" 항목을 목록에서 걷어낸다.
  rebuildModelSelect(model);
}

// 고정해 둔 값이 이 모델에 없어 옮겼으면 말해 준다. 화질이 바뀌면 값도 달라지기 때문이다.
// `shown`: 바꾸기 직전 화면의 값. 이미 그 값이었으면 새로 바뀐 게 없으니 다시 말하지 않는다.
function _toastPanelMoved(model, shown) {
  const spec = getModelSpec(model);
  const moved = [];
  const res = document.getElementById("resolutionSelect").value;
  // Custom 크기와 GIF 는 해상도를 쓰지 않으니 옮겼다고 말할 것도 없다.
  const resInUse = document.getElementById("resolutionWrap").style.display !== "none" && !customSizeActive();
  if (resInUse && _panelWant.resolution && res !== _panelWant.resolution && res !== shown.resolution) {
    moved.push(`${_panelWant.resolution} → ${res}`);
  }
  const q = document.getElementById("qualitySelect").value;
  if (spec.showQuality && _qualityPick && q !== _qualityPick && q !== shown.quality) {
    moved.push(`${_qualityPick} → ${q}`);
  }
  if (moved.length) showToast(`이 모델에 없는 값이라 옮겼습니다: ${moved.join(", ")}`, "warn");
}

// ==========================================
// GPT-2 Custom pixel input
// ==========================================
let _customLockOn = true;
let _customDebounce = null;
let _customRatio = null;   // proportion held while ratio-lock is on
let _lastRefDims;          // last seen slot-1 "WxH" (undefined=startup, null=none)
let _customUserEdited = false;  // user typed/preset a deliberate size -> stop auto-following refs
let _customFrac = null;    // exact ratio "p:q" from the last preset click (null = free input)

function _cCeil16(n){ return Math.max(16, Math.ceil(n/16)*16); }
function _cFloor16(n){ return Math.max(16, Math.floor(n/16)*16); }
function _cRound16(n){ return Math.max(16, Math.round(n/16)*16); }
function _cGcd(a,b){ a=Math.abs(Math.round(a)); b=Math.abs(Math.round(b)); while(b){ const t=a%b; a=b; b=t; } return a||1; }
function _cLcm(a,b){ return a/_cGcd(a,b)*b; }
// Largest WxH at EXACTLY ratio p:q (both 16-multiples) within every gpt-image-2
// cap (edge<=3840, pixels<=8.29M, ratio<=3:1). Returns [W,H] or null.
function _customMaxAtRatio(p, q) {
  const _m = document.getElementById("modelSelect").value;
  const _rule = getModelSpec(_m).custom;
  if (_rule) {
    const s = _rule.max_side / Math.max(p, q), r = _vendorFitCustom(p * s, q * s, _rule);
    return [r.w, r.h];
  }
  if (_m && _m.indexOf("seedream-") === 0) {
    // Seedream: no edge cap; largest 16-multiple size at ~this ratio within the
    // model's max-pixel budget (ratio clamped to <=16:1). gpt's 3840/8.29M caps
    // don't apply.
    const _b = _SEEDREAM_CUSTOM_JS[_m] || _SEEDREAM_CUSTOM_JS["seedream-4-5-251128"];
    const _g = _cGcd(p, q); let sp = p/_g, sq = q/_g;
    if (sp > 16*sq) { sp = 16; sq = 1; } else if (sq > 16*sp) { sp = 1; sq = 16; }
    const ar = sp/sq;
    const W = _cFloor16(Math.sqrt(_b[1] * ar));
    const H = _cFloor16(Math.sqrt(_b[1] / ar));
    return (W >= 16 && H >= 16) ? [W, H] : null;
  }
  const g=_cGcd(p,q); p=p/g; q=q/g;
  if (p > 3*q) { p=3; q=1; } else if (q > 3*p) { p=1; q=3; }   // clamp to <=3:1
  const t0=_cLcm(16/_cGcd(16,p), 16/_cGcd(16,q));
  let best=null;
  for (let m=1; m<100000; m++) {
    const t=t0*m, W=p*t, H=q*t;
    if (Math.max(W,H) > 3840 || W*H > 8294400) break;
    best=[W,H];
  }
  return best;
}
// Clean ratio label: "16:9"/"4:3" for named ratios, else "2.353:1" decimal.
function _ratioLabel(w, h) {
  const g = _cGcd(w, h), p = w / g, q = h / g;
  if (p <= 21 && q <= 21) return `${p}:${q}`;
  return `${(Math.max(w, h) / Math.min(w, h)).toFixed(3)}:1`;
}

// Live-preview mirror of app.py `_gpt2_custom_size`. The server re-corrects on
// send (double-correction), so this is advisory only — but matches the backend.
function gpt2CustomSize(w, h) {
  w = Math.max(16, Math.round(Number(w) || 0));
  h = Math.max(16, Math.round(Number(h) || 0));
  const notes = [];
  if (w > 3*h) { h = _cCeil16(w/3); notes.push("3:1 클램프"); }
  else if (h > 3*w) { w = _cCeil16(h/3); notes.push("3:1 클램프"); }
  if (Math.max(w,h) > 3840) {
    const s = 3840/Math.max(w,h);
    w = Math.max(16, Math.floor(w*s)); h = Math.max(16, Math.floor(h*s));
    notes.push("변 3840 제한");
  }
  const aw = _cRound16(w), ah = _cRound16(h);
  if ((aw !== w || ah !== h) && !notes.length) notes.push("16배수 정렬");
  w = aw; h = ah;
  if (w*h > 8294400) {            // scale BOTH down proportionally (keep ratio)
    const s = Math.sqrt(8294400 / (w*h));
    w = _cFloor16(w*s); h = _cFloor16(h*s);
    notes.push("최대픽셀 축소");
  }
  while (w*h < 655360) { if (w<=h) w=_cCeil16(w+1); else h=_cCeil16(h+1);
    if (!notes.includes("최소픽셀 확대")) notes.push("최소픽셀 확대"); }
  if (w > 3*h) h = _cCeil16(w/3);
  else if (h > 3*w) w = _cCeil16(h/3);
  return { w, h, notes };
}

function _fmtPx(n){ return (n/1e6).toFixed(2) + "M px"; }

// Seedream (BytePlus) custom-size mirror. Per-model pixel bounds; ratio<=16:1;
// 16-multiple. Mirrors app.py _seedream_custom_size (server re-corrects on send).
// pro max = documented 2048*2048*1.1025 = 4,624,220 (NOT plain 2048^2). Must
// match app.py _SEEDREAM_CUSTOM so the live preview and "최대 화질" button agree
// with the server's re-correction.
const _SEEDREAM_CUSTOM_JS = {
  "seedream-5-5-261028":       [921600, 8294400],   // 2026-11-27 (was 4624220)
  "seedream-5-0-pro-260628":   [921600, 4624220],
  "seedream-5-0-flash-260915": [921600, 4624220],
  "seedream-4-5-251128":       [3686400, 16777216],
};
function seedreamCustomSize(model, w, h) {
  const b = _SEEDREAM_CUSTOM_JS[model] || _SEEDREAM_CUSTOM_JS["seedream-4-5-251128"];
  const minpx = b[0], maxpx = b[1];
  w = Math.max(16, Math.round(Number(w) || 0));
  h = Math.max(16, Math.round(Number(h) || 0));
  const notes = [];
  if (w > 16*h) { h = _cCeil16(w/16); notes.push("16:1 클램프"); }
  else if (h > 16*w) { w = _cCeil16(h/16); notes.push("16:1 클램프"); }
  const aw = _cRound16(w), ah = _cRound16(h);
  if ((aw !== w || ah !== h) && !notes.length) notes.push("16배수 정렬");
  w = aw; h = ah;
  if (w*h > maxpx) { const s = Math.sqrt(maxpx/(w*h)); w = _cFloor16(w*s); h = _cFloor16(h*s); notes.push("최대픽셀 축소"); }
  let g = 0;
  while (w*h < minpx && g < 64) {
    const s = Math.sqrt(minpx/(w*h));
    const nw = _cCeil16(w*s), nh = _cCeil16(h*s);
    if (nw === w && nh === h) { if (w <= h) h = _cCeil16(h+16); else w = _cCeil16(w+16); }
    else { w = nw; h = nh; }
    if (!notes.includes("최소픽셀 확대")) notes.push("최소픽셀 확대");
    g++;
  }
  if (w > 16*h) h = _cCeil16(w/16); else if (h > 16*w) w = _cCeil16(h/16);
  return { w, h, notes };
}
// Model-aware custom-size correction (gpt-image-2 vs seedream-*).
function customCorrectSize(w, h) {
  const model = document.getElementById("modelSelect").value;
  if (model && model.indexOf("seedream-") === 0) return seedreamCustomSize(model, w, h);
  const rule = getModelSpec(model).custom;
  if (rule) return _vendorFitCustom(w, h, rule);
  return gpt2CustomSize(w, h);
}

function updateCustomPreview() {
  const wEl = document.getElementById("customW"), hEl = document.getElementById("customH");
  const send = document.getElementById("customSend"), status = document.getElementById("customStatus");
  if (!wEl || !hEl || !send) return;
  const rw = wEl.value.trim(), rh = hEl.value.trim();
  if (!rw || !rh || Number(rw) <= 0 || Number(rh) <= 0) {
    send.textContent = "W·H를 입력하세요"; send.className = "custom-send empty";
    if (status) status.textContent = "";
    return;
  }
  const { w, h, notes } = customCorrectSize(rw, rh);
  send.textContent = `→ 전송: ${w} × ${h}`;
  send.className = "custom-send" + (notes.length ? " adjusted" : " ok");
  if (status) {
    status.textContent = `${_ratioLabel(w, h)} · ${_fmtPx(w*h)} · ` + (notes.length ? "⚠ " + notes.join(", ") : "✓ valid");
    status.className = "custom-status" + (notes.length ? " adjusted" : " ok");
  }
}

function customSizeActive() {
  const model = document.getElementById("modelSelect").value;
  const asp = document.getElementById("aspectSelect").value;
  // A GIF takes its size from the frame size menu, even with Custom left selected.
  if (document.getElementById("outputFormatSelect").value === "gif") return false;
  return asp === "custom" && getModelSpec(model).aspects.includes("custom");
}

function toggleCustomWrap() {
  const wrap = document.getElementById("customSizeWrap");
  const active = customSizeActive();
  if (wrap) wrap.style.display = active ? "" : "none";
  // Resolution is meaningless in custom mode (pixels ARE the resolution).
  // Swap the dropdown for a plain "Custom 크기 사용 중" note rather than leaving
  // a greyed-out stale tier on screen: a dimmed "1K" reads as "quality is
  // capped at 1K", which is exactly how this was reported. The select keeps
  // its real value (saveSettings still sends a valid tier); it is only hidden.
  const resSel = document.getElementById("resolutionSelect");
  const resNote = document.getElementById("resolutionCustomNote");
  if (resSel) {
    resSel.disabled = active;
    resSel.style.display = active ? "none" : "";
    const box = resSel.closest("div");
    if (box) box.style.opacity = "";
  }
  if (resNote) resNote.style.display = active ? "" : "none";
  if (active) updateCustomPreview();
  // "원본 크기": the reference decides the ratio, so that menu steps aside the same way.
  const src = sourceSizeActive();
  const aspSel = document.getElementById("aspectSelect");
  aspSel.disabled = src;
  aspSel.style.display = src ? "none" : "";
  document.getElementById("aspectSourceNote").style.display = src ? "" : "none";
}

function _customDebouncedSave() {
  if (_customDebounce) clearTimeout(_customDebounce);
  _customDebounce = setTimeout(() => { updateCustomPreview(); saveSettings(); }, 200);
}

// Auto-follow reference slot 1: when it's added/changed/removed while Custom is
// active, sync W/H to its REAL dimensions (no manual "ref" chip click needed).
// The first call after startup only RECORDS the dims, so a restored/typed
// custom value isn't clobbered on load — only genuine ref changes re-fill.
function _applyCustomRefFill(refs) {
  const first = (refs || []).find(r => !r.empty && r.w > 0 && r.h > 0);
  const refBtn = document.getElementById("customRefBtn");   // grey out when no ref present
  if (refBtn) refBtn.disabled = !first;
  const key = first ? (first.w + "x" + first.h) : null;
  if (_lastRefDims === undefined) { _lastRefDims = key; return; }  // startup: record only
  if (key === _lastRefDims) return;                                // unchanged: don't clobber
  const hadRef = (_lastRefDims !== null);
  _lastRefDims = key;
  // A deliberate user value (typed or preset) is NEVER clobbered by a ref change.
  // Use the "ref" chip to opt back into following the reference.
  if (_customUserEdited) return;
  if (!customSizeActive()) return;
  const wEl = document.getElementById("customW"), hEl = document.getElementById("customH");
  if (!wEl || !hEl) return;
  if (first) {                       // ref added/changed -> follow its dimensions
    wEl.value = first.w; hEl.value = first.h;
    _customRatio = first.w / first.h;
  } else if (hadRef) {               // last ref just removed -> reset to default 1024x1024
    wEl.value = 1024; hEl.value = 1024;
    _customRatio = 1;
  } else {
    return;
  }
  updateCustomPreview(); saveSettings();
}

function initCustomSize() {
  const wEl = document.getElementById("customW"), hEl = document.getElementById("customH");
  const lock = document.getElementById("customLock");
  if (!wEl || !hEl) return;
  const capRatio = () => { const w = Number(wEl.value), h = Number(hEl.value); if (w>0 && h>0) _customRatio = w/h; };
  wEl.addEventListener("focus", capRatio);
  hEl.addEventListener("focus", capRatio);
  wEl.addEventListener("input", () => {
    _customUserEdited = true; _customFrac = null;   // free typing -> not a preset ratio
    if (_customLockOn && _customRatio) hEl.value = _cRound16(Number(wEl.value) / _customRatio);
    _customDebouncedSave();
  });
  hEl.addEventListener("input", () => {
    _customUserEdited = true; _customFrac = null;
    if (_customLockOn && _customRatio) wEl.value = _cRound16(Number(hEl.value) * _customRatio);
    _customDebouncedSave();
  });
  if (lock) lock.addEventListener("click", () => {
    _customLockOn = !_customLockOn;
    lock.classList.toggle("on", _customLockOn);
    if (_customLockOn) capRatio();
  });
  document.querySelectorAll(".custom-chip[data-ar]").forEach(chip => {
    chip.addEventListener("click", () => {
      _customUserEdited = true;
      _customFrac = chip.dataset.frac || null;
      // Preset click = the MAX valid size at that EXACT ratio (one click, never
      // over-cap, no second "최대 화질" press needed).
      const fr = (_customFrac || "1:1").split(":").map(Number);
      const best = _customMaxAtRatio(fr[0], fr[1]);
      if (best) { wEl.value = best[0]; hEl.value = best[1]; _customRatio = best[0] / best[1]; }
      updateCustomPreview(); saveSettings();
    });
  });
  const refBtn = document.getElementById("customRefBtn");
  if (refBtn) refBtn.addEventListener("click", async () => {
    // Pull the FIRST filled slot's ORIGINAL dimensions from the backend
    // (the thumbnail's naturalWidth would be the resized preview, not the ref).
    try {
      const d = await api("/api/refs");
      const first = (d.refs || []).find(r => !r.empty && r.w > 0 && r.h > 0);
      if (first) {
        _customUserEdited = false;   // "match reference" -> opt back into auto-follow
        _customFrac = null;          // ref dims aren't a preset ratio -> let "최대 화질" derive the ratio from these real dims
        wEl.value = first.w; hEl.value = first.h;
        _customRatio = first.w / first.h;
        _lastRefDims = first.w + "x" + first.h;   // keep auto-follow tracker in sync
        updateCustomPreview(); saveSettings();
        return;
      }
    } catch (e) {}
    showToast("레퍼런스 슬롯 1이 비어있어요", "info");
  });
  // "⬆ 최대 화질": fill W/H with the largest valid size at the CURRENT exact ratio.
  const maxBtn = document.getElementById("customMaxBtn");
  if (maxBtn) maxBtn.addEventListener("click", () => {
    let p, q;
    if (_customFrac) {
      [p, q] = _customFrac.split(":").map(Number);   // exact ratio from a preset
    } else {
      const w = Number(wEl.value), h = Number(hEl.value);
      if (!(w > 0 && h > 0)) { showToast("W·H를 먼저 입력하세요", "info"); return; }
      p = w; q = h;                                   // exact ratio from the typed values
    }
    const best = _customMaxAtRatio(p, q);
    if (!best) { showToast("계산할 수 없는 비율이에요", "error"); return; }
    _customUserEdited = true;
    wEl.value = best[0]; hEl.value = best[1];
    _customRatio = best[0] / best[1];
    updateCustomPreview(); saveSettings();
  });
  // Toggle the wrap when the user switches to/from the Custom aspect.
  const asp = document.getElementById("aspectSelect");
  if (asp) asp.addEventListener("change", toggleCustomWrap);
}

function updateRefLimitHint(model) {
  // 원본 슬롯/멘션 코드가 호출하는 진입점 — spec 기반으로 위임해 일관성 유지.
  const refHintEl = document.getElementById("refLimitHint");
  if (refHintEl) refHintEl.textContent = getModelSpec(model).refHint;
}

// ==========================================
// Prompt Sections
// ==========================================
function addPromptSection(initialText = "") {
  promptSectionCount++;
  const container = document.getElementById("promptSections");
  const div = document.createElement("div");
  div.className = "prompt-section";
  const label = document.createElement("label");
  label.className = "field-label";
  label.textContent = `Prompt ${promptSectionCount}`;
  div.appendChild(label);

  const wrap = document.createElement("div");
  wrap.className = "prompt-wrap";
  const ta = document.createElement("textarea");
  ta.className = "prompt-box prompt-section-box";
  ta.rows = 4;
  ta.placeholder = "Describe the image... Enter=Generate, Shift+Enter=newline, @ mentions refs";
  ta.value = initialText;
  ta.addEventListener("input", (e) => {
    // Normalize "@imageN" -> "[Image N]" before anything else reads the value.
    if (maybeAutoConvertMentions(e, ta)) closeMentionMenu();
    onPromptInput(e, ta);
    syncPromptHighlight(ta, { immediate: _shouldSyncImmediate(e) });
    scheduleSettingsSave();
  });
  ta.addEventListener("keyup", () => _tryShowMention(ta));
  ta.addEventListener("scroll", () => syncPromptHighlight(ta));
  // Catch a "@image1" left unsealed at the caret (user typed it then clicked
  // away without a trailing space) — full-mode convert on blur.
  ta.addEventListener("blur", () => {
    if (_autoConvertImageMentions(ta, true)) {
      syncPromptHighlight(ta, { immediate: true });
      scheduleSettingsSave();
    }
  });
  ta.addEventListener("keydown", (e) => {
    _onAtKeydown(e, ta);     // detect @ directly from the keystroke
    onPromptKeydown(e, ta);
  });
  wrap.appendChild(ta);

  const hl = document.createElement("div");
  hl.className = "prompt-highlight";
  wrap.appendChild(hl);

  div.appendChild(wrap);
  container.appendChild(div);
  syncPromptHighlight(ta);
  updateRemovePromptBtn();
}

// Escape HTML then wrap [Image N] tags in colored span
function _buildHighlightedHTML(text) {
  const esc = (s) => s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
  return esc(text).replace(/\[Image (\d+)\]/g, '<span class="mention">[Image $1]</span>')
    + "\n";  // keep trailing line so final newline is rendered
}

// Highlight overlay update.
//
// Korean IME emits many input events per second during composition, so to
// avoid rebuilding the whole overlay on every keystroke we normally batch
// via rAF. But for paste (especially held Ctrl+V) the coalesce leaves the
// overlay's innerHTML one frame behind the textarea's value — the caret
// sits where the new text should be, but the visible (overlay) text is
// still the previous frame's content, so the cursor visibly drifts ahead
// of the rendered characters. Callers pass {immediate:true} from paste
// handlers to bypass the rAF and sync synchronously.
//
// Scroll position sync is ALWAYS immediate (cheap; avoids a second
// frame of lag where the overlay is scrolled one line behind).
const _pendingHighlights = new WeakSet();
function syncPromptHighlight(textarea, opts) {
  const wrap = textarea.closest(".prompt-wrap");
  if (!wrap) return;
  const hl = wrap.querySelector(".prompt-highlight");
  if (!hl) return;
  // Always sync scroll immediately.
  hl.scrollTop = textarea.scrollTop;
  const immediate = opts && opts.immediate;
  if (immediate) {
    // Cancel any pending rAF — we're about to do the work synchronously.
    _pendingHighlights.delete(textarea);
    hl.innerHTML = _buildHighlightedHTML(textarea.value);
    hl.scrollTop = textarea.scrollTop;
    return;
  }
  if (_pendingHighlights.has(textarea)) return;
  _pendingHighlights.add(textarea);
  requestAnimationFrame(() => {
    _pendingHighlights.delete(textarea);
    hl.innerHTML = _buildHighlightedHTML(textarea.value);
    hl.scrollTop = textarea.scrollTop;
  });
}

// Decide whether this input event should bypass rAF coalescing. Paste
// (including repeated Ctrl+V) inserts large chunks at once, so we want
// the overlay content to update the same frame the textarea does.
// IME composition ("insertCompositionText" / "insertFromComposition") stays
// on the rAF path to keep per-keystroke rebuilds cheap.
function _shouldSyncImmediate(e) {
  if (!e) return false;
  const t = e.inputType || "";
  return t === "insertFromPaste"
      || t === "insertReplacementText"
      || t === "insertFromDrop"
      || t === "insertFromYank"
      || t.startsWith("deleteByCut");
}

function setupFixedPromptMention() {
  const fp = document.getElementById("fixedPrompt");
  if (fp) {
    fp.addEventListener("input", (e) => {
      if (maybeAutoConvertMentions(e, fp)) closeMentionMenu();
      onPromptInput(e, fp);
      syncPromptHighlight(fp, { immediate: _shouldSyncImmediate(e) });
      scheduleSettingsSave();
    });
    fp.addEventListener("keyup", () => _tryShowMention(fp));
    fp.addEventListener("scroll", () => syncPromptHighlight(fp));
    fp.addEventListener("blur", () => {
      if (_autoConvertImageMentions(fp, true)) {
        syncPromptHighlight(fp, { immediate: true });
        scheduleSettingsSave();
      }
    });
    fp.addEventListener("keydown", (e) => {
      _onAtKeydown(e, fp);
      onPromptKeydown(e, fp);
    });
    syncPromptHighlight(fp);
  }
}

function removePromptSection() {
  const container = document.getElementById("promptSections");
  if (container.children.length <= 1) return;
  container.removeChild(container.lastElementChild);
  promptSectionCount = container.children.length;
  container.querySelectorAll(".field-label").forEach((lbl, i) => lbl.textContent = `Prompt ${i + 1}`);
  updateRemovePromptBtn();
  saveSettings();
}

function updateRemovePromptBtn() {
  const btn = document.getElementById("removePromptBtn");
  const n = document.getElementById("promptSections").children.length;
  btn.disabled = n < 2;
  btn.style.opacity = n < 2 ? "0.4" : "1";
}

function resetSetup() {
  // 리셋 전에 기억해 둔 값은 버린다. 안 그러면 리셋 뒤 모델을 바꿀 때 옛 값으로 튄다.
  _panelWant = { ..._PANEL_WANT_EMPTY };
  if (_modelPrefs.keep_panel) _rememberPanel();
  // 기본 모델이 숨겨져 있어도 리셋이 조용히 실패하지 않게 목록부터 재구성.
  const model = defaultModel();
  rebuildModelSelect(model);
  document.getElementById("modelSelect").value = model;
  // The default model also takes 8K and a transparent background: a reset must not carry either over.
  const res = document.getElementById("resolutionSelect");
  const start = getModelSpec(model).startResolution;
  if (start && _RES_RANK[res.value] > _RES_RANK[start]) {
    // With "keep the panel" on, the remembered value is that same 8K: forget it too.
    if (_modelPrefs.keep_panel) _panelWant.resolution = start;
    res.value = preferredResolution(model);
  }
  const bg = document.getElementById("bgTransparentChk");
  if (bg && bg.checked) { bg.checked = false; onBgTransparentChange(false); }
  applyModelSpec(model);
  // Close the mention menu if it was open over a box we're about to wipe —
  // otherwise the menu keeps referencing a detached textarea and the next
  // keystroke throws because mentionTarget.textarea is no longer in the DOM.
  closeMentionMenu();
  const fp = document.getElementById("fixedPrompt");
  fp.value = "";
  // Explicitly sync the highlight overlay — setting .value doesn't fire
  // an input event, so the colored [Image N] chunks would otherwise
  // linger in the overlay layer even though the textarea is empty.
  if (typeof syncPromptHighlight === "function") syncPromptHighlight(fp);
  document.getElementById("promptSections").innerHTML = "";
  promptSectionCount = 0;
  addPromptSection("");
  clearRefs(false);
  saveSettings();
  showToast("Reset complete", "success");
}

// ==========================================
// @Mention System for [Image N] tags
// ==========================================
// Trigger the mention menu whenever the textarea's current value ends with `@`
// at the cursor position — regardless of whether the event came from input,
// keyup, or an IME composition end. Fixes two bugs:
//   - Korean IME: `input` events are suppressed during composition; the menu
//     was only appearing after the user pressed space.
//   - Direct `@` press: sometimes the first `@` char landed but input fired
//     before selectionStart updated, so the lookup saw the wrong position.
function _tryShowMention(textarea) {
  const pos = textarea.selectionStart;
  if (pos > 0 && textarea.value[pos - 1] === "@" && refFilledSlots.size > 0) {
    showMentionMenu(textarea, pos);
  } else if (mentionMenu) {
    if (textarea.value.substring(0, pos).lastIndexOf("@") === -1) {
      closeMentionMenu();
    }
  }
}

function onPromptInput(e, textarea) {
  _tryShowMention(textarea);
}

// Global IME state (only used by the gallery search debounce)
let _imeComposing = false;
document.addEventListener("compositionstart", () => { _imeComposing = true; }, true);
document.addEventListener("compositionend", (e) => {
  _imeComposing = false;
  const t = e.target;
  if (t && (t.id === "fixedPrompt" || t.classList?.contains("prompt-section-box"))) {
    setTimeout(() => _tryShowMention(t), 0);
  }
}, true);
// Safety nets so the flag can never get stuck on if the IME silently drops
// compositionend (Alt-Tab away mid-compose, window loses focus, IME switch).
window.addEventListener("blur", () => { _imeComposing = false; });
document.addEventListener("visibilitychange", () => {
  if (document.hidden) _imeComposing = false;
});

// Direct `@` keypress handler — works even when the Korean IME is active.
// On a Korean keyboard `@` is Shift+2; with Hangul mode on, the IME can
// hold the char in composition state and the mention menu wouldn't trigger
// until Space commits it. We intercept the keystroke itself and schedule a
// re-check after the browser has written the char into the textarea.
function _onAtKeydown(e, textarea) {
  // Match both the Shift+2 physical key and the produced character
  const isAt = e.key === "@" || (e.shiftKey && (e.key === "2" || e.code === "Digit2"));
  if (!isAt) return;
  // Don't preventDefault — let the @ land in the textarea naturally.
  // Then poll a few frames until it actually appears (handles IME delay).
  let tries = 0;
  const check = () => {
    tries++;
    const pos = textarea.selectionStart;
    const valueHasAt = pos > 0 && textarea.value[pos - 1] === "@";
    if (valueHasAt) {
      _tryShowMention(textarea);
      return;
    }
    if (tries < 20) setTimeout(check, 25);  // up to 500ms
  };
  setTimeout(check, 0);
}

// Treat `[Image N]` like an atomic chip: Backspace at the right edge (with
// or without a trailing space) deletes the whole tag, Delete at the left
// edge eats it forward, and Left/Right arrow jumps over it. This matches
// how mention pills work in Slack/Discord and avoids the broken "[Image"
// fragments the highlight layer can't colorize.
// Backspace also eats the trailing space that insertMention() adds, so one
// Backspace after insertion removes the whole chip + its space. Forward
// Delete only removes the bracketed tag itself — we don't want to start
// munching leading spaces the user typed on purpose.
const _MENTION_RE_LEFT  = /\[Image (\d+)\] ?$/;
const _MENTION_RE_RIGHT = /^\[Image (\d+)\]/;

function _atomicMentionEdit(e, textarea) {
  if (textarea.selectionStart !== textarea.selectionEnd) return false; // honor real selections
  const pos = textarea.selectionStart;
  const value = textarea.value;

  if (e.key === "Backspace") {
    const m = value.slice(0, pos).match(_MENTION_RE_LEFT);
    if (!m) return false;
    const start = pos - m[0].length;
    textarea.value = value.slice(0, start) + value.slice(pos);
    textarea.selectionStart = textarea.selectionEnd = start;
    syncPromptHighlight(textarea);
    scheduleSettingsSave();
    e.preventDefault();
    return true;
  }
  if (e.key === "Delete") {
    const m = value.slice(pos).match(_MENTION_RE_RIGHT);
    if (!m) return false;
    textarea.value = value.slice(0, pos) + value.slice(pos + m[0].length);
    textarea.selectionStart = textarea.selectionEnd = pos;
    syncPromptHighlight(textarea);
    scheduleSettingsSave();
    e.preventDefault();
    return true;
  }
  if (e.key === "ArrowLeft" && !e.shiftKey && !e.ctrlKey) {
    const m = value.slice(0, pos).match(/\[Image (\d+)\]$/);
    if (!m) return false;
    const np = pos - m[0].length;
    textarea.selectionStart = textarea.selectionEnd = np;
    e.preventDefault();
    return true;
  }
  if (e.key === "ArrowRight" && !e.shiftKey && !e.ctrlKey) {
    const m = value.slice(pos).match(/^\[Image (\d+)\]/);
    if (!m) return false;
    const np = pos + m[0].length;
    textarea.selectionStart = textarea.selectionEnd = np;
    e.preventDefault();
    return true;
  }
  return false;
}

function onPromptKeydown(e, textarea) {
  // Handle mention-as-chip first so backspace eats the whole [Image N]
  // before the default single-char delete fires.
  if (!mentionMenu && _atomicMentionEdit(e, textarea)) return;

  // Plain Tab moves between prompt boxes. Ctrl+Tab must fall through to the
  // document handler, which switches PROJECT — otherwise the shortcut would
  // die whenever the caret is in a prompt box (i.e. almost always).
  if (e.key === "Tab" && !mentionMenu && !e.ctrlKey) {
    e.preventDefault();
    const boxes = [...document.querySelectorAll(".prompt-section-box")];
    const fp = document.getElementById("fixedPrompt");
    const all = fp ? [fp, ...boxes] : boxes;
    const idx = all.indexOf(textarea);
    const next = e.shiftKey ? (idx - 1 + all.length) % all.length : (idx + 1) % all.length;
    all[next]?.focus();
    return;
  }

  // Enter (without Shift/Ctrl) → queue a generation.
  //   - Shift+Enter: default newline behavior
  //   - Ctrl+Enter:  handled by the document-level shortcut (setupKeyboardShortcuts).
  //                  Excluding it here prevents a double-fire (both this listener
  //                  and the document bubble-up would call generate() → 2× count).
  //   - Mention menu open: falls through to the insert-mention handler below.
  if (e.key === "Enter" && !e.shiftKey && !e.ctrlKey && !mentionMenu && !_imeComposing) {
    e.preventDefault();
    generate();
    return;
  }

  if (!mentionMenu) return;
  if (e.key === "ArrowDown") { e.preventDefault(); navigateMention(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); navigateMention(-1); }
  else if (e.key === "Enter" || e.key === "Tab") {
    e.preventDefault();
    // During Korean IME composition, Enter commits the pending char FIRST.
    // If we insert the mention now, the browser will write the @ over our
    // change as it finishes composition. Defer until compositionend fires.
    if (e.isComposing || _imeComposing) {
      const onceEnd = () => {
        textarea.removeEventListener("compositionend", onceEnd);
        setTimeout(insertMention, 0);
      };
      textarea.addEventListener("compositionend", onceEnd);
    } else {
      insertMention();
    }
  }
  else if (e.key === "Escape") { e.preventDefault(); closeMentionMenu(); }
}

function showMentionMenu(textarea, cursorPos) {
  // Idempotent: if the menu is already open for this exact `@` position,
  // don't tear it down. Previously every keyup (including arrow keys)
  // rebuilt the menu, which reset dataset.selected back to 0 — the user
  // could never navigate to Image 2 because navigateMention's increment
  // was undone by the very next keyup.
  if (mentionMenu && mentionTarget &&
      mentionTarget.textarea === textarea &&
      mentionTarget.cursorPos === cursorPos) {
    return;
  }
  closeMentionMenu();
  if (refFilledSlots.size <= 0) return;
  mentionTarget = { textarea, cursorPos };
  mentionMenu = document.createElement("div");
  mentionMenu.className = "mention-menu";
  mentionMenu.dataset.selected = "0";
  // Offer only FILLED slots — e.g. with slot 2 empty the menu lists
  // "Image 1" and "Image 3". Each button carries its real slot number.
  const slots = [...refFilledSlots].sort((a, b) => a - b);
  slots.forEach((slotNum, i) => {
    const btn = document.createElement("button");
    btn.className = "mention-item" + (i === 0 ? " active" : "");
    btn.textContent = `Image ${slotNum}`;
    btn.dataset.slot = String(slotNum);
    btn.addEventListener("mousedown", (e) => {
      e.preventDefault();
      mentionMenu.dataset.selected = String(i);
      insertMention();
    });
    mentionMenu.appendChild(btn);
  });
  document.body.appendChild(mentionMenu);

  // Reposition now AND after a short delay (in case layout wasn't settled
  // yet — IME timing, fonts loading, etc.). Without this, first rect read
  // sometimes returned 0s and menu rendered off-screen showing a blank box.
  positionMentionMenu(textarea);
  setTimeout(() => positionMentionMenu(textarea), 30);
}

function positionMentionMenu(textarea) {
  if (!mentionMenu) return;
  const rect = textarea.getBoundingClientRect();
  // If rect is still 0×0 (textarea not yet laid out / hidden), defer
  if (rect.width === 0 && rect.height === 0) return;

  const menuH = mentionMenu.offsetHeight || (refFilledSlots.size * 30 + 10);
  const menuW = mentionMenu.offsetWidth || 160;
  const vh = window.innerHeight;
  const vw = window.innerWidth;

  // Always anchor below the textarea. If no room, flip above.
  const below = rect.bottom + 4;
  const above = rect.top - menuH - 4;
  let top;
  if (below + menuH <= vh) top = below;
  else if (above >= 4) top = above;
  else top = Math.max(4, vh - menuH - 4);

  let left = Math.max(4, Math.min(rect.left + 20, vw - menuW - 4));

  mentionMenu.style.left = `${left}px`;
  mentionMenu.style.top = `${top}px`;
  mentionMenu.style.bottom = "auto";
}

function navigateMention(dir) {
  if (!mentionMenu) return;
  const items = mentionMenu.querySelectorAll(".mention-item");
  let sel = parseInt(mentionMenu.dataset.selected || "0");
  items[sel]?.classList.remove("active");
  sel = (sel + dir + items.length) % items.length;
  items[sel]?.classList.add("active");
  mentionMenu.dataset.selected = String(sel);
}

function insertMention() {
  if (!mentionMenu || !mentionTarget) return;
  // The selected button carries the real slot number in data-slot.
  const items = mentionMenu.querySelectorAll(".mention-item");
  const sel = parseInt(mentionMenu.dataset.selected || "0", 10);
  const slotNum = parseInt((items[sel] && items[sel].dataset.slot) || "1", 10);
  const tag = `[Image ${slotNum}]`;
  const ta = mentionTarget.textarea;
  // Re-read position at insert time; the stored cursorPos can be stale if
  // the IME committed more characters between "@" press and this call.
  const caret = ta.selectionStart;
  const value = ta.value;
  // Find the most recent "@" at or before the caret — that's the one we
  // opened the menu for. Fallback to the stored cursorPos if nothing found.
  let atPos = caret - 1;
  while (atPos >= 0 && value[atPos] !== "@") atPos--;
  if (atPos < 0) atPos = Math.max(0, (mentionTarget.cursorPos || 1) - 1);
  ta.value = value.substring(0, atPos) + tag + " " + value.substring(caret);
  const newCaret = atPos + tag.length + 1;
  ta.selectionStart = ta.selectionEnd = newCaret;
  ta.focus();
  if (typeof syncPromptHighlight === "function") syncPromptHighlight(ta);
  closeMentionMenu();
  scheduleSettingsSave();
}

function closeMentionMenu() {
  if (mentionMenu?.parentNode) mentionMenu.parentNode.removeChild(mentionMenu);
  mentionMenu = null;
  mentionTarget = null;
}
document.addEventListener("mousedown", (e) => {
  if (mentionMenu && !mentionMenu.contains(e.target)) closeMentionMenu();
});

// ==========================================
// Ref-slot mentions  ([Image N]  <->  @imageN)
// ==========================================
// MODEL: the prompt is the anchor. A [Image N] / @imageN mention's NUMBER is
// whatever the user wrote — the app never renumbers it. Only the FORM toggles
// with the ref-slot state:
//   - [Image N]  (blue chip)  = slot N currently holds an image
//   - @imageN    (grey text)  = slot N is empty / doesn't exist
// Delete a ref -> its slot empties -> [Image N] becomes @imageN. Add a ref
// into that slot -> @imageN becomes [Image N] again. Reorder swaps slot
// contents but the prompt text is left untouched.
//
// `@` must not be preceded by an alphanumeric (so "email@image1" is left
// alone). In typed mode the digits must be sealed by a following non-digit
// (so typing "@image1" then "2" becomes "@image12", not "[Image 1]2").
// In paste/blur/pre-generate mode end-of-string also counts as sealed.
const _MENTION_TOKEN_SEALED = /(?<![A-Za-z0-9])@[ \t]*image[ \t]*(\d+)(?=\D)/gi;
const _MENTION_TOKEN_FULL   = /(?<![A-Za-z0-9])@[ \t]*image[ \t]*(\d+)/gi;

// Convert typed/pasted "@imageN" -> "[Image N]" for slots that currently hold
// an image. Pure textarea text; the queue snapshots prompt text at
// /api/generate time so this never interacts with queue ordering.
function _autoConvertImageMentions(ta, pasteMode) {
  if (!ta || refFilledSlots.size === 0) return false;
  const value = ta.value;
  const caret = ta.selectionStart;
  const re = pasteMode ? _MENTION_TOKEN_FULL : _MENTION_TOKEN_SEALED;
  re.lastIndex = 0;
  let out = "";
  let lastIdx = 0;
  let delta = 0;          // length change applied to text strictly before caret
  let caretInMatch = -1;  // if caret lands inside a converted match, snap here
  let changed = false;
  let m;
  while ((m = re.exec(value)) !== null) {
    const n = parseInt(m[1], 10);
    if (!refFilledSlots.has(n)) continue;   // slot N not filled — leave verbatim
    const replacement = `[Image ${n}]`;
    const s = m.index;
    const end = m.index + m[0].length;
    out += value.slice(lastIdx, s) + replacement;
    lastIdx = end;
    changed = true;
    if (caret >= end) {
      delta += replacement.length - m[0].length;
    } else if (caret > s) {
      caretInMatch = out.length;
    }
  }
  if (!changed) return false;
  out += value.slice(lastIdx);
  ta.value = out;
  const newCaret = caretInMatch >= 0 ? caretInMatch : caret + delta;
  ta.selectionStart = ta.selectionEnd = Math.max(0, Math.min(newCaret, out.length));
  return true;
}

// Called from a prompt box's `input` listener. Paste/drop convert eagerly
// (the inserted chunk is complete); plain typing only converts sealed tokens.
function maybeAutoConvertMentions(e, ta) {
  if (e && e.isComposing) return false;          // mid-IME — defer
  const paste = !!e && (e.inputType === "insertFromPaste" ||
                        e.inputType === "insertFromDrop");
  return _autoConvertImageMentions(ta, paste);
}

// Two-way re-sync of every prompt mention to the current ref-slot state.
// The mention number is fixed; only the form changes:
//   [Image N] -> @imageN   when slot N is empty / out of range
//   @imageN   -> [Image N] when slot N is filled
// Called from refreshRefs() after any add/delete/reorder, and from generate()
// so the server snapshots canonical [Image N] for every filled slot.
// Returns true if any box changed.
function syncMentionsToRefSlots() {
  const boxes = [document.getElementById("fixedPrompt"),
                 ...document.querySelectorAll(".prompt-section-box")];
  let any = false;
  boxes.forEach(ta => {
    if (!ta) return;
    let v = ta.value;
    // de-activate: [Image N] -> @imageN when slot N no longer holds an image
    v = v.replace(/\[Image (\d+)\]/g, (m, n) =>
      refFilledSlots.has(parseInt(n, 10)) ? m : `@image${n}`);
    // activate: @imageN -> [Image N] when slot N is filled
    v = v.replace(_MENTION_TOKEN_FULL, (m, n) =>
      refFilledSlots.has(parseInt(n, 10)) ? `[Image ${parseInt(n, 10)}]` : m);
    if (v !== ta.value) {
      ta.value = v;
      any = true;
      if (typeof syncPromptHighlight === "function") {
        syncPromptHighlight(ta, { immediate: true });
      }
    }
  });
  return any;
}

// ==========================================
// Naming Controls
// ==========================================
function toggleNaming() {
  const cb = document.getElementById("namingSwitch");
  cb.checked = !cb.checked;
  updateNamingControls();
  saveSettings();
}

function updateNamingControls() {
  const on = document.getElementById("namingSwitch").checked;
  document.getElementById("namingGrid").classList.toggle("disabled", !on);
  const tog = document.getElementById("namingToggle");
  if (tog) tog.classList.toggle("active", on);
}

// ==========================================
// Reference Images
// ==========================================
// Render an empty ref slot — a placeholder that holds slot number i so the
// [Image i+1] mention keeps its meaning. The whole cell is a drop target
// (fill it) and a reorder drop target; clicking opens the file picker.
function _renderEmptyRefSlot(cell, i) {
  // Structurally mirror a filled cell — media box + label + button — so an
  // empty slot is exactly the same height and the grid columns line up.
  cell.className = "ref-cell ref-cell-empty";
  cell.title = `Image ${i + 1} — empty slot. Drop or click to fill.`;
  const IDLE_HINT = "비어 있음";
  const DROP_HINT = "여기에 놓기";

  const media = document.createElement("div");
  media.className = "ref-media ref-empty-media";
  const hint = document.createElement("div");
  hint.className = "ref-empty-hint";
  hint.textContent = IDLE_HINT;
  media.appendChild(hint);
  cell.appendChild(media);

  const lbl = document.createElement("div");
  lbl.className = "ref-label";
  lbl.textContent = `[Image ${i + 1}]`;
  cell.appendChild(lbl);

  // Sits in the same row as a filled cell's Change button -> equal height.
  // A <label for> rather than a <button>: WebView2 refuses a programmatic
  // .click() on a file input, but a label's own activation is a real user
  // gesture, so the picker opens on both Windows and macOS.
  const fillBtn = document.createElement("label");
  fillBtn.className = "ref-change";
  fillBtn.textContent = "채우기";
  fillBtn.setAttribute("for", "refSlotInput");
  fillBtn.addEventListener("pointerdown", (e) => { e.stopPropagation(); _refSlotTarget = i; });
  fillBtn.addEventListener("click", (e) => e.stopPropagation());
  cell.appendChild(fillBtn);

  // Clicking anywhere else in the empty cell does the same thing.
  cell.addEventListener("click", () => replaceRef(i));
  const clearHover = () => {
    cell.classList.remove("reorder-over");
    cell.classList.remove("drop-target");
    hint.textContent = IDLE_HINT;
  };
  cell.addEventListener("dragover", (e) => {
    if (!e.dataTransfer) return;
    e.preventDefault();
    if (e.dataTransfer.types.includes("application/x-nb-ref-reorder")) {
      e.dataTransfer.dropEffect = "move";
      cell.classList.add("reorder-over");
    } else {
      cell.classList.add("drop-target");
    }
    // Make it unmistakable that this drop goes INTO this slot (vs adding a
    // brand-new image when dropped on empty ref-area space).
    hint.textContent = DROP_HINT;
  });
  cell.addEventListener("dragleave", (e) => {
    if (!cell.contains(e.relatedTarget)) clearHover();
  });
  cell.addEventListener("drop", async (e) => {
    e.preventDefault();
    e.stopPropagation();
    clearHover();
    const reorderRaw = e.dataTransfer ? e.dataTransfer.getData("application/x-nb-ref-reorder") : "";
    if (reorderRaw !== "" && reorderRaw != null) {
      const from = parseInt(reorderRaw, 10);
      if (!Number.isNaN(from) && from !== i) reorderRefs(from, i);
      return;
    }
    await _fillSlotFromDrop(e, i);
  });
}

// The gallery card being dragged right now. The path inside the drag itself is not proof: any web page can put one
// under the same name into a picture people drag from it, and the app would then open that path.
let _cardDrag = "";
function _draggedCard(e) {
  const p = e.dataTransfer?.getData("application/x-nb-gallery-path") || "";
  return p && p === _cardDrag ? p : "";
}

// Fill slot i from a drop event (gallery-card internal drag or external file).
async function _fillSlotFromDrop(e, i) {
  const internalPath = _draggedCard(e);
  if (internalPath) {
    const r = await api(`/api/refs/replace-from-path/${i}`, {
      method: "POST", body: { filepath: internalPath },
    });
    if (r.ok) {
      if (!r.unchanged) await refreshRefs();
      showToast(r.unchanged ? "Same image — no change" : "Reference set", "success");
    } else {
      showToast(r.error || "Failed", "error");
    }
    return true;
  }
  const files = e.dataTransfer?.files;
  if (files && files.length) {
    const f = files[0];
    const ext = (f.name || "").split(".").pop().toLowerCase();
    if (!["png", "jpg", "jpeg", "webp", "bmp"].includes(ext)) {
      showToast("Unsupported format", "warn");
      return true;
    }
    const form = new FormData();
    form.append("file", f);
    const r = await api(`/api/refs/replace/${i}`, { method: "POST", body: form });
    if (r.ok) { await refreshRefs(); showToast("Reference set", "success"); }
    else { showToast(r.error || "Failed", "error"); }
    return true;
  }
  return false;
}

// ==========================================
// Reference hover preview
// ==========================================
// Hovering a filled ref cell pops a large preview next to it. The image comes
// from /api/refs/preview/<idx>, which reads the IN-MEMORY PIL copy — so it
// works identically for clipboard pastes, gallery images, uploads and external
// files, and still works if the original file was moved or deleted afterwards.
// The popup is passive: pointer-events none, never a drop target, and it hides
// on any gesture that could conflict (drag, scroll, click, key, blur).
let _refHoverEl = null;
let _refHoverTimer = null;
let _refHoverIdx = -1;
const REF_HOVER_DELAY = 220;   // don't flash while the pointer sweeps across

function _ensureRefHoverEl() {
  if (_refHoverEl && document.body.contains(_refHoverEl)) return _refHoverEl;
  const el = document.createElement("div");
  el.id = "refHoverPreview";
  el.className = "ref-hover-preview";
  el.innerHTML = '<img alt=""><div class="rhp-cap"></div>';
  document.body.appendChild(el);
  _refHoverEl = el;
  return el;
}

function hideRefHover() {
  if (_refHoverTimer) { clearTimeout(_refHoverTimer); _refHoverTimer = null; }
  _refHoverIdx = -1;
  if (_refHoverEl) {
    _refHoverEl.classList.remove("show");
    // Drop the bytes so a big ref isn't held in the decoder while hidden.
    const im = _refHoverEl.querySelector("img");
    if (im) im.removeAttribute("src");
  }
}

// Place the popup beside `cell`, preferring the right (the ref grid lives in
// the left sidebar). Clamped so it never leaves the viewport.
function _positionRefHover(el, cell) {
  const r = cell.getBoundingClientRect();
  const vw = window.innerWidth, vh = window.innerHeight;
  const w = el.offsetWidth || 320, h = el.offsetHeight || 320;
  const GAP = 12;
  let left = r.right + GAP;
  if (left + w > vw - 8) left = r.left - GAP - w;   // no room right -> flip left
  if (left < 8) left = Math.max(8, Math.min(r.left, vw - w - 8));
  let top = r.top + r.height / 2 - h / 2;
  top = Math.max(8, Math.min(top, vh - h - 8));
  el.style.left = left + "px";
  el.style.top = top + "px";
}

function showRefHover(cell, idx, ref, stamp) {
  const el = _ensureRefHoverEl();
  _refHoverIdx = idx;
  const im = el.querySelector("img");
  const cap = el.querySelector(".rhp-cap");
  const dims = (ref && ref.w && ref.h) ? `${ref.w} x ${ref.h}` : "";
  const name = (ref && ref.filename) ? ref.filename : `Image ${idx + 1}`;
  cap.textContent = dims ? `${name}  ·  ${dims}` : name;
  im.onload = () => {
    if (_refHoverIdx !== idx) return;         // pointer already moved on
    el.classList.add("show");
    _positionRefHover(el, cell);              // re-place once real size is known
  };
  im.onerror = () => { if (_refHoverIdx === idx) hideRefHover(); };
  im.src = `/api/refs/preview/${idx}?size=900&t=${stamp}`;
  _positionRefHover(el, cell);
}

function _wireRefHover(cell, media, idx, ref, stamp) {
  media.addEventListener("mouseenter", () => {
    if (_refHoverTimer) clearTimeout(_refHoverTimer);
    _refHoverTimer = setTimeout(() => showRefHover(cell, idx, ref, stamp), REF_HOVER_DELAY);
  });
  media.addEventListener("mouseleave", hideRefHover);
  // A drag must never fight the popup (it would sit under the cursor and the
  // cell is a reorder drag source).
  cell.addEventListener("dragstart", hideRefHover);
  media.addEventListener("mousedown", hideRefHover);
}

// Global escape hatches — anything that moves the cell out from under the
// popup, or takes focus away, kills it.
document.addEventListener("scroll", hideRefHover, true);
window.addEventListener("blur", hideRefHover);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideRefHover(); });

async function refreshRefs() {
  // Cells are about to be destroyed and rebuilt — drop any open popup so it
  // can't linger pointing at a slot that no longer exists.
  hideRefHover();
  const d = await api("/api/refs");
  refCount = d.count || 0;
  refSlotCount = d.slot_count || (d.refs ? d.refs.length : 0);
  _lastRefs = d.refs || [];
  // Atlas mode: with references the picture goes to the model's edit endpoint, whose list can differ
  // (GPT 2.6 Flare edit has no 1K 1:1) - the panel follows.
  if (atlasMode() && (refCount > 0) !== _atlasEditShown) _reapplyPanel();
  _syncRefSettings();
  refFilledSlots = new Set();
  (d.refs || []).forEach((ref, i) => { if (!ref.empty) refFilledSlots.add(i + 1); });
  // Auto-follow slot-1 dimensions into the Custom inputs (no chip click needed).
  if (typeof _applyCustomRefFill === "function") _applyCustomRefFill(d.refs);
  // A ref slot just changed (add/delete/reorder). Re-sync every prompt
  // mention to slot state: [Image N] de-activates to @imageN text when slot N
  // is empty, @imageN re-activates to [Image N] when slot N is filled. The
  // mention NUMBER never changes — the prompt is the anchor.
  if (syncMentionsToRefSlots()) {
    closeMentionMenu();
    // App-initiated normalisation, not a user edit: opening a project whose
    // reference file has gone missing rewrites "[Image 1]" to "@image1", and
    // that alone used to mark the project unsaved — so closing it right after
    // opening asked to save something the user never changed.
    saveSettings({ auto: true });
  }
  const grid = document.getElementById("refGrid");
  const empty = document.getElementById("refEmpty");
  grid.innerHTML = "";
  if (!d.refs || d.refs.length === 0) { empty.style.display = "block"; return; }
  empty.style.display = "none";
  d.refs.forEach((ref, i) => {
    const cell = document.createElement("div");
    if (ref.empty) { _renderEmptyRefSlot(cell, i); grid.appendChild(cell); return; }
    cell.className = "ref-cell" + (ref.pinned ? " pinned" : "");

    // Drag-to-reorder: the whole cell is a drag source. The payload is the
    // cell's index under a private MIME type so drop handlers can tell a
    // reorder apart from an external file drop or a gallery-card drag.
    cell.draggable = true;
    cell.addEventListener("dragstart", (e) => {
      e.dataTransfer.setData("application/x-nb-ref-reorder", String(i));
      e.dataTransfer.effectAllowed = "move";
      cell.classList.add("reorder-dragging");
    });
    cell.addEventListener("dragend", () => {
      cell.classList.remove("reorder-dragging");
      cell.classList.remove("reorder-over");
    });
    cell.addEventListener("dragover", (e) => {
      if (e.dataTransfer && e.dataTransfer.types.includes("application/x-nb-ref-reorder")) {
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        cell.classList.add("reorder-over");
      }
    });
    cell.addEventListener("dragleave", (e) => {
      // relatedTarget is where the pointer went; only clear when it left the cell.
      if (!cell.contains(e.relatedTarget)) cell.classList.remove("reorder-over");
    });

    // Drop policy (v2008):
    //   - Reorder drag (another ref cell)        -> move this slot
    //   - Drop on the Change button of this slot -> REPLACE this slot
    //   - Drop anywhere else on the cell         -> fall through to refArea (ADD)
    //
    // Earlier builds (v2005-v2007) also supported a "hover-hold" on the
    // cell image to replace, but the UX was unreliable and confusing. The
    // Change button is now the only REPLACE target.
    cell.addEventListener("drop", async (e) => {
      // Reorder drag from another ref cell — handled before everything else.
      const reorderRaw = e.dataTransfer ? e.dataTransfer.getData("application/x-nb-ref-reorder") : "";
      if (reorderRaw !== "" && reorderRaw != null) {
        e.preventDefault();
        e.stopPropagation();
        cell.classList.remove("reorder-over");
        const from = parseInt(reorderRaw, 10);
        if (!Number.isNaN(from) && from !== i) reorderRefs(from, i);
        return;
      }
      const onChangeBtn = e.target.closest(".ref-change");
      if (!onChangeBtn) {
        // No preventDefault / no stopPropagation -> bubbles to refArea's
        // ondrop="onRefDrop(event)" which runs the ADD path.
        return;
      }
      e.preventDefault();
      e.stopPropagation();
      onChangeBtn.classList.remove("drop-target");

      // Internal drag from a gallery card: replace this cell with the
      // gallery image (JSON body, no file upload needed). Server-side
      // duplicate guard keeps ref_path_list unique.
      const internalPath = _draggedCard(e);
      if (internalPath) {
        const r = await api(`/api/refs/replace-from-path/${i}`, {
          method: "POST",
          body: { filepath: internalPath },
        });
        if (r.ok) {
          if (!r.unchanged) await refreshRefs();
          showToast(r.unchanged ? "Same image — no change" : "Reference replaced", "success");
        } else {
          showToast(r.error || "Replace failed", "error");
        }
        return;
      }

      const files = e.dataTransfer?.files;
      if (!files || !files.length) return;
      const f = files[0];
      const ext = (f.name || "").split(".").pop().toLowerCase();
      if (!["png", "jpg", "jpeg", "webp", "bmp"].includes(ext)) {
        showToast("Unsupported format", "warn");
        return;
      }
      // Replace in place — server-side endpoint preserves position + pin state.
      const form = new FormData();
      form.append("file", f);
      const r = await api(`/api/refs/replace/${i}`, { method: "POST", body: form });
      if (r.ok) {
        await refreshRefs();
        showToast("Reference replaced", "success");
      } else {
        showToast(r.error || "Replace failed", "error");
      }
    });

    // Media frame with image + overlay buttons
    const media = document.createElement("div");
    media.className = "ref-media";

    // One stamp per cell render, shared by the thumbnail and the hover
    // preview, so a replaced slot busts both caches together.
    const _stamp = Date.now();
    const img = document.createElement("img");
    img.src = `/api/refs/thumb/${i}?t=${_stamp}`;
    img.alt = `ref ${i + 1}`;
    // Kill the native image drag so dragging the thumbnail moves the whole
    // cell (reorder) instead of starting an image drag with no payload.
    img.draggable = false;
    media.appendChild(img);

    const pinBtn = document.createElement("button");
    pinBtn.className = "ref-pin" + (ref.pinned ? " pinned" : "");
    pinBtn.textContent = "Pin";
    pinBtn.title = ref.pinned ? "Unpin" : "Pin";
    pinBtn.addEventListener("click", () => togglePin(i));
    media.appendChild(pinBtn);

    const rmBtn = document.createElement("button");
    rmBtn.className = "ref-remove";
    rmBtn.textContent = "\u00D7";
    rmBtn.title = "Remove";
    rmBtn.addEventListener("click", () => removeRef(i));
    media.appendChild(rmBtn);

    cell.appendChild(media);
    // Hover -> large preview beside the cell (all ref sources, file-independent)
    _wireRefHover(cell, media, i, ref, _stamp);

    // Right-click = copy this reference to the clipboard at full resolution,
    // matching the gallery card. The hover preview is showing at this moment,
    // so drop it or it sits on top of the toast.
    cell.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      hideRefHover();
      copyRefToClipboard(i);
    });

    // [Image N] label
    const lbl = document.createElement("div");
    lbl.className = "ref-label";
    lbl.textContent = `[Image ${i + 1}]`;
    cell.appendChild(lbl);

    // Change button — doubles as an explicit drop-to-replace target so the
    // user can disambiguate ADD vs REPLACE without needing empty real estate.
    // <label for> not <button>: see the empty-slot cell — a label activation is
    // a real user gesture, which the file picker requires in WebView2.
    const chgBtn = document.createElement("label");
    chgBtn.className = "ref-change";
    chgBtn.textContent = "Change";
    chgBtn.setAttribute("for", "refSlotInput");
    chgBtn.addEventListener("pointerdown", () => { _refSlotTarget = i; });
    // Counter pattern — child-less button so this is mostly defensive, but
    // matches the refArea dragDepth style.
    let _chgDragDepth = 0;
    chgBtn.addEventListener("dragenter", (e) => {
      // A reorder drag isn't a replace — don't show the replace highlight.
      if (e.dataTransfer && e.dataTransfer.types.includes("application/x-nb-ref-reorder")) return;
      e.preventDefault();
      _chgDragDepth++;
      chgBtn.classList.add("drop-target");
    });
    chgBtn.addEventListener("dragover", (e) => {
      if (e.dataTransfer && e.dataTransfer.types.includes("application/x-nb-ref-reorder")) return;
      e.preventDefault();
    });
    chgBtn.addEventListener("dragleave", () => {
      _chgDragDepth = Math.max(0, _chgDragDepth - 1);
      if (_chgDragDepth === 0) chgBtn.classList.remove("drop-target");
    });
    cell.appendChild(chgBtn);

    grid.appendChild(cell);
  });
}

// v2026-05-1101: Native browser file picker via the hidden <input type="file"
// multiple> in index.html. Replaces the tkinter askopenfilenames route, which
// was unreliable in PyInstaller+WebView2 (often returned only the first of
// several Ctrl/Shift-selected files). Same /api/refs/upload endpoint as the
// drag-and-drop path, so all the dedupe + slot-limit + PIL validation runs
// once in `upload_refs` regardless of how the file got picked.
async function onRefFilesChosen(inputEl) {
  const files = inputEl.files;
  showToast(`Picked ${files ? files.length : 0} file(s)...`, "info");
  if (!files || !files.length) return;
  const form = new FormData();
  let appended = 0;
  for (const f of files) { form.append("files", f); appended++; }
  if (appended === 0) {
    showToast("No valid files", "warn");
    inputEl.value = "";
    return;
  }
  try {
    const d = await api("/api/refs/upload", { method: "POST", body: form });
    if (d?.ok && d.added > 0) {
      refreshRefs();
      showToast(`Added ${d.added}/${appended} image(s)`, "success");
      if (d.skipped?.length) showToast(d.skipped[0], "warn");
    } else if (d?.ok && d.added === 0) {
      // Say WHY. "0 added" alone sent people hunting for a bug when the real
      // answer was an unsupported format (HEIC, mostly) or a duplicate.
      showToast(d.skipped?.length ? d.skipped[0]
                                  : `${appended}장 중 0장 추가됨 (이미 있거나 슬롯이 가득 찼습니다)`, "warn");
    } else {
      showToast(d?.error || "Upload failed", "error");
    }
  } catch (e) {
    showToast("Upload exception: " + (e.message || e), "error");
  }
  // Reset so picking the same file twice in a row still fires onchange.
  inputEl.value = "";
}

// Compatibility stub: any old caller (or a stale event wired up elsewhere)
// gets routed to the same hidden input. The native click is treated as a
// user gesture because it inherits from the original handler frame.
async function browseRefImages() {
  const inp = document.getElementById("refFileInput");
  if (inp) inp.click();
}
// Clicking an empty slot (or a filled slot's Change button) opens the BROWSER's
// file picker, not the server-side tkinter dialog. On macOS that dialog can
// never work — Tk has to own the main thread and every Flask request runs on a
// worker thread — so adding a reference by clicking just failed. This posts to
// the same endpoint as dropping a file onto the slot, which was already proven.
let _refSlotTarget = -1;
function replaceRef(idx) {
  const inp = document.getElementById("refSlotInput");
  if (!inp) {   // very old markup — fall back to the legacy server dialog
    api("/api/browse-replace-ref", { method: "POST", body: { index: idx } })
      .then(d => { if (d.ok) { refreshRefs(); showToast("Reference replaced", "success"); } });
    return;
  }
  _refSlotTarget = idx;
  // Called straight from a click handler, so user activation is still live and
  // Chromium/WebView2 allows this. The Change / 채우기 controls are <label for>
  // elements that do not need it at all.
  inp.click();
}

async function onRefSlotFileChosen(inputEl) {
  const idx = _refSlotTarget;
  _refSlotTarget = -1;
  const f = inputEl.files && inputEl.files[0];
  inputEl.value = "";            // same file twice in a row must still fire
  if (!f || idx < 0) return;
  const ext = (f.name || "").split(".").pop().toLowerCase();
  if (!["png", "jpg", "jpeg", "webp", "bmp"].includes(ext)) {
    showToast("지원하지 않는 형식입니다 (png · jpg · webp · bmp)", "warn");
    return;
  }
  const form = new FormData();
  form.append("file", f);
  const r = await api(`/api/refs/replace/${idx}`, { method: "POST", body: form });
  if (r.ok) { await refreshRefs(); showToast("Reference set", "success"); }
  else showToast(r.error || "Failed", "error");
}
async function removeRef(idx) {
  // Delete = empty slot `idx` on the server. refreshRefs() then re-syncs the
  // prompt: [Image idx+1] de-activates to @imageN text; every other slot
  // (and its mention) keeps its number. No shifting.
  await api(`/api/refs/${idx}`, { method: "DELETE" });
  await refreshRefs();
  scheduleSettingsSave();
}
async function togglePin(idx) { await api(`/api/refs/pin/${idx}`, { method: "POST" }); refreshRefs(); }
async function clearRefs(pp = true) {
  // Server empties non-pinned slots; refreshRefs() re-syncs the prompt
  // (cleared slots' [Image N] become @imageN text).
  await api("/api/refs/clear", { method: "POST", body: { preserve_pinned: pp } });
  await refreshRefs();
  scheduleSettingsSave();
}

// SWAP the contents of slot `from` and slot `to`. Dragging a ref cell onto
// another cell swaps exactly those two slots — the dragged image lands in the
// target slot, the target's old content moves to the dragged slot, and
// NOTHING ELSE MOVES. Dropping onto an empty slot is therefore a clean "move
// there" (the dragged slot becomes empty). This is NOT an insertion shift:
// dragging slot 4 onto slot 2 leaves slot 3 exactly where it was.
//
// The prompt text is not touched — refreshRefs -> syncMentionsToRefSlots
// re-resolves [Image N] <-> @imageN against the new slot-filled state.
async function reorderRefs(from, to) {
  const n = refSlotCount;
  if (from === to || from < 0 || from >= n || to < 0 || to >= n) return;
  // order[newPos] = oldSlotIndex — identity with `from` and `to` swapped.
  const order = [...Array(n).keys()];
  const tmp = order[from];
  order[from] = order[to];
  order[to] = tmp;
  const r = await api("/api/refs/reorder", { method: "POST", body: { order } });
  if (!r || !r.ok) { showToast((r && r.error) || "Move failed", "error"); return; }
  await refreshRefs();
  scheduleSettingsSave();
  showToast("Reference moved", "success");
}

// Counter avoids flashing the border when the cursor crosses a child element
let _refAreaDragDepth = 0;
function onRefDragEnter(e) {
  // A ref-cell reorder drag stays inside the grid — don't light up the whole
  // ref area as an "add here" drop zone for it.
  if (e.dataTransfer?.types.includes("application/x-nb-ref-reorder")) return;
  e.preventDefault();
  _refAreaDragDepth++;
  document.getElementById("refArea").classList.add("dragover");
}
function onRefDragLeave(e) {
  _refAreaDragDepth = Math.max(0, _refAreaDragDepth - 1);
  if (_refAreaDragDepth === 0) document.getElementById("refArea").classList.remove("dragover");
}
async function onRefDrop(e) {
  e.preventDefault();
  _refAreaDragDepth = 0;
  document.getElementById("refArea").classList.remove("dragover");

  // 0) Reorder drag dropped on empty ref-area space (not on a cell) — treat
  //    it as "move to the end". Drops onto a cell are handled by that cell's
  //    own drop listener, which stops propagation before reaching here.
  const reorderRaw = e.dataTransfer?.getData("application/x-nb-ref-reorder");
  if (reorderRaw !== "" && reorderRaw != null) {
    const from = parseInt(reorderRaw, 10);
    if (!Number.isNaN(from) && refSlotCount > 0) reorderRefs(from, refSlotCount - 1);
    return;
  }

  // 1) Internal drag from a gallery card
  const internalPath = _draggedCard(e);
  if (internalPath) {
    const d = await api("/api/gallery/use-as-ref", { method: "POST", body: { filepath: internalPath } });
    if (d.ok) { refreshRefs(); showToast("Added as reference", "success"); }
    else { showToast(d.error || "Failed to add", "error"); }
    return;
  }

  // 2) Actual file blob(s) in dataTransfer.files — external file drag,
  //    clipboard-paste, or web image drag when Chromium pre-downloaded it.
  const files = e.dataTransfer?.files;
  if (files?.length) {
    const form = new FormData();
    for (const f of files) {
      const ext = f.name.split(".").pop().toLowerCase();
      if (["png", "jpg", "jpeg", "webp", "bmp"].includes(ext)) form.append("files", f);
    }
    if ([...form.entries()].length) {
      const d = await api("/api/refs/upload", { method: "POST", body: form });
      if (d.added > 0) { refreshRefs(); showToast(`Added ${d.added} image(s)`, "success"); }
      else { showToast("Slots are full — drop onto a slot to replace it", "warn"); }
      return;
    }
  }

  // 3) URL fallback — web image drag without a pre-downloaded blob.
  //    Chromium keeps the image URL in text/uri-list / text/html / text/plain.
  //    Fetch() from the renderer is blocked by CORS for most image hosts,
  //    so the server downloads it for us.
  const url = _extractImageUrlFromDrag(e.dataTransfer);
  if (url) {
    showToast("Downloading image...", "info");
    const d = await api("/api/refs/download-url", { method: "POST", body: { url } });
    if (d.ok) { refreshRefs(); showToast("Added from web", "success"); }
    else { showToast(d.error || "Download failed", "error"); }
    return;
  }

  showToast("No supported image in drop", "warn");
}

// Pull the first usable http(s) image URL out of a DataTransfer. Tries
// text/uri-list first (standard), then <img src="..."> from text/html,
// then text/plain as a last resort.
function _extractImageUrlFromDrag(dt) {
  if (!dt) return null;

  const uriList = dt.getData("text/uri-list");
  if (uriList) {
    for (const line of uriList.split(/\r?\n/)) {
      const s = line.trim();
      if (s && !s.startsWith("#") && /^https?:\/\//i.test(s)) return s;
    }
  }

  const html = dt.getData("text/html");
  if (html) {
    const m = html.slice(0, 65536).match(/<img[^>]+src\s*=\s*["']([^"']+)["']/i);
    if (m && /^https?:\/\//i.test(m[1])) return m[1];
  }

  const plain = (dt.getData("text/plain") || "").trim();
  if (/^https?:\/\//i.test(plain)) return plain;

  return null;
}

// ==========================================
// Gallery
// ==========================================

// Skeletons are placeholders for images the project on screen still owes us.
// They used to be fire-and-forget DOM: added once at Generate time, removed one
// per event. Switching tabs mid-batch wiped them and coming back never brought
// them back, so a tab that was still working looked idle. Their count is now
// DERIVED from that project's outstanding queue, which every relevant response
// carries — so it is right no matter which tab you are looking at.
const SKELETON_HTML =
  '<div class="skel-img"></div><div class="skel-line"></div><div class="skel-line"></div>' +
  '<div class="skel-chips"><div class="skel-chip" style="width:56px"></div>' +
  '<div class="skel-chip" style="width:88px"></div></div>';

function syncSkeletons(n) {
  const grid = document.getElementById("galleryGrid");
  if (!grid) return;
  n = Math.max(0, Math.min(Math.floor(n) || 0, 100));
  const have = [...grid.querySelectorAll(".skeleton")];
  if (have.length === n) return;          // no DOM churn => the shimmer never restarts
  for (let i = n; i < have.length; i++) have[i].remove();
  for (let i = have.length; i < n; i++) {
    const s = document.createElement("div");
    s.className = "skeleton";
    s.innerHTML = SKELETON_HTML;
    grid.insertBefore(s, grid.firstChild);
  }
  if (n > 0) {
    const empty = document.getElementById("emptyState");
    if (empty) empty.style.display = "none";
  }
}

// Progress bar + labels for the project on screen. Without this, switching to a
// tab left the previous project's "Generating… 3/8" sitting there.
function applyProjectProgress(d) {
  const fill = document.getElementById("progressFill");
  const label = document.getElementById("progressLabel");
  const status = document.getElementById("statusLabel");
  if (!fill || !label || !status) return;
  const done = d.done || 0, failed = d.failed || 0, total = d.total || 0;
  if (d.generating) {
    updateGenUI(true, d.outstanding || 0);
    updateProgress(done + failed, total, d.outstanding || 0);
    return;
  }
  updateGenUI(false, 0);
  if (total > 0) {
    label.textContent = `Done  ok ${done}  fail ${failed}`;
    fill.style.width = done > 0 ? "100%" : "0%";
    status.textContent = `Completed  ${done} image(s) saved`;
  } else {
    label.textContent = "Idle";
    fill.style.width = "0%";
    status.textContent = "Ready";
  }
}

// Card DOM reused across refreshes, keyed by file path.
const _cardEls = new Map();
let _cardThumbSize = -1;

// Cards sit after the skeletons, in list order. Only moves a card when it is
// actually in the wrong place — a needless insertBefore restarts CSS
// transitions and forces layout.
function _placeCard(grid, card, prevCard) {
  const cur = card.previousElementSibling;
  if (card.parentNode === grid) {
    if (prevCard ? cur === prevCard
                 : (cur === null || cur.classList.contains("skeleton"))) return;
  }
  if (prevCard) {
    grid.insertBefore(card, prevCard.nextSibling);
    return;
  }
  const skels = grid.querySelectorAll(".skeleton");
  const after = skels.length ? skels[skels.length - 1].nextSibling : grid.firstChild;
  grid.insertBefore(card, after);
}

// Only the parts of a card that can change while it stays on screen.
function _updateGalleryCard(card, item) {
  card._item = item;
  card.classList.toggle("selected", selectedPaths.includes(item.filepath));
  card.classList.toggle("previewing", item.filepath === _previewPath);
  const fav = card._favBtn;
  if (fav) {
    const label = item.favorite ? "Favorited" : "Favorite";
    if (fav.textContent !== label) fav.textContent = label;
    fav.classList.toggle("active", !!item.favorite);
  }
}

async function refreshGallery() {
  const d = await api("/api/gallery");
  if (!d.items) return;
  const grid = document.getElementById("galleryGrid");
  const empty = document.getElementById("emptyState");
  const search = document.getElementById("gallerySearch").value.toLowerCase();

  // Placeholders belong to the project this gallery came from — not to
  // whatever the global isGenerating flag last saw.
  syncSkeletons(d.generating ? (d.outstanding || 0) : 0);
  applyProjectProgress(d);

  let items = d.items;
  if (favoritesOnly) items = items.filter(it => it.favorite);
  if (search) items = items.filter(it =>
    (it.prompt || "").toLowerCase().includes(search) ||
    (it.filename || "").toLowerCase().includes(search)
  );

  allGalleryPaths = items.map(it => it.filepath);

  if (items.length === 0 && !grid.querySelector(".skeleton")) {
    if (empty) empty.style.display = "block";
  } else {
    if (empty) empty.style.display = "none";
  }

  document.getElementById("countBadge").textContent = `${d.count} images`
    + (selectedPaths.length > 1 ? ` (${selectedPaths.length} selected)` : "");

  const thumbSize = getThumbSize();
  // Thumbnails are addressed by size; changing it invalidates every <img>.
  if (thumbSize !== _cardThumbSize) {
    _cardThumbSize = thumbSize;
    _cardEls.forEach(c => c.remove());
    _cardEls.clear();
  }
  // Drop cards for images that are gone (deleted, filtered out, other project).
  const livePaths = new Set(items.map(it => it.filepath));
  for (const [fpath, el] of [..._cardEls]) {
    if (!livePaths.has(fpath)) { el.remove(); _cardEls.delete(fpath); }
  }

  let prevCard = null;
  items.forEach(item => {
    // Reuse the existing card. Rebuilding all of them on every refresh — and a
    // refresh fires on every finished image — made the whole grid blink and
    // re-fetch each thumbnail, which is the stutter you see when a new image
    // lands. Only what changed gets touched now.
    let card = _cardEls.get(item.filepath);
    if (card) {
      _updateGalleryCard(card, item);
      _placeCard(grid, card, prevCard);
      prevCard = card;
      return;
    }
    card = document.createElement("div");
    _cardEls.set(item.filepath, card);
    card._item = item;
    card.className = "card" + (selectedPaths.includes(item.filepath) ? " selected" : "")
      + (item.filepath === _previewPath ? " previewing" : "");
    card.dataset.path = item.filepath;

    // Allow dragging the card onto the reference area to "Use as Ref".
    // Custom MIME type so onRefDrop can distinguish internal drags from
    // OS file drops (which use dataTransfer.files).
    card.draggable = true;
    card.addEventListener("dragstart", (e) => {
      _cardDrag = item.filepath;
      try {
        e.dataTransfer.effectAllowed = "copy";
        e.dataTransfer.setData("application/x-nb-gallery-path", item.filepath);
        e.dataTransfer.setData("text/plain", item.filepath);
      } catch (_) {}
      // Relay for the PREVIEW window: native OLE drop between two WebView2
      // windows in one process can deadlock, so the viewer refuses the
      // native drop and consumes this instead (dragend posts the release
      // point; the viewer polls and matches it against its own bounds).
      api("/api/viewer/drag", { method: "POST", body: { filepath: item.filepath } }).catch(() => {});
    });
    card.addEventListener("dragend", (e) => {
      _cardDrag = "";
      // Relay ONLY when no native target accepted the drop (dropEffect
      // "none"): a drop the ref area (or any in-app target) already handled
      // must not ALSO reach the viewer — the windows can overlap, and the
      // viewer's bounds check alone can't tell who was on top.
      if (e.dataTransfer && e.dataTransfer.dropEffect !== "none") return;
      api("/api/viewer/drag_end", {
        method: "POST",
        body: { filepath: item.filepath, x: e.screenX, y: e.screenY },
      }).catch(() => {});
    });

    // --- Media frame ---
    // Rule 1: Dynamic aspect ratio. Parse generation aspect string ("16:9")
    //         and inject as --card-ar decimal so the container follows the
    //         image's generated aspect.
    // Rule 2: Fallback handled by .card-img CSS (width/height 100%, contain).
    const frame = document.createElement("div");
    frame.className = "media-frame";
    if (item.aspect && /^\d+:\d+$/.test(item.aspect)) {
      const [aw, ah] = item.aspect.split(":").map(Number);
      if (aw > 0 && ah > 0) {
        frame.style.setProperty("--card-ar", (aw / ah).toFixed(4));
      }
    }
    const img = document.createElement("img");
    // A cut-out needs the checkerboard behind it to read as transparent
    // rather than as "dark background". The flag rides in the saved
    // generation settings, so it survives a project reload.
    const _alpha = !!item.transparent;
    img.className = "card-img" + (_alpha ? " alpha" : "");
    // Without this the <img>'s native drag hijacks the gesture: the browser
    // fires an image/uri-list drag with no custom data, so the card-level
    // dragstart (which stamps application/x-nb-gallery-path) effectively
    // never runs, and drops onto the ref area see nothing useful.
    img.draggable = false;
    img.src = thumbSize > 0
      ? `/api/gallery/thumb?path=${encodeURIComponent(item.filepath)}&size=${thumbSize}`
      : `/api/gallery/image?path=${encodeURIComponent(item.filepath)}`;
    img.loading = "lazy";
    img.alt = item.filename || "";
    // Refine aspect from the actual image once loaded (handles legacy items
    // missing an `aspect` field).
    img.addEventListener("load", () => {
      // Measure the real ratio when the item has no usable "W:H" aspect —
      // legacy items (no aspect) AND new "auto" generations both land here.
      const hasNumericAspect = item.aspect && /^\d+:\d+$/.test(item.aspect);
      if (!hasNumericAspect && img.naturalWidth > 0 && img.naturalHeight > 0) {
        frame.style.setProperty(
          "--card-ar",
          (img.naturalWidth / img.naturalHeight).toFixed(4)
        );
      }
    }, { once: true });
    frame.appendChild(img);
    // The grid shows a still of a GIF and an SVG looks like any picture, so say so.
    if (item.format === "gif" || item.format === "svg") {
      const fmtBadge = document.createElement("span");
      fmtBadge.className = "card-format-badge";
      fmtBadge.textContent = item.format.toUpperCase();
      frame.appendChild(fmtBadge);
    }
    card.appendChild(frame);

    // --- Card body ---
    const body = document.createElement("div");
    body.className = "card-body";

    // Info row: filename (left) + elapsed time + API badge (right)
    const infoRow = document.createElement("div");
    infoRow.className = "card-info";
    const fname = document.createElement("span");
    fname.className = "card-filename";
    let displayName = item.filename || "";
    if (displayName.length > 26) displayName = displayName.substring(0, 23) + "...";
    fname.textContent = displayName;
    fname.title = item.filename;
    infoRow.appendChild(fname);

    const infoRight = document.createElement("span");
    infoRight.className = "card-info-right";
    const elapsed = document.createElement("span");
    elapsed.className = "card-elapsed";
    elapsed.textContent = `${(item.elapsed_sec || 0).toFixed(1)}s`;
    infoRight.appendChild(elapsed);
    const badge = document.createElement("span");
    // 3-way: vertex -> [V] green, studio -> [S] yellow, openai -> [G] cyan.
    const badgeMap = {
      vertex: { cls: "vertex", text: " [V]" },
      studio: { cls: "studio", text: " [S]" },
      openai: { cls: "openai", text: " [G]" },
      seedream: { cls: "seedream", text: " [D]" },
      reve: { cls: "reve", text: " [R]" },
      atlas: { cls: "atlas", text: " [A]" },     // personal edition, sent through Atlas Cloud
      bfl: { cls: "bfl", text: " [F]" },
      recraft: { cls: "recraft", text: " [C]" },
      ideogram: { cls: "ideogram", text: " [I]" },
      meta: { cls: "meta", text: " [M]" },
    };
    const bm = badgeMap[item.api_used] || badgeMap.studio;
    badge.className = "api-badge " + bm.cls;
    badge.textContent = bm.text;
    badge.title = _shortModel(_itemModel(item)) || item.api_used;
    infoRight.appendChild(badge);
    infoRow.appendChild(infoRight);
    body.appendChild(infoRow);

    // Meta row
    const meta = document.createElement("div");
    meta.className = "card-meta";
    const parts = [];
    const _mdl = _shortModel(_itemModel(item));
    if (_mdl) parts.push(_mdl);
    if (item.aspect === "custom") {
      // Custom: show the real output pixels + ratio (the "4K"/"custom" labels are vague).
      const gs = item.generation_settings || {};
      const cw = Number(gs.custom_w), ch = Number(gs.custom_h);
      // FLUX · Ideogram · Muse: the server wrote the size it sent. Correcting again would use the model on screen now.
      const sent = (MODEL_SPECS[_itemModel(item)] || {}).custom && /^(\d+)×(\d+)$/.exec(item.resolution || "");
      if (sent) {
        parts.push(item.resolution, `${(Math.max(+sent[1], +sent[2]) / Math.min(+sent[1], +sent[2])).toFixed(2)}:1`);
      } else if (cw > 0 && ch > 0) {
        const c = customCorrectSize(cw, ch);   // mirrors the server correction = actual output size
        parts.push(`${c.w}×${c.h}`);
        parts.push(`${(Math.max(c.w, c.h) / Math.min(c.w, c.h)).toFixed(2)}:1`);
      } else {
        parts.push("custom");
      }
    } else {
      if (item.resolution) parts.push(item.resolution);
      if (item.aspect) parts.push(item.aspect);
    }
    if (item.timestamp) {
      const dt = new Date(item.timestamp * 1000);
      parts.push(dt.toLocaleString("ko-KR", {
        month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit",
        hour12: false
      }));
    }
    meta.textContent = parts.join("  \u2022  ");
    body.appendChild(meta);

    // Button helper
    const mk = (text, cls, fn) => {
      const b = document.createElement("button");
      b.className = "card-btn " + cls;
      b.textContent = text;
      b.addEventListener("click", (e) => { e.stopPropagation(); fn(); });
      return b;
    };

    // Top action row: Favorite | Explorer | Delete (3 equal columns)
    const topRow = document.createElement("div");
    topRow.className = "card-actions-top";
    const favBtn = mk(item.favorite ? "Favorited" : "Favorite", "fav" + (item.favorite ? " active" : ""),
      () => toggleFav(item.filepath, favBtn));
    card._favBtn = favBtn;   // reconciler updates its label in place
    topRow.appendChild(favBtn);
    topRow.appendChild(mk("Explorer", "explorer", () => openInExplorer(item.filepath)));
    topRow.appendChild(mk("Delete", "del", () => deleteImage(item.filepath)));
    body.appendChild(topRow);

    // Bottom action row: Prompt | Use as Ref | Load (3 equal columns)
    const botRow = document.createElement("div");
    botRow.className = "card-actions-bottom";
    botRow.appendChild(mk("Prompt", "prompt", () => showPromptPopup(item.prompt, item.filename)));
    botRow.appendChild(mk("Use as Ref", "ref", () => useAsRef(item.filepath)));
    botRow.appendChild(mk("Load", "load", () => loadSetup(item.filepath)));
    body.appendChild(botRow);

    card.appendChild(body);

    // Click = select, DblClick = viewer
    card.addEventListener("click", (e) => {
      if (e.target.closest(".card-actions-top") || e.target.closest(".card-actions-bottom")) return;
      selectCard(item.filepath, e);
    });
    card.addEventListener("dblclick", (e) => {
      if (e.target.closest(".card-actions-top") || e.target.closest(".card-actions-bottom")) return;
      openViewerWindow(item.filepath);
    });
    // Right-click = copy
    card.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      copyToClipboard(item.filepath);
    });

    _placeCard(grid, card, prevCard);
    prevCard = card;
  });

  // Card count just changed, so the scrollable height did too. The grid's own
  // box size doesn't change (flex:1), so the ResizeObserver never fires for
  // this — re-evaluate explicitly, plus once more after lazy images settle.
  updateGalleryJump();
  setTimeout(updateGalleryJump, 300);
}

// ==========================================
// Gallery jump-to-end buttons
// ==========================================
// Appear only once the grid is genuinely long (a couple of screens), so a
// small session never sees them. The button for the edge you're already at
// dims out, which doubles as a "where am I" hint.
const JUMP_MIN_OVERFLOW = 600;   // px of hidden content before the buttons earn their place
const JUMP_EDGE_SLACK = 40;      // treat "within 40px" as being at the edge

function updateGalleryJump() {
  const grid = document.getElementById("galleryGrid");
  const wrap = document.getElementById("galleryJump");
  if (!grid || !wrap) return;
  const overflow = grid.scrollHeight - grid.clientHeight;
  if (overflow < JUMP_MIN_OVERFLOW) {
    wrap.classList.remove("show");
    wrap.setAttribute("aria-hidden", "true");
    return;
  }
  wrap.classList.add("show");
  wrap.setAttribute("aria-hidden", "false");
  document.getElementById("jumpTopBtn")
    ?.classList.toggle("at-edge", grid.scrollTop <= JUMP_EDGE_SLACK);
  document.getElementById("jumpBottomBtn")
    ?.classList.toggle("at-edge", grid.scrollTop >= overflow - JUMP_EDGE_SLACK);
}

// Eased glide, not a teleport. Hand-rolled rather than
// scrollTo({behavior:"smooth"}) because that gives no control over duration —
// the browser picks it, and over a huge gallery it crawls well past 2s.
//
// Duration scales with distance so a one-screen hop stays snappy and a
// thousand-image run still feels like travel, but it is hard-capped at
// JUMP_MAX_MS. Only scrollTop is touched per frame (no layout writes), so it
// stays cheap no matter how many cards exist.
const JUMP_MAX_MS = 1800;      // 무조건 2초 안에 도착
const JUMP_MIN_MS = 240;       // 짧은 거리도 뚝 끊기지 않게
let _jumpAnim = 0;

function jumpGallery(where) {
  const grid = document.getElementById("galleryGrid");
  if (!grid) return;
  const from = grid.scrollTop;
  const to = where === "top" ? 0 : Math.max(0, grid.scrollHeight - grid.clientHeight);
  const dist = Math.abs(to - from);
  const token = ++_jumpAnim;               // 재클릭/사용자 스크롤이 이전 것을 무효화
  if (dist < 2) { updateGalleryJump(); return; }

  const dur = Math.min(JUMP_MAX_MS, JUMP_MIN_MS + dist * 0.09);
  const start = performance.now();
  // easeInOutCubic — 부드럽게 출발해서 부드럽게 멈춤 ("슈웅~")
  const ease = t => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

  let frames = 0;
  const step = (now) => {
    if (token !== _jumpAnim) return;        // 취소됨
    frames++;
    const t = Math.min(1, (now - start) / dur);
    grid.scrollTop = from + (to - from) * ease(t);
    if (t < 1) requestAnimationFrame(step);
    else { grid.scrollTop = to; updateGalleryJump(); }
  };
  requestAnimationFrame(step);

  // Frame-loop guard. A window that isn't painting never runs rAF (verified
  // live in a non-compositing host: rAF callbacks and smooth scrollTo were
  // both silent no-ops). Without this the button would simply do nothing
  // there. If no frame arrived, invalidate the tween and land immediately.
  setTimeout(() => {
    if (token === _jumpAnim && frames === 0) {
      _jumpAnim++;                          // 뒤늦게 오는 프레임이 되돌리지 못하게
      grid.scrollTop = to;
      updateGalleryJump();
    }
  }, 150);
}

(function setupGalleryJump() {
  const grid = document.getElementById("galleryGrid");
  if (!grid) return;
  // Timestamp throttle, not rAF: the dim/undim state has to stay correct even
  // when the frame loop is throttled (see jumpGallery). Trailing timer catches
  // the final resting position after the last event.
  let last = 0, trail = null;
  grid.addEventListener("scroll", () => {
    const now = Date.now();
    if (now - last >= 100) { last = now; updateGalleryJump(); }
    clearTimeout(trail);
    trail = setTimeout(updateGalleryJump, 140);
  }, { passive: true });

  // The user always wins. Touching the wheel / dragging mid-glide cancels it
  // instead of fighting the animation for scrollTop — that tug-of-war is
  // exactly what reads as "laggy". These fire on the grid, not on the jump
  // buttons (they aren't descendants), so pressing a button can't self-cancel.
  ["wheel", "touchstart", "pointerdown"].forEach(ev =>
    grid.addEventListener(ev, () => { _jumpAnim++; }, { passive: true }));
  window.addEventListener("resize", updateGalleryJump);
  // Cards load lazily and change the grid height after render.
  if (typeof ResizeObserver !== "undefined") {
    new ResizeObserver(updateGalleryJump).observe(grid);
  }
  updateGalleryJump();
})();

function getThumbSize() {
  // 0 = serve the ORIGINAL file (1-column is the "확인용" full-width view —
  // a 920px JPEG stretched across the window read as low quality).
  return galleryColumns <= 1 ? 0 : galleryColumns <= 2 ? 1024 : galleryColumns <= 4 ? 480 : 240;
}

function filterGallery() {
  // Skip mid-composition — Hangul characters buffer up and trigger this on
  // every keystroke, hammering refreshGallery. Real filter runs on commit.
  if (_imeComposing) return;
  if (searchDebounce) clearTimeout(searchDebounce);
  searchDebounce = setTimeout(() => refreshGallery(), 250);
}
// Called on Korean IME compositionend — flush immediately.
function filterGalleryImmediate() {
  if (searchDebounce) clearTimeout(searchDebounce);
  refreshGallery();
}

function toggleFavFilter() {
  favoritesOnly = !favoritesOnly;
  document.getElementById("favFilterBtn").classList.toggle("active", favoritesOnly);
  refreshGallery();
}

function setColumns(n) {
  galleryColumns = n;
  updateColumnsUI();
  refreshGallery();
  saveSettings();
}

function updateColumnsUI() {
  document.getElementById("galleryGrid").className = `gallery-grid cols-${galleryColumns}`;
  document.querySelectorAll(".layout-btn").forEach(b =>
    b.classList.toggle("active", parseInt(b.dataset.cols) === galleryColumns)
  );
}

// ==========================================
// Gallery Selection
// ==========================================
function selectCard(filepath, e) {
  if (e?.shiftKey && selectionAnchor) {
    const si = allGalleryPaths.indexOf(selectionAnchor);
    const ei = allGalleryPaths.indexOf(filepath);
    if (si >= 0 && ei >= 0) selectedPaths = allGalleryPaths.slice(Math.min(si, ei), Math.max(si, ei) + 1);
  } else if (e?.ctrlKey) {
    selectedPaths = selectedPaths.includes(filepath)
      ? selectedPaths.filter(p => p !== filepath)
      : [...selectedPaths, filepath];
    selectionAnchor = filepath;
  } else {
    selectedPaths = [filepath];
    selectionAnchor = filepath;
  }
  updateSelectionUI();
  document.getElementById("countBadge").textContent =
    `${allGalleryPaths.length} images` + (selectedPaths.length > 1 ? ` (${selectedPaths.length} selected)` : "");
}

function selectAll() { selectedPaths = [...allGalleryPaths]; updateSelectionUI(); }
function updateSelectionUI() {
  document.querySelectorAll(".card").forEach(c =>
    c.classList.toggle("selected", selectedPaths.includes(c.dataset.path))
  );
}

// ==========================================
// Gallery Actions
// ==========================================
function applyRefRemovalsToPrompts(removals) {
  // A gallery image that was in use as a ref got deleted — the server already
  // emptied that ref slot. Just refresh: refreshRefs() -> syncMentionsToRefSlots
  // de-activates the now-empty slot's [Image N] mention to @imageN text. No
  // shifting; every other slot keeps its number.
  if (!removals || !removals.length) return;
  refreshRefs();
  scheduleSettingsSave();
}

// Session-scoped skip flag (also persisted server-side)
let _skipDeleteConfirm = false;
let _deleteResolver = null;

function askDeleteConfirm(title, desc) {
  return new Promise((resolve) => {
    if (_skipDeleteConfirm) { resolve(true); return; }
    document.getElementById("deleteModalTitle").textContent = title;
    document.getElementById("deleteModalDesc").textContent = desc;
    document.getElementById("deleteDontAsk").checked = false;
    document.getElementById("deleteModal").classList.remove("hidden");
    _deleteResolver = resolve;
  });
}

function closeDeleteModal(confirmed) {
  document.getElementById("deleteModal").classList.add("hidden");
  if (confirmed && document.getElementById("deleteDontAsk").checked) {
    _skipDeleteConfirm = true;
    api("/api/delete-confirm-state", { method: "POST", body: { skip: true } });
  }
  if (_deleteResolver) {
    const r = _deleteResolver;
    _deleteResolver = null;
    r(confirmed);
  }
}

async function deleteImage(filepath) {
  const card = document.querySelector(`.card[data-path="${CSS.escape(filepath)}"]`);
  if (card?.querySelector(".card-btn.fav.active")) { showToast("Unfavorite first", "warn"); return; }
  const ok = await askDeleteConfirm("Delete image?",
    "This will permanently remove the file from your output folder.");
  if (!ok) return;
  const d = await api("/api/gallery/delete", { method: "POST", body: { paths: [filepath] } });
  if (d.deleted > 0) {
    selectedPaths = selectedPaths.filter(p => p !== filepath);
    applyRefRemovalsToPrompts(d.ref_removals);
    refreshGallery();
    refreshRefs();
    showToast("Deleted", "success");
  } else if (d.errors?.length) {
    showToast(d.errors[0], "error");
  }
}

async function deleteSelected() {
  if (!selectedPaths.length) return;
  for (const p of selectedPaths) {
    const c = document.querySelector(`.card[data-path="${CSS.escape(p)}"]`);
    if (c?.querySelector(".card-btn.fav.active")) {
      showToast("Some are favorited. Unfavorite first.", "warn");
      return;
    }
  }
  const ok = await askDeleteConfirm(`Delete ${selectedPaths.length} image(s)?`,
    "Files will be permanently removed from your output folder.");
  if (!ok) return;
  const d = await api("/api/gallery/delete", { method: "POST", body: { paths: [...selectedPaths] } });
  selectedPaths = [];
  applyRefRemovalsToPrompts(d.ref_removals);
  refreshGallery();
  refreshRefs();
  showToast("Deleted", "success");
}

async function favSelected() {
  if (selectedPaths.length === 1) await toggleFav(selectedPaths[0]);
}

async function toggleFav(fp, btn) {
  const d = await api("/api/gallery/favorite", { method: "POST", body: { filepath: fp } });
  if (btn) {
    btn.classList.toggle("active", d.favorite);
    btn.textContent = d.favorite ? "Favorited" : "Favorite";
  } else {
    refreshGallery();
  }
}

async function useAsRef(fp) {
  const d = await api("/api/gallery/use-as-ref", { method: "POST", body: { filepath: fp } });
  // A refusal (already loaded / slots full) used to show nothing at all, which
  // reads as the click having been swallowed.
  if (d.ok) { refreshRefs(); showToast("Added as reference", "success"); }
  else showToast(d.error || "추가할 수 없습니다", "warn");
}

async function openInExplorer(fp) {
  await api("/api/gallery/open-explorer", { method: "POST", body: { filepath: fp } });
}

async function loadSetup(fp) {
  const d = await api("/api/gallery/load-setup", { method: "POST", body: { filepath: fp } });
  if (d.ok) {
    await loadSettings();
    refreshRefs();
    showToast("Loaded saved setup", "success");
  } else {
    showToast(d.error || "Failed", "error");
  }
}

async function copyToClipboard(fp) {
  const d = await api("/api/copy-to-clipboard", { method: "POST", body: { filepath: fp } });
  showToast(d.ok ? "Copied to clipboard" : (d.error || "Failed"), d.ok ? "success" : "error");
}

// Ref slots are addressed by INDEX, not path: a ref may have been pasted from
// the clipboard or point at a file the user has since moved, and the in-memory
// copy is the original-resolution one either way.
async function copyRefToClipboard(idx) {
  const d = await api(`/api/refs/copy/${idx}`, { method: "POST" });
  showToast(d.ok ? `[Image ${idx + 1}] 원본 복사됨 (${d.w}×${d.h})` : (d.error || "복사 실패"),
            d.ok ? "success" : "error");
}

async function showPromptPopup(prompt, filename) {
  // Renamed behavior: instead of opening a popup window, copy the prompt
  // straight to the clipboard and surface a toast + server log line.
  const text = prompt || "";
  if (!text) {
    showToast("No prompt to copy", "warn");
    return;
  }
  let copied = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      copied = true;
    }
  } catch (_) { /* fall through to execCommand */ }
  if (!copied) {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      copied = document.execCommand("copy");
      document.body.removeChild(ta);
    } catch (_) {}
  }
  if (copied) {
    showToast("Prompt copied", "success");
    // Best-effort log line so the Log pane shows the action too.
    try {
      await api("/api/log-message", { method: "POST", body: { message: `Prompt copied: ${filename || ""}` } });
    } catch (_) {}
  } else {
    showToast("Copy failed", "error");
  }
}

// ==========================================
// Generation
// ==========================================
// ==========================================
// 비용 귀속 (팀 / 프로젝트)
// ==========================================
// 목록은 서버가 쥔다. 앱마다 박아두면 팀이 바뀔 때 70대를 다시 깔아야 하고,
// 자유 입력이면 "디자인팀" 과 "디자인" 이 따로 집계돼 리포트를 못 쓴다.
let _billCatalog = { teams: [], projects: [], aliases: {} };
// 창을 즉시 띄우기 위한 직전 상태. 없으면 한 번은 서버에 물어본다.
let _billLastState = null;

// 시트에 프로젝트 ID(PJ-…)가 붙으며 옛 id 가 새 id 로 이관됐을 수 있다.
// 탭에 저장된 옛 id 도 같은 프로젝트로 알아봐야 이름이 제대로 뜨고 미리 골라진다.
function _billCanonProject(id) {
  // 목록에 그 id 가 그대로 있으면 그게 답이다 (옛 번호를 새 프로젝트가 다시 쓴 경우).
  if ((_billCatalog.projects || []).some(p => p.id === id)) return id;
  return ((_billCatalog.aliases || {})[id]) || id;
}
function _billProjectName(id) {
  if (!id) return "";
  id = _billCanonProject(id);
  const p = (_billCatalog.projects || []).find(x => x.id === id);
  return p ? (p.name || p.id) : id;
}
function _billTeamName(id) {
  if (!id) return "";
  const t = (_billCatalog.teams || []).find(x => x.id === id);
  return t ? (t.name || t.id) : id;
}

// 사이드바 맨 위의 "이 탭은 어디로 달리는지" 표시. 고르기 전에는 강조색으로
// 남아 생성이 막혀 있다는 사실을 알린다.
async function refreshBillingBar() {
  if (PERSONAL) return;
  const bar = document.getElementById("billingBar");
  const txt = document.getElementById("billingBarText");
  if (!bar || !txt) return;
  // 목록이 먼저다. 서버는 받은 목록으로 "저장된 팀·프로젝트가 아직 있는가" 를 답하므로,
  // 순서가 바뀌면 켤 때 사라진 건을 멀쩡하다고 듣고 묻지 않고 넘어간다.
  if (!_billCatalog.teams.length) { try { await loadBillingCatalog(false); } catch (e) {} }
  let st = null;
  try { st = await api("/api/billing/state"); } catch (e) { /* 표시일 뿐이다 */ }
  _billLastState = st;      // 모달을 즉시 띄울 때 쓸 현재 탭의 값
  const set = st && st.confirmed && st.team_id && st.project_id;
  bar.classList.toggle("needs", !set);
  txt.textContent = set
    ? (_billTeamName(st.team_id) + " · " + _billProjectName(st.project_id))
    : "선택 필요";
  // 사이드바가 좁아 긴 프로젝트명은 잘린다 — 전체 값은 툴팁에서 보여준다.
  bar.title = set
    ? (txt.textContent + "\n눌러서 변경")
    : "팀과 프로젝트를 골라야 생성할 수 있다 — 눌러서 선택";
}

async function loadBillingCatalog(force) {
  if (PERSONAL) return "";
  const d = await api("/api/billing/catalog" + (force ? "?refresh=1" : ""));
  if (d && d.ok) {
    _billCatalog = { teams: d.teams || [], projects: d.projects || [], aliases: d.aliases || {} };
    return d.warning || null;
  }
  return (d && d.error) || "목록을 불러오지 못했습니다";
}

// 목록의 첫 칸은 **비어 있어야 한다.** 아무거나 미리 골라져 있으면 읽지 않고
// 확정해 버리고, 그러면 이 창을 띄우는 의미 자체가 없어진다.
function _billPlaceholder(text) {
  const o = document.createElement("option");
  o.value = ""; o.textContent = text; o.disabled = true; o.selected = true;
  return o;
}

function _fillBillingSelects(teamId, projectId) {
  const ts = document.getElementById("billingTeam");
  const ps = document.getElementById("billingProject");
  if (!ts || !ps) return;
  ts.innerHTML = "";
  ts.appendChild(_billPlaceholder("선택…"));
  (_billCatalog.teams || []).forEach(t => {
    const o = document.createElement("option");
    o.value = t.id; o.textContent = t.name || t.id;
    ts.appendChild(o);
  });
  ts.value = (teamId && _billCatalog.teams.some(t => t.id === teamId)) ? teamId : "";
  onBillingTeamChange(projectId || "", true);
}

// 둘 다 고르기 전에는 적용이 눌리지 않는다 (Enter 도 마찬가지).
function _syncBillingApply() {
  const b = document.getElementById("billingApply");
  if (b) b.disabled = !_billBothChosen();
}

// 팀과 프로젝트는 서로 독립이다. 한 건을 여러 팀이 같이 하는 게 정상이라
// 프로젝트를 팀에 묶으면 실제로 작업한 팀이 아닌 쪽으로 비용이 잡힌다.
// force=true 면 preferProject 를 그대로 쓴다(빈 값이면 빈 채로). 창을 새로 채울
// 때 쓴다 — 이게 없으면 "비워라" 가 "지금 값 유지" 로 읽혀 지난 선택이 남는다.
// 사용자가 팀을 바꿔서 호출될 때는(force 없음) 고르던 프로젝트를 지켜준다.
function onBillingTeamChange(preferProject, force) {
  const ps = document.getElementById("billingProject");
  if (!ps) return;
  const list = _billCatalog.projects || [];
  const keep = _billCanonProject(force ? (preferProject || "") : (preferProject || ps.value));
  ps.innerHTML = "";
  ps.appendChild(_billPlaceholder("선택…"));
  list.forEach(p => {
    const o = document.createElement("option");
    o.value = p.id; o.textContent = p.name || p.id;
    ps.appendChild(o);
  });
  ps.value = (keep && list.some(p => p.id === keep)) ? keep : "";
  // 목록이 왜 비었는지(못 받아온 건지, 진짜 없는 건지)는 여기서 알 수 없다.
  // 안내는 조회 결과를 아는 openBillingModal 이 쓴다 — 예전엔 여기서 먼저
  // "등록된 프로젝트가 없습니다" 를 박아버려서 진짜 오류 메시지가 가려졌다.
  _syncBillingApply();
}

// 창은 **먼저 띄우고** 목록은 뒤따라 받는다. 예전엔 클라우드 왕복이 끝나야
// 창이 나타나서 누를 때마다 한 박자씩 버벅였다. 캐시로 즉시 그려놓고 최신
// 목록이 오면 조용히 다시 채운다 — 고른 값은 그대로 유지한다.
// 이 창이 정하는 탭. null = 화면에 떠 있는 탭(예전 그대로). 탭 오른쪽 클릭의
// "팀·프로젝트…" 는 그 탭으로 옮겨 가지 않고 그 탭의 값을 고르게 한다.
let _billTargetPid = null;
const _BILL_DESC = "탭마다 따로 정할 수 있고, 정하기 전에는 생성이 되지 않습니다.";

async function openBillingModal(pid) {
  if (PERSONAL) { openMyKeys(); return; }
  _billTargetPid = (pid && pid !== activePid) ? pid : null;
  const target = _billTargetPid;
  const q = target ? "?pid=" + encodeURIComponent(target) : "";
  const m = document.getElementById("billingModal");
  const hint = document.getElementById("billingHint");
  const desc = document.getElementById("billingDesc");
  if (hint) hint.textContent = "";
  if (desc) {
    const t = target ? projectTabs.find(x => x.pid === target) : null;
    desc.textContent = target
      ? `'${(t && t.name) || ""}' 탭의 팀·프로젝트를 정합니다. 화면의 탭은 그대로예요.`
      : _BILL_DESC;
  }

  // 아무것도 고르지 않은 채로 연다. 이 탭이 이미 쓰던 값이 있으면 그것만 되살린다.
  // (다른 탭 대상이면 화면 탭의 값을 미리 그리지 않는다 — 엉뚱한 값이 잠깐 보인다.)
  const cur = target ? null : _billLastState;
  const mine = cur && cur.confirmed ? cur : null;
  if (_billCatalog.teams.length) _fillBillingSelects(mine && mine.team_id, mine && mine.project_id);
  _billRecall(null);
  if (m) m.classList.remove("hidden");
  // 최신 목록이 오기 전까지는 못 누르게 막는다. 캐시가 다른 탭 값일 수 있어
  // 여기서 Enter 가 통하면 엉뚱한 프로젝트로 확정돼 버린다.
  _billBusy(true);

  // 고르는 순간에는 최신 목록이어야 한다. 관리자가 방금 뺀 건이 남아 있으면
  // 그대로 골라버리고, 방금 추가한 건은 안 보인다.
  const warn = await loadBillingCatalog(true);
  const fresh = await api("/api/billing/state" + q);
  if (target && (!fresh || fresh.ok === false)) {
    closeBillingModal();
    showToast("그 탭이 이미 닫혔습니다", "warn");
    return;
  }
  if (!target) _billLastState = fresh;
  // 이 탭이 이미 확정해 둔 값만 되살린다. 그 외에는 비워 둔다 — 미리 골라두면
  // 읽지 않고 확정해 버린다.
  const keepTeam = (fresh && fresh.confirmed && fresh.team_id) || "";
  const keepProj = (fresh && fresh.confirmed && fresh.project_id) || "";
  _fillBillingSelects(keepTeam, keepProj);
  // 지난번에 쓰던 건 "제안" 으로만 보여준다. 누르면 그때 채워진다.
  _billRecall(!keepTeam && fresh && fresh.last_team_id && fresh.last_project_id ? fresh : null);
  _billBusy(false);
  if (hint) {
    // 이 탭이 쓰던 팀/프로젝트가 목록에서 빠졌으면 말해준다. 조용히 다른 값이
    // 선택돼 엉뚱한 곳에 비용이 달리는 게 최악이다.
    const gone = [];
    if (fresh && fresh.team_id && !(_billCatalog.teams || []).some(t => t.id === fresh.team_id)) gone.push("팀");
    // 이관된 옛 id 는 빠진 게 아니라 이름표만 바뀐 같은 프로젝트다.
    const freshProj = fresh && _billCanonProject(fresh.project_id);
    if (freshProj && !(_billCatalog.projects || []).some(p => p.id === freshProj)) gone.push("프로젝트");
    const empty = !(_billCatalog.projects || []).length || !(_billCatalog.teams || []).length;
    // 순서가 중요하다: 못 받아왔으면 그 사실이 먼저다. 빈 목록을 보고
    // "등록된 게 없나 보다" 로 안내하면 쓰는 사람이 영영 원인을 못 찾는다.
    if (warn) {
      hint.textContent = warn;
      hint.classList.toggle("hint-warn", empty);
    } else if (empty) {
      hint.textContent = "등록된 팀·프로젝트가 없습니다. 관리자 페이지에서 추가해야 생성할 수 있습니다.";
      hint.classList.add("hint-warn");
    } else if (gone.length) {
      hint.textContent = "이 탭이 쓰던 " + gone.join("·") + "이(가) 목록에서 빠졌습니다. 다시 골라주세요.";
      hint.classList.remove("hint-warn");
    } else {
      hint.textContent = "";
      hint.classList.remove("hint-warn");
    }
    // 못 받아왔을 때만 다시 시도 버튼을 띄운다 — 닫았다 여는 것 말고는
    // 사용자가 할 수 있는 게 없었다.
    const retry = document.getElementById("billingRetry");
    if (retry) retry.classList.toggle("hidden", !(warn && empty));
  }
  _focusBillingApply();
}

// 지난번에 쓰던 팀·프로젝트를 한 줄로 제안한다. 미리 골라주지는 않는다 —
// 누르는 건 사용자의 손이어야 한다. st 가 null 이면 줄을 숨긴다.
function _billRecall(st) {
  const row = document.getElementById("billingRecall");
  if (!row) return;
  // 목록에서 빠진 건은 제안하지 않는다. 눌러도 채워지지 않고, 이름 대신 번호가 보인다.
  const alive = st
    && (_billCatalog.teams || []).some(t => t.id === st.last_team_id)
    && (_billCatalog.projects || []).some(p => p.id === _billCanonProject(st.last_project_id));
  if (!alive) { row.classList.add("hidden"); row.dataset.team = ""; row.dataset.proj = ""; return; }
  row.dataset.team = st.last_team_id;
  row.dataset.proj = st.last_project_id;
  const label = document.getElementById("billingRecallText");
  if (label) {
    label.textContent = _billTeamName(st.last_team_id) + " · " + _billProjectName(st.last_project_id);
  }
  row.classList.remove("hidden");
}

function useLastBilling() {
  const row = document.getElementById("billingRecall");
  if (!row || !row.dataset.team) return;
  _fillBillingSelects(row.dataset.team, row.dataset.proj);
  _focusBillingApply();
}

// 고를 게 남았으면 팀 드롭다운에, 다 골랐으면 적용 버튼에 포커스를 둔다.
// 다시 시도 = 창을 닫았다 여는 것과 같다. 목록을 강제로 다시 받는다.
async function retryBillingCatalog() {
  const hint = document.getElementById("billingHint");
  if (hint) { hint.textContent = "목록을 다시 불러오는 중…"; hint.classList.remove("hint-warn"); }
  await openBillingModal(_billTargetPid);    // 같은 탭을 대상으로 다시 연다
}

function _focusBillingApply() {
  const b = document.getElementById("billingApply");
  const ts = document.getElementById("billingTeam");
  const target = (b && !b.disabled) ? b : ts;
  if (target) try { target.focus(); } catch (e) {}
}

function _billBusy(on) {
  ["billingTeam", "billingProject"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = Boolean(on);
  });
  const b = document.getElementById("billingApply");
  // 목록을 받는 동안은 잠그고, 끝나면 "둘 다 골랐는가" 가 다시 판단한다 —
  // 여기서 무조건 풀면 아무것도 안 고른 채로 적용이 눌린다.
  if (b) b.disabled = on ? true : !_billBothChosen();
}

function _billBothChosen() {
  const ts = document.getElementById("billingTeam");
  const ps = document.getElementById("billingProject");
  return Boolean(ts && ts.value && ps && ps.value);
}

function closeBillingModal() {
  const m = document.getElementById("billingModal");
  if (m) m.classList.add("hidden");
  _billTargetPid = null;          // 다음에 그냥 열면 다시 화면 탭이 대상이다
}

// Enter = 적용, Escape = 닫기. 매 실행마다 거치는 창이라 손이 마우스로 갈
// 일이 없어야 한다.
document.addEventListener("keydown", (e) => {
  const m = document.getElementById("billingModal");
  if (!m || m.classList.contains("hidden")) return;
  // 둘 다 고르기 전에는 Enter 도 통하지 않는다.
  if (e.key === "Enter" && !e.isComposing) {
    e.preventDefault();
    if (_billBothChosen()) saveBilling();
  } else if (e.key === "Escape") { e.preventDefault(); closeBillingModal(); }
});

async function saveBilling() {
  const team = document.getElementById("billingTeam").value;
  const proj = document.getElementById("billingProject").value;
  if (!team || !proj) { showToast("팀과 프로젝트를 모두 고르세요", "warn"); return; }
  const target = _billTargetPid;
  const body = { team_id: team, project_id: proj };
  if (target) body.pid = target;
  const d = await api("/api/billing/set", { method: "POST", body });
  if (!d.ok) {
    showToast(d.error === "no_such_tab" ? "그 탭이 이미 닫혔습니다" : (d.error || "설정 실패"), "error");
    return;
  }
  const t = target ? projectTabs.find(x => x.pid === target) : null;
  closeBillingModal();
  if (!target) await refreshBillingBar();   // 사이드바 표시는 화면 탭의 것이다
  await refreshProjects();        // 탭에 붙는 표시 갱신
  showToast((target ? `'${(t && t.name) || ""}' 탭을 ` : "이 탭을 ")
            + _billTeamName(team) + " · " + _billProjectName(proj) + " 로 설정했습니다", "success");
}


// Personal edition: one Generate request at a time - a click while the last one is still unanswered is not a
// second batch the person asked for (Atlas bills every picture it takes).
let _genInFlight = false;
async function generate() {
  if (!PERSONAL) return _generate();
  if (_genInFlight) return;
  _genInFlight = true;
  try { return await _generate(); } finally { _genInFlight = false; }
}

async function _generate() {
  // Last-chance sync: a user can type "@image1" and hit Enter without ever
  // blurring the box. Re-sync mentions to slot state now — before
  // saveSettings() reads the values — so the server snapshots "[Image N]"
  // for every filled slot.
  syncMentionsToRefSlots();
  await saveSettings();
  const d = await api("/api/generate", { method: "POST" });
  if (!d.ok) {
    // 귀속 미설정은 '오류' 가 아니라 '해야 할 일' 이다 — 토스트로 흘리지 말고
    // 바로 고를 수 있게 띄운다.
    if (d.needs_billing) { refreshBillingBar(); openBillingModal(); return; }
    showToast(d.error || "Cannot generate", "error");
    return;
  }
  // Fresh batch (not tacked onto an in-flight run): reset the progress bar
  // that the previous batch left pinned at 100%. Without this, the bar
  // stayed full and the "Completed" label never changed, so the second
  // and later runs looked frozen even though generation was fine.
  if (!d.queued) {
    const pf = document.getElementById("progressFill");
    if (pf) pf.style.width = "0%";
    const pl = document.getElementById("progressLabel");
    if (pl) pl.textContent = `Starting ${d.count} image(s)...`;
    const sl = document.getElementById("statusLabel");
    if (sl) sl.textContent = `Generating… 0/${d.count} done`;
  }
  const verb = d.queued ? "Queued" : "Generating";
  showToast(`${verb} ${d.count} image(s) (outstanding ${d.outstanding || d.count}/100)`, "success");
  updateGenUI(true, d.outstanding || d.count);
  const empty = document.getElementById("emptyState");
  if (empty) empty.style.display = "none";
  // The server's outstanding count already includes this batch, so this is the
  // exact number of placeholders — and it stays right if a batch was queued on
  // top of one already running.
  syncSkeletons(d.outstanding || d.count);
}

async function stopGenerate() {
  await api("/api/stop", { method: "POST" });
  // Atlas has no cancel: a picture it already took is billed even though the app stops waiting for it.
  showToast(atlasRoute() && !getModelSpec(document.getElementById("modelSelect").value).vendor ? "멈추는 중… 아틀라스엔 취소가 없어, 이미 접수된 그림은 값이 나갈 수 있어요" : "Stopping...", "warn");
}

function updateGenUI(gen, outstanding) {
  isGenerating = gen;
  const genBtn = document.getElementById("genBtn");
  const topBtn = document.getElementById("topGenBtn");
  const stopBtn = document.getElementById("stopBtn");

  if (gen) {
    const full = (outstanding || 0) >= 100;
    const label = full ? "Queue full" : "Queue next";
    genBtn.textContent = label;
    topBtn.textContent = label;
    genBtn.disabled = full;
    topBtn.disabled = full;
    stopBtn.disabled = false;
  } else {
    genBtn.textContent = "Generate";
    topBtn.textContent = "Generate";
    genBtn.disabled = false;
    topBtn.disabled = false;
    stopBtn.disabled = true;
  }
}

// ==========================================
// Polling
// ==========================================
let statusPollTimer = null;
function startPolling() {
  stopPolling();
  pollTimer = setInterval(pollEvents, 800);
  logPollTimer = setInterval(pollLogs, 2000);
  // Status poll carries close-requested + API status + generation state;
  // 500ms keeps close button feel instant.
  statusPollTimer = setInterval(refreshApiStatus, 500);
}
function stopPolling() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  if (logPollTimer) { clearInterval(logPollTimer); logPollTimer = null; }
  if (statusPollTimer) { clearInterval(statusPollTimer); statusPollTimer = null; }
}
// Kill timers before the page goes away so we don't get a flood of
// "failed to fetch" entries after the server window is gone.
window.addEventListener("pagehide", stopPolling);
window.addEventListener("beforeunload", stopPolling);

// Coalesce many image_done events into a single refreshGallery call per
// poll tick. A 100-image batch used to trigger 100 full /api/gallery fetches
// which made the grid stutter even on fast machines.
let _galleryRefreshPending = false;
function scheduleGalleryRefresh() {
  if (_galleryRefreshPending) return;
  _galleryRefreshPending = true;
  requestAnimationFrame(() => {
    _galleryRefreshPending = false;
    refreshGallery();
  });
}

async function pollEvents() {
  const d = await api("/api/events");
  if (!d.events?.length) return;
  let anyDone = false, anyFailed = false, anyOther = false, doneSeen = false;
  let lastDone = 0, lastFailed = 0, lastTotal = 0, lastOutstanding;
  for (const ev of d.events) {
    // A tab was made without switching to it (an agent, at the person's
    // request) — only the strip needs to know.
    if (ev.type === "projects_changed") { anyOther = true; continue; }
    // Personal edition: the saved keys changed behind the window (checked at start, turned down while generating).
    if (ev.type === "personal_keys") {
      refreshMyKeys();
      continue;
    }
    // A row or a notice was clicked in the mini window: go to that tab the way a
    // click on the tab strip does (this tab's unsaved inputs first). The server
    // must not switch behind the page's back — the page would show A while its
    // Generate made B (review, 2026-11-16). A blocked request opens its picker.
    if (ev.type === "mini_goto") {
      const target = ev.target;
      (async () => {
        if (target && !projectTabs.length) await refreshProjects();
        if (target && target !== activePid && projectTabs.some(t => t.pid === target)) await switchProject(target);
        if (ev.billing && target) openBillingModal(target);
      })();
      continue;
    }
    // A batch started somewhere. The strip shows its dot from this moment, not
    // from the first finished image; an agent's batch also says so on screen —
    // nobody should find images they did not know were being made.
    if (ev.type === "batch_started") {
      anyOther = true;
      if (ev.agent) showToast(`에이전트가 '${ev.tab || ""}' 탭에서 ${ev.count}장 생성을 시작했습니다`, "info");
      continue;
    }
    // Events carry the project that produced them. Anything from a background
    // tab must NOT touch this screen — it only bumps that tab's badge, which
    // refreshProjects() picks up. Without this, a batch finishing in project B
    // would repaint project A's gallery and progress bar.
    //
    // Update events are APP-level and exempt: during boot the project ids
    // churn (starter tab created, session restored, starter removed), and a
    // stamped update_status could lose that race and be dropped here — the
    // auto-update then silently never ran (2026-08-31). The server now pushes
    // them with pid null; this exemption also covers any older path that
    // still stamps them.
    const isAppEvent = ev.type === "update_status" || ev.type === "update_progress"
                    || ev.type === "update_swap";
    if (!isAppEvent && ev.pid && activePid && ev.pid !== activePid) {
      if (ev.type === "image_done" || ev.type === "image_failed" || ev.type === "done") anyOther = true;
      continue;
    }
    if (ev.type === "image_done") {
      anyDone = true;
      lastDone = ev.done;
      lastTotal = ev.total;
      lastOutstanding = ev.outstanding;
      const sk = document.querySelector(".skeleton");
      if (sk) sk.remove();
    } else if (ev.type === "image_failed") {
      anyFailed = true;
      lastDone = ev.done || 0;
      lastFailed = ev.failed || 0;
      lastTotal = ev.total;
      lastOutstanding = ev.outstanding;
      const sk = document.querySelector(".skeleton");
      if (sk) sk.remove();
    } else if (ev.type === "viewer_state") {
      // Preview window reports what it shows: mark + follow in the gallery.
      // The mark stays after the viewer closes ("마지막으로 본 이미지").
      _previewPath = ev.path;
      document.querySelectorAll(".card.previewing").forEach(c => c.classList.remove("previewing"));
      const pc = document.querySelector(`.card[data-path="${CSS.escape(ev.path)}"]`);
      if (pc) {
        pc.classList.add("previewing");
        pc.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    } else if (ev.type === "viewer_select") {
      // Selection toggled from the preview window -> mirror into the grid.
      const has = selectedPaths.includes(ev.path);
      if (ev.selected && !has) selectedPaths = [...selectedPaths, ev.path];
      if (!ev.selected && has) selectedPaths = selectedPaths.filter(p => p !== ev.path);
      updateSelectionUI();
    } else if (ev.type === "gallery_dirty") {
      // e.g. favorite toggled in the preview window.
      scheduleGalleryRefresh();
    } else if (ev.type === "update_status") {
      // Background check result. ev.auto means the launcher cleared this
      // version for a hands-free install (attempt budget not exhausted) —
      // restart alone is enough to update. Otherwise fall back to the in-page
      // confirm dialog (frontend-owned, no Python MessageBox).
      if (ev.has_update) {
        // _anyGenerating, not isGenerating: a batch running in a tab you are
        // not looking at is still work the restart would destroy.
        if (ev.auto && !isGenerating && !_anyGenerating) {
          startAutoUpdate(ev.current, ev.remote);
        } else {
          showUpdateConfirmModal(ev.current, ev.remote);
        }
      } else {
        const kind = ev.kind === "error" ? "warn" : "info";
        showToast(ev.message || "Update check complete", kind);
      }
    } else if (ev.type === "update_progress") {
      const pct = typeof ev.pct === "number" ? ev.pct : 0;
      const mb = ev.total ? `${(ev.done/1048576).toFixed(1)}/${(ev.total/1048576).toFixed(1)}MB` : "";
      const bar = document.getElementById("nbUpdateBar");
      const lbl = document.getElementById("nbUpdateLabel");
      const sub = document.getElementById("nbUpdateSub");
      if (bar) bar.style.width = pct + "%";
      if (lbl) lbl.textContent = pct >= 100 ? "설치 준비 중…" : "다운로드 중…";
      if (sub) sub.textContent = pct >= 100 ? "곧 재시작됩니다" : `${pct}% · ${mb}`;
    } else if (ev.type === "update_swap") {
      const lbl = document.getElementById("nbUpdateLabel");
      const sub = document.getElementById("nbUpdateSub");
      if (ev.phase === "failed") {
        hideUpdateOverlay();
        showToast(ev.message || "업데이트 실패", "error");
      } else if (ev.phase === "not_ready") {
        // Release published, asset still uploading. Nothing is broken and the
        // next launch installs it — a red failure toast here just scared
        // people during the few seconds a release takes to finish uploading.
        hideUpdateOverlay();
        _autoUpdateStarted = false;
        showToast(ev.message || "새 버전을 준비 중입니다", "info");
      } else if (ev.phase === "noop") {
        hideUpdateOverlay();
        showToast(ev.message || "이미 최신입니다", "info");
      } else if (lbl && sub) {
        if (ev.phase === "handing_off") {
          lbl.textContent = "설치 준비 중…";
          sub.textContent = ev.message || "곧 재시작됩니다";
        }
      }
    } else if (ev.type === "done") {
      document.querySelectorAll(".skeleton").forEach(s => s.remove());
      updateGenUI(false, 0);
      scheduleGalleryRefresh();
      document.getElementById("progressLabel").textContent = `Done  ok ${ev.done || 0}  fail ${ev.failed || 0}`;
      document.getElementById("progressFill").style.width = (ev.done || 0) > 0 ? "100%" : "0%";
      document.getElementById("statusLabel").textContent = `Completed  ${ev.done || 0} image(s) saved`;
      // Was `return`: it threw away every event still in this poll and skipped
      // the tab-strip refresh below, so the tab's "generating" dot stayed on.
      doneSeen = true;
      // Image events BEFORE this "done" belong to the batch that just ended and
      // must not re-arm the progress UI below. Ones AFTER it (a new batch begun
      // within the same poll) still count.
      anyDone = anyFailed = false;
    }
  }
  if (anyDone || anyFailed) {
    scheduleGalleryRefresh();
    updateProgress(lastDone + lastFailed, lastTotal, lastOutstanding);
    if (typeof lastOutstanding === "number") updateGenUI(true, lastOutstanding);
  }
  // Progress happened somewhere else — repaint the tab strip (badge/spinner)
  // without disturbing the project on screen.
  if (anyDone || anyFailed || anyOther || doneSeen) refreshProjects();
}

function updateProgress(cur, tot, outstanding) {
  if (tot > 0) document.getElementById("progressFill").style.width = `${(cur / tot) * 100}%`;
  const remaining = typeof outstanding === "number" ? outstanding : Math.max(0, tot - cur);
  document.getElementById("progressLabel").textContent =
    `Done ${cur} / ${tot}   •   Remaining ${remaining}`;
  document.getElementById("statusLabel").textContent =
    `Generating… ${cur}/${tot} done, ${remaining} remaining`;
}

async function pollLogs() {
  // Default to this tab's own lines; "전체 탭" shows every project's.
  const all = document.getElementById("logAllChk")?.checked ? "?all=1" : "";
  const d = await api("/api/logs" + all);
  if (!d.logs) return;
  const box = document.getElementById("logBox");
  const text = d.logs.join("\n");
  if (box.textContent === text) return;      // no repaint => no scroll jitter
  // Only pin to the bottom when the user was already there — otherwise reading
  // back through the log fought the 2s poll.
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
  box.textContent = text;
  if (atBottom) box.scrollTop = box.scrollHeight;
}

async function refreshApiStatus() {
  const d = await api("/api/status");
  if (!d.vertex) return;
  document.getElementById("vertexDot").className = "dot " + d.vertex;
  document.getElementById("studioDot").className = "dot " + d.studio;
  const openaiDot = document.getElementById("openaiDot");
  if (openaiDot) {
    openaiDot.className = "dot " + (d.openai || "disconnected");
    // A red dot with no explanation reads as "my key is broken". When the key
    // is only a ticket into the company server, the real reason is usually
    // "that server is not reachable from here" — say so.
    if (!PERSONAL) {                 // the personal edition's dots carry the key state as their tooltip
      openaiDot.title = d.openai_detail || "";
      const row = openaiDot.closest(".api-row") || openaiDot.parentElement;
      if (row) row.title = d.openai_detail || "";
    }
  }
  const seedreamDot = document.getElementById("seedreamDot");
  if (seedreamDot) seedreamDot.className = "dot " + (d.seedream || "disconnected");
  _syncVendorDots(d);
  if (PERSONAL && d.route) {
    // Switched from somewhere else, or Atlas's list was fetched again (models open / close): follow it.
    if (!_routeSwitching && (d.route !== _route || (d.atlas_at && _atlas && d.atlas_at !== _atlas.fetched_at))) _atlasResync();
    _syncRouteDots(d);
  }
  renderGwBanner(d.gw);
  _anyGenerating = !!d.any_generating;
  // Status is always the ACTIVE project's, so the placeholder count follows the
  // tab on screen: a background batch never steals or clears them.
  if (d.is_generating) {
    updateGenUI(true, d.outstanding || 0);
    syncSkeletons(d.outstanding || 0);
  }
  if (!d.is_generating && isGenerating) { updateGenUI(false, 0); syncSkeletons(0); refreshGallery(); }
  if (d.close_requested) showCloseDialog();
  // Keep window title in sync with project dirty state
  const projName = d.current_project
    ? d.current_project.split(/[\\/]/).pop().replace(/\.json$/i, "")
    : "";
  updateTitleDirty(!!d.project_dirty, projName);
}

// ==========================================
// Key server banner — approval number / cut off / can't reach
// ==========================================
// 키는 PC 에 평문으로 두지 않고 키 서버가 준다. 승인 전인 새 PC 는 여기 번호가 뜨고,
// 관리자가 그 번호를 관리자 페이지에 넣으면 몇 초 뒤 저절로 사라진다.
// 클릭을 가로채지 않는다(pointer-events: none) — 읽어 주기만 하면 되는 안내다.
let _gwPrevState = "";
function renderGwBanner(gw) {
  if (PERSONAL) return renderPersonalBanner(gw || {});
  gw = gw || {};
  const st = gw.state || "";
  let el = document.getElementById("gwBanner");
  const visible = st === "pending" || st === "revoked" || st === "denied" || st === "error";
  if (!visible) {
    if (el) el.remove();
    if ((_gwPrevState === "pending" || _gwPrevState === "revoked") && st === "ok") {
      showToast("승인됐어요 — 이제 이미지를 만들 수 있어요", "success");
    }
    _gwPrevState = st;
    return;
  }
  _gwPrevState = st;
  const code = gw.code || "";
  const key = st + "|" + code + "|" + (gw.msg || "");
  if (el && el.dataset.k === key) return;          // 그대로면 다시 그리지 않는다
  if (!el) {
    el = document.createElement("div");
    el.id = "gwBanner";
    document.body.appendChild(el);
  }
  el.dataset.k = key;
  el.className = "gw-banner" + (st === "pending" ? "" : " warn");
  el.textContent = "";
  const add = (cls, text) => {
    const div = document.createElement("div");
    div.className = cls;
    div.textContent = text;
    el.appendChild(div);
  };
  if (st === "pending" || (st === "revoked" && code)) {
    add("gw-title", st === "pending" ? "이 PC는 아직 관리자 승인 전이에요" : (gw.msg || "이 PC는 사용이 중지됐어요"));
    if (code) {
      add("gw-code", code);
      add("gw-sub", "관리자에게 이 번호를 알려 주세요 · 관리자 페이지 → PC 탭 → 새 PC 승인");
    } else {
      add("gw-sub", "승인 요청을 보내는 중이에요…");
    }
  } else {
    add("gw-title", gw.msg || "키 서버에 연결하지 못했어요");
  }
}

// ==========================================
// Personal edition - my keys (v2026-11-23)
// ==========================================
// The keys are checked for free and kept encrypted on this PC by the server; the page only ever gets
// "set / last four / state" back. Models of a company without a key are locked in the menu.
const _MYKEY_ROWS = [
  { p: "studio", name: "Google AI Studio", what: "Gemini 모델", url: "https://aistudio.google.com/apikey",
    note: "이미지 모델은 Google 계정에 결제를 연결해야 써요" },
  { p: "openai", name: "OpenAI", what: "GPT Image", url: "https://platform.openai.com/api-keys",
    note: "조직 인증이 필요해요", noteUrl: "https://platform.openai.com/settings/organization/general" },
  { p: "ark", name: "BytePlus", what: "Seedream", url: "https://console.byteplus.com/ark/region:ark+ap-southeast-1/apiKey",
    note: "모델마다 콘솔에서 활성화가 필요해요" },
  // vendor: Atlas does not have these models, so their own key is used in both ways of sending.
  { p: "bfl", vendor: true, name: "Black Forest Labs", what: "FLUX", url: "https://dashboard.bfl.ai",
    note: "충전한 크레딧에서 나가요" },
  { p: "recraft", vendor: true, name: "Recraft", what: "일러스트 · SVG", url: "https://www.recraft.ai/app/api/api-keys",
    note: "API 유닛을 따로 충전해야 해요" },
  { p: "ideogram", vendor: true, name: "Ideogram", what: "글자 · 투명 배경", url: "https://ideogram.ai/platform",
    note: "키는 만들 때 한 번만 보여요" },
  { p: "meta", vendor: true, name: "Meta", what: "Muse Image", url: "https://dev.meta.ai/api-keys",
    note: "키는 만들 때 한 번만 보여요" },
];
// Atlas Cloud (2026-12-09): one key for every model it has, used when the switch at the top says so.
const _MYKEY_ATLAS_ROW = { p: "atlas", name: "Atlas Cloud", what: "Gemini · GPT Image · Seedream", url: "https://www.atlascloud.ai/console/api-keys",
  note: "충전한 잔액에서 나가요" };
const _MYKEY_PREFIX = { "gemini-": "studio", "gpt-image-": "openai", "seedream-": "ark" };
const _MYKEY_ERR = {
  bad_key: "키 모양이 아니에요 — 복사한 키를 그대로 붙여 넣어 주세요",
  invalid_key: "이 키는 받지 않았어요",
  vault_failed: "이 PC 에 암호화해 저장하지 못했어요",
  loading: "저장해 둔 키를 불러오는 중이에요 — 잠시 뒤 다시 눌러 주세요",
};
let _myKeys = null;             // {phase, keys: {provider: {set, tail, state, models_off}}}
let _myKeyMsg = {};             // provider -> {text, cls} shown under the row until the next refresh
let _myKeyOpen = "";            // the one row that is unfolded

function applyEditionUI() {
  if (!PERSONAL) return;
  const bar = document.getElementById("billingBar");
  if (bar) bar.style.display = "none";
  const btn = document.getElementById("myKeysBtn");
  if (btn) btn.style.display = "";
  // the top-right dots are the keys' live state here - clicking them opens my keys
  const dots = document.querySelector(".api-status");
  if (dots) {
    dots.classList.add("mykeys-link");
    dots.addEventListener("click", openMyKeys);
  }
  const vx = document.getElementById("vertexDot");
  if (vx) {
    vx.style.display = "none";
    const lab = vx.nextElementSibling;
    if (lab && lab.classList.contains("status-label")) lab.style.display = "none";
  }
  // Atlas mode shows one dot instead of the three companies'. Made here, so the company page has none.
  if (dots && !document.getElementById("atlasDot")) {
    const dot = document.createElement("span");
    dot.id = "atlasDot";
    dot.className = "dot disconnected";
    dot.style.display = "none";
    const lab = document.createElement("span");
    lab.className = "status-label";
    lab.textContent = "Atlas";
    lab.style.display = "none";
    dots.append(dot, lab);
  }
}

// Atlas mode: one dot (same colours: none grey, checked green, not checked yet yellow, rejected red).
function _syncRouteDots(d) {
  const atlas = atlasRoute();
  ["studioDot", "openaiDot", "seedreamDot"].forEach(id => {
    const dot = document.getElementById(id);
    if (!dot) return;
    dot.style.display = atlas ? "none" : "";
    const lab = dot.nextElementSibling;
    if (lab && lab.classList.contains("status-label")) lab.style.display = atlas ? "none" : "";
  });
  const ad = document.getElementById("atlasDot");
  if (!ad) return;
  ad.style.display = atlas ? "" : "none";
  if (ad.nextElementSibling) ad.nextElementSibling.style.display = atlas ? "" : "none";
  if (d && d.atlas) ad.className = "dot " + d.atlas;
}

async function refreshAtlas() {
  if (!PERSONAL) return;
  const d = await api("/api/personal/atlas");
  if (!d || !d.ok) return;
  _atlas = d;
  _route = d.route || "direct";
}

// The route or Atlas's list changed under the window (toggled, list fetched again): menus and panel follow.
// One at a time; asked again while one runs (a status poll and the switch at once), it runs once more after,
// and every caller waits for that - the switch must not draw the window from a list read before it.
let _atlasSyncP = null;
let _atlasSyncAgain = false;
function _atlasResync() {
  if (_atlasSyncP) { _atlasSyncAgain = true; return _atlasSyncP; }
  _atlasSyncP = (async () => {
    try {
      do {
        _atlasSyncAgain = false;
        await refreshAtlas();
        rebuildModelSelect();
        _reapplyPanel();
        _blankTabToOpenModel();
        _syncRouteDots();
        if (_myKeys) { _renderMyKeysBtn(_myKeys); renderPersonalBanner({ phase: _myKeys.phase }); }
        if (!document.getElementById("myKeysModal").classList.contains("hidden")) _renderMyKeyRows();
      } while (_atlasSyncAgain);
    } finally {
      _atlasSyncP = null;
    }
  })();
  return _atlasSyncP;
}

// An empty tab standing on the default model when Atlas does not have it (the switch was flipped after the tab was
// made): it moves to the model new tabs start on there. A tab with anything in it keeps its model, locked.
function _blankTabToOpenModel() {
  const sel = document.getElementById("modelSelect");
  const model = defaultModel();
  if (!PERSONAL || _localTabOps || model === DEFAULT_MODEL || sel.value !== DEFAULT_MODEL) return;
  if (refCount || allGalleryPaths.length || document.getElementById("fixedPrompt").value.trim()
      || [...document.querySelectorAll(".prompt-section-box")].some(el => el.value.trim())) return;
  rebuildModelSelect(model);
  applyModelSpec(model);
  saveSettings({ auto: true });
}

let _routeSwitching = false;      // the status poll leaves the route alone while the switch runs
async function setRoute(route) {
  if (!PERSONAL || route === _route || _routeSwitching) return;
  _routeSwitching = true;
  _routeHeld = [];
  let held, d;
  try {
    d = await api("/api/personal/route", { method: "POST", body: { route } });
    if (d && d.ok) {
      _route = d.route || route;
      await _atlasResync();
    }
  } finally {
    held = _routeHeld;
    _routeHeld = null;
    _routeSwitching = false;
  }
  if (!d || !d.ok) {
    showToast(_MYKEY_ERR[(d && d.error) || ""] || "바꾸지 못했어요", "error");
    _renderMyKeyRows();
    return;
  }
  _renderMyKeyRows();
  refreshApiStatus();
  const k = _myKeys && _myKeys.keys && _myKeys.keys.atlas;
  const head = route !== "atlas" ? "회사별 직통 키로 보내요"
    : (k && k.set ? "아틀라스 클라우드로 보내요" : "아틀라스 키를 넣으면 생성돼요");
  if (held.length) showToast(head + " · " + held.join(" · "), "warn");
  else showToast(head, route === "atlas" && !(k && k.set) ? "info" : "success");
}

function _modelLock(m) {
  const vendor = (MODEL_SPECS[migrateModelId(m)] || {}).vendor;
  if (atlasRoute() && !vendor) {
    const k = _myKeys && _myKeys.keys && _myKeys.keys.atlas;
    if (_myKeys && _myKeys.keys && !(k && k.set)) return "아틀라스 키 필요";
    if (!_atlas || !_atlas.models) return "";
    const a = _atlas.models[migrateModelId(m)];
    if (!a) return "아틀라스에 아직 없음";
    return a.open ? "" : (a.why || "아틀라스에서 지금 쓸 수 없어요");
  }
  if (!_myKeys || !_myKeys.keys) return "";
  const prov = Object.keys(_MYKEY_PREFIX).find(px => String(m || "").startsWith(px));
  const k = _myKeys.keys[vendor || _MYKEY_PREFIX[prov]];
  if (!k) return "";
  if (!k.set) return atlasRoute() ? "직통 키 필요" : "키 필요";
  if ((k.models_off || []).includes(m)) return "활성화 필요";
  return "";
}

async function refreshMyKeys() {
  if (!PERSONAL) return;
  const d = await api("/api/personal/keys");
  if (!d || !d.ok) return;
  _myKeys = d;
  if (d.route && d.route !== _route && !_routeSwitching) { await _atlasResync(); }   // switched elsewhere: follow
  _renderMyKeysBtn(d);
  rebuildModelSelect();
  renderPersonalBanner({ phase: d.phase });
  if (!document.getElementById("myKeysModal").classList.contains("hidden")) _renderMyKeyRows();
}

// The sidebar button: key tile + how many of the keys are in. Each company's state is shown live by
// the top-right dots (user 2026-11-24) - this only sets their tooltips, the colours come from /api/status.
function _renderMyKeysBtn(d) {
  const keys = (d && d.keys) || {};
  const btn = document.getElementById("myKeysBtn");
  const t = document.getElementById("myKeysText");
  if (!btn || !t) return;
  let n = 0;
  const tips = [];
  const dotOf = { studio: "studioDot", openai: "openaiDot", ark: "seedreamDot" };       // the others: <provider>Dot
  _MYKEY_ROWS.forEach(r => {
    const k = keys[r.p] || {};
    if (k.set) n++;
    const tip = r.name + " — " + _myKeyStateText(k).text;
    tips.push(tip);
    const dot = document.getElementById(dotOf[r.p] || r.p + "Dot");
    if (dot) {
      dot.title = tip;
      if (dot.nextElementSibling) dot.nextElementSibling.title = tip;
    }
  });
  const ak = keys.atlas || {};
  const atip = _MYKEY_ATLAS_ROW.name + " — " + _myKeyStateText(ak).text;
  const ad = document.getElementById("atlasDot");
  if (ad) {
    ad.title = atip;
    if (ad.nextElementSibling) ad.nextElementSibling.title = atip;
  }
  if (atlasRoute()) {
    // One key does it all here: the count is that key.
    t.textContent = "Atlas";
    btn.classList.toggle("needs", !ak.set);
    btn.title = ["내 키 · 아틀라스 클라우드 키로 보내는 중", atip, ...tips.filter((_, i) => _MYKEY_ROWS[i].vendor)].join(String.fromCharCode(10));
    return;
  }
  t.textContent = n + "/" + _MYKEY_ROWS.length;
  btn.classList.toggle("needs", n === 0);
  btn.title = ["내 키 · 눌러서 넣기·바꾸기"].concat(tips).join(String.fromCharCode(10));
}

function _myKeyStateText(k) {
  if (!k || !k.set) return { text: "없음", cls: "" };
  if (k.state === "rejected") return { text: "거절됨 …" + k.tail + " — 다시 넣어 주세요", cls: "bad" };
  if (k.state === "unchecked") return { text: "확인 전 …" + k.tail + " — 인터넷이 되면 다음에 켤 때 확인해요", cls: "" };
  let text = "✓ 확인됨 …" + k.tail;
  if ((k.models_off || []).length) text += " · 콘솔에서 활성화 필요: " + k.models_off.map(m => (MODEL_LABELS[m] || m)).join(", ");
  return { text, cls: "ok" };
}

// The same, short enough for the folded row.
function _myKeyShort(k) {
  if (!k || !k.set) return { text: "키 없음", cls: "" };
  if (k.state === "rejected") return { text: "거절됨 …" + k.tail, cls: "bad" };
  if (k.state === "unchecked") return { text: "확인 전 …" + k.tail, cls: "" };
  return (k.models_off || []).length ? { text: "활성화 필요 …" + k.tail, cls: "bad" } : { text: "✓ …" + k.tail, cls: "ok" };
}

// The switch at the top of my keys: each company's key, or one Atlas Cloud key. Made here (personal only).
function _renderMyKeysRoute(box) {
  let el = document.getElementById("myKeysRoute");
  if (!el) {
    el = document.createElement("div");
    el.id = "myKeysRoute";
    el.className = "mykeys-route";
    box.parentNode.insertBefore(el, box);
  }
  el.textContent = "";
  const head = document.createElement("div");
  head.className = "mykeys-route-head";
  head.textContent = "연결 방식";
  el.appendChild(head);
  [["direct", "회사별 직통 키"], ["atlas", "아틀라스 클라우드 키 하나"]].forEach(([v, label]) => {
    const lab = document.createElement("label");
    lab.className = "mykeys-route-opt" + (_route === v ? " on" : "");
    const inp = document.createElement("input");
    inp.type = "radio";
    inp.name = "myKeysRoute";
    inp.value = v;
    inp.checked = _route === v;
    inp.onchange = () => setRoute(v);
    lab.append(inp, document.createTextNode(" " + label));
    el.appendChild(lab);
  });
  if (atlasRoute()) {
    const why = document.createElement("div");
    why.className = "mykeys-route-head";
    why.textContent = "FLUX · Recraft · Ideogram · Muse는 아틀라스에 없어서 그 회사 키로 보내요.";
    el.appendChild(why);
  }
  const foot = document.querySelector("#myKeysModal .mykeys-foot");
  if (foot) {
    foot.textContent = "";
    foot.append("키는 이 PC · 이 윈도우 계정에서만 풀리게 암호화해 둬요.", document.createElement("br"),
      atlasRoute() ? "생성 요금은 아틀라스 잔액에서, 회사 키로 보낸 것은 그 회사 계정에서 나가요." : "생성 요금은 각 회사가 본인 계정에 청구해요.");
  }
}

function _renderMyKeyRows() {
  const box = document.getElementById("myKeysRows");
  if (!box) return;
  box.textContent = "";
  _renderMyKeysRoute(box);
  const atlas = atlasRoute();
  // The rows in use come first; those of the way not in use stay under them (switching back finds them as they were), dimmed.
  const unused = r => !r.vendor && (r.p === "atlas") !== atlas;
  const all = [_MYKEY_ATLAS_ROW, ..._MYKEY_ROWS];
  [...all.filter(r => !unused(r)), ...all.filter(unused)].forEach(r => {
    const k = (_myKeys && _myKeys.keys && _myKeys.keys[r.p]) || {};
    const open = _myKeyOpen === r.p;
    const row = document.createElement("div");
    row.className = "mykey-row" + (unused(r) ? " dim" : "") + (open ? " open" : "");
    const head = document.createElement("button");
    head.type = "button";
    head.className = "mykey-head";
    head.id = "mykeyhead-" + r.p;
    head.setAttribute("aria-expanded", String(open));
    head.innerHTML = '<span class="mykey-name"></span><span class="mykey-what"></span><span class="mykey-short"></span>'
      + _svgIcon('<path d="M6 9l6 6 6-6"/>', 14);
    head.children[0].textContent = r.name;
    head.children[1].textContent = r.what;
    const short = _myKeyShort(k);
    head.children[2].textContent = short.text;
    head.children[2].className = "mykey-short " + short.cls;
    head.onclick = () => {
      _myKeyOpen = open ? "" : r.p;
      _renderMyKeyRows();
      document.getElementById(open ? "mykeyhead-" + r.p : "mykey-" + r.p)?.focus();
    };
    const body = document.createElement("div");
    body.className = "mykey-body";
    const line = document.createElement("div");
    line.className = "mykey-line";
    const inp = document.createElement("input");
    inp.type = "password";
    inp.autocomplete = "off";
    inp.spellcheck = false;
    inp.placeholder = k.set ? "새 키로 바꾸려면 붙여 넣기" : "키 붙여 넣기";
    inp.id = "mykey-" + r.p;
    inp.addEventListener("keydown", e => { if (e.key === "Enter") saveMyKey(r.p); });
    const save = document.createElement("button");
    save.className = "btn-accent-sm";
    save.textContent = "확인·저장";
    save.onclick = () => saveMyKey(r.p);
    line.append(inp, save);
    if (k.set) {
      const del = document.createElement("button");
      del.className = "btn-sm";
      del.textContent = "지우기";
      del.onclick = () => deleteMyKey(r.p);
      line.append(del);
    }
    const st = document.createElement("div");
    const msg = _myKeyMsg[r.p] || _myKeyStateText(k);
    st.className = "mykey-state " + (msg.cls || "");
    st.textContent = msg.text;
    const note = document.createElement("div");
    note.className = "mykey-note";
    const a = document.createElement("a");
    a.href = r.url; a.target = "_blank"; a.rel = "noopener";
    a.textContent = "키 만드는 곳 ↗";
    note.append(a, document.createTextNode(" · "));
    if (r.noteUrl) {
      const b = document.createElement("a");
      b.href = r.noteUrl; b.target = "_blank"; b.rel = "noopener";
      b.textContent = r.note + " ↗";
      note.append(b);
    } else {
      note.append(document.createTextNode(r.note));
    }
    body.append(line, st, note);
    row.append(head, body);
    box.appendChild(row);
  });
}

async function openMyKeys() {
  if (!PERSONAL) return;
  _myKeyMsg = {};
  _myKeyOpen = "";
  await refreshMyKeys();
  _renderMyKeyRows();
  document.getElementById("myKeysModal").classList.remove("hidden");
}

function closeMyKeys() {
  document.getElementById("myKeysModal").classList.add("hidden");
  _myKeyMsg = {};
}

async function saveMyKey(provider) {
  const inp = document.getElementById("mykey-" + provider);
  const key = (inp && inp.value) || "";
  if (!key.trim()) return;
  _myKeyMsg[provider] = { text: "확인하는 중…", cls: "" };
  _renderMyKeyRows();
  const d = await api("/api/personal/keys", { method: "POST", body: { provider, key } });
  if (d && d.ok) {
    _myKeyMsg[provider] = null;
    delete _myKeyMsg[provider];
    if (d.state === "unchecked") showToast("인터넷 문제로 아직 확인하지 못했어요 — 저장해 두고 다음에 켤 때 확인해요", "info");
    else showToast("키를 저장했어요", "success");
  } else {
    const why = _MYKEY_ERR[(d && d.error) || ""] || ((d && d.error) || "저장하지 못했어요");
    _myKeyMsg[provider] = { text: why + (d && d.reason ? " (" + d.reason + ")" : ""), cls: "bad" };
  }
  await refreshMyKeys();
  _renderMyKeyRows();
}

async function deleteMyKey(provider) {
  const d = await api("/api/personal/keys", { method: "DELETE", body: { provider } });
  if (!d || !d.ok) showToast(_MYKEY_ERR[(d && d.error) || ""] || "지우지 못했어요", "error");
  await refreshMyKeys();
  _renderMyKeyRows();
}

let _personalBannerKey = "";
function renderPersonalBanner(gw) {
  const phase = gw.phase || (_myKeys && _myKeys.phase) || "";
  if (_myKeys && phase && _myKeys.phase !== phase) {   // loading -> ready / unreadable: read the keys again
    _myKeys.phase = phase;
    refreshMyKeys();
    return;
  }
  let el = document.getElementById("gwBanner");
  const none = _myKeys && _myKeys.keys && (atlasRoute()
    ? ![_MYKEY_ATLAS_ROW, ..._MYKEY_ROWS.filter(r => r.vendor)].some(r => _myKeys.keys[r.p] && _myKeys.keys[r.p].set)
    : !_MYKEY_ROWS.some(r => _myKeys.keys[r.p] && _myKeys.keys[r.p].set));
  let title = "";
  if (phase === "unreadable") title = "저장해 둔 키를 열지 못했어요 — 다시 넣어 주세요";
  else if (phase === "ready" && none) title = "개인판이에요 — 내 키를 넣어야 생성돼요";
  if (!title) { if (el) el.remove(); _personalBannerKey = ""; return; }
  if (el && _personalBannerKey === title) return;
  if (!el) {
    el = document.createElement("div");
    el.id = "gwBanner";
    document.body.appendChild(el);
  }
  _personalBannerKey = title;
  el.className = "gw-banner personal" + (phase === "unreadable" ? " warn" : "");
  el.textContent = "";
  const t = document.createElement("div");
  t.className = "gw-title";
  t.textContent = title;
  const b = document.createElement("button");
  b.className = "btn-accent-sm gw-btn";
  b.textContent = "키 넣기";
  b.onclick = openMyKeys;
  el.append(t, b);
}

// ==========================================
// Folder / Project
// ==========================================
async function browseFolder() {
  const d = await api("/api/browse-folder", { method: "POST" });
  if (d.ok) {
    document.getElementById("folderInput").value = d.folder;
    showToast("Folder set", "success");
  }
}

// ==========================================
// New Project — Ctrl+N, sidebar button
// ==========================================
async function newProject() {
  // Fetch dirty state + current project name
  let info = {};
  try { info = await api("/api/close-info"); } catch (e) {}
  const dirty = !!info.project_dirty;
  const hasContent = !!info.has_content;

  // Nothing to lose — just reset
  if (!hasContent || (!dirty && !info.current_project)) {
    await _doNewProject();
    return;
  }

  // Show confirmation modal
  const cur = document.getElementById("newProjectCurrent");
  if (info.current_project_name) {
    cur.style.display = "block";
    cur.textContent = `현재 프로젝트: ${info.current_project_name}`;
  } else {
    cur.style.display = "none";
  }
  document.getElementById("newProjectModal").classList.remove("hidden");
}

async function _doNewProject() {
  // Clear server state
  await api("/api/project/new", { method: "POST" });
  // Reload UI from fresh server state
  await loadSettings();
  await refreshGallery();
  await refreshRefs();
  updateTitleDirty(false, "");
  showToast("New project started", "success");
}

function newProjectCancel() {
  document.getElementById("newProjectModal").classList.add("hidden");
}

async function newProjectDiscard() {
  document.getElementById("newProjectModal").classList.add("hidden");
  await _doNewProject();
}

async function newProjectSaveAndContinue() {
  document.getElementById("newProjectModal").classList.add("hidden");
  await saveSettings();
  const d = await api("/api/project/save", { method: "POST", body: {} });
  if (!d.ok) {
    showToast(d.error || "저장 실패", "error");
    return;
  }
  await _doNewProject();
}

// Keep the window title in sync with project state ("NanoBanana — name *")
// The edition's window title ("NanoBanana" / "NanoBanana Personal"), as the server wrote it into <title>.
const NB_APP_TITLE = document.title || "NanoBanana";
function updateTitleDirty(dirty, projectName) {
  let base = NB_APP_TITLE;
  if (projectName) base += ` — ${projectName}`;
  if (dirty) base += " *";
  document.title = base;
}

// Ctrl+S — overwrite the current project file, no dialog. It only asks for a
// name the very first time, when there is nothing to overwrite yet.
// Previously Ctrl+S ALWAYS opened the name box with the field cleared, so
// saving an already-saved project looked like it wanted to create a new one.
async function saveProject() {
  await saveActiveProjectQuiet();
}

// Ctrl+Shift+S — always ask for a name (save a copy under a new name).
async function saveProjectAs() {
  await saveSettings();
  const info = await api("/api/close-info");
  openSaveModal(info, true);
}

let _pendingSaveResolve = null;
function openSaveModal(info, isSaveAs) {
  const cur = document.getElementById("saveCurrentProject");
  if (info.current_project_name) {
    cur.style.display = "block";
    cur.textContent = isSaveAs
      ? `현재: ${info.current_project_name} → 새 이름으로 저장합니다`
      : `현재: ${info.current_project_name} (이름을 비우면 덮어씁니다)`;
  } else {
    cur.style.display = "none";
  }
  document.getElementById("saveSavePath").textContent = `저장 위치: ${info.save_dir || ""}`;
  const input = document.getElementById("saveProjectName");
  const base = (info.current_project_name || "").replace(/\.json$/i, "");
  input.value = isSaveAs && base ? base + "_2" : "";
  document.getElementById("saveModal").classList.remove("hidden");
  setTimeout(() => { input.focus(); input.select(); }, 50);
}

function closeSaveModal() {
  document.getElementById("saveModal").classList.add("hidden");
  if (_pendingSaveResolve) { const r = _pendingSaveResolve; _pendingSaveResolve = null; r(false); }
}

// Pending save name while the conflict modal is open (so the user's choice
// knows what name to retry with).
let _pendingSaveName = "";
let _pendingSuggestedName = "";

async function confirmSaveProject() {
  const name = document.getElementById("saveProjectName").value.trim();
  // A blank name only means "overwrite" when there IS a named file to
  // overwrite — the hint line is what tells the user so. Without it, a blank
  // name would land on a machine-generated filename nobody chose.
  if (!name && document.getElementById("saveCurrentProject").style.display === "none") {
    showToast("이름을 입력해 주세요", "error");
    document.getElementById("saveProjectName").focus();
    return;
  }
  // Take the resolver before closeSaveModal() can settle it as "cancelled".
  const resolve = _pendingSaveResolve;
  _pendingSaveResolve = null;
  document.getElementById("saveModal").classList.add("hidden");
  const d = await api("/api/project/save", { method: "POST", body: { name } });
  if (d.ok) {
    showToast(`저장됨: ${d.name || "project"}`, "success");
    await refreshProjects();
    if (resolve) resolve(true);
    return;
  }
  if (resolve) _pendingSaveResolve = resolve;   // 충돌 대화상자로 이어짐
  if (d.conflict) {
    // Server found an existing file with the same name (not the currently
    // loaded project). Ask the user what to do instead of silently clobbering.
    _pendingSaveName = name;
    _pendingSuggestedName = d.suggested || (name + "_2");
    document.getElementById("saveConflictDesc").textContent =
      `"${d.existing_name}"이(가) 이미 저장 폴더에 있습니다. 덮어쓸까요, 아니면 "${_pendingSuggestedName}.json"으로 저장할까요?`;
    document.getElementById("saveConflictSuffixBtn").textContent =
      `"${_pendingSuggestedName}"(으)로 저장`;
    document.getElementById("saveConflictModal").classList.remove("hidden");
    return;
  }
  showToast(d.error || "Save failed", "error");
}

function closeSaveConflict() {
  document.getElementById("saveConflictModal").classList.add("hidden");
  _pendingSaveName = "";
  _pendingSuggestedName = "";
  // MUST settle the pending save promise. The tab-close and app-close flows
  // `await` it; cancelling here without resolving left them waiting forever —
  // the app would simply refuse to close with no visible reason.
  if (_pendingSaveResolve) { const r = _pendingSaveResolve; _pendingSaveResolve = null; r(false); }
}

async function confirmSaveConflict(strategy) {
  const name = _pendingSaveName;
  const resolve = _pendingSaveResolve;
  _pendingSaveResolve = null;
  document.getElementById("saveConflictModal").classList.add("hidden");
  _pendingSaveName = "";
  _pendingSuggestedName = "";
  if (!name) { if (resolve) resolve(false); return; }
  const d = await api("/api/project/save", { method: "POST", body: { name, strategy } });
  if (d.ok) {
    showToast(`저장됨: ${d.name || "project"}`, "success");
    await refreshProjects();
  } else {
    showToast(d.error || "저장 실패", "error");
  }
  if (resolve) resolve(!!d.ok);
}

async function loadProject() {
  // Show the Recent Projects modal instead of a file dialog — recent list
  // is more useful than navigating the filesystem. "Open Other JSON" link
  // in the modal still falls through to the OS file dialog.
  let projects = [];
  try {
    const d = await api("/api/project/recent");
    projects = d.projects || [];
  } catch (e) {}
  if (projects.length === 0) {
    const d = await api("/api/browse-project", { method: "POST" });
    if (d.ok && d.filepath) await openProjectInTab(d.filepath);
    return;
  }
  document.getElementById("projectsModalTitle").textContent = "프로젝트 열기";
  document.getElementById("projectsModalDesc").textContent =
    "최근 프로젝트에서 선택하거나 다른 위치의 JSON 파일을 열 수 있어요.";
  document.getElementById("projectsModalCancelBtn").textContent = "취소";
  showProjectsModal(projects);
}

// ==========================================
// Recent Projects Picker
// ==========================================
async function checkRecentProjects() {
  if (allGalleryPaths.length > 0) return;
  const d = await api("/api/project/recent");
  if (d.projects?.length) {
    // First launch: offer to restore recent, else start blank
    document.getElementById("projectsModalTitle").textContent = "최근 프로젝트를 여시겠어요?";
    document.getElementById("projectsModalDesc").textContent =
      "이전에 작업하던 프로젝트에서 이어갈 수 있어요. 처음부터 시작하려면 '빈 프로젝트로 시작'을 누르세요.";
    document.getElementById("projectsModalCancelBtn").textContent = "빈 프로젝트로 시작";
    showProjectsModal(d.projects);
  }
}

// Name/prompt filter over the (now complete) project list. With ~100 saved
// projects, scrolling alone is not a way to find one.
let _projectsAll = [];
function filterProjectList() {
  const q = (document.getElementById("projectsSearch")?.value || "").trim().toLowerCase();
  const shown = !q ? _projectsAll : _projectsAll.filter(p =>
    (p.name || "").toLowerCase().includes(q) || (p.prompt || "").toLowerCase().includes(q));
  renderProjectList(shown);
  const badge = document.getElementById("projectsCount");
  if (badge) badge.textContent = q ? `${shown.length} / ${_projectsAll.length}개` : `${_projectsAll.length}개`;
}

// Same jump controls as the gallery, for the (now ~100 row) project picker.
function updateProjectsJump() {
  const list = document.getElementById("projectsList");
  const wrap = document.getElementById("projectsJump");
  if (!list || !wrap) return;
  const overflow = list.scrollHeight - list.clientHeight;
  if (overflow < 240) {          // 갤러리보다 낮은 문턱: 목록 행이 훨씬 큼
    wrap.classList.remove("show");
    wrap.setAttribute("aria-hidden", "true");
    return;
  }
  wrap.classList.add("show");
  wrap.setAttribute("aria-hidden", "false");
  const btns = wrap.querySelectorAll(".jump-btn");
  btns[0]?.classList.toggle("at-edge", list.scrollTop <= 40);
  btns[1]?.classList.toggle("at-edge", list.scrollTop >= overflow - 40);
}

function jumpProjectList(where) {
  const list = document.getElementById("projectsList");
  if (!list) return;
  list.scrollTop = where === "top" ? 0 : Math.max(0, list.scrollHeight - list.clientHeight);
  updateProjectsJump();
}

(function setupProjectsJump() {
  const list = document.getElementById("projectsList");
  if (!list) return;
  let last = 0, trail = null;
  list.addEventListener("scroll", () => {
    const now = Date.now();
    if (now - last >= 100) { last = now; updateProjectsJump(); }
    clearTimeout(trail);
    trail = setTimeout(updateProjectsJump, 140);
  }, { passive: true });
  window.addEventListener("resize", updateProjectsJump);
})();

function showProjectsModal(projects) {
  const modal = document.getElementById("projectsModal");
  _projectsAll = projects || [];
  const search = document.getElementById("projectsSearch");
  if (search) search.value = "";
  filterProjectList();
  modal.classList.remove("hidden");
  if (search) setTimeout(() => search.focus(), 60);
}

function renderProjectList(projects) {
  const list = document.getElementById("projectsList");
  list.innerHTML = "";
  projects.forEach(p => {
    const card = document.createElement("div");
    card.className = "project-card";
    card.addEventListener("click", () => { loadProjectByPath(p.filepath); closeProjectsModal(); });

    const prev = document.createElement("div");
    prev.className = "project-preview";
    if (p.preview_path) {
      const i = document.createElement("img");
      // Lazy: the list can now be ~100 rows long and we don't want 100
      // thumbnail requests firing the moment the dialog opens.
      i.loading = "lazy";
      i.src = `/api/gallery/thumb?path=${encodeURIComponent(p.preview_path)}&size=128`;
      prev.appendChild(i);
    } else {
      const n = document.createElement("div");
      n.className = "no-preview";
      n.textContent = "No preview";
      prev.appendChild(n);
    }
    card.appendChild(prev);

    const info = document.createElement("div");
    info.className = "project-info";
    const nm = document.createElement("div");
    nm.className = "project-name";
    nm.textContent = p.name;
    info.appendChild(nm);
    const mt = document.createElement("div");
    mt.className = "project-meta";
    mt.textContent = `${formatDateTime(p.modified_at)} (${formatRelativeTime(p.modified_at)}) \u2022 ${p.image_count}\uc7a5`;
    info.appendChild(mt);
    const pr = document.createElement("div");
    pr.className = "project-prompt";
    const pt = (p.prompt || "").replace(/\n/g, " ").trim() || "No prompt";
    pr.textContent = pt.length > 84 ? pt.substring(0, 81) + "..." : pt;
    info.appendChild(pr);
    card.appendChild(info);
    list.appendChild(card);
  });
  if (!projects.length) {
    const empty = document.createElement("div");
    empty.className = "projects-empty";
    empty.textContent = "검색 결과가 없습니다";
    list.appendChild(empty);
  }
  // 행 수가 바뀌면 스크롤 가능 여부도 바뀐다 (검색 필터 포함)
  list.scrollTop = 0;
  updateProjectsJump();
  setTimeout(updateProjectsJump, 250);   // 썸네일 로드 후 높이 확정
}

function closeProjectsModal() { document.getElementById("projectsModal").classList.add("hidden"); }

// Opening a saved project gets its OWN tab — it never replaces whatever the
// user currently has open (that was the old behaviour and it silently threw
// away unsaved work).
async function loadProjectByPath(fp) {
  await openProjectInTab(fp);
}

async function loadProjectFromBrowser() {
  // Open the OS file dialog directly. Pre-v2201 this delegated to
  // loadProject(), which re-runs the recent-projects check and — if
  // recents exist (which they always do when this button is visible) —
  // just pops the same modal back up. Button looked completely dead.
  // The dialog now only PICKS a path; the file is opened in its own tab so
  // the project currently on screen is never replaced.
  closeProjectsModal();
  const d = await api("/api/browse-project", { method: "POST" });
  if (d.ok && d.filepath) await openProjectInTab(d.filepath);
}

// Absolute date first — "2일 전" alone made it impossible to tell two old
// projects apart, which is the main thing you need when picking one.
function formatDateTime(ts) {
  if (!ts) return "날짜 없음";
  const d = new Date(ts * 1000);
  const p = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

function formatRelativeTime(ts) {
  if (!ts) return "Unknown";
  const d = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (d < 60) return "Just now";
  const m = Math.floor(d / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

// ==========================================
// Sidebar Toggle
// ==========================================
document.getElementById("toggleSidebar").addEventListener("click", () => {
  const sb = document.getElementById("sidebar");
  const btn = document.getElementById("toggleSidebar");
  sb.classList.toggle("hidden");
  btn.textContent = sb.classList.contains("hidden") ? "Show Panel" : "Hide Panel";
});

// Click empty area of gallery grid to deselect
document.getElementById("galleryGrid").addEventListener("click", (e) => {
  if (e.target.closest(".card") || e.target.closest(".skeleton")) return;
  if (_marqueeMoved) return;   // ignore click that ended a drag
  if (selectedPaths.length > 0) {
    selectedPaths = [];
    updateSelectionUI();
    document.getElementById("countBadge").textContent = `${allGalleryPaths.length} images`;
  }
});

// ============================================================
// Marquee drag selection on gallery background
// ============================================================
let _marqueeEl = null;
let _marqueeStart = null;
let _marqueeMoved = false;
let _marqueePreSelected = [];

(function setupMarquee() {
  const grid = document.getElementById("galleryGrid");
  if (!grid) return;

  grid.addEventListener("mousedown", (e) => {
    // Only start marquee on empty area (not on cards/skeletons/buttons)
    if (e.button !== 0) return;
    if (e.target.closest(".card") || e.target.closest(".skeleton")) return;
    if (e.target.closest("button") || e.target.closest("input")) return;

    const gridRect = grid.getBoundingClientRect();
    _marqueeStart = {
      x: e.clientX - gridRect.left + grid.scrollLeft,
      y: e.clientY - gridRect.top + grid.scrollTop,
    };
    _marqueeMoved = false;
    _marqueePreSelected = e.ctrlKey || e.shiftKey ? [...selectedPaths] : [];
  });

  grid.addEventListener("mousemove", (e) => {
    if (!_marqueeStart) return;
    const gridRect = grid.getBoundingClientRect();
    const curX = e.clientX - gridRect.left + grid.scrollLeft;
    const curY = e.clientY - gridRect.top + grid.scrollTop;
    const dx = Math.abs(curX - _marqueeStart.x);
    const dy = Math.abs(curY - _marqueeStart.y);
    if (!_marqueeMoved && (dx > 3 || dy > 3)) {
      _marqueeMoved = true;
      _marqueeEl = document.createElement("div");
      _marqueeEl.className = "marquee";
      grid.appendChild(_marqueeEl);
    }
    if (_marqueeMoved && _marqueeEl) {
      const x = Math.min(_marqueeStart.x, curX);
      const y = Math.min(_marqueeStart.y, curY);
      const w = Math.abs(curX - _marqueeStart.x);
      const h = Math.abs(curY - _marqueeStart.y);
      _marqueeEl.style.left = x + "px";
      _marqueeEl.style.top = y + "px";
      _marqueeEl.style.width = w + "px";
      _marqueeEl.style.height = h + "px";

      // Compute intersections with cards
      const rect = { x, y, w, h };
      const hits = [];
      document.querySelectorAll(".card").forEach(card => {
        const cardR = card.getBoundingClientRect();
        const cx = cardR.left - gridRect.left + grid.scrollLeft;
        const cy = cardR.top - gridRect.top + grid.scrollTop;
        if (cx < rect.x + rect.w && cx + cardR.width > rect.x &&
            cy < rect.y + rect.h && cy + cardR.height > rect.y) {
          hits.push(card.dataset.path);
        }
      });
      const base = _marqueePreSelected;
      const merged = [...new Set([...base, ...hits])];
      selectedPaths = merged;
      updateSelectionUI();
    }
  });

  const endMarquee = () => {
    _marqueeStart = null;
    if (_marqueeEl) {
      _marqueeEl.remove();
      _marqueeEl = null;
    }
    // Keep _marqueeMoved true briefly so the following click event ignores
    setTimeout(() => { _marqueeMoved = false; }, 50);
  };
  grid.addEventListener("mouseup", endMarquee);
  grid.addEventListener("mouseleave", endMarquee);
})();

// ==========================================
// Image Viewer — opens in a separate native pywebview window
// (reference-monitor style, like the original desktop app).
// Falls back to the in-page canvas modal when pywebview bridge is unavailable.
// ==========================================
function openViewerWindow(filepath, cmp) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.open_viewer) {
    try {
      window.pywebview.api.open_viewer(filepath, cmp || null);
      return;
    } catch (e) {
      console.error("pywebview.api.open_viewer failed:", e);
    }
  }
  // No pywebview (the Mac build runs in a normal browser): open the real
  // viewer page in its own window rather than dropping to the bare in-page
  // modal, so compare / OK컷 / the prompt footer work there too. `pid` pins it
  // to this project exactly like the Windows launcher does.
  let url = `/viewer?path=${encodeURIComponent(filepath)}`;
  if (activePid) url += `&pid=${encodeURIComponent(activePid)}`;
  if (cmp) url += `&cmp=${encodeURIComponent(cmp)}`;
  const w = window.open(url, "nbViewer");
  if (w) { try { w.focus(); } catch (_) {} return; }
  // Popup blocked — fall back to the in-page modal.
  if (!cmp) openViewer(filepath);
  else showToast("팝업이 차단되어 비교 창을 열지 못했습니다", "warn");
}

// Gallery header "⇆ 비교": open the split-compare viewer on the 2 selected
// images (left = first selected).
function openCompareSelected() {
  if (selectedPaths.length !== 2) {
    showToast("비교하려면 이미지 2개를 선택하세요 (Ctrl+클릭)", "warn");
    return;
  }
  if (selectedPaths.some(p => /\.gif$/i.test(p))) {
    showToast("GIF는 비교할 수 없습니다 — 미리보기에서 재생해 주세요", "warn");
    return;
  }
  openViewerWindow(selectedPaths[0], selectedPaths[1]);
}

function openViewer(filepath) {
  const modal = document.getElementById("viewerModal");
  const canvas = document.getElementById("viewerCanvas");
  modal.classList.remove("hidden");
  viewerPath = filepath;

  const img = new window.Image();
  img.onload = () => {
    viewerState = { img, scale: 1, offsetX: 0, offsetY: 0, dragging: false, lastX: 0, lastY: 0 };
    fitViewer();
  };
  img.src = `/api/gallery/image?path=${encodeURIComponent(filepath)}`;

  document.getElementById("viewerTitle").textContent = filepath.split(/[/\\]/).pop();
  fetch("/api/gallery").then(r => r.json()).then(d => {
    const it = (d.items || []).find(i => i.filepath === filepath);
    document.getElementById("viewerPrompt").textContent = it ? it.prompt : "";
  });

  if (!canvas._bound) {
    canvas.onmousedown = (e) => {
      if (viewerState) {
        viewerState.dragging = true;
        viewerState.lastX = e.clientX;
        viewerState.lastY = e.clientY;
        canvas.style.cursor = "grabbing";
      }
    };
    canvas.onmousemove = (e) => {
      if (!viewerState?.dragging) return;
      viewerState.offsetX += e.clientX - viewerState.lastX;
      viewerState.offsetY += e.clientY - viewerState.lastY;
      viewerState.lastX = e.clientX;
      viewerState.lastY = e.clientY;
      renderViewer();
    };
    canvas.onmouseup = () => {
      if (viewerState) { viewerState.dragging = false; canvas.style.cursor = "grab"; }
    };
    canvas.onwheel = (e) => {
      if (!viewerState) return;
      e.preventDefault();
      const f = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      const r = canvas.getBoundingClientRect();
      const cx = e.clientX - r.left, cy = e.clientY - r.top;
      const ix = (cx - viewerState.offsetX) / viewerState.scale;
      const iy = (cy - viewerState.offsetY) / viewerState.scale;
      viewerState.scale = Math.max(.05, Math.min(10, viewerState.scale * f));
      viewerState.offsetX = cx - ix * viewerState.scale;
      viewerState.offsetY = cy - iy * viewerState.scale;
      renderViewer();
    };
    canvas._bound = true;
  }
}

function fitViewer() {
  if (!viewerState) return;
  const c = document.getElementById("viewerCanvas");
  c.width = c.clientWidth;
  c.height = c.clientHeight;
  const s = Math.min(c.width / viewerState.img.width, c.height / viewerState.img.height);
  viewerState.scale = s;
  viewerState.offsetX = (c.width - viewerState.img.width * s) / 2;
  viewerState.offsetY = (c.height - viewerState.img.height * s) / 2;
  renderViewer();
}

function renderViewer() {
  if (!viewerState) return;
  const c = document.getElementById("viewerCanvas");
  const ctx = c.getContext("2d");
  c.width = c.clientWidth;
  c.height = c.clientHeight;
  ctx.clearRect(0, 0, c.width, c.height);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(viewerState.img, viewerState.offsetX, viewerState.offsetY,
    viewerState.img.width * viewerState.scale, viewerState.img.height * viewerState.scale);
}

function closeViewer() {
  document.getElementById("viewerModal").classList.add("hidden");
  viewerState = null;
  viewerPath = null;
}

function navigateViewer(step) {
  if (!viewerPath) return;
  const p = allGalleryPaths;
  if (!p.length) return;
  let i = p.indexOf(viewerPath);
  if (i === -1) i = 0; else i = (i + step + p.length) % p.length;
  openViewer(p[i]); // fallback modal nav — stays in-modal
}

window.addEventListener("resize", () => { if (viewerState) fitViewer(); });

// ==========================================
// Toast
// ==========================================
let toastTimer = null;
function showToast(msg, kind = "info") {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.className = "toast " + kind;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), 2000);
}

// ==========================================
// Auto-save settings on change
// ==========================================
// 코드가 채울 때는 change 가 나지 않으므로, 여기 오는 건 사람이 직접 고른 값뿐이다.
// 아래 저장보다 먼저 등록해야 한다 — saveSettings 는 _qualityPick 을 읽어 바로 보낸다.
document.getElementById("resolutionSelect").addEventListener("change", e => {
  _panelWant.resolution = e.target.value;
  // Atlas mode: the ratio menu belongs to the resolution - fill it again (a ratio this one lacks moves).
  if (atlasMode()) { delete _routeWant.resolution; _reapplyPanel(); }
  toggleCustomWrap();              // "원본 크기" puts the ratio menu aside, any other tier brings it back
});
document.getElementById("aspectSelect").addEventListener("change", () => { delete _routeWant.aspect; });
document.getElementById("qualitySelect").addEventListener("change", e => {
  _qualityPick = e.target.value;
  delete _routeWant.quality;     // picked by hand: nothing to bring back any more (as ratio / format)
});
document.getElementById("complexitySelect").addEventListener("change", e => { _panelWant.complexity = e.target.value; });
["aspectSelect", "resolutionSelect", "countSelect", "qualitySelect", "complexitySelect", "namingSwitch",
 "namingPrefix", "namingDelimiter", "namingIndexPrefix", "namingPadding"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", () => saveSettings());
});

// Wire the Custom pixel inputs (ratio-lock, presets, ref-grab, live preview).
initCustomSize();

// ==========================================
// Close Save Prompt (called from pywebview launcher.py on window close)
// ==========================================
let _closeDialogOpen = false;
// Closing the app walks EVERY unsaved project one at a time (the user asked
// for exactly this: already-saved tabs pass through silently, unsaved ones get
// pointed out individually). Cancelling any one of them aborts the close.
async function showCloseDialog() {
  if (_closeDialogOpen) return;
  _closeDialogOpen = true;
  _beginTabOp();     // the walk switches tabs itself and reloads each one
  try {
    // A batch running in ANY tab dies with the process. Before tabs this could
    // not happen unnoticed — the one project you were looking at was the one
    // generating — so say it out loud now.
    let busy = [];
    try { busy = (await api("/api/projects/generating")).projects || []; } catch (e) {}
    if (busy.length) {
      const names = busy.map(p => p.name).join(", ");
      const go = await askConfirm(
        "생성 중인 프로젝트가 있습니다",
        `${names} 에서 아직 이미지를 만들고 있습니다.\n지금 종료하면 진행 중인 이미지는 사라집니다. 종료할까요?`,
        "종료", "취소");
      if (!go) { _closeDialogOpen = false; return; }
    }
    let pending = [];
    try { pending = (await api("/api/projects/unsaved")).projects || []; }
    catch (e) { forceClose(); return; }
    const cameFrom = activePid;
    for (const p of pending) {
      // Show the user what they are deciding about.
      if (p.pid !== activePid) {
        await api("/api/projects/switch", { method: "POST", body: { pid: p.pid } });
        activePid = p.pid;
        await reloadActiveProject();
        await refreshProjects();
      }
      const choice = await askSaveBeforeClose(p.name);
      if (choice === "cancel") { _closeDialogOpen = false; return; }
      if (choice === "save") {
        const ok = await saveActiveProjectQuiet();
        if (!ok) { _closeDialogOpen = false; return; }   // 저장 실패/취소 -> 종료 중단
      }
    }
    // The walk switched tabs to show each one, and the server remembers the
    // active tab in session.json — next launch opened on the last tab asked
    // about instead of the one the person was working in. Point it back (server
    // only; the window is about to close, no need to redraw).
    if (cameFrom && cameFrom !== activePid) {
      try { await api("/api/projects/switch", { method: "POST", body: { pid: cameFrom } }); } catch (e) {}
    }
    forceClose();
  } finally {
    _closeDialogOpen = false;
    _endTabOp();
  }
}

// Kept for the single-project legacy path (not reachable from the close flow
// anymore, but the modal and its buttons still exist in the DOM).
async function showLegacyCloseDialog() {
  if (_closeDialogOpen) return;
  let info;
  try { info = await api("/api/close-info"); }
  catch (e) { forceClose(); return; }

  if (!info.has_content) { forceClose(); return; }

  _closeDialogOpen = true;
  const modal = document.getElementById("closeModal");
  const cur = document.getElementById("closeCurrentProject");
  const saveAs = document.getElementById("closeSaveAsBtn");
  const saveBtn = document.getElementById("closeSaveBtn");
  const nameInput = document.getElementById("closeProjectName");

  if (info.current_project_name) {
    cur.style.display = "block";
    cur.textContent = `Current: ${info.current_project_name} (blank name = overwrite)`;
    saveAs.style.display = "inline-block";
    saveBtn.textContent = "Save";
  } else {
    cur.style.display = "none";
    saveAs.style.display = "none";
    saveBtn.textContent = "Save";
  }
  nameInput.value = "";
  document.getElementById("closeSavePath").textContent = `Save location: ${info.save_dir}`;
  modal.classList.remove("hidden");
  setTimeout(() => nameInput.focus(), 50);
}

function closeDialogCancel() {
  document.getElementById("closeModal").classList.add("hidden");
  _closeDialogOpen = false;
}

async function closeDialogDiscard() {
  document.getElementById("closeModal").classList.add("hidden");
  _closeDialogOpen = false;
  forceClose();
}

async function closeDialogSave() {
  const name = document.getElementById("closeProjectName").value.trim();
  document.getElementById("closeModal").classList.add("hidden");
  _closeDialogOpen = false;
  await saveSettings();
  const d = await api("/api/close-save", { method: "POST", body: { name } });
  if (!d.ok) {
    showToast(d.error || "Save failed", "error");
    setTimeout(() => showCloseDialog(), 300);
    return;
  }
  forceClose();
}

async function closeDialogSaveAs() {
  document.getElementById("closeModal").classList.add("hidden");
  _closeDialogOpen = false;
  await saveSettings();
  const d = await api("/api/save-project-as", { method: "POST" });
  if (!d.ok) {
    setTimeout(() => showCloseDialog(), 200);
    return;
  }
  forceClose();
}

function forceClose() {
  try {
    if (window.pywebview && window.pywebview.api && window.pywebview.api.force_close) {
      window.pywebview.api.force_close();
    } else {
      // Fallback: browser mode, just leave
      window.close();
    }
  } catch (e) {
    console.error(e);
  }
}
