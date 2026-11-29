"""Download the speech models at pinned revisions (no weights in git)."""
import hashlib
import urllib.request
from pathlib import Path

from huggingface_hub import hf_hub_download, snapshot_download

ROOT = Path(__file__).resolve().parent.parent / "models"
STT = ("MSpider3/whisper-hindi2hinglish-swift-ct2",
       "484362f23d657c07c2762ce1c52d7b4a7ab49d25")
TTS = ("rhasspy/piper-voices", "7d1912925c997866f80a3948d2122926c87a6058")

snapshot_download(STT[0], revision=STT[1], local_dir=ROOT / "stt-swift",
                  allow_patterns=["config.json", "model.bin",
                                  "preprocessor_config.json", "tokenizer.json",
                                  "vocabulary.json", "README.md"])
for f in ["hi/hi_IN/priyamvada/medium/hi_IN-priyamvada-medium.onnx",
          "hi/hi_IN/priyamvada/medium/hi_IN-priyamvada-medium.onnx.json"]:
    hf_hub_download(TTS[0], f, revision=TTS[1], local_dir=ROOT / "tts")
# Kokoro v1.0 (Apache-2.0), the default voice; checked by sha256
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
KOKORO_FILES = {
    "kokoro-v1.0.onnx": "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


kdir = ROOT / "tts/kokoro"
kdir.mkdir(parents=True, exist_ok=True)
for name, want in KOKORO_FILES.items():
    dest = kdir / name
    if not dest.exists() or sha(dest) != want:
        urllib.request.urlretrieve(KOKORO + name, dest)
    if sha(dest) != want:
        dest.unlink()
        raise SystemExit(f"{name}: checksum mismatch")
print("models ready in", ROOT)
