// Vellum front end: plain JavaScript, no external libraries or CDNs
// (nothing loads from outside the office server).
const $ = (s, el = document) => el.querySelector(s);
const app = $("#app");
let FIRM = "";
let ME = null;

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (p) => (p < 0 ? "−£" : "£") + (Math.abs(p) / 100).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
// A figure in a summary strip: "None", quietly, when it is nothing, instead of a row of noughts.
const fig = (v, shown = v, cls = "") => (v ? `<b class="${cls}">${shown}</b>` : `<b class="nil">None</b>`);
const figMoney = (p, cls = "") => fig(p, p ? money(p) : "", cls);
const ukDate = (d) => (d ? new Date(d + (d.length === 10 ? "T00:00" : "")).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "");
const today = () => new Date().toISOString().slice(0, 10);

function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = err ? "err" : ""; t.hidden = false;
  clearTimeout(t._h); t._h = setTimeout(() => (t.hidden = true), err ? 6000 : 3000);
}

// Someone asked the AI for something after the firm's monthly AI budget ran out: it still runs, and they're told
// in one line (at most every 10 minutes, after any message about the job itself).
let BUDGET_SAID = 0;
function budgetNote() {
  if (Date.now() - BUDGET_SAID < 600000) return;
  BUDGET_SAID = Date.now();
  setTimeout(() => {
    toast(`${FIRM || "The firm"}'s AI budget for this month is used up. What you asked for still runs; automatic AI jobs wait until next month.`);
    const t = $("#toast"); clearTimeout(t._h); t._h = setTimeout(() => (t.hidden = true), 9000);
  }, 3200);
}

async function api(path, opts = {}) {
  const { bg, ...rest } = opts;
  const o = { headers: {}, ...rest };
  if (bg) o.headers["X-Background"] = "1";     // a badge count checking in: not counted as someone using Vellum
  if (o.body && !(o.body instanceof FormData)) { o.headers["Content-Type"] = "application/json"; o.body = JSON.stringify(o.body); }
  const r = await fetch(path, o);
  if (r.status === 401 && path !== "/api/login") {
    let m = ""; try { m = (await r.json()).detail || ""; } catch {}
    showLogin(/signed out/i.test(m) ? m : ""); throw new Error("Please sign in");
  }
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new Error(typeof m === "string" ? m : JSON.stringify(m)); }
  if (r.headers.get("X-AI-Budget") === "used-up") budgetNote();
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r;
}

// Buttons and rows in generated markup name their action in data attributes, never in inline
// script, so the page can refuse to run any script that isn't Vellum's own (see the server's CSP).
const CALLABLE = new Set(["decidePay", "closeModal", "print", "closeComplaint", "delTask", "delTime", "delTpl", "destroyFile", "discharge",
  "dismissTask", "reverseTx", "reviewById", "rmItem", "signOff", "xeroRetry", "workOutTask"]);
document.addEventListener("click", (e) => {
  const c = e.target.closest("[data-call]");
  if (c && CALLABLE.has(c.dataset.call) && typeof window[c.dataset.call] === "function") {
    window[c.dataset.call](...["a1", "a2"].filter((k) => k in c.dataset).map((k) => c.dataset[k]));
  }
  const cp = e.target.closest("[data-copy], [data-copy-from]");
  if (cp) {
    const text = "copy" in cp.dataset ? cp.dataset.copy : (document.querySelector(cp.dataset.copyFrom) || {}).textContent || "";
    navigator.clipboard.writeText(text).then(() => toast("Copied"), () => toast("Couldn't copy", true));
  }
  const sel = e.target.closest("[data-select]");
  if (sel && sel.select) sel.select();
  const go = e.target.closest("[data-href]");
  if (go) location.hash = go.dataset.href;
});
document.addEventListener("change", (e) => {
  const t = e.target.closest("[data-done-task]");
  if (t) window.doneTask(t.dataset.doneTask, t.checked);
});

// ---------- login ----------
const MARK = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="1.14 18.99 195.01 195.01" aria-hidden="true" fill="currentColor"><g transform="translate(32.79 64.0) scale(0.10239)"><path d="M274 0V4Q272 9 271.0 19.0Q270 29 270 37Q270 68 278.5 105.5Q287 143 311 199L754 1198L1182 207Q1197 170 1214.0 126.0Q1231 82 1231 37Q1231 25 1229.0 16.5Q1227 8 1225 4V0H1430V4Q1411 23 1384.0 72.0Q1357 121 1325 193L752 1465H672L129 242Q110 199 89.5 159.0Q69 119 51.0 86.5Q33 54 19.0 32.0Q5 10 0 4V0Z"/></g><g transform="translate(47.12 64.00) rotate(-28.81) scale(0.95)"><path fill-rule="evenodd" d="M0,0 C2.2,-6 8.6,-17 10.6,-29 C11.6,-35 10.4,-39.5 7.4,-43 L7.4,-50 L-7.4,-50 L-7.4,-43 C-10.4,-39.5 -11.6,-35 -10.6,-29 C-8.6,-17 -2.2,-6 0,0 Z M-0.75,-2.6 L0.75,-2.6 L0.75,-24 L-0.75,-24 Z M0,-29.1 A2.5,2.5 0 1 0 0,-24.1 A2.5,2.5 0 1 0 0,-29.1 Z M-9.4,-37.65 Q0,-33.65 9.4,-37.65 L9.4,-36.75 Q0,-32.75 -9.4,-36.75 Z"/></g></svg>`;   // the Vellum mark (V and pen nib), coloured by its box
async function showLogin(note = "") {
  if (document.body.classList.contains("authed") || note) { try { closeModal(); closeAsk(); } catch {} }
  document.body.classList.remove("authed");
  if (location.hash.startsWith("#search=") || location.hash.startsWith("#/doc")) sessionStorage.setItem("afterLogin", location.hash);
  const st = await (await fetch("/api/setup-needed")).json();
  if (st.needed) return showSetup(st.code);
  setFirm(st.firm);
  app.innerHTML = `<div class="card login"><div class="mark">${MARK}</div><h1>Sign in to Vellum</h1><p class="sub">${esc(FIRM)}</p>
    ${note ? `<div class="notebox small">${esc(note)}</div>` : ""}
    <form id="lf"><label>Username</label><input name="u" autocomplete="username" autofocus>
    <label>Password</label><input name="p" type="password" autocomplete="current-password">
    <div id="codebox" hidden><label>6-digit code from your phone</label><input name="code" inputmode="numeric" autocomplete="one-time-code"></div>
    <p><button>Sign in</button></p></form></div>`;
  $("#lf").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      const r = await api("/api/login", { method: "POST", body: { username: f.u.value, password: f.p.value, code: f.code?.value || null } });
      if (r.need_code) { $("#codebox").hidden = false; f.code.focus(); return; }
      if (r.setup_2fa) return show2fa(r.setup_2fa);
      boot();
    } catch (err) { toast(err.message, true); }
  };
}

function showSetup(needCode) {
  app.innerHTML = `<div class="card login" style="max-width:440px"><div class="mark">${MARK}</div><h1>Welcome to Vellum</h1>
    <p>First, create the office admin account. This person can add staff and see backups.</p>
    <form id="sf"><label>Your name</label><input name="name" required><label>Username</label><input name="username" required>
    <label>Password (at least 10 characters)</label><input name="password" type="password" required minlength="10">
    ${needCode ? `<label>Set-up code (shown when the server was set up)</label><input name="setup_code" required autocomplete="off">` : ""}
    <p><button>Create admin account</button></p></form></div>`;
  $("#sf").onsubmit = async (e) => {
    e.preventDefault();
    try { await api("/api/setup", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Done. Now sign in."); showLogin(); }
    catch (err) { toast(err.message, true); }
  };
}

function show2fa(tok) {
  app.innerHTML = `<div class="card login" style="max-width:460px"><div class="mark">${MARK}</div><h1>One more step</h1>
    <p>To keep client files safe, Vellum asks for a 6-digit code from your phone each time you sign in.</p>
    <ol style="line-height:1.7"><li>On your phone, install <b>Microsoft Authenticator</b> (or Google Authenticator).</li>
    <li>In the app, tap <b>+</b>, then <b>scan a QR code</b>, and point it at this:</li></ol>
    <img src="/api/2fa/qr/${tok}" alt="QR code" style="width:200px;display:block;margin:8px auto;background:#fff">
    <form id="tf"><label>3. Type the 6 numbers the app shows</label><input name="code" inputmode="numeric" autocomplete="one-time-code" autofocus>
    <p><button>Finish</button></p></form></div>`;
  $("#tf").onsubmit = async (e) => {
    e.preventDefault();
    try { await api("/api/2fa/confirm", { method: "POST", body: { token: tok, code: e.target.code.value } }); toast("All set. Next time, just type the code."); boot(); }
    catch (err) { toast(err.message, true); }
  };
}

// Leaving a screen of client details open is a confidentiality risk, so after a spell without use
// (Settings, default an hour) Vellum signs out and clears the screen. Never while a meeting is recording.
let BOOTED = false, LAST_USE = Date.now();
function watchIdle() {
  ["pointerdown", "keydown", "wheel", "touchstart"].forEach((ev) => document.addEventListener(ev, () => (LAST_USE = Date.now()), { passive: true, capture: true }));
  setInterval(async () => {
    if (!document.body.classList.contains("authed") || REC || !ME) return;
    const mins = ME.idle_minutes || 60;
    if (Date.now() - LAST_USE < mins * 60000) return;
    try { await fetch("/api/logout", { method: "POST" }); } catch {}
    ME = null;
    showLogin(`You were signed out because Vellum wasn't used for ${mins} minutes. Please sign in again.`);
  }, 30000);
}

async function boot() {
  // ask first whether there is a session at all, so the sign-in page opens without a failed request
  try { if ((await (await fetch("/api/session")).json()).signed_in === false) return showLogin(""); } catch {}
  try { ME = await api("/api/me"); } catch { return; }
  document.body.classList.add("authed");
  $("#who").textContent = ME.name;
  setFirm(ME.firm || "");
  $("#avatar").textContent = ME.name.split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  $("#stafflink").hidden = ME.role !== "admin";
  $("#reportslink").hidden = ME.role !== "admin";
  topActions(); refreshMailCount(); refreshAlertCount();
  if (!BOOTED) {
    BOOTED = true;
    setInterval(refreshMailCount, 120000); setInterval(refreshAlertCount, 180000);
    setInterval(checkCalls, 45000); setTimeout(checkCalls, 4000);
    watchIdle();
  }
  const after = sessionStorage.getItem("afterLogin");
  if (after) { sessionStorage.removeItem("afterLogin"); if (location.hash !== after) { location.hash = after; return; } }
  route();
}
function setFirm(f) {
  FIRM = f || FIRM;
  const s = document.querySelector(".brand small"); if (s) s.textContent = FIRM;
  document.title = FIRM ? `Vellum · ${FIRM}` : "Vellum";
}
// Page colour: each person picks vellum (cream paper, the default), white or dark. Saved on this computer.
function setTheme(t) {
  if (t === "white" || t === "dark") document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
  localStorage.setItem("vellum-theme", t);
  const mc = document.querySelector('meta[name="theme-color"]'); if (mc) mc.content = "#13223a";
}
$("#themebtn").onclick = (e) => {
  e.stopPropagation(); hideMenu();
  const cur = ["white", "dark"].includes(document.documentElement.dataset.theme) ? document.documentElement.dataset.theme : "vellum";
  const m = document.createElement("div"); m.className = "ctxmenu";
  m.innerHTML = `<div class="hdr">Page colour</div><div class="theme-pick">
    <button data-t="vellum" class="${cur === "vellum" ? "on" : ""}"><i style="background:linear-gradient(135deg,#13223a 34%,#ede6d4 34%,#ede6d4 67%,#faf6ec 67%)"></i>Vellum</button>
    <button data-t="white" class="${cur === "white" ? "on" : ""}"><i style="background:linear-gradient(135deg,#13223a 34%,#f5f5f2 34%,#f5f5f2 67%,#fff 67%)"></i>White</button>
    <button data-t="dark" class="${cur === "dark" ? "on" : ""}"><i style="background:linear-gradient(135deg,#13223a 34%,#0f141c 34%,#0f141c 67%,#161c26 67%)"></i>Dark</button></div>`;
  document.body.append(m);
  const r = e.currentTarget.getBoundingClientRect();
  m.style.left = Math.max(8, r.left - 60) + "px"; m.style.top = (r.top - m.offsetHeight - 8) + "px";
  m.querySelectorAll("[data-t]").forEach((b) => (b.onclick = () => { setTheme(b.dataset.t); hideMenu(); }));
  setTimeout(() => document.addEventListener("click", hideMenu, { once: true }));
};
$("#logout").onclick = async () => { await api("/api/logout", { method: "POST" }); showLogin(); };
$("#who").onclick = (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); showMenu(r.left, r.top - (DESK ? 170 : 132), [
  ...(DESK ? [{ label: "Vellum app…", fn: () => DESK.menu(r.left, r.top - 8) }] : []),   // desktop app: address, updates, text size
  { label: "Vellum on your phone", fn: () => (location.hash = "#/phone") },
  { label: "Page colour…", fn: () => $("#themebtn").click() },
  { label: "Sign out", fn: () => $("#logout").click() }]); };
$("#search").onfocus = $("#search").onclick = () => { $("#search").blur(); openPalette(""); };
window.onhashchange = () => { document.body.classList.remove("menu-open"); route(); };
$("#menu").onclick = () => document.body.classList.toggle("menu-open");
// Microphone next to Find anything: press, say "Amina's refusal letter", press again.
(() => {
  const b = $("#searchmic"); let rec = null, chunks = [];
  b.onclick = async () => {
    if (rec) { rec.stop(); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch { return toast("Allow the microphone when the browser asks.", true); }
    chunks = []; rec = new MediaRecorder(stream);
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop()); rec = null; b.classList.remove("rec"); b.disabled = true;
      const fd = new FormData(); fd.append("audio", new Blob(chunks, { type: chunks[0]?.type || "audio/webm" }), "q.webm");
      try { const r = await api("/api/voice/text", { method: "POST", body: fd }); if (r.text) { const q = r.text.replace(/[.?!]+$/, "").replace(/^(find|open|show me|search for|get)\s+/i, "");
        const res = await api("/api/search?q=" + encodeURIComponent(q)); const [top, next] = res;
        if (top && top.score >= 80 && (!next || top.score - next.score >= 20)) openResult(top); else openPalette(q); } else toast("Didn't catch that.", true); }
      catch (e) { toast(e.message, true); }
      b.disabled = false;
    };
    rec.start(); b.classList.add("rec"); toast("Listening… press the microphone again when you've finished");
  };
})();
$("#scrim").onclick = () => document.body.classList.remove("menu-open");
function markNav() {
  const first = (location.hash.slice(2).split(/[/?]/)[0]) || "";
  const sect = ["matter", "bundle", "doc", "new", "agent", "review"].includes(first) ? "matters" : ["import", "howwework"].includes(first) ? "staff" : first;
  document.querySelectorAll("#side nav a").forEach((a) => a.classList.toggle("on", a.dataset.nav === sect));
}

function route() {
  if (!ME) return;
  closeModal(); hideMenu();
  markNav();
  if (location.hash.startsWith("#search=")) return voiceSearch(decodeURIComponent(location.hash.slice(8).replace(/\+/g, " ")));
  const h = location.hash.slice(1) || "/";
  const [path, qs] = h.split("?");
  const q = new URLSearchParams(qs || "");
  const parts = path.split("/").filter(Boolean);
  window.scrollTo(0, 0);
  if (!parts.length) return viewToday();
  if (parts[0] === "matters") return viewMatters(q.get("q") || "");
  if (parts[0] === "enquiries") return viewEnquiries(parts[1]);
  if (parts[0] === "new") return viewNew();
  if (parts[0] === "matter") return viewMatter(+parts[1], parts[2] || "overview");
  if (parts[0] === "bundle") return viewBundle(+parts[1]);
  if (parts[0] === "staff") return viewStaff(parts[1]);
  if (parts[0] === "doc") return viewDoc(+parts[1]);
  if (parts[0] === "import") return viewImport();
  if (parts[0] === "accounts") return viewAccounts();
  if (parts[0] === "phone") return viewPhone();
  if (parts[0] === "cover") return viewCover(+parts[1]);
  if (parts[0] === "law") return viewLaw();
  if (parts[0] === "calendar") return viewCalendar();
  if (parts[0] === "todo") return viewTodo();
  if (parts[0] === "compliance") return viewCompliance();
  if (parts[0] === "time") return viewTime(q.get("day") || "");
  if (parts[0] === "reports") return viewReports();
  if (parts[0] === "mail") return viewMail();
  if (parts[0] === "check") return viewCheck();
  if (parts[0] === "meeting") return viewMeeting(+parts[1]);
  if (parts[0] === "agent") return viewAgentJob(+parts[1]);
  if (parts[0] === "review") return viewReview(+parts[1]);
  if (parts[0] === "howwework") return viewHowWeWork();
  if (parts[0] === "assistant" || parts[0] === "claude") { if (q.get("matter")) { askAssistant(+q.get("matter"), ""); location.replace("#/matter/" + +q.get("matter")); return; } return viewClaude(); }
  app.innerHTML = "<p>Page not found.</p>";
}

const AREA_LABELS = { immigration: "Immigration", family: "Family", other: "Other" };
const areaPill = (a) => `<span class="pill area-${esc(a || "other")} ${a === "family" ? "fam" : a === "immigration" ? "imm" : ""}">${esc(AREA_LABELS[a] || "Other")}</span>`;

function matterTable(ms, cols = "full") {
  if (!ms.length) return `<p class="muted" style="padding:16px 20px;margin:0">Nothing here.</p>`;
  return `<table><tr><th>Ref</th><th>Client</th><th>Matter</th><th>Next date</th><th class="num">Owed</th></tr>
  ${ms.map((m) => `<tr class="click" data-href="#/matter/${m.id}">
    <td>${esc(m.ref)}</td><td>${esc(m.client)}</td><td>${areaPill(m.area)} ${esc(m.title)}</td>
    <td>${ukDate(m.next_date)}<div class="muted">${esc(m.next_date_note || "")}</div></td>
    <td class="num ${m.owed > 0 ? "owed" : "paid"}">${m.owed > 0 ? money(m.owed) : "Paid up"}</td></tr>`).join("")}</table>`;
}

// ---------- My to-do: tasks, deadlines Vellum found in emails and documents ----------
function todoRow(t, showMatter = true) {
  const t0 = today();
  const late = t.due_date && t.due_date < t0;
  if (t.rule && t.workflow && t.matter_id) TASK_CTX[t.id] = { id: t.matter_id, area: t.area, ref: t.ref, rule: t.rule };
  return `<div class="todo ${t.urgent ? "urgent" : ""} ${late ? "late" : ""}" data-id="${t.id}">
    <input type="checkbox" title="Done" data-done-task="${t.id}">
    <div class="grow"><div class="tt">${t.urgent ? `<span class="pill bad">Urgent</span> ` : ""}${esc(t.title)}</div>
      <div class="muted small">${showMatter && t.ref ? `<a href="#/matter/${t.matter_id}">${esc(t.client)} · ${esc(t.ref)}</a>` : ""}
      ${t.auto ? ` · Vellum found this in <a href="#/doc/${t.source_doc_id}">${esc(t.source_name || "a document")}</a>${t.source_quote ? `: “${esc(t.source_quote.slice(0, 160))}”` : ""}` : ""}</div></div>
    <div class="due ${late ? "owed" : ""}">${t.due_date ? ukDate(t.due_date) : ""}</div>
    ${t.rule && t.workflow && t.matter_id ? `<button class="link small" data-call="workOutTask" data-a1="${t.id}">Work it out</button>` : ""}
    ${t.auto ? `<button class="link small" data-call="dismissTask" data-a1="${t.id}" title="Not a real task">Not needed</button>` : ""}</div>`;
}
const TASK_CTX = {};
window.workOutTask = (id) => { const c = TASK_CTX[id]; if (c) deadlineModal(c, { rule: c.rule, task_id: +id }); };
window.dismissTask = async (id) => { await api(`/api/tasks/${id}/dismiss`, { method: "POST" }); toast("Removed"); route(); };
function todoGroups(tasks) {
  const t0 = today(); const wk = new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10);
  const g = [["Overdue", (t) => t.due_date && t.due_date < t0], ["Today", (t) => t.due_date === t0], ["Next 7 days", (t) => t.due_date > t0 && t.due_date <= wk],
    ["Later", (t) => t.due_date > wk], ["No date", (t) => !t.due_date]];
  return g.map(([l, f]) => { const ts = tasks.filter(f); return ts.length ? `<h3 class="tgroup">${l} <span class="muted">${ts.length}</span></h3><div class="card flush">${ts.map((t) => todoRow(t)).join("")}</div>` : ""; }).join("")
    || `<div class="card"><p class="muted" style="margin:0">Nothing to do. Deadlines Vellum spots in new emails and documents will appear here.</p></div>`;
}
// ---------- My to-do: lists on the left, the chosen list on the right ----------
const REM_LISTS = {
  today: { t: "Today", c: "var(--primary)", ic: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>' },
  scheduled: { t: "Scheduled", c: "var(--primary)", ic: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4M8 14h2M14 14h2"/>' },
  all: { t: "All", c: "var(--primary)", ic: '<path d="M4 6h16M4 12h16M4 18h16"/>' },
  urgent: { t: "Urgent", c: "var(--warn)", ic: '<path d="M5 21V4M5 4h12l-2 4 2 4H5"/>' },
  found: { t: "Found in post", c: "var(--primary)", ic: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>' },
  done: { t: "Completed", c: "var(--primary)", ic: '<path d="m5 12 5 5 9-10"/>' },
};
let REM = { list: localStorage.getItem("cbRem") || "today", who: "" };
function remDue(d) {
  if (!d) return "";
  const t0 = today(), tm = new Date(Date.now() + 864e5).toISOString().slice(0, 10);
  if (d === t0) return "Today"; if (d === tm) return "Tomorrow";
  const x = new Date(d + "T00:00"); const sameYear = x.getFullYear() === new Date().getFullYear();
  return x.toLocaleDateString("en-GB", { weekday: d < t0 ? undefined : "short", day: "numeric", month: "short", year: sameYear ? undefined : "numeric" });
}
async function viewTodo(who) {
  if (who !== undefined) REM.who = who;
  const r = await api("/api/todo" + (REM.who ? "?who=" + encodeURIComponent(REM.who) : ""));
  const t0 = today(); const open = r.tasks;
  const matters = {}; open.forEach((t) => { if (t.matter_id) (matters[t.matter_id] = matters[t.matter_id] || { id: t.matter_id, name: t.client, ref: t.ref, n: 0 }).n++; });
  const pick = {
    today: open.filter((t) => t.due_date && t.due_date <= t0), scheduled: open.filter((t) => t.due_date), all: open,
    urgent: open.filter((t) => t.urgent), found: open.filter((t) => t.auto), done: r.done || [],
  };
  if (!localStorage.getItem("cbRem") && REM.list === "today" && !pick.today.length && open.length) REM.list = pick.scheduled.length ? "scheduled" : "all";
  const isMatter = REM.list.startsWith("m");
  if (isMatter && !matters[REM.list.slice(1)]) REM.list = "today";
  const L = isMatter ? { t: matters[REM.list.slice(1)].name, c: "#2c6a3a", sub: matters[REM.list.slice(1)].ref } : REM_LISTS[REM.list];
  const items = isMatter ? open.filter((t) => String(t.matter_id) === REM.list.slice(1)) : pick[REM.list];
  const row = (t) => {
    const late = !t.done && t.due_date && t.due_date < t0;
    const sub = [t.due_date ? `<span class="${late ? "late" : ""}">${remDue(t.due_date)}</span>` : "",
      !isMatter && t.ref ? `<a href="#/matter/${t.matter_id}">${esc(t.client)}</a>` : "",
      t.kind === "hearing" ? "Hearing" : t.kind === "deadline" ? "Deadline" : "",
      t.auto ? `From <a href="#/doc/${t.source_doc_id}">${esc(t.source_name || "a document")}</a>` : ""].filter(Boolean).join('<span class="dot">·</span>');
    return `<div class="rrow ${t.done ? "is-done" : ""}" data-id="${t.id}">
      <button class="rcheck" style="--c:${L.c}" title="${t.done ? "Not done" : "Done"}" aria-label="Done"></button>
      <div class="rbody"><div class="rtitle">${esc(t.title)}</div>${sub ? `<div class="rsub">${sub}</div>` : ""}
        ${t.auto && t.source_quote ? `<div class="rnote">“${esc(t.source_quote.slice(0, 200))}”</div>` : ""}</div>
      ${t.urgent ? `<span class="rflag" title="Urgent"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M5 21V4h12l-2 4 2 4H6v9z"/></svg></span>` : ""}
      <button class="rinfo" title="Details" aria-label="Details"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01" stroke-linecap="round"/></svg></button></div>`;
  };
  let listHtml;
  if (REM.list === "scheduled") {
    const groups = {}; items.forEach((t) => { const k = t.due_date < t0 ? "Overdue" : remDue(t.due_date); (groups[k] = groups[k] || []).push(t); });
    listHtml = Object.entries(groups).map(([k, ts]) => `<h3 class="rgroup ${k === "Overdue" ? "late" : ""}">${esc(k)}</h3>${ts.map(row).join("")}`).join("");
  } else if (REM.list === "all") {
    const groups = {}; items.forEach((t) => { const k = t.client ? `${t.client} · ${t.ref}` : "Not on a matter"; (groups[k] = groups[k] || []).push(t); });
    listHtml = Object.entries(groups).map(([k, ts]) => `<h3 class="rgroup">${esc(k)}</h3>${ts.map(row).join("")}`).join("");
  } else listHtml = items.map(row).join("");
  const others = open.length - items.length;
  const empty = REM.list === "done" ? "Nothing completed in the last two weeks." : REM.list === "found" ? "Dates Vellum finds in new emails, letters and scans appear here."
    : REM.list === "today" && open.length ? `Nothing due today. <button class="link" data-list="${pick.scheduled.length ? "scheduled" : "all"}">See the ${others} other to-do${others === 1 ? "" : "s"}</button>`
    : "All done.";
  const tile = (k) => { const x = REM_LISTS[k]; return `<button class="rtile ${REM.list === k ? "on" : ""}" data-list="${k}" style="--c:${x.c}"><span class="ric"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${x.ic}</svg></span><b>${k === "done" || !pick[k].length ? "" : pick[k].length}</b><span class="rl">${x.t}</span></button>`; };
  app.innerHTML = `<div class="rem full">
    <aside class="rem-side">
      <div class="rtiles">${["today", "scheduled", "all", "urgent", "found", "done"].map(tile).join("")}</div>
      ${Object.keys(matters).length ? `<h4>Matters</h4>${Object.values(matters).sort((x, y) => x.name.localeCompare(y.name)).map((m) => `<button class="rlist ${REM.list === "m" + m.id ? "on" : ""}" data-list="m${m.id}"><span class="rdot"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M8 7h10M8 12h10M8 17h10"/><circle cx="4.5" cy="7" r=".6" fill="currentColor"/><circle cx="4.5" cy="12" r=".6" fill="currentColor"/><circle cx="4.5" cy="17" r=".6" fill="currentColor"/></svg></span><span class="grow">${esc(m.name)}</span><b>${m.n}</b></button>`).join("")}` : ""}
      ${ME.role === "admin" ? `<div class="rwho"><label>Showing the list for</label><select id="tdwho">${r.people.map((p) => `<option ${p === r.who ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></div>` : ""}
    </aside>
    <section class="rem-main">
      <div class="rhead"><div><h1>${esc(L.t)}</h1>${L.sub ? `<div class="muted">${esc(L.sub)}${r.who !== ME.name ? " · " + esc(r.who) : ""}</div>` : r.who !== ME.name ? `<div class="muted">${esc(r.who)}'s list</div>` : ""}</div><span class="rcount" style="color:${L.c}">${REM.list === "done" || !items.length ? "" : items.length}</span></div>
      <div class="rlistbody">${listHtml || `<div class="rempty">${empty}</div>`}
        ${REM.list !== "done" ? `<form class="rrow rnew" id="rnew" data-nomic><span class="rcheck ghost"></span><div class="rbody"><input name="title" placeholder="New reminder" autocomplete="off">
          <div class="rnew-opts" hidden><input type="date" name="due_date" value="${REM.list === "today" ? t0 : ""}" title="When"><span class="rm-wrap"><input id="rnm" placeholder="Matter (optional)" autocomplete="off" value="${isMatter ? esc(L.t + " · " + L.sub) : ""}"><span class="pick" id="rnml"></span></span><label class="tick"><input type="checkbox" name="urgent" ${REM.list === "urgent" ? "checked" : ""}> Urgent</label><button class="small">Add</button></div></div></form>` : ""}
      </div>
    </section></div>`;
  app.querySelectorAll("[data-list]").forEach((b) => (b.onclick = () => { REM.list = b.dataset.list; localStorage.setItem("cbRem", REM.list); viewTodo(); }));
  if ($("#tdwho")) $("#tdwho").onchange = (e) => viewTodo(e.target.value);
  const byId = {}; [...open, ...(r.done || [])].forEach((t) => (byId[t.id] = t));
  app.querySelectorAll(".rrow[data-id]").forEach((el) => {
    const t = byId[el.dataset.id];
    el.querySelector(".rcheck").onclick = async () => {
      const done = !t.done; el.classList.toggle("ticked", done);
      await api("/api/tasks/" + t.id, { method: "PATCH", body: { done: done ? 1 : 0 } });
      setTimeout(() => { refreshMailCount(); viewTodo(); }, 650);
    };
    el.querySelector(".rinfo").onclick = () => remDetails(t, r.people);
    const tt = el.querySelector(".rtitle");
    tt.ondblclick = tt.onclick = () => {
      if (tt.isContentEditable || t.done) return;
      tt.contentEditable = "true"; tt.focus(); document.getSelection().selectAllChildren(tt); document.getSelection().collapseToEnd();
      tt.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); tt.blur(); } if (e.key === "Escape") { tt.textContent = t.title; tt.blur(); } };
      tt.onblur = async () => { tt.contentEditable = "false"; const v = tt.textContent.trim(); if (v && v !== t.title) { await api("/api/tasks/" + t.id, { method: "PATCH", body: { title: v } }); t.title = v; } else tt.textContent = t.title; };
    };
  });
  const f = $("#rnew");
  if (f) {
    const opts = f.querySelector(".rnew-opts");
    f.title.onfocus = () => (opts.hidden = false);
    const pickedMatter = matterPicker(f.querySelector("#rnm"), f.querySelector("#rnml"));
    f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f)); if (!v.title.trim()) return;
      await api("/api/tasks", { method: "POST", body: { title: v.title, due_date: v.due_date || null, urgent: !!v.urgent, assigned_to: r.who, matter_id: pickedMatter() || (isMatter ? +REM.list.slice(1) : null) } });
      refreshMailCount(); await viewTodo(); const n = $("#rnew"); if (n) n.title.focus(); };
    f.title.onkeydown = (e) => { if (e.key === "Escape") { f.title.value = ""; f.title.blur(); opts.hidden = true; } };
  }
}
function remDetails(t, people) {
  const b = openModal("Details", `<form class="form" id="rdf">
    <input name="title" class="big" value="${esc(t.title)}" required>
    <div class="row"><div><label>Date</label><input type="date" name="due_date" value="${esc(t.due_date || "")}"></div>
      <div><label>For</label><select name="assigned_to">${people.map((p) => `<option ${p === t.assigned_to ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></div>
      <div><label>What is it?</label><select name="kind"><option value="">Task</option>${["hearing", "deadline", "appointment"].map((k) => `<option value="${k}" ${t.kind === k ? "selected" : ""}>${k[0].toUpperCase() + k.slice(1)}</option>`).join("")}</select></div></div>
    <label class="tick" style="margin-top:12px!important"><input type="checkbox" name="urgent" ${t.urgent ? "checked" : ""}> Urgent</label>
    ${t.ref ? `<p class="muted" style="margin:12px 0 0">Matter: <a href="#/matter/${t.matter_id}" data-call="closeModal">${esc(t.client)} · ${esc(t.ref)}</a></p>` : ""}
    ${t.auto ? `<div class="notebox small" style="margin-top:12px">Vellum found this in <a href="#/doc/${t.source_doc_id}" data-call="closeModal">${esc(t.source_name || "a document")}</a>${t.source_quote ? `: “${esc(t.source_quote)}”` : ""}. Check the date against the document.</div>` : ""}
    <div class="modal-foot"><button type="button" class="link" id="rddel" style="color:var(--bad)">${t.auto ? "Not a real task" : "Delete"}</button><button type="button" class="secondary" data-call="closeModal">Cancel</button><button>Save</button></div></form>`);
  const f = b.querySelector("#rdf");
  f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f));
    await api("/api/tasks/" + t.id, { method: "PATCH", body: { title: v.title, due_date: v.due_date || null, assigned_to: v.assigned_to, kind: v.kind || null, urgent: v.urgent ? 1 : 0 } });
    closeModal(); viewTodo(); };
  b.querySelector("#rddel").onclick = async () => {
    if (t.auto) await api(`/api/tasks/${t.id}/dismiss`, { method: "POST" });
    else { if (!await askConfirm("Delete this reminder?")) return; await api("/api/tasks/" + t.id, { method: "DELETE" }); }
    closeModal(); refreshMailCount(); viewTodo(); };
}

// ---------- time from the file (6-minute units, always rounded up) ----------
async function timeFromFile(m) {
  const b = openModal("Work out time from the file", `<p class="muted" style="margin-top:0">Vellum looks at every email, letter, document and note on this matter and suggests how long each took, in 6-minute units (anything part of a unit counts as a whole unit). Check the units, set the rate, then save.</p>
    <div class="row" style="align-items:flex-end"><div><label>Only items from (optional)</label><input type="date" id="tfsince"></div><div style="flex:0"><button id="tfgo">Work it out</button></div></div><div id="tfout"></div>`, { wide: true });
  b.querySelector("#tfgo").onclick = async (e) => {
    e.target.disabled = true; e.target.textContent = "Reading the file…"; const out = b.querySelector("#tfout");
    out.innerHTML = `<p class="muted">This takes up to a minute for a big file.</p>`;
    try {
      const r = await api(`/api/matters/${m.id}/time-estimate`, { method: "POST", body: { since: b.querySelector("#tfsince").value || null } });
      if (!r.items.length) { out.innerHTML = `<p class="muted">Nothing on the file to estimate.</p>`; return; }
      out.innerHTML = `<div class="row" style="align-items:flex-end;margin-top:12px"><div><label>Hourly rate (£, before VAT)</label><input id="tfrate" type="number" step="0.01" value="${r.rate || ""}"></div>
        <div class="grow"></div><div class="muted small" style="flex:2">Ticked items already recorded are left unticked.</div></div>
        <div class="pick tall" style="max-height:46vh"><table class="sugg"><tr><th></th><th>Date</th><th>Work</th><th>Units</th></tr>
        ${r.items.map((it, i) => `<tr data-i="${i}"><td><input type="checkbox" ${it.done ? "" : "checked"}></td><td class="muted small" style="white-space:nowrap">${ukDate(it.date)}</td>
          <td><input class="desc" value="${esc(it.description)}"><div class="muted small">${esc(it.name)}${it.done ? " · already recorded" : ""}</div></td>
          <td><input type="number" min="1" value="${it.units}" style="width:70px"></td></tr>`).join("")}</table></div>
        <div class="stats" style="margin-top:12px" id="tftot"></div>
        <div class="modal-foot"><span class="muted small">AI cost about £${r.cost_gbp.toFixed(2)}</span><button id="tfsave">Record this time</button></div>`;
      const rows = () => [...out.querySelectorAll("tr[data-i]")].filter((tr) => tr.querySelector("input[type=checkbox]").checked).map((tr) => {
        const it = r.items[+tr.dataset.i]; return { key: it.key, date: it.date, description: tr.querySelector(".desc").value, units: +tr.querySelector("input[type=number]").value }; });
      const total = () => { const u = rows().reduce((s, x) => s + x.units, 0); const rate = +out.querySelector("#tfrate").value || 0; const net = u * 6 / 60 * rate;
        out.querySelector("#tftot").innerHTML = `<div><span>Units</span><b>${u}</b></div><div><span>Time</span><b>${Math.floor(u * 6 / 60)}h ${(u * 6) % 60}m</b></div>
          <div><span>Value</span><b>£${net.toFixed(2)}</b></div><div><span>With VAT (20%)</span><b>£${(net * 1.2).toFixed(2)}</b></div>`; };
      out.oninput = total; out.onchange = total; total();
      out.querySelector("#tfsave").onclick = async () => {
        const rs = rows(); if (!rs.length) return toast("Tick at least one item", true);
        const s = await api(`/api/matters/${m.id}/time-estimate/save`, { method: "POST", body: { rows: rs, rate: +out.querySelector("#tfrate").value || 0 } });
        closeModal(); toast(`Recorded ${s.saved} time entries`); route(); };
    } catch (err) { out.innerHTML = `<div class="warnbox">${esc(err.message)}</div>`; }
    e.target.disabled = false; e.target.textContent = "Work it out again";
  };
}

// ---------- currency: pounds at the OANDA rate ----------
function currencyTool(m) {
  const b = openModal("Convert to pounds (OANDA rate)", `<p class="muted" style="margin-top:0">The Home Office uses OANDA's rate on the date of the application. Vellum keeps every rate it uses, with its date and source.</p>
    <form class="form" id="fxf"><div class="row"><div><label>Amount</label><input name="amount" type="number" step="0.01" required></div>
    <div><label>Currency</label><input name="currency" placeholder="e.g. BDT, PKR, USD" required maxlength="3" style="text-transform:uppercase"></div>
    <div><label>Rate on</label><input name="on" type="date" value="${today()}"></div></div>
    <div class="modal-foot"><button>Convert</button></div></form><div id="fxout"></div>`);
  b.querySelector("#fxf").onsubmit = async (e) => {
    e.preventDefault(); const v = Object.fromEntries(new FormData(e.target)); const out = b.querySelector("#fxout");
    out.innerHTML = `<p class="muted">Getting the OANDA rate…</p>`;
    const r = await api(`/api/fx?currency=${encodeURIComponent(v.currency)}&amount=${v.amount}&on=${v.on}`);
    if (r.needed) {
      out.innerHTML = `<div class="warnbox">Vellum couldn't get the OANDA rate for ${esc(r.currency)} on ${ukDate(r.date)} by itself. <a href="${esc(r.link)}" target="_blank" rel="noopener">Open OANDA's converter</a>, then type the rate it shows for 1 ${esc(r.currency)} in pounds:</div>
        <div class="row" style="align-items:flex-end"><div><label>£ for 1 ${esc(r.currency)}</label><input id="fxr" type="number" step="0.000001"></div><div style="flex:0"><button id="fxsave">Save rate</button></div></div>`;
      out.querySelector("#fxsave").onclick = async () => { await api("/api/fx", { method: "POST", body: { currency: r.currency, on: r.date, rate: +out.querySelector("#fxr").value } }); b.querySelector("#fxf").requestSubmit(); };
    } else out.innerHTML = `<div class="okbox"><b>£${r.gbp.toLocaleString("en-GB", { minimumFractionDigits: 2 })}</b><br><span class="small">${esc(r.text)}</span></div>
      <button class="secondary" data-copy="${esc(r.text)}">Copy</button>`;
  };
}

const OPTIONS_PROMPT = (did) => `Read the whole file${did ? `, starting with document id=${did}` : ""}, and advise on what happens next.
1. Where the case stands: the exact procedural stage (e.g. application for permission to appeal on an error of law to the Upper Tribunal; error of law hearing; remitted to the First-tier Tribunal for a fresh hearing, which means starting again at stage one; Home Office reconsideration; family court stage). Use the procedure and rules in force today (check GOV.UK, the Tribunal Procedure Rules and practice directions if unsure).
2. Every realistic outcome from here (e.g. permission granted or refused; error of law found and the decision set aside, then remade by the UT or sent back to the FtT for a fresh hearing; appeal dismissed; adjourned) and, for each: what it means, what happens next and roughly when, any deadline or time limit, and the cost or risk.
3. The points that matter: put the Home Office refusal reasons side by side with the judge's adverse findings (and any other refusal or decision on file). Narrow down exactly which points were held against the client, which were accepted, and what specific evidence would answer each point still in issue at a fresh hearing.
4. What the client must start preparing NOW, ordered by how long it takes to get: anything from abroad or from official bodies (which can take months) first. Say who has to get each item.
Save it with write_document as "Options and next steps" (an advice note for the file). Then in your reply write the email to the client, subject line first: simple, plain English, the options and what to start gathering now. Don't send anything; a solicitor checks it. End with anything to [CHECK].`;

const MISSING_PROMPT = `Check this file for what is missing, like an experienced caseworker would before submitting.
1. Work out the exact application or appeal route from the file (e.g. spouse/partner visa under Appendix FM with the financial requirement under Category A or B and Appendix FM-SE; settlement; citizenship; human rights or asylum appeal; family court application). If it isn't clear, say what you assumed and ask.
2. List every document and piece of information that route needs, using the rules and Home Office guidance in force today (check GOV.UK if unsure). Include the required period and form: e.g. 6 months of payslips and matching bank statements for Category A, 12 months for Category B; dates documents must fall within; translations with translator certification; originals vs copies.
3. Go through what is actually on file (documents, emails, WhatsApp chats, notes) and check each requirement. Be exact: name each missing month (e.g. "March 2026 payslip missing"), gaps in bank statements, documents that are out of date or outside the required period, figures that don't match between payslips and bank statements, missing pages, missing translations, and if the evidence on file is for the wrong period or route (e.g. "they have given 6 months but are employed under 6 months with the same employer, so Category B needs 12 months").
4. Flag first anything that takes a long time to get (from abroad, from official bodies).
Save it with write_document as "What's missing" (a checklist: requirement, on file?, what's missing). Then in your reply give the short list of what's missing, and draft a plain-English email to the client asking for exactly those items. Don't send anything. End with anything to [CHECK].`;

// ---------- jobs for Claude ----------
const COMPLY_PROMPT = (did) => `Read document id=${did}. It is an order, direction or letter. ` +
  `Tell me exactly what it requires, from whom and by when. Then do the work: if it requires a form, find the form (on file or on GOV.UK), ` +
  `complete it using everything on this matter (documents, emails, WhatsApp chats, notes), and save the completed draft. ` +
  `Add tasks for the deadlines. Finish with what is still needed from the client or from me.`;
function renderMd(t) {
  // a light, safe Markdown view: everything is escaped first
  const lines = esc(t || "").split("\n");
  let out = "", list = "";
  const close = () => { if (list) { out += `</${list}>`; list = ""; } };
  const open = (k) => { if (list !== k) { close(); out += `<${k}>`; list = k; } };
  let tbl = null;
  const flush = () => { if (tbl) { out += `<table class="mdt">${tbl.map((r, i) => `<tr>${r.map((c) => i ? `<td>${c}</td>` : `<th>${c}</th>`).join("")}</tr>`).join("")}</table>`; tbl = null; } };
  for (const l of lines) {
    if (/^\s*\|.*\|\s*$/.test(l)) {
      close();
      if (/^\s*\|[\s:|-]+\|\s*$/.test(l)) continue;           // the |---|---| line
      (tbl = tbl || []).push(l.trim().slice(1, -1).split("|").map((c) => c.trim().replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")));
      continue;
    }
    flush();
    const h = l.replace(/\[([^\]]+)\]\((#\/[^)\s]+)\)/g, '<a href="$2">$1</a>').replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*([^*\s][^*]*?)\*(?!\*)/g, "$1<i>$2</i>").replace(/`([^`]+)`/g, "<code>$1</code>");
    if (/^\s*[-*•]\s+/.test(l)) { open("ul"); out += `<li>${h.replace(/^\s*[-*•]\s+/, "")}</li>`; continue; }
    if (/^\s*\d+[.)]\s+/.test(l)) { open("ol"); out += `<li>${h.replace(/^\s*\d+[.)]\s+/, "")}</li>`; continue; }
    if (!l.trim() && list) continue;
    close();
    const m = h.match(/^(#{1,4})\s+(.*)/);
    out += m ? `<h3>${m[2]}</h3>` : /^\s*-{3,}\s*$/.test(l) ? "<hr>" : h.trim() ? `<p>${h}</p>` : "";
  }
  close(); flush();
  return out;
}
const SPARK = `<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 2.5c.4 0 .7.3.8.7l1.1 5 4.4-2.6c.4-.2.8-.1 1 .3.2.3.2.7-.1 1l-3.5 3.7 5 1c.4.1.7.4.7.8s-.3.7-.7.8l-5 1 3.5 3.7c.3.3.3.7.1 1-.2.4-.7.5-1 .3l-4.4-2.6-1.1 5c-.1.4-.4.7-.8.7s-.7-.3-.8-.7l-1.1-5-4.4 2.6c-.4.2-.8.1-1-.3-.2-.3-.2-.7.1-1l3.5-3.7-5-1c-.4-.1-.7-.4-.7-.8s.3-.7.7-.8l5-1L4.4 6.9c-.3-.3-.3-.7-.1-1 .2-.4.7-.5 1-.3l4.4 2.6 1.1-5c.1-.4.4-.7.8-.7z"/></svg>`;
// ---------- ready-made jobs: each runs in the Ask Vellum panel on the matter ----------
// Ask Vellum finds the matter, reads the file, saves drafts here for checking and adds deadlines, all as the
// signed-in person. Staff can also reach Vellum from Claude through the connector (Settings › AI and connections).
const MREF = {};   // matter id -> reference, shown on the Ask Vellum panel
const CLAUDE_JOBS = [
  ["summary", "Summarise a matter", "Where it stands, what's outstanding, the next deadline.", true,
    "Read the whole file (documents, emails, WhatsApp chats, notes) and tell me where this matter stands: what has happened, what is outstanding and from whom, the next deadline and anything urgent. Keep it short."],
  ["missing", "What's missing from the file?", "Checks every requirement of the route and names each missing document.", true, null],
  ["options", "Options and next steps", "Every possible outcome, and what to gather now.", true, null],
  ["letter", "Deal with a letter or direction", "Says what it requires and by when, does the work, adds the deadlines.", true,
    "Read the latest letter, order or direction on this matter. It is an order, direction or letter: tell me exactly what it requires, from whom and by when. Then do the work: if it requires a form, find the form (on file or on GOV.UK), complete it using everything on this matter, and save the completed draft. Add each deadline as a task with its due date. Finish with what is still needed from the client or from me."],
  ["chronology", "Make a chronology", "Every dated event in a table, with its source and any conflicts.", true,
    "Read every document, email, WhatsApp chat and note on the matter and make a chronology: one table with the columns Date | What happened | Source, oldest first. Include applications, decisions, letters, hearings and directions, and the life events that matter (entry to the UK, marriage, births, separation, incidents). Where documents disagree, add a row starting [CONFLICT]. After the table list Gaps: events mentioned but not evidenced. Save it on the matter with write_document as \"Chronology\"."],
  ["evidence", "Make an evidence table", "Payslips and bank statements side by side, and what doesn't match.", true,
    "Make an evidence table from the payslips, bank statements and employer letters on the matter: one row per document or pay period, with the columns Document | Date or period | Employer or bank | Gross pay | Net pay | Paid into the bank (date and amount) | Closing balance. Copy figures exactly and write - where a document doesn't show it. Then list what doesn't match (e.g. a payslip with no matching deposit) and any missing months. Save it on the matter with write_document as \"Evidence table\"."],
  ["update", "Update the client", "A short plain-English email, saved as a draft.", true,
    "Draft a short, plain-English email to the client saying where their matter is, what we are waiting for, what they need to do (with dates) and what happens next. Save it on the matter with write_document as \"Client update\". Don't send it."],
];
const jobText = (k) => { const j = CLAUDE_JOBS.find((x) => x[0] === k); return k === "missing" ? MISSING_PROMPT : k === "options" ? OPTIONS_PROMPT(0, "") : j[4]; };
// Run a job (or open an empty question) in the Ask Vellum panel, on a matter or on none.
function askAssistant(mid, text) {
  ASK.id = null; ASK.matter = mid ? { id: mid, ref: MREF[mid] || "this matter" } : null;
  const p = askPanel(); p.hidden = false; document.body.classList.add("ask-open"); renderAsk(null);
  if (text) askSend(text); else setTimeout(() => $("#askq").focus(), 50);
}
function pickMatterThen(fn) {
  const b = openModal("Which matter?", `<input id="clm" placeholder="Type a client or reference" autocomplete="off"><div class="pick" id="clml"></div>`);
  const get = matterPicker(b.querySelector("#clm"), b.querySelector("#clml")); b.querySelector("#clm").focus();
  b.querySelector("#clml").addEventListener("click", () => setTimeout(() => { const id = get(); if (id) { closeModal(); fn(id); } }, 0));
}
async function viewClaude() {
  const firmJobs = await api("/api/claude-jobs").catch(() => []);
  const h = new Date().getHours();
  app.innerHTML = `<div class="cw">
    <h1 class="cw-hello"><span class="cw-spark">${SPARK}</span>${h < 12 ? "Morning" : h < 18 ? "Afternoon" : "Evening"}, ${esc(ME.name.split(" ")[0])}</h1>
    <p class="cw-sub">Ask Vellum about any matter. It reads the file, saves drafts for you to check and puts deadlines in the calendar.</p>
    <form id="cwf" class="cw-box" data-nomic><textarea name="q" rows="3" placeholder="e.g. Summarise the Hussain appeal and tell me what's due next"></textarea>
      <div class="cw-bar"><div style="flex:1"></div><span id="cwmic"></span><button class="cw-go" title="Ask Vellum"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></svg></button></div></form>
    <h3 class="cw-h">Ready-made jobs</h3>
    <div class="cw-jobs">${CLAUDE_JOBS.map(([k, t, d]) => `<button class="cw-job" data-job="${k}"><b>${t}</b><span>${d}</span></button>`).join("")}</div>
    ${firmJobs.length ? `<h3 class="cw-h">Our own jobs</h3><div class="cw-jobs">${firmJobs.map((j) => `<button class="cw-job" data-fjob="${j.id}"><b>${esc(j.title)}</b><span>${esc(j.text.slice(0, 90))}${j.text.length > 90 ? "…" : ""}</span></button>`).join("")}</div>` : ""}
    <p class="cw-add">${ME.role === "admin" ? `Add the firm's own jobs in <a href="#/howwework">How we work</a>.` : ""}</p>
    <p class="cw-foot">Ask Vellum never sends anything to clients or the other side. Everything it does is done as you and written in the activity log.</p></div>`;
  const f = $("#cwf"), ta = f.q;
  $("#cwmic").append(dictateButton(ta));
  f.onsubmit = (e) => { e.preventDefault(); const t = ta.value.trim(); if (!t) return ta.focus(); askAssistant(0, t); };
  ta.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); f.requestSubmit(); } };
  ta.focus();
  app.querySelectorAll("[data-job]").forEach((b) => (b.onclick = () => {
    const j = CLAUDE_JOBS.find((x) => x[0] === b.dataset.job);
    if (!j[3]) return askAssistant(0, jobText(j[0]));
    pickMatterThen((id) => askAssistant(id, jobText(j[0])));
  }));
  app.querySelectorAll("[data-fjob]").forEach((b) => (b.onclick = () => {
    const j = firmJobs.find((x) => x.id === +b.dataset.fjob);
    if (!j.matter) return askAssistant(0, j.text);
    pickMatterThen((id) => askAssistant(id, j.text));
  }));
}

// ---------- emails filed automatically ----------
async function refreshMailCount() {
  if (!document.body.classList.contains("authed")) return;
  try { const r = await api("/api/mail/count", { bg: true }); const b = $("#mailcount"); b.hidden = !r.unfiled; b.textContent = r.unfiled; } catch {}
  try { const r = await api("/api/tocheck/count", { bg: true }); const b = $("#checkcount"); b.hidden = !r.count; b.textContent = r.count;
    $("#checklink").hidden = !r.count && !location.hash.startsWith("#/check"); } catch {}
  try { const r = await api("/api/todo/count", { bg: true }); const b = $("#todocount"); b.hidden = !r.count; b.textContent = r.count; } catch {}
  try { const r = await api("/api/enquiries?status=open"); const b = $("#enqcount"); b.hidden = !r.due; b.textContent = r.due; } catch {}
}

// ---------- To check: everything the AI made waits here until a person approves it ----------
async function viewCheck() {
  const items = await api("/api/tocheck");
  app.innerHTML = `<h1>To check</h1>
  <p class="sub">Everything the AI has written waits here until someone has read it. Open it, correct it if needed, then mark it checked.
  Want changes? Tell Ask Vellum what to change and it will save a new version here.</p>
  <div class="card flush">${items.length ? items.map((i) => `<div class="mailrow" data-kind="${i.kind}" data-id="${i.id}" data-mid="${i.matter_id}">
     <div><b>${esc(i.title)}</b> <span class="pill">${i.kind === "note" ? "AI draft" : "Document"}</span></div>
     <div class="muted small"><a href="#/matter/${i.matter_id}">${esc(i.ref)} · ${esc(i.client)}</a> · ${esc(i.created_by || "")} · ${ukDate((i.created_at || "").slice(0, 10))}</div>
     <div class="actions">
       ${i.kind === "note" ? `<a class="btn secondary" href="#/matter/${i.matter_id}/ai">Read it</a>` : `<a class="btn secondary" href="/api/documents/${i.id}/file?download=1">Open in Word</a><a class="btn secondary" href="#/doc/${i.id}">View</a>`}
       <button data-ok>Checked, it's fine</button>
       ${i.kind === "document" ? `<button class="secondary" data-change>Ask for changes</button>` : ""}
     </div><div data-box></div></div>`).join("") : `<p class="muted" style="padding:16px 20px;margin:0">Nothing to check. All AI work has been approved.</p>`}</div>`;
  app.querySelectorAll(".mailrow").forEach((row) => {
    const { kind, id, mid } = row.dataset;
    row.querySelector("[data-ok]").onclick = async () => { await api(`/api/tocheck/${kind}/${id}`, { method: "POST" }); refreshMailCount(); route(); };
    const ch = row.querySelector("[data-change]");
    if (ch) ch.onclick = () => {
      const box = row.querySelector("[data-box]");
      box.innerHTML = `<form class="form" style="margin-top:10px"><textarea name="t" rows="3" placeholder="e.g. Make paragraph 4 stronger and add the date of the refusal"></textarea>
        <div style="display:flex;gap:8px;margin-top:8px"><span data-mic></span><button>Ask Vellum to change it</button></div></form>`;
      const f = box.querySelector("form"); box.querySelector("[data-mic]").append(speakButton(f, "Speak"));
      f.onsubmit = async (e) => { e.preventDefault(); if (!f.t.value.trim()) return;
        await api(`/api/tocheck/${kind}/${id}`, { method: "POST" });
        askAssistant(+mid, `Revise document id=${id} as follows, keeping everything else the same, and save the revised version as a new document: ${f.t.value.trim()}`); };
    };
  });
}

// ---------- How we work: the firm's own instructions that every AI job follows ----------
async function viewHowWeWork() {
  const h = await api("/api/howwework");
  const ro = h.can_edit ? "" : "readonly";
  // admins reach this from Settings, so it keeps the Settings list down the side like every other section
  const inSet = ME.role === "admin";
  app.innerHTML = `${inSet ? `<div class="set"><aside class="set-nav"><h1>Settings</h1>${SET_SECS.map(([k, l]) => `<a href="${k === "howwework" ? "#/howwework" : "#/staff/" + k}" class="${k === "howwework" ? "on" : ""}">${l}</a>`).join("")}</aside><section class="set-main"><h2>How we work</h2>` : "<h1>How we work</h1>"}
  <p class="sub">Every AI job in Vellum reads this first, so drafts come out the way the firm does things. Write it as you would brief a new trainee.
  ${h.can_edit ? "Changes take effect straight away." : "Only the principal can change it."}</p>
  ${h.sections.map((x) => `<div class="card"><h3 style="margin-top:0">${esc(x.title)}</h3><p class="muted small">${esc(x.hint)}</p>
     <textarea data-key="${x.key}" rows="5" ${ro}>${esc(x.text)}</textarea>${h.can_edit ? `<div class="right"><button class="secondary small" data-save="${x.key}">Save</button></div>` : ""}</div>`).join("")}
  <h2>Each type of matter</h2>
  <div class="card"><p class="muted" style="margin-top:0">Anything particular about one type of matter: the steps you always take, the documents you always ask for, your usual arguments.</p>
    <div class="row"><div><label>Type of matter</label><select id="mt">${Object.entries(h.matter_types).map(([a, ts]) => `<optgroup label="${esc(a)}">${ts.map((t) => `<option>${esc(t)}</option>`).join("")}</optgroup>`).join("")}</select></div></div>
    <textarea id="mttext" rows="6" ${ro}></textarea>${h.can_edit ? `<div class="right"><button class="secondary small" id="mtsave">Save</button></div>` : ""}</div>
  <h2>Our own jobs</h2>
  <div class="card"><p class="muted" style="margin-top:0">Jobs the firm does again and again, written once so everyone gets the same result. They appear on every matter's <b>Ask Vellum</b> button, and in Claude under <b>+</b> › Vellum.</p>
    ${h.jobs.length ? `<div class="jobs">${h.jobs.map((j) => `<div class="jobrow"><div><b>${esc(j.title)}</b><span class="muted">${j.matter ? "On a matter" : "Not about one matter"} · ${esc(j.text.slice(0, 140))}${j.text.length > 140 ? "…" : ""}</span></div>
      ${h.can_edit ? `<button class="secondary small" data-editjob="${j.id}">Edit</button><button class="link" data-deljob="${j.id}">Remove</button>` : ""}</div>`).join("")}</div>` : `<p class="muted">None yet. For example: <i>"Client care letter for a fixed-fee spouse visa: use our template wording, fee £X plus VAT, list the documents we need."</i></p>`}
    ${h.can_edit ? `<form id="jobf" class="form" data-nomic style="margin-top:14px"><input type="hidden" name="jobid"><div class="row"><div><label>Name of the job</label><input name="title" required placeholder="e.g. Client care letter: spouse visa"></div>
      <div style="flex:0 0 auto"><label class="check" style="margin-top:30px"><input type="checkbox" name="matter" checked> Works on one matter</label></div></div>
      <label>What should it do?</label><textarea name="text" rows="4" required placeholder="Write it as you'd brief a trainee: what to read, what to produce, what to save on the matter."></textarea>
      <button>Save the job</button></form>` : ""}</div>
  <h2>Examples of our best work</h2>
  <div class="card flush">${h.examples.length ? `<table><tr><th>Example</th><th>Kind</th><th>Added</th><th></th></tr>${h.examples.map((e) => `<tr><td>${esc(e.title)}</td><td>${esc(e.kind)}</td><td class="muted">${esc(e.added_by || "")} ${ukDate((e.created_at || "").slice(0, 10))}</td>
      <td class="right">${h.can_edit ? `<button class="secondary small" data-delex="${e.id}">Remove</button>` : ""}</td></tr>`).join("")}</table>`
    : `<p class="muted" style="padding:16px 20px;margin:0">No examples yet. Add a few letters, statements or grounds you're proud of (with client details removed) and the AI will copy their style.</p>`}</div>
  ${h.can_edit ? `<div class="card"><form id="exf" class="form"><div class="row"><div><label>Name</label><input name="title" required placeholder="e.g. Client care letter, asylum appeal"></div>
     <div><label>Kind</label><select name="kind">${h.kinds.map((k) => `<option>${esc(k)}</option>`).join("")}</select></div></div>
     <label>Word or PDF file</label><input type="file" name="file" accept=".docx,.pdf,.txt">
     <label>or paste the text</label><textarea name="text" rows="4"></textarea>
     <p class="muted small">Take out client names and details first.</p><button>Add example</button></form></div>` : ""}${inSet ? "</section></div>" : ""}`;
  app.querySelectorAll("[data-save]").forEach((b) => (b.onclick = async () => {
    const t = app.querySelector(`textarea[data-key="${b.dataset.save}"]`).value;
    try { await api("/api/howwework/" + b.dataset.save, { method: "PUT", body: { text: t } }); toast("Saved"); } catch (e) { toast(e.message, true); }
  }));
  if ($("#jobf")) {
    $("#jobf").onsubmit = async (e) => { e.preventDefault(); const f = e.target.elements;
      try { await api("/api/claude-jobs", { method: "POST", body: { id: f.jobid.value ? +f.jobid.value : null, title: f.title.value, text: f.text.value, matter: f.matter.checked } }); toast("Saved. It's on the Ask Vellum button now."); viewHowWeWork(); }
      catch (err) { toast(err.message, true); } };
    app.querySelectorAll("[data-editjob]").forEach((b) => (b.onclick = () => { const j = h.jobs.find((x) => x.id === +b.dataset.editjob), f = $("#jobf").elements;
      f.jobid.value = j.id; f.title.value = j.title; f.text.value = j.text; f.matter.checked = !!j.matter; f.title.focus(); $("#jobf").scrollIntoView({ block: "center" }); }));
    app.querySelectorAll("[data-deljob]").forEach((b) => (b.onclick = async () => { if (!await askConfirm("Remove this job?")) return; await api("/api/claude-jobs/" + b.dataset.deljob, { method: "DELETE" }); viewHowWeWork(); }));
  }
  const loadType = () => ($("#mttext").value = h.types[$("#mt").value] || "");
  $("#mt").onchange = loadType; loadType();
  if ($("#mtsave")) $("#mtsave").onclick = async () => {
    const k = $("#mt").value; h.types[k] = $("#mttext").value;
    await api("/api/howwework/" + encodeURIComponent("type:" + k), { method: "PUT", body: { text: $("#mttext").value } }); toast("Saved");
  };
  app.querySelectorAll("[data-delex]").forEach((b) => (b.onclick = async () => { if (await askConfirm("Remove this example?")) { await api("/api/howwework/examples/" + b.dataset.delex, { method: "DELETE" }); route(); } }));
  if ($("#exf")) $("#exf").onsubmit = async (e) => {
    e.preventDefault();
    const r = await fetch("/api/howwework/examples", { method: "POST", body: new FormData(e.target) });
    if (!r.ok) return toast((await r.json()).detail || "Couldn't add it", true);
    toast("Example added"); route();
  };
}
async function viewMail() {
  const [items, boxes, ms] = await Promise.all([api("/api/mail/unfiled"), api("/api/mailboxes"), api("/api/matters")]);
  TYPES = TYPES || await api("/api/matter-types");
  const mine = boxes.filter((b) => b.user_id === ME.id);
  const opts = ms.map((m) => `<option value="${m.id}">${esc(m.ref)} · ${esc(m.client)} · ${esc(m.title)}</option>`).join("");
  const fopts = TYPES.folders.filter((f) => f !== "Emails").map((f) => `<option value="${esc(f)}">Into ${esc(f)}</option>`).join("");
  app.innerHTML = `<h1>Emails to file</h1>
  <p class="sub">Vellum reads new emails in your Inbox and Sent folder every few minutes and files them to the right matter by itself,
  when the matter reference is in the email, it's a reply in a conversation already on a matter, or it's to or from the client.
  The ones it isn't sure about wait here. Emails that aren't about any matter are left alone.</p>
  <div class="card flush">${items.length ? items.map((i) => `<div class="mailrow" data-id="${i.id}">
      <div><b>${esc(i.subject || "(no subject)")}</b> <span class="pill">${i.direction === "out" ? "Sent" : "Received"}</span></div>
      <div class="muted small">${i.direction === "out" ? "To " + esc(i.to_addrs) : "From " + esc(i.from_addr)} · ${esc((i.sent_on || "").replace("T", " "))}${i.reason ? " · " + esc(i.reason) : ""}</div>
      <div class="actions">
        ${i.suggestions.map((m) => `<button data-file="${m.id}">File to ${esc(m.ref)} · ${esc(m.client)}</button>`).join("")}
        <select data-pick style="width:auto;max-width:340px"><option value="">Another matter…</option>${opts}</select>
        <select data-folder style="width:auto" title="Which folder on the matter"><option value="">Into Emails</option>${fopts}</select>
        <button class="secondary" data-read>Read it</button>
        <button class="secondary" data-ignore>Not for a matter</button>
      </div><div data-text></div></div>`).join("") : `<p class="muted" style="padding:16px 20px;margin:0">${boxes.length ? "Nothing waiting. Everything has been filed." : "Nothing here yet. Connect your mailbox below and emails Vellum can't file by itself will wait here."}</p>`}</div>
  <h2>Your mailbox</h2>
  <div class="card">
    ${boxes.length ? `<table class="flush"><tr><th>Mailbox</th><th>Last checked</th><th class="num">Filed</th><th></th></tr>${boxes.map((b) => `<tr>
      <td>${esc(b.address)}${b.user_id !== ME.id ? ` <span class="muted">(${esc(b.owner)})</span>` : ""}${b.last_error ? `<div class="owed small">${esc(b.last_error)}</div>` : ""}</td>
      <td>${esc((b.last_sync || "not yet").replace("T", " "))}</td><td class="num">${b.filed_count}</td>
      <td class="num"><button class="secondary small" data-rmbox="${b.id}">Disconnect</button></td></tr>`).join("")}</table>
      <p><button class="secondary" id="checknow">Check for new emails now</button></p>` : ""}
    ${mine.length ? "" : `<form id="mbf" class="form" autocomplete="off">
      <p class="muted" style="margin-top:0">Connect your work email once. Vellum reads it to file emails, and sends from it only when you press Send on an
      email you've checked in Vellum. It never deletes anything or marks emails as read. Your email password is stored encrypted.</p>
      <div class="row"><div><label>Email address</label><input name="address" type="email" required placeholder="e.g. name@yourfirm.co.uk"></div>
      <div><label>Email password</label><input name="password" type="password" required autocomplete="new-password"></div></div>
      <div class="row"><div><label>File emails from the last</label><select name="days_back"><option value="7">7 days</option><option value="30" selected>30 days</option><option value="90">3 months</option><option value="365">12 months</option></select></div>
      <div><label>Mail server <span class="muted">(usually your email provider's, e.g. mail.yourfirm.co.uk)</span></label><input name="host" placeholder="mail.yourfirm.co.uk"></div></div>
      <button>Connect my email</button></form>`}
  </div>`;
  app.querySelectorAll(".mailrow").forEach((row) => {
    const id = row.dataset.id;
    const fileTo = async (mid) => { const folder = row.querySelector("[data-folder]").value; try { await api(`/api/mail/${id}/file`, { method: "POST", body: { matter_id: +mid, folder } }); toast(folder ? `Filed in ${folder}` : "Filed"); refreshMailCount(); route(); } catch (e) { toast(e.message, true); } };
    row.querySelectorAll("[data-file]").forEach((b) => (b.onclick = () => fileTo(b.dataset.file)));
    row.querySelector("[data-pick]").onchange = (e) => e.target.value && fileTo(e.target.value);
    row.querySelector("[data-ignore]").onclick = async () => { await api(`/api/mail/${id}/ignore`, { method: "POST" }); refreshMailCount(); route(); };
    row.querySelector("[data-read]").onclick = async () => {
      const t = row.querySelector("[data-text]");
      if (t.innerHTML) return (t.innerHTML = "");
      const r = await api(`/api/mail/${id}/text`); t.innerHTML = `<pre>${esc(r.text)}</pre>`;
    };
  });
  app.querySelectorAll("[data-rmbox]").forEach((b) => (b.onclick = async () => {
    if (!await askConfirm("Stop filing emails from this mailbox? Emails already filed stay on their matters.")) return;
    await api("/api/mailboxes/" + b.dataset.rmbox, { method: "DELETE" }); route();
  }));
  if ($("#checknow")) $("#checknow").onclick = async () => { await api("/api/mailboxes/check", { method: "POST" }); toast("Checking. New emails appear in a minute or two."); setTimeout(route, 20000); };
  if ($("#mbf")) $("#mbf").onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(e.target)); v.days_back = +v.days_back;
    const btn = e.target.querySelector("button"); btn.disabled = true; btn.textContent = "Signing in…";
    try { await api("/api/mailboxes", { method: "POST", body: v }); toast("Connected. Vellum is filing your emails now."); route(); }
    catch (err) { toast(err.message, true); btn.disabled = false; btn.textContent = "Connect my email"; }
  };
}

// ---------- law updates (checked every morning at about 4am) ----------
function lawList(items) {
  if (!items.length) return `<p class="muted" style="padding:16px 20px;margin:0">Nothing new.</p>`;
  return `<table>${items.map((i) => `<tr><td style="width:120px">${ukDate(i.published)}<div class="muted">${esc(i.source)}</div></td>
    <td>${/^https:\/\//.test(i.link) ? `<a href="${esc(i.link)}" target="_blank" rel="noopener noreferrer">${esc(i.title)}</a>` : esc(i.title)}
    ${i.seen ? "" : ` <span class="pill imm">New</span>`}
    ${i.summary ? `<div class="muted">${esc(i.summary)}</div>` : ""}</td></tr>`).join("")}</table>`;
}
async function viewLaw() {
  const law = await api("/api/law-updates");
  const groups = {};
  law.items.forEach((i) => (groups[i.source] = groups[i.source] || []).push(i));
  app.innerHTML = `<div class="mhead"><div class="grow"><h1>Law updates</h1>
    <p class="sub">Vellum checks GOV.UK (Home Office and UKVI guidance, Immigration Rules changes, family procedure) and Find Case Law
    (Upper Tribunal IAC, Family Court, Family Division) every morning at about 4am. Always read the source before relying on it.</p>
    <p class="muted small">Last checked: ${law.checked ? (() => { const d = new Date(law.checked.replace(" ", "T")); return isNaN(d) ? esc(law.checked) : d.toLocaleDateString("en-GB", { day: "numeric", month: "short" }) + " at " + d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }); })() : "not yet"}${law.errors ? ` · <span class="owed">Some sources couldn't be reached this time. Vellum will try again tomorrow.</span> <details style="display:inline"><summary class="link" style="display:inline;cursor:pointer">Details</summary><span class="small">${esc(law.errors)}</span></details>` : ""}</p></div>
    <div style="margin-top:16px;display:flex;gap:8px">${law.items.some((i) => !i.seen) ? `<button class="secondary" id="lawseen">Mark all read</button>` : ""}<button id="lawcheck">Check now</button></div></div>
    ${Object.keys(groups).length ? Object.entries(groups).map(([g, items]) => `<h2>${esc(g)}</h2><div class="card flush">${lawList(items)}</div>`).join("") : `<div class="card"><p class="muted" style="margin:0">Nothing found yet. Press Check now.</p></div>`}`;
  $("#lawcheck").onclick = async (e) => {
    e.target.disabled = true; e.target.textContent = "Checking…";
    try { const r = await api("/api/law-updates/check", { method: "POST" }); toast(`${r.added} new item${r.added === 1 ? "" : "s"}`); route(); }
    catch (err) { toast(err.message, true); e.target.disabled = false; e.target.textContent = "Check now"; }
  };
  if ($("#lawseen")) $("#lawseen").onclick = async () => { await api("/api/law-updates/seen", { method: "POST" }); route(); };
}

// ---------- today ----------
// ---------- matters list ----------
let MLIST = { status: "Open", area: "", mine: 0 };
async function viewMatters(q) {
  const qs = new URLSearchParams({ q, status: MLIST.status, area: MLIST.area, mine: MLIST.mine });
  const ms = await api("/api/matters?" + qs);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const when = (d) => { if (!d) return ""; const n = Math.round((new Date(d + "T00:00:00") - today) / 864e5);
    return n < 0 ? `<span class="due late">${-n} day${n === -1 ? "" : "s"} ago</span>` : n === 0 ? `<span class="due soon">Today</span>` : n === 1 ? `<span class="due soon">Tomorrow</span>` : n <= 7 ? `<span class="due soon">In ${n} days</span>` : ""; };
  const chip = (grp, v, cur, l) => `<button class="fchip ${String(v) === String(cur) ? "on" : ""}" data-g="${grp}" data-v="${v}">${l}</button>`;
  const SV = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>`;
  app.innerHTML = `<div class="ml-head"><h1>Matters</h1><span class="ml-count">${ms.length} ${MLIST.status ? MLIST.status.toLowerCase() : ""}</span>
      <label class="ml-search">${SV}<input id="mq" placeholder="Filter by client, reference, court ref or Home Office ref" value="${esc(q)}" autocomplete="off"></label></div>
    <div class="ml-bar">
      <div class="fgroup">${chip("status", "Open", MLIST.status, "Open")}${chip("status", "On hold", MLIST.status, "On hold")}${chip("status", "Closed", MLIST.status, "Closed")}${chip("status", "", MLIST.status, "All")}</div>
      <div class="fgroup">${chip("area", "", MLIST.area, "All areas")}${chip("area", "family", MLIST.area, "Family")}${chip("area", "immigration", MLIST.area, "Immigration")}</div>
      <button class="fchip ${MLIST.mine ? "on" : ""}" data-g="mine" data-v="${MLIST.mine ? 0 : 1}">${MLIST.mine ? "✓ " : ""}Only mine</button>
    </div>
    ${ms.length ? `<div class="ml"><table><thead><tr><th>Client</th><th>Matter</th><th>Responsible</th><th>Next key date</th><th>Last worked on</th><th class="num">Owed</th></tr></thead><tbody>
    ${ms.map((m) => `<tr class="click" data-href="#/matter/${m.id}">
      <td><div class="ml-client"><span class="avatar sm">${esc(initials(m.client))}</span><span><b>${esc(m.client)}</b><small>${esc(m.ref)}${m.restricted ? ` <span class="lockmini" title="Restricted to named people">${LOCK_SVG}</span>` : ""}</small></span></div></td>
      <td><div class="ml-matter"><i class="adot ${esc(m.area || "")}"></i><span>${esc(m.matter_type || m.title)}<small>${m.area === "family" ? "Family" : m.area === "immigration" ? "Immigration" : "Other"}${m.matter_type && m.matter_type !== m.title ? " · " + esc(m.title) : ""}</small></span></div></td>
      <td class="muted">${esc(m.person_responsible || m.fee_earner || "")}</td>
      <td>${m.next_date ? `<div class="ml-date">${ukDate(m.next_date)} ${when(m.next_date)}</div><small class="muted">${esc(m.next_date_note || "")}</small>` : `<span class="muted">None set</span>`}</td>
      <td class="muted">${m.last_activity ? ukDate(m.last_activity.slice(0, 10)) : ""}</td>
      <td class="num">${m.owed > 0 ? `<b class="owed">${money(m.owed)}</b>` : `<span class="muted">Nothing</span>`}</td></tr>`).join("")}</tbody></table></div>`
    : `<div class="empty-state"><h3>No matters here</h3><p>${q ? "Nothing matches that. Try part of the name or reference." : "Try another filter, or start a new matter."}</p><a class="btn" href="#/new">New matter</a></div>`}`;
  let t; $("#mq").oninput = (e) => { clearTimeout(t); t = setTimeout(() => { history.replaceState(null, "", "#/matters?q=" + encodeURIComponent(e.target.value)); viewMatters(e.target.value).then(() => { const i = $("#mq"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }); }, 300); };
  app.querySelectorAll(".fchip").forEach((b) => (b.onclick = () => { const g = b.dataset.g, v = b.dataset.v; MLIST[g] = g === "mine" ? +v : v; viewMatters(q); }));
}

// ---------- calendar ----------
let CAL = null, CALS = null;
async function viewCalendar() {
  // Google Calendar-style: Day / Week / Month, mini month, calendars to tick on and off, click to add.
  const S = CALS = CALS || Object.assign({ view: "week", show: { key: true, task: true, booking: true, meet: true }, mine: false }, JSON.parse(localStorage.getItem("cbCal") || "{}"));
  if (S.show.meet === undefined) S.show.meet = true;
  S.anchor = S.anchor || new Date();
  const save = () => localStorage.setItem("cbCal", JSON.stringify({ view: S.view, show: S.show, mine: S.mine }));
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const addD = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
  const monday = (d) => addD(d, -((d.getDay() + 6) % 7));
  const a = new Date(S.anchor.getFullYear(), S.anchor.getMonth(), S.anchor.getDate());
  let start, days;
  if (S.view === "day") { start = a; days = 1; }
  else if (S.view === "week") { start = monday(a); days = 7; }
  else { start = monday(new Date(a.getFullYear(), a.getMonth(), 1)); days = 42; }
  const end = addD(start, days - 1);
  const t0 = iso(new Date());
  const [evsAll, people] = await Promise.all([api(`/api/calendar?start=${iso(start)}&end=${iso(end)}`), api("/api/people")]);
  const cat = calCat;
  const evs = evsAll.filter((e) => S.show[cat(e)] && (!S.mine || cat(e) === "booking" || cat(e) === "meet" || !e.who || e.who === ME.name));
  evs.forEach((e, i) => (e._i = i));
  const by = {}; evs.forEach((e) => (by[e.date] = by[e.date] || []).push(e));
  const label = (e) => cat(e) === "booking" || cat(e) === "meet" ? e.title : `${e.client ? e.client.split(" ")[0] + ": " : ""}${e.title}`;
  const chip = (e) => `<button class="gev ${cat(e)} ${e.done ? "done" : ""} ${e.time ? "timed" : ""}" data-ev="${e._i}" title="${esc(label(e))}">${e.time ? `<i></i><span class="tm">${esc(e.time)}</span>` : ""}<span class="tt">${esc(label(e))}</span></button>`;
  let title;
  if (S.view === "month") title = a.toLocaleDateString("en-GB", { month: "long", year: "numeric" });
  else if (S.view === "week") { const e2 = addD(start, 6); title = start.getMonth() === e2.getMonth() ? start.toLocaleDateString("en-GB", { month: "long", year: "numeric" }) : `${start.toLocaleDateString("en-GB", { month: "short" })} – ${e2.toLocaleDateString("en-GB", { month: "short", year: "numeric" })}`; }
  else title = a.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });

  // mini month
  const mm = new Date(S.mini || new Date(a.getFullYear(), a.getMonth(), 1)); S.mini = mm;
  const mStart = monday(mm);
  let mini = `<div class="mini-head"><b>${mm.toLocaleDateString("en-GB", { month: "long", year: "numeric" })}</b><button class="icon" id="mprev">‹</button><button class="icon" id="mnext">›</button></div><div class="mini-grid">${["M", "T", "W", "T", "F", "S", "S"].map((d) => `<span class="dh">${d}</span>`).join("")}`;
  for (let i = 0; i < 42; i++) { const d = addD(mStart, i), k = iso(d);
    mini += `<button class="md ${d.getMonth() !== mm.getMonth() ? "other" : ""} ${k === t0 ? "today" : ""} ${k === iso(a) ? "sel" : ""}" data-go="${k}">${d.getDate()}</button>`; }
  mini += `</div>`;

  let body = "";
  const HOUR = 48, FROM = 0;
  if (S.view === "month") {
    let cells = "";
    for (let i = 0; i < 42; i++) {
      const d = addD(start, i), k = iso(d), list = by[k] || [];
      const show = list.slice(0, 3);
      cells += `<div class="mc ${d.getMonth() !== a.getMonth() ? "other" : ""} ${d.getDay() === 0 || d.getDay() === 6 ? "wkend" : ""}" data-day="${k}">
        <div class="mc-n"><button class="dn ${k === t0 ? "today" : ""}" data-go-day="${k}">${d.getDate() === 1 ? d.toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : d.getDate()}</button></div>
        ${show.map(chip).join("")}${list.length > 3 ? `<button class="more" data-go-day="${k}">${list.length - 3} more</button>` : ""}</div>`;
    }
    body = `<div class="gmonth"><div class="gm-head">${["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => `<span>${d}</span>`).join("")}</div><div class="gm-grid">${cells}</div></div>`;
  } else {
    const cols = [...Array(days)].map((_, i) => addD(start, i));
    const tmpl = `grid-template-columns: 64px repeat(${days}, minmax(0, 1fr))`;
    const head = cols.map((d) => { const k = iso(d); return `<div class="wh ${k === t0 ? "today" : ""}"><span class="wd">${d.toLocaleDateString("en-GB", { weekday: "short" }).toUpperCase()}</span><button class="wn" data-go-day="${k}">${d.getDate()}</button></div>`; }).join("");
    const allday = cols.map((d) => { const k = iso(d); const list = (by[k] || []).filter((e) => !e.time);
      return `<div class="ad" data-day="${k}">${list.slice(0, 4).map(chip).join("")}${list.length > 4 ? `<button class="more" data-go-day="${k}">${list.length - 4} more</button>` : ""}</div>`; }).join("");
    const hours = [...Array(24)].map((_, h) => `<div class="hl"><span>${h ? String(h).padStart(2, "0") + ":00" : ""}</span></div>`).join("");
    const colsHtml = cols.map((d) => {
      const k = iso(d);
      const timed = (by[k] || []).filter((e) => e.time).map((e) => { const [h, m] = e.time.split(":").map(Number); const s = h * 60 + m;
        let en = e.end ? e.end.split(":").map(Number) : null; let f = en ? en[0] * 60 + en[1] : s + 60; if (f <= s) f = s + 30; return { e, s, f }; }).sort((x, y) => x.s - y.s);
      // side-by-side when they overlap
      const lanes = []; timed.forEach((t) => { let l = lanes.findIndex((end) => end <= t.s); if (l < 0) { l = lanes.length; lanes.push(0); } lanes[l] = t.f; t.l = l; });
      const n = Math.max(1, lanes.length);
      const evh = timed.map((t) => `<button class="tev ${cat(t.e)}" data-ev="${t.e._i}" style="top:${(t.s / 60) * HOUR}px;height:${Math.max(22, ((t.f - t.s) / 60) * HOUR - 2)}px;left:calc(${(t.l / n) * 100}% + 2px);width:calc(${100 / n}% - 6px)"><b>${esc(label(t.e))}</b><span>${esc(t.e.time)}${t.e.end ? " – " + esc(t.e.end) : ""}${t.e.where ? ", " + esc(t.e.where) : ""}</span></button>`).join("");
      const now = new Date(); const nowLine = k === t0 ? `<div class="nowline" style="top:${((now.getHours() * 60 + now.getMinutes()) / 60) * HOUR}px"></div>` : "";
      return `<div class="tc ${d.getDay() === 0 || d.getDay() === 6 ? "wkend" : ""}" data-day="${k}">${evh}${nowLine}</div>`;
    }).join("");
    body = `<div class="gweek"><div class="gw-head" style="${tmpl}"><div class="tz">GMT</div>${head}</div>
      <div class="gw-allday" style="${tmpl}"><div class="tz small">All day</div>${allday}</div>
      <div class="gw-scroll" id="gwscroll"><div class="gw-grid" style="${tmpl}"><div class="hours">${hours}</div>${colsHtml}</div></div></div>`;
  }

  const sw = (k, l) => `<label class="calsw ${k}"><input type="checkbox" data-show="${k}" ${S.show[k] ? "checked" : ""}><span class="box"></span>${l}</label>`;
  app.innerHTML = `<div class="gcal full">
    <div class="gcal-top">
      <button class="secondary" id="ctoday">Today</button>
      <button class="icon" id="cprev" title="Previous"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6"/></svg></button>
      <button class="icon" id="cnext" title="Next"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg></button>
      <h1>${esc(title)}</h1><div style="flex:1"></div>
      <div class="seg">${[["day", "Day"], ["week", "Week"], ["month", "Month"]].map(([k, l]) => `<button class="${S.view === k ? "on" : ""}" data-view="${k}">${l}</button>`).join("")}</div>
      <button class="icon" id="calmore" title="More"><svg viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="5" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="12" cy="19" r="1.8"/></svg></button>
    </div>
    <div class="gcal-body">
      <aside class="gcal-side">
        <button class="gcreate" id="gcreate"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>Add</button>
        <button class="secondary small dlside" id="cdl">Work out a deadline</button>
        <div class="mini">${mini}</div>
        <h4>Show</h4>
        ${sw("meet", "Meetings and calls")}${sw("key", "Hearings and deadlines")}${sw("task", "Tasks")}${sw("booking", "Bookings")}
        <h4>Whose</h4>
        <label class="calsw mine"><input type="checkbox" id="cmine" ${S.mine ? "checked" : ""}><span class="box"></span>Only mine</label>
      </aside>
      <section class="gcal-main">${body}</section>
    </div></div>`;

  const go = (d) => { S.anchor = d; S.mini = new Date(d.getFullYear(), d.getMonth(), 1); viewCalendar(); };
  $("#cdl").onclick = () => deadlineModal(null);
  const step = S.view === "day" ? 1 : S.view === "week" ? 7 : 0;
  $("#cprev").onclick = () => go(step ? addD(a, -step) : new Date(a.getFullYear(), a.getMonth() - 1, 1));
  $("#cnext").onclick = () => go(step ? addD(a, step) : new Date(a.getFullYear(), a.getMonth() + 1, 1));
  $("#ctoday").onclick = () => go(new Date());
  app.querySelectorAll("[data-view]").forEach((b) => (b.onclick = () => { S.view = b.dataset.view; save(); viewCalendar(); }));
  app.querySelectorAll("[data-show]").forEach((c) => (c.onchange = () => { S.show[c.dataset.show] = c.checked; save(); viewCalendar(); }));
  $("#cmine").onchange = (e) => { S.mine = e.target.checked; save(); viewCalendar(); };
  $("#mprev").onclick = () => { S.mini = new Date(mm.getFullYear(), mm.getMonth() - 1, 1); viewCalendar(); };
  $("#mnext").onclick = () => { S.mini = new Date(mm.getFullYear(), mm.getMonth() + 1, 1); viewCalendar(); };
  app.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => { const d = new Date(b.dataset.go + "T00:00"); S.anchor = d; viewCalendar(); }));
  app.querySelectorAll("[data-go-day]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); S.anchor = new Date(b.dataset.goDay + "T00:00"); S.view = "day"; save(); viewCalendar(); }));
  app.querySelectorAll("[data-ev]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); calPopover(evs[+b.dataset.ev], b); }));
  app.querySelectorAll(".mc[data-day], .ad[data-day], .tc[data-day]").forEach((c) => (c.onclick = (e) => { if (e.target.closest("[data-ev],[data-go-day]")) return; calAdd(c.dataset.day, people); }));
  $("#gcreate").onclick = () => calAdd(iso(a), people);
  const sc = $("#gwscroll"); if (sc) sc.scrollTop = 7.5 * HOUR;
  $("#calmore").onclick = (e) => showMenu(e.clientX - 200, e.clientY + 10, [
    { label: "Your calendar and the notetaker", fn: myCalendar },
    { label: "Add to Google, Outlook or my phone", fn: calShare },
    ...(ME.role === "admin" ? [{ label: "Show the bookings calendar", fn: calBookings }] : [])]);
}
function calPopover(e, el) {
  document.querySelectorAll(".gpop").forEach((x) => x.remove());
  if (calCat(e) === "meet") return meetPopover(e, el);
  const p = document.createElement("div"); p.className = "gpop";
  const cat = e.kind === "booking" ? "booking" : e.kind === "key date" ? "key" : "task";
  const when = new Date(e.date + "T00:00").toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }) + (e.time ? ` · ${e.time}${e.end ? " – " + e.end : ""}` : "");
  p.innerHTML = `<div class="gpop-bar"><button class="icon gpx" title="Close">×</button></div>
    <div class="gpop-row"><span class="sq ${cat}"></span><div><div class="gpop-t">${esc(e.title)}</div><div class="muted">${esc(when)}</div></div></div>
    ${e.client ? `<div class="gpop-row"><span class="ic">${FOLDER_ICON}</span><div><a href="#/matter/${e.matter_id}">${esc(e.client)}</a> <span class="muted">${esc(e.ref || "")}</span></div></div>` : ""}
    ${e.where ? `<div class="gpop-row"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 21s-7-6.1-7-11a7 7 0 0 1 14 0c0 4.9-7 11-7 11z"/><circle cx="12" cy="10" r="2.5"/></svg></span><div>${esc(e.where)}</div></div>` : ""}
    ${e.who ? `<div class="gpop-row"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg></span><div>${esc(e.who)}</div></div>` : ""}
    <div class="gpop-row"><span class="ic"></span><div class="muted small">${cat === "booking" ? `From the ${esc(FIRM || "firm's")} bookings calendar` : cat === "key" ? (e.task_id ? "Deadline or hearing" : "The matter's next key date") : "Task"}${e.done ? " · done" : ""}</div></div>
    <div class="gpop-acts">${e.task_id && !e.done ? `<button class="secondary small" id="gpdone">Mark done</button>` : ""}${e.matter_id ? `<a class="btn small" href="#/matter/${e.matter_id}">Open matter</a>` : ""}</div>`;
  document.body.append(p);
  const r = el.getBoundingClientRect(); const w = 340;
  let left = r.right + 8; if (left + w > innerWidth - 12) left = Math.max(12, r.left - w - 8);
  p.style.left = left + "px"; p.style.top = Math.min(innerHeight - p.offsetHeight - 12, Math.max(12, r.top - 10)) + "px";
  const close = () => { p.remove(); document.removeEventListener("mousedown", out); };
  const out = (ev) => { if (!p.contains(ev.target)) close(); };
  setTimeout(() => document.addEventListener("mousedown", out), 0);
  p.querySelector(".gpx").onclick = close;
  p.querySelectorAll("a").forEach((x) => x.addEventListener("click", close));
  if (p.querySelector("#gpdone")) p.querySelector("#gpdone").onclick = async () => { await api("/api/tasks/" + e.task_id, { method: "PATCH", body: { done: 1 } }); close(); toast("Done"); viewCalendar(); };
}
function calAdd(day, people) {
  const b = openModal("Add to the calendar", `<form class="form" id="caf">
    <input name="title" class="big" required placeholder="Add title, e.g. Hearing at Taylor House">
    <div class="row"><div><label>Date</label><input name="due_date" type="date" value="${day}" required></div>
      <div><label>What is it?</label><select name="kind"><option value="">Task</option><option value="hearing">Hearing</option><option value="deadline">Deadline</option><option value="appointment">Appointment</option></select></div></div>
    <label>Matter (optional)</label><input id="cam" placeholder="Client or reference" autocomplete="off"><div class="pick" id="caml"></div>
    <div class="row"><div><label>For</label><select name="assigned_to">${people.map((p) => `<option ${p === ME.name ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></div>
      <div style="flex:0 0 auto"><label class="tick" style="margin-top:34px!important"><input type="checkbox" name="urgent"> Urgent</label></div></div>
    <div class="modal-foot"><button type="button" class="secondary" data-call="closeModal">Cancel</button><button>Save</button></div></form>`);
  const f = b.querySelector("#caf"); f.title.focus();
  const mid = matterPicker(b.querySelector("#cam"), b.querySelector("#caml"));
  f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f));
    try { await api("/api/tasks", { method: "POST", body: { title: v.title, due_date: v.due_date, kind: v.kind || null, urgent: !!v.urgent, assigned_to: v.assigned_to, matter_id: mid() } });
      closeModal(); toast("Added"); route(); } catch (err) { toast(err.message, true); } };
}
function matterPicker(input, list) {
  let id = null, t;
  input.oninput = () => { id = null; clearTimeout(t); t = setTimeout(async () => {
    if (!input.value.trim()) return (list.innerHTML = "");
    const ms = (await api("/api/matters?q=" + encodeURIComponent(input.value))).slice(0, 6);
    list.innerHTML = ms.map((x) => `<div data-id="${x.id}">${esc(x.client)} · ${esc(x.title)} <span class="muted">${esc(x.ref)}</span></div>`).join("");
    list.querySelectorAll("[data-id]").forEach((d) => (d.onclick = () => { id = +d.dataset.id; input.value = d.textContent; list.innerHTML = ""; }));
  }, 200); };
  return () => id;
}
async function calBookings() {
  const st = await api("/api/admin/settings");
  const b = openModal("Show the bookings calendar", `<p style="margin-top:0">To show the firm's bookings Google Calendar here: in Google Calendar on a computer, open <b>Settings</b>, click the bookings calendar on the left, scroll to <b>Integrate calendar</b> and copy the <b>Secret address in iCal format</b>. Paste it here.</p>
    <input id="bkurl" placeholder="https://calendar.google.com/calendar/ical/…/basic.ics" value="${esc(st.bookings_ics_url || "")}">
    <p class="muted small">Bookings show in purple, refreshed every 10 minutes. Keep the address private: anyone with it can see the bookings.</p><div class="modal-foot"><button id="bksave">Save</button></div>`);
  b.querySelector("#bksave").onclick = async () => { const v = b.querySelector("#bkurl").value.trim();
    if (v && !v.startsWith("https://")) return toast("It should start with https://", true);
    await api("/api/admin/settings", { method: "POST", body: { bookings_ics_url: v } }); closeModal(); toast("Saved"); viewCalendar(); };
}
async function calShare() {
  const { url } = await api("/api/calendar/link");
  const b = openModal("See these dates in Outlook or on your phone", `<p style="margin-top:0">Copy this private link. <b>Google Calendar:</b> on a computer, click <b>+</b> next to "Other calendars" › <b>From URL</b>, paste it. <b>Outlook:</b> Add calendar › Subscribe from web. <b>iPhone:</b> Settings › Calendar › Accounts › Add subscribed calendar. You get a reminder the day before each date, and a week before hearings.</p>
    <input readonly value="${esc(url)}" id="calurl"><p class="muted small">It shows matter references and what's due, never client names. It updates by itself. Keep the link private.</p>
    <div class="modal-foot"><button id="calcopy">Copy link</button></div>`);
  b.querySelector("#calcopy").onclick = () => { navigator.clipboard.writeText(url); toast("Copied"); };
  b.querySelector("#calurl").select();
}

// ---------- my time (suggested from what you did) ----------
async function viewTime(day) {
  day = day || new Date().toISOString().slice(0, 10);
  const t = await api("/api/timesheet?day=" + day);
  const total = t.entries.reduce((s, e) => s + e.minutes, 0);
  app.innerHTML = `<div class="mhead"><div class="grow"><h1>My time</h1><p class="sub">Vellum counts the time you spend on each file (in Word too, on the Windows app) and what you open, write and send. Tick what to keep. Nothing is recorded until you save it.</p></div></div>
  <div class="row" style="align-items:center;margin-bottom:12px"><div style="flex:0 0 auto"><input type="date" id="tday" value="${day}"></div>
    <div class="muted" style="flex:1">${ukDate(day)} · ${total ? `${Math.floor(total / 60)}h ${total % 60}m recorded` : "nothing recorded yet"}</div></div>
  <h2>Suggested from your day</h2>
  <div class="card flush">${t.suggestions.length ? `<table class="sugg"><tr><th></th><th>Matter</th><th>What you did</th><th>Minutes</th></tr>
    ${t.suggestions.map((s, i) => `<tr data-i="${i}"><td style="width:28px"><input type="checkbox" checked style="width:auto"></td>
      <td>${esc(s.client)}<div class="muted">${esc(s.ref)} · ${esc(s.title)}</div></td>
      <td><input class="desc" value="${esc(s.description)}">${s.measured ? `<div class="muted small">Measured: ${esc(s.measured)}</div>` : ""}</td><td><input type="number" min="1" step="6" value="${s.minutes}"></td></tr>`).join("")}</table>
    <div style="padding:12px 16px;display:flex;justify-content:flex-end"><button id="tsave">Save the ticked entries</button></div>`
    : `<p class="muted" style="padding:16px 20px;margin:0">Nothing to suggest${t.entries.length ? ", your time looks recorded" : " for this day yet"}.</p>`}</div>
  <h2>Recorded</h2>
  <div class="card flush">${t.entries.length ? `<table><tr><th>Matter</th><th>What</th><th class="num">Minutes</th><th></th></tr>${t.entries.map((e) => `<tr><td>${esc(e.client)}<div class="muted">${esc(e.ref)}</div></td><td>${esc(e.description)}</td><td class="num">${e.minutes}</td><td class="right">${e.invoice_id ? `<span class="muted small">Billed</span>` : `<button class="link" data-call="delTime" data-a1="${e.id}">Remove</button>`}</td></tr>`).join("")}</table>` : `<p class="muted" style="padding:16px 20px;margin:0">Nothing recorded on this day.</p>`}</div>
  <h2>Add time by hand</h2>
  <form class="card form" id="tman"><div class="row"><div style="flex:2"><label>Matter</label><input id="tmq" placeholder="Start typing a client or reference" autocomplete="off"><div class="pick" id="tml"></div></div>
    <div><label>Minutes</label><input name="minutes" type="number" min="1" required></div></div>
    <label>What did you do?</label><input name="description" required><p style="text-align:right;margin-bottom:0"><button>Add</button></p></form>`;
  $("#tday").onchange = (e) => viewTime(e.target.value);
  if ($("#tsave")) $("#tsave").onclick = async () => {
    let n = 0;
    for (const tr of app.querySelectorAll(".sugg tr[data-i]")) {
      if (!tr.querySelector("input[type=checkbox]").checked) continue;
      const s = t.suggestions[+tr.dataset.i];
      await api(`/api/matters/${s.matter_id}/time`, { method: "POST", body: { minutes: +tr.querySelector("input[type=number]").value, description: tr.querySelector(".desc").value, entry_date: day } }); n++;
    }
    toast(`Saved ${n} entr${n === 1 ? "y" : "ies"}`); viewTime(day);
  };
  let mid = 0, tt;
  $("#tmq").oninput = (e) => { mid = 0; clearTimeout(tt); tt = setTimeout(async () => {
    const ms = (await api("/api/matters?q=" + encodeURIComponent(e.target.value))).slice(0, 8);
    $("#tml").innerHTML = ms.map((x) => `<div data-id="${x.id}">${esc(x.client)} · ${esc(x.title)} <span class="muted">${esc(x.ref)}</span></div>`).join("");
    $("#tml").querySelectorAll("[data-id]").forEach((d) => (d.onclick = () => { mid = +d.dataset.id; $("#tmq").value = d.textContent; $("#tml").innerHTML = ""; }));
  }, 200); };
  $("#tman").onsubmit = async (e) => {
    e.preventDefault(); if (!mid) return toast("Choose the matter from the list", true);
    const v = Object.fromEntries(new FormData(e.target));
    try { await api(`/api/matters/${mid}/time`, { method: "POST", body: { minutes: +v.minutes, description: v.description, entry_date: day } }); toast("Added"); viewTime(day); } catch (err) { toast(err.message, true); }
  };
}

// ---------- reports (admin) ----------
// ---------- risk and compliance ----------
const todayIso = () => new Date().toISOString().slice(0, 10);
async function closeFile(m) {
  const [c, sug] = await Promise.all([api(`/api/matters/${m.id}/close-check`), api(`/api/matters/${m.id}/close-suggestions`).catch(() => ({ reminders: [] }))]);
  const b = openModal("Close this file", `<p class="muted" style="margin-top:0">Vellum checks the file is finished before it's closed.</p>
    <div>${c.items.map((i) => `<div class="kv"><span>${i.ok ? `<span class="pill good">Done</span>` : `<span class="pill ${i.must ? "bad" : ""}">${i.must ? "Must fix" : "Check"}</span>`}</span><div>${esc(i.text)}</div></div>`).join("")}</div>
    ${c.can_close ? `<form class="form" id="clf" data-nomic>
      <div class="row"><div><label>Keep the file until</label><input name="destroy_after" type="date" value="${c.destroy_after}"></div></div>
      <p class="muted small" style="margin:4px 0 10px">The firm keeps closed files for ${c.keep_years} years, then destroys them (UK GDPR: don't keep personal data longer than needed). ${esc(c.child_note)}</p>
      <label>Closing note (optional)</label><textarea name="note" rows="2" placeholder="e.g. Leave to remain granted. Closing letter sent and original documents returned."></textarea>
      <div class="notebox small">Before closing: send the client a closing letter, return any original documents, and tell them how long we keep their file.</div>
      <h4 class="cl-h">After it's closed</h4>
      ${sug.reminders.map((r, i) => `<div class="cl-rem"><label class="tick"><input type="checkbox" name="rem${i}" checked> ${esc(r.title)}</label><input type="date" name="remdue${i}" value="${r.due}"></div>`).join("")}
      <div class="cl-rem"><label class="tick"><input type="checkbox" name="remx"> Another reminder</label><input name="remxt" placeholder="What to remind us about"><input type="date" name="remxdue"></div>
      <label class="tick" style="margin-top:8px"><input type="checkbox" name="review" ${sug.review_link ? "checked" : "disabled"}> Ask the client for a Google review${sug.review_link ? "" : ` <span class="muted small">(add the review link in Settings › Client updates first)</span>`}</label>
      <div class="modal-foot"><button>Close the file</button></div></form>`
      : `<div class="warnbox">Sort out the "Must fix" items first, then try again.</div>`}`);
  const f = b.querySelector("#clf");
  if (f) f.onsubmit = async (e) => { e.preventDefault();
    const items = sug.reminders.map((r, i) => f["rem" + i].checked && f["remdue" + i].value ? { title: r.title, due: f["remdue" + i].value } : null).filter(Boolean);
    if (f.remx.checked && f.remxt.value.trim()) items.push({ title: f.remxt.value.trim(), due: f.remxdue.value || null });
    const v = Object.fromEntries(new FormData(f)); const review = f.review.checked;
    try { await api(`/api/matters/${m.id}/close`, { method: "POST", body: { destroy_after: v.destroy_after, note: v.note } });
      if (items.length) await api(`/api/matters/${m.id}/reminders`, { method: "POST", body: { items } });
      closeModal(); toast(`File closed${items.length ? `. ${items.length} reminder${items.length === 1 ? "" : "s"} added to the to-do list` : ""}`);
      if (review) { const d = await api(`/api/matters/${m.id}/review-request`); sendToClient(m, d, { kind: "review", title: "Ask for a review" }); } else route();
    } catch (err) { toast(err.message, true); } };
}
function idCheck(m) {
  const b = openModal("Client ID check", `<form class="form" id="idf">
    <p class="muted" style="margin-top:0">Check identity before doing work, and look again if anything doesn't add up. Keep copies of the documents on the file (Client documents folder).</p>
    <label>ID seen</label><select name="documents" required><option value="">Choose…</option><option>Passport (original seen)</option><option>BRP / eVisa share code checked</option><option>National ID card (original seen)</option><option>Driving licence (original seen)</option><option>Home Office letter / ARC card</option><option>Other (say in notes)</option></select>
    <label>Proof of address</label><input name="address_doc" placeholder="e.g. Council tax bill, March 2026 (or none: asylum support address)">
    <div class="row"><div><label>Met in person?</label><select name="met_in_person"><option value="1">Yes</option><option value="0">No, video or remote</option></select></div>
      <div><label>Risk</label><select name="risk" required><option value="">Choose…</option><option>Low</option><option>Medium</option><option>High</option></select></div></div>
    <div class="row"><div><label>Politically exposed person, or their family or close associate?</label><select name="pep"><option>No</option><option>Yes</option></select></div>
      <div><label>Checked on the <a href="https://www.gov.uk/government/publications/the-uk-sanctions-list" target="_blank" rel="noopener">UK Sanctions List</a>?</label><select name="sanctions"><option>Not on the list</option><option>Possible match</option><option>Not checked</option></select></div></div>
    <label>Where is the money for fees coming from?</label><input name="funds_source" placeholder="e.g. Client's wages; sponsor (husband) paying">
    <label>Anything unusual? (risk notes)</label><textarea name="risk_notes" rows="2" placeholder="e.g. Third party paying fees, documents look altered, client unsure of details"></textarea>
    <div class="modal-foot"><button>Save the ID check</button></div></form>`);
  const f = b.querySelector("#idf");
  f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f)); v.met_in_person = v.met_in_person === "1"; v.matter_id = m.id;
    try { await api(`/api/clients/${m.client_id}/id-check`, { method: "POST", body: v }); closeModal(); toast(v.sanctions === "Possible match" ? "Saved as high risk. Stop work and tell the supervising solicitor today: a sanctions match must be reported." : v.risk === "High" || v.pep === "Yes" ? "Saved as high risk. Tell the supervising solicitor before going further." : "ID check saved"); route(); } catch (err) { toast(err.message, true); } };
}
function addUndertaking(m) {
  const b = openModal("Record an undertaking", `<form class="form" id="unf">
    <p class="muted" style="margin-top:0">An undertaking is a promise the firm must keep (for example, to hold money or send documents). The SRA treats breaking one as serious, so every one goes on the register.</p>
    <label>Given to</label><input name="given_to" required placeholder="e.g. Home Office Presenting Officers Unit, other side's solicitor">
    <label>What we promised</label><textarea name="wording" required rows="3" placeholder="e.g. To send the original passport by 15 January 2027"></textarea>
    <div class="row"><div><label>Given on</label><input name="given_on" type="date" value="${todayIso()}" required></div><div><label>Due by</label><input name="due" type="date"></div></div>
    <div class="modal-foot"><button>Add to the register</button></div></form>`);
  const f = b.querySelector("#unf");
  f.onsubmit = async (e) => { e.preventDefault(); try { await api("/api/undertakings", { method: "POST", body: { ...Object.fromEntries(new FormData(f)), matter_id: m ? m.id : null } }); closeModal(); toast("Undertaking recorded"); route(); } catch (err) { toast(err.message, true); } };
}
function addComplaint(m) {
  const b = openModal("Log a complaint", `<form class="form" id="cpf">
    <p class="muted" style="margin-top:0">Log every complaint, even a small one by phone. The firm must send a final answer within 8 weeks and tell the client they can go to the Legal Ombudsman.</p>
    <div class="row"><div><label>From</label><input name="complainant" required value="${m ? esc(m.client.name) : ""}"></div><div><label>Received</label><input name="received" type="date" value="${todayIso()}" required></div></div>
    <label>What is the complaint?</label><textarea name="summary" required rows="3"></textarea>
    <label>About</label><select name="about"><option>Service</option><option>Fees / bill</option><option>Delay</option><option>Communication</option><option>Outcome</option><option>Staff conduct</option><option>Other</option></select>
    <div class="modal-foot"><button>Log the complaint</button></div></form>`);
  const f = b.querySelector("#cpf");
  f.onsubmit = async (e) => { e.preventDefault(); try { await api("/api/complaints", { method: "POST", body: { ...Object.fromEntries(new FormData(f)), matter_id: m ? m.id : null } }); closeModal(); toast("Complaint logged. Acknowledge it in writing."); route(); } catch (err) { toast(err.message, true); } };
}
function reviewFile(m) {
  const qs = ["Client care letter sent, with costs information", "ID checked and conflict check done", "Key dates and deadlines on the calendar", "Advice recorded in attendance notes", "Client kept up to date", "Client money handled correctly", "Bills match the time recorded"];
  const b = openModal("Review this file", `<form class="form" id="rvf">
    <p class="muted" style="margin-top:0">Tick what you've checked.</p>
    ${qs.map((q) => `<label class="tick"><input type="checkbox" name="q" value="${esc(q)}"> ${esc(q)}</label>`).join("")}
    <label>Result</label><select name="outcome" required><option>No problems</option><option>Minor points</option><option>Needs action</option></select>
    <label>Notes</label><textarea name="notes" rows="2"></textarea>
    <label>Actions for the fee earner (goes on their to-do list)</label><input name="actions" placeholder="e.g. Add attendance note for 3 Dec call">
    <div class="modal-foot"><button>Save review</button></div></form>`);
  const f = b.querySelector("#rvf");
  f.onsubmit = async (e) => { e.preventDefault(); const fd = new FormData(f); const ticks = fd.getAll("q");
    const body = { outcome: fd.get("outcome"), actions: fd.get("actions"), notes: (ticks.length ? "Checked: " + ticks.join("; ") + ". " : "") + (fd.get("notes") || "") };
    try { await api(`/api/matters/${m.id}/review`, { method: "POST", body }); closeModal(); toast("Review saved"); route(); } catch (err) { toast(err.message, true); } };
}
window.closeComplaint = async (id) => { const o = await askText("What was the outcome? (e.g. Apology and £100 off the bill; client told about the Legal Ombudsman)"); if (!o) return; await api(`/api/complaints/${id}/close`, { method: "POST", body: { outcome: o } }); route(); };
window.discharge = async (id) => { if (!await askConfirm("Mark this undertaking as done?", { ok: "Mark as done" })) return; await api(`/api/undertakings/${id}/discharge`, { method: "POST" }); route(); };
window.destroyFile = async (id, ref) => { const t = await askText(`This permanently deletes every document on ${ref}. The accounts records and log are kept.\n\nType ${ref} to confirm:`, "", { ok: "Delete the documents", danger: true }); if (!t) return;
  try { await api(`/api/matters/${id}/destroy`, { method: "POST", body: { confirm: t } }); toast("Documents destroyed"); route(); } catch (e) { toast(e.message, true); } };
window.reviewById = async (id) => reviewFile(await api("/api/matters/" + id));

async function viewCompliance() {
  const r = await api("/api/compliance");
  const admin = ME.role === "admin";
  const tbl = (head, rows, empty) => rows.length ? `<table><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr>${rows.join("")}</table>` : `<p class="muted" style="padding:14px 18px;margin:0">${empty}</p>`;
  const ml = (x, id = x.matter_id ?? x.id) => x.ref ? `<a href="#/matter/${id}">${esc(x.ref)}</a>` : `<span class="muted">Firm</span>`;
  const n = (v, bad) => fig(v, v, bad ? "owed" : "");
  app.innerHTML = `<div class="mhead"><div class="grow"><h1>Compliance</h1><p class="sub">The registers and checks the SRA expects, in one place. Anything in red needs doing.</p></div>
    <div style="display:flex;gap:8px;margin-top:16px"><button class="secondary" id="gcomp">Log a complaint</button><button class="secondary" id="gund">Record an undertaking</button></div></div>
  <div class="stats"><div><span>Open complaints</span>${n(r.complaints.length, r.complaints.some((c) => c.overdue))}</div>
    <div><span>Open undertakings</span>${n(r.undertakings.length, r.undertakings.some((c) => c.overdue))}</div>
    <div><span>Clients without ID check</span>${n(r.missing_id.length, true)}</div>
    <div><span>Old client money</span>${n(r.old_money.length, true)}</div>
    <div><span>Files to review</span>${n(r.review.due_count, false)}</div></div>
  ${r.reconciliation_due.length ? `<div class="warnbox">Client account reconciliation is due (every 5 weeks): ${r.reconciliation_due.map((x) => esc(x.bank)).join(", ")}. <a href="#/accounts">Go to Accounts</a></div>` : ""}
  <h2>Complaints register</h2><div class="card flush">${tbl(["Received", "From", "Matter", "Complaint", "Final answer due", ""], r.complaints_all.map((c) => `<tr><td>${ukDate(c.received)}</td><td>${esc(c.complainant)}</td><td>${ml(c)}</td><td>${esc(c.summary)}${c.outcome ? `<div class="muted small">Outcome: ${esc(c.outcome)}</div>` : ""}</td>
    <td class="${c.overdue ? "owed" : ""}">${c.status === "Open" ? ukDate(c.final_response_due) : `<span class="pill good">Closed ${ukDate(c.closed_at)}</span>`}</td><td class="right">${c.status === "Open" ? `<button class="link" data-call="closeComplaint" data-a1="${c.id}">Close</button>` : ""}</td></tr>`), "No complaints. Log every complaint here, even small ones.")}</div>
  <h2>Undertakings register</h2><div class="card flush">${tbl(["Given", "By", "To", "Matter", "What we promised", "Due", ""], r.undertakings_all.map((x) => `<tr><td>${ukDate(x.given_on)}</td><td>${esc(x.given_by)}</td><td>${esc(x.given_to)}</td><td>${ml(x)}</td><td>${esc(x.wording)}</td>
    <td class="${x.overdue ? "owed" : ""}">${x.discharged_on ? `<span class="pill good">Done ${ukDate(x.discharged_on)}</span>` : ukDate(x.due)}</td><td class="right">${x.discharged_on ? "" : `<button class="link" data-call="discharge" data-a1="${x.id}">Mark done</button>`}</td></tr>`), "No undertakings given.")}</div>
  <div class="row" style="align-items:start">
    <div><h2>Clients without an ID check</h2><div class="card flush">${tbl(["Client", "Matter", "Opened"], r.missing_id.map((x) => `<tr><td>${esc(x.name)}</td><td><a href="#/matter/${x.id}">${esc(x.ref)}</a></td><td class="muted">${ukDate((x.created_at || "").slice(0, 10))}</td></tr>`), "Every open client has been checked.")}</div></div>
    <div><h2>Client money held too long</h2><div class="card flush">${tbl(["Client", "Matter", "Held", "Last movement"], r.old_money.map((x) => `<tr><td>${esc(x.name)}</td><td><a href="#/matter/${x.id}/accounts">${esc(x.ref)}</a>${x.status !== "Open" ? ` <span class="pill bad">${esc(x.status)}</span>` : ""}</td><td class="owed">${money(x.balance)}</td><td class="muted">${ukDate(x.last_movement)}</td></tr>`), "None. (Money untouched for 3 months, or left on a closed file, shows here. Return it promptly.)")}</div></div></div>
  <h2>File reviews${admin ? "" : ""}</h2><p class="muted small" style="margin-top:-6px">${r.review.due_count} open file${r.review.due_count === 1 ? "" : "s"} not reviewed in the last 6 months. This month's sample, two per fee earner:</p>
  <div class="card flush">${tbl(["Matter", "Client", "Fee earner", "Last review", ""], r.review.sample.map((x) => `<tr><td><a href="#/matter/${x.id}">${esc(x.ref)}</a></td><td>${esc(x.name)}</td><td>${esc(x.who || "")}</td><td class="muted">${x.last_review ? ukDate(x.last_review) : "Never"}</td><td class="right">${admin ? `<button class="link" data-call="reviewById" data-a1="${x.id}">Review</button>` : ""}</td></tr>`), "All files reviewed recently.")}</div>
  ${r.reviews.length ? `<div class="card flush">${tbl(["Reviewed", "Matter", "By", "Result", "Notes"], r.reviews.slice(0, 10).map((x) => `<tr><td>${ukDate(x.reviewed_on)}</td><td><a href="#/matter/${x.matter_id}">${esc(x.ref)}</a></td><td>${esc(x.reviewer)}</td><td>${esc(x.outcome)}</td><td class="muted small">${esc(x.notes || "")}</td></tr>`), "")}</div>` : ""}
  <h2>Closed files past their keep-until date</h2><p class="muted small" style="margin-top:-6px">Closed files are kept for ${r.keep_years} years, then destroyed. Accounts records and the log are kept.</p>
  <div class="card flush">${tbl(["Matter", "Client", "Closed", "Keep until", ""], r.destroy.map((x) => `<tr><td><a href="#/matter/${x.id}">${esc(x.ref)}</a></td><td>${esc(x.name)}</td><td>${ukDate(x.closed_at)}</td><td class="owed">${ukDate(x.destroy_after)}</td><td class="right">${admin ? `<button class="link" data-call="destroyFile" data-a1="${x.id}" data-a2="${esc(x.ref)}">Destroy documents</button>` : ""}</td></tr>`), "Nothing to destroy yet.")}</div>`;
  $("#gcomp").onclick = () => addComplaint(null);
  $("#gund").onclick = () => addUndertaking(null);
}

let REPORT_RANGE = null;
function reportPresets() {
  const d = new Date(), y = d.getFullYear(), mo = d.getMonth();
  const iso = (x) => new Date(x.getTime() - x.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  const q = Math.floor(mo / 3) * 3;
  return [["This month", iso(new Date(y, mo, 1)), today()], ["Last month", iso(new Date(y, mo - 1, 1)), iso(new Date(y, mo, 0))],
    ["This quarter", iso(new Date(y, q, 1)), today()], ["Last quarter", iso(new Date(y, q - 3, 1)), iso(new Date(y, q, 0))],
    ["This year", iso(new Date(y, 0, 1)), today()], ["Last year", iso(new Date(y - 1, 0, 1)), iso(new Date(y - 1, 11, 31))]];
}
// Reports that come to you: these figures on Today every Monday or on the 1st (and by email to yourself, if ticked)
async function reportSub(box) {
  let r; try { r = await api("/api/report-subs", { bg: true }); } catch { return; }
  box.innerHTML = `<label class="small muted" for="rsev">Show these figures on Today</label>
    <select id="rsev"><option value="">Never</option>${Object.entries(r.choices).map(([k, l]) => `<option value="${k}" ${r.every === k ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
    ${r.can_email ? `<label class="small rs-mail"><input type="checkbox" id="rsmail" ${r.email ? "checked" : ""} ${r.every ? "" : "disabled"}> Email them to me too (your own mailbox only, no client names)</label>` : ""}`;
  const save = async () => { const every = box.querySelector("#rsev").value, m = box.querySelector("#rsmail");
    try { await api("/api/report-subs", { method: "POST", body: { every, email: !!(m && m.checked && every) } }); toast(every ? "They'll be on Today" : "Stopped"); reportSub(box); } catch (e) { toast(e.message, true); } };
  box.querySelector("#rsev").onchange = save; if (box.querySelector("#rsmail")) box.querySelector("#rsmail").onchange = save;
}
function digestCard(d) {
  const f = (l, v, cls = "") => `<div><span>${l}</span><b class="${cls}">${v}</b></div>`;
  return `<section class="tdcard" id="tddigest"><header><h2>${d.every === "week" ? "Last week's figures" : "Last month's figures"}</h2><span class="muted small">${esc(d.label)}</span></header>
    <div class="dg-figs">${f("Billed", money(d.billed))}${f("Paid to us", money(d.paid))}${f("Owed now", money(d.owed), d.owed ? "owed" : "")}${f("Unbilled time", money(d.unbilled))}${f("Client money held", money(d.client_money))}</div>
    ${d.owed_90 ? `<p class="small" style="margin:8px 0 0"><b class="owed">${money(d.owed_90)}</b> has been owed for over 90 days.</p>` : ""}
    ${d.quiet || d.over_estimate ? `<p class="small muted" style="margin:6px 0 0">${[d.quiet ? `${d.quiet} file${d.quiet === 1 ? "" : "s"} with no work for 30 days` : "", d.over_estimate ? `${d.over_estimate} near or over the fee estimate` : ""].filter(Boolean).join(" · ")}</p>` : ""}
    ${d.time.length ? `<p class="small muted" style="margin:6px 0 0">Time recorded: ${d.time.map((t) => `${esc(t.name.split(" ")[0])} ${Math.floor(t.minutes / 60)}h ${String(t.minutes % 60).padStart(2, "0")}m`).join(" · ")}</p>` : ""}
    <div class="row" style="gap:8px;margin-top:10px"><button class="small" id="dgopen">Open the report</button><button class="secondary small" id="dgdone">Done</button></div></section>`;
}

async function viewReports() {
  const P = reportPresets();
  REPORT_RANGE = REPORT_RANGE || { start: P[4][1], end: P[4][2] };
  const R = REPORT_RANGE;
  let r;
  try { r = await api(`/api/reports?start=${R.start}&end=${R.end}`); } catch (e) { return toast(e.message, true); }
  const hm = (m) => `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
  const sum = (a, k) => a.reduce((s, x) => s + (x[k] || 0), 0);
  // Long lists come in part (the first 100); the download has every line.
  const tbl = (head, rows, all, empty) => rows.length ? `<table><tr>${head.map((h) => `<th ${h.startsWith("#") ? 'class="num"' : ""}>${h.replace("#", "")}</th>`).join("")}</tr>${rows.join("")}</table>${all > rows.length ? `<p class="muted small" style="padding:10px 18px;margin:0">Showing ${rows.length} of ${all}. The download has them all.</p>` : ""}` : `<p class="muted" style="padding:14px 18px;margin:0">${empty || "Nothing in this period."}</p>`;
  const T = r.totals || { payments: sum(r.payments, "amount_pence"), owed: sum(r.debtors, "unpaid"), wip: sum(r.wip_matters, "value"), client_money: sum(r.client_money, "held") }, N = r.counts || {};
  const mlink = (x) => `<a href="#/matter/${x.matter_id}">${esc(x.client || "")}</a><div class="muted">${esc(x.ref || "")}</div>`;
  const dl = (what) => `<a class="dl" href="/api/reports/export?what=${what}&start=${R.start}&end=${R.end}" download>Download (Excel)</a>`;
  const label = P.find((p) => p[1] === R.start && p[2] === R.end);
  const people = [...new Set([...r.time_people, ...r.wip_people, ...r.billed_people].map((p) => p.name))];
  app.innerHTML = `<div class="mhead"><div class="grow"><h1>Reports</h1><p class="sub">${label ? label[0] : `${ukDate(R.start)} to ${ukDate(R.end)}`}. Unbilled time, money owed and client money are as at today. Only partners and admins see this page.</p></div></div>
  <div class="repsub" id="repsub"></div>
  <div class="daterange"><div class="seg">${P.map(([n, a, b]) => `<button data-a="${a}" data-b="${b}" class="${a === R.start && b === R.end ? "on" : ""}">${n}</button>`).join("")}</div>
    <div><label class="small muted">From</label><input type="date" id="rs" value="${R.start}" max="${today()}"></div><div><label class="small muted">To</label><input type="date" id="re" value="${R.end}"></div></div>
  <div class="stats"><div><span>Billed in the period (before VAT)</span><b>${money(r.vat.sales_net)}</b></div>
    <div><span>VAT on bills in the period</span><b>${money(r.vat.vat)}</b></div>
    <div><span>Paid to us in the period</span><b>${money(T.payments)}</b></div>
    <div><span>Owed to us now</span><b class="${T.owed ? "owed" : ""}">${money(T.owed)}</b></div>
    <div><span>Unbilled time now</span><b>${money(T.wip)}</b></div>
    <div><span>Client money held now</span><b>${money(T.client_money)}</b></div></div>
  <h2>Bills and credit notes ${dl("bills")}</h2><div class="card flush">${tbl(["Date", "Number", "Client", "#Fees", "#VAT", "#Disbursements", "#Total", "#Unpaid now"],
    r.bills.map((b) => `<tr><td>${ukDate(b.issue_date)}</td><td>${esc(b.number)}${b.kind === "credit" ? ` <span class="pill">Credit note${b.credit_of_number ? " for " + esc(b.credit_of_number) : ""}</span>` : ""}</td><td>${mlink(b)}</td><td class="num">${money(b.net_pence)}</td><td class="num">${money(b.vat_pence)}</td><td class="num">${money(b.disb_pence)}</td><td class="num"><b>${money(b.total)}</b></td><td class="num ${b.unpaid > 0 ? "owed" : ""}">${b.kind === "credit" ? "" : b.unpaid > 0 ? money(b.unpaid) : b.written_off ? "Written off" : "Paid"}</td></tr>`), N.bills)}</div>
  <div class="row" style="align-items:start">
    <div><h2>Payments received ${dl("payments")}</h2><div class="card flush">${tbl(["Date", "Client", "Bill", "#Amount"], r.payments.map((p) => `<tr><td>${ukDate(p.tx_date)}</td><td>${mlink(p)}</td><td>${esc(p.bill || "")}${p.kind === "transfer_in" ? `<div class="muted small">from client account</div>` : ""}</td><td class="num">${money(p.amount_pence)}</td></tr>`), N.payments)}</div></div>
    <div><h2>Who owes us, by age ${dl("debtors")}</h2><div class="card flush">${tbl(["Band", "#Owed"], Object.entries(r.aged).map(([k, v]) => `<tr><td>${k} days</td><td class="num ${v && k !== "0-30" ? "owed" : ""}">${money(v)}</td></tr>`))}</div>
      <div class="card flush">${tbl(["Client", "Bill", "#Days", "#Owed"], r.debtors.map((d) => `<tr><td>${mlink(d)}</td><td>${esc(d.number)}</td><td class="num">${d.days}</td><td class="num owed">${money(d.unpaid)}</td></tr>`), N.debtors)}</div></div></div>
  <div class="row" style="align-items:start">
    <div><h2>People ${dl("time")}</h2><div class="card flush">${tbl(["Person", "#Time recorded", "#Billed (before VAT)", "#Unbilled now"],
      people.map((n) => { const t = r.time_people.find((p) => p.name === n) || {}, w = r.wip_people.find((p) => p.name === n) || {}, b = r.billed_people.find((p) => p.name === n) || {};
        return `<tr><td>${esc(n)}</td><td class="num">${hm(t.minutes || 0)}</td><td class="num">${money(b.billed || 0)}</td><td class="num">${money(w.value || 0)}</td></tr>`; }))}</div></div>
    <div><h2>Unbilled time by matter ${dl("wip")}</h2><div class="card flush">${tbl(["Matter", "#Time", "#Value"], r.wip_matters.slice(0, 15).map((x) => `<tr><td>${mlink(x)}</td><td class="num">${hm(x.minutes)}</td><td class="num">${money(x.value)}</td></tr>`))}</div></div></div>
  <div class="row" style="align-items:start">
    <div><h2>Client money held ${dl("client_money")}</h2><div class="card flush">${tbl(["Client", "#Held"], r.client_money.map((x) => `<tr><td>${mlink(x)}</td><td class="num">${money(x.held)}</td></tr>`), N.client_money)}</div></div>
    <div><h2>Written off ${dl("writeoffs")}</h2><div class="card flush">${tbl(["Date", "Client", "Bill", "#Amount"], r.writeoffs.map((w) => `<tr><td>${ukDate(w.on_date)}</td><td>${mlink(w)}</td><td>${esc(w.bill)}<div class="muted small">${esc(w.reason)}</div></td><td class="num">${money(w.amount_pence)}</td></tr>`), N.writeoffs)}</div></div></div>
  <div class="row" style="align-items:start">
    <div><h2>New matters</h2><div class="card flush">${tbl(["Type", "#Opened", "#Still open"], r.opened.map((x) => `<tr><td>${areaPill(x.area)} ${esc(x.type)}</td><td class="num">${x.n}</td><td class="num">${x.open}</td></tr>`))}</div></div>
    <div><h2>How clients found us</h2><div class="card flush">${tbl(["Source", "#Matters"], r.referrers.map((x) => `<tr><td>${esc(x.referrer)}</td><td class="num">${x.n}</td></tr>`))}</div></div></div>
  <div class="row" style="align-items:start">
    <div><h2>Open files with no work for 30 days ${dl("quiet")}</h2><div class="card flush">${tbl(["Matter", "Person acting", "#Days", "Next key date"], (r.quiet || []).map((q) => `<tr><td>${mlink(q)}<div class="muted small">${esc(q.title)}</div></td><td>${esc(q.person || "")}</td><td class="num">${q.days}</td><td>${q.next_date ? ukDate(q.next_date) : `<span class="muted">None set</span>`}</td></tr>`), N.quiet, "Every open file has been worked on in the last 30 days.")}</div></div>
    <div><h2>Near or over the fee estimate ${dl("over_estimate")}</h2><p class="muted small" style="margin:-4px 0 8px">Time recorded is worth 80% or more of the estimate the client was given. Tell the client and revise the estimate before it is passed.</p><div class="card flush">${tbl(["Matter", "Person acting", "#Estimate", "#Time so far", "#Used"], (r.over_estimate || []).map((o) => `<tr><td>${mlink(o)}</td><td>${esc(o.person || "")}</td><td class="num">${money(o.estimate)}</td><td class="num">${money(o.value)}</td><td class="num ${o.used >= 100 ? "owed" : ""}">${o.used}%</td></tr>`), N.over_estimate, "No open matter is near its fee estimate.")}</div></div></div>
  <h2>Conflict checks</h2><div class="card flush">${tbl(["When", "Names checked", "Result", "By"], r.conflicts.map((c) => `<tr><td class="muted">${esc((c.checked_at || "").slice(0, 16))}</td><td>${esc(c.names)}</td><td class="${c.hits ? "owed" : "paid"}">${esc(c.result || (c.hits ? c.hits + " found" : "Clear"))}</td><td class="muted">${esc(c.checked_by || "")}</td></tr>`))}</div>`;
  reportSub($("#repsub"));
  app.querySelectorAll(".daterange [data-a]").forEach((b) => (b.onclick = () => { REPORT_RANGE = { start: b.dataset.a, end: b.dataset.b }; viewReports(); }));
  const pick = () => { const a = $("#rs").value, b = $("#re").value; if (a && b && a <= b) { REPORT_RANGE = { start: a, end: b }; viewReports(); } };
  $("#rs").onchange = pick; $("#re").onchange = pick;
}

// ---------- speak to fill ----------
// Press, speak, press again. The recording is typed out on the Vellum server and (if AI is on)
// sorted into the form's boxes. Filled boxes are highlighted so they can be checked.
const MIC_SVG = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>`;
function formFields(form) {
  const out = [];
  form.querySelectorAll("input[name], select[name], textarea[name]").forEach((el) => {
    if (el.type === "hidden" || el.type === "checkbox" || el.type === "file" || el.closest("[hidden]")) return;
    const lab = el.closest("div")?.querySelector("label")?.textContent || el.placeholder || el.name;
    const f = { name: el.name, label: lab + (el.type === "date" ? " (date)" : "") + (el.placeholder ? ` (e.g. ${el.placeholder.replace(/^e\.g\.\s*/, "")})` : "") };
    if (el.tagName === "SELECT") f.options = [...el.options].map((o) => o.value).filter(Boolean);
    out.push(f);
  });
  return out;
}

// Every form gets a Speak button: say the details and Vellum fills the right boxes, then you check and edit.
function autoMic(root = document) {
  root.querySelectorAll("form").forEach((f) => {
    if (f.dataset.mic || f.querySelector("button.mic") || f.querySelector('input[type=password], input[name=password], input[type=file]') || f.closest("[data-nomic]")) return;
    const boxes = f.querySelectorAll('input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=search]), textarea, select');
    if (boxes.length < 1 || (boxes.length === 1 && boxes[0].tagName !== "TEXTAREA")) return;
    if (!formFields(f).length && !f.querySelector("textarea")) return;
    f.dataset.mic = "1";
    const bar = document.createElement("div"); bar.className = "micbar";
    bar.append(speakButton(f, "Speak"));
    // on the form's heading when it has one, so it doesn't take a row of its own
    const isHead = (x) => x && /^H[23]$/.test(x.tagName) && !x.querySelector(".micbar");
    const head = isHead(f.previousElementSibling) ? f.previousElementSibling : isHead(f.firstElementChild) ? f.firstElementChild : null;
    if (head) { head.classList.add("has-mic"); head.append(bar); }
    else if (/flex|grid/.test(getComputedStyle(f).display)) { bar.style.margin = "0"; bar.style.alignSelf = "flex-end"; f.append(bar); } else f.prepend(bar);
  });
}
new MutationObserver(() => autoMic()).observe(document.documentElement, { childList: true, subtree: true });

// Address boxes: type part of an address and pick it from the list (see Settings for full addresses).
function addressAssist(el) {
  if (el.dataset.addr) return; el.dataset.addr = "1"; el.setAttribute("autocomplete", "off");
  const wrap = document.createElement("div"); wrap.className = "addr-wrap"; el.before(wrap); wrap.append(el);
  const list = document.createElement("div"); list.className = "addr-list"; list.hidden = true; wrap.append(list);
  let timer = null, items = [], on = -1, seq = 0;
  const hide = () => { list.hidden = true; on = -1; };
  const draw = (r) => {
    items = r.items || [];
    if (!items.length) return hide();
    list.innerHTML = items.map((it, i) => `<div data-i="${i}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21z"/><circle cx="12" cy="9.5" r="2.5"/></svg><span>${esc(it.label)}${it.hint ? ` <small>${esc(it.hint)}</small>` : ""}</span></div>`).join("") +
      (r.full ? "" : `<p class="addr-note">Postcode only. For full addresses, add an address lookup key in Settings.</p>`);
    list.hidden = false; on = -1;
  };
  const choose = async (it) => {
    hide();
    try { const r = await api("/api/address/pick?" + new URLSearchParams({ id: it.id, typed: el.value }));
      el.value = r.address; el.classList.add("filled"); el.dispatchEvent(new Event("change", { bubbles: true })); el.focus(); }
    catch (e) { toast(e.message, true); }
  };
  el.addEventListener("input", (e) => {
    if (!e.isTrusted) return;
    clearTimeout(timer); const q = el.value.trim();
    if (q.length < 2) return hide();
    timer = setTimeout(async () => { const n = ++seq; try { const r = await api("/api/address?q=" + encodeURIComponent(q)); if (n === seq) draw(r); } catch { hide(); } }, 260);
  });
  el.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    const rows = list.querySelectorAll("[data-i]");
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); on = (on + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length; rows.forEach((r, i) => r.classList.toggle("on", i === on)); }
    else if (e.key === "Enter" && on >= 0) { e.preventDefault(); choose(items[on]); }
    else if (e.key === "Escape") { e.stopPropagation(); hide(); }
  });
  list.addEventListener("mousedown", (e) => { const r = e.target.closest("[data-i]"); if (r) { e.preventDefault(); choose(items[+r.dataset.i]); } });
  el.addEventListener("blur", () => setTimeout(hide, 150));
}
new MutationObserver(() => document.querySelectorAll('input[name=address]:not([type=email]):not([data-addr]), textarea[name=firm_address]:not([data-addr])').forEach(addressAssist))
  .observe(document.documentElement, { childList: true, subtree: true });

function fillForm(form, values) {
  let n = 0;
  for (const [k, v] of Object.entries(values || {})) {
    const el = form.querySelector(`[name="${k}"]`);
    if (!el || el.closest("[hidden]") || !v) continue;
    if (el.tagName === "SELECT" && ![...el.options].some((o) => o.value === v)) continue;
    el.value = v; el.classList.add("filled"); el.dispatchEvent(new Event("change", { bubbles: true })); el.dispatchEvent(new Event("input", { bubbles: true })); n++;
    el.addEventListener("input", () => el.classList.remove("filled"), { once: true });
  }
  return n;
}
function speakButton(form, label = "Speak the details") {
  const b = document.createElement("button");
  b.type = "button"; b.className = "mic";
  b.innerHTML = `${MIC_SVG}<span>${label}</span>`;
  let rec = null, chunks = [];
  const reset = () => { b.classList.remove("rec"); b.disabled = false; b.querySelector("span").textContent = label; };
  b.onclick = async () => {
    if (rec) { rec.stop(); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch { return toast("Vellum can't hear you. Allow the microphone when the browser asks.", true); }
    chunks = [];
    rec = new MediaRecorder(stream);
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop()); rec = null;
      b.classList.remove("rec"); b.disabled = true; b.querySelector("span").textContent = "Typing it out…";
      const fd = new FormData();
      fd.append("audio", new Blob(chunks, { type: chunks[0]?.type || "audio/webm" }), "speech.webm");
      fd.append("fields", JSON.stringify(formFields(form)));
      try {
        const r = await api("/api/voice/fill", { method: "POST", body: fd });
        const n = fillForm(form, r.values);
        if (n) toast(`Filled ${n} box${n === 1 ? "" : "es"}. Check the highlighted ones.`);
        else if (r.text) {
          const notes = form.querySelector("textarea");
          if (notes) { notes.value = (notes.value ? notes.value + "\n" : "") + r.text; notes.classList.add("filled"); }
          toast(r.ai ? "Couldn't match what you said to the boxes. It's in the notes box instead." : "Typed out into the notes box. (Switch AI on to fill the boxes automatically.)", !r.ai);
        } else toast("Didn't catch that. Try again a little closer to the microphone.", true);
      } catch (e) { toast(e.message, true); }
      reset();
    };
    rec.start();
    b.classList.add("rec"); b.querySelector("span").textContent = "Listening… press to stop";
  };
  return b;
}

// A plain microphone that types what you say into a box (used on the Ask Vellum jobs page).
function dictateButton(ta, after) {
  const b = document.createElement("button");
  b.type = "button"; b.className = "cl-mic"; b.title = "Speak instead of typing";
  b.innerHTML = MIC_SVG;
  let rec = null, chunks = [];
  b.onclick = async () => {
    if (rec) { rec.stop(); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch { return toast("Allow the microphone when the browser asks.", true); }
    chunks = []; rec = new MediaRecorder(stream);
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop()); rec = null; b.classList.remove("rec"); b.classList.add("busy"); b.disabled = true;
      const fd = new FormData(); fd.append("audio", new Blob(chunks, { type: chunks[0]?.type || "audio/webm" }), "speech.webm");
      try { const r = await api("/api/voice/text", { method: "POST", body: fd });
        if (r.text) { ta.value = (ta.value.trim() ? ta.value.trim() + " " : "") + r.text; ta.focus(); after && after(); } else toast("Didn't catch that. Try again.", true); }
      catch (e) { toast(e.message, true); }
      b.classList.remove("busy"); b.disabled = false;
    };
    rec.start(); b.classList.add("rec"); b.title = "Listening… press again when you've finished";
  };
  return b;
}

// ---------- new matter ----------
let TYPES = null;
const ID_DOCS = ["Passport (original seen)", "BRP / eVisa share code checked", "National ID card (original seen)", "Driving licence (original seen)", "Home Office letter / ARC card", "Other (say in notes)"];
async function viewNew() {
  const people = await api("/api/people");
  TYPES = TYPES || await api("/api/matter-types");
  const st = { area: null, type: null };
  app.innerHTML = `<div class="crumb"><a href="#/matters">Matters</a> › New matter</div><h1>New matter</h1><p class="sub">Start from the client's documents, or choose the area of law and type it in.</p>
    <div class="intake" id="intake">
      <div class="intake-ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M12 11v6M9 14l3-3 3 3"/></svg></div>
      <div class="grow"><b>Fill everything in from the client's documents</b><div class="muted">Choose the client's folder (or a few files, like the refusal letter and passport). Vellum reads them, fills in the form below for you to check, and files every document into the new matter.</div>
        <div id="intakemsg"></div></div>
      <div class="intake-btns"><button type="button" id="infolder">Choose a folder</button><button type="button" class="secondary" id="infiles">Choose files</button></div>
    </div>
    <h2 style="margin-top:24px">1. Area</h2><div class="choices" id="areas">${Object.entries(TYPES.areas).map(([k, a]) => `<button type="button" class="choice" data-area="${k}">${esc(a.label)}<small>${esc(a.hint)}</small></button>`).join("")}</div>
    <div id="typebox" hidden><h2>2. Type of matter</h2><div class="choices" id="types"></div></div>
    <form id="nf" hidden><div class="mhead" style="align-items:center"><h2 class="grow" style="margin-bottom:10px">3. Details</h2><span id="spk"></span></div>
    <div class="card">
      <div class="row"><div style="flex:2"><label>Matter description</label><input name="title" required></div>
        <div><label>Funding</label><select name="funding">${TYPES.funding.map((f) => `<option>${esc(f)}</option>`).join("")}</select></div></div>
      <div class="row"><div><label>Person responsible</label><select name="fee_earner">${people.map((p) => `<option ${p === ME.name ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></div>
        <div><label>Person acting</label><select name="person_acting"><option value="">Same person</option>${people.map((p) => `<option>${esc(p)}</option>`).join("")}</select></div>
        <div><label>Person assisting</label><select name="person_assisting"><option value="">Nobody</option>${people.map((p) => `<option>${esc(p)}</option>`).join("")}</select></div></div>
      <div class="row"><div><label>How did they find us?</label><select name="referrer"><option value="">Choose…</option>${(TYPES.referrers || []).map((r) => `<option>${esc(r)}</option>`).join("")}</select></div>
        <div><label>Fee estimate given (£, optional)</label><input name="fee_estimate" inputmode="decimal" placeholder="e.g. 1500"></div></div>
      <div class="row"><div><label>Court, tribunal or office</label><input name="forum"></div><div><label>Court or appeal ref</label><input name="court_ref" placeholder="e.g. PA/12345/2026"></div>
        <div><label>Next key date</label><input type="date" name="next_date"></div><div><label>What's due then</label><input name="next_date_note" placeholder="e.g. Bundle due"></div></div>
    </div>
    <div class="card"><h3>Client</h3><input type="hidden" name="client_id">
      <div id="cpicked" hidden></div>
      <div id="newc"><div class="row"><div><label>Full name</label><input name="name" autocomplete="off" placeholder="Type the name: Vellum shows anyone already on file"></div><div><label>Date of birth</label><input type="date" name="dob"></div><div><label>Nationality</label><input name="nationality"></div></div>
      <div id="csame"></div>
      <div class="row"><div><label>Email</label><input name="email" type="email"></div><div><label>Phone</label><input name="phone"></div><div><label>Language</label><input name="language" placeholder="e.g. Urdu, Tigrinya"></div></div>
      <div class="row"><div><label>Home Office ref</label><input name="ho_ref"></div><div><label>Passport number</label><input name="passport_no"></div></div>
      <label>Address</label><input name="address"></div>
      <label>Notes</label><textarea name="notes" placeholder="Anything else said at the first meeting"></textarea>
    </div>
    <div class="card" id="idcard"><h3>ID and money checks</h3>
      <p class="muted" style="margin-top:0" id="idnote">Needed before work starts. Fill this in if you have seen the client's ID today, or leave it and do it from the matter later.</p>
      <div id="idfields"><div class="row"><div><label>ID seen</label><select name="id_documents"><option value="">Not yet</option>${ID_DOCS.map((d) => `<option>${esc(d)}</option>`).join("")}</select></div>
        <div><label>Risk</label><select name="id_risk"><option value="">Choose…</option><option>Low</option><option>Medium</option><option>High</option></select></div>
        <div><label>Met in person?</label><select name="id_met"><option value="1">Yes</option><option value="0">No, video or remote</option></select></div></div>
      <div class="row"><div><label>Politically exposed person, or their family or close associate?</label><select name="id_pep"><option>No</option><option>Yes</option></select></div>
        <div><label>Checked on the <a href="https://www.gov.uk/government/publications/the-uk-sanctions-list" target="_blank" rel="noopener">UK Sanctions List</a>?</label><select name="id_sanctions"><option>Not on the list</option><option>Possible match</option><option>Not checked</option></select></div></div>
      <div class="row"><div><label>Proof of address</label><input name="id_address" placeholder="e.g. Council tax bill, March 2026"></div>
        <div><label>Where is the money for fees coming from?</label><input name="id_funds" placeholder="e.g. Client's wages; sponsor (husband) paying"></div></div></div>
    </div>
    <div class="card"><h3>Other side and conflict check</h3>
      <p class="muted" style="margin-top:0">Vellum checks every name against all clients, everyone on other matters and the documents.</p>
      <div class="row"><div><label>Other side (if any)</label><input name="other_side" placeholder="e.g. the husband, the other parent"></div>
        <div><label>Anyone else to check</label><input name="more_names" placeholder="Names, separated by commas"></div></div>
      <div id="conflicts" class="muted">Type the client's name to check.</div>
    </div>
    <p><button>Create matter</button></p></form>`;
  const f = $("#nf");
  $("#spk").append(speakButton(f));
  // ---- start from documents: a whole folder, some files, or files dropped on the box ----
  let intakeFiles = [];
  const pickFiles = (folder) => { const i = document.createElement("input"); i.type = "file"; i.multiple = true; if (folder) i.webkitdirectory = true;
    i.onchange = () => readIntake([...i.files]); i.click(); };
  $("#infolder").onclick = () => pickFiles(true);
  $("#infiles").onclick = () => pickFiles(false);
  const ib = $("#intake");
  ib.ondragover = (e) => { e.preventDefault(); ib.classList.add("over"); };
  ib.ondragleave = () => ib.classList.remove("over");
  ib.ondrop = (e) => { e.preventDefault(); ib.classList.remove("over"); readIntake([...e.dataTransfer.files]); };
  const readIntake = async (files) => {
    files = files.filter((x) => !/(^|\/)\.|thumbs\.db$|desktop\.ini$/i.test(x.webkitRelativePath || x.name));
    if (!files.length) return;
    intakeFiles = files;
    const msg = $("#intakemsg");
    if (!st.area) { pickArea(Object.keys(TYPES.areas)[0]); }
    if (!st.type) { f.hidden = false; }
    msg.innerHTML = `<div class="intake-status"><span class="spin"></span> Reading ${files.length} document${files.length === 1 ? "" : "s"}… this takes about half a minute.</div>`;
    ib.classList.add("busy");
    const fd = new FormData(); files.slice(0, 40).forEach((x) => fd.append("files", x, x.name));
    fd.append("fields", JSON.stringify(formFields(f).filter((x) => !["client_id", "fee_earner", "person_acting", "person_assisting", "funding"].includes(x.name) && !x.name.startsWith("id_"))));
    try {
      const r = await api("/api/intake", { method: "POST", body: fd });
      if (r.area && TYPES.areas[r.area]) { pickArea(r.area); if (r.matter_type) pickType(r.matter_type); else { f.hidden = false; } }
      unpickClient();
      const n = fillForm(f, r.values);
      msg.innerHTML = `<div class="intake-status ok"><b>Filled ${n} box${n === 1 ? "" : "es"} from ${r.read} document${r.read === 1 ? "" : "s"}.</b> Check the highlighted boxes. All ${files.length} file${files.length === 1 ? "" : "s"} will be saved to the matter when you create it.
        ${r.notes ? `<div class="small" style="margin-top:4px;white-space:pre-wrap">${esc(r.notes)}</div>` : ""}${r.skipped.length ? `<div class="small muted">Not read (still saved): ${r.skipped.map(esc).join(", ")}</div>` : ""}</div>`;
      runConflicts();
      f.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) {
      msg.innerHTML = `<div class="intake-status bad">${esc(err.message)} You can still type the details in. The files will be saved to the matter.</div>`;
      if (!f.hidden) f.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    ib.classList.remove("busy");
  };
  const pickArea = (k) => {
    st.area = k; st.type = null;
    document.querySelectorAll("#areas .choice").forEach((b) => b.classList.toggle("on", b.dataset.area === k));
    $("#types").innerHTML = TYPES.areas[k].types.map(([t]) => `<button type="button" class="choice" data-type="${esc(t)}">${esc(t)}</button>`).join("");
    $("#typebox").hidden = false; f.hidden = true;
    document.querySelectorAll("#types .choice").forEach((b) => (b.onclick = () => pickType(b.dataset.type)));
  };
  const pickType = (t) => {
    st.type = t;
    document.querySelectorAll("#types .choice").forEach((b) => b.classList.toggle("on", b.dataset.type === t));
    const forum = (TYPES.areas[st.area].types.find((x) => x[0] === t) || [])[1] || "";
    f.title.value = t; f.forum.value = forum;
    if (st.area === "family") f.funding.value = "Private: hourly rate";
    f.hidden = false; f.title.focus();
    f.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  document.querySelectorAll("#areas .choice").forEach((b) => (b.onclick = () => pickArea(b.dataset.area)));
  // ---- existing clients: typing a name shows anyone already on file, so nobody is added twice ----
  const idLine = (c) => c.id_check ? `ID checked ${ukDate(c.id_check.checked_on)} by ${esc(c.id_check.checked_by)} (${esc(c.id_check.risk)} risk)` : "No ID check on file";
  const pickClient = (c) => {
    st.client = c; f.client_id.value = c.id; $("#newc").hidden = true; $("#csame").innerHTML = "";
    $("#cpicked").hidden = false;
    $("#cpicked").innerHTML = `<div class="okbox"><b>Existing client: ${esc(c.name)}</b>${c.dob ? ` · born ${ukDate(c.dob)}` : ""}${c.phone ? ` · ${esc(c.phone)}` : ""}
      <div class="small">${c.matter_count ? `${c.matter_count} other matter${c.matter_count === 1 ? "" : "s"}: ${c.matters.map((m) => `${esc(m.ref)} ${esc(m.title)}`).join(", ")}. ` : ""}${idLine(c)}.</div>
      <button type="button" class="link" id="cunpick">Not this person</button></div>`;
    $("#cunpick").onclick = unpickClient;
    const fresh = c.id_check && (Date.now() - new Date(c.id_check.checked_on)) / 864e5 < 365;
    $("#idnote").textContent = fresh ? `${c.name}'s ID was checked on ${ukDate(c.id_check.checked_on)} (${c.id_check.risk} risk). Only fill this in if something has changed.` : `${c.id_check ? "The last ID check was over a year ago. " : ""}Needed before work starts. Fill this in if you have seen the client's ID today, or leave it and do it from the matter later.`;
    runConflicts();
  };
  const unpickClient = () => { st.client = null; f.client_id.value = ""; $("#newc").hidden = false; $("#cpicked").hidden = true; $("#cpicked").innerHTML = "";
    $("#idnote").textContent = "Needed before work starts. Fill this in if you have seen the client's ID today, or leave it and do it from the matter later."; runConflicts(); };
  let cst; f.name.addEventListener("input", () => { clearTimeout(cst); cst = setTimeout(async () => {
    const q = f.name.value.trim(), box = $("#csame");
    if (q.length < 3) { box.innerHTML = ""; return; }
    let found = [];
    try { found = await api("/api/clients?q=" + encodeURIComponent(q)); } catch (e) { return; }
    if (f.name.value.trim() !== q) return;
    box.innerHTML = !found.length ? "" : `<div class="notebox"><b>Already a client?</b> ${found.length === 1 ? "This person is on file:" : "These people are on file:"}
      <table class="csame">${found.map((c, i) => `<tr><td><b>${esc(c.name)}</b>${c.dob ? `<div class="muted small">born ${ukDate(c.dob)}</div>` : ""}</td>
        <td class="small">${esc([c.phone, c.email].filter(Boolean).join(" · "))}${c.ho_ref ? `<div class="muted">HO ref ${esc(c.ho_ref)}</div>` : ""}</td>
        <td class="small">${c.matter_count ? c.matters.map((m) => `${esc(m.ref)} ${esc(m.title)}${m.status !== "Open" ? ` <span class="muted">(${esc(m.status.toLowerCase())})</span>` : ""}`).join("<br>") : `<span class="muted">No matters</span>`}</td>
        <td class="small muted">${idLine(c)}</td><td><button type="button" class="secondary" data-usec="${i}">Use this client</button></td></tr>`).join("")}</table>
      <div class="small muted">Not them? Carry on filling in the new client.</div></div>`;
    box.querySelectorAll("[data-usec]").forEach((b) => (b.onclick = () => pickClient(found[+b.dataset.usec])));
  }, 300); });
  const conflictNames = () => {
    const v = Object.fromEntries(new FormData(f));
    const client = v.client_id && st.client ? st.client.name : v.name;
    return [client, v.other_side, ...(v.more_names || "").split(",")].map((x) => (x || "").trim()).filter((x) => x.length > 2);
  };
  let ct; const runConflicts = () => { clearTimeout(ct); ct = setTimeout(async () => {
    const names = conflictNames(); const box = $("#conflicts");
    if (!names.length) { box.innerHTML = "Type the client's name to check."; return; }
    const r = await api("/api/conflicts", { method: "POST", body: { names } });
    const own = f.client_id.value ? r.hits.filter((h) => h.level !== "client") : r.hits;
    box.innerHTML = !own.length ? `<div class="okbox">✓ No conflicts found for ${names.map(esc).join(", ")}.</div>`
      : `<div class="${own.some((h) => h.level === "conflict") ? "warn" : "notebox"}"><b>${own.some((h) => h.level === "conflict") ? "Possible conflict. Check before opening:" : "Found elsewhere in Vellum:"}</b>
         <ul>${own.map((h) => `<li>${esc(h.detail)} <a href="#/matter/${h.matter_id}" target="_blank">open</a></li>`).join("")}</ul></div>`;
  }, 400); };
  ["name", "other_side", "more_names"].forEach((n) => f[n].addEventListener("input", runConflicts));
  // Opened from an enquiry that instructed us: fill in what we already know.
  const fromEnq = JSON.parse(sessionStorage.getItem("fromEnquiry") || "null");
  if (fromEnq) {
    sessionStorage.removeItem("fromEnquiry");
    if (fromEnq.area && TYPES.areas[fromEnq.area]) { pickArea(fromEnq.area); if (fromEnq.matter_type) pickType(fromEnq.matter_type); else f.hidden = false; }
    else { pickArea(Object.keys(TYPES.areas)[0]); f.hidden = false; }
    const ref = { "Recommended by a client": "Recommendation", "Returning client": "Existing client", Website: "Website", Google: "Google", "Social media": "Social media" }[fromEnq.source] || "";
    fillForm(f, { name: fromEnq.name, phone: fromEnq.phone, email: fromEnq.email, language: fromEnq.language, notes: fromEnq.summary, fee_estimate: fromEnq.fee ? String(fromEnq.fee) : "", referrer: ref });
    $("#intakemsg").innerHTML = `<div class="intake-status ok"><b>Filled in from ${fromEnq.id ? esc(fromEnq.name) + "'s enquiry" : "what you told Ask Vellum"}.</b> Check the details, add anything missing, then create the matter.</div>`;
    runConflicts();
  }
  f.onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(f));
    const body = { title: v.title, area: st.area, matter_type: st.type, funding: v.funding, fee_earner: v.fee_earner, forum: v.forum,
      court_ref: v.court_ref, next_date: v.next_date || null, next_date_note: v.next_date_note,
      person_responsible: v.fee_earner, person_acting: v.person_acting || null, person_assisting: v.person_assisting || null,
      referrer: v.referrer || null, fee_estimate: v.fee_estimate ? parseFloat(v.fee_estimate.replace(/[£,]/g, "")) : null,
      other_side: v.other_side, conflict_names: conflictNames() };
    if (v.id_documents && !v.id_risk) return toast("Choose the risk for the ID check, or set ID seen to Not yet", true);
    if (v.client_id) body.client_id = +v.client_id;
    else {
      if (!v.name) return toast("Add the client's name", true);
      body.client = { name: v.name, dob: v.dob || null, nationality: v.nationality, email: v.email, phone: v.phone, language: v.language, ho_ref: v.ho_ref, passport_no: v.passport_no, address: v.address };
    }
    try {
      const r = await api("/api/matters", { method: "POST", body });
      if (v.notes.trim()) await api(`/api/matters/${r.id}`, { method: "PATCH", body: { notes: v.notes } });
      if (v.id_documents) {
        try { await api(`/api/clients/${r.client_id}/id-check`, { method: "POST", body: { matter_id: r.id, documents: v.id_documents, risk: v.id_risk, met_in_person: v.id_met === "1",
          pep: v.id_pep, sanctions: v.id_sanctions, address_doc: v.id_address, funds_source: v.id_funds } });
          if (v.id_pep === "Yes" || v.id_sanctions === "Possible match") toast("Saved as high risk. A senior person must sign off before any work starts.", true);
        } catch (e2) { toast("The matter is open, but the ID check wasn't saved: " + e2.message, true); }
      }
      if (intakeFiles.length) {
        toast(`Matter ${r.ref} opened. Saving ${intakeFiles.length} document(s)…`);
        for (let i = 0; i < intakeFiles.length; i += 15) {
          const fd = new FormData(); intakeFiles.slice(i, i + 15).forEach((x) => fd.append("files", x, x.name));
          try { await api(`/api/matters/${r.id}/documents`, { method: "POST", body: fd }); } catch (e2) { toast(e2.message, true); }
        }
      }
      if (fromEnq && fromEnq.id) await api("/api/enquiries/" + fromEnq.id, { method: "PATCH", body: { status: "Instructed", matter_id: r.id } }).catch(() => {});
      toast(`Matter ${r.ref} opened${r.todos_added ? `, with ${r.todos_added} to-dos from the usual list` : ""}`); location.hash = "#/matter/" + r.id;
    } catch (err) { toast(err.message, true); }
  };
}

// ---------- matter ----------
const TABS = [["overview", "File"], ["work", "Tasks and time"], ["accounts", "Money"], ["bundles", "Bundles"], ["ai", "AI help"], ["activity", "History"]];

async function viewMatter(id, tab) {
  let m;
  try { m = await api("/api/matters/" + id); } catch (e) {
    if (/restricted/i.test(e.message)) { app.innerHTML = `<div class="crumb"><a href="#/matters">Matters</a></div><div class="card restricted-card"><div class="lockic">${LOCK_SVG}</div><h2>This matter is restricted</h2><p class="muted">${esc(e.message)}</p></div>`; return; }
    throw e;
  }
  app.innerHTML = `<div class="crumb"><a href="#/matters">Matters</a> › ${esc(m.ref)}</div>
  <div class="mhead"><div class="grow"><h1>${esc(m.client.name)} <span style="color:var(--faint);font-weight:400">·</span> ${esc(m.title)}</h1>
    <div class="meta">${areaPill(m.area)}${m.matter_type && m.matter_type !== m.title ? `<span>${esc(m.matter_type)}</span>` : ""}<span>${esc(m.ref)}</span>${m.forum ? `<span>${esc(m.forum)}${m.court_ref ? " · " + esc(m.court_ref) : ""}</span>` : ""}
      <span>${esc(m.fee_earner || "")}</span><span class="pill ${m.status === "Open" ? "good" : ""}">${esc(m.status)}</span>
      ${m.access && m.access.restricted ? `<button class="pill lockpill" id="lockpill" title="Only ${esc(m.access.people.map((p) => p.name).join(", "))} can see this matter">${LOCK_SVG} Restricted</button>` : ""}
      ${m.owed > 0 ? `<span class="owed">${money(m.owed)} owed</span>` : ""}</div></div>
    <div class="mh-actions"><button class="secondary" id="dictate" title="Speak a file note: Vellum types it up for you to check">Dictate</button><button class="secondary" id="timer">${timerLabel(id)}</button><button id="askclaude">Ask Vellum</button><button class="icon" id="mmore" title="More"><svg viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="5" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="12" cy="19" r="1.8"/></svg></button></div></div>
  ${m.status === "Closed" ? `<div class="notebox" style="margin:0 0 14px">This file was closed on ${ukDate(m.closed_at)}${m.closed_by ? " by " + esc(m.closed_by) : ""}. Keep it until <b>${ukDate(m.destroy_after)}</b>${m.destroyed_at ? `. Documents destroyed on ${ukDate(m.destroyed_at)}.` : ", then it can be destroyed from Risk and compliance."}</div>` : ""}
  <div class="tabs">${TABS.map(([k, l]) => `<a href="#/matter/${id}/${k}" class="${k === tab ? "on" : ""}">${l}${k === "overview" && m.documents.length + m.notes.length ? ` (${m.documents.length + m.notes.length})` : ""}</a>`).join("")}</div>
  <div id="tab"></div>`;
  $("#timer").onclick = () => toggleTimer(m);
  $("#dictate").onclick = () => startMeeting(m, "note");
  MREF[m.id] = m.ref;
  $("#askclaude").onclick = async (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect();
    const firm = (await api("/api/claude-jobs").catch(() => [])).filter((j) => j.matter);
    showMenu(r.right - 280, r.bottom + 6, ["Ask Vellum to…", ...CLAUDE_JOBS.filter((j) => j[3]).map(([k, t]) => ({ label: t.replace("a matter", "this matter"), fn: () => askAssistant(m.id, jobText(k)) })),
      ...(firm.length ? ["-", "Our own jobs", ...firm.map((j) => ({ label: j.title, fn: () => askAssistant(m.id, j.text) }))] : []), "-",
      { label: "Ask something else…", fn: () => askAssistant(m.id, "") }]); };
  $("#mmore").onclick = (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); showMenu(r.right - 230, r.bottom + 6, [
    { label: "Print cover sheet", fn: () => (location.hash = "#/cover/" + id) },
    { label: m.following ? "Stop following this matter" : "Follow this matter (alerts on Today)", fn: async () => { const r = await api(`/api/matters/${m.id}/follow`, { method: "POST", body: { on: !m.following } }); m.following = r.following; toast(r.following ? "Following. What others do on this matter shows in your alerts." : "Stopped following"); } },
    { label: m.access && m.access.restricted ? "Who can see this matter…" : "Restrict who can see this matter…", fn: () => accessModal(m) },
    { label: "Download the whole file (zip)", fn: () => { location.href = `/api/matters/${id}/export.zip`; toast("Downloading every document and the matter details"); } },
    { label: "What's missing from the file?", fn: () => askAssistant(m.id, MISSING_PROMPT) },
    "-",
    m.status === "Closed" ? { label: "Reopen file", fn: async () => { if (!await askConfirm("Reopen this file?")) return; await api(`/api/matters/${m.id}/reopen`, { method: "POST" }); toast("File reopened"); route(); } }
      : { label: "Close file…", fn: () => closeFile(m) }]); };
  const lp = $("#lockpill"); if (lp) lp.onclick = () => accessModal(m);
  const el = $("#tab");
  (({ overview: tabOverview, documents: tabDocs, work: tabWork, accounts: tabAccounts, bundles: tabBundles, ai: tabAI, activity: tabActivity })[tab] || tabOverview)(el, m);
}

window.delNote = async (id) => { if (await askConfirm("Delete this note?")) { await api("/api/notes/" + id, { method: "DELETE" }); route(); } };

function dropZone(zone, onFiles) {
  const inp = document.createElement("input"); inp.type = "file"; inp.multiple = true; inp.hidden = true; zone.after(inp);
  zone.onclick = () => inp.click();
  inp.onchange = () => onFiles(inp.files);
  zone.ondragover = (e) => { e.preventDefault(); zone.classList.add("over"); };
  zone.ondragleave = () => zone.classList.remove("over");
  zone.ondrop = (e) => { e.preventDefault(); zone.classList.remove("over"); onFiles(e.dataTransfer.files); };
}

async function uploadFiles(mid, files, folder = "") {
  if (!files.length) return;
  const fd = new FormData(); [...files].forEach((f) => fd.append("files", f)); if (folder) fd.append("folder", folder);
  toast(`Uploading ${files.length} file${files.length === 1 ? "" : "s"}…`);
  try { const r = await api(`/api/matters/${mid}/documents`, { method: "POST", body: fd });
    const s = r.filter((d) => d.sensitive).length;
    toast(`Saved ${r.length} file${r.length === 1 ? "" : "s"}, encrypted.` + (s ? ` ${s} marked confidential (ID or financial).` : ""));
    route(); } catch (e) { toast(e.message, true); }
}

// ---------- search this computer (needs the small Vellum helper on the PC) ----------
const FINDER = "http://localhost:8766";
async function finderFetch(path) {
  const r = await fetch(FINDER + path, { cache: "no-store", targetAddressSpace: "loopback" });
  if (!r.ok) { let msg = "The computer search didn't answer."; try { msg = (await r.json()).error || msg; } catch {} throw new Error(msg); }
  return r;
}
// ---- desktop app: the Vellum app for Windows searches this computer itself; in a browser, the small helper does ----
const DESK = window.vellumDesktop;

// Time on a matter, measured in the background: a matter's page counts while it's in front and the person has used
// the mouse or keyboard in the last 5 minutes. The Windows app adds time a matter's document is open in Word.
// It only feeds the suggestions on Today and My time: nothing is recorded until the person saves it.
const FOCUS = { mid: 0, secs: 0, input: Date.now() };
["pointermove", "keydown", "wheel", "pointerdown", "touchstart"].forEach((ev) => addEventListener(ev, () => (FOCUS.input = Date.now()), { passive: true, capture: true }));
const focusSend = (body) => { if (ME) fetch("/api/activity", { method: "POST", headers: { "Content-Type": "application/json", "X-Background": "1" }, body: JSON.stringify(body) }).catch(() => {}); };
function focusFlush() { if (FOCUS.mid && FOCUS.secs >= 5) focusSend({ matter_id: FOCUS.mid, seconds: FOCUS.secs, source: "screen" }); FOCUS.secs = 0; }
setInterval(() => {
  const mid = +((location.hash.match(/^#\/matter\/(\d+)/) || [])[1] || 0);
  if (mid !== FOCUS.mid) { focusFlush(); FOCUS.mid = mid; }
  if (mid && document.visibilityState === "visible" && document.hasFocus() && Date.now() - FOCUS.input < 5 * 60e3) FOCUS.secs += 5;
  if (FOCUS.secs >= 60) focusFlush();
}, 5000);
addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") focusFlush(); });
if (DESK && DESK.onWork) DESK.onWork((w) => focusSend({ doc_id: w.doc_id, seconds: w.seconds, source: "word" }));
const deskErr = (e) => new Error(String(e?.message || e).replace(/^Error invoking remote method '[^']+': (Error: )?/, ""));
const PC = DESK ? {
  search: (plan) => DESK.search(plan).catch((e) => { throw deskErr(e); }),
  open: (f) => DESK.open(f.path).catch((e) => { throw deskErr(e); }),
  reveal: (f) => DESK.reveal(f.path).catch((e) => { throw deskErr(e); }),
  file: async (f) => { try { const r = await DESK.readFile(f.path); return new File([r.data], r.name); } catch (e) { throw deskErr(e); } },
} : {
  search: async (plan) => (await finderFetch("/search?plan=" + encodeURIComponent(JSON.stringify(plan)))).json(),
  open: (f) => finderFetch("/open?path=" + encodeURIComponent(f.path)),
  reveal: (f) => finderFetch("/reveal?path=" + encodeURIComponent(f.path)),
  file: async (f) => new File([await (await finderFetch("/file?path=" + encodeURIComponent(f.path))).blob()], f.name),
};
// ---- end desktop app ----
const kb = (n) => n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
async function searchComputer(q, mid) {
  if (!q) {
    openModal("Find a file on this computer", `<form id="pcf"><label>What are you looking for?</label><input name="q" required placeholder="e.g. Ahmed bank statements, Smith passport, Patel cover letter 2020"><p class="right"><button>Search this computer</button></p></form>`);
    $("#pcf").onsubmit = (e) => { e.preventDefault(); searchComputer(e.target.q.value.trim(), mid); };
    return;
  }
  openModal("On this computer", `<p class="muted" id="pcsq">Looking for “${esc(q)}” on this computer…</p><div id="pcres"></div>`, { wide: true });
  let plan, res;
  try { plan = await api(`/api/finder/plan?q=${encodeURIComponent(q)}${mid ? "&matter_id=" + mid : ""}`); } catch (e) { $("#pcsq").textContent = e.message; return; }
  try { res = await PC.search(plan); }
  catch (e) {
    if (DESK) { $("#pcsq").textContent = "Couldn't search this computer: " + e.message; return; }
    $("#pcsq").innerHTML = `<b>Computer search isn't set up on this PC yet.</b>`;
    $("#pcres").innerHTML = `<p>It needs Vellum's small search helper on this computer. Set it up once (no administrator needed):</p>
      <p><a class="btn secondary" href="/finder/install-computer-search.cmd">Download the set-up</a></p>
      <p class="muted small">Then double-click the downloaded file. If Windows says it protected your PC, press <b>More info › Run anyway</b>. If your browser asks to let Vellum look at devices on this computer, press <b>Allow</b>. Then search again.</p>
      <p class="muted small">Already set up? Restart the computer, or check the browser hasn't blocked Vellum from this computer (the padlock by the address › Site settings).</p>`;
    return;
  }
  const add = plan.add_to;
  $("#pcsq").innerHTML = res.results.length
    ? `${res.results.length} file${res.results.length === 1 ? "" : "s"} for <b>${esc(plan.label)}</b>, best match first <span class="muted small">(${res.took}s${res.notes.length ? "; " + esc(res.notes.join("; ")) : ""})</span>`
    : `Nothing found for <b>${esc(plan.label)}</b> on this computer. <span class="muted small">${esc(res.notes.join("; "))}</span>`;
  $("#pcres").innerHTML = res.results.length ? `<table class="pctable"><tbody>${res.results.map((f, i) => `<tr>
      <td><b>${esc(f.name)}</b><div class="muted small pcpath" title="${esc(f.folder)}">${esc(f.folder)}</div></td>
      <td class="muted small nowrap">${f.modified ? ukDate(f.modified) : ""}<br>${kb(f.size)}</td>
      <td class="right nowrap"><button class="secondary small" data-pco="${i}">Open</button> <button class="link small" data-pcr="${i}">Show in folder</button>
      ${add ? `<br><button class="link small" data-pca="${i}">Add to ${esc(add.ref)}</button>` : ""}</td></tr>`).join("")}</tbody></table>
      ${add ? "" : `<p class="muted small">To add a file to a matter, search from that matter (+ New › Find a file on this computer).</p>`}
      ${plan.roots.length ? "" : `<p class="muted small">Shared drives aren't searched unless they're listed in Settings › Technical set-up › Computer search.</p>`}` : "";
  const go = (sel, fn) => $("#pcres").querySelectorAll(`[${sel}]`).forEach((b) => (b.onclick = () => fn(res.results[+b.getAttribute(sel)], b)));
  go("data-pco", async (f) => { try { await PC.open(f); } catch (e) { toast(e.message, true); } });
  go("data-pcr", async (f) => { try { await PC.reveal(f); } catch (e) { toast(e.message, true); } });
  go("data-pca", async (f, b) => {
    b.disabled = true; b.textContent = "Adding…";
    try {
      const fd = new FormData(); fd.append("files", await PC.file(f));
      await api(`/api/matters/${add.id}/documents`, { method: "POST", body: fd });
      b.textContent = `Added to ${add.ref}`; toast(`Added ${f.name} to ${add.ref}. The copy on this computer is unchanged.`);
    } catch (e) { b.disabled = false; b.textContent = `Add to ${add.ref}`; toast(e.message, true); }
  });
}

const FOLDER_ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>`;
const AUDIO_RE = /\.(mp3|m4a|ogg|oga|opus|wav|aac|amr|wma|flac|3gp|webm|mp4)$/i;
function voicePill(d) {
  if (!AUDIO_RE.test(d.filename) && !(d.mime || "").startsWith("audio/")) return "";
  const s = d.ocr_status || "";
  if (s === "done") return "";
  if (s.startsWith("failed")) return ` <span class="pill" title="${esc(s)}">Couldn't type this out</span>`;
  return ` <span class="pill">${s === "transcribing" ? "Typing it out…" : "Waiting to be typed out"}</span>`;
}
window.docAction = async (sel, mid, did, sens) => {
  const a = sel.value; sel.value = "";
  if (!a) return;
  if ((a === "open" || a === "download") && sens && !await askConfirm("This is a confidential document. Opening it will be recorded in the activity log. Continue?", { ok: "Open" })) return;
  if (a === "open") return window.open(`/api/documents/${did}/file`, "_blank", "noopener");
  if (a === "download") return (location.href = `/api/documents/${did}/file?download=1`);
  if (a === "sens") return toggleSens(did, sens ? 0 : 1);
  if (a === "delete") return delDoc(did);
  if (a === "comply") return askAssistant(mid, COMPLY_PROMPT(did, sel.closest("tr")?.querySelector("a")?.textContent || $("h1")?.textContent || "this document"));
  if (a.startsWith("move:")) return api("/api/documents/" + did, { method: "PATCH", body: { category: a.slice(5) } }).then(() => { toast("Moved to " + a.slice(5)); route(); });
  sessionStorage.setItem("aiPreset", JSON.stringify({ did, task: a, autorun: true })); location.hash = `#/matter/${mid}/ai`;
};
// ---------- small building blocks: modal and right-click menu ----------
function openModal(title, html, { wide = false } = {}) {
  closeModal();
  const back = document.createElement("div");
  back.className = "modal-back";
  back.innerHTML = `<div class="modal ${wide ? "wide" : ""}" role="dialog" aria-label="${esc(title)}"><div class="modal-head"><h3>${esc(title)}</h3><button class="x" aria-label="Close">×</button></div><div class="modal-body">${html}</div></div>`;
  document.body.append(back);
  back.onclick = (e) => { if (e.target === back) closeModal(); };
  back.querySelector(".x").onclick = closeModal;
  document.addEventListener("keydown", modalEsc);
  return back.querySelector(".modal-body");
}
function modalEsc(e) { if (e.key === "Escape") closeModal(); }

// Vellum's own yes/no and short-answer boxes, in place of the browser's grey pop-ups. They sit on top of any open
// window without closing it, and resolve to true/false, or to the text typed (null if cancelled).
function smallBox(html, { danger = false, ok = "OK", no = "Cancel", input = null } = {}) {
  return new Promise((resolve) => {
    const back = document.createElement("div");
    back.className = "ask-back";
    back.innerHTML = `<form class="modal small-box" role="dialog" aria-modal="true"><div class="modal-body">${html}
      ${input ? `<input name="v" autocomplete="off" value="${esc(input.value || "")}" ${input.type ? `type="${esc(input.type)}"` : ""}>` : ""}
      <div class="modal-foot"><button type="button" class="secondary" data-no>${esc(no || "Cancel")}</button><button ${danger ? 'class="danger"' : ""}>${esc(ok)}</button></div></div></form>`;
    document.body.append(back);
    const f = back.querySelector("form"), field = f.querySelector("input");
    const done = (v) => { document.removeEventListener("keydown", key, true); back.remove(); resolve(v); };
    const key = (e) => { if (e.key === "Escape") { e.stopPropagation(); e.preventDefault(); done(input ? null : false); } };
    document.addEventListener("keydown", key, true);
    f.onsubmit = (e) => { e.preventDefault(); done(input ? field.value : true); };
    f.querySelector("[data-no]").onclick = () => done(input ? null : false);
    back.onclick = (e) => { if (e.target === back) done(input ? null : false); };
    (field || f.querySelector("button:not([data-no])")).focus();
    if (field) field.select();
  });
}
const askConfirm = (msg, opts = {}) => {
  // the button says what will happen ("Delete", "Remove"), as a careful desktop app would
  let verb = ((msg.match(/\b(delete|remove|discard|close|send|issue|approve|reject|restore|reopen|stop|turn off|throw)\b/i) || [])[1] || "").toLowerCase();
  if (verb === "throw") verb = "throw away";
  const danger = /delete|remove|throw|discard|for good/i.test(msg);
  return smallBox(`<p class="sb-msg">${esc(msg)}</p>`, { ok: opts.ok || (verb ? verb[0].toUpperCase() + verb.slice(1) : "OK"), no: opts.no, danger });
};
const askText = (label, value = "", opts = {}) => smallBox(`<label class="sb-msg">${esc(label)}</label>`, { ok: opts.ok || "Save", danger: !!opts.danger, input: { value, type: opts.type } });
function closeModal() { document.querySelectorAll(".modal-back").forEach((m) => m.remove()); document.removeEventListener("keydown", modalEsc); }

function showMenu(x, y, items) {
  hideMenu();
  const m = document.createElement("div");
  m.className = "ctxmenu";
  m.innerHTML = items.map((it, i) => it === "-" ? `<hr>` : typeof it === "string" ? `<div class="hdr">${esc(it)}</div>` :
    `<button data-i="${i}" ${it.danger ? 'class="danger"' : ""}>${esc(it.label)}</button>`).join("");
  document.body.append(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 8) + "px";
  m.style.top = Math.max(8, Math.min(y, innerHeight - r.height - 8)) + "px";
  m.querySelectorAll("button").forEach((b) => (b.onclick = () => { hideMenu(); items[+b.dataset.i].fn(); }));
  setTimeout(() => document.addEventListener("click", hideMenu, { once: true }), 0);
}
function hideMenu() { document.querySelectorAll(".ctxmenu").forEach((m) => m.remove()); }

async function downloadPost(url, body, filename) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail; } catch {} throw new Error(m); }
  const blob = await r.blob();
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

// ---------- case summary at the top of the matter ----------
const KIND_LABEL = { deadline: "Deadline", expiry: "Expires", hearing: "Hearing", milestone: "Milestone", missed: "Missed" };
const PROSPECT = { strong: "good", arguable: "wait", weak: "bad", unclear: "" };
// AI text with its [CHECK: ...] markers shown as small tags rather than raw brackets
const ctext = (t) => esc(t || "").replace(/\[(CHECK|authority needed)(?::\s*([^\]]+))?\]/g, (_, k, x) => `<span class="chk">${k === "CHECK" ? "Check" : "Authority needed"}${x ? ": " + x : ""}</span>`);
const fuzzyDate = (t) => /^\d{4}-\d{2}-\d{2}$/.test(t || "") ? ukDate(t) : /^\d{4}-\d{2}$/.test(t || "") ? new Date(t + "-01T12:00").toLocaleDateString("en-GB", { month: "short", year: "numeric" }) : esc(t || "");
function caseSummaryHtml(m) {
  const v = m.case_summary || {}, s = v.summary, d = s && s.data;
  const busy = s && (s.status === "working" || (s.now && s.now.status === "working"));
  const failed = s && (s.status === "failed" || (s.now && s.now.status === "failed")) ? (s.now ? s.now.error : s.error) : "";
  const hist = m.area === "immigration" ? "Immigration history" : "History";
  if (!d) {
    if (v.ask_takeover) return `<section class="csum csum-empty" id="csum"><div class="csum-q"><b>New client.</b> Have you taken this file over from another firm or adviser?
      <div class="csum-qb"><button class="small" data-takeover="1">Yes, taken over</button><button class="small secondary" data-takeover="0">No, new instructions</button></div></div>
      <p class="muted small" style="margin:8px 0 0">Either way, add the documents and Vellum reads them all: a case summary, the ${hist.toLowerCase()}, every key date and the options appear here.</p></section>`;
    if (busy) return csLiveHtml(v);
    if (failed) return `<section class="csum csum-empty" id="csum"><p class="small" style="margin:0"><b>The case summary couldn't be written.</b> ${esc(failed)} <button class="link" id="csgo">Try again</button></p></section>`;
    if (!v.docs || m.status !== "Open") return m.taken_over === 1 ? `<section class="csum csum-empty" id="csum"><p class="small" style="margin:0"><b>Taken over from another firm.</b> Drag the whole old file into the documents on the right. Vellum reads all of it and writes the case summary, key dates, options and what's missing.</p></section>` : "";
    return `<section class="csum csum-empty" id="csum"><p class="small" style="margin:0">${v.ai ? `<button class="small" id="csgo">Write a case summary</button> <span class="muted">Vellum reads all ${v.docs} documents: a summary, the ${hist.toLowerCase()}, key dates, the options and what's missing.</span>` : `<span class="muted">Case summaries need AI, which is switched off on this server.</span>`}</p></section>`;
  }
  const today0 = today();
  const dates = d.key_dates.filter((k) => k.date || k.kind === "missed").sort((a, b) => (a.date || "").localeCompare(b.date || ""));
  const soon = dates.filter((k) => k.kind === "missed" || (k.date >= today0 && k.kind !== "milestone"));
  const dateRow = (k) => { const days = k.date ? Math.round((new Date(k.date) - new Date(today0)) / 864e5) : null;
    const cls = k.kind === "missed" ? "bad" : days !== null && days <= 14 && days >= 0 ? "warn" : "";
    return `<li class="${cls ? "csd-" + cls : ""}"><span class="csd-date">${k.date ? ukDate(k.date) : "Date unclear"}</span><span class="csd-what"><span class="pill ${cls === "warn" ? "wait" : cls}">${KIND_LABEL[k.kind] || ""}</span> ${esc(k.what)}${days !== null && days >= 0 && k.kind !== "milestone" ? ` <span class="muted small">${days === 0 ? "today" : days === 1 ? "tomorrow" : "in " + days + " days"}</span>` : ""}
      <span class="muted small csd-how">${esc(k.how_worked_out)}${k.source ? " · " + esc(k.source) : ""}</span></span></li>`; };
  const rec = d.options.find((o) => o.title === d.recommended.option);
  const checked = s.checked_by ? `checked by ${esc(s.checked_by)} on ${ukDate(s.checked_at.slice(0, 10))}` : `<b class="warntext">not checked yet</b>`;
  return `<section class="csum" id="csum">
    <header class="csum-head"><div class="grow"><h2>Case summary</h2>
      <div class="muted small">Written by AI from ${s.docs_count} document${s.docs_count === 1 ? "" : "s"} on ${ukDate(s.finished_at.slice(0, 10))} · ${checked}${s.cost_gbp ? ` · £${s.cost_gbp.toFixed(2)}` : ""}</div></div>
      <div class="csum-actions">${busy && s.now && s.now.queued ? `<span class="muted small" title="Automatic updates wait in the AI's half-price queue, usually under an hour">Update queued</span> <button class="small secondary" id="csgo">Update now</button>`
        : busy ? `<span class="muted small"><span class="spin"></span> Updating: ${esc(csStage(v).toLowerCase())}…</span>` : s.new_docs ? `<button class="small" id="csgo">Update: ${s.new_docs} new document${s.new_docs === 1 ? "" : "s"}</button>` : ""}
        ${!s.checked_by ? `<button class="small secondary" id="cscheck">I've checked it</button>` : ""}<button class="icon" id="csmore" title="More"><svg viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="5" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="12" cy="19" r="1.8"/></svg></button></div></header>
    ${failed && !busy ? `<p class="small bad-text">The last update failed: ${esc(failed)}</p>` : ""}
    <p class="csum-route">${esc(d.route)}</p>
    ${d.type_check && d.type_check.fits === "no" ? `<div class="csum-mismatch"><b>Check the matter type.</b> This matter is set up as ${esc(m.matter_type || m.title)}, but ${esc(d.type_check.note)} <button class="link small" id="cstype">Change the matter type</button></div>` : ""}
    ${csPoints(d)}
    <div class="csum-grid">
      <div><h4>Key dates</h4>${soon.length ? `<ul class="csd">${soon.slice(0, 5).map(dateRow).join("")}</ul>` : `<p class="muted small">No deadlines found.</p>`}
        ${soon.length > 5 ? `<p class="muted small">${soon.length - 5} more in the full summary.</p>` : ""}</div>
      <div><h4>Best option on the file</h4><p class="small"><b>${esc(d.recommended.option)}</b>${rec ? ` <span class="pill ${PROSPECT[rec.prospects]}">${esc(rec.prospects)}</span>` : ""}<br>${ctext(d.recommended.why)}</p>
        <h4>Rules applied</h4><p class="small${d.rule_changes ? " csum-rules" : ""}">${d.advice_date && d.advice_date > today0 ? `For an application made on <b>${ukDate(d.advice_date)}</b>.` : "For an application made now."}${d.rule_changes ? " " + ctext(d.rule_changes) : ""}
          <button class="link small" id="csapply">${m.apply_on ? "Change the application date" : "Applying later?"}</button></p></div>
    </div>
    ${d.missing.length ? `<p class="small csum-missline"><b>Missing for a full review:</b> ${esc(d.missing.slice(0, 3).map((x) => x.item).join("; "))}${d.missing.length > 3 ? ` and ${d.missing.length - 3} more` : ""}.
      ${d.missing.some((x) => x.ask === "client") ? `<button class="link small" data-askmiss="client">Email the client for these</button>` : ""}${d.missing.some((x) => x.ask === "previous representatives") ? ` <button class="link small" data-askmiss="previous representatives">Ask the previous firm for the file</button>` : ""}</p>` : ""}
    <details class="csum-more"><summary>Full summary: position, route, ${esc(hist.toLowerCase())}, ${d.options.length} option${d.options.length === 1 ? "" : "s"}${d.worth_checking.length ? ", points worth checking" : ""}, ${d.missing.length} thing${d.missing.length === 1 ? "" : "s"} missing</summary>
      ${d.points && d.summary ? `<p class="small">${ctext(d.summary)}</p>` : ""}
      <h4>Position today</h4><p class="small">${ctext(d.current_status)}</p>
      ${d.route_detail ? `<h4>Route</h4><p class="small"><b>${esc(d.route_detail.route)}.</b> ${esc(d.route_detail.stage)}</p>${d.route_detail.requirements.length ? `<ul class="small csreq">${d.route_detail.requirements.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : ""}<p class="muted small">From: ${esc(d.route_detail.basis)}</p>` : ""}
      ${dates.length > soon.length || soon.length > 5 ? `<h4>All dates</h4><ul class="csd">${dates.map(dateRow).join("")}</ul>` : ""}
      <h4>${hist}</h4>${d.history.length ? `<table class="cstable"><tbody>${d.history.map((h) => `<tr><td class="nowrap">${fuzzyDate(h.date)}</td><td>${ctext(h.event)}</td><td class="muted small">${esc(h.source)}</td></tr>`).join("")}</tbody></table>` : `<p class="muted small">Nothing found.</p>`}
      <h4>Options</h4>${d.options.map((o) => `<div class="csopt${o.title === d.recommended.option ? " best" : ""}"><div class="csopt-h"><b>${esc(o.title)}</b> <span class="pill ${PROSPECT[o.prospects]}">${esc(o.prospects)}</span>${o.title === d.recommended.option ? ` <span class="pill good">Best on the file</span>` : ""}${o.deadline ? ` <span class="muted small">By ${esc(o.deadline)}</span>` : ""}</div>
        <p class="small">${ctext(o.what_it_involves)}</p><p class="small"><span class="muted">Requirements:</span> ${ctext(o.requirements)}</p><p class="small"><span class="muted">Risks:</span> ${ctext(o.risks)}</p></div>`).join("")}
      ${d.worth_checking.length ? `<h4>Worth checking</h4><ul class="small">${d.worth_checking.map((w) => `<li><b>${esc(w.point)}</b> ${ctext(w.why)}${w.source ? ` <span class="muted">(${esc(w.source)})</span>` : ""}</li>`).join("")}</ul>` : ""}
      ${d.missing.length ? `<h4>Missing for a full review</h4><ul class="small csmiss">${d.missing.map((x) => `<li>${esc(x.item)} <span class="muted">· ask ${esc(x.ask)}</span><div class="muted">${esc(x.why)}</div></li>`).join("")}</ul>` : ""}
      <p class="small"><span class="muted">Is this the whole file?</span> ${esc(d.file_complete)}. ${esc(d.file_complete_note)}</p>
      ${(d.not_fully_read || []).length ? `<p class="muted small">Some long documents were only partly read: ${esc(d.not_fully_read.join(", "))}.</p>` : ""}
      <p class="muted small">A draft for the solicitor: check it before relying on it. Key dates are already on the to-do list.</p>
    </details></section>`;
}
// the main points as short bullets; summaries written before the bullets have a paragraph instead
function csPoints(d) {
  return (d.points || []).length ? `<ul class="csum-points">${d.points.map((x) => `<li>${ctext(x)}</li>`).join("")}</ul>`
    : d.summary ? `<p class="csum-text">${ctext(d.summary)}</p>` : "";
}
// the summary while it is being written: what Vellum is doing, and each part as soon as it is finished
function csStage(v) {
  const L = v.live || {}, n = v.docs;
  return L.stage === "searching" ? "Checking GOV.UK for rule changes before the application date"
    : L.stage === "writing" ? "Writing the case summary" : `Reading ${n} document${n === 1 ? "" : "s"}`;
}
function csLiveHtml(v) {
  const L = v.live || {}, d = L.data || {}, secs = L.seconds || 0;
  const took = secs < 60 ? `${secs} seconds` : `${Math.floor(secs / 60)} min ${secs % 60 ? (secs % 60) + " s" : ""}`.trim();
  const dates = (d.key_dates || []).filter((k) => k.date).sort((a, b) => a.date.localeCompare(b.date));
  const parts = [
    d.route ? `<p class="csum-route">${esc(d.route)}</p>` : "",
    csPoints(d),
    dates.length ? `<h4>Key dates so far</h4><ul class="csd">${dates.map((k) => `<li><span class="csd-date">${ukDate(k.date)}</span><span class="csd-what"><span class="pill">${KIND_LABEL[k.kind] || ""}</span> ${esc(k.what)}</span></li>`).join("")}</ul>` : "",
    (d.options || []).length ? `<h4>Options so far</h4><ul class="small">${d.options.map((o) => `<li>${esc(o.title)} <span class="pill ${PROSPECT[o.prospects] || ""}">${esc(o.prospects || "")}</span></li>`).join("")}</ul>` : ""].join("");
  return `<section class="csum${parts ? "" : " csum-empty"}" id="csum"><div class="csum-busy"><span class="spin"></span> ${esc(csStage(v))}${secs >= 5 ? ` <span class="muted small">(${took})</span>` : ""}. ${parts ? "The rest appears as it is written." : "Each part appears here as soon as it is written: carry on working."}</div>${parts}</section>`;
}
function wireCaseSummary(el, m) {
  const v = m.case_summary || {}, s = v.summary;
  el.querySelectorAll("[data-takeover]").forEach((b) => (b.onclick = async () => {
    const yes = b.dataset.takeover === "1";
    const r = await api(`/api/matters/${m.id}/taken-over`, { method: "POST", body: { yes } });
    toast(yes ? (r.started ? "Noted. Vellum will read the file in a moment." : "Noted. Add the whole old file and Vellum will read it.") : "Noted.");
    route(); }));
  const go = el.querySelector("#csgo");
  if (go) go.onclick = async () => { go.disabled = true;
    try { await api(`/api/matters/${m.id}/case-summary`, { method: "POST" }); toast("Reading the file. Each part of the summary appears here as it is written."); route(); }
    catch (e) { toast(e.message, true); go.disabled = false; } };
  const ty = el.querySelector("#cstype"); if (ty) ty.onclick = () => editMatter(m);
  const ap = el.querySelector("#csapply");
  if (ap) ap.onclick = () => {
    const b = openModal("When will the application go in?", `<form class="form" id="apf"><p class="muted" style="margin-top:0">If the client won't apply straight away, give the date. The case summary then applies the rules that will be in force on that date, including any changes coming in before then.</p>
      <label>Application planned for</label><input type="date" name="apply_on" value="${esc(m.apply_on || "")}" min="${today()}">
      <div class="modal-foot">${m.apply_on ? `<button type="button" class="secondary" id="apnow">They're applying now</button>` : ""}<button>Save and update the summary</button></div></form>`);
    const save = async (val) => { await api(`/api/matters/${m.id}`, { method: "PATCH", body: { apply_on: val } }); closeModal();
      try { await api(`/api/matters/${m.id}/case-summary`, { method: "POST" }); toast("Saved. Updating the summary for that date."); } catch (e) { toast(e.message, true); } route(); };
    b.querySelector("#apf").onsubmit = (e) => { e.preventDefault(); const v = new FormData(e.target).get("apply_on"); if (!v) return toast("Pick a date", true); save(v); };
    const now = b.querySelector("#apnow"); if (now) now.onclick = () => save("");
  };
  const ck = el.querySelector("#cscheck");
  if (ck) ck.onclick = async () => { await api(`/api/case-summaries/${s.id}/checked`, { method: "POST" }); toast("Marked as checked by you"); route(); };
  const more = el.querySelector("#csmore");
  if (more) more.onclick = (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); showMenu(r.right - 250, r.bottom + 6, [
    { label: "Save it to the file (Word)", fn: async () => { const x = await api(`/api/case-summaries/${s.id}/save`, { method: "POST" }); toast(`Saved to Drafts as ${x.filename}`); route(); } },
    { label: "Email the client the options", fn: () => askAssistant(m.id, OPTIONS_PROMPT(0, "")) },
    { label: "Write it again from the whole file", fn: async () => { try { await api(`/api/matters/${m.id}/case-summary`, { method: "POST" }); toast("Reading the file again"); route(); } catch (err) { toast(err.message, true); } } }]); };
  el.querySelectorAll("[data-askmiss]").forEach((b) => (b.onclick = () => {
    const who = b.dataset.askmiss;
    askForMissing(m, s.data.missing.filter((x) => x.ask === who).map((x) => x.item), { who, why: "So that we can review your case fully" }); }));
  if (s && (s.status === "working" || (s.now && s.now.status === "working")) || (!s && v.docs && v.automatic && !v.ask_takeover)) pollSummary(m);
}
let SUMTIMER = null;
function pollSummary(m) {
  clearTimeout(SUMTIMER);
  SUMTIMER = setTimeout(async () => {
    if (!location.hash.startsWith(`#/matter/${m.id}`) || !document.getElementById("csum") && !document.querySelector(".lp")) return;
    const v = await api(`/api/matters/${m.id}/case-summary`).catch(() => null);
    if (!v) return pollSummary(m);
    const was = JSON.stringify(m.case_summary && m.case_summary.summary && [m.case_summary.summary.id, m.case_summary.summary.status, (m.case_summary.summary.now || {}).status]);
    const now = JSON.stringify(v.summary && [v.summary.id, v.summary.status, (v.summary.now || {}).status]);
    if (was !== now) return route();
    // still being written: redraw only the summary box with what is finished so far
    m.case_summary = v;
    const el = document.getElementById("csum");
    if (el) { const t = document.createElement("div"); t.innerHTML = caseSummaryHtml(m); const fresh = t.firstElementChild;
      if (fresh && fresh.outerHTML !== el.outerHTML) { el.replaceWith(fresh); wireCaseSummary(fresh, m); return; } }
    pollSummary(m);
  }, 3000);
}

// ---------- what Vellum spotted on the file ----------
function flagsHtml(m) {
  const f = m.flags || [];
  if (!f.length) return "";
  return `<section class="flags" id="flags"><h4>Found in the documents</h4>${f.map((x) => `<div class="flag" data-flag="${x.id}">
    <div class="flag-t"><b>${esc(x.title)}</b></div>
    <p class="small flag-d">${esc(x.detail)}</p><button class="link small flag-more" type="button">Read all</button>
    ${x.sources.length ? `<p class="muted small">Seen in: ${x.sources.map((s) => `<a href="/api/documents/${s.doc_id}/file" target="_blank" rel="noopener">${esc(s.filename)}</a>${s.lines && s.lines.length ? ` <span class="quote">“${esc(s.lines[0])}”</span>` : ""}`).join(" · ")}</p>` : ""}
    <div class="flag-b">${x.ask.length ? `<button class="small" data-flagask="${x.id}">Ask the client for these</button>` : ""}<button class="small secondary" data-flagset="checked">I've checked this</button><button class="link small" data-flagset="not_relevant">Not relevant</button></div></div>`).join("")}</section>`;
}
function wireFlags(el, m) {
  el.querySelectorAll(".flag-d").forEach((p) => { if (p.scrollHeight <= p.clientHeight + 2) p.nextElementSibling.remove(); });
  el.querySelectorAll(".flag-more").forEach((b) => (b.onclick = () => { const p = b.previousElementSibling; p.classList.toggle("open"); b.textContent = p.classList.contains("open") ? "Show less" : "Read all"; }));
  el.querySelectorAll("[data-flagset]").forEach((b) => (b.onclick = async () => {
    const id = b.closest("[data-flag]").dataset.flag;
    await api(`/api/flags/${id}`, { method: "POST", body: { status: b.dataset.flagset } });
    toast(b.dataset.flagset === "checked" ? "Marked as checked" : "Hidden: marked not relevant"); route(); }));
  el.querySelectorAll("[data-flagask]").forEach((b) => (b.onclick = () => {
    const f = m.flags.find((x) => x.id === +b.dataset.flagask);
    askForMissing(m, f.ask, { why: "So that your application has everything it needs" }); }));
}

// ---------- the matter: details on the left, correspondence on the right ----------
let CORR = { folder: "", type: "", sort: "new", q: "", deleted: false, nav: true };
const ICONS = {
  pdf: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/></svg>`,
  word: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13l1.5 5 2.5-5 2.5 5 1.5-5"/></svg>`,
  email: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></svg>`,
  whatsapp: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M20 12a8 8 0 0 1-11.8 7L4 20l1.1-4A8 8 0 1 1 20 12z"/></svg>`,
  audio: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>`,
  image: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="m21 16-5-5-9 9"/></svg>`,
  file: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/></svg>`,
  note: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>`,
  ai: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M12 3l1.8 4.6L18.5 9l-4.7 1.6L12 15l-1.8-4.4L5.5 9l4.7-1.4z"/></svg>`,
};
function docKind(d) {
  const n = d.filename.toLowerCase();
  if (d.isNote) return d.kind === "ai_draft" ? "ai" : "note";
  if (/\.(eml|msg)$/.test(n) || n.startsWith("email ")) return "email";
  if (n.startsWith("whatsapp")) return "whatsapp";
  if (AUDIO_RE.test(n)) return "audio";
  if (/\.pdf$/.test(n)) return "pdf";
  if (/\.(docx?|rtf|odt)$/.test(n)) return "word";
  if (/\.(png|jpe?g|gif|webp|heic)$/.test(n)) return "image";
  return "file";
}
const TYPE_FILTERS = [["", "Everything"], ["documents", "Documents"], ["email", "Emails"], ["whatsapp", "WhatsApp"], ["note", "Comments and notes"], ["audio", "Voice notes"]];
const DOC_KINDS = ["Letter to client", "Letter to the Home Office", "Letter to the court or tribunal", "Letter to the other side",
  "Client care letter", "Witness statement", "Grounds of appeal", "Skeleton argument", "Attendance note", "Covering letter for a bundle", "Other"];

function moneyStrip(m) {
  const est = m.fee_estimate_pence;
  const used = m.billed + m.wip;
  const pct = est ? Math.min(100, Math.round(used / est * 100)) : 0;
  return `<div class="mstrip">
    <div><span>Owed</span>${figMoney(m.owed, m.owed > 0 ? "owed" : "")}</div>
    <div><span>Client money held</span>${figMoney(m.client_money)}</div>
    <div><span>Unbilled time</span>${figMoney(m.wip)}</div>
    ${est ? `<div style="flex:1.6"><span>Against estimate of ${money(est)}</span><div class="bar ${pct >= 80 ? "hot" : ""}"><i style="width:${pct}%"></i></div><small class="${pct >= 80 ? "owed" : "muted"}">${pct}% used${pct >= 80 ? ". Tell the client before it's exceeded." : ""}</small></div>` : ""}
  </div>`;
}

function kv(label, value) { return value ? `<div class="kv"><span>${esc(label)}</span><div>${esc(value)}</div></div>` : ""; }

async function tabOverview(el, m) {
  TYPES = TYPES || await api("/api/matter-types");
  const c = m.client;
  const byRole = {};
  m.cards.forEach((k) => (byRole[k.role] = byRole[k.role] || []).push(k));
  el.innerHTML = `${m.status === "Open" ? progressStrip(m) : ""}${caseSummaryHtml(m)}${flagsHtml(m)}<div class="lp">
  <aside class="lp-details">
    ${moneyStrip(m)}
    <section class="dsec"><header><h4>Matter</h4><button class="link" id="editm">Edit</button></header>
      ${kv("Type", [m.matter_type, m.funding].filter(Boolean).join(" · "))}${kv("Court / tribunal", [m.forum, m.court_ref].filter(Boolean).join(" · "))}
      ${kv("Next key date", m.next_date ? `${ukDate(m.next_date)}${m.next_date_note ? " · " + m.next_date_note : ""}` : "")}
      ${kv("Person responsible", m.person_responsible || m.fee_earner)}${kv("Person acting", m.person_acting)}${kv("Person assisting", m.person_assisting)}
      ${kv("Found us through", m.referrer)}${kv("Opened", ukDate((m.created_at || "").slice(0, 10)))}
      ${m.file_notes ? `<div class="kv"><span>Notes</span><div class="pre">${esc(m.file_notes)}</div></div>` : ""}</section>
    <section class="dsec"><header><h4>Client <span class="pill lock">Confidential</span></h4><button class="link" id="editc">Edit</button></header>
      <div class="cardrow"><div class="avatar">${esc(initials(c.name))}</div><div><b>${esc(c.name)}</b>
        <div class="muted small">${[c.phone, c.email].filter(Boolean).map(esc).join(" · ")}</div></div>
        <button class="dots" data-client aria-label="More">${ICON.more}</button></div>
      ${kv("Date of birth", c.dob ? ukDate(c.dob) : "")}${kv("Nationality", c.nationality)}${kv("Language", c.language)}
      ${kv("Home Office ref", c.ho_ref)}${kv("Passport", c.passport_no)}${kv("Address", c.address)}</section>
    ${m.status === "Open" || (m.progress && m.progress.needs.length) ? needsSection(m) : ""}
    ${m.status === "Open" || (m.portal && m.portal.link) ? portalSection(m) : ""}
    <section class="dsec"><header><h4>People and organisations</h4><button class="link" id="addcard">+ Add</button></header>
      ${m.cards.length ? Object.entries(byRole).map(([role, ks]) => `<div class="role">${esc(role)}</div>${ks.map((k) => `
        <div class="cardrow"><div class="avatar sm">${esc(initials(k.organisation || k.name))}</div><div class="grow"><b>${esc(k.name)}</b>${k.organisation ? `<span class="muted"> · ${esc(k.organisation)}</span>` : ""}
          <div class="muted small">${[k.email, k.phone, k.matter_reference || k.reference ? "Ref " + (k.matter_reference || k.reference) : ""].filter(Boolean).map(esc).join(" · ")}</div></div>
          <button class="dots" data-card="${k.link_id}" aria-label="More">${ICON.more}</button></div>`).join("")}`).join("")
        : `<p class="muted small" style="margin:4px 0 0">Add the other side, their solicitor, the court, the Home Office caseworker, counsel or an interpreter. Emails from them are then filed to this matter automatically.</p>`}</section>
    <section class="dsec"><header><h4>Coming up</h4><a class="link" href="#/matter/${m.id}/work">All tasks</a></header>
      ${m.tasks.filter((t) => !t.done).slice(0, 5).map((t) => `<div class="kv"><span class="${t.due_date && t.due_date < today() ? "owed" : ""}">${t.due_date ? ukDate(t.due_date) : "No date"}</span><div>${t.urgent ? `<span class="pill bad">Urgent</span> ` : ""}${esc(t.title)}${t.auto ? `<div class="muted small">Found in ${esc((m.documents.find((x) => x.id === t.source_doc_id) || {}).filename || "a document")}</div>` : ""}</div></div>`).join("") || `<p class="muted small" style="margin:0">No open tasks.</p>`}</section>
    <section class="dsec"><header><h4>Risk and compliance</h4></header>
      ${m.id_check ? `<div class="kv"><span>Client ID</span><div><span class="pill good">Checked</span> ${ukDate(m.id_check.checked_on)}<div class="muted small">${esc(m.id_check.documents)} · ${esc(m.id_check.risk)} risk${m.id_check.pep === "Yes" ? " · PEP" : ""}${m.id_check.sanctions === "Possible match" ? ` · <span class="owed">possible sanctions match</span>` : m.id_check.sanctions === "Not on the list" ? " · sanctions checked" : ""} · ${esc(m.id_check.checked_by)}</div></div></div>`
        : `<div class="warnbox small" style="margin:0 0 8px">Client ID not checked yet. <button class="link" id="idchk">Record the ID check</button></div>`}
      ${m.undertakings.filter((x) => !x.discharged_on).map((x) => `<div class="kv"><span class="${x.due && x.due < today() ? "owed" : ""}">Undertaking${x.due ? " · " + ukDate(x.due) : ""}</span><div>${esc(x.wording)}<div class="muted small">To ${esc(x.given_to)}</div></div></div>`).join("")}
      ${m.complaints.filter((x) => x.status === "Open").map((x) => `<div class="kv"><span class="owed">Complaint</span><div>${esc(x.summary)}<div class="muted small">Received ${ukDate(x.received)}</div></div></div>`).join("")}
      ${m.reviews[0] ? `<div class="kv"><span>File review</span><div>${ukDate(m.reviews[0].reviewed_on)} · ${esc(m.reviews[0].outcome)}<div class="muted small">${esc(m.reviews[0].reviewer)}</div></div></div>` : ""}
      <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:6px">${m.id_check ? `<button class="link" id="idchk">New ID check</button>` : ""}<button class="link" id="addund">Record an undertaking</button><button class="link" id="addcomp">Log a complaint</button>${ME.role === "admin" ? `<button class="link" id="addrev">Review this file</button>` : ""}</div></section>
    <section class="dsec ai-sec"><header><h4>AI</h4></header>
      <button class="wide" id="msum">Summarise the whole matter</button>
      <button class="wide secondary" id="askmiss">What's missing from the file?</button>
      <button class="wide secondary" id="askopt">What are the client's options?</button>
      <button class="wide secondary" id="asktime">Work out time from the file</button>
      <button class="wide secondary" id="askm">Ask Vellum about this matter</button></section>
  </aside>
  <section class="lp-corr" id="corr"></section></div>`;
  $("#editm").onclick = () => editMatter(m);
  $("#editc").onclick = () => editClient(m);
  $("#addcard").onclick = () => addCard(m);
  $("#msum").onclick = () => { sessionStorage.setItem("aiPreset", JSON.stringify({ task: "matter_summary", auto: true })); location.hash = `#/matter/${m.id}/ai`; };
  $("#askm").onclick = () => askAssistant(m.id, "Read the whole file and tell me where this matter stands: what has happened, what is outstanding, and the next deadline.");
  $("#askopt").onclick = () => askAssistant(m.id, OPTIONS_PROMPT(0, ""));
  $("#askmiss").onclick = () => askAssistant(m.id, MISSING_PROMPT);
  $("#asktime").onclick = () => timeFromFile(m);
  $("#idchk").onclick = () => idCheck(m);
  $("#addund").onclick = () => addUndertaking(m);
  $("#addcomp").onclick = () => addComplaint(m);
  if ($("#addrev")) $("#addrev").onclick = () => reviewFile(m);
  if (m.status === "Open") wireProgress(el, m);
  wireCaseSummary(el, m);
  wireFlags(el, m);
  wireNeeds(el, m);
  wirePortal(el, m);
  el.querySelector("[data-client]").onclick = (e) => showMenu(e.clientX, e.clientY, [
    { label: "Send the client an update", fn: () => updateClient(m) },
    { label: "Email the client", fn: () => newEmail(m, { to: [c.email].filter(Boolean) }) },
    { label: "Letter to the client (AI, in our style)", fn: () => newAIDocument(m, { kind: "Letter to client", to: "the client" }) },
    { label: "Letter to the client from a template", fn: () => letterFromTemplate(m, null) },
    { label: "Edit the client's details", fn: () => editClient(m) }]);
  el.querySelectorAll("[data-card]").forEach((b) => (b.onclick = (e) => {
    const k = m.cards.find((x) => x.link_id === +b.dataset.card);
    showMenu(e.clientX, e.clientY, [
      ...(k.email ? [{ label: `Email ${k.name}`, fn: () => newEmail(m, { to: [k.email] }) }] : []),
      { label: `Letter to ${k.name} (AI, in our style)`, fn: () => newAIDocument(m, { kind: k.role === "Home Office" ? "Letter to the Home Office" : k.role === "Court or tribunal" ? "Letter to the court or tribunal" : k.role.startsWith("Other side") ? "Letter to the other side" : "Other", to: `${k.name}${k.organisation ? " (" + k.organisation + ")" : ""}, ${k.role.toLowerCase()}` }) },
      { label: `Letter to ${k.name} from a template`, fn: () => letterFromTemplate(m, k.link_id) },
      { label: "Edit", fn: () => editCard(m, k) },
      "-", { label: "Take off this matter", danger: true, fn: async () => { await api("/api/matter-cards/" + k.link_id, { method: "DELETE" }); route(); } }]);
  }));
  renderCorr($("#corr"), m);
}
function initials(n) { return (n || "?").split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase(); }

function editMatter(m) {
  const people = TYPES.staff || [];
  const sel = (name, val, opts, blank) => `<select name="${name}">${blank !== undefined ? `<option value="">${blank}</option>` : ""}${opts.map((o) => `<option ${o === val ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  const types = (TYPES.areas[m.area] || { types: [] }).types.map((t) => t[0]);
  const b = openModal("Matter details", `<form class="form" id="mf">
    <label>Description</label><input name="title" value="${esc(m.title)}" required>
    <div class="row"><div><label>Type of matter</label>${sel("matter_type", m.matter_type, types.includes(m.matter_type) || !m.matter_type ? types : [m.matter_type, ...types])}</div>
      <div><label>Funding</label>${sel("funding", m.funding, TYPES.funding, "")}</div><div><label>Status</label>${sel("status", m.status, m.status === "Closed" ? ["Open", "On hold", "Closed"] : ["Open", "On hold"])}</div></div>
    <div class="row"><div><label>Court / tribunal</label><input name="forum" value="${esc(m.forum || "")}"></div><div><label>Court or appeal ref</label><input name="court_ref" value="${esc(m.court_ref || "")}"></div></div>
    <div class="row"><div><label>Next key date</label><input type="date" name="next_date" value="${esc(m.next_date || "")}"></div><div><label>What's due</label><input name="next_date_note" value="${esc(m.next_date_note || "")}"></div></div>
    <div class="row"><div><label>Person responsible</label>${sel("person_responsible", m.person_responsible || m.fee_earner, people)}</div>
      <div><label>Person acting</label>${sel("person_acting", m.person_acting, people, "Same person")}</div><div><label>Person assisting</label>${sel("person_assisting", m.person_assisting, people, "Nobody")}</div></div>
    <div class="row"><div><label>How they found us</label>${sel("referrer", m.referrer, TYPES.referrers || [], "Not recorded")}</div>
      <div><label>Fee estimate (£)</label><input name="fee_estimate" inputmode="decimal" value="${m.fee_estimate_pence ? (m.fee_estimate_pence / 100).toFixed(2) : ""}"></div></div>
    <label>Notes</label><textarea name="notes" rows="4">${esc(m.file_notes || "")}</textarea>
    <div class="modal-foot"><span id="mspk"></span><button>Save</button></div></form>`, { wide: true });
  const f = b.querySelector("#mf"); b.querySelector("#mspk").append(speakButton(f, "Speak"));
  f.onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(f)); Object.keys(v).forEach((k) => { if (v[k] === "" && k !== "fee_estimate") v[k] = null; });
    try { await api("/api/matters/" + m.id, { method: "PATCH", body: v }); closeModal(); toast("Saved"); route(); } catch (err) { toast(err.message, true); }
  };
}
function editClient(m) {
  const c = m.client;
  const f1 = (k, l, type = "text") => `<div><label>${l}</label><input name="${k}" type="${type}" value="${esc(c[k] || "")}"></div>`;
  const b = openModal("Client details", `<form class="form" id="cf">
    ${f1("name", "Full name")}<div class="row">${f1("dob", "Date of birth", "date")}${f1("nationality", "Nationality")}${f1("language", "Language")}</div>
    <div class="row">${f1("email", "Email", "email")}${f1("phone", "Phone")}</div><div class="row">${f1("ho_ref", "Home Office ref")}${f1("passport_no", "Passport no.")}</div>
    ${f1("address", "Address")}<div class="modal-foot"><span id="cspk"></span><button>Save</button></div></form>`, { wide: true });
  const f = b.querySelector("#cf"); b.querySelector("#cspk").append(speakButton(f, "Speak"));
  f.onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(f)); Object.keys(v).forEach((k) => { if (v[k] === "") v[k] = null; });
    try { await api("/api/matters/" + m.id, { method: "PATCH", body: { client: v } }); closeModal(); toast("Saved"); route(); } catch (err) { toast(err.message, true); }
  };
}
function cardFields(k = {}) {
  const f1 = (n, l, ph = "", type = "text") => `<div><label>${l}</label><input name="${n}" type="${type}" value="${esc(k[n] || "")}" placeholder="${esc(ph)}"></div>`;
  return `<div class="row">${f1("name", "Name", "Person, or the office")}${f1("organisation", "Organisation", "e.g. Home Office, Smith & Co")}</div>
    <div class="row">${f1("email", "Email", "", "email")}${f1("phone", "Phone")}</div>
    <div class="row">${f1("reference", "Their reference")}${f1("address", "Address")}</div>`;
}
function addCard(m) {
  const b = openModal("Add a person or organisation", `<form class="form" id="kf">
    <label>Who are they?</label><select name="role">${TYPES.roles.map((r) => `<option>${esc(r)}</option>`).join("")}</select>
    <label>Already in Vellum? Search</label><input id="ks" placeholder="Name, organisation or email" autocomplete="off"><div class="pick" id="kl"></div>
    <div id="kn"><p class="muted small">Or add them new:</p>${cardFields()}</div>
    <div class="modal-foot"><span id="kspk"></span><button>Add to this matter</button></div></form>`, { wide: true });
  const f = b.querySelector("#kf"); let picked = null;
  b.querySelector("#kspk").append(speakButton(f, "Speak"));
  let t; b.querySelector("#ks").oninput = (e) => { clearTimeout(t); t = setTimeout(async () => {
    const q = e.target.value.trim(); const box = b.querySelector("#kl");
    if (q.length < 2) { box.innerHTML = ""; return; }
    const ks = await api("/api/cards?q=" + encodeURIComponent(q));
    box.innerHTML = ks.map((k) => `<div data-id="${k.id}"><b>${esc(k.name)}</b>${k.organisation ? " · " + esc(k.organisation) : ""}<span class="muted small"> ${esc(k.email || "")} ${k.roles ? "(" + esc(k.roles) + ")" : ""}</span></div>`).join("") || `<div class="muted">No one found. Add them below.</div>`;
    box.querySelectorAll("[data-id]").forEach((d) => (d.onclick = () => { picked = +d.dataset.id; box.querySelectorAll("div").forEach((x) => x.classList.toggle("on", x === d)); b.querySelector("#kn").hidden = true; }));
  }, 250); };
  f.onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(f));
    const body = { role: v.role, card_id: picked };
    if (!picked) { if (!v.name.trim()) return toast("Type their name", true); body.card = { name: v.name, organisation: v.organisation || null, email: v.email || null, phone: v.phone || null, reference: v.reference || null, address: v.address || null }; }
    try { await api(`/api/matters/${m.id}/cards`, { method: "POST", body }); closeModal(); toast("Added"); route(); } catch (err) { toast(err.message, true); }
  };
}
function editCard(m, k) {
  const b = openModal(`${k.role}: ${k.name}`, `<form class="form" id="ef">${cardFields(k)}<label>Reference on this matter</label><input name="matter_reference" value="${esc(k.matter_reference || "")}">
    <div class="modal-foot"><button>Save</button></div></form>`, { wide: true });
  b.querySelector("#ef").onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(e.target)); v.link_id = k.link_id;
    await api("/api/cards/" + k.id, { method: "PATCH", body: v }); closeModal(); toast("Saved"); route();
  };
}

// ----- correspondence -----
function corrItems(m) {
  const notes = m.notes.map((n) => ({ isNote: true, id: n.id, kind: n.kind, filename: n.title, uploaded_at: n.created_at, uploaded_by: n.created_by, body: n.body, category: n.kind === "ai_draft" ? "AI drafts" : "Comments" }));
  return [...m.documents, ...notes];
}
function renderCorr(box, m) {
  const all = corrItems(m);
  const folders = [...new Set([...TYPES.folders, ...m.documents.map((d) => d.category).filter(Boolean)])];
  const count = (f) => m.documents.filter((d) => (d.category || "Correspondence") === f).length;
  let items = CORR.deleted ? m.deleted_documents.map((d) => ({ ...d, deletedItem: true, uploaded_at: d.deleted_at, uploaded_by: "Deleted by " + (d.deleted_by || "") })) : all;
  if (!CORR.deleted) {
    if (CORR.folder === "__notes") items = items.filter((d) => d.isNote);
    else if (CORR.folder) items = items.filter((d) => !d.isNote && (d.category || "Correspondence") === CORR.folder);
    if (CORR.type) items = items.filter((d) => CORR.type === "documents" ? ["pdf", "word", "file", "image"].includes(docKind(d)) : CORR.type === "note" ? d.isNote : docKind(d) === CORR.type);
    if (CORR.q) { const q = CORR.q.toLowerCase(); items = items.filter((d) => (d.filename + " " + (d.summary || "") + " " + (d.body || "")).toLowerCase().includes(q)); }
  }
  items.sort((a, b) => (b.pinned || 0) - (a.pinned || 0) || (CORR.sort === "name" ? a.filename.localeCompare(b.filename) : CORR.sort === "old" ? a.uploaded_at.localeCompare(b.uploaded_at) : b.uploaded_at.localeCompare(a.uploaded_at)));
  box.innerHTML = `<div class="corr-bar">
      <div class="newwrap"><button id="newbtn">New ${ICON.chev}</button></div>
      <input id="cq" placeholder="Search this matter's correspondence" value="${esc(CORR.q)}">
      <select id="ctype">${TYPE_FILTERS.map(([k, l]) => `<option value="${k}" ${CORR.type === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      <select id="csort"><option value="new" ${CORR.sort === "new" ? "selected" : ""}>Newest first</option><option value="old" ${CORR.sort === "old" ? "selected" : ""}>Oldest first</option><option value="name" ${CORR.sort === "name" ? "selected" : ""}>By name</option></select>
      <button class="icon" id="cmore" title="More">${ICON.more}</button></div>
    <div class="corr-main ${CORR.nav ? "" : "nonav"}">
      <nav class="corr-nav">
        <a class="${!CORR.folder && !CORR.deleted ? "on" : ""}" data-f="">${FOLDER_ICON}<span>Everything</span>${all.length ? `<b>${all.length}</b>` : ""}</a>
        ${folders.map((f) => `<a class="${f === CORR.folder && !CORR.deleted ? "on" : ""} ${count(f) ? "" : "empty"}" data-f="${esc(f)}">${FOLDER_ICON}<span>${esc(f)}</span><b>${count(f) || ""}</b></a>`).join("")}
        <a class="${CORR.folder === "__notes" ? "on" : ""}" data-f="__notes">${ICONS.note}<span>Comments and notes</span><b>${m.notes.length || ""}</b></a>
        <a class="${CORR.deleted ? "on" : ""} muted" data-del>${ICON.trash}<span>Deleted items</span><b>${m.deleted_documents.length || ""}</b></a>
      </nav>
      <div class="corr-list" id="clist">
        ${items.length ? items.map((d) => `<div class="crow ${d.pinned ? "pinned" : ""} ${d.deletedItem ? "deleted" : ""}" data-id="${d.id}" data-note="${d.isNote ? 1 : ""}" tabindex="0">
          <span class="ic">${ICONS[docKind(d)]}</span>
          <div class="nm"><div class="t">${d.pinned ? `<span class="pinmark" title="Pinned">${ICON.pin}</span>` : ""}${esc(d.filename)}${d.sensitive ? ` <span class="pill lock">Confidential</span>` : ""}${voicePill(d)}${d.versions ? ` <span class="pill">v${d.versions + 1}</span>` : ""}${d.shared ? ` <span class="pill shared" title="The client can see this on the portal">Shared</span>` : ""}${/\(client portal\)$/.test(d.uploaded_by || "") ? ` <span class="pill fromclient">From the client</span>` : ""}</div>
            <div class="muted small">${esc(d.isNote ? (d.body || "").slice(0, 140) : (d.summary || "").split("\n")[0].slice(0, 140) || d.category || "")}</div></div>
          <div class="when muted small">${ukDate(d.uploaded_at.slice(0, 10))}<br>${esc(d.uploaded_by || "")}</div>
          <button class="dots" aria-label="Actions">${ICON.more}</button></div>`).join("")
          : `<div class="empty-list">${CORR.deleted ? "Nothing has been deleted." : CORR.q || CORR.type ? "Nothing matches." : "Nothing here yet. Drag files onto this box, or use <b>+ New</b>."}</div>`}
        ${CORR.deleted ? "" : `<div class="dropline" id="dz">Drop files here to add them${CORR.folder && CORR.folder !== "__notes" ? ` to <b>${esc(CORR.folder)}</b>` : ""}, or click to choose. WhatsApp exports (.zip), emails, voice notes and photos all work.</div>`}
      </div></div>`;
  const rerender = () => renderCorr(box, m);
  box.querySelectorAll(".corr-nav a").forEach((a) => (a.onclick = () => {
    if (a.hasAttribute("data-del")) { CORR.deleted = true; CORR.folder = ""; } else { CORR.deleted = false; CORR.folder = a.dataset.f; }
    rerender();
  }));
  let qt; $("#cq").oninput = (e) => { clearTimeout(qt); qt = setTimeout(() => { CORR.q = e.target.value; rerender(); $("#cq").focus(); $("#cq").setSelectionRange(CORR.q.length, CORR.q.length); }, 200); };
  $("#ctype").onchange = (e) => { CORR.type = e.target.value; rerender(); };
  $("#csort").onchange = (e) => { CORR.sort = e.target.value; rerender(); };
  $("#cmore").onclick = (e) => showMenu(e.clientX, e.clientY, [
    { label: CORR.nav ? "Hide the folders" : "Show the folders", fn: () => { CORR.nav = !CORR.nav; rerender(); } },
    { label: "Print the document list", fn: () => window.open(`/api/matters/${m.id}/document-list.pdf`, "_blank", "noopener") },
    { label: "New folder", fn: () => newFolder(m) }]);
  $("#newbtn").onclick = (e) => { e.stopPropagation(); const r = e.target.getBoundingClientRect(); showMenu(r.left, r.bottom + 4, newMenu(m)); };
  if ($("#dz")) dropZone($("#dz"), (files) => uploadFiles(m.id, files, CORR.folder === "__notes" ? "" : CORR.folder));
  const list = $("#clist");
  list.ondragover = (e) => { if (e.dataTransfer?.types?.includes("Files")) { e.preventDefault(); list.classList.add("over"); } };
  list.ondragleave = (e) => { if (e.target === list) list.classList.remove("over"); };
  list.ondrop = (e) => { if (!e.dataTransfer?.files?.length) return; e.preventDefault(); list.classList.remove("over"); uploadFiles(m.id, e.dataTransfer.files, CORR.folder === "__notes" ? "" : CORR.folder); };
  box.querySelectorAll(".crow").forEach((row) => {
    const d = items.find((x) => String(x.id) === row.dataset.id && !!x.isNote === !!row.dataset.note);
    const menu = (x, y) => showMenu(x, y, d.deletedItem ? deletedMenu(m, d) : d.isNote ? noteMenu(m, d) : docMenu(m, d, folders));
    row.oncontextmenu = (e) => { e.preventDefault(); menu(e.clientX, e.clientY); };
    row.querySelector(".dots").onclick = (e) => { e.stopPropagation(); menu(e.clientX, e.clientY); };
    row.onclick = () => d.deletedItem ? null : d.isNote ? previewNote(m, d) : previewDoc(m, d);
    row.ondblclick = () => !d.isNote && !d.deletedItem && openDoc(d);
    row.onkeydown = (e) => { if (e.key === "Enter") row.onclick(); };
  });
}
async function openDoc(d) {
  if (d.sensitive && !await askConfirm("This is a confidential document. Opening it will be recorded in the activity log. Continue?", { ok: "Open" })) return;
  if (/\.(docx?|xlsx?|eml|msg|rtf|odt)$/i.test(d.filename)) location.href = `/api/documents/${d.id}/file?download=1`;
  else window.open(`/api/documents/${d.id}/file`, "_blank", "noopener");
}
function newMenu(m) {
  const upload = () => { const i = document.createElement("input"); i.type = "file"; i.multiple = true; i.onchange = () => uploadFiles(m.id, i.files, CORR.folder === "__notes" ? "" : CORR.folder); i.click(); };
  return ["Write",
    { label: "Letter from a template", fn: () => letterFromTemplate(m, null) },
    { label: "Email (opens in Outlook)", fn: () => newEmail(m, {}) },
    { label: "Court, tribunal or Home Office form", fn: () => formsPicker(m) },
    { label: "Any document, drafted by AI in our style", fn: () => newAIDocument(m, {}) },
    "-", "Notes",
    { label: "Dictate a file note", fn: () => startMeeting(m, "note") },
    { label: "Notes of a meeting or call", fn: () => startMeeting(m) },
    { label: "Type a file note", fn: () => newComment(m) },
    "-", "Add",
    { label: "Files from this computer", fn: upload },
    { label: "One PDF from several documents…", fn: () => pdfCombine(m) },
    { label: "Find a file on this computer…", fn: () => searchComputer("", m.id) },
    { label: "Bundle for court or tribunal", fn: () => (location.hash = `#/matter/${m.id}/bundles`) },
    { label: "Time", fn: () => quickTime(m) },
    { label: "Folder", fn: () => newFolder(m) },
    "-", "Ask AI",
    { label: "Where does this matter stand?", fn: () => askAssistant(m.id, "Read the whole file and tell me where this matter stands: what has happened, what is outstanding, and the next deadline.") },
    { label: "What's missing from the file?", fn: () => askAssistant(m.id, MISSING_PROMPT) },
    { label: "What are the client's options?", fn: () => askAssistant(m.id, OPTIONS_PROMPT(0, "")) },
    { label: "Work out time from the file", fn: () => timeFromFile(m) },
    { label: "Convert money to pounds", fn: () => currencyTool(m) }];
}
function docMenu(m, d, folders) {
  const ai = (task) => () => { sessionStorage.setItem("aiPreset", JSON.stringify({ did: d.id, task, autorun: true })); location.hash = `#/matter/${m.id}/ai`; };
  return [
    { label: "Preview", fn: () => previewDoc(m, d) },
    { label: /\.docx?$/i.test(d.filename) ? "Open in Word" : "Open", fn: () => openDoc(d) },
    { label: "Email it (opens in Outlook)", fn: () => newEmail(m, { docs: [d.id] }) },
    { label: "Compare with another document…", fn: () => compareDocs(m, d) },
    "-", "Client portal",
    { label: d.shared ? "Stop sharing with the client" : "Share with the client", fn: () => shareDoc(m, d) },
    { label: "Ask the client to sign…", fn: () => askToSign(m, d) },
    "-", "File it",
    { label: d.pinned ? "Unpin" : "Pin to the top", fn: () => patchDoc(d.id, { pinned: d.pinned ? 0 : 1 }) },
    ...(/\.pdf$/i.test(d.filename) ? [{ label: "Turn or take out pages…", fn: () => pdfPages(m, d) }, { label: "Split pages off…", fn: () => pdfSplit(m, d) }] : []),
    { label: "Rename", fn: async () => { const n = await askText("New name:", d.filename); if (n && n.trim()) patchDoc(d.id, { filename: n.trim() }); } },
    { label: "Move to a folder…", fn: () => pickFolder(folders, (f) => patchDoc(d.id, { category: f })) },
    { label: "Move to another matter…", fn: () => pickMatter(m.id, (mid, ref) => patchDoc(d.id, { matter_id: mid }, `Moved to ${ref}`)) },
    ...(/\.pdf$/i.test(d.filename) ? [] : [{ label: "Make a PDF copy", fn: async () => { try { await api(`/api/documents/${d.id}/pdf`, { method: "POST" }); toast("PDF made"); route(); } catch (e) { toast(e.message, true); } } }]),
    { label: "Duplicate", fn: async () => { await api(`/api/documents/${d.id}/duplicate`, { method: "POST" }); route(); } },
    ...(d.versions ? [{ label: "Earlier versions", fn: () => showVersions(d) }] : []),
    { label: d.sensitive ? "Unmark confidential" : "Mark as confidential", fn: () => toggleSens(d.id, d.sensitive ? 0 : 1) },
    "-", "AI",
    { label: "Do what this order or letter asks", fn: () => askAssistant(m.id, COMPLY_PROMPT(d.id, d.filename)) },
    { label: "Explain the client's options after this", fn: () => askAssistant(m.id, OPTIONS_PROMPT(d.id, d.filename)) },
    { label: "Find deadlines in it", fn: async () => { try { const r = await api(`/api/documents/${d.id}/find-dates`, { method: "POST" }); toast(r.added ? `Added ${r.added} to the to-do list` : "No new deadlines found"); route(); } catch (e) { toast(e.message, true); } } },
    { label: "Summarise it", fn: ai("summarise") },
    { label: "Write to the client about it", fn: ai("email") },
    { label: "Translate into English", fn: ai("translate") },
    { label: "Check a refusal letter", fn: ai("refusal_review") },
    { label: "Explain a bank statement", fn: ai("bank_statements") },
    { label: "Ask Vellum about it", fn: () => askAssistant(m.id, `Read document id=${d.id} and tell me what it is, what matters in it, and anything we need to do.`) },
    "-", { label: "Delete", danger: true, fn: () => delDoc(d.id) }];
}
// ---- page tools ----
// Turn pages the right way up and take pages out. The old copy stays under Earlier versions.
async function pdfPages(m, d) {
  let info; try { info = await api(`/api/documents/${d.id}/pages`); } catch (e) { return toast(e.message, true); }
  const turn = {}, out = new Set();
  const b = openModal(`Pages of ${d.filename}`, `<p class="muted" style="margin-top:0">Turn any page that is the wrong way up, and tick pages to take out. The old copy is kept under Earlier versions.</p>
    <div class="pgrid">${Array.from({ length: info.pages }, (_, i) => `<div class="pg" data-p="${i + 1}"><div class="pgimg"><img loading="lazy" alt="Page ${i + 1}" src="/api/documents/${d.id}/thumb/${i}.png"></div>
      <div class="pgbar"><span class="small">Page ${i + 1}</span><button type="button" class="link" data-turn="${i + 1}">Turn</button><label class="small"><input type="checkbox" data-out="${i + 1}"> Take out</label></div></div>`).join("")}</div>
    <div class="modal-foot"><span class="muted small" id="pgsum"></span><button id="pgsave" disabled>Save the changes</button></div>`, { wide: true });
  const sum = () => { const t = Object.values(turn).filter((x) => x % 360).length;
    b.querySelector("#pgsum").textContent = [t ? `${t} page${t === 1 ? "" : "s"} turned` : "", out.size ? `${out.size} to take out` : ""].filter(Boolean).join(", ");
    b.querySelector("#pgsave").disabled = !t && !out.size; };
  b.querySelectorAll("[data-turn]").forEach((x) => (x.onclick = () => { const p = x.dataset.turn; turn[p] = ((turn[p] || 0) + 90) % 360;
    x.closest(".pg").querySelector("img").style.transform = `rotate(${turn[p]}deg)${turn[p] % 180 ? " scale(.72)" : ""}`; sum(); }));
  b.querySelectorAll("[data-out]").forEach((x) => (x.onchange = () => { x.checked ? out.add(+x.dataset.out) : out.delete(+x.dataset.out); x.closest(".pg").classList.toggle("gone", x.checked); sum(); }));
  b.querySelector("#pgsave").onclick = async () => {
    const rotate = Object.fromEntries(Object.entries(turn).filter(([, v]) => v % 360));
    try { const r = await api(`/api/documents/${d.id}/pages`, { method: "POST", body: { rotate, remove: [...out] } });
      closeModal(); toast(`Saved. ${r.pages} page${r.pages === 1 ? "" : "s"} now.`); route(); } catch (e) { toast(e.message, true); }
  };
}
// Some pages become a document of their own (for example one exhibit out of a long scan).
function pdfSplit(m, d) {
  const b = openModal("Split pages off", `<form class="form" id="spf"><p class="muted" style="margin-top:0">The pages you choose become a new PDF in the same folder.</p>
    <div class="row"><div><label>Pages</label><input name="pages" required placeholder="e.g. 3-5, 9"></div><div style="flex:2"><label>Name of the new document</label><input name="name" placeholder="e.g. Marriage certificate"></div></div>
    <label class="check"><input type="checkbox" name="take_out" style="width:auto"> Also take these pages out of ${esc(d.filename)}</label>
    <div class="modal-foot"><button>Split them off</button></div></form>`);
  const f = b.querySelector("#spf"); f.pages.focus();
  f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f));
    try { const r = await api(`/api/documents/${d.id}/split`, { method: "POST", body: { pages: v.pages, name: v.name, take_out: !!v.take_out } });
      closeModal(); toast(`Saved as ${r.filename}`); route(); } catch (err) { toast(err.message, true); } };
}
// Several documents as one PDF, in the order ticked, with a bookmark for each.
function pdfCombine(m) {
  const docs = (m.documents || []).filter((x) => !x.deleted_at);
  if (docs.length < 2) return toast("There need to be at least two documents on the matter.", true);
  const order = [];
  const b = openModal("One PDF from several documents", `<form class="form" id="cbf"><p class="muted" style="margin-top:0">Tick the documents in the order they should go. Word documents, emails and photos are turned into PDF. Each one gets a bookmark.</p>
    <input id="cbq" placeholder="Type part of a name to find it" autocomplete="off"><div class="pick tall" id="cbl"></div>
    <label>Name of the new PDF</label><input name="name" placeholder="e.g. Evidence of relationship">
    <div class="modal-foot"><span class="muted small" id="cbn"></span><button id="cbgo" disabled>Make the PDF</button></div></form>`, { wide: true });
  const draw = (q) => { b.querySelector("#cbl").innerHTML = docs.filter((x) => x.filename.toLowerCase().includes(q.toLowerCase())).slice(0, 200)
    .map((x) => `<label class="cbrow"><input type="checkbox" data-id="${x.id}" ${order.includes(x.id) ? "checked" : ""} style="width:auto"><b class="cbnum">${order.includes(x.id) ? order.indexOf(x.id) + 1 : ""}</b><span>${esc(x.filename)}</span><small class="muted" style="margin-left:auto">${esc(x.category || "")} · ${ukDate((x.uploaded_at || "").slice(0, 10))}</small></label>`).join("")
    || `<p class="muted">Nothing matches.</p>`;
    b.querySelectorAll("#cbl [data-id]").forEach((c) => (c.onchange = () => { const id = +c.dataset.id; const i = order.indexOf(id);
      if (c.checked && i < 0) order.push(id); if (!c.checked && i >= 0) order.splice(i, 1); draw(b.querySelector("#cbq").value); }));
    b.querySelector("#cbn").textContent = order.length ? `${order.length} chosen` : ""; b.querySelector("#cbgo").disabled = order.length < 2; };
  draw(""); b.querySelector("#cbq").oninput = (e) => draw(e.target.value);
  b.querySelector("#cbf").onsubmit = async (e) => { e.preventDefault(); const btn = b.querySelector("#cbgo"); btn.disabled = true; btn.textContent = "Making the PDF…";
    try { const r = await api(`/api/matters/${m.id}/combine`, { method: "POST", body: { ids: order, name: e.target.name.value } });
      closeModal(); toast(`Saved as ${r.filename}`); route(); } catch (err) { toast(err.message, true); btn.disabled = false; btn.textContent = "Make the PDF"; } };
}
// Compare two documents: what was added (green) and taken out (red), like a Word redline.
function compareDocs(m, d) {
  const others = m.documents.filter((x) => x.id !== d.id);
  if (!others.length) return toast("There's no other document on this matter to compare with.", true);
  const b = openModal("Compare with…", `<p class="muted" style="margin-top:0">Pick the other version. Vellum shows what changed from the older one to the newer one.</p>
    <input id="cmpq" placeholder="Type part of the name" autocomplete="off"><div class="pick tall" id="cmpl"></div>`);
  const draw = (q) => { b.querySelector("#cmpl").innerHTML = others.filter((x) => x.filename.toLowerCase().includes(q.toLowerCase())).slice(0, 60)
    .map((x) => `<div data-id="${x.id}"><span>${esc(x.filename)}</span><small class="muted" style="margin-left:auto">${ukDate((x.uploaded_at || "").slice(0, 10))}</small></div>`).join("") || `<p class="muted">Nothing matches.</p>`; };
  draw(""); b.querySelector("#cmpq").oninput = (e) => draw(e.target.value); b.querySelector("#cmpq").focus();
  b.querySelector("#cmpl").onclick = async (e) => {
    const r = e.target.closest("[data-id]"); if (!r) return;
    const o = others.find((x) => x.id === +r.dataset.id);
    const [older, newer] = (o.uploaded_at || "") <= (d.uploaded_at || "") ? [o, d] : [d, o];
    closeModal();
    try {
      const c = await api(`/api/documents/${older.id}/compare/${newer.id}`);
      const body = c.paragraphs.map((p) => p.same != null ? `<p>${esc(p.same)}</p>` : p.ins != null ? `<p class="cmp-ins">${esc(p.ins)}</p>` : p.del != null ? `<p class="cmp-del">${esc(p.del)}</p>`
        : `<p>${p.words.map(([k, t]) => k === "=" ? esc(t) : k === "+" ? `<ins>${esc(t)}</ins>` : `<del>${esc(t)}</del>`).join(" ")}</p>`).join("");
      const mb = openModal("What changed", `<div class="cmp-head"><div><small>Older</small><b>${esc(c.old)}</b></div><span>→</span><div><small>Newer</small><b>${esc(c.new)}</b></div></div>
        <p class="muted">${c.changed ? `${c.changed} paragraph${c.changed === 1 ? "" : "s"} changed. <ins>Added</ins> <del>Taken out</del>` : "No changes in the text."}
        <label class="check" style="display:inline-flex;margin-left:16px"><input type="checkbox" id="cmponly"> Only show the changes</label></p>
        <div class="cmp" id="cmpbody">${body}</div><div class="modal-foot"><button class="secondary" id="cmpprint">Print</button></div>`, { wide: true });
      mb.querySelector("#cmponly").onchange = (e) => mb.querySelector("#cmpbody").classList.toggle("only", e.target.checked);
      mb.querySelector("#cmpprint").onclick = () => { const w = window.open("", "_blank"); w.document.write(`<title>What changed</title><style>body{font:14px/1.6 Segoe UI,Arial;margin:32px}ins{background:#d6f5dd;text-decoration:none}del{background:#fde0dc;color:#a50e0e}.cmp-ins{background:#eefaf0;border-left:3px solid #1e8e3e;padding-left:8px}.cmp-del{background:#fdf0ee;border-left:3px solid #d93025;padding-left:8px;text-decoration:line-through;color:#a50e0e}</style><h2>${esc(c.old)} → ${esc(c.new)}</h2>${body}`); w.document.close(); w.print(); };
    } catch (err) { toast(err.message, true); }
  };
}
function noteMenu(m, d) {
  return [{ label: "Read it", fn: () => previewNote(m, d) },
    { label: "Copy the text", fn: () => { navigator.clipboard.writeText(d.body); toast("Copied"); } },
    ...(d.kind === "ai_draft" ? [{ label: "Open on the AI tab", fn: () => (location.hash = `#/matter/${m.id}/ai`) }] : []),
    "-", { label: "Delete", danger: true, fn: () => delNote(d.id) }];
}
function deletedMenu(m, d) {
  return [{ label: "Put it back", fn: async () => { await api(`/api/documents/${d.id}/restore`, { method: "POST" }); toast("Restored"); route(); } },
    ...(ME.role === "admin" ? [{ label: "Delete for good", danger: true, fn: async () => { if (await askConfirm("Delete this for good? It can't be recovered.")) { await api(`/api/documents/${d.id}/forever`, { method: "DELETE" }); route(); } } }] : [])];
}
window.delDoc = async (id) => { if (await askConfirm("Delete this document? It goes to Deleted items, where it can be put back.")) { try { await api("/api/documents/" + id, { method: "DELETE" }); toast("Moved to Deleted items"); route(); } catch (e) { toast(e.message, true); } } };
async function patchDoc(id, body, msg = "Saved") { try { await api("/api/documents/" + id, { method: "PATCH", body }); toast(msg); route(); } catch (e) { toast(e.message, true); } }
function pickFolder(folders, cb) {
  const b = openModal("Move to a folder", `<div class="pick">${folders.map((f) => `<div data-f="${esc(f)}">${FOLDER_ICON} ${esc(f)}</div>`).join("")}</div>`);
  b.querySelectorAll("[data-f]").forEach((x) => (x.onclick = () => { closeModal(); cb(x.dataset.f); }));
}
async function pickMatter(exclude, cb) {
  const b = openModal("Move to another matter", `<input id="pmq" placeholder="Client name or matter reference" autocomplete="off"><div class="pick" id="pml"></div>`);
  const load = async () => {
    const ms = (await api("/api/matters?q=" + encodeURIComponent(b.querySelector("#pmq").value))).filter((x) => x.id !== exclude).slice(0, 30);
    b.querySelector("#pml").innerHTML = ms.map((x) => `<div data-id="${x.id}" data-ref="${esc(x.ref)}"><b>${esc(x.client)}</b> · ${esc(x.title)} <span class="muted">${esc(x.ref)}</span></div>`).join("");
    b.querySelectorAll("[data-id]").forEach((x) => (x.onclick = () => { closeModal(); cb(+x.dataset.id, x.dataset.ref); }));
  };
  let t; b.querySelector("#pmq").oninput = () => { clearTimeout(t); t = setTimeout(load, 200); }; load(); b.querySelector("#pmq").focus();
}
async function newFolder(m) { const f = await askText("Name of the new folder:"); if (f && f.trim()) { TYPES.folders.push(f.trim()); CORR.folder = f.trim(); CORR.deleted = false; renderCorr($("#corr"), m); } }
async function showVersions(d) {
  const vs = await api(`/api/documents/${d.id}/versions`);
  openModal("Earlier versions", `<p class="muted">Each time it's saved from Word, the version before is kept here.</p><div class="pick">${vs.map((v) => `<a href="/api/versions/${v.id}/file">Saved over on ${esc(v.replaced_at.replace("T", " ").slice(0, 16))} by ${esc(v.replaced_by || "")}</a>`).join("")}</div>`);
}
async function previewDoc(m, d) {
  const kind = docKind(d);
  const url = `/api/documents/${d.id}/file`;
  if (d.sensitive && !await askConfirm("This is a confidential document. Opening it will be recorded in the activity log. Continue?", { ok: "Open" })) return;
  let inner;
  if (kind === "pdf" || kind === "image") inner = `<iframe class="pv" src="${url}"></iframe>`;
  else if (kind === "audio") inner = `<audio controls style="width:100%" src="${url}"></audio><p class="muted">The transcript is saved as its own document on the matter.</p>`;
  else { const info = await api("/api/documents/" + d.id); inner = info.text ? `<div class="ai-out pvtext">${esc(info.text)}</div>` : `<p>This kind of file can't be shown here.</p>`; }
  const b = openModal(d.filename, `${d.summary ? `<div class="notebox small"><b>Summary:</b> ${esc(d.summary.slice(0, 400))}</div>` : ""}${inner}
    <div class="modal-foot"><button class="secondary" id="pvmenu">More…</button><button id="pvopen">${/\.docx?$/i.test(d.filename) ? "Open in Word" : "Open"}</button></div>`, { wide: true });
  b.querySelector("#pvopen").onclick = () => openDoc({ ...d, sensitive: 0 });
  b.querySelector("#pvmenu").onclick = (e) => { const folders = [...new Set([...TYPES.folders, ...m.documents.map((x) => x.category).filter(Boolean)])]; closeModal(); showMenu(e.clientX, e.clientY - 300, docMenu(m, d, folders)); };
}
function previewNote(m, d) {
  openModal(d.filename, `<div class="muted small">${esc(d.uploaded_by)} · ${esc(d.uploaded_at.slice(0, 16).replace("T", " "))}</div><div class="ai-out pvtext">${esc(d.body)}</div>
    <div class="modal-foot"><button class="secondary" data-copy="${esc(d.body)}">Copy</button></div>`, { wide: true });
}

// ----- create things -----
function recipientsHtml(m, name = "to", checked = []) {
  const opts = [{ label: `${m.client.name} (client)`, email: m.client.email }, ...m.cards.map((k) => ({ label: `${k.name}${k.organisation ? ", " + k.organisation : ""} (${k.role})`, email: k.email }))].filter((o) => o.email);
  return opts.map((o) => `<label class="tick"><input type="checkbox" name="${name}" value="${esc(o.email)}" ${checked.includes(o.email) ? "checked" : ""}> ${esc(o.label)} <span class="muted small">${esc(o.email)}</span></label>`).join("") || `<p class="muted small">No email addresses on this matter yet. Type one below.</p>`;
}
function newEmail(m, { to = [], docs = [], subject = "", body = "", ask = [], note = "" } = {}) {
  const send = !!ME.can_send;
  const b = openModal(ask.length ? "Ask for what's missing" : "New email", `<form class="form" id="ef">
    ${note ? `<p class="muted" style="margin-top:0">${esc(note)}</p>` : ""}
    <label>To</label>${recipientsHtml(m, "to", to)}<input name="extra" placeholder="Other addresses, separated by commas">
    <label>Subject</label><input name="subject" value="${esc(subject || m.title)}">
    <label>What should it say? <span class="muted">(one line is enough for the AI)</span></label>
    <div class="row" style="align-items:flex-end"><div style="flex:3"><input name="brief" placeholder="e.g. Ask for the last 6 months of bank statements by Friday"></div><div style="flex:0 0 auto"><button type="button" class="secondary" id="eai">${body ? "Rewrite it with AI" : "Write it with AI"}</button></div></div>
    <label>Email</label><textarea name="body" rows="${body ? 14 : 10}">${esc(body)}</textarea>
    <details ${docs.length ? "open" : ""}><summary>Attach documents from this matter</summary><div class="pick tall">${m.documents.slice(0, 80).map((d) => `<label class="tick"><input type="checkbox" name="doc" value="${d.id}" ${docs.includes(d.id) ? "checked" : ""}> ${esc(d.filename)}</label>`).join("")}</div></details>
    <p class="muted small">${send ? `Sends from your own mailbox, as if you'd sent it from Outlook, and a copy files itself to this matter.${ask.length ? " What it asks for goes on the matter's list of things the client still has to send." : ""}` : "Opens in Outlook as a new email, ready to check and send. The matter reference goes in the subject so replies file themselves here."}</p>
    <div class="modal-foot"><span id="espk"></span>${send ? `<button type="button" class="secondary" id="eout">Open in Outlook instead</button><button id="esend">Send</button>` : `<button>Open in Outlook</button>`}</div></form>`, { wide: true });
  const f = b.querySelector("#ef"); b.querySelector("#espk").append(speakButton(f, "Speak"));
  const collect = () => {
    const fd = new FormData(f);
    return { to: [...fd.getAll("to"), ...(fd.get("extra") || "").split(",").map((x) => x.trim()).filter((x) => x.includes("@"))],
      subject: fd.get("subject"), body: fd.get("body"), brief: fd.get("brief"), document_ids: fd.getAll("doc").map(Number), ask_items: ask };
  };
  b.querySelector("#eai").onclick = async (e) => {
    const v = collect(); if (!v.brief.trim() && !v.document_ids.length && !v.body.trim()) return toast("Say in a line what it should say", true);
    if (!v.brief.trim()) v.brief = "Rewrite this email in our style, keeping every item it asks for: " + v.body;
    e.target.disabled = true; e.target.textContent = "Writing…";
    try { const r = await api(`/api/matters/${m.id}/email-ai`, { method: "POST", body: v }); f.subject.value = r.subject; f.body.value = r.body; toast(`Drafted (about £${r.cost_gbp.toFixed(2)}). Check it before sending.`); }
    catch (err) { toast(err.message, true); }
    e.target.disabled = false; e.target.textContent = "Rewrite it with AI";
  };
  const outlook = async () => {
    const v = collect();
    try { await downloadPost(`/api/matters/${m.id}/email.eml`, v, (v.subject || "email").replace(/[\\/:*?"<>|]/g, " ").slice(0, 60) + ".eml"); closeModal(); toast("Opening in Outlook. Once sent, it files itself to this matter."); }
    catch (err) { toast(err.message, true); }
  };
  if (b.querySelector("#eout")) b.querySelector("#eout").onclick = outlook;
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (!send) return outlook();
    const v = collect();
    if (!v.to.length) return toast("Who is it to? Tick someone or type an address.", true);
    if (!await askConfirm(`Send this email to ${v.to.join(", ")}?`, { ok: "Send" })) return;
    const btn = b.querySelector("#esend"); btn.disabled = true; btn.textContent = "Sending…";
    try { const r = await api(`/api/matters/${m.id}/email/send`, { method: "POST", body: v }); closeModal();
      toast(`Sent from ${r.from}. A copy is filed on this matter${r.asked ? `, and ${r.asked} item${r.asked === 1 ? "" : "s"} added to what the client still has to send` : ""}.`); route(); }
    catch (err) { toast(err.message, true); btn.disabled = false; btn.textContent = "Send"; }
  };
}
// one click: an email asking for exactly what's missing, ready to check and send
function askForMissing(m, items, { who = "client", why = "" } = {}) {
  items = [...new Set(items.filter(Boolean))];
  if (!items.length) return toast("Nothing to ask for", true);
  const firm = ME.firm || "";
  const sign = `Kind regards,\n\n${ME.name}${firm ? "\n" + firm : ""}`;
  if (who === "previous representatives") {
    const prev = m.cards.filter((k) => /previous|former/i.test(k.role) && k.email);
    return newEmail(m, { to: prev.map((k) => k.email), subject: `${m.client.name}: request for file`,
      note: "Add the previous firm's email address if it isn't ticked. Attach the client's signed authority.",
      body: `Dear colleagues,\n\nWe now act for ${m.client.name}${m.client.dob ? ` (date of birth ${ukDate(m.client.dob)})` : ""} and enclose their signed authority. Please could you send us their complete file, and in particular:\n\n${items.map((x) => "- " + x).join("\n")}\n\nIf you are holding any original documents, please let us know how you would like to return them.\n\n${sign}` });
  }
  const name = firstName(m);
  newEmail(m, { to: [m.client.email].filter(Boolean), subject: `Documents we need from you`, ask: items,
    body: `Dear ${name},\n\n${why || "So that we can move your case forward"}, please could you send us the following:\n\n${items.map((x) => "- " + x).join("\n")}\n\nYou can reply to this email with photos or scans. If anything is hard to get, let us know and we will talk it through with you.\n\n${sign}` });
}
function newAIDocument(m, { kind = "", to = "" } = {}) {
  const b = openModal("New document with AI", `<form class="form" id="af">
    <p class="muted" style="margin-top:0">Vellum reads the file, writes it in the firm's style (from How we work) and saves it here in Drafts for you to check in Word.</p>
    <div class="row"><div><label>What is it?</label><select name="kind">${DOC_KINDS.map((k) => `<option ${k === kind ? "selected" : ""}>${esc(k)}</option>`).join("")}</select></div>
      <div><label>Who is it to?</label><select name="to"><option>${esc(to || "the client")}</option>${["the client", ...m.cards.map((k) => `${k.name}${k.organisation ? " (" + k.organisation + ")" : ""}, ${k.role.toLowerCase()}`)].filter((x) => x !== to).map((x) => `<option>${esc(x)}</option>`).join("")}<option>Nobody in particular</option></select></div></div>
    <label>What should it say or cover?</label><textarea name="what" rows="4" placeholder="e.g. Tell her the appeal is listed for 12 January, what to bring, and that we need her payslips"></textarea>
    <div class="modal-foot"><span id="aspk"></span><button>Write it</button></div></form>`, { wide: true });
  const f = b.querySelector("#af"); b.querySelector("#aspk").append(speakButton(f, "Speak"));
  f.onsubmit = (e) => {
    e.preventDefault(); const v = Object.fromEntries(new FormData(f)); closeModal();
    askAssistant(m.id, `Write a ${v.kind.toLowerCase()}${v.to && v.to !== "Nobody in particular" ? " to " + v.to : ""}. ${v.what}\nRead what you need from the file first. Follow How we work and copy the style of any example of this kind. Save it with write_document, then tell me in two lines what you wrote and anything to check.`);
  };
}
async function letterFromTemplate(m, linkId) {
  const [tpls, sug] = await Promise.all([api("/api/templates"), api(`/api/matters/${m.id}/letter-suggestions`).catch(() => [])]);
  if (!tpls.length) return toast("No letter templates yet. The admin adds them in Settings.", true);
  const opt = (t) => `<option value="${t.id}">${esc(t.name)}</option>`;
  const mine = tpls.filter((t) => t.area === m.area), any = tpls.filter((t) => !t.area), rest = tpls.filter((t) => t.area && t.area !== m.area);
  const grp = (label, ts) => ts.length ? `<optgroup label="${label}">${ts.map(opt).join("")}</optgroup>` : "";
  const b = openModal("Letter from a template", `<form class="form" id="lf">
    ${sug.length ? `<div class="lsug"><div class="muted small">Due on this file</div>${sug.slice(0, 3).map((x, i) => `<button type="button" class="lsug-b ${i ? "" : "on"}" data-sug="${x.id}"><b>${esc(x.name)}</b><span class="muted small">${esc(x.why)}</span></button>`).join("")}</div>` : ""}
    <label>Template</label><select name="t">${grp(m.area === "family" ? "Family" : m.area === "immigration" ? "Immigration and asylum" : "This kind of matter", mine)}${grp("Any matter", any)}${grp("Other areas", rest)}</select>
    <p class="muted small" style="margin:4px 0 0">The client's details, our reference and the people on the file go in by themselves. Finish anything in [square brackets] in Word.</p>
    <label>To</label><select name="to"><option value="">${esc(m.client.name)} (client)</option>${m.cards.map((k) => `<option value="${k.link_id}" ${k.link_id === linkId ? "selected" : ""}>${esc(k.name)} (${esc(k.role)})</option>`).join("")}</select>
    <div id="lfto" class="small muted"></div>
    <div class="modal-foot"><button>Make the letter</button></div></form>`);
  const lf = b.querySelector("#lf");
  // Starter letters know who they usually go to: pick that person on the file, or say they aren't on it yet.
  const pickTo = () => { if (linkId) return; const t = tpls.find((x) => x.id === +lf.t.value) || {}, roles = t.goes_to || [];
    const k = roles.map((r) => m.cards.find((c) => c.role === r)).find(Boolean);
    lf.to.value = k ? k.link_id : "";
    b.querySelector("#lfto").textContent = roles.length && !k ? `This letter is addressed to the client until you add ${{ "Home Office": "the Home Office", "Court or tribunal": "the court or tribunal" }[roles[0]] || "the other side or their solicitor"} under People and organisations on the File tab.` : ""; };
  const mark = () => b.querySelectorAll("[data-sug]").forEach((x) => x.classList.toggle("on", +x.dataset.sug === +lf.t.value));
  if (sug.length) lf.t.value = sug[0].id;
  b.querySelectorAll("[data-sug]").forEach((x) => (x.onclick = () => { lf.t.value = x.dataset.sug; pickTo(); mark(); }));
  lf.t.onchange = () => { pickTo(); mark(); }; pickTo();
  lf.onsubmit = async (e) => {
    e.preventDefault(); const v = Object.fromEntries(new FormData(e.target));
    try { const d = await api(`/api/matters/${m.id}/letter`, { method: "POST", body: { template_id: +v.t, card_link_id: v.to ? +v.to : null } });
      closeModal(); toast("Letter saved to the matter. Opening it in Word…"); location.href = `/api/documents/${d.id}/file?download=1`; setTimeout(route, 800); }
    catch (err) { toast(err.message, true); }
  };
}
function newComment(m) {
  const b = openModal("Comment or file note", `<form class="form" id="nf2" data-nomic><label>Title</label><input name="title" placeholder="e.g. Phone call with client" required>
    <label>Note</label><textarea name="body" rows="6" required></textarea>
    <div class="row"><div><label>Time spent (minutes, optional)</label><input name="minutes" type="number" min="0"></div></div>
    <div class="modal-foot"><span id="nspk"></span><button>Save</button></div></form>`, { wide: true });
  const f = b.querySelector("#nf2"); b.querySelector("#nspk").append(speakButton(f, "Speak"));
  f.onsubmit = async (e) => {
    e.preventDefault(); const v = Object.fromEntries(new FormData(f));
    try { await api(`/api/matters/${m.id}/notes`, { method: "POST", body: { title: v.title, body: v.body, kind: "note" } });
      if (+v.minutes > 0) await api(`/api/matters/${m.id}/time`, { method: "POST", body: { minutes: +v.minutes, description: v.title } });
      closeModal(); toast("Saved"); route(); } catch (err) { toast(err.message, true); }
  };
}
function quickTime(m) {
  const b = openModal("Record time", `<form class="form" id="qt"><div class="row"><div><label>Minutes</label><input name="minutes" type="number" min="1" required></div><div><label>Date</label><input name="entry_date" type="date" value="${new Date().toISOString().slice(0, 10)}"></div></div>
    <label>What did you do?</label><input name="description" required><div class="modal-foot"><span id="tspk"></span><button>Save</button></div></form>`);
  const f = b.querySelector("#qt"); b.querySelector("#tspk").append(speakButton(f, "Speak"));
  f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f)); v.minutes = +v.minutes;
    try { await api(`/api/matters/${m.id}/time`, { method: "POST", body: v }); closeModal(); toast("Time recorded"); route(); } catch (err) { toast(err.message, true); } };
}
const tabDocs = tabOverview;

// ---------- tasks & time ----------
function taskList(ts, showMatter = false) {
  const t0 = today();
  return `<table>${ts.map((t) => `<tr><td style="width:28px"><input type="checkbox" ${t.done ? "checked" : ""} data-done-task="${t.id}" style="width:auto"></td>
    <td ${t.done ? `style="text-decoration:line-through;color:#98a2b3"` : ""}>${esc(t.title)}${showMatter && t.ref ? `<div class="muted"><a href="#/matter/${t.matter_id}/work">${esc(t.client)} · ${esc(t.matter_title)}</a></div>` : ""}</td>
    <td class="${!t.done && t.due_date && t.due_date < t0 ? "owed" : ""}">${ukDate(t.due_date)}</td><td class="muted">${esc(t.assigned_to || "")}</td>
    <td class="right">${t.rule && t.workflow && !t.done && TASK_CTX[t.id] ? `<button class="link" data-call="workOutTask" data-a1="${t.id}" style="margin-right:14px">Work it out</button>` : ""}<button class="link" data-call="delTask" data-a1="${t.id}">Remove</button></td></tr>`).join("")}</table>`;
}
window.doneTask = async (id, v) => { await api("/api/tasks/" + id, { method: "PATCH", body: { done: v ? 1 : 0 } }); route(); };
window.delTask = async (id) => { await api("/api/tasks/" + id, { method: "DELETE" }); route(); };

function timerLabel(mid) {
  const t = JSON.parse(localStorage.getItem("cbTimer") || "null");
  if (!t) return "Start timer";
  const mins = Math.max(1, Math.round((Date.now() - t.start) / 60000));
  return t.mid === mid ? `Stop timer (${mins} min)` : `Timer running on another matter`;
}
async function toggleTimer(m) {
  const t = JSON.parse(localStorage.getItem("cbTimer") || "null");
  if (!t) { localStorage.setItem("cbTimer", JSON.stringify({ mid: m.id, start: Date.now() })); toast("Timer started"); return route(); }
  if (t.mid !== m.id) { location.hash = `#/matter/${t.mid}`; return; }
  const mins = Math.max(1, Math.round((Date.now() - t.start) / 60000));
  const what = await askText(`${mins} minutes. What did you do?`, "");
  if (what === null) return;
  const r = await api(`/api/matters/${m.id}/time`, { method: "POST", body: { minutes: mins, description: what || "Work on file" } });
  localStorage.removeItem("cbTimer"); toast(`Recorded ${r.minutes} minutes (${r.units} unit${r.units === 1 ? "" : "s"})`); route();
}
setInterval(() => { const b = $("#timer"); if (b && location.hash.startsWith("#/matter/")) b.textContent = timerLabel(+location.hash.split("/")[2]); }, 30000);

async function tabWork(el, m) {
  const ppl = await api("/api/people");
  const unbilled = m.time.filter((t) => !t.invoice_id);
  const val = unbilled.reduce((a, t) => a + Math.round((t.minutes / 60) * t.rate_pence), 0);
  m.tasks.forEach((t) => { if (t.rule) TASK_CTX[t.id] = { id: m.id, area: m.area, ref: m.ref, rule: t.rule }; });
  const hasList = m.tasks.some((t) => t.workflow);
  el.innerHTML = `<div class="card"><div class="cardhead"><h3>Tasks</h3>${!hasList && m.status !== "Closed" ? `<button class="secondary small" id="stdtodo">Add the usual to-dos${m.matter_type ? ` for ${esc(m.matter_type.toLowerCase())}` : ""}</button>` : ""}</div>${m.tasks.length ? taskList(m.tasks) : `<p class="muted">No tasks yet.</p>`}
    <form id="tf" class="row" style="margin-top:10px"><div style="flex:3"><label>New task</label><input name="title" required placeholder="e.g. Chase client for bank statements"></div>
    <div><label>Due</label><input type="date" name="due_date"></div><div><label>Who</label><select name="assigned_to">${ppl.map((p) => `<option ${p === ME.name ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></div>
    <div style="flex:0"><button>Add</button></div></form></div>
  <div class="card"><div class="cardhead"><h3>Deadlines</h3><button id="dlwork">Work out a deadline</button></div>
    <p class="muted" style="margin-top:0">Vellum counts from the rule that sets the deadline (${m.area === "family" ? "Family Procedure Rules, Matrimonial Causes Act" : m.area === "immigration" ? "tribunal rules, Immigration Rules" : "tribunal, family court or Home Office rules"}), skips weekends and bank holidays where the rule says so, and shows its working.</p>
    <form id="hf" class="row" style="align-items:flex-end"><div style="flex:0 0 220px"><label>Hearing date</label><input type="date" name="hearing_date" required></div><div style="flex:0 0 auto"><button class="secondary" style="white-space:nowrap">Add the bundle deadlines</button></div></form>
    <p class="muted small" style="margin:6px 0 0">${m.area === "family" ? "From the family bundle rules, PD27A." : "Reminders to check the tribunal's directions for the bundle and skeleton argument."} Counted in working days, leaving out weekends and bank holidays.</p></div>
  <div class="card" style="display:flex;gap:16px;align-items:center;flex-wrap:wrap"><div class="grow"><h3 style="margin:0">Forgot to record time?</h3><p class="muted" style="margin:4px 0 0">Vellum can look at everything on the file and suggest the time in 6-minute units.</p></div><button id="tff">Work out time from the file</button></div>
  <div class="card"><h3>Time recorded</h3><p>Not yet billed: <b>${Math.floor(unbilled.reduce((a, t) => a + t.minutes, 0) / 60)}h ${unbilled.reduce((a, t) => a + t.minutes, 0) % 60}m</b> worth <b>${money(val)}</b>. Use Start timer at the top of the matter, or add time here.</p>${unbilled.some((t) => !t.rate_pence) ? `<p class="warn">Some time has no hourly rate yet. Ask the admin to set the standard rate in Settings; it's applied when you invoice.</p>` : ""}
    <form id="wf" class="row"><div><label>Minutes</label><input name="minutes" type="number" min="1" required></div><div style="flex:3"><label>What did you do?</label><input name="description" required placeholder="e.g. Call with client re witness statement"></div>
    <div><label>Date</label><input name="entry_date" type="date" value="${today()}"></div><div style="flex:0"><button>Add</button></div></form>
    <table style="margin-top:10px"><tr><th>Date</th><th>Who</th><th>What</th><th class="num">Time</th><th class="num">Value</th><th></th></tr>
    ${m.time.map((t) => `<tr><td>${ukDate(t.entry_date)}</td><td>${esc(t.user_name)}</td><td>${esc(t.description)}</td><td class="num">${t.minutes}m</td><td class="num">${money(Math.round((t.minutes / 60) * t.rate_pence))}</td>
      <td>${t.invoice_id ? `<span class="pill">Billed</span>` : `<button class="link" data-call="delTime" data-a1="${t.id}">Remove</button>`}</td></tr>`).join("")}</table></div>`;
  $("#tff").onclick = () => timeFromFile(m);
  $("#dlwork").onclick = () => deadlineModal(m);
  const sb = $("#stdtodo"); if (sb) sb.onclick = async () => { const r = await api(`/api/matters/${m.id}/todos/standard`, { method: "POST" }); toast(r.added ? `Added ${r.added} to-dos` : "Nothing to add"); route(); };
  $("#tf").onsubmit = async (e) => { e.preventDefault(); await api(`/api/matters/${m.id}/tasks`, { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); route(); };
  $("#hf").onsubmit = async (e) => { e.preventDefault(); const r = await api(`/api/matters/${m.id}/deadlines`, { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast(`Added ${r.length} deadlines`); route(); };
  $("#wf").onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(e.target)); v.minutes = +v.minutes; await api(`/api/matters/${m.id}/time`, { method: "POST", body: v }); route(); };
}
window.delTime = async (id) => { try { await api("/api/time/" + id, { method: "DELETE" }); route(); } catch (e) { toast(e.message, true); } };

window.toggleSens = async (id, v) => { await api("/api/documents/" + id, { method: "PATCH", body: { sensitive: v } }); route(); };
window.delDoc = async (id) => { if (await askConfirm("Delete this document permanently?")) { try { await api("/api/documents/" + id, { method: "DELETE" }); route(); } catch (e) { toast(e.message, true); } } };
window.quickAI = (mid, did, task) => { sessionStorage.setItem("aiPreset", JSON.stringify({ did, task })); location.hash = `#/matter/${mid}/ai`; };

// Client funds · Office & bills · Time & fees · Financial summary
const CLIENT_ACTIONS = [
  ["client_receipt", "New receipt", "Money received to hold for the client, e.g. money on account or for counsel's fees. Goes into the client account."],
  ["client_payment", "New payment", "Pay money out of client account, e.g. counsel, court fee or a refund. Only up to what we hold for this client."],
  ["transfer", "Client to office transfer", "Take money from client account to pay our bill. Only after the bill has been sent to the client."],
  ["client_to_client", "General transfer", "Move client money to another client's matter. Only with clear instructions; say why."],
  ["request", "Request client funds", "Make a letter asking the client to pay money on account. Saved to Documents."],
];
const OFFICE_ACTIONS = [
  ["office_receipt", "Client paid our bill", "The client paid a bill straight into the office account."],
  ["office_payment", "Office payment for this matter", "We paid something for this matter from the office account, e.g. a fee before billing it."],
];
let MONEY_SUB = "client";
function txRows(list, showBank) {
  let bal = 0;
  return list.map((t) => {
    bal += t.amount_pence;
    const rev = t.kind === "reversal";
    return `<tr><td>${ukDate(t.tx_date)}</td>${showBank ? `<td>${esc(t.bank_name || "")}</td>` : ""}<td class="muted">${esc(t.reference || "")}</td>
      <td>${esc(t.description || "")}${t.payee ? ` <span class="muted">· ${esc(t.payee)}</span>` : ""}${t.method ? ` <span class="pill">${esc(t.method)}</span>` : ""}${rev ? ` <span class="pill">Correction</span>` : ""}</td>
      <td class="num wd">${t.amount_pence < 0 ? money(-t.amount_pence) : ""}</td><td class="num dep">${t.amount_pence > 0 ? money(t.amount_pence) : ""}</td><td class="num"><b>${money(bal)}</b></td>
      <td class="right">${rev ? "" : `<button class="link" data-call="reverseTx" data-a1="${t.id}">Correct</button>`}</td></tr>`;
  }).join("");
}
function ledgerTable(list, showBank, empty) {
  return list.length ? `<table class="ledger"><tr><th>Date</th>${showBank ? "<th>Bank</th>" : ""}<th>Txn no.</th><th>Description</th><th class="num">Withdrawal</th><th class="num">Deposit</th><th class="num">Balance</th><th></th></tr>${txRows(list, showBank)}</table>`
    : `<p class="muted" style="padding:16px 20px;margin:0">${empty}</p>`;
}
function tabAccounts(el, m) {
  const unpaidBills = m.invoices.filter((i) => i.unpaid > 0 && i.status === "issued" && i.kind !== "credit");
  const clientTx = m.transactions.filter((t) => t.account === "client"), officeTx = m.transactions.filter((t) => t.account === "office");
  const unbilled = m.time.filter((t) => !t.invoice_id);
  const reqTotal = (m.funds_requests || []).reduce((a, r) => a + r.amount_pence, 0);
  const SUBS = [["client", "Client money"], ["office", "Office and bills"], ["time", "Time and fees"], ["summary", "Financial summary"]];
  const stats = `<div class="mstrip mstrip-acc">
    <div><span>Client money held</span>${figMoney(m.client_money)}</div>
    <div><span>Billed</span>${figMoney(m.billed)}</div>
    <div><span>Outstanding</span>${figMoney(m.owed, m.owed > 0 ? "owed" : "")}</div>
    <div><span>Unbilled time</span>${figMoney(m.wip || 0)}</div></div>`;
  const banksFor = (kind) => m.banks.filter((b) => b.kind === kind);
  const bankSel = (kind) => banksFor(kind).length > 1 ? `<div><label>Bank account</label><select name="bank_id">${banksFor(kind).map((b) => `<option value="${b.id}">${esc(b.name)}</option>`).join("")}</select></div>` : "";
  const methodSel = `<div><label>How</label><select name="method">${(TYPES?.methods || ["Bank transfer", "Cash", "Card", "Cheque", "Other"]).map((x) => `<option>${esc(x)}</option>`).join("")}</select></div>`;
  const moneyForm = (k, kind) => `<form id="mf" data-kind="${k}">
      <div class="row"><div><label>Amount £</label><input name="amount" type="number" step="0.01" min="0.01" required></div>
      <div><label>Date</label><input name="tx_date" type="date" value="${today()}" max="${today()}" required></div>
      ${k === "client_to_client" ? "" : methodSel}${bankSel(kind)}
      <div><label>Txn no. / reference</label><input name="reference" placeholder="e.g. bank ref, receipt no."></div></div>
      ${["transfer", "office_receipt"].includes(k) ? `<div class="row"><div><label>Which bill?</label><select name="invoice_id" required><option value="">Choose the bill…</option>${unpaidBills.map((i) => `<option value="${i.id}" ${k === "transfer" && !i.sent_at ? "disabled" : ""}>Bill ${esc(i.number)}: ${money(i.unpaid)} unpaid${k === "transfer" && !i.sent_at ? " (not sent to the client yet)" : ""}</option>`).join("")}</select>
        ${!unpaidBills.length ? `<p class="small muted">No unpaid bills. Money for work not yet billed is client money: record it in Client money.</p>` : k === "transfer" && unpaidBills.some((i) => !i.sent_at) ? `<p class="small muted">Client money can pay a bill only once the bill has been given to the client. Mark a bill as sent from its ⋮ menu.</p>` : ""}</div></div>` : ""}
      ${k === "client_to_client" ? `<div class="row"><div><label>Move to which matter?</label><select name="to_matter_id" id="tomatter" required><option value="">Loading…</option></select></div></div>` : ""}
      <div class="row">${["client_receipt", "office_receipt"].includes(k) ? `<div><label>Received from</label><input name="payee" placeholder="e.g. the client, a relative"></div>` : ["client_payment", "office_payment"].includes(k) ? `<div><label>Paid to</label><input name="payee" placeholder="e.g. Counsel, HMCTS"></div>` : ""}
      <div style="flex:2"><label>Description</label><input name="description" ${k === "client_to_client" ? "required" : ""} placeholder="${k === "client_to_client" ? "Why is this money moving? (kept on record)" : "e.g. Money on account"}"></div>
      <div style="flex:0"><button>Save</button></div></div></form>`;
  const actionCard = (actions, kind) => `<div class="card"><div class="subtabs" id="acts">${actions.map(([k, l]) => `<button type="button" data-k="${k}">${l}</button>`).join("")}</div><div id="actbody"><p class="muted" style="margin:0">Choose what happened.</p></div></div>`;
  let body = "";
  if (MONEY_SUB === "client") {
    body = `${payRequests(m.payment_requests || [], false)}${m.banks_ready ? actionCard(CLIENT_ACTIONS, "client") : `<div class="warn">The firm's bank accounts aren't set up yet, so money can't be recorded. The admin adds them on the <a href="#/accounts">Accounts</a> page.</div>`}
      <h2>Client ledger</h2><div class="card flush">${ledgerTable(clientTx, m.banks.filter((b) => b.kind === "client").length > 1, "No client money yet.")}</div>
      ${(m.funds_requests || []).length ? `<h2>Requests for funds</h2><div class="card flush"><table><tr><th>Date</th><th>Request</th><th>For</th><th class="num">Amount</th></tr>${m.funds_requests.map((r) => `<tr><td>${ukDate(r.created_at.slice(0, 10))}</td><td><a href="#/doc/${r.document_id}">Letter</a></td><td>${esc(r.reason || "")}${r.due_date ? ` <span class="muted">by ${ukDate(r.due_date)}</span>` : ""}</td><td class="num">${money(r.amount_pence)}</td></tr>`).join("")}</table></div>` : ""}
      <p class="muted">Entries are never deleted. To fix a mistake, use Correct on the entry: it adds a reversing entry, and both stay on record as the SRA Accounts Rules require.</p>`;
  } else if (MONEY_SUB === "office") {
    body = `${m.banks_ready ? actionCard(OFFICE_ACTIONS, "office") : ""}
      <div class="card pb-card"><div class="grow"><h3 style="margin:0">Bill for a period</h3><p class="muted" style="margin:4px 0 0">Vellum lists every email, letter, document and note between two dates, with the time already recorded, in 6-minute units. You check each line, then it makes the draft bill and a schedule of work.</p></div><button id="pbgo">Bill for a period</button></div>
      <div class="card"><h3>Draft a bill</h3><form id="if">
      <label style="display:flex;gap:8px;font-weight:500"><input type="checkbox" name="include_time" checked> ${m.wip ? `Bill all unbilled time (${money(m.wip)})` : "Bill all unbilled time (none recorded yet)"}</label>
      <div class="row"><div><label>Fixed fee £ (optional)</label><input name="fixed_fee" type="number" step="0.01" min="0"></div><div style="flex:2"><label>Fixed fee description</label><input name="fixed_description" placeholder="e.g. Agreed fee for spouse visa application"></div></div>
      <div class="row"><div style="flex:2"><label>Disbursement (optional)</label><input name="disb_desc" placeholder="e.g. Tribunal fee, translation"></div><div><label>Amount £</label><input name="disb_amount" type="number" step="0.01" min="0"></div>
        <div style="flex:0;white-space:nowrap"><label>&nbsp;</label><label class="tick"><input type="checkbox" name="disb_vat"> Charge VAT on it</label></div></div>
      <label style="display:flex;gap:8px;font-weight:500;margin-top:12px"><input type="checkbox" name="vat" checked> Add VAT at 20% on fees</label>
      <p style="margin-bottom:0;display:flex;align-items:center;gap:12px;flex-wrap:wrap"><button>Make a draft</button><span class="muted">You check every line before it's issued. Court and Home Office fees have no VAT; tick VAT for a translator or counsel who charged us VAT.</span></p></form></div>
      <h2>Bills</h2><div class="card flush">${billsTable(m)}</div>
      <h2>Office ledger (this matter)</h2><div class="card flush">${ledgerTable(officeTx, false, "Nothing yet.")}</div>`;
  } else if (MONEY_SUB === "time") {
    const byPerson = {};
    unbilled.forEach((t) => { const p = byPerson[t.user_name] ||= { mins: 0, val: 0 }; p.mins += t.minutes; p.val += Math.round((t.minutes / 60) * t.rate_pence); });
    body = `<div class="card flush">${m.time.length ? `<table><tr><th>Date</th><th>Who</th><th>Work done</th><th class="num">Time</th><th class="num">Rate</th><th class="num">Value</th><th></th></tr>
      ${m.time.map((t) => `<tr><td>${ukDate(t.entry_date)}</td><td>${esc(t.user_name)}</td><td>${esc(t.description)}</td><td class="num">${Math.floor(t.minutes / 60)}h ${String(t.minutes % 60).padStart(2, "0")}m</td><td class="num">${money(t.rate_pence)}/h</td><td class="num">${money(Math.round((t.minutes / 60) * t.rate_pence))}</td><td>${t.invoice_id ? (m.invoices.find((i) => i.id === t.invoice_id)?.status === "draft" ? `<span class="pill wait">On a draft bill</span>` : `<span class="pill good">Billed</span>`) : `<span class="pill">Unbilled</span>`}</td></tr>`).join("")}</table>` : `<p class="muted" style="padding:16px 20px;margin:0">No time recorded yet. Use Start timer at the top, or the Tasks and time tab.</p>`}</div>
      ${Object.keys(byPerson).length ? `<h2>Unbilled, by person</h2><div class="card flush"><table><tr><th>Who</th><th class="num">Time</th><th class="num">Value (before VAT)</th></tr>${Object.entries(byPerson).map(([p, v]) => `<tr><td>${esc(p)}</td><td class="num">${Math.floor(v.mins / 60)}h ${String(v.mins % 60).padStart(2, "0")}m</td><td class="num">${money(v.val)}</td></tr>`).join("")}</table></div>` : ""}`;
  } else {
    const issued = m.invoices.filter((i) => i.status === "issued");
    const vat = issued.reduce((a, i) => a + i.vat_pence, 0), disb = issued.reduce((a, i) => a + i.disb_pence, 0), fees = issued.reduce((a, i) => a + i.net_pence, 0);
    const credits = issued.filter((i) => i.kind === "credit").reduce((a, i) => a + i.net_pence + i.vat_pence + i.disb_pence, 0);
    const rows = [["Fees billed (before VAT)", fees], ["VAT billed", vat], ["Disbursements billed", disb], ...(credits ? [["Of which credit notes", credits]] : []), ["Total billed", m.billed, 1], ["Paid", m.paid],
      ...(m.written_off ? [["Written off", m.written_off]] : []), ["Outstanding", m.owed, 1, m.owed > 0 ? "owed" : "paid"],
      ["Client money held now", m.client_money, 1], ["Funds requested from client", reqTotal], ["Unbilled time", m.wip || 0]];
    body = `<div class="card flush"><table>${rows.map(([l, v, b, c]) => `<tr><td>${b ? `<b>${l}</b>` : l}</td><td class="num ${c || ""}">${b ? `<b>${money(v)}</b>` : money(v)}</td></tr>`).join("")}</table></div>`;
  }
  el.innerHTML = `${stats}<div class="subtabs" id="msubs">${SUBS.map(([k, l]) => `<button type="button" class="${k === MONEY_SUB ? "on" : ""}" data-s="${k}">${l}</button>`).join("")}</div>${body}`;
  el.querySelectorAll("#msubs button").forEach((b) => (b.onclick = () => { MONEY_SUB = b.dataset.s; tabAccounts(el, m); }));
  const acts = $("#acts");
  if (acts) acts.querySelectorAll("button").forEach((b) => (b.onclick = async () => {
    acts.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    const k = b.dataset.k, all = [...CLIENT_ACTIONS, ...OFFICE_ACTIONS], help = all.find((x) => x[0] === k)[2];
    if (k === "request") {
      $("#actbody").innerHTML = `<p class="muted" style="margin-top:0">${help}</p><form id="rf"><div class="row"><div><label>Amount £</label><input name="amount" type="number" step="0.01" min="0.01" required></div>
        <div style="flex:2"><label>What it's for</label><input name="reason" placeholder="e.g. the tribunal hearing and counsel's fee"></div><div><label>Pay by</label><input name="due_date" type="date"></div><div style="flex:0"><button>Make the letter</button></div></div></form>`;
      $("#rf").onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(e.target)); v.amount = +v.amount;
        try { const r = await api(`/api/matters/${m.id}/funds-request`, { method: "POST", body: v }); toast(`Request ${r.number} saved to Documents`); location.hash = `#/doc/${r.document_id}`; } catch (err) { toast(err.message, true); } };
      return;
    }
    TYPES = TYPES || await api("/api/matter-types");
    $("#actbody").innerHTML = `<p class="muted" style="margin-top:0">${help}</p>` + moneyForm(k, OFFICE_ACTIONS.some((x) => x[0] === k) ? "office" : "client");
    if (k === "client_to_client") {
      const ms = (await api("/api/matters")).filter((x) => x.id !== m.id);
      $("#tomatter").innerHTML = `<option value="">Choose the matter…</option>` + ms.map((x) => `<option value="${x.id}">${esc(x.ref)} · ${esc(x.client)} · ${esc(x.title)}</option>`).join("");
    }
    const sb = speakButton($("#mf"), "Speak it"); sb.style.marginTop = "12px"; $("#mf").append(sb);
    $("#mf").onsubmit = async (e) => {
      e.preventDefault();
      const v = Object.fromEntries(new FormData(e.target)); v.kind = k; v.amount = +v.amount;
      ["invoice_id", "bank_id", "to_matter_id"].forEach((x) => (v[x] = v[x] ? +v[x] : null));
      try { const r = await moneyPost(m.id, v);
        if (r) { toast(r.pending ? `Payments of ${money(r.over)} or more need a second person to approve them. Nothing has been paid yet: it's waiting for approval.` : "Saved"); route(); } } catch (err) { toast(err.message, true); }
    };
  }));
  const inf = $("#if");
  if (inf) inf.onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    const body = { include_time: f.include_time.checked, vat: f.vat.checked, fixed_fee: +f.fixed_fee.value || 0, fixed_description: f.fixed_description.value, draft: true,
      disbursements: +f.disb_amount.value ? [{ description: f.disb_desc.value || "Disbursement", amount: +f.disb_amount.value, vat: f.disb_vat.checked }] : [] };
    try { const r = await api(`/api/matters/${m.id}/invoices`, { method: "POST", body }); billEditor(m, r.id); }
    catch (err) { toast(err.message, true); }
  };
  const pbgo = $("#pbgo"); if (pbgo) pbgo.onclick = () => periodBill(m);
  el.querySelectorAll("[data-bill-edit]").forEach((b) => (b.onclick = () => billEditor(m, +b.dataset.billEdit)));
  el.querySelectorAll("[data-bill]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); const r = b.getBoundingClientRect(); billMenu(m, m.invoices.find((i) => i.id === +b.dataset.bill), r.left, r.bottom + 4); }));
}
// ---------- a bill for a period: every item of work between two dates, checked line by line ----------
async function periodBill(m) {
  const billed = (m.time || []).filter((t) => t.invoice_id).map((t) => t.entry_date).sort().pop();
  const next = (d) => { const x = new Date(d + "T12:00:00"); x.setDate(x.getDate() + 1); return x.toISOString().slice(0, 10); };
  const start = billed ? next(billed) : String(m.opened || m.created_at || today()).slice(0, 10);
  const b = openModal("Bill for a period", `<p class="muted" style="margin-top:0">Choose the dates. Vellum gathers the time already recorded and finds every email, letter, document and note that no one has recorded time for, with fair units for each. Open any document to check it.</p>
    <div class="row" style="align-items:flex-end"><div><label>From</label><input type="date" id="pbs" value="${start}" max="${today()}"></div>
    <div><label>To</label><input type="date" id="pbe" value="${today()}" max="${today()}"></div><div style="flex:0"><button id="pbfind">Gather the work</button></div></div><div id="pbout"></div>`, { wide: true });
  const out = b.querySelector("#pbout");
  b.querySelector("#pbfind").onclick = async (e) => {
    const btn = e.target, s = b.querySelector("#pbs").value, en = b.querySelector("#pbe").value;
    btn.disabled = true; btn.textContent = "Reading the file…"; out.innerHTML = `<p class="muted">This takes up to a minute for a busy period.</p>`;
    try {
      const r = await api(`/api/matters/${m.id}/period-work`, { method: "POST", body: { start: s, end: en } });
      if (!r.items.length) { out.innerHTML = `<p class="muted">Nothing on the file between these dates.</p>`; return; }
      const rec = r.items.filter((x) => x.kind === "recorded").length, fnd = r.items.length - rec;
      const who = (x) => `<select class="pbwho" ${x.kind === "recorded" ? "disabled" : ""}>${(r.staff.includes(x.who) ? r.staff : [x.who, ...r.staff]).map((n) => `<option ${n === x.who ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>`;
      out.innerHTML = `<p class="small" style="margin:14px 0 6px">${[rec ? `${rec} already recorded` : "", fnd ? `${fnd} found on the file that no one recorded` : ""].filter(Boolean).join(", ")}.
        ${r.guessed ? ` <span class="chk">The AI wasn't available, so the units are Vellum's usual defaults. Check each one.</span>` : ""}</p>
        <div class="pick tall" style="max-height:48vh"><table class="sugg pbtable"><tr><th></th><th>Date</th><th>By</th><th>Work done</th><th class="num">Units</th><th class="num">Value</th></tr>
        ${r.items.map((x, i) => `<tr data-i="${i}" class="${x.kind}"><td><input type="checkbox" checked></td><td class="nowrap small">${ukDate(x.date)}</td><td>${who(x)}</td>
          <td><input class="desc" value="${esc(x.description)}"><div class="muted small">${x.kind === "recorded" ? "Recorded" : "Not recorded yet"}${x.doc_id ? ` · <button type="button" class="link" data-pbdoc="${i}">${esc(x.name || "Open the document")}</button>` : x.name ? ` · ${esc(x.name)}` : ""}</div></td>
          <td class="num"><input type="number" min="1" max="999" value="${x.units}" style="width:64px"></td><td class="num pbval"></td></tr>`).join("")}</table></div>
        <div class="stats" style="margin-top:12px" id="pbtot"></div>
        <div class="row" style="margin-top:10px"><label class="tick"><input type="checkbox" id="pbvat" checked> Add VAT at 20% on fees</label><label class="tick"><input type="checkbox" id="pbsch" checked> Save a schedule of work in Word</label></div>
        <div class="modal-foot"><span class="muted small">${r.cost_gbp ? `AI cost about £${r.cost_gbp.toFixed(2)}` : ""}</span><button id="pbmake">Make the draft bill</button></div>`;
      const rows = () => [...out.querySelectorAll("tr[data-i]")].map((tr) => {
        const x = r.items[+tr.dataset.i];
        return { tr, x, on: tr.querySelector("input[type=checkbox]").checked, who: tr.querySelector(".pbwho").value,
          description: tr.querySelector(".desc").value, units: +tr.querySelector("input[type=number]").value || 0 }; });
      const total = () => {
        let u = 0, v = 0;
        rows().forEach((row) => { const pr = row.x.kind === "recorded" ? row.x.rate : (r.rates[row.who] ?? row.x.rate); const val = Math.round(row.units * 6 / 60 * pr);
          row.tr.querySelector(".pbval").textContent = money(val); row.tr.classList.toggle("off", !row.on); if (row.on) { u += row.units; v += val; } });
        const vat = out.querySelector("#pbvat").checked ? Math.round(v * 0.2) : 0;
        out.querySelector("#pbtot").innerHTML = `<div><span>Units</span><b>${u}</b></div><div><span>Time</span><b>${Math.floor(u * 6 / 60)}h ${String((u * 6) % 60).padStart(2, "0")}m</b></div>
          <div><span>Fees</span><b>${money(v)}</b></div><div><span>With VAT</span><b>${money(v + vat)}</b></div>`; };
      out.oninput = total; out.onchange = total; total();
      out.onclick = (ev) => { const d = ev.target.closest("[data-pbdoc]"); if (!d) return; const x = r.items[+d.dataset.pbdoc]; openDoc({ id: x.doc_id, filename: x.name || "", sensitive: x.sensitive }); };
      out.querySelector("#pbmake").onclick = async (ev) => {
        const items = rows().filter((row) => row.on).map((row) => ({ kind: row.x.kind, time_id: row.x.time_id, key: row.x.key, date: row.x.date, who: row.who, description: row.description, units: row.units }));
        if (!items.length) return toast("Tick at least one item to bill", true);
        if (items.some((x) => !x.description.trim())) return toast("Every line needs a description of the work", true);
        ev.target.disabled = true; ev.target.textContent = "Making the bill…";
        try {
          const made = await api(`/api/matters/${m.id}/period-bill`, { method: "POST", body: { start: r.start, end: r.end, items, vat: out.querySelector("#pbvat").checked, schedule: out.querySelector("#pbsch").checked } });
          closeModal(); toast(made.schedule_id ? "Draft bill made. The schedule of work is in Bills and accounts." : "Draft bill made.");
          billEditor(m, made.id);
        } catch (err) { toast(err.message, true); ev.target.disabled = false; ev.target.textContent = "Make the draft bill"; }
      };
    } catch (err) { out.innerHTML = `<div class="warnbox">${esc(err.message)}</div>`; }
    finally { btn.disabled = false; btn.textContent = "Gather the work again"; }
  };
}

// ---------- bills: draft, check, issue, send; credit notes and write-offs ----------
function billState(i) {
  if (i.status === "draft") return ["Draft", "wait"];
  if (i.kind === "credit") return ["Credit note", ""];
  if (i.unpaid <= 0) return i.written_off ? [i.written_off >= i.net_pence + i.vat_pence + i.disb_pence ? "Written off" : "Settled", ""] : ["Paid", "good"];
  if (!i.sent_at) return ["Not sent yet", "warn"];
  return i.unpaid < i.net_pence + i.vat_pence + i.disb_pence ? ["Part paid", ""] : ["Sent", ""];
}
function billsTable(m) {
  if (!m.invoices.length) return `<p class="muted" style="padding:16px 20px;margin:0">No bills yet.</p>`;
  return `<table><tr><th>Bill</th><th>Date</th><th>Status</th><th class="num">Fees</th><th class="num">VAT</th><th class="num">Disbursements</th><th class="num">Total</th><th class="num">Outstanding</th><th></th></tr>
    ${m.invoices.map((i) => { const [st, cls] = billState(i); const tot = i.net_pence + i.vat_pence + i.disb_pence; const credit = i.kind === "credit";
      return `<tr><td>${i.status === "draft" ? `<button class="link" data-bill-edit="${i.id}">Draft</button>` : i.document_id ? `<a href="#/doc/${i.document_id}">${esc(i.number)}</a>` : esc(i.number)}</td>
        <td>${i.status === "draft" ? `<span class="muted">by ${esc(i.created_by || "")}</span>` : ukDate(i.issue_date)}</td><td><span class="pill ${cls}">${st}</span>${i.sent_at && !credit && i.status === "issued" ? `<div class="muted small">sent ${ukDate(i.sent_at.slice(0, 10))}</div>` : ""}</td>
        <td class="num">${money(i.net_pence)}</td><td class="num">${money(i.vat_pence)}</td><td class="num">${money(i.disb_pence)}</td><td class="num"><b>${money(tot)}</b></td>
        <td class="num ${i.unpaid > 0 ? "owed" : ""}">${credit || i.status === "draft" ? "" : i.unpaid > 0 ? money(i.unpaid) : "Paid"}</td>
        <td class="right"><button class="dots" data-bill="${i.id}" aria-label="More">${ICON.more}</button></td></tr>`; }).join("")}</table>
    ${(m.writeoffs || []).length ? `<p class="muted small" style="padding:8px 20px">Written off: ${m.writeoffs.map((w) => `${money(w.amount_pence)} on ${ukDate(w.on_date)} by ${esc(w.written_off_by)} (${esc(w.reason)})`).join("; ")}</p>` : ""}`;
}
function billMenu(m, i, x, y) {
  const items = [];
  if (i.status === "draft") {
    items.push({ label: "Check and issue…", fn: () => billEditor(m, i.id) }, { label: "Preview", fn: () => window.open(`/api/invoices/${i.id}/preview`, "_blank") },
      "-", { label: "Discard the draft", danger: true, fn: async () => { if (!await askConfirm("Discard this draft? Its time goes back to unbilled.")) return; try { await api(`/api/invoices/${i.id}`, { method: "DELETE" }); toast("Draft discarded"); route(); } catch (e) { toast(e.message, true); } } });
  } else {
    if (i.document_id) items.push({ label: "Open", fn: () => (location.hash = `#/doc/${i.document_id}`) });
    if (i.kind !== "credit") {
      if (i.document_id) items.push({ label: "Email it to the client (opens in Outlook)", fn: () => { newEmail(m, { docs: [i.document_id] }); if (!i.sent_at) setTimeout(() => markSent(i), 600); } });
      if (!i.sent_at) items.push({ label: "Mark as sent to the client…", fn: () => markSent(i) });
      if (i.unpaid > 0) items.push("-", { label: "Credit note…", fn: () => creditNote(i) });
      if (i.unpaid > 0 && ME.role === "admin") items.push({ label: "Write off…", fn: () => writeOff(i) });
    }
  }
  showMenu(x, y, items);
}
async function billEditor(m, iid) {
  let inv;
  try { inv = await api(`/api/invoices/${iid}`); } catch (e) { return toast(e.message, true); }
  let lines = inv.lines.map((l) => ({ ...l }));
  const kindWord = { time: "Time", fee: "Fee", disb: "Disbursement" };
  const pounds = (p) => (p / 100).toFixed(2);
  const b = openModal("Check the bill", `<div class="billed">
    <p class="muted small" style="margin-top:0">Nothing goes to ${esc(firstName(m))} until it's issued. Change any wording or amount, take a line out, or add one. A discount is a fee line with a minus amount.</p>
    <div id="bchecks"></div>
    <table class="billlines"><thead><tr><th>Type</th><th>Description</th><th class="num">Amount £</th><th>VAT</th><th></th></tr></thead><tbody id="bl"></tbody></table>
    <div class="row" style="margin:10px 0"><button type="button" class="secondary small" id="addfee">+ Fee</button><button type="button" class="secondary small" id="adddisb">+ Disbursement</button>
      ${inv.unbilled_time && inv.unbilled_time.length ? `<button type="button" class="secondary small" id="addtime">+ Unbilled time (${inv.unbilled_time.length})</button>` : ""}<span class="grow"></span>
      <label class="tick"><input type="checkbox" id="feevat" ${inv.fee_vat ? "checked" : ""}> VAT at 20% on fees</label></div>
    <div class="billtot" id="bt"></div>
    ${inv.can_issue ? "" : `<div class="notebox small">${esc(inv.why_not)}</div>`}
    <div class="modal-foot"><button class="secondary" id="bprev">Preview</button><button class="secondary" id="bsave">Save draft</button>${inv.can_issue ? `<button id="bissue">Issue bill</button>` : ""}</div></div>`, { wide: true });
  const draw = () => {
    b.querySelector("#bl").innerHTML = lines.map((l, n) => `<tr data-n="${n}"><td class="muted small">${kindWord[l.type]}${l.type === "time" && l.who ? `<div>${esc(l.who)}${l.time ? " · " + esc(l.time) : ""}</div>` : ""}</td>
      <td><input data-f="description" value="${esc(l.description)}" maxlength="300"></td>
      <td class="num"><input data-f="amount" type="number" step="0.01" value="${pounds(l.amount)}" style="width:110px;text-align:right"></td>
      <td>${l.type === "disb" ? `<label class="tick"><input type="checkbox" data-f="vat" ${l.vat ? "checked" : ""}> VAT</label>` : l.type === "fee" || l.type === "time" ? `<span class="muted small">${b.querySelector("#feevat").checked ? "20%" : "none"}</span>` : ""}</td>
      <td><button type="button" class="link" data-rm="${n}" title="Take this line off">Remove</button></td></tr>`).join("");
    b.querySelectorAll("#bl input").forEach((x) => (x.oninput = x.onchange = () => {
      const l = lines[+x.closest("tr").dataset.n], f = x.dataset.f;
      if (f === "amount") l.amount = Math.round((+x.value || 0) * 100); else if (f === "vat") l.vat = x.checked; else l.description = x.value;
      totals();
    }));
    b.querySelectorAll("[data-rm]").forEach((x) => (x.onclick = () => { lines.splice(+x.dataset.rm, 1); draw(); onLines(); }));
    totals();
  };
  let onLines = () => {};
  const totals = () => {
    const fees = lines.filter((l) => l.type !== "disb").reduce((a, l) => a + l.amount, 0);
    const disb = lines.filter((l) => l.type === "disb").reduce((a, l) => a + l.amount, 0);
    const vd = lines.filter((l) => l.type === "disb" && l.vat).reduce((a, l) => a + l.amount, 0);
    const vat = (b.querySelector("#feevat").checked ? Math.round(fees * 0.2) : 0) + Math.round(vd * 0.2);
    b.querySelector("#bt").innerHTML = `<div><span>Fees</span><b>${money(fees)}</b></div>${vd ? `<div><span>Expenses with VAT</span><b>${money(vd)}</b></div>` : ""}<div><span>VAT</span><b>${money(vat)}</b></div>
      <div><span>Disbursements (no VAT)</span><b>${money(disb - vd)}</b></div><div class="grand"><span>Total</span><b>${money(fees + disb + vat)}</b></div>`;
  };
  const save = async () => { const r = await api(`/api/invoices/${iid}`, { method: "PATCH", body: { lines, vat: b.querySelector("#feevat").checked } }); lines = r.lines.map((l) => ({ ...l })); return r; };
  b.querySelector("#feevat").onchange = draw;
  // Before it goes out: what a careful partner would look at
  const C = inv.checks || {}, cl = [];
  const disbLeft = () => (C.disbursements || []).filter((d) => !lines.some((l) => l.tx_id === d.id));
  const drawChecks = () => {
    const dl = disbLeft(); cl.length = 0;
    if (dl.length) cl.push(`<div class="bc-row"><div class="grow"><b>Paid out but not billed:</b> ${dl.map((d) => `${esc(d.description)} ${money(d.amount)} (${ukDate(d.tx_date)})`).join("; ")}</div><button type="button" class="small" id="bcdisb">Add ${dl.length === 1 ? "it" : "them"}</button></div>`);
    if (C.over_estimate) cl.push(`<div class="bc-row warn-t"><div class="grow"><b>Over the estimate.</b> The client was told ${money(C.over_estimate.estimate)}; with this bill the fees come to ${money(C.over_estimate.billed_before + C.over_estimate.this_bill)}. Tell the client before issuing it.</div></div>`);
    if (C.vague && C.vague.length) cl.push(`<div class="bc-row"><div class="grow"><b>${C.vague.length} line${C.vague.length === 1 ? " says" : "s say"} little about the work</b> (${C.vague.slice(0, 3).map((x) => `“${esc(x)}”`).join(", ")}). Clients query bills they can't follow.</div></div>`);
    if (C.client_held) cl.push(`<div class="bc-row"><div class="grow">${money(C.client_held)} of the client's money is held. Once the bill is sent, Accounts moves what it pays to office account in one click.</div></div>`);
    b.querySelector("#bchecks").innerHTML = cl.length ? `<div class="billchecks"><h4>Before it goes out</h4>${cl.join("")}</div>` : "";
    const bd = b.querySelector("#bcdisb");
    if (bd) bd.onclick = () => { disbLeft().forEach((d) => lines.push({ type: "disb", description: d.description, amount: d.amount, vat: false, date: d.tx_date, tx_id: d.id })); draw(); drawChecks(); };
  };
  onLines = drawChecks; drawChecks();
  b.querySelector("#addfee").onclick = () => { lines.push({ type: "fee", description: "", amount: 0 }); draw(); b.querySelector(`#bl tr:last-child input[data-f=description]`).focus(); };
  b.querySelector("#adddisb").onclick = () => { lines.push({ type: "disb", description: "", amount: 0, vat: false }); draw(); b.querySelector(`#bl tr:last-child input[data-f=description]`).focus(); };
  const at = b.querySelector("#addtime");
  if (at) at.onclick = async () => { try { await save(); await api(`/api/invoices/${iid}`, { method: "PATCH", body: { add_time: inv.unbilled_time.map((t) => t.time_entry_id) } }); closeModal(); billEditor(m, iid); } catch (e) { toast(e.message, true); } };
  b.querySelector("#bprev").onclick = async () => { try { await save(); window.open(`/api/invoices/${iid}/preview`, "_blank"); } catch (e) { toast(e.message, true); } };
  b.querySelector("#bsave").onclick = async () => { try { await save(); closeModal(); toast("Draft saved"); route(); } catch (e) { toast(e.message, true); } };
  const iss = b.querySelector("#bissue");
  if (iss) iss.onclick = async () => {
    iss.disabled = true;
    try { await save(); const r = await api(`/api/invoices/${iid}/issue`, { method: "POST" }); closeModal(); route();
      toast(`Bill ${r.number} issued: ${money(r.total)}. Send it to the client, then mark it as sent.`);
    } catch (e) { toast(e.message, true); iss.disabled = false; }
  };
  draw();
}
function markSent(i) {
  const b = openModal(`Bill ${i.number}: sent to the client`, `<form class="form" id="msf"><label>When was it sent or handed over?</label>
    <input type="date" name="date" value="${today()}" min="${i.issue_date}" max="${today()}" required>
    <p class="small muted">Client money held for this matter can pay the bill from this date (SRA Accounts Rules 4.3).</p>
    <div class="modal-foot"><button>Save</button></div></form>`);
  b.querySelector("#msf").onsubmit = async (e) => { e.preventDefault(); try { await api(`/api/invoices/${i.id}/sent`, { method: "POST", body: { date: e.target.date.value } }); closeModal(); toast("Marked as sent"); route(); } catch (err) { toast(err.message, true); } };
}
function creditNote(i) {
  const b = openModal(`Credit note against bill ${i.number}`, `<form class="form" id="cnf"><label>How much to take off £ <span class="muted">(including VAT)</span></label>
    <input type="number" name="amount" step="0.01" min="0.01" max="${(i.unpaid / 100).toFixed(2)}" value="${(i.unpaid / 100).toFixed(2)}" required>
    <label>Why</label><input name="reason" required maxlength="300" placeholder="e.g. Agreed reduction after the hearing was cancelled">
    <p class="small muted">The bill itself doesn't change. A numbered credit note is made, saved in Documents, and goes on the record of bills.</p>
    <div class="modal-foot"><button>Make the credit note</button></div></form>`);
  b.querySelector("#cnf").onsubmit = async (e) => { e.preventDefault(); try { const r = await api(`/api/invoices/${i.id}/credit`, { method: "POST", body: { amount: +e.target.amount.value, reason: e.target.reason.value } }); closeModal(); toast(`Credit note ${r.number} made`); route(); } catch (err) { toast(err.message, true); } };
}
function writeOff(i) {
  const b = openModal(`Write off bill ${i.number}`, `<form class="form" id="wof"><label>Amount to stop chasing £</label>
    <input type="number" name="amount" step="0.01" min="0.01" max="${(i.unpaid / 100).toFixed(2)}" value="${(i.unpaid / 100).toFixed(2)}" required>
    <label>Why</label><input name="reason" required maxlength="300" placeholder="e.g. Client can't be traced after three reminders">
    <p class="small muted">Kept on record. Ask the accountant about VAT bad debt relief once the bill is over six months old.</p>
    <div class="modal-foot"><button class="danger">Write it off</button></div></form>`);
  b.querySelector("#wof").onsubmit = async (e) => { e.preventDefault(); try { await api(`/api/invoices/${i.id}/write-off`, { method: "POST", body: { amount: +e.target.amount.value, reason: e.target.reason.value } }); closeModal(); toast("Written off"); route(); } catch (err) { toast(err.message, true); } };
}
window.reverseTx = async (id) => {
  const why = await askText("Why does this entry need correcting? (This is kept on record.)");
  if (!why) return;
  try { await api(`/api/transactions/${id}/reverse`, { method: "POST", body: { reason: why } }); toast("Corrected"); route(); } catch (e) { toast(e.message, true); }
};

// ---------- firm accounts ----------
// ---------- Xero: the accounts go across by themselves ----------
async function xeroCard(box) {
  const x = await api("/api/xero");
  const step = (n, done, title, body) => `<div class="xstep ${done ? "done" : ""}"><span class="n">${done ? "✓" : n}</span><div class="grow"><b>${title}</b>${body ? `<div>${body}</div>` : ""}</div></div>`;
  let mapping = "";
  if (x.connected) {
    let acc = [];
    try { acc = await api("/api/xero/accounts"); } catch (e) { mapping = `<div class="warnbox">${esc(e.message)}</div>`; }
    if (acc.length) {
      const banks = acc.filter((a) => a.bank), other = acc.filter((a) => !a.bank);
      const sel = (k, list, label, hint) => `<div><label>${label}</label><select name="${k}"><option value="">Choose…</option>${list.map((a) => { const v = a.code || a.id; return `<option value="${esc(v)}" ${x.mapping[k] === v ? "selected" : ""}>${esc(a.code ? a.code + " · " : "")}${esc(a.name)}</option>`; }).join("")}</select>${hint ? `<div class="muted small">${hint}</div>` : ""}</div>`;
      mapping = `<form id="xmap" class="form"><div class="row">${sel("xero_code_client_bank", banks, "Client bank account in Xero")}${sel("xero_code_office_bank", banks, "Office bank account in Xero")}</div>
        <div class="row">${sel("xero_code_client_liability", other, "Client money held (liability)", "Where client account money is coded")}${sel("xero_code_fees", other, "Fees (sales)", "Bills: professional charges")}</div>
        <div class="row">${sel("xero_code_disb", other, "Disbursements", "Bills: disbursements, no VAT")}${sel("xero_code_office_spend", other, "Office payments for matters", "e.g. court fees, counsel")}</div>
        <div class="row"><div><label>Send entries from</label><input type="date" name="xero_since" value="${esc(x.since || "")}"><div class="muted small">Older entries are left alone, so nothing goes in twice.</div></div></div>
        <div class="modal-foot"><button>Save</button></div></form>`;
    }
  }
  const c = x.counts || {};
  box.innerHTML = `<h3>Xero</h3><p class="muted">Keep entering money here as usual. Vellum sends every bill, receipt and payment to Xero every 5 minutes, so the Barclays bank feed in Xero finds a match for each line.</p>
    ${step(1, x.configured, "Create the Xero app (once)", x.configured ? "" : `Go to <a href="https://developer.xero.com/app/manage" target="_blank" rel="noopener">developer.xero.com</a> › New app › <b>Web app</b>. Name it "Vellum", company URL your firm's website, and for the redirect URI paste:<br><input readonly value="${esc(x.redirect_uri)}" data-select>Then paste its client id and secret here:
      <form id="xapp" class="row" style="margin-top:8px;align-items:flex-end"><div><label>Client id</label><input name="client_id" required></div><div><label>Client secret</label><input name="client_secret" type="password" required></div><div style="flex:0"><button>Save</button></div></form>`)}
    ${step(2, x.connected, x.connected ? `Connected to ${esc(x.org)}` : "Connect to the firm's Xero", x.configured && !x.connected ? `<button id="xconn">Connect to Xero</button>` : x.connected ? `<button class="link" id="xdisc">Disconnect</button>` : "")}
    ${step(3, x.mapped, "Match the accounts", x.connected ? mapping : "")}
    ${x.connected && x.mapped ? `<div class="row" style="align-items:center;margin-top:10px"><div class="grow muted">${c.sent || 0} sent${c.failed ? `, <span class="owed">${c.failed} need attention</span>` : ""}${c.manual ? `, ${c.manual} to do by hand in Xero` : ""}. ${x.last ? "Last checked " + esc(x.last) + "." : ""}</div><div style="flex:0"><button class="secondary" id="xsync">Send now</button></div></div>
      ${x.problems.length ? `<table style="margin-top:8px"><tr><th>Entry</th><th>What happened</th><th></th></tr>${x.problems.map((p) => `<tr><td>${p.kind === "invoice" ? "Bill" : "Entry"} ${p.local_id}</td><td class="${p.status === "failed" ? "owed" : ""}">${esc(p.error || "")}</td><td>${p.status === "failed" ? `<button class="link" data-call="xeroRetry" data-a1="${esc(p.kind)}" data-a2="${p.local_id}">Try again</button>` : ""}</td></tr>`).join("")}</table>` : ""}` : ""}`;
  if ($("#xapp", box)) $("#xapp", box).onsubmit = async (e) => { e.preventDefault(); try { await api("/api/xero/app", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); xeroCard(box); } catch (err) { toast(err.message, true); } };
  if ($("#xconn", box)) $("#xconn", box).onclick = async () => { const r = await api("/api/xero/connect"); location.href = r.url; };
  if ($("#xdisc", box)) $("#xdisc", box).onclick = async () => { if (await askConfirm("Stop sending entries to Xero?")) { await api("/api/xero/disconnect", { method: "POST" }); xeroCard(box); } };
  if ($("#xmap", box)) $("#xmap", box).onsubmit = async (e) => { e.preventDefault(); await api("/api/xero/mapping", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Saved"); xeroCard(box); };
  if ($("#xsync", box)) $("#xsync", box).onclick = async () => { try { const r = await api("/api/xero/sync", { method: "POST" }); toast(`Sent ${r.sent}${r.failed ? `, ${r.failed} need attention` : ""}`); xeroCard(box); } catch (e) { toast(e.message, true); } };
}
window.xeroRetry = async (k, id) => { try { await api(`/api/xero/retry/${k}/${id}`, { method: "POST" }); viewAccounts(); } catch (e) { toast(e.message, true); } };

let ACC_ALL_BILLS = false, ACC_ALL_LEDGERS = false, READY_MINE = false;
// Record money; if a recent cheque may not have cleared, ask whether the bank has confirmed it before going ahead.
async function moneyPost(mid, body) {
  try { return await api(`/api/matters/${mid}/money`, { method: "POST", body }); }
  catch (e) {
    if (!/^Cheque may not have cleared/.test(e.message)) throw e;
    if (!await askConfirm(e.message + " Has the bank confirmed the cheque has cleared?", { ok: "It has cleared", no: "Wait" })) return null;
    return api(`/api/matters/${mid}/money`, { method: "POST", body: { ...body, cleared: true } });
  }
}
// Bills already given to the client that client money held could pay: move each to office account in one click.
function toOfficeCard(rows) {
  if (!rows || !rows.length) return "";
  return `<div class="card" id="tooffice"><h3>Billed money still in client account</h3>
    <p class="muted small" style="margin-top:-4px">These bills have been given to the client and client money is held to pay them. Once billed, that money is the firm's and shouldn't stay in client account.</p>
    <table><tr><th>Client</th><th>Bill</th><th class="num">Unpaid</th><th class="num">Held</th><th></th></tr>
    ${rows.slice(0, 25).map((r, i) => `<tr><td><a href="#/matter/${r.matter_id}/accounts">${esc(r.client)}</a> <span class="muted">${esc(r.ref)}</span></td>
      <td>${esc(r.number || "")} <span class="muted">${r.sent_at ? "sent " + ukDate(r.sent_at.slice(0, 10)) : "not marked as sent"}</span></td><td class="num">${money(r.unpaid)}</td><td class="num">${money(r.held)}</td>
      <td class="right"><button class="small ${r.sent_at ? "" : "secondary"}" data-tooff="${i}">${r.sent_at ? "" : "Mark sent and "}${r.sent_at ? "Move" : "move"} ${money(r.amount)} to office</button></td></tr>`).join("")}</table></div>`;
}
function wireToOffice(rows) {
  app.querySelectorAll("[data-tooff]").forEach((b) => (b.onclick = async () => {
    const r = rows[+b.dataset.tooff];
    if (!r.sent_at) {
      if (!await askConfirm(`Has bill ${r.number} been given to ${r.client}? Client money can only pay it once it has. Vellum records it as sent today, then moves ${money(r.amount)} to office account.`, { ok: "It has been sent", no: "Not yet" })) return;
      try { await api(`/api/invoices/${r.id}/sent`, { method: "POST", body: { date: today() } }); } catch (e) { return toast(e.message, true); }
    }
    b.disabled = true;
    try { const x = await moneyPost(r.matter_id, { kind: "transfer", amount: r.amount / 100, tx_date: today(), invoice_id: r.id, description: `Transfer for bill ${r.number || ""}`.trim() });
      if (!x) { b.disabled = false; return; }
      toast(x.pending ? "Waiting for a second person to approve it" : `Moved ${money(r.amount)} to office account`); viewAccounts(); }
    catch (e) { b.disabled = false; toast(e.message, true); }
  }));
}

async function viewAccounts() {
  const [a, R2B] = await Promise.all([api("/api/accounts" + (ACC_ALL_BILLS ? "?all_bills=1" : "")), api("/api/ready-to-bill" + (READY_MINE ? "?mine=1" : "")).catch(() => ({ items: [], count: 0 }))]);
  const ready = R2B.items;
  const admin = ME.role === "admin";
  const preqs = await api("/api/payment-requests");
  app.innerHTML = `<h1>Accounts</h1><p class="sub">Client and office bank accounts, following the SRA Accounts Rules. Your accountant should check the set-up and the first reconciliations.</p>
  ${payRequests(preqs, true)}
  ${toOfficeCard(a.to_office)}
  ${a.due.length ? `<div class="warn"><b>Reconciliation due.</b> ${a.due.map((d) => `${esc(d.bank)}: ${d.last ? "last signed off " + ukDate(d.last) : "never reconciled"}`).join("; ")}. Client accounts must be reconciled at least every 5 weeks and signed off (rule 8.3).</div>` : ""}
  <div class="grid">${a.banks.map((b) => `<div class="card bankcard"><div class="muted">${b.kind === "client" ? "Client account" : "Office account"}${b.account_no ? " · ending " + esc(b.account_no) : ""}</div><h3>${esc(b.name)}</h3><div class="stat">${money(b.balance)}</div>
    <div class="muted">Cash book balance. ${b.last_rec ? `Last reconciled to ${ukDate(b.last_rec.statement_date)}${b.last_rec.signed_off_by ? ", signed off by " + esc(b.last_rec.signed_off_by) : " (not signed off)"}` : "Not reconciled yet."}</div>
    ${admin ? `<div class="row bank-acts" style="margin-top:10px;gap:14px"><label class="btn secondary small" style="cursor:pointer">Import a bank statement<input type="file" accept=".csv,text/csv" data-stmt="${b.id}" hidden></label><button class="link" data-lines="${b.id}">Statement lines</button></div>` : ""}</div>`).join("") || `<div class="card"><p>No bank accounts yet.</p></div>`}</div>
  ${ready.length || READY_MINE ? `<div class="card" id="readycard"><div class="cardhead"><h3>Ready to bill</h3><label class="small" style="display:flex;gap:6px;align-items:center;margin:0"><input type="checkbox" id="readymine" style="width:auto" ${READY_MINE ? "checked" : ""}> Only my matters</label></div>
    <p class="muted small" style="margin-top:-4px">Matters with time not yet billed, most first. Tick them and Vellum drafts a bill for each with all the unbilled time and VAT on fees, to check and issue as usual.</p>
    ${ready.length ? `<table><tr><th style="width:28px"></th><th>Client</th><th>Person acting</th><th>Unbilled since</th><th class="num">Time</th><th class="num">Value</th><th class="num">Client money held</th></tr>
    ${ready.slice(0, 25).map((r) => `<tr><td>${r.draft ? "" : `<input type="checkbox" data-ready="${r.matter_id}" style="width:auto">`}</td><td><a href="#/matter/${r.matter_id}/accounts">${esc(r.client)}</a> <span class="muted">${esc(r.ref)}</span>${r.draft ? ` <span class="pill">Draft bill waiting</span>` : ""}${r.status !== "Open" ? ` <span class="pill">${esc(r.status)}</span>` : ""}</td>
      <td class="muted">${esc(r.person || "")}</td><td>${ukDate(r.since)}</td><td class="num">${Math.floor(r.minutes / 60)}h ${String(r.minutes % 60).padStart(2, "0")}m</td><td class="num">${money(r.value)}</td><td class="num">${r.client_money ? money(r.client_money) : ""}</td></tr>`).join("")}</table>
    ${R2B.count > 25 ? `<p class="muted small">The 25 largest of ${R2B.count} matters with unbilled time (${money(R2B.value)} in all). Reports has the full list.</p>` : ""}
    <p style="margin:10px 0 0"><button id="readygo" disabled>Draft the bills</button></p>` : `<p class="muted">No unbilled time on your matters.</p>`}</div>` : ""}
  ${(() => { const d = a.bills.filter((i) => i.status === "draft"); return d.length ? `<div class="card"><h3>Draft bills</h3><p class="muted small" style="margin-top:-4px">${a.bills_need_approval ? "Waiting for a manager to check and issue them." : "Not issued yet."}</p><table>${d.map((i) => `<tr class="click" data-href="#/matter/${i.matter_id}/accounts"><td>${esc(i.client)} <span class="muted">${esc(i.ref)}</span></td><td class="muted">by ${esc(i.created_by || "")}</td><td class="num">${money(i.net_pence + i.vat_pence + i.disb_pence)}</td></tr>`).join("")}</table></div>` : ""; })()}
  ${admin ? `<details class="card"><summary><b>Add a bank account</b></summary><form id="bf" class="row" style="margin-top:10px" data-nomic>
    <div><label>Name</label><input name="name" required placeholder="e.g. Barclays client account"></div><div><label>Type</label><select name="kind"><option value="client">Client account</option><option value="office">Office account</option></select></div>
    <div><label>Last 4 digits of account no.</label><input name="account_no" maxlength="4"></div><div><label>Office account opening balance £</label><input name="opening" type="number" step="0.01" value="0"></div>
    <div style="flex:0"><button>Add</button></div></form><p class="muted">Client account balances are brought in per client (through the import from your old system or "Money received to hold for the client"), so they add up to the bank balance.</p></details>` : ""}
  ${a.banks.length ? `<div class="card"><h3>Reconcile</h3><p class="muted">Get the bank statement, then enter its closing balance. Vellum checks it against the cash book and, for the client account, the total of all client ledgers.</p>
    <form id="rf" class="row" data-nomic><div><label>Account</label><select name="bank_id">${a.banks.map((b) => `<option value="${b.id}">${esc(b.name)}</option>`).join("")}</select></div>
    <div><label>Statement date</label><input type="date" name="statement_date" value="${today()}" required></div><div><label>Statement balance £</label><input name="statement_balance" type="number" step="0.01" required></div>
    <div style="flex:2"><label>Explanation of any difference</label><input name="explanation" placeholder="e.g. cheque 123 not yet cleared"></div><div style="flex:0"><button>Check</button></div></form></div>` : ""}
  <div class="card"><h3>Reconciliations</h3><table><tr><th>Account</th><th>Statement date</th><th class="num">Bank</th><th class="num">Cash book</th><th class="num">Client ledgers</th><th>Result</th><th>Signed off</th></tr>
    ${a.reconciliations.map((r) => `<tr><td>${esc(r.bank)}</td><td>${ukDate(r.statement_date)}</td><td class="num">${money(r.statement_pence)}</td><td class="num">${money(r.cashbook_pence)}</td><td class="num">${r.ledgers_pence === null ? "n/a" : money(r.ledgers_pence)}</td>
      <td class="${r.difference_pence ? "owed" : "paid"}">${r.difference_pence ? "Doesn't balance" : "Balances"}${r.explanation ? `<div class="muted">${esc(r.explanation)}</div>` : ""}</td>
      <td>${r.signed_off_by ? esc(r.signed_off_by) : admin ? `<button class="secondary" data-call="signOff" data-a1="${r.id}">Sign off</button>` : "Waiting"}</td></tr>`).join("")}</table></div>
  <div class="card"><div class="cardhead"><h3>Client money held, by client</h3>${a.ledgers.length > 100 ? `<input id="ledq" type="search" placeholder="Find a client or ref" autocomplete="off" style="max-width:320px">` : ""}</div>
    ${a.ledgers.length > 100 && !ACC_ALL_LEDGERS ? `<p class="muted small" style="margin-top:0">Showing the 100 largest of ${a.ledgers.length}. <button class="link" id="allled">Show all ${a.ledgers.length}</button></p>` : ""}
    <table id="ledtbl"><tr><th>Client</th><th>Matter</th><th class="num">Held</th></tr>
    ${(a.ledgers.length > 100 && !ACC_ALL_LEDGERS ? [...a.ledgers].sort((x, y) => Math.abs(y.balance) - Math.abs(x.balance)).slice(0, 100) : a.ledgers).map((l) => `<tr data-q="${esc((l.name + " " + l.ref + " " + l.title).toLowerCase())}" class="click" data-href="#/matter/${l.id}/accounts"><td>${esc(l.name)}</td><td>${esc(l.ref)} ${esc(l.title)}</td><td class="num ${l.balance < 0 ? "owed" : ""}">${money(l.balance)}${l.balance < 0 ? " OVERDRAWN" : ""}</td></tr>`).join("")}
    <tr><td colspan="2"><b>Total</b></td><td class="num"><b>${money(a.ledgers.reduce((x, l) => x + l.balance, 0))}</b></td></tr></table></div>
  ${(() => { const shown = a.bills.filter((i) => i.status === "issued").length, all = a.bills_count || shown; return `<div class="card"><div class="cardhead"><h3>${shown < all ? "Bills and credit notes" : "All bills and credit notes"}</h3>
    <input id="billq" type="search" placeholder="Find a bill: number, client or ref" autocomplete="off" style="max-width:320px"></div>
    ${shown < all ? `<p class="muted small" style="margin-top:0">Showing everything unpaid and the latest 100 of ${all} bills. <button class="link" id="allbills">Show all ${all}</button></p>` : ""}
    <table id="billtbl"><tr><th>Number</th><th>Date</th><th>Client</th><th>Status</th><th class="num">Total</th><th class="num">Unpaid</th></tr>`; })()}
    ${a.bills.filter((i) => i.status === "issued").map((i) => { const [st, cls] = billState(i); return `<tr data-q="${esc((i.number + " " + i.client + " " + i.ref).toLowerCase())}"><td>${i.document_id ? `<a href="#/doc/${i.document_id}">${esc(i.number)}</a>` : esc(i.number)}</td><td>${ukDate(i.issue_date)}</td><td>${esc(i.client)} <span class="muted">${esc(i.ref)}</span></td><td><span class="pill ${cls}">${st}</span></td><td class="num">${money(i.net_pence + i.vat_pence + i.disb_pence)}</td><td class="num ${i.unpaid > 0 ? "owed" : ""}">${i.kind === "credit" ? "" : i.unpaid > 0 ? money(i.unpaid) : "Paid"}</td></tr>`; }).join("")}</table></div>
  ${a.banks.map((b) => `<details class="card"><summary><b>Cash book: ${esc(b.name)}</b></summary><table><tr><th>Date</th><th>Client</th><th>Details</th><th class="num">Amount</th></tr>
    ${b.transactions.map((t) => `<tr><td>${ukDate(t.tx_date)}</td><td>${esc(t.client || "")} <span class="muted">${esc(t.ref || "")}</span></td><td>${esc(t.description)}</td><td class="num">${money(t.amount_pence)}</td></tr>`).join("")}</table></details>`).join("")}
  ${admin ? `<div class="card" id="xerocard"></div><p><a class="btn secondary" href="/api/accounts/export">Download cash book for the accountant (CSV)</a></p>` : ""}`;
  wireToOffice(a.to_office || []);
  if ($("#xerocard")) xeroCard($("#xerocard"));
  app.querySelectorAll("[data-stmt]").forEach((inp) => (inp.onchange = async () => {
    const f = inp.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("file", f);
    try { const r = await api(`/api/accounts/banks/${inp.dataset.stmt}/statement`, { method: "POST", body: fd });
      toast(`${r.added} new line${r.added === 1 ? "" : "s"}: ${r.matched} matched to the cash book, ${r.suggested} with a suggestion`); statementLines(+inp.dataset.stmt);
    } catch (e) { toast(e.message, true); } inp.value = "";
  }));
  app.querySelectorAll("[data-lines]").forEach((x) => (x.onclick = () => statementLines(+x.dataset.lines)));
  if ($("#allbills")) $("#allbills").onclick = () => { ACC_ALL_BILLS = true; viewAccounts(); };
  if ($("#readymine")) $("#readymine").onchange = (e) => { READY_MINE = e.target.checked; viewAccounts(); };
  app.querySelectorAll("[data-ready]").forEach((x) => (x.onchange = () => { const n = app.querySelectorAll("[data-ready]:checked").length;
    $("#readygo").disabled = !n; $("#readygo").textContent = n ? `Draft ${n} bill${n === 1 ? "" : "s"}` : "Draft the bills"; }));
  if ($("#readygo")) $("#readygo").onclick = async (e) => { const ids = [...app.querySelectorAll("[data-ready]:checked")].map((x) => +x.dataset.ready);
    e.target.disabled = true; e.target.textContent = "Drafting…"; let n = 0;
    for (const id of ids) { try { await api(`/api/matters/${id}/invoices`, { method: "POST", body: { include_time: true, vat: true, draft: true } }); n++; } catch (err) { toast(err.message, true); } }
    toast(`${n} draft bill${n === 1 ? "" : "s"} made. Check each one under Draft bills, then issue it.`); viewAccounts(); };
  if ($("#allled")) $("#allled").onclick = () => { ACC_ALL_LEDGERS = true; viewAccounts(); };
  if ($("#ledq")) $("#ledq").oninput = (e) => { const q = e.target.value.trim().toLowerCase();
    if (q && !ACC_ALL_LEDGERS) { ACC_ALL_LEDGERS = true; viewAccounts().then(() => { const i = $("#ledq"); if (i) { i.value = q; i.focus(); i.dispatchEvent(new Event("input")); } }); return; }
    app.querySelectorAll("#ledtbl tr[data-q]").forEach((r) => (r.hidden = !!q && !r.dataset.q.includes(q))); };
  if ($("#billq")) $("#billq").oninput = (e) => { const q = e.target.value.trim().toLowerCase();
    if (q && !ACC_ALL_BILLS && $("#allbills")) { ACC_ALL_BILLS = true; viewAccounts().then(() => { const i = $("#billq"); if (i) { i.value = q; i.focus(); i.dispatchEvent(new Event("input")); } }); return; }
    app.querySelectorAll("#billtbl tr[data-q]").forEach((r) => (r.hidden = !!q && !r.dataset.q.includes(q))); };
  const xq = new URLSearchParams(location.hash.split("?")[1] || "").get("xero");
  if (xq) toast(xq === "connected" ? "Xero connected. Now match the accounts." : xq === "cancelled" ? "Xero wasn't connected" : xq, xq !== "connected");
  if ($("#bf")) $("#bf").onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(e.target)); v.opening = +v.opening || 0; await api("/api/accounts/banks", { method: "POST", body: v }); viewAccounts(); };
  if ($("#rf")) $("#rf").onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(e.target)); v.bank_id = +v.bank_id; v.statement_balance = +v.statement_balance;
    const r = await api("/api/accounts/reconcile", { method: "POST", body: v }); toast(r.difference_pence ? "Doesn't balance yet. See the figures below." : "It balances. An admin can now sign it off.", !!r.difference_pence); viewAccounts(); };
}
async function statementLines(bid, show = "open") {
  let r;
  try { r = await api(`/api/accounts/banks/${bid}/lines?show=${show}`); } catch (e) { return toast(e.message, true); }
  const c = r.counts || {}, open = (c.unmatched || 0) + (c.suggested || 0);
  const L = r.latest;
  const words = { client_receipt: "Money received for", office_receipt: "Payment of bill", office_payment: "Office payment" };
  const b = openModal(`Bank statement: ${r.bank.name}`, `<div>
    <p class="muted small" style="margin-top:0">${c.matched || 0} line${c.matched === 1 ? "" : "s"} matched to the cash book${c.ignored ? `, ${c.ignored} left out` : ""}. ${open ? `${open} to deal with.` : "Everything is matched."}</p>
    ${L && L.closing_pence !== null ? `<div class="notebox small" style="display:flex;gap:12px;align-items:center"><div class="grow">Statement closing balance on ${ukDate(L.last_date)}: <b>${money(L.closing_pence)}</b>. Cash book on that date: <b>${money(L.cashbook_pence)}</b>.</div>
      <button class="secondary small" id="strec">Reconcile to this statement</button></div>` : ""}
    <div class="seg mini" style="margin:8px 0"><button data-show="open" class="${show === "open" ? "on" : ""}">To deal with</button><button data-show="all" class="${show === "all" ? "on" : ""}">All lines</button></div>
    <div id="stl">${r.lines.length ? r.lines.map((l) => { const sg = l.suggestion;
      return `<div class="stmt-line" data-l="${l.id}"><div class="muted small">${ukDate(l.line_date)}</div><div>${esc(l.description || "")}${sg && l.status !== "matched" ? `<div class="why">Looks like: ${esc(words[sg.kind] || "")} ${sg.client ? `<b>${esc(sg.client)}</b> ${esc(sg.ref)}` : ""}. ${esc(sg.why)}</div>` : l.note ? `<div class="why">${l.status === "ignored" ? "Left out: " : ""}${esc(l.note)}</div>` : ""}</div>
        <div class="amt ${l.amount_pence > 0 ? "in" : ""}">${l.amount_pence > 0 ? "+" : ""}${money(l.amount_pence)}</div>
        <div class="acts">${l.status === "matched" ? `<span class="pill good">Matched</span>` : l.status === "ignored" ? `<span class="pill">Left out</span>`
          : `${sg && sg.matter_id !== undefined && (sg.matter_id || sg.kind === "office_payment") ? `<button class="small" data-ok="${l.id}">Record</button>` : ""}<button class="secondary small" data-rec="${l.id}">${sg ? "Change…" : "Record…"}</button><button class="link small" data-ign="${l.id}">Leave out</button>`}</div></div>`; }).join("")
      : `<p class="muted">${show === "open" ? "Nothing to deal with." : "No lines yet."}</p>`}</div>
    <p class="muted small">Money paid out of client account is recorded from the matter (so the usual checks and approvals apply), then matched here.</p>
    <div class="modal-foot"><button class="secondary" id="strematch">Match again</button></div></div>`, { wide: true });
  const reload = () => { closeModal(); statementLines(bid, show); };
  b.querySelectorAll("[data-show]").forEach((x) => (x.onclick = () => { closeModal(); statementLines(bid, x.dataset.show); }));
  b.querySelector("#strematch").onclick = async () => { try { const m2 = await api(`/api/accounts/banks/${bid}/match`, { method: "POST" }); toast(`${m2.matched} more matched`); reload(); } catch (e) { toast(e.message, true); } };
  const rec = b.querySelector("#strec");
  if (rec) rec.onclick = async () => { try { const x = await api("/api/accounts/reconcile", { method: "POST", body: { bank_id: bid, statement_date: L.last_date, statement_balance: L.closing_pence / 100, explanation: "" } });
    closeModal(); toast(x.difference_pence ? "Doesn't balance yet. See Reconciliations." : "It balances. Another manager can now sign it off.", !!x.difference_pence); viewAccounts(); } catch (e) { toast(e.message, true); } };
  const line = (id) => r.lines.find((l) => l.id === id);
  b.querySelectorAll("[data-ok]").forEach((x) => (x.onclick = async () => { const l = line(+x.dataset.ok), sg = l.suggestion;
    try { await api(`/api/bank-lines/${l.id}/record`, { method: "POST", body: { kind: sg.kind, matter_id: sg.matter_id, invoice_id: sg.invoice_id || null, description: l.description } }); toast("Recorded"); reload(); } catch (e) { toast(e.message, true); } }));
  b.querySelectorAll("[data-ign]").forEach((x) => (x.onclick = async () => { const why = await askText("Why can this line be left out? (kept on record)"); if (!why) return;
    try { await api(`/api/bank-lines/${x.dataset.ign}/ignore`, { method: "POST", body: { note: why } }); reload(); } catch (e) { toast(e.message, true); } }));
  b.querySelectorAll("[data-rec]").forEach((x) => (x.onclick = async () => {
    const l = line(+x.dataset.rec), into = l.amount_pence > 0;
    const kinds = r.bank.kind === "client" ? (into ? [["client_receipt", "Money received to hold for a client"]] : []) : into ? [["office_receipt", "A client paid our bill"]] : [["office_payment", "Office payment (not client money)"]];
    if (!kinds.length) return toast("Record money paid out of client account from the matter's Client money tab, then press Match again.", true);
    const [ms, acc] = await Promise.all([api("/api/matters"), api("/api/accounts")]);
    const bills = acc.bills.filter((i) => i.status === "issued" && i.kind !== "credit" && i.unpaid > 0);
    const box = x.closest(".stmt-line");
    box.insertAdjacentHTML("afterend", `<form class="row stmt-form" style="padding:8px 4px 12px;gap:8px" data-nomic>
      <div><label>What is it?</label><select name="kind">${kinds.map(([k, t]) => `<option value="${k}">${t}</option>`).join("")}</select></div>
      ${kinds[0][0] === "office_payment" ? "" : `<div style="flex:2"><label>Matter</label><select name="matter_id" required><option value="">Choose…</option>${ms.map((mm) => `<option value="${mm.id}" ${l.suggestion && l.suggestion.matter_id === mm.id ? "selected" : ""}>${esc(mm.client)} · ${esc(mm.ref)}</option>`).join("")}</select></div>`}
      ${kinds[0][0] === "office_receipt" ? `<div style="flex:2"><label>Bill</label><select name="invoice_id" required><option value="">Choose…</option>${bills.map((i) => `<option value="${i.id}" data-m="${i.matter_id}">${esc(i.number)} · ${esc(i.client)} · ${money(i.unpaid)} unpaid</option>`).join("")}</select></div>` : ""}
      <div style="flex:2"><label>Description</label><input name="description" value="${esc(l.description || "")}"></div><div style="flex:0"><label>&nbsp;</label><button>Save</button></div></form>`);
    const f = box.nextElementSibling;
    if (f.invoice_id && f.matter_id) f.invoice_id.onchange = () => { const o = f.invoice_id.selectedOptions[0]; if (o && o.dataset.m) f.matter_id.value = o.dataset.m; };
    f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f));
      try { await api(`/api/bank-lines/${l.id}/record`, { method: "POST", body: { kind: v.kind, matter_id: v.matter_id ? +v.matter_id : null, invoice_id: v.invoice_id ? +v.invoice_id : null, description: v.description } }); toast("Recorded"); reload(); } catch (err) { toast(err.message, true); } };
  }));
}
window.signOff = async (id) => { try { await api(`/api/accounts/reconciliations/${id}/signoff`, { method: "POST" }); toast("Signed off"); viewAccounts(); } catch (e) { toast(e.message, true); } };

async function tabBundles(el, m) {
  const p = await api("/api/bundle-presets");
  el.innerHTML = `<div class="card"><h3>Start a new bundle</h3><form id="bf" class="row" data-nomic>
    <div style="flex:2"><label>Name</label><input name="name" required value="Hearing bundle"></div>
    <div style="flex:2"><label>Which court?</label><select name="preset">${Object.entries(p).map(([k, v]) => `<option value="${k}" ${(m.area === "family") === (k === "family") ? "selected" : ""}>${esc(v.label)}</option>`).join("")}</select></div>
    <div><label>Hearing date</label><input name="hearing_date" type="date"></div><div style="flex:0"><button>Create</button></div></form></div>
  ${m.bundles.length ? `<h2>Bundles</h2><div class="card flush"><table><tr><th>Bundle</th><th>Rules</th><th>Hearing</th></tr>
  ${m.bundles.map((b) => `<tr class="click" data-href="#/bundle/${b.id}"><td>${esc(b.name)}</td><td>${esc(p[b.preset].label)}</td><td>${ukDate(b.hearing_date)}</td></tr>`).join("")}</table></div>`
    : `<p class="muted" style="margin:4px 0 0">No bundles on this matter yet.</p>`}`;
  $("#bf").onsubmit = async (e) => {
    e.preventDefault();
    const v = Object.fromEntries(new FormData(e.target)); v.hearing_date = v.hearing_date || null;
    const r = await api(`/api/matters/${m.id}/bundles`, { method: "POST", body: v }); location.hash = "#/bundle/" + r.id;
  };
}

// ---------- AI ----------
const AI_TASKS = [
  ["matter_summary", "Summarise the whole matter", "The full story from day one: timeline, applications, money, what's outstanding. Uses every document."],
  ["chronology", "Make a chronology", "Every dated event in a table (date, what happened, which document), with conflicts between documents flagged. Saved as a Word document. Tick documents, or none for the whole file."],
  ["evidence_table", "Make an evidence table", "One row per document (e.g. each payslip and bank statement) with the figures side by side, then what doesn't match and which months are missing. Saved as a Word document. Leave the box below empty for payslips and bank statements, or list your own columns."],
  ["summarise", "Summarise a document", "What it is, key facts, deadlines, what to do next."],
  ["email", "Draft an email to the client", "Plain English, explains the document and next steps."],
  ["translate", "Translate into English", "Keeps the layout and flags uncertain words."],
  ["cover_letter", "Draft a cover letter", "To the Home Office or tribunal: requirements, documents relied on, exact financial figures. Tick the documents to use."],
  ["bank_statements", "Explain bank statements", "Every deposit and large withdrawal in a table, ready for you to explain, plus monthly totals."],
  ["complaint_response", "Answer a complaint", "Lists each allegation, finds what the file shows for each, and drafts a reply. Tick the complaint and the relevant emails."],
  ["refusal_review", "Review a refusal letter", "Every reason for refusal, the test, evidence needed, how strong."],
  ["research", "Country information research", "Searches CPINs, CG cases, UNHCR, EUAA, NGO reports."],
  ["skeleton", "Draft a skeleton argument", "First draft for the solicitor to correct and approve."],
  ["ask", "Ask about this matter", "Answers only from the documents you choose."],
];

function oneOffAI(el, m, preset) {
  el.innerHTML = `<div class="warn"><b>Every AI answer is a draft.</b> Check every fact, date and authority before it leaves the office. The client's name, date of birth, Home Office ref and passport number are replaced with placeholders before anything is sent, and each request is logged. Scanned PDFs and photos are sent as images, so their contents are not anonymised.</div>
  <div class="grid"><div class="card"><h3>1. What do you need?</h3>
    <select id="aitask">${AI_TASKS.map(([k, l]) => `<option value="${k}" ${(preset?.task || "summarise") === k ? "selected" : ""}>${l}</option>`).join("")}</select>
    <p class="muted" id="taskhelp"></p></div>
  <div class="card"><h3>2. Which documents?</h3><div style="max-height:320px;overflow:auto">${m.documents.map((d) => `<label style="display:flex;gap:8px;color:var(--ink);font-size:14px"><input type="checkbox" value="${d.id}" class="aidoc" style="width:auto" ${preset?.did === d.id ? "checked" : ""}>${esc(d.filename)} ${d.sensitive ? `<span class="pill lock">Confidential</span>` : ""}</label>`).join("") || `<p class="muted">Upload documents first.</p>`}</div>
  <label>Anything else? (question, instructions, research questions)</label><textarea id="aiextra" placeholder="e.g. Keep the email short; client reads English but prefers simple words."></textarea>
  <p><button id="aigo">Run</button> <span id="aibusy" class="muted"></span></p></div></div>
  <div id="aiout"></div>`;
  const help = () => ($("#taskhelp").textContent = AI_TASKS.find((t) => t[0] === $("#aitask").value)[2]);
  $("#aitask").onchange = help; help();
  $("#aigo").onclick = async () => {
    const task = $("#aitask").value;
    const ids = [...el.querySelectorAll(".aidoc:checked")].map((i) => +i.value);
    if (!ids.length && !["research", "ask", "matter_summary", "cover_letter", "complaint_response", "chronology", "evidence_table"].includes(task)) return toast("Tick at least one document", true);
    $("#aigo").disabled = true; $("#aibusy").textContent = "Working… this can take a minute for long documents.";
    try {
      const r = await api(`/api/matters/${m.id}/ai`, { method: "POST", body: { task, document_ids: ids, extra: $("#aiextra").value } });
      const bad = r.citations.filter((c) => c.status !== "uk_format");
      $("#aiout").innerHTML = `<div class="card"><h3>Draft (saved to the matter's notes${r.word_id ? " and as a Word document in Drafts" : ""})</h3><p class="muted">Cost of this request: about ${r.cost_gbp < 0.01 ? "under 1p" : Math.round(r.cost_gbp * 100) + "p"}${r.word_id ? ` · <a href="/api/documents/${r.word_id}/file?download=1">Open the Word document</a>` : ""}</p>
        ${(r.verified || []).length ? `<div class="${r.verified.every((v) => v.status === "verified") ? "note-ok" : "warn"}"><b>Second check of every case cited</b> (searched the official case law sites). A solicitor must still read each judgment before relying on it.
          <table style="margin-top:8px">${r.verified.map((v) => `<tr><td><span class="pill ${v.status === "verified" ? "good" : "bad"}">${{ verified: "Found and supports it", not_found: "NOT FOUND", wrong_details: "Wrong details", doesnt_support: "Doesn't support the point", unsure: "Unsure", unchecked: "Not checked" }[v.status] || esc(v.status)}</span></td>
            <td>${esc(v.citation)}${v.case_name ? `<div class="muted">${esc(v.case_name)}</div>` : ""}</td><td class="muted">${esc(v.note || "")}</td><td>${/^https:\/\//.test(v.url || "") ? `<a href="${esc(v.url)}" target="_blank" rel="noopener">judgment</a>` : ""}</td></tr>`).join("")}</table></div>` : ""}
        ${r.citations.length ? `<details><summary>Citation format check (${r.citations.length})${bad.length ? `: ${bad.length} don't look like UK citations` : ""}</summary>
          ${r.citations.map((c) => `<div class="cite ${c.status === "uk_format" ? "uk_format" : "bad"}">${c.status === "uk_format" ? "UK format" : c.status === "foreign" ? "FOREIGN, do not use" : "Unrecognised"}: ${esc(c.citation)} · <a href="${c.verify_url}" target="_blank" rel="noopener">search Find Case Law</a></div>`).join("")}</details>` : ""}
        ${["chronology", "evidence_table"].includes(task) ? `<div class="ai-out md">${renderMd(r.text)}</div>` : `<div class="ai-out">${esc(r.text)}</div>`}
        ${r.sources.length ? `<h3 style="margin-top:12px">Sources searched</h3>${r.sources.map((s) => `<div class="cite"><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a></div>`).join("")}` : ""}
        <p><button class="secondary" data-copy-from=".ai-out">Copy</button></p></div>`;
    } catch (e) { toast(e.message, true); }
    $("#aigo").disabled = false; $("#aibusy").textContent = "";
  };
  if ((preset?.autorun || preset?.auto) && ME.ai) $("#aigo").click();
}

// ---------- Agents: hand a whole job on a matter to Vellum ----------
const JOB_STATUS = { planning: ["Planning", ""], plan_ready: ["Plan ready for you", "wait"], running: ["Working", ""], asking: ["Has a question for you", "wait"],
  approving: ["Waiting for your OK", "wait"], done: ["Done", "good"], stopped: ["Stopped", "bad"], failed: ["Couldn't start", "bad"], cancelled: ["Cancelled", ""] };
const jobPill = (s) => { const [l, c] = JOB_STATUS[s] || [s, ""]; return `<span class="pill ${c}">${esc(l)}</span>`; };
const pence = (g) => (g < 0.01 ? "under 1p" : g < 1 ? Math.round(g * 100) + "p" : "£" + g.toFixed(2));
let AGENT_POLL = null, REVIEW_POLL = null;

async function tabAI(el, m) {
  const preset = JSON.parse(sessionStorage.getItem("aiPreset") || "null"); sessionStorage.removeItem("aiPreset");
  const [cat, jobs, reviews] = await Promise.all([api(`/api/agents?matter_id=${m.id}`), api(`/api/matters/${m.id}/agent-jobs`), api(`/api/matters/${m.id}/reviews`)]);
  const sug = cat.agents.filter((a) => a.suggested), more = cat.agents.filter((a) => !a.suggested);
  const tile = (a) => `<button type="button" class="agent-tile" data-agent="${esc(a.key)}"><span class="at-name">${esc(a.name)}${a.own ? ` <span class="pill">${a.shared ? "Ours" : "Mine"}</span>` : ""}</span><span class="at-desc">${esc(a.description)}</span></button>`;
  el.innerHTML = `${cat.ai ? "" : `<div class="warn">AI isn't switched on yet. An administrator adds the AI key in Settings.</div>`}
  <div class="card"><div class="cardhead"><div class="grow"><h3>Hand a job to Vellum</h3><p class="muted">Pick a job. Vellum reads the file and shows you its plan first. Nothing happens until you approve it, you can undo anything it changes, and it never sends anything to anyone.</p></div>
    <button class="secondary small" id="ouragents">Add or change jobs</button></div>
    <div class="agent-grid">${sug.map(tile).join("")}</div>
    ${more.length ? `<details class="more-agents"><summary>More jobs (${more.length})</summary><div class="agent-grid">${more.map(tile).join("")}</div></details>` : ""}
    <label for="agentbrief">Or describe the job in your own words</label>
    <div class="briefrow"><textarea id="agentbrief" rows="2" placeholder="e.g. Go through the letter from the other side dated 3 March, work out what they want and by when, and draft our reply"></textarea><button id="agentgo">Plan it</button></div>
    <p class="muted small">A job usually costs between 10p and £2. Vellum stops and asks before it spends more than £${cat.cap_gbp.toFixed(2)} on one job.</p></div>
  ${jobs.length ? `<div class="card flush"><table><tr><th>Job</th><th>Started by</th><th>When</th><th>Status</th><th class="num">Cost</th></tr>
    ${jobs.map((j) => `<tr class="click" data-href="#/agent/${j.id}"><td>${esc(j.title)}</td><td>${esc(j.user_name)}</td><td class="muted">${ukDate(j.created_at.slice(0, 10))}</td><td>${jobPill(j.status)}</td><td class="num">${pence(j.cost_gbp || 0)}</td></tr>`).join("")}</table></div>` : ""}
  <div class="card"><div class="cardhead"><div class="grow"><h3>Review tables</h3><p class="muted">Ask the same questions of many documents at once: one row per document, one column per question. Every answer shows the words it came from, and Vellum checks those words really are in the document.</p></div>
    <button class="secondary small" id="newreview">New review table</button></div>
    ${reviews.length ? `<table><tr><th>Table</th><th>Documents</th><th>Made by</th><th>Status</th></tr>${reviews.map((r) => `<tr class="click" data-href="#/review/${r.id}"><td>${esc(r.title)}</td><td>${r.documents}</td><td>${esc(r.created_by || "")}</td><td>${r.status === "working" ? `<span class="pill">Filling in</span>` : r.status === "done" ? `<span class="pill good">Ready</span>` : `<span class="pill bad">Stopped</span>`}</td></tr>`).join("")}</table>` : `<p class="muted small">None yet.</p>`}</div>
  <details class="card" id="quickai" ${preset ? "open" : ""}><summary><b>Quick one-off jobs</b> <span class="muted">Summaries, translations, client emails, refusal reviews, skeleton arguments</span></summary><div id="quickbody" style="margin-top:14px"></div></details>`;
  oneOffAI($("#quickbody"), m, preset);
  const start = async (agent, brief) => {
    if (!cat.ai) return toast("AI isn't switched on yet", true);
    try { const r = await api(`/api/matters/${m.id}/agent-jobs`, { method: "POST", body: { agent, brief } }); location.hash = "#/agent/" + r.id; }
    catch (e) { toast(e.message, true); }
  };
  el.querySelectorAll("[data-agent]").forEach((b) => (b.onclick = () => start(b.dataset.agent, "")));
  $("#agentgo").onclick = () => { const t = $("#agentbrief").value.trim(); if (!t) return toast("Say what the job is", true); start(null, t); };
  $("#newreview").onclick = () => newReview(m);
  $("#ouragents").onclick = () => ourAgents(() => tabAI(el, m));
}

function stepIcon(st) {
  return st === "done" ? `<span class="si done" title="Done">✓</span>` : st === "started" ? `<span class="si on" title="Working on it"></span>` : st === "skipped" ? `<span class="si skip" title="Skipped">–</span>` : `<span class="si"></span>`;
}

async function viewAgentJob(id) {
  clearTimeout(AGENT_POLL);
  const here = () => location.hash === "#/agent/" + id;
  const j = await api("/api/agent-jobs/" + id);
  if (!here()) return;
  const first = (ME.name || "").split(" ")[0];
  const live = ["planning", "running"].includes(j.status);
  const w = j.waiting;
  const events = j.events.filter((e) => !["started", "done", "skipped"].includes(e.kind) || e.text);
  const when = (t) => new Date(t.replace(" ", "T") + "Z").toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  let body = "";
  if (j.status === "planning") body = `<div class="card agent-wait"><span class="spin"></span><div><b>Reading the file and writing a plan…</b><div class="muted">This usually takes under a minute. You can leave this page; the plan will be here when you come back.</div></div></div>`;
  else if (j.status === "plan_ready") {
    body = `<div class="card"><h3>The plan</h3><p class="muted">Untick anything you don't want, change the wording, or add a step. Nothing happens until you approve.</p>
      <ol class="planedit">${j.plan.map((s, i) => `<li><label class="pe-on"><input type="checkbox" checked ${j.can_act ? "" : "disabled"}></label><div class="grow"><input class="pe-title" value="${esc(s.title)}" ${j.can_act ? "" : "readonly"}><textarea class="pe-detail" rows="2" ${j.can_act ? "" : "readonly"}>${esc(s.detail)}</textarea></div></li>`).join("")}</ol>
      ${j.can_act ? `<p><button class="secondary small" id="addstep">Add a step</button></p>
      <label for="extra">Anything else it should know?</label><textarea id="extra" rows="2" placeholder="e.g. The client's English is basic, so keep the client letter very simple. Don't contact the other side."></textarea>
      <div class="modepick"><label><input type="radio" name="mode" value="plan" checked> Make the changes in this plan without asking me each time <span class="muted">(you can undo each one afterwards)</span></label>
      <label><input type="radio" name="mode" value="ask"> Ask me before each change</label></div>
      <p class="btnrow"><button id="approve">Approve and start</button><button class="secondary" id="cancel">Cancel</button></p>` : `<p class="muted">Waiting for ${esc(j.user_name)} to approve it.</p>`}</div>`;
  } else {
    let ask = "";
    if (w && w.kind === "question") ask = `<div class="card needsyou"><h3>${esc(first)}, Vellum needs you</h3><p>${esc(w.question)}</p>
      ${j.can_act ? `<div class="btnrow">${(w.options || []).map((o) => `<button class="secondary" data-ans="${esc(o)}">${esc(o)}</button>`).join("")}</div>
      <div class="briefrow" style="margin-top:10px"><input id="ans" placeholder="Or type your answer"><button id="sendans">Send</button></div>` : `<p class="muted">Waiting for ${esc(j.user_name)}.</p>`}</div>`;
    if (w && w.kind === "approve") ask = `<div class="card needsyou"><h3>OK to make ${w.changes.length > 1 ? "these changes" : "this change"}?</h3><ul>${w.changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
      ${j.can_act ? `<p class="btnrow"><button data-dec="once">Approve</button><button class="secondary" data-dec="all">Approve this and the rest</button><button class="secondary" data-dec="no">Skip</button></p>` : ""}</div>`;
    if (w && w.kind === "budget") ask = `<div class="card needsyou"><h3>This job has cost ${pence(w.spent)} so far</h3><p>That's over the limit for one job. Keep going?</p>
      ${j.can_act ? `<p class="btnrow"><button data-bud="1">Keep going</button><button class="secondary" data-bud="0">Stop here</button></p>` : ""}</div>`;
    const res = j.status === "done" ? `<div class="card"><h3>What Vellum found</h3><div class="md">${renderMd(j.summary || "")}</div>
        ${j.next_steps.length ? `<h3 style="margin-top:14px">For you to do</h3><ul class="todo-mini">${j.next_steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}
        ${j.ui.length ? `<p class="btnrow">${j.ui.map((b, i) => `<button class="secondary small" data-ui="${i}">${esc(b.label)}</button>`).join("")}</p>` : ""}</div>` : "";
    const checks = j.checks ? `<div class="${j.checks.every((v) => v.status === "verified") ? "note-ok" : "warn"}"><b>Every case cited was looked up on the official case law sites.</b> A solicitor must still read each judgment before relying on it.
      <table style="margin-top:8px">${j.checks.map((v) => `<tr><td><span class="pill ${v.status === "verified" ? "good" : "bad"}">${{ verified: "Found and supports it", not_found: "NOT FOUND", wrong_details: "Wrong details", doesnt_support: "Doesn't support the point", unsure: "Unsure", unchecked: "Not checked" }[v.status] || esc(v.status)}</span></td><td>${esc(v.citation)}</td><td class="muted">${esc(v.note || "")}</td><td>${/^https:\/\//.test(v.url || "") ? `<a href="${esc(v.url)}" target="_blank" rel="noopener">judgment</a>` : ""}</td></tr>`).join("")}</table></div>` : "";
    const made = j.made.length ? `<div class="card"><h3>Drafts and tables</h3><p class="muted small">Drafts wait in To check until someone has read them.</p><ul class="madelist">${j.made.map((d) => `<li><a href="${d.kind === "review" ? "#/review/" : "#/doc/"}${d.id}">${esc(d.filename)}</a> <span class="muted small">${d.kind === "review" ? "review table" : "draft"}</span></li>`).join("")}</ul></div>` : "";
    const changes = j.changes.length ? `<div class="card"><h3>What it changed</h3><table class="changes">${j.changes.map((c, i) => `<tr><td class="${c.undone ? "undone" : ""}">${esc(c.summary)}${c.undone ? `<div class="muted small">Undone by ${esc(c.undone)}</div>` : ""}</td><td class="muted small" style="white-space:nowrap">${when(c.at.replace("T", " ").slice(0, 19))}</td>
      <td style="width:1%">${!c.undone && j.can_act ? `<button class="link" data-undo="${i}">Undo</button>` : ""}</td></tr>`).join("")}</table></div>` : "";
    body = `${ask}${j.status === "stopped" || j.status === "failed" ? `<div class="warn"><b>${j.status === "failed" ? "It couldn't start." : "It stopped."}</b> ${esc(j.error || "")} ${j.status === "stopped" && j.can_act ? `<button class="small" id="resume" style="margin-left:8px">Carry on</button>` : ""}</div>` : ""}
      ${res}${checks}
      <div class="jobgrid"><div class="card"><h3>Plan</h3><ol class="plansteps">${j.plan.map((s) => `<li class="${s.status || ""}">${stepIcon(s.status)}<div><b>${esc(s.title)}</b><div class="muted small">${esc(s.note || s.detail)}</div></div></li>`).join("")}</ol></div>
      <div class="card"><h3>What it did</h3><div class="eventlog">${events.slice().reverse().map((e) => `<div class="ev ev-${esc(e.kind)}"><span class="muted small">${when(e.at)}</span><span>${esc(e.text)}</span></div>`).join("") || `<p class="muted">Nothing yet.</p>`}</div></div></div>
      ${made}${changes}`;
  }
  app.innerHTML = `<div class="crumb"><a href="#/matters">Matters</a> › <a href="#/matter/${j.matter_id}/ai">${esc(j.matter.ref)} ${esc(j.matter.client)}</a> › Agent</div>
    <div class="mhead jobhead"><div class="grow"><h1>${esc(j.title)}</h1><div class="meta">${jobPill(j.status)}<span>Started by ${esc(j.user_name)}</span><span>${j.model === "careful" ? "Careful legal model" : "Everyday model"}</span><span>Cost so far ${pence(j.cost_gbp || 0)}</span></div></div>
    ${j.can_act && ["running", "asking", "approving"].includes(j.status) ? `<div class="mh-actions"><button class="secondary" id="stopjob">Stop</button></div>` : ""}</div>
    ${live && j.status === "running" ? `<div class="agent-live"><span class="spin"></span><span>${esc((events[events.length - 1] || {}).text || "Working…")}</span></div>` : ""}
    ${body}`;
  const act = async (path, b, msg) => { try { await api(`/api/agent-jobs/${id}/${path}`, { method: "POST", body: b }); if (msg) toast(msg); viewAgentJob(id); } catch (e) { toast(e.message, true); } };
  if ($("#approve")) {
    const ol = $(".planedit");
    $("#addstep").onclick = () => { const li = document.createElement("li"); li.innerHTML = `<label class="pe-on"><input type="checkbox" checked></label><div class="grow"><input class="pe-title" placeholder="What to do"><textarea class="pe-detail" rows="2" placeholder="Details"></textarea></div>`; ol.append(li); li.querySelector(".pe-title").focus(); };
    $("#approve").onclick = () => act("approve", { steps: [...ol.children].map((li) => ({ on: li.querySelector("input[type=checkbox]").checked, title: li.querySelector(".pe-title").value, detail: li.querySelector(".pe-detail").value })),
      extra: $("#extra").value, mode: app.querySelector("input[name=mode]:checked").value }, "Started. You can leave this page; Vellum carries on.");
    $("#cancel").onclick = () => act("stop", {}, "Cancelled");
  }
  app.querySelectorAll("[data-ans]").forEach((b) => (b.onclick = () => act("answer", { answer: b.dataset.ans })));
  if ($("#sendans")) { $("#sendans").onclick = () => act("answer", { answer: $("#ans").value }); $("#ans").onkeydown = (e) => e.key === "Enter" && $("#sendans").click(); }
  app.querySelectorAll("[data-dec]").forEach((b) => (b.onclick = () => act("decide", { decision: b.dataset.dec })));
  app.querySelectorAll("[data-bud]").forEach((b) => (b.onclick = () => act("budget", { go: b.dataset.bud === "1" })));
  app.querySelectorAll("[data-undo]").forEach((b) => (b.onclick = async () => { try { const r = await api(`/api/agent-jobs/${id}/undo/${b.dataset.undo}`, { method: "POST" }); toast("Undone: " + r.undone); viewAgentJob(id); } catch (e) { toast(e.message, true); } }));
  app.querySelectorAll("[data-ui]").forEach((b) => (b.onclick = () => { const x = j.ui[+b.dataset.ui]; const mm = { id: x.matter_id, client: { name: j.matter.client } }; x.do === "chase" ? chaseClient(mm) : updateClient(mm); }));
  if ($("#stopjob")) $("#stopjob").onclick = () => act("stop", {}, "Stopping after the current step");
  if ($("#resume")) $("#resume").onclick = () => act("resume", {}, "Carrying on");
  if (live) AGENT_POLL = setTimeout(() => here() && viewAgentJob(id), 2500);
}

async function ourAgents(after) {
  const defs = await api("/api/agent-defs");
  const body = openModal("Jobs Vellum can do", `<p class="muted">Write down a job your firm does often, the way you'd brief a trainee. It then appears as a job on every matter of that kind. ${ME.role === "admin" ? "Tick “Everyone can use it” to share it with the whole firm." : "It's yours until an administrator shares it with the firm."}</p>
    ${defs.length ? `<table>${defs.map((d) => `<tr><td><b>${esc(d.name)}</b>${d.shared ? ` <span class="pill">Everyone</span>` : ""}<div class="muted small">${esc(d.description || "")}</div></td><td class="muted small">${esc(d.created_by || "")}</td><td style="white-space:nowrap"><button class="link" data-edit="${d.id}">Edit</button> <button class="link danger" data-del="${d.id}">Remove</button></td></tr>`).join("")}</table>` : ""}
    <form id="adf" data-nomic><h3 style="margin-top:14px" id="adfh">New job</h3>
    <label>Name</label><input name="name" required maxlength="80" placeholder="e.g. Spouse visa: check the financial requirement">
    <label>What it does (one line, shown on its tile)</label><input name="description" maxlength="300" placeholder="e.g. Checks payslips, bank statements and the employer letter against Appendix FM-SE">
    <label>Instructions</label><textarea name="instructions" rows="7" required placeholder="Step by step, what should it read, check, draft and add? What does a good result look like?"></textarea>
    <div class="row"><div><label>Offer it on</label><select name="area"><option value="">Every matter</option>${Object.entries(AREA_LABELS).map(([k, v]) => `<option value="${k}">${esc(v)} matters</option>`).join("")}</select></div>
    <div><label class="check"><input type="checkbox" name="careful" checked> Careful legal work (stronger model, costs more)</label>${ME.role === "admin" ? `<label class="check"><input type="checkbox" name="shared"> Everyone can use it</label>` : ""}</div></div>
    <p class="btnrow"><button>Save</button></p></form>`, { wide: true });
  let editing = null;
  const f = body.querySelector("#adf");
  body.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => { const d = defs.find((x) => x.id === +b.dataset.edit); editing = d.id;
    f.name.value = d.name; f.description.value = d.description || ""; f.instructions.value = d.instructions; f.area.value = d.area || ""; f.careful.checked = !!d.careful; if (f.shared) f.shared.checked = !!d.shared;
    body.querySelector("#adfh").textContent = "Change " + d.name; f.name.focus(); }));
  body.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => { if (!await askConfirm("Remove this job? Work it has already done stays on the matters.")) return; await api("/api/agent-defs/" + b.dataset.del, { method: "DELETE" }); closeModal(); after(); }));
  f.onsubmit = async (e) => { e.preventDefault();
    const v = { name: f.name.value, description: f.description.value, instructions: f.instructions.value, area: f.area.value, careful: f.careful.checked, shared: !!(f.shared && f.shared.checked) };
    try { await api("/api/agent-defs" + (editing ? "/" + editing : ""), { method: editing ? "PATCH" : "POST", body: v }); toast("Saved"); closeModal(); after(); } catch (err) { toast(err.message, true); } };
}

// ---------- review tables ----------
async function newReview(m) {
  const presets = await api(`/api/review-presets?matter_id=${m.id}`);
  const folders = [...new Set(m.documents.map((d) => d.category || "Other"))];
  const body = openModal("New review table", `<form id="rvf" data-nomic>
    <label>Start from</label><div class="chiprow">${presets.map((p, i) => `<button type="button" class="chip-btn ${p.suggested ? "" : "dim"}" data-p="${i}">${esc(p.label)}</button>`).join("")}</div>
    <div class="row"><div style="flex:2"><label>Name</label><input name="title" value="Review table" required></div></div>
    <label>Questions: one per line (each becomes a column)</label><textarea name="cols" rows="6" placeholder="Date of the letter&#10;Who sent it&#10;What it asks for&#10;Deadline"></textarea>
    <label>Documents <span class="muted small">(<button type="button" class="link" id="rvall">Tick all</button>${folders.length > 1 ? ` · or a folder: ${folders.map((f) => `<button type="button" class="link" data-fold="${esc(f)}">${esc(f)}</button>`).join(", ")}` : ""})</span></label>
    <div class="doctick">${m.documents.map((d) => `<label><input type="checkbox" value="${d.id}" data-cat="${esc(d.category || "Other")}">${esc(d.filename)} ${d.sensitive ? `<span class="pill lock">Confidential</span>` : ""}</label>`).join("") || `<p class="muted">Upload documents first.</p>`}</div>
    <p class="muted small">Each document is read once for all the questions. Client details are swapped for placeholders before anything is sent. Scans that haven't been typed out yet are sent as pictures.</p>
    <p class="btnrow"><button>Make the table</button></p></form>`, { wide: true });
  const f = body.querySelector("#rvf");
  body.querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => { const p = presets[+b.dataset.p]; f.cols.value = p.columns.join("\n"); f.title.value = p.label; body.querySelectorAll("[data-p]").forEach((x) => x.classList.toggle("on", x === b)); }));
  body.querySelector("#rvall").onclick = () => body.querySelectorAll(".doctick input").forEach((i) => (i.checked = true));
  body.querySelectorAll("[data-fold]").forEach((b) => (b.onclick = () => body.querySelectorAll(".doctick input").forEach((i) => (i.checked = i.dataset.cat === b.dataset.fold))));
  f.onsubmit = async (e) => { e.preventDefault();
    const ids = [...body.querySelectorAll(".doctick input:checked")].map((i) => +i.value);
    const cols = f.cols.value.split("\n").map((x) => x.trim()).filter(Boolean);
    if (!cols.length) return toast("Add at least one question", true);
    if (!ids.length) return toast("Tick at least one document", true);
    try { const r = await api(`/api/matters/${m.id}/reviews`, { method: "POST", body: { title: f.title.value, columns: cols, document_ids: ids } }); closeModal(); location.hash = "#/review/" + r.id; }
    catch (err) { toast(err.message, true); } };
}

async function viewReview(id) {
  clearTimeout(REVIEW_POLL);
  const here = () => location.hash === "#/review/" + id;
  const t = await api("/api/reviews/" + id);
  if (!here()) return;
  const c = t.counts;
  const cellHtml = (x) => {
    if (!x) return `<td class="rv-empty"><span class="muted small">…</span></td>`;
    const marks = (x.checked_at ? `<span class="rv-ok" title="Checked by ${esc(x.checked_by)}">✓</span>` : "") + (x.found === "no" ? `<span class="rv-nf" title="These words weren't found in the document">!</span>` : "") + (x.comment ? `<span class="rv-cm" title="${esc(x.comment)}">✎</span>` : "");
    return `<td class="rv-cell ${x.rag ? "rag-" + x.rag : ""} ${x.answer === "-" ? "rv-dash" : ""}" data-cell="${x.id}"><div class="rv-ans">${esc(x.answer)}</div>${marks ? `<div class="rv-marks">${marks}</div>` : ""}</td>`;
  };
  app.innerHTML = `<div class="full"><div class="crumb"><a href="#/matters">Matters</a> › <a href="#/matter/${t.matter_id}/ai">${esc(t.matter.ref)} ${esc(t.matter.client)}</a> › Review table</div>
  <div class="mhead jobhead"><div class="grow"><h1>${esc(t.title)}</h1><div class="meta"><span>${c.rows} documents</span><span>${t.columns.length} questions</span><span>${c.checked} of ${c.cells} answers checked</span>
    ${c.not_found ? `<span class="owed">${c.not_found} quote${c.not_found > 1 ? "s" : ""} not found: check first</span>` : ""}${c.red ? `<span class="pill bad">${c.red} red</span>` : ""}${c.amber ? `<span class="pill wait">${c.amber} amber</span>` : ""}<span>Cost ${pence(t.cost_gbp || 0)}</span></div></div>
    <div class="mh-actions"><button class="secondary" id="rvask">Ask about this table</button><button class="icon" id="rvmore" title="More"><svg viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="5" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="12" cy="19" r="1.8"/></svg></button></div></div>
  ${t.status === "working" ? `<div class="agent-live"><span class="spin"></span><span>Reading the documents: ${c.rows_done} of ${c.rows} done</span></div>` : ""}
  ${t.error ? `<div class="warn">${esc(t.error)} <button class="small secondary" id="rvfill">Fill the gaps</button></div>` : ""}
  <div id="rvanswer"></div>
  <div class="rv-wrap"><table class="rv"><thead><tr><th class="rv-doc">Document</th>${t.columns.map((q, i) => `<th><div class="rv-q"><span>${esc(q.q)}</span><button class="link" data-rmcol="${i}" title="Remove this question">×</button></div></th>`).join("")}
    <th class="rv-add"><form id="addcol" data-nomic><input name="q" placeholder="Add a question"></form></th></tr></thead>
  <tbody>${t.rows.map((r) => `<tr><td class="rv-doc"><a href="#/doc/${r.document_id}">${esc(r.filename)}</a>${r.status === "failed" ? `<div class="owed small">${esc(r.error || "Couldn't read it")}</div>` : r.status !== "done" ? `<div class="muted small">${r.status === "working" ? "Reading…" : "Waiting"}</div>` : ""}</td>${r.cells.map(cellHtml).join("")}<td></td></tr>`).join("")}</tbody></table></div>
  <p class="muted small">Click an answer to see the words it came from, tick it as checked, or flag it. <span class="rv-nf">!</span> means the quoted words weren't found in the document, so check that answer first.</p></div>`;
  const cells = Object.fromEntries(t.rows.flatMap((r) => r.cells.filter(Boolean).map((x, i) => [x.id, { ...x, row: r }])));
  app.querySelectorAll("[data-cell]").forEach((td) => (td.onclick = () => openCell(t, cells[+td.dataset.cell], () => viewReview(id))));
  app.querySelectorAll("[data-rmcol]").forEach((b) => (b.onclick = async () => { if (!await askConfirm("Remove this question and its answers?")) return; await api(`/api/reviews/${id}/columns/${b.dataset.rmcol}`, { method: "DELETE" }); viewReview(id); }));
  $("#addcol").onsubmit = async (e) => { e.preventDefault(); const q = e.target.q.value.trim(); if (!q) return; try { await api(`/api/reviews/${id}/columns`, { method: "POST", body: { question: q } }); toast("Added. Vellum is answering it for every document."); viewReview(id); } catch (err) { toast(err.message, true); } };
  if ($("#rvfill")) $("#rvfill").onclick = async () => { await api(`/api/reviews/${id}/fill`, { method: "POST" }); viewReview(id); };
  $("#rvask").onclick = () => { $("#rvanswer").innerHTML = `<div class="card"><div class="briefrow"><input id="rvq" placeholder="e.g. Which months are missing? Do the names match on every document?"><button id="rvqgo">Ask</button></div><div id="rvqout"></div></div>`; $("#rvq").focus();
    const go = async () => { const q = $("#rvq").value.trim(); if (!q) return; $("#rvqout").innerHTML = `<p class="muted">Thinking…</p>`;
      try { const r = await api(`/api/reviews/${id}/ask`, { method: "POST", body: { question: q } }); $("#rvqout").innerHTML = `<div class="md" style="margin-top:10px">${renderMd(r.text)}</div><p class="muted small">Cost ${pence(r.cost_gbp)}. From the table only: check the documents before relying on it.</p>`; }
      catch (err) { $("#rvqout").innerHTML = `<p class="owed">${esc(err.message)}</p>`; } };
    $("#rvqgo").onclick = go; $("#rvq").onkeydown = (e) => e.key === "Enter" && go(); };
  $("#rvmore").onclick = (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); showMenu(r.right - 250, r.bottom + 6, [
    { label: "Add more documents…", fn: async () => { const m = await api("/api/matters/" + t.matter_id); const have = new Set(t.rows.map((x) => x.document_id));
      const b = openModal("Add documents", `<div class="doctick">${m.documents.filter((d) => !have.has(d.id)).map((d) => `<label><input type="checkbox" value="${d.id}">${esc(d.filename)}</label>`).join("") || `<p class="muted">Every document is already in the table.</p>`}</div><p><button id="adddocs">Add</button></p>`);
      b.querySelector("#adddocs").onclick = async () => { const ids = [...b.querySelectorAll("input:checked")].map((i) => +i.value); if (!ids.length) return; await api(`/api/reviews/${id}/documents`, { method: "POST", body: { document_ids: ids } }); closeModal(); viewReview(id); }; } },
    { label: "Save to the file as a spreadsheet", fn: async () => { try { const r = await api(`/api/reviews/${id}/save`, { method: "POST" }); toast(`Saved ${r.filename} in Drafts`); } catch (err) { toast(err.message, true); } } },
    { label: "Download as CSV", fn: () => (location.href = `/api/reviews/${id}/export.csv`) },
    "-",
    { label: "Delete this table", fn: async () => { if (!await askConfirm("Delete this review table? The documents stay on the matter.")) return; try { await api("/api/reviews/" + id, { method: "DELETE" }); location.hash = `#/matter/${t.matter_id}/ai`; } catch (err) { toast(err.message, true); } } }]); };
  if (t.status === "working") REVIEW_POLL = setTimeout(() => here() && viewReview(id), 3000);
}

function openCell(t, x, after) {
  const q = t.columns[x.col].q;
  const found = { yes: ["good", "Found word for word in the document"], close: ["good", "Found in the document (nearly word for word)"], no: ["bad", "These words weren't found in the document. Check this answer against the document."],
    scan: ["warn", "From a scan without typed-out text, so Vellum couldn't check the words"], edited: ["", "Typed in by a person"] }[x.found] || null;
  const body = openModal(q, `<div class="muted small"><a href="#/doc/${x.row.document_id}">${esc(x.row.filename)}</a>${x.page ? ` · page ${esc(x.page)}` : ""}</div>
    <label>Answer</label><textarea id="cans" rows="2">${esc(x.answer)}</textarea>
    ${x.quote ? `<blockquote class="rv-quote">“${esc(x.quote)}”</blockquote>` : ""}
    ${found ? `<div class="${found[0] === "bad" ? "warn" : found[0] === "good" ? "note-ok" : "notebox"} small">${found[1]}</div>` : ""}
    <label>Flag</label><div class="ragpick">${["", "green", "amber", "red"].map((r) => `<button type="button" class="chip-btn rag-${r || "none"} ${(x.rag || "") === r ? "on" : ""}" data-rag="${r}">${r ? r[0].toUpperCase() + r.slice(1) : "No flag"}</button>`).join("")}</div>
    <label>Note</label><textarea id="ccom" rows="2" placeholder="e.g. Ask the client about this payment">${esc(x.comment || "")}</textarea>
    <p class="btnrow"><button id="cok">${x.checked_at ? "Save" : "Save and mark as checked"}</button>${x.checked_at ? `<button class="secondary" id="cunok">Mark as not checked</button>` : ""}<a class="btn secondary" href="#/doc/${x.row.document_id}">Open the document</a></p>
    ${x.checked_at ? `<p class="muted small">Checked by ${esc(x.checked_by)}</p>` : ""}`);
  let rag = x.rag || "";
  body.querySelectorAll("[data-rag]").forEach((b) => (b.onclick = () => { rag = b.dataset.rag; body.querySelectorAll("[data-rag]").forEach((y) => y.classList.toggle("on", y === b)); }));
  const save = async (checked) => {
    const v = { rag, comment: body.querySelector("#ccom").value, checked };
    const a = body.querySelector("#cans").value.trim();
    if (a !== x.answer) v.answer = a;
    try { await api("/api/review-cells/" + x.id, { method: "PATCH", body: v }); closeModal(); after(); } catch (e) { toast(e.message, true); }
  };
  body.querySelector("#cok").onclick = () => save(true);
  if (body.querySelector("#cunok")) body.querySelector("#cunok").onclick = () => save(false);
}

async function tabActivity(el, m) {
  const a = await api(`/api/matters/${m.id}/audit`);
  // group repeats ("opened the matter" 12 times in a row) into one line
  const rowsA = [];
  for (const x of a) { const last = rowsA[rowsA.length - 1];
    if (last && last.username === x.username && last.action === x.action && (last.detail || "") === (x.detail || "") && last.at.slice(0, 10) === x.at.slice(0, 10)) { last.n++; last.first = x.at; }
    else rowsA.push({ ...x, n: 1, first: x.at }); }
  const when = (t) => { const d = new Date(t.replace(" ", "T") + "Z"); return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) + ", " + d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }); };
  // plain words for the stored action names; anything not listed reads as its name with spaces
  const WHAT = { agent_started: "AI job started", agent_finished: "AI job finished", agent_approved: "AI job's changes approved", agent_undo: "AI job's change undone",
    agent_change: "AI job made a change", agent_draft: "AI job drafted a document", ai_request: "Sent to AI", ai_intake: "Read by AI when opening the matter",
    accounts_client_receipt: "Client money received", accounts_client_payment: "Client money paid out", accounts_office_receipt: "Office money received",
    accounts_office_payment: "Office money paid out", accounts_transfer: "Money moved between accounts", accounts_reversal: "Accounts entry corrected",
    accounts_client_to_client: "Client money moved to another matter", restricted_opened: "Restricted matter opened", sensitive_document_viewed: "Confidential document viewed" };
  const what = (s) => { if (WHAT[s]) return WHAT[s]; s = s.replaceAll("_", " "); return s.charAt(0).toUpperCase() + s.slice(1); };
  const detail = (s) => (/^[a-z]+(_[a-z]+)+$/.test(s || "") ? what(s) : s);
  el.innerHTML = `<div class="card flush"><p class="muted" style="padding:14px 18px 0;margin:0 0 6px">Who opened, changed, uploaded, viewed confidential documents or sent anything to AI on this matter. Nothing here can be changed or deleted.</p><table><tr><th>When</th><th>Who</th><th>What</th><th>Details</th></tr>
  ${rowsA.map((x) => `<tr><td class="muted" style="white-space:nowrap">${when(x.at)}</td><td>${esc(x.username)}</td><td>${esc(what(x.action))}${x.n > 1 ? ` <span class="muted small">× ${x.n} (from ${when(x.first).split(", ")[1]})</span>` : ""}</td><td class="muted">${esc(detail(x.detail))}</td></tr>`).join("")}</table></div>`;
}

// ---------- bundle builder ----------
async function viewBundle(id) {
  const b = await api("/api/bundles/" + id);
  const m = await api("/api/matters/" + b.matter_id);
  renderBundle(b, m);
}

function renderBundle(b, m) {
  const used = new Set(b.sections.flatMap((s) => s.items.map((i) => i.document_id)));
  const unused = m.documents.filter((d) => !used.has(d.id));
  const cont = b.preset !== "family";
  const nEntries = b.sections.reduce((a, s) => a + 1 + s.items.length, 0);
  let n = 1 + Math.max(1, Math.ceil(nEntries / 30)); // index pages come first and are numbered
  const pageRange = (s, it, k) => { const p = it.pages || 1; let r; if (cont) { r = p > 1 ? `${n}-${n + p - 1}` : `${n}`; n += p; } else { r = p > 1 ? `${s.letter}${k}-${s.letter}${k + p - 1}` : `${s.letter}${k}`; } return [r, p]; };
  const total = b.sections.reduce((a, s) => a + s.items.reduce((x, i) => x + (i.pages || 1), 0), 0);
  app.innerHTML = `<div class="muted"><a href="#/matter/${m.id}/bundles">${esc(m.client.name)} · ${esc(m.title)}</a> › Bundle</div>
  <h1>${esc(b.name)}</h1><div class="sub">${esc(b.preset_label)} · ${b.hearing_date ? "Hearing " + ukDate(b.hearing_date) + " · " : ""}about ${total} pages of documents
   ${b.preset === "family" && total > 350 ? `<span class="owed"> · over the 350-page limit</span>` : ""}</div>
  <div class="card"><div class="cmd"><input id="cmd" placeholder="Type or say what to do, e.g. “add passport to section C” or “move witness statement to the top of B”"><button class="secondary" id="mic" title="Dictate (uses your browser's speech service)" aria-label="Dictate">${ICON.mic}</button><button id="run">Do it</button></div><div id="cmdmsg" class="muted" style="margin-top:6px"></div></div>
  <div class="bundle"><div>
  ${b.sections.map((s) => { let k = 1; return `<div class="section"><div class="head"><span>Section ${s.letter}: <span contenteditable="true" class="sectitle" data-id="${s.id}">${esc(s.title)}</span></span><span class="muted">${s.items.length} docs</span></div>
    <ol data-section="${s.id}">${s.items.map((it) => { const [r, p] = pageRange(s, it, k); k += p; return `<li class="item" draggable="true" data-item="${it.id}">
      <span class="grip">⋮⋮</span><input value="${esc(it.label)}" data-label="${it.id}" title="Name shown in the index"><input type="date" value="${esc(it.doc_date || "")}" data-date="${it.id}" title="Document date"><span class="muted">${r}</span><button class="link" title="Take out" data-call="rmItem" data-a1="${it.id}">✕</button></li>`; }).join("")}</ol></div>`; }).join("")}
  </div><div>
    <div class="card"><p><button id="pdf" style="width:100%">Make the bundle PDF</button></p><div id="rep" class="muted">Index with clickable links, bookmarks and page numbers ${cont ? "in one run (index included), as the tribunal requires" : "per section (A1, B1…), as PD27A requires"}.</div></div>
    <div class="card"><h3>Documents on the matter</h3><p class="muted">Drag into a section.</p><div class="doclist">${unused.map((d) => `<div class="doc" draggable="true" data-doc="${d.id}">${esc(d.filename)} ${d.sensitive ? `<span class="pill lock">Conf.</span>` : ""}</div>`).join("") || `<p class="muted">All documents are in the bundle.</p>`}</div>
    <div class="drop" id="dz" style="margin-top:8px;padding:14px">Drop new files here to upload</div></div>
  </div></div>`;

  const reload = async () => renderBundle(await api("/api/bundles/" + b.id), await api("/api/matters/" + m.id));
  dropZone($("#dz"), async (files) => { await uploadFiles(m.id, files); setTimeout(reload, 400); });

  // typed / spoken commands
  const runCmd = async () => {
    const text = $("#cmd").value.trim(); if (!text) return;
    try { const r = await api(`/api/bundles/${b.id}/command`, { method: "POST", body: { text } }); toast(r.message); reload(); }
    catch (e) { $("#cmdmsg").textContent = e.message; }
  };
  $("#run").onclick = runCmd; $("#cmd").onkeydown = (e) => e.key === "Enter" && runCmd();
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) $("#mic").hidden = true;
  else $("#mic").onclick = () => { const r = new SR(); r.lang = "en-GB"; r.onresult = (e) => { $("#cmd").value = e.results[0][0].transcript; runCmd(); }; r.start(); $("#cmdmsg").textContent = "Listening…"; };

  // drag and drop
  let drag = null;
  app.querySelectorAll("[draggable]").forEach((x) => (x.ondragstart = (e) => { drag = x; e.dataTransfer.effectAllowed = "move"; }));
  app.querySelectorAll("ol[data-section]").forEach((ol) => {
    ol.ondragover = (e) => {
      e.preventDefault(); ol.classList.add("over");
      if (drag?.dataset.item) { const after = [...ol.children].find((c) => e.clientY < c.getBoundingClientRect().top + c.offsetHeight / 2); ol.insertBefore(drag, after || null); }
    };
    ol.ondragleave = () => ol.classList.remove("over");
    ol.ondrop = async (e) => {
      e.preventDefault(); ol.classList.remove("over");
      const sid = +ol.dataset.section;
      if (drag?.dataset.doc) await api(`/api/bundles/${b.id}/items`, { method: "POST", body: { document_id: +drag.dataset.doc, section_id: sid } });
      else if (drag?.dataset.item) await api(`/api/bundles/${b.id}/reorder`, { method: "POST", body: { section_id: sid, item_ids: [...ol.children].map((c) => +c.dataset.item) } });
      drag = null; reload();
    };
  });
  app.querySelectorAll("[data-label]").forEach((i) => (i.onchange = () => api("/api/bundle-items/" + i.dataset.label, { method: "PATCH", body: { label: i.value } })));
  app.querySelectorAll("[data-date]").forEach((i) => (i.onchange = () => api("/api/bundle-items/" + i.dataset.date, { method: "PATCH", body: { doc_date: i.value } })));
  app.querySelectorAll(".sectitle").forEach((s) => (s.onblur = () => api("/api/bundle-sections/" + s.dataset.id, { method: "PATCH", body: { title: s.textContent.trim() } })));
  window.rmItem = async (iid) => { await api("/api/bundle-items/" + iid, { method: "DELETE" }); reload(); };

  $("#pdf").onclick = async () => {
    $("#pdf").disabled = true; $("#rep").textContent = "Building…";
    try {
      const r = await fetch(`/api/bundles/${b.id}/pdf`);
      if (!r.ok) throw new Error((await r.json()).detail);
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const cd = r.headers.get("content-disposition") || "";
      const name = decodeURIComponent((cd.match(/filename\*=UTF-8''([^;]+)/) || [])[1] || "") || (cd.match(/filename="(.+?)"/) || [])[1] || "bundle.pdf";
      $("#rep").innerHTML = `<b>Done:</b> ${esc(r.headers.get("x-bundle-report"))}<br><a href="${url}" target="_blank">Open</a> · <a href="${url}" download="${esc(name)}">Download</a>`;
    } catch (e) { $("#rep").textContent = e.message; }
    $("#pdf").disabled = false;
  };
}

// ---------- find anything ----------
let palResults = [], palSel = 0, palTimer;
function openPalette(q) {
  $("#palette").hidden = false;
  const i = $("#palq"); i.value = q; i.focus();
  palResults = []; $("#palres").innerHTML = "";
  if (q) runPalette(q);
}
function closePalette() { $("#palette").hidden = true; }
async function runPalette(q) {
  if (!q.trim()) { $("#palres").innerHTML = ""; palResults = []; return; }
  try { palResults = await api("/api/search?q=" + encodeURIComponent(q)); } catch { return; }
  palSel = 0; drawPalette();
}
function drawPalette() {
  const q = $("#palq").value.trim();
  if (q && !palResults.some((r) => r.type === "computer")) palResults.push({ type: "computer", q });
  $("#palres").innerHTML = palResults.map((r, i) => r.type === "computer"
    ? `<div class="pal-item pal-pc ${i === palSel ? "sel" : ""}" data-i="${i}"><span class="kind">Computer</span><span><b>Search this computer for “${esc(r.q)}”</b><div class="sub">Files saved on this PC and shared drives, not only in Vellum</div></span></div>`
    : `<div class="pal-item ${i === palSel ? "sel" : ""}" data-i="${i}">
    <span class="kind">${r.type === "matter" ? "Matter" : "Document"}</span>
    <span><b>${esc(r.title)}</b> ${r.sensitive ? `<span class="pill lock">Confidential</span>` : ""}<div class="sub">${esc(r.sub)}</div></span></div>`).join("")
    + (palResults.length === 1 && palResults[0].type === "computer" ? `<div class="pal-item muted">Nothing in Vellum. Try a client's name, a ref, or words from the document.</div>` : "");
  $("#palres").querySelectorAll("[data-i]").forEach((el) => (el.onclick = () => openResult(palResults[+el.dataset.i])));
}
function openResult(r) {
  if (!r) return;
  closePalette();
  if (r.type === "computer") { const mm = location.hash.match(/^#\/matter\/(\d+)/); return searchComputer(r.q, mm ? +mm[1] : null); }
  location.hash = r.type === "matter" ? `#/matter/${r.id}` : `#/doc/${r.id}`;
}
$("#palq").oninput = (e) => { clearTimeout(palTimer); palTimer = setTimeout(() => runPalette(e.target.value), 180); };
$("#palq").onkeydown = (e) => {
  if (e.key === "ArrowDown") { palSel = Math.min(palSel + 1, palResults.length - 1); drawPalette(); e.preventDefault(); }
  if (e.key === "ArrowUp") { palSel = Math.max(palSel - 1, 0); drawPalette(); e.preventDefault(); }
  if (e.key === "Enter") openResult(palResults[palSel]);
  if (e.key === "Escape") closePalette();
};
$("#palette").onclick = (e) => { if (e.target.id === "palette") closePalette(); };
document.addEventListener("keydown", (e) => {
  if (!ME) return;
  const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName) || document.activeElement.isContentEditable;
  if ((e.ctrlKey && (e.key === "k" || e.key === "K")) || (e.key === "/" && !typing)) { e.preventDefault(); openPalette(""); }
});

// Used by the voice app: opening <casebook>/#search=amina%20refusal%20letter
async function voiceSearch(q) {
  history.replaceState(null, "", "#/");
  let res = [];
  try { res = await api("/api/search?q=" + encodeURIComponent(q)); } catch { return; }
  const top = res[0], next = res[1];
  if (top && top.score >= 80 && (!next || top.score - next.score >= 20)) return openResult(top);
  await viewToday();
  openPalette(q);
}

async function viewDoc(id) {
  const d = await api("/api/documents/" + id);
  if (d.sensitive && !await askConfirm("This is a confidential document. Opening it will be recorded in the activity log. Continue?", { ok: "Open" })) return history.back();
  const viewable = /pdf|image|text\/plain/.test(d.mime || "") || /\.(pdf|png|jpe?g|txt)$/i.test(d.filename);
  app.innerHTML = `<div class="muted"><a href="#/matter/${d.matter_id}/documents">${esc(d.client)} · ${esc(d.matter_title)}</a> › Document</div>
  <div class="row" style="align-items:center"><h1 style="flex:3">${esc(d.filename)} ${d.sensitive ? `<span class="pill lock">Confidential</span>` : ""}</h1>
   <div style="flex:1" class="right"><select id="dact" style="width:auto"><option value="">Do something with it…</option><option value="download">Download</option>
   <option value="comply">Do what this order or letter asks</option>
   <option value="summarise">Summarise it</option><option value="email">Write an email to the client about it</option><option value="translate">Translate into English</option>
   <option value="refusal_review">Check a refusal letter</option></select></div></div>
  ${d.summary ? `<div class="card"><b>Summary</b><div class="ai-out" style="max-height:200px">${esc(d.summary)}</div></div>` : ""}
  ${AUDIO_RE.test(d.filename) ? `<div class="card"><audio controls preload="none" style="width:100%" src="/api/documents/${id}/file"></audio>
      <p class="muted">${d.ocr_status === "done" ? "The transcript (and an English translation if it wasn't in English) are saved as separate documents on this matter." : d.ocr_status === "transcribing" ? "Being typed out now. The transcript will appear on the matter's Documents page." : (d.ocr_status || "").startsWith("failed") ? "This couldn't be typed out automatically." : "Waiting to be typed out."}</p></div>`
  : viewable ? `<iframe class="viewer" src="/api/documents/${id}/file"></iframe>`
    : `<div class="card"><p>This type of file can't be shown here. <a href="/api/documents/${id}/file?download=1">Download it</a> to open it in Word.</p>${d.text ? `<div class="ai-out">${esc(d.text)}</div>` : ""}</div>`}`;
  $("#dact").onchange = (e) => docAction(e.target, d.matter_id, id, 0);
}

// ---------- moving from another system ----------
const IMPORT_STEPS = [
  ["matters", "1. Matters", "In your old system, export the list of <b>all matters</b> (open and archived, every member of staff) as a CSV or Excel file. It usually sits under Reports."],
  ["contacts", "2. Client details", "Export your <b>clients' contact details</b> (names, addresses, emails, phone numbers) as CSV or Excel. Do this after step 1 so details join up with the right clients."],
  ["balances", "3. Money owed and client money (optional)", "Export each matter's <b>balances</b> as at today: unpaid bills and client money held, for all matters."],
];
function viewImport() {
  app.innerHTML = `<div class="muted"><a href="#/staff">Settings</a> › Moving from another system</div><h1>Bring your files across</h1>
  <p class="sub">Do the steps in order. Vellum matches the columns for you, whatever your old system calls them. You can run any step again: things already imported are skipped, not doubled.</p>
  ${IMPORT_STEPS.map(([k, t, how]) => `<div class="card" id="imp-${k}"><h3>${t}</h3><p>${how}</p>
    <input type="file" accept=".csv,.xlsx" data-kind="${k}" style="width:auto"><div class="imp-out"></div></div>`).join("")}
  <div class="card"><h3>4. Documents</h3><p>Export each matter's documents into a folder named with the <b>matter number</b> (or the client's name), all inside one main folder. Then choose that main folder here. Vellum puts each file on the right matter.</p>
    <input type="file" id="impdocs" webkitdirectory multiple style="width:auto"><div id="impdocs-out" class="muted"></div></div>`;
  app.querySelectorAll("input[data-kind]").forEach((inp) => (inp.onchange = async () => {
    const kind = inp.dataset.kind, out = inp.nextElementSibling, fd = new FormData();
    fd.append("file", inp.files[0]);
    let p;
    try { p = await api("/api/import/preview?kind=" + kind, { method: "POST", body: fd }); } catch (e) { out.innerHTML = `<p class="owed">${esc(e.message)}</p>`; return; }
    const opts = (sel) => `<option value="">(not in this file)</option>` + p.header.map((h, i) => `<option value="${i}" ${sel === i ? "selected" : ""}>${esc(h)}</option>`).join("");
    out.innerHTML = `<p><b>${p.rows}</b> rows found. Check Vellum has matched the columns correctly:</p>
      <table>${p.targets.map((t) => `<tr><td>${esc(t.label)}${t.required ? " *" : ""}</td><td><select data-key="${t.key}">${opts(p.mapping[t.key])}</select></td>
        <td class="muted">${esc(p.sample[0] && p.mapping[t.key] !== undefined ? p.sample[0][p.mapping[t.key]] : "")}</td></tr>`).join("")}</table>
      <p><button>Import ${p.rows} rows</button></p><div class="res"></div>`;
    out.querySelectorAll("select").forEach((s) => (s.onchange = () => { const td = s.parentNode.nextElementSibling; td.textContent = s.value !== "" && p.sample[0] ? p.sample[0][+s.value] : ""; }));
    out.querySelector("button").onclick = async (e) => {
      const mapping = {}; out.querySelectorAll("select").forEach((s) => (mapping[s.dataset.key] = s.value));
      e.target.disabled = true;
      try {
        const r = await api("/api/import/run", { method: "POST", body: { token: p.token, mapping } });
        out.querySelector(".res").innerHTML = `<p class="paid"><b>Done.</b> Added ${r.added}${r.updated ? `, filled in ${r.updated}` : ""}, skipped ${r.skipped} (already there or blank).</p>${r.problems.map((x) => `<div class="owed">${esc(x)}</div>`).join("")}`;
      } catch (err) { toast(err.message, true); e.target.disabled = false; }
    };
  }));
  $("#impdocs").onchange = async () => {
    const files = [...$("#impdocs").files], out = $("#impdocs-out");
    let saved = 0, unmatched = [];
    for (let i = 0; i < files.length; i += 20) {
      out.textContent = `Saving ${Math.min(i + 20, files.length)} of ${files.length}…`;
      const fd = new FormData();
      files.slice(i, i + 20).forEach((f) => { fd.append("files", f); fd.append("paths", f.webkitRelativePath || f.name); });
      try { const r = await api("/api/import/documents", { method: "POST", body: fd }); saved += r.saved; unmatched = unmatched.concat(r.unmatched); }
      catch (e) { out.textContent = e.message; return; }
    }
    out.innerHTML = `<p class="paid"><b>Saved ${saved} documents.</b> They're being made searchable in the background.</p>` +
      (unmatched.length ? `<p class="owed">${unmatched.length} couldn't be matched to a matter (rename the folder to include the matter number and choose it again):</p><div class="muted">${unmatched.slice(0, 50).map(esc).join("<br>")}</div>` : "");
  };
}

// ---------- file cover sheet (print and stick on the paper file) ----------
async function viewCover(id) {
  const m = await api("/api/matters/" + id), c = m.client;
  const row = (l, v) => `<tr><th style="width:34%;text-transform:none;letter-spacing:0;font-size:13px">${l}</th><td style="font-size:15px">${esc(v || "")}</td></tr>`;
  app.innerHTML = `<div class="noprint mhead" style="align-items:center"><div class="crumb grow"><a href="#/matter/${id}">${esc(c.name)} · ${esc(m.title)}</a> › Cover sheet</div>
      <button data-call="print">Print</button></div>
    <div class="card cover" style="max-width:780px;margin:16px auto;padding:36px 40px">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;border-bottom:3px solid var(--navy);padding-bottom:14px;margin-bottom:18px">
        <div><div style="font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)">${esc(FIRM)} · matter file</div>
          <div style="font-size:34px;font-weight:700;letter-spacing:-.02em;margin-top:4px">${esc(c.name)}</div>
          <div style="font-size:18px;color:var(--ink-2)">${esc(m.title)}</div></div>
        <div style="text-align:right"><div style="font-size:13px;color:var(--muted)">Matter no.</div><div style="font-size:30px;font-weight:700;font-variant-numeric:tabular-nums">${esc(m.ref)}</div></div></div>
      <table>${row("Area", m.area === "family" ? "Family" : m.area === "immigration" ? "Immigration & asylum" : "Other")}${row("Type of matter", m.matter_type || m.title)}
        ${row("Fee earner", m.fee_earner)}${row("Funding", m.funding)}${row("Opened", ukDate(m.created_at.slice(0, 10)))}${row("Status", m.status)}
        ${row("Court / tribunal", m.forum)}${row("Court or appeal ref", m.court_ref)}${row("Home Office ref", c.ho_ref)}
        ${row("Date of birth", ukDate(c.dob))}${row("Nationality", c.nationality)}${row("Language", c.language)}
        ${row("Phone", c.phone)}${row("Email", c.email)}${row("Address", c.address)}${row("Next key date", m.next_date ? ukDate(m.next_date) + (m.next_date_note ? " · " + m.next_date_note : "") : "")}</table>
      <h3 style="margin-top:26px">Key dates and notes</h3>
      ${Array.from({ length: 6 }, () => `<div style="border-bottom:1px solid #cfcac0;height:30px"></div>`).join("")}
      <p class="muted" style="margin-top:18px">Printed ${new Date().toLocaleDateString("en-GB")} from Vellum. Confidential: contains client personal data.</p></div>`;
}

// ---------- phone ----------
async function viewPhone() {
  const p = await api("/api/phone");
  if (!p.url) {
    app.innerHTML = `<h1>Vellum on your phone</h1><div class="card"><p>Phone access isn't switched on yet.</p>
      <p class="muted">${ME.role === "admin" ? `Follow the phone guide, then paste the address into <a href="#/staff">Settings</a>.` : "Ask the office admin to set it up."}</p></div>`;
    return;
  }
  app.innerHTML = `<h1>Vellum on your phone</h1>
  <div class="grid"><div class="card" style="text-align:center"><div class="qr" style="max-width:240px;margin:auto">${p.qr}</div><p><b>${esc(p.url)}</b></p></div>
  <div class="card"><h3>Set it up once</h3><ol>
    ${p.cloud ? "" : `<li>Install the <b>Tailscale</b> app from the App Store or Google Play.</li>
    <li>Open it and sign in with the office Tailscale account the admin gave you. Leave it switched on.</li>`}
    <li>Point your phone's camera at the QR code and open the link.</li>
    <li>Sign in to Vellum with your usual username, password and 6-digit code.</li>
    <li>Add it to your home screen: on iPhone tap <b>Share › Add to Home Screen</b>, on Android tap <b>⋮ › Add to Home screen</b>.</li></ol>
    <p class="muted">${p.cloud ? "Only people with a Vellum username, password and 6-digit code can get in." : "Only phones signed in to the office Tailscale account can open this link."} Nothing is saved on the phone, and you're signed out after 12 hours. If a phone is lost, tell the admin straight away so they can remove it in Tailscale.</p></div></div>`;
}

// ---------- quick actions on a phone (Today, narrow screens only) ----------
const onPhone = () => matchMedia("(max-width: 700px)").matches;
const QUICK = [["note", "File note", "mic"], ["time", "Record time", "clock"], ["call", "Call a client", "phone"], ["scan", "Scan a document", "camera"]];
function phoneQuick() {
  return `<div class="qa">${QUICK.map(([k, l, i]) => `<button class="qa-b" data-qa="${k}">${ICON[i]}<span>${l}</span></button>`).join("")}</div>`;
}
// Which file? The ones you worked on lately first, or type to find any other.
async function pickMatter(title, then) {
  let r; try { r = await api("/api/phone/home"); } catch (e) { return toast(e.message, true); }
  const row = (m) => `<button class="pm-row" data-id="${m.id}"><b>${esc(m.client)}</b><span class="muted">${esc(m.ref)} · ${esc(m.matter_type || m.title || "")}</span></button>`;
  const b = openModal(title, `<input id="pmq" placeholder="Find a client or reference" autocomplete="off"><div class="pm-list" id="pml">${r.matters.map(row).join("") || `<p class="empty-note">Type a name to find the file.</p>`}</div>`);
  let all = r.matters, tt;
  const wire = () => b.querySelectorAll(".pm-row").forEach((x) => (x.onclick = () => { const m = all.find((y) => y.id === +x.dataset.id); closeModal(); then(m); }));
  wire();
  b.querySelector("#pmq").oninput = (e) => { clearTimeout(tt); tt = setTimeout(async () => {
    const q = e.target.value.trim();
    all = q ? (await api("/api/matters?q=" + encodeURIComponent(q))).slice(0, 12).map((x) => ({ ...x, matter_type: x.matter_type || x.title })) : r.matters;
    b.querySelector("#pml").innerHTML = all.map(row).join("") || `<p class="empty-note">No file matches.</p>`; wire();
  }, 200); };
}
// kind: "note" (a file note, time optional), "time" (time only) or "call" (back from a call: note and time)
function phoneNote(m, pre = {}) {
  const kind = pre.kind || "note";
  const b = openModal(`${kind === "time" ? "Record time" : kind === "call" ? "Note the call" : "File note"} · ${m.client}`, `<form id="pnf" data-nomic>
    ${pre.what ? `<p class="muted" style="margin-top:0">${esc(pre.what)}</p>` : ""}
    <div class="qa-lab"><label>${kind === "time" ? "What you did" : "What happened"}</label><button type="button" class="icon qa-mic" id="pnmic" aria-label="Say it">${ICON.mic}</button></div>
    <textarea name="body" rows="6" placeholder="Press the microphone and say it, or type"></textarea>
    <label>Time to record</label><div class="chips" id="pnmins">${[...new Set([...(kind === "time" ? [] : [0]), 6, 12, 18, 30, 60, pre.minutes || 0])].sort((x, y) => x - y).map((n) => `<button type="button" class="chip-btn ${n === (pre.minutes || 0) ? "on" : ""}" data-min="${n}">${n ? n + " min" : "None"}</button>`).join("")}</div>
    <p class="right"><button>Save</button></p></form>`);
  const f = b.querySelector("#pnf"); let mins = pre.minutes || 0;
  b.querySelectorAll("[data-min]").forEach((x) => (x.onclick = () => { mins = +x.dataset.min; b.querySelectorAll("[data-min]").forEach((y) => y.classList.toggle("on", y === x)); }));
  voiceInto(b.querySelector("#pnmic"), (t) => { f.body.value = (f.body.value ? f.body.value + " " : "") + t; });
  f.onsubmit = async (e) => { e.preventDefault(); const text = f.body.value.trim();
    if (!text && !mins) return toast("Say or type the note first", true);
    if (kind === "time" && !text) return toast("Say or type what you did", true);
    const note = kind !== "time" && text;
    try {
      if (note) await api(`/api/matters/${m.id}/notes`, { method: "POST", body: { title: kind === "call" ? "Telephone call with client" : "File note", body: text, kind: "note" } });
      if (mins) await api(`/api/matters/${m.id}/time`, { method: "POST", body: { minutes: mins, description: kind === "call" ? "Telephone call with client" : kind === "time" ? text : "File note: " + text.slice(0, 80) } });
      closeModal(); toast(note && mins ? "Note and time saved" : note ? "Note saved" : "Time saved");
    } catch (err) { toast(err.message, true); } };
}
function phoneScan(m) {
  const inp = document.createElement("input"); inp.type = "file"; inp.accept = "image/*,application/pdf"; inp.capture = "environment"; inp.multiple = true;
  inp.onchange = async () => { if (!inp.files.length) return; const fd = new FormData(); [...inp.files].forEach((f) => fd.append("files", f));
    toast("Uploading…"); try { await api(`/api/matters/${m.id}/documents`, { method: "POST", body: fd }); toast(`Saved to ${m.client}'s file`); } catch (e) { toast(e.message, true); } };
  inp.click();
}
function phoneCall(m) {
  if (!m.phone) return toast(`There's no phone number on ${m.client}'s file`, true);
  sessionStorage.setItem("vCall", JSON.stringify({ id: m.id, client: m.client, at: Date.now() }));
  location.href = "tel:" + m.phone.replace(/[^\d+]/g, "");
}
// Back from a call made from Vellum: offer to note it, with the time it took.
function afterCall() {
  let c; try { c = JSON.parse(sessionStorage.getItem("vCall") || "null"); } catch {}
  if (!c || !ME) return;
  const secs = (Date.now() - c.at) / 1000;
  if (secs < 20) return;
  sessionStorage.removeItem("vCall");
  if (secs > 3 * 3600) return;
  const mins = Math.max(6, Math.ceil(secs / 60 / 6) * 6);
  phoneNote({ id: c.id, client: c.client }, { kind: "call", minutes: mins, what: `You were away about ${Math.round(secs / 60) || 1} minute${Math.round(secs / 60) === 1 ? "" : "s"}. Note what was said, and check the time.` });
}
addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") setTimeout(afterCall, 300); });
function wireQuick(box) {
  box.querySelectorAll("[data-qa]").forEach((x) => (x.onclick = () => {
    const k = x.dataset.qa;
    pickMatter(k === "call" ? "Call which client?" : k === "scan" ? "Scan to which file?" : k === "time" ? "Time on which file?" : "Note on which file?",
      (m) => (k === "call" ? phoneCall(m) : k === "scan" ? phoneScan(m) : phoneNote(m, k === "time" ? { kind: "time", minutes: 6 } : {})));
  }));
}

// ---------- staff & backups (admin only) ----------
const SET_SECS = [["firm", "Your firm"], ["people", "Staff and rates"], ["billing", "Bills and client money"], ["templates", "Letter templates"],
  ["howwework", "How we work"], ["todolists", "Usual to-dos"], ["clientupdates", "Client updates"], ["ai", "AI"], ["technical", "Technical set-up"]];
const SET_OLD = { connections: "technical", backups: "technical", moving: "technical" };
let SET_SEC = "firm";
async function viewStaff(sec) {
  if (sec) SET_SEC = SET_OLD[sec] || sec;
  if (SET_SEC === "howwework") { SET_SEC = "firm"; location.hash = "#/howwework"; return; }
  if (!SET_SECS.some(([k]) => k === SET_SEC)) SET_SEC = "firm";
  const [st, bk, fs, tpls, fields] = await Promise.all([api("/api/staff"), api("/api/admin/backup"), api("/api/admin/settings"), api("/api/templates"), api("/api/templates/fields")]);
  const save = `<div class="set-save"><button>Save changes</button></div>`;
  const S = {
    firm: `<form id="ff" data-nomic>
      <div class="set-card"><h3>The firm</h3><p class="set-sub">Used on invoices, letters and the matter cover sheet.</p>
        <div class="row"><div><label>Firm name</label><input name="firm_name" value="${esc(fs.firm_name || "")}"></div><div><label>SRA number</label><input name="firm_sra" value="${esc(fs.firm_sra)}"></div><div><label>VAT number</label><input name="firm_vat" value="${esc(fs.firm_vat)}"></div></div>
        <div class="row"><div><label>Phone</label><input name="firm_phone" value="${esc(fs.firm_phone || "")}" placeholder="Shown to clients on the portal"></div><div><label>Email</label><input name="firm_email" type="email" value="${esc(fs.firm_email || "")}" placeholder="Shown to clients on the portal"></div></div>
        <label>Address</label><textarea name="firm_address" rows="3">${esc(fs.firm_address)}</textarea>
        <label>Bank details for invoices</label><textarea name="firm_bank" rows="3">${esc(fs.firm_bank)}</textarea></div>
      ${save}</form>`,
    billing: `<form id="ff" data-nomic>
      <div class="set-card"><h3>Bills and files</h3>
        <div class="row"><div><label>Standard hourly rate £ (for anyone without their own)</label><input name="hourly_rate" type="number" step="0.01" value="${esc(fs.hourly_rate)}"></div><div><label>Invoice numbers start after</label><input name="invoice_start" type="number" value="${esc(fs.invoice_start || "1000")}"></div><div><label>Keep closed files for (years)</label><input name="retention_years" type="number" min="1" max="100" value="${esc(fs.retention_years || "6")}"></div></div>
        <div class="row"><div style="flex:2"><label>Who issues bills</label><select name="bills_need_approval"><option value="" ${fs.bills_need_approval === "1" ? "" : "selected"}>Whoever drafts them</option><option value="1" ${fs.bills_need_approval === "1" ? "selected" : ""}>A manager checks and issues every bill</option></select></div><div></div></div></div>
      <div class="set-card"><h3>Client account payments</h3><p class="set-sub">Payments out of client account of this amount or more wait until a second person approves them. Staff payments need an admin; an admin's payment needs anyone else. Use 0 to switch this off.</p>
        <div class="row"><div><label>Second approval for payments of £ or more</label><input name="payment_approval_over" type="number" min="0" step="1" value="${esc(fs.payment_approval_over || "1000")}"></div><div></div></div></div>
      ${save}</form>`,
    people: `<div class="set-card flush"><table><tr><th>Name</th><th>Job title</th><th>Username</th><th class="num">Hourly rate (+VAT)</th><th>Role</th><th>Phone code</th><th></th></tr>
      ${st.map((x) => `<tr><td><b>${esc(x.name)}</b></td><td>${esc(x.job_title || "")}${x.experience ? `<div class="muted small">${esc(x.experience)}</div>` : ""}</td><td class="muted">${esc(x.username)}</td><td class="num">${x.hourly_rate_pence ? money(x.hourly_rate_pence) : `<span class="muted">firm rate</span>`}</td><td>${x.role === "admin" ? "Admin" : "Staff"}</td><td>${x.has_2fa ? `<span class="pill good">Set up</span>` : `<span class="pill">Not yet</span>`}</td>
        <td class="right"><button class="secondary small" data-staff="${x.id}" data-name="${esc(x.name)}">Change</button></td></tr>`).join("")}</table></div>
      <div class="set-card"><h3>Add a member of staff</h3><form id="af">
        <div class="row"><div><label>Name</label><input name="name" required></div><div><label>Job title</label><input name="job_title" placeholder="e.g. Solicitor, Caseworker"></div><div><label>Hourly rate £ (before VAT)</label><input name="hourly_rate" type="number" step="0.01" min="0"></div></div>
        <label>Experience <span class="muted">(shown on the website price page, e.g. "Solicitor, qualified 2009")</span></label><input name="experience">
        <div class="row"><div><label>Username</label><input name="username" required></div><div><label>Starting password (10+ characters)</label><input name="password" required minlength="10"></div><div><label>Role</label><select name="role"><option value="staff">Staff</option><option value="admin">Admin</option></select></div></div>
        <p class="muted">Tell them their username and password in person. The first time they sign in, Vellum walks them through setting up the code on their phone.</p>
        <button>Add</button></form></div>`,
    templates: `<div class="set-card"><p style="margin-top:0">Make a letter in Word as usual, and type fields in double curly brackets where the client's details go, e.g. <b>{{client_name}}</b>. Save it as a .docx and add it here. <a href="/api/templates/sample">Download an example</a>.</p>
        <details><summary>All the fields you can use</summary><table>${Object.entries(fields).map(([k, v]) => `<tr><td><code>{{${k}}}</code></td><td>${esc(v)}</td></tr>`).join("")}</table></details></div>
      ${tpls.length ? `<div class="set-card flush"><table><tr><th>Template</th><th>For</th><th>Added by</th><th></th></tr>${tpls.map((t) => `<tr><td><b>${esc(t.name)}</b></td><td class="muted">${t.area === "immigration" ? "Immigration and asylum" : t.area === "family" ? "Family" : "Any matter"}</td><td class="muted">${esc(t.uploaded_by)}</td><td class="right"><a href="/api/templates/${t.id}/file" download>Download to change</a> · <button class="link" data-call="delTpl" data-a1="${t.id}">Remove</button></td></tr>`).join("")}</table></div>` : ""}
      <div class="set-card"><h3>Add a template</h3><form id="tplf" class="row"><div><label>Template name</label><input name="name" required placeholder="e.g. Client care letter"></div><div><label>Word file (.docx)</label><input name="file" type="file" accept=".docx" required></div><div style="flex:0"><button>Add template</button></div></form></div>`,
    technical: `<p class="set-sub" style="margin-top:-6px">For whoever looks after Vellum's set-up. Day-to-day work never needs this page.</p><form id="ff" data-nomic>
      <div class="set-card"><h3>Signing in</h3><p class="set-sub">Everyone signs in with a password and a 6-digit code from their phone, and must sign in again at least every 12 hours.</p>
        <div class="row"><div><label>Sign out after this many minutes without use</label><input name="idle_minutes" type="number" min="5" max="480" value="${esc(fs.idle_minutes || "60")}"></div><div></div></div></div>
      ${save}</form><div class="set-card"><h3>Health check</h3><div class="health"><div><i class="${bk.ocr ? "hc-ok" : "hc-warn"}"></i>Reading scanned documents<b>${bk.ocr ? "Working" : "Not installed"}</b></div><div><i class="${bk.ai ? "hc-ok" : "hc-warn"}"></i>AI<b>${bk.ai ? "On" : "Off: add the key below"}</b></div><div><i class="${bk.voice ? "hc-ok" : "hc-warn"}"></i>Speaking and voice notes<b>${bk.voice ? "Working" : "Not installed"}</b></div><div><i class="${fs.address_api_key ? "hc-ok" : "hc-warn"}"></i>Address lookup<b>${fs.address_api_key ? "Full addresses" : "Postcodes only"}</b></div><div><i class="${bk.last_age_hours != null && bk.last_age_hours < 36 ? "hc-ok" : "hc-warn"}"></i>Backups<b>${bk.last_age_hours == null ? "None yet: press Back up now" : bk.last_age_hours < 36 ? "Up to date" : `Last one ${Math.round(bk.last_age_hours / 24)} days ago`}</b></div></div></div>
      <div class="set-card" id="probcard"></div>
      <div class="set-card"><h3>AI</h3><p class="set-sub">The firm's key from console.anthropic.com. Vellum shows what each AI job costs.</p>
        <p>What the AI costs each month, and the firm's monthly AI budget, are in <a href="#/staff/ai">Settings › AI</a>.</p>
        <form id="kf" class="row"><div><label>AI key</label><input name="key" type="password" placeholder="${bk.ai ? "Saved. Paste a new one to replace it" : "sk-ant-…"}"></div><div style="flex:0"><button>Save</button></div></form></div>
      <div class="set-card"><h3>Address lookup</h3><p class="set-sub">Type part of an address in any address box and pick it from the list. Without a key, Vellum completes the postcode only. With an <a href="https://ideal-postcodes.co.uk" target="_blank" rel="noopener">Ideal Postcodes</a> key it finds full Royal Mail addresses. Searching is free; each address you pick uses one credit (about 4p). Only the words typed in the box are sent.</p>
        <form id="adf" class="row" data-nomic><div><label>Ideal Postcodes API key</label><input name="address_api_key" type="password" placeholder="${fs.address_api_key ? "Saved. Paste a new one to replace it" : "ak_…"}"></div><div style="flex:0"><button>Save</button></div></form></div>
      <div class="set-card"><h3>Use Vellum from Claude</h3><p>Lets everyone ask Claude (the firm's Claude Team account, on the web, desktop or phone) things like <i>"what's on my to-do list?"</i> or <i>"find the Home Office letter for Amina and summarise it"</i>. Each person signs in with their own Vellum password and code, and everything is in the activity log.</p>
        <p><b>Set up once (Claude Team owner):</b> in Claude go to <b>Settings › Connectors › Add custom connector</b>, name it Vellum, and paste this address:</p><input readonly id="mcpurl" data-select>
        <p class="muted small">Vellum must be on its web address (the cloud set-up) for Claude to reach it. Then each person clicks <b>Connect</b> next to Vellum in Claude and signs in.</p></div>
      <div class="set-card"><h3>Vellum app for Windows</h3>${DESK
        ? `<p>This computer has the Vellum app (version ${esc(DESK.version)}), connected to <b>${esc(DESK.server)}</b>. It updates itself when it's closed.</p>
        <p><button class="secondary" id="deskaddr">Change Vellum's address</button> <button class="secondary" id="deskupd">Check for updates</button></p>`
        : `<p>Vellum in its own window, with its own taskbar icon, a notice when a new alert comes in, and search of that computer's files built in. It keeps itself up to date.</p>
        <ol class="muted" style="padding-left:18px"><li>On each computer, signed in as the person who uses it, download the app and double-click it. No administrator is needed.</li><li>When it asks for Vellum's address, type <b>${esc(location.host)}</b>.</li></ol>
        <a class="btn secondary" href="/desktop/Vellum-Setup.exe">Download the Vellum app</a>`}</div>
      <div class="set-card"><h3>Computer search</h3><p>Lets Vellum find files saved on each computer (Desktop, Documents, Downloads, OneDrive, Pictures) as well as in Vellum: search, then choose <b>Search this computer</b>. Files stay where they are unless someone adds one to a matter.</p>
        <p class="muted">The Vellum app for Windows does this by itself. Computers that use Vellum in a browser instead need the small search helper: download it there, signed in as the person who uses it, and double-click it.</p>
        <a class="btn secondary" href="/finder/install-computer-search.cmd">Download the search helper (browser only)</a>
        <form id="frf" data-nomic style="margin-top:12px"><label>Shared drives to search as well (one per line, e.g. S:\Clients)</label><textarea name="finder_roots" rows="2" placeholder="S:\Clients">${esc(fs.finder_roots || "")}</textarea><p class="right"><button>Save</button></p></form></div>
      <div class="set-card"><h3>Word add-in</h3><p>Puts <b>Save to Vellum</b> on Word's Home tab, so a letter is saved straight to its matter (and time recorded, which is required on family matters).</p>
        <ol class="muted" style="padding-left:18px"><li>On each office computer, download the installer below and double-click it.</li><li>Close Word completely and open it again.</li><li>Press <b>Save to Vellum</b> on the Home tab and sign in once.</li></ol>
        <a class="btn secondary" href="/office/install-word-addin.cmd">Download the Word add-in installer</a></div>`,
    backups: `<div class="set-card"><h3>Backups</h3><p>Last backup: <b>${esc(bk.last || "none yet")}</b></p><p class="muted">Saved to ${esc(bk.folder)}. A new backup is made every night.</p><button id="bk" class="secondary">Back up now</button>
        <details id="restorebox"><summary>Put back an earlier backup</summary><p class="muted small">Use this if something has gone badly wrong, for example a lot of work deleted by mistake. Everything goes back to how it was when that backup was made. A backup of the data as it is now is made first, so this can be undone. Everyone has to sign in again afterwards.</p><div id="restorelist"><p class="muted">Loading…</p></div></details></div>
      <div class="set-card" id="exportcard"></div>
      ${bk.cloud ? `<div class="set-card"><h3>Updates</h3><p>This is version <b>${esc(bk.version)}</b>. Vellum runs in a UK data centre and updates itself at 3am when there's a new version.</p>${bk.update_last ? `<p class="muted">Last check: ${esc(bk.update_last)}</p>` : ""}</div>`
      : `<div class="set-card"><h3>Updates</h3><p>This is version <b>${esc(bk.version)}</b>${bk.code_when ? `, with changes up to ${esc(bk.code_when)}` : ""}. Updates install themselves at night (or just after this PC is switched on), never during office hours. Only this PC needs updating: the other computers and phones use it.</p>
        ${bk.update_last ? `<p class="muted">Last check: ${esc(bk.update_last)}</p>` : ""}
        <form id="uf"><label class="check"><input type="checkbox" name="auto" ${bk.auto_update ? "checked" : ""}> Install updates automatically</label>
        <div class="row"><div><label>GitHub access token (only needed if the code is kept private)</label><input name="token" type="password" placeholder="${bk.update_token ? "Saved. Paste a new one to replace it" : "github_pat_…"}"></div><div style="flex:0"><button>Save</button></div></div></form></div>
      <div class="set-card"><h3>Phone access (Tailscale)</h3>
        <p>Once Tailscale is set up on this PC (see the guide), paste the private address it gives you here. Staff then scan a QR code on the <a href="#/phone">On your phone</a> page.</p>
        <form id="pf" class="row"><div><label>Phone address</label><input name="phone_url" placeholder="https://casebook-pc.tail1234.ts.net" value="${esc(fs.phone_url)}"></div><div style="flex:0"><button>Save</button></div></form></div>`}`,
    clientupdates: `<div id="cubox"><p class="muted">Loading…</p></div>`,
    todolists: `<div id="tlbox"><p class="muted">Loading…</p></div>`,
    ai: ((s) => `<div class="set-card"><h3>This month</h3>
        <p>${s.this_month_calls ? `The AI has cost about <b>${money(Math.round((s.this_month || 0) * 100))}</b>${s.budget ? ` of the <b>${money(Math.round(s.budget * 100))}</b> monthly budget` : ""} so far <span class="muted">(${s.this_month_calls === 1 ? "1 AI request" : s.this_month_calls + " AI requests"}${s.last_month ? `; last month about ${money(Math.round(s.last_month * 100))}` : ""})</span>`
          : `No AI used yet this month.${s.budget ? ` The monthly budget is <b>${money(Math.round(s.budget * 100))}</b>.` : ""}${s.last_month ? ` <span class="muted">Last month about ${money(Math.round(s.last_month * 100))}.</span>` : ""}`}</p>
        ${s.used_up ? `<p class="bad-text"><b>The budget for this month is used up.</b> The AI jobs that run by themselves are paused until the 1st${s.paused ? ` (${s.paused} paused so far)` : ""}: updating case summaries, finding dates in new documents (whoever runs the file gets a to-do to check each one instead), checking payslips and statements, and summarising voice notes. Anything someone asks the AI for still runs.</p>` : ""}
        <p class="muted small">These are estimates from the AI's published prices, in pounds. The bill at console.anthropic.com is the final word.</p></div>
      <div class="set-card"><h3>Monthly AI budget</h3><p class="set-sub">Once ${esc(FIRM || "the firm")} has spent this much on AI in a month, the AI jobs that run by themselves stop until the 1st of the next month, and admins are told on Today. Anything a person asks the AI for still runs, with a note that the budget is used up. Use 0 for no budget.</p>
        <form id="abf" class="row" data-nomic><div><label>Monthly AI budget (£)</label><input name="ai_budget_gbp" type="number" min="0" step="1" value="${esc(s.budget ?? 150)}"></div><div style="flex:0"><button>Save</button></div></form></div>
      <div class="set-card"><h3>Speed</h3><p class="set-sub">When someone is waiting for a case summary or a draft from a matter's AI help, the AI can write up to two and a half times faster. Those answers cost about twice as much. Work that runs by itself, and Ask Vellum's everyday answers, always go at normal speed.</p>
        <label class="check"><input type="checkbox" id="aifast" ${s.fast !== false ? "checked" : ""}> Faster answers when someone is waiting</label></div>`)(bk.ai_spend || {}),
    moving: `<div class="set-card"><h3>Bring everything across from your old system</h3><p>Matters, clients, balances and documents, from your old system's export. Nothing in the old system is changed.</p><a class="btn" href="#/import">Start bringing files across</a></div>`,
  };
  const title = SET_SECS.find(([k]) => k === SET_SEC)[1];
  app.innerHTML = `<div class="set">
    <aside class="set-nav"><h1>Settings</h1>${SET_SECS.map(([k, l]) => `<a href="${k === "howwework" ? "#/howwework" : "#/staff/" + k}" class="${k === SET_SEC ? "on" : ""}">${l}</a>`).join("")}</aside>
    <section class="set-main"><h2>${title}</h2>${SET_SEC === "technical" ? S.technical + S.backups + S.moving : S[SET_SEC]}</section></div>`;
  const on = (id, ev, fn) => { const el = $("#" + id); if (el) el[ev] = fn; };
  on("deskaddr", "onclick", () => DESK.changeAddress());       // desktop app only
  on("deskupd", "onclick", () => DESK.checkUpdates());
  on("ff", "onsubmit", async (e) => { e.preventDefault(); try { await api("/api/admin/settings", { method: "POST", body: Object.fromEntries(new FormData(e.target)) }); toast("Saved"); } catch (err) { toast(err.message, true); } });
  on("frf", "onsubmit", async (e) => { e.preventDefault();
    try { await api("/api/admin/settings", { method: "POST", body: { finder_roots: e.target.finder_roots.value.trim() } }); toast("Saved. Computer search will look in those folders too."); } catch (err) { toast(err.message, true); } });
  on("abf", "onsubmit", async (e) => { e.preventDefault();
    try { await api("/api/admin/settings", { method: "POST", body: { ai_budget_gbp: e.target.ai_budget_gbp.value.trim() } }); toast("Saved. The monthly AI budget has been changed."); viewStaff(); } catch (err) { toast(err.message, true); } });
  on("aifast", "onchange", async (e) => { const yes = e.target.checked;
    try { await api("/api/admin/settings", { method: "POST", body: { ai_fast: yes ? "1" : "0" } }); toast(yes ? "Saved. Answers someone is waiting for are written at fast speed." : "Saved. The AI now always writes at normal speed."); }
    catch (err) { toast(err.message, true); e.target.checked = !yes; } });
  on("adf", "onsubmit", async (e) => { e.preventDefault(); const v = e.target.address_api_key.value.trim(); if (!v) return toast("Paste the key first", true);
    try { await api("/api/admin/settings", { method: "POST", body: { address_api_key: v } }); toast("Saved. Address boxes now find full addresses."); viewStaff(); } catch (err) { toast(err.message, true); } });
  on("uf", "onsubmit", async (e) => { e.preventDefault(); const body = { auto_update: e.target.auto.checked }; if (e.target.token.value) body.token = e.target.token.value;
    try { await api("/api/admin/updates", { method: "POST", body }); toast("Saved"); viewStaff(); } catch (err) { toast(err.message, true); } });
  on("pf", "onsubmit", async (e) => { e.preventDefault(); try { await api("/api/admin/settings", { method: "POST", body: { phone_url: e.target.phone_url.value } }); toast("Saved"); viewStaff(); } catch (err) { toast(err.message, true); } });
  on("tplf", "onsubmit", async (e) => { e.preventDefault(); try { const r = await api("/api/templates", { method: "POST", body: new FormData(e.target) });
    toast(r.unknown.length ? `Added, but these fields aren't recognised: ${r.unknown.join(", ")}` : `Added (${r.fields.length} fields)`, !!r.unknown.length); viewStaff(); } catch (err) { toast(err.message, true); } });
  on("kf", "onsubmit", async (e) => { e.preventDefault(); try { const r = await api("/api/admin/ai-key", { method: "POST", body: { key: e.target.key.value } }); ME.ai = r.ai; toast(r.ai ? "AI switched on" : "AI switched off"); viewStaff(); } catch (err) { toast(err.message, true); } });
  if ($("#cubox")) clientUpdateSettings($("#cubox"));
  if ($("#tlbox")) todoListSettings($("#tlbox"));
  if ($("#exportcard")) exportCard($("#exportcard"));
  if ($("#probcard")) problemsCard($("#probcard"));
  if ($("#restorebox")) $("#restorebox").ontoggle = () => $("#restorebox").open && restoreList($("#restorelist"));
  if ($("#mcpurl")) api("/api/claude-connector").then((r) => { if ($("#mcpurl")) $("#mcpurl").value = r.url; });
  on("bk", "onclick", async () => { $("#bk").disabled = true; try { const r = await api("/api/admin/backup", { method: "POST" }); toast("Backed up: " + r.file); viewStaff(); } catch (e) { toast(e.message, true); } });
  on("af", "onsubmit", async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(e.target)); v.hourly_rate = v.hourly_rate ? +v.hourly_rate : null; try { await api("/api/staff", { method: "POST", body: v }); toast("Added"); viewStaff(); } catch (err) { toast(err.message, true); } });
  app.querySelectorAll("[data-staff]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); const r = b.getBoundingClientRect(); const id = +b.dataset.staff, name = b.dataset.name;
    const act = (a) => () => staffAction({ value: a }, id, name);
    showMenu(r.right - 220, r.bottom + 4, [{ label: "Change hourly rate", fn: act("rate") }, { label: "Change job title", fn: act("title") }, { label: "Change experience (price page)", fn: act("exp") }, { label: "Set a new password", fn: act("pw") }, { label: "New phone (redo the code)", fn: act("2fa") }, "-", { label: "Remove", danger: true, fn: act("rm") }]); }));
}
window.delTpl = async (id) => { if (await askConfirm("Remove this template?")) { await api("/api/templates/" + id, { method: "DELETE" }); viewStaff(); } };
window.staffAction = async (sel, id, name) => {
  const a = sel.value; sel.value = "";
  try {
    if (a === "rate") { const r = await askText(`${name}'s hourly rate in £, before VAT (leave empty to use the firm's standard rate):`); if (r !== null) await api(`/api/staff/${id}/reset`, { method: "POST", body: { hourly_rate: r.trim() ? +r.replace(/[£,]/g, "") : null } }); }
    if (a === "title") { const t = await askText(`${name}'s job title:`); if (t !== null) await api(`/api/staff/${id}/reset`, { method: "POST", body: { job_title: t } }); }
    if (a === "exp") { const t = await askText(`${name}'s experience, as it should appear on the website price page (e.g. "Solicitor, qualified 2009. 15 years' immigration experience."):`); if (t !== null) await api(`/api/staff/${id}/reset`, { method: "POST", body: { experience: t } }); }
    if (a === "pw") { const pw = await askText(`New password for ${name} (10+ characters):`, "", { type: "password", ok: "Set password" }); if (pw) await api(`/api/staff/${id}/reset`, { method: "POST", body: { password: pw } }); }
    if (a === "2fa" && await askConfirm(`${name} will set up the phone code again next time they sign in. Continue?`, { ok: "Reset" })) await api(`/api/staff/${id}/reset`, { method: "POST", body: { reset_2fa: true } });
    if (a === "rm" && await askConfirm(`Remove ${name}? They won't be able to sign in.`)) await api(`/api/staff/${id}`, { method: "DELETE" });
    if (a) { toast("Done"); viewStaff(); }
  } catch (e) { toast(e.message, true); }
};

// ---------- keeping clients informed: stages, client updates and document chasers ----------
// Vellum drafts every message; staff check it and send it themselves. Nothing is sent automatically.
function waNumber(p) {
  let d = String(p || "").replace(/[^\d+]/g, "");
  if (d.startsWith("+")) d = d.slice(1); else if (d.startsWith("00")) d = d.slice(2); else if (d.startsWith("0")) d = "44" + d.slice(1);
  return d.length >= 10 ? d : "";
}
const daysAgo = (n) => (n <= 0 ? "today" : n === 1 ? "yesterday" : `${n} days ago`);
const timesWord = (n) => (n === 1 ? "once" : n === 2 ? "twice" : `${n} times`);

function sendToClient(m, draft, { kind = "update", stage = "", needIds = [], title = "Tell the client" } = {}) {
  const c = m.client || {};
  const email = draft.email ?? c.email, phone = draft.phone ?? c.phone, lang = draft.language ?? c.language;
  const wa = waNumber(phone);
  const b = openModal(title, `<form class="form" id="sf" data-nomic>
    <div class="row"><div><label>To</label><input name="to" value="${esc(email || "")}" placeholder="The client's email address"></div>
      ${phone ? `<div style="flex:0 0 230px"><label>Mobile</label><input value="${esc(phone)}" readonly></div>` : ""}</div>
    <label>Subject</label><input name="subject" value="${esc(draft.subject)}">
    <label>Message <span class="muted">(change anything you like)</span></label><textarea name="body" rows="14">${esc(draft.body)}</textarea>
    ${lang && !/^english/i.test(lang) ? `<div class="notebox small sf-lang"><span class="grow">${esc((c.name || "The client").split(" ")[0])} speaks ${esc(lang)}.</span><button type="button" class="secondary" id="sftr">Add a ${esc(lang)} version</button></div>` : ""}
    <div class="modal-foot sf-foot"><button type="button" class="link" id="sfother">I told them another way</button><span class="grow"></span>
      <button type="button" class="secondary" id="sfcopy">Copy</button>
      ${wa ? `<button type="button" class="secondary" id="sfwa">WhatsApp</button>` : ""}
      <button id="sfmail">Open in Outlook</button></div>
    <p class="muted small" style="margin:10px 0 0">Nothing is sent automatically. Outlook or WhatsApp opens with the message ready for you to check and send.</p></form>`, { wide: true });
  const f = b.querySelector("#sf");
  const done = async (channel, msg) => {
    try { await api(`/api/matters/${m.id}/client-update/sent`, { method: "POST", body: { kind, channel, stage, need_ids: needIds, summary: f.subject.value } }); } catch (e) { toast(e.message, true); }
    closeModal(); toast(msg); route();
  };
  f.onsubmit = async (e) => {
    e.preventDefault();
    const to = f.to.value.split(/[,;]/).map((x) => x.trim()).filter((x) => x.includes("@"));
    if (!to.length) return toast("Add the client's email address, or use WhatsApp", true);
    try { await downloadPost(`/api/matters/${m.id}/email.eml`, { to, subject: f.subject.value, body: f.body.value, document_ids: [] }, "Message to client.eml"); }
    catch (err) { return toast(err.message, true); }
    done("email", "Opening in Outlook. Once sent, it files itself to this matter.");
  };
  if (b.querySelector("#sfwa")) b.querySelector("#sfwa").onclick = () => {
    window.open(`https://wa.me/${wa}?text=${encodeURIComponent(f.body.value)}`, "_blank", "noopener");
    done("whatsapp", "WhatsApp opened with the message. Press send there.");
  };
  b.querySelector("#sfcopy").onclick = async () => { try { await navigator.clipboard.writeText(f.body.value); toast("Copied. Paste it into a text, letter or WhatsApp."); } catch { f.body.select(); document.execCommand("copy"); toast("Copied"); } };
  b.querySelector("#sfother").onclick = () => done("phone", "Recorded. The client has been told.");
  if (b.querySelector("#sftr")) b.querySelector("#sftr").onclick = async (e) => {
    e.target.disabled = true; e.target.textContent = "Translating…";
    try {
      const r = await api(`/api/matters/${m.id}/email-ai`, { method: "POST", body: { to: ["the client"], subject: f.subject.value, body: "", document_ids: [],
        brief: `Send the client exactly this message, written in ${lang} first and then in English underneath. Keep the meaning exactly the same and add nothing:\n\n${f.body.value}` } });
      f.body.value = r.body; toast(`Translated (about £${r.cost_gbp.toFixed(2)}). Ask a ${lang} speaker to check anything important.`);
    } catch (err) { toast(err.message, true); }
    e.target.disabled = false; e.target.textContent = `Add a ${lang} version`;
  };
}

async function updateClient(m, stage = "") {
  try { const d = await api(`/api/matters/${m.id}/client-update${stage ? "?stage=" + encodeURIComponent(stage) : ""}`); sendToClient(m, d, { kind: "update", stage: d.stage, title: `Update ${(m.client.name || "the client").split(" ")[0]}` }); }
  catch (e) { toast(e.message, true); }
}
async function chaseClient(m) {
  try { const d = await api(`/api/matters/${m.id}/chaser`); sendToClient(m, d, { kind: "chaser", needIds: d.need_ids, title: "Chase the client for documents" }); }
  catch (e) { toast(e.message, true); }
}

function progressStrip(m) {
  const p = m.progress;
  if (!p || !p.stages.length) return "";
  const i = p.index;
  return `<section class="prog">
    <ol class="prog-steps">${p.stages.map((s, k) => `<li class="${k < i ? "done" : k === i ? "cur" : ""}"><button type="button" data-stage="${esc(s)}" title="${k === i ? "Current stage" : "Move to this stage"}">
      <span class="dot">${k < i ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5 9-10"/></svg>` : ""}</span><span class="lbl">${esc(s)}</span></button></li>`).join("")}</ol>
    <div class="prog-side"><div class="small ${p.update_due ? "owed" : "muted"}">${p.last_update_at ? `Client last updated ${daysAgo(p.days_since_update)}` : "No update sent to the client yet"}</div>
      <button class="secondary" id="sendupd">Update the client</button></div></section>`;
}

// ---------- client portal and e-signature ----------
const PORTAL_PIN = {};   // the PIN is shown once, kept here only while this page is open
const firstName = (m) => ((m.client && m.client.name) || "the client").split(" ")[0];

function portalSection(m) {
  const p = m.portal || { shared: [], signatures: [] }, l = p.link;
  const fresh = PORTAL_PIN[m.id] && Date.now() - PORTAL_PIN[m.id].at < 30 * 60e3 ? PORTAL_PIN[m.id] : null;
  const st = { waiting: ["", "Waiting"], signed: ["good", "Signed"], declined: ["bad", "Didn't sign"], cancelled: ["", "Cancelled"] };
  const sigs = (p.signatures || []).filter((s) => s.status !== "cancelled" || Date.now() - new Date(s.requested_at.replace(" ", "T") + "Z") < 7 * 864e5);
  return `<section class="dsec portal-sec"><header><h4>Client portal</h4>${l ? `<button class="dots" id="portalmenu" aria-label="More">${ICON.more}</button>` : ""}</header>
    ${fresh ? `<div class="pinbox"><div class="small"><b>Give ${esc(firstName(m))} this PIN by phone or text.</b> Never in the same email as the link.</div>
      <div class="pinrow"><span class="pinnum">${esc(fresh.pin.slice(0, 3))} ${esc(fresh.pin.slice(3))}</span><button class="secondary small" data-copy="${esc(fresh.pin)}">Copy PIN</button>
      ${fresh.url ? `<button class="secondary small" data-copy="${esc(fresh.url)}">Copy link</button>` : ""}</div>
      ${fresh.online === false ? `<div class="small warn-t">Vellum isn't on the internet yet, so the link only opens inside the office.</div>` : ""}
      <div class="small muted">Shown only now. If it's lost, make a new PIN. <button class="link small" id="pindone">Done</button></div></div>` : ""}
    ${!l ? `<p class="muted small" style="margin:2px 0 8px">Let ${esc(firstName(m))} follow the case, send what you've asked for and sign papers online, with a private link and a PIN.</p>
        <button class="secondary wide" id="portalon">Set up the client portal</button>`
      : `<div class="kv"><span>Status</span><div>${l.state === "on" ? `<span class="pill good">On</span>` : l.state === "locked" ? `<span class="pill bad">Locked</span>` : `<span class="pill">Expired</span>`}
          <div class="muted small">${l.state === "locked" ? "Too many wrong PINs. Give a new PIN to unlock it." : l.last_used_at ? `Last opened ${ukDate(l.last_used_at.slice(0, 10))}` : "Not opened yet"}${l.state === "on" ? ` · works until ${ukDate(l.expires_at.slice(0, 10))}` : ""}</div></div></div>
        ${p.shared.length ? `<div class="kv"><span>Shared</span><div>${p.shared.length} document${p.shared.length === 1 ? "" : "s"}<div class="muted small">${esc(p.shared.slice(0, 3).map((x) => x.filename).join(", "))}${p.shared.length > 3 ? "…" : ""}</div></div></div>` : ""}`}
    ${sigs.length ? `<div class="role">Signing</div>${sigs.map((s) => `<div class="cardrow sigrow"><div class="grow"><div>${esc(s.title)}</div>
        <div class="muted small"><span class="pill ${st[s.status][0]}">${st[s.status][1]}</span>${s.name_check ? ` <span class="pill bad" title="${esc(s.name_check)}">Check the name</span>` : ""} ${s.status === "signed" ? ukDate((s.signed_at || "").slice(0, 10)) : "sent " + ukDate(s.requested_at.slice(0, 10))}</div></div>
        <button class="dots" data-sig="${s.id}" aria-label="More">${ICON.more}</button></div>`).join("")}` : ""}
    ${l ? `<p class="muted small" style="margin:8px 0 0">Share or send a document to sign from its ⋮ menu.</p>` : ""}
  </section>`;
}

function wirePortal(el, m) {
  const on = el.querySelector("#portalon");
  if (on) on.onclick = () => portalSetUp(m);
  const pb = el.querySelector(".pinbox");
  if (pb && PORTAL_PIN[m.id].scroll) { PORTAL_PIN[m.id].scroll = false; setTimeout(() => pb.scrollIntoView({ block: "center", behavior: "smooth" }), 50); }
  const done = el.querySelector("#pindone");
  if (done) done.onclick = () => { delete PORTAL_PIN[m.id]; route(); };
  const pm = el.querySelector("#portalmenu");
  if (pm) pm.onclick = (e) => showMenu(e.clientX, e.clientY, [
    { label: "Give a new PIN (same link)", fn: async () => {
      try { const r = await api(`/api/matters/${m.id}/portal/pin`, { method: "POST" }); PORTAL_PIN[m.id] = { pin: r.pin, at: Date.now(), scroll: true }; toast("New PIN made. The old one no longer works."); route(); } catch (err) { toast(err.message, true); } } },
    { label: "New link and PIN…", fn: async () => { if (await askConfirm(`Make a new link? The link ${firstName(m)} has now will stop working.`, { ok: "Make a new link" })) portalSetUp(m); } },
    { label: "Check a signed copy…", fn: () => checkSignedCopy() },
    "-", { label: "Turn off the portal", danger: true, fn: async () => {
      if (!await askConfirm(`Turn off the portal? ${firstName(m)}'s link stops working straight away. Documents and signatures stay on the file.`)) return;
      await api(`/api/matters/${m.id}/portal`, { method: "DELETE" }); delete PORTAL_PIN[m.id]; toast("Portal turned off"); route(); } }]);
  el.querySelectorAll("[data-sig]").forEach((b) => (b.onclick = (e) => {
    const s = m.portal.signatures.find((x) => x.id === +b.dataset.sig);
    showMenu(e.clientX, e.clientY, [
      { label: "Signing record", fn: () => signingRecord(s.id) },
      ...(s.signed_document_id ? [{ label: "Open the signed copy", fn: () => openDoc({ id: s.signed_document_id, filename: s.title + ".pdf" }) }] : []),
      ...(s.status === "waiting" ? ["-", { label: "Cancel signing", danger: true, fn: async () => {
        if (!await askConfirm("Cancel this? The client won't be able to sign it.", { ok: "Cancel signing", no: "Keep it" })) return;
        try { await api(`/api/signatures/${s.id}`, { method: "DELETE" }); route(); } catch (err) { toast(err.message, true); } } }] : [])]);
  }));
}

async function portalSetUp(m) {
  try {
    const r = await api(`/api/matters/${m.id}/portal`, { method: "POST" });
    PORTAL_PIN[m.id] = { pin: r.pin, url: r.url, online: r.online, at: Date.now(), scroll: true };
    sendToClient(m, r.draft, { kind: "portal", title: `Email the link to ${firstName(m)}` });
    const ft = document.querySelector(".modal .sf-foot");
    if (ft) ft.insertAdjacentHTML("beforebegin", `<div class="notebox small" style="margin-top:10px">The PIN is <b>not</b> in this email. Once you close this, the PIN is shown on the matter page for you to give ${esc(firstName(m))} by phone or text.</div>`);
    route();
  } catch (e) { toast(e.message, true); }
}

async function shareDoc(m, d) {
  try {
    const r = await api(`/api/documents/${d.id}/share`, { method: "POST", body: { shared: !d.shared } });
    toast(r.shared ? (r.portal ? `Shared. ${firstName(m)} can open it on the portal.` : "Shared. Set up the client portal so the client can see it.") : "No longer shared with the client");
    route();
  } catch (e) { toast(e.message, true); }
}

function niceTitle(filename) {
  const t = filename.replace(/\.[^.]+$/, "").replace(/[_]+/g, " ").replace(/\s+/g, " ").trim();
  return t ? t[0].toUpperCase() + t.slice(1) : filename;
}

function askToSign(m, d) {
  const b = openModal("Ask the client to sign", `<form class="form" id="asf" data-nomic>
    <label>What kind of document is it?</label>
    <div class="choices" id="askind">
      <label class="choice"><input type="radio" name="kind" value="letter" checked><span><b>Letter, terms or authority</b><small>Client care letter, terms of business, letter of authority, consent</small></span></label>
      <label class="choice"><input type="radio" name="kind" value="statement"><span><b>Statement</b><small>Witness statement, or anything with a statement of truth</small></span></label>
      <label class="choice"><input type="radio" name="kind" value="witnessed"><span><b>Needs a witness</b><small>Deed, statutory declaration, affidavit</small></span></label>
    </div>
    <div id="askwit" class="warnbox small" hidden>This has to be signed in ink in front of a witness, solicitor or commissioner for oaths, so it can't be signed on the portal. Book ${esc(firstName(m))} in, or post it to them.</div>
    <div id="askrest">
      <label>What it is called</label><input name="title" value="${esc(niceTitle(d.filename))}" maxlength="150" required>
      <div id="askread" hidden><label>Read or translated to ${esc(firstName(m))} by <span class="muted">(if anyone)</span></label>
        <input name="read_by" maxlength="200" placeholder="For example: Sara Ahmed, read in Urdu">
        <p class="small muted">If the client can't read English, the person who read it to them must also sign a certificate on the statement.</p></div>
      <label>A note for ${esc(firstName(m))} <span class="muted">(optional)</span></label>
      <textarea name="message" rows="3" maxlength="1000" placeholder="For example: Please read and sign our client care letter so we can start work."></textarea>
      ${/\.pdf$/i.test(d.filename) ? "" : `<p class="small muted">Vellum makes a PDF copy for signing, so nobody can change it afterwards.</p>`}
    </div>
    <div class="modal-foot"><button id="asgo">Send for signing</button></div></form>`);
  const f = b.querySelector("#asf");
  const sync = () => {
    const k = f.kind.value;
    b.querySelector("#askwit").hidden = k !== "witnessed";
    b.querySelector("#askrest").hidden = k === "witnessed";
    b.querySelector("#askread").hidden = k !== "statement";
    b.querySelector("#asgo").hidden = k === "witnessed";
  };
  f.querySelectorAll("input[name=kind]").forEach((r) => (r.onchange = sync));
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (f.kind.value === "witnessed") return;
    const btn = f.querySelector("#asgo"); btn.disabled = true;
    try {
      const r = await api(`/api/documents/${d.id}/sign-request`, { method: "POST", body: { title: f.title.value, message: f.message.value, kind: f.kind.value, read_by: f.read_by.value } });
      closeModal();
      toast(r.portal ? `Ready for ${firstName(m)} to sign on the portal. Let them know.` : "Ready to sign. Set up the client portal so the client can sign it.");
      route();
    } catch (err) { toast(err.message, true); btn.disabled = false; }
  };
}

async function signingRecord(sid) {
  let r;
  try { r = await api(`/api/signatures/${sid}`); } catch (e) { return toast(e.message, true); }
  const words = { waiting: "Waiting to be signed", signed: "Signed", declined: "The client didn't sign", cancelled: "Cancelled" };
  const b = openModal("Signing record", `<div class="sigrec">
    ${kv("Document", r.title)}${kv("Reference", r.ref)}${kv("Status", words[r.status] + (r.declined_reason ? `: ${r.declined_reason}` : ""))}
    ${r.status === "signed" ? kv("Signed by", r.signer_name) + kv("When", r.signed_when + " (UK time)") + kv("Signature", r.method === "typed" ? "Typed name" : "Typed name and drawn signature") +
      kv("Identity", r.identified_by) + (r.read_by ? kv("Read to them by", r.read_by) : "") + kv("Internet address", r.ip || "") : ""}
    ${r.name_check ? `<div class="warnbox small" style="margin:8px 0">${esc(r.name_check)}</div>` : ""}
    <div class="kv"><span>Fingerprint</span><div><div class="mono">${esc(r.original_sha256)}</div><div class="muted small">of the document as sent</div>${r.signed_sha256 ? `<div class="mono" style="margin-top:6px">${esc(r.signed_sha256)}</div><div class="muted small">of the signed copy</div>` : ""}</div></div>
    <h4 style="margin:14px 0 6px">History</h4>${r.events.filter((e) => e.event !== "name_check").map((e) => `<div class="kv"><span>${esc(e.when)}</span><div>${esc(e.detail || e.event)}${e.ip ? `<div class="muted small">${esc(e.ip)}</div>` : ""}</div></div>`).join("")}
    <div class="modal-foot">${r.signed_document_id ? `<button id="sropen">Open the signed copy</button>` : ""}<button class="secondary" id="srcheck">Check a copy…</button></div></div>`, { wide: true });
  const o = b.querySelector("#sropen"); if (o) o.onclick = () => openDoc({ id: r.signed_document_id, filename: r.title + ".pdf" });
  b.querySelector("#srcheck").onclick = () => checkSignedCopy();
}

function checkSignedCopy() {
  const b = openModal("Check a signed copy", `<p class="muted small">Choose a PDF someone sent you. Vellum checks whether it's exactly the copy that was signed, with nothing changed.</p>
    <input type="file" id="ckf" accept=".pdf,application/pdf"><div id="ckout" style="margin-top:12px"></div>`);
  b.querySelector("#ckf").onchange = async (e) => {
    const f = e.target.files[0]; if (!f) return;
    const fd = new FormData(); fd.append("file", f);
    const out = b.querySelector("#ckout"); out.innerHTML = `<p class="muted small">Checking…</p>`;
    try {
      const r = await api("/api/signatures/check", { method: "POST", body: fd });
      out.innerHTML = r.match === "signed" ? `<div class="okbox">This is the signed copy of <b>${esc(r.title)}</b> (${esc(r.matter_ref || "")}), signed by ${esc(r.signer_name)} on ${esc(r.signed_when)}. Nothing has been changed.</div>`
        : r.match === "original" ? `<div class="warnbox">This is the unsigned document that was sent for signing (${esc(r.title)}), not the signed copy.</div>`
        : r.match === "hidden" ? `<div class="warnbox">This matches a document on a matter you can't see.</div>`
        : `<div class="warnbox">No match. This isn't a copy signed through Vellum, or it has been changed since it was signed.</div>`;
    } catch (err) { out.innerHTML = `<div class="warnbox">${esc(err.message)}</div>`; }
  };
}

function needsSection(m) {
  const p = m.progress || { needs: [] };
  const open = p.needs.filter((n) => !n.received_at), got = p.needs.filter((n) => n.received_at);
  const last = open.map((n) => n.last_chased_at || n.requested_at).sort().pop();
  return `<section class="dsec"><header><h4>Still needed from the client</h4><button class="link" id="addneed">+ Add</button></header>
    ${open.length ? open.map((n) => `<div class="need" data-need="${n.id}"><button class="ncheck" title="Mark as received" aria-label="Received"></button>
        <div class="grow"><div>${esc(n.item)}</div><div class="muted small">Asked ${ukDate(n.requested_at)}${n.chase_count ? ` · chased ${timesWord(n.chase_count)}` : ""}</div></div>
        <button class="dots" data-needmenu="${n.id}" aria-label="More">${ICON.more}</button></div>`).join("")
      : `<p class="muted small" style="margin:2px 0 6px">${got.length ? "Everything asked for has arrived." : "Nothing asked for yet."}</p>`}
    ${!p.needs.length ? `<button class="link" id="usualneeds">Add the usual list${m.matter_type ? ` for ${esc(m.matter_type.toLowerCase())}` : ""}</button>` : ""}
    ${open.length ? `<div class="need-foot"><button class="secondary" id="chase">Chase the client (${open.length})</button><span class="muted small">${last ? "Last asked " + daysAgo(Math.round((Date.now() - new Date(last.slice(0, 10) + "T00:00")) / 864e5)) : ""}</span></div>` : ""}
    ${got.length ? `<details class="need-got"><summary class="muted small">${got.length} received</summary>${got.map((n) => `<div class="need done" data-need="${n.id}"><button class="ncheck on" title="Mark as still needed" aria-label="Not received"></button><div class="grow"><div>${esc(n.item)}</div><div class="muted small">Received ${ukDate(n.received_at)}</div></div></div>`).join("")}</details>` : ""}
  </section>`;
}

function wireProgress(el, m) {
  el.querySelectorAll(".prog-steps button").forEach((b) => (b.onclick = async () => {
    const stage = b.dataset.stage;
    if (stage === m.progress.stage) return updateClient(m, stage);
    try { const r = await api(`/api/matters/${m.id}/stage`, { method: "POST", body: { stage } });
      m.progress.stage = stage; m.progress.index = m.progress.stages.indexOf(stage);
      if (r.todos_added) toast(`Added ${r.todos_added} to-do${r.todos_added === 1 ? "" : "s"} for “${stage}”`);
      el.querySelector(".prog").outerHTML = progressStrip(m); wireProgress(el, m);
      sendToClient(m, r.draft, { kind: "update", stage, title: `Moved to "${stage}". Tell ${(m.client.name || "the client").split(" ")[0]}?` });
    } catch (e) { toast(e.message, true); }
  }));
  const su = el.querySelector("#sendupd"); if (su) su.onclick = () => updateClient(m);
}

function wireNeeds(el, m) {
  const add = el.querySelector("#addneed");
  if (add) add.onclick = async () => {
    const have = new Set(m.progress.needs.map((n) => n.item.toLowerCase()));
    const usual = ((await api(`/api/matters/${m.id}/progress`).catch(() => ({}))).usual || []).filter((x) => !have.has(x.toLowerCase()));
    const b = openModal("Ask the client for something", `<form class="form" id="nf2" data-nomic>
      <label>What do you need from them? <span class="muted">(one per line)</span></label><textarea name="items" rows="5" placeholder="e.g. Bank statements for the last 6 months&#10;Marriage certificate"></textarea>
      ${usual.length ? `<label style="margin-top:12px">Or pick from the usual list${m.matter_type ? ` for ${esc(m.matter_type.toLowerCase())}` : ""}</label><div class="pick">${usual.map((x) => `<label class="tick"><input type="checkbox" name="u" value="${esc(x)}"> ${esc(x)}</label>`).join("")}</div>` : ""}
      <div class="modal-foot"><button>Add</button></div></form>`);
    const f = b.querySelector("#nf2"); dictateButton(f.items);
    f.onsubmit = async (e) => { e.preventDefault();
      const items = [...f.items.value.split("\n"), ...[...f.querySelectorAll("input[name=u]:checked")].map((x) => x.value)].map((x) => x.trim()).filter(Boolean);
      if (!items.length) return toast("Add at least one thing", true);
      await api(`/api/matters/${m.id}/needs`, { method: "POST", body: { items } }); closeModal(); route(); };
  };
  const usual = el.querySelector("#usualneeds");
  if (usual) usual.onclick = async () => { const r = await api(`/api/matters/${m.id}/needs`, { method: "POST", body: { usual: true } }); toast(`Added ${r.added} item${r.added === 1 ? "" : "s"}. Untick anything you don't need.`); route(); };
  el.querySelectorAll(".need .ncheck").forEach((b) => (b.onclick = async () => {
    const row = b.closest(".need"); const on = !b.classList.contains("on");
    row.classList.add("ticked"); await api(`/api/needs/${row.dataset.need}`, { method: "PATCH", body: { received: on } }); setTimeout(route, 350);
  }));
  el.querySelectorAll("[data-needmenu]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); const id = b.dataset.needmenu;
    showMenu(e.clientX, e.clientY, [{ label: "Mark as received", fn: async () => { await api(`/api/needs/${id}`, { method: "PATCH", body: { received: true } }); route(); } },
      { label: "Change the wording", fn: async () => { const cur = (m.progress.needs.find((n) => n.id === +id) || {}).item; const t = await askText("What do you need?", cur); if (t && t.trim()) { await api(`/api/needs/${id}`, { method: "PATCH", body: { item: t } }); route(); } } },
      "-", { label: "Don't need this", danger: true, fn: async () => { await api(`/api/needs/${id}`, { method: "DELETE" }); route(); } }]); }));
  const ch = el.querySelector("#chase"); if (ch) ch.onclick = () => chaseClient(m);
}

// ---------- enquiries, quotes and the firm's prices ----------
let ENQ = { tab: "list", status: "open" };
const ENQ_STATUS_PILL = { New: "", Quoted: "imm", Instructed: "good", Lost: "bad", "Not for us": "" };
async function viewEnquiries(tab) {
  ENQ.tab = tab || ENQ.tab;
  TYPES = TYPES || await api("/api/matter-types");
  app.innerHTML = `<div class="ml-head"><div class="grow"><h1>Enquiries</h1><p class="sub" style="margin:0">Every call, walk-in and web enquiry, quoted from your price list and followed up until they instruct you.</p></div>
      <button id="newenq">New enquiry</button></div>
    <div class="seg enq-tabs">${[["list", "Enquiries"], ["prices", "Our prices"], ["numbers", "How we're doing"]].map(([k, l]) => `<button class="${ENQ.tab === k ? "on" : ""}" data-tab="${k}">${l}</button>`).join("")}</div>
    <div id="enqbody" style="margin-top:18px"></div>`;
  app.querySelectorAll(".enq-tabs button").forEach((b) => (b.onclick = () => { location.hash = "#/enquiries/" + b.dataset.tab; }));
  $("#newenq").onclick = () => newEnquiry();
  const el = $("#enqbody");
  if (ENQ.tab === "prices") return enqPrices(el);
  if (ENQ.tab === "numbers") return enqNumbers(el);
  return enqList(el);
}

async function enqList(el) {
  const d = await api("/api/enquiries?status=" + encodeURIComponent(ENQ.status));
  const c = d.counts, open = (c.New || 0) + (c.Quoted || 0);
  const n0 = (label, n) => n ? `${label} (${n})` : label;    // no "(0)" on empty lists
  const chips = [["open", n0("Open", open)], ["New", n0("New", c.New)], ["Quoted", n0("Quoted", c.Quoted)], ["Instructed", n0("Instructed", c.Instructed)], ["Lost", n0("Lost", c.Lost)], ["all", "All"]];
  const t0 = today();
  el.innerHTML = `<div class="ml-bar">${chips.map(([k, l]) => `<button class="fchip ${ENQ.status === k ? "on" : ""}" data-s="${k}">${l}</button>`).join("")}
      ${d.due ? `<span class="owed small" style="margin-left:auto">${d.due} to follow up today</span>` : ""}</div>
    ${d.items.length ? `<table class="enq-table"><thead><tr><th>Who</th><th>What they need</th><th>Found us</th><th>Came in</th><th>Follow up</th><th class="right">Quote</th><th>Status</th></tr></thead><tbody>
      ${d.items.map((e) => `<tr class="click" data-id="${e.id}"><td><b>${esc(e.name)}</b>${e.conflict ? ` <span class="pill bad" title="${esc(e.conflict)}">Check conflict</span>` : ""}<div class="muted small">${esc([e.phone, e.email].filter(Boolean).join(" · "))}</div></td>
        <td>${esc(e.matter_type || "")}<div class="muted small enq-sum">${esc((e.summary || "").slice(0, 120))}</div></td><td class="muted">${esc(e.source || "")}</td>
        <td class="muted">${ukDate(e.created_at.slice(0, 10))}</td>
        <td class="${["New", "Quoted"].includes(e.status) && e.follow_up && e.follow_up <= t0 ? "owed" : "muted"}">${["New", "Quoted"].includes(e.status) && e.follow_up ? remDue(e.follow_up) : ""}</td>
        <td class="right">${e.quote_total_pence ? money(e.quote_total_pence) : ""}</td><td><span class="pill ${ENQ_STATUS_PILL[e.status] || ""}">${esc(e.status)}</span>${e.lost_reason ? `<div class="muted small">${esc(e.lost_reason)}</div>` : ""}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty-state"><h3>No enquiries here</h3><p class="muted">When someone calls or emails, press <b>New enquiry</b> and note who they are and what they need. Vellum checks for conflicts and reminds you to follow up.</p></div>`}`;
  el.querySelectorAll("[data-s]").forEach((b) => (b.onclick = () => { ENQ.status = b.dataset.s; enqList(el); }));
  el.querySelectorAll("tr[data-id]").forEach((r) => (r.onclick = () => openEnquiry(+r.dataset.id, d)));
}

function enqForm(e, d) {
  const areas = TYPES.areas;
  const typeOpts = (area) => `<option value="">Not sure yet</option>` + Object.entries(areas).filter(([k]) => !area || k === area).map(([k, a]) => `<optgroup label="${esc(a.label)}">${a.types.map(([t]) => `<option ${e.matter_type === t ? "selected" : ""}>${esc(t)}</option>`).join("")}</optgroup>`).join("");
  return `<div class="row"><div style="flex:2"><label>Name</label><input name="name" required value="${esc(e.name || "")}"></div><div><label>Phone</label><input name="phone" value="${esc(e.phone || "")}"></div></div>
    <div class="row"><div style="flex:2"><label>Email</label><input name="email" type="email" value="${esc(e.email || "")}"></div><div><label>Language</label><input name="language" value="${esc(e.language || "")}" placeholder="e.g. Urdu"></div></div>
    <div class="row"><div style="flex:2"><label>What they need</label><select name="matter_type">${typeOpts("")}</select></div>
      <div><label>How they found us</label><select name="source"><option value="">Choose…</option>${d.sources.map((s) => `<option ${e.source === s ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></div></div>
    <label>What they told us</label><textarea name="summary" rows="4" placeholder="e.g. Husband in Pakistan, married 2024, she earns £31k. Wants to apply by March.">${esc(e.summary || "")}</textarea>
    <div class="row"><div><label>Who's dealing with it</label><select name="assigned_to">${d.people.map((p) => `<option ${(e.assigned_to || ME.name) === p ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></div>
      <div><label>Follow up on</label><input type="date" name="follow_up" value="${esc(e.follow_up || new Date(Date.now() + 864e5).toISOString().slice(0, 10))}"></div></div>`;
}
const enqArea = (t) => Object.entries(TYPES.areas).find(([, a]) => a.types.some(([x]) => x === t))?.[0] || "";

async function newEnquiry() {
  const d = await api("/api/enquiries?status=New");
  const b = openModal("New enquiry", `<form class="form" id="enf" data-nomic>${enqForm({}, d)}<div class="modal-foot"><span id="enspk"></span><span class="grow"></span><button>Save enquiry</button></div></form>`, { wide: true });
  const f = b.querySelector("#enf"); b.querySelector("#enspk").append(speakButton(f, "Speak the details"));
  f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f)); v.area = enqArea(v.matter_type);
    try { const r = await api("/api/enquiries", { method: "POST", body: v }); closeModal();
      toast(r.conflicts.length ? `Saved. ${r.conflicts.length} name match${r.conflicts.length === 1 ? "" : "es"} found: check for a conflict before advising.` : "Saved. No conflicts found.", !!r.conflicts.length);
      if (location.hash.startsWith("#/enquiries")) route(); else location.hash = "#/enquiries";
    } catch (err) { toast(err.message, true); } };
}

async function openEnquiry(id, d) {
  const e = await api("/api/enquiries/" + id);
  d = d || await api("/api/enquiries?status=open");
  const open = ["New", "Quoted"].includes(e.status);
  const b = openModal(e.name, `<div class="enq-head"><span class="pill ${ENQ_STATUS_PILL[e.status] || ""}">${esc(e.status)}</span>
      <span class="muted small">Came in ${ukDate(e.created_at.slice(0, 10))}${e.created_by ? " · logged by " + esc(e.created_by) : ""}${e.quoted_at ? " · quoted " + ukDate(e.quoted_at) : ""}</span></div>
    ${e.conflict ? `<div class="warnbox small"><b>Name found elsewhere in Vellum.</b> Check for a conflict before advising: ${esc(e.conflict)}</div>` : ""}
    <div class="enq-actions">
      ${e.quote_stored ? `<a class="btn secondary" href="/api/enquiries/${e.id}/quote.pdf" target="_blank">See the quote (${money(e.quote_total_pence)})</a><button class="secondary" id="eqmail">Email the quote</button>` : ""}
      <button class="secondary" id="eqmake">${e.quote_stored ? "Change the quote" : "Make a quote"}</button>
      ${open ? `<button id="eqwin">They've instructed us</button><button class="secondary" id="eqlost">They didn't go ahead</button>` : e.matter_id ? `<a class="btn secondary" href="#/matter/${e.matter_id}">Open their matter</a>` : `<button class="secondary" id="eqreopen">Reopen</button>`}
    </div>
    <form class="form" id="eef" data-nomic>${enqForm(e, d)}<div class="modal-foot">${ME.role === "admin" ? `<button type="button" class="link danger-link" id="eqdel">Delete</button>` : ""}<span class="grow"></span><button>Save changes</button></div></form>`, { wide: true });
  const f = b.querySelector("#eef");
  const save = async (extra = {}) => { const v = { ...Object.fromEntries(new FormData(f)), ...extra }; v.area = enqArea(v.matter_type); await api("/api/enquiries/" + id, { method: "PATCH", body: v }); };
  f.onsubmit = async (ev) => { ev.preventDefault(); try { await save(); closeModal(); toast("Saved"); route(); } catch (err) { toast(err.message, true); } };
  const on = (sel, fn) => { const x = b.querySelector(sel); if (x) x.onclick = fn; };
  on("#eqmake", async () => { await save(); makeQuote(e); });
  on("#eqmail", async () => { if (!e.email && !f.email.value) toast("No email address saved, so add the address in Outlook.", true);
    await save(); location.href = `/api/enquiries/${e.id}/quote.eml`; toast("Opening in Outlook with the quote attached."); });
  on("#eqwin", async () => { await save();
    const q = e.quote; const fee = q ? q.lines.reduce((s, l) => s + (l.fee_pence || 0), 0) / 100 : "";
    sessionStorage.setItem("fromEnquiry", JSON.stringify({ id: e.id, name: f.name.value, phone: f.phone.value, email: f.email.value, language: f.language.value,
      area: enqArea(f.matter_type.value), matter_type: f.matter_type.value, source: f.source.value, summary: f.summary.value, fee }));
    closeModal(); location.hash = "#/new"; });
  on("#eqlost", () => { const box = b.querySelector(".enq-actions");
    box.innerHTML = `<span class="muted small">Why not?</span>${d.lost_reasons.map((r) => `<button class="fchip" data-r="${esc(r)}">${esc(r)}</button>`).join("")}<button class="fchip" data-r="__nfu">Not for us</button>`;
    box.querySelectorAll("[data-r]").forEach((x) => (x.onclick = async () => { await save(x.dataset.r === "__nfu" ? { status: "Not for us" } : { status: "Lost", lost_reason: x.dataset.r }); closeModal(); toast("Saved"); route(); })); });
  on("#eqreopen", async () => { await save({ status: e.quote_stored ? "Quoted" : "New", lost_reason: "" }); closeModal(); route(); });
  on("#eqdel", async () => { if (!await askConfirm("Delete this enquiry for good?")) return; await api("/api/enquiries/" + id, { method: "DELETE" }); closeModal(); route(); });
}

async function makeQuote(e) {
  const { items } = await api("/api/prices");
  const pre = (e.quote && e.quote.lines) || [];
  const lineFor = (p) => pre.find((l) => l.service === p.service) || null;
  const disbText = (ds) => (ds || []).map((x) => `${x.label} | ${x.pence != null ? (x.pence / 100).toFixed(2) : ""}`).join("\n");
  const b = openModal(`Quote for ${e.name}`, `<form class="form" id="qf" data-nomic>
    ${items.length ? `<p class="muted" style="margin-top:0">Tick what they need. Change any amount for this client. Fees paid to others go one per line, like <i>Home Office fee | 1938</i>. Leave an amount blank to show "to be confirmed".</p>`
      : `<div class="notebox">Your price list is empty. ${ME.role === "admin" ? `<a href="#/enquiries/prices">Add your prices</a> first, or` : ""} add a one-off line below.</div>`}
    <div class="qlines">${items.map((p) => { const l = lineFor(p); const on = !!l || (!pre.length && p.matter_type && p.matter_type === e.matter_type);
      return `<div class="qline ${on ? "on" : ""}" data-pid="${p.id}"><label class="tick"><input type="checkbox" ${on ? "checked" : ""}> <b>${esc(p.service)}</b> <span class="muted small">${esc(p.basis || "Fixed fee")}</span></label>
        <div class="qdet"><div class="row"><div style="flex:0 0 180px"><label>Our fee (£, before VAT)</label><input name="fee" inputmode="decimal" value="${l ? (l.fee_pence / 100).toFixed(2) : p.fee_pence != null ? (p.fee_pence / 100).toFixed(2) : ""}"></div>
          <div style="flex:0 0 120px"><label>VAT</label><select name="vat"><option value="1" ${(l ? l.vat : p.vat) ? "selected" : ""}>Add 20%</option><option value="0" ${(l ? !l.vat : !p.vat) ? "selected" : ""}>No VAT</option></select></div>
          <div><label>Fees paid to others</label><textarea name="disb" rows="2">${esc(l ? disbText(l.disb) : disbText(p.disb))}</textarea></div></div></div></div>`; }).join("")}
      <div class="qline" data-pid="custom"><label class="tick"><input type="checkbox"> <b>Something else</b> <span class="muted small">a one-off line</span></label>
        <div class="qdet"><div class="row"><div style="flex:2"><label>What it's for</label><input name="service" placeholder="e.g. Advice meeting"></div><div style="flex:0 0 180px"><label>Our fee (£, before VAT)</label><input name="fee" inputmode="decimal"></div>
          <div style="flex:0 0 120px"><label>VAT</label><select name="vat"><option value="1">Add 20%</option><option value="0">No VAT</option></select></div></div></div></div></div>
    <label>Anything to add for this client <span class="muted">(optional)</span></label><textarea name="note" rows="2" placeholder="e.g. We can start as soon as we receive the payment on account."></textarea>
    <div class="modal-foot"><b id="qtot" class="grow"></b><button>Make the quote</button></div></form>`, { wide: true });
  const f = b.querySelector("#qf");
  const pounds = (v) => { const n = parseFloat(String(v || "").replace(/[£,]/g, "")); return isNaN(n) ? null : Math.round(n * 100); };
  const lines = () => [...f.querySelectorAll(".qline")].filter((q) => q.querySelector("input[type=checkbox]").checked).map((q) => {
    const p = items.find((x) => String(x.id) === q.dataset.pid) || {};
    const disb = (q.querySelector("[name=disb]")?.value || "").split("\n").filter((x) => x.trim()).map((x) => { const [label, amt] = x.split("|"); return { label: label.trim(), pence: pounds(amt) }; });
    return { service: q.dataset.pid === "custom" ? (q.querySelector("[name=service]").value || "Other work") : p.service, basis: p.basis, fee_pence: pounds(q.querySelector("[name=fee]").value) || 0,
      vat: q.querySelector("[name=vat]").value === "1" ? 1 : 0, disb, included: p.included, excluded: p.excluded, timescale: p.timescale }; });
  const total = () => { const ls = lines(); let t = 0, tbc = false; ls.forEach((l) => { t += l.fee_pence + (l.vat ? Math.round(l.fee_pence * 0.2) : 0); l.disb.forEach((x) => (x.pence == null ? (tbc = true) : (t += x.pence))); });
    $("#qtot").textContent = ls.length ? `Total ${money(t)}${tbc ? " plus items to be confirmed" : ""}` : "Tick at least one line"; };
  f.querySelectorAll(".qline").forEach((q) => { const cb = q.querySelector("input[type=checkbox]"); cb.onchange = () => { q.classList.toggle("on", cb.checked); total(); }; });
  f.oninput = total; total();
  f.onsubmit = async (ev) => { ev.preventDefault(); const ls = lines(); if (!ls.length) return toast("Tick at least one line", true);
    try { await api(`/api/enquiries/${e.id}/quote`, { method: "POST", body: { lines: ls, note: f.note.value, valid_days: 30 } });
      toast("Quote made. A follow-up is set for 3 days' time."); openEnquiry(e.id); window.open(`/api/enquiries/${e.id}/quote.pdf`, "_blank"); }
    catch (err) { toast(err.message, true); } };
}

async function enqPrices(el) {
  const { items, areas } = await api("/api/prices");
  const admin = ME.role === "admin";
  const fee = (p) => p.fee_pence == null ? `<span class="muted">Not set</span>` : `${money(p.fee_pence)}${p.fee_to_pence ? " to " + money(p.fee_to_pence) : ""}${p.vat ? ` <span class="muted small">+ VAT</span>` : ""}`;
  const byArea = {}; items.forEach((p) => (byArea[p.area || "other"] = byArea[p.area || "other"] || []).push(p));
  el.innerHTML = `<div class="notebox" style="margin:0 0 16px">The SRA requires firms to publish prices for some services, including immigration (not asylum), probate, conveyancing and employment tribunal claims. This list makes that page for your website, and every quote starts from it.</div>
    <div class="ml-bar">${admin ? `<button id="padd">Add a service</button><button class="secondary" id="pusual">Add the usual services</button>` : ""}
      <a class="btn secondary" href="/api/prices/page.html" target="_blank">See the website price page</a><a class="btn secondary" href="/api/prices/page.html?download=1">Download it</a></div>
    ${items.length ? Object.entries(byArea).map(([a, ps]) => `<h2>${esc(areas[a] || "Other")}</h2><table class="enq-table"><thead><tr><th>Service</th><th>Our fee</th><th>Fees paid to others</th><th>How long</th><th>On website</th>${admin ? "<th></th>" : ""}</tr></thead><tbody>
      ${ps.map((p) => `<tr><td><b>${esc(p.service)}</b><div class="muted small">${esc(p.basis || "Fixed fee")}${p.matter_type ? " · " + esc(p.matter_type) : ""}</div></td><td>${fee(p)}</td>
        <td class="small">${p.disb.map((x) => `${esc(x.label)}${x.pence != null ? ": " + money(x.pence) : ""}`).join("<br>") || `<span class="muted">None</span>`}</td>
        <td class="small muted">${esc(p.timescale || "")}</td><td>${p.publish ? `<span class="pill good">Yes</span>` : `<span class="pill">No</span>`}</td>
        ${admin ? `<td class="right"><button class="link" data-edit="${p.id}">Edit</button></td>` : ""}</tr>`).join("")}</tbody></table>`).join("")
      : `<div class="empty-state"><h3>No prices yet</h3><p class="muted">${admin ? "Start with <b>Add the usual services</b>: it adds the common services with what's included and timescales. Then type in your fees." : "Ask an administrator to add the firm's prices."}</p></div>`}`;
  if (!admin) return;
  $("#padd").onclick = () => editPrice({}, areas);
  $("#pusual").onclick = async () => { const r = await api("/api/prices/usual", { method: "POST" }); toast(r.added ? `Added ${r.added} services. Now type in your fees.` : "They're all here already."); enqPrices(el); };
  el.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => editPrice(items.find((p) => p.id === +b.dataset.edit), areas)));
}

function editPrice(p, areas) {
  const typeOpts = `<option value="">None</option>` + Object.entries(TYPES.areas).map(([k, a]) => `<optgroup label="${esc(a.label)}">${a.types.map(([t]) => `<option ${p.matter_type === t ? "selected" : ""}>${esc(t)}</option>`).join("")}</optgroup>`).join("");
  const pd = (v) => (v == null ? "" : (v / 100).toFixed(2));
  const b = openModal(p.id ? "Change a price" : "Add a service", `<form class="form" id="pf2" data-nomic>
    <div class="row"><div style="flex:2"><label>Service, as clients will see it</label><input name="service" required value="${esc(p.service || "")}" placeholder="e.g. Spouse or partner visa application"></div>
      <div><label>Area</label><select name="area">${Object.entries(areas).map(([k, l]) => `<option value="${k}" ${p.area === k ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></div></div>
    <div class="row"><div><label>Matter type it's for</label><select name="matter_type">${typeOpts}</select></div>
      <div><label>How it's charged</label><select name="basis">${["Fixed fee", "From", "Range", "Hourly rate"].map((x) => `<option ${(p.basis || "Fixed fee") === x ? "selected" : ""}>${x}</option>`).join("")}</select></div></div>
    <div class="row"><div><label>Fee (£, before VAT)</label><input name="fee" inputmode="decimal" value="${pd(p.fee_pence)}"></div><div><label>Up to (£, for a range)</label><input name="fee_to" inputmode="decimal" value="${pd(p.fee_to_pence)}"></div>
      <div><label>VAT</label><select name="vat"><option value="1" ${p.vat !== 0 ? "selected" : ""}>Add 20% VAT</option><option value="0" ${p.vat === 0 ? "selected" : ""}>No VAT</option></select></div></div>
    <label>Fees paid to others <span class="muted">(one per line: what it is | amount, or leave the amount blank)</span></label><textarea name="disbursements" rows="3" placeholder="Home Office application fee | &#10;Immigration Health Surcharge | ">${esc(p.disbursements || "")}</textarea>
    <label>What's included</label><textarea name="included" rows="2">${esc(p.included || "")}</textarea>
    <label>What's not included</label><textarea name="excluded" rows="2">${esc(p.excluded || "")}</textarea>
    <label>How long it usually takes</label><input name="timescale" value="${esc(p.timescale || "")}">
    <label class="tick" style="margin-top:10px"><input type="checkbox" name="publish" ${p.publish !== 0 ? "checked" : ""}> Show on the website price page</label>
    <div class="modal-foot">${p.id ? `<button type="button" class="link danger-link" id="pdel">Remove</button>` : ""}<span class="grow"></span><button>Save</button></div></form>`, { wide: true });
  const f = b.querySelector("#pf2");
  f.onsubmit = async (e) => { e.preventDefault(); const v = Object.fromEntries(new FormData(f)); v.publish = f.publish.checked ? 1 : 0;
    try { await api(p.id ? "/api/prices/" + p.id : "/api/prices", { method: p.id ? "PATCH" : "POST", body: v }); closeModal(); toast("Saved"); route(); } catch (err) { toast(err.message, true); } };
  if (b.querySelector("#pdel")) b.querySelector("#pdel").onclick = async () => { if (!await askConfirm("Remove this service from the price list?")) return; await api("/api/prices/" + p.id, { method: "DELETE" }); closeModal(); route(); };
}

async function enqNumbers(el) {
  const r = await api("/api/enquiries-report");
  const maxM = Math.max(1, ...r.months.map((m) => m.enquiries));
  const mname = (k) => new Date(k + "-01T00:00").toLocaleDateString("en-GB", { month: "short" });
  el.innerHTML = `<div class="stats tdstats">
      <div><span>Enquiries (last 12 months)</span>${fig(r.total)}</div><div><span>Instructed us</span>${fig(r.instructed)}</div>
      <div><span>Of those decided, instructed us</span><b>${r.conversion == null ? "–" : r.conversion + "%"}</b></div>
      <div><span>Days to send a quote</span><b>${r.days_to_quote == null ? "–" : r.days_to_quote}</b></div></div>
    <div class="tdcols" style="margin-top:18px"><section class="tdcard"><header><h2>Each month</h2></header>
      ${r.months.length ? `<div class="mbars">${r.months.map((m) => `<div class="mbar"><div class="mb-col"><i style="height:${Math.round(m.enquiries / maxM * 100)}%"></i><i class="won" style="height:${Math.round(m.instructed / maxM * 100)}%"></i></div><span>${mname(m.month)}</span></div>`).join("")}</div>
        <p class="muted small"><span class="mkey"></span> Enquiries <span class="mkey won"></span> Instructed</p>` : `<p class="empty-note">No enquiries logged yet.</p>`}</section>
      <div class="tdright"><section class="tdcard"><header><h2>Where they come from</h2></header>
        ${r.by_source.map((s) => `<div class="kv"><span>${esc(s.source)}</span><div>${s.enquiries} enquir${s.enquiries === 1 ? "y" : "ies"} · ${s.instructed} instructed</div></div>`).join("") || `<p class="empty-note">Nothing yet.</p>`}</section>
      <section class="tdcard"><header><h2>Why people didn't go ahead</h2></header>
        ${r.lost.map(([k, n]) => `<div class="kv"><span>${esc(k)}</span><div>${n}</div></div>`).join("") || `<p class="empty-note">Nobody lost yet.</p>`}</section></div></div>
    <section class="tdcard" style="margin-top:16px"><header><h2>By type of work</h2></header><table class="enq-table"><thead><tr><th>Type</th><th>Enquiries</th><th>Instructed</th><th class="right">Quoted in total</th></tr></thead><tbody>
      ${r.by_area.map((a) => `<tr><td>${esc(a.area)}</td><td>${a.enquiries}</td><td>${a.instructed}</td><td class="right">${a.quoted_pence ? money(a.quoted_pence) : ""}</td></tr>`).join("")}</tbody></table></section>`;
}

// ---------- settings: client updates ----------
async function clientUpdateSettings(box) {
  const s = await api("/api/clientcare/settings");
  box.innerHTML = `<div class="set-card"><h3>Reminders</h3><form class="form" id="cuf1" data-nomic>
      <div class="row"><div><label>Remind us to update a client after (days without news)</label><input name="update_every_days" type="number" min="3" value="${s.update_every_days}"></div>
        <div><label>Chase clients for documents every (days)</label><input name="chase_every_days" type="number" min="2" value="${s.chase_every_days}"></div></div>
      <label>Google review link <span class="muted">(offered when a file is closed)</span></label><input name="review_link" value="${esc(s.review_link || "")}" placeholder="https://g.page/r/…/review">
      <p><button>Save</button></p></form></div>
    <div class="set-card"><h3>Stages and what the client is told</h3><p class="muted" style="margin-top:0">One stage per line: the stage name, a | sign, then the message the client gets when the matter reaches it. {fee_earner} becomes the name of the person dealing.</p>
      <form class="form" id="cuf2" data-nomic><select name="key">${s.sets.map((x) => `<option value="${x.key}">${esc(x.label)}${x.custom ? " (changed)" : ""}</option>`).join("")}</select>
      <textarea name="text" rows="12" style="margin-top:8px;font-size:13.5px"></textarea><p style="display:flex;align-items:center;gap:16px;flex-wrap:wrap"><button>Save stages</button><button type="button" class="link" id="cureset">Go back to the standard stages</button></p></form></div>
    <div class="set-card"><h3>Documents clients usually need to send</h3><p class="muted" style="margin-top:0">Used by "Add the usual list" on a matter. One item per line.</p>
      <form class="form" id="cuf3" data-nomic><select name="type">${s.needs.map((x) => `<option>${esc(x.type)}</option>`).join("")}</select>
      <textarea name="text" rows="10" style="margin-top:8px;font-size:13.5px"></textarea><p><button>Save list</button></p></form></div>`;
  const f1 = $("#cuf1", box), f2 = $("#cuf2", box), f3 = $("#cuf3", box);
  const saveKey = (key, text) => api("/api/clientcare/settings", { method: "POST", body: { key, text } });
  f1.onsubmit = async (e) => { e.preventDefault(); for (const k of ["update_every_days", "chase_every_days", "review_link"]) await saveKey(k, f1[k].value); toast("Saved"); };
  const showSet = () => { f2.text.value = s.sets.find((x) => x.key === f2.key.value).text; };
  const showNeeds = () => { f3.text.value = s.needs.find((x) => x.type === f3.type.value).text; };
  f2.key.onchange = showSet; f3.type.onchange = showNeeds; showSet(); showNeeds();
  f2.onsubmit = async (e) => { e.preventDefault(); await saveKey("stages_" + f2.key.value, f2.text.value); toast("Stages saved"); clientUpdateSettings(box); };
  $("#cureset", box).onclick = async () => { await saveKey("stages_" + f2.key.value, ""); toast("Back to the standard stages"); clientUpdateSettings(box); };
  f3.onsubmit = async (e) => { e.preventDefault(); await saveKey("needs_" + f3.type.value, f3.text.value); toast("List saved"); };
}

async function problemsCard(box) {
  let list = [];
  try { list = await api("/api/admin/problems"); } catch (e) { box.innerHTML = `<h3>Problems</h3><p class="owed">${esc(e.message)}</p>`; return; }
  const when = (t) => { const d = new Date(t.replace(" ", "T") + "Z"); return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" }) + ", " + d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }); };
  box.innerHTML = `<h3>Problems in the last 30 days</h3>${list.length ? `<p class="set-sub">Anything that went wrong on a screen or in the background. Staff were told at the time; this list is so nothing fails quietly. If the same thing keeps happening, send this list to whoever looks after Vellum.</p>
    <table><tr><th>When</th><th>What</th><th>What happened</th><th>Who</th></tr>${list.map((p) => `<tr><td class="muted">${when(p.at)}</td><td>${esc(p.place || "")}</td><td>${esc(p.message || "")}${p.ref ? ` <span class="muted small">(ref ${p.ref})</span>` : ""}</td><td class="muted">${esc(p.who || "")}</td></tr>`).join("")}</table>`
    : `<p class="muted" style="margin-bottom:0">Nothing has gone wrong. Backups, email filing, law updates and the AI have all worked.</p>`}`;
}

async function restoreList(box) {
  let list = [];
  try { list = await api("/api/admin/backups"); } catch (e) { box.innerHTML = `<p class="owed">${esc(e.message)}</p>`; return; }
  if (!list.length) { box.innerHTML = `<p class="muted">No backups in the backup folder yet.</p>`; return; }
  box.innerHTML = `<table><tr><th>Made</th><th class="num">Size</th><th></th></tr>${list.map((b) => `<tr><td>${esc(ukDate(b.made.slice(0, 10)))}, ${esc(b.made.slice(11))}</td><td class="num muted">${(b.size / 1e6).toFixed(1)} MB</td><td class="right"><button class="secondary small" data-restore="${esc(b.file)}">Put this back</button></td></tr>`).join("")}</table>`;
  box.querySelectorAll("[data-restore]").forEach((btn) => (btn.onclick = async () => {
    const t = await askText(`Everything in Vellum goes back to how it was on ${btn.closest("tr").cells[0].textContent}. Work done since then is taken out (it stays in the backup made first).\n\nType RESTORE to confirm:`, "", { ok: "Put this backup back", danger: true });
    if (!t) return;
    btn.disabled = true; btn.textContent = "Putting it back…";
    try {
      const r = await api("/api/admin/backups/restore", { method: "POST", body: { file: btn.dataset.restore, confirm: t } });
      await smallBox(`<p class="sb-msg">Done. Vellum is back to ${esc(r.restored)}. The data as it was a moment ago is saved as ${esc(r.safety_copy)}. Everyone, including you, now signs in again.</p>`, { ok: "Sign in again", no: "Close" });
      location.reload();
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Put this back"; }
  }));
}

async function exportCard(box) {
  const draw = (s) => {
    box.innerHTML = `<h3>Export everything</h3><p>Every matter, document, client and account as ordinary folders and spreadsheets that open without Vellum. Yours to keep, at any time.</p>
      ${s.state === "running" ? `<p><span class="spin"></span> Making the export… ${s.total ? `${s.done} of ${s.total}` : ""}</p>`
        : s.state === "ready" ? `<p class="paid"><b>Ready:</b> ${esc(s.name)} (${(s.size / 1048576).toFixed(1)} MB). It's deleted from Vellum after 24 hours.</p><a class="btn" href="/api/admin/export/download">Download</a> <button class="secondary" id="exgo">Make a new one</button>`
        : s.state === "failed" ? `<p class="owed">It didn't work: ${esc(s.error || "")}</p><button id="exgo">Try again</button>` : `<button id="exgo">Make the export</button>`}
      <p class="muted small">The export is not encrypted: it holds every client's details. Keep it somewhere safe, never email it, and delete it when you're done.</p>`;
    const g = $("#exgo", box); if (g) g.onclick = async () => { draw(await api("/api/admin/export", { method: "POST" })); poll(); };
  };
  const poll = async () => { const s = await api("/api/admin/export"); if (!box.isConnected) return; draw(s); if (s.state === "running") setTimeout(poll, 1500); };
  draw(await api("/api/admin/export")); poll();
}

// ---------- Large payments out of client account wait for a second person ----------
function payRequests(rows, showMatter) {
  const open = rows.filter((r) => r.status === "pending"), done = rows.filter((r) => r.status !== "pending").slice(0, 5);
  if (!open.length && !done.length) return "";
  const row = (r) => `<tr><td>${ukDate(r.requested_at.slice(0, 10))}</td>${showMatter ? `<td><a href="#/matter/${r.matter_id}/accounts">${esc(r.ref)} ${esc(r.client)}</a></td>` : ""}
    <td>${esc(r.label)}${r.details.payee ? ` to <b>${esc(r.details.payee)}</b>` : ""}<div class="muted small">${esc(r.details.description || "")}${r.details.reference ? " · ref " + esc(r.details.reference) : ""} · asked for by ${esc(r.requested_by)}</div></td>
    <td class="num"><b>${money(r.amount_pence)}</b></td>
    <td class="right">${r.status === "pending" ? (r.can_approve ? `<button class="small" data-call="decidePay" data-a1="${r.id}" data-a2="1">Approve and record</button> <button class="secondary small" data-call="decidePay" data-a1="${r.id}" data-a2="0">Reject</button>` : `<span class="pill wait" title="${esc(r.why_not || "")}">Waiting for approval</span>`)
      : r.status === "approved" ? `<span class="pill good">Approved by ${esc(r.decided_by)}</span>` : `<span class="pill bad" title="${esc(r.reason || "")}">Rejected by ${esc(r.decided_by)}</span>`}</td></tr>`;
  return `<div class="card ${open.length ? "payreq" : ""}"><h3>${open.length ? "Payments waiting for a second person" : "Payments approved or rejected"}</h3>
    <p class="muted" style="margin-top:0">Large payments out of client account are only recorded once someone other than the person who asked approves them. Check the payee and bank details against the file, by phone on a number you already know.</p>
    <table>${[...open, ...done].map(row).join("")}</table></div>`;
}
window.decidePay = async (id, ok) => {
  const approve = ok === "1"; let reason = "";
  if (!approve) { reason = await askText("Why is it rejected? (kept on record)", "", { ok: "Reject" }); if (reason === null) return; }
  else if (!await askConfirm("Approve this payment? It is recorded in the client ledger straight away.")) return;
  try { await api(`/api/payment-requests/${id}`, { method: "POST", body: { approve, reason } }); toast(approve ? "Approved and recorded" : "Rejected"); route(); } catch (e) { toast(e.message, true); }
};

// ---------- Restricted matters: only named people can open them ----------
const LOCK_SVG = '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>';
async function accessModal(m) {
  const a = await api(`/api/matters/${m.id}/access`);
  const on = new Set(a.people.map((p) => p.id));
  if (!a.restricted) { on.add(a.me); [m.person_responsible, m.person_acting, m.person_assisting].forEach((n) => { const s = a.staff.find((x) => x.name === n); if (s) on.add(s.id); }); }
  const body = openModal("Who can see this matter", `<form id="acf" class="form" data-nomic>
    <label class="radio-row"><input type="radio" name="mode" value="open" ${a.restricted ? "" : "checked"} ${a.can_change ? "" : "disabled"}><span><b>Everyone at the firm</b><br><span class="muted small">The usual setting.</span></span></label>
    <label class="radio-row"><input type="radio" name="mode" value="restricted" ${a.restricted ? "checked" : ""} ${a.can_change ? "" : "disabled"}><span><b>Only these people</b><br><span class="muted small">For example a member of staff's own matter, or a client who knows someone here. Everyone else can't find it in lists, search, the calendar, to-do lists or the AI.</span></span></label>
    <div class="acc-people" id="accp">${a.staff.map((p) => `<label class="tick"><input type="checkbox" name="u" value="${p.id}" ${on.has(p.id) ? "checked" : ""} ${a.can_change && p.id !== a.me ? "" : "disabled"}> ${esc(p.name)}${p.id === a.me ? ` <span class="muted small">(you)</span>` : ""}${p.role === "admin" ? ` <span class="muted small">(admin)</span>` : ""}</label>`).join("")}</div>
    <p class="muted small">Admins can always open a restricted matter, for supervision. Every opening is recorded in the activity log.</p>
    ${a.can_change ? `<div class="modal-foot"><button>Save</button></div>` : `<p class="muted">Only an admin or the person responsible for the matter can change this.</p>`}</form>`);
  const f = $("#acf", body), pp = $("#accp", body);
  const sync = () => { pp.classList.toggle("off", f.mode.value !== "restricted"); };
  f.addEventListener("change", sync); sync();
  f.onsubmit = async (e) => {
    e.preventDefault();
    const ids = [...f.querySelectorAll("input[name=u]:checked")].map((x) => +x.value);
    try { const r = await api(`/api/matters/${m.id}/access`, { method: "PUT", body: { restricted: f.mode.value === "restricted", user_ids: ids } });
      toast(r.restricted ? `Only ${r.people.map((p) => p.name).join(", ")} can see this matter now` : "Everyone at the firm can see this matter"); closeModal(); route();
    } catch (er) { toast(er.message, true); }
  };
}

// ---------- Deadlines counted from the rules, and the usual to-dos for each type of matter ----------
async function deadlineModal(m, preset = {}) {
  const r = await api("/api/deadline-rules" + (m && m.area ? "?area=" + encodeURIComponent(m.area) : ""));
  const groups = {}; r.rules.forEach((x) => (groups[x.group] = groups[x.group] || []).push(x));
  const body = openModal("Work out a deadline", `<form id="dlf" class="form" data-nomic>
      <label>Which deadline?</label>
      <select name="rule">${Object.entries(groups).map(([g, xs]) => `<optgroup label="${esc(g)}">${xs.map((x) => `<option value="${x.key}" ${x.key === preset.rule ? "selected" : ""}>${esc(x.label)}</option>`).join("")}</optgroup>`).join("")}</select>
      <div class="row"><div><label id="dls1">Date</label><input type="date" name="start" value="${esc(preset.start || "")}"></div>
        <div id="dls2w" hidden><label id="dls2">Second date</label><input type="date" name="start2"></div>
        <div id="dlnw" hidden><label>Number of days</label><input type="number" name="n" min="1" max="400"></div>
        <div id="dlcw" hidden><label>Count it the way of the</label><select name="cal"><option value="ftt">First-tier Tribunal (IAC)</option><option value="ut">Upper Tribunal</option><option value="family" ${m && m.area === "family" ? "selected" : ""}>Family Court</option><option value="office">Office (no weekends or bank holidays)</option></select></div></div>
    </form><div id="dlout" class="dl-out"><p class="muted">Enter the date and Vellum works it out.</p></div>`, { wide: true });
  const f = $("#dlf", body), out = $("#dlout", body);
  let seq = 0, last = null;
  const show = async () => {
    const rule = r.rules.find((x) => x.key === f.rule.value);
    $("#dls1", body).textContent = rule.start;
    $("#dls2w", body).hidden = !rule.start2; if (rule.start2) $("#dls2", body).textContent = rule.start2;
    const custom = rule.key.startsWith("custom"); $("#dlnw", body).hidden = !custom; $("#dlcw", body).hidden = !custom;
    if (!f.start.value || (custom && !f.n.value)) { out.innerHTML = `<p class="muted">Enter the ${esc(rule.start.toLowerCase())}${custom ? " and the number of days" : ""} and Vellum works it out.</p>${rule.authority ? `<p class="dl-auth">${esc(rule.authority)}</p>` : ""}`; last = null; return; }
    const v = Object.fromEntries(new FormData(f)); if (v.n) v.n = +v.n; else delete v.n; if (!v.start2) delete v.start2;
    const mine = ++seq;
    try {
      const res = await api("/api/deadlines/work-out", { method: "POST", body: v });
      if (mine !== seq) return; last = v;
      out.innerHTML = `<div class="dl-res ${res.kind}">
        <div class="dl-date"><span>${esc(res.title)}</span><b>${esc(res.due_nice)}</b></div>
        <ol class="dl-steps">${res.steps.map((x) => `<li>${esc(x)}</li>`).join("")}</ol>
        ${res.warnings.map((w) => `<p class="warn">${esc(w)}</p>`).join("")}
        ${res.note ? `<p class="muted">${esc(res.note)}</p>` : ""}
        ${res.authority ? `<p class="dl-auth">${esc(res.authority)}</p>` : ""}
        ${m ? `<div class="btnrow"><button id="dladd">Add to ${esc(m.ref || "the matter")}'s to-dos and calendar</button></div>` : `<p class="muted small">Open a matter to add this to its to-dos and calendar.</p>`}</div>`;
      const add = $("#dladd", out);
      if (add) add.onclick = async () => {
        add.disabled = true;
        try { await api(`/api/matters/${m.id}/deadlines/add`, { method: "POST", body: { ...last, task_id: preset.task_id || null } });
          toast(`Added: ${res.title}, ${ukDate(res.due)}`); closeModal(); route(); } catch (e) { add.disabled = false; toast(e.message, true); }
      };
    } catch (e) { if (mine === seq) out.innerHTML = `<p class="warn">${esc(e.message)}</p>`; }
  };
  f.addEventListener("input", show); f.addEventListener("change", show); f.onsubmit = (e) => e.preventDefault();
  show();
}

async function todoListSettings(box, pick) {
  const s = await api("/api/settings/todo-lists");
  const areas = {}; s.types.forEach((t) => (areas[t.area_label] = areas[t.area_label] || []).push(t));
  const cur = s.types.find((t) => t.type === (pick || box.dataset.type)) || s.types[0];
  box.dataset.type = cur.type;
  let rows = cur.steps.map((x) => ({ ...x }));
  const whenOpts = [["open", "When the matter opens"], ...cur.stages.map((st) => [st, `At “${st}”`])];
  const rules = s.rules.filter((x) => x.area === cur.area || cur.area === "other");
  const order = (w) => { const i = whenOpts.findIndex(([k]) => k === w); return i < 0 ? 999 : i; };
  const whenLabel = (w) => (whenOpts.find(([k]) => k === w) || [w, `At “${w}” (no longer a stage)`])[1];
  const draw = () => {
    rows.sort((a, b) => order(a.when) - order(b.when));
    let lastWhen = null;
    $("#tlrows", box).innerHTML = rows.map((x, i) => {
      const head = x.when !== lastWhen ? `<h4 class="tl-when">${esc(whenLabel(x.when))}</h4>` : ""; lastWhen = x.when;
      return `${head}<div class="tl-row" data-i="${i}">
        <div class="tl-top"><input data-k="title" value="${esc(x.title)}" placeholder="What needs doing"><button class="x" data-rm="${i}" title="Remove this to-do" aria-label="Remove">×</button></div>
        <div class="tl-meta">
          <label>When <select data-k="when">${whenOpts.map(([k, l]) => `<option value="${esc(k)}" ${k === x.when ? "selected" : ""}>${esc(l)}</option>`).join("")}${order(x.when) === 999 ? `<option selected value="${esc(x.when)}">${esc(whenLabel(x.when))}</option>` : ""}</select></label>
          <label>Due <input data-k="days" type="number" min="0" max="365" value="${x.days}"> working days later</label>
          <label>For <select data-k="who">${Object.entries(s.who).map(([k, l]) => `<option value="${k}" ${k === x.who ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></label>
          <label>Deadline to work out <select data-k="rule"><option value="">None</option>${rules.map((r) => `<option value="${r.key}" ${r.key === x.rule ? "selected" : ""}>${esc(r.label)}</option>`).join("")}</select></label>
          <label class="tick"><input type="checkbox" data-k="urgent" ${x.urgent ? "checked" : ""}> Urgent</label>
          <label class="tick" title="Leave this out on pro bono matters"><input type="checkbox" data-k="paid" ${x.paid ? "checked" : ""}> Paid work only</label>
        </div></div>`; }).join("");
  };
  box.innerHTML = `<div class="set-card"><h3>The usual to-dos for each type of matter</h3>
      <p class="set-sub">Vellum adds these when a matter opens and when it moves to a stage in Client updates. Due dates are counted in working days from that day. A to-do with a deadline to work out gets a <b>Work it out</b> button that counts the deadline from the rules.</p>
      <div class="row"><div><label>Type of matter</label><select id="tltype">${Object.entries(areas).map(([a, ts]) => `<optgroup label="${esc(a)}">${ts.map((t) => `<option ${t.type === cur.type ? "selected" : ""}>${esc(t.type)}</option>`).join("")}</optgroup>`).join("")}</select></div>
        <div style="flex:2;align-self:end" class="muted small">${cur.custom ? "This list has been changed for the firm." : "This is Vellum's standard list."}</div></div>
      <div class="tl" id="tlrows"></div>
      <div class="btnrow"><button class="secondary" id="tladd">Add a to-do</button><div style="flex:1"></div>${cur.custom ? `<button class="link" id="tlreset">Go back to the standard list</button>` : ""}<button id="tlsave">Save the list</button></div></div>
    <div class="set-card"><h3>Bank holidays</h3><p class="set-sub">Deadlines and due dates skip England and Wales bank holidays. Vellum knows them up to the end of ${s.bank_holidays_known_until} and checks gov.uk for new ones every week${s.bank_holidays_checked ? ` (last checked ${ukDate(s.bank_holidays_checked)})` : ""}.</p>
      <button class="secondary" id="bhcheck">Check gov.uk now</button></div>`;
  draw();
  const tb = $("#tlrows", box);
  tb.addEventListener("input", (e) => { const tr = e.target.closest("[data-i]"); const k = e.target.dataset.k; if (!tr || !k) return;
    const x = rows[+tr.dataset.i]; x[k] = e.target.type === "checkbox" ? e.target.checked : k === "days" ? +e.target.value : e.target.value; });
  tb.addEventListener("change", (e) => { const tr = e.target.closest("[data-i]"); const k = e.target.dataset.k; if (!tr || !k) return;
    const x = rows[+tr.dataset.i]; x[k] = e.target.type === "checkbox" ? e.target.checked : k === "days" ? +e.target.value : e.target.value; if (k === "when") draw(); });
  tb.addEventListener("click", (e) => { const b = e.target.closest("[data-rm]"); if (b) { rows.splice(+b.dataset.rm, 1); draw(); } });
  $("#tltype", box).onchange = (e) => todoListSettings(box, e.target.value);
  $("#tladd", box).onclick = () => { rows.push({ title: "", when: "open", days: 2, who: "acting", urgent: false, rule: null, paid: false }); draw(); const ins = tb.querySelectorAll('input[data-k="title"]'); const last = [...ins].find((x) => !x.value); if (last) last.focus(); };
  $("#tlsave", box).onclick = async () => { try { await api("/api/settings/todo-lists", { method: "PUT", body: { matter_type: cur.type, steps: rows.filter((x) => x.title.trim()) } }); toast("List saved"); todoListSettings(box, cur.type); } catch (e) { toast(e.message, true); } };
  const rs = $("#tlreset", box); if (rs) rs.onclick = async () => { await api("/api/settings/todo-lists?matter_type=" + encodeURIComponent(cur.type), { method: "DELETE" }); toast("Back to the standard list"); todoListSettings(box, cur.type); };
  $("#bhcheck", box).onclick = async (e) => { e.target.disabled = true; try { const r2 = await api("/api/admin/bank-holidays/refresh", { method: "POST" }); toast(`Up to date: bank holidays known to the end of ${r2.known_until}`); todoListSettings(box, cur.type); } catch (er) { e.target.disabled = false; toast(er.message, true); } };
}

// ---------- Ask Vellum: ask a question or say a job; every change waits for an OK ----------
const ICON = {
  more: `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="12" cy="19" r="1.7"/></svg>`,
  trash: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></svg>`,
  pin: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4h6l-1 6 3 3H7l3-3zM12 13v7"/></svg>`,
  chev: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>`,
  spark: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"><path d="M12 21.5 6.5 12.5 9 3h6l2.5 9.5z"/><path d="M12 21.5V13"/><circle cx="12" cy="11.2" r="1.5"/><path d="M8.6 6.5h6.8"/></svg>`,
  send: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`,
  mic: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>`,
  clock: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 2"/></svg>`,
  plus: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>`,
  close: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M6 6l12 12M18 6 6 18"/></svg>`,
  task: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M10 6h10M10 12h10M10 18h10"/><path d="m3.5 6 1.5 1.5L7.5 5M3.5 12l1.5 1.5L7.5 11M3.5 18l1.5 1.5L7.5 17"/></svg>`,
  cal: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9h18M8 2v4M16 2v4"/></svg>`,
  check: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3 8-8"/><path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9"/></svg>`,
  bell: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M6 8a6 6 0 1 1 12 0c0 7 3 8 3 8H3s3-1 3-8"/><path d="M10.3 21a1.9 1.9 0 0 0 3.4 0"/></svg>`,
  refresh: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 0 0-14.8-4M4 4v4h4M4 13a8 8 0 0 0 14.8 4M20 20v-4h-4"/></svg>`,
};
const ASK_IDEAS = ["What needs doing today?", "Which clients haven't heard from us for 3 weeks?", "Add a to-do to chase the payslips on Friday",
  "Record 30 minutes on Rahul's file: call about his English test", "Who owes us money?", "What's still needed from the client on this matter?"];
let ASK = { id: null, matter: null, timer: null, last: "" };

// opening Ask Vellum gets the AI ready while the person types (the server does this at most once every 50 minutes)
let ASKWARM = 0;
function warmAsk() { if (Date.now() - ASKWARM > 10 * 60e3) { ASKWARM = Date.now(); api("/api/ask/warm", { method: "POST" }).catch(() => {}); } }
function askPanel() {
  warmAsk();
  let p = $("#askpanel");
  if (p) return p;
  p = document.createElement("aside"); p.id = "askpanel"; p.hidden = true; p.setAttribute("aria-label", "Ask Vellum");
  p.innerHTML = `<header class="ask-h"><span class="ask-mark">${ICON.spark}</span><b>Ask Vellum</b><span class="grow"></span>
      <button class="icon" id="askhist" title="Earlier conversations" aria-label="Earlier conversations">${ICON.clock}</button>
      <button class="icon" id="asknew" title="New conversation" aria-label="New conversation">${ICON.plus}</button>
      <button class="icon" id="askclose" title="Close (Esc)" aria-label="Close">${ICON.close}</button></header>
    <div id="askbody" class="ask-body"></div>
    <form id="askform" class="ask-form" data-nomic><div id="askctx"></div>
      <div class="ask-in"><textarea id="askq" rows="1" placeholder="Ask anything, or say what you'd like done…"></textarea>
      <button type="button" class="icon" id="askmic" title="Say it" aria-label="Say it">${ICON.mic}</button>
      <button class="ask-send" id="asksend" aria-label="Send">${ICON.send}</button></div>
      <p class="ask-foot">Changes wait for your OK. Nothing is ever sent to a client or the other side. The AI provider doesn't train on your files.</p></form>`;
  document.body.append(p);
  const q = $("#askq");
  const grow = () => { q.style.height = "auto"; q.style.height = Math.min(q.scrollHeight, 180) + "px"; };
  q.oninput = grow;
  q.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#askform").requestSubmit(); } };
  $("#askform").onsubmit = (e) => { e.preventDefault(); const t = q.value.trim(); if (t) { q.value = ""; grow(); askSend(t); } };
  $("#askclose").onclick = closeAsk;
  $("#asknew").onclick = () => { ASK.id = null; ASK.matter = askMatterHere(); renderAsk(null); q.focus(); };
  $("#askhist").onclick = async (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); const list = await api("/api/ask-recent");
    showMenu(r.left - 200, r.bottom + 6, list.length ? ["Earlier conversations", ...list.map((c) => ({ label: c.title, fn: () => loadAsk(c.id) }))] : ["No earlier conversations"]); };
  voiceInto($("#askmic"), (t) => askSend(t));
  return p;
}
function askMatterHere() {
  const m = location.hash.match(/^#\/matter\/(\d+)/);
  return m && MREF[+m[1]] ? { id: +m[1], ref: MREF[+m[1]] } : null;
}
function openAsk({ text = "", fresh = false } = {}) {
  const p = askPanel();
  if (fresh || !ASK.id) { if (fresh) ASK.id = null; if (!ASK.id) ASK.matter = askMatterHere(); }
  p.hidden = false; document.body.classList.add("ask-open");
  if (ASK.id) loadAsk(ASK.id); else renderAsk(null);
  if (text) askSend(text); else setTimeout(() => $("#askq").focus(), 50);
}
function closeAsk() { const p = $("#askpanel"); if (p) p.hidden = true; document.body.classList.remove("ask-open"); clearTimeout(ASK.timer); }
async function askSend(text) {
  askPanel();
  const body = $("#askbody");
  body.querySelector(".ask-empty")?.remove();
  body.insertAdjacentHTML("beforeend", `<div class="am user"><div class="bub">${esc(text)}</div></div><div class="am bot working"><div class="ask-think"><span class="dots3"><i></i><i></i><i></i></span> Thinking…</div></div>`);
  body.scrollTop = body.scrollHeight;
  try {
    const r = await api("/api/ask", { method: "POST", body: { text, chat_id: ASK.id, matter_id: ASK.id ? null : ASK.matter?.id } });
    ASK.id = r.chat_id; pollAsk();
  } catch (e) { body.querySelector(".am.working")?.remove(); body.insertAdjacentHTML("beforeend", `<div class="am bot"><div class="ask-err">${esc(e.message)}</div></div>`); }
}
async function loadAsk(id) { ASK.id = id; const c = await api("/api/ask/" + id); renderAsk(c); if (c.status === "working") pollAsk(); }
function pollAsk() {
  clearTimeout(ASK.timer);
  ASK.timer = setTimeout(async () => {
    if (!ASK.id || $("#askpanel")?.hidden) return;
    try { const c = await api("/api/ask/" + ASK.id); renderAsk(c); if (c.status === "working") pollAsk(); else if (c.status === "idle") refreshAfterAsk(c); } catch { pollAsk(); }
  }, 900);
}
function refreshAfterAsk(c) {
  // anything Vellum changed shows straight away on the page behind
  const last = c.messages.filter((m) => m.role === "decision").pop();
  const key = c.id + ":" + c.messages.length;
  if (last && last.decision !== "no" && ASK.last !== key) { ASK.last = key; refreshMailCount(); const h = location.hash; if (!/^#\/(new|doc)/.test(h)) route(); }
}
function renderAsk(c) {
  const body = $("#askbody"); if (!body) return;
  const ctx = $("#askctx");
  const mt = c ? (c.matter_id ? { id: c.matter_id, ref: MREF[c.matter_id] || "this matter" } : null) : ASK.matter;
  ctx.innerHTML = mt ? `<span class="ask-chip">About ${esc(mt.ref)}${!c ? `<button type="button" aria-label="Not about this matter">×</button>` : ""}</span>` : "";
  const x = ctx.querySelector("button"); if (x) x.onclick = () => { ASK.matter = null; renderAsk(null); };
  if (!c || !c.messages.length) {
    body.innerHTML = `<div class="ask-empty"><p>Ask about a client, matter, deadline or bill, or say what to do: add a to-do, record time, chase a client, find a document. Every change waits for your OK.</p>
      <p class="ask-eg">For example</p><ul class="ask-ideas">${(mt ? ["What's still needed from the client on this matter?", "Where does this matter stand?", "Reuse the suitability section from another client's cover letter"] : ASK_IDEAS.filter((t) => !/this matter/.test(t))).slice(0, 4).map((t) => `<li><button type="button" class="link ask-idea">${esc(t)}</button></li>`).join("")}</ul></div>`;
    body.querySelectorAll(".ask-idea").forEach((b) => (b.onclick = () => askSend(b.textContent)));
    return;
  }
  const out = c.messages.map((m) => {
    if (m.role === "user") return `<div class="am user"><div class="bub">${esc(m.text)}</div></div>`;
    if (m.role === "decision") return `<div class="am sys ${m.decision === "no" ? "no" : "yes"}">${m.decision === "no" ? "Cancelled" : "Approved"}: ${m.summaries.map(esc).join("; ")}</div>`;
    const ui = (m.ui || []).map((b, i) => b.href ? `<a class="btn secondary small" href="${esc(b.href)}" data-pre="${b.prefill ? esc(JSON.stringify(b.prefill)) : ""}">${esc(b.label)}</a>`
      : `<button type="button" class="secondary small" data-do="${esc(b.do)}" data-mid="${b.matter_id || ""}" data-client="${esc(b.client || "")}" data-q="${esc(b.query || "")}">${esc(b.label)}</button>`).join("");
    const made = (m.made || []).map((d) => `<a class="ask-doc" href="#/doc/${d.id}">${ICON.check} ${esc(d.filename)}</a>`).join("");
    return `<div class="am bot">${m.steps && m.steps.length ? `<details class="ask-steps"><summary>${m.steps.length} step${m.steps.length === 1 ? "" : "s"}</summary><ul>${m.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ul></details>` : ""}
      <div class="md">${renderMd(m.text) || `<p class="muted">Done.</p>`}</div>${made ? `<div class="ask-made">${made}</div>` : ""}${ui ? `<div class="ask-ui">${ui}</div>` : ""}</div>`;
  }).join("");
  // while working: the reply word by word as it is written, or what Vellum is doing now
  const now = c.doing || (c.progress.length ? c.progress[c.progress.length - 1] : "Thinking…");
  const working = c.status !== "working" ? "" : c.live ? `<div class="am bot working"><div class="md">${renderMd(c.live)}</div><div class="ask-think"><span class="dots3"><i></i><i></i><i></i></span></div></div>`
    : `<div class="am bot working"><div class="ask-think"><span class="dots3"><i></i><i></i><i></i></span> ${esc(now)}</div></div>`;
  const pending = c.status === "waiting" ? `<div class="ask-approve"><div class="aa-h">${ICON.check} Vellum would like to:</div><ul>${c.pending.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>
      <div class="aa-btns"><button type="button" data-dec="once">Approve</button><button type="button" class="secondary" data-dec="all">Approve all in this chat</button><button type="button" class="link" data-dec="no">Cancel</button></div></div>` : "";
  const err = c.error ? `<div class="am bot"><div class="ask-err">${esc(c.error)}</div></div>` : "";
  const stick = body.scrollHeight - body.scrollTop - body.clientHeight < 120 || c.status !== "working";
  body.innerHTML = out + working + pending + err + (c.status === "idle" && c.cost_gbp ? `<div class="ask-cost">AI cost for this conversation: about £${c.cost_gbp.toFixed(2)}</div>` : "");
  body.querySelectorAll("[data-dec]").forEach((b) => (b.onclick = async () => {
    body.querySelectorAll("[data-dec]").forEach((x) => (x.disabled = true));
    try { await api(`/api/ask/${c.id}/decide`, { method: "POST", body: { decision: b.dataset.dec } }); pollAsk(); } catch (e) { toast(e.message, true); }
  }));
  body.querySelectorAll("[data-do]").forEach((b) => (b.onclick = () => {
    if (b.dataset.do === "pcsearch") return searchComputer(b.dataset.q, +b.dataset.mid || null);
    const m = { id: +b.dataset.mid, client: { name: b.dataset.client } }; b.dataset.do === "chase" ? chaseClient(m) : updateClient(m); }));
  body.querySelectorAll("a[data-pre]").forEach((a) => a.dataset.pre && (a.onclick = () => sessionStorage.setItem("fromEnquiry", a.dataset.pre)));
  $("#asksend").disabled = c.status !== "idle";
  if (stick) body.scrollTop = body.scrollHeight;
}
// a microphone button that types what's said (spoken words are turned into text on Vellum's own server)
function voiceInto(btn, done) {
  let rec = null, chunks = [];
  btn.onclick = async () => {
    if (rec) { rec.stop(); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); } catch { return toast("Allow the microphone when the browser asks.", true); }
    chunks = []; rec = new MediaRecorder(stream);
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop()); rec = null; btn.classList.remove("rec"); btn.disabled = true;
      const fd = new FormData(); fd.append("audio", new Blob(chunks, { type: chunks[0]?.type || "audio/webm" }), "q.webm");
      try { const r = await api("/api/voice/text", { method: "POST", body: fd }); if (r.text) done(r.text.trim()); else toast("Didn't catch that.", true); } catch (e) { toast(e.message, true); }
      btn.disabled = false;
    };
    rec.start(); btn.classList.add("rec"); toast("Listening… press the microphone again when you've finished");
  };
}
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); if (!ME) return; $("#askpanel") && !$("#askpanel").hidden ? closeAsk() : openAsk(); }
  if (e.key === "Escape" && $("#askpanel") && !$("#askpanel").hidden && !document.querySelector(".modal-back")) closeAsk();
});

// ---------- the top bar: create anything, alerts, Ask Vellum ----------
function topActions() {
  if ($("#topacts")) return;
  const box = document.createElement("div"); box.id = "topacts"; box.className = "top-acts";
  box.innerHTML = `<button class="icon top-ic" id="tcreate" title="Create" aria-label="Create">${ICON.plus}</button>
    <button class="icon top-ic" id="tbell" title="Alerts" aria-label="Alerts">${ICON.bell}<b class="navcount" id="alertcount" hidden></b></button>
    <button class="top-ask" id="task" title="Ask Vellum (Ctrl J)">${ICON.spark}<span>Ask Vellum</span><kbd>Ctrl J</kbd></button>`;
  $("#topbar").append(box);
  $("#task").onclick = () => ($("#askpanel") && !$("#askpanel").hidden ? closeAsk() : openAsk());
  $("#tbell").onclick = () => { TODAY.side = "alerts"; if (location.hash === "#/" || location.hash === "") viewToday(); else location.hash = "#/"; };
  $("#tcreate").onclick = (e) => { e.stopPropagation(); const r = e.currentTarget.getBoundingClientRect(); showMenu(r.right - 240, r.bottom + 6, [
    { label: "New matter", fn: () => (location.hash = "#/new") },
    { label: "Dictate a file note", fn: () => startMeeting(null, "note") },
    { label: "Notes of a meeting or call", fn: () => startMeeting() },
    { label: "New enquiry", fn: () => newEnquiry() },
    { label: "New to-do", fn: () => quickTodo() },
    { label: "Record time", fn: () => pickMatterThen((id) => quickTime({ id })) },
    { label: "Upload documents to a matter", fn: () => pickMatterThen((id) => (location.hash = "#/matter/" + id)) },
    "-", { label: "Ask Vellum to do something…", fn: () => openAsk() }]); };
}
async function refreshAlertCount() { if (!document.body.classList.contains("authed")) return; try { const r = await api("/api/alerts", { bg: true }); const b = $("#alertcount"); if (b) { b.hidden = !r.unread; b.textContent = r.unread > 9 ? "9+" : r.unread; } } catch {} }
function quickTodo(prefill = {}) {
  const b = openModal("New to-do", `<form class="form" id="qtd">
    <label>What needs doing?</label><input name="title" required value="${esc(prefill.title || "")}">
    <div class="row"><div><label>Due</label><input type="date" name="due_date" value="${esc(prefill.due_date || "")}"></div>
      <div><label>For</label><select name="assigned_to" id="qtdwho"><option>${esc(ME.name)}</option></select></div></div>
    <label>Matter <span class="muted">(optional)</span></label><input id="qtdm" placeholder="Type a client or reference" autocomplete="off"><div class="pick" id="qtdml"></div>
    <label class="tick" style="margin-top:10px"><input type="checkbox" name="urgent"> Urgent</label>
    <div class="modal-foot"><button>Add</button></div></form>`);
  const f = b.querySelector("#qtd"); const getM = matterPicker(b.querySelector("#qtdm"), b.querySelector("#qtdml"));
  api("/api/people").then((ps) => { f.assigned_to.innerHTML = ps.map((p) => `<option ${p === ME.name ? "selected" : ""}>${esc(p)}</option>`).join(""); }).catch(() => {});
  f.title.focus();
  f.onsubmit = async (e) => { e.preventDefault();
    try { await api("/api/tasks", { method: "POST", body: { title: f.title.value, due_date: f.due_date.value || null, assigned_to: f.assigned_to.value, matter_id: getM() || prefill.matter_id || null, urgent: f.urgent.checked } });
      closeModal(); toast("Added to the to-do list"); refreshMailCount(); if (!location.hash || location.hash === "#/" || location.hash.startsWith("#/todo")) route(); } catch (err) { toast(err.message, true); } };
}

// ---------- Today: Ask Vellum, priorities, your tasks, alerts and the firm feed ----------
let TODAY = { tab: "priorities", side: "alerts", at: 0 };
function prCard(x) {
  const t0 = today();
  const kind = { task: "To-do", keydate: "Key date", deadline: "Key date", booking: "Booking", check: "To check", meeting: "Meeting note", notice: "AI budget" }[x.kind] || "";
  const day = x.due ? (x.due === t0 ? "Today" : remDue(x.due)) : "";
  const when = x.late ? `<b class="w-late">${x.late} day${x.late === 1 ? "" : "s"} late</b><small>${esc(ukDate(x.due))}</small>`
    : x.due === t0 ? `<b class="w-today">Today</b>${x.time ? `<small>${esc(x.time)}</small>` : ""}` : day ? `<b>${esc(day)}</b>${x.time ? `<small>${esc(x.time)}</small>` : ""}` : "";
  const meta = [kind ? `<span class="pc-kind">${kind}</span>` : "", x.ref ? `<a href="#/matter/${x.matter_id}"><span class="ref">${esc(x.ref)}</span> ${esc(x.client || "")}${x.matter_title ? " · " + esc(x.matter_title) : ""}</a>` : "",
    x.by ? `<span>From ${esc(x.by.replace(/ \((Assistant|Ask Vellum|meeting note)\)$/, ""))}</span>` : ""].filter(Boolean).join("");
  const act = x.task_id ? `<button class="secondary small" data-done="${x.task_id}">Done</button>`
    : x.kind === "check" ? `<a class="btn secondary small" href="#/check">Check</a>` : x.href ? `<a class="btn secondary small" href="${esc(x.href)}">${x.kind === "meeting" ? "Check it" : "Open"}</a>`
    : x.kind === "booking" ? `<button class="secondary small" data-meet="1">Take notes</button>` : x.matter_id ? `<a class="btn secondary small" href="#/matter/${x.matter_id}">Open</a>` : `<a class="btn secondary small" href="#/calendar">Open</a>`;
  return `<div class="pcard ${x.late ? "late" : x.due === t0 || x.urgent ? "soon" : ""}" ${x.task_id ? `data-task="${x.task_id}"` : ""}>
    <div class="pc-when">${when}</div>
    <div class="pc-body"><div class="pc-title">${x.kind === "deadline" || x.kind === "keydate" ? `<span class="pc-star" title="Key date">★</span>` : ""}${esc(x.title)}${x.urgent && !x.late && x.kind === "task" ? ` <span class="pill bad">Urgent</span>` : ""}</div>
      ${x.detail ? `<div class="pc-detail">${esc(x.detail)}</div>` : ""}<div class="pc-meta">${meta}</div></div>
    <div class="pc-act">${act}${x.task_id ? `<button class="dots" data-tmenu="${x.task_id}" aria-label="More">${ICON.more}</button>` : ""}</div></div>`;
}
// First-run steps for the admin, on Today until they're done (or hidden).
async function setupCard(box) {
  let r;
  try { r = await api("/api/admin/setup-steps", { bg: true }); } catch { return; }
  const left = r.steps.filter((s) => !s.done);
  if (r.hidden || !left.length) { box.innerHTML = ""; return; }
  box.innerHTML = `<section class="tdcard setup-steps"><header><h2>Finish setting up Vellum</h2><span class="muted">${r.steps.length - left.length} of ${r.steps.length} done</span></header>
    ${r.steps.map((s) => `<div class="setup-step ${s.done ? "done" : ""}"><i>${s.done ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>` : ""}</i><div class="grow"><div>${esc(s.title)}</div>${s.done ? "" : `<div class="muted small">${esc(s.why || "")}</div>`}</div>
      ${s.done ? "" : s.tick ? `<button class="secondary small" data-stepdone="${esc(s.key)}">I've done this</button>` : `<a class="btn secondary small" href="${esc(s.href)}">Do it</a>`}</div>`).join("")}
    <p class="right" style="margin:8px 0 0"><button class="link small" data-stephide>Hide this list</button></p></section>`;
  box.querySelectorAll("[data-stepdone]").forEach((b) => (b.onclick = async () => { await api("/api/admin/setup-steps", { method: "POST", body: { key: b.dataset.stepdone } }); setupCard(box); }));
  box.querySelector("[data-stephide]").onclick = async () => {
    if (!await askConfirm("Hide this list? You can still do each step from Settings.")) return;
    await api("/api/admin/setup-steps", { method: "POST", body: { hide: true } }); box.innerHTML = "";
  };
}

async function viewToday() {
  const t0 = today();
  const tsLoad = api("/api/timesheet?day=" + t0).catch(() => ({ suggestions: [] }));
  const [pr, d, todo, cc, enq, al, jobs] = await Promise.all([api("/api/today"), api("/api/dashboard"), api("/api/todo"),
    api("/api/clientcare/due").catch(() => ({ updates: [], chasers: [] })), api("/api/enquiries?status=open").catch(() => ({ items: [] })), api("/api/alerts").catch(() => ({ items: [], unread: 0 })),
    api("/api/agent-jobs/mine").catch(() => [])]);
  const ts = await tsLoad;
  const dg = ME.role === "admin" ? (await api("/api/digest", { bg: true }).catch(() => ({ due: null }))).due : null;
  TODAY.at = Date.now();
  const h = new Date().getHours();
  const enqDue = enq.items.filter((e) => e.follow_up && e.follow_up <= t0 && (!e.assigned_to || e.assigned_to === ME.name));
  const loop = [...cc.chasers.map((x) => ({ ...x, kind: "chase" })), ...cc.updates.filter((u) => !cc.chasers.some((x) => x.id === u.id)).map((x) => ({ ...x, kind: "update" }))];
  const mineOpen = todo.tasks.length;
  app.innerHTML = `<div class="today2">
    <div class="tdh"><div><p class="td-date">${new Date().toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" })}</p>
      <h1>Good ${h < 12 ? "morning" : h < 18 ? "afternoon" : "evening"}, ${esc(ME.name.split(" ")[0])}</h1></div>
      <div class="td-figs"><a href="#/" data-figtab="priorities"><span>Need attention</span>${fig(pr.top.length)}</a><a href="#/calendar"><span>This week</span>${fig(pr.upcoming.length)}</a>
        <a href="#/todo"><span>Your to-dos</span>${fig(mineOpen)}</a><a href="${ME.role === "admin" ? "#/reports" : "#/matters"}"><span>Owed to us</span>${figMoney(d.total_owed || 0, d.total_owed > 0 ? "owed" : "")}</a></div></div>
    ${onPhone() ? phoneQuick() : ""}
    ${ME.role === "admin" && !onPhone() ? `<div id="setupcard"></div>` : ""}
    <form class="askbar" id="askbar" data-nomic><span class="ask-mark">${ICON.spark}</span><input id="askbarq" autocomplete="off" placeholder="Ask Vellum about a client or matter, or say what to do">
      <button type="button" class="icon" id="askbarmic" title="Say it" aria-label="Say it">${ICON.mic}</button><button class="ask-send" aria-label="Ask">${ICON.send}</button></form>
    ${d.reconciliation_due && d.reconciliation_due.length ? `<div class="warnbox tdwarn"><b>Client account reconciliation is due.</b> The accounts rules need one at least every 5 weeks. <a href="#/accounts">Do it now</a></div>` : ""}
    <div class="td-tabs"><button data-tt="priorities" class="${TODAY.tab === "priorities" ? "on" : ""}">Priorities</button><button data-tt="tasks" class="${TODAY.tab === "tasks" ? "on" : ""}">Your to-dos${mineOpen ? ` (${mineOpen})` : ""}</button></div>
    <div class="td2">
      <div class="td-main" id="tdmain"></div>
      <aside class="td-side">
        <section class="tdcard side-tabs"><header><div class="seg mini">${[["alerts", `Alerts${al.unread ? ` <b class="navcount">${al.unread}</b>` : ""}`], ...(ME.role === "admin" ? [["feed", "Firm feed"]] : [])].map(([k, l]) => `<button data-st="${k}" class="${TODAY.side === k ? "on" : ""}">${l}</button>`).join("")}</div></header>
          <div id="tdside" class="alert-list"></div></section>
        ${dg ? digestCard(dg) : ""}
        ${jobs.length ? `<section class="tdcard"><header><h2>Jobs Vellum is doing for you</h2></header>
          ${jobs.map((j) => `<a class="loop-row" href="#/agent/${j.id}"><div class="grow"><div>${esc(j.title)}</div><div class="muted">${esc(j.ref)} · ${esc(j.client)}</div></div>${jobPill(j.status)}</a>`).join("")}</section>` : ""}
        ${ts.suggestions.length ? `<section class="tdcard" id="tdtime"><header><h2>Time not recorded yet</h2><span class="muted small">${(() => { const n = ts.suggestions.reduce((a, x) => a + x.minutes, 0); return n < 60 ? `${n} min` : `${Math.floor(n / 60)}h ${String(n % 60).padStart(2, "0")}m`; })()}</span></header>
          ${ts.suggestions.slice(0, 5).map((x) => `<div class="loop-row"><a href="#/matter/${x.matter_id}/work" class="grow"><div>${esc(x.client || x.ref || "")}</div><div class="muted">${esc(x.description)}${x.measured ? ` · ${esc(x.measured)}` : ""}</div></a><span class="small">${x.minutes} min</span></div>`).join("")}
          <div class="row" style="gap:8px;margin-top:8px"><button class="small" id="tdtsave">Save ${ts.suggestions.length === 1 ? "it" : `all ${ts.suggestions.length}`}</button><a class="btn secondary small" href="#/time">Check first</a></div></section>` : ""}
        <section class="tdcard"><header><h2>Keep clients in the loop</h2>${loop.length > 6 ? `<span class="muted small">${loop.length} matters</span>` : ""}</header>
          ${loop.length ? loop.slice(0, 6).map((x) => `<div class="loop-row"><a href="#/matter/${x.id}" class="grow"><div>${esc(x.client)}</div>
              <div class="muted">${x.kind === "chase" ? `Still waiting for ${x.items} document${x.items === 1 ? "" : "s"} · asked ${daysAgo(x.days)}` : `No news for ${x.days} days${x.stage ? " · " + esc(x.stage) : ""}`}</div></a>
              <button class="secondary small" data-loop="${x.kind}" data-mid="${x.id}" data-client="${esc(x.client)}">${x.kind === "chase" ? "Chase" : "Update"}</button></div>`).join("")
            : `<p class="empty-note">Every client has heard from us in the last ${cc.update_every_days || 21} days.</p>`}</section>
        ${enqDue.length ? `<section class="tdcard"><header><h2>Enquiries to follow up</h2><a href="#/enquiries">All enquiries</a></header>
          ${enqDue.slice(0, 6).map((e) => `<a class="owe-row" data-enq="${e.id}"><div><div>${esc(e.name)}</div><div class="muted">${esc(e.matter_type || "Not sure yet")} · ${e.status === "Quoted" ? "quoted " + (e.quote_total_pence ? money(e.quote_total_pence) : "") : "no quote yet"}</div></div><span class="muted small">${remDue(e.follow_up)}</span></a>`).join("")}</section>` : ""}
        <section class="tdcard"><header><h2>Who owes money</h2>${d.total_owed > 0 ? `<b class="owed">${money(d.total_owed)}</b>` : ""}</header>
          ${d.unpaid.length ? d.unpaid.slice(0, 6).map((m) => `<a class="owe-row" href="#/matter/${m.id}/accounts"><div><div>${esc(m.client)}</div><div class="muted">${esc(m.ref)} · ${esc(m.matter_type || m.title)}</div></div><b>${money(m.owed)}</b></a>`).join("")
            + (d.unpaid.length > 6 ? `<a class="muted small" href="${ME.role === "admin" ? "#/reports" : "#/matters"}" style="display:block;margin:8px 0 0">and ${d.unpaid.length - 6} more</a>` : "") : `<p class="empty-note">Everyone has paid.</p>`}</section>
      </aside></div></div>`;
  if ($("#setupcard")) setupCard($("#setupcard"));
  if (app.querySelector(".qa")) wireQuick(app.querySelector(".qa"));
  if (dg) {
    $("#dgopen").onclick = () => { REPORT_RANGE = { start: dg.start, end: dg.end }; location.hash = "#/reports"; };
    $("#dgdone").onclick = async () => { await api("/api/digest/seen", { method: "POST", body: { start: dg.start } }).catch(() => {}); $("#tddigest").remove(); };
  }
  if ($("#tdtsave")) $("#tdtsave").onclick = async (e) => { e.target.disabled = true; let n = 0;
    for (const x of ts.suggestions) { try { await api(`/api/matters/${x.matter_id}/time`, { method: "POST", body: { minutes: x.minutes, description: x.description, entry_date: t0 } }); n++; } catch (err) { toast(err.message, true); } }
    toast(`Saved ${n} time entr${n === 1 ? "y" : "ies"}`); $("#tdtime").remove(); };
  // Ask Vellum
  const af = $("#askbar");
  af.onsubmit = (e) => { e.preventDefault(); const t = $("#askbarq").value.trim(); if (!t) return openAsk(); $("#askbarq").value = ""; openAsk({ text: t, fresh: true }); };
  voiceInto($("#askbarmic"), (t) => openAsk({ text: t, fresh: true }));
  app.querySelectorAll(".ask-ideas .ask-idea").forEach((b) => (b.onclick = () => openAsk({ text: b.textContent, fresh: true })));
  // main column
  const main = $("#tdmain");
  const drawMain = () => {
    if (TODAY.tab === "tasks") {
      const groups = [["Overdue", (t) => t.due_date && t.due_date < t0], ["Today", (t) => t.due_date === t0], ["Next 7 days", (t) => t.due_date && t.due_date > t0 && t.due_date <= new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10)],
        ["Later", (t) => t.due_date && t.due_date > new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10)], ["No date", (t) => !t.due_date]];
      main.innerHTML = `<form class="td-add" id="tdadd" data-nomic><span class="rcheck ghost"></span><input name="title" placeholder="Add a to-do and press Enter" autocomplete="off"><input type="date" name="due_date" title="Due date"></form>
        ${groups.map(([label, fn]) => { const ts = todo.tasks.filter(fn); return ts.length ? `<h3 class="td-grp ${label === "Overdue" ? "owed" : ""}">${label} <span class="cnt">${ts.length}</span></h3>${ts.map((t) => `<div class="mini-rem ${t.due_date && t.due_date < t0 ? "late" : ""}" data-id="${t.id}"><button class="rcheck" style="--c:var(--accent)" aria-label="Done"></button>
          <div class="grow"><div>${esc(t.title)}${t.urgent ? ` <span class="pill bad">Urgent</span>` : ""}</div><div class="muted">${t.due_date ? remDue(t.due_date) : ""}${t.client ? ` · <a href="#/matter/${t.matter_id}">${esc(t.client)}</a>` : ""}</div></div></div>`).join("")}` : ""; }).join("")
        || `<p class="empty-note">Nothing on your list.</p>`}<p><a href="#/todo">Open the full to-do list</a></p>`;
      const tf = $("#tdadd"); tf.onsubmit = async (e) => { e.preventDefault(); if (!tf.title.value.trim()) return;
        await api("/api/tasks", { method: "POST", body: { title: tf.title.value, due_date: tf.due_date.value || null } }); toast("Added"); refreshMailCount(); viewToday(); };
      main.querySelectorAll(".mini-rem").forEach((el) => (el.querySelector(".rcheck").onclick = async () => {
        el.classList.add("ticked"); await api("/api/tasks/" + el.dataset.id, { method: "PATCH", body: { done: 1 } }); setTimeout(() => { el.remove(); refreshMailCount(); }, 500); }));
      return;
    }
    const ago = () => { const s = Math.round((Date.now() - TODAY.at) / 1000); return s < 60 ? "just now" : `${Math.round(s / 60)} min ago`; };
    main.innerHTML = `<div class="pr-head"><h2>Top priority${pr.top.length ? ` <span class="cnt">${pr.top.length}</span>` : ""}</h2><button class="chip-btn" id="prref" title="Refresh">Updated ${ago()} ${ICON.refresh}</button></div>
      <div class="plist">${pr.top.length ? pr.top.map(prCard).join("") : `<div class="pr-clear">${ICON.check}<div><b>You're clear.</b><div class="muted">Nothing overdue, due today or urgent.</div></div></div>`}</div>
      <div class="pr-head"><h2>Upcoming${pr.upcoming.length ? ` <span class="cnt">${pr.upcoming.length}</span>` : ""}</h2><a href="#/calendar" class="small">Calendar</a></div>
      ${pr.upcoming.length ? `<div class="plist">${pr.upcoming.slice(0, 12).map(prCard).join("")}</div>` : `<p class="empty-note">Nothing else in the next 7 days.</p>`}`;
    $("#prref").onclick = () => viewToday();
    main.querySelectorAll("[data-done]").forEach((b) => (b.onclick = async () => { const card = b.closest(".pcard"); card.classList.add("gone");
      await api("/api/tasks/" + b.dataset.done, { method: "PATCH", body: { done: 1 } }); toast("Marked complete"); refreshMailCount(); setTimeout(() => card.remove(), 300); }));
    main.querySelectorAll("[data-meet]").forEach((b) => (b.onclick = () => startMeeting(null, "meeting")));
    main.querySelectorAll("[data-tmenu]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); const id = b.dataset.tmenu; const r = b.getBoundingClientRect();
      const move = (days) => async () => { const dd = new Date(Date.now() + days * 864e5).toISOString().slice(0, 10); await api("/api/tasks/" + id, { method: "PATCH", body: { due_date: dd } }); toast("Moved to " + remDue(dd)); viewToday(); };
      const mon = (() => { const x = new Date(); const add = ((8 - x.getDay()) % 7) || 7; return add; })();
      showMenu(r.right - 230, r.bottom + 4, [{ label: "Move to tomorrow", fn: move(1) }, { label: "Move to next Monday", fn: move(mon) }, { label: "Move a week on", fn: move(7) },
        { label: "Give to someone else…", fn: async () => { const ps = await api("/api/people"); const who = await askText("Give it to (" + ps.join(", ") + "):"); const p = who && ps.find((x) => x.toLowerCase().startsWith(who.trim().toLowerCase()));
          if (who && !p) return toast("No one by that name", true); if (p) { await api("/api/tasks/" + id, { method: "PATCH", body: { assigned_to: p } }); toast("Given to " + p); viewToday(); } } },
        "-", { label: "Not needed", danger: true, fn: async () => { await api(`/api/tasks/${id}/dismiss`, { method: "POST" }); viewToday(); } }]); }));
  };
  drawMain();
  app.querySelectorAll("[data-tt]").forEach((b) => (b.onclick = () => { TODAY.tab = b.dataset.tt; app.querySelectorAll("[data-tt]").forEach((x) => x.classList.toggle("on", x === b)); drawMain(); }));
  // alerts and the firm feed
  const side = $("#tdside");
  const ago = (at) => { const s = (Date.now() - new Date(at.replace(" ", "T") + "Z")) / 1000; return s < 3600 ? `${Math.max(1, Math.round(s / 60))}m` : s < 86400 ? `${Math.round(s / 3600)}h` : `${Math.round(s / 86400)}d`; };
  const row = (a) => `<div class="al ${a.new ? "new" : ""}">${a.ref ? `<a class="al-m" href="#/matter/${a.matter_id}">${esc(a.ref)}: ${esc(a.client || "")}${a.matter_title ? " · " + esc(a.matter_title) : ""}</a>` : ""}
      <span class="al-t">${ago(a.at)}</span><div class="al-h">${a.enquiry_id ? `<a data-enq="${a.enquiry_id}">${esc(a.title)}</a>` : a.matter_id ? `<a href="#/matter/${a.matter_id}">${esc(a.title)}</a>` : esc(a.title)}</div>
      <div class="al-x">${esc(a.text)}</div>${a.detail ? `<div class="muted small">${esc(a.detail)}</div>` : ""}</div>`;
  const drawSide = async () => {
    if (TODAY.side === "feed" && ME.role === "admin") {
      const f = await api("/api/feed");
      side.innerHTML = f.length ? f.slice(0, 40).map(row).join("") : `<p class="empty-note">Nothing yet.</p>`;
    } else {
      side.innerHTML = al.items.length ? al.items.slice(0, 25).map(row).join("") + `<p class="muted small al-help">Shows what others do on matters you run or follow. Follow any matter from its ⋮ menu.</p>`
        : `<p class="empty-note">No alerts. When someone else adds documents, files emails or gives you work on your matters, it shows here.</p>`;
      if (al.unread) setTimeout(() => api("/api/alerts/seen", { method: "POST" }).then(refreshAlertCount), 1500);
    }
    side.querySelectorAll("[data-enq]").forEach((a) => (a.onclick = async () => { TYPES = TYPES || await api("/api/matter-types"); openEnquiry(+a.dataset.enq); }));
  };
  drawSide();
  app.querySelectorAll("[data-st]").forEach((b) => (b.onclick = () => { TODAY.side = b.dataset.st; app.querySelectorAll("[data-st]").forEach((x) => x.classList.toggle("on", x === b)); drawSide(); }));
  app.querySelectorAll("[data-loop]").forEach((b) => (b.onclick = () => { const m = { id: +b.dataset.mid, client: { name: b.dataset.client } };
    b.dataset.loop === "chase" ? chaseClient(m) : updateClient(m); }));
  app.querySelectorAll(".td-side [data-enq]").forEach((a) => (a.onclick = async () => { TYPES = TYPES || await api("/api/matter-types"); openEnquiry(+a.dataset.enq); }));
}

// ---------- Meeting and call notes ----------
// Record in the room, a call on speaker, or an online meeting on this computer. The sound goes to Vellum's own
// server in short parts as the meeting goes on and is typed out there; the AI then writes the attendance note.
ICON.phone = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 4h3.5l1.8 4.5-2.3 1.4a11 11 0 0 0 5.1 5.1l1.4-2.3L19 14.5V18a2 2 0 0 1-2 2A15 15 0 0 1 3 6a2 2 0 0 1 2-2z"/></svg>`;
ICON.camera = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/></svg>`;
ICON.rec = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="6" width="13" height="12" rx="2.5"/><path d="M16 10.5 21 8v8l-5-2.5"/></svg>`;
ICON.note = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h5"/></svg>`;
const MEET_KINDS = [
  { k: "meeting", label: "In the room", hint: "A meeting in the office or out" },
  { k: "call", label: "Phone call", hint: "Put the phone on speaker near the computer" },
  { k: "video", label: "Online meeting", hint: "Teams, Zoom, WhatsApp or Meet on this computer" },
  { k: "note", label: "Just me", hint: "Speak a quick file note after a call" }];
let REC = null;
const SEG_MS = 30000;
const localNow = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16); };
const mmss = (s) => { s = Math.max(0, Math.floor(s)); const h = Math.floor(s / 3600); return (h ? h + ":" : "") + String(Math.floor(s / 60) % 60).padStart(h ? 2 : 1, "0") + ":" + String(s % 60).padStart(2, "0"); };

function startMeeting(m = null, kind = "meeting") {
  if (REC) { toast("A recording is already going. Finish it first.", true); return showRecPanel(); }
  const st = { kind, mid: m ? m.id : null };
  const b = openModal("Take notes of a meeting or call", `<div class="meet-start">
    <div class="seg4" id="mkinds">${MEET_KINDS.map((x) => `<button type="button" data-k="${x.k}" class="${x.k === kind ? "on" : ""}"><b>${esc(x.label)}</b><small>${esc(x.hint)}</small></button>`).join("")}</div>
    <label>Matter</label>
    ${m ? `<div class="chosen">${esc(m.ref || "")} ${esc(m.client?.name || m.client || "")}</div>`
        : `<input id="mtq" placeholder="Type a client or reference (or leave it: Vellum will work it out)" autocomplete="off"><div class="pick" id="mtql"></div>`}
    <div id="mvideo" class="hintbox" hidden>When the browser asks what to share, pick the meeting window (or <b>Entire screen</b>) and switch on <b>Share audio</b>. Vellum records the sound only, not the picture.</div>
    <label class="tick consent" id="mconsent"><input type="checkbox" id="mcons"> Everyone in the meeting knows it is being recorded for a note</label>
    <p class="fine">The sound is typed out on Vellum's own server and never goes to an AI company. Only the typed-out words go to the AI to write the note. Nothing goes on the file until you check it and press Save. The sound is deleted after that unless you choose to keep it.</p>
    <div class="modal-actions"><button type="button" id="mgo" class="rec-go"><i class="dot"></i> Start recording</button>
      <span class="grow"></span><button type="button" class="link" id="mup">Upload a recording</button><button type="button" class="link" id="mpaste">Paste a transcript</button></div></div>`);
  const pick = m ? null : matterPicker(b.querySelector("#mtq"), b.querySelector("#mtql"));
  const sync = () => {
    b.querySelectorAll("#mkinds button").forEach((x) => x.classList.toggle("on", x.dataset.k === st.kind));
    b.querySelector("#mvideo").hidden = st.kind !== "video";
    b.querySelector("#mconsent").hidden = st.kind === "note";
  };
  b.querySelectorAll("#mkinds button").forEach((x) => (x.onclick = () => { st.kind = x.dataset.k; sync(); }));
  sync();
  const matterId = () => st.mid || (pick && pick()) || null;
  const consent = () => st.kind === "note" || b.querySelector("#mcons").checked;
  b.querySelector("#mgo").onclick = async () => {
    if (!consent()) { b.querySelector("#mconsent").classList.add("shake"); setTimeout(() => b.querySelector("#mconsent").classList.remove("shake"), 500); return toast("Tell everyone it's being recorded, then tick the box.", true); }
    await beginRecording(st.kind, matterId(), m);
  };
  b.querySelector("#mup").onclick = () => {
    if (!consent()) return toast("Tick the box to confirm everyone knew it was recorded.", true);
    const i = document.createElement("input"); i.type = "file"; i.accept = "audio/*,.m4a,.mp3,.wav,.ogg,.webm,.mp4,.aac,.amr";
    i.onchange = async () => {
      const f = i.files[0]; if (!f) return;
      const fd = new FormData(); fd.append("kind", st.kind); if (matterId()) fd.append("matter_id", matterId());
      fd.append("started_local", new Date(f.lastModified - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)); fd.append("consent", "true"); fd.append("audio", f);
      b.querySelector("#mup").textContent = "Uploading…";
      try { const r = await api("/api/meetings/upload", { method: "POST", body: fd }); closeModal(); location.hash = "#/meeting/" + r.id; }
      catch (e) { toast(e.message, true); b.querySelector("#mup").textContent = "Upload a recording"; }
    };
    i.click();
  };
  b.querySelector("#mpaste").onclick = () => {
    const mid = matterId(), kind2 = st.kind;
    const p = openModal("Paste a transcript", `<p class="muted" style="margin-top:0">Teams, Zoom and Meet can make a transcript of a meeting. Copy it and paste it here; Vellum writes the attendance note from it.</p>
      <textarea id="ptx" rows="14" placeholder="Paste the transcript here"></textarea>
      <div class="modal-actions"><button type="button" id="pgo">Write the note</button></div>`, { wide: true });
    p.querySelector("#pgo").onclick = async () => {
      const t = p.querySelector("#ptx").value.trim(); if (t.length < 20) return toast("Paste the transcript first.", true);
      try { const r = await api("/api/meetings", { method: "POST", body: { kind: kind2, matter_id: mid, consent: true, transcript: t, started_local: localNow() } }); closeModal(); location.hash = "#/meeting/" + r.id; }
      catch (e) { toast(e.message, true); }
    };
  };
}

async function beginRecording(kind, matterId, m) {
  let mic, disp = null, stream, ctx = null, layout = "";
  try { mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: kind !== "meeting", autoGainControl: true } }); }
  catch { return toast("Vellum can't hear anything. Allow the microphone when the browser asks.", true); }
  if (kind === "video") {
    try { disp = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true }); }
    catch { mic.getTracks().forEach((t) => t.stop()); return toast("Sharing was cancelled. Try again and pick the meeting window.", true); }
    if (!disp.getAudioTracks().length) toast("The meeting's sound wasn't shared, so only your microphone is recorded. Next time switch on 'Share audio'.", true);
    // Two channels: your microphone on the left, the call's own sound on the right, so the note can say who spoke.
    ctx = new AudioContext(); const dest = ctx.createMediaStreamDestination(); dest.channelCount = 2;
    if (disp.getAudioTracks().length) {
      const merge = ctx.createChannelMerger(2);
      ctx.createMediaStreamSource(mic).connect(merge, 0, 0);
      ctx.createMediaStreamSource(new MediaStream(disp.getAudioTracks())).connect(merge, 0, 1);
      merge.connect(dest); layout = "me-them";
    } else ctx.createMediaStreamSource(mic).connect(dest);
    stream = dest.stream;
  } else stream = mic;
  let r;
  try { r = await api("/api/meetings", { method: "POST", body: { kind, matter_id: matterId, consent: true, started_local: localNow() } }); }
  catch (e) { [mic, disp].forEach((s) => s && s.getTracks().forEach((t) => t.stop())); return toast(e.message, true); }
  closeModal();
  const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((t) => window.MediaRecorder && MediaRecorder.isTypeSupported(t)) || "";
  REC = { id: r.id, kind, matterId, layout, label: m ? (m.ref || "") : "", mic, disp, ctx, stream, mime, seq: 0, sent: 0, queue: [], elapsed: 0, runFrom: Date.now(), paused: false, rec: null, segTimer: null, lock: null, open: false };
  if (disp) disp.getTracks().forEach((t) => (t.onended = () => { if (REC && t.kind === "audio") toast("The meeting's sound stopped being shared. Your microphone is still recording."); }));
  try { REC.lock = await navigator.wakeLock?.request("screen"); } catch {}
  startSeg();
  REC.tick = setInterval(drawRecPill, 1000);
  window.addEventListener("beforeunload", recUnload);
  drawRecPill();
  toast("Recording. You can keep using Vellum: the recording carries on.");
}
const recUnload = (e) => { if (REC) { e.preventDefault(); e.returnValue = ""; } };
const recElapsed = () => REC ? REC.elapsed + (REC.paused ? 0 : (Date.now() - REC.runFrom) / 1000) : 0;
function startSeg() {
  const seq = REC.seq++, start = recElapsed(), chunks = [];
  const r = new MediaRecorder(REC.stream, REC.mime ? { mimeType: REC.mime } : {});
  r.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  r.onstop = () => { const type = chunks[0]?.type || REC?.mime || "audio/webm"; queuePart(seq, start, new Blob(chunks, { type })); };
  r.start(); REC.rec = r;
  REC.segTimer = setTimeout(() => { if (!REC || REC.paused) return; const old = REC.rec; startSeg(); old.stop(); }, SEG_MS);
}
function queuePart(seq, start, blob) { if (!REC && !PENDING_REC) return; (REC || PENDING_REC).queue.push({ seq, start, blob }); pumpParts(); }
let PENDING_REC = null;
async function pumpParts() {
  const R = REC || PENDING_REC; if (!R || R.pumping) return;
  R.pumping = true;
  while (R.queue.length) {
    const p = R.queue[0];
    const ext = /mp4/.test(p.blob.type) ? ".m4a" : /ogg/.test(p.blob.type) ? ".ogg" : ".webm";
    const fd = new FormData(); fd.append("seq", p.seq); fd.append("start_s", p.start.toFixed(1)); fd.append("layout", R.layout || ""); fd.append("audio", p.blob, "part" + ext);
    try { await api(`/api/meetings/${R.id}/part`, { method: "POST", body: fd }); R.queue.shift(); R.sent++; R.offline = false; }
    catch { R.offline = true; drawRecPill(); await new Promise((ok) => setTimeout(ok, 8000)); }
  }
  R.pumping = false; drawRecPill();
}
function pauseRec() {
  if (!REC) return;
  if (!REC.paused) { REC.elapsed = recElapsed(); REC.paused = true; clearTimeout(REC.segTimer); REC.rec.stop(); }
  else { REC.paused = false; REC.runFrom = Date.now(); startSeg(); }
  drawRecPill();
}
async function finishRec(throwAway = false) {
  if (!REC) return;
  if (throwAway && !await askConfirm("Throw this recording away? Nothing will be saved.")) return;
  const R = REC; R.elapsed = recElapsed(); clearTimeout(R.segTimer); clearInterval(R.tick);
  if (!R.paused && R.rec.state !== "inactive") R.rec.stop();
  [R.mic, R.disp].forEach((s) => s && s.getTracks().forEach((t) => t.stop()));
  try { R.ctx && R.ctx.close(); } catch {}
  try { R.lock && R.lock.release(); } catch {}
  REC = null; PENDING_REC = R; window.removeEventListener("beforeunload", recUnload);
  $("#recpill")?.remove(); $("#recpanel")?.remove();
  if (throwAway) { PENDING_REC = null; try { await api(`/api/meetings/${R.id}`, { method: "DELETE" }); } catch {} return toast("Recording thrown away."); }
  await saveTyped(R);
  try { await api(`/api/meetings/${R.id}/finish`, { method: "POST", body: { seconds: Math.round(R.elapsed), parts: R.seq } }); } catch (e) { toast(e.message, true); }
  location.hash = "#/meeting/" + R.id;
  const wait = setInterval(() => { if (!R.queue.length && !R.pumping) { clearInterval(wait); if (PENDING_REC === R) PENDING_REC = null; } }, 1000);
}
async function saveTyped(R) { const ta = $("#rectyped"); if (ta && ta.value !== R.typedSent) { R.typedSent = ta.value; try { await api(`/api/meetings/${R.id}`, { method: "PATCH", body: { typed_notes: ta.value } }); } catch {} } }
function drawRecPill() {
  if (!REC) return;
  let p = $("#recpill");
  if (!p) { p = document.createElement("div"); p.id = "recpill"; p.className = "recpill"; document.body.append(p); }
  p.classList.toggle("paused", REC.paused);
  p.innerHTML = `<i class="dot"></i><b class="rp-time">${mmss(recElapsed())}</b><span class="rp-what">${REC.paused ? "Paused" : MEET_KINDS.find((x) => x.k === REC.kind).label}${REC.label ? " · " + esc(REC.label) : ""}${REC.offline ? " · <em>can't reach Vellum, still recording</em>" : ""}</span>
    <button class="rp-b" id="rpnotes" title="Live notes and your own notes">${ICON.note}<span>Notes</span></button>
    <button class="rp-b" id="rppause">${REC.paused ? "Resume" : "Pause"}</button>
    <button class="rp-stop" id="rpstop">Finish</button>`;
  p.querySelector("#rpnotes").onclick = showRecPanel;
  p.querySelector("#rppause").onclick = pauseRec;
  p.querySelector("#rpstop").onclick = () => finishRec(false);
}
function showRecPanel() {
  if (!REC) return;
  if ($("#recpanel")) return $("#recpanel").remove();
  const R = REC;
  const p = document.createElement("div"); p.id = "recpanel"; p.className = "recpanel";
  p.innerHTML = `<div class="rpn-head"><b>Live notes</b><span class="muted small">typed out every 30 seconds or so</span><span class="grow"></span><button class="x" aria-label="Close">×</button></div>
    <div class="rpn-live" id="reclive"><p class="muted">The first lines appear here shortly…</p></div>
    <label class="rpn-lab">Your own notes <span class="muted">(optional: the AI trusts these over the recording)</span></label>
    <textarea id="rectyped" rows="5" placeholder="Anything you want in the note: figures, names spelled out, advice you gave…">${esc(R.typedSent || "")}</textarea>
    <div class="rpn-foot"><button class="link danger" id="rpthrow">Throw away</button><span class="grow"></span><button id="rpfinish">Finish and write the note</button></div>`;
  document.body.append(p);
  p.querySelector(".x").onclick = () => p.remove();
  p.querySelector("#rpthrow").onclick = () => finishRec(true);
  p.querySelector("#rpfinish").onclick = () => finishRec(false);
  const ta = p.querySelector("#rectyped"); let t; ta.oninput = () => { clearTimeout(t); t = setTimeout(() => saveTyped(R), 1500); };
  const poll = async () => {
    if (!document.body.contains(p) || REC !== R) return;
    try { const v = await api(`/api/meetings/${R.id}`); const box = p.querySelector("#reclive");
      if (v.live) { const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 20; box.innerHTML = v.live.split("\n").map((l) => { const mm = l.match(/^\[(\d+:\d+)\]\s*(?:\{(me|them)\}\s*)?(.*)$/); return mm ? `<p><time>${mm[1]}</time>${mm[2] ? `<b class="who">${mm[2] === "me" ? "You" : "Them"}</b>` : ""}${esc(mm[3])}</p>` : `<p>${esc(l)}</p>`; }).join(""); if (atEnd) box.scrollTop = box.scrollHeight; } } catch {}
    setTimeout(poll, 5000);
  };
  poll();
}

// The note, once written: read it, change anything, choose what else to do, then file it.
async function viewMeeting(id) {
  let v;
  try { v = await api("/api/meetings/" + id); } catch (e) { app.innerHTML = `<p>${esc(e.message)}</p>`; return; }
  const crumb = `<div class="crumb"><a href="#/">Today</a> › Meeting note</div>`;
  if (["recording", "transcribing", "writing"].includes(v.status)) {
    const typing = v.status !== "writing";
    const pct = v.parts ? Math.round(100 * (v.parts_done + (v.progress ? v.progress[0] / Math.max(1, v.progress[1]) : 0)) / Math.max(v.parts, v.parts_expected || 0, 1)) : 0;
    const bot = v.notetaker && v.status === "recording";
    app.innerHTML = `${crumb}<h1>${esc(v.title || v.kind_label)}</h1><p class="sub">${esc(v.when || "")}</p>
      <div class="card meet-wait">
        <ol class="steps">${v.notetaker ? `<li class="${bot ? "now" : "done"}"><b>${bot ? (v.notetaker.bot_status === "waiting" ? "Waiting to be let into the call" : "The notetaker is in the call") : "The notetaker has left the call"}</b><span>${bot ? `Typing out as it goes. ${v.notetaker.bot_status === "in_call" ? `<button class="link" id="botleave">Ask it to leave</button>` : ""}` : "Done"}</span></li>` : ""}<li class="${bot ? "" : typing ? "now" : "done"}"><b>Typing out the recording</b><span>${typing ? `${pct}% done, on Vellum's own server` : "Done"}</span></li>
          <li class="${v.status === "writing" ? "now" : ""}"><b>Writing the attendance note</b><span>${v.status === "writing" ? "Usually under a minute" : "Next"}</span></li>
          <li><b>You check it and file it</b><span>Nothing goes on the file before that</span></li></ol>
        ${typing ? `<div class="bar"><i style="width:${pct}%"></i></div>` : `<div class="bar busy"><i></i></div>`}
        <p class="muted small">You can leave this page: the note will be on your Today page when it's ready.${v.parts_expected && v.parts < v.parts_expected && v.parts_done === v.parts ? ` A part of the recording hasn't arrived yet. <button class="link" id="wnow">Write the note with what we have</button>` : ""}</p>
      </div>
      ${v.live ? `<details class="card tx" ${bot ? "open" : ""}><summary>Typed out so far</summary><div class="rpn-live">${v.live.split("\n").map((l) => `<p>${esc(l.replace(/\{(me|them)\}\s*/, ""))}</p>`).join("")}</div></details>` : ""}`;
    $("#wnow") && ($("#wnow").onclick = async () => { await api(`/api/meetings/${id}/write-now`, { method: "POST" }); viewMeeting(id); });
    $("#botleave") && ($("#botleave").onclick = async () => { await api(`/api/cal-events/${v.notetaker.id}/notetaker`, { method: "POST", body: { choice: "no" } }); toast("The notetaker is leaving the call"); });
    const h = location.hash; setTimeout(() => { if (location.hash === h) viewMeeting(id); }, 2500);
    return;
  }
  if (v.status === "failed") {
    app.innerHTML = `${crumb}<h1>${esc(v.kind_label)}</h1><p class="sub">${esc(v.when || "")}</p>
      <div class="card"><p class="bad-text"><b>The note couldn't be written.</b> ${esc(v.error || "")}</p>
      <div class="modal-actions"><button id="mretry">Try again</button><button class="secondary danger" id="mdel">Throw it away</button></div></div>
      ${v.transcript ? `<details class="card tx" open><summary>What was typed out</summary>${txView(v.transcript)}</details>` : ""}`;
    $("#mretry").onclick = async () => { await api(`/api/meetings/${id}/write-now`, { method: "POST" }); viewMeeting(id); };
    $("#mdel").onclick = async () => { if (!await askConfirm("Throw this away?")) return; await api(`/api/meetings/${id}`, { method: "DELETE" }); location.hash = "#/"; };
    return;
  }
  if (v.status === "saved") {
    app.innerHTML = `${crumb}<h1>${esc(v.title || v.kind_label)}</h1><p class="sub">${esc(v.when || "")}</p>
      <div class="card saved-card"><div class="ok-ic">✓</div><div class="grow"><b>Filed on ${esc(v.matter.ref)}, ${esc(v.matter.client)}</b><div class="muted">In the Attendance notes folder, as a Word document.</div></div>
        <a class="btn secondary" href="#/matter/${v.matter.id}">Open the matter</a>${v.client_summary ? `<button id="mtell">Send the client a recap</button>` : ""}</div>
      <div class="card note-view">${renderMd(v.note)}</div>`;
    $("#mtell") && ($("#mtell").onclick = () => tellRecap(v));
    return;
  }
  // ready: check and file
  const S = { note: v.note, edit: false, sugg: v.suggestions.map((s) => ({ ...s })), matter: v.matter };
  const people = await api("/api/people").catch(() => [ME.name]);
  app.innerHTML = `${crumb}<div class="mhead"><div class="grow"><h1>${esc(v.title || v.kind_label)}</h1><p class="sub" style="margin:0">${esc(v.kind_label)} · ${esc(v.when || "")}${v.languages && v.languages !== "English" ? " · " + esc(v.languages) : ""}</p></div></div>
    <div class="meet2">
      <div><div class="card note-card"><div class="nc-head"><b>Attendance note</b><span class="pill">Written by AI: check it</span><span class="grow"></span><button class="secondary small" id="nedit">Change the wording</button></div>
        <div id="nbody" class="note-view"></div></div>
        ${v.transcript ? `<details class="card tx"><summary>What was typed out from the recording</summary>${txView(v.transcript)}</details>` : ""}
        ${v.typed_notes ? `<details class="card tx"><summary>Your own notes from the meeting</summary><pre class="txt">${esc(v.typed_notes)}</pre></details>` : ""}</div>
      <aside class="card file-it"><h3>File it</h3>
        <label>Matter</label><div id="fmat"></div>
        <div id="fsug"></div>
        <label class="tick"><input type="checkbox" id="fkt" ${v.transcript ? "checked" : "disabled"}> Keep the typed-out recording on the file</label>
        ${v.source === "pasted" ? "" : `<label class="tick"><input type="checkbox" id="fka"> Keep the sound recording on the file</label>`}
        <button id="fsave" class="full">Save to the matter</button>
        <button id="fdel" class="link danger full">Throw it away</button>
        <p class="fine">AI cost for this note: £${(v.cost_gbp || 0).toFixed(2)}</p></aside></div>`;
  const drawNote = () => { $("#nbody").innerHTML = S.edit ? `<textarea id="nta" rows="26">${esc(S.note)}</textarea><p class="fine">Headings start with ##. Lines starting with - are bullets.</p>` : renderMd(S.note);
    $("#nedit").textContent = S.edit ? "Done" : "Change the wording";
    if (S.edit) $("#nta").oninput = (e) => (S.note = e.target.value); };
  $("#nedit").onclick = () => { S.edit = !S.edit; drawNote(); };
  drawNote();
  const drawMatter = () => {
    $("#fmat").innerHTML = S.matter ? `<div class="chosen">${esc(S.matter.ref)} ${esc(S.matter.client)}<small>${esc(S.matter.title)}</small><button class="link" id="fmch">Change</button></div>
      ${!v.matter_id && v.suggested_matter_id === S.matter.id ? `<p class="fine">Vellum worked this out from what was said. Check it's right.</p>` : ""}`
      : `<input id="fmq" placeholder="Type a client or reference" autocomplete="off"><div class="pick" id="fmql"></div><p class="fine">Vellum couldn't tell which matter this was about.</p>`;
    if (S.matter) $("#fmch").onclick = () => { S.matter = null; drawMatter(); };
    else { const get = matterPicker($("#fmq"), $("#fmql")); $("#fmql").addEventListener("click", () => setTimeout(async () => { const mid = get(); if (mid) { const mm = await api("/api/matters/" + mid); S.matter = { id: mm.id, ref: mm.ref, client: mm.client.name, title: mm.title }; drawMatter(); } }, 0)); }
  };
  drawMatter();
  const who = (sel) => `<select data-f="person">${people.map((p) => `<option ${p === sel ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>`;
  const row = (s, i) => {
    const box = `<input type="checkbox" data-i="${i}" ${s.on ? "checked" : ""}>`;
    if (s.kind === "time") return `<div class="sg">${box}<div class="grow"><b>Record the time</b><div class="sg-row"><input type="number" min="6" step="6" data-f="minutes" value="${s.minutes}" class="mins"> minutes (${Math.ceil(s.minutes / 6)} units)</div><input data-f="description" value="${esc(s.description)}"></div></div>`;
    if (s.kind === "todo") return `<div class="sg">${box}<div class="grow"><b>To-do</b><input data-f="title" value="${esc(s.title)}"><div class="sg-row"><input type="date" data-f="due_date" value="${esc(s.due_date || "")}">${who(s.person)}</div></div></div>`;
    if (s.kind === "keydate") return `<div class="sg">${box}<div class="grow"><b>Key date <span class="pc-star">★</span></b><input data-f="title" value="${esc(s.title)}"><div class="sg-row"><input type="date" data-f="due_date" value="${esc(s.due_date)}"></div></div></div>`;
    if (s.kind === "need") return `<div class="sg">${box}<div class="grow"><b>Ask the client for</b><ul class="sg-list">${s.items.map((t) => `<li>${esc(t)}</li>`).join("")}</ul><div class="fine">They go on the matter's checklist, so chasers can ask for them.</div></div></div>`;
    if (s.kind === "stage") return `<div class="sg">${box}<div class="grow"><b>Move the matter on</b><div>to “${esc(s.stage)}”</div></div></div>`;
    return "";
  };
  $("#fsug").innerHTML = S.sugg.length ? `<div class="sg-head">Also do these <span class="muted">(untick anything you don't want)</span></div>${S.sugg.map(row).join("")}` : "";
  $("#fsug").addEventListener("input", (e) => {
    const sg = e.target.closest(".sg"); if (!sg) return;
    const i = +sg.querySelector("[data-i]").dataset.i;
    if (e.target.dataset.i !== undefined) S.sugg[i].on = e.target.checked;
    else if (e.target.dataset.f) { S.sugg[i][e.target.dataset.f] = e.target.type === "number" ? +e.target.value : e.target.value;
      if (e.target.dataset.f === "minutes") e.target.parentElement.lastChild.textContent = ` minutes (${Math.ceil((+e.target.value || 0) / 6)} units)`; }
  });
  $("#fdel").onclick = async () => { if (!await askConfirm("Throw this note away? The recording is deleted too.")) return; await api(`/api/meetings/${id}`, { method: "DELETE" }); toast("Thrown away"); location.hash = "#/"; };
  $("#fsave").onclick = async () => {
    if (!S.matter) return toast("Choose the matter first.", true);
    const btn = $("#fsave"); btn.disabled = true; btn.textContent = "Saving…";
    try {
      const r = await api(`/api/meetings/${id}/save`, { method: "POST", body: { matter_id: S.matter.id, note: S.note, picks: S.sugg.filter((s) => s.on),
        keep_transcript: $("#fkt").checked, keep_audio: !!$("#fka")?.checked } });
      toast("Saved to " + S.matter.ref + (r.done.length ? ". " + r.done.join(", ") : ""));
      viewMeeting(id);
    } catch (e) { toast(e.message, true); btn.disabled = false; btn.textContent = "Save to the matter"; }
  };
}
async function tellRecap(v) {
  const m = await api("/api/matters/" + v.matter.id);
  const first = (m.client.name || "").split(" ")[0];
  sendToClient(m, { subject: `Our ${v.kind === "call" ? "call" : "meeting"} today`, body: `Dear ${first},\n\nThank you for your time today. Here is a short recap.\n\n${v.client_summary}\n\nPlease get in touch if anything here isn't right.\n\nKind regards,\n${ME.name}` },
    { kind: "update", title: "Send the client a recap" });
}

// ---------- calls on the calendar, the notetaker, and who said what ----------
function calCat(e) { return e.kind === "booking" ? "booking" : e.kind === "meeting" ? "meet" : e.kind === "key date" ? "key" : "task"; }
const PLATFORM = { meet: "Google Meet", zoom: "Zoom", teams: "Teams" };
function botLine(e) {
  const st = e.bot_status;
  if (st === "joining") return "The notetaker is joining the call";
  if (st === "waiting") return "The notetaker is waiting to be let in";
  if (st === "in_call") return "The notetaker is in the call, taking notes";
  if (st === "done") return "The notetaker took notes of this call";
  if (st === "not_admitted" || st === "failed") return e.bot_error || "The notetaker couldn't join";
  if (e.platform !== "meet") return e.link ? `The notetaker joins Google Meet calls only. For ${PLATFORM[e.platform] || "this call"}, take notes on this computer.` : "";
  return e.notetaker ? "The notetaker will join when the call starts" : "The notetaker won't join this call";
}
function txView(t) {
  // "[00:12] Sonia Ahmed: words" -> time, name (a ~ means the AI's best guess), words
  return `<div class="txv">${(t || "").split("\n").filter((l) => l.trim()).map((l) => {
    const m = l.match(/^\[(\d+:\d{2})\]\s(?:([A-Z][^:\[\]{}]{0,40}?)(~?):\s)?(.*)$/);
    if (!m) return `<p>${esc(l)}</p>`;
    return `<p><span class="ts">${m[1]}</span>${m[2] ? `<b class="who${m[3] ? " guess" : ""}" title="${m[3] ? "Best guess from what was said" : "From the call"}">${esc(m[2])}</b>` : ""}<span>${esc(m[4])}</span></p>`;
  }).join("")}</div>`;
}
function meetPopover(e, el) {
  const p = document.createElement("div"); p.className = "gpop";
  const when = new Date(e.date + "T00:00").toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }) + (e.time ? ` · ${e.time}${e.end ? " – " + e.end : ""}` : "");
  const mt = e.meeting, live = e.id && !mt?.status;
  const people = (e.attendees || []).map((a) => a.name || a.email).filter(Boolean);
  const canBot = e.id && e.platform === "meet" && !["done", "in_call", "waiting", "joining"].includes(e.bot_status) && e.starts_in_min > -60;
  p.innerHTML = `<div class="gpop-bar"><button class="icon gpx" title="Close">×</button></div>
    <div class="gpop-row"><span class="sq meet"></span><div><div class="gpop-t">${esc(e.title)}</div><div class="muted">${esc(when)}</div></div></div>
    ${e.link ? `<div class="gpop-row"><span class="ic">${ICON.rec}</span><div><a href="${esc(e.link)}" target="_blank" rel="noopener">Join ${esc(PLATFORM[e.platform] || "the call")}</a></div></div>` : ""}
    ${people.length ? `<div class="gpop-row"><span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0M16 4.5a3.5 3.5 0 0 1 0 7M21.5 20a6.5 6.5 0 0 0-4-6"/></svg></span><div class="small">${people.slice(0, 6).map(esc).join(", ")}${people.length > 6 ? ` and ${people.length - 6} more` : ""}</div></div>` : ""}
    <div class="gpop-row"><span class="ic">${FOLDER_ICON}</span><div>${e.matter_id ? `<a href="#/matter/${e.matter_id}">${esc(e.client)}</a> <span class="muted">${esc(e.ref || "")}</span>` : `<span class="muted">No matter linked</span>`}${e.id ? ` <button class="link small" id="gpm">${e.matter_id ? "Change" : "Link a matter"}</button>` : ""}</div></div>
    ${mt && mt.tldr ? `<div class="gpop-tldr"><span class="eyebrow">In short</span><p>${esc(mt.tldr)}</p></div>` : ""}
    ${e.id && !mt?.tldr ? `<div class="gpop-row"><span class="ic"></span><div class="small ${["failed", "not_admitted"].includes(e.bot_status) ? "owed" : "muted"}">${esc(botLine(e))}</div></div>` : ""}
    <div class="gpop-acts">
      ${mt ? (mt.status === "saved" && mt.note_doc_id ? `<a class="btn small" href="#/doc/${mt.note_doc_id}">Open the full note</a>` : mt.mine ? `<a class="btn small" href="#/meeting/${mt.id}">${mt.status === "ready" ? "Check and file the note" : "See progress"}</a>` : "") : ""}
      ${canBot && !mt ? (e.notetaker ? `<button class="secondary small" id="gpno">Don't send the notetaker</button>` : `<button class="small" id="gpyes">Send the notetaker</button>`) : ""}
      ${canBot && e.starts_in_min <= 5 && !mt ? `<button class="secondary small" id="gpnow">Send it now</button>` : ""}
      ${e.id && e.bot_status === "in_call" ? `<button class="secondary small" id="gpno">Ask it to leave</button>` : ""}
      ${e.link && e.platform !== "meet" && !mt && e.starts_in_min < 30 ? `<button class="secondary small" id="gplocal">Take notes on this computer</button>` : ""}
    </div>`;
  document.body.append(p);
  const r = el.getBoundingClientRect(); const w = 360;
  let left = r.right + 8; if (left + w > innerWidth - 12) left = Math.max(12, r.left - w - 8);
  p.style.left = left + "px"; p.style.top = Math.min(innerHeight - p.offsetHeight - 12, Math.max(12, r.top - 10)) + "px";
  const close = () => { p.remove(); document.removeEventListener("mousedown", out); };
  const out = (ev) => { if (!p.contains(ev.target)) close(); };
  setTimeout(() => document.addEventListener("mousedown", out), 0);
  p.querySelector(".gpx").onclick = close;
  p.querySelectorAll("a").forEach((x) => x.addEventListener("click", close));
  const choose = (c, msg) => async () => { try { await api(`/api/cal-events/${e.id}/notetaker`, { method: "POST", body: { choice: c } }); close(); toast(msg); viewCalendar(); } catch (err) { toast(err.message, true); } };
  p.querySelector("#gpyes") && (p.querySelector("#gpyes").onclick = choose("yes", "The notetaker will join this call"));
  p.querySelector("#gpno") && (p.querySelector("#gpno").onclick = choose("no", e.bot_status === "in_call" ? "The notetaker is leaving. Your note will be ready shortly." : "The notetaker won't join this call"));
  p.querySelector("#gpnow") && (p.querySelector("#gpnow").onclick = choose("now", "The notetaker is on its way. Let it in when Meet asks."));
  p.querySelector("#gplocal") && (p.querySelector("#gplocal").onclick = () => { close(); window.open(e.link, "_blank", "noopener"); startMeeting(e.matter_id ? { id: e.matter_id, ref: e.ref, client: e.client } : null, "video"); });
  p.querySelector("#gpm") && (p.querySelector("#gpm").onclick = () => { close(); linkEventMatter(e); });
}
function linkEventMatter(e) {
  const b = openModal("Link this call to a matter", `<p class="muted" style="margin-top:0">${esc(e.title)}</p>
    <label>Matter</label><input id="lem" placeholder="Client or reference" autocomplete="off"><div class="pick" id="leml"></div>
    <div class="modal-foot">${e.matter_id ? `<button type="button" class="link" id="lemx">Unlink</button>` : ""}<button type="button" class="secondary" data-call="closeModal">Cancel</button><button id="lems">Save</button></div>`);
  const get = matterPicker(b.querySelector("#lem"), b.querySelector("#leml"));
  const save = async (mid) => { await api(`/api/cal-events/${e.id}/matter`, { method: "POST", body: { matter_id: mid } }); closeModal(); toast("Saved"); viewCalendar(); };
  b.querySelector("#lems").onclick = () => { const mid = get(); if (!mid) return toast("Pick a matter from the list", true); save(mid); };
  b.querySelector("#lemx") && (b.querySelector("#lemx").onclick = () => save(null));
}
async function myCalendar() {
  const c = await api("/api/me/calendar");
  const b = openModal("Your calendar and the notetaker", `<form class="form" id="mcf">
    <p class="muted" style="margin-top:0">Vellum reads your calendar so your calls show here, and can send a notetaker into your Google Meet calls. It only reads the calendar; it never changes it.</p>
    <label>Your calendar's secret address</label>
    <input name="ics_url" placeholder="${c.connected ? esc(c.address) : "https://calendar.google.com/calendar/ical/…/basic.ics"}" autocomplete="off">
    <p class="small muted">In Google Calendar on a computer: <b>Settings</b> › your calendar on the left › <b>Integrate calendar</b> › copy <b>Secret address in iCal format</b>. Outlook: Settings › Calendar › Shared calendars › Publish, then copy the ICS link.${c.connected ? " Leave this empty to keep the one you gave before." : ""}</p>
    ${c.problem ? `<div class="notebox small bad-text">${esc(c.problem)}</div>` : ""}
    <label>Send the notetaker to my Google Meet calls</label>
    <select name="notetaker"><option value="ask" ${c.notetaker === "ask" ? "selected" : ""}>Ask me just before each call</option><option value="auto" ${c.notetaker === "auto" ? "selected" : ""}>Always, unless I say not to</option><option value="off" ${c.notetaker === "off" ? "selected" : ""}>Never</option></select>
    <div class="notebox small">It joins as "${esc(c.firm || "Vellum")} notetaker", tells everyone in the chat that it's taking notes, and the host has to let it in. Tell clients at the start of the call too. ${c.bot_ready ? "" : "<b>It isn't installed on this server yet</b>, so for now your calls just show on the calendar."}</div>
    <div class="modal-foot">${c.connected ? `<button type="button" class="link" id="mcx" style="color:var(--bad)">Disconnect my calendar</button>` : ""}<button type="button" class="secondary" data-call="closeModal">Cancel</button><button>Save</button></div></form>`);
  const f = b.querySelector("#mcf");
  f.onsubmit = async (ev) => { ev.preventDefault();
    const body = { notetaker: f.notetaker.value }; if (f.ics_url.value.trim()) body.ics_url = f.ics_url.value.trim();
    try { const r = await api("/api/me/calendar", { method: "POST", body }); closeModal(); toast(r.events !== undefined ? `Connected: ${r.events} events in the next three weeks` : "Saved"); route(); } catch (err) { toast(err.message, true); } };
  b.querySelector("#mcx") && (b.querySelector("#mcx").onclick = async () => { if (!await askConfirm("Stop showing your calendar in Vellum?")) return; await api("/api/me/calendar", { method: "POST", body: { ics_url: "" } }); closeModal(); toast("Disconnected"); route(); });
}
// A minute or two before a call: offer the notetaker (or say it's going).
const CALL_SEEN = new Set(JSON.parse(sessionStorage.getItem("vCallSeen") || "[]"));
async function checkCalls() {
  if (!document.body.classList.contains("authed") || REC) return;
  let calls; try { calls = await api("/api/calls/soon", { bg: true }); } catch { return; }
  const c = calls.find((x) => !CALL_SEEN.has(x.id) && x.starts_in_min <= 2 && !x.meeting && !["joining", "waiting", "in_call", "done"].includes(x.bot_status) && x.join_choice !== "no");
  if (!c || $("#callprompt")) return;
  const auto = c.platform === "meet" && c.notetaker;
  const d = document.createElement("div"); d.id = "callprompt"; d.className = "callprompt";
  d.innerHTML = `<div class="cp-head"><span class="eyebrow">${c.starts_in_min > 0 ? `In ${c.starts_in_min} minute${c.starts_in_min === 1 ? "" : "s"}` : "Starting now"}</span><button class="icon" id="cpx" title="Close">×</button></div>
    <b>${esc(c.title)}</b><div class="muted small">${esc(c.time)} · ${esc(PLATFORM[c.platform] || "Call")}${c.client ? " · " + esc(c.client) : ""}</div>
    <p class="small">${auto ? "The notetaker is joining. Let it in when Meet asks." : c.platform === "meet" ? "Send the notetaker to take notes of this call?" : "Take notes of this call on this computer?"}</p>
    <div class="cp-acts">${auto ? `<button class="secondary small" id="cpno">Not this one</button>` : c.platform === "meet" ? `<button class="small" id="cpyes">Send the notetaker</button><button class="secondary small" id="cpno">Not this time</button>` : `<button class="small" id="cplocal">Take notes here</button>`}<a class="btn secondary small" href="${esc(c.link)}" target="_blank" rel="noopener" id="cpjoin">Join the call</a></div>`;
  document.body.append(d);
  const done = () => { CALL_SEEN.add(c.id); sessionStorage.setItem("vCallSeen", JSON.stringify([...CALL_SEEN])); d.remove(); };
  const pick = (choice, msg) => async () => { try { await api(`/api/cal-events/${c.id}/notetaker`, { method: "POST", body: { choice } }); toast(msg); } catch (e) { toast(e.message, true); } done(); };
  $("#cpx").onclick = done; $("#cpjoin").onclick = () => setTimeout(done, 100);
  $("#cpyes") && ($("#cpyes").onclick = pick("now", "The notetaker is on its way. Let it in when Meet asks."));
  $("#cpno") && ($("#cpno").onclick = pick("no", "The notetaker won't join this call"));
  $("#cplocal") && ($("#cplocal").onclick = () => { done(); window.open(c.link, "_blank", "noopener"); startMeeting(c.matter_id ? { id: c.matter_id, ref: c.ref, client: c.client } : null, "video"); });
}


// ---------- official forms filled from the matter ----------
// The firm keeps each blank form once. Vellum works out which detail from the file goes in each box (the AI only
// reads the blank form's box labels, never the client's details), staff check every box, and the filled PDF goes in Drafts.
async function formsPicker(m, tab) {
  let L;
  try { L = await api("/api/forms"); } catch (e) { return toast(e.message, true); }
  const area = m.area === "family" ? "family" : "immigration";
  tab = tab || "pdf";
  const tpls = L.templates.slice().sort((a, b) => (b.area === area) - (a.area === area) || a.name.localeCompare(b.name));
  const lib = (L.library || []).filter((x) => !x.template_id && (x.area === area || !x.area));
  const links = L.links.filter((x) => (x.area === area || !x.area) && !(L.library || []).some((y) => y.code === x.code));
  const online = L.online.filter((o) => o.area === area);
  const b = openModal("Fill a form", `<div class="formspick">
    <div class="seg" style="margin-bottom:12px"><button data-tab="pdf" class="${tab === "pdf" ? "on" : ""}">PDF forms</button><button data-tab="online" class="${tab === "online" ? "on" : ""}">Online forms</button></div>
    ${tab === "pdf" ? `
      <p class="muted small" style="margin-top:0">Vellum fills the form from ${esc(firstName(m))}'s file. You check every box before it's saved, and the filled form goes in Drafts, still editable.</p>
      ${tpls.length ? `<div class="formlist">${tpls.map((t) => `<div class="formrow">
          <div class="grow"><b>${esc(t.name)}</b> ${t.area ? `<span class="pill ${t.area === "family" ? "fam" : "imm"}">${t.area === "family" ? "Family" : "Immigration"}</span>` : ""}
            <div class="muted small">${t.boxes} boxes · Vellum knows what goes in ${t.matched}${t.used ? ` · used ${t.used} time${t.used === 1 ? "" : "s"}` : ""}</div></div>
          <button class="small" data-fill="${t.id}">Fill for this matter</button><button class="secondary small" data-more="${t.id}" aria-label="More">${ICON.more}</button></div>`).join("")}</div>` : ""}
      ${lib.length ? `<h4 class="formhead">${tpls.length ? "More official forms" : "Official forms"} <span class="muted small">Vellum gets the blank from gov.uk the first time</span></h4>
        <div class="formlist">${lib.map((x) => `<div class="formrow"><div class="grow"><b>${esc(x.code)}</b> <span>${esc(x.what)}</span></div>
          <button class="small" data-official="${esc(x.code)}">Fill for this matter</button></div>`).join("")}</div>` : ""}
      <details class="formadd" ${tpls.length ? "" : "open"}><summary>Add a blank form</summary>
        <div class="row" style="margin-top:8px"><div><label>The blank PDF</label><input type="file" id="fpdf" accept="application/pdf,.pdf"></div>
          <div><label>Name <span class="muted">(optional)</span></label><input id="fname" placeholder="e.g. C100 child arrangements"></div>
          <div style="max-width:170px"><label>Area</label><select id="farea"><option value="family" ${area === "family" ? "selected" : ""}>Family</option><option value="immigration" ${area === "immigration" ? "selected" : ""}>Immigration</option></select></div></div>
        <p class="muted small">${L.ai ? "Vellum reads the boxes and the AI works out which detail goes in each. The AI sees only the blank form's box labels, never any client's details. It's done once per form." : "Vellum matches the boxes by their labels. With AI switched on it matches more of them."}</p>
        <button id="fadd">Add to the library</button></details>
      <details class="formadd"><summary>Where to get other blank forms</summary>
        <ul class="formlinks">${links.map((x) => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.code)}</a> <span class="muted">${esc(x.what)}</span></li>`).join("")}</ul>
        <p class="muted small">Take the fillable version (on gov.uk it often ends in "save.pdf"). Check gov.uk for whether the court or tribunal wants it made online instead.</p></details>`
    : `<p class="muted small" style="margin-top:0">For applications made online: everything on file, ready to copy into the form, and a list of what the form will ask that the file doesn't have yet.</p>
      <div class="formlist">${online.map((o) => `<div class="formrow"><div class="grow"><b>${esc(o.name)}</b></div><button class="small" data-sheet="${esc(o.id)}">Answer sheet</button></div>`).join("")}</div>`}
  </div>`, { wide: true });
  b.querySelectorAll("[data-tab]").forEach((x) => (x.onclick = () => formsPicker(m, x.dataset.tab)));
  b.querySelectorAll("[data-fill]").forEach((x) => (x.onclick = () => formFill(m, +x.dataset.fill, "applicant")));
  b.querySelectorAll("[data-official]").forEach((x) => (x.onclick = async () => {
    x.disabled = true; x.textContent = "Getting it from gov.uk…";
    try { const r = await api("/api/forms/official", { method: "POST", body: { code: x.dataset.official } }); formFill(m, r.id, "applicant"); }
    catch (e) { x.disabled = false; x.textContent = "Fill for this matter"; toast(e.message, true); }
  }));
  b.querySelectorAll("[data-sheet]").forEach((x) => (x.onclick = () => answerSheet(m, x.dataset.sheet)));
  b.querySelectorAll("[data-more]").forEach((x) => (x.onclick = (e) => {
    e.stopPropagation();
    const t = tpls.find((y) => y.id === +x.dataset.more), r = x.getBoundingClientRect();
    const items = [{ label: "Open the blank form", fn: () => window.open(`/api/forms/${t.id}/blank`, "_blank", "noopener") },
      { label: "Rename…", fn: async () => { const n = await askText("Name for this form", t.name); if (!n) return; try { await api(`/api/forms/${t.id}`, { method: "PATCH", body: { name: n } }); formsPicker(m); } catch (er) { toast(er.message, true); } } }];
    if (t.code) items.push({ label: "Get the newest version from gov.uk", fn: async () => { toast("Checking gov.uk…"); try { const r2 = await api(`/api/forms/${t.id}/latest`, { method: "POST" }); toast(r2.newer ? `Updated to gov.uk's newest version. Vellum knows what goes in ${r2.matched} boxes` : "You have the newest version"); formsPicker(m); } catch (er) { toast(er.message, true); } } });
    else if (t.source_url) items.push({ label: "Check gov.uk for a newer version", fn: () => window.open(t.source_url, "_blank", "noopener") });
    if (ME && ME.role === "admin") items.push("-",
      { label: L.ai ? "Work out the boxes again with AI" : "Work out the boxes again", fn: async () => { toast("Working it out…"); try { const r2 = await api(`/api/forms/${t.id}/rework`, { method: "POST" }); toast(`Vellum knows what goes in ${r2.matched} boxes`); formsPicker(m); } catch (er) { toast(er.message, true); } } },
      { label: "Remove from the library", fn: async () => { if (!await askConfirm(`Remove ${t.name} from the form library? Forms already filled stay on their matters.`)) return; try { await api(`/api/forms/${t.id}`, { method: "DELETE" }); formsPicker(m); } catch (er) { toast(er.message, true); } } });
    showMenu(r.left, r.bottom + 4, items);
  }));
  const add = b.querySelector("#fadd");
  if (add) add.onclick = async () => {
    const f = b.querySelector("#fpdf").files[0];
    if (!f) return toast("Choose the blank PDF first", true);
    const fd = new FormData();
    fd.append("file", f); fd.append("name", b.querySelector("#fname").value.trim()); fd.append("area", b.querySelector("#farea").value);
    add.disabled = true; add.textContent = L.ai ? "Reading the form (about a minute for a long one)…" : "Reading the form…";
    try { const r = await api("/api/forms", { method: "POST", body: fd }); toast(`${r.name}: ${r.boxes} boxes, Vellum knows what goes in ${r.matched}`); formFill(m, r.id, "applicant"); }
    catch (e) { add.disabled = false; add.textContent = "Add to the library"; toast(e.message, true); }
  };
}

async function formFill(m, tid, clientIs) {
  let P;
  try { P = await api(`/api/matters/${m.id}/forms/${tid}?client_is=${clientIs}`); } catch (e) { return toast(e.message, true); }
  const rows = P.rows.map((r) => ({ ...r, changed: false }));
  const keyLabel = Object.fromEntries(P.keys.map((k) => [k.key, k.label]));
  const keyOpts = `<option value="">Nothing from the file</option>` + P.keys.map((k) => `<option value="${esc(k.key)}">${esc(k.label)}</option>`).join("");
  let show = "auto";
  const b = openModal(P.template.name, `<div class="formfill">
    <div class="ffhead"><div class="grow"><span class="muted small">${esc(firstName(m))} is the</span>
      <div class="seg mini"><button data-ci="applicant" class="${clientIs === "applicant" ? "on" : ""}">Applicant</button><button data-ci="respondent" class="${clientIs === "respondent" ? "on" : ""}">Respondent</button></div></div>
      <div class="seg mini" id="ffshow"></div></div>
    <p class="muted small" id="ffsum"></p>
    ${P.ask.length ? `<div class="notebox small ffask"><b>Not on file:</b> ${P.ask.map(esc).join(" · ")} <button class="link" id="ffask">Add to "ask the client for"</button></div>` : ""}
    <div class="fftable"><table class="ffrows"><thead><tr><th style="width:44px">Page</th><th>Box on the form</th><th style="width:30%">Detail from the file</th><th style="width:30%">What goes in</th></tr></thead><tbody id="ffb"></tbody></table></div>
    <div class="modal-foot"><a class="muted small" href="/api/forms/${tid}/blank" target="_blank" rel="noopener">Open the blank form</a><span class="grow"></span>
      <button class="secondary" id="ffcancel">Cancel</button><button id="ffsave">Save filled form to Drafts</button></div></div>`, { wide: true });
  const visible = (r) => show === "all" || (show === "auto" ? (r.value || r.key || r.missing) : (r.missing && !r.value));
  const control = (r, i) => {
    if (r.type === "checkbox" || r.type === "radio" || r.type === "choice") {
      const opts = r.options.map((o) => `<option value="${esc(o)}" ${o === r.value ? "selected" : ""}>${esc(r.type === "choice" ? o : o.replace(/^\//, ""))}</option>`).join("");
      return `<select data-v="${i}"><option value="">${r.type === "checkbox" ? "Leave unticked" : "Leave blank"}</option>${opts}</select>`;
    }
    return r.multiline || (r.value || "").length > 60 ? `<textarea data-v="${i}" rows="2"${r.max_len ? ` maxlength="${r.max_len}"` : ""}>${esc(r.value)}</textarea>`
      : `<input data-v="${i}" value="${esc(r.value)}"${r.max_len ? ` maxlength="${r.max_len}"` : ""}>`;
  };
  const draw = () => {
    const filled = rows.filter((r) => r.value).length, need = rows.filter((r) => r.missing && !r.value).length;
    b.querySelector("#ffshow").innerHTML = [["auto", `Filled (${filled})`], ["need", `Not on file (${need})`], ["all", `All boxes (${rows.length})`]]
      .map(([k, l]) => `<button data-show="${k}" class="${show === k ? "on" : ""}">${l}</button>`).join("");
    b.querySelector("#ffsum").textContent = `Vellum filled ${filled} of ${rows.length} boxes from the file. Check each one; change anything, or type in any box. Boxes for signatures, payment and court use are left for you.`;
    b.querySelector("#ffb").innerHTML = rows.map((r, i) => visible(r) ? `<tr class="${r.missing && !r.value ? "ffmiss" : ""}">
      <td class="muted small">${r.page < 999 ? r.page : ""}</td>
      <td><div>${esc(r.label)}</div>${r.path && r.path !== r.label && r.path.includes("›") ? `<div class="muted small">${esc(r.path)}</div>` : ""}</td>
      <td>${r.type === "text" || r.type === "choice" ? `<button class="ffkey${r.key ? "" : " none"}" data-k="${i}">${esc(r.key ? keyLabel[r.key] || r.key : "Nothing from the file")}</button>` : `<span class="muted small">${r.key ? esc(keyLabel[r.key] || r.key) : "Tick box: your choice"}</span>`}
        ${r.typed ? `<div class="muted small">Typed by hand last time</div>` : ""}</td>
      <td>${control(r, i)}${r.missing && !r.value ? `<div class="muted small">Not on file yet</div>` : ""}</td></tr>` : "").join("")
      || `<tr><td colspan="4" class="muted">Nothing to show here. Try "All boxes".</td></tr>`;
    b.querySelectorAll("[data-show]").forEach((x) => (x.onclick = () => { show = x.dataset.show; draw(); }));
    b.querySelectorAll("[data-v]").forEach((x) => (x.oninput = x.onchange = () => { rows[+x.dataset.v].value = x.value; rows[+x.dataset.v].typed = true; }));
    b.querySelectorAll("[data-k]").forEach((x) => (x.onclick = () => {
      const i = +x.dataset.k, r = rows[i];
      const sel = document.createElement("select");
      sel.innerHTML = keyOpts; sel.value = r.key || "";
      x.replaceWith(sel); sel.focus();
      sel.onchange = () => {
        r.key = sel.value; r.changed = true; r.typed = false;
        let v = r.key ? (P.facts[r.key] || "") : "";
        if (r.type === "choice") v = r.options.find((o) => o.toLowerCase() === v.toLowerCase()) || "";
        r.value = r.max_len ? v.slice(0, r.max_len) : v;
        r.missing = !!r.key && !r.value;
        draw();
      };
      sel.onblur = () => setTimeout(draw, 150);
    }));
  };
  draw();
  b.querySelectorAll("[data-ci]").forEach((x) => (x.onclick = () => x.dataset.ci !== clientIs && formFill(m, tid, x.dataset.ci)));
  b.querySelector("#ffcancel").onclick = closeModal;
  const ask = b.querySelector("#ffask");
  if (ask) ask.onclick = async () => {
    try { const r = await api(`/api/matters/${m.id}/needs`, { method: "POST", body: { items: P.ask } }); toast(r.added ? `Added ${r.added} to "ask the client for"` : "Already on the list"); ask.remove(); }
    catch (e) { toast(e.message, true); }
  };
  const save = b.querySelector("#ffsave");
  save.onclick = async () => {
    save.disabled = true; save.textContent = "Filling the form…";
    const body = { client_is: clientIs, rows: rows.filter((r) => r.value || r.key || r.changed || r.typed).map((r) => ({ name: r.name, key: r.key || "", value: r.value || "", changed: r.changed })) };
    try {
      const r = await api(`/api/matters/${m.id}/forms/${tid}`, { method: "POST", body });
      closeModal(); toast(`Saved to Drafts: ${r.filename}${r.learned ? ". Vellum will remember your changes for this form" : ""}`);
      window.open(`/api/documents/${r.document_id}/file`, "_blank", "noopener");
      route();
    } catch (e) { save.disabled = false; save.textContent = "Save filled form to Drafts"; toast(e.message, true); }
  };
}

async function answerSheet(m, sid) {
  let S;
  try { S = await api(`/api/matters/${m.id}/answer-sheets/${encodeURIComponent(sid)}`); } catch (e) { return toast(e.message, true); }
  const asks = [...S.ask.map((a) => ({ ...a, missing: true })), ...S.gather];
  const b = openModal(S.name, `<div class="answersheet">
    <p class="muted small" style="margin-top:0">Open the online form next to this and copy each answer across. <a href="${esc(S.url)}" target="_blank" rel="noopener">Open the form on gov.uk</a></p>
    <div class="asgrid">${S.groups.map((g) => `<div class="card asgroup"><h4>${esc(g.label)}</h4>${g.items.map((it) => `<div class="asrow"><span class="muted small">${esc(it.label)}</span>
      ${it.value ? `<span class="asval">${esc(it.value)}</span><button class="link small" data-copy="${esc(it.value)}">Copy</button>` : `<span class="muted small">Not on file</span>`}</div>`).join("")}</div>`).join("")}</div>
    <h4 style="margin-top:18px">The form will also ask for</h4>
    <div class="asask">${asks.map((a, i) => `<label class="tick"><input type="checkbox" data-a="${i}" ${a.listed ? "disabled" : a.missing ? "checked" : ""}> ${esc(a.item)}${a.listed ? ` <span class="pill">already asked</span>` : a.missing ? ` <span class="pill warn">not on file</span>` : ""}</label>`).join("")}</div>
    <div class="modal-foot"><button class="secondary" id="asback">Back</button><span class="grow"></span><button id="asadd">Add ticked items to "ask the client for"</button></div></div>`, { wide: true });
  b.querySelector("#asback").onclick = () => formsPicker(m, "online");
  b.querySelector("#asadd").onclick = async () => {
    const items = [...b.querySelectorAll("[data-a]:checked:not(:disabled)")].map((x) => asks[+x.dataset.a].item);
    if (!items.length) return toast("Tick what to ask for first", true);
    try { const r = await api(`/api/matters/${m.id}/needs`, { method: "POST", body: { items } }); toast(`Added ${r.added} to "ask the client for"`); answerSheet(m, sid); }
    catch (e) { toast(e.message, true); }
  };
}

boot();
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js");
