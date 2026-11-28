"""Real Blender tests for fitting authored charts with the Existing UVs method.

Run Blender --background --factory-startup --python-exit-code 1 --python this_file.
These deliberately include seams, mirrored corners, invalid UVs and atomic failure.
"""
from pathlib import Path
import importlib.util
import itertools
import json
import math
import sys
import traceback

import bpy
import bmesh
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
RESULTS = []
EPS = 2e-6
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_existing_uv_test')
addon.register()
VERTICES = [(0, 0, 0), (3, 0, 0), (3, 1, 1), (1, 1, 1), (1, 2, 2), (0, 2, 2)]
FACES = [(0, 1, 3), (1, 2, 3), (0, 3, 5), (3, 4, 5)]
BASE_UVS = [(0, 0), (3, 0), (3, 1), (1, 1), (1, 2), (0, 2)]


def near(a, b, eps=EPS):
    assert len(a) == len(b)
    assert all(abs(x - y) <= eps for x, y in zip(a, b)), (tuple(a), tuple(b))


def run(name, function):
    try:
        detail = function()
    except Exception:
        RESULTS.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        print('FAIL:', name)
        traceback.print_exc()
    else:
        RESULTS.append(dict(name=name, passed=True, detail=detail))
        print('PASS:', name)
    finally:
        leave_edit()


def make_bmesh(vertices=VERTICES, faces=FACES, with_uv=True):
    bm = bmesh.new()
    verts = [bm.verts.new(co) for co in vertices]
    for indices in faces:
        bm.faces.new([verts[index] for index in indices])
    bm.verts.index_update()
    bm.faces.index_update()
    bm.normal_update()
    layer = bm.loops.layers.uv.new('Authored UVs') if with_uv else None
    return bm, layer


def set_authored(faces, layer, angle=.41, scale=(.5, .25), offset=(-2., 3.)):
    c, s = math.cos(angle), math.sin(angle)
    for face in faces:
        for loop in face.loops:
            u, v = BASE_UVS[loop.vert.index]
            loop[layer].uv = (offset[0] + scale[0] * (c * u - s * v),
                              offset[1] + scale[1] * (s * u + c * v))


def values(faces, layer):
    return [tuple(loop[layer].uv) for face in faces for loop in face.loops]


def bounds(points):
    return (min(uv[0] for uv in points), min(uv[1] for uv in points),
            max(uv[0] for uv in points), max(uv[1] for uv in points))


def expect_error(function, text=None):
    try:
        function()
    except ValueError as exc:
        if text:
            assert text.lower() in str(exc).lower(), str(exc)
        return str(exc)
    raise AssertionError('Expected a clean ValueError')


def test_authored_rotation_and_l_shape():
    bm, layer = make_bmesh()
    try:
        faces = list(bm.faces)
        set_authored(faces, layer)
        before = values(faces, layer)
        chart = addon.existing_patch_loop_uvs(faces, layer)
        u0, v0, u1, v1 = bounds(before)
        assert abs(chart.aspect_ratio - (u1-u0)/(v1-v0)) < EPS
        for loop, raw in zip((loop for face in faces for loop in face.loops), before):
            near(chart[loop], ((raw[0]-u0)/(u1-u0), (raw[1]-v0)/(v1-v0)))
        assert before == values(faces, layer), 'Planning changed the source UVs'
        dispatched = addon.patch_loop_uvs(faces, Matrix.Diagonal((0, 0, 0, 1)),
                                          'EXISTING', uv_layer=layer)
        assert chart == dispatched, 'Existing UVs unexpectedly depends on 3D projection'
        # The non-axis-aligned bottom edge must remain sloped, not box-fit upright.
        first = list(faces[0].loops)
        assert abs(chart[first[0]][1] - chart[first[1]][1]) > .1
        return dict(chart='rotated L with four triangles', aspect_uv_units=chart.aspect_ratio,
                    orientation='preserved exactly; zero-scale world matrix ignored')
    finally:
        bm.free()


def test_seams_mirrored_islands_and_metadata():
    bm, layer = make_bmesh()
    try:
        faces = list(bm.faces)
        set_authored(faces, layer, angle=0.)
        # Split one shared corner; mirror the entire second face deliberately.
        for loop in faces[1].loops:
            u, v = loop[layer].uv
            loop[layer].uv = (-u+3., v+.7)
        color = bm.loops.layers.float_color.new('Tint')
        for index, edge in enumerate(bm.edges):
            edge.seam = index % 2 == 0
        for index, loop in enumerate(loop for face in faces for loop in face.loops):
            loop[layer].pin_uv = index % 2 == 0
            loop[color] = (.1, .2, .3, 1.)
        before = values(faces, layer)
        pins = [loop[layer].pin_uv for face in faces for loop in face.loops]
        seams = [edge.seam for edge in bm.edges]
        chart = addon.existing_patch_loop_uvs(faces, layer)
        loops = [next(loop for loop in face.loops if loop.vert.index == 1) for face in faces[:2]]
        assert chart[loops[0]] != chart[loops[1]], 'Authored seam was welded'
        addon.map_patch_to_tile(faces, layer, Matrix.Identity(4), 1, 0, 32, 32, 128, 128,
                                projection='EXISTING', local_uvs=chart)
        assert [loop[layer].pin_uv for face in faces for loop in face.loops] == pins
        assert [edge.seam for edge in bm.edges] == seams
        for face in faces:
            for loop in face.loops:
                near(loop[color], (.1, .2, .3, 1.))
        assert before != values(faces, layer)
        return 'Seams, mirrored winding, pin flags, mesh seam flags and Tint all preserved.'
    finally:
        bm.free()


def test_no_uv_and_empty_selection():
    bm, layer = make_bmesh(with_uv=False)
    try:
        first = expect_error(lambda: addon.existing_patch_loop_uvs(list(bm.faces), layer), 'active UV')
        second = expect_error(lambda: addon.patch_loop_uvs(list(bm.faces), Matrix.Identity(4), 'EXISTING'), 'active UV')
        third = expect_error(lambda: addon.existing_patch_loop_uvs([], layer), 'Select faces')
        assert len(bm.loops.layers.uv) == 0, 'Validation created the first UV map'
        return [first, second, third]
    finally:
        bm.free()


def test_nonfinite_and_collapsed_faces():
    bm, layer = make_bmesh()
    try:
        faces = list(bm.faces)
        messages = []
        for bad in (float('nan'), float('inf'), -float('inf')):
            set_authored(faces, layer)
            next(iter(faces[0].loops))[layer].uv = (bad, .5)
            messages.append(expect_error(lambda: addon.existing_patch_loop_uvs(faces, layer), 'invalid'))
        for coordinates in ((.4, .5), (0., .5)):
            for face in faces:
                for loop in face.loops:
                    loop[layer].uv = coordinates
            messages.append(expect_error(lambda: addon.existing_patch_loop_uvs(faces, layer), 'collapsed'))
        set_authored(faces, layer)
        for loop in faces[1].loops:
            loop[layer].uv = (.4, .5)
        before = values(faces, layer)
        messages.append(expect_error(lambda: addon.existing_patch_loop_uvs(faces, layer), 'zero-area'))
        assert before == values(faces, layer)
        return dict(rejected_cases=len(messages), errors=messages)
    finally:
        bm.free()


def test_bow_tie_and_valid_concave_ngon():
    bm, layer = make_bmesh(vertices=VERTICES[:4], faces=[(0, 1, 2, 3)])
    try:
        face = next(iter(bm.faces))
        for loop, uv in zip(face.loops, ((0, 0), (1, 1), (0, 1), (1, 0))):
            loop[layer].uv = uv
        error = expect_error(lambda: addon.existing_patch_loop_uvs([face], layer), 'self-crossing')
        for loop, uv in zip(face.loops, ((0, 0), (2, 0), (.7, .4), (0, 1))):
            loop[layer].uv = uv
        chart = addon.existing_patch_loop_uvs([face], layer)
        near(chart[list(face.loops)[2]], (.35, .4))
        return dict(rejected=error, accepted='concave artist-authored polygon')
    finally:
        bm.free()


def test_extreme_uv_ranges():
    bm, layer = make_bmesh()
    try:
        faces = list(bm.faces)
        summaries = []
        for scale, offset in ((1e-30, 0.), (1e30, 0.), (1e20, 1e25), (1e-10, -1e-5)):
            for face in faces:
                for loop in face.loops:
                    u, v = BASE_UVS[loop.vert.index]
                    loop[layer].uv = (offset+u*scale, offset+v*scale)
            chart = addon.existing_patch_loop_uvs(faces, layer)
            near(bounds(list(chart.values())), (0., 0., 1., 1.))
            assert all(math.isfinite(x) for uv in chart.values() for x in uv)
            assert .1 < chart.aspect_ratio < 10
            summaries.append(dict(scale=scale, offset=offset, aspect=chart.aspect_ratio))
        return summaries
    finally:
        bm.free()


def test_fill_repeated_remapping_stable():
    bm, layer = make_bmesh()
    try:
        faces = list(bm.faces)
        set_authored(faces, layer)
        original = addon.existing_patch_loop_uvs(faces, layer)
        for count in range(30):
            addon.map_patch_to_tile(faces, layer, Matrix.Identity(4), count % 4, count % 2,
                                    32, 32, 128, 128, projection='EXISTING',
                                    rotation=90, flip_u=True, flip_v=True)
            chart = addon.existing_patch_loop_uvs(faces, layer)
            for loop in chart:
                near(chart[loop], original[loop], eps=2e-5)
        first = values(faces, layer)
        addon.map_patch_to_tile(faces, layer, Matrix.Identity(4), 1, 1,
                                32, 32, 128, 128, projection='EXISTING',
                                rotation=90, flip_u=True, flip_v=True)
        second = values(faces, layer)
        for a, b in zip(first, second):
            near(a, b, eps=1e-6)
        addon.map_patch_to_tile(faces, layer, Matrix.Identity(4), 0, 0,
                                32, 32, 128, 128, projection='EXISTING',
                                rotation=90, flip_u=True, flip_v=True)
        addon.map_patch_to_tile(faces, layer, Matrix.Identity(4), 1, 1,
                                32, 32, 128, 128, projection='EXISTING',
                                rotation=90, flip_u=True, flip_v=True)
        for a, b in zip(second, values(faces, layer)):
            near(a, b, eps=1e-6)
        return 'Thirty remaps, repeated apply and tile A/B/A preserve corners with latched rotation 90 and both flips.'
    finally:
        bm.free()


def test_nonsquare_atlas_pixel_proportions():
    bm, layer = make_bmesh()
    try:
        faces = list(bm.faces)
        summaries = []
        for atlas, rotation, flip_u, flip_v in itertools.product(((256, 128), (128, 256)), (0, 90, 180, 270), (False, True), (False, True)):
            set_authored(faces, layer)
            before = values(faces, layer)
            u0, v0, u1, v1 = bounds(before)
            source_ratio = (u1-u0)*atlas[0]/((v1-v0)*atlas[1])
            addon.map_patch_to_tile(faces, layer, Matrix.Identity(4), 1, 1, 32, 32, *atlas,
                                    rotation=rotation, flip_u=flip_u, flip_v=flip_v,
                                    projection='EXISTING', fit_mode='KEEP_SHAPE')
            output = values(faces, layer)
            a0, b0, a1, b1 = bounds(output)
            ratio = (a1-a0)*atlas[0]/((b1-b0)*atlas[1])
            # Existing UVs preserves the artist's current orientation; global
            # rotation/flip controls are intentionally ignored for this method.
            expected = source_ratio
            assert abs(ratio/expected-1) < 2e-5, (atlas, rotation, ratio, expected)
            # One isotropic pixel scale must apply even to diagonal edges.
            lengths = []
            for source_a, source_b, target_a, target_b in zip(before, before[1:], output, output[1:]):
                source_length = math.hypot((source_b[0]-source_a[0])*atlas[0], (source_b[1]-source_a[1])*atlas[1])
                target_length = math.hypot((target_b[0]-target_a[0])*atlas[0], (target_b[1]-target_a[1])*atlas[1])
                if source_length:
                    lengths.append(target_length/source_length)
            assert max(lengths)/min(lengths)-1 < 3e-5, (atlas, rotation, lengths)
            summaries.append(dict(atlas=atlas, rotation=rotation, pixel_ratio=ratio))
        return dict(combinations=len(summaries), ratios='source atlas pixels retained; latched rotation/flips ignored')
    finally:
        bm.free()


def leave_edit():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def make_edit_objects(count=1, second_uv=False, missing_last=False, face_indices=FACES):
    leave_edit()
    bpy.ops.object.select_all(action='DESELECT')
    image = bpy.data.images.new('Existing UV atlas', width=256, height=128)
    material = bpy.data.materials.new('Existing UV material')
    material.use_nodes = True
    material.node_tree.nodes.new('ShaderNodeTexImage').image = image
    objects = []
    for index in range(count):
        mesh = bpy.data.meshes.new('Existing authored mesh')
        mesh.from_pydata(VERTICES, [], face_indices)
        mesh.materials.append(material)
        if not (missing_last and index == count-1):
            first = mesh.uv_layers.new(name='Keep First' if second_uv else 'Authored UVs')
            if second_uv:
                for item in first.data:
                    item.uv = (.123, .456)
                mesh.uv_layers.new(name='Authored UVs')
                mesh.uv_layers.active_index = 1
        obj = bpy.data.objects.new('Existing authored object', mesh)
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
        objects.append(obj)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.object.mode_set(mode='EDIT')
    for obj in objects:
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.index_update()
        bm.faces.index_update()
        for face in bm.faces:
            face.select_set(True)
        if bm.loops.layers.uv.active:
            set_authored(list(bm.faces), bm.loops.layers.uv.active)
    scene = bpy.context.scene
    scene.sprotile_mapping_mode = 'PATCH'
    scene.sprotile_patch_projection = 'EXISTING'
    scene.sprotile_patch_fit = 'FILL'
    scene.sprotile_tile_size = 32
    scene.sprotile_tile_mode = 'FULL'
    scene.sprotile_active_col = 1
    scene.sprotile_active_row = 1
    scene.sprotile_rotation = '0'
    scene.sprotile_flip_u = False
    scene.sprotile_flip_v = False
    scene.sprotile_use_uv_inset = False
    return objects


def test_planner_active_layer_and_metadata():
    obj = make_edit_objects(second_uv=True)[0]
    bm = bmesh.from_edit_mesh(obj.data)
    faces = list(bm.faces)
    uv = bm.loops.layers.uv.active
    hidden = faces[-1]
    hidden_before = [tuple(loop[uv].uv) for loop in hidden.loops]
    hidden.hide_set(True)
    # Hidden-but-selected faces should still remain untouched.
    hidden.select = True
    tint = bm.loops.layers.float_color.new('Tint')
    for face in faces:
        for loop in face.loops:
            loop[uv].pin_uv = True
            loop[tint] = (.2, .4, .6, 1.)
    geometry = [tuple(vertex.co) for vertex in bm.verts]
    assert addon.map_selected_patches_to_active(bpy.context)
    bm = bmesh.from_edit_mesh(obj.data)
    assert len(bm.loops.layers.uv) == 2
    assert bm.loops.layers.uv.active.name == 'Authored UVs'
    keep = bm.loops.layers.uv['Keep First']
    uv = bm.loops.layers.uv.active
    tint = bm.loops.layers.float_color['Tint']
    assert geometry == [tuple(vertex.co) for vertex in bm.verts]
    for face in bm.faces:
        for loop in face.loops:
            near(loop[keep].uv, (.123, .456))
            near(loop[tint], (.2, .4, .6, 1.))
            assert loop[uv].pin_uv
    assert hidden_before == [tuple(loop[uv].uv) for loop in hidden.loops]
    return 'Active second UV map used; first map, hidden faces, pin flags, geometry and Tint preserved.'


def test_atomic_invalid_second_mesh():
    objects = make_edit_objects(count=2)
    snapshots = []
    for obj in objects:
        bm = bmesh.from_edit_mesh(obj.data)
        uv = bm.loops.layers.uv.active
        snapshots.append(values(list(bm.faces), uv))
    bad = bmesh.from_edit_mesh(objects[1].data)
    uv = bad.loops.layers.uv.active
    bad_face = next(iter(bad.faces))
    for loop in bad_face.loops:
        loop[uv].uv = (.4, .5)
    bad_snapshot = values(list(bad.faces), uv)
    error = expect_error(lambda: addon.map_selected_patches_to_active(bpy.context), 'zero-area')
    good = bmesh.from_edit_mesh(objects[0].data)
    assert snapshots[0] == values(list(good.faces), good.loops.layers.uv.active), 'First mesh partially changed'
    assert bad_snapshot == values(list(bad.faces), uv), 'Bad mesh partially changed'
    return error


def test_atomic_missing_first_uv_map():
    objects = make_edit_objects(count=2, missing_last=True)
    good = bmesh.from_edit_mesh(objects[0].data)
    before = values(list(good.faces), good.loops.layers.uv.active)
    error = expect_error(lambda: addon.map_selected_patches_to_active(bpy.context), 'active UV')
    assert before == values(list(good.faces), good.loops.layers.uv.active)
    missing = bmesh.from_edit_mesh(objects[1].data)
    assert len(missing.loops.layers.uv) == 0, 'Cancelled operation added a first UV map'
    return error


def test_closed_patch_and_unmarked_existing_seams():
    vertices = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    indices = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]
    bm, layer = make_bmesh(vertices=vertices, faces=indices)
    try:
        faces = list(bm.faces)
        for index, face in enumerate(faces):
            for loop, uv in zip(face.loops, ((0, 0), (.2, 0), (0, .3))):
                loop[layer].uv = (uv[0]+index*.25, uv[1]+index*.1)
        assert not any(edge.seam for edge in bm.edges)
        chart = addon.patch_loop_uvs(faces, Matrix.Identity(4), 'EXISTING', uv_layer=layer)
        assert len(chart) == 12
        before = values(faces, layer)
        addon.map_patch_to_tile(iter(faces), layer, Matrix.Identity(4), 0, 0, 64, 64, 128, 128,
                                projection='EXISTING')
        assert before != values(faces, layer), 'One-shot face iterator was consumed before mapping'
        assert not any(edge.seam for edge in bm.edges)
        return 'Authored per-loop UV seams support a closed tetrahedron without adding mesh seams.'
    finally:
        bm.free()


def assert_common_layout(objects):
    before = []
    for obj in objects:
        bm = bmesh.from_edit_mesh(obj.data)
        before.extend(values(list(bm.faces), bm.loops.layers.uv.active))
    u0, v0, u1, v1 = bounds(before)
    assert addon.map_selected_patches_to_active(bpy.context)
    output = []
    for obj in objects:
        bm = bmesh.from_edit_mesh(obj.data)
        output.extend(values(list(bm.faces), bm.loops.layers.uv.active))
    atlas = addon.image_size(addon.atlas_for_material_index(objects[0], 0))
    a0, b0, su, sv = addon.tile_uv_bounds(1, 1, 32, 32, *atlas)
    scale_u = scale_v = 1.
    if bpy.context.scene.sprotile_patch_fit == 'KEEP_SHAPE':
        source_ratio = (u1-u0)*atlas[0]/((v1-v0)*atlas[1])
        target_ratio = su*atlas[0]/(sv*atlas[1])
        if source_ratio > target_ratio:
            scale_v = target_ratio/source_ratio
        else:
            scale_u = source_ratio/target_ratio
    for raw, actual in zip(before, output):
        u = ((raw[0]-u0)/(u1-u0)-.5)*scale_u+.5
        v = ((raw[1]-v0)/(v1-v0)-.5)*scale_v+.5
        near(actual, (a0+u*su, b0+v*sv))
    return len(output)


def test_disconnected_faces_share_one_existing_layout():
    objects = make_edit_objects(face_indices=[(0, 1, 2), (3, 4, 5)])
    bm = bmesh.from_edit_mesh(objects[0].data)
    assert len(list(addon.connected_face_patches(list(bm.faces)))) == 2
    count = assert_common_layout(objects)
    return dict(corners=count, patches=2, result='Disconnected triangle positions retain one shared tile layout.')


def test_multiple_objects_share_one_existing_layout():
    objects = make_edit_objects(count=2)
    bm = bmesh.from_edit_mesh(objects[1].data)
    layer = bm.loops.layers.uv.active
    for face in bm.faces:
        for loop in face.loops:
            u, v = loop[layer].uv
            loop[layer].uv = (u+4., v-1.)
    count = assert_common_layout(objects)
    # Repeat from the now-tiled chart: shared positions and unused spacing stay.
    assert_common_layout(objects)
    return dict(corners=count, objects=2, result='Same-atlas objects keep one authored chart and gap after repeated fitting.')


def test_different_atlases_keep_independent_layouts():
    objects = make_edit_objects(count=2)
    image = bpy.data.images.new('Separate authored atlas', width=128, height=256)
    material = bpy.data.materials.new('Separate authored material')
    material.use_nodes = True
    material.node_tree.nodes.new('ShaderNodeTexImage').image = image
    objects[1].data.materials[0] = material
    before = []
    for index, obj in enumerate(objects):
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.loops.layers.uv.active
        for face in bm.faces:
            for loop in face.loops:
                u, v = loop[layer].uv
                loop[layer].uv = (u+index*4., v-index)
        before.append(values(list(bm.faces), layer))
    assert addon.map_selected_patches_to_active(bpy.context)
    for obj, source in zip(objects, before):
        bm = bmesh.from_edit_mesh(obj.data)
        output = values(list(bm.faces), bm.loops.layers.uv.active)
        u0, v0, u1, v1 = bounds(source)
        atlas = addon.image_size(addon.atlas_for_material_index(obj, 0))
        a0, b0, su, sv = addon.tile_uv_bounds(1, 1, 32, 32, *atlas)
        for raw, actual in zip(source, output):
            near(actual, (a0+(raw[0]-u0)/(u1-u0)*su, b0+(raw[1]-v0)/(v1-v0)*sv))
    return 'Selected charts using different atlas images fit independently to each atlas tile.'


def test_common_layout_keeps_pixel_proportions():
    objects = make_edit_objects(count=2)
    # Sharing one atlas should group even different materials and material slots.
    image = addon.atlas_for_material_index(objects[0], 0)
    material = bpy.data.materials.new('Different material same atlas')
    material.use_nodes = True
    material.node_tree.nodes.new('ShaderNodeTexImage').image = image
    objects[1].data.materials.append(material)
    second = bmesh.from_edit_mesh(objects[1].data)
    layer = second.loops.layers.uv.active
    for face in second.faces:
        face.material_index = 1
        for loop in face.loops:
            u, v = loop[layer].uv
            loop[layer].uv = (u+3., v+.75)
    scene = bpy.context.scene
    scene.sprotile_patch_fit = 'KEEP_SHAPE'
    scene.sprotile_rotation = '90'
    scene.sprotile_flip_u = True
    scene.sprotile_flip_v = True
    count = assert_common_layout(objects)
    before = [tuple(loop[layer].uv) for face in second.faces for loop in face.loops]
    assert_common_layout(objects)
    for a, b in zip(before, values(list(second.faces), layer)):
        near(a, b)
    return dict(corners=count, fit='Keep Proportions', grouping='same image across different materials and objects',
                transforms='latched rotation and both flips ignored on repeat')


run('Authored rotated L chart keeps all corner positions and orientation', test_authored_rotation_and_l_shape)
run('UV seams, mirrored winding and metadata survive fitting', test_seams_mirrored_islands_and_metadata)
run('Missing UV map and empty selection fail without creation', test_no_uv_and_empty_selection)
run('NaN, infinities, collapsed bounds and one bad face reject cleanly', test_nonfinite_and_collapsed_faces)
run('Ambiguous bow tie rejects while valid concave UV face survives', test_bow_tie_and_valid_concave_ngon)
run('Very small, large and distant authored UV coordinates remain finite', test_extreme_uv_ranges)
run('Thirty Existing UVs remaps retain the authored chart', test_fill_repeated_remapping_stable)
run('Keep Proportions retains source pixel shape on non-square atlases', test_nonsquare_atlas_pixel_proportions)
run('Planner respects second active UV map, hidden faces, pins and Tint', test_planner_active_layer_and_metadata)
run('Invalid UV face on a second edit mesh cancels every patch atomically', test_atomic_invalid_second_mesh)
run('Missing first UV map on a second edit mesh cancels without creation', test_atomic_missing_first_uv_map)
run('Closed authored chart with per-loop seams needs no new mesh seam', test_closed_patch_and_unmarked_existing_seams)
run('Disconnected selected faces retain one common existing UV layout', test_disconnected_faces_share_one_existing_layout)
run('Selected objects sharing an atlas retain one common existing UV layout', test_multiple_objects_share_one_existing_layout)
run('Different atlas images retain independent existing UV layouts', test_different_atlases_keep_independent_layouts)
run('Common multiobject layout retains pixel proportions across material slots', test_common_layout_keeps_pixel_proportions)
(HERE / 'existing_uv_results.json').write_text(json.dumps(RESULTS, indent=2), encoding='utf8')
leave_edit()
addon.unregister()
if not all(item['passed'] for item in RESULTS):
    raise AssertionError('Existing UVs tests failed; see existing_uv_results.json')
print('All', len(RESULTS), 'Existing UVs check groups passed.')
