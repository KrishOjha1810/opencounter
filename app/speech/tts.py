"""Text to speech on this machine. Kokoro (Apache-2.0 weights) with a blend
of its Hindi voices is the default and sounds the most human; Piper with the
hi_IN priyamvada voice is the fallback. Both run in a separate worker process (Piper is GPL-3.0-or-later; the voice is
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
_cache: dict = {}       # same sentence, same voice: reuse the wav ("Haan ji", fixed replies)
STATUS = {"tts": "loading"}


def voice_path() -> str:
    if config.TTS_VOICE:
        return config.TTS_VOICE
    return str(config.MODELS / "tts/hi/hi_IN/priyamvada/medium/"
               "hi_IN-priyamvada-medium.onnx")


def kokoro_files():
    d = config.MODELS / "tts/kokoro"
    return d / "kokoro-v1.0.onnx", d / "voices-v1.0.bin"


def _command():
    here = Path(__file__).parent
    model, voices = kokoro_files()
    if config.TTS_ENGINE == "kokoro" and model.exists() and voices.exists():
        try:
            import kokoro_onnx  # noqa: F401
            STATUS["engine"] = "kokoro"
            return [sys.executable, str(here / "kokoro_worker.py"), str(model),
                    str(voices), config.KOKORO_VOICE, config.KOKORO_SPEED]
        except ImportError:
            pass
    if not Path(voice_path()).exists():
        return None
    STATUS["engine"] = "piper"
    return [sys.executable, str(here / "piper_worker.py"), voice_path()]


def _start():
    global _proc
    if _proc is not None and _proc.poll() is None:
        return _proc
    cmd = _command()
    if cmd is None:
        STATUS["tts"] = "off"
        return None
    _proc = subprocess.Popen(cmd,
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
        hit = _cache.get(text_hi)
        if hit and (config.AUDIO_DIR / hit).exists():
            return hit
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
        if not res.get("ok"):
            return None
        if len(_cache) > 500:
            _cache.clear()
        _cache[text_hi] = name
        return name
