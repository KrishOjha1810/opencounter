"""Edge cases on the WhatsApp channel: retries, order of delivery, unknown
and double-mapped numbers. Mock Graph API in process, no network."""
import asyncio

import httpx
import pytest

from app import catalog, config, db
from app.channels import whatsapp
from app.speech import tts
from mockwa import server as mock
from tests.edge_support import check_invariants, reset

SECRET = "edge-secret"
GUPTA = "+919800000101"
VERMA = "+919800000104"
OWNER = "+919800000001"
STRANGER = "+919811113333"      # not the number tests/test_whatsapp.py checks


@pytest.fixture(autouse=True)
def wa(monkeypatch):
    monkeypatch.setattr(config, "WA_TOKEN", "t")
    monkeypatch.setattr(config, "WA_PHONE_ID", "PNID")
    monkeypatch.setattr(config, "WA_APP_SECRET", SECRET)
    monkeypatch.setattr(config, "WA_GRAPH", "inproc")
    monkeypatch.setenv("OC_WA_PARTY_PHONES", f"gupta={GUPTA},verma={VERMA}")
    monkeypatch.setenv("OC_WA_OWNER_PHONES", f"owner={OWNER}")
    monkeypatch.setattr(tts, "speak", lambda hi: None)
    reset()
    mock.reset()
    from app import main
    main.LOCKS.clear()
    yield
    check_invariants()
    whatsapp._ensure()
    for t in ("wa_seen", "wa_contact", "wa_unknown"):   # demo reset keeps these
        db.run(f"DELETE FROM {t}")


def post(payload):
    from app.main import app
    raw, h = mock.signed(payload, SECRET)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://oc") as c:
            return await c.post("/webhook/whatsapp", content=raw, headers=h)
    return asyncio.run(go())


def many(*payloads):
    """Several messages in ONE webhook body, in the order given."""
    body = payloads[0]
    for p in payloads[1:]:
        body["entry"][0]["changes"][0]["value"]["messages"] += \
            p["entry"][0]["changes"][0]["value"]["messages"]
    return body


def current(pid):
    return db.one("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                  "'OC-SEED%' ORDER BY id DESC LIMIT 1", pid)


def bodies(phone):
    out = []
    for s in mock.sent():
        if s["to"] != phone.lstrip("+"):
            continue
        out.append((s.get("text") or {}).get("body")
                   or ((s.get("interactive") or {}).get("body") or {}).get("text")
                   or (s.get("document") or {}).get("caption") or "")
    return out


def last_buttons(phone):
    for s in reversed(mock.sent()):
        if s["to"] == phone.lstrip("+") and s.get("type") == "interactive":
            it = s["interactive"]
            if it["type"] == "button":
                return [b["reply"]["id"] for b in it["action"]["buttons"]]
            return [r["id"] for sec in it["action"]["sections"] for r in sec["rows"]]
    return []


def yes_id(phone):
    return next(b for b in last_buttons(phone) if b.startswith("yes:"))


def sales():
    return db.one("SELECT COUNT(*) n FROM tally_outbox WHERE kind='sale'")["n"]


def test_yes_webhook_retried_bills_once():
    post(mock.inbound(VERMA, text="Monaco ek peti"))
    p = mock.inbound(VERMA, button=(yes_id(VERMA), "Haan, sahi hai"), wamid="wamid.YES1")
    post(p)
    post(p)
    post(p)
    assert current("verma")["state"] == "billed" and sales() == 1


def test_text_yes_and_button_yes_in_one_webhook_bill_once():
    post(mock.inbound(VERMA, text="Monaco ek peti"))
    post(many(mock.inbound(VERMA, text="haan"),
              mock.inbound(VERMA, button=(yes_id(VERMA), "Haan, sahi hai"))))
    assert current("verma")["state"] == "billed" and sales() == 1
    assert any("khula nahi" in b or "purana" in b.lower() for b in bodies(VERMA))


def test_correction_then_old_yes_out_of_order_does_not_bill_unheard_order():
    post(mock.inbound(VERMA, text="Monaco ek peti"))
    old_yes = yes_id(VERMA)
    # the shop sends a change and taps the old yes; both land in one delivery
    post(many(mock.inbound(VERMA, text="Monaco do peti"),
              mock.inbound(VERMA, button=(old_yes, "Haan, sahi hai"))))
    o = current("verma")
    assert o["state"] == "awaiting_confirm", bodies(VERMA)
    assert any("badal chuka" in b for b in bodies(VERMA))
    post(mock.inbound(VERMA, button=(yes_id(VERMA), "Haan, sahi hai")))
    assert current("verma")["state"] == "billed"


def test_old_yes_before_correction_bills_the_heard_order_then_correction_is_new():
    post(mock.inbound(VERMA, text="Monaco ek peti"))
    old_yes = yes_id(VERMA)
    post(many(mock.inbound(VERMA, button=(old_yes, "Haan, sahi hai")),
              mock.inbound(VERMA, text="Monaco do peti")))
    os_ = db.q("SELECT state FROM orders WHERE party_id='verma' AND ref NOT LIKE "
               "'OC-SEED%' ORDER BY id")
    assert os_[0]["state"] == "billed"
    assert len(os_) == 2                                 # the change is its own order
    assert os_[-1]["state"] in ("awaiting_confirm", "clarifying")   # waits for its own yes


def test_option_button_arriving_after_text_answer_is_stale():
    post(mock.inbound(GUPTA, text="Maggi teen packet"))
    opt = last_buttons(GUPTA)[1]
    post(many(mock.inbound(GUPTA, text="pehla"),
              mock.inbound(GUPTA, button=(opt, "Maggi"))))
    o = current("gupta")
    assert o["state"] == "awaiting_confirm"
    from app.orders import service
    assert service.lines_of(o["id"])[0]["item_id"] == "maggi-12pk"


def test_button_from_another_shops_phone_does_nothing():
    post(mock.inbound(GUPTA, text="Monaco ek peti"))
    g_yes = yes_id(GUPTA)
    post(mock.inbound(VERMA, button=(g_yes, "Haan, sahi hai")))
    assert current("gupta")["state"] == "awaiting_confirm"
    assert current("verma") is None


def unknown_count():
    whatsapp._ensure()
    r = db.one("SELECT count FROM wa_unknown WHERE phone=?", STRANGER)
    return r["count"] if r else 0


def test_unknown_number_button_cannot_confirm():
    n = unknown_count()
    post(mock.inbound(GUPTA, text="Monaco ek peti"))
    post(mock.inbound(STRANGER, button=(yes_id(GUPTA), "Haan, sahi hai")))
    assert current("gupta")["state"] == "awaiting_confirm"
    assert unknown_count() == n + 1


def test_unknown_number_repeated_is_counted_never_ordered():
    n = unknown_count()
    for _ in range(3):
        post(mock.inbound(STRANGER, text="Parle-G 10 peti"))
    assert unknown_count() == n + 3
    assert db.one("SELECT COUNT(*) n FROM orders WHERE ref NOT LIKE 'OC-SEED%'")["n"] == 0


def test_staff_number_also_mapped_as_party_reaches_only_the_owner_line(monkeypatch):
    monkeypatch.setenv("OC_WA_PARTY_PHONES", f"gupta={OWNER}")
    db.init()
    assert whatsapp.route(OWNER) == ("owner", OWNER)
    post(mock.inbound(OWNER, text="Monaco ek peti"))
    assert db.one("SELECT COUNT(*) n FROM orders WHERE ref NOT LIKE 'OC-SEED%'")["n"] == 0


def test_owner_bill_button_over_whatsapp_bills_once():
    post(mock.inbound(OWNER, text="namaste"))
    post(mock.inbound(VERMA, text="Monaco ek peti"))
    from app import config as cfg
    old = cfg.AUTO_BILL
    cfg.AUTO_BILL = False
    try:
        post(mock.inbound(VERMA, button=(yes_id(VERMA), "Haan, sahi hai")))
    finally:
        cfg.AUTO_BILL = old
    o = current("verma")
    assert o["state"] == "needs_attention"
    b = mock.inbound(OWNER, button=(f"bill:{o['id']}", "Bill banao"), wamid="wamid.B1")
    post(b)
    post(b)
    post(mock.inbound(OWNER, button=(f"bill:{o['id']}", "Bill banao")))
    assert current("verma")["state"] == "billed" and sales() == 1


def test_photo_from_a_shop_is_refused_politely():
    mid = mock.add_media((config.SAMPLES / "bills" / "bill1_nestle.png").read_bytes(), "image/png")
    post(mock.inbound(VERMA, image_id=mid))
    assert any("Photo nahi" in b for b in bodies(VERMA))
    assert db.one("SELECT COUNT(*) n FROM purchase")["n"] == 0


def test_purchase_confirm_tapped_twice_over_whatsapp_adds_once():
    from app.stock import book
    post(mock.inbound(OWNER, text="Aaj Monaco do peti aayi"))
    pc = next(b for b in last_buttons(OWNER) if b.startswith("pconfirm:"))
    post(mock.inbound(OWNER, button=(pc, "Haan, chadha do")))
    post(mock.inbound(OWNER, button=(pc, "Haan, chadha do")))
    assert book.on_hand("monaco-10") == 144 + 144


def test_reaction_and_unsupported_types_change_nothing():
    post(mock.inbound(VERMA, text="Monaco ek peti"))
    p = mock.inbound(VERMA, text="x")
    m = p["entry"][0]["changes"][0]["value"]["messages"][0]
    m.pop("text")
    m.update(type="reaction", reaction={"emoji": "+1", "message_id": "wamid.X"})
    post(p)
    p2 = mock.inbound(VERMA, text="x")
    m2 = p2["entry"][0]["changes"][0]["value"]["messages"][0]
    m2.pop("text")
    m2.update(type="sticker", sticker={"id": "S1"})
    post(p2)
    assert current("verma")["state"] == "awaiting_confirm"


def test_message_for_another_business_number_is_ignored():
    post(mock.inbound(VERMA, text="Monaco ek peti", phone_id="OTHER"))
    assert current("verma") is None


def test_empty_button_id_is_ignored():
    post(mock.inbound(VERMA, text="Monaco ek peti"))
    post(mock.inbound(VERMA, button=("", "Haan")))
    assert current("verma")["state"] == "awaiting_confirm"
