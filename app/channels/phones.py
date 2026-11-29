"""Phone numbers for the WhatsApp channel.

The seed gives every party and staff member a placeholder number. For a live
demo, real numbers are mapped in from the environment:

  OC_WA_PARTY_PHONES=gupta=+9198xxxxxxxx,sharma=+9199xxxxxxxx
  OC_WA_OWNER_PHONES=+9197xxxxxxxx,+9196xxxxxxxx     (owner first, then staff)
  OC_WA_OWNER_PHONES=owner=+9197xxxxxxxx,staff=+9196xxxxxxxx   (same, by role)

Extra owner-line numbers beyond the seeded staff become extra staff rows."""
import os
import re

from ..seed import data


def norm(phone: str | None) -> str:
    """E.164 with a leading plus: '91 98765-43210' and '919876543210' both
    become '+919876543210'. A bare 10 digit number is taken as Indian."""
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return ""
    if len(digits) == 10:
        digits = "91" + digits
    return "+" + digits


def _pairs(raw: str) -> list:
    out = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        key, sep, val = part.partition("=")
        if not sep:
            key, val = "", key
        p = norm(val)
        if p:
            out.append((key.strip().lower(), p))
    return out


def party_overrides() -> dict:
    """{party_id: phone} from OC_WA_PARTY_PHONES. A phone given to two
    parties stays with the first (the column is unique)."""
    out, used = {}, set()
    for k, p in _pairs(os.environ.get("OC_WA_PARTY_PHONES", "")):
        if k and p not in used:
            out[k] = p
            used.add(p)
    return out


def owner_overrides() -> list:
    """[(role_or_name_key, phone)] from OC_WA_OWNER_PHONES, in order."""
    return _pairs(os.environ.get("OC_WA_OWNER_PHONES", ""))


def mapped() -> set:
    """Every real number the environment maps in."""
    return set(party_overrides().values()) | {p for _, p in owner_overrides()}


def apply(conn) -> None:
    """Write the environment's numbers over the seed placeholders. Safe to run
    on every start: a row whose number is no longer mapped goes back to its
    placeholder."""
    want = {p[0]: p[4] for p in data.PARTIES}
    overrides = {k: v for k, v in party_overrides().items() if k in want}
    for pid, phone in overrides.items():
        want[pid] = phone
    for pid in want:            # a placeholder never collides with a real number
        if pid not in overrides and want[pid] in overrides.values():
            want[pid] = None
    # Clear first so the UNIQUE phone column never collides mid-update.
    for pid in want:
        conn.execute("UPDATE party SET phone = NULL WHERE id = ?", (pid,))
    for pid, phone in want.items():
        conn.execute("UPDATE party SET phone = ? WHERE id = ?", (phone, pid))

    rows = [tuple(s) for s in data.STAFF]          # (phone, name, role)
    target = [r[0] for r in rows]
    free = list(range(len(rows)))
    extra = []
    for key, phone in owner_overrides():
        idx = None
        if key:
            idx = next((i for i in free if rows[i][2] == key
                        or rows[i][1].lower().startswith(key)), None)
        elif free:
            idx = free[0]
        if idx is None:
            extra.append(phone)
            continue
        free.remove(idx)
        target[idx] = phone
    for _, name, _ in rows:
        conn.execute("DELETE FROM staff WHERE name = ?", (name,))
    for (_, name, role), phone in zip(rows, target):
        conn.execute("DELETE FROM staff WHERE phone = ?", (phone,))
        conn.execute("INSERT INTO staff VALUES(?,?,?)", (phone, name, role))
    for n, phone in enumerate(extra, start=1):
        conn.execute("INSERT OR REPLACE INTO staff VALUES(?,?,?)",
                     (phone, f"Staff {n} (WhatsApp)", "staff"))
