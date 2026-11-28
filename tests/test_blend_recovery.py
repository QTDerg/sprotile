"""Lost mesh ownership after Join: recognise generated data without trusting names."""
from pathlib import Path
import sys
import json
import traceback
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh


def joined(mode):
    obj,bm,atlas,mat=t.setup();bpy.context.scene.sprotile_blend_material_mode=mode
    assert addon.apply_texture_blend(bpy.context)
    t.leave()
    receiver=t.object_mesh(mat,'Unblended receiver')
    receiver.select_set(True);obj.select_set(True);bpy.context.view_layer.objects.active=receiver
    assert bpy.ops.object.join()=={'FINISHED'}
    assert receiver.data.get(addon.BLEND_MESH_TAG) is None
    # Original receiver has four faces; just reapply the two incoming blended faces.
    bm=t.select_faces(receiver,[4,5])
    return receiver,bm,atlas,mat


def test_shared_join_reapply():
    obj,bm,atlas,mat=joined('SHARED')
    original=t.mesh_state(obj);factor=t.uv_values(bm,addon.SHARED_FACTOR_UV)
    slots=len(obj.data.materials);maps=len(bm.loops.layers.uv);nodes=t.graph_state(mat)
    assert addon.apply_texture_blend(bpy.context)
    assert obj.data[addon.BLEND_MESH_TAG]==2
    assert addon.active_shared_patch(bpy.context) is not None
    assert len(obj.data.materials)==slots and len(bm.loops.layers.uv)==maps and t.graph_state(mat)==nodes
    assert t.mesh_state(obj)==original
    assert t.uv_values(bm,addon.SHARED_FACTOR_UV)[:4]==factor[:4]


def test_separate_recovery_preserves_previous_slot():
    obj,bm,atlas,mat=joined('SEPARATE');old=bm.faces[4].material_index
    assert addon.apply_texture_blend(bpy.context)
    assert obj.data[addon.BLEND_MESH_TAG]==1
    history=bm.faces.layers.int[addon.BLEND_ORIGINAL_MATERIAL]
    assert addon.history_slot(obj,bm.faces[4][history])==old
    assert bpy.ops.mesh.sprotile_remove_blend()=={'FINISHED'}
    assert bm.faces[4].material_index==old


def test_untrusted_history_does_not_migrate():
    # A bare slot number (Sprotile 5.15.0 and earlier) can't be trusted after a Join.
    obj,bm,atlas,mat=joined('SEPARATE')
    history=bm.faces.layers.int[addon.BLEND_ORIGINAL_MATERIAL]
    for index in (4,5):
        bm.faces[index][history]=addon.history_slot(obj,bm.faces[index][history])+1
    before=t.mesh_state(obj)
    bpy.context.scene.sprotile_blend_material_mode='SHARED'
    try:addon.apply_texture_blend(bpy.context)
    except ValueError as error:assert 'original material binding was lost' in str(error)
    else:raise AssertionError('Joined numeric source-slot history must not be trusted')
    assert t.mesh_state(obj)==before and obj.data.get(addon.BLEND_MESH_TAG) is None


def test_keyed_history_survives_join():
    # Since 5.15.1 the history names the material itself, so it is still right after a Join.
    obj,bm,atlas,mat=joined('SEPARATE')
    bpy.context.scene.sprotile_blend_material_mode='SHARED'
    assert addon.apply_texture_blend(bpy.context)
    bm=bmesh.from_edit_mesh(obj.data);bm.faces.ensure_lookup_table()
    for index in (4,5):
        material=obj.material_slots[bm.faces[index].material_index].material
        assert material.get(addon.SHARED_MATERIAL_TAG), material.name


def test_failure_keeps_missing_marker():
    obj,bm,atlas,mat=joined('SHARED');before=t.mesh_state(obj)
    real=bmesh.update_edit_mesh;calls=[0]
    def fail_once(*args,**kwargs):
        calls[0]+=1
        if calls[0]==1:raise RuntimeError('Injected recovered-mesh write failure')
        return real(*args,**kwargs)
    with patch.object(bmesh,'update_edit_mesh',side_effect=fail_once):
        try:addon.apply_texture_blend(bpy.context)
        except RuntimeError:pass
        else:raise AssertionError('Expected injected failure')
    assert t.mesh_state(obj)==before and obj.data.get(addon.BLEND_MESH_TAG) is None
    assert not obj.data.sprotile_blend_patches


def test_names_and_incomplete_signatures_rejected():
    obj,bm,atlas,mat=t.setup()
    bm.loops.layers.uv.new(addon.BLEND_B_UV)
    for name in (addon.BLEND_MASK_ATTRIBUTE,addon.BLEND_BASE_ATTRIBUTE):bm.loops.layers.float_vector.new(name)
    assert addon.blend_mesh_version(obj.data,bm)==0
    try:addon.apply_texture_blend(bpy.context)
    except ValueError as error:assert 'Reserved' in str(error)
    else:raise AssertionError('User maps must not be adopted by name')
    obj,bm,atlas,mat=joined('SHARED')
    mat.node_tree.nodes.remove(addon.shared_nodes(mat)['factor'])
    assert addon.blend_mesh_version(obj.data,bm)==0
    try:addon.apply_texture_blend(bpy.context)
    except ValueError as error:assert 'Reserved' in str(error)
    else:raise AssertionError('Incomplete generated graph must not establish ownership')


def test_capture_gesture_reset_keeps_view():
    obj,bm,atlas,mat=t.setup()
    assert 'REGISTER' not in addon.MESH_OT_sprotile_capture_blend_tile.bl_options
    assert 'UNDO' in addon.MESH_OT_sprotile_capture_blend_tile.bl_options
    assert 'REGISTER' not in addon.MESH_OT_sprotile_swap_blend_tiles.bl_options
    preview=SimpleNamespace(is_panning=True,panel_drag=object(),last_click_time=12.5,last_click_tile=(1,2),
                            hover_col=1,hover_row=2,zoom=7.25,offset_x=110,offset_y=-215)
    addon._preview_operator=preview
    try:
        for slot in ('A','B'):
            preview.is_panning=True;preview.panel_drag=object()
            assert bpy.ops.mesh.sprotile_capture_blend_tile(slot=slot)=={'FINISHED'}
            assert not preview.is_panning and preview.panel_drag is None
            assert preview.last_click_time==0 and preview.last_click_tile==(-1,-1)
            assert (preview.zoom,preview.offset_x,preview.offset_y)==(7.25,110,-215)
    finally:addon._preview_operator=None


results=[]
for test in (test_shared_join_reapply,test_separate_recovery_preserves_previous_slot,
             test_untrusted_history_does_not_migrate,test_keyed_history_survives_join,test_failure_keeps_missing_marker,
             test_names_and_incomplete_signatures_rejected,test_capture_gesture_reset_keeps_view):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'blend_recovery_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
