"""Feedback reproductions: cyclic face order and nonrectangular patch coverage."""
from pathlib import Path
import importlib.util
import json
import sys
import traceback
import bpy
import bmesh
from mathutils import Matrix

HERE=Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_upright_tests')
addon.register()


def mapped(verts, order, transform=Matrix.Identity(4), rotation=0):
    bm=bmesh.new()
    try:
        vertices=[bm.verts.new(co) for co in verts]
        face=bm.faces.new([vertices[i] for i in order]);bm.normal_update()
        uv=bm.loops.layers.uv.new('UVMap')
        kwargs={'matrix_world':transform} if hasattr(addon,'upright_face_uvs') else {}
        addon.map_face_to_tile(face,uv,0,0,64,64,64,64,rotation=rotation,**kwargs)
        return {tuple(loop.vert.co):tuple(loop[uv].uv) for loop in face.loops}
    finally:bm.free()


def test_cyclic_wall_quad():
    verts=[(-1,0,-1),(1,0,-1),(1,0,1),(-1,0,1)]
    first=mapped(verts,[0,1,2,3])
    assert first[verts[0]]==(0,0) and first[verts[2]]==(1,1)
    for offset in range(1,4):
        assert mapped(verts,[(i+offset)%4 for i in range(4)])==first,'Face loop order rotated the tile'


def test_cyclic_floor_triangle():
    verts=[(0,0,0),(2,0,0),(0,1,0)]
    first=mapped(verts,[0,1,2])
    for offset in range(1,3):
        assert mapped(verts,[(i+offset)%3 for i in range(3)])==first,'Triangle loop order rotated the tile'


def test_rotated_object_and_manual_rotation():
    verts=[(-1,0,-1),(1,0,-1),(1,0,1),(-1,0,1)]
    matrix=Matrix.Rotation(1.1,4,'Y')
    first=mapped(verts,[0,1,2,3],matrix)
    for offset in range(1,4):
        assert mapped(verts,[(i+offset)%4 for i in range(4)],matrix)==first
    turned=mapped(verts,[0,1,2,3],matrix,90)
    assert all(turned[co]==addon.apply_tile_transform(*uv,90,False,False) for co,uv in first.items())


def test_fill_bounds_is_not_corner_snap():
    # A bevelled plaque like the feedback: full bounds, but empty tile corners.
    coords=[(.2,0,0),(.8,0,0),(1,.2,0),(1,.8,0),(.8,1,0),(.2,1,0),(0,.8,0),(0,.2,0)]
    bm=bmesh.new()
    try:
        face=bm.faces.new([bm.verts.new(co) for co in coords]);bm.normal_update()
        for method in ('SURFACE','UNFOLD'):
            chart=addon.patch_loop_uvs([face],Matrix.Identity(4),method)
            uv=addon.patch_tile_uvs([face],chart,0,0,64,64,64,64,projection=method,fit_mode='FILL')
            points=[uv[loop] for loop in face.loops]
            assert min(x for x,y in points)<1e-6 and max(x for x,y in points)>1-1e-6
            assert min(y for x,y in points)<1e-6 and max(y for x,y in points)>1-1e-6
            area=abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(points,points[1:]+points[:1])))/2
            assert area<.999, (method,area)
    finally:bm.free()


def test_real_brush_selection_and_pipette():
    if bpy.context.object and bpy.context.object.mode!='OBJECT':bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
    verts=[];faces=[]
    for n in range(4):
        verts.extend([(n*3,0,0),(n*3+2,0,0),(n*3+2,0,2),(n*3,0,2)])
        faces.append(tuple(4*n+(i+n)%4 for i in range(4)))
    mesh=bpy.data.meshes.new('Different loop orders');mesh.from_pydata(verts,[],faces)
    obj=bpy.data.objects.new(mesh.name,mesh);bpy.context.collection.objects.link(obj)
    mat=bpy.data.materials.new('Upright atlas');mat.use_nodes=True
    image=bpy.data.images.new('Upright tile',width=64,height=64)
    tex=mat.node_tree.nodes.new('ShaderNodeTexImage');tex.image=image
    shader=next(node for node in mat.node_tree.nodes if node.type=='BSDF_PRINCIPLED')
    mat.node_tree.links.new(tex.outputs['Color'],shader.inputs['Base Color']);mesh.materials.append(mat)
    obj.select_set(True);bpy.context.view_layer.objects.active=obj;bpy.ops.object.mode_set(mode='EDIT')
    bm=bmesh.from_edit_mesh(mesh);bm.faces.ensure_lookup_table()
    for face in bm.faces:face.select_set(True)
    bm.faces.active=bm.faces[1]
    scene=bpy.context.scene;scene.sprotile_tile_size=64;scene.sprotile_tile_mode='FULL'
    scene.sprotile_active_col=scene.sprotile_active_row=0;scene.sprotile_use_uv_inset=False
    scene.sprotile_rotation='0';scene.sprotile_flip_u=scene.sprotile_flip_v=False
    target=addon.PaintTarget(obj)
    for face in bm.faces:assert target.map_face(face,0,0,64,64,64,64,0,False,False,0)
    layer=bm.loops.layers.uv.active
    for n,face in enumerate(bm.faces):
        for loop in face.loops:
            assert tuple(loop[layer].uv)==((loop.vert.co.x-3*n)/2,loop.vert.co.z/2)
    painted=[[tuple(loop[layer].uv) for loop in face.loops] for face in bm.faces]
    assert not target.map_face(bm.faces[1],0,0,64,64,64,64,0,False,False,0)
    assert target.restore() and not bm.loops.layers.uv
    assert addon.map_selected_faces_to_active(bpy.context,'PER_FACE')
    layer=bm.loops.layers.uv.active
    assert [[tuple(loop[layer].uv) for loop in face.loops] for face in bm.faces]==painted
    scene.sprotile_rotation='90';assert addon.map_selected_faces_to_active(bpy.context,'PER_FACE')
    scene.sprotile_rotation='0'
    assert bpy.ops.mesh.sprotile_pipette()=={'FINISHED'}
    assert scene.sprotile_rotation=='90' and not scene.sprotile_flip_u and not scene.sprotile_flip_v
    other=bpy.data.objects.new('Rotated linked instance',mesh);bpy.context.collection.objects.link(other)
    other.matrix_world=Matrix.Rotation(1.5707963267948966,4,'Y')
    first_target=addon.PaintTarget(obj)
    second_target=addon.PaintTarget(other,shared_uv_state=first_target._uv_state)
    first_target.map_face(bm.faces[1],0,0,64,64,64,64,0,False,False,0)
    assert not second_target.map_face(bm.faces[1],0,0,64,64,64,64,0,False,False,0), 'Linked instances must not fight over shared UV orientation'
    bpy.ops.object.mode_set(mode='OBJECT')


results=[]
for test in (test_cyclic_wall_quad,test_cyclic_floor_triangle,test_rotated_object_and_manual_rotation,
             test_fill_bounds_is_not_corner_snap,test_real_brush_selection_and_pipette):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(row['passed'] for row in results),total=len(results))
(HERE/'upright_paint_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
