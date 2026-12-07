import time
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from app.accounts.official_sharing import withdraw_one


class Command(BaseCommand):
    help = 'Withdraw expired or interrupted official shares with bounded retries'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true')

    def handle(self, *args, **options):
        while True:
            close_old_connections()
            try:
                withdraw_one()
            except Exception:
                pass
            finally:
                close_old_connections()
            if options['once']:
                return
            time.sleep(5)
