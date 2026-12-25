import httpx
import pytest
from PIL import Image

from satark.client import CacheMiss, ModelError, PatramClient


def fake(replies):
    seen = []

    def handler(request):
        seen.append(request)
        status, body = replies[min(len(seen), len(replies)) - 1]
        if status == 200:
            return httpx.Response(200, text=body)
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler), seen


CUT = 'data: {"choices": [{"delta": {"content": " 4"}}]}\n\n'
OK = (200, CUT + 'data: {"choices": [{"delta": {"content": "2 "}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')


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


def test_a_cut_stream_is_retried_and_never_cached(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    client, seen = make(tmp_path, [(200, CUT), OK])
    assert client.ask("q").text == "42"
    client, _ = make(tmp_path / "b", [(200, CUT)])
    with pytest.raises(ModelError):
        client.ask("q")
    assert not list((tmp_path / "b").glob("*.json"))


def test_a_reply_the_server_gave_up_on_is_retried_and_never_cached(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    given_up = (200, OK[1].replace('"stop"', '"abort"'))
    client, seen = make(tmp_path, [given_up, OK])
    assert client.ask("q").text == "42" and len(seen) == 2
    client, _ = make(tmp_path / "b", [given_up])
    with pytest.raises(ModelError):
        client.ask("q")
    assert not list((tmp_path / "b").glob("*.json"))


def test_a_timeout_is_never_sent_again(tmp_path):
    seen = []

    def slow(request):
        seen.append(request)
        raise httpx.ReadTimeout("too slow")

    client = PatramClient("http://x/v1", "k", "m", cache_dir=tmp_path, transport=httpx.MockTransport(slow))
    with pytest.raises(ModelError):
        client.ask("q")
    client, proxied = make(tmp_path, [(524, {})])
    with pytest.raises(ModelError):
        client.ask("q")
    assert len(seen) == len(proxied) == 1
