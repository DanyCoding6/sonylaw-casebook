// What the Vellum page may ask the app for. It's only offered to the firm's own Vellum address (and the app's own
// set-up pages); any other page gets nothing.
const { contextBridge, ipcRenderer } = require("electron");

const me = ipcRenderer.sendSync("vellum:whoami");   // { origin, pages, version }
const here = location.origin;

if (me.origin && here === me.origin && window === window.top) {
  contextBridge.exposeInMainWorld("vellumDesktop", {
    version: me.version,
    server: me.origin,
    search: (plan) => ipcRenderer.invoke("vellum:search", plan),
    open: (path) => ipcRenderer.invoke("vellum:open", path),
    reveal: (path) => ipcRenderer.invoke("vellum:reveal", path),
    readFile: (path) => ipcRenderer.invoke("vellum:read", path),
    status: () => ipcRenderer.invoke("vellum:status"),
    menu: (x, y) => ipcRenderer.invoke("vellum:menu", { x, y }),
    changeAddress: () => ipcRenderer.invoke("vellum:change-address"),
    checkUpdates: () => ipcRenderer.invoke("vellum:check-updates"),
    // time a matter's document is open in Word (see main.js); the page turns it into a time suggestion
    onWork: (cb) => { ipcRenderer.on("vellum:work", (_e, w) => cb({ doc_id: +w.doc_id, seconds: +w.seconds })); },
  });

  // jump list, vellum:// links and notices: do what was asked in the page
  const $ = (s) => document.querySelector(s);
  ipcRenderer.on("vellum:command", (_e, c) => {
    if (!c) return;
    if (c.hash && /^#\/[a-z0-9/_-]*$/i.test(c.hash)) location.hash = c.hash;
    if (c.do === "search") {
      if (c.q) location.hash = "#search=" + encodeURIComponent(c.q);
      else $("#search")?.click();
    }
    if (c.do === "ask" && !$("#askpanel:not([hidden])")) document.dispatchEvent(new KeyboardEvent("keydown", { key: "j", ctrlKey: true, bubbles: true }));
    if (c.do === "alerts") $("#tbell")?.click();
  });

  window.addEventListener("DOMContentLoaded", () => {
    document.documentElement.classList.add("desktop");
    // the taskbar dot and new-alert notices follow the counts the page already shows
    const read = (s) => { const el = $(s); return el && !el.hidden ? parseInt(el.textContent, 10) || 0 : 0; };
    let last = "";
    setInterval(() => {
      const c = { todo: read("#todocount"), alerts: read("#alertcount") };
      const k = JSON.stringify(c);
      if (k !== last) { last = k; ipcRenderer.invoke("vellum:counts", c).catch(() => {}); }
    }, 4000);
  });
} else if (location.protocol === "file:" && location.href.startsWith(me.pages)) {
  contextBridge.exposeInMainWorld("vellumLocal", {
    version: me.version,
    check: (addr) => ipcRenderer.invoke("vellum:check", addr),
    save: (addr) => ipcRenderer.invoke("vellum:save", addr),
    retry: () => ipcRenderer.invoke("vellum:retry"),
    setup: () => ipcRenderer.invoke("vellum:setup"),
    cancel: () => ipcRenderer.invoke("vellum:cancel-setup"),
  });
}
