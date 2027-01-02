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
  Steps across a pause don't count. **A pool swim with lengths takes it from them** ("lengths"): see "Pool
  swims: the lengths".
- **Our totals are never copied from the file.** The file's totals (`DeviceTotals`) are kept for
  cross-checks.
- **Errors carry no values.** Every failure leaves the engine as `EngineError`: a fixed code, the stage,
  whole-number counts and a class name. A library's message never reaches its text or its report,
  because it may quote a position or a serial number. The same goes for file paths: an unreadable file
  gives `file_unreadable` without its path, as export file names can hold the account name.
  `tests/test_privacy.py` plants marker values (also in file names) and checks that none of them leaks,
  also from `structure` and the command line.
- **Positions live in one result.** The route line (`trailden_engine.display`) is the only result that
  holds positions. It prints as counts, its errors carry none, and `to_dict()` is the one door they leave
  through: to the database and the page, never to a log. The one other holder is
  `same_route.RouteShape`, made from that line to compare it: it prints as a count of points.
- **Files are untrusted.** Size limits before and during gzip unpacking; XML through defusedxml (no DTDs,
  entities or external references); nothing is ever run from a file. Work that grows with a file's length
  is bounded (the route simplifier has a budget).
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
- `activity.timestamp` comes back as an aware UTC datetime, but `activity.local_timestamp` as a bare
  integer: seconds since 1989-12-31 00:00 on the watch's own clock (the decoder converts only `date_time`
  fields, and this one is `local_date_time`). The difference of the two is the offset the watch recorded.
- The encoder's side of the same trap: a datetime written into `local_timestamp` goes through
  `.timestamp()`, so an aware one is written as UTC (offset 0) and a naive one in the computer's own zone. Our
  made-up files write the integer (`Scenario.utc_offset_s`).
- Licence: the SDK is under Garmin's FIT Protocol License (use in your own software; no redistribution
  of the SDK itself, and nothing that would put it under a copyleft licence). Matters for an open-source
  engine at the product stage.

## Pool swims: the lengths

A pool watch counts lengths. It writes one `length` message per length swum (`active`) and per rest at the
wall (`idle`), and the pool's length into the session. In most real files that is the only place the distance
is: the `record` messages carry none (Ákos' archive, the swim check of 12 Dec: 349 of 367 pool files). Until
engine 0.1.1 the reader took the distance from the records alone, so those swims had no distance, no pace and
no best efforts. Since 0.1.2 (`trailden_engine.pool`, `tests/test_pool_lengths.py`):

- **Read**: the reader keeps every length (its type, `start_time`, `total_elapsed_time`, `total_timer_time`,
  and the stroke the watch names) and the session's `pool_length` with its unit (`ReaderOutput.lengths`, `pool_length_m`, `pool_unit`). A file
  without them reads exactly as before.
- **Which files**: an indoor swim (the file's own sport; `sports.is_indoor`: lap swimming, or a swim without
  positions) whose file has **one session**, whose session names a pool length **from 10 to 150 m** (both ends
  in: `readers.fit`, `POOL_LENGTH_MIN_M` / `POOL_LENGTH_MAX_M`; FIT can hold 0.01 to 655.35 m, and a value
  outside reads as no pool length) and that has one active length at least, and no more than 20,000 length
  messages (`MAX_POOL_LENGTHS`: files are untrusted, and no swim has 500 km of lengths; such a file reads as
  before). Then the lengths are kept with the streams (`Streams1Hz.pool`, a `PoolSwim`), because every derived
  number is worked out from the streams alone, also later. Any other file: nothing changes. So a swim with GPS
  that also names a pool, and a pool swim and an open-water swim in one file, keep the distance their records
  carry.
- **The pool length is in metres already.** The FIT profile says so (`session.pool_length`: scale 100, units
  m), and a real file agrees (a 25 yd pool is stored as 22.86, unit `statute`). The unit only says how the
  watch shows the pool. So nothing is converted; the brief's "yards are converted" is done by the watch.
- **The distance** is the active lengths times the pool's length (`Summary.distance_source` is `lengths`),
  **also when the records carry a distance**: the lengths are what the watch counted, and a wrong pool setting
  shows in the records' distance, not in the count.
- **Where a length lies on the clock.** Seen in the one real lap swim among the public samples (a Garmin
  Forerunner 735XT, 166 lengths; `tests/test_public_samples.py` holds the shape): a length's `start_time` is
  in whole seconds, its `total_elapsed_time` in milliseconds, and the next length starts where it ends, give
  or take a second (1.1 s at most there). **Its `timestamp` is not its end**: the watch writes the message 1
  to 33 seconds late, after the next length has started. So a length runs from its start for its elapsed
  time, and the lengths are laid end to end: one that starts within 2 s (`LAY_SLACK_S`, a guess with one
  file behind it) of the end of the one before starts exactly there; one that starts later starts on its own
  `start_time` (the timer was paused). A length that starts more than 2 s before the one before ended is out
  of order: that file's lengths are not laid on the clock at all, and neither are they when an active length
  lacks its start or its elapsed time. Nothing is guessed.
- **Second by second.** Each active length adds the pool's length, spread evenly over its own timer seconds
  of the 1 Hz grid; a rest adds none (0 m and 0 m/s, not "unknown"). These are the streams' `distance` and
  `speed`. The samples are not touched: `sample_count` and the times are the records' own. When the lengths
  can't be laid on the clock, the streams stay as the records gave them (the total is still the lengths').
  **A length the recording cuts short keeps its own speed**: when fewer of its seconds are on the grid than
  it took (it starts before the first record or ends after the last, or the records' timer was stopped
  inside it), those seconds get the pool's length over the length's own time (its timer time; its elapsed
  time when it has none, one of 0, or one above its elapsed time), and the seconds outside carry nothing. The
  grid then holds fewer metres than the watch counted; the count stays the watch's. A length never puts more
  than the pool's length on the grid.
- **The one cleaning the lengths get.** The lengths are the watch's count and are taken as they are, with one
  exception: a run of lengths that holds an active length **faster than the swim top speed** the engine
  already uses for its speed streams (`load.grade`, 2.5 m/s: 25 m in under 10 s; exactly 2.5 m/s counts)
  gives **no time on either clock** in the best efforts by distance. Such a "length" is a turn the watch
  counted twice, and it would make a time nobody swims. The distance (the count) stays the watch's, and the
  runs without it keep their times.
- **The speed is a real swim speed** (`PreparedActivity.speed_source` is `lengths`): the swim curves take it
  as they take a device's own speed stream, and the swim load reads it (pace over the seconds swum, the rests
  left out; no `swim_rests_unknown`, no length "in one jump").
- **Best efforts by distance**: whole lengths on two clocks, see "Best efforts by distance".
- **Moving time is swim time** (Ákos, 14 Dec: as Garmin's activity page and Strava do). A pool swim whose
  lengths are laid on the clock has as its moving time (`ActivityEfforts.moving_s`) its active lengths' own
  times added up (each its timer time; its elapsed time when it has none, one of 0, or one above its elapsed
  time): the rests at the wall are not moving time. Rounded to the second, and never above the timer's
  seconds of the records (`pool.swim_s`, `records.efforts.moving_s_of`). So its pace, the time totals, a
  workout day of the streaks (10 minutes) and `longest:moving_time` read swim time. **The load does not**: its
  methods keep their seconds (the fallback and heart rate the timer's seconds, the rests in; the swim pace the
  seconds swum), and so does the fitness. The file's own elapsed and timer time stay as they are (the "as
  recorded" numbers). A pool swim without lengths, whose lengths can't be laid on the clock, or that he
  moved to another sport keeps the timer's seconds (the rests in).

What this moves for a history of such files: a distance, a pace and charts appear for those swims; their
best efforts by distance and their swim-speed efforts appear; their distance is in the totals and in the
longest swim; their moving time leaves the rests out (so their pace is the swum one, and their time in the
totals, the streaks' days and the longest time is lower than before); with a critical swim speed set their
load is the swim pace's, not the heart rate's or the fallback's (with no threshold set it is the fallback
before and after: hours x 50, the rests in); and swim curves now exist for the threshold code (`swim.css` is
still never suggested: it stays at low confidence).

## Which day a workout belongs to

My rule (6 Dec): **a workout belongs to the local day of its start, in the time zone the watch recorded.** A
run at 23:30 in New York counts on that day, not on the next day in Budapest. A file that recorded no time zone
uses **my home time zone** at that instant (set in the web app, `Europe/Budapest` unless I change it), so a GPX
file follows summer and winter time.

- **`Activity.utc_offset_min`**: the offset from UTC the device recorded, in minutes, east positive (UTC−5 is
  `-300`). Read from the FIT `activity` message: `local_timestamp − timestamp`. All activity messages that
  carry both must agree (chained files have several); if they don't, there is none.
- **`None` is normal**, never an error: GPX and TCX never carry an offset, and many FIT files don't (3 of the
  14 public sample activities). A GPX time written with an explicit offset (`+02:00`, not `Z`) is not read as
  one: it may be the offset of the computer that wrote the file, not of the place.
- **An implausible offset counts as missing** (our choice): outside UTC−12:00 to UTC+14:00 (the range of the
  world's zones), or not a whole multiple of 15 minutes, checked in seconds (so 3599 s is not "one hour"). Every
  zone in use is a multiple of 15 minutes (India +5:30, Nepal +5:45, Chatham +12:45); a watch computes its
  local time as UTC plus that offset, so anything else is a broken or hand-made file. All 11 public samples
  that carry one are whole multiples of 15 minutes, to the second. An offset of 0 is kept: it is London in
  winter, and a watch set to UTC can't be told apart.
- **The rule itself** is `trailden_engine.days.local_day(start, utc_offset_min, home)` (and `local_start`, the
  clock time): the recorded offset when it is plausible, else the named home zone at that instant. It takes a
  `tzinfo`, so the caller looks the home zone up once. It refuses a naive start. Every later step uses it (the
  web app's `trailden_web.training.days.day_of` wraps it).
- **The week rule** is `trailden_engine.days.week_start(day)`: a week runs Monday to Sunday, and a workout
  belongs to the week of its local day, so weeks start on Monday at 00:00 in my home time zone. The threshold
  suggestions (5b) and the records, streaks and totals (5c) both use it.
- **The offset is a hint at where I was.** It is shown by `inspect` (my eyes only) and nowhere else: not in
  `structure`, the inventory or an error report (`tests/test_privacy.py` plants one), not in a log or a job's
  arguments. It is **kept** in three results that are stored, never pasted: on the activity, (since step
  5b) in the activity's curves (`ActivityCurves.to_dict()`, key `utc_offset_min`), and (since step 5c) in
  the activity's best efforts (`ActivityEfforts.to_dict()`, the same key). It is not in an estimate, a
  suggestion or its evidence, nor in a metric row or its explanation, a record entry, a streak or a total.
- **Who reads it** (step 5b): the offset goes from `Activity` to `PreparedActivity` and `ActivityCurves`
  (`utc_offset_min`; curves stored before that have no such key and read as "none"), so the threshold
  suggestions can count a workout in the week of its local day ("Thresholds change only when I say so"). The
  daily load of the fitness model takes it on each `LoadRecord` ("Fitness, fatigue and form"). Step 5c
  keeps it on each activity's `ActivityEfforts`, where the records, streaks and totals read it for the day,
  the week, the month and the year ("Best efforts, records, streaks and totals").

## Archives and the inventory

Before the importers for the Strava archive and the Garmin export are written, the real layout of both has to be
known, and the files never leave the NAS. `trailden-engine inventory` unpacks one export ZIP and says what is in it
without showing a personal value, so the report can be pasted into the chat. On the NAS it is run by
`ops/inventory.sh` (see `ops/README.md`, "Describing an export").

```
trailden-engine inventory ARCHIVE --into FOLDER [--number N]
                          [--max-members N] [--max-total-gb N] [--max-member-gb N] [--max-ratio N]
```

Instead of `ARCHIVE`, `--archive-from-stdin` reads the ZIP's path from standard input: all of it, byte for byte, with
nothing after it (no line end). `ops/inventory.sh` uses it so that the ZIP's name is on no command line, which systemd
writes to its journal (review 1-4, A10/N5).

It prints the report and saves it next to `FOLDER` as `<folder name>.inventory.txt` and `.inventory.json` (never inside
it). The report never names the ZIP or the folder: "archive #1, 812 MB, 4,213 files". Nothing it prints ever echoes
a path, a file name or a library's message: usage errors, refusals and crashes are a fixed code, whole numbers and a
class name (`tests/test_inventory_privacy.py` drives the command with markers in the archive's name and the target's
path, for good runs, refusals, bad arguments and crashes, and checks stdout and stderr).

**When a run stops after the files were unpacked** (a crash, the memory limit, SIGTERM, Ctrl-C) the unpacked folder is
kept, and the failure report says so: `unpacked_files_kept: true` and, only when the target's name is a UTC time stamp
(`ops/inventory.sh` names it so; a name somebody chose is never printed), `unpacked_folder`. A stop by SIGTERM or SIGHUP
(systemd stopping the unit) is turned into a normal exit (143 / 129), so the hidden `.partial-*` folder of an unpacking
that was still running is removed on the way out. While it is removed, a second SIGTERM, SIGINT or SIGHUP is ignored
(review 1-4, A7: two stops 0.15 s apart used to leave it, with 6,000 files in it). If this run's `.partial-*` folder is
still there at the end all the same (its removal failed), the output says `partial_folder_left: true`. After SIGKILL or
the kernel's memory killer nothing can be printed, and `ops/inventory.sh` says where the files are and how to delete
them (and removes any `.partial-*` folder at its next run).

### Unpacking (`trailden_engine.archive`)

Plain Python (`zipfile`, `gzip`); nothing from the ZIP is ever run, imported or evaluated. The target must not exist
or be empty. The ZIP is unpacked into a hidden `.partial-*` folder next to it and renamed into place at the very end
(a rename onto an empty folder replaces it in one step, so a failed rename leaves the caller's empty folder as it was),
so a refusal leaves exactly what was there before (a run killed by SIGKILL leaves a `.partial-*`; `ops/inventory.sh`
removes those). Every entry of a ZIP is checked before the first byte is written. A refusal is `ArchiveError` with a fixed code
(the report also says in words which rule it is, and which flag raises the limit, if it is one):

| Code | When |
|---|---|
| `archive_unreadable`, `archive_corrupt`, `archive_unsupported` | not a ZIP (or missing); a member fails its checksum or its data is damaged (any error of opening or reading a member: a bad offset, a broken compressed stream, a local header whose copy of the name does not match or is not UTF-8); a compression method `zipfile` can't read |
| `target_not_empty`, `write_failed`, `disk_space_low` | the target exists and is not empty (or is a link or a file); writing a file or folder failed (our side: the disk, a file size limit; reading and writing are caught apart, review 1-4, A8); free space (plus 1 GB) is less than the declared size, or the disk filled up |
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
entries go through the same checks. A `.zip` that is not a ZIP stays an ordinary file. **So does a ZIP inside the ZIP
that can't be read** (review 1-4, A6: one such file used to refuse the whole export): damaged data, cut short, no
readable directory, a compression method `zipfile` can't read, encrypted, or a size that does not match its header.
What was unpacked of it is removed, the ZIP itself is kept byte for byte, and the report counts it as
`nested_zip_unreadable`. An unsafe name, a link or a device entry, a name that is not UTF-8, a limit, or a failed write
inside it still refuses the whole archive. `.gz` members are **not**
unpacked: `open_binary()` reads them through gzip when the inventory looks into them, with the caps below.

| Limit (default) | Flag | What it bounds |
|---|---|---|
| members 250,000 | `--max-members` | paths of the ZIP and of every ZIP inside it: its entries **and the folders it only implies** (`a/b/c.txt` is three members), counted once each. Also checked from the end records, before Python parses a huge directory (see below) |
| total 64 GB | `--max-total-gb` | bytes written to disk over the whole unpacking, nested ZIPs included. Counted twice: from the headers before anything is written, and as bytes actually written |
| one member 8 GB | `--max-member-gb` | one member unpacked (also one `.gz` read through gzip) |
| ratio 200 | `--max-ratio` | unpacked bytes per compressed byte, for one member over 16 MB, and for the whole archive once it wrote 256 MB: the files, and on their own the scratch copies of nested ZIPs (see below) |
| gunzip budget 200 x the ZIP, at least 256 MB | `--max-ratio` | bytes the inventory reads out of `.gz` files, all of them together and every read counted (see below). Past it, each `.gz` is counted as `gunzip_budget_spent` and hashed as it is stored |
| nesting 3 | (fixed) | the export, and three ZIPs inside it |
| free space | (fixed) | declared size of each ZIP + 1 GB must be free before it is unpacked |

The ratio of one member is worked out from the compressed bytes **actually read from the file** (the file position), not
from the header's `compress_size`, which a hostile ZIP can lie about. Members that each stay under 16 MB are judged
together: the whole archive is judged too, as the bytes of the files written over the size of the ZIP on disk, which no
header can lie about, once 256 MB were written (`total_ratio_floor_bytes`; a test uses the real floor with a synthetic
stream, 18 x 15 MiB from a 1 MiB archive). **Below that floor nothing is judged**: a tiny ZIP may write up to 256 MB (8
members of 15 MiB of zeros make 127 MB from a ZIP of 1,086 bytes). That is the price of the floor, which keeps small real
exports clear of the rule; 256 MB is a bound, not a bomb.

**The scratch copies of ZIPs inside the ZIP are judged the same way, on their own** (review 1-4, A5): their bytes over
the size of the ZIP on disk, once they passed 256 MB. A ZIP of ZIPs of empty but padded ZIPs writes nothing but scratch
copies (each deleted again), so it used to be bounded only by the 64 GB total; it now stops at about 256 MB
(`nested_mb` in the refusal). Scratch copies and files are kept apart, so a real nested ZIP, whose scratch copy and
files both count, is not judged on twice its bytes.

**Reading `.gz` files has a budget for the whole run** (`GunzipBudget`; review 1-4, A4). A `.gz` member costs a few
hundred bytes in the ZIP and can give 16 MB before its own ratio is judged, and the inventory reads a CSV three times
(the first lines, the rows, the hash), so 6,183 such members in a ZIP of 1.5 MB kept a run busy for about 4 hours, and
the 4-hour limit then stopped it with nothing to show. Now the bytes read out of `.gz` files, all reads counted, may add up
to the ratio limit times the size of the ZIP (at least 256 MB, the same floor as for the whole-archive ratio): the
same ZIP is done in 28 s, with 6,174 files counted as `gunzip_budget_spent`. A `.fit.gz`, `.gpx.gz` or `.tcx.gz` is
gunzipped whole when it is loaded (at most its own cap), so it counts afterwards, and once the budget is spent it is not
loaded. A real export should read far less: the made-up hour-long files of the tests gzip about 3 to 1 (FIT) and 30 to 1
(GPX, TCX), and a FIT, GPX or TCX is read once (what a real export does is for the NAS to show). `--max-ratio` raises the
budget too.

**The end records.** `zipfile` believes the ZIP64 end record whenever the ZIP64 locator stands right before the plain end
record, not only when the plain one holds 0xFFFF, so the pre-check reads it the same way (and both places `zipfile` may look
in; the larger claim wins; `tests/test_archive_limits.py` compares it with `zipfile._EndRecData` on plain, commented,
ZIP64, ZIP64-with-sentinels and prepended-data files). A ZIP that claims more entries than the limit, or a central directory
bigger than `max_members x 300 bytes + 1 MiB`, is refused (`too_many_members`) before `zipfile` reads the directory. What `zipfile` does with lying headers was tried first: a
header that says the data is smaller than it is gives `archive_corrupt` (bad CRC), a header that says it is larger
gives `size_mismatch` (the stream ends early; `zipfile` itself does not notice), a compressed size that hides a bomb
inside padding is stopped by the ratio while streaming. Pieces of the test archives that make these are in
`trailden_engine.testing.archives`. So is `build_strava_export`, the made-up Strava export in the real layout of
Ákos' archive (the 104-column header of `activities.csv` with every repeated column, rows with and without a file,
FIT, GPX and TCX plain and gzipped, TCX with white space and a BOM (or line ends and tabs) before the declaration,
a damaged TCX, a GPX without points, two rows with the same file content, a type Strava doesn't have, a missing
file, an unnamed one, a route; and since part 2 rows without a file of every family Strava's types map to, with and
without a rating, and the cases of their numbers: no distance, a swim in metres with a thousands comma in the first
Distance, no moving time, no second Elapsed Time, numbers that don't read, no time at all): the importer's tests
run on it.

### Unpacking for an importer (`trailden-engine unpack`)

```
trailden-engine unpack (ARCHIVE | --archive-from-stdin) --into FOLDER [--number N]
                       [--max-members N] [--max-total-gb N] [--max-member-gb N] [--max-ratio N]
```

Only the unpacking above, with the same rules, limits, flags and stop handling as `inventory` (SIGTERM and SIGHUP end
it like Ctrl-C, so a half-made `.partial-*` folder is removed), and nothing else: it prints one JSON object of counts
(`files`, `folders`, `nested_archives`, `nested_unreadable`, `names_not_utf8`, `archive_mb`, `unpacked_mb`) or a
refusal in fixed words, exit 0 or 2. The sizes of a ResMed card are rounded up to 1, 10, 100... MB there too. `ops/import.sh` runs it in the inventory's sandbox; the importer reads the
folder afterwards, as the app user (`web/README.md`, "The Strava importer").

### White space before the declaration: the tolerant TCX reader (importer part 2)

Strava's TCX export puts spaces before the XML declaration (`<?xml ...?>`), which XML allows only at the very start
of a file, so the parser refused them as `xml_malformed`. **Confirmed on Ákos' archive** (the importer's dry run, 9
Dec: all 16 TCX files were `whitespace_before_declaration`, and all 16 read with it left out). Since part 2 **the
TCX reader reads the file from its declaration on** when only white space (spaces, tabs, line ends) and byte order
marks come before it, at most 4 KB of them: the BOM cases the diagnosis below names (a BOM after white space, a
second BOM, a BOM before white space) are taken too. One rule for the reader and the diagnosis
(`readers.xmlsafe.refused_prefix`, `from_declaration`). **Everything else stays refused as before**: anything other
than white space and BOMs before the declaration (a comment, a no-break space: `unknown_format`), more than 4 KB of
white space, a file damaged behind the prefix, and a GPX file with the prefix (no export is known to write one: the
GPX reader is not changed). The file's sha256 is still that of its bytes as they came (the loader's): leaving the
prefix out changes nothing stored. Known-answer tests: a TCX with each prefix reads exactly as it does without it,
gzipped or not (`tests/test_tcx_tolerance.py`); the public samples read as before.

**The engine version**: the rule is "bump it when a result changes", and this changes results (files that were
refused now read), so `ENGINE_VERSION` must change with the release that ships it. As with every step before, it is
not bumped here: the version is decided at release. That bump is also what makes the update's recompute read the
TCX files again that were stored as failed (it retries failed files of another engine version); until then
`recompute --all` does (`web/README.md`, "Recompute").

### Why an XML file was refused (`trailden_engine.diagnosis`)

`diagnose(loaded)` says which case a refused GPX or TCX file is, and whether it would read with the prefix taken
away (written for the importer's dry run, which confirmed the cause on the NAS; since the TCX reader is tolerant it
explains what is still refused). `XmlDamage` is never raised and never stored on a file (a refused file keeps the
reader's code, so no new `ErrorCode`):

| Code | What |
|---|---|
| `not_damaged` | it parses as it is |
| `whitespace_before_declaration` | only spaces, tabs or line ends before the declaration (perhaps after one byte order mark at the very start), and without them it parses |
| `bom_before_declaration` | a byte order mark where the parser refuses one (after white space, or a second one), and without the prefix it parses |
| `leading_junk_and_other_damage` | such a prefix, and still refused without it |
| `other_damage` | nothing before the declaration the parser refuses (or more than 4 KB of it): damaged elsewhere |

What the parser does, tried (defusedxml over expat): one BOM right before the declaration is fine; white space before
it is refused ("declaration not at start of entity"), so is a BOM after white space, a second BOM, or a BOM followed by
white space; white space before a document **without** a declaration is fine. A no-break space is not white space to
XML: the loader then doesn't even take the file for XML (`unknown_format`). `XmlDiagnosis.read_without_prefix` is the
engine's verdict on the file without its prefix (`ok`, or the reader's code such as `no_samples`).

### A FIT file's type, cheaply (`trailden_engine.readers.fit_peek`; importer part 3)

Garmin's export holds about 13,000 FIT files, 528 of them workouts (Ákos' inventory, 9 Dec); the rest are
monitoring, sleep, HRV and settings files. `peek_file_id(head)` reads a file's `file_id` from its first bytes
(`PEEK_BYTES`, 4 KiB): the header (its size, `.FIT`; no CRC), the definition messages up to the first data message
(little- or big-endian, developer fields skipped), which must be `file_id`. Of it: `type`, `manufacturer`,
`serial_number` and `time_created`, each only at its own size and as Garmin's SDK reads them (a field's "no value"
by the base type the file's definition gives: 0 for the `z` types, all bits set for the others; `time_created` in
seconds since 1989-12-31 UTC). `type_label` shows it as the inventory does (a profile name, `type 44` for a number
the profile does not name). Anything it can't tell is a fixed `PeekCode` (`not_fit`, `truncated`,
`compressed_timestamp_first`, `undefined_local_message`, `bad_definition`, `too_many_definitions`,
`first_message_not_file_id`), never a guess: the importer then decodes the file in full for its type
(`type_label_of` labels the decoder's answer the same way). A test holds it to the SDK on every made-up FIT file
(`tests/test_garmin_export_parts.py`); the importer counts, on the NAS, how often it agrees with the full decoder on
the activity files.

`readers.fit.session_facts(messages)` is what a FIT activity's own summary says (the first session's start, the
sessions' totals as `DeviceTotals` sums them, the sport and the engine's family for it, the offset the watch recorded,
how many records), from decoded messages: also for a file the engine refuses as `no_samples` (a session message and
no records: 4 of Ákos' 528). Nothing here changes what the engine reads, so the engine version stays.

**The made-up exports** (`testing.archives`): `build_garmin_export` writes Garmin's export in the real layout
(`DI_CONNECT/DI-Connect-Uploaded-Files/UploadedFiles_0-_Part<n>.zip/<email>_<n>.fit`, non-activity FIT files of
several types, a `.txt`, the health folder, two `summarizedActivities` files with the real keys and the recalled
units, and the files that are not imported), its workouts described by `garmin_workouts()` (every case the importer
counts); `build_strava_export_sharing` a Strava export that holds some of the same workouts (the same bytes, the same
file_id with other bytes, near in time, rows without a file over a Garmin workout's time). `build_garmin_archive`
stays the inventory's archive (its tests count it exactly).

### The inventory (`trailden_engine.inventory`)

Sections of the report: the archive (size, files, nested ZIPs, highest compression); **path patterns** with counts; file
types (count and size in MB); **FIT** (see below); GPX and TCX (counts, how many the engine reads, the rest by our
error code); **CSV** and **JSON** by name pattern and shape; what files with no known ending look like (fit, gzip, zip,
xml, json, text, binary); a ResMed card and its EDF files, if there are any (see below); duplicates (sha256 after gunzip, so `x.fit` and `x.fit.gz` match; only the number of groups
and extra copies); and the files that could not be looked into, by our code. One bad file is counted and the run goes
on. The text report has lines of at most 100 characters. It is cut to what can be pasted (150 patterns, 60 CSV and 60
JSON groups, 200 key paths per JSON group, each saying how many were left out); the data and the saved `.json` file
hold everything.

**Three word lists decide what a report may show of a name.** Anything in an export can be a person's value that merely
looks like a name of something: a file name, a first CSV row, a JSON key. So there is no shape rule that lets a word
through ("it looks like an identifier"): a word is shown only if it is in a fixed list of generic words, and everything
else is masked. The lists are English, ASCII and lower case. **They do not hold "no name at all"**: many everyday words
are somebody's name, a place or a brand somewhere (`Health`, `Track`, `Commute`, `Recovery`), and no list can know every
name. What they do promise: `tests/test_vocabulary.py` checks that no **strong** word (below) is one of several hundred
first names, surnames, places, brands and devices (also the reviewers': `best`, `pool`, `post`, `day`, `star`, `race`,
`mass`, `bone`, `walk`, `fat`, `new`, `old`, `split`, `list`, `ride`, `meta`, device and bike brands), that no such name is
**two words written together or three short words** of the lists (`to` + `by` is Toby, which is why `to` and `by` are in
no list), and that none of the brands, devices, places, codes and names of review 1-4 (`On`, `Time`, `Total`, `Pulse`,
`Index`, `Descent`, `Media`, `Sunrise`, `HR`, `ID`, `KG`, `PK`, `Speed`, `Body`, `Daily`, `Doc`, `Sum`, `Deco`...) is
shown on its own, as a file name, a cell or a key. What can still show is listed below ("What still passes"). Each list
contains the one before it:

| List | Words | Used for |
|---|---|---|
| path words (`masking.VOCABULARY`) | 281 | file and folder names |
| column words (`vocabulary.COLUMN_STRONG` + `COLUMN_WEAK`) | 384 + 54 | CSV header cells |
| key words (`KEY_STRONG` + `KEY_WEAK`) | 438 + 62 | JSON keys |

A **weak** word is generic, but on its own it is also somebody's name, a place, a country or state code, a brand or a
device: `max`, `min`, `pace`, `power`, `watts`, `cadence`, `low`, `high`, `pool`, `long`, `wind`, `cloud`, `best`, `day`,
`sessions`, `fat`, `mass`, `rem`; since review 1-4 also `time`, `total`, `pulse`, `surface`, `ozone`, `carbon` (brands),
`index`, `descent`, `swim`, `sensor` (Garmin devices), `media`, `sunrise`, `sunset`, `battery` (places), `speed`, `body`,
`daily`, `start`, `doc` (names), and **every word of two letters** (`hr`, `id`, `kg`, `km`, `uv`, `of`: a code or
initials); for JSON keys also `key`, `parent`, `rule`, `list`, `sum`, `deco`, `pk`, `sub`. **The rule: a weak word is
shown only inside a longer name, with a strong word right beside it in the same cell or key** (`Elapsed Time`,
`avgSpeed`, `heart_rate_id`, `Max Heart Rate`, `Pool Length`), or as one of 21 fixed pairs of real column names (`Max
Watts`, `Fat mass`, `Max Speed`, `Wind Speed`, `Start Time`, `UV Index`, `Max HR`, `Total Descent`, `Body Battery`; never a
pair that names a device, such as `Speed Sensor`). Alone, or next to weak words only (`Time`, `On Cloud`, `Speed Sensor`,
`Best Pool`), it is masked: **so a real column or key that is one weak word is masked too** (Strava's `Media`, Garmin's
`Time`, Withings' `Pulse`, a JSON key `id`). Such a key is still made of list words: alone it does not make the JSON
one-type rule below take an object for a map, but it counts as "not shown" for the half rule, as it always did; and a
CSV first row needs 60 % of cells that would be shown, so lone weak words do not help it become a header. `in` and
`on` are in no list at all: they spell names with the word beside them (`Part_On`, `All-In`, `SumIn`) and no column
name needs them. The path list has no weak words: a weak word is
not a path word, so Strava's `media/` folder shows as `<word>/`. Everything is compared **in ASCII only**: a piece with
any other character is never a word (the Kelvin sign lower-cases to a plain `k`, and must not turn into the word it
spells), and a cell or key with a digit, `@` or any non-ASCII character is masked whole. **The words are English.** A
column or key in another language shows as `<cell ...>` or `<key>`; column and key names are not personal, so Ákos can
tell Claude what they are, and the lists can be extended (a weak word that should be strong, too).

**Name patterns.** Every part of a path is read left to right and replaced piece by piece: an e-mail address is
`<email>`, a UUID `<uuid>`, a run of 8 or more hex characters that is not only digits `<hex>`, a run of digits `<n>`,
and a run of letters stays only if it is made of words from the path list (`activities`, `uploaded`, `files`,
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
first row is **confirmed as a header**, by structure (`csvscan.judge_header`). All four must hold:

1. there are at least two data rows below it (blank lines do not count);
2. the first data row has as many cells as the first row, and so do at least 80 % of the data rows (of the first 200);
3. of the filled cells of the first row (of its first 400 cells), at least 60 % are generic, so that they would be
   shown (a weak word alone, such as `Time`, does not count), and at least one is;
4. the data below looks like data, column by column: among the columns (of the first 400) that hold anything in those
   data rows, at least one, and at least half, have digits in at least 60 % of their filled cells (also fractions,
   circled digits and digits of other scripts). A first row of words over columns of words fails this; so does a list
   of names with a number in only one column.

Second, **each cell** of a confirmed header is shown only if it is generic itself: every word in it is a column word, every
weak word has a strong one beside it or is in a fixed pair, and it is ASCII, has no digit, starts with a letter and is at
most 48 characters long. Every other cell, and every cell of a row that is not confirmed, is `<cell 4-8 chars>`: a
length *range* (1-3, 4-8, 9-16, 17-32, 33+), never the exact length; an empty cell is `<empty>`. The first 200 cells of
the first row are listed. Repeated column names are shown as repeated (Strava's `activities.csv` repeats `Elapsed Time`
and `Distance`). A masked first row says which rules it did not meet, in fixed words: `too_few_rows`,
`row_widths_differ`, `few_generic_words` (with "3 of 91 cells": the cells that would not be shown) and
`data_not_numeric`. **Changed from the first version:** the row-wide veto "every cell is name-shaped" and the
`--lenient-headers` flag are gone. They protected nothing once each cell is checked against the list, and they hid a
whole real header for one odd cell (a digit, a long cell). A first row made of list words over numbers is taken for a
header even when it is data: see "What still passes" (`test_known_gap_...`). A line over 1 MiB makes the file
unreadable (`csv_unreadable`), and so does **one row over 4 MiB**: cells in quotes can hold line breaks, so one row
can run over many short lines, and `csv.reader` holds a row whole until it ends (review 1-4, N1: a 300 MB file that was
one row took 503 MB; now it stops at 4 MiB, 36 MB in all). 4 MiB is four of the longest lines read; a real row, notes
and all, is some KB. Of each sampled row only the first 400 cells are kept (its real width is still counted).

**JSON.** Key paths (`$.items[].distance`) with the types found (`string`, `number`, `boolean`, `null`, `object`,
`array`) and counts, arrays as the range of their lengths, and for a group of files how many of them have each path. A key
is shown only if every word in it (split on `_` and case changes) is a key word and it has no digit and is at most 40
characters long; every other key is `<key>` (`hr_219`, `Anna2`, `_15_07_31`, `vO2Max`, names, dates, e-mail addresses:
**keys with a digit are masked, also real ones such as `vO2MaxValue`**). An object can be **a map keyed by data** (gear,
places or days keyed by name), and then ALL its keys are `<key>`, the generic ones too. It is taken for one when
either **it has a key that is not made of list words** (a word in no list, a digit, another alphabet; a weak word alone
such as `id` is a list word) **and all its values that are not null have one type** (all numbers, all objects...:
`{"Carbon": .., "Zyphox": ..}`, `{"HR": 3, "HU": 9}`; new in review 1-4), or **more than half of its keys would not be
shown** (lone weak words too), whatever the values are (a missing entry, an optional field, mixed types; the rule from
before). **The objects of one list are judged together**, as one object, and each one alone as well; an object is
masked when either says so. So a list of one-key objects (`[{"Carbon": ..}, {"Zyphox": ..}]`) is a map like any other.
A record keeps its field names: an unknown key among values of several types (`{"distance": 1, "name": "x", "Zorbald":
[1]}`) masks only itself, **but a record whose values are all numbers (nulls aside) and that has one such key looks like
a map, and none of its keys is shown**; in a list of such records, one such key masks the keys of all of them (the price
of the rule; a record with strings or objects among its values keeps them). To judge a list, its objects are looked at
before it is walked, each key once; that look has the same budget as the walk (2,000,000 keys per file), and past it
the keys are masked and the file is marked as read only in part. **Nothing that was masked before review 1-4 is shown
now**: a differential run over 60,000 cells, keys and file names, 6,000 tables and 6,000 JSON documents against main's
code found none. Files of one name pattern are one group when their key paths overlap by 80 % or more: files
with exactly the same paths are found by a hash of the paths, the rest are compared with the (at most 16) groups of the
same name pattern, and past 16 a file joins the closest one and the group says so; at most 1,000 JSON groups and 2,000 CSV
groups are listed, the files beyond are counted. Depth is capped at 12, paths at 400 per file, **values at 2,000,000 per
file** (the walk stops there and the report says so), size at 48 MiB (a larger file is counted as `json_too_large`, not
read). What can still show is in "What still passes". Values are never read into the report.

**FIT.** Every FIT file (plain or `.gz`) is decoded once; its `file_id.type` is the class (`activity`, `monitoring_b`,
`settings`, ...). A type Garmin's profile does not name is shown as its number (`type 49`): that number is the thing to
learn about a new kind of file. For each type: the message types with the number of files and messages, and the field
names with how many messages carry each (names come from Garmin's profile, or are numbers; developer fields are only
counted). Activity files are also run through the engine's real reader: how many it reads, the rest by our error code.
Never times, serials, positions or values. **A file over 32 MiB (decompressed), or with more than 500,000 messages (the
decode is stopped at the 500,001st), is not decoded: it is counted as `too_large`** next to the error codes. A GPX or TCX
over 64 MiB (decompressed) is counted the same way. **The caps go by the content, not the name:** a file named `.gpx`
or `.tcx` whose content is FIT is counted as `unknown_format` under GPX or TCX and never decoded (that path has no
message cap, and a FIT of tiny messages takes about 120 MB of memory per MiB; review 1-4, A3).

**FIT field names are never chosen by a value.** Garmin's profile has "sub-fields": the SDK's decoder gives a field a
second name when another field holds a certain value, so the name tells that value. `product` becomes `garmin_product` or
`favero_product` by the manufacturer, `total_cycles` becomes `total_strides`, `total_strokes` or `total_pushes` by the
sport, `cycles` becomes `steps` or `strokes` by the activity type, `device_type` becomes `antplus_device_type` by the
source, `event.data` becomes `radar_threat_alert`, `gear_change_data` or `hr_high_alert` by the event, and some of them
expand into more fields (`radar_threat_count`, `rear_gear_num`). So the inventory (and `trailden-engine structure`)
decode with sub-fields off (`decode_fit(..., expand_sub_fields=False)`): the field is counted under its own name
(`product`, `total_cycles`, `data`). The workout reader still decodes with them on, and is not changed. The inventory
hands the same messages to the reader to count what it can read; the reader takes one thing from a sub-field, the
device's product text (`garmin_product`), which the count does not use, and
`tests/test_inventory_fit_fields.py` checks that every read gives the same result both ways (made-up files and the
public samples). How many sessions were on foot, on the bike or in the water is therefore not in the report; showing it
would be a decision of its own.

**A ResMed card** (session 2.9: the AirSense's SD card as one ZIP). `inventory/cardscan.py` describes it, `readers/edf.py`
reads its files, `inventory/edfwords.py` holds the words that may show. Two sections are added to the report, only when
there is something to say: "ResMed card" when a folder holds a `DATALOG` folder or a `STR.edf` (at any depth, so a
folder above the card is fine), and "EDF files" when there is any `.edf`. An export of Strava or Garmin reads as before.

- *The card:* how many folders in `DATALOG` are named by a date and roughly how far apart the first and last are ("up to a
  month"); which kinds of file (`BRP`, `PLD`, `SA2`, `SAD`, `EVE`, `CSL`, `AEV`) those folders hold, per combination;
  whether names are `<8 digits>_<6 digits>_<kind>` and carry the folder's date or the next day's; what lies beside
  `DATALOG` (`STR`, `Identification`, `JOURNAL`, `SETTINGS/`). Anything else is counted as "other" or "another kind".
- *Each kind of EDF file:* how many are read, and the rest by our code; whether a `.crc` lies beside them; the layouts (record
  length, and each signal's label, unit and rate); whether the data is as long as the header says; whether the header's
  start is the name's; which event texts of our list occur, and whether they have a length.

**What it leaves out, and why.** This is therapy data, so a number is shown only when it can't say anything about a night:

- Never read into the report: the patient and recording fields, dates and times, samples, the summary's values.
- The number of records in a file times its record length is how long the machine ran: shown as a range (`100-999`). A
  record length, a rate or a number of samples is shown only when it is one of a few usual ones (60 s, 1 day, 25 Hz), else
  "an unusual length": in an odd file it could be the length of a night.
- For the same reason **every size in the report of a card is rounded up** to 1, 10, 100... MB: the exact size, the number
  of nights and the rates would give the hours of use a night.
- How many events there were is not said (it is close to the events per hour), only which texts occur. A text that is not
  on our list is counted among the "different other texts" (a range).
- Where a number would say something about some nights, the report says "all", "some" or "none".
- The header's ranges are not shown, only whether they can be used and whether they are the same in every file: a program
  may write the lowest and highest measured value there.
- What the counts still tell, because the layout needs them: the number of nights on the card, of files per kind (more
  flow files than nights: the mask was off in between), and whether an oximeter was attached on all, some or no nights.

**Labels.** A label is free text in the file, so it is never shown because it "looks like one". It is split at punctuation
and case changes, and only pieces on a fixed list are shown (`MaskPress.95`, `S.AS.MinPress`); any other piece is
`<word>`, a number `<n>`, apart from the percentiles and sample times on the list (`5`, `50`, `70`, `95`, `40ms`, `2s`...).
At least one piece must be a word of a breathing machine (`press`, `leak`, `epap`: `LABEL_STRONG`); the short and everyday
ones (`s`, `as`, `max`, `on`: `LABEL_WEAK`) don't count, so a label `Max` or `Max.95` shows as `<label 1-3 chars>`. About
25 whole labels of the daily summary (`Date`, `AHI`) are listed as they are. **Why nothing personal can pass:** whatever
is shown is a word of ours, and a test holds the lists against the several hundred names of `test_vocabulary.py`, also for
two words written together. What still can: a value spelled only with such words (`Press Max`). A label we don't know is
not personal in itself: its place, unit and rate are shown, so it can be asked for. Units and event texts are whole
texts from a list, else `<unit 1-3 chars>` and a count.

**The EDF reader** (`readers/edf.py`) will be the importer's. `read_edf(path)` checks the header and counts the whole records from
the file's real size; `samples(n)` and `blocks((n, m))` give the stored numbers in blocks, `notes()` the notes of EDF+. Its
failures are `EdfError` with a fixed code (`empty_file`, `file_unreadable`, `too_large`, `edf_not_edf`,
`edf_header_cut_off`, `edf_header_invalid`, `edf_too_many_signals`, `edf_data_cut_off`). They are apart from
`EngineError`'s codes, which are workout files' (the web app's database knows that list). The header is not believed:
its counts and sizes allocate nothing and loop over nothing. A file cut off in its data is read up to its last whole
record, and `length` says so. Caps: 64 MiB a file, 512 signals, 4 MiB and 200,000 notes; notes and oximeter are each read
in one pass, however many such signals a header claims. None of its objects shows its content in its `repr`. It does not
check the `.crc` files: which checksum they hold is not known yet. `testing/cards.py` writes made-up EDF files and
cards in the layout his card has (session 2.9's report), one file for each way an EDF file can be wrong (`ODD_FILES`), and
a year of nights (`plan_nights`).

**The nights of a card** (`readers/resmed.py`). `read_card(folder, home)` gives a night for each folder in `DATALOG`, and
counts by a fixed code whatever it leaves out. It opens `BRP`, `PLD`, `SA2` and `EVE` files and `STR.edf`, and nothing else on
the card: not the settings, not the serial number. Of `STR.edf` it looks at eleven signals by name.

- *Which day:* the day he woke up. The machine's day goes from noon to noon and its folder has the evening's date, so a night
  belongs to **the folder's date plus one**, whatever is in it: a start after midnight, two uses with a long gap, a nap.
  A nap before noon of the next day is in the evening's folder too, so it counts to that night. A lone nap in the
  afternoon, with no night after it, counts to the next morning.
- *How long the mask was on:* the whole records of a recording, from the file's real size, times the length of a
  record. That length is checked against the signals' names (`Flow.40ms`), so a header can't make a night longer. The flow
  file (`BRP`) says it; when it is odd or cut off, the pressure file or the oximeter's beside it does. All cut off: the
  longest counts, and the night is not *whole*.
- *Events:* the notes of the `EVE` files, the kinds on our list. Events per hour are apneas and hypopneas; arousals are
  not in it. A text we don't know, a length over an hour or a cut-off file: the night is not whole.
- *Files that don't fit together:* a use without an event file that starts within five minutes of it, or an event more than two
  minutes from every use: a file is missing, and the night is not whole. What can't be noticed is a missing recording
  without an event; the machine's own minutes show it.
- *Times:* the clock of the machine is read as the home zone's clock. Lengths come from the records, never from two
  clock times, so a clock change adds and takes nothing. In the autumn hour that comes twice a start is the first one,
  unless the recording before it was still going on then. In the spring hour that doesn't exist, the clock wasn't
  changed yet.
- *The machine's numbers* for the day: `Duration`, `AHI` and its parts, `Leak.50` and `Leak.95` (in litres a minute). A number
  that isn't possible, or in a unit we don't know, is left out.

What we took from other programs' descriptions and can't know yet is not trusted: `readers/resmed_checks.py` compares, night
by night, what we worked out with what the machine says of itself, and gives only how many nights fit. It also finds out
whether an event's time is its start or its end: two events can't overlap, so it counts which reading makes them. **It is its
end** (his card, 31 Dec 2026). It is kept as the machine wrote it; `resmed.event_start_s` takes the length off, and nothing
else does.
Bounds: 5,000 nights, 1,000 files and 5,000 events a night, 26 hours a recording. `CardNight` and its parts don't show their
content in their `repr`.

**What still passes** (said plainly; review 1-4, A2). The lists cannot know every name, so a value spelled only with list
words can still be shown:

- **A CSV first row made of list words over numbers** is taken for a header and its generic cells are shown, even when
  it is data: a pivot table `Month,Commute,Dirt Bike` over numbers shows `Month | Commute | Dirt Bike`; a table with no
  header whose first row is `Long Run,,,,` shows `Long Run`. The weak words close a part of this: `Carbon`, `Time` or
  `Speed` alone now show as `<cell ...>`, so the reviewer's pivot `Month,Carbon,Commute,Dirt Bike,Zyphox` now shows
  `Month | <cell 4-8 chars> | Commute | Dirt Bike | <cell 4-8 chars>`.
- **A file or folder name made of path words** is shown as it is: `routes/Recovery_Run.gpx`, a folder `Run Club`. Closed
  by the list changes: `On Running` is `<word> Running`, `Time.txt` is `<word>.txt`,
  `SwimBikeRun_0_summarizedActivities.json` is `<word>BikeRun_<n>_summarizedActivities.json`, `Part_On` is
  `Part_<word>`.
- **A sentence made of list words** passes as a cell, a key and a file name: `Upload All Private User Data`.
- **A brand, gear or free text made of a weak word next to a strong one, or of strong words only**: `Time Sport`,
  `Time Bike`, `Carbon Bike`, `Dirt Bike`, `Track Bike`, `Commute`, `Long Run`, `Recovery Run`, `Weight Loss`,
  `Private Note`, `Heart Rate Sensor` (pinned in `tests/test_vocabulary.py`, `STILL_SHOWN`, so this list stays true).
- **A JSON key made only of list words that is a value anyway** (`Commute`), in an object or list whose other keys are
  list words too, or alone in an object that is not in a list (`{"shoes": {"Commute": ..}}`).

Strava's and Garmin's own files have real headers and fixed keys, so the likelier place for such a value is a file name
(the account name is in Garmin's file names). Read the report before pasting it.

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
| a ResMed card of 2,000 nights, 20,000 small files | 33 MB | 2.7 s |
| the nights of a ResMed card, a year (340 nights, full-size files) | under 30 MB | under 1 s |
| the worst EDF files of up to 62 MB (one sample a record; 512 oximeter signals; notes without end) | 90 MB | 0.6 s |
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

Turns an activity into **points on one scale for all sports**, and works out, from the activities themselves,
what the thresholds the points need might be. **A threshold changes only when I say so:** what the activities
say is shown as a suggestion, with the activities behind it, and counts once I accept it (or type a value in).
Pure Python and numpy, no database. Code: `trailden_engine/load/`.

Every rule below says where it comes from:

- **named in the plan**: the plan in the vault asks for it;
- **recalled, not checked**: a paper or book known from memory. There was no network when this was written, so
  none of these was looked up. Check them before anything is said in public;
- **our choice**: we picked it, and it is a number to tune once real data is in;
- **guess**: a number with no source at all. Listed again at the end.

```python
prepared = prepare_activity(activity)                  # cleaned heart rate, speed, grade-adjusted speed
curves = curves_of(prepared)                           # mean-maximal curves: also the threshold inputs
history = build_history(entries)                       # the thresholds I set, each with a valid_from
load = compute_load(prepared, thresholds_at(history, prepared.start), settings, policy, rpe=...)
# or, in one call: load_for_activity(activity, history, settings, policy, rpe=...)
# a workout without a recording (entered by hand): its rating, else its time alone
load = load_from_duration(start, family, seconds, settings, policy, rpe=...)

open_now = suggest(all_curves, history, as_of, home=home, resting=readings)   # what the activities say now
steps = suggest_history(all_curves, history, home=home, resting=readings)     # at an import: the steps of the past
history = accept(history, *chosen)                          # only now does a load change
```

`readings` are the resting heart rates my watch wrote into my files (`WatchReading`, "The resting heart rate"
below); without them that one value gets no suggestion. `home` is my home time zone (a named zone, e.g. `ZoneInfo("Europe/Budapest")`): the weeks of the suggestions
are mine. It has no default.

### The scale (named in the plan)

**One hour at your threshold = 100 points.** Points = hours x IF^2 x 100 (swimming: IF^3, the usual
convention: drag grows faster in water). Hours count only **training seconds**: a stopped timer is not
training, and neither is a stretch that was cut out because it was too fast for the sport, or climbed like a
lift (see "Sanity limits"). The first table says how each method finds its intensity; `ActivityLoad` holds the result of *every*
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
  other lengths (**a guess** about that length). (Since engine 0.1.2 that file, and every pool swim with
  lengths, is read from its lengths instead: no jump is left. See "Pool swims: the lengths".) In open water
  such a jump is a GPS fault and adds nothing. If growing distance leaves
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
- **A workout without a recording** (entered by hand, importer part 2: Ákos' rule of 8 Dec):
  `load_from_duration(start, family, seconds, settings, policy, rpe=...)`. It has no samples, so it can take only
  the two methods that need none: **the rating** when there is one, by the strength method (session-RPE x minutes,
  calibrated the same way: an hour at `rpe_at_threshold` is 100 points, low confidence and `rpe_calibration_guess`
  while that is a guess), else **the time alone**, the fallback (hours x the family's `fallback_points_per_hour`,
  the same guesses as any fallback: no second table). `seconds` are its training seconds (the caller's rule; the
  web app takes the moving time, else the elapsed time). Its `methods` list the rating first, then the family's
  cascade, every method that reads samples not possible with `no_recording`. No threshold is read
  (`thresholds_valid_from` None) and no cleaning ran. **How it sits with "one method per sport"**: it doesn't
  follow it and can't. Under the default cascade a sport already mixes methods (grade-adjusted pace once a critical
  speed is set, heart rate before it, the fallback without either), and these workouts add the rating or the
  fallback to that mix, each load naming its method; under a `fixed` policy the picked one says
  `not_the_sport_method` (unless the fixed method is the one it took). Known answers in
  `tests/test_load_from_duration.py`.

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
| ski | 40 m/s (144 km/h) | | an altitude step, running | 3 m/s up or down |
| | | | climbing on foot (run, walk, hike) | 0.8 m of height a second, for 30 s |

- **A sustained stretch over the limit** (30 seconds or more in a row: a watch left running in a car) is **cut
  out**: those seconds stop being training time. They are in no method's duration (pace, heart rate, fallback),
  not in the 80 % rule and not in the curves, where they count like a pause. The count is
  `implausible_speed_cut`; every method of that activity says `implausible_speed`; its pace method drops to low
  confidence; and **its pace is not used for any threshold** (`pace_excluded: "implausible_speed"`), because
  the slow parts of a drive are still in it. A 50-minute run with a **clean** 10-minute drive after it (all of
  it over the limit) scores exactly what the run alone scores. A real drive with slow parts under the limit
  still adds them: the review measured 101.3 points instead of 74.1. A ride is never cut by a car under
  100 km/h.
- **Indoors nothing is cut.** An indoor activity has no GPS, so a speed stream that reads faster than the
  sport (a wrong wheel size, rollers, a foot pod) says nothing about where I was: the time stays training
  time. The speed stream is not used at all (`implausible_speed_indoor` counts the seconds), so only the pace
  method is lost: it is not possible, with the reason `implausible_speed`. An indoor ride at 200 W whose speed
  reads 105 km/h scores its 64 power points (it scored 0).
- **A lift is not running** (the limit is a guess). On a run, walk or hike outdoors, a stretch that gains
  height faster than **0.8 m a second for 30 seconds or more** is a chairlift or a gondola: it is cut out
  like a car drive (`implausible_climb_cut`; every method says `implausible_climb`; the pace method drops to
  low; `pace_excluded: "implausible_climb"`, so its pace never reaches a threshold). The best
  vertical-kilometre runners climb about 0.6 m/s; a detachable chairlift about 1.4 m/s. The climb of a second
  is read off the altitude smoothed over 15 seconds, along training time. So **one step in the altitude** (a
  barometer re-calibrated, a walk up to the trail during a pause) reads as 15 fast seconds at most and is
  never a lift, whatever its size; and the 7 seconds either side of a lift, which the smoothing blurs, go
  with it. **Going down is not limited**: fast downhill running is untouched. A trail run with an 8-minute
  chairlift scores 48.5 points, the run without it 48.7 (it scored 676).
- **Grade-adjusted speed is never above the run's top speed** (9 m/s): a backstop for a lift too slow to be
  caught (`grade_speed_capped` counts the seconds). In the review's 40 honest hilly runs it touched 1 to 4
  seconds of four of them (a sprint up a rise), and moved their points by under 0.1 %.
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
- **A paused second** (timer stopped), and a second that was cut out for its speed or its climb, counts as
  **0** for power and speed (you were not moving), and **voids** the window for heart rate.
- **A hole** (an active second with no value, a sensor dropout longer than the 30 s the resampler fills) voids
  the window for every channel.
- **A short hole made by cleaning does not** (our choice): up to **5 seconds** in a row with a value on both
  sides (one wild power sample, a heart-rate dropout that read 0) are filled in a straight line between their
  neighbours before the curve is made. A longer hole, or one at the edge of a pause, still voids. Only the
  curves are filled; the load leaves a missing second out, as before.
- A window needs all D seconds, so a short activity has no point at a long duration. Ties go to the earliest
  window.
- **Left out of the pace markers: treadmill and other indoor runs** (`pace_excluded: "indoor"`), and any
  activity with a stretch cut out for its speed (`"implausible_speed"`) or its climb (`"implausible_climb"`).
  Pool swims are *not* left out of swim speed: they are the only swims there are.
- `standout` (our choice): how far the best effort stood out from the rest of its activity: the best average
  over the **median** of the training seconds outside that window (power: the best 20 minutes; grade-adjusted
  speed: the largest of the 3, 5, 10 and 20 minute ones; the rest must be at least 5 minutes). The median, so
  that stops and coasting don't make an easy day look like one with an effort in it. Used below.

### Thresholds

The values, and the rule by which the activities of one window are turned into an **estimate** of each
(`estimate_thresholds`). An estimate is not a threshold: see "Thresholds change only when I say so" below.

| Value | Rule | Source | `basis` code |
|---|---|---|---|
| `ride.ftp` | 95 % of the best 20-minute power | Allen & Coggan, recalled, not checked | `best_20min_power_x095` |
| `run.critical_speed` | 2-parameter model, distance = CS x time + D', least squares on the best grade-adjusted speeds at 3, 5, 10 and 20 minutes. Valid when there are 3 durations, CS > 0, 20 <= D' <= 600 m, no best speed is more than 3 % off the model, and CS is under the 20-minute speed | the model: named in the plan (Monod & Scherrer, Moritani, recalled, not checked); the validity limits are **our choice** | `critical_speed_2param_3to20min` |
| `run.critical_speed`, fit refused | 95 % of the best 20-minute grade-adjusted speed | **our choice**, by analogy with FTP | `best_20min_speed_x095` |
| `swim.css` | the same 2-parameter fit on the swim speed stream (only a **real** speed stream: the device's own, or a pool swim's counted lengths; a speed made from a distance the file wrote gives no swim curve; the swim *load* may still use it); **never above low confidence** (a swim window holds the rests at the wall), so it is **never suggested**. CSS is typed in | named in the plan (CSS: Wakayoshi, recalled, not checked) | `css_2param_speed_stream` |
| `ride.max_hr`, `run.max_hr` | the **second highest** 5-second mean heart rate (cleaned, lock-free) of the last 365 days, over activities of that group (the highest when there are fewer than three). One wild peak can't set the maximum, and neither can one true maximum. **The same workout imported twice counts twice: duplicates must be removed upstream** (the import step's job) | **our choice**, "robust observed maximum" is named in the plan | `robust_max_5s_hr` |
| `ride.threshold_hr`, `run.threshold_hr` | 95 % of the best 20-minute heart rate (cleaned, lock-free) of the last 90 days | Friel's LTHR test is the mean heart rate of the last 20 minutes of a 30-minute effort, as recalled; the 0.95 on a 20-minute best is a **guess**, by analogy with FTP | `best_20min_hr_x095` |
| `swim.*_hr`, `other.*_hr` (hiking, skiing, rowing, ...) | cannot be found from their own activities, and are never estimated. **When a set is looked up**, they take the run values **in force**, or the ride values if there is no run one, one level less sure; max heart rate takes the higher of run and ride. A value typed in for the group itself wins; a copy that does not fit it (the threshold must be under the max) is left out | **our choice**; the note `copied_from_run` / `copied_from_ride` says so | the source's |
| `athlete.resting_hr` | **one value for the athlete**, not one per group: typed in, or a suggestion made from what my watch wrote (below, "The resting heart rate"). Until then an assumed 60 bpm, `assumed_default`, low confidence | the 60 is a **guess** | `manual` / `assumed_default` |

Heart-rate thresholds are kept per group (`run`, `ride`, `swim`, `other`): running and cycling heart rates differ.

**The value of an estimate depends on the activities in its window and on nothing else** (our choice, and the
rule the rest stands on). The window is the 90 days before an instant (365 for max heart rate); only
activities that started *before* that instant count. Not earlier estimates, not the thresholds in force, not
what was accepted or dismissed. What I have set is used for one thing: to say **how sure** an estimate is.
(`estimate_thresholds` cuts its window by the start instants, as said here. The weekly suggestions count
whole local days: see "Made on my own Mondays" below.)

**Evidence of a hard effort** (our choice; the numbers are guesses). An estimate is only as good as the effort
behind it: easy rides say nothing about a threshold. An activity counts as a hard effort when:

- **it has a usable heart rate and I have set a max heart rate to hold it against: the heart rate decides.**
  Hard = the best 20-minute heart rate (of an activity with no 20-minute value, its best 10, 5 or 3 minutes;
  that includes a long activity whose every 20-minute window holds a pause, e.g. with auto-pause: the
  estimate then says `short_hr_window`) is at or over **85 % of that max**. Only a max that I typed in or
  accepted counts. The max the same window would estimate is **not** used: an estimate judged against an
  estimate is how two strap spikes once blocked a sport, and how easy rides once looked hard against their
  own peak. So **until a max heart rate is set, no heart rate says "hard"**, and a threshold heart rate can't
  be suggested at all;
- **without that verdict, the shape decides:** the best effort stood out from the rest of its activity
  (`standout`): power by at least **30 %**, grade-adjusted speed by at least **10 %**. A hard 20 minutes inside
  an easy ride stands out; a steady easy ride does not; nor does a steady hard hour (see "Known limits");
- **either way, an estimate within 5 % of the value I set (or above it) is a hard effort:** it is as good as
  anything that value stands for. So every rise over a value in force has a hard effort behind it.

**Confidence** (our choice): *low* when no hard effort is within 5 % of the estimate (`no_hard_effort`);
*medium* with one; *high* with two, and at least three activities with a value. Critical speed that hangs on a
**single run** (nothing is left without it) is *low*; it is *high* only when the hard runs still give the
estimate (within 5 %) without their most supportive one, with three 20-minute runs. Max heart rate is *low*
until it is **established** (at least three activities, and the *median* best 20-minute heart rate of the
year's activities is at most 85 % of it: in a window of easy rides only, every ride comes close to that
window's own peak, `not_established`), then medium, and high when the top three peaks agree within 5 bpm.
**Low is never suggested.**

**Warnings** (`Estimate.warnings`, fixed codes): what the estimator doubts but can't rule out. A doubt is
shown, not hidden, so that I can judge.

| Code | It says |
|---|---|
| `single_activity` | the value rests on one activity: no second one is within 5 % of it (critical speed: without one of its runs the estimate is more than 5 % lower) |
| `possible_hr_spike` | max heart rate: the two highest peaks stand more than 5 bpm above every other activity (two strap spikes look like this; so do two races) |
| `short_hr_window` | an effort counts as hard on under 20 minutes of heart rate: the activity is short, or no 20 minutes are free of a pause (auto-pause) |
| `cadence_lock_nearby` | run heart rates: a run in the window had its heart rate locked to the step rate. It gives no number itself, but the same watch recorded the others |
| `gpx_altitude` | critical speed: a run it rests on took its grade from GPS height, so its pace reads 1 to 4 % fast |
| `accept_with_max_hr` | (suggestions only) this threshold heart rate fits only under the max suggested with it: accept the two together |
| `no_hard_effort`, `not_established`, `swim_rests_in_windows` | why an estimate is low, and so not suggested |

**Evidence** (`Estimate.evidence`): the activities the value rests on (at most 5: for FTP and threshold heart
rate those within 5 % of the best; for max heart rate the three highest peaks; for critical speed the runs
that hold a best speed). Each has its **start instant**, its sport family, whether it counts as hard, and the
numbers that count (`best_20min_power_w`, `best_20min_hr_bpm`, `peak_5s_hr_bpm`, `best_3min_speed_mps` ...
`best_20min_speed_mps`, `standout_ratio`; with `short_hr_window` also `best_hr_bpm` and `best_hr_window_s`).
Nothing else of the file: no hash, no serial number, no position.

### Thresholds change only when I say so

> **Status (5 Dec 2026).** Two independent reviews showed that thresholds which estimate and apply
> themselves go wrong on ordinary data: auto-pause made easy rides "hard" (FTP -34 %); short heart-rate ramps
> gave a high-confidence FTP; one long hot ride moved FTP down 32 %; two strap spikes before the first max
> heart rate blocked a sport for ever; a "+5 %, once" lift compounded. **Decided (5 Dec): an estimated
> threshold changes my numbers only once I accept it.** That is what is built here. The engine's estimates
> are **suggestions**; the history holds only what I typed in or accepted. What that means for the review's
> seven cases is in the table at the end of this section. Scripts and reports: `/home/tft/trailden-work/5a/`
> (dev box).

**The history** (`thresholds.py`) is a list of entries, `ThresholdEntry(key, value, valid_from, basis, ...)`:

- basis `manual`: a value I **typed in**, high confidence;
- basis `accepted_suggestion`: a suggestion I **accepted**. The entry keeps the suggestion's confidence and
  a reference to it (`SuggestionRef`: key, the Monday it was made, its value), and whether it was dated back.

`build_history(entries)` makes the history. There is no way to put an estimate into it. `thresholds_at(history,
when)` gives the set in force, with the swim and "other" heart rates and the resting heart rate added.
**`when` is the activity's start instant: an aware datetime**; a bare date or a naive time is refused
(`invalid_input`). Before the first entry the set holds only the assumed resting heart rate. **A value with no
entry is missing**: the load then says `missing_threshold` and falls back.

**Threshold heart rate stays under max heart rate, on every day** (our choice). Entries that break this are
refused (`invalid_input`), whether typed in or accepted: nothing is silently left out any more. So a lower
max and a lower threshold are typed in together, and when two entries start on different days, the days in
between must fit too. Two entries for the same value and instant are refused as well.

**Suggestions** (`suggestions.py`; every rule here is our choice). A `Suggestion` has: the key; the proposed
`value`; the value `in_force` it would replace (none for a first value); the `change` in percent (power,
speeds) or bpm (heart rates); `made_at`; the `valid_from` an accepted entry gets; `back_dated`; `confidence`
(medium or high); the estimator's `basis`; `warnings`; and the `evidence`.

- **Made on my own Mondays** (our choice, on my day rule). A week starts on **Monday at 00:00 in my home time
  zone** (`home`), and a workout belongs to the week of its **local day** (`trailden_engine.days.local_day`:
  the offset its watch recorded, else my home zone). So a ride at 00:30 on a Monday in Budapest is that
  Monday's week, although it is still Sunday in UTC; and a run on a Sunday evening in New York is that
  Sunday's week, although it is already Monday at home. A week's proposal is the estimate of the windows
  that end on that Monday: **the workouts of the 90 (365) local days before it.** By the rule above its
  value depends on that window's activities only. **What I set decides only whether it is shown**, never
  what is proposed: accepting everything can therefore not rebuild a history that feeds itself.
  A Monday is always worked out from its date (00:00 on that date at home), never by adding seven days to an
  instant: in the week the clocks change, the Mondays are 6 days 23 hours or 7 days 1 hour apart.
- **Shown when it matters:** the proposal is at least medium, and it is the **first value** of its key or a
  **rise of at least 2 %** (power, speeds) **or 2 bpm** over the value in force (the noise rule). A weekly
  wobble is not a suggestion.
- **A lower value is never suggested** (the resting heart rate is the one exception: below). It would have to come from "hard efforts that fall short", and the
  hard-effort rule can't tell those from ordinary easy training: measured on the reviewers' shapes with a
  season's values in force, it would offer a lower FTP or critical speed 1.5 to 4.3 times a year for
  auto-pause rides and runs, one long hot ride, steady sessions at 85 % of max, rides without a strap, and
  runs with three quicker minutes, the same rate as for a real injury break (4 a year). So after a break or a
  loss of fitness **I type the lower value in**; rises are then measured from it.
- **A threshold heart rate must be acceptable:** it is suggested only when it is under the max heart rate in
  force, or under a max suggested in the same call. In that case it says `accept_with_max_hr`.
- **At most one open suggestion per value.** `suggest(all_curves, history, as_of, dismissed)` returns what is
  open now, one per key at most. What it returns for a key replaces the suggestion that was open for it;
  nothing returned means it lapsed (its file left the window, or I set a value). A key whose value I set
  after the last Monday gets no suggestion until the next one.
- **Its date.** `made_at` is the first Monday of the unbroken run of weeks, up to now, in which the suggestion
  was shown against the same value in force and did not move by 2 % (2 bpm). So the same call a week later,
  with nothing new, returns the identical suggestion. `valid_from` is that Monday. **The first value of a key
  is dated back to the first activity** (of any sport) and marked `back_dated`, unless it would not fit under
  a max in force there: then it starts on its Monday.
- **Dismissals.** `Dismissal(key, value, at)`: for **90 days** from `at` (the plan's snooze time), nothing
  **within 5 % of that value (5 bpm for heart rates)** is suggested for that key: the band in which two
  estimates count as agreeing. `at` is the moment I dismissed it.

**The resting heart rate** (`resting.py`; batch 5, every number our choice). A Garmin watch writes its own
resting heart rate into every workout file (`user_profile.resting_heart_rate`). The FIT reader gives it as
`Activity.watch_resting_hr`: **25 to 120 bpm, else none** (0 and 255 mean "not known" in a FIT file, and no one
rests outside that), and none when a file holds two different ones. It is the watch's number of that day, **not
something measured in the workout**: it goes into no summary, load, curve or record. GPX and TCX have none.

- **The value is the middle one (the median) of the days with a number in the 42 days before a Monday**, one
  number a day, in whole beats, from 5 such days on. One odd file, or a week ill, doesn't move it.
- **It is shown as a first value, or when it is 5 bpm or more away from the value in force, up or down.** The
  other values only rise, because easy training looks like lost fitness; this one is measured at rest, so a
  higher number is as true as a lower one.
- **High confidence from 14 days on, medium below that** (warning `few_days`).
- **A watch that hardly changes its number** (fewer than 3 different ones in its last 365 days) may be writing a
  setting. Its number is offered as a first value only, with the warning `watch_hardly_changes`; never against a
  value in force, not when it is the guess of 60 itself, and not at all next to a watch that does measure.
- **Two watches worn in the 42 days** (3 days or more each) that are 5 bpm or more apart: the warning
  `watches_differ`, and to replace a value in force both must be 5 bpm away from it on the same side.
- **A long gap** proposes nothing until 5 days are there again; the value in force stays.
- **Its evidence is the days and their numbers** (`Suggestion.days`), not workouts.

*Why these numbers.* Tried on made-up five-year histories with a known truth (flat; with a season; getting
fitter; with an injury; day-to-day noise, bad nights and wrong files in all; 12 of each). "Error" is how far the
value in force is from the truth on an average day, all steps accepted:

| Window, smallest change | Error | Steps a year (flat, season, fitter, injury) |
|---|---|---|
| none: the guess of 60 | 9.0 bpm | 0 |
| 42 days, 2 bpm | 1.1 bpm | 2.7, 5.2, 5.1, 5.6 |
| 42 days, 3 bpm | 1.3 bpm | 0.7, 2.9, 2.8, 3.1 |
| **42 days, 5 bpm** | **1.7 bpm** | **0.2, 0.4, 1.2, 1.2** |
| 28 days, 5 bpm | 1.6 bpm | 0.2, 0.5, 1.4, 1.4 |
| 90 days, 5 bpm | 1.7 bpm | 0.2, 0.3, 0.8, 0.8 |

So 5 bpm costs 0.6 bpm of accuracy against 2, and saves four questions a year; one bpm is about 1 to 1.5 % of an
easy hour's points. *What a value changes*, worked by hand (an hour at 120, threshold 160, max 190): 33.23 points
with the guess of 60, 36.77 with 50. At the threshold heart rate it makes no difference; below it a lower resting
heart rate gives more points.

**No engine version was bumped for it**: no stored number is different until a value is accepted, and the loads
from then on are worked out again by accepting it, as for every value.

**Accepting.** `accept(history, *suggestions)` returns a new history in which each suggestion is an entry
(an entry already there for the same value and instant is replaced).
**`valid_from` of the entry is the suggestion's `valid_from`**: the Monday it was made (00:00 in my home
zone, stored as an instant: Sunday 23:00 UTC in a Budapest winter, 22:00 UTC in summer), or the start
of the first activity for a back-dated first value. **Accepting re-scores every load from that
instant on**; the fitness rows are then worked out again from the earliest local day of those workouts
("Fitness, fatigue and form", "Working out again from a day"). (`thresholds_back_dated` on a load says that its
activity started before the suggestion was made.) The under-max rule is checked once, on the result, and a
break is refused (`invalid_input`, nothing changed). So **a threshold heart rate and the max it needs are
accepted in one call**, `accept(history, threshold, maximum)`; the max first and the threshold after works
too; the threshold alone is refused.

**The import** (years of past activities). `suggest_history(all_curves, history, dismissed)` walks every Monday
from the first activity on and returns the steps, oldest first, e.g. FTP 266 -> 280.25 over two years.

- Each week's proposal is what `suggest` would have proposed that week, from that week's windows and from
  what I really set: **a listed step is used for one thing only, to say whether a later week is a rise of
  2 % over it.** A typed-in or accepted value that starts later takes over as the level to rise from.
- **A step shows the week that supported it best.** While the following weeks propose a value that is not
  under the step and less than 2 % (2 bpm) over it, the first of them that is better supported (surer,
  fewer warnings) takes its place, whole: so the step's value can end up to 2 % over what its first week
  said, under the first week's date. A first value found in a week with one hard effort then does not carry
  `single_activity` when the next weeks confirm it. A change of 2 % or more is always a new step.
- **Any subset can be accepted**, in any order: every step is a full statement ("from this day on, this
  value"). When an earlier step is left out, the later ones are unchanged; the stretch before them keeps
  the value before it, or has none (the first value of the list is the only one dated back).
- **A step that is too high hides the later ones**, because only rises are listed. Passing it back in
  `dismissed` (with its own `made_at` as `at`) takes it out of the walk for 90 days, and the steps it was
  hiding are listed. For a 90-day value that is the whole time its file is in the window; a spike max
  (365-day window) comes back after 90 days, and has to be dismissed again or settled by typing the max in.
- **It takes two or three rounds.** A threshold heart rate can only be suggested once a max heart rate is
  set, and a rise can count as hard because it is over a value that was just accepted. So: list, accept,
  list again, until nothing new comes. Typing in the max heart rate I know **before** the import is the
  better start: suggestions are then judged against it, and a max under it is never offered.

**Is "accept them all" safe at import? No, not blindly.** Measured on the second review's seven cases
(the scripts are in `5a-suggestions/`; `ACCEPT=all` accepts every step, `ACCEPT=clean` only those without a
warning):

| # | Case | What is suggested | Accept all | Accept only the warning-free |
|---|---|---|---|---|
| 1 | two strap spikes before the first max heart rate | max 222 with `possible_hr_spike` (evidence: 222, 222, then 176); FTP 266, no warning | FTP 266 (right). Max 222 instead of 176, for good; no threshold heart rate is ever suggested against it, so rides without power and hikes stay on the fallback | FTP 266 (right). No max, no threshold heart rate: fallback until a max is typed in |
| 2 | auto-pause makes easy sessions "hard" | nothing in the winter | FTP 266, critical speed 3.70 stay (right) | the same |
| 3 | easy rides only, with short heart-rate ramps | max 155 (the highest seen), **no warning**; once it is accepted, FTP 160 to 164 and threshold heart rate 126, **no warning** | an easy ride scores 110.6 points: as wrong as before | the same. Only a typed-in max (or not accepting the max) keeps it away |
| 4 | one long hot ride after the season | nothing | FTP 266 stays (right) | the same |
| 5 | an ordinary runner's max is never "established" | critical speed 3.70; no max in 3 of 12 made-up years (and never for two steady runs and one tempo a week) | critical speed right; without a max, hikes stay on the fallback | the same |
| 6 | a chairlift inside a run | nothing from it: the lift is cut out | the run scores 48.5 (not 676); critical speed 3.70 stays | the same |
| 7 | three wrong files, 20 % high | 323 W, later 332.5 W, both `single_activity` with the one file as evidence | FTP 332.5 instead of 266 (+25 %), for good: **worse than before** (+15.8 %) | FTP 266 (right) |

So: with everything accepted, cases 1, 3 and 7 are wrong; with only the warning-free steps accepted, case 3
still is.

**With the max heart rate typed in first, then only the warning-free steps accepted** (`TYPED_MAX=…
ACCEPT=clean`, output `out-recipe.txt`): cases 1, 3 and 5 come out right (a threshold heart rate is found, the
easy rides give no FTP, a max in 12 of 12 years). **But a new wrong case appears, without a warning:** a
runner who does only steady runs at 85-87 % of max for 20 weeks gets critical speed 2.95 instead of 3.70 and
threshold heart rate 148 instead of 163, at high confidence and dated back, until a tempo run lifts them; a
3-hour hike then scores 186 points instead of 129 (`s02c`). With a max set, a steady run counts as a hard
effort ("hard by heart rate" is not "all-out", the review's design note). The evidence shows it (standout
ratio 1.00), but nothing flags it. **So no import is safe with one click: I look at every step.**

### Results

Plain frozen dataclasses with `to_dict()` / `from_dict()`. The dicts hold only str, int, float, bool, None, list
and dict, and pass `json.dumps(..., allow_nan=False)`: NaN and infinity become `None` (step 6 stores them in
PostgreSQL jsonb, which refuses NaN). Every result stores `ENGINE_VERSION`. Datetimes are UTC ISO text.
`ActivityLoad` has the picked points, method, confidence and reasons, every method's result, the
`valid_from` of the threshold set used, and the cleaning counts. `ThresholdHistory`, `ThresholdEntry`,
`SuggestionRef`, `Suggestion`, `Estimate`, `Evidence` and `Dismissal` are stored the same way. Nothing from the
file (hash, serial number, position) is in a result.

Reason codes (`load.codes.Reason`): `missing_threshold`, `invalid_threshold`, `assumed_resting_hr`, `cadence_lock`,
`gpx_altitude`, `grade_assumed_flat`, `indoor_grade_flat`, `too_few_valid_seconds`, `some_seconds_missing`,
`no_power_data`, `no_speed_data`, `no_heart_rate_data`, `no_rpe`, `rpe_out_of_range`, `threshold_low_confidence`,
`thresholds_back_dated`, `not_the_sport_method`, `fallback_default_rate`, `rpe_calibration_guess`,
`implausible_speed`, `implausible_climb`, `swim_rests_unknown`, `no_recording` (a workout without a recording:
`load_from_duration`). The confidence of a method is the weakest of its
data and its thresholds (so a load by heart rate stays *low* while the resting heart rate is assumed; a
threshold is low only as a copy of a medium one). Cleaning counts (`load.codes.CleaningRule`): `hr_impossible`,
`hr_cold_start_spike`, `hr_cadence_lock`, `power_impossible`, `grade_clamped`, `grade_unknown`, `speed_glitch`,
`implausible_speed_cut`, `implausible_speed_indoor`, `implausible_climb_cut`, `grade_speed_capped`,
`altitude_break`.

**Only `EngineError` leaves**, with a fixed code and no value in the message. Every public constructor,
`from_dict` and function checks what it is given: a wrong type, a naive date, a bad dict or a setting that
makes no sense is `invalid_input`. Anything else that goes wrong inside is `internal_error`.

### Speed

Measured on the dev box (Python 3.12, numpy), best of 15 runs, a **6-hour activity at 1 Hz**, for preparing,
curves and load together: a ride with power and heart rate **1.6 ms**; a run with heart rate, cadence, altitude
and speed **3.4 ms**; the same run with a cadence lock to check **5.4 ms**; a run whose speed is made from the
distance **3.1 ms**. (`test_load_serialisation.py` asserts under 100 ms.) `suggest_history` over 10 years of
daily rides takes **0.09 s**, of daily runs **0.13 s**; `suggest` (it replays a year of Mondays) **16 to
22 ms** (best of 5; `test_load_suggestions.py` asserts under 1 s and 0.2 s). Counting each workout on its
local day (step 5b) did not slow this down: see "Fitness, fatigue and form", "Speed".

### Guesses

Every number with no source: the fallback points per hour; "an hour at RPE 7 is threshold"; an assumed resting
heart rate of 60; when the watch's own is believed (25 to 120 bpm; 42 days, 5 of them, 5 bpm; "hardly changes"); all the cleaning limits (also the 600 s of the cadence lock); **the top speed of every sport
family, the 30 seconds that make a stretch "sustained", 3 m/s for an altitude step, and 0.8 m/s for 30
seconds as the climb no one does on foot**; the 5 seconds a hole may have to be filled; "a pool length counted
in one jump was swum at the pace of the others"; the 0.95 factors for critical speed and for the threshold
heart rate; the 2 % and 2 bpm of a change that matters; **the 5 % within which two estimates agree (so:
`single_activity`, and the band of a dismissal; 5 bpm for heart rates and for `possible_hr_spike`); "hard" as
85 % of max heart rate; "established" as a median under 85 % of the max; standing out by 30 % (power) and
10 % (speed)**; the confidence counts; the 90 days of a dismissal (the plan's snooze time); the 80 % data
coverage; "a level over 10 times the threshold is a wrong threshold"; the 100 m grade window; the choice of
90 and 365 days.

### Known limits

- **Nothing is lowered for me.** After an injury break, a winter off or a slow loss of fitness the value in
  force stays until I type a lower one in. Until then every load is scored too low. An import lists only
  rises, so its steps are a ladder of bests: over many years it will stand at the best window ever.
- **Rises only also means a slight upward lean:** with efforts that scatter by 2 %, the value in force ends
  at the upper edge of the scatter (a made-up year at constant fitness: critical speed 3.59, then 3.67).
- **A wrong first max heart rate has no warning.** If the data holds no hard effort, the highest heart rate
  seen is suggested as the max (case 3 above). Only I know it is not. Accepting it makes easy rides "hard".
- **Without a max heart rate that I set, heart rate judges nothing**: efforts are then hard only by their
  shape, and no threshold heart rate is suggested. Hikes, skiing and swims then stay on the fallback.
- **A runner whose usual run is over 85 % of the max seen gets no max suggested** (it is never
  "established"): in 3 of 12 made-up years, and always for two steady runs and one tempo a week. Type it in.
- **A wrong file is a suggestion for as long as it is in the window** (90 days; a year for max heart rate),
  and while it is the best of the window it **hides real progress under it**: the week proposes one value,
  the highest. Dismissing it does not bring the real one forward. A dismissed spike max comes back after 90
  days. The same holds for a 20-minute heart rate over the max in force (a strap fault): it can't be
  accepted, is not suggested, and hides the honest threshold for 90 days.
- **A real jump is suggested at once, with `single_activity`,** until a second effort within 5 % follows.
- **"Hard" means a real effort, not an all-out one,** so a first value can be too low: weeks of
  sub-threshold work (heart rate over 85 % of max, or efforts that stand out) are suggested as what they
  give, and an effort at threshold reads 5 % low through the 0.95 (see the 110.8 / 120.6 example). The
  first all-out effort then shows as a rise.
- **Without heart rate the evidence is thin.** A steady hard hour does not stand out, so by power alone it is
  no hard effort and gives no first value (once a value is in force, anything over it counts). The other
  way round, an easy ride with one climb 30 % over the rest counts as a hard effort.
- **Max heart rate.** A true maximum reached once in a year is ignored (second highest). Two honest races
  look like two spikes (`possible_hr_spike`).
- **After accepting, a new round can list more:** a rise can count as hard only because it is over a value
  that was just accepted. An import is repeated until nothing new comes.
- **A first value goes back to the first activity of all**, also of another sport: a ride max from a bike
  bought later reaches the hikes from before it (hiking takes the higher of the run and ride max). The
  review's case: two spike files among the first rides, accepted, rescale a year of earlier hikes from 129
  to 145 points.
- **A suggestion's date goes back a year at most** (`suggest` replays 53 Mondays): one that stays open for
  longer moves its date along, week by week.
- **Heart-rate cleaning gaps.** A cadence lock at a perfectly steady step rate gives a flat heart rate and is
  not flagged. A cold start longer than 90 seconds is kept (4 minutes at 190 on three rides give a max of
  192). An honest 80-second hill in the first 3 minutes, followed by a long descent, is removed as a
  cold-start spike. The lock rule flags a few honest hilly runs whose heart rate happens to follow the step
  rate (9 of 200 made-up ones).
- **Speed limits catch only what is over the limit.** A slow drive (town traffic under 32 km/h for a run)
  still counts as running; a real drive with slow parts keeps them; a GPS that wanders for several seconds
  at running speed is not caught; and the workout's summary distance is not corrected at all (the filter is
  in `load/`).
- **Lifts.** A lift that gains under 0.8 m a second (a slow fixed chairlift, a T-bar) is not cut: it counts
  as running, at up to 9 m/s grade-adjusted. A lift ridden **down** is not caught (going down is not
  limited). A lift is cut only on a run, walk or hike: a bike on a gondola is 0 W riding time. Someone who
  really climbs over 0.8 m/s for half a minute (stairs, a very steep sprint) loses those seconds.
- **Altitude.** A re-calibration spread over several seconds (under 3 m/s) is read as a hill. GPS altitude
  (GPX) noise makes the grade-adjusted bests of a flat run 1 to 4 % too fast, and they are used as pace
  markers; the load and a suggestion that rests on such a run say `gpx_altitude`.
- **Swimming.** A file whose distance comes only in jumps and whose speed never drops to 0 does not show the
  rests (`swim_rests_unknown`). A pool length that comes as a jump is given the pace of the other lengths,
  which is a guess about that length. The reader does not use the FIT length messages, which would say it
  exactly. CSS is typed in.
- **A threshold is in force from an instant, a week is made of local days.** A workout on a trip to the
  west, late on its own Sunday, is in the windows of the Monday that has already begun at home: it can be
  evidence for a suggestion whose `valid_from` is a few hours **before** its own start, and once that is
  accepted its own load is scored with the new value (as for a back-dated first value). The other way
  round, a Monday-morning workout far to the east is of the new week, and keeps the old value.
- **Changing the home zone moves the Mondays.** Suggestions are worked out when asked for, so the open ones
  simply get the new zone's Mondays. What is stored keeps its instants: an accepted entry its `valid_from`,
  and a dismissal its `at`. A step of `suggest_history` that was dismissed under another zone's Monday
  (also: under the UTC Mondays of before step 5b) may be listed once more: the dismissal starts an hour or
  more after the new Monday, so that week is not covered. Dismiss it again.
- **Duplicates.** The same workout imported twice is two witnesses, and two peaks.
- `ENGINE_VERSION` was not bumped with these changes (the version is decided at release).

### What only real data will show

How many suggestions a real year brings, and how many of them I dismiss: that decides whether 2 % and 90 days
are right. Whether the first import lists a sane ladder, or mostly `single_activity` steps. How often
`possible_hr_spike` and `short_hr_window` fire on my files, and whether they point at the bad ones. Whether I
miss lower suggestions enough to want a safer rule for them. Whether the cadence-lock rule fires on real runs,
and whether its 6 bpm "heart rate moves" test is right; whether FIT altitude from my watch is smooth enough for
the 100 m window, how often the 3 m/s break fires, and whether 0.8 m/s for 30 seconds ever cuts an honest
climb of mine (stairs, a via ferrata), misses the lifts I do take, or fires on an altitude that settles over
the first minute after a GPS fix (a ramp, not a step: not tested); whether the critical-speed fit holds on my
runs (the 20..600 m D' range and the 3 % misfit are guesses at what is normal); how pool-swim files record
rests and distance; whether 85 % of max heart rate and "standing out by 30 % / 10 %" separate my hard days from
my easy ones; whether my easy runs keep the median under 85 % of my max, so that a max is suggested at all; the
real spread between power points and TRIMP points on my interval sessions (that is the open question above);
how many activities each method covers (`method_coverage`).

## Fitness, fatigue and form

Turns the load of every workout into three numbers per day: **fitness** (what the training of the last weeks
adds up to), **fatigue** (what the last days took out of me) and **form** (the one against the other). Once
for every sport, and once as the classic single number for all sports together, which is the one to compare
with Strava, TrainingPeaks or intervals.icu. Pure Python and numpy, no database: writing the rows into the
web app's `MetricSnapshot` table is a later step. Code: `trailden_engine/fitness/`.

Every rule says where it comes from, with the same labels as above: **named in the plan**, **recalled, not
checked** (there was no network when this was written), **our choice**, **guess**.

```python
records = [LoadRecord.of(load, utc_offset_min, ref) ...]   # one per workout: start, offset, family, points
daily = daily_load(records, home, until)                   # points per local day and sport family
run = run_model(daily, settings)                           # fitness, fatigue, form: "all" and per sport
rows = rows_of(run)                                        # long, narrow rows, each with its explanation
text = explain_en(rows[0])                                 # the explanation as a sentence
parts = contributions(daily, day, "sport:run", "fitness")  # what each workout adds to one number

state = state_from_rows(rows_of_one_stored_day)            # or run.state_at(day)
later = continue_model(state, daily_load(records, home, until, since=next_day), settings)
```

### The daily load

- **A workout counts on the local day it starts** (my rule, "Which day a workout belongs to"): the day comes
  from `trailden_engine.days.local_day`, with the offset the watch recorded and my home zone. There is no
  second day rule. `home` is required and has no default.
- A `LoadRecord` is all the model needs of a workout: its start instant, the recorded offset (or none), its
  sport family and its points (`ActivityLoad.picked_points`), and optionally `ref`, the web app's own number
  for the workout, which is only handed back with the workout's contribution. `LoadRecord.of(load, offset,
  ref)` makes one from step 5a's load. A family that is not one of the nine, negative points, NaN or a naive
  start are `invalid_input`.
- **Days without a workout count as 0. The series runs from the first workout's day to `until`**, both
  included (our choice). A workout whose day is after `until` is left out and counted
  (`records_after`). On a trip east a workout's local day can be ahead of today at home: pass the later of
  today and the last workout's day when nothing may be dropped.
- A day's points are added with `math.fsum`, which rounds the exact sum once, so **the order of the records
  can't change a number** (our choice).
- A day across a clock change is one day: the series is counted in calendar days, never in 24-hour steps.

### The two averages

Both are averages of the daily load in which recent days count more (named in the plan), with **time
constants of 42 days for fitness and 7 days for fatigue** (named in the plan; both are settings).

- **The recursion** (recalled, not checked): every day the value moves a fixed share of the way to that
  day's load,

  `value_today = value_yesterday + (load_today − value_yesterday) / days`

  with `days` = 42 or 7. This is the form TrainingPeaks' Performance Management Chart is usually described
  with (CTL and ATL), as I recall it. A workout of `p` points adds `p/42` to fitness on its day, and
  `(41/42)^n` of that is left `n` days later; a constant load `L` gives `L × (1 − (41/42)^n)` after `n` days
  and ends at `L`.
- **The other form is a setting** (`gain="exponential"`; recalled, not checked): the same step with
  `1 − e^(−1/days)` instead of `1/days`, which some other tools are described with. Fitness then moves 1.2 %
  slower and fatigue 6.8 % slower per day (0.02353 against 0.02381, 0.1331 against 0.1429); a constant load
  ends at the same value. **Which of the two a given tool really uses was not checked**: if my numbers and a
  tool's differ by a few percent after a hard week, try the other setting first.
- **A history starts from 0** (our choice): there is nothing before the first workout. So the numbers of the
  first months are too low: see "Settled".

### The classic number (scope `all`; named in the plan)

The load of all sports summed, with no weights: `load`, `fitness` (CTL), `fatigue` (ATL) and `form` (TSB),
in points.

### Per sport (scope `sport:<family>`)

For every sport family **that has any load in the history** (a workout of 0 points is no load), from the
first day of the history on:

| | counts for the sport | Source |
|---|---|---|
| fitness of an endurance sport | its own load + **0.25** × the load of the **other endurance sports** | named in the plan; the 0.25 is a **guess**, not from a source |
| fitness of strength | strength load only: **strength stands alone**, and adds nothing to another sport's fitness | named in the plan |
| fatigue of any sport, strength too | its own load + **0.6** × **all other load**, strength included | named in the plan ("a hard ride also tires the legs for running"); the 0.6 is a **guess**, not from a source |

- **"Other endurance"** (our choice, to make the plan's words exact): every family except strength, and
  except the sport itself. `multisport` and `other` (cardio classes, HIIT) are endurance.
- Both weights are settings (`cross_fitness`, `cross_fatigue`, each from 0 to 1).
- A sport gets a series as soon as it has load anywhere in the history, and the series starts on the
  history's first day: someone who starts swimming after years of running starts with 0.25 of that
  endurance as swim fitness, not with nothing.

### Form

- **Classic: fitness minus fatigue, in points. Per sport: that difference as a percentage of the sport's
  fitness** (named in the plan).
- **Form of a day is made from the day before** (`form_day="yesterday"`; recalled, not checked, and our
  choice to follow it): form on day `d` = fitness − fatigue of day `d − 1`, "how fresh I start the day".
  This is how TrainingPeaks' form (TSB) is usually described, as I recall it, so the default pair
  (recursion and form) is one tool's as recalled. It also means a day's form does not change when that
  day's workout comes in, and tomorrow's is known tonight. **Other tools are described with the same day's
  numbers** (recalled, not checked): `form_day="today"` gives exactly the same series one day earlier. On
  the first day of a history the classic form is 0 (nothing minus nothing).
- **A sport's form has no value while its fitness is under 5 points** (`min_fitness_for_form`; our choice,
  the 5 is a **guess**): the reason is `not_enough_fitness`. Five points a day is about 35 points a week,
  less than one easy hour; under that, one ordinary workout reads as minus several hundred percent. The
  fitness used is the same one the form is made from (the day before's by default). There is never a
  division by zero: the floor must be above 0.
- **What a sport's form does not mean.** With 0.25 against 0.6, steady training in several sports sits
  **below zero for good**: a run of 50 and a ride of 50 every day give run fitness 62.5, run fatigue 80 and
  run form −28 %. A sport that is a small part of the week reads far lower (a swim of 10 a day next to 100
  of other endurance: fitness 35, fatigue 70, form −100 %), and strength, whose fitness counts nothing
  else, lower still. In steady training of endurance sports only, the form is
  `(0.25 − 0.6) × other / (own + 0.25 × other)`; strength in the week lowers it further, because it counts
  for every sport's fatigue and for no other sport's fitness. So a sport's form is read against its own
  usual level, not against zero; only the classic number is 0 in steady training. Both weights being
  guesses, this is the first thing to look at with real data.
- **The usual level** (step 7c): rule C, `slow` (Ákos, 7 Dec, from pictures): the form the sport would have
  if its fatigue were counted as slowly as its fitness, from three fitness values of the day the form is made
  from (the sport's, `all`'s and strength's). The classic number has none: its usual level is always 0.
  `fitness/usual.py`, `tests/test_fitness_usual.py`. Part 1's two other candidates (`recent`, `steady_mix`)
  were taken out with their tests and known answers; `slow`'s numbers did not move (the same to the bit).
- **No injury-risk score** (named in the plan): there is no acute:chronic workload ratio, under any name.
  Nothing here divides fatigue by fitness for its own sake, sets a band or a warning, or uses a word of
  risk. A sport's form in percent is the plan's own definition; it does carry the same two numbers, so it
  is shown as freshness and nothing else. `tests/test_fitness_rows.py` checks that no key, code, sentence
  or public name mentions one.

### Settled (our choice)

A history starts from 0, so the averages read too low until enough days are behind them. A number is
**settled** when the history is at least **3 time constants** long (`settle_time_constants`): fitness after
126 days, fatigue after 21. Form needs the longer of the two, and with the default convention one day more
(it is made from the day before). A day's load is a fact and always settled.

Why 3: after `n` days the days seen carry `1 − (41/42)^n` of the weight of fitness. After 42 days that is
64 %: with a truly constant load fitness reads 36 % low and a sport's form −57 % where 0 % is true. After 84
days 87 % (form −15 %); after 126 days 95 % (form −5 %). The 3 is a **guess** at "close enough".
Until then every sentence says "not enough data".

### What each workout adds (`contributions`; named in the plan)

The averages are linear, so a day's value is a plain sum, one part per workout. A workout of `p` points,
`n` days before, adds `weight × p × gain × (1 − gain)^n`: weight 1 for the sport itself (and for `all`), the
cross weight for another sport (a ride's part of run fitness carries the 0.25), 0 where a sport does not
count. `contributions(daily, day, scope, key)` returns them largest first, each with its record (and its
`ref`), its day, the weight and the share. **They add up to the value** (tested to 1e-9, over ten years
too), together with `carried`: what is left of the state a continued series started from, which is 0 for a
full history. Workouts that add nothing are left out. It is worked out when asked for (24 ms for one number
over 18 250 workouts); it is not stored in the rows.

### Rows

`rows_of(run)` gives `MetricRow(date, scope, key, value, low, high, model_version, explanation)` (named in
the plan): one row per day, scope and key. It maps onto the web app's `MetricSnapshot` columns one to one
and fits them: `scope` at most 32 characters, `key` at most 64, `model_version` at most 32, `value` always
a finite number. `to_dict()` / `from_dict()` are strict JSON (NaN and infinity in an explanation become
`null`; a NaN value can't make a row at all).

| scope | key | value | `explanation` (data: a fixed code and numbers) |
|---|---|---|---|
| `all` | `load` | points of the day, all sports | `code: daily_load`, `activities` |
| `sport:<family>` | `load` | the sport's own points | the same, plus `fitness_input` and `fatigue_input`: what the day counts as for the sport |
| both | `fitness`, `fatigue` | points | `code: weighted_average`, `time_constant_days`, `gain`, `previous` (the value of the day before), `input` (what the day counts as), `own`, `cross_weight` (sports only), `history_days`, `needs_days`, `settled` |
| `all` | `form` | points | `code: form_points`, `from` (`yesterday` or `today`), `fitness`, `fatigue` (the two numbers it was made from), `history_days`, `needs_days`, `settled` |
| `sport:<family>` | `form` | percent | `code: form_percent`, the same |

- `low` and `high` are `None` for now.
- **No value, no row** (the column can't hold a null). A sport's form under the fitness floor has no row.
  **The page still knows:** the sport's `fitness` row of the same day then holds `"form":
  "not_enough_fitness"` and `min_fitness`. And "not enough data" in general is `"settled": false` on the
  row itself.
- **`model_version`** is the engine's version, a `+`, and the first 16 hex digits of a SHA-256 of the
  settings (`0.1.0+` and 16 digits: 22 characters). Any changed setting gives another text, so rows made
  with other numbers can be told, and `continue_model` refuses a state of another model.
- **The explanation holds only what one step knows**: the value of the day before and what the day counted
  as. That is the exact, linear reading of a single day (`value = previous + (input − previous) × gain`),
  and it is why a continued series gives the very same rows as a full run. The workouts behind a value are
  `contributions`.
- `explain_en(row)` is the one English renderer: one or two template sentences per row, with "Not enough
  data yet" while the history is too short, and "No form is shown for this day: not enough data" on a
  fitness row whose form has no value. No offset, no file value and no free text is in a row.

### Working out again from a day

`continue_model(state, daily, settings)` goes on from a stored day: `state` is fitness and fatigue of every
scope on the day before (`run.state_at(day)`, or `state_from_rows(rows)` from that day's stored rows: it
reads the first day of the history out of their `history_days`), and `daily` is `daily_load(...,
since=the next day)`. **The result is the full run's, to the last bit** (tested: values, inputs and rows),
because a full run is the same function started from an empty state.

What the step that stores the rows has to do (not built here):

- **Recompute from the earliest local day whose load changed**: the day of a workout that was added,
  removed, moved or re-scored. After a threshold change that is the earliest **local day** of the workouts
  from the new value's `valid_from` on, which can be the day before `valid_from`'s own date (a workout on a
  trip to the west). Fetch the workouts with a day's margin and let `since` cut by local day.
- **Replace every row from that day on**, do not only overwrite: a day can lose its form row.
- **Run the whole history again** (`run_model`) when: a workout is added before the first day; the first
  day's only workout is removed (the history starts later); **a sport gets its first load** (its series
  starts on the first day; `continue_model` refuses, `invalid_input`); a sport loses its last load (its
  rows go); a setting or the engine's version changed (`model_version`); or the stored state is missing.
  A full run of ten years takes a third of a second.
- **When the home zone changes**, the days of workouts **without a recorded offset** can move (those with
  one keep their watch's day). `first_moved_day(records, old_home, new_home)` gives the earliest day that
  changes, or `None`: recompute from there, or the whole history when the first day itself moves. The
  Mondays of the threshold suggestions move too; nothing of those is stored, except what was accepted or
  dismissed ("Known limits" of the load code).

### Results and errors

Plain frozen dataclasses. `FitnessSettings`, `ModelState` and `MetricRow` have `to_dict()` / `from_dict()`.
`DailyLoad` and `FitnessRun` hold numpy arrays (days × families, days × scopes) and are not stored. Only
`EngineError` leaves, with stage `fitness`: a wrong type, a day that is an instant, a family that is not
one, a state of another model or a series that does not start on the day after its state is
`invalid_input`; anything else `internal_error`. No message holds a value.

### Speed

Measured on the dev box (Python 3.12, numpy), best of 7: **ten years of a workout a day in each of five
sports** (18 250 workouts, 3650 days, 6 scopes, 87 583 rows): the daily load **24 ms**, the model **10 ms**,
the rows **0.28 s**; all three **0.33 s** (`test_fitness_rows.py` asserts under 10 s), about 44 MB while the
rows are built. One number's contributions: 24 ms. Going on for the last 30 days with their rows: 16 ms.
The suggestions with local weeks are as fast as before: `suggest_history` over ten years of daily rides
0.08 s, of daily runs 0.11 s; `suggest` 14 and 19 ms (best of 5, home zone `Europe/Budapest`).

### Guesses

Every number with no source: the cross weights **0.25** and **0.6** (the plan says so itself); the fitness
floor of 5 points for a sport's form; "settled" as 3 time constants. The 42 and 7 days are the usual ones
(named in the plan). Which recursion and which form convention a given tool uses is recalled, not checked.

**Days of his own instead of 42 and 7 (session 2.7): measured on 30 Dec 2026, not built.** 200 made-up athletes with his
number of workouts per year, each tried with a true 25, 30, 55 and 65 days, training worth 10 % of pace. The plan's rule (later months
foretold at least 10 % better) never offered a wrong number and found none of the 800 true ones: 25 and 42 days put the pace
less than 1 % apart, one swim scatters by about 4 %. A looser rule finds a true 25 in 1 of 4, a true 55 in 1 of 25. It takes three swims a week
for years *and* a marker half as noisy, the same test swim again and again. The code was not kept in the app.

### Known limits

- **The first four months read too low** (a history starts from 0), and say so. Importing the whole
  Strava history first is what fixes it.
- **A sport's form is below zero in steady mixed training**, and far below for a sport that is a small part
  of the week ("What a sport's form does not mean"). Strength form will mostly have no value at all, or a
  very low one.
- **Fitness mixes methods.** The points come from step 5a, where the method for a sport's points is still
  an open question: a change of method inside a sport shows as a step in its load, and so as a slow bend
  in fitness.
- **A changed threshold moves the past.** Accepting a suggestion re-scores every workout from its
  `valid_from` on, and with it fitness, fatigue and form from that day on.
- **A workout on a trip is counted on the watch's day**, so two days at home can hold three days' workouts
  after a long flight east, or one none. That is my day rule; the averages do not care.
- **Rest days are not known in advance**: the series ends on `until`, and nothing is forecast.
- **The same workout imported twice counts twice** (the import step's job).
- `ENGINE_VERSION` was not bumped (the version is decided at release). Curves stored before this step
  have no `utc_offset_min` key; the web app takes the offset from the activity instead.

### What only real data will show

Whether the classic number lands near Strava's and intervals.icu's on my history, and with which of the two
recursions and form conventions. Whether 0.25 and 0.6 make sense: what a sport's form reads in an ordinary
week of mine, and whether it tells me anything the classic one does not. Whether a floor of 5 hides the
form of a sport I care about, or still lets silly percentages through. Whether 126 days is the right wait.
How big the steps are that a method change or an accepted threshold makes in the fitness line. How many of
my files carry an offset, so how often a day is decided by the home zone. How many rows a real history
makes (about 24 a day for six scopes), and whether storing a row for every rest day is worth it.

## Best efforts, records, streaks and totals

Step 5c (`trailden_engine.records`): the maths behind the plan's "records, streaks, first dashboard". Plain
Python and numpy; nothing is stored here and no page is made.

```python
from trailden_engine.records import HistoryItem, efforts_of, milestones_of, records_of, streaks_of, totals_of

efforts = efforts_of(activity, prepared=prepared, curves=curves)   # stage A: once per activity, then stored

items = [HistoryItem(ref, efforts, points) ...]     # stage B: the stored results, never a stream
entries = records_of(items, home)                   # ranks at the time and now, each with its key
streaks = streaks_of(items, home, now)              # days and weeks in a row: current and longest
totals = totals_of(items, home)                     # per week, month and year; per sport and all
milestones = milestones_of(items, home, now)        # round numbers reached, Eddington, best month and year
```

**Two stages** (the step's own shape). Stage A reads one activity's 1 Hz streams and gives a small plain
record, `ActivityEfforts`. Stage B reads those records **alone**: a new workout costs one stage-A run and
one cheap stage-B pass, never a second look at ten years of streams. The load points are handed to stage B
next to each record (`HistoryItem.points`), not inside it: they change when a threshold changes, and the
efforts don't. `home` is my home time zone, a `tzinfo` with **no default**, wherever a day, a week, a month
or a year is involved.

Every rule below says where it comes from: **named in the plan**, **recalled, not checked**, or **our
choice**.

### Best efforts by distance (stage A)

The shortest time in which an activity covers a standard distance in one continuous stretch.

- **The distances** (settings, `EffortSettings.distances`; **our choice**: the plan names none): runs 400 m,
  1 km, 1 mile (1609.344 m), 5 km, 10 km, half marathon (21 097.5 m), marathon (42 195 m); rides 10, 20, 40,
  50, 100 km; swims 100, 200, 400, 800, 1500 m; walks and hikes 1, 5, 10 km. The other families have none.
- **Elapsed time, not moving time** (**our choice**; that Strava's best efforts do the same is **recalled,
  not checked**). The clock of a stretch runs through every pause inside it, as a race clock does: a 5 km
  with two minutes at a crossing took two minutes longer. The curves have the same rule (a window is
  consecutive seconds of the wall clock). With moving time, two flat-out halves with a rest between them
  would be a "record" kilometre nobody ran.
- **The distance is step 5a's cleaned one** (`PreparedActivity.steps`: the metres moved in each training
  second), not the file's raw channel (**our choice**). A stray GPS point is dropped; a stretch too fast for
  the sport (a car) or a lift is cut. **A dropped, cut, paused or unknown second adds no metres, and its time
  still counts.** So whatever the cleaning touches can only make an effort slower, never faster: a 500 m GPS
  jump in a steady 5:00 /km run leaves the best kilometre at 300 s (as written it would be 150 s).
- **Device or GPS distance** (`distance_source`, kept on the result): the maths is the same for both, and
  both may set records (**our choice**). A distance built from GPS points wobbles and reads a little long;
  what that does to records only real files will show.
- **Exact, not sampled** (**our choice**). Within a second the speed is taken as constant, so the distance
  is a straight line between two seconds. The shortest stretch then always starts or ends on a whole second
  (between two seconds the stretch's time changes in a straight line, so its minimum is at an end). Both
  cases are tried for every second, and the other end is found inside its second on that straight line. A
  scratch check against a dense search (200 starts a second, 1994 random cases with pauses) never found a
  shorter stretch. Ties go to the earliest stretch. A distance counts as covered when the activity comes
  within a millionth of a metre of it, so a 400 m repeat recorded as exactly 400 m is not lost to rounding.
- **A pool swim with lengths** (since engine 0.1.2; Ákos' decisions of 14 Dec; "Pool swims: the lengths").
  A distance takes **whole active lengths in a row**: `ceil(metres / pool length)`, with the pool length as
  FIT keeps it, to 0.01 m (three lengths of a 33 1/3 m pool make 100 m; five lengths of 25 yd, 114.3 m, make
  100 m, so a yard pool's times read slow). Two clocks:
  - **Swim time** is the effort's `value`: the fastest such run, its lengths' own timer times added up, the
    rests at the wall left out. Pool records are ranked on it.
  - **The race clock** is stored next to it (`Effort.race_s`): the fastest such run from the start of its
    first length to the end of its last, the rests between them in, a pause of the timer too. It may be
    another run of lengths. None when the file doesn't say when its lengths were swum (they can't be laid on
    the clock): never a guess. A run whose race clock comes out below its own swim time (a length whose
    timer time is above its elapsed time) by more than a millisecond a length has none; the best race clock
    is then the other runs'. Up to a millisecond a length is rounding: FIT keeps each time to a millisecond,
    and a watch may write the timer time a tick above the elapsed time. Inside that margin the race clock is
    the swim time, never below it. A length
    that starts within 2 s of the end of the one before is laid on that end, so for a watch that leaves real
    gaps under 2 s between lengths and writes no rest for them, the race clock is up to 2 s short per gap.
  - A swim with an active length that lacks its timer time, **or has one of 0**, has no effort by distance:
    a faster run could hide behind the missing time.
  - A run that holds an active length faster than the swim top speed gives no time on either clock (the one
    cleaning the lengths get: "Pool swims: the lengths").
  - Its distance (`distance_m`) is the lengths counted. `start_s` is where the swim-time run starts (0 when
    the lengths can't be laid on the clock).
  Only an indoor swim whose streams hold lengths: his own sport change away from swimming takes the rule away
  with it.
- **A pool swim without lengths** (**our choice**: an indoor swim of a file that has none, or that names no
  pool length). A pool watch often
  writes the distance once per length: it stands still, then gains 25 m in one second. The cleaning drops
  such a jump as too fast, so for an indoor swim, and only there, the file's own distance is used, and
  **a jump is spread evenly over the seconds since the distance last moved**: the length, and the rest at
  the wall before it, which the file does not show. That can only read slow (by a rest). Taken as written,
  a window would catch four jumps in the time of three lengths. A jump with no time before it is left out.
  Its time is a race clock's (the rests in), and it has no `race_s` of its own.

### Best efforts by duration (stage A)

Copied from the activity's mean-maximal curves, value and start, never worked out a second way: **power on
rides, grade-adjusted speed on runs, swim speed on swims** (`EffortSettings.duration_channels`; the pairing
is the step's own), at the curves' durations (5 s, 1, 3, 5, 10, 20, 30, 60 min). A treadmill run has no
pace curve, so it has no duration efforts. Heart rate is not a best effort.

### The activity's own totals (stage A)

- **Distance:** the sum of the same cleaned metres. A car drive is not in it, so it can differ from the
  workout's summary distance, which is not cleaned (**our choice**).
- **Moving time:** the training seconds: timer running, and not cut (**our choice**). With auto-pause that
  is the time moving; without it, standing at a crossing counts.
- **Climbing:** the summary's rule (a change counts once it is 2 m from the last turning point) on the 1 Hz
  altitude of the training seconds, **started again after every cut stretch**, so the height a lift or a
  car gained is not climbed (**our choice**). Without a cut it is the summary's rule on the 1 Hz grid; the
  summary itself reads the file's own samples, so the two can differ a little for a file that does not
  record every second.

Nothing is left out in stage A: a treadmill run or a run with a drive in it still gets its efforts, with the
marks stage B needs (`indoor`, `cut`, `gpx_altitude`).

### Records and ranks (stage B)

Per sport family: every distance effort (lower time is better), every duration effort (higher is better),
and three marks of a whole activity: `longest:distance`, `longest:moving_time`, `most:climb`. Each of them
all-time (period `all`) and per calendar year (`year:2026`: the year of the activity's local day; **named
in the plan** as records, the lists themselves are the step's). A pool swim with lengths enters the longest
time with its swim time, the rests at the wall left out ("Pool swims: the lengths").

- **Who may set a record** (**our choices**):
  - An activity with a stretch **cut out** (a car, a lift) sets none, except by its power. The slow parts
    of a real drive survive the cut (two minutes in town at 29 km/h read as a 400 m in 50 s), so what is
    left is no pace and no distance to compare. This is what "a car drive never makes a record" rests on.
  - **Indoor distance is not a record**: no distance effort, no longest distance and no most climbing from
    a treadmill, a trainer or a virtual ride. **A pool swim is the exception** (its distance is counted
    lengths). Time and power are real indoors: longest moving time and power count.
  - **A swim recorded with GPS sets no record by distance** (Ákos, 14 Dec): it is in no list of 100, 200,
    400, 800 or 1500 m. A GPS track in water is too rough for such a time. "With GPS" is a swim that is not
    indoor: its file has positions and does not say lap swimming (the swim check's kind "with GPS", which the
    decision was made on). A file that says lap swimming is a pool swim whatever else it carries, and a swim
    without positions is one too. A GPS swim's longest distance and longest time still count, and so does
    its swim speed over a duration.
  - **A pool swim's distance records are on swim time**; its race clock is carried next to the entry
    (`RecordEntry.race_s`) and ranks nothing. A pool swim without lengths is still ranked on its only time,
    which has the rests in: the two kinds share one list until part 2 of the fix.
  - Grade-adjusted speed from **GPS height** (a GPX file) reads a little fast: no record from it.
- **Rank at the time** (as Strava shows a best, 2nd and 3rd best: **recalled, not checked**). Activities are
  taken in the order they started. `rank_at_time` is 1 plus the number of **earlier** efforts as good or
  better; `rank_now` counts the later ones too. An entry is made for every rank at the time up to
  `RecordSettings.max_rank` (3). `rank_now` is never the smaller, so today's three best are all among them.
- **Ties** (**our choice**). Values are compared as a page shows them, rounded half up: whole seconds, whole
  watts, whole metres, hundredths of a m/s (`score`; `value` keeps what was measured). Two efforts equal in
  those units are a tie, and **the earlier one stays ahead**: equalling a record is not a new record. Two
  activities that start in the same instant are ordered by `ref`.
- **An activity edited later** (a sport override; **our choice**): stage B remembers nothing. The corrected
  activity goes through stage A again (the cleaning depends on the sport) and then counts only in its new
  family's lists; its old entries are no longer made, and activities after it in the old lists can move up.
- **Keys** (**named in the plan**: a deterministic key, so a recompute does not announce twice; the recipe
  is **our choice**). `record_key(family, effort, period, start second, duplicate)`: 32 hex digits of a
  SHA-256. The activity's own identity is its **start instant in whole seconds** (and, only when two
  activities of one family start in the same second, their place in the order of `ref`). No athlete, no row
  id and **no rank** is in it. So: the same history gives the same keys, in any order, after any recompute,
  for any athlete and after the activities were deleted and imported again. **An import of older history**
  changes the ranks stored under the keys of later activities and makes no new key for them (nothing to
  announce again); an entry that falls below `max_rank` is simply no longer made; the imported activities
  get keys of their own, dated in the past (whether to announce those is the storage part's choice). A
  sport override changes the family, and so the keys. A new home zone can move a workout without an offset
  across New Year: its year key changes, its all-time key does not.
- **Keys and values are private.** A key is a hash of things that can be guessed, so it is treated like the
  record it names: never in a log line, an error text or a job's arguments.

### Streaks (stage B; **named in the plan**, every rule **our choice**)

Days in a row with a workout and weeks in a row with at least one: current and longest, each with its first
and last day (`Streak`; of a streak of weeks, the Monday of its first week and the Sunday of its last).

- **Days are local days** (the day rule above) and **weeks start on Monday in the home zone**: the same
  Monday rule as the threshold suggestions. Both are dates, never spans of 24 hours, so the night the clocks
  change cannot break a streak, and the week around New Year is one week.
- **A workout day:** a day whose activities add up to at least `StreakSettings.min_day_seconds` of moving
  time, all sports together (**10 minutes, a guess**). A 3-minute walk does not keep a streak alive; a
  warm-up and a short strength session on one day do. 0 means any activity. A pool swim with lengths counts
  its swim time, the rests at the wall left out ("Pool swims: the lengths").
- **A workout week:** a week with at least one workout day.
- **Current:** the streak that reaches today or yesterday (this week or last week). A streak whose last
  workout was yesterday is not broken yet, because today is not over; `today_counts` and
  `this_week_counts` say whether today (this week) is in it already. After a whole day (week) with nothing
  the current streak is empty.
- **Today** is the day in the home zone at `now`, or the latest activity's own day when that is later (on a
  trip east a workout can be on a day that has not begun at home).
- **Longest:** of two equally long ones, the earlier.

### Totals (stage B; **named in the plan**)

`totals_of` gives, for every week (named by its Monday), month and year that holds an activity, and for
`all` and each `sport:<family>` (the fitness model's scopes): the count, distance, moving time, climbing and
load points. An activity counts in the week, month and year of its local day. One without a distance or an
altitude adds 0; one whose points were not handed in adds 0 and is counted in `without_points`. Indoor
activities and the cleaned part of an activity with a drive in it count in the totals (**our choice**: a
total is what I did, a record is what can be compared). Sums are made with `math.fsum`, so a year is the sum
of its months and `all` the sum of the sports. Pure functions: what is stored and what is worked out on
read is the storage part's choice.

### Milestones, the Eddington number, the best month and year (stage B; every rule **our choice**)

`milestones_of(items, home, now)` (`records/milestones.py`) says what long training adds up to: for `all` and each
sport that has a workout. Same items, same local days and same sums (`math.fsum`) as the totals; a test holds every
number to `totals_of`.

- **Milestones:** ladders of round numbers (10, 25, 50, 100, 250, ...), fixed in `LADDERS`:

  | Scope | Workouts | Distance | Climbing | Moving time |
  |---|---|---|---|---|
  | `all` | from 10 | none: adding swim and ride kilometres says nothing | none | from 10 h |
  | rides | from 10 | from 100 km | from 1,000 m | |
  | runs, walks and hikes | from 10 | from 50 km | from 1,000 m | |
  | swims | from 10 | from 10 km | | |
  | rowing | from 10 | from 50 km | | |
  | skiing (its lifts are in its distance and climbing), strength, other, multisport | from 10 | | | |

  Climbing has one step with a name: 8,849 m, the height of Everest (`everest`).
- **Who reached a step:** the workout that brought the sum to it, in the order of the start instants (two that start
  together: by `ref`), on its own local day. The order the items come in never matters. A plain running sum can end a
  rounding beside the total a page shows, so `fsum` has the last word on the workout. A workout added, edited or taken
  out later moves the day: it is a fact of today's history, not a log.
- **Next:** the lowest step not reached and how much is missing. No forecast.
- **The Eddington number:** E days with at least E units each. The unit is a kilometre (rides, runs, walks and hikes)
  or 100 m (swims); a day is the sum of its workouts. `days_missing`: the days of E + 1 units still missing to the next.
- **The best month and year** of a sport by distance; by moving time for strength, `other` and `multisport` (mixtures) and
  for a sport none of whose workouts has a distance. Of two equal ones the earlier. This month and this year stand next to
  them, 0 when empty; "today" is the streaks'.
- 5 ms for five years of a workout a day, 10 ms for ten (the dev box). Nothing depends on a setting; no result prints a value.

### Results and errors

Plain frozen dataclasses with strict `to_dict()` / `from_dict()` (NaN and infinity become `None`; tested
with `json.dumps(..., allow_nan=False)`): `Milestones` and its parts, `EffortSettings`, `ActivityEfforts`, `RecordSettings`,
`RecordEntry`, `StreakSettings`, `Streak`, `Streaks`, `PeriodTotal`. Each result carries `ENGINE_VERSION`,
and where a setting changes it a `settings_version` (the engine version and 16 hex digits of a hash of the
settings, as the fitness model's `model_version`): `EffortSettings.version()` on a stage-A result,
`RecordSettings.version()` on an entry, `StreakSettings.version()` on the streaks. A total depends on no
setting. `ActivityEfforts` keeps the watch's offset (it decides the local day), as the curves do: stored,
never pasted. Only `EngineError` leaves, with the stage `records`: a wrong type, a naive time, the same
`ref` twice or a bad dict is `invalid_input`, anything else `internal_error`; no message holds a value.

### Speed

Measured on the dev box (Python 3.12, numpy), best of 15. Stage A alone, given the cleaned streams and the
curves: a **6-hour ride** (5 distances) **8.9 ms**, a 4-hour run that holds a marathon (7 distances)
4.6 ms, a pool swim of 120 lengths in jumps 1.5 ms (`test_records_efforts.py` asserts under 0.5 s). A
stored result is about 1.4 kB of JSON.

**Ten years of a workout a day** (3650 activities of realistic length: runs, rides, pool swims, hikes,
strength; 7190 hours of 1 Hz streams, which would be 0.2 GB for each channel if they were all held), made
and worked through **one activity at a time**: stage A **7.3 s** (2.0 ms an activity), next to 2.7 s for
step 5a's cleaning and curves and 1.5 s for making the made-up streams. Stage B over the 3650 stored
results: records **0.11 s** (5634 entries), streaks 7 ms, totals 27 ms (3909 rows). The whole process never
held more than **45 MB** (peak resident size; 13 MB of traced Python and numpy memory during stage A, 9 MB
of it the 3650 stored results; 16 MB in stage B). `test_records_streaks_totals.py` runs this loop (about
11 s) and asserts generous bounds.

### Guesses

Every number with no source: the 10 minutes that make a workout day; the steps values are compared in
(a second, a watt, a metre, 0.01 m/s); three ranks; the millionth of a metre. The standard distances are
the usual ones, chosen, not measured. The sanity limits these rules lean on (the top speed of every sport,
the 30 seconds that make a stretch "sustained", the lift's 0.8 m/s) are step 5a's guesses.

### Known limits

- **An effort can read slow, never fast, when data is missing**: a GPS dropout that the distance jumps over
  afterwards loses those metres (the jump is dropped as too fast), and a pool effort of a file without
  lengths holds one rest too many when its distance comes in jumps.
- **A pool swim's whole lengths**: a distance the pool's length doesn't divide takes the next whole length
  (114.3 m for 100 m in a 25 yd pool), so it reads slow. A length the watch miscounted is in the count as
  the watch wrote it. In the efforts: one counted twice (a "length" faster than a swimmer) leaves every run
  that holds it out (the one cleaning the lengths get); two counted as one make a slow length, which is in
  the effort as written. A pool length set wrong on the watch gives a wrong
  distance and wrong efforts: only he can tell (part 2 of the fix lists the suspects).
- **A wrong distance under the sport's top speed is not caught**: GPS wobble while standing, a jump of a
  few metres, a drive in town that never goes over the run limit of 32 km/h for 30 seconds (it is then not
  cut and not marked). A drive on a ride is never caught under 100 km/h.
- **An activity with any cut sets no pace or distance record at all**, also when the cut was a short lift
  on a long hike. Its efforts are still measured and stored.
- **Indoor distances never rank**, so a treadmill 5 km is on the activity's page only.
- **A ski lift counts as climbing and as distance.** Step 5a cuts a lift only on a run, a walk or a hike.
  A day of alpine skiing therefore has the lifts' height in its climbing, in `most:climb`, in
  `longest:distance` and in the totals. Skiing has no standard distances, so no distance effort is touched.
- **An indoor activity whose speed stream was dropped** (a wrong wheel size: step 5a does not use it) has
  no distance at all here: no efforts by distance, and 0 m in the totals.
- **"The year is the sum of its months" holds to a relative 1e-12** (and to 1e-9 m where the sums are
  small). An absolute 1e-9 m cannot be promised at 10 000 km: it is below what a float can tell apart there.
- **Stage B takes the stored results as they are**: it does not check that they were all made by one engine
  version or with one set of distances. During a recompute a history can be mixed; the storage part
  decides when it is complete.
- A missing `home` (the argument left out) is `internal_error`, not `invalid_input`, as in step 5b; a wrong
  type is `invalid_input`.
- **"Today" is the home zone's.** On a trip west my day ends later than at home, and a streak can read as
  broken a few hours early. The caller can pass a later `now`.
- **Streaks know no rest-day rule** (no "at least 5 days a week"), and a streak of days counts every sport.
- **The key's identity is the start second.** If a later engine reads another start out of the same file,
  the keys change and records are announced again. The same workout imported twice gets two keys (the
  import step's job, as for the load).
- **A rank can change later** (older history, an edit, a deletion); the entry keeps its key and gets the
  new rank. An entry is the state of today's history, not a log of what was announced.
- **The week rule is `days.week_start`** (moved there from a private helper of `load/suggestions.py` when
  this step was committed), so the suggestions and this step share one rule.
- `ENGINE_VERSION` was not bumped (the version is decided at release).

### What only real data will show

How pool files really record lengths, and whether spreading a jump over the rest reads too slow to be
worth showing. How often a GPS-built distance makes a best effort that the device's own would not. How many
real activities carry a cut, and whether "no record from a cut activity" throws away efforts I care about.
Whether whole seconds are the right step for 400 m and 100 m swims. Whether 10 minutes is the right workout
day. Whether elapsed time reads right for runs with long stops (a best 10 km with a café in it). How many
entries a real history makes, and how many of them an older import moves.

## The route line and the chart streams

Before step 7's pages (`trailden_engine.display`): what a workout page and a heatmap draw. Plain Python and
numpy; nothing is stored here and no page is made.

```python
from trailden_engine.display import chart_of, route_of

route = route_of(activity, prepared=prepared)    # once per activity, then stored: the line for a map
route.detail, route.overview, route.bbox         # two lines of segments, and the box; None: no route

chart = chart_of(activity, prepared=prepared)    # at most 1000 points per channel, for a browser
chart = chart_of(activity, prepared=prepared, first_s=1200, last_s=1800)   # a window: finer buckets
```

Both read the activity's 1 Hz streams and its prepared (cleaned) form and nothing else, so an activity
rebuilt from its stored streams gives the same result as one read from the file. Every rule below says
where it comes from: **named in the brief**, or **our choice** (a number with no source is called a guess).

### The route line

`route_of` gives an `ActivityRoute`: the line as **segments**, simplified twice, with the bounding box. It is
the one result of the engine that holds positions (see "Results and errors").

**Segments, not one line** (**named in the brief**; how each break is told is **our choice**). The line is
made of links between seconds that have a position. Two such seconds are linked unless something says the
line was broken between them:

- **A pause:** the timer was stopped at any second between them. No link, also when nothing moved: where I
  went with the watch stopped is not known. (In GPX and TCX a gap of more than 30 s is already a pause.)
- **A gap in the positions:** no usable position for more than 30 s (`max_gap_s`, the 1 Hz grid's own limit
  for filling in) **and** the two ends more than 100 m apart (`max_gap_m`, **a guess**: what a run covers in
  those 30 s). A hole of up to 30 s is missing data and is bridged, as the grid itself bridges it. A longer
  one is bridged only when it is narrow: a watch that writes nothing while I stand still, and an open-water
  swim with one fix a minute (one public sample starts with 33 minutes of a fix a minute at a swimmer's
  speed), would otherwise fall into pieces, and a straight line that short hides little.
- **A jump:** a point is kept only when it can be reached from the last kept point at the sport's top speed
  (step 5a's table) in the seconds between them. One that cannot is left out, like a missing one, and the
  line goes on to the next point that can. When nothing can be reached for 30 s, the line ends there and a
  new one starts at the first point that was left out (the GPS had moved for good). Step 5a's cleaning
  checks the *distance* channel, which with a foot pod or a wheel sensor never sees a GPS jump; so its limit
  is applied to the positions here. On the public samples it leaves out 7 of 73 000 fixes (`counts`).
- **A cut stretch** (a car, a lift: timer running, not training time). Its links make segments of their own,
  `kind == "cut"`, which share their end points with the training segments around them. **Kept, and marked**
  (**our choice**): the map in 7b can draw them dimmed, so a hike with a gondola in it does not look torn
  apart; a heatmap must leave them out (it reads `kind`). `keep_cut=False` makes none. Inside a cut the jump
  limit is the table's highest (70 m/s): a car is not a jump.
- **An impossible point:** a latitude or longitude outside the Earth's, or exactly (0, 0), is no position
  (the readers drop these too; an activity built from arrays has no reader).

A segment is at least two seconds with a position; a single fix between two breaks is dropped.

**Simplified with Douglas-Peucker** (**named in the brief**; `display/simplify.py`). Each segment is put on
its own flat sheet in metres (east and north of its middle latitude) and simplified there: every point left
out is within the tolerance of the piece of line that replaced it, measured to that piece and not to the
endless line through it (so a turning point on an out-and-back stays). The first and the last point of a
segment are always kept, and every kept point is a recorded one. No recursion: the ranges still to look at
wait on a list. A line made to be slow (a zigzag whose farthest point is always the next one) would cost the
square of its length, an hour for a 14-day file; past 200 looks per point a range is cut in its middle
instead, which keeps more points and never one outside the tolerance (real lines need 15 looks per point).

**Two lines, 3 m and 25 m** (**our choice**, from the measurements below): `detail` for a map at street
level, `overview` for a heatmap of every route. Of the 20 public samples the engine reads 14 as activities;
12 of them have a route (73 064 recorded positions in all). Points kept on those, and the largest distance
from any recorded point to the drawn line, worked out on a flat sheet of its own for every point:

| tolerance | 0.5 m | 1 m | 2 m | **3 m** | 5 m | 10 m | 15 m | **25 m** | 50 m | 100 m |
|---|---|---|---|---|---|---|---|---|---|---|
| points kept | 15 383 | 9 372 | 5 718 | **4 307** | 3 031 | 1 948 | 1 521 | **1 120** | 734 | 533 |
| share | 21.1 % | 12.8 % | 7.8 % | **5.9 %** | 4.1 % | 2.7 % | 2.1 % | **1.5 %** | 1.0 % | 0.7 % |
| largest distance | 0.54 m | 1.03 m | 2.04 m | **3.02 m** | 5.02 m | 10.00 m | 15.02 m | **25.01 m** | 49.69 m | 99.95 m |

- *3 m for the map.* A watch's own position wobbles by 3 to 5 m, so a line within 3 m of the recorded one
  is inside what the recording knows. At the zoom where streets have names (MapLibre zoom 16 at 47° north:
  0.8 m a pixel) 3 m is the width of the drawn line. 2 m costs a third more points, 5 m saves a third and
  starts to cut corners one can see.
- *25 m for the heatmap.* A heatmap shows years of routes at the zoom of a town or a region (zoom 12: 13 m a
  pixel), where 25 m is two pixels. It is a quarter of the detail line, and it has no times. 50 m saves
  only another third: by then a third of what is left is the ends of the segments, which always stay.
- *Not one line for both.* One line at 3 m makes the heatmap load four times the points it can show; one at
  25 m is visibly off the street on the workout's own map. Two lines are stored, and a page reads only the
  one it needs. The overview's points are among the detail's (the same cuts, stopped earlier) as long as
  neither line hit its cap or the simplifier's budget and `overview_m` is not under `detail_m`: true for
  every real line so far, not a promise to build on.

**At most 20 000 points in the detail line and 2 000 in the overview** (`detail_points`, `overview_points`;
**our choice**, guesses): a line that would hold more is made again with twice the tolerance until it fits,
and says so (`RouteLine.tolerance_m`). A made-up 30-hour hike on a gentle trail has 9 400 points; the same
hike with a GPS made to wobble 2 m every second hits the cap and is made at 6 m; a 14-day recording at 24 m.

**The detail line says when** (**our choice**): each of its points carries the second it was recorded at
(`seconds`, from the grid's first second), so a chart can show where I was at a moment, and a line can be
coloured by pace later. It makes the detail line a third bigger. The overview carries none.

**Rounded to 6 decimals of a degree** (**our choice**): 0.11 m of latitude. That is an order under the
tolerance and under any GPS, so rounding never shows (the table's distances include it: at most 0.04 m
over), and an order above a FIT file's own step (0.01 m), so nothing is pretended. Five decimals (1.1 m)
could move a point by 0.8 m: a quarter of the 3 m.

**The bounding box** is (south, west, north, east) of the training segments (of the cut ones only when
there is nothing else), measured on every point before simplifying. A dimmed car drive can run out of it:
a 60 km drive would shrink a 5 km run to a dot.

**±180°** (**named in the brief**). Longitudes are continuous along the workout: each kept point is within
180° of the one before it, so a line that crosses the date line carries on past 180° (or below -180°)
instead of jumping across the map, and the box does the same: **a longitude and the box's east or west side
can be outside ±180**. A file with a fix every few seconds gets, between the fix before the line and the
one after it, seconds the 1 Hz grid fills in the long way round, through the middle of the world; the jump
rule leaves them out (tested with the engine's own resampler).

**No route** (**named in the brief**): no position at all (indoors, a pool, a file without GPS), or nothing
that makes a line, gives `detail is None` and `overview is None`. A result, not an error. An **indoor
activity that has positions** (a virtual ride, a treadmill with the GPS on) gets its route, marked
`indoor`: its own page can show it, a heatmap leaves it out (**our choice**).

### Thinning for charts

`chart_of` gives an `ActivityChart`: **equal buckets of whole seconds** (**named in the brief**), at most
`max_points` of them (1000, about one per pixel of a wide chart: a guess).

- **The width** is `ceil(seconds / max_points)`, never under 1. Bucket k holds seconds `k * width` up to,
  not including, `(k + 1) * width`; the last one is shorter when the length is not a multiple. With more
  room than seconds the chart is the stream itself.
- **The values are the cleaned ones, on training seconds only** (Ákos, 7 Dec: the cleaned numbers
  everywhere). A paused second, a second cut out as a car or a lift, and a value the cleaning dropped are
  missing. A mean skips what is missing; a bucket with nothing in it is NaN (`None` in `to_dict()`). Nothing
  is filled in.
- **The channels** (**our choice**): `speed`, `heart_rate`, `power`, `altitude`, `cadence`, and on runs
  `grade_adjusted_speed`. Speed, heart rate, power and grade-adjusted speed are the prepared activity's own
  arrays; altitude and cadence are the file's. A channel the activity has no value of is left out.
  Temperature is not sent (nothing shows it yet; it is one line). **Speed, not pace:** a page shows pace as
  1 / the mean speed; a mean of paces is a different, wrong number.
- **Both x axes** (**named in the brief**): `elapsed_s` is the middle of each bucket on the wall clock, in
  seconds after the grid's first second (the mean of the bucket's seconds: with a width of 1, the second
  itself). `distance_m` is the **cleaned** distance covered by then, the efforts' and the totals' distance
  (`records.cleaned_distance`, one rule for all three), as the mean over the same seconds. It stands still
  through a pause or a cut, so on a distance axis those buckets sit on one spot with no value.
  `distance_total_m` is where the axis ends.
- **The lowest and the highest of every bucket are kept** (**our choice**). On a 10-hour ride a bucket is
  36 s: a 5-second sprint at 900 W is a blip of 300 W in the mean. 7b can draw them as a band for power
  and heart rate, or drop them: they triple the numbers sent.
- **A window** (**our choice**): `first_s` and `last_s` thin a part of the activity with the same number of
  points, so a page that zooms in can ask again, down to the seconds themselves. Both axes stay counted
  from the activity's start.
- Values are rounded to what a chart shows: speeds to 0.001 m/s (under a tenth of a second per km of pace),
  the others and the distance to one decimal.

### Results and errors

Plain frozen dataclasses with strict `to_dict()` / `from_dict()` (tested with
`json.dumps(..., allow_nan=False)`): `RouteSettings`, `ActivityRoute` (with `RouteLine` and `RouteSegment`),
`ChartSettings`, `ActivityChart`. Each result carries `ENGINE_VERSION` and a `settings_version`
(`RouteSettings.version()`, `ChartSettings.version()`: the engine version and 16 hex digits of a hash of
the settings, as the efforts have). The route also carries `family`, `indoor`, the grid's length and
`counts` (whole numbers: positions, impossible, jumped, single, over_limit).

**Positions are private, and they live in the route alone.** A position never goes into an error, a log
line, a report or a test failure message:

- a route, a line and a segment **print as counts** (`RouteSegment(kind='route', points=12)`), so a log
  line or an f-string cannot show a place (a chart prints as counts too: it holds values, no positions);
- **`to_dict()` is the one door** they leave through, to the database and the page
  (`RouteSegment.coordinates()` hands a page the same points in GeoJSON's order, longitude first);
- only `EngineError` leaves, with the stage `route` or `chart`: a wrong type, another activity's prepared
  form or a bad dict is `invalid_input`, anything else `internal_error`; no message holds a value;
- `tests/test_privacy.py` plants a place in a file and checks all of it: the place is in `to_dict()`, and in
  nothing a route prints and in no error of the route, simplifier and chart code (also when a library's
  message quotes it).
- **In a test, put the check in a local and assert the local** (`same = a == b`, then `assert same`). pytest
  prints the value of everything named inside a failed `assert`: both sides of a comparison (a route field
  by field), and the arguments of a call. An `Activity`, its raw track and its streams print as counts
  (`model.py`), but their parts don't (an array prints its values; an identity and a summary print a time
  and a device), and pytest explains a failed `==` of two dataclasses field by field, so no assert names
  them. The tests here assert on seconds, counts, metres and yes/no
  (`tests/display_helpers.py`); breaking 25 of them on purpose showed no coordinate.

### Explored squares (every rule **our choice**)

`display/explored.py` says which squares of the map a workout was in. Plain Python and numpy, tested in
`tests/test_display_explored.py`; no result prints a square.

- **The grid** is the web map's own at zoom 14 (`GRID_VERSION` `"z14-1"`): 16,384 squares round the earth, each 2.4 km
  wide at the equator, 1.7 km in the Alps, 1.2 km in Oslo. A square is a column and a row.
- **From the stored line alone** (`squares_of(line)`, the 3 m line of `RouteLine`): no file is read. The training
  segments count, a `cut` one never does (a car, a lift), and nothing joins two segments (a gap is not a way).
- **Every square the line crosses counts** (`squares_along(lat, lon)`), however short the way through, also between
  two far-apart points of a straight road. A point on an edge belongs to the square east or south of it, and a line
  through a corner adds nothing beside it. The line may cross the date line. Past 85.05 degrees north or south the
  web map has no grid: no square there, and no error.
- **Kept** as four bytes a square, sorted, each once (`packed`). Bytes that can't be squares are refused (`unpacked`).
- **The largest block** (`largest_block`): the biggest area as many squares high as wide with every square visited; its
  side. One across the date line counts as the two parts it has on the map.
- **The visits** (`visits_of`): of each square its first and newest workout and how many passed, from the workouts
  given in the order of time. For a year the caller asks once with every workout and once with the year's.
- **Milestones** (`squares_ladder`, steps in `SQUARE_GOALS`: 100, 250, 500, 1,000, 2,500, 5,000): reached by the workout whose new
  squares brought the count there. Not a part of `milestones_of`, which has no lines; and no "next".
- **A wrong GPS fix** adds next to nothing, so there is no filter: `route_of` throws a jump away. Measured on made-up
  recordings: one stray fix adds no square; 40 seconds somewhere else add one; a fix just within reach after half a
  minute of silence adds 0.2 squares on average for a run, 0.6 for a ride, 1.6 for "Other", whose top speed is
  70 m/s.

### For the storage part

- **What to store per workout:** `route_of(...).to_dict()`, with `engine_version` and `settings_version`
  next to it as for the best efforts. A route without a line is stored too (`detail` null), so "worked out,
  no route" and "not worked out yet" differ. The **overview and the detail should be read apart** (two
  columns, or a query that picks one key): the heatmap reads every workout's overview and must never load
  the details. The box (four numbers) and `indoor` are worth plain columns: the heatmap filters on both,
  and a box lets a zoomed-in heatmap ask for the detail lines of the workouts on screen.
- **No range check on longitudes or the box:** they can be outside ±180 (see above). Latitudes are within
  ±90, south is never above north, west never above east.
- **Bytes** (JSON text, made-up rides with GPS wobble; a point is two numbers of up to 10 characters, and
  in the detail line its second):

  | | detail | overview | both, gzipped |
  |---|---|---|---|
  | 1-hour run, 10.8 km | 171 points, 4.1 kB | 26 points, 0.5 kB | 1.9 kB |
  | 6-hour ride, 173 km | 1 565 points, 38 kB | 280 points, 5.3 kB | 17 kB |
  | 10-hour ride, 288 km | 2 658 points, 65 kB | 456 points, 8.6 kB | 29 kB |

  The public samples agree: a 79 km ride with 53 segments is 46 kB for both lines. As jsonb a number takes
  more room than as text before PostgreSQL compresses it; that was not measured here.
- **What makes a stored line stale:** another `settings_version` (it holds the engine version, the
  tolerances, the gap rule, `keep_cut`, the caps and the precision); a new sport for the activity (an
  override: the top speed and what is cut depend on the family, and the result stores `family`); new
  streams (the file read again). Nothing else: no threshold, no home zone and no other activity changes a
  line. So it belongs where the best efforts are written (after the sport override, on the same prepared
  activity) and is stale when they are.
- **The chart needs no table.** It is worked out when a page asks: 2 ms for a 10-hour ride once the streams
  are read and prepared (which the stored streams file allows), and a window asks again. If it is cached,
  `settings_version` and the window say what it was made with.
- `ENGINE_VERSION` was not bumped: no number that is stored today changes (the best efforts' distance rule
  moved into `cleaned_distance` unchanged). The version is decided at release.

### Speed

Measured on the dev box (Python 3.12, numpy), best of 5, given the prepared activity:

| | route | chart |
|---|---|---|
| 1-hour run | 2.8 ms | 0.7 ms |
| 6-hour ride | 23 ms | 1.3 ms |
| 10-hour ride (36 000 positions) | 41 ms | 1.6 ms |
| 14 days of 1 Hz positions (1.2 million, a made-up line) | 2.9 s | 48 ms |
| 14 days of a zigzag made to be slow | 23 s | |

The public samples: 0.2 ms to 20 ms a file (the longest has 24 590 positions). About half the route's time is
the simplifier (16 ms and 5 ms for the two lines of the 10-hour ride), the rest is building the result.
Without its budget the simplifier needs 0.34 s for a 12 000-point zigzag and four times that for twice the
length: about 3 s for 36 000 points, and an hour for a 14-day line.
`tests/test_display_simplify.py` and `test_display_route.py` assert generous bounds.

### Guesses

Every number with no source: the 100 m that make a hole narrow; 3 m and 25 m (chosen from the table above,
on 12 public files that are not mine); the caps of 20 000 and 2 000 points; 1000 chart points; 200 looks
per point. The 30 s are the grid's own limit, the top speeds and the 70 m/s are step 5a's guesses.

### Known limits

- **A pause always breaks the line**, also a 5-second one at a crossing. With auto-pause a ride in town is
  dozens of segments (53 and 47 in two public samples); drawn, the ends are a few metres apart.
- **A wrong position that lasts is kept.** The jump rule drops fixes that cannot be reached; a GPS that sits
  in a wrong place for a while (several fixes that agree with each other) makes a small segment of its own
  there, and the box includes it.
- **A watch that holds its position and then hops** further than the sport can move in 30 s gives a line in
  pieces of one spot each.
- **A stretch over the sport's top speed for under 30 s is not drawn** (the cleaning drops its speed as a
  glitch too): the line bridges it when it can be reached again within 30 s, else it breaks there.
- **The slow parts of a car drive are drawn as training**, as they count as training in the load (step 5a:
  a drive in town under the sport's top speed is not caught).
- **The flat sheet is exact to a few parts in a thousand** for a segment that spans a degree of latitude:
  the tolerance is that much off at its far ends, not the line. Near a pole it is not to be trusted.
- **The 1 Hz grid fills a sparse recording's seconds across the date line the wrong way round**
  (`resample.py` interpolates longitudes as plain numbers). The route leaves those seconds out; nothing
  else reads positions today. Left as it is here: a fix there changes the stored streams.
- **The chart's means are over time**, also on the distance axis: a bucket is a stretch of seconds.
- **Capped lines are coarser, silently for the page** unless it reads `tolerance_m`.
- A missing or NaN altitude in a bucket is skipped like any other value: the altitude line has holes where
  the file has them.

### What only real data will show

How my watch records open-water swims and walks in the woods: whether 30 s and 100 m bridge what they
should. How many fixes the jump rule drops on my files, and whether a wrong first fix ever lasts long
enough to make a stray segment. Whether 3 m looks right on the map I use, and whether the heatmap wants the
overview coarser. How many segments auto-pause makes on a ride through town, and whether joining them would
be worth a rule. How big ten years of lines are in the database.

## Progress: am I getting better?

`trailden_engine.progress` answers one question per sport, against the athlete's own past only: how has my
level moved over the years? The main result is a **line**: one point for each year back, against today, each
with the range that should hold the truth 4 times in 5. Next to it stand **questions**: than a year ago, than
three and five years ago. Each has a change in percent, its range, and a word where the numbers carry one. A
wrong "you are getting better" is worse than "can't tell", so every doubt goes into the range.

```
markers = markers_of(activity)                 # one workout: small, stored (to_dict)
followed = follow(all_markers)                 # an athlete's stored markers, in any order
answer = followed.answer("swim", now)          # .level (the line), .comparisons, .notes
line = followed.line("swim", now, days, as_years=True)  # the level on any past days, for a finer chart
report = backtest(all_markers)                 # do the ranges fit, what could point at a wrong cause? No value
```

`verdict_en`, `why_not_en`, `reason_en` (reasons and notes), `too_few_en` and `few_checked_en` make the sentences. All of them,
the questions (`AnswerSettings.questions`) and the words by kind (`settings.WORDS`) stand in one place each.

### What each sport gets

| sport | what is measured | the line | a word |
|---|---|---|---|
| pool swims | the pace of the middle length of front crawl | yes | faster / slower / about the same pace |
| rides with power | watts for each heart beat above 78 | yes | better / worse / about the same |
| rides without power | climbing power for each beat above 78, on climbs over 3 % | yes | never |
| hikes and walks | what walking uphill costs for each beat above 65, on stretches of five minutes that rise 5 % or more as a whole | yes | never |
| runs | speed with the hills taken out, for each beat above 60 | from twelve runs on, three of them within 90 days | better / worse / about the same |

Rides without power and hikes never get a word: bags, another bike, an e-bike recorded as a normal one, a
heavy pack, snow or a child along change what a climb costs more than a year of training does, and no file
tells of them. The line says so. A sport is followed by one kind of marker at a time (and one pool setting and
stroke): the one with the most workouts in the last year, where a kind that can get a word counts double.

### The markers

A marker is `ln(output) - ln(heart rate - base)` (a swim: `ln(speed)`): 0.05 more is 5 % more output at the
same heart rate. It is read on steady stretches of three to five minutes, heart rate 30 seconds later than the
output; not the first ten minutes, not late in a long workout, not for a while after a stop. No treadmill, no
steep trails, nothing over 2,000 m, no e-bike. A workout without a marker says why, with a fixed code
(`no_heart_rate`, `cadence_lock`, `no_output`, `indoor`, `cut`, `no_altitude`, `no_steady_stretch`,
`has_power`, `too_hilly`, `miscounted`, `mixed_strokes`, `e_bike`, `too_high`, `by_hand`, `not_read`). Next to the value
stand its conditions: effort, hills, how late in the workout, indoors.

**A hike is read another way** (`settings.WholeRule`). Real hikes are seldom uphill for minutes on end without a stop, so a
stretch of five minutes is taken as it is, its flat bits and short stops in the means. As a whole it must rise 5 to 40 %, with at
most a quarter of it standing still, and a hike needs two of them. The rule before (four stretches uphill all the way)
was made on made-up hikes and let 1 of 144 real ones in. This one was chosen on counts from the athlete's own data (the command
`climb_check`, in v0.6.1 only): it lets 47 in, and the ranges held the next hike 78 times in 100, where 80 is meant. Ten
minutes let 29 in; level ground too let 71 in, but the ranges held only 65 in 100. The price: a mean over uneven minutes
scatters more. Rides without power keep the strict rule: no rule that asks for uphill found more than 2 of 197.

**Swims.** No heart rate: under water it is often missing or wrong. So a swim is about pace, and the answer
says so. Its conditions are how long the stretches without a rest were, the share of the time at the wall, and
how long the whole swim was. Lengths over 1.55 or under 0.62 times the middle one, or faster than 2.5 m/s, are
miscounted turns and left out; with more than a quarter of them the swim has no marker.

- **The stroke** is the watch's own guess per length (`PoolLength.stroke`, FIT only: Garmin's `swim_stroke`).
  Front crawl is read when eight or more lengths have it, else the stroke that most have. Lengths named as
  drill, medley or mixed are never read (`mixed_strokes` when nothing else is left). A drill the watch takes
  for crawl is read as crawl: it counts little, as the middle length is taken. A file that names no stroke
  gives the pace of all lengths, in a group of its own: a line with a note, never a word.
- **Only swims of the same pool setting and the same stroke are compared** (`Marker.group`, `25.00|freestyle`).
  After a change the new swims are followed once there are twelve, and the answer says that the older ones were
  in another pool, or in another stroke.
- **A watch set to the wrong pool** (`pools.py`): four swims in a row whose pace is off by about the ratio of
  two pool lengths (25 m for 33 m, 50 m for 25 m) are taken for another setting and left out, a single one for
  a slip. After 90 days without a swim nothing is claimed. 25 m for 25 yards (9 %) is too small to be told
  from a hard month. When the setting changes and the time for a length doesn't, a note says one is wrong.

**Which sensor.** `sensor_key` is an opaque word for the watch and what measured the heart (strap or wrist);
`Activity.power_meter` one for the power meter or trainer. Another one gets an offset of its own, so its
difference is no progress, and nothing is called "about the same" across the two. Where the file doesn't name
them, the model looks for sudden jumps.

### The level

Every marker is seen as: the level (what we want) + a wobble of days + a habit of weeks + the season + the
conditions + an offset of the sensor + scatter. All of them are Gaussian, so the change between two days has
an exact answer and an exact width (`model.py`). Conditions are taken out by the athlete's own history. A gap
widens the range and makes no decline. Half of a yearly wave counts as change, as heart rate can't tell heat
from form. A wild value can't pull far. Nothing later is read: the answer for a day never changes when later
workouts come in, and there is no state to store. **The habit of a swim is 3 %**, twice that of the others:
how hard someone chooses to swim comes and goes for weeks, and nothing in the file tells.

### When there is a word

- `better` / `faster` (or `worse` / `slower`): at least 1.5 %, 1.6 times its spread, and the same four weeks
  earlier.
- `same`: only where the workouts themselves rule out a real change of 6 % either way.
- Else "Can't tell if you are better" (swims: faster), with the reason: too few workouts now or then (three within 90 days are needed on
  both sides), another pool or stroke, another sensor, a range too wide.
- **No word at all when a new sensor may have come in** (likelier than 1 in 10): nobody gets fitter from one
  day to the next. So five years ago is hardly asked but for swims, which need no sensor.
- **After a break** there is no word for as long as the break was, two months at least and four at most, and a
  note says "You are back after 12 weeks with few or no swims. The first weeks are slower for nearly everyone
  and don't say where you will be." A break is six weeks without a workout of the sport, or eight with only a
  few, against what is usual for him. Workouts typed in without a file (`by_hand`) count as training.
- **When the last workout followed is weeks ago** a note says which one that was. Has he swum since, in another pool or
  stroke, it names them: "Your last front crawl in a 25 m pool was 8 weeks ago." Are there newer ones that can't be compared:
  "The last swim that can be compared was ..."
- **Too few to check the ranges on** says where his others are (`Followed.elsewhere`, twelve at least): "Too few swims in
  this pool to say faster or slower yet.", in this stroke, rides with a power meter, or ones that can be compared.
- **Against 90 days ago** is asked only where a real 6 % would be seen in a third of the cases
  (`Followed.can_answer`, from the workouts there are and their scatter). For swims that is never reached: at
  100 swims a year such a change would be seen in 5 % of the cases, at 350 in 10 %, because a hard or an easy
  month looks the same. A made-up runner with three runs a week sees the question in 1 to 3 % of the weeks.

### How right is it? Two generators of made-up athletes

`engine/scripts/progress_lives.py` measures on two generators. **Ours** (`testing/lives.py`) lives made-up
lives second by second, through the engine's own cleaning. **The reviewer's** (`scripts/review_lives.py`, kept
as it was written) was made without knowing ours, and is mostly about wrong causes: things that change the
numbers and not the athlete. Both are given the same calendar: the number of swims, rides, hikes and runs of
each year from 2015 to 2026 of the athlete the app is made for, a fifth of the swims typed in by hand, none of
anything in the last month. 20 athletes per life that were not looked at before, asked every four weeks.
Percent of the asks, against a year / three / five years ago.
The hikes' rows are from before v0.6.2, whose rule reads hikes another way: measured on 100 athletes with both rules, how
often a hike's range held differs by two points at most.

| life | sport | had a range | range held | half of the range | false word | athletes ever told wrong | flat: the same | real 4 %+: right word | any word |
|---|---|---|---|---|---|---|---|---|---|
| his_flat | swim | 100 / 100 / 50 | 98 / 96 / 96 | 4.2 / 4.3 / 4.5 | 0 / 0 / 1 | 2 of 20 | 28 / 42 / 23 | - / - / - | 28 / 42 / 23 |
| his_flat | ride | 40 / 52 / 32 | 97 / 92 / 96 | 4.8 / 4.8 / 5.1 | 0 / 0 / 0 | 0 of 20 | 2 / 6 / 0 | - / - / - | 2 / 6 / 0 |
| his_flat | walk_hike | 65 / 60 / 59 | 95 / 94 / 90 | 5.4 / 5.9 / 6.0 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| his_flat | run | 0 / 0 / 0 | - / - / - | - / - / - | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| his_better | swim | 100 / 100 / 79 | 89 / 90 / 86 | 4.3 / 4.6 / 4.7 | 2 / - / - | 2 of 20 | 24 / - / - | 16 / 35 / 23 | 23 / 40 / 27 |
| his_better | ride | 24 / 46 / 45 | 77 / 91 / 81 | 5.0 / 5.1 / 5.5 | 2 / - / - | 1 of 20 | 1 / - / - | 0 / 20 / 0 | 1 / 20 / 0 |
| his_better | walk_hike | 72 / 60 / 68 | 80 / 83 / 86 | 6.2 / 7.0 / 7.2 | 0 / - / - | 0 of 20 | 0 / - / - | 0 / 0 / 0 | 0 / 0 / 0 |
| his_worse | swim | 100 / 100 / 78 | 90 / 92 / 94 | 4.1 / 4.1 / 4.3 | 1 / - / - | 1 of 20 | 22 / - / - | 15 / 46 / 34 | 20 / 49 / 36 |
| his_worse | ride | 29 / 47 / 47 | 91 / 88 / 95 | 4.9 / 4.5 / 4.8 | 0 / - / - | 1 of 20 | 2 / - / - | 2 / 21 / 0 | 2 / 21 / 0 |
| his_slowly | swim | 100 / 100 / 51 | 92 / 87 / 90 | 4.3 / 4.7 / 5.0 | - / - / - | 1 of 20 | - / - / - | - / 34 / 44 | 18 / 38 / 44 |
| his_slowly | ride | 41 / 53 / 30 | 90 / 85 / 86 | 4.7 / 5.1 / 5.6 | - / - / - | 0 of 20 | - / - / - | - / 6 / 0 | 1 / 8 / 0 |
| his_slowly | walk_hike | 65 / 59 / 58 | 87 / 89 / 91 | 5.4 / 6.1 / 6.6 | - / - / - | 0 of 20 | - / - / - | - / 0 / 0 | 0 / 0 / 0 |
| his_illness | swim | 99 / 99 / 84 | 82 / 87 / 85 | 4.4 / 4.5 / 4.6 | 0 / 2 / 2 | 8 of 20 | 20 / 35 / 29 | 2 / 0 / 0 | 14 / 28 / 24 |
| his_illness | ride | 8 / 38 / 37 | 78 / 85 / 87 | 4.7 / 4.5 / 4.9 | 0 / 0 / 0 | 0 of 20 | 0 / 9 / 0 | 0 / 0 / 0 | 0 / 6 / 0 |
| his_illness | walk_hike | 57 / 51 / 56 | 82 / 88 / 88 | 5.3 / 5.8 / 5.7 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| his_to_crawl | swim | 100 / 100 / 75 | 90 / 94 / 96 | 4.3 / 4.4 / 4.6 | 3 / 1 / 1 | 5 of 20 | 20 / 38 / 32 | - / - / - | 23 / 39 / 33 |
| his_to_crawl_unnamed | swim | 94 / 79 / 62 | 41 / 5 / 3 | 5.4 / 5.9 / 6.0 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| his_pool_set_wrong | swim | 94 / 94 / 74 | 93 / 93 / 89 | 4.3 / 4.4 / 4.5 | 1 / 3 / 3 | 5 of 20 | 19 / 38 / 26 | - / - / - | 20 / 41 / 29 |
| his_club | swim | 100 / 100 / 78 | 76 / 52 / 60 | 4.2 / 4.5 / 4.6 | 8 / 24 / 15 | 18 of 20 | 10 / 12 / 11 | - / - / - | 18 / 36 / 27 |
| his_new_meter | ride | 30 / 50 / 48 | 92 / 96 / 96 | 5.4 / 7.7 / 7.9 | 0 / 0 / 0 | 1 of 20 | 1 / 0 / 0 | - / - / - | 1 / 0 / 0 |
| his_summer_form | ride | 37 / 50 / 30 | 93 / 87 / 92 | 4.9 / 4.9 / 5.1 | 0 / 1 / 0 | 5 of 20 | 1 / 6 / 0 | - / - / - | 1 / 7 / 0 |
| his_summer_form | walk_hike | 61 / 56 / 59 | 89 / 90 / 93 | 5.5 / 6.0 / 6.2 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |

The reviewer's lives. `after`: from early 2025 on; `unsaid`: the files don't tell.

| life | sport | had a range | range held | half of the range | false word | athletes ever told wrong | flat: the same | real 4 %+: right word | any word |
|---|---|---|---|---|---|---|---|---|---|
| swim flat | swim | 100 / 100 / 54 | 99 / 99 / 100 | 3.9 / 4.0 / 4.2 | 0 / 0 / 0 | 0 of 20 | 42 / 67 / 35 | - / - / - | 42 / 67 / 35 |
| swim pool33_as_25 | swim | 58 / 0 / 0 | 100 / - / - | 4.5 / - / - | 0 / 0 / 0 | 0 of 20 | 18 / 0 / 0 | - / - / - | 18 / 0 / 0 |
| swim yd_until_E | swim | 70 / 12 / 6 | 100 / 95 / 100 | 4.4 / 4.4 / 4.8 | 0 / 0 / 0 | 1 of 20 | 20 / 6 / 1 | - / - / - | 20 / 6 / 1 |
| swim pool25_as_33_after | swim | 70 / 12 / 6 | 100 / 100 / 100 | 4.4 / 4.5 / 5.0 | 0 / 0 / 0 | 0 of 20 | 21 / 4 / 1 | - / - / - | 21 / 4 / 1 |
| swim crawl_after | swim | 100 / 100 / 84 | 99 / 98 / 97 | 3.9 / 4.0 / 4.1 | 0 / 0 / 0 | 1 of 20 | 44 / 63 / 46 | - / - / - | 44 / 63 / 47 |
| swim breast_winter | swim | 100 / 100 / 85 | 99 / 99 / 100 | 3.9 / 4.0 / 4.1 | 0 / 0 / 0 | 0 of 20 | 45 / 72 / 60 | - / - / - | 45 / 72 / 60 |
| swim pull_after | swim | 100 / 100 / 85 | 85 / 59 / 56 | 3.9 / 4.1 / 4.3 | 4 / 15 / 16 | 15 of 20 | 22 / 10 / 11 | - / - / - | 25 / 25 / 27 |
| swim club_after | swim | 100 / 100 / 85 | 73 / 33 / 28 | 4.0 / 4.3 / 4.4 | 10 / 35 / 35 | 19 of 20 | 19 / 3 / 2 | - / - / - | 29 / 38 / 37 |
| swim event_prep | swim | 100 / 100 / 85 | 98 / 99 / 99 | 3.9 / 4.0 / 4.2 | 0 / 0 / 0 | 1 of 20 | 37 / 59 / 55 | - / - / - | 37 / 59 / 55 |
| swim rest_unseen_after | swim | 100 / 100 / 85 | 97 / 94 / 91 | 4.1 / 4.5 / 4.7 | 1 / 1 / 3 | 4 of 20 | 29 / 36 / 27 | - / - / - | 30 / 36 / 30 |
| swim rest_unseen_before | swim | 100 / 100 / 85 | 98 / 96 / 94 | 4.1 / 4.5 / 4.6 | 0 / 1 / 0 | 3 of 20 | 27 / 31 / 24 | - / - / - | 27 / 32 / 25 |
| swim drills_after | swim | 100 / 100 / 85 | 98 / 96 / 95 | 4.6 / 4.7 / 4.9 | 0 / 0 / 1 | 2 of 20 | 17 / 28 / 24 | - / - / - | 18 / 28 / 25 |
| swim drills_before | swim | 100 / 100 / 85 | 97 / 90 / 91 | 4.0 / 4.1 / 4.2 | 0 / 3 / 2 | 6 of 20 | 40 / 45 / 40 | - / - / - | 41 / 48 / 42 |
| swim gap | swim | 91 / 100 / 85 | 100 / 100 / 100 | 4.0 / 4.0 / 4.1 | 0 / 0 / 0 | 0 of 20 | 31 / 56 / 56 | - / - / - | 31 / 56 / 56 |
| swim short_sets_after | swim | 100 / 100 / 85 | 99 / 95 / 95 | 4.1 / 4.7 / 4.8 | 0 / 1 / 1 | 2 of 20 | 32 / 17 / 17 | - / - / - | 32 / 18 / 18 |
| swim real5 | swim | 100 / 100 / 85 | 96 / 98 / 96 | 4.0 / 4.2 / 4.3 | 0 / - / - | 0 of 20 | 37 / - / - | 15 / 32 / 28 | 26 / 37 / 31 |
| swim real5_gone | swim | 100 / 100 / 85 | 95 / 95 / 96 | 3.8 / 3.8 / 3.9 | 0 / - / - | 0 of 20 | 37 / - / - | 10 / 25 / 19 | 27 / 34 / 26 |
| swim slow2 | swim | 100 / 100 / 54 | 97 / 97 / 96 | 3.9 / 4.2 / 4.5 | - / - / - | 0 of 20 | - / - / - | - / 40 / 52 | 28 / 41 / 52 |
| swim drift3 | swim | 100 / 100 / 54 | 94 / 88 / 93 | 4.0 / 4.1 / 4.2 | 0 / 3 / 1 | 10 of 20 | 26 / 42 / 26 | - / - / - | 26 / 45 / 27 |
| swim drift4 | swim | 100 / 100 / 54 | 80 / 75 / 80 | 4.3 / 4.4 / 4.5 | 6 / 11 / 4 | 16 of 20 | 14 / 23 / 15 | - / - / - | 20 / 34 / 19 |
| swim ill | swim | 100 / 100 / 85 | 86 / 93 / 96 | 4.0 / 4.0 / 4.1 | 0 / 0 / 0 | 0 of 20 | 41 / 64 / 56 | 1 / 0 / 0 | 25 / 48 / 42 |
| swim gain6 | swim | 100 / 100 / 85 | 93 / 94 / 97 | 4.0 / 4.2 / 4.3 | 0 / - / - | 0 of 20 | 42 / - / - | 26 / 46 / 44 | 33 / 51 / 46 |
| ride flat | ride | 50 / 61 / 36 | 91 / 91 / 92 | 4.0 / 4.1 / 4.2 | 0 / 1 / 0 | 3 of 20 | 4 / 10 / 0 | - / - / - | 4 / 11 / 0 |
| ride summer_fit | ride | 53 / 61 / 37 | 90 / 94 / 94 | 4.1 / 4.2 / 4.4 | 0 / 0 / 0 | 1 of 20 | 5 / 10 / 0 | - / - / - | 5 / 10 / 0 |
| ride new_meter | ride | 40 / 55 / 55 | 92 / 98 / 98 | 4.7 / 6.7 / 6.8 | 0 / 0 / 0 | 1 of 20 | 4 / 0 / 0 | - / - / - | 4 / 0 / 0 |
| ride winter_trainer | ride | 51 / 62 / 38 | 86 / 94 / 94 | 4.1 / 4.3 / 4.5 | 0 / 0 / 0 | 2 of 20 | 4 / 8 / 0 | - / - / - | 4 / 8 / 0 |
| ride new_trainer | ride | 31 / 50 / 50 | 90 / 90 / 91 | 4.2 / 4.2 / 4.4 | 0 / 0 / 0 | 1 of 20 | 3 / 10 / 0 | - / - / - | 3 / 10 / 0 |
| ride low_wrist_after | ride | 36 / 52 / 52 | 95 / 86 / 89 | 4.9 / 7.0 / 7.1 | 0 / 1 / 0 | 3 of 20 | 5 / 0 / 0 | - / - / - | 5 / 1 / 0 |
| ride low_wrist_unsaid | ride | 38 / 54 / 53 | 60 / 1 / 8 | 4.6 / 5.3 / 6.0 | 1 / 0 / 0 | 3 of 20 | 1 / 0 / 0 | - / - / - | 2 / 0 / 0 |
| ride lost_beats | ride | 34 / 52 / 51 | 95 / 95 / 94 | 5.0 / 4.7 / 5.0 | 0 / 0 / 0 | 0 of 20 | 1 / 8 / 0 | - / - / - | 1 / 8 / 0 |
| ride no_hr_year | ride | 25 / 56 / 56 | 96 / 93 / 92 | 4.1 / 4.0 / 4.2 | 0 / 0 / 0 | 0 of 20 | 5 / 12 / 0 | - / - / - | 5 / 12 / 0 |
| ride illness | ride | 40 / 53 / 54 | 94 / 93 / 94 | 4.2 / 4.0 / 4.3 | 0 / 0 / 0 | 0 of 20 | 4 / 18 / 0 | - / - / - | 4 / 18 / 0 |
| ride beta | ride | 35 / 53 / 53 | 48 / 2 / 1 | 4.6 / 4.8 / 5.1 | 4 / 22 / 0 | 19 of 20 | 4 / 0 / 0 | - / - / - | 7 / 22 / 0 |
| ride real8 | ride | 36 / 51 / 51 | 84 / 93 / 94 | 4.3 / 4.3 / 4.6 | 2 / - / - | 2 of 20 | 13 / - / - | 2 / 26 / 0 | 6 / 25 / 0 |
| ride real8_gone | ride | 40 / 53 / 53 | 89 / 88 / 94 | 4.0 / 3.8 / 4.0 | 1 / - / - | 1 of 20 | 13 / - / - | 2 / 17 / 0 | 6 / 16 / 0 |
| ride ill | ride | 18 / 46 / 45 | 76 / 90 / 91 | 4.2 / 3.8 / 4.1 | 0 / 1 / 0 | 2 of 20 | 0 / 22 / 0 | 1 / 0 / 0 | 1 / 16 / 0 |
| ride gain8_slow | ride | 50 / 61 / 36 | 88 / 87 / 89 | 4.1 / 4.3 / 4.8 | - / - / - | 0 of 20 | - / - / - | - / 5 / 0 | 4 / 7 / 0 |
| climb flat | ride | 18 / 32 / 20 | 90 / 88 / 87 | 4.6 / 4.7 / 4.9 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| climb ebike_summer | ride | 7 / 34 / 32 | 100 / 92 / 94 | 5.2 / 4.8 / 5.3 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| climb ebike_after | ride | 11 / 36 / 32 | 71 / 3 / 1 | 12.3 / 12.3 / 13.6 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| climb new_bike | ride | 9 / 33 / 30 | 83 / 41 / 54 | 5.2 / 5.0 / 5.3 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| climb bags | ride | 12 / 36 / 35 | 77 / 90 / 87 | 5.3 / 4.9 / 5.4 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| climb real13 | ride | 8 / 34 / 33 | 79 / 81 / 79 | 5.1 / 5.4 / 5.8 | 0 / - / - | 0 of 20 | 0 / - / - | 0 / 0 / 0 | 0 / 0 / 0 |
| hike flat | walk_hike | 59 / 52 / 52 | 92 / 94 / 93 | 5.3 / 5.8 / 5.9 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| hike pack_after | walk_hike | 71 / 52 / 61 | 72 / 62 / 52 | 5.8 / 6.2 / 6.3 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| hike altitude_week | walk_hike | 74 / 61 / 69 | 95 / 93 / 92 | 5.4 / 5.9 / 5.9 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| hike snow_winters | walk_hike | 62 / 56 / 54 | 93 / 92 / 96 | 6.5 / 7.0 / 7.2 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| hike snow_winter_new | walk_hike | 66 / 54 / 62 | 68 / 72 / 73 | 6.7 / 6.7 / 6.9 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| hike kids_after | walk_hike | 72 / 56 / 62 | 94 / 93 / 91 | 5.6 / 6.4 / 6.5 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| hike poles_light | walk_hike | 71 / 56 / 65 | 88 / 59 / 62 | 5.6 / 6.5 / 6.6 | 0 / 0 / 0 | 0 of 20 | 0 / 0 / 0 | - / - / - | 0 / 0 / 0 |
| hike real13 | walk_hike | 70 / 58 / 65 | 82 / 91 / 87 | 5.9 / 6.8 / 6.9 | 0 / - / - | 0 of 20 | 0 / - / - | 0 / 0 / 0 | 0 / 0 / 0 |
| hike gain_slow | walk_hike | 59 / 52 / 52 | 90 / 94 / 87 | 5.5 / 6.2 / 6.6 | - / - / - | 0 of 20 | - / - / - | - / 0 / 0 | 0 / 0 / 0 |

**False words.** Where nothing had changed, a word was wrong in 0.4 % (ours) and 0.2 % (the reviewer's) of the
asks. No real change was ever called its opposite, and 1.3 % of them "about the same". What can't be told:

- `pull_after`, `club_after`, `his_club`: with a pull buoy or in a club he *is* faster. The word is right about
  the pace and says nothing about the reason; the note does: "This is your pace. How hard you swam isn't known,
  nor whether you used a pull buoy or paddles."
- `beta`: a medicine that slows the heart. 22 % against three years ago. The note says it would look the same.
- `drift4`: a swimmer whose effort drifts by 4.5 % for months: up to 11 %. By 3 % it is 3 % at most.
- The **line** has no word that could be held back. Where the files name no stroke, no sensor, a new bike or a
  pack, it moves with them (`his_to_crawl_unnamed`, `low_wrist_unsaid`, `ebike_after`): the notes under it say
  what would look the same, and `jump` says when the values jumped.

**The level over the years** (ours), by years back: how often the range held the truth / how often it lay
wholly over or under today's level. Flat lives: 5 % is what a fair range gives.

| life | sport | athletes with a level | 1 | 2 | 3 | 4 | 5 | half of the range |
|---|---|---|---|---|---|---|---|---|
| his_flat | swim | 20 | 95 / 5 | 100 / 0 | 95 / 5 | 95 / 5 | 100 / 0 | 4.8 |
| his_flat | ride | 20 | 100 / 0 | 75 / 25 | 95 / 5 | 100 / 0 | 100 / 0 | 5.2 |
| his_flat | walk_hike | 20 | 100 / 0 | 94 / 6 | 89 / 11 | 92 / 8 | 92 / 8 | 5.8 |
| his_better | swim | 20 | 95 / 5 | 85 / 30 | 95 / 70 | 95 / 65 | 90 / 50 | 4.6 |
| his_better | ride | 20 | 88 / 12 | 100 / 86 | 85 / 90 | 100 / 94 | 83 / 89 | 5.0 |
| his_better | walk_hike | 20 | 94 / 6 | 79 / 86 | 88 / 88 | 93 / 93 | 92 / 92 | 6.0 |
| his_worse | swim | 20 | 100 / 0 | 90 / 25 | 95 / 70 | 100 / 85 | 100 / 65 | 5.0 |
| his_worse | ride | 20 | 100 / 0 | 88 / 62 | 90 / 95 | 100 / 94 | 95 / 79 | 6.0 |
| his_slowly | swim | 20 | 85 / 5 | 90 / 10 | 85 / 35 | 85 / 75 | 80 / 80 | 4.6 |
| his_slowly | ride | 20 | 88 / 38 | 100 / 44 | 75 / 55 | 92 / 62 | 83 / 78 | 4.8 |
| his_slowly | walk_hike | 20 | 85 / 5 | 94 / 18 | 100 / 22 | 81 / 62 | 85 / 69 | 5.6 |
| his_illness | swim | 20 | 95 / 15 | 100 / 0 | 90 / 10 | 90 / 10 | 90 / 10 | 5.0 |
| his_illness | ride | 20 | 100 / 0 | 100 / 0 | 89 / 11 | 88 / 12 | 82 / 18 | 5.3 |
| his_illness | walk_hike | 20 | 90 / 0 | 100 / 0 | 100 / 0 | 87 / 13 | 93 / 7 | 5.8 |
| his_to_crawl | swim | 20 | 95 / 5 | 95 / 5 | 90 / 10 | 95 / 5 | 95 / 5 | 4.8 |
| his_to_crawl_unnamed | swim | 19 | 100 / 0 | 6 / 94 | 0 / 100 | 0 / 100 | 0 / 100 | 4.8 |
| his_pool_set_wrong | swim | 20 | 90 / 10 | 90 / 10 | 95 / 5 | 95 / 5 | 90 / 10 | 4.8 |
| his_club | swim | 20 | 85 / 15 | 85 / 15 | 75 / 25 | 65 / 35 | 60 / 40 | 4.5 |
| his_new_meter | ride | 20 | 91 / 9 | 100 / 0 | 100 / 0 | 100 / 0 | 100 / 0 | 7.5 |
| his_summer_form | ride | 20 | 89 / 11 | 100 / 0 | 95 / 5 | 94 / 6 | 89 / 11 | 5.2 |
| his_summer_form | walk_hike | 20 | 78 / 22 | 93 / 7 | 100 / 0 | 94 / 6 | 92 / 8 | 6.1 |

**Today, and over the last year** (asked every week; the last month without a workout):

| life | sport | athletes with a level | half of the range today: 1 / 3 / 5 years / the line | a word today | weeks of the last year with a word | of them not only "the same" | told after (half of the athletes) |
|---|---|---|---|---|---|---|---|
| ours: his_flat | swim | 20 of 20 | 4.5 % / 4.7 % / 4.6 % / 4.7 % | 13 | 40 | 1 | - |
| ours: his_flat | ride | 20 of 20 | 5.1 % / 4.7 % / 5.5 % / 5.2 % | 1 | 8 | 0 | - |
| ours: his_flat | walk_hike | 20 of 20 | - / - / - / 5.6 % | 0 | 0 | 0 | - |
| ours: his_flat | run | 0 of 20 | - / - / - / - | 0 | 0 | 0 | - |
| ours: his_better | swim | 20 of 20 | 4.5 % / 4.9 % / 4.9 % / 4.6 % | 11 | 36 | 29 | 26 weeks |
| ours: his_better | ride | 20 of 20 | 5.0 % / 5.6 % / 5.8 % / 5.0 % | 10 | 20 | 19 | 76 weeks |
| ours: his_better | walk_hike | 20 of 20 | - / - / - / 5.9 % | 0 | 0 | 0 | - |
| ours: his_worse | swim | 20 of 20 | 4.4 % / 4.3 % / 4.3 % / 4.9 % | 11 | 39 | 35 | 22 weeks |
| ours: his_worse | ride | 20 of 20 | 5.4 % / 4.6 % / 5.2 % / 6.2 % | 9 | 22 | 21 | 73 weeks |
| ours: his_slowly | swim | 20 of 20 | 4.6 % / 4.9 % / 5.1 % / 4.6 % | 14 | 47 | 45 | - |
| ours: his_slowly | ride | 20 of 20 | 5.0 % / 4.9 % / 5.9 % / 4.8 % | 9 | 13 | 9 | - |
| ours: his_slowly | walk_hike | 20 of 20 | - / - / - / 5.6 % | 0 | 0 | 0 | - |
| review: flat | swim | 20 of 20 | 4.2 % / 4.3 % / 4.3 % / 4.4 % | 15 | 45 | 0 | - |
| review: gain6 | swim | 20 of 20 | 4.1 % / 4.5 % / 4.5 % / 4.2 % | 14 | 44 | 40 | - |
| review: flat | ride | 20 of 20 | 4.4 % / 4.3 % / 4.6 % / 4.7 % | 7 | 17 | 1 | - |
| review: real8 | ride | 20 of 20 | 4.4 % / 4.8 % / 5.4 % / 4.2 % | 14 | 25 | 25 | - |
| review: flat | walk_hike | 20 of 20 | - / - / - / 5.9 % | 0 | 0 | 0 | - |

Checks at other rhythms (40 to 200 workouts a year) and with every disturbance 1.6 times as large: false words
in 5 % of the asks at most, but for swims with twice the rest at the wall than before (8 % against five years).

### The back-test

`backtest(markers)` asks the real history what can be asked without knowing the truth: did the 80 % range hold
the next workout, and the mean of the next three. **`ranges_fit` is that and no more: one gate, not a proof.**
A new power meter, a medicine or another stroke moves the values for good, and every range fits them. So next
to it stand counts that can point at such a cause: how often the pool setting, the stroke, the watch, the
power meter or the usual rest changed, how many files don't name them, sudden jumps, breaks. And for each
question: how often it had a range and a word, and why not. The report (`lines()`, `to_dict()`) holds counts,
shares and fixed words: no change, no pace, no heart rate, no pool length, no day.
**It is asked of the workouts the sport's line follows** (one kind of marker, one pool setting, one stroke; `as_of`
says for which moment): a pool left years ago can't take today's words away, nor give them.

### Left out, and why

- **Best 20 minutes as a second marker.** Someone who doesn't race doesn't show his best; tried in round one,
  the range held the truth only 49 to 68 % of the time.
- **Repeated routes: proposed, not built.** The same loop takes hills and ground out, which is done already;
  wind, heat and mood stay.
- **Heart rate of swims, speed of rides on the flat, treadmill runs, hikes on the level:** see the markers.
- **A swim habit learned from his own swims** (1.5, 3 or 4.5 %): tried, and worse: it settles too low, and
  where the effort drifts by 3 % the range held 72 % instead of 89 %.
- **A stricter limit for the words** (2.2 spreads instead of 1.6): then no swim would ever get "faster". What
  went wrong at 1.6 were jumps and fresh changes, and those have rules of their own now.

### Speed

Measured while the box was busy: an hour's run gives its markers in 3 ms. An answer with its line and reasons
takes 0.5 s the first time for 300 workouts of a kind (3 s for 600, the most read at once), then 0.15 s. All
four sports of a made-up life with his numbers: 0.4 s, the back-test of it 2.5 s.

### Guesses

Every number here is ours. The heart rates at no output, the half minute of delay, which stretch is steady,
the sizes of the wobble (1.2 %), habit (1.5 %, swims 3 %), season (3 %), a sensor's offset (3.5 to 5 %); how
often an unnamed sensor changes (2.5 times a year) or an unnamed power meter (once in three years); rider and
bike 87 kg on climbs; the words' limits; what a break is. All are in the settings, whose version every stored
result carries. Markers of two versions are refused together: they would look like a change of the athlete.

### Known limits

- **It is careful.** Half of the made-up swimmers who got 6 % faster were told within half a year, half of the
  riders with 8 % only after a year and a half, and a small change takes years. The change and its range are
  there before the word is.
- **Swims are pace.** Harder, with paddles or behind someone looks faster. The stroke is the watch's guess.
- **A replaced power meter or strap that says it is the old one** looks like progress.
- **A strap that was connected but not worn** reads as a strap. The words for the sensor, the power meter and
  the stroke were written from Garmin's profile and made-up messages: no real file was at hand.
- **A pool set wrongly from the first swim on** can't be told, nor 25 m for 25 yards.
- **Output per beat is not everything.** Someone who gets faster only at the top end, or lasts longer, doesn't
  show.
- More than 600 workouts of one kind: only the last 400 to 600 are read.

### What only real data will show

Whether the scatter of his days is like that of the made-up ones, how many workouts have a marker at all, how
often his files name the stroke, the sensor and the power meter, and how often the pool setting really changed.
The back-test tells all of these without a value.

### For the storage part

- Per workout: `ActivityMarkers.to_dict()` (under 1 KB, now with `meter` and each marker's `group`). Make it
  again when the sport is changed by hand, or for **all** workouts when `MarkerSettings().version()` moves:
  `follow` refuses a mix.
- For a workout typed in without a file: `by_hand(start, offset, family)`.
- **One read of the old raw files has to bring four things**, kept with the workout, as stored streams don't
  know them: the resting heart rate; the stroke of each pool length (`PoolLength.stroke`, a fifth column of the
  stored lengths, or none); the word of `sensor_key(activity)`; the word `activity.power_meter` (or none).
  `markers_of(..., sensor=, meter=)` takes the last two back.
- An e-bike ride that comes from a source without a FIT file must keep that word in `sub_sport`
  (`e_bike_fitness`), or it is read as a ride without power. Where only a list says so: `as_e_bike(markers)`
  takes a ride's markers away and names the reason.
- The words of the sensors are hashes of serial numbers: database only.
- Answers can be worked out when asked; they need no table. The app keeps them all the same: with the back-test, which
  decides whether a sport gets words, ten years take seconds on a small server. `line(..., as_years=True)` is told against
  the same day as the points of the years, so the two are one line, also in a pause.

## The same route again

`same_route.py` says whether two stored route lines are the same route, and puts many lines into routes done again. It has no
settings version and stores nothing: nothing in the app rests on it yet but a count (`web/README.md`, "Routes done again: the count").

### The rule

- **Two lines are the same route when nearly all of each lies near the other, in the order it was done.** Each line (its training
  segments, never a car or a lift) becomes points 20 m apart; at most 500 of them, evenly spread, are looked for on the
  other line. What counts is the largest number that can each be given a near point there without ever going back. Both
  lines must reach the share.
- That one number covers the direction, a detour, a loop done twice and a short route inside a long one. **There and back on one road is its
  own reverse**, so it stays the same route.
- **A loop begun elsewhere** is asked for apart: one line begun anew where the other begins. `Likeness` has a word of its own
  for it, and grouping joins it only with `anywhere=True`.
- **The lengths** differ by at most `1 - share + 5 %` of the longer line.
- **Not compared:** under 1 km, nowhere further than 400 m across (a track, a walk round the block), over 500 km.
- **Sports:** run, ride, walk and hike, each for itself. A trail run is a run and a walk is a hike, as everywhere in the app. Not open
  water: a watch's position is too rough there.
- **Routes:** the line with the most others close to it is the middle one; all that are the same as **it** are the route. Then again
  with the lines left. No chains: every member is held to the middle line, none to another member. The order of the list
  changes nothing (the lines are sorted by their own content).

| Rule | Distance | Share | Lengths | Why |
|---|---|---|---|---|
| `TIGHT` | 40 m | 95 % | 10 % | the strictest that still finds 95 % of plain repeats in every kind of place; 30 m finds 74 %, 25 m 42 % |
| `MIDDLE` | 50 m | 85 % | 20 % | no mistake in the 15 cases with a right answer, and the one of those that lies nearest to the plan's idea |
| `LOOSE` | 80 m | 85 % | 20 % | the furthest measured that takes at most 5 % of anything that is not the same; a share of 80 % takes half of the routes with a fifth elsewhere |

The plan's first idea, 40 m and 90 %, was not kept: it misses 5 % of the repeats with a detour of 5 %, and with a worse watch 14 % of
plain repeats in the weakest place.

### How right is it? Made-up routes

`engine/scripts/route_lives.py` (`pairs`, `table`, `life`, `speed`) measures it on made-up ways with a watch's mistakes
(`testing/outings.py`): a slow drift, an offset per outing, jitter, and in town now and then a stretch thrown 30 to 60 m off; open
land, town, forest and valley. Each goes through the real `route_of`. How the numbers would be chosen was written down before the first
figure. 5,040 pairs, 240 per case; **% taken for the same route**:

| Case | 40 m / 90 % (the first idea) | tight | middle | loose |
|---|---|---|---|---|
| done again; there and back again | 100 | 98 | 100 | 100 |
| a detour of 2 % | 100 | 70 | 100 | 100 |
| a detour of 5 % | 95 | 4 | 100 | 100 |
| begun 300 m later | 100 | 76 | 100 | 100 |
| the watch off for 3 % | 100 | 93 | 100 | 100 |
| the other way round; backwards | 0 | 0 | 0 | 0 |
| a loop twice against once; half of it | 0 | 0 | 0 | 0 |
| a road 100 m beside; round other blocks | 0 | 0 | 0 | 0 |
| half the way shared; 50 to 80 % of the streets; a fifth elsewhere | 0 | 0 | 0 | 0 |
| **either is fair:** a detour of 10 % | 10 | 0 | 97 | 99 |
| a road 30 m beside | 23 | 5 | 98 | 100 |
| a road 60 m beside | 0 | 0 | 0 | 98 |
| four fifths of it | 0 | 0 | 0 | 0 |
| five laps against six | 0 | 0 | 10 | 30 |
| a loop begun elsewhere | 0 | 0 | 0 | 0 |
| the same, loops joined | 100 | 98 | 100 | 100 |

With 1.5 times the noise and new random numbers (2,520 pairs) the misses and false hits, in per cent summed over the 15 cases with a right
answer: middle 1.7, loose 0, the first idea 67.5, tight 292: with such a watch
tight finds only 58 % of plain repeats in the weakest place (middle 99 %).

**Made-up lives** (16, half of them with 1.5 times the noise): 64 runs on 10 favourite routes among 300 different ones on the same
streets from one door. True: 10 routes done twice or more, 7 three times, 4 five times, 2 ten times. Middle and loose find exactly that in
all 16, with no wrong run in any route. Tight finds 9.2, 6.0, 3.5 and 1.8 on average: it splits favourites.

**These are our own made-up watches.** They show that the rule does what it says, not how his watch behaves. So the count prints
all three rules: when they agree, the numbers don't matter.

### Speed

On the dev box: 3,000 runs round one home 6 to 8 s a rule, one route done 1,000 times 3 s. Cubes of the globe say
first which lines can't be the same at all (they never lose a pair: a test). Making a stored line ready takes a few
milliseconds. Long rides cost more (a pair of 100 km about 15 ms).

### Known limits

- A road up to some 50 m beside yours all along is the same route to `MIDDLE` (both banks of a narrow river, two sides of a
  wide street).
- A detour of a tenth of the way is still the same route, and the time of that day is not quite comparable.
- Laps: five laps and six are sometimes one route (they differ by a sixth in length).
- Two lines of one route can differ from each other by more than either differs from the middle one.
- A route that changed slowly over the years (a path moved) is split where it no longer fits its middle line.
- Where a loop begun elsewhere begins on the other one is taken from its first point that is near it. A way there that crosses the
  loop early can make the two not meet: loops joined can then count too few, never too many.
- A new workout can move the middle line, and with it a doubtful member. Whoever stores groups must settle that first.

## Tests

```
.venv/bin/pytest                    # from the repo root
.venv/bin/ruff check engine && .venv/bin/mypy
```

Expected numbers in `tests/test_known_answers.py` are worked out by hand from the scenario (speed × time,
sums of seconds), never computed by engine code. The load tests (`tests/test_load_*.py`) do the same; they
build made-up activities from arrays (`trailden_engine.testing.arrays`) when a file would only slow them down.
`tests/test_load_review_cases.py` holds the cases the independent reviews found, one test each;
`tests/test_load_suggestions.py` the suggestions, their acceptance and the import, with the reviewers' shapes
(auto-pause, short heart-rate ramps, one long hot ride) instead of flat lines. Those seasons carry no offset
and were worked out for weeks that start on Monday 00:00 UTC, so they run with **UTC as the home zone**
(`load_helpers.suggest`): every expected number is unchanged. `tests/test_load_local_weeks.py` has the other
zones: a Monday 00:30 in Budapest, trips with their own offset, and the week the clocks change.
`tests/test_fitness_model.py` and `tests/test_fitness_rows.py` are the fitness model, with expected numbers
worked out by hand from the recursion. `tests/test_load_from_duration.py` is the load of a workout without a
recording (minutes x rating, the time alone, every family, a fixed policy, invalid input), and
`tests/test_garmin_export_parts.py` the quick look at a FIT file's `file_id` (held to Garmin's SDK on every made-up
FIT file, both byte orders, each code), `session_facts` and the made-up Garmin and Strava exports (importer part 3);
`tests/test_tcx_tolerance.py` the TCX reader past white space before the declaration (each prefix read as the
file without it, gzipped or not; everything else refused as before).
`tests/test_records_efforts.py` is stage A of the records (activities from arrays: a steady run, a pause
inside a stretch, a GPS jump, a car, a lift, pool lengths in jumps), `tests/test_records_history.py` the
ranks, the years and the keys, and `tests/test_records_milestones.py` the milestones, `tests/test_records_streaks_totals.py` the streaks, the totals and ten
years of daily workouts made one at a time. Stage B's histories are stage-A results written by hand
(`records_helpers.made`), because stage B reads nothing else.
`tests/test_display_simplify.py` is the simplifier on flat lines in metres (a straight line, an L, a square,
a circle, an out-and-back; 400 random lines at three tolerances each against a plain recursive
Douglas-Peucker and against the distance of every left-out point; a 10-hour line and a line made to be
slow). `tests/test_display_route.py`
is the route line: the same shapes as activities, everything that breaks a line (a pause, a gap, a jump, a
car, a lift), the date line through the engine's own resampler, the three file formats, and the walk
against a plain one on 600 random recordings. `tests/test_display_explored.py` is the squares: edges, corners, the
date line, the poles, a cut segment and a gap, and random lines and blocks against plain rules of their own.
`tests/test_display_chart.py` is the thinning: exact means on
made-up arrays, the bucket edges, pauses, a car, a window. None of them names a position, an activity or a
stored dict inside an `assert` (`tests/display_helpers.py` says why).
`trailden_engine.testing.synth` builds the made-up files
(FIT through Garmin's encoder, GPX and TCX as text). It places points with the engine's own Earth
radius, so `tests/test_reference_values.py` checks distance, time zones and positions against
hand-written files and outside constants instead. Its points run due north unless a scenario asks for a
`course` (a loop or an out-and-back scaled to the workout's distance): only the web app's made-up athlete
does, so every test here builds the same files as before.
`tests/test_same_route.py` is the rule for the same route again: which likeness is which, laps, the limits of size, the date line
and a pole, lines in any order, no chain, and that the cubes never lose a pair the rule would take (the made-up
ways are `testing/outings.py`).
`tests/test_progress_*.py` are the progress answers: markers worked out by hand from steady workouts,
histories with a typed-in truth, the answer for a day with and without the years after it, breaks, pools and
strokes, the back-test (it must also say no), what prints and fails without a value, and a small watch over the
made-up lives.

GPX is read with defusedxml directly (the plan named gpxpy): GPX is simple, and one hardened XML path
for GPX and TCX is easier to keep safe than a second library.

Real-device files: `.venv/bin/python -I engine/scripts/fetch_public_samples.py` downloads 20 public FIT
files from a pinned commit of python-fitparse (MIT), each checked against its sha256, into
`tests/.public-samples/` (ignored by git). Their tests are skipped until then.
