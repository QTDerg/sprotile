"""Render actual gradient colours and verify the saved standard-node material is independent."""
from pathlib import Path
import importlib.util
import json
import sys
import traceback

import bpy

HERE=Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_blend_render')
addon.register()
RESULTS=[]


def run(name,fn):
    try:detail=fn()
    except Exception:
        RESULTS.append(dict(name=name,passed=False,traceback=traceback.format_exc()))
        traceback.print_exc()
    else:RESULTS.append(dict(name=name,passed=True,detail=detail))


bpy.ops.object.select_all(action='SELECT');bpy.ops.object.delete(use_global=False)
image=bpy.data.images.new('Render proof atlas',width=128,height=64,float_buffer=True)
image.colorspace_settings.name='Non-Color'
snow=(.8,.85,.95,1);grass=(.06,.4,.08,1)
image.pixels.foreach_set([value for y in range(64) for x in range(128) for value in (snow if x<64 else grass)])
mesh=bpy.data.meshes.new('Render proof')
mesh.from_pydata([(0,0,0),(2,0,0),(2,1,0),(0,1,0)],[],[(0,1,2),(0,2,3)])
obj=bpy.data.objects.new('Render proof',mesh);bpy.context.collection.objects.link(obj)
layer=mesh.uv_layers.new(name='Original UV')
for polygon in mesh.polygons:
    for index in polygon.loop_indices:
        vertex=mesh.vertices[mesh.loops[index].vertex_index].co
        layer.data[index].uv=(vertex.x/2,vertex.y)
obj.select_set(True);bpy.context.view_layer.objects.active=obj
bpy.ops.object.mode_set(mode='EDIT');bpy.ops.mesh.select_all(action='SELECT')
scene=bpy.context.scene
scene.sprotile_blend_material_mode='SEPARATE'
scene.sprotile_tile_size=64;scene.sprotile_tile_mode='FULL'
scene.sprotile_active_col=0;scene.sprotile_active_row=0
scene.sprotile_rotation='0';scene.sprotile_flip_u=False;scene.sprotile_flip_v=False
scene.sprotile_use_uv_inset=True;scene.sprotile_uv_inset_px=.25
addon.capture_blend_tile(scene,'A',image)
scene.sprotile_active_col=1;addon.capture_blend_tile(scene,'B',image)
scene.sprotile_patch_projection='EXISTING';scene.sprotile_patch_fit='FILL'
scene.sprotile_blend_use_tint=False
defaults=scene.sprotile_blend_defaults
defaults.direction='TOP_BOTTOM';defaults.position=.5;defaults.width=.5;defaults.smooth=False
assert addon.apply_texture_blend(bpy.context)
material=addon.active_blend_material(bpy.context)
bpy.ops.object.mode_set(mode='OBJECT')
camera_data=bpy.data.cameras.new('Proof camera');camera=bpy.data.objects.new('Proof camera',camera_data)
bpy.context.collection.objects.link(camera)
camera.location=(1,.5,5);camera.data.type='ORTHO';camera.data.ortho_scale=2
scene.camera=camera
scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'))
scene.render.resolution_x=128;scene.render.resolution_y=64;scene.render.resolution_percentage=100
scene.render.image_settings.file_format='PNG';scene.view_settings.view_transform='Standard'


def rendered(name):
    path=HERE/(name+'.png');scene.render.filepath=str(path)
    bpy.ops.render.render(write_still=True)
    loaded=bpy.data.images.load(str(path),check_existing=False)
    try:
        data=list(loaded.pixels)
        return {label:tuple(data[(y*128+64)*4:(y*128+64)*4+3])
                for label,y in [('bottom',4),('middle',32),('top',59)]}
    finally:bpy.data.images.remove(loaded)


first={}
def test_endpoints_and_middle():
    first.update(rendered('blend-render-proof'))
    bottom,middle,top=first['bottom'],first['middle'],first['top']
    assert top[0]>.7 and top[2]>.7,first
    assert bottom[1]>bottom[0]*1.8 and bottom[1]>bottom[2]*1.8,first
    assert bottom[0]+.05<middle[0]<top[0]-.05,first
    return first


second={}
def test_live_position():
    material.sprotile_blend_controls.position=.15
    material.sprotile_blend_controls.width=.2
    second.update(rendered('blend-render-live-update'))
    assert second['middle'][0]>first['middle'][0]+.15,(first,second)
    return dict(before=first['middle'],after=second['middle'])


def test_without_addon():
    addon.unregister()
    actual=rendered('blend-render-without-addon')
    assert all(abs(a-b)<.01 for a,b in zip(actual['middle'],second['middle'])),actual
    return dict(colour=actual['middle'],material='standard Blender nodes, add-on unregistered')


run('Snow and grass render at opposite ends with a mixed midpoint',test_endpoints_and_middle)
run('Changing live position changes the rendered blend without remapping',test_live_position)
run('Generated material still renders with Sprotile unregistered',test_without_addon)
report=dict(blender=bpy.app.version_string,passed=sum(r['passed'] for r in RESULTS),total=len(RESULTS),results=RESULTS)
(HERE/'blend_render_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
if report['passed']!=report['total']:raise SystemExit(1)
