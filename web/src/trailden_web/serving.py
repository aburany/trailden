"""Serving the built pages (step 7's React app, built by Vite from ``ui/``): the files, the shell, the check.

The build lives in the package, ``trailden_web/frontend/`` (the setting ``TRAILDEN_FRONTEND_ROOT``), committed
to git, so the wheel the NAS installs carries it: the NAS has no Node and builds nothing (no ``collectstatic``
either). Vite writes three kinds of file there:

- ``index.html``: the shell. Never served as a file: a view (``views.app_shell``) answers it for ``/`` and
  every client route, with ``Cache-Control: no-cache``, so a new release is seen at the next load;
- ``.vite/manifest.json``: which files the build made. Never served; the system check reads it;
- ``assets/<name>-<hash>.<ext>``: the scripts, styles, fonts and workers. Only these are served, at
  ``/assets/``, by ``AssetsMiddleware`` (WhiteNoise), behind the login check like everything else.

The assets' answers: ``Cache-Control: private, max-age=31536000, immutable`` (a hashed name never changes;
``private``: only the browser keeps it, never a shared cache), no ``Access-Control-Allow-Origin`` (WhiteNoise
sends ``*`` unless told not to), and the app policy (``headers.py``, by path). ETag, Last-Modified, 304s and
ranges are WhiteNoise's.

``check_frontend`` (a Django system check) says when a build is missing or incomplete: no folder, no shell,
no manifest, or a file the manifest or the shell names that is missing. Under the production settings (DEBUG
off) that is an Error, and ``trailden-web migrate`` runs every system check first, so the setup of a release
with a broken or missing build stops there and ``ops/update.sh`` rolls it back (``web/README.md``, "The built
pages").
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from django.conf import settings
from django.core.checks import CheckMessage, Error, Warning, register
from django.http import HttpRequest, HttpResponseBase

from trailden_web.headers import ASSETS_PREFIX

SHELL = "index.html"
MANIFEST = ".vite/manifest.json"
ASSETS_DIR = "assets"
MANIFEST_MAX_BYTES = 4 * 1024 * 1024
SHELL_MAX_BYTES = 256 * 1024

# Vite's names: "<name>-<hash>.<ext>", the hash 8 letters, digits, "_" or "-" (its default ``[name]-[hash]``).
HASHED_NAME = re.compile(r"-[A-Za-z0-9_-]{8}\.[A-Za-z0-9]+$")
IMMUTABLE = "private, max-age=31536000, immutable"
NOT_HASHED = "private, no-cache"  # a file without a hash in its name (Vite makes none): asked again each time

# References of the shell to files of ours: <script src="/..."> and <link href="/...">.
_SHELL_REFERENCE = re.compile(r"""<(?:script|link)\b[^>]*?\s(?:src|href)\s*=\s*["'](/[^"']*)["']""",
                              re.IGNORECASE)


def frontend_root() -> Path:
    return Path(settings.TRAILDEN_FRONTEND_ROOT)


def read_shell() -> bytes | None:
    """The built shell, or None when there is no build (yet). Read for every request: it is small, and a
    development build shows without a restart."""
    path = frontend_root() / SHELL
    try:
        with path.open("rb") as handle:
            data = handle.read(SHELL_MAX_BYTES + 1)
    except (FileNotFoundError, NotADirectoryError):
        return None
    if len(data) > SHELL_MAX_BYTES:
        raise ValueError("the built shell is larger than a shell can be")
    return data


# --- the files under /assets/ ------------------------------------------------------------------------------


def is_hashed(url: str) -> bool:
    return HASHED_NAME.search(url) is not None


def _immutable_test(path: str, url: str) -> bool:
    return is_hashed(url)


def _asset_headers(headers: Any, path: str, url: str) -> None:
    """WhiteNoise's last word on a file's headers (it runs after its own cache header)."""
    headers["Cache-Control"] = IMMUTABLE if is_hashed(url) else NOT_HASHED


def _whitenoise_config(root: Path) -> SimpleNamespace:
    """Everything WhiteNoise reads from Django's settings, given here instead, so no WHITENOISE_* setting (and
    no STATIC_ROOT) elsewhere can change what is served. Only ``<root>/assets`` is added, at ``/assets/``."""
    return SimpleNamespace(
        DEBUG=settings.DEBUG,
        # Files are found once at start; in development every request looks again (a new build shows).
        WHITENOISE_AUTOREFRESH=settings.DEBUG,
        WHITENOISE_USE_FINDERS=False,  # never Django's app folders
        WHITENOISE_MAX_AGE=0,  # replaced by _asset_headers
        WHITENOISE_ALLOW_ALL_ORIGINS=False,
        WHITENOISE_CHARSET="utf-8",
        WHITENOISE_MIMETYPES=None,
        WHITENOISE_ADD_HEADERS_FUNCTION=_asset_headers,
        WHITENOISE_INDEX_FILE=None,
        WHITENOISE_IMMUTABLE_FILE_TEST=_immutable_test,
        WHITENOISE_STATIC_PREFIX=ASSETS_PREFIX,
        STATIC_ROOT=None,  # nothing is added from a static root ...
        WHITENOISE_ROOT=None,  # ... nor from the site's root: that would serve index.html and the manifest
        STATIC_URL=None,
        FORCE_SCRIPT_NAME=None,
    )


class AssetsMiddleware:
    """WhiteNoise, serving ``<TRAILDEN_FRONTEND_ROOT>/assets`` at ``/assets/`` and nothing else. It answers a
    file it has before calling the rest of the chain, so it sits after the login check, the origin check and
    the header middleware (they see its answers), and before everything else (``settings_common``)."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        # Imported here: WhiteNoise has no type information, and this is the one place that uses it.
        from whitenoise.middleware import WhiteNoiseMiddleware  # type: ignore[import-untyped]

        root = frontend_root()
        self._whitenoise = WhiteNoiseMiddleware(get_response, settings=_whitenoise_config(root))
        assets = root / ASSETS_DIR
        if assets.is_dir() or settings.DEBUG:  # in development a build may come later (autorefresh)
            self._whitenoise.add_files(str(assets), prefix=ASSETS_PREFIX)

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        return cast(HttpResponseBase, self._whitenoise(request))


# --- the system check ----------------------------------------------------------------------------------


def _manifest_files(manifest: object) -> Iterator[str]:
    """Every file Vite's manifest names (``file``, ``css``, ``assets`` of each chunk), and a problem when the
    manifest is not of Vite's shape."""
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError("not a Vite manifest")
    for chunk in manifest.values():
        if not isinstance(chunk, dict) or not isinstance(chunk.get("file"), str):
            raise ValueError("not a Vite manifest")
        yield chunk["file"]
        for key in ("css", "assets"):
            names = chunk.get(key, [])
            if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
                raise ValueError("not a Vite manifest")
            yield from names
        for key in ("imports", "dynamicImports"):
            for name in chunk.get(key, []):
                if name not in manifest:
                    raise ValueError("a chunk imports one the manifest doesn't have")


def built_files(root: Path) -> list[str]:
    """The build's own files, relative to ``root``: the shell, the manifest, and every file the manifest or
    the shell's ``<script>`` and ``<link>`` tags name. Raises ``OSError`` or ``ValueError`` when it can't be
    read."""
    named = sorted(set(_manifest_files(json.loads((root / MANIFEST).read_bytes()[:MANIFEST_MAX_BYTES]))))
    named += sorted({ref[1:].split("?")[0].split("#")[0]
                     for ref in _SHELL_REFERENCE.findall((root / SHELL).read_text("utf-8", "replace"))})
    return list(dict.fromkeys([SHELL, MANIFEST, *named]))


def frontend_problems(root: Path) -> list[str]:
    """What is wrong with the build in ``root``: nothing when it is whole."""
    if not root.is_dir():
        return [f"there is no build ({root.name}/ is missing)"]
    problems = []
    shell = root / SHELL
    manifest_path = root / MANIFEST
    if not shell.is_file():
        problems.append(f"the shell ({SHELL}) is missing")
    if not manifest_path.is_file():
        problems.append(f"the manifest ({MANIFEST}) is missing")
        return problems
    try:
        manifest = json.loads(manifest_path.read_bytes()[:MANIFEST_MAX_BYTES])
        named = sorted(set(_manifest_files(manifest)))
    except (OSError, ValueError) as error:
        return [*problems, f"the manifest can't be read ({type(error).__name__})"]
    if shell.is_file():
        named += sorted({ref[1:].split("?")[0].split("#")[0]
                         for ref in _SHELL_REFERENCE.findall(shell.read_text("utf-8", "replace"))})
    for name in dict.fromkeys(named):
        if not name.startswith(ASSETS_DIR + "/") or ".." in name.split("/"):
            problems.append(f"{name} is outside {ASSETS_DIR}/: only {ASSETS_PREFIX} is served")
        elif not (root / name).is_file():
            problems.append(f"{name} is missing")
    return problems


@register()
def check_frontend(**kwargs: Any) -> list[CheckMessage]:
    """An incomplete build: an Error under the production settings (it stops ``migrate``), a Warning in
    development."""
    found = frontend_problems(frontend_root())
    if not found:
        return []
    kind = Warning if settings.DEBUG else Error
    hint = "Build the pages again (ui/) and commit everything in trailden_web/frontend/."
    return [kind(f"The built pages are incomplete: {problem}.", hint=hint, id="trailden_web.E001"
                 if kind is Error else "trailden_web.W001") for problem in found]
