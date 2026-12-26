"""The real HTTPS transport, against a local HTTPS server with its own certificate (no outside host)."""

from __future__ import annotations

import contextlib
import ssl
import subprocess
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.http import (
    MAX_RETRY_AFTER_S,
    USER_AGENT,
    Response,
    retry_after_seconds,
    urllib_transport,
)


@dataclass
class Server:
    base: str
    context: ssl.SSLContext
    seen: list[tuple[str, dict[str, str]]] = field(default_factory=list)


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    folder = tmp_path_factory.mktemp("tls")
    key, cert = folder / "key.pem", folder / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",  # noqa: S603, S607
                    "-keyout", str(key), "-out", str(cert), "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)
    seen: list[tuple[str, dict[str, str]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append((self.path, dict(self.headers)))
            if self.path == "/ok":
                self._reply(200, b"hello")
            elif self.path == "/big":
                self._reply(200, b"x" * 1000)
            elif self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", f"https://127.0.0.1:{self.server.server_address[1]}/ok")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif self.path == "/cut":
                self.send_response(200)
                self.send_header("Content-Length", "50")
                self.end_headers()
                self.wfile.write(b"half of it")
                self.close_connection = True
            elif self.path == "/drip":
                self.send_response(200)
                self.send_header("Content-Length", "90")
                self.end_headers()
                with contextlib.suppress(OSError):
                    for _ in range(90):
                        self.wfile.write(b"x")
                        time.sleep(0.05)
            elif self.path == "/busy":
                self.send_response(429)
                self.send_header("Retry-After", "1800")
                self.send_header("Content-Length", "10")
                self.end_headers()
                self.wfile.write(b"BODYMARKER")
            else:
                self._reply(404, b"BODYMARKER")

        def _reply(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(str(cert), str(key))
    httpd.socket = tls.wrap_socket(httpd.socket, server_side=True)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield Server(f"https://127.0.0.1:{httpd.server_address[1]}", ssl.create_default_context(cafile=str(cert)),
                 seen)
    httpd.shutdown()


def get(server: Server, path: str, max_bytes: int = 100, **headers: str) -> Response:
    return urllib_transport("GET", server.base + path, headers, stage="list", max_bytes=max_bytes,
                            timeout=5, context=server.context)


def test_a_normal_reply(server: Server) -> None:
    reply = get(server, "/ok", Authorization="Bearer TOKENMARKER")
    assert (reply.status, reply.body) == (200, b"hello")
    _path, headers = server.seen[-1]
    assert headers["User-Agent"] == USER_AGENT
    assert headers["Authorization"] == "Bearer TOKENMARKER"


def test_an_error_body_is_never_read(server: Server) -> None:
    reply = get(server, "/missing")
    assert (reply.status, reply.body) == (404, b"")


def test_a_redirect_is_not_followed(server: Server) -> None:
    before = len(server.seen)
    reply = get(server, "/redirect", Authorization="Bearer TOKENMARKER")
    assert reply.status == 302
    assert [path for path, _ in server.seen[before:]] == ["/redirect"]


def test_a_reply_over_the_limit_is_refused(server: Server) -> None:
    with pytest.raises(ConnectorError) as caught:
        get(server, "/big", max_bytes=100)
    assert caught.value.code is ErrorCode.RESPONSE_TOO_LARGE


def test_an_unknown_certificate_is_refused_without_quoting_the_address(server: Server) -> None:
    with pytest.raises(ConnectorError) as caught:
        urllib_transport("GET", server.base + "/ok?startDate=2031-07-15", {}, stage="list", max_bytes=100,
                         timeout=5)
    assert caught.value.code is ErrorCode.NETWORK
    assert "127.0.0.1" not in str(caught.value)
    assert "2031" not in str(caught.value)


def test_no_answer_is_a_network_error() -> None:
    with pytest.raises(ConnectorError) as caught:
        urllib_transport("GET", "https://127.0.0.1:9/", {}, stage="list", max_bytes=10, timeout=2)
    assert caught.value.code is ErrorCode.NETWORK


def test_plain_http_is_refused() -> None:
    with pytest.raises(ConnectorError):
        urllib_transport("GET", "http://127.0.0.1/", {}, stage="list", max_bytes=10, timeout=1)


def test_a_reply_cut_off_halfway_is_a_failure_and_never_a_short_file(server: Server) -> None:
    with pytest.raises(ConnectorError) as caught:
        get(server, "/cut")
    assert caught.value.code is ErrorCode.NETWORK


def test_a_reply_that_drips_is_stopped_as_a_whole(server: Server) -> None:
    """Every read is quick enough on its own; the whole reply would take 4.5 s."""
    started = time.monotonic()
    with pytest.raises(ConnectorError) as caught:
        urllib_transport("GET", server.base + "/drip", {}, stage="list", max_bytes=100, timeout=0.3,
                         context=server.context)
    assert caught.value.code is ErrorCode.NETWORK
    assert time.monotonic() - started < 3


def test_a_refusal_keeps_how_long_to_wait_and_nothing_else(server: Server) -> None:
    reply = get(server, "/busy")
    assert (reply.status, reply.body, reply.retry_after) == (429, b"", 1800)


@pytest.mark.parametrize(("value", "seconds"), [
    (None, None), ("120", 120), (" 0 ", 0), ("99999999999", MAX_RETRY_AFTER_S), ("-5", None), ("soon", None),
    ("Fri, 04 Dec 2026 12:10:00 GMT", 600), ("Fri, 04 Dec 2026 11:00:00 GMT", 0),
    ("Fri, 04 Dec 2036 11:00:00 GMT", MAX_RETRY_AFTER_S), ("9" * 80, None), ("", None), ("\u0661", None),
])
def test_retry_after_is_seconds_or_a_date(value: str | None, seconds: int | None) -> None:
    assert retry_after_seconds(value, datetime(2026, 12, 4, 12, tzinfo=UTC)) == seconds
