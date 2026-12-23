"""Files that a browser sends.

The CSRF check reads the whole form before any view runs, also for a browser that is not signed
in. The limits therefore hold for every address and not only for the page of the import.
"""

from collections.abc import Callable
from contextlib import suppress
from enum import StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.core.files.uploadhandler import FileUploadHandler, StopUpload
from django.http import HttpRequest, HttpResponse

from persistence.backup_zip import MAX_ZIP_BYTES


class UploadProblem(StrEnum):
    """Why the request has no file, although the browser sent one."""

    TOO_LARGE = "tooLarge"
    # Most often a full disk.
    NOT_STORED = "notStored"


class StoredUpload(UploadedFile):
    """A file in WORK_DIR under a name made here. Closing deletes it, unless it was moved."""

    def __init__(self) -> None:
        # Normally there since the start of the server, unless that failed.
        settings.WORK_DIR.mkdir(mode=0o700, exist_ok=True)
        # Private (0600), because it may hold a whole bank.
        file = NamedTemporaryFile(dir=settings.WORK_DIR, prefix="upload-")  # noqa: SIM115 - closed by `close`
        super().__init__(file, name="upload")
        self.path = Path(file.name)

    def close(self) -> None:
        # If it was moved, the deletion fails, but only after the file itself was closed.
        with suppress(FileNotFoundError):
            super().close()


class UploadHandler(FileUploadHandler):
    """Stores the files of one request, all together at most as large as a backup may be."""

    file: StoredUpload

    def __init__(self, request: HttpRequest | None = None) -> None:
        super().__init__(request)
        self.problem: UploadProblem | None = None
        self._received = 0

    def new_file(self, *args: Any, **kwargs: Any) -> None:
        # The name from the browser is not used at all (SPR-025 point 6).
        super().new_file(*args, **kwargs)
        try:
            self.file = StoredUpload()
        except OSError:
            self._stop(UploadProblem.NOT_STORED)

    def receive_data_chunk(self, raw_data: bytes, start: int) -> None:
        self._received += len(raw_data)
        if self._received > MAX_ZIP_BYTES:
            self._stop(UploadProblem.TOO_LARGE)
        try:
            self.file.write(raw_data)
        except OSError:
            self._stop(UploadProblem.NOT_STORED)

    def file_complete(self, file_size: int) -> StoredUpload:
        self.file.seek(0)
        self.file.size = file_size
        return self.file

    def close(self) -> None:
        if hasattr(self, "file"):
            self.file.close()

    def _stop(self, problem: UploadProblem) -> None:
        self.problem = problem
        # The rest is read and thrown away: a browser that is still sending shows no answer.
        raise StopUpload(connection_reset=False)


def upload_problem(request: HttpRequest) -> UploadProblem | None:
    """Read the form and say what was wrong. Fields after a refused file are then missing."""
    request.POST  # noqa: B018 - reads the form, unless the CSRF check already did
    handlers = (each for each in request.upload_handlers if isinstance(each, UploadHandler))
    return next((each.problem for each in handlers if each.problem), None)


def delete_uploads(
    get_response: Callable[[HttpRequest], HttpResponse],
) -> Callable[[HttpRequest], HttpResponse]:
    """Delete what no view moved away.

    Django does this for complete files only. One whose browser went away in the middle would
    stay until the garbage collector finds it.
    """

    def middleware(request: HttpRequest) -> HttpResponse:
        try:
            return get_response(request)
        finally:
            for handler in request.upload_handlers:
                if isinstance(handler, UploadHandler):
                    handler.close()

    return middleware
