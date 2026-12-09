// Search this computer: find a file anywhere a person usually keeps work ("Amira's bank statement") so it can be
// opened or added to a matter. It runs inside the Vellum app, as the person signed in to Windows, so it sees only
// what they can already open. Vellum's server sends a plan (/api/finder/plan); this answers it.
//
// Quick: it asks Windows' own search index first (instant, and it knows the words inside documents), then its own
// list of file names in the usual folders (Desktop, Documents, Downloads, OneDrive, Pictures and the firm's shared
// folders), built slowly in the background. If that list isn't ready it looks for a few seconds only, folders named
// after the client first. Safe: it only opens or hands over documents and pictures it has just shown, never
// programs or scripts, never a whole drive, and it never changes or deletes anything.
const fs = require("fs");
const fsp = fs.promises;
const os = require("os");
const path = require("path");
const { execFile } = require("child_process");

const MAX_SEND = 100 * 1024 * 1024;
const CACHE_CAP = 400000;
const SKIP_DIRS = new Set(["appdata", "node_modules", ".git", "$recycle.bin", "windows", "program files", "program files (x86)",
  "programdata", "system volume information", "__pycache__", ".cache", "temp", "tmp", "cache", "caches", "site-packages",
  "dist-packages", ".vscode", ".idea", "winsxs", "onedrivetemp", "recovery", "msocache"]);
const SKIP_EXT = new Set([".lnk", ".tmp", ".ini", ".dll", ".exe", ".sys", ".log", ".db", ".dat", ".url", ".bak", ".lock",
  ".pyc", ".js", ".css", ".json", ".xml", ".cab", ".msi", ".iso", ".partial", ".crdownload"]);
const DOC_EXT = new Set([".pdf", ".doc", ".docx", ".rtf", ".odt", ".txt", ".xls", ".xlsx", ".csv", ".jpg", ".jpeg", ".png",
  ".heic", ".gif", ".tif", ".tiff", ".bmp", ".webp", ".eml", ".msg", ".zip", ".mp3", ".m4a", ".ogg", ".opus", ".wav"]);
const WIN = process.platform === "win32";

const SHOWN = new Map();                 // paths shown in a search: only these can be opened or handed over
const state = { files: [], roots: [], built: 0, busy: false, extra: [] };
let log = () => {};

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const yieldNow = () => new Promise((r) => setImmediate(r));
const key = (p) => (WIN ? path.resolve(p).toLowerCase() : path.resolve(p));

// ---------- where to look ----------

function defaultRoots() {
  const home = os.homedir();
  const out = ["Desktop", "Documents", "Downloads", "Pictures", "Scans", "Clients"].map((n) => path.join(home, n));
  try { for (const n of fs.readdirSync(home)) if (n.toLowerCase().startsWith("onedrive")) out.push(path.join(home, n)); } catch {}
  for (const v of ["OneDrive", "OneDriveCommercial"]) if (process.env[v]) out.push(process.env[v]);
  const seen = new Set(), roots = [];
  for (const r of out) {
    const k = key(r);
    try { if (!seen.has(k) && fs.statSync(r).isDirectory()) { seen.add(k); roots.push(r); } } catch {}
  }
  return roots;
}

// The firm's shared folders (Settings): real folders only, never a whole drive.
function rootOk(r) {
  if (typeof r !== "string" || !r.trim()) return false;
  try { if (!fs.statSync(r).isDirectory()) return false; } catch { return false; }
  const a = path.resolve(r).replace(/[\\/]+$/, "");
  return a.length > 3 && a !== "";
}

// ---------- matching ----------

// Lower case, with BankStatement, Nov2026 and bank_statement-nov all split into words.
function norm(s) {
  s = String(s).replace(/(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])/g, " ");
  return " " + s.toLowerCase().replace(/[_\-.\s,()[\]'&+/\\:]+/g, " ").trim() + " ";
}

// A short term must start a word ('nov' finds 'November', 'amira' doesn't find 'Samira'); a long one can be anywhere.
function hit(text, term) {
  const t = norm(term).trim();
  if (!t) return false;
  return t.length >= 7 ? text.includes(t) : text.includes(" " + t);
}

// A cheap first look: every word of at least one term in each group appears somewhere in the path.
function maybe(lowPath, plan) {
  for (const g of plan.must) {
    if (!g.some((t) => norm(t).trim().split(" ").every((w) => lowPath.includes(w)))) return false;
  }
  return true;
}

function match(p, plan, fromIndex) {
  const folder = path.dirname(p), name = path.basename(p), ext = path.extname(name).toLowerCase();
  if (plan.exts.length && !plan.exts.includes(ext)) return null;
  const n = norm(name.slice(0, name.length - ext.length)), f = norm(folder);
  let total = 0; const why = [];
  for (const g of plan.must) {
    let best = 0;
    for (const t of g) {
      if (hit(n, t)) best = Math.max(best, 10);
      else if (hit(f, t)) best = Math.max(best, 8);      // e.g. a folder named after the client
    }
    if (!best) {
      if (!fromIndex) return null;
      best = 3;                                         // Windows found it in the words inside the document
      if (!why.includes("words inside")) why.push("words inside");
    }
    total += best;
  }
  const got = plan.names.filter((t) => hit(n, t) || hit(f, t));
  if (got.length > 1) { total += 4 * (got.length - 1); why.push("full name"); }
  for (const t of plan.boost) if (hit(n, t) || hit(f, t)) { total += 3; why.push(t); }
  if (DOC_EXT.has(ext)) total += 2;
  return { total, why };
}

const recency = (mt) => { const age = mt ? (Date.now() - mt) / 86400000 : 9999; return age < 60 ? 3 : age < 365 ? 2 : age < 3 * 365 ? 1 : 0; };

// ---------- walking folders ----------

// Every file under the roots, shallow folders first; folders whose names match `prefer` are looked in first.
async function* walk(roots, { stop = 0, prefer = [], max = CACHE_CAP, slow = false } = {}) {
  const hi = [], lo = [...roots]; let lh = 0, n = 0;
  while (hi.length || lh < lo.length) {
    if (stop && Date.now() > stop) return;
    const d = hi.length ? hi.shift() : lo[lh++];
    let dir;
    try { dir = await fsp.opendir(d); } catch { continue; }
    try {
      for await (const e of dir) {
        n += 1;
        if (n > max) return;
        if (n % 400 === 0) {
          await yieldNow();                             // never hold up the window
          if (slow && n % 2000 === 0) await sleep(50);
          if (stop && Date.now() > stop) return;
        }
        const name = e.name;
        if (e.isDirectory()) {                          // links and junctions are not followed
          const low = name.toLowerCase();
          if (SKIP_DIRS.has(low) || /^[.~$]/.test(name)) continue;
          const full = path.join(d, name);
          if (prefer.length && prefer.some((t) => hit(norm(name), t))) hi.push(full); else lo.push(full);
        } else if (e.isFile()) {
          const ext = path.extname(name).toLowerCase();
          if (SKIP_EXT.has(ext) || name.startsWith("~$")) continue;
          yield path.join(d, name);
        }
      }
    } catch { /* a folder that vanished or can't be read */ }
  }
}

async function buildCache(extra = []) {
  if (state.busy) return;
  state.busy = true;
  try {
    const roots = defaultRoots().concat(extra.filter(rootOk));
    const files = [];
    for await (const p of walk(roots, { slow: true })) files.push(p);
    Object.assign(state, { files, roots, built: Date.now() });
    log(`file list ready: ${files.length} files in ${roots.length} folders`);
  } catch (e) {
    log(`file list failed: ${e.message}`);
  } finally {
    state.busy = false;
  }
}

let timer = null;
function keepFresh() {
  if (timer) return;
  const run = () => buildCache(state.extra).catch(() => {});
  setTimeout(run, 20000);                               // after the window is up
  timer = setInterval(run, 2 * 3600 * 1000);
  timer.unref?.();
}

// ---------- Windows' own search index ----------

const sqlTerm = (t) => String(t).replace(/[^\p{L}\p{N}_\s\-/]/gu, " ").replace(/'/g, "''").trim();

function indexSql(plan) {
  const parts = [];
  for (const g of plan.must) {
    const alts = [];
    for (const t0 of g) {
      const t = sqlTerm(t0);
      if (!t) continue;
      alts.push(`System.ItemPathDisplay LIKE '%${t}%'`, `CONTAINS(*, '"${t}*"')`);
    }
    if (alts.length) parts.push("(" + alts.join(" OR ") + ")");
  }
  if (!parts.length) return null;
  return "SELECT TOP 300 System.ItemPathDisplay, System.DateModified, System.Size FROM SystemIndex " +
    "WHERE SCOPE='file:' AND System.ItemType <> 'Directory' AND " + parts.join(" AND ") + " ORDER BY System.DateModified DESC";
}

const PS_QUERY = `
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$c = New-Object -ComObject ADODB.Connection
$r = New-Object -ComObject ADODB.Recordset
$c.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
$r.Open($env:VELLUM_FINDER_SQL, $c)
$out = New-Object System.Collections.ArrayList
while (-not $r.EOF) {
  $m = $r.Fields.Item('System.DateModified').Value
  [void]$out.Add(@{ p = $r.Fields.Item('System.ItemPathDisplay').Value;
                    m = $(if ($m) { ([datetime]$m).ToString('s') } else { '' });
                    s = [double]$(if ($r.Fields.Item('System.Size').Value) { $r.Fields.Item('System.Size').Value } else { 0 }) })
  $r.MoveNext()
}
$r.Close(); $c.Close()
ConvertTo-Json -InputObject @($out) -Compress
`;

function indexSearch(plan, timeout = 8000) {
  if (!WIN) return Promise.resolve({ rows: [], note: "" });
  const sql = indexSql(plan);
  if (!sql) return Promise.resolve({ rows: [], note: "" });
  const enc = Buffer.from(PS_QUERY, "utf16le").toString("base64");
  return new Promise((resolve) => {
    execFile("powershell.exe", ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
      { env: { ...process.env, VELLUM_FINDER_SQL: sql }, timeout, windowsHide: true, maxBuffer: 32 * 1024 * 1024, encoding: "buffer" },
      (err, stdout) => {
        if (err && err.killed) return resolve({ rows: [], note: "Windows search took too long" });
        try {
          let rows = JSON.parse(stdout.toString("utf8").trim() || "[]");
          if (!Array.isArray(rows)) rows = [rows];
          resolve({ rows: rows.filter((r) => r && r.p).map((r) => ({ p: r.p, mt: r.m ? Date.parse(r.m) || 0 : 0, sz: Number(r.s) || 0 })), note: "" });
        } catch (e) {
          log(`index search failed: ${(err || e).message}`);
          resolve({ rows: [], note: "Windows search isn't available" });
        }
      });
  });
}

// ---------- the search ----------

function clean(plan) {
  const strs = (a, n = 40) => (Array.isArray(a) ? a : []).filter((x) => typeof x === "string" && x.trim()).slice(0, n).map((x) => x.slice(0, 120));
  return {
    must: (Array.isArray(plan?.must) ? plan.must : []).slice(0, 8).map((g) => strs(g, 20)).filter((g) => g.length),
    names: strs(plan?.names), boost: strs(plan?.boost),
    exts: strs(plan?.exts).map((e) => e.toLowerCase()).filter((e) => DOC_EXT.has(e)),
    roots: strs(plan?.roots, 20),
    limit: Math.min(Math.max(parseInt(plan?.limit, 10) || 40, 1), 100),
    budget: Math.min(Math.max(Number(plan?.budget) || 4, 1), 10),
  };
}

const day = (mt) => { if (!mt) return ""; const d = new Date(mt); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };

async function search(rawPlan) {
  const t0 = Date.now();
  const plan = clean(rawPlan);
  if (!plan.must.length) return { results: [], took: 0, notes: ["nothing to look for"], listed: state.files.length };
  const extra = plan.roots.filter(rootOk).slice(0, 20);
  if (extra.length && [...extra].sort().join("|") !== [...state.extra].sort().join("|")) {
    state.extra = extra;
    buildCache(extra);                                  // in the background
  }
  const found = new Map(), notes = [];
  const add = (p, base, why, mt = null, sz = null) => {
    const k = key(p), was = found.get(k);
    if (!was || was.base < base) found.set(k, { p, base, why, mt: mt ?? was?.mt ?? null, sz: sz ?? was?.sz ?? null });
  };

  const idx = await indexSearch(plan);
  if (idx.note) notes.push(idx.note);
  for (const r of idx.rows) {
    if (SKIP_EXT.has(path.extname(r.p).toLowerCase())) continue;
    const s = match(r.p, plan, true);
    if (s) add(r.p, s.total + 1, s.why, r.mt, r.sz);
  }

  const files = state.files;
  for (let i = 0; i < files.length; i++) {
    if (i % 20000 === 0 && i) await yieldNow();
    const p = files[i];
    if (!maybe(p.toLowerCase(), plan)) continue;
    const s = match(p, plan, false);
    if (s) add(p, s.total, s.why);
  }
  if (!files.length || state.busy || found.size < 3) {
    // the list isn't ready (or found little): look now, client-named folders first, for a few seconds
    const prefer = plan.names.length ? plan.names : plan.must[0];
    const roots = defaultRoots().concat(extra);
    for await (const p of walk(roots, { stop: Date.now() + plan.budget * 1000, prefer })) {
      if (!maybe(p.toLowerCase(), plan)) continue;
      const s = match(p, plan, false);
      if (s && !found.has(key(p))) add(p, s.total, s.why);
    }
    if (!files.length) notes.push("still making its list of files, so it looked for a few seconds only");
  }

  // dates and sizes only for the files that matched (best first), then rank: best match, then newest
  const cands = [...found.values()].sort((a, b) => b.base - a.base).slice(0, 600);
  await Promise.all(cands.filter((c) => c.mt === null || c.sz === null).map(async (c) => {
    try { const st = await fsp.stat(c.p); c.mt = c.mt || st.mtimeMs; c.sz = c.sz || st.size; } catch { c.gone = true; }
  }));
  const ranked = cands.filter((c) => !c.gone).map((c) => ({ ...c, score: c.base + recency(c.mt) }))
    .sort((a, b) => b.score - a.score || (b.mt || 0) - (a.mt || 0)).slice(0, plan.limit);
  const now = Date.now();
  for (const c of ranked) SHOWN.set(key(c.p), now);
  for (const [k, t] of SHOWN) if (now - t > 4 * 3600 * 1000) SHOWN.delete(k);
  return {
    results: ranked.map((c) => ({ path: c.p, name: path.basename(c.p), folder: path.dirname(c.p), size: c.sz || 0,
      modified: day(c.mt), score: Math.round(c.score * 10) / 10, why: c.why })),
    took: Math.round((Date.now() - t0) / 10) / 100, notes, listed: files.length,
  };
}

// Only a document or picture it has just shown in a search; never a program or script.
function shown(p) {
  if (typeof p !== "string" || !p || !DOC_EXT.has(path.extname(p).toLowerCase())) return null;
  if (!SHOWN.has(key(p))) return null;
  try { return fs.statSync(p).isFile() ? p : null; } catch { return null; }
}

async function readShown(p) {
  const f = shown(p);
  if (!f) throw new Error("Search for the file again first.");
  const st = await fsp.stat(f);
  if (st.size > MAX_SEND) throw new Error("That file is too big to add (over 100 MB).");
  return { name: path.basename(f), data: await fsp.readFile(f) };
}

function status() {
  return { ready: !!state.built, listed: state.files.length, busy: state.busy, computer: os.hostname(), windows_user: os.userInfo().username };
}

module.exports = { search, shown, readShown, keepFresh, buildCache, status, setLog: (f) => (log = f), _test: { norm, hit, match, clean, indexSql, rootOk, walk, state, SHOWN } };
