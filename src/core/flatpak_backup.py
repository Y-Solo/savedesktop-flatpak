"""Flatpak backup helpers for the Y-Solo fork of Save Desktop.

The upstream implementation only scans ``app/`` directories and later tries to
reinstall every app from Flathub.  This module keeps the exact ref, origin
remote and installation type of every installed application, records the
configuration of the user/system remotes, and exports applications that come
from a local bundle (an origin remote without URL) as ``.flatpak`` bundles so
they can be restored on another machine.

The Flatpak CLI is called on the host through ``flatpak-spawn --host`` when
Save Desktop runs inside its own Flatpak sandbox.
"""

from __future__ import annotations

import configparser
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

APP_ID = "io.github.ysolo.SaveDesktop"

# Flatpak list/remotes columns are tab separated.
LIST_COLUMNS = "application,arch,branch,installation,origin,ref"
REMOTES_COLUMNS = "name,url,options,prio"


def _default_runner(cmd, **kwargs):
    return subprocess.run(cmd, **kwargs)


def flatpak_command(*args):
    """Return the command needed to run the Flatpak CLI on the host."""
    if os.path.exists("/.flatpak-info") and shutil.which("flatpak-spawn"):
        return ["flatpak-spawn", "--host", "flatpak", *args]
    return ["flatpak", *args]


def _run_text(runner, args, check=True):
    proc = runner(flatpak_command(*args), capture_output=True, text=True)
    if check and proc.returncode != 0:
        raise OSError((proc.stderr or proc.stdout or "").strip() or f"flatpak {' '.join(args)} failed")
    return (proc.stdout or "").strip()


def parse_apps(output):
    """Parse ``flatpak list --app --columns=...`` output into dictionaries."""
    apps = []
    for line in output.splitlines():
        line = line.strip("\n")
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 6:
            parts = line.split()
        if len(parts) < 6:
            continue
        app_id, arch, branch, installation, origin, ref = parts[:6]
        ref = ref.strip()
        if not ref.startswith("app/"):
            ref = f"app/{ref}"
        apps.append({
            "id": app_id.strip(),
            "arch": arch.strip(),
            "branch": branch.strip(),
            "installation": installation.strip(),
            "origin": origin.strip(),
            "ref": ref,
        })
    return apps


def parse_remotes(output, installation):
    """Parse ``flatpak remotes --show-disabled --columns=...`` output."""
    remotes = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        name, url, options, prio = (p.strip() for p in parts[:4])
        if not name:
            continue
        opts = [o.strip() for o in options.split(",") if o.strip()]
        try:
            prio_value = int(prio)
        except ValueError:
            prio_value = 1
        remotes.append({
            "name": name,
            "url": url,
            "installation": installation,
            "prio": prio_value,
            "options": {
                "no-gpg-verify": "no-gpg-verify" in opts,
                "no-enumerate": "no-enumerate" in opts,
                "disabled": "disabled" in opts,
                "filtered": "filtered" in opts,
            },
        })
    return remotes


def _fallback_scan_apps(home=None):
    """Read installed apps from disk if the Flatpak CLI is unavailable."""
    home = Path(home or Path.home())
    roots = [
        (Path("/var/lib/flatpak"), "system"),
        (home / ".local/share/flatpak", "user"),
    ]
    apps = []
    for root, installation in roots:
        app_dir = root / "app"
        if not app_dir.is_dir():
            continue
        for app_path in sorted(app_dir.iterdir()):
            if not app_path.is_dir():
                continue
            for arch_path in app_path.iterdir():
                if not arch_path.is_dir():
                    continue
                for branch_path in arch_path.iterdir():
                    if not (branch_path / "active").exists():
                        continue
                    app_id = app_path.name
                    arch = arch_path.name
                    branch = branch_path.name
                    origin = "flathub"
                    try:
                        deploy = (branch_path / "active" / "deploy").read_bytes()
                        match = re.search(rb"([A-Za-z0-9._-]+-origin|[A-Za-z0-9._-]+)", deploy)
                        if match:
                            origin = match.group(1).decode("utf-8", "replace")
                    except OSError:
                        pass
                    apps.append({
                        "id": app_id,
                        "arch": arch,
                        "branch": branch,
                        "installation": installation,
                        "origin": origin,
                        "ref": f"app/{app_id}/{arch}/{branch}",
                    })
    return apps


def read_apps(runner=_default_runner, home=None):
    try:
        output = _run_text(runner, ["list", "--app", f"--columns={LIST_COLUMNS}"])
        apps = parse_apps(output)
        if apps or output == "":
            return apps
    except Exception as exc:  # pragma: no cover - defensive fallback
        print(f"[WARN] flatpak list failed: {exc}")
    return _fallback_scan_apps(home)


def read_remotes(runner=_default_runner):
    remotes = {}
    for installation in ("user", "system"):
        try:
            output = _run_text(runner, [
                "remotes", f"--{installation}", "--show-disabled",
                f"--columns={REMOTES_COLUMNS}",
            ])
            remotes[installation] = parse_remotes(output, installation)
        except Exception as exc:  # pragma: no cover - defensive fallback
            print(f"[WARN] flatpak remotes --{installation} failed: {exc}")
            remotes[installation] = []
    return remotes


def _remote_has_url(remotes, installation, origin):
    for remote in remotes.get(installation, []):
        if remote.get("name") == origin:
            return bool(remote.get("url"))
    return False


def _safe_name(text):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._") or "app"


# Steam stores installed games (hundreds of GB) and a re-downloadable client
# runtime in ~/.var/app/com.valvesoftware.Steam.  Keep only the account data,
# local configuration/saves and the tiny library metadata when backing up
# Flatpak user data.
STEAM_APP_ID = "com.valvesoftware.Steam"
STEAM_KEEP_ROOT = {"config", "userdata", "steamapps", "local.vdf"}


def steam_excluded_paths(home=None):
    """Return tar exclude patterns for Steam games and client files.

    Paths are relative to ``~/.var`` (the tar command runs with ``-C ~/.var app``).
    Everything under the Steam root that is not kept (client binaries, shader
    caches, Proton prefixes, workshop content, html cache, logs, ...) is
    excluded dynamically so future Steam versions are covered too.
    """
    home = Path(home or Path.home())
    app_rel = f"app/{STEAM_APP_ID}"
    steam_rel = f"{app_rel}/.local/share/Steam"
    steam_dir = home / ".var" / steam_rel
    if not steam_dir.is_dir():
        return []

    patterns = [f"{app_rel}/.cache"]
    for entry in sorted(steam_dir.iterdir()):
        if entry.name in STEAM_KEEP_ROOT:
            continue
        patterns.append(f"{steam_rel}/{entry.name}")

    # Inside steamapps, only keep appmanifest_*.acf and libraryfolders.vdf.
    steamapps = steam_dir / "steamapps"
    if steamapps.is_dir():
        for entry in sorted(steamapps.iterdir()):
            keep = entry.is_file() and (
                entry.name == "libraryfolders.vdf"
                or (entry.name.startswith("appmanifest_") and entry.name.endswith(".acf"))
            )
            if not keep:
                patterns.append(f"{steam_rel}/steamapps/{entry.name}")

    # The Steam web cache is large and recreated automatically.
    if (steam_dir / "config" / "htmlcache").exists():
        patterns.append(f"{steam_rel}/config/htmlcache")
    return patterns


def _trusted_key_path(installation, name, home):
    """Return the exported GPG key file Flatpak keeps for a remote."""
    if installation == "user":
        repo_dir = home / ".local/share/flatpak/repo"
    else:
        repo_dir = Path("/var/lib/flatpak/repo")
    candidate = repo_dir / f"{_safe_name(name)}.trustedkeys.gpg"
    return candidate if candidate.is_file() else None


def save_remote_keys(remotes, output_dir, home=None):
    """Copy the GPG keys of the saved remotes into the archive.

    A fresh machine does not know these keys yet.  Without them, adding a
    custom remote with ``flatpak remote-add <name> <repo-url>`` fails its
    signature check and none of its applications can be installed.
    """
    home = Path(home or Path.home())
    keys_dir = Path(output_dir) / "keys"
    for installation in ("user", "system"):
        for remote in remotes.get(installation, []):
            remote["key"] = None
            key_path = _trusted_key_path(installation, remote.get("name", ""), home)
            if key_path is None:
                continue
            keys_dir.mkdir(parents=True, exist_ok=True)
            filename = f"{_safe_name(installation)}_{_safe_name(remote['name'])}.gpg"
            try:
                shutil.copyfile(key_path, keys_dir / filename)
                remote["key"] = f"keys/{filename}"
            except OSError as exc:
                print(f"[WARN] Could not save GPG key for remote {remote.get('name')}: {exc}")
    return remotes


def build_bundle(app, output_dir, runner=_default_runner, home=None):
    """Export an application installed from a local bundle as a .flatpak file."""
    home = Path(home or Path.home())
    installation = app["installation"]
    if installation == "user":
        repo = home / ".local/share/flatpak/repo"
    else:
        repo = Path("/var/lib/flatpak/repo")
    if not repo.is_dir():
        print(f"[WARN] Flatpak repository not found: {repo}")
        return None

    output_dir = Path(output_dir)
    bundles_dir = output_dir / "bundles"
    bundles_dir.mkdir(parents=True, exist_ok=True)
    filename = (
        f"{_safe_name(app['id'])}-{_safe_name(app['arch'])}-"
        f"{_safe_name(app['branch'])}.flatpak"
    )
    relative = Path("bundles") / filename
    destination = (bundles_dir / filename).resolve()

    cmd = flatpak_command(
        "build-bundle", f"--arch={app['arch']}", str(repo), str(destination),
        app["id"], app["branch"],
    )
    print(f"[BUNDLE] Exporting {app['id']} to {relative}")
    proc = runner(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not destination.is_file():
        print(f"[WARN] Could not export {app['id']}: {(proc.stderr or '').strip()}")
        try:
            destination.unlink()
        except OSError:
            pass
        return None
    return str(relative)


def save_flatpaks(output_dir="Flatpak_Apps", disabled=(), runner=_default_runner, home=None):
    """Write flatpaks.json, legacy install scripts and local bundles."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    disabled = set(disabled or ())

    apps = [app for app in read_apps(runner, home=home) if app["id"] not in disabled]
    remotes = save_remote_keys(read_remotes(runner), output_dir, home=home)

    for app in apps:
        app["bundle"] = None
        if not _remote_has_url(remotes, app["installation"], app["origin"]):
            app["bundle"] = build_bundle(app, output_dir, runner=runner, home=home)

    data = {
        "schema": 1,
        "generator": APP_ID,
        "apps": [
            {
                "id": app["id"],
                "arch": app["arch"],
                "branch": app["branch"],
                "installation": app["installation"],
                "origin": app["origin"],
                "ref": app["ref"],
                "bundle": app.get("bundle"),
            }
            for app in apps
        ],
        "remotes": remotes,
    }

    with open(output_dir / "flatpaks.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")

    # Legacy lists, still used by older Save Desktop versions and by the
    # archive items dialog (which looks for installed*.sh files).
    for installation, filename in (
        ("system", "installed_flatpaks.sh"),
        ("user", "installed_user_flatpaks.sh"),
    ):
        with open(output_dir / filename, "w", encoding="utf-8") as f:
            for app in apps:
                if app["installation"] == installation:
                    f.write(f"flatpak install --{installation} {app['id']} -y\n")

    return data
