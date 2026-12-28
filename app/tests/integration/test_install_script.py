"""deploy/install.sh: install or update the app with one command (issues #226, #227).

The script really runs, in a home directory of its own. Podman, Docker, the network and what
the system says about itself are faked; every call of a fake is written to a log.
"""

import contextlib
import fcntl
import importlib
import os
import pty
import re
import shutil
import signal
import stat
import subprocess
import sys
import termios
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
DEPLOY = REPO_ROOT / "deploy"
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))
release = importlib.import_module("release")

VERSION = "1.2.3"
IMAGE = f"ghcr.io/tojaj/my-first-bank:{VERSION}@sha256:{'a' * 64}"
OLD = "1.1.0"
OLD_IMAGE = IMAGE.replace(VERSION, OLD).replace("a" * 64, "b" * 64)
BANK = "SQLite format 3 and the bank"
REAL_TOOLS = (
    "awk chmod cmp cp date diff grep head mkdir mktemp mv od paste readlink rm sed sh tail tr"
)
REAL_TOOLS += " cat env touch"  # only for the fakes

ENGINE = r"""
echo "$(basename "$0") $*" >>"$FAKE/log"
case "$(basename "$0") $*" in
  *" info") [ ! -e "$FAKE/broken-$(basename "$0")" ] ;;
  *" compose version") [ ! -e "$FAKE/no-compose" ] ;;
  *" volume inspect mfb-data") [ -e "$FAKE/volume" ] ;;
  *" pull "*) [ ! -e "$FAKE/no-image" ] ;;
  *" exec -T web /srv/backup.sh") [ ! -e "$FAKE/stopped" ] && echo "$BANK" ;;
  # As podman-compose 1.3.0: the ID of the pod comes first.
  *" run --rm -T "*) echo 0123456789ab; echo "$BANK" ;;
  *" run --rm --network none -v mfb-data:/data --entrypoint /srv/backup.sh $OLD_IMAGE")
    [ ! -e "$FAKE/no-copy" ] || exit 1; echo "$BANK" ;;
  *" down") [ ! -e "$FAKE/down-fails" ] || exit 1
    grep "^MFB_IMAGE=" .env >"$FAKE/downed"; echo mfb_web_1 ;;
  *" up -d")
    # A compose that reads standard input would swallow the rest of a piped script.
    cat >"$FAKE/stdin"
    [ ! -e "$FAKE/up-fails" ] || exit 1
    env >"$FAKE/environment"
    pwd >"$FAKE/directory"
    touch "$FAKE/up" ;;
esac
"""
CURL = r"""
for url; do :; done
echo "curl $url" >>"$FAKE/log"
case $url in
  https://raw.githubusercontent.com/Tojaj/my-first-bank/v1.2.3/deploy/*)
    [ ! -e "$FAKE/offline" ] || exit 6
    while [ "$1" != -o ]; do shift; done
    cp "$DEPLOY/${url##*/}" "$2" ;;
  https://raw.githubusercontent.com/Tojaj/my-first-bank/v1.1.0/deploy/compose.yaml)
    while [ "$1" != -o ]; do shift; done
    cp "$FAKE/old-compose.yaml" "$2" ;;
  */healthz) [ -e "$FAKE/up" ] || exit 7; [ -e "$FAKE/sick" ] || printf ok ;;
  *) [ -e "$FAKE/port-taken" ] || exit 7 ;;
esac
"""
FAKES = {
    "podman": ENGINE,
    "curl": CURL,
    "sleep": "",
    "id": "[ $1 = -u ] && echo 1000 || echo tomas",
    "loginctl": r"""
echo "loginctl $*" >>"$FAKE/log"
case $* in
  show-user*) [ -e "$FAKE/linger" ] && echo yes || echo no ;;
  *enable-linger*) [ ! -e "$FAKE/linger-refused" ] || exit 1; touch "$FAKE/linger" ;;
esac
""",
    "systemctl": r"""
echo "systemctl $*" >>"$FAKE/log"
case $* in
  *is-enabled*) [ -e "$FAKE/restart" ] ;;
  "--user enable podman-restart.service")
    [ ! -e "$FAKE/restart-refused" ] || exit 1; touch "$FAKE/restart" ;;
esac
""",
    "getconf": "echo 64",
    "uname": "case $1 in -s) echo Linux ;; -m) echo aarch64 ;; -n) echo RaspberryPi ;; esac",
    "timedatectl": "case $* in *Timezone*) echo Europe/Vienna ;; *NTP*) echo yes ;; esac",
    "ip": r"""
case $* in
  *route*) echo "192.0.2.1 via 192.168.1.1 dev wlan0 src 192.168.1.10 uid 1000" ;;
  *addr*)
    echo "2: eth0    inet 10.0.0.5/24 brd 10.0.0.255 scope global eth0"
    echo "3: wlan0    inet 192.168.1.10/24 brd 192.168.1.255 scope global wlan0"
    echo "4: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0" ;;
esac
""",
}


class Computer:
    def __init__(self, path: Path) -> None:
        self.home = path / "home"
        self.bin = path / "bin"
        self.fake = path / "fake"
        for directory in (self.home, self.bin, self.fake):
            directory.mkdir()
        for tool in REAL_TOOLS.split():
            real = shutil.which(tool, path=os.defpath)
            assert real, f"the test needs {tool}"
            (self.bin / tool).symlink_to(real)
        for name, body in FAKES.items():
            self.program(name, body)
        self.dir = self.home / "mfb"
        self.env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "FAKE": str(self.fake),
            "DEPLOY": str(DEPLOY),
            "BANK": BANK,
            "OLD_IMAGE": OLD_IMAGE,
        }
        template = (DEPLOY / "install.sh").read_text(encoding="utf-8")
        self.script = release.installer(template, IMAGE)

    def program(self, name: str, body: str) -> None:
        path = self.bin / name
        path.unlink(missing_ok=True)
        # basename is only for the fakes, so it is not in REAL_TOOLS.
        path.write_text(f'#!/bin/sh\nbasename() {{ echo "${{1##*/}}"; }}\n{body}\n')
        path.chmod(0o755)

    def set(self, state: str) -> None:
        (self.fake / state).touch()

    def install(self, *options: str) -> subprocess.CompletedProcess[str]:
        """Like `curl ... | sh -s -- OPTIONS`, without a terminal."""
        return subprocess.run(  # noqa: S603 - the script of this repository
            [str(self.bin / "sh"), "-s", "--", *options],
            input=self.script,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            start_new_session=True,
        )

    def log(self) -> str:
        path = self.fake / "log"
        return path.read_text() if path.exists() else ""

    def settings(self) -> dict[str, str]:
        lines = (self.dir / ".env").read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines if re.match(r"[A-Z_]+=", line))


@pytest.fixture
def computer(tmp_path: Path) -> Computer:
    return Computer(tmp_path)


def test_installs_for_the_home_network(computer: Computer):
    result = computer.install("--network")
    assert result.returncode == 0, result.stderr

    settings = computer.settings()
    assert settings["MFB_IMAGE"] == IMAGE
    assert settings["MFB_BIND"] == "0.0.0.0"  # noqa: S104 - the value for the home network
    assert settings["MFB_ALLOWED_HOSTS"] == "192.168.1.10,10.0.0.5,raspberrypi,raspberrypi.local"
    assert settings["TZ"] == "Europe/Vienna"
    assert settings["MFB_DEBUG"] == "0"
    assert re.fullmatch(r"[0-9a-f]{64}", settings["MFB_SECRET_KEY"])
    assert re.fullmatch(r"[a-hjkmnp-z2-9]{4}-[a-hjkmnp-z2-9]{4}", settings["MFB_SETUP_CODE"])
    assert "The app is in English and Czech." in result.stdout
    assert "http://192.168.1.10:8000" in result.stdout
    assert settings["MFB_SETUP_CODE"] in result.stdout
    assert settings["MFB_SECRET_KEY"] not in result.stdout + result.stderr

    assert stat.S_IMODE((computer.dir / ".env").stat().st_mode) == 0o600
    assert (computer.dir / "compose.yaml").read_bytes() == (DEPLOY / "compose.yaml").read_bytes()
    assert sorted(path.name for path in computer.dir.iterdir()) == [
        ".env",
        "INSTALLED.txt",
        "compose.yaml",
    ]
    assert (computer.fake / "directory").read_text().strip() == str(computer.dir)
    assert (computer.fake / "stdin").read_text() == ""


def test_installs_for_this_computer_only(computer: Computer):
    result = computer.install("--local", "--port", "8080")
    assert result.returncode == 0, result.stderr
    settings = computer.settings()
    assert settings["MFB_BIND"] == "127.0.0.1"
    assert settings["MFB_ALLOWED_HOSTS"] == ""
    assert settings["MFB_PORT"] == "8080"
    assert "http://localhost:8080" in result.stdout
    assert "On other devices" not in result.stdout


def test_secrets_differ_between_installations(tmp_path: Path):
    secrets = set()
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        computer = Computer(tmp_path / name)
        assert computer.install("--local").returncode == 0
        secrets |= {computer.settings()[key] for key in ("MFB_SECRET_KEY", "MFB_SETUP_CODE")}
    assert len(secrets) == 4


def install_in_a_terminal(
    computer: Computer, answers: str, *options: str
) -> tuple[subprocess.CompletedProcess[str], str]:
    """The script comes through a pipe, the answers from a terminal. Returns what was asked too."""
    ours, theirs = pty.openpty()

    def own_terminal() -> None:
        fcntl.ioctl(theirs, termios.TIOCSCTTY, 0)

    os.write(ours, answers.encode())
    try:
        result = subprocess.run(  # noqa: S603 - the script of this repository
            [str(computer.bin / "sh"), "-s", "--", *options],
            input=computer.script,
            env=computer.env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            start_new_session=True,
            pass_fds=[theirs],
            preexec_fn=own_terminal,
        )
    finally:
        os.close(theirs)
    asked = b""
    # One read can return only a part. Linux reports the end of a terminal as an error.
    with contextlib.suppress(OSError):
        while part := os.read(ours, 10_000):
            asked += part
    os.close(ours)
    return result, asked.decode()


@pytest.mark.parametrize(
    ("answers", "bind"),
    [("\n\n", "0.0.0.0"), ("x\n2\n\n", "127.0.0.1")],  # noqa: S104
)
def test_asks_in_the_terminal_although_the_script_is_piped(
    computer: Computer, answers: str, bind: str
):
    result, asked = install_in_a_terminal(computer, answers)
    assert result.returncode == 0, result.stderr
    assert "Who can open the app?" in asked
    assert computer.settings()["MFB_BIND"] == bind


ENABLE = ["systemctl --user enable podman-restart.service", "enable-linger tomas"]


def enabled(computer: Computer) -> list[bool]:
    return [(computer.fake / name).exists() for name in ("restart", "linger")]


def status_file(computer: Computer) -> str:
    return (computer.dir / "INSTALLED.txt").read_text(encoding="utf-8")


def test_offers_to_start_the_app_after_a_reboot(computer: Computer):
    result, asked = install_in_a_terminal(computer, "\n", "--local")
    assert result.returncode == 0, result.stderr
    assert "restart: always" in asked
    assert all(command in asked for command in ENABLE)
    assert enabled(computer) == [True, True]
    assert "Start after a reboot: yes." in result.stdout
    assert "Start after a reboot: yes." in status_file(computer)


@pytest.mark.parametrize("how", ["answer", "option", "no terminal"])
def test_without_autostart_the_app_is_installed_and_the_commands_are_shown(
    computer: Computer, how: str
):
    if how == "answer":
        result, _ = install_in_a_terminal(computer, "x\nn\n", "--local")
    else:
        result = computer.install("--local", *(["--no-autostart"] if how == "option" else []))
    assert result.returncode == 0, result.stderr
    assert enabled(computer) == [False, False]
    for text in (result.stdout, status_file(computer)):
        assert "will not start by itself" in text
        assert all(command in text for command in ENABLE)


@pytest.mark.parametrize(
    ("refused", "advice"),
    [
        ("linger-refused", "sudo loginctl enable-linger tomas"),
        ("restart-refused", "  systemctl --user enable podman-restart.service"),
    ],
)
def test_refused_autostart_does_not_stop_the_installation(
    computer: Computer, refused: str, advice: str
):
    computer.set(refused)
    result = computer.install("--local", "--autostart")
    assert result.returncode == 0, result.stderr
    assert advice in result.stdout
    assert enabled(computer).count(True) == 1, "the other one is enabled"
    assert "will not start by itself" in result.stdout


def test_does_not_ask_about_autostart_that_is_on(computer: Computer):
    computer.set("linger")
    computer.set("restart")
    result, asked = install_in_a_terminal(computer, "1\n")
    assert result.returncode == 0, result.stderr
    assert "reboot" not in asked
    assert "Start after a reboot: yes." in result.stdout


@pytest.mark.parametrize("on", [False, True])
def test_rootful_podman_changes_nothing_and_tells_the_state(computer: Computer, on: bool):
    computer.program("id", "[ $1 = -u ] && echo 0 || echo root")
    computer.program(
        "systemctl", f'[ "$*" = "is-enabled podman-restart.service" ] && {str(on).lower()}'
    )
    result = computer.install("--local", "--autostart")
    assert result.returncode == 0
    for text in (result.stdout, status_file(computer)):
        assert ("Start after a reboot: yes." in text) == on
        assert ("  systemctl enable podman-restart.service" in text) != on
    assert "loginctl" not in computer.log()


@pytest.mark.parametrize("uid", [0, 1000])
def test_system_without_systemd(computer: Computer, uid: int):
    computer.program("id", f"[ $1 = -u ] && echo {uid} || echo tomas")
    for name in ("systemctl", "loginctl"):
        (computer.bin / name).unlink()
    result = computer.install("--local")
    assert result.returncode == 0, result.stderr
    for text in (result.stdout, status_file(computer)):
        assert "no systemd" in text
        assert not re.search("systemctl|loginctl", text)


def test_status_file_tells_how_to_undo_everything_and_has_no_secret(computer: Computer):
    assert computer.install("--local", "--autostart").returncode == 0
    text = status_file(computer)
    assert f"version {VERSION}" in text
    for command in (
        "podman compose down",
        "podman volume rm mfb-data",
        "systemctl --user disable podman-restart.service",
        "loginctl disable-linger tomas",
    ):
        assert command in text
    steps = [
        "Save a backup",
        "volume rm",
        "Turn off the start after a reboot, if",
        "Delete the dir",
    ]
    places = [text.index(step) for step in steps]
    assert places == sorted(places), "the directory with this file goes last"
    settings = computer.settings()
    assert settings["MFB_SECRET_KEY"] not in text
    assert settings["MFB_SETUP_CODE"] not in text


def test_status_file_names_the_volume_of_the_settings(computer: Computer):
    computer.set("up-fails")
    computer.install("--local")
    with (computer.dir / ".env").open("a") as env:
        env.write("MFB_VOLUME=family-bank\n")
    (computer.fake / "up-fails").unlink()
    assert computer.install().returncode == 0
    assert "podman volume rm family-bank" in status_file(computer)
    assert "mfb-data" not in status_file(computer)


def test_repeat_renews_the_status_file_but_not_one_of_the_user(computer: Computer):
    assert computer.install("--local", "--no-autostart").returncode == 0
    assert computer.install("--autostart").returncode == 0
    assert "Start after a reboot: yes." in status_file(computer)

    (computer.dir / "INSTALLED.txt").write_text("my notes\n")
    result = computer.install()
    assert result.returncode == 0
    assert "left alone" in result.stderr
    assert "INSTALLED.txt" not in result.stdout
    assert status_file(computer) == "my notes\n"


def assert_nothing_changed(computer: Computer) -> None:
    assert not computer.dir.exists()
    assert " up -d" not in computer.log()
    assert not re.search(r"(?<!is-)enable", computer.log())


def test_without_a_terminal_it_needs_an_option(computer: Computer):
    result = computer.install()
    assert result.returncode == 1
    assert "--network or --local" in result.stderr
    assert_nothing_changed(computer)


@pytest.mark.parametrize(
    "options",
    [
        ["--port"],
        ["--port", ""],
        ["--port", "0"],
        ["--port", "65536"],
        ["--port", "x"],
        ["--other"],
    ],
)
def test_wrong_options_are_refused(computer: Computer, options: list[str]):
    assert computer.install("--local", *options).returncode == 1
    assert_nothing_changed(computer)


@pytest.mark.parametrize(
    ("name", "body", "message"),
    [
        ("uname", "echo Darwin", "only on Linux"),
        ("uname", "[ $1 = -s ] && echo Linux || echo armv7l", "64-bit"),
        ("getconf", "echo 32", "32-bit"),
    ],
)
def test_unsupported_system_is_refused(computer: Computer, name: str, body: str, message: str):
    computer.program(name, body)
    result = computer.install("--local")
    assert result.returncode == 1
    assert message in result.stderr
    assert_nothing_changed(computer)


@pytest.mark.parametrize(
    ("missing", "states", "message"),
    [
        ("curl", [], "curl is missing"),
        ("podman", [], "Podman or Docker is missing"),
        (None, ["broken-podman"], "podman info"),
        (None, ["no-compose"], "podman-compose"),
        (None, ["port-taken"], "--port"),
        (None, ["volume"], "already is a bank"),
    ],
)
def test_problem_is_found_before_anything_changes(
    computer: Computer, missing: str | None, states: list[str], message: str
):
    if missing:
        (computer.bin / missing).unlink()
    for state in states:
        computer.set(state)
    result = computer.install("--local")
    assert result.returncode == 1
    assert message in result.stderr
    assert_nothing_changed(computer)


def test_unsynchronized_clock_is_only_a_warning(computer: Computer):
    computer.program("timedatectl", "case $* in *NTP*) echo no ;; *) echo UTC ;; esac")
    result = computer.install("--local")
    assert result.returncode == 0
    assert "clock is not synchronized" in result.stderr
    # UTC is no zone of a family: the default stays.
    assert computer.settings()["TZ"] == "Europe/Prague"


def test_podman_compose_is_used_when_podman_has_no_compose(computer: Computer):
    computer.set("no-compose")
    computer.program("podman-compose", ENGINE)
    assert computer.install("--local").returncode == 0
    assert "podman-compose up -d" in computer.log()


@pytest.mark.parametrize("podman", ["absent", "broken", "works"])
def test_docker_is_used_only_when_podman_is_not_usable(computer: Computer, podman: str):
    computer.program("docker", ENGINE)
    if podman == "absent":
        (computer.bin / "podman").unlink()
    if podman == "broken":
        computer.set("broken-podman")
    result = computer.install("--local")
    assert result.returncode == 0, result.stderr
    used = "podman" if podman == "works" else "docker"
    assert f"{used} compose up -d" in computer.log()
    assert ("Docker service starts at boot" in result.stdout) == (used == "docker")


def test_variables_of_the_shell_do_not_override_the_settings(computer: Computer):
    computer.env |= {"MFB_PORT": "9999", "MFB_IMAGE": "other", "COMPOSE_FILE": "other.yaml"}
    assert computer.install("--local").returncode == 0
    environment = (computer.fake / "environment").read_text()
    assert not re.search(r"^(MFB_|COMPOSE_)", environment, re.MULTILINE)


def test_repeat_after_a_failed_start_keeps_the_settings_and_finishes(computer: Computer):
    computer.set("up-fails")
    result = computer.install("--local", "--port", "8080")
    assert result.returncode == 1
    assert "run this again" in result.stderr
    before = (computer.dir / ".env").read_bytes()

    (computer.fake / "up-fails").unlink()
    computer.set("volume")
    result = computer.install()
    assert result.returncode == 0, result.stderr
    assert (computer.dir / ".env").read_bytes() == before
    assert "http://localhost:8080" in result.stdout


@pytest.mark.parametrize(
    ("first", "repeat", "named"),
    [
        (["--local", "--port", "80"], ["--port", "8080"], "MFB_PORT=8080"),
        (["--local", "--port", "80"], ["--port", "8000"], "MFB_PORT=8000"),
        (["--network"], ["--local"], "MFB_BIND=127.0.0.1"),
        (["--local"], ["--network"], "MFB_ALLOWED_HOSTS"),
        (["--local"], ["--network", "--port", "81"], "computer and MFB_PORT=81"),
    ],
)
def test_repeat_with_other_options_stops_and_names_the_settings(
    computer: Computer, first: list[str], repeat: list[str], named: str
):
    computer.set("up-fails")
    computer.install(*first)
    before = (computer.dir / ".env").read_bytes()
    log = computer.log()

    result = computer.install(*repeat)

    assert result.returncode == 1
    assert named in result.stderr
    assert (computer.dir / ".env").read_bytes() == before
    assert " up -d" not in computer.log().removeprefix(log)
    (computer.fake / "up-fails").unlink()
    assert computer.install(*first).returncode == 0, "the same options are no conflict"


def test_failed_download_leaves_nothing_half_done(computer: Computer):
    computer.set("offline")
    result = computer.install("--local")
    assert result.returncode == 1
    assert "could not download compose.yaml" in result.stderr
    assert list(computer.dir.iterdir()) == []
    (computer.fake / "offline").unlink()
    assert computer.install("--local").returncode == 0


def test_app_that_does_not_answer_is_reported(computer: Computer):
    computer.set("sick")
    result = computer.install("--local")
    assert result.returncode == 1
    assert "podman compose logs web" in result.stderr
    assert "is running" not in result.stdout


OLD_COMPOSE = "# compose of 1.1.0\n"
OLD_SETTINGS = f"""# my own comment
MFB_IMAGE={OLD_IMAGE}
MFB_SECRET_KEY=my&secret|key\\1
MFB_BIND=0.0.0.0
MFB_ALLOWED_HOSTS=bank.example
MFB_SETUP_CODE=
MFB_DEBUG=0
MFB_PORT=8080
"""


def install_old_version(computer: Computer) -> Computer:
    """Version 1.1.0 runs. Its .env has no TZ, as if that variable were new."""
    computer.dir.mkdir()
    (computer.dir / ".env").write_text(OLD_SETTINGS)
    (computer.dir / "compose.yaml").write_text(OLD_COMPOSE)
    (computer.fake / "old-compose.yaml").write_text(OLD_COMPOSE)
    computer.set("volume")
    return computer


@pytest.fixture
def installed(computer: Computer) -> Computer:
    return install_old_version(computer)


def assert_not_updated(computer: Computer) -> None:
    assert (computer.dir / ".env").read_text() == OLD_SETTINGS
    assert (computer.dir / "compose.yaml").read_text() == OLD_COMPOSE
    assert not re.search(r" (down|up -d)", computer.log())
    assert not list(computer.dir.glob(".install.*"))


def assert_updated(computer: Computer) -> None:
    new = (computer.dir / ".env").read_text()
    assert new.startswith(OLD_SETTINGS.replace(OLD_IMAGE, IMAGE))
    added = new.removeprefix(OLD_SETTINGS.replace(OLD_IMAGE, IMAGE))
    assert re.findall(r"^[A-Z_]+=.*", added, re.MULTILINE) == ["TZ=Europe/Prague"]
    assert "# Time zone of your family" in added
    assert (computer.dir / "compose.yaml").read_bytes() == (DEPLOY / "compose.yaml").read_bytes()
    assert (computer.dir / ".env.old").read_text() == OLD_SETTINGS
    assert (computer.dir / "compose.yaml.old").read_text() == OLD_COMPOSE
    copy = computer.dir / "before-update.sqlite3"
    assert copy.read_text() == BANK + "\n"
    for private in (copy, computer.dir / ".env", computer.dir / ".env.old"):
        assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert not list(computer.dir.glob(".install.*"))


def test_updates_an_older_version(installed: Computer):
    result = installed.install("--update")
    assert result.returncode == 0, result.stderr
    assert_updated(installed)
    assert "TZ=Europe/Prague" in result.stdout
    assert f"My First Bank {VERSION} is running" in result.stdout
    assert "http://localhost:8080" in result.stdout
    assert "Setup code" not in result.stdout
    assert f"version {VERSION}" in status_file(installed)
    # Downloaded and copied while the old version still runs, and stopped with its own settings.
    log = installed.log()
    order = [f"pull {IMAGE}", "/srv/backup.sh", " down", " up -d", "/healthz"]
    assert [log.index(step) for step in order] == sorted(log.index(step) for step in order)
    assert (installed.fake / "downed").read_text() == f"MFB_IMAGE={OLD_IMAGE}\n"
    assert not re.search(r"down .*-v|volume rm", log)
    # What podman prints about the old container stands between its own two lines.
    assert (
        "Copying the database...\nStopping the old version...\nmfb_web_1\n"
        "The old version is stopped.\nStarting the app...\n"
    ) in result.stdout


@pytest.mark.parametrize(("answer", "updated"), [("\n", True), ("x\nn\n", False)])
def test_asks_before_an_update(installed: Computer, answer: str, updated: bool):
    result, asked = install_in_a_terminal(installed, answer)
    assert result.returncode == 0, result.stderr
    assert f"Version {OLD} is installed. This updates it to {VERSION}." in asked
    assert "Start the app again after a reboot?" not in asked
    if updated:
        assert_updated(installed)
    else:
        assert_not_updated(installed)


def test_update_without_a_terminal_needs_the_option(installed: Computer):
    result = installed.install()
    assert result.returncode == 1
    assert "add --update" in result.stderr
    assert_not_updated(installed)


def test_new_first_number_is_confirmed_in_a_terminal(installed: Computer):
    installed.script = installed.script.replace(IMAGE, IMAGE.replace(VERSION, "2.0.0"))
    result = installed.install("--update")
    assert result.returncode == 1
    assert "step by hand" in result.stderr

    result, asked = install_in_a_terminal(installed, "\n", "--update")
    assert result.returncode == 0
    assert "STEP BY HAND" in asked
    assert_not_updated(installed)


@pytest.mark.parametrize(
    ("image", "message"),
    [
        ("mfb:local", "does not name a released version"),
        (OLD_IMAGE.replace(OLD, "1.10.0"), "version 1.10.0 is installed"),
        (OLD_IMAGE.replace(OLD, VERSION), "another image of the same version"),
    ],
)
def test_other_versions_are_not_updated(installed: Computer, image: str, message: str):
    env = installed.dir / ".env"
    env.write_text(OLD_SETTINGS.replace(OLD_IMAGE, image))
    before = env.read_text()
    result = installed.install("--update")
    assert result.returncode == 1
    assert message in result.stderr
    assert env.read_text() == before
    assert " down" not in installed.log()


def test_linked_settings_are_not_updated(installed: Computer):
    (installed.dir / ".env").rename(installed.home / "env")
    (installed.dir / ".env").symlink_to(installed.home / "env")
    result = installed.install("--update")
    assert result.returncode == 1
    assert "is a link" in result.stderr
    assert_not_updated(installed)


def test_changed_compose_file_stops_the_update_and_shows_the_change(installed: Computer):
    changed = OLD_COMPOSE + "# my change\n"
    (installed.dir / "compose.yaml").write_text(changed)
    result = installed.install("--update")
    assert result.returncode == 1
    assert "> # my change" in result.stderr
    assert (installed.dir / "compose.yaml").read_text() == changed
    assert (installed.dir / ".env").read_text() == OLD_SETTINGS
    assert " down" not in installed.log()


def test_new_setting_without_a_default_stops_the_update(installed: Computer):
    env = installed.dir / ".env"
    settings = OLD_SETTINGS.replace("MFB_SECRET_KEY", "OTHER_KEY")
    env.write_text(settings)
    result = installed.install("--update")
    assert result.returncode == 1
    assert "run this again: MFB_SECRET_KEY." in result.stderr
    assert env.read_text() == settings
    assert " down" not in installed.log()


@pytest.mark.parametrize("state", ["offline", "no-image", "no-copy"])
def test_problem_before_the_old_version_stops_changes_nothing(installed: Computer, state: str):
    installed.set(state)
    installed.set("stopped")
    assert installed.install("--update").returncode == 1
    assert_not_updated(installed)


def test_update_needs_the_bank_in_the_same_engine(installed: Computer):
    (installed.fake / "volume").unlink()
    result = installed.install("--update")
    assert result.returncode == 1
    assert "no volume mfb-data" in result.stderr
    assert_not_updated(installed)


def test_app_that_does_not_run_is_updated_too(installed: Computer):
    installed.set("stopped")
    assert installed.install("--update").returncode == 0
    assert_updated(installed)


@pytest.mark.parametrize("stopped", [False, True])
def test_damaged_copy_of_the_database_stops_the_update(installed: Computer, stopped: bool):
    installed.env["BANK"] = "0123456789ab\nSQLite format 3"
    if stopped:
        installed.set("stopped")
    (installed.dir / "before-update.sqlite3").write_text("a good copy")
    result = installed.install("--update")
    assert result.returncode == 1
    assert "is damaged" in result.stderr
    assert (installed.dir / "before-update.sqlite3").read_text() == "a good copy"
    assert_not_updated(installed)


def test_repeat_after_a_failed_start_of_the_new_version(installed: Computer):
    installed.set("up-fails")
    result = installed.install("--update")
    assert result.returncode == 1
    assert "#go-back-to-the-previous-version" in result.stderr
    (installed.fake / "up-fails").unlink()
    assert installed.install().returncode == 0
    assert_updated(installed)


def test_repeat_after_every_possible_interruption_finishes_the_update(tmp_path: Path):
    """Each program that the update calls is killed once; then the update runs again."""

    def make(name: str) -> Computer:
        (tmp_path / name).mkdir()
        computer = install_old_version(Computer(tmp_path / name))
        for tool in ("mv", "cp", "sed", "podman", "curl"):
            real = computer.bin / tool
            real.rename(computer.bin / f"real-{tool}")
            (computer.bin / tool).write_text(
                "#!/bin/sh\n"
                'echo >>"$FAKE/calls"\n'
                '[ "$(real-sed -n "$=" "$FAKE/calls")" != "${STOP_AT-}" ] || kill -9 $PPID\n'
                f'exec real-{tool} "$@"\n'
            )
            (computer.bin / tool).chmod(0o755)
        return computer

    whole = make("whole")
    assert whole.install("--update").returncode == 0
    calls = len((whole.fake / "calls").read_text())
    assert calls > 20
    killed = 0
    for stop in range(1, calls + 1):
        computer = make(str(stop))
        computer.env["STOP_AT"] = str(stop)
        killed += computer.install("--update").returncode == -signal.SIGKILL
        del computer.env["STOP_AT"]
        result = computer.install("--update")
        assert result.returncode == 0, (stop, result.stderr)
        assert_updated(computer)
    assert killed > 10, "the script itself, not only a part of a pipe"


@pytest.mark.parametrize("dangling", [False, True])
def test_another_compose_file_is_never_overwritten(computer: Computer, dangling: bool):
    computer.dir.mkdir()
    file = computer.dir / "compose.yaml"
    if dangling:
        file.symlink_to("missing.yaml")
    else:
        file.write_text("name: mine\n")
    result = computer.install("--local")
    assert result.returncode == 1
    assert "left alone" in result.stderr
    assert file.is_symlink() if dangling else file.read_text() == "name: mine\n"
    assert [path.name for path in computer.dir.iterdir()] == ["compose.yaml"]


def test_broken_download_of_the_script_runs_nothing(computer: Computer):
    lines = computer.script.splitlines(keepends=True)
    assert lines[-1] == 'main "$@"\n'
    for end in range(10, len(lines), 10):
        computer.script = "".join(lines[:end])
        computer.install("--local")
    computer.script = "".join(lines[:-1])
    computer.install("--local")
    assert computer.log() == ""
    assert_nothing_changed(computer)


def test_script_of_the_repository_has_no_version_and_refuses_to_run(computer: Computer):
    computer.script = (DEPLOY / "install.sh").read_text(encoding="utf-8")
    result = computer.install("--local")
    assert result.returncode == 1
    assert "releases/latest" in result.stderr
    assert_nothing_changed(computer)
