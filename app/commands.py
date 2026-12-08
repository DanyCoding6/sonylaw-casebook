"""Plain-English bundle commands, typed or dictated, e.g.

  add the CPS letter to section B
  put passport in C
  move witness statement to the top of section B
  move bank statements after the payslips
  remove the old directions
  rename section D to Medical evidence

Works offline with fuzzy matching, so no client data leaves the office."""
import difflib
import re


def _best(name, options, key):
    name = name.lower().strip(" .\"'")
    name = re.sub(r"^(the|a|an|my|our)\s+", "", name)
    best, score = None, 0.0
    for o in options:
        k = key(o).lower()
        s = difflib.SequenceMatcher(None, name, k).ratio()
        if name in k:
            s += 0.5
        words = set(name.split())
        if words and words <= set(re.findall(r"\w+", k)):
            s += 0.3
        if s > score:
            best, score = o, s
    return best if score >= 0.45 else None


def _section(ref, sections):
    ref = ref.strip().lower()
    ref = re.sub(r"^(section|the)\s+", "", ref)
    ref = re.sub(r"\s+section$", "", ref)
    for s in sections:
        if ref == s["letter"].lower():
            return s
    return _best(ref, sections, lambda s: s["title"])


def parse(text: str, sections: list[dict], docs: list[dict], items: list[dict]):
    """Returns an action dict or raises ValueError with a friendly message."""
    t = " ".join(text.strip().split())
    low = t.lower()

    m = re.match(r"rename section (\w+) (?:to|as) (.+)$", low)
    if m:
        s = _section(m.group(1), sections)
        if not s:
            raise ValueError(f"I couldn't find section '{m.group(1)}'.")
        return {"op": "rename_section", "section": s, "title": t[m.start(2):].strip()}

    m = re.match(r"(?:add|put|place|insert)\s+(.+?)\s+(?:to|in|into|under)\s+(.+?)(?:\s+at the (top|start|end|bottom))?$", low)
    if m:
        doc = _best(m.group(1), docs, lambda d: d["filename"].rsplit(".", 1)[0])
        if not doc:
            raise ValueError(f"I couldn't find a document like '{m.group(1)}' on this matter.")
        s = _section(m.group(2), sections)
        if not s:
            raise ValueError(f"I couldn't find section '{m.group(2)}'.")
        return {"op": "add", "doc": doc, "section": s, "where": "top" if m.group(3) in ("top", "start") else "end"}

    m = re.match(r"move\s+(.+?)\s+(?:to the )?(top|start|end|bottom)(?: of (.+))?$", low)
    if m:
        it = _best(m.group(1), items, lambda i: i["label"])
        if not it:
            raise ValueError(f"'{m.group(1)}' isn't in the bundle yet.")
        s = _section(m.group(3), sections) if m.group(3) else None
        return {"op": "move", "item": it, "section": s, "where": "top" if m.group(2) in ("top", "start") else "end"}

    m = re.match(r"move\s+(.+?)\s+(before|after)\s+(.+)$", low)
    if m:
        it = _best(m.group(1), items, lambda i: i["label"])
        ref = _best(m.group(3), items, lambda i: i["label"])
        if not it or not ref:
            raise ValueError("I couldn't find one of those documents in the bundle.")
        return {"op": "move_rel", "item": it, "ref": ref, "where": m.group(2)}

    m = re.match(r"move\s+(.+?)\s+(?:to|into)\s+(.+)$", low)
    if m:
        it = _best(m.group(1), items, lambda i: i["label"])
        s = _section(m.group(2), sections)
        if not it or not s:
            raise ValueError("I couldn't find that document or section.")
        return {"op": "move", "item": it, "section": s, "where": "end"}

    m = re.match(r"(?:remove|delete|take out)\s+(.+?)(?:\s+from the bundle)?$", low)
    if m:
        it = _best(m.group(1), items, lambda i: i["label"])
        if not it:
            raise ValueError(f"'{m.group(1)}' isn't in the bundle.")
        return {"op": "remove", "item": it}

    raise ValueError("Sorry, I didn't understand. Try: 'add passport to section C', "
                     "'move witness statement to the top of B', or 'remove old directions'.")
