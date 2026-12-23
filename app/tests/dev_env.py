"""Early pytest plugin (loaded via `-p`): a test-only secret key, and no background tick.

It must be a plugin, not a conftest, because pytest-django imports the settings
before any conftest.py is loaded. Settings tests spawn clean subprocesses.
"""

import os

os.environ.setdefault("MFB_SECRET_KEY", "test-only-secret-key-not-for-deployment")
# Loading mfb.wsgi in a test must not start a thread that writes to the test database.
os.environ["MFB_TICK"] = "0"
