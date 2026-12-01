"""Overlay browser: scanning an atlas for overlay cells, filtering them, and Use as B."""
import json
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sprotile_loader
addon = sprotile_loader.load('sprotile_overlay_browser_tests')
addon.register()
results = []
CELL, SIZE = 64, 256


def run(name, function):
    try:
        function()
    except Exception:
        results.append(dict(name=name, passed=False, traceback=traceback.format_exc()))
        traceback.print_exc()
    else:
        results.append(dict(name=name, passed=True))


def atlas():
    """4 x 4 cells: opaque grey everywhere, except a green fringe at (col 1, row 0 from the top) and a white
    snow cell at (col 2, row 3), both half transparent."""
    import numpy as np
    pixels = np.ones((SIZE, SIZE, 4), dtype=np.float32)
    pixels[..., :3] = .4
    def cell(col, row, rgb):   # row 0 is the top row; Blender's pixel rows start at the bottom
        y = SIZE - (row + 1) * CELL
        block = pixels[y:y + CELL, col * CELL:(col + 1) * CELL]
        block[..., :3] = rgb
        block[:, :CELL // 2, 3] = 0.
    cell(1, 0, (.1, .7, .1))
    cell(2, 3, (1., 1., 1.))
    image = bpy.data.images.new('Overlay browser atlas', SIZE, SIZE, alpha=True)
    image.pixels.foreach_set(pixels.ravel())
    return image


def setup():
    scene = bpy.context.scene
    scene.sprotile_tile_size, scene.sprotile_tile_mode = CELL, 'FULL'
    image = atlas()
    scene.sprotile_blend_a.image = image
    scene.sprotile_overlay_source = 'ATLAS'
    scene.sprotile_overlay_kind = 'ALL'
    return scene, image


def test_scan_finds_two():
    scene, image = setup()
    cells = addon.scan_overlay_cells(image, CELL, force=True)
    assert [(c, r, k) for c, r, k, _ in cells] == [(1, 0, 'grass'), (2, 3, 'snow')], cells
    assert len(addon.overlay_cells(image)) == 2
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert len(scene.sprotile_overlay_cells) == 2


def test_filter_by_kind():
    scene, image = setup()
    assert [k for _, _, k, _ in addon.overlay_cells(image, 'grass')] == ['grass']
    assert len(addon.overlay_cells(image, 'snow')) == 1
    assert addon.overlay_cells(image, 'extra') == []
    assert len(addon.overlay_cells(image, 'ALL')) == 2


def test_use_as_b():
    scene, image = setup()
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    scene.sprotile_overlay_index = 1
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
    b = scene.sprotile_blend_b
    assert b.image == image and (b.col, b.row) == (2, 3)
    assert (b.width_px, b.height_px) == (CELL, CELL) and (b.atlas_width, b.atlas_height) == (SIZE, SIZE)
    assert not b.is_sampled and tuple(b.sample_uv) == (1, 0, 0, 0, 1, 0)
    assert (b.rotation, b.flip_u, b.flip_v) == (0, False, False)
    assert scene.sprotile_blend_defaults.edge_style == 'OVERLAY'
    assert scene.sprotile_blend_defaults.tiles == 'FACE'
    assert addon.validated_blend_tile(b)['col'] == 2


def test_empty_selection_refused():
    scene, image = setup()
    scene.sprotile_overlay_cells.clear()
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}


def test_partial_cells_match_picker():
    import numpy as np
    scene, _ = setup()
    width, height = 2 * CELL + 5, CELL + 9
    pixels = np.ones((height, width, 4), dtype=np.float32)
    pixels[-1, :CELL, 3] = 0.  # top of the complete first cell
    pixels[:9, CELL:2 * CELL, 3] = 0.  # below the complete second cell
    pixels[:, -1, 3] = 0.  # incomplete column on the right
    image = bpy.data.images.new('Padded atlas', width, height, alpha=True)
    image.pixels.foreach_set(pixels.ravel())
    scene.sprotile_blend_a.image = image
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert [(c.col, c.row) for c in scene.sprotile_overlay_cells] == [(0, 0)]
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
    assert addon.validated_blend_tile(scene.sprotile_blend_b)['image'] == image


def test_use_only_with_scanned_grid():
    scene, original = setup()
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
    replacement = atlas()
    scene.sprotile_blend_a.image = replacement
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
    scene.sprotile_blend_a.image = original
    scene.sprotile_tile_size = CELL // 2
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
    assert scene.sprotile_blend_b.image == original and scene.sprotile_blend_b.width_px == CELL
    scene.sprotile_tile_size = CELL
    original.scale(SIZE * 2, SIZE)
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
    scene.sprotile_blend_a.image = replacement
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
    assert scene.sprotile_blend_b.image == replacement


def test_filter_selection():
    scene, image = setup()
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    scene.sprotile_overlay_kind = 'snow'
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
    assert (scene.sprotile_blend_b.col, scene.sprotile_blend_b.row) == (2, 3)
    scene.sprotile_overlay_kind = 'extra'
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
    scene.sprotile_overlay_kind = 'snow'
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert scene.sprotile_overlay_cells[scene.sprotile_overlay_index].kind == 'snow'


def test_explicit_rescan_after_reload():
    import numpy as np
    scene, image = setup()
    with tempfile.TemporaryDirectory() as folder:
        image.file_format = 'PNG'
        image.filepath_raw = str(Path(folder) / 'atlas.png')
        image.save()
        loaded = bpy.data.images.load(image.filepath_raw, check_existing=False)
        scene.sprotile_blend_a.image = loaded
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
        assert len(scene.sprotile_overlay_cells) == 2
        image.pixels.foreach_set(np.ones(SIZE * SIZE * 4, dtype=np.float32))
        image.save()
        loaded.reload()
        assert not loaded.is_dirty
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
        assert len(scene.sprotile_overlay_cells) == 0


def test_rescan_keeps_coordinates():
    import numpy as np
    scene, image = setup()
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    scene.sprotile_overlay_index = 1
    pixels = np.empty((SIZE, SIZE, 4), dtype=np.float32)
    image.pixels.foreach_get(pixels.ravel())
    pixels[-CELL:, :CELL // 2, 3] = 0  # a new result before both existing cells
    image.pixels.foreach_set(pixels.ravel())
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    item = addon.selected_overlay_cell(scene)
    assert (scene.sprotile_overlay_index, item.col, item.row) == (2, 2, 3)
    pixels[:CELL, 2*CELL:3*CELL, 3] = 1
    image.pixels.foreach_set(pixels.ravel())
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert scene.sprotile_overlay_index == 0
    scene.sprotile_overlay_index = 1
    scene.sprotile_blend_a.image = atlas()
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert scene.sprotile_overlay_index == 0


def test_dirty_image_helper():
    import numpy as np
    scene, image = setup()
    assert len(addon.overlay_cells(image)) == 2
    image.pixels.foreach_set(np.ones(SIZE * SIZE * 4, dtype=np.float32))
    image.update()
    assert addon.overlay_cells(image) == []


def test_colour_and_thumbnail_match_full_resolution():
    import numpy as np
    cell, width, height = 4, 43, 19
    pixels = np.random.default_rng(19).random((height, width, 4), dtype=np.float32)
    pixels[..., 3] = np.where(pixels[..., 3] < .5, .49, .5)
    pixels[-cell:, :cell, 3] = 0.
    pixels[-cell:, cell:2*cell, 3] = 1.
    image = bpy.data.images.new('Scanner reference', width, height, alpha=True, float_buffer=True)
    image.pixels.foreach_set(pixels.ravel())
    cells = addon.scan_overlay_cells(image, cell, force=True)
    reference = []
    for row in range(height // cell):
        y = height - (row + 1) * cell
        for col in range(width // cell):
            tile = pixels[y:y+cell, col*cell:(col+1)*cell]
            solid = tile[..., 3] >= .5
            if not solid.any() or solid.all():
                continue
            rgb = tile[solid, :3].mean(axis=0, dtype=np.float64)
            reference.append((col, row, addon.classify_colour(rgb), rgb))
            np.testing.assert_array_equal(addon.overlay_thumbnail_pixels(image, cell, col, row), tile)
    assert [c[:3] for c in cells] == [r[:3] for r in reference]
    np.testing.assert_allclose([c[3] for c in cells], [r[3] for r in reference])


def test_optional_preview_allocation():
    scene, image = setup()
    with patch.object(addon, '_cache_overlay_thumbnails', side_effect=MemoryError):
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert [(c.col, c.row) for c in scene.sprotile_overlay_cells] == [(1, 0), (2, 3)]
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}


def test_low_memory_matches_live_pixels():
    import numpy as np
    scene, _ = setup()
    width, height, cell = 37, 19, 4
    scene.sprotile_overlay_source = 'SHEET'
    scene.sprotile_overlay_sheet_size = cell
    pixels = np.random.default_rng(7).integers(0, 256, (height, width, 4), dtype=np.uint8)
    pixels[..., 3] = np.where(pixels[..., 3] < 128, 127, 128)
    pixels[::3, ::2, 3] = 0
    initial_scenes = set(bpy.data.scenes)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'saved.png'
        image = bpy.data.images.new('Byte comparison', width, height, alpha=True)
        image.filepath_raw, image.file_format = str(path), 'PNG'
        image.save()
        original = path.read_bytes()
        image.pack()
        packed = bytes(image.packed_file.data)
        scene.sprotile_overlay_sheet = image
        for space, alpha in [('sRGB', 'STRAIGHT'), ('Non-Color', 'CHANNEL_PACKED'), ('sRGB', 'PREMUL')]:
            image.colorspace_settings.name, image.alpha_mode = space, alpha
            image.pixels.foreach_set((pixels.astype(np.float32) / 255).ravel())
            assert image.is_dirty
            expected = addon.scan_overlay_cells(image, cell, force=True)
            assert expected
            thumbs = [addon.overlay_thumbnail_pixels(image, cell, col, row).copy() for col, row, _, _ in expected]
            assert bpy.ops.mesh.sprotile_scan_overlay_cells(low_memory=True) == {'FINISHED'}
            found = [(item.col, item.row, item.kind) for item in scene.sprotile_overlay_cells]
            assert found == [item[:3] for item in expected]
            np.testing.assert_allclose([list(i.color) for i in scene.sprotile_overlay_cells],
                                       [i[3] for i in expected], rtol=1e-6)
            for (col, row, _), thumbnail in zip(found, thumbs):
                np.testing.assert_array_equal(addon.overlay_thumbnail_pixels(image, cell, col, row), thumbnail)
            assert image.is_dirty and image.filepath_raw == str(path)
            assert bytes(image.packed_file.data) == packed and path.read_bytes() == original
        assert set(bpy.data.scenes) == initial_scenes
        with patch.object(addon, 'TemporaryDirectory', side_effect=OSError('temporary folder unavailable')):
            assert bpy.ops.mesh.sprotile_scan_overlay_cells(low_memory=True) == {'CANCELLED'}
        assert [(i.col, i.row, i.kind) for i in scene.sprotile_overlay_cells] == found
        col, row, _ = found[0]
        np.testing.assert_array_equal(addon.overlay_thumbnail_pixels(image, cell, col, row), thumbs[0])
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
        float_image = bpy.data.images.new('Float input', width, height, float_buffer=True)
        assert not addon.supports_byte_scan(float_image)
        scene.sprotile_overlay_sheet = float_image
        assert bpy.ops.mesh.sprotile_scan_overlay_cells(low_memory=True) == {'CANCELLED'}


def write_sheet(path):
    import numpy as np
    width, height = 52, 35
    pixels = np.ones((height, width, 4), dtype=np.float32)
    pixels[height - 16:, 16:32, :3] = (.1, .8, .1)
    pixels[height - 16:, 16:24, 3] = 0.0
    image = bpy.data.images.new('Browser sheet fixture', width, height, alpha=True)
    image.pixels.foreach_set(pixels.ravel())
    image.file_format, image.filepath_raw = 'PNG', str(path)
    image.save()
    bpy.data.images.remove(image)


def test_scan_panel_with_and_without_optional_decoder():
    scene, small_image = setup()
    large_image = bpy.data.images.new('Large byte sheet', 2048, 2048, alpha=True)
    scene.sprotile_blend_a.image = large_image
    assert addon.supports_byte_scan(large_image)
    panel = addon.VIEW3D_PT_sprotile_overlay_browser

    def scan_buttons():
        layout = MagicMock()
        panel.draw(SimpleNamespace(layout=layout), bpy.context)
        return [call.kwargs['text'] for call in layout.operator.call_args_list]

    with patch.object(addon, '_byte_scan_decoder', return_value=object()):
        assert 'Scan with Less Memory' in scan_buttons()
    addon._byte_scan_decoder.cache_clear()
    try:
        with patch.dict(sys.modules, {'OpenImageIO': None}):
            buttons = scan_buttons()
            assert 'Scan Overlay Cells' in buttons and 'Scan with Less Memory' not in buttons
            scene.sprotile_blend_a.image = small_image
            assert bpy.ops.mesh.sprotile_scan_overlay_cells(low_memory=True) == {'CANCELLED'}
            assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
            assert len(scene.sprotile_overlay_cells) == 2
    finally:
        addon._byte_scan_decoder.cache_clear()
        bpy.data.images.remove(large_image)


def tile_state(record):
    return tuple(tuple(record.sample_uv) if field == 'sample_uv' else getattr(record, field)
                 for field in addon.BLEND_TILE_FIELDS)


def test_open_sheet_and_choose_one_cell():
    scene, base = setup()
    addon.capture_blend_tile(scene, 'A', base)
    addon.capture_blend_tile(scene, 'B', base)
    a, b = scene.sprotile_blend_a, scene.sprotile_blend_b
    original_a, original_b = tile_state(a), tile_state(b)
    scene.sprotile_overlay_sheet_size = 16
    scene.sprotile_blend_task = 'PAINTED'
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'Two rows.png'
        write_sheet(path)
        assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(path), as_sheet=True) == {'FINISHED'}
        sheet = scene.sprotile_overlay_sheet
        assert scene.sprotile_overlay_source == 'SHEET' and sheet != base
        assert tile_state(a) == original_a and tile_state(b) == original_b
        assert scene.sprotile_blend_task == 'PAINTED'
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
        assert [(item.col, item.row) for item in scene.sprotile_overlay_cells] == [(1, 0)]
        scene.sprotile_overlay_source = 'ATLAS'
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
        scene.sprotile_overlay_source = 'SHEET'
        scene.sprotile_overlay_sheet_size = 8
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
        assert tile_state(b) == original_b
        scene.sprotile_overlay_sheet_size = 16
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
        assert tile_state(a) == original_a and scene.sprotile_tile_size == CELL
        assert b.image == sheet and (b.col, b.row, b.width_px, b.height_px) == (1, 0, 16, 16)
        assert (b.atlas_width, b.atlas_height) == (52, 35)
        assert scene.sprotile_blend_task == 'OVERLAY'
        controls = scene.sprotile_blend_defaults
        assert (controls.edge_style, controls.tiles, controls.alpha_shaping) == ('OVERLAY', 'FACE', False)

        layout = MagicMock()
        for method in (layout.row, layout.column, layout.box):
            method.return_value = layout
        with patch.object(addon, 'resolve_atlas_image', return_value=base):
            addon.draw_blend_inputs(layout, scene)
        labels = [call.kwargs.get('text') for call in layout.operator.call_args_list
                  if call.args == ('mesh.sprotile_focus_atlas',)]
        assert labels == ['Find A'], labels


def test_cancelled_sheet_and_whole_png():
    scene, base = setup()
    addon.capture_blend_tile(scene, 'A', base)
    addon.capture_blend_tile(scene, 'B', base)
    a, b = scene.sprotile_blend_a, scene.sprotile_blend_b
    before = tile_state(b)
    scene.sprotile_overlay_sheet = None
    scene.sprotile_overlay_source = 'SHEET'
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'CANCELLED'}
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'Whole overlay.png'
        assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(path), as_sheet=True) == {'CANCELLED'}
        assert scene.sprotile_overlay_sheet is None and tile_state(b) == before
        write_sheet(path)
        scene.sprotile_blend_task = 'FADE'
        assert scene.sprotile_blend_defaults.tiles == 'PATCH'
        assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(path)) == {'FINISHED'}
        assert a.image == base and b.image != base and b.is_sampled
        assert tuple(b.sample_uv) == (1, 0, 0, 0, 1, 0)
        assert scene.sprotile_overlay_sheet is None and scene.sprotile_blend_defaults.tiles == 'PATCH'
        assert scene.sprotile_blend_task == 'OVERLAY'


def test_black_key_sheet_keeps_source_png_and_base():
    import numpy as np
    scene, base = setup()
    addon.capture_blend_tile(scene, 'A', base)
    addon.capture_blend_tile(scene, 'B', base)
    previous = tile_state(scene.sprotile_blend_b)
    scene.sprotile_overlay_sheet_size = 16
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'Opaque strip.png'
        pixels = np.ones((16, 32, 4), dtype=np.float32)
        pixels[:,:8,:3] = 0.
        image = bpy.data.images.new('Opaque strip', 32, 16, alpha=True)
        image.pixels.foreach_set(pixels.ravel())
        image.file_format, image.filepath_raw = 'PNG', str(path)
        image.save()
        bpy.data.images.remove(image)
        original = path.read_bytes()
        assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(path), as_sheet=True) == {'FINISHED'}
        straight_sheet = scene.sprotile_overlay_sheet
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'} and not len(scene.sprotile_overlay_cells)
        assert bpy.ops.mesh.sprotile_load_overlay_image(filepath=str(path), as_sheet=True, transparency='BLACK') == {'FINISHED'}
        keyed = scene.sprotile_overlay_sheet
        assert keyed != straight_sheet and keyed.packed_file and path.read_bytes() == original
        assert tile_state(scene.sprotile_blend_b) == previous
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
        assert [(r.col, r.row) for r in scene.sprotile_overlay_cells] == [(0, 0)]
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
        assert scene.sprotile_blend_b.image == keyed and scene.sprotile_blend_a.image == base


def test_image_retarget_invalidates_same_size_scan():
    import numpy as np
    scene, base = setup()
    scene.sprotile_overlay_source = 'SHEET'
    scene.sprotile_overlay_sheet_size = 16
    with tempfile.TemporaryDirectory() as folder:
        paths = [Path(folder) / name for name in ('grass.png', 'snow.png')]
        writer = bpy.data.images.new('Retarget fixture', 48, 16, alpha=True)
        for path, col in zip(paths, (2, 0)):
            rgba = np.ones((16, 48, 4), dtype=np.float32)
            rgba[:, 16 * col:16 * col + 8, 3] = 0
            writer.pixels.foreach_set(rgba.ravel())
            writer.file_format, writer.filepath_raw = 'PNG', str(path)
            writer.save()
        bpy.data.images.remove(writer)
        image = bpy.data.images.load(str(paths[0]), check_existing=False)
        scene.sprotile_overlay_sheet = image
        addon.capture_blend_tile(scene, 'B', base)
        before = tile_state(scene.sprotile_blend_b)
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
        assert [(c.col, c.row) for c in scene.sprotile_overlay_cells] == [(2, 0)]
        # Renaming the datablock is harmless. Replacing its file is a different source,
        # even though Blender keeps the same Image ID, dimensions and colour settings.
        image.name = 'Renamed loaded sheet'
        assert addon.scan_matches(scene, image)
        image.filepath = str(paths[1])
        image.reload()
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
        assert tile_state(scene.sprotile_blend_b) == before
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
        assert [(c.col, c.row) for c in scene.sprotile_overlay_cells] == [(0, 0)]
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
        assert scene.sprotile_blend_b.image == image and scene.sprotile_blend_b.col == 0


def test_scan_settings():
    scene, image = setup()
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
    previous = tile_state(scene.sprotile_blend_b)
    image.alpha_mode = 'NONE'
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
    assert tile_state(scene.sprotile_blend_b) == previous
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert not scene.sprotile_overlay_cells and 'Alpha Mode' in addon.empty_scan_hint(image, CELL)
    image.alpha_mode = 'STRAIGHT'
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    image.pack()  # keep generated pixels available when Blender reloads the colour space
    scene.sprotile_overlay_index = 1
    image.colorspace_settings.name = 'Non-Color'
    assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
    assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
    assert scene.sprotile_overlay_index == 1
    scene.property_unset('sprotile_overlay_scan_space')
    assert not addon.scan_matches(scene, image)  # saved scan from an older release
    assert '1 px' in addon.empty_scan_hint(image, 1)


def test_rebased_source_and_old_scan():
    scene, _base = setup()
    with tempfile.TemporaryDirectory() as folder:
        directory = Path(folder)
        path = directory / 'sheet.png'
        write_sheet(path)
        scene.sprotile_overlay_source = 'SHEET'
        scene.sprotile_overlay_sheet_size = 16
        image = bpy.data.images.load(str(path), check_existing=False)
        scene.sprotile_overlay_sheet = image
        assert bpy.ops.wm.save_as_mainfile(filepath=str(directory / 'first.blend')) == {'FINISHED'}
        image.filepath = bpy.path.relpath(str(path))
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
        subfolder = directory / 'scenes'
        subfolder.mkdir()
        saved = str(subfolder / 'second.blend')
        assert bpy.ops.wm.save_as_mainfile(filepath=saved, relative_remap=True) == {'FINISHED'}
        assert bpy.ops.wm.open_mainfile(filepath=saved) == {'FINISHED'}
        scene = bpy.context.scene
        assert Path(bpy.path.abspath(scene.sprotile_overlay_sheet.filepath)).resolve() == path.resolve()
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}
        captured = tile_state(scene.sprotile_blend_b)
        scene.property_unset('sprotile_overlay_scan_origin')  # a scan saved before source tracking
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'CANCELLED'}
        assert tile_state(scene.sprotile_blend_b) == captured
        assert bpy.ops.mesh.sprotile_scan_overlay_cells() == {'FINISHED'}
        assert bpy.ops.mesh.sprotile_use_overlay_cell() == {'FINISHED'}


run('image settings invalidate results and old scans require a refresh', test_scan_settings)
run('replacing the source file of a same-size sheet invalidates its old cells', test_image_retarget_invalidates_same_size_scan)
run('scan finds exactly the two overlay cells', test_scan_finds_two)
run('kind filter lists one', test_filter_by_kind)
run('Use as B sets B, Overlay style and Per Face', test_use_as_b)
run('Use as B refuses without a scanned cell', test_empty_selection_refused)
run('partial rows and columns match picker bounds', test_partial_cells_match_picker)
run('Use as B requires the scanned image, dimensions and tile size', test_use_only_with_scanned_grid)
run('Use as B follows the visible kind after filtering or rescanning', test_filter_selection)
run('Scan rereads a reloaded file of the same size', test_explicit_rescan_after_reload)
run('rescan follows the same cell after insertions and falls back on removal or a new image', test_rescan_keeps_coordinates)
run('helper refreshes edited image pixels', test_dirty_image_helper)
run('mixed-alpha means and thumbnails match direct reads on a padded sheet', test_colour_and_thumbnail_match_full_resolution)
run('cells remain usable if the preview buffer cannot be allocated', test_optional_preview_allocation)
run('low-memory scan preserves edited packed pixels, source file, RGB, thumbnails and previous results on failure',
    test_low_memory_matches_live_pixels)
run('standard scan stays available without the optional decoder', test_scan_panel_with_and_without_optional_decoder)
run('Open Sheet preserves both captures, then Use as B uses the separate grid', test_open_sheet_and_choose_one_cell)
run('missing sheet preserves B and whole-PNG capture keeps its layout', test_cancelled_sheet_and_whole_png)
run('a black-key sheet keeps the original PNG and base capture', test_black_key_sheet_keeps_source_png_and_base)
run('a rebased relative image path survives Save As and legacy scans refresh safely', test_rebased_source_and_old_scan)
report = dict(blender=bpy.app.version_string, passed=sum(r['passed'] for r in results),
              total=len(results), results=results)
(HERE / 'overlay_browser_results.json').write_text(json.dumps(report, indent=2))
print(json.dumps(report))
if report['passed'] != report['total']:
    raise SystemExit(1)
