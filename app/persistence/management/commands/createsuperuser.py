"""Refuse Django's command: all parents are equal and the app creates them (spec section 6)."""

from typing import Any

from django.contrib.auth.management.commands import createsuperuser
from django.core.management.base import CommandError


class Command(createsuperuser.Command):
    help = "Not available: the first parent account is created on the setup page of the app."

    def handle(self, *args: Any, **options: Any) -> None:
        raise CommandError("The first parent account is created on the setup page of the app.")
