// Quick check of the Vellum app for Windows against a tiny stand-in server.
//   npm test                          runs the app from this folder (Electron from node_modules)
//   VELLUM_EXE=path\to\Vellum.exe npm test   runs a built app (the Windows build uses this)
// Needs a screen: on Linux run it under xvfb-run.
const { _electron } = require("playwright-core");
const http = require("http");
const fs = require("fs");
const os = require("os");
const path = require("path");

const APP = path.join(__dirname, "..");
const EXE = process.env.VELLUM_EXE;
let fails = 0;
const ok = (c, m) => { console.log((c ? "PASS " : "FAIL ") + m); if (!c) fails++; };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

// ---- a stand-in Vellum server ----
const PAGE = `<!doctype html><html><head><meta charset="utf-8"><title>Vellum</title></head><body>
<div id="topbar"><input id="search" placeholder="Search"></div>
<main><h1 id="hello">Vellum test page</h1><a id="ext" href="https://example.org/x">a website</a></main>
<span id="todocount" hidden>0</span><span id="alertcount" hidden>0</span></body></html>`;
function serve(port) {
  const s = http.createServer((req, res) => {
    if (req.url.startsWith("/manifest.webmanifest")) { res.writeHead(200, { "content-type": "application/manifest+json" }); return res.end(JSON.stringify({ name: "Vellum", short_name: "Vellum" })); }
    res.writeHead(200, { "content-type": "text/html; charset=utf-8" }); res.end(PAGE);
  });
  return new Promise((r) => s.listen(port || 0, "127.0.0.1", () => r(s)));
}

// ---- made-up files in a made-up home folder ----
function fakeHome() {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "vellum-smoke-"));
  const put = (rel) => { const f = path.join(home, rel); fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f, "test"); };
  put("Documents/Clients/Khan Amira/Barclays statement Nov 2026.txt");
  put("Documents/Shopping list.txt");
  put("Desktop/notes for Samira Khan.txt");
  return home;
}

async function until(test, ms, what) {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await test().catch(() => false)) return true; await wait(250); }
  throw new Error("timed out waiting for " + what);
}

const temp = [];
const tidy = () => { for (const d of temp) fs.rmSync(d, { recursive: true, force: true }); };

(async () => {
  let srv = await serve();
  const port = srv.address().port;
  const ORIGIN = `http://127.0.0.1:${port}`;
  const home = fakeHome();
  const ud = fs.mkdtempSync(path.join(os.tmpdir(), "vellum-smoke-data-"));
  temp.push(home, ud);
  const args = [...(EXE ? [] : [APP]), `--server=${ORIGIN}`];
  if (process.platform === "linux" && process.getuid && process.getuid() === 0) args.push("--no-sandbox");
  const ea = await _electron.launch({
    executablePath: EXE || require("electron"),
    args,
    env: { ...process.env, VELLUM_USER_DATA: ud, VELLUM_NO_UPDATES: "1", HOME: home, USERPROFILE: home },
  });
  const main = (fn, arg) => ea.evaluate(fn, arg);
  await main(({ shell }) => {
    global.__ext = []; global.__opened = [];
    shell.openExternal = async (u) => { global.__ext.push(u); };
    shell.openPath = async (p) => { global.__opened.push(p); return ""; };
  });
  const url = () => main(({ BrowserWindow }) => BrowserWindow.getAllWindows()[0].webContents.getURL());
  const pg = await ea.firstWindow();

  // 1. it opens Vellum from the address it was given
  await until(async () => (await url()).startsWith(ORIGIN) && (await pg.locator("#hello").count()) === 1, 30000, "the Vellum page");
  ok(true, "opens Vellum from the address it was given");

  // 2. it looks like an app: its own title bar, and the page knows it's in the app
  const look = await pg.evaluate(() => ({
    desktop: document.documentElement.classList.contains("desktop"),
    bridge: typeof window.vellumDesktop === "object" && typeof window.vellumDesktop.search === "function",
    overlay: !!(navigator.windowControlsOverlay && navigator.windowControlsOverlay.visible),
  }));
  ok(look.desktop && look.bridge, "the page gets the app's tools (computer search, open, show in folder)");
  ok(look.overlay, "draws its own title bar with the window buttons on top");
  const b = await main(({ BrowserWindow }) => { const w = BrowserWindow.getAllWindows()[0]; return { min: w.getMinimumSize(), menu: w.isMenuBarVisible() }; });
  ok(b.min[0] >= 1100 && b.min[1] >= 700 && !b.menu, "has a sensible minimum size and no browser-style menu bar");

  // 3. search this computer
  const plan = { must: [["amira", "khan"], ["statement", "barclays"]], names: ["amira", "khan"], boost: ["november", "nov"], limit: 10, budget: 8 };
  const res = await pg.evaluate((p) => window.vellumDesktop.search(p), plan);
  const names = res.results.map((r) => r.name);
  console.log("     found:", names.join(" | ") || "(nothing)", `in ${res.took}s`);
  ok(names[0] === "Barclays statement Nov 2026.txt", "finds the bank statement in the client's folder");
  ok(!names.some((n) => /Shopping|Samira/.test(n)), "leaves out files that don't match");
  await pg.evaluate((p) => window.vellumDesktop.open(p), res.results[0].path);
  ok((await main(() => global.__opened)).includes(res.results[0].path), "opens a found file in its own program");
  const refused = await pg.evaluate((p) => window.vellumDesktop.readFile(p).then(() => "read", (e) => e.message), path.join(home, "Documents", "Shopping list.txt"));
  ok(refused !== "read", "won't read a file it hasn't just shown");

  // 3b. time in Word: counted only while Office has the matter's document open and the person is at the computer
  const docx = path.join(home, "Downloads", "Vellum", "Statement of Ahmed.docx");
  fs.mkdirSync(path.dirname(docx), { recursive: true }); fs.writeFileSync(docx, "x");
  await pg.evaluate(() => { window.__work = []; window.vellumDesktop.onWork((w) => window.__work.push(w)); });
  const tick = (idle, inVellum) => main(({}, a) => global.__vellumWord.wordTick(a[0], a[1]), [idle, inVellum]);
  await main(({}, f) => global.__vellumWord.WORD.set(f, { doc: 7, secs: 0, seen: Date.now() }), docx);
  await tick(0, false); await tick(0, false);
  await wait(300);
  ok((await pg.evaluate(() => window.__work.length)) === 0, "no Word time while the document isn't open in Word");
  fs.writeFileSync(path.join(path.dirname(docx), "~$atement of Ahmed.docx"), "owner");
  await tick(0, true); await tick(900, false); await tick(0, false); await tick(0, false);
  await wait(300);
  const work = await pg.evaluate(() => window.__work);
  ok(work.length === 1 && work[0].doc_id === 7 && work[0].seconds === 60, "tells Vellum about a minute in Word on the matter's document, not while away or in Vellum");

  // 4. other websites open in the normal browser
  // (clicked from inside the page: the test tool would otherwise wait for a page change that never comes)
  await pg.evaluate(() => setTimeout(() => document.querySelector("#ext").click(), 0));
  await wait(800);
  ok((await main(() => global.__ext)).includes("https://example.org/x") && (await url()).startsWith(ORIGIN), "a link to another website opens in the browser, not in the app");
  await pg.evaluate(() => setTimeout(() => { location.href = "http://127.0.0.1:9/elsewhere"; }, 0));
  await wait(1000);
  ok((await url()).startsWith(ORIGIN), "the app window never leaves Vellum");

  // 5. its own calm page when Vellum can't be reached, and it comes back by itself
  await new Promise((r) => { srv.close(r); srv.closeAllConnections && srv.closeAllConnections(); });
  await main(({ BrowserWindow }) => { BrowserWindow.getAllWindows()[0].webContents.reload(); });
  await until(async () => /offline\.html/.test(await url()), 20000, "the offline page");
  ok(true, "shows its own page when Vellum can't be reached");
  srv = await serve(port);
  await until(async () => (await url()).startsWith(ORIGIN), 45000, "reconnecting");
  ok(true, "reconnects by itself when Vellum is back");

  await ea.close();
  srv.close();
  tidy();
  console.log(fails ? `${fails} CHECK(S) FAILED` : "ALL CHECKS PASSED");
  process.exit(fails ? 1 : 0);
})().catch((e) => { console.error("CRASHED", e); tidy(); process.exit(1); });
