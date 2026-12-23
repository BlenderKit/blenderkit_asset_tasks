"""Find the add-on to be smoke tested and resolve its download link.

This is the only add-on step that needs the BlenderKit API key. The link is short-lived
and works without the key, so ``test_addon.py`` runs in a separate job without it.

Required environment variables:
- BLENDERKIT_API_KEY: API key used for searching the asset and resolving its download link.
- ASSET_BASE_ID: Base ID of the add-on asset to test.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from blenderkit_server_utils import config, download, log, search, utils

logger = log.create_logger(__name__)

ADDON_FILE = Path("temp/addon.json")


def resolve_addon(asset: dict[str, Any], api_key: str) -> dict[str, Any]:
    """Resolve the add-on's download link and keep only the fields the test needs.

    Args:
        asset: Search result of the add-on asset.
        api_key: API key used for resolving the download link.

    Raises:
        RuntimeError: If the server gives no download link for the add-on archive.

    Returns:
        Asset data passed on to ``test_addon.py``.
    """
    # The helper returns an error text on connection problems, so a truthy result is not enough.
    if download.get_download_url(asset, download.SCENE_UUID, api_key, resolution=download.ZIP_FILETYPE) is not True:
        raise RuntimeError(f"No download link for the archive of add-on {asset['assetBaseId']}")
    archive, _ = download.get_file_type(asset, download.ZIP_FILETYPE)
    return {
        "id": asset["id"],
        "assetBaseId": asset["assetBaseId"],
        "name": asset["name"],
        "dictParameters": {"extensionId": asset.get("dictParameters", {}).get("extensionId")},
        "files": [{"fileType": download.ZIP_FILETYPE, "url": archive["url"]}],
    }


def main() -> None:
    """Find the add-on and write its data for ``test_addon.py``."""
    utils.raise_on_missing_env_vars(["BLENDERKIT_API_KEY", "ASSET_BASE_ID"])
    params = {"asset_base_id": config.ASSET_BASE_ID, "asset_type": "addon"}
    addons = search.get_search_paginated(params, api_key=config.BLENDERKIT_API_KEY)
    if len(addons) == 0:
        raise RuntimeError("Addon not found in the database")

    # One result is expected, but we log all found for transparency
    for i, asset in enumerate(addons, start=1):
        logger.info("%s. %s: %s (%s)", i, asset.get("assetType"), asset.get("name"), asset.get("url"))

    # We just take 1st result
    addon = resolve_addon(addons[0], config.BLENDERKIT_API_KEY)
    ADDON_FILE.parent.mkdir(exist_ok=True)
    ADDON_FILE.write_text(json.dumps(addon), encoding="utf-8")


if __name__ == "__main__":
    main()
