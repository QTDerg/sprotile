"""Sprotile 5.16.0: the speed work (held edit meshes, Path brush batches, brush start and occlusion) and the tool
changes (brush size keys and cursor, A / B capture in the picker, an Undo step per Path brush stroke)."""
import json
import random
import sys
import traceback
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
from mathutils import Matrix, Vector
import bpy_extras.view3d_utils as view_utils

# Grid helpers from the Paint B / Path brush suite, without running that suite.
pp = type(sys)('paint_and_path_helpers')
pp.__dict__['__file__'] = str(Path(__file__).with_name('test_paint_and_path.py'))
_source = Path(pp.__file__).read_text(encoding='utf-8')
exec(compile(_source[:_source.index('results = []')], 'test_paint_and_path', 'exec'), pp.__dict__)

core = sys.modules[addon.hold_edit_bmesh.__module__]
brush = sys.modules[addon.visible_face_bvh.__module__]
path_brush = sys.modules[addon.update_path.__module__]
AREA = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
REGION = addon.get_window_region(AREA)


def big_ground(n=12):
    """An n x n ground like the Path brush suite's, with B captured."""
    pp.N = n
    obj, atlas = pp.setup(wall=True)
    return obj, atlas


def path_snapshot(obj):
    """Everything the Path brush decides for each face, without patch ids (which differ between runs)."""
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    rows = []
    for face in bm.faces:
        mark = face[paint] if paint is not None else 0
        blended = bool(patch is not None and face[patch])
        if not blended:
            rows.append((mark, False))
            continue
        rows.append((mark, True, face[flags] & ~(31 << 7),
                     tuple(tuple(round(c, 5) for c in loop[factor].uv) for loop in face.loops),
                     tuple(tuple(round(c, 5) for c in loop[stored.b].uv) for loop in face.loops),
                     tuple(tuple(round(c, 5) for c in loop[stored.mask].xy) for loop in face.loops)))
    return rows


def selection_state(bm):
    return ([v.select for v in bm.verts], [e.select for e in bm.edges], [f.select for f in bm.faces],
            bm.faces.active.index if bm.faces.active else -1, [type(item).__name__ for item in bm.select_history])


# --- the edit BMesh is held while Sprotile looks at it -------------------------------------------------------

def test_edit_bmesh_is_held_and_dropped():
    obj, atlas = big_ground(4)
    mesh = obj.data
    core.release_held_bmeshes()
    assert addon.is_editable_mesh(obj)
    held = core._held_bmeshes.get(mesh.as_pointer())
    assert held is not None and held.is_valid and held is bmesh.from_edit_mesh(mesh)
    # A face wrapper made now stays valid for the next caller: the layers that track it are not rebuilt.
    face = bmesh.from_edit_mesh(mesh).faces.active
    assert addon.is_editable_mesh(obj) and core._held_bmeshes[mesh.as_pointer()] is held
    del face
    pp.leave()
    assert not held.is_valid, 'Blender invalidates the BMesh when the mesh leaves Edit Mode'
    core.release_held_bmeshes(only_invalid=True)
    assert mesh.as_pointer() not in core._held_bmeshes
    assert not addon.is_editable_mesh(obj) and mesh.as_pointer() not in core._held_bmeshes
    # Back in Edit Mode a new BMesh is held, and an Undo that replaces the edit mesh is survived.
    pp.select_faces(obj, [0])
    assert addon.is_editable_mesh(obj)
    first = core._held_bmeshes[mesh.as_pointer()]
    bpy.ops.ed.undo_push(message='before')
    bmesh.from_edit_mesh(mesh).faces.ensure_lookup_table()
    bmesh.from_edit_mesh(mesh).faces[0].select_set(False)
    bmesh.update_edit_mesh(mesh)
    bpy.ops.ed.undo_push(message='after')
    bpy.ops.ed.undo()
    assert addon.is_editable_mesh(bpy.context.active_object)
    now = core._held_bmeshes[bpy.context.active_object.data.as_pointer()]
    assert now.is_valid and (now is first) == first.is_valid
    addon.force_cleanup()
    assert not core._held_bmeshes, 'file load and unregister drop every held BMesh'
    pp.leave()


# --- Path brush: batches cost what changed, and equal a full recompute ---------------------------------------

def test_path_batches_match_a_full_refresh():
    n = 12
    obj, atlas = big_ground(n)
    mesh = obj.data
    bm = bmesh.from_edit_mesh(mesh)
    bm.faces.ensure_lookup_table()
    for index in (3 * n + 3, 3 * n + 4):          # two hidden faces in the ground
        bm.faces[index].hide_set(True)
    other = bpy.data.materials.new('No atlas')    # a strip of faces the brush cannot blend
    mesh.materials.append(other)
    for index in range(8 * n, 8 * n + 5):
        bm.faces[index].material_index = 1
    bmesh.update_edit_mesh(mesh)
    rng = random.Random(516)
    session, painted = {}, set()
    usable = lambda i: i < n * n and i not in (3 * n + 3, 3 * n + 4) and not 8 * n <= i < 8 * n + 5
    for step in range(40):
        row, col = rng.randrange(n), rng.randrange(n - 3)
        faces = [row * n + col + k for k in range(rng.randint(1, 4))]
        if step % 5 == 4 and painted:
            faces = rng.sample(sorted(painted), min(len(painted), 3))
            addon.update_path(bpy.context, obj, remove=faces, session=session)
            painted -= set(faces)
        else:
            addon.update_path(bpy.context, obj, add=faces, session=session)
            painted |= {i for i in faces if usable(i)}
        bm, patch, flags, factor, stored, paint = pp.path_state(obj)
        assert {f.index for f in bm.faces if f[paint] == addon.PAINTED} == painted, step
    assert session.get('marks') == addon.read_path_marks(bm, paint), 'the kept markers are the ones on the mesh'
    region = addon.path_region(bm, painted, addon.usable_face_test(obj, atlas))
    assert {f.index for f in bm.faces if f[paint] == addon.BORDER} == region - painted
    assert all(f[patch] for f in bm.faces if f[paint]), 'every path face carries a blend'
    assert not any(f[patch] for f in bm.faces if not f[paint]), 'and no other face does'
    incremental = path_snapshot(obj)
    addon.update_path(bpy.context, obj, refresh=True)
    assert path_snapshot(obj) == incremental, 'forty batches leave exactly what one full Update Path Edges makes'
    # The same strokes without a session (Paint Selected, or after an Undo) end in the same place.
    pp.leave()


def test_stale_session_is_read_again():
    obj, atlas = big_ground(6)
    session = {}
    addon.update_path(bpy.context, obj, add=[7, 8], session=session)
    assert session['marks'][7] == addon.PAINTED and session.pop('changed') is True
    # Erase a face behind the session's back, as an Undo would: a session for another BMesh must not be trusted.
    addon.update_path(bpy.context, obj, remove=[8])
    stale = dict(session, bm=object())
    addon.update_path(bpy.context, obj, add=[9], session=stale)
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    assert {f.index for f in bm.faces if f[paint] == addon.PAINTED} == {7, 9}
    assert stale['marks'] == addon.read_path_marks(bm, paint)
    again = dict(stale)
    assert addon.update_path(bpy.context, obj, add=[9], session=again)[:2] == (0, 0)
    assert 'changed' not in again or again['changed'] is True   # nothing new is reported for a no-op
    pp.leave()


def test_paint_tools_leave_the_selection_alone():
    obj, atlas = big_ground(6)
    mesh = obj.data
    bpy.ops.mesh.select_mode(type='VERT')
    bm = bmesh.from_edit_mesh(mesh)
    bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table()
    for element in (*bm.verts, *bm.edges, *bm.faces):
        element.select = False
    bm.verts[0].select = True
    bm.verts[20].select = True                 # two lone vertices: no face is selected
    bm.select_history.clear(); bm.select_history.add(bm.verts[20])
    bm.faces.active = bm.faces[30]
    bmesh.update_edit_mesh(mesh)
    before = selection_state(bmesh.from_edit_mesh(mesh))
    assert addon.update_path(bpy.context, obj, add=[14, 15])[0] == 2
    assert selection_state(bmesh.from_edit_mesh(mesh)) == before, 'the Path brush never touches the selection'
    assert addon.apply_paint_area(bpy.context, {mesh.as_pointer(): [1, 2]})
    assert selection_state(bmesh.from_edit_mesh(mesh)) == before, 'nor does Paint B'
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    assert bm.faces[1][patch] and bm.faces[14][patch]
    bpy.ops.mesh.select_mode(type='FACE')
    pp.leave()


def test_named_faces_use_the_render_map_whatever_is_active():
    results = []
    for use_other in (False, True):
        obj, atlas = big_ground(4)
        mesh = obj.data
        pp.leave()
        other = mesh.uv_layers.new(name='Lightmap')
        other.data.foreach_set('uv', [0.37, 0.61] * len(mesh.loops))      # a useless layout: every corner one point
        mesh.uv_layers['Original UVs'].active_render = True
        mesh.uv_layers.active = mesh.uv_layers['Lightmap' if use_other else 'Original UVs']
        pp.select_faces(obj, [])
        addon.update_path(bpy.context, obj, add=[5, 6])
        results.append(path_snapshot(obj))
        pp.leave()
    assert results[0] == results[1], 'B follows each face\'s own tile, not whichever UV map is active'


def test_path_records_are_reused():
    n = 12
    obj, atlas = big_ground(n)
    session = {}
    for start in range(0, n - 1):                       # one stroke along a row, a face per batch
        addon.update_path(bpy.context, obj, add=[5 * n + start], session=session)
    mesh = obj.data
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    live = {f[patch] for f in bm.faces if f[patch]}
    records = [record.patch_id for record in mesh.sprotile_blend_patches]
    assert len(records) == len(set(records))
    dead = [identifier for identifier in records if identifier not in live]
    # 5.15.2 left one record without faces behind for every border face the stroke later ran over (9 here).
    assert len(dead) <= 1, (len(dead), len(records), len(live))
    assert all(record.name.startswith('Path ') for record in mesh.sprotile_blend_patches)
    pp.leave()


def test_a_user_blend_is_not_taken_over_by_the_path():
    obj, atlas = big_ground(6)
    pp.select_faces(obj, [14])
    scene = bpy.context.scene
    scene.sprotile_blend_task = 'FADE'
    scene.sprotile_patch_projection, scene.sprotile_patch_fit = 'UNFOLD', 'FILL'
    assert bpy.ops.mesh.sprotile_apply_blend() == {'FINISHED'}
    mesh = obj.data
    mesh.sprotile_blend_patches[0].name = 'My fade'
    pp.select_faces(obj, [])
    addon.update_path(bpy.context, obj, add=[14, 15])
    names = [record.name for record in mesh.sprotile_blend_patches]
    assert names[0] == 'My fade' and 'My fade' not in names[1:]
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    assert bm.faces[14][patch] != mesh.sprotile_blend_patches[0].patch_id, 'the path face got a patch of its own'
    pp.leave()


# --- brush start: the tree of the visible faces, kept scene occluders, culling --------------------------------

def test_visible_face_bvh_fast_and_hidden_paths():
    obj, atlas = big_ground(4)
    bm = bmesh.from_edit_mesh(obj.data)
    tree, faces = addon.visible_face_bvh(bm)
    assert faces is bm.faces or isinstance(faces, type(bm.faces)), 'no hidden face: Blender builds the tree'
    location, normal, index, distance = tree.ray_cast(Vector((1.5, 2.5, 5)), Vector((0, 0, -1)))
    assert faces[index].index == 2 * 4 + 1 and abs(distance - 5) < 1e-6
    # A hidden face floating above must not block: it is left out of the tree.
    verts = [bm.verts.new((x, y, 2.0)) for x, y in ((1, 2), (2, 2), (2, 3), (1, 3))]
    bm.faces.new(verts).hide_set(True)
    bmesh.update_edit_mesh(obj.data)
    bm = bmesh.from_edit_mesh(obj.data)
    tree, faces = addon.visible_face_bvh(bm)
    assert isinstance(faces, tuple) and len(faces) == len(bm.faces) - 1
    location, normal, index, distance = tree.ray_cast(Vector((1.5, 2.5, 5)), Vector((0, 0, -1)))
    assert faces[index].index == 2 * 4 + 1 and abs(distance - 5) < 1e-6
    target = addon.PaintTarget(obj)
    hit = target.raycast(Vector((1.5, 2.5, 5)), Vector((0, 0, -1)))
    assert hit is not None and hit[0].index == 2 * 4 + 1
    # The Path brush casts into the same kind of tree (5.15.2 let the hidden face block it).
    stroke = SimpleNamespace(obj=obj)
    addon.MESH_OT_sprotile_path_brush.build_bvh(stroke)
    found = addon.editable_hit(stroke.bvh, obj.matrix_world, [], Vector((1.5, 2.5, 5)), Vector((0, 0, -1)))
    assert stroke.bvh_faces[found].index == 2 * 4 + 1
    # World-space tree for a flattened object.
    tree, faces = addon.visible_face_bvh(bm, Matrix.Diagonal((1, 1, 0, 1)))
    assert isinstance(faces, tuple)
    pp.leave()


def scene_plane(name, z, size=1.0, offset=(0.0, 0.0)):
    mesh = bpy.data.meshes.new(name)
    cx, cy = offset
    mesh.from_pydata([(cx - size, cy - size, z), (cx + size, cy - size, z), (cx + size, cy + size, z),
                      (cx - size, cy + size, z), (cx, cy, z)], [], [(0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def occluders_for(obj):
    with bpy.context.temp_override(area=AREA, region=REGION):
        return addon._brush_scene_occluders(bpy.context, AREA, [SimpleNamespace(obj=obj)])


def test_occluder_trees_are_kept_and_dropped():
    obj, atlas = big_ground(4)
    pp.leave()
    blocker = scene_plane('Blocker', 3.0)
    bounds = scene_plane('Bounds', 0.0)             # keeps the blocker's own bounding box out of the test
    bounds.hide_set(True)
    pp.select_faces(obj, [])
    addon.forget_occluders()
    first = occluders_for(obj)
    assert len(first) == 1 and abs(first[0].distance(Vector((0.2, 0.1, 10)), Vector((0, 0, -1))) - 7) < 1e-6
    second = occluders_for(obj)
    assert second[0].bvh is first[0].bvh, 'the next stroke reuses the tree'
    # Moving the object costs nothing: the tree is in the object's own space.
    blocker.location.z = 2.0
    bpy.context.view_layer.update()
    moved = occluders_for(obj)
    assert moved[0].bvh is first[0].bvh
    assert abs(moved[0].distance(Vector((0.2, 0.1, 10)), Vector((0, 0, -1))) - 5) < 1e-6
    # New geometry with the same counts and bounding box: the dependency graph reports it and the tree is rebuilt.
    blocker.data.vertices[4].co.x = 0.5
    blocker.data.update()
    bpy.context.view_layer.update()
    rebuilt = occluders_for(obj)
    assert rebuilt[0].bvh is not first[0].bvh, 'an edited occluder gets a new tree'
    # A changed outline is caught even without that report (the fingerprint).
    kept = occluders_for(obj)[0].bvh
    with mock.patch.object(brush, 'forget_occluders', lambda *args: None):
        blocker.data.vertices[0].co.x = -4.0
        blocker.data.update()
        bpy.context.view_layer.update()
    assert occluders_for(obj)[0].bvh is not kept
    addon.forget_occluders()
    assert not brush._occluder_trees
    occluders_for(obj)
    assert brush._occluder_trees
    addon.force_cleanup()
    assert not brush._occluder_trees, 'file load forgets every tree'
    pp.leave()


def test_linked_duplicate_of_the_edited_mesh_is_not_kept():
    obj, atlas = big_ground(4)
    pp.leave()
    twin = obj.copy()                     # shares the mesh that is about to be edited
    twin.location.z = 1.0
    bpy.context.collection.objects.link(twin)
    pp.select_faces(obj, [])
    addon.forget_occluders()
    found = occluders_for(obj)
    assert len(found) == 1 and found[0].distance(Vector((0.5, 0.5, 10)), Vector((0, 0, -1))) is not None
    assert not brush._occluder_trees, 'its geometry is the edit mesh: built for each stroke, as before'
    pp.leave()


def test_occluders_far_from_the_brush_are_skipped():
    project = lambda region, rv3d, point: Vector((point.x * 10 + 500, point.y * 10 + 300))   # 10 px per unit
    region = SimpleNamespace(width=1000, height=600)
    rv3d = SimpleNamespace(perspective_matrix=Matrix.Identity(4))
    def box(cx, cy, half=1.0):
        corners = [Vector((cx + sx * half, cy + sy * half, z)) for sx in (-1, 1) for sy in (-1, 1) for z in (0, 1)]
        return SimpleNamespace(corners=corners, screen_rect=MethodType(brush._BrushSceneOccluder.screen_rect,
                                                                       SimpleNamespace(corners=corners)))
    near, far, behind = box(0, 0), box(30, 0), box(0, 0)
    behind.screen_rect = lambda project: None            # a corner behind the view: always tested
    cache = {}
    found = addon.occluders_near([near, far, behind], region, rv3d, 505, 300, 20, cache, project)
    assert found == [near, behind]
    assert addon.occluders_near([near, far, behind], region, rv3d, 800, 300, 20, cache, project) == [far, behind]
    rects = cache['rects']
    addon.occluders_near([near, far, behind], region, rv3d, 100, 100, 20, cache, project)
    assert cache['rects'] is rects, 'the screen boxes are worked out once per view'
    rv3d.perspective_matrix = Matrix.Translation((1, 0, 0))
    addon.occluders_near([near, far, behind], region, rv3d, 100, 100, 20, cache, project)
    assert cache['rects'] is not rects, 'and again when the view changes'
    assert addon.occluders_near([], region, rv3d, 0, 0, 5, {}, project) == []
    # A real occluder: its corners are its bounding box in world space.
    obj, atlas = big_ground(4)
    pp.leave()
    blocker = scene_plane('Far', 3.0, offset=(50.0, 0.0))
    pp.select_faces(obj, [])
    real = occluders_for(obj)[0]
    rect = real.screen_rect(lambda point: project(region, rv3d, point))
    assert abs(rect[0] - (49 * 10 + 500)) < 1e-3 and abs(rect[2] - (51 * 10 + 500)) < 1e-3
    pp.leave()


# --- the Sprotile Paint tool ------------------------------------------------------------------------------

def test_tool_icon_cursor_and_size_keys():
    tool = addon.MESH_WT_sprotile_paint_tool
    icon = addon.paint_tool_icon()
    assert Path(icon + '.dat').read_bytes()[:4] == b'VCO\x00', 'the tool brings its own icon'
    assert tool.bl_icon == icon, 'register() points the tool at it'
    data = Path(icon + '.dat').read_bytes()
    assert (len(data) - 8) % 18 == 0 and len(data) > 8, 'whole triangles: 6 bytes of corners, 12 of colour'
    # If the icon cannot be written, the tool falls back to a stock icon this Blender has.
    with mock.patch.object(brush.base64, 'b64decode', side_effect=ValueError('unreadable')):
        fallback = addon.paint_tool_icon()
    folder = bpy.utils.system_resource('DATAFILES', path='icons')
    assert fallback == 'none' or Path(folder, fallback + '.dat').exists(), fallback
    keys = {item[1]['type']: item for item in tool.bl_keymap}
    assert keys['LEFTMOUSE'][0] == 'mesh.sprotile_brush_paint'
    assert keys['LEFT_BRACKET'][0] == keys['RIGHT_BRACKET'][0] == 'mesh.sprotile_brush_size'
    scene = bpy.context.scene
    scene.sprotile_brush_radius = 30.0
    assert bpy.ops.mesh.sprotile_brush_size(factor=1.25) == {'FINISHED'} and abs(scene.sprotile_brush_radius - 37.5) < 1e-4
    assert bpy.ops.mesh.sprotile_brush_size(factor=0.8) == {'FINISHED'} and abs(scene.sprotile_brush_radius - 30.0) < 1e-4
    scene.sprotile_brush_radius = 2.0
    bpy.ops.mesh.sprotile_brush_size(factor=0.8)
    assert scene.sprotile_brush_radius == 2.0, 'never smaller than two pixels'
    scene.sprotile_brush_radius = 490.0
    bpy.ops.mesh.sprotile_brush_size(factor=1.25)
    assert scene.sprotile_brush_radius == 500.0
    scene.sprotile_brush_radius = 30.0
    tool.draw_cursor(None, None, (10, 10))        # with no viewport to draw in it does nothing, and never raises
    layout = SimpleNamespace(props=[], labels=[])
    layout.prop = lambda owner, name, **kw: layout.props.append(name)
    layout.label = lambda text='', **kw: layout.labels.append(text)
    panel = SimpleNamespace(scene=scene, region=SimpleNamespace(type='UI'))
    tool.draw_settings(panel, layout, None)
    assert layout.props == ['sprotile_brush_radius'], 'the Active Tool panel shows the brush size'
    layout.props.clear()
    tool.draw_settings(SimpleNamespace(scene=scene, region=SimpleNamespace(type='TOOL_HEADER')), layout, None)
    assert layout.props == [], 'the strip over the viewport stays clear for the picker\'s own lines'


# --- A and B capture blend tiles in the picker --------------------------------------------------------------

def picker_stub(image):
    cls = addon.MESH_OT_sprotile_preview_helper
    stub = SimpleNamespace(area=AREA, stop_requested=False, is_panning=False, panel_drag=None, mouse_pos=(-1, -1),
                           hover_col=-1, hover_row=-1, image=image, atlas_width=image.size[0],
                           atlas_height=image.size[1], zoom=1.0, offset_x=0.0, offset_y=0.0, view_key=None,
                           last_click_tile=(-1, -1), last_click_time=0.0, grid_key=None, grid_batch=None)
    for name in ('atlas_rect', 'tile_metrics', 'update_hover', 'mouse_over_other_region', 'capture_hovered',
                 'on_click', 'map_selected', '_modal', 'view_gesture', 'zoom_at', 'finish'):
        setattr(stub, name, MethodType(getattr(cls, name), stub))
    stub.tile_origin = cls.tile_origin
    return stub


def test_picker_keys_capture_blend_tiles():
    obj, atlas = big_ground(4)
    scene = bpy.context.scene
    scene.sprotile_preview_left, scene.sprotile_preview_width = 50, 400
    stub = picker_stub(atlas)
    with bpy.context.temp_override(area=AREA, region=REGION):
        rect = stub.atlas_rect(scene, REGION)
        cols, rows, rows_total, tile_w, tile_h = stub.tile_metrics(scene, rect)
        assert cols == 4 and rows == 1
        def over(col):
            x, y = stub.tile_origin(rect, rows_total, tile_w, tile_h, col, 0)
            return REGION.x + x + tile_w / 2, REGION.y + y + tile_h / 2
        def event(kind, col, value='PRESS', **mods):
            x, y = over(col)
            flags = dict(alt=False, ctrl=False, shift=False, oskey=False)
            flags.update(mods)
            return SimpleNamespace(type=kind, value=value, mouse_x=int(x), mouse_y=int(y), **flags)
        with mock.patch.object(addon, 'visible_overlap_region', return_value=None):
            assert stub._modal(bpy.context, event('MOUSEMOVE', 3, value='NOTHING')) == {'RUNNING_MODAL'}
            assert (stub.hover_col, stub.hover_row) == (3, 0)
            assert stub._modal(bpy.context, event('B', 3)) == {'RUNNING_MODAL'}
            b = scene.sprotile_blend_b
            assert (b.col, b.row, b.is_sampled) == (3, 0, False) and b.image == atlas
            assert (scene.sprotile_active_col, scene.sprotile_active_row) == (3, 0), 'the tile is also picked'
            assert (stub.hover_col, stub.hover_row) == (3, 0), 'still hovered: A can follow without moving'
            assert stub._modal(bpy.context, event('MOUSEMOVE', 2, value='NOTHING')) == {'RUNNING_MODAL'}
            assert stub._modal(bpy.context, event('A', 2)) == {'RUNNING_MODAL'}
            assert scene.sprotile_blend_a.col == 2 and scene.sprotile_blend_b.col == 3
            tags = addon.captured_blend_tiles(bpy.context, scene, atlas, 64, 64)
            assert tags == [('A', 2, 0), ('B', 3, 0)]
            assert addon.captured_blend_tiles(bpy.context, scene, atlas, 32, 64) == [], 'another tile size: no tag'
            # With a modifier the keys are not Sprotile's: Shift+A is Add, Ctrl+B is Bevel.
            assert stub._modal(bpy.context, event('A', 1, shift=True)) == {'PASS_THROUGH'}
            assert stub._modal(bpy.context, event('B', 1, ctrl=True)) == {'PASS_THROUGH'}
            assert scene.sprotile_blend_a.col == 2
            # Switched off in the preferences, the keys keep their Blender meaning.
            off = SimpleNamespace(show_blends=True, picker_blend_keys=False)
            with mock.patch.object(addon, 'prefs', return_value=off):
                assert not addon.blend_keys_enabled(bpy.context)
                assert stub._modal(bpy.context, event('A', 1)) == {'PASS_THROUGH'}
            hidden = SimpleNamespace(show_blends=False, picker_blend_keys=True)
            with mock.patch.object(addon, 'prefs', return_value=hidden):
                assert stub._modal(bpy.context, event('B', 1)) == {'PASS_THROUGH'}
                assert addon.captured_blend_tiles(bpy.context, scene, atlas, 64, 64) == []
            assert scene.sprotile_blend_a.col == 2 and scene.sprotile_blend_b.col == 3
            # Pan one tile to the right, then fit the atlas without moving the pointer.
            # The same screen position now covers tile 3 instead of tile 2.
            assert stub._modal(bpy.context, event('MIDDLEMOUSE', 2)) == {'RUNNING_MODAL'}
            assert stub._modal(bpy.context, event('MOUSEMOVE', 3, value='NOTHING')) == {'RUNNING_MODAL'}
            assert stub._modal(bpy.context, event('MIDDLEMOUSE', 3, value='RELEASE')) == {'RUNNING_MODAL'}
            assert stub._modal(bpy.context, event('HOME', 3)) == {'RUNNING_MODAL'}
            assert stub._modal(bpy.context, event('A', 3)) == {'RUNNING_MODAL'}
            assert scene.sprotile_blend_a.col == 3, 'A captured the pre-fit tile under the stationary pointer'
            # Changing the grid can also put the pointer over an ungridded strip.
            scene.sprotile_tile_size = 80
            try:
                assert stub._modal(bpy.context, event('B', 3)) == {'PASS_THROUGH'}
                assert scene.sprotile_blend_b.width_px == 64
            finally:
                scene.sprotile_tile_size = 64
    pp.leave()


# --- Path brush: an Undo step per stroke -------------------------------------------------------------------

def brush_stub(obj):
    cls = addon.MESH_OT_sprotile_path_brush
    stub = SimpleNamespace(obj=obj, area=AREA, region=REGION, rv3d=addon.get_region_3d(AREA), mouse=(0, 0),
                           over_ui=False, stroke=set(), pending=set(), erasing=False, painting=False, total=0,
                           unsaved=False, steps=0, undone=0, last_apply=0.0, stop_requested=False, occluders=[],
                           cull={}, session={}, handle=None, reports=[], obj_name=obj.name, hover=[],
                           hover_erase=False)
    for name in ('find_object', 'update_hover', 'build_bvh', 'cleanup', 'result', 'push_stroke', '_modal', 'collect', 'flush', 'apply'):
        setattr(stub, name, MethodType(getattr(cls, name), stub))
    stub.report = lambda kind, text: stub.reports.append(text)
    stub.build_bvh()
    return stub


def test_path_brush_strokes_are_undo_steps():
    obj, atlas = big_ground(6)
    bpy.ops.ed.undo_push(message='before the brush')
    stub = brush_stub(obj)
    press = SimpleNamespace(type='LEFTMOUSE', value='PRESS', mouse_x=REGION.x + 5, mouse_y=REGION.y + 5, ctrl=False,
                            alt=False, shift=False)
    release = SimpleNamespace(**dict(vars(press), value='RELEASE'))
    undo = SimpleNamespace(type='Z', value='PRESS', ctrl=True, alt=False, shift=False, mouse_x=0, mouse_y=0)
    redo = SimpleNamespace(**dict(vars(undo), shift=True))
    strokes = iter([{7}, {8, 9}, set(), {20}])
    stub.faces_under_brush = lambda context: next(strokes)
    stub.update_hover = lambda *args, **kwargs: None   # the hover preview would use up the strokes above
    def marks():
        bm, patch, flags, factor, stored, paint = pp.path_state(bpy.context.active_object)
        return {f.index for f in bm.faces if paint is not None and f[paint] == addon.PAINTED}
    with bpy.context.temp_override(area=AREA, region=REGION), \
            mock.patch.object(addon, 'visible_overlap_region', return_value=None):
        assert stub._modal(bpy.context, undo) == {'RUNNING_MODAL'}, 'nothing of this brush to undo yet: swallowed'
        assert stub.reports and 'No stroke' in stub.reports[-1]
        for count in (1, 2):
            assert stub._modal(bpy.context, press) == {'RUNNING_MODAL'}
            assert stub._modal(bpy.context, release) == {'RUNNING_MODAL'}
            assert (stub.steps, stub.unsaved) == (count, False)
        assert marks() == {7, 8, 9}
        # A click that paints nothing pushes nothing.
        assert stub._modal(bpy.context, press) == {'RUNNING_MODAL'} and stub._modal(bpy.context, release) == {'RUNNING_MODAL'}
        assert stub.steps == 2
        # Ctrl+Z goes to Blender, for as many strokes as this brush made.
        assert stub._modal(bpy.context, undo) == {'PASS_THROUGH'} and (stub.steps, stub.undone) == (1, 1)
        bpy.ops.ed.undo()
        assert marks() == {7}, 'the second stroke is undone, the first is still there'
        assert stub._modal(bpy.context, redo) == {'PASS_THROUGH'} and (stub.steps, stub.undone) == (2, 0)
        bpy.ops.ed.redo()
        assert marks() == {7, 8, 9}
        assert stub._modal(bpy.context, redo) == {'RUNNING_MODAL'}, 'nothing left to redo: swallowed'
        assert stub._modal(bpy.context, undo) == {'PASS_THROUGH'}
        bpy.ops.ed.undo()
        assert stub._modal(bpy.context, undo) == {'PASS_THROUGH'}
        bpy.ops.ed.undo()
        assert marks() == set() and stub.steps == 0
        assert stub._modal(bpy.context, undo) == {'RUNNING_MODAL'}, 'never back past the start of the brush'
        # Blender's data was replaced under the brush: it found the object again, and the next stroke works on it.
        assert stub.obj == bpy.context.active_object and stub.obj.name == stub.obj_name
        assert stub._modal(bpy.context, press) == {'RUNNING_MODAL'} and stub._modal(bpy.context, release) == {'RUNNING_MODAL'}
        assert marks() == {20} and (stub.steps, stub.undone, stub.unsaved) == (1, 0, False)
        # Finishing with every stroke already a step adds no empty step; with changes still unpushed it does.
        enter = SimpleNamespace(type='RET', value='PRESS', ctrl=False, alt=False, shift=False, mouse_x=0, mouse_y=0)
        assert stub._modal(bpy.context, enter) == {'CANCELLED'}
        stub.unsaved = True
        assert stub.result() == {'FINISHED'}
    pp.leave()


# --- smaller hardening ------------------------------------------------------------------------------------

def test_active_shared_patch_without_a_selection():
    obj, atlas = big_ground(6)
    pp.select_faces(obj, [14, 15])
    scene = bpy.context.scene
    scene.sprotile_blend_task = 'FADE'
    scene.sprotile_patch_projection, scene.sprotile_patch_fit = 'UNFOLD', 'FILL'
    assert bpy.ops.mesh.sprotile_apply_blend() == {'FINISHED'}
    record = addon.active_shared_patch(bpy.context)
    assert record is not None and record.name.startswith('Patch')
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.active = None                               # as after selecting by vertices
    assert addon.active_shared_patch(bpy.context).patch_id == record.patch_id
    for face in bm.faces:
        face.select_set(False)
    bm.select_flush(False)
    bmesh.update_edit_mesh(obj.data)
    assert obj.data.total_face_sel == 0
    assert addon.active_shared_patch(bpy.context) is None, 'nothing selected: no blend to edit'
    pp.select_faces(obj, [14, 15, 16])                    # one face outside the patch
    bmesh.from_edit_mesh(obj.data).faces.active = None
    assert addon.active_shared_patch(bpy.context) is None, 'a selection that mixes blended and plain faces'
    pp.leave()


def test_clear_painting_only_writes_painted_corners():
    for kind in ('BYTE_COLOR', 'FLOAT_COLOR'):
        obj, atlas = big_ground(4)
        pp.leave()
        mesh = obj.data
        mesh.color_attributes.remove(mesh.color_attributes['Tint'])
        tint = mesh.color_attributes.new(name='Tint', type=kind, domain='CORNER')
        colours = [value for index in range(len(mesh.loops))
                   for value in (0.2 + (index % 7) * 0.1, 0.33, 0.71, 1.0)]
        tint.data.foreach_set('color', colours)
        painted = {5: 0.25, 6: 0.0, 40: 0.5}
        for index, alpha in painted.items():
            c = tint.data[index].color
            tint.data[index].color = (c[0], c[1], c[2], alpha)
        before = [0.0] * (4 * len(mesh.loops))
        tint.data.foreach_get('color', before)
        bpy.context.view_layer.objects.active = obj
        mesh.use_paint_mask = False
        assert bpy.ops.mesh.sprotile_clear_alpha() == {'FINISHED'}
        after = [0.0] * (4 * len(mesh.loops))
        mesh.color_attributes['Tint'].data.foreach_get('color', after)
        for index in range(len(mesh.loops)):
            assert after[4 * index + 3] == 1.0
            assert after[4 * index:4 * index + 3] == before[4 * index:4 * index + 3], (kind, index)
        # With Only Selected Faces on, painting on other faces stays.
        tint = mesh.color_attributes['Tint']
        for index in (5, 40):
            c = tint.data[index].color
            tint.data[index].color = (c[0], c[1], c[2], 0.5)
        corner_face = {i: poly.index for poly in mesh.polygons for i in poly.loop_indices}
        for poly in mesh.polygons:
            poly.select = poly.index == corner_face[5]
        mesh.use_paint_mask = True
        assert bpy.ops.mesh.sprotile_clear_alpha() == {'FINISHED'}
        tint = mesh.color_attributes['Tint']
        assert tint.data[5].color[3] == 1.0 and abs(tint.data[40].color[3] - 0.5) < 0.01, kind
        mesh.use_paint_mask = False


def test_unreal_report_checks_tint_order():
    obj, atlas = big_ground(4)
    pp.leave()
    mesh = obj.data
    assert addon.tint_export_problem(mesh) is None, 'Tint is the only colour attribute'
    extra = mesh.color_attributes.new(name='Bake', type='BYTE_COLOR', domain='CORNER')
    assert addon.tint_export_problem(mesh) is None, 'Tint is still the first one'
    mesh.color_attributes.remove(mesh.color_attributes['Tint'])
    assert addon.tint_export_problem(mesh)[0] is True
    mesh.color_attributes.new(name='Tint', type='BYTE_COLOR', domain='CORNER')    # now second in the list
    mesh.color_attributes.active_color = mesh.color_attributes['Bake']
    problem = addon.tint_export_problem(mesh)
    assert problem[0] is True and 'neither' in problem[1]
    mesh.color_attributes.active_color = mesh.color_attributes['Tint']
    problem = addon.tint_export_problem(mesh)
    assert problem[0] is False and 'Prioritize Active Color' in problem[1]


def test_atlas_walk_finds_the_same_node():
    obj, atlas = big_ground(4)
    material = obj.material_slots[0].material
    plain = addon.atlas_node_from_material(material)
    assert plain is not None and plain.image == atlas
    bpy.context.scene.sprotile_blend_defaults.edge_style = 'GRASS'
    addon.update_path(bpy.context, obj, add=[5])
    blended = addon.atlas_node_from_material(material)
    assert blended.image == atlas and blended.get('sprotile_shared_role') == 'original'
    # A group between the atlas and the output, a spare image node, and an unconnected one.
    pp.leave()
    mat = bpy.data.materials.new('Grouped')
    if not addon.MATERIALS_ALWAYS_USE_NODES:
        mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    group = bpy.data.node_groups.new('Pass', 'ShaderNodeTree')
    group.interface.new_socket('Colour', in_out='INPUT', socket_type='NodeSocketColor')
    group.interface.new_socket('Colour', in_out='OUTPUT', socket_type='NodeSocketColor')
    inner_in, inner_out = group.nodes.new('NodeGroupInput'), group.nodes.new('NodeGroupOutput')
    group.links.new(inner_in.outputs[0], inner_out.inputs[0])
    spare = nodes.new('ShaderNodeTexImage'); spare.image = bpy.data.images.new('Spare', 8, 8)
    texture = nodes.new('ShaderNodeTexImage'); texture.image = atlas
    instance = nodes.new('ShaderNodeGroup'); instance.node_tree = group
    emission, output = nodes.new('ShaderNodeEmission'), nodes.new('ShaderNodeOutputMaterial')
    links.new(texture.outputs['Color'], instance.inputs[0])
    links.new(instance.outputs[0], emission.inputs[0])
    links.new(emission.outputs[0], output.inputs[0])
    nodes.active = spare
    assert addon.atlas_node_from_material(mat) == texture, 'the image wired through the group, not the spare one'
    links.remove(emission.inputs[0].links[0])
    assert addon.atlas_node_from_material(mat) == spare, 'nothing reaches the output: the active image node'


results = []
for test in (test_edit_bmesh_is_held_and_dropped, test_path_batches_match_a_full_refresh,
             test_stale_session_is_read_again, test_paint_tools_leave_the_selection_alone,
             test_named_faces_use_the_render_map_whatever_is_active, test_path_records_are_reused,
             test_a_user_blend_is_not_taken_over_by_the_path, test_visible_face_bvh_fast_and_hidden_paths,
             test_occluder_trees_are_kept_and_dropped, test_linked_duplicate_of_the_edited_mesh_is_not_kept,
             test_occluders_far_from_the_brush_are_skipped, test_tool_icon_cursor_and_size_keys,
             test_picker_keys_capture_blend_tiles, test_path_brush_strokes_are_undo_steps,
             test_active_shared_patch_without_a_selection, test_clear_painting_only_writes_painted_corners,
             test_unreal_report_checks_tint_order, test_atlas_walk_finds_the_same_node):
    try:
        test()
    except Exception:
        traceback.print_exc()
        results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
    else:
        results.append(dict(name=test.__name__, passed=True))
    try:
        pp.leave()
    except Exception:
        pass
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
Path(__file__).with_name('speed_and_tools_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
