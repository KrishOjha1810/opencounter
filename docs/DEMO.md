# Demo script (3 minutes) and how to run it

Start: `docker compose up --build` (or `scripts/dev.sh`), open http://localhost:8080, press "Demo reset".
Use the mic for at least the first order (judges want real voice); sample chips are the backup.

| Time | Screen | Say / do | What it proves |
|---|---|---|---|
| 0:00 | Title, then the desk | "Kirana owners restock by WhatsApp voice note. The wholesaler guesses which pack, retypes it into Tally, and retypes every delivery again." | the problem |
| 0:15 | Order line (Gupta) | Hold the mic: "Bhaiya, Maggi teen packet aur Parle-G das wala do peti bhej do" | voice in, Hinglish, no app |
| 0:30 | Bot asks | "Maggi kaunsa? Pichhli baar 12 wala family pack, ya single, ya chaar wala?" Answer "pehla" by voice | asks only what is unclear, from stock, his usual pick first |
| 0:45 | Read-back | Bot reads the order and total. Say "haan theek hai" | spoken confirmation |
| 0:55 | Desk + Stock + Tally | Bill made, stock panel flashes down, Sales voucher in the Tally panel, open "XML dekho" | bill only after yes; stock goes out; Tally |
| 1:10 | Order line (Sharma) | Sample "Parle-G 5 wala 3 peti": bot asks "purana pack ya naya pack?", say "purana", bot says only 1 peti left and offers the new pack or later | old vs new MRP after the GST cut; short stock handled by consent, never swapped silently |
| 1:35 | Order line (Verma) | Sample "Coke 2 litre 5 peti", "haan bhej do", "haan": owner phone gets a low-stock voice alert with how many cases to order | auto inventory and reorder |
| 1:55 | Owner line | Sample bill photo (Nestle or HUL): bot reads rows, converts cases to pieces, checks the printed total, asks about Vaseline ("Ye hamara item nahi"), "Haan, chadha do" | supplier bill photo to stock in 10 seconds; total check; nothing forced |
| 2:20 | Owner line | Say "Maggi kitni bachi hai?" then "Aaj ka hisaab batao" | owner asks by voice |
| 2:35 | Order (Sharma, credit) | Optional: an order over credit goes to the owner: "Bill banao" on the Owner phone, the shop hears the bill number | human in the loop where it matters |
| 2:45 | Top bar | "No keys, runs on this machine", reply time; docs/eval.md numbers with sample size | Rs 0 per order, honest accuracy |

Lines to say on camera:
- "Nothing is billed before the shopkeeper says haan."
- "It only offers what is in stock, and asks purana ya naya when both MRPs are on the shelf."
- "Every delivery is a ten-second voice note or a photo, so the stock book stays true."
- "Speech, the Hindi voice, bill reading and Tally all run on this computer. No keys, no cloud."

Honest caveats to keep in the deck: synthetic sample voices; held-out speech accuracy is still low on the synthetic voice (docs/eval.md); mock Tally; WhatsApp code is complete but tested only against a mock until a Meta app and number are set up; the Piper fallback voice is non-commercial (the default Kokoro voice is not).
