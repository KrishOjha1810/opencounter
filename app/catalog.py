"""Cached catalogue for the parser (items change only on reset)."""
from . import db

_cache = {"items": None}


def items() -> list:
    if _cache["items"] is None:
        _cache["items"] = db.items()
    return _cache["items"]


def by_id() -> dict:
    return {i["id"]: i for i in items()}


def reset():
    _cache["items"] = None
