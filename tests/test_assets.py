import os
import tempfile
import unittest
import zipfile

from toolhub import tools
from toolhub.registry import Installed


def names(*files):
    return [{"name": f, "url": f} for f in files]


def chosen(repo, *files):
    return [(c.base, c.variant, c.kind, c.asset["name"]) for c in tools.select_assets(repo, names(*files))]


class SelectAssets(unittest.TestCase):
    """Die echten Release-Listen der Repos (Stand November 2026)."""

    def test_klartv_two_windows_variants_no_android(self):
        result = chosen("klartv", "KlarTV-0.9.0-Fernseher-TV-Stick.apk", "KlarTV-0.9.0-Handy-Tablet.apk",
                        "KlarTV-0.9.0-NUR-PLAY-STORE.aab", "KlarTV-0.9.0-Windows-Server-Setup.exe",
                        "KlarTV-0.9.0-Windows-Server-Setup.exe.sig", "KlarTV-0.9.0-Windows-Setup.exe",
                        "KlarTV-0.9.0-Windows-Setup.exe.sig")
        self.assertEqual(result, [("KlarTV", "", "setup", "KlarTV-0.9.0-Windows-Setup.exe"),
                                  ("KlarTV", "Server", "setup", "KlarTV-0.9.0-Windows-Server-Setup.exe")])

    def test_zip_package_and_update_zip(self):
        self.assertEqual(chosen("gesetzesbot", "GesetzesBot-Setup-1.8.0.zip", "GesetzesBot-update-1.8.0.zip"),
                         [("GesetzesBot", "", "package", "GesetzesBot-Setup-1.8.0.zip")])
        self.assertEqual(chosen("retrogarage", "RetroGarage-2026.11.18.1.zip"),
                         [("RetroGarage", "", "package", "RetroGarage-2026.11.18.1.zip")])

    def test_setup_beats_zip_and_plain_exe(self):
        self.assertEqual(chosen("OpenDeskSharing", "OpenDeskSharing-1.8.0.zip", "OpenDeskSharing-1.8.0.zip.sha256",
                                "OpenDeskSharing-Setup-1.8.0.exe")[0][3], "OpenDeskSharing-Setup-1.8.0.exe")
        self.assertEqual(chosen("Canio", "Canio-Setup-2.76.0.exe", "Canio-v2.76.0.zip")[0][3], "Canio-Setup-2.76.0.exe")
        self.assertEqual(chosen("RetroRenamer", "RetroRenamer-Setup-1.3.0.exe", "RetroRenamer.exe"),
                         [("RetroRenamer", "", "setup", "RetroRenamer-Setup-1.3.0.exe")])

    def test_music_renamer_prefers_own_name(self):
        result = chosen("music-renamer", "MP3-Organizer-Setup-0.22.1.exe", "Music-Renamer-0.22.1-macOS-arm64.dmg",
                        "music-renamer-cli_0.22.1_amd64.deb", "Music-Renamer-Setup-0.22.1.exe",
                        "music-renamer_0.22.1_arm64.deb")
        self.assertEqual(result, [("Music-Renamer", "", "setup", "Music-Renamer-Setup-0.22.1.exe")])

    def test_nothing_for_windows(self):
        self.assertEqual(chosen("atomstick-retro", "atomstick-retro-20261026-10.img.xz"), [])
        self.assertEqual(chosen("x", "App-1.0.apk", "app_1.0_amd64.deb", "App-1.0.AppImage", "App-1.0-macOS.dmg"), [])
        self.assertEqual(chosen("x", "App-1.0-linux-x64.zip", "App-1.0-arm64-Setup.exe"), [])

    def test_portable_exe_and_msi(self):
        self.assertEqual(chosen("tool", "Tool-1.2.0.exe"), [("Tool", "", "portable", "Tool-1.2.0.exe")])
        self.assertEqual(chosen("tool", "Tool-1.2.0-x64.msi", "Tool-1.2.0.exe")[0][2], "msi")

    def test_titles(self):
        self.assertEqual(tools.make_title("logistik-map", "LogistikMap"), "Logistik Map")
        self.assertEqual(tools.make_title("music-renamer", "Music-Renamer"), "Music Renamer")


class Variants(unittest.TestCase):
    def test_server_entry_goes_to_server_tool(self):
        client = tools.Tool("klartv", "KlarTV", "", False, "", "0.9.0", {}, "KlarTV")
        server = tools.Tool("klartv", "KlarTV Server", "", False, "", "0.9.0", {}, "KlarTV", variant="Server")
        entries = [Installed("KlarTV", "KlarTV", "0.8.0", "", "", "u"),
                   Installed("KlarTV Server", "KlarTV Server", "0.9.0", "", "", "u")]
        tools.assign_installed([client, server], entries)
        self.assertEqual(client.installed.key, "KlarTV")
        self.assertEqual(server.installed.key, "KlarTV Server")
        self.assertTrue(client.update_available)
        self.assertFalse(server.update_available)
        self.assertNotEqual(client.key, server.key)

    def test_managed_package_version_wins(self):
        bot = tools.Tool("gesetzesbot", "GesetzesBot", "", True, "", "1.8.0", {}, "GesetzesBot", kind="package")
        entries = [Installed("GesetzesBot", "GesetzesBot", "1.0", r"C:\GesetzesBot", "", "powershell.exe -File x")]
        tools.assign_installed([bot], entries, managed={"gesetzesbot": {"kind": "package", "version": "1.8.0"}})
        self.assertEqual(bot.installed.version, "1.8.0")
        self.assertEqual(bot.installed.location, r"C:\GesetzesBot")
        self.assertFalse(bot.update_available)

    def test_managed_package_without_registry(self):
        garage = tools.Tool("retrogarage", "RetroGarage", "", False, "", "2026.11.18.1", {}, "RetroGarage",
                            kind="package")
        tools.assign_installed([garage], [], managed={"retrogarage": {"kind": "package", "version": "2026.10.29.1"}})
        self.assertTrue(garage.installed.key.startswith("toolhub:"))
        self.assertTrue(garage.update_available)


class Helpers(unittest.TestCase):
    def test_split_command(self):
        self.assertEqual(tools.split_command(r'"C:\Program Files\X\uninstall.exe" /S'),
                         (r"C:\Program Files\X\uninstall.exe", "/S"))
        self.assertEqual(tools.split_command(r'powershell.exe -NoProfile -File "C:\a b\u.ps1"'),
                         ("powershell.exe", r'-NoProfile -File "C:\a b\u.ps1"'))

    def test_installer_type(self):
        with tempfile.TemporaryDirectory() as folder:
            for content, expected in ((b"MZ...Inno Setup Setup Data...", "inno"), (b"MZ" + b"x" * 100 + b"Nullsoft", "nsis"),
                                      (b"MZ plain", "exe")):
                path = os.path.join(folder, "s.exe")
                with open(path, "wb") as f:
                    f.write(content)
                self.assertEqual(tools.installer_type(path), expected)

    def test_find_package_script(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, "RetroGarage"))
            for name in ("install.bat", "install.ps1", "start.bat"):
                open(os.path.join(folder, "RetroGarage", name), "w").close()
            self.assertEqual(os.path.basename(tools.find_package_script(folder)), "install.ps1")
            empty = os.path.join(folder, "leer")
            os.makedirs(empty)
            self.assertIsNone(tools.find_package_script(empty))

    def test_script_command_keeps_window_open(self):
        command = tools._script_command(r"C:\Pakete\it's\install.ps1", "-Uninstall")
        self.assertIn(r"& 'C:\Pakete\it''s\install.ps1' -Uninstall", command)
        self.assertIn("Read-Host", command)


if __name__ == "__main__":
    unittest.main()
