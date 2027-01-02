#!/usr/bin/env python3
"""Post-login Flatpak installer for the Y-Solo fork of Save Desktop.

Runs on the host (started by the autostart entry created during import).
Reads the ``Flatpak_Apps/flatpaks.json`` restore plan written by
``flatpak_backup.save_flatpaks``: exact refs, origins, archived remote GPG
keys and local bundles.
"""
import os, subprocess, shutil, json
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


def load_plan(disabled_flatpaks):
    """Load the Flatpak restore plan from Flatpak_Apps/flatpaks.json."""
    json_path = Path("Flatpak_Apps/flatpaks.json")
    if not json_path.is_file():
        print(f"[ERR] Missing restore plan: {json_path}", flush=True)
        return {}, {"user": [], "system": []}

    data = json.loads(json_path.read_text(encoding="utf-8"))
    base_dir = json_path.parent

    desired = {}
    for app in data["apps"]:
        app_id = app["id"]
        if app_id in disabled_flatpaks:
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
            "method": "--user" if app["installation"] == "user" else "--system",
            "origin": app["origin"],
            "ref": app["ref"],
            "bundle": bundle,
        }

    remotes = {"user": [], "system": []}
    for installation in ("user", "system"):
        for remote in data["remotes"].get(installation, []):
            item = dict(remote)
            if item.get("key"):
                key_path = (base_dir / item["key"]).resolve()
                if key_path.is_file():
                    item["key_file"] = str(key_path)
            remotes[installation].append(item)
    return desired, remotes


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


def ensure_remotes(remotes, existing=None):
    """Add saved user remotes (with their archived GPG key) when missing."""
    existing = set(existing or ())
    for remote in remotes.get("user", []):
        name = remote["name"]
        url = (remote.get("url") or "").strip()
        if not url or name == "flathub" or name in existing:
            continue

        options = remote.get("options", {})
        cmd = ["flatpak", "remote-add", "--user", "--if-not-exists"]
        if options.get("no-gpg-verify"):
            cmd.append("--no-gpg-verify")
        elif remote.get("key_file"):
            cmd.append(f"--gpg-import={remote['key_file']}")
        else:
            print(f"[WARN] No GPG key archived for remote {name}; skipping", flush=True)
            continue
        if options.get("no-enumerate"):
            cmd.append("--no-enumerate")
        if options.get("disabled"):
            cmd.append("--disable")
        if remote["prio"] != 1:
            cmd.append(f"--prio={remote['prio']}")
        cmd.extend([name, url])

        print(f"[REMOTE] Adding {name} ({url})", flush=True)
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0:
            existing.add(name)
        else:
            print(f"[WARN] Could not add remote {name}: {(proc.stderr or proc.stdout).strip()}", flush=True)
    return existing


def install_app(info, known_remotes):
    """Install one application from its saved bundle or its origin remote."""
    method = info["method"]
    app_id = info["id"]

    if info["bundle"]:
        proc = subprocess.run(["flatpak", "install", method, "-y", info["bundle"]])
        return proc.returncode == 0

    remote = info["origin"] or "flathub"
    if remote != "flathub" and remote not in known_remotes:
        print(f"[WARN] Remote {remote} is not available for {app_id}", flush=True)
        return False
    if method == "--user" and remote == "flathub":
        ensure_flathub_user_remote()

    proc = subprocess.run(["flatpak", "install", method, "-y", remote, info["ref"]])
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
            archive_file = "Flatpak_Apps/flatpak-apps-data.tgz"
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
