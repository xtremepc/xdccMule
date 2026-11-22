// Download page: the queue (rows updated in place), the pieces bar and the sources panel
// of the selected download (under the queue on a wide screen, a slide-up sheet on a phone).
import { $, h, clear, setText, kindIcon } from "./dom.js";
import { post } from "./api.js";

const STOPPABLE = new Set(["waiting", "connecting", "requested", "bot_queue", "downloading"]);

let ctx = null;
const items = new Map();       // id -> item, in queue order
const rowEls = new Map();      // id -> row element
let selectedId = null;
let pendingSelect = null;      // from the address (#download/<id>) before the first hello
const changed = new Set();
let frame = 0;

// ---------------------------------------------------------------------- pieces bar
function updateBar(track, item) {
  const sig = JSON.stringify(item.spans) + item.percent;
  if (track._sig === sig) return;
  track._sig = sig;
  clear(track);
  for (const [a, b, state] of item.spans || []) {
    if (state === "missing" || b <= a) continue;
    const span = h("span", { class: `piece ${state}` });
    span.style.left = `${(a * 100).toFixed(3)}%`;
    span.style.width = `${((b - a) * 100).toFixed(3)}%`;
    track.append(span);
  }
  track.append(h("span", { class: "pieces-label" }, `${item.percent}%`));
  track.setAttribute("aria-valuenow", String(item.percent));
}

// ---------------------------------------------------------------------- queue rows
function primaryAction(item) {
  if (STOPPABLE.has(item.state_key)) return ["stop", "Ferma"];
  if (item.state_key === "stopped") return ["resume", "Riprendi"];
  if (item.state_key === "error") return ["retry", "Riprova"];
  return null;
}

function makeRow(item) {
  const name = h("span", { class: "name" });
  const kind = kindIcon(item.pack.kind, 20);
  const bar = h("div", { class: "pieces", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100" });
  const cells = {
    file: h("span", { class: "q q-file" }, kind, name),
    size: h("span", { class: "q q-size num" }),
    bar: h("span", { class: "q q-bar" }, bar),
    speed: h("span", { class: "q q-speed num" }),
    eta: h("span", { class: "q q-eta num" }),
    state: h("span", { class: "q q-state" }),
    src: h("span", { class: "q q-src" }),
  };
  const primary = h("button", { class: "btn", type: "button" });
  const sources = h("button", { class: "btn", type: "button" }, "Fonti");
  const remove = h("button", { class: "btn", type: "button" }, "Rimuovi");
  const actions = h("span", { class: "q q-actions" }, primary, sources, remove);
  const el = h("div", { class: "qrow", role: "row", tabindex: "0", dataset: { id: item.id } },
    Object.values(cells), actions);
  Object.assign(el, { _cells: cells, _name: name, _bar: bar, _primary: primary });
  el.addEventListener("click", () => setSelected(item.id));
  el.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      setSelected(item.id);
    }
  });
  primary.addEventListener("click", (e) => {
    e.stopPropagation();
    const cur = items.get(item.id);
    const act = cur && primaryAction(cur);
    if (act) run(act[0], cur);
  });
  sources.addEventListener("click", (e) => {
    e.stopPropagation();
    setSelected(item.id);
    openSheet();
  });
  remove.addEventListener("click", (e) => {
    e.stopPropagation();
    const cur = items.get(item.id);
    if (cur) removeAsk(cur);
  });
  return el;
}

function fillRow(el, item) {
  const c = el._cells;
  setText(el._name, item.pack.filename);
  c.file.title = item.pack.filename;
  setText(c.size, item.size_text);
  updateBar(el._bar, item);
  setText(c.speed, item.speed_text);
  setText(c.eta, item.eta_text);
  setText(c.state, item.state_text);
  c.state.className = `q q-state st-${item.state_key}`;
  setText(c.src, `${item.sources_text}`);
  c.src.dataset.label = "Fonti";
  el.classList.toggle("multi", item.sources_count >= 2);
  const act = primaryAction(item);
  el._primary.hidden = !act;
  if (act) setText(el._primary, act[1]);
  if (item.segments && item.segments.length) {
    el.title = item.segments.map((s) => s.line).join("\n");
  } else el.removeAttribute("title");
}

function renderQueueTitle() {
  let active = 0, queued = 0, done = 0;
  for (const it of items.values()) {
    if (it.active) active += 1;
    if (it.state_key === "waiting") queued += 1;
    if (it.state_key === "done") done += 1;
  }
  setText($("queue-title"), `Download — ${active} ${active === 1 ? "attivo" : "attivi"} · ${queued} in coda · `
    + `${done} ${done === 1 ? "completato" : "completati"}`);
  $("queue-empty").hidden = items.size > 0;
  $("queue").classList.toggle("is-empty", items.size === 0);
}

function renderAll() {
  const body = clear($("queue-body"));
  rowEls.clear();
  for (const it of items.values()) {
    const el = makeRow(it);
    fillRow(el, it);
    rowEls.set(it.id, el);
    body.append(el);
  }
  renderSelection();
  renderQueueTitle();
}

function flush() {
  frame = 0;
  const body = $("queue-body");
  for (const id of changed) {
    const it = items.get(id);
    let el = rowEls.get(id);
    if (!it) {
      if (el) el.remove();
      rowEls.delete(id);
      continue;
    }
    if (!el) {
      el = makeRow(it);
      rowEls.set(id, el);
      body.append(el);
    }
    fillRow(el, it);
  }
  const panelDirty = changed.has(selectedId);
  changed.clear();
  if (selectedId !== null && !items.has(selectedId)) {
    selectedId = null;
    closeSheet();
  }
  renderSelection(panelDirty);
  renderQueueTitle();
}

function queueChange(id) {
  changed.add(id);
  if (!frame) frame = requestAnimationFrame(flush);
}

// ---------------------------------------------------------------------- selection, sources
function setSelected(id) {
  selectedId = items.has(id) ? id : null;
  renderSelection(true);
}

function renderSelection(panel = true) {
  for (const [id, el] of rowEls) {
    const on = id === selectedId;
    el.classList.toggle("selected", on);
    el.setAttribute("aria-selected", on ? "true" : "false");
  }
  renderActions();
  if (panel) renderSources();
}

function renderActions() {
  const it = selectedId ? items.get(selectedId) : null;
  const can = {
    stop: !!it && STOPPABLE.has(it.state_key),
    resume: !!it && it.state_key === "stopped",
    retry: !!it && it.state_key === "error",
    remove: !!it,
    delete: !!it && it.state_key !== "done",
  };
  for (const b of document.querySelectorAll("#queue-actions [data-act]")) b.disabled = !can[b.dataset.act];
}

function segCell(text, label, cls = "") {
  return h("span", { class: cls, dataset: { label } }, text);
}

function renderSources() {
  const it = selectedId ? items.get(selectedId) : null;
  $("sources-empty").hidden = !!it;
  $("sources-details").hidden = !it;
  setText($("sources-title"), it ? it.pack.filename : "Fonti");
  if (!it) return;
  const segs = it.segments || [];
  setText($("sources-hint"), it.single_source_text);
  $("sources-hint").hidden = segs.length > 0;
  $("segs").hidden = segs.length === 0;
  const body = clear($("segs-body"));
  for (const s of segs) {
    body.append(h("div", { class: `seg seg-${s.state}` },
      segCell(String(s.index + 1), "Pezzo", "s-idx num"), segCell(s.start_text, "Da", "s-from num"),
      segCell(s.end_text, "A", "s-to num"), segCell(s.bot, "Fonte", "s-bot strong"),
      segCell(s.channel, "Canale", "s-chan"), segCell(s.network, "Rete", "s-net"),
      segCell(s.state_text, "Stato", `s-state st-seg-${s.state}`), segCell(s.speed_text, "Velocità", "s-speed num"),
      segCell(s.received_text, "Ricevuto", "s-recv num")));
  }
  const failed = it.failed_sources || [];
  $("failed-box").hidden = failed.length === 0;
  const list = clear($("failed-list"));
  for (const f of failed) list.append(h("li", { text: f.text }));
}

let sheetRelease = null;
function openSheet() {
  if (!ctx.isNarrow()) {
    $("sources-panel").focus();
    return;
  }
  if ($("sources-panel").classList.contains("open")) return;
  $("sources-backdrop").hidden = false;
  $("sources-panel").classList.add("open");
  sheetRelease = ctx.overlayOpened(closeSheet);
}

export function closeSheet() {
  $("sources-backdrop").hidden = true;
  $("sources-panel").classList.remove("open");
  const release = sheetRelease;
  sheetRelease = null;
  if (release) release();
}

// ---------------------------------------------------------------------- actions
async function run(act, item) {
  try {
    if (act === "stop") await post(`/api/downloads/${encodeURIComponent(item.id)}/stop`);
    else if (act === "resume" || act === "retry") await post(`/api/downloads/${encodeURIComponent(item.id)}/resume`);
    else if (act === "remove" || act === "delete") {
      await post(`/api/downloads/${encodeURIComponent(item.id)}/remove`, { delete_partial: act === "delete" });
      onRemoved(item.id);
    }
  } catch (e) {
    ctx.toast(e.message, "error");
  }
}

async function confirmDelete(item) {
  const ok = await ctx.confirmDialog("Eliminare il file parziale?",
    `«${item.pack.filename}» viene tolto dalla coda e la parte già scaricata viene cancellata dal disco. Non si può annullare.`,
    "Rimuovi ed elimina", true);
  if (ok) run("delete", item);
}

async function removeAsk(item) {
  const buttons = [{ label: "Annulla", value: null }, { label: "Rimuovi", kind: "primary", value: "remove" }];
  if (item.state_key !== "done") buttons.splice(1, 0, { label: "Rimuovi ed elimina file parziale", kind: "danger", value: "delete" });
  const choice = await ctx.dialog({ title: "Rimuovere il download?", body: [
    h("p", { class: "path", text: item.pack.filename }),
    h("p", { class: "muted", text: "«Rimuovi» toglie il download dalla coda e lascia sul disco quanto già scaricato." }),
  ], buttons });
  if (choice === "delete") confirmDelete(item);
  else if (choice === "remove") run("remove", item);
}

// ---------------------------------------------------------------------- server events
export function onHello(msg) {
  items.clear();
  for (const it of msg.queue || []) items.set(it.id, it);
  if (pendingSelect && items.has(pendingSelect)) selectedId = pendingSelect;
  pendingSelect = null;
  if (selectedId !== null && !items.has(selectedId)) selectedId = null;
  renderAll();
}

export function onItem(item) {
  items.set(item.id, item);
  queueChange(item.id);
}

export function onRemoved(id) {
  if (!items.delete(id)) return;
  queueChange(id);
}

export function select(id) {
  if (items.has(id)) setSelected(id);
  else pendingSelect = id;
}

export function onShow() {
  renderQueueTitle();
}

export function init(c) {
  ctx = c;
  for (const b of document.querySelectorAll("#queue-actions [data-act]")) {
    b.addEventListener("click", () => {
      const it = selectedId ? items.get(selectedId) : null;
      if (!it) return;
      if (b.dataset.act === "delete") confirmDelete(it);
      else run(b.dataset.act, it);
    });
  }
  $("sources-close").addEventListener("click", closeSheet);
  $("sources-backdrop").addEventListener("click", closeSheet);
  $("sources-panel").setAttribute("tabindex", "-1");
  renderAll();
}

