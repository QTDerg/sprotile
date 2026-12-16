"""Blends on This Mesh: patch overview, the list filter and Select Faces."""
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t
import sprotile_loader  # noqa: E402

addon, bpy, bmesh = t.addon, t.bpy, t.bmesh


def grid(mat, size=6):
    mesh = bpy.data.meshes.new('Grid of patches')
    verts = [(x, y, 0) for y in range(size + 1) for x in range(size + 1)]
    faces = [(j*(size+1)+i, j*(size+1)+i+1, (j+1)*(size+1)+i+1, (j+1)*(size+1)+i) for j in range(size) for i in range(size)]
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(mesh.name, mesh); bpy.context.collection.objects.link(obj)
    mesh.materials.append(mat)
    uv = mesh.uv_layers.new(name='Original UVs')
    for poly in mesh.polygons:
        for k, index in enumerate(poly.loop_indices):
            uv.data[index].uv = ((.02, .1), (.23, .1), (.23, .9), (.02, .9))[k]
    tint = mesh.color_attributes.new(name='Tint', type='FLOAT_COLOR', domain='CORNER')
    for entry in tint.data:
        entry.color = (.5, .5, .5, 1)
    return obj


def setup():
    obj, bm, atlas, mat = t.setup()
    t.leave()
    target = grid(mat)
    scene = bpy.context.scene
    scene.sprotile_patch_projection = 'SURFACE'
    scene.sprotile_rectangle_corner_mode = 'AUTO'
    return target, atlas, mat


def apply(obj, atlas, faces, style, a=0, b=1):
    scene = bpy.context.scene
    t.capture(atlas, a, b)
    scene.sprotile_blend_defaults.edge_style = style
    t.select_faces(obj, faces)
    scene.sprotile_blend_settings_source = 'NEW'
    assert addon.apply_texture_blend(bpy.context), style
    return addon.active_shared_patch(bpy.context)


def selected(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    return sorted(f.index for f in bm.faces if f.select)


def test_overview_and_list():
    obj, atlas, mat = setup()
    plain = apply(obj, atlas, [0, 1, 6, 7], 'PLAIN')
    plain_id = plain.patch_id
    grass = apply(obj, atlas, [3, 4, 5], 'GRASS', 2, 3)
    grass_id = grass.patch_id
    overlay = apply(obj, atlas, [30, 31], 'OVERLAY', 1, 2)
    overlay_id = overlay.patch_id
    expected = {plain_id: (4, 0, 'PLAIN'), grass_id: (3, 0, 'GRASS'), overlay_id: (2, 0, 'OVERLAY')}
    assert addon.blend_patch_overview(obj.data) == expected, addon.blend_patch_overview(obj.data)
    t.leave()
    assert addon.blend_patch_overview(obj.data) == expected, 'Object Mode reads the same overview'
    # Reapplying over part of a patch leaves an Undo-only record; the list hides it.
    apply(obj, atlas, [0, 1], 'SNOW', 3, 0)
    overview = addon.blend_patch_overview(obj.data)
    records = addon.live_patch_records(obj.data, overview)
    ids = [record.patch_id for _index, record in records]
    assert len(ids) == len(set(ids)) == len(overview) == 4, (ids, overview)
    assert overview[plain_id][0] == 2 and sorted(v[2] for v in overview.values()) == ['GRASS', 'OVERLAY', 'PLAIN', 'SNOW']
    flags = addon.patch_list_visibility(obj.data)
    shown = [obj.data.sprotile_blend_patches[i].patch_id for i, flag in enumerate(flags) if flag]
    assert sorted(shown) == sorted(overview), (shown, overview)
    assert addon._patch_overview_cache[obj.data.as_pointer()] == overview, 'the list draws from the same counts'
    obj.data.sprotile_blend_patches[records[0][0]].name = 'Path edge'
    assert sum(addon.patch_list_visibility(obj.data, 'path')) == 1
    return 'Counts and styles in Edit and Object Mode; Undo-only records hidden; name filter works.'


def test_select_faces():
    obj, atlas, mat = setup()
    first = apply(obj, atlas, [0, 1, 6, 7], 'PLAIN')
    first_id = first.patch_id
    second = apply(obj, atlas, [20, 21], 'OVERLAY', 1, 2)
    second_id = second.patch_id
    t.leave()
    scene = bpy.context.scene
    scene.sprotile_blend_settings_source = 'NEW'
    bpy.ops.object.select_all(action='DESELECT'); obj.select_set(True); bpy.context.view_layer.objects.active = obj
    assert bpy.ops.mesh.sprotile_select_blend_patch(patch_id=first_id) == {'FINISHED'}
    assert obj.mode == 'EDIT' and selected(obj) == [0, 1, 6, 7]
    assert scene.sprotile_blend_settings_source == 'ACTIVE'
    assert addon.active_shared_patch(bpy.context).patch_id == first_id, 'Edit Active shows the chosen blend'
    assert bpy.ops.mesh.sprotile_select_blend_patch(patch_id=second_id, extend=True) == {'FINISHED'}
    assert selected(obj) == [0, 1, 6, 7, 20, 21]
    # The list row drives the button when no id is given.
    records = obj.data.sprotile_blend_patches
    scene.sprotile_patch_list_index = next(i for i, r in enumerate(records) if r.patch_id == second_id)
    assert bpy.ops.mesh.sprotile_select_blend_patch() == {'FINISHED'} and selected(obj) == [20, 21]
    # Hidden faces are skipped and reported.
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    for index in (20, 21):
        bm.faces[index].hide_set(True)
    bm.faces[2].select_set(True)
    bmesh.update_edit_mesh(obj.data)
    assert selected(obj) == [2]
    assert bpy.ops.mesh.sprotile_select_blend_patch(patch_id=second_id) == {'CANCELLED'}
    assert selected(obj) == [2], 'an all-hidden row leaves the current selection alone'
    assert addon.blend_patch_overview(obj.data)[second_id][1] == 2
    assert bpy.ops.mesh.sprotile_select_blend_patch(patch_id=999) == {'CANCELLED'}
    assert selected(obj) == [2], 'a stale row leaves the current selection alone'
    t.leave()
    before = [face.index for face in obj.data.polygons if face.select]
    assert bpy.ops.mesh.sprotile_select_blend_patch(patch_id=second_id) == {'CANCELLED'}
    assert obj.mode == 'OBJECT' and [face.index for face in obj.data.polygons if face.select] == before
    assert bpy.ops.mesh.sprotile_select_blend_patch(patch_id=999) == {'CANCELLED'}
    assert obj.mode == 'OBJECT' and [face.index for face in obj.data.polygons if face.select] == before
    return 'Select Faces enters Edit Mode, selects and extends patches, and leaves selection and mode on refusal.'


def test_select_visible_copy_when_first_hidden():
    obj, atlas, mat = setup()
    patch_id = apply(obj, atlas, [0], 'PLAIN').patch_id
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    original = bm.faces[0]
    duplicated = bmesh.ops.duplicate(bm, geom=[original])
    copy = next(item for item in duplicated['geom'] if isinstance(item, bmesh.types.BMFace))
    for vert in copy.verts:
        vert.co.x += 100
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    copy_index = copy.index
    original.hide_set(True)
    bm.faces[2].select_set(True)
    bmesh.update_edit_mesh(obj.data)
    assert bpy.ops.mesh.sprotile_select_blend_patch(patch_id=patch_id, frame=False) == {'FINISHED'}
    assert selected(obj) == [copy_index], 'the visible copy keeps the listed id and is selected'
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    layer = bm.faces.layers.int[addon.SHARED_PATCH_ID]
    assert bm.faces[copy_index][layer] == patch_id and bm.faces[0][layer] != patch_id
    return 'Select Faces keeps a visible copy under the listed id when the earlier copy is hidden.'


def test_join_path_onto_ordinary_blend_with_same_id():
    """Ctrl+J retains the receiver's record even when the incoming path uses its ID."""
    receiver, atlas, mat = setup()
    ordinary = apply(receiver, atlas, [0, 1], 'PLAIN')
    ordinary.name = 'Wall fade'
    ordinary_id = ordinary.patch_id
    t.leave()

    source = grid(mat, size=4)
    source.location.x = 20
    t.select_faces(source, [5, 6])
    assert bpy.ops.mesh.sprotile_path_selection(action='ADD') == {'FINISHED'}
    assert set(addon.path_groups(source.data).values()) == {ordinary_id}
    t.leave()
    receiver.select_set(True)
    bpy.context.view_layer.objects.active = receiver
    assert bpy.ops.object.join() == {'FINISHED'}
    bpy.context.view_layer.update()

    mesh = receiver.data
    rows = {mesh.sprotile_blend_patches[i].patch_id: i
            for i, shown in enumerate(addon.patch_list_visibility(mesh)) if shown}
    assert len(rows) == 2 and ordinary_id in rows, rows
    assert mesh.sprotile_blend_patches[rows[ordinary_id]].name == 'Wall fade'
    path_id, = set(rows) - {ordinary_id}
    for identifier, count in ((ordinary_id, 2), (path_id, 12)):
        bpy.context.scene.sprotile_patch_list_index = rows[identifier]
        assert bpy.ops.mesh.sprotile_select_blend_patch(frame=False) == {'FINISHED'}
        bm = bmesh.from_edit_mesh(mesh)
        faces = [face for face in bm.faces if face.select]
        assert len(faces) == count and all((f.calc_center_median().x > 10) == (identifier == path_id)
                                            for f in faces)
        assert addon.active_shared_patch(bpy.context).patch_id == identifier
    membership = bm.faces.layers.int[addon.SHARED_PATCH_ID]
    imported = {face[membership] for face in faces}
    assert ordinary_id not in imported and path_id in imported
    assert all(addon.patch_record(mesh, i) is not None for i in imported)
    return 'Joining a path preserves the ordinary blend and gives the incoming fill and borders editable records.'


def test_join_path_band_and_brushed_trail_with_same_id():
    """A band's mask and a trail's fill can be disjoint even when both use ID 1."""
    for keep_band in (True, False):
        band, atlas, mat = setup()
        controls = bpy.context.scene.sprotile_blend_defaults
        controls.path = True
        try:
            band_id = apply(band, atlas, [0, 1, 2, 6, 7, 8, 12, 13, 14], 'PLAIN').patch_id
        finally:
            controls.path = False
        t.leave()
        trail = grid(mat, size=4)
        trail.location.x = 20
        t.select_faces(trail, [5, 6])
        assert bpy.ops.mesh.sprotile_path_selection(action='ADD') == {'FINISHED'}
        assert set(addon.path_groups(trail.data).values()) == {band_id}
        t.leave()
        receiver = band if keep_band else trail
        title = 'Bridge crossing' if keep_band else 'Winding trail'
        addon.patch_record(receiver.data, band_id).name = title
        band.select_set(True)
        bpy.context.view_layer.objects.active = receiver
        assert bpy.ops.object.join() == {'FINISHED'}
        bpy.context.view_layer.update()

        mesh = receiver.data
        rows = {mesh.sprotile_blend_patches[i].patch_id: i
                for i, shown in enumerate(addon.patch_list_visibility(mesh)) if shown}
        assert len(rows) == 2 and band_id in rows, (keep_band, rows)
        assert mesh.sprotile_blend_patches[rows[band_id]].name == title
        for identifier, index in rows.items():
            is_band = (identifier == band_id) == keep_band
            bpy.context.scene.sprotile_patch_list_index = index
            assert bpy.ops.mesh.sprotile_select_blend_patch(frame=False) == {'FINISHED'}
            bm = bmesh.from_edit_mesh(mesh)
            centres = [receiver.matrix_world @ f.calc_center_median() for f in bm.faces if f.select]
            assert len(centres) == (9 if is_band else 12) and all((p.x < 10) == is_band for p in centres)
            active = addon.active_shared_patch(bpy.context)
            assert active.patch_id == identifier and active.path == is_band
        t.leave()
    return 'Joining a Path band and a Path Brush trail in either order keeps each row independently selectable.'


def test_overview_speed():
    obj, atlas, mat = setup()
    t.leave()
    big = grid(mat, 150)          # 22,500 faces
    apply(big, atlas, list(range(0, 300)), 'PLAIN')
    start = time.perf_counter()
    for _ in range(5):
        overview = addon.blend_patch_overview(big.data)
    edit_ms = (time.perf_counter() - start) / 5 * 1000
    t.leave()
    start = time.perf_counter()
    for _ in range(5):
        addon.blend_patch_overview(big.data)
    object_ms = (time.perf_counter() - start) / 5 * 1000
    assert list(overview.values())[0][0] == 300
    assert object_ms < 50 and edit_ms < 250, (edit_ms, object_ms)
    return f'22,500 faces: Edit Mode {edit_ms:.1f} ms, Object Mode {object_ms:.1f} ms per pass.'


def test_preset_name_from_blend():
    """Save This Blend offers the blend's own name once it has been renamed."""
    obj, atlas, mat = setup()
    patch = apply(obj, atlas, [0, 1], 'GRASS', 2, 3)
    recipe = addon.read_blend_recipe(bpy.context)
    assert addon.default_preset_name(bpy.context, recipe) == 'Grass Edge', 'unnamed blend: the style'
    patch = addon.active_shared_patch(bpy.context)
    patch.name = 'Grass at wall base'
    assert addon.default_preset_name(bpy.context, recipe) == 'Grass at wall base'
    bpy.context.scene.sprotile_preset_name = 'Kept name'
    patch.name = f'Patch {patch.patch_id}'
    assert addon.default_preset_name(bpy.context, recipe) == 'Kept name', 'default patch name: the library field'
    return 'Renamed blends offer their own name; otherwise the library name or the style.'


def test_draw_cache():
    """Sidebar redraws reuse the list counts and the Unreal check until Blender reports a change."""
    obj, atlas, mat = setup()
    apply(obj, atlas, [0, 1], 'PLAIN')
    for name in addon._CHANGE_HANDLERS:
        assert addon._sprotile_data_changed in getattr(bpy.app.handlers, name), name
    mesh = obj.data
    first = addon.draw_cached('overview', mesh, lambda: addon.blend_patch_overview(mesh))
    calls = []
    again = addon.draw_cached('overview', mesh, lambda: calls.append(1) or {})
    assert again is first and not calls, 'a redraw reuses the counts'
    apply(obj, atlas, [2, 3, 4], 'GRASS', 2, 3)
    bpy.context.view_layer.update()
    after = addon.draw_cached('overview', mesh, lambda: addon.blend_patch_overview(mesh))
    assert sorted(v[0] for v in after.values()) == [2, 3], ('Apply refreshes the list', after)
    # Undo and Redo clear it too, and an old entry expires even without a change.
    addon._draw_cache[('probe', 1, False)] = (0., 'stale')
    addon._sprotile_data_changed(None)
    assert not addon._draw_cache
    addon._draw_cache[('overview', mesh.as_pointer(), mesh.is_editmode)] = (time.monotonic() - 5, {})
    assert addon.draw_cached('overview', mesh, lambda: addon.blend_patch_overview(mesh)) == after
    t.leave()
    report = addon.draw_cached('unreal', mesh, lambda: addon.unreal_report(mesh))
    assert report is not None and addon.draw_cached('unreal', mesh, lambda: None) is report
    return 'Redraws reuse results; Apply (depsgraph update), Undo/Redo and a 2 s backstop refresh them.'


def test_icons_exist():
    """Every icon name in the add-on exists in this Blender; a missing one blanks a whole list row."""
    import re
    icons = set(bpy.types.UILayout.bl_rna.functions['label'].parameters['icon'].enum_items.keys())
    source = '\n'.join(path.read_text(encoding='utf-8') for path in sprotile_loader.source_files())
    used = set(re.findall(r"icon\s*=\s*['\"]([A-Z0-9_]+)['\"]", source))
    used |= set(addon.PATCH_STYLE_ICONS.values())
    missing = sorted(name for name in used if name not in icons)
    assert not missing and len(used) > 20, missing
    return f'{len(used)} icon names exist.'


results = []
for test in (test_overview_and_list, test_select_faces, test_select_visible_copy_when_first_hidden,
             test_join_path_onto_ordinary_blend_with_same_id, test_join_path_band_and_brushed_trail_with_same_id,
             test_overview_speed, test_preset_name_from_blend,
             test_draw_cache, test_icons_exist):
    try:
        detail = test()
    except Exception:
        traceback.print_exc()
        results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
    else:
        results.append(dict(name=test.__name__, passed=True, detail=detail))
        print('PASS', test.__name__, detail)
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
(t.HERE/'blend_list_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
t.leave(); addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
