"""Atomic grid-validation regressions against Blender's actual Edit Mode data."""
from pathlib import Path
import importlib.util
import json
import sys
import traceback

import bpy
import bmesh
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_tile_tests')
addon.register()
results = []


def run(name, function):
    try:
        function()
    except Exception:
        results.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        traceback.print_exc()
    else:
        results.append(dict(name=name, passed=True))


def fixture(sizes, uv_exists=False):
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    mesh = bpy.data.meshes.new('Tile_validation')
    mesh.from_pydata([(i * 3 + x, y, 0) for i in range(len(sizes))
                     for x, y in [(0, 0), (1, 0), (0, 1)]], [],
                    [(i * 3, i * 3 + 1, i * 3 + 2) for i in range(len(sizes))])
    for i, size in enumerate(sizes):
        material = bpy.data.materials.new('Atlas_slot')
        material.use_nodes = True
        node = material.node_tree.nodes.new('ShaderNodeTexImage')
        if size is not None:
            node.image = bpy.data.images.new('Atlas', width=size, height=size)
        mesh.materials.append(material)
        mesh.polygons[i].material_index = i
    if uv_exists:
        layer = mesh.uv_layers.new(name='Existing')
        for corner in layer.data:
            corner.uv = (.23, .47)
    obj = bpy.data.objects.new('Tile_validation', mesh)
    bpy.context.collection.objects.link(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    scene = bpy.context.scene
    scene.sprotile_tile_size = 64
    scene.sprotile_tile_mode = 'FULL'
    scene.sprotile_patch_projection = 'UNFOLD'
    return obj, bmesh.from_edit_mesh(mesh)


def snapshot(bm):
    uv = bm.loops.layers.uv.active
    return (len(bm.loops.layers.uv), None if uv is None else
            [[tuple(loop[uv].uv) for loop in face.loops] for face in bm.faces])


def cancelled(mode, sizes, uv_exists=False):
    obj, bm = fixture(sizes, uv_exists)
    before = snapshot(bm)
    result = bpy.ops.mesh.sprotile_map_selected(mapping_mode=mode)
    assert result == {'CANCELLED'}, result
    assert snapshot(bm) == before, 'A rejected batch changed UV data'


def test_both_modes_no_uv():
    for mode in ('PER_FACE', 'PATCH'):
        cancelled(mode, [32])


def test_both_modes_atomic():
    for mode in ('PER_FACE', 'PATCH'):
        cancelled(mode, [128, 32], True)


def test_missing_slot_atomic():
    for mode in ('PER_FACE', 'PATCH'):
        cancelled(mode, [128, None], True)


def test_direct_patch():
    obj, bm = fixture([128], True)
    before = snapshot(bm)
    try:
        addon.map_patch_to_tile(list(bm.faces), bm.loops.layers.uv.active,
                               Matrix.Identity(4), 0, 0, 256, 256, 128, 128,
                               projection='UNFOLD')
    except ValueError:
        pass
    else:
        raise AssertionError('Oversized direct patch did not fail')
    assert snapshot(bm) == before


def test_small_valid():
    obj, bm = fixture([32])
    bpy.context.scene.sprotile_tile_size = 32
    assert bpy.ops.mesh.sprotile_map_patch() == {'FINISHED'}
    uv = bm.loops.layers.uv.active
    assert uv is not None
    assert all(0 <= x <= 1 for face in bm.faces for loop in face.loops for x in loop[uv].uv)


def test_unfold_undo_redo():
    obj, bm = fixture([128])
    bpy.ops.ed.undo_push(message='Before Sprotile unfold')
    assert bpy.ops.mesh.sprotile_map_patch() == {'FINISHED'}
    expected = snapshot(bm)
    bpy.ops.ed.undo_push(message='After Sprotile unfold')
    assert bpy.ops.ed.undo() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(bpy.context.active_object.data)
    assert len(bm.loops.layers.uv) == 0
    assert bpy.ops.ed.redo() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(bpy.context.active_object.data)
    assert snapshot(bm) == expected
    assert not any(scene.name.startswith('__Sprotile_Unfold') for scene in bpy.data.scenes)


run('oversized grid leaves no UV layer in either mapping mode', test_both_modes_no_uv)
run('valid followed by oversized atlas cancels whole batch', test_both_modes_atomic)
run('missing material atlas cancels whole batch', test_missing_slot_atomic)
run('direct patch validates grid before unwrap or UV edits', test_direct_patch)
run('matching 32px tile maps into a 32px atlas', test_small_valid)
run('native unfold participates in edit-mode undo and redo', test_unfold_undo_redo)
report = dict(blender=bpy.app.version_string, passed=sum(r['passed'] for r in results),
              total=len(results), results=results)
(HERE / 'tile_validation_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report))
if report['passed'] != report['total']:
    raise SystemExit(1)
