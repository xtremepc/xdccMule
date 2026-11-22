// Download page: the queue (rows updated in place), the pieces bar and the sources panel
// of the selected download (under the queue on a wide screen, a slide-up sheet on a phone).
import { $, h, clear, setText, kindIcon, destBadge, destSummary } from "./dom.js";
import { post } from "./api.js";

const STOPPABLE = new Set(["waiting", "connecting", "requested", "bot_queue", "downloading", "uploading"]);

let ctx = null;
const items = new Map();       // id -> item, in queue order
const rowEls = new Map();      // id -> row element
let selectedId = null;
let pendingSelect = null;      // from the address (#download/<id>) before the first hello
const changed = new Set();
let frame = 0;

// ---------------------------------------------------------------------- pieces bar
function updateBar(track, item) {
  const copying = item.state_key === "uploading" || !!item.upload_failed;
  const failed = !!item.upload_failed;
  const waiting = !failed && !!item.upload_waiting;
  const sig = copying ? `copy${item.upload_percent}${failed ? "f" : waiting ? "w" : ""}`
    : JSON.stringify(item.spans) + item.percent;
  if (track._sig === sig) return;
  track._sig = sig;
  clear(track);
  track.classList.toggle("copying", copying);
  if (copying) {                       // the download is complete: the bar shows the copy
    const span = h("span", { class: failed ? "piece copy failed" : "piece copy" });
    span.style.left = "0";
    span.style.width = failed ? "100%" : `${item.upload_percent}%`;
    track.append(span, h("span", { class: "pieces-label" },
      failed ? "copia non riuscita" : waiting ? "copia in attesa" : `copia ${item.upload_percent}%`));
    track.setAttribute("aria-valuenow", String(item.upload_percent));
    track.setAttribute("aria-label", `Copia su ${item.destination_name}`);
    return;
  }
  track.removeAttribute("aria-label");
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
  if (item.state_key === "stopped") return ["resume", destinationGone(item) ? "Copia su…" : "Riprendi"];
  if (item.state_key === "error") return ["retry", retryLabel(item)];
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
  el._bar.title = item.upload_text || "";
  setText(c.speed, item.speed_text);
  setText(c.eta, item.eta_text);
  setText(c.state, item.state_text);
  c.state.className = `q q-state st-${item.state_key}`;
  setText(c.src, `${item.sources_text}`);
  c.src.dataset.label = "Fonti";
  el.classList.toggle("multi", item.sources_count >= 2);
  el.classList.toggle("uploading", item.state_key === "uploading");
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
    // a complete file waiting for its copy is never a "partial" one
    delete: !!it && it.state_key !== "done" && !it.copy_pending,
    "delete-local": canDeleteLocal(it),
  };
  for (const b of document.querySelectorAll("#queue-actions [data-act]")) b.disabled = !can[b.dataset.act];
  $("queue-actions").querySelector('[data-act="delete-local"]').hidden = !can["delete-local"];
  setText($("retry-label"), it ? retryLabel(it) : "Riprova");
}

/** The downloaded file of a copy that did not happen, deletable (never one found on the disk). */
function canDeleteLocal(it) {
  return !!it && !!it.copy_pending && !it.found_local;
}

function copyLine(it) {
  if (it.state_key === "done" && it.remote_path) return `Copiato in ${it.destination_name}: ${it.remote_path}`;
  if (it.state_key === "uploading") {
    return `Copia su ${it.destination_name}: ${it.upload_text || "in attesa"}${it.speed ? ` · ${it.speed_text}` : ""}`;
  }
  if (it.copy_pending) return `Scaricato, da copiare su ${it.destination_name}: il file è sul disco locale.`;
  return "";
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
  const copy = copyLine(it);
  setText($("copy-info"), copy);
  $("copy-info").hidden = !copy;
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
function retryLabel(item) {
  if (destinationGone(item)) return "Copia su…";
  return item.upload_failed ? "Riprova copia" : "Riprova";
}

function knownDestinations() {
  return (ctx && ctx.S.settings && ctx.S.settings.destinations) || [];
}

/** A downloaded file still to copy whose destination was deleted meanwhile. */
function destinationGone(item) {
  if (!ctx || !ctx.S.settings || !item.copy_pending) return false;     // settings not known yet
  return !knownDestinations().some((d) => d.id === item.destination);
}

/** «Copia su…»: the destination was deleted, the file goes to another one. */
async function copyElsewhere(item) {
  const dests = knownDestinations();
  if (!dests.length) return;
  let chosen = dests[0].id;
  const list = h("div", { class: "choices" }, dests.map((d, i) => h("label", { class: "check dest-choice" },
    h("input", { type: "radio", name: "copy-destination", value: d.id, checked: i === 0,
      onchange: () => { chosen = d.id; } }),
    destBadge(d),
    h("span", { class: "dest-choice-text" }, h("strong", { text: d.name }),
      h("span", { class: "path muted", text: destSummary(d) })))));
  const ok = await ctx.dialog({ title: "Copia su…", body: [
    h("p", { class: "muted", text: `La destinazione «${item.destination_name}» non esiste più: scegli dove copiare «${item.pack.filename}».` }),
    list,
  ], buttons: [{ label: "Annulla", value: false }, { label: "Copia", kind: "primary", value: true }] });
  if (!ok) return;
  await post(`/api/downloads/${encodeURIComponent(item.id)}/destination`, { destination: chosen });
}

async function run(act, item) {
  try {
    if (act === "stop") await post(`/api/downloads/${encodeURIComponent(item.id)}/stop`);
    else if ((act === "resume" || act === "retry") && destinationGone(item)) await copyElsewhere(item);
    else if (act === "resume" || act === "retry") await post(`/api/downloads/${encodeURIComponent(item.id)}/resume`);
    else if (act === "remove" || act === "delete" || act === "delete-local") {
      await post(`/api/downloads/${encodeURIComponent(item.id)}/remove`,
        { delete_partial: act === "delete", delete_local: act === "delete-local" });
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

async function confirmDeleteLocal(item) {
  const ok = await ctx.confirmDialog("Eliminare il file scaricato?",
    `«${item.pack.filename}» è completo ma non è stato copiato su ${item.destination_name}: quello sul disco locale è l'unico esemplare. Viene tolto dalla coda e cancellato. Non si può annullare.`,
    "Rimuovi ed elimina file locale", true);
  if (ok) run("delete-local", item);
}

async function removeAsk(item) {
  const buttons = [{ label: "Annulla", value: null }, { label: "Rimuovi", kind: "primary", value: "remove" }];
  if (item.copy_pending) {
    if (canDeleteLocal(item)) buttons.splice(1, 0, { label: "Rimuovi ed elimina file locale", kind: "danger", value: "delete-local" });
  } else if (item.state_key !== "done") {
    buttons.splice(1, 0, { label: "Rimuovi ed elimina file parziale", kind: "danger", value: "delete" });
  }
  const keeps = item.copy_pending ? "lascia sul disco locale il file scaricato, che non verrà più copiato."
    : "lascia sul disco quanto già scaricato.";
  const choice = await ctx.dialog({ title: "Rimuovere il download?", body: [
    h("p", { class: "path", text: item.pack.filename }),
    h("p", { class: "muted", text: `«Rimuovi» toglie il download dalla coda e ${keeps}` }),
  ], buttons });
  if (choice === "delete") confirmDelete(item);
  else if (choice === "delete-local") confirmDeleteLocal(item);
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
      else if (b.dataset.act === "delete-local") confirmDeleteLocal(it);
      else run(b.dataset.act, it);
    });
  }
  $("sources-close").addEventListener("click", closeSheet);
  $("sources-backdrop").addEventListener("click", closeSheet);
  $("sources-panel").setAttribute("tabindex", "-1");
  renderAll();
}

