"""Tests for the Y-Solo fork additions (wallpapers + Flatpak metadata)."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"

sys.path.insert(0, str(SRC / "core"))
import flatpak_backup  # noqa: E402
import wallpapers  # noqa: E402


class WallpaperSaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sd-wallpaper-test-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.dconf = self.tmp / "dconf-settings.ini"
        self.backgrounds = self.tmp / "General" / "backgrounds"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_dconf(self, uri, extra=""):
        self.dconf.write_text(
            "[org/gnome/desktop/background]\n"
            "color-shading-type='solid'\n"
            f"picture-uri='{uri}'\n"
            f"picture-uri-dark='{uri}'\n"
            "[org/gnome/desktop/screensaver]\n"
            "picture-uri='file:///usr/share/backgrounds/gnome/glass-stripes-l.jxl'\n"
            + extra,
            encoding="utf-8",
        )

    def test_wallpaper_outside_backgrounds_dir_is_copied_and_uri_rewritten(self):
        source = self.home / ".config" / "background"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"\xff\xd8\xff\xe0" + b"jpegdata" * 10)
        self._write_dconf(source.as_uri())

        changes = wallpapers.save_wallpapers_from_dconf(
            self.dconf, self.backgrounds, self.home)

        copied = self.backgrounds / "background.jpg"
        self.assertTrue(copied.is_file())
        self.assertEqual(copied.read_bytes(), source.read_bytes())
        expected_uri = (self.home / ".local/share/backgrounds/background.jpg").as_uri()
        text = self.dconf.read_text(encoding="utf-8")
        self.assertIn(f"picture-uri='{expected_uri}'", text)
        self.assertIn(f"picture-uri-dark='{expected_uri}'", text)
        self.assertNotIn(str(self.home / ".config/background"), text)
        # System lock screen wallpaper is left untouched.
        self.assertIn("file:///usr/share/backgrounds/gnome/glass-stripes-l.jxl", text)
        self.assertEqual(len(changes), 2)

    def test_wallpaper_already_in_shared_backgrounds_is_not_duplicated(self):
        shared = self.home / ".local" / "share" / "backgrounds"
        shared.mkdir(parents=True)
        source = shared / "already.jpg"
        source.write_bytes(b"\xff\xd8\xff\xe0" + b"data")
        self._write_dconf(source.as_uri())

        changes = wallpapers.save_wallpapers_from_dconf(
            self.dconf, self.backgrounds, self.home)

        self.assertEqual(changes, [])
        self.assertFalse(self.backgrounds.exists() and any(self.backgrounds.iterdir()))
        self.assertIn(source.as_uri(), self.dconf.read_text(encoding="utf-8"))

    def test_missing_wallpaper_file_is_left_alone(self):
        self._write_dconf((self.home / "missing.jpg").as_uri())
        before = self.dconf.read_text(encoding="utf-8")

        changes = wallpapers.save_wallpapers_from_dconf(
            self.dconf, self.backgrounds, self.home)

        self.assertEqual(changes, [])
        self.assertEqual(self.dconf.read_text(encoding="utf-8"), before)


class _FakeResult:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode


class FlatpakSaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sd-flatpak-test-"))
        self.calls = []
        self.home = self.tmp / "home"
        repo = self.home / ".local/share/flatpak/repo"
        repo.mkdir(parents=True)
        (repo / "local-origin.trustedkeys.gpg").write_bytes(b"fake-gpg-key")
        (repo / "flathub.trustedkeys.gpg").write_bytes(b"flathub-key")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _runner(self, cmd, **kwargs):
        self.calls.append(cmd)
        joined = " ".join(cmd)
        if "list --app --columns" in joined:
            return _FakeResult(
                "org.example.Flathub\tx86_64\tstable\tuser\tflathub\t"
                "org.example.Flathub/x86_64/stable\n"
                "org.example.Local\tx86_64\tstable\tuser\tlocal-origin\t"
                "org.example.Local/x86_64/stable\n"
                "org.example.System\tx86_64\tstable\tsystem\tflathub\t"
                "org.example.System/x86_64/stable\n"
            )
        if "remotes --user" in joined:
            return _FakeResult(
                "flathub\thttps://dl.flathub.org/repo/\t\t1\n"
                "local-origin\t\tdisabled,no-enumerate,no-gpg-verify\t0\n"
            )
        if "remotes --system" in joined:
            return _FakeResult("flathub\thttps://dl.flathub.org/repo/\t\t1\n")
        if "build-bundle" in joined:
            # flatpak build-bundle --arch=... REPO DEST ID BRANCH
            destination = Path(cmd[cmd.index("--arch=x86_64") + 2])
            destination.write_bytes(b"bundle")
            return _FakeResult()
        return _FakeResult(stderr="unexpected command")

    def test_save_flatpaks_keeps_origins_refs_and_bundles_local_apps(self):
        out = self.tmp / "Flatpak_Apps"
        data = flatpak_backup.save_flatpaks(
            out, disabled=["org.example.System"], runner=self._runner, home=self.home)

        ids = [app["id"] for app in data["apps"]]
        self.assertEqual(ids, ["org.example.Flathub", "org.example.Local"])

        flathub, local = data["apps"]
        self.assertEqual(flathub["ref"], "app/org.example.Flathub/x86_64/stable")
        self.assertEqual(flathub["origin"], "flathub")
        self.assertIsNone(flathub["bundle"])

        self.assertEqual(local["origin"], "local-origin")
        self.assertEqual(local["bundle"], "bundles/org.example.Local-x86_64-stable.flatpak")
        self.assertTrue((out / local["bundle"]).is_file())

        # The remote without URL is saved as disabled; user + system remotes kept.
        user_remotes = {r["name"]: r for r in data["remotes"]["user"]}
        self.assertEqual(user_remotes["local-origin"]["url"], "")
        self.assertTrue(user_remotes["local-origin"]["options"]["no-gpg-verify"])
        self.assertIn("flathub", {r["name"] for r in data["remotes"]["system"]})

        # Trusted GPG keys are copied into the archive so a fresh machine can
        # add the remotes without failing signature verification.
        self.assertEqual(user_remotes["flathub"]["key"], "keys/user_flathub.gpg")
        self.assertEqual((out / user_remotes["flathub"]["key"]).read_bytes(), b"flathub-key")
        self.assertEqual(user_remotes["local-origin"]["key"], "keys/user_local-origin.gpg")
        self.assertEqual((out / user_remotes["local-origin"]["key"]).read_bytes(), b"fake-gpg-key")

        # Legacy scripts remain available for upstream Save Desktop.
        self.assertIn("flatpak install --user org.example.Flathub -y",
                      (out / "installed_user_flatpaks.sh").read_text())
        self.assertNotIn("org.example.System",
                         (out / "installed_flatpaks.sh").read_text())
        saved = json.loads((out / "flatpaks.json").read_text())
        self.assertEqual(saved["schema"], 1)


if __name__ == "__main__":
    unittest.main()
