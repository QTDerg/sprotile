"""Hostile real-Blender checks for Sprotile's patch coordinate planning.

Run Blender --background --factory-startup --python-exit-code 1 --python this_file.
All geometry is disposable. The user's running Blender and installed addon are untouched.
"""
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import json
import math
import random
import sys
import traceback

import bpy
import bmesh
from mathutils import Matrix, Quaternion

HERE = Path(__file__).resolve().parent
RESULTS = []
EPS = 2e-5
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_adversarial_test')
addon.register()

SQUARE = ([(0,0,0),(1,0,0),(1,1,0),(0,1,0)], [(0,1,2),(0,2,3)])
TETRA = ([(0,0,0),(1,0,0),(0,1,0),(0,0,1)],[(0,2,1),(0,1,3),(1,2,3),(2,0,3)])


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


def mesh(geometry=SQUARE):
    bm = bmesh.new()
    vs = [bm.verts.new(co) for co in geometry[0]]
    for indices in geometry[1]:
        bm.faces.new([vs[i] for i in indices])
    bm.verts.index_update()
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    return bm


def snapshot():
    c = bpy.context
    return (c.scene.as_pointer(), c.view_layer.as_pointer(), c.mode,
            c.object.as_pointer() if c.object else None,
            tuple(sorted(o.as_pointer() for o in c.selected_objects)),
            tuple(tuple(sorted(item.as_pointer() for item in getattr(bpy.data, attr)))
                  for attr in ('scenes','objects','meshes')))


def chart_values(faces, chart):
    return tuple(tuple(chart[loop]) for face in faces for loop in face.loops)


def validate(faces, chart):
    values = chart_values(faces, chart)
    assert len(values) == sum(len(f.loops) for f in faces)
    assert all(math.isfinite(v) and -EPS <= v <= 1+EPS for uv in values for v in uv), values
    for dimension in range(2):
        assert abs(min(uv[dimension] for uv in values)) < EPS
        assert abs(max(uv[dimension] for uv in values)-1) < EPS
    return values


def near(a,b):
    assert len(a) == len(b)
    assert all(abs(x-y) < EPS for uv,other in zip(a,b) for x,y in zip(uv,other)), (a,b)


def expect_rejected(bm, transform, mode, message=None):
    before = snapshot()
    try:
        addon.patch_loop_uvs(list(bm.faces), transform, mode, Quaternion())
    except ValueError as exc:
        if message:
            assert message in str(exc), str(exc)
        assert snapshot() == before, 'Rejected plan leaked data or changed Blender context'
        return str(exc)
    raise AssertionError('Invalid patch unexpectedly accepted')


def test_transform_invariance():
    bm = mesh()
    try:
        faces = list(bm.faces)
        results = []
        for method in ('SURFACE','VIEW','UNFOLD'):
            reference = validate(faces, addon.patch_loop_uvs(faces, Matrix.Identity(4), method, Quaternion()))
            for exponent in (-30,-18,-12,0,12,18,30):
                transform = Matrix.Diagonal((10.**exponent,10.**exponent,10.**exponent,1.))
                transform.translation = (1e15,-1e15,1e15)
                before = snapshot()
                actual = validate(faces, addon.patch_loop_uvs(faces, transform, method, Quaternion()))
                near(reference,actual)
                assert snapshot() == before
                results.append(dict(method=method, scale_exponent=exponent, translation=1e15))
        return results
    finally:
        bm.free()


def test_local_coordinate_extremes():
    checked=[]
    for exponent in (-30,30):
        geometry = ([tuple(component*10.**exponent for component in co) for co in SQUARE[0]],SQUARE[1])
        bm = mesh(geometry)
        try:
            faces=list(bm.faces)
            for mode in ('SURFACE','VIEW','UNFOLD'):
                validate(faces, addon.patch_loop_uvs(faces,Matrix.Identity(4),mode,Quaternion()))
                checked.append(dict(method=mode, vertex_exponent=exponent))
        finally:
            bm.free()
    return checked


def test_negative_nonuniform_shear():
    bm=mesh()
    try:
        faces=list(bm.faces)
        transform=Matrix(((-2,.3,.4,1e12),(0,3,.2,-1e12),(0,0,.7,1e12),(0,0,0,1)))
        details=[]
        for mode in ('SURFACE','VIEW','UNFOLD'):
            chart=addon.patch_loop_uvs(faces,transform,mode,Quaternion())
            values=validate(faces,chart)
            for edge in bm.edges:
                if len(edge.link_faces)==2:
                    for vertex in edge.verts:
                        uv=[chart[next(loop for loop in face.loops if loop.vert==vertex)] for face in edge.link_faces]
                        near((uv[0],),(uv[1],))
            details.append(dict(method=mode, loops=len(values)))
        return details
    finally:
        bm.free()


def test_zero_scale_rejection():
    bm=mesh()
    try:
        return {mode: expect_rejected(bm,Matrix.Diagonal((0,0,0,1)),mode)
                for mode in ('SURFACE','VIEW','UNFOLD')}
    finally:
        bm.free()


def test_nonfinite_rejection():
    bm=mesh()
    try:
        cases=[]
        for invalid in (float('nan'),float('inf')):
            transform=Matrix.Identity(4)
            transform[0][0]=invalid
            for mode in ('SURFACE','VIEW','UNFOLD'):
                cases.append(expect_rejected(bm,transform,mode,'invalid coordinates'))
        return cases
    finally:
        bm.free()


def test_degenerate_and_nonmanifold():
    cases=[('zero-area face', ([(0,0,0),(1,0,0),(2,0,0)],[(0,1,2)]),'zero-area'),
           ('three faces sharing an edge', ([(0,0,0),(1,0,0),(0,1,0),(0,0,1),(0,-1,0)],[(0,1,2),(1,0,3),(0,1,4)]),'manifold'),
           ('closed patch without seam',TETRA,'Closed patches')]
    out=[]
    for name,geometry,message in cases:
        bm=mesh(geometry)
        try:
            out.append(dict(case=name,error=expect_rejected(bm,Matrix.Identity(4),'UNFOLD',message)))
        finally:
            bm.free()
    return out


def test_concave_ngons():
    # L-shaped polygon and a deeply concave arrow, both valid simple ngons.
    shapes=[[(0,0,0),(2,0,0),(2,1,0),(1,1,0),(1,2,0),(0,2,0)],
            [(0,0,0),(3,1,0),(0,2,0),(1,1,0)]]
    counts=[]
    for vertices in shapes:
        bm=mesh((vertices,[tuple(range(len(vertices)))]))
        try:
            faces=list(bm.faces)
            for mode in ('SURFACE','VIEW','UNFOLD'):
                validate(faces,addon.patch_loop_uvs(faces,Matrix.Identity(4),mode,Quaternion()))
                counts.append(dict(method=mode, corners=len(vertices)))
        finally:
            bm.free()
    return counts


def test_seamed_closed_surface():
    bm=mesh(TETRA)
    try:
        for edge in bm.edges:
            edge.seam=any(vertex.index==0 for vertex in edge.verts)
        before=snapshot()
        faces=list(bm.faces)
        chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),'UNFOLD')
        validate(faces,chart)
        assert snapshot()==before
        split=False
        for edge in bm.edges:
            for vertex in edge.verts:
                values=[chart[next(loop for loop in face.loops if loop.vert==vertex)] for face in edge.link_faces]
                if edge.seam and math.dist(*values)>EPS:
                    split=True
                elif not edge.seam:
                    near((values[0],),(values[1],))
        assert split,'Marked cut was ignored'
        return 'Seam loops split only across marked edges; temporary data cleaned up.'
    finally:
        bm.free()


def test_injected_solver_failure_cleanup():
    bm=mesh()
    # Limit the simulated solver failure to the mapping module. Blender also
    # runs dependency graph handlers during the temporary scene's lifetime.
    mapping = addon.mapping
    original_bpy = mapping.bpy
    def broken_unwrap(*args,**kwargs):
        raise RuntimeError('Adversarially injected native solver failure')
    mapping.bpy = SimpleNamespace(data=bpy.data, context=bpy.context,
                                  ops=SimpleNamespace(object=bpy.ops.object, mesh=bpy.ops.mesh,
                                                      uv=SimpleNamespace(unwrap=broken_unwrap)))
    try:
        return expect_rejected(bm,Matrix.Identity(4),'UNFOLD','Could not unfold')
    finally:
        mapping.bpy = original_bpy
        bm.free()


def test_fitted_chart_extremes():
    results=[]
    for shift,scale in ((1e12,1.),(0.,1e-30),(0.,1e30)):
        chart={i:(shift+scale*uv[0],shift+scale*uv[1]) for i,uv in enumerate(((0,0),(1,0),(1,1),(0,1)))}
        actual=addon.fit_patch_chart(chart)
        assert all(math.isfinite(v) and -EPS<=v<=1+EPS for uv in actual.values() for v in uv)
        results.append(dict(offset=shift,scale=scale))
    for chart in ({0:(0.,0.)},{0:(0.,0.),1:(1.,1.)},{0:(float('nan'),0.)}):
        try:
            addon.fit_patch_chart(chart)
        except ValueError:
            pass
        else:
            raise AssertionError('Collapsed/invalid standalone chart accepted')
    return results


def strip_geometry(seed):
    rng=random.Random(seed)
    y=z=angle=0.
    vertices=[(0,y,z),(1,y,z)]
    for segment in range(8):
        angle+=rng.uniform(-1.3,1.3)
        length=rng.uniform(.2,2.)
        y+=math.cos(angle)*length
        z+=math.sin(angle)*length
        vertices.extend([(0,y,z),(1,y,z)])
    faces=[]
    for i in range(8):
        a,b,c,d=2*i,2*i+1,2*i+3,2*i+2
        faces.extend(((a,b,d),(b,c,d)) if rng.random()<.5 else ((a,b,c),(a,c,d)))
    return vertices,faces


def test_seeded_folded_strips():
    details=[]
    for seed in range(12):
        bm=mesh(strip_geometry(seed))
        try:
            faces=list(bm.faces)
            chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),'UNFOLD')
            validate(faces,chart)
            total_area=0.
            for face in faces:
                uv=[chart[loop] for loop in face.loops]
                signed=sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(uv,uv[1:]+uv[:1]))/2
                assert abs(signed)>1e-8
                total_area+=abs(signed)
            assert abs(total_area-1)<1e-3,(seed,total_area)
            details.append(dict(seed=seed, triangles=len(faces), uv_area=total_area))
        finally:
            bm.free()
    return details


def test_repeated_unfold_no_growth():
    bm=mesh(strip_geometry(23))
    try:
        before=snapshot()
        faces=list(bm.faces)
        reference=None
        for _ in range(25):
            current=validate(faces,addon.patch_loop_uvs(faces,Matrix.Identity(4),'UNFOLD'))
            if reference is not None:
                near(reference,current)
            reference=current
            assert snapshot()==before
        return '25 identical unfold plans; no temporary scenes, meshes, objects or context drift.'
    finally:
        bm.free()


def test_second_uv_layer_and_first_uv_allocation():
    if bpy.context.object and bpy.context.object.mode!='OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    geometry=strip_geometry(7)
    image=bpy.data.images.new('Adversarial atlas',width=128,height=128)
    material=bpy.data.materials.new('Adversarial atlas material')
    material.use_nodes=True
    node=material.node_tree.nodes.new('ShaderNodeTexImage')
    node.image=image
    outputs=[]
    for has_uv in (False,True):
        data=bpy.data.meshes.new('Adversarial edit mesh')
        data.from_pydata(geometry[0],[],geometry[1])
        obj=bpy.data.objects.new('Adversarial edit object',data)
        bpy.context.collection.objects.link(obj)
        data.materials.append(material)
        if has_uv:
            first=data.uv_layers.new(name='Keep First')
            second=data.uv_layers.new(name='Paint Second')
            for item in first.data:
                item.uv=(.123,.456)
            for item in second.data:
                item.uv=(.8,.9)
            data.uv_layers.active_index=1
        obj.select_set(True)
        bpy.context.view_layer.objects.active=obj
        bpy.ops.object.mode_set(mode='EDIT')
        bm=bmesh.from_edit_mesh(data)
        for face in bm.faces:
            face.select_set(True)
        tint=bm.loops.layers.float_color.new('Tint')
        for face in bm.faces:
            for loop in face.loops:
                loop[tint]=(.1,.2,.3,1.)
        scene=bpy.context.scene
        scene.sprotile_patch_projection='UNFOLD'
        scene.sprotile_tile_size=32
        scene.sprotile_active_col=1
        scene.sprotile_active_row=1
        before=snapshot()
        for _ in range(5):
            assert addon.map_selected_patches_to_active(bpy.context)
        assert snapshot()==before
        bm=bmesh.from_edit_mesh(data)
        assert len(bm.loops.layers.uv)==(2 if has_uv else 1)
        if has_uv:
            assert bm.loops.layers.uv.active.name=='Paint Second'
            first=bm.loops.layers.uv['Keep First']
            for face in bm.faces:
                for loop in face.loops:
                    near((tuple(loop[first].uv),),((.123,.456),))
        for face in bm.faces:
            for loop in face.loops:
                assert all(abs(v-e)<EPS for v,e in zip(loop[tint],(.1,.2,.3,1.)))
        bpy.ops.object.mode_set(mode='OBJECT')
        obj.select_set(False)
        outputs.append(dict(initial_uv_layers=2 if has_uv else 0, mappings=5))
    return outputs


def test_aspect_metadata():
    bm=mesh(([(0,0,0),(3,0,0),(3,1,0),(0,1,0)],SQUARE[1]))
    try:
        faces=list(bm.faces)
        out=[]
        for mode in ('SURFACE','VIEW','UNFOLD'):
            chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),mode,Quaternion())
            assert isinstance(chart,dict), 'PatchChart must retain dict compatibility'
            assert isinstance(chart,addon.PatchChart)
            validate(faces,chart)
            assert abs(max(chart.aspect_ratio,1/chart.aspect_ratio)-3)<1e-4, chart.aspect_ratio
            out.append(dict(method=mode,aspect_ratio=chart.aspect_ratio))
        assert addon.PatchChart({}).aspect_ratio==1.
        return out
    finally:
        bm.free()


def test_linked_and_independent_multiedit():
    if bpy.context.object and bpy.context.object.mode!='OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    image=bpy.data.images.new('Multi-edit hostile atlas',width=64,height=64)
    material=bpy.data.materials.new('Multi-edit hostile material')
    material.use_nodes=True
    material.node_tree.nodes.new('ShaderNodeTexImage').image=image
    objects=[]
    for i in range(3):
        if i==1:
            data=objects[0].data
        else:
            data=bpy.data.meshes.new('Multi-edit hostile mesh')
            data.from_pydata(SQUARE[0],[],SQUARE[1])
            data.materials.append(material)
        obj=bpy.data.objects.new('Multi-edit hostile object',data)
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
        objects.append(obj)
    bpy.context.view_layer.objects.active=objects[0]
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.context.scene.sprotile_patch_projection='UNFOLD'
    bpy.context.scene.sprotile_tile_size=32
    calls=[]
    original=addon.patch_loop_uvs
    def count_chart(*args,**kwargs):
        calls.append(1)
        return original(*args,**kwargs)
    addon.patch_loop_uvs=count_chart
    before=snapshot()
    try:
        assert addon.map_selected_patches_to_active(bpy.context)
    finally:
        addon.patch_loop_uvs=original
    assert len(calls)==2, ('Shared mesh must be planned once',len(calls))
    assert snapshot()==before
    for obj in (objects[0],objects[2]):
        bm=bmesh.from_edit_mesh(obj.data)
        assert len(bm.loops.layers.uv)==1
        layer=bm.loops.layers.uv.active
        assert all(math.isfinite(v) for face in bm.faces for loop in face.loops for v in loop[layer].uv)
    bpy.ops.object.mode_set(mode='OBJECT')
    return 'Three selected instances / two unique meshes: one chart and one initial UV layer per mesh.'


run('Translation and uniform scale invariance in all three methods',test_transform_invariance)
run('Tiny and huge local vertex coordinates',test_local_coordinate_extremes)
run('Negative/nonuniform object scale and shear keep shared UVs continuous',test_negative_nonuniform_shear)
run('Zero object scale cancels cleanly',test_zero_scale_rejection)
run('NaN and infinite object matrices cancel cleanly',test_nonfinite_rejection)
run('Degenerate, nonmanifold and closed geometry reject without mutation',test_degenerate_and_nonmanifold)
run('Concave ngons stay finite in all mapping methods',test_concave_ngons)
run('Marked cuts on a closed surface preserve per-corner seams',test_seamed_closed_surface)
run('Injected native solver failure restores context and cleans every temporary datablock',test_injected_solver_failure_cleanup)
run('Bounding-box fitter survives extreme chart offsets and scales',test_fitted_chart_extremes)
run('Twelve seeded twisted strips with alternating triangle diagonals',test_seeded_folded_strips)
run('Repeated native unfolding does not accumulate scene/object/mesh data',test_repeated_unfold_no_growth)
run('First UV allocation and second-active UV layer preserve Tint and other UVs',test_second_uv_layer_and_first_uv_allocation)
run('PatchChart retains shape proportions without changing normalized default UVs',test_aspect_metadata)
run('Linked instances and independent meshes can be mapped together',test_linked_and_independent_multiedit)

(HERE/'adversarial_uv_results.json').write_text(json.dumps(RESULTS,indent=2),encoding='utf8')
addon.unregister()
if not all(item['passed'] for item in RESULTS):
    raise AssertionError('Adversarial UV checks failed; see adversarial_uv_results.json')
print('All',len(RESULTS),'adversarial UV check groups passed.')
