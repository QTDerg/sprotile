"""Blender integration checks and an editable Map as Patch comparison scene.

Run with Blender 5.1 (or a compatible version):
  blender --background --factory-startup --python tests/test_patch_mapping.py

This intentionally uses Blender's real BMesh, materials, Edit Mode and operators.
The source addon is loaded from the parent directory, never from user addons.
"""

from pathlib import Path
import importlib.util
import json
import math
import sys
import traceback

import bpy
import bmesh
from mathutils import Matrix, Quaternion, Vector


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "sprotile"
RESULTS = []
EPS = 2e-6
VERTS = [(0, 0, 0), (3, 0, 0), (3, 2, 0), (1.1, 2, 0), (0, 2, 0)]
FACES = [(0, 1, 3), (1, 2, 3), (0, 3, 4)]


sys.path.insert(0, str(HERE))
import sprotile_loader  # noqa: E402
addon = sprotile_loader.load("sprotile_patch_test")
addon.register()


def near(actual, expected, message="values differ"):
    assert len(actual) == len(expected), message
    assert all(abs(a - b) < EPS for a, b in zip(actual, expected)), (
        message, tuple(actual), tuple(expected)
    )


def run(name, function):
    try:
        detail = function()
    except Exception:
        RESULTS.append({"name": name, "passed": False, "traceback": traceback.format_exc()})
        print("FAIL:", name)
        traceback.print_exc()
    else:
        RESULTS.append({"name": name, "passed": True, "detail": detail})
        print("PASS:", name)


def make_bmesh(verts=VERTS, faces=FACES):
    bm = bmesh.new()
    for co in verts:
        bm.verts.new(co)
    bm.verts.ensure_lookup_table()
    for indices in faces:
        bm.faces.new([bm.verts[i] for i in indices])
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.index_update()
    bm.normal_update()
    return bm, bm.loops.layers.uv.new("UVMap")


def snapshot_uvs(bm, layer):
    return [[tuple(loop[layer].uv) for loop in face.loops] for face in bm.faces]


def check_shared(faces, layer):
    values = {}
    shared = 0
    for face in faces:
        for loop in face.loops:
            uv = tuple(loop[layer].uv)
            if loop.vert in values:
                near(uv, values[loop.vert], "patch seam at a shared vertex")
                shared += 1
            values[loop.vert] = uv
    assert shared >= 2, "fixture did not exercise shared vertices"
    return values


def test_three_triangles():
    bm, uv = make_bmesh()
    try:
        addon.map_patch_to_tile(list(bm.faces), uv, Matrix.Identity(4), 1, 0, 64, 64, 128, 128)
        values = check_shared(bm.faces, uv)
        us, vs = zip(*values.values())
        near((min(us), max(us), min(vs), max(vs)), (0.5, 1, 0.5, 1))
        assert len({tuple(round(x, 5) for x in point) for point in values.values()}) == 5
        centroids = [tuple(sum(loop[uv].uv[k] for loop in face.loops) / 3 for k in (0, 1)) for face in bm.faces]
        assert len(set(centroids)) == 3, "all triangles repeated the same tile chart"
        areas = []
        for face in bm.faces:
            a, b, c = [loop[uv].uv for loop in face.loops]
            areas.append(abs((b.x-a.x)*(c.y-a.y) - (b.y-a.y)*(c.x-a.x)) / 2)
        assert min(areas) > 0.005, "a triangle collapsed"
        near((sum(areas),), (0.25,), "the three triangles should cover the rectangle exactly once")
        return {"shared_vertices": len(values), "triangle_uv_areas": areas, "tile_bounds": [0.5, 1, 0.5, 1]}
    finally:
        bm.free()


def test_original_per_face():
    bm, uv = make_bmesh()
    try:
        # Each triangle covers the tile half matching its geometric orientation.
        expected_faces = [((.5,.5),(1,.5),(.5,1)),
                          ((1,.5),(1,1),(.5,1)),
                          ((.5,.5),(1,1),(.5,1))]
        for face, expected_uvs in zip(bm.faces, expected_faces):
            addon.map_face_to_tile(face, uv, 1, 0, 64, 64, 128, 128)
            for loop, expected in zip(face.loops, expected_uvs):
                near(loop[uv].uv, expected, "upright triangle corner mapping changed")
        return "Each triangle uses three tile corners with a consistent geometric orientation."
    finally:
        bm.free()


def test_rectangular_transforms():
    bm, uv = make_bmesh()
    try:
        normalized = addon.patch_vertex_uvs(list(bm.faces), Matrix.Identity(4))
        checked = 0
        # Literal quarter-turn expectations, independent of the addon transform helper.
        for rotation in (0, 90, 180, 270):
            for flip_u, flip_v in ((False, False), (True, False), (False, True), (True, True)):
                addon.map_patch_to_tile(list(bm.faces), uv, Matrix.Identity(4), 2, 1, 64, 32, 256, 128,
                                       rotation, flip_u, flip_v, inset_px=0.75)
                for face in bm.faces:
                    for loop in face.loops:
                        u, v = normalized[loop.vert]
                        if rotation == 90:
                            u, v = 1-v, u
                        elif rotation == 180:
                            u, v = 1-u, 1-v
                        elif rotation == 270:
                            u, v = v, 1-u
                        if flip_u:
                            u = 1-u
                        if flip_v:
                            v = 1-v
                        expected = ((128 + 0.75 + u * 62.5) / 256, (64 + 0.75 + v * 30.5) / 128)
                        near(loop[uv].uv, expected, "rectangular rotation/flip/inset mismatch")
                        checked += 1
                check_shared(bm.faces, uv)
        return {"transform_combinations": 16, "loop_coordinates_checked": checked}
    finally:
        bm.free()


def test_world_transforms():
    bm, _ = make_bmesh()
    try:
        checked = []
        for scale in ((2.0, 0.4, 1.6), (-2.0, 0.4, 1.6)):
            transform = (Matrix.Translation((5, -7, 2)) @ Quaternion(Vector((1, 2, 3)).normalized(), 0.63).to_matrix().to_4x4()
                         @ Matrix.Diagonal((*scale, 1)))
            baked, _ = make_bmesh([transform @ Vector(co) for co in VERTS])
            try:
                actual = addon.patch_vertex_uvs(list(bm.faces), transform)
                expected = addon.patch_vertex_uvs(list(baked.faces), Matrix.Identity(4))
                for va, vb in zip(bm.verts, baked.verts):
                    near(actual[va], expected[vb], "world projection differs from baked geometry")
                checked.append(scale)
            finally:
                baked.free()
        return {"object_scales": checked}
    finally:
        bm.free()


def test_view_projection():
    bm, _ = make_bmesh()
    try:
        chart = addon.patch_vertex_uvs(list(bm.faces), Matrix.Identity(4), projection='VIEW',
                                      view_rotation=Quaternion((1, 0, 0, 0)))
        for vert in bm.verts:
            near(chart[vert], (vert.co.x / 3, vert.co.y / 2), "identity view should project world XY")
        # A view along the plane cannot produce a usable two-dimensional chart.
        edge_on = Quaternion(Vector((1, 0, 0)), math.pi / 2)
        try:
            addon.patch_vertex_uvs(list(bm.faces), Matrix.Identity(4), projection='VIEW', view_rotation=edge_on)
        except ValueError:
            pass
        else:
            raise AssertionError("edge-on VIEW projection should reject a collapsed chart")
        return "Identity view maps XY correctly; edge-on view is rejected."
    finally:
        bm.free()


def test_disconnected():
    verts = VERTS + [(co[0]+7, co[1], co[2]) for co in VERTS]
    faces = FACES + [tuple(i+5 for i in face) for face in FACES]
    bm, uv = make_bmesh(verts, faces)
    try:
        patches = list(addon.connected_face_patches(list(bm.faces)))
        assert sorted(len(patch) for patch in patches) == [3, 3]
        assert len(set().union(*(set(patch) for patch in patches))) == 6
        for patch in patches:
            addon.map_patch_to_tile(patch, uv, Matrix.Identity(4), 0, 0, 64, 64, 128, 128)
            values = check_shared(patch, uv)
            near((min(p[0] for p in values.values()), max(p[0] for p in values.values()),
                  min(p[1] for p in values.values()), max(p[1] for p in values.values())), (0, .5, .5, 1))
        return {"connected_component_face_counts": [3, 3]}
    finally:
        bm.free()


def leave_edit():
    if bpy.context.object is not None and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def create_object(name, verts=VERTS, faces=FACES):
    leave_edit()
    mesh = bpy.data.meshes.new(name + " Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj


def make_material(name, image):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    output = nodes.new('ShaderNodeOutputMaterial')
    emission = nodes.new('ShaderNodeEmission')
    texture = nodes.new('ShaderNodeTexImage')
    texture.image = image
    texture.interpolation = 'Closest'
    material.node_tree.links.new(texture.outputs['Color'], emission.inputs['Color'])
    material.node_tree.links.new(emission.outputs['Emission'], output.inputs['Surface'])
    return material


def scene_settings():
    scene = bpy.context.scene
    scene.sprotile_active_col = 0
    scene.sprotile_active_row = 0
    scene.sprotile_tile_size = 64
    scene.sprotile_tile_mode = 'FULL'
    scene.sprotile_rotation = '0'
    scene.sprotile_flip_u = False
    scene.sprotile_flip_v = False
    scene.sprotile_use_uv_inset = False
    scene.sprotile_mapping_mode = 'PATCH'
    scene.sprotile_patch_projection = 'SURFACE'
    return scene


def test_selected_operator():
    # Two extras deliberately have no selected vertices in common with the patch.
    verts = VERTS + [(5, 0, 0), (6, 0, 0), (5, 1, 0), (7, 0, 0), (8, 0, 0), (7, 1, 0)]
    obj = create_object("Operator integration fixture", verts, FACES + [(5, 6, 7), (8, 9, 10)])
    image = bpy.data.images.new("Operator same atlas", width=128, height=128)
    obj.data.materials.append(make_material("Atlas slot A", image))
    obj.data.materials.append(make_material("Atlas slot B", image))
    scene_settings()
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    uv = bm.loops.layers.uv.verify()
    tint = bm.loops.layers.color.new("Tint")
    for i, face in enumerate(bm.faces):
        face.select_set(False)
        face.material_index = i % 2
        for j, loop in enumerate(face.loops):
            loop[uv].uv = (-2-i * .1, -3-j * .1)
            loop[tint] = (i / 7, j / 5, .4, 1)
    for face in list(bm.faces)[:3]:
        face.select_set(True)
    bm.faces[4].hide_set(True)
    # Even a hidden selected flag must not opt the hidden face into painting.
    bm.faces[4].select = True
    baseline_uvs = snapshot_uvs(bm, uv)
    baseline_tint = [[tuple(loop[tint]) for loop in face.loops] for face in bm.faces]
    topology = (len(bm.verts), len(bm.edges), len(bm.faces), [[v.index for v in face.verts] for face in bm.faces])
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    result = bpy.ops.mesh.sprotile_map_selected()
    assert result == {'FINISHED'}, result
    check_shared(list(bm.faces)[:3], uv)
    for index in (3, 4):
        assert snapshot_uvs(bm, uv)[index] == baseline_uvs[index], "hidden/unselected UVs changed"
    assert [[tuple(loop[tint]) for loop in face.loops] for face in bm.faces] == baseline_tint, "Tint changed"
    assert topology == (len(bm.verts), len(bm.edges), len(bm.faces), [[v.index for v in face.verts] for face in bm.faces]), "topology changed"
    # An explicit per-face override must work even while the persistent mode is PATCH.
    result = bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE')
    assert result == {'FINISHED'}, result
    expected_faces = [((0,.5),(.5,.5),(0,1)), ((.5,.5),(.5,1),(0,1)), ((0,.5),(.5,1),(0,1))]
    for face, expected_uvs in zip(list(bm.faces)[:3], expected_faces):
        for loop, expected in zip(face.loops, expected_uvs):
            near(loop[uv].uv, expected, "explicit per-face override ignored")
    result = bpy.ops.mesh.sprotile_map_patch()
    assert result == {'FINISHED'}, result
    check_shared(list(bm.faces)[:3], uv)
    leave_edit()
    return "Live Edit Mode: shared atlas across material slots, hidden/unselected UVs, Tint, topology, explicit patch and per-face operators."


def test_atomic_collapse():
    # A valid component is planned before an invalid one. Failure must also
    # preserve the valid component rather than leaving a partially mapped mesh.
    obj = create_object("Collapsed projection fixture", VERTS + [(5, 0, 0), (6, 0, 0), (7, 0, 0)],
                        FACES + [(5, 6, 7)])
    image = bpy.data.images.new("Collapse atlas", width=128, height=128)
    obj.data.materials.append(make_material("Collapse material", image))
    scene_settings()
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(obj.data)
    uv = bm.loops.layers.uv.verify()
    for face in bm.faces:
        face.select_set(True)
        for i, loop in enumerate(face.loops):
            loop[uv].uv = (-4+i * .1, -5-i * .1)
    before = snapshot_uvs(bm, uv)
    result = bpy.ops.mesh.sprotile_map_patch()
    assert result == {'CANCELLED'}, result
    assert snapshot_uvs(bm, uv) == before, "failed patch mapping partially modified UVs"
    leave_edit()
    return "Valid patch plus collapsed triangle cancels the operator and preserves all UVs."


def test_first_uv_layer():
    obj = create_object("First UV layer fixture")
    image = bpy.data.images.new("First UV atlas", width=128, height=128)
    obj.data.materials.append(make_material("First UV material", image))
    scene_settings()
    assert len(obj.data.uv_layers) == 0, "fixture unexpectedly has UV layers"
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    result = bpy.ops.mesh.sprotile_map_patch()
    assert result == {'FINISHED'}, result
    bm = bmesh.from_edit_mesh(obj.data)
    uv = bm.loops.layers.uv.active
    assert uv is not None, "operator did not create the first UV layer"
    values = check_shared(list(bm.faces), uv)
    near((min(p[0] for p in values.values()), max(p[0] for p in values.values()),
          min(p[1] for p in values.values()), max(p[1] for p in values.values())), (0, .5, .5, 1))
    leave_edit()
    return "A mesh without UV layers gets a complete continuous patch chart on its first map."


def test_pipette():
    obj = create_object("Pipette fixture")
    image = bpy.data.images.new("Pipette atlas", width=128, height=128)
    obj.data.materials.append(make_material("Pipette material", image))
    scene = scene_settings()
    scene.sprotile_active_col = 1
    scene.sprotile_active_row = 1
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    assert bpy.ops.mesh.sprotile_map_patch() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.faces.active = bm.faces[1]
    scene.sprotile_active_col = 0
    scene.sprotile_active_row = 0
    scene.sprotile_rotation = '270'
    scene.sprotile_flip_u = True
    scene.sprotile_flip_v = True
    assert bpy.ops.mesh.sprotile_pipette() == {'FINISHED'}
    assert (scene.sprotile_active_col, scene.sprotile_active_row) == (1, 1)
    assert (scene.sprotile_rotation, scene.sprotile_flip_u, scene.sprotile_flip_v) == ('270', True, True), "partial patch face changed the chosen orientation"
    uv = bm.loops.layers.uv.active
    addon.map_face_to_tile(bm.faces[1], uv, 0, 1, 64, 64, 128, 128, rotation=90)
    assert bpy.ops.mesh.sprotile_pipette() == {'FINISHED'}
    assert (scene.sprotile_active_col, scene.sprotile_active_row) == (0, 1)
    assert (scene.sprotile_rotation, scene.sprotile_flip_u, scene.sprotile_flip_v) == ('90', False, False), "canonical per-face orientation was not restored"
    leave_edit()
    return "Partial patch face samples its tile and keeps chosen orientation; canonical face restores rotation."


def build_comparison():
    leave_edit()
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    image = bpy.data.images.new("Sprotile diagnostic atlas - 128px, 64px tiles", width=128, height=128)
    colors = ((.10, .32, .48), (.48, .17, .20), (.16, .42, .21), (.35, .19, .48))
    pixels = []
    for y in range(128):
        for x in range(128):
            tx, ty = x % 64, y % 64
            color = colors[(y // 64) * 2 + x // 64]
            if x < 64 and y >= 64:
                color = (.035, .18, .30)
                if tx % 16 == 0 or ty % 16 == 0:
                    color = (.20, .52, .66)
                if (tx - 20) ** 2 + (ty - 23) ** 2 < 11**2:
                    color = (1.0, .42, .10)
                if (42 <= tx <= 46 and 16 <= ty <= 45) or (ty >= 38 and abs(tx - 44) <= (52 - ty) * .8 and ty <= 51):
                    color = (.95, .98, .80)
                if tx <= 2 or ty <= 2 or tx >= 61 or ty >= 61:
                    color = (.035, .075, .10)
            pixels.extend((*color, 1))
    image.pixels.foreach_set(pixels)
    image.pack()
    material = make_material("Nearest pixel diagnostic atlas", image)
    objects = []
    for name, x, mode in (("01 - Per Face - each triangle repeats the tile", -3.55, 'PER_FACE'),
                          ("02 - Map as Patch - one continuous tile", .55, 'PATCH')):
        obj = create_object(name)
        obj.location = (x, -1, 0)
        obj.data.materials.append(material)
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        uv = bm.loops.layers.uv.verify()
        if mode == 'PATCH':
            addon.map_patch_to_tile(list(bm.faces), uv, obj.matrix_world, 0, 0, 64, 64, 128, 128)
        else:
            for face in bm.faces:
                addon.map_face_to_tile(face, uv, 0, 0, 64, 64, 128, 128)
        bm.to_mesh(obj.data)
        bm.free()
        obj.show_wire = True
        obj.show_all_edges = True
        objects.append(obj)
    white = bpy.data.materials.new("Comparison labels")
    white.diffuse_color = (.9, .95, 1, 1)
    white.use_nodes = True
    bsdf = white.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = (.9, .95, 1, 1)
    bsdf.inputs['Emission Color'].default_value = (.9, .95, 1, 1)
    bsdf.inputs['Emission Strength'].default_value = 1
    for label, x in (("PER FACE", -3.55), ("MAP AS PATCH", .55)):
        curve = bpy.data.curves.new(label, 'FONT')
        curve.body = label
        curve.size = .29
        text = bpy.data.objects.new(label, curve)
        bpy.context.collection.objects.link(text)
        text.location = (x, 1.32, 0)
        text.data.materials.append(white)
    text = bpy.data.texts.new("START HERE - Sprotile Patch Experiment")
    text.write("Sprotile 5.3.1 experimental\n\nLeft: original per-face tile mapping. Right: the same three triangles share one tile.\n\nSelect the right mesh, Tab to Edit Mode, select all faces, then open the Sprotile sidebar.\nChoose Map as Patch and Surface or View projection. The default tile is the top-left 64px tile.\nRotate / Flip / Inset work with both mapping modes. Disconnected face groups each receive a full tile.\nView projection requires a 3D View; look squarely at the patch for a useful result.\n\nThe mesh and packed atlas are self-contained. No external texture files are required.\n")
    scene = scene_settings()
    scene.render.engine = next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'))
    scene.world.color = (.035, .035, .035)
    scene.view_settings.view_transform = 'Standard'
    camera_data = bpy.data.cameras.new("Comparison camera")
    camera = bpy.data.objects.new("Comparison camera", camera_data)
    bpy.context.collection.objects.link(camera)
    camera.location = (0, .1, 10)
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 8.3
    scene.camera = camera
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 600
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.filepath = str(HERE / "comparison.png")
    bpy.ops.render.render(write_still=True)
    bpy.ops.object.select_all(action='DESELECT')
    objects[1].select_set(True)
    bpy.context.view_layer.objects.active = objects[1]
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                area.spaces.active.shading.type = 'MATERIAL'
                area.spaces.active.region_3d.view_rotation = Quaternion((1, 0, 0, 0))
                area.spaces.active.region_3d.view_perspective = 'ORTHO'
                area.spaces.active.region_3d.view_location = (0, .1, 0)
                area.spaces.active.region_3d.view_distance = 8
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.wm.save_as_mainfile(filepath=str(HERE / "comparison.blend"))
    return {"blend": str(HERE / "comparison.blend"), "preview": str(HERE / "comparison.png")}


run("three connected irregular triangles share one tile", test_three_triangles)
run("per-face triangles use upright tile corners", test_original_per_face)
run("rectangular tile, rotations, flips, pixel inset", test_rectangular_transforms)
run("nonuniform and negative object transforms match baked geometry", test_world_transforms)
run("explicit view projection and edge-on rejection", test_view_projection)
run("disconnected selections become separate patches", test_disconnected)
run("real selected operators, material slots and preserved data", test_selected_operator)
run("collapsed projection cancels without changing UVs", test_atomic_collapse)
run("first UV layer creation preserves patch references", test_first_uv_layer)
run("pipette preserves partial-patch orientation", test_pipette)
run("editable side-by-side comparison and rendered preview", build_comparison)

report = {"blender": bpy.app.version_string, "source": str(SOURCE),
          "passed": sum(result["passed"] for result in RESULTS), "total": len(RESULTS), "results": RESULTS}
HERE.mkdir(parents=True, exist_ok=True)
(HERE / "results.json").write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps({"passed": report["passed"], "total": report["total"], "results": str(HERE / 'results.json')}))
if report["passed"] != report["total"]:
    raise SystemExit(1)
