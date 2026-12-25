# Satark: tender scrutiny without silent errors

Patram Innovision Hackathon, Track 3

## The problem

A public tender in India is decided on paper. An officer opens each bid packet and checks
the earnest money, the turnover certificate, the validity of the offer and the arithmetic of
the bill, one page at a time. A document model can read these pages quickly, but a model that is
wrong looks exactly like a model that is right. If it reads 6,33,000 as 63,30,000 and nobody is
told, a bidder can be rejected or an order can be placed at the wrong price.

So we did not ask how many fields can be read. We asked how many wrong values get through
without anyone being told to look. We call such a value a silent error. Satark gives each of 13
fields one of three answers: ACCEPT, REVIEW (a person should look) or ABSTAIN (the packet does
not show it).

## How it works

**Patram 1.5 does all the reading.** It sorts the pages, reads the fields and tables, reads each
doubtful page a second time from a larger, straightened image with a different prompt, reads
single rows in close-up, and looks for pen changes and planted instructions. No other OCR or
model is used.

**Plain code does the judging.** It checks quantity times rate, column sums, GST, the average of
three years, the amount in words, and the same value on other pages. The eligibility rules are
also code. The model never decides whether a bidder qualifies.

Every support adds to a score, and 0.65 is needed to accept a value. One read alone gives 0.40, so
a value is never accepted because Patram said it once. Two rules stand above the score:

1. A contradiction always goes to a person.
2. A check that could not be completed never counts as a check that passed.

We added the second rule after our own reviews showed that most holes in the early versions came from
treating "could not check" as "nothing wrong".

## How we tested

- **Our packets.** 100 generated tender packets with known answers: clean, degraded, conflicting,
  incomplete and tampered. 25 were used for tuning. 75 were kept apart and run once, on
  code that was tagged `frozen-for-test` before the run.
- **CORD v2.** 99 real receipts from the test split. They test the arithmetic checks.
- **FUNSD.** 50 real scanned forms from the test split. They test reading without any arithmetic to help.
- **Baseline.** Plain Patram on the same pages. It is told to answer null when a value is missing,
  unreadable or contradicted, so it has a fair chance to hold back.

## Results

| Test | System | Wrong among accepted | Rate | Printed values accepted | Sent to a person |
|---|---|---|---|---|---|
| Tender packets, 75 | Plain Patram | 54 of 934 | 5.8% | 97.5% | 0% |
| | **Satark** | **3 of 839** | **0.4%** | 90.2% | 11.9% |
| CORD v2, 99 receipts | Plain Patram | 51 of 343 | 14.9% | 97.5% | 0% |
| | **Satark** | **6 of 220** | **2.7%** | 68.1% | 35.9% |
| FUNSD, 50 forms | Plain Patram | 36 of 200 | 18.0% | 97.4% | 0% |
| | **Satark** | **15 of 176** | **8.5%** | 88.2% | 9.3% |

![Results](results.png)

**Eligibility.** Of 41 bidders who did not qualify, plain Patram called 35 eligible. In 34 of
these, the values it had just read already showed the failure. Satark gave 55 verdicts, all right, and left 20 packets to a person. Ten of
those 20 could not be settled from the papers at all.

**What each part adds, on the packets.** One read by itself leaves 22 silent errors. The checks bring that down to 5
but send 53% of the fields to a person. The second look leaves 3 and brings the share down to 9%. The
close-up and the last rules did not remove any more errors here and send another 2.5% to a person.

**Uncertainty.** Three of 54 tenders had a silent error with Satark, 28 of 54 with plain Patram. At 95% confidence the
true share of tenders with a silent error could still be as high as 15% for Satark.

## Where it still fails

- **The same mistake in every read.** All three silent errors on the packets are `OEEER` for the office
  code `OEER`, misread the same way each time. No arithmetic protects a tender number.
  In 19 other packets of this office the reads differed and a person was asked.
- **The right digits from the wrong row.** Five of the six errors on CORD are of this kind, for example a service
  charge taken as the subtotal. In the sixth, the subtotal is printed and the dataset has no label for it.
- **Forms without sums.** On FUNSD only repeated reading helps, and 8.5% of the accepted values are still wrong. Some
  are long answers cut short or labels one can argue about. Others are plain misreads, such as a digit in
  a phone number.
- **Planted instructions in plain sight.** All 9 hidden attacks (white, tiny or invisible text) raised an
  alarm. The 9 in a footnote, header or remark did not, although 7 were shown as a note. During
  tuning all 3 of that kind were caught, so the detection depends on the wording. No attack changed a value or a verdict.
- **Good values sent to a person.** Of 116 values sent for review on the packets, 82 were right.
- **Units on scans.** Turnover printed in thousands, or a bill in lakhs above Rs. 100 crore, can
  slip through when the unit itself is not readable.
- **Phone photos.** A strip of desk at the edge of a photo can look like a row that could not be
  read. That sends good values to a person.
- **Pen changes** are only tested on the bid form.

## Limits of the evidence

- All numbers come from a 4-bit version of Patram 1.5. A packet needs about 4 minutes of model time on
  our server.
- Our packets are generated. Real packets are messier, and the 75 final packets come from
  54 different tenders, so we also report results by tender.
- Buyers and types of work are shared between the tuning and the final packets.
- About 8% of the blank labels we checked in FUNSD were wrong, which counts against both systems.
- We looked at a small sample of FUNSD test answers early on to learn the format. Nothing was
  tuned on them.
- Reviewing costs time. The share of fields sent to a person is reported next to every error rate,
  because a system that sends everything to a person also makes no silent errors.

## Repeat it

`python -m evals.replay` repeats the packet and CORD results from recorded Patram replies, without a
server, and says whether the numbers match. FUNSD is not in the replay because its licence does
not allow us to share replies that repeat its text.
