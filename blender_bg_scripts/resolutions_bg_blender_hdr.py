"""Generate lower resolutions for HDR images in Blender background mode.

This script reads an HDR image, writes lower-resolution EXR variants with
standard suffixes (e.g., _2k, _1k, _512), and writes its outcome as JSON for
the main process: the generated files to upload, or why there are none.

The image is read with OpenImageIO (bundled with Blender 4.0+) in bands of
scanlines, so only the first, half-size level is ever held whole: loading a
30,000 px panorama into Blender took 2.2x its float RGBA size (over 15 GB) and
the runner killed it.
"""

import json
import os
import sys
from typing import Any

import numpy as np
from OpenImageIO import ImageInput, ImageOutput, ImageSpec, geterror

# isort: off  # path injection is required for Blender background execution
dir_path = os.path.dirname(os.path.realpath(__file__))
parent_path = os.path.join(dir_path, os.path.pardir)
if parent_path not in sys.path:
    sys.path.append(parent_path)

from blenderkit_server_utils import paths, log  # isort: skip  # noqa: E402


logger = log.create_logger(__name__)

RGB = 3
# Even, so the row pairs averaged into the half-size level never straddle two bands.
BAND_ROWS = 256
EXR_CODEC = "dwaa"


def _rgb(pixels: np.ndarray) -> np.ndarray:
    """Keep the colour channels; a single-channel (luminance) image becomes grey RGB."""
    if pixels.shape[2] >= RGB:
        return pixels[:, :, :RGB]
    return np.repeat(pixels[:, :, :1], RGB, axis=2)


def _halve(pixels: np.ndarray) -> np.ndarray:
    """Average 2x2 blocks; an odd last row or column is averaged with itself."""
    height, width = pixels.shape[:2]
    pixels = np.pad(pixels, ((0, height % 2), (0, width % 2), (0, 0)), mode="edge")
    return (pixels[0::2, 0::2] + pixels[1::2, 0::2] + pixels[0::2, 1::2] + pixels[1::2, 1::2]) / 4


def _open_exr(filepath: str, width: int, height: int, pixel_format: str) -> Any:
    spec = ImageSpec(width, height, RGB, pixel_format)
    spec.attribute("compression", EXR_CODEC)
    output = ImageOutput.create(filepath)
    if output is None or not output.open(filepath, spec):
        raise RuntimeError(f"Cannot write {filepath}: {geterror()}")
    return output


def _check_written(output: Any, filepath: str, *, written: bool) -> None:
    if not written:
        raise RuntimeError(f"Cannot write {filepath}: {output.geterror()}")


def _copy_and_halve(source: Any, filepath: str) -> tuple[np.ndarray, str]:
    """Re-encode the opened source at full size band by band, and return its half-size level.

    Args:
        source: The opened OpenImageIO ImageInput.
        filepath: Where to write the full-size EXR.

    Returns:
        The half-size RGB pixels (float32) and the pixel format the levels are written
        in: half for a half-float source, float otherwise, so no value is clipped.

    Raises:
        RuntimeError: A band could not be read or written.
    """
    spec = source.spec()
    pixel_format = "half" if str(spec.format) == "half" else "float"
    half = np.empty(((spec.height + 1) // 2, (spec.width + 1) // 2, RGB), dtype=np.float32)
    output = _open_exr(filepath, spec.width, spec.height, pixel_format)
    for y in range(0, spec.height, BAND_ROWS):
        rows = min(BAND_ROWS, spec.height - y)
        band = source.read_scanlines(0, 0, spec.y + y, spec.y + y + rows, 0, 0, spec.nchannels, "float")
        if band is None:
            raise RuntimeError(f"Cannot read rows {y}-{y + rows}: {source.geterror()}")
        band = _rgb(band)
        _check_written(output, filepath, written=output.write_scanlines(y, y + rows, 0, band))
        half[y // 2 : (y + rows + 1) // 2] = _halve(band)
    output.close()
    return half, pixel_format


def _write(pixels: np.ndarray, filepath: str, pixel_format: str) -> None:
    height, width = pixels.shape[:2]
    output = _open_exr(filepath, width, height, pixel_format)
    _check_written(output, filepath, written=output.write_image(pixels))
    output.close()


def generate_lower_resolutions(data: dict[str, Any]) -> dict[str, Any]:
    """Generate lower-resolution EXR files from the provided HDR image path.

    Args:
        data: Input data with keys 'asset_data' and 'file_path'.

    Returns:
        {"files": [...]} describing the variants that came out smaller than the
        original, or {"error": paths.RESOLUTIONS_NO_SIZE_GAIN} when none did.

    Raises:
        RuntimeError: The image could not be read, or a level not written.
    """
    fpath = data["file_path"]
    fn_strip, _ext = os.path.splitext(fpath)
    original_filesize = os.path.getsize(fpath)

    def level_path(resolution: str) -> str:
        return fn_strip + paths.resolution_suffix[resolution] + ".exr"

    source = ImageInput.open(fpath)
    if source is None:
        raise RuntimeError(f"Cannot read {fpath}: {geterror()}")
    p2res = paths.round_to_closest_resolution(max(source.spec().width, source.spec().height))
    levels = paths.rkeys[: paths.rkeys.index(p2res) + 1][::-1]

    pixels, pixel_format = _copy_and_halve(source, level_path(levels[0]))
    source.close()
    for resolution in levels[1:]:
        _write(pixels, level_path(resolution), pixel_format)
        pixels = _halve(pixels)

    files: list[dict[str, Any]] = []
    for resolution in levels:
        reduced_filesize = os.path.getsize(level_path(resolution))
        logger.info("HDR size reduced from %d to %d for type %s", original_filesize, reduced_filesize, resolution)
        if reduced_filesize < original_filesize:
            files.append({"type": resolution, "index": 0, "file_path": level_path(resolution)})

    logger.info("Uploading resolution files: %s", files)
    if not files:
        return {"error": paths.RESOLUTIONS_NO_SIZE_GAIN}
    return {"files": files}


if __name__ == "__main__":
    logger.info("Background resolution generator (HDR)")
    datafile = sys.argv[-1]
    try:
        with open(datafile, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        logger.exception("Failed to read JSON input: %s", datafile)
        sys.exit(2)

    outcome = generate_lower_resolutions(data)
    with open(data["result_filepath"], "w", encoding="utf-8") as s:
        json.dump(outcome, s, ensure_ascii=False, indent=4)
    sys.exit(0)
