"""The notetaker: joins a person's Google Meet calls from their calendar and records them for meeting notes.

It runs on Vellum's own server in a hidden browser, joins under a plain name ("Sony Law notetaker"), says
in the chat that it is taking notes, and waits for the host to let it in. It records only the other
people's sound (it never speaks or shows video), and reads Meet's captions for who is talking. The sound goes
through the same path as any other meeting recording: typed out on Vellum's server, then the AI writes the
attendance note for the person to check and file. Nothing is sent to any outside notetaking service.

It leaves when everyone else has gone, when nobody has spoken for a long time, when the person asks it to
leave from Vellum, or well after the call was due to end.
"""
import base64
import glob
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from . import calwatch, db, meetings

SEG = int(os.environ.get("CASEBOOK_BOT_SEG", "30"))                 # seconds of sound per part
ADMIT_WAIT = int(os.environ.get("CASEBOOK_BOT_ADMIT_WAIT", "600"))  # how long to wait to be let in
ALONE_SECS = int(os.environ.get("CASEBOOK_BOT_ALONE", "90"))
SILENT_SECS = int(os.environ.get("CASEBOOK_BOT_SILENT", "900"))
MAX_AT_ONCE = 3
_running: dict[int, dict] = {}       # cal event id -> {"stop": bool, "meeting_id": int}
_lock = threading.Lock()

ALLOWED_HOSTS = {"meet.google.com"} | {h for h in os.environ.get("CASEBOOK_BOT_TEST_HOSTS", "").split(",") if h}

HOOK_JS = r"""
(() => {
  if (window.__vellumHooked) return; window.__vellumHooked = true;
  const SEG = __SEG__ * 1000, Native = window.RTCPeerConnection;
  let ctx = null, dest = null, rec = null, seq = 0, t0 = 0, timer = null, stopped = false, uploads = Promise.resolve();
  let lastSound = 0, analyser = null;
  const seen = new Set();
  const now = () => (t0 ? (performance.now() - t0) / 1000 : 0);
  window.__vellumNow = now;
  window.__vellumQuiet = () => (t0 ? now() - lastSound : 0);
  function startSeg() {
    if (stopped || !dest) return;
    const chunks = [], start = now(), mine = seq++;
    const r = new MediaRecorder(dest.stream, { mimeType: "audio/webm;codecs=opus", audioBitsPerSecond: 32000 });
    r.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    r.onstop = () => { uploads = uploads.then(async () => {
      const blob = new Blob(chunks, { type: "audio/webm" }); if (!blob.size) return;
      const b = new Uint8Array(await blob.arrayBuffer()); let s = "";
      for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode.apply(null, b.subarray(i, i + 0x8000));
      await window.__vellumPart(mine, start, btoa(s));
    }).catch(() => {}); };
    r.start(); rec = r;
    timer = setTimeout(() => { const old = rec; startSeg(); old.stop(); }, SEG);
  }
  function attach(track) {
    if (track.kind !== "audio" || seen.has(track.id)) return;
    seen.add(track.id);
    if (!ctx) {
      ctx = new AudioContext({ sampleRate: 48000 }); dest = ctx.createMediaStreamDestination(); t0 = performance.now();
      analyser = ctx.createAnalyser(); analyser.fftSize = 2048;
      const data = new Float32Array(analyser.fftSize);
      setInterval(() => { analyser.getFloatTimeDomainData(data); let e = 0; for (const v of data) e += v * v;
        if (Math.sqrt(e / data.length) > 0.01) lastSound = now(); }, 500);
    }
    ctx.resume();
    const src = ctx.createMediaStreamSource(new MediaStream([track])); src.connect(dest); src.connect(analyser);
    if (!rec) startSeg();
  }
  class Wrapped extends Native {
    constructor(...a) { super(...a); this.addEventListener("track", (e) => attach(e.track)); }
  }
  window.RTCPeerConnection = Wrapped;
  if (window.webkitRTCPeerConnection) window.webkitRTCPeerConnection = Wrapped;
  window.__vellumStop = async () => {
    stopped = true; clearTimeout(timer);
    if (rec && rec.state !== "inactive") { const r = rec; await new Promise((ok) => { const done = r.onstop; r.onstop = () => { done(); ok(); }; r.stop(); }); }
    await uploads; return seq;
  };

  // Who is talking: Meet's captions show the speaker's name above what they say.
  const blocks = new WeakMap(); let lastName = "";
  function nameOf(block) {
    const named = block.querySelector(".NWpY1d, .xoMHSc, [data-speaker-name]");
    if (named) return named.textContent.trim();
    for (const el of block.querySelectorAll("span, div")) {
      const t = (el.textContent || "").trim();
      if (t && t.length <= 40 && !el.querySelector("span, div") && !/[.?!,]$/.test(t)) return t;
    }
    return "";
  }
  function scan(region) {
    for (const block of region.children) {
      const name = nameOf(block); if (!name) continue;
      const text = (block.innerText || "").replace(name, "").trim();
      let b = blocks.get(block);
      if (!b) { b = { t: now(), name, text: "" }; blocks.set(block, b); if (name !== lastName) { lastName = name; window.__vellumSpeaker(b.t, name); } }
      if (text && text !== b.text) { b.text = text; window.__vellumSaid(b.t, name, text.slice(-2000)); }
    }
  }
  new MutationObserver(() => {
    const region = document.querySelector('[role="region"][aria-label*="aption" i], [aria-label="Captions"], .a4cQT, .iOzk7');
    if (region) scan(region.querySelector('[jsname="dsyhDe"]') || region);
  }).observe(document, { childList: true, subtree: true, characterData: true });
})();
"""


# ---------- deciding when to go ----------

def dispatch():
    """Called every 20 seconds: start the notetaker for any call that's about to begin."""
    now = datetime.now(timezone.utc)
    rows = db.rows("""SELECT e.*, u.notetaker FROM cal_events e JOIN users u ON u.id=e.user_id
                      WHERE e.platform='meet' AND e.link!='' AND e.bot_status='' AND e.start_utc BETWEEN ? AND ?
                      AND e.end_utc>?""", (now - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   (now + timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%SZ"), now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    for ev in rows:
        if not calwatch.will_join(ev, ev["notetaker"] or "ask"):
            continue
        if not available():
            db.run("UPDATE cal_events SET bot_status='failed', bot_error=? WHERE id=?",
                   "The notetaker isn't installed on this server.", ev["id"])
            continue
        with _lock:
            if len(_running) >= MAX_AT_ONCE or ev["id"] in _running:
                continue
            if not db.changed("UPDATE cal_events SET bot_status='joining' WHERE id=? AND bot_status=''", ev["id"]):
                continue
            _running[ev["id"]] = {"stop": False}
        threading.Thread(target=_run_safe, args=(ev["id"],), daemon=True, name=f"notetaker-{ev['id']}").start()


def send_now(event_id: int) -> dict:
    """Staff pressed 'Send the notetaker now' (e.g. the call started early)."""
    db.run("UPDATE cal_events SET join_choice='yes', bot_status='' WHERE id=? AND bot_status IN ('', 'failed', 'not_admitted', 'done')",
           event_id)
    ev = db.one("SELECT * FROM cal_events WHERE id=?", event_id)
    if ev and ev["bot_status"] == "":
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if ev["start_utc"] > now:          # early: pretend it starts now so dispatch picks it up
            db.run("UPDATE cal_events SET start_utc=? WHERE id=?", now, event_id)
        dispatch()
    return {"ok": True}


def stop(event_id: int):
    with _lock:
        if event_id in _running:
            _running[event_id]["stop"] = True


def available() -> bool:
    try:
        import playwright  # noqa: F401
        return True
    except ImportError:
        return False


# ---------- the browser ----------

def _launch(p, profile_dir=None):
    args = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required",
            "--disable-blink-features=AutomationControlled", "--mute-audio"]
    silent = os.path.join(db.DATA_DIR, "silence.wav")
    if not os.path.exists(silent):
        import wave
        with wave.open(silent, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * 16000)
    args.append(f"--use-file-for-fake-audio-capture={silent}")
    opts = {"headless": os.environ.get("CASEBOOK_BOT_SHOW") != "1", "args": args}
    exe = os.environ.get("CASEBOOK_BROWSER")
    if exe:
        opts["executable_path"] = exe
    elif sys.platform == "win32":
        opts["channel"] = "msedge"                   # Edge is on every Windows PC: nothing extra to download
    else:
        opts["channel"] = "chromium"                 # the full browser in its new headless mode looks like any other visitor
    try:
        return p.chromium.launch(**opts)
    except Exception:
        found = sorted(glob.glob("/opt/*browsers/chromium-*/chrome-linux*/chrome"))
        if not found or "executable_path" in opts:
            raise
        opts.pop("channel", None)
        opts["executable_path"] = found[-1]
        return p.chromium.launch(**opts)


def _click_if(page, selector, timeout=2500) -> bool:
    try:
        page.locator(selector).first.click(timeout=timeout)
        return True
    except Exception:
        return False


DENIED = re.compile(r"denied your request|can.t join this (video )?call|no one responded|you have been removed|"
                    r"you.ve been removed|meeting code (has expired|is invalid)|check your meeting code", re.I)
ENDED = re.compile(r"you left the meeting|the call has ended|meeting has ended|you.ve been removed|return to home screen", re.I)
ALONE = re.compile(r"you.re the only one here|no one else is here", re.I)


def _body(page) -> str:
    try:
        return page.evaluate("document.body ? document.body.innerText.slice(0, 20000) : ''")
    except Exception:
        return ""


def _in_call(page) -> bool:
    try:
        return page.locator('[aria-label*="Leave call" i], [aria-label*="Leave meeting" i]').first.is_visible()
    except Exception:
        return False


def _run_safe(event_id: int):
    try:
        _run(event_id)
    except Exception as e:
        db.run("UPDATE cal_events SET bot_status='failed', bot_error=? WHERE id=?", f"The notetaker stopped: {e}"[:300], event_id)
    finally:
        with _lock:
            _running.pop(event_id, None)


def _run(event_id: int):
    from playwright.sync_api import sync_playwright
    ev = db.one("SELECT * FROM cal_events WHERE id=?", event_id)
    u = db.one("SELECT id, username, name FROM users WHERE id=?", ev["user_id"])
    host = urlparse(ev["link"]).netloc
    if host not in ALLOWED_HOSTS:
        raise RuntimeError("only Google Meet calls can be joined")
    firm = db.setting("firm_name", "") or "Vellum"
    bot_name = f"{firm} notetaker"
    att = json.loads(ev["attendees"] or "[]")
    start_local = calwatch._local(ev["start_utc"]).strftime("%Y-%m-%dT%H:%M")
    mid = meetings.start(u, "video", ev["matter_id"], start_local, source="notetaker")
    present = [f"{u['name']} (note taker)"] + [a["name"] or a["email"] for a in att][:15]
    db.run("UPDATE meetings SET title=?, present=?, speakers='[]', said='[]' WHERE id=?", ev["title"][:120], json.dumps(present), mid)
    db.run("UPDATE cal_events SET meeting_id=?, bot_status='joining', bot_error=NULL WHERE id=?", mid, event_id)
    db.audit(u["username"], "notetaker_joining", ev["matter_id"], ev["title"][:120])
    state = _running.get(event_id) or {"stop": False}
    state["meeting_id"] = mid
    speakers, said, parts = [], {}, [0]

    def on_part(_src, seq, start, b64):
        meetings.add_part(mid, int(seq), float(start), base64.b64decode(b64), ".webm")
        parts[0] = max(parts[0], int(seq) + 1)

    def on_speaker(_src, t, name):
        speakers.append([round(float(t), 1), str(name)[:60]])

    def on_said(_src, t, name, text):
        said[(round(float(t), 1), str(name)[:60])] = str(text)[:2000]

    def save_track():
        db.run("UPDATE meetings SET speakers=?, said=? WHERE id=?", json.dumps(speakers[-5000:]),
               json.dumps([[t, n, x] for (t, n), x in list(said.items())[-3000:]]), mid)

    started = time.time()
    end_by = datetime.strptime(ev["end_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc) + timedelta(minutes=20)
    hard_stop = started + 4 * 3600
    with sync_playwright() as p:
        browser = _launch(p)
        ctx = browser.new_context(permissions=["microphone", "camera"], locale="en-GB", viewport={"width": 1280, "height": 800},
                                  user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                                              "Chrome/140.0.0.0 Safari/537.36"))
        page = ctx.new_page()
        page.expose_binding("__vellumPart", on_part)
        page.expose_binding("__vellumSpeaker", on_speaker)
        page.expose_binding("__vellumSaid", on_said)
        page.add_init_script(HOOK_JS.replace("__SEG__", str(SEG)))
        try:
            page.goto(ev["link"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
            for label in ("Got it", "Dismiss", "Close"):
                _click_if(page, f'button:has-text("{label}")', 800)
            try:
                name_box = page.locator('input[aria-label="Your name"], input[placeholder="Your name"], input[aria-label*="your name" i]').first
                name_box.wait_for(timeout=12000)
                name_box.fill(bot_name)
            except Exception:
                pass                                        # signed in: no name to type
            _click_if(page, '[aria-label*="Turn off microphone" i]')
            _click_if(page, '[aria-label*="Turn off camera" i]')
            joined = False
            for label in ("Ask to join", "Join now", "Join anyway", "Join"):
                try:
                    page.get_by_role("button", name=re.compile(rf"^\s*{label}\s*$", re.I)).first.click(timeout=4000)
                    joined = True
                    break
                except Exception:
                    continue
            if not joined:
                raise RuntimeError("couldn't find Meet's join button")
            db.run("UPDATE cal_events SET bot_status='waiting' WHERE id=?", event_id)
            admitted_by = time.time() + ADMIT_WAIT
            while not _in_call(page):
                if state["stop"] or time.time() > admitted_by:
                    raise _NotAdmitted("Nobody let the notetaker in." if not state["stop"] else "Stopped before it was let in.")
                text = _body(page)
                if DENIED.search(text):
                    raise _NotAdmitted("The host didn't let the notetaker in, or Google refused it.")
                page.wait_for_timeout(1500)

            db.run("UPDATE cal_events SET bot_status='in_call' WHERE id=?", event_id)
            _say_hello(page, firm, u["name"])
            if not _click_if(page, '[aria-label*="Turn on captions" i]', 3000):
                try:
                    page.keyboard.press("c")
                except Exception:
                    pass
            alone_since, last_save = None, time.time()
            while True:
                page.wait_for_timeout(2000)
                if state["stop"] or (db.one("SELECT join_choice FROM cal_events WHERE id=?", event_id) or {}).get("join_choice") == "no":
                    break
                if time.time() > hard_stop or datetime.now(timezone.utc) > end_by:
                    break
                text = _body(page)
                if not _in_call(page) and ENDED.search(text):
                    break
                if ALONE.search(text):
                    alone_since = alone_since or time.time()
                    if time.time() - alone_since > ALONE_SECS:
                        break
                else:
                    alone_since = None
                try:
                    if page.evaluate("window.__vellumQuiet ? window.__vellumQuiet() : 0") > SILENT_SECS:
                        break
                except Exception:
                    pass
                if time.time() - last_save > 30:
                    save_track()
                    last_save = time.time()
            seconds = int(time.time() - started)
            try:
                n = page.evaluate("window.__vellumStop()")
                parts[0] = max(parts[0], int(n or 0))
            except Exception:
                pass
            _click_if(page, '[aria-label*="Leave call" i], [aria-label*="Leave meeting" i]', 3000)
        except _NotAdmitted as e:
            browser.close()
            meetings.discard(mid)
            db.run("UPDATE cal_events SET bot_status='not_admitted', bot_error=?, meeting_id=NULL WHERE id=?", str(e), event_id)
            return
        finally:
            try:
                browser.close()
            except Exception:
                pass
    save_track()
    have = db.one("SELECT COUNT(*) n FROM meeting_parts WHERE meeting_id=?", mid)["n"]
    if not have:
        meetings.discard(mid)
        db.run("UPDATE cal_events SET bot_status='failed', bot_error=?, meeting_id=NULL WHERE id=?",
               "The notetaker got in but heard nothing.", event_id)
        return
    meetings.finish(mid, seconds, max(have, parts[0]))
    db.run("UPDATE cal_events SET bot_status='done' WHERE id=?", event_id)
    db.audit(u["username"], "notetaker_left", ev["matter_id"], ev["title"][:120])


class _NotAdmitted(Exception):
    pass


def _say_hello(page, firm, person):
    """Tell everyone in the call, in writing, that notes are being taken."""
    msg = (f"Hello, I'm the notetaker for {firm}. I'm making notes of this call for {person}. "
           f"If you'd rather I didn't, please say so and I'll leave.")
    try:
        if not _click_if(page, '[aria-label*="Chat with everyone" i], [aria-label*="Open chat" i]', 3000):
            return
        box = page.locator('textarea[aria-label*="Send a message" i], textarea[placeholder*="Send a message" i], textarea').first
        box.fill(msg, timeout=4000)
        box.press("Enter")
        page.wait_for_timeout(800)
        _click_if(page, '[aria-label*="Chat with everyone" i], [aria-label*="Close" i]', 1500)
    except Exception:
        pass
