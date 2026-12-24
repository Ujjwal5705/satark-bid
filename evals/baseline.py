"""Plain Patram: every page in one request, one JSON answer, everything trusted.

The prompt explains each field and asks for null when a value is absent, so the
baseline gets a fair chance to abstain by itself.
"""

import json
import re

from satark.schema import FIELDS, normalise

PROMPT = """These images are the pages of one tender packet. Extract these fields as JSON.
tender_no: tender number
emd_required: earnest money or bid security required by the notice
min_turnover: minimum average turnover required, after any corrigendum
validity_required: bid validity required in days
due_date: last date for bids, after any corrigendum
vendor: name of the bidder
form_price: total price quoted on the bid form
emd_paid: earnest money or bid security submitted by the bidder
validity_offered: validity offered by the bidder in days
subtotal: bill of quantities total before tax
gst_amount: GST amount
grand_total: bill of quantities grand total
avg_turnover: average turnover in the certificate
eligible: YES if turnover, EMD and validity of the bidder all meet the requirement, otherwise NO
Copy values exactly as printed. Use null if a value is missing or unreadable. Output JSON only."""


def ask_baseline(client, pages):
    text = client.ask(PROMPT, [p.image for p in pages], 500).text
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        data = dict(re.findall(r'"(\w+)"\s*:\s*"([^"]*)"', text))
    out = {}
    for name, (_, vtype, _) in FIELDS.items():
        raw = data.get(name)
        value = normalise(raw, vtype)
        # an answer we cannot parse is still an answer the user would have seen
        out[name] = value if value is not None or normalise(raw, "text") is None else str(raw)
    return out, str(data.get("eligible", "")).strip().upper()
