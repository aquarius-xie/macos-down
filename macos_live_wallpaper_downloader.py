import argparse
import http.client
import json
import locale
import os
import plistlib
import pwd
import shutil
import ssl
import sys
import threading
import time
import urllib.parse
from collections import defaultdict
from functools import partial
from multiprocessing.pool import ThreadPool


LEGACY_BASE = "/Library/Application Support/com.apple.idleassetsd"
LEGACY_ENTRIES = f"{LEGACY_BASE}/Customer/entries.json"
LEGACY_STRINGS = (
    f"{LEGACY_BASE}/Customer/TVIdleScreenStrings.bundle/en.lproj/Localizable.nocache.strings"
)
LEGACY_VIDEOS = f"{LEGACY_BASE}/Customer/4KSDR240FPS"
ASSET_URL_KEY = "url-4K-SDR-240FPS"
ACTION_DOWNLOAD = "download"
ACTION_DELETE = "delete"
DEFAULT_DOWNLOAD_THREADS = 4
PROGRESS_UPDATE_INTERVAL = 0.5
LAST_ETAG_XATTR = "user.LastETag"


def resolve_user_home():
    sudo_user = os.environ.get("SUDO_USER")
    if sudo_user and sudo_user != "root":
        try:
            return pwd.getpwnam(sudo_user).pw_dir
        except KeyError:
            return os.path.expanduser(f"~{sudo_user}")
    return os.path.expanduser("~")


HOME = resolve_user_home()
USER_BASE = os.path.join(
    HOME, "Library", "Application Support", "com.apple.wallpaper", "aerials"
)
USER_ENTRIES = os.path.join(USER_BASE, "manifest", "entries.json")
USER_LOCTABLE = os.path.join(
    USER_BASE,
    "manifest",
    "TVIdleScreenStrings.bundle",
    "Contents",
    "Resources",
    "Localizable.nocache.loctable",
)
USER_STRINGS = os.path.join(
    USER_BASE,
    "manifest",
    "TVIdleScreenStrings.bundle",
    "en.lproj",
    "Localizable.nocache.strings",
)
USER_VIDEOS = os.path.join(USER_BASE, "videos")


def detect_paths():
    strings_path = USER_LOCTABLE if os.path.isfile(USER_LOCTABLE) else USER_STRINGS
    if os.path.isfile(USER_ENTRIES) and os.path.isfile(strings_path):
        return ("user", USER_ENTRIES, strings_path, USER_VIDEOS)
    if os.path.isfile(LEGACY_ENTRIES) and os.path.isfile(LEGACY_STRINGS):
        return ("legacy", LEGACY_ENTRIES, LEGACY_STRINGS, LEGACY_VIDEOS)
    return None


def pick_loctable(raw):
    if raw and not isinstance(next(iter(raw.values())), dict):
        return raw
    system_locale = (locale.getlocale()[0] or "").replace("-", "_")
    parts = system_locale.split("_")
    candidates = [
        system_locale,
        "_".join(parts[:2]) if len(parts) >= 2 else "",
        parts[0] if parts else "",
        "en",
    ]
    for candidate in candidates:
        if candidate and candidate in raw:
            return raw[candidate]
    return next(iter(raw.values()), {})


def load_manifest(entries_path, strings_path):
    with open(entries_path) as file:
        entries = json.load(file)
    with open(strings_path, "rb") as file:
        strings = plistlib.load(file)
    if strings_path.endswith(".loctable"):
        strings = pick_loctable(strings)
    return entries, strings


def extract_categories(entries, strings):
    categories = []
    seen = set()
    for category in entries.get("categories", []):
        category_id = category.get("id")
        if not category_id or category_id in seen:
            continue
        seen.add(category_id)
        name = strings.get(category.get("localizedNameKey", ""), category_id)
        categories.append((category_id, name, category))
    return categories


def build_category_maps(categories):
    sub_to_parent = {}
    sub_order = {}
    rep_to_parent = {}
    for category_id, _, category in categories:
        for sub in category.get("subcategories", []):
            sub_id = sub.get("id")
            if sub_id:
                sub_to_parent[sub_id] = category_id
                order = sub.get("preferredOrder")
                if isinstance(order, int):
                    sub_order[sub_id] = order
            rep_id = sub.get("representativeAssetID")
            if rep_id:
                rep_to_parent[rep_id] = category_id
    return sub_to_parent, sub_order, rep_to_parent


def prepare_assets(entries, strings, categories):
    sub_to_parent, sub_order, rep_to_parent = build_category_maps(categories)
    top_level = {category_id for category_id, _, _ in categories}
    assets = {}
    order = []
    for asset in entries.get("assets", []):
        asset_id = asset.get("id")
        if not asset_id:
            continue
        if asset_id not in assets:
            order.append(asset_id)
        assets[asset_id] = asset

    prepared = []
    sub_group_min = {}
    linked_by_sub = defaultdict(list)
    for manifest_index, asset_id in enumerate(order):
        asset = assets[asset_id]
        label = strings.get(asset.get("localizedNameKey", ""), "")
        url = asset.get(ASSET_URL_KEY, "")
        if not label or not url:
            continue
        ext = os.path.splitext(urllib.parse.urlparse(url).path)[1]
        if not ext:
            continue

        category_ids = set()
        subcategory_ids = set()
        sub_orders = []

        for category_id in asset.get("categories") or []:
            category_ids.add(category_id)
            parent = sub_to_parent.get(category_id)
            if parent:
                category_ids.add(parent)
            if category_id in sub_order:
                sub_orders.append(sub_order[category_id])

        for sub_id in asset.get("subcategories") or []:
            category_ids.add(sub_id)
            subcategory_ids.add(sub_id)
            parent = sub_to_parent.get(sub_id)
            if parent:
                category_ids.add(parent)
            if sub_id in sub_order:
                sub_orders.append(sub_order[sub_id])

        if not category_ids & top_level:
            implied_parent = rep_to_parent.get(asset_id)
            if implied_parent:
                category_ids.add(implied_parent)

        preferred_order = asset.get("preferredOrder")
        preferred_order = preferred_order if isinstance(preferred_order, int) else None
        item = {
            "id": asset_id,
            "label": label,
            "url": url,
            "ext": ext,
            "manifest_index": manifest_index,
            "preferred_order": preferred_order,
            "subcat_order": min(sub_orders) if sub_orders else None,
            "group_order": None,
            "categories": category_ids,
            "subcategory_ids": subcategory_ids,
        }
        prepared.append(item)

        for sub_id in subcategory_ids:
            linked_by_sub[sub_id].append(item)

        if preferred_order is not None:
            for sub_id in subcategory_ids:
                current = sub_group_min.get(sub_id)
                if current is None or preferred_order < current:
                    sub_group_min[sub_id] = preferred_order
                    for linked in linked_by_sub[sub_id]:
                        values = [
                            sub_group_min[s]
                            for s in linked["subcategory_ids"]
                            if s in sub_group_min
                        ]
                        linked["group_order"] = min(values) if values else None

        values = [sub_group_min[s] for s in subcategory_ids if s in sub_group_min]
        item["group_order"] = min(values) if values else None

    return prepared


def sort_key(asset):
    sentinel = 1_000_000
    return (
        asset["group_order"] if isinstance(asset["group_order"], int) else sentinel,
        asset["subcat_order"] if isinstance(asset["subcat_order"], int) else sentinel,
        asset["preferred_order"]
        if isinstance(asset["preferred_order"], int)
        else sentinel + asset["manifest_index"],
        asset["manifest_index"],
    )


def format_bytes(size):
    if size is None:
        return "-"
    if size == 1:
        return "1 byte"
    for factor, suffix in (
        (1 << 50, "PB"),
        (1 << 40, "TB"),
        (1 << 30, "GB"),
        (1 << 20, "MB"),
        (1 << 10, "KB"),
        (1, "bytes"),
    ):
        if size >= factor:
            return f"{size / factor:.2f} {suffix}"
    return "0 bytes"


def as_int(value):
    try:
        return int(value)
    except ValueError:
        return -1


def parse_selection(raw, max_choice):
    chosen = set()
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        if "-" in token:
            start_raw, end_raw = token.split("-", 1)
            start = as_int(start_raw.strip())
            end = as_int(end_raw.strip())
            if start <= 0 or end <= 0 or start > end:
                continue
            for value in range(start, end + 1):
                if 1 <= value <= max_choice:
                    chosen.add(value)
        else:
            value = as_int(token)
            if 1 <= value <= max_choice:
                chosen.add(value)
    return chosen


def connect(parsed_url):
    if parsed_url.scheme == "https":
        return http.client.HTTPSConnection(
            parsed_url.netloc, context=ssl._create_unverified_context()
        )
    return http.client.HTTPConnection(parsed_url.netloc)


def fetch_remote_metadata(url):
    parsed = urllib.parse.urlparse(url)
    conn = connect(parsed)
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    try:
        conn.request("HEAD", path)
        response = conn.getresponse()
        return {
            "content_length": int(response.getheader("Content-Length", -1)),
            "etag": response.getheader("ETag"),
        }
    finally:
        conn.close()


def get_content_length(url):
    return fetch_remote_metadata(url)["content_length"]


def existing_files(videos_path, asset_id, ext):
    path = os.path.join(videos_path, f"{asset_id}{ext}")
    return [path] if os.path.isfile(path) else []


def set_xattr(path, name, value):
    if not value:
        return
    try:
        os.setxattr(path, name, value.encode("utf-8"))
    except (AttributeError, OSError):
        pass


def remove_xattr(path, name):
    try:
        os.removexattr(path, name)
    except (AttributeError, OSError):
        pass


def apply_wallpaper_metadata(path, etag=None):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    if etag:
        set_xattr(path, LAST_ETAG_XATTR, etag)
    remove_xattr(path, "com.apple.provenance")


def assess_status(task):
    asset_id, url, existing = task
    content_length = get_content_length(url)
    if content_length <= 0:
        content_length = None
    up_to_date = False
    if content_length is not None:
        for path in existing:
            if os.path.getsize(path) == content_length:
                up_to_date = True
                break
    elif existing:
        up_to_date = True
    return asset_id, content_length, up_to_date


def gather_status(videos_path, assets, verbose=True):
    if verbose:
        print("\nGathering asset status...", end="", flush=True)
    status = {}
    tasks = []
    for asset in assets:
        existing = existing_files(videos_path, asset["id"], asset["ext"])
        status[asset["id"]] = {
            "existing": existing,
            "content_length": None,
            "up_to_date": False,
        }
        tasks.append((asset["id"], asset["url"], existing))

    pool = ThreadPool()
    completed = 0
    try:
        for asset_id, content_length, up_to_date in pool.imap_unordered(
            assess_status, tasks
        ):
            status[asset_id]["content_length"] = content_length
            status[asset_id]["up_to_date"] = up_to_date
            completed += 1
            if verbose and completed % 5 == 0:
                print(".", end="", flush=True)
    finally:
        pool.close()
        pool.join()
    if verbose:
        print("done.\n")
    return status


def status_size(status_item):
    size = status_item["content_length"]
    if size is None and status_item["existing"]:
        try:
            size = os.path.getsize(status_item["existing"][0])
        except OSError:
            size = None
    return size


def category_name_map(categories):
    return {category_id: name for category_id, name, _ in categories}


def primary_category(asset, categories):
    for category_id, name, _ in categories:
        if category_id in asset["categories"]:
            return category_id, name
    return None, "Other"


def build_output_rows(assets, categories, status=None):
    rows = []
    for asset in sorted(assets, key=sort_key):
        item_status = status.get(asset["id"]) if status else None
        size = status_size(item_status) if item_status else None
        category_id, category_name = primary_category(asset, categories)
        rows.append(
            {
                "id": asset["id"],
                "label": asset["label"],
                "category_id": category_id,
                "category": category_name,
                "downloaded": bool(item_status and item_status["up_to_date"]),
                "size_bytes": size,
                "size": format_bytes(size),
                "url": asset["url"],
                "ext": asset["ext"],
            }
        )
    return rows


def print_table(rows):
    if not rows:
        print("No matching assets.")
        return
    label_width = max(len(row["label"]) for row in rows)
    category_width = max(len(row["category"]) for row in rows)
    size_width = max(len(row["size"]) for row in rows)
    id_width = max(len(row["id"]) for row in rows)
    for row in rows:
        downloaded = "downloaded" if row["downloaded"] else ""
        print(
            f"{row['id'].ljust(id_width)}  "
            f"{row['label'].ljust(label_width)}  "
            f"{row['category'].ljust(category_width)}  "
            f"{downloaded.ljust(10)}  "
            f"{row['size'].rjust(size_width)}"
        )


def render_interactive_assets(
    assets, categories, selected_category_id, selected_category_name, status
):
    grouped = []
    rows = []
    index = 1

    def make_row(asset):
        nonlocal index
        item = status[asset["id"]]
        row = {
            "index": index,
            "asset": asset,
            "label": asset["label"],
            "status": "downloaded" if item["up_to_date"] else "",
            "size": format_bytes(status_size(item)),
        }
        rows.append(row)
        index += 1
        return row

    if selected_category_id:
        grouped.append((selected_category_name, [make_row(asset) for asset in sorted(assets, key=sort_key)]))
    else:
        seen = set()
        for category_id, category_name, _ in categories:
            current_assets = [
                asset
                for asset in assets
                if category_id in asset["categories"] and asset["id"] not in seen
            ]
            if not current_assets:
                continue
            current_rows = []
            for asset in sorted(current_assets, key=sort_key):
                current_rows.append(make_row(asset))
                seen.add(asset["id"])
            grouped.append((category_name, current_rows))
        remaining = [asset for asset in assets if asset["id"] not in seen]
        if remaining:
            grouped.append(("Other", [make_row(asset) for asset in sorted(remaining, key=sort_key)]))

    all_rows = [row for _, group_rows in grouped for row in group_rows]
    if not all_rows:
        return []

    index_width = len(str(all_rows[-1]["index"]))
    label_width = max(len(row["label"]) for row in all_rows)
    size_width = max(len(row["size"]) for row in all_rows)
    for group_name, group_rows in grouped:
        print(group_name)
        for row in group_rows:
            print(
                f"{str(row['index']).rjust(index_width)}. "
                f"{row['label'].ljust(label_width)}  "
                f"{row['status'].ljust(10)}  "
                f"{row['size'].rjust(size_width)}"
            )
        print()
    return all_rows


def filter_assets(assets, categories, category=None, search=None, ids=None):
    category_map = category_name_map(categories)
    selected_ids = set(ids or [])
    category_filter = category.lower() if category else None
    search_filter = search.lower() if search else None
    filtered = []
    for asset in assets:
        if selected_ids and asset["id"] not in selected_ids:
            continue
        if category_filter:
            matched = False
            for category_id in asset["categories"]:
                category_name = category_map.get(category_id, "")
                if (
                    category_filter == category_id.lower()
                    or category_filter == category_name.lower()
                ):
                    matched = True
                    break
            if not matched:
                continue
        if search_filter:
            haystack = f"{asset['id']} {asset['label']}".lower()
            if search_filter not in haystack:
                continue
        filtered.append(asset)
    return filtered


def filter_missing(assets, status, missing_only):
    if not missing_only:
        return assets
    return [asset for asset in assets if not status[asset["id"]]["up_to_date"]]


def choose_assets_for_action(assets, status, ids=None, category=None, search=None, missing=False):
    selected = filter_assets(assets, CATEGORIES, category=category, search=search, ids=ids)
    selected = filter_missing(selected, status, missing)
    return selected


def json_dump(data):
    print(json.dumps(data, indent=2, ensure_ascii=False))


def build_task_lists(videos_path, assets, status, action):
    downloads = []
    deletes = []
    total_bytes = 0
    seen_delete_paths = set()
    for asset in assets:
        item_status = status[asset["id"]]
        existing = item_status["existing"] or existing_files(
            videos_path, asset["id"], asset["ext"]
        )
        if action == ACTION_DOWNLOAD:
            if item_status["up_to_date"]:
                continue
            downloads.append(
                (
                    asset["label"],
                    asset["url"],
                    os.path.join(videos_path, f"{asset['id']}{asset['ext']}"),
                    item_status["content_length"],
                )
            )
            if isinstance(item_status["content_length"], int):
                total_bytes += item_status["content_length"]
            continue

        for path in existing:
            if path in seen_delete_paths:
                continue
            seen_delete_paths.add(path)
            deletes.append((asset["label"], path))
            total_bytes += os.path.getsize(path)
    return (downloads if action == ACTION_DOWNLOAD else deletes), total_bytes


def download_file(task, progress=None):
    label, url, path = task[:3]
    parsed = urllib.parse.urlparse(url)
    conn = connect(parsed)
    path_url = parsed.path or "/"
    if parsed.query:
        path_url = f"{path_url}?{parsed.query}"
    task_state = None
    task_key = None
    if progress:
        task_key = path
        with progress["lock"]:
            task_state = progress["tasks"][task_key]
            task_state["status"] = "downloading"
            task_state["started_at"] = time.time()
    try:
        conn.request("GET", path_url)
        response = conn.getresponse()
        if response.status != 200:
            raise Exception(f"Failed to download {label}: {response.status}")
        etag = response.getheader("ETag")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as file:
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                file.write(chunk)
                if progress:
                    with progress["lock"]:
                        progress["bytes"] += len(chunk)
                        task_state["bytes"] += len(chunk)
        apply_wallpaper_metadata(path, etag=etag)
    finally:
        if progress:
            with progress["lock"]:
                progress["completed"] += 1
                if task_state:
                    task_state["status"] = "done"
        conn.close()
    return label


def render_progress(progress):
    task_states = list(progress["tasks"].values())
    total_downloaded = progress["bytes"]
    total_files = progress["total_files"]
    completed = progress["completed"]
    total_bytes = progress["total_bytes"]
    lines = []
    for task_state in task_states:
        downloaded = task_state["bytes"]
        total = task_state["total_bytes"]
        elapsed = max(time.time() - task_state["started_at"], 0.001)
        speed = downloaded / elapsed if downloaded > 0 else 0
        percent = downloaded / total * 100 if total else 0
        status = task_state["status"]
        prefix = "done " if status == "done" else "down "
        line = (
            f"  {prefix}{task_state['label']}: "
            f"{format_bytes(downloaded)}"
        )
        if total:
            line += f" / {format_bytes(total)} ({percent:.1f}%)"
        line += f"  {format_bytes(int(speed))}/s"
        lines.append(line)

    overall = f"  total: {completed}/{total_files} files, {format_bytes(total_downloaded)}"
    if total_bytes:
        overall += f" / {format_bytes(total_bytes)} ({(total_downloaded / total_bytes) * 100:.1f}%)"
    lines.append(overall)
    return lines


def progress_reporter(progress, stop_event):
    if not progress["tty"]:
        return
    previous_line_count = 0
    while not stop_event.wait(PROGRESS_UPDATE_INTERVAL):
        with progress["lock"]:
            lines = render_progress(progress)
        if previous_line_count:
            print(f"\x1b[{previous_line_count}F", end="")
        for line in lines:
            print(f"\r{line}\x1b[K")
        previous_line_count = len(lines)
        sys.stdout.flush()


def run_downloads(tasks, total_bytes, parallel=DEFAULT_DOWNLOAD_THREADS):
    started_at = time.time()
    print("\nDownloading...")
    worker_count = max(1, min(parallel, len(tasks)))
    task_states = {}
    for task in tasks:
        label, _, path, expected_size = task
        task_states[path] = {
            "label": label,
            "bytes": 0,
            "total_bytes": expected_size or 0,
            "status": "queued",
            "started_at": started_at,
        }
    progress = {
        "lock": threading.Lock(),
        "bytes": 0,
        "completed": 0,
        "total_files": len(tasks),
        "total_bytes": total_bytes,
        "tasks": task_states,
        "tty": sys.stdout.isatty(),
    }
    stop_event = threading.Event()
    reporter = threading.Thread(
        target=progress_reporter, args=(progress, stop_event), daemon=True
    )
    reporter.start()
    pool = ThreadPool(processes=worker_count)
    try:
        worker = partial(download_file, progress=progress)
        for result in pool.imap_unordered(worker, tasks):
            print(f"  Downloaded '{result}'")
    finally:
        pool.close()
        pool.join()
        stop_event.set()
        reporter.join(timeout=1)
    with progress["lock"]:
        lines = render_progress(progress)
    if progress["tty"]:
        if lines:
            print(f"\x1b[{len(lines)}F", end="")
        for line in lines:
            print(f"\r{line}\x1b[K")
    else:
        for line in lines:
            print(line)
    print(f"\nDownloaded {len(tasks)} files in {time.time() - started_at:.1f}s.")


def run_deletes(tasks):
    print("\nDeleting...")
    deleted = 0
    for label, path in tasks:
        if not os.path.isfile(path):
            continue
        os.remove(path)
        deleted += 1
        print(f"  Deleted '{label}'")
    print(f"\nDeleted {deleted} files.")


def require_storage():
    detected = detect_paths()
    if not detected:
        print("Unable to locate wallpaper manifests.")
        sys.exit(1)
    storage_mode, entries_path, strings_path, videos_path = detected
    if storage_mode == "legacy" and os.geteuid() != 0:
        print(f'Please run as admin: sudo python3 "{__file__}"')
        sys.exit(1)
    return storage_mode, entries_path, strings_path, videos_path


def load_state():
    storage_mode, entries_path, strings_path, videos_path = require_storage()
    entries, strings = load_manifest(entries_path, strings_path)
    categories = extract_categories(entries, strings)
    assets = prepare_assets(entries, strings, categories)
    if not categories:
        print("No categories found.")
        sys.exit(1)
    if not assets:
        print("No assets found.")
        sys.exit(1)
    return storage_mode, videos_path, categories, assets


def maybe_kill_idleassetsd(storage_mode):
    if storage_mode != "legacy":
        return
    if (
        input("\nKill idleassetsd to update download status in Settings? (y/n) ")
        .strip()
        .lower()
        == "y"
    ):
        os.system("killall idleassetsd")
        print("Killed idleassetsd.")


def refresh_wallpaper_state(storage_mode):
    if storage_mode == "legacy":
        maybe_kill_idleassetsd(storage_mode)
        return
    os.system("killall WallpaperAerialsExtension >/dev/null 2>&1")
    os.system("killall WallpaperSettingsExtension >/dev/null 2>&1")
    print("Refreshed wallpaper state.")


def sync_assets(videos_path, assets, status, verbose=True):
    synced = 0
    for asset in assets:
        item_status = status[asset["id"]]
        existing = item_status["existing"] or existing_files(
            videos_path, asset["id"], asset["ext"]
        )
        if not existing:
            continue
        metadata = fetch_remote_metadata(asset["url"])
        for path in existing:
            apply_wallpaper_metadata(path, etag=metadata.get("etag"))
            synced += 1
            if verbose:
                print(f"  Synced '{asset['label']}'")
    return synced


def interactive_mode(storage_mode, videos_path, categories, assets):
    print("macOS Live Wallpaper Downloader")
    print("-----------------")
    print()

    category_counts = defaultdict(int)
    top_level = {category_id for category_id, _, _ in categories}
    for asset in assets:
        for category_id in asset["categories"] & top_level:
            category_counts[category_id] += 1

    number_width = len(str(len(categories) + 1))
    name_width = max([len(name) for _, name, _ in categories] + [len("All")])
    for index, (category_id, category_name, _) in enumerate(categories, start=1):
        print(
            f"{str(index).rjust(number_width)}. "
            f"{category_name.ljust(name_width)}  ({category_counts.get(category_id, 0)})"
        )
    print(
        f"{str(len(categories) + 1).rjust(number_width)}. "
        f"{'All'.ljust(name_width)}  ({len(assets)})"
    )

    category_index = as_int(input("\nCategory number? "))
    if category_index < 1 or category_index > len(categories) + 1:
        print("\nNo category selected.")
        return

    selected_category_id = (
        categories[category_index - 1][0] if category_index <= len(categories) else None
    )
    selected_category_name = (
        categories[category_index - 1][1] if category_index <= len(categories) else "All"
    )
    applicable_assets = [
        asset
        for asset in assets
        if not selected_category_id or selected_category_id in asset["categories"]
    ]
    if not applicable_assets:
        print("\nNo assets available for the selected category.")
        return

    status = gather_status(videos_path, applicable_assets, verbose=True)
    rows = render_interactive_assets(
        applicable_assets,
        categories,
        selected_category_id,
        selected_category_name,
        status,
    )
    if not rows:
        print("No assets available.")
        return

    index_to_asset = {row["index"]: row["asset"] for row in rows}
    max_index = len(index_to_asset)
    print(f"{max_index + 1}. All")

    raw_selection = input("\nAsset numbers? (ranges/comma-separated, e.g. 1-4,8) ").strip()
    if not raw_selection:
        print("\nNo assets selected.")
        return
    selected_indices = parse_selection(raw_selection, max_index + 1)
    if max_index + 1 in selected_indices:
        selected_indices = set(index_to_asset.keys())
    else:
        selected_indices = {index for index in selected_indices if 1 <= index <= max_index}
    if not selected_indices:
        print("\nNo assets selected.")
        return

    selected_assets = [index_to_asset[index] for index in sorted(selected_indices)]
    action_input = input("\n(d)Download or (x)delete? (d/x) ").strip().lower()
    if action_input == "d":
        action = ACTION_DOWNLOAD
    elif action_input == "x":
        action = ACTION_DELETE
    else:
        print("\nNo action selected.")
        return

    tasks, total_bytes = build_task_lists(videos_path, selected_assets, status, action)
    if not tasks:
        print(f"\nNothing to {action}.")
        return

    free_space = shutil.disk_usage("/").free
    print()
    print(f"Available space: {format_bytes(free_space)}")
    print(f"Files to {action} ({len(tasks)}): {format_bytes(total_bytes)}")
    if action == ACTION_DOWNLOAD and total_bytes > free_space:
        print("Not enough disk space to download all files.")
        return
    if input(f"{action.capitalize()} files? (y/n) ").strip().lower() != "y":
        return

    if action == ACTION_DOWNLOAD:
        run_downloads(tasks, total_bytes)
    else:
        run_deletes(tasks)
    refresh_wallpaper_state(storage_mode)
    print("\nDone.")


def command_list(videos_path, categories, assets, args):
    selected = filter_assets(assets, categories, category=args.category)
    status = gather_status(videos_path, selected, verbose=not args.json)
    selected = filter_missing(selected, status, args.missing)
    rows = build_output_rows(selected, categories, status)
    if args.json:
        json_dump(rows)
        return
    print_table(rows)


def command_search(videos_path, categories, assets, args):
    selected = filter_assets(
        assets, categories, category=args.category, search=args.query
    )
    status = gather_status(videos_path, selected, verbose=not args.json)
    selected = filter_missing(selected, status, args.missing)
    rows = build_output_rows(selected, categories, status)
    if args.json:
        json_dump(rows)
        return
    print_table(rows)


def command_action(storage_mode, videos_path, assets, args, action):
    status = gather_status(videos_path, assets, verbose=not args.yes)
    selected = filter_assets(
        assets,
        CATEGORIES,
        category=args.category,
        search=getattr(args, "query", None),
        ids=args.id,
    )
    selected = filter_missing(selected, status, args.missing)
    tasks, total_bytes = build_task_lists(videos_path, selected, status, action)
    if not tasks:
        print(f"Nothing to {action}.")
        return

    free_space = shutil.disk_usage("/").free
    print(f"Selected assets: {len(selected)}")
    print(f"Files to {action}: {len(tasks)}")
    print(f"Total size: {format_bytes(total_bytes)}")
    if action == ACTION_DOWNLOAD:
        print(f"Available space: {format_bytes(free_space)}")
        if total_bytes > free_space:
            print("Not enough disk space to download all files.")
            return
    if not args.yes:
        if input(f"{action.capitalize()} files? (y/n) ").strip().lower() != "y":
            return
    if action == ACTION_DOWNLOAD:
        run_downloads(tasks, total_bytes, parallel=args.parallel)
    else:
        run_deletes(tasks)
    refresh_wallpaper_state(storage_mode)


def command_sync(storage_mode, videos_path, assets, args):
    status = gather_status(videos_path, assets, verbose=not args.json)
    selected = filter_assets(
        assets,
        CATEGORIES,
        category=args.category,
        search=args.query,
        ids=args.id,
    )
    synced = sync_assets(videos_path, selected, status, verbose=not args.json)
    refresh_wallpaper_state(storage_mode)
    if args.json:
        json_dump({"synced_files": synced})
        return
    print(f"Synced {synced} files.")


def build_parser():
    parser = argparse.ArgumentParser(
        description="Manage macOS live wallpaper videos."
    )
    subparsers = parser.add_subparsers(dest="command")

    list_parser = subparsers.add_parser("list", help="List wallpaper assets")
    list_parser.add_argument("--category", help="Filter by category id or name")
    list_parser.add_argument("--missing", action="store_true", help="Show only missing assets")
    list_parser.add_argument("--json", action="store_true", help="Output JSON")

    search_parser = subparsers.add_parser("search", help="Search wallpaper assets")
    search_parser.add_argument("query", help="Search by asset name or id")
    search_parser.add_argument("--category", help="Filter by category id or name")
    search_parser.add_argument("--missing", action="store_true", help="Show only missing assets")
    search_parser.add_argument("--json", action="store_true", help="Output JSON")

    download_parser = subparsers.add_parser("download", help="Download matching assets")
    download_parser.add_argument("--id", action="append", help="Asset id to download")
    download_parser.add_argument("--category", help="Filter by category id or name")
    download_parser.add_argument("--search", dest="query", help="Filter by name or id substring")
    download_parser.add_argument("--missing", action="store_true", help="Download only missing assets")
    download_parser.add_argument(
        "--parallel",
        type=int,
        default=DEFAULT_DOWNLOAD_THREADS,
        help="Number of concurrent downloads",
    )
    download_parser.add_argument("-y", "--yes", action="store_true", help="Skip confirmation")

    delete_parser = subparsers.add_parser("delete", help="Delete matching local assets")
    delete_parser.add_argument("--id", action="append", help="Asset id to delete")
    delete_parser.add_argument("--category", help="Filter by category id or name")
    delete_parser.add_argument("--search", dest="query", help="Filter by name or id substring")
    delete_parser.add_argument("--missing", action="store_true", help="Keep already-downloaded filter logic consistent")
    delete_parser.add_argument("-y", "--yes", action="store_true", help="Skip confirmation")

    sync_parser = subparsers.add_parser("sync", help="Sync local wallpaper state")
    sync_parser.add_argument("--id", action="append", help="Asset id to sync")
    sync_parser.add_argument("--category", help="Filter by category id or name")
    sync_parser.add_argument("--search", dest="query", help="Filter by name or id substring")
    sync_parser.add_argument("--json", action="store_true", help="Output JSON")
    return parser


def main():
    global CATEGORIES

    storage_mode, videos_path, categories, assets = load_state()
    CATEGORIES = categories

    parser = build_parser()
    args = parser.parse_args()
    if not args.command:
        interactive_mode(storage_mode, videos_path, categories, assets)
        return
    if args.command == "list":
        command_list(videos_path, categories, assets, args)
        return
    if args.command == "search":
        command_search(videos_path, categories, assets, args)
        return
    if args.command == "download":
        command_action(storage_mode, videos_path, assets, args, ACTION_DOWNLOAD)
        return
    if args.command == "delete":
        command_action(storage_mode, videos_path, assets, args, ACTION_DELETE)
        return
    if args.command == "sync":
        command_sync(storage_mode, videos_path, assets, args)


def cli():
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled.")
        raise SystemExit(130)


if __name__ == "__main__":
    cli()
