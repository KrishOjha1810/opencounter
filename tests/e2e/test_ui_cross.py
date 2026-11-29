"""Browser check of the desk panels the four feature branches added: udhaar
and payment claims, supplier POs, returns, the packing list and the shop's
words. Each panel must render with real data, its buttons must change the
right thing (checked through the API), with no JS errors and no sideways
scroll at 390 px and 1440 px.

Dev only, like tests/e2e/test_ui.py (Playwright plus system Chrome). Runs its
own server on a port from 8501 up. Screenshots land in var/screens/cross-*.png.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

from tests.e2e.test_ui import LAPTOP, PHONE, SHOTS, no_side_scroll, open_page  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OWNER = "+910000000001"


def port_from(start=8501, end=8599):
    for p in range(start, end):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    pytest.skip("no free port in 8501-8599")


@pytest.fixture(scope="module")
def server():
    port = port_from()
    data = Path(tempfile.mkdtemp(prefix="oc-e2e-cross-"))
    env = dict(os.environ)
    env.update({"OC_TALLY_URL": "inproc", "OC_DATA": str(data), "OC_DB": str(data / "oc.db"),
                "OC_SUMMARY_AT": "off"})
    log = open(data / "server.log", "w")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.time() + 180
        while True:
            try:
                h = json.load(urllib.request.urlopen(base + "/api/health", timeout=2))
                if "loading" not in (h.get("stt"), h.get("ocr")):
                    break
            except OSError:
                pass
            if proc.poll() is not None or time.time() > deadline:
                pytest.fail("server did not start, see " + str(data / "server.log"))
            time.sleep(0.5)
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        b = None
        for kw in ({"channel": "chrome"}, {}):
            try:
                b = p.chromium.launch(**kw)
                break
            except Exception:  # noqa: BLE001
                continue
        if b is None:
            pytest.skip("no Chrome or Playwright Chromium available")
        yield b
        b.close()


def get(base, path):
    return json.load(urllib.request.urlopen(base + path, timeout=10))


def post(base, path, form=None, body=None):
    if body is not None:
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
    else:
        req = urllib.request.Request(base + path,
                                     data=urllib.parse.urlencode(form or {}).encode())
    return json.load(urllib.request.urlopen(req, timeout=30))


def send(base, line, sender, text):
    """Post a text message and wait until its replies are stored."""
    q = f"/api/messages?line={line}&sender={urllib.parse.quote(sender)}"
    before = len([m for m in get(base, q) if m["direction"] == "out"])
    post(base, "/api/messages", {"line": line, "sender": sender, "kind": "text", "text": text})
    deadline = time.time() + 60
    while time.time() < deadline:
        if len([m for m in get(base, q) if m["direction"] == "out"]) > before:
            time.sleep(0.3)
            return
        time.sleep(0.2)
    raise AssertionError(f"no reply to {text!r}")


def shot(page, name, full=True):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.wait_for_timeout(500)
    page.screenshot(path=str(SHOTS / f"cross-{name}.png"), full_page=full)


@pytest.fixture(scope="module")
def world(server):
    post(server, "/api/demo/reset")
    send(server, "order", "gupta", "Surf 1kg 2 peti")
    send(server, "order", "gupta", "haan")
    bill = next(o for o in get(server, "/api/orders") if o["state"] == "billed")
    send(server, "order", "gupta", f"Surf 1kg 1 peti wapas, bill {bill['bill_no']}")
    send(server, "order", "jaiambe", "700 UPI kar diya")
    send(server, "owner", OWNER, "order bana do")
    send(server, "order", "verma", "Maggi bada 1 peti")
    if any(o["state"] == "clarifying" for o in get(server, "/api/orders")):
        send(server, "order", "verma", "pehla")
    send(server, "order", "verma", "haan")
    return {"bill": bill}


def test_new_desk_panels_render_and_their_buttons_work(server, browser, world):
    phone = open_page(browser, server, PHONE)
    phone.locator("#udhaarSheet").wait_for(state="visible")
    phone.locator("#opsReturns .entry").first.wait_for()
    no_side_scroll(phone)
    shot(phone, "panels-390")
    assert not phone.errors, phone.errors
    phone.close()

    page = open_page(browser, server, LAPTOP)
    expect = sync_api.expect
    page.locator("#udhaarSheet").wait_for(state="visible")
    expect(page.locator("#udhaar")).to_contain_text("Gupta")
    expect(page.locator("#udhaarClaims")).to_contain_text("700")
    expect(page.locator("#opsPos")).to_contain_text("Shree Ganesh")
    expect(page.locator("#opsReturns")).to_contain_text("Surf")
    no_side_scroll(page)
    shot(page, "panels-1440")

    # udhaar: the owner's yes from the desk
    page.locator("#udhaarClaims button", has_text="mil gaye").first.click()
    page.wait_for_function("() => !document.querySelector('#udhaarClaims .entry.att')",
                           timeout=15000)
    claim = next(c for c in get(server, "/api/udhaar")["claims"] if c["party"]["id"] == "jaiambe")
    assert claim["state"] == "confirmed"

    # returns: approve into stock
    page.locator("#opsReturns button", has_text="Stock mein").first.click()
    page.wait_for_function(
        "() => document.querySelector('#opsReturns').innerText.includes('Wapas liya')",
        timeout=15000)
    assert get(server, "/api/returns")[0]["state"] == "approved"

    # POs: send the draft
    page.locator("#opsPos button", has_text="Haan, bhejo").first.click()
    page.wait_for_function(
        "() => document.querySelector('#opsPos').innerText.includes('Supplier ko gaya')",
        timeout=15000)
    assert get(server, "/api/pos")[0]["state"] in ("open", "partial", "closed")
    shot(page, "after-decisions-1440")

    # the packing list opens as a picture
    page.locator("#opsPackBtn").click()
    page.locator(".lightbox img").wait_for(timeout=15000)
    shot(page, "packing-1440", full=False)
    page.locator(".lightbox").click()

    # the shop's words sheet renders (a word, or the empty line)
    page.locator("#words li").first.wait_for()
    words = get(server, "/api/words")
    if words:
        n = page.locator("#words li.word").count()
        page.locator("#words li.word button.wx").first.click()
        page.wait_for_function(f"() => document.querySelectorAll('#words li.word').length < {n}",
                               timeout=10000)
        assert len(get(server, "/api/words")) == len(words) - 1
    page.locator("#wordsSheet").scroll_into_view_if_needed()
    shot(page, "words-1440", full=False)
    no_side_scroll(page)

    # Tally panel lists the new voucher kinds
    expect(page.locator("#vouchers")).to_contain_text("Credit Note", timeout=15000)
    expect(page.locator("#vouchers")).to_contain_text("Purchase Order")
    expect(page.locator("#vouchers")).to_contain_text("Receipt")
    assert not page.errors, page.errors

    phone = open_page(browser, server, PHONE)
    phone.locator("#opsReturns .entry").first.wait_for()
    no_side_scroll(phone)
    shot(phone, "after-decisions-390")
    assert not phone.errors, phone.errors
    phone.close()
    page.close()
