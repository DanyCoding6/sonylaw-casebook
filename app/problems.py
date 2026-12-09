"""Problems whoever looks after Vellum should know about, in one list (Settings > Technical set-up):
unexpected errors on a screen, the AI service failing, and background jobs that failed (backups,
email filing, law updates, reading dates and payslips). Staff are told in plain words at the time;
this list is so nothing fails quietly for weeks."""
import datetime
import traceback

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS problems (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, place TEXT, message TEXT,
  detail TEXT, username TEXT
)"""

KEEP = 500

# Background jobs already write their failures to the activity log; these are shown in the same list.
AUDIT_FAILURES = {
    "backup_failed": "Nightly backup",
    "backup_upload_failed": "Copying the backup off-site",
    "email_filing_failed": "Filing emails",
    "email_filing_error": "Filing an email",
    "sent_copy_failed": "Saving a sent email to the Sent folder",
    "sent_record_failed": "Recording a sent email",
    "law_updates_failed": "Checking for law updates",
    "dates_check_failed": "Finding dates in a document",
    "evidence_check_failed": "Checking payslips and bank statements",
}


def init():
    db.run(SCHEMA)


def _now() -> str:
    """UTC, in the same form as the activity log, so the two lists sort together."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def record(kind: str, place: str, message: str, exc: BaseException | None = None, username: str | None = None) -> int:
    """Note a problem. Never raises: this runs while something else is already going wrong."""
    try:
        detail = ""
        if exc is not None:
            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            if len(detail) > 4000:      # the innermost calls, where it went wrong, are at the end
                detail = "Traceback (most recent call last, earlier calls left out):\n" + detail[-3900:]
        pid = db.run("INSERT INTO problems(at, kind, place, message, detail, username) VALUES (?,?,?,?,?,?)",
                     _now(), kind, (place or "")[:200], (message or "")[:500], detail, username)
        if pid and pid % 50 == 0:
            db.run("DELETE FROM problems WHERE id <= ?", pid - KEEP)
        return pid or 0
    except Exception:
        traceback.print_exc()
        return 0


def background(place: str, e: BaseException, username: str | None = None) -> str:
    """A job running in the background failed: the words to show the person, and a note on this list
    (except for Vellum's own messages, which are already in plain words)."""
    from . import ai
    plain = ai.plain_error(e)
    if plain:
        record("ai", place, plain, e, username)
        return plain
    if isinstance(e, RuntimeError):
        return str(e)[:400]
    record("error", place, f"{e.__class__.__name__}: {str(e)[:300]}", e, username)
    return "Something went wrong and it has been noted for whoever looks after Vellum. Please try again."


def recent(days: int = 30, limit: int = 40) -> list[dict]:
    """Newest first: problems noted here plus background failures from the activity log."""
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    out = [{"at": r["at"], "kind": r["kind"], "place": r["place"], "message": r["message"],
            "who": r["username"] or "", "ref": r["id"]}
           for r in db.rows("SELECT id, at, kind, place, message, username FROM problems WHERE at >= ? "
                            "ORDER BY id DESC LIMIT ?", since, limit)]
    marks = ",".join("?" * len(AUDIT_FAILURES))
    for r in db.rows(f"SELECT at, action, detail FROM audit WHERE action IN ({marks}) AND at >= ? ORDER BY id DESC LIMIT ?",
                     *AUDIT_FAILURES, since, limit):
        out.append({"at": r["at"], "kind": "background", "place": AUDIT_FAILURES[r["action"]],
                    "message": r["detail"] or "", "who": "", "ref": None})
    out.sort(key=lambda x: x["at"], reverse=True)
    return out[:limit]
