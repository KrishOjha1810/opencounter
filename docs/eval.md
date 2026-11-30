# Accuracy, measured (29 Nov 2026)

`python -m app.evaluate [--set eval|eval_holdout] [--text]`. A line is
CORRECT (family, quantity and unit right, stated as sure), FLAGGED (the bot
asked or held it instead of guessing), MISSED (left out; the read-back makes
that audible) or WRONG (stated as sure and wrong). WRONG is the number that
matters for trust; every order is also read back and confirmed before a bill.

All clips are spoken by the synthetic Hindi voice (Piper hi_IN priyamvada),
not by people. Real shop recordings are still to be collected; until then
these numbers show the pipeline, not field accuracy.

| Set | Clips / lines | Path | Correct | Flagged | Missed | Wrong |
|---|---|---|---|---|---|---|
| eval (tuned on) | 12 / 18 | text only | 100% | 0% | 0% | 0% |
| eval (tuned on) | 12 / 18 | speech + parser | 94.4% | 5.6% | 0% | 0% |
| eval_holdout (never tuned on) | 12 / 16 | text only | 87.5% | 12.5% | 0% | 0% |
| eval_holdout (before 30 Nov rules) | 12 / 16 | speech + parser | 12.5% | 25% | 31.2% | 31.2% |
| eval_holdout (30 Nov: number/unit spelling rules) | 12 / 16 | speech + parser | 37.5% | 25% | 31.2% | 6.2% |

Honest reading: the parser is solid on clean text; the small on-device
speech model (Whisper-base size) mishears brand names in this synthetic
voice ("Monaco" as "muna ko", "jar" as "hazaar", "paune" as "pony"). The
"eval" speech number is after fixing the parser on those same clips, so
it is optimistic; the holdout number is the fair one. A larger model
(Oriserve Apex, turbo size) was tried: 31% correct and 19% wrong on the
holdout, at about 12 s per clip on this CPU, so not adopted.
On 30 Nov four general rules for how Whisper spells numbers and units were
added ("tin peti" is teen peti, "pony" is paune, "do hazaar" next to a jar
item is do jar, "MLA" after a number is ml). They name no brand, but they
were written after reading these holdout transcripts, so the holdout is no
longer a clean test for them: a fresh holdout and real voices are needed.
Average speech-to-text time with the default model: about 0.6 s per clip.

Safety nets that do not depend on the speech model: every order is read
back and needs a yes; any line not clearly one item is asked about;
quantities far above this shop's history are never auto-billed; stock
shortfalls are asked about; nothing is billed without the guards passing.

## Supplier bill photos
`python -m app.ocr.eval`: 4 bundled synthetic printed invoices (two
rotated and noisy), 24 rows: 100% on qty, unit, rate, amount, HSN, GST%,
item text, matching, supplier, invoice number, date and grand total;
about 2.3 s per page on CPU. These are bills we rendered ourselves, so
this is a demo figure; real phone photos are still to be measured.
