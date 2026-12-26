import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mfb.settings")

application = get_wsgi_application()

# After get_wsgi_application(), because models need a configured Django.
from django.conf import settings  # noqa: E402

from mfb.services import gateway  # noqa: E402
from mfb.tick import Tick  # noqa: E402
from mfb.version import log_start  # noqa: E402
from mfb.work_files import clear_work_dir  # noqa: E402
from persistence.startup import run_startup_check  # noqa: E402

# Both gunicorn and runserver load this module once per process, before the first request.
# First, so that the log names the build even if what follows fails.
log_start()
clear_work_dir()
run_startup_check(gateway.settle_at_start)
if settings.TICK_ENABLED:
    Tick(gateway, repeat_check=gateway.repeat_unfinished_check).start()
