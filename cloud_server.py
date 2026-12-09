"""Entry point for the cloud server (Docker). HTTPS is handled by Caddy in front of it."""
import json
import os

for d in (os.environ["CASEBOOK_DATA"], os.path.dirname(os.environ["CASEBOOK_KEY_FILE"])):
    os.makedirs(d, exist_ok=True)
cfg_path = os.environ["CASEBOOK_CONFIG"]
cfg = json.load(open(cfg_path)) if os.path.exists(cfg_path) else {}
if cfg.get("anthropic_api_key"):
    os.environ.setdefault("ANTHROPIC_API_KEY", cfg["anthropic_api_key"])

import secrets  # noqa: E402
import uvicorn  # noqa: E402
from app import crypto, db  # noqa: E402

crypto._fernet()          # make the encryption key now, so it can be saved somewhere safe straight away
db.init()
code_file = os.path.join(os.path.dirname(os.environ["CASEBOOK_KEY_FILE"]), "setup-code")
os.environ["CASEBOOK_SETUP_CODE_FILE"] = code_file
if not db.one("SELECT 1 FROM users"):
    if not os.path.exists(code_file):
        with open(code_file, "w") as f:
            f.write(secrets.token_hex(4).upper())
elif os.path.exists(code_file):
    os.remove(code_file)

if __name__ == "__main__":
    # Only Caddy, on Docker's private network, may say who the visitor is (their address is used for sign-in limits).
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, proxy_headers=True,
                forwarded_allow_ips="127.0.0.1,172.16.0.0/12,10.0.0.0/8,192.168.0.0/16", log_level="warning", access_log=False)
