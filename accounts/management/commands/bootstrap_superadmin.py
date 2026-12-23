from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from accounts.models import SuperAdmin, User


class Command(BaseCommand):
    help = "Assign the first business Super Admin to an existing active user by verified ID."

    def add_arguments(self, parser):
        parser.add_argument("--user-id", type=int, required=True)
        parser.add_argument("--confirm-user-id", type=int, required=True)

    def handle(self, *args, **options):
        uid = options["user_id"]
        if not 0 < uid < 2**63 or uid != options["confirm_user_id"]:
            raise CommandError("Supply the same verified positive user ID twice.")
        cfg = connection.settings_dict
        target = (cfg["NAME"], cfg["USER"])
        isolated_test = target == ("appcarwash_test", "appcarwash_test")
        if (connection.vendor != "postgresql" or cfg["HOST"] != "127.0.0.1"
                or (not isolated_test and str(cfg["PORT"]) != "5454") or target not in {
                    ("appcarwash_dev", "appcarwash_migrator"),
                    ("appcarwash_test", "appcarwash_test"),
                    ("appcarwash_acceptance", "appcarwash_acceptance_migrator"),
                }):
            raise CommandError("Unexpected provisioning target.")
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("""
                    SELECT current_database(), current_user, session_user, current_schema(),
                           host(inet_server_addr()), inet_server_port(),
                           rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                    FROM pg_roles WHERE rolname = current_user
                """)
                if cursor.fetchone() != (cfg["NAME"], cfg["USER"], cfg["USER"], "public",
                                         "127.0.0.1", int(cfg["PORT"]), False):
                    raise CommandError("Unexpected PostgreSQL identity or privileges.")
                cursor.execute("LOCK TABLE public.accounts_superadmin IN SHARE ROW EXCLUSIVE MODE")
            if not User.objects.select_for_update().filter(pk=uid, is_active=True).exists():
                raise CommandError("Existing active user required.")
            if SuperAdmin.objects.filter(user_id=uid, is_active=True).exists():
                return "Already provisioned. No changes."
            if SuperAdmin.objects.exists():
                raise CommandError("Initial provisioning already completed.")
            SuperAdmin.objects.create(user_id=uid)
        return "Initial business Super Admin provisioned."
