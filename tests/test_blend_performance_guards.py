"""Resource regressions: no-op writes, safe bounded hints and repeated application."""
from pathlib import Path
import sys
import json
import traceback
from unittest.mock import patch
import bpy
import bmesh
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon=t.addon
RESULTS=[]


def test_noop_and_single_update():
    obj,bm,atlas,mat,first,second=t.two_patches()
    before=t.uv_values(bm,addon.SHARED_FACTOR_UV)
    with patch.object(bmesh,'update_edit_mesh',wraps=bmesh.update_edit_mesh) as update, \
         patch.object(addon,'tag_redraw_view3d') as redraw:
        for name in addon.BLEND_CONTROL_FIELDS:setattr(second,name,getattr(second,name))
        assert update.call_count==redraw.call_count==0
        assert t.uv_values(bm,addon.SHARED_FACTOR_UV)==before
        second.position=.4
        assert update.call_count==redraw.call_count==1
    assert t.uv_values(bm,addon.SHARED_FACTOR_UV)[:2]==before[:2]
    return 'Unchanged values trigger no mesh update/redraw; one real slider change triggers one update and leaves the other patch intact.'


def test_hints_after_topology():
    obj,bm,atlas,mat,first,second=t.two_patches()
    first.width=.2;second.width=.8
    assert abs(first.width-.2)<1e-6 and abs(second.width-.8)<1e-6
    bm.faces.index_update();bm.faces.sort(key=lambda face:-face.index)
    bm.faces.index_update();bm.faces.ensure_lookup_table()
    assert abs(first.width-.2)<1e-6 and abs(second.width-.8)<1e-6
    first.position=.1
    membership=bm.faces.layers.int[addon.SHARED_PATCH_ID]
    data=bm.faces.layers.float[addon.SHARED_PATCH_FLOATS['position']]
    assert all(abs(face[data]-(.1 if face[membership]==first.patch_id else .75))<1e-6 for face in bm.faces)
    return 'Face reordering invalidates the old index hint safely; getters and writes still address the correct patch.'


def test_full_patch_reapply():
    obj,bm,atlas,mat=t.setup();assert addon.apply_texture_blend(bpy.context)
    controls=addon.active_shared_patch(bpy.context);identity=controls.patch_id
    nodes=len(mat.node_tree.nodes);images=len(bpy.data.images)
    for index in range(12):
        t.capture(atlas,index%3,(index+1)%4)
        assert addon.apply_texture_blend(bpy.context)
    assert len(obj.data.sprotile_blend_patches)==1
    assert addon.active_shared_patch(bpy.context).patch_id==identity
    assert len(mat.node_tree.nodes)==nodes and len(bpy.data.images)==images and len(obj.data.materials)==1
    return 'Twelve full-patch tile changes keep one patch record, one material/slot, the same node count and no duplicated atlas.'


def test_preflight_once():
    obj,bm,atlas,mat=t.setup();t.select_faces(obj,[0,1,2,3])
    with patch.object(addon,'shared_atlas_node',wraps=addon.shared_atlas_node) as check:
        assert addon.apply_texture_blend(bpy.context)
    assert check.call_count==1
    return 'A material is validated once per application, regardless of its selected-face count.'


def test_reused_record_undo():
    obj,bm,atlas,mat=t.setup();assert addon.apply_texture_blend(bpy.context)
    first=addon.active_shared_patch(bpy.context);first.width=.2
    original=t.uv_values(bm,t.BLEND_ROLES[0]);identity=first.patch_id
    bpy.ops.ed.undo_push(message='Before optimized reapply')
    t.capture(atlas,2,3);assert bpy.ops.mesh.sprotile_apply_blend()=={'FINISHED'}
    bpy.ops.ed.undo_push(message='After optimized reapply')
    assert bpy.ops.ed.undo()=={'FINISHED'}
    obj=bpy.context.active_object;bm=bmesh.from_edit_mesh(obj.data)
    restored=addon.active_shared_patch(bpy.context)
    assert restored.patch_id==identity and abs(restored.width-.2)<1e-6
    assert t.uv_values(bm,t.BLEND_ROLES[0])==original
    assert bpy.ops.ed.redo()=={'FINISHED'}
    restored=addon.active_shared_patch(bpy.context)
    assert restored.patch_id==identity and len(bpy.context.active_object.data.sprotile_blend_patches)==1
    return 'Reusing a complete patch record retains native mesh Undo/Redo and its displayed values.'


def test_cache_bound_and_cleanup():
    obj,bm,atlas,mat=t.setup()
    # More individually controlled regions than the hint budget. The bounds
    # protect repeated file/mesh use from accumulating retained Python state.
    for index in range(addon.SHARED_HINT_LIMIT+20):
        obj.data.sprotile_blend_patches.add().patch_id=index+1
    membership=bm.faces.layers.int.new(addon.SHARED_PATCH_ID)
    width=bm.faces.layers.float.new(addon.SHARED_PATCH_FLOATS['width'])
    bm.faces.ensure_lookup_table()
    for item in obj.data.sprotile_blend_patches:
        bm.faces[0][membership]=item.patch_id;bm.faces[0][width]=.3
        assert abs(item.width-.3)<1e-6
    assert len(addon._shared_patch_hints)<=addon.SHARED_HINT_LIMIT
    assert all(isinstance(index,int) for index in addon._shared_patch_hints.values())
    addon.force_cleanup();assert not addon._shared_patch_hints
    return 'The lookup cache remains bounded and holds only integer indices; normal cleanup empties it.'


for fn in (test_noop_and_single_update,test_hints_after_topology,test_full_patch_reapply,
           test_preflight_once,test_reused_record_undo,test_cache_bound_and_cleanup):
    try:detail=fn()
    except Exception:
        traceback.print_exc();RESULTS.append(dict(name=fn.__name__,passed=False,traceback=traceback.format_exc()))
    else:RESULTS.append(dict(name=fn.__name__,passed=True,detail=detail));print('PASS',fn.__name__)
report=dict(results=RESULTS,passed=sum(row['passed'] for row in RESULTS),total=len(RESULTS))
(t.HERE/'blend_performance_guards_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
