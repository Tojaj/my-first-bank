"""Signed one-time tokens carried by write forms (TIM-018).

Never log a token: until it expires, it is accepted as a genuine request.
"""

import uuid

from django.core.signing import BadSignature, Signer, TimestampSigner, b62_decode, b62_encode

from domain.clock import Clock
from domain.errors import InvalidRequestToken
from domain.requests import FormKind
from persistence.app_state import ensure_app_state

_MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000


class _RequestTokenSigner(TimestampSigner):
    """`TimestampSigner` on the injected clock, in milliseconds.

    Django reads system time and works in seconds, so its `max_age` must not be used here.
    """

    def __init__(self, kind: FormKind, clock: Clock) -> None:
        super().__init__(
            key=ensure_app_state().token_key,
            salt=f"mfb.request-token.{kind}",
            # Otherwise Django would also accept keys from settings.SECRET_KEY_FALLBACKS.
            fallback_keys=(),
        )
        self._clock = clock

    def timestamp(self) -> str:
        return b62_encode(self._clock.now_utc_ms())

    def unsign_with_age_ms(self, token: str) -> tuple[str, int]:
        """Return the signed value and its age, negative if the clock was set back."""
        # `TimestampSigner.unsign` would drop the timestamp.
        value, issued_at = Signer.unsign(self, token).rsplit(self.sep, 1)
        return value, self._clock.now_utc_ms() - b62_decode(issued_at)


def issue_token(kind: FormKind, clock: Clock) -> str:
    """Return a new token for one rendering of a form of this kind."""
    return _RequestTokenSigner(kind, clock).sign(str(uuid.uuid4()))


def verify_token(kind: FormKind, token: str, clock: Clock) -> str:
    """Return the token's UUID, or raise `InvalidRequestToken`.

    A token from the future is valid: clock errors never block a write (TIM-010).
    """
    signer = _RequestTokenSigner(kind, clock)
    try:
        request_id, age_ms = signer.unsign_with_age_ms(token)
    except (BadSignature, UnicodeEncodeError):  # the latter for text with lone surrogates
        request_id, age_ms = None, 0
    # Raised outside `except`, so that a traceback does not show Django's error with the signature.
    if request_id is None or age_ms > _MAX_AGE_MS:
        raise InvalidRequestToken
    return request_id
