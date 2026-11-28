"""Native unwrap seam/island and allocation-failure regressions in real Blender.

Pass --baseline followed by a historical single-file source to compare it.
"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import importlib.util
import json
import math
import sys
import traceback

import bpy
import bmesh
from mathutils import Matrix

HERE = Path(__file__).resolve().parent
BASELINE = '--baseline' in sys.argv
if BASELINE:   # the old single-file release
    spec = importlib.util.spec_from_file_location('sprotile_patch_seams', sys.argv[sys.argv.index('--baseline') + 1])
    addon = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = addon
    spec.loader.exec_module(addon)
else:
    sys.path.insert(0, str(HERE))
    import sprotile_loader
    addon = sprotile_loader.load('sprotile_patch_seams')
RESULTS = []
EPS = 3e-5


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


def fixture(vertices, faces, seams=()):
    bm = bmesh.new()
    verts = [bm.verts.new(vertex) for vertex in vertices]
    for face in faces:
        bm.faces.new([verts[index] for index in face])
    bm.verts.index_update()
    bm.faces.index_update()
    for edge in bm.edges:
        edge.seam = tuple(sorted(vertex.index for vertex in edge.verts)) in seams
    return bm


def datablocks():
    return {name: set(item.as_pointer() for item in getattr(bpy.data, name))
            for name in ('scenes', 'objects', 'meshes')}


def remove_new_datablocks(before):
    # The baseline intentionally leaks allocations. Clean those after measuring
    # the failure so the next independent case still starts from the same state.
    for name in ('objects', 'meshes', 'scenes'):
        collection = getattr(bpy.data, name)
        for item in list(collection):
            if item.as_pointer() not in before[name]:
                collection.remove(item, do_unlink=True)


def context_state():
    return (bpy.context.scene.as_pointer(), bpy.context.view_layer.as_pointer(),
            bpy.context.mode, bpy.context.object.as_pointer() if bpy.context.object else None,
            tuple(obj.as_pointer() for obj in bpy.context.selected_objects))


class FailAllocation:
    def __init__(self, collection, exception):
        self.collection, self.exception = collection, exception

    def __getattr__(self, name):
        return getattr(self.collection, name)

    def new(self, *args, **kwargs):
        raise self.exception('Injected allocation exhaustion')


def allocation_failure(collection_name, exception_type):
    before = datablocks()
    original_context = context_state()
    bm = fixture([(0,0,0), (1,0,0), (0,1,0)], [(0,1,2)])
    collections = {name: getattr(bpy.data, name) for name in ('scenes', 'objects', 'meshes')}
    collections[collection_name] = FailAllocation(collections[collection_name], exception_type)
    proxy = SimpleNamespace(data=SimpleNamespace(**collections), context=bpy.context, ops=bpy.ops)
    caught = None
    try:
        with patch.object(addon, 'bpy', proxy):
            try:
                addon.unfold_patch_loop_uvs(list(bm.faces), Matrix.Identity(4))
            except (ValueError, RuntimeError, MemoryError) as error:
                caught = error
        assert caught is not None, 'Injected allocation did not abort unfolding'
        leaked = {name: len(datablocks()[name] - before[name]) for name in before}
        assert not any(leaked.values()), ('Temporary unwrap data leaked after an allocation error', leaked)
        assert context_state() == original_context, 'Allocation failure changed the active edit context'
        if exception_type is RuntimeError:
            assert isinstance(caught, ValueError), 'Native setup failure did not become a mapping error'
        return dict(failed_collection=collection_name, exception=exception_type.__name__, leaked=leaked)
    finally:
        bm.free()
        remove_new_datablocks(before)


def signed_area(polygon):
    return sum(a[0]*b[1] - b[0]*a[1]
               for a,b in zip(polygon, polygon[1:] + polygon[:1])) * .5


def cross(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def intersection_area(first, second):
    output = list(first)
    winding = 1 if signed_area(second) >= 0 else -1
    for a,b in zip(second, second[1:] + second[:1]):
        source, output = output, []
        if not source:
            break
        previous = source[-1]
        previous_side = winding * cross(a,b,previous)
        for current in source:
            side = winding * cross(a,b,current)
            if (side >= 0) != (previous_side >= 0):
                fraction = previous_side / (previous_side-side)
                output.append(tuple(previous[k] + fraction*(current[k]-previous[k]) for k in (0,1)))
            if side >= 0:
                output.append(current)
            previous, previous_side = current, side
    return abs(signed_area(output)) if len(output) >= 3 else 0


def inspect_chart(bm, chart, overlap=True):
    triangles = []
    splits = 0
    for face in bm.faces:
        uv = [chart[loop] for loop in face.loops]
        assert all(math.isfinite(value) and -EPS <= value <= 1+EPS for point in uv for value in point)
        for i in range(1,len(uv)-1):
            triangle = [uv[0], uv[i], uv[i+1]]
            assert abs(signed_area(triangle)) > 1e-10
            triangles.append(triangle)
    for edge in bm.edges:
        if len(edge.link_faces) != 2:
            continue
        for vertex in edge.verts:
            values = [chart[next(loop for loop in face.loops if loop.vert == vertex)]
                      for face in edge.link_faces]
            if edge.seam:
                splits += math.dist(*values) > EPS
            else:
                assert math.dist(*values) <= EPS, 'Native unwrap tore an unmarked edge'
    area = sum(abs(signed_area(triangle)) for triangle in triangles)
    assert area <= 1 + EPS, ('UV charts cover the tile more than once', area)
    max_overlap = 0.0
    if overlap:
        # Bounded adversarial fixtures only. No quadratic production check.
        max_overlap = max((intersection_area(a,b) for i,a in enumerate(triangles)
                           for b in triangles[i+1:]), default=0.0)
        assert max_overlap < EPS, ('Unwrapped faces overlap', max_overlap)
    return dict(triangles=len(triangles), area=area, seam_corner_splits=splits,
                maximum_triangle_overlap=max_overlap)


def cylinder_geometry(segments=16, rows=8):
    vertices = [(math.cos(i*math.tau/segments), math.sin(i*math.tau/segments), z*.37)
                for z in range(rows+1) for i in range(segments)]
    faces = [(z*segments+i, z*segments+(i+1)%segments,
              (z+1)*segments+(i+1)%segments, (z+1)*segments+i)
             for z in range(rows) for i in range(segments)]
    seams = tuple((z*segments, (z+1)*segments) for z in range(rows))
    return vertices, faces, seams


def test_long_tube_seam():
    bm = fixture(*cylinder_geometry())
    try:
        chart = addon.unfold_patch_loop_uvs(list(bm.faces), Matrix.Identity(4))
        result = inspect_chart(bm, chart)
        assert result['seam_corner_splits'] > 0
        assert abs(result['area'] - 1) < EPS
        return result
    finally:
        bm.free()


def test_many_islands():
    vertices, faces, _ = cylinder_geometry(segments=8, rows=4)
    bm = fixture(vertices, faces)
    try:
        for edge in bm.edges:
            edge.seam = True
        chart = addon.unfold_patch_loop_uvs(list(bm.faces), Matrix.Identity(4))
        result = inspect_chart(bm, chart)
        assert result['seam_corner_splits'] > 0
        return result
    finally:
        bm.free()


def test_annulus_hole():
    n = 16
    vertices = [(r*math.cos(i*math.tau/n), r*math.sin(i*math.tau/n), 0)
                for r in (1,2) for i in range(n)]
    faces = [(i,(i+1)%n,(i+1)%n+n,i+n) for i in range(n)]
    bm = fixture(vertices,faces)
    try:
        chart = addon.unfold_patch_loop_uvs(list(bm.faces), Matrix.Identity(4))
        result = inspect_chart(bm,chart)
        assert .2 < result['area'] < .9, 'Annulus hole was filled or chart collapsed'
        return result
    finally:
        bm.free()


def test_reversed_winding():
    bm = fixture([(0,0,0),(1,0,0),(1,1,0),(0,1,0)], [(0,1,2),(3,2,0)])
    try:
        chart = addon.unfold_patch_loop_uvs(list(bm.faces),Matrix.Identity(4))
        result = inspect_chart(bm,chart)
        assert abs(result['area']-1) < EPS
        return result
    finally:
        bm.free()


def test_bad_source_uv_and_pins():
    bm = fixture(*cylinder_geometry(segments=8,rows=2))
    try:
        uv = bm.loops.layers.uv.new('Authored UV')
        for face in bm.faces:
            for loop in face.loops:
                loop[uv].uv = (float('nan'), float('inf'))
                loop[uv].pin_uv = True
        seams_before = tuple(edge.seam for edge in bm.edges)
        chart = addon.unfold_patch_loop_uvs(list(bm.faces),Matrix.Identity(4))
        result = inspect_chart(bm,chart)
        assert seams_before == tuple(edge.seam for edge in bm.edges)
        assert list(bm.loops.layers.uv.keys()) == ['Authored UV']
        for face in bm.faces:
            for loop in face.loops:
                assert math.isnan(loop[uv].uv.x) and math.isinf(loop[uv].uv.y)
                assert loop[uv].pin_uv
        return result
    finally:
        bm.free()


def test_fake_finished_solver():
    bm = fixture([(0,0,0),(1,0,0),(0,1,0)],[(0,1,2)])
    before = datablocks()
    def false_finished(*args, **kwargs):
        temp_bm = bmesh.from_edit_mesh(bpy.context.edit_object.data)
        uv = temp_bm.loops.layers.uv.active
        for face in temp_bm.faces:
            for loop in face.loops:
                loop[uv].uv = (0,0)
        return {'FINISHED'}
    proxy = SimpleNamespace(data=bpy.data, context=bpy.context,
                            ops=SimpleNamespace(object=bpy.ops.object, mesh=bpy.ops.mesh,
                                                uv=SimpleNamespace(unwrap=false_finished)))
    caught = None
    try:
        with patch.object(addon,'bpy',proxy):
            try:
                addon.unfold_patch_loop_uvs(list(bm.faces),Matrix.Identity(4))
            except ValueError as error:
                caught = str(error)
        assert caught and 'collapsed' in caught.lower(), 'A false FINISHED result published zero UVs'
        assert before == datablocks(), 'False FINISHED leaked temporary native mesh'
        return caught
    finally:
        bm.free()
        remove_new_datablocks(before)


for collection_name in ('scenes','meshes','objects'):
    for error_type in (RuntimeError,MemoryError):
        run('Native allocation cleanup: '+collection_name+' '+error_type.__name__,
            lambda name=collection_name,error=error_type: allocation_failure(name,error))
run('Long tube with marked longitudinal seam fills one tile',test_long_tube_seam)
run('Many seams create packed non-overlapping islands',test_many_islands)
run('Annulus hole remains open without implicit cuts',test_annulus_hole)
run('Reversed source face winding remains continuous',test_reversed_winding)
run('Unfold ignores source UV coordinates and pins while preserving both',test_bad_source_uv_and_pins)
run('False FINISHED solver output is rejected and cleaned',test_fake_finished_solver)
report = HERE / ('patch_seam_edges_before.json' if BASELINE else 'patch_seam_edges_results.json')
report.write_text(json.dumps(RESULTS,indent=2),encoding='utf-8')
print('SEAM_EDGE_SUMMARY',sum(result['passed'] for result in RESULTS),'/',len(RESULTS))
if not all(result['passed'] for result in RESULTS):
    raise AssertionError('Native seam/allocation regressions failed; see '+str(report))
