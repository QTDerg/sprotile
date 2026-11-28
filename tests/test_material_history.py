"""Separate Material history names the material (5.15.1), so Remove Blend finds it after slots move or go."""
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon, bpy, bmesh = t.addon, t.bpy, t.bmesh


def separate_blend(faces=(0, 1)):
    obj, bm, atlas, mat = t.setup()
    scene = bpy.context.scene
    scene.sprotile_blend_material_mode = 'SEPARATE'
    t.select_faces(obj, list(faces))
    assert addon.apply_texture_blend(bpy.context)
    t.leave()
    return obj, atlas, mat


def face_materials(obj):
    return [obj.material_slots[p.material_index].material for p in obj.data.polygons]


def test_history_is_keyed_and_old_values_still_read():
    obj, atlas, mat = separate_blend()
    values = [0] * len(obj.data.polygons)
    obj.data.attributes[addon.BLEND_ORIGINAL_MATERIAL].data.foreach_get('value', values)
    assert values[0] > addon.HISTORY_SLOT_MASK and values[2] == 0
    assert addon.history_slot(obj, values[0]) == 0 and addon.history_material(values[0]) == mat
    assert mat.get(addon.HISTORY_KEY_PROPERTY) == values[0] >> addon.HISTORY_SLOT_BITS
    assert addon.history_slot(obj, 1) == 0 and addon.history_slot(obj, 99) == -1 and addon.history_slot(obj, -3) == -1


def test_remove_blend_after_slots_are_reordered():
    obj, atlas, mat = separate_blend()
    other = bpy.data.materials.new('Unrelated')
    obj.data.materials.append(other)
    bpy.context.view_layer.objects.active = obj
    obj.active_material_index = len(obj.material_slots) - 1
    for _ in range(len(obj.material_slots) - 1):
        assert bpy.ops.object.material_slot_move(direction='UP') == {'FINISHED'}
    assert obj.material_slots[0].material == other
    t.select_faces(obj, [0, 1])
    assert bpy.ops.mesh.sprotile_remove_blend() == {'FINISHED'}
    t.leave()
    materials = face_materials(obj)
    assert materials[0] == mat and materials[1] == mat, [m.name for m in materials]


def test_remove_blend_gives_a_removed_material_its_slot_back():
    obj, atlas, mat = separate_blend()
    t.select_faces(obj, [2, 3])
    blend = obj.material_slots[obj.data.polygons[0].material_index].material
    bm = bmesh.from_edit_mesh(obj.data)
    for face in bm.faces:
        face.material_index = list(obj.data.materials).index(blend) if face.index in (2, 3) else face.material_index
    bmesh.update_edit_mesh(obj.data)
    t.leave()
    obj.active_material_index = list(obj.data.materials).index(mat)
    bpy.context.view_layer.objects.active = obj
    assert bpy.ops.object.material_slot_remove() == {'FINISHED'}
    assert mat not in list(obj.data.materials)
    t.select_faces(obj, [0, 1])
    assert bpy.ops.mesh.sprotile_remove_blend() == {'FINISHED'}
    t.leave()
    materials = face_materials(obj)
    assert materials[0] == mat and materials[1] == mat


results = []
for test in (test_history_is_keyed_and_old_values_still_read, test_remove_blend_after_slots_are_reordered,
             test_remove_blend_gives_a_removed_material_its_slot_back):
    try:
        test()
    except Exception:
        traceback.print_exc()
        results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
    else:
        results.append(dict(name=test.__name__, passed=True))
    try:
        t.leave()
    except Exception:
        pass
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
Path(__file__).with_name('material_history_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
