from evals.metrics import interval, summarise, trade_off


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
