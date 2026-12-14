import re

from django import forms


DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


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
        mobile = self.cleaned_data["mobile"].translate(DIGITS)
        if not re.fullmatch(r"09[0-9]{9}", mobile):
            raise forms.ValidationError("شماره همراه ۱۱ رقمی با ۰۹ وارد کنید.")
        return mobile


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
