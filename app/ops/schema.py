"""Tables for the owner's operations. Created next to the core schema by
db.init(); dropped and made again on a demo reset."""
from datetime import date, timedelta

TABLES = ["po", "po_line", "po_receipt", "dispatch", "return_req",
          "damaged_move", "stock_batch", "purchase_expiry", "ops_day"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS po(
  id INTEGER PRIMARY KEY, ref TEXT UNIQUE, supplier_id TEXT, state TEXT,
  created_by TEXT, created_at TEXT, sent_at TEXT, sent_via TEXT,
  png TEXT, pdf TEXT, total REAL DEFAULT 0, tally_status TEXT,
  tally_voucher TEXT, tally_error TEXT);
CREATE TABLE IF NOT EXISTS po_line(
  id INTEGER PRIMARY KEY, po_id INTEGER, pos INTEGER, item_id TEXT,
  qty REAL, unit TEXT, base_qty REAL, rate REAL, gst_rate REAL,
  amount REAL, received REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS po_receipt(
  id INTEGER PRIMARY KEY, po_id INTEGER, purchase_id INTEGER, item_id TEXT,
  base_qty REAL, at TEXT, UNIQUE(po_id, purchase_id, item_id));
CREATE TABLE IF NOT EXISTS dispatch(
  order_id INTEGER PRIMARY KEY, state TEXT, dispatched_at TEXT,
  dispatched_by TEXT, delivered_at TEXT);
CREATE TABLE IF NOT EXISTS return_req(
  id INTEGER PRIMARY KEY, ref TEXT UNIQUE, party_id TEXT, kind TEXT,
  state TEXT, need TEXT, phrase TEXT, family TEXT, options TEXT,
  order_id INTEGER, bill_no INTEGER, item_id TEXT, qty REAL, unit TEXT,
  base_qty REAL, rate REAL, gst_rate REAL, amount REAL, credit_total REAL,
  bucket TEXT, note TEXT, created_at TEXT, decided_at TEXT,
  decided_by TEXT, tally_status TEXT, tally_voucher TEXT, tally_error TEXT);
CREATE TABLE IF NOT EXISTS damaged_move(
  id INTEGER PRIMARY KEY, item_id TEXT, qty_base REAL, ref_type TEXT,
  ref_id INTEGER, actor TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS stock_batch(
  id INTEGER PRIMARY KEY, item_id TEXT, expiry TEXT, qty_base REAL,
  purchase_id INTEGER, line_id INTEGER, source TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS purchase_expiry(
  line_id INTEGER PRIMARY KEY, purchase_id INTEGER, expiry TEXT);
CREATE TABLE IF NOT EXISTS ops_day(
  day TEXT PRIMARY KEY, outstanding_open REAL, summary_sent_at TEXT,
  summary_text TEXT);
CREATE INDEX IF NOT EXISTS ix_po_line_po ON po_line(po_id);
CREATE INDEX IF NOT EXISTS ix_return_req_order ON return_req(order_id);
CREATE INDEX IF NOT EXISTS ix_stock_batch_item ON stock_batch(item_id);
"""

# Sample batches so "kya expire hone wala hai" has an answer in the demo.
# (item, days from today, base qty). SAMPLE DATA, not real dates.
DEMO_BATCHES = [("parleg-5-old", 25, 144), ("maggi-70", 45, 96),
                ("bisleri-1l", 200, 60)]


def ensure(c, reset: bool = False):
    if reset:
        for t in TABLES:
            c.execute(f"DROP TABLE IF EXISTS {t}")
    c.executescript(SCHEMA)
    has_items = c.execute("SELECT 1 FROM item LIMIT 1").fetchone()
    c.execute("INSERT OR IGNORE INTO counter VALUES('ops_seed', 0)")
    first = c.execute("SELECT value FROM counter WHERE name = 'ops_seed'"
                      ).fetchone()[0] == 0
    if has_items and first:
        c.execute("UPDATE counter SET value = 1 WHERE name = 'ops_seed'")
        for iid, days, qty in DEMO_BATCHES:
            if c.execute("SELECT 1 FROM item WHERE id = ?", (iid,)).fetchone():
                exp = (date.today() + timedelta(days=days)).isoformat()
                c.execute("INSERT INTO stock_batch(item_id, expiry, qty_base, "
                          "source, created_at) VALUES(?,?,?, 'seed', ?)",
                          (iid, exp, qty, date.today().isoformat()))
