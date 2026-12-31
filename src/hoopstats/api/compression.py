import gzip
import re
import threading
from collections import OrderedDict

import anyio.to_thread
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

COMPRESSIBLE_CONTENT_TYPES = frozenset(
    {
        "application/json",
        "application/javascript",
        "application/x-javascript",
        "application/ecmascript",
        "image/svg+xml",
    }
)
COMPRESSIBLE_PREFIXES = ("text/",)
INCOMPRESSIBLE_CONTENT_TYPES = frozenset({"text/event-stream"})
SKIPPED_STATUSES = frozenset({204, 205, 206, 304})
VIDEO_PATH = re.compile(r"^/api/games/[^/]+/video/?$")
THREAD_COMPRESSION_MINIMUM = 128 * 1024


def accepts_gzip(accept_encoding: str) -> bool:
    gzip_q: float | None = None
    wildcard_q: float | None = None
    for part in accept_encoding.split(","):
        segments = part.split(";")
        coding = segments[0].strip().lower()
        if not coding:
            continue
        quality = 1.0
        for parameter in segments[1:]:
            key, _, value = parameter.strip().partition("=")
            if key.strip().lower() == "q":
                try:
                    quality = float(value.strip())
                except ValueError:
                    quality = 0.0
        if coding == "gzip":
            gzip_q = quality
        elif coding == "*":
            wildcard_q = quality
    selected = gzip_q if gzip_q is not None else wildcard_q
    return selected is not None and selected > 0


def _is_compressible_type(content_type: str) -> bool:
    media_type = content_type.partition(";")[0].strip().lower()
    if media_type in INCOMPRESSIBLE_CONTENT_TYPES:
        return False
    return (
        media_type in COMPRESSIBLE_CONTENT_TYPES
        or media_type.startswith(COMPRESSIBLE_PREFIXES)
        or media_type.endswith("+json")
    )


class ResponseCompressionMiddleware:
    """Gzip text/JSON/static responses while leaving streams and binary assets untouched."""

    def __init__(self, app: ASGIApp, *, minimum_size: int = 500, compresslevel: int = 4) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel
        self._cache: OrderedDict[tuple[object, ...], bytes] = OrderedDict()
        self._cache_lock = threading.Lock()
        self._cache_max_entries = 64

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_headers = Headers(scope=scope)
        if scope["method"] == "HEAD" or "range" in request_headers or VIDEO_PATH.match(scope["path"]):
            await self.app(scope, receive, send)
            return

        wants_gzip = accepts_gzip(request_headers.get("accept-encoding", ""))
        start_message: Message | None = None
        chunks: list[bytes] = []
        buffering = False

        async def compress_and_send() -> None:
            assert start_message is not None
            # shortcut: buffers eligible text bodies to set Content-Length; stream-compress if large streaming text endpoints appear.
            body = b"".join(chunks)
            headers = MutableHeaders(scope=start_message)
            if len(body) >= self.minimum_size:
                etag = headers.get("etag")
                cache_key = (
                    (
                        scope["method"],
                        scope["path"],
                        scope.get("query_string", b""),
                        int(start_message["status"]),
                        headers.get("content-type", ""),
                        etag,
                        len(body),
                    )
                    if etag
                    else None
                )
                compressed = None
                if cache_key is not None:
                    with self._cache_lock:
                        compressed = self._cache.get(cache_key)
                        if compressed is not None:
                            self._cache.move_to_end(cache_key)
                if compressed is None:
                    if len(body) >= THREAD_COMPRESSION_MINIMUM:
                        compressed = await anyio.to_thread.run_sync(
                            lambda: gzip.compress(body, compresslevel=self.compresslevel, mtime=0)
                        )
                    else:
                        compressed = gzip.compress(body, compresslevel=self.compresslevel, mtime=0)
                    if cache_key is not None and len(compressed) < len(body):
                        with self._cache_lock:
                            self._cache[cache_key] = compressed
                            self._cache.move_to_end(cache_key)
                            while len(self._cache) > self._cache_max_entries:
                                self._cache.popitem(last=False)
                if len(compressed) < len(body):
                    headers["content-encoding"] = "gzip"
                    headers["content-length"] = str(len(compressed))
                    if "etag" in headers:
                        del headers["etag"]
                    await send(start_message)
                    await send({"type": "http.response.body", "body": compressed, "more_body": False})
                    return
            await send(start_message)
            await send({"type": "http.response.body", "body": body, "more_body": False})

        async def wrapped_send(message: Message) -> None:
            nonlocal start_message, buffering
            message_type = message["type"]
            if message_type == "http.response.start":
                start_message = message
                headers = MutableHeaders(scope=message)
                status = message["status"]
                content_type = headers.get("content-type", "")
                if status == 304 and "content-encoding" not in headers and "content-range" not in headers:
                    headers.add_vary_header("Accept-Encoding")
                    await send(message)
                    return
                if _is_compressible_type(content_type):
                    if "content-encoding" in headers or "content-range" in headers:
                        await send(message)
                        return
                    if status in SKIPPED_STATUSES:
                        await send(message)
                        return
                    if status >= 200 and not message.get("trailers", False):
                        headers.add_vary_header("Accept-Encoding")
                        if wants_gzip:
                            buffering = True
                            return
                await send(message)
            elif message_type == "http.response.body":
                if buffering:
                    chunks.append(message.get("body", b"") or b"")
                    if not message.get("more_body", False):
                        buffering = False
                        await compress_and_send()
                    return
                await send(message)
            elif message_type == "http.response.pathsend" and buffering:
                buffering = False
                pending_start = start_message
                assert pending_start is not None
                await send(pending_start)
                await send(message)
            else:
                await send(message)

        await self.app(scope, receive, wrapped_send)
