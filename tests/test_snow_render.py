"""Compare native shader silhouettes with snow settings, including reversed directions."""
from pathlib import Path
import sys,json,math,traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh
results=[]
for mode in ('SHARED','SEPARATE'):
    for direction,angle in (('BOTTOM_TOP',0),('TOP_BOTTOM',0),('ANGLE',math.pi/4)):
        try:
            obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
            scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_material_mode=mode
            c=scene.sprotile_blend_defaults;c.direction=direction;c.angle=angle;c.position=.4;c.width=.025;c.smooth=False
            c.edge_style='SNOW';c.edge_height=.2;c.edge_frequency=3
            settings=addon.BlendSettings(**{k:getattr(c,k) for k in addon.BLEND_CONTROL_FIELDS})
            assert addon.apply_texture_blend(bpy.context);t.leave()
            other=t.object_mesh(mat,'Unedited user');other.location.x=2.2
            camera_data=bpy.data.cameras.new('Snow proof');camera=bpy.data.objects.new('Snow proof',camera_data)
            bpy.context.collection.objects.link(camera);camera.location=(2.1,.5,5);camera_data.type='ORTHO';camera_data.ortho_scale=4.2;scene.camera=camera
            scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=420;scene.render.resolution_y=100
            scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG';scene.view_settings.view_transform='Standard'
            path=t.HERE/f'snow-render-{mode}-{direction}.png';scene.render.filepath=str(path);bpy.ops.render.render(write_still=True)
            image=bpy.data.images.load(str(path),check_existing=False);pixels=list(image.pixels);bpy.data.images.remove(image)
            mapper=addon.shared_factor_mapper(settings);edge=addon.shared_edge_mapper(settings);checked=0
            for y in range(5,95,5):
                for x in range(5,95,5):
                    uv=((x+.5)/100,(y+.5)/100);factor,_=mapper(uv);tangent,amount=edge(uv)
                    factor-=abs(amount)*addon.snow_profile(tangent)
                    if -.5<factor<1.5:continue # Exclude antialiased silhouette pixels.
                    red,green=pixels[(y*420+x)*4:(y*420+x)*4+2]
                    assert (red>green)==(factor<.5),(mode,direction,x,y,factor,red,green)
                    checked+=1
            assert checked>200
            i=(50*420+300)*4;assert pixels[i+1]>pixels[i]*2
        except Exception:
            traceback.print_exc();results.append(dict(name=f'{mode}_{direction}',passed=False,traceback=traceback.format_exc()))
        else:results.append(dict(name=f'{mode}_{direction}',passed=True,silhouette_samples=checked))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'snow_render_results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
