"""Early pytest plugin (loaded via `-p`): in-process tests use the dev key.

It must be a plugin, not a conftest, because pytest-django imports the settings
before any conftest.py is loaded. Settings tests spawn clean subprocesses.
"""

import os

os.environ.setdefault("MFB_DEBUG", "1")
