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

import uvicorn  # noqa: E402
from app import tls  # noqa: E402
from app.main import app  # noqa: E402


def main():
    log = open(os.path.join(ROOT, "server.log"), "a", buffering=1)
    if getattr(sys, "frozen", False) and sys.stdout is None:  # windowless exe
        sys.stdout = sys.stderr = log
    port = int(cfg.get("port", 8765))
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
    uvicorn.run(app, host="0.0.0.0", port=port, ssl_certfile=crt, ssl_keyfile=key,
                log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
