import io
import time
from pathlib import Path

import httpx
import pymupdf
import pytest
import streamlit as st
from PIL import Image
from streamlit.testing.v1 import AppTest

import wake
from wake import ASLEEP, FAILED, READY, WARMING, Server

ROOT = Path(__file__).resolve().parent.parent
MODELS = {"data": [{"id": "Patram1.5-7B"}]}


def server(*answers, **kw):
    """A server that gives these answers in turn and repeats the last one."""
    asked = []

    def answer(request):
        asked.append(request)
        a = answers[min(len(asked), len(answers)) - 1]
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a, json=MODELS) if isinstance(a, int) else httpx.Response(200, json=a)
    s = Server("https://x.test/v1", "secret", httpx.MockTransport(answer), **{"every": 0, **kw})
    s.asked = asked
    return s


def settle(s):
    end = time.time() + 5
    while s.status() == WARMING and time.time() < end:
        time.sleep(0.01)
    return s.status()


def test_nothing_is_sent_before_the_start():
    s = server(200)
    assert s.status() == ASLEEP and s.status() == ASLEEP and not s.asked


def test_it_waits_until_the_server_answers():
    s = server(503, httpx.ConnectError("no"), 502, 200)
    s.start()
    assert settle(s) == READY and len(s.asked) == 4
    assert s.asked[0].headers["authorization"] == "Bearer secret"
    s.start()
    assert len(s.asked) == 4


def test_two_clicks_start_one_server():
    s = server(503, every=0.05, patience=60)
    s.start()
    thread = [t for t in wake.threading.enumerate() if t.daemon and t._target == s._wait]
    s.start()
    assert s.status() == WARMING
    assert [t for t in wake.threading.enumerate() if t.daemon and getattr(t, "_target", None) == s._wait] == thread
    s.patience = 0
    assert settle(s) == FAILED


@pytest.mark.parametrize("answer", [401, 403, 404, {"data": [{"id": "other-model"}]}])
def test_a_server_that_will_not_come_is_not_waited_for(answer):
    s = server(answer)
    s.start()
    assert settle(s) == FAILED and len(s.asked) == 1


def test_a_failed_start_can_be_repeated():
    s = server(404, 200)
    s.start()
    assert settle(s) == FAILED
    s.start()
    assert settle(s) == READY


@pytest.mark.parametrize("answer", [httpx.InvalidURL("bad port"), {"data": [{"id": None}]}])
def test_an_unexpected_error_does_not_leave_the_page_disabled(answer):
    s = server(answer)
    s.start()
    assert settle(s) == FAILED


def test_a_failure_is_forgotten_after_a_while():
    now = [0]
    s = server(404, idle=240, clock=lambda: now[0])
    s.start()
    assert settle(s) == FAILED
    now[0] = 241
    assert s.status() == ASLEEP


def test_a_lost_server_has_to_be_started_again():
    s = server(200)
    s.start()
    assert settle(s) == READY
    s.lost()
    assert s.status() == ASLEEP


def test_a_server_without_work_counts_as_asleep_before_it_really_is():
    now = [0]
    s = server(200, idle=240, clock=lambda: now[0])
    s.start()
    assert settle(s) == READY
    now[0] = 200
    s.touch()
    now[0] = 430
    assert s.status() == READY
    now[0] = 441
    assert s.status() == ASLEEP and len(s.asked) == 1


def test_the_page_gives_up_before_modal_does():
    text = (ROOT / "deploy/modal_app.py").read_text()
    assert "scaledown_window=5 * MINUTES" in text and server(200).idle < 5 * 60


# the page

class Fake:
    def __init__(self, *args):
        self.state, self.starts, self.touched = ASLEEP, 0, 0

    def status(self):
        return self.state

    def start(self):
        self.starts += 1
        self.state = WARMING

    def waited(self):
        return 75

    def touch(self):
        self.touched += 1

    def lost(self):
        self.state = ASLEEP


@pytest.fixture
def page(monkeypatch):
    fake = Fake()
    monkeypatch.setattr("satark.client.load_env", lambda: None)
    monkeypatch.setenv("PATRAM_BASE_URL", "https://my-server.example.com/v1")
    monkeypatch.setenv("PATRAM_MODEL", "Patram1.5-7B")
    monkeypatch.setenv("PATRAM_ON_DEMAND", "yes")
    monkeypatch.setattr(wake, "Server", lambda *a: fake)

    def no_network(*args, **kw):
        raise httpx.ConnectError("down")
    monkeypatch.setattr("httpx.Client.stream", no_network)
    st.cache_resource.clear()
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    at.fake = fake
    yield at
    st.cache_resource.clear()


def controls(at):
    return [*at.radio, *at.selectbox, *at.button, *at.checkbox, *at.file_uploader]


def test_opening_the_page_and_checking_a_sample_does_not_start_the_server(page):
    assert "asleep" in page.info[0].value and not page.checkbox
    page.button(key="go").click().run()
    assert page.header[0].value == "Eligible" and not page.exception
    assert page.fake.starts == 0 and page.fake.touched == 0


def test_everything_is_disabled_while_the_server_warms_up(page):
    page.button(key="go").click().run()
    page.button(key="wake").click().run()
    assert page.fake.starts == 1 and not page.exception
    assert "being warmed up, please wait" in page.warning[0].value and "usually about 2 minutes" in page.warning[0].value
    timeline = page.markdown[-1].value
    assert "**1:05 &nbsp; The server gets ready for the first page** (about here)" in timeline
    assert "2:00 &nbsp; You can check your own packet" in timeline
    assert controls(page) and all(c.disabled for c in controls(page))
    assert not page.header and "example.com" not in page.warning[0].value


def test_the_page_opens_again_when_the_server_is_ready(page):
    page.button(key="wake").click().run()
    page.fake.state = READY
    page.run()
    assert "is ready" in page.success[0].value and not any(c.disabled for c in controls(page))
    page.button(key="go").click().run()
    assert page.header[0].value == "Eligible" and page.fake.touched == 0
    page.fake.state = ASLEEP
    page.run()
    assert page.button(key="wake") and page.header[0].value == "Eligible"


def test_a_failed_start_is_said_and_can_be_repeated(page):
    page.button(key="wake").click().run()
    page.fake.state = FAILED
    page.run()
    assert "did not start" in page.error[0].value
    assert not page.button(key="wake").disabled and not page.button(key="go").disabled


EXAMPLES = ("in_order.pdf", "two_mistakes.pdf", "hidden_instruction.pdf")


def upload_side(page, state=READY):
    page.fake.state = state
    page.run()
    page.radio(key="source").set_value("Upload a file").run()
    assert not page.exception
    return [b.key for b in page.button if b.key in EXAMPLES]


def test_the_boxes_come_with_the_server_and_there_is_no_checkbox(page):
    assert page.radio(key="source").options == ["Upload a file", "Try a pre-recorded flow"]
    assert upload_side(page, ASLEEP) == [] and page.file_uploader and not page.checkbox
    assert upload_side(page) == list(EXAMPLES) and page.file_uploader and not page.checkbox
    assert page.button(key="go").disabled


def test_a_chosen_box_replaces_the_upload_until_it_is_undone(page):
    upload_side(page)
    page.button(key="two_mistakes.pdf").click().run()
    assert not page.file_uploader and not page.button(key="go").disabled
    page.button(key="in_order.pdf").click().run()
    assert [page.button(key=k).label for k in EXAMPLES] == ["Chosen, undo", "Choose", "Choose"]
    page.button(key="in_order.pdf").click().run()
    assert page.file_uploader and page.button(key="go").disabled


def test_a_chosen_box_is_read_live(page):
    upload_side(page)
    page.button(key="two_mistakes.pdf").click().run()
    page.button(key="go").click().run()
    assert page.fake.touched > 0 and not page.exception
    # the network is down in this test, so the button has to come back
    assert page.fake.state == ASLEEP
    page.run()
    assert page.button(key="wake") and page.button(key="go").disabled and page.fake.starts == 0


def test_a_click_that_comes_after_the_server_fell_asleep_does_nothing(page):
    upload_side(page)
    page.button(key="in_order.pdf").click().run()
    page.fake.state = ASLEEP
    page.button(key="go").click().run()
    assert not page.status and page.fake.touched == 0 and page.fake.starts == 0


def test_the_recorded_flow_never_asks_the_server_and_its_answer_is_not_shown_as_live(page):
    page.fake.state = READY
    page.run()
    page.button(key="go").click().run()
    assert page.header[0].value == "Eligible" and page.fake.touched == 0
    name = next(f for f in (ROOT / "data/packets/dev").glob("clean-digital-1900*.pdf"))
    page.radio(key="source").set_value("Upload a file").run()
    page.file_uploader(key="upload").upload("same.pdf", name.read_bytes(), "application/pdf").run()
    assert not page.header


def test_a_reload_during_the_start_stays_disabled(page):
    page.fake.start()
    again = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert "please wait" in again.warning[0].value and all(c.disabled for c in controls(again))


@pytest.mark.parametrize("value, button", [("yes", True), ("yes ", True), ("on", True), ("1", True), ("True", True),
                                           ("no", False), ("false", False), ("", False)])
def test_only_a_clear_no_hides_the_button(page, monkeypatch, value, button):
    monkeypatch.setenv("PATRAM_ON_DEMAND", value)
    page.run()
    assert ("wake" in [b.key for b in page.button]) == button


def test_true_in_the_secrets_of_the_host_counts(page, monkeypatch):
    monkeypatch.delenv("PATRAM_ON_DEMAND")
    page.secrets["PATRAM_ON_DEMAND"] = True
    page.run()
    assert "wake" in [b.key for b in page.button]


def pdf(pages=1, width=595, height=842):
    doc = pymupdf.open()
    for _ in range(pages):
        doc.new_page(width=width, height=height)
    return doc.tobytes()


def png(width, height):
    out = io.BytesIO()
    Image.new("1", (width, height)).save(out, "PNG")
    return out.getvalue()


@pytest.mark.parametrize("name, data", [("tall.pdf", pdf(width=3, height=14400)), ("wide.png", png(7000, 7000)),
                                        ("tall.png", png(100, 5000)), ("long.pdf", pdf(13))])
@pytest.mark.parametrize("state", [ASLEEP, READY])
def test_huge_files_are_refused_before_anything_is_drawn(page, monkeypatch, name, data, state):
    def draw(*args):
        raise AssertionError("the file was drawn")
    monkeypatch.setattr("satark.pdf._render", draw)
    page.fake.state = state
    page.run()
    page.radio(key="source").set_value("Upload a file").run()
    page.file_uploader(key="upload").upload(name, data, "application/pdf").run()
    page.button(key="go").click().run()
    assert "This demo reads" in page.error[0].value


def test_an_unknown_file_points_to_the_button(page):
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 50), "hello")
    page.radio(key="source").set_value("Upload a file").run()
    page.file_uploader(key="upload").upload("new.pdf", doc.tobytes(), "application/pdf").run()
    page.button(key="go").click().run()
    assert "Start the Patram server" in page.error[0].value and page.fake.starts == 0
