"""Native renders prove whole-blend copying and quarter-turn orientation."""
from pathlib import Path
import sys
import json
import traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh


def run_mode(mode):
    obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
    pixels=[]
    for y in range(64):
        for x in range(256):
            u,v=(x%64)/63,y/63
            color=(.2+.6*u,.04,.1+.2*v,1) if x<64 else (.03,.1+.6*v,.2+.1*u,1)
            pixels.extend(color)
    atlas.pixels.foreach_set(pixels)
    scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_material_mode=mode
    c=scene.sprotile_blend_defaults;c.direction='RIGHT_LEFT';c.position=.23;c.width=.39;c.smooth=True
    assert addon.apply_texture_blend(bpy.context)
    t.leave()
    camera_data=bpy.data.cameras.new('Copy proof');camera=bpy.data.objects.new('Copy proof',camera_data)
    bpy.context.collection.objects.link(camera);camera.location=(.5,.5,5)
    camera.data.type='ORTHO';camera.data.ortho_scale=1;scene.camera=camera
    scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=scene.render.resolution_y=64
    scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
    scene.view_settings.view_transform='Standard'
    def render(name):
        path=t.HERE/f'copy-render-{mode}-{name}.png';scene.render.filepath=str(path)
        bpy.ops.render.render(write_still=True)
        image=bpy.data.images.load(str(path),check_existing=False)
        try:return list(image.pixels)
        finally:bpy.data.images.remove(image)
    original=render('source')
    t.select_faces(obj,[0]);assert bpy.ops.mesh.sprotile_pick_blend()=={'FINISHED'}
    assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=1)=={'FINISHED'}
    t.select_faces(obj,[2,3]);assert addon.apply_texture_blend(bpy.context)
    t.leave();camera.location.x=1.5
    copied=render('rotated-copy')
    differences=[]
    for x in (8,20,32,44,55):
        for y in (8,20,32,44,55):
            a=(y*64+x)*4;b=(x*64+(63-y))*4
            differences.extend(abs(copied[a+i]-original[b+i]) for i in range(3))
    assert max(differences)<.035,(mode,max(differences))
    return dict(max_channel_difference=max(differences),sampled_pixels=25)


results=[]
for mode in ('SHARED','SEPARATE'):
    try:detail=run_mode(mode)
    except Exception:
        traceback.print_exc();results.append(dict(name=mode,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=mode,passed=True,detail=detail))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'blend_copy_render_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
