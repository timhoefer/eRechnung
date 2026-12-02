"""Check build-host compatibility without compiling or accessing Apple services."""
import os
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "posix", reason="macOS build preflight requires a POSIX shell")


@pytest.fixture
def run_build(tmp_path):
    script = tmp_path / "build_macos.sh"
    script.write_bytes((Path(__file__).resolve().parents[1] / script.name).read_bytes())
    commands = tmp_path / "bin"
    commands.mkdir()
    for name, body in {
        "uname": 'printf "%s\\n" "$TEST_KERNEL"',
        "sw_vers": 'printf "%s\\n" "$TEST_MACOS_VERSION"; exit "$TEST_VERSION_EXIT"',
    }.items():
        command = commands / name
        command.write_text(f"#!/bin/sh\n{body}\n")
        command.chmod(0o755)

    def run(version, *, kernel="Darwin", version_exit=0):
        # No build dependencies: supported hosts must reach the dependency check,
        # unsupported hosts must fail earlier. Neither path can start a build.
        result = subprocess.run(
            ["/bin/bash", str(script)],
            env={
                "PATH": f"{commands}:/usr/bin:/bin",
                "TEST_KERNEL": kernel,
                "TEST_MACOS_VERSION": version,
                "TEST_VERSION_EXIT": str(version_exit),
            },
            capture_output=True, text=True, timeout=5,
        )
        assert result.returncode == 1
        assert not (tmp_path / "dist").exists()
        return result

    return run


@pytest.mark.parametrize("version", ["10.15.7", "12.7.6", "13.7.8"])
def test_older_macos_stops_before_build_dependencies(run_build, version):
    result = run_build(version)
    assert "macOS 14 oder neuer" in result.stderr
    assert f"erkannt: {version}" in result.stderr
    assert "Build-Abhängigkeiten" not in result.stdout


@pytest.mark.parametrize("version", ["14.0", "14.7.2", "15.2", "26.0"])
def test_supported_macos_reaches_dependency_check(run_build, version):
    result = run_build(version)
    assert "Build-Abhängigkeiten fehlen" in result.stdout
    assert result.stderr == ""


def test_non_macos_stops_before_build_dependencies(run_build):
    result = run_build("", kernel="Linux")
    assert "macOS 14 oder neuer" in result.stderr
    assert "Build-Abhängigkeiten" not in result.stdout


@pytest.mark.parametrize("version,version_exit", [("", 0), ("unknown", 0), ("14.0", 1)])
def test_unreadable_macos_version_stops_before_build_dependencies(run_build, version, version_exit):
    result = run_build(version, version_exit=version_exit)
    assert "macOS 14 oder neuer" in result.stderr
    assert "Build-Abhängigkeiten" not in result.stdout
