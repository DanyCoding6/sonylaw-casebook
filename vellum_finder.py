"""Vellum computer search: a small helper on each office PC, so Vellum can find a file anywhere on that computer
("find Amira's bank statement") and open it or add it to a matter.

How it stays quick: it asks Windows' own search index first (instant, and it knows the words inside documents). It also
keeps its own list of file names in the folders where work is usually kept (Desktop, Documents, Downloads, OneDrive,
Pictures, and any shared folders the firm lists), built slowly in the background, so it never has to trawl the whole
disk while someone waits. Folders named after the client are searched first.

How it stays safe: it listens only on this computer (localhost), answers only Vellum's own pages (checked from the
browser's Origin header, which web pages can't fake), runs as the person signed in to Windows so it sees only what they
can already open, and only opens or sends documents and pictures it has just shown in a search (never programs or
scripts). It never changes or deletes anything. On a computer shared by several Windows users at once, the first
person's helper answers for everyone, so set it up only on single-user PCs.
"""
import base64
import collections
import datetime
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "1"
PORT = int(os.environ.get("VELLUM_FINDER_PORT", "8766"))
MAX_SEND = 100 * 1024 * 1024
SKIP_DIRS = {"appdata", "node_modules", ".git", "$recycle.bin", "windows", "program files", "program files (x86)",
             "programdata", "system volume information", "__pycache__", ".cache", "temp", "tmp", "cache", "caches",
             "site-packages", "dist-packages", ".vscode", ".idea", "winsxs", "onedrivetemp", "recovery", "msocache"}
SKIP_EXT = {".lnk", ".tmp", ".ini", ".dll", ".exe", ".sys", ".log", ".db", ".dat", ".url", ".bak", ".lock", ".pyc",
            ".js", ".css", ".json", ".xml", ".cab", ".msi", ".iso", ".partial", ".crdownload"}
DOC_EXT = {".pdf", ".doc", ".docx", ".rtf", ".odt", ".txt", ".xls", ".xlsx", ".csv", ".jpg", ".jpeg", ".png", ".heic",
           ".gif", ".tif", ".tiff", ".bmp", ".webp", ".eml", ".msg", ".zip", ".mp3", ".m4a", ".ogg", ".opus", ".wav"}
CACHE_CAP = 400_000

ORIGINS: set[str] = set()
SHOWN: dict[str, float] = {}          # paths shown in a search: only these can be opened or sent
_cache = {"files": [], "roots": [], "built": None, "busy": False}
_lock = threading.Lock()


def log(msg: str):
    try:
        d = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Vellum")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "finder.log"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


# ---------- where to look ----------

def default_roots() -> list[str]:
    home = os.path.expanduser("~")
    names = ["Desktop", "Documents", "Downloads", "Pictures", "Scans", "Clients"]
    out = [os.path.join(home, n) for n in names]
    try:
        out += [os.path.join(home, n) for n in os.listdir(home) if n.lower().startswith("onedrive")]
    except OSError:
        pass
    for v in ("OneDrive", "OneDriveCommercial"):
        if os.environ.get(v):
            out.append(os.environ[v])
    seen, roots = set(), []
    for r in out:
        k = os.path.normcase(os.path.abspath(r))
        if k not in seen and os.path.isdir(r):
            seen.add(k)
            roots.append(r)
    return roots


def _norm(s: str) -> str:
    """Lower case, with BankStatement, Nov2026 and bank_statement-nov all split into words."""
    s = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Za-z])(?=\d)|(?<=\d)(?=[A-Za-z])", " ", s)
    return " " + re.sub(r"[_\-.\s,()\[\]'&+/\\:]+", " ", s.lower()).strip() + " "


def _hit(text: str, term: str) -> bool:
    """A short term must start a word ('nov' finds 'November', 'amira' doesn't find 'Samira'); a long one can be anywhere."""
    t = _norm(term).strip()
    if not t:
        return False
    if len(t) >= 7:
        return t in text
    return (" " + t) in text


def walk(roots: list[str], stop: float | None = None, prefer: list[str] = (), max_entries: int = CACHE_CAP, slow: bool = False):
    """Every file under the roots, shallow folders first; folders whose names match `prefer` are looked in first."""
    queue = collections.deque(roots)
    n = 0
    while queue:
        if stop and time.monotonic() > stop:
            return
        d = queue.popleft()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                n += 1
                if n > max_entries:
                    return
                if slow and n % 2000 == 0:
                    time.sleep(0.05)
                name = e.name
                try:
                    if e.is_dir(follow_symlinks=False):
                        low = name.lower()
                        if low in SKIP_DIRS or name.startswith((".", "~", "$")):
                            continue
                        if prefer and any(_hit(_norm(name), p) for p in prefer):
                            queue.appendleft(e.path)
                        else:
                            queue.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        ext = os.path.splitext(name)[1].lower()
                        if ext in SKIP_EXT or name.startswith("~$"):
                            continue
                        st = e.stat(follow_symlinks=False)
                        yield (e.path, st.st_mtime, st.st_size)
                except OSError:
                    continue


def build_cache(extra_roots: list[str] = ()):
    with _lock:
        if _cache["busy"]:
            return
        _cache["busy"] = True
    try:
        roots = default_roots() + [r for r in extra_roots if os.path.isdir(r)]
        files = list(walk(roots, slow=True))
        with _lock:
            _cache.update(files=files, roots=roots, built=time.time())
        log(f"file list ready: {len(files)} files in {len(roots)} folders")
    finally:
        _cache["busy"] = False


def _keep_fresh():
    while True:
        try:
            build_cache(_cache.get("extra") or [])
        except Exception as e:   # never stop the helper over one bad folder
            log(f"file list failed: {e}")
        time.sleep(2 * 3600)


# ---------- Windows' own search index ----------

def _sql_term(t: str) -> str:
    return re.sub(r"[^\w\s\-/]", " ", t).replace("'", "''").strip()


def index_sql(plan: dict) -> str | None:
    groups = [g for g in plan.get("must", []) if g]
    if not groups:
        return None
    parts = []
    for g in groups:
        alts = []
        for t in g:
            t = _sql_term(t)
            if not t:
                continue
            alts.append(f"System.ItemPathDisplay LIKE '%{t}%'")
            alts.append(f"CONTAINS(*, '\"{t}*\"')")
        if alts:
            parts.append("(" + " OR ".join(alts) + ")")
    if not parts:
        return None
    return ("SELECT TOP 300 System.ItemPathDisplay, System.DateModified, System.Size FROM SystemIndex "
            "WHERE SCOPE='file:' AND System.ItemType <> 'Directory' AND " + " AND ".join(parts) +
            " ORDER BY System.DateModified DESC")


PS_QUERY = r"""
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
"""


def index_search(plan: dict, timeout: float = 8.0) -> tuple[list, str]:
    """Ask Windows Search. Returns (files, note)."""
    if os.name != "nt":
        return [], "no Windows search index on this computer"
    sql = index_sql(plan)
    if not sql:
        return [], ""
    try:
        enc = base64.b64encode(PS_QUERY.encode("utf-16-le")).decode()
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                           capture_output=True, timeout=timeout, env=dict(os.environ, VELLUM_FINDER_SQL=sql),
                           creationflags=0x08000000)
        rows = json.loads(p.stdout.decode("utf-8", "replace").strip() or "[]")
        out = []
        for r in rows if isinstance(rows, list) else [rows]:
            try:
                mt = datetime.datetime.fromisoformat(r["m"]).timestamp() if r.get("m") else 0
            except ValueError:
                mt = 0
            out.append((r["p"], mt, int(r.get("s") or 0)))
        return out, ""
    except subprocess.TimeoutExpired:
        return [], "Windows search took too long"
    except Exception as e:
        log(f"index search failed: {e}")
        return [], "Windows search isn't available"


# ---------- matching and ranking ----------

def score(path: str, mtime: float, plan: dict, from_index: bool = False) -> tuple[float, list[str]] | None:
    folder, name = os.path.split(path)
    n, f = _norm(os.path.splitext(name)[0]), _norm(folder)
    ext = os.path.splitext(name)[1].lower()
    if plan.get("exts") and ext not in plan["exts"]:
        return None
    total, why = 0.0, []
    for g in plan.get("must", []):
        best = 0
        for t in g:
            if _hit(n, t):
                best = max(best, 10)
            elif _hit(f, t):
                best = max(best, 8)       # e.g. a folder named after the client
        if not best:
            if not from_index:
                return None
            best = 3                      # Windows found it in the words inside the document
            why.append("words inside")
        total += best
    names = plan.get("names") or []
    got = [t for t in names if _hit(n, t) or _hit(f, t)]
    if len(got) > 1:
        total += 4 * (len(got) - 1)
        why.append("full name")
    for t in plan.get("boost", []):
        if _hit(n, t) or _hit(f, t):
            total += 3
            why.append(t)
    if ext in DOC_EXT:
        total += 2
    age = (time.time() - mtime) / 86400 if mtime else 9999
    total += 3 if age < 60 else 2 if age < 365 else 1 if age < 3 * 365 else 0
    return total, why


def search(plan: dict) -> dict:
    t0 = time.monotonic()
    extra = [r for r in plan.get("roots", []) if _root_ok(r)][:20]
    plan = dict(plan, exts=[e for e in (plan.get("exts") or []) if e in DOC_EXT])
    if extra and sorted(extra) != sorted(_cache.get("extra") or []):
        _cache["extra"] = extra
        threading.Thread(target=build_cache, args=(extra,), daemon=True).start()
    found, notes = {}, []

    idx, note = index_search(plan)
    if note:
        notes.append(note)
    for p, mt, sz in idx:
        if os.path.splitext(p)[1].lower() in SKIP_EXT:
            continue
        s = score(p, mt, plan, from_index=True)
        if s:
            found[os.path.normcase(p)] = (p, mt, sz, s[0] + 1, s[1])

    files = _cache["files"]
    if files:
        for p, mt, sz in files:
            s = score(p, mt, plan)
            if s:
                k = os.path.normcase(p)
                if k not in found or found[k][3] < s[0]:
                    found[k] = (p, mt, sz, s[0], s[1])
    if not files or _cache["busy"] or len(found) < 3:
        # the file list isn't ready (or found little): look now, client-named folders first, for a few seconds
        prefer = plan.get("names") or [t for g in plan.get("must", [])[:1] for t in g]
        roots = default_roots() + [r for r in extra if os.path.isdir(r)]
        for p, mt, sz in walk(roots, stop=time.monotonic() + float(plan.get("budget", 4)), prefer=prefer):
            s = score(p, mt, plan)
            if s:
                k = os.path.normcase(p)
                if k not in found:
                    found[k] = (p, mt, sz, s[0], s[1])
        if not files:
            notes.append("still making its list of files, so it looked for a few seconds only")

    ranked = sorted(found.values(), key=lambda x: (-x[3], -x[1]))[: int(plan.get("limit", 40))]
    now = time.time()
    for x in ranked:
        SHOWN[os.path.normcase(x[0])] = now
    for k in [k for k, t in SHOWN.items() if now - t > 4 * 3600]:
        SHOWN.pop(k, None)
    return {"results": [{"path": p, "name": os.path.basename(p), "folder": os.path.dirname(p), "size": sz,
                         "modified": datetime.datetime.fromtimestamp(mt).strftime("%Y-%m-%d") if mt else "",
                         "score": round(sc, 1), "why": why} for p, mt, sz, sc, why in ranked],
            "took": round(time.monotonic() - t0, 2), "notes": notes, "listed": len(files)}


def _shown(path: str) -> str | None:
    """Only a document or picture it has just shown in a search; never a program or script."""
    if not path or os.path.splitext(path)[1].lower() not in DOC_EXT:
        return None
    k = os.path.normcase(os.path.abspath(path))
    return path if k in SHOWN and os.path.isfile(path) else None


def _root_ok(r) -> bool:
    """Extra folders (the firm's shared drives) must be real folders, not a whole drive."""
    if not isinstance(r, str) or not os.path.isdir(r):
        return False
    a = os.path.abspath(r).rstrip("\\/")
    return len(a) > 3 and a not in ("", "/")


# ---------- the little web server ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "VellumFinder/" + VERSION

    def log_message(self, *a):
        pass

    def _origin_ok(self) -> str | None:
        host = (self.headers.get("Host") or "").lower()
        if host not in (f"localhost:{PORT}", f"127.0.0.1:{PORT}"):
            return None                     # stops DNS rebinding tricks
        o = (self.headers.get("Origin") or "").rstrip("/")
        return o if o and o.lower() in ORIGINS else None

    def _head(self, code: int, origin: str | None, ctype="application/json", extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Origin")
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Expose-Headers", "X-Filename")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _json(self, code: int, obj, origin):
        body = json.dumps(obj).encode()
        self._head(code, origin, extra={"Content-Length": str(len(body))})
        self.wfile.write(body)

    def do_OPTIONS(self):
        o = self._origin_ok()
        if not o:
            self.send_response(403)
            self.end_headers()
            return
        self._head(204, o, extra={"Access-Control-Allow-Methods": "GET, OPTIONS", "Access-Control-Allow-Headers": "Content-Type",
                                  "Access-Control-Allow-Private-Network": "true", "Access-Control-Max-Age": "600"})

    def do_GET(self):
        o = self._origin_ok()
        if not o:
            return self._json(403, {"error": "Only Vellum can use this."}, None)
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        try:
            if u.path == "/ping":
                return self._json(200, {"ok": True, "version": VERSION, "computer": os.environ.get("COMPUTERNAME") or os.uname().nodename,
                                        "windows_user": os.environ.get("USERNAME") or os.environ.get("USER") or "",
                                        "listed": len(_cache["files"]), "ready": bool(_cache["built"])}, o)
            if u.path == "/search":
                plan = json.loads(q.get("plan") or "{}")
                return self._json(200, search(plan), o)
            if u.path in ("/open", "/reveal", "/file"):
                p = _shown(q.get("path", ""))
                if not p:
                    return self._json(404, {"error": "Search for the file again first."}, o)
                if u.path == "/open":
                    os.startfile(p) if os.name == "nt" else None   # opens it in Word, the PDF reader, etc.
                    log("opened a file")
                    return self._json(200, {"ok": True}, o)
                if u.path == "/reveal":
                    if os.name == "nt":
                        subprocess.Popen(["explorer.exe", "/select,", p])
                    return self._json(200, {"ok": True}, o)
                size = os.path.getsize(p)
                if size > MAX_SEND:
                    return self._json(413, {"error": "That file is too big to add (over 100 MB)."}, o)
                self._head(200, o, "application/octet-stream", {"Content-Length": str(size),
                                                                 "X-Filename": urllib.parse.quote(os.path.basename(p))})
                with open(p, "rb") as f:
                    while chunk := f.read(1 << 20):
                        self.wfile.write(chunk)
                log("sent a file to Vellum")
                return
            return self._json(404, {"error": "Not found"}, o)
        except Exception as e:
            log(f"error: {e}")
            return self._json(500, {"error": "Something went wrong searching this computer."}, o)


def load_origins(args: list[str]):
    vals = []
    for i, a in enumerate(args):
        if a == "--origin" and i + 1 < len(args):
            vals.append(args[i + 1])
    here = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
    for f in (os.path.join(here, "finder-origins.txt"), os.environ.get("VELLUM_FINDER_ORIGINS_FILE") or ""):
        if f and os.path.isfile(f):
            with open(f, encoding="utf-8") as fh:
                vals += [ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")]
    vals += [v for v in (os.environ.get("VELLUM_FINDER_ORIGINS") or "").split(",") if v.strip()]
    for v in vals:
        v = v.strip().rstrip("/").lower()
        if re.fullmatch(r"https://[a-z0-9.\-]+(:\d+)?", v):     # Vellum's own pages are always https
            ORIGINS.add(v)
    for i, a in enumerate(args):   # a test copy of Vellum on this same computer, named on the command line only
        if a == "--origin" and i + 1 < len(args) and re.fullmatch(r"http://(localhost|127\.0\.0\.1):\d+", args[i + 1].strip().rstrip("/").lower()):
            ORIGINS.add(args[i + 1].strip().rstrip("/").lower())


def main():
    load_origins(sys.argv[1:])
    if not ORIGINS:
        log("no Vellum address given, so nothing can use the helper")
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        return            # already running for this person
    srv.daemon_threads = True
    if "--no-list" not in sys.argv:
        threading.Thread(target=_keep_fresh, daemon=True).start()
    log(f"started for {len(ORIGINS)} Vellum address(es)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
