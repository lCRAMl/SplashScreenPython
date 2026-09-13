import sys
import types
from pathlib import Path

from qt_splash import app_base_dir, resource_path


def test_absolute_path_is_unchanged(tmp_path):
    assert resource_path(tmp_path / "a.webp") == tmp_path / "a.webp"


def test_relative_path_uses_main_script_folder(monkeypatch, tmp_path):
    main = types.ModuleType("__main__")
    main.__file__ = str(tmp_path / "app" / "main.py")
    monkeypatch.setitem(sys.modules, "__main__", main)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)

    assert app_base_dir() == (tmp_path / "app").resolve()
    assert resource_path("assets/splash.webp") == (tmp_path / "app").resolve() / "assets" / "splash.webp"


def test_pyinstaller_bundle_uses_meipass(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resource_path("assets/x.png") == Path(tmp_path) / "assets" / "x.png"


def test_other_frozen_builds_use_executable_folder(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app.exe"))
    assert app_base_dir() == tmp_path.resolve()
