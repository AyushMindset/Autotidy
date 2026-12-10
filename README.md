# AutoTidy

A small, free, fully local automation for macOS that keeps **Downloads** and the **Desktop** tidy, with a desktop widget and a summary page.

| Desktop widget | Overview |
| --- | --- |
| <img src="docs/widget.png" width="260"> | <img src="docs/summary.png" width="520"> |

| Files | Clean up |
| --- | --- |
| <img src="docs/files.png" width="400"> | <img src="docs/cleanup.png" width="400"> |

*(Screenshots use sample data.)*

## What it does

- **Downloads:** new loose files are sorted into `Documents`, `Images`, `Videos`, `Audio`, `Archives`, `Installers` or `Code`, inside a month folder such as `Documents/2026-12`.
- **Desktop:** new screenshots are renamed like `Screenshot 2026-12-10 17.13.43.png` and moved to `Desktop/Screenshots/2026-12`.
- **Widget:** a card pinned to the wallpaper with a live clock, files cleaned this week, a 7-day chart and the latest files. Clicking it opens the summary in its own Mac window.
- **AutoTidy window** (opens when you click the widget), with three tabs:
  - **Overview:** weekly and all-time totals, a 7-day chart, and space used per file type.
  - **Files:** every sorted file, with search, type filters and sorting. Click a name to open it, **Show** to reveal it in Finder, **Delete** to move it to the Trash. Tick several files to trash them together.
  - **Clean up:** suggestions for what you may no longer need: exact duplicates, old installers, large files, old archives and old screenshots, with the space each group would free.
- **Buttons:** Tidy now, Undo last tidy-up, Open Downloads, and Pause or Resume auto-tidy.
- A browser copy is also saved as `Desktop/AutoTidy Summary.html` (view only).
- **Notifications:** one when files are sorted, and a weekly total.

Folders, unknown file types and unfinished downloads are never touched. AutoTidy never deletes anything on its own, and every move is logged so it can be undone.

## Requirements

- macOS on Apple silicon or Intel (developed against macOS 26)
- Apple's Command Line Tools (`xcode-select --install`), which provide `python3` and `swiftc`

No third-party apps or packages.

## Install

```bash
git clone https://github.com/AyushMindset/autotidy.git
cd autotidy
bash install.sh
```

The installer copies the script to `~/.autotidy`, builds the widget app there, and registers it to start at login. When macOS asks whether **AutoTidyWidget** may access Desktop and Downloads, click **Allow**.

By default only files that arrive after installation are sorted.

## Commands

```bash
# Preview, then sort everything already in Downloads
python3 ~/.autotidy/autotidy.py run --all --dry-run
python3 ~/.autotidy/autotidy.py run --all

# Put back the files from the last tidy-up
python3 ~/.autotidy/autotidy.py undo

# Rebuild and open the summary page
python3 ~/.autotidy/autotidy.py summary

# Stop AutoTidy (sorted files stay where they are)
bash uninstall.sh
```

## How it works

| File | Role |
| --- | --- |
| `autotidy.py` | Sorting, renaming, undo, stats, and the HTML for the widget and summary. Standard library only. |
| `widget.swift` | A small AppKit app: the desktop card, the AutoTidy window, and the bridge that carries button clicks (open, show, trash, tidy, undo, pause) from the page to macOS. It also runs `autotidy.py` every 20 seconds, so macOS file permissions are requested in the app's name. |
| `install.sh` / `uninstall.sh` | Build the widget with `swiftc` and add or remove its LaunchAgent. |

To change the categories or file types, edit `CATEGORIES` at the top of `autotidy.py` and run `bash install.sh` again.
