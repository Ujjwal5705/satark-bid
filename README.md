# satark-bid

Satark means vigilant in Hindi. This project reads Indian public tender packets
with Patram 1.5 and gives every answer a status: accept, send for review, or abstain.

Work in progress for the Patram Innovision Hackathon, Track 3 (Zero silent errors).

## Setup

    uv venv --python 3.12 .venv
    uv pip install --python .venv/bin/python -e ".[dev,eval]"
    cp .env.example .env

Then point `.env` at a server that runs Patram 1.5 and run the tests:

    .venv/bin/python -m pytest
