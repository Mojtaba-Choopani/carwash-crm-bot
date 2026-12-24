"""Provision the dedicated local database or seed the survey acceptance scenario."""
import getpass
import json
import os
import re
import sys
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlsplit


DATABASE = "appcarwash_acceptance"
OWNER = "appcarwash_acceptance_owner"
MIGRATOR = "appcarwash_acceptance_migrator"
RUNTIME = "appcarwash_acceptance_app"
BASE = "http://127.0.0.1:8001"
MOBILES = {role: f"090000000{number:02d}" for role, number in
           (("system", 1), ("marketer", 2), ("owner", 4), ("first", 6), ("second", 5),
            ("change_browser", 10), ("change_browser_target", 11), ("change_manual", 12),
            ("change_manual_target", 13))}
WASH_A = "آزمون ایزوله نظرسنجی ۱۴ الف"
WASH_B = "آزمون ایزوله نظرسنجی ۱۴ ب"


def provision():
    import psycopg
    from psycopg import sql

    if not sys.stdin.isatty():
        raise RuntimeError("Provision requires a secure interactive terminal.")
    password = getpass.getpass("Local PostgreSQL administrator password: ")
    if not password:
        raise RuntimeError("A local administrator password is required.")
    connect = {"host": "127.0.0.1", "hostaddr": "127.0.0.1", "port": 5454,
               "user": "postgres", "password": password, "autocommit": True, "connect_timeout": 5}
    roles = {
        OWNER: None,
        MIGRATOR: os.environ["APPCARWASH_ACCEPTANCE_MIGRATOR_PASSWORD"],
        RUNTIME: os.environ["APPCARWASH_ACCEPTANCE_RUNTIME_PASSWORD"],
    }
    if not all(roles[role] for role in (MIGRATOR, RUNTIME)):
        raise RuntimeError("Acceptance login credentials are missing.")
    with psycopg.connect(dbname="postgres", **connect) as admin:
        identity = admin.execute("""
            SELECT current_database(), current_user, session_user, host(inet_server_addr()), inet_server_port()
        """).fetchone()
        if identity != ("postgres", "postgres", "postgres", "127.0.0.1", 5454):
            raise RuntimeError("Unexpected local administrator connection.")
        admin.execute("SELECT pg_advisory_lock(5454, 8001)")
        existing = admin.execute("""
            SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = %s
        """, (DATABASE,)).fetchone()
        if existing and existing != (OWNER,):
            raise RuntimeError("Acceptance database has an unexpected owner.")
        with admin.transaction():
            for role, secret in roles.items():
                flags = admin.execute("""
                    SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication,
                           rolbypassrls, rolinherit,
                           EXISTS (SELECT FROM pg_auth_members
                                   WHERE member=pg_roles.oid OR roleid=pg_roles.oid)
                    FROM pg_roles WHERE rolname=%s
                """, (role,)).fetchone()
                if flags is not None:
                    if flags != (secret is not None, False, False, False, False, False, False, False):
                        raise RuntimeError(f"Unexpected attributes on {role}.")
                    continue
                identifier = sql.Identifier(role)
                if secret is None:
                    admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOINHERIT").format(identifier))
                else:
                    verifier = admin.pgconn.encrypt_password(secret.encode(), role.encode(), b"scram-sha-256")
                    admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
                        identifier, sql.Literal(verifier.decode()),
                    ))
        if not existing:
            admin.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0 ALLOW_CONNECTIONS false").format(
                sql.Identifier(DATABASE), sql.Identifier(OWNER),
            ))
        admin.execute("REVOKE ALL ON DATABASE appcarwash_acceptance FROM PUBLIC")
        admin.execute("GRANT CONNECT ON DATABASE appcarwash_acceptance TO appcarwash_acceptance_app, appcarwash_acceptance_migrator")
        admin.execute("ALTER DATABASE appcarwash_acceptance ALLOW_CONNECTIONS true")
        with psycopg.connect(dbname=DATABASE, **connect) as acceptance:
            actual = acceptance.execute("""
                SELECT current_database(), current_user, host(inet_server_addr()), inet_server_port()
            """).fetchone()
            if actual != (DATABASE, "postgres", "127.0.0.1", 5454):
                raise RuntimeError("Unexpected acceptance administrator connection.")
            with acceptance.transaction():
                acceptance.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
                acceptance.execute("ALTER SCHEMA public OWNER TO appcarwash_acceptance_migrator")
                acceptance.execute("GRANT USAGE ON SCHEMA public TO appcarwash_acceptance_app")
        for role in (MIGRATOR, RUNTIME):
            with psycopg.connect(dbname=DATABASE, **{**connect, "user": role, "password": roles[role]}) as login:
                grants = login.execute("""
                    SELECT current_database(), current_user,
                           has_database_privilege(current_user, 'appcarwash_dev', 'CONNECT'),
                           has_database_privilege(current_user, 'appcarwash_test', 'CONNECT')
                """).fetchone()
                if grants != (DATABASE, role, False, False):
                    raise RuntimeError(f"Unexpected isolation for {role}.")
    print("Acceptance database, dedicated login roles and isolation verified.")


def post(client, route, data, expected=302):
    from django.conf import settings

    response = client.post(route, {**data, "csrfmiddlewaretoken": client.cookies[settings.CSRF_COOKIE_NAME].value})
    if response.status_code != expected:
        raise RuntimeError(f"Fixture workflow expected HTTP {expected}, received {response.status_code}.")
    return response


def login(role):
    from django.test import Client

    client = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1:8001")
    client.get("/")
    page = post(client, "/", {"mobile": MOBILES[role]}, expected=200)
    code = re.search(r"([0-9]{5})\s*$", page.context["preview"]).group(1)
    post(client, "/", {"stage": "verify", "number": page.context["number"], "code": code})
    return client


def mobile_fixture(role, wash):
    from accounts.models import CustomerMembership, User, Visit
    from accounts.views import admin_memberships

    pair = (MOBILES[role], MOBILES[f"{role}_target"])
    accounts = list(User.objects.filter(mobile__in=pair))
    if not accounts:
        return None

    matches = []
    for customer in accounts:
        visits = Visit.survey_eligible_for(customer.pk).filter(
            membership__in=CustomerMembership.approved_for(customer.pk).filter(wash=wash),
        ).order_by("pk")
        visit_id = visits.values_list("pk", flat=True).first()
        admin_id = admin_memberships(customer).filter(wash=wash).values_list("pk", flat=True).first()
        if visit_id and admin_id:
            matches.append((customer, visit_id, admin_id))
    if len(matches) != 1:
        raise RuntimeError(f"{role}: expected one account with an approved visit and active Wash Admin membership, "
                           f"found {len(matches)} among {len(accounts)} accounts.")

    customer, visit_id, admin_id = matches[0]
    alternate = pair[1] if customer.mobile == pair[0] else pair[0]
    other = next((account for account in accounts if account.pk != customer.pk), None)
    if other and any(getattr(other, name).exists() for name in (
        "customer_requests", "customermembership_set", "admin_applications", "washadmin_set",
        "marketerrequest_set", "carwashenrollmentrequest_set",
    )):
        raise RuntimeError(f"{role}: the alternate number belongs to another account with business history.")

    return {"user_id": customer.pk, "mobile": customer.mobile, "alternate": alternate,
            "alternate_occupied": other is not None, "visit_id": visit_id, "admin_id": admin_id}


def seed_survey():
    from django.urls import reverse
    from django.db import connection, transaction
    from django.utils import timezone

    from accounts.models import CarWash, CarWashEnrollmentRequest, CustomerRequest, MarketerRequest
    from accounts.models import Survey, Visit, WashAdminRequest

    def enroll(owner, marketer, name):
        invitation = urlsplit(marketer.get(reverse("marketer_dashboard")).context["invitation_url"]).path
        owner.get(invitation)
        post(owner, invitation, {
            "first_name": "مدیر", "last_name": "آزمایشی ۱۴", "wash_name": name,
            "address": "نشانی نمونه", "latitude": "35.7", "longitude": "51.4",
        })
        enrollment = CarWashEnrollmentRequest.objects.get(wash_name=name, applicant__mobile=MOBILES["owner"])
        post(marketer, reverse("wash_enrollment_review", args=[enrollment.pk]), {"decision": "approve"})
        return CarWash.objects.get(enrollment_id=enrollment.pk)

    def visit(owner, customer, mobile, wash, repeat=False):
        dashboard = owner.get(reverse("owner_wash_dashboard", args=[wash.pk]))
        scan = customer.get(urlsplit(dashboard.context["preview_scan"]).path).url
        data = {"action": "visit"} if repeat else {"full_name": "مشتری آزمایشی ۱۴", "mobile": mobile}
        post(customer, scan, data)
        request = CustomerRequest.objects.get(customer__mobile=mobile, wash=wash, status="Pending")
        review = reverse("visit_review" if repeat else "customer_review", args=[wash.pk, request.pk])
        post(owner, review, {"decision": "approve"})
        return Visit.objects.get(request=request)

    def submit(client, visit, rating):
        post(client, reverse("customer_survey", args=[visit.pk]), {"rating": str(rating)})

    seeded = False
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(5454, 14)")
        washes = CarWash.objects.filter(enrollment__applicant__mobile=MOBILES["owner"], name__in=(WASH_A, WASH_B))
        if not washes.exists():
            earlier = timezone.now() - timedelta(days=2)
            # Use past workflow times only while creating the initial synthetic history.
            with patch("django.utils.timezone.now", return_value=earlier):
                system, marketer = login("system"), login("marketer")
                post(marketer, reverse("marketer_application"), {"first_name": "بازاریاب", "last_name": "آزمایشی"})
                item = MarketerRequest.objects.get(user__mobile=MOBILES["marketer"])
                post(system, reverse("marketer_review", args=[item.pk]), {"decision": "approve"})
                owner, first, second = (login(role) for role in ("owner", "first", "second"))
                wash_a, wash_b = (enroll(owner, marketer, name) for name in (WASH_A, WASH_B))
                first_a = visit(owner, first, MOBILES["first"], wash_a)
                second_a = visit(owner, second, MOBILES["second"], wash_a)
                visit(owner, first, MOBILES["first"], wash_b)
                invite = urlsplit(owner.get(reverse("admin_invitation", args=[wash_a.pk])).context["link"]).path
                second.get(invite)
                post(second, invite, {"full_name": "ادمین آزمایشی ۱۴", "mobile": MOBILES["second"]})
                request = WashAdminRequest.objects.get(wash=wash_a, applicant__mobile=MOBILES["second"])
                post(owner, reverse("admin_review", args=[wash_a.pk, request.pk]), {"decision": "approve"})
                submit(first, first_a, 4)
                submit(second, second_a, 3)
            submit(first, visit(owner, first, MOBILES["first"], wash_a, repeat=True), 5)
            seeded = True
        wash_a = washes.get(name=WASH_A)
        wash_b = washes.get(name=WASH_B)
        for wash, role, kind, expected in (
            (wash_a, "first", "Registration", 4), (wash_a, "first", "Visit", 5),
            (wash_a, "second", "Registration", 3), (wash_b, "first", "Registration", None),
        ):
            visits = Visit.objects.filter(membership__wash=wash, membership__customer__mobile=MOBILES[role],
                                          request__kind=kind).order_by("approved_at", "pk")
            baseline = visits.first()
            if baseline is None or (expected is not None and
                    not Survey.objects.filter(visit=baseline, rating=expected).exists()):
                raise RuntimeError("Survey fixture conflicts with existing acceptance history.")
        missing = []
        mobile_roles = ("change_browser", "change_manual")
        fixtures = {}
        for role in mobile_roles:
            fixture = mobile_fixture(role, wash_b)
            if fixture is None:
                missing.append(role)
            else:
                fixtures[role] = fixture
        if missing:
            # Keep login codes available for browser and manual acceptance immediately after seeding.
            with patch("django.utils.timezone.now", return_value=timezone.now() - timedelta(minutes=6)):
                owner = login("owner")
                for role in missing:
                    customer = login(role)
                    visit(owner, customer, MOBILES[role], wash_b)
                    invite = urlsplit(owner.get(reverse("admin_invitation", args=[wash_b.pk])).context["link"]).path
                    customer.get(invite)
                    post(customer, invite, {"full_name": "ادمین آزمایشی ۱۵", "mobile": MOBILES[role]})
                    request = WashAdminRequest.objects.get(wash=wash_b, applicant__mobile=MOBILES[role])
                    post(owner, reverse("admin_review", args=[wash_b.pk, request.pk]), {"decision": "approve"})
                    fixture = mobile_fixture(role, wash_b)
                    if fixture is None:
                        raise RuntimeError(f"{role}: the fixture workflow did not create an account.")
                    fixtures[role] = fixture
    print(f"Survey fixture {'created' if seeded else 'reused'}: owner washes {wash_a.pk}, {wash_b.pk}.")
    print(f"Mobile-change fixtures verified: {json.dumps(fixtures, sort_keys=True)}")


def main(action):
    if action == "provision":
        provision()
        return

    import django
    django.setup()

    from django.test import override_settings
    from django.test.utils import setup_test_environment, teardown_test_environment
    from django.db import connection, transaction

    from accounts.management.commands.preview import verify_local_database
    from accounts.models import CarWash, User

    if action == "verify-migrator":
        verify_local_database(DATABASE, MIGRATOR)
        return
    if action not in {"verify-runtime", "bootstrap-user", "survey", "mobile-fixture"}:
        raise RuntimeError("Unknown acceptance action.")
    verify_local_database(DATABASE, RUNTIME)
    if action == "mobile-fixture":
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
            wash = CarWash.objects.get(enrollment__applicant__mobile=MOBILES["owner"], name=WASH_B)
            fixture = mobile_fixture("change_browser", wash)
            if fixture is None:
                raise RuntimeError("Browser mobile-change fixture is missing. Run Seed.")
        print(json.dumps(fixture))
        return
    if action == "verify-runtime":
        with connection.cursor() as cursor:
            cursor.execute("""
                SELECT has_table_privilege(current_user, 'public.accounts_survey', 'SELECT'),
                       has_table_privilege(current_user, 'public.accounts_survey', 'INSERT'),
                       has_any_column_privilege(current_user, 'public.accounts_survey', 'UPDATE,REFERENCES'),
                       has_table_privilege(current_user, 'public.accounts_survey', 'DELETE,TRUNCATE,TRIGGER'),
                       has_table_privilege(current_user, 'public.django_migrations', 'SELECT')
            """)
            if cursor.fetchone() != (True, True, False, False, False):
                raise RuntimeError("Unexpected acceptance runtime grants.")
            for table, allowed in (
                ("accounts_user", ["full_name", "last_login", "mobile", "session_version"]),
                ("accounts_mobileotp", ["challenge", "digest", "failures", "purpose", "sent_at"]),
                ("accounts_customermembership", ["promo_enabled"]),
                ("accounts_groupmessage", []),
                ("accounts_groupmessagerecipient", []),
                ("accounts_webpushsubscription", ["active", "browser_session"]),
                ("accounts_webpushdelivery", ["attempts", "next_attempt_at", "status"]),
            ):
                cursor.execute("""
                    SELECT attname FROM pg_attribute
                    WHERE attrelid = %s::regclass AND attnum > 0 AND NOT attisdropped
                      AND has_column_privilege(current_user, attrelid, attnum, 'UPDATE')
                    ORDER BY attname
                """, (f"public.{table}",))
                if [row[0] for row in cursor.fetchall()] != allowed:
                    raise RuntimeError(f"Unexpected acceptance UPDATE grants on {table}.")
            for table in ("groupmessage", "groupmessagerecipient", "webpushsubscription", "webpushdelivery"):
                cursor.execute("""
                    SELECT has_table_privilege(current_user, %s, 'SELECT'),
                           has_table_privilege(current_user, %s, 'INSERT'),
                           has_table_privilege(current_user, %s, 'DELETE,TRUNCATE,TRIGGER,UPDATE'),
                           has_any_column_privilege(current_user, %s, 'REFERENCES')
                """, (f"public.accounts_{table}",) * 4)
                if cursor.fetchone() != (True, True, False, False):
                    raise RuntimeError(f"Unexpected acceptance table grants on {table}.")
        print("Acceptance runtime grants and isolation verified.")
        return
    if action == "bootstrap-user":
        user, _ = User.objects.get_or_create(mobile=MOBILES["system"])
        if not user.is_active or user.has_usable_password():
            raise RuntimeError("Unexpected synthetic bootstrap account.")
        print(user.pk)
        return
    setup_test_environment(debug=False)
    try:
        with override_settings(LOCAL_OTP_PREVIEW=True, SESSION_COOKIE_SECURE=False,
                               SESSION_COOKIE_NAME="appcarwash_acceptance_session",
                               CSRF_COOKIE_NAME="appcarwash_acceptance_session_csrf",
                               PREVIEW_MOBILES=set(MOBILES.values()), APPCARWASH_QR_BASE_URL=BASE):
            seed_survey()
    finally:
        teardown_test_environment()


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as error:
        # Never reflect credentials or request payloads from provisioning or OTP workflows.
        import psycopg
        if isinstance(error, psycopg.Error):
            sys.exit(f"PostgreSQL operation failed ({error.sqlstate or type(error).__name__}).")
        raise
