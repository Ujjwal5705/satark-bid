import httpx
import pytest
from PIL import Image

from satark.client import CacheMiss, ModelError, PatramClient


def fake(replies):
    seen = []

    def handler(request):
        seen.append(request)
        status, body = replies[min(len(seen), len(replies)) - 1]
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler), seen


OK = (200, {"choices": [{"message": {"content": " 42 "}, "finish_reason": "stop"}]})


def make(tmp_path, replies, **kw):
    transport, seen = fake(replies)
    return PatramClient("http://x/v1", "k", "m", cache_dir=tmp_path, transport=transport, **kw), seen


def test_second_call_comes_from_cache(tmp_path):
    client, seen = make(tmp_path, [OK])
    page = Image.new("RGB", (4, 4), "white")
    assert client.ask("q", [page]).text == "42"
    assert client.ask("q", [page]).cached
    assert len(seen) == 1
    client.ask("q", [Image.new("RGB", (4, 4), "black")])
    assert len(seen) == 2


def test_retries_server_errors_but_not_bad_requests(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    client, seen = make(tmp_path, [(502, {}), OK])
    assert client.ask("q").text == "42"
    client, seen = make(tmp_path / "b", [(400, {})])
    with pytest.raises(ModelError):
        client.ask("q")
    assert len(seen) == 1


def test_offline_never_calls_the_server(tmp_path):
    client, seen = make(tmp_path, [OK], offline=True)
    with pytest.raises(CacheMiss):
        client.ask("q")
    assert not seen
