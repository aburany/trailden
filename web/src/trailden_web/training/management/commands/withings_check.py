"""``trailden-web withings_check``: do the client id and secret work, and does Withings answer as the app
expects? Run on the NAS as ``ops/manage.sh withings_check``, right after ``ops/set-secret.sh withings`` and
before connecting.

It asks Withings for its own **demo account** (made-up data of Withings', nobody's here), reads that account's
list of weighings twice and its list of nights twice, and prints counts and fixed words only. It stores
nothing, writes no file, and needs no database.

**What it prints is for him, not for a chat with an AI**: Withings' terms (11.2) keep all that comes from
them out of one, and that is meant for the demo account's counts too. So a failure is one line of our own
words and codes with FAILED in it, the only line he may paste; Withings' own numbers are on another.

What it settles that no made-up server can: whether our signature is right, whether the list has the shape the
app reads, which numbers of origin and category come, and whether a list asked for without dates is the whole
history (the app always asks with dates: ``withings_sync.EVER``). And of the nights: whether one question may
span more than 7 days, which their reference says in a way that can be read twice. The app copes with either
(``withings_nights``), so nobody has to be told.

What it can't: the way back from Withings' sign-in page, the 30 seconds, a deletion.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from trailden_connectors.errors import ErrorCode
from trailden_connectors.form import FormReply, post_form
from trailden_connectors.withings import NIGHTS, WithingsClient, WithingsError, is_our_question
from trailden_web import clock
from trailden_web.training import withings_state
from trailden_web.training.withings_nights import EVER as FIRST_NIGHT
from trailden_web.training.withings_sync import EVER, MAX_PAGES

STEPS = {"nonce": "the first signed call", "token": "the demo account's login", "weights": "the list",
         "nights": "the list of nights"}
HINTS = {
    ErrorCode.NO_KEY: "There is no client id and secret. Put them in with: ops/set-secret.sh withings",
    ErrorCode.KEY_REJECTED: ("Withings doesn't take the client id and secret. Copy both again from your app "
                             "at developer.withings.com and put them in with: ops/set-secret.sh withings"),
    ErrorCode.NETWORK: "Withings can't be reached, or was too slow. Try again in some minutes.",
    ErrorCode.UNAVAILABLE: "Withings has a problem of its own. Try again later.",
    ErrorCode.RATE_LIMITED: "Withings says too many requests. Try again in an hour.",
}
PASTE = ("You may paste the line with FAILED in it to Claude, and no other line: Withings doesn't "
         "allow what it sends to be given to an AI.")
FIELDS = ("grpid", "attrib", "date", "category", "measures")  # what the app reads of an entry


class _Looker:
    """The real transport, which also counts the entries' numbers of origin and category as they come."""

    def __init__(self) -> None:
        self.origins: Counter[str] = Counter()
        self.categories: Counter[str] = Counter()
        self.without: Counter[str] = Counter()

    def __call__(self, url: str, form: Mapping[str, str], headers: Mapping[str, str], *, stage: str,
                 max_bytes: int, timeout: float, whole: float) -> FormReply:
        reply = post_form(url, form, headers, stage=stage, max_bytes=max_bytes, timeout=timeout, whole=whole)
        if stage == "weights":
            self._count(reply.body)
        return reply

    def _count(self, body: bytes) -> None:
        try:
            groups = json.loads(body)["body"]["measuregrps"]
            entries = [one for one in groups if isinstance(one, dict)]
        except (ValueError, KeyError, TypeError, RecursionError):
            return  # the client says what is wrong with it
        for one in entries:
            self.origins[_small(one.get("attrib"))] += 1
            self.categories[_small(one.get("category"))] += 1
            self.without.update(name for name in FIELDS if name not in one)


def _small(value: object) -> str:
    """A number of a fixed list as it is; anything else only as "other"."""
    return str(value) if type(value) is int and 0 <= value < 100 else "other"


def _numbers(found: Counter[str]) -> str:
    return ", ".join(f"{name}: {count}" for name, count in sorted(found.items())) or "none"


class Command(BaseCommand):
    help = "Try the Withings client id and secret on Withings' demo account (counts only, nothing is stored)."
    requires_system_checks: list[str] = []  # noqa: RUF012 (Django's own attribute: it needs no pages)

    def handle(self, *args: Any, **options: Any) -> None:
        say = self.stdout.write
        say("Withings check, with Withings' own demo account: none of your data. Nothing is stored.")
        looker = _Looker()
        try:
            client = withings_state.make_client(looker)
            access = client.demo()
            say("client id and secret: accepted")
            say("demo account: login given")
            whole = self._everything(client, access)
            origins, categories, without = looker.origins, looker.categories, looker.without
            looker.origins, looker.categories, looker.without = Counter(), Counter(), Counter()
            self._print(whole)
            say(f"entries by origin (attrib): {_numbers(origins)}")
            say(f"entries by category: {_numbers(categories)}")
            say(f"entries without a field the app reads: {_numbers(without)}")
            undated = self._everything(client, access, dated=False)
            nights = self._nights(client, access)
        except WithingsError as error:
            number = "none" if error.number is None else error.number
            raise CommandError(
                f"FAILED at {STEPS.get(error.stage, 'an unknown step')}: {error.code.value}\n"
                f"{HINTS.get(error.code, PASTE)}\n"
                f"For you only: Withings' number {number}, HTTP status {error.status or 'none'}.") from None
        except Exception as exc:  # noqa: BLE001 (any other failure is ours: only its class name is shown)
            raise CommandError(f"FAILED: unexpected {type(exc).__name__}\n{PASTE}") from None
        more, fewer = len(undated.ids - whole.ids), len(whole.ids - undated.ids)
        say("asked without dates: " + ("the same entries" if not more and not fewer else
                                       f"{fewer} entries fewer, {more} more")
            + " (the app always asks with dates)")
        if not whole.counts["read"]:
            raise CommandError(f"FAILED at the list: no weight could be read\n{PASTE}")
        for line in nights:
            say(line)
        say('OK. Next: in the app, Settings, "Connect Withings".')
        say("(To an AI, say only that it ended with OK. Withings doesn't allow the lines above to be given "
            "to one.)")

    def _print(self, found: _Everything) -> None:
        left_out = ", ".join(f"{name} {found.counts[name]}" for name in LEFT_OUT)
        self.stdout.write(f"the list, everything by its dates: {found.counts['answers']} answers, "
                          f"{sum(found.counts.values()) - found.counts['answers']} entries, "
                          f"{found.counts['read']} read as a weight")
        self.stdout.write(f"left out: {left_out}")

    def _everything(self, client: WithingsClient, access: str, *, dated: bool = True) -> _Everything:
        found = _Everything()
        offset: int | None = None
        days = (EVER, clock.now() + timedelta(days=1)) if dated else None
        for _ in range(MAX_PAGES):
            page = client.weights(access, days=days, offset=offset)
            found.counts.update(answers=1, read=len(page.weighings), doubtful=page.doubtful,
                                others=page.others, empty=page.empty, odd=page.odd)
            found.ids.update(one.number for one in page.weighings)
            found.ids.update((*page.not_his, *page.unread))
            if page.next_offset is None:
                return found
            offset = page.next_offset
        raise WithingsError(ErrorCode.BAD_RESPONSE, stage="weights")


    def _nights(self, client: WithingsClient, access: str) -> list[str]:
        """What to say of them. A demo account without a mat is no failure: there is nothing to try then."""
        tomorrow = (clock.now() + timedelta(days=1)).date()
        changed = self._all_nights(client, access, changed_since=EVER)
        said = [f"the list of nights, by when they changed: {len(changed.nights)} of a mat, "
                f"{changed.others} of another device, {changed.odd} that can't be read, "
                f"{changed.empty} without sleep",
                f"days with more than one: {changed.days_with_more()}"]
        try:
            dated = self._all_nights(client, access, days=(FIRST_NIGHT, tomorrow))
        except WithingsError as error:
            if not is_our_question(error):
                raise
            return [*said, "one question for all years: refused (the app asks week by week then)"]
        fewer = len(changed.nights - dated.nights)
        return [*said, "one question for all years: " + (
            "every night" if not fewer else f"{fewer} nights fewer (the app asks week by week then)")]

    def _all_nights(self, client: WithingsClient, access: str, **what: Any) -> _Nights:
        found = _Nights()
        offset: int | None = None
        for _ in range(MAX_PAGES):
            page = client.nights(access, offset=offset, **what)
            found.nights.update(one.number for one in page.nights)
            found.ends.update(one.end.date() for one in page.nights)
            found.others += len(page.others)
            found.odd += page.odd
            found.empty += page.empty
            if page.next_offset is None:
                return found
            offset = page.next_offset
        raise WithingsError(ErrorCode.BAD_RESPONSE, stage=NIGHTS)


LEFT_OUT = ("doubtful", "others", "empty", "odd")


class _Nights:
    """The list of nights, to its end."""

    def __init__(self) -> None:
        self.nights: set[int] = set()
        self.ends: Counter[date] = Counter()
        self.others = self.odd = self.empty = 0

    def days_with_more(self) -> int:
        return sum(count > 1 for count in self.ends.values())


class _Everything:
    """One list, to its end."""

    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.ids: set[int] = set()
