"""What each person was asked last, so a bare "haan" answers THAT question
(not some older one). In memory: a restart forgets open questions, which is
safe because nothing is billed or stocked without a fresh yes."""
ASKED: dict = {}     # phone -> {"kind": "purchase"|"purchase_q"|"count"|"bill", ...}


def ask(phone: str | None, kind: str, **kw):
    if phone:
        ASKED[phone] = {"kind": kind, **kw}


def last(phone: str) -> dict:
    return ASKED.get(phone) or {}


def done(phone: str):
    ASKED.pop(phone, None)
