"""Read complete atlas cells in picker order and classify those that mix clear and solid texels."""

from collections import OrderedDict
from functools import cache
from hashlib import blake2s
from math import isqrt
from os.path import normpath
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

ALPHA_CUTOFF = .5
OVERLAY_THUMBNAIL_BUDGET = 8 * 1024 * 1024
OVERLAY_THUMBNAIL_EDGE = 48
OVERLAY_THUMBNAIL_READ_LIMIT = 32 * 1024 * 1024
BYTE_TO_FLOAT = np.arange(256, dtype=np.float32) * np.float32(1 / 255)
_scan_cache = OrderedDict()
_thumbnail_cache = None


def classify_colour(rgb):
    """grass, snow or extra from a cell's mean opaque colour. Tuned on the 549 Giga V2.8 overlay cells (9 Nov 2026):
    grass covers green through olive and yellow-green, snow covers pale greys and pale blue or violet, and everything
    else (roots, dirt, leaves, sand, flames) is extra."""
    r, g, b = (float(v) for v in rgb)
    high, low = max(r, g, b), min(r, g, b)
    saturation = (high - low) / high if high > 1e-6 else 0.
    delta = high - low
    if delta < 1e-6:
        hue = 0.
    elif high == r:
        hue = (60. * ((g - b) / delta)) % 360.
    elif high == g:
        hue = 60. * ((b - r) / delta) + 120.
    else:
        hue = 60. * ((r - g) / delta) + 240.
    if high >= .55 and (saturation < .3 or 180. <= hue <= 300.):
        return 'snow'
    if 50. <= hue <= 185. and g >= r * .95 and g >= b:
        return 'grass'
    return 'extra'


def image_origin(image):
    """Identify a replacement file on the same Image ID, including library-relative paths."""
    path = image.filepath
    if not path:
        return image.source
    import bpy
    path = normpath(bpy.path.abspath(path, library=image.library))
    # Save As can rebase a relative path. Compare its resolved spelling without adding
    # a second absolute workstation path to a portable .blend.
    return image.source + ':' + blake2s(path.encode('utf-8', 'surrogatepass'), digest_size=16).hexdigest()


def scan_key(image, cell):
    return image.session_uid, tuple(image.size), image_origin(image), image.alpha_mode, image.colorspace_settings.name, cell


def clear_overlay_thumbnail_cache():
    global _thumbnail_cache
    _thumbnail_cache = None


def supports_byte_scan(image):
    """A single RGBA byte buffer that Blender can export without a colour conversion."""
    return (image.source in {'FILE', 'GENERATED'} and image.alpha_mode != 'NONE'
            and not image.is_float and image.depth == 32 and image.channels == 4
            and not image.use_multiview and not image.use_view_as_render
            and image.colorspace_settings.name in {'sRGB', 'Non-Color'})


@cache
def _byte_scan_decoder():
    try:
        import OpenImageIO
    except (ImportError, OSError):
        return None
    return OpenImageIO


def byte_scan_available(image):
    return supports_byte_scan(image) and _byte_scan_decoder() is not None


def read_byte_pixels(image, width, height):
    """Snapshot the live buffer, including unsaved edits. Keep the decoded array in native bytes."""
    if not supports_byte_scan(image):
        raise ValueError('Low-memory scanning needs a single 8-bit RGBA image in sRGB or Non-Color')
    oiio = _byte_scan_decoder()
    if oiio is None:
        raise ValueError('This Blender build lacks OpenImageIO. Use Scan Overlay Cells')
    import bpy
    with TemporaryDirectory(prefix='sprotile-scan-') as directory:
        path = str(Path(directory) / 'sheet.tif')
        # PNG encoding itself can allocate a full float buffer. An uncompressed
        # TIFF keeps native bytes, including the RGB under zero alpha.
        scene = bpy.data.scenes.new('Sprotile temporary scan')
        try:
            settings = scene.render.image_settings
            settings.file_format = 'TIFF'
            settings.tiff_codec = 'NONE'
            settings.color_mode = 'RGBA'
            settings.color_depth = '8'
            try:
                scene.display_settings.display_device = 'sRGB'
                scene.view_settings.view_transform = 'Standard'
                scene.view_settings.look = 'None'
            except TypeError as error:
                raise ValueError('The current colour configuration needs the regular Scan Overlay Cells') from error
            scene.render.dither_intensity = 0
            image.save_render(path, scene=scene)
        finally:
            bpy.data.scenes.remove(scene)
        config = oiio.ImageSpec()
        config.attribute('oiio:UnassociatedAlpha', 1)  # keep RGB even under fully transparent pixels
        reader = oiio.ImageInput.open(path, config)
        if reader is None:
            raise ValueError('Could not read the temporary scan image')
        try:
            spec = reader.spec()
            if (spec.width, spec.height, spec.nchannels) != (width, height, 4) or spec.format != oiio.UINT8:
                raise ValueError('The temporary image has a different pixel format. Use Scan Overlay Cells')
            pixels = reader.read_image(0, 0, 0, 4, oiio.UINT8)
            if pixels is None:
                raise ValueError('Could not decode the temporary scan image')
        finally:
            reader.close()
    return pixels[::-1]  # match the bottom-up Blender buffer


def _cache_overlay_thumbnails(image, cell, pixels, found):
    """Keep reduced pixels from the latest explicit scan, using a fixed byte budget."""
    global _thumbnail_cache
    count = len(found)
    index_bytes = count * np.dtype(np.int64).itemsize
    texel_budget = (OVERLAY_THUMBNAIL_BUDGET - index_bytes) // (count * 4 * BYTE_TO_FLOAT.itemsize) if count else 0
    if texel_budget < 1:
        return
    side = min(cell, OVERLAY_THUMBNAIL_EDGE, isqrt(texel_budget))
    offsets = ((2 * np.arange(side) + 1) * cell) // (2 * side)
    height, width = pixels.shape[:2]
    cols = width // cell
    indices = np.fromiter((row * cols + col for col, row, _, _ in found), dtype=np.int64, count=count)
    rows, columns = np.divmod(indices, cols)
    y = (height - (rows + 1) * cell)[:, None] + offsets
    x = (columns * cell)[:, None] + offsets
    thumbnails = pixels[y[:, :, None], x[:, None, :]]
    if thumbnails.dtype == np.uint8:
        thumbnails = BYTE_TO_FLOAT[thumbnails]
    _thumbnail_cache = (scan_key(image, cell), bool(image.is_dirty), indices, thumbnails)


def overlay_thumbnail_pixels(image, cell, col, row):
    """Return the selected cell's reduced RGBA pixels without reading the image buffer."""
    if _thumbnail_cache is None:
        return None
    key, dirty, indices, thumbnails = _thumbnail_cache
    if key != scan_key(image, cell) or dirty != bool(image.is_dirty):
        return None
    width, height = key[1]
    cols = width // cell
    if not (0 <= col < cols and 0 <= row < height // cell):
        return None
    cell_index = row * cols + col
    index = np.searchsorted(indices, cell_index)
    if index < len(indices) and int(indices[index]) == cell_index:
        return thumbnails[index]
    return None


def scan_overlay_cells(image, cell=64, force=False, *, low_memory=False):
    """Every overlay cell of `image` as (col, row, kind, (r, g, b)); row 0 is the top row, like the picker."""
    width, height = (int(v) for v in image.size)
    cell = max(1, int(cell))
    if cell == 1 or width < cell or height < cell:
        if force:
            clear_overlay_thumbnail_cache()
        return []
    if not image.has_data:
        image.reload()
        width, height = image.size
        if not image.has_data or min(width, height) <= 0:
            raise ValueError('Atlas pixels are unavailable')
    key = scan_key(image, cell)
    if not force and not image.is_dirty and key in _scan_cache:
        _scan_cache.move_to_end(key)
        return list(_scan_cache[key])
    if image.alpha_mode == 'NONE':
        if force:
            clear_overlay_thumbnail_cache()
        return []
    if low_memory:
        pixels = read_byte_pixels(image, width, height)
    else:
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        pixels = pixels.reshape(height, width, 4)
    cols, rows = width // cell, height // cell
    found = []
    for row in range(rows):   # the picker starts at the top, even with an incomplete bottom row
        low = height - (row + 1) * cell
        block = pixels[low:low + cell, :cols * cell].reshape(cell, cols, cell, 4)
        solid = block[..., 3] >= (128 if low_memory else ALPHA_CUTOFF)
        solid_count = solid.sum(axis=(0, 2))
        total = cell * cell
        columns = np.flatnonzero((solid_count > 0) & (solid_count < total))
        if not len(columns):
            continue
        # Reduce a row of candidate cells in bulk. Exclude transparent RGB even on float images.
        candidates, mask = block, solid
        if len(columns) != cols:
            candidates, mask = block[:, columns], solid[:, columns]
        sums = []
        for channel in range(3):
            values = candidates[..., channel]
            if low_memory:
                values = BYTE_TO_FLOAT[values]
            sums.append(np.sum(values, axis=(0, 2), where=mask, dtype=np.float64))
        means = np.column_stack(sums) / solid_count[columns, None]
        for col, colour in zip(columns, means.tolist()):
            rgb = tuple(colour)
            found.append((int(col), row, classify_colour(rgb), rgb))
    if force:
        clear_overlay_thumbnail_cache()
        try:
            _cache_overlay_thumbnails(image, cell, pixels, found)
        except MemoryError:
            # The cell list is complete even if the optional preview buffer does not fit.
            clear_overlay_thumbnail_cache()
    _scan_cache[key] = found
    _scan_cache.move_to_end(key)
    if len(_scan_cache) > 8:
        _scan_cache.popitem(last=False)
    return list(found)


def overlay_cells(image, kind=None, cell=64):
    """The cached cells of `image` (scanning it when it has not been scanned), optionally of one kind."""
    cells = scan_overlay_cells(image, cell)
    if kind and kind != 'ALL':
        kind = kind.lower()
        return [item for item in cells if item[2] == kind]
    return cells
