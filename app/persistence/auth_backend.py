"""Finds the parent of a session for Django (`AUTHENTICATION_BACKENDS`)."""

from django.contrib.auth.backends import BaseBackend

from persistence.models import ParentAccount


class SessionBackend(BaseBackend):
    """Has no `authenticate`, so Django's own sign-in always fails.

    Passwords are checked only by `ParentAccounts.verify_password`, which counts failures.
    """

    def get_user(self, user_id: int) -> ParentAccount | None:
        return ParentAccount.objects.filter(pk=user_id).first()
