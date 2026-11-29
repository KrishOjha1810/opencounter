"""WhatsApp Cloud API channel, end to end against the mock Graph API
(mockwa), through the real FastAPI app in process. No network."""
import asyncio
import shutil

import httpx
import pytest

from app import catalog, config, db
from app.channels import phones, whatsapp
from app.orders import owner
from app.orders.reply import Reply
from app.speech import stt, tts
from app.tally import client
from mockwa import server as mock

SECRET = "test-app-secret"
GUPTA = "+919800000101"          # mapped in by OC_WA_PARTY_PHONES below
OWNER = "+919800000001"          # mapped in by OC_WA_OWNER_PHONES below
STRANGER = "+919811112222"


@pytest.fixture(autouse=True)
def wa(monkeypatch):
    monkeypatch.setattr(config, "WA_TOKEN", "test-token")
    monkeypatch.setattr(config, "WA_PHONE_ID", "PNID")
    monkeypatch.setattr(config, "WA_VERIFY_TOKEN", "verify-me")
    monkeypatch.setattr(config, "WA_APP_SECRET", SECRET)
    monkeypatch.setattr(config, "WA_GRAPH", "inproc")
    monkeypatch.setenv("OC_WA_PARTY_PHONES", f"gupta={GUPTA}")
    monkeypatch.setenv("OC_WA_OWNER_PHONES", f"owner={OWNER}")
    monkeypatch.setattr(tts, "speak", lambda hi: None)
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    asyncio.run(client.reset())
    mock.reset()
    from app import main
    main.LOCKS.clear()
    yield


def app():
    from app.main import app as a
    return a


async def _req(method, url, **kw):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app()),
                                 base_url="http://oc") as c:
        return await c.request(method, url, **kw)


def post(payload, secret=SECRET, headers=None):
    raw, h = mock.signed(payload, secret)
    h.update(headers or {})
    return asyncio.run(_req("POST", "/webhook/whatsapp", content=raw, headers=h))


def to(phone):
    return [s for s in mock.sent() if s["to"] == phone.lstrip("+")]


def last_to(phone):
    out = to(phone)
    assert out, f"nothing sent to {phone}"
    return out[-1]


def ids_of(msg):
    it = msg["interactive"]
    if it["type"] == "button":
        return [(b["reply"]["id"], b["reply"]["title"]) for b in it["action"]["buttons"]]
    return [(r["id"], r["title"]) for s in it["action"]["sections"] for r in s["rows"]]


def current(pid):
    return db.one("SELECT * FROM orders WHERE party_id = ? AND ref NOT LIKE "
                  "'OC-SEED%' ORDER BY id DESC LIMIT 1", pid)


# ---------- webhook basics ----------

def test_verification_echoes_challenge_and_rejects_wrong_token():
    ok = asyncio.run(_req("GET", "/webhook/whatsapp", params={
        "hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "12345"}))
    assert ok.status_code == 200 and ok.text == "12345"
    bad = asyncio.run(_req("GET", "/webhook/whatsapp", params={
        "hub.mode": "subscribe", "hub.verify_token": "nope", "hub.challenge": "12345"}))
    assert bad.status_code == 403


def test_bad_signature_is_403_and_nothing_runs():
    r = post(mock.inbound(GUPTA, text="Maggi teen packet"), secret="wrong-secret")
    assert r.status_code == 403
    r = post(mock.inbound(GUPTA, text="Maggi teen packet"), secret=None)  # no header
    assert r.status_code == 403
    assert not mock.sent() and current("gupta") is None


def test_status_callbacks_are_ignored():
    r = post(mock.status_callback(GUPTA))
    assert r.status_code == 200 and r.json()["accepted"] == 0
    assert not mock.sent()


def test_same_wamid_twice_is_handled_once():
    p = mock.inbound(GUPTA, text="Maggi teen packet", wamid="wamid.DUP1")
    assert post(p).json()["accepted"] == 1
    n = len(mock.sent())
    assert post(p).json()["accepted"] == 0          # Meta retry
    assert len(mock.sent()) == n
    ins = db.q("SELECT * FROM message WHERE line='order' AND sender='gupta' "
               "AND direction='in'")
    assert len(ins) == 1


def test_health_reports_whatsapp():
    assert asyncio.run(_req("GET", "/api/health")).json()["whatsapp"] == "on"


# ---------- order line ----------

def test_text_order_buttons_pick_confirm_bill():
    post(mock.inbound(GUPTA, text="Maggi teen packet"))
    q = last_to(GUPTA)
    assert q["type"] == "interactive" and q["interactive"]["type"] == "button"
    assert "kaunsa" in q["interactive"]["body"]["text"].lower()
    opts = ids_of(q)
    assert opts[0][0].startswith("opt:") and all(len(t) <= 20 for _, t in opts)
    # the dashboard has both sides of the chat under the party
    msgs = db.q("SELECT direction, kind, text FROM message WHERE line='order' "
                "AND sender='gupta' ORDER BY id")
    assert msgs[0]["direction"] == "in" and msgs[0]["text"] == "Maggi teen packet"
    assert any(m["direction"] == "out" for m in msgs)

    post(mock.inbound(GUPTA, button=opts[0]))
    o = current("gupta")
    assert o["state"] == "awaiting_confirm"
    rb = last_to(GUPTA)
    yes = [i for i, _ in ids_of(rb) if i.startswith("yes:")]
    # yes:{order}:{fingerprint of the lines read back} (stale-button guard)
    assert len(yes) == 1 and yes[0].startswith(f"yes:{o['id']}:")

    post(mock.inbound(GUPTA, button=(yes[0], "Haan, sahi hai")))
    o = current("gupta")
    assert o["state"] == "billed" and o["tally_status"] == "posted"
    assert any("Bill ban gaya" in (s.get("text") or {}).get("body", "")
               or "Bill ban gaya" in (s.get("interactive") or {}).get("body", {}).get("text", "")
               for s in to(GUPTA))
    # the button tap shows in the dashboard with its title
    assert db.one("SELECT text FROM message WHERE kind='button' AND sender='gupta' "
                  "ORDER BY id DESC LIMIT 1")["text"] == "Haan, sahi hai"


def test_voice_note_goes_through_stt_and_voice_reply_is_ogg(monkeypatch, tmp_path):
    ogg = tmp_path / "n1.ogg"
    assert whatsapp.wav_to_ogg(config.SAMPLES / "notes" / "n1.wav", ogg)
    mid = mock.add_media(ogg.read_bytes(), "audio/ogg; codecs=opus")
    heard = {}

    def fake_stt(path):
        heard["path"] = path
        return "Bhaiya, Maggi teen packet aur Parle-G das wala do peti bhej do", 900
    monkeypatch.setattr(stt, "transcribe", fake_stt)

    def fake_tts(hi):        # the real Piper voice writes a WAV like this
        name = "r-test.wav"
        shutil.copy(config.SAMPLES / "notes" / "n4.wav", config.AUDIO_DIR / name)
        return name
    monkeypatch.setattr(tts, "speak", fake_tts)

    post(mock.inbound(GUPTA, audio_id=mid))
    p = heard["path"]
    assert p.parent == config.AUDIO_DIR and p.suffix == ".ogg"
    assert p.read_bytes()[:4] == b"OggS"
    m = db.one("SELECT * FROM message WHERE sender='gupta' AND direction='in'")
    assert m["kind"] == "audio" and "Maggi" in m["text"] and m["stt_ms"] == 900
    assert current("gupta")["state"] in ("clarifying", "awaiting_confirm")
    sent = to(GUPTA)
    assert sent[0]["type"] == "audio"
    up = mock.STATE["media"][sent[0]["audio"]["id"]]
    assert up["uploaded"] and up["mime"] == "audio/ogg" and up["bytes"][:4] == b"OggS"
    assert sent[1]["type"] == "interactive"          # the screen copy with buttons


def test_unknown_number_gets_polite_reply_and_is_recorded():
    post(mock.inbound(STRANGER, text="Maggi chahiye", name="Naya Dukaan"))
    r = last_to(STRANGER)
    assert r["type"] == "text" and "registered nahi" in r["text"]["body"]
    row = db.one("SELECT * FROM wa_unknown WHERE phone = ?", STRANGER)
    assert row and row["name"] == "Naya Dukaan" and row["count"] == 1
    assert db.one("SELECT COUNT(*) AS n FROM orders WHERE ref NOT LIKE 'OC-SEED%'")["n"] == 0


def test_placeholder_numbers_never_reach_meta():
    asyncio.run(whatsapp.relay("order", "sharma", Reply("Namaste")))
    assert not mock.sent()


# ---------- owner line ----------

def test_owner_bill_photo_runs_ocr_and_replies():
    png = (config.SAMPLES / "bills" / "bill1_nestle.png").read_bytes()
    mid = mock.add_media(png, "image/png")
    post(mock.inbound(OWNER, image_id=mid, caption="aaj ka maal"))
    p = db.one("SELECT * FROM purchase ORDER BY id DESC LIMIT 1")
    assert p and p["source"] == "photo" and p["created_by"] == OWNER
    assert (config.UPLOAD_DIR / p["image"]).exists()
    m = db.one("SELECT * FROM message WHERE line='owner' AND sender=? AND direction='in'", OWNER)
    assert m["kind"] == "image" and m["text"] == "aaj ka maal"
    r = last_to(OWNER)
    assert r["type"] in ("interactive", "text")


def test_owner_text_question_answers_over_whatsapp():
    post(mock.inbound(OWNER, text="Maggi kitni bachi hai"))
    r = last_to(OWNER)
    body = r.get("text", {}).get("body") or r["interactive"]["body"]["text"]
    assert "maggi" in body.lower()


def test_more_than_three_options_becomes_a_list():
    post(mock.inbound(OWNER, text="namaste"))            # owner is now a contact
    btns = [{"id": f"popt:7:{k}", "label": lab} for k, lab in enumerate(
        ["Maggi Masala single 15 wala", "Maggi 4 wala pack", "Maggi 12 wala family pack"])]
    btns.append({"id": "popt:7:none", "label": "Ye hamara item nahi"})
    asyncio.run(whatsapp.relay("owner", OWNER, Reply("Kaunsa item hai?", buttons=btns)))
    r = last_to(OWNER)
    assert r["interactive"]["type"] == "list"
    rows = ids_of(r)
    assert [i for i, _ in rows] == [b["id"] for b in btns]
    assert all(len(t) <= 24 for _, t in rows)
    # tapping a row comes back as the same id the web button sends
    post(mock.inbound(OWNER, list_reply=("popt:7:none", "Ye hamara item nahi")))
    m = db.one("SELECT * FROM message WHERE kind='button' AND sender=? ORDER BY id DESC", OWNER)
    assert m["text"] == "Ye hamara item nahi"


def test_outside_24h_window_is_logged_and_kept_on_dashboard():
    post(mock.inbound(OWNER, text="namaste"))
    mock.STATE["closed"].add(OWNER.lstrip("+"))
    asyncio.run(whatsapp.relay("owner", OWNER, Reply("Dhyan dein: Maggi kam hai.",
                                                     line="owner", alert=True)))
    ev = db.one("SELECT * FROM event WHERE type='wa_outside_window' ORDER BY id DESC")
    assert ev is not None


# ---------- formatting ----------

def test_button_title_truncation_is_clean():
    assert whatsapp.clip("Maggi Masala 12 wala family pack", 20) == "Maggi Masala 12 wala"
    assert whatsapp.clip("Haan, sahi hai", 20) == "Haan, sahi hai"
    assert whatsapp.clip("Supercalifragilisticexpialidocious", 20) == "Supercalifragilistic"
    assert whatsapp.clip("Parle-G 5 wala, purana pack", 20) == "Parle-G 5 wala"
    body = whatsapp.build(GUPTA, "Kaunsa?", [
        {"id": "opt:1:0", "label": "Maggi Masala 12 wala family pack"},
        {"id": "opt:1:1", "label": "Maggi Masala 12 wala single"},
        {"id": "opt:1:2", "label": "Baad mein"}])
    titles = [b["reply"]["title"] for b in body["interactive"]["action"]["buttons"]]
    assert all(len(t) <= 20 for t in titles) and len(set(titles)) == 3
    assert mock.validate(body) == ""


def test_phone_mapping_from_env(monkeypatch):
    assert phones.norm("91 98000-00101") == GUPTA
    assert phones.norm("9800000101") == GUPTA
    assert db.one("SELECT phone FROM party WHERE id='gupta'")["phone"] == GUPTA
    assert db.one("SELECT role FROM staff WHERE phone=?", OWNER)["role"] == "owner"
    monkeypatch.delenv("OC_WA_PARTY_PHONES")
    db.init()
    assert db.one("SELECT phone FROM party WHERE id='gupta'")["phone"] == "+910000000101"


def test_billed_order_sends_the_bill_pdf_as_a_document():
    post(mock.inbound(GUPTA, text="Maggi teen packet"))
    post(mock.inbound(GUPTA, button=ids_of(last_to(GUPTA))[0]))
    o = current("gupta")
    post(mock.inbound(GUPTA, button=(f"yes:{o['id']}", "Haan, sahi hai")))
    docs = [s for s in to(GUPTA) if s["type"] == "document"]
    assert len(docs) == 1
    d = docs[0]["document"]
    assert d["filename"] == f"Bill-{current('gupta')['bill_no']}.pdf"
    assert "Aapka bill" in d["caption"]
    assert mock.STATE["media"][d["id"]]["bytes"][:5] == b"%PDF-"
