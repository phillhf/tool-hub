"""Liest die Einträge unter „Apps & Features“ (Inno Setup, NSIS, MSI, eigene Skripte …)."""
from dataclasses import dataclass

try:
    import winreg
except ImportError:  # nicht Windows: keine installierten Tools
    winreg = None

UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"


@dataclass(frozen=True)
class Installed:
    key: str
    name: str
    version: str
    location: str
    icon: str
    uninstall: str
    machine_wide: bool = False
    quiet_uninstall: str = ""
    msi: bool = False
    managed: bool = False  # von Tool-Hub selbst verwaltet (Paket oder einzelne EXE)


def _value(key, name):
    try:
        return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ""


def entries():
    if winreg is None:
        return []
    views = [
        (winreg.HKEY_CURRENT_USER, 0, False),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY, True),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY, True),
    ]
    found, seen = [], set()
    for hive, view, machine in views:
        try:
            root = winreg.OpenKey(hive, UNINSTALL, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            index = 0
            while True:
                try:
                    sub = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                if (machine, sub) in seen:
                    continue
                try:
                    with winreg.OpenKey(root, sub) as key:
                        if _value(key, "SystemComponent") == "1" or _value(key, "ParentKeyName"):
                            continue  # Bestandteile und Updates anderer Programme
                        entry = Installed(sub, _value(key, "DisplayName"), _value(key, "DisplayVersion"),
                                          _value(key, "InstallLocation"), _value(key, "DisplayIcon"),
                                          _value(key, "UninstallString"), machine,
                                          _value(key, "QuietUninstallString"), _value(key, "WindowsInstaller") == "1")
                except OSError:
                    continue
                if entry.name and (entry.uninstall or entry.quiet_uninstall):
                    seen.add((machine, sub))
                    found.append(entry)
    return found
