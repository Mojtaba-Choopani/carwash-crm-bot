from contextlib import nullcontext

from django.conf import settings
from django.contrib import auth
from django.contrib.auth.hashers import make_password
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .forms import CodeForm, LoginForm, MarketerApplicationForm
from .models import MarketerRequest, MobileOTP, User


def preview_allowed(request, mobile):
    return (
        settings.LOCAL_OTP_PREVIEW
        and request.META.get("REMOTE_ADDR") == "127.0.0.1"
        and mobile in settings.PREVIEW_MOBILES
    )


def preview_session_guard(get_response):
    def middleware(request):
        # ModelBackend returns AnonymousUser when an account becomes inactive.
        if auth.SESSION_KEY in request.session and (
            not request.user.is_authenticated
            or not preview_allowed(request, request.user.mobile)
            or request.session.get("preview_mobile") != request.user.mobile
        ):
            auth.logout(request)
        return get_response(request)
    return middleware


def safe_destination(value):
    welcome_url = reverse("welcome")
    allowed = (welcome_url, welcome_url + "#start", reverse("marketer_application"))
    return value if value in allowed else welcome_url


@never_cache
@require_safe
def welcome(request):
    return render(request, "accounts/welcome.html", {"signed_in": request.user.is_authenticated})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required(login_url="login")
@sensitive_post_parameters()
def marketer_application(request):
    form = MarketerApplicationForm(request.POST if request.method == "POST" else None)
    context = {"form": form, "mobile": request.user.mobile}
    template = "accounts/marketer_application.html"
    fields = set(request.POST) - {"csrfmiddlewaretoken"}
    if ("mobile" in request.GET or request.FILES or fields - set(form.fields)
            or any(len(request.POST.getlist(key)) != 1 for key in fields)):
        context["invalid"] = True
        return render(request, template, context, status=400)

    lookup = {"user": request.user, "status": MarketerRequest.Status.PENDING}
    if form.is_valid():
        # A concurrent submission resolves to the same pending row. Never overwrite its snapshot.
        MarketerRequest.objects.get_or_create(
            **lookup,
            defaults={**form.cleaned_data, "mobile": request.user.mobile},
        )
        return redirect("marketer_application")
    context["pending"] = MarketerRequest.objects.filter(**lookup).exists()
    return render(request, template, context)


@never_cache
@require_POST
def logout(request):
    if request.user.is_authenticated and request.POST.get("confirm") != "yes":
        return render(request, "accounts/welcome.html", {"signed_in": True, "confirm": True})
    auth.logout(request)
    return redirect("login")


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
    if request.user.is_authenticated:
        return redirect(safe_destination(request.GET.get("next")))
    if request.method != "POST":
        if request.method == "GET" and settings.LOCAL_OTP_PREVIEW:
            if "next" in request.GET:
                request.session["destination"] = safe_destination(request.GET["next"])
            elif "destination" in request.session:
                del request.session["destination"]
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
            can_login = preview_allowed(request, mobile)
            with transaction.atomic() if can_login else nullcontext():
                valid = MobileOTP.verify(mobile, challenge, code_form.cleaned_data["code"])
                if valid and can_login:
                    # The locked OTP and unique normalized mobile serialize sign-in.
                    user, _ = User.objects.select_for_update().get_or_create(
                        mobile=mobile, defaults={"password": lambda: make_password(None)}
                    )
                    if user.is_active:
                        destination = safe_destination(request.session.pop("destination", None))
                        auth.login(request, user)
                        request.session["preview_mobile"] = mobile
                        return redirect(destination)
                    valid = False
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
