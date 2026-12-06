from django.apps import AppConfig


class TrainingConfig(AppConfig):
    name = "trailden_web.training"
    label = "training"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # The background tasks are registered when Django starts, so the worker knows them. (The setting
        # PROCRASTINATE_IMPORT_PATHS names only trailden_web.jobs, and a test keeps it so.)
        from trailden_web.training import jobs  # noqa: F401
