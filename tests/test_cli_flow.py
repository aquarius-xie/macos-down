import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch


ROOT = pathlib.Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "macos_live_wallpaper_downloader.py"


def load_module():
    spec = importlib.util.spec_from_file_location(
        "macos_live_wallpaper_downloader", MODULE_PATH
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CliFlowTestCase(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.videos_path = self.tmpdir.name
        self.categories = [
            (
                "landscape",
                "Landscape",
                {
                    "id": "landscape",
                    "localizedNameKey": "category.landscape",
                    "subcategories": [],
                },
            )
        ]
        self.assets = [
            {
                "id": "asset-1",
                "label": "Beach",
                "url": "https://example.com/beach.mov",
                "ext": ".mov",
                "manifest_index": 0,
                "preferred_order": 1,
                "subcat_order": None,
                "group_order": None,
                "categories": {"landscape"},
                "subcategory_ids": set(),
            },
            {
                "id": "asset-2",
                "label": "Cliff",
                "url": "https://example.com/cliff.mov",
                "ext": ".mov",
                "manifest_index": 1,
                "preferred_order": 2,
                "subcat_order": None,
                "group_order": None,
                "categories": {"landscape"},
                "subcategory_ids": set(),
            },
        ]
        self.status = {
            "asset-1": {
                "existing": [],
                "content_length": 1024,
                "up_to_date": False,
            },
            "asset-2": {
                "existing": [],
                "content_length": 2048,
                "up_to_date": False,
            },
        }

    def tearDown(self):
        self.tmpdir.cleanup()

    def patch_load_state(self):
        return patch.object(
            self.module,
            "load_state",
            return_value=("user", self.videos_path, self.categories, self.assets),
        )

    def patch_status(self):
        return patch.object(self.module, "gather_status", return_value=self.status)

    def test_interactive_download_flow(self):
        captured = {}

        def fake_run_downloads(tasks, total_bytes, parallel=4):
            captured["tasks"] = tasks
            captured["total_bytes"] = total_bytes
            captured["parallel"] = parallel

        with self.patch_load_state(), self.patch_status():
            with patch.object(
                self.module,
                "run_downloads",
                side_effect=fake_run_downloads,
            ), patch.object(
                self.module,
                "maybe_kill_idleassetsd",
                return_value=None,
            ), patch.object(
                self.module,
                "input",
                side_effect=["1", "1-2", "d", "y"],
            ), patch.object(
                sys,
                "argv",
                ["macos_live_wallpaper_downloader.py"],
            ):
                self.module.main()

        self.assertEqual(len(captured["tasks"]), 2)
        self.assertEqual(captured["tasks"][0][0], "Beach")
        self.assertTrue(captured["tasks"][0][2].endswith("asset-1.mov"))
        self.assertEqual(captured["total_bytes"], 3072)

    def test_list_json_flow(self):
        with self.patch_load_state(), self.patch_status():
            with patch.object(
                sys,
                "argv",
                ["macos_live_wallpaper_downloader.py", "list", "--json"],
            ):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.module.main()

        payload = json.loads(output.getvalue())
        self.assertEqual(len(payload), 2)
        self.assertEqual(payload[0]["category"], "Landscape")
        self.assertFalse(payload[0]["downloaded"])

    def test_search_flow(self):
        with self.patch_load_state(), self.patch_status():
            with patch.object(
                sys,
                "argv",
                ["macos_live_wallpaper_downloader.py", "search", "cliff"],
            ):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.module.main()

        text = output.getvalue()
        self.assertIn("Cliff", text)
        self.assertNotIn("Beach", text)

    def test_noninteractive_download_flow(self):
        captured = {}

        def fake_run_downloads(tasks, total_bytes, parallel=4):
            captured["tasks"] = tasks
            captured["total_bytes"] = total_bytes
            captured["parallel"] = parallel

        with self.patch_load_state(), self.patch_status():
            with patch.object(
                self.module,
                "run_downloads",
                side_effect=fake_run_downloads,
            ), patch.object(
                sys,
                "argv",
                [
                    "macos_live_wallpaper_downloader.py",
                    "download",
                    "--id",
                    "asset-2",
                    "--parallel",
                    "2",
                    "-y",
                ],
            ):
                self.module.main()

        self.assertEqual(len(captured["tasks"]), 1)
        self.assertEqual(captured["tasks"][0][0], "Cliff")
        self.assertEqual(captured["total_bytes"], 2048)
        self.assertEqual(captured["parallel"], 2)

    def test_noninteractive_delete_flow(self):
        local_file = pathlib.Path(self.videos_path) / "asset-1.mov"
        local_file.write_bytes(b"demo")
        self.status["asset-1"]["existing"] = [str(local_file)]
        self.status["asset-1"]["content_length"] = 4
        self.status["asset-1"]["up_to_date"] = True

        with self.patch_load_state(), self.patch_status():
            with patch.object(
                sys,
                "argv",
                [
                    "macos_live_wallpaper_downloader.py",
                    "delete",
                    "--id",
                    "asset-1",
                    "-y",
                ],
            ):
                self.module.main()

        self.assertFalse(local_file.exists())

    def test_sync_flow(self):
        local_file = pathlib.Path(self.videos_path) / "asset-1.mov"
        local_file.write_bytes(b"demo")
        self.status["asset-1"]["existing"] = [str(local_file)]
        captured = {}

        def fake_sync_assets(videos_path, assets, status, verbose=True):
            captured["videos_path"] = videos_path
            captured["assets"] = assets
            return 1

        with self.patch_load_state(), self.patch_status():
            with patch.object(
                self.module,
                "sync_assets",
                side_effect=fake_sync_assets,
            ), patch.object(
                self.module,
                "refresh_wallpaper_state",
                return_value=None,
            ), patch.object(
                sys,
                "argv",
                [
                    "macos_live_wallpaper_downloader.py",
                    "sync",
                    "--id",
                    "asset-1",
                ],
            ):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.module.main()

        self.assertEqual(captured["videos_path"], self.videos_path)
        self.assertEqual(len(captured["assets"]), 1)
        self.assertEqual(captured["assets"][0]["id"], "asset-1")
        self.assertIn("Synced 1 files.", output.getvalue())

    def test_ctrl_c_exits_cleanly(self):
        with self.patch_load_state(), self.patch_status():
            with patch.object(
                self.module,
                "input",
                side_effect=KeyboardInterrupt,
            ), patch.object(
                sys,
                "argv",
                ["macos_live_wallpaper_downloader.py"],
            ):
                output = io.StringIO()
                with redirect_stdout(output):
                    with self.assertRaises(SystemExit) as exc:
                        self.module.cli()

        self.assertEqual(exc.exception.code, 130)
        self.assertIn("Cancelled.", output.getvalue())


if __name__ == "__main__":
    unittest.main()
