"""The objects that the whole server process shares. Import it only after Django is set up.

Requests, the tick and jobs use them at the same time from several threads, so an object with
state of its own needs a lock.
"""

from domain.bank import BankService
from domain.clock import SystemClock
from domain.configuration import ConfigurationService
from domain.matching_rules import MatchingService
from domain.operations import LedgerService
from mfb.deletion import BankDeletion
from mfb.exports import BankExports
from mfb.imports import BankImports
from mfb.jobs import BackgroundJobs
from persistence.accounts import ParentAccounts
from persistence.gateway import DomainWriteGateway
from persistence.overview import BankOverview
from persistence.settlement import InterestSettler

clock = SystemClock()
gateway = DomainWriteGateway(clock, InterestSettler())
bank = BankService(gateway)
configuration = ConfigurationService(gateway)
ledger = LedgerService(gateway)
matching = MatchingService(gateway)
overview = BankOverview(clock)
accounts = ParentAccounts(clock)
jobs = BackgroundJobs()
exports = BankExports(clock, gateway, jobs)
imports = BankImports(clock, gateway, jobs)
deletion = BankDeletion(clock, gateway, jobs, exports, imports)
