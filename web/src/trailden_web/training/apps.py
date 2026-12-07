from django.apps import AppConfig


class TrainingConfig(AppConfig):
    name = "trailden_web.training"
    label = "training"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # The background tasks are registered when Django starts, so the worker knows them. (The setting
        # PROCRASTINATE_IMPORT_PATHS names only trailden_web.jobs, and a test keeps it so.)
        from django.db.models.signals import post_delete

        from trailden_web.training import jobs, records  # noqa: F401 (jobs: imported to register them)
        from trailden_web.training.models import BestEffort

        # A best-efforts row removed (on its own, or with its activity) marks the athlete's records (step 5c).
        post_delete.connect(records.best_effort_removed, sender=BestEffort,
                            dispatch_uid="trailden.training.best_effort_removed")
