"""A made-up Garmin for the sync's tests: a local HTTPS server with its own certificate, on 127.0.0.1 only.

It answers the three addresses the client uses (the token, the list, a download) from made-up workouts, and
can be told to answer otherwise. The real client talks to it over the real transport; only the host is swapped
(``transport``): the client itself has no setting for another server.
"""

from __future__ import annotations

import base64
import io
import json
import ssl
import subprocess
import threading
import time
import zipfile
from collections import defaultdict
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from trailden_connectors.garmin import BASE_URL, SEARCH_PATH, TOKEN_PATH
from trailden_connectors.http import Response, urllib_transport
from trailden_engine.errors import EngineError
from trailden_engine.pipeline import read_activity

KEY = "KEYMARKERzz1234567890abcdef"
DOWNLOADS = "/download-service/files/activity/"
# Planted in everything the server says: none of them may reach a log, a page, a report or the database.
OWNER_MARKERS = ("ZZOWNERZZ", "ZZPICTUREZZ", "ZZPLACEZZ", "47.1234")
SECRET_MARKERS = (KEY, "TOKENMARKER", "BODYMARKER")


def zipped(members: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


@dataclass
class Workout:
    number: int
    start: datetime
    data: bytes | None  # None: entered by hand
    name: str = "Morning run"
    kind: str = "running"
    elapsed_s: float = 1200.0
    distance_m: float = 3600.0
    changes: dict[str, Any] = field(default_factory=dict)  # of its entry in the list
    member: str | None = None  # the name of the file in the ZIP

    def entry(self) -> dict[str, Any]:
        return {
            "activityId": self.number, "activityName": self.name,
            "startTimeGMT": self.start.strftime("%Y-%m-%d %H:%M:%S"),
            "startTimeLocal": (self.start + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"),
            "activityType": {"typeId": 1, "typeKey": self.kind, "parentTypeId": 17},
            "duration": self.elapsed_s, "elapsedDuration": self.elapsed_s,
            "movingDuration": self.elapsed_s * 0.97, "distance": self.distance_m,
            "manualActivity": self.data is None, "ownerId": 987650123, "ownerDisplayName": "ZZOWNERZZ",
            "ownerFullName": "ZZOWNERZZ Smith", "locationName": "ZZPLACEZZ", "startLatitude": 47.1234,
            "ownerProfileImageUrlLarge": "https://example.invalid/ZZPICTUREZZ.png", **self.changes}

    def download(self) -> bytes:
        assert self.data is not None
        return zipped({self.member or f"{self.number}_ACTIVITY.fit": self.data})


def workout(number: int, start: datetime, data: bytes | None, **more: Any) -> Workout:
    """A made-up workout whose entry in the list says what its file says."""
    if data is not None and "elapsed_s" not in more:
        try:
            summary = read_activity(data).summary
            more |= {"elapsed_s": summary.elapsed_s, "distance_m": summary.distance_m or 0.0}
        except EngineError:
            pass
    return Workout(number, start, data, **more)


@dataclass
class Answer:
    """What the server says instead of the truth. ``cut``: only half of the body comes; ``hang``: seconds
    before it says anything."""

    status: int = 200
    body: bytes = b"BODYMARKER " + KEY.encode()
    retry_after: str | None = None
    cut: bool = False
    hang: float = 0.0


class FakeGarmin:
    def __init__(self, base: str, context: ssl.SSLContext) -> None:
        self.base = base
        self.context = context
        self.reset()

    def reset(self) -> None:
        self.workouts: dict[int, Workout] = {}
        self.keys = {KEY}
        self.tokens: set[str] = set()
        self.token_number = 0
        self.asked: list[tuple[str, dict[str, str]]] = []  # ("token"|"list"|"download", its details)
        self.plan: dict[str, list[Answer | None]] = defaultdict(list)  # per kind, or "download:<id>"
        self.always: dict[str, Answer] = {}
        self.page_limit: int | None = None  # the server's own largest page

    # --- for the tests

    def add(self, *workouts: Workout) -> None:
        self.workouts.update((one.number, one) for one in workouts)

    def count(self, kind: str) -> int:
        return sum(1 for asked, _ in self.asked if asked == kind)

    def downloaded(self) -> list[int]:
        return [int(details["id"]) for kind, details in self.asked if kind == "download"]

    def forget(self) -> None:
        self.asked.clear()

    def transport(self, method: str, url: str, headers: Mapping[str, str], *, stage: str, max_bytes: int,
                  timeout: float) -> Response:
        assert url.startswith(BASE_URL + "/"), "the client asked another host"
        return urllib_transport(method, self.base + url.removeprefix(BASE_URL), headers, stage=stage,
                                max_bytes=max_bytes, timeout=timeout, context=self.context)

    # --- the server

    def answer(self, method: str, target: str, authorization: str) -> Answer:
        path, query = urlsplit(target).path, parse_qs(urlsplit(target).query)
        if path == TOKEN_PATH:
            self.asked.append(("token", {}))
            if planned := self._planned("token"):
                return planned
            if method != "POST" or authorization.removeprefix("ApiKey ") not in self.keys:
                return Answer(401)
            return Answer(200, self._new_token().encode())
        kind = "list" if path == SEARCH_PATH else "download"
        details = ({key: values[0] for key, values in query.items()} if kind == "list"
                   else {"id": path.removeprefix(DOWNLOADS)})
        self.asked.append((kind, details))
        if planned := self._planned(kind if kind == "list" else f"download:{details['id']}", kind):
            return planned
        if authorization.removeprefix("Bearer ") not in self.tokens:
            return Answer(401)
        if kind == "list":
            return Answer(200, json.dumps(self._page(details)).encode())
        one = self.workouts.get(int(details["id"]))
        return Answer(404) if one is None or one.data is None else Answer(200, one.download())

    def _planned(self, *kinds: str) -> Answer | None:
        for kind in kinds:
            if self.plan[kind] and (planned := self.plan[kind].pop(0)) is not None:
                return planned
            if kind in self.always:
                return self.always[kind]
        return None

    def _new_token(self) -> str:
        def part(data: dict[str, object]) -> str:
            return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

        self.token_number += 1
        token = (f"{part({'alg': 'RS256'})}."
                 f"{part({'exp': time.time() + 86400, 'sub': f'TOKENMARKER{self.token_number}'})}.c2ln")
        self.tokens.add(token)
        return token

    def _page(self, query: dict[str, str]) -> list[dict[str, Any]]:
        first, last = query.get("startDate", "0000"), query.get("endDate", "9999")
        found = sorted((one for one in self.workouts.values()
                        if first <= one.start.date().isoformat() <= last),
                       key=lambda one: (one.start, one.number), reverse=True)
        start, limit = int(query["start"]), int(query["limit"])
        return [one.entry() for one in found[start:start + min(limit, self.page_limit or limit)]]


@contextmanager
def serving(folder: Path) -> Iterator[FakeGarmin]:
    """The server on a free port of 127.0.0.1, for as long as the block runs."""
    private, cert = folder / "key.pem", folder / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-keyout", str(private), "-out", str(cert), "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1"], check=True, capture_output=True)

    class Handler(BaseHTTPRequestHandler):
        def _any(self) -> None:
            answer = fake.answer(self.command, self.path, self.headers.get("Authorization", ""))
            time.sleep(answer.hang)
            try:
                self.send_response(answer.status)
                if answer.retry_after is not None:
                    self.send_header("Retry-After", answer.retry_after)
                self.send_header("Content-Length", str(len(answer.body)))
                self.end_headers()
                self.wfile.write(answer.body[:len(answer.body) // 2] if answer.cut else answer.body)
            except OSError:
                pass  # the client gave up
            self.close_connection = True

        do_GET = do_POST = _any

        def log_message(self, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(str(cert), str(private))
    httpd.socket = tls.wrap_socket(httpd.socket, server_side=True)
    fake = FakeGarmin(f"https://127.0.0.1:{httpd.server_address[1]}",
                      ssl.create_default_context(cafile=str(cert)))
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        httpd.shutdown()
        httpd.server_close()
