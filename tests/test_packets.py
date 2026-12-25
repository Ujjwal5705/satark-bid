import json

import pytest

from evals import baseline, packets
from satark.client import ModelError


class Dropped:
    """Answers every page except one, like a connection that is gone for a minute."""

    def __init__(self, client):
        self.asked = 0

    def classify(self, page):
        self.asked += 1
        if self.asked == 2:
            raise ModelError("connection lost")
        return "other"

    def scan(self, page):
        return {"hand": None, "message": None, "complete": True}

    def rows(self, page, most=80):
        return []

    def pen(self, page):
        return False

    changes = pen


def test_a_packet_with_a_lost_page_is_not_scored(monkeypatch, tmp_path):
    packets.write_split("dev", tmp_path)
    folder = tmp_path / "dev"
    lab = json.loads((folder / "labels.json").read_text())[0]
    monkeypatch.setattr(packets, "Reader", Dropped)
    monkeypatch.setattr(packets, "ask_baseline", lambda client, pages: pytest.fail("must stop before the baseline"))
    with pytest.raises(ModelError, match="run again"):
        packets.one_packet(lab, folder, None)


def test_plain_patram_is_told_to_answer_every_field():
    assert "Use null for a field if" in baseline.PROMPT and "all 14 keys" in baseline.PROMPT
