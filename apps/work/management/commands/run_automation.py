import time

from django.core.management.base import BaseCommand

from apps.work import automation


class Command(BaseCommand):
    help = "Create tasks, sync due dates, queue reminders and back up. --loop repeats every minute."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Keep running, once a minute")
        parser.add_argument("--force", action="store_true", help="Run even if automation is switched off")

    def handle(self, *args, **opts):
        while True:
            self.stdout.write(str(automation.run(force=opts["force"])))
            if not opts["loop"]:
                break
            time.sleep(60)
