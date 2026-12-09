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
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from garmin_fit_sdk import Encoder, Profile

from trailden_engine.archive import MIB, ArchiveLimits
from trailden_engine.testing.synth import Leg, Scenario, to_fit, to_gpx, to_tcx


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
    start = _START.replace(minute=index % 50)
    if row.content == "same_as_first":
        index = 0  # the first row's recording, byte for byte
    if row.file.startswith("fit"):
        return activity_fit(persona, index=index + 2)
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
    ``small_fit_files``) of tiny non-activity FIT files, activity FITs, and JSON with dates as keys."""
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
