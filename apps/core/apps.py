from django.apps import AppConfig


def _sqlite_pragmas(sender, connection, **kwargs):
    """SQLite on the office PC: WAL lets staff read while someone saves; wait instead of failing when busy."""
    if connection.vendor == "sqlite":
        with connection.cursor() as cur:
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA busy_timeout=20000;")
            cur.execute("PRAGMA foreign_keys=ON;")


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    label = "core"

    def ready(self):
        from django.db.backends.signals import connection_created

        connection_created.connect(_sqlite_pragmas, dispatch_uid="office_sqlite_pragmas")
