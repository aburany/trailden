"""The token check on its own: no Django requests, no database, no network."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jwt
import pytest
from access_helpers import (
    AUD,
    ISSUER,
    OWNER,
    TEAM,
    Clock,
    FakeCloudflare,
    KeyPair,
    claims,
    hand_built_token,
    keys_reply,
    make_key,
    token_for,
)

from trailden_web import access
from trailden_web.access import (
    AccessConfig,
    AccessDenied,
    AccessVerifier,
    KeyStore,
    LoginUnavailable,
    Reason,
)


@pytest.fixture
def cloud(key_a: KeyPair, key_b: KeyPair) -> FakeCloudflare:
    return FakeCloudflare(body=keys_reply(key_a, key_b))


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def verifier(cloud: FakeCloudflare, clock: Clock) -> AccessVerifier:
    config = AccessConfig(team_domain=TEAM, audience=AUD,
                          allowed_emails=frozenset({OWNER, "kim@example.invalid"}))
    return AccessVerifier(config, KeyStore(TEAM, transport=cloud, clock=clock))


def refused(verifier: AccessVerifier, token: str | None) -> Reason:
    with pytest.raises(AccessDenied) as caught:
        verifier.verify(token)
    return caught.value.reason


# --- the happy path ---------------------------------------------------------------------------------

def test_valid_token_gives_the_email(verifier: AccessVerifier, key_a: KeyPair) -> None:
    assert verifier.verify(token_for(key_a)) == OWNER


def test_email_is_compared_without_regard_to_case(verifier: AccessVerifier, key_a: KeyPair) -> None:
    token = token_for(key_a, claims(email="Owner@EXAMPLE.invalid"))
    assert verifier.verify(token) == OWNER


@pytest.mark.parametrize("aud", [AUD, [AUD], ["other", AUD]])
def test_audience_as_string_or_list(verifier: AccessVerifier, key_a: KeyPair, aud: Any) -> None:
    assert verifier.verify(token_for(key_a, claims(aud=aud))) == OWNER


def test_a_minute_of_clock_difference_is_allowed(verifier: AccessVerifier, key_a: KeyPair) -> None:
    now = int(time.time())
    assert verifier.verify(token_for(key_a, claims(exp=now - 30))) == OWNER
    assert verifier.verify(token_for(key_a, claims(nbf=now + 30))) == OWNER


def test_tokens_are_checked_against_the_key_they_name(verifier: AccessVerifier, key_b: KeyPair) -> None:
    assert verifier.verify(token_for(key_b)) == OWNER


# --- refusals ---------------------------------------------------------------------------------------

def test_signature_from_another_key_is_refused_even_when_the_kid_is_a_known_one(
        verifier: AccessVerifier, key_a: KeyPair, key_b: KeyPair) -> None:
    # Key B signs and claims to be key A. Both keys are known: only the named one may be tried.
    assert refused(verifier, token_for(key_b, kid=key_a.kid)) is Reason.BAD_SIGNATURE


def test_forged_signature(verifier: AccessVerifier, key_a: KeyPair) -> None:
    head, body, signature = token_for(key_a).split(".")
    forged = f"{head}.{body}.{'A' * len(signature)}"
    assert refused(verifier, forged) is Reason.BAD_SIGNATURE


def test_a_changed_body_is_refused(verifier: AccessVerifier, key_a: KeyPair) -> None:
    head, _body, signature = token_for(key_a).split(".")
    other = token_for(key_a, claims(email="intruder@example.invalid")).split(".")[1]
    assert refused(verifier, f"{head}.{other}.{signature}") is Reason.BAD_SIGNATURE


def test_wrong_kid(verifier: AccessVerifier, key_a: KeyPair) -> None:
    assert refused(verifier, token_for(key_a, kid="not-a-known-key")) is Reason.UNKNOWN_KID


def test_missing_or_odd_kid(verifier: AccessVerifier, key_a: KeyPair) -> None:
    no_kid = jwt.encode(claims(), key_a.private, algorithm="RS256")
    assert refused(verifier, no_kid) is Reason.UNKNOWN_KID
    # The library refuses to make such a token and to read one: it is simply not a token.
    number_kid = hand_built_token({"alg": "RS256", "typ": "JWT", "kid": 5}, claims())
    assert refused(verifier, number_kid) is Reason.MALFORMED


@dataclass(frozen=True)
class FromNow:
    """A time claim as seconds from the moment the test RUNS. A parameter is built when pytest collects the
    tests, and a full run can take more than an hour: "an hour from now" taken then is in the past by the time
    its test runs (14 Dec)."""

    seconds: int


@pytest.mark.parametrize(("overrides", "reason"), [
    ({"exp": FromNow(-3600)}, Reason.EXPIRED),
    ({"exp": FromNow(-120)}, Reason.EXPIRED),
    ({"nbf": FromNow(3600)}, Reason.NOT_YET_VALID),
    ({"iat": FromNow(3600)}, Reason.NOT_YET_VALID),
    ({"iss": "https://other.cloudflareaccess.com"}, Reason.WRONG_ISSUER),
    ({"iss": ISSUER + "/"}, Reason.WRONG_ISSUER),
    ({"aud": ["someone-else"]}, Reason.WRONG_AUDIENCE),
    ({"aud": "someone-else"}, Reason.WRONG_AUDIENCE),
    ({"aud": []}, Reason.MISSING_CLAIM),
    ({"aud": None}, Reason.MISSING_CLAIM),
    ({"exp": None}, Reason.MISSING_CLAIM),
    ({"iat": None}, Reason.MISSING_CLAIM),
    ({"iss": None}, Reason.MISSING_CLAIM),
    ({"type": "org"}, Reason.WRONG_TYPE),
    ({"type": None}, Reason.WRONG_TYPE),
    ({"sub": ""}, Reason.SERVICE_TOKEN),
    ({"sub": None}, Reason.SERVICE_TOKEN),
    ({"common_name": "0123456789abcdef.access"}, Reason.SERVICE_TOKEN),
    ({"email": "someone-else@example.invalid"}, Reason.EMAIL_NOT_ALLOWED),
    ({"email": None}, Reason.NO_EMAIL),
    ({"email": ""}, Reason.NO_EMAIL),
    ({"email": "\u212aim@example.invalid"}, Reason.EMAIL_NOT_ALLOWED),  # Kelvin sign: lower-cases to "k"
])
def test_claims_that_are_refused(verifier: AccessVerifier, key_a: KeyPair, overrides: dict[str, Any],
                                 reason: Reason) -> None:
    now = int(time.time())
    given = {name: now + value.seconds if isinstance(value, FromNow) else value
             for name, value in overrides.items()}
    assert refused(verifier, token_for(key_a, claims(**given))) is reason


def test_a_service_token_has_no_email_but_is_named_as_one(verifier: AccessVerifier, key_a: KeyPair) -> None:
    service = claims(sub="", email=None, common_name="abc.access", type="app")
    assert refused(verifier, token_for(key_a, service)) is Reason.SERVICE_TOKEN


def test_alg_none(verifier: AccessVerifier, key_a: KeyPair) -> None:
    token = hand_built_token({"alg": "none", "typ": "JWT", "kid": key_a.kid}, claims())
    assert refused(verifier, token) is Reason.BAD_ALGORITHM


def test_hs256_signed_with_the_public_key(verifier: AccessVerifier, key_a: KeyPair) -> None:
    token = hand_built_token({"alg": "HS256", "typ": "JWT", "kid": key_a.kid}, claims(), key=key_a.public_pem)
    assert refused(verifier, token) is Reason.BAD_ALGORITHM


def test_another_rsa_algorithm(verifier: AccessVerifier, key_a: KeyPair) -> None:
    token = jwt.encode(claims(), key_a.private, algorithm="RS384", headers={"kid": key_a.kid})
    assert refused(verifier, token) is Reason.BAD_ALGORITHM


@pytest.mark.parametrize("token", [None, ""])
def test_no_token(verifier: AccessVerifier, token: str | None) -> None:
    assert refused(verifier, token) is Reason.MISSING_TOKEN


def test_the_deepest_header_that_fits_is_just_a_bad_token(verifier: AccessVerifier) -> None:
    import base64

    depth = 3000
    while True:
        header = base64.urlsafe_b64encode(b'{"a":' + b"[" * depth + b"]" * depth + b"}").rstrip(b"=").decode()
        if len(f"{header}.e30.AA") > 8192:
            break
        depth += 20
    header = base64.urlsafe_b64encode(b'{"a":' + b"[" * (depth - 20) + b"]" * (depth - 20) + b"}")
    token = f"{header.rstrip(b'=').decode()}.e30.AA"
    assert len(token) <= 8192
    assert refused(verifier, token) in (Reason.MALFORMED, Reason.BAD_ALGORITHM)  # a 403, never a crash


def test_a_recursion_error_inside_the_library_is_a_bad_token(verifier: AccessVerifier, key_a: KeyPair,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    def too_deep(*args: object, **kwargs: object) -> None:
        raise RecursionError

    token = token_for(key_a)
    monkeypatch.setattr(jwt, "get_unverified_header", too_deep)
    assert refused(verifier, token) is Reason.MALFORMED
    monkeypatch.undo()
    monkeypatch.setattr(jwt, "decode", too_deep)
    assert refused(verifier, token) is Reason.MALFORMED


@pytest.mark.parametrize("token", ["abc", "a.b.c", "....", "x" * 9000, "a.b.é"])
def test_things_that_are_not_tokens(verifier: AccessVerifier, token: str) -> None:
    assert refused(verifier, token) is Reason.MALFORMED


# --- the keys ---------------------------------------------------------------------------------------

def test_keys_are_downloaded_once_and_kept(verifier: AccessVerifier, cloud: FakeCloudflare, clock: Clock,
                                           key_a: KeyPair) -> None:
    verifier.verify(token_for(key_a))
    clock.now += access.KEY_TTL_S - 1
    verifier.verify(token_for(key_a))
    assert len(cloud.calls) == 1


def test_keys_are_downloaded_again_when_the_cache_time_is_up(verifier: AccessVerifier, cloud: FakeCloudflare,
                                                             clock: Clock,
                                                             key_a: KeyPair) -> None:
    verifier.verify(token_for(key_a))
    clock.now += access.KEY_TTL_S + 1
    verifier.verify(token_for(key_a))
    assert len(cloud.calls) == 2


def test_a_key_cloudflare_withdrew_passes_for_ten_minutes_at_most(clock: Clock, key_a: KeyPair,
                                                                  key_b: KeyPair) -> None:
    """Review 3, A4: keys can be rotated by hand at any time (Cloudflare's docs), and a withdrawn key was
    trusted until the cache was an hour old. Ten minutes now: about six downloads an hour per worker."""
    cloud = FakeCloudflare(body=keys_reply(key_a))
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=cloud, clock=clock))
    assert verifier.verify(token_for(key_a)) == OWNER
    cloud.body = keys_reply(key_b)  # key a is withdrawn
    clock.now += 599
    assert verifier.verify(token_for(key_a)) == OWNER  # still cached
    clock.now += 2  # 601 s
    assert refused(verifier, token_for(key_a)) is Reason.UNKNOWN_KID
    assert verifier.verify(token_for(key_b)) == OWNER
    assert len(cloud.calls) == 2


def test_an_unknown_kid_causes_one_download_at_most_once_a_minute(
        verifier: AccessVerifier, cloud: FakeCloudflare, clock: Clock, key_a: KeyPair) -> None:
    verifier.verify(token_for(key_a))  # download 1, at t=0
    unknown = token_for(key_a, kid="rotated-in")
    clock.now += 10
    assert refused(verifier, unknown) is Reason.UNKNOWN_KID
    clock.now += 40
    assert refused(verifier, unknown) is Reason.UNKNOWN_KID
    assert len(cloud.calls) == 1
    clock.now += 11  # 61 s after the last download
    assert refused(verifier, unknown) is Reason.UNKNOWN_KID
    assert len(cloud.calls) == 2
    clock.now += 5
    assert refused(verifier, unknown) is Reason.UNKNOWN_KID
    assert len(cloud.calls) == 2  # not asked again


def test_a_rotated_in_key_is_picked_up(cloud: FakeCloudflare, clock: Clock, key_a: KeyPair) -> None:
    new_key = make_key("key-new")
    cloud.body = keys_reply(key_a)
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=cloud, clock=clock))
    verifier.verify(token_for(key_a))
    cloud.body = keys_reply(key_a, new_key)
    clock.now += 61
    assert verifier.verify(token_for(new_key)) == OWNER
    assert len(cloud.calls) == 2


def test_keys_that_cannot_be_downloaded_mean_503_and_never_a_pass(
        verifier: AccessVerifier, cloud: FakeCloudflare, clock: Clock, key_a: KeyPair) -> None:
    cloud.fail = True
    with pytest.raises(LoginUnavailable):
        verifier.verify(token_for(key_a))
    # A failed download counts: it is not repeated within the minute.
    clock.now += 5
    with pytest.raises(LoginUnavailable):
        verifier.verify(token_for(key_a))
    assert len(cloud.calls) == 1
    cloud.fail = False
    clock.now += 61
    assert verifier.verify(token_for(key_a)) == OWNER
    assert len(cloud.calls) == 2


def test_old_keys_are_not_used_when_the_new_download_fails(
        verifier: AccessVerifier, cloud: FakeCloudflare, clock: Clock, key_a: KeyPair) -> None:
    verifier.verify(token_for(key_a))
    cloud.fail = True
    clock.now += access.KEY_TTL_S + 1
    with pytest.raises(LoginUnavailable):
        verifier.verify(token_for(key_a))


def test_a_failed_download_for_an_unknown_kid_is_503(
        verifier: AccessVerifier, cloud: FakeCloudflare, clock: Clock, key_a: KeyPair) -> None:
    verifier.verify(token_for(key_a))
    cloud.fail = True
    clock.now += 61
    with pytest.raises(LoginUnavailable):
        verifier.verify(token_for(key_a, kid="rotated-in"))


def test_after_a_failed_download_the_rest_of_the_minute_is_503_not_403(
        cloud: FakeCloudflare, clock: Clock, key_a: KeyPair) -> None:
    """Review 3, A3: Cloudflare rotates its key, and the first download of the new one fails. Until the next
    download is allowed (a minute), the honest answer is "the check can't be made" (503), not "your token is
    bad" (403)."""
    new_key = make_key("key-new")
    cloud.body = keys_reply(key_a)
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=cloud, clock=clock))
    assert verifier.verify(token_for(key_a)) == OWNER  # t=0: the keys are cached
    cloud.body, cloud.fail = keys_reply(key_a, new_key), True
    clock.now += 300
    with pytest.raises(LoginUnavailable):
        verifier.verify(token_for(new_key))
    cloud.fail = False
    for step in (1, 29, 29):  # 1, 30 and 59 s after the failed download
        clock.now += step
        with pytest.raises(LoginUnavailable):
            verifier.verify(token_for(new_key))
        assert verifier.verify(token_for(key_a)) == OWNER  # a key in the cache still works meanwhile
    assert len(cloud.calls) == 2
    clock.now += 2  # 61 s: the next download is allowed, and works
    assert verifier.verify(token_for(new_key)) == OWNER
    assert len(cloud.calls) == 3
    # It worked, so an unknown kid in the next minute is 403 again (the download said it isn't published).
    clock.now += 5
    assert refused(verifier, token_for(new_key, kid="nobody-published-this")) is Reason.UNKNOWN_KID


def _weak_key_reply() -> bytes:
    return keys_reply(make_key("weak", bits=1024))


def _encryption_key_reply(pair: KeyPair) -> bytes:
    import json

    return json.dumps({"keys": [{**pair.jwk, "use": "enc"}]}).encode()


def _private_key_reply(pair: KeyPair) -> bytes:
    import json

    from jwt.algorithms import RSAAlgorithm

    jwk = {**json.loads(RSAAlgorithm.to_jwk(pair.private)), "kid": pair.kid, "use": "sig", "alg": "RS256"}
    return json.dumps({"keys": [jwk]}).encode()


def _certificates_only_reply(pair: KeyPair) -> bytes:
    import json

    document = {"public_cert": {"kid": pair.kid, "cert": "x"}, "public_certs": [{"kid": pair.kid}]}
    return json.dumps(document).encode()


@pytest.mark.parametrize("make_body", [
    lambda pair: b"",
    lambda pair: b"not json",
    lambda pair: b"[]",
    lambda pair: b'{"keys": []}',
    lambda pair: b'{"keys": "x"}',
    lambda pair: b'{"keys": [1, "x", {}]}',
    lambda pair: b"[" * 100_000,
    lambda pair: _weak_key_reply(),
    lambda pair: _encryption_key_reply(pair),
    lambda pair: _private_key_reply(pair),
    lambda pair: _certificates_only_reply(pair),
])
def test_unusable_key_replies_mean_503(cloud: FakeCloudflare, clock: Clock, key_a: KeyPair,
                                       make_body: Any) -> None:
    cloud.body = make_body(key_a)
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=cloud, clock=clock))
    with pytest.raises(LoginUnavailable):
        verifier.verify(token_for(key_a))


@pytest.mark.parametrize("status", [301, 403, 404, 500])
def test_a_refused_download_means_503(cloud: FakeCloudflare, clock: Clock, key_a: KeyPair,
                                      status: int) -> None:
    cloud.status = status
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=cloud, clock=clock))
    with pytest.raises(LoginUnavailable):
        verifier.verify(token_for(key_a))


def test_one_broken_entry_does_not_hide_the_good_keys(cloud: FakeCloudflare, clock: Clock,
                                                      key_a: KeyPair) -> None:
    import json

    broken = {"kid": "broken", "kty": "RSA", "n": "x", "e": "y"}
    cloud.body = json.dumps({"keys": [broken, key_a.jwk]}).encode()
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=cloud, clock=clock))
    assert verifier.verify(token_for(key_a)) == OWNER


# --- the whole download has one deadline (review 3, A2) ---------------------------------------------------
#
# The transport's timeout counts per read: a reply that trickles in kept the worker until gunicorn killed it
# at 60 s, and the browser got gunicorn's 500 page instead of the promised 503 (a2_slow_keys_worker.py).


class SlowCloudflare(FakeCloudflare):
    """A keys address that answers only when ``release`` is set (or after ``hold`` seconds)."""

    def __init__(self, body: bytes, hold: float = 5.0) -> None:
        super().__init__(body=body)
        self.release = threading.Event()
        self.hold = hold

    def __call__(self, method: str, url: str, headers: Any, *, stage: str, max_bytes: int,  # type: ignore[override]
                 timeout: float) -> Any:
        reply = super().__call__(method, url, headers, stage=stage, max_bytes=max_bytes, timeout=timeout)
        self.release.wait(self.hold)
        return reply


@pytest.fixture
def short_deadline(monkeypatch: pytest.MonkeyPatch) -> float:
    monkeypatch.setattr(access, "KEYS_DEADLINE_S", 0.3, raising=False)
    return 0.3


def test_a_download_that_does_not_end_in_time_is_503_at_the_deadline(
        clock: Clock, key_a: KeyPair, short_deadline: float) -> None:
    slow = SlowCloudflare(keys_reply(key_a))
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=slow, clock=clock))
    started = time.monotonic()
    try:
        with pytest.raises(LoginUnavailable):
            verifier.verify(token_for(key_a))
        assert time.monotonic() - started < 2.0  # the deadline, not the slow reply (5 s)
    finally:
        slow.release.set()


def test_while_a_cut_off_download_still_runs_no_second_one_is_started(
        clock: Clock, key_a: KeyPair, short_deadline: float) -> None:
    slow = SlowCloudflare(keys_reply(key_a))
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    store = KeyStore(TEAM, transport=slow, clock=clock)
    verifier = AccessVerifier(config, store)
    try:
        with pytest.raises(LoginUnavailable):
            verifier.verify(token_for(key_a))
        clock.now += 61  # past the minute between two downloads
        with pytest.raises(LoginUnavailable):
            verifier.verify(token_for(key_a))
        assert len(slow.calls) == 1  # at most one download in flight, so cut-off ones can't pile up
    finally:
        slow.release.set()
    helper = store._fetching  # the first download ends now; what it brought is not used (it came too late)
    assert helper is not None
    helper.join(5)
    assert not helper.is_alive()
    clock.now += 61
    slow.hold = 0
    assert verifier.verify(token_for(key_a)) == OWNER
    assert len(slow.calls) == 2


def test_a_download_in_time_is_used_as_before(clock: Clock, key_a: KeyPair, short_deadline: float) -> None:
    slow = SlowCloudflare(keys_reply(key_a), hold=0.05)
    config = AccessConfig(team_domain=TEAM, audience=AUD, allowed_emails=frozenset({OWNER}))
    verifier = AccessVerifier(config, KeyStore(TEAM, transport=slow, clock=clock))
    assert verifier.verify(token_for(key_a)) == OWNER


def test_the_deadline_is_well_under_gunicorns_own_limit() -> None:
    """The web unit's ``--timeout`` kills a worker that answers nothing for that long (gunicorn's 500 page).
    The whole download must end well before: there is a database query after it, and the per-read timeout of
    the transport can't add to it any more."""
    unit = (Path(__file__).resolve().parents[2] / "ops" / "systemd" / "trailden-web.service").read_text()
    limit = int(re.search(r"--timeout (\d+)", unit).group(1))  # type: ignore[union-attr]
    deadline, per_step = access.KEYS_DEADLINE_S, access.KEYS_TIMEOUT_S
    assert deadline <= limit / 4
    assert per_step < deadline
