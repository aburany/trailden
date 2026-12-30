"""The Withings client's own rules, without a server: the signature, every status number, what an answer may
hold, and that nothing private is in an error. (Over a real connection: ``web/tests/training``.)"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from trailden_connectors import withings_login
from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.form import FormReply
from trailden_connectors.sealing import NoKey, Sealer
from trailden_connectors.withings import (
    BASE_URL,
    MEASURE_PATH,
    NONCE_PATH,
    TOKEN_PATH,
    Page,
    Tokens,
    WithingsClient,
    WithingsError,
    authorize_url,
)
from trailden_connectors.withings_login import LoginFile, LoginGone

ID, SECRET = "IDMARKER0123456789", "SECRETMARKER0123456789"
NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
TOKENS = Tokens("ACCESSMARKER1", "REFRESHMARKER1", NOW.timestamp() + 60, "77001")
SECRETS = ("MARKER", "77001", "71.4", "71400")
GIVEN = {"userid": 77001, "access_token": "ACCESSMARKER2", "refresh_token": "REFRESHMARKER2",
         "expires_in": 10800, "scope": "user.metrics", "token_type": "Bearer"}


class Server:
    """Answers by path; keeps what was asked."""

    def __init__(self, **answers: Any) -> None:
        self.answers: dict[str, Any] = {NONCE_PATH: ok({"nonce": "NONCEMARKER"}), TOKEN_PATH: ok(GIVEN)}
        self.asked: list[tuple[str, dict[str, str], dict[str, str]]] = []

    def __call__(self, url: str, form: Mapping[str, str], headers: Mapping[str, str], **_: Any) -> FormReply:
        assert url.startswith(BASE_URL + "/")
        path = url.removeprefix(BASE_URL)
        self.asked.append((path, dict(form), dict(headers)))
        answer = self.answers[path]
        if isinstance(answer, BaseException):
            raise answer
        assert isinstance(answer, FormReply)
        return answer


def ok(body: object, status: object = 0) -> FormReply:
    return FormReply(200, json.dumps({"status": status, "body": body, "error": "ZZTEXTMARKER"}).encode())


def client(server: Server) -> WithingsClient:
    return WithingsClient(ID, SECRET, transport=server, clock=NOW.timestamp)


def group(number: int = 5001, value: int = 71400, unit: int = -3, **changes: Any) -> dict[str, Any]:
    return {"grpid": number, "attrib": 0, "date": int(NOW.timestamp()) - 3600, "category": 1,
            "deviceid": "DEVICEMARKER", "measures": [{"value": value, "type": 1, "unit": unit}], **changes}


def listed(*groups: Any, **more: Any) -> Page:
    server = Server()
    server.answers[MEASURE_PATH] = ok({"updatetime": 1, "timezone": "ZONEMARKER", "measuregrps": list(groups),
                                       **more})
    return client(server).weights("ACCESSMARKER1")


# ------------------------------------------------------------------ the sign-in


def test_the_sign_in_address_asks_for_weight_and_sleep() -> None:
    parts = urlsplit(authorize_url(ID, "https://example.invalid/withings/return", "a state&more"))
    assert (parts.scheme, parts.netloc, parts.path) == (
        "https", "account.withings.com", "/oauth2_user/authorize2")
    assert parse_qs(parts.query) == {
        "response_type": ["code"], "client_id": [ID], "scope": ["user.metrics,user.activity"],
        "state": ["a state&more"], "redirect_uri": ["https://example.invalid/withings/return"]}


def test_a_code_becomes_a_login_and_the_secret_is_never_sent() -> None:
    server = Server()
    found = client(server).exchange("CODEMARKER", "https://example.invalid/withings/return")
    assert found == Tokens("ACCESSMARKER2", "REFRESHMARKER2", NOW.timestamp() + 10800, "77001")
    (first, nonce_form, _), (second, form, _) = server.asked
    assert (first, second) == (NONCE_PATH, TOKEN_PATH)
    stamp = str(int(NOW.timestamp()))
    assert nonce_form == {"action": "getnonce", "client_id": ID, "timestamp": stamp,
                          "signature": signed(f"getnonce,{ID},{stamp}")}
    assert form == {"action": "requesttoken", "client_id": ID, "nonce": "NONCEMARKER",
                    "signature": signed(f"requesttoken,{ID},NONCEMARKER"),
                    "grant_type": "authorization_code", "code": "CODEMARKER",
                    "redirect_uri": "https://example.invalid/withings/return"}
    assert SECRET not in repr(server.asked)


def signed(text: str) -> str:
    return hmac.new(SECRET.encode(), text.encode(), hashlib.sha256).hexdigest()


def test_a_renewal_sends_the_refresh_token_and_gives_both_new() -> None:
    server = Server()
    wanted = ("access_token", "refresh_token", "expires_in")
    server.answers[TOKEN_PATH] = ok({key: GIVEN[key] for key in wanted})
    found = client(server).refresh(TOKENS)
    assert (found.access, found.refresh, found.user_id) == ("ACCESSMARKER2", "REFRESHMARKER2", "77001")
    assert server.asked[1][1]["refresh_token"] == "REFRESHMARKER1"  # noqa: S105


@pytest.mark.parametrize("change", [
    {"access_token": None}, {"refresh_token": ""}, {"access_token": "two words"}, {"expires_in": 0},
    {"expires_in": "10800"}, {"expires_in": True}, {"userid": None}, {"access_token": "é"},
])
def test_an_odd_login_is_not_kept(change: dict[str, Any]) -> None:
    server = Server()
    server.answers[TOKEN_PATH] = ok(GIVEN | change)
    assert failure(lambda: client(server).exchange("CODE", "https://x.invalid/")).code is ErrorCode.BAD_TOKEN


def test_a_login_without_the_permission_for_weight_is_refused() -> None:
    server = Server()
    server.answers[TOKEN_PATH] = ok(GIVEN | {"scope": "user.info,user.activity"})
    assert failure(lambda: client(server).exchange("CODE", "https://x.invalid/")).code is ErrorCode.FORBIDDEN


@pytest.mark.parametrize("scope", ["user.metrics", "user.activity,user.metrics",
                                   "user.metrics user.activity"])
def test_weight_works_when_he_leaves_sleep_out(scope: str) -> None:
    server = Server()
    server.answers[TOKEN_PATH] = ok(GIVEN | {"scope": scope})
    assert client(server).exchange("CODE", "https://x.invalid/").access == "ACCESSMARKER2"


@pytest.mark.parametrize("said", [{}, [], None])  # the reference: "Response data", and nothing in it
def test_the_permission_is_taken_back_by_his_number(said: Any) -> None:
    server = Server()
    server.answers[TOKEN_PATH] = ok(said)
    client(server).revoke("77001")
    (_, first, _), (path, form, headers) = server.asked
    assert (first["action"], path, headers) == ("getnonce", TOKEN_PATH, {})
    assert form["signature"] == signed(f"{form['action']},{ID},NONCEMARKER")
    assert {**form, "signature": ""} == {"action": "revoke", "client_id": ID, "nonce": "NONCEMARKER",
                                         "signature": "", "userid": "77001"}
    server.answers[TOKEN_PATH] = ok({}, 293)
    assert failure(lambda: client(server).revoke("77001")).number == 293


def test_the_demo_account_gives_a_login_without_a_person() -> None:
    server = Server()
    server.answers[TOKEN_PATH] = ok({"access_token": "ACCESSMARKER3", "refresh_token": "R", "expires_in": 1})
    assert client(server).demo() == "ACCESSMARKER3"
    form = server.asked[1][1]
    assert form["signature"] == signed(f"{form['action']},{ID},NONCEMARKER")
    assert (form["action"], form["scope_oauth2"]) == ("getdemoaccess", "user.metrics,user.activity")
    server.answers[TOKEN_PATH] = ok({"access_token": 5})
    assert failure(client(server).demo).code is ErrorCode.BAD_TOKEN


@pytest.mark.parametrize(("identity", "secret"), [("", SECRET), (ID, ""), (ID, "a b"), (" ", " ")])
def test_without_both_secrets_nothing_is_asked(identity: str, secret: str) -> None:
    assert failure(lambda: WithingsClient(identity, secret)).code is ErrorCode.NO_KEY


# ------------------------------------------------------------------ every way to fail


def failure(call: Callable[[], object]) -> WithingsError:
    with pytest.raises(WithingsError) as caught:
        call()
    error = caught.value
    text = f"{error} {error!r} {error.args} {error.report()} {error.__cause__} {error.__dict__}"
    assert not [word for word in SECRETS if word in text]
    return error


@pytest.mark.parametrize(("number", "at_nonce", "at_token", "at_list"), [
    (401, "key_rejected", "token_rejected", "token_rejected"),
    (100, "key_rejected", "token_rejected", "token_rejected"),
    (503, "key_rejected", "token_rejected", "http_error"),
    (277, "forbidden", "forbidden", "forbidden"),
    (2555, "forbidden", "forbidden", "forbidden"),
    (601, "rate_limited", "rate_limited", "rate_limited"),
    (522, "service_unavailable", "service_unavailable", "service_unavailable"),
    # "Invalid params: check your tokens and your params": each end of each of the reference's ranges.
    *((number, "key_rejected", "token_rejected", "http_error") for number in (
        201, 213, 216, 218, 220, 221, 223, 225, 227, 230, 234, 236, 238, 240, 252, 254, 260, 267, 271, 272,
        275, 276, 283, 288, 290, 293, 295, 297, 300, 304, 321, 323, 353, 380, 382, 400, 501, 511, 523, 532,
        3017, 3019)),
    # "An error occurred", "Bad state", "Not implemented".
    *((number, "http_error", "http_error", "http_error") for number in (
        215, 219, 253, 305, 322, 354, 402, 500, 512, 524, 533, 2554, 2556, 3016, 3020)),
    (-7, "http_error", "http_error", "http_error"),
])
def test_every_status_number_in_the_body_has_a_code(number: int, at_nonce: str, at_token: str,
                                                    at_list: str) -> None:
    for path, wanted, call in (
            (NONCE_PATH, at_nonce, lambda c: c.refresh(TOKENS)),
            (TOKEN_PATH, at_token, lambda c: c.refresh(TOKENS)),
            (MEASURE_PATH, at_list, lambda c: c.weights("ACCESSMARKER1"))):
        server = Server()
        server.answers[path] = ok({"BODYMARKER": 71.4}, number)
        error = failure(lambda c=call, s=server: c(client(s)))  # type: ignore[misc]
        assert error.code.value == wanted
        assert error.number == (number if number > 0 else None)


@pytest.mark.parametrize(("status", "code"), [
    (401, "token_rejected"), (403, "forbidden"), (404, "not_found"), (429, "rate_limited"),
    (500, "service_unavailable"), (302, "http_error"),
])
def test_an_http_refusal_has_a_code_and_the_wait(status: int, code: str) -> None:
    server = Server()
    server.answers[MEASURE_PATH] = FormReply(status, b"", 900)
    error = failure(lambda: client(server).weights("ACCESSMARKER1"))
    assert (error.code.value, error.status, error.retry_after) == (code, status, 900)


@pytest.mark.parametrize("body", [
    b"", b"<html>BODYMARKER", b"[]", b"{}", b'{"status": "0", "body": {}}', b'{"status": 0}',
    b'{"status": 0, "body": []}', b'{"status": 0, "body": {}}', b'{"status": 0, "body": {"measuregrps": {}}}',
    b"[" * 100_000, b'{"status": 0, "body": {"measuregrps": [], "more": 1}}',
])
def test_an_answer_of_another_shape_is_refused(body: bytes) -> None:
    server = Server()
    server.answers[MEASURE_PATH] = FormReply(200, body)
    assert failure(lambda: client(server).weights("ACCESSMARKER1")).code is ErrorCode.BAD_RESPONSE


def test_any_other_failure_leaves_as_a_code() -> None:
    for raised, code in ((RuntimeError("ACCESSMARKER1 71.4"), ErrorCode.NETWORK),
                         (ConnectorError(ErrorCode.RESPONSE_TOO_LARGE, stage="weights"),
                          ErrorCode.RESPONSE_TOO_LARGE)):
        server = Server()
        server.answers[MEASURE_PATH] = raised
        assert failure(lambda s=server: client(s).weights("ACCESSMARKER1")).code is code  # type: ignore[misc]


# ------------------------------------------------------------------ what a list says


def test_the_list_is_asked_for_weight_alone() -> None:
    server = Server()
    server.answers[MEASURE_PATH] = ok({"measuregrps": []})
    client(server).weights("ACCESSMARKER1", changed_since=NOW, offset=40)
    client(server).weights("ACCESSMARKER1", days=(datetime(2020, 1, 1, tzinfo=UTC), NOW))
    (_, first, headers), (_, second, _) = server.asked
    assert first == {"action": "getmeas", "meastypes": "1", "category": "1", "offset": "40",
                     "lastupdate": str(int(NOW.timestamp()))}
    assert second == {"action": "getmeas", "meastypes": "1", "category": "1", "startdate": "1577836800",
                      "enddate": str(int(NOW.timestamp()))}
    assert headers == {"Authorization": "Bearer ACCESSMARKER1"}


def test_only_what_is_surely_his_is_kept_and_the_rest_counted() -> None:
    origins = {1: 0, 2: 8, 3: 2, 4: 7, 5: 1, 6: 1, 7: 4, 8: 99, 9: None, 10: "0", 11: True}
    page = listed(*(group(number, attrib=origin) for number, origin in origins.items()))
    assert [one.number for one in page.weighings] == [1, 2, 3, 4]
    assert (page.doubtful, page.others, page.odd) == (2, 2, 3)
    assert (page.not_his, page.unread) == ((5, 6, 7, 8), (9, 10, 11))


@pytest.mark.parametrize(("value", "unit", "kilograms"), [
    (71400, -3, "71.400"), (714, -1, "71.400"), (72, 0, "72.000"), (7, 1, "70.000"),
    (71400049, -6, "71.400"), (19999, -3, None), (400001, -3, None), (714, 0, None), (-71400, -3, None),
    (71400, -10, None), (71400, 4, None), (71.4, 0, None), ("71400", -3, None), (True, 0, None),
    (10**12 + 1, -9, None),
])
def test_a_weight_is_a_whole_number_and_a_power_of_ten(value: Any, unit: int, kilograms: str | None) -> None:
    page = listed(group(value=value, unit=unit))
    assert [one.kilograms for one in page.weighings] == ([] if kilograms is None else [Decimal(kilograms)])
    assert (page.odd, len(page.unread)) == ((0, 0) if kilograms is not None else (1, 1))
    assert page.not_his == ()  # one we have stays as it is


@pytest.mark.parametrize("date", [0, -1, None, "1700000000", 1.5, 2**40, int(NOW.timestamp()) + 90_000])
def test_a_time_that_cannot_be_is_not_kept(date: Any) -> None:
    page = listed(group(date=date))
    assert (page.weighings, page.odd) == ((), 1)


def test_a_goal_is_nothing_of_his_and_is_counted() -> None:
    page = listed(group(2, category=2), group(3, category=1594257200, attrib=1), group(4))
    assert ([one.number for one in page.weighings], page.not_his) == ([4], (2, 3))
    assert (page.doubtful, page.others, page.odd) == (0, 2, 0)


@pytest.mark.parametrize("measures", [[], [{"value": 200, "type": 6, "unit": -1}]])
def test_a_group_whose_weight_is_gone_is_as_good_as_not_listed(measures: Any) -> None:
    page = listed(group(1, measures=measures), group(4))
    assert ([one.number for one in page.weighings], page.not_his, page.unread) == ([4], (), ())
    assert (page.empty, page.odd, page.unnamed) == (1, 0, 0)


@pytest.mark.parametrize("measures", [
    None, {}, "x", [7], [{}], [{"type": "1", "value": 71400, "unit": -3}], [{"type": True}], [{"type": 1}],
    [{"value": 200, "type": 6, "unit": -1}, None], [{"value": "x", "type": 1, "unit": -3}],
])
def test_a_group_that_may_still_hold_a_weight_is_unreadable_not_empty(measures: Any) -> None:
    page = listed(group(1, measures=measures))
    assert (page.weighings, page.not_his, page.unread, page.empty, page.odd) == ((), (), (1,), 0, 1)


@pytest.mark.parametrize("odd", [
    b"7", b"null", b"{}", b'{"grpid": "5"}', b'{"grpid": 0}', b'{"grpid": ' + b"9" * 6000 + b"}",
    b'{"grpid": "\xff\xfe"}', b'{"comment": "\xc3(", "attrib": 0}', b"NaN",
])
def test_an_odd_entry_fails_alone(odd: bytes) -> None:
    good = json.dumps(group(4)).encode()
    server = Server()
    server.answers[MEASURE_PATH] = FormReply(
        200, b'{"status": 0, "body": {"measuregrps": [' + odd + b", " + good + b"]}}")
    page = client(server).weights("ACCESSMARKER1")
    assert ([one.number for one in page.weighings], page.unnamed, page.odd) == ([4], 1, 1)


def test_more_is_what_the_answer_says_not_how_full_it_is() -> None:
    for groups in ([], [group(4)]):
        server = Server()
        server.answers[MEASURE_PATH] = ok({"measuregrps": groups, "more": 1, "offset": 50})
        assert client(server).weights("ACCESSMARKER1", offset=40).next_offset == 50


@pytest.mark.parametrize(("more", "following"), [
    ({}, None), ({"more": 0, "offset": 9}, None), ({"more": False}, None), ({"more": 1, "offset": 9}, 9),
    ({"more": True, "offset": 1}, 1),
])
def test_more_says_where_to_go_on(more: dict[str, Any], following: int | None) -> None:
    assert listed(**more).next_offset == following


def test_a_list_that_never_moves_on_is_refused() -> None:
    server = Server()
    server.answers[MEASURE_PATH] = ok({"measuregrps": [], "more": 1, "offset": 40})
    assert failure(lambda: client(server).weights("A", offset=40)).code is ErrorCode.BAD_RESPONSE


def test_nothing_private_is_in_a_repr() -> None:
    page = listed(group())
    text = f"{page!r} {TOKENS!r} {client(Server())!r} {FormReply(200, b'BODYMARKER')!r}"
    assert not [word for word in SECRETS if word in text]


# ------------------------------------------------------------------ the login's file


SEALER = Sealer("a-made-up-key-that-is-long-enough-01")
FILE = "withings-login-7.json"


def clear_file(folder: Path) -> Path:
    """As v0.7.0 wrote it (``withings_login.py`` at 97782d7)."""
    path = folder / FILE
    path.write_text(json.dumps({"mark": "m1", "access": TOKENS.access, "refresh": TOKENS.refresh,
                                "expires_at": TOKENS.expires_at, "user_id": TOKENS.user_id}))
    path.chmod(0o600)
    return path


def test_no_word_of_the_login_is_in_its_file(tmp_path: Path) -> None:
    LoginFile(tmp_path, 7, SEALER).store("m1", TOKENS)
    stored = (tmp_path / FILE).read_bytes()
    assert not [word for word in (*SECRETS, TOKENS.access, TOKENS.refresh, TOKENS.user_id, "m1", "access")
                if word.encode() in stored]


def test_a_file_opens_for_its_athlete_and_key_only(tmp_path: Path) -> None:
    LoginFile(tmp_path, 7, SEALER).store("m1", TOKENS)
    stored = (tmp_path / FILE).read_bytes()
    (tmp_path / "withings-login-8.json").write_bytes(stored)
    assert LoginFile(tmp_path, 8, SEALER).read("m1") is None
    other = Sealer("another-made-up-key-that-is-long-01")
    assert LoginFile(tmp_path, 7, other).read("m1") is None
    assert LoginFile(tmp_path, 7, None).read("m1") is None
    (tmp_path / FILE).write_bytes(stored[:-1] + bytes([stored[-1] ^ 1]))
    assert LoginFile(tmp_path, 7, SEALER).read("m1") is None


def test_without_a_key_nothing_is_written_and_forgetting_works(tmp_path: Path) -> None:
    file = LoginFile(tmp_path, 7, SEALER)
    file.store("m1", TOKENS)
    keyless = LoginFile(tmp_path, 7, None)
    before = (tmp_path / FILE).read_bytes()
    with pytest.raises(NoKey):
        keyless.store("m2", TOKENS)
    assert ((tmp_path / FILE).read_bytes(), keyless.seal_clear()) == (before, False)
    keyless.forget()
    assert not (tmp_path / FILE).exists()


def test_a_login_in_the_clear_is_read_and_written_back_sealed_once(tmp_path: Path) -> None:
    path = clear_file(tmp_path)
    file = LoginFile(tmp_path, 7, SEALER)
    assert file.read("m1") == TOKENS
    assert LoginFile(tmp_path, 7, None).read("m1") is None
    assert (LoginFile(tmp_path, 7, None).seal_clear(), path.read_bytes()[:1]) == (False, b"{")
    assert file.seal_clear() is True
    sealed = path.read_bytes()
    assert (sealed[:1], TOKENS.access.encode() in sealed, file.read("m1")) == (b"\x01", False, TOKENS)
    assert (file.seal_clear(), path.read_bytes()) == (False, sealed)
    assert sorted(one.name for one in tmp_path.iterdir()) == [FILE, "withings-login-7.lock"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_login_in_the_clear_survives_a_disk_that_is_full(tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    clear_file(tmp_path)
    file = LoginFile(tmp_path, 7, SEALER)

    def full(*_: object) -> None:
        raise OSError(28, "no space")

    with monkeypatch.context() as patched:
        patched.setattr(withings_login.os, "replace", full)
        with pytest.raises(OSError, match="no space"):
            file.seal_clear()
    assert file.read("m1") == TOKENS
    assert (file.seal_clear(), file.read("m1")) == (True, TOKENS)


def test_the_login_file_is_his_own_and_comes_back_whole(tmp_path: Path) -> None:
    file = LoginFile(tmp_path, 7, SEALER)
    assert file.read("m1") is None
    file.store("m1", TOKENS)
    assert file.read("m1") == TOKENS
    assert file.read("m2") is None
    assert LoginFile(tmp_path, 8, SEALER).read("m1") is None
    assert {stat.S_IMODE(path.stat().st_mode) for path in tmp_path.iterdir()} == {0o600}
    assert not [word for word in SECRETS if word in repr(file)]


def test_a_renewal_never_overwrites_another_login(tmp_path: Path) -> None:
    file = LoginFile(tmp_path, 7, SEALER)
    file.store("m1", TOKENS)
    newer = Tokens("A2", "R2", 5.0, "77001")
    file.store("m2", newer)  # he connected again while the worker renewed the first one
    with pytest.raises(LoginGone):
        file.replace("m1", TOKENS)
    assert file.read("m2") == newer
    file.forget()
    with pytest.raises(LoginGone):
        file.replace("m2", TOKENS)
    assert [path.suffix for path in tmp_path.iterdir()] == [".lock"]
    file.forget()  # twice is fine
    LoginFile(tmp_path / "missing", 7, SEALER).forget()  # no folder, nothing to forget


def test_a_try_out_changes_nothing_and_says_when_there_is_no_room(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    file = LoginFile(tmp_path, 7, SEALER)
    file.store("m1", TOKENS)
    file.try_out("m1")
    assert file.read("m1") == TOKENS
    assert sorted(path.name for path in tmp_path.iterdir()) == ["withings-login-7.json",
                                                                "withings-login-7.lock"]
    with pytest.raises(LoginGone):
        file.try_out("m2")

    def full(_: int) -> None:
        raise OSError(28, "no room")

    monkeypatch.setattr(withings_login.os, "fsync", full)
    with pytest.raises(OSError, match="no room"):
        file.try_out("m1")
    assert file.read("m1") == TOKENS


def test_whose_files_are_there(tmp_path: Path) -> None:
    for name in ("withings-login-12.json", "withings-login-7.json", "withings-login-7.lock",
                 "withings-login-8.json.new", "withings-login-x.json", "other.json"):
        (tmp_path / name).write_text("{}")
    assert LoginFile.athletes(tmp_path) == [7, 12]
    assert LoginFile.athletes(tmp_path / "none") == []


@pytest.mark.parametrize("step", ["fsync", "replace"])
def test_a_write_that_fails_leaves_the_old_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 step: str) -> None:
    file = LoginFile(tmp_path, 7, SEALER)
    file.store("m1", TOKENS)

    def full(*_: object) -> None:
        raise OSError(28, "no space")

    with monkeypatch.context() as patched:
        patched.setattr(withings_login.os, step, full)
        with pytest.raises(OSError, match="no space"):
            file.replace("m1", Tokens("A2", "R2", 5.0, "77001"))
    assert file.read("m1") == TOKENS
    file.replace("m1", Tokens("A2", "R2", 5.0, "77001"))  # what the failed one left is no hindrance
    assert file.read("m1") == Tokens("A2", "R2", 5.0, "77001")


@pytest.mark.parametrize("content", [b"", b"{", b"[]", b'{"mark": "m1"}', b"\xff\xfe",
                                     b'{"mark":"m1","access":"a","refresh":"r","user_id":"u","expires_at":NaN}'])
def test_a_broken_file_reads_as_no_login(tmp_path: Path, content: bytes) -> None:
    (tmp_path / "withings-login-7.json").write_bytes(content)
    assert LoginFile(tmp_path, 7, SEALER).seal_clear() is False  # nor is it written anew
    assert LoginFile(tmp_path, 7, SEALER).read("m1") is None


def test_a_folder_that_cannot_be_written_is_an_error_and_never_silent(tmp_path: Path) -> None:
    file = LoginFile(tmp_path / "missing", 7, SEALER)
    with pytest.raises(FileNotFoundError):
        file.store("m1", TOKENS)
    assert os.listdir(tmp_path) == []
