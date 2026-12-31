"""Tests for picking, publishing and resuming in generate_proxors."""

from __future__ import annotations

import importlib
import json
import os
import tempfile
import unittest
from typing import Any
from unittest import mock

from helpers.testutils import ensure_src_on_path

ensure_src_on_path()

from blenderkit_server_utils import config, download, search, send_to_bg, upload  # noqa: E402


def _import_generate_proxors() -> Any:
    """Import generate_proxors, which validates env at import time."""
    with (
        mock.patch.dict(os.environ, {"BLENDERKIT_API_KEY": "test-key"}),
        mock.patch.object(config, "BLENDER_PATH", "/opt/blender/blender"),
    ):
        return importlib.import_module("generate_proxors")


generate_proxors = _import_generate_proxors()


def _asset(base_id: str = "base-id", *filetypes: str, **dict_parameters: str) -> dict[str, Any]:
    return {
        "id": f"{base_id}-version",
        "assetBaseId": base_id,
        "name": base_id,
        "files": [{"fileType": filetype} for filetype in filetypes],
        "dictParameters": dict_parameters,
    }


class ProxorTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.output_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.output_dir.cleanup)
        self._patch(generate_proxors, "OUTPUT_DIR", new=self.output_dir.name)
        self._patch(generate_proxors, "SKIP_UPDATE", new=False)
        self._patch(config, "ASSET_BASE_IDS", new=[])
        self._patch(config, "MAX_ASSET_COUNT", new=1000)
        self._patch(config, "PROCESS_TIME_BUDGET_SECONDS", new=0)
        self.upload = self._patch(upload, "upload_resolutions")
        self.patch_parameter = self._patch(upload, "patch_individual_parameter")
        self.delete_parameter = self._patch(upload, "delete_individual_parameter", return_value=True)
        self.search = self._patch(search, "get_search_paginated")
        self.download = self._patch(download, "download_asset", side_effect=self._download)
        self.send_to_bg = self._patch(send_to_bg, "send_to_bg", side_effect=self._blender)
        self.work_dirs: list[str] = []
        self.summary_path = os.path.join(self.output_dir.name, "summary.md")
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("GITHUB_STEP_SUMMARY", None)

    def _patch(self, target: Any, name: str, **kwargs: Any) -> Any:
        patch = mock.patch.object(target, name, **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def _download(self, _asset_data: dict[str, Any], *, directory: str, **_kwargs: Any) -> str:
        self.work_dirs.append(directory)
        return os.path.join(directory, "asset.blend")

    def _blender(self, *_args: Any, temp_folder: str, result_path: str, **_kwargs: Any) -> send_to_bg.BlenderRun:
        prxc = os.path.join(temp_folder, "asset.prxc")
        with open(prxc, "wb") as f:
            f.write(b"proxor")
        with open(result_path, "w", encoding="utf-8") as f:
            json.dump([{"type": "prxc", "index": 0, "file_path": prxc}], f)
        return send_to_bg.BlenderRun(0)


class GenerateTests(ProxorTestCase):
    def test_uploads_then_clears_the_old_error_and_the_disk(self) -> None:
        asset = _asset("a", "blend", prxcGeneratedError="crashed")

        self.assertEqual(generate_proxors.generate_prxc(asset, "key", ""), "")

        ((files, _asset_data), _kwargs) = self.upload.call_args
        self.assertEqual([f["type"] for f in files], ["prxc"])
        self.delete_parameter.assert_called_once()
        self.patch_parameter.assert_not_called()
        self.assertFalse(os.path.exists(self.work_dirs[0]))

    def test_downloads_the_smallest_file_with_full_geometry(self) -> None:
        generate_proxors.generate_prxc(_asset("a", "blend", "gltf", "resolution_2K", "resolution_1K"), "key", "")

        self.assertEqual(self.download.call_args.kwargs["filetype"], "resolution_1K")

    def test_falls_back_to_the_original_when_a_resolution_cannot_be_downloaded(self) -> None:
        self.download.side_effect = lambda _a, *, filetype, directory, **_k: directory if filetype == "blend" else None

        self.assertEqual(generate_proxors.generate_prxc(_asset("a", "blend", "resolution_1K"), "key", ""), "")

    def test_a_blender_failure_is_recorded_and_not_uploaded(self) -> None:
        self.send_to_bg.side_effect = None
        self.send_to_bg.return_value = send_to_bg.BlenderRun(22)

        error = generate_proxors.generate_prxc(_asset("a", "blend"), "key", "")

        self.assertEqual(error, "bg_returncode=22")

        self.assertEqual(self.patch_parameter.call_args.kwargs["param_name"], "prxcGeneratedError")
        self.upload.assert_not_called()

    def test_skip_update_keeps_the_file_and_changes_nothing_on_the_server(self) -> None:
        self._patch(generate_proxors, "SKIP_UPDATE", new=True)

        self.assertEqual(generate_proxors.generate_prxc(_asset("a", "blend"), "key", ""), "")

        self.assertEqual(os.listdir(self.output_dir.name), ["a.prxc"])
        self.upload.assert_not_called()
        self.patch_parameter.assert_not_called()
        self.delete_parameter.assert_not_called()


class FindAssetsTests(ProxorTestCase):
    def test_searches_again_until_nothing_new_turns_up(self) -> None:
        a, b, c = _asset("a"), _asset("b"), _asset("c")
        # Outdated and missing, three rounds: "a" keeps failing and stays in the results.
        self.search.side_effect = [[a, b], [], [a, c], [], [a], []]

        found = [asset["assetBaseId"] for asset in generate_proxors.find_assets()]

        self.assertEqual(found, ["a", "b", "c"])

    def test_stops_at_the_maximum_count(self) -> None:
        self._patch(config, "MAX_ASSET_COUNT", new=2)
        self.search.return_value = [_asset("a"), _asset("b"), _asset("c")]

        self.assertEqual(len(list(generate_proxors.find_assets())), 2)

    def test_looks_for_outdated_and_missing_proxors(self) -> None:
        self._patch(config, "PROXOR_CUTOFF_DATE", new="2026-12-31")
        self.search.return_value = []

        list(generate_proxors.find_assets())

        queries = [call.args[0] for call in self.search.call_args_list]
        self.assertEqual(queries[0]["last_prxc_upload_lt"], "2026-12-31")
        self.assertTrue(queries[1]["last_prxc_upload_isnull"])

    def test_requested_assets_ignore_the_cutoff(self) -> None:
        self._patch(config, "ASSET_BASE_IDS", new=["a"])
        self.search.return_value = [_asset("a")]

        self.assertEqual(len(list(generate_proxors.find_assets())), 1)
        self.assertEqual(self.search.call_args.args[0], {"asset_base_id": "a"})


class ProcessAssetsTests(ProxorTestCase):
    def test_one_failed_upload_does_not_stop_the_others(self) -> None:
        self.upload.side_effect = [RuntimeError("refused"), None]
        self._patch(config, "PROXOR_MAX_CONCURRENCY", new=1)

        counts = generate_proxors.process_assets(iter([_asset("a", "blend"), _asset("b", "blend")]), "key", "")

        self.assertEqual((counts["done"], counts["failed"]), (1, 1))
        self.patch_parameter.assert_not_called()

    def test_a_resumed_skip_update_run_skips_finished_files(self) -> None:
        self._patch(generate_proxors, "SKIP_UPDATE", new=True)
        with open(os.path.join(self.output_dir.name, "a.prxc"), "wb"):
            pass

        counts = generate_proxors.process_assets(iter([_asset("a", "blend")]), "key", "")

        self.assertEqual(counts["skipped"], 1)
        self.download.assert_not_called()

    def _summary(self, assets: Any) -> str:
        os.environ["GITHUB_STEP_SUMMARY"] = self.summary_path
        self._patch(config, "PROXOR_MAX_CONCURRENCY", new=1)
        try:
            generate_proxors.process_assets(assets, "key", "")
        finally:
            with open(self.summary_path, encoding="utf-8") as f:
                self.summary = f.read()
        return self.summary

    def test_the_summary_lists_converted_and_failed_assets(self) -> None:
        self.upload.side_effect = [None, RuntimeError("refused https://host/file?signature=secret")]
        oak = {**_asset("a", "blend"), "name": "Oak | <b>old</b>\ntree", "assetType": "model"}
        oak["author"] = {"fullName": "Jane Doe"}

        summary = self._summary(iter([oak, _asset("b", "blend")]))

        self.assertIn("**1** failed, **1** uploaded, **0** skipped", summary)
        self.assertIn(r"| [Oak \| \<b\>old\</b\> tree](", summary)
        self.assertIn("/asset-gallery-detail/a/) | model | Jane Doe |\n", summary)
        self.assertIn("RuntimeError", summary)
        self.assertNotIn("secret", summary)
        self.assertLess(summary.index("### Failed"), summary.index("### Uploaded"))

    def test_the_summary_survives_a_failing_search(self) -> None:
        def assets() -> Any:
            yield _asset("a", "blend")
            raise RuntimeError("search failed")

        with self.assertRaises(RuntimeError):
            self._summary(assets())

        self.assertIn("/asset-gallery-detail/a/", self.summary)

    def test_a_skip_update_summary_does_not_claim_an_upload(self) -> None:
        self._patch(generate_proxors, "SKIP_UPDATE", new=True)

        self.assertIn("**1** generated, not uploaded", self._summary(iter([_asset("a", "blend")])))


if __name__ == "__main__":
    unittest.main()
