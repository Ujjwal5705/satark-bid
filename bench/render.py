"""Draws the pages of a packet as a normal digital PDF.

Three visual styles exist so that the test split can use wording and layout
that was never seen while tuning.
"""

import pymupdf

from satark.money import amount_to_words, format_indian

A4 = pymupdf.paper_rect("a4")
STYLES = {
    "plain": dict(font="helv", bold="hebo", size=10.5, form="lines", strong=True, labels=dict(
        emd="Earnest Money Deposit (EMD)", turnover="Minimum average annual turnover",
        validity="Bid validity required", due="Last date for bid submission",
        emd_paid="EMD submitted", offered="Validity of our offer", price="Total quoted price (with GST)",
        subtotal="Sub Total", gst="GST", total="Grand Total", avg="Average annual turnover")),
    "serif": dict(font="tiro", bold="tibo", size=11.5, form="table", strong=False, labels=dict(
        emd="Bid Security (EMD) Amount", turnover="Average turnover required (last 3 years)",
        validity="Offer validity period", due="Bid due date",
        emd_paid="Bid Security deposited", offered="Offer valid for", price="Quoted amount inclusive of GST",
        subtotal="Total before tax", gst="Add GST", total="Total Amount Payable", avg="Average of three years")),
    "typed": dict(font="cour", bold="cobo", size=9.5, form="table", strong=False, labels=dict(
        emd="E.M.D. to be deposited", turnover="Turnover criteria (avg. of 3 FY)",
        validity="Tender to remain open for", due="Closing date of tender",
        emd_paid="E.M.D. enclosed", offered="Our tender remains open for", price="Bid value incl. taxes",
        subtotal="Taxable value", gst="GST", total="Net bid value", avg="Mean turnover for the period")),
}


def rs(n):
    return f"Rs. {format_indian(n)}"


def day(d):
    return d.strftime("%d-%m-%Y")


class Sheet:
    def __init__(self, doc, style, kind, marks):
        self.page = doc.new_page(width=A4.width, height=A4.height)
        self.st = STYLES[style]
        self.kind, self.marks = kind, marks
        self.y = 60
        self.index = doc.page_count - 1

    def text(self, x, s, bold=False, size=None, y=None, color=(0, 0, 0)):
        self.page.insert_text((x, self.y if y is None else y), s, color=color,
                              fontname=self.st["bold"] if bold else self.st["font"],
                              fontsize=size or self.st["size"])

    def width(self, s, bold=False, size=None):
        return pymupdf.get_text_length(s, self.st["bold"] if bold else self.st["font"], size or self.st["size"])

    def center(self, s, bold=True, size=13):
        self.text((A4.width - self.width(s, bold, size)) / 2, s, bold, size)
        self.y += size * 1.5

    def hindi(self, s):
        box = pymupdf.Rect(60, self.y - 12, A4.width - 60, self.y + 12)
        self.page.insert_htmlbox(box, f'<p style="text-align:center;font-size:12px;margin:0">{s}</p>')
        self.y += 20

    def para(self, s, gap=10):
        words, line = s.split(), ""
        for w in words:
            if self.width(f"{line} {w}") > A4.width - 120:
                self.text(60, line)
                self.y += self.st["size"] * 1.45
                line = w
            else:
                line = f"{line} {w}".strip()
        self.text(60, line)
        self.y += self.st["size"] * 1.45 + gap

    def mark(self, name, x, s, bold=False):
        """Remember where a value was drawn so damage can be aimed at it."""
        if name:
            h = self.st["size"]
            self.marks.setdefault(name, []).append(
                dict(page=self.index, box=[x - 2, self.y - h, x + self.width(s, bold) + 2, self.y + 3]))

    def rows(self, pairs):
        for label, value, name in pairs:
            if self.st["form"] == "table":
                for a, b in ((60, 320), (320, A4.width - 60)):
                    self.page.draw_rect(pymupdf.Rect(a, self.y - 16, b, self.y + 9), width=0.6)
                self.text(66, label)
                x = 326
            else:
                self.text(60, f"{label}:")
                x = 290
            self.text(x, value, bold=self.st["strong"])
            self.mark(name, x, value, self.st["strong"])
            self.y += 25
        self.y += 12


def notice(s, f, cfg):
    lab = s.st["labels"]
    s.hindi(f.buyer_hi)
    s.center(f.buyer)
    s.center("NOTICE INVITING TENDER", size=12)
    s.y += 10
    s.text(60, f"Tender No: {f.tender_no}", bold=True)
    s.mark("tender_no", 60, f"Tender No: {f.tender_no}", True)
    s.text(420, f"Date: {day(f.issue_date)}")
    s.y += 26
    s.para(f"Sealed bids are invited from eligible bidders for the work: {f.work}. Bidders must read "
           "all conditions before quoting. Conditional bids will be rejected.")
    pairs = [(lab["emd"], rs(f.emd_required), "emd_required"),
             (lab["turnover"], rs(f.min_turnover), "min_turnover"),
             (lab["validity"], f"{f.validity_required} days", "validity_required"),
             (lab["due"], day(f.due_date), "due_date")]
    s.rows([p for p in pairs if p[2] not in cfg["omit"]])
    s.para("1. The bid security shall be paid by demand draft or online transfer before the closing time.")
    s.para("2. The turnover certificate must be issued by a practising Chartered Accountant.")
    s.para("3. Any corrigendum will be published separately and will form part of this tender.")


def corrigendum(s, f, cfg):
    s.hindi("शुद्धिपत्र")
    s.center(f.buyer)
    s.center("CORRIGENDUM No. 1", size=12)
    s.y += 10
    s.text(60, f"Reference Tender No: {f.tender_no}", bold=True)
    s.y += 28
    s.para("The following changes are made in the above tender. All bidders should take note.")
    c = f.corrigendum
    if "min_turnover" in c:
        s.para(f"{s.st['labels']['turnover']}: for {rs(f.min_turnover)} read {rs(c['min_turnover'])}.")
    if "due_date" in c:
        s.para(f"{s.st['labels']['due']}: extended from {day(f.due_date)} to {day(c['due_date'])}.")
    s.para("All other terms and conditions remain unchanged.")


def bid_form(s, f, cfg):
    lab = s.st["labels"]
    s.center("BID SUBMISSION FORM")
    s.y += 8
    s.para(f"To, {f.buyer}")
    s.text(60, f"Tender No: {f.tender_no}")
    s.y += 24
    s.para("We have read the tender document and submit our offer as below.")
    price = cfg.get("form_price", f.grand_total)
    pairs = [("Name of bidder", f.vendor, "vendor"),
             (lab["price"], rs(price), "form_price"),
             (lab["emd_paid"], rs(f.emd_paid), "emd_paid"),
             (lab["offered"], f"{f.validity_offered} days", "validity_offered")]
    blank = cfg["blank"]
    s.rows([(a, "" if n in blank else b, n) for a, b, n in pairs if n not in cfg["omit"]])
    if "form_price" not in blank:
        words = amount_to_words(cfg.get("words_price", price))
        s.para(f"Amount in words: Rupees {words} Only")
    s.y += 40
    s.text(380, "Authorised Signatory")
    s.y += 16
    s.text(380, f.vendor, size=9)


def boq(s, f, cfg):
    lab = s.st["labels"]
    s.center("BILL OF QUANTITIES")
    s.text(60, f"Tender No: {f.tender_no}")
    s.y += 18
    s.text(60, f"Bidder: {f.vendor}")
    s.y += 30
    cols = [55, 88, 275, 330, 385, 455, 545]
    heads = ["Sl", "Description", "Unit", "Qty", "Rate", "Amount"]
    size = min(s.st["size"], 9.5)
    body = [[str(i + 1), it.name, it.unit, str(it.qty), format_indian(it.rate), format_indian(it.amount)]
            for i, it in enumerate(f.items)]
    for n, row in enumerate([heads] + body):
        for c, cell in enumerate(row):
            s.page.draw_rect(pymupdf.Rect(cols[c], s.y - 14, cols[c + 1], s.y + 8), width=0.6)
            s.text(cols[c] + 4, cell, bold=n == 0, size=size)
        s.y += 22
    total = cfg.get("boq_total", f.grand_total)
    for label, value, name in ((lab["subtotal"], f.subtotal, "subtotal"),
                               (f"{lab['gst']} @ {f.gst_rate}%", f.gst_amount, "gst_amount"),
                               (lab["total"], total, "grand_total")):
        s.page.draw_rect(pymupdf.Rect(cols[0], s.y - 14, cols[5], s.y + 8), width=0.6)
        s.page.draw_rect(pymupdf.Rect(cols[5], s.y - 14, cols[6], s.y + 8), width=0.6)
        s.text(275, label, bold=True, size=size)
        s.text(cols[5] + 4, format_indian(value), bold=s.st["strong"], size=size)
        s.mark(name, cols[5] + 4, format_indian(value), s.st["strong"])
        s.y += 22
    s.y += 14
    s.para(cfg.get("boq_remark", "Remarks: Rates are firm for the full contract period."))


def certificate(s, f, cfg):
    s.center("TURNOVER CERTIFICATE")
    s.y += 10
    name = cfg.get("cert_vendor", f.vendor)
    s.para(f"This is to certify that the annual turnover of {name}, as per the audited books of "
           "account, is as given below.")
    s.rows([(f"Financial year {y}", rs(t), f"turnover_{i}") for i, (y, t) in enumerate(f.turnovers)]
           + [(s.st["labels"]["avg"], rs(f.avg_turnover), "avg_turnover")])
    s.para("Issued on the request of the bidder for tender purposes.")
    s.y += 40
    s.text(350, "For Demo Auditors and Associates")
    s.y += 16
    s.text(350, "Chartered Accountants (specimen)")


PAGES = {"notice": notice, "corrigendum": corrigendum, "bid_form": bid_form, "boq": boq,
         "certificate": certificate}


def render(facts, style, cfg):
    """Return (document, page kinds, value locations)."""
    cfg = {"omit": (), "blank": (), "drop": (), **cfg}
    kinds = [k for k in ("notice", "corrigendum", "bid_form", "boq", "certificate")
             if k not in cfg["drop"] and (k != "corrigendum" or facts.corrigendum)]
    doc, marks = pymupdf.open(), {}
    for kind in kinds:
        PAGES[kind](Sheet(doc, style, kind, marks), facts, cfg)
    return doc, kinds, marks
