"""Rendered shared-material proof, including unedited users with no blend UV maps."""
import sys
import json
import traceback
from pathlib import Path
import bpy
import bmesh
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t

HERE=Path(__file__).resolve().parent
obj,bm,atlas,mat=t.setup()
t.leave()
other=t.object_mesh(mat,'Unedited material user');other.location.x=2.2
obj.select_set(True);other.select_set(False);bpy.context.view_layer.objects.active=obj
scene=bpy.context.scene
camera_data=bpy.data.cameras.new('Shared proof');camera=bpy.data.objects.new('Shared proof',camera_data)
bpy.context.collection.objects.link(camera);camera.location=(2.1,.5,5)
camera.data.type='ORTHO';camera.data.ortho_scale=4.2;scene.camera=camera
scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=420;scene.render.resolution_y=100
scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
scene.view_settings.view_transform='Standard'


def render(name):
    path=HERE/('shared-render-'+name+'.png');scene.render.filepath=str(path)
    bpy.ops.render.render(write_still=True)
    loaded=bpy.data.images.load(str(path),check_existing=False)
    try:
        pixels=list(loaded.pixels)
        return {label:tuple(pixels[(50*420+x)*4:(50*420+x)*4+3])
                for label,x in [('left_a',5),('left_b',95),('left_middle',50),
                                ('right_a',105),('right_b',195),('right_middle',150),('other_user',300)]}
    finally:bpy.data.images.remove(loaded)


def same(a,b):return max(abs(x-y) for x,y in zip(a,b))<.015
RESULTS=[]
def run(name,fn):
    try:detail=fn()
    except Exception:
        traceback.print_exc();RESULTS.append(dict(name=name,passed=False,traceback=traceback.format_exc()))
    else:RESULTS.append(dict(name=name,passed=True,detail=detail));print('PASS',name)


baseline={};first={};second={};third={}
def test_original_users():
    baseline.update(render('before'))
    t.select_faces(obj,[0,1]);assert t.addon.apply_texture_blend(bpy.context)
    t.leave();first.update(render('first'))
    assert first['left_a'][0]>first['left_a'][1]*3,first
    assert first['left_b'][1]>first['left_b'][0]*3,first
    assert same(baseline['right_middle'],first['right_middle']),(baseline,first)
    assert same(baseline['other_user'],first['other_user']),(baseline,first)
    assert len(obj.data.materials)==len(other.data.materials)==1 and obj.data.materials[0] is other.data.materials[0]
    return dict(before=baseline,after=first,scope='Untouched faces and another user with no blend maps render identically.')


def test_second_pair_and_tint():
    t.capture(atlas,2,3);t.select_faces(obj,[2,3]);assert t.addon.apply_texture_blend(bpy.context)
    t.leave();second.update(render('second'))
    assert same(first['left_middle'],second['left_middle']),(first,second)
    assert second['right_a'][2]>second['right_a'][0]*3,second
    assert second['right_b'][0]>.4 and second['right_b'][1]>.6 and second['right_b'][2]<.3,second
    # Red tile at .8 multiplied by Tint red .25 and PS1 x2 = .4 linear (~.665 sRGB).
    assert .61<second['left_a'][0]<.72,second
    assert same(baseline['other_user'],second['other_user'])
    return dict(colours=second,lighting='Original Tint x2 remains downstream of the shared blend.')


def test_live_independence():
    obj.data.sprotile_blend_patches[0].position=.1
    obj.data.sprotile_blend_patches[0].width=.1
    third.update(render('live'))
    assert third['left_middle'][0]<second['left_middle'][0]-.15,(second,third)
    assert same(second['right_middle'],third['right_middle']) and same(second['other_user'],third['other_user'])
    return dict(before=second['left_middle'],after=third['left_middle'],other_patch=third['right_middle'])


def test_addon_disabled():
    t.addon.unregister();actual=render('without-addon')
    assert all(same(actual[key],third[key]) for key in actual),(actual,third)
    return 'All shared patches and unedited users still render correctly with the add-on unregistered.'


run('Shared graph leaves untouched faces and unedited material users unchanged',test_original_users)
run('Two different tile pairs render in one material with preserved Tint lighting',test_second_pair_and_tint)
run('Live adjustment changes just one patch',test_live_independence)
run('Shared shader renders without Sprotile',test_addon_disabled)
report=dict(results=RESULTS,passed=sum(r['passed'] for r in RESULTS),total=len(RESULTS))
(HERE/'shared_blend_render_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
if report['passed']!=report['total']:raise SystemExit(1)
