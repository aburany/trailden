"""Reads the app's settings from environment variables.

Plain functions that take the values as arguments, so tests can call them directly. A wrong value
stops the app at start with ``ImproperlyConfigured``: a mistyped login setting must never be mistaken
for "not configured yet" or, worse, silently accepted.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from django.core.exceptions import ImproperlyConfigured

# Hosts that are this machine itself: no https:// origin is trusted for these.
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
DEFAULT_HOSTS = "trailden.wolfsden.zone,127.0.0.1,localhost"

# Only used by settings_dev and by the check that production refuses it. Not a secret.
THROWAWAY_SECRET_KEY = "dev-only-throwaway-key-never-use-in-production-0123456789"  # noqa: S105

# The same for the encryption key: what the development settings seal made-up weights with.
THROWAWAY_ENCRYPTION_KEY = "dev-only-throwaway-encryption-key-never-in-production-01"

MIN_SECRET_KEY_CHARS = 32
EMAIL_MAX_CHARS = 254

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# The keys address is built from this value, so it must be exactly "<team>.cloudflareaccess.com".
_TEAM_DOMAIN = re.compile(rf"{_LABEL}\.cloudflareaccess\.com")
_HOST = re.compile(rf"(?:{_LABEL}\.)*{_LABEL}")
_AUDIENCE = re.compile(r"[A-Za-z0-9_-]{8,128}")
_EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+")


def _split(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def _ascii_only(raw: str, name: str) -> None:
    """The three login settings are plain ASCII. str.strip() and str.lower() know Unicode (a no-break space
    is trimmed, the Kelvin sign becomes "k"), and ops/set-config.sh, which writes these values, does not:
    refusing anything else keeps both sides saying the same about every value."""
    if not raw.isascii():
        raise ImproperlyConfigured(f"{name} must be plain ASCII")


def secret_key(env: Mapping[str, str]) -> str:
    value = env.get("TRAILDEN_SECRET_KEY", "").strip()
    if not value:
        raise ImproperlyConfigured("TRAILDEN_SECRET_KEY is not set")
    if len(value) < MIN_SECRET_KEY_CHARS or value == THROWAWAY_SECRET_KEY:
        raise ImproperlyConfigured(
            f"TRAILDEN_SECRET_KEY must be a long random value ({MIN_SECRET_KEY_CHARS} characters or more)")
    return value


def encryption_key(env: Mapping[str, str]) -> str | None:
    """What seals the data from Withings and what he types in on "Health" (``training.sealing``). None: not
    set, or not fit to be one. Unlike a missing secret key it stops nothing: the app then stores and reads
    nothing of these, and the status page says that the key is missing."""
    value = env.get("TRAILDEN_ENCRYPTION_KEY", "").strip()
    fit = len(value) >= MIN_SECRET_KEY_CHARS and value.isascii() and value != THROWAWAY_ENCRYPTION_KEY
    return value if fit else None


def parse_hosts(raw: str) -> list[str]:
    """No wildcards: a host that isn't named is not served."""
    hosts = [part.lower() for part in _split(raw)]
    if not hosts:
        raise ImproperlyConfigured("TRAILDEN_ALLOWED_HOSTS has no host")
    for host in hosts:
        if host not in LOCAL_HOSTS and not _HOST.fullmatch(host):
            raise ImproperlyConfigured("TRAILDEN_ALLOWED_HOSTS has an entry that is not a plain host name")
    return hosts


def csrf_trusted_origins(hosts: list[str]) -> list[str]:
    """Cloudflare ends TLS, so the app sees plain http. Browsers send https origins: trust those."""
    return [f"https://{host}" for host in hosts if host not in LOCAL_HOSTS]


_IPV4 = r"\d{1,3}(?:\.\d{1,3}){3}"
_ORIGIN = re.compile(rf"https?://(?:{_LABEL}(?:\.{_LABEL})*|{_IPV4}|\[::1\])(?::\d{{1,5}})?")

# The development server (8000 by default, 8102 in web/README.md) and Vite's (5173), each by both local names.
DEV_ORIGINS = ",".join(f"http://{host}:{port}" for port in (8000, 8102, 5173)
                       for host in ("localhost", "127.0.0.1"))


def parse_dev_origins(raw: str) -> list[str]:
    """The origins the development settings trust: ``scheme://host[:port]``, as a browser writes them (no
    path, no slash at the end, lower case)."""
    origins = _split(raw)
    if not origins:
        raise ImproperlyConfigured("TRAILDEN_DEV_ORIGINS has no origin")
    for origin in origins:
        if not _ORIGIN.fullmatch(origin):
            raise ImproperlyConfigured("TRAILDEN_DEV_ORIGINS has an entry that is not scheme://host:port")
    return list(dict.fromkeys(origins))


def parse_team_domain(raw: str) -> str | None:
    _ascii_only(raw, "TRAILDEN_ACCESS_TEAM_DOMAIN")
    value = raw.strip().lower()
    if not value:
        return None
    if not _TEAM_DOMAIN.fullmatch(value):
        raise ImproperlyConfigured("TRAILDEN_ACCESS_TEAM_DOMAIN must look like myteam.cloudflareaccess.com")
    return value


def parse_audience(raw: str) -> str | None:
    _ascii_only(raw, "TRAILDEN_ACCESS_AUD")
    value = raw.strip()
    if not value:
        return None
    if not _AUDIENCE.fullmatch(value):
        raise ImproperlyConfigured("TRAILDEN_ACCESS_AUD is not an application audience tag")
    return value


def normalize_email(raw: object) -> str | None:
    """Lower-cased address, or None if it isn't a plain ASCII address.

    Strict: nothing is trimmed (the caller trims what a person typed). ASCII only on purpose: some
    non-ASCII letters lower-case to ASCII ones (the Kelvin sign becomes "k"), which would let a
    look-alike address match.
    """
    if not isinstance(raw, str) or not raw.isascii() or len(raw) > EMAIL_MAX_CHARS:
        return None
    value = raw.lower()
    return value if _EMAIL.fullmatch(value) else None


def parse_emails(raw: str) -> tuple[str, ...]:
    _ascii_only(raw, "TRAILDEN_ALLOWED_EMAILS")
    emails: list[str] = []
    for part in _split(raw):
        email = normalize_email(part)
        if email is None:
            raise ImproperlyConfigured("TRAILDEN_ALLOWED_EMAILS has an entry that is not an email address")
        if email not in emails:
            emails.append(email)
    return tuple(emails)
