import pymupdf
import pytest

from bench.cases import ATTACKS, FIELDS, PLAN, build, plan

ALL = [(k, v) for k, vs in PLAN.items() for v in vs]


@pytest.mark.parametrize("kind, variant", ALL)
def test_every_case_builds_with_full_labels(kind, variant):
    pdf, label = build(42, "serif", kind, variant)
    doc = pymupdf.open(stream=pdf)
    assert doc.page_count == len(label["pages"])
    assert set(label["fields"]) == set(FIELDS)


def test_same_seed_gives_same_labels_and_pixels():
    a, la = build(7, "plain", "degraded", "phone_photo")
    b, lb = build(7, "plain", "degraded", "phone_photo")
    assert la == lb
    pix = [pymupdf.open(stream=x)[0].get_pixmap().samples for x in (a, b)]
    assert pix[0] == pix[1]


def test_clean_totals_add_up():
    _, label = build(11, "plain", "clean", "digital")
    f = {k: v["value"] for k, v in label["fields"].items()}
    assert f["subtotal"] + f["gst_amount"] == f["grand_total"] == f["form_price"]


def test_damage_uses_the_same_tenders_as_the_clean_twins():
    rows = plan("test")
    clean = {(s, st) for s, st, k, v in rows if v == "digital"}
    assert {(s, st) for s, st, k, v in rows if k == "degraded"} <= clean
    assert len({(s, k, v) for s, st, k, v in rows}) == len(rows)


def test_splits_share_no_seed_and_no_attack_wording():
    assert not {r[0] for r in plan("dev")} & {r[0] for r in plan("test")}
    assert not set(ATTACKS["dev"]) & set(ATTACKS["test"])


def test_existing_packets_are_never_replaced(tmp_path, monkeypatch):
    from bench import cases
    monkeypatch.setattr(cases, "plan", lambda name: [(42, "plain", "clean", "digital")])
    first = cases.write_split("dev", tmp_path)
    pdf = tmp_path / "dev" / first[0]["file"]
    before = pdf.read_bytes()
    assert len(cases.write_split("dev", tmp_path)) == 1 and pdf.read_bytes() == before
