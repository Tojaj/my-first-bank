"""Due interest cycles before a write (TIM-002)."""

from domain.errors import SettlementPending
from persistence.models import BankConfiguration


class BlockingSettler:
    """Implements `domain.gateway.DueCycleSettler` until the interest engine exists (M2).

    It cannot settle, so it refuses the write instead of letting it overtake due interest.
    """

    def settle_due(self, now_utc_ms: int) -> None:
        # No row before activation, hence no cycle either.
        configuration = BankConfiguration.objects.first()
        if configuration is not None and configuration.next_cycle_scheduled_for <= now_utc_ms:
            raise SettlementPending(scheduled_for_utc_ms=configuration.next_cycle_scheduled_for)
