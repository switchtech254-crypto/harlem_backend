"""Create (or reset) the login your client uses for the simple shop panel at /manage/.

    python manage.py create_shop_manager --username grace --first-name Grace --email grace@example.com
    python manage.py create_shop_manager --username grace --reset      # new password for an existing user

The account is staff but NOT a superuser, so it can use the shop panel (and only a limited part of the
technical /admin/) but cannot change the system. A strong password is generated and shown ONCE.
"""
import secrets

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create a shop-manager login for the simple shop panel."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--first-name", default="")
        parser.add_argument("--email", default="")
        parser.add_argument("--password", default="", help="Leave out to generate a strong one.")
        parser.add_argument("--reset", action="store_true", help="Set a new password for an existing user.")

    def handle(self, *args, username, first_name, email, password, reset, **opts):
        User = get_user_model()
        user = User.objects.filter(username=username).first()
        if user and not reset:
            raise CommandError(f"'{username}' already exists. Add --reset to give them a new password.")
        if reset and not user:
            raise CommandError(f"No user called '{username}'.")

        password = password or secrets.token_urlsafe(9)
        if user is None:
            user = User(username=username, first_name=first_name, email=email, is_staff=True, is_superuser=False)
        user.is_active = True
        user.set_password(password)
        user.save()

        if not Group.objects.filter(name="Store Manager").exists():
            call_command("setup_roles", verbosity=0)
        user.groups.add(Group.objects.get(name="Store Manager"))

        self.stdout.write(self.style.SUCCESS(f"\nShop panel login {'reset' if reset else 'created'}:"))
        self.stdout.write(f"  Address : /manage/   (e.g. https://your-backend-domain/manage/)")
        self.stdout.write(f"  Username: {username}")
        self.stdout.write(f"  Password: {password}")
        self.stdout.write("Write this down now: the password is not shown again. They can change it inside the panel.\n")
