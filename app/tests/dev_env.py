"""Early pytest plugin (loaded via `-p`): in-process tests use a test-only secret key.

It must be a plugin, not a conftest, because pytest-django imports the settings
before any conftest.py is loaded. Settings tests spawn clean subprocesses.
"""

import os

os.environ.setdefault("MFB_SECRET_KEY", "test-only-secret-key-not-for-deployment")
