import json

import httpx
import pytest

from evals import replay
from satark.client import CacheMiss, PatramClient


def report(silent=0, run=2):
    return {"plain": {"silent_errors": 3}, "satark": {"silent_errors": silent}, "packets_run": run,
            "packets_expected": 2, "rows": ["not part of the headline"]}


def live_client(folder):
    def serve(request):
        text = json.loads(request.content)["messages"][0]["content"][-1]["text"]
        chunk = {"choices": [{"delta": {"content": f"कुल {text}\u2028 1,000"}, "finish_reason": "stop"}]}
        return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
    return PatramClient("http://server/v1", "key", "patram", folder, transport=httpx.MockTransport(serve))


def test_a_recording_gives_the_same_replies_without_a_server(tmp_path):
    old = live_client(tmp_path / "cache")
    old.ask("from another run")
    client = live_client(tmp_path / "cache")
    first = [client.ask(q).text for q in ("one", "two")]
    path = replay.save("packets-dev", client, report(), tmp_path / "recorded")
    assert "another run" not in path.read_text() and "server" not in path.read_text()
    empty = tmp_path / "empty"
    empty.mkdir()
    again, numbers = replay.unpack(path, empty)
    assert [again.ask(q).text for q in ("one", "two")] == first and again.calls == 0
    assert numbers == replay.headline(report())
    with pytest.raises(CacheMiss):
        again.ask("from another run")


def test_an_unfinished_run_is_not_recorded(tmp_path):
    with pytest.raises(SystemExit):
        replay.save("packets-dev", live_client(tmp_path), report(run=1), tmp_path)


@pytest.mark.parametrize("silent, code", [(0, None), (1, 1)])
def test_the_replay_says_when_the_numbers_changed(tmp_path, monkeypatch, capsys, silent, code):
    replay.save("packets-dev", live_client(tmp_path), report(), tmp_path)
    monkeypatch.setattr(replay, "FOLDER", tmp_path)
    monkeypatch.setattr(replay, "evaluate", lambda name, client: (report(silent), lambda r: None))
    if code:
        with pytest.raises(SystemExit) as stop:
            replay.main([])
        assert stop.value.code == code and "DIFFERENT from the recorded run in satark" in capsys.readouterr().out
    else:
        replay.main([])
        assert "same numbers" in capsys.readouterr().out


def test_replies_on_funsd_are_never_saved():
    with pytest.raises(SystemExit):
        replay.main(["--save", "funsd-test"])


def test_a_change_in_any_printed_table_or_answer_is_noticed():
    old = {**report(), "steps": {"one read": 1}, "calls_fresh": 5}
    assert replay.headline(old) == replay.headline({**old, "calls_fresh": 0})
    assert replay.headline(old) != replay.headline({**old, "steps": {"one read": 2}})
    assert replay.headline(old) != replay.headline({**old, "rows": ["another answer"]})


def test_a_run_asked_for_by_name_may_not_be_skipped(tmp_path, monkeypatch):
    (tmp_path / "cord-test.jsonl").write_text("{}")
    monkeypatch.setattr(replay, "FOLDER", tmp_path)

    def missing(name, folder):
        raise SystemExit("data is missing")
    monkeypatch.setattr(replay, "replay", missing)
    replay.main([])
    with pytest.raises(SystemExit):
        replay.main(["cord-test"])


def test_another_folder_can_be_replayed(tmp_path, monkeypatch, capsys):
    replay.save("packets-dev", live_client(tmp_path), report(), tmp_path / "other")
    monkeypatch.setattr(replay, "evaluate", lambda name, client: (report(), lambda r: None))
    with pytest.raises(SystemExit):
        replay.main(["packets-dev", "--folder", str(tmp_path / "empty")])
    replay.main(["--folder", str(tmp_path / "other")])
    assert "same numbers" in capsys.readouterr().out
