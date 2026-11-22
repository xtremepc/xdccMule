// Cerca page: one tab per search, filters, Fonti column and a windowed results list
// (only the rows on screen exist in the page, so 40 000 results stay smooth on a phone).
//
// The hello message carries only the tab headers: the packs of a tab are asked for with
// GET /api/search/{sid} when the tab is shown (and again after a reconnect). Every live
// packs_found says where its packs start ("from"), so joining is simple: while the request
// is out the live packs wait in a queue; the answer replaces the tab's packs, then the queue
// and the next live packs add only what lies past the end (no doubles); a gap asks again.
import { $, h, clear, setText, icon, kindIcon, normName, destSummary, destBadge } from "./dom.js";
import { get, post } from "./api.js";

export const EVENTS = new Set(["search_started", "search_stopped", "search_finished",
  "search_closed", "packs_found", "list_outcome"]);

const COLUMNS = ["File", "Dimensione", "Fonti", "Bot", "Pacchetto", "Canale", "Rete", "Categoria"];
const WIDTHS = ["minmax(160px, 3fr)", "minmax(64px, .6fr)", "minmax(108px, .8fr)",
  "minmax(70px, 1fr)", "minmax(80px, .5fr)", "minmax(70px, .9fr)", "minmax(60px, .8fr)",
  "minmax(60px, .8fr)"];
const EMPTY_INITIAL = "Scrivi un titolo e premi Invio";
const EMPTY_SEARCHING = "Ricerca in corso…";
const EMPTY_FILTERS = "Nessun risultato con questi filtri";
const EMPTY_STOPPED = "Ricerca interrotta";
const EMPTY_LOADING = "Caricamento dei risultati…";
const EMPTY_FAILED = "Risultati non caricati: tocca la scheda per riprovare";
const RESTRICTED_TIP = "Canale riservato: il bot potrebbe rifiutare la richiesta";
const LOCK = "\u{1F512} ";
const TITLE_MAX = 24;
const OVERSCAN = 8;
const PACK_FIELDS = ["network", "channel", "category", "bot", "number", "size_text",
  "size_bytes", "filename", "restricted"];

let ctx = null;
const tabs = new Map();            // sid -> Tab, in creation order
let currentSid = null;
let runningSid = null;
let wantNew = false;               // this browser started the next search: show its tab
let sort = null;                   // {col, dir} shared by every tab, like the app
let selected = null;               // selected pack (object of the current tab)
let loadSeq = 0;                   // tells a stale answer from the one still awaited

function tabTitle(q) {
  return q.length <= TITLE_MAX ? q : q.slice(0, TITLE_MAX - 1).trimEnd() + "…";
}

function sourcesTip(bots, groups) {
  return `Disponibile da ${bots} bot in ${groups} gruppi: download più veloce da più fonti`;
}

class Tab {
  constructor(t, loaded = false) {
    this.sid = t.sid;
    this.header(t);
    this.loaded = loaded;          // packs as the server has them (then kept live)
    this.loading = 0;              // loadSeq of the request still out, 0 if none
    this.failed = false;           // the last request failed: no retry until asked
    this.pending = [];             // live packs_found received while loading
    this.filter = { network: "", category: "", text: "" };
    this.reset(t.packs || []);
  }

  header(t) {
    this.query = t.query;
    this.lists = t.lists;
    this.state = t.state;
    this.ok = t.ok;
    this.err = t.err;
    this.count = t.count ?? (t.packs ? t.packs.length : 0);
  }

  reset(packs) {
    this.packs = [];
    this.keys = new Map();         // same file (name, size text) -> {bots, groups}
    this.networks = new Set();
    this.categories = new Set();
    this.view = this.packs;
    this.viewStale = false;
    this.filtersChanged = true;
    this.add(packs);
  }

  /** Live packs starting at index ``from``: adds what is new; false on a gap. */
  join(from, packs) {
    const have = this.packs.length;
    const start = from ?? have;
    if (start > have) return false;
    if (start + packs.length > have) this.add(start < have ? packs.slice(have - start) : packs);
    return true;
  }

  add(packs) {
    for (const p of packs) {
      p._lc = p.filename.toLowerCase();
      p._k = normName(p.filename) + "\u0000" + p.size_text;
      let info = this.keys.get(p._k);
      if (!info) {
        info = { bots: new Set(), groups: new Set() };
        this.keys.set(p._k, info);
      }
      info.bots.add(p.network + "\u0000" + p.bot);
      info.groups.add(p.network.toLowerCase() + "\u0000" + p.bot.split("|")[0].toLowerCase());
      if (!this.networks.has(p.network)) {
        this.networks.add(p.network);
        this.filtersChanged = true;
      }
      if (!this.categories.has(p.category)) {
        this.categories.add(p.category);
        this.filtersChanged = true;
      }
      this.packs.push(p);
    }
    this.viewStale = true;
  }

  counts(p) {
    const info = this.keys.get(p._k);
    return info ? [info.bots.size, info.groups.size] : [1, 1];
  }

  filtered() {
    const f = this.filter;
    return !!(f.network || f.category || f.text.trim()) || !!sort;
  }

  rebuildView() {
    this.viewStale = false;
    if (!this.filtered()) {
      this.view = this.packs;          // arrival order: no copy at all
      return;
    }
    const f = this.filter;
    const text = f.text.trim().toLowerCase();
    let out = this.packs.filter((p) => (!f.network || p.network === f.network)
      && (!f.category || p.category === f.category) && (!text || p._lc.includes(text)));
    if (sort) out = sortPacks(this, out, sort);
    this.view = out;
  }
}

const KEYS = [
  (p) => p._lc, (p) => p.size_bytes, null, (p) => p.bot.toLowerCase(), (p) => p.number,
  (p) => p.channel.toLowerCase(), (p) => p.network.toLowerCase(), (p) => p.category.toLowerCase(),
];

function sortPacks(tab, list, { col, dir }) {
  const key = col === 2 ? (p) => { const [n, g] = tab.counts(p); return g * 1e6 + n; } : KEYS[col];
  const keyed = list.map((p, i) => [key(p), i, p]);
  keyed.sort((a, b) => (a[0] < b[0] ? -dir : a[0] > b[0] ? dir : a[1] - b[1]));
  return keyed.map((k) => k[2]);
}

const current = () => (currentSid === null ? null : tabs.get(currentSid) || null);

// ---------------------------------------------------------------------- rendering
const dirty = { tabs: true, filters: true, rows: true, view: true, count: true, button: true };
let frame = 0;
let lastViewBuild = 0;

function schedule(...what) {
  for (const w of what) dirty[w] = true;
  if (!frame) frame = requestAnimationFrame(render);
}

function render() {
  frame = 0;
  if (dirty.button) renderButton();
  if (dirty.tabs) renderTabs();
  const tab = current();
  if (tab && !tab.loaded && !tab.loading && !tab.failed) loadTab(tab);
  if (dirty.filters || (tab && tab.filtersChanged)) renderFilters();
  if (dirty.view && tab && tab.viewStale) {
    // while results stream in, a filtered/sorted view is rebuilt at most 4 times a second
    const now = performance.now();
    if (!tab.filtered() || now - lastViewBuild > 250 || tab.state !== "searching") {
      tab.rebuildView();
      lastViewBuild = now;
    } else {
      setTimeout(() => schedule("view", "rows", "count"), 260);
    }
  }
  dirty.view = false;
  if (dirty.rows) renderRows(true);
  if (dirty.count) renderCount();
  dirty.tabs = dirty.filters = dirty.rows = dirty.count = dirty.button = false;
}

function renderButton() {
  const on = runningSid !== null;
  setText($("search-button-text"), on ? "Ferma" : "Cerca");
  const f = on ? "cancel" : "search";
  $("search-button-icon").src = `/icons/${f}.png`;
  $("search-button-icon").srcset = `/icons/${f}@2x.png 2x`;
  $("search-button").classList.toggle("stop", on);
}

function renderTabs() {
  const box = clear($("search-tabs"));
  box.hidden = tabs.size === 0;
  for (const tab of tabs.values()) {
    const on = tab.sid === currentSid;
    const title = h("button", { class: "tab-title", type: "button", role: "tab",
      "aria-selected": on ? "true" : "false", title: tab.query,
      onclick: () => selectTab(tab.sid) },
    tab.state === "searching" ? h("span", { class: "spinner", "aria-hidden": "true" }) : null,
    tabTitle(tab.query));
    const close = h("button", { class: "tab-close", type: "button", "aria-label": `Chiudi «${tab.query}»`,
      title: "Chiudi", onclick: () => closeTab(tab.sid) }, "×");
    box.append(h("div", { class: on ? "tab active" : "tab" }, title, close));
  }
  const active = box.querySelector(".tab.active");
  if (active) active.scrollIntoView({ block: "nearest", inline: "nearest" });
}

function fillSelect(sel, values, chosen) {
  clear(sel);
  sel.append(h("option", { value: "" }, "Tutte"));
  for (const v of [...values].sort((a, b) => a.localeCompare(b))) sel.append(h("option", { value: v }, v));
  sel.value = values.has(chosen) ? chosen : "";
}

function renderFilters() {
  const tab = current();
  fillSelect($("filter-network"), tab ? tab.networks : new Set(), tab ? tab.filter.network : "");
  fillSelect($("filter-category"), tab ? tab.categories : new Set(), tab ? tab.filter.category : "");
  $("filter-text").value = tab ? tab.filter.text : "";
  $("sort-select").value = sort ? `${sort.col}:${sort.dir}` : "";
  if (tab) tab.filtersChanged = false;
  for (const b of document.querySelectorAll("#results-head .col")) {
    const c = Number(b.dataset.col);
    b.classList.toggle("asc", !!sort && sort.col === c && sort.dir > 0);
    b.classList.toggle("desc", !!sort && sort.col === c && sort.dir < 0);
    b.setAttribute("aria-sort", sort && sort.col === c ? (sort.dir > 0 ? "ascending" : "descending") : "none");
  }
}

function renderCount() {
  const tab = current();
  const parts = [];
  if (tab && tab.packs.length) {
    const n = tab.packs.length;
    const shown = tab.view.length;
    const total = n === 1 ? "1 risultato" : `${n} risultati`;
    parts.push(shown === n ? total : `${shown} di ${total}`);
  }
  if (tab && tab.ok + tab.err) {
    parts.push(`liste ${tab.ok}/${Math.max(tab.lists, tab.ok + tab.err)}`);
    if (tab.err) parts.push(`${tab.err} in errore`);
  }
  setText($("results-count"), parts.join(" · "));
  // empty state, same texts as the app
  let text = "";
  if (!tab) text = EMPTY_INITIAL;
  else if (tab.view.length) text = "";
  else if (tab.packs.length) text = EMPTY_FILTERS;
  else if (!tab.loaded && tab.failed) text = EMPTY_FAILED;
  else if (!tab.loaded && tab.count) text = EMPTY_LOADING;
  else if (tab.state === "searching") text = EMPTY_SEARCHING;
  else if (tab.state === "stopped") text = EMPTY_STOPPED;
  else if (tab.state === "finished") text = `Nessun risultato per «${tab.query}». Prova con meno parole o parole diverse.`;
  else text = EMPTY_INITIAL;
  setText($("results-empty"), text);
  $("results-empty").hidden = !text;
  $("results").classList.toggle("is-empty", !!text);
  $("download-selected").disabled = !(tab && selected && tab.packs.includes(selected));
}

// ---------------------------------------------------------------------- windowed list
const rows = new Map();          // view index -> row element
const pool = [];
let rowH = 28;

function measure() {
  const v = parseFloat(getComputedStyle($("results-scroll")).getPropertyValue("--row-h"));
  if (v && v !== rowH) {
    rowH = v;
    for (const [i, el] of rows) el.style.top = `${i * rowH}px`;
  }
}

function makeRow() {
  const name = h("span", { class: "name" });
  const badge = h("img", { class: "badge-src", src: "/icons/download.png",
    srcset: "/icons/download@2x.png 2x", alt: "", width: 16, height: 16, hidden: true });
  const kind = h("img", { class: "ico kind", alt: "", width: 20, height: 20 });
  const cells = [h("span", { class: "c c-0" }, kind, name)];
  for (let c = 1; c < COLUMNS.length; c++) {
    cells.push(h("span", { class: `c c-${c}${c === 1 || c === 4 ? " num" : ""}` }));
  }
  cells[2].append(badge, h("span", { class: "src-text" }));
  const dl = h("button", { class: "btn dl", type: "button", "aria-label": "Scarica" },
    icon("download", 22), h("span", { class: "dl-text" }, "Scarica"));
  const el = h("div", { class: "rrow", role: "row" }, cells, dl);
  el._cells = cells;
  el._name = name;
  el._kind = kind;
  el._badge = badge;
  el._dl = dl;
  dl.addEventListener("click", (e) => {
    e.stopPropagation();
    if (el._p) queuePack(el._p);
  });
  el.addEventListener("click", () => {
    if (!el._p) return;
    selected = el._p;
    renderRows(false);
    renderCount();
  });
  el.addEventListener("dblclick", () => {
    if (el._p && !ctx.isTouch()) queuePack(el._p);
  });
  $("results-inner").append(el);
  return el;
}

const KIND_FILES = { video: "video_file", audio: "audio_file", archive: "package",
  document: "document", program: "command_line", other: "file" };

function fillRow(el, p, tab) {
  el._p = p;
  const [n, g] = tab.counts(p);
  const multi = g >= 2;
  const c = el._cells;
  setText(el._name, p.filename);
  el._cells[0].title = p.filename;
  const kf = KIND_FILES[p.kind] || "file";
  if (el._kind.dataset.k !== kf) {
    el._kind.dataset.k = kf;
    el._kind.src = `/icons/${kf}.png`;
    el._kind.srcset = `/icons/${kf}@2x.png 2x`;
  }
  el.classList.toggle("multi", multi);
  setText(c[1], p.size);
  setText(c[2].lastChild, n < 2 && g < 2 ? String(n) : `${n} (${g} ${g === 1 ? "gruppo" : "gruppi"})`);
  el._badge.hidden = !multi;
  if (multi) c[2].title = sourcesTip(n, g); else c[2].removeAttribute("title");
  setText(c[3], p.bot);
  setText(c[4], String(p.number));
  setText(c[5], (p.restricted ? LOCK : "") + p.channel);
  if (p.restricted) c[5].title = RESTRICTED_TIP; else c[5].removeAttribute("title");
  setText(c[6], p.network);
  setText(c[7], p.category);
  el._dl.setAttribute("aria-label", `Scarica ${p.filename}`);
}

function renderRows(force) {
  const tab = current();
  const items = tab ? tab.view : [];
  const scroller = $("results-scroll");
  $("results-inner").style.height = `${items.length * rowH}px`;
  const top = scroller.scrollTop;
  const height = scroller.clientHeight || 600;
  const first = Math.max(0, Math.floor(top / rowH) - OVERSCAN);
  const last = Math.min(items.length - 1, Math.ceil((top + height) / rowH) + OVERSCAN);
  for (const [i, el] of rows) {
    if (i < first || i > last) {
      rows.delete(i);
      el.hidden = true;
      el._p = null;
      pool.push(el);
    }
  }
  for (let i = first; i <= last; i++) {
    const p = items[i];
    let el = rows.get(i);
    if (!el) {
      el = pool.pop() || makeRow();
      el.hidden = false;
      el.style.top = `${i * rowH}px`;
      rows.set(i, el);
      el._p = null;
    }
    if (force || el._p !== p) fillRow(el, p, tab);
    el.classList.toggle("selected", p === selected);
    el.classList.toggle("odd", i % 2 === 1);
  }
}

function applyColumns() {
  const hidden = new Set((ctx.S.settings && ctx.S.settings.hidden_columns) || []);
  const res = $("results");
  const tpl = [];
  COLUMNS.forEach((name, i) => {
    const off = i > 0 && hidden.has(name);
    res.classList.toggle(`hide-c${i}`, off);
    if (!off) tpl.push(WIDTHS[i]);
  });
  res.style.setProperty("--cols", tpl.join(" "));
}

// ---------------------------------------------------------------------- actions
async function loadTab(tab) {
  const token = ++loadSeq;
  tab.loading = token;
  tab.failed = false;
  tab.pending = [];
  let r;
  try {
    r = await get(`/api/search/${tab.sid}`);
  } catch (e) {
    if (tab.loading !== token) return;
    tab.loading = 0;
    tab.pending = [];
    if (e.status === 404) removeTab(tab.sid);
    else {
      tab.failed = true;
      if (e.status !== 401) ctx.toast(e.message, "error");
      if (tab.sid === currentSid) schedule("count");
    }
    return;
  }
  if (tab.loading !== token || tabs.get(tab.sid) !== tab) return;   // a newer request won
  tab.loading = 0;
  tab.reset(r.packs || []);
  tab.loaded = true;
  const queued = tab.pending;
  tab.pending = [];
  for (const m of queued) {
    if (!tab.join(m.from, m.packs)) {
      tab.loaded = false;            // a gap: ask again
      break;
    }
  }
  tab.count = Math.max(tab.count, tab.packs.length);
  if (tab.sid === currentSid) {
    // same selection and scroll as before: only the objects behind the rows changed
    if (selected) selected = tab.packs.find((p) => p.key === selected.key) || null;
    schedule("filters", "view", "rows", "count");
  }
}

function selectTab(sid) {
  if (currentSid === sid) {
    const tab = current();
    if (tab && tab.failed) {           // touching the tab again retries the loading
      tab.failed = false;
      schedule("rows", "count");
    }
    return;
  }
  currentSid = sid;
  selected = null;
  const tab = current();
  if (tab) tab.filtersChanged = true;
  $("results-scroll").scrollTop = 0;
  schedule("tabs", "filters", "view", "rows", "count");
}

async function closeTab(sid) {
  try {
    await post(`/api/search/${sid}/close`);
  } catch (e) {
    if (e.status === 404) removeTab(sid);
    else ctx.toast(e.message, "error");
  }
}

function removeTab(sid) {
  if (!tabs.delete(sid)) return;
  if (runningSid === sid) runningSid = null;
  if (currentSid === sid) {
    const ids = [...tabs.keys()];
    currentSid = ids.length ? ids[ids.length - 1] : null;
    selected = null;
    $("results-scroll").scrollTop = 0;
  }
  schedule("tabs", "filters", "view", "rows", "count", "button");
}

export async function startSearch(query) {
  query = (query ?? $("search-input").value).trim();
  if (!query) return;
  $("search-input").value = query;
  wantNew = true;
  try {
    const r = await post("/api/search", { query });
    if (tabs.has(r.sid)) selectTab(r.sid);
    else {
      onEvent({ type: "search_started", tab: r.tab, stopped: null });
    }
    if (ctx.isNarrow()) $("search-input").blur();     // the keyboard hides the results
  } catch (e) {
    wantNew = false;
    ctx.toast(e.message, "error");
  }
}

async function toggleSearch() {
  if (runningSid !== null) {
    try {
      await post("/api/search/cancel");
    } catch (e) {
      ctx.toast(e.message, "error");
    }
  } else {
    startSearch();
  }
}

function packBody(p) {
  const out = {};
  for (const k of PACK_FIELDS) out[k] = p[k];
  return out;
}

async function chooseFolder() {
  const folders = ctx.S.folders.length ? ctx.S.folders : [ctx.S.settings.download_dir];
  if (folders.length === 1) return folders[0];          // nothing to choose from
  let chosen = folders[0];
  const list = h("div", { class: "choices" }, folders.map((f, i) => h("label", { class: "check" },
    h("input", { type: "radio", name: "dest", value: f, checked: i === 0,
      onchange: () => { chosen = f; } }), h("span", { class: "path", text: f }))));
  const ok = await ctx.dialog({ title: "Dove salvare il file?", body: [list], buttons: [
    { label: "Annulla", value: false }, { label: "Scarica", kind: "primary", value: true }] });
  return ok ? chosen : null;
}

/** The destination of this download: this computer or a network folder (its id). */
async function chooseDestination(dests) {
  const s = ctx.S.settings;
  let chosen = dests.some((d) => d.id === s.default_destination) ? s.default_destination : dests[0].id;
  const list = h("div", { class: "choices" }, dests.map((d) => h("label", { class: "check dest-choice" },
    h("input", { type: "radio", name: "destination", value: d.id, checked: d.id === chosen,
      onchange: () => { chosen = d.id; } }),
    destBadge(d),
    h("span", { class: "dest-choice-text" }, h("strong", { text: d.name }),
      h("span", { class: "path muted", text: destSummary(d) })))));
  const ok = await ctx.dialog({ title: "Dove salvare il file?", body: [list], buttons: [
    { label: "Annulla", value: false }, { label: "Scarica", kind: "primary", value: true }] });
  return ok ? chosen : null;
}

async function queuePack(p) {
  const body = { pack: packBody(p) };
  const s = ctx.S.settings;
  const dests = (s && s.destinations) || [];
  if (s && s.ask_each_time && dests.length >= 2) {
    const id = await chooseDestination(dests);
    if (id === null) return;
    body.destination = id;
  } else if (s && s.ask_each_time) {
    const dest = await chooseFolder();
    if (dest === null) return;
    body.dest = dest;
  }
  try {
    await post("/api/downloads", body);
    ctx.toast(`Aggiunto alla coda: ${p.filename}`);
  } catch (e) {
    ctx.toast(e.message, "error");
  }
}

function moveSelection(delta) {
  const tab = current();
  if (!tab || !tab.view.length) return;
  let i = selected ? tab.view.indexOf(selected) : -1;
  i = Math.max(0, Math.min(tab.view.length - 1, i + delta));
  selected = tab.view[i];
  const sc = $("results-scroll");
  if (i * rowH < sc.scrollTop) sc.scrollTop = i * rowH;
  else if ((i + 1) * rowH > sc.scrollTop + sc.clientHeight) sc.scrollTop = (i + 1) * rowH - sc.clientHeight;
  renderRows(false);
  renderCount();
}

// ---------------------------------------------------------------------- server events
export function onHello(msg) {
  // a tab already here keeps its packs, filters and scroll until the new ones arrive
  const old = new Map(tabs);
  tabs.clear();
  for (const t of msg.tabs || []) {
    let tab = old.get(t.sid);
    // sids start again at 1 after a restart: an old tab stays only for the same search
    if (tab && tab.query === t.query) tab.header(t);
    else tab = new Tab(t);
    tab.loaded = false;
    tab.loading = 0;
    tab.failed = false;
    tab.pending = [];
    tab.viewStale = true;
    tabs.set(t.sid, tab);
  }
  runningSid = msg.running ?? null;
  if (!tabs.has(currentSid)) {
    const ids = [...tabs.keys()];
    currentSid = ids.length ? ids[ids.length - 1] : null;
  }
  selected = null;
  for (const el of rows.values()) el._p = null;
  const tab = current();
  if (tab && !$("search-input").value) $("search-input").value = tab.query;
  onSettings();
  schedule("tabs", "filters", "view", "rows", "count", "button");
}

export function onSettings() {
  const s = ctx.S.settings;
  if (!s) return;
  const dl = clear($("search-history"));
  for (const q of s.history || []) dl.append(h("option", { value: q }));
  applyColumns();
}

export function onEvent(msg) {
  const tab = msg.sid !== undefined ? tabs.get(msg.sid) : null;
  switch (msg.type) {
    case "search_started": {
      const prev = msg.stopped !== null && msg.stopped !== undefined ? tabs.get(msg.stopped) : null;
      if (prev && prev.state === "searching") prev.state = "stopped";
      // a brand-new tab has no packs yet: the live ones are all of them
      if (!tabs.has(msg.tab.sid)) tabs.set(msg.tab.sid, new Tab(msg.tab, !msg.tab.count));
      runningSid = msg.tab.sid;
      if (wantNew || currentSid === null) {
        wantNew = false;
        selectTab(msg.tab.sid);
      }
      schedule("tabs", "count", "button", "rows");
      break;
    }
    case "packs_found":
      if (!tab) return;
      tab.count = Math.max(tab.count, (msg.from ?? tab.count) + msg.packs.length);
      if (tab.loading) {
        tab.pending.push(msg);         // joined when the answer arrives
        return;
      }
      if (!tab.loaded) return;         // asked for when the tab is shown
      if (!tab.join(msg.from, msg.packs)) tab.loaded = false;   // a gap: ask again
      if (tab.sid === currentSid) schedule("view", "rows", "count", "filters");
      break;
    case "list_outcome":
      if (!tab) return;
      tab.ok = msg.ok;
      tab.err = msg.err;
      if (tab.sid === currentSid) schedule("count");
      break;
    case "search_finished":
    case "search_stopped":
      if (tab && tab.state === "searching") tab.state = msg.type === "search_finished" ? "finished" : "stopped";
      if (runningSid === msg.sid) runningSid = null;
      if (tab) tab.viewStale = true;
      schedule("tabs", "count", "button", "view", "rows");
      break;
    case "search_closed":
      removeTab(msg.sid);
      break;
    default:
      break;
  }
}

export function onShow() {
  measure();
  schedule("rows", "count");
}

// ---------------------------------------------------------------------- setup
export function init(c) {
  ctx = c;
  $("search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    toggleSearch();
  });
  $("search-input").addEventListener("keydown", (e) => {
    // Invio always starts a new search (like the app), even while one is running
    if (e.key === "Enter") {
      e.preventDefault();
      startSearch();
    }
  });
  const refilter = () => {
    const tab = current();
    if (!tab) return;
    tab.filter = { network: $("filter-network").value, category: $("filter-category").value,
      text: $("filter-text").value };
    tab.viewStale = true;
    lastViewBuild = 0;
    $("results-scroll").scrollTop = 0;
    schedule("view", "rows", "count");
  };
  $("filter-network").addEventListener("change", refilter);
  $("filter-category").addEventListener("change", refilter);
  $("filter-text").addEventListener("input", refilter);
  const setSort = (s) => {
    sort = s;
    for (const t of tabs.values()) t.viewStale = true;
    lastViewBuild = 0;
    schedule("view", "rows", "count", "filters");
  };
  for (const b of document.querySelectorAll("#results-head .col")) {
    b.addEventListener("click", () => {
      const col = Number(b.dataset.col);
      // numbers and sources start from the biggest, texts from A
      const first = col === 1 || col === 2 ? -1 : 1;
      setSort(sort && sort.col === col ? { col, dir: -sort.dir } : { col, dir: first });
    });
  }
  $("sort-select").addEventListener("change", (e) => {
    const v = e.target.value;
    if (!v) setSort(null);
    else {
      const [col, dir] = v.split(":").map(Number);
      setSort({ col, dir });
    }
  });
  $("download-selected").addEventListener("click", () => {
    if (selected) queuePack(selected);
  });
  const sc = $("results-scroll");
  let scrollFrame = 0;
  sc.addEventListener("scroll", () => {
    if (!scrollFrame) scrollFrame = requestAnimationFrame(() => {
      scrollFrame = 0;
      renderRows(false);
    });
  }, { passive: true });
  sc.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); moveSelection(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); moveSelection(-1); }
    else if (e.key === "Enter" && selected) { e.preventDefault(); queuePack(selected); }
  });
  window.addEventListener("resize", () => {
    measure();
    schedule("rows");
  });
  applyColumns();
  schedule("tabs", "filters", "rows", "count", "button");
}
