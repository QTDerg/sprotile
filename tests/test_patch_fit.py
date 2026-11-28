"""Real Blender checks for experimental Keep Proportions patch fitting.

Run blender --background --factory-startup --python-exit-code 1 --python this_file.
Checks texture-pixel proportions rather than normalized-UV proportions.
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
from mathutils import Matrix, Quaternion

HERE=Path(__file__).resolve().parent
RESULTS=[]
EPS=3e-5
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_patch_fit_test')
addon.register()
VERTICES=[(0,0,0),(3,0,0),(3,1,0),(0,1,0)]
FACES=[(0,1,2),(0,2,3)]
ATLAS=(256,128)


def run(name,function):
    try:
        detail=function()
    except Exception:
        RESULTS.append(dict(name=name,passed=False,traceback=traceback.format_exc()))
        print('FAIL:',name)
        traceback.print_exc()
    else:
        RESULTS.append(dict(name=name,passed=True,detail=detail))
        print('PASS:',name)


def make_bmesh():
    bm=bmesh.new()
    vertices=[bm.verts.new(co) for co in VERTICES]
    for face in FACES:
        bm.faces.new([vertices[i] for i in face])
    bm.normal_update()
    bm.verts.index_update()
    bm.faces.index_update()
    return bm


def bounds(values):
    return (min(uv[0] for uv in values),min(uv[1] for uv in values),
            max(uv[0] for uv in values),max(uv[1] for uv in values))


def uvs(faces,layer):
    return [tuple(loop[layer].uv) for face in faces for loop in face.loops]


def near(a,b,eps=EPS):
    assert len(a)==len(b)
    assert all(abs(x-y)<eps for x,y in zip(a,b)),(tuple(a),tuple(b))


def assert_proportional(bm,layer,pixel_tolerance=2e-4):
    by_vertex={}
    for face in bm.faces:
        for loop in face.loops:
            value=tuple(loop[layer].uv)
            if loop.vert in by_vertex:
                near(by_vertex[loop.vert],value)
            by_vertex[loop.vert]=value
    densities=[]
    for edge in bm.edges:
        first,second=edge.verts
        a,b=by_vertex[first],by_vertex[second]
        pixel_length=math.hypot((a[0]-b[0])*ATLAS[0],(a[1]-b[1])*ATLAS[1])
        world_length=(first.co-second.co).length
        densities.append(pixel_length/world_length)
    assert min(densities)>0
    relative_error=max(densities)/min(densities)-1
    assert relative_error<pixel_tolerance,('texture density differs between edges',densities,relative_error)
    return sum(densities)/len(densities)


def test_direct_keep_fit_matrix():
    bm=make_bmesh()
    try:
        layer=bm.loops.layers.uv.new('UVMap')
        faces=list(bm.faces)
        summaries=[]
        combinations=0
        for mode in ('SURFACE','VIEW','UNFOLD'):
            chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),mode,Quaternion())
            densities=[]
            for tile,rotation,flip_u,flip_v,inset in itertools.product(((32,32),(64,32)),(0,90,180,270),(False,True),(False,True),(0.,.75)):
                tw,th=tile
                addon.map_patch_to_tile(faces,layer,Matrix.Identity(4),1,1,tw,th,*ATLAS,
                                        rotation=rotation,flip_u=flip_u,flip_v=flip_v,inset_px=inset,
                                        projection=mode,view_rotation=Quaternion(),local_uvs=chart,
                                        fit_mode='KEEP_SHAPE')
                values=uvs(faces,layer)
                assert all(math.isfinite(value) for uv in values for value in uv)
                u0,v0,su,sv=addon.tile_uv_bounds(1,1,tw,th,*ATLAS,inset)
                actual=bounds(values)
                assert actual[0]>=u0-EPS and actual[1]>=v0-EPS
                assert actual[2]<=u0+su+EPS and actual[3]<=v0+sv+EPS
                near(((actual[0]+actual[2])/2,(actual[1]+actual[3])/2),(u0+su/2,v0+sv/2))
                assert abs((actual[2]-actual[0])-su)<EPS or abs((actual[3]-actual[1])-sv)<EPS,'Proportional fit should use at least one complete dimension'
                densities.append(assert_proportional(bm,layer))
                # Every rotated chart preserves its own geometric aspect in pixels.
                ratio=(actual[2]-actual[0])*ATLAS[0]/((actual[3]-actual[1])*ATLAS[1])
                expected=chart.aspect_ratio if rotation%180==0 else 1/chart.aspect_ratio
                assert abs(ratio/expected-1)<2e-4,(mode,tile,rotation,ratio,expected)
                combinations+=1
            summaries.append(dict(method=mode,cases=len(densities),minimum_density=min(densities),maximum_density=max(densities)))
        return dict(combinations=combinations,details=summaries)
    finally:
        bm.free()


def test_fill_default_remains_identical():
    assert bpy.context.scene.sprotile_patch_fit=='FILL','Existing default behavior changed'
    bm=make_bmesh()
    try:
        layer=bm.loops.layers.uv.new('UVMap')
        faces=list(bm.faces)
        checks=0
        for mode in ('SURFACE','VIEW','UNFOLD'):
            chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),mode,Quaternion())
            for tile,rotation,flip_u,flip_v in itertools.product(((32,32),(64,32)),(0,90,180,270),(False,True),(False,True)):
                kwargs=dict(rotation=rotation,flip_u=flip_u,flip_v=flip_v,inset_px=.75,
                            projection=mode,view_rotation=Quaternion(),local_uvs=chart)
                addon.map_patch_to_tile(faces,layer,Matrix.Identity(4),1,1,*tile,*ATLAS,**kwargs)
                implicit=uvs(faces,layer)
                addon.map_patch_to_tile(faces,layer,Matrix.Identity(4),1,1,*tile,*ATLAS,fit_mode='FILL',**kwargs)
                explicit=uvs(faces,layer)
                assert implicit==explicit
                u0,v0,su,sv=addon.tile_uv_bounds(1,1,*tile,*ATLAS,.75)
                near(bounds(explicit),(u0,v0,u0+su,v0+sv))
                for face in faces:
                    for loop in face.loops:
                        u,v=addon.apply_tile_transform(*chart[loop],rotation,flip_u,flip_v)
                        near(loop[layer].uv,(u0+u*su,v0+v*sv))
                checks+=1
        return dict(combinations=checks,default='FILL',coordinates='identical to original per-axis fit')
    finally:
        bm.free()


def test_excessive_inset_keeps_center_and_proportions():
    bm=make_bmesh()
    try:
        layer=bm.loops.layers.uv.new('UVMap')
        faces=list(bm.faces)
        chart=addon.patch_loop_uvs(faces,Matrix.Identity(4),'SURFACE')
        out=[]
        for tile,rotation in itertools.product(((32,32),(64,32)),(0,90,180,270)):
            addon.map_patch_to_tile(faces,layer,Matrix.Identity(4),1,1,*tile,*ATLAS,
                                    rotation=rotation,inset_px=999.,local_uvs=chart,fit_mode='KEEP_SHAPE')
            actual=bounds(uvs(faces,layer))
            density=assert_proportional(bm,layer,pixel_tolerance=.001)
            u0,v0,su,sv=addon.tile_uv_bounds(1,1,*tile,*ATLAS,999.)
            near(((actual[0]+actual[2])/2,(actual[1]+actual[3])/2),(u0+su/2,v0+sv/2))
            out.append(dict(tile=tile,rotation=rotation,pixels_per_unit=density))
        return out
    finally:
        bm.free()


def leave_edit():
    if bpy.context.object and bpy.context.object.mode!='OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def test_operator_keeps_metadata_and_existing_data():
    image=bpy.data.images.new('Keep proportions test atlas',width=ATLAS[0],height=ATLAS[1])
    material=bpy.data.materials.new('Keep proportions test material')
    material.use_nodes=True
    material.node_tree.nodes.new('ShaderNodeTexImage').image=image
    screen=bpy.context.screen
    area=next(area for area in screen.areas if area.type=='VIEW_3D')
    area.spaces.active.region_3d.view_rotation=Quaternion()
    outputs=[]
    for mode,existing_uvs,tile_mode,rotation in itertools.product(('SURFACE','VIEW','UNFOLD'),(False,True),('FULL','HALF_WIDE'),(0,90)):
        leave_edit()
        bpy.ops.object.select_all(action='DESELECT')
        mesh=bpy.data.meshes.new('Keep proportions real mesh')
        mesh.from_pydata(VERTICES,[],FACES)
        mesh.materials.append(material)
        if existing_uvs:
            first=mesh.uv_layers.new(name='Keep First')
            second=mesh.uv_layers.new(name='Paint Second')
            for item in first.data:
                item.uv=(.123,.456)
            for item in second.data:
                item.uv=(.8,.9)
            mesh.uv_layers.active_index=1
        obj=bpy.data.objects.new('Keep proportions real object',mesh)
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
        bpy.context.view_layer.objects.active=obj
        bpy.ops.object.mode_set(mode='EDIT')
        bm=bmesh.from_edit_mesh(mesh)
        for face in bm.faces:
            face.select_set(True)
        tint=bm.loops.layers.float_color.new('Tint')
        for face in bm.faces:
            for loop in face.loops:
                loop[tint]=(.1,.2,.3,1.)
                if existing_uvs:
                    loop[bm.loops.layers.uv.active].pin_uv=True
        geometry_before=tuple(tuple(vertex.co) for vertex in bm.verts)
        scene=bpy.context.scene
        scene.sprotile_tile_size=64
        scene.sprotile_tile_mode=tile_mode
        scene.sprotile_patch_projection=mode
        scene.sprotile_patch_fit='KEEP_SHAPE'
        scene.sprotile_rotation=str(rotation)
        scene.sprotile_active_col=1
        scene.sprotile_active_row=1
        scene.sprotile_use_uv_inset=True
        scene.sprotile_uv_inset_px=.75
        with bpy.context.temp_override(area=area):
            assert addon.map_selected_patches_to_active(bpy.context)
        bm=bmesh.from_edit_mesh(mesh)
        assert tuple(tuple(vertex.co) for vertex in bm.verts)==geometry_before
        assert len(bm.loops.layers.uv)==(2 if existing_uvs else 1)
        active=bm.loops.layers.uv.active
        density=assert_proportional(bm,active)
        tint=bm.loops.layers.float_color['Tint']
        if existing_uvs:
            assert active.name=='Paint Second'
            keep=bm.loops.layers.uv['Keep First']
            for face in bm.faces:
                for loop in face.loops:
                    near(loop[keep].uv,(.123,.456))
                    assert loop[active].pin_uv
        for face in bm.faces:
            for loop in face.loops:
                near(loop[tint],(.1,.2,.3,1.))
        first_mapping=uvs(list(bm.faces),active)
        with bpy.context.temp_override(area=area):
            assert addon.map_selected_patches_to_active(bpy.context)
        assert first_mapping==uvs(list(bm.faces),active),'Repeated fitting drifted'
        outputs.append(dict(method=mode,had_uvs=existing_uvs,tile_mode=tile_mode,rotation=rotation,density=density))
        leave_edit()
        bpy.data.objects.remove(obj,do_unlink=True)
        bpy.data.meshes.remove(mesh)
    return dict(combinations=len(outputs),details=outputs)


run('Keep Proportions preserves pixel density across square/rectangular tiles, all rotations and flips',test_direct_keep_fit_matrix)
run('Default Fill Tile UVs remain exactly identical',test_fill_default_remains_identical)
run('Clamped oversized inset remains centered and proportional',test_excessive_inset_keeps_center_and_proportions)
run('Real first/second UV layers retain aspect metadata, geometry, pins and Tint in every method',test_operator_keeps_metadata_and_existing_data)
(HERE/'patch_fit_results.json').write_text(json.dumps(RESULTS,indent=2),encoding='utf8')
leave_edit()
addon.unregister()
if not all(item['passed'] for item in RESULTS):
    raise AssertionError('Patch fit tests failed; see patch_fit_results.json')
print('All',len(RESULTS),'patch fit check groups passed.')
