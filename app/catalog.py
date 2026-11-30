"""Cached catalogue for the parser (items change only on reset)."""
from . import db

_cache = {"items": None, "by_id": None}


def items() -> list:
    if _cache["items"] is None:
        _cache["items"] = db.items()
    return _cache["items"]


def by_id() -> dict:
    if _cache["by_id"] is None:
        _cache["by_id"] = {i["id"]: i for i in items()}
    return _cache["by_id"]


def reset():
    _cache["items"] = None
    _cache["by_id"] = None
