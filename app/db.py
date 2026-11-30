"""SQLite schema and seed loader."""
import json
import random
import sqlite3
import threading
from datetime import datetime, timedelta

from . import config
from .seed import data

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS item(
  id TEXT PRIMARY KEY, tally_name TEXT UNIQUE, family TEXT, spoken TEXT,
  mrp REAL, mrp_batch TEXT, hsn TEXT, gst_rate REAL, rate REAL,
  base_unit TEXT, units TEXT, aliases TEXT,
  lead_days INTEGER DEFAULT 2, safety_days INTEGER DEFAULT 2);
CREATE TABLE IF NOT EXISTS party(
  id TEXT PRIMARY KEY, tally_name TEXT, display TEXT, spoken TEXT,
  phone TEXT UNIQUE, credit_limit REAL, outstanding REAL);
CREATE TABLE IF NOT EXISTS supplier(
  id TEXT PRIMARY KEY, tally_name TEXT, display TEXT, gstin TEXT);
CREATE TABLE IF NOT EXISTS staff(phone TEXT PRIMARY KEY, name TEXT, role TEXT);
CREATE TABLE IF NOT EXISTS alias(
  id INTEGER PRIMARY KEY, scope TEXT, party_id TEXT, phrase TEXT,
  item_id TEXT, source TEXT, uses INTEGER DEFAULT 0,
  UNIQUE(scope, party_id, phrase));
CREATE TABLE IF NOT EXISTS supplier_alias(
  supplier_id TEXT, raw_norm TEXT, item_id TEXT, unit_word TEXT,
  base_qty REAL, hits INTEGER DEFAULT 0, last_used TEXT,
  PRIMARY KEY(supplier_id, raw_norm));
CREATE TABLE IF NOT EXISTS message(
  id INTEGER PRIMARY KEY, line TEXT, sender TEXT, party_id TEXT,
  direction TEXT, kind TEXT, text TEXT, audio TEXT, image TEXT,
  order_id INTEGER, purchase_id INTEGER, buttons TEXT, stt_ms INTEGER,
  created_at TEXT);
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY, ref TEXT UNIQUE, party_id TEXT, state TEXT,
  total REAL DEFAULT 0, created_at TEXT, confirmed_at TEXT, billed_at TEXT,
  bill_no INTEGER, clarify_turns INTEGER DEFAULT 0, transcript TEXT,
  audio TEXT, attention TEXT, tally_status TEXT, tally_voucher TEXT,
  tally_error TEXT, pending_line INTEGER, misses INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS order_line(
  id INTEGER PRIMARY KEY, order_id INTEGER, pos INTEGER, phrase TEXT,
  family TEXT, item_id TEXT, qty REAL, unit TEXT, base_qty REAL,
  rate REAL, amount REAL, gst_rate REAL, confidence TEXT,
  candidates TEXT, options TEXT, note TEXT, status TEXT DEFAULT 'ok');
CREATE TABLE IF NOT EXISTS stock_move(
  id INTEGER PRIMARY KEY, item_id TEXT, qty_base REAL, kind TEXT,
  ref_type TEXT, ref_id INTEGER, actor TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS reservation(
  id INTEGER PRIMARY KEY, order_id INTEGER, item_id TEXT, qty_base REAL,
  status TEXT);
CREATE TABLE IF NOT EXISTS purchase(
  id INTEGER PRIMARY KEY, ref TEXT UNIQUE, supplier_id TEXT,
  supplier_invoice_no TEXT, invoice_date TEXT, source TEXT, image TEXT,
  state TEXT, total REAL DEFAULT 0, printed_total REAL, created_by TEXT,
  created_at TEXT, confirmed_at TEXT, tally_status TEXT, tally_voucher TEXT,
  tally_error TEXT, ocr_ms INTEGER, pending_line INTEGER);
CREATE TABLE IF NOT EXISTS purchase_line(
  id INTEGER PRIMARY KEY, purchase_id INTEGER, pos INTEGER, raw_text TEXT,
  item_id TEXT, qty REAL, unit TEXT, base_qty REAL, rate REAL,
  gst_rate REAL, amount REAL, confidence TEXT, candidates TEXT, note TEXT,
  options TEXT, unit_raw TEXT);
CREATE TABLE IF NOT EXISTS alert(
  id INTEGER PRIMARY KEY, kind TEXT, item_id TEXT, day TEXT, text TEXT,
  created_at TEXT, UNIQUE(kind, item_id, day));
CREATE TABLE IF NOT EXISTS tally_outbox(
  id INTEGER PRIMARY KEY, kind TEXT, ref_id INTEGER, remote_id TEXT UNIQUE,
  xml TEXT, attempts INTEGER DEFAULT 0, status TEXT, last_error TEXT,
  response TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS event(
  id INTEGER PRIMARY KEY, order_id INTEGER, purchase_id INTEGER,
  type TEXT, payload TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS counter(name TEXT PRIMARY KEY, value INTEGER);
CREATE INDEX IF NOT EXISTS ix_orders_party ON orders(party_id, state);
CREATE INDEX IF NOT EXISTS ix_orders_state ON orders(state);
CREATE INDEX IF NOT EXISTS ix_order_line_order ON order_line(order_id);
CREATE INDEX IF NOT EXISTS ix_order_line_item ON order_line(item_id);
CREATE INDEX IF NOT EXISTS ix_stock_move_item ON stock_move(item_id, kind);
CREATE INDEX IF NOT EXISTS ix_reservation_item ON reservation(item_id, status);
CREATE INDEX IF NOT EXISTS ix_reservation_order ON reservation(order_id);
CREATE INDEX IF NOT EXISTS ix_purchase_line_purchase ON purchase_line(purchase_id);
CREATE INDEX IF NOT EXISTS ix_message_chat ON message(line, sender);
CREATE INDEX IF NOT EXISTS ix_tally_outbox_status ON tally_outbox(status);
"""

# Udhaar and payments (app/orders/udhaar.py). A payment row is a CLAIM until
# the owner says yes; only state 'confirmed' ever changed party.outstanding.
UDHAAR_SCHEMA = """
CREATE TABLE IF NOT EXISTS payment(
  id INTEGER PRIMARY KEY, party_id TEXT, amount REAL, claimed_amount REAL,
  mode TEXT, source TEXT, state TEXT, text TEXT, audio TEXT, flags TEXT,
  created_by TEXT, created_at TEXT, decided_by TEXT, decided_at TEXT,
  receipt_no INTEGER, outstanding_after REAL, tally_status TEXT,
  tally_voucher TEXT, tally_error TEXT);
CREATE TABLE IF NOT EXISTS udhaar_reminder(
  id INTEGER PRIMARY KEY, batch TEXT, party_id TEXT, amount REAL, day TEXT,
  state TEXT, created_by TEXT, created_at TEXT, UNIQUE(party_id, day, state));
CREATE INDEX IF NOT EXISTS ix_payment_party ON payment(party_id, state);
"""
UDHAAR_TABLES = ("payment", "udhaar_reminder")

# Retailer smarts (app/orders/habits.py, vocab.py, schemes.py): their own
# tables, so the core order tables stay as they were.
SCHEMA_SMARTS = """
CREATE TABLE IF NOT EXISTS scheme(
  id INTEGER PRIMARY KEY, item_id TEXT, buy_qty REAL, buy_unit TEXT,
  free_item_id TEXT, free_qty REAL, free_unit TEXT, label TEXT,
  active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS scheme_line(
  id INTEGER PRIMARY KEY, order_id INTEGER, scheme_id INTEGER,
  line_id INTEGER, free_base REAL, short_base REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS scheme_hint(
  order_id INTEGER, scheme_id INTEGER, PRIMARY KEY(order_id, scheme_id));
CREATE TABLE IF NOT EXISTS suggestion(
  id INTEGER PRIMARY KEY, order_id INTEGER, party_id TEXT, item_id TEXT,
  qty REAL, unit TEXT, gap_days REAL, since_days INTEGER, state TEXT,
  created_at TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS party_word(
  party_id TEXT, phrase TEXT, item_id TEXT, family TEXT, state TEXT,
  confirms INTEGER DEFAULT 0, alone INTEGER DEFAULT 0, created_at TEXT,
  updated_at TEXT, trusted_at TEXT, PRIMARY KEY(party_id, phrase));
CREATE TABLE IF NOT EXISTS word_seen(
  line_id INTEGER PRIMARY KEY, order_id INTEGER, party_id TEXT, phrase TEXT,
  item_id TEXT, source TEXT, changed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS nudge(
  id INTEGER PRIMARY KEY, party_id TEXT, item_id TEXT, qty REAL, unit TEXT,
  base_qty REAL, gap_days REAL, since_days INTEGER, state TEXT,
  created_at TEXT, decided_at TEXT, order_id INTEGER);
CREATE INDEX IF NOT EXISTS ix_scheme_line_order ON scheme_line(order_id);
CREATE INDEX IF NOT EXISTS ix_suggestion_order ON suggestion(order_id);
CREATE INDEX IF NOT EXISTS ix_word_seen_order ON word_seen(order_id);
"""
SMARTS_TABLES = ["scheme", "scheme_line", "scheme_hint", "suggestion",
                 "party_word", "word_seen", "nudge"]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def conn() -> sqlite3.Connection:
    c = getattr(_local, "c", None)
    if c is None:
        c = sqlite3.connect(config.DB_PATH, check_same_thread=False,
                            isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.c = c
    return c


def q(sql: str, *args) -> list:
    return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql: str, *args):
    r = conn().execute(sql, args).fetchone()
    return dict(r) if r else None


def run(sql: str, *args) -> int:
    cur = conn().execute(sql, args)
    return cur.lastrowid


def next_no(name: str, start: int = 1) -> int:
    c = conn()
    c.execute("INSERT OR IGNORE INTO counter VALUES(?, ?)", (name, start - 1))
    c.execute("UPDATE counter SET value = value + 1 WHERE name = ?", (name,))
    return c.execute("SELECT value FROM counter WHERE name = ?",
                     (name,)).fetchone()[0]


def event(type_: str, payload: dict, order_id=None, purchase_id=None):
    run("INSERT INTO event(order_id, purchase_id, type, payload, at) "
        "VALUES(?,?,?,?,?)", order_id, purchase_id, type_,
        json.dumps(payload, ensure_ascii=False), now())


def item(item_id: str):
    r = one("SELECT * FROM item WHERE id = ?", item_id)
    if r:
        r["units"] = json.loads(r["units"])
        r["aliases"] = json.loads(r["aliases"])
    return r


def items() -> list:
    out = q("SELECT * FROM item ORDER BY family, mrp")
    for r in out:
        r["units"] = json.loads(r["units"])
        r["aliases"] = json.loads(r["aliases"])
    return out


def init(reset: bool = False):
    c = conn()
    if reset:
        for t in ["item", "party", "supplier", "staff", "alias",
                  "supplier_alias", "message", "orders", "order_line",
                  "stock_move", "reservation", "purchase", "purchase_line",
                  "alert", "tally_outbox", "event", "counter",
                  # WhatsApp seen ids, contacts and unknown senders (made
                  # again on first use by channels/whatsapp._ensure)
                  "wa_seen", "wa_contact", "wa_unknown"]:
            c.execute(f"DROP TABLE IF EXISTS {t}")
        for t in UDHAAR_TABLES:
            c.execute(f"DROP TABLE IF EXISTS {t}")
        for t in SMARTS_TABLES:
            c.execute(f"DROP TABLE IF EXISTS {t}")
    c.executescript(SCHEMA)
    c.executescript(UDHAAR_SCHEMA)
    c.executescript(SCHEMA_SMARTS)
    if not one("SELECT 1 AS x FROM item LIMIT 1"):
        seed()
    if not one("SELECT 1 AS x FROM scheme LIMIT 1"):
        seed_schemes()
    from .ops import schema as ops_schema   # owner operations (app/ops)
    ops_schema.ensure(c, reset)
    from .channels import phones      # real WhatsApp numbers from the env
    phones.apply(c)
    from . import auth                # accounts, sessions, shop settings
    auth.ensure(c)


def seed(days: int = 28, rng_seed: int = 7):
    """Masters, opening stock, and 28 days of past sales so that 'last
    pick', 'what sells' and the reorder rule have history to work from."""
    c = conn()
    for (iid, tname, fam, spoken, mrp, batch, hsn, gst, rate, base, units,
         aliases, opening, lead) in data.ITEMS:
        c.execute("INSERT INTO item VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (iid, tname, fam, spoken, mrp, batch, hsn, gst, rate, base,
                   json.dumps(units), json.dumps(aliases), lead, 2))
    for p in data.PARTIES:
        c.execute("INSERT INTO party VALUES(?,?,?,?,?,?,?)", p)
    for s in data.SUPPLIERS:
        c.execute("INSERT INTO supplier VALUES(?,?,?,?)", s)
    for s in data.STAFF:
        c.execute("INSERT INTO staff VALUES(?,?,?)", s)
    rng = random.Random(rng_seed)
    start = datetime.now() - timedelta(days=days)
    by_id = {i[0]: i for i in data.ITEMS}
    # Past sales: every item sells a little; habits make each party's pick
    # in a family the one they bought last.
    for iid, it in by_id.items():
        opening = it[12]
        sold_total = 0
        moves = []
        per_day = max(1, opening // 20) if opening else 0
        for d in range(days):
            if not per_day or rng.random() < 0.35:
                continue
            q_ = rng.randint(max(1, per_day // 2), per_day + per_day // 2)
            moves.append((d, q_))
            sold_total += q_
        # opening = what is on hand now, so the past opening was higher
        c.execute("INSERT INTO stock_move(item_id, qty_base, kind, ref_type, "
                  "ref_id, actor, at) VALUES(?,?,?,?,?,?,?)",
                  (iid, opening + sold_total, "opening", "seed", None, "seed",
                   (start - timedelta(days=1)).isoformat(timespec="seconds")))
        for d, q_ in moves:
            c.execute("INSERT INTO stock_move(item_id, qty_base, kind, "
                      "ref_type, ref_id, actor, at) VALUES(?,?,?,?,?,?,?)",
                      (iid, -q_, "sale", "seed", None, "seed",
                       (start + timedelta(days=d, hours=11)).isoformat(
                           timespec="seconds")))
    # Past orders that carry each party's habit (billed, small).
    for pid, fams in data.HABITS.items():
        for k, (fam, iid) in enumerate(fams.items()):
            it = by_id[iid]
            when = (datetime.now() - timedelta(days=3 + k)).isoformat(
                timespec="seconds")
            no = next_no("order")
            oid = c.execute(
                "INSERT INTO orders(ref, party_id, state, total, created_at, "
                "confirmed_at, billed_at, bill_no, transcript, tally_status) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (f"OC-SEED-{no:04d}", pid, "billed", 0, when, when, when,
                 next_no("bill", 1000), "(past order)", "posted")).lastrowid
            unit = next(iter(it[10]))
            base = it[10][unit]
            c.execute("INSERT INTO order_line(order_id, pos, phrase, family, "
                      "item_id, qty, unit, base_qty, rate, amount, gst_rate, "
                      "confidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (oid, 0, it[3], fam, iid, 1, unit, base, it[8],
                       round(it[8] * base, 2), it[7], "sure"))
    seed_cycles(c)


def seed_schemes():
    """Demo trade schemes (SAMPLE DATA, obviously illustrative)."""
    for row in data.SCHEMES:
        run("INSERT INTO scheme(item_id, buy_qty, buy_unit, free_item_id, "
            "free_qty, free_unit, label) VALUES(?,?,?,?,?,?,?)", *row)


def seed_cycles(c):
    """Regular buys (data.HABIT_CYCLES) as past billed orders, so the habit
    reminder has a real cycle to find: every `gap` days, `times` times,
    the last one `last_ago` days ago."""
    by_id = {i[0]: i for i in data.ITEMS}
    for pid, cycles in data.HABIT_CYCLES.items():
        for iid, gap, times, last_ago, qty, unit in cycles:
            it = by_id[iid]
            base = it[10][unit] * qty
            for k in range(times):
                when = (datetime.now() - timedelta(
                    days=last_ago + gap * (times - 1 - k), hours=2)).isoformat(
                    timespec="seconds")
                no = next_no("order")
                oid = c.execute(
                    "INSERT INTO orders(ref, party_id, state, total, created_at, "
                    "confirmed_at, billed_at, bill_no, transcript, tally_status) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (f"OC-SEED-{no:04d}", pid, "billed", 0, when, when, when,
                     next_no("bill", 1000), "(past order)", "posted")).lastrowid
                c.execute("INSERT INTO order_line(order_id, pos, phrase, family, "
                          "item_id, qty, unit, base_qty, rate, amount, gst_rate, "
                          "confidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                          (oid, 0, it[3], it[2], iid, qty, unit, base, it[8],
                           round(it[8] * base, 2), it[7], "sure"))
