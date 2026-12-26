"""The inventory report: plain data, rendered as text (lines of at most 100 characters) and as JSON.

Both renderings come from the same data, and the data holds only whole numbers, fixed words, masked path
patterns, CSV column names that are generic words (in a header the structure rules confirmed), JSON keys that
are generic words, Garmin's own FIT message and field names, and pieces of EDF labels that are on a fixed list
(``edfwords.py``). Nothing else can get into a report.
"""

from __future__ import annotations

import json
import textwrap
from dataclasses import asdict, dataclass, field

LINE_WIDTH = 100
FORMAT_VERSION = 3
# The text report is cut to what can be pasted; the data (and the saved JSON) hold everything.
TEXT_PATTERNS = 150
TEXT_GROUPS = 60
TEXT_JSON_PATHS = 200


@dataclass
class ArchiveFacts:
    number: int
    size_mb: int  # rounded up to 1, 10, 100... when the ZIP holds a ResMed card, like every size then
    files: int
    folders: int
    unpacked_mb: int
    # What unpacking saw. None when the folder was not unpacked by this tool.
    members: int | None = None
    nested_archives: int | None = None
    deepest_nesting: int | None = None
    highest_ratio: int | None = None
    names_not_utf8: int | None = None


@dataclass
class PatternRow:
    pattern: str
    files: int


@dataclass
class TypeRow:
    ending: str
    files: int
    size_mb: int


@dataclass
class FitMessageRow:
    name: str
    files: int  # files that have this message type
    messages: int  # how many messages in all
    fields: dict[str, int]  # field name -> how many messages carry it
    developer_fields: int


@dataclass
class FitTypeRow:
    fit_type: str
    files: int
    messages: list[FitMessageRow]


@dataclass
class FitReport:
    files: int = 0
    gzipped: int = 0
    not_readable: dict[str, int] = field(default_factory=dict)  # our error code -> files
    not_fit_content: int = 0
    types: list[FitTypeRow] = field(default_factory=list)
    activities: int = 0
    activities_read: int = 0
    activities_not_read: dict[str, int] = field(default_factory=dict)


@dataclass
class XmlReport:
    files: int = 0
    gzipped: int = 0
    read: int = 0
    not_read: dict[str, int] = field(default_factory=dict)


@dataclass
class RepeatedName:
    name: str
    columns: list[int]


@dataclass
class CsvGroup:
    pattern: str
    files: int
    rows_min: int
    rows_max: int
    columns: int
    other_widths: bool  # some rows have a different number of cells
    delimiter: str
    encodings: dict[str, int]
    header_confirmed: bool
    header: list[str]
    columns_not_shown: int
    repeated_names: list[RepeatedName]
    header_failed: list[str]  # fixed words: the header rules that were not met
    header_cells: int
    header_cells_not_generic: int  # filled cells of the first row that are not generic column words


@dataclass
class JsonPathRow:
    path: str
    types: dict[str, int]
    array_min: int | None
    array_max: int | None
    files: int  # files of the group that have this path


@dataclass
class JsonGroup:
    pattern: str
    files: int
    paths: list[JsonPathRow]
    paths_capped_in_some_file: bool  # a file had more than 400 distinct paths: the rest were not followed
    maps_collapsed: int
    depth_capped: bool
    nodes_capped_in_some_file: bool = False  # a file had more values than are read (2,000,000)
    merged_over_group_cap: bool = False  # files beyond the group cap of the pattern were merged into this one


@dataclass
class EdfSignalRow:
    position: int  # in the file, from 1
    label: str
    unit: str
    rate: str
    # What the header's ranges allow, never the ranges: "same" in every file, "differs" between files (they
    # may be measured values), or "not_usable" in some file.
    ranges: str


@dataclass
class EdfLayout:
    files: int
    variant: str
    record_length: str
    signals: list[EdfSignalRow]


@dataclass
class EdfEventText:
    text: str  # from our list
    with_a_length: str  # all, some or none of them


@dataclass
class EdfKind:
    """The EDF files of one kind (the last part of their name). "all", "some" and "none" are used where a
    number could tell something about a night."""

    kind: str
    files: int
    crc_beside: str
    read: int = 0
    not_read: dict[str, int] = field(default_factory=dict)  # our error code -> files
    records: dict[str, int] = field(default_factory=dict)  # a range of records -> files
    data_length: dict[str, int] = field(default_factory=dict)  # against what the header says -> files
    start_as_in_name: str = "-"
    edf_plus_recording_field: str = "-"
    same_start_as_a_flow_file: str = "-"
    oximeter_values_change: str = "-"
    event_texts: list[EdfEventText] = field(default_factory=list)
    other_event_texts: str = "0"  # different ones, as a range
    files_with_odd_notes: int = 0
    files_with_notes_cut: int = 0
    layouts: list[EdfLayout] = field(default_factory=list)
    files_of_more_layouts: int = 0


@dataclass
class KindsRow:
    kinds: list[str]  # the kinds of EDF file a night's folder holds
    folders: int


@dataclass
class CardReport:
    """The layout of a ResMed machine's SD card."""

    cards: int  # places in the ZIP that look like the card's top folder
    top_level_depth: int  # folders above it in the ZIP (the deepest one)
    night_folders: int
    span: str  # first to last night, as a range
    nights: list[KindsRow]
    several_files_of_a_kind: str  # folders with more than one file of the same kind
    file_names_as_expected: str
    file_date_is_folder_date: str
    file_date_is_next_day: str
    other_folders_in_datalog: int
    files_in_datalog_itself: int
    files_deeper_than_a_night: int
    top_level: dict[str, int]  # known names -> files
    other_top_level_files: int
    other_top_level_folders: int


@dataclass
class Duplicates:
    groups: int = 0  # contents that exist more than once
    extra_files: int = 0  # files beyond the first of each


@dataclass
class Inventory:
    engine_version: str
    archive: ArchiveFacts
    patterns: list[PatternRow]
    types: list[TypeRow]
    fit: FitReport
    gpx: XmlReport
    tcx: XmlReport
    csv: list[CsvGroup]
    json: list[JsonGroup]
    other_files_look_like: dict[str, int]
    duplicates: Duplicates
    problems: dict[str, int]
    csv_files_over_group_cap: int = 0  # CSV files of shapes beyond the cap on groups: counted, not listed
    json_files_over_group_cap: int = 0
    card: CardReport | None = None  # None: no folder looks like a ResMed card
    edf: list[EdfKind] = field(default_factory=list)
    format_version: int = FORMAT_VERSION

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=True)

    def to_text(self) -> str:
        return render_text(self)


class _Text:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def add(self, text: str = "", indent: int = 0, hang: int = 4) -> None:
        if not text:
            self.lines.append("")
            return
        wrapped = textwrap.wrap(text, width=LINE_WIDTH, initial_indent=" " * indent,
                                subsequent_indent=" " * (indent + hang), break_long_words=True,
                                break_on_hyphens=False, drop_whitespace=True)
        self.lines.extend(wrapped or [""])

    def add_list(self, items: list[str], indent: int, separator: str = ", ", prefix: str = "") -> None:
        """Items packed into lines of at most LINE_WIDTH, broken between items only (an item that is longer
        than a line is cut)."""
        pad = " " * indent
        line = pad + prefix
        started = False
        for item in items:
            piece = item if not started else separator + item
            if started and len(line) + len(piece) > LINE_WIDTH:
                self.lines.append(line.rstrip())
                line, started, piece = pad + "    ", False, item
            if len(line) + len(piece) > LINE_WIDTH:
                for chunk in textwrap.wrap(piece, width=LINE_WIDTH - len(line), break_long_words=True,
                                           drop_whitespace=False) or [piece]:
                    self.lines.append((line + chunk).rstrip())
                    line = pad + "    "
                started = False
                continue
            line += piece
            started = True
        if started or prefix:
            self.lines.append(line.rstrip())

    def heading(self, title: str) -> None:
        self.add()
        self.add(f"== {title} ==")


def _n(value: int) -> str:
    return f"{value:,}"


def _mb(size_mb: int, files: int = 1, *, rounded: bool = False) -> str:
    if rounded:
        return f"up to {_n(size_mb)} MB"
    return "<1 MB" if size_mb == 0 and files else f"{_n(size_mb)} MB"


def _codes(counts: dict[str, int]) -> str:
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return ", ".join(f"{code} x{_n(count)}" for code, count in ranked)


def render_text(inventory: Inventory) -> str:
    text = _Text()
    archive = inventory.archive
    text.add(f"TRAILDEN INVENTORY (engine {inventory.engine_version}, report format "
             f"{inventory.format_version})")
    text.add("Built from counts, fixed words and masked name patterns. Shown as they are: CSV column names "
             "and JSON keys that are made only of generic English words from a fixed list (a header that is "
             "not confirmed, and any other word, shows as <cell N-M chars> or <key>).")
    text.add()
    rounded = inventory.card is not None
    text.add(f"archive #{archive.number}, {_mb(archive.size_mb, rounded=rounded)}, {_n(archive.files)} files")
    text.add(f"{_n(archive.files)} files in {_n(archive.folders)} folders, "
             f"{_mb(archive.unpacked_mb, rounded=rounded)} unpacked", indent=2)
    if rounded:
        text.add("sizes are rounded up to 1, 10, 100, 1,000... MB: the size of a card's files tells how long "
                 "it was used", indent=2)
    if archive.members is not None:
        ratio = f"{_n(archive.highest_ratio)}x" if archive.highest_ratio else "none over 64 KB"
        text.add(f"zip members seen: {_n(archive.members)}; zips inside the zip: "
                 f"{_n(archive.nested_archives or 0)} (deepest level {archive.deepest_nesting or 0}); "
                 f"highest compression: {ratio}; names not in UTF-8: {_n(archive.names_not_utf8 or 0)}",
                 indent=2)

    text.heading("Path patterns (files per pattern)")
    text.add("a name is masked: <n> digits, <word> any word that is not a generic file word, <email>, "
             "<uuid>, <hex>; a zip inside the zip shows as a folder", indent=2)
    for pattern in inventory.patterns[:TEXT_PATTERNS]:
        text.add(f"{pattern.pattern}  x {_n(pattern.files)}", indent=2)
    left_out = inventory.patterns[TEXT_PATTERNS:]
    if left_out:
        text.add(f"... and {_n(len(left_out))} more patterns with {_n(sum(p.files for p in left_out))} files "
                 "(all of them are in the saved .json)", indent=2)

    text.heading("File types")
    for kind in inventory.types:
        text.add(f"{kind.ending:<12} {_n(kind.files):>9} files  "
                 f"{_mb(kind.size_mb, kind.files, rounded=rounded):>9}", indent=2)
    if inventory.other_files_look_like:
        text.add("files with no known ending look like: " + _codes(inventory.other_files_look_like), indent=2)

    if inventory.card is not None:
        _render_card(text, inventory.card)
    if inventory.edf:
        _render_edf(text, inventory.edf)
    _render_fit(text, inventory.fit)
    _render_xml(text, "GPX", inventory.gpx)
    _render_xml(text, "TCX", inventory.tcx)
    _render_csv(text, inventory)
    _render_json(text, inventory)

    text.heading("Duplicates")
    duplicates = inventory.duplicates
    text.add(f"{_n(duplicates.extra_files)} files hold the same content as an earlier file (after gunzip), "
             f"in {_n(duplicates.groups)} groups", indent=2)

    if inventory.problems:
        text.heading("Files that could not be looked into (our codes, number of files)")
        text.add(_codes(inventory.problems), indent=2)
    return "\n".join(text.lines) + "\n"


def _render_card(text: _Text, card: CardReport) -> None:
    text.heading("ResMed card (the layout, no dates)")
    text.add(f"places in the ZIP that look like a card: {_n(card.cards)}; folders above it: "
             f"{_n(card.top_level_depth)}", indent=2)
    text.add(f"DATALOG: {_n(card.night_folders)} folders named by a date; from the first to the last: "
             f"{card.span}", indent=2)
    if card.nights:
        text.add("kinds of EDF file in a date's folder:", indent=2)
        for row in card.nights:
            text.add(f"{' + '.join(row.kinds) or 'none'}: {_n(row.folders)} folders", indent=4)
        text.add(f"folders with several files of one kind: {card.several_files_of_a_kind}", indent=2)
        text.add(f"file names are <8 digits>_<6 digits>_<kind>: {card.file_names_as_expected}; their date is "
                 f"the folder's: {card.file_date_is_folder_date}, the day after: "
                 f"{card.file_date_is_next_day}", indent=2)
    text.add(f"in DATALOG besides: {_n(card.other_folders_in_datalog)} folders with another name, "
             f"{_n(card.files_in_datalog_itself)} files in no folder, "
             f"{_n(card.files_deeper_than_a_night)} files deeper down", indent=2)
    known = ", ".join(f"{name} x{_n(count)}" for name, count in card.top_level.items())
    text.add(f"beside DATALOG: {known or 'nothing we know'}; other files {_n(card.other_top_level_files)}, "
             f"other folders {_n(card.other_top_level_folders)}", indent=2)


def _render_edf(text: _Text, kinds: list[EdfKind]) -> None:
    text.heading("EDF files (by kind)")
    text.add("a label is shown when it is made of words from a fixed list, else <word> or <label N-M chars>; "
             "all, some or none stand where a number could say something about a night", indent=2)
    for kind in kinds:
        text.add(f"{kind.kind}: {_n(kind.files)} files; read {_n(kind.read)}, not read "
                 f"{_n(kind.files - kind.read)}; a .crc beside it: {kind.crc_beside}", indent=2)
        if kind.not_read:
            text.add("not read, by our code: " + _codes(kind.not_read), indent=4)
        if not kind.read:
            continue
        records = ", ".join(f"{name} (x{_n(count)})" for name, count in kind.records.items())
        text.add(f"records in a file: {records}; data against the header: {_codes(kind.data_length)}",
                 indent=4)
        shares = [f"{what}: {share}" for what, share in (
            ("start in the header as in the name", kind.start_as_in_name),
            ("recording field in EDF+ form", kind.edf_plus_recording_field),
            ("same start in the name as a BRP file", kind.same_start_as_a_flow_file),
            ("files whose oximeter signals change", kind.oximeter_values_change)) if share != "-"]
        text.add("; ".join(shares), indent=4)
        if kind.event_texts or kind.other_event_texts != "0" or kind.files_with_odd_notes \
                or kind.files_with_notes_cut:
            known = ", ".join(f"{event.text} ({event.with_a_length})" for event in kind.event_texts)
            text.add(f"event texts we know (how many have a length): {known or 'none'}; different other "
                     f"texts: {kind.other_event_texts}", indent=4)
            if kind.files_with_odd_notes or kind.files_with_notes_cut:
                text.add(f"files with notes that break the format: {_n(kind.files_with_odd_notes)}; with "
                         f"more notes than are read: {_n(kind.files_with_notes_cut)}", indent=4)
        for layout in kind.layouts:
            text.add(f"{_n(layout.files)} files: {layout.variant}, record of {layout.record_length}, "
                     f"{_n(len(layout.signals))} signals (ranges the same in every file, unless said):",
                     indent=4)
            text.add_list([_signal_text(row) for row in layout.signals], indent=6, separator=" | ")
        if kind.files_of_more_layouts:
            text.add(f"... and {_n(kind.files_of_more_layouts)} files of more layouts", indent=4)


def _signal_text(row: EdfSignalRow) -> str:
    ranges = {"same": "", "differs": ", ranges differ", "not_usable": ", ranges not usable"}[row.ranges]
    return f"{row.position}:{row.label} [{row.unit}, {row.rate}{ranges}]"


def _render_fit(text: _Text, fit: FitReport) -> None:
    text.heading("FIT files")
    if not fit.files:
        text.add("none", indent=2)
        return
    text.add(f"{_n(fit.files)} files ({_n(fit.gzipped)} gzipped)", indent=2)
    if fit.not_readable:
        text.add("could not be decoded: " + _codes(fit.not_readable), indent=2)
    if fit.not_fit_content:
        text.add(f"name says FIT but content is not: {_n(fit.not_fit_content)}", indent=2)
    text.add(f"activity files: {_n(fit.activities)}; our engine reads {_n(fit.activities_read)}, "
             f"cannot read {_n(fit.activities - fit.activities_read)}", indent=2)
    if fit.activities_not_read:
        text.add("cannot read, by our code: " + _codes(fit.activities_not_read), indent=2)
    text.add("by file_id.type (a number is a type Garmin's profile does not name):", indent=2)
    for row in fit.types:
        text.add(f"{row.fit_type}: {_n(row.files)} files", indent=4)
        for message in row.messages:
            line = f"{message.name}: in {_n(message.files)} files, {_n(message.messages)} messages"
            if message.developer_fields:
                line += f", {_n(message.developer_fields)} developer fields"
            text.add(line, indent=6)
            if message.fields:
                text.add_list([f"{name} x{_n(count)}" for name, count in message.fields.items()], indent=8,
                              prefix="fields: ")


def _render_xml(text: _Text, title: str, report: XmlReport) -> None:
    text.heading(f"{title} files")
    if not report.files:
        text.add("none", indent=2)
        return
    text.add(f"{_n(report.files)} files ({_n(report.gzipped)} gzipped); our engine reads "
             f"{_n(report.read)}, cannot read {_n(report.files - report.read)}", indent=2)
    if report.not_read:
        text.add("cannot read, by our code: " + _codes(report.not_read), indent=2)


def _top[T: (CsvGroup, JsonGroup)](groups: list[T]) -> tuple[list[T], int]:
    """The groups with most files (as many as the text takes), in name order, and how many are left out."""
    chosen = sorted(groups, key=lambda group: (-group.files, group.pattern))[:TEXT_GROUPS]
    return sorted(chosen, key=lambda group: group.pattern), len(groups) - len(chosen)


def _render_csv(text: _Text, inventory: Inventory) -> None:
    text.heading("CSV files (by name pattern and shape)")
    if not inventory.csv:
        text.add("none", indent=2)
        return
    groups, left_out = _top(inventory.csv)
    for group in groups:
        rows = _n(group.rows_min) if group.rows_min == group.rows_max else \
            f"{_n(group.rows_min)}..{_n(group.rows_max)}"
        text.add(f"{group.pattern}  x {_n(group.files)} files", indent=2)
        text.add(f"rows {rows}, columns {_n(group.columns)}"
                 + (" (some rows differ)" if group.other_widths else "")
                 + f", delimiter {group.delimiter}, encoding "
                 + ", ".join(sorted(group.encodings)), indent=4)
        if group.header_confirmed:
            text.add("first row is a header; generic column names are shown, other cells as "
                     f"<cell N-M chars> ({_n(group.header_cells_not_generic)} of {_n(group.header_cells)} "
                     "cells are not generic words); in order:", indent=4)
        else:
            reasons = ", ".join(
                f"{word} {_n(group.header_cells_not_generic)} of {_n(group.header_cells)} cells"
                if word == "few_generic_words" else word for word in group.header_failed)
            text.add(f"first row is not confirmed as a header (not met: {reasons}); each cell by its "
                     "length range:", indent=4)
        text.add_list([f"{index}:{name}" for index, name in enumerate(group.header, start=1)], indent=6,
                      separator=" | ")
        if group.columns_not_shown:
            text.add(f"... and {_n(group.columns_not_shown)} more columns", indent=6)
        if group.repeated_names:
            repeated = "; ".join(f"{item.name} in columns {', '.join(map(str, item.columns))}"
                                 for item in group.repeated_names)
            text.add("repeated names: " + repeated, indent=6)
    if left_out:
        text.add(f"... and {_n(left_out)} more groups (all of them are in the saved .json)", indent=2)
    if inventory.csv_files_over_group_cap:
        text.add(f"... and {_n(inventory.csv_files_over_group_cap)} more CSV files of shapes beyond the "
                 "limit of 2,000 groups (counted, not listed)", indent=2)


def _path_types(row: JsonPathRow) -> str:
    parts: list[str] = []
    for kind, count in sorted(row.types.items(), key=lambda pair: (-pair[1], pair[0])):
        label = kind
        if kind == "array" and row.array_min is not None:
            label = f"array(len {_n(row.array_min)}..{_n(row.array_max or 0)})"
        parts.append(f"{label} x{_n(count)}")
    return ", ".join(parts)


def _render_json(text: _Text, inventory: Inventory) -> None:
    text.heading("JSON files (by name pattern and key set)")
    if not inventory.json:
        text.add("none", indent=2)
        return
    groups, left_out = _top(inventory.json)
    for group in groups:
        text.add(f"{group.pattern}  x {_n(group.files)} files", indent=2)
        for row in group.paths[:TEXT_JSON_PATHS]:
            where = f"  (in {_n(row.files)} of {_n(group.files)} files)" if row.files < group.files else ""
            text.add(f"{row.path}  {_path_types(row)}{where}", indent=4)
        if len(group.paths) > TEXT_JSON_PATHS:
            text.add(f"... {_n(len(group.paths) - TEXT_JSON_PATHS)} more paths (all are in the saved .json)",
                     indent=4)
        if group.paths_capped_in_some_file:
            text.add("a file had more paths than are followed (400), or more values than are read "
                     "(2,000,000)", indent=4)
        if group.maps_collapsed:
            text.add(f"{_n(group.maps_collapsed)} objects looked keyed by data (a key that is not a generic "
                     "word, with values of one type, or mostly such keys): all their keys are shown as <key>",
                     indent=4)
        if group.merged_over_group_cap:
            text.add("files that did not fit the group limit of this name were merged into this group",
                     indent=4)
        if group.depth_capped:
            text.add("deeper levels are not followed", indent=4)
    if left_out:
        text.add(f"... and {_n(left_out)} more groups (all of them are in the saved .json)", indent=2)
    if inventory.json_files_over_group_cap:
        text.add(f"... and {_n(inventory.json_files_over_group_cap)} more JSON files beyond the limit of "
                 "1,000 groups (counted, not listed)", indent=2)
