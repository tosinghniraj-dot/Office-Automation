import getpass

from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import Role, User


class Command(BaseCommand):
    help = "Create the first Partner login (full access). Run once after installation."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--first-name", default="")
        parser.add_argument("--last-name", default="")
        parser.add_argument("--email", default="")

    def handle(self, *args, **o):
        if User.objects.filter(username=o["username"]).exists():
            raise CommandError("That username already exists.")
        pw = getpass.getpass("Password: ")
        if len(pw) < 8 or pw != getpass.getpass("Repeat password: "):
            raise CommandError("Passwords must match and be at least 8 characters.")
        User.objects.create_superuser(
            username=o["username"], email=o["email"], password=pw, first_name=o["first_name"],
            last_name=o["last_name"], role=Role.PARTNER,
        )
        self.stdout.write(self.style.SUCCESS(f"Partner login '{o['username']}' created."))
