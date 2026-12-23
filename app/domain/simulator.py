"""Savings estimates for one envelope with a constant weekly deposit and rate (TIM-025).

Nothing here writes to the ledger. Matching and later rule changes are not modeled.
"""

from dataclasses import dataclass

from domain.errors import WeeksOutOfRange
from domain.interest import RatePeriod, require_rate_units, weekly_interest
from domain.money import MAX_MONEY_HALERS, require_non_negative_amount

MAX_SIMULATED_WEEKS = 5_200


@dataclass(frozen=True, slots=True)
class Reached:
    """The goal is covered after `weeks` whole weeks; 0 means it already is."""

    weeks: int
    balance_halers: int


@dataclass(frozen=True, slots=True)
class Unreachable:
    """The balance can never change with these inputs, and it is below the goal."""


@dataclass(frozen=True, slots=True)
class NotWithinHorizon:
    """The goal is not covered after the last simulated week; it may still be later."""

    balance_halers: int


@dataclass(frozen=True, slots=True)
class LimitReached:
    """Week `week` would exceed the balance limit; the balance is that of the week before."""

    week: int
    last_balance_halers: int


@dataclass(frozen=True, slots=True)
class BalanceAfter:
    """The balance after all requested weeks."""

    balance_halers: int


def weeks_to_goal(
    balance_halers: int,
    weekly_deposit_halers: int,
    units: int,
    period: RatePeriod,
    goal_halers: int,
) -> Reached | Unreachable | NotWithinHorizon | LimitReached:
    """How many weeks it takes to save the goal."""
    _require_inputs(balance_halers, weekly_deposit_halers, units, period)
    require_non_negative_amount(goal_halers)
    if balance_halers >= goal_halers:
        return Reached(0, balance_halers)
    if weekly_deposit_halers == 0 and (balance_halers == 0 or units == 0):
        return Unreachable()
    carry = 0
    for week in range(1, MAX_SIMULATED_WEEKS + 1):
        after = _one_week(balance_halers, weekly_deposit_halers, units, period, carry)
        if after is None:
            return LimitReached(week, balance_halers)
        balance_halers, carry = after
        if balance_halers >= goal_halers:
            return Reached(week, balance_halers)
    return NotWithinHorizon(balance_halers)


def balance_after(
    balance_halers: int,
    weekly_deposit_halers: int,
    units: int,
    period: RatePeriod,
    weeks: int,
) -> BalanceAfter | LimitReached:
    """How much there will be after the given number of weeks."""
    _require_inputs(balance_halers, weekly_deposit_halers, units, period)
    if not 0 <= weeks <= MAX_SIMULATED_WEEKS:
        raise WeeksOutOfRange(weeks=weeks, maximum=MAX_SIMULATED_WEEKS)
    carry = 0
    for week in range(1, weeks + 1):
        after = _one_week(balance_halers, weekly_deposit_halers, units, period, carry)
        if after is None:
            return LimitReached(week, balance_halers)
        balance_halers, carry = after
    return BalanceAfter(balance_halers)


def _require_inputs(
    balance_halers: int, weekly_deposit_halers: int, units: int, period: RatePeriod
) -> None:
    require_non_negative_amount(balance_halers)
    require_non_negative_amount(weekly_deposit_halers)
    require_rate_units(units, period)


def _one_week(
    balance_halers: int, weekly_deposit_halers: int, units: int, period: RatePeriod, carry: int
) -> tuple[int, int] | None:
    """The balance and the remainder after one week, or None if it would exceed the limit.

    Settlement caps interest at the limit instead (TIM-023); an estimate must not.
    """
    base = balance_halers + weekly_deposit_halers
    if base > MAX_MONEY_HALERS:
        return None
    interest = weekly_interest(base, units, period, carry)
    balance = base + interest.interest_halers
    if balance > MAX_MONEY_HALERS:
        return None
    return balance, interest.carry_after
