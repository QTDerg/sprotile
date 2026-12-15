"""Corrupt preset rejection, early apply preflight and repeated registration cleanup."""
from pathlib import Path
from unittest.mock import patch
import sys,json,traceback,math
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh

def setup():
    obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
    scene.sprotile_blend_settings_source='NEW';scene.sprotile_rectangle_corner_mode='AUTO'
    scene.sprotile_blend_presets.clear();scene.sprotile_blend_defaults.edge_style='SNOW'
    scene.sprotile_blend_defaults.edge_height=.12;scene.sprotile_blend_defaults.edge_frequency=3
    return obj,bm,atlas,mat

def test_invalid_preset_is_atomic():
    for field,value in (('edge_height',float('nan')),('edge_frequency',float('nan')),('edge_frequency',float('inf'))):
        obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_preset_name='Damaged recipe'
        assert bpy.ops.mesh.sprotile_save_preset(source='CURRENT')=={'FINISHED'}
        preset=addon.selected_preset(scene);preset.settings[field]=value
        assert not math.isfinite(getattr(preset.settings,field))
        scene.sprotile_blend_defaults.position=.27
        before={k:getattr(scene.sprotile_blend_defaults,k) for k in addon.BLEND_CONTROL_FIELDS}
        assert bpy.ops.mesh.sprotile_load_preset()=={'CANCELLED'}
        assert {k:getattr(scene.sprotile_blend_defaults,k) for k in addon.BLEND_CONTROL_FIELDS}==before
        assert bpy.ops.mesh.sprotile_find_preset()=={'CANCELLED'}

def test_invalid_apply_stops_before_chart_work():
    for mode in ('SHARED','SEPARATE'):
        for field in ('width','edge_height','edge_frequency'):
            obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_blend_material_mode=mode
            scene.sprotile_blend_defaults[field]=float('nan')
            graph=t.graph_state(mat);before=t.mesh_state(obj)
            with patch.object(addon,'prepare_blend_plans',side_effect=AssertionError('Invalid settings reached expensive chart work')):
                try:addon.apply_texture_blend(bpy.context)
                except ValueError:pass
                else:raise AssertionError('Invalid settings accepted')
            assert graph==t.graph_state(mat) and before==t.mesh_state(obj)

def test_save_current_rejects_bad_settings():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    scene.sprotile_blend_defaults['edge_height']=float('nan')
    assert bpy.ops.mesh.sprotile_save_preset(source='CURRENT')=={'CANCELLED'}
    assert not scene.sprotile_blend_presets

def test_register_cycles_preserve_recipes_and_clean_handlers():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene;scene.sprotile_preset_name='Survives re-enable'
    assert addon.apply_texture_blend(bpy.context)
    assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    uid=addon.selected_preset(scene).uid
    shortcut_count=len(addon.addon_keymaps)
    for _ in range(4):
        addon.unregister()
        assert addon._sprotile_load_pre not in bpy.app.handlers.load_pre
        assert addon._sprotile_load_post not in bpy.app.handlers.load_post
        assert not bpy.app.timers.is_registered(addon.check_open_paths)
        assert not addon.addon_keymaps and addon._preset_previews is None and addon._corner_draw_handle is None
        addon.register()
        assert list(bpy.app.handlers.load_pre).count(addon._sprotile_load_pre)==1
        assert list(bpy.app.handlers.load_post).count(addon._sprotile_load_post)==1
        assert len(addon.addon_keymaps)==shortcut_count
        assert addon.selected_preset(bpy.context.scene).uid==uid
        assert addon.read_blend_recipe(bpy.context)['settings']['edge_style']=='SNOW'


def test_bad_clipboard_rotation_is_atomic():
    obj,bm,atlas,mat=setup();scene=bpy.context.scene
    assert addon.apply_texture_blend(bpy.context)
    assert bpy.ops.mesh.sprotile_pick_blend()=={'FINISHED'}
    scene.sprotile_blend_defaults['edge_frequency']=float('nan')
    before=[tuple(tile.sample_uv) for tile in (scene.sprotile_blend_a,scene.sprotile_blend_b)]
    assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=1)=={'CANCELLED'}
    assert [tuple(tile.sample_uv) for tile in (scene.sprotile_blend_a,scene.sprotile_blend_b)]==before

results=[]
for test in (test_invalid_preset_is_atomic,test_invalid_apply_stops_before_chart_work,test_save_current_rejects_bad_settings,
             test_register_cycles_preserve_recipes_and_clean_handlers,test_bad_clipboard_rotation_is_atomic):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'cleanup_573_results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
