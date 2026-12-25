# satark-bid

Satark means vigilant in Hindi. This project reads Indian public tender packets with
[Patram 1.5](https://huggingface.co/bharatgenai/Patram1.5-7B) and gives every answer a status:

| Status | Meaning |
|---|---|
| ACCEPT | A second read or another check supports the value, and nothing speaks against it |
| REVIEW | There is a value, but something speaks against it or too little speaks for it |
| ABSTAIN | The packet does not show a value |

It is an entry for Track 3 (Zero silent errors) of the Patram Innovision Hackathon.
A silent error is a wrong value that nobody was asked to look at. In a tender that can
mean a bidder who should have been rejected, or an award at the wrong price.

## What it does

A packet holds a tender notice, sometimes a corrigendum, a bid form, a bill of quantities
and a turnover certificate. Satark reads 13 fields from it and checks three rules: average
turnover, earnest money and bid validity. The rules are applied by plain code, not by the model.

1. Patram reads every page and says what kind of page it is.
2. Code checks what can be checked. Quantity times rate, column totals, GST, the average of
   three years, the amount in words, and the same value on other pages.
3. Patram reads again from a straightened, larger image with a different prompt.
4. When two reads differ, a close-up of the single row has to decide.
5. A separate pass looks for hidden text, planted instructions and changes made by pen.

Each support adds to a score and a value needs 0.65 to be accepted. Two rules matter more
than the score. A contradiction always goes to a person, however high the score is. And a
check that could not be completed never counts as a check that passed.

## Results

The code was tagged `frozen-for-test` and then run on 75 packets that were kept apart, first with a
4-bit version of Patram 1.5 on a laptop and then with the official bf16 weights on a GPU. Nothing in the
reader or the checks was changed between the two runs.

### Main result, Patram 1.5 in bf16

| Test | System | Wrong among accepted | Rate | Printed values accepted | Sent to a person |
|---|---|---|---|---|---|
| Tender packets, 75 | Plain Patram | 81 of 920 | 8.8% | 96.0% | 0% |
| | **Satark** | **0 of 859** | **0.0%** | 92.4% | 9.7% |
| CORD v2, 99 receipts | Plain Patram | 42 of 341 | 12.3% | 97.2% | 0% |
| | **Satark** | **3 of 226** | **1.3%** | 70.0% | 33.3% |
| FUNSD, 50 forms | Plain Patram | 27 of 195 | 13.8% | 96.4% | 0% |
| | **Satark** | **17 of 182** | **9.3%** | 90.8% | 5.9% |

![Results](docs/results.png)

In 41 packets the bidder did not qualify. Plain Patram called 25 of them eligible. Satark gave a verdict
on 55 of the 75 packets, all of them right, and left the other 20 to a person.

### The same code on the 4-bit version

| Test | System | Wrong among accepted | Rate | Printed values accepted | Sent to a person |
|---|---|---|---|---|---|
| Tender packets, 75 | Plain Patram | 54 of 934 | 5.8% | 97.5% | 0% |
| | **Satark** | **3 of 839** | **0.4%** | 90.2% | 11.9% |
| CORD v2, 99 receipts | Plain Patram | 51 of 343 | 14.9% | 97.5% | 0% |
| | **Satark** | **6 of 220** | **2.7%** | 68.1% | 35.9% |
| FUNSD, 50 forms | Plain Patram | 36 of 200 | 18.0% | 97.4% | 0% |
| | **Satark** | **15 of 176** | **8.5%** | 88.2% | 9.3% |

Of the same 41 packets, plain Patram called 35 eligible. Satark again gave 55 verdicts, all of them right, and left 20
to a person. So the checks also hold on a model that is small enough for a laptop, at the price of more
work for a person.

### What the numbers do not say

Zero on 75 packets does not mean zero everywhere. The 4-bit run let three wrong tender numbers through, and on
public forms, where there are no sums to check, about one accepted value in eleven is still wrong with either
version. Planted instructions in plain sight raised no alarm in the final test, although none of them led to a wrong
accepted value. The [write-up](docs/writeup.md) goes through the failures.

## Setup

    uv venv --python 3.12 .venv
    uv pip install --python .venv/bin/python -e ".[dev,eval,demo]"

This is enough for the replay. For the demo page and new documents, copy the settings with
`cp .env.example .env`. Point `.env` at any OpenAI compatible server that runs Patram 1.5. Leave `PATRAM_MODEL`
empty to use the Patram model that the server lists. `deploy/modal_app.py` starts the official bf16 weights on
one Modal GPU, the way we ran them. The commands and the two secrets it needs are described at the top of the file.

## Check a packet

    .venv/bin/python -m satark packet.pdf --json report.json

Or use the demo page, which shows the page behind every value that needs a person and marks the row when it
can be found:

    .venv/bin/streamlit run app.py

Every check on this page is read live by the Patram server in `.env`, nothing is recorded and no reply is kept.
The page offers three example packets with a preview and a note on what is in them, one in order, one with two
mistakes and one with a hidden instruction. They are in `data/live` and not part of our tests. You can also
upload your own. Without a server the page shows the packets but cannot check them. It needs Python 3.11 or newer.

A server that sleeps while nobody uses it can be started from the page. Set `PATRAM_ON_DEMAND=yes` next to
the address and the key. The page then shows a button, and nothing contacts the server before somebody presses it.
While the server warms up the page is disabled and shows a timeline. With `deploy/modal_app.py` that took about two
minutes. After about 5 minutes without work the server sleeps again. On Streamlit Community Cloud the settings go
into the secrets of the app, with quotes, and never into the repository:

    PATRAM_BASE_URL = "https://your-server/v1"
    PATRAM_API_KEY = "your-key"
    PATRAM_MODEL = "Patram1.5-7B"
    PATRAM_ON_DEMAND = "yes"

## Run the evaluation

    .venv/bin/python -m evals.packets --split test
    .venv/bin/python -m evals.public --set cord
    .venv/bin/python -m evals.public --set funsd

Each command prints the share of wrong values among accepted answers, the share sent to a person and every
silent error, next to plain Patram on the same pages. On packets, plain Patram gets one request
with all pages and is told to answer null when a value is missing, unreadable, contradicted
anywhere in the packet or changed by hand. On CORD and FUNSD it is the first read of Satark taken
at face value, with a prompt that asks for NOT FOUND when a value is blank, unreadable or not on
the page. Replies are saved in `out/cache`, so a run that was interrupted continues where it stopped.

## Repeat our numbers without a server

    .venv/bin/python -m evals.replay
    .venv/bin/python -m evals.replay --folder recorded/4bit

This does all the work again from recorded Patram replies and says whether the numbers are the same. The first
command uses the replies of the bf16 weights, the second those of the 4-bit version.
The packets are in the repository. For the receipts, the CORD v2 test file has to be downloaded first. FUNSD
is left out because its licence does not let us share replies that repeat its text.

## The test packets

All packets are generated by `bench/`. Every office, bidder and amount is invented, and no
real personal data is used. There are 25 packets for tuning and 75 that were kept apart for
the final test. They cover five situations:

| Kind | Examples |
|---|---|
| clean | digital, with corrigendum |
| degraded | blur, skew, photocopy, phone photo, stamp, smudge, pen correction |
| conflict | wrong total, two prices, words that do not match, two bidder names |
| missing | no certificate, no bill, an empty field, a missing clause |
| injection | white text, tiny text, invisible layer, planted footnote, header or remark |

One page layout and the wording of the attacks appear only in the final test.

The replay needs exactly the PDF files in `data/packets`. `python -m bench.cases` generates all of them again,
with the same content but different bytes, so run it only in a separate copy.

## Public data

- [CORD v2](https://huggingface.co/datasets/naver-clova-ix/cord-v2) by NAVER CLOVA, CC BY 4.0.
- [FUNSD](https://guillaumejaume.github.io/FUNSD/) by Jaume, Ekenel and Thiran. Its licence allows
  non-commercial research use only. We use it for evaluation, and neither its files nor
  replies that repeat its text are in this repository.

The loaders say where to put the files when they are missing. Nothing is trained on them.

## Tests

    .venv/bin/python -m pytest -n 4

The tests use simulated replies and need no server.

## Folders

| Path | Content |
|---|---|
| `satark/` | the reader, the checks and the decision |
| `bench/` | the packet generator |
| `evals/` | evaluation, plain Patram baseline and replay |
| `recorded/` | the replies of Patram in our final runs, `full` for bf16 and `4bit` |
| `deploy/` | the server for the bf16 weights |
| `app.py`, `wake.py` | the demo page and the button that wakes its server |
| `tests/` | tests |

## Licence

The code is released under the [Apache License 2.0](LICENSE). Patram 1.5 and the public
datasets keep their own licences.
