"""Speech to text on this machine: Oriserve Whisper-Hindi2Hinglish-Swift
(Apache-2.0) through faster-whisper, CTranslate2 int8. Roman output."""
import threading
import time
from pathlib import Path

from .. import config

_model = None
_lock = threading.Lock()
STATUS = {"stt": "loading"}

# Words that bias the decoder toward trade vocabulary.
PROMPT = ("Bhaiya, Maggi, Parle-G, peti, ladi, dozen, bora, dedh, dhai, "
          "das wala, paanch wala, Surf Excel, Tata namak, Colgate.")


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
                           initial_prompt=PROMPT, vad_filter=False,
                           condition_on_previous_text=False)
    text = " ".join(s.text.strip() for s in segs).strip()
    return text, int((time.time() - t0) * 1000)
