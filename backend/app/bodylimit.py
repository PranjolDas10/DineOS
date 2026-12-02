"""A cap on request bodies. Uvicorn has none, and the webhook routes read the whole body
(and hash it) before they can tell a forgery from a real delivery, so a multi-GB POST from
anyone would sit in memory. Checked from Content-Length up front and counted while streaming
(a chunked body has no Content-Length)."""

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

# The largest real bodies are an offline phone's batch of stock counts or waste entries and a
# delivery order; both are a few KB to a few hundred KB.
MAX_BODY_BYTES = 1024 * 1024


class _TooLarge(Exception):
    pass


async def _refuse(send: Send) -> None:
    body = json.dumps(
        {
            "type": "about:blank",
            "title": "Content Too Large",
            "status": 413,
            "detail": f"Request bodies are limited to {MAX_BODY_BYTES // 1024} KB.",
        }
    ).encode()
    headers = [
        (b"content-type", b"application/problem+json"),
        (b"content-length", b"%d" % len(body)),
    ]
    await send({"type": "http.response.start", "status": 413, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class BodyLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and (not length.isdigit() or int(length) > MAX_BODY_BYTES):
            await _refuse(send)
            return
        seen = 0
        started = False

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > MAX_BODY_BYTES:
                    raise _TooLarge
            return message

        async def tracked(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, counted, tracked)
        except _TooLarge:
            if not started:
                await _refuse(send)
