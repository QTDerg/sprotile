"""Picker, pipette, tile-grid and history edge cases for the quality revision."""
from pathlib import Path
import importlib.util
import json
import math
import random
import sys
import traceback
from types import SimpleNamespace, MethodType
from unittest.mock import patch

import bpy
import bmesh

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_quality_edges')
addon.register()
RESULTS = []


def run(name, fn):
    try:
        detail = fn()
    except Exception:
        RESULTS.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        traceback.print_exc()
    else:
        RESULTS.append(dict(name=name, passed=True, detail=detail))


def settings():
    scene = bpy.context.scene
    return tuple(getattr(scene, name) for name in
                 ('sprotile_active_col', 'sprotile_active_row', 'sprotile_rotation',
                  'sprotile_flip_u', 'sprotile_flip_v'))


def fixture(width=256, height=256):
    if bpy.context.object is not None and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    mesh = bpy.data.meshes.new('Quality edge mesh')
    mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0)], [], [(0,1,2)])
    obj = bpy.data.objects.new('Quality edge object', mesh)
    bpy.context.collection.objects.link(obj)
    image = bpy.data.images.new('Quality edge atlas', width=width, height=height)
    material = bpy.data.materials.new('Quality edge atlas material')
    material.use_nodes = True
    node = material.node_tree.nodes.new('ShaderNodeTexImage')
    node.image = image
    mesh.materials.append(material)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(mesh)
    bm.faces.ensure_lookup_table()
    face = bm.faces[0]
    face.select_set(True)
    bm.faces.active = face
    uv = bm.loops.layers.uv.verify()
    scene = bpy.context.scene
    scene.sprotile_tile_size = 64
    scene.sprotile_tile_mode = 'FULL'
    scene.sprotile_active_col = 1
    scene.sprotile_active_row = 2
    scene.sprotile_rotation = '90'
    scene.sprotile_flip_u = True
    scene.sprotile_flip_v = False
    return obj, bm, face, uv, image


def test_nonfinite_pipette():
    _, bm, face, uv, image = fixture()
    for invalid in (float('nan'), float('inf'), -float('inf')):
        for loop, coordinate in zip(face.loops, [(invalid,.8),(.2,.8),(.1,.9)]):
            loop[uv].uv = coordinate
        before = settings()
        assert bpy.ops.mesh.sprotile_pipette() == {'CANCELLED'}
        assert settings() == before
    return 'NaN and both infinities cancel without changing the current tile or orientation.'


def test_ambiguous_pipette():
    _, bm, face, uv, image = fixture()
    for coordinates in ([(.05,.05),(.95,.05),(.05,.95)],
                        [(-2,.8),(-1.8,.8),(-2,.9)],
                        [(2,.8),(2.2,.8),(2,.9)]):
        for loop, coordinate in zip(face.loops, coordinates):
            loop[uv].uv = coordinate
        before = settings()
        assert bpy.ops.mesh.sprotile_pipette() == {'CANCELLED'}
        assert settings() == before
    return 'Cross-tile and out-of-atlas faces do not invent a pipetted tile.'


def test_seeded_grids():
    _, bm, face, uv, image = fixture(257,193)
    rng = random.Random(31277)
    count = 0
    scene = bpy.context.scene
    for _ in range(160):
        size = rng.choice([1,3,7,16,17,31,32,63,64,65])
        scene.sprotile_tile_size = size
        scene.sprotile_tile_mode = rng.choice(['FULL','HALF_WIDE','HALF_TALL'])
        tw, th = addon.get_tile_dims(scene)
        col = rng.randrange(-8,35)
        row = rng.randrange(-8,35)
        angle = rng.choice([0,90,180,270])
        fu, fv = rng.choice([False,True]), rng.choice([False,True])
        inset = rng.choice([0,.25,1,1000])
        addon.map_face_to_tile(face,uv,col,row,tw,th,257,193,angle,fu,fv,inset)
        values = [tuple(loop[uv].uv) for loop in face.loops]
        assert all(math.isfinite(x) and -1e-6 <= x <= 1+1e-6 for co in values for x in co)
        actual_col = max(0,min(257//tw-1,col))
        actual_row = max(0,min(193//th-1,row))
        u0,v0,su,sv = addon.tile_uv_bounds(actual_col,actual_row,tw,th,257,193,inset)
        assert all(u0-1e-6 <= u <= u0+su+1e-6 and v0-1e-6 <= v <= v0+sv+1e-6
                   for u,v in values)
        count += 1
    return dict(seed=31277, mappings=count, atlas=[257,193])


def test_remainder_picker():
    scene = bpy.context.scene
    scene.sprotile_tile_size = 32
    scene.sprotile_tile_mode = 'FULL'
    preview = SimpleNamespace(image=object(), atlas_width=100, atlas_height=75, area=object())
    preview.atlas_rect = lambda scene, region: (20.,30.,400.,300.)
    preview.tile_metrics = MethodType(addon.MESH_OT_sprotile_preview_helper.tile_metrics,preview)
    region = SimpleNamespace(width=600,height=600)
    with patch.object(addon,'get_window_region',return_value=region):
        for row in range(2):
            for col in range(3):
                u,v,su,sv = addon.tile_uv_bounds(col,row,32,32,100,75)
                mx = 20+(u+su*.5)*400
                my = 30+(v+sv*.5)*300
                addon.MESH_OT_sprotile_preview_helper.update_hover(preview,SimpleNamespace(scene=scene),mx,my)
                assert (preview.hover_col,preview.hover_row) == (col,row)
        for mx,my in [(415,200),(100,35)]:
            addon.MESH_OT_sprotile_preview_helper.update_hover(preview,SimpleNamespace(scene=scene),mx,my)
            assert (preview.hover_col,preview.hover_row) == (-1,-1)
    return 'All six full cells agree with UV coordinates; remainder strips cannot be picked.'


def test_history():
    scene = bpy.context.scene
    image = bpy.data.images.new('Quality history',width=256,height=256)
    history = addon.RecentTiles()
    scene.sprotile_tile_size = 16
    scene.sprotile_tile_mode = 'FULL'
    for i in range(45):
        history.remember(scene,image,i%16,i//16)
    assert len(history.tiles(scene,image)) == 32
    remembered = history.tiles(scene,image)[5]
    scene.sprotile_tile_size = 32
    history.select(scene,image,remembered)
    assert scene.sprotile_tile_size == 16
    assert (scene.sprotile_active_col,scene.sprotile_active_row) == (remembered.col,remembered.row)
    image.scale(32,32)
    assert all((tile.col+1)*16 <= 32 and (tile.row+1)*16 <= 32 for tile in history.tiles(scene,image))
    history.clear()
    assert history.tiles(scene,image) == ()
    return 'Unique history capped at 32, restores grid size and filters resized-image cells.'


def test_lifecycle():
    for _ in range(4):
        addon.unregister()
        assert not hasattr(bpy.types.Scene,'sprotile_patch_fit')
        addon.register()
        assert hasattr(bpy.types.Scene,'sprotile_patch_fit')
    assert not addon._brush_draw_handles
    assert addon._preview_operator is None
    return 'Repeated registration cleans RNA properties, keymaps and modal draw state.'


run('Pipette rejects nonfinite authored UVs',test_nonfinite_pipette)
run('Pipette rejects ambiguous or outside-atlas UVs',test_ambiguous_pipette)
run('Seeded odd grids, rectangular cells, clamps and excessive inset',test_seeded_grids)
run('Picker agrees with nonmultiple atlas UV layout',test_remainder_picker)
run('Recent tile history survives grid changes and image resizing',test_history)
run('Repeated registration and cleanup',test_lifecycle)
report = dict(blender=bpy.app.version_string,passed=sum(item['passed'] for item in RESULTS),
              total=len(RESULTS),results=RESULTS)
(HERE/'quality_edges_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
