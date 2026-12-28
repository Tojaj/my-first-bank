"""Errors raised by domain rules. They carry data only; the UI turns them into text."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Only for the annotations: these modules import this one.
    from domain.backup import BackupLimit
    from domain.backup_check import BackupCheck
    from domain.matching import TerminationReason


class DomainError(Exception):
    """An input or operation refused by a domain rule."""


class InvalidNumberError(DomainError):
    """The text is not a number with at most two decimal places."""


class NumberTooLongError(DomainError):
    """The number has more digits than any accepted value could need."""

    def __init__(self, *, digits: int, maximum: int) -> None:
        super().__init__(digits, maximum)
        self.digits = digits
        self.maximum = maximum


class AmountOutOfRangeError(DomainError):
    """The amount in halers is outside the inclusive range."""

    def __init__(self, *, amount: int, minimum: int, maximum: int) -> None:
        super().__init__(amount, minimum, maximum)
        self.amount = amount
        self.minimum = minimum
        self.maximum = maximum


class RateOutOfRange(DomainError):
    """The rate is outside 0 to the maximum of its period, in rate units (TIM-022)."""

    def __init__(self, *, units: int, maximum: int) -> None:
        super().__init__(units, maximum)
        self.units = units
        self.maximum = maximum


class WeeksOutOfRange(DomainError):
    """The number of simulated weeks is outside 0 to the horizon (TIM-025)."""

    def __init__(self, *, weeks: int, maximum: int) -> None:
        super().__init__(weeks, maximum)
        self.weeks = weeks
        self.maximum = maximum


class CoefficientOutOfRange(DomainError):
    """The matching coefficient is outside 0.01 to 10.00, in hundredths (OPR-012)."""

    def __init__(self, *, hundredths: int, minimum: int, maximum: int) -> None:
        super().__init__(hundredths, minimum, maximum)
        self.hundredths = hundredths
        self.minimum = minimum
        self.maximum = maximum


class ZeroAmountError(DomainError):
    """The amount may have either sign but not be zero."""


class ControlCharacterError(DomainError):
    """The text contains a control character U+0000-U+001F at `position` (from 0)."""

    def __init__(self, *, position: int) -> None:
        super().__init__(position)
        self.position = position


class TextLengthError(DomainError):
    """The trimmed text has a length outside the inclusive range."""

    def __init__(self, *, length: int, minimum: int, maximum: int) -> None:
        super().__init__(length, minimum, maximum)
        self.length = length
        self.minimum = minimum
        self.maximum = maximum


class PasswordTooShort(DomainError):
    """The new password has fewer code points than the minimum (section 5 point 5)."""

    def __init__(self, *, length: int, minimum: int) -> None:
        super().__init__(length, minimum)
        self.length = length
        self.minimum = minimum


class PasswordMismatch(DomainError):
    """The two entries of the new password differ (section 5 point 5)."""


class CommonPassword(DomainError):
    """The new password is on the list of common passwords (section 5 point 5)."""


class SignInNameTaken(DomainError):
    """Another account has this sign-in name, compared without case (section 6 point 1)."""


class AccountsExist(DomainError):
    """The first account can be created only while there is none (section 6 point 10)."""


class WrongCredentials(DomainError):
    """The sign-in name or the password is wrong; which one is deliberately not said."""


class SignInLocked(DomainError):
    """Too many failed attempts; no password is checked before this instant (section 6 point 6)."""

    def __init__(self, *, until_utc_ms: int) -> None:
        super().__init__(until_utc_ms)
        self.until_utc_ms = until_utc_ms


class UnknownAccount(DomainError):
    """No account has this sign-in name. Only for the operator: it carries the existing names."""

    def __init__(self, *, sign_in_names: tuple[str, ...]) -> None:
        super().__init__(sign_in_names)
        self.sign_in_names = sign_in_names


class OnlyAccount(DomainError):
    """The only account cannot be removed: the setup page would open again (section 6 point 8)."""


class UnknownId(DomainError):
    """No envelope, profile or ledger item has this ID."""

    def __init__(self, *, unknown_id: str) -> None:
        super().__init__(unknown_id)
        self.unknown_id = unknown_id


class EmptyOperation(DomainError):
    """The operation has no items (DAT-010)."""


class InvalidTransfer(DomainError):
    """Not two opposite sides in two envelopes of one child (DAT-010)."""


class EnvelopeArchived(DomainError):
    """The envelope is archived, so it is read-only (OPR-024)."""

    def __init__(self, *, envelope_id: str) -> None:
        super().__init__(envelope_id)
        self.envelope_id = envelope_id


class ProfileArchived(DomainError):
    """The profile is archived, so it and its envelopes are read-only (OPR-027)."""

    def __init__(self, *, profile_id: str) -> None:
        super().__init__(profile_id)
        self.profile_id = profile_id


class NotArchived(DomainError):
    """The envelope or profile to restore is not archived (OPR-024, OPR-026)."""

    def __init__(self, *, active_id: str) -> None:
        super().__init__(active_id)
        self.active_id = active_id


class DefaultEnvelopeProtected(DomainError):
    """The default envelope cannot be archived on its own (OPR-022)."""

    def __init__(self, *, envelope_id: str) -> None:
        super().__init__(envelope_id)
        self.envelope_id = envelope_id


class BalanceNotZero(DomainError):
    """Only what holds no money can be archived (OPR-024, OPR-026).

    `balances_halers` has every envelope that must be emptied first, by its ID.
    """

    def __init__(self, *, balances_halers: dict[str, int]) -> None:
        super().__init__(balances_halers)
        self.balances_halers = balances_halers


class InsufficientFunds(DomainError):
    """The operation would make an envelope balance negative (DAT-006)."""

    def __init__(self, *, available_halers: int, requested_halers: int) -> None:
        super().__init__(available_halers, requested_halers)
        self.available_halers = available_halers
        self.requested_halers = requested_halers


class MoneyLimitExceeded(DomainError):
    """The operation would raise the envelope balance above the maximum (DAT-015)."""

    def __init__(self, *, envelope_id: str) -> None:
        super().__init__(envelope_id)
        self.envelope_id = envelope_id


class AllocationExceedsTotal(DomainError):
    """The parts of a deposit add up to `excess_halers` more than its total (OPR-002)."""

    def __init__(self, *, excess_halers: int) -> None:
        super().__init__(excess_halers)
        self.excess_halers = excess_halers


class EnvelopeOfAnotherProfile(DomainError):
    """The envelope belongs to another child than the operation (DAT-010)."""

    def __init__(self, *, envelope_id: str) -> None:
        super().__init__(envelope_id)
        self.envelope_id = envelope_id


class ReferenceToAnotherEnvelope(DomainError):
    """The correction refers to an item of another envelope (DAT-007)."""

    def __init__(self, *, item_id: str) -> None:
        super().__init__(item_id)
        self.item_id = item_id


class MatchingAlreadyActive(DomainError):
    """The envelope has an active matching rule, which must be ended first (OPR-021)."""

    def __init__(self, *, matching_id: str) -> None:
        super().__init__(matching_id)
        self.matching_id = matching_id


class MatchingEnded(DomainError):
    """The matching rule has ended for good, or its end has passed (OPR-019)."""

    def __init__(self, *, matching_id: str, reason: "TerminationReason") -> None:
        super().__init__(matching_id, reason)
        self.matching_id = matching_id
        self.reason = reason


class EndNotInFuture(DomainError):
    """The new end of a matching rule is not later than now (OPR-020)."""

    def __init__(self, *, expires_at_utc_ms: int) -> None:
        super().__init__(expires_at_utc_ms)
        self.expires_at_utc_ms = expires_at_utc_ms


class BudgetBelowDrawdown(DomainError):
    """The new budget is lower than what the matching rule has already paid (OPR-018)."""

    def __init__(self, *, drawn_halers: int) -> None:
        super().__init__(drawn_halers)
        self.drawn_halers = drawn_halers


class InvalidRequestToken(DomainError):
    """The request token does not verify; the reason is deliberately not given (TIM-018)."""


class BankNotReady(DomainError):
    """The startup check has not passed, so the bank is read-only (DAT-014, DAT-017)."""


class LedgerInconsistent(DomainError):
    """Stored bank data contradict each other, so nothing may be built on them (DAT-014).

    Names what is wrong: a matching rule that paid out more than its budget (OPR-016), or a next
    cycle that is not after the latest completed one (TIM-010).
    """

    def __init__(self, *, matching_id: str | None = None, cycle_id: str | None = None) -> None:
        super().__init__(matching_id, cycle_id)
        self.matching_id = matching_id
        self.cycle_id = cycle_id


class BankNotActivated(DomainError):
    """The bank has no saved settings and calendar yet, so it can hold nothing (SPR-029)."""


class BankAlreadyActivated(DomainError):
    """The first settings are saved only once; later changes have their own forms (SPR-030)."""


class SummaryChanged(DomainError):
    """What the parent confirmed no longer holds; `current` is what would be shown now.

    The type of `current` is that of the confirmed value; if that was the instant of a cycle,
    `current` is the whole `NextCycle`, for the terms and drawdown of a matching rule the whole
    `MatchingRule`, and for the global rate behind an envelope's rate the whole
    `BankConfiguration` (OPR-029, DAT-011).
    """

    def __init__(self, *, current: object) -> None:
        super().__init__(current)
        self.current = current


class DeletionNotConfirmed(DomainError):
    """Neither a saved backup nor the consent to lose the data without one (SPR-032 point 2)."""


class BackupOutdated(DomainError):
    """The bank changed after the saved backup, perhaps by interest (SPR-032 point 2)."""


class BankFilesNotDeleted(DomainError):
    """A snapshot or working file could not be deleted, so the bank stays (SPR-032 point 3)."""


class UnknownZone(DomainError):
    """Not an IANA zone `Area/Location` of the system database (TIM-001)."""

    def __init__(self, *, zone_id: str) -> None:
        super().__init__(zone_id)
        self.zone_id = zone_id


class InvalidLocalTime(DomainError):
    """The text is not a time `HH:mm` from 00:00 to 23:59."""


class InvalidDate(DomainError):
    """The text is not an existing date `YYYY-MM-DD` from 2000-01-01 to 2100-12-31."""


class BackupRefused(DomainError):
    """The file is not a backup that can be restored; the current bank is not affected.

    No error below this one carries names, notes or amounts from the file.
    """


class NotABackup(BackupRefused):
    """The file is not a ZIP of the supported form (SPR-025).

    `problem` is a fixed phrase for the log and the tests, not for the parent.
    """

    def __init__(self, *, problem: str) -> None:
        super().__init__(problem)
        self.problem = problem


class BackupDamaged(BackupRefused):
    """The contents do not agree with their size, CRC or checksum (SPR-007, SPR-025).

    `problem` is a fixed phrase, as in `NotABackup`.
    """

    def __init__(self, *, problem: str) -> None:
        super().__init__(problem)
        self.problem = problem


class UnsupportedBackupVersion(BackupRefused):
    """The backup has a format version that this application cannot read (SPR-008 point 6)."""

    def __init__(self, *, version: int) -> None:
        super().__init__(version)
        self.version = version


class BackupTooLarge(BackupRefused):
    """The backup exceeds a technical limit, whose maximum is still allowed (SPR-026)."""

    def __init__(self, *, limit: "BackupLimit", maximum: int) -> None:
        super().__init__(limit, maximum)
        self.limit = limit
        self.maximum = maximum


class InvalidBackupData(BackupRefused):
    """The JSON is not exactly in the format (SPR-024).

    `path` is the place, such as `operations[3].items[0].note`. It is empty for the root and for
    a problem of the file as a whole, and an unknown field is not named, only its object.
    `problem` is a fixed phrase for the log and the tests, not for the parent.
    """

    def __init__(self, *, path: str, problem: str) -> None:
        super().__init__(path, problem)
        self.path = path
        self.problem = problem


class InconsistentBackup(BackupRefused):
    """The records of the bank contradict each other (DAT-013 point 7).

    `check` says which rule failed and `ids` which records; it may be empty for the settings.
    """

    def __init__(self, *, check: "BackupCheck", ids: tuple[str, ...]) -> None:
        super().__init__(check, ids)
        self.check = check
        self.ids = ids
