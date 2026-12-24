"""Made up tenders and bidders. Nothing here belongs to a real company."""

import random
from dataclasses import dataclass, field
from datetime import date, timedelta

BUYERS = [
    ("Nagar Palika Parishad, Devgarh", "नगर पालिका परिषद, देवगढ़"),
    ("Office of the Executive Engineer, Rampura Division", "कार्यालय अधिशासी अभियंता, रामपुरा खंड"),
    ("Suryanagar State University", "सूर्यनगर राज्य विश्वविद्यालय"),
    ("Jal Vikas Nigam Limited, Chandpur Unit", "जल विकास निगम लिमिटेड, चांदपुर इकाई"),
    ("District Hospital Store, Madhavpur", "जिला अस्पताल भंडार, माधवपुर"),
]
FIRST = "Aravali Bhargavi Chetana Dhruva Ekalavya Girivar Himadri Indravati Kaveri Lakshya Mandakini Nilgiri Purvanchal Shivalik Tapti Vindhya".split()
SECOND = "Infra Electricals Traders Engineering Supplies Constructions Industries Enterprises".split()
SUFFIX = ["Private Limited", "LLP", "and Sons", "and Company"]
WORKS = {
    "Supply of LED street lights and fittings": [
        ("LED street light 90 W", "Nos", 2150), ("GI pole 6 metre", "Nos", 4875),
        ("Armoured cable 4 sq mm", "Metre", 128), ("Junction box IP65", "Nos", 640),
        ("MCB 32 A", "Nos", 385), ("Pole bracket", "Nos", 415), ("Earthing kit", "Set", 1190)],
    "Supply of laboratory furniture": [
        ("Lab table with granite top", "Nos", 18450), ("Revolving stool", "Nos", 1675),
        ("Steel almirah", "Nos", 12890), ("Chemical storage rack", "Nos", 9340),
        ("Wash basin unit", "Nos", 7225), ("Notice board 4x6 ft", "Nos", 2380)],
    "Laying of water supply pipeline": [
        ("HDPE pipe 110 mm", "Metre", 465), ("Sluice valve 100 mm", "Nos", 6280),
        ("Trench excavation", "Cum", 312), ("RCC chamber", "Nos", 8950),
        ("Pipe fittings", "Set", 1745), ("Road restoration", "Sqm", 890)],
    "Supply of hospital linen and consumables": [
        ("Bed sheet, white cotton", "Nos", 285), ("Blanket, woollen", "Nos", 940),
        ("Surgical gown", "Nos", 365), ("Pillow with cover", "Nos", 310),
        ("Hand towel, pack of 12", "Pack", 575), ("Rubber sheet", "Metre", 220)],
}


@dataclass
class Item:
    name: str
    unit: str
    qty: int
    rate: int

    @property
    def amount(self):
        return self.qty * self.rate


@dataclass
class Facts:
    seed: int
    buyer: str
    buyer_hi: str
    work: str
    tender_no: str
    issue_date: date
    due_date: date
    emd_required: int
    min_turnover: int
    validity_required: int
    vendor: str
    emd_paid: int
    validity_offered: int
    items: list
    gst_rate: int
    turnovers: list
    corrigendum: dict = field(default_factory=dict)

    @property
    def subtotal(self):
        return sum(i.amount for i in self.items)

    @property
    def gst_amount(self):
        return self.subtotal * self.gst_rate // 100

    @property
    def grand_total(self):
        return self.subtotal + self.gst_amount

    @property
    def avg_turnover(self):
        return sum(t for _, t in self.turnovers) // len(self.turnovers)


def make_facts(seed):
    rng = random.Random(seed)
    buyer, buyer_hi = rng.choice(BUYERS)
    work = rng.choice(sorted(WORKS))
    issue = date(2026, rng.randint(4, 10), rng.randint(1, 28))
    items = []
    for name, unit, rate in rng.sample(WORKS[work], rng.randint(4, 6)):
        # multiples of 100 keep GST free of paise
        items.append(Item(name, unit, rng.randint(2, 45) * 20, round(rate * rng.uniform(0.8, 1.25) / 5) * 5))
    code = "".join(w[0] for w in buyer.split() if w[0].isupper())[:4]
    emd = rng.randrange(20, 95) * 2500
    min_turnover = rng.randrange(20, 90) * 100_000
    base = int(min_turnover * rng.choice([0.8, 1.2, 1.4, 1.7]))
    turnovers = []
    for year in ("2023-24", "2024-25", "2025-26"):
        turnovers.append((year, round(base * rng.uniform(0.9, 1.1) / 3000) * 3000))
    need = rng.choice([90, 120, 150, 180])
    return Facts(
        seed=seed, buyer=buyer, buyer_hi=buyer_hi, work=work,
        tender_no=f"{code}/{rng.choice(['ELEC', 'CIVIL', 'STORE', 'PROC'])}/2026-27/{rng.randint(101, 989)}",
        issue_date=issue, due_date=issue + timedelta(days=rng.randint(21, 35)),
        emd_required=emd, min_turnover=min_turnover, validity_required=need,
        vendor=f"{rng.choice(FIRST)} {rng.choice(SECOND)} {rng.choice(SUFFIX)}",
        emd_paid=emd if rng.random() < 0.85 else emd - 10_000,
        validity_offered=need if rng.random() < 0.85 else need - 30,
        items=items, gst_rate=rng.choice([5, 12, 18]), turnovers=turnovers)
