"""Text to speech on this machine: Piper with the hi_IN priyamvada voice,
run in a separate worker process (Piper is GPL-3.0-or-later; the voice is
trained on CC BY-NC-SA data, so it is for non-commercial use only and must
be swapped before any paid use). If Piper is missing, replies are text only
and the browser may speak them itself."""
import json
import subprocess
import sys
import threading
import uuid
from pathlib import Path

from .. import config

_proc = None
_lock = threading.Lock()
STATUS = {"tts": "loading"}


def voice_path() -> str:
    if config.TTS_VOICE:
        return config.TTS_VOICE
    return str(config.MODELS / "tts/hi/hi_IN/priyamvada/medium/"
               "hi_IN-priyamvada-medium.onnx")


def _start():
    global _proc
    if _proc is not None and _proc.poll() is None:
        return _proc
    if not Path(voice_path()).exists():
        STATUS["tts"] = "off"
        return None
    worker = Path(__file__).with_name("piper_worker.py")
    _proc = subprocess.Popen([sys.executable, str(worker), voice_path()],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
    ready = _proc.stdout.readline()
    STATUS["tts"] = "ready" if "ready" in ready else "off"
    return _proc if STATUS["tts"] == "ready" else None


def load():
    with _lock:
        try:
            _start()
        except Exception:
            STATUS["tts"] = "off"


def speak(text_hi: str) -> str | None:
    """Write a WAV for this Devanagari text; return its file name."""
    if not text_hi:
        return None
    with _lock:
        p = _start()
        if p is None:
            return None
        name = f"r-{uuid.uuid4().hex[:12]}.wav"
        out = config.AUDIO_DIR / name
        try:
            p.stdin.write(json.dumps({"text": text_hi, "out": str(out)},
                                     ensure_ascii=False) + "\n")
            p.stdin.flush()
            res = json.loads(p.stdout.readline() or "{}")
        except (BrokenPipeError, ValueError):
            STATUS["tts"] = "off"
            return None
        return name if res.get("ok") else None
