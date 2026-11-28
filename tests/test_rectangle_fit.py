"""Fit Rectangle: native tessellation, full coverage and failure atomicity."""
from pathlib import Path
import importlib.util
import json
import math
import sys
import traceback
import bpy
import bmesh
from mathutils import Matrix

HERE=Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_rectangle_tests')
addon.register()
BEVEL=[(.2,0,0),(.8,0,0),(1,.2,0),(1,.8,0),(.8,1,0),(.2,1,0),(0,.8,0),(0,.2,0)]


def make(kind='NGON'):
    bm=bmesh.new();vs=[bm.verts.new(co) for co in BEVEL]
    if kind=='NGON':bm.faces.new(vs)
    else:
        center=bm.verts.new((.5,.5,.15 if kind=='BENT' else 0))
        for i in range(8):bm.faces.new((vs[i],vs[(i+1)%8],center))
    bm.normal_update();bm.faces.ensure_lookup_table()
    return bm


def validate(bm,coords,bounds=(0,0,1,1)):
    u,v,w,h=bounds
    normalized={loop:((uv[0]-u)/w,(uv[1]-v)/h) for loop,uv in coords.items()}
    areas=[addon.uv_triangle_area(tri,normalized) for tri in bm.calc_loop_triangles()]
    assert all(abs(area)>1e-10 for area in areas),areas
    assert all(area*areas[0]>0 for area in areas),areas
    assert abs(sum(abs(area) for area in areas)/2-1)<1e-5,areas
    for corner in ((0,0),(1,0),(1,1),(0,1)):
        assert any(max(abs(a-b) for a,b in zip(uv,corner))<1e-5 for uv in normalized.values()),corner
    by_vert={}
    for loop,uv in normalized.items():
        assert all(-1e-6<=x<=1+1e-6 for x in uv)
        if loop.vert in by_vert:assert max(abs(a-b) for a,b in zip(uv,by_vert[loop.vert]))<1e-6
        by_vert[loop.vert]=uv
        if loop.edge.is_boundary:
            other=normalized[loop.link_loop_next]
            assert any(abs(uv[axis]-side)<1e-5 and abs(other[axis]-side)<1e-5 for axis in (0,1) for side in (0,1))


def test_bevel_and_triangulated():
    for kind in ('NGON','FAN','BENT'):
        for method in ('SURFACE','UNFOLD'):
            bm=make(kind)
            try:
                faces=list(bm.faces);chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),method)
                before=[tuple(v.co) for v in bm.verts]
                actual=addon.patch_tile_uvs(faces,chart,0,0,64,64,64,64,projection=method,fit_mode='RECTANGLE')
                validate(bm,actual)
                assert [tuple(v.co) for v in bm.verts]==before
            finally:bm.free()


def test_rotations_inset_and_existing():
    bm=make('FAN')
    try:
        faces=list(bm.faces);chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),'SURFACE')
        for rotation in (0,90,180,270):
            for flip in (False,True):
                actual=addon.patch_tile_uvs(faces,chart,1,1,64,32,256,128,rotation,flip,False,.5,fit_mode='RECTANGLE')
                validate(bm,actual,addon.tile_uv_bounds(1,1,64,32,256,128,.5))
        rect=addon.rectangle_patch_chart(faces,chart)
        # Reconstruct to test idempotence without the prepared-chart shortcut.
        again=addon.rectangle_patch_chart(faces,addon.PatchChart(dict(rect)))
        assert max(abs(a-b) for loop in rect for a,b in zip(rect[loop],again[loop]))<1e-7
        mirrored=addon.PatchChart({loop:(1-uv[0],uv[1]) for loop,uv in chart.items()})
        validate(bm,addon.patch_tile_uvs(faces,mirrored,0,0,64,64,64,64,projection='EXISTING',fit_mode='RECTANGLE'))
    finally:bm.free()


def test_subdivided_bevel_and_order():
    bm=bmesh.new()
    try:
        n=16
        vs={(i,j):bm.verts.new((i/n,j/n,.03*math.sin(i/n*math.pi)*math.sin(j/n*math.pi)))
            for j in range(n+1) for i in range(n+1) if (i,j) not in {(0,0),(n,0),(n,n),(0,n)}}
        for j in range(n):
            for i in range(n):
                bm.faces.new([vs[key] for key in ((i,j),(i+1,j),(i+1,j+1),(i,j+1)) if key in vs])
        bm.normal_update();faces=list(bm.faces)
        chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),'SURFACE')
        first=addon.rectangle_patch_chart(faces,chart);validate(bm,first)
        reverse=addon.rectangle_patch_chart(list(reversed(faces)),chart);validate(bm,reverse)
        assert max(abs(a-b) for loop in first for a,b in zip(first[loop],reverse[loop]))<1e-7
    finally:bm.free()


def test_destination_precision_rejects_collapse():
    bm=make('FAN')
    try:
        faces=list(bm.faces);chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),'SURFACE')
        try:addon.patch_tile_uvs(faces,chart,99999999,0,1,1,100000000,1,fit_mode='RECTANGLE')
        except ValueError as error:assert 'precision' in str(error)
        else:raise AssertionError('Float32 destination collapse must be rejected')
    finally:bm.free()


def test_unsupported_topology():
    for kind in ('TRIANGLE','HOLE','SEAM','FLIPPED','DISCONNECTED','MANY_EARS'):
        bm=make('FAN')
        try:
            if kind=='TRIANGLE':faces=[bm.faces[0]]
            elif kind=='HOLE':
                bm.free();bm=bmesh.new()
                outer=[bm.verts.new(co) for co in ((0,0,0),(1,0,0),(1,1,0),(0,1,0))]
                inner=[bm.verts.new(co) for co in ((.3,.3,0),(.7,.3,0),(.7,.7,0),(.3,.7,0))]
                for i in range(4):bm.faces.new((outer[i],outer[(i+1)%4],inner[(i+1)%4],inner[i]))
                bm.normal_update();faces=list(bm.faces)
            elif kind=='DISCONNECTED':faces=[bm.faces[0],bm.faces[4]]
            elif kind=='MANY_EARS':
                bm.free();bm=bmesh.new()
                vs=[bm.verts.new((math.cos(i*math.tau/10),math.sin(i*math.tau/10),0)) for i in range(10)]
                for i in range(0,10,2):bm.faces.new((vs[i],vs[(i+1)%10],vs[(i+2)%10]))
                bm.faces.new(vs[::2]);bm.normal_update();faces=list(bm.faces)
            else:faces=list(bm.faces)
            chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),'SURFACE')
            if kind=='SEAM':chart[next(iter(faces[0].loops))]=(.4,.4)
            if kind=='FLIPPED':
                for loop in faces[0].loops:chart[loop]=(1-chart[loop][0],chart[loop][1])
            try:addon.rectangle_patch_chart(faces,chart)
            except ValueError:pass
            else:raise AssertionError('Must reject '+kind)
        finally:bm.free()


def setup_object(kind='FAN',name='Bevelled plaque'):
    if bpy.context.object and bpy.context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    bm=make(kind);mesh=bpy.data.meshes.new(name);bm.to_mesh(mesh);bm.free()
    obj=bpy.data.objects.new(name,mesh);bpy.context.collection.objects.link(obj)
    mat=bpy.data.materials.new(name+' atlas');mat.use_nodes=True
    atlas=bpy.data.images.new(name+' tile',width=128,height=64)
    tex=mat.node_tree.nodes.new('ShaderNodeTexImage');tex.image=atlas
    shader=next(n for n in mat.node_tree.nodes if n.type=='BSDF_PRINCIPLED')
    mat.node_tree.links.new(tex.outputs['Color'],shader.inputs['Base Color']);mesh.materials.append(mat)
    obj.select_set(True);bpy.context.view_layer.objects.active=obj;bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT');bm=bmesh.from_edit_mesh(mesh);bm.faces.ensure_lookup_table();bm.faces.active=bm.faces[0]
    scene=bpy.context.scene;scene.sprotile_patch_projection='SURFACE';scene.sprotile_patch_fit='RECTANGLE'
    scene.sprotile_tile_size=64;scene.sprotile_tile_mode='FULL';scene.sprotile_active_col=scene.sprotile_active_row=0
    scene.sprotile_rotation='0';scene.sprotile_flip_u=scene.sprotile_flip_v=False;scene.sprotile_use_uv_inset=False
    return obj,bm,atlas


def test_operator_undo_and_atomicity():
    obj,bm,atlas=setup_object();name=obj.name
    tint=bm.loops.layers.float_color.new('Tint')
    for face in bm.faces:
        for loop in face.loops:loop[tint]=(.2,.3,.4,.5)
    bpy.ops.ed.undo_push(message='Before rectangular fit')
    assert bpy.ops.mesh.sprotile_map_patch()=={'FINISHED'}
    layer=bm.loops.layers.uv.active
    validate(bm,{loop:tuple(loop[layer].uv) for face in bm.faces for loop in face.loops},(0,0,.5,1))
    expected=[tuple(loop[layer].uv) for face in bm.faces for loop in face.loops]
    bpy.ops.ed.undo_push(message='After rectangular fit')
    assert bpy.ops.ed.undo()=={'FINISHED'}
    obj=bpy.data.objects[name];bm=bmesh.from_edit_mesh(obj.data);assert not bm.loops.layers.uv
    assert bpy.ops.ed.redo()=={'FINISHED'}
    obj=bpy.data.objects[name];bm=bmesh.from_edit_mesh(obj.data);layer=bm.loops.layers.uv.active
    assert [tuple(loop[layer].uv) for face in bm.faces for loop in face.loops]==expected
    tint=bm.loops.layers.float_color['Tint']
    assert all(max(abs(a-b) for a,b in zip(loop[tint],(.2,.3,.4,.5)))<1e-6 for face in bm.faces for loop in face.loops)
    # A later invalid patch must leave an earlier valid patch's first UV absent.
    good,_,_=setup_object(name='Valid batch member')
    bad,bm,_=setup_object(name='Invalid batch member')
    for face in bm.faces:face.select_set(False)
    bm.faces[0].select_set(True)
    bpy.ops.object.mode_set(mode='OBJECT');good.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    assert bpy.ops.mesh.sprotile_map_patch()=={'CANCELLED'}
    assert not bmesh.from_edit_mesh(good.data).loops.layers.uv and not bmesh.from_edit_mesh(bad.data).loops.layers.uv
    bpy.ops.object.mode_set(mode='OBJECT')


def test_blend_modes():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas=setup_object()
        layer=bm.loops.layers.uv.new('Original')
        for face in bm.faces:
            for loop in face.loops:loop[layer].uv=loop.vert.co.xy
        scene=bpy.context.scene;scene.sprotile_blend_material_mode=mode
        addon.capture_blend_tile(scene,'A',atlas);scene.sprotile_active_col=1;addon.capture_blend_tile(scene,'B',atlas)
        assert addon.apply_texture_blend(bpy.context)
        stored=addon.edit_blend_layers(obj.data,bm)
        for layer,bounds in zip((stored.a,stored.b,stored.mask),((0,0,.5,1),(.5,0,.5,1),(0,0,1,1))):
            validate(bm,{loop:tuple(addon.corner_uv(loop,layer)) for face in bm.faces for loop in face.loops},bounds)
        bpy.ops.object.mode_set(mode='OBJECT')


results=[]
for test in (test_bevel_and_triangulated,test_rotations_inset_and_existing,test_unsupported_topology,
             test_subdivided_bevel_and_order,test_destination_precision_rejects_collapse,
             test_operator_undo_and_atomicity,test_blend_modes):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True));print('PASS',test.__name__)
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(HERE/'rectangle_fit_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
