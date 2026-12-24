import pymupdf
import pytest

from bench.cases import FIELDS, PLAN, build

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
