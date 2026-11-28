"""Use Blender's PNG importer, compare exact RGB keys and reopen the packed result."""
import hashlib
import json
import struct
import sys
import traceback
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_shared_blend as t

bpy, addon = t.bpy, t.addon
folder = t.HERE / 'logs/5.8.1'
folder.mkdir(parents=True, exist_ok=True)
source = folder / 'key-boundaries.png'


def write_png(path, pixels):
    def chunk(tag, data):
        return struct.pack('>I',len(data))+tag+data+struct.pack('>I',zlib.crc32(tag+data))
    path.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>2I5B',len(pixels),1,8,6,0,0,0))
                     +chunk(b'IDAT',zlib.compress(b'\x00'+b''.join(bytes(p) for p in pixels)))+chunk(b'IEND',b''))


samples = [(0,0,0,255),(1,0,0,255),(0,1,0,0),(0,0,1,128),(0,0,0,148),(185,99,48,255)]
expected = [(*p[:3],255 if any(p[:3]) else 0) for p in samples]


def pixels(image):
    data = list(image.pixels)
    return [tuple(round(v*255) for v in data[i:i+4]) for i in range(0,len(data),4)]


def load(mode=None):
    options = {'transparency':mode} if mode else {}
    assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(source),**options)=={'FINISHED'}
    return bpy.context.scene.sprotile_blend_b.image


def test_exact_key_and_default():
    t.setup()
    write_png(source,samples)
    checksum=hashlib.sha256(source.read_bytes()).digest()
    original=load()
    original_pixels=pixels(original)
    original_mode=original.alpha_mode
    keyed=load('BLACK')
    assert keyed!=original and keyed.packed_file
    assert pixels(keyed)==expected,(pixels(keyed),expected)
    assert load()==original and pixels(original)==original_pixels and original_mode==original.alpha_mode
    assert original_pixels==samples,original_pixels
    assert hashlib.sha256(source.read_bytes()).digest()==checksum


def test_reuse_and_source_revision():
    t.setup()
    write_png(source,samples)
    first=load('BLACK')
    count=len(bpy.data.images)
    assert load('BLACK')==first and len(bpy.data.images)==count
    write_png(source,[(5,6,7,255)]+samples[1:])
    second=load('BLACK')
    assert second!=first and pixels(second)[0]==(5,6,7,255)
    assert pixels(first)==expected


def test_packed_overlay_after_reload():
    obj,bm,atlas,mat=t.setup()
    write_png(source,samples)
    image=load('BLACK');atlas.pack()
    assert addon.apply_texture_blend(bpy.context)
    name=obj.name
    path=folder/'black-key-roundtrip.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path))
    obj=bpy.data.objects[name]
    t.select_faces(obj,[0,1])
    recipe=addon.read_blend_recipe(bpy.context)
    restored=recipe['b']['image']
    assert restored.packed_file and pixels(restored)==expected,(restored.name,pixels(restored))
    assert load('BLACK')==restored


def test_bad_source_keeps_b():
    t.setup()
    write_png(source,samples);before=load('BLACK')
    bad=folder/'bad.png';bad.write_bytes(b'bad png')
    count=len(bpy.data.images)
    assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(bad),transparency='BLACK')=={'CANCELLED'}
    assert len(bpy.data.images)==count and bpy.context.scene.sprotile_blend_b.image==before


results=[]
for test in (test_exact_key_and_default,test_reuse_and_source_revision,test_packed_overlay_after_reload,test_bad_source_keeps_b):
    try:test()
    except Exception:results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'black_key_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)
