"""Import batches: opening one, its report, closing it.

The report (our choice of keys, all counts or fixed codes)::

    {"received": 3, "new": 2, "duplicate": 1, "processed": 1, "failed": 1, "waiting": 0,
     "errors": {"fit_integrity_failed": 1}}

``received``, ``new`` and ``duplicate`` are counted as files come in. The rest is counted from the batch's raw
files each time one of them is done, so the report can never drift from the rows. A duplicate is a file the
athlete had already (the same sha256): it gets no row of its own, so it exists only as this count.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from trailden_web.core.models import Athlete
from trailden_web.training.codes import ERROR_CODES, REPORT_COUNTS, BatchStatus, ConnectionKind, RawFileStatus
from trailden_web.training.models import ImportBatch, RawFile, SourceConnection


def empty_report() -> dict[str, Any]:
    return {**{key: 0 for key in REPORT_COUNTS}, "errors": {}}


def open_batch(athlete: Athlete, kind: ConnectionKind) -> ImportBatch:
    """A new batch for files from one kind of source (its connection is made on first use)."""
    with transaction.atomic():
        connection, _ = SourceConnection.objects.of(athlete).get_or_create(athlete=athlete, kind=kind.value)
        return ImportBatch.objects.create(athlete=athlete, connection=connection, report=empty_report())


def locked(athlete_id: int, batch_id: int) -> ImportBatch:
    """The batch row, locked until the transaction ends (the report is read and written under it)."""
    return ImportBatch.objects.of(athlete_id).select_for_update().get(pk=batch_id)


def count_received(batch: ImportBatch, *, duplicate: bool) -> None:
    """One more file came in (the batch is locked by the caller)."""
    report = {**empty_report(), **batch.report}
    report["received"] += 1
    report["duplicate" if duplicate else "new"] += 1
    batch.report = report
    batch.save(update_fields=["report"])


def refresh_report(athlete_id: int, batch_id: int) -> ImportBatch:
    """Count the batch's raw files again, and mark the batch done when it is closed and none waits."""
    batch = locked(athlete_id, batch_id)
    report = {**empty_report(), **batch.report}
    by_status = dict(RawFile.objects.of(athlete_id).filter(batch_id=batch_id)
                     .values("status").annotate(n=Count("id")).values_list("status", "n"))
    report["processed"] = by_status.get(RawFileStatus.PROCESSED.value, 0)
    report["failed"] = by_status.get(RawFileStatus.FAILED.value, 0)
    report["waiting"] = by_status.get(RawFileStatus.WAITING.value, 0)
    errors = (RawFile.objects.of(athlete_id).filter(batch_id=batch_id,
                                                   status=RawFileStatus.FAILED.value)
              .values("error_code").annotate(n=Count("id")).values_list("error_code", "n"))
    report["errors"] = {code: n for code, n in sorted(errors) if code in ERROR_CODES}
    batch.report = report
    fields = ["report"]
    if batch.status == BatchStatus.PROCESSING.value and report["waiting"] == 0:
        batch.status = BatchStatus.DONE.value
        batch.finished_at = timezone.now()
        fields += ["status", "finished_at"]
    batch.save(update_fields=fields)
    return batch


def close_batch(athlete: Athlete, batch: ImportBatch) -> ImportBatch:
    """No more files will come: the batch is done once every file was processed or failed."""
    with transaction.atomic():
        row = locked(athlete.pk, batch.pk)
        if row.status == BatchStatus.STORING.value:
            row.status = BatchStatus.PROCESSING.value
            row.save(update_fields=["status"])
        return refresh_report(athlete.pk, batch.pk)
