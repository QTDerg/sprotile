"""Reserved user data, cross-mode controls and UV-capacity display regressions."""
import json
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_shared_blend import addon, bpy, bmesh, setup, leave, mesh_state, uv_values, multiple_objects


class Layout:
    def __init__(self):
        self.props = []
        self.labels = []

    def row(self, **kwargs): return self
    def split(self, **kwargs): return self
    def column(self, **kwargs): return self
    def box(self): return self
    def panel(self, *args, **kwargs): return self, self
    def operator(self, *args, **kwargs): return SimpleNamespace()
    def menu(self, *args, **kwargs): pass
    def prop(self, owner, name, **kwargs): self.props.append((owner, name))
    def label(self, text='', **kwargs): self.labels.append(text)


def test_cross_mode_display():
    for first, second in (('SHARED', 'SEPARATE'), ('SEPARATE', 'SHARED')):
        obj, bm, atlas, mat = setup()
        bpy.context.scene.sprotile_blend_material_mode = first
        assert addon.apply_texture_blend(bpy.context)
        expected = addon.active_blend_settings(bpy.context)
        expected.position = .23
        bpy.context.scene.sprotile_blend_material_mode = second
        layout = Layout()
        addon.VIEW3D_PT_sprotile_blend.draw(SimpleNamespace(layout=layout), bpy.context)
        owner = next(owner for owner, name in layout.props if name == 'position')
        assert owner == expected, 'Panel displays different controls from Apply'


def test_reserved_user_data():
    for kind in ('factor', 'membership', 'history'):
        obj, bm, atlas, mat = setup()
        bpy.context.scene.sprotile_blend_material_mode = 'SEPARATE'
        if kind == 'factor':
            layer = bm.loops.layers.uv.new(addon.SHARED_FACTOR_UV)
            for face in bm.faces:
                for loop in face.loops:
                    loop[layer].uv = (.27, .81)
        else:
            name = addon.SHARED_PATCH_ID if kind == 'membership' else addon.BLEND_ORIGINAL_MATERIAL
            layer = bm.faces.layers.int.new(name)
            for face in bm.faces:
                face[layer] = 47
        before = mesh_state(obj)
        count = len(bpy.data.materials)
        try:
            addon.apply_texture_blend(bpy.context)
        except ValueError as error:
            assert 'Reserved' in str(error), str(error)
        else:
            raise AssertionError('Must reject user-owned reserved data: ' + kind)
        assert mesh_state(obj) == before and len(bpy.data.materials) == count
        if kind == 'factor':
            assert all(abs(uv[0]-.27)<1e-6 and abs(uv[1]-.81)<1e-6
                       for face in uv_values(bm, addon.SHARED_FACTOR_UV) for uv in face)
        else:
            assert all(face[layer] == 47 for face in bm.faces)


def test_capacity_readout():
    obj, bm, atlas, mat = setup()
    assert addon.blend_uv_usage(obj.data, True) == (1, 2)    # B and Factor; A goes into the render map
    assert addon.blend_uv_usage(obj.data, False) == (1, 1)   # B
    before = mesh_state(obj)
    layout = Layout()
    addon.VIEW3D_PT_sprotile_blend.draw(SimpleNamespace(layout=layout), bpy.context)
    assert any('UV maps: 1 of 8' in text and '+2' in text for text in layout.labels)
    assert mesh_state(obj) == before
    assert addon.apply_texture_blend(bpy.context)
    assert addon.blend_uv_usage(obj.data, True) == (3, 0)
    leave()
    assert addon.blend_uv_usage(obj.data, True) == (3, 0)


def test_capacity_multiedit_warning():
    first, second, atlas, mat = multiple_objects()
    bm = bmesh.from_edit_mesh(second.data)
    for i in range(6):
        bm.loops.layers.uv.new('Authored ' + str(i))
    layout = Layout()
    addon.VIEW3D_PT_sprotile_blend.draw(SimpleNamespace(layout=layout), bpy.context)
    assert any(second.data.name in text for text in layout.labels)
    assert any('Needs 1 more UV map' in text for text in layout.labels)


def test_capacity_empty_and_linked():
    obj, bm, atlas, mat = setup()
    leave()
    layout = Layout()
    context = SimpleNamespace(active_object=None, objects_in_mode=(), scene=bpy.context.scene)
    addon.VIEW3D_PT_sprotile_blend.draw(SimpleNamespace(layout=layout), context)
    assert 'Select a mesh to see its UV maps' in layout.labels
    for uv in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(uv)
    assert addon.blend_uv_usage(obj.data, True) == (0, 3)   # a render map for A, B and Factor
    assert len(obj.data.uv_layers) == 0
    other = bpy.data.objects.new('Linked instance', obj.data)
    bpy.context.collection.objects.link(other)
    other.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    layout = Layout()
    with patch.object(addon, 'edit_mesh_objects', return_value=[obj, other]):
        addon.VIEW3D_PT_sprotile_blend.draw(SimpleNamespace(layout=layout), bpy.context)
    assert sum(text.startswith('UV maps:') for text in layout.labels) == 1


def test_collapsed_options_skip_usage():
    setup()
    layout = Layout()
    layout.panel = lambda *args, **kwargs: (layout, None)
    with patch.object(addon, 'blend_uv_usage', side_effect=AssertionError('Collapsed panel must not query UVs')):
        addon.VIEW3D_PT_sprotile_blend.draw(SimpleNamespace(layout=layout), bpy.context)


results = []
for test in (test_cross_mode_display, test_reserved_user_data, test_capacity_readout,
             test_capacity_multiedit_warning, test_capacity_empty_and_linked,
             test_collapsed_options_skip_usage):
    try:
        test()
    except Exception:
        traceback.print_exc()
        results.append(dict(name=test.__name__, passed=False, traceback=traceback.format_exc()))
    else:
        results.append(dict(name=test.__name__, passed=True))
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
Path(__file__).with_name('blend_safety_ui_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
leave()
addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
