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


_KEY = None


class KeyMissing(RuntimeError):
    pass


def _fernet():
    global _KEY
    if _KEY is None:
        key = os.environ.get("CASEBOOK_KEY")
        if not key:
            if not os.path.exists(KEY_PATH):
                # Never make a new key while encrypted files exist: everything already stored would become
                # unreadable. That happens if the key file was moved or not mounted, so stop instead.
                if os.path.isdir(FILES_DIR) and any(n.endswith(".enc") for n in os.listdir(FILES_DIR)):
                    raise KeyMissing(f"The encryption key is missing ({KEY_PATH}), but encrypted documents exist. "
                                     "Put the key file back (from the firm's password manager or key backup) and start again.")
                tmp = KEY_PATH + ".part"
                with open(tmp, "wb") as f:
                    f.write(Fernet.generate_key())
                os.chmod(tmp, 0o600)
                os.replace(tmp, KEY_PATH)
            key = open(KEY_PATH, "rb").read().strip()
        _KEY = Fernet(key)
    return _KEY


def _write_atomic(path: str, data: bytes):
    """Write to a temporary name, flush to disk, then swap it in: a crash never leaves half a file."""
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def save(data: bytes) -> str:
    os.makedirs(FILES_DIR, exist_ok=True)
    name = secrets.token_hex(16) + ".enc"   # random name: no client info in filenames on disk
    _write_atomic(os.path.join(FILES_DIR, name), _fernet().encrypt(data))
    return name


def seal(text: str | None) -> str | None:
    """Encrypt a short secret for the database (2FA seeds and the like)."""
    if not text or text.startswith("enc:"):
        return text
    return "enc:" + _fernet().encrypt(text.encode()).decode()


def unseal(text: str | None) -> str | None:
    if not text or not text.startswith("enc:"):
        return text
    return _fernet().decrypt(text[4:].encode()).decode()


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
