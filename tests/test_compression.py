import asyncio
import gzip
from urllib.parse import parse_qsl

import httpx
from starlette.datastructures import Headers

from hoopstats.api.compression import ResponseCompressionMiddleware


def _call_asgi(app, *, method="GET", path="/data", query_string=b"", headers=None):
    messages = []
    header_items = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query_string,
        "root_path": "",
        "headers": header_items,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "state": {},
    }

    async def run():
        await app(scope, receive, send)

    asyncio.run(run())
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start, body, Headers(raw=start["headers"])


def _fixed_app(*, status=200, content_type="text/plain", body=b"", headers=(), chunks=None):
    async def app(scope, receive, send):
        raw_headers = [(b"content-type", content_type.encode())]
        if chunks is None:
            raw_headers.append((b"content-length", str(len(body)).encode()))
        raw_headers.extend(headers)
        await send({"type": "http.response.start", "status": status, "headers": raw_headers})
        if chunks is not None:
            for index, chunk in enumerate(chunks):
                await send(
                    {
                        "type": "http.response.body",
                        "body": chunk,
                        "more_body": index < len(chunks) - 1,
                    }
                )
        else:
            await send({"type": "http.response.body", "body": body, "more_body": False})

    return app


def _seed_game(client):
    home = client.post("/api/teams", json={"name": "Harbor City"}).json()
    away = client.post("/api/teams", json={"name": "Northside"}).json()
    players = [
        client.post(f"/api/teams/{home['id']}/players", json={"name": "Ana Ferreira", "number": "23"}).json(),
        client.post(f"/api/teams/{home['id']}/players", json={"name": "Dee Santos", "number": "7"}).json(),
        client.post(f"/api/teams/{away['id']}/players", json={"name": "Bea Lima", "number": "11"}).json(),
        client.post(f"/api/teams/{away['id']}/players", json={"name": "Cy Mendes", "number": "25"}).json(),
        client.post(f"/api/teams/{away['id']}/players", json={"name": "Eva Silva", "number": "34"}).json(),
    ]
    game = client.post(
        "/api/games",
        json={"title": "Harbor City vs Northside", "home_team_id": home["id"], "away_team_id": away["id"]},
    ).json()
    for index in range(8):
        player = players[index % len(players)]
        r = client.post(
            f"/api/games/{game['id']}/events",
            json={
                "type": "shot",
                "start_s": 10.0 + index,
                "player_id": player["id"],
                "payload": {
                    "made": index % 2 == 0,
                    "points": 3 if index % 3 == 0 else 2,
                    "x": 12.5 + index,
                    "y": 6.25 + index,
                },
            },
        )
        assert r.status_code == 201
    return game


def _assert_gzip_response(r, identity, expected_content_type):
    assert r.status_code == identity.status_code == 200
    assert r.headers["content-type"].startswith(expected_content_type)
    assert r.headers["content-encoding"] == "gzip"
    assert r.headers["vary"] == "Accept-Encoding"
    assert r.headers["content-length"] == str(r.num_bytes_downloaded)
    assert r.num_bytes_downloaded < len(identity.content)
    assert r.content == identity.content
    assert "etag" not in r.headers


def test_gzip_json_responses_preserve_payload_and_headers(client):
    game = _seed_game(client)
    path = f"/api/games/{game['id']}/events"
    identity = client.get(path, headers={"Accept-Encoding": "identity"})
    assert identity.status_code == 200
    assert "content-encoding" not in identity.headers
    assert identity.headers["content-length"] == str(len(identity.content))
    assert identity.headers["vary"] == "Accept-Encoding"
    assert len(identity.content) > 500

    compressed = client.get(path, headers={"Accept-Encoding": "gzip"})
    _assert_gzip_response(compressed, identity, "application/json")
    assert compressed.json() == identity.json()

    weighted = client.get(path, headers={"Accept-Encoding": "br, gzip;q=0.5"})
    assert weighted.headers["content-encoding"] == "gzip"
    assert weighted.content == identity.content

    for header in ("identity", "br", "gzip;q=0", "gzip;q=0, *;q=1"):
        plain = client.get(path, headers={"Accept-Encoding": header})
        assert plain.status_code == 200
        assert "content-encoding" not in plain.headers
        assert plain.content == identity.content
        assert plain.headers["vary"] == "Accept-Encoding"

    stats = f"/api/games/{game['id']}/stats"
    identity_stats = client.get(stats, headers={"Accept-Encoding": "identity"})
    compressed_stats = client.get(stats, headers={"Accept-Encoding": "gzip"})
    assert compressed_stats.headers["content-encoding"] == "gzip"
    assert compressed_stats.json() == identity_stats.json()


def test_gzip_static_assets_and_skip_fonts_and_small_responses(client):
    for path, content_type in (("/ui/app-views.js", "text/javascript"), ("/ui/app.css", "text/css")):
        identity = client.get(path, headers={"Accept-Encoding": "identity"})
        compressed = client.get(path, headers={"Accept-Encoding": "gzip"})
        _assert_gzip_response(compressed, identity, content_type)

    font = client.get("/ui/inter-regular.woff2", headers={"Accept-Encoding": "gzip"})
    assert font.status_code == 200
    assert font.headers["content-type"] == "font/woff2"
    assert "content-encoding" not in font.headers
    assert "vary" not in font.headers
    assert len(font.content) > 500
    assert font.content[:4] == b"wOF2"

    small = client.get("/api/health", headers={"Accept-Encoding": "gzip"})
    assert small.status_code == 200
    assert small.content == b'{"status":"ok"}'
    assert "content-encoding" not in small.headers
    assert small.headers["content-length"] == str(len(small.content))
    assert small.headers["vary"] == "Accept-Encoding"


def test_video_and_ranges_remain_uncompressed(client):
    home = client.post("/api/teams", json={"name": "H"}).json()
    away = client.post("/api/teams", json={"name": "A"}).json()
    game = client.post("/api/games", json={"title": "G", "home_team_id": home["id"], "away_team_id": away["id"]}).json()
    payload = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 8
    upload = client.post(f"/api/games/{game['id']}/video", files={"file": ("game.mp4", payload, "video/mp4")})
    assert upload.status_code == 200
    url = f"/api/games/{game['id']}/video"

    full = client.get(url, headers={"Accept-Encoding": "gzip"})
    assert full.status_code == 200
    assert full.headers["content-type"] == "video/mp4"
    assert "content-encoding" not in full.headers
    assert full.content == payload
    assert full.headers["content-length"] == str(len(payload))

    ranged = client.get(url, headers={"Accept-Encoding": "gzip", "Range": "bytes=10-109"})
    assert ranged.status_code == 206
    assert ranged.headers["content-range"] == f"bytes 10-109/{len(payload)}"
    assert "content-encoding" not in ranged.headers
    assert ranged.content == payload[10:110]
    assert ranged.headers["content-length"] == "100"

    css_identity = client.get("/ui/app.css", headers={"Accept-Encoding": "identity"})
    css_range = client.get("/ui/app.css", headers={"Accept-Encoding": "gzip", "Range": "bytes=0-99"})
    assert css_range.status_code == 206
    assert "content-encoding" not in css_range.headers
    assert css_range.content == css_identity.content[:100]

    head = client.head("/ui/app-views.js", headers={"Accept-Encoding": "gzip"})
    assert head.status_code == 200
    assert "content-encoding" not in head.headers
    assert head.content == b""


def test_gzip_exports_keep_download_headers(client):
    game = _seed_game(client)
    cases = (
        (f"/api/games/{game['id']}/export.csv", "text/csv", 'attachment; filename="harbor-city-vs-northside.csv"'),
        (
            f"/api/games/{game['id']}/export.json",
            "application/json",
            'attachment; filename="harbor-city-vs-northside.json"',
        ),
    )
    for path, content_type, disposition in cases:
        identity = client.get(path, headers={"Accept-Encoding": "identity"})
        compressed = client.get(path, headers={"Accept-Encoding": "gzip"})
        _assert_gzip_response(compressed, identity, content_type)
        assert len(identity.content) > 500
        assert identity.headers["content-disposition"] == disposition
        assert compressed.headers["content-disposition"] == disposition


def test_error_responses_with_gzip_stay_readable(client):
    missing = client.get("/api/games/999/events", headers={"Accept-Encoding": "gzip"})
    assert missing.status_code == 404
    assert "detail" in missing.json()
    assert missing.headers["vary"] == "Accept-Encoding"


def test_static_conditional_304_keeps_vary_and_no_encoding(client):
    warm = client.get("/ui/app-views.js", headers={"Accept-Encoding": "identity"})
    assert "etag" in warm.headers
    modified = warm.headers["last-modified"]
    not_modified = client.get(
        "/ui/app-views.js",
        headers={"Accept-Encoding": "gzip", "If-Modified-Since": modified},
    )
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    assert "content-encoding" not in not_modified.headers
    assert not_modified.headers["vary"] == "Accept-Encoding"


def test_middleware_keeps_existing_vary_and_removes_etag_when_compressing():
    body = b"hello compression " * 100
    app = ResponseCompressionMiddleware(
        _fixed_app(
            body=body,
            content_type="text/plain; charset=utf-8",
            headers=[(b"vary", b"Origin"), (b"etag", b'"abc"'), (b"x-custom", b"yes")],
        )
    )
    start, wire, headers = _call_asgi(app, headers={"Accept-Encoding": "gzip"})
    assert start["status"] == 200
    assert headers["content-encoding"] == "gzip"
    assert headers["content-length"] == str(len(wire))
    assert headers["vary"] == "Origin, Accept-Encoding"
    assert "etag" not in headers
    assert headers["x-custom"] == "yes"
    assert gzip.decompress(wire) == body


def test_middleware_caches_compressed_responses_by_full_response_identity():
    body = b"cache identity " * 100

    async def app(scope, receive, send):
        query = scope["query_string"]
        status = 201 if query == b"created=1" else 200
        content_type = "application/json" if query == b"json=1" else "text/plain"
        etag = b'"v2"' if query == b"new=1" else b'"v1"'
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", content_type.encode()),
                    (b"etag", etag),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body, "more_body": False})

    middleware = ResponseCompressionMiddleware(app)
    for query in (b"", b"", b"created=1", b"json=1", b"new=1"):
        _, wire, headers = _call_asgi(middleware, path="/data", query_string=query, headers={"Accept-Encoding": "gzip"})
        assert headers["content-encoding"] == "gzip"
        assert gzip.decompress(wire) == body
    assert len(middleware._cache) == 4


def test_middleware_handles_threshold_and_skips_preencoded_partial_and_binary():
    under = b"x" * 499
    at_threshold = b"y" * 500
    middleware = ResponseCompressionMiddleware(_fixed_app(body=under))
    start, wire, headers = _call_asgi(middleware, headers={"Accept-Encoding": "gzip"})
    assert "content-encoding" not in headers
    assert headers["content-length"] == str(len(under))
    assert headers["vary"] == "Accept-Encoding"
    assert wire == under

    middleware = ResponseCompressionMiddleware(_fixed_app(body=at_threshold))
    _, wire, headers = _call_asgi(middleware, headers={"Accept-Encoding": "gzip"})
    assert headers["content-encoding"] == "gzip"
    assert gzip.decompress(wire) == at_threshold

    encoded_body = gzip.compress(b"already gzipped " * 100)
    middleware = ResponseCompressionMiddleware(_fixed_app(body=encoded_body, headers=[(b"content-encoding", b"gzip")]))
    _, wire, headers = _call_asgi(middleware, headers={"Accept-Encoding": "gzip"})
    assert headers["content-encoding"] == "gzip"
    assert "vary" not in headers
    assert wire == encoded_body

    partial_body = b"partial content " * 100
    middleware = ResponseCompressionMiddleware(
        _fixed_app(status=206, body=partial_body, headers=[(b"content-range", b"bytes 0-1599/3200")])
    )
    _, wire, headers = _call_asgi(middleware, headers={"Accept-Encoding": "gzip"})
    assert headers["content-range"] == "bytes 0-1599/3200"
    assert "content-encoding" not in headers
    assert "vary" not in headers
    assert wire == partial_body

    range_request_body = b"range body " * 100
    middleware = ResponseCompressionMiddleware(_fixed_app(body=range_request_body))
    _, wire, headers = _call_asgi(middleware, headers={"Accept-Encoding": "gzip", "Range": "bytes=0-99"})
    assert "content-encoding" not in headers
    assert "vary" not in headers
    assert wire == range_request_body

    binary_body = bytes(range(256)) * 8
    for content_type in ("image/png", "audio/mpeg", "video/mp4", "font/woff2", "application/octet-stream"):
        middleware = ResponseCompressionMiddleware(_fixed_app(body=binary_body, content_type=content_type))
        _, wire, headers = _call_asgi(middleware, headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in headers
        assert "vary" not in headers
        assert wire == binary_body


def test_middleware_without_accept_encoding_returns_identity():
    body = b"no accept encoding " * 100
    middleware = ResponseCompressionMiddleware(_fixed_app(body=body))
    _, wire, headers = _call_asgi(middleware)
    assert "content-encoding" not in headers
    assert headers["vary"] == "Accept-Encoding"
    assert wire == body

    _, wire, headers = _call_asgi(middleware, headers={"Accept-Encoding": "*"})
    assert headers["content-encoding"] == "gzip"
    assert gzip.decompress(wire) == body


def test_middleware_compresses_streamed_body_and_handles_concurrent_requests():
    async def streaming_app(scope, receive, send):
        params = dict(parse_qsl(scope["query_string"].decode()))
        number = params["n"]
        body = (f"request-{number}:" + ("abcdefghij" * 120)).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
        midpoint = len(body) // 2
        await send({"type": "http.response.body", "body": body[:midpoint], "more_body": True})
        await asyncio.sleep(0.01)
        await send({"type": "http.response.body", "body": body[midpoint:], "more_body": False})

    app = ResponseCompressionMiddleware(streaming_app)

    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await asyncio.gather(
                *[
                    client.get(
                        f"/stream?n={index}",
                        headers={"Accept-Encoding": "gzip" if index % 2 == 0 else "identity"},
                    )
                    for index in range(12)
                ]
            )

    responses = asyncio.run(run())
    for index, response in enumerate(responses):
        assert response.status_code == 200
        assert response.text == f"request-{index}:" + ("abcdefghij" * 120)
        if index % 2 == 0:
            assert response.headers["content-encoding"] == "gzip"
            assert response.headers["vary"] == "Accept-Encoding"
        else:
            assert "content-encoding" not in response.headers
            assert response.headers["vary"] == "Accept-Encoding"
