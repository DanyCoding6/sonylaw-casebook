// Vellum for Windows: the firm's Vellum in its own window, with a proper title bar, taskbar shortcuts, notifications,
// search of this computer, and quiet updates. It shows the firm's own Vellum (on the office PC or the web address);
// nothing about the firm is built in.
const { app, BrowserWindow, Menu, Notification, clipboard, ipcMain, nativeImage, net, powerMonitor, screen, session, shell } = require("electron");
const fs = require("fs");
const path = require("path");
const { pathToFileURL } = require("url");
const config = require("./config");
const finder = require("./finder");

const AUMID = "app.vellum.desktop";
const NAVY = "#13223a", LIGHT = "#ece5d3";
const BAR = 48;                                   // the title bar's height, matched by the page's top bar
const PAGES = path.join(__dirname, "..", "pages");
const PAGES_URL = pathToFileURL(PAGES + path.sep).href;
const ICON = path.join(__dirname, "..", "build", "icon.png");

if (process.env.VELLUM_USER_DATA) app.setPath("userData", process.env.VELLUM_USER_DATA);
app.setAppUserModelId(AUMID);

// ---------- a small log, for when something needs looking into ----------
const LOG = path.join(app.getPath("userData"), "logs", "vellum.log");
function log(msg) {
  try {
    fs.mkdirSync(path.dirname(LOG), { recursive: true });
    if (fs.existsSync(LOG) && fs.statSync(LOG).size > 1024 * 1024) fs.renameSync(LOG, LOG + ".old");
    fs.appendFileSync(LOG, `${new Date().toISOString()} ${msg}\n`);
  } catch {}
}
finder.setLog((m) => log("search: " + m));

let win = null;
let retryTimer = null, retryDelay = 5000;
let pending = null;                               // a jump-list or vellum:// request waiting for the page
let updateReady = null;
let lastCounts = { todo: 0, alerts: 0 };

const origin = () => config.server();
const sameOrigin = (url) => { try { return new URL(url).origin === origin(); } catch { return false; } };
const isLocalPage = (url) => typeof url === "string" && url.startsWith(PAGES_URL);

// ---------- one copy of Vellum at a time ----------
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", (_e, argv) => {
    if (win) { if (win.isMinimized()) win.restore(); win.show(); win.focus(); }
    const r = requestFrom(argv);
    if (r) run(r);
  });
  app.whenReady().then(start);
}

// vellum://matter/12, vellum://ask, vellum://search?q=passport, or --route=new from the taskbar jump list
function requestFrom(argv) {
  const a = (argv || []).find((x) => /^vellum:\/\//i.test(x) || x.startsWith("--route="));
  if (!a) return null;
  let route, q = "";
  if (a.startsWith("--route=")) route = a.slice(8);
  else {
    try { const u = new URL(a); route = (u.hostname + u.pathname).replace(/^\/+|\/+$/g, ""); q = u.searchParams.get("q") || ""; } catch { return null; }
  }
  route = String(route || "").toLowerCase();
  if (route === "ask") return { do: "ask" };
  if (route === "search") return { do: "search", q: q.slice(0, 200) };
  if (route === "alerts") return { do: "alerts" };
  if (route === "new") return { hash: "#/new" };
  if (/^[a-z0-9/_-]{0,80}$/.test(route)) return { hash: "#/" + route };
  return null;
}

function run(r) {
  if (win && sameOrigin(win.webContents.getURL()) && !win.webContents.isLoading()) win.webContents.send("vellum:command", r);
  else pending = r;
}

// ---------- the window ----------
function savedBounds() {
  const b = config.load().window?.bounds;
  if (!b || !b.width || !b.height) return null;
  const visible = screen.getAllDisplays().some((d) => {
    const w = d.workArea;
    return b.x < w.x + w.width - 80 && b.x + b.width > w.x + 80 && b.y >= w.y - 10 && b.y < w.y + w.height - 80;
  });
  return visible ? b : null;                        // a screen that's been unplugged: start on the main one
}

function createWindow() {
  const b = savedBounds();
  const first = !config.load().window;
  win = new BrowserWindow({
    width: b?.width || 1440, height: b?.height || 900, x: b?.x, y: b?.y,
    minWidth: 1100, minHeight: 700, show: false, title: "Vellum", icon: ICON, backgroundColor: NAVY,
    titleBarStyle: "hidden",
    titleBarOverlay: { color: NAVY, symbolColor: LIGHT, height: BAR },
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true, sandbox: true, nodeIntegration: false, webviewTag: false,
      spellcheck: true, backgroundThrottling: false,
    },
  });
  win.once("ready-to-show", () => {
    if (first || config.load().window?.maximized) win.maximize();
    win.show();
  });
  const remember = () => {
    if (!win || win.isDestroyed() || win.isMinimized() || win.isFullScreen()) return;
    config.save({ window: { bounds: win.getNormalBounds(), maximized: win.isMaximized() } });
  };
  let t = null;
  const soon = () => { clearTimeout(t); t = setTimeout(remember, 600); };
  win.on("resize", soon); win.on("move", soon); win.on("maximize", remember); win.on("unmaximize", remember);
  win.on("close", remember);
  win.on("closed", () => { win = null; });
  win.on("focus", () => win.flashFrame(false));

  const wc = win.webContents;
  wc.on("did-fail-load", (_e, code, desc, url, isMain) => {
    if (!isMain || code === -3) return;             // -3: replaced by another page, not a failure
    log(`couldn't load ${url}: ${code} ${desc}`);
    offline(code <= -200 && code >= -299 ? "cert" : "down");
  });
  wc.on("did-finish-load", () => {
    const url = wc.getURL();
    if (!sameOrigin(url)) return;
    wc.setZoomLevel(config.load().zoom || 0);
    if (pending) { const r = pending; pending = null; setTimeout(() => wc.send("vellum:command", r), 900); }
  });
  wc.on("render-process-gone", (_e, d) => {
    log(`page stopped: ${d.reason}`);
    if (d.reason !== "clean-exit") setTimeout(connect, 1000);
  });
  wc.on("before-input-event", (e, i) => keys(e, i));
  return win;
}

// Keyboard: zoom, reload, back and forward, full screen.
function keys(e, i) {
  if (i.type !== "keyDown") return;
  const wc = win.webContents, ctrl = i.control || i.meta, k = i.key;
  const zoom = (z) => { wc.setZoomLevel(z); config.save({ zoom: z }); };
  if (ctrl && (k === "=" || k === "+")) { zoom(Math.min(wc.getZoomLevel() + 0.5, 4)); e.preventDefault(); }
  else if (ctrl && k === "-") { zoom(Math.max(wc.getZoomLevel() - 0.5, -3)); e.preventDefault(); }
  else if (ctrl && k === "0") { zoom(0); e.preventDefault(); }
  else if (k === "F5" || (ctrl && k.toLowerCase() === "r")) { i.shift ? wc.reloadIgnoringCache() : wc.reload(); e.preventDefault(); }
  else if (i.alt && k === "ArrowLeft" && wc.navigationHistory.canGoBack()) { wc.navigationHistory.goBack(); e.preventDefault(); }
  else if (i.alt && k === "ArrowRight" && wc.navigationHistory.canGoForward()) { wc.navigationHistory.goForward(); e.preventDefault(); }
  else if (k === "F11") { win.setFullScreen(!win.isFullScreen()); e.preventDefault(); }
  else if (ctrl && i.shift && k.toLowerCase() === "i" && (!app.isPackaged || process.env.VELLUM_DEVTOOLS)) wc.toggleDevTools();
}

// ---------- local pages: loading, offline, set-up ----------
function local(page, params = {}) {
  stopRetry();
  return win.loadFile(path.join(PAGES, page), { query: params }).catch(() => {});
}

// Is Vellum answering at this address? (It must be Vellum, not just any website.)
async function reachable(addr, ms = 7000) {
  if (!addr) return { ok: false, why: "none" };
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), ms);
  try {
    const r = await net.fetch(addr + "/manifest.webmanifest", { cache: "no-store", signal: ctl.signal, redirect: "error" });
    if (!r.ok) return { ok: false, why: "notvellum" };
    const m = await r.json().catch(() => ({}));
    return m && m.name === "Vellum" ? { ok: true } : { ok: false, why: "notvellum" };
  } catch (e) {
    const s = String(e && (e.message || e));
    return { ok: false, why: /CERT|SSL|certificate/i.test(s) ? "cert" : "down", detail: s.slice(0, 200) };
  } finally {
    clearTimeout(t);
  }
}

async function connect() {
  const addr = origin();
  if (!addr) return setup();
  if (!isLocalPage(win.webContents.getURL())) await local("loading.html");
  const r = await reachable(addr);
  if (!win) return;
  if (r.ok) {
    stopRetry(); retryDelay = 5000;
    const hash = pending?.hash || "";
    if (hash) pending = null;                      // the address itself opens the right page
    return win.loadURL(addr + "/" + hash).catch(() => {});
  }
  log(`Vellum not reachable at ${addr}: ${r.why} ${r.detail || ""}`);
  offline(r.why);
}

function offline(why) {
  local("offline.html", { addr: origin() || "", why });
  stopRetry();
  retryTimer = setTimeout(async () => {
    retryTimer = null;
    const r = await reachable(origin());
    if (r.ok) { retryDelay = 5000; connect(); } else { retryDelay = Math.min(retryDelay * 2, 60000); offline(r.why); }
  }, retryDelay);
}
function stopRetry() { if (retryTimer) clearTimeout(retryTimer); retryTimer = null; }

async function setup(message = "") {
  stopRetry();
  let addr = origin() || "";
  if (!addr) {
    // on the main office PC, Vellum is on this same computer
    const here = "https://localhost:8765";
    if ((await reachable(here, 2500)).ok) addr = here;
  }
  local("setup.html", { addr, message, version: app.getVersion() });
}

// ---------- safety: only Vellum's own pages, only the microphone and notifications ----------
function lockDown(ses) {
  ses.setPermissionRequestHandler((wc, perm, done, d) => {
    const from = d.requestingUrl || wc.getURL();
    if (!sameOrigin(from)) return done(false);
    if (perm === "media") return done((d.mediaTypes || []).length > 0 && d.mediaTypes.every((t) => t === "audio"));
    done(perm === "notifications" || perm === "clipboard-sanitized-write");
  });
  ses.setPermissionCheckHandler((_wc, perm, from, d) => {
    if (!sameOrigin(from)) return false;
    if (perm === "media") return d.mediaType !== "video";
    return perm === "notifications" || perm === "clipboard-sanitized-write";
  });
  ses.setDevicePermissionHandler(() => false);
  ses.on("will-download", (_e, item) => download(item));
  try { ses.setSpellCheckerLanguages(["en-GB"]); } catch {}
}

// Downloads go to Downloads\Vellum without asking; documents then open in their own program (Word, Excel, the
// PDF reader), anything else is shown in its folder. Nothing that can run (a program or script) is ever opened.
const OPEN_EXT = new Set([".pdf", ".doc", ".docx", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".txt", ".eml", ".msg", ".ics",
  ".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp3", ".m4a", ".wav"]);
function download(item) {
  const from = item.getURL();
  const ok = sameOrigin(from) || (from.startsWith("blob:") && sameOrigin(from.slice(5)));
  if (!ok) { item.cancel(); return; }
  const dir = path.join(app.getPath("downloads"), "Vellum");
  try { fs.mkdirSync(dir, { recursive: true }); } catch {}
  const name = (item.getFilename() || "download").replace(/[\\/:*?"<>|\x00-\x1f]/g, "_").replace(/^\.+/, "").slice(0, 150) || "download";
  const ext = path.extname(name), stem = name.slice(0, name.length - ext.length);
  let target = path.join(dir, name);
  for (let i = 2; fs.existsSync(target) && i < 1000; i++) target = path.join(dir, `${stem} (${i})${ext}`);
  item.setSavePath(target);
  const doc = (from.match(/\/api\/documents\/(\d+)\/file/) || [])[1];
  item.once("done", async (_e, st) => {
    if (st !== "completed") { log(`download ${st}`); return; }
    if (doc && OFFICE_EXT.has(ext.toLowerCase())) WORD.set(target, { doc: +doc, secs: 0, seen: Date.now() });
    if (OPEN_EXT.has(ext.toLowerCase())) {
      const err = await shell.openPath(target);
      if (err) shell.showItemInFolder(target);
    } else shell.showItemInFolder(target);
  });
}

// Time in Word: while a matter's document that Vellum opened is still open in Word or Excel (Office keeps a "~$"
// owner file beside it), and the person has used the computer in the last 5 minutes and isn't in Vellum itself,
// the app tells Vellum. Vellum only suggests time from it; nothing is recorded until the person saves it.
const OFFICE_EXT = new Set([".doc", ".docx", ".rtf", ".odt", ".xls", ".xlsx"]);
const WORD = new Map();        // file -> { doc, secs, seen }
const WORD_TICK = 30;
function openInOffice(f) {
  const base = path.basename(f);
  try { return fs.readdirSync(path.dirname(f)).some((n) => n.startsWith("~$") && [base, base.slice(1), base.slice(2)].includes(n.slice(2))); }
  catch { return false; }
}
function wordTick(idle = powerMonitor.getSystemIdleTime(), inVellum = !!BrowserWindow.getFocusedWindow()) {
  for (const [f, w] of WORD) {
    if (!openInOffice(f)) { if (Date.now() - w.seen > 15 * 60e3) WORD.delete(f); continue; }
    w.seen = Date.now();
    if (idle < 300 && !inVellum) w.secs += WORD_TICK;
    if (w.secs >= 60 && win && !win.isDestroyed()) { win.webContents.send("vellum:work", { doc_id: w.doc, seconds: w.secs }); w.secs = 0; }
  }
}
setInterval(() => { try { wordTick(); } catch (e) { log("word time: " + e.message); } }, WORD_TICK * 1000).unref?.();

function openOutside(url) {
  try {
    const u = new URL(url);
    if (["https:", "http:", "mailto:", "tel:"].includes(u.protocol)) shell.openExternal(u.href);
  } catch {}
}

app.on("web-contents-created", (_e, wc) => {
  wc.on("will-navigate", (e, url) => {
    if (sameOrigin(url) || (isLocalPage(url) && isLocalPage(wc.getURL()))) return;
    e.preventDefault();
    openOutside(url);
  });
  wc.on("will-redirect", (e, url) => {
    if (sameOrigin(url) || isLocalPage(url)) return;
    e.preventDefault();
    openOutside(url);
  });
  wc.on("will-attach-webview", (e) => e.preventDefault());
  wc.setWindowOpenHandler(({ url }) => {
    if (sameOrigin(url)) {
      // documents and print views open in their own Vellum window
      return { action: "allow", overrideBrowserWindowOptions: { width: 1100, height: 900, minWidth: 600, minHeight: 400, icon: ICON,
        autoHideMenuBar: true, backgroundColor: "#ffffff", webPreferences: { contextIsolation: true, sandbox: true, nodeIntegration: false } } };
    }
    openOutside(url);
    return { action: "deny" };
  });
  wc.on("context-menu", (_e, p) => contextMenu(wc, p));
});

// Right-click: spelling suggestions (British English), cut, copy, paste.
function contextMenu(wc, p) {
  const items = [];
  if (p.misspelledWord) {
    for (const s of p.dictionarySuggestions.slice(0, 5)) items.push({ label: s, click: () => wc.replaceMisspelling(s) });
    if (!p.dictionarySuggestions.length) items.push({ label: "No spelling suggestions", enabled: false });
    items.push({ label: "Add to dictionary", click: () => wc.session.addWordToSpellCheckerDictionary(p.misspelledWord) }, { type: "separator" });
  }
  if (p.isEditable) {
    items.push({ label: "Cut", role: "cut", enabled: p.editFlags.canCut }, { label: "Copy", role: "copy", enabled: p.editFlags.canCopy },
      { label: "Paste", role: "paste", enabled: p.editFlags.canPaste }, { type: "separator" }, { label: "Select all", role: "selectAll" });
  } else if (p.selectionText && p.selectionText.trim()) {
    items.push({ label: "Copy", role: "copy" });
  }
  if (p.linkURL && /^(https?|mailto):/i.test(p.linkURL) && !sameOrigin(p.linkURL)) {
    if (items.length) items.push({ type: "separator" });
    items.push({ label: "Copy link", click: () => clipboard.writeText(p.linkURL) });
  }
  if (items.length) Menu.buildFromTemplate(items).popup({ window: BrowserWindow.fromWebContents(wc) || undefined });
}

// ---------- the bridge to Vellum's page ----------
// Every request is checked: it must come from the top of a page on this firm's Vellum address.
const fromVellum = (e) => e.senderFrame && e.senderFrame === e.sender.mainFrame && sameOrigin(e.senderFrame.url);
const fromLocal = (e) => e.senderFrame && e.senderFrame === e.sender.mainFrame && isLocalPage(e.senderFrame.url);
function guard(check, fn) {
  return async (e, ...a) => {
    if (!check(e)) throw new Error("Not allowed");
    return fn(e, ...a);
  };
}

ipcMain.on("vellum:whoami", (e) => { e.returnValue = { origin: origin(), pages: PAGES_URL, version: app.getVersion() }; });

ipcMain.handle("vellum:search", guard(fromVellum, (_e, plan) => finder.search(plan)));
ipcMain.handle("vellum:open", guard(fromVellum, async (_e, p) => {
  const f = finder.shown(p);
  if (!f) throw new Error("Search for the file again first.");
  const err = await shell.openPath(f);              // in Word, the PDF reader, etc.
  if (err) throw new Error("Windows couldn't open it: " + err);
  log("opened a file from this computer");
  return true;
}));
ipcMain.handle("vellum:reveal", guard(fromVellum, (_e, p) => {
  const f = finder.shown(p);
  if (!f) throw new Error("Search for the file again first.");
  shell.showItemInFolder(f);
  return true;
}));
ipcMain.handle("vellum:read", guard(fromVellum, async (_e, p) => {
  const r = await finder.readShown(p);
  log("handed a file from this computer to Vellum");
  return r;
}));
ipcMain.handle("vellum:status", guard(fromVellum, () => ({ ...finder.status(), version: app.getVersion(), server: origin(), update: updateReady })));
ipcMain.handle("vellum:counts", guard(fromVellum, (_e, c) => counts(c)));
ipcMain.handle("vellum:menu", guard(fromVellum, (_e, at) => appMenu(at)));
ipcMain.handle("vellum:change-address", guard(fromVellum, () => setup()));
ipcMain.handle("vellum:check-updates", guard(fromVellum, () => checkUpdates(true)));

// the set-up and offline pages
ipcMain.handle("vellum:check", guard(fromLocal, async (_e, addr) => {
  const o = config.normalise(addr);
  if (!o) return { ok: false, why: "bad" };
  return { ...(await reachable(o)), origin: o };
}));
ipcMain.handle("vellum:save", guard(fromLocal, async (_e, addr) => {
  const o = config.normalise(addr);
  if (!o || !(await reachable(o)).ok) return { ok: false };
  config.save({ server: o });
  log(`Vellum address set to ${o}`);
  connect();
  return { ok: true };
}));
ipcMain.handle("vellum:retry", guard(fromLocal, () => { retryDelay = 5000; connect(); }));
ipcMain.handle("vellum:setup", guard(fromLocal, () => setup()));
ipcMain.handle("vellum:cancel-setup", guard(fromLocal, () => (origin() ? connect() : null)));

// The app's own menu, from the page's account menu: address, updates, zoom, logs.
function appMenu(at) {
  const wc = win.webContents;
  const zoom = (z) => { wc.setZoomLevel(z); config.save({ zoom: z }); };
  const items = [
    { label: `Vellum ${app.getVersion()} on this computer`, enabled: false },
    { label: `Connected to ${origin() || "nothing yet"}`, enabled: false },
    { type: "separator" },
    { label: "Change Vellum's address…", click: () => setup() },
    updateReady
      ? { label: `Restart to update to ${updateReady}`, click: () => installUpdate() }
      : { label: "Check for updates", click: () => checkUpdates(true) },
    { type: "separator" },
    { label: "Bigger text", accelerator: "CmdOrCtrl+=", click: () => zoom(Math.min(wc.getZoomLevel() + 0.5, 4)) },
    { label: "Smaller text", accelerator: "CmdOrCtrl+-", click: () => zoom(Math.max(wc.getZoomLevel() - 0.5, -3)) },
    { label: "Normal size", accelerator: "CmdOrCtrl+0", click: () => zoom(0) },
    { type: "separator" },
    { label: "Reload", accelerator: "F5", click: () => wc.reload() },
    { label: "Open the app's log folder", click: () => shell.openPath(path.dirname(LOG)) },
  ];
  const x = Math.round(Number(at?.x) || 0), y = Math.round(Number(at?.y) || 0);
  Menu.buildFromTemplate(items).popup({ window: win, x, y });
  return true;
}

// ---------- taskbar: a dot when something needs doing, a notice for new alerts ----------
let badge = null;
function counts(c) {
  const todo = Math.max(0, parseInt(c?.todo, 10) || 0), alerts = Math.max(0, parseInt(c?.alerts, 10) || 0);
  if (!win) return;
  const n = todo + alerts;
  if (process.platform === "win32") {
    if (!badge) badge = nativeImage.createFromPath(path.join(__dirname, "..", "build", "badge.png"));
    win.setOverlayIcon(n ? badge : null, n ? `${n} waiting in Vellum` : "");
  }
  if (alerts > lastCounts.alerts && !win.isFocused()) {
    win.flashFrame(true);
    if (Notification.isSupported()) {
      // only a count: client details never go to Windows' notification centre
      const k = alerts - lastCounts.alerts;
      const note = new Notification({ title: "Vellum", body: k === 1 ? "You have a new alert." : `You have ${k} new alerts.`, icon: ICON, silent: false });
      note.on("click", () => { if (win) { win.show(); win.focus(); run({ do: "alerts" }); } });
      note.show();
    }
  }
  lastCounts = { todo, alerts };
}

// ---------- taskbar jump list ----------
function jumpList() {
  if (process.platform !== "win32") return;
  const args = (r) => (app.isPackaged ? "" : `"${app.getAppPath()}" `) + `--route=${r}`;
  const task = (r, title, description) => ({ program: process.execPath, arguments: args(r), iconPath: process.execPath, iconIndex: 0, title, description });
  try {
    app.setUserTasks([
      task("new", "New matter", "Open a new matter"),
      task("ask", "Ask Vellum", "Ask about a client or matter, or say what to do"),
      task("search", "Search", "Find a client, matter or document"),
    ]);
  } catch (e) { log("jump list: " + e.message); }
}

// ---------- quiet updates ----------
let updater = null;
function setupUpdates() {
  if (!app.isPackaged || process.platform !== "win32" || process.env.VELLUM_NO_UPDATES) return;
  try {
    updater = require("electron-updater").autoUpdater;
  } catch (e) { log("updater missing: " + e.message); return; }
  // updates come from the firm's own Vellum (the main PC or the cloud server keeps the latest app),
  // so no PC needs access to where the code is kept
  const feed = origin();
  if (!feed) { log("updates: no Vellum address yet"); return; }
  updater.setFeedURL({ provider: "generic", url: feed + "/desktop/" });
  updater.autoDownload = true;
  updater.autoInstallOnAppQuit = true;            // installs when Vellum is closed, never in the middle of work
  updater.logger = { info: (m) => log("update: " + m), warn: (m) => log("update: " + m), error: (m) => log("update error: " + m), debug: () => {} };
  updater.on("update-downloaded", (info) => { updateReady = info.version; log(`update ${info.version} ready`); });
  setTimeout(() => checkUpdates(false), 30000);
  setInterval(() => checkUpdates(false), 4 * 3600 * 1000);
}
async function checkUpdates(asked) {
  if (!updater) {
    if (asked) say("Updates", app.isPackaged ? "Updates aren't available on this computer." : "This is a test copy, so it doesn't update.");
    return { available: false };
  }
  try {
    const r = await updater.checkForUpdates();
    const v = r?.updateInfo?.version;
    const newer = v && v !== app.getVersion();
    if (asked) say("Updates", newer ? `Vellum ${v} is downloading. It's installed next time Vellum is closed.` : "Vellum is up to date.");
    return { available: !!newer, version: v };
  } catch (e) {
    log("update check failed: " + e.message);
    if (asked) say("Updates", "Couldn't check for updates just now. Vellum will try again later.");
    return { available: false };
  }
}
function installUpdate() { if (updater && updateReady) updater.quitAndInstall(true, true); }
function say(title, body) { if (Notification.isSupported()) new Notification({ title, body, icon: ICON }).show(); }

// ---------- start ----------
async function start() {
  if (process.platform === "win32") {            // vellum:// links open here
    if (process.defaultApp && process.argv.length >= 2) app.setAsDefaultProtocolClient("vellum", process.execPath, [path.resolve(process.argv[1])]);
    else app.setAsDefaultProtocolClient("vellum");
  }
  Menu.setApplicationMenu(null);
  lockDown(session.defaultSession);
  createWindow();
  jumpList();
  const r = requestFrom(process.argv);
  if (r) pending = r;
  await local("loading.html");
  connect();
  finder.keepFresh();
  setupUpdates();
  log(`started ${app.getVersion()} for ${origin() || "(no address yet)"}`);
}

app.on("window-all-closed", () => app.quit());

module.exports = { requestFrom };
global.__vellumWord = { WORD, wordTick, openInOffice };   // for the smoke test
