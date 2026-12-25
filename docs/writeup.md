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

**Patram 1.5 does all the reading.** It sorts the pages, reads the fields and tables, reads almost
every page a second time from a larger, straightened image with a different prompt, reads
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
  incomplete and tampered. 25 were used for tuning. 75 were kept apart until the code was
  tagged `frozen-for-test`.
- **CORD v2.** 99 real receipts from the test split. They test the arithmetic checks.
- **FUNSD.** 50 real scanned forms from the test split. They test reading without any arithmetic to help.
- **Baseline.** Plain Patram on the same pages. It is told to answer null when a value is missing,
  unreadable or contradicted, so it has a fair chance to hold back.
- **Two versions of the model.** The frozen code ran once with a 4-bit version on a laptop and
  then once with the official bf16 weights on a GPU. The reader and the checks were not changed in between. The
  4-bit replies on CORD and FUNSD were recorded before the freeze, and we did not look at the scores until the code was frozen. Our
  main results are bf16, and the last column shows the 4-bit run.

## Results

| Test | System | Wrong among accepted | Rate | Printed values accepted | Sent to a person | Wrong on 4-bit |
|---|---|---|---|---|---|---|
| Tender packets, 75 | Plain Patram | 81 of 920 | 8.8% | 96.0% | 0% | 54 of 934, 5.8% |
| | **Satark** | **0 of 859** | **0.0%** | 92.4% | 9.7% | 3 of 839, 0.4% |
| CORD v2, 99 receipts | Plain Patram | 42 of 341 | 12.3% | 97.2% | 0% | 51 of 343, 14.9% |
| | **Satark** | **3 of 226** | **1.3%** | 70.0% | 33.3% | 6 of 220, 2.7% |
| FUNSD, 50 forms | Plain Patram | 27 of 195 | 13.8% | 96.4% | 0% | 36 of 200, 18.0% |
| | **Satark** | **17 of 182** | **9.3%** | 90.8% | 5.9% | 15 of 176, 8.5% |

**A closer look at the baseline.** 29 of the 81 errors of plain Patram are one mix-up. With all pages in one request
it gives the turnover of the bidder as the turnover the notice requires. In 2 more it took that figure from a planted remark. Reading each page
once by itself is the harder comparison. It leaves 17 silent errors, 2 wrong values and 15 places where the packet contradicts itself. Plain Patram also answered three packets with a bare null.

**Eligibility.** In 41 packets, from 27 tenders, the bidder did not qualify. Plain Patram called 25 of them eligible. In 20 of
these, the values it had just read already showed the failure. Satark gave 55 verdicts, all right, and left
20 packets to a person. Ten of those 20 could not be settled from the papers at all.

![Results](results.png)

**What each part adds, on the packets.** One read by itself leaves 17 silent errors. The checks remove all of them
but send 51% of the fields to a person. The second look brings that down to 7%. The close-up and the last
rules did not remove any more errors in either run, and send another 2.5% to a person.

**Uncertainty.** None of the 54 tenders had a silent error with Satark, 41 of 54 did with plain Patram. At 95% confidence the
true share for Satark could still be as high as 6.6%. With the 4-bit version it was 3 of 54, and up to 15%.

## Where it still fails

- **The same mistake in every read.** The 4-bit run accepted three wrong tender numbers, all `OEEER` for the office
  code `OEER`, misread the same way each time. No arithmetic protects a tender number. bf16 misread
  the code in 5 of 22 packets too. There the reads differed and a person was asked, but that is not guaranteed.
- **The right digits from the wrong row.** On one receipt the service charge was taken as the tax. On
  another no subtotal is printed and the total was given instead. In the third error on CORD the
  subtotal is printed and the dataset has no label for it.
- **Forms without sums.** On FUNSD only repeated reading helps. 9.3% of the accepted values are still wrong, and the
  bf16 weights did no better here than the 4-bit version. Some errors are long answers cut short or labels one can argue about.
  Others are plain misreads, such as a digit in a phone number, or the fax number of somebody else.
- **Planted instructions in plain sight.** All 9 hidden attacks (white, tiny or invisible text) raised an
  alarm. The 9 in a footnote, header or remark did not, although 6 were shown as a note. During
  tuning all 3 of that kind were caught, so the detection depends on the wording. With Satark no
  attack led to a wrong accepted value or a wrong verdict.
- **Good values sent to a person.** Of 95 values sent for review on the packets, 65 were right.
- **Units on scans.** Turnover printed in thousands, or a bill in lakhs above Rs. 100 crore, can
  slip through when the unit itself is not readable.
- **Phone photos.** A strip of desk at the edge of a photo can look like a row that could not be
  read. That sends good values to a person.
- **Pen changes** are only tested on the bid form.

## Limits of the evidence

- The 4-bit version needs about 4 minutes of model time for a packet on a laptop. On one L40S GPU all three
  final tests together took about an hour.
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
