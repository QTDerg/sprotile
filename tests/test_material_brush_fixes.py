"""Blender integration regressions for atlas resolution and visible brush paint."""
from pathlib import Path
import importlib.util
import json
import sys
import traceback
from types import SimpleNamespace

import bpy
import bmesh
from mathutils import Vector
import bpy_extras.view3d_utils as view_utils

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('sprotile_material_brush_test')
addon.register()
RESULTS = []


def run(name, function):
    try:
        detail = function()
    except Exception:
        RESULTS.append({'name': name, 'passed': False, 'traceback': traceback.format_exc()})
        traceback.print_exc()
    else:
        RESULTS.append({'name': name, 'passed': True, 'detail': detail})
        print('PASS:', name)


def material(name='Atlas', connected=True, size=128):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    image = bpy.data.images.new(name + 'Image', size, size)
    node = mat.node_tree.nodes.new('ShaderNodeTexImage')
    node.image = image
    if connected:
        shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        mat.node_tree.links.new(node.outputs['Color'], shader.inputs['Base Color'])
    return mat, image, node


def clear_scene():
    if bpy.context.object is not None and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)


def mesh_object(name, verts, faces, mat):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(obj)
    me.materials.append(mat)
    return obj


def edit_targets(objects):
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.object.mode_set(mode='EDIT')
    targets = [addon.PaintTarget(obj) for obj in objects]
    for target in targets:
        layer = target.uv_layer
        for face in target.bm.faces:
            for loop in face.loops:
                loop[layer].uv = (-5, -5)
    return targets


def painted_faces(target):
    return [face for face in target.bm.faces
            if all(loop[target.uv_layer].uv.x >= 0 for loop in face.loops)]


def brush(targets, world_center=(0, 0, 0), direction=(0, 0, -1), up=(0, 1, 0)):
    direction = Vector(direction).normalized()
    up = Vector(up).normalized()
    right = direction.cross(up).normalized()
    region = SimpleNamespace(x=0, y=0, width=1000, height=1000)
    area = SimpleNamespace(regions=[SimpleNamespace(type='WINDOW', x=0, y=0, width=1000, height=1000)])
    originals = {name: getattr(view_utils, name) for name in (
        'region_2d_to_vector_3d', 'region_2d_to_origin_3d', 'location_3d_to_region_2d')}
    original_region, original_rv = addon.get_window_region, addon.get_region_3d
    view_utils.region_2d_to_vector_3d = lambda *_args: direction
    view_utils.region_2d_to_origin_3d = lambda _r, _rv, p: (
        right * ((p[0] - 500) / 30) + up * ((p[1] - 500) / 30) - direction * 20)
    view_utils.location_3d_to_region_2d = lambda _r, _rv, p: Vector((500 + p.dot(right) * 30,
                                                                 500 + p.dot(up) * 30))
    addon.get_window_region = lambda _area: region
    addon.get_region_3d = lambda _area: object()
    center = Vector(world_center)
    stroke = SimpleNamespace(area=area, targets=targets, painted=False,
                             mouse_pos=(500 + center.dot(right)*30, 500 + center.dot(up)*30))
    stroke.blocked_by_preview = lambda *args: addon.MESH_OT_sprotile_brush_paint.blocked_by_preview(stroke, *args)
    scene = bpy.context.scene
    scene.sprotile_use_uv_inset = False
    scene.sprotile_tile_size = 64
    scene.sprotile_brush_radius = 200
    try:
        addon.MESH_OT_sprotile_brush_paint.paint_at_mouse(stroke, bpy.context)
    finally:
        for name, value in originals.items():
            setattr(view_utils, name, value)
        addon.get_window_region, addon.get_region_3d = original_region, original_rv
    return stroke


def test_connected_base_color():
    mat = bpy.data.materials.new('WrongNodeOrder')
    mat.use_nodes = True
    unused = mat.node_tree.nodes.new('ShaderNodeTexImage')
    unused.image = bpy.data.images.new('Unused32', 32, 32)
    normal = mat.node_tree.nodes.new('ShaderNodeTexImage')
    normal.image = bpy.data.images.new('Normal64', 64, 64)
    atlas = mat.node_tree.nodes.new('ShaderNodeTexImage')
    atlas.image = bpy.data.images.new('Atlas256', 256, 256)
    shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    mat.node_tree.links.new(atlas.outputs['Color'], shader.inputs['Base Color'])
    mat.node_tree.links.new(normal.outputs['Color'], shader.inputs['Normal'])
    mat.node_tree.nodes.active = unused
    assert addon.image_from_material(mat) is atlas.image
    mat.node_tree.nodes.active = normal
    assert addon.image_from_material(mat) is atlas.image
    return 'Base Color atlas beats unused and Normal nodes, including active nodes.'


def test_nested_group_atlas():
    mat, image, original = material('GroupAtlas')
    tree = bpy.data.node_groups.new('AtlasShaderGroup', 'ShaderNodeTree')
    tree.interface.new_socket(name='Shader', in_out='OUTPUT', socket_type='NodeSocketShader')
    output = tree.nodes.new('NodeGroupOutput')
    shader = tree.nodes.new('ShaderNodeBsdfPrincipled')
    image_node = tree.nodes.new('ShaderNodeTexImage')
    image_node.image = image
    tree.links.new(image_node.outputs['Color'], shader.inputs['Base Color'])
    tree.links.new(shader.outputs['BSDF'], output.inputs['Shader'])
    group = mat.node_tree.nodes.new('ShaderNodeGroup')
    group.node_tree = tree
    material_output = next(n for n in mat.node_tree.nodes if n.type == 'OUTPUT_MATERIAL')
    mat.node_tree.links.new(group.outputs['Shader'], material_output.inputs['Surface'])
    original.image = bpy.data.images.new('UnusedOutsideGroup', 16, 16)
    assert addon.image_from_material(mat) is image
    return 'Atlas connected inside shader group resolves through its output.'


def test_group_input_atlas():
    mat, image, atlas = material('GroupInputAtlas')
    tree = bpy.data.node_groups.new('AtlasColorGroup', 'ShaderNodeTree')
    tree.interface.new_socket(name='Color', in_out='INPUT', socket_type='NodeSocketColor')
    tree.interface.new_socket(name='Shader', in_out='OUTPUT', socket_type='NodeSocketShader')
    inp = tree.nodes.new('NodeGroupInput')
    output = tree.nodes.new('NodeGroupOutput')
    shader = tree.nodes.new('ShaderNodeBsdfPrincipled')
    tree.links.new(inp.outputs['Color'], shader.inputs['Base Color'])
    tree.links.new(shader.outputs['BSDF'], output.inputs['Shader'])
    group = mat.node_tree.nodes.new('ShaderNodeGroup')
    group.node_tree = tree
    material_output = next(n for n in mat.node_tree.nodes if n.type == 'OUTPUT_MATERIAL')
    mat.node_tree.links.new(atlas.outputs['Color'], group.inputs['Color'])
    mat.node_tree.links.new(group.outputs['Shader'], material_output.inputs['Surface'])
    assert addon.image_from_material(mat) is image
    return 'Base Color image passed through a group input resolves.'


def test_unconnected_fallback():
    mat, image, _node = material('Unconnected', connected=False)
    assert addon.image_from_material(mat) is image
    return 'Legacy unconnected atlas materials still work.'


def test_material_slots_strict():
    clear_scene()
    mat, image, _node = material('OtherSlot')
    blank = bpy.data.materials.new('BlankSlot')
    blank.use_nodes = True
    obj = mesh_object('StrictSlots', [(0,0,0),(1,0,0),(0,1,0)], [(0,1,2)], blank)
    obj.data.materials.append(mat)
    assert addon.atlas_for_material_index(obj, 0) is None
    assert addon.atlas_for_material_index(obj, 1) is image
    assert addon.atlas_for_material_index(obj, 9) is None
    assert addon.find_atlas_image(obj, obj.data.polygons[0]) is None
    return 'Image-free and invalid face slots never borrow another slot atlas.'


def test_cube_backface():
    clear_scene()
    mat, _image, _node = material('CubeAtlas')
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.data.materials.append(mat)
    targets = edit_targets([cube])
    brush(targets)
    painted = painted_faces(targets[0])
    assert len(painted) == 1, [tuple(face.normal) for face in painted]
    assert painted[0].normal.z > .99
    return 'Top-down stroke paints cube top; all five occluded/edge-on faces retain UVs.'


def test_folded_visible_faces():
    clear_scene()
    mat, _image, _node = material('FoldedAtlas')
    obj = mesh_object('Folded', [(-1,-1,0),(1,-1,0),(-1,0,0),(1,0,0),(-1,1,.5),(1,1,.5)],
                      [(0,1,3,2),(2,3,5,4)], mat)
    targets = edit_targets([obj])
    brush(targets, world_center=(0,-.5,0), direction=(0,1,-1), up=(0,1,1))
    assert len(painted_faces(targets[0])) == 2
    return 'Two visible faces with different normals both paint through the bend.'


def test_second_mesh_occluder():
    clear_scene()
    mat, _image, _node = material('OccluderAtlas')
    base = mesh_object('Base', [(-2,-1,0),(0,-1,0),(2,-1,0),(-2,1,0),(0,1,0),(2,1,0)],
                       [(0,1,4,3),(1,2,5,4)], mat)
    blocker = mesh_object('Blocker', [(-.01,-1.01,1),(2.01,-1.01,1),(2.01,1.01,1),(-.01,1.01,1)],
                          [(0,1,2,3)], mat)
    targets = edit_targets([base, blocker])
    brush(targets, world_center=(-1,0,0))
    painted = painted_faces(targets[0])
    assert len(painted) == 1
    assert painted[0].calc_center_median().x < 0
    assert not painted_faces(targets[1])
    return 'An edited mesh blocks the candidate behind it during flood fill.'


def test_untextured_occluder():
    clear_scene()
    mat, _image, _node = material('TexturedBase')
    blank = bpy.data.materials.new('UntexturedBlocker')
    blank.use_nodes = True
    base = mesh_object('Base', [(-2,-1,0),(0,-1,0),(2,-1,0),(-2,1,0),(0,1,0),(2,1,0)],
                       [(0,1,4,3),(1,2,5,4)], mat)
    blocker = mesh_object('NoAtlasBlocker', [(-.01,-1.01,1),(2.01,-1.01,1),(2.01,1.01,1),(-.01,1.01,1)],
                          [(0,1,2,3)], blank)
    for obj in (base, blocker):
        obj.select_set(True)
    bpy.context.view_layer.objects.active = base
    bpy.ops.object.mode_set(mode='EDIT')
    targets = [addon.PaintTarget(base), addon.PaintTarget(blocker)]
    layer = targets[0].uv_layer
    for face in targets[0].bm.faces:
        for loop in face.loops:
            loop[layer].uv = (-5,-5)
    assert targets[1].bm.loops.layers.uv.active is None
    brush(targets, world_center=(-1,0,0))
    painted = painted_faces(targets[0])
    assert len(painted) == 1 and painted[0].calc_center_median().x < 0
    assert targets[1].bm.loops.layers.uv.active is None
    return 'Image-free edit mesh occludes painting and receives no UV layer.'


def test_oversized_brush_does_not_create_uv():
    clear_scene()
    mat, _image, _node = material('TooSmallAtlas', size=32)
    obj = mesh_object('SmallAtlasFace', [(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0)], [(0,1,2,3)], mat)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    target = addon.PaintTarget(obj)
    assert target.bm.loops.layers.uv.active is None
    stroke = brush([target])
    assert not stroke.painted
    assert target.bm.loops.layers.uv.active is None
    return '64px tile on 32px image is skipped before allocating UV data.'


def test_sidebar_guard():
    area = SimpleNamespace(x=100, y=80, width=1000, height=600, regions=[
        SimpleNamespace(type='WINDOW', x=100,y=80,width=1000,height=600),
        SimpleNamespace(type='UI', x=900,y=80,width=200,height=600),
        SimpleNamespace(type='TOOLS', x=100,y=80,width=40,height=600)])
    region = area.regions[0]
    stroke = SimpleNamespace(area=area)
    method = addon.MESH_OT_sprotile_brush_paint.blocked_by_preview
    assert method(stroke, bpy.context.scene, region, 900, 300)
    assert method(stroke, bpy.context.scene, region, 20, 300)
    assert not method(stroke, bpy.context.scene, region, 400, 300)
    return 'Overlapping N-panel and toolbar block paint with picker closed.'


run('connected Base Color atlas selection', test_connected_base_color)
run('shader-group internal atlas', test_nested_group_atlas)
run('shader-group input atlas', test_group_input_atlas)
run('legacy unconnected image fallback', test_unconnected_fallback)
run('strict material-slot atlas resolution', test_material_slots_strict)
run('brush rejects hidden cube back', test_cube_backface)
run('brush follows visible bent surface', test_folded_visible_faces)
run('other edit mesh occludes brush candidates', test_second_mesh_occluder)
run('untextured edit mesh occludes without UV mutation', test_untextured_occluder)
run('oversized brush tile does not create UV data', test_oversized_brush_does_not_create_uv)
run('sidebar and toolbar guard with picker closed', test_sidebar_guard)
report = {'blender': bpy.app.version_string, 'passed': sum(r['passed'] for r in RESULTS),
          'total': len(RESULTS), 'results': RESULTS}
(HERE / 'material_brush_results.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2))
if report['passed'] != report['total']:
    raise SystemExit(1)
