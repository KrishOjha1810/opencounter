"""The seed catalogue in the same dict shape as db.items(), without a DB.

Used by tests and as the default catalogue for the intent and answer
helpers when the caller does not pass one.
"""
from functools import lru_cache

from app.seed import data

_FIELDS = ("id", "tally_name", "family", "spoken", "mrp", "mrp_batch", "hsn",
           "gst_rate", "rate", "base_unit", "units", "aliases", "opening",
           "lead_days")


@lru_cache(maxsize=1)
def _build() -> tuple:
    rows = []
    for row in data.ITEMS:
        d = dict(zip(_FIELDS, row))
        d["mrp"] = float(d["mrp"])
        d["units"] = dict(d["units"])
        d["aliases"] = list(d["aliases"])
        d.pop("opening", None)
        rows.append(d)
    rows.sort(key=lambda r: (r["family"], r["mrp"]))
    return tuple(rows)


def seed_catalog() -> list:
    """A fresh list of item dicts (same object identity is not required)."""
    return [dict(r) for r in _build()]
