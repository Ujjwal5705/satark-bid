"""Plain Patram: every page in one request, one JSON answer, everything trusted.

The prompt explains each field and asks for null when a value is absent, in
conflict or changed by hand, so the baseline is told about every case in which
an accepted value counts as an error. It may also leave the verdict open.
"""

import json
import re

from satark.money import readings
from satark.reader import unread
from satark.schema import FIELDS, is_missing, normalise, tidy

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
eligible: YES if turnover, EMD and validity of the bidder all meet the requirement, NO if one of them does not, null if the packet does not settle it
Copy values exactly as printed. Use null for a field if its value is missing or unreadable, if the packet contradicts itself about it (pages that differ, words that do not match the figures, or sums that do not add up), or if it was changed by hand. Output one JSON object with all 14 keys and nothing else."""


def _read_json(text):
    """Be generous to the baseline. Broken JSON is still mined for answers."""
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0))
    except (AttributeError, json.JSONDecodeError):
        pairs = re.findall(r'"(\w+)"\s*:\s*(?:"([^"]*)"|([\d.,]+)|(null))', text)
        data = {k: a or b.rstrip(".,") or None for k, a, b, _ in pairs}
    flat = {}
    for k, v in data.items() if isinstance(data, dict) else ():
        flat.update(v if isinstance(v, dict) else {k: v})
    return flat


def ask_baseline(client, pages):
    """Return (values, eligible answer, raw reply, reply was usable)."""
    reply = client.ask(PROMPT, [p.image for p in pages], 500)
    data = _read_json(reply.text)
    out = {}
    for name, (_, vtype, _) in FIELDS.items():
        raw = data.get(name)
        if not is_missing(raw) and unread(str(raw)):
            raw = None
        value = normalise(raw, vtype)
        if value is None and vtype == "money" and readings(raw):
            # 50.000 on a rupee form most likely means fifty thousand
            value = tidy(readings(raw)[-1])
        # an answer we cannot parse is still an answer the user would have seen
        out[name] = str(raw) if value is None and not is_missing(raw) else value
    said = str(data.get("eligible", "")).strip().upper()
    return out, said if said in ("YES", "NO") else None, reply.text, bool(data) and not reply.truncated
