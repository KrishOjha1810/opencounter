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

# Demo mode: the sample shop comes set up, with a one-tap demo login on the
# login screen. Set OC_DEMO_MODE=0 for a real shop; an empty database then
# opens the first-run setup.
DEMO_MODE = os.environ.get("OC_DEMO_MODE", "1") == "1"

AUTO_BILL = os.environ.get("OC_AUTO_BILL", "1") == "1"
HIGH_VALUE_CAP = float(os.environ.get("OC_HIGH_VALUE_CAP", "25000"))
MAX_CLARIFY_TURNS = 2
MAX_OPTIONS = 3

STT_MODEL = os.environ.get("OC_STT_MODEL", "")       # path or HF id; "" = auto
TTS_VOICE = os.environ.get("OC_TTS_VOICE", "")       # path to piper .onnx; "" = auto
# kokoro (default when its model is present) or piper
TTS_ENGINE = os.environ.get("OC_TTS_ENGINE", "kokoro")
# OpenCounter's own voice: a blend of two Kokoro Hindi voices
KOKORO_VOICE = os.environ.get("OC_KOKORO_VOICE", "hm_omega:0.6,hm_psi:0.4")
# a touch quicker than Kokoro's default; 0.95 sounded sleepy on the phone
KOKORO_SPEED = os.environ.get("OC_KOKORO_SPEED", "1.1")
# say the same thing in a few natural ways (tests turn this off for exact text)
VARY = os.environ.get("OC_VARY", "1") == "1"
MODELS = Path(os.environ.get("OC_MODELS", ROOT / "models"))

# WhatsApp Cloud API (Meta). The channel is off unless token and phone id are set.
WA_TOKEN = os.environ.get("OC_WA_TOKEN", "")
WA_PHONE_ID = os.environ.get("OC_WA_PHONE_ID", "")
WA_VERIFY_TOKEN = os.environ.get("OC_WA_VERIFY_TOKEN", "")
WA_APP_SECRET = os.environ.get("OC_WA_APP_SECRET", "")
WA_GRAPH = os.environ.get("OC_WA_GRAPH", "https://graph.facebook.com/v21.0").rstrip("/")

VISION_PROVIDER =os.environ.get("OC_VISION", "local")  # local | gemini
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")

# Optional small LLM for messages the rules cannot read (text only, never
# orders or bills). Off unless the provider's key is set.
# gemini (default, GEMINI_API_KEY) | openai (any OpenAI-compatible server,
# e.g. Groq or a local Ollama: OC_LLM_BASE_URL + OC_LLM_KEY) | anthropic
LLM_PROVIDER = os.environ.get("OC_LLM_PROVIDER", "gemini").lower()
LLM_KEY = os.environ.get("OC_LLM_KEY", "")
LLM_BASE_URL = os.environ.get("OC_LLM_BASE_URL", "").rstrip("/")
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
LLM_MODEL = os.environ.get("OC_LLM_MODEL", "") or {
    "gemini": "gemini-3.5-flash-lite", "anthropic": "claude-haiku-5-5",
}.get(LLM_PROVIDER, "llama-3.1-8b-instant")
LLM_TIMEOUT = float(os.environ.get("OC_LLM_TIMEOUT", "4"))

# Udhaar (credit) and payments
# UPI id printed on the bill as a QR; the default is an obviously fake demo id.
UPI_VPA_DEFAULT = "demo-wholesale@upi"
UPI_VPA = os.environ.get("OC_UPI_VPA", UPI_VPA_DEFAULT)
UPI_NAME = os.environ.get("OC_UPI_NAME", "")          # "" = the company name
# Tally ledgers a Receipt voucher debits (the party ledger is credited)
TALLY_CASH_LEDGER = os.environ.get("OC_TALLY_CASH_LEDGER", "Cash")
TALLY_BANK_LEDGER = os.environ.get("OC_TALLY_BANK_LEDGER", "Bank Account")
# "sabko yaad dila do" reminds parties whose outstanding is above this
REMIND_ABOVE = float(os.environ.get("OC_REMIND_ABOVE", "1000"))
