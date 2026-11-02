import socket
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
            seen.append((self.path, self.headers.get("If-None-Match")))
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
            body = b"<rss><channel><title>Test</title></channel></rss>"
            self.send_response(200)
            if self.path == "/large":
                self.send_header("Content-Length", str(fetch_module.MAX_BYTES + 1))
            elif self.path == "/truncated":
                self.send_header("Content-Length", str(len(body) + 10))
            else:
                self.send_header("Content-Length", str(len(body)))
            if self.path == "/compressed":
                self.send_header("Content-Encoding", "gzip")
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
    assert seen[-1] == ("/good", '"old"')
    fetch_feed("http://feed.example/cross", etag='"old"', resolver=resolver, connector=connector)
    assert seen[-2:] == [("/cross", '"old"'), ("/good", None)]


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


@pytest.mark.parametrize("endpoint", ["large", "compressed", "truncated"])
def test_rejects_oversized_compressed_and_truncated_data(feed_server, endpoint):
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
