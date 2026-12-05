# trailden-engine

Reads workout files (FIT, GPX, TCX, also gzipped) into clean second-by-second data, with totals worked
out by the engine and the file's own totals kept next to them. Plain Python: no web or database code.

```
.venv/bin/trailden-engine inspect FILE     # summary with your values: for your eyes only
.venv/bin/trailden-engine structure FILE   # what the file is made of, no values: safe to paste
.venv/bin/trailden-engine inventory ARCHIVE --into FOLDER   # what an export ZIP holds, no values: safe to paste
```

## Rules the code keeps

- **Pauses.** In FIT only timer events are pauses. If a FIT file's timer events explain less than half of
  the device's own timer time, they are incomplete (seen in multisport files) and the whole recording
  counts (`timer_events_incomplete`). Between half and the device's time minus 5 % (or 30 s), they are
  kept but counted (`timer_differs_from_device`). The 50 % line comes from one real file: the import
  report's counts will show whether it holds. GPX and TCX have no timer events: a new segment, or a gap
  of more than 30 s, is a pause. A shorter gap is missing data (watches skip seconds), filled in on the
  1 Hz grid.
- **The 1 Hz grid** covers the whole recording. Paused seconds are inactive and empty; cumulative distance
  is carried through them. Gaps over 30 s inside timer time stay empty.
- **Distance** is the file's cumulative distance when it has one ("device"), else built from GPS ("gps").
  Steps across a pause don't count.
- **Our totals are never copied from the file.** The file's totals (`DeviceTotals`) are kept for
  cross-checks.
- **Errors carry no values.** Every failure leaves the engine as `EngineError`: a fixed code, the stage,
  whole-number counts and a class name. A library's message never reaches its text or its report,
  because it may quote a position or a serial number. The same goes for file paths: an unreadable file
  gives `file_unreadable` without its path, as export file names can hold the account name.
  `tests/test_privacy.py` plants marker values (also in file names) and checks that none of them leaks,
  also from `structure` and the command line.
- **Files are untrusted.** Size limits before and during gzip unpacking; XML through defusedxml (no DTDs,
  entities or external references); nothing is ever run from a file.
- **Same file, same result.** Every derived number will store `ENGINE_VERSION`; bump it when a result
  changes.

## FIT findings (Garmin's Python SDK 21.221)

- `is_fit()` / `check_integrity()` consume the stream; a later `read()` on the same decoder silently
  returns nothing. Each step gets a fresh decoder.
- `check_integrity()` rejects a header CRC of 0, which the protocol allows and devices write, so the
  check is ours (`integrity_ok`), and it handles chained FIT files.
- Compressed timestamp headers (older devices) are not supported: such files get
  `fit_unsupported_feature`. A second reader is only worth it if real archives contain many.
- Positions are semicircles: degrees = semicircles × 180 / 2³¹.
- Licence: the SDK is under Garmin's FIT Protocol License (use in your own software; no redistribution
  of the SDK itself, and nothing that would put it under a copyleft licence). Matters for an open-source
  engine at the product stage.

## Archives and the inventory

Before the importers for the Strava archive and the Garmin export are written, the real layout of both has to be
known, and the files never leave the NAS. `trailden-engine inventory` unpacks one export ZIP and says what is in it
without showing a personal value, so the report can be pasted into the chat. On the NAS it is run by
`ops/inventory.sh` (see `ops/README.md`, "Describing an export").

```
trailden-engine inventory ARCHIVE --into FOLDER [--number N] [--lenient-headers]
                          [--max-members N] [--max-total-gb N] [--max-member-gb N] [--max-ratio N]
```

It prints the report and saves it next to `FOLDER` as `<folder name>.inventory.txt` and `.inventory.json` (never inside
it). The report never names the ZIP or the folder: "archive #1, 812 MB, 4,213 files". Nothing it prints ever echoes
a path, a file name or a library's message: usage errors, refusals and crashes are a fixed code, whole numbers and a
class name (`tests/test_inventory_privacy.py` drives the command with markers in the archive's name and the target's
path, for good runs, refusals, bad arguments and crashes, and checks stdout and stderr).

### Unpacking (`trailden_engine.archive`)

Plain Python (`zipfile`, `gzip`); nothing from the ZIP is ever run, imported or evaluated. The target must not exist
or be empty. The ZIP is unpacked into a hidden `.partial-*` folder next to it and renamed into place at the very end,
so a refusal leaves exactly what was there before (a killed run leaves a `.partial-*`; `ops/inventory.sh` removes
those). Every entry of a ZIP is checked before the first byte is written. A refusal is `ArchiveError` with a fixed code
(the report also says in words which rule it is, and which flag raises the limit, if it is one):

| Code | When |
|---|---|
| `archive_unreadable`, `archive_corrupt`, `archive_unsupported` | not a ZIP (or missing); a member fails its checksum or its data is damaged; a compression method `zipfile` can't read |
| `target_not_empty`, `write_failed`, `disk_space_low` | the target exists and is not empty (or is a link or a file); a write failed; free space (plus 1 GB) is less than the declared size |
| `path_absolute`, `path_traversal`, `path_backslash`, `path_drive`, `path_invalid`, `path_too_deep` | a name starting with `/`, with a `..` or `.` part, with a backslash, with a drive letter (`C:`), with an empty part, or with more than 32 parts |
| `name_control_character`, `name_too_long`, `name_not_utf8` | a control character (also C1, line separators, right-to-left overrides); a part over 255 bytes or a path over 1024; a name flagged UTF-8 that is not |
| `entry_symlink`, `entry_special`, `entry_encrypted` | a symbolic link, a device, pipe or socket (from the Unix attributes); an encrypted member |
| `entry_duplicate`, `entry_case_collision`, `entry_conflict` | the same name twice; two names that differ only in case or Unicode form (NFC + casefold, checked on every parent folder too: the NAS dataset may ignore case); a name that is a file and a folder |
| `too_many_members`, `total_too_large`, `member_too_large`, `ratio_too_high`, `size_mismatch`, `nesting_too_deep` | see the limits; a member whose real size differs from its header |

A name that is not flagged UTF-8 and holds bytes above 127 is read as UTF-8 if it is (many tools forget the flag), else
as cp437 as Python does, and counted ("names not in UTF-8" in the report) rather than refused: the name is masked in the
report anyway.

A ZIP inside the ZIP (a member whose name ends in `.zip` and starts with the ZIP signature) is written to a scratch
file, unpacked into a folder with the member's name, and deleted. Its members count towards the same totals, and its
entries go through the same checks. A `.zip` that is not a ZIP stays an ordinary file. `.gz` members are **not**
unpacked: `open_binary()` reads them through gzip when the inventory looks into them, with the caps below.

| Limit (default) | Flag | What it bounds |
|---|---|---|
| members 250,000 | `--max-members` | entries of the ZIP and of every ZIP inside it, folders included (also checked from the end-of-directory record, before Python parses a huge directory) |
| total 64 GB | `--max-total-gb` | bytes written to disk over the whole unpacking, nested ZIPs included. Counted twice: from the headers before anything is written, and as bytes actually written |
| one member 8 GB | `--max-member-gb` | one member unpacked (also one `.gz` read through gzip) |
| ratio 200 | `--max-ratio` | unpacked bytes per compressed byte, for members over 16 MB |
| nesting 3 | (fixed) | the export, and three ZIPs inside it |
| free space | (fixed) | declared size of each ZIP + 1 GB must be free before it is unpacked |

The ratio is worked out from the compressed bytes **actually read from the file** (the file position), not from the
header's `compress_size`, which a hostile ZIP can lie about. What `zipfile` does with lying headers was tried first: a
header that says the data is smaller than it is gives `archive_corrupt` (bad CRC), a header that says it is larger
gives `size_mismatch` (the stream ends early; `zipfile` itself does not notice), a compressed size that hides a bomb
inside padding is stopped by the ratio while streaming. Pieces of the test archives that make these are in
`trailden_engine.testing.archives`.

### The inventory (`trailden_engine.inventory`)

Sections of the report: the archive (size, files, nested ZIPs, highest compression); **path patterns** with counts; file
types (count and size in MB); **FIT** (see below); GPX and TCX (counts, how many the engine reads, the rest by our
error code); **CSV** and **JSON** by name pattern and shape; what files with no known ending look like (fit, gzip, zip,
xml, json, text, binary); duplicates (sha256 after gunzip, so `x.fit` and `x.fit.gz` match; only the number of groups
and extra copies); and the files that could not be looked into, by our code. One bad file is counted and the run goes
on. The text report has lines of at most 100 characters. It is cut to what can be pasted (150 patterns, 60 CSV and 60
JSON groups, 200 key paths per JSON group, each saying how many were left out); the data and the saved `.json` file
hold everything.

**Name patterns.** Every part of a path is read left to right and replaced piece by piece: an e-mail address is
`<email>`, a UUID `<uuid>`, a run of 8 or more hex characters that is not only digits `<hex>`, a run of digits `<n>`,
and a run of letters stays only if it is made of words from a fixed vocabulary of generic file and folder words
(`activities`, `media`, `uploaded`, `files`, `part`, `summarized`, `fitness`, `connect`, ...), else it is `<word>`.
A run is split on case changes and lower-cased before the look-up, so `summarizedActivities` stays readable. The
vocabulary holds no name and no word that is also a common first name (`max` and `di` are only kept next to each
other as `MaxMet` and `DI_CONNECT`). Only the file endings in a fixed list (`fit`, `gz`, `csv`, `json`, `jpg`,
...) are shown; an unknown ending is `<word>`. Non-ASCII punctuation and `@` become `?`. A name over 120 characters, or with
over 12 placeholders, is `<long name>`. A second, plainer check (`pattern_is_safe`) re-reads every finished pattern, and
the tests do the same with a third reading on thousands of random names. When in doubt a piece is masked.

**CSV.** Per file pattern and shape: rows, columns, delimiter (comma, semicolon, tab, pipe), an encoding guess
(ascii, utf-8, utf-8 with BOM, utf-16, "not utf-8", read as windows-1252). The first row is shown as column names only
when ALL of this holds, else each cell is `<cell, N chars>`:

1. there are at least two data rows, and the first two rows have the same number of cells;
2. every cell is name-shaped: 1 to 48 characters, starting with a letter (any alphabet, accents too), then letters,
   spaces and `_ - . / ( ) % : ' & +` only, at most five words; no digit, no `@` (an empty cell is shown as `<empty>`,
   at least one cell is not empty);
3. at least 80 % of the data rows (of the first 200) have that many cells;
4. the data below looks like data, column by column: among the columns that have any value, at least half have
   digits in at least 60 % of their cells. A first row of words over columns of words fails this; so does a list of
   names with a number in only one column.

Repeated column names are shown as repeated (Strava's `activities.csv` repeats `Elapsed Time` and `Distance`). A masked
first row says which rules it did not meet, in fixed words: `too_few_rows`, `row_widths_differ`, `cells_not_names` (with
"3 of 91 cells") and `data_not_numeric`. **`--lenient-headers`** (off by default) changes only rule 2: the header is
confirmed when at least 90 % of its filled cells are name-shaped, and each cell that is not is shown as `<cell, N chars>`.
It is for a real header with a few odd cells that the strict rule would hide whole; `Name,5,300` still fails it. **Not
caught:** a table with no header at all whose first row is words and whose other rows have digits in most columns.
There is a test that says so (`test_known_gap_...`).

**JSON.** Key paths (`$.items[].distance`) with the types found (`string`, `number`, `boolean`, `null`, `object`,
`array`) and counts, arrays as the range of their lengths, and for a group of files how many of them have each path. A key
is shown only if it matches `^[A-Za-z_][A-Za-z0-9_]{0,39}$` and holds no run of 4 digits or 8 hex characters; every other
key (dates, ids, text, e-mail addresses) is `<key>`. An object with 4 or more keys whose values all have the same shape
(the same type, or objects with the same keys) is taken for a map keyed by data, and all its keys are `<key>`. Files of
one name pattern are one group when their key paths overlap by 80 % or more. Depth is capped at 12, paths at 400 per
file, size at 128 MB (a larger file is counted, not read). **Not caught:** a plain one-word name used as a key in a
small map (up to 3 keys) or in an object whose values differ in type. Values are never read into the report.

**FIT.** Every FIT file (plain or `.gz`) is decoded once; its `file_id.type` is the class (`activity`, `monitoring_b`,
`settings`, ...). A type Garmin's profile does not name is shown as its number (`type 49`): that number is the thing to
learn about a new kind of file. For each type: the message types with the number of files and messages, and the field
names with how many messages carry each (names come from Garmin's profile, or are numbers; developer fields are only
counted). Activity files are also run through the engine's real reader: how many it reads, the rest by our error code.
Never times, serials, positions or values.

**Time and memory.** About 0.1 s per one-hour activity FIT (the Garmin decoder is the cost: ~1 MB/s of FIT) and 4 ms per
tiny FIT, so ~2,000 activities and ~10,000 small files take 4 to 6 minutes; the unpacking is limited by the disk.
Peak memory was ~40 MB on a 3,000-file archive; a JSON file is held in memory whole (up to 128 MB).

## Tests

```
.venv/bin/pytest                    # from the repo root
.venv/bin/ruff check engine && .venv/bin/mypy
```

Expected numbers in `tests/test_known_answers.py` are worked out by hand from the scenario (speed × time,
sums of seconds), never computed by engine code. `trailden_engine.testing.synth` builds the made-up files
(FIT through Garmin's encoder, GPX and TCX as text). It places points with the engine's own Earth
radius, so `tests/test_reference_values.py` checks distance, time zones and positions against
hand-written files and outside constants instead.

GPX is read with defusedxml directly (the plan named gpxpy): GPX is simple, and one hardened XML path
for GPX and TCX is easier to keep safe than a second library.

Real-device files: `.venv/bin/python -I engine/scripts/fetch_public_samples.py` downloads 20 public FIT
files from a pinned commit of python-fitparse (MIT), each checked against its sha256, into
`tests/.public-samples/` (ignored by git). Their tests are skipped until then.
