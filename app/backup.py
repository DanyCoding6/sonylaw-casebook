"""Nightly backups.

Each backup is one .cbk file holding the database (encrypted with the
Vellum key) and the document files (already encrypted). Without the key
file a backup can't be read, so a stolen USB drive gives nothing away.
Keep a copy of the key somewhere safe and separate (e.g. printed in the safe).

Set CASEBOOK_BACKUP_DIR to an external drive or a second disk. The last
30 backups are kept."""
import datetime
import os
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
                    z.write(os.path.join(crypto.FILES_DIR, f), "files/" + f)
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


def restore(path: str):
    """Restore a backup over the current data (run with the app stopped)."""
    with zipfile.ZipFile(path) as z:
        data = crypto._fernet().decrypt(z.read("casebook.db.enc"))
        os.makedirs(crypto.FILES_DIR, exist_ok=True)
        with open(db.DB_PATH, "wb") as f:
            f.write(data)
        for n in z.namelist():
            if n.startswith("files/"):
                with open(os.path.join(crypto.FILES_DIR, os.path.basename(n)), "wb") as f:
                    f.write(z.read(n))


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
