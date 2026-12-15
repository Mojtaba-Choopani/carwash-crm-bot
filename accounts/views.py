from django.conf import settings
from django.core import signing
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from .forms import CodeForm, LoginForm
from .models import MobileOTP


def invalid_stage(request):
    form = LoginForm(data={})
    form.fields["mobile"].error_messages["required"] = (
        "اطلاعات فرم معتبر نیست. شماره همراه را دوباره وارد کنید."
    )
    return render(request, "accounts/login.html", {"form": form}, status=400)


@never_cache
@sensitive_post_parameters()
@sensitive_variables()
@require_http_methods(["GET", "HEAD", "POST"])
def login(request):
    if request.method != "POST":
        return render(request, "accounts/login.html", {"form": LoginForm()})

    data = request.POST
    fields = set(data) - {"csrfmiddlewaretoken"}
    if any(len(data.getlist(key)) != 1 for key in fields):
        return invalid_stage(request)

    signer = signing.Signer(salt="accounts.mobile-otp")
    action = "issue"
    preview = notice = None
    valid = False
    if fields <= {"mobile"}:
        form = LoginForm(data)
        if not form.is_valid():
            return render(request, "accounts/login.html", {"form": form})
        mobile = form.cleaned_data["mobile"]
    else:
        action = data.get("stage")
        if action not in ("verify", "edit", "resend") or not fields <= {"stage", "number", "code"}:
            return invalid_stage(request)
        try:
            number, challenge = signer.unsign(data.get("number", "")).split(":")
        except (signing.BadSignature, ValueError):
            return invalid_stage(request)
        form = LoginForm({"mobile": number})
        if not form.is_valid():
            return invalid_stage(request)
        mobile = form.cleaned_data["mobile"]
        if action == "edit":
            return render(request, "accounts/login.html", {"form": LoginForm(initial={"mobile": mobile})})

    code_form = CodeForm(data if action == "verify" else None)
    if action == "verify":
        if code_form.is_valid():
            valid = MobileOTP.verify(mobile, challenge, code_form.cleaned_data["code"])
            if not valid:
                code_form.add_error("code", "کد تأیید نادرست یا منقضی شده است.")
    else:
        if settings.LOCAL_OTP_PREVIEW and request.META.get("REMOTE_ADDR") != "127.0.0.1":
            return invalid_stage(request)
        try:
            challenge, preview, sent = MobileOTP.issue(mobile)
        except NotImplementedError:
            form = LoginForm({"mobile": mobile})
            form.add_error("mobile", "ارسال کد تأیید در حال حاضر فعال نیست.")
            return render(request, "accounts/login.html", {"form": form}, status=503)
        if not sent:
            notice = "ارسال مجدد ۵ دقیقه پس از ارسال قبلی امکان‌پذیر است."

    return render(request, "accounts/verify.html", {
        "mobile": mobile,
        "number": signer.sign(f"{mobile}:{challenge}"),
        "preview": preview if settings.LOCAL_OTP_PREVIEW else None,
        "notice": notice,
        "form": code_form,
        "valid": valid,
    })
