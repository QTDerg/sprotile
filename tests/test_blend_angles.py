"""Arbitrary blend directions, legacy files, Undo and native shader renders."""
import json
import math
import sys
import traceback
import importlib.util
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
HERE = Path(__file__).resolve().parent


def legacy_fixture(mode):
    """Build a genuine 5.5.3 file using the retained release source."""
    path = HERE / ('legacy-5.5.3-' + mode + '.blend')
    t.leave()
    addon.unregister()
    spec = importlib.util.spec_from_file_location('sprotile_553_fixture', HERE/'fixtures/5.5.3/sprotile.py')
    old = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = old
    spec.loader.exec_module(old)
    old.register()
    t.addon = old
    try:
        obj, bm, atlas, mat = t.setup()
        bpy.context.scene.sprotile_blend_material_mode = mode
        assert old.apply_texture_blend(bpy.context)
        atlas.pack()
        t.leave()
        bpy.ops.wm.save_as_mainfile(filepath=str(path))
    finally:
        t.leave()
        old.unregister()
        t.addon = addon
        addon.register()
    return path


def check_patch(obj, controls):
    bm = bmesh.from_edit_mesh(obj.data)
    mask = t.blend_layer(bm, 'MASK')
    factor = bm.loops.layers.uv[addon.SHARED_FACTOR_UV]
    membership = bm.faces.layers.int[addon.SHARED_PATCH_ID]
    for face in bm.faces:
        if face[membership] == controls.patch_id:
            for loop in face.loops:
                expected = addon.shared_factor_coordinate(loop[mask].xy, controls)
                assert max(abs(a-b) for a,b in zip(loop[factor].uv, expected)) < 1e-5


def test_angles_and_preservation():
    obj, bm, atlas, mat = t.setup()
    assert addon.apply_texture_blend(bpy.context)
    controls = addon.active_shared_patch(bpy.context)
    before = t.mesh_state(obj)
    samples = [t.uv_values(bm, name) for name in t.BLEND_ROLES]
    controls.direction = 'ANGLE'
    for degrees in (0, 45, 90, 135, 180, 225, 270, 315, 360):
        controls.angle = math.radians(degrees)
        check_patch(obj, controls)
        assert controls.direction == 'ANGLE' and controls.smooth
    controls.smooth = False
    assert controls.direction == 'ANGLE'
    controls.direction = 'RIGHT_LEFT'
    assert not controls.smooth
    assert t.mesh_state(obj) == before
    assert [t.uv_values(bm, name) for name in t.BLEND_ROLES] == samples
    for degrees, uv, expected in ((0,(1,.5),1), (90,(.5,1),1), (180,(0,.5),1),
                                  (270,(.5,0),1), (45,(.5,.5),.5), (360,(1,.5),1)):
        settings = addon.BlendSettings('ANGLE', .5, 1, False, math.radians(degrees))
        assert abs(addon.shared_factor_coordinate(uv, settings)[0]-expected) < 1e-6


def test_independent_and_mode_switch():
    obj,bm,atlas,mat,first,second = t.two_patches()
    before = t.uv_values(bm,addon.SHARED_FACTOR_UV)[:2]
    second.direction = 'ANGLE'; second.angle = math.radians(37)
    assert t.uv_values(bm,addon.SHARED_FACTOR_UV)[:2] == before
    expected = tuple(getattr(second, name) for name in addon.BLEND_CONTROL_FIELDS)
    for mode in ('SEPARATE', 'SHARED'):
        bpy.context.scene.sprotile_blend_material_mode = mode
        assert addon.apply_texture_blend(bpy.context)
        controls = addon.active_blend_settings(bpy.context)
        assert tuple(getattr(controls, name) for name in addon.BLEND_CONTROL_FIELDS) == expected


def test_legacy_shared_undo():
    t.leave()
    bpy.ops.wm.open_mainfile(filepath=str(legacy_fixture('SHARED')))
    obj = next(o for o in bpy.context.scene.objects if o.type=='MESH' and len(o.data.sprotile_blend_patches))
    controls = obj.data.sprotile_blend_patches[0]
    before = [tuple(x.uv) for x in obj.data.uv_layers[addon.SHARED_FACTOR_UV].data]
    assert controls.angle == 0 and controls.direction != 'ANGLE'
    t.select_faces(obj,[0,1])
    assert t.uv_values(bmesh.from_edit_mesh(obj.data),addon.SHARED_FACTOR_UV) is not None
    name = obj.name
    bpy.ops.ed.undo_push(message='Before angle')
    controls.direction = 'ANGLE'; controls.angle = math.radians(45)
    check_patch(obj, controls)
    bpy.ops.ed.undo_push(message='After angle')
    assert bpy.ops.ed.undo() == {'FINISHED'}
    obj = bpy.data.objects[name]; controls = obj.data.sprotile_blend_patches[0]
    assert controls.direction != 'ANGLE' and controls.angle == 0
    bm = bmesh.from_edit_mesh(obj.data)
    actual = [uv for face in t.uv_values(bm,addon.SHARED_FACTOR_UV) for uv in face]
    assert actual == before
    assert bpy.ops.ed.redo() == {'FINISHED'}
    obj = bpy.data.objects[name]; controls = obj.data.sprotile_blend_patches[0]
    assert controls.direction == 'ANGLE' and abs(controls.angle-math.pi/4)<1e-6
    check_patch(obj,controls)


def test_legacy_separate_graph():
    t.leave()
    bpy.ops.wm.open_mainfile(filepath=str(legacy_fixture('SEPARATE')))
    material = next(m for m in bpy.data.materials if m.get('sprotile_blend_material'))
    controls = material.sprotile_blend_controls
    count = len(material.node_tree.nodes)
    assert 'angle_dot' not in addon.blend_nodes(material)
    controls.direction = 'ANGLE'
    for degrees in (0,45,90,180,270,360,15):
        controls.angle = math.radians(degrees)
        nodes = addon.blend_nodes(material)
        coeffs = nodes['angle_dot'].inputs[1].default_value
        assert abs(coeffs[0]-math.cos(controls.angle))<1e-6
        assert abs(coeffs[1]-math.sin(controls.angle))<1e-6
        assert nodes['gradient'].inputs[0].links[0].from_node == nodes['angle_offset']
        assert len(material.node_tree.nodes) == count+2
    controls.direction = 'BOTTOM_TOP'
    assert addon.blend_nodes(material)['gradient'].inputs[0].links[0].from_socket.name == 'Y'


def test_object_mode_legacy_and_save():
    t.leave()
    bpy.ops.wm.open_mainfile(filepath=str(legacy_fixture('SHARED')))
    obj = next(o for o in bpy.context.scene.objects if o.type=='MESH' and len(o.data.sprotile_blend_patches))
    name = obj.name
    controls = obj.data.sprotile_blend_patches[0]
    controls.direction = 'ANGLE'; controls.angle = math.radians(123)
    expected = [tuple(x.uv) for x in obj.data.uv_layers[addon.SHARED_FACTOR_UV].data]
    bpy.ops.wm.save_as_mainfile(filepath=str(HERE/'angle_saved_state.blend'))
    bpy.ops.wm.open_mainfile(filepath=str(HERE/'angle_saved_state.blend'))
    obj = bpy.data.objects[name]; controls = obj.data.sprotile_blend_patches[0]
    assert controls.direction == 'ANGLE' and abs(controls.angle-math.radians(123))<1e-6
    assert [tuple(x.uv) for x in obj.data.uv_layers[addon.SHARED_FACTOR_UV].data] == expected
    controls.angle = math.pi/2
    assert [tuple(x.uv) for x in obj.data.uv_layers[addon.SHARED_FACTOR_UV].data] != expected


def test_render_angles():
    for mode in ('SHARED','SEPARATE'):
        obj,bm,atlas,mat = t.setup()
        tint = bm.loops.layers.float_color['Tint']
        for face in bm.faces:
            for loop in face.loops: loop[tint] = (.5,.5,.5,1)
        scene = bpy.context.scene
        scene.sprotile_blend_material_mode = mode
        scene.sprotile_blend_defaults.direction = 'ANGLE'
        scene.sprotile_blend_defaults.angle = math.pi/4
        scene.sprotile_blend_defaults.smooth = False
        assert addon.apply_texture_blend(bpy.context)
        controls = addon.active_blend_settings(bpy.context)
        t.leave()
        camera_data=bpy.data.cameras.new('Angle proof')
        camera=bpy.data.objects.new('Angle proof',camera_data);bpy.context.collection.objects.link(camera)
        camera.location=(.5,.5,5);camera.data.type='ORTHO';camera.data.ortho_scale=1;scene.camera=camera
        scene.render.engine=next(e.identifier for e in bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items if e.identifier.startswith('BLENDER_EEVEE'));scene.render.resolution_x=64;scene.render.resolution_y=64
        scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
        scene.view_settings.view_transform='Standard'
        for degrees in (45,90):
            controls.angle = math.radians(degrees)
            path=HERE/f'angle-render-{mode}-{degrees}.png';scene.render.filepath=str(path)
            bpy.ops.render.render(write_still=True)
            image=bpy.data.images.load(str(path),check_existing=False)
            try:
                pixels=list(image.pixels)
                def rgb(x,y):return pixels[(y*64+x)*4:(y*64+x)*4+3]
                low,high=rgb(8,8),rgb(55,55)
                assert low[0]>low[1]*3 and high[1]>high[0]*3,(mode,degrees,low,high)
                if degrees==45:
                    for mixed in (rgb(55,8),rgb(8,55)):
                        assert abs(mixed[0]-mixed[1])<.06,(mode,mixed)
                else:
                    assert rgb(55,8)[0]>rgb(55,8)[1]*3
                    assert rgb(8,55)[1]>rgb(8,55)[0]*3
            finally:bpy.data.images.remove(image)


results=[]
for test in (test_angles_and_preservation,test_independent_and_mode_switch,test_legacy_shared_undo,
             test_legacy_separate_graph,test_object_mode_legacy_and_save,test_render_angles):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True));print('PASS',test.__name__)
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(HERE/'blend_angles_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
