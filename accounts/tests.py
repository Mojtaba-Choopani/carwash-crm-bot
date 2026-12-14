from django.test import Client, SimpleTestCase

from .forms import CodeForm, LoginForm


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
