"""Native renders verify grass tufts vary across a flat two-triangle patch."""
from pathlib import Path
import sys,json,traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh
results=[]
for mode in ('SHARED','SEPARATE'):
    try:
        obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
        scene.sprotile_rectangle_corner_mode='AUTO';scene.sprotile_blend_material_mode=mode;scene.sprotile_blend_settings_source='NEW'
        c=scene.sprotile_blend_defaults;c.direction='BOTTOM_TOP';c.position=.5;c.width=.025;c.smooth=False
        c.edge_style='GRASS';c.edge_height=.18;c.edge_frequency=7
        assert addon.apply_texture_blend(bpy.context)
        t.leave();other=t.object_mesh(mat,'Unedited shared user');other.location.x=2.2
        camera_data=bpy.data.cameras.new('Grass proof');camera=bpy.data.objects.new('Grass proof',camera_data)
        bpy.context.collection.objects.link(camera);camera.location=(2.1,.5,5);camera.data.type='ORTHO';camera.data.ortho_scale=4.2;scene.camera=camera
        scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=420;scene.render.resolution_y=100
        scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG';scene.view_settings.view_transform='Standard'
        def render(name):
            path=t.HERE/f'grass-render-{mode}-{name}.png';scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
            image=bpy.data.images.load(str(path),check_existing=False)
            try:return list(image.pixels)
            finally:bpy.data.images.remove(image)
        first=render('tufts')
        def rgb(data,x,y):return data[(y*420+x)*4:(y*420+x)*4+3]
        row=[rgb(first,x,57) for x in range(5,95)]
        red=sum(color[0]>color[1]*1.5 for color in row);green=sum(color[1]>color[0]*1.5 for color in row)
        assert red>5 and green>5,(mode,red,green)
        # Another user without the grass UV map must retain its original atlas colour.
        assert rgb(first,300,50)[1]>rgb(first,300,50)[0]*2
        c=obj.data.sprotile_blend_patches[0] if mode=='SHARED' else obj.data.materials[1].sprotile_blend_controls
        c.edge_height=0
        second=render('zero-height')
        assert all(rgb(second,x,57)[1]>rgb(second,x,57)[0]*1.5 for x in range(5,95))
        assert max(abs(a-b) for a,b in zip(rgb(first,300,50),rgb(second,300,50)))<.01
    except Exception:
        traceback.print_exc();results.append(dict(name=mode,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=mode,passed=True,red_tuft_samples=red,green_gap_samples=green))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results));(t.HERE/'grass_render_results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
