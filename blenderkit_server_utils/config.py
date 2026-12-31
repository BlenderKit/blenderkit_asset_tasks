"""Constants for the BlenderKit server utils."""

from __future__ import annotations

import os

SERVER: str = os.getenv("BLENDERKIT_SERVER", "https://www.blenderkit.com")

BLENDERKIT_API_KEY: str = os.getenv("BLENDERKIT_API_KEY", "")
"""API key for BlenderKit server authentication."""

OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
"""API key for OpenAI authentication."""

GROK_API_KEY: str = os.getenv("XAI_API_KEY", "")
"""API key for Grok (XAI) authentication."""

DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
"""API key for DeepSeek authentication."""

OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-5")
"""Default OpenAI model to use for AI interactions."""

GROK_MODEL: str = os.getenv("VALIDATOR_GROK_MODEL", "grok-4-1-fast-reasoning")
"""Default Grok model to use for AI interactions."""

DEEPSEEK_MODEL: str = os.getenv("VALIDATOR_DEEPSEEK_MODEL", "deepseek-v4-pro")
"""Default DeepSeek model to use for AI interactions."""

AI_PROVIDER: str = os.getenv("AI_PROVIDER", "deepseek")
"""AI provider to use for validation (e.g., 'deepseek', 'grok', 'openai')."""

BLENDERKIT_API_VERSION: str = "/api/v1"

BLENDER_PATH: str = os.getenv("BLENDER_PATH", "")
"""Path to the Blender executable."""

BLENDERS_PATH: str = os.getenv("BLENDERS_PATH", "")
"""Path to the folder with Blender versions."""


ASSET_BASE_ID: str | None = os.getenv("ASSET_BASE_ID", None)
"""Asset base ID(s) to be processed. May be a single ID or a comma-separated list."""

ASSET_BASE_IDS: list[str] = [bid.strip() for bid in (ASSET_BASE_ID or "").split(",") if bid.strip()]
"""Parsed list of asset base IDs to process (empty for a bulk backlog run)."""

CUSTOM_SEARCH_PARAMS: dict[str, str] | None = None
"""Custom search parameters to filter assets for processing. Should be a dictionary of query parameters."""
# check env var for custom search params and parse it as JSON if it exists
if os.getenv("CUSTOM_SEARCH_PARAMS"):
    import json

    try:
        CUSTOM_SEARCH_PARAMS = json.loads(os.getenv("CUSTOM_SEARCH_PARAMS", "{}"))
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: Invalid JSON for CUSTOM_SEARCH_PARAMS: {e}")  # noqa: T201
        CUSTOM_SEARCH_PARAMS = {}
        # try convert direct simple string of key=value;key2=value2 to dict (values may contain commas)
        if "=" in os.getenv("CUSTOM_SEARCH_PARAMS", ""):
            CUSTOM_SEARCH_PARAMS = dict(
                item.split("=", 1) for item in os.getenv("CUSTOM_SEARCH_PARAMS", "").split(";") if "=" in item
            )
            # validate that all keys and values are non-empty
            if not all(k and v for k, v in CUSTOM_SEARCH_PARAMS.items()):
                print("ERROR: Invalid key=value pairs in CUSTOM_SEARCH_PARAMS.")  # noqa: T201
                CUSTOM_SEARCH_PARAMS = {}


MAX_ASSET_COUNT: int = int(os.getenv("MAX_ASSET_COUNT", "1000"))
"""Maximum number of assets to process in one run."""

PROCESS_TIME_BUDGET_SECONDS: int = int(os.getenv("PROCESS_TIME_BUDGET_SECONDS", "0"))
"""Seconds into a bulk process run after which no further asset is started; 0 disables it.

Every nightly PROCESS from 2026-10-09 to 10-19 hit GitHub's six-hour job cap with 18 to 206 of
its 500 assets done: the run was cancelled, shown red, and the asset in progress lost its work.
An asset took at most 91 minutes in those runs (median 30 s), so the nightly stops starting
new ones after four hours and the rest wait for the next night.
"""

MAX_VALIDATION_THREADS: int = int(os.getenv("MAX_VALIDATION_THREADS", "8"))
"""Maximum number of concurrent validation threads."""

GENERATION_JOB_TIMEOUT_SECONDS: int = int(os.getenv("GENERATION_JOB_TIMEOUT_SECONDS", "5400"))
"""Time limit for one Blender run of the GLTF and resolution jobs; 0 disables it.

From 2026-09-22 every nightly sweep spent its whole six hours exporting one asset
(220074, 91 objects baking ~15 min each) and was cancelled before stamping it, so the
next night picked it first again. Normal runs observed take under 20 minutes.
At 30 minutes, 30 of the 92 re-run models that had crashed before timed out while
baking (2026-10-05); one bake now serves both GLTF formats, so it gets 90.
"""

UNPACK_JOB_TIMEOUT_SECONDS: int = int(os.getenv("UNPACK_JOB_TIMEOUT_SECONDS", "900"))
"""Time limit for one Blender run of unpack_asset_bg.py (unpacking or marking); 0 disables it.

On 2026-10-07 two such runs (Blender 3.5, "Failed to save marked blend file") never exited
and each held its job until GitHub's six-hour cap. Normal runs take seconds.
"""

PROXOR_CUTOFF_DATE: str = os.getenv("PROXOR_CUTOFF_DATE", "2026-12-31")
"""Proxors uploaded before this date (YYYY-MM-DD) are regenerated.

Raise it whenever a bk_proxor update should reach the existing assets.
"""

PROXOR_MAX_CONCURRENCY: int = int(os.getenv("PROXOR_MAX_CONCURRENCY", "2"))
"""Number of assets whose proxors are generated at the same time."""

PROXOR_JOB_TIMEOUT_SECONDS: int = int(os.getenv("PROXOR_JOB_TIMEOUT_SECONDS", "1800"))
"""Time limit for one Blender run of the proxor job; 0 disables it."""

# DEBUGGING OPTIONS AND SPECIAL MODES
DEBUG: bool = bool(os.getenv("DEBUG", "False") in ["1", "true", "True"])
"""Modifies behavior for debugging purposes, e.g., shows images when generating captions."""

DEBUG_LOGGING: bool = bool(os.getenv("DEBUG_LOGGING", "False") in ["1", "true", "True"])
"""Enables debug-level logging output."""

SKIP_UPDATE: bool = os.getenv("SKIP_UPDATE", "False") in ["1", "true", "True"]
"""If True, skips updating assets on the server (for testing)."""
