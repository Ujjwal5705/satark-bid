"""Small client for any OpenAI compatible server that runs Patram 1.5.

Every reply is recorded on disk under a hash of the model, prompt and image
name, so an evaluation can be repeated without a server. Use one folder per
deployment (PATRAM_CACHE), otherwise a new server would reuse old replies.
"""

import base64
import hashlib
import io
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import httpx


class ModelError(RuntimeError):
    pass


class CacheMiss(ModelError):
    """Raised in offline mode when a reply was never recorded."""


@dataclass
class Reply:
    text: str
    seconds: float
    cached: bool
    truncated: bool = False


def load_env(path=".env"):
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def png_bytes(image):
    image = getattr(image, "image", image)
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


def _name_of(image):
    """Shots carry a stable name. A bare image is named by its pixels."""
    if hasattr(image, "key"):
        return image.key.encode()
    return repr(image.size).encode() + hashlib.sha256(image.convert("RGB").tobytes()).digest()


class PatramClient:
    def __init__(self, base_url=None, api_key=None, model=None, cache_dir=None,
                 offline=False, timeout=300, retries=3, transport=None):
        self.base_url = (base_url or os.environ.get("PATRAM_BASE_URL", "")).rstrip("/")
        self.model = model or os.environ.get("PATRAM_MODEL") or None
        self.offline = offline
        self.retries = retries
        self.cache_dir = Path(cache_dir or os.environ.get("PATRAM_CACHE") or "out/cache")
        key = api_key or os.environ.get("PATRAM_API_KEY", "")
        self.http = httpx.Client(timeout=timeout, transport=transport,
                                 headers={"Authorization": f"Bearer {key}"})
        self.calls = self.replayed = 0
        self.used = set()

    def _model_name(self):
        if not self.model:
            if self.offline:
                raise ModelError("Set PATRAM_MODEL when running offline")
            try:
                r = self.http.get(f"{self.base_url}/models")
                r.raise_for_status()
                names = [m["id"] for m in r.json()["data"]]
            except (httpx.HTTPError, ValueError, KeyError) as e:
                raise ModelError(f"Cannot list models: {e!r}") from e
            # never fall back to some other model that shares the server
            names = [n for n in names if "patram" in n.lower()]
            if not names:
                raise ModelError("The server does not offer a Patram model")
            self.model = names[0]
        return self.model

    def ask(self, prompt, images=(), max_tokens=512):
        name = self._model_name()
        digest = hashlib.sha256()
        for part in (name.encode(), prompt.encode(), str(max_tokens).encode(),
                     *map(_name_of, images)):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
        path = self.cache_dir / f"{digest.hexdigest()}.json"
        if path.exists():
            self.replayed += 1
            self.used.add(path.stem)
            saved = json.loads(path.read_text())
            return Reply(saved["text"], saved["seconds"], True, saved["truncated"])
        if self.offline:
            raise CacheMiss(f"No recorded reply for prompt: {prompt[:80]}")

        content = [{"type": "image_url",
                    "image_url": {"url": "data:image/png;base64," + base64.b64encode(png_bytes(im)).decode()}}
                   for im in images]
        content.append({"type": "text", "text": prompt})
        body = {"model": name, "temperature": 0, "max_tokens": max_tokens,
                "stream": True, "messages": [{"role": "user", "content": content}]}
        start = time.time()
        text, finish = self._stream(body)
        reply = Reply(text.strip(), round(time.time() - start, 2), False, finish == "length")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"text": reply.text, "seconds": reply.seconds, "truncated": reply.truncated,
                                   "prompt": prompt, "model": name}, ensure_ascii=False, indent=1))
        tmp.replace(path)
        self.used.add(path.stem)
        return reply

    def _stream(self, body):
        """Stream the reply so a proxy never sees a long silent request."""
        problem = None
        for attempt in range(self.retries):
            if attempt:
                time.sleep(2 ** attempt)
            try:
                self.calls += 1
                with self.http.stream("POST", f"{self.base_url}/chat/completions", json=body) as r:
                    if r.status_code == 200:
                        return self._collect(r)
                    r.read()
                    problem = f"HTTP {r.status_code}: {r.text[:200]}"
                    if r.status_code == 524 or (r.status_code < 500 and r.status_code != 429):
                        break
            except httpx.TimeoutException as e:
                # The server may still be working on it. Sending the same page
                # again would only make its queue longer.
                raise ModelError(f"No reply in time: {e!r}") from e
            except httpx.TransportError as e:
                problem = repr(e)
        raise ModelError(problem)

    @staticmethod
    def _collect(response):
        text, finish = [], None
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError as e:
                raise ModelError(f"Broken reply from server: {data[:80]}") from e
            if "error" in chunk:
                raise ModelError(str(chunk["error"])[:200])
            for choice in chunk.get("choices", []):
                text.append(choice.get("delta", {}).get("content") or "")
                finish = choice.get("finish_reason") or finish
        if finish in (None, "abort", "error"):
            # a cut connection must not look like a short answer
            raise httpx.ReadError("stream ended early")
        return "".join(text), finish
