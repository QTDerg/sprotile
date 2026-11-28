"""Interaction regressions found during the post-5.6.1 audit."""
from pathlib import Path
import sys
import json
import traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh


def setup(mode='SHARED'):
    obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
    scene.sprotile_blend_material_mode=mode;scene.sprotile_blend_settings_source='NEW'
    scene.sprotile_blend_defaults.direction='LEFT_RIGHT';scene.sprotile_blend_defaults.position=.2
    assert addon.apply_texture_blend(bpy.context)
    return obj,bm,atlas,mat


def test_plain_mapping_replaces_shared_blend():
    for mode in ('PER_FACE','PATCH'):
        obj,bm,atlas,mat=setup();controls=addon.active_shared_patch(bpy.context)
        factor_before=t.uv_values(bm,addon.SHARED_FACTOR_UV)
        t.select_faces(obj,[0]);bpy.context.scene.sprotile_active_col=2
        assert addon.map_selected_faces_to_active(bpy.context,mode)
        membership=bm.faces.layers.int[addon.SHARED_PATCH_ID]
        assert bm.faces[0][membership]==0,'Ordinary mapping remains hidden behind the old blend'
        assert t.uv_values(bm,addon.SHARED_FACTOR_UV)[0]==[(0,0)]*3
        assert t.uv_values(bm,addon.SHARED_FACTOR_UV)[1:]==factor_before[1:]
        controls.position=.8
        assert t.uv_values(bm,addon.SHARED_FACTOR_UV)[0]==[(0,0)]*3


def test_brush_cancel_restores_blend():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas,mat=setup(mode)
        before=t.mesh_state(obj);factor=t.uv_values(bm,addon.SHARED_FACTOR_UV)
        slots=[f.material_index for f in bm.faces]
        target=addon.PaintTarget(obj)
        assert target.map_face(bm.faces[0],2,0,64,64,256,64,0,False,False,0)
        if mode=='SHARED':assert bm.faces[0][bm.faces.layers.int[addon.SHARED_PATCH_ID]]==0
        else:assert bm.faces[0].material_index==0
        assert target.restore()
        assert t.mesh_state(obj)==before and [f.material_index for f in bm.faces]==slots
        assert t.uv_values(bm,addon.SHARED_FACTOR_UV)==factor


def test_plain_mapping_replaces_separate_blend():
    obj,bm,atlas,mat=setup('SEPARATE');old=bm.faces[1].material_index
    t.select_faces(obj,[0]);bpy.context.scene.sprotile_active_col=2
    assert addon.map_selected_faces_to_active(bpy.context,'PER_FACE')
    assert bm.faces[0].material_index==0 and bm.faces[1].material_index==old


def test_internal_uv_maps_protected():
    obj,bm,atlas,mat=setup()
    obj.data.uv_layers.active_index=obj.data.uv_layers.find(addon.BLEND_B_UV)
    before=[t.uv_values(bm,name) for name in t.BLEND_ROLES]
    try:addon.map_selected_faces_to_active(bpy.context,'PER_FACE')
    except ValueError as error:assert 'UV' in str(error)
    else:raise AssertionError('Ordinary painting must not overwrite internal blend UV maps')
    assert [t.uv_values(bm,name) for name in t.BLEND_ROLES]==before


def test_rotate_copy_ignores_unrelated_live_settings():
    obj,bm,atlas,mat=setup();addon.copy_blend_to_scene(bpy.context)
    t.select_faces(obj,[2,3]);assert addon.apply_texture_blend(bpy.context)
    addon.active_shared_patch(bpy.context).position=.8
    assert bpy.context.scene.sprotile_blend_settings_source=='ACTIVE'
    assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=1)=={'FINISHED'}
    assert abs(bpy.context.scene.sprotile_blend_defaults.position-.2)<1e-6,'Rotate Copy borrowed the target patch settings'
    assert abs(addon.active_shared_patch(bpy.context).position-.8)<1e-6


def test_nan_factor_rejected_before_copy():
    obj,bm,atlas,mat=setup();factor=bm.loops.layers.uv[addon.SHARED_FACTOR_UV]
    bm.faces[0].loops[0][factor].uv.x=float('nan')
    assert not bpy.context.scene.sprotile_blend_a.is_sampled
    assert bpy.ops.mesh.sprotile_pick_blend()=={'CANCELLED'}
    assert not bpy.context.scene.sprotile_blend_a.is_sampled


def test_negative_material_history_is_safe():
    obj,bm,atlas,mat=setup('SEPARATE');t.select_faces(obj,[0])
    bm.faces[0][bm.faces.layers.int[addon.BLEND_ORIGINAL_MATERIAL]]=-3
    slot=bm.faces[0].material_index
    assert bpy.ops.mesh.sprotile_remove_blend()=={'CANCELLED'}
    assert bm.faces[0].material_index==slot


def test_shader_edits_rejected_before_copy():
    for kind in ('position','connection','angle','linked_width','muted','clamped_angle'):
        obj,bm,atlas,mat=setup('SEPARATE')
        material=addon.active_blend_material(bpy.context)
        if kind=='angle':
            material.sprotile_blend_controls.direction='ANGLE'
            addon.blend_nodes(material)['angle_dot'].inputs[1].default_value=(.5,.5,0)
        elif kind=='clamped_angle':
            material.sprotile_blend_controls.direction='ANGLE'
            addon.blend_nodes(material)['angle_offset'].use_clamp=True
        elif kind=='linked_width':
            value=material.node_tree.nodes.new('ShaderNodeValue');value.outputs[0].default_value=.9
            material.node_tree.links.new(value.outputs[0],addon.blend_nodes(material)['gradient'].inputs[1])
        elif kind=='muted':addon.blend_nodes(material)['gradient'].mute=True
        elif kind=='position':addon.blend_nodes(material)['gradient'].inputs[1].default_value=.9
        else:
            gradient=addon.blend_nodes(material)['gradient']
            for link in list(gradient.inputs[0].links):material.node_tree.links.remove(link)
        assert bpy.ops.mesh.sprotile_pick_blend()=={'CANCELLED'},kind
        assert not bpy.context.scene.sprotile_blend_a.is_sampled


def test_paint_over_blend_undo():
    obj,bm,atlas,mat=setup();name=obj.name;t.select_faces(obj,[0]);bpy.context.scene.sprotile_active_col=2
    def state(obj):
        # Undo reloads Blender's data, so materials are compared by name, not as the Python objects of before.
        found=t.mesh_state(obj);found['slots']=tuple(m.name for m in found['slots']);return found
    before=state(obj);factor=t.uv_values(bm,addon.SHARED_FACTOR_UV)
    # As in the interface: the blend's own Undo step holds its material and record, and the paint leaves a step.
    addon.keep_undo_in_step();bpy.ops.ed.undo_push(message='Before plain paint')
    assert bpy.ops.mesh.sprotile_map_selected('EXEC_DEFAULT',True,mapping_mode='PER_FACE')=={'FINISHED'}
    assert bm.faces[0][bm.faces.layers.int[addon.SHARED_PATCH_ID]]==0
    assert bpy.ops.ed.undo()=={'FINISHED'}
    obj=bpy.data.objects[name];bm=bmesh.from_edit_mesh(obj.data)
    assert state(obj)==before and t.uv_values(bm,addon.SHARED_FACTOR_UV)==factor
    assert bpy.ops.ed.redo()=={'FINISHED'}
    obj=bpy.data.objects[name];bm=bmesh.from_edit_mesh(obj.data);bm.faces.ensure_lookup_table()
    assert bm.faces[0][bm.faces.layers.int[addon.SHARED_PATCH_ID]]==0
    assert t.uv_values(bm,addon.SHARED_FACTOR_UV)[0]==[(0,0)]*3


def test_unsafe_second_mesh_is_atomic():
    first,bm,atlas,mat=setup();t.leave()
    second=t.object_mesh(mat,'Different source atlas')
    t.select_faces(second,[0,1]);scene=bpy.context.scene;scene.sprotile_blend_material_mode='SEPARATE'
    addon.capture_blend_tile(scene,'A',t.image())
    assert addon.apply_texture_blend(bpy.context)
    t.leave();first.select_set(True);second.select_set(True);bpy.context.view_layer.objects.active=first
    bpy.ops.object.mode_set(mode='EDIT');bpy.ops.mesh.select_all(action='SELECT')
    before=[t.mesh_state(obj) for obj in (first,second)]
    try:addon.map_selected_faces_to_active(bpy.context,'PER_FACE')
    except ValueError as error:assert 'source atlas material' in str(error)
    else:raise AssertionError('Different source atlas must not silently replace the separate blend')
    assert [t.mesh_state(obj) for obj in (first,second)]==before


def test_corrupt_settings_and_missing_shader():
    obj,bm,atlas,mat=setup()
    position=bm.faces.layers.float[addon.SHARED_PATCH_FLOATS['position']]
    membership=bm.faces.layers.int[addon.SHARED_PATCH_ID]
    mask=t.blend_layer(bm,'MASK');factor=bm.loops.layers.uv[addon.SHARED_FACTOR_UV]
    controls=addon.active_shared_patch(bpy.context)
    settings=addon.BlendSettings(controls.direction,2.0,controls.width,controls.smooth,controls.angle)
    for face in bm.faces:
        if face[membership]:
            face[position]=2.0
            for loop in face.loops:loop[factor].uv=addon.shared_factor_coordinate(loop[mask].xy,settings)
    assert bpy.ops.mesh.sprotile_pick_blend()=={'CANCELLED'}
    assert not bpy.context.scene.sprotile_blend_a.is_sampled
    obj,bm,atlas,mat=setup();mat.node_tree.nodes.clear()
    assert bpy.ops.mesh.sprotile_pick_blend()=={'CANCELLED'}
    assert not bpy.context.scene.sprotile_blend_a.is_sampled


def test_wrong_original_uv_is_protected():
    for explicit in (False,True):
        obj,bm,atlas,mat=setup()
        bm.loops.layers.uv.new('Other authored UVs')
        obj.data.uv_layers.active_index=obj.data.uv_layers.find('Other authored UVs')
        if explicit:
            node=mat.node_tree.nodes.new('ShaderNodeUVMap');node.uv_map='Original UVs'
            mat.node_tree.links.new(node.outputs[0],addon.shared_nodes(mat)['original'].inputs['Vector'])
        factors=t.uv_values(bm,addon.SHARED_FACTOR_UV)
        try:addon.map_selected_faces_to_active(bpy.context,'PER_FACE')
        except ValueError as error:assert 'Material reads UV map' in str(error)
        else:raise AssertionError('Wrong active UV map must not silently remove the visible blend')
        assert t.uv_values(bm,addon.SHARED_FACTOR_UV)==factors


results=[]
for test in (test_plain_mapping_replaces_shared_blend,test_brush_cancel_restores_blend,
             test_plain_mapping_replaces_separate_blend,test_internal_uv_maps_protected,
             test_rotate_copy_ignores_unrelated_live_settings,test_nan_factor_rejected_before_copy,
             test_negative_material_history_is_safe,test_shader_edits_rejected_before_copy,
             test_paint_over_blend_undo,test_unsafe_second_mesh_is_atomic,
             test_corrupt_settings_and_missing_shader,test_wrong_original_uv_is_protected):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'iteration_562_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
