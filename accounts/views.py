from contextlib import nullcontext
from datetime import datetime, timedelta
from math import ceil
from urllib.parse import urlsplit
from uuid import uuid4

import segno

from django.conf import settings
from django.contrib import auth
from django.contrib.auth.hashers import make_password
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import Http404, HttpResponseBadRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from .forms import CarWashEditForm, CarWashEnrollmentForm, CodeForm, LoginForm, MarketerApplicationForm
from .models import CarWash, CarWashEnrollmentRequest, Marketer, MarketerRequest, MobileOTP, SuperAdmin, User
from .forms import CustomerRegistrationForm, SurveyForm, WashAdminApplicationForm
from .models import CustomerMembership, CustomerRequest, Survey, Visit
from .models import CarWashStatus, WashAdmin, WashAdminRequest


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


def invitation_signer(*, salt="accounts.wash-invitation.v1"):
    key = settings.APPCARWASH_INVITATION_SIGNING_KEY
    if key:
        return signing.Signer(key=key, salt=salt, sep=".", fallback_keys=())
    return None


ADMIN_SALT = "accounts.wash-admin-invitation.v1"
QR_SALT = "accounts.wash-qr.v1"


def invitation_request_id(token, *, salt="accounts.wash-invitation.v1"):
    signer = invitation_signer(salt=salt)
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
               reverse("marketer_washes"), reverse("owner_washes"), reverse("admin_dashboard"),
               reverse("customer_survey_inbox"))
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
    elif match.url_name == "admin_application":
        token = match.kwargs["token"]
        if invitation_request_id(token, salt=ADMIN_SALT) and value == reverse(match.url_name, args=[token]):
            return value
    elif match.url_name == "qr_destination" and value == reverse(match.url_name, kwargs=match.kwargs):
        return value
    elif match.url_name in ("wash_enrollment_review", "marketer_wash_edit", "owner_wash_dashboard",
                            "admin_invitation", "admin_requests", "admin_review", "admin_list", "admin_home",
                            "wash_status", "wash_qr", "wash_qr_svg", "customer_requests", "customer_review",
                            "visit_review", "customer_survey"):
        if all(0 < key < 2**63 for key in match.kwargs.values()) and value == reverse(match.url_name, kwargs=match.kwargs):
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
        "wash_admin": request.user.is_authenticated and admin_memberships(request.user).exists(),
        "has_customer_surveys": (
            request.user.is_authenticated and Visit.survey_eligible_for(request.user.pk).exists()
        ),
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
        wash = get_object_or_404(washes.only("id", "name", "manager_first_name", "manager_last_name"), pk=pk)
        return render(request, template, {
            "wash": wash,
            "has_other_washes": washes.exclude(pk=pk).exists(),
            "customer_count": CustomerMembership.objects.filter(wash_id=pk).count(),
            "registrations": customer_inbox(pk, request.user, "Registration"),
            "visits": customer_inbox(pk, request.user, "Visit"),
            "survey_summary": Survey.summary_for(pk),
            "preview_scan": qr_target(wash) if settings.LOCAL_OTP_PREVIEW else None,
            **wash_status_context(pk),
        })

    choices = list(washes.order_by("name", "pk").values("id", "name"))
    if not choices:
        raise PermissionDenied
    if len(choices) == 1:
        return redirect("owner_wash_dashboard", pk=choices[0]["id"])
    return render(request, template, {"washes": choices})


def admin_memberships(user):
    return WashAdmin.objects.filter(
        user=user, user__is_active=True, is_active=True, application__status="Approved",
        application__wash_id=F("wash_id"), application__applicant_id=user.pk,
        wash__enrollment__status="Approved",
    )


def owner_target(request, pk, *ids, lock=False):
    if not all(0 < key < 2**63 for key in (pk, *ids)):
        raise Http404
    washes = owned_washes(request.user).only("id", "name")
    if lock:
        washes = washes.select_for_update(of=("self",))
    return get_object_or_404(washes, pk=pk)


def qr_target(wash):
    base = settings.APPCARWASH_QR_BASE_URL
    signer = invitation_signer(salt=QR_SALT)
    if not signer or not base or len(base) > 300:
        return None
    try:
        url = urlsplit(base)
        local = settings.LOCAL_OTP_PREVIEW and url.hostname in ("localhost", "127.0.0.1")
        if (not url.hostname or url.username is not None or url.port == 0
                or base != f"{url.scheme}://{url.netloc}" or "\\" in base or " " in base
                or not (url.scheme == "https" or (local and url.scheme == "http"))):
            return None
    except ValueError:
        return None
    return base + reverse("qr_scan", args=[signer.sign(str(wash.pk))])


@never_cache
@require_safe
@login_required(login_url="login")
def wash_qr(request, pk):
    wash = owner_target(request, pk)
    ready = bool(qr_target(wash))
    return render(request, "accounts/wash_qr.html", {"wash": wash, "ready": ready},
                  status=200 if ready else 503)


@never_cache
@require_safe
@login_required(login_url="login")
def wash_qr_svg(request, pk):
    target = qr_target(owner_target(request, pk))
    if not target:
        return HttpResponse(status=503)
    response = HttpResponse(content_type="image/svg+xml")
    response["Content-Disposition"] = f'attachment; filename="appcar-wash-{pk}-QR.svg"'
    segno.make_qr(target, error="m").save(response, kind="svg", border=4, light="white", scale=16)
    return response


def scan_washes():
    return CarWash.objects.filter(enrollment__status=CarWashEnrollmentRequest.Status.APPROVED)


@never_cache
@require_http_methods(["GET"])
def qr_scan(request, token):
    pk = invitation_request_id(token, salt=QR_SALT)
    if not pk or not scan_washes().filter(pk=pk).exists():
        raise Http404
    scan_id = uuid4()
    request.session["qr_scan"] = {
        "id": str(scan_id), "wash": pk, "at": timezone.now().isoformat(),
    }
    return redirect("qr_destination", scan_id=scan_id)


def scanned_wash(scan, scan_id, now):
    if not scan or scan["id"] != str(scan_id):
        return None
    elapsed = now - datetime.fromisoformat(scan["at"])
    if not timedelta() <= elapsed < timedelta(hours=1):
        return None
    return scan_washes().only("id", "name").filter(pk=scan["wash"]).first()


def approved_membership(customer_id, wash_id):
    return CustomerMembership.objects.select_related("registration").filter(
        customer_id=customer_id, wash_id=wash_id, registration__status="Approved",
        registration__customer_id=customer_id, registration__wash_id=wash_id,
    ).first()


def request_page(request, scan_id, customer, scan, now, form=None, action=None):
    wash = scanned_wash(scan, scan_id, now)
    rows = CustomerRequest.objects.filter(customer=customer)
    last = rows.filter(scan_id=scan_id).order_by("-pk").first()
    context = {"wash": wash, "last": last}
    if last and last.status == CustomerRequest.Status.APPROVED:
        context["survey_visit_id"] = Visit.survey_eligible_for(customer.pk).filter(
            request=last,
        ).values_list("pk", flat=True).first()
    if not wash:
        if last and scan and scan["id"] == str(scan_id) and request.method != "POST":
            context.update(wash=last.wash, closed=True)
            return render(request, "accounts/qr_scan.html", context)
        return render(request, "accounts/qr_scan.html", status=410)
    scanned_at = datetime.fromisoformat(scan["at"])
    member = approved_membership(customer.pk, wash.pk)
    if member:
        context.update(member=True, next_visit=Visit.next_allowed(member))
        context["waiting"] = now < context["next_visit"]
    if CustomerRequest.pending(now).filter(customer=customer).exists():
        context["blocked"] = True
    elif rows.filter(status__in=["Expired", "Pending"], submitted_at__gt=scanned_at - CustomerRequest.lifetime).exists():
        return render(request, "accounts/qr_scan.html", status=410)
    elif member:
        if action == "cancel":
            return redirect("welcome")
        if action == "visit" and not context["waiting"]:
            CustomerRequest.objects.create(customer=customer, wash=wash, scan_id=scan_id, kind="Visit",
                                           full_name=member.registration.full_name, mobile=customer.mobile,
                                           submitted_at=now)
            return redirect("qr_destination", scan_id=scan_id)
        context["scan_seconds"] = ceil((scanned_at + timedelta(hours=1) - now).total_seconds())
    elif action:
        return HttpResponseBadRequest("عضویت معتبر نیست.")
    elif form is not None and form.is_valid():
        CustomerRequest.objects.create(customer=customer, wash=wash, scan_id=scan_id,
                                       full_name=form.cleaned_data["full_name"], mobile=customer.mobile,
                                       submitted_at=now)
        return redirect("qr_destination", scan_id=scan_id)
    else:
        context["form"] = form or CustomerRegistrationForm(initial={"mobile": customer.mobile})
        context["scan_seconds"] = ceil((scanned_at + timedelta(hours=1) - now).total_seconds())
    return render(request, "accounts/qr_scan.html", context,
                  status=409 if request.method == "POST" and "form" not in context else 200)


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def qr_destination(request, scan_id):
    scan = request.session.get("qr_scan")
    if not request.user.is_authenticated:
        if request.method == "POST" or not scanned_wash(scan, scan_id, timezone.now()):
            return render(request, "accounts/qr_scan.html", status=410)
        return redirect_to_login(request.path, login_url=reverse("login"))
    if request.method != "POST":
        return request_page(request, scan_id, request.user, scan, timezone.now())
    action = posted_choice(request, "action", ("visit", "cancel"))
    if not action and (request.FILES or set(request.POST) - {"csrfmiddlewaretoken", "mobile", "full_name"}
            or any(len(request.POST.getlist(k)) != 1 for k in ("mobile", "full_name"))):
        return HttpResponseBadRequest("اطلاعات ثبت‌نام معتبر نیست.")
    with transaction.atomic():
        customer = get_object_or_404(User.objects.select_for_update(), pk=request.user.pk, is_active=True)
        session = request.session.load()
        if session.get(auth.SESSION_KEY) != str(customer.pk):
            raise PermissionDenied
        now = timezone.now()
        CustomerRequest.expire_for(customer.pk, now)
        form = None if action else CustomerRegistrationForm(request.POST, initial={"mobile": customer.mobile})
        return request_page(request, scan_id, customer, session.get("qr_scan"), now, form, action)


def customer_inbox(pk, user, kind=None):
    rows = CustomerRequest.pending(timezone.now()).filter(wash_id=pk).exclude(customer=user)
    if kind:
        rows = rows.filter(kind=kind)
    return rows.order_by("submitted_at", "pk")


@never_cache
@require_safe
@login_required(login_url="login")
def customer_requests(request, pk):
    wash = owner_target(request, pk)
    return render(request, "accounts/customer_requests.html", {
        "wash": wash, "registrations": customer_inbox(pk, request.user, "Registration"),
    })


@never_cache
@require_safe
@login_required(login_url="login")
def customer_survey_inbox(request):
    visits = Visit.survey_eligible_for(request.user.pk).select_related(
        "membership__wash",
    ).order_by("-approved_at", "-pk")
    return render(request, "accounts/customer_survey_inbox.html", {"survey_visits": visits})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required(login_url="login")
@sensitive_post_parameters("comment")
def customer_survey(request, visit_id):
    if not 0 < visit_id < 2**63:
        raise Http404
    visit = get_object_or_404(
        Visit.survey_eligible_for(request.user.pk).select_related("membership__wash"), pk=visit_id,
    )
    response = Survey.objects.filter(visit=visit).only("rating").first()
    form = SurveyForm(auto_id="f-20-%s")
    if request.method == "POST":
        if response:
            return redirect("customer_survey", visit_id=visit_id)
        if request.FILES or any(len(request.POST.getlist(key)) > 1 for key in ("rating", "comment")):
            return HttpResponseBadRequest("اطلاعات نظرسنجی معتبر نیست.")
        form = SurveyForm(request.POST, auto_id="f-20-%s")
        if form.is_valid():
            # The primary key resolves concurrent inserts while preserving the first response.
            Survey.objects.get_or_create(visit=visit, defaults=form.cleaned_data)
            return redirect("customer_survey", visit_id=visit_id)
    return render(request, "accounts/survey.html", {
        "wash": visit.membership.wash, "recorded_rating": response.rating if response else None,
        "form": form,
    }, status=400 if form.is_bound else 200)


def registration_manager(user, pk, lock=False):
    if owned_washes(user).filter(pk=pk).exists():
        return "owner_wash_dashboard"
    admins = admin_memberships(user).filter(wash_id=pk)
    if lock:
        admins = admins.select_for_update(of=("self",))
    get_object_or_404(admins.only("id"))
    return "admin_home"


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required(login_url="login")
def customer_review(request, pk, request_id):
    if not all(0 < key < 2**63 for key in (pk, request_id)):
        raise Http404
    home = registration_manager(request.user, pk)
    kind = "Visit" if request.resolver_match.url_name == "visit_review" else "Registration"
    rows = CustomerRequest.objects.filter(wash_id=pk, kind=kind).exclude(customer=request.user)
    item = get_object_or_404(rows, pk=request_id)
    if request.method != "POST":
        return render(request, "accounts/customer_request_review.html", {
            "item": item, "home": home, "state": item.effective_status,
        })
    decision = posted_choice(request, "decision", ("approve", "reject"))
    if not decision:
        return HttpResponseBadRequest("تصمیم معتبر نیست.")
    with transaction.atomic():
        # Lock both users in ID order, then the assignment and request.
        users = {u.pk: u for u in User.objects.select_for_update().filter(
            pk__in=[request.user.pk, item.customer_id]).order_by("pk")}
        manager = users[request.user.pk]
        if not manager.is_active:
            raise PermissionDenied
        registration_manager(manager, pk, lock=True)
        item = get_object_or_404(rows.select_for_update(), pk=request_id)
        now = timezone.now()
        if item.status != "Pending" or now >= item.deadline:
            CustomerRequest.expire_for(item.customer_id, now)
            return render(request, "accounts/customer_request_review.html", {
                "item": item, "home": home, "state": item.effective_status,
            }, status=409)
        if decision == "approve" and not users[item.customer_id].is_active:
            return HttpResponse("حساب مشتری غیرفعال است.", status=409)
        if decision == "approve" and kind == "Visit":
            membership = approved_membership(item.customer_id, pk)
            if not membership or item.submitted_at < Visit.next_allowed(membership):
                return HttpResponse("شرایط ثبت مراجعه برقرار نیست.", status=409)
        item.status = "Approved" if decision == "approve" else "Rejected"
        item.reviewed_by = manager
        item.reviewed_at = now
        item.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        if decision == "approve":
            if kind == "Registration":
                membership = CustomerMembership.objects.create(customer_id=item.customer_id, wash_id=pk,
                                                               registration=item, joined_at=now)
            Visit.objects.create(membership=membership, request=item, approved_at=now)
    return redirect(request.resolver_match.url_name, pk=pk, request_id=request_id)


WASH_STATUSES = {
    CarWashStatus.Status.QUIET: ("کمتر از نیم ساعت در صف انتظار", "#16865a", "#e9f6ee"),
    CarWashStatus.Status.MODERATE: ("کمتر از یک ساعت در صف انتظار", "#a16d17", "#fff6e3"),
    CarWashStatus.Status.BUSY: ("بیش از یک ساعت در صف انتظار", "#c34747", "#fcecec"),
}


def wash_status_context(pk):
    report = CarWashStatus.current_for(pk)
    remaining = 0
    if report:
        remaining = ceil((report.reported_at + report.validity - timezone.now()).total_seconds() * 1000)
    if remaining <= 0:
        report = None
    return {
        "report": report,
        "remaining_ms": max(0, remaining),
        "appearance": WASH_STATUSES[report.status] if report else ("وضعیت معتبر در دسترس نیست", "#788995", "#f0f3f5"),
    }


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required(login_url="login")
def wash_status(request, pk):
    if request.method == "POST":
        with transaction.atomic():
            wash = owner_target(request, pk, lock=True)
            value = posted_choice(request, "status", WASH_STATUSES)
            if not value:
                return HttpResponseBadRequest("وضعیت معتبر نیست.")
            CarWashStatus.objects.create(wash=wash, reported_by=request.user, status=value)
        return redirect("wash_status", pk=pk)
    wash = owner_target(request, pk)
    return render(request, "accounts/wash_status.html", {
        "wash": wash, "options": WASH_STATUSES, **wash_status_context(pk),
    })


@never_cache
@require_safe
@login_required(login_url="login")
def admin_invitation(request, pk):
    wash = owner_target(request, pk)
    signer = invitation_signer(salt=ADMIN_SALT)
    link = None
    if signer:
        path = reverse("admin_application", args=[signer.sign(str(pk))])
        link = request.build_absolute_uri(path)
    return render(request, "accounts/wash_admin_invitation.html", {"wash": wash, "link": link})


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@sensitive_post_parameters()
def admin_application(request, token):
    pk = invitation_request_id(token, salt=ADMIN_SALT)
    if not pk:
        raise Http404
    wash = get_object_or_404(
        CarWash.objects.only("id", "name"), pk=pk, enrollment__status="Approved",
        enrollment__applicant__is_active=True,
    )
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("admin_application", args=[token]), reverse("login"))
    if owned_washes(request.user).filter(pk=pk).exists():
        raise PermissionDenied
    posted = request.method == "POST"
    form = WashAdminApplicationForm(request.POST if posted else None, initial={"mobile": request.user.mobile})
    keys = set(request.POST) - {"csrfmiddlewaretoken"}
    if request.FILES or keys - set(form.fields) or any(len(request.POST.getlist(k)) != 1 for k in keys):
        return HttpResponseBadRequest("اطلاعات ارسالی معتبر نیست.")
    context = {"wash": wash, "form": form}
    lookup = {"wash": wash, "applicant": request.user}
    if form.is_valid():
        with transaction.atomic():
            # Serialize submissions for this identity, including a retry after approval.
            user = User.objects.select_for_update().get(pk=request.user.pk)
            if not user.is_active or user.mobile != form.cleaned_data["mobile"]:
                raise PermissionDenied
            if not WashAdmin.objects.filter(wash=wash, user=user).exists():
                WashAdminRequest.objects.get_or_create(
                    **lookup, status="Pending", defaults={"full_name": form.cleaned_data["full_name"],
                                                        "mobile": user.mobile},
                )
        return redirect("admin_application", token=token)
    context["membership"] = WashAdmin.objects.filter(wash=wash, user=request.user).first()
    context["latest"] = WashAdminRequest.objects.filter(**lookup).order_by("-pk").first()
    return render(request, "accounts/wash_admin_application.html", context)


@never_cache
@require_safe
@login_required(login_url="login")
def admin_requests(request, pk):
    wash = owner_target(request, pk)
    rows = WashAdminRequest.objects.filter(wash=wash).order_by("-submitted_at", "-pk")
    return render(request, "accounts/wash_admin_requests.html", {
        "wash": wash, "pending": rows.filter(status="Pending"), "history": rows.exclude(status="Pending"),
        "requests": customer_inbox(pk, request.user),
    })


def posted_choice(request, key, choices):
    values = request.POST.getlist(key)
    if (len(values) == 1 and values[0] in choices and not request.FILES
            and not set(request.POST) - {"csrfmiddlewaretoken", key}):
        return values[0]
    return None


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
@login_required(login_url="login")
def admin_review(request, pk, request_id):
    wash = owner_target(request, pk, request_id)
    rows = WashAdminRequest.objects.filter(wash=wash)
    if request.method != "POST":
        return render(request, "accounts/wash_admin_review.html", {
            "wash": wash, "item": get_object_or_404(rows, pk=request_id),
        })
    decision = posted_choice(request, "decision", ("approve", "reject"))
    if not decision:
        return HttpResponseBadRequest("تصمیم معتبر نیست.")
    try:
        with transaction.atomic():
            item = get_object_or_404(rows.select_for_update(), pk=request_id)
            if item.applicant_id == request.user.pk:
                raise PermissionDenied
            if item.status != "Pending":
                return HttpResponse("این درخواست قبلاً بررسی شده است.", status=409)
            if decision == "approve":
                if not User.objects.select_for_update().filter(pk=item.applicant_id, is_active=True).exists():
                    return HttpResponse("حساب متقاضی غیرفعال است.", status=409)
                item.status = "Approved"
            else:
                item.status = "Rejected"
            item.reviewed_by = request.user
            item.reviewed_at = timezone.now()
            item.save(update_fields=["status", "reviewed_by", "reviewed_at"])
            if decision == "approve":
                WashAdmin.objects.create(wash=wash, user_id=item.applicant_id, application=item)
    except IntegrityError:
        return HttpResponse("ثبت تصمیم انجام نشد. درخواست را دوباره بررسی کنید.", status=409)
    return redirect("admin_review", pk=pk, request_id=request_id)


@never_cache
@require_safe
@login_required(login_url="login")
def admin_list(request, pk):
    wash = owner_target(request, pk)
    members = list(WashAdmin.objects.filter(wash=wash).select_related("application").order_by("pk"))
    active = sum(member.is_active for member in members)
    return render(request, "accounts/wash_admin_list.html", {
        "wash": wash, "members": members, "active": active, "inactive": len(members) - active,
    })


@never_cache
@require_POST
@login_required(login_url="login")
def admin_status(request, pk, admin_id):
    wash = owner_target(request, pk, admin_id)
    state = posted_choice(request, "state", ("activate", "deactivate"))
    if not state:
        return HttpResponseBadRequest("وضعیت معتبر نیست.")
    if not WashAdmin.objects.filter(wash=wash, pk=admin_id).update(is_active=state == "activate"):
        raise Http404
    return redirect("admin_list", pk=pk)


@never_cache
@require_safe
@login_required(login_url="login")
def admin_dashboard(request, pk=None):
    choices = admin_memberships(request.user).values("wash_id", "wash__name").order_by("wash__name", "wash_id")
    if pk is None:
        washes = list(choices)
        if not washes:
            raise PermissionDenied
        if len(washes) == 1:
            return redirect("admin_home", pk=washes[0]["wash_id"])
        return render(request, "accounts/wash_admin_dashboard.html", {"choices": washes})
    if not 0 < pk < 2**63:
        raise Http404
    membership = get_object_or_404(choices, wash_id=pk)
    return render(request, "accounts/wash_admin_dashboard.html", {
        "name": membership["wash__name"], "multiple": choices.exclude(wash_id=pk).exists(),
        "requests": customer_inbox(pk, request.user),
        "survey_summary": Survey.summary_for(pk),
    })


@never_cache
@require_safe
@login_required(login_url="login")
def marketer_dashboard(request):
    if not active_marketer(request.user):
        raise PermissionDenied
    invitation_url = None
    marketer_name = ""
    signer = invitation_signer()
    if signer is not None:
        # S08 preserves approved requests. The oldest approval gives the same
        # reference even if the marketer is approved again later.
        approved = MarketerRequest.objects.filter(
            user_id=request.user.pk, status=MarketerRequest.Status.APPROVED,
        ).order_by("pk").values("pk", "first_name", "last_name").first()
        if approved is not None:
            request_id = approved["pk"]
            marketer_name = f"{approved['first_name']} {approved['last_name']}"
            path = reverse("wash_invitation", kwargs={"token": signer.sign(str(request_id))})
            invitation_url = request.build_absolute_uri(path)
    return render(request, "accounts/marketer_dashboard.html", {"invitation_url": invitation_url, "marketer_name": marketer_name})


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
