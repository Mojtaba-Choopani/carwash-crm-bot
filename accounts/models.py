import hmac
import secrets
from calendar import monthrange
from datetime import timedelta
from math import ceil
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables

from .validators import normalize_mobile


class UserManager(BaseUserManager):
    def get_by_natural_key(self, username):
        return super().get_by_natural_key(normalize_mobile(username))

    async def aget_by_natural_key(self, username):
        return await super().aget_by_natural_key(normalize_mobile(username))


class User(AbstractBaseUser):
    id = models.BigAutoField(primary_key=True)
    mobile = models.CharField(max_length=11, unique=True)
    full_name = models.CharField(max_length=300, blank=True)
    session_version = models.UUIDField(null=True, editable=False)
    is_active = models.BooleanField(default=True)
    password = models.CharField(max_length=128, default=UNUSABLE_PASSWORD_PREFIX, editable=False)

    USERNAME_FIELD = "mobile"
    objects = UserManager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(mobile__regex=r"^09[0-9]{9}$"),
                name="accounts_user_mobile_format",
            ),
            models.CheckConstraint(
                condition=models.Q(password__startswith=UNUSABLE_PASSWORD_PREFIX),
                name="accounts_user_password_disabled",
            ),
        ]

    def clean(self):
        # Django's default username normalization also accepts full-width digits.
        try:
            self.mobile = normalize_mobile(self.mobile)
        except ValidationError as error:
            raise ValidationError({"mobile": error}) from error
        if self.has_usable_password():
            raise ValidationError("ورود با گذرواژه مجاز نیست.")

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)


class SuperAdmin(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, primary_key=True)
    is_active = models.BooleanField(default=True)


class Marketer(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, primary_key=True)
    is_active = models.BooleanField(default=True)


class MarketerRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "Pending", "در انتظار بررسی"
        APPROVED = "Approved", "تأیید شده"
        REJECTED = "Rejected", "رد شده"

    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    mobile = models.CharField(max_length=11)
    submitted_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(SuperAdmin, on_delete=models.PROTECT, null=True, editable=False)
    reviewed_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user"], condition=models.Q(status="Pending"),
                name="one_pending_marketer_request_per_user",
            ),
        ]


class CarWashEnrollmentRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "Pending", "در انتظار بررسی"
        APPROVED = "Approved", "تأیید شده"
        REJECTED = "Rejected", "رد شده"

    id = models.BigAutoField(primary_key=True)
    applicant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    inviter = models.ForeignKey(Marketer, on_delete=models.PROTECT)
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    mobile = models.CharField(max_length=11)
    wash_name = models.CharField(max_length=150)
    address = models.CharField(max_length=500)
    description = models.TextField(max_length=2000, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)
    submitted_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    reviewed_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["applicant"], condition=models.Q(status="Pending"),
                name="one_pending_wash_enrollment_per_applicant",
            ),
            models.CheckConstraint(
                condition=models.Q(latitude__gte=-90, latitude__lte=90),
                name="wash_enrollment_latitude_range",
            ),
            models.CheckConstraint(
                condition=models.Q(longitude__gte=-180, longitude__lte=180),
                name="wash_enrollment_longitude_range",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=("Pending", "Approved", "Rejected")),
                name="wash_enrollment_status_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status="Pending", reviewed_at__isnull=True)
                    | models.Q(status__in=("Approved", "Rejected"), reviewed_at__isnull=False)
                ),
                name="wash_enrollment_review_time_valid",
            ),
        ]


class CarWash(models.Model):
    id = models.BigAutoField(primary_key=True)
    # The source enrollment provides the stable Wash Owner (applicant) and marketer (inviter).
    enrollment = models.OneToOneField(CarWashEnrollmentRequest, on_delete=models.PROTECT, editable=False)
    name = models.CharField(max_length=150)
    manager_first_name = models.CharField(max_length=150)
    manager_last_name = models.CharField(max_length=150)
    manager_mobile = models.CharField(max_length=11)
    address = models.CharField(max_length=500)
    description = models.TextField(max_length=2000, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(latitude__gte=-90, latitude__lte=90), name="wash_latitude_range",
            ),
            models.CheckConstraint(
                condition=models.Q(longitude__gte=-180, longitude__lte=180), name="wash_longitude_range",
            ),
        ]


class CarWashStatus(models.Model):
    class Status(models.TextChoices):
        QUIET = "Quiet", "خلوت"
        MODERATE = "Moderate", "کمی شلوغ"
        BUSY = "Busy", "شلوغ"

    validity = timedelta(hours=1)
    id = models.BigAutoField(primary_key=True)
    wash = models.ForeignKey(CarWash, on_delete=models.PROTECT, db_index=False)
    reported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    status = models.CharField(max_length=8, choices=Status.choices)
    reported_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(status__in=["Quiet", "Moderate", "Busy"]),
                                   name="wash_status_valid"),
        ]
        indexes = [
            models.Index(fields=["wash", "-reported_at", "-id"], name="wash_status_latest"),
        ]

    @classmethod
    def latest_reports(cls):
        # The primary key breaks timestamp ties between serialized reports.
        return cls.objects.order_by("-reported_at", "-id")

    @classmethod
    def current_for(cls, wash_id):
        report = cls.latest_reports().filter(wash_id=wash_id).first()
        if report and report.reported_at <= timezone.now() < report.reported_at + cls.validity:
            return report
        return None


class WashAdminRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "Pending", "در انتظار بررسی"
        APPROVED = "Approved", "تأیید شده"
        REJECTED = "Rejected", "رد شده"

    id = models.BigAutoField(primary_key=True)
    wash = models.ForeignKey(CarWash, on_delete=models.PROTECT)
    applicant = models.ForeignKey(User, on_delete=models.PROTECT, related_name="admin_applications")
    full_name = models.CharField(max_length=300)
    mobile = models.CharField(max_length=11)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="admin_reviews", null=True)
    reviewed_at = models.DateTimeField(null=True)

    class Meta:
        indexes = [models.Index(fields=["wash", "status", "-submitted_at"], name="admin_wash_inbox")]
        constraints = [
            models.UniqueConstraint(fields=["wash", "applicant"], condition=models.Q(status="Pending"),
                                    name="one_pending_admin_request_per_wash_user"),
            models.CheckConstraint(condition=models.Q(mobile__regex=r"^09[0-9]{9}$", full_name__regex=r"\S"),
                                   name="admin_request_identity"),
            models.CheckConstraint(
                condition=(
                    models.Q(status="Pending", reviewed_at__isnull=True, reviewed_by__isnull=True)
                    | (models.Q(status__in=["Approved", "Rejected"], reviewed_at__isnull=False,
                                reviewed_by__isnull=False, reviewed_at__gte=models.F("submitted_at"))
                       & ~models.Q(reviewed_by=models.F("applicant")))
                ), name="admin_request_decision",
            ),
        ]


class WashAdmin(models.Model):
    id = models.BigAutoField(primary_key=True)
    wash = models.ForeignKey(CarWash, on_delete=models.PROTECT)
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    application = models.OneToOneField(WashAdminRequest, on_delete=models.PROTECT)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["wash", "user"], name="unique_wash_admin_membership"),
        ]
        indexes = [models.Index(fields=["user", "is_active"], name="admin_user_access")]


class CustomerRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "Pending", "در انتظار تأیید"
        APPROVED = "Approved", "تأیید شده"
        REJECTED = "Rejected", "رد شده"
        EXPIRED = "Expired", "منقضی شده"

    lifetime = timedelta(hours=24)
    id = models.BigAutoField(primary_key=True)
    customer = models.ForeignKey(User, on_delete=models.PROTECT, related_name="customer_requests")
    wash = models.ForeignKey(CarWash, on_delete=models.PROTECT)
    kind = models.CharField(max_length=16, default="Registration", editable=False)
    scan_id = models.UUIDField(editable=False)
    full_name = models.CharField(max_length=300)
    mobile = models.CharField(max_length=11)
    submitted_at = models.DateTimeField(default=timezone.now, editable=False)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(User, on_delete=models.PROTECT, null=True, related_name="customer_reviews")
    reviewed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["customer"], condition=models.Q(status="Pending"),
                                    name="one_pending_customer_request"),
            models.CheckConstraint(condition=models.Q(kind__in=["Registration", "Visit"], mobile__regex=r"^09[0-9]{9}$")
                                   & ~models.Q(full_name=""), name="customer_registration_fields"),
            models.CheckConstraint(condition=(
                models.Q(status__in=["Pending", "Expired"], reviewed_by__isnull=True, reviewed_at__isnull=True)
                | (models.Q(status__in=["Approved", "Rejected"], reviewed_by__isnull=False,
                            reviewed_at__isnull=False, reviewed_at__gte=models.F("submitted_at"),
                            reviewed_at__lt=models.F("submitted_at") + timedelta(hours=24))
                   & ~models.Q(customer=models.F("reviewed_by")))
            ), name="customer_decision_valid"),
        ]
        indexes = [models.Index(fields=["wash", "status", "submitted_at"], name="customer_request_inbox")]

    @classmethod
    def pending(cls, now):
        return cls.objects.filter(status=cls.Status.PENDING, submitted_at__gt=now - cls.lifetime)

    @classmethod
    def expire_for(cls, customer_id, now):
        # Called only on writes while holding the customer's row lock.
        cls.objects.filter(customer_id=customer_id, status=cls.Status.PENDING,
                           submitted_at__lte=now - cls.lifetime).update(status=cls.Status.EXPIRED)

    @property
    def deadline(self):
        return self.submitted_at + self.lifetime

    @property
    def remaining_seconds(self):
        return max(0, ceil((self.deadline - timezone.now()).total_seconds()))

    @property
    def effective_status(self):
        if self.status == self.Status.PENDING and timezone.now() >= self.deadline:
            return self.Status.EXPIRED
        return self.status


class CustomerMembership(models.Model):
    id = models.BigAutoField(primary_key=True)
    customer = models.ForeignKey(User, on_delete=models.PROTECT)
    wash = models.ForeignKey(CarWash, on_delete=models.PROTECT)
    registration = models.OneToOneField(CustomerRequest, on_delete=models.PROTECT)
    joined_at = models.DateTimeField()
    promo_enabled = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["customer", "wash"], name="one_customer_membership_per_wash"),
        ]

    @classmethod
    def approved(cls):
        return cls.objects.filter(
            registration__status=CustomerRequest.Status.APPROVED,
            registration__kind="Registration", registration__customer_id=models.F("customer_id"),
            registration__wash_id=models.F("wash_id"),
        )

    @classmethod
    def approved_for(cls, customer_id):
        return cls.approved().filter(customer_id=customer_id)


class Visit(models.Model):
    id = models.BigAutoField(primary_key=True)
    membership = models.ForeignKey(CustomerMembership, on_delete=models.PROTECT)
    request = models.OneToOneField(CustomerRequest, on_delete=models.PROTECT)
    approved_at = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=["membership", "-approved_at", "-id"], name="membership_last_visit")]

    @classmethod
    def next_allowed(cls, membership):
        last = cls.objects.filter(membership=membership).order_by("-approved_at", "-pk").first()
        return (last.approved_at if last else membership.joined_at) + timedelta(hours=24)

    @classmethod
    def survey_eligible_for(cls, customer_id):
        return cls.objects.filter(
            membership__customer_id=customer_id,
            request__customer_id=customer_id,
            request__wash_id=models.F("membership__wash_id"),
            request__status=CustomerRequest.Status.APPROVED,
        )


class CustomerGroups:
    class Group(models.TextChoices):
        ACTIVE = "active", "مشتری های فعال"
        NEW = "new", "مشتری های جدید"
        LOYAL = "loyal", "مشتری وفادار"
        AT_RISK = "at_risk", "مشتری در خطر از دست رفتن"
        LOST = "lost", "مشتری از دست رفته"

    def __init__(self, wash_id, at):
        local_time = at.astimezone(ZoneInfo("Asia/Tehran"))

        def months_ago(months):
            year, month = divmod(local_time.year * 12 + local_time.month - 1 - months, 12)
            month += 1
            return local_time.replace(year=year, month=month, day=min(local_time.day, monthrange(year, month)[1]))

        one_month, two_months, three_months = (months_ago(months) for months in (1, 2, 3))
        valid_visits = models.Q(
            visit__request__status=CustomerRequest.Status.APPROVED,
            visit__request__customer_id=models.F("customer_id"),
            visit__request__wash_id=models.F("wash_id"),
            visit__approved_at__lte=at,
        )
        self.memberships = CustomerMembership.approved().filter(wash_id=wash_id).annotate(
            first_visit=models.Min("visit__approved_at", filter=valid_visits),
            last_visit=models.Max("visit__approved_at", filter=valid_visits),
            recent_visits=models.Count("visit", filter=valid_visits & models.Q(visit__approved_at__gte=three_months)),
        )
        self.criteria = {
            self.Group.ACTIVE: models.Q(last_visit__gte=three_months),
            self.Group.NEW: models.Q(first_visit__gte=one_month),
            self.Group.LOYAL: models.Q(recent_visits__gte=3),
            self.Group.AT_RISK: models.Q(last_visit__gte=three_months, last_visit__lte=two_months),
            self.Group.LOST: models.Q(last_visit__lt=three_months),
        }

    def members(self, group):
        return self.memberships.filter(self.criteria[self.Group(group)])

    def counts(self):
        return self.memberships.aggregate(**{
            group.value: models.Count("pk", filter=criterion)
            for group, criterion in self.criteria.items()
        })


class GroupMessage(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    wash = models.ForeignKey(CarWash, on_delete=models.PROTECT)
    sender = models.ForeignKey(User, on_delete=models.PROTECT)
    group = models.CharField(max_length=8, choices=CustomerGroups.Group.choices)
    body = models.CharField(max_length=2000)
    sent_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~models.Q(body=""), name="group_message_body_present"),
            models.CheckConstraint(
                condition=models.Q(group__in=CustomerGroups.Group.values), name="group_message_known_group",
            ),
        ]


class GroupMessageRecipient(models.Model):
    id = models.BigAutoField(primary_key=True)
    message = models.ForeignKey(GroupMessage, on_delete=models.PROTECT, related_name="recipients")
    membership = models.ForeignKey(CustomerMembership, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["message", "membership"], name="one_group_message_per_membership"),
        ]

    @classmethod
    def for_customer(cls, customer_id):
        return cls.objects.filter(
            membership__customer_id=customer_id, membership__wash_id=models.F("message__wash_id"),
        )


class WebPushSubscription(models.Model):
    id = models.BigAutoField(primary_key=True)
    customer = models.ForeignKey(User, on_delete=models.PROTECT)
    endpoint = models.URLField(max_length=2048, unique=True)
    p256dh = models.CharField(max_length=87)
    auth = models.CharField(max_length=22)
    browser_session = models.UUIDField()
    active = models.BooleanField(default=True)


class WebPushDelivery(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        ACCEPTED = "accepted"
        FAILED = "failed"
        SKIPPED = "skipped"
        UNCERTAIN = "uncertain"

    id = models.BigAutoField(primary_key=True)
    recipient = models.ForeignKey(GroupMessageRecipient, on_delete=models.PROTECT, related_name="push_deliveries")
    subscription = models.ForeignKey(WebPushSubscription, on_delete=models.PROTECT)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["recipient", "subscription"], name="one_push_per_subscription"),
            models.CheckConstraint(
                condition=models.Q(status__in=("pending", "accepted", "failed", "skipped", "uncertain")),
                name="web_push_known_status",
            ),
            models.CheckConstraint(condition=models.Q(attempts__lte=3), name="web_push_max_attempts"),
        ]
        indexes = [models.Index(fields=["next_attempt_at", "id"], condition=models.Q(status="pending"),
                                name="web_push_due")]


class Survey(models.Model):
    visit = models.OneToOneField(Visit, primary_key=True, on_delete=models.PROTECT)
    rating = models.PositiveSmallIntegerField()
    comment = models.CharField(max_length=2000, blank=True)
    submitted_at = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__gte=1, rating__lte=5), name="survey_rating_1_to_5",
            ),
        ]

    @classmethod
    def summary_for(cls, wash_id):
        return cls.objects.filter(visit__membership__wash_id=wash_id).aggregate(
            average=models.Avg("rating"),
            participants=models.Count("visit__membership__customer_id", distinct=True),
        )


class MobileOTP(models.Model):
    class Purpose(models.TextChoices):
        LOGIN = "login"
        MOBILE_CHANGE = "mobile_change"

    mobile = models.CharField(max_length=11, primary_key=True)
    purpose = models.CharField(max_length=13, choices=Purpose.choices, default=Purpose.LOGIN)
    challenge = models.CharField(max_length=32)
    digest = models.CharField(max_length=64)
    sent_at = models.DateTimeField(null=True)
    failures = models.PositiveSmallIntegerField(default=0)

    interval = timedelta(minutes=5)

    @sensitive_variables()
    def code_digest(self, code):
        payload = f"mobile-otp:{self.mobile}:{self.challenge}:{code}".encode()
        return hmac.digest(settings.SECRET_KEY.encode(), payload, "sha256").hex()

    @classmethod
    @transaction.atomic
    @sensitive_variables()
    def issue(cls, mobile, *, purpose=Purpose.LOGIN):
        otp, _ = cls.objects.select_for_update().get_or_create(mobile=mobile)
        if otp.sent_at and timezone.now() < otp.sent_at + cls.interval:
            return otp.challenge, None, False
        otp.purpose = purpose
        otp.challenge = secrets.token_hex(16)
        code = f"{secrets.randbelow(100000):05d}"
        otp.digest = otp.code_digest(code)
        otp.failures = 0
        preview = send_sms(mobile, f"کد تأیید برای شماره موبایل {mobile} برابر است با {code}")
        otp.sent_at = timezone.now()
        otp.save(update_fields=["purpose", "challenge", "digest", "failures", "sent_at"])
        return otp.challenge, preview, True

    @classmethod
    @transaction.atomic
    @sensitive_variables()
    def verify(cls, mobile, challenge, code, *, purpose=Purpose.LOGIN):
        otp = cls.objects.select_for_update().filter(mobile=mobile).first()
        if (not otp or otp.purpose != purpose or otp.challenge != challenge or not otp.digest or not otp.sent_at
                or otp.failures >= 5 or timezone.now() >= otp.sent_at + cls.interval):
            return False
        if not hmac.compare_digest(otp.digest, otp.code_digest(code)):
            otp.failures += 1
            otp.save(update_fields=["failures"])
            return False
        otp.digest = ""
        otp.save(update_fields=["digest"])
        return True


@sensitive_variables()
def send_sms(mobile, text):
    # A future provider should send text and return None on success.
    if settings.LOCAL_OTP_PREVIEW:
        return text
    raise NotImplementedError("SMS delivery is disabled.")
