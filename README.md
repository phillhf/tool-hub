# Tool-Hub

Ein Launcher für die Windows-Tools von [github.com/phillhf](https://github.com/phillhf):
installieren, starten, aktualisieren und deinstallieren – alles an einer Stelle.

![Icon](installer/app_256.png)

## Installation

Das aktuelle `Tool-Hub-Setup-x.y.z.exe` unter [Releases](https://github.com/phillhf/tool-hub/releases) herunterladen
und ausführen. Es braucht keine Administratorrechte. Tool-Hub aktualisiert sich danach selbst.

## Bedienung

- **Raster oder Tabelle** (oben rechts), helles oder dunkles Design (⚙ → Design, Standard: wie Windows).
- **Filter** Alle · Installiert · Updates · Nicht installiert, dazu eine Suche (Strg+F).
- Pro Tool ein Hauptknopf – **Installieren**, **Update auf x.y.z** oder **Öffnen** – und „…“ für Ordner öffnen,
  Neu installieren, Deinstallieren, Release-Notizen und GitHub.
- Aufträge laufen nacheinander; **Fortschritt** steht direkt beim Tool, ein Download lässt sich mit ✕ abbrechen.
  **Alle aktualisieren** reiht alle Updates ein.
- **Infobereich:** Beim Schließen läuft Tool-Hub als Symbol in der Taskleiste weiter, prüft alle 6 Stunden auf
  Updates und meldet neue. Auf Wunsch startet es mit Windows (⚙). Ein zweiter Start holt nur das Fenster nach vorne.
- Bewusst schlank: tkinter statt Web-Oberfläche, rund 60 MB Arbeitsspeicher.

## So funktioniert es

- **Welche Tools?** Tool-Hub fragt GitHub nach allen Repos von `phillhf` und nimmt aus jedem neuesten Release, was
  sich unter Windows installieren lässt. Neue Tools tauchen also automatisch auf. Erkannt werden:

  | Release-Datei | Beispiel | Installation |
  |---|---|---|
  | Setup-EXE (Name enthält „Setup“ oder „Install“) | `Canio-Setup-2.76.0.exe`, `KlarTV-0.9.0-Windows-Setup.exe` | Inno Setup und NSIS werden erkannt und bei Updates still bedient, andere laufen mit Assistent |
  | MSI | `Tool-1.2.0-x64.msi` | Windows Installer |
  | ZIP mit Installationsskript | `RetroGarage-2026.11.18.1.zip` | `install.ps1`/`installer.ps1` … läuft in einem eigenen Fenster mit Administratorrechten und fragt dort selbst nach |
  | einzelne EXE ohne Setup | `Tool-1.2.0.exe` | wird nach `%LOCALAPPDATA%\Programs\Tool-Hub\<Name>` kopiert |

  Liegen mehrere Arten für dasselbe Tool im Release, gewinnt die erste Zeile der Tabelle. Mehrere Varianten
  (z. B. `…-Windows-Setup.exe` und `…-Windows-Server-Setup.exe`) erscheinen als eigene Kacheln.
  Nicht angezeigt werden Dateien nur für Android, Linux, macOS oder ARM (APK, AAB, DEB, AppImage, DMG, Images)
  und Beiwerk wie `…-update-….zip`, Prüfsummen und Signaturen.
- **Installieren / Aktualisieren:** Die Datei wird geladen und ihre SHA-256-Prüfsumme geprüft.
  Tools, die Administratorrechte brauchen, lösen die übliche Windows-Rückfrage aus.
- **Erkennen:** Installierte Tools findet Tool-Hub über ihre Einträge unter „Apps & Features“ – auch solche,
  die vor Tool-Hub installiert wurden. Pakete und einzelne EXEs, die Tool-Hub selbst installiert hat, merkt es sich
  mit Version.
- **Starten:** Tool-Hub öffnet den Weblink, die Startverknüpfung (Installationsordner, Startmenü, Desktop) oder das
  Programm des Tools.
- **Deinstallieren:** still, wenn das Tool das anbietet (Inno, NSIS, MSI); sonst läuft das Deinstallationsprogramm
  bzw. das Skript mit `-Uninstall` mit eigenen Rückfragen.

## Private Tools

Private Repos erscheinen erst mit einem GitHub-Token (Knopf „Private Tools freischalten …“):

1. [Fine-grained token erstellen](https://github.com/settings/personal-access-tokens/new), Resource owner `phillhf`,
   Ablaufdatum wählen.
2. Repository access: *Only select repositories* → die privaten Tools auswählen.
3. Permissions → Repository → **Contents: Read-only**.
4. Token in Tool-Hub einfügen.

Der Token wird in der Windows-Anmeldeinformationsverwaltung gespeichert (Eintrag `Tool-Hub/github-token`) und nur an
`api.github.com` geschickt. Er steckt nie im Programm selbst. Wer Zugriff bekommen soll, bekommt einen eigenen Token,
den man einzeln widerrufen kann.

## Entwickeln

```
python app.py                      # starten
python -m unittest discover -s tests
powershell -ExecutionPolicy Bypass -File installer\build.ps1   # EXE und Setup bauen (PyInstaller, Inno Setup 6)
```

Ein Release entsteht über GitHub Actions, sobald ein Tag `vX.Y.Z` gepusht wird, der zu `__version__` in
`toolhub/__init__.py` passt.

## Anforderungen an ein Tool

Damit ein Tool in Tool-Hub erscheint und sich steuern lässt:

- Eine der oben genannten Release-Dateien, am besten ein Setup mit **Inno Setup** (`/VERYSILENT`) oder NSIS (`/S`).
- Der Name unter „Apps & Features“ beginnt mit dem Repo- oder Setup-Namen (z. B. `Music Renamer`, `Canio (Server)`).
  Bei ZIP-Paketen ohne solchen Eintrag kennt Tool-Hub die Version nur, wenn es selbst installiert hat.
- Zum Starten: ein `.url`/`.lnk` im Installationsordner, ein Startmenü-Eintrag oder ein `DisplayIcon`, das auf die EXE zeigt.
