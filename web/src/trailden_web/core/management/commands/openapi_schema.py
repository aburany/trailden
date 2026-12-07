"""``trailden-web openapi_schema``: prints the API's contract (OpenAPI 3.1 JSON) for ``web/openapi.json``.

The file is the contract the front end's types are made from (``ui/``). A test holds it equal to the API, so
after changing an endpoint write it again:

    DJANGO_SETTINGS_MODULE=trailden_web.settings_dev .venv/bin/trailden-web openapi_schema > web/openapi.json
"""

from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand

from trailden_web.api import PREFIX, api


def schema_text() -> str:
    """The schema as the file holds it: two-space indents, keys in the API's order, a line end at the end."""
    return json.dumps(api.get_openapi_schema(path_prefix=PREFIX), indent=2, ensure_ascii=False) + "\n"


class Command(BaseCommand):
    help = "Print the API's OpenAPI schema (the contract in web/openapi.json)."
    # Nothing here needs the database or a whole build: print it even when a check would fail.
    requires_system_checks: list[str] = []  # noqa: RUF012 (Django reads it)

    def handle(self, *args: Any, **options: Any) -> None:
        self.stdout.write(schema_text(), ending="")
