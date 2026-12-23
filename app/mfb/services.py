"""The objects that the whole server process shares. Import it only after Django is set up."""

from domain.clock import SystemClock
from persistence.accounts import ParentAccounts
from persistence.gateway import DomainWriteGateway
from persistence.settlement import InterestSettler

clock = SystemClock()
gateway = DomainWriteGateway(clock, InterestSettler())
accounts = ParentAccounts(clock)
