"""A second copy of Sprotile, or the old UV Mapping panel, must not hijack this one."""
import importlib.util
import json
from pathlib import Path
import sys
import traceback

import bpy

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import sprotile_loader  # noqa: E402
SOURCE = sprotile_loader.PACKAGE


def load(name):
    return sprotile_loader.load(name)


def owner(class_name):
    cls = getattr(bpy.types, class_name, None)
    return getattr(cls, '__module__', None)


def belongs(module_name, copy):
    """Sprotile's classes live in the package's modules, so a copy owns its name and every name below it."""
    return module_name == copy.__name__ or (module_name or '').startswith(copy.__name__ + '.')


first = load('sprotile_guard_first')
second = load('sprotile_guard_second')


def test_panel_has_sprotile_id():
    first.register()
    try:
        assert belongs(owner('VIEW3D_PT_sprotile_main'), first)
        assert getattr(bpy.types, first.LEGACY_PANEL_ID, None) is None
    finally:
        first.unregister()


def test_second_copy_is_refused_without_side_effects():
    first.register()
    try:
        before = {name: owner(name) for name in ('VIEW3D_PT_sprotile_main', 'MESH_OT_sprotile_map_selected',
                                                 'VIEW3D_PT_sprotile_blend', 'VIEW3D_PT_sprotile_presets')}
        keymaps = len(first.addon_keymaps)
        try:
            second.register()
        except second.SprotileAlreadyLoaded as error:
            text = str(error)
            assert first.__name__ in text and str(SOURCE) in text and 'Preferences > Add-ons' in text
        else:
            raise AssertionError('second copy registered')
        after = {name: owner(name) for name in before}
        assert after == before and all(belongs(value, first) for value in after.values()), after
        assert second.addon_keymaps == [] and len(first.addon_keymaps) == keymaps
        assert hasattr(bpy.types.Scene, 'sprotile_tile_size')
    finally:
        first.unregister()
    # Once the first copy is gone the second one starts normally.
    second.register()
    try:
        assert belongs(owner('MESH_OT_sprotile_map_selected'), second)
    finally:
        second.unregister()


def test_reload_same_copy():
    for _ in range(2):
        first.register()
        assert belongs(owner('VIEW3D_PT_sprotile_main'), first)
        first.unregister()
    assert owner('VIEW3D_PT_sprotile_main') is None
    assert not hasattr(bpy.types.Scene, 'sprotile_tile_size')



def test_reload_after_edit():
    """Blender reloads only __init__.py when a changed add-on is enabled again (or on Reload Scripts):
    every module must then come from the files as they are now, not from the copy loaded before."""
    import importlib
    import shutil
    import tempfile
    name = 'sprotile_guard_edited'
    # Imported from a folder on sys.path, as Blender imports an add-on, so importlib.reload can find it again.
    folder = Path(tempfile.mkdtemp(prefix='sprotile_reload_')) / name
    shutil.copytree(SOURCE, folder, ignore=shutil.ignore_patterns('__pycache__'))
    sys.path.insert(0, str(folder.parent))
    package = importlib.import_module(name)
    try:
        package.register()
        package.unregister()
        old_panel = sys.modules[name + '.panel'].VIEW3D_PT_sprotile_main
        core = folder / 'core.py'
        text = core.read_text(encoding='utf-8')
        assert 'RECENT_TILE_LIMIT = 32' in text
        core.write_text(text.replace('RECENT_TILE_LIMIT = 32', 'RECENT_TILE_LIMIT = 33'), encoding='utf-8')
        importlib.reload(package)
        assert sys.modules[name + '.core'].RECENT_TILE_LIMIT == 33, 'core.py was not reloaded'
        assert package.state is sys.modules[name + '.state']
        package.register()
        try:
            panel = bpy.types.VIEW3D_PT_sprotile_main
            assert panel is sys.modules[name + '.panel'].VIEW3D_PT_sprotile_main and panel is not old_panel
            assert belongs(panel.__module__, package)
        finally:
            package.unregister()
        assert owner('VIEW3D_PT_sprotile_main') is None
    finally:
        for module in [m for m in sys.modules if m == name or m.startswith(name + '.')]:
            sys.modules.pop(module, None)
        sys.path.remove(str(folder.parent))
        shutil.rmtree(folder.parent, ignore_errors=True)

def test_old_uv_mapping_panel_is_reported():
    legacy_module = type(sys)('old_uv_mapping')
    legacy_module.__file__ = str(here / 'old_uv_mapping' / '__init__.py')
    sys.modules['old_uv_mapping'] = legacy_module
    legacy = type('VIEW3D_PT_atlas_mapper_panel', (bpy.types.Panel,), dict(
        __module__='old_uv_mapping', bl_idname='VIEW3D_PT_atlas_mapper', bl_label='Atlas UV Mapper',
        bl_space_type='VIEW_3D', bl_region_type='UI', bl_category='UV Mapping',
        draw=lambda self, context: None))
    bpy.utils.register_class(legacy)
    try:
        first.register()
        try:
            assert first._legacy_notice == legacy_module.__file__
            assert belongs(owner('VIEW3D_PT_sprotile_main'), first)
            assert owner('VIEW3D_PT_atlas_mapper') == 'old_uv_mapping'
        finally:
            first.unregister()
    finally:
        bpy.utils.unregister_class(legacy)
    first.register()
    try:
        assert first._legacy_notice is None
    finally:
        first.unregister()


def test_stale_settings_without_classes_are_refused():
    bpy.types.Scene.sprotile_tile_size = bpy.props.IntProperty(default=64)
    try:
        try:
            first.register()
        except first.SprotileAlreadyLoaded as error:
            assert 'unknown module' in str(error)
        else:
            first.unregister()
            raise AssertionError('registered over stale settings')
        assert owner('VIEW3D_PT_sprotile_main') is None
    finally:
        del bpy.types.Scene.sprotile_tile_size


results = []
for check in (test_panel_has_sprotile_id, test_second_copy_is_refused_without_side_effects,
              test_reload_same_copy, test_reload_after_edit, test_old_uv_mapping_panel_is_reported,
              test_stale_settings_without_classes_are_refused):
    try:
        check()
        results.append(dict(name=check.__name__, passed=True))
    except Exception:
        results.append(dict(name=check.__name__, passed=False, traceback=traceback.format_exc()))
(here / 'load_guard_results.json').write_text(json.dumps(results, indent=2))
print(json.dumps(results, indent=2))
assert all(r['passed'] for r in results), results
