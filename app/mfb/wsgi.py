import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "mfb.settings")

application = get_wsgi_application()

# After get_wsgi_application(), because models need a configured Django.
from persistence.startup import run_startup_check  # noqa: E402

# Both gunicorn and runserver load this module once per process, before the first request.
run_startup_check()
