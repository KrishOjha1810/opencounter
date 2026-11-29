"""Settings. Every outside dependency has a key-free default."""
import os
from pathlib import Path

NAME = "OpenCounter"
ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("OC_DATA", ROOT / "var"))
DATA.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get("OC_DB", DATA / "opencounter.db"))
AUDIO_DIR = DATA / "audio"
AUDIO_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR = DATA / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
SAMPLES = ROOT / "samples"

TALLY_URL = os.environ.get("OC_TALLY_URL", "http://127.0.0.1:9000")
TALLY_MODE = os.environ.get("OC_TALLY", "mock")      # mock | real
TALLY_VOUCHER = os.environ.get("OC_TALLY_VOUCHER", "sales_invoice")  # or sales_order

AUTO_BILL = os.environ.get("OC_AUTO_BILL", "1") == "1"
HIGH_VALUE_CAP = float(os.environ.get("OC_HIGH_VALUE_CAP", "25000"))
MAX_CLARIFY_TURNS = 2
MAX_OPTIONS = 3

STT_MODEL = os.environ.get("OC_STT_MODEL", "")       # path or HF id; "" = auto
TTS_VOICE = os.environ.get("OC_TTS_VOICE", "")       # path to piper .onnx; "" = auto
# kokoro (default when its model is present) or piper
TTS_ENGINE = os.environ.get("OC_TTS_ENGINE", "kokoro")
# OpenCounter's own voice: a blend of two Kokoro Hindi voices
KOKORO_VOICE = os.environ.get("OC_KOKORO_VOICE", "hf_alpha:0.5,hf_beta:0.5")
KOKORO_SPEED = os.environ.get("OC_KOKORO_SPEED", "1.0")
MODELS = Path(os.environ.get("OC_MODELS", ROOT / "models"))

VISION_PROVIDER = os.environ.get("OC_VISION", "local")  # local | gemini
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
