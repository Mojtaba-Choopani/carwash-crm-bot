import base64
import json
import re
from datetime import timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import CustomerMembership, WebPushDelivery, WebPushSubscription
from .validators import normalize_mobile


BROWSER_SESSION = "web_push_browser_session"
PROVIDER_HOSTS = frozenset({
    "fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com",
})


def valid_key(value, size):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", value):
        return False
    decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)) if len(value) % 4 != 1 else b""
    return (len(decoded) == size and (size != 65 or decoded[0] == 4)
            and base64.urlsafe_b64encode(decoded).decode().rstrip("=") == value)


def safe_endpoint(endpoint, *, test=False):
    if not 0 < len(endpoint) <= 2048 or not re.fullmatch(r"[!-~]+", endpoint) or "\\" in endpoint:
        return False
    try:
        target = urlsplit(endpoint)
    except ValueError:
        return False
    hosts = {"push.example.test"} if test else PROVIDER_HOSTS
    return (target.scheme == "https" and target.netloc in hosts and target.path.startswith("/")
            and len(target.path) > 1 and "#" not in endpoint
            and (not test or endpoint in settings.WEB_PUSH_TEST_ENDPOINTS))


def push_mode():
    database = settings.DATABASES["default"]["NAME"]
    if database in ("appcarwash_acceptance", "appcarwash_test"):
        return "test"
    if database and database != "appcarwash_dev" and settings.WEB_PUSH_ENABLED and not settings.LOCAL_OTP_PREVIEW:
        return "live"
    return ""


def push_available(mobile):
    if not valid_key(settings.WEB_PUSH_PUBLIC_KEY, 65):
        return False
    mode = push_mode()
    if mode == "test":
        return (mobile in settings.WEB_PUSH_TEST_MOBILES and normalize_mobile(mobile) == mobile
                and mobile.startswith("090000000") and bool(settings.WEB_PUSH_TEST_ENDPOINTS))
    return mode == "live"


def subscription_data(post, mobile):
    fields = ("endpoint", "p256dh", "auth")
    if set(post) - {*fields, "csrfmiddlewaretoken"} or any(len(post.getlist(field)) != 1 for field in fields):
        return None
    data = {field: post[field] for field in fields}
    if (safe_endpoint(data["endpoint"], test=push_mode() == "test")
            and len(data["p256dh"]) == 87 and valid_key(data["p256dh"], 65)
            and len(data["auth"]) == 22 and valid_key(data["auth"], 16)
            and push_available(mobile)):
        return data
    return None


def enqueue_push(recipients):
    if not recipients or not push_mode() or not valid_key(settings.WEB_PUSH_PUBLIC_KEY, 65):
        return
    recipients_by_customer = {
        row.membership.customer_id: row for row in
        recipients[0].message.recipients.select_related("membership")
    }
    test = push_mode() == "test"
    subscriptions = WebPushSubscription.objects.filter(
        customer_id__in=recipients_by_customer, active=True,
    ).select_related("customer")
    WebPushDelivery.objects.bulk_create(
        WebPushDelivery(recipient=recipients_by_customer[sub.customer_id], subscription=sub)
        for sub in subscriptions
        if push_available(sub.customer.mobile) and safe_endpoint(sub.endpoint, test=test)
    )


def claim_delivery():
    status = WebPushDelivery.Status
    with transaction.atomic():
        job = WebPushDelivery.objects.select_for_update(skip_locked=True).filter(
            status=status.PENDING, next_attempt_at__lte=timezone.now(), attempts__lt=3,
        ).order_by("next_attempt_at", "pk").first()
        if job:
            # A crash after claiming cannot establish whether the provider accepted the request.
            job.attempts += 1
            job.status = status.UNCERTAIN
            job.save(update_fields=["attempts", "status"])
    return job


def dispatch_delivery(job, send):
    status = WebPushDelivery.Status
    with transaction.atomic():
        delivery = WebPushDelivery.objects.select_related("recipient__message").select_for_update(of=("self",)).get(
            pk=job.pk,
        )
        if delivery.status != status.UNCERTAIN or delivery.attempts != job.attempts:
            return
        membership = CustomerMembership.approved().filter(
            pk=delivery.recipient.membership_id, promo_enabled=True, customer__is_active=True,
            wash_id=delivery.recipient.message.wash_id,
        ).select_for_update(of=("self",)).first()
        subscription = WebPushSubscription.objects.select_related("customer").select_for_update(of=("self",)).get(
            pk=delivery.subscription_id,
        )
        now = timezone.now()
        if (not membership or membership.customer_id != subscription.customer_id or not subscription.active
                or not push_available(subscription.customer.mobile)
                or not safe_endpoint(subscription.endpoint, test=push_mode() == "test")
                or delivery.recipient.message.sent_at + timedelta(days=1) <= now):
            delivery.status = status.SKIPPED
        else:
            code, retry_after = send(subscription, delivery.pk)
            if code in (404, 410):
                subscription.active = False
                subscription.save(update_fields=["active"])
            if code is None:
                delivery.status = status.UNCERTAIN
            elif 200 <= code < 300:
                delivery.status = status.ACCEPTED
            elif delivery.attempts < 3 and (code == 429 or 500 <= code < 600):
                delay = max(60 * 2 ** (delivery.attempts - 1), retry_after)
                delivery.next_attempt_at = now + timedelta(seconds=min(delay, 86400))
                delivery.status = status.PENDING
            else:
                delivery.status = status.FAILED
        delivery.save(update_fields=["status", "next_attempt_at"])


def live_push_key_path():
    if push_mode() != "live" or not settings.WEB_PUSH_PRIVATE_KEY_FILE or not settings.WEB_PUSH_SUBJECT:
        return None
    path = Path(settings.WEB_PUSH_PRIVATE_KEY_FILE)
    if not path.is_absolute():
        return None
    path = path.resolve()
    if path.is_relative_to(settings.BASE_DIR.resolve()) or not path.is_file():
        return None
    return path


def send_to_provider(subscription, delivery_id):
    # This gate also prevents network delivery if this function is called outside the command.
    path = live_push_key_path()
    if not path or not safe_endpoint(subscription.endpoint):
        return 400, 0

    import requests
    from py_vapid import Vapid, VapidException
    from pywebpush import WebPushException, WebPusher

    class PushSession(requests.Session):
        def resolve_redirects(self, *args, **kwargs):
            return iter(())

    with PushSession() as session:
        session.trust_env = False
        try:
            pusher = WebPusher({
                "endpoint": subscription.endpoint, "keys": {"auth": subscription.auth, "p256dh": subscription.p256dh},
            })
            encoded = pusher.encode(json.dumps({"delivery": str(delivery_id)}).encode(), "aes128gcm")
            vapid = Vapid.from_file(str(path))
            headers = vapid.sign({
                "sub": settings.WEB_PUSH_SUBJECT,
                "aud": f"https://{urlsplit(subscription.endpoint).netloc}",
            })
            response = session.post(
                subscription.endpoint, data=encoded["body"],
                headers={**headers, "Content-Encoding": "aes128gcm", "TTL": "3600", "Topic": f"delivery-{delivery_id}"},
                timeout=(3, 5), allow_redirects=False, stream=True,
            )
        except requests.RequestException:
            return None, 0
        except (ValueError, OSError, VapidException, WebPushException):
            return 400, 0
        with response:
            value = response.headers.get("Retry-After", "")
            try:
                delay = int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 else int(
                    (parsedate_to_datetime(value) - timezone.now()).total_seconds(),
                )
            except (TypeError, ValueError, OverflowError):
                delay = 0
            return response.status_code, delay
