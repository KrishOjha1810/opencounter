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

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _logged_in_as_owner():
    """Older API tests call routes without logging in. Treat a request with
    no session cookie as the demo owner; tests/test_auth.py turns this off."""
    from app import auth
    auth.ASSUME = {"phone": "+910000000001", "name": "Ramesh (malik)", "role": "owner"}
    yield
    auth.ASSUME = None
