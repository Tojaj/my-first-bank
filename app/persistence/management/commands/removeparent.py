"""Remove the account of a parent from the server (spec section 6 point 8).

Like `changepassword`, it does not import `mfb.services` or `mfb.wsgi`.
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from domain.clock import SystemClock
from domain.errors import OnlyAccount, UnknownAccount
from persistence.accounts import ParentAccounts
from persistence.management.commands.changepassword import unknown_account


class Command(BaseCommand):
    help = "Remove the account of a parent and sign it out everywhere. The bank does not change."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("name", metavar="NAME", help="sign-in name of the parent")

    def handle(self, *args: Any, name: str, **options: Any) -> None:
        try:
            ParentAccounts(SystemClock()).remove(name)
        except UnicodeError:
            raise CommandError("The name is not valid UTF-8 text.") from None
        except UnknownAccount as error:
            raise CommandError(unknown_account(error)) from None
        except OnlyAccount:
            raise CommandError(
                "This is the only account, so it stays. To set a new password for it, use "
                "changepassword."
            ) from None
        self.stdout.write(self.style.SUCCESS(f"{name} can no longer sign in."))
