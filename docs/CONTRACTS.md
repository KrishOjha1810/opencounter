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

## app/nlu/money.py and app/orders/udhaar.py (udhaar and payments)
- `money.parse_amount(text) to float|None`: "paanch sau" 500, "5 hazaar" 5000, "dedh hazaar" 1500, "saadhe teen hazaar" 3500, "Rs 1,500", "2.5k". Two different bare numbers with no rupaye/rs next to one: None (ask, never guess). `money.parse_mode(text) to "cash"|"upi"|"bank"|"cheque"|None`.
- `money.is_claim(text)`: past tense only ("bhej diye", "kar diya", "diya tha"); "kar raha hoon", "kal dunga" are not claims. `money.is_balance_q(text)`, `money.owner_query(text) to "list"|"top"|"party"|None` ("aaj ka hisaab" stays the day summary), `money.owner_got(text)`, `money.is_remind(text)`.
- Not claims: denials ("500 nahi diye"), talk about goods, orders or bills ("500 ka maal diya tha, phir bhej do", "1500 ka bill ho gaya"). With an order open, only an unmistakable balance question is answered (`money.clear_balance_q`: a balance word or "mera kitna baaki"), and a bare number answers the order, not "kitne bheje?". An owner entry needs an amount of 10 or more with no unit word, or a money word; "Sharma se 2 peti return aaya" is not a payment.
- A new claim notification clears the owner's pending payment read-back, so a bare "haan" can never confirm the wrong payment; the older read-back still works by its button.
- A message that names a catalogue item is always an order (`udhaar.names_item`); `intent.classify` returns "order", not "balance", when an item is named.
- Hooks: `service.udhaar_hook` runs first on the Order line, `owner._udhaar` first on the Owner line (not for photos). Each returns replies, or None to fall through.
- `payment` table, one row per claim or owner entry: `state` is `need_amount` (asked "kitne?") | `dup_check` (asked "naya ya wahi?") | `pending` (waiting for the owner) | `confirmed` | `rejected` | `duplicate` | `cancelled` (owner entry said no) | `dropped` (a fresh claim replaced a half-asked one). `amount` is what will be booked, `claimed_amount` what was first said, `flags` a list of things for the owner to check.
- `udhaar.confirm(pay_id, actor, amount_paise=None)` is the ONLY place `party.outstanding` goes down: guarded `UPDATE ... WHERE state = 'pending'`, so a second yes changes nothing; `amount_paise` (in every yes button id) must match the current amount, so a button from before an "Amount alag hai" is refused. It posts `xml.receipt(...)` through `client.enqueue("receipt", pay_id, "OC-RCPT-<date>-<id>", xml)`.
- Owner buttons: `pay_ok:<id>:<paise>`, `pay_no:<id>`, `pay_alt:<id>`, `remind_ok:<token>`, `remind_no:<token>`. Retailer buttons: `udup:<id>:new|same`. Only staff with role `owner` (or the desk) can decide money; an owner button sent on the Order line is refused.
- A bare "haan" on the Owner line confirms a payment only after a read-back the owner himself started ("Gupta ne 3000 diye", or after "Amount alag hai"); a proactive claim notification needs its button or the desk.
- `xml.receipt(company, date, ref, remote_id, party, amount, mode, narration, cash_ledger, bank_ledger)`: party credited (ISDEEMEDPOSITIVE No, +amount), Cash or the bank ledger debited. `mocktally` accepts VCHTYPE Receipt only with exactly those two lines, balanced, no stock lines.
- Bill QR: `app/bills/upi.py` (`uri(amount, bill_no)`, `image(link)`, segno), drawn by `invoice.upi_block`.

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
GET  /api/tally/vouchers         [{id, kind: Sales|Purchase|Receipt, remote_id, status, voucher_no, xml, response, created_at}]
POST /api/tally/mode             {mode: ok|off}
POST /api/demo/reset
GET  /api/udhaar                 {parties:[{id,display,outstanding,credit_limit,room,pending}],
                                  claims:[payment claim], total}
POST /api/payments/{id}/confirm  {amount_paise}  the owner's yes from the desk (409 if decided or stale)
POST /api/payments/{id}/reject   the owner's "nahi mila" from the desk
GET  /api/words                  [word]  the shop's learned words (candidates and trusted)
DELETE /api/words/{party_id}/{phrase}    forget one (404 if none)
GET  /api/schemes                [scheme]
WS   /ws  frames {type, data}: message | order | purchase | stock | tally | alert | health | udhaar | ops | words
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
payment claim = {id, party:{id,display}, amount, claimed_amount, mode: cash|upi|bank|cheque|null,
                 source: retailer|owner, state, flags:[str], text, created_at, receipt_no, tally_status}

## app/ops (owner operations: POs, dispatch, returns, evening summary, expiry)
Own tables (app/ops/schema.py, made by `db.init`, dropped on reset): `po`, `po_line`, `po_receipt`,
`dispatch`, `return_req`, `damaged_move`, `stock_batch`, `purchase_expiry`, `ops_day`.
Hooks into the core (small, named): `owner._handle` calls `ops.routes.owner(...)` first;
`service.on_message` calls `ops.routes.retailer(...)` first; either returns replies or None (the
line goes on as before). `owner` wraps each new purchase read-back in
`routes.after_purchase_created` (PO check, printed expiry) and `confirm_purchase` appends
`routes.after_purchase_confirmed` (expiry batches, PO received). `main.py` mounts `ops.api.router`,
sends an `ops` WebSocket frame with every state push, and runs `ops.summary.loop(deliver)`.
- **Purchase order**: "order bana do" / "Nestle ka order bana do" (also "PO bana do") makes one
  `draft` per supplier from `book.low_items()` (suggested cases; items already on an open PO and
  items without a known supplier are left out and said). Read-back "Shree Ganesh ko: ... Bhej doon?"
  with buttons `po_yes:<id>`, `po_edit:<id>`, `po_cancel:<id>`. Voice edits while the draft is the
  last question: "Maggi single 5 peti kar do", "Maggi special hata do" (another supplier's item is
  refused, this supplier's new item is added, then read back again). Only on yes: PNG + PDF drawn
  (`ops.docs.render_po`), sent as a WhatsApp document when `OC_WA_SUPPLIER_PHONES` has the supplier
  and the channel is on (else the owner is told to forward the PDF), state `open`, a Tally
  `Purchase Order` voucher through the outbox (kind `po`, REMOTEID `OC-PO-<ref>`). A second
  "order bana do" while a draft is open re-reads that draft. States: draft, open, partial, closed,
  cancelled.
- **Supplier bill against the PO**: a new purchase (photo or voice) from a supplier with an open PO
  gets one extra reply before the read-back: short, extra, rate change (over 2%). No open PO for that
  supplier: said only when other POs are open. On confirm the goods are counted against that
  supplier's open POs, oldest first: `partial` until everything came, then `closed`.
- **Dispatch**: every billed (non-seed) order has `dispatch.state_of(id)`: `pending`, `dispatched`,
  `delivered` (`order.dispatch` in the order JSON, null for unbilled). Owner: "Gupta ka maal nikal
  gaya" (or bill number, or button `disp:<order id>`, several bills ask "kaunsa bill? / sab"); the
  retailer gets the voice note "Aapka maal nikal gaya, bill 1013". Once only; unbilled orders are
  refused with the reason. "Gupta ka maal pahunch gaya" marks delivered. "Aaj kya pack karna hai":
  packing list as text and a PNG (cases and loose pieces per bill, plus the total pick per item).
  Retailer "maal kab aayega" / "order kahan hai" (no item named): the true state.
- **Returns**: retailer "do packet phate nikle" (`kind=damaged`) or "Surf ki ek peti wapas leni hai"
  (`kind=return`) makes a `return_req` (one item, one bill). It asks for the item, the pack, the bill
  (buttons `ret:<id>:bill:<order id>` when the item is on more than one bill) or the quantity, and
  refuses an item never billed to that party or more than billed minus earlier returns. Complete
  requests go to the owner with `rok:<id>:stock`, `rok:<id>:damaged`, `rno:<id>` (or "haan" /
  "haan kharab mein" / "nahi"). Only on yes: a `return` stock move (or a `damaged_move`, not in
  on_hand), `party.outstanding` minus the GST-inclusive credit, and a Tally `Credit Note`
  (kind `credit_note`, REMOTEID `OC-CN-<ref>`, against the bill). Second taps change nothing.
- **Evening summary**: at `OC_SUMMARY_AT` (default `21:00`, `off` to disable the clock) one voice
  note to the owner: bills and sales today, udhaar added and collected, total outstanding (read
  only), low items, pending returns, orders not dispatched or on the road. The day is claimed in
  `ops_day` before sending, so a restart never sends twice. Collected comes from a `payment(s)`
  table with `amount` and a time column if one exists, else from the morning snapshot.
- **Expiry**: "Maggi 12 wala 5 peti aayi, expiry March 2027", or "expiry March 2027" while a
  purchase is open, or "EXP 03/27" printed in a bill row. Month and year mean the end of that month.
  Not exact ("3 mahine baad", "March" without a year, a past date): asked back. Two items and no
  name: asked which. On confirm each such line becomes a `stock_batch`. Left per batch is worked
  out from on_hand, first expiry first out (the stock book is unchanged). "Kya expire hone wala
  hai": batches expiring within 60 days, with quantity.
```
GET  /api/pos  [po]   GET /api/pos/{id}   POST /api/pos/{id}/send   POST /api/pos/{id}/cancel
GET  /api/returns [return]   POST /api/returns/{id}/approve {bucket: stock|damaged}
POST /api/returns/{id}/reject
POST /api/orders/{id}/dispatch   POST /api/orders/{id}/delivered
GET  /api/packing  {orders:[{order_id, bill_no, party, lines:[{item_id, name, base_qty, pick}]}],
                    items:[{item_id, name, base_qty, pick}], image_url}
GET  /api/expiry?days=60  [{item_id, name, spoken, expiry, qty_base, qty, days}]
POST /api/ops/summary/run {force?}   test hook; still once per day  to {sent, text}
WS   frame "ops": {pos:[po], returns:[return], to_pack:{pending, on_road}}
```
po = {id, ref, state, supplier:{id,display}, has_phone, sent_via: whatsapp|owner|null, sent_at, total,
      tally_status, image_url, pdf_url, lines:[{id, item_id, item_name, spoken, qty, unit, base_qty,
      received, rate, amount}]}
return = {id, ref, party:{id,display}, kind: damaged|return, state: asking|requested|approved|
          rejected|cancelled, need, phrase, item_id, item_name, qty, unit, base_qty, bill_no,
          credit_total, bucket: stock|damaged|null, credit_note, note, tally_status, created_at}
Tally voucher kinds on the panel: Sales, Purchase, Purchase Order, Credit Note. The mock accepts
`Purchase Order` only for a supplier ledger and not as an invoice, and `Credit Note` only for a
customer ledger with an `Agst Ref` bill allocation.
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

## Cross-feature rules (tests/test_edge_cross_*.py)
- `service.on_message` first runs `udhaar.split_claim`: a clause that is a payment claim with an
  amount, next to an order, a return, an enquiry or a yes, becomes its own claim; the rest goes on.
- `state.notify(phone, kind, **kw)`: a proactive notice (payment claim, return request, held order)
  over another open owner question clears it and needs its button; otherwise it becomes the last
  question. A new request ("order bana do", dispatch, packing) is never a yes to a return, and words
  about an order, bill, PO, goods or a return are never a yes to a payment read-back.
- Returns are decided only by the owner (or the desk), like payments. Free scheme goods come back
  at rate 0. A shop's return said on the Owner line is never a supplier stock-in.
- "Gupta ka order bana do" bills only Gupta's held order.
