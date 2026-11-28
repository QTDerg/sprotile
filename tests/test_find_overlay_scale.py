"""Exercise Find Uses on disconnected wall panels sharing a material and different B sources."""
import json
import statistics
import sys
import time
import traceback
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t

addon, bpy = t.addon, t.bpy
count = 192
version = '.'.join(map(str, addon.bl_info['version']))
baseline = '--benchmark' in sys.argv


def setup():
    t.leave()
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    atlas = t.image()
    material = t.material(atlas)
    verts, polys = [], []
    for i in range(count):
        x, y = 2*(i % 16), 2*(i // 16)
        start = len(verts)
        verts.extend(((x,y,0), (x+1,y,0), (x+1,y+1,0), (x,y+1,0)))
        polys.append(tuple(range(start,start+4)))
    mesh = bpy.data.meshes.new('Wall panels')
    mesh.from_pydata(verts, [], polys)
    obj = bpy.data.objects.new(mesh.name,mesh)
    bpy.context.collection.objects.link(obj)
    mesh.materials.append(material)
    mesh.uv_layers.new(name='UVMap')
    scene = bpy.context.scene
    scene.sprotile_patch_projection='SURFACE'
    scene.sprotile_patch_fit='FILL'
    scene.sprotile_blend_material_mode='SHARED'
    recipes=[]
    for group in range(3):
        bm=t.select_faces(obj,range(group,count,3))
        t.capture(atlas)
        if group<2:
            addon.capture_blend_tile(scene,'B',t.image())
        scene.sprotile_blend_settings_source='NEW'
        scene.sprotile_blend_defaults.edge_style='OVERLAY' if group<2 else 'PLAIN'
        if baseline:
            # Populate the same fixture one patch at a time on 5.8.1, which
            # can lose IDs when its collection grows during a batch apply.
            for index in range(group,count,3):
                t.select_faces(obj,[index])
                scene.sprotile_blend_settings_source='NEW'
                assert addon.apply_texture_blend(bpy.context)
        else:
            assert addon.apply_texture_blend(bpy.context)
        membership=bm.faces.layers.int[addon.SHARED_PATCH_ID]
        ids={bm.faces[index][membership] for index in range(group,count,3)}
        assert 0 not in ids and len(ids)==len(range(group,count,3))
        recipes.append(addon.read_blend_recipe(bpy.context))
    return obj,bm,material,recipes


obj,bm,material,recipes=setup()
def search(group=0):
    return addon.matching_recipe_faces(obj,bm,recipes[group])


def measure():
    search()
    timings=[]
    for _ in range(5):
        start=time.perf_counter()
        hits,skipped=search()
        timings.append((time.perf_counter()-start)*1000)
        assert hits==set(range(0,count,3)) and skipped==0
    with patch.object(addon,'shared_overlay_bank',wraps=addon.shared_overlay_bank) as inspect:
        search()
        inspections=inspect.call_count
    report=dict(version=version,patches=count,matched=len(hits),overlay_graph_checks=inspections,
                median_ms=statistics.median(timings),trials=timings)
    (t.HERE/f'find_overlay_scale_{version}.json').write_text(json.dumps(report,indent=2))
    print(report)
    if not baseline:assert inspections==1


def distinct_sources():
    for group in range(3):
        hits,skipped=search(group)
        assert hits==set(range(group,count,3)) and skipped==0


def reuse_and_append():
    indices=range(0,count,3)
    layer=bm.faces.layers.int[addon.SHARED_PATCH_ID]
    before={i:bm.faces[i][layer] for i in indices}
    maximum=max(p.patch_id for p in obj.data.sprotile_blend_patches)
    t.select_faces(obj,range(0,count,6))
    assert bpy.ops.mesh.sprotile_remove_blend()=={'FINISHED'}
    t.select_faces(obj,indices)
    addon.write_blend_recipe(bpy.context.scene,recipes[0])
    assert addon.apply_texture_blend(bpy.context)
    after={i:bm.faces[i][layer] for i in indices}
    assert len(set(after.values()))==len(indices)
    for i,pid in after.items():
        assert pid>maximum if i%6==0 else pid==before[i]
    assert search()==(set(indices),0)


def detect_edits():
    select=addon.shared_nodes(material)['overlay_3_select']
    select.mute=True
    hits,skipped=search()
    assert not hits and skipped==128
    select.mute=False
    factor=bm.loops.layers.uv[addon.SHARED_FACTOR_UV]
    bm.faces[0].loops[-1][factor].uv.y=42
    hits,skipped=search()
    assert hits==set(range(3,count,3)) and skipped==1


results=[]
for test in (measure,distinct_sources,reuse_and_append,detect_edits):
    try:test()
    except Exception:results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
if not baseline:
    (t.HERE/'find_overlay_scale_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
