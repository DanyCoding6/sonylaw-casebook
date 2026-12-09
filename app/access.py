"""Matters only named people can open (for example a member of staff's own family matter, or a client
who knows someone at the firm).

A restricted matter is hidden from everyone not on its list: matter lists, search, the calendar, to-do
lists, To check, and every AI tool. Admins can always open it, for supervision, and every opening is
recorded in the matter's activity log as usual. The list can be changed by an admin or by the person
responsible for the matter, and whoever restricts it stays on the list.
"""
import contextvars

from . import db

# Who is asking, for this request. The sign-in check fills it in; matter_or_404 reads it.
REQUEST = contextvars.ContextVar("vellum_request", default=None)


def init():
    with db.tx() as c:
        if "restricted" not in [r[1] for r in c.execute("PRAGMA table_info(matters)")]:
            c.execute("ALTER TABLE matters ADD COLUMN restricted INTEGER DEFAULT 0")
        c.execute("""CREATE TABLE IF NOT EXISTS matter_access (
            matter_id INTEGER NOT NULL REFERENCES matters(id), user_id INTEGER NOT NULL REFERENCES users(id),
            added_by TEXT, added_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (matter_id, user_id))""")


def current():
    h = REQUEST.get()
    return h.get("u") if h else None


def allowed(mid, u) -> bool:
    if not u or u.get("role") == "admin" or not mid:
        return True
    m = db.one("SELECT restricted FROM matters WHERE id=?", mid)
    if not m or not m["restricted"]:
        return True
    return bool(db.one("SELECT 1 FROM matter_access WHERE matter_id=? AND user_id=?", mid, u["id"]))


def hidden(u) -> set:
    """Matters this person can't see."""
    if not u or u.get("role") == "admin":
        return set()
    return {r["id"] for r in db.rows("""SELECT id FROM matters WHERE restricted=1 AND id NOT IN
                                         (SELECT matter_id FROM matter_access WHERE user_id=?)""", u["id"])}


def visible(rows: list, u, key: str = "matter_id") -> list:
    h = hidden(u)
    return [r for r in rows if r.get(key) not in h] if h else rows


def search_visible(rows: list, u) -> list:
    h = hidden(u)
    if not h:
        return rows
    return [r for r in rows if not (r.get("type") == "matter" and r.get("id") in h) and r.get("matter_id") not in h]


MESSAGE = "This matter is restricted to named people. Ask the person responsible for it if you need to see it."


def matter_of(a: dict):
    """The matter a tool call is about, from whichever id it names."""
    if a.get("matter_id"):
        return a["matter_id"]
    if a.get("document_id"):
        r = db.one("SELECT matter_id FROM documents WHERE id=?", a["document_id"])
        return r["matter_id"] if r else None
    if a.get("task_id"):
        r = db.one("SELECT matter_id FROM tasks WHERE id=?", a["task_id"])
        return r["matter_id"] if r else None
    if a.get("need_id"):
        r = db.one("SELECT matter_id FROM client_needs WHERE id=?", a["need_id"])
        return r["matter_id"] if r else None
    return None


def guard(a: dict, u):
    """For AI tools: refuse anything about a matter this person can't see."""
    if not allowed(matter_of(a or {}), u):
        raise PermissionError(MESSAGE)


def view(mid: int) -> dict:
    m = db.one("SELECT restricted, person_responsible FROM matters WHERE id=?", mid) or {}
    people = db.rows("SELECT u.id, u.name FROM matter_access a JOIN users u ON u.id=a.user_id WHERE a.matter_id=? ORDER BY u.name", mid)
    return {"restricted": bool(m.get("restricted")), "people": people,
            "staff": db.rows("SELECT id, name, role FROM users ORDER BY name")}


def log_opening(mid: int, u) -> None:
    """Record each opening of a restricted matter (once per person per half hour)."""
    if db.one("SELECT 1 FROM audit WHERE action='restricted_opened' AND matter_id=? AND username=? "
              "AND at >= datetime('now', '-30 minutes')", mid, u["username"]):
        return
    db.audit(u["username"], "restricted_opened", mid, "Opened this restricted matter")


def can_change(mid: int, u) -> bool:
    if u.get("role") == "admin":
        return True
    m = db.one("SELECT person_responsible FROM matters WHERE id=?", mid) or {}
    return m.get("person_responsible") == u["name"]


def set_access(mid: int, restricted: bool, user_ids: list[int], u) -> dict:
    ids = {int(i) for i in user_ids if db.one("SELECT 1 FROM users WHERE id=?", int(i))}
    if restricted:
        ids.add(u["id"])       # never lock yourself out
    with db.tx() as c:
        c.execute("UPDATE matters SET restricted=? WHERE id=?", (1 if restricted else 0, mid))
        c.execute("DELETE FROM matter_access WHERE matter_id=?", (mid,))
        if restricted:
            for i in sorted(ids):
                c.execute("INSERT INTO matter_access(matter_id, user_id, added_by) VALUES (?,?,?)", (mid, i, u["name"]))
    names = [r["name"] for r in db.rows("SELECT name FROM users WHERE id IN (%s) ORDER BY name" % ",".join("?" * len(ids)), *ids)] if ids and restricted else []
    db.audit(u["username"], "access_changed", mid, ("Restricted to " + ", ".join(names)) if restricted else "Open to everyone at the firm")
    return view(mid)
