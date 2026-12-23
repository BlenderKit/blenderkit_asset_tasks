"""Hand-over between the add-on jobs: the resolved download link and the results the reporter reads."""

from __future__ import annotations

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests
from helpers.testutils import ensure_src_on_path

ADDON = {
    "id": "version",
    "assetBaseId": "base",
    "name": "Addon",
    "dictParameters": {"extensionId": "ext", "other": "no"},
    "files": [
        {"fileType": "thumbnail", "downloadUrl": "https://example.invalid/thumbnail"},
        {"fileType": "zip_file", "downloadUrl": "https://example.invalid/zip"},
    ],
}
RESOLVED = {
    "id": "version",
    "assetBaseId": "base",
    "name": "Addon",
    "dictParameters": {"extensionId": "ext"},
    "files": [{"fileType": "zip_file", "url": "https://example.invalid/addon.zip?verify=1"}],
}


def import_report():
    ensure_src_on_path()
    with mock.patch.dict(os.environ, {"TEXTYBOT_API_KEY": "x", "ASSET_BASE_ID": "x"}):
        import test_addon_report

    return test_addon_report


def import_test_addon():
    ensure_src_on_path()
    with mock.patch.dict(os.environ, {"ASSET_BASE_ID": "base", "BLENDER_PATH": "blender"}):
        import test_addon

    return test_addon


class TestResolveAddon(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_src_on_path()
        import fetch_addon

        cls.fetch = fetch_addon

    def resolve(self, response: mock.Mock) -> dict:
        with mock.patch.object(self.fetch.download.requests, "get", return_value=response):
            return self.fetch.resolve_addon(copy.deepcopy(ADDON), "key")

    def test_passes_on_only_the_link_and_test_fields(self):
        response = mock.Mock(status_code=200, text="")
        response.json.return_value = {"filePath": "https://example.invalid/addon.zip?verify=1"}
        self.assertEqual(self.resolve(response), RESOLVED)

    def test_no_link_fails(self):
        with self.assertRaises(RuntimeError):
            self.resolve(mock.Mock(status_code=403, text=""))

    def test_connection_error_fails(self):
        error = requests.ConnectionError()
        with mock.patch.object(self.fetch.download.requests, "get", side_effect=error), self.assertRaises(RuntimeError):
            self.fetch.resolve_addon(copy.deepcopy(ADDON), "key")


class TestReadAddon(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.test_addon = import_test_addon()

    def read(self, asset_base_id: str, addon: dict | None) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "addon.json"
            if addon is not None:
                file.write_text(json.dumps(addon), encoding="utf-8")
            with mock.patch.object(self.test_addon.config, "ASSET_BASE_ID", asset_base_id):
                return self.test_addon.read_addon(file)

    def test_reads_the_resolved_add_on(self):
        self.assertEqual(self.read("base", RESOLVED), RESOLVED)

    def test_missing_data_or_another_add_on_fails(self):
        for asset_base_id, addon in (("base", None), ("other", RESOLVED)):
            with self.subTest(asset_base_id), self.assertRaisesRegex(RuntimeError, "fetch_addon.py"):
                self.read(asset_base_id, addon)

    def test_downloads_without_a_key(self):
        session = mock.MagicMock()
        response = session.return_value.__enter__.return_value.get.return_value
        response.headers = {"Content-Length": "2000"}
        response.iter_content.return_value = [b"x" * 2000]
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(self.test_addon.tempfile, "gettempdir", return_value=tmp),
            mock.patch.object(self.test_addon.download.requests, "Session", session),
            mock.patch.object(self.test_addon.send_to_bg, "send_to_bg") as send_to_bg,
        ):
            self.test_addon.test_addon(copy.deepcopy(RESOLVED), "blender")

        request = session.return_value.__enter__.return_value.get.call_args
        self.assertEqual(request.args, (RESOLVED["files"][0]["url"],))
        self.assertNotIn("Authorization", request.kwargs["headers"])
        self.assertTrue(send_to_bg.call_args.kwargs["asset_file_path"].endswith(".zip"))


class TestReadResults(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = import_report()

    def setUp(self) -> None:
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        os.chdir(self._tmp.name)
        Path("temp").mkdir()

    def tearDown(self) -> None:
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def write(self, release: str, content: str) -> Path:
        directory = Path("temp") / release
        directory.mkdir()
        file = directory / "test_addon_results.json"
        file.write_text(content, encoding="utf-8")
        return file

    def test_reads_results_of_each_release(self):
        self.write("blender-4.2", json.dumps({"install": "", "enabling": "boom", "disabling": ""}))
        self.write("blender-5", json.dumps({"install": ""}))
        self.write("blender-5.2", "{}")
        self.assertEqual(
            self.report.read_result_files(),
            {
                "blender-4.2": {"install": "", "enabling": "boom", "disabling": ""},
                "blender-5": {"install": ""},
                "blender-5.2": {},
            },
        )

    def test_rejects_unexpected_shapes(self):
        cases = {
            "unknown test": json.dumps({"install": "", "other": ""}),
            "not text": json.dumps({"install": {"a": 1}}),
            "not an object": json.dumps(["install"]),
            "too large": json.dumps({"install": "x" * (self.report.RESULT_MAX_BYTES + 1)}),
        }
        for label, content in cases.items():
            with self.subTest(label):
                self.write("blender-4.2", content)
                with self.assertRaises(ValueError):
                    self.report.read_result_files()
                (Path("temp") / "blender-4.2" / "test_addon_results.json").unlink()
                (Path("temp") / "blender-4.2").rmdir()

    def test_rejects_unexpected_directory(self):
        self.write("addon-input", "{}")
        with self.assertRaises(ValueError):
            self.report.read_result_files()

    def test_rejects_symlinked_results(self):
        outside = Path("outside.json")
        outside.write_text("{}", encoding="utf-8")
        directory = Path("temp") / "blender-4.2"
        directory.mkdir()
        (directory / "test_addon_results.json").symlink_to(outside.resolve())
        with self.assertRaises(ValueError):
            self.report.read_result_files()


class TestComment(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = import_report()

    def test_error_stays_in_a_short_code_block(self):
        comment = self.report.generate_comment(
            {"blender-4.2": {"enabling": "```\n[click](https://a.invalid)" + "x" * 5000}},
        )
        body = comment.split("failed:", 1)[1]
        self.assertTrue(body.startswith("\n```\n'''"))
        self.assertEqual(body.count("```"), 2)
        self.assertLess(len(comment), self.report.MESSAGE_MAX_CHARS + 500)


if __name__ == "__main__":
    unittest.main()
