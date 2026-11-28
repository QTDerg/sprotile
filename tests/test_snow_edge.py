"""Snow/grass coexistence, old graph upgrades, copies and failure recovery."""
from pathlib import Path
import sys,json,math,traceback,importlib.util
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh

def setup(mode='SHARED',style='SNOW'):
    obj,bm,atlas,mat=t.setup();scene=bpy.context.scene
    scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_material_mode=mode
    scene.sprotile_rectangle_corner_mode='AUTO'
    c=scene.sprotile_blend_defaults;c.direction='BOTTOM_TOP';c.position=.35;c.width=.03;c.smooth=True
    c.edge_style=style;c.edge_height=.16;c.edge_frequency=3
    return obj,bm,atlas,mat

def test_snow_and_grass_share_material():
    obj,bm,atlas,mat=setup(style='GRASS');assert addon.apply_texture_blend(bpy.context)
    before=t.uv_values(bm,addon.SHARED_EDGE_UV)[:2]
    t.select_faces(obj,[2,3]);scene=bpy.context.scene;scene.sprotile_blend_settings_source='NEW'
    scene.sprotile_blend_defaults.edge_style='SNOW';assert addon.apply_texture_blend(bpy.context)
    assert len(obj.data.materials)==1 and len(bm.loops.layers.uv)==4
    assert t.uv_values(bm,addon.SHARED_EDGE_UV)[:2]==before
    assert addon.active_shared_patch(bpy.context).edge_style=='SNOW'
    count=len(mat.node_tree.nodes)
    for _ in range(3):assert addon.apply_texture_blend(bpy.context)
    assert len(mat.node_tree.nodes)==count
    for indices,style in (([0,1],'GRASS'),([2,3],'SNOW')):
        t.select_faces(obj,indices);assert addon.read_blend_recipe(bpy.context)['settings']['edge_style']==style
    for v in (0,.13,.5,1.25,4.2):
        assert 0<=addon.snow_profile(v)<=1 and abs(addon.snow_profile(v)-addon.snow_profile(-v))<1e-12

def test_copy_rotate_preset_and_directions():
    for mode in ('SHARED','SEPARATE'):
        for direction in ('LEFT_RIGHT','RIGHT_LEFT','BOTTOM_TOP','TOP_BOTTOM','ANGLE'):
            obj,bm,atlas,mat=setup(mode);scene=bpy.context.scene;c=scene.sprotile_blend_defaults
            c.direction=direction;c.angle=math.pi/4
            assert addon.apply_texture_blend(bpy.context)
            assert bpy.ops.mesh.sprotile_pick_blend()=={'FINISHED'}
            prior=addon.BlendSettings(**{k:getattr(c,k) for k in addon.BLEND_CONTROL_FIELDS})
            assert bpy.ops.mesh.sprotile_rotate_blend_copy(quarter_turns=1)=={'FINISHED'}
            after=addon.BlendSettings(**{k:getattr(c,k) for k in addon.BLEND_CONTROL_FIELDS})
            for uv in ((.1,.2),(.4,.8),(.75,.35)):
                a=addon.shared_edge_mapper(prior)(addon.apply_tile_transform(*uv,90,False,False));b=addon.shared_edge_mapper(after)(uv)
                assert max(abs(x-y) for x,y in zip(a,b))<1e-5
            scene.sprotile_preset_name='Snow / wall';assert bpy.ops.mesh.sprotile_save_preset(source='CURRENT')=={'FINISHED'}
            preset=addon.selected_preset(scene);assert addon.preset_recipe(preset)['settings']['edge_style']=='SNOW'
            assert preset.preview_data
            assert bpy.ops.mesh.sprotile_load_preset()=={'FINISHED'} and c.edge_style=='SNOW'

def test_snow_upgrade_rollback_and_capacity():
    obj,bm,atlas,mat=setup(style='GRASS');assert addon.apply_texture_blend(bpy.context)
    graph=t.graph_state(mat);edge=t.uv_values(bm,addon.SHARED_EDGE_UV)
    scene=bpy.context.scene;scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_defaults.edge_style='SNOW'
    real=bmesh.update_edit_mesh;calls=[0]
    def fail_once(*args,**kwargs):
        calls[0]+=1
        if calls[0]==1:raise RuntimeError('Injected snow upgrade failure')
        return real(*args,**kwargs)
    with patch.object(bmesh,'update_edit_mesh',side_effect=fail_once):assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert t.graph_state(mat)==graph and t.uv_values(bm,addon.SHARED_EDGE_UV)==edge
    assert addon.read_blend_recipe(bpy.context)['settings']['edge_style']=='GRASS'
    obj,bm,atlas,mat=setup()
    for i in range(5):bm.loops.layers.uv.new('Authored '+str(i))   # 6 + B, Factor, Edge > 8
    graph=t.graph_state(mat);assert bpy.ops.mesh.sprotile_apply_blend()=={'CANCELLED'}
    assert t.graph_state(mat)==graph and bm.loops.layers.uv.get(addon.SHARED_EDGE_UV) is None

def test_snow_shader_edits_rejected():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas,mat=setup(mode);assert addon.apply_texture_blend(bpy.context)
        material=mat if mode=='SHARED' else addon.active_blend_material(bpy.context)
        roles=addon.shared_nodes(material) if mode=='SHARED' else addon.blend_nodes(material)
        roles['snow_wave'].mute=True
        try:addon.read_blend_recipe(bpy.context)
        except ValueError:pass
        else:raise AssertionError('Muted snow shader accepted')

def test_snow_undo_save_and_find():
    obj,bm,atlas,mat=setup();name=obj.name;atlas_name=atlas.name;scene=bpy.context.scene
    bpy.ops.ed.undo_push(message='Before snow');assert bpy.ops.mesh.sprotile_apply_blend()=={'FINISHED'}
    bpy.ops.ed.undo_push(message='After snow');assert bpy.ops.ed.undo()=={'FINISHED'}
    assert addon.active_shared_patch(bpy.context) is None
    assert bpy.ops.ed.redo()=={'FINISHED'};obj=bpy.data.objects[name]
    assert addon.active_shared_patch(bpy.context).edge_style=='SNOW'
    scene=bpy.context.scene;scene.sprotile_preset_name='Saved snow';assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE')=={'FINISHED'}
    assert bpy.ops.mesh.sprotile_find_preset()=={'FINISHED'}
    t.leave();obj.data.sprotile_blend_patches[-1].edge_height=.22
    expected=[tuple(v.uv) for v in obj.data.uv_layers[addon.SHARED_EDGE_UV].data]
    atlas=bpy.data.images[atlas_name]   # Undo and Redo reload Blender's data: the Python object from before is gone
    atlas.pack();path=t.HERE/'snow_saved.blend';bpy.ops.wm.save_as_mainfile(filepath=str(path));bpy.ops.wm.open_mainfile(filepath=str(path))
    obj=bpy.data.objects[name];assert obj.data.sprotile_blend_patches[-1].edge_style=='SNOW'
    assert [tuple(v.uv) for v in obj.data.uv_layers[addon.SHARED_EDGE_UV].data]==expected
    assert addon.preset_recipe(addon.selected_preset(bpy.context.scene))['settings']['edge_style']=='SNOW'

def test_real_570_upgrade():
    t.leave();addon.unregister()
    spec=importlib.util.spec_from_file_location('sprotile_570_fixture',t.HERE/'fixtures/5.7.0/sprotile.py')
    old=importlib.util.module_from_spec(spec);sys.modules[spec.name]=old;spec.loader.exec_module(old);old.register();t.addon=old
    try:
        obj,bm,atlas,mat=t.setup();scene=bpy.context.scene;scene.sprotile_blend_settings_source='NEW'
        scene.sprotile_blend_defaults.edge_style='GRASS';assert old.apply_texture_blend(bpy.context)
        name=obj.name;before=t.uv_values(bm,old.SHARED_EDGE_UV)[:2];atlas.pack()
        path=t.HERE/'snow_upgrade_570.blend';bpy.ops.wm.save_as_mainfile(filepath=str(path))
    finally:t.leave();old.unregister();t.addon=addon;addon.register()
    bpy.ops.wm.open_mainfile(filepath=str(path));obj=bpy.data.objects[name];bm=t.select_faces(obj,[0,1])
    assert addon.read_blend_recipe(bpy.context)['settings']['edge_style']=='GRASS'
    t.select_faces(obj,[2,3]);scene=bpy.context.scene;scene.sprotile_blend_settings_source='NEW';scene.sprotile_blend_defaults.edge_style='SNOW'
    assert addon.apply_texture_blend(bpy.context)
    assert t.uv_values(bm,addon.SHARED_EDGE_UV)[:2]==before
    assert addon.read_blend_recipe(bpy.context)['settings']['edge_style']=='SNOW'

results=[]
for test in (test_snow_and_grass_share_material,test_copy_rotate_preset_and_directions,test_snow_upgrade_rollback_and_capacity,
             test_snow_shader_edits_rejected,test_snow_undo_save_and_find,test_real_570_upgrade):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'snow_edge_results.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
