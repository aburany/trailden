"""The Garmin client and the key check, against a fake Garmin.

The leak test plants marker values everywhere Garmin's data could carry them (names, dates, places,
ids, the key, the token, error bodies, file names inside the ZIP, the FIT file itself) and runs every
outcome of the check. No marker may reach its output.
"""

from __future__ import annotations

import base64
import io
import json
import stat
import zipfile
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from trailden_connectors import download as garmin_download
from trailden_connectors import garmin_check
from trailden_connectors.errors import ConnectorError, ErrorCode
from trailden_connectors.garmin import BASE_URL, DOWNLOAD_PATH, SEARCH_PATH, TOKEN_PATH, GarminClient
from trailden_connectors.http import Response, _NoRedirects
from trailden_engine.testing.synth import Leg, Pause, Scenario, to_fit, to_gpx

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC).timestamp()
TODAY = date(2026, 12, 4)
KEY = "KEYMARKERzz1234567890abcdef"
ACTIVITY_ID = 55554444333

MARKERS = [KEY, "TOKENMARKER", str(ACTIVITY_ID), "ZZNAMEZZ", "ZZPLACEZZ", "2031-07-15", "47.1234",
           "19.6543", "987650123", "ZZDEVICEZZ", "BODYMARKER", "connectapi", "ApiKey", "Bearer"]

SCENARIO = Scenario(
    (Leg(600, 3.0, heart_rate=150, power=1999, cadence=85, climb_m=12), Pause(60), Leg(300, 3.0)),
    start=datetime(2031, 7, 15, 6, 0, tzinfo=UTC),
    origin=(47.123456, 19.654321),
    serial_number=987650123,
    product_name="ZZDEVICEZZ",
)
FIT = to_fit(SCENARIO)


def jwt(expires_at: float, subject: str = "TOKENMARKER") -> str:
    def part(data: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'RS256'})}.{part({'exp': expires_at, 'sub': subject})}.c2lnTUFSS0VS"


def summary(activity_id: int = ACTIVITY_ID) -> dict[str, object]:
    return {
        "activityId": activity_id,
        "activityName": "ZZNAMEZZ morning run",
        "locationName": "ZZPLACEZZ",
        "startTimeLocal": "2031-07-15 08:00:00",
        "startLatitude": 47.123456,
        "startLongitude": 19.654321,
        "deviceId": 987650123,
        "activityType": {"typeKey": "running", "typeId": 1},
        "2031-07-15": "a key that is a date must not be shown",
    }


def zipped(members: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class FakeGarmin:
    """Answers like Garmin. ``plan`` overrides the answer per stage: a status, a body or an exception."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.token_requests = 0
        self.lists: Callable[[dict[str, list[str]]], list[dict[str, object]]] = lambda q: [summary()]
        self.download = zipped({f"../ZZNAMEZZ_{ACTIVITY_ID}_ACTIVITY.fit": FIT})
        self.plan: dict[str, list[Response | BaseException | None]] = {}  # None: the normal answer

    def __call__(self, method: str, url: str, headers: Mapping[str, str], *, stage: str,
                 max_bytes: int, timeout: float) -> Response:
        assert url.startswith(BASE_URL)
        self.calls.append((method, url, dict(headers)))
        planned = self.plan[stage].pop(0) if self.plan.get(stage) else None
        if isinstance(planned, BaseException):
            raise planned
        if planned is not None:
            return planned
        path = urlsplit(url).path
        if path == TOKEN_PATH:
            assert method == "POST"
            assert headers["Authorization"] == f"ApiKey {KEY}"
            self.token_requests += 1
            return Response(200, jwt(NOW + 24 * 3600, f"TOKENMARKER{self.token_requests}").encode())
        assert headers["Authorization"].startswith("Bearer ")
        if path == SEARCH_PATH:
            return Response(200, json.dumps(self.lists(parse_qs(urlsplit(url).query))).encode())
        if path == DOWNLOAD_PATH.format(activity_id=ACTIVITY_ID):
            return Response(200, self.download)
        return Response(404, b"BODYMARKER not found")


def run_check(fake: FakeGarmin, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
              argv: list[str] | None = None) -> tuple[int, str]:
    monkeypatch.setenv(garmin_check.KEY_VARIABLE, KEY)
    monkeypatch.setenv("HOME", str(tmp_path))
    lines: list[str] = []
    # The fake's tokens expire relative to NOW, so the check must run on that clock, not the real one
    # (with the real clock every test here failed once 5 Dec 2026 12:00 UTC had passed).
    code = garmin_check.main(argv or [], transport=fake, today=TODAY, out=lines.append, clock=lambda: NOW)
    return code, "\n".join(lines)


def assert_clean(text: str) -> None:
    for marker in MARKERS:
        assert marker not in text, f"marker {marker!r} leaked"


# --- the check ------------------------------------------------------------------------------------


def test_full_fit_file_is_recognised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    code, output = run_check(fake, tmp_path, monkeypatch)
    assert code == 0, output
    assert "token: ok" in output
    assert "workouts in the last 7 days: 1" in output
    assert "sport of the workout downloaded: running" in output
    assert "download: ok, a ZIP with 1 file(s): fit" in output
    assert "file: fit, FIT type: activity" in output
    assert "heart_rate" in output
    assert "power" in output
    assert "verdict: full FIT file: yes" in output
    assert "(other)" in output  # the date-shaped key was replaced, not shown
    assert_clean(output)


def test_details_print_the_structure_report_without_values(tmp_path: Path,
                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    code, output = run_check(FakeGarmin(), tmp_path, monkeypatch, ["--details"])
    assert code == 0
    assert '"fit_type": "activity"' in output
    assert_clean(output)


def test_the_list_asks_for_the_right_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    run_check(fake, tmp_path, monkeypatch)
    windows = [parse_qs(urlsplit(url).query) for _, url, _ in fake.calls
               if urlsplit(url).path == SEARCH_PATH]
    assert [(w["startDate"][0], w["endDate"][0]) for w in windows] == [
        ("2026-11-27", "2026-12-04"), ("2025-11-04", "2025-12-04"), ("2021-11-05", "2021-12-05")]


def test_a_gpx_only_download_is_not_a_full_fit_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    fake.download = zipped({"ZZNAMEZZ.gpx": to_gpx(SCENARIO)})
    code, output = run_check(fake, tmp_path, monkeypatch)
    assert code == 1
    assert "verdict: full FIT file: no" in output
    assert_clean(output)


def test_no_workouts_at_all(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    fake.lists = lambda q: []
    code, output = run_check(fake, tmp_path, monkeypatch)
    assert code == 1
    assert "no workout to download" in output


def test_an_older_workout_is_used_when_the_last_week_is_empty(tmp_path: Path,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    fake.lists = lambda q: [] if "startDate" in q else [summary()]
    code, output = run_check(fake, tmp_path, monkeypatch)
    assert code == 0, output
    assert "workouts in the last 7 days: 0" in output


def test_without_a_key_nothing_is_called(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    monkeypatch.delenv(garmin_check.KEY_VARIABLE, raising=False)
    lines: list[str] = []
    assert garmin_check.main([], transport=fake, today=TODAY, out=lines.append) == 2
    assert fake.calls == []
    assert "ops/set-secret.sh garmin" in "\n".join(lines)


FAILURES: dict[str, tuple[str, Response | BaseException, ErrorCode]] = {
    "key refused": ("token", Response(401, b"BODYMARKER " + KEY.encode()), ErrorCode.KEY_REJECTED),
    "forbidden": ("token", Response(403, b"BODYMARKER"), ErrorCode.FORBIDDEN),
    "rate limited": ("list", Response(429, b"BODYMARKER"), ErrorCode.RATE_LIMITED),
    "garmin down": ("download", Response(503, b"BODYMARKER"), ErrorCode.UNAVAILABLE),
    "odd status": ("list", Response(418, b"BODYMARKER"), ErrorCode.HTTP_ERROR),
    "network": ("token", OSError(f"can't reach {BASE_URL}{TOKEN_PATH} with ApiKey {KEY}"), ErrorCode.NETWORK),
    "bug in transport": ("list", RuntimeError(f"Bearer TOKENMARKER for {ACTIVITY_ID}"), ErrorCode.NETWORK),
    "not json": ("list", Response(200, b"<html>BODYMARKER ZZNAMEZZ</html>"), ErrorCode.BAD_RESPONSE),
    "json of the wrong shape": ("list", Response(200, b'{"ZZNAMEZZ": 1}'), ErrorCode.BAD_RESPONSE),
    "token not a jwt": ("token", Response(200, b"TOKENMARKER"), ErrorCode.BAD_TOKEN),
}


@pytest.mark.parametrize("name", list(FAILURES))
def test_failures_are_reported_by_code_only(name: str, tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    stage, answer, expected = FAILURES[name]
    fake = FakeGarmin()
    fake.plan[stage] = [answer]
    code, output = run_check(fake, tmp_path, monkeypatch)
    assert code == 2
    assert expected.value in output
    assert_clean(output)


@pytest.mark.parametrize("download", [
    b"BODYMARKER not a file",
    b"PK\x03\x04 BODYMARKER broken zip",
    zipped({f"ZZNAMEZZ_{i}.fit": b"x" for i in range(garmin_download.MAX_MEMBERS + 1)}),
    zipped({"ZZNAMEZZ.txt": b"BODYMARKER"}),
])
def test_odd_downloads_never_leak(download: bytes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    fake.download = download
    code, output = run_check(fake, tmp_path, monkeypatch)
    assert code in (1, 2)
    assert "verdict: full FIT file: yes" not in output
    assert_clean(output)


def test_the_history_questions_come_last_and_may_fail(tmp_path: Path,
                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    fake.plan["list"] = [None, Response(400, b"BODYMARKER"), None]
    code, output = run_check(fake, tmp_path, monkeypatch)
    assert code == 0, output
    assert output.index("verdict: full FIT file: yes") < output.index("1 year ago")
    assert "1 year ago, in a 30-day window: couldn't ask (http_error (stage list); http status 400)" in output
    assert "5 years ago, in a 30-day window: 1" in output
    assert_clean(output)


def test_a_bare_fit_file_is_accepted_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGarmin()
    fake.download = FIT
    code, output = run_check(fake, tmp_path, monkeypatch)
    assert code == 0
    assert "a single file" in output


def test_markers_really_are_in_what_the_fake_sends() -> None:
    # Guards the leak test itself.
    assert b"ZZDEVICEZZ" in FIT
    assert "ZZNAMEZZ" in json.dumps(summary())


# --- the client -----------------------------------------------------------------------------------


def client(fake: FakeGarmin, cache: Path | None, clock: float = NOW) -> GarminClient:
    return GarminClient(KEY, token_cache=cache, transport=fake, clock=lambda: clock)


def test_a_refused_token_gets_one_retry_with_a_fresh_one(tmp_path: Path) -> None:
    fake = FakeGarmin()
    fake.plan["list"] = [Response(401, b"BODYMARKER")]
    assert client(fake, None).search_activities() == [summary()]
    assert fake.token_requests == 2


def test_a_second_refusal_is_an_error(tmp_path: Path) -> None:
    fake = FakeGarmin()
    fake.plan["list"] = [Response(401, b""), Response(401, b"")]
    with pytest.raises(ConnectorError) as caught:
        client(fake, None).search_activities()
    assert caught.value.code is ErrorCode.TOKEN_REJECTED


def test_only_204_says_that_there_is_nothing() -> None:
    fake = FakeGarmin()
    fake.plan["list"] = [Response(204, b"")]
    assert client(fake, None).search_activities() == []


@pytest.mark.parametrize("body", [b"", b"null", b"{}", b"[" * 100_000, b"[1]", b"<html>BODYMARKER</html>"])
def test_a_list_that_is_none_is_a_bad_response(body: bytes) -> None:
    """Also nothing at all, and brackets without end (a ``RecursionError`` of the JSON reader)."""
    fake = FakeGarmin()
    fake.plan["list"] = [Response(200, body)]
    with pytest.raises(ConnectorError) as caught:
        client(fake, None).search_activities()
    assert caught.value.code is ErrorCode.BAD_RESPONSE
    assert "MARKER" not in str(caught.value)


def test_the_token_cache_is_private_and_reused(tmp_path: Path) -> None:
    cache = tmp_path / "token.json"
    fake = FakeGarmin()
    client(fake, cache).token()
    assert stat.S_IMODE(cache.stat().st_mode) == 0o600
    assert KEY not in cache.read_text()
    client(fake, cache).token()
    assert fake.token_requests == 1


def test_the_cache_is_renewed_an_hour_before_expiry(tmp_path: Path) -> None:
    cache = tmp_path / "token.json"
    fake = FakeGarmin()
    client(fake, cache).token()
    client(fake, cache, clock=NOW + 23.5 * 3600).token()
    assert fake.token_requests == 2


def test_the_cache_of_another_key_is_ignored(tmp_path: Path) -> None:
    cache = tmp_path / "token.json"
    fake = FakeGarmin()
    client(fake, cache).token()
    data = json.loads(cache.read_text())
    data["fingerprint"] = "0" * 64
    cache.write_text(json.dumps(data))
    client(fake, cache).token()
    assert fake.token_requests == 2


def test_an_expired_token_from_garmin_is_refused() -> None:
    fake = FakeGarmin()
    fake.plan["token"] = [Response(200, jwt(NOW - 1).encode())]
    with pytest.raises(ConnectorError) as caught:
        client(fake, None).token()
    assert caught.value.code is ErrorCode.BAD_TOKEN


def test_nothing_secret_in_repr_or_errors() -> None:
    fake = FakeGarmin()
    fake.plan["token"] = [OSError(f"ApiKey {KEY}")]
    garmin = client(fake, None)
    assert_clean(repr(garmin))
    with pytest.raises(ConnectorError) as caught:
        garmin.token()
    assert_clean(str(caught.value) + repr(caught.value) + json.dumps(caught.value.report()))
    assert caught.value.__cause__ is None


@pytest.mark.parametrize("key", ["", "   ", "two words"])
def test_an_unusable_key_is_refused_before_any_call(key: str) -> None:
    fake = FakeGarmin()
    with pytest.raises(ConnectorError) as caught:
        GarminClient(key, transport=fake)
    assert caught.value.code is ErrorCode.NO_KEY
    assert fake.calls == []


def test_redirects_are_never_followed() -> None:
    assert _NoRedirects().redirect_request(None, None, 302, "Found", {}, "https://elsewhere/") is None  # type: ignore[arg-type]


@pytest.mark.parametrize("stage", ["token", "list", "download"])
def test_a_refusal_carries_the_wait_garmin_asked_for(stage: str) -> None:
    fake = FakeGarmin()
    fake.plan = {stage: [Response(429, b"", retry_after=900)]}
    client = GarminClient(KEY, transport=fake, clock=lambda: NOW)

    def ask() -> None:
        client.search_activities()
        client.download_activity(ACTIVITY_ID)

    with pytest.raises(ConnectorError) as caught:
        ask()
    assert (caught.value.code, caught.value.retry_after) == (ErrorCode.RATE_LIMITED, 900)


@pytest.mark.parametrize(("name", "number"), [
    ("55554444333_ACTIVITY.fit", 55554444333), ("folder/123.fit", 123), ("../7_x.fit", 7),
    ("ZZNAMEZZ_123.fit", None), ("0123.fit", None), ("12345678901234567890.fit", None), ("123", None),
    ("123_/x.fit", None),
])
def test_only_the_leading_id_of_a_members_name_is_kept(name: str, number: int | None) -> None:
    _kind, files = garmin_download.unpack(zipped({name: b"x"}))
    assert [f.number for f in files] == [number]
