"""Low-stock voice alerts to the owner, once per item per day."""
from datetime import date

from .. import catalog, db
from ..speech import say
from ..stock import book
from .reply import Reply


def owner_phone():
    r = db.one("SELECT phone FROM staff WHERE role = 'owner' LIMIT 1")
    return r["phone"] if r else None


def after_sale(item_ids: list) -> list:
    out = []
    cat = catalog.by_id()
    today = date.today().isoformat()
    for iid in dict.fromkeys(item_ids):
        if not iid:
            continue
        r = book.row(cat[iid])
        if not r["low"]:
            continue
        try:
            db.run("INSERT INTO alert(kind, item_id, day, text, created_at) "
                   "VALUES('low', ?, ?, '', ?)", iid, today, db.now())
        except Exception:
            continue          # already told today
        it = cat[iid]
        left_ro = book.in_cases(it, max(r["available"], 0))
        if r["available"] <= 0:
            ro = f"Dhyan dein: {it['spoken']} khatam ho gaya."
            hi = f"ध्यान दें: {say.item_hi(iid)} खत्म हो गया।"
        else:
            ro = f"Dhyan dein: {it['spoken']} kam hai, sirf {left_ro} bacha."
            hi = f"ध्यान दें: {say.item_hi(iid)} कम है।"
        if r["avg_daily"] > 0:
            per_day = book.in_cases(it, round(r["avg_daily"])) if r["avg_daily"] >= 1 \
                else "thoda"
            ro += f" Roz lagbhag {per_day} bikta hai."
        ro += f" {r['suggest_cases']} {r['case_unit']} mangwa lijiye."
        hi += f" {say.num_hi(r['suggest_cases'])} {say.unit_hi(r['case_unit'])} मंगवा लीजिए।"
        out.append(Reply(ro, hi, line="owner", to=owner_phone(), alert=True))
    return out
