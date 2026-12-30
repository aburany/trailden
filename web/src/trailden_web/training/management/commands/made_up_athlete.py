"""``trailden-web made_up_athlete``: one made-up athlete with a year of workouts, for development and tests.

It creates the athlete (a fixed made-up email under ``example.invalid``), types in its thresholds, builds the
workouts with ``trailden_engine.testing.synth`` and stores them through the real store path, stores the
workouts entered by hand (no file: ``madeup.plan_entered``) through the real path of a source's list
(``entered.create``), writes its weights (``madeup.plan_weights``: as a scale would have sent them, a few
typed in; no connection to Withings), its nights on a mat (``madeup.plan_nights``) and with a breathing
machine (``madeup.plan_machine_nights``: written as the machine's card and imported as his is), then runs the
real jobs (a worker that stops when the queue is empty) and marks one of its two motorboat trips "Not
training" (``madeup.plan_boats``). Home shows three cards, running, the weight and the sleep (``HOME_CARDS``).
Every value is made up.

It refuses:
- unless the settings allow made-up data (only ``settings_dev`` does, ``TRAILDEN_MADE_UP_DATA_ALLOWED``), and
  always under the production settings;
- an email outside ``example.invalid``;
- an athlete that exists already: nothing is changed then (delete the development database to start again);
- a ``--routes`` file it can't use: nothing is made then.

``--routes FILE`` (heatmap round 3): routes on real roads for the outdoor workouts from home, a JSON list of
routes, each a list of [longitude, latitude] (``madeup.read_routes``). Without it the routes are the invented
ones. Such a file never goes into the repo.

``--progress-years N``: N years of swims, rides and hikes up to the last day besides, with a known change in
them, for the page "Progress" (``madeup.plan_years``). Some minutes for ten years.

Prints counts only.
"""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from trailden_web import clock
from trailden_web.core.models import Athlete
from trailden_web.envconf import normalize_email
from trailden_web.training import (
    batches,
    entered,
    files,
    home_cards,
    locks,
    nights,
    processing,
    sealing,
    store,
    thresholds,
)
from trailden_web.training.codes import HOME_CARD_SLEEP, HOME_CARD_WEIGHT, ConnectionKind, WeightSource
from trailden_web.training.days import home_zone_of
from trailden_web.training.importers import card
from trailden_web.training.models import (
    Activity,
    BodyMeasurement,
    ImportBatch,
    MatNight,
    ScaleWeight,
    SourceConnection,
)

DEFAULT_EMAIL = "made-up-athlete@example.invalid"
ALLOWED_DOMAIN = "example.invalid"
PRODUCTION_SETTINGS = "trailden_web.settings"
PRODUCTION_DATA = Path("/srv/training")
HOME_CARDS = ("run", HOME_CARD_WEIGHT, HOME_CARD_SLEEP)


def refuse_unless_allowed() -> None:
    """Made-up data never goes near the real copy."""
    module = getattr(settings, "SETTINGS_MODULE", "") or os.environ.get("DJANGO_SETTINGS_MODULE", "")
    if module == PRODUCTION_SETTINGS or getattr(settings, "TRAILDEN_MADE_UP_DATA_ALLOWED", False) is not True:
        raise CommandError("refused: made-up data is for the development settings only")
    data = Path(settings.TRAILDEN_DATA_DIR)
    if data == PRODUCTION_DATA or PRODUCTION_DATA in data.parents:
        raise CommandError("refused: the data folder is the production one")


def checked_email(raw: str) -> str:
    email = normalize_email(raw)
    if email is None or email.rpartition("@")[2] != ALLOWED_DOMAIN:
        raise CommandError(f"refused: the email must be an address under {ALLOWED_DOMAIN}")
    return email


class Command(BaseCommand):
    help = "Create one made-up athlete with a year of made-up workouts (development and tests only)."
    requires_system_checks: list[str] = []  # noqa: RUF012 (Django reads it; the refusal comes first)

    def add_arguments(self, parser: CommandParser) -> None:
        from trailden_web.training import madeup  # the synth code is loaded only here

        parser.add_argument("--email", default=DEFAULT_EMAIL)
        parser.add_argument("--seed", type=int, default=madeup.DEFAULT_SEED)
        parser.add_argument("--start", type=date.fromisoformat, default=madeup.DEFAULT_START,
                            help="the first day, YYYY-MM-DD (default: the fixed start of the made-up year)")
        parser.add_argument("--days", type=int, default=madeup.DEFAULT_DAYS)
        parser.add_argument("--progress-years", type=int, default=0, metavar="N",
                            help="N years of workouts up to the last day besides, for the page Progress")
        parser.add_argument("--routes", type=Path, default=None, metavar="FILE",
                            help="a JSON list of routes, each a list of [longitude, latitude]: the outdoor "
                                 "workouts from home follow them (default: invented routes)")

    def handle(self, *args: Any, **options: Any) -> None:
        refuse_unless_allowed()
        email = checked_email(options["email"])
        days = int(options["days"])
        if not 1 <= days <= 3660:
            raise CommandError("refused: --days must be between 1 and 3660")
        years = int(options["progress_years"])
        if not 0 <= years <= 12:
            raise CommandError("refused: --progress-years must be between 0 and 12")
        from trailden_engine.testing import cards
        from trailden_web.training import madeup  # the synth code is loaded only here

        start: date = options["start"]
        try:
            routes = () if options["routes"] is None else madeup.read_routes(options["routes"])
        except ValueError as error:
            raise CommandError(f"refused: {error}") from None
        workouts = madeup.plan(int(options["seed"]), start, days, routes)
        data_dir = Path(settings.TRAILDEN_DATA_DIR)
        if not data_dir.exists():
            data_dir.mkdir(mode=0o700, parents=True)  # development and tests only: production never gets here
        files.data_dir()

        athlete, created = Athlete.objects.get_or_create(email=email)
        if not created:
            raise CommandError("refused: this made-up athlete exists already; nothing was changed")
        first = datetime.combine(start, datetime.min.time(), tzinfo=UTC)
        thresholds.type_in(athlete, first, madeup.FIRST_THRESHOLDS)
        change = madeup.ftp_change_day(days)
        if change is not None:
            later = first + timedelta(days=change)
            thresholds.type_in(athlete, later, {"ride.ftp": madeup.FTP_AFTER_HARD_BLOCK})

        batch = batches.open_batch(athlete, ConnectionKind.MADE_UP)
        for number, workout in enumerate(workouts, start=1):
            store.store_file(athlete, workout.file_bytes(), batch, source_id=f"made-up-{number}")
        boats = madeup.plan_boats(int(options["seed"]), start, days)
        for number, boat in enumerate(boats, start=1):
            store.store_file(athlete, boat.file_bytes(), batch, source_id=f"made-up-boat-{number}")
        for number, workout in enumerate(
                madeup.plan_years(int(options["seed"]), start + timedelta(days=days - 1), years), start=1):
            store.store_file(athlete, workout.file_bytes(), batch, source_id=f"made-up-years-{number}")
        batches.close_batch(athlete, batch)
        by_hand = madeup.plan_entered(int(options["seed"]), start, days)
        with transaction.atomic():
            locks.lock_athlete(athlete.pk)
            connection, _ = SourceConnection.objects.of(athlete).get_or_create(
                athlete=athlete, kind=ConnectionKind.MADE_UP.value)
            for number, planned in enumerate(by_hand, start=1):
                entered.create(connection, f"made-up-entered-{number}", planned.name, planned.workout())
        weights = madeup.plan_weights(int(options["seed"]), start, days)
        BodyMeasurement.objects.of(athlete).bulk_create([
            BodyMeasurement(athlete=athlete, source=WeightSource.TYPED.value, day=one.day,
                            kilograms=str(one.kilograms)) for one in weights if one.at is None])
        with_ = sealing.sealer()
        if with_ is None:
            raise CommandError("There is no encryption key.")  # settings_dev has a made-up one
        ScaleWeight.objects.of(athlete).bulk_create([
            ScaleWeight(athlete=athlete, source_id=number, measured_at=one.at, sealed=sealing.seal_weight(
                with_, athlete.pk, number, Decimal(str(one.kilograms))))
            for number, one in enumerate(weights, start=1) if one.at is not None])
        slept = madeup.plan_nights(int(options["seed"]), start, days)
        MatNight.objects.of(athlete).bulk_create([
            MatNight(athlete=athlete, source_id=night.number, ended_on=night.end.date(),
                     sealed=sealing.seal_night(with_, athlete.pk, night)) for night in slept])
        with tempfile.TemporaryDirectory() as card_folder:
            made = madeup.plan_machine_nights(int(options["seed"]), start, days)
            cards.write_tree(Path(card_folder), cards.card_files(made, sparse=True))
            read = card.analyse(Path(card_folder), home_zone_of(athlete))
            came = nights.store(athlete, read.nights)
        # The real jobs, by a real worker that stops when the queue is empty.
        call_command("procrastinate", "worker", "--one-shot")
        marked = [boat.scenario.start for boat in boats if boat.variant == madeup.BOAT_MARKED]
        for trip in Activity.objects.of(athlete).filter(start_time__in=marked):
            processing.set_not_training(athlete.pk, trip.pk, True)  # his word, as the switch stores it
            call_command("procrastinate", "worker", "--one-shot")
        for key in HOME_CARDS:
            home_cards.set_card(athlete, key, True, now=clock.now())
        report = ImportBatch.objects.of(athlete).get(pk=batch.pk).report
        counts = " ".join(f"{key}={report[key]}" for key in ("received", "new", "duplicate", "processed",
                                                              "failed", "waiting"))
        self.stdout.write(f"made-up athlete {athlete.pk}: {counts} entered={len(by_hand)} "
                          f"weights={len(weights)} nights={len(slept)} machine_nights={len(came.new)}")
