"""Nightly backups.

Each backup is one .cbk file holding the database (encrypted with the
Vellum key) and the document files (already encrypted). Without the key
file a backup can't be read, so a stolen USB drive gives nothing away.
Keep a copy of the key somewhere safe and separate (e.g. printed in the safe).

Set CASEBOOK_BACKUP_DIR to an external drive or a second disk. The last
30 backups are kept."""
import datetime
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile

from . import db, crypto

KEEP = 30


def backup_dir():
    return os.environ.get("CASEBOOK_BACKUP_DIR") or os.path.join(db.DATA_DIR, "..", "backups")


def make_backup() -> str:
    d = backup_dir()
    os.makedirs(d, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    path = os.path.join(d, f"casebook-{stamp}.cbk")
    with tempfile.TemporaryDirectory() as tmp:
        snap = os.path.join(tmp, "db.sqlite")
        src = sqlite3.connect(db.DB_PATH)
        dst = sqlite3.connect(snap)
        src.backup(dst)           # consistent copy even while people are working
        src.close(); dst.close()
        enc = crypto._fernet().encrypt(open(snap, "rb").read())
        with zipfile.ZipFile(path + ".part", "w", zipfile.ZIP_STORED) as z:
            z.writestr("casebook.db.enc", enc)
            if os.path.isdir(crypto.FILES_DIR):
                for f in os.listdir(crypto.FILES_DIR):
                    if f.endswith(".enc"):          # never a half-written .part file
                        z.write(os.path.join(crypto.FILES_DIR, f), "files/" + f)
    with zipfile.ZipFile(path + ".part") as z:          # check the backup really opens before keeping it
        with tempfile.TemporaryDirectory() as tmp:
            chk = os.path.join(tmp, "check.sqlite")
            with open(chk, "wb") as f:
                f.write(crypto._fernet().decrypt(z.read("casebook.db.enc")))
            _check_db(chk)
    os.replace(path + ".part", path)
    olds = sorted(f for f in os.listdir(d) if f.endswith(".cbk"))
    for f in olds[:-KEEP]:
        os.remove(os.path.join(d, f))
    db.audit("system", "backup_made", None, os.path.basename(path))
    upload_offsite(path)
    return path


def upload_offsite(path: str):
    """Cloud set-up: copy the (already encrypted) backup to separate UK object storage.
    The encryption key is never uploaded with it."""
    bucket = os.environ.get("CASEBOOK_S3_BUCKET")
    if not bucket:
        return
    try:
        import boto3
        s3 = boto3.client("s3", endpoint_url=os.environ.get("CASEBOOK_S3_ENDPOINT") or None,
                          region_name=os.environ.get("CASEBOOK_S3_REGION") or None,
                          aws_access_key_id=os.environ.get("CASEBOOK_S3_KEY"),
                          aws_secret_access_key=os.environ.get("CASEBOOK_S3_SECRET"))
        s3.upload_file(path, bucket, "casebook/" + os.path.basename(path))
        db.audit("system", "backup_uploaded", None, os.path.basename(path))
    except Exception as e:
        db.audit("system", "backup_upload_failed", None, str(e)[:200])


def _check_db(path: str):
    con = sqlite3.connect(path)
    try:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()
    if ok != "ok":
        raise ValueError(f"The backed-up database failed its integrity check ({ok[:100]})")


def restore(path: str):
    """Restore a backup over the current data (run with the app stopped).
    The backup is checked first, and the current database is kept as casebook.db.before-restore."""
    with zipfile.ZipFile(path) as z:
        data = crypto._fernet().decrypt(z.read("casebook.db.enc"))
        new = db.DB_PATH + ".restore"
        with open(new, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        _check_db(new)
        os.makedirs(crypto.FILES_DIR, exist_ok=True)
        for n in z.namelist():
            if n.startswith("files/"):
                crypto._write_atomic(os.path.join(crypto.FILES_DIR, os.path.basename(n)), z.read(n))
        if os.path.exists(db.DB_PATH):
            shutil.copy2(db.DB_PATH, db.DB_PATH + ".before-restore")
        for extra in ("-wal", "-shm"):
            if os.path.exists(db.DB_PATH + extra):
                os.remove(db.DB_PATH + extra)
        os.replace(new, db.DB_PATH)


def last_backup():
    d = backup_dir()
    if not os.path.isdir(d):
        return None
    files = sorted(f for f in os.listdir(d) if f.endswith(".cbk"))
    return files[-1] if files else None


def start_nightly():
    """Back up at about 1am, and straight away if the last one is over a day old."""
    def loop():
        while True:
            try:
                lb = last_backup()
                age_h = 999
                if lb:
                    age_h = (time.time() - os.path.getmtime(os.path.join(backup_dir(), lb))) / 3600
                now = datetime.datetime.now()
                if age_h > 24 or (now.hour == 1 and age_h > 2):
                    make_backup()
            except Exception as e:
                db.audit("system", "backup_failed", None, str(e)[:200])
            time.sleep(1800)
    threading.Thread(target=loop, daemon=True).start()
