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
trailden-engine inventory ARCHIVE --into FOLDER [--number N]
                          [--max-members N] [--max-total-gb N] [--max-member-gb N] [--max-ratio N]
```

It prints the report and saves it next to `FOLDER` as `<folder name>.inventory.txt` and `.inventory.json` (never inside
it). The report never names the ZIP or the folder: "archive #1, 812 MB, 4,213 files". Nothing it prints ever echoes
a path, a file name or a library's message: usage errors, refusals and crashes are a fixed code, whole numbers and a
class name (`tests/test_inventory_privacy.py` drives the command with markers in the archive's name and the target's
path, for good runs, refusals, bad arguments and crashes, and checks stdout and stderr).

**When a run stops after the files were unpacked** (a crash, the memory limit, SIGTERM, Ctrl-C) the unpacked folder is
kept, and the failure report says so: `unpacked_files_kept: true` and, only when the target's name is a UTC time stamp
(`ops/inventory.sh` names it so; a name somebody chose is never printed), `unpacked_folder`. A stop by SIGTERM or SIGHUP
(systemd stopping the unit) is turned into a normal exit (143 / 129), so the hidden `.partial-*` folder of an unpacking
that was still running is removed on the way out; after SIGKILL or the kernel's memory killer nothing can be printed,
and `ops/inventory.sh` says where the files are and how to delete them.

### Unpacking (`trailden_engine.archive`)

Plain Python (`zipfile`, `gzip`); nothing from the ZIP is ever run, imported or evaluated. The target must not exist
or be empty. The ZIP is unpacked into a hidden `.partial-*` folder next to it and renamed into place at the very end
(a rename onto an empty folder replaces it in one step, so a failed rename leaves the caller's empty folder as it was),
so a refusal leaves exactly what was there before (a run killed by SIGKILL leaves a `.partial-*`; `ops/inventory.sh`
removes those). Every entry of a ZIP is checked before the first byte is written. A refusal is `ArchiveError` with a fixed code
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
| members 250,000 | `--max-members` | paths of the ZIP and of every ZIP inside it: its entries **and the folders it only implies** (`a/b/c.txt` is three members), counted once each. Also checked from the end records, before Python parses a huge directory (see below) |
| total 64 GB | `--max-total-gb` | bytes written to disk over the whole unpacking, nested ZIPs included. Counted twice: from the headers before anything is written, and as bytes actually written |
| one member 8 GB | `--max-member-gb` | one member unpacked (also one `.gz` read through gzip) |
| ratio 200 | `--max-ratio` | unpacked bytes per compressed byte, for one member over 16 MB, and for the whole archive once it wrote 256 MB (see below) |
| nesting 3 | (fixed) | the export, and three ZIPs inside it |
| free space | (fixed) | declared size of each ZIP + 1 GB must be free before it is unpacked |

The ratio of one member is worked out from the compressed bytes **actually read from the file** (the file position), not
from the header's `compress_size`, which a hostile ZIP can lie about. Members that each stay under 16 MB do not escape: the
whole archive is judged too, as the bytes of the files written (the scratch copies of nested ZIPs left out) over the size of
the ZIP on disk, which no header can lie about, once 256 MB were written (`total_ratio_floor_bytes`; a test uses the real
floor with a synthetic stream, 18 x 15 MiB from a 1 MiB archive).

**The end records.** `zipfile` believes the ZIP64 end record whenever the ZIP64 locator stands right before the plain end
record, not only when the plain one holds 0xFFFF, so the pre-check reads it the same way (and both places `zipfile` may look
in; the larger claim wins; `tests/test_archive_limits.py` compares it with `zipfile._EndRecData` on plain, commented,
ZIP64, ZIP64-with-sentinels and prepended-data files). A ZIP that claims more entries than the limit, or a central directory
bigger than `max_members x 300 bytes + 1 MiB`, is refused (`too_many_members`) before `zipfile` reads the directory. What `zipfile` does with lying headers was tried first: a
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

**Three word lists decide what a report may show of a name.** Anything in an export can be a person's value that merely
looks like a name of something: a file name, a first CSV row, a JSON key. So there is no shape rule that lets a word
through ("it looks like an identifier"): a word is shown only if it is in a fixed list of generic words, and everything
else is masked. The lists are English, ASCII, lower case, and hold no first name, no surname, no place and no brand:
`tests/test_vocabulary.py` checks every list against a list of several hundred such names (also the reviewer's: `best`,
`pool`, `post`, `day`, `star`, `race`, `mass`, `bone`, `walk`, `fat`, `new`, `old`, `split`, `list`, `ride`, `meta`, device
and bike brands), **and against every two words written together and every three short words** (`to` + `by` is Toby,
which is why `to` and `by` are not in the path list). Each list contains the one before it:

| List | Words | Used for |
|---|---|---|
| path words (`masking.VOCABULARY`) | 296 | file and folder names |
| column words (`vocabulary.COLUMN_STRONG` + `COLUMN_WEAK`) | 411 + 29 | CSV header cells |
| key words (`KEY_STRONG` + `KEY_WEAK`) | 469 + 33 | JSON keys |

A **weak** word is generic but also somebody's name or a place: `max`, `min`, `pace`, `power`, `watts`, `cadence`, `low`, `high`,
`pool`, `long`, `wind`, `cloud`, `best`, `day`, `sessions`, `fat`, `mass`, `rem` (and for JSON keys `key`, `parent`,
`rule`, `list`)... It is shown only when a strong word stands right beside it in
the same cell or key (`Max Heart Rate`, `Pool Length`, `Elevation Low`), or as one of eleven fixed pairs (`Max Watts`,
`Fat mass`, `Max Cadence`). Alone, or next to another weak word (`Best Pool`, `Day Post`, `bestPool`), it is masked; the path list has no
weak words at all. Everything is compared **in ASCII only**: a piece with any other character is never a word (the Kelvin
sign lower-cases to a plain `k`, and must not turn into the word it spells), and a cell or key with a digit, `@` or any
non-ASCII character is masked whole. **The words are English.** A column or key in another language shows as `<cell ...>` or
`<key>`; column and key names are not personal, so Ákos can tell Claude what they are, and the lists can be extended.

**Name patterns.** Every part of a path is read left to right and replaced piece by piece: an e-mail address is
`<email>`, a UUID `<uuid>`, a run of 8 or more hex characters that is not only digits `<hex>`, a run of digits `<n>`,
and a run of letters stays only if it is made of words from the path list (`activities`, `media`, `uploaded`, `files`,
`part`, `summarized`, `fitness`, `connect`, ...), else it is `<word>`. A run is split on case changes and lower-cased
before the look-up, so `summarizedActivities` stays readable. `max`, `di` and `met` are only kept as the exact adjacent
pairs `MaxMet` and `DI_CONNECT` (both second readings, `pattern_is_safe` and the test's own checker, hold a phrase word to
its partner). Only the file endings in a fixed list (`fit`, `gz`, `csv`, `json`, `jpg`, ...) are shown; an unknown ending
is `<word>`. Non-ASCII punctuation and `@` become `?`. A name over 120 characters, or with over 12 placeholders, is
`<long name>`. A second, plainer check (`pattern_is_safe`) re-reads every finished pattern, and the tests do the same with
a third reading on thousands of random names. When in doubt a piece is masked.

**CSV.** Per file pattern and shape: rows, columns, delimiter (comma, semicolon, tab, pipe), an encoding guess
(ascii, utf-8, utf-8 with BOM, utf-16, "not utf-8", read as windows-1252). The first row can be a person's data that only
looks like a header (a list of names, gear, a pivot table), so two things must hold before a cell is shown. First, the
first row is **confirmed as a header**, by structure:

1. there are at least two data rows, and the first two rows have the same number of cells;
2. at least 60 % of the filled cells of the first row are generic column words (see above), and at least one is;
3. at least 80 % of the data rows (of the first 200) have that many cells;
4. the data below looks like data, column by column: among the columns that have any value, at least half have
   digits in at least 60 % of their cells (also fractions and circled digits). A first row of words over columns of words
   fails this; so does a list of names with a number in only one column.

Second, **each cell** of a confirmed header is shown only if every word in it is a generic column word (or a weak word
with a strong one beside it). Every other cell, and every cell of a row that is not confirmed, is `<cell 4-8 chars>`: a
length *range* (1-3, 4-8, 9-16, 17-32, 33+), never the exact length. Repeated column names are shown as repeated
(Strava's `activities.csv` repeats `Elapsed Time` and `Distance`). A masked first row says which rules it did not meet, in
fixed words: `too_few_rows`, `row_widths_differ`, `few_generic_words` (with "3 of 91 cells") and `data_not_numeric`.
**Changed from the first version:** the row-wide veto "every cell is name-shaped" and the `--lenient-headers` flag are
gone. They protected nothing once each cell is checked against the list, and they hid a whole real header for one odd
cell (a digit, a long cell). **Not caught:** a table with no header at all whose first row is made only of generic column
words and whose other rows hold digits (`Distance,Elapsed Time` over numbers): it is shown, and it holds nothing personal
(`test_known_gap_...`). A line over 1 MiB makes the file unreadable (`csv_unreadable`); of each sampled row only the first
400 cells are kept (its real width is still counted).

**JSON.** Key paths (`$.items[].distance`) with the types found (`string`, `number`, `boolean`, `null`, `object`,
`array`) and counts, arrays as the range of their lengths, and for a group of files how many of them have each path. A key
is shown only if every word in it (split on `_` and case changes) is a key word and it has no digit and is at most 40
characters long; every other key is `<key>` (`hr_219`, `Anna2`, `_15_07_31`, `vO2Max`, names, dates, e-mail addresses:
**keys with a digit are masked, also real ones such as `vO2MaxValue`**). An object whose keys are **mostly (more than
half) not key words** is taken for a map keyed by data, and ALL its keys are `<key>`, whatever the values are (a gear map
with a missing entry, an optional field, values of different types, two keys); a list of one-key objects with unknown
keys comes out as `[].<key>`. Files of one name pattern are one group when their key paths overlap by 80 % or more: files
with exactly the same paths are found by a hash of the paths, the rest are compared with the (at most 16) groups of the
same name pattern, and past 16 a file joins the closest one and the group says so; at most 1,000 JSON groups and 2,000 CSV
groups are listed, the files beyond are counted. Depth is capped at 12, paths at 400 per file, **values at 2,000,000 per
file** (the walk stops there and the report says so), size at 48 MiB (a larger file is counted as `json_too_large`, not
read). **Not caught:** a key made only of generic words that is a value anyway (a gear item called `Bike`), in an object
whose other keys are generic words as well. Values are never read into the report.

**FIT.** Every FIT file (plain or `.gz`) is decoded once; its `file_id.type` is the class (`activity`, `monitoring_b`,
`settings`, ...). A type Garmin's profile does not name is shown as its number (`type 49`): that number is the thing to
learn about a new kind of file. For each type: the message types with the number of files and messages, and the field
names with how many messages carry each (names come from Garmin's profile, or are numbers; developer fields are only
counted). Activity files are also run through the engine's real reader: how many it reads, the rest by our error code.
Never times, serials, positions or values. **A file over 32 MiB (decompressed), or with more than 500,000 messages (the
decode is stopped at the 500,001st), is not decoded: it is counted as `too_large`** next to the error codes. A GPX or TCX
over 64 MiB (decompressed) is counted the same way.

**Time and memory.** Measured on the dev box (Python 3.12, one core used), each in a fresh process:

| What | Peak memory | Time |
|---|---|---|
| a Garmin-shaped export, 3,013 files (3,000 small FIT) | 35 MB | 1.3 s |
| unpacking a ZIP of 221,202 members (220,000 files, `max_members` is 250,000) | 339 MB | 26 s (the disk) |
| the inventory of those 220,000 unpacked files | 58 MB | 34 s |
| the collision registry alone, 250,000 entries 8 folders deep | about 100 MB | 3 s |
| decoding a FIT of 200,000 messages (5 MB) | about 180 MB (about 1 KB a message: the 500,000 cap is about 0.5 GB) | 4.3 s (about 1 MB/s of FIT) |
| a GPX of 61 MB (240,000 points), read by the engine | about 0.5 GB | 4 s |
| a CSV of 105 MB with 3.2 million rows | 30 MB | 1.5 s |
| a CSV of 105 MB made of 100 lines of 524,000 cells | 42 MB | 0.7 s |
| a JSON of 63 MB of records (8 keys each) | 0.36 GB | 2 s |
| a JSON of 63 MB of empty `{}` or `[]` | 1.7 GB | 3-4 s |
| a JSON of 63 MB of one-key objects `{"":0}`, or of two-character strings | 2.0 GB, 1.8 GB | 3 s |
| a JSON of 63 MB of `[[]]` (the worst shape found: millions of nested small containers) | **2.3 GB** | 5 s |

A JSON file is held in memory whole while it is parsed, and that is the largest memory use there is: up to 36 times the
file in the worst shape found. So the size cap is 48 MiB (1.7 GB at that worst shape; the old 128 MiB would have needed
4.5 GB, and 64 MiB leaves only 0.7 GB under the limit), and `ops/inventory.sh` runs the program with `MemoryMax=3G`
(`--memory-gb N` changes it) and `TasksMax=64`. The memory limit also counts the page cache of the files read, which the
kernel can drop; what that does to a real run is for the NAS to show. About 0.1 s per one-hour activity FIT and 4 ms
per tiny one is the old estimate; the measured speed of the decoder is about 1 MB/s of FIT, so ~2,000 activities and ~10,000
small files take 4 to 6 minutes; the unpacking is limited by the disk. What only a real export can show: how much a real
2 GB Garmin export takes, and what its largest JSON file is.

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
