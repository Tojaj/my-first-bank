"""Files that exist only while the server works with them, such as an unfinished export."""

import logging
import shutil

from django.conf import settings

logger = logging.getLogger(__name__)


def clear_work_dir() -> None:
    """Delete what a previous run of the server left behind (SPR-022 point 2).

    Only for the start of the server: a management command runs beside a working one. An error
    is logged, not raised, because the bank works without this directory.
    """
    try:
        # Private, because the files hold the whole bank.
        settings.WORK_DIR.mkdir(mode=0o700, exist_ok=True)
        for path in settings.WORK_DIR.iterdir():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    except OSError:
        logger.exception("Could not clear the directory for working files")
