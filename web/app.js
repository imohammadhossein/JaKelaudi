// ---- helpers -----------------------------------------------------------------------------
const $app = document.getElementById("app");

function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k in el && !k.startsWith("aria") && k !== "list") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}

async function api(method, path, body) {
  const r = await fetch("/api" + path, {
    method, headers: { "x-jak": "1", ...(body ? { "content-type": "application/json" } : {}) },
    body: body && JSON.stringify(body),
  });
  if (!r.ok) {
    const detail = (await r.json().catch(() => ({}))).detail;
    if (r.status === 401 && state.user) { state.user = null; boot(); }
    throw new Error(typeof detail === "string" ? detail : `The server answered ${r.status}.`);
  }
  return r;
}
const get = (p) => api("GET", p).then((r) => r.json());
const post = (p, b = {}) => api("POST", p, b).then((r) => r.json());
const patch = (p, b) => api("PATCH", p, b).then((r) => r.json());

DOMPurify.addHook("afterSanitizeAttributes", (n) => {
  if (n.tagName === "A") { n.target = "_blank"; n.rel = "noopener noreferrer"; }
});
function md(text) {
  const el = h("div", { class: "md", dir: "auto", innerHTML: DOMPurify.sanitize(marked.parse(text, { breaks: true }), { FORBID_TAGS: ["style", "form", "input", "img"] }) });
  // Each block takes its own direction, so Persian or Arabic reads right to left next to English; code stays left to right.
  el.querySelectorAll("p, ul, ol, li, h1, h2, h3, h4, h5, h6, blockquote, table, th, td").forEach((b) => b.setAttribute("dir", "auto"));
  el.querySelectorAll("pre").forEach((b) => b.setAttribute("dir", "ltr"));
  return el;
}

const base = (p) => (p || "").replace(/\/+$/, "").split("/").pop();
const share = (n) => (n > 0 && n < 0.05 ? "<0.1%" : num(n) + "%");
const bytes = (n) => (n < 1e6 ? `${Math.max(1, Math.round(n / 1e3))} KB` : `${(n / 1e6).toFixed(1)} MB`);
const num = (n) => n.toFixed(1).replace(/\.0$/, "");
function when(ts) {
  const d = new Date(ts * 1000), time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? time : `${d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })}, ${time}`;
}

// ---- icons: line drawings on a 24×24 grid ------------------------------------------------
const ICONS = {
  plus: "M12 5v14M5 12h14",
  clip: "M20.5 11.6l-8.2 8.2a5.1 5.1 0 0 1-7.2-7.2l8.6-8.6a3.4 3.4 0 0 1 4.8 4.8l-8.6 8.6a1.7 1.7 0 0 1-2.4-2.4l7.9-7.9",
  spark: "M12 3.5l1.8 5 5 1.8-5 1.8-1.8 5-1.8-5-5-1.8 5-1.8zM18.5 15.5l.75 1.75 1.75.75-1.75.75-.75 1.75-.75-1.75L16 18l1.75-.75z",
  up: "M12 19V5.5M6.5 11l5.5-5.5 5.5 5.5",
  stop: "M7.5 7.5h9v9h-9z",
  chev: "M6.5 9.5l5.5 5.5 5.5-5.5",
  folder: "M3.5 7.5a2 2 0 0 1 2-2h3.6l2 2.2h7.4a2 2 0 0 1 2 2v7.3a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z",
  newFolder: "M3.5 7.5a2 2 0 0 1 2-2h3.6l2 2.2h7.4a2 2 0 0 1 2 2v7.3a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2zM12 11v5M9.5 13.5h5",
  pen: "M4.5 19.5h4l10.3-10.3a2.1 2.1 0 0 0-3-3L5.5 16.5zM14.5 7.5l2 2",
  trash: "M4.5 7h15M10 11v5.5M14 11v5.5M6.5 7l.9 11.1a2 2 0 0 0 2 1.9h5.2a2 2 0 0 0 2-1.9L17.5 7M9.5 7V5a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1v2",
  menu: "M4 7h16M4 12h16M4 17h10",
  sliders: "M4 7.5h8M16 7.5h4M4 16.5h3M11 16.5h9M14 5.5v4M9 14.5v4",
  out: "M14.5 4.5h3a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2h-3M10 16.5L5.5 12 10 7.5M5.5 12h10",
  x: "M6.5 6.5l11 11M17.5 6.5l-11 11",
  home: "M4.5 10.5L12 4.5l7.5 6V19a1 1 0 0 1-1 1H15v-5.5H9V20H5.5a1 1 0 0 1-1-1z",
  back: "M14.5 6.5L9 12l5.5 5.5",
  chat: "M20 11.5c0 4.1-3.6 7.5-8 7.5a8.6 8.6 0 0 1-3.3-.65L4 19.5l1.3-3.7A7.2 7.2 0 0 1 4 11.5C4 7.4 7.6 4 12 4s8 3.4 8 7.5z",
  code: "M9 7.5L4.5 12 9 16.5M15 7.5l4.5 4.5-4.5 4.5",
  sun: "M12 8.5a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7zM12 3v1.8M12 19.2V21M5.6 5.6l1.3 1.3M17.1 17.1l1.3 1.3M3 12h1.8M19.2 12H21M5.6 18.4l1.3-1.3M17.1 6.9l1.3-1.3",
  moon: "M19.5 14.6A7.6 7.6 0 0 1 9.4 4.5a7.6 7.6 0 1 0 10.1 10.1z",
  auto: "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17zM12 3.5v17",
  check: "M5 12.5l4.5 4.5L19 7.5",
  shield: "M12 3.5l7 2.6v5.4c0 4.4-2.9 8-7 9.5-4.1-1.5-7-5.1-7-9.5V6.1zM8.8 12.2l2.2 2.2 4.2-4.4",
  download: "M12 4.5v10M7.5 10.5l4.5 4.5 4.5-4.5M5 19.5h14",
  tools: "M4.5 7.5h8M17 7.5h2.5M4.5 16.5h2.5M11.5 16.5h8M14.75 5.25a2.25 2.25 0 1 1 0 4.5 2.25 2.25 0 0 1 0-4.5zM9.25 14.25a2.25 2.25 0 1 1 0 4.5 2.25 2.25 0 0 1 0-4.5z",
  server: "M5.5 4.5h13a1.5 1.5 0 0 1 1.5 1.5v3a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 9V6a1.5 1.5 0 0 1 1.5-1.5zM5.5 13.5h13a1.5 1.5 0 0 1 1.5 1.5v3a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18v-3a1.5 1.5 0 0 1 1.5-1.5zM7.5 7.5h.01M7.5 16.5h.01",
  key: "M14.5 9.5a4 4 0 1 1-3 3.9L4.5 20.5H3.5v-3l7-7a4 4 0 0 1 4-1zM16 8h.01",
  plug: "M9 3.5v4M15 3.5v4M6.5 7.5h11v3a5.5 5.5 0 0 1-11 0zM12 16v4.5",
};
function icon(name, cls) {
  const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg"), path = document.createElementNS(NS, "path");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("class", cls ? "ic " + cls : "ic");
  path.setAttribute("d", ICONS[name]); svg.append(path);
  return svg;
}

// ---- state -------------------------------------------------------------------------------
const WINDOWS = { five_hour: "5-hour", seven_day: "Weekly" };
const SECTIONS = { chat: { tab: "Chat", icon: "chat", list: "Chats", fresh: "New chat", title: "New chat" }, code: { tab: "Coding", icon: "code", list: "Coding sessions", fresh: "New session", title: "New session" } };
const state = {
  user: null, sessions: [], home: "", limits: null,
  section: localStorage.getItem("jak-section") === "chat" ? "chat" : "code",  // which list the sidebar shows
  open: null,          // the open session row, or null for one that is not created yet
  newModel: "auto",    // the model a not-yet-created session will use
  messages: new Map(), live: { text: "", thinking: "" }, commands: [],
  thinking: null,      // when Claude started the reasoning it is streaming now
  thoughts: null,      // the panel that gathers this turn's reasoning (thoughtPanel)
  tools: {}, basics: {},  // per kind of session: the groups of tools, and the commands to show before Claude runs
  newOff: [],          // groups of tools switched off for a not-yet-created session
  helper: null,        // the light models behind the rewrites, Auto, translations and the reviewer
  drafts: {}, files: {},  // per session: message box text and attachments
  flipped: new Set(),  // translated replies shown as Claude wrote them, in English
  connected: false,    // the open session on another server has its SSH connection
  sshKeys: new Map(),  // SSH keys opened on this page, by their public key: they sign logins to other servers
  remoteFolder: "",    // the open session's folder on the other server, once connected
};
const ui = {};         // long-lived elements
const catalog = () => state.limits?.catalog || [];
const kindOf = (s) => (s?.kind === "chat" ? "chat" : "code");
const inChat = () => (state.open ? kindOf(state.open) : state.section) === "chat";
const defaultModel = (section) => (section === "chat" ? state.chatModel : state.codeModel) || "auto";

// ---- theme: follows the system unless the person picks light or dark ---------------------
const THEMES = { system: "Auto", light: "Light", dark: "Dark" }, THEME_ICONS = { system: "auto", light: "sun", dark: "moon" };
const theme = () => localStorage.getItem("jak-theme") || "system";
function setTheme(value) {
  if (value === "system") localStorage.removeItem("jak-theme"); else localStorage.setItem("jak-theme", value);
  applyTheme();
}
function applyTheme() {
  const v = theme();
  if (v === "system") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = v;
  document.querySelectorAll(".theme-btn").forEach((b) => { b.replaceChildren(icon(THEME_ICONS[v]), THEMES[v]); b.title = "Theme: " + { system: "follows your system", light: "light", dark: "dark" }[v] + ". Click to switch."; b.ariaLabel = b.title; });
  document.querySelectorAll(".theme-opt").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
}
const nextTheme = () => setTheme({ system: "light", light: "dark", dark: "system" }[theme()]);
const themeButton = () => h("button", { class: "btn quiet theme-btn", type: "button", onclick: nextTheme }, icon(THEME_ICONS[theme()]), THEMES[theme()]);
const modelName = (v) => (v === "auto" ? "Auto" : catalog().find((m) => m.value === v)?.name || v || "Auto");
// The server counts in shares of the whole plan. Each account sees its own share as 100%: one allowed 20% of the plan
// that has used 5% of it sees 25% used and 75% left.
const capOf = (w) => state.limits?.windows?.[w]?.cap;
const ownPart = (w, x) => { const cap = capOf(w); return cap > 0 ? Math.min(100, Math.max(0, ((x || 0) / cap) * 100)) : 0; };
const own = (w, x) => share(capOf(w) > 0 ? ownPart(w, x) : x || 0);

// ---- sign-in -----------------------------------------------------------------------------
async function boot() {
  state.user = (await get("/me")).user;
  if (!state.user) return gate();
  build();
  connect();
  await loadSessions();
  await route();
}

// Where the SSH key usually is. The visitor's own system comes first and open.
function keyPlaces(hint = true) {
  const ua = navigator.userAgent, c = (t) => h("code", {}, t);
  const phone = /Android|iPhone|iPad/.test(ua) || (/Mac/.test(ua) && navigator.maxTouchPoints > 1);
  const mine = phone ? "Phone or tablet" : /Windows/.test(ua) ? "Windows" : /Mac/.test(ua) ? "macOS" : "Linux";
  const places = {
    Windows: ["Click Choose File, paste ", c("%USERPROFILE%\\.ssh"), " into the “File name” box and press Enter. Pick ", c("id_ed25519"), " or ", c("id_rsa"), ", not the one ending in .pub. The full path is ", c("C:\\Users\\YourName\\.ssh"), "."],
    macOS: ["Click Choose File, press Cmd+Shift+G, type ", c("~/.ssh"), " and press Return. Pick ", c("id_ed25519"), " or ", c("id_rsa"), ", not the one ending in .pub."],
    Linux: ["Click Choose File and press Ctrl+H to show hidden folders, then open ", c(".ssh"), " in your home folder. Pick ", c("id_ed25519"), " or ", c("id_rsa"), ", not the one ending in .pub."],
    "Phone or tablet": ["Phones have no standard place for SSH keys. Choose the key file if you saved it here, or use “Sign with a command” and run it in your SSH app."],
  };
  return h("div", { class: "places" }, hint && h("span", { class: "hint" }, "Where is my key? It stays on this device."),
    Object.keys(places).sort((a, b) => (b === mine) - (a === mine)).map((os) => h("details", { open: os === mine }, h("summary", {}, os), h("p", {}, ...places[os]))));
}

// Sign-in takes the password and the SSH key: the server sends a one-time text and this page signs it.
// The key itself is never sent. At the first sign-in the person chooses the password.
function gate() {
  state.user = null; socket?.close();
  let key = null, asked = null, manual = false;
  const err = h("p", { class: "error", role: "alert" });
  const field = (label, props, hint) => { const input = h("input", { required: true, ...props }); return [input, h("label", { class: "field" }, label, input, hint && h("span", { class: "hint" }, hint))]; };
  const [name, nameRow] = field("Name", { autocomplete: "username", autocapitalize: "none", spellcheck: false });
  const [pw, pwRow] = field("Password", { type: "password", autocomplete: "current-password" }, "First time here? Choose one now, with at least 10 characters.");
  const [again, againRow] = field("Repeat the password", { type: "password", autocomplete: "new-password", required: false });
  againRow.hidden = true;
  const [file, fileRow] = field("SSH private key", { type: "file", onchange: pick });
  const places = keyPlaces();
  const [phrase, phraseRow] = field("Key passphrase", { type: "password", autocomplete: "off", required: false }, "Opens the key on this device. It is not sent.");
  phraseRow.hidden = true;
  const command = h("pre", { class: "block" });
  const pasted = h("textarea", { rows: 5, spellcheck: false, placeholder: "-----BEGIN SSH SIGNATURE-----", "aria-label": "Signature" });
  const byHand = h("div", { class: "stack", hidden: true }, h("p", { class: "hint" }, "Run this where your key is, then paste everything it prints. It works for five minutes. On Windows, use Git Bash."), command, pasted);
  const swap = h("button", { class: "btn quiet", type: "button", onclick: toggle }, "Sign with a command");
  const btn = h("button", { class: "btn primary" }, "Sign in");
  const lead = h("p", { class: "lead" }, "Sign in with your password and your SSH key.");

  async function pick() {
    err.textContent = ""; key = null; phraseRow.hidden = true;
    if (!file.files[0]) return;
    try {
      const { readKey } = await import("./sshkey.js");
      key = readKey(await file.files[0].slice(0, 100000).text());
      phraseRow.hidden = !key.encrypted; if (key.encrypted) phrase.focus();
    } catch (x) { err.textContent = x.message; }
  }
  const ask = () => post("/login/start", { name: name.value.trim() });
  async function toggle() {
    err.textContent = "";
    try {
      if (!manual) { asked = await ask(); command.textContent = `printf '%s' '${asked.text}' | ssh-keygen -Y sign -n ${asked.namespace} -f ~/.ssh/id_ed25519`; pasted.value = ""; }
      manual = !manual;
      byHand.hidden = !manual; fileRow.hidden = places.hidden = manual; file.required = !manual; phraseRow.hidden = manual || !key?.encrypted;
      swap.textContent = manual ? "Choose a key file" : "Sign with a command";
    } catch (x) { err.textContent = x.message; }
  }
  async function submit(e) {
    e.preventDefault(); err.textContent = "";
    if (!manual && !key) { err.textContent = "Choose your SSH private key first."; return; }
    btn.disabled = true; const label = btn.textContent;
    try {
      let signature = pasted.value;
      if (!manual) {
        btn.textContent = "Opening your key…";
        asked = await ask();
        await new Promise((r) => setTimeout(r, 30));  // let the label show: opening a protected key takes a moment
        const { sign } = await import("./sshkey.js");
        signature = await sign(key, phrase.value, asked.text, asked.namespace);
      }
      const r = await post("/login", { name: name.value.trim(), password: pw.value, id: asked.id, signature, ...(againRow.hidden ? {} : { repeat: again.value }) });
      if (!r.first) return boot();
      againRow.hidden = false; again.required = true; again.focus();
      lead.textContent = "This is your first sign-in. Repeat the password to set it.";
      if (manual) { manual = false; await toggle(); err.textContent = "Run the new command and paste again."; }
    } catch (x) {
      err.textContent = x.message;
      if (manual) { manual = false; await toggle(); err.textContent = `${x.message} Run the new command and paste again.`; }  // each text works once
    }
    btn.disabled = false; btn.textContent = label;
  }
  const form = h("form", { onsubmit: submit }, h("div", { class: "brand" }, h("img", { src: "icon.svg", alt: "" }), "JaKelaudi"), lead, nameRow, pwRow, againRow, fileRow, phraseRow, places, byHand, err, btn, swap, themeButton());
  $app.replaceChildren(h("main", { class: "gate" }, form));
  name.focus();
}

// ---- live events -------------------------------------------------------------------------
let socket, retry = 0;
function connect() {
  socket?.close();
  const ws = socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => {
    if (retry) { loadSessions(); if (state.open) loadMessages(); }  // catch up on what was missed
    retry = 0; ui.offline.hidden = true;
  };
  ws.onmessage = (e) => onEvent(JSON.parse(e.data));
  ws.onclose = () => {
    if (ws !== socket || !state.user) return;
    ui.offline.hidden = false;
    setTimeout(() => ws === socket && state.user && connect(), Math.min(1000 * 2 ** retry++, 15000));
  };
}

function onEvent(e) {
  if (e.t === "limits") {
    const caps = (l) => JSON.stringify(Object.values(l?.windows || {}).map((v) => v.cap));
    const changed = caps(state.limits) !== caps(e.limits);
    state.limits = e.limits; drawLimits(); drawModel();
    if (changed) for (const { m } of state.messages.values()) if (m.type === "turn") putMessage(m);  // they are shown as shares of the cap
    return;
  }
  if (e.t === "signed_out") { state.user = null; boot(); return; }
  if (e.t === "session") {
    const i = state.sessions.findIndex((s) => s.id === e.sid);
    if (i < 0) state.sessions.unshift(e.session); else state.sessions[i] = e.session;
    drawLists();
    if (state.open?.id === e.sid) { state.open = e.session; if (e.session.status !== "running") state.thinking = null; drawHead(); drawFoot(); drawTools(); drawLive(); }
    return;
  }
  if (e.t === "ssh_sign") { signLogin(e); return; }  // whichever session asks: the key may be open on this page
  if (e.t === "message" && e.message.type === "ssh" && e.message.kind === "key" && e.message.state === "waiting") autoKey(e.sid, e.message);
  if (e.t === "deleted") {
    state.sessions = state.sessions.filter((s) => s.id !== e.sid); drawLists();
    if (state.open?.id === e.sid) location.hash = "";
    return;
  }
  if (state.open?.id !== e.sid) return;
  if (e.t === "commands") state.commands = e.commands;
  if (e.t === "ssh" && "connected" in e) { state.connected = e.connected; drawHead(); }
  if (e.t === "choosing") { state.choosing = true; drawLive(); }
  if (e.t === "thinking") { state.thinking = Date.now(); state.live.thinking = ""; keepBottom(() => thoughtPanel()); scheduleLive(); }
  if (e.t === "delta") { if (e.kind === "text") state.thinking = null; state.live[e.kind] += e.text; scheduleLive(); }
  if (e.t === "message") {
    const fresh = !state.messages.has(e.message.id);  // not an update to one shown already
    if (fresh && e.message.type !== "user") state.choosing = false;
    if (fresh && e.message.type in state.live) state.live[e.message.type] = "";
    if (fresh && e.message.type === "thinking") state.thinking = null;
    if (fresh && ["tool", "turn"].includes(e.message.type)) { state.live = { text: "", thinking: "" }; state.thinking = null; }
    keepBottom(() => { putMessage(e.message, true); drawLive(); });
  }
}

// ---- frame -------------------------------------------------------------------------------
function build() {
  ui.lists = h("nav", { class: "lists", "aria-label": "Conversations" });
  ui.limits = h("div", { class: "limits" });
  ui.offline = h("div", { class: "banner", hidden: true }, "Connection lost. Reconnecting…");
  ui.banner = h("div", { class: "banner", hidden: true });
  ui.head = h("header", { class: "head" });
  ui.col = h("div", { class: "col" });
  ui.live = h("div", { class: "col", style: "margin-top:14px" });
  ui.scroll = h("div", { class: "scroll" }, ui.col, ui.live);
  ui.foot = h("div", { class: "foot" });
  ui.shell = h("div", { class: "shell" },
    h("aside", { class: "side" },
      h("div", { class: "side-top" },
        h("div", { class: "brand" }, h("img", { src: "icon.svg", alt: "" }), "JaKelaudi"),
        ui.tabs = h("div", { class: "tabs", role: "tablist", "aria-label": "Section" }),
        ui.fresh = h("button", { class: "btn fresh", onclick: fresh })),
      ui.lists, ui.limits,
      state.user.role === "owner" && h("div", { class: "side-foot" }, h("button", { class: "btn quiet", onclick: openSettings }, icon("sliders"), "Settings"))),
    h("button", { class: "shade", "aria-label": "Close menu", onclick: () => ui.shell.classList.remove("open") }),
    h("main", { class: "main", ondragover: (e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); ui.foot.classList.add("drop"); } },
      ondragleave: (e) => { if (!e.currentTarget.contains(e.relatedTarget)) ui.foot.classList.remove("drop"); },
      ondrop: (e) => { ui.foot.classList.remove("drop"); if (e.dataTransfer.files.length) { e.preventDefault(); addFiles(e.dataTransfer.files); } } }, ui.offline, ui.banner, ui.head, ui.scroll, ui.foot));
  buildProfile();
  $app.replaceChildren(ui.shell);
  drawLimits();
}

// ---- profile: top right, with the theme and signing out ----------------------------------
const initials = (name) => (name || "?").split(/[\s._-]+/).filter(Boolean).slice(0, 2).map((w) => [...w][0].toUpperCase()).join("") || "?";
function buildProfile() {
  const u = state.user, avatar = () => h("span", { class: "avatar", "aria-hidden": "true" }, initials(u.name));
  ui.profileBtn = h("button", { class: "btn quiet profile-btn", "aria-haspopup": "true", "aria-expanded": "false", "aria-label": `Profile: ${u.name}`, onclick: () => toggleProfile() },
    avatar(), h("span", { class: "pname" }, u.name), icon("chev"));
  ui.profileMenu = h("div", { class: "pmenu", role: "group", "aria-label": "Profile", hidden: true },
    h("div", { class: "pwho" }, avatar(), h("div", { class: "txt" }, h("span", { class: "name" }, u.name), h("span", { class: "sub" }, `${u.role === "owner" ? "Owner" : "Member"} · ${u.user}`))),
    h("div", { class: "pgroup" }, h("span", { class: "hint" }, "Appearance"),
      h("div", { class: "seg", role: "group", "aria-label": "Theme" }, Object.entries(THEMES).map(([v, label]) =>
        h("button", { type: "button", class: "theme-opt", "data-v": v, "aria-pressed": String(theme() === v), onclick: () => setTheme(v) }, icon(THEME_ICONS[v]), label)))),
    ui.install = h("div", { class: "pgroup", hidden: true }),
    h("button", { class: "btn quiet signout", onclick: signOut }, icon("out"), "Sign out"));
  ui.profile = h("div", { class: "profile" }, ui.profileBtn, ui.profileMenu);
  drawInstall();
}

// ---- installing the page as an app -------------------------------------------------------
// Chrome and Edge offer their own install prompt; Safari on iPhone and iPad installs from the Share menu.
let installPrompt = null;
const installed = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
const appleMobile = () => /iPhone|iPad/.test(navigator.userAgent) || (/Mac/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
function drawInstall() {
  if (!ui.install) return;
  const offer = !installed() && (installPrompt || appleMobile());
  ui.install.hidden = !offer;
  if (!offer) return ui.install.replaceChildren();
  ui.install.replaceChildren(h("span", { class: "hint" }, "App"), installPrompt
    ? h("button", { class: "btn quiet install", type: "button", onclick: install }, icon("download"), "Install JaKelaudi")
    : h("p", { class: "hint" }, "To install it, tap Share, then “Add to Home Screen”."));
}
async function install() {
  const p = installPrompt;
  if (!p) return;
  installPrompt = null; drawInstall(); toggleProfile(false);
  await p.prompt();
}
addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installPrompt = e; drawInstall(); });
addEventListener("appinstalled", () => { installPrompt = null; drawInstall(); });
if ("serviceWorker" in navigator && isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
function toggleProfile(open = ui.profileMenu.hidden) {
  ui.profileMenu.hidden = !open; ui.profileBtn.setAttribute("aria-expanded", String(open));
  if (open) ui.profileMenu.querySelector("[aria-pressed=true]")?.focus();
}
async function signOut() { await post("/logout").catch(() => {}); state.user = null; location.hash = ""; boot(); }
addEventListener("pointerdown", (e) => { if (ui.profileMenu && !ui.profileMenu.hidden && !ui.profile.contains(e.target)) toggleProfile(false); });
addEventListener("keydown", (e) => { if (e.key === "Escape" && ui.profileMenu && !ui.profileMenu.hidden) { toggleProfile(false); ui.profileBtn.focus(); } });

async function loadSessions() {
  const r = await get("/sessions");
  state.sessions = r.sessions; state.home = r.home; state.codeModel = r.code_model; state.chatModel = r.chat_model; state.helper = r.helper; state.tools = r.tools; state.basics = r.commands;
  if (!state.open) state.newModel = defaultModel(state.section);
  drawLists();
}

function showSection(section) {
  if (state.section !== section) { state.section = section; localStorage.setItem("jak-section", section); }
  if (!ui.tabs) return;
  ui.tabs.replaceChildren(...Object.entries(SECTIONS).map(([k, v]) => {
    const busy = state.sessions.some((s) => kindOf(s) === k && s.status === "waiting");
    return h("button", { role: "tab", "aria-selected": String(k === section), onclick: () => pickSection(k) }, icon(v.icon), v.tab, busy && h("span", { class: "dot waiting", title: "Something waits for you here" }));
  }));
  ui.fresh.replaceChildren(icon("plus"), SECTIONS[section].fresh);
}
// A tab shows its list; with nothing of that kind open, the page offers a new one there.
function pickSection(section) {
  if (section === state.section) return;
  showSection(section);
  if (state.open) drawLists(); else route();
}

function drawLists() {
  showSection(state.section);
  const rows = state.sessions.filter((s) => kindOf(s) === state.section).sort((a, b) => b.updated - a.updated);
  ui.lists.replaceChildren(h("h2", {}, SECTIONS[state.section].list), ...(rows.length ? rows.map((s) =>
    h("button", { class: "item", "aria-current": String(s.id === state.open?.id), onclick: () => { location.hash = s.id; ui.shell.classList.remove("open"); } },
      h("span", { class: "dot " + s.status, title: { running: "Working", waiting: "Waiting for you", idle: "Idle" }[s.status] }),
      h("span", { class: "txt" }, h("span", { class: "name", dir: "auto" }, s.title || "Untitled"),
        h("span", { class: "sub" }, s.status === "waiting" ? "Waiting for your answer" : kindOf(s) === "chat" ? when(s.updated) : remoteOf(s) ? targetName(remoteOf(s)) : base(s.cwd)))))
    : [h("p", { class: "none" }, "None yet")]));
}

function drawLimits() {
  if (!ui.limits || !state.user) return;
  const l = state.limits, rows = Object.entries(l?.windows || {});
  const out = l?.account.signed_in === false, boss = state.user.role === "owner";
  const notes = [];
  if (out) notes.push(boss ? ["Claude is not signed in on the server. Run deploy/claude-login.sh there, then ", h("button", { class: "btn", onclick: (e) => refreshLimits(e.target) }, "Check again")] : ["Claude is not available yet. Ask the owner."]);
  if (l?.accounts_error) notes.push([`The accounts file has a mistake, so its last good version is in use. ${l.accounts_error}`]);
  ui.banner.hidden = !notes.length;
  ui.banner.replaceChildren(...notes.map((n) => h("div", {}, ...n)));
  // How much of this account's own share is left; the reset time shows when it runs low.
  ui.limits.replaceChildren(...(rows.length ? rows.map(([w, v]) => {
    const left = ownPart(w, v.left), resets = v.resets && v.resets * 1000 > Date.now() ? `Resets ${when(v.resets)}` : "";
    return h("div", { class: "meter" + (left <= 0 ? " out" : left < 20 ? " low" : ""), title: resets || null },
      h("div", { class: "row" }, h("span", {}, WINDOWS[w]), h("b", {}, `${share(left)} left`)),
      h("div", { class: "bar", role: "img", "aria-label": `${share(left)} of your ${WINDOWS[w].toLowerCase()} limit left` }, h("i", { style: `width:${left}%` })),
      left < 20 && resets && h("small", {}, resets));
  }) : [h("p", { class: "hint" }, l?.account.error || (out ? "Limits appear once Claude is signed in on the server." : l?.account.signed_in ? "This Claude account has no plan limits to share, so Claude can't be used here." : "Reading limits…"))]));
}

async function refreshLimits(btn) {
  btn.disabled = true;
  try { state.limits = await get("/limits?fresh=true"); } catch {}
  btn.disabled = false; drawLimits();
}

function fresh() {
  ui.shell.classList.remove("open");
  if (location.hash.length > 1) { history.pushState(null, "", "/"); }
  route();
}

async function route() {
  const id = location.hash.slice(1);
  state.messages = new Map(); state.live = { text: "", thinking: "" }; state.commands = []; state.choosing = false; state.thinking = null; state.thoughts = null;
  state.connected = false; state.remoteFolder = "";
  state.open = state.sessions.find((s) => s.id === id) || null;
  if (state.open) showSection(kindOf(state.open)); else state.newModel = defaultModel(state.section);
  ui.col.replaceChildren();
  drawLists(); drawHead(); drawFoot(true); drawLive(); drawEmpty();
  if (state.open) { await loadMessages(); ui.scroll.scrollTop = ui.scroll.scrollHeight; }
}
addEventListener("hashchange", () => state.user && route());

async function loadMessages() {
  const id = state.open.id;
  const r = await get("/sessions/" + id);
  if (state.open?.id !== id) return;
  state.open = r.session; state.commands = r.commands; state.connected = r.connected;
  state.messages = new Map(); state.thoughts = null; ui.col.replaceChildren();
  r.messages.forEach(putMessage);
  drawHead(); drawFoot(); drawLive(); drawEmpty();
}

// Folders are shown inside the person's projects folder; the full path is in the tooltip.
const shortPath = (p) => (p === state.home ? "Your projects" : p?.startsWith(state.home + "/") ? p.slice(state.home.length + 1) : p);

function drawHead() {
  const s = state.open;
  ui.head.replaceChildren(...[
    h("button", { class: "btn quiet icon menu-btn", title: "Menu", "aria-label": "Menu", onclick: () => ui.shell.classList.add("open") }, icon("menu")),
    h("div", { class: "what" }, h("h1", { dir: "auto" }, s?.title || SECTIONS[state.section].title),
      s?.cwd && !inChat() && (remoteOf(s)
        ? h("div", { class: "path", title: `Over SSH: ${targetName(remoteOf(s))}, folder ${state.remoteFolder || remoteOf(s).folder}` }, icon("server"), h("span", {}, `${targetName(remoteOf(s))} · ${remoteOf(s).folder}`))
        : h("div", { class: "path", title: s.cwd }, icon("folder"), h("span", {}, shortPath(s.cwd))))),
    h("div", { class: "tools" }, ...[
      remoteOf(s) && state.connected && h("button", { class: "tag", title: "Connected over SSH. Click to disconnect; the next message connects again.", onclick: () => disconnect(s) }, icon("plug"), "Connected"),
      s?.mode === "plan" && h("span", { class: "tag", title: "Claude is planning. It changes nothing while it plans." }, "Planning"),
      s && h("button", { class: "btn quiet icon", title: "Rename", "aria-label": "Rename", onclick: async () => { const t = prompt(inChat() ? "Chat name" : "Session name", s.title); if (t?.trim()) await patch("/sessions/" + s.id, { title: t }); } }, icon("pen")),
      s && h("button", { class: "btn quiet icon danger", title: "Delete", "aria-label": "Delete", onclick: async () => {
        if (confirm(inChat() ? "Delete this chat and its attachments?" : "Delete this session? The conversation and its attachments are removed. Files in the project folder stay.")) await api("DELETE", "/sessions/" + s.id);
      } }, icon("trash")),
    ].filter(Boolean)),
    ui.profile,
  ]);
}

function greeting() {
  const hour = new Date().getHours();
  return `${hour >= 5 && hour < 12 ? "Good morning" : hour >= 12 && hour < 17 ? "Good afternoon" : hour >= 17 && hour < 22 ? "Good evening" : "Hello"}, ${state.user.name}`;
}

function drawEmpty() {
  if (state.open || state.messages.size) return;
  const chat = inChat(), ssh = !chat && localStorage.getItem("jak-where") === "ssh";
  ui.col.replaceChildren(h("div", { class: "empty" },
    h("div", { class: "hello" }, icon("sun"), greeting()),
    h("h2", {}, chat ? "How can I help today?" : "What should Claude work on?"),
    h("p", {}, chat ? "Ask anything, or attach pictures and documents to talk about them. Claude can search the web; it doesn’t change any files."
      : ssh ? "Claude Code works on the server you name below, over SSH. Your browser signs the login with your SSH key, and a reviewer checks every change and command before it runs."
        : "Claude Code works in the project folder below. A reviewer checks every change and command before it runs, and anything dangerous is refused.")));
}

// ---- transcript --------------------------------------------------------------------------
function keepBottom(fn) {
  const s = ui.scroll, near = s.scrollHeight - s.scrollTop - s.clientHeight < 120;
  fn();
  if (near) s.scrollTop = s.scrollHeight;
}

function putMessage(m, arriving = false) {
  if (!state.messages.size && !state.thoughts) ui.col.replaceChildren();
  if (m.type === "thinking") return putThought(m);
  if (m.type === "turn" || (m.type === "user" && !m.queued && !state.messages.has(m.id))) endThoughts();
  const old = state.messages.get(m.id)?.el;
  const el = view(m);
  if (arriving && !old) el.classList.add("enter");  // only what just arrived fades in, not updates or a reload
  if (old?.tagName === "DETAILS" && old.open) el.open = true;
  state.messages.set(m.id, { m, el });
  if (old) old.replaceWith(el); else ui.col.append(el);
}

function view(m) {
  if (m.type === "user") {
    // The person's own words. Messages from before the quiet rewrite kept them in "original".
    return h("div", { class: "user", dir: "auto" }, m.files?.length > 0 && h("div", { class: "files" }, m.files.map((f) => chip(f))), m.original || m.text,
      m.queued && h("span", { class: "note" }, "Queued until Claude finishes"), m.unsent && h("span", { class: "note" }, "Not sent"));
  }
  if (m.type === "text") return replyView(m);
  if (m.type === "tool") return toolView(m);
  if (m.type === "ask") return m.tool === "AskUserQuestion" ? questionView(m) : askView(m);
  if (m.type === "notice") return h("div", { class: "notice " + m.level, role: "status" }, m.text);
  if (m.type === "ssh") return sshView(m);
  if (m.type === "model") return h("div", { class: "turn auto" }, icon("spark"), h("span", {}, `Auto chose ${m.name}` + (m.why ? ` · ${m.why}` : "")));
  if (m.type === "turn") {
    const t = m.seconds < 60 ? `${Math.round(m.seconds)}s` : `${Math.floor(m.seconds / 60)}m ${Math.round(m.seconds % 60)}s`;
    const u = m.used && (m.used.five_hour > 0 || m.used.seven_day > 0) && `used ${own("five_hour", m.used.five_hour)} of your 5-hour limit and ${own("seven_day", m.used.seven_day)} of your weekly limit`;
    return h("div", { class: "turn" }, !m.stopped && icon("check"), h("span", {}, [m.stopped ? `Stopped after ${t}` : `Done in ${t}`, u].filter(Boolean).join(" · ")));
  }
  return h("div");
}

const seconds = (n) => (n < 60 ? `${Math.max(1, Math.round(n))}s` : `${Math.floor(n / 60)}m ${Math.round(n % 60)}s`);

// Claude's reasoning, gathered in one panel per turn: open and scrolling along while Claude works, folded to one line
// once the turn is done.
function thoughtPanel() {
  if (state.thoughts) return state.thoughts;
  if (!state.messages.size) ui.col.replaceChildren();
  const p = { seconds: 0, count: 0, touched: false, label: h("span", {}), live: h("div", { class: "thought", hidden: true }) };
  p.body = h("div", { class: "think-body", dir: "auto", tabIndex: 0, role: "region", "aria-label": "Claude’s thinking" }, p.live);
  p.el = h("details", { class: "think" }, h("summary", { onclick: () => (p.touched = true) }, icon("spark"), p.label, icon("chev", "chev")), p.body);
  ui.col.append(p.el);
  return (state.thoughts = p);
}

function putThought(m) {
  if (state.messages.has(m.id)) return;
  const p = thoughtPanel();
  p.count++; p.seconds += m.seconds || 0;
  if (m.text) p.live.before(h("div", { class: "thought" }, md(m.text)));
  state.messages.set(m.id, { m, el: p.el });
  drawThoughts("");
}

function drawThoughts(live) {
  const p = state.thoughts;
  if (!p) return;
  const end = p.body.scrollHeight - p.body.scrollTop - p.body.clientHeight < 40;  // reading further up isn't interrupted
  p.live.hidden = !live.trim();
  p.live.replaceChildren(...(live.trim() ? [md(live)] : []));
  p.el.classList.toggle("bare", p.body.children.length === 1 && p.live.hidden);  // it thought, but there is no text
  if (!p.touched) p.el.open = state.open?.status === "running" && !p.el.classList.contains("bare");
  thoughtLabel();
  if (end) p.body.scrollTop = p.body.scrollHeight;
}

function thoughtLabel() {
  const p = state.thoughts, now = state.thinking;
  if (!p) return;
  const spent = p.seconds + (now ? (Date.now() - now) / 1000 : 0);
  p.label.className = now ? "shimmer" : "";
  p.label.textContent = now ? `Thinking · ${seconds(spent)}` : (p.seconds ? `Thought for ${seconds(spent)}` : "Thoughts") + (p.count > 1 ? ` · ${p.count} steps` : "");
}
setInterval(() => { if (state.thinking) thoughtLabel(); }, 1000);

function endThoughts() {
  const p = state.thoughts;
  if (!p) return;
  state.thinking = null;
  drawThoughts("");
  if (!p.touched) p.el.open = false;
  if (!p.count) p.el.remove();  // stopped before a thought was finished
  state.thoughts = null;
}

// A reply is shown in the language the person writes, once translated; the English is a click away.
function replyView(m) {
  const english = !m.translated || state.flipped.has(m.id);
  return h("div", { class: "reply" }, md(english ? m.text : m.translated),
    m.translated ? h("div", { class: "trans" }, h("button", { class: "flip", type: "button", onclick: () => flip(m) }, english ? `Show in ${m.lang}` : "Show Claude’s English"))
      : m.translating ? h("div", { class: "trans" }, h("span", { class: "dot running" }), `Translating into ${m.translating}…`)
        : m.untranslated && h("div", { class: "trans" }, `Not translated: ${m.untranslated}`));
}
function flip(m) { if (!state.flipped.delete(m.id)) state.flipped.add(m.id); putMessage(state.messages.get(m.id)?.m || m); }

const ARG = ["file_path", "command", "pattern", "path", "notebook_path", "url", "query", "description", "skill"];
const argOf = (input) => { const k = ARG.find((x) => typeof input?.[x] === "string"); return k ? local(input[k]) : ""; };
// Paths inside the project are shown without the project folder.
const local = (text) => { const cwd = state.remoteFolder || state.open?.cwd; return cwd && text.startsWith(cwd + "/") ? text.slice(cwd.length + 1) : text; };

function diff(before, after) {
  const a = before ? before.split("\n") : [], b = after ? after.split("\n") : [];
  let s = 0, e = 0;
  while (s < a.length && s < b.length && a[s] === b[s]) s++;
  while (e < a.length - s && e < b.length - s && a[a.length - 1 - e] === b[b.length - 1 - e]) e++;
  const line = (c, sign) => (t) => h("span", { class: c }, sign + " " + t);
  return h("pre", { class: "block diff" }, a.slice(Math.max(0, s - 3), s).map(line("", " ")),
    a.slice(s, a.length - e).map(line("d", "−")), b.slice(s, b.length - e).map(line("a", "+")), a.slice(a.length - e, a.length - e + 3).map(line("", " ")));
}

function inputView(tool, input) {
  if (tool === "Edit") return [diff(input.old_string, input.new_string)];
  if (tool === "MultiEdit") return (input.edits || []).map((x) => diff(x.old_string, x.new_string));
  if (tool === "Write") return [diff("", (input.content || "").replace(/\n$/, ""))];
  if (tool === "Bash") return [h("pre", { class: "block" }, input.command)];
  if (tool === "ExitPlanMode" && input.plan) return [md(input.plan)];
  if (tool === "TodoWrite" && Array.isArray(input.todos)) return [h("div", {}, input.todos.map((t) => h("div", {}, { completed: "✓ ", in_progress: "▸ " }[t.status] || "○ ", t.content)))];
  return [h("pre", { class: "block" }, JSON.stringify(input, null, 2))];
}

function toolView(m) {
  // Questions and plans have their own card.
  if (["AskUserQuestion", "ExitPlanMode"].includes(m.tool)) return h("div", { hidden: true });
  const status = { running: "Running", reviewing: "Reviewing", waiting: "Needs your approval", done: "", error: "Failed", stopped: "Stopped", blocked: "Blocked", refused: "Refused" }[m.state];
  // Blocked: by the server's fixed safety rules. Refused: by the reviewer, who decides in the person's place.
  const blocked = m.state === "blocked" || m.state === "refused";
  const ok = m.review?.ok && h("span", { class: "reviewed", title: `The reviewer allowed this: ${m.review.why}` }, icon("shield"));
  // Tools of a session on another server are named like Claude Code's own, after a prefix.
  const remote = m.tool.startsWith("mcp__remote__"), name = remote ? m.tool.slice(13) : m.tool, t = remote && remoteOf(state.open);
  return h("details", { class: "tool" + (m.parent ? " child" : "") + (blocked ? " blocked" : "") },
    h("summary", {}, h("span", { class: "dot " + (["running", "reviewing", "waiting", "blocked", "refused", "error", "done"].includes(m.state) ? m.state : "") }), h("span", { class: "label", title: t ? `On ${targetName(t)}` : null }, name), h("span", { class: "arg" }, argOf(m.input)), ok, status && h("span", { class: "st " + m.state }, status),
      blocked && m.result && h("span", { class: "why" }, m.result)),
    h("div", { class: "body" }, ...inputView(name, m.input), m.review && h("div", { class: "hint" }, `${m.review.ok ? "Allowed" : "Refused"} by the reviewer: ${m.review.why}`),
      m.result && !blocked && h("pre", { class: "block" }, m.result)));
}

const SETTLED = { allowed: "You allowed this", always: "You allowed this from now on", denied: "You declined this", expired: "No longer waiting", auto: "Claude went ahead with this plan; each step is reviewed" };
const TITLES = { Write: "Claude wants to create a file", Edit: "Claude wants to edit a file", Bash: "Claude wants to run a command", ExitPlanMode: "Claude’s plan is ready" };

async function decide(m, body, el) {
  el.querySelectorAll("button").forEach((b) => (b.disabled = true));
  try { await post(`/sessions/${state.open.id}/decide`, { id: m.id, ...body }); }
  catch (x) { alert(x.message); loadMessages(); }
}

function askView(m) {
  const plan = m.tool === "ExitPlanMode", path = m.input.file_path;
  if (["allowed", "always"].includes(m.state) && !plan) return h("div", { hidden: true });  // its tool row says the rest
  if (m.state !== "waiting") return h("div", { class: plan ? "ask" : "done-line" }, plan && md(m.input.plan || ""), h("div", { class: "done-line" }, `${SETTLED[m.state]}${plan ? "" : `: ${m.tool} ${argOf(m.input)}`}`, m.note ? ` (“${m.note}”)` : ""));
  const note = h("input", { placeholder: plan ? "What should change?" : "Tell Claude what to do instead (optional)", "aria-label": "Note for Claude" });
  const el = h("div", { class: "ask waiting", role: "group" },
    h("h3", {}, TITLES[m.tool] || m.title || `Claude wants to use ${m.tool}`),
    path && h("code", {}, local(path)), m.input.description && m.tool === "Bash" && h("div", { class: "hint" }, m.input.description),
    ...inputView(m.tool, m.input),
    m.reason && h("div", { class: "hint" }, m.reason),
    h("div", { class: "acts" },
      h("button", { class: "btn primary", onclick: () => decide(m, { decision: "allow" }, el) }, plan ? "Approve plan" : "Allow once"),
      h("button", { class: "btn", onclick: () => decide(m, { decision: "deny", note: note.value }, el) }, plan ? "Keep planning" : "Decline"), note));
  return el;
}

function questionView(m) {
  const qs = m.input.questions || [];
  if (m.state !== "waiting") return h("div", { class: "ask" }, m.answers
    ? Object.entries(m.answers).map(([q, a]) => h("div", {}, h("div", { class: "hint" }, q), a)) : h("div", { class: "done-line" }, SETTLED[m.state]));
  const el = h("form", { class: "ask waiting", onsubmit: (e) => {
    e.preventDefault();
    const answers = {};
    for (const [i, q] of qs.entries()) {
      const picked = [...el.querySelectorAll(`[name=q${i}]:checked`)].map((x) => x.value === "\u0000" ? el.querySelector(`#other${i}-${m.id}`).value.trim() : x.value).filter(Boolean);
      if (!picked.length) { el.querySelectorAll("fieldset")[i].querySelector("input").focus(); return; }
      answers[q.question] = picked.join(", ");
    }
    decide(m, { decision: "allow", answers }, el);
  } },
    h("h3", {}, "Claude has a question"),
    qs.map((q, i) => {
      const type = q.multiSelect ? "checkbox" : "radio";
      const other = h("input", { type, name: "q" + i, value: "\u0000", "aria-label": "Other" });
      return h("fieldset", {}, h("legend", {}, q.question),
        (q.options || []).map((o) => h("label", { class: "opt" }, h("input", { type, name: "q" + i, value: o.label }), h("span", {}, o.label, o.description && h("small", {}, o.description)))),
        h("label", { class: "opt" }, other, h("input", { type: "text", id: `other${i}-${m.id}`, placeholder: "Other…", oninput: () => (other.checked = true) })));
    }),
    h("div", { class: "acts" }, h("button", { class: "btn primary" }, "Answer"), h("button", { class: "btn", type: "button", onclick: () => decide(m, { decision: "deny", note: "The user skipped the question." }, el) }, "Skip")));
  return el;
}

// ---- sessions on another server, over SSH ------------------------------------------------
// The server makes the connection. This page signs the login with the person's SSH key, which never leaves the page.
const remoteOf = (s) => { try { return s?.remote ? JSON.parse(s.remote) : null; } catch { return null; } };
const targetName = (t) => `${t.user}@${t.host.includes(":") ? `[${t.host}]` : t.host}${t.port && t.port !== 22 ? ":" + t.port : ""}`;
// The key used last for each server, by fingerprint: when it is open on this page, it signs in there at once.
const usedKeys = () => { try { return JSON.parse(localStorage.getItem("jak-ssh-keys") || "{}"); } catch { return {}; } };
function rememberKey(target, fp) { const k = usedKeys(); k[target] = fp; localStorage.setItem("jak-ssh-keys", JSON.stringify(k)); }
const fpText = (k) => h("code", { class: "fp" }, `${k.fingerprint} (${k.key_type})`);
const autoAnswered = new Set();

function autoKey(sid, m) {
  const key = [...state.sshKeys.values()].find((k) => k.fingerprint === usedKeys()[m.target]);
  if (!key || autoAnswered.has(m.id)) return;
  autoAnswered.add(m.id);
  post(`/sessions/${sid}/ssh`, { id: m.id, public_key: key.line, auto: true }).catch(() => autoAnswered.delete(m.id));
}

async function signLogin(e) {
  const key = state.sshKeys.get(e.key);
  if (!key) return;  // another open page may hold it
  let body;
  try { body = { id: e.id, signature: await key.signLogin(Uint8Array.from(atob(e.data), (c) => c.charCodeAt(0)), e.alg, e.user, e.host) }; }
  catch (x) { body = { id: e.id, error: x.message }; }
  if (!key.keep) state.sshKeys.delete(e.key);
  post(`/sessions/${e.sid}/ssh/sign`, body).catch(() => {});
}

async function answerSsh(m, body, el) {
  el.querySelectorAll("button, input").forEach((b) => (b.disabled = true));
  try { await post(`/sessions/${state.open.id}/ssh`, { id: m.id, ...body }); }
  catch (x) { el.querySelectorAll("button, input").forEach((b) => (b.disabled = false)); throw x; }
}

async function disconnect(s) {
  if (!confirm(`Disconnect from ${targetName(remoteOf(s))}? The next message connects again.`)) return;
  await post(`/sessions/${s.id}/ssh/close`).catch((x) => alert(x.message));
}

function sshView(m) {
  if (m.kind === "connected") {
    if (m.folder) state.remoteFolder = m.folder;
    return h("div", { class: "turn ssh-line" }, icon("server"), h("span", {}, [`Connected to ${m.target}`, m.system, m.made ? `made the folder ${m.folder}` : m.folder].filter(Boolean).join(" · ")));
  }
  if (m.kind === "hostkey") return hostKeyView(m);
  if (m.kind === "key") return keyView(m);
  return h("div");
}

// The first connection to a server, or one whose key changed: the person decides whether it is the right server.
function hostKeyView(m) {
  if (m.state !== "waiting") return h("div", { class: "done-line" }, ...({ trusted: [`You trusted the key of ${m.target}: `, fpText(m)],
    cancelled: [`Not connected: the key of ${m.target} wasn’t trusted.`] }[m.state] || ["No longer waiting."]));
  const file = `/etc/ssh/ssh_host_${(m.key_type || "ed25519").toLowerCase()}_key.pub`;
  const err = h("p", { class: "error", role: "alert" });
  const act = (body) => answerSsh(m, body, el).catch((x) => (err.textContent = x.message));
  const el = h("div", { class: "ask waiting ssh", role: "group" },
    h("h3", {}, m.old ? `The key of ${m.target} has changed` : `First connection to ${m.target}`),
    m.old ? h("div", { class: "stack" }, h("div", {}, "Saved: ", fpText(m.old)), h("div", {}, "Now: ", fpText(m)),
      h("p", { class: "hint" }, "This happens when the server was reinstalled or its keys were replaced, and also when someone intercepts the connection. Continue only if you know why it changed."))
      : h("div", { class: "stack" }, h("div", {}, "Its key: ", fpText(m)),
        h("p", { class: "hint" }, "If you can, compare it with what the server itself shows for ", h("code", {}, `ssh-keygen -lf ${file}`), ". The key is remembered and checked on every connection.")),
    // A changed key is more often a mistake to accept than not: there, not connecting is the main button.
    err, h("div", { class: "acts" }, ...(m.old
      ? [h("button", { class: "btn primary", onclick: () => act({ decision: "cancel" }) }, "Don’t connect"), h("button", { class: "btn", onclick: () => act({ decision: "trust" }) }, "Trust the new key")]
      : [h("button", { class: "btn primary", onclick: () => act({ decision: "trust" }) }, "Trust and connect"), h("button", { class: "btn", onclick: () => act({ decision: "cancel" }) }, "Cancel")])));
  return el;
}

// Signing in: the person picks their key file here; the page opens it and signs the login, and only its public half is sent.
function keyView(m) {
  if (m.state !== "waiting") return h("div", { class: "done-line" }, ...({ chosen: [`Signed in to ${m.target} with your key `, h("code", { class: "fp" }, m.key || ""), m.auto ? " (open on this page)" : ""],
    cancelled: [`Not connected to ${m.target}.`] }[m.state] || ["No longer waiting."]));
  let parsed = null;
  const err = h("p", { class: "error", role: "alert" });
  const file = h("input", { type: "file", onchange: pick, "aria-label": "SSH private key" });
  const phrase = h("input", { type: "password", autocomplete: "off", placeholder: "Key passphrase", "aria-label": "Key passphrase", hidden: true,
    onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); connect(); } } });
  const keep = h("input", { type: "checkbox", checked: true });
  const go = h("button", { class: "btn primary", onclick: () => connect() }, "Connect");
  const browserOnly = (x) => x.message.replace(/ ?Use “Sign with a command” below instead\./, " Here the key must be an Ed25519 or RSA key in the OpenSSH format.");
  async function pick() {
    err.textContent = ""; parsed = null; phrase.hidden = true;
    if (!file.files[0]) return;
    try {
      const { readKey } = await import("./sshkey.js");
      parsed = readKey(await file.files[0].slice(0, 100000).text());
      phrase.hidden = !parsed.encrypted; if (parsed.encrypted) phrase.focus(); else go.focus();
    } catch (x) { err.textContent = browserOnly(x); }
  }
  async function use(key) {
    rememberKey(m.target, key.fingerprint);
    await answerSsh(m, { public_key: key.line }, el).catch((x) => (err.textContent = x.message));
  }
  async function connect() {
    err.textContent = "";
    if (!parsed) { err.textContent = "Choose your SSH private key first."; return; }
    go.disabled = true; go.textContent = "Opening your key…";
    try {
      await new Promise((r) => setTimeout(r, 30));  // let the label show: opening a protected key takes a moment
      const { openKey } = await import("./sshkey.js");
      const key = await openKey(parsed, phrase.value);
      key.keep = keep.checked;
      state.sshKeys.set(key.line, key);
      await use(key);
    } catch (x) { err.textContent = browserOnly(x); }
    go.disabled = false; go.textContent = "Connect";
  }
  const open = [...state.sshKeys.values()];
  const el = h("div", { class: "ask waiting ssh", role: "group" },
    h("h3", {}, `Sign in to ${m.target}`),
    h("p", { class: "hint" }, "Your SSH key signs the login here, in this page. The key itself isn’t sent anywhere."),
    open.length > 0 && h("div", { class: "acts" }, open.map((k) => h("button", { class: "btn", type: "button", onclick: () => use(k) }, icon("key"), `Use the open ${k.type} key ${k.fingerprint.slice(7, 17)}…`))),
    h("label", { class: "field" }, open.length ? "Or choose a key file" : "Your SSH private key", file),
    h("details", { class: "where-key" }, h("summary", {}, "Where is my key?"), keyPlaces(false)),
    phrase, h("label", { class: "check" }, keep, "Keep the key open while this page is open, so reconnecting asks nothing"),
    err, h("div", { class: "acts" }, go, h("button", { class: "btn", onclick: () => answerSsh(m, { decision: "cancel" }, el).catch((x) => (err.textContent = x.message)) }, "Cancel")));
  return el;
}

let frame;
const scheduleLive = () => { frame ??= requestAnimationFrame(() => { frame = null; keepBottom(drawLive); }); };
function drawLive() {
  const { text, thinking } = state.live, out = [], running = state.open?.status === "running";
  if (text) { const el = md(text); (el.lastElementChild || el).classList.add("live"); out.push(el); }
  else if (running) out.push(h("div", { class: "working" }, h("span", { class: "dot running" }), state.choosing ? "Choosing a model…" : "Working…"));
  ui.live.replaceChildren(...out);
  drawThoughts(running ? thinking : "");
}
// ---- composer ----------------------------------------------------------------------------
const footKey = () => state.open?.id || "new-" + state.section;
function drawFoot(rebuild) {
  const key = footKey(), busy = state.open && state.open.status !== "idle";
  if (rebuild || ui.footKey !== key) {
    ui.footKey = key;
    ui.input = h("textarea", { rows: 2, dir: "auto", placeholder: inChat() ? "Message Claude" : "Tell Claude what to do. Type / for commands.", "aria-label": "Message", value: state.drafts[key] || "",
      oninput: () => { state.drafts[key] = ui.input.value; size(); drawCommands(); drawFoot(); }, onkeydown: onKey,
      onpaste: (e) => { if (e.clipboardData.files.length) { e.preventDefault(); addFiles(e.clipboardData.files); } } });
    ui.hint = h("span", { class: "hint" });
    ui.stop = h("button", { class: "btn stop", title: "Stop Claude", "aria-label": "Stop", onclick: () => post(`/sessions/${state.open.id}/stop`).catch((x) => fail(x)) }, icon("stop", "solid"));
    ui.send = h("button", { class: "btn primary send", title: "Send", "aria-label": "Send", onclick: send }, icon("up"));
    const chooser = h("input", { type: "file", multiple: true, hidden: true, onchange: () => { addFiles(chooser.files); chooser.value = ""; } });
    ui.model = h("button", { class: "btn quiet model-btn", title: "Model", "aria-haspopup": "menu", "aria-expanded": "false", onclick: () => togglePanel(ui.models) });
    ui.models = h("div", { class: "cmds models", role: "menu", hidden: true });
    ui.toolsBtn = h("button", { class: "btn quiet tools-btn", type: "button", title: "What Claude can use, and quick commands", "aria-haspopup": "menu", "aria-expanded": "false", onclick: () => togglePanel(ui.toolbox) });
    ui.toolbox = h("div", { class: "cmds models toolbox", role: "menu", hidden: true });
    ui.cmds = h("div", { class: "cmds", role: "listbox", hidden: true });
    ui.files = h("div", { class: "files" });
    ui.setup = !state.open && !inChat() && setupRow();
    ui.foot.replaceChildren(...[ui.setup, h("div", { class: "box" }, ui.cmds, ui.models, ui.toolbox, ui.files, ui.input,
      h("div", { class: "acts" }, h("button", { class: "btn quiet icon", title: "Attach images or documents. You can also paste or drop them here.", "aria-label": "Attach files", onclick: () => chooser.click() }, icon("clip")), chooser, ui.toolsBtn, ui.hint, ui.model, ui.stop, ui.send))].filter(Boolean));
    size(); drawModel(); drawTools(); drawFiles();
    if (matchMedia("(min-width: 821px)").matches) ui.input.focus();
  }
  const text = ui.input.value.trim(), files = state.files[key] || [];
  if (!ui.hint.classList.contains("error")) ui.hint.textContent = busy ? "What you send now waits its turn" : "";
  ui.stop.hidden = !busy;
  ui.send.disabled = !!ui.sending || files.some((f) => !f.id) || (!text && !files.length);
}

function setText(text) { state.drafts[ui.footKey] = ui.input.value = text; size(); }

// ---- attachments
function chip(f, remove) {
  const url = f.id && "/api/files/" + f.id, inside = [f.kind === "image" && url ? h("img", { src: url, alt: "", loading: "lazy" }) : h("span", { class: "ext" }, (/\.(\w{1,4})$/.exec(f.name)?.[1] || "file").toUpperCase()),
    h("span", { class: "txt" }, h("span", { class: "name" }, f.name), h("span", { class: "sub" }, f.id ? bytes(f.size) : "Uploading…"))];
  return h("span", { class: "chip" }, url ? h("a", { href: url, target: "_blank", rel: "noopener" }, inside) : inside, remove && h("button", { class: "btn quiet", "aria-label": `Remove ${f.name}`, onclick: remove }, "×"));
}

function drawFiles() {
  const key = ui.footKey, list = state.files[key] || [];
  ui.files.hidden = !list.length;
  ui.files.replaceChildren(...list.map((f) => chip(f, () => {
    state.files[key] = state.files[key].filter((x) => x !== f); f.gone = true;
    if (f.id) api("DELETE", "/files/" + f.id).catch(() => {});
    drawFiles(); drawFoot();
  })));
}

function addFiles(chosen) {
  const list = (state.files[ui.footKey] ||= []);
  for (const file of [...chosen]) {
    if (list.length >= 10) { fail(new Error("Attach at most 10 files to one message.")); break; }
    if (file.size > 25 * 2 ** 20) { fail(new Error(`${file.name} is larger than 25 MB.`)); continue; }
    const f = { name: file.name || "image.png", size: file.size };
    list.push(f);
    fetch("/api/files?name=" + encodeURIComponent(f.name), { method: "POST", headers: { "x-jak": "1", "content-type": "application/octet-stream" }, body: file })
      .then(async (r) => { if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `${f.name} could not be uploaded.`); return r.json(); })
      .then((r) => { Object.assign(f, r); if (f.gone) api("DELETE", "/files/" + f.id).catch(() => {}); })
      .catch((x) => { for (const l of Object.values(state.files)) if (l.includes(f)) l.splice(l.indexOf(f), 1); fail(x instanceof TypeError ? new Error(`${f.name} could not be read or uploaded.`) : x); })
      .finally(() => { drawFiles(); drawFoot(); });
  }
  drawFiles(); drawFoot();
}

// ---- choosing the model
function drawModel() {
  if (!ui.model) return;
  const s = state.open, value = s ? s.model : state.newModel;
  ui.model.replaceChildren(value === "auto" && s?.used_model ? `Auto · ${modelName(s.used_model)}` : modelName(value), icon("chev"));
  if (!ui.models.hidden) drawModels();
}

function drawModels() {
  const s = state.open, value = s ? s.model : state.newModel, now = catalog();
  const row = (v, name, about) => h("button", { type: "button", class: "mrow", role: "menuitemradio", "aria-checked": String(value === v), onclick: () => setModel(v) },
    h("span", { class: "txt" }, h("span", { class: "name" }, name), about && h("span", { class: "sub" }, about)));
  ui.models.replaceChildren(row("auto", "Auto", "A light model picks the one that fits each message"),
    ...(now.length ? now.map((m) => row(m.value, m.name, m.about)) : [h("p", { class: "hint" }, "The list appears once Claude has answered.")]),
    ...helperRows());
}

// The light models around Claude, and how often they were used this week.
const JOBS = { "Helper": "Rewrites your messages, translates replies, picks models", "Reviewer": "Allows or refuses each action",
  "Helper and reviewer": "Rewrites, translates, picks models, reviews actions" };
function helperRows() {
  const used = state.limits?.models || {};
  if (!state.helper?.length) return [];
  return [h("div", { class: "part" }, h("div", { class: "mhead" }, "Helpers this week"), ...state.helper.map((hp) => {
    const n = used[hp.id]?.calls || 0;
    return h("div", { class: "mrow" }, h("span", { class: "txt" }, h("span", { class: "name" }, hp.name), h("span", { class: "sub" }, JOBS[hp.job] || hp.job)),
      h("span", { class: "calls" }, `${n.toLocaleString()} ${n === 1 ? "call" : "calls"}`));
  }))];
}

// ---- the tools Claude can use, and quick commands
const toolKind = () => (inChat() ? "chat" : (state.open ? remoteOf(state.open) : ui.setup?.dataset?.where === "ssh") ? "remote" : "code");
const toolsOff = () => (state.open ? JSON.parse(state.open.tools_off || "[]") : state.newOff);
const commandList = () => (state.open ? state.commands : state.basics[toolKind()] || []);
function drawTools() {
  if (!ui.toolsBtn) return;
  const groups = state.tools[toolKind()] || [], off = toolsOff().filter((id) => groups.some((g) => g.id === id));
  ui.toolsBtn.replaceChildren(icon("tools"), h("span", { class: "word" }, "Tools"), ...(off.length ? [h("span", { class: "count" }, `${off.length} off`)] : []));
  if (ui.toolbox.hidden) return;
  const text = (name, about) => h("span", { class: "txt" }, h("span", { class: "name" }, name), h("span", { class: "sub" }, about));
  const quick = commandList().filter((c) => (state.basics[toolKind()] || []).some((b) => b.name === c.name));
  const at = ui.toolbox.contains(document.activeElement) && document.activeElement.dataset.id;
  ui.toolbox.replaceChildren(h("div", { class: "mhead" }, "Claude can use"),
    ...groups.map((g) => (g.fixed ? h("div", { class: "mrow" }, text(g.name, g.about), h("span", { class: "calls" }, "Always on"))
      : h("button", { type: "button", class: "mrow", role: "menuitemcheckbox", "data-id": g.id, "aria-checked": String(!off.includes(g.id)), onclick: () => switchTool(g.id) }, text(g.name, g.about), h("span", { class: "switch" })))),
    h("p", { class: "hint" }, [state.open && "Switches count from your next message.", !inChat() && "A reviewer still checks every change and command."].filter(Boolean).join(" ")),
    ...(quick.length ? [h("div", { class: "part" }, h("div", { class: "mhead" }, "Quick commands"), ...quick.map((c) =>
      h("button", { type: "button", class: "mrow", role: "menuitem", onclick: () => { closePanels(); setText(`/${c.name} `); ui.input.focus(); drawFoot(); } }, text("/" + c.name, c.description))))] : []));
  if (at) ui.toolbox.querySelector(`[data-id="${at}"]`)?.focus();
}
async function switchTool(id) {
  const off = toolsOff(), next = off.includes(id) ? off.filter((x) => x !== id) : [...off, id];
  try { if (state.open) state.open = await patch("/sessions/" + state.open.id, { tools_off: next }); else state.newOff = next; }
  catch (x) { fail(x); }
  drawTools();
}

// ---- the two menus of the message box: only one is open at a time
const panels = () => [[ui.models, ui.model, drawModels], [ui.toolbox, ui.toolsBtn, drawTools]].filter(([p]) => p);
function togglePanel(panel) {
  const open = panel.hidden;
  closePanels(); ui.cmds.hidden = true;
  if (!open) return;
  const [, button, draw] = panels().find(([p]) => p === panel);
  panel.hidden = false; button.ariaExpanded = "true"; draw();
  (panel.querySelector("[role=menuitemradio][aria-checked=true]") || panel.querySelector("button"))?.focus();
}
function closePanels(back) {
  for (const [p, button] of panels()) if (!p.hidden) { p.hidden = true; button.ariaExpanded = "false"; if (back) button.focus(); }
}
addEventListener("pointerdown", (e) => { if (!panels().some(([p, b]) => p.contains(e.target) || b.contains(e.target))) closePanels(); });
addEventListener("keydown", (e) => {
  const panel = panels().map(([p]) => p).find((p) => !p.hidden);
  if (!panel) return;
  if (e.key === "Escape") { e.preventDefault(); closePanels(true); }
  if (!["ArrowDown", "ArrowUp"].includes(e.key)) return;
  e.preventDefault();
  const all = [...panel.querySelectorAll("button")], at = all.indexOf(document.activeElement);
  all[(at + (e.key === "ArrowDown" ? 1 : -1) + all.length) % all.length].focus();
});

async function setModel(value) {
  closePanels(true);
  try { if (state.open) state.open = await patch("/sessions/" + state.open.id, { model: value }); else state.newModel = value; }
  catch (x) { fail(x); }
  drawModel();
}


function size() { ui.input.style.height = "auto"; ui.input.style.height = Math.max(ui.input.scrollHeight, 52) + "px"; }
function fail(x) { ui.hint.className = "error"; ui.hint.textContent = x.message; setTimeout(() => { ui.hint.className = "hint"; drawFoot(); }, 8000); }

// Where a new coding session works: in a project folder here, or on another server over SSH.
function setupRow(cwd = "main") {
  const mode = localStorage.getItem("jak-where") === "ssh" ? "ssh" : "here";
  const folders = [...new Set(state.sessions.filter((s) => kindOf(s) === "code" && s.cwd && !remoteOf(s)).map((s) => shortPath(s.cwd)))];
  const input = h("input", { id: "cwd", name: "cwd", value: cwd, list: "folders", spellcheck: false, autocapitalize: "none", title: `A folder in your projects folder, ${state.home}. A new name is made when the session starts.` });
  const here = h("div", { class: "pick" }, icon("folder"), h("label", { for: "cwd" }, "Project"), input,
    h("button", { class: "btn quiet", type: "button", onclick: () => browse(input) }, "Browse"));
  const last = (() => { try { return JSON.parse(localStorage.getItem("jak-remote") || "{}"); } catch { return {}; } })();
  const server = h("input", { id: "ssh-target", name: "target", value: last.target || "", placeholder: "user@host", list: "ssh-targets", spellcheck: false, autocapitalize: "none", autocomplete: "off", title: "The server, as user@host, or user@host:port for another port" });
  const dir = h("input", { id: "ssh-folder", name: "folder", value: last.folder || "~", spellcheck: false, autocapitalize: "none", autocomplete: "off", title: "The project folder on that server: a full path, or ~/name for one in the home folder. It is made if it isn’t there." });
  const there = h("div", { class: "picks" }, h("div", { class: "pick" }, icon("server"), h("label", { for: "ssh-target" }, "Server"), server),
    h("div", { class: "pick" }, icon("folder"), h("label", { for: "ssh-folder" }, "Folder"), dir));
  const targets = [...new Set(state.sessions.map(remoteOf).filter(Boolean).map(targetName))];
  const row = h("div", { class: "setup", "data-where": mode },
    h("div", { class: "seg where", role: "group", "aria-label": "Where Claude works" }, [["here", "home", "This server"], ["ssh", "server", "Another server"]].map(([v, ic, label]) =>
      h("button", { type: "button", "data-v": v, "aria-pressed": String(v === mode), title: v === "ssh" ? "Work on another server of yours, over SSH" : "Work in a project folder on this server", onclick: () => where(v) }, icon(ic), label))),
    here, there, h("datalist", { id: "folders" }, folders.map((f) => h("option", { value: f }))), h("datalist", { id: "ssh-targets" }, targets.map((t) => h("option", { value: t }))));
  function where(v) {
    localStorage.setItem("jak-where", v); row.dataset.where = v; here.hidden = v === "ssh"; there.hidden = v !== "ssh";
    row.querySelectorAll(".where button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
    drawEmpty(); drawTools(); (v === "ssh" ? server : input).focus();
  }
  here.hidden = mode === "ssh"; there.hidden = mode !== "ssh";
  return row;
}
const readSetup = (el) => (el.dataset.where === "ssh"
  ? { remote: { target: el.querySelector("[name=target]").value.trim(), folder: el.querySelector("[name=folder]").value.trim() || "~" } }
  : { cwd: el.querySelector("[name=cwd]").value });

// Pick a folder inside the person's own projects folder, or make a new one there.
async function browse(input) {
  let at = null;
  const join = (a, b) => a.replace(/\/+$/, "") + "/" + b;
  const typed = input.value.trim(), start = !typed ? "" : typed.startsWith("/") ? typed : join(state.home, typed);
  const crumbs = h("nav", { class: "crumbs", "aria-label": "Folder" });
  const list = h("div", { class: "folders" });
  const problem = h("p", { class: "hint" });
  const err = h("p", { class: "error", role: "alert" });
  const name = h("input", { placeholder: "Name of the new folder", "aria-label": "Name of the new folder", spellcheck: false, autocapitalize: "none", maxlength: 80,
    onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); create(); } else if (e.key === "Escape") { e.preventDefault(); adding(false); } } });
  const making = h("div", { class: "newfolder", hidden: true }, icon("newFolder"), name,
    h("button", { class: "btn primary", type: "button", onclick: () => create() }, "Create"), h("button", { class: "btn quiet", type: "button", onclick: () => adding(false) }, "Cancel"));
  const add = h("button", { class: "btn quiet", type: "button", onclick: () => adding(true) }, icon("newFolder"), "New folder");
  const use = h("button", { class: "btn primary", onclick: () => { input.value = shortPath(at.path) === "Your projects" ? at.path : shortPath(at.path); d.close(); } }, "Use this folder");
  function adding(on) {
    making.hidden = !on; add.hidden = on; err.textContent = "";
    if (on) { name.value = ""; name.focus(); } else add.focus();
  }
  async function create() {
    const n = name.value.trim();
    if (!n) return name.focus();
    try { const r = await post("/folders", { path: at.path, name: n }); making.hidden = true; add.hidden = false; await go(r.path); use.focus(); }
    catch (x) { err.textContent = x.message; name.focus(); }
  }
  async function go(path) {
    try { at = await get("/folders?path=" + encodeURIComponent(path)); err.textContent = ""; }
    catch (x) {
      if (!at && path) return go("");  // where it pointed isn't there (yet): start in the projects folder
      err.textContent = x.message;
      if (!at) return;
    }
    const rest = at.path === at.home ? [] : at.path.slice(at.home.length + 1).split("/").filter(Boolean);
    const steps = [["Your projects", at.home], ...rest.map((n, i) => [n, join(at.home, rest.slice(0, i + 1).join("/"))])];
    crumbs.replaceChildren(...steps.flatMap(([label, p], i) => [i > 0 && h("span", { class: "sep", "aria-hidden": "true" }, "›"),
      i === steps.length - 1 ? h("b", { "aria-current": "location" }, label) : h("button", { type: "button", class: "btn quiet", onclick: () => go(p) }, label)]).filter(Boolean));
    list.replaceChildren(...(at.up ? [h("button", { type: "button", class: "folder up", onclick: () => go(at.up) }, icon("back"), "Back")] : []),
      ...at.folders.map((f) => h("button", { type: "button", class: "folder", onclick: () => go(join(at.path, f)) }, icon("folder"), f)),
      ...(!at.folders.length ? [h("p", { class: "hint" }, "No folders in here yet. Use this one, or make a new folder.")] : []),
      ...(at.more ? [h("p", { class: "hint" }, "Only the first 500 folders are listed.")] : []));
    problem.textContent = at.problem || "";
    problem.className = at.problem ? "error" : "hint";
    list.scrollTop = 0;
    use.disabled = !!at.problem;
  }
  const d = dialog(h("h2", {}, "Choose a project folder"),
    h("p", { class: "hint" }, "Claude Code works in the folder you pick. Open a folder to go inside it."),
    crumbs, making, list, problem, err,
    h("div", { class: "acts" }, add, h("span", { class: "grow" }), h("button", { class: "btn", onclick: () => d.close() }, "Cancel"), use));
  use.disabled = true;
  await go(start);
  list.querySelector("button")?.focus();
}

async function send() {
  const text = ui.input.value.trim(), key = ui.footKey, files = state.files[key] || [];
  drawFoot();
  if (ui.send.disabled) return;
  ui.sending = true; drawFoot();
  try {
    let s = state.open;
    if (!s) {
      const kind = state.section;
      const setup = kind === "code" ? readSetup(ui.setup) : {};
      s = await post("/sessions", { kind, model: state.newModel, tools_off: state.newOff, ...setup });
      state.newOff = [];
      if (setup.remote) localStorage.setItem("jak-remote", JSON.stringify(setup.remote));
      // The message moves to the new session's box until it is accepted.
      for (const part of ["drafts", "files"]) { if (key in state[part]) state[part][s.id] = state[part][key]; delete state[part][key]; }
      await openNew(s);
    }
    // Sent as written: the server's helper rewrites it in clear English, and replies come back in the person's language.
    await post(`/sessions/${s.id}/messages`, { text, files: files.map((f) => f.id) });
    for (const part of ["drafts", "files"]) delete state[part][s.id];
    if (ui.footKey === s.id) { ui.input.value = ""; size(); drawFiles(); ui.scroll.scrollTop = ui.scroll.scrollHeight; }
  } catch (x) { fail(x); }
  ui.sending = false; drawFoot();
}

async function openNew(s) {
  if (!state.sessions.some((x) => x.id === s.id)) state.sessions.unshift(s);
  history.pushState(null, "", "#" + s.id);
  await route();
}

function onKey(e) {
  const list = ui.cmds.hidden ? [] : [...ui.cmds.children];
  const at = list.findIndex((b) => b.ariaSelected === "true");
  if (list.length && ["ArrowDown", "ArrowUp"].includes(e.key)) {
    e.preventDefault();
    const next = (at + (e.key === "ArrowDown" ? 1 : -1) + list.length) % list.length;
    list.forEach((b, i) => (b.ariaSelected = String(i === next))); list[next].scrollIntoView({ block: "nearest" });
  } else if (list.length && (e.key === "Tab" || (e.key === "Enter" && !e.isComposing))) { e.preventDefault(); list[at].click(); }
  else if (e.key === "Escape") ui.cmds.hidden = true;
  else if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(min-width: 821px)").matches) { e.preventDefault(); send(); }
}

function drawCommands() {
  const m = !inChat() && /^\/([\w:-]*)$/.exec(ui.input.value);
  const hits = m ? commandList().filter((c) => c.name.toLowerCase().includes(m[1].toLowerCase())).slice(0, 40) : [];
  ui.cmds.hidden = !hits.length;
  ui.cmds.replaceChildren(...hits.map((c, i) => h("button", { role: "option", "aria-selected": String(i === 0), onclick: () => { ui.input.value = `/${c.name} `; ui.cmds.hidden = true; ui.input.focus(); } }, h("b", {}, "/" + c.name), h("span", {}, c.description))));
}

// ---- dialogs -----------------------------------------------------------------------------
function dialog(...kids) {
  const d = h("dialog", { onclose: () => d.remove() }, h("div", { class: "dlg" }, ...kids));
  document.body.append(d); d.showModal();
  return d;
}

async function openSettings() {
  const s = await get("/settings");
  const note = h("span", { class: "hint grow", role: "status" });
  const claude = Object.fromEntries([["auto", "Auto: picked for each message"], ...catalog().map((m) => [m.value, m.name])]);
  async function save(e) {
    note.className = "hint grow"; note.textContent = "";
    try {
      Object.assign(s, await api("PUT", "/settings", { [e.target.name]: e.target.value }).then((r) => r.json()));
      state.codeModel = s.code_model; state.chatModel = s.chat_model;
      if (!state.open) { state.newModel = defaultModel(state.section); drawModel(); }
      note.textContent = "Saved.";
    } catch (x) { note.className = "error grow"; note.textContent = x.message; e.target.value = s[e.target.name]; }
  }
  const choose = (label, name) => h("label", { class: "field" }, label, h("select", { name, onchange: save },
    Object.entries(s[name] in claude ? claude : { ...claude, [s[name]]: s[name] }).map(([v, t]) => h("option", { value: v, selected: v === s[name] }, t))));
  const d = dialog(h("h2", {}, "Settings"),
    h("section", {}, h("h3", {}, "Default model"), h("p", { class: "hint" }, "New chats and coding sessions start on these. Each one can switch at any time."),
      h("div", { class: "two" }, choose("Chats", "chat_model"), choose("Coding sessions", "code_model"))),
    h("div", { class: "acts" }, note, h("button", { class: "btn primary", onclick: () => d.close() }, "Done")));
}

applyTheme();
boot();
