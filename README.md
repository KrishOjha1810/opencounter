# OpenCounter

**Awaaz se order, awaaz se stock.** A voice-first order desk and stock book for India's FMCG wholesalers, built for the "India Runs on Voice" hackathon (Scaler x Wispr Flow, small-business track).

```
docker compose up --build
# open http://localhost:8080
```
No keys, no cloud. Speech recognition, the Hindi voice, bill reading and a mock Tally all run on this machine. Rs 0 per order.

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

## Screens
One page: two demo phones (Order line and Owner line), the order desk with each line's confidence, purchases from voice and photos, the live stock book (on hand, reserved, available, low-stock), the shop's learned words, and the Tally panel with every voucher's XML. Sample voice notes and sample supplier bills are on screen, so it works without a microphone.

## How it is built
- Python, FastAPI, SQLite, vanilla JS. No PyTorch.
- Speech to text: Oriserve Whisper-Hindi2Hinglish-Swift through faster-whisper (CTranslate2 int8), Roman Hinglish output.
- Text to speech: Kokoro, in a separate process, with OpenCounter's own voice (a male blend of two Kokoro Hindi voices, set by `OC_KOKORO_VOICE`); Piper is the fallback. Replies are built twice from the same facts: Roman for the screen, Devanagari for the voice.
- Understanding the order: deterministic parser (`app/nlu`) for numbers, fractions (dedh, dhai, sawa, paune, saadhe), trade units (peti, ladi, dozen, bora...), price-point words ("10 wala" is an MRP, not a quantity), brand misspellings, and in-message corrections. No language model decides an order.
- Stock book: append-only moves; available = on hand minus reserved; reorder point = average daily sales x (lead + safety days).
- Tally: Sales invoice and Purchase XML (new-style envelope) through an outbox that is idempotent by REMOTEID and retries when Tally is off. `mocktally/` imitates TallyPrime and rejects what Tally rejects (unknown party, item, ledger or unit, unbalanced totals, bad formats).

Run without Docker: `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt && scripts/dev.sh`
Tests: `.venv/bin/python -m pytest -q`

## Settings (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `OC_AUTO_BILL` | `1` | bill after the spoken yes when every guard passes; `0` sends every order to the owner |
| `OC_HIGH_VALUE_CAP` | `25000` | orders above this always go to the owner |
| `OC_TALLY_URL` | mock | a real TallyPrime, for example `http://192.168.1.20:9000` |
| `OC_TALLY_VOUCHER` | `sales_invoice` | `sales_order` for wholesalers who bill by hand |
| `OC_VISION` | `local` | `gemini` with `GEMINI_API_KEY` to read bill photos in the cloud |
| `OC_WA_TOKEN`, `OC_WA_PHONE_ID` | unset | real WhatsApp over the Meta Cloud API; off unless both are set |
| `OC_WA_VERIFY_TOKEN`, `OC_WA_APP_SECRET` | unset | webhook handshake string and signature check |
| `OC_WA_PARTY_PHONES`, `OC_WA_OWNER_PHONES` | unset | map real phones to parties and to the owner line |

## Real WhatsApp
Both lines also run over the official WhatsApp Cloud API: one number, the sender's phone picks the line, and every WhatsApp message and reply also shows live on the dashboard. Step by step setup on Meta's free test number: [docs/WHATSAPP.md](docs/WHATSAPP.md).

## Honest limits
- The demo runs in a web simulator by default. Real WhatsApp works on Meta's test number (up to 5 recipient phones); proactive alerts outside the 24 hour window need an approved template, which this build does not have yet.
- The Tally panel is a mock; the Purchase voucher shape is unverified against a real TallyPrime.
- Sample data: prices, case counts and tax rates are illustrative, not real.
- The Hindi voice is for non-commercial use only (see THIRD_PARTY.md).
- Hindi and Hinglish only for now. Accuracy figures are from small sets and say so.

Not affiliated with Meta (WhatsApp) or Tally Solutions.
