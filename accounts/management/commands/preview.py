from wsgiref.simple_server import make_server

from django.conf import settings
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError
from django.core.wsgi import get_wsgi_application
from django.db import connection
from django.urls import reverse

from accounts.forms import LoginForm
from accounts.views import preview_allowed


def verify_local_database(database, role):
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT current_database(), current_user, session_user, current_schema(),
                   host(inet_server_addr()), inet_server_port(),
                   rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
            FROM pg_roles WHERE rolname = current_user
        """)
        if cursor.fetchone() != (database, role, role, "public", "127.0.0.1", 5454, False):
            raise CommandError("Unexpected local PostgreSQL identity or privileges.")
        if database == "appcarwash_acceptance":
            cursor.execute("""
                SELECT has_database_privilege(current_user, 'appcarwash_dev', 'CONNECT'),
                       has_database_privilege(current_user, 'appcarwash_test', 'CONNECT'),
                       has_database_privilege('appcarwash_app', current_database(), 'CONNECT'),
                       has_database_privilege('appcarwash_test', current_database(), 'CONNECT'),
                       has_schema_privilege(current_user, 'public', 'CREATE')
            """)
            if cursor.fetchone() != (False, False, False, False, role == "appcarwash_acceptance_migrator"):
                raise CommandError("Unexpected acceptance database isolation.")


def restrict_preview_otp(get_response):
    def middleware(request):
        if request.method == "POST" and request.path_info == reverse("login"):
            if request.META.get("REMOTE_ADDR") != "127.0.0.1":
                raise PermissionDenied
            mobile = request.POST.get("mobile")
            if request.POST.get("stage") == "resend":
                try:
                    mobile, _ = signing.Signer(salt="accounts.mobile-otp").unsign(
                        request.POST.get("number", "")
                    ).split(":")
                except (signing.BadSignature, ValueError):
                    return get_response(request)
            form = LoginForm({"mobile": mobile})
            if form.is_valid() and not preview_allowed(request, form.cleaned_data["mobile"]):
                raise PermissionDenied
        return get_response(request)
    return middleware


class Command(BaseCommand):
    help = "Run a loopback-only development or acceptance preview."
    requires_system_checks = []
    requires_migrations_checks = False

    def handle(self, *args, **options):
        if not settings.LOCAL_OTP_PREVIEW or not settings.PREVIEW_MOBILES:
            raise CommandError("Configure an approved loopback preview target and synthetic accounts.")
        if settings.PREVIEW_PORT == 8001:
            verify_local_database("appcarwash_acceptance", "appcarwash_acceptance_app")
        else:
            verify_local_database("appcarwash_dev", "appcarwash_app")
        port = settings.PREVIEW_PORT
        handler = StaticFilesHandler(get_wsgi_application())

        def application(environ, start_response):
            def identify(status, headers, exc_info=None):
                mode = "acceptance" if port == 8001 else "development"
                return start_response(status, [*headers, ("X-AppCarwash-Preview", mode)], exc_info)
            return handler(environ, identify)

        try:
            server = make_server("127.0.0.1", port, application)
        except OSError as error:
            raise CommandError(f"Cannot bind 127.0.0.1:{port}: {error}") from error

        with server:
            self.stdout.write(f"Local preview: http://127.0.0.1:{port}/ (Ctrl+C to stop)")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
