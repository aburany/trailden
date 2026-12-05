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

## Load and thresholds

Turns an activity into **points on one scale for all sports**, and finds the thresholds the points need from
the activities themselves. Pure Python and numpy, no database. Code: `trailden_engine/load/`.

Every rule below says where it comes from:

- **named in the plan**: the plan in the vault asks for it;
- **recalled, not checked**: a paper or book known from memory. There was no network when this was written, so
  none of these was looked up. Check them before anything is said in public;
- **our choice**: we picked it, and it is a number to tune once real data is in;
- **guess**: a number with no source at all. Listed again at the end.

```python
prepared = prepare_activity(activity)                  # cleaned heart rate, speed, grade-adjusted speed
curves = curves_of(prepared)                           # mean-maximal curves: also the threshold inputs
history = build_history(all_curves, manual)            # thresholds over time, each set with a valid_from
load = compute_load(prepared, thresholds_at(history, prepared.start), settings, policy, rpe=...)
# or, in one call: load_for_activity(activity, history, settings, policy, rpe=...)
```

### The scale (named in the plan)

**One hour at your threshold = 100 points.** Points = hours x IF^2 x 100 (swimming: IF^3, the usual
convention: drag grows faster in water). Hours count only **training seconds**: a stopped timer is not
training, and neither is a stretch that was cut out because it was too fast for the sport (see "Sanity
limits"). The first table says how each method finds its intensity; `ActivityLoad` holds the result of *every*
method the sport supports, each with its own points, IF, seconds used, confidence and reason codes.

| Method | IF, or what replaces it | Sport | Source |
|---|---|---|---|
| `power` | normalised power / FTP | ride | named in the plan; NP is Allen & Coggan, recalled, not checked |
| `grade_adjusted_pace` | normalised grade-adjusted speed / critical speed | run | named in the plan; the same normalisation on speed is **our choice** |
| `swim_pace` | distance / moving time / CSS, IF^3, and the hours are the **moving time** | swim | named in the plan; moving time is **our choice** |
| `heart_rate` | Banister TRIMP / TRIMP of one hour at threshold heart rate x 100 | all, not strength | named in the plan; Banister recalled, not checked |
| `rpe` | minutes x RPE x 100 / (60 x 7) (session-RPE, Foster) | strength | named in the plan; Foster recalled, not checked |
| `fallback` | hours x points per hour for the sport | all | named in the plan; the rates are **guesses** |

- **Normalised power** (Allen & Coggan): a 30-second rolling mean over the valid training seconds in order, the
  mean of the 4th powers, the 4th root. Only full windows count. Seconds with no value are left out of the
  sequence; a pause is simply not there.
- **TRIMP** (Banister, recalled, not checked): for each training second,
  HRr = (HR - rest) / (max - rest) clamped to 0..1, and TRIMP += (1/60) x HRr x a x e^(b x HRr). `(a, b)` is a
  **profile setting** (`LoadSettings`): (0.64, 1.92) by default, which are Banister's values for men as
  recalled; (0.86, 1.67) for women, also as recalled (`BANISTER_FEMALE`). Both pairs are from memory, not
  checked against the paper. They are never guessed from a name. Because points = TRIMP / TRIMP of
  one threshold hour, **`a` cancels**: only `b` moves the points.
- **Swimming** (our choice): pace = distance over the seconds the swimmer was **moving**, and the hours are
  those seconds, so a rest at the wall is neither slow swimming nor swimming at a speed the file interpolated
  through it. Moving = the distance grew in that second, when the file has a distance. A **pool length the
  file counts in one jump** (the distance stands still, then gains a whole length: seen in one public sample
  file, for 27 of its 113 lengths) took time too: its metres are taken to have been swum at the pace of the
  other lengths (**a guess** about that length). In open water such a jump is a GPS fault and adds nothing. If growing distance leaves
  under a minute, or a pace over the swim top speed (every length comes as a jump), the speed is asked
  instead: moving = speed above 0. If the speed never drops to 0 either, the file does not show the rests: the
  mean speed over the whole active time is used, at low confidence, with `swim_rests_unknown`.
- **Strength**: `rpe` uses the CR-10 rating of the session (a number you give per activity, 0 < RPE <= 10),
  never heart rate. **"One hour at RPE 7 is one hour at threshold" is my guess** (`rpe_at_threshold`, a setting;
  results say `rpe_calibration_guess` and have low confidence until `rpe_calibrated` is set). **The volume
  method (sum of reps x weight / e1RM) needs the watch's set messages and is NOT in this step.** Strength is
  `strength_training`, `yoga` and `pilates`. `cardio_training` and `hiit` are heart-rate work: family `other`.
- **Fallback points per hour** (settings, all **guesses**): ride 50, run 60, swim 50, walk/hike 30, ski 50,
  row 55, other 30, multisport 55, strength 40.
- A method needs at least 60 valid seconds and data on at least 80 % of the training seconds (our choice).
  Seconds without data are taken to be like the others and count in the training time; under 98 % coverage the
  result says `some_seconds_missing`. Seconds that were cut out are not training seconds, so they are in
  neither count.
- A level more than 10 times the threshold says the threshold is wrong: the method is not possible
  (`invalid_threshold`).

### Which method counts for the points: an open question

On an interval session, power points and TRIMP points differ, so **mixing methods inside one sport can make
the fitness line jump**. The plan says "one method per sport across the whole history". Whether to follow
that, and which method, is **open (for me to decide). Nothing here decides it.** The code works out every
method and takes the choice as an input, `LoadPolicy`:

- **`cascade`** (the default): the first *possible* method in a fixed order for the family: ride power, then
  heart rate, then fallback; run grade-adjusted pace, heart rate, fallback; swim pace, heart rate, fallback;
  walk/hike, ski, row, other and multisport heart rate, fallback; strength RPE, fallback.
  So one sport can be measured by different methods on different days.
- **`fixed`**: one named method per family for the whole history (`LoadPolicy("fixed", {"ride": "heart_rate"})`).
  An activity that can't use it gets the next possible method **after it** in the cascade (it goes on down; it
  never goes back up, so a power-only ride under a fixed heart-rate policy gets the fallback, not its power)
  and the reason `not_the_sport_method`. A family with no entry follows the cascade.
- `method_coverage(results, "ride")` counts, for one family, how many activities each method is possible for
  (that is what `fixed` on that method would cover), how many each was picked for, and how many were marked
  `not_the_sport_method`. Use it to show what `fixed` would mean before choosing.
- Strength never uses heart rate: it is not even worked out for that family.

**Power and heart rate do not agree on one ride, and the 0.95 on heart rate is a guess.** FTP is 95 % of the
best 20-minute power (Allen & Coggan); the threshold heart rate is 95 % of the best 20-minute heart rate, by
analogy only. Both assume those 20 minutes were all-out. A made-up rider whose true threshold is 250 W at
165 bpm (max 190, rest 50), and whose hardest 20 minutes in the window are *at* threshold, not all-out, gets
FTP 237.5 W and threshold heart rate 156.75 bpm; **one steady hour at the true threshold then scores 110.8 by
power and 120.6 by heart rate**, not 100 and 100. Rides that have both power and heart rate can calibrate the
heart-rate factor later, from my own data. Not done here.

### Sanity limits on speed and altitude (our choice; every number a guess)

A second faster than its sport can go is not that sport. Per family, the plausible top speed:

| Family | Top speed | | Family | Top speed |
|---|---|---|---|---|
| run | 9 m/s (32 km/h) | | row (also paddling) | 8 m/s (29 km/h) |
| walk / hike | 7 m/s (25 km/h) | | swim | 2.5 m/s (9 km/h) |
| ride, multisport | 28 m/s (100 km/h) | | other, strength | 70 m/s (only a wild GPS point) |
| ski | 40 m/s (144 km/h) | | vertical, running | 3 m/s up or down |

- **A sustained stretch over the limit** (30 seconds or more in a row: a watch left running in a car) is **cut
  out**: those seconds stop being training time. They are in no method's duration (pace, heart rate, fallback),
  not in the 80 % rule and not in the curves, where they count like a pause. The count is
  `implausible_speed_cut`; every method of that activity says `implausible_speed`; its pace method drops to low
  confidence; and **its pace is not used for any threshold** (`pace_excluded: "implausible_speed"`), because
  the slow parts of a drive are still in it. A 50-minute run with a **clean** 10-minute drive after it (all of
  it over the limit) scores exactly what the run alone scores. A real drive with slow parts under the limit
  still adds them: the review measured 101.3 points instead of 74.1. A ride is never cut by a car under
  100 km/h, and the limit also applies to an indoor speed stream (one reading 105 km/h leaves 0 points).
- **A shorter one is a glitch** (`speed_glitch`): a speed value is dropped; a GPS point that implies an
  impossible step from its neighbours is left out before the speed is made.
- **Where the filter lives:** inside `load/`, on the 1 Hz distance, not in `track.py`. So the load, the curves
  and the grade are right, but **the workout's own summary distance is not corrected** by it.
- **Speed made from distance** (GPX files have no speed): the mean of the (up to four) 1-second steps around a
  second that lie in training time. A step is what was covered *during* a second, so nothing is lost at the
  edge of a pause.
- **Altitude: a step no one can climb is a break.** When the altitude of two seconds that follow each other in
  training time differs by more than 3 m for each second between them (a barometer re-calibrated in a pause, a
  wet sensor port), no grade is taken across it: the smoothing and the 100 m window stop there
  (`altitude_break`). A pause counts as no time: a 15 m jump across a pause is a break, 2 m of drift is not.

### Cleaning wrist heart rate (our choices)

Used by TRIMP and by the heart-rate thresholds. Each rule leaves a count of seconds under a fixed code in
`ActivityLoad.cleaning`.

| Rule (code) | What it does |
|---|---|
| `hr_impossible` | below 30 or above 230 bpm: removed (a dropout often reads 0) |
| `hr_cold_start_spike` | in the first 180 active seconds, seconds more than 30 bpm above the median of the next 240 active seconds: removed, if there are at most 90 of them (a short burst; a long one is a real hard start). Not applied when fewer than 60 seconds follow |
| `hr_cadence_lock` | runs only. Optical wrist sensors can lock onto the step rate and report it as heart rate. FIT running cadence is strides per minute per leg, so steps per minute = 2 x cadence (a median cadence over 125 is taken as steps already). A 60-second window is locked when at least 90 % of its seconds have heart rate within 2 bpm of the step rate **and** the heart rate moves in it (range of at least 6 bpm). The activity is **flagged** when at least 180 seconds are locked and they are at least 10 % of the seconds that have both values, **or** at least 600 seconds are locked whatever the share (a 25-minute lock in a 5-hour run is 8 %) |

A flagged activity keeps its heart rate in the stream, but it is **not used for any threshold**, and its
heart-rate load has **low confidence** (`cadence_lock`). Power under 0 or over 3000 W is removed too
(`power_impossible`). What these rules miss is under "Known limits".

### Grade and grade-adjusted speed

- **Minetti et al. 2002** (named in the plan, recalled, not checked): cost of running
  C(i) = 155.4 i^5 - 30.4 i^4 - 43.3 i^3 + 46.3 i^2 + 19.5 i + 3.6 (J/kg/m), valid for i from -0.45 to +0.45.
  Grade-adjusted speed = speed x C(i) / C(0), with C(0) = 3.6. Uphill it is faster than the real speed; on a
  gentle downhill it is slower. The grade is **clamped** to -0.45..0.45 (the seconds cut off are counted as
  `grade_clamped`).
- **Grade of a second** (our choice): altitude smoothed with a centred 15-second mean (the window shrinks
  symmetrically at the ends, so a straight ramp stays straight); then the smoothed altitude change over the
  **100 m of distance** around the second (50 m either side; one-sided at the ends), not second to second.
  With under 20 m of distance in that window the grade is 0 (`grade_unknown`). Neither crosses an altitude
  break (see "Sanity limits").
- **Altitude source**: a FIT or TCX altitude is taken to be the watch's smoothed barometric altitude: high
  confidence. A **GPX-only** altitude is GPS height: `gpx_altitude`, **low** confidence. Outdoors with no altitude
  at all: grade 0, `grade_assumed_flat`, low. **Indoor or treadmill**: grade 0, `indoor_grade_flat`, medium. The
  result always says which.
- **Speed**: the file's own speed when it covers at least half the active seconds; otherwise made from the
  distance (see "Sanity limits"). GPX files carry no speed, so they always take the second way.
- Checks: C(0) = 3.6; C(+0.1) = 5.968214 and C(-0.1) = 2.151706 (worked out by hand in the tests); a steady 10 %
  climb; a made-up hour up a 5 % hill built with `synth` at the speed whose grade-adjusted speed is the critical
  speed gives 99.99 points (tolerance 0.2: a FIT file keeps altitude in 0.2 m steps and speed in mm/s).

### Mean-maximal curves

The best average over 5 s, 1, 3, 5, 10, 20, 30 and 60 min for power, grade-adjusted speed (runs, outdoors only),
cleaned heart rate, and swim speed. Each point also says where its window starts (`start_s`, seconds after the
first second of the grid), because step 5c (best efforts) will reuse the curves.

- **A window is D consecutive seconds of the 1 Hz grid.** It never glues two efforts together across a pause.
  Two efforts of 10 minutes at 300 W around a 30-minute pause give a best 20 minutes of **150 W**, not 300.
- **A paused second** (timer stopped), and a second that was cut out for its speed, counts as **0** for power
  and speed (you were not moving), and **voids** the window for heart rate.
- **A hole** (an active second with no value, a sensor dropout longer than the 30 s the resampler fills) voids
  the window for every channel.
- **A short hole made by cleaning does not** (our choice): up to **5 seconds** in a row with a value on both
  sides (one wild power sample, a heart-rate dropout that read 0) are filled in a straight line between their
  neighbours before the curve is made. A longer hole, or one at the edge of a pause, still voids. Only the
  curves are filled; the load leaves a missing second out, as before.
- A window needs all D seconds, so a short activity has no point at a long duration. Ties go to the earliest
  window.
- **Left out of the pace markers: treadmill and other indoor runs** (`pace_excluded: "indoor"`), and any
  activity with a stretch cut out for its speed (`"implausible_speed"`). Pool swims are *not* left out of swim
  speed: they are the only swims there are.
- `standout` (our choice): how far the best effort stood out from the rest of its activity: the best average
  over the **median** of the training seconds outside that window (power: the best 20 minutes; grade-adjusted
  speed: the largest of the 3, 5, 10 and 20 minute ones; the rest must be at least 5 minutes). The median, so
  that stops and coasting don't make an easy day look like one with an effort in it. Used below.

### Thresholds

| Value | Rule | Source | `basis` code |
|---|---|---|---|
| `ride.ftp` | 95 % of the best 20-minute power | Allen & Coggan, recalled, not checked | `best_20min_power_x095` |
| `run.critical_speed` | 2-parameter model, distance = CS x time + D', least squares on the best grade-adjusted speeds at 3, 5, 10 and 20 minutes. Valid when there are 3 durations, CS > 0, 20 <= D' <= 600 m, no best speed is more than 3 % off the model, and CS is under the 20-minute speed | the model: named in the plan (Monod & Scherrer, Moritani, recalled, not checked); the validity limits are **our choice** | `critical_speed_2param_3to20min` |
| `run.critical_speed`, fit refused | 95 % of the best 20-minute grade-adjusted speed | **our choice**, by analogy with FTP | `best_20min_speed_x095` |
| `swim.css` | the same 2-parameter fit on the swim speed stream (only a **real** speed stream: a speed made from distance gives no swim curve; the swim *load* may still use it); **never above low confidence** (a swim window holds the rests at the wall), so it is only a suggestion and never enters the history by itself. CSS is entered by hand | named in the plan (CSS: Wakayoshi, recalled, not checked) | `css_2param_speed_stream` |
| `ride.max_hr`, `run.max_hr` | the **second highest** 5-second mean heart rate (cleaned, lock-free) of the last 365 days, over activities of that group (the highest when there are fewer than three). One wild peak can't set the maximum, and neither can one true maximum. **The same workout imported twice counts twice: duplicates must be removed upstream** (the import step's job) | **our choice**, "robust observed maximum" is named in the plan | `robust_max_5s_hr` |
| `ride.threshold_hr`, `run.threshold_hr` | 95 % of the best 20-minute heart rate (cleaned, lock-free) of the last 90 days. An activity whose value would be at or above the max heart rate in force is not used | Friel's LTHR test is the mean heart rate of the last 20 minutes of a 30-minute effort, as recalled; the 0.95 on a 20-minute best is a **guess**, by analogy with FTP | `best_20min_hr_x095` |
| `swim.*_hr`, `other.*_hr` (hiking, skiing, rowing, ...) | cannot be found from their own activities. **When a set is looked up**, they take the run values **in force** (typed-in ones too), or the ride values if there is no run one, one level less sure; max heart rate takes the higher of run and ride. A value typed in for the group itself wins. They are not stored and not part of an estimate | **our choice**; the note `copied_from_run` / `copied_from_ride` says so | the source's |
| `athlete.resting_hr` | **one value for the athlete**, not one per group: **manual only for now** (later the sleep mat). Until then an assumed 60 bpm, `assumed_default`, low confidence | the 60 is a **guess** | `manual` / `assumed_default` |

Heart-rate thresholds are kept per group (`run`, `ride`, `swim`, `other`): running and cycling heart rates differ.
Manual values have basis `manual` and high confidence.

**Evidence of a hard effort** (our choice; the numbers are guesses). An estimate is only as good as the effort
behind it: easy rides say nothing about a threshold. An activity counts as a hard effort when:

- **it has a usable heart rate and there is a max heart rate to hold it against: the heart rate decides.**
  Hard = the best 20-minute heart rate (of an activity with no 20-minute value, its best 10, 5 or 3 minutes;
  that includes a long activity whose every 20-minute window holds a pause, e.g. with auto-pause, which the
  review found makes easy rides count as hard) is at or over
  **85 % of max heart rate**. The max used is a typed-in one if there is one (it wins over any estimate), else
  the estimated max in force, at its last *witnessed* level. A max estimated from a window is only used, and
  only enters the history, when it is **established**: at least three activities, and the *median* best
  20-minute heart rate of the year's activities is at most 85 % of it. In a window of easy rides only, every
  ride looks hard against that window's own peak; such a max is not established (`not_established`, low);
- **without that verdict, the shape decides:** the best effort stood out from the rest of its activity
  (`standout`): power by at least **30 %**, grade-adjusted speed by at least **10 %**. A hard 20 minutes inside
  an easy ride stands out; a steady easy ride does not; nor does a steady hard hour (see "Known limits");
- **either way, an estimate within 5 % of the value in force (or above it) is a hard effort:** it is as good as
  anything that value stands for.

**Confidence** (our choice): *low* when no hard effort is within 5 % of the estimate (`no_hard_effort`);
*medium* with one; *high* with two, and at least three activities with a value. Critical speed that hangs on a
**single run** (nothing is left without it) is *low* (`single_activity`); it is *high* only when the hard runs
still give the estimate (within 5 %) without their most supportive one, with three 20-minute runs. Max heart
rate is *low* until established, then medium, and high when the top three peaks agree within 5 bpm. Low never
enters the history: **an easy-only window gives no thresholds.** Each value says how many activities it used and
the dates of its window.

### The threshold history

> **Status (5 Dec 2026): parked, do not rely on the automatic values.** A second independent review (of
> `94645bf`) found seven ordinary cases where the self-applying history gives wrong thresholds, some for the
> whole history: two strap spikes before the first max heart rate block a sport for ever; auto-pause makes
> easy rides "hard" (FTP −34 %, the same ride scores double); easy rides with short heart-rate ramps give a
> high-confidence FTP; one long hot ride moves FTP down 32 %; an ordinary runner may never get a max heart
> rate; the "+5 %, once" lift compounds. The cases below and in the tests use flat-line made-up data, which
> hides these. **Decided by Ákos (5 Dec): estimates never apply themselves.** They become suggestions shown
> with the activities behind them, and a value changes the numbers only once he accepts it (at import, the
> history's suggestions can be accepted in one go). That rework comes next; until then **load uses typed-in
> thresholds**, and the rules below describe the estimator, not what is in force. The per-activity load itself
> was found sound with typed-in values. Scripts and reports: `/home/tft/trailden-work/5a/` (dev box).

`build_history(all_curves, manual)` makes a list of `ThresholdSet`, each a full snapshot with `valid_from`.
`thresholds_at(history, when)` gives the set in force, with the swim and "other" heart rates and the resting
heart rate added. **`when` is the activity's start instant: an aware datetime**; a bare date or a naive time is
refused (`invalid_input`). Before the first entry the set holds only the assumed resting heart rate.

- **Causal, on calendar weeks** (our choice): estimates are made **every Monday at 00:00 UTC**, starting with
  the first Monday after the first activity. Only activities that started *before* that instant count, from
  the last **90 days** (**365** for max heart rate). Importing an older file no longer moves the later dates.
  UTC keeps this step simple: **the athlete's own time zone comes in step 5b.**
- **A new entry only when a value really changes** (the noise rule, our choice): by at least 2 % for power and
  speeds, or 2 bpm. A change in confidence alone makes no entry; an entry's confidence and counts are from the
  week it was made.
- **The first value** needs an estimate of at least medium confidence, so evidence of a hard effort.
- **A rise needs a second witness** (our choice). The witness of an estimate is the same estimate made
  *without its most supportive activity*: for FTP and threshold heart rate the second-best activity, for max
  heart rate the third-highest peak, for critical speed the lowest estimate left when one of the runs that hold
  a best is taken away. If the witness is within **5 %**, the rise is taken in full. If not, **one activity
  alone lifts the value by 5 % at most** (5 % over the last witnessed level; `single_activity`,
  `rise_capped`). The rest comes when a second activity supports it, or with a manual value. **Not "once"
  overall:** the level is re-based in between, so three wrong files with easy weeks between them lift FTP by
  15.8 %.
- **A hold, and its end** (our choice). When nothing in the window reaches the value in force any more (the
  activities that set it have left the window), the value **comes down only if the best of the window is a hard
  effort**, and then as soon as **two hard efforts agree** (within 5 %), or, with a single one, after **4
  weekly estimates in a row** that stay within 5 % of each other. Without a hard effort the value is **held**:
  a window with no data at all, or with easy activities only, says nothing about a threshold.
- **Injury break or easy winter?** After a break, the new efforts are hard (by heart rate, or they stand out)
  but fall short of the old value: it comes down. In an easy winter there are no hard efforts at all: it stays.
  **When there is no heart rate and the shape can't tell** (a ride that neither stands out by 30 % nor comes
  within 5 % of the value), **the rule leans to holding the value.** That default is an open question for me.
- **Threshold heart rate stays under max heart rate, in every set.** Two typed-in values that break this are
  refused (`invalid_input`). Otherwise the one with the weaker evidence is left out of the set for as long as
  they don't fit: an estimate yields to a typed-in value; of two estimates the less sure one, then the older
  one, then the threshold. A heart-rate load then says `missing_threshold` and falls back.
- **The first estimate of a value is back-dated** to the first activity and marked `back_dated`. The note stays
  on the value for as long as it is in force, and `ThresholdSet.back_dated` is true for the first set only (its
  `valid_from` is the first activity, although the values were estimated on a later Monday). A value that only
  becomes estimable later is also written into the earlier entries, so older activities have it. A load says
  `thresholds_back_dated` only when its activity **started before the value's estimate date** (the end of the
  value's window): a ride months later in the same set did not need dating back.
- **Manual values always win**, and are laid over the estimates last, from their `valid_from` on. Before that date
  the estimate (if any) is what is in force.

How long each made-up case takes (all are tests in `tests/test_load_review_cases.py`; flat-line data, see the
status note above: with auto-pause, short heart-rate ramps or one long hot ride the outcomes differ):

| Case | What happens |
|---|---|
| one file with 20 minutes at 520 W among honest 280 W efforts | FTP 266 -> 279.3 (+5 %) on the next Monday, never 494; back at 266 after 13 weeks, when the file has left the window |
| injury: 280 W efforts, 180 days of nothing, back with 230 W efforts every two weeks | held at 266 through the break; 218.5 on the Monday after the second hard effort back, 4.4 weeks after the first ride back |
| the same with one hard effort only | 218.5 after 4 weekly estimates |
| one race 12 % over the weekly 250 W efforts | 237.5 -> 249.4 (+5 %); back at 237.5 after 12 weeks |
| two rides with a 20-second strap spike at 222 bpm, true peaks 186 | max heart rate 186 -> 195.3 (+5 %), never 222; back at 186 after 51 weeks (the year's window); one such ride changes nothing |
| a season of weekly hard efforts, then 4 months of easy rides only | FTP stays, with and without heart rate |
| weekly hard efforts improving by 10 % over 13 weeks | followed in four steps of 2 %, each on the Monday after the effort that crossed the 2 % line: never more than a week and 2 % behind |

### Results

Plain frozen dataclasses with `to_dict()` / `from_dict()`. The dicts hold only str, int, float, bool, None, list
and dict, and pass `json.dumps(..., allow_nan=False)`: NaN and infinity become `None` (step 6 stores them in
PostgreSQL jsonb, which refuses NaN). Every result stores `ENGINE_VERSION`. Datetimes are UTC ISO text.
`ActivityLoad` has the picked points, method, confidence and reasons, every method's result, the
`valid_from` of the threshold set used, and the cleaning counts. Nothing from the file (hash, serial number,
position) is in a result.

Reason codes (`load.codes.Reason`): `missing_threshold`, `invalid_threshold`, `assumed_resting_hr`, `cadence_lock`,
`gpx_altitude`, `grade_assumed_flat`, `indoor_grade_flat`, `too_few_valid_seconds`, `some_seconds_missing`,
`no_power_data`, `no_speed_data`, `no_heart_rate_data`, `no_rpe`, `rpe_out_of_range`, `threshold_low_confidence`,
`thresholds_back_dated`, `not_the_sport_method`, `fallback_default_rate`, `rpe_calibration_guess`,
`implausible_speed`, `swim_rests_unknown`. The confidence of a method is the weakest of its data and its
thresholds (so a load by heart rate stays *low* while the resting heart rate is assumed). Cleaning counts
(`load.codes.CleaningRule`): `hr_impossible`, `hr_cold_start_spike`, `hr_cadence_lock`, `power_impossible`,
`grade_clamped`, `grade_unknown`, `speed_glitch`, `implausible_speed_cut`, `altitude_break`.

**Only `EngineError` leaves**, with a fixed code and no value in the message. Every public constructor,
`from_dict` and function checks what it is given: a wrong type, a naive date, a bad dict or a setting that
makes no sense is `invalid_input`. Anything else that goes wrong inside is `internal_error`.

### Speed

Measured on the dev box (Python 3.12, numpy), best of 15 runs, a **6-hour activity at 1 Hz**, for preparing,
curves and load together: a ride with power and heart rate **1.6 ms**; a run with heart rate, cadence, altitude
and speed **3.4 ms**; the same run with a cadence lock to check **5.4 ms**; a run whose speed is made from the
distance **3.1 ms**. A weekly history over 10 years of daily rides takes **0.06 s**, of daily runs **0.12 s**.
(`test_load_serialisation.py` asserts under 100 ms.)

### Guesses

Every number with no source: the fallback points per hour; "an hour at RPE 7 is threshold"; an assumed resting
heart rate of 60; all the cleaning limits (also the 600 s of the cadence lock); **the top speed of every sport
family, the 30 seconds that make a stretch "sustained", and 3 m/s of vertical speed**; the 5 seconds a hole may
have to be filled; "a pool length counted in one jump was swum at the pace of the others"; the 0.95 factors
for critical speed and for the threshold heart rate; the noise limits (2 %, 2 bpm); **the 5 % of "a second witness" and of the step one activity may lift a value; the 4 weekly estimates
that end a hold on one effort; "hard" as 85 % of max heart rate; "established" as a median under 85 % of the
max; standing out by 30 % (power) and 10 % (speed)**; the confidence counts; the 80 % data coverage; "a level
over 10 times the threshold is a wrong threshold"; the 100 m grade window; the choice of 90 and 365 days.

### Known limits

- **A first value may come from one hard effort.** If that one file is wrong, the value is wrong, dated back to
  the first activity, until the file has left the 90-day window and two honest hard efforts agree (13 weeks
  in the test for FTP). **For max heart rate it can last for ever:** against a wrong first max nothing reaches
  85 %, so nothing is "hard" again. A manual value ends it at once.
- **A chairlift or cable car inside a run is not caught** when its raw speed is under the run's top speed:
  grade-adjusted speed has no ceiling, so 8 minutes on a lift scored 676 points instead of 49. Must be fixed
  before `v0.3.0`, with or without the automatic history.
- **A real jump of more than 5 % needs two efforts** inside 90 days (or a manual value); until the second one
  the value rises by 5 % only.
- **"Hard" means a real effort, not an all-out one.** Weeks of sub-threshold work (heart rate over 85 % of max,
  or efforts that stand out) bring a value down to what those efforts give, once the older efforts have left
  the window. And an effort at threshold reads 5 % low through the 0.95 (see the 110.8 / 120.6 example).
- **Without heart rate the evidence is thin.** A steady hard hour does not stand out, so by power alone it is
  no hard effort: a real loss of fitness that shows only in such rides is not followed (the lean is to hold).
  The other way round, an easy ride with one climb 30 % over the rest counts as a hard effort.
- **Max heart rate.** A true maximum reached once in a year is ignored (second highest). An athlete whose
  every activity is hard gets no estimated max (never "established"): type it in. Two spike files lift it by
  5 % for up to a year. An estimated max comes down only with three hard activities whose peaks agree.
- **A value left out because threshold and max heart rate don't fit** makes the heart-rate method impossible
  (fallback) until they fit again.
- **Heart-rate cleaning gaps.** A cadence lock at a perfectly steady step rate gives a flat heart rate and is
  not flagged (three such runs alone can no longer set thresholds, though: their max is not established). A
  cold start longer than 90 seconds is kept (4 minutes at 190 on three rides give a max of 192). An honest
  80-second hill in the first 3 minutes, followed by a long descent, is removed as a cold-start spike. The
  lock rule flags a few honest hilly runs whose heart rate happens to follow the step rate (9 of 200 made-up
  ones).
- **Speed limits catch only what is over the limit.** A slow drive (town traffic under 32 km/h for a run)
  still counts as running; a GPS that wanders for several seconds at running speed is not caught; and the
  workout's summary distance is not corrected at all (the filter is in `load/`).
- **Altitude.** A re-calibration spread over several seconds (under 3 m/s) is read as a hill. GPS altitude
  (GPX) noise makes the grade-adjusted bests of a flat run 1 to 4 % too fast, and they are used as pace
  markers; only the load says `gpx_altitude`.
- **Swimming.** A file whose distance comes only in jumps and whose speed never drops to 0 does not show the
  rests (`swim_rests_unknown`). A pool length that comes as a jump is given the pace of the other lengths,
  which is a guess about that length. The reader does not use the FIT length messages, which would say it
  exactly. CSS stays manual.
- **Weeks are UTC weeks** until step 5b brings the athlete's time zone.
- **The confidence of a value in force is from the week it was made**; it does not rise when later weeks
  support it better.
- **Duplicates.** The same workout imported twice is two witnesses, and two peaks.
- `ENGINE_VERSION` was not bumped with these changes (the version is decided at release).

### What only real data will show

Whether the cadence-lock rule fires on real runs, and whether its 6 bpm "heart rate moves" test is right; whether
FIT altitude from my watch is smooth enough for the 100 m window, and how often the 3 m/s break fires; whether
the critical-speed fit holds on my runs (the 20..600 m D' range and the 3 % misfit are guesses at what is
normal); how pool-swim files record rests and distance (CSS stays manual); whether 85 % of max heart rate and
"standing out by 30 % / 10 %" separate my hard days from my easy ones; whether my easy runs keep the median
under 85 % of my max, so that the max gets established; the real spread between power points and TRIMP points
on my interval sessions (that is the open question above); how many activities each method covers
(`method_coverage`).

## Tests

```
.venv/bin/pytest                    # from the repo root
.venv/bin/ruff check engine && .venv/bin/mypy
```

Expected numbers in `tests/test_known_answers.py` are worked out by hand from the scenario (speed × time,
sums of seconds), never computed by engine code. The load tests (`tests/test_load_*.py`) do the same; they
build made-up activities from arrays (`trailden_engine.testing.arrays`) when a file would only slow them down.
`tests/test_load_review_cases.py` holds the cases an independent review found, one test each.
`trailden_engine.testing.synth` builds the made-up files
(FIT through Garmin's encoder, GPX and TCX as text). It places points with the engine's own Earth
radius, so `tests/test_reference_values.py` checks distance, time zones and positions against
hand-written files and outside constants instead.

GPX is read with defusedxml directly (the plan named gpxpy): GPX is simple, and one hardened XML path
for GPX and TCX is easier to keep safe than a second library.

Real-device files: `.venv/bin/python -I engine/scripts/fetch_public_samples.py` downloads 20 public FIT
files from a pinned commit of python-fitparse (MIT), each checked against its sha256, into
`tests/.public-samples/` (ignored by git). Their tests are skipped until then.
