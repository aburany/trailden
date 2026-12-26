"""Storing a workout file: the one way in. The made-up athlete, the upload and the importers all call it.

``store_file(athlete, data, batch)``:

1. The engine's loader looks at the bytes: size limits, gzip, the format, the sha256 of the content. Nothing
   is parsed yet (that is the job's work).
2. The same sha256 for this athlete already: a **duplicate**. No new row, no new file; the batch counts it.
   When its stored file is gone from the disk (a disk put back from an older copy), or was found changed,
   these bytes take its place, and a file marked failed for that is read again.
3. Else the bytes are written, as they came, under ``TRAILDEN_DATA_DIR`` (content-addressed, a temporary
   name renamed into place, owner-only) and the ``RawFile`` row is made, and the processing job is saved, all
   in **one transaction**.

In both cases the same transaction notes that the batch's source holds the content (``FileOrigin``: the
merge's "which source a file is", importer part 4a), so the processing job never runs before its file's
source is known. A duplicate whose source is new saves a job that asks the merge's rule again for the file's
group (``merge_store.settle``; a job, because the athlete's lock may not be taken after the batch's row).
4. Bytes the loader refuses (an empty file, over 64 MiB, a broken gzip, not FIT, GPX or TCX) get a
   ``RawFile`` marked ``failed`` with the engine's code, and no job. They are kept (a later engine may read
   them), except an empty file and one over the size limit: there is nothing to keep, or too much.

The transaction is the function's own (``durable``): one file, one transaction. If it rolls back, the file it
wrote is deleted before the file's lock is let go. A crash between the write and the commit can still leave
one behind: the ``sweep_files`` command deletes files no row refers to.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from trailden_engine.errors import EngineError, ErrorCode
from trailden_engine.loading import load_bytes
from trailden_engine.version import ENGINE_VERSION
from trailden_web.core.models import Athlete
from trailden_web.training import batches, files, jobs, locks, merge_store, processing
from trailden_web.training.codes import FORMAT_UNKNOWN, BatchStatus, RawFileStatus
from trailden_web.training.models import ImportBatch, RawFile

LOGGER = logging.getLogger("trailden_web.training")

_GZIP_MAGIC = b"\x1f\x8b"
# Refused bytes that are not kept: there is nothing to keep, or too much.
_NOT_KEPT = frozenset({ErrorCode.EMPTY_FILE.value, ErrorCode.FILE_TOO_LARGE.value})
SOURCE_ID_MAX = 200


class BatchClosed(Exception):
    """Files can only be added to a batch that is still open."""


@dataclass(frozen=True)
class StoreOutcome:
    """What happened to one file: ``new`` (stored, its job saved), ``duplicate`` (the athlete had it), or
    ``refused`` (stored as failed, ``code`` says why). ``raw_file_id``: the file's row, in every case."""

    result: str
    raw_file_id: int
    code: str = ""


@dataclass(frozen=True)
class _Identity:
    sha256: str
    fmt: str
    gzipped: bool
    refused: str  # the loader's code, or ""


def identify(data: bytes) -> _Identity:
    """What the loader says about the bytes, without reading the workout."""
    try:
        loaded = load_bytes(data)
    except EngineError as exc:
        sha = hashlib.sha256(data).hexdigest()
        return _Identity(sha, FORMAT_UNKNOWN, data[:2] == _GZIP_MAGIC, exc.code.value)
    return _Identity(loaded.sha256, loaded.format.value, loaded.was_gzipped, "")


def _put_back(raw: RawFile, data: bytes, found: _Identity, relative: str) -> bool:
    """The bytes of a duplicate stored again when its file is gone, or was found changed. Returns whether a
    file was made that wasn't there. The caller holds the file's lock, in a transaction. The bytes may be
    packed where the first ones were not: the row then says what is stored now."""
    if raw.stored_path is None or (raw.error_code not in processing.REFUSALS
                                   and files.exists(raw.stored_path)):
        return False
    created = files.write_atomic(relative, data)
    raw.stored_path, raw.gzipped, raw.size_bytes = relative, found.gzipped, len(data)
    if raw.status == RawFileStatus.FAILED.value and raw.error_code in processing.REFUSALS:
        raw.status, raw.error_code, raw.processed_at = RawFileStatus.WAITING.value, "", None
        jobs.process_raw_file.defer(athlete_id=raw.athlete_id, raw_file_id=raw.pk)
    raw.save(update_fields=["stored_path", "gzipped", "size_bytes", "status", "error_code", "processed_at"])
    LOGGER.info("raw file %s: its stored file was gone or changed, stored again", raw.pk)
    return created


def store_file(athlete: Athlete, data: bytes, batch: ImportBatch, *, source_id: str = "") -> StoreOutcome:
    """Store one file for ``athlete`` in ``batch`` (an open batch of that athlete). See the module text."""
    if not isinstance(data, bytes) or not isinstance(source_id, str) or len(source_id) > SOURCE_ID_MAX:
        raise TypeError("store_file takes the file's bytes and a short source id")
    if batch.athlete_id != athlete.pk:
        raise ValueError("the batch is another athlete's")
    found = identify(data)
    keep = found.refused not in _NOT_KEPT
    relative = files.raw_path(athlete.pk, found.sha256, found.fmt, found.gzipped) if keep else None
    with locks.file_lock(athlete.pk, found.sha256):
        created = False
        try:
            with transaction.atomic(durable=True):
                row = batches.locked(athlete.pk, batch.pk)
                if row.status != BatchStatus.STORING.value:
                    raise BatchClosed
                existing = RawFile.objects.of(athlete).filter(sha256=found.sha256).first()
                if existing is not None:
                    created = relative is not None and _put_back(existing, data, found, relative)
                    if merge_store.note_origin(athlete.pk, existing.pk, row.connection_id):
                        merge_store.defer_settle(athlete.pk, existing.pk)
                    batches.count_received(row, duplicate=True)
                    return StoreOutcome("duplicate", existing.pk)
                if relative is not None:
                    created = files.write_atomic(relative, data)
                raw = RawFile.objects.create(
                    athlete=athlete, batch=row, sha256=found.sha256, size_bytes=len(data), format=found.fmt,
                    gzipped=found.gzipped, stored_path=relative, source_id=source_id,
                    status=RawFileStatus.FAILED.value if found.refused else RawFileStatus.WAITING.value,
                    error_code=found.refused, engine_version=ENGINE_VERSION if found.refused else "",
                    processed_at=timezone.now() if found.refused else None)
                merge_store.note_origin(athlete.pk, raw.pk, row.connection_id)
                if not found.refused:
                    jobs.process_raw_file.defer(athlete_id=athlete.pk, raw_file_id=raw.pk)
                batches.count_received(row, duplicate=False)
                batches.refresh_report(athlete.pk, row.pk)
        except BaseException:
            if created and relative is not None:
                files.remove(relative)
            raise
    if found.refused:
        LOGGER.info("raw file %s refused: %s", raw.pk, found.refused)
        return StoreOutcome("refused", raw.pk, found.refused)
    LOGGER.info("raw file %s stored", raw.pk)
    return StoreOutcome("new", raw.pk)
