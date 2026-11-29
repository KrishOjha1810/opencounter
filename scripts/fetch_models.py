"""Download the two speech models at pinned revisions (no weights in git)."""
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
print("models ready in", ROOT)
