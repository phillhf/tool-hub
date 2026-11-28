"""Welche Tools es gibt, welche installiert sind und was man mit ihnen tun kann.

Ein Release kann mehrere Windows-Varianten enthalten (z. B. „KlarTV“ und „KlarTV Server“); jede wird ein
eigenes Tool. Unterstützt werden diese Arten:

- setup     EXE-Installer (Inno Setup oder NSIS werden erkannt und still bedient, andere laufen mit Assistent)
- msi       Windows-Installer-Paket
- package   ZIP mit Installationsskript (install.ps1, installer.ps1 …) – läuft in einem eigenen Fenster
- portable  einzelne Programm-EXE ohne Setup – wird in einen eigenen Ordner kopiert
"""
import glob
import os
import re
import shutil
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from . import SELF_REPO, config, github, registry, winrun

SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
KIND_ORDER = {"setup": 0, "msi": 1, "package": 2, "portable": 3}
# Wörter im Dateinamen, die nichts über Name oder Variante sagen
NOISE = {"setup", "installer", "install", "installieren", "windows", "win", "win64", "x64", "x86", "x8664",
         "amd64", "portable", "release", "full", "offline"}
# Dateien, die unter Windows nichts zu installieren sind oder nur Beiwerk
SKIP_WORDS = {"update", "patch", "source", "src", "sources", "debug", "symbols", "pdb", "linux", "macos", "mac",
              "osx", "darwin", "android", "ios", "arm64", "aarch64", "armv7", "arm", "docs", "doku"}
PACKAGE_SCRIPTS = ("install.ps1", "installer.ps1", "setup.ps1", "installieren.ps1",
                   "install.bat", "installieren.bat", "setup.bat", "install.cmd")
# Einträge im Startmenü, auf dem Desktop oder im Installationsordner, die das Tool nicht öffnen
NOT_A_START = ("deinstall", "uninstall", "beenden", "stopp", "protokoll", "konfiguration", "update",
               "zertifikat", "passwort", "einrichten", "import", "hilfe", "readme", "lizenz", "license", "install")
INNO_ERRORS = {
    1: "Das Setup konnte nicht starten.",
    3: "Das Setup wurde unerwartet unterbrochen.",
    4: "Das Setup ist mit einem schweren Fehler abgebrochen.",
    5: "Die Installation ist fehlgeschlagen.",
    6: "Das Setup wurde von außen beendet.",
    7: "Die Vorbereitung der Installation ist fehlgeschlagen.",
    8: "Die Vorbereitung der Installation ist fehlgeschlagen, ein Neustart ist nötig.",
}
VERSION_TOKEN = re.compile(r"^v?\d+(\.\d+)+$|^v\d+$", re.IGNORECASE)


class ActionCancelled(Exception):
    pass


def norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower().replace("ö", "oe").replace("ä", "ae").replace("ü", "ue"))


def parse_version(text):
    return tuple(int(n) for n in re.findall(r"\d+", text or "")) or (0,)


def is_newer(latest, installed):
    a, b = parse_version(latest), parse_version(installed)
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def strip_version(name):
    return re.sub(r"\s+(version\s+)?v?\d+(\.\d+)*\s*$", "", name, flags=re.IGNORECASE)


# ================= Release-Dateien einordnen

@dataclass
class Candidate:
    base: str       # Name laut Datei, z. B. „Music-Renamer“
    variant: str    # z. B. „Server“, sonst ""
    kind: str
    asset: dict


def classify(name):
    """Ordnet eine Release-Datei ein. Liefert Candidate ohne asset oder None, wenn sie unter Windows nichts taugt."""
    lower = name.lower()
    ext = os.path.splitext(lower)[1]
    if ext not in (".exe", ".msi", ".zip"):
        return None
    stem = name[: -len(ext)]
    tokens = [t for t in re.split(r"[-_ ]+", stem) if t]
    if any(norm(t) in SKIP_WORDS for t in tokens):
        return None
    index = next((i for i, t in enumerate(tokens) if VERSION_TOKEN.match(t)), len(tokens))
    before, after = tokens[:index], tokens[index + 1:]
    words = {norm(t) for t in tokens}
    if ext == ".msi":
        kind = "msi"
    elif ext == ".zip":
        kind = "package"
    else:
        kind = "setup" if words & {"setup", "installer", "install", "installieren"} else "portable"
    base = "-".join(t for t in before if norm(t) not in NOISE)
    variant = " ".join(t for t in after if norm(t) not in NOISE)
    return Candidate(base, variant, kind, {})


def _fits(repo, base):
    a, b = norm(repo), norm(base)
    return bool(b) and (a == b or a.startswith(b) or b.startswith(a))


def select_assets(repo, assets):
    """Je Variante die beste installierbare Datei: Setup vor MSI vor ZIP-Paket vor einzelner EXE."""
    groups = {}
    for asset in assets or []:
        found = classify(asset.get("name", ""))
        if not found:
            continue
        found.asset = asset
        if not found.base:
            found.base = repo
        groups.setdefault(norm(found.variant), []).append(found)
    chosen = []
    for variant in sorted(groups, key=lambda v: (v != "", v)):
        best = min(groups[variant], key=lambda c: (KIND_ORDER[c.kind], not _fits(repo, c.base), c.asset.get("name", "")))
        chosen.append(best)
    return chosen


def pick_setup(repo, assets):
    """Die Hauptvariante eines Releases als (Name, Datei) – für die eigene Aktualisierung."""
    for candidate in select_assets(repo, assets):
        if not candidate.variant and candidate.kind == "setup":
            return candidate.base, candidate.asset
    return None, None


def make_title(repo, base):
    """„Music-Renamer“ → „Music Renamer“; „LogistikMap“ aus Repo logistik-map → „Logistik Map“."""
    if not re.search(r"[-_ ]", base) and norm(base) == norm(repo) and re.search(r"[-_]", repo):
        return " ".join(w[:1].upper() + w[1:] for w in re.split(r"[-_]+", repo))
    return re.sub(r"[-_]+", " ", base)


# ================= Tools

@dataclass
class Tool:
    repo: str
    title: str
    description: str
    private: bool
    html_url: str
    latest: str
    asset: dict
    prefix: str
    published: str = ""
    release_url: str = ""
    kind: str = "setup"
    variant: str = ""
    installed: registry.Installed | None = None
    extra_installs: list = field(default_factory=list)

    @property
    def key(self):
        """Eindeutig je Repo und Variante."""
        return f"{self.repo}:{norm(self.variant)}" if self.variant else self.repo

    @property
    def match_keys(self):
        v = norm(self.variant)
        return {k for k in (norm(self.prefix) + v, norm(self.repo) + v, norm(self.title)) if k}

    @property
    def update_available(self):
        return bool(self.installed) and is_newer(self.latest, self.installed.version)


RECHECK_SECONDS = 6 * 3600


def _still_without_setup(seen, pushed_at, now=None):
    """Repo ohne Windows-Release überspringen – aber nur bis zum nächsten Push und höchstens 6 Stunden lang.

    Ein Release kann auch ohne Push dazukommen (z. B. von Hand oder per Workflow für einen alten Tag)."""
    if not isinstance(seen, dict) or seen.get("pushed_at") != pushed_at:
        return False
    return (now or time.time()) - seen.get("checked", 0) < RECHECK_SECONDS


def discover(api, no_setup):
    """Liefert (Tools, Release des Tool-Hub selbst). no_setup merkt sich Repos ohne Windows-Release."""
    repos = [r for r in api.repos() if not r.get("archived")]
    own = None
    todo = []
    for repo in repos:
        name = repo["name"]
        if name.lower() == SELF_REPO:
            own = repo
        elif not _still_without_setup(no_setup.get(name), repo.get("pushed_at")):
            todo.append(repo)

    def fetch(repo):
        return repo, api.latest_release(repo["name"])

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(fetch, todo))
        own_release = pool.submit(api.latest_release, own["name"]).result() if own else None

    tools = []
    for repo, release in results:
        name = repo["name"]
        candidates = select_assets(name, (release or {}).get("assets"))
        if not candidates:
            no_setup[name] = {"pushed_at": repo.get("pushed_at"), "checked": time.time()}
            continue
        no_setup.pop(name, None)
        for c in candidates:
            title = make_title(name, c.base)
            if c.variant:
                title += " " + " ".join(w[:1].upper() + w[1:] for w in c.variant.split())
            tools.append(Tool(
                repo=name,
                title=title,
                description=repo.get("description") or "",
                private=bool(repo.get("private")),
                html_url=repo.get("html_url", ""),
                latest=(release.get("tag_name") or "").lstrip("vV"),
                asset={k: c.asset.get(k) for k in ("name", "url", "digest", "size")},
                prefix=c.base,
                published=(release.get("published_at") or "")[:10],
                release_url=release.get("html_url") or repo.get("html_url", ""),
                kind=c.kind,
                variant=c.variant,
            ))
    tools.sort(key=lambda t: t.title.lower())
    return tools, own_release


# ================= Installiert?

def assign_installed(tools, entries, learned=None, managed=None):
    """Setzt tool.installed und tool.extra_installs für alle Tools.

    Ein Eintrag unter „Apps & Features“ gehört zu dem Tool, dessen Name am längsten passt – so landet
    „KlarTV Server“ nicht bei „KlarTV“. Von Tool-Hub selbst installierte Pakete und Programme kennt managed.
    """
    learned, managed = learned or {}, managed or {}
    hits = {tool.key: [] for tool in tools}
    by_key = {e.key: e for e in entries}
    taken = {learned[t.key] for t in tools if learned.get(t.key) in by_key}
    for entry in entries:
        if entry.key in taken:
            continue
        name = norm(strip_version(entry.name))
        best, length = None, 0
        for tool in tools:
            for key in tool.match_keys:
                if name.startswith(key) and len(key) > length:
                    best, length = tool, len(key)
        if best:
            hits[best.key].append(entry)
    for tool in tools:
        found = hits[tool.key]
        own = by_key.get(learned.get(tool.key))
        if own:
            found = [own] + found
        else:
            found.sort(key=lambda e: norm(strip_version(e.name)) not in tool.match_keys)
        entry = found[0] if found else None
        record = managed.get(tool.key)
        if record and tool.kind in ("package", "portable"):
            # Version und Ort kennt Tool-Hub selbst; Skripte schreiben oft keine oder eine falsche Version
            entry = registry.Installed(
                key=entry.key if entry else f"toolhub:{tool.key}",
                name=entry.name if entry else tool.title,
                version=record.get("version", ""),
                location=(entry.location if entry and entry.location else record.get("dir", "")),
                icon=entry.icon if entry else record.get("exe", ""),
                uninstall=entry.uninstall if entry else "",
                machine_wide=entry.machine_wide if entry else False,
                quiet_uninstall=entry.quiet_uninstall if entry else "",
                msi=entry.msi if entry else False,
                managed=True,
            )
        tool.installed, tool.extra_installs = entry, found[1:]


def match_installed(tool, entries, learned_key=None):
    """Ein einzelnes Tool zuordnen (für Tests und einfache Fälle)."""
    assign_installed([tool], entries, {tool.key: learned_key} if learned_key else {})
    return tool.installed, tool.extra_installs


# ================= Starten

def _exe_path(command):
    match = re.match(r'\s*"([^"]+)"|\s*(\S+)', command or "")
    return (match.group(1) or match.group(2)) if match else ""


def split_command(command):
    """„"C:\\x\\unins.exe" /S“ → ("C:\\x\\unins.exe", "/S")."""
    match = re.match(r'\s*(?:"([^"]+)"|(\S+))\s*(.*)$', command or "")
    if not match:
        return "", ""
    return match.group(1) or match.group(2), match.group(3).strip()


def _start_files(folder, patterns):
    files = []
    for pattern in patterns:
        files.extend(glob.glob(os.path.join(glob.escape(folder), pattern)))
    return [f for f in files if not any(word in norm(os.path.basename(f)) for word in map(norm, NOT_A_START))]


def _shortcut_dirs():
    dirs = []
    for var in ("APPDATA", "PROGRAMDATA"):
        base = os.environ.get(var)
        if base:
            dirs.append(os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs"))
    for desktop in (os.path.join(os.path.expanduser("~"), "Desktop"),
                    os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "Desktop")):
        dirs.append(desktop)
    return dirs


def _rank(path, title):
    stem = norm(os.path.splitext(os.path.basename(path))[0])
    return (
        0 if ("oeffnen" in stem or "starten" in stem or stem == norm(title)) else 1,
        0 if path.lower().endswith(".url") else 1,
        len(stem),
    )


def start_target(entry, title, start_menu_dirs=None):
    """Was „Öffnen“ startet: Weblink, Verknüpfung oder Programm des installierten Tools."""
    location = entry.location.rstrip("\\/")
    if location and os.path.isdir(location):
        folders = [location, os.path.join(location, "setup")]
        links = [f for folder in folders for f in _start_files(folder, ("*.url", "*.lnk"))]
        if links:
            return min(links, key=lambda p: _rank(p, title))
    icon = re.sub(r",\s*-?\d+$", "", entry.icon.strip()).strip('"')
    if icon.lower().endswith(".exe") and not os.path.basename(icon).lower().startswith(("unins", "uninstall")) \
            and os.path.isfile(icon):
        return icon
    keys = {k for k in (norm(strip_version(entry.name)), norm(title)) if k}
    found = []
    for base in start_menu_dirs if start_menu_dirs is not None else _shortcut_dirs():
        patterns = ("*.lnk", "*.url") if os.path.basename(base).lower() == "desktop" else ("**/*.lnk", "**/*.url")
        for pattern in patterns:
            for path in glob.glob(os.path.join(glob.escape(base), pattern), recursive=True):
                stem = norm(os.path.splitext(os.path.basename(path))[0])
                folder = norm(os.path.basename(os.path.dirname(path)))
                if any(k in stem or folder == k for k in keys) and not any(norm(w) in stem for w in NOT_A_START):
                    found.append(path)
    if found:
        return min(found, key=lambda p: _rank(p, title))
    if location and os.path.isdir(location):
        for pattern in ("*.bat", "*.exe"):
            hits = [f for f in _start_files(location, (pattern,))
                    if not os.path.basename(f).lower().startswith(("unins", "uninstall"))]
            if len(hits) == 1:
                return hits[0]
    return None


def start(tool):
    target = start_target(tool.installed, tool.title)
    if not target:
        raise RuntimeError("Für dieses Tool ist kein Startpunkt bekannt. Über „…“ → „Ordner öffnen“ lässt sich "
                           "der Installationsordner öffnen.")
    os.startfile(target)


# ================= Installer-Typ erkennen

def installer_type(path):
    """inno, nsis oder exe – anhand bekannter Kennungen in der Datei."""
    markers = {b"Inno Setup": "inno", b"JR.Inno.Setup": "inno", b"Nullsoft": "nsis", b"NullsoftInst": "nsis"}
    tail = b""
    with open(path, "rb") as f:
        while chunk := f.read(4 * 1024 * 1024):
            block = tail + chunk
            for marker, kind in markers.items():
                if marker in block:
                    return kind
            tail = chunk[-32:]
    return "exe"


def find_package_script(folder):
    """Das Installationsskript eines entpackten ZIP-Pakets (oberste zwei Ebenen)."""
    candidates = []
    for root, dirs, files in os.walk(folder):
        if root[len(folder):].count(os.sep) > 1:
            dirs[:] = []
            continue
        for name in files:
            if name.lower() in PACKAGE_SCRIPTS:
                candidates.append((PACKAGE_SCRIPTS.index(name.lower()), root.count(os.sep), os.path.join(root, name)))
    return min(candidates)[2] if candidates else None


def _wait_for_removal(key, wait):
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if all(e.key != key for e in registry.entries()):
            return True
        time.sleep(1)
    return False


def _run(path, args=(), params=None, admin=False):
    try:
        return winrun.run_and_wait(path, args, params=params, admin=admin)
    except winrun.Cancelled as exc:
        raise ActionCancelled("Administratorrechte wurden nicht erteilt.") from exc


def _script_command(script, extra=""):
    """PowerShell-Befehl, der das Skript ausführt und das Fenster offen lässt, bis man Enter drückt."""
    call = f"& '{script.replace(chr(39), chr(39) * 2)}' {extra}".strip()  # PowerShell ruft .ps1 und .bat so auf
    return ("-NoProfile -ExecutionPolicy Bypass -Command \""
            f"{call}; Write-Host ''; Read-Host 'Fertig - Enter schliesst dieses Fenster' | Out-Null\"")


# ================= Aktionen (laufen im Hintergrund-Thread)

def install(api, tool, folder, silent, learned, report=lambda phase, done=None, total=None: None,
            cancelled=lambda: False, managed=None):
    """Lädt die Release-Datei und installiert sie. report(phase, done, total): download, setup, external."""
    managed = managed if managed is not None else {}
    report("download", 0, tool.asset.get("size") or 0)
    try:
        path = api.download(tool.asset, folder, lambda done, total: report("download", done, total), cancelled)
    except github.DownloadCancelled as exc:
        raise ActionCancelled("Download abgebrochen.") from exc
    try:
        before = {e.key for e in registry.entries()}
        if tool.kind == "setup":
            _install_setup(path, silent, report)
        elif tool.kind == "msi":
            _install_msi(path, silent, report)
        elif tool.kind == "package":
            _install_package(tool, path, report, managed)
        else:
            _install_portable(tool, path, report, managed)
        new = [e for e in registry.entries() if e.key not in before]
        if new:
            probe = Tool(**{**tool.__dict__, "installed": None, "extra_installs": []})
            assign_installed([probe], new)
            learned[tool.key] = (probe.installed or new[0]).key
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _install_setup(path, silent, report):
    kind = installer_type(path)
    report("setup")
    if kind == "inno":
        code = _run(path, SILENT if silent else [])
        if code == 2:
            raise ActionCancelled("Das Setup wurde abgebrochen.")
        if code:
            raise RuntimeError(INNO_ERRORS.get(code, f"Das Setup endete mit Fehlercode {code}."))
    elif kind == "nsis":
        code = _run(path, ["/S"] if silent else [])
        if code in (1, 2):
            raise ActionCancelled("Das Setup wurde abgebrochen.")
        if code:
            raise RuntimeError(f"Das Setup endete mit Fehlercode {code}.")
    else:
        # Unbekannter Installer: lieber mit Assistent als mit geratenen Schaltern
        code = _run(path)
        if code:
            raise RuntimeError(f"Das Setup endete mit Fehlercode {code}.")


def _install_msi(path, silent, report):
    report("setup")
    msiexec = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "msiexec.exe")
    args = ["/i", path] + (["/qn", "/norestart"] if silent else [])
    code = _run(msiexec, args, admin=silent)
    if code == 1602:
        raise ActionCancelled("Die Installation wurde abgebrochen.")
    if code not in (0, 3010):
        raise RuntimeError(f"Windows Installer meldet Fehler {code}.")


def _package_root(tool):
    return os.path.join(config.data_dir(), "pakete", re.sub(r"[^\w.-]+", "_", tool.key))


def _install_package(tool, path, report, managed):
    """ZIP entpacken und dessen Installationsskript in einem eigenen Fenster ausführen (fragt dort selbst nach)."""
    root = _package_root(tool)
    target = os.path.join(root, re.sub(r"[^\w.-]+", "_", tool.latest or "neu"))
    shutil.rmtree(target, ignore_errors=True)
    with zipfile.ZipFile(path) as archive:
        for member in archive.namelist():  # nichts außerhalb des Zielordners auspacken
            if os.path.isabs(member) or ".." in member.replace("\\", "/").split("/"):
                raise RuntimeError(f"Das Paket enthält einen ungültigen Pfad: {member}")
        archive.extractall(target)
    script = find_package_script(target)
    if not script:
        shutil.rmtree(target, ignore_errors=True)
        raise RuntimeError("Im Paket ist kein Installationsskript (z. B. install.ps1). "
                           "Es lässt sich nicht automatisch installieren.")
    report("external")
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                              "powershell.exe")
    code = _run(powershell, params=_script_command(script), admin=True)
    if code:
        raise RuntimeError(f"Das Installationsskript endete mit Fehlercode {code}.")
    for old in os.listdir(root):
        if os.path.join(root, old) != target:
            shutil.rmtree(os.path.join(root, old), ignore_errors=True)
    managed[tool.key] = {"kind": "package", "version": tool.latest, "package": target, "script": script}


def _install_portable(tool, path, report, managed):
    report("setup")
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "Programs", "Tool-Hub", re.sub(r"[^\w.-]+", "_", tool.title))
    os.makedirs(folder, exist_ok=True)
    name = re.sub(r"[-_ ]v?\d+(\.\d+)+", "", os.path.basename(path))
    target = os.path.join(folder, name)
    try:
        shutil.copyfile(path, target)
    except PermissionError as exc:
        raise RuntimeError(f"{tool.title} läuft gerade und kann nicht ersetzt werden. Bitte erst beenden.") from exc
    managed[tool.key] = {"kind": "portable", "version": tool.latest, "dir": folder, "exe": target}


def uninstall(tool, learned, report=lambda phase, done=None, total=None: None, wait=120, managed=None):
    managed = managed if managed is not None else {}
    entry = tool.installed
    record = managed.get(tool.key) or {}
    report("uninstall")
    if record.get("kind") == "portable":
        shutil.rmtree(record.get("dir", ""), ignore_errors=True)
        if os.path.exists(record.get("exe", "")):
            raise RuntimeError(f"{tool.title} läuft gerade und kann nicht entfernt werden. Bitte erst beenden.")
    elif entry and not entry.key.startswith("toolhub:"):
        _uninstall_entry(entry, wait)
    elif record.get("kind") == "package":
        _uninstall_package(record)
    else:
        raise RuntimeError("Für dieses Tool ist keine Deinstallation bekannt.")
    learned.pop(tool.key, None)
    managed.pop(tool.key, None)


def _uninstall_entry(entry, wait):
    if entry.quiet_uninstall:
        exe, params = split_command(entry.quiet_uninstall)
        interactive = False
    elif entry.key.lower().endswith("_is1"):
        exe, params, interactive = _exe_path(entry.uninstall), "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART", False
    elif entry.msi and re.match(r"^\{[0-9A-Fa-f-]+\}$", entry.key):
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "msiexec.exe")
        params, interactive = f"/x {entry.key} /qn /norestart", False
    else:
        # Fremdes Deinstallationsprogramm: so aufrufen, wie Windows es auch täte (mit eigenen Rückfragen)
        exe, params = split_command(entry.uninstall)
        interactive = True
    if not exe or not (os.path.isfile(exe) or not os.path.dirname(exe)):
        raise RuntimeError("Das Deinstallationsprogramm wurde nicht gefunden.")
    code = _run(exe, params=params, admin=entry.machine_wide and not interactive and exe.lower().endswith("msiexec.exe"))
    if code and not interactive:
        raise RuntimeError(f"Die Deinstallation endete mit Fehlercode {code}.")
    # Viele Deinstallationsprogramme laufen als Kopie weiter: warten, bis der Eintrag weg ist
    if not _wait_for_removal(entry.key, 900 if interactive else wait):
        raise ActionCancelled("Die Deinstallation wurde nicht abgeschlossen.") if interactive else \
            RuntimeError("Die Deinstallation ist nicht fertig geworden.")


def _uninstall_package(record):
    folder = record.get("package", "")
    uninstaller = None
    for name in ("uninstall.ps1", "deinstallieren.ps1", "uninstall.bat"):
        hits = glob.glob(os.path.join(glob.escape(folder), "**", name), recursive=True)
        if hits:
            uninstaller = (hits[0], "")
            break
    script = record.get("script", "")
    if not uninstaller and script.lower().endswith(".ps1") and os.path.isfile(script):
        with open(script, encoding="utf-8-sig", errors="replace") as f:
            if re.search(r"\[switch\]\s*\$Uninstall\b", f.read(), re.IGNORECASE):
                uninstaller = (script, "-Uninstall")
    if not uninstaller:
        raise RuntimeError("Das Paket bringt keine Deinstallation mit. Bitte von Hand entfernen.")
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                              "powershell.exe")
    code = _run(powershell, params=_script_command(*uninstaller), admin=True)
    if code:
        raise RuntimeError(f"Die Deinstallation endete mit Fehlercode {code}.")
    shutil.rmtree(os.path.dirname(folder) if folder else "", ignore_errors=True)
