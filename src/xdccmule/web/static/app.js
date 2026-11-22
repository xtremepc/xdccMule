// xdccMule web: access, pages, WebSocket and status bar.
import { $, h, setText, isNarrow, isTouch } from "./dom.js";
import { api, get, post, setUnauthorizedHandler, ApiError } from "./api.js";
import * as search from "./search.js";
import * as downloads from "./downloads.js";
import * as pages from "./pages.js";

const PAGES = ["novita", "cerca", "download", "archivio", "registro", "impostazioni"];
const TITLES = { novita: "Novità", cerca: "Cerca", download: "Download", archivio: "Archivio",
  registro: "Registro", impostazioni: "Impostazioni" };
const MORE = new Set(["archivio", "registro", "impostazioni"]);

// shared state, filled by every `hello`
const S = {
  settings: null, status: null, folders: [], lists: 0, verifying: false,
  auth: { require_password: true, password_set: false, app: false },
  page: "cerca", connected: false,
};

// ---------------------------------------------------------------------- toasts, dialogs
function toast(text, kind = "") {
  const box = $("toasts");
  const el = h("div", { class: `toast ${kind}`, role: kind === "error" ? "alert" : "status" }, text);
  box.append(el);
  while (box.children.length > 4) box.firstChild.remove();
  setTimeout(() => el.classList.add("out"), kind === "error" ? 6000 : 4000);
  setTimeout(() => el.remove(), kind === "error" ? 6600 : 4600);
}

// ---------------------------------------------------------------------- overlays and Back
// Sheets and dialogs own one history entry: the phone's Back button closes them instead of
// leaving the page. Closing one by hand gives the entry back (after a moment, so a dialog
// that opens right after another one reuses it).
const overlays = [];               // close functions, the top one last
let ignorePops = 0;
let backTimer = 0;

function overlayOpened(close) {
  overlays.push(close);
  clearTimeout(backTimer);
  if (!(history.state && history.state.xmOverlay)) history.pushState({ xmOverlay: true }, "");
  return () => {
    const i = overlays.indexOf(close);
    if (i < 0) return;
    overlays.splice(i, 1);
    if (overlays.length) return;
    clearTimeout(backTimer);
    backTimer = setTimeout(() => {
      if (!overlays.length && history.state && history.state.xmOverlay) {
        ignorePops += 1;
        history.back();
      }
    }, 80);
  };
}

window.addEventListener("popstate", () => {
  if (ignorePops) {
    ignorePops -= 1;
    return;
  }
  const close = overlays.pop();
  if (!close) return;
  close();
  if (overlays.length) history.pushState({ xmOverlay: true }, "");
});

/**
 * Modal dialog, a new <dialog> element for each call (a late `close` event of the previous
 * one can never close the next). `buttons`: [{label, kind, value, action}]; an action
 * returning false keeps the dialog open (e.g. after showing an error inside it).
 * Resolves with the value of the button, null when dismissed.
 */
function dialog({ title, body = [], buttons = [{ label: "OK", kind: "primary", value: true }] }) {
  const dlg = h("dialog", { class: "dialog" });
  document.body.append(dlg);
  return new Promise((resolve) => {
    let settled = false;
    let release = null;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      if (dlg.open) dlg.close();
      dlg.remove();
      if (release) release();
      resolve(value);
    };
    const error = h("p", { class: "form-error", role: "alert" });
    const row = h("div", { class: "dialog-buttons" });
    const form = h("form", { class: "dialog-form", method: "dialog", novalidate: true },
      h("h2", { text: title }), h("div", { class: "dialog-body" }, body), error, row);
    const isPrimary = (b) => !!b.kind && b.kind.startsWith("primary");
    for (const b of buttons) {
      const btn = h("button", { class: `btn ${b.kind || ""}`, type: isPrimary(b) ? "submit" : "button" }, b.label);
      const run = async (ev) => {
        if (ev) ev.preventDefault();
        if (settled) return;
        if (b.action) {
          setText(error, "");
          btn.disabled = true;
          let res;
          try {
            res = await b.action({ error: (m) => setText(error, m) });
          } catch (e) {
            res = false;
            setText(error, e instanceof ApiError ? e.message : String(e));
          }
          btn.disabled = false;
          if (res === false) return;
        }
        finish(b.value);
      };
      // the submit button runs on submit only (a click on it also submits the form)
      if (isPrimary(b)) form.addEventListener("submit", run);
      else btn.addEventListener("click", run);
      row.append(btn);
    }
    if (!buttons.some(isPrimary)) form.addEventListener("submit", (e) => e.preventDefault());
    dlg.append(form);
    dlg.addEventListener("close", () => finish(null));
    dlg.showModal();
    release = overlayOpened(() => finish(null));
    const first = dlg.querySelector("input, select, textarea");
    if (first) first.focus();
  });
}

function confirmDialog(title, text, okLabel, danger = false) {
  return dialog({ title, body: [h("p", { text })], buttons: [
    { label: "Annulla", value: false },
    { label: okLabel, kind: danger ? "primary danger" : "primary", value: true },
  ] });
}

// ---------------------------------------------------------------------- pages
function showPage(name, { push = true } = {}) {
  if (name === "altro") {
    openMore();
    return;
  }
  if (!PAGES.includes(name)) name = "cerca";
  closeMore();
  S.page = name;
  for (const sec of document.querySelectorAll(".page")) sec.hidden = sec.dataset.page !== name;
  for (const b of document.querySelectorAll(".tool")) b.classList.toggle("active", b.dataset.page === name);
  for (const b of document.querySelectorAll("#tabbar button")) {
    const on = b.dataset.page === name || (b.dataset.page === "altro" && MORE.has(name));
    b.classList.toggle("active", on);
    if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
  }
  setText($("mobile-title"), TITLES[name]);
  document.title = `${TITLES[name]} · xdccMule`;
  if (push && location.hash.slice(1).split("/")[0] !== name) history.replaceState(null, "", `#${name}`);
  if (name === "cerca") search.onShow();
  if (name === "download") downloads.onShow();
  pages.onShow(name);
}

let moreRelease = null;
function openMore() {
  if (!$("more-sheet").hidden) return;
  $("more-sheet").hidden = false;
  $("more-backdrop").hidden = false;
  requestAnimationFrame(() => $("more-sheet").classList.add("open"));
  moreRelease = overlayOpened(closeMore);
}

function closeMore() {
  $("more-sheet").classList.remove("open");
  $("more-sheet").hidden = true;
  $("more-backdrop").hidden = true;
  const release = moreRelease;
  moreRelease = null;
  if (release) release();
}

function routeFromHash() {
  const [page, arg] = location.hash.slice(1).split("/");
  showPage(PAGES.includes(page) ? page : S.page, { push: false });
  if (page === "download" && arg) {
    let id = null;
    try {
      id = decodeURIComponent(arg);
    } catch (e) {
      id = null;                      // a broken address must not stop the page
    }
    if (id) downloads.select(id);
  }
  if (page === "impostazioni" && arg) pages.settingsTab(arg);
}

// ---------------------------------------------------------------------- status bar
function renderStatus() {
  const st = S.status;
  if (!st) return;
  setText($("statusbar"), st.text);
  const badge = $("tab-badge");
  badge.hidden = !st.active;
  setText(badge, st.active ? String(st.active) : "");
}

// ---------------------------------------------------------------------- completion
let audio = null;
function unlockAudio() {
  // browsers allow sound only after a gesture: prepare it on the first touch or click
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === "suspended") audio.resume();
  } catch (e) {
    audio = null;
  }
}

function beep() {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === "suspended") audio.resume();
    const osc = audio.createOscillator();
    const gain = audio.createGain();
    osc.frequency.value = 880;
    gain.gain.setValueAtTime(0.15, audio.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, audio.currentTime + 0.35);
    osc.connect(gain).connect(audio.destination);
    osc.start();
    osc.stop(audio.currentTime + 0.35);
  } catch (e) {
    /* no audio: the notice is enough */
  }
}

function onItemDone(item) {
  const s = S.settings || {};
  if (s.notify_done !== false) toast(`Download completato: ${item.pack.filename}`, "done");
  if (s.sound_done) beep();
}

// ---------------------------------------------------------------------- WebSocket
let ws = null;
let retry = 0;
let retryTimer = null;
let pingTimer = null;
let lastPong = 0;
let wsWanted = false;

function connect() {
  wsWanted = true;
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  clearTimeout(retryTimer);
  const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
  const sock = new WebSocket(url);
  ws = sock;
  sock.addEventListener("open", () => {
    retry = 0;
    lastPong = Date.now();
    clearInterval(pingTimer);
    pingTimer = setInterval(() => {
      if (sock.readyState !== WebSocket.OPEN) return;
      if (Date.now() - lastPong > 60000) {
        sock.close();               // no answer for a minute: start over
        return;
      }
      sock.send("ping");
    }, 20000);
  });
  sock.addEventListener("message", (ev) => {
    lastPong = Date.now();
    let msg;
    try {
      msg = JSON.parse(ev.data);
    } catch (e) {
      return;
    }
    try {
      dispatch(msg);
    } catch (e) {
      console.error("messaggio non gestito", msg && msg.type, e);
    }
  });
  sock.addEventListener("close", (ev) => {
    clearInterval(pingTimer);
    if (ws !== sock) return;
    ws = null;
    S.connected = false;
    if (!wsWanted) return;
    if (ev.code === 4401) {           // session ended (password changed elsewhere)
      checkAuth();
      return;
    }
    $("banner").hidden = false;
    const delay = Math.min(10000, 1000 * 2 ** retry);
    retry += 1;
    retryTimer = setTimeout(async () => {
      try {
        const st = await get("/api/auth/state");
        if (st.require_password && !st.authenticated) {
          checkAuth();
          return;
        }
      } catch (e) {
        /* server still down: try the socket anyway */
      }
      connect();
    }, delay);
  });
}

function disconnect() {
  wsWanted = false;
  clearTimeout(retryTimer);
  clearInterval(pingTimer);
  if (ws) {
    const s = ws;
    ws = null;
    s.close();
  }
}

function dispatch(msg) {
  switch (msg.type) {
    case "hello":
      S.connected = true;
      $("banner").hidden = true;
      S.settings = msg.settings;
      S.status = msg.status;
      S.folders = msg.folders || [];
      S.lists = msg.lists;
      S.verifying = !!msg.verifying;
      S.auth = msg.auth || S.auth;
      renderStatus();
      search.onHello(msg);
      downloads.onHello(msg);
      pages.onHello(msg);
      break;
    case "tick":
      S.status = msg.status;
      renderStatus();
      break;
    case "item_done":
      downloads.onItem(msg.item);
      onItemDone(msg.item);
      break;
    case "item_changed":
      downloads.onItem(msg.item);
      break;
    case "item_removed":
      downloads.onRemoved(msg.id);
      break;
    case "settings_changed":
      S.settings = msg.settings;
      if (!S.auth.app) {                 // in the app the key stays the only way in
        S.auth = { require_password: msg.settings.web_require_password,
          password_set: msg.settings.web_password_set, app: false };
      }
      S.folders = [msg.settings.download_dir];
      search.onSettings();
      pages.onSettings();
      break;
    case "archive_changed":
      S.lists = msg.count;
      pages.onEvent(msg);
      break;
    case "lists_verified":
      S.verifying = false;
      pages.onEvent(msg);
      break;
    case "verify_progress":
      S.verifying = true;
      pages.onEvent(msg);
      break;
    case "verify_failed":
      S.verifying = false;
      pages.onEvent(msg);
      break;
    case "pong":
      break;
    default:
      if (search.EVENTS.has(msg.type)) search.onEvent(msg);
      else pages.onEvent(msg);
  }
}

// ---------------------------------------------------------------------- access
function showAuth(mode) {
  disconnect();
  $("app").hidden = true;
  $("auth").hidden = false;
  $("auth-loading").hidden = true;
  $("login-form").hidden = mode !== "login";
  $("setup-form").hidden = mode !== "setup";
  const first = mode === "login" ? $("login-password") : $("setup-code");
  setTimeout(() => first.focus(), 0);
}

function showApp() {
  $("auth").hidden = true;
  $("app").hidden = false;
  routeFromHash();
  connect();
}

async function checkAuth() {
  let st;
  try {
    st = await get("/api/auth/state");
  } catch (e) {
    $("auth").hidden = false;
    $("app").hidden = true;
    setText($("auth-loading"), `${e.message} Nuovo tentativo fra poco…`);
    $("auth-loading").hidden = false;
    setTimeout(checkAuth, 3000);
    return;
  }
  if (st.setup_needed) showAuth("setup");
  else if (st.require_password && !st.authenticated) showAuth("login");
  else showApp();
}

function bindAuth() {
  $("login-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = ev.submitter || $("login-form").querySelector("button");
    btn.disabled = true;
    setText($("login-error"), "");
    try {
      await post("/api/auth/login", { password: $("login-password").value });
      $("login-password").value = "";
      showApp();
    } catch (e) {
      setText($("login-error"), e.message);
    } finally {
      btn.disabled = false;
    }
  });
  $("setup-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const pw = $("setup-password").value;
    if (pw !== $("setup-password2").value) {
      setText($("setup-error"), "Le due password non coincidono.");
      return;
    }
    const btn = $("setup-form").querySelector("button");
    btn.disabled = true;
    setText($("setup-error"), "");
    try {
      await post("/api/auth/setup", { password: pw, code: $("setup-code").value.trim() });
      for (const id of ["setup-password", "setup-password2", "setup-code"]) $(id).value = "";
      showApp();
    } catch (e) {
      setText($("setup-error"), e.message);
    } finally {
      btn.disabled = false;
    }
  });
}

async function logout() {
  try {
    await post("/api/auth/logout");
  } catch (e) {
    /* the cookie is gone anyway on the next check */
  }
  showAuth("login");
}

// ---------------------------------------------------------------------- start
const ctx = { S, toast, dialog, confirmDialog, showPage, logout, api, isNarrow, isTouch, overlayOpened };

function bindNav() {
  for (const b of document.querySelectorAll(".tool, #tabbar button, #more-sheet button")) {
    b.addEventListener("click", () => showPage(b.dataset.page));
  }
  $("more-backdrop").addEventListener("click", closeMore);
  window.addEventListener("hashchange", routeFromHash);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeMore();
      downloads.closeSheet();
    }
  });
  // phones suspend pages in the background: reconnect as soon as it is visible again
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || !wsWanted) return;
    if (!ws) {
      retry = 0;
      connect();
      return;
    }
    if (ws.readyState !== WebSocket.OPEN) return;
    // a phone may wake up with a socket that looks open but is dead: ask, and start over
    // when nothing comes back within 5 s
    const sock = ws;
    const asked = Date.now();
    try {
      sock.send("ping");
    } catch (e) {
      /* closing anyway below */
    }
    setTimeout(() => {
      if (ws === sock && lastPong < asked) {
        retry = 0;
        sock.close();
      }
    }, 5000);
  });
  document.addEventListener("pointerdown", unlockAudio, { once: true, capture: true });
}

function start() {
  setUnauthorizedHandler((data) => showAuth(data.setup ? "setup" : "login"));
  bindAuth();
  bindNav();
  search.init(ctx);
  downloads.init(ctx);
  pages.init(ctx);
  checkAuth();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();
