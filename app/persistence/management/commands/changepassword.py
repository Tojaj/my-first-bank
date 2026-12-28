"""Set a forgotten password from the server: the only way back in (spec section 6 point 8).

Replaces Django's command of the same name, which would leave the account locked. It does not
import `mfb.services` or `mfb.wsgi`: a running server owns the startup check and the tick.
"""

import getpass
import sys
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from domain.clock import SystemClock
from domain.errors import (
    CommonPassword,
    ControlCharacterError,
    DomainError,
    PasswordMismatch,
    PasswordTooShort,
    UnknownAccount,
)
from persistence.accounts import ParentAccounts


class Command(BaseCommand):
    help = "Set a new password for a parent who forgot it, and unlock the account."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("name", metavar="NAME", help="sign-in name of the parent")

    def handle(self, *args: Any, name: str, **options: Any) -> None:
        # Without this, getpass would read a piped password, which stays in the shell history.
        if not sys.stdin.isatty():
            raise CommandError("This command needs a terminal, to ask for the new password.")
        try:
            password = getpass.getpass("New password: ")
            confirmation = getpass.getpass("New password again: ")
            ParentAccounts(SystemClock()).reset_password(name, password, confirmation)
        except (KeyboardInterrupt, EOFError):
            raise CommandError("Cancelled, nothing was changed.") from None
        except UnicodeError:
            raise CommandError("The name or password is not valid UTF-8 text.") from None
        except DomainError as error:
            raise CommandError(_sentence(error)) from None
        self.stdout.write(self.style.SUCCESS(f"The password of {name} is changed."))


def _sentence(error: DomainError) -> str:
    match error:
        case PasswordMismatch():
            return "The two passwords differ."
        case PasswordTooShort():
            return f"The password must have at least {error.minimum} characters."
        case CommonPassword():
            return "The password is too common."
        case ControlCharacterError():
            return "The password contains a control character, such as Tab."
        case UnknownAccount():
            return unknown_account(error)
        case _:
            raise error


def unknown_account(error: UnknownAccount) -> str:
    if not error.sign_in_names:
        return "There is no parent account yet."
    return f"No account has this sign-in name. Existing: {', '.join(error.sign_in_names)}."
