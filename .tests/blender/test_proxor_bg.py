"""prxc_bg_blender.py must write a readable proxor covering everything the model shows.

Runs inside Blender, not unittest; needs the bk_proxor submodule:
    blender --background --factory-startup --python-exit-code 1 --python .tests/blender/test_proxor_bg.py
"""

import json
import os
import runpy
import sys
import tempfile

import bpy

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CURVE_X = 5.0
LEAF_Y = 20.0
CUTTER_X = -50.0


def main() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=128, ring_count=64)
    bpy.ops.curve.primitive_bezier_circle_add(location=(CURVE_X, 0, 0))
    bpy.context.active_object.data.bevel_depth = 0.2

    # Particles that only show in renders are part of the asset, a cutter that never renders is not.
    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(100, 0, 0))
    leaf = bpy.context.active_object
    leaf.hide_viewport = leaf.hide_render = True
    bpy.ops.mesh.primitive_plane_add(location=(0, LEAF_Y, 0))
    emitter = bpy.context.active_object
    modifier = emitter.modifiers.new("leaves", "PARTICLE_SYSTEM")
    settings = emitter.particle_systems[0].settings
    settings.type = "HAIR"
    settings.count = 50
    settings.render_type = "OBJECT"
    settings.instance_object = leaf
    emitter.show_instancer_for_render = emitter.show_instancer_for_viewport = False
    modifier.show_viewport = False
    bpy.ops.mesh.primitive_cube_add(location=(CUTTER_X, 0, 0))
    bpy.context.active_object.hide_render = True

    folder = tempfile.mkdtemp()
    result_path = os.path.join(folder, "result.json")
    script = runpy.run_path(os.path.join(REPO_ROOT, "blender_bg_scripts", "prxc_bg_blender.py"))
    script["generate_prxc"](
        {"asset_data": {"assetBaseId": "base-id"}, "temp_folder": folder, "result_filepath": result_path},
    )

    with open(result_path, encoding="utf-8") as f:
        (outcome,) = json.load(f)
    assert outcome["type"] == "prxc"
    assert os.path.basename(outcome["file_path"]) == "base-id.prxc"

    sys.path.append(REPO_ROOT)
    from bk_proxor import prx_format

    # The file is in centimetres, with Y and Z swapped.
    stored = prx_format.read_prx(outcome["file_path"])["data"]["mesh"]["pos"]
    points = [(x / 100, y / 100, z / 100) for x, z, y in stored]
    assert points, "the proxor has a mesh"
    assert max(point[0] for point in points) > CURVE_X, "curves are part of the proxor"
    assert max(point[1] for point in points) > LEAF_Y - 1, "so are render-only particles"
    assert min(point[0] for point in points) > CUTTER_X / 2, "objects that never render are left out"


main()
