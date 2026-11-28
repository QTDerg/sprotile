"""Blender regressions for read-only failures and lazy brush UV allocation.

Run: blender --background --factory-startup --python tests/test_modal_fixes.py
"""
from pathlib import Path
import importlib.util
import json
import sys
import traceback
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import bmesh
from mathutils import Vector
import bpy_extras.view3d_utils as view_utils

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_modal_tests')
addon.register()
RESULTS = []


def run(name, function):
    try:
        detail = function()
    except Exception:
        RESULTS.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        print('FAIL:', name)
        traceback.print_exc()
    else:
        RESULTS.append(dict(name=name, passed=True, detail=detail))
        print('PASS:', name)


def fixture(name, textured=False, select=False):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    me = bpy.data.meshes.new(name)
    me.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    if textured:
        mat = bpy.data.materials.new(name + '_mat')
        mat.use_nodes = True
        node = mat.node_tree.nodes.new('ShaderNodeTexImage')
        node.image = bpy.data.images.new(name + '_atlas', 128, 128)
        me.materials.append(mat)
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(me)
    for f in bm.faces:
        f.select_set(select)
    bm.faces.active = None
    bpy.context.scene.sprotile_tile_size = 64
    bpy.context.scene.sprotile_active_col = 0
    bpy.context.scene.sprotile_active_row = 0
    return obj, bm


def no_selection_map():
    obj, bm = fixture('NoSelection', textured=True)
    result = bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE')
    assert result == {'CANCELLED'}, result
    assert len(bm.loops.layers.uv) == 0, 'cancelled mapping created a UV map'
    return 'CANCELLED; no UV layer created'


def no_uv_pipette():
    obj, bm = fixture('PipetteNoUVs', textured=True, select=True)
    scene = bpy.context.scene
    scene.sprotile_active_col, scene.sprotile_active_row = 3, 4
    before = scene.sprotile_active_col, scene.sprotile_active_row
    result = bpy.ops.mesh.sprotile_pipette()
    assert result == {'CANCELLED'}, result
    assert len(bm.loops.layers.uv) == 0, 'pipette created a UV map'
    assert (scene.sprotile_active_col, scene.sprotile_active_row) == before
    return 'CANCELLED; UV layers and current tile preserved'


def no_atlas_brush():
    obj, bm = fixture('BrushNoAtlas', select=True)
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    reports = []
    fake = SimpleNamespace(report=lambda *args: reports.append(args))
    with bpy.context.temp_override(area=area):
        result = addon.MESH_OT_sprotile_brush_paint.invoke(fake, bpy.context, SimpleNamespace())
    assert result == {'CANCELLED'}, result
    assert len(bm.loops.layers.uv) == 0, 'cancelled brush created a UV map'
    assert not fake.targets
    return 'CANCELLED; no UV layer created'


def oversized_pipette():
    obj, bm = fixture('PipetteOversizedTile', textured=True, select=True)
    uv = bm.loops.layers.uv.new('Authored UV')
    for face in bm.faces:
        for loop, value in zip(face.loops, ((0.1, 0.1), (0.8, 0.1), (0.1, 0.8))):
            loop[uv].uv = value
    before_uv = [tuple(loop[uv].uv) for face in bm.faces for loop in face.loops]
    scene = bpy.context.scene
    scene.sprotile_tile_size = 256
    scene.sprotile_active_col, scene.sprotile_active_row = 3, 4
    before_tile = scene.sprotile_active_col, scene.sprotile_active_row
    result = bpy.ops.mesh.sprotile_pipette()
    assert result == {'CANCELLED'}, result
    assert len(bm.loops.layers.uv) == 1
    assert [tuple(loop[uv].uv) for face in bm.faces for loop in face.loops] == before_uv
    assert (scene.sprotile_active_col, scene.sprotile_active_row) == before_tile
    return 'CANCELLED; existing UV data and current tile preserved'


def retained_occluder():
    plain, _bm = fixture('UntexturedOccluder')
    textured, _bm = fixture('TexturedTarget', textured=True)
    bpy.ops.object.mode_set(mode='OBJECT')
    plain.select_set(True)
    bpy.context.view_layer.objects.active = textured
    bpy.ops.object.mode_set(mode='EDIT')
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    fake = SimpleNamespace(report=lambda *args: None)
    # Stop before creating a draw handler. Actual target preparation must keep
    # the unpaintable foreground mesh available for nearest-hit occlusion.
    with bpy.context.temp_override(area=area):
        with patch.object(addon, 'get_window_region', return_value=None):
            result = addon.MESH_OT_sprotile_brush_paint.invoke(fake, bpy.context, SimpleNamespace())
    assert result == {'CANCELLED'}, result
    assert {target.obj.name for target in fake.targets} == {plain.name, textured.name}
    assert all(len(target.bm.loops.layers.uv) == 0 for target in fake.targets)
    return 'untextured foreground retained without creating any UV data'


def lazy_target():
    obj, bm = fixture('LazyBrush', textured=True, select=True)
    target = addon.PaintTarget(obj)
    assert target.has_atlas()
    assert len(bm.loops.layers.uv) == 0, 'constructing a brush target created a UV map'
    before = target.raycast(Vector((0.2, 0.2, 1)), Vector((0, 0, -1)))
    assert before is not None
    face, distance = before
    layer = target.uv_layer
    assert len(bm.loops.layers.uv) == 1
    assert target.uv_layer == layer
    addon.map_face_to_tile(face, layer, 0, 0, 64, 64, 128, 128)
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    assert target.is_valid and face.is_valid
    after = target.raycast(Vector((0.2, 0.2, 1)), Vector((0, 0, -1)))
    assert after is not None and after[0] == face and abs(after[1] - distance) < 1e-6
    assert any(loop[layer].uv.length_squared > 0 for loop in face.loops)
    return 'first paint creates one layer; cached BMesh, face and BVH stay valid'


def brush_paint_path():
    obj, bm = fixture('BrushPaintPath', textured=True, select=True)
    target = addon.PaintTarget(obj)
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    region = addon.get_window_region(area)
    assert region is not None
    mouse = region.width / 2, region.height / 2
    fake = SimpleNamespace(area=area, targets=[target], mouse_pos=mouse, painted=False,
                           blocked_by_preview=lambda *args: False)
    # Rays are deterministic because a background Blender has no live view
    # matrices. The real target/BVH, paint loop, layer creation and edit mesh
    # update all run unchanged.
    with bpy.context.temp_override(area=area, region=region):
        with patch.multiple(view_utils,
                            region_2d_to_origin_3d=lambda *args: Vector((3, 3, 1)),
                            region_2d_to_vector_3d=lambda *args: Vector((0, 0, -1)),
                            location_3d_to_region_2d=lambda *args: Vector(mouse)):
            addon.MESH_OT_sprotile_brush_paint.paint_at_mouse(fake, bpy.context)
        assert not fake.painted and len(bm.loops.layers.uv) == 0, 'empty stroke mutated UV layers'
        with patch.multiple(view_utils,
                            region_2d_to_origin_3d=lambda *args: Vector((0.2, 0.2, 1)),
                            region_2d_to_vector_3d=lambda *args: Vector((0, 0, -1)),
                            location_3d_to_region_2d=lambda *args: Vector(mouse)):
            addon.MESH_OT_sprotile_brush_paint.paint_at_mouse(fake, bpy.context)
    assert fake.painted and len(bm.loops.layers.uv) == 1
    assert target.is_valid
    values = [tuple(loop[target.uv_layer].uv) for face in bm.faces for loop in face.loops]
    assert len(set(values)) == 3
    return 'real paint path ignores misses and creates a layer on the first valid hit'


def first_layer_undo():
    obj, bm = fixture('BrushUVUndo', textured=True, select=True)
    # Background bpy.ops calls do not automatically advance the undo stack.
    # Capture the same before/after states as the brush's UNDO modal operator.
    bpy.ops.ed.undo_push(message='Before first brush UV layer')
    target = addon.PaintTarget(obj)
    face = next(iter(target.bm.faces))
    layer = target.uv_layer
    addon.map_face_to_tile(face, layer, 0, 0, 64, 64, 128, 128)
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    expected = [tuple(loop[layer].uv) for loop in face.loops]
    bpy.ops.ed.undo_push(message='First brush UV layer')
    assert bpy.ops.ed.undo() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(bpy.context.active_object.data)
    assert len(bm.loops.layers.uv) == 0, 'undo left the newly created UV layer'
    assert bpy.ops.ed.redo() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(bpy.context.active_object.data)
    layer = bm.loops.layers.uv.active
    assert layer is not None
    restored = [tuple(loop[layer].uv) for face in bm.faces for loop in face.loops]
    assert restored == expected
    return 'edit-mode undo removes first UV layer; redo restores layer and UV values'


run('cancelled per-face mapping does not create UV data', no_selection_map)
run('pipette without UV data cancels without mutation', no_uv_pipette)
run('brush without atlas cancels without mutation', no_atlas_brush)
run('oversized tile pipette cancels without mutation', oversized_pipette)
run('brush target preparation retains untextured occluders', retained_occluder)
run('lazy UV layer creation preserves live brush references', lazy_target)
run('brush empty stroke and first valid hit', brush_paint_path)
run('first brush UV layer participates in undo and redo', first_layer_undo)

addon.unregister()
print('MODAL_FIX_RESULTS=' + json.dumps(RESULTS))
if not all(result['passed'] for result in RESULTS):
    raise SystemExit(1)
