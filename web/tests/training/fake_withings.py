"""A made-up Withings: a local HTTPS server with its own certificate, on 127.0.0.1 and a free port only.

It keeps Withings' rules as its public pages state them, with a clock the test moves: a signature over a
number that works once; a code that works once, for 30 seconds, for one return address; an access token of
three hours; a new refresh token each time, the old one dead after eight hours or as soon as the new access
token is used. It can also be told to answer otherwise (``plan``, ``always``).

The real client talks to it over the real transport; only the host is swapped (``transport``). The client has
no setting for another server.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import ssl
import subprocess
import threading
import time
from collections import defaultdict
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

from trailden_connectors.form import FormReply, post_form
from trailden_connectors.withings import BASE_URL, MEASURE_PATH, NONCE_PATH, SLEEP_PATH, TOKEN_PATH

CLIENT_ID = "CLIENTMARKER0123456789"
CLIENT_SECRET = "SECRETMARKER0123456789"
PERSON = 77001122
RETURN = "https://trailden.wolfsden.zone/withings/return"
# Planted in what the server says or is told: none may reach a log, a page's error, a report or the database.
MARKERS = (CLIENT_ID, CLIENT_SECRET, "TOKENMARKER", "CODEMARKER", "BODYMARKER", "DEVICEMARKER", str(PERSON))
KINDS = {NONCE_PATH: "nonce", TOKEN_PATH: "token", MEASURE_PATH: "list", SLEEP_PATH: "nights"}
# What stands under one of the two dates of the nights' list, "a single call can span up to 7 days", read four
# ways: it is not enforced, a longer question is refused, or its answer is cut to the first or last 7 days.
NO_LIMIT, REFUSES, FIRST_WEEK, LAST_WEEK = "no limit", "refuses", "first week", "last week"
TOO_LONG = "too long"  # a longer question brings it down
INSIDE = "inside"  # refused as well; and only the nights that begin and end within the dates


@dataclass
class Group:
    """One weighing as the server has it."""

    number: int
    at: datetime
    kilograms: float
    changed: datetime
    origin: int = 0
    device: str = "DEVICEMARKER-1"
    more: dict[str, Any] = field(default_factory=dict)

    def entry(self) -> dict[str, Any]:
        return {"grpid": self.number, "attrib": self.origin, "date": int(self.at.timestamp()),
                "created": int(self.at.timestamp()), "modified": int(self.changed.timestamp()), "category": 1,
                "deviceid": self.device, "hash_deviceid": self.device, "comment": "BODYMARKER",
                "measures": [{"value": round(self.kilograms * 1000), "type": 1, "unit": -3}], **self.more}


@dataclass
class Bed:
    """One time in bed as the server has it."""

    number: int
    start: datetime
    end: datetime
    changed: datetime
    data: dict[str, Any]
    model: int = 32
    model_id: int = 63
    zone: str = "Europe/Budapest"
    more: dict[str, Any] = field(default_factory=dict)

    @property
    def date(self) -> str:
        return self.end.astimezone(ZoneInfo(self.zone)).date().isoformat()

    @property
    def evening(self) -> str:
        return self.start.astimezone(ZoneInfo(self.zone)).date().isoformat()

    def entry(self, asked: str) -> dict[str, Any]:
        """As the reference shows one. ``data`` holds the fields asked for, and one nobody asked for."""
        names = asked.split(",")
        return {"id": self.number, "timezone": self.zone, "model": self.model, "model_id": self.model_id,
                "startdate": int(self.start.timestamp()), "enddate": int(self.end.timestamp()),
                "date": self.date, "created": int(self.end.timestamp()),
                "modified": int(self.changed.timestamp()), "hash_deviceid": "DEVICEMARKER-2",
                "completed": True,
                "data": {**{name: value for name, value in self.data.items() if name in names},
                         "sleep_score": 81}, **self.more}


@dataclass
class Answer:
    """What the server says instead of the truth: an HTTP status, or a number in the body. ``cut``: half of
    the body; ``hang``: seconds before it answers; ``trickle``: seconds in which its headers come one by
    one."""

    status: int = 200
    number: int | None = None
    body: bytes = b"BODYMARKER 71.4 " + CLIENT_SECRET.encode()
    retry_after: str | None = None
    cut: bool = False
    hang: float = 0.0
    trickle: float = 0.0


@dataclass
class _Login:
    access: str
    ends: datetime
    kills: str | None = None  # the refresh token that dies when this access token is used


class FakeWithings:
    def __init__(self, base: str, context: ssl.SSLContext) -> None:
        self.base = base
        self.context = context
        self.now = datetime.fromisoformat("2026-12-20T08:00:00+00:00")
        self.reset()

    def reset(self) -> None:
        self.groups: dict[int, Group] = {}
        self.beds: dict[int, Bed] = {}
        self.week_rule = NO_LIMIT
        self.changes_reach: timedelta | None = None  # a list of changes holds only nights of so lately
        self.asked: list[tuple[str, dict[str, str]]] = []
        self.plan: dict[str, list[Answer | None]] = defaultdict(list)
        self.always: dict[str, Answer] = {}
        self.page_size = 1000
        self.nonces: set[str] = set()
        self.codes: dict[str, datetime] = {}
        self.refreshes: dict[str, datetime] = {}  # and when each dies
        self.logins: dict[str, _Login] = {}
        self.scope = "user.metrics,user.activity"
        self.revoked: list[str] = []  # whose permission was taken back
        self.list_takes = 0.0  # seconds for each answer of the list
        self.undated_from: datetime | None = None  # how far back a list asked for without dates goes
        self.person = PERSON
        self.number = 0

    # --- for the tests

    def weigh(self, number: int, at: datetime, kilograms: float, **more: Any) -> None:
        self.groups[number] = Group(number, at, kilograms, self.now, **more)

    def correct(self, number: int, **changes: Any) -> None:
        for name, value in changes.items():
            setattr(self.groups[number], name, value)
        self.groups[number].changed = self.now

    def sleep(self, number: int, start: datetime, end: datetime, **more: Any) -> None:
        """A night, or a nap: nine tenths of the time asleep, unless ``data`` says otherwise."""
        asleep = int((end - start).total_seconds() * 0.9)
        data = {"total_timeinbed": int((end - start).total_seconds()), "total_sleep_time": asleep,
                "lightsleepduration": asleep // 2, "deepsleepduration": asleep // 4,
                "remsleepduration": asleep - asleep // 2 - asleep // 4, "wakeupduration": 1800,
                "wakeupcount": 2, "out_of_bed_count": 1, "sleep_latency": 600, "hr_average": 51,
                "hr_min": 44, "rr_average": 14, "snoring": 300, "rmssd_start_avg": 41,
                "rmssd_end_avg": 55, **more.pop("data", {})}
        self.beds[number] = Bed(number, start, end, self.now, data, **more)

    def correct_night(self, number: int, **data: Any) -> None:
        self.beds[number].data.update(data)
        self.beds[number].changed = self.now

    def new_code(self) -> str:
        self.number += 1
        code = f"CODEMARKER{self.number}"
        self.codes[code] = self.now + timedelta(seconds=30)
        return code

    def count(self, kind: str) -> int:
        return sum(1 for asked, _ in self.asked if asked == kind)

    def lists(self) -> list[dict[str, str]]:
        return [form for kind, form in self.asked if kind == "list"]

    def night_lists(self) -> list[dict[str, str]]:
        return [form for kind, form in self.asked if kind == "nights"]

    def transport(self, url: str, form: Mapping[str, str], headers: Mapping[str, str], *, stage: str,
                  max_bytes: int, timeout: float, whole: float) -> FormReply:
        assert url.startswith(BASE_URL + "/"), "the client asked another host"
        return post_form(self.base + url.removeprefix(BASE_URL), form, headers, stage=stage,
                         max_bytes=max_bytes, timeout=timeout, whole=whole, context=self.context)

    # --- the server

    def answer(self, path: str, form: dict[str, str], authorization: str) -> Answer:
        kind = KINDS.get(path, "unknown")
        self.asked.append((kind, form))
        planned = self.plan[kind].pop(0) if self.plan[kind] else self.always.get(kind)
        if planned is not None:
            if planned.number is not None:
                return Answer(body=json.dumps({"status": planned.number, "body": {}, "error": "BODYMARKER"})
                              .encode(), cut=planned.cut, hang=planned.hang)
            return planned
        said: dict[str, Any] | int = 404
        if kind == "nonce":
            said = self._nonce(form)
        elif kind == "token":
            said = self._token(form)
        elif kind == "list":
            said = self._list(form, authorization.removeprefix("Bearer "))
        elif kind == "nights":
            said = self._nights(form, authorization.removeprefix("Bearer "))
        if isinstance(said, int):
            return Answer(body=json.dumps({"status": said, "body": {}, "error": "BODYMARKER"}).encode())
        return Answer(body=json.dumps({"status": 0, "body": said}).encode())

    def _signed(self, form: dict[str, str], *names: str) -> bool:
        text = ",".join(form.get(name, "") for name in names)
        right = hmac.new(CLIENT_SECRET.encode(), text.encode(), hashlib.sha256).hexdigest()
        return form.get("client_id") == CLIENT_ID and hmac.compare_digest(form.get("signature", ""), right)

    def _nonce(self, form: dict[str, str]) -> dict[str, Any] | int:
        if form.get("action") != "getnonce" or not self._signed(form, "action", "client_id", "timestamp"):
            return 503
        self.number += 1
        self.nonces.add(f"nonce{self.number}")
        return {"nonce": f"nonce{self.number}"}

    def _token(self, form: dict[str, str]) -> dict[str, Any] | int:
        if not self._signed(form, "action", "client_id", "nonce") or form["nonce"] not in self.nonces:
            return 503
        self.nonces.discard(form["nonce"])
        if form["action"] == "revoke":
            if form["userid"] != str(self.person):
                return 293
            self.revoked.append(form["userid"])
            self.logins, self.refreshes = {}, {}
            return {}
        if form["action"] == "getdemoaccess":
            assert form["scope_oauth2"] == "user.metrics,user.activity"
            self.number += 1
            access = f"ATOKENMARKER{self.number}"
            self.logins[access] = _Login(access, self.now + timedelta(hours=3))
            return {"access_token": access, "refresh_token": "RTOKENMARKER-demo", "expires_in": 10800}
        if form["action"] != "requesttoken":
            return 503
        spent: str | None = None
        if form["grant_type"] == "authorization_code":
            ends = self.codes.pop(form["code"], None)
            if ends is None or self.now > ends or form["redirect_uri"] != RETURN:
                return 503
        else:
            spent = form["refresh_token"]
            if spent not in self.refreshes or self.now > self.refreshes[spent]:
                return 503
            self.refreshes[spent] = min(self.refreshes[spent], self.now + timedelta(hours=8))
        self.number += 1
        access, refresh = f"ATOKENMARKER{self.number}", f"RTOKENMARKER{self.number}"
        self.refreshes[refresh] = self.now + timedelta(days=365)
        self.logins[access] = _Login(access, self.now + timedelta(hours=3), spent)
        return {"userid": self.person, "access_token": access, "refresh_token": refresh,
                "scope": self.scope, "expires_in": 10800, "token_type": "Bearer", "csrf_token": "BODYMARKER"}

    def _let_in(self, access: str) -> bool:
        login = self.logins.get(access)
        if login is None or self.now > login.ends:
            return False
        if login.kills is not None:
            self.refreshes.pop(login.kills, None)
        return True

    def _nights(self, form: dict[str, str], access: str) -> dict[str, Any] | int:
        if not self._let_in(access):
            return 401
        if "user.activity" not in self.scope:
            return 277
        assert form["action"] == "getsummary"
        assert ("lastupdate" in form) != ("startdateymd" in form and "enddateymd" in form)
        found = sorted(self.beds.values(), key=lambda one: one.start)
        if "lastupdate" in form:
            found = [one for one in found if one.changed.timestamp() >= int(form["lastupdate"])
                     and (self.changes_reach is None or self.now - one.end < self.changes_reach)]
        else:
            first, last = (date.fromisoformat(form[name]) for name in ("startdateymd", "enddateymd"))
            if (last - first).days > 7 and self.week_rule == TOO_LONG:
                return 522
            if (last - first).days > 7 and self.week_rule in (REFUSES, INSIDE):
                return 503
            if self.week_rule == FIRST_WEEK:
                last = min(last, first + timedelta(days=7))
            if self.week_rule == LAST_WEEK:
                first = max(first, last - timedelta(days=7))
            found = [one for one in found if first.isoformat() <= one.date <= last.isoformat() and (
                self.week_rule != INSIDE or one.evening >= first.isoformat())]
        offset = int(form.get("offset", "0"))
        page = found[offset:offset + self.page_size]
        rest = offset + len(page) < len(found)
        return {"series": [one.entry(form["data_fields"]) for one in page], "more": rest,
                "offset": offset + len(page) if rest else 0}

    def _list(self, form: dict[str, str], access: str) -> dict[str, Any] | int:
        if not self._let_in(access):
            return 401
        assert (form["action"], form["meastypes"], form["category"]) == ("getmeas", "1", "1")
        time.sleep(self.list_takes)
        found = sorted(self.groups.values(), key=lambda one: one.at, reverse=True)
        if "lastupdate" in form:
            found = [one for one in found if one.changed.timestamp() >= int(form["lastupdate"])]
        if "startdate" in form:
            found = [one for one in found
                     if int(form["startdate"]) <= one.at.timestamp() <= int(form["enddate"])]
        elif "lastupdate" not in form and self.undated_from is not None:
            found = [one for one in found if one.at >= self.undated_from]
        first = int(form.get("offset", "0"))
        page = found[first:first + self.page_size]
        rest = first + len(page) < len(found)
        return {"updatetime": int(self.now.timestamp()), "timezone": "Europe/Budapest",
                "measuregrps": [one.entry() for one in page],
                **({"more": 1, "offset": first + len(page)} if rest else {})}


@contextmanager
def running(folder: Path) -> Iterator[FakeWithings]:
    certificate, key = folder / "cert.pem", folder / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-nodes", "-keyout", str(key), "-out", str(certificate), "-days", "2", "-subj",
                    "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"], check=True,
                   capture_output=True)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length", "0"))
            form = dict(parse_qsl(self.rfile.read(size).decode(), keep_blank_values=True))
            said = fake.answer(self.path, form, self.headers.get("Authorization", ""))
            if said.hang:
                time.sleep(said.hang)
            self.send_response(said.status)
            for number in range(int(said.trickle * 10)):
                time.sleep(0.1)
                self.send_header(f"X-{number}", "BODYMARKER")
                self.flush_headers()
            self.send_header("Content-Length", str(len(said.body)))
            if said.retry_after is not None:
                self.send_header("Retry-After", said.retry_after)
            if said.status in (301, 302):
                self.send_header("Location", "https://example.invalid/BODYMARKER")
            self.end_headers()
            self.wfile.write(said.body[:len(said.body) // 2] if said.cut else said.body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(certificate, key)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    fake = FakeWithings(f"https://127.0.0.1:{server.server_address[1]}",
                        ssl.create_default_context(cafile=str(certificate)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
