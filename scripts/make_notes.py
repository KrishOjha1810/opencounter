"""Render the sample voice notes with the bundled Hindi voice."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config, samples  # noqa: E402
from app.speech import tts  # noqa: E402

out = config.SAMPLES / "notes"
out.mkdir(parents=True, exist_ok=True)
for nid, line, label, ro, hi in samples.NOTES:
    name = tts.speak(hi)
    if name:
        (config.AUDIO_DIR / name).replace(out / f"{nid}.wav")
        print(nid, "ok")
