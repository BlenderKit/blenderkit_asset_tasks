"""Markdown reports shown on the page of a GitHub Actions run."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Sequence

from . import config, log

logger = log.create_logger(__name__)

MAX_CELL_LENGTH: int = 200
# GitHub drops a step summary over 1 MiB.
MAX_SUMMARY_BYTES: int = 1000 * 1024

_MARKDOWN_RE = re.compile(r"([\\`*_\[\]<>|~@#&$!:])")


def cell(text: object) -> str:
    """Return text as one plain table cell; names and errors come from uploaded files.

    Args:
        text: What the cell should show.

    Returns:
        The text on one line, shortened, without URL queries and with Markdown escaped.
    """
    line = " ".join(log.redact_url_queries(str(text)).split())
    if len(line) > MAX_CELL_LENGTH:
        line = f"{line[: MAX_CELL_LENGTH - 1]}…"
    return _MARKDOWN_RE.sub(r"\\\1", line)


def asset_link(name: object, asset_base_id: str) -> str:
    """Return a table cell that links an asset to its page in the gallery.

    Args:
        name: Name of the asset.
        asset_base_id: Base ID of the asset.

    Returns:
        A Markdown link.
    """
    return f"[{cell(name) or asset_base_id}]({config.SERVER}/asset-gallery-detail/{asset_base_id}/)"


def table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> list[str]:
    """Return the lines of a Markdown table.

    Args:
        header: Column titles.
        rows: Cells that are already Markdown, see cell().

    Returns:
        One line per row, after the two header lines.
    """
    return [f"| {' | '.join(row)} |" for row in (header, ["---"] * len(header), *rows)]


def write(lines: Iterable[str]) -> None:
    """Add lines to the summary of the running job; does nothing outside GitHub Actions.

    Args:
        lines: Markdown lines; those over GitHub's size limit are left out.
    """
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if not path:
        return
    size = 0
    try:
        with open(path, "a", encoding="utf-8") as f:
            for line in lines:
                size += len(line.encode("utf-8")) + 1
                if size > MAX_SUMMARY_BYTES:
                    f.write("\nThe rest did not fit; see the job log.\n")
                    break
                f.write(f"{line}\n")
    except OSError:
        logger.exception("Could not write the job summary")
