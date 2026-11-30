# OpenCounter

**Awaaz se order, awaaz se stock.** A voice-first order desk and stock book for India's FMCG wholesalers, built for the "India Runs on Voice" hackathon (Scaler x Wispr Flow, small-business track).

```
docker compose up --build
# open http://localhost:8080
```
No keys, no cloud. Speech recognition, the Hindi voice, bill reading and a mock Tally all run on this machine. Rs 0 per order.

**Live demo:** https://168-110-15-247.sslip.io (counter screen) and https://168-110-15-247.sslip.io/app/ (distributor phone app, tap "Demo mein jaiye"). It runs on a free 1 GB Oracle server, so replies take 15 to 40 seconds and the voice is the Piper fallback; on a normal laptop it answers in about 2 seconds.
**Android APK:** download `opencounter-android.apk` from the latest [android build](https://github.com/KrishOjha1810/opencounter/actions/workflows/android.yml) (Artifacts), then enter the live link above as the server.

## Try it in two minutes
1. `docker compose up --build`, open http://localhost:8080 and press **Demo reset**.
2. Order line (Gupta): tap the sample "Maggi 3 packet, Parle-G 10 wala 2 peti", or hold the mic and say it. The bot asks which Maggi; tap the first option, then **Haan, sahi hai**. The bill is made, stock goes down, the GST bill with a UPI QR comes back, and the Sales voucher shows in the Tally panel.
3. Owner line: tap the HUL bill photo, mark Vaseline "Ye hamara item nahi", then **Haan, chadha do**. Ask "Kya khatam ho raha hai?" and "Order bana do".

4. Distributor's phone app: open http://localhost:8080/app/ (or tap **Malik ka app** in the header). It installs to the home screen (Chrome: "Install app", Safari: Share, then "Add to Home Screen").

The line under the header always says what to tap next.

**Android APK:** the same distributor app also ships as an Android APK, built in the cloud by GitHub Actions (no JDK or Android SDK needed on your machine).
Download `opencounter-android.apk` from the latest **android** workflow run or release, install it, and type your server's https address on first launch.
Details, plus the iPhone route (Safari, "Add to Home Screen"), are in [mobile/README.md](mobile/README.md).

## Who uses what
- **Shopkeeper (retailer):** no app. They send voice notes to the distributor's WhatsApp number and get the bill back there.
- **Distributor (owner):** the phone app at `/app/`, an installable PWA with five tabs: **Aaj** (today's sales, udhaar, and only the things waiting for his yes: held orders, payments, returns, supplier orders), **Orders** (bill, see the PDF, dispatched, delivered), **Stock** (search, low items first, how many cases to order), **Udhaar** (who owes how much against their limit, confirm payments) and **Bolo** (the owner line: hold the mic and talk). It updates live and opens without signal from its cached shell.
- **Counter screen:** the page at `/`, for the computer at the counter or godown. It also shows two demo phones that stand in for WhatsApp in the demo.
- **Accountant:** Tally, where every bill, purchase, receipt, PO and credit note arrives as a voucher.

## The problem
Kirana owners restock by sending their wholesaler a WhatsApp voice note: "Bhaiya, 2 peti Parle-G, dedh peti Maggi, chhota wala 15 wala."
- **Which pack?** "Maggi" can mean a single Rs 15 pack, a 4-pack or a 12-pack, and since the Sept 2025 GST cut old and new MRP packs of the same item sit side by side. The wholesaler guesses or calls back.
- **No reply.** The shopkeeper learns of a mistake when the goods arrive.
- **Typing twice.** Every order is retyped into Tally, and every supplier delivery is retyped again as a purchase. Purchases entered late are why the stock in the books stops matching the godown.

## What OpenCounter does: two lines over one stock book

**Order line (the shopkeeper)**
1. Sends the same voice note as today.
2. OpenCounter transcribes the Hinglish on this machine and matches each item to the wholesaler's catalogue.
3. For an unclear item it asks **one spoken question, offering only what is in stock, his usual pick first**: "Maggi kaunsa? Pichhli baar 12 wala family pack, ya single 15 wala?" It asks "purana pack ya naya pack?" when both MRPs are in stock.
4. If something is short it says so and he chooses: send what is there, take another pack, or later. Nothing is swapped silently.
5. It reads the order back by voice with the total. He says "haan" or corrects one line aloud.
6. **Only after that yes** the stock is reserved and the bill is made (a Tally Sales invoice), if every guard passes: all items clear, stock available, credit limit, and a high-value cap. Otherwise it goes to the owner with the reason.

**Smarter, without guessing**
- **Enquiries**: "Maggi ka rate kya hai", "Surf hai kya", "coke 2 litre kab aayega" get the MRP, rate and stock in cases. An enquiry never opens or changes an order; "Maggi ka rate kya hai, aur 2 peti Surf bhejo" answers the rate and takes the Surf line.
- **Habit reminder**: if he buys something on a cycle and is late, the read-back offers it once: "Gupta ji, Surf Excel ek kilo har hafte lete ho, 9 din ho gaye." It is added only by its own button or by saying "Surf bhi bhejo"; a plain "haan" bills exactly what was read back. "Surf nahi" keeps it quiet for 7 days.
- **The shop's own words**: when he answers "which pack?", the words he used are noted for his shop only. After the same answer in 3 billed orders the word is trusted ("seekh liya"): next time it is checked, not guessed, and the read-back names the pack ("Surf Excel ek kilo, jo aap 'surf bada' bolte ho"). One correction demotes it. The owner sees the list and can say "Gupta ka bada wala bhool jao".
- **Schemes**: "10 peti par 1 peti free" goes on the bill as a free line at rate 0 (stock and Tally included), only after the yes on a read-back that showed it; "1 peti aur lo to 1 free" is said once and never added on its own.

**Owner line (the wholesaler and staff)**
- "Aaj Maggi 12 wala 5 peti aayi, 1300 rupaye peti": read back, "haan", stock goes up, a Purchase voucher goes to Tally.
- "Gupta ke shabd kya seekhe", "Gupta ka bada wala bhool jao": the words each shop taught, and forgetting one.
- **A photo of the supplier's bill**: read on this machine (RapidOCR), each row matched to his own item and converted from the supplier's case to his units, totals checked against the printed total, unsure rows asked by voice, then stock goes up. A fixed match is remembered for that supplier.
- "Maggi kitni bachi hai?", "kya khatam ho raha hai?", "aaj ka hisaab", "Maggi 12 wala asal mein 4 peti hai" (a count correction), "haan bana do" (bill a held order).
- **Low-stock voice alert** when a sale takes an item below its reorder point, with how many cases to order.
- **Order to the supplier**: "Order bana do" (or "Nestle ka order bana do") builds a purchase order per supplier from what is low, reads it back ("Shree Ganesh ko: Maggi 12 wala 3 peti... Bhej doon?"), takes edits by voice ("Maggi single 5 peti kar do", "Maggi special hata do"), and only on "haan" draws the PO PDF, sends it to the supplier's WhatsApp (if a number is set; otherwise the owner forwards it) and posts a Purchase Order to Tally. When the supplier's bill arrives it is checked against the open PO first: what came short, what is extra, which rate changed.
- **Dispatch**: "Gupta ka maal nikal gaya" (or "Maal nikla" on the desk) and the shop hears "Aapka maal nikal gaya, bill 1013". "Aaj kya pack karna hai" gives the packing list (text and a picture, cases and loose pieces). The shop can ask "maal kab aayega" and hears the true state.
- **Returns and damage**: "do packet phate nikle" or "Surf ki ek peti wapas leni hai" from a shop becomes a request, never more than was billed to him; the owner says yes (back to stock, or to a damaged shelf that is not sold) and only then the shop's balance goes down and a Credit Note goes to Tally.
- **Evening summary** at 9 pm by voice: sales, bills, udhaar added and collected, low items, pending returns, orders not yet delivered. Once a day, also after a restart.
- **Expiry**: "Maggi 12 wala 5 peti aayi, expiry March 2027" (or "EXP 03/27" printed on the bill) is kept per batch; "kya expire hone wala hai" lists what expires in 60 days, with quantity. A vague date ("3 mahine baad") is asked back.

**Udhaar (credit) and payments**
- The bill carries a **UPI QR** for exactly its total (`upi://pay?pa=...&am=...&tn=Bill <no>&cu=INR`) and the UPI id in text. The default id is a fake demo id, printed with "(demo)"; set `OC_UPI_VPA` for a real one.
- Retailer: "mera kitna baaki hai", "hisaab batao": outstanding, how much more he can take on credit, and his last 3 bills and payments, by voice. An order that mentions hisaab is still an order.
- Retailer: "500 UPI kar diya", "kal 2000 cash diya tha": this is a **claim, never money received**. He hears "malik se confirm karke bata denge"; the owner gets it with "Haan, mil gaya" / "Nahi mila" / "Amount alag hai". No amount said: asked once. Same amount again within 10 minutes: asked "naya ya wahi?", never counted twice. Odd amounts (more than the balance, more than twice the last bill, nothing owed) are flagged to the owner.
- **Only the owner's explicit yes** reduces the balance and posts a Tally **Receipt** (Cash, or the bank ledger for UPI, bank and cheque; the party credited) through the same idempotent outbox. The retailer then hears "Rs X mil gaye, ab baaki Rs Y" (or "aapka Rs X jama hai" for an advance). A second tap does nothing; staff without the owner role and the retailer himself cannot confirm.
- Owner: "kisse kitna lena hai", "sabse zyada udhaar kiska", "Gupta ka kitna baaki"; "Gupta ne 3000 cash diye" (read back, then yes); "sabko yaad dila do" (a dry-run list first, sent only after yes, once a day per party, skipping anyone whose WhatsApp 24 hour window is closed).
- The desk shows outstanding per party and every payment claim waiting for the owner.

## Screens
One page: two demo phones (Order line and Owner line), the order desk with each line's confidence, purchases from voice and photos, the live stock book (on hand, reserved, available, low-stock), the shop's learned words, and the Tally panel with every voucher's XML. Sample voice notes and sample supplier bills are on screen, so it works without a microphone.

## How it is built
- Python, FastAPI, SQLite, vanilla JS. No PyTorch.
- Speech to text: Oriserve Whisper-Hindi2Hinglish-Swift through faster-whisper (CTranslate2 int8), Roman Hinglish output.
- Text to speech: Kokoro, in a separate process, with OpenCounter's own voice (a male blend of two Kokoro Hindi voices, set by `OC_KOKORO_VOICE`); Piper is the fallback. Replies are built twice from the same facts: Roman for the screen, Devanagari for the voice.
- Understanding the order: deterministic parser (`app/nlu`) for numbers, fractions (dedh, dhai, sawa, paune, saadhe), trade units (peti, ladi, dozen, bora...), price-point words ("10 wala" is an MRP, not a quantity), brand misspellings, and in-message corrections. No language model decides an order.
- Optional small LLM (`app/nlu/llm.py`), off unless a key is set. It is asked only when the rules cannot make sense of a message: a general question ("kal dukaan khuli hai?", "rate badha kya?"), small talk ("kaise ho bhaiya"), or an order in odd words. It may answer in one or two short Hinglish lines, or rephrase an order in plain words ("Maggi 12 wala 3 packet"), which then goes through the same parser, read-back and spoken "haan" as any other order. It never creates, changes or confirms an order or a bill, it only sees the item list with MRP and in-stock or not, it is told to say "malik se poochh ke batate hain" instead of guessing timings, rates or delivery, and a reply that claims a bill or a confirmed order is thrown away. Only the message text is sent (no audio, no phone numbers). Default provider is Google Gemini; on Gemini's free tier Google may use the text sent to improve its products, so a paid key or a local model (`OC_LLM_PROVIDER=openai` pointing at Ollama) avoids that. A rate limit (429), an error or a reply slower than 4 seconds falls back silently to the normal reply.
- Speech that does not sound like a tape loop: fixed phrases (greeting, "kaunsa?", read-back opener and closer, bill done, thanks) have 2 to 4 wordings picked from the shop, order and turn, so a replay says the same thing (`OC_VARY=0` turns it off). Rupees are said the way shops say them ("barah sau pachpan", not "ek hazaar do sau pachpan"), and a variant question names the brand once.
- Stock book: append-only moves; available = on hand minus reserved; reorder point = average daily sales x (lead + safety days).
- Tally: Sales invoice, Purchase, Receipt, Purchase Order and Credit Note XML (new-style envelope) through an outbox that is idempotent by REMOTEID and retries when Tally is off. `mocktally/` imitates TallyPrime and rejects what Tally rejects (unknown party, item, ledger or unit, unbalanced totals, bad formats).

Run without Docker: `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt && scripts/dev.sh`
Tests: `.venv/bin/python -m pytest -q`

## Settings (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `OC_DEMO_MODE` | `1` | the sample shop comes set up with a one-tap demo login; `0` for a real shop (an empty database opens first-run setup) |
| `OC_AUTO_BILL` | `1` | bill after the spoken yes when every guard passes; `0` sends every order to the owner |
| `OC_HIGH_VALUE_CAP` | `25000` | orders above this always go to the owner |
| `OC_TALLY_URL` | mock | a real TallyPrime, for example `http://192.168.1.20:9000` |
| `OC_TALLY_VOUCHER` | `sales_invoice` | `sales_order` for wholesalers who bill by hand |
| `OC_VISION` | `local` | `gemini` with `GEMINI_API_KEY` to read bill photos in the cloud |
| `OC_WA_TOKEN`, `OC_WA_PHONE_ID` | unset | real WhatsApp over the Meta Cloud API; off unless both are set |
| `OC_WA_VERIFY_TOKEN`, `OC_WA_APP_SECRET` | unset | webhook handshake string and signature check |
| `OC_WA_PARTY_PHONES`, `OC_WA_OWNER_PHONES` | unset | map real phones to parties and to the owner line |
| `OC_UPI_VPA` | `demo-wholesale@upi` (fake, shown as demo) | UPI id on the bill QR and in reminders |
| `OC_UPI_NAME` | company name | payee name in the UPI QR |
| `OC_TALLY_CASH_LEDGER`, `OC_TALLY_BANK_LEDGER` | `Cash`, `Bank Account` | ledgers a Receipt debits (cash, or UPI/bank/cheque) |
| `OC_REMIND_ABOVE` | `1000` | "sabko yaad dila do" reminds parties owing more than this |
| `OC_WA_SUPPLIER_PHONES` | unset | `ganesh=+91...,omsai=+91...`: suppliers who get the purchase order PDF on WhatsApp |
| `OC_SUMMARY_AT` | `21:00` | local time of the owner's evening voice summary; `off` turns it off |
| `OC_KOKORO_SPEED` | `1.1` | speaking speed of the Kokoro voice |
| `OC_VARY` | `1` | say fixed replies in a few natural ways; `0` always uses the first wording |
| `OC_LLM_PROVIDER` | `gemini` | optional LLM for messages the rules cannot read: `gemini`, `openai` (any OpenAI-compatible server: Groq, a local Ollama) or `anthropic` |
| `GEMINI_API_KEY` | unset | turns the LLM on with Gemini (free key from Google AI Studio); also used by `OC_VISION=gemini` |
| `OC_LLM_MODEL` | `gemini-3.5-flash-lite` | model name, for example `gemini-flash-latest` (Google retires old names, so check AI Studio if a call returns 404) |
| `OC_LLM_BASE_URL`, `OC_LLM_KEY` | unset | for `openai`: base URL (for example `http://localhost:11434/v1`) and key, if the server needs one |
| `ANTHROPIC_API_KEY` | unset | for `anthropic` (model default `claude-haiku-5-5`) |
| `OC_LLM_TIMEOUT` | `4` | seconds before the LLM is given up on |

## Login and onboarding
Everyone logs in with their mobile number and a 4 to 6 digit PIN, on the phone app at `/app/`. The counter screen uses the same login.

- **Demo (default, `OC_DEMO_MODE=1`)**: the sample shop is already set up. The login screen has a big "Demo mein jaiye" button that logs you in as the demo owner (Ramesh, `+910000000001`, PIN `1234`, shown on screen). The counter screen logs itself in as Ramesh and shows a "Demo" badge, so `docker compose up` and one click is still the whole demo. Staff demo login: Suresh, `+910000000002`, PIN `5678`.
- **Real shop (`OC_DEMO_MODE=0`)**: with no owner account yet, the first visit opens a six-step setup: shop details (name, optional GSTIN checked for the 15 character format, state, optional UPI id), owner name, mobile and PIN, staff with their own PINs (optional), retailers with WhatsApp number and credit limit (optional, or keep the demo shops), Tally host and port with a "Test connection" button, and a note on WhatsApp (optional). The shop name, state, GSTIN and UPI id then show in the header and on bills and POs, and the Tally address is used for vouchers. The owner can reopen it later from Profile, "Dukaan setup".
- **Security**: PINs are stored only as a salted scrypt hash. Sessions last 30 days in an HttpOnly, SameSite=Lax cookie (Secure over HTTPS); only a hash of the token is kept. Five wrong PINs lock that number for five minutes. Every `/api` route needs a login except health, bootstrap (trimmed to the shop name when logged out) and the login and setup routes; the WhatsApp webhook and media stay open. Outside demo mode the live WebSocket needs a login too.
- **Roles**: the owner can do everything. Staff cannot confirm payments, approve returns, send supplier POs or reset the demo (the server answers 403 and the phone app hides those buttons).

## Real WhatsApp
Both lines also run over the official WhatsApp Cloud API: one number, the sender's phone picks the line, and every WhatsApp message and reply also shows live on the dashboard. Step by step setup on Meta's free test number: [docs/WHATSAPP.md](docs/WHATSAPP.md).

## Accuracy and tests
- 979 automated tests, including two browser walkthroughs and about 400 edge cases (an unclear yes, a double tap, two shops racing for the last case, Tally going down mid-bill). After each edge test a checker confirms that stock, udhaar and Tally still agree. See [docs/EDGE_CASES.md](docs/EDGE_CASES.md).
- Understanding typed orders it had never seen: 14 of 16 lines right, 2 asked about, none stated wrongly. Speech on synthetic voices is weaker; real voices are being measured. Every order is read back and needs a yes. See [docs/eval.md](docs/eval.md).

## Honest limits
- The demo runs in a web simulator by default. Real WhatsApp works on Meta's test number (up to 5 recipient phones); proactive alerts outside the 24 hour window need an approved template, which this build does not have yet.
- The Tally panel is a mock; the Purchase, Receipt, Purchase Order and Credit Note voucher shapes are unverified against a real TallyPrime. A Receipt is booked On Account (a spoken payment does not say which bill it settles).
- Payment reminders outside WhatsApp's 24 hour window need an approved template; this build skips those parties and tells the owner to call them.
- Expiry batches are worked out from the stock on hand (first expiry first out), not tracked per sale; stock bought before expiry was recorded has no date.
- Sample data: prices, case counts and tax rates are illustrative, not real.
- The default voice (Kokoro) is Apache-2.0; only the Piper fallback voice is non-commercial (see THIRD_PARTY.md).
- Hindi and Hinglish only for now. Accuracy figures are from small sets and say so.

Not affiliated with Meta (WhatsApp) or Tally Solutions.

## Licence
MIT for the code in this repository. Third-party models and tools keep their own licences (see THIRD_PARTY.md); the GPL speech workers run as separate processes.
