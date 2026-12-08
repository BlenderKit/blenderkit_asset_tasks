"""Generate lower resolutions for texture-based assets in Blender background.

This script iterates over all images in the current .blend, computes the
closest standard resolution, creates downscaled copies into a resolution-
specific textures directory, saves a new .blend copy per resolution level,
and writes its outcome as JSON: the generated files, or why there are none.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import bpy

# Path injection so Blender can import our utils when running in background
dir_path = os.path.dirname(os.path.realpath(__file__))
parent_path = os.path.join(dir_path, os.path.pardir)
if parent_path not in sys.path:
    sys.path.append(parent_path)
from blenderkit_server_utils import image_utils, paths, log  # isort: skip  # noqa: E402

# Constants
MIN_NO_PREVIEW_VERSION = (3, 0, 0)
# Images Blender creates for itself; they are never asset textures. By type, not name:
# a second compositor viewer is called "Viewer Node.002".
NON_TEXTURE_IMAGE_TYPES = frozenset({"RENDER_RESULT", "COMPOSITING"})
# Image sources backed by a texture file; a GENERATED color grid has nothing to downscale.
TEXTURE_SOURCES = frozenset({"FILE", "TILED"})


logger = log.create_logger(__name__)


def _log_ram_usage() -> None:
    """Log current system RAM usage."""
    try:
        import psutil

        mem = psutil.virtual_memory()
        used_gb = mem.used / (1024**3)
        available_gb = mem.available / (1024**3)
        total_gb = mem.total / (1024**3)
        process_mb = psutil.Process(os.getpid()).memory_info().rss / (1024**2)
        logger.info(
            "[RAM] process=%d MB | used=%.1f/%.1f GB | available=%.1f GB",
            process_mb,
            used_gb,
            total_gb,
            available_gb,
        )
    except ImportError:
        _log_ram_usage_fallback()


def _log_ram_usage_fallback() -> None:
    """Log RAM usage without psutil using OS-native APIs.

    On Windows uses ctypes GlobalMemoryStatusEx, on Linux reads /proc.
    """
    try:
        if sys.platform == "win32":
            _log_ram_win32()
        elif sys.platform == "linux":
            _log_ram_linux()
        else:
            logger.warning("[RAM] unsupported platform, install psutil")
    except (OSError, ValueError, KeyError):
        logger.warning("[RAM] failed to read RAM info")


def _log_ram_win32() -> None:
    """Log RAM on Windows via ctypes GlobalMemoryStatusEx."""
    import ctypes
    import ctypes.wintypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.wintypes.DWORD),
            ("dwMemoryLoad", ctypes.wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))

    total_gb = stat.ullTotalPhys / (1024**3)
    available_gb = stat.ullAvailPhys / (1024**3)
    used_gb = total_gb - available_gb
    logger.info(
        "[RAM] used=%.1f/%.1f GB | available=%.1f GB",
        used_gb,
        total_gb,
        available_gb,
    )


def _log_ram_linux() -> None:
    """Log RAM on Linux by reading /proc/meminfo."""
    min_parts = 2
    mem = {}
    with open("/proc/meminfo", encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= min_parts:
                mem[parts[0].rstrip(":")] = int(parts[1])

    total_kb = mem.get("MemTotal", 0)
    available_kb = mem.get("MemAvailable", 0)
    total_gb = total_kb / (1024**2)
    available_gb = available_kb / (1024**2)
    used_gb = total_gb - available_gb
    logger.info(
        "[RAM] used=%.1f/%.1f GB | available=%.1f GB",
        used_gb,
        total_gb,
        available_gb,
    )


def _is_texture(img: Any) -> bool:
    return img.type not in NON_TEXTURE_IMAGE_TYPES and img.source in TEXTURE_SOURCES


def _owned_textures() -> list[Any]:
    """Return the texture images this file owns.

    Images linked from another .blend (often a packed library) are read-only:
    Blender refuses to rename, scale or unpack them, so they are left as they are.

    Returns:
        The texture images that are not linked.
    """
    return [img for img in bpy.data.images if _is_texture(img) and img.library is None]


def _file_missing(img: Any) -> bool:
    """Tell whether an image's file is neither packed nor on disk."""
    return img.packed_file is None and img.source == "FILE" and not os.path.isfile(bpy.path.abspath(img.filepath))


def _local_textures() -> list[Any]:
    """Return the owned texture images that have a file to read.

    An image whose file is gone (often a world HDR the asset never used) is never
    touched: Blender 5.0 crashes freeing the buffers of an image that failed to
    load ('Rubber Tiles', October 2026).

    Returns:
        The images to downscale.
    """
    return [img for img in _owned_textures() if not _file_missing(img)]


def _strip_png_text_from_textures() -> None:
    """Drop the text metadata from the texture files before Blender reads their pixels.

    Blender 2.93 crashes writing a JPEG from a PNG carrying EXIF or XMP text
    (Marble Polished Slab 001a, Ivy Plant in Glass Flask; October 2026). The files
    are the job's own unpacked copies; packed images are left alone.
    """
    for img in _local_textures():
        if img.packed_file is not None:
            continue
        path = bpy.path.abspath(img.filepath)
        if os.path.isfile(path) and (removed := image_utils.strip_png_text(path)):
            logger.info("Removed %d bytes of PNG text from %s", removed, img.name)


def _raise_on_truncated_textures() -> None:
    """Fail the asset before Blender reads a texture file that is cut short.

    Raises:
        RuntimeError: When a texture file ends before its own pixel data.
    """
    truncated = [
        img.name
        for img in _local_textures()
        if img.source == "FILE"
        and img.packed_file is None
        and image_utils.exr_is_truncated(bpy.path.abspath(img.filepath))
    ]
    if truncated:
        raise RuntimeError(
            f"{len(truncated)} image(s) have no pixel data, files truncated: " + ", ".join(truncated[:5]),
        )


def get_current_resolution() -> int:
    """Find the maximum image resolution in the .blend file.

    Reading an image's size makes Blender load all its pixels, so each image is freed
    again right away: 'Space Launch System (SLS) Rocket' (80 textures) ran out of 16 GB
    here before the first texture was scaled (October 2026).

    Returns:
        The maximum of width/height across the file's own texture images.
    """
    actres = 0
    for img in _local_textures():
        actres = max(actres, img.size[0], img.size[1])
        img.buffers_free()
    return actres


def _compute_original_textures_size() -> int:
    """Compute the total source size of the file's own texture images."""
    return sum(image_utils.image_file_size(img) for img in _local_textures())


def _prepare_texture_dir(asset_data: dict[str, Any], resolution: str) -> str:
    """Ensure and return the Blender-relative texture directory for resolution."""
    tex_dir_path = paths.get_texture_directory(asset_data, resolution=resolution)
    tex_dir_abs = bpy.path.abspath(tex_dir_path)
    if not os.path.exists(tex_dir_abs):
        os.makedirs(tex_dir_abs, exist_ok=True)
    return tex_dir_path


def _free_all_image_buffers() -> None:
    """Free pixel buffers for all images in the scene to minimize RAM usage."""
    for img in bpy.data.images:
        img.buffers_free()


def _process_images_for_resolution(tex_dir_path: str, *, p2res: str, orig_res: str) -> int:
    """Process and write all images for the given resolution; return total size.

    Frees all image buffers before each image to ensure only one image's
    pixel data is loaded in RAM at a time.
    """
    reduced_total = 0
    for img in _local_textures():
        logger.info("Scaling image %s (%dx%d)", img.name, img.size[0], img.size[1])
        if img.size[0] == 0 or img.size[1] == 0:
            logger.warning("Image %s is empty", img.name)
            continue

        _free_all_image_buffers()

        fp = paths.get_texture_filepath(tex_dir_path, img, resolution=p2res)
        if p2res == orig_res and max(img.size) > image_utils.WIDEST_WRITABLE_SIDE:
            img["blenderkit_original_path"] = img.filepath
            image_utils.keep_source_file(img, fp)
        elif p2res == orig_res:
            img["blenderkit_original_path"] = img.filepath
            image_utils.make_possible_reductions_on_image(
                img,
                fp,
                do_reductions=True,
                do_downscale=False,
            )
        else:
            image_utils.make_possible_reductions_on_image(
                img,
                fp,
                do_reductions=False,
                do_downscale=True,
            )

        reduced_total += image_utils.image_file_size(img)

        img.pack()
        img.buffers_free()
        _log_ram_usage()

    return reduced_total


def _save_resolution_blend(fpath: str) -> None:
    """Save a copy of the current .blend to the given path."""
    if bpy.app.version >= MIN_NO_PREVIEW_VERSION:
        bpy.context.preferences.filepaths.file_preview_type = "NONE"
    bpy.ops.wm.save_as_mainfile(filepath=fpath, compress=True, copy=True)


def _open_asset_blend(file_path: str) -> None:
    """Open the asset .blend file and immediately free all image pixel buffers.

    Blender eagerly decompresses all image data into RAM on file open.
    By freeing buffers right away, peak memory stays low. Pixels will be
    reloaded one-by-one from external files during processing.

    Args:
        file_path: Absolute path to the asset .blend file.
    """
    bpy.ops.wm.open_mainfile(filepath=file_path, use_scripts=False)
    _free_all_image_buffers()
    logger.info("Opened %s and freed image buffers", file_path)
    _log_ram_usage()


def generate_lower_resolutions(data: dict[str, Any]) -> dict[str, Any]:
    """Generate lower-resolution .blend copies with downscaled textures.

    Steps:
        1. Open the asset .blend and immediately free image buffers to avoid OOM.
        2. Compute the current asset resolution.
        3. Round to the nearest standard resolution (4k, 2k, 1k, 512).
        4. For each step down, write textures into a resolution-specific directory and save a copy of the .blend.
        5. Collect created files in a list for the caller to upload.

    Args:
        data: Input dict with 'asset_data' and 'file_path'.

    Returns:
        {"files": [{"type", "index", "file_path"}, ...]} for the levels whose textures
        came out smaller, {"not_applicable": reason} for an asset that needs no lower
        resolutions, or {"error": paths.RESOLUTIONS_NO_SIZE_GAIN} when no level shrank.

    Raises:
        RuntimeError: When the asset has images but none of them has pixel data, or
            all its textures are linked from other .blend files.
    """
    _open_asset_blend(data["file_path"])
    _strip_png_text_from_textures()
    _raise_on_truncated_textures()

    files: list[dict[str, Any]] = []
    asset_data = data["asset_data"]
    base_fpath = bpy.data.filepath

    actual_resolution = get_current_resolution()
    logger.info("Current asset resolution: %d", actual_resolution)
    if actual_resolution <= 0:
        unreadable = [img.name for img in _owned_textures()]
        if unreadable:
            raise RuntimeError(
                f"{len(unreadable)} image(s) have no pixel data, files missing or unreadable: "
                + ", ".join(unreadable[:5]),
            )
        linked = [img.name for img in bpy.data.images if _is_texture(img) and img.library is not None]
        if linked:
            raise RuntimeError(
                f"{len(linked)} texture image(s) are linked from other .blend files and cannot be downscaled: "
                + ", ".join(linked[:5]),
            )
        logger.info("No image textures, procedural asset -> skipping")
        return {"not_applicable": paths.RESOLUTIONS_PROCEDURAL}

    p2res = paths.round_to_closest_resolution(actual_resolution)
    orig_res = p2res
    logger.info("Starting resolution key: %s", p2res)

    if p2res == paths.rkeys[0]:
        logger.info("Asset is at the lowest possible resolution -> skipping")
        return {"not_applicable": paths.RESOLUTIONS_SMALLEST}

    original_textures_filesize = _compute_original_textures_size()

    finished = False
    while not finished:
        blend_file_name = os.path.basename(base_fpath)
        dirn = os.path.dirname(base_fpath)
        fn_strip, ext = os.path.splitext(blend_file_name)

        fn = fn_strip + paths.resolution_suffix[p2res] + ext
        fpath = os.path.join(dirn, fn)

        tex_dir_path = _prepare_texture_dir(asset_data, p2res)

        reduced_textures_filessize = _process_images_for_resolution(
            tex_dir_path,
            p2res=p2res,
            orig_res=orig_res,
        )

        logger.info("Saving resolution blend: %s", fpath)
        _save_resolution_blend(fpath)

        if reduced_textures_filessize < original_textures_filesize:
            logger.info(
                "Textures size reduced from %d to %d",
                original_textures_filesize,
                reduced_textures_filessize,
            )
            files.append({"type": p2res, "index": 0, "file_path": fpath})
        else:
            logger.info(
                "Skipping resolution %s: not reduced (orig=%d, gen=%d)",
                p2res,
                original_textures_filesize,
                reduced_textures_filessize,
            )

        logger.info("Prepared resolution file: %s", p2res)
        if paths.rkeys.index(p2res) == 0:
            finished = True
        else:
            p2res = paths.rkeys[paths.rkeys.index(p2res) - 1]

    logger.info("Prepared resolution files: %s", files)
    if not files:
        return {"error": paths.RESOLUTIONS_NO_SIZE_GAIN}
    return {"files": files}


if __name__ == "__main__":
    logger.info("Background resolution generator (non-HDR)")
    datafile = sys.argv[-1]
    try:
        with open(datafile, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        logger.exception("Failed to read JSON input: %s", datafile)
        sys.exit(2)

    outcome = generate_lower_resolutions(data)
    try:
        with open(data["result_filepath"], "w", encoding="utf-8") as f:
            json.dump(outcome, f, ensure_ascii=False, indent=4)
    except OSError:
        logger.exception(
            "Failed to write result JSON: %s",
            data.get("result_filepath"),
        )
        sys.exit(3)

    sys.exit(0)
