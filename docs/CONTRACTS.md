# Internal contracts (for the people building modules in parallel)

Read first: ~/hackathon-wispr/PLAN.md section 18 (overrides earlier sections), then 17, then 7 and 9.
Seed catalogue: app/seed/data.py. DB: app/db.py (`db.items()` returns dicts with
id, tally_name, family, spoken, mrp, mrp_batch (old|new|None), hsn, gst_rate,
rate (ex-GST per base unit), base_unit, units {word: base_qty}, aliases [roman phrases]).
Python 3.12, venv at .venv (`.venv/bin/python -m pytest`). No PyTorch. Do not commit; the lead commits.
No em dashes, en dashes or arrow characters anywhere (code, comments, docs, UI text).

## app/nlu (parser; pure functions, no DB access, catalogue passed in)
- `normalise.norm(text) to str`: lower-case Roman; Devanagari transliterated to rough Roman; punctuation out; brand fixes (parle ji to parle g, kolget to colgate, sarf to surf ...).
- `numbers`: digits, Hindi/Hinglish number words to 100, ek do teen..., fractions aadha (0.5), sawa X (X+0.25), dedh (1.5), dhai (2.5), paune X (X-0.25), saadhe X (X+0.5). "do" at clause end is "give", not 2.
- `parse.parse_order(text, catalog) to list[dict]`, one dict per line:
  `{"phrase": str, "qty": float|None, "unit": str|None (canonical word that appears in some item's units: peti, dozen, ladi, bora, packet, botal, jar, box, katta, crate, kilo...), "family": str|None, "candidates": [{"item_id": str, "score": float 0..100}] sorted desc, max 6, "attrs": {"mrp": int|None, "batch": "old"|"new"|None, "pack": str|None}}`
  - "10 wala", "15 wali", "5 ka" after a number that is an MRP in the family is an attribute, not a quantity.
  - Candidates are restricted to the detected family when one is detected; attributes that agree raise a candidate, attributes that conflict drop it far down.
  - In-message correction ("2 peti nahi 1 peti", "Tide wala cancel"): the later statement wins / the line is removed.
  - Splits on commas, "aur", "and", "phir", newlines.
- `intent.classify(text) to "order"|"repeat"|"greeting"|"balance"|"other"`; `intent.is_yes(text)`, `is_no(text)`, `is_cancel(text)` per PLAN 17.6 (haan, ji, theek hai, sahi hai, ok, kar do, bhej do; nahi; cancel, rehne do, mat bhejo). A message with any item/number/unit token is NOT a plain yes.
- `answer.pick_option(text, options) to int|None`: options are dicts `{"item_id", "spoken", "mrp", "aliases", "last": bool}` in the order they were spoken. Handles pehla/pehle wala/first/1, doosra/second, teesra, aakhri/last, a price ("15 wala"), a pack word that matches one option ("12 wala", "family pack", "bada", "chhota", "single", "chaar wala"), "wahi"/"same"/"pichhla wala" (= the option with last=True), "purana"/"naya" (= mrp_batch match). Returns None when unclear.
- `answer.pick_short(text) to "available"|"swap"|"pending"|None` for "1 bhej do / jitna hai bhej do" (available), "haan doosra de do / chaar wala de do / badal do" (swap), "baad mein / jab aaye tab / rehne do baaki" (pending).
- `owner.parse_owner(text, catalog) to dict`: `{"intent": "stock_in"|"stock_query"|"count"|"low_stock"|"approve"|"summary"|"yes"|"no"|"cancel"|"other", "lines": [same line dicts as parse_order, plus "rate": float|None and "rate_unit": str|None], "supplier_hint": str|None}`.
  - stock_in: "aaj Parle-G das wala ki 20 peti aayi, 380 rupaye peti", "Maggi 12 wala 5 peti aaya", "maal aaya: ...".
  - stock_query: "Maggi kitni bachi hai", "Surf ka stock kitna hai" (lines carry the family/candidates, qty None).
  - count: "Maggi 12 wala asal mein 14 peti hai", "gin liya, Parle 10 wala 3 peti hai".
  - low_stock: "kya khatam ho raha hai", "kya mangwana hai". approve: "haan bana do", "bill bana do". summary: "aaj ka hisaab", "aaj kitne order".
- Tests: tests/test_nlu_*.py. Must cover PLAN 17.13 test list items about numbers, units, price-point vs quantity, corrections, confirm lexicon, and the messages in ~/hackathon-wispr/research/fmcg-domain.md section 1 that PLAN 17.11 says must parse (1, 4, 5, 6, 7, 8, 9, 12, 13, 16, 22, 23) where the item exists in the seed catalogue.

## app/ocr (supplier bill photo)
- `scripts/make_bills.py` renders 4 synthetic printed GST purchase invoices (PNG, about 1240x1754, slight rotation/noise on two) into samples/bills/ with a matching `*.truth.json`; suppliers from data.SUPPLIERS (fake GSTINs), item names the way a supplier prints them ("MAGGI 2-MIN NOODLES MASALA 70G", "MAGGI MASALA 12X70G", "PARLE-G 10/- 72N", "SURF EXCEL EASY WASH 1KG"), qty in cases (CS/CTN/BOX/PCS), rate per case, HSN, GST%, taxable, CGST, SGST, grand total. One bill has a line that is NOT in our catalogue, one has an ambiguous line.
- `ocr.pipeline.read_bill(path) to dict`: `{"engine": "rapidocr"|"gemini", "ocr_ms": int, "supplier_name": str|None, "invoice_no": str|None, "invoice_date": "YYYY-MM-DD"|None, "rows": [{"raw_text", "hsn", "qty": float, "unit": str, "rate": float, "gst_rate": float|None, "amount": float, "ok": bool (qty*rate within 1% of amount)}], "printed_total": float|None, "rows_total": float, "total_ok": bool}`. rapidocr_onnxruntime by default; Gemini (OC_VISION=gemini + GEMINI_API_KEY) optional, same output, same validator.
- `ocr.match.match_rows(rows, supplier_id, catalog, supplier_aliases) to rows` adding `item_id|None, unit_word, base_qty (qty x units per pack for that item), confidence "sure"|"check"|"ask", candidates [{"item_id","score"}]`. supplier_aliases is a dict `{raw_norm: {"item_id","unit_word","base_qty_per_unit"}}`. Order: exact alias (sure), then filter by pack size in the name (70G, 12X70G, 72N, 1KG, 250ML), MRP ("10/-", "RS 10"), HSN prefix, then rapidfuzz token_set_ratio; bands as PLAN 17.7. Supplier unit CS/CTN/CASE maps to the item's "peti", BOX to "box" if the item has it, else "peti", PCS/NOS to base.
- `ocr.match.raw_norm(text) to str` (the key used for supplier_aliases).
- Tests: tests/test_ocr.py runs read_bill on the 4 samples and checks rows against truth (report field accuracy), and match_rows maps known lines right.

## app/web (static, no build step; served at / by FastAPI)
index.html, app.js, style.css. Vanilla JS, no framework, no CDN needed (works offline). Talks to the API below.

## HTTP API (implemented by the lead in app/main.py)
```
GET  /api/health                 {stt: ready|loading|off, tts: ready|off, voice: kokoro|piper, ocr: ready|off,
                                  tally: up|down, whatsapp: on|off}
GET  /webhook/whatsapp           Meta webhook verification (hub.challenge as text, else 403)
POST /webhook/whatsapp           Meta webhook, X-Hub-Signature-256 checked; see docs/WHATSAPP.md
GET  /api/bootstrap              {name, company, parties:[{id,display,spoken,phone,credit_limit,outstanding}],
                                  staff:[{phone,name,role}], samples:{notes:[{id,label,line,sender,text,audio_url}],
                                  bills:[{id,label,image_url}]}, settings:{auto_bill, high_value_cap}}
POST /api/messages               multipart: line=order|owner, sender (party id for order; staff phone for owner),
                                 kind=audio|text|image|button, file?, text?, button_id?, sample_id?  to {message_id}
GET  /api/messages?line=&sender= [message]
GET  /api/orders                 [order]   GET /api/orders/{id} order
POST /api/orders/{id}/bill       owner bills a needs-attention order
POST /api/orders/{id}/cancel
GET  /api/purchases              [purchase] GET /api/purchases/{id}
POST /api/purchases/{id}/confirm
PATCH /api/purchases/{id}/lines/{line_id}  {item_id?, qty?, unit?}   (learns supplier alias)
GET  /api/stock                  [stockrow]
GET  /api/stock/{item_id}/moves  [{qty_base, kind, ref_type, ref_id, actor, at}]
GET  /api/tally/vouchers         [{id, kind, remote_id, status, voucher_no, xml, response, created_at}]
GET  /api/words                  [word]  the shop's learned words (candidates and trusted)
DELETE /api/words/{party_id}/{phrase}    forget one (404 if none)
GET  /api/schemes                [{id, item_id, buy_qty, buy_unit, free_item_id, free_qty, free_unit, label, active}]
POST /api/tally/mode             {mode: ok|off}
POST /api/demo/reset
WS   /ws  frames {type, data}: message | order | purchase | stock | tally | alert | health | words
```
message = {id, line, sender, direction: in|out, kind: audio|text|image|button, text, audio_url, image_url,
           buttons:[{id,label}], order_id, purchase_id, created_at, transcript_ms}
order = {id, ref, party:{id,display}, state, total, attention:[str], bill_no, transcript, audio_url, created_at,
         lines:[{id, phrase, item_id, item_name, qty, unit, base_qty, rate, amount, confidence: sure|check|ask,
                 status: ok|short|pending|removed, options:[{item_id,spoken}], note}], tally_status}
  states: clarifying, awaiting_confirm, needs_attention, billed, cancelled, not_an_order
purchase = {id, ref, supplier:{id,display}|null, source: voice|photo, image_url, state: reviewing|confirmed,
            total, printed_total, total_ok, ocr_ms, lines:[{id, raw_text, item_id, item_name, qty, unit, base_qty,
            rate, amount, confidence, candidates:[{item_id,item_name,score}]}], tally_status}
stockrow = {item_id, name, family, spoken, mrp, mrp_batch, base_unit, on_hand, reserved, available,
            case_unit, case_size, avg_daily, reorder_point, low: bool, suggest_cases}
word = {party:{id,display}, phrase, item_id, item_name, spoken, state: candidate|trusted, confirms, needed,
        trusted_at, updated_at}

## Retailer smarts on the Order line (app/orders/smarts.py and friends)
Wired into service.py by named hooks only: `on_message` runs `smarts.before()` first, then `_order_flow()`
(the old body); `add_line` calls `vocab.prefer/after_resolve`; `apply_answer` calls `vocab.saw_answer`;
`correct` calls `vocab.on_correct`; `next_step` calls `smarts.going_to_ask`; `readback` calls
`smarts.readback_lines/line_words/readback_extras`; `guards` adds `smarts.guard`; `bill` calls
`smarts.after_bill`; `repeat_last` skips free lines. Own tables (db.SCHEMA_SMARTS): scheme, scheme_line,
scheme_hint, suggestion, party_word, word_seen.
- Read-back yes button id is now `yes:{order_id}:{sig}`; sig fingerprints the lines read back. A yes from an
  older read-back of the same order whose lines changed since gets "Order badal gaya hai, naya hisaab" and a
  fresh read-back, never a bill. `yes:{order_id}` (no sig) still works.
- Enquiry (`orders/enquiry.py`, parser `nlu/enquiry.py`): rate (rate, raet, ret, bhav, daam, kitne/kitna ka),
  stock (hai kya, milega, available, kitni bachi), arrival (kab aayega, kab tak). Answered from catalogue and
  stock (MRP, rate with GST per piece and per case, stock in cases); never opens, changes or answers an order.
  Clauses split on commas and aur; order clauses go on to the order flow; a clause naming no item ("2 peti")
  stays with the enquiry and is never a quantity. With a variant question open, "12 wala kitne ka hai" is
  about that family. Arrival of an out-of-stock item also tells the owner. Balance and bill questions are
  left to the order flow.
- Habit reminder (`orders/habits.py`): at least 3 billed buys on different days, median gap >= 2 days,
  days since last >= 1.2 x gap (and <= 4 x gap), usual quantity in stock, family not in the order; none when
  the order had a question, a short/pending/check line, or a scheme shortfall. One per order. Read-back ends
  with its own question ("Itna order sahi hai?"); buttons `yes:..` ("Haan, bill banao"), `sugg:{id}`
  ("Surf bhi jodo"), `suggno:{id}` ("Surf nahi"), edit, cancel. Spoken: "Surf bhi bhejo" adds, "Surf nahi"
  declines (quiet 7 days for that party and item; a plain haan that lets it pass is quiet for a day).
  Adding re-reads the order back for a fresh yes; if the stock went in between, it is not added.
- Party words (`orders/vocab.py`): key = the line's words minus numbers, units and generic words, must hold
  a brand word and a non-brand word, and must not already name one item in the global catalogue. Noted on a
  variant answer (word_seen), counted only when that order bills with the line unchanged: first billed answer
  makes a candidate (offered first when asked), 2 more billed confirmations make it trusted. Trusted: resolves
  the line, "check" on its first solo use, read-back adds "jo aap '<key>' bolte ho". A correction that changes
  the item, a "nahi, chhota wala" after the read-back, or a billed answer naming another item demotes it to a
  candidate with 0 confirmations. Owner line: "Gupta ka bada wala bhool jao" forgets, "Gupta ke shabd kya
  seekhe" lists.
- Schemes (`orders/schemes.py`, seed `data.SCHEMES`): on each read-back free lines are recomputed as their own
  order_line rows (rate 0, amount 0, family NULL, note "scheme ka free maal (...)", listed in scheme_line),
  capped at stock left after the paid goods; a shortfall is said and adds the guard reason "scheme ka free
  maal poora stock mein nahi" (owner decides). Free lines are cleared whenever the order goes back to a
  question. Just below a threshold (within one buy unit, or 25 percent for single-unit schemes) the read-back
  says it once per order ("1 peti aur lo to 1 peti free"); nothing is added for it. Tally gets a 0.00 amount
  inventory line, which mock Tally accepts.
