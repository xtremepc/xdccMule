// DOM helpers. Every string from the network goes through textContent / setAttribute:
// this file never parses HTML.

export const $ = (id) => document.getElementById(id);

/** Element with properties and children; strings become text nodes. */
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k === "dataset") Object.assign(el.dataset, v);
      else if (/^on/i.test(k)) {
        // handlers only as functions: an on* attribute would be inline code
        if (typeof v !== "function") throw new TypeError(`attributo non consentito: ${k}`);
        el.addEventListener(k.slice(2), v);
      }
      else if (k === "checked" || k === "disabled" || k === "value" || k === "hidden" || k === "selected") el[k] = v;
      else el.setAttribute(k, v === true ? "" : String(v));
    }
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    if (Array.isArray(c)) append(el, c);
    else el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

export function setText(el, text) {
  const t = text === null || text === undefined ? "" : String(text);
  if (el.textContent !== t) el.textContent = t;
}

// UI name (or file kind) -> PNG served from /icons
const ICONS = {
  news: "news", search: "search", download: "download", archive: "database", log: "todo_list",
  settings: "settings", stop: "cancel", refresh: "refresh", folder: "opened_folder",
  video: "video_file", audio: "audio_file", archive_kind: "package", document: "document",
  program: "command_line", other: "file",
};

export function iconFile(name) {
  return ICONS[name] || "file";
}

export function icon(name, size = 20, cls = "ico") {
  const f = iconFile(name);
  return h("img", { class: cls, src: `/icons/${f}.png`, srcset: `/icons/${f}@2x.png 2x`,
    alt: "", width: size, height: size, loading: "lazy", decoding: "async" });
}

export function kindIcon(kind, size = 20) {
  return icon(kind === "archive" ? "archive_kind" : (ICONS[kind] ? kind : "other"), size, "ico kind");
}

/** A link only for http(s) addresses; anything else is shown as plain text. */
export function linkOrText(url, cls) {
  let ok = false;
  try {
    const u = new URL(url);
    ok = u.protocol === "http:" || u.protocol === "https:";
  } catch (e) {
    ok = false;
  }
  if (!ok) return h("span", { class: cls, text: url || "" });
  return h("a", { class: cls, href: url, target: "_blank", rel: "noopener noreferrer", text: url });
}

// same rules as core/formatting.file_kind
const EXT = {
  video: "mkv avi mp4 m4v mov wmv mpg mpeg ts", audio: "mp3 flac aac ogg m4a wav",
  archive: "rar zip 7z tar gz tgz bz2 xz", document: "pdf epub mobi azw3 cbr cbz doc docx txt srt",
  program: "exe dmg apk iso pkg msi",
};
const KIND = {};
for (const [k, list] of Object.entries(EXT)) for (const e of list.split(" ")) KIND[e] = k;

export function fileKind(name) {
  const n = String(name || "").trim().toLowerCase();
  if (/\.(r\d{2,3}|part\d+\.rar)$/.test(n)) return "archive";
  const dot = n.lastIndexOf(".");
  return dot < 0 ? "other" : (KIND[n.slice(dot + 1)] || "other");
}

/** Same as core/names.norm_name: lists truncate and swap spaces, dots, _ and -. */
export function normName(name) {
  let base = String(name).split(/[/\\]/).pop();
  base = base.replace(/[\x00-\x1f\x7f:*?"<>|]/g, "").split("..").join("");
  base = base.replace(/^[ .]+|[ .]+$/g, "") || "file";
  return base.toLowerCase().replace(/[\s._-]+/g, " ").trim();
}

export function plural(n, one, many) {
  return n === 1 ? `1 ${one}` : `${n} ${many}`;
}

export const isNarrow = () => window.matchMedia("(max-width: 899.98px)").matches;
/** Phone layout or a touch screen (tablet): one tap acts, no double click. */
export const isTouch = () => isNarrow() || window.matchMedia("(pointer: coarse)").matches;

// ---------------------------------------------------------------------- destinations
export const DEST_KINDS = { local: "Questo computer", smb: "SMB", sftp: "SFTP", ftp: "FTP" };
export const DEST_PORTS = { smb: 445, sftp: 22, ftp: 21 };

/** Where a destination copies to, without user or password: "smb://nas/Film/xdcc". */
export function destSummary(d) {
  if (d.kind === "local") return d.path || "";
  const scheme = d.kind === "ftp" && d.ftps ? "ftps" : d.kind;
  const port = d.port && d.port !== DEST_PORTS[d.kind] ? `:${d.port}` : "";
  const parts = [d.kind === "smb" ? d.share : "", d.path]
    .map((s) => String(s || "").replace(/^[/\\]+|[/\\]+$/g, "")).filter(Boolean);
  return `${scheme}://${d.host}${port}${parts.length ? "/" + parts.join("/") : ""}`;
}

/** The kind of a destination: the folder icon for this computer, a tag for the others. */
export function destBadge(d) {
  if (d.kind === "local") return h("span", { class: "dkind k-local", title: DEST_KINDS.local }, icon("folder", 20));
  return h("span", { class: `dkind k-${d.kind}`, text: DEST_KINDS[d.kind] || d.kind });
}
