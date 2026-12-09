"""Voice notes: transcribed on the office PC itself (faster-whisper), so audio never leaves the office.

The transcript (and an English translation, if the note isn't in English) are saved to the
matter as text documents, so they can be searched, summarised or translated again with AI.
"""
import os
import tempfile
from pathlib import Path

from . import ai, crypto, db

AUDIO_EXT = (".mp3", ".m4a", ".ogg", ".oga", ".opus", ".wav", ".aac", ".amr", ".wma", ".flac", ".3gp", ".webm", ".mp4")
MODEL = os.environ.get("CASEBOOK_WHISPER_MODEL", "small")   # multilingual; downloaded once (~480 MB)
LANGS = {
    "en": "English", "ur": "Urdu", "pa": "Punjabi", "hi": "Hindi", "bn": "Bengali", "ar": "Arabic", "fa": "Persian (Farsi/Dari)",
    "ps": "Pashto", "so": "Somali", "tr": "Turkish", "ku": "Kurdish", "sq": "Albanian", "pl": "Polish", "ro": "Romanian",
    "ru": "Russian", "uk": "Ukrainian", "fr": "French", "pt": "Portuguese", "es": "Spanish", "ta": "Tamil", "sw": "Swahili",
    "am": "Amharic", "ln": "Lingala", "yo": "Yoruba", "zh": "Chinese", "vi": "Vietnamese", "gu": "Gujarati", "ne": "Nepali",
    "si": "Sinhala", "it": "Italian", "de": "German", "nl": "Dutch", "lt": "Lithuanian", "bg": "Bulgarian", "hu": "Hungarian",
}
_model = None
# Short dictation (speak-to-fill, search): an English-only distilled model, about 5x quicker than "small"
# on an office CPU, with greedy decoding. Loaded once and kept in memory.
DICTATE_MODEL = os.environ.get("CASEBOOK_DICTATE_MODEL", "distil-small.en")
_dictate = None
HINT = ("Home Office, asylum, appeal, tribunal, FLR(M), ILR, BRP, eVisa, Appendix FM, spouse visa, "
        "C100, Form E, FHDRA, non-molestation order.")


def hint() -> str:
    """Words the speech model should expect, with the firm's own name from Settings."""
    from . import db
    try:
        firm = db.setting("firm_name", "")
    except Exception:
        firm = ""
    return HINT[:-1] + (f", {firm}." if firm else ".")


VOICE_TASK = """This is an automatic transcript of a voice note sent to the firm, spoken in {lang}. It may contain
transcription mistakes. Produce two sections, in this order, with these exact headings:
ENGLISH
A faithful, complete English translation (if it is already English, a cleaned-up version that keeps every
point). Keep the speaker's meaning; don't add anything. Put anything unclear in [unclear: ...].
SUMMARY
Who seems to be speaking and to whom, then bullet points: what they are saying or asking, any facts that
matter to the case (names, dates, places, amounts), any deadlines or appointments mentioned, and anything the
firm needs to do. Mark guesses with [CHECK]."""


def is_audio(filename: str, mime: str | None = None) -> bool:
    return filename.lower().endswith(AUDIO_EXT) or (mime or "").startswith("audio/")


def models_dir() -> Path:
    p = Path(os.environ.get("CASEBOOK_MODELS") or Path(db.DATA_DIR).resolve().parent / "models")
    p.mkdir(parents=True, exist_ok=True)
    return p


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def _get_model():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        threads = max(1, (os.cpu_count() or 2) - 1)       # leave one core free for everyone else
        _model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=threads,
                              download_root=str(models_dir()))
    return _model


def _get_dictate():
    global _dictate
    if _dictate is None:
        from faster_whisper import WhisperModel
        threads = max(1, (os.cpu_count() or 2) - 1)
        try:
            _dictate = WhisperModel(DICTATE_MODEL, device="cpu", compute_type="int8", cpu_threads=threads,
                                    download_root=str(models_dir()))
        except Exception:
            _dictate = _get_model()          # couldn't download the quick model: use the main one
    return _dictate


def dictate(path: str) -> str:
    """Quick English typing-out for a few spoken sentences."""
    m = _get_dictate()
    segs, _ = m.transcribe(decode(path), language="en", beam_size=1, best_of=1, without_timestamps=True,
                           vad_filter=True, condition_on_previous_text=False, initial_prompt=hint())
    return " ".join(s.text.strip() for s in segs if s.text.strip())


def warm_up():
    """Load the dictation model in the background at start-up, so the first Speak press is quick."""
    import threading
    if not available():
        return
    def go():
        try:
            import numpy as np
            _get_dictate().transcribe(np.zeros(16000, dtype=np.float32), language="en", beam_size=1)
        except Exception:
            pass
    threading.Thread(target=go, daemon=True).start()


def _stamp(s: float) -> str:
    s = int(s)
    return f"[{s // 60:02d}:{s % 60:02d}]"


def decode(path: str):
    """Audio file -> 16 kHz mono float32, done here rather than by faster-whisper so newer
    PyAV releases (which dropped an argument faster-whisper passes) still work."""
    import av
    import numpy as np
    chunks = []
    with av.open(path, mode="r") as container:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def decode_sides(src):
    """A two-channel recording made by Vellum of an online call (left: the person's microphone, right: the
    call's own sound) -> (left, right) at 16 kHz, or None if the recording has one channel."""
    import av
    import numpy as np
    if hasattr(src, "seek"):
        src.seek(0)
    with av.open(src, mode="r") as container:
        stream = container.streams.audio[0]
        if (stream.codec_context.channels or 1) < 2:
            return None
        resampler = av.AudioResampler(format="s16p", layout="stereo", rate=16000)
        left, right = [], []
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                a = out.to_ndarray()
                left.append(a[0]); right.append(a[1])
        for out in resampler.resample(None):
            a = out.to_ndarray()
            left.append(a[0]); right.append(a[1])
    if not left:
        return None
    return (np.concatenate(left).astype(np.float32) / 32768.0, np.concatenate(right).astype(np.float32) / 32768.0)


def side(sides, start: float, end: float) -> str:
    """Who was louder between two times: 'me' (microphone), 'them' (the call), or '' if it's unclear."""
    import numpy as np
    if not sides:
        return ""
    a, b = int(max(0, start) * 16000), int(max(start + 0.2, end) * 16000)
    left, right = sides[0][a:b], sides[1][a:b]
    if not len(left) or not len(right):
        return ""
    el, er = float(np.sqrt(np.mean(left ** 2))), float(np.sqrt(np.mean(right ** 2)))
    if el > 1.6 * er and el > 0.004:
        return "me"
    if er > 1.6 * el and er > 0.004:
        return "them"
    return ""


def _run(path: str, task: str, language: str | None = None):
    segs, info = _get_model().transcribe(decode(path), task=task, language=language, beam_size=5,
                                         condition_on_previous_text=False)
    lines = [f"{_stamp(s.start)} {s.text.strip()}" for s in segs if s.text.strip()]
    return "\n".join(lines), info


def transcribe(doc_id: int):
    """Called in the background after a voice note is uploaded."""
    from .main import store_document   # late import: main imports this module
    from . import search
    d = db.one("SELECT * FROM documents WHERE id=?", doc_id)
    if not d or d.get("ocr_status") == "done":
        return
    db.run("UPDATE documents SET ocr_status='transcribing' WHERE id=?", doc_id)
    tmp = None
    try:
        suffix = Path(d["filename"]).suffix or ".audio"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(crypto.load(d["stored_name"]))
            tmp = f.name
        text, info = _run(tmp, "transcribe")
        lang = LANGS.get(info.language, info.language)
        stem = Path(d["filename"]).stem
        mins = int(info.duration // 60), int(info.duration % 60)
        head = (f"Transcript of {d['filename']} ({mins[0]}m {mins[1]:02d}s)\nLanguage detected: {lang}\n"
                "Made automatically on the office PC. Check anything important against the recording.\n\n")
        saved = [store_document(d["matter_id"], f"{stem} - transcript ({lang}).txt",
                                (head + (text or "(no speech found)")).encode("utf-8"), "text/plain",
                                "Vellum (voice note)", "system")]
        ai_done = False
        if text and ai.available() and ai.automatic_ok("Summarising a voice note"):     # else the free translation below
            try:
                m = db.one("SELECT client_id FROM matters WHERE id=?", d["matter_id"])
                client = db.one("SELECT * FROM clients WHERE id=?", m["client_id"]) if m else {}
                res = ai.run(VOICE_TASK.format(lang=lang), [{"filename": f"{stem} - transcript ({lang})", "text": text}],
                             client or {}, model=ai.STANDARD_MODEL, live=False)
                out = res["text"].strip()
                summary = out.split("SUMMARY", 1)[-1].strip(" :#\n")[:1500] if "SUMMARY" in out else out[:1500]
                saved.append(store_document(d["matter_id"], f"{stem} - English and summary.txt",
                                            (f"{d['filename']}: English translation and summary (AI, spoken in {lang}). "
                                             "Check against the recording before relying on it.\n\n" + out).encode("utf-8"),
                                            "text/plain", "Vellum (voice note, AI)", "system"))
                db.run("UPDATE documents SET summary=? WHERE id=?", summary, saved[-1]["id"])
                ai_done = True
                try:
                    from . import deadlines
                    deadlines.scan(saved[-1]["id"], out)     # appointments or deadlines said in the voice note
                except Exception:
                    pass
            except Exception:
                ai_done = False      # fall back to the free translation below
        if info.language != "en" and text and not ai_done:
            eng, _ = _run(tmp, "translate", info.language)
            head = (f"English translation of {d['filename']} (spoken in {lang})\n"
                    "Rough automatic translation made on the office PC. For anything that will be relied on "
                    "(statements, evidence), use 'Translate into English' with AI or a qualified interpreter.\n\n")
            saved.append(store_document(d["matter_id"], f"{stem} - English translation.txt",
                                        (head + eng).encode("utf-8"), "text/plain", "Vellum (voice note)", "system"))
        for s in saved:
            search.index_document(s["id"])
        db.run("UPDATE documents SET ocr_status='done', summary=? WHERE id=?",
               f"Voice note in {lang}, {mins[0]}m {mins[1]:02d}s. " +
               ("Transcript, English translation and summary saved as separate documents." if ai_done
                else "Transcript saved as a separate document."), doc_id)
    except Exception as e:
        db.run("UPDATE documents SET ocr_status=? WHERE id=?", f"failed: {e}"[:200], doc_id)
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
