"""Path blends: B in a band through the patch with A on both sides (shared and separate materials)."""
import json
import sys
import traceback
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t

addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
SIZE = 6


def grid(mat, size=SIZE, name='Path grid'):
    mesh = bpy.data.meshes.new(name)
    verts = [(x, y, 0) for y in range(size + 1) for x in range(size + 1)]
    faces = [(j*(size+1)+i, j*(size+1)+i+1, (j+1)*(size+1)+i+1, (j+1)*(size+1)+i) for j in range(size) for i in range(size)]
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(name, mesh); bpy.context.collection.objects.link(obj)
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
    old, _bm, atlas, mat = t.setup()
    t.leave()
    bpy.data.objects.remove(old)
    obj = grid(mat)
    scene = bpy.context.scene
    scene.sprotile_patch_projection = 'SURFACE'
    scene.sprotile_rectangle_corner_mode = 'AUTO'
    scene.sprotile_blend_material_mode = 'SHARED'
    return obj, atlas, mat


def apply(obj, atlas, faces, style='PLAIN', path=True, path_width=.4, width=.1, position=.5,
          direction='LEFT_RIGHT', a=0, b=1, smooth=True):
    scene = bpy.context.scene
    t.capture(atlas, a, b)
    c = scene.sprotile_blend_defaults
    c.edge_style = style; c.path = path; c.path_width = path_width; c.width = width
    c.position = position; c.direction = direction; c.smooth = smooth
    c.edge_height = .12; c.edge_frequency = 4
    t.select_faces(obj, faces)
    scene.sprotile_blend_settings_source = 'NEW'
    assert addon.apply_texture_blend(bpy.context), style
    return addon.active_shared_patch(bpy.context)


def block(x0, y0, w, h):
    return [j*SIZE + i for j in range(y0, y0 + h) for i in range(x0, x0 + w)]


def loops(obj, faces):
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    layers = [t.blend_layer(bm, n) for n in ('MASK', addon.SHARED_FACTOR_UV, addon.SHARED_EDGE_UV)]
    return [(tuple(l[layers[0]].xy), tuple(l[layers[1]].uv), tuple(l[layers[2]].uv) if layers[2] else None)
            for f in faces for l in bm.faces[f].loops]


def evaluate(material, x, y, role='path_result'):
    """Run the shared path Math nodes on CPU for Factor (x, y), to prove the graph matches shader_factor."""
    nodes = addon.shared_nodes(material)
    axes = nodes['factor_axes']
    ops = dict(MODULO=lambda a, b: np.fmod(a, b), GREATER_THAN=lambda a, b: float(a > b), LESS_THAN=lambda a, b: float(a < b),
               MULTIPLY=lambda a, b: a*b, ADD=lambda a, b: a+b, SUBTRACT=lambda a, b: a-b, DIVIDE=lambda a, b: a/b if b else 0.,
               MAXIMUM=max, ABSOLUTE=lambda a, b: abs(a))
    def value(socket):
        if socket.node == axes:
            return {'X': x, 'Y': y}[socket.name]
        node = socket.node
        def arg(i):
            sock = node.inputs[i]
            return value(sock.links[0].from_socket) if sock.is_linked else sock.default_value
        if node.operation == 'MULTIPLY_ADD':
            return arg(0)*arg(1) + arg(2)
        return ops[node.operation](arg(0), arg(1))
    return value(nodes[role].outputs[0])


def test_encoding_and_band():
    obj, atlas, mat = setup()
    faces = block(0, 0, 4, 4)
    patch = apply(obj, atlas, faces)
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    flags = bm.faces.layers.int.get(addon.SHARED_PATCH_FLAGS)
    width_layer = bm.faces.layers.float.get(addon.SHARED_PATCH_FLOATS['path_width'])
    assert all(bm.faces[f][flags] & addon.PATH_FLAG for f in faces)
    assert all(abs(bm.faces[f][width_layer] - .4) < 1e-6 for f in faces)
    assert patch.path and abs(patch.path_width - .4) < 1e-6 and abs(patch.path_width_percent - 40) < 1e-4
    outer, inner = addon.path_shape(.4, .1)
    assert abs(outer - .25) < 1e-9 and abs(inner - .6) < 1e-9
    for mask, factor, _edge in loops(obj, faces):
        assert abs(factor[0] - (mask[0] - .5)/outer) < 1e-5, (mask, factor)
        assert abs(addon.decode_path_mode(factor[1]) - inner) < 1e-5 and factor[1] > 1.5
    # Across the patch: A, fade, B, fade, A. The fade is the 10% feather centred on each band edge.
    band = lambda u: addon.shader_factor((u - .5)/outer, addon.path_mode(True, inner))
    assert band(.5) == 1 and band(.36) == 1 and band(.64) == 1
    assert band(.05) == 0 and band(.24) == 0 and band(.76) == 0 and band(.95) == 0
    assert 0 < band(.27) < .5 < band(.33) < 1 and 0 < band(.73) < .5 < band(.67) < 1
    assert abs(band(.3) - .5) < 1e-6 and abs(band(.7) - .5) < 1e-6
    # The node graph computes the same band as shader_factor.
    for u in (.05, .26, .3, .33, .5, .7, .74, .95):
        x, y = (u - .5)/outer, addon.path_mode(True, inner)
        graph = max(0., min(1., evaluate(mat, x, y)))
        expected = (1 - abs(x))/(1 - inner)
        assert abs(graph - max(0., min(1., expected))) < 1e-5, (u, graph, expected)
    # Ordinary modes pass through the path nodes untouched.
    for x, y in ((.3, 1.), (.7, 2.), (.4, 3.), (.2, 0.)):
        assert abs(evaluate(mat, x, y) - x) < 1e-7
    return 'Factor U is the distance in outer half-widths, V carries the fade start; graph = CPU decode.'


def test_shared_graph_with_edges():
    obj, atlas, mat = setup()
    apply(obj, atlas, block(0, 0, 2, 2))                                  # path support first
    roles = addon.shared_nodes(mat)
    assert all(s.links[0].from_node == roles['path_result'] for s in addon.path_consumers(roles))
    apply(obj, atlas, block(2, 0, 2, 2), style='GRASS', path=False, a=2, b=3)   # then grass
    addon.validate_shared_grass(mat)
    addon.validate_shared_path(mat)
    roles = addon.shared_nodes(mat)
    assert roles['edge_result'].inputs[0].links[0].from_node == roles['path_result'], 'tufts build on the path factor'
    apply(obj, atlas, block(0, 2, 2, 2), style='SNOW', path=True, a=1, b=0)
    addon.validate_shared_grass(mat, require_snow=True)
    addon.validate_shared_path(mat)
    # The other order: grass first, then a path on a fresh material.
    t.leave()
    other_mat = t.material(atlas); other_mat.name = 'Grass first'
    second = grid(other_mat, name='Grass first grid')
    apply(second, atlas, block(0, 0, 2, 2), style='GRASS', path=False)
    apply(second, atlas, block(2, 2, 2, 2), style='GRASS', path=True, a=2, b=1)
    addon.validate_shared_grass(other_mat); addon.validate_shared_path(other_mat)
    roles = addon.shared_nodes(other_mat)
    assert roles['edge_result'].inputs[0].links[0].from_node == roles['path_result']
    # Tufts on a path: grass from A pushes into B on both sides.
    patch = addon.active_shared_patch(bpy.context)
    settings = addon.BlendSettings(**{k: getattr(patch, k) for k in addon.BLEND_CONTROL_FIELDS})
    mapper, edge = addon.shared_factor_mapper(settings), addon.shared_edge_mapper(settings)
    plain = [addon.shader_factor(*mapper((u, .5))) for u in (.28, .72)]
    tufted = [addon.shader_factor(*mapper((u, v)), *edge((u, v))) for u in (.28, .72) for v in np.linspace(0, 1, 9)]
    assert min(tufted) < min(plain) - .05, (plain, tufted)
    return 'Path then grass, grass then path, and snow paths all validate; tufts cut into both edges.'


def test_edit_active():
    obj, atlas, mat = setup()
    faces = block(0, 0, 4, 2)
    patch = apply(obj, atlas, faces, path_width=.4, width=.1)
    patch.path_width = .6
    outer, inner = addon.path_shape(.6, .1)
    mask, factor, _ = loops(obj, faces)[0]
    assert abs(factor[0] - (mask[0] - .5)/outer) < 1e-5 and abs(addon.decode_path_mode(factor[1]) - inner) < 1e-5
    patch.position = .3
    mask, factor, _ = loops(obj, faces)[0]
    assert abs(factor[0] - (mask[0] - .3)/outer) < 1e-5
    patch.path_width_percent = 20
    assert abs(patch.path_width - .2) < 1e-6
    patch.path = False
    mask, factor, _ = loops(obj, faces)[0]
    assert abs(factor[0] - ((mask[0] - .3)/.1 + .5)) < 1e-4 and factor[1] == 2.0, factor
    bm = bmesh.from_edit_mesh(obj.data); flags = bm.faces.layers.int.get(addon.SHARED_PATCH_FLAGS)
    bm.faces.ensure_lookup_table()
    assert not bm.faces[faces[0]][flags] & addon.PATH_FLAG
    patch.path = True
    assert patch.path and loops(obj, faces)[0][1][1] != 2.0
    patch.smooth = False
    assert 1 < loops(obj, faces)[0][1][1] < 1.5, 'a linear path keeps its mode below 1.5'
    patch.edge_style = 'PLAIN'
    assert patch.path, 'changing the edge keeps the path flag'
    t.leave()
    assert obj.data.sprotile_blend_patches[0].path, 'Object Mode reads the path too'
    return 'Path Width, Centre, Smooth and Path on/off update the patch live in Edit and Object Mode.'


def test_recipes_presets_and_find():
    obj, atlas, mat = setup()
    path_faces = block(0, 0, 3, 3)
    apply(obj, atlas, path_faces, path_width=.5, width=.08)
    plain_faces = block(3, 3, 3, 3)
    apply(obj, atlas, plain_faces, path=False, width=.08)
    t.select_faces(obj, [path_faces[0]])
    recipe = addon.read_blend_recipe(bpy.context)
    assert recipe['settings']['path'] and abs(recipe['settings']['path_width'] - .5) < 1e-6
    t.select_faces(obj, [plain_faces[0]])
    plain = addon.read_blend_recipe(bpy.context)
    assert not plain['settings']['path'] and not addon.recipes_match(recipe, plain)
    scene = bpy.context.scene
    t.select_faces(obj, [path_faces[0]])
    scene.sprotile_preset_name = 'Cobble path'
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE') == {'FINISHED'}
    preset = scene.sprotile_blend_presets[-1]
    assert preset.settings.path and abs(preset.settings.path_width - .5) < 1e-6
    addon.refresh_preset_preview(scene, preset)
    assert addon.recipes_match(addon.preset_recipe(preset), recipe)
    scene.sprotile_preset_index = len(scene.sprotile_blend_presets) - 1
    t.select_faces(obj, [])
    assert bpy.ops.mesh.sprotile_find_preset() == {'FINISHED'}
    bm = bmesh.from_edit_mesh(obj.data)
    assert sorted(f.index for f in bm.faces if f.select) == sorted(path_faces)
    # Load, apply elsewhere: the copy is a path too.
    assert bpy.ops.mesh.sprotile_load_preset() == {'FINISHED'}
    assert scene.sprotile_blend_defaults.path
    t.select_faces(obj, block(3, 0, 3, 3))
    assert addon.apply_texture_blend(bpy.context) and addon.active_shared_patch(bpy.context).path
    # The pipette copies a path into New Blend.
    t.select_faces(obj, [path_faces[4]])
    scene.sprotile_blend_defaults.path = False
    addon.copy_blend_to_scene(bpy.context)
    assert scene.sprotile_blend_defaults.path and abs(scene.sprotile_blend_defaults.path_width - .5) < 1e-6
    return 'Copy, presets (with preview), Load and Find Uses keep the path and tell it from a straight blend.'


def test_overlay_is_never_a_path():
    obj, atlas, mat = setup()
    patch = apply(obj, atlas, block(0, 0, 2, 2), style='OVERLAY', path=True, a=0, b=1)
    assert not patch.path
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    flags = bm.faces.layers.int.get(addon.SHARED_PATCH_FLAGS)
    assert not bm.faces[0][flags] & addon.PATH_FLAG and bm.faces[0][flags] & addon.OVERLAY_FLAG
    patch.path = True                      # Blender prints the setter's refusal and keeps the value
    assert not patch.path
    assert not bm.faces[0][flags] & addon.PATH_FLAG
    assert addon.validate_blend_settings(dict(addon.validated_blend_settings(bpy.context.scene.sprotile_blend_defaults)))['path'] is False
    return 'Overlays ignore a ticked Path and refuse it in Edit Active.'


def test_separate_material_path():
    obj, atlas, mat = setup()
    scene = bpy.context.scene
    scene.sprotile_blend_material_mode = 'SEPARATE'
    faces = block(0, 0, 3, 3)
    t.capture(atlas, 0, 1)
    c = scene.sprotile_blend_defaults
    c.edge_style = 'GRASS'; c.path = True; c.path_width = .4; c.width = .1; c.position = .5; c.direction = 'BOTTOM_TOP'
    t.select_faces(obj, faces)
    scene.sprotile_blend_settings_source = 'NEW'
    assert addon.apply_texture_blend(bpy.context)
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    material = obj.material_slots[bm.faces[faces[0]].material_index].material
    assert material.get('sprotile_blend_material') and material.sprotile_blend_controls.path
    nodes = addon.blend_nodes(material)
    assert {'path_offset', 'path_distance', 'path_base'} <= set(nodes)
    t.select_faces(obj, [faces[0]])
    recipe = addon.read_blend_recipe(bpy.context)
    assert recipe['settings']['path'] and recipe['mode'] == 'SEPARATE'
    material.sprotile_blend_controls.path_width = .2
    addon.validate_copy_gradient(material, addon.validated_blend_settings(material.sprotile_blend_controls))
    assert abs(nodes['path_base'].inputs[0].default_value - .6) < 1e-6
    material.sprotile_blend_controls.path = False
    addon.validate_copy_gradient(material, addon.validated_blend_settings(material.sprotile_blend_controls))
    return 'Separate Material paths build, validate, copy and switch off live.'


def test_unreal_and_list():
    obj, atlas, mat = setup()
    apply(obj, atlas, block(0, 0, 2, 2))
    t.leave()
    report = addon.unreal_report(obj.data)
    assert report is not None and not report['shaped']
    overview = addon.blend_patch_overview(obj.data)
    assert [v[2] for v in overview.values()] == ['PATH']
    apply(obj, atlas, block(2, 2, 2, 2), style='GRASS', a=2, b=3)
    t.leave()
    assert addon.unreal_report(obj.data)['shaped'], 'a grass path needs Shaped Edges in Unreal'
    return 'Plain paths need only Sprotile Blends; grass paths ask for Shaped Edges; the list shows a path icon.'


def test_duplicated_path_band_keeps_intentional_uv_parts_together():
    obj, atlas, _mat = setup()
    scene, mesh = bpy.context.scene, obj.data
    scene.sprotile_patch_projection = 'EXISTING'
    parts = [0, 2]  # The grid repeats identical UVs, deliberately fitted as one patch.
    multi = apply(obj, atlas, parts)
    assert multi.parts == 2
    multi_id = multi.patch_id

    scene.sprotile_patch_projection = 'SURFACE'
    faces = block(0, 2, 2, 2)
    original_id = apply(obj, atlas, faces).patch_id
    before = loops(obj, faces)
    bm = t.select_faces(obj, faces)
    assert bm.faces.layers.int.get(addon.PATH_PAINT_ATTRIBUTE) is None
    assert bpy.ops.mesh.duplicate() == {'FINISHED'}
    bpy.context.view_layer.update()
    bm = bmesh.from_edit_mesh(mesh)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    patch = bm.faces.layers.int[addon.SHARED_PATCH_ID]
    copies = [face.index for face in bm.faces if face.select]
    assert len(copies) == len(faces)
    assert {bm.faces[i][patch] for i in parts} == {multi_id}
    assert {bm.faces[i][patch] for i in faces} == {original_id}
    copy_ids = {bm.faces[i][patch] for i in copies}
    assert len(copy_ids) == 1 and copy_ids.isdisjoint({0, multi_id, original_id}), copy_ids
    assert sum(addon.patch_list_visibility(mesh)) == 3
    t.select_faces(obj, copies)
    copy = addon.active_shared_patch(bpy.context)
    assert copy.path and copy.patch_id in copy_ids
    copy_before = loops(obj, copies)
    copy.path_width = .75
    assert loops(obj, copies) != copy_before and loops(obj, faces) == before
    assert abs(addon.patch_record(mesh, original_id).path_width - .4) < 1e-6
    return 'A duplicated Path band edits independently, while a two-part Existing UVs path keeps its one row.'


def test_cut_path_band_retains_its_layout():
    obj, atlas, _mat = setup()
    patch_id = apply(obj, atlas, [0, 1, 2, 3]).patch_id
    t.select_faces(obj, [1, 2])
    assert bpy.ops.mesh.delete(type='FACE') == {'FINISHED'}
    bpy.context.view_layer.update()
    bm = bmesh.from_edit_mesh(obj.data)
    patch = bm.faces.layers.int[addon.SHARED_PATCH_ID]
    assert [f[patch] for f in bm.faces if f[patch]] == [patch_id, patch_id]
    assert sum(addon.patch_list_visibility(obj.data)) == 1
    return 'Deleting the centre of a strip leaves its distinct layout fragments in one editable band.'


def test_unreal_half_precision():
    """Unreal stores UVs as 16-bit floats unless Full Precision UVs is on, and FBX flips V. The band survives."""
    worst = 0.
    for path_width in (0., .05, .2, .4, .8, 1.):
        for width in (0., .01, .05, .2, .6, 1.5):
            for smooth in (False, True):
                outer, inner = addon.path_shape(path_width, width)
                mode = addon.path_mode(smooth, inner)
                stored = np.float16(1.0 - np.float32(mode))          # FBX flip, then half-float UVs
                decoded = 1.0 - float(stored)                         # what the Unreal shader reads
                k = addon.decode_path_mode(decoded)
                assert k is not None and (decoded > 1.5) == smooth, (path_width, width, smooth, decoded)
                # Error in the fade start, as a fraction of the band's outer half-width.
                worst = max(worst, abs(k - inner) * outer / max(outer, 1e-6))
                for code in (0., 1., 2., 3., 4., 10.):
                    assert addon.decode_path_mode(1.0 - float(np.float16(1.0 - code))) is None
    assert worst < .006, worst
    return f'16-bit UVs move a band edge by at most {worst*100:.2f}% of its outer half-width.'


results = []
for test in (test_encoding_and_band, test_shared_graph_with_edges, test_edit_active, test_recipes_presets_and_find,
             test_duplicated_path_band_keeps_intentional_uv_parts_together, test_cut_path_band_retains_its_layout,
             test_overlay_is_never_a_path, test_separate_material_path, test_unreal_and_list, test_unreal_half_precision):
    try:
        detail = test()
    except Exception:
        traceback.print_exc()
        results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
    else:
        results.append(dict(name=test.__name__, passed=True, detail=detail))
        print('PASS', test.__name__, detail)
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
(t.HERE/'path_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
t.leave(); addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
