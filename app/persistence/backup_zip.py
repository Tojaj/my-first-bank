"""The ZIP of a backup: `data.json` and a manifest with its checksum (SPR-007, SPR-008).

The archive is read by a parser of our own. `zipfile` believes the central directory and skips
what does not fit it, but here every byte must belong to one of the two files or to the
structure around them, and no two parts may disagree (SPR-025). Nothing is extracted to a file,
so a name in the archive can never become a path.
"""

import hashlib
import io
import os
import re
import stat
import struct
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from domain.backup import BackupLimit
from domain.backup_json import MAX_DATA_BYTES, read_object
from domain.errors import (
    BackupDamaged,
    BackupTooLarge,
    InvalidBackupData,
    NotABackup,
    UnsupportedBackupVersion,
)

# Limits of SPR-026; the maximum itself is allowed.
MAX_ZIP_BYTES = 80 * 1024 * 1024
_MAX_MANIFEST_BYTES = 64 * 1024

_FORMAT = "mfb-backup"
_FORMAT_VERSION = 1
_SHA256 = re.compile(r"[0-9a-f]{64}")

_DATA_NAME = "data.json"
_MANIFEST_NAME = "manifest.json"

_LOCAL = struct.Struct("<4s5H3I2H")
_CENTRAL = struct.Struct("<4s6H3I5H2I")
_END = struct.Struct("<4s4H2IH")
_DESCRIPTOR = struct.Struct("<3I")
_EXTRA = struct.Struct("<2H")
_LOCAL_SIGNATURE = b"PK\x03\x04"
_CENTRAL_SIGNATURE = b"PK\x01\x02"
_END_SIGNATURE = b"PK\x05\x06"
_DESCRIPTOR_SIGNATURE = b"PK\x07\x08"

_STORED = 0
_DEFLATE = 8
_HAS_DESCRIPTOR = 0x8
# Besides the descriptor: two bits for the level of DEFLATE, and UTF-8 names.
_ALLOWED_FLAGS = 0x2 | 0x4 | _HAS_DESCRIPTOR | 0x800
# Volume label, directory, device and reparse point (a link) of Windows.
_SPECIAL_ATTRIBUTES = 0x8 | 0x10 | 0x40 | 0x400
_ZIP64_EXTRA = 0x0001
_UNICODE_PATH_EXTRA = 0x7075
# These values mean that the real one is in a ZIP64 structure.
_ZIP64_COUNT = 0xFFFF
_ZIP64_SIZE = 0xFFFFFFFF

_INPUT_STEP = 64 * 1024
_OUTPUT_STEP = 1024 * 1024


def pack(path: Path, data: bytes) -> None:
    """Write a new backup with these bytes as `data.json`; equal bytes give equal files.

    An existing file is never overwritten. After an error there is no file. Raises
    `BackupTooLarge` for a backup that could not be read back.
    """
    if len(data) > MAX_DATA_BYTES:
        _too_large(MAX_DATA_BYTES)
    manifest = (
        f'{{"format":"{_FORMAT}","formatVersion":{_FORMAT_VERSION},'
        f'"dataSha256":"{hashlib.sha256(data).hexdigest()}"}}'
    )
    # Private, because the file holds the whole bank.
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w+b") as file:
            with zipfile.ZipFile(file, "w") as archive:
                archive.writestr(_entry_info(_MANIFEST_NAME), manifest)
                archive.writestr(_entry_info(_DATA_NAME), data)
            size = file.seek(0, os.SEEK_END)
        if size > MAX_ZIP_BYTES:
            _too_large(MAX_ZIP_BYTES)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def unpack(path: Path) -> bytes:
    """Return the verified bytes of `data.json`, or raise a `BackupRefused`.

    An `OSError` means that the file could not be read, not that the backup is damaged.
    """
    with path.open("rb") as file:
        if os.fstat(file.fileno()).st_size > MAX_ZIP_BYTES:
            _too_large(MAX_ZIP_BYTES)
        return _read_archive(file.read(MAX_ZIP_BYTES))


def _entry_info(name: str) -> zipfile.ZipInfo:
    # The date stays the fixed one of ZipInfo: 1980-01-01.
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3  # Unix, which the attributes are for
    info.external_attr = (stat.S_IFREG | 0o600) << 16
    return info


def _too_large(maximum: int) -> NoReturn:
    raise BackupTooLarge(limit=BackupLimit.FILE_BYTES, maximum=maximum)


def _refuse(problem: str) -> NoReturn:
    raise NotABackup(problem=problem)


def _read_archive(archive: bytes) -> bytes:
    entries = _read_structure(archive)
    # The manifest first: data of another version need not follow the rules of this one.
    checksum = _read_manifest(entries[_MANIFEST_NAME].unpack(archive, _MAX_MANIFEST_BYTES))
    data = entries[_DATA_NAME].unpack(archive, MAX_DATA_BYTES)
    if hashlib.sha256(data).hexdigest() != checksum:
        raise BackupDamaged(problem="checksum")
    return data


def _read_manifest(content: bytes) -> str:
    """Return the checksum of the data."""
    manifest = read_object(content, _MAX_MANIFEST_BYTES)
    # These two before anything else, because another version may have other fields.
    if manifest.get("format") != _FORMAT:
        _invalid_manifest("manifest.format", "unknown value")
    version = manifest.get("formatVersion")
    # bool is a subclass of int.
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        _invalid_manifest("manifest.formatVersion", "not a positive whole number")
    if version != _FORMAT_VERSION:
        raise UnsupportedBackupVersion(version=version)
    checksum = manifest.get("dataSha256")
    if not isinstance(checksum, str) or _SHA256.fullmatch(checksum) is None:
        _invalid_manifest("manifest.dataSha256", "not a checksum")
    if len(manifest) != 3:
        _invalid_manifest("manifest", "unknown field")
    return checksum


def _invalid_manifest(path: str, problem: str) -> NoReturn:
    raise InvalidBackupData(path=path, problem=problem)


@dataclass(frozen=True, slots=True)
class _Entry:
    """A file as the central directory describes it."""

    name: bytes
    flags: int
    method: int
    time: int
    date: int
    crc: int
    compressed_size: int
    size: int
    offset: int

    @property
    def sizes(self) -> tuple[int, int, int]:
        return self.crc, self.compressed_size, self.size

    def check_local(self, archive: bytes, end: int) -> None:
        """Check the local part, which must reach exactly from the offset to `end`."""
        header_end = self.offset + _LOCAL.size
        if header_end > end:
            _refuse("local header")
        signature, _version, flags, method, time, date, *sizes, name_size, extra_size = (
            _LOCAL.unpack_from(archive, self.offset)
        )
        if signature != _LOCAL_SIGNATURE:
            _refuse("local header")
        name_end = header_end + name_size
        if (flags, method, time, date, archive[header_end:name_end]) != (
            self.flags,
            self.method,
            self.time,
            self.date,
            self.name,
        ):
            _refuse("header mismatch")
        has_descriptor = bool(flags & _HAS_DESCRIPTOR)
        for local, central in zip(sizes, self.sizes, strict=True):
            # Zero: not known yet when the header was written.
            if local != central and not (has_descriptor and local == 0):
                _refuse("header mismatch")
        _check_extra(archive[name_end : name_end + extra_size], extra_size)
        rest = end - (name_end + extra_size + self.compressed_size)
        if has_descriptor:
            self._check_descriptor(archive, end, rest)
        elif rest != 0:
            _refuse("gap")

    def _check_descriptor(self, archive: bytes, end: int, size: int) -> None:
        # Its length says whether it has a signature, so there is only one way to read it.
        expected = _DESCRIPTOR.pack(*self.sizes)
        if size == _DESCRIPTOR.size + len(_DESCRIPTOR_SIGNATURE):
            expected = _DESCRIPTOR_SIGNATURE + expected
        if size != len(expected) or archive[end - size : end] != expected:
            _refuse("descriptor")

    def unpack(self, archive: bytes, maximum: int) -> bytes:
        """Return the contents, checked against size and CRC. The local part must be checked."""
        fixed = _LOCAL.unpack_from(archive, self.offset)
        start = self.offset + _LOCAL.size + fixed[-2] + fixed[-1]
        compressed = memoryview(archive)[start : start + self.compressed_size]
        if self.method == _DEFLATE:
            content = _inflate(compressed, maximum)
        elif len(compressed) > maximum:
            _too_large(maximum)
        else:
            content = bytes(compressed)
        if len(content) != self.size:
            raise BackupDamaged(problem="size")
        if zlib.crc32(content) != self.crc:
            raise BackupDamaged(problem="CRC")
        return content


def _read_structure(archive: bytes) -> dict[str, _Entry]:
    """Check everything around the contents; return the two files by name."""
    end_offset = len(archive) - _END.size
    # Only at the very end: anywhere else there would be a comment or something after it.
    if end_offset < 0:
        _refuse("end record")
    signature, disk, directory_disk, count_here, count, size, offset, comment_size = (
        _END.unpack_from(archive, end_offset)
    )
    if signature != _END_SIGNATURE or comment_size != 0:
        _refuse("end record")
    if _ZIP64_COUNT in (count_here, count) or _ZIP64_SIZE in (size, offset):
        _refuse("ZIP64")
    if disk != 0 or directory_disk != 0:
        _refuse("disks")
    if count_here != 2 or count != 2:
        _refuse("entry count")
    if offset + size != end_offset:
        _refuse("central directory")

    first, position = _read_central(archive, offset, end_offset)
    second, position = _read_central(archive, position, end_offset)
    if position != end_offset:
        _refuse("central directory")
    # As bytes: a name that only looks the same is another name.
    entries = {first.name: first, second.name: second}
    if entries.keys() != {_MANIFEST_NAME.encode(), _DATA_NAME.encode()}:
        _refuse("entry names")

    first, second = sorted(entries.values(), key=lambda entry: entry.offset)
    if first.offset != 0:
        _refuse("gap")
    first.check_local(archive, second.offset)
    second.check_local(archive, offset)
    return {name.decode(): entry for name, entry in entries.items()}


def _read_central(archive: bytes, offset: int, end: int) -> tuple[_Entry, int]:
    """Read one record of the central directory; return it and where the next one starts."""
    name_start = offset + _CENTRAL.size
    if name_start > end:
        _refuse("central directory")
    (
        signature,
        _made_by,
        _version,
        flags,
        method,
        time,
        date,
        crc,
        compressed_size,
        size,
        name_size,
        extra_size,
        comment_size,
        disk,
        _internal_attributes,
        attributes,
        local_offset,
    ) = _CENTRAL.unpack_from(archive, offset)
    name_end = name_start + name_size
    extra_end = name_end + extra_size
    if signature != _CENTRAL_SIGNATURE or extra_end > end:
        _refuse("central directory")
    if comment_size != 0:
        _refuse("comment")
    if disk != 0:
        _refuse("disks")
    if _ZIP64_SIZE in (compressed_size, size, local_offset):
        _refuse("ZIP64")
    if flags & ~_ALLOWED_FLAGS:
        _refuse("flags")
    if method not in (_STORED, _DEFLATE):
        _refuse("compression method")
    if method == _STORED and flags & _HAS_DESCRIPTOR:
        _refuse("descriptor")
    # The upper half is the mode of Unix; 0 comes from writers that do not know it.
    if attributes & _SPECIAL_ATTRIBUTES or stat.S_IFMT(attributes >> 16) not in (0, stat.S_IFREG):
        _refuse("file type")
    _check_extra(archive[name_end:extra_end], extra_size)
    entry = _Entry(
        name=archive[name_start:name_end],
        flags=flags,
        method=method,
        time=time,
        date=date,
        crc=crc,
        compressed_size=compressed_size,
        size=size,
        offset=local_offset,
    )
    return entry, extra_end


def _check_extra(extra: bytes, size: int) -> None:
    """Refuse an extra field that would change the name or sizes; the others do not matter."""
    position = 0
    while position < len(extra):
        if position + _EXTRA.size > len(extra):
            _refuse("extra field")
        kind, length = _EXTRA.unpack_from(extra, position)
        if kind == _ZIP64_EXTRA:
            _refuse("ZIP64")
        if kind == _UNICODE_PATH_EXTRA:
            _refuse("Unicode path")
        position += _EXTRA.size + length
    if position != size:
        _refuse("extra field")


def _inflate(compressed: memoryview, maximum: int) -> bytes:
    """Unpack a DEFLATE stream that takes up all of `compressed`, and at most `maximum` bytes."""
    stream = zlib.decompressobj(-zlib.MAX_WBITS)
    # Gives out its contents without a second copy of them.
    content = io.BytesIO()
    size = position = 0
    pending: bytes | memoryview = b""
    while not stream.eof:
        if not pending:
            pending = compressed[position : position + _INPUT_STEP]
            position += len(pending)
        try:
            # One byte above the limit is enough to know, whatever the headers say.
            block = stream.decompress(pending, min(_OUTPUT_STEP, maximum + 1 - size))
        except zlib.error:
            raise BackupDamaged(problem="compressed data") from None
        size += content.write(block)
        if size > maximum:
            _too_large(maximum)
        if not pending and not block and not stream.eof:
            # The input is used up and nothing is left inside, but the stream has no end.
            raise BackupDamaged(problem="compressed data")
        pending = stream.unconsumed_tail
    if stream.unused_data or position != len(compressed):
        raise BackupDamaged(problem="compressed data")
    return content.getvalue()
