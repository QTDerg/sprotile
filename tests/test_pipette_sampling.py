"""Sample real Edit Mode faces, then paint a second face with the sampled brush."""
from pathlib import Path
import json
import math
import sys
import traceback

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import test_shared_blend as t

bpy, addon = t.bpy, t.addon
scene = bpy.context.scene
modes = ('FULL', 'HALF_WIDE', 'HALF_TALL')


def fixture(points=4, dims=(257,193)):
    t.leave()
    bpy.ops.object.select_all(action='DESELECT')
    shape = [(math.cos(math.tau*i/points), math.sin(math.tau*i/points)) for i in range(points)]
    mesh = bpy.data.meshes.new('Pair')
    mesh.from_pydata([(x+offset,y,0) for offset in (0,3) for x,y in shape], [],
                     [tuple(range(points)), tuple(range(points,2*points))])
    obj = bpy.data.objects.new('Pipette pair', mesh)
    scene.collection.objects.link(obj)
    atlas = bpy.data.images.new('Test atlas', width=dims[0], height=dims[1])
    mat = t.material(atlas)
    mesh.materials.append(mat)
    mesh.uv_layers.new(name='Atlas UV')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    scene.sprotile_tile_size = 64
    t.select_faces(obj,[0])
    return obj,mat


def settings():
    return (scene.sprotile_tile_mode,scene.sprotile_active_col,scene.sprotile_active_row,
            scene.sprotile_rotation,scene.sprotile_flip_u,scene.sprotile_flip_v,
            addon.get_uv_inset(scene))


def paint_source(obj, mode, inset=.25):
    bm=t.select_faces(obj,[0])
    scene.sprotile_tile_mode=mode
    scene.sprotile_rotation='90'
    scene.sprotile_flip_u=True
    scene.sprotile_flip_v=False
    scene.sprotile_active_col,scene.sprotile_active_row=1,1
    scene.sprotile_use_uv_inset=bool(inset)
    scene.sprotile_uv_inset_px=inset
    assert bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE')=={'FINISHED'}
    return bm


def sample_and_repaint(obj, source_mode, picker_mode, inset):
    bm=paint_source(obj,source_mode,inset)
    source=t.uv_values(bm,'Atlas UV')[0]
    scene.sprotile_tile_mode=picker_mode
    scene.sprotile_rotation='0'
    scene.sprotile_flip_u=False
    scene.sprotile_use_uv_inset=True
    scene.sprotile_uv_inset_px=1
    scene.sprotile_active_col=0
    assert bpy.ops.mesh.sprotile_pipette()=={'FINISHED'}, (source_mode,picker_mode)
    assert settings()[:3]==(source_mode,1,1),settings()
    assert abs(addon.get_uv_inset(scene)-inset)<.002,settings()
    bm=t.select_faces(obj,[1])
    assert bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE')=={'FINISHED'}
    target=t.uv_values(bm,'Atlas UV')[1]
    assert max(abs(a-b) for uv,xy in zip(source,target) for a,b in zip(uv,xy))<.00001,(source,target)


def test_half_as_full():
    obj,_=fixture()
    sample_and_repaint(obj,'HALF_WIDE','FULL',.25)


def test_full_as_half():
    obj,_=fixture()
    sample_and_repaint(obj,'FULL','HALF_TALL',0)


def test_same_mode_different_inset():
    obj,_=fixture()
    sample_and_repaint(obj,'FULL','FULL',.5)


def test_grid_and_geometry_roundtrip():
    for n in (3,4,5):
        obj,_=fixture(n)
        scene.sprotile_tile_size=63
        for src in modes:
            for dst in modes:
                sample_and_repaint(obj,src,dst,1.5)


def test_shader_uv():
    obj,mat=fixture()
    bm=paint_source(obj,'FULL')
    orig=t.uv_values(bm,'Atlas UV')
    lm=bm.loops.layers.uv.new('Lightmap')
    for loop,xy in zip(bm.faces[0].loops,[(0,1),(.2,1),(.2,.8),(0,.8)]):
        loop[lm].uv=xy
    obj.data.uv_layers.active=obj.data.uv_layers['Lightmap']
    for explicit in (False,True):
        if explicit:
            obj.data.uv_layers['Lightmap'].active_render=True
            tex=next(n for n in mat.node_tree.nodes if n.type=='TEX_IMAGE')
            uv=mat.node_tree.nodes.new('ShaderNodeUVMap');uv.uv_map='Atlas UV'
            mat.node_tree.links.new(uv.outputs[0],tex.inputs['Vector'])
        scene.sprotile_active_col=0
        assert bpy.ops.mesh.sprotile_pipette()=={'FINISHED'}
        assert settings()[:3]==('FULL',1,1) and obj.data.uv_layers.active.name=='Lightmap'
    assert t.uv_values(bm,'Atlas UV')==orig


def test_collapsed():
    obj,_=fixture()
    bm=paint_source(obj,'FULL')
    for loop in bm.faces[0].loops:loop[bm.loops.layers.uv.active].uv=(.01,.99)
    before=settings()
    assert bpy.ops.mesh.sprotile_pipette()=={'CANCELLED'} and settings()==before


def test_partial_patch_uses_continuity():
    obj,bm,atlas,mat=t.setup()
    dims=tuple(atlas.size)
    scene.sprotile_tile_size=64
    scene.sprotile_rotation='270'
    layer=bm.loops.layers.uv.active
    # Two adjacent panel quads, each split into two triangles. Map one
    # full tile across all four. Each panel alone fits exactly Half Tall.
    for face in bm.faces:
        for loop in face.loops:
            co=loop.vert.co
            loop[layer].uv=((64+32*co.x)/dims[0],co.y)
    t.select_faces(obj,[0])
    for mode in modes:
        scene.sprotile_tile_mode=mode
        assert bpy.ops.mesh.sprotile_pipette()=={'FINISHED'}
        assert settings()[:4]==('FULL',1,0,'270'),settings()
    # With a seam between the panels, the left island is a Half Tall tile.
    for edge in bm.edges:
        if all(v.co.x==1 for v in edge.verts):
            edge.seam=True
    for mode in modes:
        scene.sprotile_tile_mode=mode
        assert bpy.ops.mesh.sprotile_pipette()=={'FINISHED'}
        assert settings()[:3]==('HALF_TALL',2,0),settings()


def test_isolated_crop_is_ambiguous():
    obj,_=fixture()
    bm=paint_source(obj,'FULL')
    layer=bm.loops.layers.uv.active
    for loop,xy in zip(bm.faces[0].loops,[(2,4),(10,3),(12,14),(3,10)]):
        loop[layer].uv=(xy[0]/257,1-xy[1]/193)
    for mode in modes:
        scene.sprotile_tile_mode=mode
        before=settings()
        assert bpy.ops.mesh.sprotile_pipette()=={'CANCELLED'} and settings()==before


def test_imported_one_pixel_edge():
    obj,_=fixture()
    bm=paint_source(obj,'FULL',0)
    layer=bm.loops.layers.uv.active
    for loop in bm.faces[0].loops:
        uv=loop[layer].uv
        if uv.x*257>127.5:uv.x+=1/257
    for mode in modes:
        scene.sprotile_tile_mode=mode
        assert bpy.ops.mesh.sprotile_pipette()=={'FINISHED'}
        assert settings()[:3]==('FULL',1,1)
    for loop in bm.faces[0].loops:
        uv=loop[layer].uv
        if uv.x*257>127.5:uv.x+=2/257
    before=settings()
    assert bpy.ops.mesh.sprotile_pipette()=={'CANCELLED'} and settings()==before


def test_fallback_face_drives_picker():
    obj,mat=fixture()
    bm=paint_source(obj,'HALF_TALL')
    atlas=bpy.data.images.new('Other atlas',width=128,height=128)
    obj.data.materials.append(t.material(atlas))
    bm.faces[1].material_index=1
    bm.faces.active=bm.faces[1]
    scene.sprotile_tile_mode='FULL'
    assert bpy.ops.mesh.sprotile_pipette()=={'FINISHED'}
    assert bm.faces.active==bm.faces[0] and addon.resolve_atlas_image(obj)==addon.image_from_material(mat)
    assert addon._recent_tiles.tiles(scene,addon.image_from_material(mat))[0].mode=='HALF_TALL'


results=[]
for fn in (test_half_as_full,test_full_as_half,test_same_mode_different_inset,
           test_grid_and_geometry_roundtrip,test_shader_uv,test_collapsed,
           test_partial_patch_uses_continuity,test_isolated_crop_is_ambiguous,
           test_imported_one_pixel_edge,test_fallback_face_drives_picker):
    try:
        fn()
        results.append(dict(name=fn.__name__,passed=True))
    except Exception:
        results.append(dict(name=fn.__name__,passed=False,traceback=traceback.format_exc()))
(here/'pipette_sampling_results.json').write_text(json.dumps(results,indent=2))
assert all(r['passed'] for r in results), results
