"""Install the release ZIP as an Extension in an isolated Blender profile and check it works.

Run by run_quality_suite.py --package with BLENDER_USER_RESOURCES pointing at an empty folder.
Writes dist/release-check.json in the working copy.
"""
from pathlib import Path
import addon_utils
import bpy
import hashlib
import json
import os
import tomllib
import traceback
import zipfile
from bl_pkg.bl_extension_utils import pkg_is_legacy_addon, pkg_manifest_dict_from_archive_or_error
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sprotile_loader import source_files, source_hash  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
validation = json.loads((ROOT/'validation.json').read_text())
version = validation['version']
archive = Path(os.environ.get('SPROTILE_PACKAGE', str(ROOT/f'dist/Sprotile-{version}.zip')))
sources = {path.name: path.read_bytes() for path in source_files(ROOT/'sprotile')}
sources['assets/practice-atlas.png'] = (ROOT/'sprotile/assets/practice-atlas.png').read_bytes()
sources['assets/guide.html'] = (ROOT/'sprotile/assets/guide.html').read_bytes()
manifest_path = ROOT/'sprotile'/'blender_manifest.toml'
manifest = tomllib.loads(manifest_path.read_text(encoding='utf-8'))
MODULE = 'bl_ext.user_default.sprotile'
results = []


class ProfileIsolationError(ValueError):
    """An installer destination does not belong to this test profile."""


def require_path(actual, expected):
    if not actual or Path(actual).resolve() != expected:
        raise ProfileIsolationError(f'Blender install destination {actual!r} is outside or differs from {str(expected)!r}')


def extension_destination():
    folder = profile/'extensions'/'user_default'
    repos = bpy.context.preferences.extensions.repos
    matches = [(index, repo) for index, repo in enumerate(repos) if repo.module == 'user_default']
    if len(matches) != 1:
        raise ProfileIsolationError('Expected a single isolated user_default Extensions repository')
    index, repo = matches[0]
    require_path(repo.directory, folder)
    require_path(bpy.utils.user_resource('EXTENSIONS', path='user_default'), folder)
    require_path(folder/'sprotile', folder/'sprotile')
    return index, folder/'sprotile'


def legacy_destination():
    folder = profile/'scripts'/'addons'
    require_path(bpy.utils.user_resource('SCRIPTS', path='addons'), folder)
    require_path(folder/'sprotile.py', folder/'sprotile.py')
    require_path(folder/'sprotile', folder/'sprotile')
    return folder/'sprotile.py'


def install_extension(path):
    extension_destination()
    return bpy.ops.extensions.package_install_files(filepath=str(path), repo='user_default', enable_on_install=True)


def uninstall_extension():
    index, _ = extension_destination()
    return bpy.ops.extensions.package_uninstall(repo_index=index, pkg_id='sprotile')


def require_legacy_module(expected):
    matches = [module.__file__ for module in addon_utils.modules() if module.__name__ == 'sprotile']
    if len(matches) != 1:
        raise ProfileIsolationError('Expected a single installed legacy Sprotile module')
    require_path(matches[0], expected)


def remove_legacy():
    require_legacy_module(legacy_destination())
    # Blender's Preferences operator redraws its area even in the background.
    area = bpy.context.window.screen.areas[0]
    with bpy.context.temp_override(area=area):
        return bpy.ops.preferences.addon_remove(module='sprotile')


def check(name):
    def wrap(fn):
        try:
            fn()
            results.append(dict(name=name, passed=True))
        except ProfileIsolationError:
            raise
        except Exception:
            results.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        return fn
    return wrap


# A failed isolation preflight must abort the whole script before any mutation.
profile = Path(os.environ['BLENDER_USER_RESOURCES']).resolve(strict=True)
extension_destination()
legacy_destination()


@check('validated source hash')
def _():
    assert validation['all_passed'] and validation['source_sha256'] == source_hash(ROOT/'sprotile')


@check('ZIP integrity and contents')
def _():
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert set(z.namelist()) == {'blender_manifest.toml', 'LICENSE', f'Sprotile-{version}-Notes.txt'} | set(sources), \
            z.namelist()
        assert all(z.read(name) == data for name, data in sources.items())
        assert tomllib.loads(z.read('blender_manifest.toml').decode()) == manifest


@check('Blender reads it as a valid Extension')
def _():
    assert not pkg_is_legacy_addon(str(archive)), 'Blender would treat the ZIP as a legacy add-on'
    data = pkg_manifest_dict_from_archive_or_error(str(archive))
    assert isinstance(data, dict), data
    assert data['id'] == 'sprotile' and data['version'] == version
    assert tuple(map(int, data['blender_version_min'].split('.'))) <= bpy.app.version


@check('isolated installation')
def _():
    assert install_extension(archive) == {'FINISHED'}
    _, folder = extension_destination()
    installed = folder/'__init__.py'
    assert installed.exists(), installed
    require_path(installed, folder/'__init__.py')
    assert all((installed.parent/name).read_bytes() == data for name, data in sources.items())


@check('registration and feature controls')
def _():
    assert addon_utils.check(MODULE)[1], 'not enabled after install'
    import sys
    module = sys.modules[MODULE]
    # Blender takes an Extension's version from its manifest and drops bl_info.
    assert addon_utils.module_bl_info(module)['version'] == tuple(map(int, version.split('.')))
    scene = bpy.context.scene
    assert hasattr(scene.sprotile_blend_defaults, 'angle')
    assert hasattr(scene.sprotile_blend_defaults, 'edge_style')
    assert {'SNOW', 'OVERLAY'} <= {item[0] for item in sys.modules[MODULE + '.blend_settings'].EDGE_STYLES}
    assert hasattr(scene.sprotile_blend_defaults, 'opacity')
    assert hasattr(scene.sprotile_blend_defaults, 'feather_percent')
    assert bpy.ops.mesh.sprotile_load_overlay_image.get_rna_type().properties['transparency'].default == 'ALPHA'
    assert hasattr(scene, 'sprotile_blend_presets') and hasattr(scene, 'sprotile_rectangle_corner_mode')
    for panel in ('VIEW3D_PT_sprotile_main', 'VIEW3D_PT_sprotile_blend', 'VIEW3D_PT_sprotile_presets'):
        assert getattr(bpy.types, panel).__module__.startswith(MODULE + '.'), panel
    assert getattr(bpy.types, 'VIEW3D_PT_atlas_mapper', None) is None
    assert not hasattr(bpy.types, 'SCREEN_OT_sprotile_workspace')
    assert bpy.ops.wm.sprotile_documentation.get_rna_type().name == 'Search Sprotile Help'


@check('disable and uninstall leave nothing behind')
def _():
    addon_utils.disable(MODULE, default_set=True)
    assert not hasattr(bpy.types, 'VIEW3D_PT_sprotile_main')
    assert not hasattr(bpy.types.Scene, 'sprotile_tile_size')
    assert uninstall_extension() == {'FINISHED'}
    _, folder = extension_destination()
    assert not folder.exists()



PREVIOUS = os.environ.get('SPROTILE_PREVIOUS_PACKAGE')


@check('updates the previous release in place')
def _():
    import sys
    if not PREVIOUS:
        raise AssertionError('SPROTILE_PREVIOUS_PACKAGE (the rollback release ZIP) was not supplied')
    assert install_extension(PREVIOUS) == {'FINISHED'}
    assert addon_utils.check(MODULE)[1], 'the previous release did not start'
    old_version = addon_utils.module_bl_info(sys.modules[MODULE])['version']
    assert old_version < tuple(map(int, version.split('.'))), old_version
    scene = bpy.context.scene
    scene.sprotile_tile_size = 32
    # Installing over an enabled copy, in the same session, as a user updating does.
    assert install_extension(archive) == {'FINISHED'}
    assert addon_utils.check(MODULE)[1], 'not enabled after the update'
    assert addon_utils.module_bl_info(sys.modules[MODULE])['version'] == tuple(map(int, version.split('.')))
    _, folder = extension_destination()
    left = {path.relative_to(folder).as_posix() for path in folder.rglob('*')
            if path.is_file() and '__pycache__' not in path.parts}
    assert left == {'blender_manifest.toml', 'LICENSE', f'Sprotile-{version}-Notes.txt'} | set(sources), left
    # Every class comes from the new modules, and the scene keeps its setting.
    assert bpy.types.VIEW3D_PT_sprotile_main.__module__ == MODULE + '.panel'
    assert bpy.types.VIEW3D_PT_sprotile_main is sys.modules[MODULE + '.panel'].VIEW3D_PT_sprotile_main
    assert not hasattr(bpy.types, 'SCREEN_OT_sprotile_workspace')
    assert scene.sprotile_tile_size == 32
    addon_utils.disable(MODULE, default_set=True)
    assert uninstall_extension() == {'FINISHED'}
    assert not folder.exists()

LEGACY = os.environ.get('SPROTILE_LEGACY_PACKAGE')
UPSTREAM = os.environ.get('SPROTILE_UPSTREAM_LEGACY')


def check_legacy_upgrade(old_copy, expected_version, *, remove_first=False):
    import sys
    assert old_copy, 'the legacy add-on fixture was not supplied'
    destination = legacy_destination()
    assert bpy.ops.preferences.addon_install(filepath=old_copy, overwrite=True) == {'FINISHED'}
    require_legacy_module(destination)
    assert addon_utils.enable('sprotile', default_set=True) is not None
    require_path(sys.modules['sprotile'].__file__, destination)
    if expected_version is not None:
        assert addon_utils.module_bl_info(sys.modules['sprotile'])['version'] == expected_version
    assert bpy.types.MESH_OT_sprotile_map_selected.__module__ == 'sprotile'
    # Blender's installer shows the guard's message as an error report.
    try:
        install_extension(archive)
    except RuntimeError as error:
        assert 'another copy is already loaded' in str(error) and 'Preferences > Add-ons' in str(error)
    else:
        raise AssertionError('the installer did not report the clash')
    # The new copy refuses to start and leaves the old one working.
    assert not addon_utils.check(MODULE)[1]
    assert bpy.types.MESH_OT_sprotile_map_selected.__module__ == 'sprotile'
    assert hasattr(bpy.context.scene, 'sprotile_tile_size')
    addon_utils.disable('sprotile', default_set=True)
    if remove_first:
        assert remove_legacy() == {'FINISHED'}
        assert not any(module.__name__ == 'sprotile' for module in addon_utils.modules(refresh=True))
        assert uninstall_extension() == {'FINISHED'}
        assert install_extension(archive) == {'FINISHED'}
    else:
        assert addon_utils.enable(MODULE, default_set=True) is not None
        assert remove_legacy() == {'FINISHED'}
    assert bpy.types.VIEW3D_PT_sprotile_main.__module__.startswith(MODULE + '.')
    addon_utils.disable(MODULE, default_set=True)
    assert uninstall_extension() == {'FINISHED'}
    sys.modules.pop('sprotile', None)


@check('an old experimental copy still enabled is reported, not overridden')
def _():
    check_legacy_upgrade(LEGACY, None)


@check('original upstream 5.3 is preserved until removed, then the Extension installs cleanly')
def _():
    check_legacy_upgrade(UPSTREAM, (5, 3), remove_first=True)


@check('the GitHub source ZIP installs and enables the Extension')
def _():
    source_archive = profile/'source.zip'
    # GitHub wraps the checkout in one directory such as sprotile-6.3.4/.
    checkout = f'sprotile-{version}'
    with zipfile.ZipFile(source_archive, 'w') as z:
        z.writestr(f'{checkout}/README.md', '# Sprotile')
        z.write(manifest_path, f'{checkout}/sprotile/{manifest_path.name}')
        for name, data in sources.items():
            z.writestr(f'{checkout}/sprotile/{name}', data)
    assert install_extension(source_archive) == {'FINISHED'}
    assert addon_utils.check(MODULE)[1], 'not enabled after installing the source ZIP'
    _, folder = extension_destination()
    require_path(sys.modules[MODULE].__file__, folder/'__init__.py')
    assert (folder/'assets'/'practice-atlas.png').is_file()
    assert (folder/'assets'/'guide.html').read_bytes() == sources['assets/guide.html']
    assert uninstall_extension() == {'FINISHED'}


report = dict(blender=bpy.app.version_string, zip=archive.name,
              zip_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
              passed=sum(r['passed'] for r in results), total=len(results), checks=results)
out = ROOT/'dist'/'release-check.json'
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
assert report['passed'] == report['total'], results
