"""Django's manage.py as a console script: ``trailden-web migrate``, ``trailden-web runserver ...``."""

import os
import sys

# Command names written with a hyphen (Django's own are modules, which can't have one).
ALIASES = {"status-report": "status_report"}


def main(argv: list[str] | None = None) -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "trailden_web.settings")
    from django.core.management import execute_from_command_line

    args = list(sys.argv if argv is None else argv)
    # "trailden-web status-report", and "trailden-web help status-report".
    for position in (1, 2) if args[1:2] == ["help"] else (1,):
        if len(args) > position:
            args[position] = ALIASES.get(args[position], args[position])
    execute_from_command_line(args)


if __name__ == "__main__":
    main()
