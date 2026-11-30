from __future__ import annotations

import json
import logging
import time
from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .errors import SAFE_MESSAGES
from .models import ApiErrorCode

logger = logging.getLogger("accesslens.request")
MAX_REQUEST_BYTES = 16 * 1024


class RequestSafetyMiddleware:
    """Bound request bodies, attach IDs/no-store, and log metadata without content."""

    def __init__(self, app: ASGIApp, max_body_bytes: int = MAX_REQUEST_BYTES) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        start = time.perf_counter()
        status_code = 500
        body_messages: list[Message] = []
        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")
        if content_length is not None:
            try:
                if int(content_length) > self.max_body_bytes:
                    await self._too_large(send, request_id)
                    self._log(scope, request_id, 413, start)
                    return
            except ValueError:
                await self._too_large(send, request_id)
                self._log(scope, request_id, 413, start)
                return

        if scope.get("method") in {"POST", "PUT", "PATCH"}:
            size = 0
            while True:
                message = await receive()
                body_messages.append(message)
                if message.get("type") == "http.request":
                    size += len(message.get("body", b""))
                    if size > self.max_body_bytes:
                        await self._too_large(send, request_id)
                        self._log(scope, request_id, 413, start)
                        return
                    if not message.get("more_body", False):
                        break
                elif message.get("type") == "http.disconnect":
                    return

        message_index = 0

        async def replay_receive() -> Message:
            nonlocal message_index
            if message_index < len(body_messages):
                message = body_messages[message_index]
                message_index += 1
                return message
            return await receive()

        async def wrapped_send(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_headers = list(message.get("headers", []))
                response_headers.extend(
                    [
                        (b"cache-control", b"no-store"),
                        (b"x-request-id", request_id.encode("ascii")),
                        (b"x-content-type-options", b"nosniff"),
                        (b"referrer-policy", b"no-referrer"),
                    ]
                )
                message["headers"] = response_headers
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                self._log(scope, request_id, status_code, start)

        await self.app(scope, replay_receive, wrapped_send)

    async def _too_large(self, send: Send, request_id: str) -> None:
        body = json.dumps(
            {
                "error": {
                    "code": ApiErrorCode.REQUEST_TOO_LARGE.value,
                    "request_id": request_id,
                    "message": SAFE_MESSAGES[ApiErrorCode.REQUEST_TOO_LARGE],
                }
            },
            separators=(",", ":"),
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                    (b"x-request-id", request_id.encode("ascii")),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    def _log(scope: Scope, request_id: str, status_code: int, started_at: float) -> None:
        logger.info(
            "request_complete",
            extra={
                "request_id": request_id,
                "route": scope.get("path", ""),
                "method": scope.get("method", ""),
                "status_code": status_code,
                "duration_ms": round((time.perf_counter() - started_at) * 1000, 2),
            },
        )
