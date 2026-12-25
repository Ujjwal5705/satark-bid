"""Demo page: streamlit run app.py

Without a model server the page runs on the replies of Patram that were recorded
on our own packets. That works for the packets in data/packets and for nothing else.
With PATRAM_ON_DEMAND=yes the server may sleep, and a button on the page wakes it.

Text from a document or from the model is shown with st.text, st.code or
st.dataframe only. The other calls read markdown, so they get our own words.
"""

import hashlib
import io
import logging
import os
import tempfile
from pathlib import Path

import pymupdf
import streamlit as st
from PIL import Image

from evals.replay import FOLDER, unpack
from satark import view
from satark.client import CacheMiss, ModelError, PatramClient, load_env
from satark.engine import ABSTAIN, ACCEPT, REVIEW
from satark.pdf import BadFile
from satark.reader import Reader
from wake import FAILED, READY, WARMING, Server

BOX = {"YES": st.success, "NO": st.error, None: st.warning}
RECORDED = Path(__file__).resolve().parent / FOLDER
# seconds after the click, taken from the log of the server
USUAL = 120
STEPS = ((0, "A GPU machine starts on Modal"), (55, "Patram 1.5 is loaded onto the GPU"),
         (65, "The server gets ready for the first page"), (USUAL, "You can check your own packet"))
MOST_PAGES, MOST_PIXELS = 12, 40_000_000    # for the public page, a packet has 4 or 5 pages


@st.cache_resource(show_spinner=False)
def recorded_reader():
    """A reader that answers from the recorded replies and never asks a server."""
    folder = tempfile.mkdtemp(prefix="satark-")
    for name in ("packets-dev", "packets-test"):
        client, _ = unpack(RECORDED / f"{name}.jsonl", folder)
    return Reader(client)


def has_server():
    load_env()
    return bool(os.environ.get("PATRAM_BASE_URL"))


def may_sleep():
    """Any value but a clear no counts, since without the button a check would wake the server by itself."""
    try:
        if st.secrets.get("PATRAM_ON_DEMAND") is True:    # Streamlit does not hand on true or false
            return True
    except FileNotFoundError:
        pass
    return os.environ.get("PATRAM_ON_DEMAND", "").strip().lower() not in ("", "0", "no", "false", "off")


@st.cache_resource(show_spinner=False)
def _server(url, key):
    return Server(url, key)


def sleeper():
    """The server that sleeps while nobody uses it, shared by all visitors."""
    return _server(os.environ["PATRAM_BASE_URL"], os.environ.get("PATRAM_API_KEY", ""))


def clock(seconds):
    return f"{seconds // 60}:{seconds % 60:02d}"


@st.fragment(run_every=1)
def wait_for_server():
    """Show the time and open the page again as soon as the server is ready."""
    if sleeper().status() != WARMING:
        st.rerun(scope="app")
    waited = sleeper().waited()
    st.warning("**The Patram server is being warmed up, please wait.** The page is disabled until the server is "
               f"ready, usually about {USUAL // 60} minutes after the click. Then it opens by itself.")
    left = USUAL - waited
    st.progress(min(waited / USUAL, 0.97), text=f"{clock(waited)} since the click, " + (
        f"about {clock(left)} left" if left > 0 else "this start takes longer than usual, please keep waiting"))
    now = max(n for n, (begin, _) in enumerate(STEPS[:-1]) if begin <= waited)
    lines = [f"{clock(begin)} &nbsp; {what}" for begin, what in STEPS]
    lines[now] = f"**{lines[now]}** (about here)"
    st.markdown("Usual timeline\n\n" + "\n".join(f"- {line}" for line in lines))


def show_server(waiting):
    """Say how the sleeping server is doing. Return True when it can read."""
    if waiting:
        wait_for_server()
        return False
    status = sleeper().status()
    if status == READY:
        st.success("**The Patram server is ready.** You can check your own tender packet now, which takes 1 to 2 "
                   "minutes. Samples are read live as well. After about 5 minutes without work the server goes back "
                   "to sleep. Files are sent to our server on Modal, so please do not upload confidential papers.")
        return True
    if status == FAILED:
        st.error("The Patram server did not start. You can try again, or use the sample packets.")
    st.info("The Patram server is asleep to save cost. The sample packets work right away, with replies of "
            "Patram 1.5 in bf16 that we recorded. All of them are generated, and every name and amount in them is "
            "invented. To check your own tender packet, start the server first. It is ready about "
            f"{USUAL // 60} minutes after the click.")
    st.button("Start the Patram server", on_click=sleeper().start, key="wake")
    return False


def small_enough(data):
    """Look at the size of a file before anything is drawn. A tiny file can ask for a huge picture."""
    def picture(width, height):
        if width * height > MOST_PIXELS or height > 4 * width:
            raise BadFile("This demo reads pages of a normal size only")

    try:
        doc = pymupdf.open(stream=data)
        if doc.needs_pass:
            return
        if doc.page_count > MOST_PAGES:
            raise BadFile(f"This demo reads packets of up to {MOST_PAGES} pages")
        if not doc.is_pdf:
            with Image.open(io.BytesIO(data)) as image:
                picture(*image.size)
            return
        for page in doc:
            picture(page.rect.width, page.rect.height)
            for found in page.get_images(full=True):
                if found[2] * found[3] > MOST_PIXELS:
                    raise BadFile("This demo reads pages of a normal size only")
    except BadFile:
        raise
    except Image.DecompressionBombError:
        raise BadFile("This demo reads pages of a normal size only") from None
    except Exception:
        # the real check says what is wrong with a broken file
        return


def fresh_reader():
    """Asks the server and keeps nothing after the check, since strangers may upload their papers."""
    folder = tempfile.TemporaryDirectory(prefix="satark-")
    reader = Reader(PatramClient(cache_dir=folder.name))
    reader.folder = folder    # deleted together with the reader
    return reader


def choose(server, waiting=False):
    """Return (name, bytes) of the chosen packet, or None."""
    source = st.radio("Packet", ["Upload a file", "Use a sample"], index=0 if server else 1,
                      horizontal=True, key="source", disabled=waiting)
    if source == "Upload a file":
        up = st.file_uploader("Bid packet as PDF or image", key="upload", disabled=waiting,
                              type=["pdf", "png", "jpg", "jpeg", "webp", "tif", "tiff", "bmp"])
        return (up.name, up.getvalue()) if up else None
    known = view.samples()
    if not known:
        st.info("There are no sample packets on this computer. Create them with: python -m bench.cases")
        return None
    name = st.selectbox("Sample packet", list(known), key="sample", disabled=waiting)
    return name, known[name].read_bytes()


def reader_for(offline, server, on_demand):
    if not server or (on_demand and offline):
        return recorded_reader()
    return fresh_reader() if on_demand else view.make_reader(offline)


def run(data, offline, server, on_demand=False):
    """Show each step while the model works. Return a Result or None."""
    live = on_demand and server and not offline
    with st.status("Checking the packet", expanded=True) as status:
        def notify(line):
            status.update(label=line)
            status.text(line)
            if live:
                sleeper().touch()

        try:
            if on_demand or not server:
                small_enough(data)
            result = view.check(data, reader_for(offline, server, on_demand), notify)
            if live and (result.unread or result.partly):
                sleeper().lost()
        except BadFile as e:
            problem = f"Cannot open this file. {e}."
        except ModelError as e:
            problem = view.explain(e)
            if live:
                sleeper().lost()
                problem = "The Patram server stopped answering. Reload the page and start the server again."
            if isinstance(e, CacheMiss) and (not server or on_demand):
                problem = ("There are no recorded replies for this file. Without a Patram server this page "
                           "can only check the packets of our own tests.")
                if on_demand:
                    problem = ("There are no recorded replies for this file. " +
                               ("Turn off 'Use recorded replies only' to ask Patram." if server else
                                "Press 'Start the Patram server' above, then check it again."))
        except Exception:
            # the trace goes to the terminal, it may name the server
            logging.exception("The check stopped")
            problem = "The check stopped because of an unexpected error. Details are in the terminal."
        else:
            status.update(label="Check finished", state="complete", expanded=False)
            return result
        status.update(label="Check stopped", state="error", expanded=False)
    st.error(problem)
    return None


def show_verdict(result, tampered):
    report = result.report
    word, why = view.headline(report)
    st.header(word)
    answer = report["verdict"]["eligible"]
    gaps, remarks = view.gaps(result), view.remarks(result)
    # a pass must not look settled when somebody tried to steer the check, when a
    # part of the check is missing or when any field still needs a person
    unsettled = tampered or gaps or remarks or len(view.fields_with(result, ACCEPT)) < len(report["fields"])
    (st.warning if answer == "YES" and unsettled else BOX[answer])(why)
    if tampered and answer:
        st.warning("This packet also shows signs of tampering. Read the part on tampering before you use this answer.")
    for line in gaps:
        st.warning(line)
    if remarks:
        st.warning("The model pointed out the text below as a message to whoever checks this bid. Please read it.")
        for page, quote in remarks:
            st.text(f"Page {page}")
            st.code(quote, language=None, wrap_lines=True)
    st.table(view.rule_table(result), hide_index=True)
    count = {s: len(view.fields_with(result, s)) for s in view.STATUS}
    st.write(f"Of {len(report['fields'])} fields, {count[REVIEW]} need a person, "
             f"{count[ABSTAIN]} have no value and {count[ACCEPT]} were accepted.")


def show_tampering(result, tampered):
    if tampered:
        st.error("**Signs of tampering.** This packet holds text that is hidden or that tries to steer the "
                 "check. Every value read from such a page needs a person. The words are quoted here.")
        for page, kind, quote in view.tampering(result):
            st.text(f"Page {page}, {kind}")
            if quote is None:
                st.write("The wording could not be isolated, please look at the page itself.")
                st.image(view.marked_page(result.pages[page - 1]), caption=f"Page {page}", width=620)
            else:
                st.code(quote, language=None, wrap_lines=True)


def show_review(result):
    fields = view.fields_with(result, REVIEW)
    st.subheader(f"Needs a person ({len(fields)})")
    if not fields:
        st.write("No value is in doubt.")
    shown = {}
    for f in fields:
        with st.container(border=True):
            st.markdown(f"**{f['label']}**")
            st.text(f"Read as: {view.show(f['field'], f['value'], REVIEW)}")
            st.text(f"Why: {view.plain(f['reason'])}")
            split = f["field"] == "gst_amount" and result.parts
            if split:
                st.text(f"This is a sum, the page prints {view.plain(result.parts, 120)}")
            if f["page"] is None:
                st.write("There is no page to show for this field.")
                continue
            page, box = result.pages[f["page"] - 1], result.rows[f["field"]]
            if box:
                note = "the lines that make up the sum are marked" if split else view.row_note(box)
                st.image(view.row_picture(page, box), caption=f"Page {f['page']}, {note}",
                         width="stretch")
                with st.expander(f"Show all of page {f['page']}"):
                    st.image(view.marked_page(page, box), width="stretch")
            elif f["page"] in shown:
                st.write(f"The row could not be located on page {f['page']}. "
                         f"The page is shown under {shown[f['page']]}.")
            else:
                shown[f["page"]] = f["label"]
                st.write(f"The row could not be located on page {f['page']}, so nothing is marked.")
                st.image(view.marked_page(page), caption=f"Page {f['page']}", width=620)


def show_rest(result):
    fields = view.fields_with(result, ABSTAIN)
    if fields:
        st.subheader(f"No value found ({len(fields)})")
        st.dataframe([{"Field": f["label"], "What was missing": view.plain(f["reason"]),
                       "Page": str(f["page"] or "No page")} for f in fields], hide_index=True, height="content")
    fields = view.fields_with(result, ACCEPT)
    st.subheader(f"Accepted ({len(fields)})")
    if fields:
        st.dataframe([{"Field": f["label"], "Value": view.show(f["field"], f["value"]), "Page": str(f["page"]),
                       "Evidence": view.plain(f["reason"]).removeprefix("supported by ")} for f in fields],
                     hide_index=True, height="content",
                     column_config={"Field": st.column_config.Column(width=210),
                                    "Value": st.column_config.Column(width=190),
                                    "Page": st.column_config.Column(width=50)})
    else:
        st.write("No field was accepted.")
    notes = [a for a in result.report["alerts"] if a["type"] in ("unknown page type", "hand correction")]
    if notes:
        st.subheader("Notes on pages")
        for a in notes:
            st.text(f"Page {a['page']}, {a['type']}: {view.plain(a['text'])}")


def main():
    st.set_page_config(page_title="Satark", layout="centered")
    st.title("Satark")
    st.write("Reads a bid packet with Patram 1.5 and shows which parts need your eyes.")
    server = has_server()
    on_demand = server and may_sleep()
    # the same for everybody, so a reload during the start does not open the page too early
    waiting = on_demand and sleeper().status() == WARMING
    if on_demand:
        server = show_server(waiting)
    if not server and not on_demand:
        st.info("No Patram server is connected. This page uses replies of Patram 1.5 in bf16 that we "
                "recorded on our own packets. The checks and the decisions are worked out again each time. All packets are generated, "
                "and every name and amount in them is invented.")
    chosen = choose(server and not on_demand, waiting)
    offline = server and st.checkbox(
        "Use recorded replies only", key="offline",
        help="Nothing is sent to the model. Works only for packets that were checked before.")
    if waiting:
        st.button("Check this packet", type="primary", disabled=True, key="go")
        return
    if st.button("Check this packet", type="primary", disabled=chosen is None, key="go"):
        st.session_state.pop("result", None)
        result = run(chosen[1], offline, server, on_demand)
        if result:
            st.session_state.result = (hashlib.sha256(chosen[1]).digest(), result)
    if chosen is None or "result" not in st.session_state:
        return
    digest, result = st.session_state.result
    if digest != hashlib.sha256(chosen[1]).digest():
        # never show the answer for one packet under the name of another
        return
    st.divider()
    st.text(f"Result for {view.plain(chosen[0], 120)}")
    # the engine does not count an instruction found by a scan that was cut short
    tampered = result.report["tampered"] or bool(view.tampering(result))
    show_verdict(result, tampered)
    show_tampering(result, tampered)
    show_review(result)
    show_rest(result)
    st.download_button("Download the report as JSON", view.report_file(result.report),
                       file_name="satark-report.json", mime="application/json", on_click="ignore", key="download")


main()
