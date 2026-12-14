from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import IntegrityError, connection, models, transaction
from django.test import Client, SimpleTestCase, TestCase
from django.test.runner import DiscoverRunner

from .forms import CodeForm, LoginForm
from .models import User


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

    def test_csrf_and_validation_boundary(self):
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
        self.assertContains(client.post("/", post), "فقط قالب")


class VerificationTests(SimpleTestCase):
    def setUp(self):
        self.page = self.client.post("/", {"mobile": "۰۹۱۲۰۰۰۰۰۰۰"})
        self.data = {"stage": "verify", "number": self.page.context["number"]}

    def test_input(self):
        for text in ('lang="fa" dir="rtl"', 'type="text" dir="ltr"',
                     'inputmode="numeric"', 'autocomplete="one-time-code"',
                     "ویرایش شماره", "09120000000"):
            self.assertContains(self.page, text)
        for text in ("maxlength", "<nav", "<script", "ارسال مجدد", 'role="alert"'):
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

    def test_format_only_no_reflection_or_session(self):
        for value in ("۰۷٦54", "87654", "87654X"):
            response = self.client.post("/", {**self.data, "code": value})
            self.assertTemplateUsed(response, "accounts/verify.html")
            self.assertNotContains(response, value)
            self.assertNotContains(response, "07654")
            self.assertNotIn("sessionid", self.client.cookies)
            self.assertFalse(hasattr(response.wsgi_request, "user"))
            self.assertNotIn("Location", response.headers)
            if len(value) == 5:
                self.assertContains(response, "ورود انجام نشده است.")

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


class IdentityTests(SimpleTestCase):
    def test_mobile_identity(self):
        self.assertIs(get_user_model(), User)
        self.assertEqual(User.USERNAME_FIELD, "mobile")
        self.assertIsInstance(User._meta.pk, models.BigAutoField)
        self.assertTrue(User._meta.get_field("mobile").unique)
        self.assertEqual(User._meta.get_field("mobile").max_length, 11)
        self.assertEqual(
            {field.name for field in User._meta.get_fields()},
            {"id", "mobile", "password", "last_login", "is_active"},
        )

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
