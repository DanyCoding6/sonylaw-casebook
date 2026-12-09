"""Entry point for the main office PC (built into CasebookServer.exe).

Data lives in C:\\ProgramData\\Casebook (or CASEBOOK_HOME):
  data\\      database and encrypted documents
  backups\\   nightly backups (point CASEBOOK_BACKUP_DIR at an external drive if you can)
  certs\\     the office's own HTTPS certificates
  casebook.key  the encryption key - BACK THIS UP SEPARATELY
  config.json   settings such as the AI key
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
    while True:
        started = time.time()
        code = subprocess.call(cmd, env={**os.environ, "CASEBOOK_RESTARTS": str(len(crashes))})
        if code == 0:
            return                                     # stopped on purpose
        now = time.time()
        crashes = [t for t in crashes if now - t < 600] + [now]
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} server stopped (code {code}) after {int(now - started)}s; starting it again\n")
        if running():                                  # another copy took over meanwhile
            return
        time.sleep(5 if len(crashes) < 5 else 60)


def main():
    log = open(os.path.join(ROOT, "server.log"), "a", buffering=1)
    if getattr(sys, "frozen", False) and sys.stdout is None:  # windowless exe
        sys.stdout = sys.stderr = log
    plain = not any(a in sys.argv for a in ("--init", "--selftest-voice", "--serve"))
    if plain and os.environ.get("CASEBOOK_NO_SUPERVISOR") != "1":
        if running():
            return
        return supervise(log)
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
    if int(os.environ.get("CASEBOOK_RESTARTS") or 0):
        from app import problems
        problems.record("server", "Vellum on this PC", "Vellum stopped unexpectedly and started itself again. "
                        "If this keeps happening, look at server.log in the Casebook folder.")
    uvicorn.run(app, host="0.0.0.0", port=PORT, ssl_certfile=crt, ssl_keyfile=key,
                log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
