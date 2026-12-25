"""Fake HTTP session: answers from a list and records every request, so no test reaches the real cloud."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import re
from typing import Any
from urllib.parse import quote

from yarl import URL


class Reply:
    """HTTP answer with the methods of aiohttp.ClientResponse that the integration uses."""

    def __init__(self, payload: Any = None, *, status: int = 200, body: str | bytes | None = None) -> None:
        self.status = status
        self.headers: dict[str, str] = {}
        body = json.dumps(payload) if body is None else body
        self._body = body.encode() if isinstance(body, str) else body

    async def text(self, *, errors: str = "strict") -> str:
        return self._body.decode(errors=errors)

    async def json(self, *, content_type: str | None = "application/json") -> Any:
        """Like aiohttp: None for an empty body, ValueError for anything that is not JSON."""
        assert content_type is None, "the cloud sends JSON with other content types, too"
        stripped = self._body.strip()
        return json.loads(stripped.decode()) if stripped else None


@dataclass
class Request:
    """One recorded request."""

    method: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    params: Mapping[str, str] | None = None
    json: Any = None
    data: bytes = b""
    timeout: Any = None


class FakeSession:
    """Stands in for aiohttp.ClientSession. Each reply is a Reply or an exception to raise."""

    def __init__(self, *replies: Reply | Exception) -> None:
        self._replies = list(replies)
        self.requests: list[Request] = []

    def get(self, url: str | URL, **kwargs: Any) -> _Exchange:
        return self._exchange("GET", url, kwargs)

    def post(self, url: str | URL, **kwargs: Any) -> _Exchange:
        return self._exchange("POST", url, kwargs)

    def _exchange(self, method: str, url: str | URL, kwargs: dict[str, Any]) -> _Exchange:
        self.requests.append(Request(method, str(url), **kwargs))
        assert self._replies, f"unexpected request: {method} {url}"
        return _Exchange(self._replies.pop(0))


class _Exchange:
    """Context manager returned by get() and post()."""

    def __init__(self, reply: Reply | Exception) -> None:
        self._reply = reply

    async def __aenter__(self) -> Reply:
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply

    async def __aexit__(self, *exc_info: object) -> None:
        return None


@dataclass(frozen=True)
class Signature:
    """What AWS learns from the Authorization header."""

    access_key: str
    region: str
    valid: bool


def check_signature(request: Request, secret_key: str) -> Signature:
    """Verify an AWS Signature Version 4 like the server does: only from the request as it was sent."""
    match = re.fullmatch(
        r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/iotdata/aws4_request, "
        r"SignedHeaders=([a-z0-9;-]+), Signature=([0-9a-f]{64})",
        request.headers["Authorization"],
    )
    assert match, "malformed Authorization header"
    access_key, day, region, signed_headers, signature = match.groups()

    sent = {name.lower(): value for name, value in request.headers.items()}
    url = URL(request.url, encoded=True)
    body_hash = hashlib.sha256(request.data).hexdigest()
    assert sent["host"] == url.host
    assert sent["x-amz-content-sha256"] == body_hash
    assert sent["x-amz-date"].startswith(day)
    assert int(sent.get("content-length", len(request.data))) == len(request.data)

    canonical_request = "\n".join(
        [
            request.method,
            quote(url.raw_path, safe="/-_.~"),
            url.raw_query_string,
            *(f"{name}:{sent[name]}" for name in signed_headers.split(";")),
            "",
            signed_headers,
            body_hash,
        ]
    )
    scope = f"{day}/{region}/iotdata/aws4_request"
    request_hash = hashlib.sha256(canonical_request.encode()).hexdigest()
    key = f"AWS4{secret_key}".encode()
    for part in (*scope.split("/"), f"AWS4-HMAC-SHA256\n{sent['x-amz-date']}\n{scope}\n{request_hash}"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return Signature(access_key, region, valid=key.hex() == signature)
