"""Sprotile 5.15.2: the fixes from the 9 Nov 2026 review of 5.15.1 (docs/development/SPROTILE-5.15.1-REVIEW-2026-11-09.md).

Each test reproduces one finding; on 5.15.1 every one of them fails.
"""
import json
import sys
import tempfile
import traceback
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
from mathutils import Matrix, Vector

# Grid helpers from the Paint B / Path brush suite, without running that suite.
pp = type(sys)('paint_and_path_helpers')
pp.__dict__['__file__'] = str(Path(__file__).with_name('test_paint_and_path.py'))
_source = Path(pp.__file__).read_text(encoding='utf-8')
exec(compile(_source[:_source.index('results = []')], 'test_paint_and_path', 'exec'), pp.__dict__)


def face_material(obj, index):
    return obj.material_slots[obj.data.polygons[index].material_index].material


def separate_blend(faces=(0, 1)):
    obj, bm, atlas, mat = t.setup()
    bpy.context.scene.sprotile_blend_material_mode = 'SEPARATE'
    t.select_faces(obj, list(faces))
    assert addon.apply_texture_blend(bpy.context)
    t.leave()
    return obj, atlas, mat


# --- H1: a copied material shares the history key ------------------------------------------------------------

def test_copied_material_is_not_restored():
    obj, atlas, mat = separate_blend()
    copy = mat.copy()
    assert copy.get(addon.HISTORY_KEY_PROPERTY) == mat.get(addon.HISTORY_KEY_PROPERTY), 'Blender copies the key'
    obj.data.materials.append(copy)
    obj.material_slots[0].material = copy          # the copy takes the original's slot ...
    obj.material_slots[len(obj.material_slots) - 1].material = mat   # ... and the original moves to the end
    t.select_faces(obj, [0, 1])
    assert bpy.ops.mesh.sprotile_remove_blend() == {'FINISHED'}
    t.leave()
    assert face_material(obj, 0) == mat and face_material(obj, 1) == mat, face_material(obj, 0).name


def test_copy_with_its_own_blend_gets_its_own_key():
    obj, atlas, mat = separate_blend()
    copy = mat.copy()
    obj.data.materials.append(copy)
    slot = len(obj.material_slots) - 1
    t.select_faces(obj, [2, 3])
    bm = bmesh.from_edit_mesh(obj.data)
    for face in bm.faces:
        if face.index in (2, 3):
            face.material_index = slot
    bmesh.update_edit_mesh(obj.data)
    assert addon.apply_texture_blend(bpy.context)   # a Separate blend over the copy
    t.leave()
    assert copy.get(addon.HISTORY_KEY_PROPERTY) != mat.get(addon.HISTORY_KEY_PROPERTY)
    t.select_faces(obj, [0, 1, 2, 3])
    assert bpy.ops.mesh.sprotile_remove_blend() == {'FINISHED'}
    t.leave()
    assert [face_material(obj, i) for i in range(4)] == [mat, mat, copy, copy]


def test_history_owner_survives_join():
    obj, atlas, mat = separate_blend()
    copy = mat.copy()
    other = bpy.data.objects.new('Other', bpy.data.meshes.new('Other'))
    bpy.context.collection.objects.link(other)
    other.data.from_pydata([(5, 0, 0), (6, 0, 0), (6, 1, 0)], [], [(0, 1, 2)])
    other.data.materials.append(copy)
    bpy.ops.object.select_all(action='DESELECT')
    other.select_set(True); obj.select_set(True)
    bpy.context.view_layer.objects.active = other    # the receiver lacks obj's owner record
    assert bpy.ops.object.join() == {'FINISHED'}
    joined = bpy.context.view_layer.objects.active
    blended = [p.index for p in joined.data.polygons
               if joined.material_slots[p.material_index].material.get('sprotile_blend_material')]
    t.select_faces(joined, blended)
    assert bpy.ops.mesh.sprotile_remove_blend() == {'FINISHED'}
    t.leave()
    assert all(face_material(joined, i) == mat for i in blended), [face_material(joined, i).name for i in blended]


# --- H2 / M1 / M2: the Path brush ---------------------------------------------------------------------------------

def test_failed_path_changes_nothing():
    obj, atlas = pp.setup(wall=False)
    before = pp.render_uvs(obj)
    pp.select_faces(obj, [5, 6])
    real = addon.apply_shared_texture_blend

    def failing(*args, **kwargs):
        raise ValueError('injected failure')
    with mock.patch.object(addon, 'apply_shared_texture_blend', failing):
        assert bpy.ops.mesh.sprotile_path_selection(action='ADD') == {'CANCELLED'}
    assert addon.apply_shared_texture_blend is real
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    assert paint is None or not any(f[paint] for f in bm.faces), 'no path markers after a failure'
    assert patch is None or not any(f[patch] for f in bm.faces)
    assert pp.render_uvs(obj) == before


def test_unusable_faces_are_left_out():
    obj, atlas = pp.setup(wall=False)
    plain = bpy.data.materials.new('No atlas')
    obj.data.materials.append(plain)
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.faces[9].material_index = len(obj.data.materials) - 1   # a material without the atlas
    bmesh.update_edit_mesh(obj.data)
    pp.select_faces(obj, [5, 9])
    assert bpy.ops.mesh.sprotile_path_selection(action='ADD') == {'FINISHED'}
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    assert bm.faces[5][paint] == addon.PAINTED and not bm.faces[9][paint] and not bm.faces[9][patch]


def test_zero_area_border_face_is_skipped():
    obj, atlas = pp.setup(wall=False)
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    target = bm.faces[5]   # touches face 0 at a corner
    # Squash face 5 onto its first edge: zero area, and Existing UVs and Unfold both fail on it.
    a, b = target.verts[0].co.copy(), target.verts[1].co.copy()
    target.verts[2].co, target.verts[3].co = b, a
    bmesh.update_edit_mesh(obj.data)
    pp.select_faces(obj, [0])
    assert bpy.ops.mesh.sprotile_path_selection(action='ADD') == {'FINISHED'}
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    assert bm.faces[0][paint] == addon.PAINTED
    for face in bm.faces:
        if face.calc_area() <= 1e-10:
            assert not face[patch] and not face[paint], f'collapsed face {face.index} was blended'


def test_new_vertices_blend_as_transitions():
    obj, atlas = pp.setup(wall=False)
    bm = bmesh.from_edit_mesh(obj.data)
    v = [bm.verts.new(co) for co in ((10, 0, 0), (11, 0, 0), (12, 0, 0), (12, 1, 0), (11, 1, 0), (10, 1, 0))]
    first = bm.faces.new((v[0], v[1], v[4], v[5]))
    second = bm.faces.new((v[1], v[2], v[3], v[4]))
    uv = bm.loops.layers.uv['Original UVs']
    for face in (first, second):
        for loop, corner in zip(face.loops, [(.002, .002), (.248, .002), (.248, .998), (.002, .998)]):
            loop[uv].uv = corner
    bmesh.update_edit_mesh(obj.data)
    assert [vert.index for vert in v] == [-1] * 6, 'new BMVerts are unnumbered until index_update'
    for face in bm.faces:
        face.select_set(False)
    first.select_set(True)
    assert bpy.ops.mesh.sprotile_path_selection(action='ADD') == {'FINISHED'}
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    neighbour = next(f for f in bm.faces if f[paint] == addon.BORDER and len({vert.co.x for vert in f.verts} & {11.0, 12.0}) == 2)
    record = next(r for r in obj.data.sprotile_blend_patches if r.patch_id == neighbour[patch])
    assert record.direction == 'ANGLE', record.direction


def test_two_new_paths_are_two_rows():
    obj, atlas = pp.setup(wall=False)
    bm = bmesh.from_edit_mesh(obj.data)
    uv = bm.loops.layers.uv['Original UVs']
    made = []
    for x in (20, 30):
        verts = [bm.verts.new(co) for co in ((x, 0, 0), (x + 1, 0, 0), (x + 1, 1, 0), (x, 1, 0))]
        face = bm.faces.new(verts)
        for loop, corner in zip(face.loops, [(.002, .002), (.248, .002), (.248, .998), (.002, .998)]):
            loop[uv].uv = corner
        made.append(face)
    bmesh.update_edit_mesh(obj.data)
    for face in bm.faces:
        face.select_set(face in made)
    assert bpy.ops.mesh.sprotile_path_selection(action='ADD') == {'FINISHED'}
    assert len(set(addon.path_groups(obj.data).values())) == 2


def test_disconnected_faces_in_one_action_are_two_paths():
    pp.N = 7   # a 7 x 7 ground, so the two corners' edges don't touch
    try:
        obj, atlas = pp.setup(wall=False)
    finally:
        pp.N = 4
    far = 7 * 7 - 1
    pp.select_faces(obj, [0, far])
    assert bpy.ops.mesh.sprotile_path_selection(action='ADD') == {'FINISHED'}
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    assert bm.faces[0][patch] != bm.faces[far][patch], 'each separate fill is its own patch'
    groups = addon.path_groups(obj.data)
    assert len(set(groups.values())) == 2, groups
    lead = groups[bm.faces[0][patch]]
    index = next(i for i, r in enumerate(obj.data.sprotile_blend_patches) if r.patch_id == lead)
    bpy.context.scene.sprotile_patch_list_index = index
    assert bpy.ops.mesh.sprotile_select_blend_patch(frame=False) == {'FINISHED'}
    bm = bmesh.from_edit_mesh(obj.data)
    selected = {f.index for f in bm.faces if f.select}
    assert 0 in selected and far not in selected, selected


def test_editable_hit_respects_occluders():
    from mathutils.bvhtree import BVHTree
    ground = BVHTree.FromPolygons([(-5, -5, 0), (5, -5, 0), (5, 5, 0), (-5, 5, 0)], [(0, 1, 2, 3)])

    class Wall:
        def __init__(self, height):
            self.height = height

        def distance(self, origin, direction):
            return (origin.z - self.height) / -direction.z if direction.z < 0 else None
    origin, down = Vector((0, 0, 10)), Vector((0, 0, -1))
    assert addon.editable_hit(ground, Matrix.Identity(4), [], origin, down) == 0
    assert addon.editable_hit(ground, Matrix.Identity(4), [Wall(5)], origin, down) is None, 'something is in front'
    assert addon.editable_hit(ground, Matrix.Identity(4), [Wall(-1)], origin, down) == 0, 'behind the ground'


# --- H3 / M3: Paint B -------------------------------------------------------------------------------------------

def test_paint_b_refusal_changes_nothing():
    obj, atlas = pp.setup(wall=False)
    # Face 0 gets its own copy of the atlas material, blended with Painted Alpha, whose alpha stage is then edited.
    other = obj.data.materials[0].copy()
    obj.data.materials.append(other)
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.faces[0].material_index = len(obj.data.materials) - 1
    bmesh.update_edit_mesh(obj.data)
    pp.select_faces(obj, [0])
    bpy.context.scene.sprotile_blend_defaults.alpha_shaping = True
    assert bpy.ops.mesh.sprotile_apply_blend() == {'FINISHED'}
    bpy.context.scene.sprotile_blend_defaults.alpha_shaping = False
    t.leave()
    edited = obj.material_slots[obj.data.polygons[0].material_index].material
    addon.shared_nodes(edited)['alpha_result'].operation = 'MULTIPLY'   # a hand-edited alpha stage
    pp.select_faces(obj, [0, 5, 6])
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'CANCELLED'}
    bm, patch, flags, factor, stored, paint = pp.path_state(obj)
    assert not bm.faces[5][patch] and not bm.faces[6][patch], 'no paint area after a refusal'


def test_paint_b_only_prepares_the_active_object():
    first, atlas = pp.setup(wall=False)
    second = pp.grid(first.data.materials[0], wall=False)
    second.location.x = 20
    t.leave()
    bpy.ops.object.select_all(action='DESELECT')
    first.select_set(True); second.select_set(True)
    bpy.context.view_layer.objects.active = first
    bpy.ops.object.mode_set(mode='EDIT')
    for obj, faces in ((first, [5, 6]), (second, [1, 2])):
        bm = bmesh.from_edit_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        for face in bm.faces:
            face.select_set(face.index in faces)
        bmesh.update_edit_mesh(obj.data)
    assert bpy.ops.mesh.sprotile_paint_alpha() == {'FINISHED'}
    t.leave()
    ids = lambda o: [v.value for v in o.data.attributes[addon.SHARED_PATCH_ID].data] \
        if o.data.attributes.get(addon.SHARED_PATCH_ID) else []
    assert any(ids(first)) and not any(ids(second)), 'only the active object gets a paint area'


# --- M4 / M5 / M6: Soften B ----------------------------------------------------------------------------------------

def overlay_setup():
    obj, bm, atlas, mat = t.setup()
    scene = bpy.context.scene
    scene.sprotile_rectangle_corner_mode = 'AUTO'
    scene.sprotile_blend_defaults.opacity = 100
    t.capture(atlas, 0, 1)
    return obj, atlas


def soften():
    assert bpy.ops.mesh.sprotile_make_overlay(shape='ROUND', softness=.4, coverage=.9, scale='2') == {'FINISHED'}
    return bpy.context.scene.sprotile_blend_b.image


def test_packed_overlay_gets_its_png_after_saving():
    obj, atlas = overlay_setup()
    image = soften()
    assert image.packed_file is not None and not image.filepath_raw
    folder = Path(tempfile.mkdtemp(prefix='sprotile-review-'))
    t.leave()
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'lab.blend'))
    t.capture(atlas, 0, 1)
    again = soften()
    assert again == image and image.packed_file is None
    assert image.filepath_raw.startswith('//' + addon.OVERLAY_FOLDER + '/')
    assert Path(bpy.path.abspath(image.filepath_raw)).exists()


def test_changed_atlas_pixels_make_a_new_overlay():
    obj, atlas = overlay_setup()
    old = soften()
    pixels = list(atlas.pixels)
    for y in range(64):
        for x in range(64, 128):
            pixels[4 * (y * 256 + x):4 * (y * 256 + x) + 3] = (.9, .9, .9)   # tile 1 turns white
    atlas.pixels.foreach_set(pixels)
    t.capture(atlas, 0, 1)
    new = soften()
    assert new != old
    centre = list(new.pixels[4 * (64 * 128 + 64):4 * (64 * 128 + 64) + 4])
    assert centre[0] > .8 and centre[1] > .8, centre


def test_renamed_atlas_does_not_soften_twice():
    obj, atlas = overlay_setup()
    first = soften()
    assert tuple(first.size) == (128, 128)
    atlas.name = 'Renamed atlas'
    second = soften()     # B is the overlay now: Soften B starts again from the atlas tile
    assert tuple(second.size) == (128, 128), tuple(second.size)
    assert second == first, 'same tile, same settings: the same overlay'


# --- L1 and the release check ----------------------------------------------------------------------------------

def test_presets_keep_shared_and_separate_apart():
    obj, bm, atlas, mat = t.setup()
    scene = bpy.context.scene
    recipe = dict(a=addon.tile_as_sample(addon.validated_blend_tile(scene.sprotile_blend_a)),
                  b=addon.tile_as_sample(addon.validated_blend_tile(scene.sprotile_blend_b)),
                  settings=addon.validated_blend_settings(scene.sprotile_blend_defaults), mode='SHARED')
    before = len(scene.sprotile_blend_presets)
    assert addon.ensure_preset_for_recipe(scene, recipe, 'Shared one')
    assert addon.ensure_preset_for_recipe(scene, dict(recipe), 'Shared again') is None
    assert addon.ensure_preset_for_recipe(scene, dict(recipe, mode='SEPARATE'), 'Separate one')
    assert len(scene.sprotile_blend_presets) == before + 2


def test_release_inputs_hash_covers_tests_notes_and_manifest():
    import sprotile_loader
    root = Path(tempfile.mkdtemp(prefix='sprotile-hash-'))
    (root/'tests').mkdir(); (root/'docs').mkdir()
    (root/'tests'/'test_a.py').write_text('x = 1')
    (root/'docs'/'Sprotile-9.9.9-Notes.txt').write_text('notes')
    manifest = root/'sprotile'/'blender_manifest.toml'
    manifest.parent.mkdir()
    manifest.write_text('version = "9.9.9"')
    first = sprotile_loader.release_inputs_hash(root)
    (root/'docs'/'Sprotile-9.9.9-Notes.txt').write_text('notes, edited')
    assert sprotile_loader.release_inputs_hash(root) != first
    (root/'docs'/'Sprotile-9.9.9-Notes.txt').write_text('notes')
    assert sprotile_loader.release_inputs_hash(root) == first
    (root/'tests'/'test_a.py').write_text('x = 2')
    assert sprotile_loader.release_inputs_hash(root) != first
    (root/'tests'/'test_a.py').write_text('x = 1')
    assert sprotile_loader.release_inputs_hash(root) == first
    manifest.write_text('version = "9.9.10"')
    assert sprotile_loader.release_inputs_hash(root) != first


results = []
for test in (test_copied_material_is_not_restored, test_copy_with_its_own_blend_gets_its_own_key,
             test_history_owner_survives_join, test_failed_path_changes_nothing, test_unusable_faces_are_left_out,
             test_zero_area_border_face_is_skipped, test_new_vertices_blend_as_transitions, test_two_new_paths_are_two_rows,
             test_disconnected_faces_in_one_action_are_two_paths, test_editable_hit_respects_occluders,
             test_paint_b_refusal_changes_nothing, test_paint_b_only_prepares_the_active_object,
             test_packed_overlay_gets_its_png_after_saving, test_changed_atlas_pixels_make_a_new_overlay,
             test_renamed_atlas_does_not_soften_twice, test_presets_keep_shared_and_separate_apart,
             test_release_inputs_hash_covers_tests_notes_and_manifest):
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
Path(__file__).with_name('review_5152_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
