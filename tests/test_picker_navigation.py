"""Regression coverage for cursor anchoring and device-specific atlas navigation."""
import importlib.util
import json
import math
from pathlib import Path
import sys
from types import MethodType, SimpleNamespace
import traceback
from unittest.mock import patch

import bpy

here=Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprotile_loader
addon = sprotile_loader.load('navigation_tests')
addon.register()
scene=bpy.context.scene
scene.sprotile_preview_left=50
scene.sprotile_preview_width=400
region=SimpleNamespace(width=1000,height=600)
cls=addon.MESH_OT_sprotile_preview_helper


def preview(w=64,h=512):
    p=SimpleNamespace(zoom=1.,offset_x=0.,offset_y=0.,atlas_width=w,atlas_height=h)
    p.atlas_rect=MethodType(cls.atlas_rect,p);p.zoom_at=MethodType(cls.zoom_at,p)
    return p


def zoom_at_pointer():
    p=preview()
    p.zoom,p.offset_x,p.offset_y=2.6,11.,-15.
    x,y,w,h=p.atlas_rect(scene,region)
    px,py=x+.38*w,y+.62*h
    p.zoom_at(scene,region,px,py,1.15)
    x,y,w,h=p.atlas_rect(scene,region)
    assert math.isclose(x+.38*w,px) and math.isclose(y+.62*h,py)
    p.zoom_at(scene,region,px,py,1/1.15)
    assert abs(p.offset_x-11)<1e-8 and abs(p.offset_y+15)<1e-8


def gutters():
    for dims,anchor in [((64,512),(60,300)),((64,512),(430,300)),((512,64),(250,10)),((512,64),(250,560))]:
        p=preview(*dims)
        left,width,top=addon.preview_panel_rect(scene,region)
        for _ in range(40):
            p.zoom_at(scene,region,*anchor,1.15)
            x,y,w,h=p.atlas_rect(scene,region)
            assert x+w>left and x<left+width and y+h>0 and y<top,(dims,anchor,x,y,w,h)


def limits():
    p=preview()
    for factor,bound in ((200,100.),(.00001,.1)):
        p.zoom_at(scene,region,248,220,factor)
        state=(p.zoom,p.offset_x,p.offset_y)
        assert p.zoom==bound
        p.zoom_at(scene,region,243,240,factor)
        assert state==(p.zoom,p.offset_x,p.offset_y)


def gestures():
    for invert in (False,True):
        with patch.object(addon,'zoom_direction_preferences',return_value=(invert,invert)):
            for kind,ctrl in [('WHEELUPMOUSE',False),('TRACKPADZOOM',False),('TRACKPADPAN',True),('TRACKPADPAN',False)]:
                p=preview()
                e=SimpleNamespace(type=kind,ctrl=ctrl,mouse_x=250,mouse_prev_x=250,mouse_y=230,mouse_prev_y=240)
                cls.view_gesture(p,scene,region,e,250,230)
                if kind=='TRACKPADPAN' and not ctrl:
                    assert (p.zoom,p.offset_x,p.offset_y)==(1.,0.,-10.)
                else:
                    assert (p.zoom<1 if invert else p.zoom>1),(kind,ctrl,invert,p.zoom)


def move_picker_between_viewports():
    start = addon.MESH_OT_sprotile_preview_start
    first, second = object(), object()
    image = bpy.data.images.new('Picker transfer', 64, 64)
    old, new = preview(), preview()
    old.area, new.area = first, second
    addon.set_preview_image(old, scene, image)
    old.zoom, old.offset_x, old.offset_y = 3., 37., -12.
    old.panel_drag = object()
    helper = SimpleNamespace(report=lambda *args: None)

    def invoke(_mode):
        assert old.stop_requested and old.panel_drag is None
        assert addon._preview_operator is None
        addon.set_preview_image(new, scene, image)
        addon._preview_operator = new
        return {'RUNNING_MODAL'}

    try:
        addon._preview_operator = old
        # Background Blender has no interactive modal event loop.
        ops = SimpleNamespace(mesh=SimpleNamespace(sprotile_preview_helper=invoke))
        with patch.object(sys.modules[cls.__module__], 'bpy', SimpleNamespace(ops=ops)):
            assert start.execute(helper, SimpleNamespace(area=second)) == {'FINISHED'}
        cls.finish(old)
        assert addon._preview_operator is new
        assert (new.zoom, new.offset_x, new.offset_y) == (3., 37., -12.)
        assert start.execute(helper, SimpleNamespace(area=second)) == {'CANCELLED'}
        assert addon.MESH_OT_sprotile_preview_stop.execute(helper, None) == {'FINISHED'}
        assert new.stop_requested and addon._preview_operator is None
    finally:
        addon._preview_operator = None
        bpy.data.images.remove(image)


results=[]
for check in (zoom_at_pointer,gutters,limits,gestures,move_picker_between_viewports):
    try:
        check()
        results.append(dict(name=check.__name__,passed=True))
    except Exception:
        results.append(dict(name=check.__name__,passed=False,traceback=traceback.format_exc()))
(here/'picker_navigation_results.json').write_text(json.dumps(results,indent=2))
assert all(r['passed'] for r in results),results
