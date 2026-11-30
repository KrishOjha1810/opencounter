"""Login and first-run setup for the distributor and their staff.

A person logs in with their mobile number and a 4 to 6 digit PIN. PINs are
stored only as a salted scrypt hash. A login makes a 30 day session whose
token sits in an HttpOnly cookie; the database keeps only its sha256.

These tables are never dropped by a demo reset, so a reset does not log
anyone out or forget the shop's details."""
import copy
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime

import httpx
from fastapi import APIRouter, HTTPException, Request, Response

from . import config, db
from .channels.phones import norm
from .seed import data

COOKIE = "oc_session"
SESSION_DAYS = 30
MAX_TRIES = 5
LOCK_SECS = 5 * 60
DEMO_PHONE, DEMO_PIN = "+910000000001", "1234"
DEMO_STAFF_PIN = "5678"

# Tests only: the user a request without a cookie is treated as. Always None
# in a running server.
ASSUME: dict | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS account(
  phone TEXT PRIMARY KEY, name TEXT, role TEXT, pin_hash TEXT, salt TEXT,
  fails INTEGER DEFAULT 0, locked_until REAL DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS session(
  token TEXT PRIMARY KEY, phone TEXT, created_at TEXT, expires_at REAL);
CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY, value TEXT);
"""

GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
PIN_RE = re.compile(r"^[0-9]{4,6}$")
UPI_RE = re.compile(r"^[A-Za-z0-9._-]{2,64}@[A-Za-z0-9.-]{2,32}$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")

# What the demo seed and env gave us, so clearing a setting goes back to it.
_DEFAULTS = {"company": copy.deepcopy(data.COMPANY), "upi": config.UPI_VPA,
             "tally": config.TALLY_URL}

_OVER: set = set()

# Owner-only actions. Staff get a 403 here and do not see the buttons.
OWNER_ONLY = [re.compile(p) for p in (
    r"^/api/payments/[^/]+/confirm$", r"^/api/returns/[^/]+/approve$",
    r"^/api/pos/[^/]+/send$", r"^/api/demo/reset$",
    r"^/api/nudges/run$")]

PUBLIC = ("/api/health", "/api/bootstrap")
PUBLIC_PREFIX = ("/api/auth/", "/api/onboarding")


def demo() -> bool:
    return config.DEMO_MODE


# ---------- pins and sessions ----------

def hash_pin(pin: str, salt: bytes) -> str:
    return hashlib.scrypt(pin.encode(), salt=salt, n=2 ** 14, r=8, p=1,
                          dklen=32).hex()


def set_pin(phone: str, pin: str):
    salt = secrets.token_bytes(16)
    db.run("UPDATE account SET pin_hash = ?, salt = ?, fails = 0, "
           "locked_until = 0 WHERE phone = ?", hash_pin(pin, salt), salt.hex(), phone)


def add_account(phone: str, name: str, role: str, pin: str):
    db.run("INSERT OR REPLACE INTO account(phone, name, role, created_at) "
           "VALUES(?,?,?,?)", phone, name, role, db.now())
    set_pin(phone, pin)


def _tok(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_session(phone: str) -> str:
    token = secrets.token_urlsafe(32)
    db.run("DELETE FROM session WHERE expires_at < ?", time.time())
    db.run("INSERT INTO session VALUES(?,?,?,?)", _tok(token), phone, db.now(),
           time.time() + SESSION_DAYS * 86400)
    return token


def user_for_token(token: str | None) -> dict | None:
    if not token:
        return None
    return db.one("SELECT a.phone, a.name, a.role FROM session s JOIN account a "
                  "ON a.phone = s.phone WHERE s.token = ? AND s.expires_at > ?",
                  _tok(token), time.time())


def user_from_cookies(cookies) -> dict | None:
    u = user_for_token(cookies.get(COOKIE))
    if u is None and ASSUME is not None and not cookies.get(COOKIE):
        return dict(ASSUME)
    return u


def is_public(path: str) -> bool:
    return path in PUBLIC or path.startswith(PUBLIC_PREFIX)


def owner_only(method: str, path: str) -> bool:
    return method == "POST" and any(p.match(path) for p in OWNER_ONLY)


def _https(request: Request) -> bool:
    fwd = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return request.url.scheme == "https" or fwd == "https"


def _set_cookie(request: Request, response: Response, token: str):
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, path="/",
                        httponly=True, samesite="lax", secure=_https(request))


# ---------- settings ----------

def get(key: str, default: str = "") -> str:
    r = db.one("SELECT value FROM setting WHERE key = ?", key)
    return r["value"] if r else default


def put(key: str, value: str):
    db.run("INSERT OR REPLACE INTO setting VALUES(?, ?)", key, value)


def apply_settings():
    """Push saved shop details over the demo defaults, in place, so every
    module that reads data.COMPANY or config picks them up."""
    company = copy.deepcopy(_DEFAULTS["company"])
    company.pop("gstin", None)
    name = get("company_name")
    if name:
        company["name"] = name
        company["tally_company"] = get("tally_company") or name
    if get("company_state"):
        company["state"] = get("company_state")
    if get("gstin"):
        company["gstin"] = get("gstin")
    data.COMPANY.clear()
    data.COMPANY.update(company)
    # config values are only touched when a setting exists (or existed), so
    # env vars and test overrides keep working on a shop that never set them
    upi = get("upi_vpa")
    if upi:
        config.UPI_VPA = upi
        _OVER.add("upi")
    elif "upi" in _OVER:
        config.UPI_VPA = _DEFAULTS["upi"]
        _OVER.discard("upi")
    host, port = get("tally_host"), get("tally_port")
    if host and port:
        config.TALLY_URL = f"http://{host}:{port}"
        _OVER.add("tally")
    elif "tally" in _OVER:
        config.TALLY_URL = _DEFAULTS["tally"]
        _OVER.discard("tally")


def needs_onboarding() -> bool:
    return db.one("SELECT 1 AS x FROM account WHERE role = 'owner' LIMIT 1") is None


def sync_staff(c):
    """Outside demo mode the accounts are the staff list: the owner line and
    alerts go to the people who were set up, not to the sample names.
    In demo mode the sample staff stay as they are (their numbers may be
    remapped by OC_WA_OWNER_PHONES); anyone added later joins them."""
    rows = c.execute("SELECT phone, name, role FROM account").fetchall()
    if not rows:
        return
    if demo():
        seeded = {s[0] for s in data.STAFF}
        for r in rows:
            if r[0] not in seeded:
                c.execute("INSERT OR REPLACE INTO staff VALUES(?,?,?)", tuple(r))
        return
    phones = [r[0] for r in rows]
    c.execute(f"DELETE FROM staff WHERE phone NOT IN ({','.join('?' * len(phones))})",
              phones)
    for r in rows:
        c.execute("INSERT OR REPLACE INTO staff VALUES(?,?,?)", tuple(r))


def ensure(c):
    """Called by db.init. Makes the tables, and in demo mode a ready shop."""
    c.executescript(SCHEMA)
    if demo() and needs_onboarding():
        for phone, name, role in data.STAFF:
            pin = DEMO_PIN if role == "owner" else DEMO_STAFF_PIN
            add_account(phone, name, role, pin)
        put("onboarded", "1")
    sync_staff(c)
    apply_settings()


# ---------- routes ----------

router = APIRouter()


def current(request: Request) -> dict | None:
    return getattr(request.state, "user", None) or user_from_cookies(request.cookies)


def _public_user(u: dict | None) -> dict | None:
    if not u:
        return None
    line = u["phone"]
    if not db.one("SELECT 1 AS x FROM staff WHERE phone = ?", line):
        # the owner line may run on a remapped number (OC_WA_OWNER_PHONES)
        r = db.one("SELECT phone FROM staff WHERE role = ? LIMIT 1", u["role"])
        line = r["phone"] if r else line
    return {"phone": u["phone"], "name": u["name"], "role": u["role"],
            "short": re.sub(r"\s*\(.*\)", "", u["name"] or ""), "line_phone": line}


def auth_state(request: Request) -> dict:
    out = {"user": _public_user(current(request)), "demo": demo(),
           "needs_onboarding": needs_onboarding(),
           "company": data.COMPANY.get("name", "")}
    if demo():
        out["demo_login"] = {"phone": DEMO_PHONE, "pin": DEMO_PIN, "name": "Ramesh"}
    return out


@router.get("/api/auth/me")
async def me(request: Request):
    return auth_state(request)


@router.post("/api/auth/login")
async def login(request: Request, response: Response, body: dict):
    phone = norm(str(body.get("phone") or ""))
    pin = str(body.get("pin") or "")
    acct = db.one("SELECT * FROM account WHERE phone = ?", phone) if phone else None
    if not acct or not acct["pin_hash"]:
        hash_pin(pin, b"\0" * 16)      # same work either way, so timing does not tell
        raise HTTPException(401, "Number ya PIN galat hai")
    now = time.time()
    if acct["locked_until"] and acct["locked_until"] > now:
        mins = max(1, round((acct["locked_until"] - now) / 60))
        raise HTTPException(429, f"Bahut baar galat PIN. {mins} minute baad try kariye.")
    good = hmac.compare_digest(hash_pin(pin, bytes.fromhex(acct["salt"])),
                               acct["pin_hash"])
    if not good:
        fails = (acct["fails"] or 0) + 1
        if fails >= MAX_TRIES:
            db.run("UPDATE account SET fails = 0, locked_until = ? WHERE phone = ?",
                   now + LOCK_SECS, phone)
            raise HTTPException(429, "Bahut baar galat PIN. 5 minute baad try kariye.")
        db.run("UPDATE account SET fails = ? WHERE phone = ?", fails, phone)
        raise HTTPException(401, f"Number ya PIN galat hai. {MAX_TRIES - fails} "
                                 "baar aur try kar sakte hain.")
    db.run("UPDATE account SET fails = 0, locked_until = 0 WHERE phone = ?", phone)
    _set_cookie(request, response, new_session(phone))
    return {"ok": True, "user": _public_user(acct)}


@router.post("/api/auth/demo")
async def demo_login(request: Request, response: Response):
    if not demo():
        raise HTTPException(404, "Demo band hai")
    acct = db.one("SELECT * FROM account WHERE phone = ?", DEMO_PHONE)
    if not acct:
        raise HTTPException(409, "Demo malik ka account nahi mila")
    _set_cookie(request, response, new_session(DEMO_PHONE))
    return {"ok": True, "user": _public_user(acct)}


@router.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        db.run("DELETE FROM session WHERE token = ?", _tok(token))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


def _may_setup(request: Request) -> dict | None:
    """First run is open to anyone (there is nobody to log in as yet);
    after that only the owner can change the setup."""
    u = current(request)
    if needs_onboarding():
        return u
    if not u:
        raise HTTPException(401, "Login kariye")
    if u["role"] != "owner":
        raise HTTPException(403, "Yeh sirf malik kar sakte hain")
    return u


@router.get("/api/onboarding")
async def onboarding_get(request: Request):
    first = needs_onboarding()
    _may_setup(request)
    host, port = get("tally_host"), get("tally_port")
    if not host:
        m = re.match(r"^https?://([^:/]+)(?::(\d+))?", config.TALLY_URL)
        host, port = (m.group(1), m.group(2) or "9000") if m else ("localhost", "9000")
    return {"first_run": first, "demo": demo(),
            "shop": {"name": data.COMPANY.get("name", ""),
                     "gstin": data.COMPANY.get("gstin", ""),
                     "state": data.COMPANY.get("state", ""),
                     "upi": get("upi_vpa")},
            "tally": {"host": host, "port": int(port) if str(port).isdigit() else 9000},
            "staff": db.q("SELECT phone, name, role FROM account ORDER BY role, name"),
            "parties": db.q("SELECT id, display, phone, credit_limit FROM party "
                            "ORDER BY display")}


def _clean_phone(raw, what: str) -> str:
    p = norm(str(raw or ""))
    if not re.fullmatch(r"\+\d{11,15}", p):
        raise HTTPException(400, f"{what}: mobile number theek nahi (10 digit likhiye)")
    return p


def _clean_pin(pin, pin2, what: str) -> str:
    pin, pin2 = str(pin or ""), str(pin2 if pin2 is not None else pin or "")
    if not PIN_RE.match(pin):
        raise HTTPException(400, f"{what}: PIN 4 se 6 number ka hona chahiye")
    if pin != pin2:
        raise HTTPException(400, f"{what}: dono PIN ek jaise nahi hain")
    return pin


def _party_id(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "party"
    pid, n = base, 2
    while db.one("SELECT 1 AS x FROM party WHERE id = ?", pid):
        pid, n = f"{base}-{n}", n + 1
    return pid


@router.post("/api/onboarding")
async def onboarding_save(request: Request, response: Response, body: dict):
    first = needs_onboarding()
    u = _may_setup(request)
    shop = body.get("shop") or {}
    name = str(shop.get("name") or "").strip()
    if not name:
        raise HTTPException(400, "Dukaan ka naam likhiye")
    gstin = str(shop.get("gstin") or "").strip().upper()
    if gstin and not GSTIN_RE.match(gstin):
        raise HTTPException(400, "GSTIN 15 akshar ka hota hai, jaise 27ABCDE1234F1Z5")
    upi = str(shop.get("upi") or "").strip()
    if upi and not UPI_RE.match(upi):
        raise HTTPException(400, "UPI ID theek nahi, jaise naam@okbank")
    state = str(shop.get("state") or "").strip()[:40]

    owner = body.get("owner") or {}
    if first:
        o_phone = _clean_phone(owner.get("phone"), "Malik")
        o_name = str(owner.get("name") or "").strip()
        if not o_name:
            raise HTTPException(400, "Malik ka naam likhiye")
        o_pin = _clean_pin(owner.get("pin"), owner.get("pin2"), "Malik")

    staff = []
    for s in body.get("staff") or []:
        if not (s.get("name") or s.get("phone")):
            continue
        sn = str(s.get("name") or "").strip()
        if not sn:
            raise HTTPException(400, "Staff ka naam likhiye")
        staff.append((_clean_phone(s.get("phone"), sn), sn,
                      _clean_pin(s.get("pin"), s.get("pin2"), sn)))

    parties = []
    for p in body.get("parties") or []:
        if not (p.get("name") or p.get("phone")):
            continue
        pn = str(p.get("name") or "").strip()
        if not pn:
            raise HTTPException(400, "Dukaan (party) ka naam likhiye")
        pp = _clean_phone(p.get("phone"), pn)
        try:
            limit = float(p.get("credit_limit") or 0)
        except (TypeError, ValueError):
            raise HTTPException(400, f"{pn}: udhaar limit number mein likhiye")
        if limit < 0:
            raise HTTPException(400, f"{pn}: udhaar limit minus nahi ho sakti")
        if db.one("SELECT 1 AS x FROM party WHERE phone = ?", pp):
            raise HTTPException(409, f"{pn}: yeh number pehle se kisi party ka hai")
        parties.append((pn, pp, limit))

    tally = body.get("tally")
    if tally:
        host = str(tally.get("host") or "").strip()
        port = str(tally.get("port") or "9000").strip()
        if not HOST_RE.match(host) or not port.isdigit() or not 0 < int(port) < 65536:
            raise HTTPException(400, "Tally ka host ya port theek nahi")

    # all checked, now write
    put("company_name", name)
    put("tally_company", name)
    put("company_state", state)
    put("gstin", gstin)
    put("upi_vpa", upi)
    if tally:
        put("tally_host", host)
        put("tally_port", port)
    if first:
        add_account(o_phone, o_name, "owner", o_pin)
    elif owner.get("pin"):
        set_pin(u["phone"], _clean_pin(owner.get("pin"), owner.get("pin2"), "Malik"))
    if not first and str(owner.get("name") or "").strip():
        db.run("UPDATE account SET name = ? WHERE phone = ?",
               str(owner["name"]).strip(), u["phone"])
    for phone, sn, pin in staff:
        if phone == (o_phone if first else u["phone"]):
            continue        # the owner cannot be turned into staff here
        add_account(phone, sn, "staff", pin)
    for pn, pp, limit in parties:
        db.run("INSERT INTO party VALUES(?,?,?,?,?,?,?)", _party_id(pn), pn, pn,
               pn, pp, limit, 0)
    put("onboarded", "1")
    put("demo_parties", "1" if body.get("demo_parties", True) else "0")
    sync_staff(db.conn())
    apply_settings()
    if first:
        _set_cookie(request, response, new_session(o_phone))
    db.event("onboarding", {"first": first, "staff": len(staff), "parties": len(parties)})
    return {"ok": True, "first_run": first}


@router.post("/api/onboarding/tally-test")
async def tally_test(request: Request, body: dict):
    _may_setup(request)
    host = str(body.get("host") or "").strip()
    port = str(body.get("port") or "9000").strip()
    if not HOST_RE.match(host) or not port.isdigit() or not 0 < int(port) < 65536:
        raise HTTPException(400, "Host ya port theek nahi")
    url = f"http://{host}:{port}"
    t0 = datetime.now()
    try:
        async with httpx.AsyncClient(timeout=3) as c:
            r = await c.get(url + "/")
        ms = int((datetime.now() - t0).total_seconds() * 1000)
        text = r.text[:300]
        if "Tally" in text or "RESPONSE" in text:
            return {"ok": True, "message": f"Tally mil gaya ({ms} ms)"}
        r2 = None
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r2 = await c.get(url + "/health")
        except httpx.HTTPError:
            pass
        if r2 is not None and r2.status_code == 200:
            return {"ok": True, "message": f"Mock Tally mil gaya ({ms} ms)"}
        return {"ok": False, "message": f"{url} par kuch chal raha hai, par Tally jaisa "
                                        "jawab nahi aaya"}
    except httpx.HTTPError:
        return {"ok": False, "message": f"{url} se jud nahi paaye. Tally khula hai? "
                                        "F1 Help, Settings, Connectivity mein port dekhiye."}
