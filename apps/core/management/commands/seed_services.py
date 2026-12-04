from django.core.management.base import BaseCommand

from apps.compliance.catalogue import load_default_services
from apps.compliance.models import Service


class Command(BaseCommand):
    help = "Load the default service catalogue. Existing services are kept as edited unless --update is given."

    def add_arguments(self, parser):
        parser.add_argument("--update", action="store_true", help="Overwrite existing services with the defaults")

    def handle(self, *args, **opts):
        created, updated = load_default_services(Service, update=opts["update"])
        self.stdout.write(self.style.SUCCESS(f"Services created: {created}, updated: {updated}"))
