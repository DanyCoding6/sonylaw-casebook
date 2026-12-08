"""Files are encrypted at rest with a key that lives outside the data folder.
Losing the key means losing the documents, so it must be backed up
separately from the data (e.g. in the firm's password manager)."""
import os
import secrets
import hashlib
from cryptography.fernet import Fernet

from .db import DATA_DIR

KEY_PATH = os.environ.get("CASEBOOK_KEY_FILE", os.path.join(DATA_DIR, "..", "casebook.key"))
FILES_DIR = os.path.join(DATA_DIR, "files")


def _fernet():
    key = os.environ.get("CASEBOOK_KEY")
    if not key:
        if not os.path.exists(KEY_PATH):
            with open(KEY_PATH, "wb") as f:
                f.write(Fernet.generate_key())
            os.chmod(KEY_PATH, 0o600)
        key = open(KEY_PATH, "rb").read().strip()
    return Fernet(key)


def save(data: bytes) -> str:
    os.makedirs(FILES_DIR, exist_ok=True)
    name = secrets.token_hex(16) + ".enc"   # random name: no client info in filenames on disk
    with open(os.path.join(FILES_DIR, name), "wb") as f:
        f.write(_fernet().encrypt(data))
    return name


def load(name: str) -> bytes:
    with open(os.path.join(FILES_DIR, name), "rb") as f:
        return _fernet().decrypt(f.read())


def delete(name: str):
    p = os.path.join(FILES_DIR, name)
    if os.path.exists(p):
        os.remove(p)


def hash_pw(pw: str) -> str:
    salt = secrets.token_hex(16)
    h = hashlib.scrypt(pw.encode(), salt=salt.encode(), n=2**14, r=8, p=1).hex()
    return f"{salt}${h}"


def check_pw(pw: str, stored: str) -> bool:
    salt, h = stored.split("$", 1)
    return secrets.compare_digest(
        hashlib.scrypt(pw.encode(), salt=salt.encode(), n=2**14, r=8, p=1).hex(), h)
