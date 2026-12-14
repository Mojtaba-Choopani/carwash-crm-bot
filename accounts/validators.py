import re

from django.core.exceptions import ValidationError


DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_mobile(value):
    mobile = value.translate(DIGITS) if isinstance(value, str) else ""
    if not re.fullmatch(r"09[0-9]{9}", mobile):
        raise ValidationError("شماره همراه ۱۱ رقمی با ۰۹ وارد کنید.")
    return mobile
