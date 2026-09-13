"""Git-Informationen des Hauptprogramms für den Commit-Link im Splash.

Eine gebündelte EXE hat zur Laufzeit kein ``.git``. Deshalb schreibt das
Build-Skript des Hauptprogramms die Werte vorher in ein Python-Modul::

    python -m qt_splash.buildinfo mein_programm/_build_info.py

Zur Laufzeit liefert :func:`load` die Werte – beim Start aus dem Quellcode
live aus git, in der gebündelten EXE aus dem erzeugten Modul::

    from qt_splash.buildinfo import load
    try:
        from mein_programm import _build_info
    except ImportError:
        _build_info = None
    info = load(_build_info, repo_dir=Path(__file__).resolve().parent)
    link = info.to_link() if info else None

Das Modul braucht kein Qt; nur :meth:`GitInfo.to_link` importiert ``SplashLink``.
"""

from __future__ import annotations

import argparse
import importlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from .config import SplashLink

# user@host:pfad/zum/repo(.git) – der Host muss einen Punkt enthalten, damit
# Windows-Pfade wie C:\repo nicht als SSH-Adresse erkannt werden.
_SCP_REMOTE = re.compile(r"^(?:[^@/\\]+@)?(?P<host>[^:/\\]+\.[^:/\\]+):(?P<path>[^/\\].*)$")


def normalize_remote_url(remote: str) -> str | None:
    """Wandelt eine git-Remote-Adresse in eine https-Web-URL ohne Zugangsdaten um.

    ``git@github.com:user/repo.git`` → ``https://github.com/user/repo``.
    Lokale Pfade und unbekannte Formate ergeben ``None``.
    """
    remote = remote.strip()
    parts = urlsplit(remote)
    if parts.scheme in {"http", "https", "ssh", "git", "git+ssh"} and parts.hostname:
        host = parts.hostname
        if parts.scheme in {"http", "https"} and parts.port:
            host = f"{host}:{parts.port}"
        path = parts.path
    else:
        match = _SCP_REMOTE.match(remote)
        if match is None:
            return None
        host, path = match["host"], "/" + match["path"]
    path = path.rstrip("/").removesuffix(".git")
    if not path.strip("/"):
        return None
    return f"https://{host}{path}"


@dataclass(frozen=True)
class GitInfo:
    commit: str               # voller Hash
    short: str                # Kurz-Hash
    describe: str             # git describe --always --dirty --tags
    dirty: bool               # uncommittete Änderungen beim Build
    pushed: bool              # Commit liegt auf einem Remote-Branch (sonst 404 im Browser)
    remote_url: str | None    # https-Web-URL des Repos
    build_time: str | None = None  # ISO-8601 (UTC), nur in erzeugten Modulen

    @property
    def commit_url(self) -> str | None:
        """Web-URL des Commits für GitHub, GitLab, Gitea/Forgejo und Bitbucket."""
        if not self.remote_url:
            return None
        host = urlsplit(self.remote_url).netloc.lower()
        if "gitlab" in host:
            segment = "/-/commit/"
        elif "bitbucket" in host:
            segment = "/commits/"
        else:
            segment = "/commit/"
        return f"{self.remote_url}{segment}{self.commit}"

    def link_text(self, template: str = "Commit {short}") -> str:
        """Linktext; Platzhalter ``{short}``, ``{commit}``, ``{describe}``. Hängt „(dirty)“ an."""
        text = template.format(short=self.short, commit=self.commit, describe=self.describe)
        return f"{text} (dirty)" if self.dirty else text

    def to_link(self, template: str = "Commit {short}") -> SplashLink | None:
        """Fertiger :class:`~qt_splash.SplashLink`, oder ``None`` ohne bekannte Remote-URL."""
        from .config import SplashLink

        url = self.commit_url
        return SplashLink(self.link_text(template), url) if url else None

    @classmethod
    def from_module(cls, module: ModuleType) -> GitInfo | None:
        """Liest ein mit :func:`write_module` erzeugtes Modul."""
        commit = getattr(module, "COMMIT", None)
        if not commit:
            return None
        return cls(
            commit=commit,
            short=getattr(module, "COMMIT_SHORT", commit[:7]),
            describe=getattr(module, "DESCRIBE", commit[:7]),
            dirty=bool(getattr(module, "DIRTY", False)),
            pushed=bool(getattr(module, "PUSHED", False)),
            remote_url=getattr(module, "REMOTE_URL", None),
            build_time=getattr(module, "BUILD_TIME", None),
        )


def _git(repo_dir: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo_dir), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
        # Kein aufblitzendes Konsolenfenster, wenn eine GUI-Anwendung git aufruft
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout.strip()


def detect(repo_dir: str | os.PathLike[str] = ".") -> GitInfo | None:
    """Liest die Werte live aus git. ``None``, wenn git fehlt oder kein Repository vorliegt."""
    repo = Path(repo_dir)
    try:
        commit = _git(repo, "rev-parse", "HEAD")
        short = _git(repo, "rev-parse", "--short", "HEAD")
        describe = _git(repo, "describe", "--always", "--dirty", "--tags")
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        pushed = bool(_git(repo, "branch", "-r", "--contains", commit))
    except (OSError, subprocess.SubprocessError):
        pushed = False
    try:
        remote_url = normalize_remote_url(_git(repo, "remote", "get-url", "origin"))
    except (OSError, subprocess.SubprocessError):
        remote_url = None
    return GitInfo(commit, short, describe, describe.endswith("-dirty"), pushed, remote_url)


def write_module(info: GitInfo | None, path: str | os.PathLike[str]) -> Path:
    """Schreibt die Werte als Python-Modul. Ohne ``info`` sind alle Werte ``None``."""
    values = {
        "COMMIT": info.commit if info else None,
        "COMMIT_SHORT": info.short if info else None,
        "DESCRIBE": info.describe if info else None,
        "DIRTY": info.dirty if info else None,
        "PUSHED": info.pushed if info else None,
        "REMOTE_URL": info.remote_url if info else None,
        "COMMIT_URL": info.commit_url if info else None,
        "BUILD_TIME": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    content = ['"""Automatisch erzeugt von qt_splash.buildinfo – nicht von Hand bearbeiten."""', ""]
    content += [f"{name} = {value!r}" for name, value in values.items()]
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(content) + "\n", encoding="utf-8")
    return target


def load(
    build_module: ModuleType | str | None, repo_dir: str | os.PathLike[str] | None = None
) -> GitInfo | None:
    """Git-Infos der laufenden Anwendung.

    Aus dem Quellcode gestartet und ``repo_dir`` angegeben → live aus git (immer aktuell).
    Sonst, oder wenn git nicht verfügbar ist → aus dem beim Build erzeugten Modul.

    ``build_module`` am besten als statisch importiertes Modul übergeben: Einen
    Modulnamen als String importiert Python dynamisch, und PyInstaller bündelt
    solche Module nur mit ``--hidden-import``.
    """
    if repo_dir is not None and not getattr(sys, "frozen", False):
        info = detect(repo_dir)
        if info is not None:
            return info
    if isinstance(build_module, str):
        try:
            build_module = importlib.import_module(build_module)
        except ImportError:
            return None
    return GitInfo.from_module(build_module) if build_module is not None else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m qt_splash.buildinfo",
        description="Schreibt Commit, Remote-URL und Build-Zeit in ein Python-Modul.",
    )
    parser.add_argument("output", type=Path, help="Zieldatei, z. B. mein_programm/_build_info.py")
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Repository (Standard: aktueller Ordner)")
    parser.add_argument("--require-clean", action="store_true", help="Abbrechen bei uncommitteten Änderungen")
    parser.add_argument("--require-pushed", action="store_true", help="Abbrechen, wenn der Commit nicht gepusht ist")
    args = parser.parse_args(argv)

    info = detect(args.repo)
    if info is None:
        print(f"Warnung: keine git-Infos in {args.repo} – schreibe leere Werte.", file=sys.stderr)
    else:
        if args.require_clean and info.dirty:
            print(f"Fehler: uncommittete Änderungen ({info.describe}).", file=sys.stderr)
            return 1
        if args.require_pushed and not info.pushed:
            print(f"Fehler: Commit {info.short} ist nicht gepusht.", file=sys.stderr)
            return 1
        if not info.pushed:
            print(f"Warnung: Commit {info.short} ist nicht gepusht – der Link führt zu 404.", file=sys.stderr)

    target = write_module(info, args.output)
    print(f"{target}: {info.describe if info else 'ohne git'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
