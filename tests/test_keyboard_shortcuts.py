"""Check the native keymap and the operators its entries call."""
import json
from pathlib import Path
import sys
import traceback

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import test_shared_blend as t

addon, bpy = t.addon, t.bpy


def bindings():
    return sorted((k.idname, k.type, bool(k.alt), bool(k.shift),
                   k.properties.steps if k.idname == 'mesh.sprotile_turn_placed_tile' else None)
                  for km, k in addon.addon_keymaps if km.name == 'Mesh' and k.active)


def test_lifecycle():
    expected = sorted([('mesh.sprotile_map_selected','FOUR',False,False,None),
                       ('mesh.sprotile_pipette','P',True,False,None),
                       ('mesh.sprotile_turn_placed_tile','R',True,False,1),
                       ('mesh.sprotile_turn_placed_tile','R',True,True,-1)])
    assert bindings() == expected
    km = bpy.context.window_manager.keyconfigs.addon.keymaps['Mesh']
    addon.unregister()
    assert not any(k.idname.startswith('mesh.sprotile_') for k in km.keymap_items)
    addon.register()
    assert bindings() == expected


def test_sample_and_turn():
    obj, bm, atlas, mat = t.setup()
    scene = bpy.context.scene
    scene.sprotile_active_col = 2
    scene.sprotile_rotation = '90'
    assert bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE') == {'FINISHED'}
    state = t.mesh_state(obj)
    scene.sprotile_active_col = 0
    scene.sprotile_rotation = '0'
    assert bpy.ops.mesh.sprotile_pipette() == {'FINISHED'}
    assert (scene.sprotile_active_col, scene.sprotile_rotation) == (2,'90')
    assert t.mesh_state(obj) == state
    scene.sprotile_active_col = 3
    for i in range(4):
        assert turn(1) == {'FINISHED'}
        if i == 0:
            after = t.mesh_state(obj)
            assert after['uv'][:2] != state['uv'][:2] and after['uv'][2:] == state['uv'][2:]
            assert after['geometry'] == state['geometry'] and after['tint'] == state['tint']
    assert t.mesh_state(obj) == state
    assert scene.sprotile_rotation == '90' and scene.sprotile_active_col == 3


def turn(steps):
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    with bpy.context.temp_override(area=area):
        return bpy.ops.mesh.sprotile_turn_placed_tile(steps=steps)


def test_rectangular_mirrored_patch():
    obj,bm,atlas,mat = t.setup()
    scene = bpy.context.scene
    scene.sprotile_tile_mode = 'HALF_WIDE'
    scene.sprotile_active_col = 2
    scene.sprotile_active_row = 1
    scene.sprotile_flip_u = True
    scene.sprotile_rotation = '0'
    scene.sprotile_patch_projection = 'SURFACE'
    assert bpy.ops.mesh.sprotile_map_patch() == {'FINISHED'}
    before = t.mesh_state(obj)
    assert turn(1) == {'FINISHED'}
    after = t.mesh_state(obj)['uv']
    for face in after[:2]:
        assert all(.5 < u < .75 and 0 < v < .5 for u,v in face)
    assert after[:2] != before['uv'][:2]
    assert turn(-1) == {'FINISHED'} and t.mesh_state(obj)==before


def test_reject_invalid_selection_atomically():
    obj,bm,atlas,mat = t.setup()
    assert bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE') == {'FINISHED'}
    bm.faces[1].loops[0][bm.loops.layers.uv.active].uv = (5.,5.)
    before = t.mesh_state(obj)
    assert turn(1) == {'CANCELLED'} and t.mesh_state(obj) == before


def test_each_face_keeps_its_tile():
    obj,bm,atlas,mat = t.setup()
    scene = bpy.context.scene
    for idx, col in enumerate([0,2]):
        t.select_faces(obj,[idx])
        scene.sprotile_active_col = col
        assert bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE') == {'FINISHED'}
    t.select_faces(obj,[0,1])
    assert turn(1) == {'FINISHED'}
    for idx, col in enumerate([0,2]):
        t.select_faces(obj,[idx])
        assert bpy.ops.mesh.sprotile_pipette() == {'FINISHED'}
        assert scene.sprotile_active_col == col and scene.sprotile_rotation == '90'


def test_wrong_uv_layer():
    obj,bm,atlas,mat = t.setup()
    assert bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE') == {'FINISHED'}
    original = t.uv_values(bm, 'Original UVs')
    bm.loops.layers.uv.new('Lightmap')
    obj.data.uv_layers.active = obj.data.uv_layers['Lightmap']
    lightmap = t.uv_values(bm,'Lightmap')
    assert turn(1) == {'CANCELLED'}
    assert t.uv_values(bm,'Original UVs') == original and t.uv_values(bm,'Lightmap') == lightmap


def test_sample_blend():
    obj, bm, atlas, mat = t.setup()
    assert addon.apply_texture_blend(bpy.context)
    state = t.mesh_state(obj)
    assert bpy.ops.mesh.sprotile_pipette() == {'FINISHED'}
    scene = bpy.context.scene
    assert scene.sprotile_blend_settings_source == 'NEW'
    assert scene.sprotile_blend_a.is_sampled and scene.sprotile_blend_b.is_sampled
    assert t.mesh_state(obj) == state
    plans, has_blends = addon.plan_placed_tile_turn(bpy.context, 1)
    assert has_blends and not plans
    t.select_faces(obj,[0,2])
    mixed = t.mesh_state(obj)
    assert turn(1) == {'CANCELLED'} and t.mesh_state(obj) == mixed


results = []
for check in (test_lifecycle, test_sample_and_turn, test_rectangular_mirrored_patch,
              test_reject_invalid_selection_atomically, test_each_face_keeps_its_tile,
              test_wrong_uv_layer, test_sample_blend):
    try:
        check()
        results.append(dict(name=check.__name__, passed=True))
    except Exception:
        results.append(dict(name=check.__name__, passed=False, traceback=traceback.format_exc()))
(here/'keyboard_shortcuts_results.json').write_text(json.dumps(results, indent=2))
assert all(r['passed'] for r in results), results
