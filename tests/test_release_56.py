"""5.6 edge cases and work-count guards in real Blender data."""
from pathlib import Path
import sys
import json
import traceback
from types import SimpleNamespace, MethodType
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh
from mathutils import Matrix   # after bpy: the stand-alone bpy module provides mathutils


def setup():
    result=t.setup();bpy.context.scene.sprotile_blend_settings_source='ACTIVE';return result


def preview():
    result=SimpleNamespace(zoom=3.,offset_x=40.,offset_y=-30.,atlas_width=128,atlas_height=64)
    result.atlas_rect=MethodType(addon.MESH_OT_sprotile_preview_helper.atlas_rect,result)
    return result


def test_focus_clamps_stale_tile():
    p=preview();scene=bpy.context.scene;region=SimpleNamespace(width=1000,height=700)
    with patch.object(addon,'preview_available_width',return_value=1000):
        addon.focus_preview_tile(p,scene,region,99,99,64,64)
        rect=p.atlas_rect(scene,region);left,width,top=addon.preview_panel_rect(scene,region)
        # Painting clamps this stale selection to tile (1, 0); focus must agree.
        assert abs(rect[0]+.75*rect[2]-(left+width/2))<1e-6
        assert abs(rect[1]+.5*rect[3]-top/2)<1e-6


def test_focus_missing_region_preserves_view():
    p=preview()
    try:addon.focus_preview_tile(p,bpy.context.scene,None,0,0,64,64)
    except ValueError:pass
    else:raise AssertionError('Missing region must cancel cleanly')
    assert (p.zoom,p.offset_x,p.offset_y)==(3.,40.,-30.)


def test_brush_cache_and_geometry():
    obj,bm,atlas,mat=setup();target=addon.PaintTarget(obj);face=bm.faces[0]
    with patch.object(addon,'upright_face_uvs',wraps=addon.upright_face_uvs) as align:
        assert target.map_face(face,0,0,64,64,256,64,0,False,False,0)
        for _ in range(20):assert not target.map_face(face,0,0,64,64,256,64,0,False,False,0)
        assert align.call_count==1,align.call_count
        # A tile/rotation change reuses geometry, but still updates destination UVs.
        assert target.map_face(face,1,0,64,64,256,64,90,False,False,0)
        assert align.call_count==1
        face.verts[0].co.z += .25
        target.map_face(face,1,0,64,64,256,64,90,False,False,0)
        assert align.call_count==2
    assert target.restore()
    # Reordering loops/vertices cannot reuse an unrelated cached orientation.
    assert all(isinstance(key,tuple) for key in target._orientation_cache)


def test_shared_axis_once():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    scene.sprotile_blend_defaults.direction='ANGLE';scene.sprotile_blend_defaults.angle=.7
    with patch.object(addon,'blend_axis',wraps=addon.blend_axis) as axis:
        assert addon.apply_texture_blend(bpy.context)
        assert axis.call_count==1,axis.call_count


def test_ownership_checked_once():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_patch_projection='SURFACE'
    with patch.object(addon,'blend_mesh_version',wraps=addon.blend_mesh_version) as check:
        assert addon.apply_texture_blend(bpy.context)
        assert check.call_count==1,check.call_count


def test_invalid_focus_does_not_open_preview():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_tile_size=256
    area=next(a for a in bpy.context.screen.areas if a.type=='VIEW_3D')
    reports=[];operator=SimpleNamespace(target='CURRENT',report=lambda *args:reports.append(args))
    assert addon._preview_operator is None
    with bpy.context.temp_override(area=area):
        assert addon.MESH_OT_sprotile_focus_atlas.execute(operator,bpy.context)=={'CANCELLED'}
    assert reports and addon._preview_operator is None


def test_cache_bound_and_link_change():
    obj,bm,atlas,mat=setup();target=addon.PaintTarget(obj);face=bm.faces[0]
    for i in range(530):
        face.verts[0].co.z=i*.001
        target.map_face(face,0,0,64,64,256,64,0,False,False,0)
    assert len(target._orientation_cache)<=512
    assert all(isinstance(value,float) for signature in target._orientation_cache for point in signature for value in point)
    assert target.is_valid
    duplicate=bpy.data.objects.new('New linked user',obj.data);bpy.context.collection.objects.link(duplicate)
    assert not target.is_valid, 'Changing the mesh-sharing rule must stop the current brush target'


results=[]
for test in (test_focus_clamps_stale_tile,test_focus_missing_region_preserves_view,
             test_brush_cache_and_geometry,test_shared_axis_once,test_ownership_checked_once,
             test_invalid_focus_does_not_open_preview,test_cache_bound_and_link_change):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'release_56_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
