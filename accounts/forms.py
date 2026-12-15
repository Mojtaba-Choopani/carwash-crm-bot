import re

from django import forms

from .validators import DIGITS, normalize_mobile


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
