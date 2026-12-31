"""Regenerate the proxors (.prxc placement previews) of models and printables.

A bulk run picks validated assets whose proxor is missing or was uploaded before
``PROXOR_CUTOFF_DATE``. The server dates every proxor upload, so finished assets drop
out of the search and an interrupted run continues where it stopped.

On GitHub Actions the run page lists every processed asset.

With ``SKIP_UPDATE`` nothing is uploaded; the files are kept in ``temp/proxors``.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Iterator
from typing import Any, NamedTuple

from blenderkit_server_utils import (
    concurrency,
    config,
    download,
    job_summary,
    log,
    search,
    send_to_bg,
    upload,
    utils,
)

logger = log.create_logger(__name__)

utils.raise_on_missing_env_vars(["BLENDERKIT_API_KEY"])

if not config.BLENDER_PATH and not config.BLENDERS_PATH:
    logger.error("At least one of BLENDER_PATH & BLENDERS_PATH must be set.")
    sys.exit(1)

Asset = dict[str, Any]
"""Asset metadata returned from the search API."""

ASSET_TYPES: str = "model,printable"
PARAM_LAST_UPLOAD: str = "last_prxc_upload"
"""Set by the server whenever a prxc file is uploaded."""
PARAM_ERROR: str = "prxcGeneratedError"

SKIP_UPDATE: bool = config.SKIP_UPDATE

REPO_DIR: str = os.path.dirname(os.path.abspath(__file__))
PROXOR_GENERATOR: str = os.path.join(REPO_DIR, "bk_proxor", "src", "bk_proxor", "_blender", "generate.py")
OUTPUT_DIR: str = os.path.join(REPO_DIR, "temp", "proxors")
"""Where SKIP_UPDATE runs keep the generated files."""

# Resolution files hold the same geometry as the original with smaller textures.
SOURCE_FILETYPES: tuple[str, ...] = ("resolution_0_5K", "resolution_1K", "resolution_2K", "blend")

DONE: str = "done"
FAILED: str = "failed"
SKIPPED: str = "skipped"


class Result(NamedTuple):
    """What happened to one asset."""

    asset: Asset
    outcome: str
    error: str = ""


def _output_path(asset_data: dict[str, Any]) -> str:
    """Return where a SKIP_UPDATE run keeps the proxor of an asset."""
    return os.path.join(OUTPUT_DIR, f"{asset_data['assetBaseId']}.prxc")


def _download_source(asset_data: dict[str, Any], api_key: str, directory: str) -> str | None:
    """Download the smallest .blend that has the asset's full geometry.

    Args:
        asset_data: Asset metadata returned from the search API.
        api_key: API key used for authenticated operations.
        directory: Folder to download into.

    Returns:
        Path to the .blend, or None when nothing could be downloaded.
    """
    available = {f.get("fileType") for f in asset_data.get("files", [])}
    for filetype in SOURCE_FILETYPES:
        # "blend" is always tried, because download_asset falls back to a zip archive.
        if filetype != "blend" and filetype not in available:
            continue
        path = download.download_asset(asset_data, filetype=filetype, api_key=api_key, directory=directory)
        if path:
            return path
    return None


def _record_failure(asset_data: dict[str, Any], error: str, api_key: str) -> None:
    """Store why the generation failed, so bulk runs do not pick the asset again.

    Args:
        asset_data: Asset metadata returned from the search API.
        error: What went wrong.
        api_key: API key used for authenticated operations.
    """
    logger.error("Proxor generation failed for asset %s: %s", asset_data["id"], error)
    if SKIP_UPDATE:
        return
    if not upload.patch_individual_parameter(
        asset_id=asset_data["id"],
        param_name=PARAM_ERROR,
        param_value=error,
        api_key=api_key,
    ):
        logger.warning("Server did not store %s for asset %s", PARAM_ERROR, asset_data["id"])


def _publish(asset_data: dict[str, Any], files: list[dict[str, Any]], api_key: str) -> None:
    """Upload the proxor, or keep it locally when SKIP_UPDATE is set.

    Args:
        asset_data: Asset metadata returned from the search API.
        files: File descriptors written by prxc_bg_blender.py.
        api_key: API key used for authenticated operations.
    """
    if SKIP_UPDATE:
        os.makedirs(OUTPUT_DIR, exist_ok=True)
        shutil.copyfile(files[0]["file_path"], _output_path(asset_data))
        return
    upload.upload_resolutions(files, asset_data, api_key=api_key)
    upload.delete_parameter_if_present(asset_data, PARAM_ERROR, api_key=api_key)


def generate_prxc(asset_data: dict[str, Any], api_key: str, binary_path: str) -> str:
    """Generate and upload the proxor of a single asset.

    Everything downloaded or generated is deleted afterwards, since a full run covers
    far more data than fits on a disk.

    Args:
        asset_data: Asset metadata returned from the search API.
        api_key: API key used for authenticated operations.
        binary_path: Blender to use; empty picks the newest stable one in BLENDERS_PATH.

    Returns:
        Why there is no new proxor; empty when it was generated and published.
    """
    with tempfile.TemporaryDirectory(prefix="prxc_", ignore_cleanup_errors=True) as work_dir:
        blend_path = _download_source(asset_data, api_key, work_dir)
        if not blend_path:
            logger.error("Could not download asset %s", asset_data["id"])
            return "could not download the asset"

        result_path = os.path.join(work_dir, "prxc_result.json")
        # The .blend is only read, never saved, so a newer Blender than the asset's own is safe.
        bg_run = send_to_bg.send_to_bg(
            asset_data,
            asset_file_path=blend_path,
            temp_folder=work_dir,
            result_path=result_path,
            script="prxc_bg_blender.py",
            binary_path=binary_path,
            binary_type="NEWEST",
            timeout_seconds=config.PROXOR_JOB_TIMEOUT_SECONDS or None,
        )
        if bg_run.failure or not os.path.exists(result_path):
            error = bg_run.failure or "no result reported"
            _record_failure(asset_data, error, api_key)
            return error

        with open(result_path, encoding="utf-8") as f:
            files = json.load(f)
        # A failed upload is not recorded: the next run should simply try again.
        _publish(asset_data, files, api_key)
    logger.info("Proxor finished for asset %s", asset_data["id"])
    return ""


def _bulk_queries() -> list[dict[str, Any]]:
    """Return the searches that find assets with an outdated or missing proxor."""
    common = {
        "asset_type": ASSET_TYPES,
        "order": "-created",
        "verification_status": "validated",
        f"{PARAM_ERROR}_isnull": True,
        **(config.CUSTOM_SEARCH_PARAMS or {}),
    }
    return [
        {**common, f"{PARAM_LAST_UPLOAD}_lt": config.PROXOR_CUTOFF_DATE},
        {**common, f"{PARAM_LAST_UPLOAD}_isnull": True},
    ]


def find_assets() -> Iterator[Asset]:
    """Yield the assets to process, each once and at most MAX_ASSET_COUNT.

    One search returns at most 10,000 results, so a bulk run searches again after
    working through them, until nothing new turns up.

    Yields:
        Asset: Metadata from the search API.
    """
    if config.ASSET_BASE_IDS:
        queries = [{"asset_base_id": base_id} for base_id in config.ASSET_BASE_IDS]
    else:
        queries = _bulk_queries()

    seen: set[str] = set()
    found_new = True
    while found_new:
        found_new = False
        for query in queries:
            # The whole list is fetched first: finished assets leave the search, which would shift later pages.
            assets = search.get_search_paginated(
                query,
                max_results=config.MAX_ASSET_COUNT,
                api_key=config.BLENDERKIT_API_KEY,
            )
            for asset in assets:
                if asset["assetBaseId"] in seen:
                    continue
                if len(seen) >= config.MAX_ASSET_COUNT:
                    return
                seen.add(asset["assetBaseId"])
                found_new = True
                yield asset


def _write_summary(results: list[Result]) -> None:
    """List the processed assets on the page of the GitHub Actions run, failed ones first.

    Args:
        results: What happened to each asset.
    """
    counts = Counter(result.outcome for result in results)
    done = "generated, not uploaded" if SKIP_UPDATE else "uploaded"
    labels = {FAILED: "failed", DONE: done, SKIPPED: "skipped"}
    lines = ["## Proxors", "", ", ".join(f"**{counts[outcome]}** {label}" for outcome, label in labels.items()), ""]
    for outcome, label in labels.items():
        rows = [
            [
                job_summary.asset_link(asset.get("name", ""), asset["assetBaseId"]),
                job_summary.cell(asset.get("assetType", "")),
                job_summary.cell((asset.get("author") or {}).get("fullName", "")),
                *([job_summary.cell(error)] if outcome == FAILED else []),
            ]
            for asset, result_outcome, error in results
            if result_outcome == outcome
        ]
        if rows:
            header = ["Asset", "Type", "Author", *(["Error"] if outcome == FAILED else [])]
            lines += [f"### {label.capitalize()}", "", *job_summary.table(header, rows), ""]
    job_summary.write(lines)


def process_assets(assets: Iterator[dict[str, Any]], api_key: str, binary_path: str) -> Counter[str]:
    """Generate the proxors of all assets, several at a time.

    No asset is started once config.PROCESS_TIME_BUDGET_SECONDS have passed.

    Args:
        assets: The assets to process.
        api_key: API key used for authenticated operations.
        binary_path: Blender to use; empty picks the newest stable one in BLENDERS_PATH.

    Returns:
        How many assets were done, failed and skipped.
    """
    budget = config.PROCESS_TIME_BUDGET_SECONDS
    deadline = time.monotonic() + budget
    counts: Counter[str] = Counter()
    results: list[Result] = []
    lock = threading.Lock()

    def within_budget() -> Iterator[dict[str, Any]]:
        for asset in assets:
            if budget and time.monotonic() > deadline:
                logger.info("Time budget of %d s used up; the rest waits for the next run", budget)
                return
            yield asset

    def work(asset_data: dict[str, Any]) -> None:
        outcome, error = FAILED, ""
        try:
            if SKIP_UPDATE and not config.ASSET_BASE_IDS and os.path.exists(_output_path(asset_data)):
                outcome = SKIPPED
            else:
                error = generate_prxc(asset_data, api_key, binary_path)
                outcome = FAILED if error else DONE
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            logger.exception("Proxor job crashed for asset %s", asset_data.get("id"))
        with lock:
            counts[outcome] += 1
            results.append(Result(asset_data, outcome, error))
            logger.info(
                "Progress: %d done, %d failed, %d skipped (%s %s: %s)",
                counts[DONE],
                counts[FAILED],
                counts[SKIPPED],
                asset_data.get("name"),
                asset_data.get("assetBaseId"),
                outcome,
            )

    try:
        concurrency.run_asset_threads(
            within_budget(),
            worker=work,
            max_concurrency=config.PROXOR_MAX_CONCURRENCY,
            logger=logger,
        )
    finally:
        # Also after a failed search, which ends the run halfway.
        with lock:
            _write_summary(results)
    return counts


def main() -> None:
    """Regenerate the proxors of the requested assets, or of the whole backlog."""
    if not os.path.exists(PROXOR_GENERATOR):
        logger.error("bk_proxor is missing, run: git submodule update --init")
        sys.exit(1)

    counts = process_assets(
        find_assets(),
        api_key=config.BLENDERKIT_API_KEY,
        binary_path="" if config.BLENDERS_PATH else config.BLENDER_PATH,
    )
    logger.info("Finished: %d done, %d failed, %d skipped", counts[DONE], counts[FAILED], counts[SKIPPED])
    if SKIP_UPDATE:
        logger.info("SKIP_UPDATE is set, nothing was uploaded; files are in %s", OUTPUT_DIR)


if __name__ == "__main__":
    main()
