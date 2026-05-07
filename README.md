[English](README.md) | [简体中文](README.zh-CN.md)

# macOS Live Wallpaper Downloader

macOS Live Wallpaper Downloader is a command-line tool for listing, downloading, and deleting the live wallpaper videos that ship with macOS.

It reads the built-in macOS wallpaper manifest, lists the available live wallpaper assets, shows which files are already present on disk, and lets you choose what to download or delete. It can run as an interactive script or as a non-interactive command tool.

## Highlights

- Detects the active wallpaper storage location automatically
- Supports both user-mode and legacy system-mode storage
- Lists categories, asset status, and file size
- Accepts single numbers, ranges, or an `All` option
- Downloads missing assets
- Deletes selected local assets
- Supports both interactive and command-based usage
- Can output structured JSON for automation

## Requirements

- macOS Sonoma or later
- Python 3
- Network access
- Administrator privileges only when the machine uses the legacy system folder

## Getting Started

### If This Mac Has Python

Place `macos_live_wallpaper_downloader.py` in any folder you want to use, open Terminal, change into that folder, and run:

```bash
python3 macos_live_wallpaper_downloader.py
```

If your Mac uses the legacy system folder, run:

```bash
sudo python3 macos_live_wallpaper_downloader.py
```

### If This Mac Does Not Have Python

Download a prebuilt release package, unzip it into any folder you want, and use:

- `macos-live-wallpaper-downloader`
- `macos-live-wallpaper-downloader.command`

For most users, the fastest path is to unzip the package and double-click `macos-live-wallpaper-downloader.command`.

## Using the Script

1. Pick a category, or choose `All`
2. Review the listed assets and their current status
3. Enter asset numbers using single values, ranges, or comma-separated values
4. Choose whether to download or delete the selected files
5. Confirm before the script makes any changes

## Command Mode

You can also use it without interactive prompts:

```bash
python3 macos_live_wallpaper_downloader.py list
python3 macos_live_wallpaper_downloader.py list --missing
python3 macos_live_wallpaper_downloader.py search beach
python3 macos_live_wallpaper_downloader.py search beach --json
python3 macos_live_wallpaper_downloader.py download --category Landscape --missing
python3 macos_live_wallpaper_downloader.py download --category Landscape --missing --parallel 6
python3 macos_live_wallpaper_downloader.py delete --id ASSET_ID -y
```
