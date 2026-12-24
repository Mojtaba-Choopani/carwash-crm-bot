from django.core.management.base import BaseCommand, CommandError

from accounts.web_push import claim_delivery, dispatch_delivery, live_push_key_path, send_to_provider


class Command(BaseCommand):
    help = "Process a bounded batch of due Web Push deliveries using external VAPID configuration."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=25, choices=range(1, 101), metavar="1–100")

    def handle(self, *args, **options):
        if not live_push_key_path():
            raise CommandError("Live Web Push is disabled or its external credentials are unavailable.")
        processed = 0
        while processed < options["limit"]:
            job = claim_delivery()
            if job is None:
                break
            dispatch_delivery(job, send_to_provider)
            processed += 1
        self.stdout.write(f"Processed {processed} Web Push queue item(s).")
