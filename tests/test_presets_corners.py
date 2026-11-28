"""Saved recipes, exact-use selection and manually assigned rectangle corners."""
from pathlib import Path
import sys
import json
import traceback
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh
from mathutils import Matrix


def setup():
    obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
    scene.sprotile_blend_presets.clear();scene.sprotile_preset_index=0;scene.sprotile_preset_name='Grass / castle'
    scene.sprotile_rectangle_corner_mode='AUTO';scene.sprotile_blend_settings_source='NEW'
    assert addon.apply_texture_blend(bpy.context)
    return obj,bm,atlas,mat


def test_save_load_isolation():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene;before=t.mesh_state(obj)
    uv=[t.uv_values(bm,n) for n in t.BLEND_ROLES];counts=(len(bpy.data.materials),len(bpy.data.images))
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    preset=scene.sprotile_blend_presets[0];recipe=addon.preset_recipe(preset)
    assert preset.name=='Grass / castle' and preset.uid and preset.preview_data.startswith('1:')
    addon.active_shared_patch(bpy.context).position=.1
    assert abs(preset.settings.position-.5)<1e-6
    assert bpy.ops.mesh.sprotile_load_preset()=={'FINISHED'}
    assert scene.sprotile_blend_settings_source=='NEW'
    assert abs(scene.sprotile_blend_defaults.position-.5)<1e-6
    scene.sprotile_blend_defaults.width=.2
    assert abs(preset.settings.width-.6)<1e-6
    assert [t.uv_values(bm,n) for n in t.BLEND_ROLES]==uv
    assert t.mesh_state(obj)==before and (len(bpy.data.materials),len(bpy.data.images))==counts
    assert bpy.ops.mesh.sprotile_save_preset(source='CURRENT')=={'FINISHED'}
    assert scene.sprotile_blend_presets[1].name=='Grass / castle 2'


def test_find_matching_faces():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    t.select_faces(obj,[2,3]);t.capture(atlas,2,3);scene.sprotile_blend_settings_source='NEW'
    assert addon.apply_texture_blend(bpy.context)
    scene.sprotile_preset_name='Ice / grass';assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    original_uv=[t.uv_values(bm,n) for n in t.BLEND_ROLES]
    scene.sprotile_preset_index=0
    assert bpy.ops.mesh.sprotile_find_preset()=={'FINISHED'}
    assert [f.index for f in bm.faces if f.select]==[0,1]
    assert [t.uv_values(bm,n) for n in t.BLEND_ROLES]==original_uv
    t.leave();scene.sprotile_preset_index=1
    assert bpy.ops.mesh.sprotile_find_preset()=={'FINISHED'}
    bm=bmesh.from_edit_mesh(obj.data);bm.faces.ensure_lookup_table()
    assert [f.index for f in bm.faces if f.select]==[2,3]
    assert len(obj.data.materials)==1
    addon.active_shared_patch(bpy.context).width=.1
    assert bpy.ops.mesh.sprotile_find_preset()=={'CANCELLED'},'Changed settings are not an exact recipe match'


def test_remove_and_failed_load():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    before=[t.uv_values(bm,n) for n in t.BLEND_ROLES]
    scene.sprotile_active_col=2;addon.capture_blend_tile(scene,'A',atlas)
    col=scene.sprotile_blend_a.col;atlas.scale(512,64)
    assert bpy.ops.mesh.sprotile_load_preset()=={'CANCELLED'}
    assert scene.sprotile_blend_a.col==col and not scene.sprotile_blend_a.is_sampled
    assert bpy.ops.mesh.sprotile_remove_preset()=={'FINISHED'}
    assert not scene.sprotile_blend_presets
    assert [t.uv_values(bm,n) for n in t.BLEND_ROLES]==before


def test_preset_save_reload():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    uid=scene.sprotile_blend_presets[0].uid;atlas.pack();t.leave()
    thumbnail=scene.sprotile_blend_presets[0].preview_data
    path=t.HERE/'preset_library_saved.blend';bpy.ops.wm.save_as_mainfile(filepath=str(path));bpy.ops.wm.open_mainfile(filepath=str(path))
    scene=bpy.context.scene
    assert scene.sprotile_blend_presets[0].uid==uid and scene.sprotile_blend_presets[0].name=='Grass / castle'
    assert scene.sprotile_blend_presets[0].preview_data==thumbnail
    assert bpy.ops.mesh.sprotile_load_preset()=={'FINISHED'}
    assert scene.sprotile_blend_a.is_sampled and scene.sprotile_blend_settings_source=='NEW'


def corner_object():
    obj,bm,atlas,mat=setup();t.leave()
    mesh=bpy.data.meshes.new('Bevelled fan');coords=[(.2,0,0),(.8,0,0),(1,.2,0),(1,.8,0),(.8,1,0),(.2,1,0),(0,.8,0),(0,.2,0),(.5,.5,0)]
    mesh.from_pydata(coords,[],[(i,(i+1)%8,8) for i in range(8)]);mesh.materials.append(mat)
    obj=bpy.data.objects.new('Manual corners',mesh);bpy.context.collection.objects.link(obj)
    bm=t.select_faces(obj,list(range(8)));bm.verts.ensure_lookup_table()
    return obj,bm


def assign(bm,index,corner):
    for face in bm.faces:face.select_set(False)
    for v in bm.verts:v.select_set(False)
    bm.verts.ensure_lookup_table();bm.verts[index].select_set(True);bm.select_history.clear();bm.select_history.add(bm.verts[index])
    assert bpy.ops.mesh.sprotile_mark_corner(corner=corner)=={'FINISHED'}


def test_manual_corners_and_undo():
    obj,bm=corner_object();scene=bpy.context.scene;name=obj.name
    original=[tuple(v.co) for v in bm.verts]
    for corner,index in enumerate((0,1,4,5),1):assign(bm,index,corner)
    for face in bm.faces:face.select_set(True)
    scene.sprotile_patch_projection='SURFACE';scene.sprotile_use_uv_inset=False;scene.sprotile_active_col=0
    bpy.ops.ed.undo_push(message='Before marked fit')
    assert bpy.ops.mesh.sprotile_map_patch()=={'FINISHED'}
    layer=bm.loops.layers.uv.active;marks=addon.read_rectangle_corners(obj.data,bm,list(bm.faces))
    for vertex,expected in zip(marks,((0,0),(.25,0),(.25,1),(0,1))):
        assert all(max(abs(a-b) for a,b in zip(loop[layer].uv,expected))<1e-6 for loop in vertex.link_loops)
    assert [tuple(v.co) for v in bm.verts]==original
    bpy.ops.ed.undo_push(message='After marked fit');assert bpy.ops.ed.undo()=={'FINISHED'}
    obj=bpy.data.objects[name];bm=bmesh.from_edit_mesh(obj.data);assert not bm.loops.layers.uv
    assert len(addon.read_rectangle_corners(obj.data,bm,list(bm.faces)))==4
    assert bpy.ops.ed.redo()=={'FINISHED'}


def test_bad_manual_order_is_atomic():
    obj,bm=corner_object();scene=bpy.context.scene
    for corner,index in enumerate((0,4,2,6),1):assign(bm,index,corner)
    for face in bm.faces:face.select_set(True)
    scene.sprotile_patch_projection='SURFACE'
    assert bpy.ops.mesh.sprotile_map_patch()=={'CANCELLED'}
    assert not bm.loops.layers.uv
    assert bpy.ops.mesh.sprotile_mark_corner(clear=True)=={'FINISHED'}
    assert scene.sprotile_rectangle_corner_mode=='AUTO'
    assert bpy.ops.mesh.sprotile_map_patch()=={'FINISHED'}


def test_preview_is_read_only_and_stale_guard():
    obj,bm=corner_object();scene=bpy.context.scene
    for corner,index in enumerate((0,1,4,5),1):assign(bm,index,corner)
    for face in bm.faces:face.select_set(True)
    scene.sprotile_patch_projection='SURFACE';scene.sprotile_use_uv_inset=False;scene.sprotile_active_col=0
    signature=addon.rectangle_preview_signature(bpy.context);vertices=[tuple(v.co) for v in bm.verts]
    pixels=addon.rectangle_preview_pixels(bpy.context,size=48)
    assert len(pixels)==48*48*4 and any(pixels[3::4])
    assert not bm.loops.layers.uv and [tuple(v.co) for v in bm.verts]==vertices
    scene.sprotile_active_col=1
    reports=[];fake=SimpleNamespace(signature=signature,report=lambda *args:reports.append(args))
    assert addon.MESH_OT_sprotile_preview_rectangle.execute(fake,bpy.context)=={'CANCELLED'}
    assert reports and not bm.loops.layers.uv


def test_preview_reads_bounded_region_once():
    class PixelBuffer:
        def __init__(self,width,height,channels):self.length=width*height*channels;self.channels=channels;self.reads=[]
        def __len__(self):return self.length
        def __getitem__(self,index):
            assert isinstance(index,slice),'Preview must not repeatedly access individual RNA pixels'
            self.reads.append(index)
            return tuple((i%self.channels)/10 for i in range(index.start,index.stop))
    for channels in (1,2,4):
        data=PixelBuffer(1024,2048,channels);image=SimpleNamespace(size=(1024,2048),pixels=data)
        sample=addon.image_rgb_sampler(image,[(.1,.2),(.12,.23)])
        expected=(0.,.1,.2) if channels==4 else (0.,0.,0.)
        for _ in range(1000):assert max(abs(a-b) for a,b in zip(sample((.11,.21)),expected))<1e-7
        assert len(data.reads)==1 and data.reads[0].stop-data.reads[0].start<data.length//10
    data=PixelBuffer(4096,8192,4);image=SimpleNamespace(size=(4096,8192),pixels=data)
    try:addon.image_rgb_sampler(image)
    except ValueError:pass
    else:raise AssertionError('Unbounded full-atlas Python allocation accepted')
    assert not data.reads


results=[]
for test in (test_save_load_isolation,test_find_matching_faces,test_remove_and_failed_load,
             test_preset_save_reload,test_manual_corners_and_undo,test_bad_manual_order_is_atomic,
             test_preview_is_read_only_and_stale_guard,test_preview_reads_bounded_region_once):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'presets_corners_results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
