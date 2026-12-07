"""A stdlib client for the strip's LAN API (docs/WIFI.md): plain requests, signed writes, SSE streams."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from wire import AUTH_TAG_LEN

COUNTER_HEADER = "X-Strip-Counter"
SIGNATURE_HEADER = "X-Strip-Signature"
DIGEST_HEADER = "X-Strip-Image-Digest"
KEY_LABEL = b"art-ac-strip wifi"
TIMEOUT_S = 10.0
OTA_TIMEOUT_S = 120.0
SIGNED_METHODS = ("PUT", "POST", "DELETE")


@dataclass(frozen=True)
class Reply:
    status: int
    body: bytes

    def json(self):
        return json.loads(self.body)

    @property
    def error(self) -> str | None:
        """The `error` code of a non-2xx JSON reply; None for success or httpd's plain-text 404/405."""
        try:
            return self.json().get("error")
        except (ValueError, AttributeError):
            return None


def wifi_key(secret: bytes) -> bytes:
    return hmac.new(secret, KEY_LABEL, hashlib.sha256).digest()


def signature(key: bytes, method: str, path: str, counter: int, payload: bytes) -> str:
    message = f"{method}\n{path}\n{counter}\n".encode() + payload
    return hmac.new(key, message, hashlib.sha256).digest()[:AUTH_TAG_LEN].hex()


STALE_COUNTER = "stale_counter"


class WifiClient:
    """One strip over HTTP. With a secret, writes are signed and the counter advances per write."""

    def __init__(self, host: str, secret: bytes | None = None) -> None:
        self.host = host
        self.secret = secret
        self.counter = 0   # next counter to sign with; `sync_counter` reads the strip's

    def request(self, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None,
                timeout: float = TIMEOUT_S) -> Reply:
        conn = http.client.HTTPConnection(self.host, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            return Reply(r.status, r.read())
        finally:
            conn.close()

    def get(self, path: str) -> Reply:
        return self.request("GET", path)

    def sign(self, method: str, path: str, payload: bytes, counter: int | None = None) -> dict[str, str]:
        """Signature headers for a write; uses (and advances) self.counter unless one is pinned."""
        assert self.secret is not None, "signing needs a secret"
        c = self.counter if counter is None else counter
        if counter is None:
            self.counter += 1
        return {COUNTER_HEADER: str(c), SIGNATURE_HEADER: signature(wifi_key(self.secret), method, path, c, payload)}

    def write(self, method: str, path: str, doc: object | None = None) -> Reply:
        """A write, signed when there's a secret. `stale_counter` means another client (BLE, the CLI) spent
        counters on the shared table: resync and send once more, as real clients do."""
        body = b"" if doc is None else json.dumps(doc, separators=(",", ":")).encode()
        signed = bool(self.secret) and method in SIGNED_METHODS
        reply = self.request(method, path, body, self.sign(method, path, body) if signed else {})
        if signed and reply.error == STALE_COUNTER:
            self.sync_counter()
            reply = self.request(method, path, body, self.sign(method, path, body))
        return reply

    def sync_counter(self) -> None:
        self.counter = int(self.get("/v1/auth/counter").json()["counter"]) + 1

    def ota(self, image: bytes) -> Reply:
        digest = hashlib.sha256(image).digest()
        headers = {"Content-Type": "application/octet-stream"}
        if self.secret:
            headers |= {DIGEST_HEADER: digest.hex(), **self.sign("POST", "/v1/ota", digest)}
        return self.request("POST", "/v1/ota", image, headers, timeout=OTA_TIMEOUT_S)

    @contextmanager
    def events(self, query: str = "", timeout: float = TIMEOUT_S) -> Iterator[Iterator[tuple[str, str]]]:
        """An open SSE stream as (event, data) pairs; raises on a refused stream (e.g. 503)."""
        conn = http.client.HTTPConnection(self.host, timeout=timeout)
        conn.request("GET", "/v1/events" + query)
        r = conn.getresponse()
        try:
            if r.status != http.client.OK:
                raise http.client.HTTPException(f"{r.status} {r.read()!r}")
            yield _parse_sse(r)
        finally:
            r.close()   # the response holds the socket open past conn.close(): the strip sees no FIN
            conn.close()


def _parse_sse(r: http.client.HTTPResponse) -> Iterator[tuple[str, str]]:
    event, data = "", []
    while line := r.readline():
        text = line.decode("utf-8", errors="replace").rstrip("\r\n")
        if not text:
            if event:
                yield event, "\n".join(data)
            event, data = "", []
        elif text.startswith("event:"):
            event = text[len("event:"):].strip()
        elif text.startswith("data:"):
            data.append(text[len("data:"):].strip())
