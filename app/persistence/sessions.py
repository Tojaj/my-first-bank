"""Django's database sessions, but without usable session keys in the database (`SESSION_ENGINE`).

Whoever copies the database must not be able to sign in with it (spec section 6 point 2).
"""

import hashlib
from typing import Any

from django.contrib.sessions.backends import db
from django.contrib.sessions.base_session import AbstractBaseSession
from django.contrib.sessions.models import Session
from django.utils import timezone


def _stored_key(session_key: str) -> str:
    """40 characters, the size of the column. The key is random and long, so no salt is needed."""
    return hashlib.blake2b(session_key.encode(), digest_size=20).hexdigest()


class SessionStore(db.SessionStore):
    """Only the cookie carries the session key; the table has its hash.

    Covers the synchronous methods, the only ones that a WSGI server calls.
    """

    def _get_session_from_db(self) -> AbstractBaseSession | None:
        session = None
        if self.session_key is not None:
            session = Session.objects.filter(
                session_key=_stored_key(self.session_key), expire_date__gt=timezone.now()
            ).first()
        if session is None:
            self._session_key = None
        return session

    def exists(self, session_key: str) -> bool:
        return super().exists(_stored_key(session_key))

    def create_model_instance(self, data: dict[str, Any]) -> AbstractBaseSession:
        session = super().create_model_instance(data)
        session.session_key = _stored_key(session.session_key)
        return session

    def delete(self, session_key: str | None = None) -> None:
        session_key = session_key or self.session_key
        if session_key is not None:
            super().delete(_stored_key(session_key))
