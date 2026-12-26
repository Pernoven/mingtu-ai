"""Resolve KDE desktop paths without executing shell configuration files."""

from __future__ import annotations

from collections.abc import Sequence
import configparser
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import unquote, urlparse


_XDG_PICTURES_ASSIGNMENT = re.compile(
    r"^\s*XDG_PICTURES_DIR\s*=\s*(?:"
    r'"(?P<double>(?:\\.|[^"\\])*)"'
    r"|'(?P<single>[^']*)'"
    r"|(?P<plain>[^#\s]+)"
    r")\s*(?:#.*)?$"
)
_DOUBLE_QUOTE_ESCAPE = re.compile(r"\\([\\\"$`])")


def home_directory(environ: os._Environ[str] | dict[str, str]) -> Path:
    """Return an absolute home directory, honoring an injected environment."""

    configured = environ.get("HOME") or environ.get("USERPROFILE")
    if configured:
        candidate = Path(configured)
        if candidate.is_absolute():
            return candidate
    return Path.home()


def xdg_config_home(environ: os._Environ[str] | dict[str, str]) -> Path:
    """Apply the XDG_CONFIG_HOME absolute-path rule and standard fallback."""

    home = home_directory(environ)
    configured = environ.get("XDG_CONFIG_HOME")
    if configured:
        candidate = Path(configured)
        if candidate.is_absolute():
            return candidate
    appdata = environ.get("APPDATA")
    if appdata:
        candidate = Path(appdata)
        if candidate.is_absolute():
            return candidate
    if sys.platform == "darwin":
        return home / "Library" / "Application Support"
    if sys.platform.startswith("win"):
        return home / "AppData" / "Roaming"
    return home / ".config"


def pictures_directory(environ: os._Environ[str] | dict[str, str]) -> Path:
    """Read XDG_PICTURES_DIR safely without sourcing its shell-format file."""

    home = home_directory(environ)
    config_path = xdg_config_home(environ) / "user-dirs.dirs"
    try:
        contents = config_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return home / "Pictures"

    for line in contents.splitlines():
        match = _XDG_PICTURES_ASSIGNMENT.fullmatch(line)
        if match is None:
            continue
        value = match.group("double", "single", "plain")
        raw_value = next(item for item in value if item is not None)
        if match.group("double") is not None:
            raw_value = _DOUBLE_QUOTE_ESCAPE.sub(r"\1", raw_value)
        expanded = _expand_home_only(raw_value, home)
        if expanded is None:
            break
        candidate = Path(expanded)
        return candidate if candidate.is_absolute() else home / candidate
    return home / "Pictures"


def spectacle_screenshot_directory(
    environ: os._Environ[str] | dict[str, str],
) -> Path:
    """Resolve Spectacle's configured image-save directory.

    ``lastImageSaveLocation`` is the strongest evidence of the active default
    folder. The translated screenshot folder is the deterministic fallback
    below the XDG Pictures directory.
    """

    pictures = pictures_directory(environ)
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    try:
        with (xdg_config_home(environ) / "spectaclerc").open(
            "r", encoding="utf-8"
        ) as config_file:
            parser.read_file(config_file)
    except (OSError, UnicodeError, configparser.Error):
        return pictures

    if not parser.has_section("ImageSave"):
        return pictures

    last_location = parser.get("ImageSave", "lastImageSaveLocation", fallback="").strip()
    last_directory = _parent_from_file_location(last_location)
    translated = parser.get(
        "ImageSave", "translatedScreenshotsFolder", fallback=""
    ).strip()
    translated_directory = _translated_directory(translated, pictures)

    for candidate in (last_directory, translated_directory):
        if candidate is not None and candidate.is_dir():
            return candidate
    if translated_directory is not None:
        return translated_directory
    if last_directory is not None:
        return last_directory
    return pictures


_MACOS_DEFAULTS = Path("/usr/bin/defaults")
_MACOS_SCREENCAPTURE_DOMAIN = "com.apple.screencapture"
_MACOS_DEFAULTS_TIMEOUT_SECONDS = 5.0


def macos_screencapture_location(home: Path, *, key: str = "location") -> Path | None:
    """Read the folder macOS saves screenshots to, or ``None`` when unset.

    Unset means macOS uses its own default (the Desktop). Any read failure is
    treated as unset so that path resolution never breaks start-up.
    """

    command = [
        os.fspath(_MACOS_DEFAULTS),
        "read",
        _MACOS_SCREENCAPTURE_DOMAIN,
        key,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_MACOS_DEFAULTS_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    if not value:
        return None
    if value == "~":
        return home
    if value.startswith("~/"):
        return home / value[2:]
    expanded = _expand_home_only(value, home)
    if expanded is None:
        return None
    candidate = Path(expanded)
    return candidate if candidate.is_absolute() else None


def macos_screenshot_directory(environ: os._Environ[str] | dict[str, str]) -> Path:
    """Choose the macOS folder to watch for new screenshots.

    A screenshot folder the user already set in macOS wins. Otherwise use the
    dedicated ``~/Pictures/Screenshots`` folder.
    """

    home = home_directory(environ)
    configured = macos_screencapture_location(home)
    # Watching the whole home folder would include the history database, so
    # a location set to home itself falls back to the dedicated folder. So does
    # one that cannot be reached: os.path.isdir, unlike Path.is_dir, never raises.
    if configured is not None and configured != home and os.path.isdir(configured):
        return configured
    return macos_default_screenshot_directory(home)


def macos_default_screenshot_directory(home: Path) -> Path:
    """Return the dedicated macOS screenshot folder the app may create."""

    return home / "Pictures" / "Screenshots"


def _expand_home_only(value: str, home: Path) -> str | None:
    """Expand only the HOME syntax emitted by xdg-user-dirs."""

    expanded = value.replace("${HOME}", os.fspath(home))
    expanded = re.sub(r"\$HOME(?=/|$)", os.fspath(home), expanded)
    if "$" in expanded or "`" in expanded:
        return None
    return expanded


def _parent_from_file_location(value: str) -> Path | None:
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme and parsed.scheme != "file":
        return None
    if parsed.scheme == "file" and parsed.netloc not in {"", "localhost"}:
        return None
    raw_path = unquote(parsed.path) if parsed.scheme else value
    if not raw_path:
        return None
    location = Path(raw_path)
    if not location.is_absolute():
        return None
    return location if value.endswith("/") else location.parent


def _translated_directory(value: str, pictures: Path) -> Path | None:
    if not value or "\x00" in value:
        return None
    candidate = Path(value)
    return candidate if candidate.is_absolute() else pictures / candidate


def user_config_path(environ: os._Environ[str] | dict[str, str] | None = None) -> Path:
    """Return path to user's config.json under XDG_CONFIG_HOME."""
    env = os.environ if environ is None else environ
    return xdg_config_home(env) / "mingtu-ai" / "config.json"


def load_user_settings(environ, *, strict: bool = False) -> dict:
    """Read the shared config without modifying it."""
    path = user_config_path(environ)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("settings file must contain a JSON object")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if strict:
            raise
        return {}


def update_user_settings(values: dict, environ) -> Path:
    """Merge setting fields and replace the config only after a complete write."""
    path = user_config_path(environ)
    payload = load_user_settings(environ, strict=True) | values
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".config-", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False, indent=2)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return path


def load_user_watch_directories(
    environ: os._Environ[str] | dict[str, str] | None = None,
) -> list[Path]:
    """Load valid watch directories from the shared config."""
    raw_dirs = load_user_settings(environ).get("watch_directories", [])
    if not isinstance(raw_dirs, list):
        return []
    result: list[Path] = []
    for item in raw_dirs:
        if not isinstance(item, str) or not item.strip():
            continue
        try:
            candidate = Path(item).expanduser().absolute()
            if candidate.is_dir() and not candidate.is_symlink() and candidate not in result:
                result.append(candidate)
        except (OSError, RuntimeError, ValueError):
            continue
    return result


def save_user_watch_directories(
    directories: Sequence[Path | str],
    environ: os._Environ[str] | dict[str, str] | None = None,
) -> None:
    paths = [str(Path(item).expanduser().absolute()) for item in directories if str(item).strip()]
    update_user_settings({"watch_directories": paths}, environ)
