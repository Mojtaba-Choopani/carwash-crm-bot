from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from datetime import datetime, timedelta, timezone as datetime_timezone
from decimal import Decimal
from io import StringIO
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.sessions.models import Session
from django.core import signing
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, models, transaction
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.test.runner import DiscoverRunner
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from .forms import CarWashEditForm, CarWashEnrollmentForm, CodeForm, LoginForm, MarketerApplicationForm
from .models import CarWash, CarWashEnrollmentRequest, Marketer, MarketerRequest, MobileOTP, SuperAdmin, User
from .views import invitation_signer, marketer_dashboard, safe_destination
from .models import CarWashStatus, WashAdmin, WashAdminRequest
from .models import CustomerGroups, CustomerMembership, CustomerRequest, GroupMessage, GroupMessageRecipient, Survey, Visit
from .models import WebPushDelivery, WebPushSubscription
from .views import ADMIN_SALT, QR_SALT, change_customer_mobile, group_recipient_ids, qr_target
from .web_push import claim_delivery, dispatch_delivery, safe_endpoint, send_to_provider


class PostgreSQLRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        if kwargs.get("aliases"):
            config = connection.settings_dict
            if not (
                self.keepdb and self.parallel == 1
                and config["HOST"] == "127.0.0.1"
                and config["NAME"] == config["TEST"]["NAME"] == "appcarwash_test"
                and config["USER"] == "appcarwash_test"
            ):
                raise ImproperlyConfigured(
                    "Use the isolated local appcarwash_test database and role with --keepdb."
                )
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT current_database(), current_user, rolsuper, rolcreatedb, rolcreaterole "
                    "FROM pg_roles WHERE rolname = current_user"
                )
                if cursor.fetchone() != ("appcarwash_test", "appcarwash_test", False, False, False):
                    raise ImproperlyConfigured("Unexpected PostgreSQL test identity or privileges.")
        return super().setup_databases(**kwargs)


class LoginTests(SimpleTestCase):
    def test_normalization(self):
        for value in ("09120000000", "۰۹۱۲۰۰۰۰۰۰۰", "٠٩١٢٠٠٠٠٠٠٠", "0۹١20000000"):
            with self.subTest(value=value):
                form = LoginForm({"mobile": value})
                self.assertTrue(form.is_valid())
                self.assertEqual(form.cleaned_data["mobile"], "09120000000")

    def test_invalid_numbers(self):
        for value in ("", "08120000000", "0912000000", "091200000000",
                      "0912a000000", "09120000000 ", "09０00000000"):
            with self.subTest(value=value):
                self.assertIn("mobile", LoginForm({"mobile": value}).errors)

    def test_public_page(self):
        response = self.client.get("/")
        for text in ('lang="fa" dir="rtl"', "ورود به اپ‌کار", 'dir="ltr"',
                     'inputmode="numeric"', "/static/css/login.css", "دریافت کد"):
            self.assertContains(response, text)
        self.assertNotContains(response, "<nav")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_persian_errors_and_escaping(self):
        self.assertContains(self.client.post("/", {}), "شماره همراه را وارد کنید.")
        response = self.client.post("/", {"mobile": '<script>'})
        self.assertContains(response, "شماره همراه ۱۱ رقمی با ۰۹ وارد کنید.")
        self.assertNotContains(response, "<script>")
        self.assertNotContains(response, 'role="status"')

    @patch("accounts.views.MobileOTP.issue", return_value=("challenge", None, True))
    @patch("accounts.views.MobileOTP.verify", return_value=False)
    def test_csrf_and_validation_boundary(self, verify, issue):
        client = Client(enforce_csrf_checks=True)
        page = client.get("/")
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        data = {"mobile": "۰۹۱۲۰۰۰۰۰۰۰"}
        self.assertEqual(client.post("/", data).status_code, 403)
        data["csrfmiddlewaretoken"] = client.cookies["csrftoken"].value
        response = client.post("/", data)
        self.assertContains(response, "تأیید شماره همراه")
        self.assertEqual(response.context["mobile"], "09120000000")
        post = {"stage": "verify", "number": response.context["number"], "code": "01234"}
        self.assertEqual(client.post("/", post).status_code, 403)
        post["csrfmiddlewaretoken"] = data["csrfmiddlewaretoken"]
        self.assertContains(client.post("/", post), "نادرست")
        verify.assert_called_once_with("09120000000", "challenge", "01234")
        issue.assert_called_once_with("09120000000")


@override_settings(LOCAL_OTP_PREVIEW=True, PREVIEW_MOBILES=frozenset())
class VerificationTests(TestCase):
    def setUp(self):
        with patch("accounts.models.secrets.randbelow", return_value=1234):
            self.page = self.client.post("/", {"mobile": "۰۹۱۲۰۰۰۰۰۰۰"})
        self.data = {"stage": "verify", "number": self.page.context["number"]}

    def test_input(self):
        for text in ('lang="fa" dir="rtl"', 'type="text" dir="ltr"',
                     'inputmode="numeric"', 'autocomplete="one-time-code"',
                     "ویرایش شماره", "09120000000"):
            self.assertContains(self.page, text)
        self.assertContains(self.page, "ارسال مجدد")
        self.assertContains(self.page, "کد تأیید برای شماره موبایل 09120000000 برابر است با 01234")
        for text in ("maxlength", "<nav", "<script", 'role="alert"'):
            self.assertNotContains(self.page, text)

    def test_normalization(self):
        for value in ("01234", "۰۱۲۳۴", "٠١٢٣٤", "۰1٢۳4"):
            with self.subTest(value=value):
                form = CodeForm({"code": value})
                self.assertTrue(form.is_valid())
                self.assertEqual(form.cleaned_data["code"], "01234")

    def test_invalid_input(self):
        for value in ("1234", "123456", "1234a", "1234!", " 12345", "12345 ",
                      "12 34", "12345\n", "１２３４５", "१२३४५", "1234\x00"):
            with self.subTest(value=value):
                response = self.client.post("/", {**self.data, "code": value})
                self.assertContains(response, "دقیقاً ۵ رقم")
                self.assertNotContains(response, 'role="status"')
        self.assertContains(self.client.post("/", self.data), "کد تأیید را وارد کنید.")

    def test_no_reflection_or_session(self):
        for value in ("۰۷٦54", "87654", "87654X"):
            response = self.client.post("/", {**self.data, "code": value})
            self.assertTemplateUsed(response, "accounts/verify.html")
            self.assertNotContains(response, value)
            self.assertNotContains(response, "07654")
            self.assertNotIn("sessionid", self.client.cookies)
            self.assertTrue(response.wsgi_request.user.is_anonymous)
            self.assertNotIn("Location", response.headers)
            if len(value) == 5:
                self.assertContains(response, "نادرست")

    def test_single_use_and_row_lock(self):
        otp = MobileOTP.objects.get()
        self.assertEqual(len(otp.digest), 64)
        self.assertEqual(otp.digest, otp.code_digest("01234"))
        self.assertFalse(MobileOTP.verify("09130000000", otp.challenge, "01234"))
        post = {**self.data, "code": "۰۱۲۳۴"}
        with CaptureQueriesContext(connection) as queries:
            response = self.client.post("/", post)
        self.assertTrue(any("FOR UPDATE" in q["sql"] for q in queries))
        self.assertContains(response, "کد درست است")
        self.assertNotIn("sessionid", self.client.cookies)
        self.assertFalse(User.objects.exists())
        self.assertContains(self.client.post("/", post), "نادرست")
        self.assertFalse(MobileOTP.objects.get().digest)

    def test_five_failures(self):
        for _ in range(5):
            self.client.post("/", {**self.data, "code": "99999"})
        self.assertContains(self.client.post("/", {**self.data, "code": "01234"}), "نادرست")
        self.assertEqual(MobileOTP.objects.get().failures, 5)

    def test_expiry_resend_and_stale_challenge(self):
        otp = MobileOTP.objects.get()
        resend = {**self.data, "stage": "resend"}
        boundary = otp.sent_at + timedelta(minutes=5)
        with patch("accounts.models.timezone.now", return_value=boundary - timedelta(microseconds=1)):
            for data in (resend, {"mobile": otp.mobile}):
                response = self.client.post("/", data)
                self.assertContains(response, "پس از ارسال قبلی")
                self.assertIsNone(response.context["preview"])
        with patch("accounts.models.timezone.now", return_value=boundary):
            self.assertFalse(MobileOTP.verify(otp.mobile, otp.challenge, "01234"))
            with patch("accounts.models.secrets.randbelow", return_value=1234):
                new = self.client.post("/", resend)
            self.assertNotEqual(new.context["number"], self.data["number"])
            self.assertFalse(MobileOTP.verify(otp.mobile, otp.challenge, "01234"))
            self.assertTrue(MobileOTP.verify(otp.mobile, MobileOTP.objects.get().challenge, "01234"))

    @override_settings(LOCAL_OTP_PREVIEW=False)
    def test_delivery_disabled(self):
        response = self.client.post("/", {"mobile": "09130000000"})
        self.assertEqual(response.status_code, 503)
        self.assertFalse(MobileOTP.objects.filter(mobile="09130000000").exists())
        with patch("accounts.models.send_sms", return_value="PRIVATE"):
            response = self.client.post("/", {"mobile": "09130000000"})
            self.assertNotContains(response, "PRIVATE")

    def test_remote_preview_blocked(self):
        response = self.client.post("/", {"mobile": "09130000000"}, REMOTE_ADDR="192.0.2.1")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(MobileOTP.objects.filter(mobile="09130000000").exists())

    def test_stage_integrity(self):
        number = self.data["number"]
        for data in ({"code": "87654"}, {"number": number, "code": "87654"},
                     {"stage": "edit"}, {"stage": "verify", "number": "bad"},
                     {**self.data, "number": "09130000000:" + number.split(":")[1]},
                     {**self.data, "stage": "unknown"}, {**self.data, "mobile": "09130000000"},
                     {**self.data, "code": ["12345", "87654"]}):
            with self.subTest(fields=list(data)):
                response = self.client.post("/", data)
                self.assertContains(response, "اطلاعات فرم معتبر نیست", status_code=400)
                self.assertNotContains(response, "87654", status_code=400)
                self.assertIn("no-store", response.headers["Cache-Control"])

    def test_edit_without_valid_code(self):
        for code in ("", "bad"):
            response = self.client.post("/", {**self.data, "stage": "edit", "code": code})
            self.assertTemplateUsed(response, "accounts/login.html")
            self.assertContains(response, 'value="09120000000"')
            self.assertNotContains(response, 'role="alert"')
        self.assertContains(self.client.post("/", {"mobile": "08120000000"}), "۱۱ رقمی")

    def test_no_cache(self):
        for response in (self.page, self.client.post("/", {"mobile": ""}),
                         self.client.post("/", {**self.data, "stage": "edit"}),
                         self.client.post("/", {**self.data, "code": "12345"}),
                         self.client.post("/", {**self.data, "code": ""})):
            self.assertIn("no-store", response.headers["Cache-Control"])


class WelcomeTests(SimpleTestCase):
    def test_guest_welcome(self):
        response = self.client.get("/welcome/")
        for text in ("به اپ‌کار خوش آمدید", "شروع همکاری", "درخواست بازاریابی", "کد QR"):
            self.assertContains(response, text)
        self.assertNotContains(response, "خروج از حساب")
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_logout_requires_post(self):
        self.assertEqual(self.client.get("/logout/").status_code, 405)


class MarketerDashboardTests(SimpleTestCase):
    def test_guest_login_and_safe_destination(self):
        self.assertRedirects(self.client.get("/marketer/"), "/?next=/marketer/",
                             fetch_redirect_response=False)
        self.assertNotContains(self.client.get("/welcome/"), 'href="/marketer/"')
        self.assertEqual(safe_destination("/marketer/"), "/marketer/")
        for destination in ("//example.org/marketer/", "https://example.org/marketer/", "/marketer/?next=/"):
            with self.subTest(destination=destination):
                self.assertEqual(safe_destination(destination), "/welcome/")

    def test_guest_enrollment_review_routes_keep_only_internal_destinations(self):
        for path in ("/marketer/enrollments/", "/marketer/enrollments/42/"):
            with self.subTest(path=path):
                self.assertRedirects(self.client.get(path), f"/?next={path}", fetch_redirect_response=False)
                self.assertEqual(safe_destination(path), path)
                self.assertEqual(safe_destination(f"//example.org{path}"), "/welcome/")
                self.assertEqual(safe_destination(f"{path}?next=/"), "/welcome/")
        self.assertEqual(safe_destination("/marketer/enrollments/9223372036854775808/"), "/welcome/")

    def test_guest_wash_routes_keep_only_internal_destinations(self):
        for path in ("/marketer/washes/", "/marketer/washes/42/edit/"):
            with self.subTest(path=path):
                self.assertRedirects(self.client.get(path), f"/?next={path}", fetch_redirect_response=False)
                self.assertEqual(safe_destination(path), path)
                self.assertEqual(safe_destination(f"//example.org{path}"), "/welcome/")
                self.assertEqual(safe_destination(f"{path}?next=/"), "/welcome/")

    @override_settings(APPCARWASH_INVITATION_SIGNING_KEY="")
    @patch("accounts.views.Marketer.objects.filter")
    def test_read_only_dashboard(self, filter_roles):
        factory = RequestFactory()
        request = factory.get("/marketer/")
        request.user = User(pk=1, is_active=True)
        filter_roles.return_value.exists.return_value = True
        response = marketer_dashboard(request)
        for text in ('lang="fa" dir="rtl"', 'class="wrap"', "پنل بازاریابی",
                     "کارواش‌های ثبت‌شده", "دعوت کارواش", "درخواست‌های عضویت"):
            self.assertContains(response, text)
        self.assertContains(response, "هنوز در دسترس نیست", count=1)
        self.assertContains(response, 'href="/welcome/"', count=1)
        self.assertContains(response, 'href="/marketer/enrollments/"', count=3)
        self.assertContains(response, 'href="/marketer/washes/"', count=2)
        self.assertNotContains(response, "<form")
        self.assertIn("no-store", response.headers["Cache-Control"])
        filter_roles.assert_called_once_with(user_id=1, user__is_active=True, is_active=True)
        self.assertEqual(marketer_dashboard(factory.post("/marketer/")).status_code, 405)


@override_settings(APPCARWASH_INVITATION_SIGNING_KEY="wash-invitation-test-key")
class WashInvitationURLTests(SimpleTestCase):
    def test_only_canonical_signed_invitation_is_an_allowed_destination(self):
        token = invitation_signer().sign("501")
        path = reverse("wash_invitation", kwargs={"token": token})
        self.assertEqual(safe_destination(path), path)
        for invalid in ("https://example.org" + path, "//example.org" + path,
                        path + "?next=/", path + "#fragment", path.replace("501.", "502.")):
            with self.subTest(destination=invalid):
                self.assertEqual(safe_destination(invalid), "/welcome/")
        with override_settings(APPCARWASH_INVITATION_SIGNING_KEY=""):
            self.assertEqual(safe_destination(path), "/welcome/")
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_invalid_or_wrong_purpose_tokens_are_not_found(self):
        wrong_purpose = signing.Signer(
            key=settings.APPCARWASH_INVITATION_SIGNING_KEY, salt="accounts.mobile-otp", sep=".",
        ).sign("501")
        for token in ("invalid", wrong_purpose, invitation_signer().sign(str(2**63)),
                      invitation_signer().sign("0501"), invitation_signer().sign("0")):
            with self.subTest(token=token):
                self.assertEqual(self.client.get(f"/invite/wash/{token}/").status_code, 404)


@override_settings(LOCAL_OTP_PREVIEW=True, PREVIEW_MOBILES={"09120000000"})
class PreviewLoginTests(TestCase):
    mobile = "09120000000"

    def issue(self):
        with patch("accounts.models.secrets.randbelow", return_value=1234):
            page = self.client.post("/", {"mobile": "۰۹۱۲۰۰۰۰۰۰۰"})
        return {"stage": "verify", "number": page.context["number"], "code": "۰۱۲۳۴"}

    def test_creation_rotation_and_destination(self):
        self.client.get("/", {"next": "/welcome/#start"})
        old_key = self.client.session.session_key
        data = self.issue()
        self.client.post("/", {**data, "stage": "edit"})
        self.client.post("/", {**data, "stage": "resend"})
        self.client.post("/", {**data, "code": "99999"})
        self.assertFalse(User.objects.exists())
        response = self.client.post("/", data)
        self.assertRedirects(response, "/welcome/#start", fetch_redirect_response=False)
        user = User.objects.get()
        self.assertEqual(user.mobile, self.mobile)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(self.client.session[SESSION_KEY], str(user.pk))
        self.assertNotIn("destination", self.client.session)
        self.assertNotEqual(self.client.session.session_key, old_key)
        self.assertFalse(Session.objects.filter(pk=old_key).exists())
        self.assertContains(self.client.get("/welcome/"), "خروج از حساب")
        self.assertNotIn("Location", Client().post("/", data).headers)

    def test_existing_user_and_external_redirect(self):
        user = User.objects.create(mobile=self.mobile)
        self.client.get("/", {"next": "//example.org/"})
        response = self.client.post("/", self.issue())
        self.assertRedirects(response, "/welcome/")
        self.assertEqual(User.objects.get().pk, user.pk)
        self.assertEqual(self.client.session[SESSION_KEY], str(user.pk))

    def test_unique_collision_reuses_winning_account(self):
        # Simulate the first lookup missing a concurrent winner. PostgreSQL
        # enforces uniqueness on the actual INSERT and Django retries the lookup.
        winner = User.objects.create(mobile=self.mobile)
        data = self.issue()
        original = models.QuerySet.get
        missed = False

        def first_lookup(query, *args, **kwargs):
            nonlocal missed
            if query.model is User and not missed and kwargs.get("mobile") == self.mobile:
                missed = True
                raise User.DoesNotExist
            return original(query, *args, **kwargs)

        with patch.object(models.QuerySet, "get", first_lookup):
            response = self.client.post("/", data)
        self.assertTrue(missed)
        self.assertRedirects(response, "/welcome/")
        self.assertEqual(User.objects.get().pk, winner.pk)
        self.assertEqual(self.client.session[SESSION_KEY], str(winner.pk))

    def test_inactive_account_consumes_code_without_login(self):
        user = User.objects.create(mobile=self.mobile, is_active=False)
        data = self.issue()
        self.assertContains(self.client.post("/", data), "نادرست")
        self.assertFalse(MobileOTP.objects.get().digest)
        self.assertNotIn(SESSION_KEY, self.client.session)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertIsNone(user.last_login)

    def test_deactivation_invalidates_session(self):
        self.client.post("/", self.issue())
        key = self.client.session.session_key
        User.objects.filter(mobile=self.mobile).update(is_active=False)
        self.assertNotContains(self.client.get("/welcome/"), "خروج از حساب")
        self.assertFalse(Session.objects.filter(pk=key).exists())

    def test_production_and_nonlocal_verify_cannot_login(self):
        data = self.issue()
        with override_settings(LOCAL_OTP_PREVIEW=False):
            self.client.post("/", data)
        self.assertFalse(User.objects.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)
        MobileOTP.objects.filter(mobile=self.mobile).update(sent_at=None)
        self.client.post("/", self.issue(), REMOTE_ADDR="192.0.2.1")
        self.assertFalse(User.objects.exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_session_requires_current_preview_permission(self):
        self.client.post("/", self.issue())
        with override_settings(PREVIEW_MOBILES=frozenset()):
            self.assertNotContains(self.client.get("/welcome/"), "خروج از حساب")
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_logout_confirmation_csrf_and_replay(self):
        self.client.post("/", self.issue())
        key = self.client.session.session_key
        strict = Client(enforce_csrf_checks=True)
        strict.cookies[settings.SESSION_COOKIE_NAME] = key
        self.assertEqual(strict.post("/logout/", {"confirm": "yes"}).status_code, 403)
        self.assertContains(self.client.post("/logout/"), "انصراف")
        self.assertContains(self.client.get("/welcome/"), "خروج از حساب")
        self.assertRedirects(self.client.post("/logout/", {"confirm": "yes"}), "/")
        self.assertFalse(Session.objects.filter(pk=key).exists())
        self.assertNotContains(strict.get("/welcome/"), "خروج از حساب")


class ApplicationFormTests(SimpleTestCase):
    def test_guest_route_and_entry(self):
        self.assertContains(self.client.get("/welcome/"), 'href="/marketer/apply/"')
        for response in (self.client.get("/marketer/apply/"), self.client.post("/marketer/apply/")):
            self.assertRedirects(response, "/?next=/marketer/apply/", fetch_redirect_response=False)
            self.assertIn("no-store", response.headers["Cache-Control"])

    def test_required_names_and_limits(self):
        for value in (" ", "", "ا" * 151):
            form = MarketerApplicationForm({"first_name": value, "last_name": value})
            self.assertEqual(set(form.errors), {"first_name", "last_name"})

    def test_wash_enrollment_required_fields_and_coordinate_limits(self):
        data = {"first_name": "سارا", "last_name": "حسینی", "wash_name": "کارواش آبی",
                "address": "تهران", "latitude": "-90", "longitude": "180"}
        self.assertTrue(CarWashEnrollmentForm(data).is_valid())
        self.assertTrue(CarWashEnrollmentForm({**data, "latitude": "90", "longitude": "-180"}).is_valid())
        self.assertTrue(CarWashEnrollmentForm({**data, "latitude": "0", "longitude": "0"}).is_valid())
        for field in data:
            with self.subTest(field=field):
                self.assertEqual(set(CarWashEnrollmentForm({**data, field: ""}).errors), {field})
        for field, value in (("latitude", "-90.000001"), ("latitude", "90.000001"),
                             ("longitude", "-180.000001"), ("longitude", "180.000001"),
                             ("latitude", "NaN"), ("longitude", "Infinity")):
            with self.subTest(field=field, value=value):
                self.assertEqual(set(CarWashEnrollmentForm({**data, field: value}).errors), {field})

    def test_wash_edit_validates_contact_number_and_coordinates(self):
        data = {"first_name": "سارا", "last_name": "حسینی", "wash_name": "کارواش آبی",
                "manager_mobile": "۰۹۱۲۰۰۰۰۰۰۰", "address": "تهران", "latitude": "90", "longitude": "-180"}
        valid = CarWashEditForm(data)
        self.assertTrue(valid.is_valid())
        self.assertEqual(valid.cleaned_data["manager_mobile"], "09120000000")
        for field, value in (("manager_mobile", "08120000000"), ("manager_mobile", ""),
                             ("latitude", "90.000001"), ("longitude", "-180.000001")):
            with self.subTest(field=field, value=value):
                self.assertEqual(set(CarWashEditForm({**data, field: value}).errors), {field})


@override_settings(LOCAL_OTP_PREVIEW=True, PREVIEW_MOBILES={"09120000000"})
class MarketerApplicationTests(TestCase):
    url = "/marketer/apply/"
    data = {"first_name": "  سارا ", "last_name": " حسینی "}

    def setUp(self):
        self.client.get(self.url, follow=True)
        with patch("accounts.models.secrets.randbelow", return_value=1234):
            page = self.client.post("/", {"mobile": "09120000000"})
        response = self.client.post("/", {
            "stage": "verify", "number": page.context["number"], "code": "01234",
        })
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.user = User.objects.get(mobile="09120000000")

    def test_submit_and_reopen(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'dir="ltr" value="09120000000" readonly')
        self.assertNotContains(page, 'name="mobile"')
        session_key = self.client.session.session_key
        response = self.client.post(self.url, self.data, follow=True)
        self.assertContains(response, "درخواست شما ثبت شده است.")
        self.assertContains(response, "در انتظار بررسی")
        self.assertNotContains(response, "<form")
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.client.post(self.url, {**self.data, "first_name": "دیگر"})
        row = MarketerRequest.objects.get()
        self.assertEqual((row.user_id, row.mobile), (self.user.pk, self.user.mobile))
        self.assertEqual((row.first_name, row.last_name, row.status), ("سارا", "حسینی", "Pending"))
        self.assertIsNotNone(row.submitted_at)
        self.assertEqual(self.client.session.session_key, session_key)
        self.assertContains(self.client.get(self.url), "در انتظار بررسی")

    def test_reject_tampering_and_csrf(self):
        for extra in ({"mobile": "09130000000"}, {"mobile": self.user.mobile},
                      {"user_id": 42}, {"status": "Approved"}, {"first_name": ["الف", "ب"]}):
            self.assertEqual(self.client.post(self.url, {**self.data, **extra}).status_code, 400)
        self.assertEqual(self.client.post(self.url + "?mobile=09130000000", self.data).status_code, 400)
        strict = Client(enforce_csrf_checks=True)
        strict.cookies[settings.SESSION_COOKIE_NAME] = self.client.session.session_key
        self.assertEqual(strict.post(self.url, self.data).status_code, 403)
        self.assertFalse(MarketerRequest.objects.exists())

    def test_invalid_names_are_escaped(self):
        response = self.client.post(self.url, {"first_name": "<script>", "last_name": "  "})
        self.assertContains(response, "نام خانوادگی را وارد کنید.")
        self.assertNotContains(response, "<script>")
        self.assertFalse(MarketerRequest.objects.exists())

    def test_history_snapshot_and_no_expiration(self):
        with patch("accounts.models.timezone.now", return_value=timezone.now() - timedelta(days=365)):
            MarketerRequest.objects.create(user=self.user, mobile=self.user.mobile,
                                           first_name="سارا", last_name="حسینی")
        first = MarketerRequest.objects.get()
        self.assertLess(first.submitted_at, timezone.now() - timedelta(days=364))
        self.assertContains(self.client.get(self.url), "در انتظار بررسی")
        reviewer = SuperAdmin.objects.create(user=User.objects.create(mobile="09140000000"))
        MarketerRequest.objects.filter(pk=first.pk).update(
            status=MarketerRequest.Status.REJECTED, reviewed_by=reviewer, reviewed_at=timezone.now(),
        )
        self.client.post(self.url, {**self.data, "first_name": "مریم"})
        self.assertEqual(MarketerRequest.objects.count(), 2)
        User.objects.filter(pk=self.user.pk).update(mobile="09130000000")
        first.refresh_from_db()
        self.assertEqual((first.first_name, first.mobile, first.status), ("سارا", "09120000000", "Rejected"))

    def test_database_uniqueness_and_user_isolation(self):
        other = User.objects.create(mobile="09130000000")
        MarketerRequest.objects.create(user=other, mobile=other.mobile, **self.data)
        self.assertContains(self.client.get(self.url), "ثبت درخواست")
        self.client.post(self.url, self.data)
        with self.assertRaises(IntegrityError) as error, transaction.atomic():
            MarketerRequest.objects.create(user=self.user, mobile=self.user.mobile, **self.data)
        self.assertEqual(error.exception.__cause__.diag.constraint_name, "one_pending_marketer_request_per_user")
        self.assertEqual(MarketerRequest.objects.count(), 2)

    def test_concurrent_insert_collision(self):
        # Simulate another submission winning between the initial lookup and INSERT.
        self.client.post(self.url, self.data)
        original = models.QuerySet.get
        missed = False

        def miss_once(query, *args, **kwargs):
            nonlocal missed
            if query.model is MarketerRequest and not missed:
                missed = True
                raise MarketerRequest.DoesNotExist
            return original(query, *args, **kwargs)

        with patch.object(models.QuerySet, "get", miss_once):
            response = self.client.post(self.url, {**self.data, "first_name": "دیگر"})
        self.assertTrue(missed)
        self.assertRedirects(response, self.url)
        self.assertEqual(MarketerRequest.objects.get().first_name, "سارا")

    def test_inactive_session_cannot_apply(self):
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertRedirects(self.client.post(self.url, self.data), "/?next=/marketer/apply/",
                             fetch_redirect_response=False)
        self.assertFalse(MarketerRequest.objects.exists())


class BootstrapTests(TestCase):
    def bootstrap(self, pk, confirm=None):
        call_command("bootstrap_superadmin", "--user-id", str(pk), "--confirm-user-id",
                     str(pk if confirm is None else confirm), stdout=StringIO())

    def test_explicit_and_idempotent(self):
        user = User.objects.create(mobile="09120000000")
        other = User.objects.create(mobile="09130000000")
        with self.assertRaises(CommandError):
            self.bootstrap(user.pk, other.pk)
        self.assertFalse(SuperAdmin.objects.exists())
        self.bootstrap(user.pk)
        self.bootstrap(user.pk)
        with self.assertRaises(CommandError):
            self.bootstrap(other.pk)
        self.assertEqual(SuperAdmin.objects.get().user_id, user.pk)
        self.assertFalse(Marketer.objects.exists())
        SuperAdmin.objects.update(is_active=False)
        with self.assertRaises(CommandError):
            self.bootstrap(user.pk)
        self.assertFalse(SuperAdmin.objects.get().is_active)

    def test_missing_or_inactive(self):
        user = User.objects.create(mobile="09120000000", is_active=False)
        for pk in (user.pk, user.pk + 1):
            with self.assertRaises(CommandError):
                self.bootstrap(pk)
        self.assertFalse(SuperAdmin.objects.exists())


@override_settings(LOCAL_OTP_PREVIEW=True, PREVIEW_MOBILES={"09120000000", "09130000000"})
class MarketerReviewTests(TestCase):
    inbox = "/messages/marketers/"
    enrollment_data = {
        "first_name": "سارا", "last_name": "حسینی", "wash_name": "کارواش آبی",
        "address": "تهران", "description": "شست‌وشوی خودرو",
        "latitude": "35.700000", "longitude": "51.400000",
    }

    def sign_in(self, user):
        client = Client()
        client.force_login(user)
        session = client.session
        session["preview_mobile"] = user.mobile
        session.save()
        return client

    def setUp(self):
        self.admin = User.objects.create(mobile="09120000000")
        self.role = SuperAdmin.objects.create(user=self.admin)
        self.applicant = User.objects.create(mobile="09130000000")
        self.item = MarketerRequest.objects.create(
            user=self.applicant, mobile=self.applicant.mobile, first_name="سارا", last_name="حسینی",
        )
        self.url = f"{self.inbox}{self.item.pk}/"
        self.client = self.sign_in(self.admin)

    def test_inbox_and_composer(self):
        self.assertContains(self.client.get("/welcome/"), self.inbox)
        self.assertContains(self.client.get(self.inbox), self.url)
        detail = self.client.get(self.url)
        self.assertContains(detail, "سارا حسینی")
        self.assertContains(detail, 'href="sms:09130000000"')
        self.assertIn("no-store", detail.headers["Cache-Control"])
        self.assertContains(detail, 'name="csrfmiddlewaretoken"')

    def test_permissions_are_rechecked(self):
        outsider = self.sign_in(self.applicant)
        for path in (self.inbox, self.url):
            self.assertEqual(Client().get(path).status_code, 302)
            self.assertEqual(outsider.get(path).status_code, 403)
        self.assertEqual(outsider.post(self.url, {"decision": "approve"}).status_code, 403)
        self.role.is_active = False
        self.role.save()
        self.assertEqual(self.client.get(self.inbox).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"decision": "reject"}).status_code, 403)
        self.assertFalse(Marketer.objects.exists())

    def test_dashboard_role_is_rechecked_in_the_same_session(self):
        self.assertEqual(self.client.get("/marketer/").status_code, 403)
        self.assertNotContains(self.client.get("/welcome/"), 'href="/marketer/"')
        applicant = self.sign_in(self.applicant)
        self.assertEqual(applicant.get("/marketer/").status_code, 403)
        self.assertRedirects(self.client.post(self.url, {"decision": "approve"}), self.url)
        self.assertEqual(applicant.get("/marketer/").status_code, 200)
        self.assertContains(applicant.get("/welcome/"), 'href="/marketer/"')
        self.assertEqual(applicant.get(self.inbox).status_code, 403)
        Marketer.objects.filter(user=self.applicant).update(is_active=False)
        self.assertEqual(applicant.get("/marketer/").status_code, 403)
        self.assertNotContains(applicant.get("/welcome/"), 'href="/marketer/"')

    @override_settings(APPCARWASH_INVITATION_SIGNING_KEY="wash-invitation-test-key")
    def test_invitation_uses_the_first_approved_request(self):
        token = invitation_signer().sign(str(self.item.pk))
        path = reverse("wash_invitation", kwargs={"token": token})
        applicant = self.sign_in(self.applicant)
        self.assertEqual(applicant.get(path).status_code, 404)
        self.assertEqual(applicant.get("/marketer/").status_code, 403)
        self.assertRedirects(self.client.post(self.url, {"decision": "approve"}), self.url)
        dashboard = applicant.get("/marketer/")
        self.assertContains(dashboard, "لینک دعوت برای کپی")
        self.assertEqual(urlsplit(dashboard.context["invitation_url"]).path, path)
        self.assertEqual(invitation_signer().unsign(token), str(self.item.pk))
        with override_settings(SECRET_KEY="different-session-key"):
            self.assertEqual(invitation_signer().sign(str(self.item.pk)), token)

        Marketer.objects.filter(user=self.applicant).update(is_active=False)
        self.assertEqual(applicant.get(path).status_code, 404)
        self.assertRedirects(
            applicant.post("/marketer/apply/", {"first_name": "الف", "last_name": "ب"}),
            "/marketer/apply/",
        )
        new_request = MarketerRequest.objects.get(user=self.applicant, status=MarketerRequest.Status.PENDING)
        new_url = reverse("marketer_review", kwargs={"pk": new_request.pk})
        self.assertRedirects(self.client.post(new_url, {"decision": "approve"}), new_url)
        self.assertEqual(applicant.get("/marketer/").context["invitation_url"], dashboard.context["invitation_url"])

    @override_settings(APPCARWASH_INVITATION_SIGNING_KEY="wash-invitation-test-key")
    def test_inviter_activity_is_rechecked_after_otp_login(self):
        self.assertRedirects(self.client.post(self.url, {"decision": "approve"}), self.url)
        token = invitation_signer().sign(str(self.item.pk))
        path = reverse("wash_invitation", kwargs={"token": token})
        manager = Client()
        start = manager.get(path, follow=True)
        self.assertEqual(start.redirect_chain, [(f"/?next={path}", 302)])
        self.assertEqual(manager.session["destination"], path)
        with patch("accounts.models.secrets.randbelow", return_value=1234):
            page = manager.post("/", {"mobile": self.admin.mobile})
        verify = {"stage": "verify", "number": page.context["number"], "code": "01234"}
        manager.post("/", {**verify, "stage": "edit"})
        self.assertEqual(manager.session["destination"], path)
        Marketer.objects.filter(user=self.applicant).update(is_active=False)
        self.assertRedirects(manager.post("/", verify), path, fetch_redirect_response=False)
        self.assertNotIn("destination", manager.session)
        self.assertEqual(manager.get(path).status_code, 404)
        Marketer.objects.filter(user=self.applicant).update(is_active=True)
        landing = manager.get(path)
        self.assertContains(landing, 'lang="fa" dir="rtl"')
        self.assertContains(landing, 'class="wrap"')
        self.assertContains(landing, "<form")
        self.assertContains(landing, f'value="{self.admin.mobile}" readonly')
        self.assertNotContains(landing, 'name="mobile"')
        self.assertRedirects(manager.post(path, self.enrollment_data), path, fetch_redirect_response=False)
        enrollment = CarWashEnrollmentRequest.objects.get()
        self.assertEqual(enrollment.applicant_id, self.admin.pk)
        self.assertEqual(enrollment.inviter_id, self.applicant.pk)
        self.assertEqual(enrollment.mobile, self.admin.mobile)
        self.assertEqual(enrollment.wash_name, self.enrollment_data["wash_name"])
        self.assertEqual(enrollment.status, CarWashEnrollmentRequest.Status.PENDING)
        CarWashEnrollmentRequest.objects.update(submitted_at=timezone.now() - timedelta(days=365))
        for _ in range(2):
            pending = manager.get(path)
            self.assertContains(pending, "در انتظار بررسی")
            self.assertNotContains(pending, "<form")
        User.objects.filter(pk=self.applicant.pk).update(is_active=False)
        self.assertEqual(manager.get(path).status_code, 404)
        self.assertEqual(manager.post(path, self.enrollment_data).status_code, 404)

    @override_settings(APPCARWASH_INVITATION_SIGNING_KEY="wash-invitation-test-key")
    def test_enrollment_rejects_tampering_invalid_coordinates_and_missing_csrf(self):
        token = invitation_signer().sign(str(self.item.pk))
        path = reverse("wash_invitation", kwargs={"token": token})
        self.assertEqual(self.client.post(path, self.enrollment_data).status_code, 404)
        self.assertRedirects(self.client.post(self.url, {"decision": "approve"}), self.url)
        strict = Client(enforce_csrf_checks=True)
        strict.cookies[settings.SESSION_COOKIE_NAME] = self.client.session.session_key
        self.assertEqual(strict.post(path, self.enrollment_data).status_code, 403)
        for field, value in (("mobile", "09190000000"), ("inviter_id", self.admin.pk),
                             ("applicant_id", self.applicant.pk), ("status", "Approved"),
                             ("latitude", "91"), ("longitude", "-181")):
            with self.subTest(field=field):
                response = self.client.post(path, {**self.enrollment_data, field: value})
                self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.post(path, {**self.enrollment_data, "latitude": ["1", "2"]}).status_code,
                         400)
        self.assertEqual(self.client.post(path.replace(token, token + "a"), self.enrollment_data).status_code,
                         404)
        Marketer.objects.filter(user=self.applicant).update(is_active=False)
        self.assertEqual(self.client.post(path, self.enrollment_data).status_code, 404)
        self.assertFalse(CarWashEnrollmentRequest.objects.exists())

    @override_settings(APPCARWASH_INVITATION_SIGNING_KEY="wash-invitation-test-key")
    def test_duplicate_enrollment_preserves_original_and_hides_it_on_another_invitation(self):
        self.assertRedirects(self.client.post(self.url, {"decision": "approve"}), self.url)
        first_path = reverse("wash_invitation", kwargs={"token": invitation_signer().sign(str(self.item.pk))})
        second_marketer = User.objects.create(mobile="09150000000")
        second_request = MarketerRequest.objects.create(
            user=second_marketer, mobile=second_marketer.mobile, first_name="مینا", last_name="رضایی",
        )
        review = reverse("marketer_review", kwargs={"pk": second_request.pk})
        self.assertRedirects(self.client.post(review, {"decision": "approve"}), review)
        second_path = reverse("wash_invitation", kwargs={"token": invitation_signer().sign(str(second_request.pk))})
        self.assertRedirects(self.client.post(first_path, self.enrollment_data), first_path)
        self.assertRedirects(self.client.post(first_path, self.enrollment_data), first_path)

        # Force the first lookup to miss to exercise recovery from a winning insert.
        original_get = models.QuerySet.get
        missed = False

        def miss_once(query, *args, **kwargs):
            nonlocal missed
            if query.model is CarWashEnrollmentRequest and not missed:
                missed = True
                raise CarWashEnrollmentRequest.DoesNotExist
            return original_get(query, *args, **kwargs)

        with patch.object(models.QuerySet, "get", miss_once):
            response = self.client.post(second_path, {**self.enrollment_data, "wash_name": "کارواش دیگر"})
        self.assertTrue(missed)
        self.assertRedirects(response, second_path, fetch_redirect_response=False)
        alternate = self.client.get(second_path)
        self.assertContains(alternate, "<form")
        for private_text in ("در انتظار بررسی", self.enrollment_data["wash_name"], self.applicant.mobile):
            self.assertNotContains(alternate, private_text)
        saved = CarWashEnrollmentRequest.objects.get()
        self.assertEqual(saved.inviter_id, self.applicant.pk)
        self.assertEqual(saved.wash_name, self.enrollment_data["wash_name"])

    def test_inactive_applicant_cannot_be_activated(self):
        User.objects.filter(pk=self.applicant.pk).update(is_active=False)
        self.assertEqual(self.client.post(self.url, {"decision": "approve"}).status_code, 403)
        self.assertFalse(Marketer.objects.exists())
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, "Pending")

    def test_self_review_denied(self):
        SuperAdmin.objects.create(user=self.applicant)
        client = self.sign_in(self.applicant)
        self.assertNotContains(client.get(self.url), "<form")
        for decision in ("approve", "reject"):
            self.assertEqual(client.post(self.url, {"decision": decision}).status_code, 403)
        self.assertFalse(Marketer.objects.exists())

    def test_invalid_decisions_and_csrf(self):
        strict = Client(enforce_csrf_checks=True)
        strict.cookies[settings.SESSION_COOKIE_NAME] = self.client.session.session_key
        self.assertEqual(strict.post(self.url, {"decision": "approve"}).status_code, 403)
        for data in ({}, {"decision": ["approve", "reject"]}, {"decision": "approve", "user": 3}):
            self.assertEqual(self.client.post(self.url, data).status_code, 400)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, "Pending")

    def test_approval_and_replay(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.post(self.url, {"decision": "approve"})
            self.assertTrue(any("accounts_marketerrequest" in q["sql"] and "FOR UPDATE" in q["sql"]
                                for q in queries))
        self.assertRedirects(response, self.url)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, "Approved")
        self.assertEqual(self.item.reviewed_by, self.role)
        timestamp = self.item.reviewed_at
        self.assertIsNotNone(timestamp)
        for decision in ("approve", "reject"):
            self.assertEqual(self.client.post(self.url, {"decision": decision}).status_code, 409)
        self.item.refresh_from_db()
        self.assertEqual(self.item.reviewed_at, timestamp)
        self.assertTrue(Marketer.objects.get(user=self.applicant).is_active)
        self.assertContains(self.client.get(self.inbox), "تأیید شده")
        client = self.sign_in(self.applicant)
        self.assertNotContains(client.get("/marketer/apply/"), "<form")
        self.assertEqual(client.post("/marketer/apply/", {"first_name": "الف", "last_name": "ب"}).status_code, 403)
        self.assertEqual(MarketerRequest.objects.count(), 1)

    def test_rejection_and_resubmission(self):
        self.assertRedirects(self.client.post(self.url, {"decision": "reject"}), self.url)
        self.assertFalse(Marketer.objects.exists())
        self.assertEqual(self.client.post(self.url, {"decision": "approve"}).status_code, 409)
        client = self.sign_in(self.applicant)
        client.post("/marketer/apply/", {"first_name": "الف", "last_name": "ب"})
        self.assertEqual(set(MarketerRequest.objects.values_list("status", flat=True)), {"Rejected", "Pending"})

    def test_independent_roles_and_reactivation(self):
        SuperAdmin.objects.create(user=self.applicant)
        marketer = Marketer.objects.create(user=self.applicant, is_active=False)
        client = self.sign_in(self.applicant)
        self.assertContains(client.get("/marketer/apply/"), "در انتظار بررسی")
        self.client.post(self.url, {"decision": "approve"})
        marketer.refresh_from_db()
        self.assertTrue(marketer.is_active)
        self.assertContains(client.get("/welcome/"), self.inbox)
        self.assertContains(client.get("/welcome/"), "دسترسی بازاریابی شما فعال است")
        self.assertEqual(client.get("/marketer/").status_code, 200)
        self.assertEqual(client.get(self.inbox).status_code, 200)
        marketer.is_active = False
        marketer.save()
        self.assertContains(client.get("/marketer/apply/"), "ثبت درخواست")
        self.assertEqual(client.get("/marketer/").status_code, 403)
        self.assertEqual(client.get(self.inbox).status_code, 200)

    def test_failed_activation_rolls_back(self):
        with patch.object(Marketer.objects, "update_or_create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                self.client.post(self.url, {"decision": "approve"})
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, "Pending")
        self.assertIsNone(self.item.reviewed_at)
        self.assertIsNone(self.item.reviewed_by_id)
        self.assertFalse(Marketer.objects.exists())

    def test_history_is_immutable(self):
        rows = MarketerRequest.objects.filter(pk=self.item.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            rows.update(first_name="تغییر")
        self.client.post(self.url, {"decision": "reject"})
        with self.assertRaises(IntegrityError), transaction.atomic():
            rows.update(status="Approved")
        with self.assertRaises(IntegrityError), transaction.atomic():
            rows.delete()
        self.assertEqual(rows.get().status, "Rejected")

    def test_existing_synthetic_admin_relogin(self):
        client = Client()
        with patch("accounts.models.secrets.randbelow", return_value=1234):
            page = client.post("/", {"mobile": self.admin.mobile})
        client.post("/", {"stage": "verify", "number": page.context["number"], "code": "01234"})
        self.assertEqual(client.get(self.inbox).status_code, 200)
        with override_settings(LOCAL_OTP_PREVIEW=False):
            self.assertEqual(client.get(self.inbox).status_code, 302)


@override_settings(
    LOCAL_OTP_PREVIEW=True,
    PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"},
)
class WashEnrollmentReviewTests(TestCase):
    inbox = "/marketer/enrollments/"
    wash_list = "/marketer/washes/"
    edit_data = {
        "wash_name": "کارواش ویرایش‌شده", "first_name": "مینا", "last_name": "رضایی",
        "manager_mobile": "۰۹۱۵۰۰۰۰۰۰۰", "address": "نشانی تازه", "description": "توضیحات تازه",
        "latitude": "36.123456", "longitude": "52.654321",
    }

    def setUp(self):
        self.marketer = Marketer.objects.create(user=User.objects.create(mobile="09120000000"))
        self.other = Marketer.objects.create(user=User.objects.create(mobile="09130000000"))
        self.applicant = User.objects.create(mobile="09140000000")
        self.enrollment = self.make_enrollment(self.marketer, self.applicant, "کارواش آبی")
        self.path = reverse("wash_enrollment_review", kwargs={"pk": self.enrollment.pk})
        self.client = self.sign_in(self.marketer.user)

    def make_enrollment(self, inviter, applicant, name):
        return CarWashEnrollmentRequest.objects.create(
            applicant=applicant, inviter=inviter, first_name="سارا", last_name="حسینی",
            mobile=applicant.mobile, wash_name=name, address="تهران", description="شست‌وشو",
            latitude="35.700000", longitude="51.400000",
        )

    def sign_in(self, user, enforce_csrf_checks=False):
        client = Client(enforce_csrf_checks=enforce_csrf_checks)
        client.force_login(user)
        session = client.session
        session["preview_mobile"] = user.mobile
        session.save()
        return client

    def test_lists_and_opens_only_enrollments_assigned_to_the_active_marketer(self):
        other_enrollment = self.make_enrollment(self.other, self.marketer.user, "کارواش دیگر")
        other_path = reverse("wash_enrollment_review", kwargs={"pk": other_enrollment.pk})
        inbox = self.client.get(self.inbox)
        self.assertContains(inbox, "کارواش آبی")
        self.assertNotContains(inbox, "کارواش دیگر")
        self.assertNotContains(inbox, other_path)
        detail = self.client.get(self.path)
        self.assertContains(detail, "سارا حسینی")
        self.assertContains(detail, self.applicant.mobile)
        self.assertIn("no-store", detail.headers["Cache-Control"])
        self.assertEqual(self.client.get(other_path).status_code, 404)
        self.assertEqual(self.client.post(other_path, {"decision": "approve"}).status_code, 404)
        outsider = self.sign_in(self.applicant)
        self.assertEqual(outsider.get(self.inbox).status_code, 403)
        self.assertEqual(outsider.post(self.path, {"decision": "reject"}).status_code, 403)
        Marketer.objects.filter(pk=self.marketer.pk).update(is_active=False)
        self.assertEqual(self.client.get(self.inbox).status_code, 403)
        self.assertEqual(self.client.post(self.path, {"decision": "approve"}).status_code, 403)
        self.assertFalse(CarWash.objects.exists())

    def test_decision_requires_csrf_and_rejects_tampered_fields(self):
        strict = self.sign_in(self.marketer.user, enforce_csrf_checks=True)
        self.assertEqual(strict.post(self.path, {"decision": "approve"}).status_code, 403)
        page = strict.get(self.path)
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        tampered = strict.post(
            self.path, {"decision": "approve", "applicant_id": self.marketer.pk},
            HTTP_X_CSRFTOKEN=strict.cookies["csrftoken"].value,
        )
        self.assertEqual(tampered.status_code, 400)
        response = self.client.post(self.path, {"decision": ["approve", "reject"]})
        self.assertEqual(response.status_code, 400)
        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.status, "Pending")
        self.assertIsNone(self.enrollment.reviewed_at)
        self.assertFalse(CarWash.objects.exists())

    def test_approval_locks_the_row_and_registers_one_wash_with_the_original_assignment(self):
        original_applicant = self.enrollment.applicant_id
        original_inviter = self.enrollment.inviter_id
        with CaptureQueriesContext(connection) as queries:
            response = self.client.post(self.path, {"decision": "approve"})
        self.assertTrue(any("accounts_carwashenrollmentrequest" in query["sql"] and "FOR UPDATE" in query["sql"]
                            for query in queries))
        self.assertRedirects(response, self.path)
        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.status, "Approved")
        timestamp = self.enrollment.reviewed_at
        self.assertIsNotNone(timestamp)
        wash = CarWash.objects.select_related("enrollment").get()
        self.assertEqual(wash.enrollment_id, self.enrollment.pk)
        self.assertEqual(wash.enrollment.applicant_id, original_applicant)
        self.assertEqual(wash.enrollment.inviter_id, original_inviter)
        self.assertEqual(wash.name, self.enrollment.wash_name)
        self.assertEqual(wash.manager_mobile, self.enrollment.mobile)
        self.assertEqual(wash.address, self.enrollment.address)
        self.assertEqual(wash.latitude, self.enrollment.latitude)
        for decision in ("approve", "reject"):
            self.assertEqual(self.client.post(self.path, {"decision": decision}).status_code, 409)
        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.reviewed_at, timestamp)
        self.assertEqual(CarWash.objects.count(), 1)

    def test_marketer_can_approve_old_pending_enrollment(self):
        submitted_at = timezone.now() - timedelta(days=365)
        CarWashEnrollmentRequest.objects.filter(pk=self.enrollment.pk).update(submitted_at=submitted_at)

        self.assertRedirects(self.client.post(self.path, {"decision": "approve"}), self.path)

        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.submitted_at, submitted_at)
        self.assertEqual(self.enrollment.status, "Approved")
        self.assertGreater(self.enrollment.reviewed_at, submitted_at)
        self.assertTrue(CarWash.objects.filter(enrollment=self.enrollment).exists())

    def test_self_approval_is_denied_but_rejection_remains_available(self):
        own = self.make_enrollment(self.marketer, self.marketer.user, "کارواش خودم")
        path = reverse("wash_enrollment_review", kwargs={"pk": own.pk})
        detail = self.client.get(path)
        self.assertNotContains(detail, 'value="approve"')
        self.assertContains(detail, 'value="reject"')
        self.assertEqual(self.client.post(path, {"decision": "approve"}).status_code, 403)
        self.assertRedirects(self.client.post(path, {"decision": "reject"}), path)
        own.refresh_from_db()
        self.assertEqual(own.status, "Rejected")
        self.assertIsNotNone(own.reviewed_at)
        self.assertEqual(self.client.post(path, {"decision": "reject"}).status_code, 409)
        self.assertFalse(CarWash.objects.exists())

    def test_failed_wash_creation_rolls_back_the_decision(self):
        with patch.object(CarWash.objects, "create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                self.client.post(self.path, {"decision": "approve"})
        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.status, "Pending")
        self.assertIsNone(self.enrollment.reviewed_at)
        self.assertFalse(CarWash.objects.exists())

    def test_database_requires_review_time_to_match_status(self):
        enrollments = CarWashEnrollmentRequest.objects.filter(pk=self.enrollment.pk)
        for values in ({"status": "Rejected"}, {"reviewed_at": timezone.now()}):
            with self.subTest(values=values), self.assertRaises(IntegrityError) as error, transaction.atomic():
                enrollments.update(**values)
            self.assertEqual(error.exception.__cause__.diag.constraint_name, "wash_enrollment_review_time_valid")

    def test_registered_wash_list_empty_and_scoped_to_its_marketer(self):
        empty = self.client.get(self.wash_list)
        self.assertContains(empty, "هنوز کارواشی برای شما ثبت نشده است.")
        self.assertContains(empty, 'lang="fa" dir="rtl"')
        self.assertContains(empty, 'class="wrap"')
        self.assertRedirects(self.client.post(self.path, {"decision": "approve"}), self.path)
        wash = CarWash.objects.get(enrollment=self.enrollment)
        self.assertContains(self.client.get(self.wash_list), wash.name)
        self.assertContains(self.client.get(self.wash_list), reverse("marketer_wash_edit", kwargs={"pk": wash.pk}))
        other = self.sign_in(self.other.user)
        self.assertNotContains(other.get(self.wash_list), wash.name)
        self.assertEqual(self.sign_in(self.applicant).get(self.wash_list).status_code, 403)

    def test_wash_edit_persists_allowed_fields_and_preserves_enrollment_and_login(self):
        self.assertRedirects(self.client.post(self.path, {"decision": "approve"}), self.path)
        wash = CarWash.objects.get(enrollment=self.enrollment)
        path = reverse("marketer_wash_edit", kwargs={"pk": wash.pk})
        source_before = CarWashEnrollmentRequest.objects.values().get(pk=self.enrollment.pk)
        editor = self.sign_in(self.marketer.user, enforce_csrf_checks=True)
        form = editor.get(path)
        self.assertContains(form, 'lang="fa" dir="rtl"')
        self.assertContains(form, 'class="wrap"')
        self.assertContains(form, self.enrollment.mobile)
        self.assertEqual(editor.post(path, self.edit_data).status_code, 403)
        response = editor.post(path, self.edit_data, HTTP_X_CSRFTOKEN=editor.cookies["csrftoken"].value)
        self.assertRedirects(response, self.wash_list)
        wash.refresh_from_db()
        self.assertEqual(
            (wash.name, wash.manager_first_name, wash.manager_last_name, wash.manager_mobile,
             wash.address, wash.description, wash.latitude, wash.longitude),
            ("کارواش ویرایش‌شده", "مینا", "رضایی", "09150000000", "نشانی تازه", "توضیحات تازه",
             Decimal("36.123456"), Decimal("52.654321")),
        )
        self.assertEqual(wash.enrollment_id, self.enrollment.pk)
        self.assertEqual(CarWashEnrollmentRequest.objects.values().get(pk=self.enrollment.pk), source_before)
        self.applicant.refresh_from_db()
        self.assertEqual(self.applicant.mobile, self.enrollment.mobile)
        self.assertContains(editor.get(self.wash_list), self.edit_data["wash_name"])

    def test_wash_edit_rejects_other_marketers_invalid_fields_and_inactive_roles(self):
        self.assertRedirects(self.client.post(self.path, {"decision": "approve"}), self.path)
        wash = CarWash.objects.get(enrollment=self.enrollment)
        path = reverse("marketer_wash_edit", kwargs={"pk": wash.pk})
        other = self.sign_in(self.other.user)
        self.assertEqual(other.get(path).status_code, 404)
        self.assertEqual(other.post(path, self.edit_data).status_code, 404)
        for field, value in (("enrollment_id", wash.pk), ("applicant_id", self.other.pk),
                             ("inviter_id", self.other.pk), ("manager_mobile", "invalid"),
                             ("latitude", "91"), ("longitude", "-181")):
            with self.subTest(field=field):
                self.assertEqual(self.client.post(path, {**self.edit_data, field: value}).status_code, 400)
        Marketer.objects.filter(pk=self.marketer.pk).update(is_active=False)
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.post(path, self.edit_data).status_code, 403)
        wash.refresh_from_db()
        self.assertEqual(wash.name, self.enrollment.wash_name)
        self.assertEqual(wash.enrollment_id, self.enrollment.pk)


@override_settings(
    LOCAL_OTP_PREVIEW=True,
    PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"},
)
class WashOwnerDashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create(mobile="09120000000")
        cls.other_owner = User.objects.create(mobile="09130000000")
        cls.inviter = Marketer.objects.create(user=User.objects.create(mobile="09140000000"))
        cls.wash = cls.register_wash(cls.owner, "کارواش آبی", "سارا", "حسینی")
        cls.other_wash = cls.register_wash(cls.other_owner, "کارواش سبز", "مینا", "رضایی")

    @classmethod
    def register_wash(cls, owner, name, first_name, last_name):
        enrollment = CarWashEnrollmentRequest.objects.create(
            applicant=owner, inviter=cls.inviter, first_name=first_name, last_name=last_name,
            mobile=owner.mobile, wash_name=name, address="تهران", latitude="35.7", longitude="51.4",
            status=CarWashEnrollmentRequest.Status.APPROVED, reviewed_at=timezone.now(),
        )
        return CarWash.objects.create(
            enrollment=enrollment, name=name, manager_first_name=first_name, manager_last_name=last_name,
            manager_mobile=owner.mobile, address="تهران", latitude="35.7", longitude="51.4",
        )

    def sign_in(self, user):
        self.client.force_login(user)
        session = self.client.session
        session["preview_mobile"] = user.mobile
        session.save()

    def test_single_wash_dashboard_and_welcome_entry(self):
        self.sign_in(self.owner)
        entry = reverse("owner_washes")
        dashboard = reverse("owner_wash_dashboard", kwargs={"pk": self.wash.pk})
        self.assertContains(self.client.get(reverse("welcome")), f'href="{entry}"')
        response = self.client.get(entry, follow=True)
        self.assertRedirects(response, dashboard, fetch_redirect_response=False)
        self.assertIn("no-store", response.headers["Cache-Control"])
        for label in (
            self.wash.name, "سارا حسینی", 'lang="fa" dir="rtl"', 'class="wide"',
            "وضعیت فعلی کارواش", "زمان انتظار مشتری", "میانگین امتیاز", "تعداد شرکت‌کنندگان",
            "درخواست‌های ثبت‌نام در انتظار تأیید", "اعلام نشده", "وضعیت معتبر در دسترس نیست",
            "مدیریت مشتریان", "کد QR کارواش", "در انتظار تأیید", "مدیران کارواش", "دعوت مدیر", "پیام‌ها",
        ):
            self.assertContains(response, label)
        self.assertContains(response, "هنوز امتیازی ثبت نشده")
        self.assertContains(response, "تعداد شرکت‌کنندگان</dt><dd>0</dd>")
        html = response.content.decode().split("<main", 1)[1]
        self.assertContains(response, 'class="tile"', count=6)
        self.assertContains(response, 'class="art"')
        positions = [html.index('class="' + name + '"') for name in ("lead", "banner", "art", "grid")]
        self.assertEqual(positions, sorted(positions))
        cards = html.split('class="tile"')[1:]
        labels = ["مدیریت مشتریان", "کد QR کارواش", "در انتظار تأیید", "مدیران کارواش", "دعوت مدیر", "پیام‌ها"]
        for card, label in zip(cards, labels):
            self.assertIn(label, card)
            self.assertIn('<span class="badge', card)
            self.assertIn('<path d="M', card)
        self.assertContains(response, reverse("customer_requests", args=[self.wash.pk]))
        for route in ("admin_list", "admin_invitation", "admin_requests", "wash_status", "wash_qr"):
            self.assertContains(response, 'href="{}"'.format(reverse(route, args=[self.wash.pk])))
        self.assertNotContains(response, self.other_wash.name)
        self.assertNotContains(response, "انتخاب کارواش دیگر")
        self.assertEqual(self.client.post(dashboard).status_code, 405)

    def test_selector_lists_only_owned_washes_and_keeps_each_wash_separate(self):
        second = self.register_wash(self.owner, "کارواش سفید", "علی", "کریمی")
        self.sign_in(self.owner)
        entry = reverse("owner_washes")
        first_path = reverse("owner_wash_dashboard", kwargs={"pk": self.wash.pk})
        second_path = reverse("owner_wash_dashboard", kwargs={"pk": second.pk})
        selector = self.client.get(entry)
        for path, wash in ((first_path, self.wash), (second_path, second)):
            self.assertContains(selector, f'href="{path}"')
            self.assertContains(selector, wash.name)
        self.assertNotContains(selector, self.other_wash.name)
        self.assertNotContains(self.client.get(first_path), second.name)
        detail = self.client.get(second_path)
        self.assertContains(detail, "علی کریمی")
        self.assertContains(detail, "انتخاب کارواش دیگر")
        self.assertNotContains(detail, self.wash.name)

    def test_inviter_and_other_owner_cannot_open_another_wash(self):
        entry = reverse("owner_washes")
        dashboard = reverse("owner_wash_dashboard", kwargs={"pk": self.wash.pk})
        self.sign_in(self.inviter.user)
        self.assertNotContains(self.client.get(reverse("welcome")), f'href="{entry}"')
        self.assertEqual(self.client.get(entry).status_code, 403)
        self.assertEqual(self.client.get(dashboard).status_code, 404)
        self.sign_in(self.other_owner)
        self.assertEqual(self.client.get(dashboard).status_code, 404)
        for invalid_pk in (0, 2**63):
            invalid = reverse("owner_wash_dashboard", kwargs={"pk": invalid_pk})
            self.assertEqual(self.client.get(invalid).status_code, 404)

    def test_dual_role_and_account_deactivation(self):
        Marketer.objects.create(user=self.owner)
        self.sign_in(self.owner)
        welcome = self.client.get(reverse("welcome"))
        self.assertContains(welcome, 'href="/owner/washes/"')
        self.assertContains(welcome, 'href="/marketer/"')
        self.assertEqual(self.client.get(reverse("marketer_dashboard")).status_code, 200)
        dashboard = reverse("owner_wash_dashboard", kwargs={"pk": self.wash.pk})
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertRedirects(self.client.get(dashboard), f"/?next={dashboard}", fetch_redirect_response=False)
        self.assertNotContains(self.client.get(reverse("welcome")), 'href="/owner/washes/"')

    def test_otp_returns_to_the_canonical_dashboard(self):
        entry = reverse("owner_washes")
        dashboard = reverse("owner_wash_dashboard", kwargs={"pk": self.wash.pk})
        self.assertRedirects(self.client.get(entry), f"/?next={entry}", fetch_redirect_response=False)
        self.assertRedirects(self.client.get(dashboard), f"/?next={dashboard}")
        for unsafe in (f"//example.org{dashboard}", f"{dashboard}?next=/", "/owner/washes/0/"):
            self.assertEqual(safe_destination(unsafe), reverse("welcome"))
        with patch("accounts.models.secrets.randbelow", return_value=1234):
            issue = self.client.post(reverse("login"), {"mobile": self.owner.mobile})
        response = self.client.post(reverse("login"), {
            "stage": "verify", "number": issue.context["number"], "code": "01234",
        })
        self.assertRedirects(response, dashboard)


class AdminInvitationTests(SimpleTestCase):
    @override_settings(APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key")
    def test_domain_separation_and_safe_return(self):
        token = invitation_signer(salt=ADMIN_SALT).sign("7")
        path = reverse("admin_application", args=[token])
        self.assertEqual(safe_destination(path), path)
        for bad in (path + "?next=/", "//example.org" + path, path.replace("7.", "8."),
                    reverse("admin_application", args=[invitation_signer().sign("7")]),
                    reverse("wash_invitation", args=[token])):
            self.assertEqual(safe_destination(bad), reverse("welcome"))

    @override_settings(APPCARWASH_INVITATION_SIGNING_KEY="")
    def test_missing_key(self):
        self.assertEqual(self.client.get("/invite/admin/invalid/").status_code, 404)

    def test_relationships(self):
        self.assertTrue(WashAdmin._meta.get_field("application").one_to_one)
        for model, fields in ((WashAdmin, ("wash", "user", "application")),
                              (WashAdminRequest, ("wash", "applicant", "reviewed_by"))):
            for name in fields:
                self.assertIs(model._meta.get_field(name).remote_field.on_delete, models.PROTECT)


class AdminFixtures:
    def setUp(self):
        super().setUp()
        self.owner = User.objects.create(mobile="09120000000")
        self.other = User.objects.create(mobile="09130000000")
        self.person = User.objects.create(mobile="09140000000")
        self.inviter = Marketer.objects.create(user=self.other)
        self.wash = self.make_wash(self.owner, "کارواش آبی")
        self.second = self.make_wash(self.other, "کارواش سبز")
        self.owner_client = self.signed(self.owner)
        self.person_client = self.signed(self.person)
        self.url = self.invite(self.wash)
        self.data = {"full_name": "  سارا حسینی  ", "mobile": "۰۹۱۴۰۰۰۰۰۰۰"}

    def make_wash(self, owner, name):
        registration = CarWashEnrollmentRequest.objects.create(
            applicant=owner, inviter=self.inviter, first_name="نام", last_name="مالک",
            mobile=owner.mobile, wash_name=name, address="تهران", latitude=35, longitude=51,
            status="Approved", reviewed_at=timezone.now(),
        )
        return CarWash.objects.create(
            enrollment=registration, name=name, manager_first_name="نام", manager_last_name="مالک",
            manager_mobile=owner.mobile, address="تهران", latitude=35, longitude=51,
        )

    def signed(self, user, strict=False):
        client = Client(enforce_csrf_checks=strict)
        client.force_login(user)
        session = client.session
        session["preview_mobile"] = user.mobile
        session.save()
        return client

    def invite(self, wash):
        return reverse("admin_application", args=[invitation_signer(salt=ADMIN_SALT).sign(str(wash.pk))])

    def submit(self):
        self.assertEqual(self.person_client.post(self.url, self.data).status_code, 302)
        return WashAdminRequest.objects.get(wash=self.wash, status="Pending")

    def review(self, item, decision="approve"):
        url = reverse("admin_review", args=[item.wash_id, item.pk])
        return self.owner_client.post(url, {"decision": decision})

    def approve(self):
        item = self.submit()
        self.assertEqual(self.review(item).status_code, 302)
        return WashAdmin.objects.get(application=item)


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"})
class WashAdminTests(AdminFixtures, TestCase):
    def test_stable_link_and_reuse(self):
        path = reverse("admin_invitation", args=[self.wash.pk])
        for _ in range(2):
            page = self.owner_client.get(path)
            self.assertContains(page, self.url)
            self.assertIn("no-store", page.headers["Cache-Control"])
        self.assertNotEqual(self.url, self.invite(self.second))
        for client in (self.person_client, self.signed(self.other)):
            self.assertContains(client.get(self.url), self.wash.name)
        self.assertEqual(self.client.get(self.url[:-2] + "xx/").status_code, 404)

    def test_otp_destination(self):
        self.assertRedirects(self.client.get(self.url), "/?next=" + self.url)
        with patch("accounts.models.secrets.randbelow", return_value=1234):
            page = self.client.post("/", {"mobile": self.person.mobile})
        response = self.client.post("/", {"stage": "verify", "code": "01234", "number": page.context["number"]})
        self.assertRedirects(response, self.url)

    def test_validation_and_identity(self):
        for values in ({"full_name": " "}, {"mobile": self.owner.mobile}, {"mobile": ""},
                       {"full_name": "آ" * 301}):
            response = self.person_client.post(self.url, {**self.data, **values})
            self.assertContains(response, 'role="alert"')
        for values in ({"wash": self.second.pk}, {"status": "Approved"}, {"mobile": ["a", "b"]}):
            self.assertEqual(self.person_client.post(self.url, {**self.data, **values}).status_code, 400)
        self.assertFalse(WashAdminRequest.objects.exists())

    def test_owner_and_inactive_owner(self):
        self.assertEqual(self.owner_client.post(self.url, self.data).status_code, 403)
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertEqual(self.person_client.post(self.url, self.data).status_code, 404)
        self.assertFalse(WashAdminRequest.objects.exists())

    def test_pending_is_per_wash_and_does_not_expire(self):
        with patch("accounts.models.timezone.now", return_value=timezone.now() - timedelta(days=400)):
            # Keep the session timestamp independent from this historical fixture.
            WashAdminRequest.objects.create(wash=self.wash, applicant=self.person,
                                            full_name="نام قبلی", mobile=self.person.mobile)
        item = self.submit()
        self.assertEqual(item.full_name, "نام قبلی")
        self.assertContains(self.person_client.get(self.url), "مهلت انقضا ندارد")
        self.person_client.post(self.invite(self.second), self.data)
        self.assertEqual(WashAdminRequest.objects.count(), 2)

    def test_owner_can_reject_old_pending_admin_application(self):
        submitted_at = timezone.now() - timedelta(days=400)
        with patch("accounts.models.timezone.now", return_value=submitted_at):
            item = WashAdminRequest.objects.create(wash=self.wash, applicant=self.person,
                                                   full_name="نام قبلی", mobile=self.person.mobile)

        self.assertEqual(self.review(item, "reject").status_code, 302)

        item.refresh_from_db()
        self.assertEqual(item.submitted_at, submitted_at)
        self.assertEqual((item.status, item.reviewed_by_id), ("Rejected", self.owner.pk))
        self.assertGreater(item.reviewed_at, submitted_at)
        self.assertFalse(WashAdmin.objects.filter(wash=self.wash, user=self.person).exists())

    def test_review_history_and_reapply(self):
        item = self.submit()
        self.assertEqual((item.full_name, item.mobile), ("سارا حسینی", self.person.mobile))
        self.assertContains(self.owner_client.get(reverse("admin_requests", args=[self.wash.pk])), item.full_name)
        self.assertEqual(self.review(item, "reject").status_code, 302)
        self.assertEqual(self.review(item).status_code, 409)
        self.assertFalse(WashAdmin.objects.exists())
        self.assertNotEqual(self.submit().pk, item.pk)
        item.refresh_from_db()
        self.assertEqual((item.status, item.reviewed_by), ("Rejected", self.owner))
        self.assertIsNotNone(item.reviewed_at)

    def test_rollback_and_inactive_applicant(self):
        item = self.submit()
        with patch.object(WashAdmin.objects, "create", side_effect=IntegrityError):
            self.assertEqual(self.review(item).status_code, 409)
        User.objects.filter(pk=self.person.pk).update(is_active=False)
        self.assertEqual(self.review(item).status_code, 409)
        item.refresh_from_db()
        self.assertEqual(item.status, "Pending")
        self.assertIsNone(item.reviewed_by_id)
        self.assertFalse(WashAdmin.objects.exists())

    def test_scope_and_csrf(self):
        item = self.submit()
        review = reverse("admin_review", args=[self.wash.pk, item.pk])
        for route in ("admin_list", "admin_requests", "admin_invitation", "admin_review"):
            url = review if route == "admin_review" else reverse(route, args=[self.wash.pk])
            self.assertEqual(self.person_client.get(url).status_code, 404)
            self.assertEqual(self.client.get(url).status_code, 302)
        foreign = reverse("admin_review", args=[self.second.pk, item.pk])
        self.assertEqual(self.signed(self.other).post(foreign, {"decision": "approve"}).status_code, 404)
        self.assertEqual(self.signed(self.owner, True).post(review, {"decision": "approve"}).status_code, 403)
        self.assertEqual(self.signed(self.person, True).post(self.url, self.data).status_code, 403)
        self.assertEqual(self.review(item, "invalid").status_code, 400)
        self.assertEqual(self.owner_client.put(review).status_code, 405)
        self.assertContains(self.owner_client.get(review), "بلی")
        self.assertFalse(WashAdmin.objects.exists())

    def test_access_and_explicit_status(self):
        listing = reverse("admin_list", args=[self.wash.pk])
        self.assertContains(self.owner_client.get(listing), "هنوز مدیری")
        member = self.approve()
        self.assertContains(self.owner_client.get(listing), member.application.full_name)
        self.assertTrue(member.is_active)
        self.assertEqual(self.review(member.application, "reject").status_code, 409)
        status = reverse("admin_status", args=[self.wash.pk, member.pk])
        home = reverse("admin_home", args=[self.wash.pk])
        self.assertEqual(self.owner_client.get(status).status_code, 405)
        self.assertEqual(self.signed(self.owner, True).post(status, {"state": "deactivate"}).status_code, 403)
        self.assertEqual(self.person_client.post(status, {"state": "deactivate"}).status_code, 404)
        self.assertEqual(self.owner_client.post(status, {"state": "toggle"}).status_code, 400)
        self.assertRedirects(self.person_client.get(reverse("admin_dashboard")), home)
        for label in ("خانه", "حساب من", "میانگین امتیاز", "تعداد شرکت‌کنندگان", "درخواست مشتری"):
            self.assertContains(self.person_client.get(home), label)
        self.assertEqual(self.person_client.get(reverse("owner_washes")).status_code, 403)
        self.person_client.post(self.url, self.data)
        for _ in range(2):
            self.assertRedirects(self.owner_client.post(status, {"state": "deactivate"}), listing)
        self.assertEqual(self.person_client.get(home).status_code, 404)
        self.assertEqual(self.person_client.get(reverse("admin_dashboard")).status_code, 403)
        self.person_client.post(self.url, self.data)
        self.assertEqual(WashAdminRequest.objects.count(), 1)
        self.assertEqual(self.owner_client.get(listing).context["inactive"], 1)
        self.owner_client.post(status, {"state": "activate"})
        self.assertEqual(self.person_client.get(home).status_code, 200)

    def test_multiple_memberships_and_roles(self):
        member = self.approve()
        Marketer.objects.create(user=self.person)
        self.person_client.post(self.invite(self.second), self.data)
        other = self.signed(self.other)
        item = WashAdminRequest.objects.get(wash=self.second)
        other.post(reverse("admin_review", args=[self.second.pk, item.pk]), {"decision": "approve"})
        page = self.person_client.get(reverse("admin_dashboard"))
        for wash in (self.wash, self.second):
            self.assertContains(page, wash.name)
        bad = reverse("admin_status", args=[self.second.pk, member.pk])
        self.assertEqual(other.post(bad, {"state": "deactivate"}).status_code, 404)
        self.owner_client.post(reverse("admin_status", args=[self.wash.pk, member.pk]), {"state": "deactivate"})
        self.assertRedirects(self.person_client.get(reverse("admin_dashboard")),
                             reverse("admin_home", args=[self.second.pk]))
        self.assertEqual(self.person_client.get(reverse("marketer_dashboard")).status_code, 200)

    def test_database_constraints(self):
        item = self.submit()
        with self.assertRaises(IntegrityError), transaction.atomic():
            WashAdminRequest.objects.create(wash=self.wash, applicant=self.person,
                                            full_name="تکراری", mobile=self.person.mobile)
        with self.assertRaises(IntegrityError), transaction.atomic():
            WashAdminRequest.objects.filter(pk=item.pk).update(status="Approved")
        self.review(item)
        with self.assertRaises(IntegrityError), transaction.atomic():
            WashAdminRequest.objects.filter(pk=item.pk).update(status="Rejected")
        with self.assertRaises(IntegrityError), transaction.atomic():
            WashAdmin.objects.create(wash=self.wash, user=self.person, application=item)


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"})
class WashAdminConcurrencyTests(AdminFixtures, TransactionTestCase):
    def race(self, user, url, payloads):
        clients = [self.signed(user) for _ in payloads]
        start = Barrier(len(clients), timeout=15)

        def worker(client, data):
            try:
                synchronized = [False]
                # Wait at the actual row lock, after session authentication.
                def synchronize(execute, sql, params, many, context):
                    if "FOR UPDATE" in sql and not start.broken and not synchronized[0]:
                        synchronized[0] = True
                        start.wait()
                    return execute(sql, params, many, context)

                with connection.execute_wrapper(synchronize):
                    return client.post(url, data).status_code
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            results = [pool.submit(worker, client, data) for client, data in zip(clients, payloads)]
            return sorted(result.result(timeout=30) for result in results)

    def test_parallel_submissions(self):
        self.assertEqual(self.race(self.person, self.url, [self.data, self.data]), [302, 302])
        self.assertEqual(WashAdminRequest.objects.count(), 1)

    def test_parallel_status_reports(self):
        url = reverse("wash_status", args=[self.wash.pk])
        responses = self.race(self.owner, url, [{"status": "Busy"}, {"status": "Quiet"}])
        self.assertEqual(responses, [302, 302])
        reports = list(CarWashStatus.objects.order_by("id"))
        self.assertCountEqual([row.status for row in reports], ["Quiet", "Busy"])
        self.assertEqual(CarWashStatus.current_for(self.wash.pk), reports[-1])

    def test_parallel_decisions(self):
        item = self.submit()
        url = reverse("admin_review", args=[self.wash.pk, item.pk])
        self.assertEqual(self.race(self.owner, url, [{"decision": "approve"}, {"decision": "reject"}]), [302, 409])
        item.refresh_from_db()
        self.assertEqual(WashAdmin.objects.count(), int(item.status == "Approved"))
        self.assertEqual(item.reviewed_by, self.owner)


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"})
class WashStatusTests(AdminFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.path = reverse("wash_status", args=[self.wash.pk])
        self.home = reverse("owner_wash_dashboard", args=[self.wash.pk])

    def test_options_history_and_refresh(self):
        initial = self.owner_client.get(self.path)
        self.assertContains(initial, "وضعیت اعلام نشده است")
        self.assertContains(initial, 'aria-pressed="false"', count=3)
        self.assertIn("no-store", initial["Cache-Control"])
        for n, (value, label, wait) in enumerate([
            ("Quiet", "خلوت", "کمتر از نیم ساعت"),
            ("Moderate", "کمی شلوغ", "کمتر از یک ساعت"),
            ("Busy", "شلوغ", "بیش از یک ساعت"),
        ], 1):
            self.assertRedirects(self.owner_client.post(self.path, {"status": value}), self.path)
            page = self.owner_client.get(self.path)
            self.assertContains(page, 'aria-pressed="true"', count=1)
            self.assertEqual(page.context["report"].status, value)
            home = self.owner_client.get(self.home)
            self.assertContains(home, label)
            self.assertContains(home, wait + " در صف انتظار")
            self.assertEqual(CarWashStatus.objects.count(), n)
            self.assertTrue(timezone.is_aware(page.context["report"].reported_at))
            self.assertEqual(page.context["report"].reported_by, self.owner)

    def test_exact_expiry_and_renewal(self):
        start = timezone.now() - timedelta(hours=2)
        for offset, value in [(0, "Quiet"), (45, "Busy"), (50, "Busy")]:
            last = start + timedelta(minutes=offset)
            report = CarWashStatus.objects.create(wash=self.wash, reported_by=self.owner,
                                                   reported_at=last, status=value)
            with patch("accounts.models.timezone.now", return_value=last):
                self.assertEqual(CarWashStatus.current_for(self.wash.pk), report)
        expiry = last + timedelta(hours=1)
        for delta in (-1_000_000, -1, 0, 1, 60_000_000):
            with patch("accounts.models.timezone.now", return_value=expiry + timedelta(microseconds=delta)):
                self.assertEqual(CarWashStatus.current_for(self.wash.pk), report if delta < 0 else None)
        self.assertContains(self.owner_client.get(self.home), "اعلام نشده")
        self.assertEqual(CarWashStatus.objects.count(), 3)

    def test_same_value_renews_and_timestamp_ties_use_id(self):
        for _ in range(2):
            self.assertEqual(self.owner_client.post(self.path, {"status": "Quiet"}).status_code, 302)
        first, second = CarWashStatus.objects.order_by("id")
        self.assertGreaterEqual(second.reported_at, first.reported_at)
        latest = CarWashStatus.objects.create(wash=self.wash, reported_by=self.owner,
                                               status="Busy", reported_at=second.reported_at)
        self.assertEqual(CarWashStatus.current_for(self.wash.pk), latest)

    def test_owner_isolation_and_roles(self):
        self.approve()
        SuperAdmin.objects.create(user=self.person)
        for client in (self.person_client, self.signed(self.other)):
            self.assertEqual(client.get(self.path).status_code, 404)
            self.assertEqual(client.post(self.path, {"status": "Busy"}).status_code, 404)
        self.assertRedirects(self.client.get(self.path), "/?next=" + self.path, fetch_redirect_response=False)
        self.assertEqual(safe_destination(self.path), self.path)
        self.assertEqual(safe_destination(self.path + "?next=/"), reverse("welcome"))
        for pk in (0, 2**63, self.second.pk):
            url = reverse("wash_status", args=[pk])
            self.assertEqual(self.owner_client.post(url, {"status": "Busy"}).status_code, 404)
        self.assertFalse(CarWashStatus.objects.exists())
        other = self.make_wash(self.owner, "کارواش دیگر")
        self.owner_client.post(self.path, {"status": "Busy"})
        self.assertIsNone(CarWashStatus.current_for(other.pk))
        self.owner_client.post(reverse("wash_status", args=[other.pk]), {"status": "Quiet"})
        self.assertEqual(CarWashStatus.current_for(self.wash.pk).status, "Busy")
        self.assertEqual(CarWashStatus.current_for(other.pk).status, "Quiet")
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertEqual(self.owner_client.post(self.path, {"status": "Busy"}).status_code, 302)
        self.assertEqual(CarWashStatus.objects.count(), 2)

    def test_csrf_methods_and_invalid_payloads(self):
        self.assertEqual(self.signed(self.owner, True).post(self.path, {"status": "Busy"}).status_code, 403)
        self.assertEqual(self.owner_client.put(self.path).status_code, 405)
        self.assertEqual(self.owner_client.head(self.path).status_code, 200)
        for data in ({}, {"status": "Unreported"}, {"status": ["Quiet", "Busy"]},
                     {"status": "Quiet", "wash_id": self.second.pk},
                     {"status": "Busy", "reported_by": self.other.pk},
                     {"status": "Busy", "reported_at": "2000-01-01"}):
            self.assertEqual(self.owner_client.post(self.path, data).status_code, 400)
        self.assertFalse(CarWashStatus.objects.exists())

    def test_database_rejects_invalid_and_modified_reports(self):
        rows = CarWashStatus.objects.filter(wash=self.wash)
        rows.create(wash=self.wash, reported_by=self.owner, status="Busy")
        with self.assertRaises(IntegrityError), transaction.atomic():
            rows.create(wash=self.wash, reported_by=self.owner, status="Invalid")
        with self.assertRaises(IntegrityError), transaction.atomic():
            rows.create(wash=self.wash, reported_by=self.person, status="Quiet")
        with self.assertRaises(IntegrityError), transaction.atomic():
            rows.update(status="Quiet")
        with self.assertRaises(IntegrityError), transaction.atomic():
            rows.delete()
        self.assertEqual(rows.get().status, "Busy")


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   APPCARWASH_QR_BASE_URL="https://wash.example",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"})
class WashQRTests(AdminFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.page = reverse("wash_qr", args=[self.wash.pk])
        self.svg = reverse("wash_qr_svg", args=[self.wash.pk])
        self.scan = urlsplit(qr_target(self.wash)).path

    def test_printable_stable_svg(self):
        page = self.owner_client.get(self.page)
        self.assertContains(page, self.wash.name)
        self.assertContains(page, self.svg, count=2)
        image = self.owner_client.get(self.svg)
        self.assertEqual(image["Content-Type"], "image/svg+xml")
        self.assertIn("attachment;", image["Content-Disposition"])
        self.assertIn("no-store", image["Cache-Control"])
        root = ElementTree.fromstring(image.content)
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
        self.assertEqual(root.get("width"), root.get("height"))
        self.assertNotIn(b"<script", image.content)
        self.assertTrue(qr_target(self.wash).startswith("https://wash.example/scan/"))
        with self.settings(SECRET_KEY="different-session-key"):
            self.assertEqual(qr_target(self.wash), "https://wash.example" + self.scan)
        self.assertEqual(self.owner_client.get(self.svg, HTTP_HOST="localhost").content, image.content)
        other = self.make_wash(self.owner, "دیگر")
        self.assertNotEqual(self.owner_client.get(reverse("wash_qr_svg", args=[other.pk])).content,
                            image.content)

    def test_owner_only(self):
        self.approve()
        for path in (self.page, self.svg):
            self.assertEqual(self.client.get(path).status_code, 302)
            self.assertEqual(self.person_client.get(path).status_code, 404)
            self.assertEqual(self.signed(self.other).get(path).status_code, 404)
            self.assertEqual(self.owner_client.post(path).status_code, 405)
            self.assertEqual(safe_destination(path), path)
        self.assertEqual(self.owner_client.get(reverse("wash_qr", args=[self.second.pk])).status_code, 404)
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertEqual(self.owner_client.get(self.svg).status_code, 302)

    def test_missing_or_unsafe_configuration(self):
        for base in ("", "http://example.org", "https://user@example.org", "https://a.org/?q=1"):
            with self.settings(APPCARWASH_QR_BASE_URL=base):
                self.assertEqual(self.owner_client.get(self.svg).status_code, 503)
        with self.settings(APPCARWASH_INVITATION_SIGNING_KEY=""):
            self.assertEqual(self.owner_client.get(self.page).status_code, 503)
            self.assertEqual(self.client.get(self.scan).status_code, 404)

    def test_signature_isolation_and_invalid_requests(self):
        for token in (invitation_signer().sign(str(self.wash.pk)),
                      invitation_signer(salt=ADMIN_SALT).sign(str(self.wash.pk)),
                      invitation_signer(salt=QR_SALT).sign(str(2**63 - 1)), "bad"):
            self.assertEqual(self.client.get(reverse("qr_scan", args=[token])).status_code, 404)
        self.assertEqual(self.client.get(self.scan[:-1] + "x/").status_code, 404)
        self.assertEqual(self.client.head(self.scan).status_code, 405)
        self.assertEqual(self.client.post(self.scan).status_code, 405)
        self.assertNotIn("qr_scan", self.client.session)
        self.assertEqual(safe_destination(self.scan), reverse("welcome"))

    def test_scan_survives_otp_without_renewal(self):
        dest = self.client.get(self.scan).url
        before = self.client.session["qr_scan"]
        self.assertRedirects(self.client.get(dest), "/?next=" + dest)
        old_key = self.client.session.session_key
        with patch("accounts.models.secrets.randbelow", return_value=1234):
            issue = self.client.post("/", {"mobile": self.person.mobile})
        result = self.client.post("/", {"stage": "verify", "number": issue.context["number"], "code": "01234"})
        self.assertRedirects(result, dest)
        self.assertNotEqual(self.client.session.session_key, old_key)
        self.assertContains(self.client.get(dest), self.wash.name)
        self.assertEqual(before, self.client.session["qr_scan"])
        self.assertEqual(safe_destination(dest + "?next=/"), reverse("welcome"))

    def test_expiry_and_rescan(self):
        now = timezone.now()
        with patch("accounts.views.timezone.now", return_value=now):
            dest = self.person_client.get(self.scan).url
        for seconds, expected in ((3599.999999, 200), (3600, 410), (3601, 410)):
            with patch("accounts.views.timezone.now", return_value=now + timedelta(seconds=seconds)):
                self.assertEqual(self.person_client.get(dest).status_code, expected)
        new = self.person_client.get(self.scan).url
        self.assertNotEqual(dest, new)
        self.assertEqual(self.person_client.get(new).status_code, 200)

    def test_session_and_wash_isolation(self):
        dest = self.person_client.get(self.scan).url
        self.assertEqual(self.owner_client.get(dest).status_code, 410)
        new = self.person_client.get(urlsplit(qr_target(self.second)).path).url
        self.assertEqual(self.person_client.get(dest).status_code, 410)
        page = self.person_client.get(new)
        self.assertContains(page, self.second.name)
        self.assertNotContains(page, self.wash.name)
        self.assertIn("no-store", page["Cache-Control"])


class RegistrationFixtures(AdminFixtures):
    def joined(self, user, wash, days=2):
        from uuid import uuid4
        at = timezone.now() - timedelta(days=days)
        row = CustomerRequest.objects.create(customer=user, wash=wash, full_name="مشتری", mobile=user.mobile,
                                             scan_id=uuid4(), submitted_at=at)
        row.status, row.reviewed_by, row.reviewed_at = "Approved", self.owner, at
        row.save()
        member = CustomerMembership.objects.create(customer=user, wash=wash, registration=row, joined_at=at)
        Visit.objects.create(membership=member, request=row, approved_at=at)
        return member

    def scan(self, client, wash):
        return client.get(urlsplit(qr_target(wash)).path).url

    def register(self, client=None, user=None, wash=None):
        client = client or self.person_client
        url = self.scan(client, wash or self.wash)
        data = {"full_name": "مشتری اول", "mobile": (user or self.person).mobile}
        self.assertRedirects(client.post(url, data), url)
        return CustomerRequest.objects.get(customer=user or self.person, status="Pending")

    def detail(self, item):
        return reverse("customer_review", args=[item.wash_id, item.pk])


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   APPCARWASH_QR_BASE_URL="https://wash.example",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"})
class NavigationTests(RegistrationFixtures, TestCase):
    def assert_menu(self, response, urls, active):
        self.assertEqual(response.status_code, 200)
        markup = response.content.decode().split("<nav ", 1)[1].split("</nav>", 1)[0]
        nav = ElementTree.fromstring("<nav " + markup + "</nav>")
        self.assertEqual([link.get("href") for link in nav.findall("a")], urls)
        self.assertEqual([link.get("href") for link in nav.findall("a")
                          if "current" in link.get("class").split()], [active] if active else [])

    def test_owner_links_and_review_stay_in_selected_wash(self):
        item = self.register()
        urls = [reverse(name, args=[self.wash.pk]) for name in (
            "owner_wash_dashboard", "wash_customer_groups", "wash_qr", "admin_requests",
        )] + [reverse("welcome") + "#account"]
        for url in urls[:-1]:
            self.assert_menu(self.owner_client.get(url), urls, url)
        self.assert_menu(self.owner_client.get(self.detail(item)), urls, urls[3])
        self.assertEqual(self.person_client.get(urls[1]).status_code, 404)

    def test_admin_home_and_review_do_not_expose_owner_actions(self):
        self.approve()
        home = reverse("admin_home", args=[self.wash.pk])
        urls = [home, reverse("welcome") + "#account"]
        self.assert_menu(self.person_client.get(home), urls, home)
        item = self.register(self.signed(self.other), self.other)
        self.assert_menu(self.person_client.get(self.detail(item)), urls, home)
        self.assertEqual(self.person_client.get(reverse("admin_home", args=[self.second.pk])).status_code, 404)

    def test_system_and_marketer_menus_are_separate(self):
        SuperAdmin.objects.create(user=self.other)
        client = self.signed(self.other)
        home = reverse("welcome")
        account = home + "#account"
        self.assert_menu(client.get(home), [home, reverse("marketer_requests"), account], home)
        panel = reverse("marketer_dashboard")
        self.assert_menu(client.get(panel), [
            panel, reverse("marketer_washes"), reverse("wash_enrollment_requests"), account,
        ], panel)

    def test_scan_respects_customer_panel_access(self):
        page = self.scan(self.person_client, self.wash)
        home = reverse("welcome")
        self.assert_menu(self.person_client.get(page), [home, home + "#account"], None)
        self.joined(self.person, self.wash)
        urls = [reverse(name) for name in (
            "customer_dashboard", "customer_washes", "customer_survey_inbox", "customer_account",
        )]
        self.assert_menu(self.person_client.get(page), urls, None)
        for url in urls:
            self.assert_menu(self.person_client.get(url), urls, url)


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   APPCARWASH_QR_BASE_URL="https://wash.example",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"})
class RegistrationTests(RegistrationFixtures, TestCase):
    def test_promo_preference_is_independent_per_membership(self):
        first = self.joined(self.person, self.wash)
        second = self.joined(self.person, self.second)
        second_registration_id = second.registration_id
        second_history = Visit.objects.filter(membership=second).order_by("pk")
        visit_fields = ("pk", "request_id", "approved_at")
        original_history = list(second_history.values_list(*visit_fields))

        first.promo_enabled = False
        first.save(update_fields=["promo_enabled"])

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.promo_enabled)
        self.assertTrue(second.promo_enabled)
        self.assertEqual((second.customer_id, second.wash_id, second.registration_id),
                         (self.person.pk, self.second.pk, second_registration_id))
        self.assertEqual(list(second_history.values_list(*visit_fields)), original_history)

    def test_visit_limit_and_approval(self):
        m = self.joined(self.person, self.wash, 1)
        boundary = m.joined_at + timedelta(hours=24)
        start = boundary - timedelta(minutes=5)
        with patch("accounts.views.timezone.now", return_value=start):
            url = self.scan(self.person_client, self.wash)
        with patch("accounts.views.timezone.now", return_value=boundary - timedelta(microseconds=1)):
            self.assertEqual(self.person_client.post(url, {"action": "visit"}).status_code, 409)
        with patch("accounts.views.timezone.now", return_value=boundary):
            self.assertRedirects(self.person_client.post(url, {"action": "visit"}), url)
        row = CustomerRequest.objects.get(kind="Visit")
        review = reverse("visit_review", args=[self.wash.pk, row.pk])
        self.assertEqual(self.owner_client.get(self.detail(row)).status_code, 404)
        self.assertEqual(self.signed(self.other).get(review).status_code, 404)
        self.assertEqual(self.signed(self.owner, True).post(review, {"decision": "approve"}).status_code, 403)
        self.assertContains(self.owner_client.get(review), "ثبت مراجعه")
        self.assertEqual(self.person_client.post(self.scan(self.person_client, self.second), self.data).status_code, 409)
        at = row.deadline - timedelta(microseconds=1)
        with patch("accounts.views.timezone.now", return_value=at):
            self.assertRedirects(self.owner_client.post(review, {"decision": "approve"}), review)
        self.assertEqual(self.owner_client.post(review, {"decision": "approve"}).status_code, 409)
        self.assertEqual(CustomerMembership.objects.count(), 1)
        self.assertEqual(Visit.objects.filter(membership=m).count(), 2)
        self.assertEqual(Visit.objects.get(request=row).approved_at, at)
        self.assertEqual(Visit.next_allowed(m), at + timedelta(hours=24))

    def test_visit_cancel_reject_and_expire(self):
        m = self.joined(self.person, self.wash)
        url = self.scan(self.person_client, self.wash)
        self.assertRedirects(self.person_client.post(url, {"action": "cancel"}), reverse("welcome"))
        self.assertFalse(CustomerRequest.objects.filter(kind="Visit").exists())
        for action in ("reject", "expire"):
            self.assertRedirects(self.person_client.post(url, {"action": "visit"}), url)
            row = CustomerRequest.objects.get(status="Pending")
            review = reverse("visit_review", args=[self.wash.pk, row.pk])
            if action == "reject":
                self.assertRedirects(self.owner_client.post(review, {"decision": "reject"}), review)
            else:
                with patch("accounts.views.timezone.now", return_value=row.deadline):
                    self.assertEqual(self.owner_client.post(review, {"decision": "approve"}).status_code, 409)
                    self.assertEqual(CustomerRequest.objects.get(pk=row.pk).status, "Expired")
        self.assertEqual(Visit.objects.get().approved_at, m.joined_at)

    def test_visit_membership_qr_and_fields(self):
        url = self.scan(self.person_client, self.second)
        self.assertEqual(self.person_client.post(url, {"action": "visit"}).status_code, 400)
        self.joined(self.person, self.wash)
        start = timezone.now()
        with patch("accounts.views.timezone.now", return_value=start):
            url = self.scan(self.person_client, self.wash)
        self.assertEqual(self.person_client.post(url, {"action": "visit", "wash": 2}).status_code, 400)
        with patch("accounts.views.timezone.now", return_value=start + timedelta(hours=1)):
            self.assertEqual(self.person_client.post(url, {"action": "visit"}).status_code, 410)
        self.assertFalse(CustomerRequest.objects.filter(kind="Visit").exists())

    def test_visits_are_per_wash_and_admin_must_remain_active(self):
        admin = self.approve()
        self.joined(self.other, self.wash)
        self.joined(self.other, self.second, 0)
        client = self.signed(self.other)
        self.assertEqual(client.post(self.scan(client, self.second), {"action": "visit"}).status_code, 409)
        self.assertEqual(client.post(self.scan(client, self.wash), {"action": "visit"}).status_code, 302)
        row = CustomerRequest.objects.get(status="Pending")
        review = reverse("visit_review", args=[self.wash.pk, row.pk])
        self.assertContains(self.person_client.get(reverse("admin_home", args=[self.wash.pk])), review)
        WashAdmin.objects.filter(pk=admin.pk).update(is_active=False)
        self.assertEqual(self.person_client.post(review, {"decision": "approve"}).status_code, 404)
        with patch.object(Visit.objects, "create", side_effect=IntegrityError), self.assertRaises(IntegrityError):
            self.owner_client.post(review, {"decision": "approve"})
        self.assertEqual(CustomerRequest.objects.get(pk=row.pk).status, "Pending")
        self.assertEqual(Visit.objects.count(), 2)

    def test_mobile_validation_csrf_and_scan_replacement(self):
        dashboard = self.owner_client.get(reverse("owner_wash_dashboard", args=[self.wash.pk]))
        self.assertContains(dashboard, qr_target(self.wash))
        url = self.scan(self.person_client, self.wash)
        self.assertContains(self.person_client.get(url), "readonly")
        for bad in ({"mobile": self.owner.mobile}, {"full_name": " "}, {"wash": 2},
                    {"mobile": [self.person.mobile, self.person.mobile]}):
            self.assertIn(self.person_client.post(url, self.data | bad).status_code, (200, 400))
        strict = self.signed(self.person, strict=True)
        self.assertEqual(strict.post(self.scan(strict, self.wash), self.data).status_code, 403)
        self.scan(self.person_client, self.second)
        self.assertEqual(self.person_client.post(url, self.data).status_code, 410)
        self.assertFalse(CustomerRequest.objects.exists())

    def test_scan_submission_limit(self):
        start = timezone.now()
        with patch("accounts.views.timezone.now", return_value=start):
            url = self.scan(self.person_client, self.wash)
        end = start + timedelta(hours=1)
        for offset in (0, 1):
            with patch("accounts.views.timezone.now", return_value=end + timedelta(microseconds=offset)):
                self.assertEqual(self.person_client.post(url, self.data).status_code, 410)
        with patch("accounts.views.timezone.now", return_value=end - timedelta(microseconds=1)):
            self.assertEqual(self.person_client.post(url, self.data).status_code, 302)

    def test_pending_global_reject_and_retry(self):
        item = self.register()
        other = self.scan(self.person_client, self.second)
        self.assertContains(self.person_client.get(other), "درخواست قبلی")
        self.assertEqual(self.person_client.post(other, self.data).status_code, 409)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomerRequest.objects.create(wash=self.second, customer=self.person, scan_id=item.scan_id,
                                           full_name="مشتری", mobile=self.person.mobile)
        self.assertRedirects(self.owner_client.post(self.detail(item), {"decision": "reject"}), self.detail(item))
        self.assertFalse(Visit.objects.exists())
        self.assertFalse(CustomerMembership.objects.exists())
        self.assertRedirects(self.person_client.post(other, self.data), other)
        self.assertEqual(CustomerRequest.objects.get(status="Pending").wash, self.second)

    def test_rejection_same_scan(self):
        url = self.scan(self.person_client, self.wash)
        self.person_client.post(url, self.data)
        item = CustomerRequest.objects.get()
        self.owner_client.post(self.detail(item), {"decision": "reject"})
        self.assertContains(self.person_client.get(url), "درخواست رد شد")
        self.assertRedirects(self.person_client.post(url, self.data), url)
        self.assertEqual(CustomerRequest.objects.count(), 2)

    def test_approval_boundary_first_visit_and_isolation(self):
        item = self.register()
        at = item.deadline - timedelta(microseconds=1)
        with patch("accounts.views.timezone.now", return_value=at):
            self.assertEqual(self.owner_client.post(self.detail(item), {"decision": "approve"}).status_code, 302)
        item.refresh_from_db()
        member = CustomerMembership.objects.get(registration=item)
        visit = Visit.objects.get(request=item, membership=member)
        self.assertEqual((at, at, at), (item.reviewed_at, member.joined_at, visit.approved_at))
        self.assertTrue(member.promo_enabled)
        self.assertEqual(item.reviewed_by, self.owner)
        self.assertEqual(self.owner_client.post(self.detail(item), {"decision": "reject"}).status_code, 409)
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomerRequest.objects.filter(pk=item.pk).update(status="Rejected")
        new = self.scan(self.person_client, self.wash)
        self.assertContains(self.person_client.get(new), "عضو این کارواش")
        self.assertEqual(self.person_client.post(new, self.data).status_code, 409)
        other = self.register(wash=self.second)
        self.signed(self.other).post(self.detail(other), {"decision": "approve"})
        self.assertEqual(CustomerMembership.objects.filter(customer=self.person).count(), 2)
        self.assertEqual(Visit.objects.filter(membership=member).count(), 1)

    def test_expiry_no_get_write_late_decision(self):
        item = self.register()
        with patch("accounts.views.timezone.now", return_value=item.deadline):
            self.assertContains(self.owner_client.get(self.detail(item)), "مهلت ۲۴ ساعته")
            self.assertNotContains(self.owner_client.get(reverse("customer_requests", args=[self.wash.pk])),
                                   item.full_name)
            item.refresh_from_db()
            self.assertEqual(item.status, "Pending")
            for action in ("approve", "reject"):
                self.assertEqual(self.owner_client.post(self.detail(item), {"decision": action}).status_code, 409)
        self.assertEqual(CustomerRequest.objects.get().status, "Expired")
        self.assertFalse(CustomerMembership.objects.exists())
        self.assertFalse(Visit.objects.exists())

    def test_expiry_requires_rescan_and_releases_global_slot(self):
        item = self.register()
        with patch("accounts.views.timezone.now", return_value=item.deadline - timedelta(minutes=5)):
            early = self.scan(self.person_client, self.second)
        with patch("accounts.views.timezone.now", return_value=item.deadline):
            self.assertEqual(self.person_client.post(early, self.data).status_code, 410)
            self.register(wash=self.second)
        item.refresh_from_db()
        self.assertEqual(item.status, "Expired")

    def test_manager_permissions_and_csrf(self):
        admin = self.approve()
        item = self.register(self.signed(self.other), self.other)
        url = self.detail(item)
        self.assertContains(self.person_client.get(url), item.mobile)
        self.assertEqual(self.person_client.get(reverse("customer_requests", args=[self.wash.pk])).status_code, 404)
        data = {"decision": "approve"}
        self.assertEqual(self.signed(self.owner, True).post(url, data).status_code, 403)
        self.assertEqual(self.owner_client.post(url, data | {"wash": 1}).status_code, 400)
        self.assertEqual(self.signed(self.other).get(reverse("customer_review", args=[self.second.pk, item.pk])).status_code, 404)
        WashAdmin.objects.filter(pk=admin.pk).update(is_active=False)
        self.assertEqual(self.person_client.post(url, data).status_code, 404)
        WashAdmin.objects.filter(pk=admin.pk).update(is_active=True)
        self.assertRedirects(self.person_client.post(url, data), url)
        self.assertEqual(Visit.objects.count(), 1)

    def test_self_review_forbidden(self):
        item = self.register(self.owner_client, self.owner)
        self.assertEqual(self.owner_client.get(self.detail(item)).status_code, 404)
        self.assertEqual(self.owner_client.post(self.detail(item), {"decision": "approve"}).status_code, 404)
        self.assertFalse(Visit.objects.exists())

    def test_rollback_on_visit_failure(self):
        item = self.register()
        with patch.object(Visit.objects, "create", side_effect=IntegrityError), self.assertRaises(IntegrityError):
            self.owner_client.post(self.detail(item), {"decision": "approve"})
        self.assertFalse(CustomerMembership.objects.exists())
        self.assertEqual(CustomerRequest.objects.get().status, "Pending")


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   APPCARWASH_QR_BASE_URL="https://wash.example",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"})
class SurveyTests(RegistrationFixtures, TestCase):
    def test_registration_and_repeat_approval_unlock_their_own_surveys(self):
        registration = self.register()
        scan = reverse("qr_destination", args=[registration.scan_id])
        self.assertNotContains(self.person_client.get(scan), "نظرسنجی پس از مراجعه")
        self.owner_client.post(self.detail(registration), {"decision": "approve"})
        first = Visit.objects.get(request=registration)
        first_url = reverse("customer_survey", args=[first.pk])
        self.assertContains(self.person_client.get(scan), first_url)

        with patch("accounts.views.timezone.now", return_value=first.approved_at + timedelta(hours=25)):
            self.assertContains(self.person_client.get(scan), first_url)
            repeat_scan = self.scan(self.person_client, self.wash)
            self.assertRedirects(self.person_client.post(repeat_scan, {"action": "visit"}), repeat_scan)
            repeat = CustomerRequest.objects.get(kind="Visit")
            review = reverse("visit_review", args=[self.wash.pk, repeat.pk])
            self.owner_client.post(review, {"decision": "approve"})
            repeat_url = reverse("customer_survey", args=[Visit.objects.get(request=repeat).pk])
            self.assertContains(self.person_client.get(repeat_scan), repeat_url)
            inbox = self.person_client.get(reverse("customer_survey_inbox"))
            self.assertContains(inbox, first_url)
            self.assertContains(inbox, repeat_url)

    def test_validation_csrf_and_immutable_receipt(self):
        visit = Visit.objects.get(membership=self.joined(self.person, self.wash))
        url = reverse("customer_survey", args=[visit.pk])
        client = self.signed(self.person, strict=True)
        page = client.get(url)
        self.assertIn("no-store", page.headers["Cache-Control"])
        self.assertEqual(client.post(url, {"rating": "1"}).status_code, 403)
        csrf = {"csrfmiddlewaretoken": client.cookies["csrftoken"].value}
        for data in ({}, {"rating": "0"}, {"rating": "6"}, {"rating": "2.0"},
                     {"rating": ["2", "3"]}, {"rating": "2", "comment": "ا" * 2001}):
            with self.subTest(data=data.keys()):
                self.assertEqual(client.post(url, csrf | data).status_code, 400)
        self.assertFalse(Survey.objects.exists())
        self.assertContains(client.post(url, csrf | {"rating": "5", "comment": "<script>"},
                                       follow=True), "امتیاز ثبت‌شده: ۵ از ۵")
        self.assertRedirects(client.post(url, csrf | {"rating": "1"}), url)
        self.assertEqual(Survey.objects.values_list("rating", "comment").get(), (5, "<script>"))
        self.assertNotContains(client.get(url), "<script>")

    def test_visit_ownership_and_unapproved_requests(self):
        membership = self.joined(self.person, self.wash)
        visit = Visit.objects.get(membership=membership)
        url = reverse("customer_survey", args=[visit.pk])
        self.assertRedirects(Client().get(url), f"/?next={url}", fetch_redirect_response=False)
        self.assertEqual(safe_destination(url), url)
        self.assertEqual(self.owner_client.get(url).status_code, 404)
        self.assertEqual(self.owner_client.post(url, {"rating": "3"}).status_code, 404)
        self.assertNotContains(self.owner_client.get(reverse("customer_survey_inbox")), url)

        scan = self.scan(self.person_client, self.wash)
        self.person_client.post(scan, {"action": "visit"})
        item = CustomerRequest.objects.get(status="Pending")
        # A visit linked to an unapproved request must never authorize a survey.
        bad_visit = Visit.objects.create(membership=membership, request=item, approved_at=timezone.now())
        bad_url = reverse("customer_survey", args=[bad_visit.pk])
        self.assertEqual(self.person_client.post(bad_url, {"rating": "3"}).status_code, 404)
        review = reverse("visit_review", args=[self.wash.pk, item.pk])
        self.owner_client.post(review, {"decision": "reject"})
        self.assertEqual(self.person_client.get(bad_url).status_code, 404)
        self.assertFalse(Survey.objects.exists())

    def test_managers_see_only_their_wash_aggregates(self):
        admin = self.approve()
        first = Visit.objects.get(membership=self.joined(self.person, self.wash))
        second = Visit.objects.get(membership=self.joined(self.other, self.wash))
        scan = self.scan(self.person_client, self.wash)
        self.person_client.post(scan, {"action": "visit"})
        request = CustomerRequest.objects.get(kind="Visit")
        self.owner_client.post(reverse("visit_review", args=[self.wash.pk, request.pk]), {"decision": "approve"})
        repeat = Visit.objects.get(request=request)
        for visit, client, rating in ((first, self.person_client, "4"), (repeat, self.person_client, "5"),
                                      (second, self.signed(self.other), "3")):
            url = reverse("customer_survey", args=[visit.pk])
            payload = {"rating": rating, "comment": "Private survey comment"} if visit == first else {"rating": rating}
            self.assertRedirects(client.post(url, payload), url)
        self.assertEqual(Survey.objects.get(visit=second).comment, "")
        owner_url = reverse("owner_wash_dashboard", args=[self.wash.pk])
        admin_url = reverse("admin_home", args=[self.wash.pk])
        for response in (self.owner_client.get(owner_url), self.person_client.get(admin_url)):
            self.assertEqual(response.context["survey_summary"], {"average": 4.0, "participants": 2})
            self.assertNotContains(response, "Private survey comment")
        second_url = reverse("owner_wash_dashboard", args=[self.second.pk])
        self.assertEqual(self.owner_client.get(second_url).status_code, 404)
        second_owner = self.signed(self.other)
        self.assertEqual(second_owner.get(second_url).context["survey_summary"],
                         {"average": None, "participants": 0})
        other_visit = Visit.objects.get(membership=self.joined(self.person, self.second))
        other_url = reverse("customer_survey", args=[other_visit.pk])
        self.assertRedirects(self.person_client.post(other_url, {"rating": "1"}), other_url)
        self.assertEqual(second_owner.get(second_url).context["survey_summary"],
                         {"average": 1.0, "participants": 1})
        self.assertEqual(self.owner_client.get(owner_url).context["survey_summary"],
                         {"average": 4.0, "participants": 2})
        WashAdmin.objects.filter(pk=admin.pk).update(is_active=False)
        self.assertEqual(self.person_client.get(admin_url).status_code, 404)

    def test_database_enforces_rating_range(self):
        visit = Visit.objects.get(membership=self.joined(self.person, self.wash))
        for invalid in (0, 6):
            with self.assertRaises(IntegrityError), transaction.atomic():
                Survey.objects.create(visit=visit, rating=invalid)


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   APPCARWASH_QR_BASE_URL="https://wash.example",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000", "09150000000"})
class WashCustomerGroupsTests(RegistrationFixtures, TestCase):
    # This UTC instant falls on May 31 in Tehran, so the one- and three-month cutoffs clamp.
    reported_at = datetime(2024, 5, 30, 21, 30, tzinfo=datetime_timezone.utc)
    tehran = ZoneInfo("Asia/Tehran")

    def at(self, month, day):
        return datetime(2024, month, day, 1, tzinfo=self.tehran)

    def add_request(self, user, wash, at, kind, status):
        request = CustomerRequest.objects.create(
            customer=user, wash=wash, full_name="مشتری آزمایشی", mobile=user.mobile,
            scan_id=uuid4(), submitted_at=at - timedelta(minutes=10), kind=kind,
        )
        if status != CustomerRequest.Status.PENDING:
            reviewed = status in (CustomerRequest.Status.APPROVED, CustomerRequest.Status.REJECTED)
            request.status = status
            request.reviewed_by = wash.enrollment.applicant if reviewed else None
            request.reviewed_at = at if reviewed else None
            request.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        return request

    def history(self, customer, visits, wash=None, promo=True):
        wash = wash or self.wash
        registration = self.add_request(customer, wash, visits[0], "Registration", "Approved")
        membership = CustomerMembership.objects.create(
            customer=customer, wash=wash, registration=registration, joined_at=visits[0], promo_enabled=promo,
        )
        Visit.objects.create(membership=membership, request=registration, approved_at=visits[0])
        for at in visits[1:]:
            request = self.add_request(customer, wash, at, "Visit", "Approved")
            Visit.objects.create(membership=membership, request=request, approved_at=at)
        return membership

    def assert_groups(self, cases, wash=None):
        groups = CustomerGroups((wash or self.wash).pk, self.reported_at)
        expected = {}
        for group in groups.Group:
            members = {member.pk for member, keys in cases if group in keys}
            expected[group.value] = len(members)
            self.assertSetEqual(set(groups.members(group).values_list("pk", flat=True)), members, group.value)
        with self.assertNumQueries(1):
            self.assertEqual(groups.counts(), expected)

    def test_six_spec_examples_overlap_opt_out_and_distinct_dashboard_total(self):
        cases = (
            ([self.at(5, 24)], {"active", "new"}),
            ([self.at(5, 11), self.at(5, 17), self.at(5, 23)], {"active", "new", "loyal"}),
            ([self.at(5, 31).replace(year=2023), self.at(4, 21), self.at(5, 1),
              self.at(5, 7), self.at(5, 19)], {"active", "loyal"}),
            ([self.at(3, 31)], {"active", "at_risk"}),
            ([self.at(2, 29)], {"active", "at_risk"}),
            ([self.at(2, 28)], {"lost"}),
        )
        memberships = []
        for index, (visits, keys) in enumerate(cases):
            customer = User.objects.create(mobile=f"0900000002{index}")
            memberships.append((self.history(customer, visits, promo=index != 1), keys))
        self.assert_groups(memberships)
        with self.assertNumQueries(1):
            self.assertEqual(CustomerGroups(self.second.pk, self.reported_at).counts(),
                             dict.fromkeys(CustomerGroups.Group.values, 0))
        page = self.owner_client.get(reverse("owner_wash_dashboard", args=[self.wash.pk]))
        self.assertEqual(page.context["customer_count"], 6)
        self.assertContains(page, f'href="{reverse("wash_customer_groups", args=[self.wash.pk])}"')
        with self.assertRaises(ValueError):
            CustomerGroups(self.wash.pk, self.reported_at).members("unknown")

    def test_month_cutoffs_and_three_visit_threshold(self):
        tick = timedelta(microseconds=1)
        one, two, three = self.at(4, 30), self.at(3, 31), self.at(2, 29)
        cases = (
            ([one - tick], {"active"}), ([one], {"active", "new"}), ([one + tick], {"active", "new"}),
            ([two - tick], {"active", "at_risk"}), ([two], {"active", "at_risk"}), ([two + tick], {"active"}),
            ([three - tick], {"lost"}), ([three], {"active", "at_risk"}), ([three + tick], {"active", "at_risk"}),
            ([three, self.at(3, 2), self.at(3, 4)], {"active", "at_risk", "loyal"}),
            ([three - tick, self.at(3, 2), self.at(3, 4)], {"active", "at_risk"}),
            ([self.reported_at], {"active", "new"}), ([self.reported_at + tick], set()),
        )
        memberships = []
        for index, (visits, keys) in enumerate(cases):
            customer = User.objects.create(mobile=f"090000001{index:02d}")
            memberships.append((self.history(customer, visits), keys))
        self.assert_groups(memberships)

    def test_wash_isolation_and_invalid_visits(self):
        recent = self.history(self.person, [self.at(5, 24)])
        old = self.history(self.person, [self.at(2, 15)], self.second)
        wrong_wash = self.add_request(self.person, self.wash, self.at(5, 26), "Visit", "Approved")
        wrong_customer = self.add_request(self.owner, self.second, self.at(5, 26), "Visit", "Approved")
        for request in (wrong_wash, wrong_customer):
            Visit.objects.create(membership=old, request=request, approved_at=self.at(5, 26))
        for status in ("Rejected", "Expired", "Pending"):
            request = self.add_request(self.person, self.second, self.at(5, 24), "Visit", status)
            Visit.objects.create(membership=old, request=request, approved_at=self.at(5, 24))
        self.assert_groups([(recent, {"active", "new"})])
        self.assert_groups([(old, {"lost"})], self.second)

    def test_owner_only_read_access_and_targeted_dom(self):
        self.approve()
        SuperAdmin.objects.create(user=self.other)
        path = reverse("wash_customer_groups", args=[self.wash.pk])
        self.assertEqual(safe_destination(path), path)
        self.assertRedirects(Client().get(path), f"/?next={path}", fetch_redirect_response=False)
        self.assertEqual(self.person_client.get(path).status_code, 404)
        self.assertEqual(self.signed(self.other).get(path).status_code, 404)
        self.assertEqual(self.owner_client.get(reverse("wash_customer_groups", args=[self.second.pk])).status_code, 404)
        self.assertEqual(self.owner_client.post(path).status_code, 405)
        for bad_pk in (0, 2**63):
            self.assertEqual(self.owner_client.get(reverse("wash_customer_groups", args=[bad_pk])).status_code, 404)
        with CaptureQueriesContext(connection) as queries:
            response = self.owner_client.get(path)
        self.assertEqual(sum("accounts_visit" in query["sql"] for query in queries), 1)
        self.assertContains(response, 'lang="fa" dir="rtl"')
        self.assertIn("no-store", response.headers["Cache-Control"])
        for group in CustomerGroups.Group.values:
            self.assertContains(response, reverse("wash_group_message", args=[self.wash.pk, group]))
        self.assertContains(response, "۰ <small>نفر</small>", count=5)
        self.assertContains(response, self.wash.name)
        self.assertNotContains(response, self.second.name)
        self.assertNotContains(response, self.person.mobile)
        html = response.content.decode()
        positions = [html.index(f'id="customer-group-{group}"') for group in CustomerGroups.Group.values]
        self.assertEqual(positions, sorted(positions))
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertEqual(self.owner_client.get(path).status_code, 302)


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   APPCARWASH_QR_BASE_URL="https://wash.example",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000", "09150000000"})
class CustomerPanelTests(RegistrationFixtures, TestCase):
    profile = "/customer/profile/"
    verify = "/customer/profile/mobile/"
    new_mobile = "09150000000"

    def issue_change(self, client=None):
        client = client or self.person_client
        with patch("accounts.models.secrets.randbelow", return_value=12345):
            return client.post(self.profile, {"full_name": "نام تازه", "mobile": self.new_mobile})

    def test_inbox_history_is_private_ordered_and_read_only(self):
        url = reverse("customer_survey_inbox")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.joined(self.person, self.wash, days=4)
        with CaptureQueriesContext(connection) as single:
            response = self.person_client.get(url)
        self.assertContains(response, "تأیید شد.")
        now = timezone.now()
        submitted = now - timedelta(days=2)
        for wash, kind in ((self.wash, "Visit"), (self.second, "Registration")):
            rejected = CustomerRequest.objects.create(
                customer=self.person, wash=wash, kind=kind, full_name="مشتری", mobile=self.person.mobile,
                scan_id=uuid4(), submitted_at=submitted,
            )
            rejected.status = "Rejected"
            rejected.reviewed_by = self.owner if wash == self.wash else self.other
            rejected.reviewed_at = submitted
            rejected.save()
        item = CustomerRequest.objects.create(
            customer=self.person, wash=self.wash, kind="Visit", full_name="مشتری", mobile=self.person.mobile,
            scan_id=uuid4(), submitted_at=now - CustomerRequest.lifetime,
        )
        with patch("accounts.models.timezone.now", return_value=now), CaptureQueriesContext(connection) as many:
            response = self.person_client.get(url)
        self.assertEqual(len(many), len(single))
        self.assertTrue(all(q["sql"].lstrip().upper().startswith("SELECT") for q in many))
        self.assertEqual([r.pk for r in response.context["request_history"]],
                         list(CustomerRequest.objects.order_by("-pk").values_list("pk", flat=True)))
        self.assertContains(response, self.second.name)
        self.assertContains(response, "رد شد.", count=2)
        self.assertContains(response, "منقضی شد.")
        self.assertContains(response, "درخواست ثبت مراجعه", count=2)
        self.assertNotContains(response, "پیامی ندارید")
        item.refresh_from_db()
        self.assertEqual(item.status, "Pending")
        self.assertContains(self.owner_client.get(url), "پیامی ندارید")

    def test_inbox_before_expiry_escapes_wash_name(self):
        item = self.register()
        self.wash.name = "<b>آزمون</b>"
        self.wash.save(update_fields=["name"])
        with patch("accounts.models.timezone.now", return_value=item.deadline - timedelta(microseconds=1)):
            response = self.person_client.get(reverse("customer_survey_inbox"))
        self.assertContains(response, "&lt;b&gt;آزمون&lt;/b&gt;")
        self.assertContains(response, "در انتظار بررسی است.")
        self.assertNotContains(response, "منقضی شد.")

    def test_dashboard_destination_and_empty_memberships(self):
        self.assertEqual(self.person_client.get("/customer/").status_code, 403)
        self.assertContains(self.person_client.get("/customer/surveys/"), "پیامی ندارید")
        self.register()
        self.assertContains(self.person_client.get("/customer/"), "کارواش‌های من")
        self.assertContains(self.person_client.get("/customer/washes/"), "عضویت تأییدشده ندارید")
        inbox = self.person_client.get("/customer/surveys/")
        self.assertContains(inbox, "در انتظار بررسی است.")
        self.assertNotContains(inbox, "پیامی ندارید")
        guest = Client()
        with patch("accounts.models.secrets.randbelow", return_value=12345):
            otp = guest.post("/", {"mobile": self.person.mobile})
        data = {"number": otp.context["number"], "stage": "verify", "code": "12345"}
        self.assertRedirects(guest.post("/", data), "/customer/")
        entry = reverse("customer_wash_detail", args=[self.wash.pk])
        self.assertEqual(safe_destination(entry), entry)

    def test_batched_washes_visits_status_and_details_isolation(self):
        first = self.joined(self.person, self.wash)
        self.joined(self.person, self.second)
        self.joined(self.other, self.wash)
        now = timezone.now()
        CarWashStatus.objects.create(wash=self.wash, reported_by=self.owner, status="Busy",
                                     reported_at=now - timedelta(hours=1))
        report = CarWashStatus.objects.create(wash=self.second, reported_by=self.other, status="Quiet",
                                              reported_at=now - timedelta(minutes=59))
        with patch("accounts.views.timezone.now", return_value=now), CaptureQueriesContext(connection) as captured:
            response = self.person_client.get("/customer/washes/")
        rows = {row.pk: row for row in response.context["memberships"]}
        self.assertEqual([row.visit_count for row in rows.values()], [1, 1])
        self.assertEqual(rows[first.pk].latest_visit, first.joined_at)
        self.assertEqual(rows[first.pk].status_display["remaining_ms"], 0)
        self.assertEqual(next(row for row in rows.values() if row.wash_id == report.wash_id)
                         .status_display["remaining_ms"], 60000)
        self.assertEqual(sum('FROM "accounts_customermembership"' in query["sql"] for query in captured), 1)
        detail = reverse("customer_wash_detail", args=[self.wash.pk])
        self.assertContains(self.person_client.get(detail), "destination=35.000000%2C51.000000")
        self.assertEqual(self.owner_client.get(detail).status_code, 404)

    def test_preference_and_name_writes_require_csrf_and_preserve_history(self):
        first = self.joined(self.person, self.wash)
        second = self.joined(self.person, self.second)
        path = reverse("customer_wash_detail", args=[self.wash.pk])
        strict = self.signed(self.person, strict=True)
        self.assertEqual(strict.post(path, {"promo_enabled": "no"}).status_code, 403)
        self.assertEqual(strict.post(self.profile, {"full_name": "نام تازه", "mobile": self.person.mobile}).status_code, 403)
        self.assertEqual(self.owner_client.post(path, {"promo_enabled": "no"}).status_code, 404)
        self.assertEqual(self.person_client.post(path, {"promo_enabled": ["yes", "no"]}).status_code, 400)
        self.assertRedirects(self.person_client.post(path, {"promo_enabled": "no"}), path)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.promo_enabled)
        self.assertTrue(second.promo_enabled)
        self.assertRedirects(self.person_client.post(self.profile, {
            "full_name": "  نام تازه  ", "mobile": "۰۹۱۴۰۰۰۰۰۰۰",
        }), self.profile)
        self.person.refresh_from_db()
        self.assertEqual(self.person.full_name, "نام تازه")
        self.assertEqual(first.registration.full_name, "مشتری")

    def test_mobile_change_preserves_multi_role_identity_and_revokes_other_session(self):
        first = self.joined(self.person, self.wash)
        visit = Visit.objects.get(membership=first)
        Survey.objects.create(visit=visit, rating=4)
        Marketer.objects.create(user=self.person)
        other_session = self.signed(self.person)
        old_key = self.person_client.session.session_key
        page = self.issue_change()
        self.assertTemplateUsed(page, "accounts/verify.html")
        self.assertRedirects(other_session.post(self.verify, {"stage": "verify", "code": "12345"}), self.profile)
        payload = {"stage": "verify", "code": "۱۲۳۴۵"}
        self.assertRedirects(self.person_client.post(self.verify, payload), self.profile)
        self.assertNotEqual(self.person_client.session.session_key, old_key)
        self.assertEqual(self.person_client.session[SESSION_KEY], str(self.person.pk))
        self.assertRedirects(other_session.get("/marketer/"), "/?next=/marketer/", fetch_redirect_response=False)
        self.assertRedirects(self.person_client.post(self.verify, payload), self.profile)
        self.person.refresh_from_db()
        self.assertEqual((self.person.mobile, self.person.full_name), (self.new_mobile, "نام تازه"))
        self.assertEqual(User.objects.count(), 3)
        self.assertEqual(Survey.objects.get(visit=visit).rating, 4)
        self.assertEqual(first.registration.mobile, "09140000000")
        self.assertTrue(Marketer.objects.filter(user=self.person).exists())
        self.assertContains(self.person_client.get("/customer/surveys/"), "نظرسنجی پس از مراجعه")

    def test_mobile_change_does_not_accept_login_codes_or_exceed_attempt_limit(self):
        self.joined(self.person, self.wash)
        with patch("accounts.models.secrets.randbelow", return_value=12345):
            challenge, _, _ = MobileOTP.issue(self.new_mobile)
        self.assertFalse(MobileOTP.verify(self.new_mobile, challenge, "12345", purpose=MobileOTP.Purpose.MOBILE_CHANGE))
        self.assertContains(self.issue_change(), "ارسال مجدد ۵ دقیقه")
        MobileOTP.objects.filter(pk=self.new_mobile).update(sent_at=timezone.now() - timedelta(minutes=5))
        self.assertTemplateUsed(self.issue_change(), "accounts/verify.html")
        otp = MobileOTP.objects.get(pk=self.new_mobile)
        self.assertFalse(MobileOTP.verify(self.new_mobile, otp.challenge, "12345"))
        request = {"stage": "verify", "code": "99999"}
        for _ in range(5):
            self.assertContains(self.person_client.post(self.verify, request), "کد تأیید نادرست")
        self.assertContains(self.person_client.post(self.verify, {**request, "code": "12345"}), "کد تأیید نادرست")
        otp.refresh_from_db()
        self.assertEqual(otp.failures, 5)
        self.person.refresh_from_db()
        self.assertEqual(self.person.mobile, "09140000000")

    def test_expiry_and_target_taken_after_dispatch(self):
        self.joined(self.person, self.wash)
        self.issue_change()
        sent_at = MobileOTP.objects.get(pk=self.new_mobile).sent_at
        request = {"stage": "verify", "code": "12345"}
        with patch("accounts.models.timezone.now", return_value=sent_at + timedelta(minutes=5)):
            self.assertContains(self.person_client.post(self.verify, request), "کد تأیید نادرست یا منقضی")
            with patch("accounts.models.secrets.randbelow", return_value=12345):
                self.person_client.post(self.verify, {**request, "stage": "resend"})
            User.objects.create(mobile=self.new_mobile)
            self.assertContains(self.person_client.post(self.verify, request), "تغییر شماره انجام نشد")
        self.person.refresh_from_db()
        self.assertEqual(self.person.mobile, "09140000000")
        self.assertEqual(MobileOTP.objects.get(pk=self.new_mobile).digest, "")


class GroupMessageFixtures(RegistrationFixtures):
    endpoint = "https://push.example.test/customer"
    public_key = urlsafe_b64encode(b"\x04" + bytes(range(64))).decode().rstrip("=")
    auth_key = urlsafe_b64encode(bytes(range(16))).decode().rstrip("=")
    synthetic_mobile = "09000000096"
    body = "پیشنهاد <script>نمونه</script>\nبرای مشتری"

    def setUp(self):
        super().setUp()
        self.member = self.joined(self.person, self.wash)
        self.compose = reverse("wash_group_message", args=[self.wash.pk, "active"])

    def confirm(self, body=None):
        body = self.body if body is None else body
        review = self.owner_client.post(self.compose, {"body": body, "action": "review"})
        self.assertEqual(review.status_code, 200)
        return {"confirmation": review.context["confirmation"], "body": body, "action": "send"}

    def enable_test_push(self):
        self.person.mobile = self.synthetic_mobile
        self.person.save(update_fields=["mobile"])
        self.person_client = self.signed(self.person)
        config = override_settings(
            WEB_PUSH_PUBLIC_KEY=self.public_key, WEB_PUSH_TEST_MOBILES={self.synthetic_mobile},
            WEB_PUSH_TEST_ENDPOINTS={self.endpoint},
        )
        config.enable()
        self.addCleanup(config.disable)
        route = reverse("customer_push_subscription")
        data = {"endpoint": self.endpoint, "p256dh": self.public_key, "auth": self.auth_key}
        self.assertEqual(self.person_client.post(route, data).status_code, 200)
        return route, data


@override_settings(
    APPCARWASH_INVITATION_SIGNING_KEY="group-message-test-key", LOCAL_OTP_PREVIEW=True,
    PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000", "09000000095", "09000000096"},
)
class GroupMessageTests(GroupMessageFixtures, TestCase):
    def test_promo_preference_round_trip_between_message_and_wash(self):
        elsewhere = self.joined(self.person, self.second)
        self.owner_client.post(self.compose, self.confirm())
        detail = reverse("customer_promo_message", args=[GroupMessage.objects.get().pk])
        wash_detail = reverse("customer_wash_detail", args=[self.wash.pk])
        inbox = reverse("customer_survey_inbox")
        for value, enabled in (("no", False), ("yes", True)):
            self.assertRedirects(self.person_client.post(detail, {"promo_enabled": value}), detail)
            self.assertEqual(self.person_client.get(wash_detail).context["membership"].promo_enabled, enabled)
        for value, enabled in (("no", False), ("yes", True)):
            self.assertRedirects(self.person_client.post(wash_detail, {"promo_enabled": value}), wash_detail)
            self.assertEqual(self.person_client.get(detail).context["membership"].promo_enabled, enabled)
        self.person_client.post(detail, {"promo_enabled": "no"})
        self.assertContains(self.person_client.get(inbox), detail)
        self.assertContains(self.person_client.get(detail), "&lt;script&gt;")
        elsewhere.refresh_from_db()
        self.assertTrue(elsewhere.promo_enabled)

    def test_promo_message_preference_requires_recipient_and_csrf(self):
        self.joined(self.other, self.wash)
        CustomerMembership.objects.filter(customer=self.other, wash=self.wash).update(promo_enabled=False)
        self.owner_client.post(self.compose, self.confirm())
        detail = reverse("customer_promo_message", args=[GroupMessage.objects.get().pk])
        strict = self.signed(self.person, strict=True)
        self.assertEqual(strict.post(detail, {"promo_enabled": "no"}).status_code, 403)
        self.assertEqual(self.signed(self.other).post(detail, {"promo_enabled": "yes"}).status_code, 404)
        self.assertEqual(self.owner_client.post(detail, {"promo_enabled": "no"}).status_code, 404)
        for invalid in ({}, {"promo_enabled": "off"}, {"promo_enabled": ["yes", "no"]},
                        {"promo_enabled": "no", "wash_id": self.second.pk}):
            self.assertEqual(self.person_client.post(detail, invalid).status_code, 400)
        self.member.refresh_from_db()
        self.assertTrue(self.member.promo_enabled)
        self.assertFalse(CustomerMembership.objects.get(customer=self.other, wash=self.wash).promo_enabled)
        self.assertContains(strict.get(detail), 'name="csrfmiddlewaretoken"')
        self.assertRedirects(strict.post(detail, {
            "promo_enabled": "no", "csrfmiddlewaretoken": strict.cookies[settings.CSRF_COOKIE_NAME].value,
        }), detail)
        self.member.refresh_from_db()
        self.assertFalse(self.member.promo_enabled)

    def test_message_opt_out_blocks_new_delivery_and_reactivation_does_not_replay(self):
        self.enable_test_push()
        self.owner_client.post(self.compose, self.confirm())
        original = GroupMessage.objects.get()
        detail = reverse("customer_promo_message", args=[original.pk])
        queued = claim_delivery()
        self.assertRedirects(self.person_client.post(detail, {"promo_enabled": "no"}), detail)
        with patch("accounts.web_push.send_to_provider") as send:
            dispatch_delivery(queued, send)
            send.assert_not_called()
        queued.refresh_from_db()
        self.assertEqual(queued.status, WebPushDelivery.Status.SKIPPED)

        other = self.joined(self.other, self.wash)
        self.assertEqual(self.owner_client.post(self.compose, self.confirm("While opted out")).status_code, 302)
        suppressed = GroupMessage.objects.get(body="While opted out")
        self.assertEqual(suppressed.recipients.get().membership_id, other.pk)
        self.assertEqual(WebPushDelivery.objects.count(), 1)

        self.assertRedirects(self.person_client.post(detail, {"promo_enabled": "yes"}), detail)
        self.assertIsNone(claim_delivery())
        self.assertEqual(
            list(GroupMessageRecipient.for_customer(self.person.pk).values_list("message_id", flat=True)),
            [original.pk],
        )
        self.assertEqual(self.person_client.get(
            reverse("customer_promo_message", args=[suppressed.pk]),
        ).status_code, 404)
        self.assertEqual(self.owner_client.post(self.compose, self.confirm("After reactivation")).status_code, 302)
        fresh = claim_delivery()
        self.assertEqual(fresh.recipient.message.body, "After reactivation")
        dispatch_delivery(fresh, lambda sub, delivery_id: (201, 0))
        fresh.refresh_from_db()
        self.assertEqual(fresh.status, WebPushDelivery.Status.ACCEPTED)

    def test_owner_consent_inbox_and_no_replay(self):
        excluded = self.joined(self.other, self.wash)
        CustomerMembership.objects.filter(pk=excluded.pk).update(promo_enabled=False)
        self.joined(self.person, self.second)
        self.assertEqual(self.person_client.get(self.compose).status_code, 404)
        self.assertEqual(self.signed(self.other).post(self.compose, {"action": "send"}).status_code, 404)
        self.assertEqual(self.owner_client.get(self.compose).context["recipient_count"], 1)
        data = self.confirm()
        sent = self.owner_client.post(self.compose, data)
        result = self.owner_client.get(sent.url)
        self.assertEqual(result.context["result"]["recipients"], 1)
        self.assertEqual(result.context["without_push"], 1)
        self.assertRedirects(self.owner_client.post(self.compose, data), sent.url)
        message = GroupMessage.objects.get()
        self.assertEqual(message.recipients.get().membership_id, self.member.pk)
        detail = reverse("customer_promo_message", args=[message.pk])
        self.assertContains(self.person_client.get(reverse("customer_survey_inbox")), detail)
        viewed = self.person_client.get(detail)
        self.assertContains(viewed, "&lt;script&gt;")
        self.assertNotContains(viewed, "<script>")
        self.assertEqual(self.signed(self.other).get(detail).status_code, 404)
        self.assertEqual(self.owner_client.get(detail).status_code, 404)
        self.person_client.post(reverse("customer_wash_detail", args=[self.wash.pk]), {"promo_enabled": "no"})
        self.assertEqual(self.person_client.get(detail).status_code, 200)

    @override_settings(PREVIEW_PORT=8001)
    def test_acceptance_in_app_delivery_excludes_nonsynthetic_members(self):
        self.joined(self.other, self.wash)
        self.person.mobile = self.synthetic_mobile
        self.person.save(update_fields=["mobile"])
        self.assertEqual(self.owner_client.get(self.compose).context["recipient_count"], 1)
        sent = self.owner_client.post(self.compose, self.confirm())
        self.assertEqual(sent.status_code, 302)
        self.assertEqual(GroupMessageRecipient.objects.get().membership_id, self.member.pk)

    def test_form_limits_csrf_and_confirmation_integrity(self):
        for body in (" ", "🧽" * 2001, "invalid\x00"):
            self.assertEqual(self.owner_client.post(self.compose, {"body": body, "action": "review"}).status_code, 400)
        data = self.confirm("🧽" * 1998 + "\r\nب")
        owner = self.signed(self.owner, strict=True)
        self.assertEqual(owner.post(self.compose, data).status_code, 403)
        self.assertEqual(self.owner_client.post(self.compose, {**data, "body": "edited"}).status_code, 400)
        self.assertEqual(self.owner_client.post(self.compose, {**data, "confirmation": "invalid"}).status_code, 400)
        self.assertEqual(self.owner_client.post(self.compose, {**data, "action": ["review", "send"]}).status_code, 400)
        self.assertFalse(GroupMessage.objects.exists())
        self.assertEqual(self.owner_client.post(self.compose, data).status_code, 302)
        self.assertEqual(len(GroupMessage.objects.get().body), 2000)

    def test_same_size_changed_set_requires_new_confirmation(self):
        data = self.confirm()
        self.joined(self.other, self.wash)
        CustomerMembership.objects.filter(pk=self.member.pk).update(promo_enabled=False)
        changed = self.owner_client.post(self.compose, data)
        self.assertTrue(changed.context["confirmation_changed"])
        self.assertEqual(changed.context["recipient_count"], 1)
        self.assertFalse(GroupMessage.objects.exists())
        self.assertEqual(self.owner_client.post(
            self.compose, {**data, "confirmation": changed.context["confirmation"]},
        ).status_code, 302)
        self.assertEqual(GroupMessageRecipient.objects.get().membership.customer_id, self.other.pk)

    def test_empty_recipient_set_and_atomic_rollback(self):
        data = self.confirm()
        with patch("accounts.views.enqueue_push", side_effect=RuntimeError("test rollback")):
            with self.assertRaises(RuntimeError):
                self.owner_client.post(self.compose, data)
        self.assertFalse(GroupMessage.objects.exists())
        self.assertFalse(GroupMessageRecipient.objects.exists())
        CustomerMembership.objects.filter(pk=self.member.pk).update(promo_enabled=False)
        response = self.owner_client.post(self.compose, data)
        self.assertEqual(response.context["recipient_count"], 0)
        self.assertNotIn("confirmation", response.context)
        self.assertFalse(GroupMessage.objects.exists())

    def test_subscription_and_worker_are_bound_to_active_session(self):
        route, data = self.enable_test_push()
        stranger = self.joined(self.other, self.wash)
        self.other.mobile = "09000000095"
        self.other.save(update_fields=["mobile"])
        with override_settings(WEB_PUSH_TEST_MOBILES={self.synthetic_mobile, self.other.mobile}):
            self.assertEqual(self.signed(self.other).post(route, data).status_code, 409)
        self.assertEqual(self.person_client.post(route, {**data, "endpoint": "https://127.0.0.1/x"}).status_code, 400)
        self.assertEqual(self.owner_client.post(self.compose, self.confirm()).status_code, 302)
        job = claim_delivery()
        dispatch_delivery(job, lambda sub, delivery_id: (201, 0))
        url = reverse("customer_push_delivery", args=[job.pk])
        self.assertEqual(self.person_client.get(url).status_code, 200)
        self.assertEqual(self.signed(self.person).get(url).status_code, 404)
        self.assertEqual(self.signed(self.other).get(url).status_code, 404)
        self.assertEqual(Client().get(url).status_code, 404)
        self.assertEqual(WebPushDelivery.objects.get().status, WebPushDelivery.Status.ACCEPTED)
        self.assertEqual(self.person_client.post(reverse("logout"), {"confirm": "yes"}).status_code, 302)
        self.assertFalse(WebPushSubscription.objects.get().active)
        self.assertEqual(self.person_client.get(url).status_code, 404)
        with self.assertRaises(IntegrityError), transaction.atomic():
            WebPushDelivery.objects.create(
                recipient=GroupMessageRecipient.objects.get(membership=stranger),
                subscription=WebPushSubscription.objects.get(),
            )

    def test_opt_out_and_expiration_do_not_remove_in_app_message(self):
        route, data = self.enable_test_push()
        self.owner_client.post(self.compose, self.confirm())
        first = claim_delivery()
        CustomerMembership.objects.filter(pk=self.member.pk).update(promo_enabled=False)
        with patch("accounts.web_push.send_to_provider") as send:
            dispatch_delivery(first, send)
            send.assert_not_called()
        self.assertEqual(WebPushDelivery.objects.get(pk=first.pk).status, WebPushDelivery.Status.SKIPPED)
        CustomerMembership.objects.filter(pk=self.member.pk).update(promo_enabled=True)
        self.owner_client.post(self.compose, self.confirm())
        expired = claim_delivery()
        dispatch_delivery(expired, lambda sub, delivery_id: (410, 0))
        self.assertEqual(WebPushDelivery.objects.get(pk=expired.pk).status, WebPushDelivery.Status.FAILED)
        self.assertFalse(WebPushSubscription.objects.get().active)
        self.assertEqual(self.person_client.post(route, data).status_code, 409)
        self.assertEqual(GroupMessageRecipient.for_customer(self.person.pk).count(), 2)

    def test_bounded_retries_and_ambiguous_provider_failure(self):
        self.enable_test_push()
        self.owner_client.post(self.compose, self.confirm())
        for index in range(3):
            job = claim_delivery()
            dispatch_delivery(job, lambda sub, delivery_id: (429, 300))
            job.refresh_from_db()
            self.assertEqual(job.attempts, index + 1)
            self.assertIsNone(claim_delivery())
            if index < 2:
                self.assertEqual(job.status, WebPushDelivery.Status.PENDING)
                self.assertGreater(job.next_attempt_at, timezone.now() + timedelta(seconds=290))
                WebPushDelivery.objects.update(next_attempt_at=timezone.now())
        self.assertEqual(job.status, WebPushDelivery.Status.FAILED)
        self.owner_client.post(self.compose, self.confirm())
        job = claim_delivery()
        dispatch_delivery(job, send_to_provider)
        self.assertEqual(WebPushDelivery.objects.get(pk=job.pk).status, WebPushDelivery.Status.FAILED)
        self.owner_client.post(self.compose, self.confirm())
        job = claim_delivery()
        dispatch_delivery(job, lambda sub, delivery_id: (None, 0))
        self.assertEqual(WebPushDelivery.objects.get(pk=job.pk).status, WebPushDelivery.Status.UNCERTAIN)
        self.assertIsNone(claim_delivery())

    def test_database_rejects_cross_wash_recipient(self):
        self.owner_client.post(self.compose, self.confirm())
        elsewhere = self.joined(self.person, self.second)
        with self.assertRaises(IntegrityError), transaction.atomic():
            GroupMessageRecipient.objects.create(message=GroupMessage.objects.get(), membership=elsewhere)
        for endpoint in ("http://fcm.googleapis.com/x", "https://fcm.googleapis.com@other.example/x",
                         "https://fcm.googleapis.com:443/x", "https://fcm.googleapis.com.evil.example/x",
                         "https://fcm.googleapis.com\\@evil.example/x", "https://127.0.0.1/private"):
            self.assertFalse(safe_endpoint(endpoint))

    def test_provider_request_uses_encrypted_payload_and_does_not_follow_redirects(self):
        from pathlib import Path

        from cryptography.hazmat.primitives import serialization
        from py_vapid import Vapid
        from requests import Response

        vapid = Vapid()
        vapid.generate_keys()
        public = vapid.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        subscription = WebPushSubscription(
            endpoint="https://fcm.googleapis.com/fcm/send/isolated-test",
            p256dh=urlsafe_b64encode(public).decode().rstrip("="), auth=self.auth_key,
        )
        response = Response()
        response.status_code = 302
        response.headers["Location"] = "https://127.0.0.1/private"
        response._content_consumed = True
        with override_settings(WEB_PUSH_SUBJECT="mailto:operator@example.test"):
            with (patch("accounts.web_push.live_push_key_path", return_value=Path("unused-test-key")),
                  patch.object(Vapid, "from_file", return_value=vapid),
                  patch("requests.Session.post", return_value=response) as post):
                self.assertEqual(send_to_provider(subscription, 51), (302, 0))
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args, (subscription.endpoint,))
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["stream"])
        self.assertEqual(kwargs["headers"]["Content-Encoding"], "aes128gcm")
        self.assertNotIn(b'"delivery"', kwargs["data"])


@override_settings(
    APPCARWASH_INVITATION_SIGNING_KEY="group-message-test-key", LOCAL_OTP_PREVIEW=True,
    PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000", "09000000096"},
)
class GroupMessageRaceTests(GroupMessageFixtures, TransactionTestCase):
    def race_operations(self, *operations):
        barrier = Barrier(len(operations))

        def run(operation):
            try:
                barrier.wait(timeout=10)
                return operation()
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(operations)) as pool:
            return list(pool.map(run, operations))

    def test_same_confirmation_concurrent_send_creates_one_message(self):
        data = self.confirm()
        other_client = self.signed(self.owner)
        results = self.race_operations(
            lambda: self.owner_client.post(self.compose, data),
            lambda: other_client.post(self.compose, data),
        )
        self.assertEqual([result.status_code for result in results], [302, 302])
        self.assertEqual(results[0].url, results[1].url)
        self.assertEqual(GroupMessage.objects.count(), 1)
        self.assertEqual(GroupMessageRecipient.objects.count(), 1)

    def test_two_workers_claim_one_delivery_once(self):
        self.enable_test_push()
        self.owner_client.post(self.compose, self.confirm())
        results = self.race_operations(claim_delivery, claim_delivery)
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(WebPushDelivery.objects.get().attempts, 1)

    def test_opt_out_committed_while_sending_excludes_recipient(self):
        data = self.confirm()
        selected = Event()

        def find_recipients(wash_id, group):
            ids = group_recipient_ids(wash_id, group)
            selected.set()
            return ids

        def send():
            try:
                return self.owner_client.post(self.compose, data)
            finally:
                connection.close()

        with (ThreadPoolExecutor(max_workers=1) as pool,
              patch("accounts.views.group_recipient_ids", side_effect=find_recipients)):
            with transaction.atomic():
                CustomerMembership.objects.filter(pk=self.member.pk).update(promo_enabled=False)
                response = pool.submit(send)
                self.assertTrue(selected.wait(timeout=10))
            response = response.result(timeout=10)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["confirmation_changed"])
        self.assertEqual(response.context["recipient_count"], 0)
        self.assertFalse(GroupMessage.objects.exists())


@override_settings(LOCAL_OTP_PREVIEW=True, APPCARWASH_INVITATION_SIGNING_KEY="isolated-test-key",
                   APPCARWASH_QR_BASE_URL="https://wash.example",
                   PREVIEW_MOBILES={"09120000000", "09130000000", "09140000000"})
class RegistrationRaceTests(RegistrationFixtures, TransactionTestCase):
    def test_mobile_change_concurrent_confirmations_update_same_account_once(self):
        codes = ("12345", "54321")
        targets = ("09150000000", "09160000000")
        changes = []
        for mobile, code in zip(targets, codes):
            with patch("accounts.models.secrets.randbelow", return_value=int(code)):
                challenge, _, _ = MobileOTP.issue(mobile, purpose=MobileOTP.Purpose.MOBILE_CHANGE)
            changes.append({
                "user": self.person.pk, "previous": self.person.mobile, "mobile": mobile,
                "challenge": challenge, "name": "نام تازه", "version": None,
            })
        barrier = Barrier(2)

        def verify(change, code):
            try:
                barrier.wait(timeout=10)
                return change_customer_mobile(change, code)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(verify, change, code) for change, code in zip(changes, codes)]
            results = [result.result(timeout=15) for result in results]
        self.assertIn(False, results)
        self.person.refresh_from_db()
        self.assertIn(self.person.mobile, targets)
        self.assertIn(self.person.session_version, results)
        self.assertEqual(MobileOTP.objects.filter(mobile__in=targets, digest="").count(), 2)

    def test_concurrent_surveys_preserve_one_response(self):
        visit = Visit.objects.get(membership=self.joined(self.person, self.wash))
        path = reverse("customer_survey", args=[visit.pk])
        self.race([(self.person_client, path, {"rating": "4", "comment": "four"}),
                   (self.signed(self.person), path, {"rating": "5", "comment": "five"})],
                  expected=(302, 302))
        self.assertIn(Survey.objects.values_list("rating", "comment").get(), [(4, "four"), (5, "five")])
    def test_mixed_requests(self):
        self.joined(self.person, self.wash)
        other = self.signed(self.person)
        self.race([(self.person_client, self.scan(self.person_client, self.wash), {"action": "visit"}),
                   (other, self.scan(other, self.second), self.data)])
        self.assertEqual(CustomerRequest.objects.filter(status="Pending").count(), 1)

    def test_visit_dual_approval(self):
        self.approve()
        self.joined(self.other, self.wash)
        client = self.signed(self.other)
        client.post(self.scan(client, self.wash), {"action": "visit"})
        row = CustomerRequest.objects.get(status="Pending")
        path = reverse("visit_review", args=[self.wash.pk, row.pk])
        self.race([(manager, path, {"decision": "approve"})
                   for manager in (self.owner_client, self.person_client)])
        self.assertEqual(Visit.objects.count(), 2)
        self.assertEqual(Visit.objects.filter(request=row).count(), 1)
        self.assertEqual(CustomerMembership.objects.count(), 1)

    def race(self, posts, expected=(302, 409)):
        barrier = Barrier(2, timeout=10)

        def worker(client, path, data):
            try:
                barrier.wait()
                return client.post(path, data).status_code
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(worker, *post) for post in posts]
            self.assertEqual(tuple(sorted(r.result(timeout=25) for r in results)), expected)

    def test_simultaneous_washes(self):
        other = self.signed(self.person)
        self.race([(self.person_client, self.scan(self.person_client, self.wash), self.data),
                   (other, self.scan(other, self.second), self.data)])
        self.assertEqual(CustomerRequest.objects.count(), 1)

    def test_two_managers(self):
        self.approve()
        item = self.register(self.signed(self.other), self.other)
        self.race([(manager, self.detail(item), {"decision": "approve"})
                   for manager in (self.owner_client, self.person_client)])
        self.assertEqual(CustomerMembership.objects.count(), 1)
        self.assertEqual(Visit.objects.count(), 1)

    def test_conflicting_decisions(self):
        self.approve()
        item = self.register(self.signed(self.other), self.other)
        self.race([(self.owner_client, self.detail(item), {"decision": "approve"}),
                   (self.person_client, self.detail(item), {"decision": "reject"})])
        item.refresh_from_db()
        self.assertIn(item.status, ("Approved", "Rejected"))
        expected = int(item.status == "Approved")
        self.assertEqual(CustomerMembership.objects.count(), expected)
        self.assertEqual(Visit.objects.count(), expected)


class IdentityTests(SimpleTestCase):
    def test_mobile_identity(self):
        self.assertIs(get_user_model(), User)
        self.assertEqual(User.USERNAME_FIELD, "mobile")
        self.assertIsInstance(User._meta.pk, models.BigAutoField)
        self.assertTrue(User._meta.get_field("mobile").unique)
        self.assertEqual(User._meta.get_field("mobile").max_length, 11)
        self.assertEqual(
            {field.name for field in User._meta.concrete_fields},
            {"id", "mobile", "password", "last_login", "is_active", "full_name", "session_version"},
        )
        self.assertEqual(User._meta.get_field("full_name").max_length, 300)
        self.assertIsInstance(User._meta.get_field("session_version"), models.UUIDField)
        self.assertFalse(User._meta.get_field("session_version").editable)
        relation = User._meta.get_field("marketerrequest")
        self.assertTrue(relation.one_to_many)
        self.assertIs(relation.related_model, MarketerRequest)
        self.assertIs(relation.field, MarketerRequest._meta.get_field("user"))
        self.assertIs(relation.field.remote_field.on_delete, models.PROTECT)
        self.assertEqual(
            {field.name for field in User._meta.get_fields() if not field.concrete},
            {"marketerrequest", "superadmin", "marketer", "carwashenrollmentrequest",
             "admin_applications", "admin_reviews", "washadmin", "carwashstatus",
             "customer_requests", "customer_reviews", "customermembership", "groupmessage", "webpushsubscription"},
        )
        self.assertIs(User._meta.get_field("groupmessage").field, GroupMessage._meta.get_field("sender"))
        self.assertIs(User._meta.get_field("webpushsubscription").field, WebPushSubscription._meta.get_field("customer"))
        self.assertIs(User._meta.get_field("carwashstatus").field, CarWashStatus._meta.get_field("reported_by"))
        for role in (SuperAdmin, Marketer):
            self.assertTrue(role._meta.pk.one_to_one)
            self.assertIs(role._meta.pk.related_model, User)

    def test_constraints_declared(self):
        checks = {c.name: c.condition for c in User._meta.constraints}
        self.assertEqual(checks["accounts_user_mobile_format"], models.Q(mobile__regex=r"^09[0-9]{9}$"))
        self.assertIn("accounts_user_password_disabled", checks)

    def test_normalization_and_stable_id(self):
        user = User(id=42, mobile="09130000000")
        for value in ("09120000000", "۰۹۱۲۰۰۰۰۰۰۰", "٠٩١٢٠٠٠٠٠٠٠", "0۹١20000000"):
            with self.subTest(value=value):
                user.mobile = value
                user.full_clean(validate_unique=False, validate_constraints=False)
                self.assertEqual(user.get_username(), "09120000000")
                self.assertEqual(user.pk, 42)

    def test_invalid_identity(self):
        for value in ("", "08120000000", "0912000000", "091200000000",
                      "09120000000 ", "09０00000000", "09-20000000", "09a20000000"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                User(mobile=value).clean()

    def test_password_disabled(self):
        user = User(mobile="09120000000")
        self.assertTrue(user.is_active)
        self.assertFalse(user.has_usable_password())
        user.password = "invalid"
        with self.assertRaises(ValidationError):
            user.clean()


class PostgreSQLIdentityTests(TestCase):
    def test_persistence_and_stable_identity(self):
        user = User.objects.create(mobile="۰۹۱۲۰۰۰۰۰۰۰")
        saved = User.objects.get_by_natural_key("٠٩١٢٠٠٠٠٠٠٠")
        self.assertEqual(saved.mobile, "09120000000")
        self.assertFalse(saved.has_usable_password())
        saved.mobile = "09130000000"
        saved.save(update_fields=["mobile"])
        user.refresh_from_db()
        self.assertEqual(user.mobile, "09130000000")
        self.assertEqual(user.pk, saved.pk)

    def test_unique_normalized_mobile(self):
        User.objects.create(mobile="09120000000")
        with self.assertRaises(IntegrityError) as failure, transaction.atomic():
            User.objects.create(mobile="۰۹١۲۰۰۰۰۰۰۰")
        self.assertEqual(failure.exception.__cause__.sqlstate, "23505")
        self.assertEqual(User.objects.count(), 1)

    def test_database_checks_bypass_model_validation(self):
        user = User.objects.create(mobile="09120000000")
        for value in ("08120000000", "0912", "0912000000a", "۰۹۱۲۰۰۰۰۰۰۰"):
            with self.subTest(value=value):
                with self.assertRaises(IntegrityError) as failure, transaction.atomic():
                    User.objects.filter(pk=user.pk).update(mobile=value)
                self.assertEqual(failure.exception.__cause__.diag.constraint_name, "accounts_user_mobile_format")
        with self.assertRaises(IntegrityError) as failure, transaction.atomic():
            User.objects.filter(pk=user.pk).update(password="invalid")
        self.assertEqual(failure.exception.__cause__.diag.constraint_name, "accounts_user_password_disabled")

    def test_rollback(self):
        with transaction.atomic():
            user = User.objects.create(mobile="09120000000")
            self.assertTrue(User.objects.filter(pk=user.pk).exists())
            transaction.set_rollback(True)
        self.assertFalse(User.objects.filter(pk=user.pk).exists())
