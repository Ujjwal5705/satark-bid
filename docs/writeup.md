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

To be added after the final run.

## Where it still fails

- **The same mistake in every read.** If Patram misreads a letter in the same way each time and
  nothing on the page can contradict it, Satark accepts it. Tender numbers and names are the most exposed,
  because no arithmetic protects them.
- **Units on scans.** Turnover printed in thousands, or a bill in lakhs above Rs. 100 crore, can
  slip through when the unit itself is not readable.
- **Phone photos.** A strip of desk at the edge of a photo can look like a row that could not be
  read. That sends good values to a person.
- **Pen changes** are only tested on the bid form.

## Limits of the evidence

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
