"""The label of a test site: a copy of the app with made-up data, next to the real one.

On 1 Jan 2027 the Updates box of the test site was taken for the real one's: the two look the same. So a test
site says what it is on every page: the built pages read a ``<meta>`` tag the shell carries then
(``ui/src/layout/TestSite.tsx``), the server's own pages have a line at the top, and the status page offers no
updates (nothing would pick the request up).

``TRAILDEN_TEST_SITE`` is defined by ``settings_dev`` alone. The production settings don't have it.
"""

from __future__ import annotations

from django.conf import settings

MARK = b'<meta name="trailden-test-site" content="1" />'


def is_test_site() -> bool:
    return getattr(settings, "TRAILDEN_TEST_SITE", False) is True


def marked(shell: bytes) -> bytes:
    """The shell, with the mark in its head on a test site, as it is everywhere else."""
    return shell.replace(b"</head>", MARK + b"</head>", 1) if is_test_site() else shell
