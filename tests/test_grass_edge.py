"""Per-pixel grass silhouettes, per-patch independence and persistence."""
from pathlib import Path
import sys,json,traceback
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh


def setup(mode='SHARED'):
    obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
    scene.sprotile_rectangle_corner_mode='AUTO';scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_material_mode=mode
    c=scene.sprotile_blend_defaults;c.direction='BOTTOM_TOP';c.position=.5;c.width=.025;c.smooth=False
    c.edge_style='GRASS';c.edge_height=.18;c.edge_frequency=7
    return obj,bm,atlas,mat


def test_shared_grass_and_independence():
    obj,bm,atlas,mat=setup();before=t.mesh_state(obj)
    assert addon.apply_texture_blend(bpy.context)
    assert t.mesh_state(obj)==before and len(obj.data.materials)==1 and len(bm.loops.layers.uv)==4
    first=addon.active_shared_patch(bpy.context);assert first.edge_style=='GRASS'
    for value in (.13,.5,3.5,4.25,7.1):assert abs(addon.grass_profile(value)-addon.grass_profile(-value))<1e-12
    old=t.uv_values(bm,addon.SHARED_EDGE_UV)[:2]
    t.select_faces(obj,[2,3]);scene=bpy.context.scene;scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_defaults.edge_height=.08
    assert addon.apply_texture_blend(bpy.context)
    second=addon.active_shared_patch(bpy.context);second.edge_frequency=11
    assert t.uv_values(bm,addon.SHARED_EDGE_UV)[:2]==old
    nodes=len(mat.node_tree.nodes)
    for _ in range(3):assert addon.apply_texture_blend(bpy.context)
    assert len(mat.node_tree.nodes)==nodes and len(obj.data.materials)==1
    t.select_faces(obj,[0,1]);assert bpy.ops.mesh.sprotile_pick_blend()=={'FINISHED'}
    assert scene.sprotile_blend_defaults.edge_style=='GRASS' and abs(scene.sprotile_blend_defaults.edge_height-.18)<1e-6
    prior=addon.BlendSettings(**{key:getattr(scene.sprotile_blend_defaults,key) for key in addon.BLEND_CONTROL_FIELDS})
    assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=1)=={'FINISHED'}
    after=addon.BlendSettings(**{key:getattr(scene.sprotile_blend_defaults,key) for key in addon.BLEND_CONTROL_FIELDS})
    for uv in ((.1,.2),(.4,.8),(.75,.35)):
        a=addon.shared_edge_mapper(prior)(addon.apply_tile_transform(*uv,90,False,False));b=addon.shared_edge_mapper(after)(uv)
        assert max(abs(x-y) for x,y in zip(a,b))<1e-5
    scene.sprotile_preset_name='Grass / stone edge';assert bpy.ops.mesh.sprotile_save_preset(source='CURRENT')=={'FINISHED'}
    assert addon.preset_recipe(addon.selected_preset(scene))['settings']['edge_style']=='GRASS'


def test_separate_grass_copy():
    obj,bm,atlas,mat=setup('SEPARATE');assert addon.apply_texture_blend(bpy.context)
    material=addon.active_blend_material(bpy.context);count=len(material.node_tree.nodes)
    material.sprotile_blend_controls.edge_height=.2;material.sprotile_blend_controls.edge_frequency=9
    assert len(material.node_tree.nodes)==count and len(bm.loops.layers.uv)==2
    assert bpy.ops.mesh.sprotile_pick_blend()=={'FINISHED'}
    assert bpy.context.scene.sprotile_blend_defaults.edge_style=='GRASS'


def test_uv_capacity_and_rollback():
    obj,bm,atlas,mat=setup()
    for i in range(5):bm.loops.layers.uv.new('Authored '+str(i))   # 6 + B, Factor, Edge > 8
    graph=t.graph_state(mat);before=t.mesh_state(obj)
    assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert t.graph_state(mat)==graph and t.mesh_state(obj)==before
    obj,bm,atlas,mat=setup();bpy.context.scene.sprotile_blend_defaults.edge_style='PLAIN'
    assert addon.apply_texture_blend(bpy.context);graph=t.graph_state(mat);before=t.mesh_state(obj)
    scene=bpy.context.scene;scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_defaults.edge_style='GRASS'
    real=bmesh.update_edit_mesh;calls=[0]
    def fail_once(*args,**kwargs):
        calls[0]+=1
        if calls[0]==1:raise RuntimeError('Injected grass write failure')
        return real(*args,**kwargs)
    with patch.object(bmesh,'update_edit_mesh',side_effect=fail_once):
        assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert t.graph_state(mat)==graph and t.mesh_state(obj)==before
    assert bm.loops.layers.uv.get(addon.SHARED_EDGE_UV) is None


def test_grass_undo_save():
    obj,bm,atlas,mat=setup();name=obj.name
    bpy.ops.ed.undo_push(message='Before grass');assert bpy.ops.mesh.sprotile_apply_blend()=={'FINISHED'}
    bpy.ops.ed.undo_push(message='After grass');assert bpy.ops.ed.undo()=={'FINISHED'}
    obj=bpy.data.objects[name];assert addon.active_shared_patch(bpy.context) is None
    assert bpy.ops.ed.redo()=={'FINISHED'}
    obj=bpy.data.objects[name];c=addon.active_shared_patch(bpy.context);assert c.edge_style=='GRASS'
    t.leave();obj.data.sprotile_blend_patches[-1].edge_height=.23
    expected=[tuple(v.uv) for v in obj.data.uv_layers[addon.SHARED_EDGE_UV].data]
    for image in bpy.data.images:
        if image.name.startswith('Four tiles'):image.pack()
    path=t.HERE/'grass_edge_saved.blend';bpy.ops.wm.save_as_mainfile(filepath=str(path));bpy.ops.wm.open_mainfile(filepath=str(path))
    obj=bpy.data.objects[name]
    assert [tuple(v.uv) for v in obj.data.uv_layers[addon.SHARED_EDGE_UV].data]==expected
    assert obj.data.sprotile_blend_patches[-1].edge_style=='GRASS'


def test_late_layer_keeps_other_patches_defaults():
    """A file from before the per-patch float layers existed reads the field default (0.12) for every patch. Creating
    the layer on the first edit of ONE patch must not change what the OTHERS read (5.14.3: it zeroed them)."""
    obj,bm,atlas,mat=setup()
    t.select_faces(obj,[0,1]);assert addon.apply_texture_blend(bpy.context)
    scene=bpy.context.scene;scene.sprotile_blend_defaults.edge_style='PLAIN'
    t.select_faces(obj,[2,3]);assert addon.apply_texture_blend(bpy.context)
    bm=bmesh.from_edit_mesh(obj.data)
    name=addon.SHARED_PATCH_FLOATS['edge_height']
    bm.faces.layers.float.remove(bm.faces.layers.float[name])      # as an old file has it: no edge_height layer
    bmesh.update_edit_mesh(obj.data,loop_triangles=False,destructive=False)
    grass,plain=obj.data.sprotile_blend_patches[0],obj.data.sprotile_blend_patches[1]
    before=grass.edge_height
    assert abs(before-addon.LATE_PATCH_FLOATS['edge_height'])<1e-6,'without the layer every patch reads the default'
    plain.edge_height=.05                     # first edit creates the layer
    assert bmesh.from_edit_mesh(obj.data).faces.layers.float.get(name) is not None
    assert abs(grass.edge_height-before)<1e-6,f'grass patch changed from {before} to {grass.edge_height} when the layer was made'
    assert abs(plain.edge_height-.05)<1e-6
    # The grass patch's Edge UVs were written at 0.18 and the stored height is gone with the old file, so Copy Blend
    # correctly says the coordinates differ; what matters is that it says so instead of returning a wrong recipe.
    t.select_faces(obj,[0])
    try:addon.read_blend_recipe(bpy.context)
    except ValueError as error:assert 'Grass-edge coordinates differ' in str(error)
    else:raise AssertionError('a patch whose stored height is lost must be refused, not copied with a guess')
    grass.edge_height=.18                                            # re-saving the height makes it copyable again
    t.select_faces(obj,[0]);assert abs(addon.read_blend_recipe(bpy.context)['settings']['edge_height']-.18)<1e-6


results=[]
for test in (test_shared_grass_and_independence,test_separate_grass_copy,test_uv_capacity_and_rollback,test_grass_undo_save,test_late_layer_keeps_other_patches_defaults):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results));(t.HERE/'grass_edge_results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
