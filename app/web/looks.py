"""The color of an envelope, a CSS class from `env-1` to `env-6` (docs/design/README.md).

It follows from the place in the list of the child, so nothing is stored. It means nothing by
itself, because the name is always beside it.
"""

from collections.abc import Sequence

from mfb import services
from persistence.overview import EnvelopeOverview, EnvelopeRow

COLORS = 6
ARCHIVED = "archived"


def look_at(position: int) -> str:
    """The class of the envelope at this place, counted from 0."""
    return f"env-{position % COLORS + 1}"


def looks_of(envelopes: Sequence[EnvelopeRow]) -> dict[str, str]:
    """The class of each envelope by its ID, for the list as `ChildOverview` has it."""
    return {row.id: look_at(position) for position, row in enumerate(envelopes)}


def look_of(found: EnvelopeOverview) -> str:
    """The class for the page of one envelope."""
    if found.envelope.archived or found.child_archived:
        return ARCHIVED
    looks = looks_of(services.overview.child(found.child_id).envelopes)
    # Not in the list if it was archived a moment ago.
    return looks.get(found.envelope.id, ARCHIVED)
