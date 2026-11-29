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


def notify(phone: str | None, kind: str | None = None, **kw) -> bool:
    """A notification the person did not ask for (a payment claim, a return
    request, a held order). If another question of his is still open, a
    bare "haan" could now mean either one: both need their buttons, so the
    open question is forgotten and this one does not take a bare yes.
    Otherwise this becomes the last question (when kind is given).
    Returns True when a bare yes now answers this notification."""
    if not phone:
        return False
    if ASKED.get(phone):
        ASKED.pop(phone, None)
        return False
    if kind:
        ask(phone, kind, **kw)
        return True
    return False
