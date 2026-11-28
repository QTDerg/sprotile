"""Rendered proof that a path puts B in a band down the middle with A on both sides (shared and separate)."""
from pathlib import Path
import sys, json, traceback
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
W, H = 200, 100
results = []


def render(scene, name):
    path = t.HERE/f'path-{name}.png'
    scene.render.filepath = str(path); bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(str(path), check_existing=False)
    pixels = list(image.pixels); bpy.data.images.remove(image)
    return pixels


def column(pixels, x):
    """Share of pixels in column x (rows 10..90) that are green (B) rather than red (A)."""
    green = sum(pixels[(y*W + x)*4 + 1] > pixels[(y*W + x)*4] for y in range(10, 90))
    return green / 80


for mode in ('SHARED', 'SEPARATE'):
    for style in ('PLAIN', 'GRASS'):
        name = f'{mode}_{style}'
        try:
            obj, bm, atlas, mat = t.setup(); scene = bpy.context.scene
            scene.sprotile_blend_material_mode = mode; scene.sprotile_blend_settings_source = 'NEW'
            c = scene.sprotile_blend_defaults
            c.edge_style = style; c.path = True; c.path_width = .4; c.width = .06; c.position = .5
            c.direction = 'LEFT_RIGHT'; c.smooth = True; c.edge_height = .03; c.edge_frequency = 3
            t.select_faces(obj, [0, 1, 2, 3])          # the whole 2 x 1 strip is one patch
            assert addon.apply_texture_blend(bpy.context)
            data = bpy.data.cameras.new('Path proof'); camera = bpy.data.objects.new('Path proof', data)
            bpy.context.collection.objects.link(camera); camera.location = (1, .5, 5)
            data.type = 'ORTHO'; data.ortho_scale = 2; scene.camera = camera
            engines = bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items
            scene.render.engine = next(e.identifier for e in engines if e.identifier.startswith('BLENDER_EEVEE'))
            scene.render.resolution_x, scene.render.resolution_y = W, H
            scene.render.resolution_percentage = 100; scene.render.image_settings.file_format = 'PNG'
            scene.view_settings.view_transform = 'Standard'
            pixels = render(scene, name)
            # The patch is 200 px wide: the band is 60..140 px, fading over 12 px on each edge (54..66, 134..146).
            # Grass tufts 6 px tall cut into the band but never push B outwards.
            profile = {x: column(pixels, x) for x in (10, 40, 50, 75, 100, 125, 150, 160, 190)}
            assert all(profile[x] == 0 for x in (10, 40, 50, 150, 160, 190)), profile
            assert all(profile[x] == 1 for x in (75, 100, 125)), profile
            # Live edit: a wider path and a moved centre.
            scene.sprotile_blend_settings_source = 'ACTIVE'
            controls = addon.active_shared_patch(bpy.context) if mode == 'SHARED' else addon.active_blend_material(bpy.context).sprotile_blend_controls
            controls.path_width = .7; controls.position = .4
            moved = render(scene, name + '-wide')
            profile2 = {x: column(moved, x) for x in (30, 80, 130, 165, 190)}
            # Centre 80 px, 140 px wide: 10..150 px.
            assert all(profile2[x] == 1 for x in (30, 80, 130)), profile2
            assert profile2[165] == 0 and profile2[190] == 0, profile2
            # Turned off it becomes a straight blend again: A left, B right.
            controls.path = False; controls.width = .06
            straight = render(scene, name + '-off')
            assert column(straight, 20) == 0 and column(straight, 180) == 1
        except Exception:
            traceback.print_exc(); results.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        else:
            results.append(dict(name=name, passed=True, green_share_by_column=profile, wide=profile2)); print('PASS', name)
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
(t.HERE/'path_render_results.json').write_text(json.dumps(report, indent=2)); print(json.dumps(report, indent=2))
t.leave(); addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
