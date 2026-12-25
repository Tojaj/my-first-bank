"""Texts for the values of the ledger: the only place that names them.

Pages show these texts and never the stored values such as `belowMinimum`.
"""

from django import template
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from domain.ledger import CorrectionCategory, ItemType, MatchingReason
from domain.matching import MatchingRule, TerminationReason
from domain.schedule import end_of_day
from persistence.overview import ActiveRule, HistoryItem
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

_ITEM_ICONS = {
    ItemType.CHILD_DEPOSIT: "deposit",
    ItemType.PARENT_BONUS: "bonus",
    ItemType.MATCHING: "bonus",
    ItemType.INTEREST: "interest",
    ItemType.WITHDRAWAL: "withdraw",
    ItemType.TRANSFER: "transfer",
    ItemType.CORRECTION: "correction",
}
_ITEM_LOOKS = {
    ItemType.CHILD_DEPOSIT: "own",
    ItemType.PARENT_BONUS: "bonus",
    ItemType.MATCHING: "bonus",
    ItemType.INTEREST: "interest",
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


TERMINATION_REASONS = {
    TerminationReason.DISABLED_BY_PARENT: _("The parent ended the rule."),
    TerminationReason.ARCHIVED_ENVELOPE: _("The rule ended when the envelope was archived."),
    TerminationReason.ARCHIVED_PROFILE: _("The rule ended when the child was archived."),
    TerminationReason.EXPIRED: _("The last day of the rule has passed."),
    TerminationReason.EXHAUSTED: _("The parent has added everything up to the limit."),
}


@register.filter
def item_type(value: ItemType) -> str:
    return str(ITEM_TYPES[value])


@register.filter
def item_icon(value: ItemType) -> str:
    """The icon beside the name of the type, for the tag `icon`."""
    return _ITEM_ICONS[value]


@register.filter
def item_look(value: ItemType) -> str:
    """The color of a source of money; the other types have none."""
    return _ITEM_LOOKS.get(value, "")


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
def termination_reason(value: TerminationReason) -> str:
    """Why a matching rule ended."""
    return str(TERMINATION_REASONS[value])


@register.filter
def ends_otherwise(rule: ActiveRule | MatchingRule, zone_id: str) -> bool:
    """Whether the rule ends at another moment than its last day in the zone of the bank.

    Its end was fixed in the zone that the bank had then (OPR-013 point 4).
    """
    last_day = rule.terms.expires_date
    return last_day is not None and rule.expires_at_utc_ms != end_of_day(last_day, zone_id)


@register.filter
def is_late(item: HistoryItem) -> bool:
    """Whether interest was added noticeably later than planned, so that both times matter."""
    return (
        item.interest is not None
        and item.posted_at_utc_ms - item.interest.scheduled_for_utc_ms > _LATE_MS
    )
