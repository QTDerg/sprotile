"""Painted alpha (5.14, experimental): the Tint alpha bends a shared blend's edge; alpha 1 changes nothing."""
import json
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_shared_blend import addon, bpy, bmesh, setup, leave, capture, select_faces, material, graph_state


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



def test_tint_name_conflict_is_refused_before_apply():
    obj, _bm, _atlas, mat = setup()
    leave()
    mesh = obj.data
    mesh.color_attributes.remove(mesh.color_attributes['Tint'])
    reserved = mesh.attributes.new('Tint', 'FLOAT', 'FACE')
    reserved.data.foreach_set('value', [.25] * len(mesh.polygons))
    before_graph = graph_state(mat)
    names = {name for name in mesh.attributes.keys() if not name.startswith('.')}
    select_faces(obj, [0])
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'CANCELLED'}
    assert obj.mode == 'EDIT'
    assert graph_state(mat) == before_graph
    leave()
    assert {name for name in mesh.attributes.keys() if not name.startswith('.')} == names
    assert all(entry.value == .25 for entry in mesh.attributes['Tint'].data)


def test_clear_painting_preserves_hidden_and_unselected_rgb_alpha():
    obj, _bm, _atlas, _mat = setup()
    leave()
    mesh = obj.data
    mesh.color_attributes.remove(mesh.color_attributes['Tint'])
    tint = mesh.color_attributes.new('Tint', 'BYTE_COLOR', 'CORNER')
    for i, entry in enumerate(tint.data):
        entry.color_srgb = ((31 + i) / 255, 105 / 255, 224 / 255, .2)
    before = [tuple(entry.color_srgb) for entry in tint.data]
    for face in mesh.polygons:
        face.select = False
    mesh.polygons[1].hide = True
    bpy.ops.object.mode_set(mode='VERTEX_PAINT')
    mesh.use_paint_mask = True
    assert bpy.ops.mesh.sprotile_clear_alpha() == {'FINISHED'}
    assert [tuple(entry.color_srgb) for entry in tint.data] == before
    mesh.use_paint_mask = False
    mesh.use_paint_mask_vertex = True
    for vertex in mesh.vertices:
        vertex.select = False
    target = mesh.polygons[0].vertices[0]
    mesh.vertices[target].select = True
    assert bpy.ops.mesh.sprotile_clear_alpha() == {'FINISHED'}
    painted = {index for face in mesh.polygons if not face.hide for index in face.loop_indices
               if mesh.loops[index].vertex_index == target}
    for i, entry in enumerate(tint.data):
        expected = (*before[i][:3], 1.0) if i in painted else before[i]
        assert tuple(entry.color_srgb) == expected, (i, expected)
    mesh.use_paint_mask_vertex = False
    assert bpy.ops.mesh.sprotile_clear_alpha() == {'FINISHED'}
    hidden = set(mesh.polygons[1].loop_indices)
    for i, entry in enumerate(tint.data):
        expected = before[i] if i in hidden else (*before[i][:3], 1.0)
        assert tuple(entry.color_srgb) == expected, (i, expected)


def test_clear_point_tint_preserves_vertices_exclusive_to_hidden_faces():
    obj, _bm, _atlas, _mat = setup()
    leave()
    mesh = obj.data
    mesh.color_attributes.remove(mesh.color_attributes['Tint'])
    tint = mesh.color_attributes.new('Tint', 'FLOAT_COLOR', 'POINT')
    for entry in tint.data:
        entry.color = (.25, .5, .75, .25)
    mesh.polygons[1].hide = True
    hidden = set(mesh.polygons[1].vertices)
    hidden.difference_update(index for face in mesh.polygons if not face.hide for index in face.vertices)
    assert hidden, 'the fixture has a vertex used only by the hidden face'
    assert bpy.ops.mesh.sprotile_clear_alpha() == {'FINISHED'}
    for index, entry in enumerate(tint.data):
        assert tuple(entry.color) == (.25, .5, .75, .25 if index in hidden else 1.)


def test_clear_edit_mode_with_no_faces_preserves_paint():
    obj, _bm, _atlas, _mat = setup()
    bm = select_faces(obj, [])
    layer = bm.loops.layers.float_color['Tint']
    before = [tuple(loop[layer]) for face in bm.faces for loop in face.loops]
    assert any(value[3] < 1 for value in before)
    assert bpy.ops.mesh.sprotile_clear_alpha() == {'CANCELLED'}
    assert [tuple(loop[layer]) for face in bm.faces for loop in face.loops] == before


def test_paint_b_refuses_overlays_before_changing_the_mesh():
    obj, _bm, atlas, mat = setup()
    scene = bpy.context.scene
    scene.sprotile_blend_task = 'OVERLAY'
    apply_blend(atlas, [0, 1], 1)
    scene.sprotile_blend_task = 'PAINTED'
    before = graph_state(mat)
    for selection in ([0], [0, 2]):
        bm = select_faces(obj, selection)
        assert bpy.ops.mesh.sprotile_paint_alpha() == {'CANCELLED'}
        assert obj.mode == 'EDIT' and graph_state(mat) == before
        assert bm.faces[2][bm.faces.layers.int[addon.SHARED_PATCH_ID]] == 0
    leave()
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'CANCELLED'}
    assert obj.mode == 'OBJECT' and graph_state(mat) == before
    # With an ordinary blend alongside the overlay, object-mode painting still works.
    scene.sprotile_blend_task = 'FADE'
    apply_blend(atlas, [2, 3], 1)
    leave()
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'FINISHED'}
    assert obj.mode == 'VERTEX_PAINT'
    leave()


def test_separate_blend_is_not_replaced_by_paint_b():
    obj, _bm, atlas, _mat = setup()
    scene = bpy.context.scene
    scene.sprotile_blend_material_mode = 'SEPARATE'
    apply_blend(atlas, [0], 1)
    bm = select_faces(obj, [0, 1])
    separate_slot = bm.faces[0].material_index
    assert obj.material_slots[separate_slot].material.get('sprotile_blend_material')
    scene.sprotile_blend_material_mode = 'SHARED'
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'CANCELLED'}
    assert obj.mode == 'EDIT' and bm.faces[0].material_index == separate_slot
    assert len(obj.data.sprotile_blend_patches) == 0


def test_paint_b_preflight_covers_every_shared_material():
    obj, _bm, atlas, first = setup()
    leave()
    later = material(atlas)
    obj.data.materials.append(later)
    obj.data.polygons[2].material_index = 1
    apply_blend(atlas, [0, 2], 1, alpha=True, strength=1.5)
    leave()
    bpy.context.scene.sprotile_blend_defaults.alpha_strength = 3.5
    roles = addon.shared_nodes(later)
    later.node_tree.nodes.remove(roles['gradient_linear'])
    before = graph_state(first)
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'CANCELLED'}
    assert obj.mode == 'OBJECT'
    assert graph_state(first) == before
    assert addon.shared_alpha_strength(first) == 1.5


def test_failed_apply_restores_existing_painted_alpha_strength():
    obj, _bm, atlas, mat = setup()
    apply_blend(atlas, [0, 1], 1, alpha=True, strength=1.5)
    scene = bpy.context.scene
    select_faces(obj, [2])
    scene.sprotile_blend_settings_source = 'NEW'
    scene.sprotile_blend_defaults.alpha_strength = 3.5
    real_update = bmesh.update_edit_mesh
    fail_next = True

    def fail_once(*args, **kwargs):
        nonlocal fail_next
        if fail_next:
            fail_next = False
            raise RuntimeError('Injected Apply write failure')
        return real_update(*args, **kwargs)

    with patch.object(bmesh, 'update_edit_mesh', side_effect=fail_once):
        try:
            addon.apply_texture_blend(bpy.context)
        except RuntimeError as error:
            assert str(error) == 'Injected Apply write failure'
        else:
            raise AssertionError('Expected a failed Apply')
    assert addon.shared_alpha_strength(mat) == 1.5
    addon.validate_shared_alpha(mat)


def test_failed_vertex_paint_activation_restores_tint_and_paint_area():
    for existing_tint, leave_edit_on_failure in ((False, False), (False, True), (True, True)):
        obj, _bm, _atlas, mat = setup()
        leave()
        mesh = obj.data
        tint = mesh.color_attributes.get('Tint')
        if not existing_tint:
            mesh.color_attributes.remove(tint)
        custom = mesh.color_attributes.new('Artist Colour', 'FLOAT_COLOR', 'CORNER')
        custom.data.foreach_set('color', [.25, .5, .75, 1.] * len(mesh.loops))
        mesh.color_attributes.active_color = custom
        attributes = {name for name in mesh.attributes.keys() if not name.startswith('.')}
        graph = graph_state(mat)
        bm = select_faces(obj, [0])
        bm.faces.active = bm.faces[0]
        selection = tuple(face.select for face in bm.faces)
        before_uv = [tuple(loop[bm.loops.layers.uv.active].uv) for face in bm.faces for loop in face.loops]

        def fail_activation(_object):
            if leave_edit_on_failure:
                assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
            raise RuntimeError('Injected Vertex Paint activation failure')

        with patch.object(addon, 'activate_vertex_paint', side_effect=fail_activation):
            assert bpy.ops.mesh.sprotile_paint_alpha() == {'CANCELLED'}
        assert obj.mode == 'EDIT'
        assert mesh.color_attributes.active_color.name == 'Artist Colour'
        bm = bmesh.from_edit_mesh(mesh)
        assert tuple(face.select for face in bm.faces) == selection
        assert bm.faces.active.index == 0
        assert [tuple(loop[bm.loops.layers.uv.active].uv) for face in bm.faces for loop in face.loops] == before_uv
        assert not mesh.sprotile_blend_patches
        assert graph_state(mat) == graph
        leave()
        assert {name for name in mesh.attributes.keys() if not name.startswith('.')} == attributes


def test_show_and_hide_keep_artist_brush_strength():
    brush = bpy.data.brushes.new('Paint B strength fixture', mode='VERTEX_PAINT')
    context = SimpleNamespace(tool_settings=SimpleNamespace(vertex_paint=SimpleNamespace(brush=brush)))
    try:
        for strength in (.01, .65, 1.):
            brush.strength = strength
            before = brush.strength
            assert addon.set_alpha_brush(context, True)
            assert brush.blend == 'ERASE_ALPHA' and brush.strength == before
            assert addon.set_alpha_brush(context, False)
            assert brush.blend == 'ADD_ALPHA' and brush.strength == before
    finally:
        bpy.data.brushes.remove(brush)


def test_vertex_paint_controls_describe_clear_scope():
    class Layout:
        def __init__(self):
            self.props = []
            self.operators = {}

        def box(self):
            return self

        def row(self, **options):
            return self

        def label(self, **options):
            pass

        def prop(self, _data, name, **options):
            self.props.append(name)

        def operator(self, name, *, text, **options):
            action = SimpleNamespace(text=text)
            self.operators[name] = action
            return action

    obj, _bm, _atlas, _mat = setup()
    leave()
    bpy.ops.object.mode_set(mode='VERTEX_PAINT')
    mesh = obj.data
    for face_mask, vert_mask, label in (
            (False, False, 'Clear Visible Painting'),
            (True, False, 'Clear Selected Faces'),
            (False, True, 'Clear Selected Vertices')):
        mesh.use_paint_mask, mesh.use_paint_mask_vertex = face_mask, vert_mask
        layout = Layout()
        assert addon.draw_paint_mode_controls(layout, bpy.context)
        assert layout.props == ['use_paint_mask', 'use_paint_mask_vertex']
        assert layout.operators['mesh.sprotile_clear_alpha'].text == label
        assert layout.operators['object.mode_set'].mode == 'EDIT'

results = []
for test in (test_alpha_off_leaves_shader_alone, test_alpha_stage_inserted_and_validated, test_alpha_before_tufts,
             test_edited_stage_is_refused, test_paint_operator_adds_tint,
             test_tint_name_conflict_is_refused_before_apply, test_clear_painting_preserves_hidden_and_unselected_rgb_alpha,
             test_clear_point_tint_preserves_vertices_exclusive_to_hidden_faces,
             test_clear_edit_mode_with_no_faces_preserves_paint, test_paint_b_refuses_overlays_before_changing_the_mesh,
             test_separate_blend_is_not_replaced_by_paint_b, test_paint_b_preflight_covers_every_shared_material,
             test_failed_apply_restores_existing_painted_alpha_strength,
             test_failed_vertex_paint_activation_restores_tint_and_paint_area,
             test_show_and_hide_keep_artist_brush_strength, test_vertex_paint_controls_describe_clear_scope):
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
