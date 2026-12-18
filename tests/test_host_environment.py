"""Exercise builder and disconnected compute jobs without a package index."""
from pathlib import Path
import subprocess
import tomllib
import zipfile

import pytest

from project_invest.services import host_environment as deps, host_updates, releases


def test_project_profiles():
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    cpu, cuda = (deps.requirements(project, gpu) for gpu in (False, True))
    assert cpu == sorted(project["dependencies"])
    assert set(cuda) - set(cpu) == set(project["optional-dependencies"]["gpu"])


@pytest.mark.parametrize("spec", ["--target=x", "https://host/file.whl", "lib @ file:///tmp/pkg", "pkg\n--index-url"])
def test_reject_pip_arguments_before_install(spec):
    with pytest.raises(deps.EnvironmentFailure, match="registry"):
        deps.requirements({"requires-python": ">=3.11", "dependencies": [spec]}, False)
    with pytest.raises(deps.EnvironmentFailure, match="Python"):
        deps.requirements({"requires-python": ">=9.0", "dependencies": ["lib"]}, False)


def test_offline_wheel_install_and_failed_upgrade_preserve_working_env(tmp_path, monkeypatch):
    # Real venv, installer, installed-version probe and interpreter. All wheels are local.
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    dist = "invest_probe-1.0.dist-info/"
    with zipfile.ZipFile(wheels / "invest_probe-1.0-py3-none-any.whl", "w") as archive:
        archive.writestr("invest_probe.py", "version = 1\n")
        archive.writestr(dist + "METADATA", "Metadata-Version: 2.1\nName: invest-probe\nVersion: 1.0\n")
        archive.writestr(dist + "WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr(dist + "RECORD", "")
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_FIND_LINKS", str(wheels))
    options = dict(gpu=False, root=tmp_path / "envs")
    base = {"requires-python": ">=3.11", "dependencies": ["invest-probe==1.0"]}
    new = dict(base, dependencies=["invest-probe==2.0"])
    with pytest.raises(deps.EnvironmentFailure, match="shared environment unavailable"):
        deps.environment(base, shared=True, **options)
    assert not options["root"].exists()
    python = deps.environment(base, shared=False, **options)
    with pytest.raises(deps.EnvironmentFailure, match="wheel installation"):
        deps.environment(new, shared=False, **options)
    with pytest.raises(deps.EnvironmentFailure, match="shared environment unavailable"):
        deps.environment(new, shared=True, **options)
    assert deps.environment(base, shared=True, **options) == python
    assert len(list(options["root"].glob("*/.ready"))) == 1
    subprocess.run([str(python), "-I", "-c", "import invest_probe;assert invest_probe.version == 1"], check=True)


def test_failed_dependency_build_does_not_publish_shared_revision(monkeypatch):
    current, tip = "a"*40, "b"*40
    commands = []
    def git(*args):
        commands.append(args)
        return (tip + "\trefs/heads/main" if args[0] == "ls-remote" else tip).encode()
    monkeypatch.setenv("INVEST_MANAGED_DEPS", "build")
    monkeypatch.setattr(releases, "git", git)
    monkeypatch.setattr(releases, "checkout", lambda: current)
    monkeypatch.setattr(releases, "ci_passed", lambda sha: True)
    monkeypatch.setattr(releases, "descendant", lambda *args: True)
    def fail(sha):
        assert sha == tip
        raise releases.UpdateError("missing wheels")
    monkeypatch.setattr(releases, "release_python", fail)
    with pytest.raises(releases.UpdateError, match="missing wheels"):
        releases.sync(current, confirm_current=True)
    assert not any(cmd[0] == "update-ref" for cmd in commands)


def test_shared_stage_uses_selected_python_and_staged_source(tmp_path, monkeypatch):
    sha = "d"*40
    python = tmp_path / "bin/python"
    monkeypatch.setenv("INVEST_MANAGED_DEPS", "shared")
    monkeypatch.setenv("INVEST_HOST_GPU", "1")
    monkeypatch.setenv("PYTHONPATH", "old-checkout")
    monkeypatch.setattr(host_updates, "release_python", lambda rev: python)
    def stage(rev, directory, **kwargs):
        assert kwargs["python"] == python and rev == sha
        return directory / "src"
    monkeypatch.setattr(host_updates, "stage", stage)
    release = host_updates.prepare(sha)
    try:
        assert release.python == str(python)
        env = releases.child_env(release.source, tmp_path, sha)
        assert env["PYTHONPATH"] == str(release.source)
    finally:
        release.close()
