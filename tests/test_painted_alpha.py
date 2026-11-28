"""Painted alpha (5.14, experimental): the Tint alpha bends a shared blend's edge; alpha 1 changes nothing."""
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_shared_blend import addon, bpy, setup, leave, capture, select_faces


def apply_blend(atlas, faces, b, alpha=False, strength=2.0):
    scene = bpy.context.scene
    obj = bpy.context.active_object
    capture(atlas, 0, b)
    scene.sprotile_blend_settings_source = 'NEW'
    scene.sprotile_blend_defaults.alpha_shaping = alpha
    scene.sprotile_blend_defaults.alpha_strength = strength
    select_faces(obj, faces)
    assert bpy.ops.mesh.sprotile_apply_blend() == {'FINISHED'}


def shared_material(obj):
    return next(slot.material for slot in obj.material_slots if slot.material.get(addon.SHARED_MATERIAL_TAG))


def factor_input_source(material):
    roles = addon.shared_nodes(material)
    socket = roles['gradient_linear'].inputs['Value']
    return socket.links[0].from_node.get('sprotile_shared_role')


def test_alpha_off_leaves_shader_alone():
    obj, bm, atlas, mat = setup()
    apply_blend(atlas, [0, 1], 1, alpha=False)
    leave()
    material = shared_material(obj)
    roles = addon.shared_nodes(material)
    assert 'alpha_result' not in roles
    assert addon.shared_alpha_strength(material) == 0.0
    assert factor_input_source(material) == 'factor_axes'


def test_alpha_stage_inserted_and_validated():
    obj, bm, atlas, mat = setup()
    apply_blend(atlas, [0, 1], 1, alpha=True, strength=1.5)
    leave()
    material = shared_material(obj)
    roles = addon.shared_nodes(material)
    for role in ('alpha_tint', 'alpha_inverse', 'alpha_scaled', 'alpha_result'):
        assert role in roles, role
    assert roles['alpha_tint'].layer_name == 'Tint'
    assert abs(addon.shared_alpha_strength(material) - 1.5) < 1e-6
    assert factor_input_source(material) == 'alpha_result'
    assert roles['alpha_result'].inputs[0].links[0].from_node.get('sprotile_shared_role') == 'factor_axes'
    addon.validate_shared_alpha(material)
    # The recipe reads the stage back, so Copy Blend and presets carry it.
    bpy.ops.object.mode_set(mode='EDIT')
    select_faces(obj, [0])
    recipe = addon.read_blend_recipe(bpy.context)
    assert recipe['settings']['alpha_shaping'] is True
    assert abs(recipe['settings']['alpha_strength'] - 1.5) < 1e-6
    leave()
    # A second Apply with a new strength updates the one stage instead of adding another.
    bpy.ops.object.mode_set(mode='EDIT')
    apply_blend(atlas, [2, 3], 1, alpha=True, strength=3.0)
    leave()
    roles = addon.shared_nodes(material)
    assert sum(1 for n in material.node_tree.nodes if n.get('sprotile_shared_role') == 'alpha_result') == 1
    assert abs(addon.shared_alpha_strength(material) - 3.0) < 1e-6


def test_alpha_before_tufts():
    obj, bm, atlas, mat = setup()
    bpy.context.scene.sprotile_blend_defaults.edge_style = 'GRASS'
    apply_blend(atlas, [0, 1], 1, alpha=True)
    bpy.context.scene.sprotile_blend_defaults.edge_style = 'PLAIN'
    leave()
    material = shared_material(obj)
    roles = addon.shared_nodes(material)
    assert 'edge_result' in roles and 'alpha_result' in roles
    # Tufts read the alpha-shaped factor, as Unreal's node does.
    assert roles['edge_result'].inputs[0].links[0].from_node.get('sprotile_shared_role') == 'alpha_result'
    addon.validate_shared_alpha(material)
    addon.validate_shared_grass(material)


def test_edited_stage_is_refused():
    obj, bm, atlas, mat = setup()
    apply_blend(atlas, [0, 1], 1, alpha=True)
    leave()
    material = shared_material(obj)
    roles = addon.shared_nodes(material)
    roles['alpha_result'].operation = 'MULTIPLY'
    try:
        addon.validate_shared_alpha(material)
    except ValueError as error:
        assert 'edited' in str(error)
    else:
        raise AssertionError('An edited alpha stage must be refused')


def test_paint_operator_adds_tint():
    obj, bm, atlas, mat = setup()
    leave()
    # Object Mode with no blends on the mesh: nothing would show, so it says so instead of switching mode.
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'CANCELLED'}
    assert obj.mode == 'OBJECT'
    bpy.ops.object.mode_set(mode='EDIT')
    apply_blend(atlas, [0, 1], 1, alpha=False)
    leave()
    tint = obj.data.color_attributes.get('Tint')
    if tint is not None:
        obj.data.color_attributes.remove(tint)
    assert obj.data.color_attributes.get('Tint') is None
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'FINISHED'}
    assert obj.mode == 'VERTEX_PAINT'
    tint = obj.data.color_attributes.get('Tint')
    assert tint is not None and obj.data.color_attributes.active_color == tint
    assert tint.data_type == 'BYTE_COLOR'
    values = [0.0] * (4 * len(obj.data.loops))
    tint.data.foreach_get('color', values)
    assert all(abs(v - 1.0) < 1e-6 for v in values), 'A new Tint is white with alpha 1, so nothing changes until painted'
    assert 'alpha_result' in addon.shared_nodes(shared_material(obj)), 'the existing blend can now be bent by painting'
    bpy.ops.object.mode_set(mode='OBJECT')


results = []
for test in (test_alpha_off_leaves_shader_alone, test_alpha_stage_inserted_and_validated, test_alpha_before_tufts,
             test_edited_stage_is_refused, test_paint_operator_adds_tint):
    try:
        test()
    except Exception:
        traceback.print_exc()
        results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
    else:
        results.append(dict(name=test.__name__, passed=True))
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
Path(__file__).with_name('painted_alpha_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
leave()
addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
