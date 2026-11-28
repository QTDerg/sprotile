"""Tiles: Per Face. A and B fill every face while the transition still runs across the whole patch."""
import json
import sys
import traceback
from pathlib import Path
from unittest.mock import patch as mock_patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t

addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
ATLAS_W, TILE, INSET = 256, 64, .25


def strip(mat, count=4, rows=1, name='Strip', triangulate=False):
    """count x rows quads of 2 x 2 m, every face mapped to tile 0 like Map Per Face."""
    mesh = bpy.data.meshes.new(name)
    verts = [(2.*i, 2.*j, 0) for j in range(rows + 1) for i in range(count + 1)]
    faces = []
    for j in range(rows):
        for i in range(count):
            a, b, c, d = j*(count+1)+i, j*(count+1)+i+1, (j+1)*(count+1)+i+1, (j+1)*(count+1)+i
            faces += [(a, b, c), (a, c, d)] if triangulate else [(a, b, c, d)]
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(name, mesh); bpy.context.collection.objects.link(obj)
    mesh.materials.append(mat)
    uv = mesh.uv_layers.new(name='Original UVs')
    for poly in mesh.polygons:   # each face covers its own tile corners
        xs = [mesh.vertices[mesh.loops[i].vertex_index].co.x for i in poly.loop_indices]
        ys = [mesh.vertices[mesh.loops[i].vertex_index].co.y for i in poly.loop_indices]
        for index in poly.loop_indices:
            co = mesh.vertices[mesh.loops[index].vertex_index].co
            uv.data[index].uv = (.02 + .2*(co.x - min(xs))/2, .1 + .8*(co.y - min(ys))/2)
    tint = mesh.color_attributes.new(name='Tint', type='FLOAT_COLOR', domain='CORNER')
    for entry in tint.data:
        entry.color = (.5, .5, .5, 1)
    return obj


def setup(**kwargs):
    old, _bm, atlas, mat = t.setup()
    t.leave()
    bpy.data.objects.remove(old)
    obj = strip(mat, **kwargs)
    scene = bpy.context.scene
    scene.sprotile_patch_projection = 'SURFACE'
    scene.sprotile_patch_fit = 'FILL'
    scene.sprotile_rectangle_corner_mode = 'AUTO'
    scene.sprotile_blend_material_mode = 'SHARED'
    return obj, atlas, mat


def apply(obj, atlas, faces=None, tiles='FACE', style='PLAIN', path=False, a=0, b=1, direction='LEFT_RIGHT',
          width=1., position=.5, mode='SHARED'):
    scene = bpy.context.scene
    t.capture(atlas, a, b)
    c = scene.sprotile_blend_defaults
    c.edge_style = style; c.path = path; c.path_width = .4; c.width = width; c.position = position
    c.direction = direction; c.smooth = True; c.edge_height = .1; c.edge_frequency = 6; c.tiles = tiles
    scene.sprotile_blend_material_mode = mode
    t.select_faces(obj, faces if faces is not None else list(range(len(obj.data.polygons))))
    scene.sprotile_blend_settings_source = 'NEW'
    assert addon.apply_texture_blend(bpy.context)
    return addon.active_shared_patch(bpy.context)


def tile_bounds(col):
    """The captured tile's UV rectangle (u0, v0, u1, v1), inset included."""
    return ((col*TILE + INSET)/ATLAS_W, INSET/TILE, ((col+1)*TILE - INSET)/ATLAS_W, (TILE - INSET)/TILE)


def layer_values(obj, name):
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    layer = t.blend_layer(bm, name)
    return [[tuple(addon.corner_uv(loop, layer)) for loop in face.loops] for face in bm.faces]


def close(first, second, tolerance=2e-6):
    return all(abs(x - y) <= tolerance for a, b in zip(first, second) for x, y in zip(a, b))


def test_each_face_gets_the_whole_tile():
    obj, atlas, mat = setup()
    patch = apply(obj, atlas)
    assert patch.tiles == 'FACE'
    for slot, col in (('A', 0), ('B', 1)):
        u0, v0, u1, v1 = tile_bounds(col)
        for face in layer_values(obj, t.BLEND_ROLES[0 if slot == 'A' else 1]):
            us, vs = [uv[0] for uv in face], [uv[1] for uv in face]
            assert abs(min(us) - u0) < 2e-6 and abs(max(us) - u1) < 2e-6, (slot, us)
            assert abs(min(vs) - v0) < 2e-6 and abs(max(vs) - v1) < 2e-6, (slot, vs)
    # The transition still runs across the whole patch: Factor U climbs face by face, 0-25%, 25-50% ...
    factors = layer_values(obj, addon.SHARED_FACTOR_UV)
    lows = sorted(min(uv[0] for uv in face) for face in factors)
    highs = sorted(max(uv[0] for uv in face) for face in factors)
    assert all(abs(h - l2) < 1e-6 for h, l2 in zip(highs, lows[1:])), (lows, highs)
    assert abs(lows[0]) < 1e-6 and abs(highs[-1] - 1) < 1e-6
    bm = bmesh.from_edit_mesh(obj.data); flags = bm.faces.layers.int.get(addon.SHARED_PATCH_FLAGS)
    assert all(face[flags] & addon.TILE_FACE_FLAG for face in bm.faces)
    # Factor (and so Unreal's look of the transition) is identical to a Stretch blend; only A and B differ.
    stretched = factors
    patch.tiles = 'PATCH'
    assert layer_values(obj, addon.SHARED_FACTOR_UV) == stretched
    return 'Every face fills tiles A and B; Factor U runs 0-1 across the four faces exactly as with Stretch.'


def test_triangles_share_their_cell():
    obj, atlas, mat = setup(triangulate=True)
    apply(obj, atlas)
    a_values = layer_values(obj, t.BLEND_ROLES[0])
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    a = t.blend_layer(bm, 'A')
    u0, v0, u1, v1 = tile_bounds(0)
    for cell in range(4):
        first, second = bm.faces[2*cell], bm.faces[2*cell + 1]
        corners = {}
        for face in (first, second):
            for loop in face.loops:
                uv = tuple(loop[a].uv)
                assert corners.setdefault(loop.vert.index, uv) == uv, 'the two halves of a cell meet without a seam'
        us, vs = [uv[0] for uv in corners.values()], [uv[1] for uv in corners.values()]
        assert abs(min(us) - u0) < 2e-6 and abs(max(us) - u1) < 2e-6 and abs(max(vs) - v1) < 2e-6
    return 'A triangulated strip shows one whole tile per square cell, half per triangle, with no seam on the diagonal.'


def test_live_switch_and_object_mode():
    obj, atlas, mat = setup()
    patch = apply(obj, atlas)
    per_face = layer_values(obj, t.BLEND_ROLES[0]), layer_values(obj, t.BLEND_ROLES[1])
    patch.tiles = 'PATCH'
    stretched = layer_values(obj, t.BLEND_ROLES[0])
    u0, v0, u1, v1 = tile_bounds(0)
    all_u = [uv[0] for face in stretched for uv in face]
    assert abs(min(all_u) - u0) < 2e-6 and abs(max(all_u) - u1) < 2e-6
    widths = [max(uv[0] for uv in face) - min(uv[0] for uv in face) for face in stretched]
    assert all(abs(w - (u1 - u0)/4) < 2e-6 for w in widths), widths
    bm = bmesh.from_edit_mesh(obj.data); flags = bm.faces.layers.int.get(addon.SHARED_PATCH_FLAGS)
    assert not any(face[flags] & addon.TILE_FACE_FLAG for face in bm.faces)
    patch.tiles = 'FACE'
    assert close([uv for f in layer_values(obj, t.BLEND_ROLES[0]) for uv in f], [uv for f in per_face[0] for uv in f])
    assert close([uv for f in layer_values(obj, t.BLEND_ROLES[1]) for uv in f], [uv for f in per_face[1] for uv in f])
    # Object Mode switches through a temporary BMesh.
    t.leave()
    record = obj.data.sprotile_blend_patches[0]
    record.tiles = 'PATCH'
    assert record.tiles == 'PATCH'
    uv = obj.data.uv_layers[addon.render_uv_name(obj.data)]
    xs = [uv.data[i].uv.x for i in obj.data.polygons[0].loop_indices]
    assert abs(max(xs) - min(xs) - (u1 - u0)/4) < 2e-6
    record.tiles = 'FACE'
    xs = [uv.data[i].uv.x for i in obj.data.polygons[0].loop_indices]
    assert abs(max(xs) - min(xs) - (u1 - u0)) < 2e-6
    return 'Per Face and Stretch switch live and back exactly, in Edit and Object Mode.'


def test_keep_proportions_to_per_face():
    """A Keep Proportions blend uses part of its tile; switching it to Per Face fills every face's whole tile."""
    obj, atlas, mat = setup()
    bpy.context.scene.sprotile_patch_fit = 'KEEP_SHAPE'
    patch = apply(obj, atlas, tiles='PATCH')
    u0, v0, u1, v1 = tile_bounds(0)
    cropped = [uv for face in layer_values(obj, t.BLEND_ROLES[0]) for uv in face]
    assert max(uv[1] for uv in cropped) - min(uv[1] for uv in cropped) < (v1 - v0) / 2, 'the 8 x 2 m strip uses a band of the tile'
    patch.tiles = 'FACE'
    for slot, col in ((0, 0), (1, 1)):
        bu0, bv0, bu1, bv1 = tile_bounds(col)
        for face in layer_values(obj, t.BLEND_ROLES[slot]):
            us, vs = [uv[0] for uv in face], [uv[1] for uv in face]
            assert abs(min(us) - bu0) < 2e-6 and abs(max(us) - bu1) < 2e-6, (slot, us)
            assert abs(min(vs) - bv0) < 2e-6 and abs(max(vs) - bv1) < 2e-6, (slot, vs)
    return 'A Keep Proportions crop grows back to the whole tile when the blend switches to Per Face.'


def test_turn_textures_per_face():
    obj, atlas, mat = setup()
    apply(obj, atlas)
    before = layer_values(obj, t.BLEND_ROLES[0])
    t.select_faces(obj, [0])
    assert addon.turn_blend_patches(bpy.context, 'A', 'CW') == 1
    turned = layer_values(obj, t.BLEND_ROLES[0])
    assert turned != before
    u0, v0, u1, v1 = tile_bounds(0)
    for face in turned:   # still the whole tile on every face, just turned
        us = [uv[0] for uv in face]
        assert abs(min(us) - u0) < 2e-6 and abs(max(us) - u1) < 2e-6
    assert all(close(face, turned[0]) for face in turned), 'every face turns the same way'
    for _ in range(3):
        addon.turn_blend_patches(bpy.context, 'A', 'CW')
    assert close([uv for f in layer_values(obj, t.BLEND_ROLES[0]) for uv in f], [uv for f in before for uv in f])
    return 'Turn Textures turns the tile on every face of a Per Face patch, and four turns restore it.'


def test_copy_presets_find_and_preview():
    obj, atlas, mat = setup(count=6, rows=2)
    pixels = np.empty(256*64*4, np.float32); atlas.pixels.foreach_get(pixels)
    pixels = pixels.reshape(64, 256, 4)
    pixels[:, :64, 0] = np.linspace(0, 1, 64)                  # tile A gets a ramp, so a repeat shows in the preview
    atlas.pixels.foreach_set(pixels.ravel()); atlas.update()
    per_face = list(range(0, 3)) + list(range(6, 9))
    apply(obj, atlas, per_face)
    stretched = list(range(3, 6)) + list(range(9, 12))
    apply(obj, atlas, stretched, tiles='PATCH')
    t.select_faces(obj, [0])
    recipe = addon.read_blend_recipe(bpy.context)
    assert recipe['settings']['tiles'] == 'FACE'
    t.select_faces(obj, [3])
    other = addon.read_blend_recipe(bpy.context)
    assert other['settings']['tiles'] == 'PATCH' and not addon.recipes_match(recipe, other)
    scene = bpy.context.scene
    t.select_faces(obj, [0])
    scene.sprotile_preset_name = 'Per face'
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE') == {'FINISHED'}
    preset = scene.sprotile_blend_presets[-1]
    assert preset.settings.tiles == 'FACE'
    addon.refresh_preset_preview(scene, preset)
    face_preview = preset.preview_data
    preset.settings.tiles = 'PATCH'
    addon.refresh_preset_preview(scene, preset)
    assert preset.preview_data != face_preview, 'the preview repeats the tiles 2 x 2'
    preset.settings.tiles = 'FACE'
    scene.sprotile_preset_index = len(scene.sprotile_blend_presets) - 1
    t.select_faces(obj, [])
    assert bpy.ops.mesh.sprotile_find_preset() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(obj.data)
    assert sorted(f.index for f in bm.faces if f.select) == per_face
    # The pipette carries Per Face into New Blend, and applying it elsewhere repeats the tiles again.
    t.select_faces(obj, [7])
    scene.sprotile_blend_defaults.tiles = 'PATCH'
    addon.copy_blend_to_scene(bpy.context)
    assert scene.sprotile_blend_defaults.tiles == 'FACE'
    t.select_faces(obj, stretched)
    scene.sprotile_blend_settings_source = 'NEW'
    assert addon.apply_texture_blend(bpy.context) and addon.active_shared_patch(bpy.context).tiles == 'FACE'
    t.select_faces(obj, [4])
    assert addon.recipes_match(addon.read_blend_recipe(bpy.context), recipe)
    return 'Copy, presets (with a 2 x 2 preview), Find Uses and the pipette keep Per Face apart from Stretch.'


def test_separate_material_and_overlay():
    obj, atlas, mat = setup(count=4, rows=2)
    apply(obj, atlas, [0, 1, 2, 3], mode='SEPARATE')
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    material = obj.material_slots[bm.faces[0].material_index].material
    assert material.sprotile_blend_controls.tiles == 'FACE'
    t.select_faces(obj, [1])
    assert addon.read_blend_recipe(bpy.context)['settings']['tiles'] == 'FACE'
    assert addon.turn_blend_patches(bpy.context, 'B', 'FLIP_U') == 1
    t.select_faces(obj, [1])
    assert addon.read_blend_recipe(bpy.context)['settings']['tiles'] == 'FACE'
    # An overlay per face: the overlay index survives the extra flag bit.
    bpy.context.scene.sprotile_blend_material_mode = 'SHARED'
    patch = apply(obj, atlas, [4, 5, 6, 7], style='OVERLAY', b=2)
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    flags = bm.faces.layers.int.get(addon.SHARED_PATCH_FLAGS)
    assert bm.faces[4][flags] & addon.TILE_FACE_FLAG and bm.faces[4][flags] & addon.OVERLAY_FLAG
    t.select_faces(obj, [5])
    recipe = addon.read_blend_recipe(bpy.context)
    assert recipe['settings']['edge_style'] == 'OVERLAY' and recipe['settings']['tiles'] == 'FACE'
    return 'Separate Material blends and overlays repeat per face, copy and turn.'


def test_path_grass_per_face_matches_stretch_factor():
    obj, atlas, mat = setup(count=4, rows=2)
    apply(obj, atlas, [0, 1, 2, 3], style='GRASS', path=True, direction='BOTTOM_TOP', width=.1, tiles='PATCH')
    factor = layer_values(obj, addon.SHARED_FACTOR_UV)[:4]
    edge = layer_values(obj, addon.SHARED_EDGE_UV)[:4]
    t.select_faces(obj, [0, 1, 2, 3])
    patch = addon.active_shared_patch(bpy.context)
    patch.tiles = 'FACE'
    assert layer_values(obj, addon.SHARED_FACTOR_UV)[:4] == factor and layer_values(obj, addon.SHARED_EDGE_UV)[:4] == edge
    assert patch.path and patch.edge_style == 'GRASS' and patch.tiles == 'FACE'
    patch.edge_style = 'PLAIN'
    assert patch.tiles == 'FACE', 'changing the edge keeps Per Face'
    patch.position = .3
    assert patch.tiles == 'FACE'
    return 'Paths and grass edges keep the same Factor and Edge maps with Per Face; other edits keep the flag.'


def test_refusals():
    obj, atlas, mat = setup()
    patch = apply(obj, atlas)
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    a = t.blend_layer(bm, 'A')
    bm.faces[2].loops[0][a].uv.x += .01                       # hand-edit one corner
    bmesh.update_edit_mesh(obj.data)
    before = layer_values(obj, t.BLEND_ROLES[0])
    patch.tiles = 'PATCH'                                      # Blender prints the refusal and keeps the value
    assert patch.tiles == 'FACE' and layer_values(obj, t.BLEND_ROLES[0]) == before
    try:
        addon.per_face_coordinates([[(0., 0.), (1., 0.), (2., 0.)]])
    except ValueError:
        pass
    else:
        raise AssertionError('a sliver face has no tile to fill')
    other = t.image(); other.name = 'Second overlay source'
    with mock_patch.object(addon, 'OVERLAY_INDEX_LIMIT', 1):
        apply(obj, atlas, [0], style='OVERLAY', b=2)
        try:
            scene = bpy.context.scene
            scene.sprotile_active_col = 3; addon.capture_blend_tile(scene, 'B', other)
            t.select_faces(obj, [1]); scene.sprotile_blend_settings_source = 'NEW'
            addon.apply_texture_blend(bpy.context)
        except ValueError as error:
            assert 'overlay images' in str(error)
        else:
            raise AssertionError('the overlay bank limit must refuse')
    settings = addon.validated_blend_settings(bpy.context.scene.sprotile_blend_defaults)
    settings['tiles'] = 'ROWS'
    try:
        addon.validate_blend_settings(settings)
    except ValueError:
        pass
    else:
        raise AssertionError('an unknown layout must be refused')
    return 'Hand-edited patches, sliver faces, a full overlay bank and unknown layouts are refused with nothing changed.'


if __name__ == '__main__':
    results = []
    for test in (test_each_face_gets_the_whole_tile, test_triangles_share_their_cell, test_live_switch_and_object_mode,
                 test_keep_proportions_to_per_face, test_turn_textures_per_face, test_copy_presets_find_and_preview, test_separate_material_and_overlay,
                 test_path_grass_per_face_matches_stretch_factor, test_refusals):
        try:
            detail = test()
        except Exception:
            traceback.print_exc()
            results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
        else:
            results.append(dict(name=test.__name__, passed=True, detail=detail))
            print('PASS', test.__name__, detail)
    report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
    (t.HERE/'tiles_per_face_results.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    t.leave(); addon.unregister()
    if report['passed'] != report['total']:
        raise SystemExit(1)
