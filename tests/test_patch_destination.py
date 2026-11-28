"""Blender regressions for fitting UVs into float32 destination tiles.

Valid source coordinates can become a line when stored at the target tile.
These tests verify that such failures cancel before source loops/layers change.
"""
from pathlib import Path
import importlib.util
import json
import math
import sys
import traceback

import bpy
import bmesh
from mathutils import Matrix, Vector

HERE = Path(__file__).resolve().parent
RESULTS = []
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_destination_test')
addon.register()


def leave_edit():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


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


def area(points):
    origin = points[0]
    points = [(point[0] - origin[0], point[1] - origin[1]) for point in points]
    return abs(sum(a[0] * b[1] - b[0] * a[1]
                   for a, b in zip(points, points[1:] + points[:1])))


def values(faces, layer):
    return [tuple(loop[layer].uv) for face in faces for loop in face.loops]


def expect_error(function):
    try:
        function()
    except ValueError as exc:
        return str(exc)
    raise AssertionError('Expected a clean ValueError before any UV writes')


def make_bmesh(uv_height=1., second=False):
    bm = bmesh.new()
    faces = []
    for index in range(2 if second else 1):
        offset = index * 2
        verts = [bm.verts.new((offset+x, y, 0)) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
        faces.append(bm.faces.new(verts))
    layer = bm.loops.layers.uv.new('Authored')
    for index, face in enumerate(faces):
        for loop in face.loops:
            height = uv_height if not second or index == 1 else 1.
            loop[layer].uv = (loop.vert.co.x, loop.vert.co.y * height)
    bm.normal_update()
    return bm, faces, layer


def direct(faces, layer, fit='KEEP_SHAPE'):
    return addon.map_patch_to_tile(faces, layer, Matrix.Identity(4), 1, 1,
                                  32, 32, 128, 128,
                                  projection='EXISTING', fit_mode=fit)


def test_source_valid_target_collapsed():
    bm, faces, layer = make_bmesh(1e-10)
    try:
        before = values(faces, layer)
        source_area = area(before)
        assert source_area > 0
        chart = addon.existing_patch_loop_uvs(faces, layer)
        assert len(chart) == 4
        message = expect_error(lambda: direct(faces, layer))
        assert values(faces, layer) == before, 'Rejected direct mapping changed source UVs'
        return dict(source_area=source_area, fit='Keep Proportions', error=message)
    finally:
        bm.free()


def test_direct_mixed_faces_atomic():
    bm, faces, layer = make_bmesh(1e-10, second=True)
    try:
        before = values(faces, layer)
        assert all(area([tuple(loop[layer].uv) for loop in face.loops]) > 0 for face in faces)
        message = expect_error(lambda: direct(faces, layer, fit='FILL'))
        assert values(faces, layer) == before, 'First valid face was written before later failure'
        return dict(faces=len(faces), error=message, all_source_loops='unchanged')
    finally:
        bm.free()


def test_fill_rescues_longthin():
    bm, faces, layer = make_bmesh(1e-10)
    try:
        direct(faces, layer, fit='FILL')
        result = values(faces, layer)
        assert area(result) == .125, result
        assert all(math.isfinite(v) for uv in result for v in uv)
        return dict(target_area=area(result), fit='Fill Tile')
    finally:
        bm.free()


def test_representable_thin_keeps_shape():
    bm, faces, layer = make_bmesh(1e-5)
    try:
        direct(faces, layer)
        result = values(faces, layer)
        assert area(result) > 0, result
        assert len({uv[1] for uv in result}) == 2
        return dict(target_area=area(result), target_rows=sorted({uv[1] for uv in result}))
    finally:
        bm.free()


def test_iterator_direct_mapper():
    bm, faces, layer = make_bmesh()
    try:
        before = values(faces, layer)
        direct((face for face in faces), layer, fit='FILL')
        result = values(faces, layer)
        assert result != before, 'Faces iterator was consumed while planning and never written'
        assert area(result) == .125
        return dict(faces='generator accepted', target_area=area(result))
    finally:
        bm.free()


def material(atlas=(128, 128)):
    image = bpy.data.images.new('Destination precision atlas', width=atlas[0], height=atlas[1])
    mat = bpy.data.materials.new('Destination precision material')
    mat.use_nodes = True
    mat.node_tree.nodes.new('ShaderNodeTexImage').image = image
    return mat


def make_objects(specifications, with_uv=True, atlas=(128, 128)):
    leave_edit()
    bpy.ops.object.select_all(action='DESELECT')
    mat = material(atlas)
    objects = []
    for index, (geom_height, uv_height, uv_offset) in enumerate(specifications):
        mesh = bpy.data.meshes.new('Destination source mesh ' + str(index))
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, geom_height, 0), (0, geom_height, 0)], [],
                         [(0, 1, 2), (0, 2, 3)])
        mesh.materials.append(mat)
        if with_uv:
            layer = mesh.uv_layers.new(name='Authored')
            for polygon in mesh.polygons:
                for loop_index in polygon.loop_indices:
                    vertex = mesh.vertices[mesh.loops[loop_index].vertex_index]
                    layer.data[loop_index].uv = (uv_offset + vertex.co.x, vertex.co.y / geom_height * uv_height)
        obj = bpy.data.objects.new('Destination source object ' + str(index), mesh)
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
        objects.append(obj)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    scene = bpy.context.scene
    scene.sprotile_tile_size = 32
    scene.sprotile_active_col = 1
    scene.sprotile_active_row = 1
    scene.sprotile_use_uv_inset = False
    return objects


def source_snapshot(objects):
    result = []
    for obj in objects:
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.loops.layers.uv.active
        result.append(dict(layers=list(bm.loops.layers.uv.keys()),
                           coordinates=values(list(bm.faces), layer) if layer else [],
                           selected=[face.select for face in bm.faces],
                           hidden=[face.hide for face in bm.faces]))
    return result


def test_multimesh_existing_atomic():
    objects = make_objects([(1., 1., 0.), (1., 1e-10, 2.)])
    scene = bpy.context.scene
    scene.sprotile_patch_projection = 'EXISTING'
    scene.sprotile_patch_fit = 'FILL'
    before = source_snapshot(objects)
    original = addon.edit_mesh_objects
    try:
        addon.edit_mesh_objects = lambda context: objects
        message = expect_error(lambda: addon.map_selected_patches_to_active(bpy.context))
    finally:
        addon.edit_mesh_objects = original
    assert source_snapshot(objects) == before, 'Later unrepresentable object caused a partial batch write'
    return dict(meshes=len(objects), source='all UVs and selection unchanged', error=message)


def test_native_first_layer_allocation_atomic():
    objects = make_objects([(1., 1., 0.), (1e-5, 1., 0.)], with_uv=False, atlas=(8192, 64))
    scene = bpy.context.scene
    scene.sprotile_patch_projection = 'UNFOLD'
    scene.sprotile_patch_fit = 'KEEP_SHAPE'
    scene.sprotile_use_uv_inset = True
    scene.sprotile_uv_inset_px = 15.968
    scene.sprotile_active_col = 200
    scene.sprotile_active_row = 0
    # Put the narrow dimension on U explicitly. Upright Unfold now keeps the
    # long dimension horizontal, where this particular atlas remains representable.
    previous_rotation = scene.sprotile_rotation
    scene.sprotile_rotation = '90'
    before = source_snapshot(objects)
    original = addon.edit_mesh_objects
    try:
        addon.edit_mesh_objects = lambda context: objects
        message = expect_error(lambda: addon.map_selected_patches_to_active(bpy.context))
    finally:
        addon.edit_mesh_objects = original
        scene.sprotile_rotation = previous_rotation
    assert source_snapshot(objects) == before, 'Cancelled native batch created its first UV layer'
    assert all(not item['layers'] for item in before)
    return dict(meshes=len(objects), first_uv_layers='not created', error=message)


def test_pure_plan_rounded_without_mutation():
    bm, faces, layer = make_bmesh()
    try:
        before = values(faces, layer)
        chart = addon.existing_patch_loop_uvs(faces, layer)
        result = addon.patch_tile_uvs(faces, chart, 1, 1, 32, 32, 128, 128,
                                     projection='EXISTING', fit_mode='FILL')
        assert values(faces, layer) == before, 'Pure fitting changed source loops'
        assert len(result) == 4
        for uv in result.values():
            assert tuple(Vector(uv)) == tuple(uv), 'Plan is not rounded to destination float32'
        return dict(target_corners=len(result), source='unchanged', coordinates='float32 rounded')
    finally:
        bm.free()


def make_linked_override(with_uv=True, kind='different_size'):
    objects = make_objects([(1., 1., 0.)], with_uv=with_uv)
    leave_edit()
    first = objects[0]
    other = bpy.data.objects.new('Selected linked atlas override', first.data)
    bpy.context.collection.objects.link(other)
    other.material_slots[0].link = 'OBJECT'
    if kind == 'same_image':
        other.material_slots[0].material = first.material_slots[0].material.copy()
    elif kind == 'missing':
        other.material_slots[0].material = None
    else:
        other.material_slots[0].material = material((256, 256) if kind == 'different_size' else (128, 128))
    other.select_set(True)
    bpy.context.view_layer.objects.active = first
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    return [first, other]


def test_linked_different_atlases_atomic():
    checks = []
    for mode in ('EXISTING', 'UNFOLD', 'PER_FACE'):
        objects = make_linked_override(with_uv=(mode == 'EXISTING'))
        scene = bpy.context.scene
        scene.sprotile_patch_projection = 'EXISTING' if mode == 'EXISTING' else 'UNFOLD'
        scene.sprotile_patch_fit = 'FILL'
        before = source_snapshot(objects)
        original = addon.edit_mesh_objects
        try:
            # The one-representative variant matches Blender configurations
            # exposing only one linked instance in objects_in_mode.
            for order in (objects, objects[::-1], objects[:1]):
                addon.edit_mesh_objects = lambda context: order
                function = (lambda: addon.map_selected_faces_to_active(bpy.context, 'PER_FACE')) if mode == 'PER_FACE' else (
                    lambda: addon.map_selected_patches_to_active(bpy.context))
                message = expect_error(function)
                assert 'linked' in message.lower(), message
                assert source_snapshot(objects) == before
                checks.append(dict(mode=mode, representatives=len(order), error=message))
        finally:
            addon.edit_mesh_objects = original
        leave_edit()
    return dict(checks=checks, first_uv_layers='never allocated on failed new-chart/per-face batches')


def test_linked_same_size_and_missing_also_reject():
    checks = []
    for kind in ('different_image_same_size', 'missing'):
        objects = make_linked_override(kind=kind)
        bpy.context.scene.sprotile_patch_projection = 'EXISTING'
        before = source_snapshot(objects)
        message = expect_error(lambda: addon.map_selected_patches_to_active(bpy.context))
        assert 'linked' in message.lower(), message
        assert source_snapshot(objects) == before
        checks.append(dict(binding=kind, error=message))
        leave_edit()
    return checks


def test_linked_same_image_allowed():
    objects = make_linked_override(kind='same_image')
    scene = bpy.context.scene
    scene.sprotile_patch_projection = 'EXISTING'
    scene.sprotile_patch_fit = 'FILL'
    original = addon.edit_mesh_objects
    outputs = []
    try:
        for order in (objects, objects[::-1], objects[:1]):
            bm = bmesh.from_edit_mesh(objects[0].data)
            layer = bm.loops.layers.uv.active
            for face in bm.faces:
                for loop in face.loops:
                    loop[layer].uv = (loop.vert.co.x, loop.vert.co.y)
            addon.edit_mesh_objects = lambda context: order
            assert addon.map_selected_patches_to_active(bpy.context)
            result = values(list(bm.faces), layer)
            assert result != [(0., 0.), (1., 0.), (1., 1.), (0., 0.), (1., 1.), (0., 1.)]
            outputs.append(result)
    finally:
        addon.edit_mesh_objects = original
    assert all(output == outputs[0] for output in outputs)
    assert len(objects[0].data.uv_layers) == 1
    return dict(cases=len(outputs), materials='different material objects, identical image binding',
                shared_mesh='mapped once identically regardless of representatives')


run('Valid skinny Existing UVs cancel before destination collapse', test_source_valid_target_collapsed)
run('Direct mixed-face mapping preflights every destination before writes', test_direct_mixed_faces_atomic)
run('Fill Tile rescues a source too thin for Keep Proportions', test_fill_rescues_longthin)
run('Representable thin charts still map with Keep Proportions', test_representable_thin_keeps_shape)
run('Direct mapping accepts a face iterator without consuming the write pass', test_iterator_direct_mapper)
run('Multi-object Existing UV destination failure is atomic', test_multimesh_existing_atomic)
run('Native destination failure creates no initial UV layers', test_native_first_layer_allocation_atomic)
run('Pure destination plan rounds to float32 without touching source', test_pure_plan_rounded_without_mutation)
run('Conflicting linked atlas overrides cancel in both orders and representative lists', test_linked_different_atlases_atomic)
run('Linked same-size different images and missing atlas bindings also cancel', test_linked_same_size_and_missing_also_reject)
run('Linked different materials sharing one atlas map identically once', test_linked_same_image_allowed)

out = HERE / 'patch_destination_results.json'
out.write_text(json.dumps(dict(results=RESULTS), indent=2), encoding='utf-8')
print('DESTINATION_SUMMARY', sum(result['passed'] for result in RESULTS), '/', len(RESULTS))
if not all(result['passed'] for result in RESULTS):
    sys.exit(1)
