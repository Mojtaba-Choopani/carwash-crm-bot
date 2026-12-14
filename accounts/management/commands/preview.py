from wsgiref.simple_server import make_server

from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application


class Command(BaseCommand):
    help = "Preview the public forms locally with static files and no migration checks."
    requires_system_checks = []
    requires_migrations_checks = False

    def handle(self, *args, **options):
        application = StaticFilesHandler(get_wsgi_application())
        try:
            server = make_server("127.0.0.1", 8000, application)
        except OSError as error:
            raise CommandError(f"Cannot bind 127.0.0.1:8000: {error}") from error

        with server:
            self.stdout.write("Local preview: http://127.0.0.1:8000/ (Ctrl+C to stop)")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
