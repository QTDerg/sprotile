"""Real Blender regression checks for continuous bent Sprotile patches.

Run: blender --background --factory-startup --python-exit-code 1 --python tests/test_curved_mapping.py
Loads workspace source only. Does not save the user's file or change installed addons.
"""
from pathlib import Path
import importlib.util
import json
import math
import sys
import traceback

import bpy
import bmesh
from mathutils import Matrix
from mathutils import Vector

HERE = Path(__file__).resolve().parent
RESULTS = []
EPS = 2e-5
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load("sprotile_curved_test")
addon.register()


def near(a, b, message="coordinates differ"):
    assert len(a) == len(b) and all(abs(x-y) <= EPS for x,y in zip(a,b)), (message, tuple(a), tuple(b))


def run(name, function):
    try:
        detail = function()
    except Exception:
        RESULTS.append({"name": name, "passed": False, "traceback": traceback.format_exc()})
        print("FAIL:", name)
        traceback.print_exc()
    else:
        RESULTS.append({"name": name, "passed": True, "detail": detail})
        print("PASS:", name)


def strip(path, alternate=False):
    vertices = [(x, y, z) for y,z in path for x in (0,1)]
    faces = []
    for i in range(len(path)-1):
        a,b,c,d = 2*i,2*i+1,2*i+3,2*i+2
        faces.extend([(a,b,d),(b,c,d)] if alternate and i%2 else [(a,b,c),(a,c,d)])
    return vertices,faces


BENT = strip([(0,0),(1,0),(1,1)])
USHAPE = strip([(0,0),(1,0),(1,1),(0,1)])
FAN = ([(0,0,.45),(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0)],
       [(0,1,2),(0,2,3),(0,3,4),(0,4,1)])
TETRA = ([(0,0,0),(1,0,0),(0,1,0),(0,0,1)],
         [(0,2,1),(0,1,3),(1,2,3),(2,0,3)])


def new_bmesh(geometry):
    vertices,faces = geometry
    bm = bmesh.new()
    for co in vertices:
        bm.verts.new(co)
    bm.verts.ensure_lookup_table()
    for indices in faces:
        bm.faces.new([bm.verts[i] for i in indices])
    bm.verts.index_update()
    bm.edges.index_update()
    bm.faces.index_update()
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    return bm


def datablocks():
    return tuple(tuple(sorted(item.as_pointer() for item in getattr(bpy.data, name)))
                 for name in ("scenes","objects","meshes"))


def context_state():
    context = bpy.context
    return (context.scene.as_pointer(),context.view_layer.as_pointer(),
            context.object.as_pointer() if context.object else None,
            context.edit_object.as_pointer() if context.edit_object else None,
            context.mode,tuple(sorted(obj.as_pointer() for obj in context.selected_objects)),
            tuple(sorted(obj.as_pointer() for obj in context.objects_in_mode)),
            tuple(context.scene.tool_settings.mesh_select_mode),
            context.scene.tool_settings.use_uv_select_sync)


def bm_state(bm):
    uv = bm.loops.layers.uv.active
    tint = bm.loops.layers.float_color.get("Tint")
    return (tuple((tuple(v.co),v.select,v.hide) for v in bm.verts),
            tuple((tuple(v.index for v in e.verts),e.select,e.hide,e.seam) for e in bm.edges),
            tuple((tuple(v.index for v in f.verts),f.select,f.hide,f.material_index) for f in bm.faces),
            tuple(tuple((tuple(loop[uv].uv),loop[uv].pin_uv,getattr(loop[uv],"select",None),getattr(loop[uv],"select_edge",None))
                        for loop in f.loops) for f in bm.faces) if uv else None,
            tuple(tuple(tuple(loop[tint]) for loop in f.loops) for f in bm.faces) if tint else None,
            tuple((type(elem).__name__,elem.index) for elem in bm.select_history),
            bm.faces.active.index if bm.faces.active else None,
            tuple(bm.loops.layers.uv.keys()))


def area(poly):
    return abs(sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(poly,poly[1:]+poly[:1])))/2


def cross(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def intersection_area(first, second):
    """Convex polygon clipping checks real UV overlaps, including crossing triangles."""
    output = list(first)
    winding = 1 if sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(second,second[1:]+second[:1])) >= 0 else -1
    for a,b in zip(second,second[1:]+second[:1]):
        source,output = output,[]
        if not source:
            break
        previous = source[-1]
        previous_side = winding*cross(a,b,previous)
        for current in source:
            current_side = winding*cross(a,b,current)
            if (current_side >= 0) != (previous_side >= 0):
                fraction = previous_side/(previous_side-current_side)
                output.append(tuple(previous[k]+fraction*(current[k]-previous[k]) for k in (0,1)))
            if current_side >= 0:
                output.append(current)
            previous,previous_side = current,current_side
    return area(output) if len(output)>=3 else 0


def validate_chart(faces, chart, expected_area=None, check_shared=True):
    assert len(chart) == sum(len(face.loops) for face in faces)
    triangles = []
    shared = {}
    for face in faces:
        points = [tuple(chart[loop]) for loop in face.loops]
        assert all(math.isfinite(component) and -EPS <= component <= 1+EPS for co in points for component in co)
        for i in range(1,len(points)-1):
            triangles.append([points[0],points[i],points[i+1]])
        if check_shared:
            for loop in face.loops:
                if loop.vert in shared:
                    near(chart[loop],shared[loop.vert],"internal unmarked edge has a seam")
                shared[loop.vert] = chart[loop]
    areas = [area(triangle) for triangle in triangles]
    assert min(areas)>1e-7, "unfold collapsed a triangle"
    coords = list(chart.values())
    near((min(co[0] for co in coords),max(co[0] for co in coords),
          min(co[1] for co in coords),max(co[1] for co in coords)), (0,1,0,1), "UV chart does not fill tile bounds")
    overlap = max((intersection_area(a,b) for i,a in enumerate(triangles) for b in triangles[i+1:]),default=0)
    assert overlap<2e-5, ("UV triangles overlap",overlap)
    if expected_area is not None:
        assert abs(sum(areas)-expected_area)<1e-3, ("expected full tile coverage",sum(areas))
    return {"uv_area":sum(areas),"max_triangle_overlap":overlap,"triangles":len(triangles)}


def test_bent_strips():
    details=[]
    for label,geometry in [("right-angle",BENT),("U-bend",USHAPE),
                           ("alternate-triangulation",strip([(0,0),(1,0),(1,1),(0,1)],True))]:
        bm=new_bmesh(geometry)
        try:
            before=context_state(),datablocks(),bm_state(bm)
            chart=addon.patch_loop_uvs(list(bm.faces),Matrix.Identity(4),projection='UNFOLD')
            assert before==(context_state(),datablocks(),bm_state(bm)), "planning mutated context, source BMesh or left temporary data"
            details.append({"shape":label,**validate_chart(list(bm.faces),chart,1)})
        finally:
            bm.free()
    return details


def test_curved_fan():
    bm=new_bmesh(FAN)
    try:
        chart=addon.patch_loop_uvs(list(bm.faces),Matrix.Identity(4),projection='UNFOLD')
        return validate_chart(list(bm.faces),chart)
    finally:
        bm.free()


def test_tile_transform():
    bm=new_bmesh(USHAPE)
    try:
        uv=bm.loops.layers.uv.new("UVMap")
        chart=addon.patch_loop_uvs(list(bm.faces),Matrix.Identity(4),projection='UNFOLD')
        addon.map_patch_to_tile(list(bm.faces),uv,Matrix.Identity(4),1,1,64,32,256,128,
                               rotation=90,flip_u=True,flip_v=True,inset_px=.75,projection='UNFOLD')
        for face in bm.faces:
            for loop in face.loops:
                u,v=chart[loop]
                u,v=v,1-u
                near(loop[uv].uv,((64+.75+u*62.5)/256,(64+.75+v*30.5)/128),"Unfold ignored tile transform/inset")
        return "Rectangular tile, rotation, both flips and whole-chart inset applied to curved UVs."
    finally:
        bm.free()


def leave_edit():
    if bpy.context.object and bpy.context.object.mode!='OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def create_object(name,geometry):
    leave_edit()
    bpy.ops.object.select_all(action='DESELECT')
    mesh=bpy.data.meshes.new(name+" Mesh")
    mesh.from_pydata(geometry[0],[],geometry[1])
    mesh.update()
    obj=bpy.data.objects.new(name,mesh)
    bpy.context.collection.objects.link(obj)
    obj.select_set(True)
    bpy.context.view_layer.objects.active=obj
    return obj


def material_for(obj):
    image=bpy.data.images.new(obj.name+" Atlas",width=128,height=128)
    material=bpy.data.materials.new(obj.name+" Material")
    material.use_nodes=True
    texture=material.node_tree.nodes.new('ShaderNodeTexImage')
    texture.image=image
    obj.data.materials.append(material)


def scene_settings():
    scene=bpy.context.scene
    scene.sprotile_active_col=1
    scene.sprotile_active_row=0
    scene.sprotile_tile_size=64
    scene.sprotile_tile_mode='FULL'
    scene.sprotile_rotation='0'
    scene.sprotile_flip_u=False
    scene.sprotile_flip_v=False
    scene.sprotile_use_uv_inset=False
    scene.sprotile_mapping_mode='PATCH'
    scene.sprotile_patch_projection='UNFOLD'


def test_edit_state_preservation():
    vertices,faces=USHAPE
    geometry=(vertices+[(5,0,0),(6,0,0),(5,1,0),(7,0,0),(8,0,0),(7,1,0)],faces+[(8,9,10),(11,12,13)])
    obj=create_object("Curved edit preservation",geometry)
    material_for(obj)
    scene_settings()
    bpy.ops.object.mode_set(mode='EDIT')
    bm=bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.verts.index_update();bm.edges.index_update();bm.faces.index_update()
    uv=bm.loops.layers.uv.new("Original UVs")
    tint=bm.loops.layers.float_color.new("Tint")
    for i,face in enumerate(bm.faces):
        face.select_set(i<6)
        for j,loop in enumerate(face.loops):
            loop[uv].uv=(i*.03,j*.06)
            loop[uv].pin_uv=j==0
            loop[tint]=(.1+i*.05,.2,.3,1)
    bm.faces[-1].hide_set(True)
    bm.faces.active=bm.faces[1]
    bm.select_history.clear()
    bm.select_history.add(bm.faces[1])
    bmesh.update_edit_mesh(obj.data,loop_triangles=False,destructive=False)
    original_face=bm.faces[1];original_loop=original_face.loops[0]
    before=bm_state(bm);original_context=context_state();original_data=datablocks()
    patch=list(bm.faces)[:6]
    chart=addon.patch_loop_uvs(patch,obj.matrix_world,projection='UNFOLD')
    validate_chart(patch,chart,1)
    assert bm_state(bm)==before, "unwrap planning modified original mesh data"
    assert context_state()==original_context, "unwrap planning changed original context"
    assert datablocks()==original_data, "unwrap planning leaked temporary scene/object/mesh"
    assert original_face.is_valid and original_loop.is_valid, "original edit BMesh references invalidated"
    assert bpy.ops.mesh.sprotile_map_patch()=={'FINISHED'}
    after=bm_state(bm)
    assert before[:3]==after[:3] and before[4:]==after[4:], "mapping changed geometry, Tint, selection, pinning layers or active face"
    assert tuple(tuple(item[1:] for item in face) for face in before[3])==tuple(tuple(item[1:] for item in face) for face in after[3]), "mapping changed UV pins or UV selection"
    for i in (6,7):
        assert before[3][i]==after[3][i], "hidden/unselected UVs changed"
    assert context_state()==original_context and datablocks()==original_data
    assert original_face.is_valid and original_loop.is_valid
    leave_edit()
    return "Native unwrap planning and apply preserve edit BMesh references, geometry, Tint, hidden faces and context."


def test_first_uv_layer():
    obj=create_object("Curved first UV",BENT)
    material_for(obj)
    scene_settings()
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bm=bmesh.from_edit_mesh(obj.data)
    assert not bm.loops.layers.uv.keys()
    chart=addon.patch_loop_uvs(list(bm.faces),obj.matrix_world,projection='UNFOLD')
    validate_chart(list(bm.faces),chart,1)
    assert not bm.loops.layers.uv.keys(), "planning added UVs to source mesh"
    before=datablocks()
    assert bpy.ops.mesh.sprotile_map_patch()=={'FINISHED'}
    assert datablocks()==before
    uv=bm.loops.layers.uv.active
    assert uv is not None
    mapped={loop:((loop[uv].uv.x-.5)*2,(loop[uv].uv.y-.5)*2) for face in bm.faces for loop in face.loops}
    detail=validate_chart(list(bm.faces),mapped,1)
    leave_edit()
    return detail


def test_closed_atomic_rejection():
    verts,faces=BENT
    other_verts,other_faces=TETRA
    geometry=(verts+[(x+5,y,z) for x,y,z in other_verts],faces+[tuple(i+len(verts) for i in f) for f in other_faces])
    obj=create_object("Closed plus valid curved atomic rejection",geometry)
    material_for(obj)
    scene_settings()
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bm=bmesh.from_edit_mesh(obj.data)
    bm.verts.index_update();bm.edges.index_update();bm.faces.index_update()
    before=bm_state(bm),context_state(),datablocks()
    assert bpy.ops.mesh.sprotile_map_patch()=={'CANCELLED'}, "closed patch without seams must reject"
    assert before==(bm_state(bm),context_state(),datablocks()), "failed batch partially mapped valid component or leaked temporary data"
    assert not bm.loops.layers.uv.keys(), "failed first mapping created a UV layer"
    leave_edit()
    return "Closed unseamed component cancels a batch atomically, including first UV layer creation."


def test_marked_seam():
    bm=new_bmesh(TETRA)
    try:
        for edge in bm.edges:
            edge.seam=any(vertex.index==0 for vertex in edge.verts)
        before=bm_state(bm),context_state(),datablocks()
        chart=addon.patch_loop_uvs(list(bm.faces),Matrix.Identity(4),projection='UNFOLD')
        assert before==(bm_state(bm),context_state(),datablocks())
        # Every unmarked edge remains continuous. Deliberate seam edges may split.
        for edge in bm.edges:
            if edge.seam:
                continue
            for vertex in edge.verts:
                loops=[loop for face in edge.link_faces for loop in face.loops if loop.vert==vertex]
                near(chart[loops[0]],chart[loops[1]],"unwrap cut an unmarked edge")
        split=False
        by_vertex={}
        for loop,co in chart.items():
            for previous in by_vertex.setdefault(loop.vert,[]):
                split|=max(abs(a-b) for a,b in zip(previous,co))>EPS
            by_vertex[loop.vert].append(co)
        assert split, "explicit seam did not produce a cut in closed patch"
        return validate_chart(list(bm.faces),chart,check_shared=False)
    finally:
        bm.free()


def build_curved_comparison():
    """Optional self-contained U-bend comparison; --demo enables rendering."""
    leave_edit()
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    image=bpy.data.images.new("Curved patch diagnostic atlas",width=128,height=128)
    pixels=[]
    colors=[(.11,.41,.50),(.14,.52,.43),(.85,.51,.19),(.78,.28,.19)]
    for y in range(128):
        for x in range(128):
            tx,ty=x%64,y%64
            color=colors[min(3,ty//16)] if x<64 and y>=64 else (.08,.10,.14)
            if x<64 and y>=64:
                if tx%8==0 or ty%8==0:
                    color=tuple(channel*.45 for channel in color)
                # A tall white arrow and round orange emblem make direction visible.
                if (29<=tx<=34 and 10<=ty<=42) or (42<=ty<=54 and abs(tx-31.5)<=(55-ty)*.8):
                    color=(.94,.94,.78)
                if (tx-12)**2+(ty-13)**2<6**2:
                    color=(1,.78,.1)
            pixels.extend((*color,1))
    image.pixels.foreach_set(pixels)
    image.pack()
    material=bpy.data.materials.new("Curved diagnostic texture")
    material.use_nodes=True
    nodes=material.node_tree.nodes
    bsdf=nodes.get('Principled BSDF')
    bsdf.inputs['Roughness'].default_value=.9
    bsdf.inputs['Emission Strength'].default_value=.3
    texture=nodes.new('ShaderNodeTexImage');texture.image=image;texture.interpolation='Closest'
    material.node_tree.links.new(texture.outputs['Color'],bsdf.inputs['Base Color'])
    material.node_tree.links.new(texture.outputs['Color'],bsdf.inputs['Emission Color'])
    label_mat=bpy.data.materials.new("Curved comparison labels")
    label_mat.use_nodes=True
    label_bsdf=label_mat.node_tree.nodes.get('Principled BSDF')
    label_bsdf.inputs['Base Color'].default_value=(.85,.91,1,1)
    label_bsdf.inputs['Emission Color'].default_value=(.85,.91,1,1)
    label_bsdf.inputs['Emission Strength'].default_value=1
    wire_material=bpy.data.materials.new("Bent triangle outlines")
    wire_material.use_nodes=True
    wire_material.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value=(.006,.012,.022,1)
    geometry=strip([(0,0),(1.4,0),(1.4,1.15),(.85,1.15)],True)
    demos=[]
    for index,(label,projection) in enumerate([("PER FACE",None),("SURFACE",'SURFACE'),("UNFOLD",'UNFOLD')]):
        obj=create_object(label+" - same bent triangles",geometry)
        display_x=-3.25+index*2.7
        obj.location=(display_x,0,display_x*.215)
        obj.data.materials.append(material)
        bm=bmesh.new();bm.from_mesh(obj.data)
        uv=bm.loops.layers.uv.new("UVMap")
        if projection:
            addon.map_patch_to_tile(list(bm.faces),uv,obj.matrix_world,0,0,64,64,128,128,projection=projection)
        else:
            for face in bm.faces:
                addon.map_face_to_tile(face,uv,0,0,64,64,128,128)
        bm.to_mesh(obj.data);bm.free()
        obj.show_wire=True;obj.show_all_edges=True
        outline=bpy.data.curves.new(label+" triangle outlines",'CURVE');outline.dimensions='3D';outline.bevel_depth=.006;outline.bevel_resolution=1
        for edge in obj.data.edges:
            spline=outline.splines.new('POLY');spline.points.add(1)
            for point,index in zip(spline.points,edge.vertices):
                point.co=(*obj.data.vertices[index].co,1)
        wire=bpy.data.objects.new(outline.name,outline);bpy.context.collection.objects.link(wire)
        wire.location=obj.location;outline.materials.append(wire_material)
        demos.append(obj)
    scene=bpy.context.scene
    scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'))
    scene.view_settings.view_transform='Standard'
    scene.world.use_nodes=True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value=(.018,.024,.04,1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.4
    camera_data=bpy.data.cameras.new("Curved comparison camera")
    camera=bpy.data.objects.new(camera_data.name,camera_data)
    bpy.context.collection.objects.link(camera)
    camera.location=(5,-10,6)
    camera.rotation_euler=(Vector((0,.6,.6))-camera.location).to_track_quat('-Z','Y').to_euler()
    camera.data.type='ORTHO';camera.data.ortho_scale=8.9;scene.camera=camera
    camera_right=camera.rotation_euler.to_quaternion()@Vector((1,0,0))
    camera_up=camera.rotation_euler.to_quaternion()@Vector((0,1,0))
    for index,label in enumerate(("PER FACE","SURFACE","UNFOLD")):
        curve=bpy.data.curves.new(label+" title",'FONT');curve.body=label;curve.align_x='CENTER';curve.size=.29
        text=bpy.data.objects.new(curve.name,curve)
        bpy.context.collection.objects.link(text)
        text.location=Vector((0,.6,.6))+camera_right*(-2.48+index*2.44)+camera_up*1.5
        text.rotation_euler=camera.rotation_euler
        curve.materials.append(label_mat)
    light_data=bpy.data.lights.new("Soft front light",'AREA');light_data.energy=1100;light_data.shape='DISK';light_data.size=8
    light=bpy.data.objects.new(light_data.name,light_data);bpy.context.collection.objects.link(light)
    light.location=(0,-4,6);light.rotation_euler=(Vector((0,.6,.6))-light.location).to_track_quat('-Z','Y').to_euler()
    scene_settings()
    scene.sprotile_active_col=0
    scene.render.resolution_x=1500;scene.render.resolution_y=700;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG'
    scene.render.filepath=str(HERE/'curved_comparison.png')
    bpy.ops.render.render(write_still=True)
    bpy.ops.object.select_all(action='DESELECT')
    demos[-1].select_set(True);bpy.context.view_layer.objects.active=demos[-1]
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=='VIEW_3D':
                area.spaces.active.shading.type='MATERIAL'
                area.spaces.active.region_3d.view_rotation=camera.rotation_euler.to_quaternion()
                area.spaces.active.region_3d.view_location=(0,.6,.6)
                area.spaces.active.region_3d.view_perspective='ORTHO'
                area.spaces.active.region_3d.view_distance=9
    note=bpy.data.texts.new("Read me - curved Sprotile patches")
    note.write("Same six bent triangles in each mesh.\n\nLeft repeats one tile on every face.\nMiddle projects one tile through the surface; corners can distort or overlap.\nRight unfolds the connected surface before fitting it across one tile.\n\nSelect the right mesh, enter Edit Mode, select its faces, choose Patch > Unfold, then Map as Patch.\nMarked UV seams are respected for deliberate cuts on closed surfaces.\nThe diagnostic atlas is packed into this file.\n")
    bpy.ops.wm.save_as_mainfile(filepath=str(HERE/'curved_comparison.blend'))
    print("CURVED_DEMO",str(HERE/'curved_comparison.png'))


run("Right-angle and U strips fill one tile",test_bent_strips)
run("Open curved fan has continuous non-overlapping UVs",test_curved_fan)
run("Curved tile transforms and inset",test_tile_transform)
run("Native unwrap preserves original edit state",test_edit_state_preservation)
run("Curved mapping creates first UVs only after planning",test_first_uv_layer)
run("Closed patch atomic cancellation and cleanup",test_closed_atomic_rejection)
run("Marked seams permit a deliberate closed-surface cut",test_marked_seam)
leave_edit()
(HERE/"curved_results.json").write_text(json.dumps(RESULTS,indent=2),encoding="utf-8")
if not all(result["passed"] for result in RESULTS):
    raise AssertionError("Curved mapping checks failed; see curved_results.json")
print("All",len(RESULTS),"curved patch checks passed")
if '--demo' in sys.argv:
    build_curved_comparison()
