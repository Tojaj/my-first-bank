"""Parent accounts: creation, passwords and the lock after failed attempts (spec section 6).

The only code that checks or sets a password, so that every guess is counted. Accounts are not
part of the bank: they do not go through the write gateway and work while it is not ready.
"""

from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import CommonPasswordValidator
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from domain.access import SignInLock, check_new_password, clean_sign_in_name
from domain.clock import Clock
from domain.errors import (
    AccountsExist,
    CommonPassword,
    DomainError,
    OnlyAccount,
    SignInLocked,
    SignInNameTaken,
    UnknownAccount,
    WrongCredentials,
)
from domain.text import clean_name
from persistence.models import ParentAccount


class ParentAccounts:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._common_passwords = CommonPasswordValidator()

    def has_accounts(self) -> bool:
        return ParentAccount.objects.exists()

    def all(self) -> list[ParentAccount]:
        return list(ParentAccount.objects.order_by("sign_in_name"))

    def create(
        self, sign_in_name: str, display_name: str, password: str, confirmation: str
    ) -> ParentAccount:
        return self._create(sign_in_name, display_name, password, confirmation, only_first=False)

    def create_first(
        self, sign_in_name: str, display_name: str, password: str, confirmation: str
    ) -> ParentAccount:
        """Create the account of the setup page, or raise `AccountsExist` (section 6 point 10)."""
        return self._create(sign_in_name, display_name, password, confirmation, only_first=True)

    def verify_password(self, sign_in_name: str, password: str) -> ParentAccount:
        """Return the account, or raise `WrongCredentials` or `SignInLocked`.

        Attempts with an unknown name are not counted: anyone on the network could otherwise fill
        the database.
        """
        account_id = (
            ParentAccount.objects.filter(sign_in_name=_stored_name(sign_in_name))
            .values_list("pk", flat=True)
            .first()
        )
        if account_id is None:
            make_password(password)  # takes about as long as checking one
            raise WrongCredentials
        return self._verify(account_id, password)

    def change_password(
        self, account_id: int, current: str, new: str, confirmation: str
    ) -> ParentAccount:
        """Replace the password; a wrong `current` counts as a failed sign-in.

        Returns the account with its new hash, on which the parent's session depends.
        """
        return self._verify(account_id, current, new_hash=self._hash_new(new, confirmation))

    def reset_password(self, sign_in_name: str, new: str, confirmation: str) -> None:
        """Set a forgotten password and unlock the account, for the operator only (point 8)."""
        new_hash = self._hash_new(new, confirmation)
        updated = ParentAccount.objects.filter(sign_in_name=_stored_name(sign_in_name)).update(
            password=new_hash, failed_attempts=0, locked_until_utc_ms=None
        )
        if not updated:
            raise self._unknown_account()

    def remove(self, sign_in_name: str) -> None:
        """Remove an account, which also ends its sessions, for the operator only (point 8)."""
        with transaction.atomic(durable=True):
            account = ParentAccount.objects.filter(sign_in_name=_stored_name(sign_in_name)).first()
            if account is None:
                raise self._unknown_account()
            if ParentAccount.objects.count() == 1:
                raise OnlyAccount
            account.delete()

    def _unknown_account(self) -> UnknownAccount:
        return UnknownAccount(sign_in_names=tuple(a.sign_in_name for a in self.all()))

    def _create(
        self,
        sign_in_name: str,
        display_name: str,
        password: str,
        confirmation: str,
        *,
        only_first: bool,
    ) -> ParentAccount:
        account = ParentAccount(
            sign_in_name=clean_sign_in_name(sign_in_name),
            display_name=clean_name(display_name),
            password=self._hash_new(password, confirmation),
        )
        try:
            with transaction.atomic(durable=True):
                if only_first and self.has_accounts():
                    raise AccountsExist
                account.save(force_insert=True)
        except IntegrityError:
            if not ParentAccount.objects.filter(sign_in_name=account.sign_in_name).exists():
                raise
            raise SignInNameTaken from None
        return account

    def _hash_new(self, password: str, confirmation: str) -> str:
        check_new_password(password, confirmation)
        try:
            self._common_passwords.validate(password)
        except ValidationError:
            raise CommonPassword from None
        return make_password(password)

    def _verify(
        self, account_id: int, password: str, *, new_hash: str | None = None
    ) -> ParentAccount:
        """Check the password, store the outcome and, if it was correct, the new hash.

        One transaction, which holds SQLite's write lock while the password is hashed: guesses
        sent at once are checked one after another and none escapes the count. It is durable and
        errors are raised only after it, because a rollback would lose the count.
        """
        with transaction.atomic(durable=True):
            now = self._clock.now_utc_ms()
            account = ParentAccount.objects.get(pk=account_id)
            lock = SignInLock(account.failed_attempts, account.locked_until_utc_ms)
            correct = False
            if not lock.is_locked(now):
                correct = account.check_password(password)
                lock = SignInLock(0, None) if correct else lock.after_failure(now)
                account.failed_attempts = lock.failed_attempts
                account.locked_until_utc_ms = lock.locked_until_utc_ms
                changed = ["failed_attempts", "locked_until_utc_ms"]
                if correct and new_hash is not None:
                    account.password = new_hash
                    changed.append("password")
                account.save(update_fields=changed)
        if correct:
            return account
        if lock.locked_until_utc_ms is not None and lock.is_locked(now):
            raise SignInLocked(until_utc_ms=lock.locked_until_utc_ms)
        raise WrongCredentials


def _stored_name(sign_in_name: str) -> str | None:
    """The name to look for; `None`, which no account has, if it could never be stored."""
    try:
        return clean_sign_in_name(sign_in_name)
    except DomainError:
        return None
