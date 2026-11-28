"""Patch planning, stale confirmations, clipboard invalidation and float atlases."""
import base64
import importlib.util
import json
import sys
import traceback
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t

addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
baseline = '--baseline' in sys.argv
if baseline:
    addon.unregister()
    spec = importlib.util.spec_from_file_location('quality_baseline', t.HERE/'fixtures/5.7.4/sprotile.py')
    addon = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = addon
    spec.loader.exec_module(addon)
    t.addon = addon
    addon.register()


def setup():
    obj, bm, atlas, mat = t.setup()
    scene = bpy.context.scene
    scene.sprotile_patch_projection = 'SURFACE'
    scene.sprotile_patch_fit = 'RECTANGLE'
    scene.sprotile_rectangle_corner_mode = 'AUTO'
    return obj, bm, atlas, mat


def test_resolve_only_used_slots():
    obj, bm, atlas, mat = setup()
    obj.data.materials.append(mat.copy())
    t.select_faces(obj, [0, 1, 2, 3])
    bm.faces[3].material_index = 1
    for operation in (addon.rectangle_preview_signature, addon.rectangle_preview_pixels, addon.map_selected_patches_to_active):
        with patch.object(addon, 'atlas_for_material_index', wraps=addon.atlas_for_material_index) as resolve:
            operation(bpy.context)
            assert sorted(call.args[1] for call in resolve.call_args_list) == [0, 1], operation.__name__
    obj.data.materials[1] = t.material(t.image())
    try:
        addon.rectangle_preview_pixels(bpy.context)
    except ValueError as error:
        assert 'atlas' in str(error)
    else:
        raise AssertionError('Second operation reused stale atlas bindings')


def test_native_tessellation_agreement():
    bm = bmesh.new()
    try:
        def polygon(points):
            return bm.faces.new([bm.verts.new((x, y, 0)) for x, y in points])
        tri = polygon([(0,0), (1,0), (0,1)])
        ngon = polygon([(3,0), (5,0), (5,2), (4,1), (3,2)])
        bm.normal_update()
        with patch.object(bmesh, 'new', side_effect=AssertionError('Triangle unnecessarily copied')):
            assert addon.patch_triangles([tri]) == [tuple(tri.loops)]
        def canonical(triangle):
            ids = tuple(loop.vert.index for loop in triangle)
            return min(ids[i:] + ids[:i] for i in range(3))
        bm.verts.index_update()
        assert sorted(map(canonical, addon.patch_triangles([tri, ngon]))) == sorted(map(canonical, bm.calc_loop_triangles()))
    finally:
        bm.free()


def test_changed_uv_destination():
    obj, bm, atlas, mat = setup()
    obj.data.uv_layers.new(name='Other target')
    obj.data.uv_layers.active_index = 0
    signature = addon.rectangle_preview_signature(bpy.context)
    obj.data.uv_layers.active_index = 1
    before = t.uv_values(bm, 'Other target')
    op = SimpleNamespace(signature=signature, report=lambda *args: None)
    assert addon.MESH_OT_sprotile_preview_rectangle.execute(op,bpy.context) == {'CANCELLED'}
    assert t.uv_values(bm, 'Other target') == before


def test_expanded_edit_scope():
    obj, bm, atlas, mat = setup()
    signature = addon.rectangle_preview_signature(bpy.context)
    t.leave()
    other = t.object_mesh(mat, 'Second edit mesh')
    other.select_set(True)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    bm2 = bmesh.from_edit_mesh(other.data)
    for face in bm2.faces:
        face.select_set(True)
    before = t.uv_values(bm2, 'Original UVs')
    op = SimpleNamespace(signature=signature, report=lambda *args: None)
    assert addon.MESH_OT_sprotile_preview_rectangle.execute(op,bpy.context) == {'CANCELLED'}
    assert t.uv_values(bm2, 'Original UVs') == before


def test_recapture_only_invalidates_its_slot():
    obj, bm, atlas, mat = setup()
    scene = bpy.context.scene
    key_a, key_b = (scene.session_uid, 'a'), (scene.session_uid, 'b')
    other = bpy.data.scenes.new('Other clipboard')
    other_key = (other.session_uid, 'a')
    try:
        for key in (key_a, key_b, other_key):
            addon._clipboard_previews[key] = ('signature', 'payload')
            addon._clipboard_preview_pending[key] = 'signature'
        assert bpy.ops.mesh.sprotile_capture_blend_tile(slot='A') == {'FINISHED'}
        for cache in (addon._clipboard_previews, addon._clipboard_preview_pending):
            assert key_a not in cache and key_b in cache and other_key in cache
    finally:
        addon._clipboard_previews.clear()
        addon._clipboard_preview_pending.clear()
        bpy.data.scenes.remove(other)


def test_nonfinite_image_preview():
    obj, bm, atlas, mat = setup()
    image = bpy.data.images.new('Float test', 128, 64, float_buffer=True)
    image.pixels.foreach_set([float('inf'), float('-inf'), .25, 1.] * (128*64))
    t.capture(image)
    scene = bpy.context.scene
    key = (scene.session_uid, 'a')
    _, sig = addon.clipboard_preview_source(scene, 'a')
    addon._clipboard_preview_pending[key] = sig
    addon.process_clipboard_previews()
    raw = zlib.decompress(base64.b64decode(addon._clipboard_previews[key][1][2:]))
    assert raw[:4] == bytes((255, 0, 64, 255))
    scene.sprotile_preset_name = 'Float sources'
    assert bpy.ops.mesh.sprotile_save_preset(source='CURRENT') == {'FINISHED'}
    assert len(zlib.decompress(base64.b64decode(addon.selected_preset(scene).preview_data[2:]))) == 48*48*4


results = []
for test in (test_resolve_only_used_slots, test_native_tessellation_agreement, test_changed_uv_destination,
             test_expanded_edit_scope, test_recapture_only_invalidates_its_slot, test_nonfinite_image_preview):
    try:
        test()
    except Exception:
        results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
    else:
        results.append(dict(name=test.__name__, passed=True))
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
path = t.HERE / ('quality_575_baseline.json' if baseline else 'quality_575_results.json')
path.write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
t.leave()
addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
