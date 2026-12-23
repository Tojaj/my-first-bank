"""The ZIP of a backup: its strict profile, checksum and limits (SPR-007, SPR-008, SPR-025)."""

import hashlib
import io
import json
import stat
import struct
import zipfile
import zlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from domain.backup import BackupLimit
from domain.errors import (
    BackupDamaged,
    BackupRefused,
    BackupTooLarge,
    InvalidBackupData,
    NotABackup,
    UnsupportedBackupVersion,
)
from persistence import backup_zip
from persistence.backup_zip import pack, unpack

MIB = 1024 * 1024
MAX_DATA = 64 * MIB
MAX_MANIFEST = 64 * 1024
MAX_ZIP = 80 * MIB

# Not a bank: what the JSON means is not the question here.
DATA = b'{"profiles":[{"name":"Anna"},{"name":"Anna"},{"name":"Anna"}]}'
STORED, DEFLATE, BZIP2 = 0, 8, 12
DESCRIPTOR = 0x8
TIMESTAMP = struct.pack("<HHBI", 0x5455, 5, 1, 1_783_872_000)
ZIP64 = struct.pack("<HHQQ", 0x0001, 16, 1, 1)
UNICODE_PATH = struct.pack("<HHBI", 0x7075, 5 + 9, 1, zlib.crc32(b"data.json")) + b"data.json"

LOCAL = struct.Struct("<4s5H3I2H")
CENTRAL = struct.Struct("<4s6H3I5H2I")
END = struct.Struct("<4s4H2IH")


def _deflate(content: bytes) -> bytes:
    compressor = zlib.compressobj(wbits=-15)
    return compressor.compress(content) + compressor.flush()


@dataclass(frozen=True)
class Entry:
    """One file of a hand-made archive. `local` and `central` replace values of the headers."""

    name: bytes
    content: bytes
    method: int = DEFLATE
    flags: int = 0
    # None, or how the descriptor starts: with its signature or without.
    descriptor: bytes | None = None
    # Compressed bytes that do not follow from the content.
    stream: bytes | None = None
    local: dict[str, Any] = field(default_factory=dict)
    central: dict[str, Any] = field(default_factory=dict)
    extra: bytes = b""
    after: bytes = b""

    def parts(self, offset: int) -> tuple[bytes, bytes]:
        """The local part with the contents, and the record of the central directory."""
        stream = self.stream
        if stream is None:
            stream = _deflate(self.content) if self.method == DEFLATE else self.content
        sizes = {
            "crc": zlib.crc32(self.content),
            "compressed": len(stream),
            "size": len(self.content),
        }
        values = {
            "name": self.name,
            "flags": self.flags | (0 if self.descriptor is None else DESCRIPTOR),
            "method": self.method,
            "time": 0,
            "date": 33,
            "extra": self.extra,
            **sizes,
        }
        central = values | {"attributes": 0, "comment": b"", "disk": 0} | self.central
        if self.descriptor is not None:
            values |= {"crc": 0, "compressed": 0, "size": 0}
        local = values | self.local
        head = LOCAL.pack(
            b"PK\3\4",
            20,
            *(local[key] for key in ("flags", "method", "time", "date")),
            *(local[key] for key in sizes),
            len(local["name"]),
            len(local["extra"]),
        )
        tail = b""
        if self.descriptor is not None:
            tail = self.descriptor + struct.pack("<3I", *(central[key] for key in sizes))
        record = CENTRAL.pack(
            b"PK\1\2",
            0x031E,
            20,
            *(central[key] for key in ("flags", "method", "time", "date")),
            *(central[key] for key in sizes),
            len(central["name"]),
            len(central["extra"]),
            len(central["comment"]),
            central["disk"],
            0,
            central["attributes"],
            offset,
        )
        return (
            head + local["name"] + local["extra"] + stream + tail + self.after,
            record + central["name"] + central["extra"] + central["comment"],
        )


def _archive(*entries: Entry, before: bytes = b"", **end: Any) -> bytes:
    """Put entries together. `end` replaces values of the end record."""
    body, directory = before, b""
    for entry in entries:
        local, central = entry.parts(len(body))
        body += local
        directory += central
    values = {
        "disk": 0,
        "directory_disk": 0,
        "count_here": len(entries),
        "count": len(entries),
        "size": len(directory),
        "offset": len(body),
        "comment": 0,
    } | end
    return body + directory + END.pack(b"PK\5\6", *values.values())


def _manifest_json(data: bytes = DATA, **changes: object) -> bytes:
    fields = {
        "format": "mfb-backup",
        "formatVersion": 1,
        "dataSha256": hashlib.sha256(data).hexdigest(),
    }
    return json.dumps(fields | changes).encode()


MANIFEST = Entry(b"manifest.json", _manifest_json())
BANK = Entry(b"data.json", DATA)


def _unpack(tmp_path: Path, archive: bytes) -> bytes:
    path = tmp_path / "candidate.zip"
    path.write_bytes(archive)
    return unpack(path)


def test_spr_007_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "backup.zip"
    pack(path, DATA)
    assert unpack(path) == DATA
    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == ["manifest.json", "data.json"]
        assert archive.comment == b""
        assert archive.read("data.json") == DATA
        digest = hashlib.sha256(DATA).hexdigest()
        assert archive.read("manifest.json").decode() == (
            f'{{"format":"mfb-backup","formatVersion":1,"dataSha256":"{digest}"}}'
        )
        for info in archive.infolist():
            assert info.compress_type == zipfile.ZIP_DEFLATED
            assert info.date_time == (1980, 1, 1, 0, 0, 0)
            assert info.external_attr >> 16 == stat.S_IFREG | 0o600
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_spr_007_equal_data_makes_equal_files(tmp_path: Path) -> None:
    pack(tmp_path / "first.zip", DATA)
    pack(tmp_path / "second.zip", DATA)
    assert (tmp_path / "first.zip").read_bytes() == (tmp_path / "second.zip").read_bytes()


def test_spr_007_pack_never_overwrites(tmp_path: Path) -> None:
    path = tmp_path / "backup.zip"
    path.write_bytes(b"other")
    with pytest.raises(FileExistsError):
        pack(path, DATA)
    assert path.read_bytes() == b"other"


def test_spr_007_space_added_to_the_data(tmp_path: Path) -> None:
    changed = DATA.replace(b":", b": ", 1)
    assert json.loads(changed) == json.loads(DATA)
    with pytest.raises(BackupDamaged) as error:
        _unpack(tmp_path, _archive(MANIFEST, replace(BANK, content=changed)))
    assert error.value.problem == "checksum"


@pytest.mark.parametrize(
    "archive",
    [
        pytest.param(_archive(MANIFEST, BANK), id="manifest first"),
        pytest.param(_archive(BANK, MANIFEST), id="data first"),
        pytest.param(
            _archive(replace(MANIFEST, method=STORED), replace(BANK, method=STORED)), id="STORED"
        ),
        pytest.param(
            _archive(replace(MANIFEST, descriptor=b""), replace(BANK, descriptor=b"")),
            id="descriptor without signature",
        ),
        pytest.param(
            _archive(
                replace(MANIFEST, descriptor=b"PK\7\x08"), replace(BANK, descriptor=b"PK\7\x08")
            ),
            id="descriptor with signature",
        ),
        pytest.param(
            _archive(
                MANIFEST,
                replace(
                    BANK,
                    descriptor=b"",
                    local={"crc": zlib.crc32(DATA), "size": len(DATA)},
                ),
            ),
            id="descriptor and values in the header",
        ),
        pytest.param(_archive(MANIFEST, replace(BANK, extra=TIMESTAMP)), id="timestamp"),
        pytest.param(
            _archive(MANIFEST, replace(BANK, extra=TIMESTAMP, central={"extra": b""})),
            id="timestamp only in the local header",
        ),
        pytest.param(_archive(MANIFEST, replace(BANK, flags=0x806)), id="level and UTF-8 flags"),
        pytest.param(
            _archive(MANIFEST, replace(BANK, central={"attributes": (0o100644 << 16) | 0x20})),
            id="regular file",
        ),
    ],
)
def test_spr_025_accepts(tmp_path: Path, archive: bytes) -> None:
    assert _unpack(tmp_path, archive) == DATA


def test_spr_025_accepts_a_streamed_archive_of_another_writer(tmp_path: Path) -> None:
    class Stream(io.BytesIO):
        """Cannot go back, so the writer has to use descriptors."""

        def seekable(self) -> bool:
            return False

        def seek(self, *_: object) -> int:
            raise io.UnsupportedOperation

        def tell(self) -> int:
            raise io.UnsupportedOperation

    target = Stream()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data.json", DATA)
        archive.writestr("manifest.json", MANIFEST.content)
    assert _unpack(tmp_path, target.getvalue()) == DATA


def test_spr_025_accepts_the_central_directory_in_another_order(tmp_path: Path) -> None:
    first, first_record = MANIFEST.parts(0)
    second, second_record = BANK.parts(len(first))
    size = len(first_record + second_record)
    end = END.pack(b"PK\5\6", 0, 0, 2, 2, size, len(first + second), 0)
    assert _unpack(tmp_path, first + second + second_record + first_record + end) == DATA


def _renamed(name: bytes) -> bytes:
    return _archive(MANIFEST, replace(BANK, name=name))


def _bank(**changes: Any) -> bytes:
    return _archive(MANIFEST, replace(BANK, **changes))


@pytest.mark.parametrize(
    ("archive", "problem"),
    [
        pytest.param(b"", "end record", id="empty"),
        pytest.param(DATA, "end record", id="bare JSON"),
        pytest.param(_archive(), "entry count", id="no file"),
        pytest.param(_archive(BANK), "entry count", id="one file"),
        pytest.param(
            _archive(MANIFEST, BANK, Entry(b"notes.txt", b"")), "entry count", id="third file"
        ),
        pytest.param(_archive(MANIFEST, BANK, BANK), "entry count", id="third is a second data"),
        pytest.param(_archive(BANK, BANK), "entry names", id="data twice"),
        pytest.param(
            _archive(MANIFEST, BANK, BANK, count=2, count_here=2),
            "central directory",
            id="third file not counted",
        ),
        pytest.param(_archive(MANIFEST, BANK, count_here=1), "entry count", id="counts differ"),
        pytest.param(_renamed(b"../data.json"), "entry names", id="parent directory"),
        pytest.param(_renamed(b"/data.json"), "entry names", id="absolute"),
        pytest.param(_renamed(b"x/data.json"), "entry names", id="in a directory"),
        pytest.param(_renamed(b"x\\data.json"), "entry names", id="backslash"),
        pytest.param(_renamed(b"DATA.JSON"), "entry names", id="upper case"),
        pytest.param(_renamed(b"data.json\0"), "entry names", id="null character"),
        pytest.param(_renamed(b"data.json/"), "entry names", id="directory name"),
        pytest.param(_bank(central={"attributes": 0x10}), "file type", id="directory"),
        pytest.param(
            _bank(central={"attributes": 0o040755 << 16}), "file type", id="Unix directory"
        ),
        pytest.param(
            _bank(central={"attributes": 0o120777 << 16}), "file type", id="symbolic link"
        ),
        pytest.param(_bank(central={"attributes": 0o010600 << 16}), "file type", id="pipe"),
        pytest.param(_bank(central={"attributes": 0x400}), "file type", id="Windows link"),
        pytest.param(_bank(flags=0x1), "flags", id="encrypted"),
        pytest.param(_bank(flags=0x40), "flags", id="strongly encrypted"),
        pytest.param(_bank(flags=0x20), "flags", id="patch"),
        pytest.param(_bank(method=BZIP2), "compression method", id="BZIP2"),
        pytest.param(_bank(extra=ZIP64), "ZIP64", id="ZIP64 field"),
        pytest.param(_bank(extra=ZIP64, central={"extra": b""}), "ZIP64", id="local ZIP64 field"),
        pytest.param(_bank(central={"size": 0xFFFFFFFF}), "ZIP64", id="ZIP64 size"),
        pytest.param(_bank(central={"compressed": 0xFFFFFFFF}), "ZIP64", id="ZIP64 length"),
        pytest.param(_archive(MANIFEST, BANK, offset=0xFFFFFFFF), "ZIP64", id="ZIP64 offset"),
        pytest.param(_archive(MANIFEST, BANK, count=0xFFFF), "ZIP64", id="ZIP64 count"),
        pytest.param(_bank(extra=UNICODE_PATH), "Unicode path", id="Unicode path"),
        pytest.param(_bank(extra=TIMESTAMP[:-1]), "extra field", id="cut extra field"),
        pytest.param(_bank(extra=b"\0"), "extra field", id="extra field of one byte"),
        pytest.param(_archive(MANIFEST, BANK) + b"\0", "end record", id="byte after"),
        pytest.param(_archive(MANIFEST, BANK, comment=2) + b"hi", "end record", id="comment"),
        pytest.param(_archive(MANIFEST, BANK, comment=2), "end record", id="cut comment"),
        pytest.param(_bank(central={"comment": b"hi"}), "comment", id="comment of a file"),
        pytest.param(_archive(MANIFEST, BANK, disk=1), "disks", id="last of two disks"),
        pytest.param(_archive(MANIFEST, BANK, directory_disk=1), "disks", id="directory disk"),
        pytest.param(_bank(central={"disk": 1}), "disks", id="file on another disk"),
        pytest.param(_archive(MANIFEST, BANK, before=b"\0"), "gap", id="byte before"),
        pytest.param(b"\0" + _archive(MANIFEST, BANK), "central directory", id="shifted"),
        pytest.param(_archive(replace(MANIFEST, after=b"\0"), BANK), "gap", id="gap"),
        pytest.param(_bank(after=b"\0"), "gap", id="gap before the directory"),
        pytest.param(_bank(after=b"\0" * 12), "gap", id="gap as long as a descriptor"),
        pytest.param(
            _archive(replace(MANIFEST, central={"compressed": 500}), BANK),
            "header mismatch",
            id="lengths differ",
        ),
        pytest.param(
            _bank(central={"compressed": 500}, local={"compressed": 500}),
            "gap",
            id="reaches into the directory",
        ),
        pytest.param(_bank(local={"name": b"data.jsom"}), "header mismatch", id="local name"),
        pytest.param(_bank(local={"method": STORED}), "header mismatch", id="local method"),
        pytest.param(_bank(local={"flags": 0x800}), "header mismatch", id="local flags"),
        pytest.param(_bank(local={"time": 1}), "header mismatch", id="local time"),
        pytest.param(_bank(local={"date": 34}), "header mismatch", id="local date"),
        pytest.param(_bank(local={"crc": 1}), "header mismatch", id="local CRC"),
        pytest.param(_bank(local={"size": 1}), "header mismatch", id="local size"),
        pytest.param(
            _bank(descriptor=b"", local={"size": 1}), "header mismatch", id="size and descriptor"
        ),
        pytest.param(
            _bank(method=STORED, descriptor=b""), "descriptor", id="STORED with a descriptor"
        ),
        pytest.param(_bank(descriptor=b"PK\7\7"), "descriptor", id="wrong signature"),
        pytest.param(
            _bank(descriptor=b"", after=b"\0"), "descriptor", id="gap after the descriptor"
        ),
        pytest.param(_bank(flags=DESCRIPTOR), "descriptor", id="no descriptor"),
        pytest.param(
            _bank(flags=DESCRIPTOR, after=b"\0" * 12), "descriptor", id="descriptor differs"
        ),
    ],
)
def test_spr_025_refuses(tmp_path: Path, archive: bytes, problem: str) -> None:
    with pytest.raises(NotABackup) as error:
        _unpack(tmp_path, archive)
    assert error.value.problem == problem


def _both(**values: int) -> dict[str, Any]:
    return {"local": values, "central": values}


@pytest.mark.parametrize(
    ("archive", "problem"),
    [
        pytest.param(_bank(**_both(size=len(DATA) + 1)), "size", id="size too big"),
        pytest.param(_bank(**_both(size=len(DATA) - 1)), "size", id="size too small"),
        pytest.param(
            _bank(method=STORED, **_both(size=len(DATA) + 1)), "size", id="size when STORED"
        ),
        pytest.param(_bank(**_both(crc=1)), "CRC", id="CRC"),
        pytest.param(_bank(method=STORED, **_both(crc=1)), "CRC", id="CRC when STORED"),
        pytest.param(_bank(stream=_deflate(DATA)[:-1]), "compressed data", id="cut stream"),
        pytest.param(_bank(stream=b""), "compressed data", id="no stream"),
        pytest.param(_bank(stream=b"\xff" * 9), "compressed data", id="not a stream"),
        pytest.param(
            _bank(stream=_deflate(DATA) + b"\0"), "compressed data", id="byte after the stream"
        ),
        pytest.param(
            _bank(stream=_deflate(DATA) + b"\0" * 200_000),
            "compressed data",
            id="much after the stream",
        ),
    ],
)
def test_spr_025_damaged_contents(tmp_path: Path, archive: bytes, problem: str) -> None:
    with pytest.raises(BackupDamaged) as error:
        _unpack(tmp_path, archive)
    assert error.value.problem == problem


@pytest.mark.parametrize("descriptor", [None, b"", b"PK\7\x08"])
def test_spr_025_every_cut_and_every_flipped_bit(tmp_path: Path, descriptor: bytes | None) -> None:
    archive = _archive(
        replace(MANIFEST, descriptor=descriptor),
        replace(BANK, descriptor=descriptor, extra=TIMESTAMP),
    )
    assert _unpack(tmp_path, archive) == DATA
    for length in range(len(archive)):
        with pytest.raises(BackupRefused):
            _unpack(tmp_path, archive[:length])
    accepted = 0
    for position in range(len(archive) * 8):
        changed = bytearray(archive)
        changed[position // 8] ^= 1 << position % 8
        try:
            data = _unpack(tmp_path, bytes(changed))
        except BackupRefused:
            continue
        assert data == DATA
        accepted += 1
    # Only what no reader needs: versions, permissions, time stamps and the like.
    assert accepted < len(archive) * 8 / 10


def test_spr_025_an_unreadable_file_is_not_a_damaged_backup(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        unpack(tmp_path / "missing.zip")


def _stored(data: bytes) -> Entry:
    return replace(BANK, content=data, method=STORED)


def test_spr_026_limits_of_the_data(tmp_path: Path) -> None:
    data = bytes(MAX_DATA)
    manifest = replace(MANIFEST, content=_manifest_json(data))
    assert _unpack(tmp_path, _archive(manifest, replace(BANK, content=data))) == data
    assert _unpack(tmp_path, _archive(manifest, _stored(data))) == data
    data += b"\0"
    manifest = replace(MANIFEST, content=_manifest_json(data))
    for entry in (replace(BANK, content=data), _stored(data)):
        with pytest.raises(BackupTooLarge) as error:
            _unpack(tmp_path, _archive(manifest, entry))
        assert (error.value.limit, error.value.maximum) == (BackupLimit.FILE_BYTES, MAX_DATA)


def test_spr_026_limits_of_the_manifest(tmp_path: Path) -> None:
    content = MANIFEST.content.ljust(MAX_MANIFEST)
    assert _unpack(tmp_path, _archive(replace(MANIFEST, content=content), BANK)) == DATA
    with pytest.raises(BackupTooLarge) as error:
        _unpack(tmp_path, _archive(replace(MANIFEST, content=content + b" "), BANK))
    assert (error.value.limit, error.value.maximum) == (BackupLimit.FILE_BYTES, MAX_MANIFEST)


def test_spr_026_limit_of_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Of holes only, so it takes no space.
    path = tmp_path / "large.zip"
    with path.open("wb") as file:
        file.truncate(MAX_ZIP)
    with pytest.raises(NotABackup):
        unpack(path)

    with path.open("wb") as file:
        file.truncate(MAX_ZIP + 1)

    def refuse(*_: object) -> None:
        pytest.fail("the file was read")

    monkeypatch.setattr(backup_zip, "_read_archive", refuse)
    with pytest.raises(BackupTooLarge) as error:
        unpack(path)
    assert (error.value.limit, error.value.maximum) == (BackupLimit.FILE_BYTES, MAX_ZIP)


@pytest.mark.parametrize("entry", ["data.json", "manifest.json"])
def test_spr_026_small_declared_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    compressor = zlib.compressobj(wbits=-15)
    stream = b"".join(compressor.compress(bytes(MIB)) for _ in range(200)) + compressor.flush()
    bomb = replace(BANK, name=entry.encode(), stream=stream, **_both(size=10))
    archive = _archive(MANIFEST, bomb) if entry == "data.json" else _archive(bomb, BANK)
    unpacked = 0

    class Counter:
        """Counts what a decompressor gives out."""

        def __init__(self, wbits: int) -> None:
            self._stream = zlib_decompressobj(wbits)

        def decompress(self, data: bytes, max_length: int) -> bytes:
            nonlocal unpacked
            assert 0 < max_length <= MIB
            block = self._stream.decompress(data, max_length)
            unpacked += len(block)
            return block

        def __getattr__(self, name: str) -> object:
            return getattr(self._stream, name)

    zlib_decompressobj = zlib.decompressobj
    monkeypatch.setattr(zlib, "decompressobj", Counter)
    with pytest.raises(BackupTooLarge):
        _unpack(tmp_path, archive)
    maximum = MAX_DATA if entry == "data.json" else MAX_MANIFEST
    assert maximum < unpacked <= maximum + MIB


def test_spr_026_pack_leaves_no_file_above_a_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "backup.zip"
    with pytest.raises(BackupTooLarge) as error:
        pack(path, bytes(MAX_DATA + 1))
    assert error.value.maximum == MAX_DATA
    assert not path.exists()

    # DEFLATE cannot make data within its limit this large, so the limit is lowered.
    pack(path, DATA)
    size = path.stat().st_size
    path.unlink()
    monkeypatch.setattr(backup_zip, "MAX_ZIP_BYTES", size)
    pack(path, DATA)
    path.unlink()
    monkeypatch.setattr(backup_zip, "MAX_ZIP_BYTES", size - 1)
    with pytest.raises(BackupTooLarge) as error:
        pack(path, DATA)
    assert error.value.maximum == size - 1
    assert not path.exists()


def test_spr_026_pack_leaves_no_file_after_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(zipfile.ZipFile, "writestr", fail)
    with pytest.raises(OSError, match="disk full"):
        pack(tmp_path / "backup.zip", DATA)
    assert not (tmp_path / "backup.zip").exists()


def _with_manifest(tmp_path: Path, content: bytes) -> bytes:
    return _unpack(tmp_path, _archive(replace(MANIFEST, content=content), BANK))


def test_spr_008_versions(tmp_path: Path) -> None:
    # A later format may have other fields.
    for content in (
        _manifest_json(formatVersion=2),
        _manifest_json(formatVersion=2, extra=1),
        b'{"format":"mfb-backup","formatVersion":2}',
    ):
        with pytest.raises(UnsupportedBackupVersion) as unsupported:
            _with_manifest(tmp_path, content)
        assert unsupported.value.version == 2
    for version in (0, -1, "1", True, None, [1]):
        with pytest.raises(InvalidBackupData) as error:
            _with_manifest(tmp_path, _manifest_json(formatVersion=version))
        assert error.value.path == "manifest.formatVersion"
    with pytest.raises(InvalidBackupData):
        _with_manifest(tmp_path, _manifest_json(formatVersion=1.0))


@pytest.mark.parametrize(
    ("content", "path"),
    [
        (_manifest_json(note="Anna"), "manifest"),
        (_manifest_json(format="mfb-backup "), "manifest.format"),
        (_manifest_json(format="other", formatVersion=2), "manifest.format"),
        (b'{"formatVersion":1}', "manifest.format"),
        (b'{"format":"mfb-backup"}', "manifest.formatVersion"),
        (b'{"format":"mfb-backup","formatVersion":1}', "manifest.dataSha256"),
        (_manifest_json(dataSha256=None), "manifest.dataSha256"),
        (_manifest_json(dataSha256="0" * 63), "manifest.dataSha256"),
        (_manifest_json(dataSha256="0" * 64 + "\n"), "manifest.dataSha256"),
        (_manifest_json(dataSha256="A" * 64), "manifest.dataSha256"),
        (b"[]", ""),
        (b"\xef\xbb\xbf" + MANIFEST.content, ""),
        (MANIFEST.content[:-1] + b',"format":"mfb-backup"}', ""),
    ],
)
def test_spr_008_invalid_manifest(tmp_path: Path, content: bytes, path: str) -> None:
    with pytest.raises(InvalidBackupData) as error:
        _with_manifest(tmp_path, content)
    assert error.value.path == path
    assert "Anna" not in str(error.value)
