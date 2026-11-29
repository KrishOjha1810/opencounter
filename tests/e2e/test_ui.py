"""Browser walk-through of the 3 minute demo, clicked like a presenter would.

Dev only: needs Playwright for Python (`.venv/bin/pip install playwright`), which is
not in requirements.txt. Uses the installed Google Chrome (channel="chrome") and falls
back to Playwright's own Chromium. Skipped when neither is available.

Screenshots land in var/screens/ at 390x844 (phone) and 1440x900 (laptop).
"""
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "var" / "screens"
PHONE = {"width": 390, "height": 844}
LAPTOP = {"width": 1440, "height": 900}
SLOW = 90_000  # first OCR or speech call can be slow on a cold machine


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server():
    port = free_port()
    data = Path(tempfile.mkdtemp(prefix="oc-e2e-"))
    env = dict(os.environ)
    env.update({"OC_TALLY_URL": "inproc", "OC_DATA": str(data), "OC_DB": str(data / "oc.db"),
                "OC_SUMMARY_AT": "off"})      # no evening summary in the middle of a UI run
    log = open(data / "server.log", "w")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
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
            except Exception:  # noqa: BLE001 - try the next browser
                continue
        if b is None:
            pytest.skip("no Chrome or Playwright Chromium available")
        yield b
        b.close()


def open_page(browser, base, viewport):
    ctx = browser.new_context(viewport=viewport, device_scale_factor=2 if viewport is PHONE else 1)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/")
    page.locator("#chips-order .sample").first.wait_for()
    page.locator("#stock .srow").first.wait_for()
    page.wait_for_function("document.fonts ? document.fonts.status === 'loaded' : true")
    page.errors = errors
    return page


def no_side_scroll(page):
    w = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
    assert w[0] <= w[1], f"horizontal scroll: content {w[0]}px wider than viewport {w[1]}px"


def shot(page, name, full=False):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.wait_for_timeout(450)  # let the chat pin to the bottom and flashes settle
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)


def live(page, line, text):
    """The reply buttons a presenter should tap next, under the newest bubble."""
    loc = page.locator(f"#chat-{line} .mbtns.live").filter(has_text=text)
    loc.wait_for(timeout=SLOW)
    return loc


def bot_count(page, line):
    return page.locator(f"#chat-{line} .msg.bot").count()


def wait_bot_reply(page, line, before):
    page.wait_for_function(
        "([sel, n]) => document.querySelectorAll(sel).length > n",
        arg=[f"#chat-{line} .msg.bot", before], timeout=SLOW)
    return page.locator(f"#chat-{line} .msg.bot").last


def all_stale(page, line):
    """Every reply button except the live group is disabled."""
    return page.evaluate(
        """(line) => Array.from(document.querySelectorAll('#chat-' + line + ' .mbtns:not(.live) button'))
             .every(b => b.disabled)""", line)


def test_presenter_walkthrough(server, browser):
    # Empty desk, both sizes.
    phone = open_page(browser, server, PHONE)
    assert "Order line" in phone.locator("#guideText").inner_text()
    no_side_scroll(phone)
    shot(phone, "01-start-390")
    phone.close()

    page = open_page(browser, server, LAPTOP)
    expect = sync_api.expect
    expect(page.locator("#chips-order .sample.next")).to_have_count(1)
    no_side_scroll(page)
    shot(page, "01-start-1440")

    # 1. Order line: sample n1, the bot asks which Maggi.
    page.locator('#chips-order [data-sample="n1"]').click()
    ask = live(page, "order", "Maggi")
    expect(page.locator("#chat-order .msg.bot").last).to_contain_text("Maggi kaunsa")
    expect(page.locator("#guideText")).to_contain_text("dabaiye")
    assert ask.locator("button").count() >= 2
    expect(page.locator("#orders")).to_contain_text("Gupta Kirana Store")
    shot(page, "02-maggi-question-1440")

    # 2. Tap the first option; the question's buttons go stale, the read-back arrives.
    first_label = ask.locator("button").first.inner_text()
    ask.locator("button").first.click()
    confirm = live(page, "order", "Haan")
    expect(page.locator("#chat-order .msg.bot").last).to_contain_text("Sahi hai")
    expect(page.locator("#chat-order .msg.me.tapped").last).to_contain_text(first_label)
    assert all_stale(page, "order")
    expect(page.locator("#chat-order .mbtns button.chosen").first).to_have_text(first_label)
    shot(page, "03-readback-1440")

    # 3. Haan: bill made, voucher in Tally.
    confirm.get_by_role("button", name=re.compile("^Haan")).click()
    expect(page.locator("#chat-order .msg.bot").last).to_contain_text("Aapka bill", timeout=SLOW)
    expect(page.locator("#chat-order")).to_contain_text("Bill ban gaya")
    # the bill itself arrives: a picture of the invoice and its PDF
    expect(page.locator("#chat-order .msg.bot").last.locator("img")).to_have_count(1)
    pdf = page.locator("#chat-order .msg.bot").last.locator("a.doc").get_attribute("href")
    assert page.request.get(server + pdf).headers["content-type"] == "application/pdf"
    expect(page.locator("#chat-order .mbtns.live")).to_have_count(0)
    assert all_stale(page, "order")
    order = page.locator("#orders .entry").first
    expect(order).to_contain_text("Bill ban gaya")
    expect(order).to_contain_text("Tally mein gaya", timeout=SLOW)
    expect(page.locator("#vouchers")).to_contain_text("Sales voucher")
    expect(page.locator("#vouchers")).to_contain_text("Tally mein gaya")
    expect(page.locator("#ledger")).to_contain_text("1 bill")
    shot(page, "04-billed-1440")

    # 4. Owner line: stock in by voice, then confirm.
    expect(page.locator("#chips-owner .sample.next")).to_have_count(1)
    page.locator('#chips-owner [data-sample="o1"]').click()
    stock_in = live(page, "owner", "chadha do")
    expect(page.locator("#chat-owner .msg.bot").last).to_contain_text("Stock chadha doon")
    stock_in.get_by_role("button", name=re.compile("chadha do")).click()
    expect(page.locator("#chat-owner .msg.bot").last).to_contain_text("Stock chadha diya", timeout=SLOW)
    assert all_stale(page, "owner")

    # 5. HUL bill photo: Vaseline is not our item, then confirm.
    expect(page.locator('#bills-owner [data-bill="bill3_hul"]')).to_have_class(re.compile("next"))
    page.locator('#bills-owner [data-bill="bill3_hul"]').click()
    expect(page.locator("#chat-owner .msg.me img").last).to_be_visible()
    vas = live(page, "owner", "hamara item nahi")
    expect(page.locator("#chat-owner .msg.bot").last).to_contain_text("VASELINE")
    shot(page, "05-bill-question-1440")
    vas.get_by_role("button", name="Ye hamara item nahi").click()
    for _ in range(4):  # any other unclear line: take the bot's first suggestion
        grp = page.locator("#chat-owner .mbtns.live")
        grp.wait_for(timeout=SLOW)
        if "chadha do" in grp.inner_text():
            break
        grp.locator("button").first.click()
        page.wait_for_timeout(300)
    expect(page.locator("#chat-owner .msg.bot").last).to_contain_text("Stock chadha doon")
    expect(page.locator("#purchases .entry").first).to_contain_text("Om Sai")
    expect(page.locator("#purchases .entry").first).to_contain_text("Hamara item nahi")
    page.locator("#chat-owner .mbtns.live").get_by_role("button", name=re.compile("chadha do")).click()
    expect(page.locator("#chat-owner .msg.bot").last).to_contain_text("Stock chadha diya", timeout=SLOW)
    expect(page.locator("#chat-owner .mbtns.live")).to_have_count(0)
    assert all_stale(page, "owner")
    expect(page.locator("#purchases .entry").first).to_contain_text("Stock mein chadha")
    expect(page.locator("#vouchers")).to_contain_text("Purchase voucher")

    # 6. Ask what is running low.
    n = bot_count(page, "owner")
    page.locator('#chips-owner [data-sample="o3"]').click()
    reply = wait_bot_reply(page, "owner", n)
    expect(reply).to_contain_text(re.compile("Mangwana|khatam|kam", re.I))
    no_side_scroll(page)
    shot(page, "06-done-1440")
    shot(page, "06-done-1440-full", full=True)
    assert not page.errors, page.errors
    page.close()

    # Same desk on a phone.
    phone = open_page(browser, server, PHONE)
    expect(phone.locator("#chat-order .msg.bot").last).to_contain_text("Aapka bill")
    no_side_scroll(phone)
    shot(phone, "07-done-390")
    phone.locator("#wrap-owner").scroll_into_view_if_needed()
    shot(phone, "07-done-390-owner")
    phone.locator("#desk").scroll_into_view_if_needed()
    shot(phone, "07-done-390-desk")
    shot(phone, "07-done-390-full", full=True)
    assert not phone.errors, phone.errors
    phone.close()
