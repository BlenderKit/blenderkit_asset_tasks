"""Regenerate the missing and outdated proxors of Blendkit's own assets."""

from __future__ import annotations

import generate_proxors
from blenderkit_server_utils import config

BLENDKIT_AUTHOR_ID = "2"


def main() -> None:
    """Run the proxor task on the assets of the Blendkit Community account only."""
    config.CUSTOM_SEARCH_PARAMS = {**(config.CUSTOM_SEARCH_PARAMS or {}), "author_id": BLENDKIT_AUTHOR_ID}
    generate_proxors.main()


if __name__ == "__main__":
    main()
