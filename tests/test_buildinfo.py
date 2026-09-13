import importlib.util
import shutil
import subprocess

import pytest

from qt_splash import SplashLink
from qt_splash.buildinfo import GitInfo, detect, load, normalize_remote_url, write_module


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("git@github.com:lCRAMl/SplashScreenPython.git", "https://github.com/lCRAMl/SplashScreenPython"),
        ("https://github.com/lCRAMl/SplashScreenPython.git", "https://github.com/lCRAMl/SplashScreenPython"),
        ("https://user:token@github.com/a/b.git", "https://github.com/a/b"),
        ("ssh://git@gitlab.example.com:2222/group/sub/repo.git", "https://gitlab.example.com/group/sub/repo"),
        ("https://git.example.com:8443/a/b/", "https://git.example.com:8443/a/b"),
        (r"C:\Code\repo", None),
        ("/home/me/repo.git", None),
        ("https://github.com/", None),
    ],
)
def test_normalize_remote_url(remote, expected):
    assert normalize_remote_url(remote) == expected


def _info(**overrides) -> GitInfo:
    values = dict(
        commit="665907e671f5224926889c7b1c3c2ce649a8eb69",
        short="665907e",
        describe="665907e",
        dirty=False,
        pushed=True,
        remote_url="https://github.com/lCRAMl/App",
    )
    values.update(overrides)
    return GitInfo(**values)


@pytest.mark.parametrize(
    ("remote", "segment"),
    [
        ("https://github.com/a/b", "/commit/"),
        ("https://gitlab.com/a/b", "/-/commit/"),
        ("https://bitbucket.org/a/b", "/commits/"),
    ],
)
def test_commit_url_per_host(remote, segment):
    info = _info(remote_url=remote)
    assert info.commit_url == f"{remote}{segment}{info.commit}"


def test_to_link_marks_dirty_builds():
    link = _info(dirty=True).to_link()
    assert link == SplashLink("Commit 665907e (dirty)", _info().commit_url)


def test_to_link_without_remote_is_none():
    assert _info(remote_url=None).to_link() is None


def _import_file(path):
    spec = importlib.util.spec_from_file_location("generated_build_info", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_write_module_roundtrip(tmp_path):
    module = _import_file(write_module(_info(), tmp_path / "pkg" / "_build_info.py"))
    assert module.COMMIT_URL == _info().commit_url
    restored = GitInfo.from_module(module)
    assert restored is not None
    assert restored.commit == _info().commit
    assert restored.build_time


def test_write_module_without_git(tmp_path):
    module = _import_file(write_module(None, tmp_path / "_build_info.py"))
    assert module.COMMIT is None
    assert GitInfo.from_module(module) is None


def test_load_missing_module_returns_none():
    assert load("gibt_es_nicht._build_info") is None
    assert load(None) is None


def test_load_prefers_generated_module_when_frozen(monkeypatch, tmp_path):
    module = _import_file(write_module(_info(), tmp_path / "_build_info.py"))
    monkeypatch.setattr("sys.frozen", True, raising=False)
    # repo_dir wird in der gebündelten EXE ignoriert
    assert load(module, repo_dir=tmp_path).commit == _info().commit


@pytest.mark.skipif(shutil.which("git") is None, reason="git nicht installiert")
def test_detect_in_fresh_repository(tmp_path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    git("remote", "add", "origin", "git@github.com:someone/app.git")
    (tmp_path / "a.txt").write_text("1")
    git("add", "a.txt")
    git("commit", "-qm", "init")

    info = detect(tmp_path)
    assert info is not None
    assert info.dirty is False
    assert info.pushed is False
    assert info.commit_url == f"https://github.com/someone/app/commit/{info.commit}"

    (tmp_path / "a.txt").write_text("2")
    assert detect(tmp_path).dirty is True


def test_detect_outside_repository(tmp_path):
    assert detect(tmp_path) is None
