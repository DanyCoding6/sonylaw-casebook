"""Entry point for the main office PC (built into CasebookServer.exe).

Data lives in C:\\ProgramData\\Casebook (or CASEBOOK_HOME):
  data\\      database and encrypted documents
  backups\\   nightly backups (point CASEBOOK_BACKUP_DIR at an external drive if you can)
  certs\\     the office's own HTTPS certificates
  casebook.key  the encryption key - BACK THIS UP SEPARATELY
  config.json   settings such as the AI key
  code\\      newer app code the nightly update fetched from GitHub (used instead of the copy built into the program)
"""
import json
import os
import sys

ROOT = os.environ.get("CASEBOOK_HOME") or (
    os.path.join(os.environ.get("PROGRAMDATA", "C:\\ProgramData"), "Casebook") if os.name == "nt"
    else os.path.join(os.path.dirname(os.path.abspath(__file__)), "home"))
os.makedirs(ROOT, exist_ok=True)
os.environ.setdefault("CASEBOOK_DATA", os.path.join(ROOT, "data"))
os.environ.setdefault("CASEBOOK_KEY_FILE", os.path.join(ROOT, "casebook.key"))
os.environ.setdefault("CASEBOOK_CONFIG", os.path.join(ROOT, "config.json"))
cfg_path = os.environ["CASEBOOK_CONFIG"]
cfg = json.load(open(cfg_path)) if os.path.exists(cfg_path) else {}
os.environ.setdefault("CASEBOOK_BACKUP_DIR", cfg.get("backup_dir") or os.path.join(ROOT, "backups"))
if cfg.get("anthropic_api_key"):
    os.environ.setdefault("ANTHROPIC_API_KEY", cfg["anthropic_api_key"])

PORT = int(cfg.get("port", 8765))

# ---------- newer code without a new installer ----------
# The nightly update (update.ps1) fetches the latest app code from GitHub into code\<commit>, checks that it starts
# with --check-code, then names it in code\current.txt. Only Vellum's own code and screens come from there; the
# Python packages stay the ones built into this program, so code that needs new packages waits for a new installer.
# Anything wrong with it and Vellum goes back to the built-in copy.
CODE = os.path.join(ROOT, "code")


class _NewerCode:
    """Finds the app package in the fetched folder before the copy frozen into the program."""

    def __init__(self, root):
        self.root = root

    def find_spec(self, name, path=None, target=None):
        if name != "app" and not name.startswith("app."):
            return None
        from importlib.machinery import PathFinder
        where = os.path.join(self.root, *name.split(".")[:-1])
        return PathFinder.find_spec(name, [where])


def newer_code():
    """The folder of fetched code to run, or None for the built-in copy."""
    if os.environ.get("CASEBOOK_BUILT_IN_CODE") == "1":
        return None
    try:
        name = open(os.path.join(CODE, "current.txt")).read().strip()
    except OSError:
        return None
    d = os.path.join(CODE, name)
    return d if name and os.path.isfile(os.path.join(d, "app", "main.py")) else None


def use_code(d):
    if d:
        sys.meta_path.insert(0, _NewerCode(d))


def give_up_newer_code(log):
    """The fetched code keeps crashing: stop using it until the update brings a newer one."""
    try:
        name = open(os.path.join(CODE, "current.txt")).read().strip()
        with open(os.path.join(CODE, name + ".failed"), "w") as f:
            f.write("kept stopping after it was switched on\n")
        os.remove(os.path.join(CODE, "current.txt"))
        log.write(f"code {name} kept stopping; going back to the version built into this program\n")
        return True
    except OSError:
        return False


def running() -> bool:
    """Is Vellum already answering on this PC? (The 5-minute check starts this program; it then just stops.)"""
    import socket
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=2):
            return True
    except OSError:
        return False


def supervise(log):
    """Run the server and start it again if it stops unexpectedly, so a crash doesn't leave the office
    without Vellum until someone notices. Repeated crashes are spaced out rather than retried in a tight loop."""
    import subprocess
    import time
    cmd = [sys.executable, "--serve"] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__), "--serve"]
    crashes = []
    fell_back = False
    while True:
        started = time.time()
        env = {**os.environ, "CASEBOOK_RESTARTS": str(len(crashes))}
        if fell_back:
            env["CASEBOOK_CODE_FELL_BACK"] = "1"
        code = subprocess.call(cmd, env=env)
        if code == 0:
            return                                     # stopped on purpose
        now = time.time()
        crashes = [t for t in crashes if now - t < 600] + [now]
        if len(crashes) >= 3 and newer_code() and give_up_newer_code(log):
            fell_back, crashes = True, []
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} server stopped (code {code}) after {int(now - started)}s; starting it again\n")
        if running():                                  # another copy took over meanwhile
            return
        time.sleep(5 if len(crashes) < 5 else 60)


def main():
    log = open(os.path.join(ROOT, "server.log"), "a", buffering=1)
    if getattr(sys, "frozen", False) and sys.stdout is None:  # windowless exe
        sys.stdout = sys.stderr = log
    if "--check-code" in sys.argv:       # used by the nightly update: does this fetched code start?
        return check_code(sys.argv[sys.argv.index("--check-code") + 1], log)
    plain = not any(a in sys.argv for a in ("--init", "--selftest-voice", "--serve"))
    if plain and os.environ.get("CASEBOOK_NO_SUPERVISOR") != "1":
        if running():
            return
        return supervise(log)
    use_code(newer_code())
    from app import tls
    crt, key, ca = tls.ensure(os.path.join(ROOT, "certs"))
    if "--init" in sys.argv:      # used by the installer: make certificates, then stop
        return
    if "--selftest-voice" in sys.argv:   # used by the build: check voice notes work in the packaged app
        from app import voice
        i = sys.argv.index("--selftest-voice")
        text, info = voice._run(sys.argv[i + 1], "transcribe")
        open(sys.argv[i + 2], "w", encoding="utf-8").write(f"{info.language}\n{text}")
        return
    os.environ["CASEBOOK_CA"] = ca
    os.environ["CASEBOOK_HTTPS"] = "1"
    import uvicorn
    from app.main import app
    if os.environ.get("CASEBOOK_CODE_FELL_BACK") == "1":
        from app import problems
        problems.record("update", "Updates", "Last night's update didn't start properly, so Vellum went back to the "
                        "version installed on this PC. Nothing was lost. The next update will try again.")
    elif int(os.environ.get("CASEBOOK_RESTARTS") or 0):
        from app import problems
        problems.record("server", "Vellum on this PC", "Vellum stopped unexpectedly and started itself again. "
                        "If this keeps happening, look at server.log in the Casebook folder.")
    uvicorn.run(app, host="0.0.0.0", port=PORT, ssl_certfile=crt, ssl_keyfile=key,
                log_level="warning", access_log=False)


def check_code(d, log):
    """Load the fetched code against a throwaway folder and answer a page, so code that can't start with this
    PC's packages is never switched on. Exit code 0 means it's fine."""
    import tempfile
    tmp = tempfile.mkdtemp(prefix="vellum-check-")      # never the real files, whatever the caller set
    os.environ.update({"CASEBOOK_DATA": os.path.join(tmp, "data"), "CASEBOOK_KEY_FILE": os.path.join(tmp, "k.key"),
                       "CASEBOOK_CONFIG": os.path.join(tmp, "config.json"), "CASEBOOK_BACKUP_DIR": os.path.join(tmp, "backups")})
    for k in ("WARMUP", "BACKUP", "LAWUPDATES", "MAILSYNC", "XERO", "CALWATCH", "AUTOSUMMARY"):
        os.environ["CASEBOOK_NO_" + k] = "1"
    os.environ.pop("ANTHROPIC_API_KEY", None)
    try:
        d = os.path.abspath(d)
        use_code(d)
        from app import main as m
        if not os.path.abspath(m.__file__).startswith(d):
            raise RuntimeError(f"the built-in code was loaded instead ({m.__file__})")
        from starlette.testclient import TestClient
        with TestClient(m.app) as c:
            r = c.get("/api/setup-needed")
            if r.status_code != 200:
                raise RuntimeError(f"setup-needed answered {r.status_code}")
            page = c.get("/")
            if page.status_code != 200 or "Vellum" not in page.text:
                raise RuntimeError("the front page didn't load")
    except BaseException:                 # anything at all: report it and refuse the code
        import traceback
        log.write(f"code check failed for {d}:\n{traceback.format_exc()}\n")
        ok = False
    else:
        log.write(f"code check passed for {d}\n")
        ok = True
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    sys.exit(0 if ok else 3)


if __name__ == "__main__":
    main()
