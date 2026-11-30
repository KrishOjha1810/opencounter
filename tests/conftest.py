import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="oc-test-")
os.environ.setdefault("OC_DATA", _tmp)
os.environ.setdefault("OC_DB", str(Path(_tmp) / "test.db"))
os.environ.setdefault("OC_TALLY_URL", "inproc")
os.environ["OC_VARY"] = "0"            # exact reply text in tests
for _k in ("GEMINI_API_KEY", "OC_LLM_KEY", "ANTHROPIC_API_KEY"):
    os.environ[_k] = ""                  # never call out from tests
