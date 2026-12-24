"""Small client for any OpenAI compatible server that runs Patram 1.5.

Every reply is cached on disk under a hash of the model, prompt and image
bytes, so an evaluation can be repeated without paying for the calls twice.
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
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


class PatramClient:
    def __init__(self, base_url=None, api_key=None, model=None, cache_dir="out/cache",
                 offline=False, timeout=300, retries=3, transport=None):
        self.base_url = (base_url or os.environ.get("PATRAM_BASE_URL", "")).rstrip("/")
        self.model = model or os.environ.get("PATRAM_MODEL") or None
        self.offline = offline
        self.retries = retries
        self.cache_dir = Path(cache_dir) if cache_dir else None
        key = api_key or os.environ.get("PATRAM_API_KEY", "")
        self.http = httpx.Client(timeout=timeout, transport=transport,
                                 headers={"Authorization": f"Bearer {key}"})
        self.calls = 0

    def _model_name(self):
        if not self.model:
            if self.offline:
                raise ModelError("Set PATRAM_MODEL when running offline")
            r = self.http.get(f"{self.base_url}/models")
            r.raise_for_status()
            self.model = r.json()["data"][0]["id"]
        return self.model

    def ask(self, prompt, images=(), max_tokens=512):
        blobs = [png_bytes(im) for im in images]
        name = self._model_name()
        digest = hashlib.sha256()
        for part in (name.encode(), prompt.encode(), str(max_tokens).encode(), *blobs):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
        path = self.cache_dir / f"{digest.hexdigest()}.json" if self.cache_dir else None
        if path and path.exists():
            saved = json.loads(path.read_text())
            return Reply(saved["text"], saved["seconds"], True, saved["truncated"])
        if self.offline:
            raise CacheMiss(f"No recorded reply for prompt: {prompt[:80]}")

        content = [{"type": "image_url",
                    "image_url": {"url": "data:image/png;base64," + base64.b64encode(b).decode()}}
                   for b in blobs]
        content.append({"type": "text", "text": prompt})
        body = {"model": name, "temperature": 0, "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": content}]}
        start = time.time()
        data = self._post(body)
        choice = data["choices"][0]
        reply = Reply((choice["message"]["content"] or "").strip(), round(time.time() - start, 2),
                      False, choice.get("finish_reason") == "length")
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"text": reply.text, "seconds": reply.seconds,
                                       "truncated": reply.truncated, "prompt": prompt,
                                       "model": name}, ensure_ascii=False, indent=1))
            tmp.replace(path)
        return reply

    def _post(self, body):
        problem = None
        for attempt in range(self.retries):
            if attempt:
                time.sleep(2 ** attempt)
            try:
                self.calls += 1
                r = self.http.post(f"{self.base_url}/chat/completions", json=body)
            except httpx.TransportError as e:
                problem = repr(e)
                continue
            if r.status_code == 200:
                return r.json()
            problem = f"HTTP {r.status_code}: {r.text[:200]}"
            if r.status_code < 500 and r.status_code != 429:
                break
        raise ModelError(problem)
