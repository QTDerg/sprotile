"""Prove an ordinary tile becomes visible over a former blend in a real render."""
from pathlib import Path
import sys
import json
import traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh
results=[]
for mode in ('SHARED','SEPARATE'):
    try:
        obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
        scene.sprotile_blend_material_mode=mode;scene.sprotile_blend_settings_source='NEW'
        assert addon.apply_texture_blend(bpy.context)
        t.select_faces(obj,[0]);scene.sprotile_active_col=2
        assert bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE')=={'FINISHED'}
        t.leave()
        camera_data=bpy.data.cameras.new('Paint proof');camera=bpy.data.objects.new('Paint proof',camera_data)
        bpy.context.collection.objects.link(camera);camera.location=(.5,.5,5)
        camera.data.type='ORTHO';camera.data.ortho_scale=1;scene.camera=camera
        scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=scene.render.resolution_y=64
        scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
        scene.view_settings.view_transform='Standard'
        path=t.HERE/f'paint-replace-{mode}.png';scene.render.filepath=str(path)
        bpy.ops.render.render(write_still=True)
        image=bpy.data.images.load(str(path),check_existing=False)
        try:
            pixels=list(image.pixels)
            def rgb(x,y):return pixels[(y*64+x)*4:(y*64+x)*4+3]
            painted,untouched=rgb(48,16),rgb(16,48)
            assert painted[2]>painted[0]*3 and painted[2]>painted[1]*3,(mode,painted)
            assert max(untouched[:2])>untouched[2]*2,(mode,untouched)
        finally:bpy.data.images.remove(image)
    except Exception:
        traceback.print_exc();results.append(dict(name=mode,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=mode,passed=True,painted=painted,untouched=untouched))
report=dict(results=results,passed=sum(row['passed'] for row in results),total=len(results))
(t.HERE/'paint_replace_render_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
