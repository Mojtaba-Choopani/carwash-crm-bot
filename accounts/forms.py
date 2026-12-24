import re

from django import forms

from .validators import DIGITS, normalize_mobile


class GroupMessageForm(forms.Form):
    body = forms.CharField(
        label="متن پیام", max_length=2000,
        widget=forms.Textarea(attrs={
            "rows": 6, "placeholder": "متن پیام خود را اینجا بنویسید...", "aria-describedby": "message-counter",
        }),
        error_messages={"required": "متن پیام را وارد کنید.", "max_length": "حداکثر ۲۰۰۰ نویسه وارد کنید."},
    )

    def __init__(self, data=None):
        super().__init__(data)
        # HTML maxlength counts UTF-16 code units. The server and counter count Unicode characters.
        self.fields["body"].widget.attrs.pop("maxlength", None)
        # Browsers serialize textarea line breaks as CRLF.
        if data is not None and "body" in data:
            self.data = data.copy()
            self.data["body"] = data["body"].replace("\r\n", "\n").replace("\r", "\n")


class CustomerNameForm(forms.Form):
    full_name = forms.CharField(
        label="نام و نام خانوادگی", max_length=300,
        widget=forms.TextInput(attrs={"autocomplete": "name"}),
        error_messages={"required": "نام و نام خانوادگی را وارد کنید.",
                        "max_length": "نام و نام خانوادگی حداکثر ۳۰۰ نویسه است."},
    )


class CustomerRegistrationForm(CustomerNameForm):
    mobile = forms.CharField(
        label="شماره همراه", strip=False,
        widget=forms.TextInput(attrs={"readonly": True, "dir": "ltr", "type": "tel"}),
        error_messages={"required": "شماره همراه الزامی است."},
    )

    def clean_mobile(self):
        if normalize_mobile(self.cleaned_data["mobile"]) != self.initial["mobile"]:
            raise forms.ValidationError("شماره همراه باید با حساب شما یکسان باشد.")
        return self.initial["mobile"]


class WashAdminApplicationForm(CustomerRegistrationForm):
    pass


class SurveyForm(forms.Form):
    rating = forms.TypedChoiceField(
        choices=list(zip("12345", "۱۲۳۴۵")), coerce=int,
        error_messages={
            "required": "لطفاً یک امتیاز از ۱ تا ۵ انتخاب کنید.",
            "invalid_choice": "لطفاً یک امتیاز از ۱ تا ۵ انتخاب کنید.",
        },
    )
    comment = forms.CharField(
        required=False, max_length=2000,
        widget=forms.Textarea(attrs={
            "rows": 5,
            "placeholder": "نظر، پیشنهاد یا انتقاد خودتون رو اینجا بنویسید...",
        }),
        error_messages={"max_length": "نظر شما حداکثر می‌تواند ۲۰۰۰ نویسه باشد."},
    )


class LoginForm(forms.Form):
    mobile = forms.CharField(
        label="شماره همراه",
        strip=False,
        error_messages={"required": "شماره همراه را وارد کنید."},
        widget=forms.TextInput(attrs={
            "type": "tel",
            "dir": "ltr",
            "inputmode": "numeric",
            "autocomplete": "tel",
            "maxlength": 11,
            "placeholder": "09xxxxxxxxx",
        }),
    )

    def clean_mobile(self):
        return normalize_mobile(self.cleaned_data["mobile"])


class CustomerProfileForm(CustomerNameForm, LoginForm):
    field_order = ("full_name", "mobile")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["full_name"].widget.attrs["placeholder"] = "نام و نام خانوادگی"


class MarketerApplicationForm(forms.Form):
    first_name = forms.CharField(
        label="نام", max_length=150,
        error_messages={"required": "نام را وارد کنید.", "max_length": "نام حداکثر ۱۵۰ نویسه است."},
        widget=forms.TextInput(attrs={"autocomplete": "given-name", "placeholder": "نام خود را وارد کنید"}),
    )
    last_name = forms.CharField(
        label="نام خانوادگی", max_length=150,
        error_messages={"required": "نام خانوادگی را وارد کنید.", "max_length": "نام خانوادگی حداکثر ۱۵۰ نویسه است."},
        widget=forms.TextInput(attrs={"autocomplete": "family-name", "placeholder": "نام خانوادگی خود را وارد کنید"}),
    )


class CarWashEnrollmentForm(forms.Form):
    first_name = forms.CharField(
        label="نام مدیر", max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "given-name"}),
    )
    last_name = forms.CharField(
        label="نام خانوادگی مدیر", max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "family-name"}),
    )
    wash_name = forms.CharField(label="نام کارواش", max_length=150)
    address = forms.CharField(label="نشانی کارواش", max_length=500, widget=forms.Textarea(attrs={"rows": 2}))
    description = forms.CharField(
        label="توضیحات کارواش (اختیاری)", required=False, max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    latitude = forms.DecimalField(
        label="عرض جغرافیایی", min_value=-90, max_value=90, max_digits=9, decimal_places=6,
        widget=forms.TextInput(attrs={"dir": "ltr", "inputmode": "decimal"}),
    )
    longitude = forms.DecimalField(
        label="طول جغرافیایی", min_value=-180, max_value=180, max_digits=9, decimal_places=6,
        widget=forms.TextInput(attrs={"dir": "ltr", "inputmode": "decimal"}),
    )


class CarWashEditForm(CarWashEnrollmentForm):
    manager_mobile = forms.CharField(
        label="شماره همراه تماس مدیر", strip=False,
        widget=forms.TextInput(attrs={"type": "tel", "dir": "ltr", "inputmode": "numeric", "maxlength": 11}),
    )
    field_order = ("wash_name", "first_name", "last_name", "manager_mobile", "address",
                   "description", "latitude", "longitude")

    def clean_manager_mobile(self):
        return normalize_mobile(self.cleaned_data["manager_mobile"])


class CodeForm(forms.Form):
    code = forms.CharField(
        strip=False,
        error_messages={
            "required": "کد تأیید را وارد کنید.",
            "null_characters_not_allowed": "کد تأیید باید دقیقاً ۵ رقم باشد.",
        },
    )

    def clean_code(self):
        code = self.cleaned_data["code"].translate(DIGITS)
        if not re.fullmatch(r"[0-9]{5}", code):
            raise forms.ValidationError("کد تأیید باید دقیقاً ۵ رقم باشد.")
        return code
