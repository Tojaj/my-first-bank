import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mfb.time_zone import detect_zone

APP_DIR = Path(__file__).resolve().parents[2]


def _settings_value(
    expr: str, env: dict[str, str] | None = None, app_dir: Path = APP_DIR
) -> subprocess.CompletedProcess[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MFB_")}
    clean["DJANGO_SETTINGS_MODULE"] = "mfb.settings"
    clean.update(env or {})
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", f"from django.conf import settings; print({expr})"],
        cwd=app_dir,
        env=clean,
        capture_output=True,
        text=True,
        check=False,
    )


def test_secret_key_required_without_debug():
    result = _settings_value("settings.SECRET_KEY")
    assert result.returncode != 0
    assert "ImproperlyConfigured" in result.stderr


def test_debug_allows_dev_key():
    result = _settings_value("bool(settings.SECRET_KEY)", {"MFB_DEBUG": "1"})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "True"


def test_db_path_from_env():
    result = _settings_value(
        "settings.DATABASES['default']['NAME']",
        {"MFB_SECRET_KEY": "x", "MFB_DB_PATH": "/tmp/x.sqlite3"},  # noqa: S108
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "/tmp/x.sqlite3"  # noqa: S108


def test_working_files_and_snapshots_are_next_to_the_database():
    result = _settings_value(
        "settings.WORK_DIR, settings.SNAPSHOT_DIR",
        {"MFB_SECRET_KEY": "x", "MFB_DB_PATH": "/data/db.sqlite3"},
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "/data/mfb-work /data/snapshots"


def test_tests_keep_working_files_out_of_the_dev_directory():
    from django.conf import settings

    for directory in (settings.WORK_DIR, settings.SNAPSHOT_DIR):
        assert not directory.is_relative_to(settings.DB_PATH.parent)


def test_default_db_directory_is_created(tmp_path: Path):
    # Run a copy, so that the developer's own app/var stays untouched.
    for package in ("mfb", "domain"):
        shutil.copytree(APP_DIR / package, tmp_path / package)
    result = _settings_value(
        "settings.DATABASES['default']['NAME']", {"MFB_SECRET_KEY": "x"}, app_dir=tmp_path
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(tmp_path / "var" / "db.sqlite3")
    assert (tmp_path / "var").is_dir()


def test_test_database_is_a_file_next_to_the_dev_database():
    result = _settings_value(
        "settings.DATABASES['default']['TEST']['NAME']",
        {"MFB_SECRET_KEY": "x", "MFB_DB_PATH": "/tmp/x.sqlite3"},  # noqa: S108
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "/tmp/test_x.sqlite3"  # noqa: S108


def test_allowed_hosts_from_env():
    result = _settings_value(
        "settings.ALLOWED_HOSTS", {"MFB_SECRET_KEY": "x", "MFB_ALLOWED_HOSTS": "a.local,b.local"}
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "['localhost', '127.0.0.1', '[::1]', 'a.local', 'b.local']"


def test_own_computer_is_allowed_without_any_setting():
    result = _settings_value("settings.ALLOWED_HOSTS", {"MFB_SECRET_KEY": "x"})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "['localhost', '127.0.0.1', '[::1]']"


def test_section_6_10_setup_code_of_spaces_counts_as_not_set():
    for env, expected in (
        ({}, ""),
        ({"MFB_SETUP_CODE": " \t"}, ""),
        ({"MFB_SETUP_CODE": "a b "}, "a b"),
    ):
        result = _settings_value("repr(settings.SETUP_CODE)", {"MFB_SECRET_KEY": "x", **env})
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == repr(expected)


def test_tim_021_tick_is_on_unless_switched_off():
    for env, expected in (({}, "True"), ({"MFB_TICK": "1"}, "True"), ({"MFB_TICK": "0"}, "False")):
        result = _settings_value("settings.TICK_ENABLED", {"MFB_SECRET_KEY": "x", **env})
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == expected


def test_tim_021_tick_is_off_in_tests():
    from django.conf import settings

    assert settings.TICK_ENABLED is False


def test_in_process_tests_use_test_only_secret_key():
    assert os.environ.get("MFB_SECRET_KEY")
    assert os.environ.get("MFB_DEBUG") != "1"


def test_nfr_1_1_static_files_are_served_before_sessions():
    from django.conf import settings

    # WhiteNoise asks for this place; a static file then needs neither a session nor the database.
    assert settings.MIDDLEWARE[:2] == [
        "django.middleware.security.SecurityMiddleware",
        "whitenoise.middleware.WhiteNoiseMiddleware",
    ]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Europe/Prague", "Europe/Prague"),
        ("UTC", "Etc/UTC"),
        ("Mars/Base", "Etc/UTC"),
        (None, detect_zone(None)),
        ("", detect_zone(None)),
    ],
)
def test_tim_001_detected_zone(value: str | None, expected: str):
    """In a separate process, because Django sets TZ to UTC when it loads the settings."""
    env = {k: v for k, v in os.environ.items() if k != "TZ"}
    env |= {"DJANGO_SETTINGS_MODULE": "mfb.settings", "MFB_SECRET_KEY": "x"}
    if value is not None:
        env["TZ"] = value
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from django.conf import settings; print(settings.DETECTED_ZONE)",
        ],
        cwd=APP_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


def test_tim_001_zone_of_the_system_without_tz(tmp_path: Path):
    link = tmp_path / "localtime"
    assert detect_zone(None, link) == "Etc/UTC"
    for target, expected in (
        ("/usr/share/zoneinfo/Europe/Prague", "Europe/Prague"),
        ("../usr/share/zoneinfo/America/New_York", "America/New_York"),
        ("/usr/share/zoneinfo/Mars/Base", "Etc/UTC"),
        ("/somewhere/else", "Etc/UTC"),
    ):
        link.unlink(missing_ok=True)
        link.symlink_to(target)
        assert detect_zone(None, link) == expected
        assert detect_zone("Asia/Tokyo", link) == "Asia/Tokyo"
    link.unlink()
    link.write_bytes(b"a copy, not a link")
    assert detect_zone(None, link) == "Etc/UTC"
