from evals.baseline import _read_json
from evals.metrics import interval, packets_with_errors, summarise, trade_off, true_verdict, verdict_scores
from satark.engine import RULES


def row(kind, value, status, truth=100, score=0.7, packet="a"):
    return {"gold": {"kind": kind, "value": truth, "name": "emd_paid"}, "value": value, "status": status,
            "score": score, "clear": True, "packet": packet}


def test_silent_errors_cover_wrong_missing_and_contradicted_values():
    s = summarise([
        row("answer", 100, "ACCEPT"), row("answer", 10, "ACCEPT"), row("missing", 5, "ACCEPT", None),
        row("conflict", 100, "ACCEPT"), row("obscured", 100, "ACCEPT"),
        row("answer", 10, "REVIEW"), row("missing", None, "ABSTAIN", None)])
    assert s["accepted"] == 5 and s["silent_errors"] == 3
    assert s["abstained_when_missing"] == 0.5


def test_trade_off_gets_stricter_with_the_threshold():
    rows = [row("answer", 100, "ACCEPT", score=0.9), row("answer", 10, "ACCEPT", score=0.4)]
    curve = trade_off(rows)
    assert [c["coverage"] for c in curve] == [1.0, 0.5]
    assert [c["silent_errors"] for c in curve] == [1, 0]


def test_interval_contains_the_estimate():
    rows = [row("answer", 100 if i % 4 else 1, "ACCEPT", packet=str(i)) for i in range(40)]
    low, high = interval(rows, "silent_error_rate")
    assert low <= summarise(rows)["silent_error_rate"] <= high


def test_no_errors_still_leaves_an_honest_upper_bound():
    rows = [row("answer", 100, "ACCEPT", packet=str(i)) for i in range(30)]
    got = packets_with_errors(rows)
    assert got["with_silent_error"] == 0 and 0.10 < got["upper_bound_95"] < 0.13


def test_verdicts():
    good = {"kind": "answer", "value": 10}
    fields = {n: dict(good) for rule in RULES for n in rule[1:]}
    assert true_verdict(fields) == "YES"
    fields["avg_turnover"]["value"] = 5
    assert true_verdict(fields) == "NO"
    fields["avg_turnover"] = {"kind": "missing", "value": None}
    assert true_verdict(fields) is None
    assert verdict_scores([("YES", "YES"), ("NO", "YES"), (None, "YES"), ("NO", None)])["wrong"] == 2


def test_baseline_replies_are_read_generously():
    assert _read_json('{"bid": {"vendor": "A"}, "emd_paid": 500}') == {"vendor": "A", "emd_paid": 500}
    assert _read_json('```json\n{"vendor": "A B", "emd_paid": 500, "due_date": null, "sub')["vendor"] == "A B"
    assert _read_json("sorry") == {}


def test_damaged_copies_of_one_tender_count_once():
    from evals.metrics import packets_with_errors
    gold = {"kind": "answer", "value": 1, "name": "subtotal"}
    rows = [{"packet": f"p{i}", "tender": i // 4, "gold": gold, "value": 1, "status": "ACCEPT"} for i in range(8)]
    assert packets_with_errors(rows)["packets"] == 8
    by_tender = packets_with_errors(rows, "tender")
    assert by_tender["packets"] == 2 and by_tender["upper_bound_95"] > packets_with_errors(rows)["upper_bound_95"]


def test_the_baseline_gets_a_fair_reading():
    from types import SimpleNamespace
    from evals.baseline import ask_baseline

    def ask(text):
        client = SimpleNamespace(ask=lambda *a: SimpleNamespace(text=text, truncated=False))
        return ask_baseline(client, [])[0]
    assert ask('{"grand_total": "<illegible_complete></illegible_complete>"}')["grand_total"] is None
    assert ask('{"emd_paid": "Rs. 50.000"}')["emd_paid"] == 50000
    got = ask('{"emd_paid": 50,000, "subtotal": 1,45,000, "vendor": "A"}')
    assert (got["emd_paid"], got["subtotal"]) == (50000, 145000)
