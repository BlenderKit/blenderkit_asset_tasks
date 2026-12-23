"""Generate and post a comment with add-on test results to BlenderKit.com.

Results are expected under directories like: ``temp/blender-{x.y}/test_addon_results.json``.
They come from the job that ran the add-on, so their shape is checked before use.

Required environment variables:
- TEXTYBOT_API_KEY: API key of the user posting the comment (preferably a bot account).
- ASSET_BASE_ID: Base ID of the add-on asset to comment on.

"""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from os import environ
from pathlib import Path
from typing import Any

from blenderkit_server_utils import api_nice, config, log, utils

logger = log.create_logger(__name__)

utils.raise_on_missing_env_vars(["TEXTYBOT_API_KEY", "ASSET_BASE_ID"])

# The workflow matrix renders 5.0 as "5".
RESULT_DIR_PATTERN = re.compile(r"blender-\d+(\.\d+)?")
RESULT_FILE_NAME = "test_addon_results.json"
RESULT_MAX_BYTES = 64 * 1024
TEST_NAMES = frozenset({"install", "enabling", "disabling"})
MESSAGE_MAX_CHARS = 1000


def read_result_file(file: Path) -> dict[str, str]:
    """Read one release's results, written by the job that ran the add-on.

    Args:
        file: Path to the results JSON of one Blender release.

    Raises:
        ValueError: If the file is not a small regular JSON file mapping known test names to strings.

    Returns:
        Test name mapped to its error message ("" for OK).
    """
    if file.is_symlink() or not file.is_file():
        raise ValueError(f"Results {file} are not a regular file")
    if file.stat().st_size > RESULT_MAX_BYTES:
        raise ValueError(f"Results {file} are larger than {RESULT_MAX_BYTES} bytes")
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not set(data) <= TEST_NAMES:
        raise ValueError(f"Results {file} must map the tests {sorted(TEST_NAMES)} to messages")
    if not all(isinstance(message, str) for message in data.values()):
        raise ValueError(f"Results {file} must contain only text messages")
    return data


def read_result_files() -> OrderedDict[str, dict[str, Any]]:
    """Read all result JSON files from the temp folder.

    Raises:
        FileNotFoundError: If the temp directory does not exist.
        ValueError: If an entry in the temp directory is not a results directory of one Blender release.

    Returns:
        OrderedDict mapping Blender release name to its result dictionary.
    """
    temp = Path("temp")
    if not temp.exists() or not temp.is_dir():
        raise FileNotFoundError("temp directory with test results not found")

    results: OrderedDict[str, dict[str, Any]] = OrderedDict()
    for entry in sorted(temp.iterdir()):
        if entry.is_symlink() or not entry.is_dir() or not RESULT_DIR_PATTERN.fullmatch(entry.name):
            raise ValueError(f"Unexpected entry {entry.name!r} in test results")
        results[entry.name] = read_result_file(entry / RESULT_FILE_NAME)

    return results


def format_failure(message: str) -> str:
    """Shorten an add-on's error message and keep it inside its code block.

    Args:
        message: Error text produced while running the add-on.

    Returns:
        Markdown code block with the message.
    """
    shortened = message if len(message) <= MESSAGE_MAX_CHARS else message[:MESSAGE_MAX_CHARS] + "…"
    return "\n```\n" + shortened.replace("`", "'") + "\n```"


def generate_comment(results: OrderedDict[str, dict[str, Any]]) -> str:
    """Generate the comment text from the results dictionary.

    Args:
        results: Dictionary with test results.

    Raises:
        ValueError: If results are empty.

    Returns:
        str: Generated comment text.
    """
    if len(results) == 0:
        raise ValueError("Results are expected to be not empty")
    comment = "We have automatically tested your add-on. Below are the results:"
    all_ok = True
    for rkey, release in results.items():
        release_ok = True
        message = ""
        for tkey, test in release.items():
            if test == "":  # empty error -> test OK
                continue
            release_ok = False
            all_ok = False
            message += f"\n- test '{tkey}' failed:{format_failure(test)}"
        if release_ok:  # noqa: SIM108
            message = "OK"
        else:
            message = f"FAIL{message}"
        comment += f"\n***\n**{rkey}**: {message}"

    if not all_ok:
        comment += "\n***\nSome tests has failed. Please check your add-on in the failed versions of Blender. It is possible there is a problem."  # noqa: E501

    return comment


def main() -> None:
    """Read results, generate the comment, and post it to BlenderKit.com."""
    results = read_result_files()
    comment = generate_comment(results)
    logger.info("Comment generated:\n%s", comment)

    api_nice.create_comment(
        comment=comment,
        asset_base_id=config.ASSET_BASE_ID,
        api_key=environ["TEXTYBOT_API_KEY"],
        server_url=config.SERVER,
    )
    logger.info("Comment uploaded")


if __name__ == "__main__":
    main()
