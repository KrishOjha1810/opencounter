"""Speech to text on this machine: Oriserve Whisper-Hindi2Hinglish-Swift
(Apache-2.0) through faster-whisper, CTranslate2 int8. Roman output."""
import threading
import time
from pathlib import Path

from .. import config

_model = None
_lock = threading.Lock()
STATUS = {"stt": "loading"}

UNIT_WORDS = "peti, ladi, darjan, bora, katta, dedh, dhai, das wala, bees wala."
_prompt = {"text": None}


def prompt() -> str:
    """Bias the decoder toward this wholesaler's own brand names, built from
    the catalogue (best sellers first) so a real catalogue works the same."""
    if _prompt["text"] is None:
        try:
            from .. import catalog
            seen, words = set(), []
            for it in catalog.items():
                name = " ".join(it["spoken"].split()[:2]) if it["family"] in (
                    "surf", "tatasalt", "goodday", "clinicplus", "thumsup",
                    "aashirvaad") else it["spoken"].split()[0]
                name = name.rstrip(",")
                if it["family"] not in seen:
                    seen.add(it["family"])
                    words.append(name)
            _prompt["text"] = ", ".join(words[:40]) + ", " + UNIT_WORDS
        except Exception:
            _prompt["text"] = "Maggi, Parle-G, Surf Excel, " + UNIT_WORDS
    return _prompt["text"]


def model_path() -> str:
    if config.STT_MODEL:
        return config.STT_MODEL
    return str(config.MODELS / "stt-swift")


def load():
    global _model
    with _lock:
        if _model is None:
            try:
                from faster_whisper import WhisperModel
                _model = WhisperModel(model_path(), device="cpu",
                                      compute_type="int8")
                STATUS["stt"] = "ready"
            except Exception as e:  # missing model: text and samples still work
                STATUS["stt"] = "off"
                STATUS["stt_error"] = str(e)
    return _model


def transcribe(path: str | Path) -> tuple[str, int]:
    m = load()
    if m is None:
        return "", 0
    t0 = time.time()
    segs, _ = m.transcribe(str(path), language="en", beam_size=5,
                           initial_prompt=prompt(), vad_filter=False,
                           condition_on_previous_text=False)
    text = " ".join(s.text.strip() for s in segs).strip()
    return text, int((time.time() - t0) * 1000)
