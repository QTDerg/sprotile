"""Native grass and snow renders prove a small feather creates a wider mixed-colour band."""
from pathlib import Path
import sys,json,traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh
results=[]
for mode in ('SHARED','SEPARATE'):
    for style in ('GRASS','SNOW'):
        try:
            obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
            scene.sprotile_blend_material_mode=mode;scene.sprotile_blend_settings_source='NEW'
            c=scene.sprotile_blend_defaults;c.edge_style=style;c.direction='BOTTOM_TOP';c.position=.4
            c.edge_height=.15;c.edge_frequency=3;c.width=0;c.smooth=True
            assert addon.apply_texture_blend(bpy.context);scene.sprotile_blend_settings_source='ACTIVE'
            data=bpy.data.cameras.new('Feather proof');camera=bpy.data.objects.new('Feather proof',data)
            bpy.context.collection.objects.link(camera);camera.location=(.5,.5,5);data.type='ORTHO';data.ortho_scale=1;scene.camera=camera
            scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=scene.render.resolution_y=200
            scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG';scene.view_settings.view_transform='Standard'
            mixed=[]
            for percent in (0,2,5):
                assert bpy.ops.mesh.sprotile_feather(percent=percent)=={'FINISHED'}
                path=t.HERE/f'feather-{mode}-{style}-{percent}.png';scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
                image=bpy.data.images.load(str(path),check_existing=False);pixels=list(image.pixels);bpy.data.images.remove(image)
                count=sum(pixels[(y*200+x)*4]>.25 and pixels[(y*200+x)*4+1]>.25 for y in range(20,180) for x in range(10,190))
                mixed.append(count)
            assert mixed[0]<mixed[1] and mixed[2]>mixed[1]*1.3,(mode,style,mixed)
        except Exception:
            traceback.print_exc();results.append(dict(name=mode+'_'+style,passed=False,traceback=traceback.format_exc()))
        else:results.append(dict(name=mode+'_'+style,passed=True,mixed_pixels_at_0_2_5_percent=mixed))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'feather_render_results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
