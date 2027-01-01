#!/usr/bin/env python3
"""Post-login Flatpak installer for the Y-Solo fork of Save Desktop.

Runs on the host (started by the autostart entry created during import).
Supports the new ``Flatpak_Apps/flatpaks.json`` plan (exact refs, origins,
remotes and local bundles) and falls back to the legacy ``installed_*.sh``
lists written by upstream Save Desktop.
"""
import os, subprocess, shutil, json, time
from pathlib import Path

CACHE_FLATPAK = f"{Path.home()}/.var/app/io.github.ysolo.SaveDesktop/cache/tmp/workspace"

# Check Desktop Environment
desktop_env = os.getenv("XDG_CURRENT_DESKTOP")
if desktop_env in ['GNOME', 'ubuntu:GNOME', 'zorin:GNOME']:
    environment = 'GNOME'
else:
    environment = None

# Activate gsettings property
if environment:
    if not subprocess.getoutput("gsettings get org.gnome.shell disable-user-extensions") == "false":
        os.system("gsettings set org.gnome.shell disable-user-extensions false")


def parse_legacy_scripts(disabled_flatpaks):
    """Read the old installed_flatpaks.sh / installed_user_flatpaks.sh lists."""
    desired = {}
    files_to_check = ['Flatpak_Apps/installed_flatpaks.sh', 'Flatpak_Apps/installed_user_flatpaks.sh'] if os.path.exists("Flatpak_Apps") else ['installed_flatpaks.sh', 'installed_user_flatpaks.sh']
    for file in files_to_check:
        if os.path.exists(file):
            with open(file, 'r') as f:
                for line in f.readlines():
                    if 'flatpak' in line and 'install' in line:
                        parts = line.split()
                        app_id = next((p for p in parts if "." in p and not p.startswith("-")), None)
                        if app_id and app_id not in disabled_flatpaks:
                            desired[app_id] = {
                                "id": app_id,
                                "method": "--user" if "--user" in parts else "--system",
                                "origin": "flathub",
                                "ref": None,
                                "bundle": None,
                            }
    return desired, {"user": [], "system": []}


def load_plan(disabled_flatpaks):
    """Load the Flatpak restore plan (JSON or legacy shell lists)."""
    json_candidates = [Path("Flatpak_Apps/flatpaks.json"), Path("flatpaks.json")]
    json_path = next((p for p in json_candidates if p.is_file()), None)
    if json_path is None:
        return parse_legacy_scripts(disabled_flatpaks)

    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"[WARN] Could not read {json_path}: {exc}", flush=True)
        return parse_legacy_scripts(disabled_flatpaks)

    base_dir = json_path.parent
    desired = {}
    for app in data.get("apps", []):
        app_id = app.get("id")
        if not app_id or app_id in disabled_flatpaks:
            continue
        bundle = None
        if app.get("bundle"):
            candidate = base_dir / app["bundle"]
            if candidate.is_file():
                bundle = str(candidate.resolve())
            else:
                print(f"[WARN] Saved Flatpak bundle not found for {app_id}: {candidate}", flush=True)
        desired[app_id] = {
            "id": app_id,
            "method": "--user" if app.get("installation") == "user" else "--system",
            "origin": app.get("origin") or "flathub",
            "ref": app.get("ref"),
            "bundle": bundle,
        }

    # Resolve archived GPG keys (new archives) relative to Flatpak_Apps/.
    remotes = data.get("remotes", {"user": [], "system": []}) or {}
    resolved_remotes = {}
    for installation in ("user", "system"):
        resolved = []
        for remote in remotes.get(installation, []) or []:
            item = dict(remote)
            key_rel = item.get("key")
            key_path = (base_dir / key_rel).resolve() if key_rel else None
            item["_key_file"] = str(key_path) if key_path and key_path.is_file() else None
            resolved.append(item)
        resolved_remotes[installation] = resolved
    return desired, resolved_remotes


def ensure_flathub_user_remote():
    subprocess.run(
        ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub",
         "https://dl.flathub.org/repo/flathub.flatpakrepo"],
        capture_output=True, text=True,
    )


def existing_remote_names():
    names = set()
    for installation in ("--user", "--system"):
        proc = subprocess.run(
            ["flatpak", "remotes", installation, "--columns=name"],
            capture_output=True, text=True,
        )
        if proc.returncode == 0:
            names.update(line.strip() for line in proc.stdout.splitlines() if line.strip())
    return names


def _remote_add(args):
    return subprocess.run(
        ["flatpak", "remote-add", "--user", "--if-not-exists", *args],
        capture_output=True, text=True,
    )


def ensure_remotes(remotes, existing=None):
    """Add saved user remotes that are not configured on this machine yet.

    Custom remotes are signed: adding them by their raw repository URL without
    their GPG key makes Flatpak reject the summary and no app from that remote
    can be installed.  We therefore import the archived key when available
    (new archives), otherwise add the remote from its ``<name>.flatpakrepo``
    file which carries the public key (works for older archives too).
    """
    existing = set(existing or ())
    user_remotes = remotes.get("user", []) if isinstance(remotes, dict) else []
    for remote in user_remotes:
        name = remote.get("name")
        url = (remote.get("url") or "").strip()
        if not name or not url or name == "flathub" or name in existing:
            continue
        options = remote.get("options", {}) or {}
        cmd_options = []
        if options.get("no-gpg-verify"):
            cmd_options.append("--no-gpg-verify")
        if options.get("no-enumerate"):
            cmd_options.append("--no-enumerate")
        if options.get("disabled"):
            cmd_options.append("--disable")
        try:
            prio = int(remote.get("prio", 1))
        except (TypeError, ValueError):
            prio = 1
        if prio != 1:
            cmd_options.append(f"--prio={prio}")

        print(f"[REMOTE] Adding {name} ({url})", flush=True)
        attempts = []
        key_file = remote.get("_key_file")
        if key_file:
            attempts.append((f"{name} (clé GPG archivée)", [*cmd_options, f"--gpg-import={key_file}", name, url]))
        if not options.get("no-gpg-verify"):
            # Y-Solo repos publish <name>.flatpakrepo next to the OSTree repo.
            flatpakrepo_url = f"{url.rstrip('/')}/{name}.flatpakrepo"
            attempts.append((f"{name} (depuis {flatpakrepo_url})", [name, flatpakrepo_url]))
        attempts.append((name, [*cmd_options, name, url]))

        last_error = ""
        added = False
        for label, args in attempts:
            proc = _remote_add(args)
            if proc.returncode == 0:
                existing.add(name)
                added = True
                break
            last_error = (proc.stderr or proc.stdout or "").strip()
        if added:
            continue
        print(f"[WARN] Could not add remote {name}: {last_error}", flush=True)
    return existing


def _ref_for(info):
    ref = info.get("ref") or info["id"]
    if ref.startswith("app/"):
        return ref
    if ref.count("/") == 2:
        return f"app/{ref}"
    return ref


def install_app(info, known_remotes):
    """Install one application, trying its saved bundle then its origin."""
    method = info["method"]
    app_id = info["id"]
    ref = _ref_for(info)

    if info.get("bundle"):
        proc = subprocess.run(["flatpak", "install", method, "-y", info["bundle"]])
        if proc.returncode == 0:
            return True
        print(f"[WARN] Bundle install failed for {app_id}, trying its remote", flush=True)

    remote = info.get("origin") or "flathub"
    if remote not in known_remotes:
        remote = "flathub"
    if method == "--user" and remote == "flathub":
        ensure_flathub_user_remote()

    proc = subprocess.run(["flatpak", "install", method, "-y", remote, ref])
    if proc.returncode != 0 and remote != "flathub":
        print(f"[RETRY] {app_id} from flathub", flush=True)
        if method == "--user":
            ensure_flathub_user_remote()
        proc = subprocess.run(["flatpak", "install", method, "-y", "flathub", ref])
    return proc.returncode == 0


# Check if the required directories exist in the cache directory
if os.path.exists(CACHE_FLATPAK):
    dest_dir = CACHE_FLATPAK
else:
    dest_dir = None

if dest_dir:
    os.chdir(dest_dir)
    with open("flatpak-prefs.json") as fl:
        j = json.load(fl)

    copy_data = j["copy-data"]
    install_flatpaks = j["install-flatpaks"]
    disabled_flatpaks = j["disabled-flatpaks"]
    keep_flatpaks = j["keep-flatpaks"]

    # pre-calculation (math only, no actions)
    desired_flatpaks = {}
    saved_remotes = {"user": [], "system": []}
    if install_flatpaks:
        desired_flatpaks, saved_remotes = load_plan(disabled_flatpaks)

    installed_apps = {}
    for directory, method in [('/var/lib/flatpak/app', '--system'), (os.path.expanduser('~/.local/share/flatpak/app'), '--user')]:
        if os.path.exists(directory):
            for app in os.listdir(directory):
                if os.path.isdir(os.path.join(directory, app)):
                    installed_apps[app] = method

    apps_to_install = {app: info for app, info in desired_flatpaks.items() if app not in installed_apps}
    apps_to_remove = {app: method for app, method in installed_apps.items() if app not in desired_flatpaks} if not keep_flatpaks else {}

    # Calculate exact total steps
    total_steps = 0
    if copy_data: total_steps += 1
    if install_flatpaks: total_steps += len(apps_to_install)
    if not keep_flatpaks:
        total_steps += len(apps_to_remove)
        total_steps += 1 # one extra step for orphaned dir cleanup

    current_step = 0

    def report_progress():
        """Helper to print the hidden progress tag for the GTK UI"""
        global current_step
        current_step += 1
        print(f"[PROGRESS] {current_step}/{total_steps}", flush=True)

    if total_steps == 0:
        print("There's no need to install any new apps, since they're all available on your system.", flush=True)
    else:
        # phase 2: execution

        # Restore Data
        if copy_data:
            print("[COPY] Copying the Flatpak's user data to ~/.var/app", flush=True)
            if os.path.exists("app"):
                os.system("cp -au ./app/ ~/.var/")
            archive_file = "Flatpak_Apps/flatpak-apps-data.tgz" if os.path.exists("Flatpak_Apps/flatpak-apps-data.tgz") else "flatpak-apps-data.tgz"
            if os.path.exists(archive_file):
                tar_cmd = ["tar", "-xzf", archive_file, "-C", f"{Path.home()}/.var"]
                for d_app in disabled_flatpaks:
                    tar_cmd.extend([f"--exclude={d_app}", f"--exclude=app/{d_app}"])
                subprocess.run(tar_cmd)
            print("✔ Copied Flatpak's user data", flush=True)
            report_progress() # sends update to UI

        # Install Apps
        if install_flatpaks:
            for app in desired_flatpaks:
                if app in installed_apps:
                    print(f"[INFO] {app} is already available in the system.", flush=True)

            if apps_to_install:
                known_remotes = existing_remote_names()
                known_remotes = ensure_remotes(saved_remotes, known_remotes)
                known_remotes.add("flathub")
                print(f"Installing {len(apps_to_install)} new apps", flush=True)
                for i, (app, info) in enumerate(apps_to_install.items(), start=1):
                    print(f"↓ Installing {app} ({i}/{len(apps_to_install)})", flush=True)
                    if install_app(info, known_remotes):
                        print(f"✔ Finished installing {app}", flush=True)
                    else:
                        print(f"✘ Failed to install {app}", flush=True)
                    report_progress() # sends update to UI

        # Remove Apps and Cleanup
        if not keep_flatpaks:
            for app, method in apps_to_remove.items():
                print(f"[REMOVE] {method.title()} Flatpak: {app}", flush=True)
                subprocess.run(['flatpak', 'uninstall', method, app, '--delete-data', '-y'])
                report_progress() # <--- SEND UPDATE TO UI

            print("[REMOVE] Cleaning up orphaned user data...", flush=True)
            user_var_app = Path.home() / ".var/app"
            if user_var_app.exists():
                for app_dir in user_var_app.iterdir():
                    if app_dir.is_dir() and app_dir.name not in desired_flatpaks:
                        print(f"  -> Deleted: {app_dir.name}", flush=True)
                        shutil.rmtree(app_dir)
            print("[OK] All useless apps and orphaned data have been removed", flush=True)
            report_progress() # <--- SEND UPDATE TO UI

        print("✔ All operations have been completed successfully.", flush=True)

else:
    print("There's no need to install any new apps, since they're all available on your system.", flush=True)

# Remove the autostart file after finishing the operations
autostart_file = f"{Path.home()}/.config/autostart/io.github.ysolo.SaveDesktop.Flatpak.desktop"
if os.path.exists(autostart_file):
    os.remove(autostart_file)
