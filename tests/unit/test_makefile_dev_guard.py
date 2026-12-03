"""Tests for the Makefile's guard on the dev-stack targets.

Dev, test and prod are all started from one checkout directory, so they share
one compose project name: `make dev-up` on the prod host would reconcile the
live prod containers against the dev config, and `make dev-down` would remove
them. These tests run the real Makefile with a stand-in `docker` on PATH that
records how it was called, so what is under test is make's decision to run
compose — not compose.
"""

import os
import subprocess
from pathlib import Path

import pytest

MAKEFILE = Path(__file__).resolve().parents[2] / "Makefile"

DEV_COMPOSE = "compose -f docker-compose.yml -f docker-compose.override.yml"

# Every dev target that starts or stops containers, with the compose call it makes.
GUARDED_TARGETS = {
    "dev": f"{DEV_COMPOSE} up",
    "dev-up": f"{DEV_COMPOSE} up -d",
    "dev-down": f"{DEV_COMPOSE} down",
}


class Host:
    """A working directory standing in for a host's checkout: its .env plus a
    `docker` that records its arguments instead of running anything."""

    def __init__(self, tmp_path: Path) -> None:
        self.dir = tmp_path
        self.calls_file = tmp_path / "docker-calls"
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        fake_docker = bin_dir / "docker"
        fake_docker.write_text(f'#!/bin/sh\necho "$*" >> "{self.calls_file}"\n')
        fake_docker.chmod(0o755)
        # Drop make's own variables so a suite launched from `make pytest` doesn't
        # hand the child make a parent's flags or jobserver.
        inherited = {
            key: value
            for key, value in os.environ.items()
            if key not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL"}
        }
        self.env = {**inherited, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    def write_env(self, content: str) -> None:
        (self.dir / ".env").write_text(content)

    def make(self, target: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["make", "--no-print-directory", "-f", str(MAKEFILE), target],
            cwd=self.dir,
            env=self.env,
            capture_output=True,
            text=True,
        )

    def docker_calls(self) -> list[str]:
        if not self.calls_file.exists():
            return []
        return self.calls_file.read_text().splitlines()


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


@pytest.mark.parametrize("target", GUARDED_TARGETS)
def test_dev_targets_refuse_a_production_env(host: Host, target: str) -> None:
    host.write_env("ENVIRONMENT=production\nNGINX_HOST=e-shuushuu.net\n")

    result = host.make(target)

    assert result.returncode != 0
    assert "ERROR: .env is not a dev config" in result.stdout
    assert host.docker_calls() == []


# Every spelling compose's dotenv parser reads as production or staging. Case
# is not varied: app/config.py's pattern is case-sensitive, so a .env with
# ENVIRONMENT=Production cannot run a prod stack in the first place.
@pytest.mark.parametrize(
    "environment_line",
    [
        "ENVIRONMENT=staging",
        'ENVIRONMENT="production"',
        "ENVIRONMENT='production'",
        "ENVIRONMENT = production",
        "export ENVIRONMENT=production",
        "  ENVIRONMENT=production",
    ],
)
def test_dev_up_refuses_any_non_dev_environment(host: Host, environment_line: str) -> None:
    host.write_env(f"{environment_line}\n")

    result = host.make("dev-up")

    assert result.returncode != 0
    assert "ERROR: .env is not a dev config" in result.stdout
    assert host.docker_calls() == []


@pytest.mark.parametrize(("target", "compose_call"), GUARDED_TARGETS.items())
def test_dev_targets_run_on_a_dev_env(host: Host, target: str, compose_call: str) -> None:
    host.write_env("ENVIRONMENT=development\n")

    result = host.make(target)

    assert result.returncode == 0, result.stdout + result.stderr
    assert host.docker_calls() == [compose_call]


@pytest.mark.parametrize(
    "env_content",
    ["DEBUG=true\n", "# ENVIRONMENT=production\n", None],
    ids=["unset", "commented-out", "no-env-file"],
)
def test_dev_up_runs_when_environment_is_left_to_the_default(
    host: Host, env_content: str | None
) -> None:
    # app/config.py defaults ENVIRONMENT to development, so a dev .env may omit it.
    if env_content is not None:
        host.write_env(env_content)

    result = host.make("dev-up")

    assert result.returncode == 0, result.stdout + result.stderr
    assert host.docker_calls() == [GUARDED_TARGETS["dev-up"]]


@pytest.mark.parametrize("target", ["dev-ps", "dev-logs"])
def test_read_only_dev_targets_stay_unguarded(host: Host, target: str) -> None:
    host.write_env("ENVIRONMENT=production\n")

    result = host.make(target)

    assert result.returncode == 0, result.stdout + result.stderr
    assert len(host.docker_calls()) == 1
