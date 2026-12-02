<p align="center">
  <img src="Assets/Clustriva-logo.svg" alt="Clustriva logo: three stacked layers on an amber rounded square" width="120">
</p>

<h1 align="center">Clustriva</h1>

<p align="center">A local-first file organizer that sorts a folder, finds duplicate files, similar photos and songs,<br>
and shows you what it will do before anything moves.</p>

<p align="center">by Mélo Technology</p>

<p align="center">
  <img src="Assets/screenshots/02-home.png" alt="Clustriva Home screen with the Tidy a folder, Find duplicate files and Undo a change cards" width="760">
</p>

Clustriva helps people who do not want to sort files by hand. Pick a folder, read a short summary, confirm once. Files go
into folders such as Documents, Pictures and Music, extra copies are set aside, and every move can be undone.

It runs entirely on your computer. On Windows it opens in its own window; on macOS and Linux it opens in your web
browser. It is served only to your machine (`127.0.0.1`). Your files are never uploaded.

## Key features

- **Tidy a folder.** Sorts files by type into a separate `Organized` folder, with optional folders by year or month.
- **Duplicate files.** Finds byte-for-byte identical files and suggests the original to keep, not the "copy".
- **Similar photos and songs.** Groups edits, resized copies and the same recording saved twice. Nothing moves unless you
  tick a group.
- **Similar videos.** Finds the same footage at another size or quality, from sampled frames and SHA-256.
- **Free up space.** Shows what takes room, with a risk label; removes build folders, junk and AI coding tool leftovers you
  choose, to the Recycle Bin or permanently, and empties the files Clustriva set aside.
- **Photo categories.** Optional folders for screenshots, scanned documents, camera photos and graphics. Rules on your
  computer only; unsure pictures go to *Other pictures*.
- **Join video parts.** Turns `part 1`, `part 2`, `part 3` into one video without re-encoding.
- **Undo.** Moves and set-aside files can be put back. Nothing is ever deleted.
- **Safe moves and crash recovery.** Every move is written to a journal and verified. An interrupted move is detected at
  the next start.
- **Four interface languages** (English, French, Spanish, Chinese) and a light, dark or system appearance.

## Download and installation

**Supported platforms:** Windows 10 or 11, 64-bit. macOS and Linux run from source and have had limited testing.

**Windows.** Download one of these from the
[v0.6.0 release](https://github.com/Danieljucke/Clustriva/releases/tag/v0.6.0):

- `Clustriva-0.6.0-setup.exe`: installer, no administrator rights needed (recommended).
- `Clustriva-0.6.0-portable.zip`: unzip and run `Clustriva\Clustriva.exe`.

Check the download against `SHA256SUMS.txt` from the same release:

```powershell
Get-FileHash .\Clustriva-0.6.0-setup.exe -Algorithm SHA256
```

The release is not code-signed yet, so Windows SmartScreen shows "Windows protected your PC" the first time.
Click **More info**, then **Run anyway**. The app window uses the Microsoft Edge WebView2 Runtime, which current
Windows already has.

You can also run it from source, or build the installer yourself (see [Build from source](#build-from-source)).

**Windows, from source.** You need Python 3.10 or newer.

```powershell
git clone https://github.com/Danieljucke/Clustriva.git
cd Clustriva
py -3 -m pip install pillow pywebview
py -3 -m src
```

`py -3 -m src` opens Clustriva in your browser. For the Windows app window (it needs the Microsoft Edge WebView2
Runtime), double-click `Clustriva.pyw`.

**macOS or Linux, from source.**

```sh
git clone https://github.com/Danieljucke/Clustriva.git
cd Clustriva
python3 -m pip install pillow
sh run_linux_macos.sh
```

**Optional tools.**

| Tool | Needed for | How to get it |
| --- | --- | --- |
| Pillow | Similar photos, photo dates | `pip install pillow` |
| FFmpeg and ffprobe | Join video parts, video length | Settings page on Windows, or your package manager |
| Chromaprint (`fpcalc`) | Similar music | Settings page on Windows, `brew install chromaprint` on macOS |

## Quick start

1. Open Clustriva.
2. On Home, click a quick folder such as **Downloads** under **Tidy a folder**. Looking through it changes nothing.
3. Read the summary and click **Organize _n_ files**.
4. Click **Move files**. Changed your mind? Click **Undo**.

## Step-by-step guide

The red numbers on each screen match the steps below it. The screenshots use invented demonstration files.

### 1. Opening

Clustriva shows its opening screen while it starts.

<p align="center">
  <img src="Assets/screenshots/01-opening.png" alt="Opening screen with the Clustriva logo and name in the centre and by Mélo Technology at the bottom" width="760">
</p>

### 2. Choose what to do

1. **Tidy a folder** opens the folder chooser, so you can pick any folder.
2. A **quick folder** such as Downloads starts straight away.
3. **Find duplicate files** looks for extra copies.

<p align="center">
  <img src="Assets/screenshots/02-home.png" alt="Home screen with numbered arrows on the Tidy a folder card, the Downloads quick button and the Find duplicate files card" width="760">
</p>

### 3. Read the summary

1. One card per destination folder shows how many files go there, with a few examples. Files Clustriva cannot identify
   stay where they are.
2. Click **Organize _n_ files** when the summary looks right. **Sorting options** changes how folders are built.

<p align="center">
  <img src="Assets/screenshots/03-review.png" alt="Summary with numbered arrows on a folder card and on the Organize files button" width="760">
</p>

### 4. Confirm once

1. Check the source, destination and counts, then click **Move files**.

<p align="center">
  <img src="Assets/screenshots/04-confirm.png" alt="Confirmation dialog with a numbered arrow on the Move files button" width="760">
</p>

### 5. Done, or undo

1. **Undo** puts every file back where it was and removes the folders Clustriva created, if they are empty.

<p align="center">
  <img src="Assets/screenshots/05-done.png" alt="Result card with a numbered arrow on the Undo button" width="760">
</p>

### 6. Duplicate files

1. **Keep** shows the copy that stays. Change it if you prefer another one.
2. **Set aside** moves the extra copies to a holding folder inside Clustriva.

<p align="center">
  <img src="Assets/screenshots/06-duplicates.png" alt="Duplicate files screen with numbered arrows on the Keep selector and the Set aside button" width="760">
</p>

### 7. Similar photos

1. Tick the groups you want to clean up. Nothing is ticked for you.
2. Check which photo is kept, and change it if needed.
3. Click **Set aside _n_ files**.

<p align="center">
  <img src="Assets/screenshots/07-similar-photos.png" alt="Similar photos screen with numbered arrows on the tick box, the Keep selector and the Set aside button" width="760">
</p>

### 8. Similar music

1. **Listen** to compare the files.
2. Tick the pair.
3. Click **Set aside**.

<p align="center">
  <img src="Assets/screenshots/08-similar-music.png" alt="Similar music screen with numbered arrows on Listen, the tick box and the Set aside button" width="760">
</p>

### 9. Join video parts

1. Click **Join _n_ parts**. The original clips are kept and the result is named `<name>_joined`.

<p align="center">
  <img src="Assets/screenshots/09-join-videos.png" alt="Join video parts screen with a numbered arrow on the Join parts button" width="760">
</p>

### 10. Recent activity

1. Filter what is running or finished. Any finished move can be undone from here.

<p align="center">
  <img src="Assets/screenshots/10-recent-activity.png" alt="Recent activity screen with a numbered arrow on the filter" width="760">
</p>

### 11. Settings

1. Choose a light or dark theme, or follow your system.
2. Choose the language.

<p align="center">
  <img src="Assets/screenshots/11-settings.png" alt="Settings screen with numbered arrows on the theme and language controls" width="760">
</p>

## Data safety

- **Looking changes nothing.** Scans are read-only.
- **One confirmation before any move.** Existing files are never overwritten.
- **Tidying and cleaning up duplicates never delete.** Duplicate and similar files go to a holding folder in the Clustriva data folder
  (`%USERPROFILE%\.clustriva` on Windows, `~/.clustriva` elsewhere). Do not delete that folder if you may want to undo.
- **Similar is not identical.** Similar photos and songs move only if you tick them. A kept file is never moved, and files
  changed since the scan are skipped.
- **Removing is separate.** Only Free up space deletes, only what you tick there, after a confirmation (two for a
  permanent delete). It never follows links and never offers system folders, your main folders, settings or passwords.
- **Interrupted moves** are recorded and offered for recovery at the next start; both copies are kept when in doubt.
- **A holding folder is not a backup.** Keep a backup of anything irreplaceable.
- **Local only.** No account, no cloud service, no telemetry. The local server listens on `127.0.0.1` only, checks the
  `Host` and `Origin` headers and requires a per-session token.

## Advanced configuration

| Option | Effect |
| --- | --- |
| `--no-browser` | Print the address without opening a browser |
| `--port N` | Use a fixed local port |
| `--state PATH` | Use another data folder |
| `--window` | Windows only: open in the app window |

One running instance is allowed per data folder.

## Build from source

Use a clean virtual environment so that only the needed libraries are packaged.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

To build the Windows application and installer (needs Inno Setup 6):

```powershell
.\packaging\build.ps1 -OutDir "D:\clustriva-release" -BuildPython ".\.venv\Scripts\python.exe"
```

```
src/          application source (engine, local server, web interface, Windows window)
tests/        automated tests
packaging/    PyInstaller spec, Inno Setup script, icons and build script
scripts/      logo and splash image builder
Assets/       logo, splash image and README screenshots
```

Browser tests are skipped unless Node.js, Chromium and `playwright-core` are available.

## Roadmap

What is finished and what is left, in no fixed order and with no promised dates. Every item keeps the same rules: your files
stay on your computer, nothing changes before you confirm, and changes can be undone.

### Done

- [x] Tidy a folder, with a preview first and Undo afterwards
- [x] Duplicate files, similar photos, similar music, and joining video parts
- [x] Similar videos, matched from sampled frames
- [x] Photo categories (camera photos, screenshots, documents, graphics) using rules only
- [x] Free up space: see what takes room, with risk labels, then remove only what you choose
- [x] Removal that never hangs: progress window, minimize to a small notice, stop, and clear error messages
- [x] A holding folder for set-aside files, with where they went and how to bring them back
- [x] Drop a folder anywhere on the window to scan it
- [x] Scheduled routines, and resuming an interrupted scan
- [x] Grouped sidebar that collapses to icons, and visible feedback on every click
- [x] English, French, Spanish and Chinese
- [x] Windows installer and portable build (not code-signed yet)

### Next

- [ ] Watched folders: prepare a tidy preview when new files arrive in Downloads or another folder
- [ ] More things to clean up: empty folders, zero-size files and broken or unreadable files
- [ ] Never touch these: mark folders or files to skip in every scan
- [ ] Old and large files: files not opened in a long time, with risk labels
- [ ] Empty the Recycle Bin from inside Free up space
- [ ] Routine editing

### Then

- [ ] Savings shown before you commit, and a history of space freed over time
- [ ] Cloud-folder care: recognise online-only files, avoid downloading them during a scan, and warn that removing a synced file removes it online too
- [ ] Share your routines: export to a file and import on another computer
- [ ] Protected folder kinds: photo libraries, code projects and game folders protected by default
- [ ] Code signing, so Windows stops warning about the installer
- [ ] Review of the translations by native speakers, and more languages

### Later

- [ ] Native macOS app with its own window and icon, and Linux packages
- [ ] People and place categories for photos, recognised by a model that runs on your own computer
- [ ] Faster scans on Windows drives by reading the drive's file index directly
- [ ] Similar documents: near-copies of text and PDF files
- [ ] A command-line mode for scripting scans
- [ ] Network drives and external disks

## Known limitations

- Windows is the tested platform. macOS and Linux have had limited testing.
- The published installer and executable are not code-signed, so Windows SmartScreen warns.
- FFmpeg and Chromaprint are not bundled.
- Setting files aside does not free disk space until you empty it under Free up space.
- Free up space offers only known kinds of folders and files. The risk labels are guidance, not a guarantee: read the path
  before you remove something. Files sent to the Recycle Bin free space once the bin is emptied.
- Similar video matching samples a few frames, so edits between those frames can be missed.
- Similar photo and music results can contain false matches and can miss real ones.
- Translations have not been reviewed by native speakers, and some background messages are only in English.
- Power-loss durability has not been tested.

## Folder drops, scheduled routines, and interrupted scans

- Drop a folder onto a folder picker in the Windows desktop window to start a read-only scan. In a browser, a drop opens the folder chooser because browser file objects hide full local paths.
- Open **Schedule** on a saved routine to prepare a preview daily or on a weekday at the specified local time. Review and confirm the preview before any file moves. Schedules are saved locally. When Clustriva reopens, it prepares one catch-up preview for each overdue schedule.
- Choose **Resume scan** on **Home** or in **Recent activity** to restart an interrupted scan under its original job entry. The scan reads the folder again so the new results reflect its current contents. Interrupted file moves use the recovery panel.

## License and third-party acknowledgements

Clustriva is free software under the **GNU General Public License, version 2 or (at your option) any later version**
(GPL-2.0-or-later). The full text is in [LICENSE](LICENSE). The program comes with no warranty, as the licence explains.

Copyright (C) 2026 Joy Daniel.

**Name and logo.** The names "Clustriva" and "Mélo Technology", the logo and the screenshots in `Assets/` are the author's
branding. The software licence does not grant any right to use them. You may use the name to refer to this project
truthfully, but a modified version should not present itself as the official Clustriva or reuse the logo.

Third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The music comparison uses the
approach from [MeloShelf](https://github.com/Danieljucke/MeloShelf).
