"""Wakes a Patram server that sleeps while nobody uses it.

A sleeping Modal server costs nothing. Any request wakes it, and until it is ready it
answers 503. So nothing here talks to the server before start() is called.
"""

import logging
import threading
import time

import httpx

ASLEEP, WARMING, READY, FAILED = "asleep", "warming", "ready", "failed"
MINUTES = 60


class Server:
    """Shared by all visitors, so two clicks start one server."""

    def __init__(self, url, key="", transport=None, every=5, patience=8 * MINUTES, idle=4 * MINUTES,
                 clock=time.monotonic):
        # idle is shorter than scaledown_window in deploy/modal_app.py, so the page
        # never believes in a server that is already gone
        self.url, self.every, self.patience, self.idle, self.clock = url.rstrip("/"), every, patience, idle, clock
        self.http = httpx.Client(timeout=30, transport=transport, headers={"Authorization": f"Bearer {key}"})
        self.lock = threading.Lock()
        self.state, self.began, self.used = ASLEEP, 0, 0

    def status(self):
        with self.lock:
            if self.state in (READY, FAILED) and self.clock() - self.used > self.idle:
                self.state = ASLEEP
            return self.state

    def start(self):
        if self.status() in (WARMING, READY):
            return
        with self.lock:
            if self.state == WARMING:
                return
            self.state, self.began = WARMING, self.clock()
        try:
            threading.Thread(target=self._wait, daemon=True).start()
        except RuntimeError:
            self._settle(FAILED)

    def waited(self):
        return int(self.clock() - self.began)

    def touch(self):
        """The server just did some work, so its idle time starts again."""
        self.used = self.clock()

    def lost(self):
        """It stopped answering, so somebody has to press the button again."""
        with self.lock:
            if self.state == READY:
                self.state = ASLEEP

    def _settle(self, state):
        with self.lock:
            self.touch()
            self.state = state

    def _wait(self):
        state = FAILED
        try:
            while self.waited() < self.patience:
                answer = self._ask()
                if answer != WARMING:
                    state = answer
                    break
                time.sleep(self.every)
        except Exception as e:
            # the text of the error can hold the address
            logging.error("Waiting for the server stopped: %s", type(e).__name__)
        finally:
            self._settle(state)

    def _ask(self):
        try:
            r = self.http.get(f"{self.url}/models")
            if r.status_code == 200:
                names = [m["id"].lower() for m in r.json()["data"]]
                return READY if any("patram" in n for n in names) else FAILED
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return WARMING
        # a wrong key or a server that was taken down will not get better by waiting
        return FAILED if r.status_code in (401, 403, 404) else WARMING
