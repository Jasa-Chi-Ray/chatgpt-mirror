import time
import logging
from django.core.management.base import BaseCommand
from django.db import close_old_connections, DatabaseError
from django.utils import timezone
from app.accounts.models import GatewayRevocation
from app.accounts.revocations import deliver


class Command(BaseCommand):
    help = "Deliver pending gateway revocations with persistent retry"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")

    def handle(self, *args, **options):
        next_share_cleanup = 0
        while True:
            close_old_connections()
            if time.monotonic() >= next_share_cleanup:
                from app.accounts.views.sharing import cleanup
                try:
                    cleanup()
                except DatabaseError:
                    logging.getLogger(__name__).warning("分享副本清理暂未完成，将在下一轮重试")
                next_share_cleanup = time.monotonic() + 3600
            ids = list(GatewayRevocation.objects.filter(next_attempt_at__lte=timezone.now())
                       .order_by("next_attempt_at").values_list("pk", flat=True)[:100])
            for event_id in ids:
                deliver(event_id)
            from app.accounts.models import UserWorkModeSync
            from app.accounts.work_mode_sync import deliver as deliver_mode
            for event_id in UserWorkModeSync.objects.filter(next_attempt_at__lte=timezone.now()).order_by('next_attempt_at').values_list('pk',flat=True)[:100]:
                deliver_mode(event_id)
            if options["once"]:
                return
            time.sleep(2)
