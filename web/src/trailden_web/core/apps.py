from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "trailden_web.core"
    label = "core"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        # The check of the built pages (serving.check_frontend) is registered when Django starts, so every
        # command that runs the system checks runs it: ``migrate`` above all (web/README.md, "The built
        # pages").
        from trailden_web import serving  # noqa: F401 (imported to register the check)
