// Novità, Archivio, Registro and Impostazioni.
import { $, h, clear, setText, kindIcon, fileKind, linkOrText } from "./dom.js";
import { get, post, put, api } from "./api.js";
import { startSearch } from "./search.js";

let ctx = null;

// ====================================================================== Novità
const LOADING = "Caricamento novità…";
const news = { data: null, error: null, loading: true, updated: "", cat: null, title: -1 };

function nowHM() {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function titleKind(title) {
  const words = title.trim().split(/\s+/);
  return words.length ? fileKind("x." + words[words.length - 1]) : "other";
}

function searchNews(item) {
  ctx.showPage("cerca");
  startSearch(item.query);
}

function renderNews() {
  $("news-refresh").disabled = news.loading;
  setText($("news-status"), news.loading ? LOADING : (news.updated || (news.error ? "Premi Aggiorna per riprovare" : "")));
  $("news-error").hidden = !news.error;
  setText($("news-error"), news.error ? `Novità non disponibili: ${news.error}` : "");
  const cats = (news.data && news.data.categories) || [];
  if (!cats.some((c) => c.name === news.cat)) {
    news.cat = cats.length ? cats[0].name : null;
    news.title = -1;
  }
  const catBox = clear($("news-cats"));
  for (const c of cats) {
    const on = c.name === news.cat;
    catBox.append(h("button", { class: on ? "item active" : "item", type: "button", role: "option",
      "aria-selected": on ? "true" : "false",
      onclick: () => {
        news.cat = c.name;
        news.title = -1;
        renderNews();
      } }, `${c.name} (${c.items.length})`));
  }
  const cat = cats.find((c) => c.name === news.cat);
  const box = clear($("news-titles"));
  (cat ? cat.items : []).forEach((it, i) => {
    const on = i === news.title;
    box.append(h("button", { class: on ? "item active" : "item", type: "button", role: "option",
      "aria-selected": on ? "true" : "false", title: it.query,
      onclick: () => {
        if (ctx.isTouch()) {
          searchNews(it);
          return;
        }
        news.title = i;
        renderNews();
      },
      ondblclick: () => searchNews(it),
      onkeydown: (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          searchNews(it);
        }
      } }, kindIcon(titleKind(it.title), 20), h("span", { class: "label" }, it.title)));
  });
  if (!cats.length && !news.loading && !news.error) {
    box.append(h("p", { class: "empty-inline", text: "Nessuna novità." }));
  }
  $("news-search").disabled = !(cat && cat.items[news.title]);
}

function newsHello(msg) {
  news.data = msg.news;
  news.error = msg.news_error;
  news.loading = !msg.news && !msg.news_error;
  if (msg.news && !news.updated) news.updated = `Aggiornate alle ${nowHM()}`;
  renderNews();
}

function newsEvent(msg) {
  if (msg.type === "news_ready") {
    news.data = msg.news;
    news.error = null;
    news.loading = false;
    news.updated = `Aggiornate alle ${nowHM()}`;
    renderNews();
  } else if (msg.type === "news_failed") {
    news.error = msg.reason;
    news.loading = false;
    renderNews();
  }
}

function initNews() {
  $("news-refresh").addEventListener("click", async () => {
    news.loading = true;
    renderNews();
    try {
      await post("/api/news/refresh");
    } catch (e) {
      news.loading = false;
      renderNews();
      ctx.toast(e.message, "error");
    }
  });
  $("news-search").addEventListener("click", () => {
    const cat = news.data && news.data.categories.find((c) => c.name === news.cat);
    const it = cat && cat.items[news.title];
    if (it) searchNews(it);
  });
  renderNews();
}

// ====================================================================== Archivio
const arc = { networks: null, count: 0, sel: null, expanded: new Set(), seen: new Set(),
  loading: false, verifying: false };

function arcStatus(text, kind = "") {
  setText($("arc-status"), text);
  $("arc-status").className = `status-line ${kind}`;
}

async function loadArchive() {
  if (arc.loading) return;
  arc.loading = true;
  try {
    const r = await get("/api/archive");
    setArchive(r);
  } catch (e) {
    arcStatus(e.message, "error");
  } finally {
    arc.loading = false;
  }
}

function setArchive(r) {
  arc.networks = r.networks;
  arc.count = r.count;
  for (const n of r.networks) {
    if (!arc.seen.has(n.name)) {
      arc.seen.add(n.name);
      arc.expanded.add(n.name);
    }
  }
  if (arc.sel) {
    const n = arc.networks[arc.sel[0]];
    if (!n || (arc.sel[1] !== null && !n.channels[arc.sel[1]])) arc.sel = null;
  }
  renderArchive();
}

const plain = (o) => JSON.parse(JSON.stringify(o));

async function saveNetworks(networks) {
  const r = await put("/api/archive", { networks });
  setArchive(r);
  return r;
}

function renderArchive() {
  const tree = clear($("arc-tree"));
  const nets = arc.networks || [];
  if (!arc.networks) tree.append(h("p", { class: "empty-inline", text: "Caricamento dell'archivio…" }));
  else if (!nets.length) tree.append(h("p", { class: "empty-inline", text: "Nessuna rete: aggiungine una o importa un DataBase.db." }));
  nets.forEach((n, ni) => {
    const open = arc.expanded.has(n.name);
    const selNet = arc.sel && arc.sel[0] === ni && arc.sel[1] === null;
    const enabled = n.channels.filter((c) => c.enabled).length;
    const head = h("div", { class: selNet ? "arc-net selected" : "arc-net", role: "treeitem",
      "aria-expanded": open ? "true" : "false", "aria-selected": selNet ? "true" : "false",
      onclick: () => { arc.sel = [ni, null]; renderArchive(); } },
    h("button", { class: "expander", type: "button", "aria-label": open ? "Chiudi" : "Apri",
      onclick: (e) => {
        e.stopPropagation();
        if (open) arc.expanded.delete(n.name); else arc.expanded.add(n.name);
        renderArchive();
      } }, open ? "▾" : "▸"),
    h("strong", { class: "net-name", text: n.name }),
    h("span", { class: "net-server", text: `${n.server}:${n.port}${n.ssl ? " (SSL)" : ""}` }),
    n.site ? linkOrText(n.site, "net-site") : null,
    h("span", { class: "muted net-count", text: `${enabled}/${n.channels.length} canali attivi` }));
    tree.append(head);
    if (!open) return;
    n.channels.forEach((c, ci) => {
      const on = arc.sel && arc.sel[0] === ni && arc.sel[1] === ci;
      const box = h("input", { type: "checkbox", checked: c.enabled, disabled: arc.verifying,
        "aria-label": `Usa ${c.name} nelle ricerche`,
        onclick: (e) => e.stopPropagation(),
        onchange: (e) => toggleChannel(ni, ci, e.target) });
      const checkCls = c.last_ok === true ? "ok" : c.last_ok === false && c.last_check ? "bad" : "muted";
      tree.append(h("div", { class: on ? "arc-ch selected" : "arc-ch", role: "treeitem",
        "aria-selected": on ? "true" : "false",
        onclick: () => { arc.sel = [ni, ci]; renderArchive(); },
        ondblclick: () => { arc.sel = [ni, ci]; editSelected(); } },
      h("label", { class: "ch-name" }, box, h("span", { text: c.name })),
      linkOrText(c.list_url, "ch-url"),
      h("span", { class: "ch-cat", dataset: { label: "Categoria" }, text: c.category }),
      h("span", { class: "ch-res", text: c.restricted ? "Sì" : "" }),
      h("span", { class: `ch-check ${checkCls}`, dataset: { label: "Ultima verifica" }, text: c.check_text })));
    });
  });
  setText($("arc-count"), arc.networks ? `${arc.count} liste attive` : "");
  const busy = arc.verifying;
  for (const id of ["arc-add-net", "arc-import", "arc-disable"]) $(id).disabled = busy;
  $("arc-add-ch").disabled = busy;
  $("arc-edit").disabled = busy || !arc.sel;
  $("arc-remove").disabled = busy || !arc.sel;
  $("arc-verify").disabled = busy;
}

async function toggleChannel(ni, ci, input) {
  const nets = plain(arc.networks);
  nets[ni].channels[ci].enabled = input.checked;
  try {
    await saveNetworks(nets);
  } catch (e) {
    input.checked = !input.checked;
    arcStatus(e.message, "error");
  }
}

function field(label, input) {
  return h("label", { class: "field" }, h("span", { text: label }), input);
}

function check(label, input) {
  return h("label", { class: "check" }, input, h("span", { text: label }));
}

async function networkForm(orig, ni) {
  const name = h("input", { type: "text", value: orig ? orig.name : "", spellcheck: "false" });
  const server = h("input", { type: "text", value: orig ? orig.server : "", spellcheck: "false", autocapitalize: "off" });
  const port = h("input", { type: "number", min: "1", max: "65535", value: String(orig ? orig.port : 6667), inputmode: "numeric" });
  const ssl = h("input", { type: "checkbox", checked: orig ? orig.ssl : false });
  const pass = h("input", { type: "password", value: orig ? orig.nickserv_password : "", autocomplete: "off" });
  await ctx.dialog({ title: "Rete", body: [field("Nome", name), field("Server", server), field("Porta", port),
    check("Connessione SSL", ssl), field("Password NickServ", pass)], buttons: [
    { label: "Annulla", value: false },
    { label: "OK", kind: "primary", value: true, action: async () => {
      const nets = plain(arc.networks);
      const p = Number(port.value);
      const net = { ...(orig ? plain(orig) : { site: "", channels: [] }), name: name.value, server: server.value,
        port: Number.isInteger(p) ? p : 0, ssl: ssl.checked, nickserv_password: pass.value };
      if (ni === undefined) nets.push(net); else nets[ni] = net;
      await saveNetworks(nets);
      if (ni === undefined) arc.sel = [nets.length - 1, null];
      renderArchive();
      return true;
    } }] });
}

async function channelForm(ni, orig, ci) {
  const name = h("input", { type: "text", value: orig ? orig.name : "#", spellcheck: "false", autocapitalize: "off" });
  const url = h("input", { type: "url", value: orig ? orig.list_url : "", spellcheck: "false", autocapitalize: "off" });
  const cat = h("input", { type: "text", value: orig ? orig.category : "" });
  const res = h("input", { type: "checkbox", checked: orig ? orig.restricted : false });
  await ctx.dialog({ title: "Canale", body: [field("Nome", name), field("Lista web", url),
    field("Categoria", cat), check("Riservato", res)], buttons: [
    { label: "Annulla", value: false },
    { label: "OK", kind: "primary", value: true, action: async () => {
      const nets = plain(arc.networks);
      const ch = { ...(orig ? plain(orig) : { enabled: true, last_check: null, last_ok: null }),
        name: name.value, list_url: url.value, category: cat.value, restricted: res.checked };
      delete ch.check_text;
      if (ci === undefined) nets[ni].channels.push(ch); else nets[ni].channels[ci] = ch;
      arc.expanded.add(nets[ni].name);
      await saveNetworks(nets);
      return true;
    } }] });
}

function editSelected() {
  if (!arc.sel || arc.verifying) return;
  const [ni, ci] = arc.sel;
  const n = arc.networks[ni];
  if (ci === null) networkForm(n, ni);
  else channelForm(ni, n.channels[ci], ci);
}

async function removeSelected() {
  if (!arc.sel) return;
  const [ni, ci] = arc.sel;
  const nets = plain(arc.networks);
  if (ci === null) {
    const n = nets[ni];
    const ok = await ctx.confirmDialog("Rimuovere la rete?", n.channels.length
      ? `«${n.name}» viene tolta dall'archivio con i suoi ${n.channels.length} canali.`
      : `«${n.name}» viene tolta dall'archivio.`, "Rimuovi", true);
    if (!ok) return;
    nets.splice(ni, 1);
  } else {
    const c = nets[ni].channels[ci];
    const ok = await ctx.confirmDialog("Rimuovere il canale?",
      `«${c.name}» di ${nets[ni].name} viene tolto dall'archivio.`, "Rimuovi", true);
    if (!ok) return;
    nets[ni].channels.splice(ci, 1);
  }
  arc.sel = null;
  try {
    await saveNetworks(nets);
  } catch (e) {
    arcStatus(e.message, "error");
  }
}

function setVerifying(on, done = 0, total = 0) {
  arc.verifying = on;
  $("arc-progress").hidden = !on;
  $("arc-progress-fill").style.width = total ? `${(done * 100 / total).toFixed(1)}%` : "0%";
  renderArchive();
}

function archiveEvent(msg) {
  if (msg.type === "archive_changed") setArchive(msg);
  else if (msg.type === "verify_progress") {
    if (!arc.verifying) setVerifying(true, msg.done, msg.total);
    else $("arc-progress-fill").style.width = msg.total ? `${(msg.done * 100 / msg.total).toFixed(1)}%` : "0%";
    arcStatus(`Verificate ${msg.done} di ${msg.total}`);
  } else if (msg.type === "lists_verified") {
    setVerifying(false);
    arcStatus(`Verificate ${msg.total} di ${msg.total}: ${msg.total - msg.ok} non rispondono`);
  } else if (msg.type === "verify_failed") {
    setVerifying(false);
    arcStatus(`Verifica delle liste non riuscita: ${msg.reason}`, "error");
  }
}

function initArchive() {
  $("arc-add-net").addEventListener("click", () => networkForm(null));
  $("arc-add-ch").addEventListener("click", () => {
    if (!arc.sel) {
      arcStatus("Seleziona prima una rete.");
      return;
    }
    channelForm(arc.sel[0]);
  });
  $("arc-edit").addEventListener("click", editSelected);
  $("arc-remove").addEventListener("click", removeSelected);
  $("arc-import").addEventListener("click", () => $("arc-file").click());
  $("arc-file").addEventListener("change", async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const form = new FormData();
    form.append("file", file, file.name);
    arcStatus("Importazione in corso…");
    try {
      const r = await api("POST", "/api/archive/import", undefined, { form });
      setArchive(r);
      arcStatus(r.message);
    } catch (err) {
      arcStatus(err.message, "error");
    }
  });
  $("arc-verify").addEventListener("click", async () => {
    try {
      await post("/api/archive/verify");
      setVerifying(true);
      arcStatus("Verifica delle liste in corso…");
    } catch (e) {
      arcStatus(e.message, "error");
    }
  });
  $("arc-disable").addEventListener("click", async () => {
    try {
      const r = await post("/api/archive/disable-failing");
      setArchive(r);
      arcStatus(r.message);
    } catch (e) {
      arcStatus(e.message, "error");
    }
  });
  renderArchive();
}

// ====================================================================== Registro
const MAX_LINES = 5000;

function logLine(text) {
  const box = $("log");
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
  box.append(h("div", { class: "log-line", text }));
  while (box.childElementCount > MAX_LINES) box.firstElementChild.remove();
  if (atEnd) box.scrollTop = box.scrollHeight;
}

function timeStamp() {
  const d = new Date();
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":");
}

async function copyLog() {
  const text = [...$("log").children].map((el) => el.textContent).join("\n");
  try {
    await navigator.clipboard.writeText(text);
    ctx.toast("Registro copiato");
    return;
  } catch (e) {
    /* not a secure context (plain http at home): fall back to a selection */
  }
  const ta = h("textarea", { class: "offscreen", readonly: "true" });
  ta.value = text;
  document.body.append(ta);
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch (e) {
    ok = false;
  }
  ta.remove();
  ctx.toast(ok ? "Registro copiato" : "Copia non riuscita: seleziona il testo a mano.", ok ? "" : "error");
}

function initLog() {
  $("log-copy").addEventListener("click", copyLog);
  $("log-clear").addEventListener("click", () => clear($("log")));
}

// ====================================================================== Impostazioni
const COLUMNS = ["File", "Dimensione", "Fonti", "Bot", "Pacchetto", "Canale", "Rete", "Categoria"];
const NUMBERS = ["max_parallel", "speed_limit_kbps", "max_sources", "search_timeout", "offer_timeout"];
const TEXTS = ["download_dir", "nick", "news_url"];
const BOOLS = ["ask_each_time", "autostart_queue", "auto_retry", "multi_source", "notify_done",
  "sound_done", "category_subfolders"];
let dirty = false;
let stab = "download";

const form = () => $("settings-form");
const input = (name) => form().elements.namedItem(name);

export function settingsTab(name) {
  if (!document.querySelector(`#settings-tabs [data-tab="${CSS.escape(name)}"]`)) return;
  stab = name;
  for (const b of document.querySelectorAll("#settings-tabs .tab")) {
    const on = b.dataset.tab === stab;
    b.classList.toggle("active", on);
    b.setAttribute("aria-selected", on ? "true" : "false");
  }
  for (const p of document.querySelectorAll(".stab")) p.hidden = p.dataset.tab !== stab;
  $("settings-buttons").hidden = stab === "accesso";
  $("settings-error").hidden = stab === "accesso";
}

function loadSettings(force = false) {
  const s = ctx.S.settings;
  if (!s) return;
  if (!dirty || force) {
    for (const k of TEXTS) input(k).value = s[k] ?? "";
    for (const k of NUMBERS) input(k).value = String(s[k]);
    for (const k of BOOLS) input(k).checked = !!s[k];
    const boxes = clear($("columns-boxes"));
    for (const name of COLUMNS) {
      boxes.append(check(name, h("input", { type: "checkbox", dataset: { col: name },
        checked: name === "File" || !(s.hidden_columns || []).includes(name), disabled: name === "File",
        onchange: () => { dirty = true; } })));
    }
    input("max_sources").disabled = !s.multi_source;
    dirty = false;
    setText($("settings-error"), "");
  }
  renderAccess();
}

function changes() {
  const s = ctx.S.settings;
  const out = {};
  for (const k of TEXTS) if (input(k).value !== (s[k] ?? "")) out[k] = input(k).value;
  for (const k of NUMBERS) {
    const raw = input(k).value.trim();
    const n = Number(raw);
    const v = raw !== "" && Number.isFinite(n) ? n : raw;
    if (v !== s[k]) out[k] = v;
  }
  for (const k of BOOLS) if (input(k).checked !== !!s[k]) out[k] = input(k).checked;
  const hidden = [...document.querySelectorAll("#columns-boxes input")]
    .filter((b) => b.dataset.col !== "File" && !b.checked).map((b) => b.dataset.col);
  const before = (s.hidden_columns || []).filter((c) => c !== "File");
  if (hidden.join("\u0000") !== before.join("\u0000")) out.hidden_columns = hidden;
  return out;
}

async function saveSettings() {
  const ch = changes();
  setText($("settings-error"), "");
  if (!Object.keys(ch).length) {
    dirty = false;
    ctx.toast("Nessuna modifica da salvare");
    return;
  }
  const btn = $("settings-save");
  btn.disabled = true;
  try {
    const s = await put("/api/settings", ch);
    ctx.S.settings = s;
    dirty = false;
    loadSettings(true);
    ctx.toast("Impostazioni salvate");
  } catch (e) {
    setText($("settings-error"), e.message);
    const m = e.message.toLowerCase();
    if (/nick|novità|timeout ricerca|attesa del bot/.test(m)) settingsTab("rete");
    else if (/cartella|download contemporanei|limite|fonti per/.test(m)) settingsTab("download");
  } finally {
    btn.disabled = false;
  }
}

function renderAccess() {
  const s = ctx.S.settings;
  if (!s) return;
  $("require-password").checked = !!s.web_require_password;
  $("nopass-warning").hidden = !!s.web_require_password;
  $("pw-current-field").hidden = !s.web_password_set;
  $("logout").hidden = !(s.web_require_password && s.web_password_set);
}

async function disablePassword() {
  const pass = h("input", { type: "password", autocomplete: "current-password" });
  await ctx.dialog({ title: "Disattivare la password?", body: [
    h("p", { class: "warning", text: "Senza password chiunque sia collegato alla rete di casa ha il pieno controllo di xdccMule: può avviare e cancellare download, cambiare l'archivio e le impostazioni. Può anche leggere le password NickServ salvate nell'archivio." }),
    field("Password attuale", pass)], buttons: [
    { label: "Annulla", value: false },
    { label: "Disattiva", kind: "primary danger", value: true, action: async () => {
      ctx.S.settings = await put("/api/settings", { web_require_password: false, current_password: pass.value });
      ctx.toast("Password disattivata");
      return true;
    } }] });
  renderAccess();
}

async function enablePassword() {
  const s = ctx.S.settings;
  if (s.web_password_set) {
    try {
      ctx.S.settings = await put("/api/settings", { web_require_password: true });
      ctx.toast("Password attivata");
    } catch (e) {
      ctx.toast(e.message, "error");
    }
    renderAccess();
    return;
  }
  const p1 = h("input", { type: "password", autocomplete: "new-password" });
  const p2 = h("input", { type: "password", autocomplete: "new-password" });
  await ctx.dialog({ title: "Crea una password", body: [
    h("p", { class: "muted", text: "Servirà per entrare da ogni dispositivo." }),
    field("Password (almeno 6 caratteri)", p1), field("Ripeti la password", p2)], buttons: [
    { label: "Annulla", value: false },
    { label: "Attiva", kind: "primary", value: true, action: async ({ error }) => {
      if (p1.value !== p2.value) {
        error("Le due password non coincidono.");
        return false;
      }
      await post("/api/settings/password", { new: p1.value });
      ctx.S.settings = await put("/api/settings", { web_require_password: true });
      ctx.toast("Password attivata");
      return true;
    } }] });
  renderAccess();
}

async function changePassword() {
  const s = ctx.S.settings;
  const cur = $("pw-current").value;
  const n1 = $("pw-new").value;
  setText($("pw-error"), "");
  if (n1 !== $("pw-new2").value) {
    setText($("pw-error"), "Le due password non coincidono.");
    return;
  }
  const body = { new: n1 };
  if (s.web_password_set) body.current = cur;
  $("pw-save").disabled = true;
  try {
    const r = await post("/api/settings/password", body);
    ctx.S.settings = r.settings;
    for (const id of ["pw-current", "pw-new", "pw-new2"]) $(id).value = "";
    ctx.toast("Password cambiata");
    renderAccess();
  } catch (e) {
    setText($("pw-error"), e.message);
  } finally {
    $("pw-save").disabled = false;
  }
}

function initSettings() {
  for (const b of document.querySelectorAll("#settings-tabs .tab")) {
    b.addEventListener("click", () => settingsTab(b.dataset.tab));
  }
  form().addEventListener("input", (e) => {
    if (e.target.closest(".stab[data-tab=accesso]")) return;
    dirty = true;
  });
  input("multi_source").addEventListener("change", (e) => { input("max_sources").disabled = !e.target.checked; });
  form().addEventListener("submit", (e) => {
    e.preventDefault();
    if (stab !== "accesso") saveSettings();
  });
  $("settings-reset").addEventListener("click", () => loadSettings(true));
  $("require-password").addEventListener("change", (e) => {
    const want = e.target.checked;
    e.target.checked = !want;            // shown as saved until the server agrees
    if (want) enablePassword(); else disablePassword();
  });
  $("pw-save").addEventListener("click", changePassword);
  $("logout").addEventListener("click", () => ctx.logout());
  settingsTab("download");
}

// ====================================================================== wiring
export function onHello(msg) {
  newsHello(msg);
  clear($("log"));
  const times = msg.log_times || [];
  (msg.log || []).forEach((line, i) => logLine(times[i] ? `[${times[i]}] ${line}` : line));
  loadSettings();
  arc.verifying = !!msg.verifying;
  $("arc-progress").hidden = !arc.verifying;
  if (arc.networks !== null || ctx.S.page === "archivio") loadArchive();
}

export function onSettings() {
  loadSettings();
}

export function onEvent(msg) {
  switch (msg.type) {
    case "news_ready":
    case "news_failed":
      newsEvent(msg);
      break;
    case "log":
      logLine(`[${msg.time || timeStamp()}] ${msg.line}`);
      break;
    case "archive_changed":
    case "verify_progress":
    case "lists_verified":
    case "verify_failed":
      archiveEvent(msg);
      break;
    default:
      break;
  }
}

export function onShow(name) {
  if (name === "archivio" && !arc.loading) loadArchive();
  if (name === "registro") $("log").scrollTop = $("log").scrollHeight;
  if (name === "impostazioni") loadSettings();
}

export function init(c) {
  ctx = c;
  initNews();
  initArchive();
  initLog();
  initSettings();
}
