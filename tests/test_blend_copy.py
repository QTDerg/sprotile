"""Copy and rotate completed blends without touching their source geometry."""
from pathlib import Path
import sys
import json
import math
import traceback
import importlib.util
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh


def setup(mode='SHARED',direction='ANGLE'):
    obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
    scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_material_mode=mode
    c=scene.sprotile_blend_defaults;c.direction=direction;c.angle=.37;c.position=.2;c.width=.3;c.smooth=False
    scene.sprotile_rotation='90';scene.sprotile_flip_u=True
    addon.capture_blend_tile(scene,'A',atlas)
    scene.sprotile_rotation='270';scene.sprotile_flip_u=False;scene.sprotile_flip_v=True;scene.sprotile_active_col=2
    addon.capture_blend_tile(scene,'B',atlas)
    assert addon.apply_texture_blend(bpy.context)
    return obj,bm,atlas,mat


def records():
    scene=bpy.context.scene
    return [tuple(tuple(getattr(record,key)) if key=='sample_uv' else getattr(record,key)
                  for key in addon.BLEND_TILE_FIELDS) for record in (scene.sprotile_blend_a,scene.sprotile_blend_b)]


def test_copy_modes_and_source_preservation():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas,mat=setup(mode)
        before=t.mesh_state(obj);uvs=[t.uv_values(bm,name) for name in t.BLEND_ROLES]
        # Current picker grid/rotation must not affect sampling an older blend.
        bpy.context.scene.sprotile_tile_size=16
        t.select_faces(obj,[0])
        assert bpy.ops.mesh.sprotile_pipette()=={'FINISHED'}
        assert all(getattr(bpy.context.scene,'sprotile_blend_'+slot).is_sampled for slot in ('a','b'))
        assert bpy.context.scene.sprotile_blend_settings_source=='NEW'
        assert [t.uv_values(bm,name) for name in t.BLEND_ROLES]==uvs
        after=t.mesh_state(obj)
        for key in ('uv','tint','geometry','slots'):assert after[key]==before[key]
        t.select_faces(obj,[2,3]);assert addon.apply_texture_blend(bpy.context)
        for name,values in zip(t.BLEND_ROLES,uvs):
            actual=t.uv_values(bm,name)
            assert all(max(abs(a-b) for a,b in zip(p,q))<2e-6
                       for face1,face2 in zip(actual[2:],values[:2]) for p,q in zip(face1,face2)),name
        assert abs(addon.active_blend_settings(bpy.context).position-.2)<1e-6


def test_rotation_moves_both_tiles_and_transition():
    for direction in ('LEFT_RIGHT','RIGHT_LEFT','BOTTOM_TOP','TOP_BOTTOM','ANGLE'):
        obj,bm,atlas,mat=setup(direction=direction)
        source=[t.uv_values(bm,name) for name in t.BLEND_ROLES]
        old_settings=addon.BlendSettings(**{key:getattr(addon.active_blend_settings(bpy.context),key) for key in addon.BLEND_CONTROL_FIELDS})
        addon.copy_blend_to_scene(bpy.context)
        original=[tuple(getattr(bpy.context.scene,'sprotile_blend_'+slot).sample_uv) for slot in ('a','b')]
        assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=1)=={'FINISHED'}
        assert [t.uv_values(bm,name) for name in t.BLEND_ROLES]==source
        new=addon.active_blend_settings(bpy.context)
        for uv in ((.1,.2),(.7,.8),(.5,.5)):
            rotated=addon.apply_tile_transform(*uv,90,False,False)
            assert abs(addon.shared_factor_coordinate(uv,new)[0]-addon.shared_factor_coordinate(rotated,old_settings)[0])<2e-6
            for slot,coeff in zip(('a','b'),original):
                actual=addon.affine_uv(getattr(bpy.context.scene,'sprotile_blend_'+slot).sample_uv,uv)
                expected=addon.affine_uv(coeff,rotated)
                assert max(abs(a-b) for a,b in zip(actual,expected))<2e-6
        t.select_faces(obj,[2,3]);assert addon.apply_texture_blend(bpy.context)
        assert [t.uv_values(bm,name)[:2] for name in t.BLEND_ROLES]==[v[:2] for v in source]


def test_four_turns_and_swap():
    setup();addon.copy_blend_to_scene(bpy.context);before=records()
    for _ in range(4):assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=1)=={'FINISHED'}
    after=records()
    for first,second in zip(before,after):
        assert first[:-1]==second[:-1]
        assert max(abs(a-b) for a,b in zip(first[-1],second[-1]))<1e-6
    assert bpy.ops.mesh.sprotile_swap_blend_tiles()=={'FINISHED'}
    assert records()==list(reversed(after))
    assert bpy.ops.mesh.sprotile_swap_blend_tiles()=={'FINISHED'}
    assert records()==after


def test_bad_source_is_atomic():
    obj,bm,atlas,mat=setup();before=records()
    layer=t.blend_layer(bm,'A')
    bm.faces[0].loops[0][layer].uv.x += .02
    assert bpy.ops.mesh.sprotile_pick_blend()=={'CANCELLED'}
    assert records()==before
    obj,bm,atlas,mat=setup();before=records()
    addon.shared_nodes(mat)['uv_0'].uv_map='Original UVs'
    assert bpy.ops.mesh.sprotile_pick_blend()=={'CANCELLED'}
    assert records()==before
    obj,bm,atlas,mat=setup();before=records()
    factor=bm.loops.layers.uv[addon.SHARED_FACTOR_UV];bm.faces[0].loops[0][factor].uv.x += .1
    assert bpy.ops.mesh.sprotile_pick_blend()=={'CANCELLED'}
    assert records()==before


def test_save_reload_and_recapture():
    obj,bm,atlas,mat=setup();addon.copy_blend_to_scene(bpy.context)
    expected=[tuple(getattr(bpy.context.scene,'sprotile_blend_'+slot).sample_uv) for slot in ('a','b')]
    atlas.pack();t.leave();path=t.HERE/'copied_blend_saved_state.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(path));bpy.ops.wm.open_mainfile(filepath=str(path))
    assert [tuple(getattr(bpy.context.scene,'sprotile_blend_'+slot).sample_uv) for slot in ('a','b')]==expected
    assert bpy.context.scene.sprotile_blend_settings_source=='NEW'
    scene=bpy.context.scene;atlas=scene.sprotile_blend_a.image
    addon.capture_blend_tile(scene,'A',atlas)
    assert not scene.sprotile_blend_a.is_sampled and scene.sprotile_blend_b.is_sampled
    atlas.scale(512,64)
    try:addon.validated_blend_tile(scene.sprotile_blend_b)
    except ValueError:pass
    else:raise AssertionError('Resized sampled atlas must be rejected')


def test_older_addon_rejects_new_clipboard():
    setup();addon.copy_blend_to_scene(bpy.context)
    spec=importlib.util.spec_from_file_location('sprotile_before_copy',t.HERE/'fixtures/5.6.0/sprotile.py')
    older=importlib.util.module_from_spec(spec);sys.modules[spec.name]=older;spec.loader.exec_module(older)
    for record in (bpy.context.scene.sprotile_blend_a,bpy.context.scene.sprotile_blend_b):
        assert addon.validated_blend_tile(record)['is_sampled']
        try:older.validated_blend_tile(record)
        except ValueError:pass
        else:raise AssertionError('A pre-copy release must not reinterpret the sample as a whole-atlas tile')


def test_copied_application_undo():
    obj,bm,atlas,mat=setup();name=obj.name
    addon.copy_blend_to_scene(bpy.context);bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=-1)
    t.select_faces(obj,[2,3]);before=[t.uv_values(bm,name) for name in t.BLEND_ROLES+(addon.SHARED_FACTOR_UV,)]
    bpy.ops.ed.undo_push(message='Before copied blend')
    assert bpy.ops.mesh.sprotile_apply_blend()=={'FINISHED'}
    after=[t.uv_values(bm,name) for name in t.BLEND_ROLES+(addon.SHARED_FACTOR_UV,)]
    bpy.ops.ed.undo_push(message='After copied blend')
    assert bpy.ops.ed.undo()=={'FINISHED'}
    obj=bpy.data.objects[name];bm=bmesh.from_edit_mesh(obj.data)
    assert [t.uv_values(bm,name) for name in t.BLEND_ROLES+(addon.SHARED_FACTOR_UV,)]==before
    assert bpy.ops.ed.redo()=={'FINISHED'}
    obj=bpy.data.objects[name];bm=bmesh.from_edit_mesh(obj.data)
    assert [t.uv_values(bm,name) for name in t.BLEND_ROLES+(addon.SHARED_FACTOR_UV,)]==after


results=[]
for test in (test_copy_modes_and_source_preservation,test_rotation_moves_both_tiles_and_transition,
             test_four_turns_and_swap,test_bad_source_is_atomic,test_save_reload_and_recapture,
             test_older_addon_rejects_new_clipboard,test_copied_application_undo):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'blend_copy_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
