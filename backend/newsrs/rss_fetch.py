"""Bounded, public-network-only HTTP retrieval for RSS ingestion."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
import ipaddress
import socket
import ssl
import threading
import time
import zlib
from urllib.parse import quote, urljoin, urlsplit

from newsrs.feeds import validate_feed_url

MAX_BYTES = 2 * 1024 * 1024
MAX_GZIP_MEMBERS = 128
MAX_REDIRECTS = 3
TOTAL_TIMEOUT = 15.0
_dns_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="newsrs-dns")
_dns_slots = threading.BoundedSemaphore(2)


class FetchError(Exception):
    """A safe, user-facing fetch failure; no credentials or URLs in the message."""


@dataclass(frozen=True)
class FeedResponse:
    status: int
    body: bytes
    etag: str | None
    last_modified: str | None
    final_url: str


def _public_address(value: str) -> str:
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise FetchError("Překlad adresy vrátil neplatnou IP adresu.") from exc
    mapped = getattr(address, "ipv4_mapped", None)
    if (not address.is_global or address.is_multicast
            or (mapped is not None and (not mapped.is_global or mapped.is_multicast))):
        raise FetchError("Zdroj směřuje na neveřejnou nebo nepovolenou adresu.")
    return str(address)


def _resolve(host: str, port: int, deadline: float) -> list[str]:
    if not _dns_slots.acquire(blocking=False):
        raise FetchError("Překlad adres je dočasně zaneprázdněn.")
    try:
        future = _dns_pool.submit(socket.getaddrinfo, host, port, 0, socket.SOCK_STREAM)
    except BaseException:
        _dns_slots.release()
        raise
    future.add_done_callback(lambda _future: _dns_slots.release())
    try:
        results = future.result(timeout=max(0.001, min(3.0, deadline - time.monotonic())))
    except (FutureTimeout, OSError) as exc:
        raise FetchError("Adresu zdroje nelze včas přeložit.") from exc
    # Reject the whole answer if any address is private; do not fall back to it.
    addresses = list(dict.fromkeys(_public_address(result[4][0]) for result in results))
    if not addresses:
        raise FetchError("Překlad adresy nevrátil žádný použitelný výsledek.")
    return addresses


def _connect(address: str, port: int, timeout: float) -> socket.socket:
    return socket.create_connection((address, port), timeout=timeout)


class _PinnedConnection(HTTPConnection):
    def __init__(self, host, port, address, secure, timeout, connector):
        super().__init__(host, port, timeout=timeout)
        self._address = address
        self._secure = secure
        self._connector = connector
        self._tracked_socket = None

    def connect(self):
        self.sock = self._connector(self._address, self.port, self.timeout)
        self._tracked_socket = self.sock
        if self._secure:
            self.sock = ssl.create_default_context().wrap_socket(self.sock, server_hostname=self.host,
                                                                  do_handshake_on_connect=False)
            self._tracked_socket = self.sock
            self.sock.do_handshake()


def _safe_header(value: str | None, limit: int) -> str | None:
    if value is None or len(value) > limit or any(ord(c) < 32 or ord(c) > 255 or ord(c) == 127 for c in value):
        return None
    return value


def _decompress_gzip(data: bytes, deadline: float) -> bytes:
    """Verify gzip members and bound both expansion and processing time."""
    output = bytearray()
    remaining = data
    members = 0
    try:
        while remaining:
            members += 1
            if members > MAX_GZIP_MEMBERS:
                raise FetchError("Komprimovaná odpověď obsahuje příliš mnoho částí.")
            decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
            while True:
                if time.monotonic() >= deadline:
                    raise FetchError("Načítání zdroje trvalo příliš dlouho.")
                output.extend(decoder.decompress(remaining, MAX_BYTES + 1 - len(output)))
                if len(output) > MAX_BYTES:
                    raise FetchError("Rozbalená odpověď zdroje je příliš velká.")
                if decoder.eof:
                    remaining = decoder.unused_data
                    break
                remaining = decoder.unconsumed_tail
                if not remaining:
                    raise FetchError("Komprimovaná odpověď zdroje je neúplná.")
    except zlib.error as exc:
        raise FetchError("Komprimovaná odpověď zdroje není platná.") from exc
    if not members:
        raise FetchError("Komprimovaná odpověď zdroje je neúplná.")
    return bytes(output)


def fetch_feed(url: str, *, etag: str | None = None, last_modified: str | None = None,
               resolver=_resolve, connector=_connect, image=False) -> FeedResponse:
    deadline = time.monotonic() + TOTAL_TIMEOUT
    try:
        current = validate_feed_url(url)
    except ValueError as exc:
        raise FetchError("Adresa zdroje není platná.") from exc
    initial_origin = None
    for redirect in range(MAX_REDIRECTS + 1):
        if time.monotonic() >= deadline:
            raise FetchError("Načítání zdroje trvalo příliš dlouho.")
        parsed = urlsplit(current)
        host = parsed.hostname
        if not host or "\\" in host or "%" in host:
            raise FetchError("Adresa zdroje není platná.")
        secure = parsed.scheme == "https"
        port = parsed.port if parsed.port is not None else (443 if secure else 80)
        if port not in {80, 443}:
            raise FetchError("Zdroj musí používat běžný port 80 nebo 443.")
        origin = (parsed.scheme, host, port)
        initial_origin = initial_origin or origin
        addresses = resolver(host, port, deadline)
        # Validate injected resolver results too; tests may supply a resolver.
        addresses = [_public_address(address) for address in addresses]
        if not addresses:
            raise FetchError("Překlad adresy nevrátil žádný použitelný výsledek.")
        headers = {"User-Agent": "NewsRS/0.x", "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.2",
                   "Accept-Encoding": "gzip, identity", "Connection": "close"}
        if image:
            headers["Accept"] = "image/jpeg, image/png, image/webp"
        if origin == initial_origin:
            if clean := _safe_header(etag, 1024):
                headers["If-None-Match"] = clean
            if clean := _safe_header(last_modified, 256):
                headers["If-Modified-Since"] = clean
        path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if parsed.query:
            path += "?" + quote(parsed.query, safe="/%?:@!$&'()*+,;=-._~")
        last_error = None
        for address in addresses:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise FetchError("Načítání zdroje trvalo příliš dlouho.")
            connection = _PinnedConnection(host, port, address, secure, min(5.0, remaining), connector)
            response = None
            # A peer cannot extend the total deadline by slowly trickling bytes.
            def interrupt(conn=connection):
                if conn._tracked_socket:
                    try:
                        conn._tracked_socket.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
            timer = threading.Timer(remaining, interrupt)
            timer.daemon = True
            timer.start()
            try:
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                if response.status in {301, 302, 303, 307, 308}:
                    location = response.getheader("Location")
                    if not location or redirect == MAX_REDIRECTS:
                        raise FetchError("Přesměrování zdroje nelze dokončit.")
                    try:
                        new_url = validate_feed_url(urljoin(current, location))
                    except ValueError as exc:
                        raise FetchError("Přesměrování vede na neplatnou adresu.") from exc
                    if secure and urlsplit(new_url).scheme != "https":
                        raise FetchError("Nezabezpečené přesměrování zdroje není povoleno.")
                    current = new_url
                    break
                if response.status == 304:
                    if "If-None-Match" not in headers and "If-Modified-Since" not in headers:
                        raise FetchError("Zdroj bez předchozí značky vrátil odpověď beze změny.")
                    return FeedResponse(304, b"", _safe_header(response.getheader("ETag"), 1024),
                                        _safe_header(response.getheader("Last-Modified"), 256), current)
                if response.status != 200:
                    raise FetchError(f"Zdroj odpověděl stavem HTTP {response.status}.")
                encoding = (response.getheader("Content-Encoding") or "identity").lower().strip()
                if encoding not in {"identity", "gzip"}:
                    raise FetchError("Kódování odpovědi zdroje není podporováno.")
                declared = response.getheader("Content-Length")
                if declared:
                    try:
                        if int(declared) < 0 or int(declared) > MAX_BYTES:
                            raise FetchError("Odpověď zdroje je příliš velká.")
                    except ValueError as exc:
                        raise FetchError("Zdroj vrátil neplatnou délku odpovědi.") from exc
                body = bytearray()
                while True:
                    if time.monotonic() >= deadline:
                        raise FetchError("Načítání zdroje trvalo příliš dlouho.")
                    chunk = response.read1(min(65536, MAX_BYTES + 1 - len(body)))
                    if not chunk:
                        if response.length is not None and response.length > 0:
                            raise FetchError("Odpověď zdroje je neúplná.")
                        break
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise FetchError("Odpověď zdroje je příliš velká.")
                decoded = _decompress_gzip(bytes(body), deadline) if encoding == "gzip" else bytes(body)
                return FeedResponse(200, decoded, _safe_header(response.getheader("ETag"), 1024),
                                    _safe_header(response.getheader("Last-Modified"), 256), current)
            except FetchError:
                raise
            except (OSError, HTTPException, ssl.SSLError) as exc:
                last_error = exc
            finally:
                timer.cancel()
                if response is not None:
                    response.close()
                connection.close()
        else:
            raise FetchError("Ke zdroji se nepodařilo bezpečně připojit.") from last_error
        # Only redirects reach this point; validate and resolve each new URL again.
    raise FetchError("Přesměrování zdroje nelze dokončit.")
