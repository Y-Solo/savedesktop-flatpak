"""Include wallpapers referenced by dconf inside the backup archive.

GNOME does not force wallpaper files into ``~/.local/share/backgrounds``:
"Set as Background" on an image stored elsewhere (or tools such as Bluefin's
theme switchers) can leave ``picture-uri`` pointing at ``~/.config/background``
or at a picture in ``~/Images``.  Upstream Save Desktop only copies
``~/.local/share/backgrounds`` and ``~/.local/share/wallpapers``, so the dconf
URI is restored on another computer while the image itself is missing.

This module reads the dumped ``dconf-settings.ini``, copies the referenced
local wallpaper files into ``General/backgrounds`` and rewrites the URIs to
the path where Save Desktop restores them (``~/.local/share/backgrounds``).
"""

from __future__ import annotations

import hashlib
import re
import shutil
import urllib.parse
from pathlib import Path

# Keys used by GNOME (and Cinnamon) for the desktop/lock screen background.
WALLPAPER_KEYS = ("picture-uri", "picture-uri-dark", "picture-filename")
_LINE_RE = re.compile(r"^(\s*)([A-Za-z0-9_-]+)=(['\"])(.*)\3(\s*)$")


def _file_uri_to_path(value):
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme != "file":
        return None
    if parsed.netloc not in ("", "localhost"):
        return None
    path = urllib.parse.unquote(parsed.path)
    return Path(path) if path else None


def _is_system_path(path: Path) -> bool:
    parts = path.parts
    return (
        len(parts) >= 3 and parts[1] == "usr" and parts[2] in ("share", "local")
    ) or str(path).startswith(("/usr/share/", "/usr/local/share/"))


def _sniff_extension(path: Path) -> str:
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return ""
    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head.startswith(b"GIF8"):
        return ".gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head.startswith(b"\xff\x0a") or head.startswith(b"\x00\x00\x00\x0cJXL "):
        return ".jxl"
    if head.startswith((b"<", b"<?xml")):
        return ".xml"
    return ""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _destination_name(path: Path, dest_dir: Path):
    raw = path.name or "wallpaper"
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("._") or "wallpaper"
    if len(safe) > 100:
        stem, dot, ext = safe.rpartition(".")
        safe = (stem[:90] + dot + ext) if dot else safe[:100]
    if "." not in safe:
        safe += _sniff_extension(path) or ".img"

    candidate = dest_dir / safe
    if candidate.exists():
        try:
            if candidate.stat().st_size == path.stat().st_size and _sha256(candidate) == _sha256(path):
                return candidate.name
        except OSError:
            pass
        digest = _sha256(path)[:8]
        stem, dot, ext = safe.rpartition(".")
        safe = f"{stem}-{digest}{dot}{ext}"
        candidate = dest_dir / safe
    return candidate.name


def _is_already_archived(path: Path, home: Path) -> bool:
    for base in (home / ".local/share/backgrounds", home / ".local/share/wallpapers"):
        try:
            path.resolve().relative_to(base.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def save_wallpapers_from_dconf(dconf_path="General/dconf-settings.ini",
                               backgrounds_dir="General/backgrounds",
                               home=None):
    """Copy wallpaper files referenced in dconf into *backgrounds_dir*.

    Returns the list of ``(old_uri, new_uri, copied_file)`` changes.
    """
    home = Path(home or Path.home()).resolve()
    dconf_path = Path(dconf_path)
    backgrounds_dir = Path(backgrounds_dir)
    if not dconf_path.is_file():
        return []

    try:
        lines = dconf_path.read_text(encoding="utf-8").splitlines(keepends=True)
    except OSError as exc:
        print(f"[WARN] Could not read {dconf_path}: {exc}")
        return []

    changes = []
    new_lines = []
    for line in lines:
        stripped = line.rstrip("\r\n")
        match = _LINE_RE.match(stripped)
        if not match:
            new_lines.append(line)
            continue
        indent, key, quote, value, trailing = match.groups()
        if key not in WALLPAPER_KEYS or not value.startswith("file://"):
            new_lines.append(line)
            continue

        source = _file_uri_to_path(value)
        if not source:
            new_lines.append(line)
            continue
        source = Path(source)
        if not source.is_absolute() or not source.is_file():
            print(f"[SKIP] Wallpaper file not found: {source}")
            new_lines.append(line)
            continue
        if _is_system_path(source):
            # System wallpapers ship with the distribution and exist on the
            # target machine too; do not bloat the archive with them.
            new_lines.append(line)
            continue
        if _is_already_archived(source, home):
            new_lines.append(line)
            continue

        try:
            backgrounds_dir.mkdir(parents=True, exist_ok=True)
            dest_name = _destination_name(source, backgrounds_dir)
            dest = backgrounds_dir / dest_name
            if not dest.exists():
                shutil.copy2(source, dest)
                print(f"[OK] Wallpaper copied to archive: {source} → {dest}")
            restored_path = home / ".local/share/backgrounds" / dest_name
            new_uri = restored_path.as_uri()
        except OSError as exc:
            print(f"[WARN] Could not copy wallpaper {source}: {exc}")
            new_lines.append(line)
            continue

        if new_uri != value:
            changes.append((value, new_uri, dest_name))
            ending = line[len(stripped):]
            new_lines.append(f"{indent}{key}={quote}{new_uri}{quote}{trailing}{ending}")
        else:
            new_lines.append(line)

    if changes:
        dconf_path.write_text("".join(new_lines), encoding="utf-8")
        for old, new, _ in changes:
            print(f"[OK] Wallpaper URI updated: {old} → {new}")

    return changes
