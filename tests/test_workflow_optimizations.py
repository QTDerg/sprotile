"""Validated destination reuse, explicit blend workflows and picker work bounds."""
from pathlib import Path
import sys
import json
import traceback
from types import SimpleNamespace, MethodType
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh


def setup():
    result=t.setup();bpy.context.scene.sprotile_blend_settings_source='ACTIVE';return result


def test_rectangle_solved_once():
    obj,bm,atlas,mat=setup()
    scene=bpy.context.scene;scene.sprotile_patch_projection='SURFACE';scene.sprotile_patch_fit='RECTANGLE'
    before=t.mesh_state(obj)
    with patch.object(addon,'rectangle_patch_chart',wraps=addon.rectangle_patch_chart) as solve:
        assert addon.map_selected_patches_to_active(bpy.context)
        assert solve.call_count==1,solve.call_count
    after=t.mesh_state(obj)
    assert after['geometry']==before['geometry'] and after['tint']==before['tint']


def test_new_blend_does_not_edit_existing():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_blend_material_mode=mode
        assert addon.apply_texture_blend(bpy.context)
        old=addon.active_blend_settings(bpy.context);old.position=.2
        before=t.uv_values(bm,addon.SHARED_FACTOR_UV)
        scene.sprotile_blend_settings_source='NEW'
        controls=addon.active_blend_settings(bpy.context)
        assert controls==scene.sprotile_blend_defaults
        controls.position=.8;controls.width=.14
        assert abs(old.position-.2)<1e-6
        assert t.uv_values(bm,addon.SHARED_FACTOR_UV)==before
        assert addon.apply_texture_blend(bpy.context)
        assert scene.sprotile_blend_settings_source=='ACTIVE'
        assert abs(addon.active_blend_settings(bpy.context).position-.8)<1e-6


def test_view_memory_and_resize():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    preview=SimpleNamespace(zoom=1.,offset_x=0.,offset_y=0.,view_key=None)
    addon.set_preview_image(preview,scene,atlas)
    preview.zoom=4.5;preview.offset_x=123.;preview.offset_y=-72.
    addon.remember_preview_view(preview)
    reopened=SimpleNamespace(zoom=1.,offset_x=0.,offset_y=0.,view_key=None)
    addon.set_preview_image(reopened,scene,atlas)
    assert (reopened.zoom,reopened.offset_x,reopened.offset_y)==(4.5,123.,-72.)
    atlas.name='Renamed atlas';addon.set_preview_image(reopened,scene,atlas);assert reopened.zoom==4.5
    atlas.scale(128,128);addon.set_preview_image(reopened,scene,atlas);assert reopened.zoom==1.
    for i in range(100):
        preview.view_key=(i,i,128,128);addon.remember_preview_view(preview)
    assert len(addon._preview_views)<=64
    addon.force_cleanup();assert not addon._preview_views


def test_focus_and_grid():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    preview=SimpleNamespace(zoom=1.,offset_x=0.,offset_y=0.,atlas_width=4096,atlas_height=8192)
    preview.atlas_rect=MethodType(addon.MESH_OT_sprotile_preview_helper.atlas_rect,preview)
    region=SimpleNamespace(width=1200,height=900)
    with patch.object(addon,'preview_available_width',return_value=1200):
        addon.focus_preview_tile(preview,scene,region,30,80,64,64)
        rect=preview.atlas_rect(scene,region);left,width,top=addon.preview_panel_rect(scene,region)
        uv=addon.tile_uv_bounds(30,80,64,64,4096,8192)
        assert abs(rect[0]+(uv[0]+uv[2]/2)*rect[2]-(left+width/2))<1e-6
        assert abs(rect[1]+(uv[1]+uv[3]/2)*rect[3]-top/2)<1e-6
        assert preview.zoom>1
    assert not addon.visible_atlas_grid((0,0,256,512),2,2,128,256,256,(0,0,300,700))
    lines=addon.visible_atlas_grid((-5000,-5000,10000,10000),10,10,1000,1000,1000,(0,0,300,600))
    assert len(lines)<=2*(31+61)
    assert all(0<=x<=300 and 0<=y<=600 for x,y in lines)
    # Non-divisible atlas: retain the ungridded strip below the last full tile.
    lines=addon.visible_atlas_grid((20,30,400,300),128,128,3,2,75/32,(0,0,600,600))
    assert min(y for x,y in lines)==74


def test_ignored_events_skip_work():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    area=SimpleNamespace(tag_redraw=lambda:None)
    region=SimpleNamespace(x=0,y=0,width=1200,height=900)
    preview=SimpleNamespace(stop_requested=False,area=area,is_panning=False,panel_drag=None,
                            hover_col=-1,hover_row=-1,mouse_pos=(-1,-1),image=atlas)
    context=SimpleNamespace(area=area,scene=scene,active_object=obj)
    event=SimpleNamespace(type='TIMER',value='NOTHING',mouse_x=200,mouse_y=300)
    with patch.object(addon,'area_is_alive',return_value=True),patch.object(addon,'get_window_region',return_value=region), \
         patch.object(addon,'resolve_atlas_image',side_effect=AssertionError('No atlas lookup for ignored event')), \
         patch.object(area,'tag_redraw',side_effect=AssertionError('No redraw for ignored event')):
        assert addon.MESH_OT_sprotile_preview_helper._modal(preview,context,event)=={'PASS_THROUGH'}


results=[]
for test in (test_rectangle_solved_once,test_new_blend_does_not_edit_existing,test_view_memory_and_resize,
             test_focus_and_grid,test_ignored_events_skip_work):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'workflow_optimizations_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
