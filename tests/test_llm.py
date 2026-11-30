"""The optional LLM layer, with the HTTP call mocked (no network here)."""
import asyncio
import json

import httpx
import pytest

from app import catalog, config, db
from app.nlu import llm
from app.orders import owner, service
from app.tally import client


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    db.init(reset=True)
    catalog.reset()
    owner.PENDING.clear()
    asyncio.run(client.reset())
    monkeypatch.setattr(config, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(config, "LLM_MODEL", "gemini-2.5-flash")
    monkeypatch.setattr(config, "GEMINI_KEY", "test-key")
    yield
    llm.TRANSPORT = None


def gemini(answer, status=200, seen=None):
    def handler(req: httpx.Request):
        if seen is not None:
            seen.append(req)
        if status != 200:
            return httpx.Response(status, json={"error": {"code": status}})
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return httpx.Response(200, json={"candidates": [
            {"content": {"parts": [{"text": text}], "role": "model"}}]})
    llm.TRANSPORT = httpx.MockTransport(handler)


def say(text, pid="gupta"):
    return asyncio.run(service.on_message(pid, text, None))


def test_general_question_gets_the_llm_answer_and_key_stays_out_of_url():
    seen = []
    gemini({"text": "Haan ji, kal dukaan khuli hai.", "hi": "हाँ जी, कल दुकान खुली है।",
            "order_text": ""}, seen=seen)
    r = say("kal dukaan khuli hai?")
    assert r[0].text == "Haan ji, kal dukaan khuli hai."
    assert r[0].hi == "हाँ जी, कल दुकान खुली है।"
    assert not r[0].buttons
    req = seen[0]
    assert "test-key" not in str(req.url)
    assert req.headers["x-goog-api-key"] == "test-key"
    assert str(req.url).endswith("/models/gemini-2.5-flash:generateContent")
    body = json.loads(req.content)
    assert body["contents"][0]["parts"][0]["text"] == "kal dukaan khuli hai?"
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    sysmsg = body["systemInstruction"]["parts"][0]["text"]
    assert "Gupta" in sysmsg and "Maggi 12 wala family pack" in sysmsg
    assert "+91" not in sysmsg            # no phone numbers go out


def test_order_text_goes_through_the_normal_readback_flow():
    gemini({"text": "", "hi": "", "order_text": "Maggi 12 wala 3 packet"})
    r = say("kal dukaan khuli hai?")        # odd words the rules cannot read
    o = db.one("SELECT * FROM orders WHERE party_id = 'gupta' AND state = "
               "'awaiting_confirm' ORDER BY id DESC LIMIT 1")
    assert o, [x.text for x in r]
    assert "Maggi 12 wala family pack" in r[0].text
    assert any(b["id"].startswith("yes:") for b in r[0].buttons)
    # nothing billed until the shop says haan
    assert not db.one("SELECT * FROM orders WHERE party_id = 'gupta' AND "
                      "state = 'billed' AND ref NOT LIKE 'OC-SEED%'")


@pytest.mark.parametrize("status", [429, 500, 403])
def test_errors_fall_back_silently(status):
    gemini({}, status=status)
    r = say("kal dukaan khuli hai?")
    assert "hamare paas nahi milta" in r[0].text


def test_junk_json_falls_back():
    gemini("not json at all")
    r = say("rate badha kya?")
    assert "hamare paas nahi milta" in r[0].text


def test_timeout_falls_back():
    def boom(req):
        raise httpx.ReadTimeout("slow")
    llm.TRANSPORT = httpx.MockTransport(boom)
    r = say("kal dukaan khuli hai?")
    assert "hamare paas nahi milta" in r[0].text


def test_reply_that_claims_a_bill_is_dropped():
    gemini({"text": "Bill ban gaya ji, order pakka.", "hi": "बिल बन गया।",
            "order_text": ""})
    r = say("kal dukaan khuli hai?")
    assert "Bill ban gaya" not in r[0].text
    assert "hamare paas nahi milta" in r[0].text


def test_no_key_means_no_call(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_KEY", "")
    seen = []
    gemini({"text": "x", "hi": "x"}, seen=seen)
    r = say("kal dukaan khuli hai?")
    assert not seen
    assert "hamare paas nahi milta" in r[0].text


def test_small_talk_greeting_uses_llm_but_plain_namaste_does_not():
    seen = []
    gemini({"text": "Main badhiya, aap boliye kya bhejna hai?",
            "hi": "मैं बढ़िया, आप बोलिए क्या भेजना है?"}, seen=seen)
    r = say("kaise ho bhaiya")
    assert r[0].text.startswith("Main badhiya")
    r = say("namaste")
    assert r[0].text.startswith("Namaste")
    assert len(seen) == 1


def test_side_question_during_readback_keeps_the_order_waiting():
    say("Maggi 12 wala 3 packet")
    gemini({"text": "Kal subah aa jayega, malik se pakka karke batate hain.",
            "hi": "कल सुबह आ जाएगा।"})
    r = say("kal tak aa jayega kya bhai dekhna")
    o = db.one("SELECT state FROM orders WHERE party_id = 'gupta' ORDER BY id "
               "DESC LIMIT 1")
    assert o["state"] == "awaiting_confirm"
    assert r[-1].text.startswith("Order abhi pakka nahi hua")
    assert any(b["id"].startswith("yes:") for b in r[-1].buttons)


def test_openai_compatible_provider(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://local:11434/v1")
    monkeypatch.setattr(config, "LLM_KEY", "k2")
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
            {"text": "Ji bhaiya.", "hi": "जी भैया।", "order_text": ""})}}]})
    llm.TRANSPORT = httpx.MockTransport(handler)
    r = say("kal dukaan khuli hai?")
    assert r[0].text == "Ji bhaiya."
    assert str(seen[0].url) == "http://local:11434/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer k2"


def test_dashes_from_the_model_are_cleaned():
    out = llm._parse(json.dumps({"text": "Haan ji \u2014 khula hai", "hi": "हाँ"}))
    assert "\u2014" not in out["text"]
