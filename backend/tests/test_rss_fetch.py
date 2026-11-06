import socket
import gzip
import random
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import newsrs.rss_fetch as fetch_module
from newsrs.rss_fetch import FetchError, fetch_feed


@pytest.fixture
def feed_server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers.get("If-None-Match"), self.headers.get("Accept-Encoding")))
            if self.path == "/cross-304":
                self.send_response(302)
                self.send_header("Location", "http://other.example/not-modified")
                self.end_headers()
                return
            if self.path == "/not-modified":
                self.send_response(304)
                self.end_headers()
                return
            if self.path == "/cross":
                self.send_response(302)
                self.send_header("Location", "http://other.example/good")
                self.end_headers()
                return
            if self.path == "/private":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1/private")
                self.end_headers()
                return
            if self.path == "/slow":
                time.sleep(0.7)
            if self.path == "/gzip-article" and self.headers.get("If-None-Match") == '"test"':
                self.send_response(304)
                self.send_header("ETag", '"test"')
                self.end_headers()
                return
            body = b"<rss><channel><title>Test</title></channel></rss>"
            if self.path == "/gzip-article":
                body = gzip.compress(b"<rss><channel><item><guid>1</guid><title>Zprava</title></item></channel></rss>")
            elif self.path == "/gzip":
                body = gzip.compress(body)
            elif self.path == "/gzip-multi":
                body = gzip.compress(b"<rss>") + gzip.compress(b"<channel><title>Test</title></channel></rss>")
            elif self.path == "/gzip-bomb":
                body = gzip.compress(b"x" * (fetch_module.MAX_BYTES + 1))
            elif self.path == "/gzip-limit":
                body = gzip.compress(b"x" * fetch_module.MAX_BYTES)
            elif self.path == "/gzip-truncated":
                body = gzip.compress(body)[:-4]
            elif self.path == "/gzip-crc":
                body = gzip.compress(body)[:-8] + b"\x00" * 8
            elif self.path == "/gzip-junk":
                body = gzip.compress(body) + b"junk"
            elif self.path == "/gzip-many":
                body = gzip.compress(b"") * (fetch_module.MAX_GZIP_MEMBERS + 1)
            elif self.path == "/gzip-wire-large":
                body = gzip.compress(random.Random(13).randbytes(fetch_module.MAX_BYTES + 1))
            self.send_response(200)
            if self.path == "/large":
                self.send_header("Content-Length", str(fetch_module.MAX_BYTES + 1))
            elif self.path == "/truncated":
                self.send_header("Content-Length", str(len(body) + 10))
            elif self.path != "/gzip-wire-large":
                self.send_header("Content-Length", str(len(body)))
            if self.path.startswith("/gzip") or self.path == "/compressed":
                self.send_header("Content-Encoding", "gzip")
            elif self.path == "/unsupported":
                self.send_header("Content-Encoding", "br")
            self.send_header("ETag", '"test"')
            self.end_headers()
            try:
                if self.path == "/drip":
                    for byte in body:
                        self.wfile.write(bytes([byte]))
                        self.wfile.flush()
                        time.sleep(0.08)
                else:
                    self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def resolver(host, _port, _deadline):
        return ["8.8.8.8"] if host.endswith(".example") else [host]

    def connector(address, _port, timeout):
        assert address == "8.8.8.8"
        return socket.create_connection(server.server_address, timeout=timeout)

    yield seen, resolver, connector
    server.shutdown()
    server.server_close()
    thread.join()


def test_fetch_pins_validated_destination_and_strips_conditionals_on_cross_origin(feed_server):
    seen, resolver, connector = feed_server
    response = fetch_feed("http://feed.example/good", etag='"old"', resolver=resolver, connector=connector)
    assert response.status == 200
    assert response.etag == '"test"'
    assert response.body.startswith(b"<rss>")
    assert seen[-1] == ("/good", '"old"', "gzip, identity")
    fetch_feed("http://feed.example/cross", etag='"old"', resolver=resolver, connector=connector)
    assert seen[-2:] == [("/cross", '"old"', "gzip, identity"), ("/good", None, "gzip, identity")]


def test_unsolicited_304_is_rejected_even_after_cross_origin_redirect(feed_server):
    seen, resolver, connector = feed_server
    with pytest.raises(FetchError):
        fetch_feed('http://feed.example/not-modified', resolver=resolver, connector=connector)
    with pytest.raises(FetchError):
        fetch_feed('http://feed.example/cross-304', etag='"old"', resolver=resolver, connector=connector)
    assert seen[-2][1] == '"old"' and seen[-1][1] is None
    assert fetch_feed('http://feed.example/not-modified', etag='"old"', resolver=resolver, connector=connector).status == 304


def test_rejects_private_addresses_and_redirects_before_connection(feed_server):
    _seen, resolver, connector = feed_server
    with pytest.raises(FetchError, match="neveřejnou"):
        fetch_feed("http://127.0.0.1/", resolver=resolver, connector=connector)
    with pytest.raises(FetchError, match="neveřejnou"):
        fetch_feed("http://feed.example/private", resolver=resolver, connector=connector)
    with pytest.raises(FetchError, match="neveřejnou"):
        fetch_feed("http://feed.example/", resolver=lambda *_: ["8.8.8.8", "10.0.0.1"], connector=connector)
    with pytest.raises(FetchError, match="port"):
        fetch_feed("http://feed.example:8080/", resolver=resolver, connector=connector)


@pytest.mark.parametrize('address', ['224.0.0.1', '::ffff:224.0.0.1', '::ffff:239.0.0.1', '::ffff:127.0.0.1'])
def test_rejects_mapped_multicast_and_private_addresses_before_connecting(address):
    connected = []
    with pytest.raises(FetchError, match='neveřejnou'):
        fetch_feed('http://feed.example/', resolver=lambda *_: ['8.8.8.8', address],
                   connector=lambda *args: connected.append(args))
    assert connected == []


def test_allows_mapped_public_unicast_address(feed_server):
    _seen, _resolver, connector = feed_server
    result = fetch_feed('http://feed.example/good', resolver=lambda *_: ['::ffff:8.8.8.8'],
                        connector=lambda _address, port, timeout: connector('8.8.8.8', port, timeout))
    assert result.status == 200


@pytest.mark.parametrize("endpoint", ["large", "compressed", "truncated"])
def test_rejects_oversized_compressed_and_truncated_data(feed_server, endpoint):
    _seen, resolver, connector = feed_server
    with pytest.raises(FetchError):
        fetch_feed(f"http://feed.example/{endpoint}", resolver=resolver, connector=connector)


@pytest.mark.parametrize("endpoint", ["gzip", "gzip-multi"])
def test_gzip_is_decoded_and_parsed(feed_server, endpoint):
    from newsrs.rss_parse import parse_feed
    _seen, resolver, connector = feed_server
    result = fetch_feed(f"http://feed.example/{endpoint}", resolver=resolver, connector=connector)
    assert result.body == b"<rss><channel><title>Test</title></channel></rss>"
    assert parse_feed(result.body, result.final_url) == []
    assert result.etag == '"test"'


def test_gzip_allows_exact_uncompressed_limit(feed_server):
    _seen, resolver, connector = feed_server
    result = fetch_feed("http://feed.example/gzip-limit", resolver=resolver, connector=connector)
    assert len(result.body) == fetch_module.MAX_BYTES


def test_gzip_refresh_saves_article_and_reuses_validator(feed_server, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from newsrs.main import app
    from newsrs.migrate import upgrade_database

    seen, resolver, connector = feed_server
    monkeypatch.setenv("NEWSRS_DATA_DIR", str(tmp_path))
    upgrade_database(tmp_path / "newsrs.sqlite3")
    monkeypatch.setattr("newsrs.refresh.fetch_feed", lambda url, **kw:
                        fetch_feed(url, resolver=resolver, connector=connector, **kw))
    with TestClient(app) as client:
        feed = client.post("/api/v1/feeds", json={"title": "Zdroj", "url": "http://feed.example/gzip-article"}).json()
        first = client.post(f"/api/v1/feeds/{feed['id']}/refresh")
        assert first.status_code == 200
        assert first.json()["added"] == 1
        second = client.post(f"/api/v1/feeds/{feed['id']}/refresh")
        assert second.status_code == 200
        assert second.json()["unchanged"] is True
        assert second.json()['changed'] == second.json()['selections_stale'] == 0
        assert seen[-1] == ("/gzip-article", '"test"', "gzip, identity")
        bad = client.post("/api/v1/feeds", json={"title": "Špatný zdroj", "url": "http://feed.example/gzip-bomb"}).json()
        assert client.post(f"/api/v1/feeds/{bad['id']}/refresh").status_code == 502
        assert next(item for item in client.get("/api/v1/feeds").json() if item['id'] == bad['id'])["last_fetched_at"] is None


@pytest.mark.parametrize("endpoint", ["gzip-bomb", "gzip-wire-large", "gzip-truncated", "gzip-crc", "gzip-junk", "gzip-many", "unsupported"])
def test_gzip_rejects_unsafe_or_invalid_data(feed_server, endpoint):
    _seen, resolver, connector = feed_server
    with pytest.raises(FetchError):
        fetch_feed(f"http://feed.example/{endpoint}", resolver=resolver, connector=connector)


@pytest.mark.parametrize("endpoint", ["slow", "drip"])
def test_total_deadline_interrupts_slow_response(feed_server, monkeypatch, endpoint):
    _seen, resolver, connector = feed_server
    monkeypatch.setattr(fetch_module, "TOTAL_TIMEOUT", 0.25)
    start = time.monotonic()
    with pytest.raises(FetchError):
        fetch_feed(f"http://feed.example/{endpoint}", resolver=resolver, connector=connector)
    assert time.monotonic() - start < 2
