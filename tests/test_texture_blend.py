"""Actual Blender integration checks for the experimental two-texture material."""
from pathlib import Path
import importlib.util
import json
import math
import sys
import traceback
from unittest.mock import patch

import bpy
import bmesh

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_blend_tests')
addon.register()
RESULTS = []


def run(name, fn):
    try:
        result = fn()
    except Exception:
        RESULTS.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        traceback.print_exc()
    else:
        RESULTS.append(dict(name=name, passed=True, detail=result))
        print('PASS', name)


def leave_edit():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def atlas(name='Snow and Grass', width=128, height=128):
    image = bpy.data.images.new(name, width=width, height=height)
    return image


def source_material(image):
    material = bpy.data.materials.new('Original atlas material')
    material.use_nodes = True
    nodes = material.node_tree.nodes
    nodes.clear()
    texture = nodes.new('ShaderNodeTexImage')
    texture.image = image
    texture.interpolation = 'Closest'
    emission = nodes.new('ShaderNodeEmission')
    output = nodes.new('ShaderNodeOutputMaterial')
    material.node_tree.links.new(texture.outputs[0], emission.inputs[0])
    material.node_tree.links.new(emission.outputs[0], output.inputs[0])
    return material


def new_object(name='Blend test', material=True, tint=False, uv=True):
    leave_edit()
    bpy.ops.object.select_all(action='DESELECT')
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0,0,0),(1,0,0),(2,0,0),(0,1,0),(1,1,0),(2,1,0)], [],
                     [(0,1,4),(0,4,3),(1,2,5),(1,5,4)])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    image = atlas()
    if material:
        mesh.materials.append(source_material(image))
    if uv:
        layer = mesh.uv_layers.new(name='Authored UVs')
        for polygon in mesh.polygons:
            for index in polygon.loop_indices:
                co = mesh.vertices[mesh.loops[index].vertex_index].co
                layer.data[index].uv = (co.x / 2, co.y)
    if tint:
        color = mesh.color_attributes.new(name='Tint', type='FLOAT_COLOR', domain='CORNER')
        for index, value in enumerate(color.data):
            value.color = (.25 + index*.01, .45, .6, .37)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(mesh)
    bm.faces.ensure_lookup_table()
    for face in bm.faces:
        face.select_set(face.index < 2)
    bm.faces.active = bm.faces[0]
    setup(image)
    return obj, bm, image


def setup(image):
    scene = bpy.context.scene
    scene.sprotile_blend_material_mode = 'SEPARATE'
    scene.sprotile_tile_size = 64
    scene.sprotile_tile_mode = 'FULL'
    scene.sprotile_active_col = 0
    scene.sprotile_active_row = 0
    scene.sprotile_rotation = '0'
    scene.sprotile_flip_u = False
    scene.sprotile_flip_v = False
    scene.sprotile_use_uv_inset = True
    scene.sprotile_uv_inset_px = .25
    addon.capture_blend_tile(scene, 'A', image)
    scene.sprotile_active_col = 1
    addon.capture_blend_tile(scene, 'B', image)
    scene.sprotile_patch_projection = 'SURFACE'
    scene.sprotile_patch_fit = 'FILL'
    scene.sprotile_blend_use_tint = True
    controls = scene.sprotile_blend_defaults
    controls.direction = 'LEFT_RIGHT'
    controls.position = .5
    controls.width = .4
    controls.smooth = True


def uv_snapshot(bm, names=None):
    if names is None:
        names = list(bm.loops.layers.uv.keys())
    return {name: [[tuple(loop[bm.loops.layers.uv[name]].uv) for loop in face.loops]
                   for face in bm.faces] for name in names}


def source_snapshot(obj, bm):
    tint = bm.loops.layers.float_color.get('Tint') or bm.loops.layers.color.get('Tint')
    return dict(vertices=[tuple(v.co) for v in bm.verts],
                faces=[(tuple(v.index for v in f.verts), f.select, f.hide) for f in bm.faces],
                tint=None if tint is None else [[tuple(loop[tint]) for loop in f.loops] for f in bm.faces],
                authored={name: t_authored(obj, bm, name) for name in bm.loops.layers.uv.keys()
                          if name not in addon.INTERNAL_BLEND_UVS})


def t_authored(obj, bm, name):
    """A user map as authored: on blended faces the render map shows A and the base attribute keeps what it replaced."""
    layer = bm.loops.layers.uv[name]
    base = bm.loops.layers.float_vector.get(addon.BLEND_BASE_ATTRIBUTE)
    patch = bm.faces.layers.int.get(addon.SHARED_PATCH_ID)
    previous = bm.faces.layers.int.get(addon.BLEND_ORIGINAL_MATERIAL)
    replaced = base is not None and name == addon.render_uv_name(obj.data)
    return [[tuple(loop[base].xy) if replaced and addon.face_is_blended(face, patch, previous) else tuple(loop[layer].uv)
             for loop in face.loops] for face in bm.faces]


def blend_data(bm):
    """How many of a blend's own layers exist: the B map and the Mask and base attributes."""
    return ((bm.loops.layers.uv.get(addon.BLEND_B_UV) is not None)
            + sum(bm.loops.layers.float_vector.get(name) is not None
                  for name in (addon.BLEND_MASK_ATTRIBUTE, addon.BLEND_BASE_ATTRIBUTE)))


def target_material(obj, bm):
    bm.faces.ensure_lookup_table()
    return obj.material_slots[bm.faces[0].material_index].material


def test_capture_and_swap():
    obj, bm, image = new_object()
    a = addon.validated_blend_tile(bpy.context.scene.sprotile_blend_a)
    b = addon.validated_blend_tile(bpy.context.scene.sprotile_blend_b)
    assert a['image'] is image and a['col'] == 0 and b['col'] == 1
    assert bpy.ops.mesh.sprotile_swap_blend_tiles() == {'FINISHED'}
    assert bpy.context.scene.sprotile_blend_a.col == 1
    assert bpy.context.scene.sprotile_blend_b.col == 0
    image.scale(64,64)
    before = uv_snapshot(bm)
    assert bpy.ops.mesh.sprotile_apply_blend() == {'CANCELLED'}
    assert uv_snapshot(bm) == before
    return 'Capture includes atlas dimensions; resized image cancels without UV changes.'


def test_core_preservation():
    obj, bm, image = new_object(tint=True)
    source = source_snapshot(obj,bm)
    old_material = obj.data.materials[0]
    old_nodes = tuple(old_material.node_tree.nodes)
    old_pixels = tuple(image.pixels)
    assert bpy.ops.mesh.sprotile_apply_blend() == {'FINISHED'}
    assert source_snapshot(obj,bm) == source
    assert tuple(old_material.node_tree.nodes) == old_nodes and tuple(image.pixels) == old_pixels
    material = target_material(obj,bm)
    assert material.get('sprotile_blend_material') and material is not old_material
    assert material['sprotile_blend_tint_used']
    assert bm.faces[0].material_index == bm.faces[1].material_index
    assert bm.faces[2].material_index == bm.faces[3].material_index == 0
    assert bm.loops.layers.uv.get(addon.BLEND_B_UV) is not None
    assert not any(bm.loops.layers.uv.get(name) for name in (addon.LEGACY_A_UV, addon.LEGACY_MASK_UV))
    assert all(bm.loops.layers.float_vector.get(name) for name in (addon.BLEND_MASK_ATTRIBUTE, addon.BLEND_BASE_ATTRIBUTE))
    assert bm.loops.layers.uv.active.name == 'Authored UVs'
    nodes = addon.blend_nodes(material)
    assert nodes['texture_a'].image is image and nodes['texture_b'].image is image
    assert nodes['texture_a_uv'].uv_map == ''          # the render map, which holds A
    assert nodes['texture_b_uv'].uv_map == addon.BLEND_B_UV
    assert addon.is_mask_node(nodes['mask_uv'])
    assert nodes['tint'].layer_name == 'Tint'
    return 'One new material on selected faces; source atlas, material, UVs, Tint and geometry intact.'


def test_live_controls():
    obj,bm,image=new_object()
    assert addon.apply_texture_blend(bpy.context)
    material=target_material(obj,bm)
    before=uv_snapshot(bm)
    controls=material.sprotile_blend_controls
    controls.direction='TOP_BOTTOM'
    controls.position=.3
    controls.width=.2
    controls.smooth=False
    nodes=addon.blend_nodes(material)
    gradient=nodes['gradient']
    assert abs(gradient.inputs[1].default_value-.2)<1e-6
    assert abs(gradient.inputs[2].default_value-.4)<1e-6
    assert gradient.inputs[3].default_value==1 and gradient.inputs[4].default_value==0
    assert gradient.inputs[0].links[0].from_socket==nodes['mask_axis'].outputs[1]
    assert gradient.interpolation_type=='LINEAR'
    controls.width=0
    assert gradient.inputs[2].default_value>gradient.inputs[1].default_value
    assert uv_snapshot(bm)==before
    return 'Direction, centre, width and smoothness change nodes live without changing any UVs.'


def test_no_tint_and_empty_materials():
    obj,bm,image=new_object(material=False,tint=False,uv=False)
    assert addon.apply_texture_blend(bpy.context)
    assert obj.data.materials[0] is None
    assert bm.faces[2].material_index==0 and bm.faces[3].material_index==0
    assert not target_material(obj,bm)['sprotile_blend_tint_used']
    assert obj.data.color_attributes.get('Tint') is None
    assert bpy.ops.mesh.sprotile_remove_blend()=={'FINISHED'}
    assert bm.faces[0].material_index==0 and obj.data.materials[0] is None
    return 'Previously untextured, unselected faces stay untextured; no fake Tint layer is introduced.'


def test_remove_and_reapply():
    obj,bm,image=new_object(tint=True)
    original=source_snapshot(obj,bm)
    assert addon.apply_texture_blend(bpy.context)
    first=target_material(obj,bm)
    first.sprotile_blend_controls.width=.7
    assert addon.apply_texture_blend(bpy.context)
    second=target_material(obj,bm)
    assert second is not first and abs(second.sprotile_blend_controls.width-.7)<1e-6
    assert bpy.ops.mesh.sprotile_remove_blend()=={'FINISHED'}
    assert all(face.material_index==0 for face in bm.faces)
    assert source_snapshot(obj,bm)==original
    assert bpy.ops.mesh.sprotile_remove_blend()=={'CANCELLED'}
    return 'Reapplying preserves first original material; restore does not destroy reusable UV maps.'


def test_distinct_images():
    obj,bm,image=new_object()
    other=atlas('Separate grass atlas',256,128)
    scene=bpy.context.scene
    scene.sprotile_active_col=2
    addon.capture_blend_tile(scene,'B',other)
    assert addon.apply_texture_blend(bpy.context)
    nodes=addon.blend_nodes(target_material(obj,bm))
    assert nodes['texture_a'].image is image and nodes['texture_b'].image is other
    layer=bm.loops.layers.uv.get(addon.BLEND_B_UV)
    assert all(.5<=loop[layer].uv.x<=.75 for face in list(bm.faces)[:2] for loop in face.loops)
    return 'Two independent image atlases share one material and separate explicit UV maps.'


def test_methods_and_fit():
    count=0
    for method in ('SURFACE','UNFOLD','EXISTING'):
        for fit in ('FILL','KEEP_SHAPE'):
            obj,bm,image=new_object()
            scene=bpy.context.scene
            scene.sprotile_patch_projection=method
            scene.sprotile_patch_fit=fit
            assert addon.apply_texture_blend(bpy.context)
            stored=addon.edit_blend_layers(obj.data,bm)
            for layer in (stored.a,stored.b,stored.mask):
                assert all(math.isfinite(v) for face in list(bm.faces)[:2] for loop in face.loops for v in addon.corner_uv(loop,layer))
            mask=stored.mask
            by_vertex={}
            for face in list(bm.faces)[:2]:
                for loop in face.loops:
                    value=tuple(loop[mask].xy)
                    if loop.vert in by_vertex:
                        assert value==by_vertex[loop.vert]
                    by_vertex[loop.vert]=value
            count+=1
    return dict(method_and_fit_combinations=count,mask_shared_edges='continuous')


def test_invalid_and_reserved():
    obj,bm,image=new_object(uv=False)
    before=source_snapshot(obj,bm)
    mats=len(bpy.data.materials)
    bpy.context.scene.sprotile_patch_projection='EXISTING'
    assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert source_snapshot(obj,bm)==before and len(bm.loops.layers.uv)==0
    assert len(bpy.data.materials)==mats
    bpy.context.scene.sprotile_patch_projection='SURFACE'
    bm.loops.layers.uv.new(addon.BLEND_B_UV)
    before=uv_snapshot(bm)
    assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert uv_snapshot(bm)==before
    return 'Missing Existing UV and reserved user-owned names cancel before source/material allocation.'


def two_objects(tint_first=True):
    first,bm,image=new_object('First selected mesh',tint=tint_first)
    leave_edit()
    second,_,_=new_object('Second selected mesh',tint=not tint_first)
    leave_edit()
    bpy.ops.object.select_all(action='DESELECT')
    first.select_set(True);second.select_set(True)
    bpy.context.view_layer.objects.active=first
    bpy.ops.object.mode_set(mode='EDIT')
    for obj in (first,second):
        data=bmesh.from_edit_mesh(obj.data)
        data.faces.ensure_lookup_table()
        for face in data.faces:
            face.select_set(face.index<2)
        data.faces.active=data.faces[0]
    setup(image)
    return first,second


def test_atomic_bad_second():
    first,second=two_objects()
    before=[source_snapshot(obj,bmesh.from_edit_mesh(obj.data)) for obj in (first,second)]
    materials=len(bpy.data.materials)
    with patch.object(addon,'patch_loop_uvs',side_effect=ValueError('Injected chart failure')):
        assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert [source_snapshot(obj,bmesh.from_edit_mesh(obj.data)) for obj in (first,second)]==before
    assert len(bpy.data.materials)==materials
    return 'Chart failure leaves both meshes and materials unchanged.'


def test_atomic_write_failure():
    first,second=two_objects()
    objects=(first,second)
    originals=[source_snapshot(obj,bmesh.from_edit_mesh(obj.data)) for obj in objects]
    slots=[tuple(obj.data.materials) for obj in objects]
    count=len(bpy.data.materials)
    real=addon.bmesh.update_edit_mesh
    calls=[0]
    def fail_once(*args,**kwargs):
        calls[0]+=1
        if calls[0]==2:
            raise RuntimeError('Injected second mesh write failure')
        return real(*args,**kwargs)
    with patch.object(addon.bmesh,'update_edit_mesh',side_effect=fail_once):
        assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    for obj,before,materials in zip(objects,originals,slots):
        bm=bmesh.from_edit_mesh(obj.data)
        assert source_snapshot(obj,bm)==before
        assert tuple(obj.data.materials)==materials
        assert not blend_data(bm)
        assert bm.faces.layers.int.get(addon.BLEND_ORIGINAL_MATERIAL) is None
        assert addon.BLEND_MESH_TAG not in obj.data
    assert len(bpy.data.materials)==count
    return 'Injected failure after source writes rolls back both meshes, slots, metadata and new materials.'


def test_multiobject_tint_variants():
    first,second=two_objects()
    assert addon.apply_texture_blend(bpy.context)
    a=target_material(first,bmesh.from_edit_mesh(first.data))
    b=target_material(second,bmesh.from_edit_mesh(second.data))
    assert a is not b and a['sprotile_blend_tint_used'] and not b['sprotile_blend_tint_used']
    a.sprotile_blend_controls.position=.2
    assert abs(b.sprotile_blend_controls.position-.5)<1e-6
    return 'Tint is used where present; missing Tint stays neutral, with independent material controls.'


def test_empty_and_disabled_tint():
    obj,bm,image=new_object(tint=True)
    for face in bm.faces:face.select_set(False)
    count=len(bpy.data.materials)
    assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert len(bpy.data.materials)==count
    bm.faces[0].select_set(True)
    bpy.context.scene.sprotile_blend_use_tint=False
    assert addon.apply_texture_blend(bpy.context)
    assert not target_material(obj,bm)['sprotile_blend_tint_used']
    return 'Empty selection is a no-op; tint multiplication can be disabled without changing the Tint data.'


def test_undo_redo():
    obj,bm,image=new_object(tint=True)
    before=source_snapshot(obj,bm)
    bpy.ops.ed.undo_push(message='Before texture blend')
    assert bpy.ops.mesh.sprotile_apply_blend()=={'FINISHED'}
    bpy.ops.ed.undo_push(message='After texture blend')
    assert bpy.ops.ed.undo()=={'FINISHED'}
    obj=bpy.context.active_object;bm=bmesh.from_edit_mesh(obj.data)
    assert source_snapshot(obj,bm)==before
    assert not blend_data(bm)
    assert bpy.ops.ed.redo()=={'FINISHED'}
    obj=bpy.context.active_object;bm=bmesh.from_edit_mesh(obj.data)
    assert target_material(obj,bm).get('sprotile_blend_material')
    assert blend_data(bm)==3
    return 'Edit Mode Undo/Redo removes and restores material bindings and the three new UV layers.'


def test_second_uv_and_colour_domains():
    checked=[]
    for kind,domain in [('BYTE_COLOR','CORNER'),('FLOAT_COLOR','POINT')]:
        obj,bm,image=new_object(tint=False)
        leave_edit()
        colour=obj.data.color_attributes.new(name='Tint',type=kind,domain=domain)
        for value in colour.data:value.color=(.3,.4,.5,.2)
        second=obj.data.uv_layers.new(name='Second authored UV')
        for value in second.data:value.uv=(.2,.4)
        obj.data.uv_layers.active_index=1
        obj.data.uv_layers[0].active_render=True
        bpy.ops.object.mode_set(mode='EDIT')
        bm=bmesh.from_edit_mesh(obj.data);bm.faces.ensure_lookup_table()
        before=source_snapshot(obj,bm)
        assert addon.apply_texture_blend(bpy.context)
        assert source_snapshot(obj,bm)==before
        assert bm.loops.layers.uv.active.name=='Second authored UV'
        assert obj.data.uv_layers[0].active_render
        assert target_material(obj,bm)['sprotile_blend_tint_used']
        checked.append([kind,domain])
    return dict(colour_domains=checked,active_uv='preserved separately from render UV')


def test_linked_mesh():
    obj,bm,image=new_object(tint=True)
    leave_edit()
    duplicate=bpy.data.objects.new('Linked blend instance',obj.data)
    bpy.context.collection.objects.link(duplicate);duplicate.location.x=4
    obj.select_set(True);duplicate.select_set(True)
    bpy.context.view_layer.objects.active=obj
    bpy.ops.object.mode_set(mode='EDIT')
    bm=bmesh.from_edit_mesh(obj.data);bm.faces.ensure_lookup_table()
    count=len(obj.data.materials)
    assert addon.apply_texture_blend(bpy.context)
    assert len(obj.data.materials)==count+1
    assert blend_data(bm)==3
    assert len(bm.loops.layers.uv)==2   # the user's map (now showing A) and B
    assert bpy.ops.mesh.sprotile_remove_blend()=={'FINISHED'}
    assert bm.faces[0].material_index==0
    return 'Linked instances are applied once per mesh data block and restore one original binding.'


def test_view_projection():
    from mathutils import Quaternion
    obj,bm,image=new_object()
    area=next(area for area in bpy.context.window.screen.areas if area.type=='VIEW_3D')
    region=next(region for region in area.regions if region.type=='WINDOW')
    area.spaces.active.region_3d.view_rotation=Quaternion((1,0,0,0))
    bpy.context.scene.sprotile_patch_projection='VIEW'
    with bpy.context.temp_override(area=area,region=region):
        assert bpy.ops.mesh.sprotile_apply_blend()=={'FINISHED'}
    assert target_material(obj,bm).get('sprotile_blend_material')
    return 'View method works through a real 3D Viewport context.'


def test_existing_shared_layout():
    first,second=two_objects(tint_first=False)
    second.location.x=3
    for offset,obj in enumerate((first,second)):
        bm=bmesh.from_edit_mesh(obj.data)
        uv=bm.loops.layers.uv.active
        for face in bm.faces:
            for loop in face.loops:
                loop[uv].uv=(loop.vert.co.x+offset*2,loop.vert.co.y)
    bpy.context.scene.sprotile_patch_projection='EXISTING'
    assert addon.apply_texture_blend(bpy.context)
    spans=[]
    for obj in (first,second):
        bm=bmesh.from_edit_mesh(obj.data)
        layer=bm.loops.layers.float_vector.get(addon.BLEND_MASK_ATTRIBUTE)
        values=[loop[layer].x for face in bm.faces if face.select for loop in face.loops]
        spans.append((min(values),max(values)))
    assert abs(spans[0][0])<1e-6 and abs(spans[1][1]-1)<1e-6
    assert spans[0][1]<spans[1][0],spans
    return dict(mask_u_bounds=spans,scope='one shared authored gradient layout across objects')


def test_material_allocation_failure():
    first,second=two_objects()
    before=[source_snapshot(obj,bmesh.from_edit_mesh(obj.data)) for obj in (first,second)]
    count=len(bpy.data.materials)
    real=addon.build_blend_material
    calls=[0]
    def fail_second(*args,**kwargs):
        calls[0]+=1
        if calls[0]==2:raise MemoryError('Injected second material allocation failure')
        return real(*args,**kwargs)
    with patch.object(addon,'build_blend_material',side_effect=fail_second):
        assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert len(bpy.data.materials)==count
    assert [source_snapshot(obj,bmesh.from_edit_mesh(obj.data)) for obj in (first,second)]==before
    return 'A failed second material cleans the first new material before any source allocation.'


def test_save_reload_controls():
    obj,bm,image=new_object(tint=True)
    assert addon.apply_texture_blend(bpy.context)
    material=target_material(obj,bm)
    material.sprotile_blend_controls.direction='RIGHT_LEFT'
    material.sprotile_blend_controls.width=.6
    image.pack()
    leave_edit()
    path=HERE/'texture_blend_saved_state.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path))
    material=addon.active_blend_material(bpy.context)
    assert material is not None
    assert material.sprotile_blend_controls.direction=='RIGHT_LEFT'
    assert abs(material.sprotile_blend_controls.width-.6)<1e-6
    assert bpy.context.scene.sprotile_blend_a.image is not None
    material.sprotile_blend_controls.position=.2
    assert abs(addon.blend_nodes(material)['gradient'].inputs[1].default_value+.1)<1e-6
    return 'Captured images and per-material live controls persist through a real Blend save and reload.'


for name,fn in [
    ('Capture, swap and resized-atlas validation',test_capture_and_swap),
    ('Selected-face blend preserves original geometry, Tint, UVs and atlas',test_core_preservation),
    ('Material controls update the gradient live',test_live_controls),
    ('Untextured meshes retain unselected empty material faces',test_no_tint_and_empty_materials),
    ('Reapply and restore preserve the original material binding',test_remove_and_reapply),
    ('Separate image atlases work in one material',test_distinct_images),
    ('Patch methods, fits and shared gradient edges',test_methods_and_fit),
    ('Missing UVs and reserved names cancel safely',test_invalid_and_reserved),
    ('Chart failure is atomic across selected objects',test_atomic_bad_second),
    ('Source write failure rolls back every selected object',test_atomic_write_failure),
    ('Mixed Tint availability uses appropriate independent materials',test_multiobject_tint_variants),
    ('Empty selection and optional Tint handling',test_empty_and_disabled_tint),
    ('Texture blend supports Edit Mode Undo and Redo',test_undo_redo),
    ('Second active UV, byte corner and point Tint data are preserved',test_second_uv_and_colour_domains),
    ('Linked mesh data applies and restores once',test_linked_mesh),
    ('View projection uses a real viewport context',test_view_projection),
    ('Existing layout shares gradient bounds across selected objects',test_existing_shared_layout),
    ('Material allocation failure cleans all new resources',test_material_allocation_failure),
    ('Blend captures and controls persist through save and reload',test_save_reload_controls),
]:run(name,fn)

report=dict(blender=bpy.app.version_string,passed=sum(r['passed'] for r in RESULTS),
            total=len(RESULTS),results=RESULTS)
(HERE/'texture_blend_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
leave_edit()
addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
