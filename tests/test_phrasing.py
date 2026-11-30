"""The phrasing layer: same facts and buttons, a few natural wordings,
picked the same way every time for the same shop, order and turn."""
from app import config
from app.orders import phrasing
from app.orders.reply import Reply


def readback():
    return Reply("Gupta ji, 2 peti Parle-G 10 wala. Kul 1,255 rupaye. Sahi hai?",
                 "गुप्ता जी, दो पेटी पारले जी दस वाला। कुल बारह सौ पचपन रुपये। सही है?",
                 [{"id": "yes:7:abc", "label": "Haan, sahi hai"},
                  {"id": "edit:7", "label": "Badlo"}], order_id=7, to="gupta")


def test_off_means_exact_text(monkeypatch):
    monkeypatch.setattr(config, "VARY", False)
    r = phrasing.apply("gupta", [readback()])[0]
    assert r.text == readback().text and r.hi == readback().hi


def test_on_keeps_facts_and_buttons_and_is_reproducible(monkeypatch):
    monkeypatch.setattr(config, "VARY", True)
    seen = set()
    for t in range(12):
        a = phrasing.vary(readback(), "gupta", t)
        b = phrasing.vary(readback(), "gupta", t)
        assert (a.text, a.hi) == (b.text, b.hi)           # deterministic
        assert "2 peti Parle-G 10 wala" in a.text and "1,255" in a.text
        assert "बारह सौ पचपन" in a.hi
        assert a.buttons == readback().buttons
        seen.add(a.text)
    assert len(seen) >= 3                                # it does vary


def test_bill_and_thanks_vary_together(monkeypatch):
    texts = set()
    for t in range(15):
        r = phrasing.vary(Reply("Bill ban gaya. Number 1001, kul Rs 438. Dhanyavaad!",
                                "बिल बन गया। नंबर एक हज़ार एक, कुल चार सौ अड़तीस रुपये। धन्यवाद!",
                                order_id=3, to="gupta"), "gupta", t)
        assert "Number 1001, kul Rs 438." in r.text
        texts.add(r.text)
    assert len(texts) >= 3


def test_owner_line_is_left_alone(monkeypatch):
    monkeypatch.setattr(config, "VARY", True)
    r = Reply("Order mil gaya.", "ऑर्डर मिल गया।", line="owner", to="+91000")
    for _ in range(5):
        phrasing.apply("gupta", [r])
    assert r.text == "Order mil gaya."
