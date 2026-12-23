"""Smoke test a single add-on extension.

Note:
- Potential future improvement: run `blender --command extension validate`.
- Figure out how to propagate success/failure to an aggregating workflow that posts a comment.

Run ``fetch_addon.py`` first: it writes the add-on's data and download link. This script needs no API key.

Required environment variables:
- ASSET_BASE_ID: Base ID of the add-on asset to test.
- BLENDER_PATH: Path to the Blender binary to run in background.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from blenderkit_server_utils import config, download, log, send_to_bg, utils
from fetch_addon import ADDON_FILE

logger = log.create_logger(__name__)

utils.raise_on_missing_env_vars(["ASSET_BASE_ID", "BLENDER_PATH"])


def test_addon(addon_data: dict[str, Any], binary_path: str) -> tuple[bool, dict[str, str]]:
    """Test the add-on using background Blender steps defined in ``test_addon_bg.py``.

    Args:
        addon_data: Data of the add-on to be tested, including its download link.
        binary_path: Path to Blender binary to run in background.

    Returns:
        A tuple: (all_tests_ok, results_dict). The results dict maps test names to error messages ("" for OK).
    """
    addon_file_path = download.download_asset_file(
        addon_data,
        resolution=download.ZIP_FILETYPE,
        directory=tempfile.gettempdir(),
    )
    if not addon_file_path:
        logger.error("Asset file not found or download failed for %s", addon_data.get("name"))
        # no fail message - we do not want to spam this to users in comment
        return False, {}

    temp_folder = tempfile.mkdtemp()
    result_path = os.path.join(temp_folder, f"{addon_data['assetBaseId']}_resdata.json")

    template_path = Path(__file__).parent / "blend_files" / "empty.blend"
    send_to_bg.send_to_bg(
        addon_data,
        asset_file_path=addon_file_path,  # we do not open any project file
        template_file_path=str(template_path),
        result_path=result_path,
        script="test_addon_bg.py",
        binary_path=binary_path,
    )

    try:
        with open(result_path, encoding="utf-8") as f:
            bg_results: dict[str, str] = json.load(f)
    except (FileNotFoundError, PermissionError, OSError, json.JSONDecodeError):
        logger.exception("Error reading result JSON %s", result_path)
        # just fail it, when JSON is not present, it means something went wrong
        return False, {}
    finally:
        shutil.rmtree(temp_folder, ignore_errors=True)

    tests_ok = True
    for value in bg_results.values():
        if value != "":  # empty error string indicates success
            tests_ok = False

    return tests_ok, bg_results


def blender_validate_extension() -> None:
    """Validate the extension using Blender's built-in command.

    empty for now, not implemented yet.
    """
    pass  # noqa: PIE790


def read_addon(file: Path) -> dict[str, Any]:
    """Read the add-on data written by ``fetch_addon.py``.

    Args:
        file: Path of the JSON file with the add-on data.

    Raises:
        RuntimeError: If the data are missing or belong to another add-on.

    Returns:
        Asset data of the add-on to be tested.
    """
    addon: dict[str, Any] = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    if addon.get("assetBaseId") != config.ASSET_BASE_ID:
        raise RuntimeError(f"{file} has no data for add-on {config.ASSET_BASE_ID}, run fetch_addon.py first")
    return addon


def main() -> None:
    """Run the add-on smoke test and emit a JSON result file for CI consumption."""
    test_ok, test_results = test_addon(read_addon(ADDON_FILE), binary_path=config.BLENDER_PATH)

    output_file = Path("temp/test_addon_results.json")
    output_file.parent.mkdir(exist_ok=True)
    output_file.write_text(json.dumps(test_results), encoding="utf-8")
    sys.exit(0 if test_ok else 1)


if __name__ == "__main__":
    main()
