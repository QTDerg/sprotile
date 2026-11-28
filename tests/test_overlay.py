"""Native overlay application, persistence, shader rollback and linear-light renders."""
import json
import base64
import importlib.util
import math
import struct
import sys
import traceback
import zlib
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t

addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
folder = t.HERE / 'logs/5.8.0'
folder.mkdir(parents=True, exist_ok=True)


def png(path, colors, width=16, height=16):
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag+data))
    scanline = b'\x00' + b''.join(bytes(rgb)*(width//len(colors)) for rgb in colors)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>2I5B',width,height,8,6,0,0,0))
                     + chunk(b'IDAT',zlib.compress(scanline*height)) + chunk(b'IEND',b''))
    return path


overlay1 = png(folder/'overlay-alpha.png', [(255,0,255,0),(0,0,0,255),(0,0,255,128),(0,255,0,255)])
overlay2 = png(folder/'second-overlay.png', [(5,80,150,255)]*4)


def load_b(path):
    assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(path)) == {'FINISHED'}
    return bpy.context.scene.sprotile_blend_b.image


def setup(mode='SHARED'):
    obj, bm, atlas, mat = t.setup()
    scene = bpy.context.scene
    for face in bm.faces:
        for loop in face.loops:
            loop[bm.loops.layers.float_color['Tint']] = (.5,.5,.5,1.)
    scene.sprotile_blend_material_mode = mode
    scene.sprotile_rectangle_corner_mode = 'AUTO'
    scene.sprotile_blend_defaults.opacity = 100
    scene.sprotile_blend_presets.clear()
    layer = load_b(overlay1)
    return obj, bm, atlas, mat, layer


def apply(obj, indices):
    t.select_faces(obj, indices)
    bpy.context.scene.sprotile_blend_settings_source = 'NEW'
    assert addon.apply_texture_blend(bpy.context)


def test_reuse_and_multiple_sources():
    obj, bm, atlas, mat, layer = setup()
    apply(obj,[0,1])
    count = len(mat.node_tree.nodes)
    t.capture(atlas,2,1)
    load_b(overlay1)
    apply(obj,[2,3])
    assert len(mat.node_tree.nodes)==count and len(obj.data.materials)==1 and len(bm.loops.layers.uv)==3   # authored, B, Factor
    assert len(addon.shared_overlay_bank(mat))==1
    second = load_b(overlay2)
    apply(obj,[2,3])
    assert set(n.image for n in addon.shared_overlay_bank(mat).values())=={layer,second}
    for indices,expected in (([0,1],layer),([2,3],second)):
        t.select_faces(obj,indices)
        recipe=addon.read_blend_recipe(bpy.context)
        assert recipe['b']['image']==expected and recipe['a']['image']==atlas
        assert recipe['settings']['edge_style']=='OVERLAY'
    addon.active_shared_patch(bpy.context).opacity=35
    assert abs(addon.read_blend_recipe(bpy.context)['settings']['opacity']-35)<1e-4
    t.select_faces(obj,[0,1])
    assert abs(addon.active_shared_patch(bpy.context).opacity-100)<1e-4


def test_presets_copy_and_rotate():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas,mat,layer=setup(mode)
        scene=bpy.context.scene
        scene.sprotile_blend_defaults.opacity=60
        apply(obj,[0,1])
        expected=addon.read_blend_recipe(bpy.context)
        assert bpy.ops.mesh.sprotile_pick_blend()=={'FINISHED'}
        assert scene.sprotile_blend_a.is_sampled and scene.sprotile_blend_b.image==layer
        assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=1)=={'FINISHED'}
        assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=-1)=={'FINISHED'}
        scene.sprotile_preset_name='Bars';assert bpy.ops.mesh.sprotile_save_preset(source='CURRENT')=={'FINISHED'}
        preset=addon.selected_preset(scene)
        assert preset.preview_data and addon.recipes_match(addon.preset_recipe(preset),expected)
        assert bpy.ops.mesh.sprotile_load_preset()=={'FINISHED'}
        assert bpy.ops.mesh.sprotile_find_preset()=={'FINISHED'}
        assert {f.index for f in bm.faces if f.select}=={0,1}
        c=addon.active_shared_patch(bpy.context) if mode=='SHARED' else addon.active_blend_material(bpy.context).sprotile_blend_controls
        c.opacity=32
        assert not addon.recipes_match(addon.read_blend_recipe(bpy.context),expected)


def test_same_atlas_and_legacy_coexist():
    obj,bm,atlas,mat,layer=setup()
    scene=bpy.context.scene
    t.capture(atlas,0,1);scene.sprotile_blend_defaults.edge_style='GRASS'
    apply(obj,[0,1]);before=addon.read_blend_recipe(bpy.context)
    scene.sprotile_blend_defaults.edge_style='OVERLAY'
    apply(obj,[2,3])
    assert addon.read_blend_recipe(bpy.context)['b']['image']==atlas
    assert len(obj.data.materials)==1 and len(bm.loops.layers.uv)==4   # authored, B, Factor, Edge
    t.select_faces(obj,[0,1])
    assert addon.recipes_match(before,addon.read_blend_recipe(bpy.context))
    t.select_faces(obj,[2,3])
    assert bpy.ops.mesh.sprotile_remove_blend()=={'FINISHED'}
    assert addon.active_shared_patch(bpy.context) is None


def test_bad_import_and_failed_apply():
    obj,bm,atlas,mat,layer=setup()
    scene=bpy.context.scene
    assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(folder/'absent.png'))=={'CANCELLED'}
    assert scene.sprotile_blend_b.image==layer
    apply(obj,[0,1])
    before=t.graph_state(mat);uv=t.uv_values(bm,addon.SHARED_FACTOR_UV)
    load_b(overlay2)
    real=bmesh.update_edit_mesh
    fail=[True]
    def fail_once(*args,**kwargs):
        if fail and fail.pop():
            raise RuntimeError('Injected overlay write failure')
        return real(*args,**kwargs)
    with patch.object(bmesh,'update_edit_mesh',side_effect=fail_once):
        assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert t.graph_state(mat)==before and t.uv_values(bm,addon.SHARED_FACTOR_UV)==uv
    assert addon.read_blend_recipe(bpy.context)['b']['image']==layer
    addon.shared_nodes(mat)['overlay_3_amount'].mute=True
    try:addon.read_blend_recipe(bpy.context)
    except ValueError:pass
    else:raise AssertionError('Muted overlay amount accepted')


def test_picker_and_normal_paint_use_base_atlas():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas,mat,layer=setup(mode)
        apply(obj,[0,1])
        material=mat if mode=='SHARED' else addon.active_blend_material(bpy.context)
        sampler=(next(iter(addon.shared_overlay_bank(mat).values())) if mode=='SHARED'
                 else addon.blend_nodes(material)['overlay_alpha'])
        material.node_tree.nodes.active=sampler
        assert addon.resolve_atlas_image(obj)==atlas
        bpy.context.scene.sprotile_active_col=2
        assert addon.map_selected_faces_to_active(bpy.context,'PER_FACE')
        assert all(obj.material_slots[bm.faces[i].material_index].material==mat for i in (0,1))
        assert addon.active_shared_patch(bpy.context) is None


def test_distinct_codes_in_one_patch():
    obj,bm,atlas,mat,layer=setup()
    second=t.material(atlas);obj.data.materials.append(second)
    bm.faces[0].material_index=1
    apply(obj,[0]);load_b(overlay2)
    apply(obj,[0,1])
    factor=bm.loops.layers.uv[addon.SHARED_FACTOR_UV]
    assert {bm.faces[i].loops[0][factor].uv.y for i in (0,1)}=={3,4}
    assert addon.read_blend_recipe(bpy.context)['b']['image']==bpy.context.scene.sprotile_blend_b.image
    addon.active_shared_patch(bpy.context).opacity=40
    assert {bm.faces[i].loops[0][factor].uv.y for i in (0,1)}=={3,4}
    assert abs(addon.read_blend_recipe(bpy.context)['settings']['opacity']-40)<.0001


def test_overlay_thumbnail_and_noop():
    obj,bm,atlas,mat,layer=setup();scene=bpy.context.scene
    apply(obj,[0,1])
    controls=addon.active_shared_patch(bpy.context)
    controls.opacity=60
    with patch.object(bmesh,'update_edit_mesh',side_effect=AssertionError('Unchanged opacity touched the mesh')):
        controls.opacity=controls.opacity
    scene.sprotile_preset_name='Preview';assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    raw=zlib.decompress(base64.b64decode(addon.selected_preset(scene).preview_data[2:]))
    base=raw[(48*24+6)*4:(48*24+6)*4+3]
    blue=raw[(48*24+30)*4:(48*24+30)*4+3]
    assert base[0]>190 and base[2]<10
    a=.60*128/255
    assert max(abs(c-round(b*(1-a)+top*a)) for c,b,top in zip(blue,base,(0,0,255)))<=2,(base,blue)


def test_upgrade_render_preserves_legacy_pixels():
    t.leave();addon.unregister()
    spec=importlib.util.spec_from_file_location('overlay_legacy',t.HERE/'fixtures/5.7.5/sprotile.py')
    old=importlib.util.module_from_spec(spec);sys.modules[spec.name]=old;spec.loader.exec_module(old);old.register();t.addon=old
    def left_pixels(name):
        scene=bpy.context.scene;path=folder/(name+'.exr');scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
        im=bpy.data.images.load(str(path),check_existing=False);pixels=list(im.pixels);bpy.data.images.remove(im)
        return [pixels[(y*200+x)*4+i] for y in range(5,95,5) for x in range(5,95,5) for i in range(3)]
    try:
        obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
        source=png(folder/'rgba-legacy.png',[(255,0,0,255)]*4+[(255,0,255,0),(0,0,0,255),(0,0,255,128),(0,255,0,255)],128,64)
        atlas=bpy.data.images.load(str(source),check_existing=True);atlas.pack()
        obj.data.materials[0]=t.material(atlas);t.capture(atlas,0,1)
        scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_defaults.edge_style='SNOW'
        assert old.apply_texture_blend(bpy.context);name=obj.name;t.leave()
        d=bpy.data.cameras.new('Before and after');cam=bpy.data.objects.new('Before and after',d);scene.collection.objects.link(cam)
        d.type='ORTHO';d.ortho_scale=2;cam.location=(1,.5,5);scene.camera=cam
        scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=200;scene.render.resolution_y=100;scene.render.resolution_percentage=100
        scene.render.image_settings.file_format='OPEN_EXR';scene.render.image_settings.color_depth='32'
        before=left_pixels('legacy-before')
        path=folder/'rgba-575.blend';bpy.ops.wm.save_as_mainfile(filepath=str(path))
    finally:old.unregister();t.addon=addon;addon.register()
    bpy.ops.wm.open_mainfile(filepath=str(path));obj=bpy.data.objects[name];t.select_faces(obj,[2,3]);scene=bpy.context.scene
    scene.sprotile_blend_defaults.edge_style='OVERLAY';apply(obj,[2,3]);t.leave()
    after=left_pixels('legacy-after')
    assert max(abs(a-b) for a,b in zip(before,after))<.002


def test_undo_save_reload():
    obj,bm,atlas,mat,layer=setup();scene=bpy.context.scene;name=obj.name;image_name=layer.name
    bpy.ops.ed.undo_push(message='Before overlay')
    assert bpy.ops.mesh.sprotile_apply_blend()=={'FINISHED'}
    bpy.ops.ed.undo_push(message='Overlay')
    assert bpy.ops.ed.undo()=={'FINISHED'}
    assert addon.active_shared_patch(bpy.context) is None
    assert bpy.ops.ed.redo()=={'FINISHED'}
    assert addon.read_blend_recipe(bpy.context)['b']['image'].name==image_name
    t.leave();obj=bpy.data.objects[name]
    obj.data.sprotile_blend_patches[-1].opacity=65
    scene=bpy.context.scene;scene.sprotile_blend_a.image.pack();scene.sprotile_blend_b.image.pack()
    filepath=folder/'overlay-roundtrip.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(filepath));bpy.ops.wm.open_mainfile(filepath=str(filepath))
    obj=bpy.data.objects[name];t.select_faces(obj,[0,1]);recipe=addon.read_blend_recipe(bpy.context)
    assert recipe['settings']['edge_style']=='OVERLAY' and abs(recipe['settings']['opacity']-65)<1e-4
    assert recipe['b']['image'].name==image_name and recipe['b']['image'].packed_file


def render_case(mode, same_atlas=False):
    obj,bm,atlas,mat,layer=setup(mode)
    if same_atlas:
        source=png(folder/'alpha-in-atlas.png',[(255,0,0,255)]*4+[(255,0,255,0),(0,0,0,255),(0,0,255,128),(0,255,0,255)],128,64)
        atlas=bpy.data.images.load(str(source),check_existing=True)
        obj.data.materials[0]=t.material(atlas)
        t.capture(atlas,0,1)
    apply(obj,[0,1]);scene=bpy.context.scene
    controls = addon.active_shared_patch(bpy.context) if mode=='SHARED' else addon.active_blend_material(bpy.context).sprotile_blend_controls
    camera_data=bpy.data.cameras.new('Overlay test camera');camera=bpy.data.objects.new('Overlay test',camera_data)
    bpy.context.collection.objects.link(camera);camera.location=(.5,.5,5);camera_data.type='ORTHO';camera_data.ortho_scale=1;scene.camera=camera
    scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=scene.render.resolution_y=100
    scene.render.resolution_percentage=100;scene.render.image_settings.file_format='OPEN_EXR'
    scene.render.image_settings.color_depth='32'
    def render(opacity):
        controls.opacity=opacity
        t.leave()
        path=folder/f'overlay-{mode}-{opacity}.exr'
        scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
        img=bpy.data.images.load(str(path),check_existing=False);data=list(img.pixels);bpy.data.images.remove(img)
        return [tuple(data[(50*100+x)*4:(50*100+x)*4+3]) for x in (12,37,62,87)]
    base=render(0)[0]
    assert base[0]>.7 and base[1]<.05,base
    def close(a,b):
        return max(abs(x-y) for x,y in zip(a,b))<.014
    for opacity in (100,50):
        rendered=render(opacity)
        for color,alpha,actual in zip(((1,0,1),(0,0,0),(0,0,1),(0,1,0)),(0,1,128/255,1),rendered):
            fac=alpha*opacity/100
            expected=tuple(a*(1-fac)+b*fac for a,b in zip(base,color))
            assert close(actual,expected),(mode,opacity,color,actual,expected)


results=[]
for test in (test_reuse_and_multiple_sources,test_presets_copy_and_rotate,test_same_atlas_and_legacy_coexist,
             test_bad_import_and_failed_apply,test_picker_and_normal_paint_use_base_atlas,test_distinct_codes_in_one_patch,
             test_overlay_thumbnail_and_noop,test_undo_save_reload,test_upgrade_render_preserves_legacy_pixels):
    try:test()
    except Exception:results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
for mode, same_atlas in (('SHARED',False),('SEPARATE',False),('SHARED',True)):
    label='render_'+mode+('_atlas' if same_atlas else '_png')
    try:render_case(mode,same_atlas)
    except Exception:results.append(dict(name=label,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=label,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'overlay_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
