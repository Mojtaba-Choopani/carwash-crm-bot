import os
import sys

from django.core.management import execute_from_command_line


if __name__ == "__main__":
    if sys.argv[1:2] == ["preview"]:
        sys.dont_write_bytecode = True
        if not os.environ.get("DJANGO_SECRET_KEY"):
            import secrets

            os.environ["DJANGO_SECRET_KEY"] = secrets.token_urlsafe(64)

        # Django loads the PostgreSQL driver during setup, even without queries.
        if os.name == "nt":
            from shutil import which

            pg_bin = r"C:\Program Files\PostgreSQL\18\bin"
            if not which("libpq.dll") and os.path.isfile(os.path.join(pg_bin, "libpq.dll")):
                os.environ["PATH"] = pg_bin + os.pathsep + os.environ.get("PATH", "")

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    execute_from_command_line(sys.argv)
