"""HDR resolutions must not hold the full panorama in memory, nor lose its values.

Three 30,000 x 15,000 px panoramas (0.8-1.5 GB EXRs, December 2026) were killed on the
16 GB runner (bg_returncode=-9): Blender loaded them as float RGBA (7.2 GB) and its
save_render and scale() made further full-size copies.

Runs inside Blender, not unittest:
    blender --background --factory-startup --python-exit-code 1 --python .tests/blender/test_resolutions_hdr.py
"""

import os
import resource
import sys
import tempfile

import numpy as np
from OpenImageIO import ImageInput, ImageOutput, ImageSpec, geterror

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path[:0] = [REPO_ROOT, os.path.join(REPO_ROOT, "blender_bg_scripts")]

import resolutions_bg_blender_hdr  # noqa: E402

WIDTH = 12000
HEIGHT = 6000
BAND = 500
SUN = 5000.0
FLOAT_RGBA_BYTES = 16
KIB = 1024
GIB = 2**30
MEAN_TOLERANCE = 0.02
RIGHT_RED_MEAN = 2.25
LEFT_RED_MEAN = RIGHT_RED_MEAN / 2


def _sky_band(y: int, rows: int) -> np.ndarray:
    """A noisy horizon gradient, dimmer red on the left, with a sun far above LDR."""
    vertical = np.linspace(4.0, 0.5, HEIGHT, dtype=np.float32)[y : y + rows]
    noise = 1 + 0.2 * np.random.default_rng(y).standard_normal((rows, WIDTH, 3), dtype=np.float32)
    band = vertical[:, None, None] * noise
    band[:, : WIDTH // 2, 0] *= 0.5
    sun_top = HEIGHT // 4
    if y <= sun_top < y + rows:
        band[sun_top - y, 100:104] = SUN
    return band


def _write_sky(path: str) -> None:
    """Write the panorama band by band, so the test itself never holds it whole."""
    spec = ImageSpec(WIDTH, HEIGHT, 3, "half")
    spec.attribute("compression", "zip")
    out = ImageOutput.create(path)
    assert out.open(path, spec), out.geterror()
    for y in range(0, HEIGHT, BAND):
        assert out.write_scanlines(y, y + BAND, 0, _sky_band(y, BAND).astype(np.float16)), out.geterror()
    out.close()


def _read(path: str) -> tuple[ImageSpec, np.ndarray]:
    image = ImageInput.open(path)
    assert image is not None, geterror()
    spec = image.spec()
    pixels = image.read_image(0, 0, 0, spec.nchannels, "float")
    image.close()
    return spec, pixels


def _peak_rss_bytes() -> int:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * KIB


def test_large_hdr_streams_and_keeps_its_values(folder: str) -> None:
    source = os.path.join(folder, "sky.exr")
    _write_sky(source)

    before = _peak_rss_bytes()
    outcome = resolutions_bg_blender_hdr.generate_lower_resolutions({"file_path": source, "asset_data": {}})
    growth = _peak_rss_bytes() - before

    full_image = WIDTH * HEIGHT * FLOAT_RGBA_BYTES
    assert growth < full_image / 2, f"peak memory grew by {growth / GIB:.2f} GiB for a {full_image / GIB:.2f} GiB image"

    levels = [(f["type"], *_read(f["file_path"])) for f in outcome["files"]]
    assert [(key, spec.width, spec.height, spec.nchannels) for key, spec, _ in levels] == [
        ("resolution_8K", 12000, 6000, 3),
        ("resolution_4K", 6000, 3000, 3),
        ("resolution_2K", 3000, 1500, 3),
        ("resolution_1K", 1500, 750, 3),
        ("resolution_0_5K", 750, 375, 3),
    ], levels
    for key, spec, pixels in levels:
        assert spec.get_string_attribute("compression") == "dwaa", (key, spec.get_string_attribute("compression"))
        right, left = pixels[:, spec.width // 2 :, 0].mean(), pixels[:, : spec.width // 2, 0].mean()
        assert abs(right - RIGHT_RED_MEAN) < MEAN_TOLERANCE, (key, right)
        assert abs(left - LEFT_RED_MEAN) < MEAN_TOLERANCE, (key, left)
    top_spec, top = levels[0][1], levels[0][2]
    assert float(top.max()) > SUN * 0.99, top.max()
    assert str(top_spec.format) == "half", top_spec.format


def test_a_single_channel_hdr_comes_out_grey_rgb(folder: str) -> None:
    source = os.path.join(folder, "grey.exr")
    spec = ImageSpec(1024, 512, 1, "float")
    out = ImageOutput.create(source)
    assert out.open(source, spec), out.geterror()
    out.write_image(np.full((512, 1024, 1), 3.0, dtype=np.float32))
    out.close()

    outcome = resolutions_bg_blender_hdr.generate_lower_resolutions({"file_path": source, "asset_data": {}})

    spec, pixels = _read(outcome["files"][0]["file_path"])
    assert (spec.nchannels, str(spec.format)) == (3, "float"), (spec.nchannels, spec.format)
    assert np.allclose(pixels, 3.0, atol=0.05), pixels.min()


def test_an_unreadable_hdr_is_raised(folder: str) -> None:
    source = os.path.join(folder, "broken.hdr")
    with open(source, "wb") as f:
        f.write(b"not an image")
    try:
        resolutions_bg_blender_hdr.generate_lower_resolutions({"file_path": source, "asset_data": {}})
    except RuntimeError as error:
        assert "broken.hdr" in str(error), error
    else:
        raise AssertionError("an unreadable HDR produced resolutions")


def test_an_hdr_whose_variants_never_shrink_is_an_error(folder: str) -> None:
    # A flat image in DWAB (32-row blocks) is smaller than its DWAA re-encode (16-row blocks).
    source = os.path.join(folder, "flat.exr")
    spec = ImageSpec(512, 256, 3, "half")
    spec.attribute("compression", "dwab")
    out = ImageOutput.create(source)
    assert out.open(source, spec), out.geterror()
    out.write_image(np.ones((256, 512, 3), dtype=np.float16))
    out.close()

    outcome = resolutions_bg_blender_hdr.generate_lower_resolutions({"file_path": source, "asset_data": {}})

    assert outcome == {"error": "no-size-gain"}, outcome


def main() -> None:
    # The memory test runs first: ru_maxrss is a lifetime peak, so a later test cannot measure growth.
    for test in (
        test_large_hdr_streams_and_keeps_its_values,
        test_a_single_channel_hdr_comes_out_grey_rgb,
        test_an_unreadable_hdr_is_raised,
        test_an_hdr_whose_variants_never_shrink_is_an_error,
    ):
        with tempfile.TemporaryDirectory() as folder:
            test(folder)


main()
