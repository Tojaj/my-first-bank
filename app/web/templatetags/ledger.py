"""Texts for the values of the ledger: the only place that names them.

Pages show these texts and never the stored values such as `belowMinimum`.
"""

from django import template
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from domain.ledger import CorrectionCategory, ItemType, MatchingReason
from persistence.overview import HistoryItem
from web.templatetags.bank import money

register = template.Library()

_LATE_MS = 60 * 60 * 1000

ITEM_TYPES = {
    ItemType.CHILD_DEPOSIT: _("Own deposit"),
    ItemType.PARENT_BONUS: _("Bonus from the parent"),
    ItemType.MATCHING: _("Matching bonus"),
    ItemType.INTEREST: _("Interest"),
    ItemType.WITHDRAWAL: _("Withdrawal"),
    ItemType.TRANSFER: _("Transfer between envelopes"),
    ItemType.CORRECTION: _("Correction"),
}

# The total that a correction changes, with the names that the totals have on the pages.
CORRECTION_CATEGORIES = {
    CorrectionCategory.OWN_DEPOSITS: _("Own deposits"),
    CorrectionCategory.BONUSES: _("Bonuses"),
    CorrectionCategory.INTERESTS: _("Interest earned"),
    CorrectionCategory.WITHDRAWALS: _("Withdrawals"),
    CorrectionCategory.NONE: pgettext_lazy("correction category", "None"),
}

# `%(bonus)s` is the amount that the parent added.
MATCHING_REASONS = {
    MatchingReason.INACTIVE: _("The parent added nothing: matching had been ended before."),
    MatchingReason.EXPIRED: _("The parent added nothing: the last day of matching had passed."),
    MatchingReason.BELOW_MINIMUM: _(
        "The parent added nothing: the deposit was smaller than the smallest one for matching."
    ),
    MatchingReason.EXHAUSTED: _("The parent added nothing: there was nothing left to add."),
    MatchingReason.ZERO_NO_ITEM: _(
        "The parent added nothing: the bonus would have been less than the smallest amount."
    ),
    MatchingReason.CAPPED: _("The parent added %(bonus)s, which was all that was left to add."),
    MatchingReason.APPLIED: _("The parent added %(bonus)s."),
}

# The same before the deposit is saved. `%(minimum)s` is the smallest deposit of the rule.
PLANNED_MATCHING_REASONS = {
    MatchingReason.INACTIVE: _("The parent adds nothing: matching has ended."),
    MatchingReason.EXPIRED: _("The parent adds nothing: the last day of matching has passed."),
    MatchingReason.BELOW_MINIMUM: _(
        "The parent adds nothing: the smallest deposit for matching is %(minimum)s."
    ),
    MatchingReason.EXHAUSTED: _("The parent adds nothing: there is nothing left to add."),
    MatchingReason.ZERO_NO_ITEM: _(
        "The parent adds nothing: the bonus would be less than the smallest amount."
    ),
    MatchingReason.CAPPED: _(
        "The parent adds %(bonus)s. That is all that is left to add, so it is then used up."
    ),
    MatchingReason.APPLIED: _("The parent adds %(bonus)s."),
}


@register.filter
def item_type(value: ItemType) -> str:
    return str(ITEM_TYPES[value])


@register.filter
def correction_category(value: CorrectionCategory) -> str:
    return str(CORRECTION_CATEGORIES[value])


@register.filter
def matching_reason(value: MatchingReason, bonus_halers: int) -> str:
    """What the parent added to a deposit, or why nothing."""
    return str(MATCHING_REASONS[value]) % {"bonus": money(bonus_halers)}


def planned_matching_reason(value: MatchingReason, bonus_halers: int, minimum_halers: int) -> str:
    """What the parent will add to a deposit that is not saved yet, or why nothing."""
    values = {"bonus": money(bonus_halers), "minimum": money(minimum_halers)}
    return str(PLANNED_MATCHING_REASONS[value]) % values


@register.filter
def is_late(item: HistoryItem) -> bool:
    """Whether interest was added noticeably later than planned, so that both times matter."""
    return (
        item.interest is not None
        and item.posted_at_utc_ms - item.interest.scheduled_for_utc_ms > _LATE_MS
    )
