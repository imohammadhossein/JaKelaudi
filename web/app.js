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
const md = (text) => h("div", { class: "md", dir: "auto", innerHTML: DOMPurify.sanitize(marked.parse(text, { breaks: true }), { FORBID_TAGS: ["style", "form", "input", "img"] }) });

const base = (p) => (p || "").replace(/\/+$/, "").split("/").pop();
const share = (n) => (n > 0 && n < 0.05 ? "<0.1%" : num(n) + "%");
const bytes = (n) => (n < 1e6 ? `${Math.max(1, Math.round(n / 1e3))} KB` : `${(n / 1e6).toFixed(1)} MB`);
const usd = (n) => "$" + (n && n < 0.1 ? String(+n.toPrecision(2)) : n % 1 ? n.toFixed(2) : n);
const num = (n) => n.toFixed(1).replace(/\.0$/, "");
function when(ts) {
  const d = new Date(ts * 1000), time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? time : `${d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })}, ${time}`;
}

// ---- state -------------------------------------------------------------------------------
const MODES = { default: "Ask before acting", acceptEdits: "Accept edits", plan: "Plan only" };
const WINDOWS = { five_hour: "5-hour", seven_day: "Weekly" };
const SECTIONS = { chat: { tab: "Chat", list: "Chats", fresh: "New chat", title: "New chat" }, code: { tab: "Coding", list: "Coding sessions", fresh: "New session", title: "New session" } };
const state = {
  user: null, sessions: [], home: "", limits: null,
  section: localStorage.getItem("jak-section") === "chat" ? "chat" : "code",  // which list the sidebar shows
  open: null,          // the open session row, or null for one that is not created yet
  newModel: "auto",    // the model a not-yet-created session will use
  messages: new Map(), live: { text: "", thinking: "" }, commands: [],
  drafts: {}, files: {}, before: {},  // per session: message box text, attachments, text before "Improve"
};
const ui = {};         // long-lived elements
const catalog = () => state.limits?.catalog || [];
const kindOf = (s) => (s?.kind === "chat" ? "chat" : "code");
const inChat = () => (state.open ? kindOf(state.open) : state.section) === "chat";
const defaultModel = (section) => (section === "chat" ? state.chatModel : state.codeModel) || "auto";

// ---- theme: follows the system unless the person picks light or dark ---------------------
const THEMES = { system: "◐ Auto", light: "☀ Light", dark: "☾ Dark" };
const theme = () => localStorage.getItem("jak-theme") || "system";
function setTheme(value) {
  if (value === "system") localStorage.removeItem("jak-theme"); else localStorage.setItem("jak-theme", value);
  applyTheme();
}
function applyTheme() {
  const v = theme();
  if (v === "system") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = v;
  document.querySelectorAll(".theme-btn").forEach((b) => { b.textContent = THEMES[v]; b.title = "Theme: " + { system: "follows your system", light: "light", dark: "dark" }[v] + ". Click to switch."; b.ariaLabel = b.title; });
}
const nextTheme = () => setTheme({ system: "light", light: "dark", dark: "system" }[theme()]);
const themeButton = () => h("button", { class: "btn quiet theme-btn", type: "button", onclick: nextTheme }, THEMES[theme()]);
const modelName = (v) => (v === "auto" ? "Auto" : catalog().find((m) => m.value === v)?.name || v || "Auto");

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
function keyPlaces() {
  const ua = navigator.userAgent, c = (t) => h("code", {}, t);
  const phone = /Android|iPhone|iPad/.test(ua) || (/Mac/.test(ua) && navigator.maxTouchPoints > 1);
  const mine = phone ? "Phone or tablet" : /Windows/.test(ua) ? "Windows" : /Mac/.test(ua) ? "macOS" : "Linux";
  const places = {
    Windows: ["Click Choose File, paste ", c("%USERPROFILE%\\.ssh"), " into the “File name” box and press Enter. Pick ", c("id_ed25519"), " or ", c("id_rsa"), ", not the one ending in .pub. The full path is ", c("C:\\Users\\YourName\\.ssh"), "."],
    macOS: ["Click Choose File, press Cmd+Shift+G, type ", c("~/.ssh"), " and press Return. Pick ", c("id_ed25519"), " or ", c("id_rsa"), ", not the one ending in .pub."],
    Linux: ["Click Choose File and press Ctrl+H to show hidden folders, then open ", c(".ssh"), " in your home folder. Pick ", c("id_ed25519"), " or ", c("id_rsa"), ", not the one ending in .pub."],
    "Phone or tablet": ["Phones have no standard place for SSH keys. Choose the key file if you saved it here, or use “Sign with a command” and run it in your SSH app."],
  };
  return h("div", { class: "places" }, h("span", { class: "hint" }, "Where is my key? It stays on this device."),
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
  const lead = h("p", { class: "hint" }, "Sign in with your password and your SSH key.");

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
  if (e.t === "limits") { state.limits = e.limits; drawLimits(); drawModel(); return; }
  if (e.t === "signed_out") { state.user = null; boot(); return; }
  if (e.t === "session") {
    const i = state.sessions.findIndex((s) => s.id === e.sid);
    if (i < 0) state.sessions.unshift(e.session); else state.sessions[i] = e.session;
    drawLists();
    if (state.open?.id === e.sid) { state.open = e.session; drawHead(); drawFoot(); drawLive(); }
    return;
  }
  if (e.t === "deleted") {
    state.sessions = state.sessions.filter((s) => s.id !== e.sid); drawLists();
    if (state.open?.id === e.sid) location.hash = "";
    return;
  }
  if (state.open?.id !== e.sid) return;
  if (e.t === "commands") state.commands = e.commands;
  if (e.t === "choosing") { state.choosing = true; drawLive(); }
  if (e.t === "delta") { state.live[e.kind] += e.text; scheduleLive(); }
  if (e.t === "message") {
    if (e.message.type !== "user") state.choosing = false;
    if (e.message.type in state.live) state.live[e.message.type] = "";
    if (["tool", "turn"].includes(e.message.type)) state.live = { text: "", thinking: "" };
    keepBottom(() => { putMessage(e.message); drawLive(); });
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
      h("div", { class: "who" }, h("span", {}, state.user.name), themeButton(),
        state.user.role === "owner" && h("button", { class: "btn quiet", onclick: openSettings }, "Settings"),
        h("button", { class: "btn quiet", onclick: async () => { await post("/logout"); state.user = null; location.hash = ""; boot(); } }, "Sign out"))),
    h("button", { class: "shade", "aria-label": "Close menu", onclick: () => ui.shell.classList.remove("open") }),
    h("main", { class: "main", ondragover: (e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); ui.foot.classList.add("drop"); } },
      ondragleave: (e) => { if (!e.currentTarget.contains(e.relatedTarget)) ui.foot.classList.remove("drop"); },
      ondrop: (e) => { ui.foot.classList.remove("drop"); if (e.dataTransfer.files.length) { e.preventDefault(); addFiles(e.dataTransfer.files); } } }, ui.offline, ui.banner, ui.head, ui.scroll, ui.foot));
  $app.replaceChildren(ui.shell);
  drawLimits();
}

async function loadSessions() {
  const r = await get("/sessions");
  state.sessions = r.sessions; state.home = r.home; state.codeModel = r.code_model; state.chatModel = r.chat_model;
  if (!state.open) state.newModel = defaultModel(state.section);
  drawLists();
}

function showSection(section) {
  if (state.section !== section) { state.section = section; localStorage.setItem("jak-section", section); }
  if (!ui.tabs) return;
  ui.tabs.replaceChildren(...Object.entries(SECTIONS).map(([k, v]) => {
    const busy = state.sessions.some((s) => kindOf(s) === k && s.status === "waiting");
    return h("button", { role: "tab", "aria-selected": String(k === section), onclick: () => pickSection(k) }, v.tab, busy && h("span", { class: "dot waiting", title: "Something waits for you here" }));
  }));
  ui.fresh.textContent = SECTIONS[section].fresh;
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
        h("span", { class: "sub" }, s.status === "waiting" ? "Waiting for your approval" : kindOf(s) === "chat" ? when(s.updated) : base(s.cwd)))))
    : [h("p", { class: "none" }, "None yet")]));
}

function drawLimits() {
  if (!ui.limits || !state.user) return;
  const l = state.limits, rows = Object.entries(l?.windows || {});
  const out = l?.account.signed_in === false;
  ui.banner.hidden = !out;
  const boss = state.user.role === "owner";
  if (out) ui.banner.replaceChildren(boss ? "Claude is not signed in on the server. Run deploy/claude-login.sh there, then " : "Claude is not available yet. Ask the owner.", ...(boss ? [h("button", { class: "btn", onclick: (e) => refreshLimits(e.target) }, "Check again")] : []));
  ui.limits.replaceChildren(...(rows.length ? rows.map(([w, v]) => {
    const part = v.cap ? Math.min(100, (v.used / v.cap) * 100) : 100;
    const planOut = v.left < v.cap - v.used - 0.05;
    return h("div", { class: "meter" + (v.left <= 0 ? " out" : v.left < v.cap * 0.2 ? " low" : ""), title: `Whole plan: ${num(v.plan)}% used by everyone` },
      h("div", { class: "row" }, h("span", {}, WINDOWS[w]), h("b", {}, `${num(v.left)}% left`)),
      h("div", { class: "bar" }, h("i", { style: `width:${part}%` })),
      h("small", {}, planOut ? `The whole plan is ${num(v.plan)}% used` : `${num(v.used)}% of your ${num(v.cap)}% used`),
      v.resets && v.resets * 1000 > Date.now() && h("small", {}, `Resets ${when(v.resets)}`));
  }) : [h("small", { class: "hint" }, l?.account.error || (out ? "Limits appear once Claude is signed in on the server." : l?.account.signed_in ? "This Claude account has no plan limits to share, so Claude can't be used here." : "Reading limits…"))]));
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
  state.messages = new Map(); state.live = { text: "", thinking: "" }; state.commands = []; state.choosing = false;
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
  state.open = r.session; state.commands = r.commands;
  state.messages = new Map(); ui.col.replaceChildren();
  r.messages.forEach(putMessage);
  drawHead(); drawFoot(); drawLive(); drawEmpty();
}

function drawHead() {
  const s = state.open;
  const pick = (options, value, field, label) => {
    const all = value in options ? options : { ...options, [value]: value };
    return h("select", { "aria-label": label, onchange: async (e) => {
      try { await patch("/sessions/" + s.id, { [field]: e.target.value }); } catch (x) { alert(x.message); drawHead(); }
    } }, Object.entries(all).map(([v, t]) => h("option", { value: v, selected: v === value }, t)));
  };
  ui.head.replaceChildren(...[
    h("button", { class: "btn quiet menu-btn", onclick: () => ui.shell.classList.add("open") }, "Menu"),
    h("div", { class: "what" }, h("h1", { dir: "auto" }, s?.title || SECTIONS[state.section].title), s?.cwd && !inChat() && h("div", { class: "path", title: s.cwd }, s.cwd)),
    s && !inChat() && pick(MODES, s.mode, "mode", "Permissions"),
    s && h("button", { class: "btn quiet", onclick: async () => { const t = prompt(inChat() ? "Chat name" : "Session name", s.title); if (t?.trim()) await patch("/sessions/" + s.id, { title: t }); } }, "Rename"),
    s && h("button", { class: "btn quiet danger", onclick: async () => {
      if (confirm(inChat() ? "Delete this chat and its attachments?" : "Delete this session? The conversation and its attachments are removed. Files in the project folder stay.")) await api("DELETE", "/sessions/" + s.id);
    } }, "Delete"),
  ].filter(Boolean));
}

function drawEmpty() {
  if (state.open || state.messages.size) return;
  ui.col.replaceChildren(inChat()
    ? h("div", { class: "empty" }, h("h2", {}, `How can I help, ${state.user.name}?`),
      h("p", {}, "Ask anything, or attach pictures and documents to talk about them. Claude can search the web; it doesn’t change any files."))
    : h("div", { class: "empty" }, h("h2", {}, "What should Claude work on?"),
      h("p", {}, "Claude Code works in the folder below, and asks you before it changes files or runs commands.")));
}

// ---- transcript --------------------------------------------------------------------------
function keepBottom(fn) {
  const s = ui.scroll, near = s.scrollHeight - s.scrollTop - s.clientHeight < 120;
  fn();
  if (near) s.scrollTop = s.scrollHeight;
}

function putMessage(m) {
  if (!state.messages.size) ui.col.replaceChildren();
  const old = state.messages.get(m.id)?.el;
  const el = view(m);
  if (old?.tagName === "DETAILS" && old.open) el.open = true;
  state.messages.set(m.id, { m, el });
  if (old) old.replaceWith(el); else ui.col.append(el);
}

function view(m) {
  if (m.type === "user") return h("div", { class: "user", dir: "auto" }, m.files?.length > 0 && h("div", { class: "files" }, m.files.map((f) => chip(f))), m.text,
    m.queued && h("span", { class: "note" }, "Queued until Claude finishes"), m.unsent && h("span", { class: "note" }, "Not sent"));
  if (m.type === "text") return md(m.text);
  if (m.type === "thinking") return h("details", { class: "think" }, h("summary", {}, "Thinking"), h("div", { dir: "auto" }, m.text));
  if (m.type === "tool") return toolView(m);
  if (m.type === "ask") return m.tool === "AskUserQuestion" ? questionView(m) : askView(m);
  if (m.type === "notice") return h("div", { class: "notice " + m.level, role: "status" }, m.text);
  if (m.type === "model") return h("div", { class: "turn" }, `Auto chose ${m.name}`, m.why && `: ${m.why}`);
  if (m.type === "turn") {
    const t = m.seconds < 60 ? `${Math.round(m.seconds)}s` : `${Math.floor(m.seconds / 60)}m ${Math.round(m.seconds % 60)}s`;
    const u = m.used && `used ${num(m.used.five_hour || 0)}% of the 5-hour limit, ${num(m.used.seven_day || 0)}% weekly`;
    return h("div", { class: "turn" }, [m.stopped ? `Stopped after ${t}` : `Done in ${t}`, u].filter(Boolean).join(" · "));
  }
  return h("div");
}

const ARG = ["file_path", "command", "pattern", "path", "notebook_path", "url", "query", "description", "skill"];
const argOf = (input) => { const k = ARG.find((x) => typeof input?.[x] === "string"); return k ? local(input[k]) : ""; };
// Paths inside the project are shown without the project folder.
const local = (text) => { const cwd = state.open?.cwd; return cwd && text.startsWith(cwd + "/") ? text.slice(cwd.length + 1) : text; };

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
  const status = { running: "Running", waiting: "Needs your approval", done: "", error: "Failed", stopped: "Stopped" }[m.state];
  return h("details", { class: "tool" + (m.parent ? " child" : "") },
    h("summary", {}, h("span", { class: "dot " + (["running", "waiting"].includes(m.state) ? m.state : "") }), h("span", { class: "label" }, m.tool), h("span", { class: "arg" }, argOf(m.input)), status && h("span", { class: "st " + m.state }, status)),
    h("div", { class: "body" }, ...inputView(m.tool, m.input), m.result && h("pre", { class: "block" }, m.result)));
}

const SETTLED = { allowed: "You allowed this", always: "You allowed this from now on", denied: "You declined this", expired: "No longer waiting" };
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
      m.can_remember && !plan && h("button", { class: "btn", onclick: () => decide(m, { decision: "always" }, el) }, "Always allow"),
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

let frame;
const scheduleLive = () => { frame ??= requestAnimationFrame(() => { frame = null; keepBottom(drawLive); }); };
function drawLive() {
  const { text, thinking } = state.live, out = [];
  if (text) { const el = md(text); (el.lastElementChild || el).classList.add("live"); out.push(el); }
  else if (state.open?.status === "running") out.push(h("div", { class: "working" }, h("span", { class: "dot running" }), state.choosing ? "Choosing a model…" : thinking ? "Thinking…" : "Working…"));
  ui.live.replaceChildren(...out);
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
    ui.stop = h("button", { class: "btn", onclick: () => post(`/sessions/${state.open.id}/stop`).catch((x) => fail(x)) }, "Stop");
    ui.send = h("button", { class: "btn primary", onclick: send }, "Send");
    const chooser = h("input", { type: "file", multiple: true, hidden: true, onchange: () => { addFiles(chooser.files); chooser.value = ""; } });
    ui.improve = h("button", { class: "btn quiet", title: inChat() ? "Rewrite this message more clearly. You can check it before sending." : "Rewrite this as a clearer prompt. You can check it before sending.", onclick: improve }, "Improve");
    ui.undo = h("button", { class: "btn quiet", onclick: () => { setText(state.before[key]); delete state.before[key]; drawFoot(); } }, "Use my words");
    ui.model = h("button", { class: "btn quiet", "aria-haspopup": "menu", "aria-expanded": "false", onclick: toggleModels });
    ui.models = h("div", { class: "cmds models", role: "menu", hidden: true });
    ui.cmds = h("div", { class: "cmds", role: "listbox", hidden: true });
    ui.files = h("div", { class: "files" });
    ui.setup = !state.open && !inChat() && setupRow();
    ui.foot.replaceChildren(...[ui.setup, h("div", { class: "box" }, ui.cmds, ui.models, ui.files, ui.input,
      h("div", { class: "acts" }, h("button", { class: "btn quiet", title: "Add images or documents. You can also paste or drop them here.", onclick: () => chooser.click() }, "Attach"), chooser, ui.improve, ui.undo, ui.hint, ui.model, ui.stop, ui.send))].filter(Boolean));
    size(); drawModel(); drawFiles();
    if (matchMedia("(min-width: 821px)").matches) ui.input.focus();
  }
  const text = ui.input.value.trim(), files = state.files[key] || [];
  if (!ui.hint.classList.contains("error")) ui.hint.textContent = ui.improving ? "Rewriting…" : busy ? "A message now waits in line" : "";
  ui.stop.hidden = !busy;
  ui.improve.hidden = key in state.before;
  ui.undo.hidden = !(key in state.before) || !!ui.improving;
  ui.improve.disabled = !text || (!inChat() && text.startsWith("/"));
  ui.send.disabled = !!(ui.sending || ui.improving) || files.some((f) => !f.id) || (!text && !files.length);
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
  ui.model.replaceChildren(h("span", { class: "wide" }, "Model: "), value === "auto" && s?.used_model ? `Auto (${modelName(s.used_model)})` : modelName(value));
  if (!ui.models.hidden) drawModels();
}

// One row per model: what it costs and what this account used of it.
function modelRow(m, used, checked, choose) {
  const price = m.price ? (m.free ? "Free" : `${usd(m.price[0])} / ${usd(m.price[1])}`) : "–";
  return h("button", { type: "button", class: "mrow", role: "menuitemradio", "aria-checked": String(checked), onclick: choose, title: used ? `${Math.round(used.tokens).toLocaleString()} tokens this week` : "Not used this week" },
    h("span", { class: "txt" }, h("span", { class: "name" }, m.name), m.about && h("span", { class: "sub" }, m.about)), h("span", {}, price), ...m.cells(used));
}
const planCells = (u) => [h("span", {}, share(u?.five_hour || 0)), h("span", {}, share(u?.seven_day || 0))];

function drawModels() {
  const s = state.open, value = s ? s.model : state.newModel, used = state.limits?.models || {};
  const row = (m) => modelRow({ ...m, cells: planCells }, used[m.id], m.value === value, () => setModel(m.value));
  const now = catalog().filter((m) => !m.older), older = catalog().filter((m) => m.older), wasOpen = ui.models.querySelector("details")?.open;
  ui.models.replaceChildren(
    h("button", { type: "button", class: "auto", role: "menuitemradio", "aria-checked": String(value === "auto"), onclick: () => setModel("auto") }, h("span", { class: "name" }, "Auto"), h("span", { class: "sub" }, "A light model picks the cheapest one that fits each message")),
    h("div", { class: "mrow mhead" }, h("span", {}, "Cheapest first"), h("span", {}, "In / out"), h("span", {}, "5-hour"), h("span", {}, "Weekly")),
    ...(now.length ? now.map(row) : [h("p", { class: "hint" }, "The list appears once Claude has answered.")]),
    ...(older.length ? [h("details", { open: wasOpen || older.some((m) => m.value === value) }, h("summary", {}, "Older models"), ...older.map(row))] : []),
    h("p", { class: "hint" }, "In / out is Claude’s API price per million tokens. Your plan isn’t billed by it, but dearer models use the plan up faster. The percentages are what you used of the whole plan with each model."));
}

function toggleModels() {
  const open = ui.models.hidden;
  ui.models.hidden = !open; ui.model.ariaExpanded = String(open); ui.cmds.hidden = true;
  if (open) { drawModels(); (ui.models.querySelector("[aria-checked=true]") || ui.models.firstChild).focus(); }
}
function closeModels(back) { if (ui.models && !ui.models.hidden) { toggleModels(); if (back) ui.model.focus(); } }
addEventListener("pointerdown", (e) => { if (!ui.models?.contains(e.target) && !ui.model?.contains(e.target)) closeModels(); });
addEventListener("keydown", (e) => {
  if (!ui.models || ui.models.hidden) return;
  if (e.key === "Escape") { e.preventDefault(); closeModels(true); }
  if (!["ArrowDown", "ArrowUp"].includes(e.key)) return;
  e.preventDefault();
  const all = [...ui.models.querySelectorAll("button, summary")].filter((b) => b.offsetParent), at = all.indexOf(document.activeElement);
  all[(at + (e.key === "ArrowDown" ? 1 : -1) + all.length) % all.length].focus();
});

async function setModel(value) {
  closeModels(true);
  try { if (state.open) state.open = await patch("/sessions/" + state.open.id, { model: value }); else state.newModel = value; }
  catch (x) { fail(x); }
  drawModel();
}

// ---- rewriting the prompt
async function improve() {
  const key = ui.footKey, box = ui.input, own = box.value;
  state.before[key] = own; ui.improving = true; box.readOnly = true; drawFoot();
  let text = "";
  try {
    const r = await api("POST", "/improve", { text: own, session: state.open?.id ?? null, kind: inChat() ? "chat" : "code" });
    const reader = r.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let x; !(x = await reader.read()).done;) { text += x.value; state.drafts[key] = box.value = text; if (box === ui.input) size(); }
    if (!text.trim()) throw new Error("The helper sent back nothing.");
  } catch (x) {
    state.drafts[key] = box.value = own; delete state.before[key];
    fail(x instanceof TypeError ? new Error("The rewrite was cut off, so your text is unchanged.") : x);
  }
  ui.improving = false; box.readOnly = false;
  if (box === ui.input) { size(); box.focus(); }
  drawFoot();
}

function size() { ui.input.style.height = "auto"; ui.input.style.height = Math.max(ui.input.scrollHeight, 52) + "px"; }
function fail(x) { ui.hint.className = "error"; ui.hint.textContent = x.message; setTimeout(() => { ui.hint.className = "hint"; drawFoot(); }, 8000); }

function setupRow(cwd = "main") {
  const folders = [...new Set(state.sessions.filter((s) => s.cwd).map((s) => s.cwd))];
  const select = (name, options, value) => h("select", { name }, Object.entries(options).map(([v, t]) => h("option", { value: v, selected: v === value }, t)));
  return h("div", { class: "setup" },
    h("label", { class: "field" }, "Project folder", h("input", { name: "cwd", value: cwd, list: "folders", spellcheck: false, title: `A name is created inside ${state.home}` }), h("datalist", { id: "folders" }, folders.map((f) => h("option", { value: f })))),
    h("label", { class: "field" }, "Permissions", select("mode", MODES)));
}
const readSetup = (el) => Object.fromEntries(["cwd", "mode"].map((n) => [n, el.querySelector(`[name=${n}]`).value]));

async function send() {
  const text = ui.input.value.trim(), key = ui.footKey, files = state.files[key] || [];
  drawFoot();
  if (ui.send.disabled) return;
  ui.sending = true; drawFoot();
  try {
    let s = state.open;
    if (!s) {
      const kind = state.section;
      s = await post("/sessions", { kind, model: state.newModel, ...(kind === "code" ? readSetup(ui.setup) : {}) });
      // The message moves to the new session's box until it is accepted.
      for (const part of ["drafts", "files", "before"]) { if (key in state[part]) state[part][s.id] = state[part][key]; delete state[part][key]; }
      await openNew(s);
    }
    await post(`/sessions/${s.id}/messages`, { text, files: files.map((f) => f.id) });
    for (const part of ["drafts", "files", "before"]) delete state[part][s.id];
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
  const hits = m ? state.commands.filter((c) => c.name.toLowerCase().includes(m[1].toLowerCase())).slice(0, 40) : [];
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
  const val = (name) => d.querySelector(`[name=${name}]`).value;
  const field = (label, name, props = {}) => h("label", { class: "field" }, label, h("input", { name, value: s[name] || "", ...props }));
  const choose = (label, name, options) => h("label", { class: "field" }, label, h("select", { name, onchange: sync }, Object.entries(s[name] in options ? options : { ...options, [s[name]]: s[name] }).map(([v, t]) => h("option", { value: v, selected: v === s[name] }, t))));
  const claude = Object.fromEntries(catalog().filter((m) => !m.older).map((m) => [m.value, m.name + (m.price ? ` (${usd(m.price[0])} / ${usd(m.price[1])})` : "")]));
  const viaClaude = h("div", { class: "stack" }, choose("Helper model, cheapest first", "helper_claude_model", claude), h("p", { class: "hint" }, "Its use counts toward your limits."));
  const list = h("div", { class: "models", role: "menu", "aria-label": "Cheapest models" });
  const viaRouter = h("div", { class: "stack" },
    field("Endpoint", "openrouter_endpoint", { type: "url" }),
    h("div", { class: "two" }, field("API key", "openrouter_key", { type: "password", autocomplete: "off", placeholder: s.openrouter_key_hint ? `Saved (${s.openrouter_key_hint})` : "sk-or-…" }), field("Model", "openrouter_model", { oninput: () => mark() })),
    list, h("p", { class: "hint" }, "Any OpenAI-compatible endpoint works. Its use is billed to that key, not to your Claude limits."));
  const mark = () => list.querySelectorAll("button").forEach((b) => (b.ariaChecked = String(b.dataset.id === val("openrouter_model"))));
  let loaded;
  async function loadModels() {
    if (loaded === s.openrouter_endpoint) return;
    loaded = s.openrouter_endpoint;
    list.replaceChildren(h("p", { class: "hint" }, "Loading the cheapest models…"));
    try {
      const used = state.limits?.models || {};
      list.replaceChildren(h("div", { class: "mrow mhead two-cells" }, h("span", {}, "Cheapest first"), h("span", {}, "In / out"), h("span", {}, "You, this week")), ...(await get("/settings/helper-models")).map((m) => {
        const b = modelRow({ ...m, cells: (u) => [h("span", {}, u ? (u.cost ? "$" + u.cost.toFixed(4) : `${u.tokens.toLocaleString()} tokens`) : "–")] }, used[m.id], false, () => { d.querySelector("[name=openrouter_model]").value = m.id; mark(); });
        b.classList.add("two-cells"); b.dataset.id = m.id; return b;
      }));
      mark();
    } catch (x) { list.replaceChildren(h("p", { class: "hint" }, x.message)); }
  }
  function sync() { const r = val("helper_provider") === "openrouter"; viaRouter.hidden = !r; viaClaude.hidden = r; if (r) loadModels(); }
  async function save() {
    const body = Object.fromEntries(["helper_provider", "helper_claude_model", "openrouter_endpoint", "openrouter_model", "code_model", "chat_model"].map((k) => [k, val(k)]));
    if (val("openrouter_key")) body.openrouter_key = val("openrouter_key");
    Object.assign(s, await api("PUT", "/settings", body).then((r) => r.json()));
    state.codeModel = body.code_model; state.chatModel = body.chat_model; if (!state.open) state.newModel = defaultModel(state.section); drawModel(); sync();
  }
  const act = (fn) => async (e) => { const b = e.target; b.disabled = true; note.className = "hint grow"; note.textContent = ""; try { note.textContent = (await fn()) || ""; } catch (x) { note.className = "error grow"; note.textContent = x.message; } b.disabled = false; };
  const d = dialog(h("h2", {}, "Settings"),
    h("section", {}, h("h3", {}, "Models"), h("div", { class: "two" }, choose("For new chats", "chat_model", { auto: "Auto", ...claude }), choose("For new coding sessions", "code_model", { auto: "Auto", ...claude }))),
    h("section", {}, h("h3", {}, "Helper"), h("p", { class: "hint" }, "A light model that picks the model in Auto and rewrites your text when you press Improve."),
      choose("Provider", "helper_provider", { claude: "Claude", openrouter: "OpenRouter or compatible" }), viaClaude, viaRouter),
    h("section", {}, h("h3", {}, "Accounts"), h("p", { class: "hint" }, "Names, SSH keys and limits are set on the server, in ", h("code", {}, s.accounts_file), "."),
      s.accounts_error && h("p", { class: "error" }, `The file has a problem, so its last good version is in use. ${s.accounts_error}`)),
    h("div", { class: "acts" }, note, h("button", { class: "btn", onclick: act(async () => { await save(); note.textContent = "Asking the helper…"; return `It answered: “${(await post("/settings/test")).reply}”`; }) }, "Save and test helper"), h("button", { class: "btn", onclick: () => d.close() }, "Close"), h("button", { class: "btn primary", onclick: act(async () => { await save(); return "Saved."; }) }, "Save")));
  sync();
}

applyTheme();
boot();
