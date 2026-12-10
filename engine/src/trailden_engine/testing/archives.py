"""Made-up export archives, for the tests of the unpacker and the inventory. No real data, ever.

``build_strava_archive`` and ``build_garmin_archive`` write ZIPs shaped like the two exports, with a
``Persona``'s made-up personal values planted in every place an export could carry them (file and folder
names, an e-mail address in a folder path, CSV cells, JSON keys and values, FIT fields, GPX and TCX text,
coordinates, heart rates, serial numbers). The leak tests assert that none of them reaches a report.

``HOSTILE`` has one builder per hostile archive: zip bombs, lying sizes, names that try to leave the target,
links, encrypted entries, name collisions, too deep nesting, too many members, bad encodings.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import os
import stat
import struct
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from garmin_fit_sdk import Encoder, Profile

from trailden_engine.archive import MIB, ArchiveLimits
from trailden_engine.testing.synth import FIT_EPOCH_S, Leg, Pause, Scenario, to_fit, to_gpx, to_tcx
from trailden_engine.testing.synth import build as synth_build


@dataclass(frozen=True)
class Persona:
    """Made-up values. Every one of them is planted in the archives; none may appear in a report."""

    first_name: str = "Zorbald"
    last_name: str = "Quixley"
    email: str = "zorbald.quixley@mailzz.example"
    gear: tuple[str, ...] = ("Gravelhawk", "Zyphox", "Quokkarider", "Blinkwheel", "Snorfle", "Vexbike",
                             "akos_b")
    city: str = "Pfeffernussville"
    date: str = "2031-07-15"
    date_compact: str = "20310715"
    serial: int = 987650123
    latitude: float = 47.123456
    longitude: float = 19.654321
    heart_rate: int = 219

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"

    def text_markers(self) -> list[str]:
        """Markers that are safe to look for as plain substrings."""
        return [self.first_name, self.last_name, self.email, self.email.split("@")[0], "mailzz", *self.gear,
                self.city, self.date, self.date_compact, str(self.serial), "47.1234", "19.6543", "Zorbald"]

    def number_markers(self) -> list[str]:
        """Short numbers: looked for as whole numbers only, because report counts are numbers too."""
        return [str(self.heart_rate), self.date[:4]]


PERSONA = Persona()
_START = datetime(2031, 7, 15, 6, 0, tzinfo=UTC)

# Limits the hostile archives are built for.
TEST_LIMITS = ArchiveLimits(
    max_members=40, max_total_bytes=64 * MIB, max_member_bytes=32 * MIB, max_ratio=50,
    ratio_floor_bytes=1 * MIB, max_depth=3, free_space_reserve_bytes=0,
)


# ------------------------------------------------------------------ FIT, GPX, TCX files


def activity_fit(persona: Persona = PERSONA, seconds: int = 90, index: int = 0) -> bytes:
    scenario = Scenario(
        (Leg(seconds, 3.0, heart_rate=persona.heart_rate - 40, power=persona.heart_rate, cadence=85,
             climb_m=3),),
        start=_START.replace(minute=index % 50), origin=(persona.latitude, persona.longitude),
        serial_number=persona.serial, product_name=persona.gear[0])
    return to_fit(scenario)


def activity_gpx(persona: Persona = PERSONA, seconds: int = 90) -> bytes:
    scenario = Scenario((Leg(seconds, 3.0, heart_rate=persona.heart_rate - 40),), start=_START,
                        origin=(persona.latitude, persona.longitude))
    text = to_gpx(scenario).decode()
    text = text.replace("<name>made-up</name>", f"<name>{persona.full_name} in {persona.city}</name>"
                        f"<desc>{persona.email} on {persona.gear[0]}</desc>")
    return text.encode()


def activity_tcx(persona: Persona = PERSONA, seconds: int = 90) -> bytes:
    scenario = Scenario((Leg(seconds, 3.0, heart_rate=persona.heart_rate - 40),), start=_START,
                        origin=(persona.latitude, persona.longitude))
    text = to_tcx(scenario).decode()
    text = text.replace("</Activity>", f"<Notes>{persona.full_name} {persona.email} {persona.city}</Notes>"
                        "</Activity>")
    return text.encode()


def other_fit(kind: str | int, persona: Persona = PERSONA, index: int = 0) -> bytes:
    """A small FIT file that is not an activity: ``kind`` is a file_id.type name or a number."""
    mesg = Profile["mesg_num"]
    moment = _START.replace(minute=index % 50)
    encoder = Encoder()
    encoder.write_mesg({"mesg_num": mesg["FILE_ID"], "type": kind, "manufacturer": "development",
                        "product": 0, "serial_number": persona.serial, "time_created": moment})
    if kind in ("monitoring_b", "monitoring_daily", "monitoring_a"):
        encoder.write_mesg({"mesg_num": mesg["MONITORING_INFO"], "timestamp": moment,
                            "local_timestamp": moment, "activity_type": ["walking"],
                            "resting_metabolic_rate": 1700})
        for step in range(3):
            encoder.write_mesg({"mesg_num": mesg["MONITORING"], "timestamp": moment, "cycles": 10.0 + step,
                                "active_time": 60.0, "heart_rate": persona.heart_rate})
    elif kind == "settings":
        encoder.write_mesg({"mesg_num": mesg["DEVICE_SETTINGS"], "utc_offset": 3600, "time_mode": "hour24"})
        encoder.write_mesg({"mesg_num": mesg["USER_PROFILE"], "friendly_name": persona.full_name,
                            "weight": 81.5, "height": 1.8})
        encoder.write_mesg({"mesg_num": mesg["BIKE_PROFILE"], "name": persona.gear[0], "odometer": 1234.5})
    elif kind == "weight":
        encoder.write_mesg({"mesg_num": mesg["WEIGHT_SCALE"], "timestamp": moment, "weight": 81.5,
                            "percent_fat": 17.2})
    elif kind == "goals":
        encoder.write_mesg({"mesg_num": mesg["GOAL"], "sport": "running", "type": "distance", "value": 1000})
    else:  # a type number the profile does not name: only the shape counts
        encoder.write_mesg({"mesg_num": mesg["HRV"], "time": 0.8})
    return bytes(encoder.close())


# ------------------------------------------------------------------ the two exports


@dataclass(frozen=True)
class Built:
    path: Path
    files: int  # files after unpacking (nested ZIPs are folders)
    nested_zips: int


def _jpeg(index: int) -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes([index % 256]) * 200 + b"\xff\xd9"


def _csv_text(rows: list[list[str]], delimiter: str = ",") -> str:
    buffer = io.StringIO()
    csv.writer(buffer, delimiter=delimiter, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def build_strava_archive(path: Path, persona: Persona = PERSONA) -> Built:
    """Like a Strava export: activities.csv (repeated column names), activities/<id>.fit.gz and friends,
    media, and a few other CSVs, among them lists that have no header."""
    header = ["Activity ID", "Activity Date", "Activity Name", "Activity Type", "Activity Description",
              "Elapsed Time", "Distance", "Max Heart Rate", "Relative Effort", "Commute",
              "Activity Private Note", "Activity Gear", "Filename", "Athlete Weight", "Bike Weight",
              "Elapsed Time", "Moving Time", "Distance", "Max Speed", "Average Speed", "Elevation Gain"]
    ids = [f"{persona.date_compact[2:]}{n:02d}" for n in range(1, 5)]  # 8-digit ids
    rows = [header]
    for index, activity_id in enumerate(ids):
        extension = ("fit.gz", "gpx", "tcx.gz", "fit.gz")[index]
        rows.append([activity_id, "Jul 15, 2031, 6:00:00 AM", f"{persona.first_name} in {persona.city}",
                     "Run", f"with {persona.last_name}", "5400", "16.1", str(persona.heart_rate), "55",
                     "false", persona.email, persona.gear[0], f"activities/{activity_id}.{extension}",
                     "81.5", "9.0", "5400", "5300", "16.1", "4.5", "3.1", "120"])
    entries: dict[str, bytes] = {
        "activities.csv": _csv_text(rows).encode(),
        f"activities/{ids[0]}.fit.gz": gzip.compress(activity_fit(persona, index=1)),
        f"activities/{ids[1]}.gpx": activity_gpx(persona),
        f"activities/{ids[2]}.tcx.gz": gzip.compress(activity_tcx(persona)),
        # The same recording as the first one, not gzipped: the same content hash after gunzip.
        f"activities/{ids[3]}.fit": activity_fit(persona, index=1),
        "media/0f9e8d7c-6b5a-4321-8765-0123456789ab.jpg": _jpeg(1),
        "media/1f9e8d7c-6b5a-4321-8765-0123456789ac.jpg": _jpeg(2),
        f"media/{persona.city}_sunset.jpg": _jpeg(3),
        "media/2f9e8d7c-6b5a-4321-8765-0123456789ad.mp4": b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64,
        "profile.csv": _csv_text([["First Name", "Last Name", "Email Address", "Weight"],
                                  [persona.first_name, persona.last_name, persona.email, "81.5"]]).encode(),
        # A tidy list of bikes: a real header, but only one of its four columns holds digits, so the header
        # rule masks it rather than risk showing a gear list's first row.
        "bikes.csv": _csv_text([["Bike Name", "Bike Brand", "Bike Model", "Bike Weight"]]
                               + [[name, "Cube", "Cross", f"{9 + i}.5"] for i, name in
                                  enumerate(persona.gear[:4])]).encode(),
        # Headerless, all text: nothing in it is a column name.
        f"{persona.first_name}_{persona.last_name}_contacts.csv": _csv_text(
            [[persona.first_name, persona.last_name, persona.city]] * 3
            + [["Anna", "Berg", persona.city]]).encode(),
        # Headerless, two columns: names in the first row, and a number in the second column of the rows
        # below. Two columns is the shape the first header rule could not tell from a real header.
        "gear_list.csv": _csv_text([
            [persona.gear[0], persona.gear[1]],
            ["Cube", "1200"], ["Trek", "800"], ["Canyon", "1500"],
        ]).encode(),
        "logins_cp1252.csv": _csv_text([["Datum", "Gewicht (kg)", "Gr\u00f6\u00dfe"],
                                        ["15.07.2031", "81,5", "1,80"], ["16.07.2031", "81,0", "1,80"],
                                        ["17.07.2031", "80,5", "1,80"]], ";").encode("cp1252"),
        "reactions.csv.gz": gzip.compress(_csv_text(
            [["Reaction Date", "Activity ID", "Reaction Count"]]
            + [[f"2031-07-{day:02d}", ids[0], str(day)] for day in range(1, 8)]).encode()),
    }
    _write_zip(path, entries, comment=f"{persona.full_name} {persona.email}".encode())
    return Built(path, files=len(entries), nested_zips=0)


# The header of Strava's activities.csv as Ákos' export has it (inventory on the NAS, 8 Dec: 104 columns).
# Columns 1 to 101 are Strava's names: the inventory showed most of them, and the masked ones (95, 98, 99)
# are filled in as recalled from Strava's export (their lengths match what the inventory showed). Columns 102
# to 104 were masked and are not recalled: made-up names stand in for them here (the importer reads none).
STRAVA_ACTIVITIES_HEADER: tuple[str, ...] = (
    "Activity ID", "Activity Date", "Activity Name", "Activity Type", "Activity Description", "Elapsed Time",
    "Distance", "Max Heart Rate", "Relative Effort", "Commute", "Activity Private Note", "Activity Gear",
    "Filename", "Athlete Weight", "Bike Weight", "Elapsed Time", "Moving Time", "Distance", "Max Speed",
    "Average Speed", "Elevation Gain", "Elevation Loss", "Elevation Low", "Elevation High", "Max Grade",
    "Average Grade", "Average Positive Grade", "Average Negative Grade", "Max Cadence", "Average Cadence",
    "Max Heart Rate", "Average Heart Rate", "Max Watts", "Average Watts", "Calories", "Max Temperature",
    "Average Temperature", "Relative Effort", "Total Work", "Number of Runs", "Uphill Time", "Downhill Time",
    "Other Time", "Perceived Exertion", "Type", "Start Time", "Weighted Average Power", "Power Count",
    "Prefer Perceived Exertion", "Perceived Relative Effort", "Commute", "Total Weight Lifted", "From Upload",
    "Grade Adjusted Distance", "Weather Observation Time", "Weather Condition", "Weather Temperature",
    "Apparent Temperature", "Dewpoint", "Humidity", "Weather Pressure", "Wind Speed", "Wind Gust",
    "Wind Bearing", "Precipitation Intensity", "Sunrise Time", "Sunset Time", "Moon Phase", "Bike", "Gear",
    "Precipitation Probability", "Precipitation Type", "Cloud Cover", "Weather Visibility", "UV Index",
    "Weather Ozone", "Jump Count", "Total Grit", "Average Flow", "Flagged", "Average Elapsed Speed",
    "Dirt Distance", "Newly Explored Distance", "Newly Explored Dirt Distance", "Activity Count",
    "Total Steps", "Carbon Saved", "Pool Length", "Training Load", "Intensity", "Average Grade Adjusted Pace",
    "Timer Time", "Total Cycles", "Recovery", "With Pet", "Competition", "Long Run", "For a Cause", "Media",
    "Downhill Distance", "Total Sets", "Made-up Column", "Made-up", "MU",
)
_COLUMN = {name: index for index, name in reversed(list(enumerate(STRAVA_ACTIVITIES_HEADER)))}  # first one


@dataclass(frozen=True)
class StravaRow:
    """One made-up row of activities.csv and its file. ``file``: the file's kind (``fit.gz``, ``gpx``, ...,
    ``missing`` for a name that is not in the archive, ``odd`` for a Filename of an unexpected shape, ``""``
    for none). ``content``: what is in the file (``activity``, ``same_as_first``, ``no_points``, ``spaces``,
    ``spaces_bom``, ``newlines``, ``cut``). ``moving`` is the Moving Time (17), ``climb`` the Elevation Gain
    (21): what a row without a file comes in with (importer part 2)."""

    activity_type: str
    file: str = "fit.gz"
    content: str = "activity"
    name: str = "Made-up workout"
    date: str = "Jul 15, 2031, 6:00:00 AM"
    perceived_exertion: str = ""
    # The repeated columns, in the two copies (6/16, 7/18, 8/31, 9/38, 10/51).
    elapsed: tuple[str, str] = ("5400", "5400.0")
    distance: tuple[str, str] = ("16.10", "16100.0")
    max_hr: tuple[str, str] = ("182.0", "182.0")
    effort: tuple[str, str] = ("55", "55.0")
    commute: tuple[str, str] = ("false", "0.0")
    moving: str = "5300.0"
    climb: str = ""


def _strava_rows(persona: Persona) -> tuple[StravaRow, ...]:
    long_name = f"{persona.first_name} " * 60  # 480 characters: over the name rule's 300
    return (
        StravaRow("Run", name=f"{persona.first_name} in {persona.city}"),
        StravaRow("Ride", name=f"  {persona.last_name} ride \u2003"),  # white space at its ends: cleaned
        StravaRow("Weight Training", file="", perceived_exertion="7.0"),  # entered by hand
        StravaRow("Run", file="gpx", name=f"{persona.city} \u202eloop"),  # a bidi override: refused
        StravaRow("Hike", file="gpx.gz", name=f"{persona.gear[1]} hike"),
        StravaRow("Run", file="gpx.gz", content="no_points"),
        StravaRow("Run", file="tcx.gz", content="spaces", name=f"{persona.gear[2]} tcx"),
        StravaRow("Ride", file="tcx.gz", content="cut"),
        # The same recording as the first row's file, not gzipped: one content, two rows.
        StravaRow("Run", file="fit", content="same_as_first", name=f"{persona.last_name} copy"),
        StravaRow(f"{persona.last_name}ball", name=f"{persona.first_name} plays"),  # a type Strava has not
        StravaRow("Run", file="missing", name=f"{persona.gear[3]} gone"),
        StravaRow("Virtual Ride", name=long_name),
        StravaRow("Swim", file="", date="Jul 15, 2031, 6:00:00\u202fAM", perceived_exertion="5"),
        StravaRow("Walk", file="", date="2031-07-15 06:00:00"),
        StravaRow("Run", file="", date=f"15.07.{persona.date[:4]} 06:00"),  # an unknown shape
        StravaRow("E-Bike Ride", name="\u200b \u200d"),  # shows nothing: no name
        StravaRow("Ride", elapsed=("5400", "5300.0"), distance=("16.10", "12000.0"),
                  max_hr=("182.0", "190.0"), effort=("55", "60.0"), commute=("true", "0.0")),  # all disagree
        StravaRow("Run", distance=("10.00", "16093.4"), name=""),  # miles in the first Distance
        StravaRow("Workout", file="odd", name="Odd file name"),
        StravaRow("Run", file="tcx", content="spaces_bom", name="Bom first"),
        StravaRow("Ride", file="", date="", distance=("", ""), elapsed=("", ""), max_hr=("", ""),
                  effort=("", ""), commute=("", "")),  # nothing in it
        StravaRow("Ride", commute=("true", "1.0"), perceived_exertion="8.0", name="Tempo\tride"),  # a tab
        # Importer part 2: rows without a file (entered by hand) of every family Strava's types map to (there
        # is no Strava type for "multisport"), with and without a rating, and the cases of their numbers.
        StravaRow("Run", file="", date="Jul 16, 2031, 7:00:00 AM", perceived_exertion="6",
                  name=f"{persona.first_name} by hand", elapsed=("3000", "3000.0"),
                  distance=("8.00", "8000.0"), moving="2950.0", climb="45.0"),
        StravaRow("Ride", file="", date="Jul 17, 2031, 7:00:00 AM", name=f"{persona.city} spin",
                  elapsed=("4500", "4500.0"), distance=("30.00", "30000.0"), moving="4400.0", climb="300.0"),
        # Metres in the first Distance, with a thousands separator: never read; the second copy is.
        StravaRow("Swim", file="", date="Jul 18, 2031, 7:00:00 AM", name="Pool session",
                  elapsed=("2400", "2400.0"), distance=("1,500", "1500.0"), moving="2100.0"),
        StravaRow("Nordic Ski", file="", date="Jul 19, 2031, 7:00:00 AM", perceived_exertion="4",
                  elapsed=("3600", "3600.0"), distance=("12.00", "12000.0"), moving="3500.0", climb="120.0"),
        StravaRow("Rowing", file="", date="Jul 20, 2031, 7:00:00 AM", elapsed=("1800", "1800.0"),
                  distance=("5.00", "5000.0"), moving="1800.0"),
        StravaRow("Yoga", file="", date="Jul 21, 2031, 7:00:00 AM", name=f"{persona.gear[1]} yoga",
                  elapsed=("3600", "3600.0"), distance=("", ""), moving="3600.0"),  # no distance at all
        # No moving time: the elapsed time counts.
        StravaRow("Workout", file="", date="Jul 22, 2031, 7:00:00 AM", perceived_exertion="8.5",
                  elapsed=("1800", "1800.0"), distance=("0.00", "0.0"), moving=""),
        # No second Elapsed Time: the first one is read.
        StravaRow("Hike", file="", date="Jul 23, 2031, 7:00:00 AM", elapsed=("7200", ""),
                  distance=("9.00", "9000.0"), moving="6800.0", climb="650.0"),
        StravaRow("Virtual Run", file="", date="Jul 24, 2031, 7:00:00 AM", perceived_exertion="5",
                  elapsed=("2700", "2700.0"), distance=("10.00", "10000.0"), moving="2700.0"),
        # Numbers that don't read cleanly are left empty (a rating over 10 is no rating).
        StravaRow("Run", file="", date="Jul 25, 2031, 7:00:00 AM", perceived_exertion="11",
                  elapsed=("1900", "1900.0"), distance=("5.00", "5,000.0"), moving="1800.0", climb="lots"),
        # No duration at all: not a workout to count.
        StravaRow("Run", file="", date="Jul 26, 2031, 7:00:00 AM", elapsed=("", ""),
                  distance=("3.00", "3000.0"), moving=""),
        StravaRow(f"{persona.last_name}ball", file="", date="Jul 26, 2031, 9:00:00 AM",
                  name=f"{persona.last_name} game"),  # a type Strava has not
        # TCX with line ends and tabs before the declaration: read since part 2.
        StravaRow("Ride", file="tcx", content="newlines", name="Tcx newlines"),
    )


@dataclass(frozen=True)
class StravaExport:
    """What ``build_strava_export`` wrote: the rows, their made-up ids, and the file each one names."""

    path: Path
    rows: tuple[StravaRow, ...]
    ids: tuple[str, ...]
    filenames: tuple[str, ...]  # the Filename cell of each row ("" none)
    unreferenced: tuple[str, ...]  # activity files no row names


def _strava_file(row: StravaRow, persona: Persona, index: int) -> bytes:
    """The file of the ``index``-th row. Each starts ten minutes after the one before and is two minutes long
    at most, so no two are the same workout twice in one export (importer part 4b: files of one export, the
    same family, whose times meet and whose starts are within 2 minutes, are one workout)."""
    if row.content == "same_as_first":
        index = 0  # the first row's recording, byte for byte
    start = _START + timedelta(minutes=10 * index)
    if row.file.startswith("fit"):
        return to_fit(Scenario(
            (Leg(90, 3.0, heart_rate=persona.heart_rate - 40, power=persona.heart_rate, cadence=85,
                 climb_m=3),),
            start=start, origin=(persona.latitude, persona.longitude), serial_number=persona.serial,
            product_name=persona.gear[0]))
    scenario = Scenario((Leg(120, 3.0, heart_rate=persona.heart_rate - 40),), "running", start=start,
                        origin=(persona.latitude, persona.longitude),
                        title=f"{persona.full_name} {persona.city}")
    if row.file.startswith("gpx"):
        text = to_gpx(scenario)
        if row.content == "no_points":
            head, _, rest = text.partition(b"<trkseg>")
            text = head + b"<trkseg></trkseg>" + rest.rpartition(b"</trkseg>")[2]
        return text
    text = to_tcx(scenario)
    if row.content == "spaces":
        return b"          " + text  # Strava's quirk, as it is said to be
    if row.content == "spaces_bom":
        return b"  \xef\xbb\xbf" + text
    if row.content == "newlines":
        return b"\r\n\t \r\n" + text
    if row.content == "cut":
        return text[: len(text) // 2]
    return text


def _cells(row: StravaRow, activity_id: str, filename: str, persona: Persona) -> list[str]:
    cells = [""] * len(STRAVA_ACTIVITIES_HEADER)
    values = {
        "Activity ID": activity_id, "Activity Date": row.date, "Activity Name": row.name,
        "Activity Type": row.activity_type, "Activity Description": f"with {persona.full_name}",
        "Activity Private Note": persona.email, "Activity Gear": persona.gear[0], "Filename": filename,
        "Athlete Weight": "81.5", "Moving Time": row.moving, "Elevation Gain": row.climb, "Max Speed": "4.5",
        "Average Speed": "3.1",
        "Average Heart Rate": str(persona.heart_rate - 40), "Perceived Exertion": row.perceived_exertion,
        "Prefer Perceived Exertion": "1.0" if row.perceived_exertion else "0.0",
    }
    for name, value in values.items():
        cells[_COLUMN[name]] = value
    pairs = (("Elapsed Time", row.elapsed), ("Distance", row.distance), ("Max Heart Rate", row.max_hr),
             ("Relative Effort", row.effort), ("Commute", row.commute))
    for name, pair in pairs:
        places = [index for index, column in enumerate(STRAVA_ACTIVITIES_HEADER) if column == name]
        cells[places[0]], cells[places[1]] = pair
    return cells


def build_strava_export(path: Path, persona: Persona = PERSONA) -> StravaExport:
    """Like Ákos' Strava export, as the inventory saw it (8 Dec), for the importer's tests: activities.csv
    with the 104 columns and every repeated one, rows with and without a file, FIT (gz and plain), GPX (gz and
    plain, one without points), TCX with white space (and a BOM, or line ends and tabs) before the XML
    declaration, a damaged TCX, two rows with the same file content, a type Strava does not have, a file a row
    names that is missing, one no row names, a route, and Strava's other files; rows without a file of every
    family, with and without a rating, and the cases of their numbers (no distance, a swim in metres with a
    comma in the first Distance, no moving time, no second Elapsed Time, numbers that don't read, no
    duration).
    Every value is made up; persona markers are in names, descriptions, notes, gear, file contents and the
    ZIP's comment."""
    rows = _strava_rows(persona)
    ids = tuple(f"7391730{index:04d}" for index in range(1, len(rows) + 1))
    entries: dict[str, bytes] = {}
    filenames: list[str] = []
    for index, row in enumerate(rows):
        if not row.file:
            filenames.append("")
            continue
        number = f"812340{index:04d}"
        if row.file == "odd":
            filenames.append(f"media/{number}.fit")
            continue
        name = f"activities/{number}.{'fit.gz' if row.file == 'missing' else row.file}"
        filenames.append(name)
        if row.file == "missing":
            continue
        data = _strava_file(row, persona, index)
        entries[name] = gzip.compress(data, mtime=0) if row.file.endswith(".gz") else data
    unreferenced = ("activities/8123409901.fit.gz", "activities/8123409902.gpx")
    entries[unreferenced[0]] = gzip.compress(activity_fit(persona, index=40), mtime=0)
    entries[unreferenced[1]] = activity_gpx(persona)
    table = [list(STRAVA_ACTIVITIES_HEADER)] + [
        _cells(row, activity_id, filename, persona)
        for row, activity_id, filename in zip(rows, ids, filenames, strict=True)]
    entries["activities.csv"] = _csv_text(table).encode()
    entries["routes/7391739001.gpx"] = activity_gpx(persona)
    entries["routes/7391739002.gpx"] = activity_gpx(persona, seconds=60)
    entries["routes.csv"] = _csv_text([
        ["Route ID", "Route Name", "Route Description", "Filename"],
        ["7391739001", f"{persona.city} loop", "", "routes/7391739001.gpx"],
        ["7391739002", f"{persona.first_name} hill", "", "routes/7391739002.gpx"],
    ]).encode()
    entries["profile.csv"] = _csv_text([["First Name", "Last Name", "Email Address", "Weight"],
                                        [persona.first_name, persona.last_name, persona.email, "81.5"]]
                                       ).encode()
    entries[f"media/{persona.city}_sunset.jpg"] = _jpeg(3)
    _write_zip(path, entries, comment=f"{persona.full_name} {persona.email}".encode())
    return StravaExport(path, rows, ids, tuple(filenames), unreferenced)


def build_garmin_archive(path: Path, persona: Persona = PERSONA, small_fit_files: int = 300) -> Built:
    """Like a Garmin export: nested ZIPs, a folder path with an e-mail address, thousands (here
    ``small_fit_files``) of tiny non-activity FIT files, activity FITs, and JSON with dates as keys.

    The inventory's archive (its tests count its files and patterns exactly). The importer's, in the layout of
    Ákos' real export (inventory of 9 Dec), is ``build_garmin_export``."""
    email_dir = f"DI_CONNECT/{persona.email}"
    uploaded = "DI_CONNECT/DI-Connect-Fitness-Uploaded-Files"
    activity_zip = _zip_bytes({
        **{f"{persona.date_compact}_{n}.fit": activity_fit(persona, index=n) for n in range(1, 4)},
        f"{persona.date_compact}_broken.fit": activity_fit(persona)[:40],
    })
    kinds: list[str | int] = ["monitoring_b", "monitoring_daily", "settings", "weight", "goals", 49]
    small_zip = _zip_bytes({
        f"{persona.city}/{n}.fit": other_fit(kinds[n % len(kinds)], persona, index=n)
        for n in range(small_fit_files)
    })
    summarized = [{"summarizedActivitiesExport": [
        {"activityId": 31071500 + n, "name": f"{persona.first_name} in {persona.city}",
         "startTimeGmt": 1_920_000_000_000 + n, "distance": 16100.5, "avgHr": persona.heart_rate - 40,
         "maxHr": persona.heart_rate, "deviceId": persona.serial, "gear": persona.gear[0],
         "lat": persona.latitude, "lon": persona.longitude, "owner": persona.email, "manual": False,
         "splits": [1, 2, 3][: n % 3 + 1], "note": None}
        for n in range(6)]}]
    sleep = [{"calendarDate": persona.date, "sleepStartGmt": persona.date_compact, "deepSleepSeconds": 5400,
              "owner": persona.full_name, "scores": {"overall": 80, "restfulness": 70}} for _ in range(3)]
    by_date = {persona.date: {"steps": 9000, "owner": persona.first_name},
               persona.date_compact: {"steps": 9100, "owner": persona.last_name},
               persona.full_name: {"steps": 9200, "owner": persona.city},
               persona.email: {"steps": 9300, "owner": persona.email},
               "2031-07-16": {"steps": 9400, "owner": persona.first_name}}
    gear_map = {name: {"type": "bike", "odometer": 1000 + index, "retired": False}
                for index, name in enumerate(persona.gear)}
    profile = {"displayName": persona.full_name, "email": persona.email, "birthDate": "1990-05-05",
               "weight": 81.5, "city": persona.city, "privacy": {"showProfile": True, "showMap": False}}
    entries: dict[str, bytes] = {
        f"{email_dir}/readme.txt": f"export for {persona.full_name}".encode(),
        f"DI_CONNECT/DI-Connect-Fitness/{persona.email}_0_summarizedActivities.json":
            _json(summarized),
        f"{uploaded}/UploadedFiles_0-_Part1.zip": activity_zip,
        f"{uploaded}/UploadedFiles_0-_Part2.zip": small_zip,
        f"DI_CONNECT/DI-Connect-Wellness/{persona.date}_{persona.date}_{persona.serial}_sleepData.json":
            _json(sleep),
        f"DI_CONNECT/DI-Connect-Wellness/{persona.date}_{persona.date}_{persona.serial}_dailyData.json":
            _json({"entries": by_date}),
        "DI_CONNECT/DI-Connect-User/gear.json": _json({"gear": gear_map}),
        "DI_CONNECT/DI-Connect-User/user_profile.json": _json(profile),
        f"DI_CONNECT/DI-Connect-Metrics/MetricsMaxMetData_{persona.date_compact}.json":
            _json([{"calendarDate": persona.date, "vo2MaxValue": 52.5, "sport": "running"}]),
        "DI_CONNECT/DI-Connect-User/photo.jpg": _jpeg(7),
        # Keys that are names and dates, in an object whose values differ (so it is not a map keyed by data):
        # only the key rule keeps them out of the report.
        "DI_CONNECT/DI-Connect-User/preferences.json": _json({
            persona.full_name: 1, persona.date: "x", persona.email: None, persona.date_compact: [1],
            f"{persona.city}, HU": {"a": 1}, f"{persona.first_name.lower()}_{persona.date[:4]}": True,
            "units": "metric"}),
    }
    _write_zip(path, entries, comment=persona.email.encode())
    # files after unpacking: the 5 plain entries + 3 + 1 + small_fit_files in the two nested ZIPs
    plain = len(entries) - 2
    return Built(path, files=plain + 4 + small_fit_files, nested_zips=2)


def _json(value: object) -> bytes:
    return json.dumps(value).encode()


# ------------------------------------------------------------- Garmin's export as Ákos' is (importer part 3)

# The folders of the real export (inventory of 9 Dec): the activity files are in ZIPs inside the ZIP, in the
# first; a few health files in the second; Garmin's own list of the workouts in the third.
GARMIN_UPLOADED = "DI_CONNECT/DI-Connect-Uploaded-Files"
GARMIN_HEALTH_UPLOADED = "DI_CONNECT/DI-Connect-Health-Uploaded-Files"
GARMIN_FITNESS = "DI_CONNECT/DI-Connect-Fitness"
_GARMIN_ID_BASE = 7_391_800_000  # the made-up activity ids: this plus the workout's place in the list
_GARMIN_OTHER_NUMBER = 9_100_000_000  # a file name's number that is no activity id
_TIME_ZONE_ID = 124  # Garmin's number for a zone: a made-up one


@dataclass(frozen=True)
class StravaCopy:
    """How Strava's copy of a Garmin recording differs when it has the same file_id in other bytes: it starts
    ``delay_s`` later (the time created stays the watch's), is ``trim_s`` shorter at its end (negative:
    longer), keeps the pause in the middle or is one leg, writes the watch's distance or none. Its heart rate
    is another, so its bytes always differ. The default is part 3's copy: one leg, 30 s shorter."""

    delay_s: int = 0
    trim_s: int = 30
    keep_pause: bool = False
    device_distance: bool = True


# An app that writes one serial number and one time created into every file (the merge must fold nothing).
PLACEHOLDER_SERIAL = 1
PLACEHOLDER_CREATED = datetime(2020, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class GarminWorkout:
    """One made-up workout of the Garmin export, and how the companion Strava export
    (``build_strava_export_sharing``) holds it.

    ``file``: ``recording`` (an activity FIT with samples), ``no_samples`` (an activity FIT with a session
    message and no records, as 4 of Ákos' 528), or ``""`` (none: only in Garmin's list). ``entry``: whether
    Garmin's list has it. ``name_number``: the number in its file's name: ``id`` (its activity id),
    ``other`` (a number that is no activity id) or another workout's key (that one's activity id).
    ``copies``: 2 puts the same file in two of the ZIPs inside (a duplicate pair). ``file_offset_s``: the
    offset the file records (None: none); ``list_offset_s``: the one the list gives (``startTimeLocal -
    startTimeGmt``). ``type_as_object``: ``activityType`` written as an object with a ``typeKey`` instead of
    as a word. ``list_distance_factor``: the list's distance against the file's. ``missing``: keys the list's
    entry leaves out. ``strava``: ``same_bytes`` (the same file, gzipped), ``same_file_id`` (the same watch
    and start, other bytes), ``near`` (a GPX of it, 40 s later), ``near_twice`` (two GPX of it, 30 and 50 s
    later),
    ``full_recording`` (a FIT with samples and the same file_id: for a ``no_samples`` file), ``entered_copy``
    (a row without a file over the same time), ``same_file_id_twice`` (two copies in other bytes on the one
    key: three files), ``same_bytes_and_copy`` (the same file, gzipped, and a copy in other bytes on its key:
    Strava's export holds two files of the key, one of them Garmin's too), or ``""`` (not in Strava's
    export).

    For the combined dry run (importer part 4a): ``offset_s`` moves the start by seconds; ``serial`` is
    another watch's (None: the persona's); ``placeholder`` writes an app's placeholder serial and time
    created (``PLACEHOLDER_SERIAL``, ``PLACEHOLDER_CREATED``); ``list_shift_s`` puts the list's start that
    many seconds off its file's; ``copy`` says how Strava's ``same_file_id`` copy differs (``StravaCopy``).
    ``time_created``: the file's time created when it is not its start (another recording's: the same key)."""

    key: str
    garmin_type: str
    sport: str = "running"
    sub_sport: str = "generic"
    hour: int = 0
    seconds: int = 1200
    speed: float = 3.0
    gps: bool = True
    file: str = "recording"
    entry: bool = True
    name_number: str = "id"
    file_offset_s: int | None = 7200
    list_offset_s: int = 7200
    copies: int = 1
    type_as_object: bool = False
    list_distance_factor: float = 1.0
    missing: tuple[str, ...] = ()
    strava: str = ""
    name: str = "Made-up workout"
    offset_s: int = 0
    serial: int | None = None
    placeholder: bool = False
    list_shift_s: int = 0
    copy: StravaCopy = StravaCopy()
    time_created: datetime | None = None

    @property
    def start(self) -> datetime:
        return _START + timedelta(hours=self.hour, seconds=self.offset_s)


def garmin_workouts(persona: Persona = PERSONA) -> tuple[GarminWorkout, ...]:
    """The made-up Garmin export's workouts: every case the importer must count (the class's text)."""
    return (
        GarminWorkout("run_same_bytes", "running", hour=0, strava="same_bytes",
                      name=f"{persona.first_name} in {persona.city}"),
        GarminWorkout("ride_same_file_id", "road_biking", "cycling", "road", hour=3, seconds=1500, speed=7.0,
                      strava="same_file_id", name=f"{persona.gear[0]} ride"),
        GarminWorkout("run_near", "trail_running", "running", "trail", hour=6, speed=2.8, strava="near",
                      name=f"  {persona.last_name} trail \u2003"),  # white space at its ends: cleaned
        GarminWorkout("swim_pool", "lap_swimming", "swimming", "lap_swimming", hour=9, seconds=1800,
                      speed=0.8, gps=False, name="Pool"),
        GarminWorkout("walk_no_offset", "walking", "walking", hour=12, seconds=1500, speed=1.4,
                      file_offset_s=None, name=f"{persona.city} ‮walk"),  # a bidi override: refused
        GarminWorkout("hike_offset_differs", "hiking", "hiking", hour=15, seconds=1800, speed=1.2,
                      list_offset_s=3600, strava="near_twice", name=f"{persona.gear[1]} hike"),
        GarminWorkout("strength", "strength_training", "training", "strength_training", hour=18, speed=0.0,
                      gps=False, strava="entered_copy", name="Weights"),
        GarminWorkout("no_samples_linked", "running", hour=21, file="no_samples", strava="full_recording",
                      name=f"{persona.first_name} no samples"),
        GarminWorkout("no_samples_alone", "running", hour=24, file="no_samples", entry=False),
        GarminWorkout("list_only", "indoor_cycling", "cycling", "indoor_cycling", hour=27, seconds=2400,
                      speed=8.0, gps=False, file="", strava="entered_copy", name=f"{persona.gear[2]} spin"),
        GarminWorkout("file_alone", "running", hour=30, entry=False),
        GarminWorkout("number_not_id", "running", hour=33, name_number="other", name="Number not id"),
        GarminWorkout("duplicate_pair", "cycling", "cycling", hour=36, seconds=1800, speed=6.0, copies=2,
                      name="Twice"),
        GarminWorkout("unknown_type", f"{persona.last_name.lower()}ball", "running", hour=39,
                      name=f"{persona.first_name} plays"),
        GarminWorkout("conflict", "running", hour=42, name_number="conflict_named", name="Conflict"),
        GarminWorkout("conflict_named", "running", hour=45, file="", name="Named in a file"),
        GarminWorkout("object_type", "running", hour=48, type_as_object=True, list_distance_factor=1.1,
                      name="Object type"),
        GarminWorkout("missing_values", "walking", "walking", hour=51, speed=1.3,
                      missing=("movingDuration", "elevationGain", "name", "elapsedDuration", "sportType")),
        GarminWorkout("list_only_run", "treadmill_running", "running", "treadmill", hour=54, gps=False,
                      file="", missing=("elapsedDuration",), name="Treadmill by hand"),
    )


def combined_workouts(persona: Persona = PERSONA) -> tuple[GarminWorkout, ...]:
    """``garmin_workouts`` and the cases the combined dry run of both exports must count (importer part 4a):
    the same file_id in other bytes with differences in every bucket the dry run prints (start, time,
    distance, samples), three files on one key, a placeholder serial, two files 30 and 40 s off their list
    entries (one of them in Strava's export too: the same bytes), and the overlaps inside Garmin's export of
    each kind (two watches, a list entry inside a recording, two list entries)."""
    return (
        *garmin_workouts(persona),
        GarminWorkout("id_start_1s", "running", hour=57, strava="same_file_id",
                      copy=StravaCopy(delay_s=1, trim_s=0, keep_pause=True), name="Copy 1 s"),
        GarminWorkout("id_start_8s", "running", hour=60, strava="same_file_id",
                      copy=StravaCopy(delay_s=8, trim_s=5, keep_pause=True), name="Copy 8 s"),
        GarminWorkout("id_start_45s", "running", hour=63, strava="same_file_id",
                      copy=StravaCopy(delay_s=45, trim_s=40, keep_pause=True), name="Copy 45 s"),
        GarminWorkout("id_start_100s", "running", hour=66, strava="same_file_id",
                      copy=StravaCopy(delay_s=100, trim_s=-1, keep_pause=True), name="Copy 100 s"),
        GarminWorkout("id_indoor", "indoor_cycling", "cycling", "indoor_cycling", hour=69, seconds=1800,
                      speed=8.0, gps=False, strava="same_file_id", name="Copy without distance",
                      copy=StravaCopy(trim_s=0, keep_pause=True, device_distance=False)),
        GarminWorkout("id_strength", "strength_training", "training", "strength_training", hour=72, speed=0.0,
                      gps=False, strava="same_file_id", copy=StravaCopy(trim_s=0, keep_pause=True),
                      name="Copy lifts"),
        GarminWorkout("id_far", "running", hour=75, strava="same_file_id",
                      copy=StravaCopy(trim_s=300, keep_pause=True), name="Copy cut short"),
        GarminWorkout("three_on_a_key", "running", hour=78, strava="same_file_id_twice", name="Three copies"),
        GarminWorkout("placeholder", "running", hour=81, placeholder=True, name="Placeholder app"),
        GarminWorkout("list_30s_late", "running", hour=84, name_number="other", list_shift_s=30,
                      name=f"{persona.first_name} late"),
        GarminWorkout("list_40s_early", "running", hour=87, name_number="other", list_shift_s=-40,
                      strava="same_bytes", name=f"{persona.first_name} early"),
        GarminWorkout("watch_a", "running", hour=100, name="Watch one"),
        GarminWorkout("watch_b", "running", hour=100, offset_s=30, serial=persona.serial + 2,
                      name="Watch two"),
        GarminWorkout("gym_ride", "indoor_cycling", "cycling", "indoor_cycling", hour=103, seconds=2400,
                      speed=8.0, gps=False, name="Gym ride"),
        GarminWorkout("list_inside", "running", hour=103, offset_s=600, file="", name="Run in the ride"),
        GarminWorkout("list_pair_a", "cycling", "cycling", hour=106, seconds=1800, speed=6.0, file="",
                      name="List ride"),
        GarminWorkout("list_pair_b", "walking", "walking", hour=106, offset_s=900, speed=1.4, file="",
                      name="List walk"),
    )


def settle_workouts(persona: Persona = PERSONA) -> tuple[GarminWorkout, ...]:
    """For the merge's settle step (review of importer part 4a, S1): contents **both exports hold** whose key
    (the FIT file_id) has **another file in one export**, so a file's group changes once its second source
    is noted (``merge_store.add_origins`` and its settle job), and the plain cases next to them. Small, for
    the gate that kills an import at every point between its steps and imports again.

    - ``key_twice_on_strava``: in both exports (the same bytes); Strava's also holds a copy in other bytes on
      its key, 20 s later (``same_bytes_and_copy``): Strava has two files of the key. Part 4a joined neither;
      since part 4b they are the one recording (their starts agree).
    - ``key_twice_on_garmin`` (in both, the same bytes) and ``key_twice_on_garmin_other`` (only Garmin's,
      other bytes, the same watch and start: the same key): Garmin has two files of the key (one workout
      since part 4b).
    - The plain cases of ``garmin_workouts``: the same bytes, the same file_id in other bytes, a simple
      workout in both lists, and a recording only Garmin has.

    For the same workout twice in one export (importer part 4b), where a source noted later still changes a
    group (with ``settle_strava_extras``):

    - **a group that must be split**: ``settle_chain_both`` (in both exports, the same bytes) starts 100 s
      after a run only Strava's export holds and 100 s before ``settle_chain_garmin`` (only Garmin's): a
      chain, whose ends are 200 s apart. Each export alone makes one workout of its two; once the middle one
      is known to be in both, the three are three workouts.
    - **two workouts that must be made one**: ``settle_pair_both`` (in both exports) and a second recording
      of it only Strava's export holds, 60 s later: one workout, also when Strava's recording was read into
      a workout of its own before Strava's export was known to hold the other."""
    by_key = {workout.key: workout for workout in garmin_workouts(persona)}
    return (
        by_key["run_same_bytes"],
        by_key["ride_same_file_id"],
        by_key["swim_pool"],
        by_key["list_only"],
        GarminWorkout("key_twice_on_strava", "running", hour=120, strava="same_bytes_and_copy",
                      copy=StravaCopy(delay_s=20), name="Both, and Strava's other copy"),
        GarminWorkout("key_twice_on_garmin", "running", hour=130, strava="same_bytes",
                      name="Both, and Garmin's other"),
        # 20 s later than the other (so no two workouts start at once), with its time created: the same key.
        GarminWorkout("key_twice_on_garmin_other", "running", hour=130, offset_s=20, speed=3.1,
                      time_created=_START + timedelta(hours=130), name="Garmin's other"),
        GarminWorkout("settle_chain_both", "running", hour=140, offset_s=100, strava="same_bytes",
                      name="The middle of a chain"),
        GarminWorkout("settle_chain_garmin", "running", hour=140, offset_s=200, serial=persona.serial + 6,
                      name="Garmin's end of a chain"),
        GarminWorkout("settle_pair_both", "running", hour=150, strava="same_bytes",
                      name="Both, recorded twice"),
    )


def _own_run(persona: Persona, hours: float, *, seconds: int = 1200, serial: int = 0, offset_s: int = 0,
             record_every_s: int = 1) -> Scenario:
    """A made-up run of Strava's own (another watch than Garmin's files: ``serial`` is added to the
    persona's)."""
    return Scenario((Leg(seconds, 3.0, heart_rate=persona.heart_rate - 65),), "running",
                    start=_START + timedelta(hours=hours, seconds=offset_s),
                    origin=(persona.latitude, persona.longitude), serial_number=persona.serial + serial,
                    record_every_s=record_every_s)


def _own_row(scenario: Scenario, name: str, ending: str = "fit") -> StravaRow:
    return StravaRow("Run", file=ending, date=_strava_date(scenario.start), name=name)


def settle_strava_extras(persona: Persona = PERSONA) -> tuple[tuple[StravaRow, bytes | None], ...]:
    """Strava's own files of ``settle_workouts``' part 4b cases: its end of the chain (100 s before
    ``settle_chain_both``) and its second recording of ``settle_pair_both`` (60 s after it)."""
    chain_end = _own_run(persona, 140, serial=20)
    second = _own_run(persona, 150, serial=21, offset_s=60)
    return ((_own_row(chain_end, "Strava's end of a chain"), to_fit(chain_end)),
            (_own_row(second, "Recorded twice, Strava's other"), to_fit(second)))


def twice_workouts(persona: Persona = PERSONA) -> tuple[GarminWorkout, ...]:
    """Garmin's side of **the same workout twice in one export** (importer part 4b; Strava's side:
    ``twice_strava_extras``):

    - ``two_watches`` (in both exports, the same bytes) and ``two_watches_other`` (only Garmin's: another
      watch, 30 s later, 100 s shorter, so fewer samples): one workout, the file with more samples shows;
    - ``chain_first``, ``chain_middle`` (in both exports) and ``chain_last``, 100 s after each other: a
      chain of three, never joined (counted);
    - ``list_twice`` and ``list_twice_again``: two entries of Garmin's list without a file, a minute apart
      (a swim entered twice): one simple workout."""
    return (
        GarminWorkout("two_watches", "running", hour=200, strava="same_bytes", name="Two watches"),
        GarminWorkout("two_watches_other", "running", hour=200, offset_s=30, seconds=1100,
                      serial=persona.serial + 2, name="The second watch"),
        GarminWorkout("chain_first", "running", hour=204, serial=persona.serial + 5, name="Chain, first"),
        GarminWorkout("chain_middle", "running", hour=204, offset_s=100, strava="same_bytes",
                      name="Chain, middle"),
        GarminWorkout("chain_last", "running", hour=204, offset_s=200, serial=persona.serial + 6,
                      name="Chain, last"),
        GarminWorkout("list_twice", "lap_swimming", "swimming", "lap_swimming", hour=208, seconds=1800,
                      speed=0.8, gps=False, file="", name="Pool by hand"),
        GarminWorkout("list_twice_again", "lap_swimming", "swimming", "lap_swimming", hour=208, offset_s=60,
                      seconds=1800, speed=0.8, gps=False, file="", name="Pool by hand again"),
    )


def twice_strava_extras(persona: Persona = PERSONA) -> tuple[tuple[StravaRow, bytes | None], ...]:
    """Strava's own side of the same workout twice in one export (importer part 4b), each a row and its
    file's bytes (None: a row without a file): a watch's FIT and a phone's GPX of one run, 45 s apart (the
    FIT shows); two FIT files of one run from two watches, one with a fifth of the samples, 30 s apart (the
    one with more samples shows); a FIT and a row by hand of one run, a minute apart (a file and an entry
    of one export: counted, not joined); two rows by hand of one swim, a minute apart (one simple workout)."""
    watch, phone = _own_run(persona, 212, serial=10), _own_run(persona, 212, offset_s=45)
    dense = _own_run(persona, 216, serial=11)
    sparse = _own_run(persona, 216, serial=12, offset_s=30, record_every_s=5)
    filed = _own_run(persona, 220, serial=13)
    by_hand = StravaRow("Run", file="", date=_strava_date(filed.start + timedelta(minutes=1)),
                        name="The run again, by hand", elapsed=("1200", "1200.0"),
                        distance=("3.60", "3600.0"), moving="1200.0")
    swim = StravaRow("Swim", file="", elapsed=("1800", "1800.0"), distance=("1.50", "1500.0"),
                     moving="1750.0", perceived_exertion="4")
    swim_start = _START + timedelta(hours=224)
    return (
        (_own_row(watch, "Watch on Strava"), to_fit(watch)),
        (_own_row(phone, "Phone on Strava", "gpx"), to_gpx(phone)),
        (_own_row(dense, "Every second"), to_fit(dense)),
        (_own_row(sparse, "Every fifth second"), to_fit(sparse)),
        (_own_row(filed, "The run, recorded"), to_fit(filed)),
        (by_hand, None),
        (replace(swim, date=_strava_date(swim_start), name="Pool on Strava"), None),
        (replace(swim, date=_strava_date(swim_start + timedelta(minutes=1)), name="Pool on Strava again",
                 perceived_exertion=""), None),
    )


def _garmin_id(index: int) -> int:
    return _GARMIN_ID_BASE + index


def _garmin_scenario(workout: GarminWorkout, persona: Persona) -> Scenario:
    half = workout.seconds // 2
    heart_rate = persona.heart_rate - 60
    serial = workout.serial if workout.serial is not None else persona.serial
    return Scenario(
        (Leg(half, workout.speed, heart_rate=heart_rate), Pause(60),
         Leg(workout.seconds - half, workout.speed, heart_rate=heart_rate)),
        workout.sport, workout.sub_sport, start=workout.start,
        origin=(persona.latitude, persona.longitude) if workout.gps else None,
        serial_number=PLACEHOLDER_SERIAL if workout.placeholder else serial,
        product_name=persona.gear[0], title=f"{persona.full_name} {persona.city}",
        utc_offset_s=workout.file_offset_s,
        time_created=PLACEHOLDER_CREATED if workout.placeholder else workout.time_created)


def _strava_copy(workout: GarminWorkout, persona: Persona, copy: StravaCopy) -> bytes:
    """Strava's copy of a Garmin recording with the same file_id in other bytes (``StravaCopy``)."""
    scenario = _garmin_scenario(workout, persona)
    heart_rate = persona.heart_rate - 50
    if copy.keep_pause:
        half = workout.seconds // 2
        parts: tuple[Leg | Pause, ...] = (
            Leg(half, workout.speed, heart_rate=heart_rate), Pause(60),
            Leg(workout.seconds - half - copy.trim_s, workout.speed, heart_rate=heart_rate))
    else:
        parts = (Leg(workout.seconds - copy.trim_s, workout.speed, heart_rate=heart_rate),)
    created = scenario.start if scenario.time_created is None else scenario.time_created
    return to_fit(replace(scenario, parts=parts, start=scenario.start + timedelta(seconds=copy.delay_s),
                          time_created=created, device_distance=copy.device_distance))


def no_samples_fit(scenario: Scenario) -> bytes:
    """An activity FIT with its file_id, a session and an activity message, and no records: what the engine
    refuses as ``no_samples`` (4 of Ákos' 528 activity files)."""
    built = synth_build(scenario)
    mesg = Profile["mesg_num"]
    encoder = Encoder()
    encoder.write_mesg({"mesg_num": mesg["FILE_ID"], "type": "activity", "manufacturer": "development",
                        "product": 0, "serial_number": scenario.serial_number,
                        "time_created": scenario.start if scenario.time_created is None
                        else scenario.time_created})
    end = scenario.start + timedelta(seconds=built.elapsed_s)
    encoder.write_mesg({"mesg_num": mesg["SESSION"], "timestamp": end, "start_time": scenario.start,
                        "sport": scenario.sport, "sub_sport": scenario.sub_sport,
                        "total_elapsed_time": float(built.elapsed_s),
                        "total_timer_time": float(built.timer_s), "total_distance": built.distance_m})
    activity: dict[str, object] = {"mesg_num": mesg["ACTIVITY"], "timestamp": end,
                                   "total_timer_time": float(built.timer_s), "num_sessions": 1,
                                   "type": "manual", "event": "activity", "event_type": "stop"}
    if scenario.utc_offset_s is not None:
        activity["local_timestamp"] = int(end.timestamp()) - FIT_EPOCH_S + scenario.utc_offset_s
    encoder.write_mesg(activity)
    return bytes(encoder.close())


def garmin_workout_fit(workout: GarminWorkout, persona: Persona = PERSONA) -> bytes:
    """The file of a made-up Garmin workout (``workout.file`` must not be empty)."""
    scenario = _garmin_scenario(workout, persona)
    return no_samples_fit(scenario) if workout.file == "no_samples" else to_fit(scenario)


def _garmin_entry(workout: GarminWorkout, activity_id: int, persona: Persona) -> dict[str, object]:
    """Garmin's list entry of a workout, with the keys of Ákos' export (inventory of 9 Dec) in the units
    recalled for them: times in milliseconds since 1970 (``startTimeLocal`` the local clock written as if it
    were UTC), durations in milliseconds, distances in centimetres."""
    built = synth_build(_garmin_scenario(workout, persona))
    gmt = round((workout.start.timestamp() + workout.list_shift_s) * 1000)
    entry: dict[str, object] = {
        "activityId": activity_id,
        "name": workout.name,
        "activityType": ({"typeId": 1, "typeKey": workout.garmin_type, "parentTypeId": 17}
                         if workout.type_as_object else workout.garmin_type),
        "sportType": "GENERIC",
        "startTimeGmt": gmt,
        "startTimeLocal": gmt + workout.list_offset_s * 1000,
        "beginTimestamp": gmt,
        "timeZoneId": _TIME_ZONE_ID,
        "duration": built.timer_s * 1000.0,
        "elapsedDuration": built.elapsed_s * 1000.0,
        "movingDuration": round(built.timer_s * 0.97 * 1000.0, 1),
        "distance": round(built.distance_m * 100.0 * workout.list_distance_factor, 1),
        "elevationGain": 4400.0,
        "deviceId": persona.serial,
        "manufacturer": "GARMIN",
        "lapCount": 1,
        "activityTrainingLoad": 45.6,
        "avgHr": persona.heart_rate - 60,
        "calories": 321.0,
        "startLatitude": persona.latitude,
        "startLongitude": persona.longitude,
        "locationName": persona.city,
    }
    for key in workout.missing:
        entry.pop(key, None)
    return entry


@dataclass(frozen=True)
class GarminExport:
    """What ``build_garmin_export`` wrote: its workouts, their made-up activity ids (by key, for a workout
    with an entry), the number each file's name holds (by key, for a workout with a file), and how many files
    of each kind are in it."""

    path: Path
    workouts: tuple[GarminWorkout, ...]
    ids: dict[str, int]
    name_numbers: dict[str, int]
    activity_files: int  # activity FIT files (each copy counted)
    other_fit_files: dict[str, int]  # the other FIT files, by file_id type label
    broken_fit_files: int  # FIT files cut short


# Non-activity FIT files of the real export by type (inventory of 9 Dec, scaled down): a profile name, or a
# number the profile does not name.
_GARMIN_OTHER_FIT: tuple[tuple[str | int, int], ...] = (
    ("monitoring_b", 4), (44, 4), (49, 2), (68, 2), (41, 2), (79, 1), (73, 1), ("segment_list", 1))


def build_garmin_export(path: Path, persona: Persona = PERSONA,
                        workouts: tuple[GarminWorkout, ...] | None = None) -> GarminExport:
    """Like Ákos' Garmin export, as the inventory saw it (9 Dec), for the importer's tests: ZIPs inside the
    ZIP (``UploadedFiles_0-_Part<n>.zip``) holding ``<email>_<n>.fit`` activity files and non-activity FIT
    files of several types (profile names and numbers the profile does not name), a ``.txt`` among them, a
    health folder with ``<word>_<uuid>.fit``, Garmin's list in two ``<email>_<n>_summarizedActivities.json``
    files with the real keys and units, and the files that are not imported (personal records, gear, courses
    with positions, a course GPX, the profile). The workouts (``garmin_workouts``): a ``no_samples`` activity
    with and without an entry, an entry without a file, a file without an entry, a file whose name's number is
    no activity id, one whose name holds another entry's id, a duplicate pair, a type Garmin's list does not
    have, an offset the list and the file disagree on, a file without an offset, ``activityType`` as an
    object, a distance the list and the file disagree on, an entry missing keys. Every value is made up;
    persona markers in file and folder names, names, the list's values (ids, the device's serial, positions,
    the place) and the files. ``workouts``: others than ``garmin_workouts`` (``combined_workouts``)."""
    workouts = garmin_workouts(persona) if workouts is None else workouts
    ids = {w.key: _garmin_id(index) for index, w in enumerate(workouts) if w.entry}
    numbers: dict[str, int] = {}
    for index, workout in enumerate(workouts):
        if not workout.file:
            continue
        if workout.name_number == "id":
            numbers[workout.key] = ids.get(workout.key, _garmin_id(index))
        elif workout.name_number == "other":
            numbers[workout.key] = _GARMIN_OTHER_NUMBER + index
        else:
            numbers[workout.key] = ids[workout.name_number]
    parts: list[dict[str, bytes]] = [{}, {}, {}]
    activity_files = 0
    for index, workout in enumerate(workouts):
        if not workout.file:
            continue
        data = garmin_workout_fit(workout, persona)
        for copy in range(workout.copies):
            parts[(index + copy) % 2][f"{persona.email}_{numbers[workout.key]}.fit"] = data
            activity_files += 1
    other: dict[str, int] = {}
    counter = 0
    for kind, count in _GARMIN_OTHER_FIT:
        for _ in range(count):
            counter += 1
            name = f"{persona.email}_{8_000_000 + counter}.fit"
            parts[counter % 3][name] = other_fit(kind, persona, counter)
            label = kind if isinstance(kind, str) else f"type {kind}"
            other[label] = other.get(label, 0) + 1
    # A monitoring file cut short: neither the quick look nor the full decoder can read it.
    parts[2][f"{persona.email}_{8_000_999}.fit"] = other_fit("monitoring_b", persona, 99)[:40]
    parts[0][f"{persona.email}_{8_001_000}.txt"] = f"uploaded by {persona.full_name}".encode()
    per_file = 10  # entries per list file: two files, as Ákos' export has
    listed = [_garmin_entry(w, ids[w.key], persona) for w in workouts if w.entry]
    entries: dict[str, bytes] = {
        **{f"{GARMIN_UPLOADED}/UploadedFiles_0-_Part{n + 1}.zip": _zip_bytes(members)
           for n, members in enumerate(parts)},
        f"{GARMIN_HEALTH_UPLOADED}/UploadedFiles_0-_Part1.zip": _zip_bytes({
            "Wellness_0f9e8d7c-6b5a-4321-8765-0123456789ab.fit": other_fit(61, persona, 61)}),
        f"{GARMIN_FITNESS}/{persona.email}_0_summarizedActivities.json":
            _json([{"summarizedActivitiesExport": listed[:per_file]}]),
        f"{GARMIN_FITNESS}/{persona.email}_1_summarizedActivities.json":
            _json([{"summarizedActivitiesExport": listed[per_file:]}]),
        f"{GARMIN_FITNESS}/{persona.email}_personalRecord.json": _json([{"personalRecords": [
            {"activityId": ids["run_same_bytes"], "value": 1234.5, "prStartTimeGmt": persona.date}]}]),
        f"{GARMIN_FITNESS}/{persona.email}_gear.json": _json([{"gearDTOs": [
            {"displayName": name, "customMakeModel": persona.city} for name in persona.gear]}]),
        f"{GARMIN_FITNESS}/{persona.email}_courses_0.json": _json([{"courses": [
            {"courseName": f"{persona.city} loop", "startPoint": {"lat": persona.latitude,
                                                                   "lon": persona.longitude}}]}]),
        f"{GARMIN_FITNESS}/{persona.city}_course.gpx": activity_gpx(persona, seconds=60),
        "DI_CONNECT/DI-Connect-User/user_profile.json": _json({
            "userName": persona.email, "firstName": persona.first_name, "lastName": persona.last_name,
            "birthDate": "1990-05-05"}),
    }
    _write_zip(path, entries, comment=persona.email.encode())
    return GarminExport(path, workouts, ids, numbers, activity_files, other, broken_fit_files=1)


# ------------------------------------------------------------------ a Strava export sharing Garmin's workouts


def _strava_date(moment: datetime) -> str:
    """``Jul 15, 2031, 6:00:00 AM``: Strava's English shape (UTC)."""
    hour = moment.hour % 12 or 12
    return (f"{moment.strftime('%b')} {moment.day}, {moment.year}, {hour}:{moment.minute:02d}:"
            f"{moment.second:02d} {'AM' if moment.hour < 12 else 'PM'}")


_STRAVA_TYPE = {"running": "Run", "cycling": "Ride", "hiking": "Hike", "walking": "Walk", "swimming": "Swim",
                "training": "Weight Training"}


@dataclass(frozen=True)
class StravaSharing:
    """What ``build_strava_export_sharing`` wrote: its rows and their made-up ids, the file each row names
    (``""`` none), and for each row the Garmin workout it shares (``""``: Strava's own)."""

    path: Path
    rows: tuple[StravaRow, ...]
    ids: tuple[str, ...]
    filenames: tuple[str, ...]
    shares: tuple[str, ...]


def build_strava_export_sharing(path: Path, garmin: GarminExport, persona: Persona = PERSONA,
                                extras: tuple[tuple[StravaRow, bytes | None], ...] = ()) -> StravaSharing:
    """A Strava export in the real layout (``STRAVA_ACTIVITIES_HEADER``) that holds some of ``garmin``'s
    workouts the ways ``GarminWorkout.strava`` says, so the compare is tested: the same bytes (gzipped), the
    same FIT file_id with other bytes, a GPX near in time (once and twice), the full recording of a
    ``no_samples`` file, rows without a file over a Garmin workout's time; and workouts of its own (a FIT, a
    row without a file) that match none of Garmin's. ``extras``: more rows of its own, each with its file's
    bytes (named by the row's ``file`` ending) or None (``strava_own_extras``)."""
    rows: list[StravaRow] = []
    files: list[tuple[str, bytes] | None] = []
    shares: list[str] = []

    def add(row: StravaRow, file: tuple[str, bytes] | None, share: str) -> None:
        rows.append(row)
        files.append(file)
        shares.append(share)

    number = 0
    for workout in garmin.workouts:
        if not workout.strava:
            continue
        scenario = _garmin_scenario(workout, persona)
        built = synth_build(scenario)
        kind = _STRAVA_TYPE.get(workout.sport, "Workout")
        numbers = (f"{built.elapsed_s}", f"{built.elapsed_s}.0")
        distance = (f"{built.distance_m / 1000:.2f}", f"{built.distance_m:.1f}")
        base = StravaRow(kind, name=f"{persona.first_name} on Strava", date=_strava_date(workout.start),
                         elapsed=numbers, distance=distance, moving=f"{built.timer_s}.0")
        number += 1
        if workout.strava == "same_bytes":
            data = gzip.compress(garmin_workout_fit(workout, persona), mtime=0)
            add(replace(base, file="fit.gz"), (f"activities/7300{number:06d}.fit.gz", data), workout.key)
        elif workout.strava == "same_file_id":
            copy_start = workout.start + timedelta(seconds=workout.copy.delay_s)
            data = _strava_copy(workout, persona, workout.copy)
            add(replace(base, file="fit", date=_strava_date(copy_start)),
                (f"activities/7300{number:06d}.fit", data), workout.key)
        elif workout.strava == "same_bytes_and_copy":
            data = gzip.compress(garmin_workout_fit(workout, persona), mtime=0)
            add(replace(base, file="fit.gz"), (f"activities/7300{number:06d}.fit.gz", data), workout.key)
            number += 1
            copy_start = workout.start + timedelta(seconds=workout.copy.delay_s)
            other_bytes = _strava_copy(workout, persona, workout.copy)
            add(replace(base, file="fit", date=_strava_date(copy_start)),
                (f"activities/7300{number:06d}.fit", other_bytes), workout.key)
        elif workout.strava == "same_file_id_twice":
            for shorter in (0, 30):
                copy = replace(workout.copy, trim_s=workout.copy.trim_s + shorter)
                add(replace(base, file="fit"),
                    (f"activities/7300{number:06d}.fit", _strava_copy(workout, persona, copy)), workout.key)
                number += 1
        elif workout.strava in ("near", "near_twice"):
            delays = (40,) if workout.strava == "near" else (30, 50)
            for delay in delays:
                later = replace(scenario, start=workout.start + timedelta(seconds=delay), utc_offset_s=None)
                ending = "gpx" if delay != 50 else "gpx.gz"
                data = to_gpx(later)
                add(replace(base, file=ending, date=_strava_date(later.start)),
                    (f"activities/7300{number:06d}.{ending}", gzip.compress(data, mtime=0)
                     if ending.endswith(".gz") else data), workout.key)
                number += 1
        elif workout.strava == "full_recording":
            data = gzip.compress(to_fit(scenario), mtime=0)
            add(replace(base, file="fit.gz"), (f"activities/7300{number:06d}.fit.gz", data), workout.key)
        elif workout.strava == "entered_copy":
            add(replace(base, file="", date=_strava_date(workout.start + timedelta(minutes=2))), None,
                workout.key)
    # Strava's own: a ride and a row without a file, at times no Garmin workout has.
    own = _START + timedelta(hours=90)
    ride = Scenario((Leg(1800, 7.5, heart_rate=persona.heart_rate - 70),), "cycling", start=own,
                    origin=(persona.latitude, persona.longitude), serial_number=persona.serial + 1)
    number += 1
    add(StravaRow("Ride", file="fit.gz", date=_strava_date(own), name=f"{persona.city} ride"),
        (f"activities/7300{number:06d}.fit.gz", gzip.compress(to_fit(ride), mtime=0)), "")
    add(StravaRow("Run", file="", date=_strava_date(own + timedelta(hours=5)), name="Own run by hand"), None,
        "")
    for row, extra in extras:
        number += 1
        add(row, None if extra is None else (f"activities/7300{number:06d}.{row.file}", extra), "")
    ids = tuple(f"7391{index:06d}" for index in range(1, len(rows) + 1))
    entries: dict[str, bytes] = {}
    filenames: list[str] = []
    for file in files:
        if file is None:
            filenames.append("")
            continue
        filenames.append(file[0])
        entries[file[0]] = file[1]
    table = [list(STRAVA_ACTIVITIES_HEADER)] + [
        _cells(row, activity_id, filename, persona)
        for row, activity_id, filename in zip(rows, ids, filenames, strict=True)]
    entries["activities.csv"] = _csv_text(table).encode()
    entries["profile.csv"] = _csv_text([["First Name", "Last Name", "Email Address"],
                                        [persona.first_name, persona.last_name, persona.email]]).encode()
    _write_zip(path, entries, comment=f"{persona.full_name} {persona.email}".encode())
    return StravaSharing(path, tuple(rows), ids, tuple(filenames), tuple(shares))


def strava_own_extras(persona: Persona = PERSONA) -> tuple[tuple[StravaRow, bytes | None], ...]:
    """Strava's own workouts for the combined dry run (importer part 4a), each a row and its file's bytes
    (None: a row without a file): a FIT with the placeholder serial and time created Garmin's ``placeholder``
    has too (hours apart), a FIT whose name says GPX, a FIT without samples (stored as failed), two rows by
    hand a minute apart (one swim entered twice), and a row by hand inside Strava's own ride (the walk
    during it)."""
    origin = (persona.latitude, persona.longitude)

    def at(hours: float) -> datetime:
        return _START + timedelta(hours=hours)

    run = (Leg(1200, 3.0, heart_rate=persona.heart_rate - 65),)
    placeholder = Scenario(run, "running", start=at(110), origin=origin, serial_number=PLACEHOLDER_SERIAL,
                           time_created=PLACEHOLDER_CREATED)
    misnamed = Scenario((Leg(1500, 7.0, heart_rate=persona.heart_rate - 65),), "cycling", start=at(113),
                        origin=origin, serial_number=persona.serial + 3)
    empty = Scenario(run, "running", start=at(116), origin=origin, serial_number=persona.serial + 4)
    swim = StravaRow("Swim", file="", elapsed=("1800", "1800.0"), distance=("1.50", "1500.0"),
                     moving="1750.0")
    return (
        (StravaRow("Run", file="fit", date=_strava_date(at(110)), name="Placeholder on Strava"),
         to_fit(placeholder)),
        (StravaRow("Ride", file="gpx", date=_strava_date(at(113)), name="Fit named gpx"), to_fit(misnamed)),
        (StravaRow("Run", file="fit", date=_strava_date(at(116)), name="No samples on Strava"),
         no_samples_fit(empty)),
        (replace(swim, date=_strava_date(at(119)), name="Swim by hand"), None),
        (replace(swim, date=_strava_date(at(119) + timedelta(minutes=1)), name="Swim again"), None),
        (StravaRow("Walk", file="", date=_strava_date(at(90) + timedelta(minutes=10)),
                   name="Walk in the ride", elapsed=("1200", "1200.0"), distance=("1.50", "1500.0"),
                   moving="1200.0"), None),
    )


@dataclass(frozen=True)
class CombinedExports:
    """The made-up exports for the combined dry run: Garmin's (``combined_workouts``) and Strava's sharing it
    (with ``strava_own_extras``)."""

    garmin: GarminExport
    strava: StravaSharing


def build_combined_exports(garmin_path: Path, strava_path: Path,
                           persona: Persona = PERSONA) -> CombinedExports:
    """Both made-up exports of the combined dry run (importer parts 4a and 4b): every case its merge section
    counts (``combined_workouts``, ``strava_own_extras``) and the same workout twice in one export
    (``twice_workouts``, ``twice_strava_extras``)."""
    garmin = build_garmin_export(garmin_path, persona,
                                 (*combined_workouts(persona), *twice_workouts(persona)))
    strava = build_strava_export_sharing(strava_path, garmin, persona,
                                         (*strava_own_extras(persona), *twice_strava_extras(persona)))
    return CombinedExports(garmin, strava)


def build_twice_exports(garmin_path: Path, strava_path: Path, persona: Persona = PERSONA) -> CombinedExports:
    """Both made-up exports of the same workout twice in one export alone (importer part 4b:
    ``twice_workouts``, ``twice_strava_extras``, and the plain cases that make Garmin's list readable: the
    same bytes, the same file_id, a recording only Garmin has): small, for the gate that imports them in
    every order."""
    by_key = {workout.key: workout for workout in garmin_workouts(persona)}
    plain = (by_key["run_same_bytes"], by_key["ride_same_file_id"], by_key["swim_pool"])
    garmin = build_garmin_export(garmin_path, persona, (*plain, *twice_workouts(persona)))
    strava = build_strava_export_sharing(strava_path, garmin, persona, twice_strava_extras(persona))
    return CombinedExports(garmin, strava)


def build_settle_exports(garmin_path: Path, strava_path: Path, persona: Persona = PERSONA) -> CombinedExports:
    """Both made-up exports of the merge's settle cases (``settle_workouts``; Strava's sharing it, with its
    own ride and row by hand, and ``settle_strava_extras``): for the gate of the importers' settle step
    (importer part 4a, review S1; part 4b)."""
    garmin = build_garmin_export(garmin_path, persona, settle_workouts(persona))
    strava = build_strava_export_sharing(strava_path, garmin, persona, settle_strava_extras(persona))
    return CombinedExports(garmin, strava)


# ------------------------------------------------------------------ writing ZIPs


def _write_zip(path: Path, entries: dict[str, bytes], comment: bytes = b"") -> None:
    path.write_bytes(_zip_bytes(entries, comment))


def _zip_bytes(entries: dict[str, bytes], comment: bytes = b"") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name, (2031, 7, 15, 6, 0, 0))
            info.compress_type = zipfile.ZIP_STORED if name.endswith((".gz", ".zip", ".jpg")) \
                else zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
        archive.comment = comment
    return buffer.getvalue()


def _zip_raw(path: Path, members: list[tuple[zipfile.ZipInfo, bytes]]) -> None:
    """Write members with their ZipInfo exactly as given (names and flags that zipfile.write would fix)."""
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # "Duplicate name": that is the point
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
            for info, data in members:
                archive.writestr(info, data)


def _member(name: str, *, compress: int = zipfile.ZIP_STORED, system: int = 3,
            mode: int = 0o100644) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, (2031, 7, 15, 6, 0, 0))
    info.compress_type = compress
    info.create_system = system
    info.external_attr = mode << 16
    return info


# ------------------------------------------------------------------ hostile archives


def _with_name(name: str, *, system: int = 3, mode: int = 0o100644) -> Callable[[Path], None]:
    def build(path: Path) -> None:
        _zip_raw(path, [(_member("ok.txt"), b"fine"), (_member(name, system=system, mode=mode), b"x")])

    return build


def _bomb(path: Path) -> None:
    """20 MiB of zeros in a few KB: far above the ratio limit already in the header."""
    entry = _member("zeros.bin", compress=zipfile.ZIP_DEFLATED)
    _zip_raw(path, [(entry, b"\0" * (20 * MIB))])


def _patch_directory(raw: bytearray, *, csize: int | None = None, usize: int | None = None,
                     index: int = 0) -> bytes:
    position = -1
    for _ in range(index + 1):
        position = raw.find(b"PK\x01\x02", position + 1)
    if csize is not None:
        raw[position + 20:position + 24] = struct.pack("<I", csize)
    if usize is not None:
        raw[position + 24:position + 28] = struct.pack("<I", usize)
    return bytes(raw)


def _single(path: Path, data: bytes, compress: int = zipfile.ZIP_DEFLATED) -> bytearray:
    _zip_raw(path, [(_member("data.bin", compress=compress), data)])
    return bytearray(path.read_bytes())


def _lying_unpacked_size_small(path: Path) -> None:
    raw = _single(path, os.urandom(1000) * 300)
    path.write_bytes(_patch_directory(raw, usize=10))


def _lying_unpacked_size_big(path: Path) -> None:
    data = bytes(range(256)) * 400
    raw = _single(path, data)
    path.write_bytes(_patch_directory(raw, usize=len(data) * 3))


def _lying_packed_size_small(path: Path) -> None:
    raw = _single(path, bytes(range(256)) * 400)
    path.write_bytes(_patch_directory(raw, csize=10))


def _lying_packed_size_hides_a_bomb(path: Path) -> None:
    """A bomb whose header claims a compressed size 40 times larger than the data really is.

    The directory says "20 MiB in 500 KB" (a ratio of 40, below the limit); the stream is really a few KB.
    There is junk after the stream, inside the claimed size, so the ZIP is still well-formed. Only the
    count of compressed bytes actually read gives it away."""
    payload = b"\0" * (20 * MIB)
    probe = io.BytesIO()
    with zipfile.ZipFile(probe, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(_member("zeros.bin", compress=zipfile.ZIP_DEFLATED), payload)
    first = probe.getvalue()
    real_size = struct.unpack("<I", first[first.find(b"PK\x01\x02") + 20:][:4])[0]
    padding = 500_000
    # [local header + data][padding][second member][directory]: build with zipfile, then patch
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(_member("zeros.bin", compress=zipfile.ZIP_DEFLATED), payload)
        archive.fp.write(b"\x01" * padding)  # type: ignore[union-attr]
        archive.start_dir = archive.fp.tell()  # type: ignore[union-attr]
        archive.writestr(_member("after.txt"), b"fine")
    raw = bytearray(buffer.getvalue())
    path.write_bytes(_patch_directory(raw, csize=real_size + padding))


def with_zip64_end(raw: bytes, *, entries: int | None = None, directory_bytes: int | None = None,
                   sentinels: bool = False) -> bytes:
    """A ZIP with a ZIP64 end record and locator put in front of its plain end record.

    By default the ZIP64 record repeats the real numbers (a valid ZIP64 file). ``entries`` and
    ``directory_bytes`` make it claim something else, to see what is believed before the directory is read;
    ``sentinels`` sets the plain end record's numbers to 0xFFFF / 0xFFFFFFFF as writers do for big ZIPs."""
    data = bytearray(raw)
    end = data.rfind(b"PK\x05\x06")
    count, size, offset = struct.unpack("<HII", data[end + 10:end + 20])
    record_at = end  # the ZIP64 record takes the place where the plain end record was
    record = struct.pack("<4sQ2H2L4Q", b"PK\x06\x06", 44, 45, 45, 0, 0,
                         count if entries is None else entries, count if entries is None else entries,
                         size if directory_bytes is None else directory_bytes, offset)
    locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, record_at, 1)
    plain = bytearray(data[end:])
    if sentinels:
        plain[10:12] = struct.pack("<H", 0xFFFF)
        plain[8:10] = struct.pack("<H", 0xFFFF)
        plain[12:20] = struct.pack("<II", 0xFFFFFFFF, 0xFFFFFFFF)
    return bytes(data[:end]) + record + locator + bytes(plain)


def _set_flags(raw: bytes, bits: int) -> bytes:
    """Turn general-purpose flag bits on in every local header and every directory entry. (zipfile resets
    the flags of what it writes, so a flag it would not write itself has to be put in afterwards.)"""
    data = bytearray(raw)
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        position = data.find(signature)
        while position >= 0:
            flags = struct.unpack("<H", data[position + offset:position + offset + 2])[0] | bits
            data[position + offset:position + offset + 2] = struct.pack("<H", flags)
            position = data.find(signature, position + 4)
    return bytes(data)


def _encrypted(path: Path) -> None:
    """Flagged as encrypted (the bytes are not really: the flag alone is what the unpacker refuses)."""
    _zip_raw(path, [(_member("secret.txt"), b"not really encrypted, only flagged")])
    path.write_bytes(_set_flags(path.read_bytes(), 0x1))


def _too_deep(path: Path) -> None:
    inner = _zip_bytes({"leaf.txt": b"x"})
    for level in range(5):
        inner = _zip_bytes({f"level{level}.zip": inner})
    path.write_bytes(inner)


def _too_many(path: Path) -> None:
    _zip_raw(path, [(_member(f"file{n}.txt"), b"x") for n in range(TEST_LIMITS.max_members + 1)])


def _shared_total(path: Path) -> None:
    """Two nested ZIPs that each fit; together with what is inside them they pass the total."""
    random = os.urandom(2 * MIB + 200_000)
    inner = _zip_bytes({"a.bin": random})
    other = _zip_bytes({"b.bin": random[::-1]})
    _zip_raw(path, [(_member("one.zip"), inner), (_member("two.zip"), other)])


def _member_too_large(path: Path) -> None:
    _zip_raw(path, [(_member("big.bin"), os.urandom(TEST_LIMITS.max_member_bytes + 1024))])


def _non_utf8_flagged(path: Path) -> None:
    """A name flagged as UTF-8 whose bytes are not."""
    _zip_raw(path, [(_member("XXXXXXXX.txt"), b"x")])
    raw = _set_flags(path.read_bytes(), 0x800).replace(b"XXXXXXXX", b"\xff\xfe\xfd\xfc\xfb\xfa\xf9\xf8")
    path.write_bytes(raw)


def _non_utf8_unflagged(path: Path) -> None:
    """A Windows-1252 name with no flag: Python reads it as cp437 and never complains."""
    _zip_raw(path, [(_member("caf_.txt"), b"x")])
    raw = path.read_bytes().replace(b"caf_.txt", b"caf\xe9.txt")
    path.write_bytes(raw)


def _headerless_csv(path: Path) -> None:
    """A table of plain text with no header: its first row is a name, like all the others."""
    text = "".join(f"{PERSONA.first_name},{PERSONA.last_name},{PERSONA.city}\n" for _ in range(5))
    _write_zip(path, {"people.csv": text.encode()})


HOSTILE: dict[str, Callable[[Path], None]] = {
    "bomb": _bomb,
    "lying_unpacked_size_small": _lying_unpacked_size_small,
    "lying_unpacked_size_big": _lying_unpacked_size_big,
    "lying_packed_size_small": _lying_packed_size_small,
    "lying_packed_size_hides_a_bomb": _lying_packed_size_hides_a_bomb,
    "traversal": _with_name("../evil.txt"),
    "traversal_inside": _with_name("a/../../evil.txt"),
    "dot_part": _with_name("./evil.txt"),
    "absolute": _with_name("/etc/evil.txt"),
    "backslash": _with_name("dir\\evil.txt"),
    "drive": _with_name("C:/evil.txt"),
    "drive_relative": _with_name("c:evil.txt"),
    "control_character": _with_name("bad\x07name.txt"),
    "newline": _with_name("line\nbreak.txt"),
    "bidi_override": _with_name("evil\u202etxt.fit"),
    "name_too_long": _with_name("n" * 300 + ".txt"),
    "path_too_long": _with_name("/".join(["d" * 200] * 6) + "/x.txt"),
    "empty_part": _with_name("a//b.txt"),
    "symlink": _with_name("link", mode=stat.S_IFLNK | 0o777),
    "device": _with_name("dev", mode=stat.S_IFCHR | 0o600),
    "fifo": _with_name("pipe", mode=stat.S_IFIFO | 0o600),
    "encrypted": _encrypted,
    "duplicate": lambda path: _zip_raw(path, [(_member("a.txt"), b"1"), (_member("a.txt"), b"2")]),
    "case_collision": lambda path: _zip_raw(
        path, [(_member("Data/A.fit"), b"1"), (_member("Data/a.fit"), b"2")]),
    "case_collision_in_a_parent": lambda path: _zip_raw(
        path, [(_member("Data/x.fit"), b"1"), (_member("data/y.fit"), b"2")]),
    "unicode_form_collision": lambda path: _zip_raw(
        path, [(_member("caf\u00e9.txt"), b"1"), (_member("cafe\u0301.txt"), b"2")]),
    "file_and_folder": lambda path: _zip_raw(path, [(_member("a"), b"1"), (_member("a/b.txt"), b"2")]),
    "too_deep": _too_deep,
    "too_many_members": _too_many,
    "shared_total": _shared_total,
    "member_too_large": _member_too_large,
    "non_utf8_flagged": _non_utf8_flagged,
}

# Archives that unpack fine and must be described, not refused.
FINE: dict[str, Callable[[Path], None]] = {
    "non_utf8_unflagged": _non_utf8_unflagged,
    "headerless_csv": _headerless_csv,
}
