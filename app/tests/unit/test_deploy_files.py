"""Static checks for the container files (issue #7). No Docker daemon needed."""

import re
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEPLOY = REPO_ROOT / "deploy"


def _read(path: Path) -> str:
    assert path.is_file(), f"missing {path.relative_to(REPO_ROOT)}: create it as the issue requires"
    return path.read_text(encoding="utf-8")


def _dockerfile() -> str:
    return _read(DEPLOY / "Dockerfile")


def test_every_base_image_is_pinned_by_digest():
    froms = re.findall(r"^FROM\s+(\S+)", _dockerfile(), flags=re.MULTILINE)
    assert froms, "Dockerfile has no FROM line"
    for image in froms:
        assert re.fullmatch(r"python:3\.13-slim@sha256:[0-9a-f]{64}", image), (
            f"base image {image!r} must be python:3.13-slim pinned with @sha256:<digest>"
        )


def test_runs_as_fixed_non_root_uid():
    users = re.findall(r"^USER\s+(\S+)", _dockerfile(), flags=re.MULTILINE)
    assert users, "Dockerfile must set USER as the final runtime user"
    assert users[-1].isdigit(), f"final USER must be a numeric UID, got {users[-1]!r}"
    assert int(users[-1]) != 0, "final USER must not be root"


def test_exposes_port_8000_and_uses_data_volume():
    text = _dockerfile()
    assert re.search(r"^EXPOSE\s+8000\s*$", text, flags=re.MULTILINE)
    assert "MFB_DB_PATH=/data/db.sqlite3" in text
    assert re.search(r"^VOLUME\s+\[?\"?/data", text, flags=re.MULTILINE)


def test_no_secret_is_baked_into_the_image():
    text = _dockerfile()
    assert not re.search(r"^(ARG|ENV)\s+.*MFB_SECRET_KEY", text, flags=re.MULTILINE), (
        "MFB_SECRET_KEY must come from the runtime environment only"
    )


def test_image_knows_the_commit_it_was_built_from():
    stage = _dockerfile().split(" AS runtime")[1]
    argument = stage.index('ARG MFB_COMMIT=""')
    assert "ENV MFB_COMMIT=$MFB_COMMIT" in stage
    # After everything that is copied or run, so that a new commit keeps the cached layers.
    assert not re.search(r"^(RUN|COPY)\s", stage[argument:], flags=re.MULTILINE)


def test_healthcheck_is_in_compose_and_uses_stdlib_not_curl():
    # Podman builds OCI images by default, which drop a Dockerfile HEALTHCHECK.
    assert not re.search(r"^HEALTHCHECK\s", _dockerfile(), flags=re.MULTILINE)
    text = _read(DEPLOY / "compose.yaml")
    assert re.search(r"^\s+healthcheck:\s*$", text, flags=re.MULTILINE), "missing healthcheck"
    assert "/healthz" in text
    assert "urllib" in text
    assert "curl" not in text.split("healthcheck:")[1]


def test_compose_restarts_after_reboot_under_podman():
    # podman-restart.service only picks up restart-policy=always on some versions.
    text = _read(DEPLOY / "compose.yaml")
    assert re.search(r"^\s+restart: always\s*$", text, flags=re.MULTILINE)


def test_tim_021_one_worker_with_four_threads():
    cmd_lines = [line for line in _dockerfile().splitlines() if line.startswith("CMD [")]
    assert len(cmd_lines) == 1, "Dockerfile needs exactly one CMD in exec form"
    argv = re.findall(r'"([^"]*)"', cmd_lines[0])
    assert argv[0] == "gunicorn"
    assert argv[argv.index("--workers") + 1] == "1"
    assert argv[argv.index("--threads") + 1] == "4"
    # A second worker would run a second tick, and with --preload the tick thread would start
    # in the master process and not exist in the worker (TIM-021).
    assert "--preload" not in argv
    assert argv[-1] == "mfb.wsgi:application"


def test_gunicorn_opens_no_control_socket():
    # Its default path is in the home directory, which the user of the image does not have, so
    # every start would log an error (#209).
    cmd = next(line for line in _dockerfile().splitlines() if line.startswith("CMD ["))
    assert '"--no-control-socket"' in cmd


def test_entrypoint_migrates_before_the_server_starts():
    assert re.search(r'^ENTRYPOINT \["/srv/entrypoint\.sh"\]$', _dockerfile(), flags=re.MULTILINE)
    script = _read(DEPLOY / "entrypoint.sh")
    assert "set -e" in script
    assert script.index("manage.py prepare_database") < script.index('exec "$@"')


def test_dependencies_installed_from_lockfile_without_dev_group():
    text = _dockerfile()
    assert "uv sync --locked --no-dev" in text


def test_nfr_1_1_static_files_are_collected_in_the_builder_stage():
    builder, runtime = _dockerfile().split(" AS builder")[1].split(" AS runtime")
    assert "manage.py collectstatic --noinput" in builder
    assert "collectstatic" not in runtime
    assert "/static/web/app.css" in _read(REPO_ROOT / "tools" / "container_smoke.sh")


def test_dockerignore_excludes_repo_and_build_noise():
    lines = {
        line.strip()
        for line in _read(REPO_ROOT / ".dockerignore").splitlines()
        if line.strip() and not line.startswith("#")
    }
    for pattern in (".git", "web-spec", "docs", "app/var", "app/staticfiles", ".venv"):
        assert any(line.rstrip("/") == pattern for line in lines), (
            f".dockerignore must exclude {pattern!r}"
        )


def test_compose_has_one_service_with_volume_and_env_file():
    text = _read(DEPLOY / "compose.yaml")
    assert text.count("image:") + text.count("build:") >= 1
    assert "env_file" in text
    assert "/data" in text


def test_compose_port_bind_address_is_configurable():
    text = _read(DEPLOY / "compose.yaml")
    assert '"${MFB_BIND:-127.0.0.1}:${MFB_PORT:-8000}:8000"' in text


def test_env_example_lists_variables_without_values():
    lines = _read(DEPLOY / "env.example").splitlines()
    assignments = {
        line.split("=", 1)[0]: line.split("=", 1)[1]
        for line in lines
        if "=" in line and not line.lstrip().startswith("#")
    }
    assert assignments.get("MFB_SECRET_KEY") == ""
    assert assignments.get("MFB_ALLOWED_HOSTS") == ""
    assert assignments.get("MFB_SETUP_CODE") == ""
    assert assignments.get("MFB_DEBUG") == "0"


def test_runtime_dependencies_are_the_approved_ones():
    pyproject = tomllib.loads(_read(REPO_ROOT / "app" / "pyproject.toml"))
    deps = pyproject["project"]["dependencies"]
    names = sorted(re.split(r"[<>=!~\[ ]", dep, maxsplit=1)[0] for dep in deps)
    assert names == ["argon2-cffi", "django", "gunicorn", "whitenoise"]


def test_make_ci_runs_container_smoke():
    makefile = _read(REPO_ROOT / "Makefile")
    assert re.search(r"^container-smoke:.*##", makefile, flags=re.MULTILINE)
    assert re.search(r"^ci:.*\bcontainer-smoke\b", makefile, flags=re.MULTILINE)


def test_podman_is_preferred_over_docker():
    makefile = _read(REPO_ROOT / "Makefile")
    assert re.search(
        r"^CONTAINER \?= .*command -v podman.*echo podman.*echo docker", makefile, re.M
    )


def test_ci_smoke_tests_both_engines():
    ci = _read(REPO_ROOT / ".github" / "workflows" / "ci.yaml")
    assert re.search(r"engine: \[podman, docker\]", ci)
    assert "make container-smoke CONTAINER=" in ci


def test_compose_commands_run_from_the_deploy_directory():
    # podman-compose 1.3.0 cannot open a relative -f path that points into a subdirectory.
    header = _read(DEPLOY / "compose.yaml").split("services:")[0]
    assert "-f deploy/compose.yaml" not in header
    assert "cd deploy" in header
    assert "-f deploy/compose.yaml" not in _read(REPO_ROOT / "tools" / "container_smoke.sh")


def test_podman_restart_service_is_documented_as_optional():
    lines = _read(DEPLOY / "compose.yaml").split("services:")[0].splitlines()
    index = next(i for i, line in enumerate(lines) if "podman-restart.service" in line)
    assert "Optional" in " ".join(lines[max(index - 2, 0) : index + 1])


def test_dependabot_renews_the_base_image_digest_weekly():
    # Python and Debian security fixes reach the Pi only if Dependabot opens a PR (#197).
    text = _read(REPO_ROOT / ".github" / "dependabot.yaml")
    entries = text.split("  - package-ecosystem:")[1:]
    docker = [entry for entry in entries if entry.split("\n", 1)[0].strip() == "docker"]
    assert len(docker) == 1, "dependabot.yaml needs one docker ecosystem entry"
    entry = docker[0]
    assert re.search(r"^\s+directory: /deploy\s*$", entry, flags=re.MULTILINE)
    assert re.search(r"^\s+interval: weekly\s*$", entry, flags=re.MULTILINE)
    assert re.search(r"^\s+default-days: 7\s*$", entry, flags=re.MULTILINE)
    assert "dependency-name: python" in entry
    assert "version-update:semver-major" in entry
    assert "version-update:semver-minor" in entry


def test_both_from_lines_pin_the_same_digest():
    # Dependabot changes the digest in both FROM lines at once; they must match.
    digests = {
        image.split("@", 1)[1] for image in re.findall(r"^FROM\s+(\S+)", _dockerfile(), re.M)
    }
    assert len(digests) == 1, "both FROM lines must pin the same digest"


def _settings(path: Path) -> str:
    """The file without its comment lines."""
    return "\n".join(line for line in _read(path).splitlines() if not line.lstrip().startswith("#"))


def test_nfr_2_1_compose_runs_a_ready_image_and_builds_nothing():
    # With build: and a missing image, "up" would quietly build instead of download.
    text = _settings(DEPLOY / "compose.yaml")
    assert not re.search(r"^\s+build:", text, flags=re.MULTILINE)
    assert re.search(r"^\s+image: \$\{MFB_IMAGE:\?[^}]*env\.example[^}]*\}$", text, re.MULTILINE), (
        "the image must be required, with a message that points to env.example"
    )


def test_nfr_2_1_project_and_volume_names_do_not_depend_on_the_directory():
    # Otherwise the same file in another directory gets a new, empty volume.
    text = _settings(DEPLOY / "compose.yaml")
    assert re.search(r"^name: mfb$", text, flags=re.MULTILINE)
    assert re.search(
        r"^volumes:\n  mfb-data:\n    name: \$\{MFB_VOLUME:-mfb-data\}$", text, re.MULTILINE
    )


def test_nfr_2_1_compose_locks_the_container_down():
    text = _settings(DEPLOY / "compose.yaml")
    assert re.search(r"^    read_only: true$", text, flags=re.MULTILINE)
    assert re.search(r"^    cap_drop:\n      - ALL$", text, flags=re.MULTILINE)
    assert re.search(r"^    security_opt:\n      - no-new-privileges$", text, flags=re.MULTILINE)
    assert "cap_add" not in text
    assert "privileged:" not in text


def test_nfr_2_1_only_tmp_is_writable_in_memory_and_has_a_limit():
    text = _settings(DEPLOY / "compose.yaml")
    block = re.search(r"^    tmpfs:\n((?:      - .*\n)+)", text, flags=re.MULTILINE)
    assert block, "compose.yaml needs a tmpfs at /tmp"
    mounts = dict(line.strip(" -").split(":") for line in block[1].splitlines())
    options = mounts.pop("/tmp").split(",")  # noqa: S108 - a path in the container
    assert {"noexec", "nosuid", "nodev"} <= set(options)
    assert any(re.fullmatch(r"size=\d+m", option) for option in options)
    # Podman makes these writable in a read-only container, most of them without a limit.
    assert mounts == {"/run/lock": "ro", "/var/tmp": "ro", "/dev/shm": "ro"}  # noqa: S108 - as above


def test_compose_build_file_holds_only_the_build():
    assert _settings(DEPLOY / "compose.build.yaml").split() == [
        "services:",
        "web:",
        "build:",
        "context:",
        "..",
        "dockerfile:",
        "deploy/Dockerfile",
    ]


def test_env_example_has_an_empty_image_and_shows_its_form():
    text = _read(DEPLOY / "env.example")
    assert re.search(r"^MFB_IMAGE=$", text, flags=re.MULTILINE)
    assert "ghcr.io/tojaj/my-first-bank:1.2.3@sha256:" in text


def test_nfr_2_1_container_smoke_cannot_reach_the_real_bank():
    # The script ends with "down -v", which deletes the volume.
    script = _settings(REPO_ROOT / "tools" / "container_smoke.sh")
    assert re.search(r"\bMFB_VOLUME=mfb-smoke-data\b", script)
    assert re.search(r"^project=mfb-smoke$", script, flags=re.MULTILINE)
    # podman-compose 1.0.6 lets deploy/.env override the environment, unless another env file
    # is named.
    assert '--env-file "$env_file"' in script


def test_container_smoke_builds_unless_an_image_is_given():
    script = _settings(REPO_ROOT / "tools" / "container_smoke.sh")
    assert "MFB_SMOKE_IMAGE" in script
    assert "-f compose.build.yaml" in script
    assert "--build" in script
