from contextlib import nullcontext

from django.conf import settings
from django.contrib import auth
from django.contrib.auth.hashers import make_password
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .forms import CarWashEditForm, CarWashEnrollmentForm, CodeForm, LoginForm, MarketerApplicationForm
from .models import CarWash, CarWashEnrollmentRequest, Marketer, MarketerRequest, MobileOTP, SuperAdmin, User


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


def invitation_signer():
    key = settings.APPCARWASH_INVITATION_SIGNING_KEY
    if key:
        return signing.Signer(key=key, salt="accounts.wash-invitation.v1", sep=".", fallback_keys=())
    return None


def invitation_request_id(token):
    signer = invitation_signer()
    if signer is None or len(token) > 63:
        return None
    try:
        request_id = signer.unsign(token)
    except signing.BadSignature:
        return None
    if not request_id.isascii() or not request_id.isdecimal() or request_id.startswith("0"):
        return None
    request_id = int(request_id)
    return request_id if request_id < 2**63 else None


def safe_destination(value):
    welcome_url = reverse("welcome")
    allowed = (welcome_url, welcome_url + "#start", reverse("marketer_application"),
               reverse("marketer_requests"), reverse("marketer_dashboard"), reverse("wash_enrollment_requests"),
               reverse("marketer_washes"), reverse("owner_washes"))
    if value in allowed:
        return value
    if not isinstance(value, str):
        return welcome_url
    try:
        match = resolve(value)
    except Resolver404:
        return welcome_url
    if match.url_name == "wash_invitation":
        token = match.kwargs["token"]
        if value == reverse("wash_invitation", kwargs={"token": token}) and invitation_request_id(token):
            return value
    elif match.url_name in ("wash_enrollment_review", "marketer_wash_edit", "owner_wash_dashboard"):
        if 0 < match.kwargs["pk"] < 2**63 and value == reverse(match.url_name, kwargs=match.kwargs):
            return value
    return welcome_url


def active_admin(user):
    return user.is_authenticated and SuperAdmin.objects.filter(
        user_id=user.pk, user__is_active=True, is_active=True,
    ).exists()


def active_marketer(user):
    return user.is_authenticated and Marketer.objects.filter(
        user_id=user.pk, user__is_active=True, is_active=True,
    ).exists()


def owned_washes(user):
    if not user.is_authenticated or not user.is_active:
        return CarWash.objects.none()
    return CarWash.objects.filter(
        enrollment__applicant_id=user.pk,
        enrollment__status=CarWashEnrollmentRequest.Status.APPROVED,
    )


@never_cache
@require_safe
def welcome(request):
    return render(request, "accounts/welcome.html", {
        "signed_in": request.user.is_authenticated,
        "admin": active_admin(request.user),
        "marketer": active_marketer(request.user),
        "wash_owner": owned_washes(request.user).exists(),
    })


@never_cache
@require_safe
@login_required(login_url="login")
def owner_wash_dashboard(request, pk=None):
    template = "accounts/wash_owner_dashboard.html"
    washes = owned_washes(request.user)
    if pk is not None:
        if not 0 < pk < 2**63:
            raise Http404
        wash = get_object_or_404(washes.values("name", "manager_first_name", "manager_last_name"), pk=pk)
        return render(request, template, {
            "wash": wash,
            "has_other_washes": washes.exclude(pk=pk).exists(),
        })

    choices = list(washes.order_by("name", "pk").values("id", "name"))
    if not choices:
        raise PermissionDenied
    if len(choices) == 1:
        return redirect("owner_wash_dashboard", pk=choices[0]["id"])
    return render(request, template, {"washes": choices})


@never_cache
@require_safe
@login_required(login_url="login")
def marketer_dashboard(request):
    if not active_marketer(request.user):
        raise PermissionDenied
    invitation_url = None
    signer = invitation_signer()
    if signer is not None:
        # S08 preserves approved requests. The oldest approval gives the same
        # reference even if the marketer is approved again later.
        request_id = MarketerRequest.objects.filter(
            user_id=request.user.pk, status=MarketerRequest.Status.APPROVED,
        ).order_by("pk").values_list("pk", flat=True).first()
        if request_id is not None:
            path = reverse("wash_invitation", kwargs={"token": signer.sign(str(request_id))})
            invitation_url = request.build_absolute_uri(path)
    return render(request, "accounts/marketer_dashboard.html", {"invitation_url": invitation_url})


@never_cache
@require_safe
@login_required(login_url="login")
def marketer_washes(request):
    if not active_marketer(request.user):
        raise PermissionDenied
    washes = CarWash.objects.filter(enrollment__inviter_id=request.user.pk).order_by("name", "pk").values("id", "name")
    return render(request, "accounts/marketer_washes.html", {"washes": washes})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required(login_url="login")
@sensitive_post_parameters()
def marketer_wash_edit(request, pk):
    if not active_marketer(request.user):
        raise PermissionDenied
    if not 0 < pk < 2**63:
        raise Http404

    template = "accounts/marketer_wash_edit.html"
    washes = CarWash.objects.filter(pk=pk, enrollment__inviter_id=request.user.pk)
    wash = get_object_or_404(washes)
    if request.method != "POST":
        form = CarWashEditForm(initial={
            "wash_name": wash.name, "first_name": wash.manager_first_name, "last_name": wash.manager_last_name,
            "manager_mobile": wash.manager_mobile, "address": wash.address, "description": wash.description,
            "latitude": wash.latitude, "longitude": wash.longitude,
        })
        return render(request, template, {"form": form})

    form = CarWashEditForm(request.POST)
    fields = set(request.POST) - {"csrfmiddlewaretoken"}
    if request.FILES or fields - form.fields.keys() or any(len(request.POST.getlist(field)) != 1 for field in fields):
        return render(request, template, {"form": form, "invalid": True}, status=400)
    if not form.is_valid():
        return render(request, template, {"form": form}, status=400)

    data = form.cleaned_data
    updated = washes.filter(enrollment__inviter__is_active=True, enrollment__inviter__user__is_active=True).update(
        name=data["wash_name"], manager_first_name=data["first_name"], manager_last_name=data["last_name"],
        manager_mobile=data["manager_mobile"], address=data["address"], description=data["description"],
        latitude=data["latitude"], longitude=data["longitude"],
    )
    if not updated:
        raise Http404
    return redirect("marketer_washes")


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_post_parameters()
def wash_invitation(request, token):
    template = "accounts/wash_invitation.html"
    submitting = request.method == "POST"
    with transaction.atomic() if submitting else nullcontext():
        request_id = invitation_request_id(token)
        if request_id is None:
            raise Http404
        inviter_id = MarketerRequest.objects.filter(
            pk=request_id, status=MarketerRequest.Status.APPROVED,
            user__is_active=True, user__marketer__is_active=True,
        ).values_list("user_id", flat=True).first()
        if inviter_id is None:
            raise Http404
        if not request.user.is_authenticated:
            destination = reverse("wash_invitation", kwargs={"token": token})
            return redirect_to_login(destination, reverse("login"))

        pending = CarWashEnrollmentRequest.objects.filter(
            applicant_id=request.user.pk, status=CarWashEnrollmentRequest.Status.PENDING,
        )
        if pending.filter(inviter_id=inviter_id).exists():
            if submitting:
                return redirect("wash_invitation", token=token)
            return render(request, template, {"pending": True})

        form = CarWashEnrollmentForm(request.POST if submitting else None)
        context = {"form": form, "mobile": request.user.mobile}
        if submitting:
            fields = set(request.POST) - {"csrfmiddlewaretoken"}
            if request.FILES or fields - form.fields.keys() or any(
                len(request.POST.getlist(field)) != 1 for field in fields
            ):
                return render(request, template, {**context, "invalid": True}, status=400)
            if not form.is_valid():
                return render(request, template, context, status=400)
            # The partial unique constraint lets get_or_create recover a
            # concurrent winner without overwriting it or disclosing its inviter.
            pending.get_or_create(defaults={
                **form.cleaned_data, "inviter_id": inviter_id, "mobile": request.user.mobile,
            }, applicant_id=request.user.pk, status=CarWashEnrollmentRequest.Status.PENDING)
            return redirect("wash_invitation", token=token)
        return render(request, template, context)


@never_cache
@require_safe
@login_required(login_url="login")
def wash_enrollment_requests(request):
    if not active_marketer(request.user):
        raise PermissionDenied
    enrollments = CarWashEnrollmentRequest.objects.filter(inviter_id=request.user.pk).order_by("-submitted_at", "-pk")
    return render(request, "accounts/wash_enrollment_requests.html", {"enrollments": enrollments})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required(login_url="login")
def wash_enrollment_review(request, pk):
    if not active_marketer(request.user):
        raise PermissionDenied
    if not 0 < pk < 2**63:
        raise Http404

    template = "accounts/wash_enrollment_review.html"
    enrollments = CarWashEnrollmentRequest.objects.filter(inviter_id=request.user.pk)
    if request.method != "POST":
        enrollment = get_object_or_404(enrollments, pk=pk)
        return render(request, template, {"enrollment": enrollment, "own": enrollment.applicant_id == request.user.pk})

    with transaction.atomic():
        enrollment = get_object_or_404(enrollments.select_for_update(), pk=pk)
        if not active_marketer(request.user):
            raise PermissionDenied
        decision = request.POST.get("decision")
        if (decision not in ("approve", "reject") or len(request.POST.getlist("decision")) != 1
                or set(request.POST) - {"csrfmiddlewaretoken", "decision"} or request.FILES):
            return HttpResponseBadRequest("تصمیم معتبر نیست.")
        if enrollment.status != CarWashEnrollmentRequest.Status.PENDING:
            return render(request, template, {"enrollment": enrollment, "conflict": True}, status=409)

        approving = decision == "approve"
        if approving and enrollment.applicant_id == request.user.pk:
            raise PermissionDenied
        status = CarWashEnrollmentRequest.Status.APPROVED if approving else CarWashEnrollmentRequest.Status.REJECTED
        updated = enrollments.filter(
            pk=pk, status=CarWashEnrollmentRequest.Status.PENDING,
            inviter__is_active=True, inviter__user__is_active=True,
        ).update(status=status, reviewed_at=timezone.now())
        if not updated:
            raise PermissionDenied
        if approving:
            CarWash.objects.create(
                enrollment=enrollment, name=enrollment.wash_name,
                manager_first_name=enrollment.first_name, manager_last_name=enrollment.last_name,
                manager_mobile=enrollment.mobile, address=enrollment.address,
                description=enrollment.description, latitude=enrollment.latitude, longitude=enrollment.longitude,
            )
    return redirect("wash_enrollment_review", pk=pk)


@never_cache
@require_safe
@login_required(login_url="login")
def marketer_requests(request):
    if not active_admin(request.user):
        raise PermissionDenied
    applications = MarketerRequest.objects.order_by("-submitted_at", "-pk")
    return render(request, "accounts/marketer_requests.html", {
        "pending": applications.filter(status=MarketerRequest.Status.PENDING),
        "history": applications.exclude(status=MarketerRequest.Status.PENDING),
    })


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required(login_url="login")
def marketer_review(request, pk):
    if not active_admin(request.user):
        raise PermissionDenied
    if not 0 < pk < 2**63:
        raise Http404
    if request.method != "POST":
        application = get_object_or_404(MarketerRequest, pk=pk)
        return render(request, "accounts/marketer_review.html", {
            "application": application, "own": application.user_id == request.user.pk,
        })

    decision = request.POST.get("decision")
    if (decision not in ("approve", "reject") or len(request.POST.getlist("decision")) != 1
            or set(request.POST) - {"csrfmiddlewaretoken", "decision"} or request.FILES):
        return HttpResponseBadRequest("تصمیم معتبر نیست.")
    with transaction.atomic():
        application = get_object_or_404(MarketerRequest.objects.select_for_update(), pk=pk)
        if application.user_id == request.user.pk:
            raise PermissionDenied
        if application.status != MarketerRequest.Status.PENDING:
            return render(request, "accounts/marketer_review.html", {
                "application": application, "conflict": True,
            }, status=409)
        # Serialize review with new submissions from this applicant.
        applicant = User.objects.select_for_update().get(pk=application.user_id)
        if not active_admin(request.user):
            raise PermissionDenied
        if decision == "approve":
            if not applicant.is_active:
                raise PermissionDenied
            application.status = MarketerRequest.Status.APPROVED
        else:
            application.status = MarketerRequest.Status.REJECTED
        application.reviewed_by_id = request.user.pk
        application.reviewed_at = timezone.now()
        application.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        if decision == "approve":
            Marketer.objects.update_or_create(user=applicant, defaults={"is_active": True})
    return redirect("marketer_review", pk=pk)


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
        with transaction.atomic():
            applicant = User.objects.select_for_update().get(pk=request.user.pk)
            if not applicant.is_active or applicant.mobile != request.user.mobile:
                raise PermissionDenied
            if Marketer.objects.filter(user=applicant, is_active=True).exists():
                return render(request, template, {"marketer": True}, status=403)
            MarketerRequest.objects.get_or_create(
                **lookup, defaults={**form.cleaned_data, "mobile": applicant.mobile},
            )
        return redirect("marketer_application")
    if Marketer.objects.filter(user=request.user, is_active=True).exists():
        return render(request, template, {"marketer": True}, status=403 if form.is_bound else 200)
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
