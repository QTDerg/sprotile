"""Adversarial real-Blender tests for scene occlusion and transactional strokes.

Only the screen projection is substituted: BMesh, BVH, evaluated modifiers,
instances, viewport visibility, UV writes and Undo all use Blender itself.
"""
from pathlib import Path
from types import SimpleNamespace, MethodType
from unittest.mock import patch
import importlib.util
import json
import sys
import traceback

import bpy
import bmesh
from mathutils import Vector
import bpy_extras.view3d_utils as view_utils

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_adversarial_brush')
addon.register()
RESULTS = []
AREA = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
REGION = addon.get_window_region(AREA)


def run(name, function):
    try:
        detail = function()
    except Exception:
        RESULTS.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        traceback.print_exc()
    else:
        RESULTS.append(dict(name=name, passed=True, detail=detail))
        print('PASS:', name)


def clear_scene():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    if AREA.spaces.active.local_view is not None:
        with bpy.context.temp_override(area=AREA, region=REGION):
            bpy.ops.view3d.localview(frame_selected=False)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)


def plane(name, z=0, collection=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-1,-1,z),(1,-1,z),(1,1,z),(-1,1,z)], [], [(0,1,2,3)])
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.collection).objects.link(obj)
    return obj


def target(objects=None, with_uv=False):
    objects = objects or [plane('Editable')]
    mat = bpy.data.materials.new('Atlas')
    mat.use_nodes = True
    image = bpy.data.images.new('Atlas', 128, 128)
    tex = mat.node_tree.nodes.new('ShaderNodeTexImage')
    tex.image = image
    for obj in objects:
        obj.data.materials.append(mat)
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.object.mode_set(mode='EDIT')
    targets = [addon.PaintTarget(obj) for obj in objects]
    if with_uv:
        for item in targets:
            layer = item.uv_layer
            item._created_uv_layer = False  # fixture represents an authored layer
            for face in item.bm.faces:
                for index, loop in enumerate(face.loops):
                    loop[layer].uv = (-0.75 + index / 10, 2.1 + index / 20)
    return targets


def make_stroke(targets, occluders=()):
    stroke = SimpleNamespace(area=AREA, targets=targets, occluders=list(occluders),
                             mouse_pos=(REGION.width / 2, REGION.height / 2),
                             painted=False, draw_handle=None, stop_requested=False)
    cls = addon.MESH_OT_sprotile_brush_paint
    for name in ('state_is_valid', 'restore_stroke', 'cleanup'):
        setattr(stroke, name, MethodType(getattr(cls, name), stroke))
    stroke.blocked_by_preview = lambda *args: False
    return stroke


def paint(stroke):
    scene = bpy.context.scene
    scene.sprotile_use_uv_inset = False
    scene.sprotile_tile_size = 64
    scene.sprotile_active_col = 0
    scene.sprotile_active_row = 0
    scene.sprotile_rotation = '0'
    scene.sprotile_flip_u = False
    scene.sprotile_flip_v = False
    with bpy.context.temp_override(area=AREA, region=REGION):
        with patch.multiple(view_utils,
                            region_2d_to_origin_3d=lambda *args: Vector((0, 0, 20)),
                            region_2d_to_vector_3d=lambda *args: Vector((0, 0, -1)),
                            location_3d_to_region_2d=lambda *args: Vector(stroke.mouse_pos)):
            addon.MESH_OT_sprotile_brush_paint.paint_at_mouse(stroke, bpy.context)


def occluders(targets):
    with bpy.context.temp_override(area=AREA, region=REGION):
        return addon._brush_scene_occluders(bpy.context, AREA, targets)


def hidden_stack():
    clear_scene()
    obj = plane('HiddenStack')
    targets = target([obj])
    bm = targets[0].bm
    for z in range(1, 17):
        verts = [bm.verts.new((x,y,z)) for x,y in [(-1,-1),(1,-1),(1,1),(-1,1)]]
        bm.faces.new(verts).hide_set(True)
    item = addon.PaintTarget(obj)
    hit = item.raycast(Vector((0,0,20)), Vector((0,0,-1)))
    assert hit is not None and abs(hit[1]-20) < 1e-6
    assert len(item.bm.loops.layers.uv) == 0
    return '16 hidden layers do not block the visible face; no UV map created.'


def close_hidden_layer():
    clear_scene()
    obj = plane('CloseHidden')
    item = target([obj])[0]
    bm = item.bm
    verts = [bm.verts.new((x,y,0.000001)) for x,y in [(-1,-1),(1,-1),(1,1),(-1,1)]]
    bm.faces.new(verts).hide_set(True)
    item = addon.PaintTarget(obj)
    hit = item.raycast(Vector((0,0,1)), Vector((0,0,-1)))
    assert hit is not None and abs(hit[1]-1) < 1e-7
    return 'Visible face one micrometre behind hidden geometry remains paintable.'


def object_mode_occludes():
    clear_scene()
    blocker = plane('ObjectModeBlocker', 1)
    targets = target()
    stroke = make_stroke(targets, occluders(targets))
    assert len(stroke.occluders) == 1
    paint(stroke)
    assert not stroke.painted
    assert len(targets[0].bm.loops.layers.uv) == 0
    assert len(blocker.data.uv_layers) == 0
    return 'Unselected Object Mode surface blocks paint without receiving UV data.'


def hidden_object_does_not_occlude():
    clear_scene()
    blocker = plane('HiddenBlocker', 1)
    blocker.hide_set(True)
    targets = target()
    stroke = make_stroke(targets, occluders(targets))
    assert not stroke.occluders
    paint(stroke)
    assert stroke.painted
    return 'Hidden Object Mode surface does not block the editable mesh.'


def local_view():
    clear_scene()
    plane('OutsideLocalView', 1)
    targets = target()
    with bpy.context.temp_override(area=AREA, region=REGION):
        assert bpy.ops.view3d.localview(frame_selected=False) == {'FINISHED'}
    assert AREA.spaces.active.local_view is not None
    stroke = make_stroke(targets, occluders(targets))
    assert not stroke.occluders
    paint(stroke)
    assert stroke.painted
    return 'Surface excluded by Local View does not occlude a stroke.'


def evaluated_modifier():
    clear_scene()
    blocker = plane('SolidifiedBlocker', -1)
    mod = blocker.modifiers.new('FrontSurface', 'SOLIDIFY')
    mod.thickness = 4
    mod.offset = 1
    targets = target()
    stroke = make_stroke(targets, occluders(targets))
    assert len(stroke.occluders) == 1
    hit_distance = stroke.occluders[0].distance(Vector((0,0,20)), Vector((0,0,-1)))
    assert hit_distance < 20, hit_distance
    paint(stroke)
    assert not stroke.painted and len(targets[0].bm.loops.layers.uv) == 0
    assert len(blocker.data.polygons) == 1
    return 'Solidify result blocks paint; original blocker polygon data stays untouched.'


def collection_instance():
    clear_scene()
    collection = bpy.data.collections.new('OccluderInstanceCollection')
    source = plane('InstanceSource', 0, collection)
    instance = bpy.data.objects.new('CollectionInstance', None)
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = collection
    instance.location.z = 1
    bpy.context.collection.objects.link(instance)
    targets = target()
    stroke = make_stroke(targets, occluders(targets))
    assert len(stroke.occluders) == 1, len(stroke.occluders)
    paint(stroke)
    assert not stroke.painted and len(source.data.uv_layers) == 0
    return 'Visible collection instance occludes even when source is outside the scene.'


def wire_display():
    clear_scene()
    blocker = plane('WireBlocker', 1)
    blocker.display_type = 'WIRE'
    targets = target()
    stroke = make_stroke(targets, occluders(targets))
    assert not stroke.occluders
    paint(stroke)
    assert stroke.painted
    return 'Wire display object exposes the face behind it to the brush.'


def singular_target():
    clear_scene()
    obj = plane('ZeroScale')
    obj.scale.z = 0
    targets = target([obj])
    stroke = make_stroke(targets)
    paint(stroke)
    assert stroke.painted, 'Valid flat XY face was rejected because Z scale is zero'
    assert targets[0].matrix_inv is None
    bpy.ops.object.mode_set(mode='OBJECT')
    obj.scale.x = 0
    bpy.ops.object.mode_set(mode='EDIT')
    collapsed = addon.PaintTarget(obj)
    assert collapsed.raycast(Vector((0,0,20)), Vector((0,0,-1))) is None
    return 'Zero Z scale preserves valid XY painting; truly collapsed zero-area faces have no hit.'


def no_op():
    clear_scene()
    targets = target()
    stroke = make_stroke(targets)
    paint(stroke)
    assert stroke.painted
    fresh = addon.PaintTarget(targets[0].obj)
    repeated = make_stroke([fresh])
    paint(repeated)
    assert not repeated.painted and not fresh._original_uvs
    return 'Painting the same tile again performs no UV writes or journal allocations.'


def escape_removes_first_layer():
    clear_scene()
    targets = target()
    stroke = make_stroke(targets)
    paint(stroke)
    assert stroke.painted and len(targets[0].bm.loops.layers.uv) == 1
    event = SimpleNamespace(type='ESC', value='PRESS')
    with bpy.context.temp_override(area=AREA, region=REGION):
        result = addon.MESH_OT_sprotile_brush_paint._modal(stroke, bpy.context, event)
    assert result == {'CANCELLED'} and not stroke.painted
    assert len(targets[0].bm.loops.layers.uv) == 0
    return 'Escape cancels the whole stroke and removes its newly allocated UV map.'


def right_click_restores_authored_uvs():
    clear_scene()
    targets = target(with_uv=True)
    item = targets[0]
    before = [tuple(loop[item.uv_layer].uv) for face in item.bm.faces for loop in face.loops]
    stroke = make_stroke(targets)
    paint(stroke)
    event = SimpleNamespace(type='RIGHTMOUSE', value='PRESS')
    with bpy.context.temp_override(area=AREA, region=REGION):
        result = addon.MESH_OT_sprotile_brush_paint._modal(stroke, bpy.context, event)
    after = [tuple(loop[item.uv_layer].uv) for face in item.bm.faces for loop in face.loops]
    assert result == {'CANCELLED'} and before == after and len(item.bm.loops.layers.uv) == 1
    return 'Right-click restores exact authored UV values and keeps the original layer.'


def topology_and_mode_invalidation():
    clear_scene()
    item = target()[0]
    assert item.is_valid
    item.bm.verts.new((100,100,100))
    assert not item.is_valid
    fresh = addon.PaintTarget(item.obj)
    assert fresh.is_valid
    bpy.ops.object.mode_set(mode='OBJECT')
    assert not fresh.is_valid
    return 'Topology change and exiting Edit Mode invalidate cached targets safely.'


def hidden_viewport_and_collection():
    clear_scene()
    blocker = plane('ViewportDisabled', 1)
    blocker.hide_viewport = True
    hidden_collection = bpy.data.collections.new('ExcludedOccluders')
    bpy.context.scene.collection.children.link(hidden_collection)
    plane('CollectionDisabled', 2, hidden_collection)
    layer = bpy.context.view_layer.layer_collection.children[hidden_collection.name]
    layer.exclude = True
    targets = target()
    stroke = make_stroke(targets, occluders(targets))
    assert not stroke.occluders
    paint(stroke)
    assert stroke.painted
    return 'Viewport-disabled object and excluded collection do not occlude.'


def object_occludes_flood_only():
    clear_scene()
    blocker = plane('PartialBlocker', 1)
    blocker.location.x = 1
    blocker.scale.x = 1.01
    blocker.scale.y = 1.01
    editable = plane('TwoPanels')
    editable.data.clear_geometry()
    editable.data.from_pydata([(-2,-1,0),(0,-1,0),(2,-1,0),(-2,1,0),(0,1,0),(2,1,0)],
                              [], [(0,1,4,3),(1,2,5,4)])
    targets = target([editable], with_uv=True)
    item = targets[0]
    before = {face: tuple(tuple(loop[item.uv_layer].uv) for loop in face.loops)
              for face in item.bm.faces}
    stroke = make_stroke(targets, occluders(targets))
    # Cursor strikes the left panel; candidate ray samples cover both panels.
    with bpy.context.temp_override(area=AREA, region=REGION):
        with patch.multiple(view_utils,
                            region_2d_to_origin_3d=lambda _r, _rv, p: Vector(((p[0]-REGION.width/2)/100-1, 0, 20)),
                            region_2d_to_vector_3d=lambda *args: Vector((0,0,-1)),
                            location_3d_to_region_2d=lambda _r, _rv, p: Vector((REGION.width/2+(p.x+1)*100, REGION.height/2))):
            bpy.context.scene.sprotile_use_uv_inset = False
            bpy.context.scene.sprotile_tile_size = 64
            bpy.context.scene.sprotile_brush_radius = 500
            addon.MESH_OT_sprotile_brush_paint.paint_at_mouse(stroke, bpy.context)
    assert stroke.painted
    for face in item.bm.faces:
        after = tuple(tuple(loop[item.uv_layer].uv) for loop in face.loops)
        if face.calc_center_median().x < 0:
            assert after != before[face]
        else:
            assert after == before[face], 'Flood painted the occluded right panel'
    return 'Object Mode occlusion applies to brush flood samples, not just cursor ray.'


def release_and_undo():
    clear_scene()
    targets = target()
    obj_name = targets[0].obj.name
    bpy.ops.ed.undo_push(message='Before adversarial brush')
    stroke = make_stroke(targets)
    paint(stroke)
    event = SimpleNamespace(type='LEFTMOUSE', value='RELEASE')
    with bpy.context.temp_override(area=AREA, region=REGION):
        result = addon.MESH_OT_sprotile_brush_paint._modal(stroke, bpy.context, event)
    assert result == {'FINISHED'}
    bpy.ops.ed.undo_push(message='Committed adversarial brush')
    assert bpy.ops.ed.undo() == {'FINISHED'}
    item = addon.PaintTarget(bpy.data.objects[obj_name])
    assert len(item.bm.loops.layers.uv) == 0
    assert bpy.ops.ed.redo() == {'FINISHED'}
    item = addon.PaintTarget(bpy.data.objects[obj_name])
    assert len(item.bm.loops.layers.uv) == 1
    no_op_stroke = make_stroke([item])
    paint(no_op_stroke)
    with bpy.context.temp_override(area=AREA, region=REGION):
        no_op_result = addon.MESH_OT_sprotile_brush_paint._modal(no_op_stroke, bpy.context, event)
    assert no_op_result == {'CANCELLED'}
    return 'Release commits Undo/Redo state; an unchanged repeat releases as CANCELLED.'


def shared_data_occluder():
    clear_scene()
    editable = plane('SharedEditable')
    linked = editable.copy()
    linked.name = 'LinkedOccluder'
    linked.location.z = 1
    bpy.context.collection.objects.link(linked)
    targets = target([editable])
    assert linked.mode == 'OBJECT' and linked.data is editable.data
    stroke = make_stroke(targets, occluders(targets))
    assert len(stroke.occluders) == 1
    paint(stroke)
    assert not stroke.painted and len(targets[0].bm.loops.layers.uv) == 0
    return 'Linked duplicate blocks original without creating shared UV data.'


def flattened_scene_occluder():
    clear_scene()
    blocker = plane('FlatOccluder')
    blocker.location.z = 1
    blocker.scale.z = 0
    targets = target()
    stroke = make_stroke(targets, occluders(targets))
    assert len(stroke.occluders) == 1
    paint(stroke)
    assert not stroke.painted and len(targets[0].bm.loops.layers.uv) == 0
    return 'Valid scene surface with zero Z scale still blocks the brush.'


def invoke_fixture(fail_after_paint=False):
    """Real draw handler/targets/paint; substitute only modal registration."""
    stroke = make_stroke([])
    stroke.reports = []
    stroke.report = lambda *args: stroke.reports.append(args)
    stroke.draw_callback = lambda: None
    stroke.modal_registrations = []

    def first_paint(_context):
        paint(stroke)
        if fail_after_paint:
            raise RuntimeError('Injected initial-paint failure after UV creation')

    stroke.paint_at_mouse = first_paint
    context = SimpleNamespace(
        area=AREA, mode=bpy.context.mode, active_object=bpy.context.active_object,
        objects_in_mode=tuple(bpy.context.objects_in_mode), view_layer=bpy.context.view_layer,
        evaluated_depsgraph_get=bpy.context.evaluated_depsgraph_get,
        window_manager=SimpleNamespace(modal_handler_add=stroke.modal_registrations.append))
    event = SimpleNamespace(mouse_x=REGION.x+REGION.width/2, mouse_y=REGION.y+REGION.height/2)
    return stroke, context, event


def linked_selected_first_uv_escape():
    clear_scene()
    editable = plane('LinkedSelectedEditable')
    linked = editable.copy()
    linked.name = 'LinkedSelectedDuplicate'
    linked.location.x = 4
    bpy.context.collection.objects.link(linked)
    # Both are genuinely selected when entering Edit Mode. Blender5.1 exposes
    # one representative in objects_in_mode; other versions may expose both.
    target([editable, linked])
    assert editable.select_get() and linked.select_get()
    stroke, context, event = invoke_fixture()
    actual_mode_names = [obj.name for obj in context.objects_in_mode]
    result = addon.MESH_OT_sprotile_brush_paint.invoke(stroke, context, event)
    assert result == {'RUNNING_MODAL'} and stroke.painted
    targets = list(stroke.targets)
    assert all(item.is_valid for item in targets)
    with bpy.context.temp_override(area=AREA, region=REGION):
        result = addon.MESH_OT_sprotile_brush_paint._modal(
            stroke, bpy.context, SimpleNamespace(type='ESC', value='PRESS'))
    assert result == {'CANCELLED'}
    assert len(bmesh.from_edit_mesh(editable.data).loops.layers.uv) == 0
    return 'Both linked objects selected; first-hit Escape restores no-UV state. Edit objects: ' + ', '.join(actual_mode_names)


def shared_target_journal_escape():
    clear_scene()
    editable = plane('SharedJournalEditable')
    linked = editable.copy()
    linked.name = 'SharedJournalDuplicate'
    linked.location.z = 1
    bpy.context.collection.objects.link(linked)
    target([editable, linked])
    stroke, context, event = invoke_fixture()
    # Exercise runtimes that expose both linked instances as editable targets,
    # retaining their real transforms, BMeshes and independent world BVHs.
    with patch.object(addon, 'edit_mesh_objects', return_value=[editable, linked]):
        result = addon.MESH_OT_sprotile_brush_paint.invoke(stroke, context, event)
    assert result == {'RUNNING_MODAL'} and stroke.painted
    targets = list(stroke.targets)
    assert len(targets) == 2 and targets[0]._uv_state is targets[1]._uv_state
    assert all(item.is_valid for item in targets)
    distances = [item.raycast(Vector((0,0,20)), Vector((0,0,-1)))[1] for item in targets]
    assert abs(distances[0]-distances[1]) > 0.9
    with bpy.context.temp_override(area=AREA, region=REGION):
        result = addon.MESH_OT_sprotile_brush_paint._modal(
            stroke, bpy.context, SimpleNamespace(type='ESC', value='PRESS'))
    assert result == {'CANCELLED'}
    assert all(item.is_valid for item in targets)
    assert len(targets[0].bm.loops.layers.uv) == 0
    return 'Two targets share first-UV ownership/journal, keep separate world rays, and Escape removes their layer once.'


def initial_paint_exception_cleans_up():
    clear_scene()
    targets = target()
    item = targets[0]
    stroke, context, event = invoke_fixture(fail_after_paint=True)
    before_handles = list(addon._brush_draw_handles)
    before_operators = list(addon._active_brush_operators)
    result = addon.MESH_OT_sprotile_brush_paint.invoke(stroke, context, event)
    assert result == {'CANCELLED'}
    assert not stroke.modal_registrations
    assert not stroke.targets and stroke.draw_handle is None
    assert addon._brush_draw_handles == before_handles
    assert addon._active_brush_operators == before_operators
    assert len(item.bm.loops.layers.uv) == 0
    assert stroke.reports and 'reverted' in stroke.reports[-1][1]
    return 'Injected initial hit failure restores UVs and removes both native draw handler and active-operator registrations.'


def placed_blend(mode, add_plain_copy=False):
    clear_scene()
    item = target(with_uv=True)[0]
    obj, bm = item.obj, item.bm
    original = obj.data.materials[0]
    texture = next(node for node in original.node_tree.nodes if node.type == 'TEX_IMAGE')
    shader = next(node for node in original.node_tree.nodes if node.type == 'BSDF_PRINCIPLED')
    original.node_tree.links.new(texture.outputs['Color'], shader.inputs['Base Color'])
    if add_plain_copy:
        obj.data.materials.append(original.copy())
    face = bm.faces[0]
    face.select_set(True)
    bm.faces.active = face
    bmesh.update_edit_mesh(obj.data)
    scene = bpy.context.scene
    scene.sprotile_tile_size, scene.sprotile_tile_mode = 64, 'FULL'
    scene.sprotile_active_col, scene.sprotile_active_row = 1, 0
    scene.sprotile_blend_material_mode = mode
    scene.sprotile_patch_projection, scene.sprotile_patch_fit = 'SURFACE', 'FILL'
    addon.capture_blend_tile(scene, 'A', texture.image)
    scene.sprotile_active_col = 0
    addon.capture_blend_tile(scene, 'B', texture.image)
    assert bpy.ops.mesh.sprotile_apply_blend() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    return obj, bm


def repaint_after_manual_material_assignment():
    obj, bm = placed_blend('SHARED', add_plain_copy=True)
    plain = obj.material_slots[1].material
    face = bm.faces[0]
    face.material_index = 1
    bmesh.update_edit_mesh(obj.data)
    original_uv = [tuple(loop[bm.loops.layers.uv.active].uv) for loop in face.loops]
    saved = addon.paint_blend_snapshot(bm, face)
    assert saved[1][addon.SHARED_PATCH_ID] > 0 and any(y > 0 for _x, y in saved[2])

    auxiliary = bm.loops.layers.uv.new('Artist UV')
    obj.data.uv_layers.active = obj.data.uv_layers[auxiliary.name]
    try:
        paint(make_stroke([addon.PaintTarget(obj)]))
    except ValueError as error:
        assert 'activate that UV map' in str(error)
    else:
        raise AssertionError('Painting on the wrong UV map discarded blend history')
    assert addon.paint_blend_snapshot(bm, face) == saved
    obj.data.uv_layers.active = obj.data.uv_layers[addon.render_uv_name(obj.data)]

    for finish, outcome in (('ESC', {'CANCELLED'}), ('LEFTMOUSE', {'FINISHED'})):
        stroke = make_stroke([addon.PaintTarget(obj)])
        paint(stroke)
        assert stroke.painted
        assert face.material_index == 1 and obj.material_slots[1].material == plain
        assert not addon.blend_patch_overview(obj.data)
        assert all(uv == (0., 0.) for uv in addon.paint_blend_snapshot(bm, face)[2])
        with bpy.context.temp_override(area=AREA, region=REGION):
            result = addon.MESH_OT_sprotile_brush_paint._modal(
                stroke, bpy.context, SimpleNamespace(type=finish, value='PRESS' if finish == 'ESC' else 'RELEASE'))
        assert result == outcome
        if finish == 'ESC':
            assert addon.paint_blend_snapshot(bm, face) == saved
            assert [tuple(loop[bm.loops.layers.uv.active].uv) for loop in face.loops] == original_uv
    assert not addon.blend_patch_overview(obj.data)
    return 'Repainting clears obsolete blend membership while keeping the manually assigned material; Escape restores both.'


def paint_preserves_reserved_user_layers():
    for version in (0, 1):
        if version:
            obj, bm = placed_blend('SEPARATE')
            assert addon.blend_mesh_version(obj.data, bm) == 1
        else:
            clear_scene()
            item = target(with_uv=True)[0]
            obj, bm = item.obj, item.bm
        face_layers = bm.faces.layers.int
        patch = face_layers.new(addon.SHARED_PATCH_ID)
        path = face_layers.new(addon.PATH_PAINT_ATTRIBUTE)
        history = face_layers.get(addon.BLEND_ORIGINAL_MATERIAL)
        if history is None:
            history = face_layers.new(addon.BLEND_ORIGINAL_MATERIAL)
        factor = bm.loops.layers.uv.new(addon.SHARED_FACTOR_UV)
        bm.faces.ensure_lookup_table()
        face = bm.faces[0]
        face[patch], face[path] = 11, 2
        if not version:
            face[history] = 42
        for loop in face.loops:
            loop[factor].uv = (.25, .75)
        obj.data.uv_layers.active = obj.data.uv_layers[addon.render_uv_name(obj.data)]
        before = addon.paint_blend_snapshot(bm, face)
        stroke = make_stroke([addon.PaintTarget(obj)])
        paint(stroke)
        assert stroke.painted
        after_slot, after_records, after_factor = addon.paint_blend_snapshot(bm, face)
        assert after_records[addon.SHARED_PATCH_ID] == 11 and after_records[addon.PATH_PAINT_ATTRIBUTE] == 2
        assert after_factor == before[2]
        if version:
            assert after_slot == 0 and after_records[addon.BLEND_ORIGINAL_MATERIAL] == 0
        else:
            assert (after_slot, after_records, after_factor) == before
        assert stroke.restore_stroke()
        assert addon.paint_blend_snapshot(bm, face) == before
    return 'A paint stroke and its cancellation preserve user data on ordinary and Separate Material-only meshes.'


for name, function in (
        ('hidden stack beyond old eight-hit cap', hidden_stack),
        ('hidden layer closer than old ray epsilon', close_hidden_layer),
        ('Object Mode occluder', object_mode_occludes),
        ('hidden scene object does not occlude', hidden_object_does_not_occlude),
        ('Local View exclusion', local_view),
        ('evaluated modifier occlusion', evaluated_modifier),
        ('collection instance occlusion', collection_instance),
        ('wire display visibility', wire_display),
        ('singular target transform', singular_target),
        ('repeated paint is a no-op', no_op),
        ('Escape rolls back first UV layer', escape_removes_first_layer),
        ('right-click rolls back authored UVs', right_click_restores_authored_uvs),
        ('stale topology and mode invalidate targets', topology_and_mode_invalidation),
        ('viewport and excluded collection visibility', hidden_viewport_and_collection),
        ('Object Mode occludes flood candidates', object_occludes_flood_only),
        ('release commits Undo and no-op release cancels', release_and_undo),
        ('linked mesh duplicate occludes', shared_data_occluder),
        ('flattened scene surface occludes', flattened_scene_occluder),
        ('two selected linked objects first-hit Escape', linked_selected_first_uv_escape),
        ('shared target first-UV journal Escape', shared_target_journal_escape),
        ('initial paint failure cleans draw handles and UVs', initial_paint_exception_cleans_up),
        ('repainting clears obsolete blend membership', repaint_after_manual_material_assignment),
        ('painting preserves user-owned namesakes', paint_preserves_reserved_user_layers)):
    run(name, function)

clear_scene()
addon.unregister()
output = dict(blender=bpy.app.version_string, passed=sum(result['passed'] for result in RESULTS),
              total=len(RESULTS), results=RESULTS)
(HERE / 'adversarial_brush_results.json').write_text(json.dumps(output, indent=2), encoding='utf-8')
print('ADVERSARIAL_BRUSH_RESULTS=' + json.dumps(output))
if not all(result['passed'] for result in RESULTS):
    raise SystemExit(1)
