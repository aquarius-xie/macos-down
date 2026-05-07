[English](README.md) | [简体中文](README.zh-CN.md)

# macOS Live Wallpaper Downloader

macOS Live Wallpaper Downloader 是一个用于列出、下载和删除 macOS 自带动态壁纸视频资源的命令行工具。

它会读取系统内置的壁纸清单，列出可用的动态壁纸资源，显示哪些文件已经在本地，并让你选择要下载或删除的内容。它既可以作为交互式脚本使用，也可以作为非交互命令工具使用。

## 特点

- 自动识别当前壁纸资源目录
- 同时支持用户目录模式和旧版系统目录模式
- 列出分类、资源状态和文件大小
- 支持单个编号、范围或 `All`
- 支持下载缺失资源
- 支持删除选中的本地资源
- 同时支持交互模式和命令模式
- 支持输出 JSON，方便自动化

## 要求

- macOS Sonoma 或更高版本
- Python 3
- 网络连接
- 只有在机器使用旧版系统目录时才需要管理员权限

## 开始使用

### 如果这台 Mac 已安装 Python

把 `macos_live_wallpaper_downloader.py` 放到任意目录，打开 Terminal，进入该目录后运行：

```bash
python3 macos_live_wallpaper_downloader.py
```

如果你的 Mac 使用的是旧版系统目录模式，请这样运行：

```bash
sudo python3 macos_live_wallpaper_downloader.py
```

### 如果这台 Mac 没有安装 Python

下载提供的预编译发布包，解压到任意目录后使用：

- `macos-live-wallpaper-downloader`
- `macos-live-wallpaper-downloader.command`

对大多数用户来说，最快的方式是解压后直接双击 `macos-live-wallpaper-downloader.command`。

## 交互模式

1. 选择一个分类，或者选择 `All`
2. 查看列出的资源以及当前状态
3. 输入资源编号，支持单个值、范围或逗号分隔
4. 选择下载或删除
5. 在实际修改前再次确认

## 命令模式

你也可以不用交互提示，直接在命令行里使用：

```bash
python3 macos_live_wallpaper_downloader.py list
python3 macos_live_wallpaper_downloader.py list --missing
python3 macos_live_wallpaper_downloader.py search beach
python3 macos_live_wallpaper_downloader.py search beach --json
python3 macos_live_wallpaper_downloader.py download --category Landscape --missing
python3 macos_live_wallpaper_downloader.py download --category Landscape --missing --parallel 6
python3 macos_live_wallpaper_downloader.py delete --id ASSET_ID -y
```
