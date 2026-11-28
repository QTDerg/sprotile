"""Rendered proof of Tiles: Per Face. Tile A is a red ramp and tile B a blue ramp across the tile, and the blend fades
A into B across four faces. Red + blue then reads the ramp position on the tile, so Per Face shows the ramp
restarting on every face while Stretch shows one ramp over the whole strip."""
from pathlib import Path
import sys, json, traceback
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t
import test_tiles_per_face as tf
addon, bpy, bmesh = t.addon, t.bpy, t.bmesh
W, H = 400, 100
results = []


def ramp_atlas():
    image = bpy.data.images.new('Ramp tiles', width=256, height=64)
    image.colorspace_settings.name = 'Non-Color'
    pixels = np.full((64, 256, 4), .05, np.float32); pixels[..., 3] = 1
    ramp = (np.arange(64) + .5) / 64
    pixels[:, :64, 0] = ramp            # tile 0: red ramp
    pixels[:, 64:128, 2] = ramp         # tile 1: blue ramp
    image.pixels.foreach_set(pixels.ravel())
    return image


def render(scene, name):
    path = t.HERE/f'tiles-{name}.png'
    scene.render.filepath = str(path); bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(str(path), check_existing=False)
    pixels = np.empty(W*H*4, np.float32); image.pixels.foreach_get(pixels); bpy.data.images.remove(image)
    return pixels.reshape(H, W, 4)


def ramp_at(pixels, fraction):
    """The tile position sampled at this fraction of the strip's width (red + blue - the 0.05 floor)."""
    x = int(fraction * W)
    column = pixels[20:80, x]
    return float(np.median(column[:, 0] + column[:, 2]) - .05)


for mode in ('SHARED', 'SEPARATE'):
    for style in ('PLAIN', 'PATH'):
        name = f'{mode}_{style}'
        try:
            old, _bm, _atlas, _mat = t.setup(); t.leave(); bpy.data.objects.remove(old)
            atlas = ramp_atlas()
            mat = t.material(atlas)
            obj = tf.strip(mat, count=4, rows=1, name='Ramp strip')
            scene = bpy.context.scene
            scene.sprotile_patch_projection = 'SURFACE'; scene.sprotile_patch_fit = 'FILL'
            if style == 'PATH':   # a path running along the strip still shows the repeat inside the band
                tf.apply(obj, atlas, tiles='FACE', path=True, direction='BOTTOM_TOP', width=.02, mode=mode)
            else:
                tf.apply(obj, atlas, tiles='FACE', direction='LEFT_RIGHT', width=1., mode=mode)
            data = bpy.data.cameras.new('Tiles proof'); camera = bpy.data.objects.new('Tiles proof', data)
            bpy.context.collection.objects.link(camera); camera.location = (4, 1, 5)
            data.type = 'ORTHO'; data.ortho_scale = 8; scene.camera = camera
            engines = bpy.types.RenderSettings.bl_rna.properties['engine'].enum_items
            scene.render.engine = next(e.identifier for e in engines if e.identifier.startswith('BLENDER_EEVEE'))
            scene.render.resolution_x, scene.render.resolution_y = W, H
            scene.render.resolution_percentage = 100; scene.render.image_settings.file_format = 'PNG'
            scene.view_settings.view_transform = 'Raw'
            per_face = render(scene, name + '-face')
            starts = [ramp_at(per_face, (k + .25) / 4) for k in range(4)]
            ends = [ramp_at(per_face, (k + .75) / 4) for k in range(4)]
            assert all(abs(v - .25) < .04 for v in starts) and all(abs(v - .75) < .04 for v in ends), (starts, ends)
            if mode == 'SHARED':
                addon.active_shared_patch(bpy.context).tiles = 'PATCH'
            else:   # Separate Material changes layout by applying again
                tf.apply(obj, atlas, tiles='PATCH', path=style == 'PATH', direction='BOTTOM_TOP' if style == 'PATH' else 'LEFT_RIGHT',
                         width=.02 if style == 'PATH' else 1., mode=mode)
            stretched = render(scene, name + '-stretch')
            values = [ramp_at(stretched, (k + .25) / 4) for k in range(4)]
            assert all(abs(v - (k + .25) / 4) < .04 for k, v in enumerate(values)), values
        except Exception:
            traceback.print_exc(); results.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        else:
            results.append(dict(name=name, passed=True, per_face_quarter=starts, per_face_three_quarter=ends, stretch_quarter=values))
            print('PASS', name)
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
(t.HERE/'tiles_render_results.json').write_text(json.dumps(report, indent=2)); print(json.dumps(report, indent=2))
t.leave(); addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
