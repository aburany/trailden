"""The login check: every request must carry a valid Cloudflare Access application token.

Cloudflare Access sits in front of the app and puts a signed token (a JWT) in the request header
``Cf-Access-Jwt-Assertion``. The app checks that token itself, because the check at the edge only helps
as long as nobody can reach the app another way. The rules are listed in web/README.md, with the
Cloudflare pages they come from.

Two parts in this module:

- ``KeyStore`` and ``AccessVerifier`` know nothing about requests or the database. They turn a token
  string into a verified email, or raise ``AccessDenied`` (403) or ``LoginUnavailable`` (503).
- ``AccessMiddleware`` applies them to every request except ``GET /healthz``.

Nothing here ever logs or returns a token, an email or a library's error text: a refusal is a fixed
reason code, and that is all that is logged about it. A keys download that fails adds one line that says what
kind of failure it was (an error's class, a status number).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, cast

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from django.conf import settings
from django.core.exceptions import DisallowedHost
from django.db import Error as DatabaseError
from django.http import HttpRequest, HttpResponse, HttpResponseBase
from jwt.algorithms import RSAAlgorithm

from trailden_connectors.errors import ConnectorError
from trailden_connectors.http import Response, Transport, urllib_transport
from trailden_web.envconf import normalize_email

if TYPE_CHECKING:
    from trailden_web.core.models import Athlete

LOGGER = logging.getLogger("trailden_web.access")

HEADER_NAME = "Cf-Access-Jwt-Assertion"
HEALTH_PATH = "/healthz"

KEYS_URL = "https://{team}/cdn-cgi/access/certs"
KEYS_STAGE = "access_keys"
KEYS_TIMEOUT_S = 5.0  # for each step of the download (connect, each read): the transport's own timeout
# For the whole download: DNS, connecting, TLS and a reply that trickles in. Far under gunicorn's --timeout
# (60 s, ops/systemd/trailden-web.service), past which the worker is killed and the browser gets gunicorn's
# 500 page instead of the 503 below. The real reply is a few kilobytes and comes in well under a second.
KEYS_DEADLINE_S = 10.0
KEYS_MAX_BYTES = 256 * 1024  # the real reply is a few kilobytes: it lists keys and their certificates
KEYS_MAX_COUNT = 20
# Keys are cached for 10 minutes. Cloudflare can withdraw a key at any time (a rotation by hand), and a
# withdrawn key passes for as long as it is cached: an hour was too long (review 3, A4). About six downloads
# an hour per worker.
KEY_TTL_S = 600.0
KEY_REFETCH_GAP_S = 60.0  # at most one download per minute, also after a failed one
MIN_RSA_BITS = 2048

TOKEN_MAX_CHARS = 8192
KID_MAX_CHARS = 128
LEEWAY_S = 60
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud"]


class Reason(StrEnum):
    """Why a request was refused. These codes are the only thing ever logged about a refusal."""

    MISSING_TOKEN = "access_missing_token"  # noqa: S105 (a reason code)
    MALFORMED = "access_malformed"
    BAD_ALGORITHM = "access_bad_algorithm"
    UNKNOWN_KID = "access_unknown_kid"
    BAD_SIGNATURE = "access_bad_signature"
    EXPIRED = "access_expired"
    NOT_YET_VALID = "access_not_yet_valid"
    WRONG_ISSUER = "access_wrong_issuer"
    WRONG_AUDIENCE = "access_wrong_audience"
    MISSING_CLAIM = "access_missing_claim"
    INVALID_TOKEN = "access_invalid_token"  # noqa: S105 (a reason code)
    WRONG_TYPE = "access_wrong_type"
    SERVICE_TOKEN = "access_service_token"  # noqa: S105 (a reason code)
    NO_EMAIL = "access_no_email"
    EMAIL_NOT_ALLOWED = "access_email_not_allowed"
    KEYS_UNAVAILABLE = "access_keys_unavailable"
    NOT_CONFIGURED = "access_not_configured"
    DATABASE_UNAVAILABLE = "access_database_unavailable"
    BAD_HOST = "access_bad_host"  # GET /healthz with a Host header that is not an allowed host


class AccessDenied(Exception):
    """The request has no valid token: answer 403."""

    def __init__(self, reason: Reason) -> None:
        self.reason = reason
        super().__init__(reason.value)


class LoginUnavailable(Exception):
    """The check could not be made (no keys, no configuration, no database): answer 503."""

    def __init__(self, reason: Reason = Reason.KEYS_UNAVAILABLE) -> None:
        self.reason = reason
        super().__init__(reason.value)


# --- keys -------------------------------------------------------------------------------------------

class KeysTooSlow(Exception):
    """The keys download did not end by ``KEYS_DEADLINE_S``."""


class KeysStillFetching(Exception):
    """A keys download that was cut off still runs: no second one is started."""


class _DownloadFailed(Exception):
    """A keys download that ended, but not with keys: ``kind`` is a fixed word for the log."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(kind)


def _public_keys(document: object) -> dict[str, RSAPublicKey]:
    """The signing keys from Cloudflare's reply. Only the ``keys`` list is read.

    The reply also holds ``public_cert`` and ``public_certs``; they are ignored on purpose.
    """
    if not isinstance(document, dict):
        return {}
    entries = document.get("keys")
    if not isinstance(entries, list):
        return {}
    found: dict[str, RSAPublicKey] = {}
    for entry in entries[:KEYS_MAX_COUNT]:
        if not isinstance(entry, dict):
            continue
        kid = entry.get("kid")
        if not isinstance(kid, str) or not kid or len(kid) > KID_MAX_CHARS:
            continue
        if entry.get("kty") != "RSA" or entry.get("use", "sig") != "sig":
            continue
        if entry.get("alg", "RS256") != "RS256":
            continue
        try:
            key = RSAAlgorithm.from_jwk(json.dumps(entry))
        except (jwt.PyJWTError, ValueError, TypeError):
            continue  # one broken entry must not hide the good ones
        if isinstance(key, RSAPublicKey) and key.key_size >= MIN_RSA_BITS:
            found[kid] = key
    return found


@dataclass(frozen=True)
class _Loaded:
    keys: dict[str, RSAPublicKey]
    at: float


class KeyStore:
    """Cloudflare's signing keys for one team, cached.

    - A token is checked against the one key named by its ``kid``. Never against every key.
    - Keys are kept for 10 minutes (``KEY_TTL_S``). After that they are downloaded again.
    - A ``kid`` that isn't in the cache triggers one new download, but at most one per minute. Every
      download counts, also a failed one, so a broken keys address is not asked again at once. Within that
      minute an unknown ``kid`` is 403 after a download that worked, and 503 after one that failed.
    - If the keys cannot be had, the request is refused with ``LoginUnavailable``. Never let through.
    - A download has one deadline for all of it (``KEYS_DEADLINE_S``); past it the keys can't be had.
    """

    def __init__(self, team_domain: str, *, transport: Transport | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._url = KEYS_URL.format(team=team_domain)
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._loaded: _Loaded | None = None
        self._last_attempt: float | None = None
        self._last_failed = False  # whether the last download failed (see key_for)
        self._fetching: threading.Thread | None = None  # the last download's helper thread

    def key_for(self, kid: str) -> RSAPublicKey:
        loaded = self._loaded
        if loaded is not None and self._clock() - loaded.at < KEY_TTL_S and kid in loaded.keys:
            return loaded.keys[kid]
        with self._lock:
            now = self._clock()
            loaded = self._loaded
            fresh = loaded is not None and now - loaded.at < KEY_TTL_S
            if loaded is not None and fresh and kid in loaded.keys:
                return loaded.keys[kid]
            if self._last_attempt is not None and now - self._last_attempt < KEY_REFETCH_GAP_S:
                # No new download yet. A kid the last download did not list is 403; but if the last download
                # failed, nobody knows whether the kid is published (Cloudflare may have just rotated its
                # key): 503, as for the failed download itself (review 3, A3).
                if fresh and not self._last_failed:
                    raise AccessDenied(Reason.UNKNOWN_KID)
                raise LoginUnavailable
            self._last_attempt = now
            self._last_failed = True  # until the download has worked
            keys = self._download()
            self._last_failed = False
            self._loaded = _Loaded(keys=keys, at=now)
        if kid not in keys:
            raise AccessDenied(Reason.UNKNOWN_KID)
        return keys[kid]

    def _download(self) -> dict[str, RSAPublicKey]:
        # Looked up here, not stored at import, so a test can replace the module's transport.
        transport = self._transport or urllib_transport
        # Whatever goes wrong while the keys are fetched or read (the network, the transport, a reply nobody
        # planned for, the deadline) is "the login check can't be made" (503), never an error page with a
        # traceback. The refusal's reason is the one fixed code. The log gets one line per failed download
        # that says what kind of failure it was, so a bug and a network failure can be told apart (review 3,
        # B1): the error's class (for the transport's own error: its code and its cause's class), a status
        # number, or "no usable key". Never the error's own words: they may quote the address.
        try:
            reply = self._fetch(transport)
            if reply.status != 200:
                raise _DownloadFailed(f"status {reply.status}" if type(reply.status) is int else "status")
            keys = _public_keys(json.loads(reply.body))
            if not keys:
                raise _DownloadFailed("no usable key")
        except _DownloadFailed as failed:
            kind = failed.kind
        except ConnectorError as error:
            kind = f"ConnectorError: {error.code.value}"
            if error.cause_type:
                kind += f", cause {error.cause_type}"
        except Exception as error:  # noqa: BLE001 (nothing a download can do may turn a login into a 500)
            kind = type(error).__name__
        else:
            return keys
        LOGGER.warning("access: the keys download failed (%s)", kind)
        raise LoginUnavailable

    def _fetch(self, transport: Transport) -> Response:
        """One GET of the keys, cut off after ``KEYS_DEADLINE_S`` whatever it waits for. The transport's own
        timeout counts per step, so a reply that trickles in could go on until gunicorn kills the worker
        (review 3, A2). The GET runs in a helper thread; when it is cut off, the thread is left to end by
        itself and what it brings then is thrown away (the next download comes a minute later at the
        earliest). While it still runs, no second download is started, so cut-off downloads can't pile up.
        Anything the GET raises is raised here, a BaseException too (the tests' guard against the real network
        is one)."""
        if self._fetching is not None and self._fetching.is_alive():
            raise KeysStillFetching
        outcome: list[Response | BaseException] = []

        def fetch() -> None:
            try:
                outcome.append(transport("GET", self._url, {"Accept": "application/json"}, stage=KEYS_STAGE,
                                         max_bytes=KEYS_MAX_BYTES, timeout=KEYS_TIMEOUT_S))
            except BaseException as error:  # noqa: BLE001 (handed to the caller, which decides)
                outcome.append(error)

        thread = threading.Thread(target=fetch, name="trailden-access-keys", daemon=True)
        self._fetching = thread
        thread.start()
        thread.join(KEYS_DEADLINE_S)
        if thread.is_alive() or not outcome:
            raise KeysTooSlow
        result = outcome[0]
        if isinstance(result, BaseException):
            raise result
        return result


# --- the token --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class AccessConfig:
    team_domain: str
    audience: str
    allowed_emails: frozenset[str]

    @property
    def issuer(self) -> str:
        return f"https://{self.team_domain}"


class AccessVerifier:
    def __init__(self, config: AccessConfig, keys: KeyStore) -> None:
        self._config = config
        self._keys = keys

    def verify(self, token: str | None) -> str:
        """The email of the signed-in person, lower-cased. Raises AccessDenied or LoginUnavailable."""
        if not token:
            raise AccessDenied(Reason.MISSING_TOKEN)
        if len(token) > TOKEN_MAX_CHARS or not token.isascii():
            raise AccessDenied(Reason.MALFORMED)
        try:
            header = jwt.get_unverified_header(token)
        except (jwt.PyJWTError, RecursionError):  # RecursionError: a header nested far too deep
            raise AccessDenied(Reason.MALFORMED) from None
        # Only RS256. This also refuses "none" and an HS256 token signed with the public key.
        if header.get("alg") != "RS256":
            raise AccessDenied(Reason.BAD_ALGORITHM)
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid or len(kid) > KID_MAX_CHARS:
            raise AccessDenied(Reason.UNKNOWN_KID)
        claims = self._decode(token, self._keys.key_for(kid))
        return self._check_claims(claims)

    def _decode(self, token: str, key: RSAPublicKey) -> dict[str, Any]:
        try:
            claims: dict[str, Any] = jwt.decode(
                token, key, algorithms=["RS256"], issuer=self._config.issuer,
                audience=self._config.audience, leeway=LEEWAY_S, options={"require": REQUIRED_CLAIMS})
        # Subclasses before their parents. The library's own message is never used.
        except jwt.ExpiredSignatureError:
            raise AccessDenied(Reason.EXPIRED) from None
        except jwt.ImmatureSignatureError:
            raise AccessDenied(Reason.NOT_YET_VALID) from None
        except jwt.InvalidAudienceError:
            raise AccessDenied(Reason.WRONG_AUDIENCE) from None
        except jwt.InvalidIssuerError:
            raise AccessDenied(Reason.WRONG_ISSUER) from None
        except jwt.MissingRequiredClaimError:
            raise AccessDenied(Reason.MISSING_CLAIM) from None
        except jwt.InvalidSignatureError:
            raise AccessDenied(Reason.BAD_SIGNATURE) from None
        except jwt.InvalidAlgorithmError:
            raise AccessDenied(Reason.BAD_ALGORITHM) from None
        except jwt.DecodeError:
            raise AccessDenied(Reason.MALFORMED) from None
        except jwt.PyJWTError:
            raise AccessDenied(Reason.INVALID_TOKEN) from None
        except RecursionError:
            raise AccessDenied(Reason.MALFORMED) from None
        return claims

    def _check_claims(self, claims: dict[str, Any]) -> str:
        # "org" is the global session token. Only a token made for this application counts.
        if claims.get("type") != "app":
            raise AccessDenied(Reason.WRONG_TYPE)
        # A service token has an empty subject and a common_name. Only a person may sign in.
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip() or "common_name" in claims:
            raise AccessDenied(Reason.SERVICE_TOKEN)
        raw_email = claims.get("email")
        if not isinstance(raw_email, str) or not raw_email:
            raise AccessDenied(Reason.NO_EMAIL)
        email = normalize_email(raw_email)
        if email is None or email not in self._config.allowed_emails:
            raise AccessDenied(Reason.EMAIL_NOT_ALLOWED)
        return email


# One verifier (and so one key cache) per configuration, for the life of the process.
_verifiers: dict[AccessConfig, AccessVerifier] = {}
_verifiers_lock = threading.Lock()


def verifier_for(config: AccessConfig) -> AccessVerifier:
    with _verifiers_lock:
        verifier = _verifiers.get(config)
        if verifier is None:
            verifier = _verifiers[config] = AccessVerifier(config, KeyStore(config.team_domain))
        return verifier


def clear_verifiers() -> None:
    """For tests: forget every cached key."""
    with _verifiers_lock:
        _verifiers.clear()


def config_from_settings() -> AccessConfig | None:
    """None until the team domain, the audience tag and at least one email are all set."""
    team = settings.TRAILDEN_ACCESS_TEAM_DOMAIN
    audience = settings.TRAILDEN_ACCESS_AUD
    emails = frozenset(e for e in map(normalize_email, settings.TRAILDEN_ALLOWED_EMAILS) if e)
    if not team or not audience or not emails:
        return None
    return AccessConfig(team_domain=team, audience=audience, allowed_emails=emails)


# --- the middleware ---------------------------------------------------------------------------------

class AthleteRequest(HttpRequest):
    """A request after the login check (for the type checker; the middleware sets ``athlete``)."""

    athlete: Athlete


def athlete_of(request: HttpRequest) -> Athlete:
    return cast(AthleteRequest, request).athlete


def _dev_login_email() -> str | None:
    """The developer's login without a token. Needs DEBUG and a setting only settings_dev defines."""
    if settings.DEBUG is not True:
        return None
    value = getattr(settings, "TRAILDEN_DEV_LOGIN_EMAIL", None)
    return normalize_email(value) if value else None


# Set on a request this module refused. Django logs every answer of 400 or more on ``django.request`` with the
# path ("Forbidden: /<path>"); before the login the path is anybody's text, and the refusal is logged already
# as its reason code. ``RefusedRequestLogFilter`` drops that line (settings_common.LOGGING). Review 3, A6.
REFUSED_MARK = "trailden_refused_by_the_login_check"


def _refusal(request: HttpRequest, refusal: AccessDenied | LoginUnavailable) -> HttpResponse:
    if isinstance(refusal, AccessDenied):
        status, text = 403, "Forbidden"
    elif refusal.reason is Reason.NOT_CONFIGURED:
        status, text = 503, "Login not configured yet"
    else:
        status, text = 503, "Login check unavailable"
    return _refused(request, refusal.reason, status, text)


def _refused(request: HttpRequest, reason: Reason, status: int, text: str) -> HttpResponse:
    LOGGER.warning("access refused: %s", reason.value)
    setattr(request, REFUSED_MARK, True)
    response = HttpResponse(text + "\n", status=status, content_type="text/plain; charset=utf-8")
    response["Cache-Control"] = "no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


class RefusedRequestLogFilter(logging.Filter):
    """On the ``django.request`` logger: drops Django's own line for a request this module refused (it would
    hold the path). The refusal's reason code is the one line about it."""

    def filter(self, record: logging.LogRecord) -> bool:
        return getattr(getattr(record, "request", None), REFUSED_MARK, False) is not True


class DisallowedHostLogFilter(logging.Filter):
    """On the ``django.security.DisallowedHost`` logger: one fixed line, without the Host header's text (the
    caller's) and without the traceback (12 lines, the Host twice more). Only reached after the login: before
    it, the login check answers first, and a bad Host on ``/healthz`` is answered by the middleware below."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = "Invalid HTTP_HOST header (the value is not logged)"
        record.args = ()
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True


class AccessMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        # The one door that stays open: the health check, exactly this path, GET only. Its Host header is
        # checked here, with Django's own rule (ALLOWED_HOSTS): left to Django, a bad one is an ERROR with a
        # traceback that quotes the header twice (review 3, A6). The closed doors answer 403 before any Host
        # check.
        if request.method == "GET" and request.path_info == HEALTH_PATH:
            try:
                request.get_host()
            except DisallowedHost:
                return _refused(request, Reason.BAD_HOST, 400, "Bad Request")
            return self.get_response(request)
        try:
            email = self._email_for(request)
            athlete = self._athlete_for(email)
        except (AccessDenied, LoginUnavailable) as refusal:
            return _refusal(request, refusal)
        cast(AthleteRequest, request).athlete = athlete
        return self.get_response(request)

    @staticmethod
    def _email_for(request: HttpRequest) -> str:
        dev_email = _dev_login_email()
        if dev_email is not None:
            return dev_email
        config = config_from_settings()
        if config is None:
            raise LoginUnavailable(Reason.NOT_CONFIGURED)
        # The header only. The CF_Authorization cookie is never used.
        return verifier_for(config).verify(request.headers.get(HEADER_NAME))

    @staticmethod
    def _athlete_for(email: str) -> Athlete:
        from trailden_web.core.models import Athlete  # here: the app registry is ready by now

        try:
            athlete, _created = Athlete.objects.get_or_create(email=email)
        except DatabaseError:
            raise LoginUnavailable(Reason.DATABASE_UNAVAILABLE) from None
        return athlete
