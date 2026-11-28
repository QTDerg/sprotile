"""Regression checks for blend-mode transitions and UV capacity, in real Blender."""
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_shared_blend import addon, bpy, bmesh, setup, leave, mesh_state, multiple_objects


def test_separate_uv_capacity():
    obj, bm, atlas, mat = setup()
    for i in range(7):
        bm.loops.layers.uv.new('Authored ' + str(i))
    bpy.context.scene.sprotile_blend_material_mode = 'SEPARATE'
    before = mesh_state(obj)
    count = len(bpy.data.materials)
    try:
        addon.apply_texture_blend(bpy.context)
    except ValueError as error:
        assert 'eight-map limit' in str(error), str(error)
    else:
        raise AssertionError('Eight authored maps plus the B map must be rejected')
    assert mesh_state(obj) == before
    assert len(bm.loops.layers.uv) == 8
    assert len(bpy.data.materials) == count


def test_capacity_batch_is_atomic():
    first, second, atlas, mat = multiple_objects()
    bm = bmesh.from_edit_mesh(second.data)
    for i in range(7):
        bm.loops.layers.uv.new('Authored ' + str(i))
    bpy.context.scene.sprotile_blend_material_mode = 'SEPARATE'
    before = [mesh_state(obj) for obj in (first, second)]
    count = len(bpy.data.materials)
    try:
        addon.apply_texture_blend(bpy.context)
    except ValueError as error:
        assert 'eight-map limit' in str(error)
    else:
        raise AssertionError('An invalid second mesh must cancel the whole batch')
    assert [mesh_state(obj) for obj in (first, second)] == before
    assert [len(bmesh.from_edit_mesh(obj.data).loops.layers.uv) for obj in (first, second)] == [1, 8]
    assert len(bpy.data.materials) == count


def test_separate_uv_capacity_boundary():
    obj, bm, atlas, mat = setup()
    for i in range(6):
        bm.loops.layers.uv.new('Authored ' + str(i))
    bpy.context.scene.sprotile_blend_material_mode = 'SEPARATE'
    assert addon.apply_texture_blend(bpy.context)
    assert len(bm.loops.layers.uv) == 8
    assert addon.apply_texture_blend(bpy.context)
    assert len(bm.loops.layers.uv) == 8


def test_shared_to_separate_controls():
    obj, bm, atlas, mat = setup()
    assert addon.apply_texture_blend(bpy.context)
    controls = addon.active_shared_patch(bpy.context)
    controls.position = .23
    controls.width = .19
    controls.direction = 'TOP_BOTTOM'
    controls.smooth = False
    expected = tuple(getattr(controls, key) for key in addon.BLEND_CONTROL_FIELDS)
    bpy.context.scene.sprotile_blend_material_mode = 'SEPARATE'
    assert addon.apply_texture_blend(bpy.context)
    actual = addon.active_blend_material(bpy.context).sprotile_blend_controls
    assert tuple(getattr(actual, key) for key in addon.BLEND_CONTROL_FIELDS) == expected


def test_separate_to_shared_controls():
    obj, bm, atlas, mat = setup()
    bpy.context.scene.sprotile_blend_material_mode = 'SEPARATE'
    assert addon.apply_texture_blend(bpy.context)
    controls = addon.active_blend_material(bpy.context).sprotile_blend_controls
    controls.position = .23
    controls.width = .19
    controls.direction = 'TOP_BOTTOM'
    controls.smooth = False
    expected = tuple(getattr(controls, key) for key in addon.BLEND_CONTROL_FIELDS)
    bpy.context.scene.sprotile_blend_material_mode = 'SHARED'
    assert addon.apply_texture_blend(bpy.context)
    actual = addon.active_shared_patch(bpy.context)
    assert tuple(getattr(actual, key) for key in addon.BLEND_CONTROL_FIELDS) == expected


results = []
for test in (test_separate_uv_capacity, test_capacity_batch_is_atomic, test_separate_uv_capacity_boundary,
             test_shared_to_separate_controls, test_separate_to_shared_controls):
    try:
        test()
    except Exception:
        traceback.print_exc()
        results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
    else:
        results.append(dict(name=test.__name__, passed=True))
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
Path(__file__).with_name('blend_transitions_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
leave()
addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
