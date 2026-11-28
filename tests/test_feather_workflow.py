"""Feather editing, preset costs, search work and stale-preview guards."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys,json,traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh

def setup(mode='SHARED'):
    obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
    scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_material_mode=mode
    scene.sprotile_rectangle_corner_mode='AUTO';scene.sprotile_blend_presets.clear()
    c=scene.sprotile_blend_defaults;c.edge_style='SNOW';c.edge_height=.18;c.edge_frequency=3
    assert addon.apply_texture_blend(bpy.context);scene.sprotile_blend_settings_source='ACTIVE'
    return obj,bm,atlas,mat

def test_feather_edits_only_transition():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas,mat=setup(mode);scene=bpy.context.scene
        controls=addon.active_blend_settings(bpy.context)
        original=t.mesh_state(obj);uv=[t.uv_values(bm,n) for n in t.BLEND_ROLES]
        counts=(len(bm.loops.layers.uv),len(obj.data.materials),len(bpy.data.images))
        assert bpy.ops.mesh.sprotile_feather(percent=2)=={'FINISHED'}
        assert abs(controls.width-.02)<1e-7 and abs(controls.feather_percent-2)<1e-5 and controls.smooth
        assert abs(controls.edge_height-.18)<1e-6 and controls.edge_style=='SNOW'
        assert t.mesh_state(obj)==original and [t.uv_values(bm,n) for n in t.BLEND_ROLES]==uv
        assert counts==(len(bm.loops.layers.uv),len(obj.data.materials),len(bpy.data.images))
        scene.sprotile_blend_settings_source='NEW';before=t.uv_values(bm,addon.SHARED_FACTOR_UV)
        assert bpy.ops.mesh.sprotile_feather(percent=5)=={'FINISHED'}
        assert abs(scene.sprotile_blend_defaults.width-.05)<1e-7 and abs(controls.width-.02)<1e-7
        assert t.uv_values(bm,addon.SHARED_FACTOR_UV)==before

def test_feather_undo_copy_save():
    obj,bm,atlas,mat=setup();name=obj.name
    assert bpy.ops.mesh.sprotile_feather(percent=2)=={'FINISHED'};bpy.ops.ed.undo_push(message='Two percent')
    assert bpy.ops.mesh.sprotile_feather(percent=5)=={'FINISHED'};bpy.ops.ed.undo_push(message='Five percent')
    assert bpy.ops.ed.undo()=={'FINISHED'};assert abs(addon.active_blend_settings(bpy.context).feather_percent-2)<1e-5
    assert bpy.ops.ed.redo()=={'FINISHED'};assert abs(addon.active_blend_settings(bpy.context).feather_percent-5)<1e-5
    assert bpy.ops.mesh.sprotile_pick_blend()=={'FINISHED'}
    assert abs(bpy.context.scene.sprotile_blend_defaults.feather_percent-5)<1e-5
    bpy.context.scene.sprotile_preset_name='Soft snow';assert bpy.ops.mesh.sprotile_save_preset(source='CURRENT')=={'FINISHED'}
    atlas=bpy.context.scene.sprotile_blend_a.image;atlas.pack();t.leave()
    path=t.HERE/'feather_saved.blend';bpy.ops.wm.save_as_mainfile(filepath=str(path));bpy.ops.wm.open_mainfile(filepath=str(path))
    assert abs(addon.selected_preset(bpy.context.scene).settings.feather_percent-5)<1e-5

def test_load_never_resamples_atlas_and_refresh_is_scoped():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_preset_name='One'
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    scene.sprotile_preset_name='Two';assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    with patch.object(addon,'refresh_preset_preview',side_effect=AssertionError('Load resampled the atlas')):
        assert bpy.ops.mesh.sprotile_load_preset()=={'FINISHED'}
    with patch.object(addon,'refresh_preset_preview') as refresh:
        assert bpy.ops.mesh.sprotile_refresh_presets()=={'FINISHED'};assert refresh.call_count==1
        assert refresh.call_args.args[1].name=='Two'
        refresh.reset_mock();assert bpy.ops.mesh.sprotile_refresh_presets(all_presets=True)=={'FINISHED'};assert refresh.call_count==2

def test_find_skips_plain_meshes_and_reuses_linked_scan():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_preset_name='Find me'
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'};t.leave()
    for i in range(20):t.object_mesh(t.material(atlas),'Plain '+str(i))
    for i in range(3):
        copy=bpy.data.objects.new('Linked '+str(i),obj.data);bpy.context.collection.objects.link(copy)
    with patch.object(addon,'matching_recipe_faces',wraps=addon.matching_recipe_faces) as scan,patch.object(bmesh,'new',wraps=bmesh.new) as allocate:
        assert bpy.ops.mesh.sprotile_find_preset()=={'FINISHED'}
        assert scan.call_count==1 and allocate.call_count==1,(scan.call_count,allocate.call_count)
    t.leave()
    override=bpy.data.objects.new('Different material binding',obj.data);bpy.context.collection.objects.link(override)
    override.material_slots[0].link='OBJECT';override.material_slots[0].material=mat.copy()
    with patch.object(addon,'matching_recipe_faces',wraps=addon.matching_recipe_faces) as scan:
        assert bpy.ops.mesh.sprotile_find_preset()=={'FINISHED'}
        assert scan.call_count==2,'Different resolved material bindings must not share a cached scan'

def test_seam_change_invalidates_preview():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_patch_fit='RECTANGLE';scene.sprotile_patch_projection='UNFOLD'
    signature=addon.rectangle_preview_signature(bpy.context);uv=t.uv_values(bm,'Original UVs')
    bm.edges.ensure_lookup_table();bm.edges[0].seam=not bm.edges[0].seam
    fake=SimpleNamespace(signature=signature,report=lambda *args:None)
    assert addon.MESH_OT_sprotile_preview_rectangle.execute(fake,bpy.context)=={'CANCELLED'}
    assert t.uv_values(bm,'Original UVs')==uv

results=[]
for test in (test_feather_edits_only_transition,test_feather_undo_copy_save,
             test_load_never_resamples_atlas_and_refresh_is_scoped,test_find_skips_plain_meshes_and_reuses_linked_scan,
             test_seam_change_invalidates_preview):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'feather_workflow_results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
