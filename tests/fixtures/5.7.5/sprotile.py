bl_info = {
    "name": "Sprotile",
    "version": (5, 7, 5),
    "blender": (5, 0, 0),
    "location": "View3D > Sidebar > Sprotile | View3D > Toolbar (Edit Mode)",
    "description": "Map atlas tiles and blend two textures across shared patches (experimental)",
    "category": "UV",
}

import bpy
import bmesh
import gpu
import blf
import math
import time
import traceback
import struct
import uuid
import base64
import zlib
from array import array
import mathutils
from collections import deque, defaultdict, namedtuple
from mathutils.bvhtree import BVHTree
from gpu_extras.batch import batch_for_shader
from bpy.app.handlers import persistent
from bpy.props import IntProperty, FloatProperty, FloatVectorProperty, StringProperty, EnumProperty, BoolProperty, PointerProperty, CollectionProperty

# ---------------------------------------------------------------------------
# Global state
#
# The draw handles and the live modal operators are mirrored into module level
# globals so they can always be shut down, even if the operator instance that
# created them is gone.  Blender kills modal operators without warning on file
# load, area close, script reload, etc.  A leaked draw handler is what makes
# the overlay "stick" on screen forever, and it hard-crashes Blender once the
# addon is unregistered underneath it.
# ---------------------------------------------------------------------------

_preview_operator = None
_preview_draw_handle = None
_brush_draw_handles = []
_active_brush_operators = []
addon_keymaps = []
_tool_registered = False
_preview_views = {}  # Bounded session-only view state; no RNA/GPU references.
_preset_previews = None
_clipboard_previews = {}  # At most 32 small encoded thumbnails; no RNA references.
_clipboard_preview_pending = {}
_corner_draw_handle = None
RECTANGLE_CORNER_LAYER = 'sprotile_rectangle_corner'
RECTANGLE_CORNER_TAG = 'sprotile_rectangle_corner_version'

PANEL_TOP_MARGIN = 35
PANEL_MIN_WIDTH = 100
PANEL_RESIZE_HANDLE = 8
DOUBLE_CLICK_SECONDS = 0.3
ROTATION_ORDER = ('0', '90', '180', '270')
RECENT_TILE_LIMIT = 32
RECENT_TILE_COLUMNS = 8

# Runaway guard for the brush flood fill.  The real bound is "faces touching
# the brush circle"; this only exists so a pathological mesh cannot lock the UI.
BRUSH_MAX_FACES = 20000


# ---------------------------------------------------------------------------
# Version compatibility shims (Blender 3.6 -> 5.x)
# ---------------------------------------------------------------------------

_blf_needs_dpi = None


def blf_size(font_id, size):
    """blf.size() lost its `dpi` argument in 4.0; 3.6 still expects it."""
    global _blf_needs_dpi
    if _blf_needs_dpi is None:
        try:
            blf.size(font_id, size)
            _blf_needs_dpi = False
            return
        except TypeError:
            _blf_needs_dpi = True
    if _blf_needs_dpi:
        blf.size(font_id, size, 72)
    else:
        blf.size(font_id, size)


_image_shader = None


def get_image_shader():
    """Cached nearest-pixel shader for the atlas preview (Blender 3.6+)."""
    global _image_shader
    if _image_shader is None:
        interface = gpu.types.GPUStageInterfaceInfo("sprotile_image_interface")
        interface.smooth('VEC2', "uv")
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant('MAT4', "ModelViewProjectionMatrix")
        # Blender updates this built-in uniform for the current framebuffer.
        # An sRGB framebuffer encodes linear output itself; converting in the
        # shader as well would apply gamma twice and wash out the preview.
        info.push_constant('BOOL', "srgbTarget")
        info.vertex_in(0, 'VEC2', "pos")
        info.vertex_in(1, 'VEC2', "texCoord")
        info.vertex_out(interface)
        info.sampler(0, 'FLOAT_2D', "image")
        info.fragment_out(0, 'VEC4', "fragColor")
        info.vertex_source('''
            void main()
            {
                uv = texCoord;
                gl_Position = ModelViewProjectionMatrix * vec4(pos, 0.0, 1.0);
            }
        ''')
        # texelFetch reads one pixel at mip level 0, bypassing interpolation
        # without changing the sampler of the image shared with Blender.
        # GPUTexture filtering controls are unavailable in older versions.
        info.fragment_source('''
            float to_srgb(float value)
            {
                return value < 0.0031308
                    ? 12.92 * max(value, 0.0)
                    : 1.055 * pow(value, 1.0 / 2.4) - 0.055;
            }

            void main()
            {
                ivec2 size = textureSize(image, 0);
                ivec2 pixel = clamp(ivec2(floor(uv * vec2(size))),
                                    ivec2(0), size - ivec2(1));
                vec4 color = texelFetch(image, pixel, 0);
                fragColor = srgbTarget ? color
                    : vec4(to_srgb(color.r), to_srgb(color.g),
                           to_srgb(color.b), color.a);
            }
        ''')
        _image_shader = gpu.shader.create_from_info(info)
    return _image_shader


def invert_matrix(matrix):
    """Matrix.inverted(), tolerating a degenerate (zero-scale) object."""
    try:
        return matrix.inverted()
    except ValueError:
        return matrix.inverted_safe()


# ---------------------------------------------------------------------------
# Primitive helpers
#
# TRI_FAN and LINE_LOOP are legacy primitives: they still exist in the Python
# API but are unsupported on the Metal and Vulkan backends, so they render as
# garbage (or nothing) outside OpenGL.  Every fill/outline goes through these
# helpers instead, which draw identically on 3.6 and on 4.x / 5.x, on any
# backend.
# ---------------------------------------------------------------------------

def draw_rect_fill(shader, x0, y0, x1, y1):
    batch = batch_for_shader(
        shader, 'TRIS',
        {"pos": ((x0, y0), (x1, y0), (x1, y1), (x0, y1))},
        indices=((0, 1, 2), (0, 2, 3)),
    )
    batch.draw(shader)


def draw_rect_outline(shader, x0, y0, x1, y1):
    batch = batch_for_shader(shader, 'LINES', {"pos": (
        (x0, y0), (x1, y0),
        (x1, y0), (x1, y1),
        (x1, y1), (x0, y1),
        (x0, y1), (x0, y0),
    )})
    batch.draw(shader)


def draw_line(shader, x0, y0, x1, y1):
    batch = batch_for_shader(shader, 'LINES', {"pos": ((x0, y0), (x1, y1))})
    batch.draw(shader)


def draw_image_quad(tex_shader, x0, y0, x1, y1, uv_rect=(0.0, 0.0, 1.0, 1.0)):
    tex_shader.uniform_float(
        "ModelViewProjectionMatrix",
        gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix(),
    )
    u0, v0, u1, v1 = uv_rect
    batch = batch_for_shader(
        tex_shader, 'TRIS',
        {
            "pos": ((x0, y0), (x1, y0), (x1, y1), (x0, y1)),
            "texCoord": ((u0, v0), (u1, v0), (u1, v1), (u0, v1)),
        },
        indices=((0, 1, 2), (0, 2, 3)),
    )
    batch.draw(tex_shader)


def circle_points(cx, cy, radius, segments=32):
    return [
        (cx + math.cos((i / segments) * math.tau) * radius,
         cy + math.sin((i / segments) * math.tau) * radius)
        for i in range(segments + 1)
    ]


def draw_disc(shader, cx, cy, radius, segments=32):
    ring = circle_points(cx, cy, radius, segments)
    pos = [(cx, cy)] + ring
    indices = [(0, i, i + 1) for i in range(1, len(ring))]
    if not indices:
        return
    batch = batch_for_shader(shader, 'TRIS', {"pos": pos}, indices=indices)
    batch.draw(shader)


def tag_redraw_view3d():
    try:
        wm = bpy.context.window_manager
        if wm is None:
            return
        for window in wm.windows:
            screen = window.screen
            if screen is None:
                continue
            for area in screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Tile transform (rotation / flip)
#
# The transform is applied to the tile's local 0-1 coordinates *before* they
# are scaled into the atlas, so it can never bleed into a neighbouring tile and
# it behaves identically for tris, quads and n-gons.
#
# Note: this is applied when a face is *painted*.  Changing the rotation does
# not restyle faces that were mapped earlier - re-map them (press 4, or
# Ctrl+click the tile) to apply the new orientation.
# ---------------------------------------------------------------------------

# Exact cos/sin for the four quarter turns - avoids 6.1e-17 dust in the UVs.
_ROT_COS_SIN = {0: (1.0, 0.0), 90: (0.0, 1.0), 180: (-1.0, 0.0), 270: (0.0, -1.0)}


def apply_tile_transform(u, v, rotation, flip_u, flip_v):
    """Rotate about the tile centre, then flip.  Input and output are 0-1."""
    c, s = _ROT_COS_SIN.get(int(rotation) % 360, (1.0, 0.0))
    du, dv = u - 0.5, v - 0.5
    u = 0.5 + du * c - dv * s
    v = 0.5 + du * s + dv * c
    if flip_u:
        u = 1.0 - u
    if flip_v:
        v = 1.0 - v
    return u, v


def base_local_uv(i, num_verts):
    """Untransformed 0-1 coordinate within the tile for loop `i`."""
    if num_verts == 3:
        return ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))[i % 3]
    if num_verts == 4:
        return ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))[i % 4]
    angle = (i / num_verts) * math.tau
    return (0.5 + 0.5 * math.cos(angle), 0.5 + 0.5 * math.sin(angle))


def get_tile_transform(scene):
    return (int(scene.sprotile_rotation),
            bool(scene.sprotile_flip_u),
            bool(scene.sprotile_flip_v))


def transform_label(rotation, flip_u, flip_v):
    parts = [f"{rotation}deg"]
    if flip_u:
        parts.append("flipU")
    if flip_v:
        parts.append("flipV")
    return " ".join(parts)


def transform_is_default(rotation, flip_u, flip_v):
    return rotation == 0 and not flip_u and not flip_v


def cycle_rotation(scene, delta_steps):
    i = ROTATION_ORDER.index(scene.sprotile_rotation)
    scene.sprotile_rotation = ROTATION_ORDER[(i + delta_steps) % len(ROTATION_ORDER)]


def detect_tile_transform(local_uvs, reference_uvs=None):
    """Best-matching (rotation, flip_u, flip_v) for a face's local tile UVs.

    Every candidate is generated with the exact same code that paints them, so
    a tile painted by Sprotile reads back as the transform it was painted with.
    Ties resolve toward 0 degrees / no flips because that is the first
    candidate tried and later ones must beat it outright.
    """
    n = len(local_uvs)
    reference_uvs = reference_uvs if reference_uvs is not None else [base_local_uv(i, n) for i in range(n)]
    best = (0, False, False)
    best_err = None
    for flip_v in (False, True):
        for flip_u in (False, True):
            for rotation in (0, 90, 180, 270):
                err = 0.0
                for i, (au, av) in enumerate(local_uvs):
                    bu, bv = reference_uvs[i]
                    bu, bv = apply_tile_transform(bu, bv, rotation, flip_u, flip_v)
                    err += (au - bu) ** 2 + (av - bv) ** 2
                if best_err is None or err < best_err - 1e-9:
                    best_err = err
                    best = (rotation, flip_u, flip_v)
    return best


# ---------------------------------------------------------------------------
# Shared data helpers
# ---------------------------------------------------------------------------

def get_tile_dims(scene):
    """Tile size in pixels, guaranteed non-zero.

    A 1px tile in one of the half modes used to collapse to 0px and raise
    ZeroDivisionError deep inside drawing.
    """
    return tile_dimensions(scene.sprotile_tile_size, scene.sprotile_tile_mode)


def tile_dimensions(size, mode):
    s = max(1, size)
    if mode == 'HALF_WIDE':
        return s, max(1, s // 2)
    if mode == 'HALF_TALL':
        return max(1, s // 2), s
    return s, s


def viewport_visible_width(region, area):
    """Window-region width excluding an overlapping right sidebar."""
    right = region.width
    if area is not None:
        for other in area.regions:
            if other.type == 'UI' and other.width > 1 and other.x > region.x:
                right = min(right, other.x - region.x)
    return right


def preview_available_width(region):
    area = getattr(_preview_operator, 'area', None)
    return viewport_visible_width(region, area if get_window_region(area) == region else None)


def preview_panel_rect(scene, region):
    """Clamped picker rectangle in region pixels: (left, width, top).

    One definition, used by the overlay, the hit test and the brush dead zone -
    if these ever drift apart the panel and the area it blocks stop matching.
    """
    left, width = scene.sprotile_preview_left, scene.sprotile_preview_width
    drag = getattr(_preview_operator, 'panel_drag', None)
    if drag is not None and drag.scene == scene and drag.region == region:
        left, width = drag.left, drag.width
    available = preview_available_width(region)
    minimum = min(PANEL_MIN_WIDTH, available)
    left = max(0, min(int(left), max(0, available - minimum)))
    width = max(minimum, min(int(width), available - left))
    top = max(1, region.height - PANEL_TOP_MARGIN)
    return left, width, top


class PreviewPanelDrag:
    """Transient horizontal layout; commit Scene properties only on release."""

    def __init__(self, scene, region, mouse_x, mode):
        self.scene = scene
        self.region = region
        self.mode = mode
        self.start_x = mouse_x  # Window space, stable when crossing UI regions.
        self.start_left, self.start_width, _ = preview_panel_rect(scene, region)
        self.left, self.width = self.start_left, self.start_width

    def update(self, mouse_x):
        delta = mouse_x - self.start_x
        available = preview_available_width(self.region)
        minimum = min(PANEL_MIN_WIDTH, available)
        if self.mode == 'RESIZE':
            self.left = min(self.start_left, max(0, available - minimum))
            self.width = max(minimum, min(self.start_width + delta, available - self.left))
        else:
            self.width = min(self.start_width, available)
            self.left = max(0, min(self.start_left + delta, available - self.width))

    def commit(self):
        self.scene.sprotile_preview_left = round(self.left)
        self.scene.sprotile_preview_width = round(self.width)


def image_size(image):
    """Safe size read; a freed or unloaded image raises instead of crashing."""
    try:
        return int(image.size[0]), int(image.size[1])
    except (ReferenceError, AttributeError, IndexError):
        return 0, 0


def image_from_material(mat):
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return None

    # Node order is unrelated to what the material displays. Follow the active
    # output graph, including group sockets, so a spare/normal-map image cannot
    # displace the atlas wired into Base Color.
    connected, base_color = [], []
    visited = set()

    def loaded_image(node):
        image = getattr(node, 'image', None)
        return image if image is not None and min(image_size(image)) > 0 else None

    def walk_input(socket, groups=(), prefer_base=False):
        for link in socket.links:
            if link.is_valid:
                walk_output(link.from_socket, groups, prefer_base)

    def walk_output(socket, groups, prefer_base):
        key = (socket.as_pointer(), tuple(group.as_pointer() for group in groups), prefer_base)
        if key in visited:
            return
        visited.add(key)
        node = socket.node
        if node.type == 'TEX_IMAGE':
            if loaded_image(node) is not None:
                if node not in connected:
                    connected.append(node)
                if prefer_base and node not in base_color:
                    base_color.append(node)
            return
        if node.type == 'GROUP' and node.node_tree is not None:
            index = list(node.outputs).index(socket)
            outputs = [n for n in node.node_tree.nodes if n.type == 'GROUP_OUTPUT']
            active = [n for n in outputs if getattr(n, 'is_active_output', False)]
            for output in active or outputs[:1]:
                if index < len(output.inputs):
                    walk_input(output.inputs[index], groups + (node,), prefer_base)
            return
        if node.type == 'GROUP_INPUT':
            if groups:
                group = groups[-1]
                index = list(node.outputs).index(socket)
                if index < len(group.inputs):
                    walk_input(group.inputs[index], groups[:-1], prefer_base)
            return
        if node.type == 'BSDF_PRINCIPLED':
            color = node.inputs.get('Base Color')
            if color is not None:
                walk_input(color, groups, True)
        for input_socket in node.inputs:
            walk_input(input_socket, groups, prefer_base)

    outputs = [node for node in mat.node_tree.nodes if node.type == 'OUTPUT_MATERIAL']
    active_outputs = [node for node in outputs if getattr(node, 'is_active_output', False)]
    for output in active_outputs or outputs[:1]:
        for socket in output.inputs:
            walk_input(socket)

    candidates = base_color or connected
    if candidates:
        active = mat.node_tree.nodes.active
        chosen = active if active in candidates else candidates[0]
        return loaded_image(chosen)

    # Keep supporting simple atlas materials assembled before their shader is
    # wired up. This fallback is used only when the output has no image at all.
    active = mat.node_tree.nodes.active
    if active is not None and active.type == 'TEX_IMAGE' and loaded_image(active) is not None:
        return loaded_image(active)
    return next((loaded_image(node) for node in mat.node_tree.nodes
                 if node.type == 'TEX_IMAGE' and loaded_image(node) is not None), None)


def find_atlas_image(obj, face=None):
    """Atlas for `obj`, preferring the material of `face` when one is given."""
    if obj is None or obj.type != 'MESH' or obj.data is None:
        return None

    if face is not None:
        try:
            slots = obj.material_slots
            if 0 <= face.material_index < len(slots):
                return image_from_material(slots[face.material_index].material)
        except Exception:
            pass
        return None

    materials = []
    if obj.active_material is not None and obj.active_material not in materials:
        materials.append(obj.active_material)
    for mat in obj.data.materials:
        if mat is not None and mat not in materials:
            materials.append(mat)

    for mat in materials:
        image = image_from_material(mat)
        if image is not None:
            return image
    return None


def atlas_for_material_index(obj, material_index):
    """Atlas of this exact slot; another material's atlas is never a substitute."""
    try:
        slots = obj.material_slots
        if 0 <= material_index < len(slots):
            return image_from_material(slots[material_index].material)
    except Exception:
        pass
    return None


def resolve_atlas_image(obj):
    """Atlas the picker should show: the active face's material while editing.

    A mesh that tiles from two atlases used to show whichever image node was
    found first, so the picker could display one atlas while you painted from
    another.
    """
    face = None
    if is_editable_mesh(obj):
        try:
            bm = bmesh.from_edit_mesh(obj.data)
            face = bm.faces.active
            if face is not None and not face.is_valid:
                face = None
        except Exception:
            face = None
    return find_atlas_image(obj, face)


def is_editable_mesh(obj):
    """True only when bmesh.from_edit_mesh() is actually safe to call.

    `obj.mode == 'EDIT'` can be true while the mesh itself has no edit-mode
    data - during a mode transition, or for a linked library mesh - and
    from_edit_mesh() raises in that window.
    """
    if obj is None or obj.type != 'MESH' or obj.data is None:
        return False
    if obj.mode != 'EDIT':
        return False
    return bool(getattr(obj.data, 'is_editmode', True))


def edit_mesh_objects(context):
    """Every mesh currently in Edit Mode, not just the active one."""
    objs = getattr(context, 'objects_in_mode', None)
    if objs:
        return [o for o in objs if is_editable_mesh(o)]
    obj = context.active_object
    return [obj] if is_editable_mesh(obj) else []


def mapping_edit_mesh_objects(context):
    """Reject conflicting atlas overrides before deduplicating linked meshes."""
    objects = edit_mesh_objects(context)
    by_mesh = defaultdict(list)
    for obj in objects:
        by_mesh[obj.data.as_pointer()].append(obj)
    # Blender may expose only one representative in objects_in_mode even
    # though two selected objects share its Edit Mode mesh data.
    for obj in getattr(context, 'selected_objects', ()):
        if obj.type == 'MESH' and obj.data.as_pointer() in by_mesh:
            linked = by_mesh[obj.data.as_pointer()]
            if obj not in linked:
                linked.append(obj)
    for linked in by_mesh.values():
        if len(linked) < 2:
            continue
        bm = bmesh.from_edit_mesh(linked[0].data)
        indices = sorted({face.material_index for face in bm.faces if face.select and not face.hide})
        signatures = []
        for obj in linked:
            for face in bm.faces:
                if face.select and not face.hide:
                    plain_paint_binding(obj,bm,face)
            images = [atlas_for_material_index(obj, index) for index in indices]
            signatures.append(tuple(image.as_pointer() if image is not None else None for image in images))
        if any(signature != signatures[0] for signature in signatures[1:]):
            raise ValueError("Selected linked objects use different atlases; match materials or make their meshes single-user")
    return objects


def get_uv_inset(scene):
    return scene.sprotile_uv_inset_px if scene.sprotile_use_uv_inset else 0.0


def validate_tile_dimensions(tile_w_px, tile_h_px, atlas_width, atlas_height):
    """Reject incompatible grids before any UV layer or coordinates are changed."""
    if min(tile_w_px, tile_h_px, atlas_width, atlas_height) <= 0:
        raise ValueError("Atlas and tile dimensions must be positive")
    if tile_w_px > atlas_width or tile_h_px > atlas_height:
        raise ValueError(f"Tile is {tile_w_px}x{tile_h_px}px but atlas is {atlas_width}x{atlas_height}px; reduce Tile Size")


def tile_uv_bounds(col, row, tile_w_px, tile_h_px,
                   atlas_width, atlas_height, inset_px=0.0):
    """Inset origin and span, shared by mapping and pipette reconstruction."""
    validate_tile_dimensions(tile_w_px, tile_h_px, atlas_width, atlas_height)
    # Keep equal pixel margins on all four sides, even for rectangular tiles.
    # Stop just short of half the smaller dimension so oversized inputs cannot
    # collapse or invert the UVs.  The tile centre stays fixed when clamped.
    inset_px = min(max(0.0, inset_px), min(tile_w_px, tile_h_px) * 0.499)
    tile_u = tile_w_px / atlas_width
    tile_v = tile_h_px / atlas_height
    inset_u = inset_px / atlas_width
    inset_v = inset_px / atlas_height
    rows_total = atlas_height / tile_h_px
    return (
        col * tile_u + inset_u,
        (rows_total - 1 - row) * tile_v + inset_v,
        tile_u - 2.0 * inset_u,
        tile_v - 2.0 * inset_v,
    )


# ---------------------------------------------------------------------------
# Recent tiles: session history and one shared layout for drawing/hit testing
# ---------------------------------------------------------------------------

RecentTile = namedtuple("RecentTile", "col row size mode")


class RecentTilesLayout:
    def __init__(self, bounds, cells):
        self.bounds = bounds
        self.cells = cells  # (RecentTile, (left, bottom, right, top)) pairs

    @staticmethod
    def inside(rect, x, y):
        return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

    def contains(self, x, y):
        return self.inside(self.bounds, x, y)

    def tile_at(self, x, y):
        return next((tile for tile, rect in self.cells if self.inside(rect, x, y)), None)


class RecentTiles:
    """At most 32 unique tiles per scene/atlas, newest first; no mesh state."""

    def __init__(self):
        self._history = {}

    def clear(self):
        self._history.clear()

    def tiles(self, scene, image):
        width, height = image_size(image)
        if width <= 0 or height <= 0:
            return ()
        # Session IDs survive renaming and undo and cannot alias a deleted ID.
        key = (scene.session_uid, image.session_uid)
        tiles = self._history.get(key, ())
        # An image may have been resized/reloaded since these tiles were used.
        return tuple(tile for tile in tiles
                     if (tile.col + 1) * tile_dimensions(tile.size, tile.mode)[0] <= width
                     and (tile.row + 1) * tile_dimensions(tile.size, tile.mode)[1] <= height)

    def remember(self, scene, image, col, row):
        width, height = image_size(image)
        tile_w, tile_h = get_tile_dims(scene)
        if width < tile_w or height < tile_h:
            return
        # Mirror the mapping clamp, including after changing Tile Size.
        col = max(0, min(width // tile_w - 1, col))
        row = max(0, min(height // tile_h - 1, row))
        tile = RecentTile(col, row, scene.sprotile_tile_size, scene.sprotile_tile_mode)
        key = (scene.session_uid, image.session_uid)
        previous = self.tiles(scene, image)
        self._history[key] = [tile] + [item for item in previous if item != tile][:RECENT_TILE_LIMIT - 1]

    def select(self, scene, image, tile):
        if tile not in self.tiles(scene, image):
            return
        scene.sprotile_tile_size = tile.size
        scene.sprotile_tile_mode = tile.mode
        scene.sprotile_active_col = tile.col
        scene.sprotile_active_row = tile.row
        self.remember(scene, image, tile.col, tile.row)

    def layout(self, scene, region, area, image):
        if not scene.sprotile_show_recent_tiles or image_size(image)[0] <= 0:
            return None
        # The N-panel can overlap the WINDOW region. Anchor to its visible edge.
        right = viewport_visible_width(region, area)
        margin, padding, gap, header = 12, 8, 4, 24
        cell = min(40, (right - 2 * margin - 2 * padding - 7 * gap) / RECENT_TILE_COLUMNS,
                   (region.height - 2 * margin - 2 * padding - header - 3 * gap) / 4)
        if cell < 12:
            return None
        tiles = self.tiles(scene, image)
        rows = max(1, (len(tiles) + RECENT_TILE_COLUMNS - 1) // RECENT_TILE_COLUMNS)
        width = 2 * padding + RECENT_TILE_COLUMNS * cell + 7 * gap
        height = 2 * padding + header + rows * cell + (rows - 1) * gap
        left, bottom = right - margin - width, margin
        cells = []
        for index, tile in enumerate(tiles):
            x = left + padding + (index % RECENT_TILE_COLUMNS) * (cell + gap)
            y = bottom + padding + (rows - 1 - index // RECENT_TILE_COLUMNS) * (cell + gap)
            cells.append((tile, (x, y, x + cell, y + cell)))
        return RecentTilesLayout((left, bottom, right - margin, bottom + height), cells)

    def draw(self, scene, region, area, image, mouse_pos):
        layout = self.layout(scene, region, area, image)
        if layout is None:
            return
        left, bottom, right, top = layout.bounds
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        shader.bind()
        shader.uniform_float("color", (0.055, 0.055, 0.055, 0.98))
        draw_rect_fill(shader, left, bottom, right, top)
        blf_size(0, 11)
        blf.color(0, 0.9, 0.9, 0.9, 1.0)
        blf.position(0, left + 8, top - 20, 0)
        blf.draw(0, f"Recent Tiles  {len(layout.cells)}/{RECENT_TILE_LIMIT}")
        if not layout.cells:
            blf.color(0, 0.6, 0.6, 0.6, 1.0)
            blf.position(0, left + 8, bottom + 20, 0)
            blf.draw(0, "Select a tile to start")
            return
        texture = gpu.texture.from_image(image)
        image_shader = get_image_shader()
        width, height = image_size(image)
        active = RecentTile(scene.sprotile_active_col, scene.sprotile_active_row,
                            scene.sprotile_tile_size, scene.sprotile_tile_mode)
        hovered = layout.tile_at(*mouse_pos)
        for tile, rect in layout.cells:
            x0, y0, x1, y1 = rect
            shader.bind()
            shader.uniform_float("color", (0.13, 0.13, 0.13, 1.0))
            draw_rect_fill(shader, *rect)
            tile_w, tile_h = tile_dimensions(tile.size, tile.mode)
            u, v, span_u, span_v = tile_uv_bounds(tile.col, tile.row, tile_w, tile_h, width, height)
            scale = (x1 - x0 - 4) / max(tile_w, tile_h)
            w, h = tile_w * scale, tile_h * scale
            x, y = (x0 + x1 - w) / 2, (y0 + y1 - h) / 2
            image_shader.bind()
            image_shader.uniform_sampler("image", texture)
            draw_image_quad(image_shader, x, y, x + w, y + h, (u, v, u + span_u, v + span_v))
            shader.bind()
            color = ((1.0, 0.85, 0.15, 1.0) if tile == hovered else
                     (0.0, 0.8, 1.0, 1.0) if tile == active else (0.3, 0.3, 0.3, 1.0))
            shader.uniform_float("color", color)
            draw_rect_outline(shader, *rect)


_recent_tiles = RecentTiles()


def paint_orientation_matrix(obj):
    # One UV layout cannot be world-upright on differently rotated instances.
    # Use shared local axes so hitting another instance never repaints a turn.
    return mathutils.Matrix.Identity(4) if obj.data.users > 1 else obj.matrix_world


def upright_face_uvs(face, matrix_world=None):
    """Choose tile corners from surface geometry, independent of the first loop.

    World Z is up on walls; horizontal surfaces use world X/Y. Whole quads
    still cover all four tile corners. Triangles use the best matching half.
    """
    matrix_world = matrix_world if matrix_world is not None else mathutils.Matrix.Identity(4)
    chart = patch_vertex_uvs([face], matrix_world, 'SURFACE')
    projected = [chart[loop.vert] for loop in face.loops]
    count = len(projected)
    order = sorted(range(count), key=lambda i: (projected[i], tuple(face.loops[i].vert.co)))
    base = [base_local_uv(i, count) for i in range(count)]
    candidates = []
    for rotation in ((0, 90, 180, 270) if count != 4 else (0,)):
        corners = [apply_tile_transform(*uv, rotation, False, False) for uv in base]
        for offset in range(count):
            values = corners[offset:] + corners[:offset]
            error = sum((a[0]-b[0])**2 + (a[1]-b[1])**2 for a,b in zip(projected, values))
            # Break symmetric ties in geometric order, never BMesh loop order.
            candidates.append((round(error, 10), tuple(values[i] for i in order), values))
    return min(candidates, key=lambda item: item[:2])[2]


def map_face_to_tile(face, uv_layer, col, row, tile_w_px, tile_h_px,
                     atlas_width, atlas_height,
                     rotation=0, flip_u=False, flip_v=False, inset_px=0.0,
                     matrix_world=None, local_uvs=None):
    """Map a face's loops to the calculated UV coordinates of the target tile."""
    if atlas_width <= 0 or atlas_height <= 0 or tile_w_px <= 0 or tile_h_px <= 0:
        return

    # The active tile is stored independently of the grid, so raising Tile Size
    # can leave it pointing past the last column or row.  Clamp here - the one
    # place every mapping path goes through - so UVs can never land outside the
    # atlas.
    col = max(0, min(max(1, int(atlas_width / tile_w_px)) - 1, col))
    row = max(0, min(max(1, int(atlas_height / tile_h_px)) - 1, row))

    u_start, v_start, span_u, span_v = tile_uv_bounds(
        col, row, tile_w_px, tile_h_px, atlas_width, atlas_height, inset_px,
    )

    num_verts = len(face.loops)
    if num_verts == 0:
        return

    local_uvs = local_uvs if local_uvs is not None else upright_face_uvs(face, matrix_world)
    for loop, (u_local, v_local) in zip(face.loops, local_uvs):
        u_local, v_local = apply_tile_transform(u_local, v_local, rotation, flip_u, flip_v)
        loop[uv_layer].uv = (
            u_start + u_local * span_u,
            v_start + v_local * span_v,
        )


def connected_face_patches(faces):
    """Selected edge-connected components; touching at one vertex is not a patch."""
    remaining = set(faces)
    for seed in faces:
        if seed not in remaining:
            continue
        remaining.remove(seed)
        patch = []
        pending = deque([seed])
        while pending:
            face = pending.popleft()
            patch.append(face)
            for edge in face.edges:
                for neighbour in edge.link_faces:
                    if neighbour in remaining:
                        remaining.remove(neighbour)
                        pending.append(neighbour)
        yield patch


class PatchChart(dict):
    """Normalized UVs plus their original width/height for optional proportional fitting."""

    def __init__(self, values, aspect_ratio=1.0):
        super().__init__(values)
        self.aspect_ratio = float(aspect_ratio)


def fit_patch_chart(chart):
    """Rotate to a compact bounding box, then use both dimensions of the tile."""
    if not chart or not all(math.isfinite(value) for uv in chart.values() for value in uv):
        raise ValueError("Unfold did not produce a valid UV chart")
    # box_fit_2d uses float32 vectors. Centre and normalize in Python first so
    # a valid chart is not lost to a large offset or a very small/large scale.
    origin = next(iter(chart.values()))
    chart = {loop: (uv[0] - origin[0], uv[1] - origin[1])
             for loop, uv in chart.items()}
    extent = max(abs(value) for uv in chart.values() for value in uv)
    if not math.isfinite(extent) or extent == 0.0:
        raise ValueError("Unfold produced a collapsed chart; check the selected faces")
    chart = {loop: (uv[0] / extent, uv[1] / extent) for loop, uv in chart.items()}
    points = [mathutils.Vector(uv) for uv in chart.values()]
    angle = mathutils.geometry.box_fit_2d(points)
    candidates = []
    for turn in (0.0, angle, -angle):
        c, s = math.cos(turn), math.sin(turn)
        rotated = {loop: (c * uv[0] - s * uv[1], s * uv[0] + c * uv[1])
                   for loop, uv in chart.items()}
        u0 = min(uv[0] for uv in rotated.values())
        v0 = min(uv[1] for uv in rotated.values())
        width = max(uv[0] for uv in rotated.values()) - u0
        height = max(uv[1] for uv in rotated.values()) - v0
        candidates.append((width * height, rotated, u0, v0, width, height))
    _, rotated, u0, v0, width, height = min(candidates, key=lambda item: item[0])
    if min(width, height) <= max(width, height) * 1e-6:
        raise ValueError("Unfold produced a collapsed chart; check the selected faces")
    return PatchChart({loop: ((uv[0] - u0) / width, (uv[1] - v0) / height)
                       for loop, uv in rotated.items()}, aspect_ratio=width / height)


def unfold_patch_loop_uvs(faces, matrix_world):
    """Unwrap an isolated copy, keeping the user's Edit Mode and BMesh intact.

    Only the resulting per-corner coordinates are returned. Marked seams are
    copied to the temporary mesh; no geometry or seams are added to the source.
    """
    faces = list(faces)
    selected = set(faces)
    edges = {edge for face in faces for edge in face.edges}
    if not faces:
        raise ValueError("Select faces to unfold")
    if any(sum(face in selected for face in edge.link_faces) > 2 for edge in edges):
        raise ValueError("Unfold needs a manifold patch; split the selection at junctions")
    if not any(edge.seam or sum(face in selected for face in edge.link_faces) == 1 for edge in edges):
        raise ValueError("Closed patches need a UV seam; mark a cut or select an open area")

    vertices = list(dict.fromkeys(vertex for face in faces for vertex in face.verts))
    indices = {vertex: i for i, vertex in enumerate(vertices)}
    # UVs do not depend on object translation. Applying the complete matrix
    # first rounds away small edges far from the world origin. Compute the
    # transformed local differences in Python precision, then normalize before
    # Blender's float32 area tests and unwrap solver see the coordinates.
    linear = matrix_world.to_3x3()
    origin = tuple(vertices[0].co)
    offsets = [tuple(float(vertex.co[i]) - origin[i] for i in range(3))
               for vertex in vertices]
    coordinates = [tuple(sum(float(linear[i][j]) * offset[j] for j in range(3))
                         for i in range(3)) for offset in offsets]
    if not all(math.isfinite(value) for point in coordinates for value in point):
        raise ValueError("Patch contains invalid coordinates or object scale")
    extent = max(abs(value) for point in coordinates for value in point)
    if extent == 0.0:
        raise ValueError("Unfold cannot map a zero-area face; repair the selected geometry")
    points = [mathutils.Vector(tuple(value / extent for value in point)) for point in coordinates]
    # Reject zero-area source faces before the solver can invent a chart.
    for face in faces:
        coordinates = [points[indices[vertex]] for vertex in face.verts]
        area = mathutils.Vector((0.0, 0.0, 0.0))
        for i in range(1, len(coordinates) - 1):
            area += (coordinates[i] - coordinates[0]).cross(coordinates[i + 1] - coordinates[0])
        if area.length_squared == 0.0:
            raise ValueError("Unfold cannot map a zero-area face; repair the selected geometry")

    # Even allocation/setup can fail (for example on a large selection). Own
    # every temporary datablock immediately, before the next allocation starts.
    scene = mesh = obj = None
    override = None
    try:
        scene = bpy.data.scenes.new("__Sprotile_Unfold")
        mesh = bpy.data.meshes.new("__Sprotile_Unfold")
        obj = bpy.data.objects.new("__Sprotile_Unfold", mesh)
        layer = scene.view_layers[0]
        scene.collection.objects.link(obj)
        layer.objects.active = obj
        obj.select_set(True, view_layer=layer)
        override = dict(scene=scene, view_layer=layer, object=obj, active_object=obj,
                        selected_objects=[obj], selected_editable_objects=[obj])
        mesh.from_pydata(points, [], [[indices[vertex] for vertex in face.verts] for face in faces])
        mesh.uv_layers.new(name="UVMap")
        seams = {tuple(sorted(indices[vertex] for vertex in edge.verts)) for edge in edges if edge.seam}
        for edge in mesh.edges:
            edge.use_seam = tuple(sorted(edge.vertices)) in seams
        with bpy.context.temp_override(**override):
            # Disable nested undo steps: only the final Sprotile operator owns
            # the user's undo entry, never these temporary scene operations.
            bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='EDIT')
            with bpy.context.temp_override(edit_object=obj):
                bpy.ops.mesh.select_all('EXEC_DEFAULT', False, action='SELECT')
                result = bpy.ops.uv.unwrap('EXEC_DEFAULT', False, method='ANGLE_BASED',
                                           fill_holes=True, correct_aspect=False, margin=0.0)
            if 'FINISHED' not in result:
                raise ValueError("Could not unfold the patch; mark a UV seam or select a smaller area")
            temp_bm = bmesh.from_edit_mesh(mesh)
            temp_bm.faces.ensure_lookup_table()
            temp_bm.faces.index_update()
            temp_bm.verts.index_update()
            uv_layer = temp_bm.loops.layers.uv.active
            uv_by_corner = {(face.index, loop.vert.index): tuple(loop[uv_layer].uv)
                            for face in temp_bm.faces for loop in face.loops}
            chart = {loop: uv_by_corner[(i, indices[loop.vert])]
                     for i, face in enumerate(faces) for loop in face.loops}
            bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='OBJECT')
    except RuntimeError as exc:
        raise ValueError("Could not unfold the patch; check its faces and UV seams") from exc
    finally:
        try:
            if obj is not None and obj.mode != 'OBJECT':
                with bpy.context.temp_override(**override):
                    bpy.ops.object.mode_set('EXEC_DEFAULT', False, mode='OBJECT')
        finally:
            try:
                if obj is not None:
                    bpy.data.objects.remove(obj, do_unlink=True)
            finally:
                try:
                    if mesh is not None:
                        bpy.data.meshes.remove(mesh)
                finally:
                    if scene is not None:
                        bpy.data.scenes.remove(scene)

    # Blender can report FINISHED while implicitly tearing a closed chart.
    # Only source edges explicitly marked as seams may have discontinuities.
    for edge in edges:
        adjacent = [face for face in edge.link_faces if face in selected]
        if edge.seam or len(adjacent) != 2:
            continue
        for vertex in edge.verts:
            uvs = [chart[next(loop for loop in face.loops if loop.vert == vertex)] for face in adjacent]
            if (mathutils.Vector(uvs[0]) - mathutils.Vector(uvs[1])).length > 1e-4:
                raise ValueError("This patch needs a UV seam; mark a cut or select a smaller open area")
    chart = orient_unfold_chart(fit_patch_chart(chart), faces, matrix_world)
    for face in faces:
        uv = [chart[loop] for loop in face.loops]
        area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(uv, uv[1:] + uv[:1])))
        if area < 1e-10:
            raise ValueError("Unfold collapsed a face; repair the patch or add a UV seam")
    return chart


def orient_unfold_chart(chart, faces, matrix_world):
    """Anchor the solver's free quarter-turn to the same upright surface frame.

    Rotating the completed chart preserves seams, coverage and distortion.
    A patch with no useful planar reference retains the native orientation.
    """
    try:
        reference = patch_vertex_uvs(faces,matrix_world,'SURFACE')
    except ValueError:
        return chart
    candidates = []
    for rotation in (0,90,180,270):
        rotated = {loop:apply_tile_transform(*uv,rotation,False,False) for loop,uv in chart.items()}
        error = math.fsum((uv[0]-reference[loop.vert][0])**2+(uv[1]-reference[loop.vert][1])**2
                          for loop,uv in rotated.items())
        candidates.append((round(error,8),rotation,rotated))
    candidates.sort(key=lambda item:item[:2])
    if candidates[1][0]-candidates[0][0] <= 1e-6*len(chart):
        return chart  # A symmetric/overlapping reference cannot establish up reliably.
    _,rotation,rotated = candidates[0]
    return PatchChart(rotated,aspect_ratio=1/chart.aspect_ratio if rotation%180 else chart.aspect_ratio)


def existing_patch_loop_uvs(faces, uv_layer):
    """Normalize the artist's active UV chart without rotating or unwrapping it.

    Read coordinates per corner, rather than per vertex, so authored seams and
    separately placed UV islands survive.  Aspect is in UV units; the caller
    converts it to texture pixels when Keep Proportions needs the atlas size.
    """
    faces = list(faces)
    if not faces:
        raise ValueError("Select faces to fit their existing UVs")
    if uv_layer is None:
        raise ValueError("Existing UVs needs an active UV map; unwrap or project the patch first")
    chart = {loop: tuple(loop[uv_layer].uv) for face in faces for loop in face.loops}
    if not chart or not all(math.isfinite(value) for uv in chart.values() for value in uv):
        raise ValueError("Existing UVs contains invalid coordinates; repair the selected UVs")
    u0 = min(uv[0] for uv in chart.values())
    v0 = min(uv[1] for uv in chart.values())
    width = max(uv[0] for uv in chart.values()) - u0
    height = max(uv[1] for uv in chart.values()) - v0
    if width <= 0.0 or height <= 0.0:
        raise ValueError("Existing UVs is collapsed; unwrap or project the patch first")
    normalized = {loop: ((uv[0] - u0) / width, (uv[1] - v0) / height)
                  for loop, uv in chart.items()}
    for face in faces:
        uv = [normalized[loop] for loop in face.loops]
        # Either winding is valid, including deliberately mirrored islands.
        # A bow tie with cancelling lobes is ambiguous, just like a line.
        area = abs(sum(a[0] * b[1] - b[0] * a[1]
                       for a, b in zip(uv, uv[1:] + uv[:1])))
        if area == 0.0:
            raise ValueError("Existing UVs has a zero-area or self-crossing face; repair the selected UVs")
    result = PatchChart(normalized, aspect_ratio=width / height)
    result.source_bounds = (u0, v0, width, height)
    return result


def patch_loop_uvs(faces, matrix_world, projection='UNFOLD', view_rotation=None, uv_layer=None):
    """One chart for the selected patch, retaining separate corners at seams."""
    faces = list(faces)
    if projection == 'UNFOLD':
        return unfold_patch_loop_uvs(faces, matrix_world)
    if projection == 'EXISTING':
        return existing_patch_loop_uvs(faces, uv_layer)
    vertices = patch_vertex_uvs(faces, matrix_world, projection, view_rotation)
    return PatchChart({loop: vertices[loop.vert] for face in faces for loop in face.loops},
                      aspect_ratio=vertices.aspect_ratio)


def patch_vertex_uvs(faces, matrix_world, projection='SURFACE', view_rotation=None):
    """One orthographic chart for a patch, with identical UVs at shared vertices.

    SURFACE finds an area-weighted world-space plane, keeping walls upright.
    VIEW uses the viewport's right/up axes, even in a perspective viewport.
    Both fit the combined bounds to 0..1; this is a projection, not an unwrap.
    """
    faces = list(faces)
    vertices = list(dict.fromkeys(vertex for face in faces for vertex in face.verts))
    if not vertices:
        raise ValueError("Select faces to map as a patch")
    # Remove irrelevant translation before float32 matrix math can erase an
    # edge. Normalizing also keeps surface normal calculations stable across
    # very small and very large (including unapplied) object scales.
    linear = matrix_world.to_3x3()
    origin = tuple(vertices[0].co)
    offsets = {vertex: tuple(float(vertex.co[i]) - origin[i] for i in range(3))
               for vertex in vertices}
    coordinates = {vertex: tuple(sum(float(linear[i][j]) * offset[j] for j in range(3))
                                 for i in range(3)) for vertex, offset in offsets.items()}
    if not all(math.isfinite(value) for point in coordinates.values() for value in point):
        raise ValueError("Patch contains invalid coordinates or object scale")
    extent = max(abs(value) for point in coordinates.values() for value in point)
    if extent == 0.0:
        raise ValueError("Patch has no surface area")
    points = {vertex: mathutils.Vector(tuple(value / extent for value in point))
              for vertex, point in coordinates.items()}

    if projection == 'VIEW':
        if view_rotation is None:
            raise ValueError("View projection needs a 3D Viewport")
        axis_u = view_rotation @ mathutils.Vector((1.0, 0.0, 0.0))
        axis_v = view_rotation @ mathutils.Vector((0.0, 1.0, 0.0))
    else:
        normal = mathutils.Vector((0.0, 0.0, 0.0))
        largest = normal.copy()
        for face in faces:
            vertices = list(face.verts)
            origin = points[vertices[0]]
            area_normal = mathutils.Vector((0.0, 0.0, 0.0))
            for i in range(1, len(vertices) - 1):
                area_normal += (points[vertices[i]] - origin).cross(points[vertices[i + 1]] - origin)
            normal += area_normal
            if area_normal.length_squared > largest.length_squared:
                largest = area_normal
        if largest.length_squared == 0.0:
            raise ValueError("Patch has no surface area")
        if normal.length_squared < largest.length_squared * 1e-12:
            normal = largest.copy()
        normal.normalize()
        up = mathutils.Vector((0.0, 0.0, 1.0))
        # Ground-facing slopes keep the ground frame. The former .99 cutoff
        # switched a mere 9-degree ramp into the wall frame and quarter-turned tiles.
        if abs(normal.z) < max(abs(normal.x),abs(normal.y)):
            axis_v = (up - normal * normal.dot(up)).normalized()
            axis_u = axis_v.cross(normal).normalized()
        else:
            right = mathutils.Vector((1.0, 0.0, 0.0))
            axis_u = (right - normal * normal.dot(right)).normalized()
            axis_v = normal.cross(axis_u).normalized()

    origin = next(iter(points.values()))
    projected = {vertex: ((point - origin).dot(axis_u), (point - origin).dot(axis_v))
                 for vertex, point in points.items()}
    u_min = min(uv[0] for uv in projected.values())
    v_min = min(uv[1] for uv in projected.values())
    width = max(uv[0] for uv in projected.values()) - u_min
    height = max(uv[1] for uv in projected.values()) - v_min
    extent = max(width, height)
    # Blender vectors/quaternions use float32; an exactly edge-on view can
    # retain roughly 1e-7 of numerical thickness. Do not stretch that to a tile.
    if not math.isfinite(extent) or min(width, height) <= extent * 1e-6:
        raise ValueError("Patch projects to a line; use Surface projection or turn the view face-on")
    local_uvs = {vertex: ((uv[0] - u_min) / width, (uv[1] - v_min) / height)
                 for vertex, uv in projected.items()}
    # An edge-on diagonal can have nonzero bounds while still having no area.
    area = 0.0
    for face in faces:
        uv = [local_uvs[vertex] for vertex in face.verts]
        area += abs(sum(a[0] * b[1] - b[0] * a[1]
                        for a, b in zip(uv, uv[1:] + uv[:1])))
    if area <= 1e-8:
        raise ValueError("Patch has no projected area; turn the view face-on")
    return PatchChart(local_uvs, aspect_ratio=width / height)


def patch_triangles(faces):
    """Use Blender's mesh tessellation without changing source topology."""
    if all(len(face.loops) == 3 for face in faces):
        return [tuple(face.loops) for face in faces]
    temporary = bmesh.new()
    try:
        vertices = {v: temporary.verts.new(v.co) for v in dict.fromkeys(v for face in faces for v in face.verts)}
        lookup = {}
        for face in faces:
            copy = temporary.faces.new([vertices[v] for v in face.verts])
            original = {vertices[loop.vert]: loop for loop in face.loops}
            lookup[copy] = original
        temporary.normal_update()
        return [tuple(lookup[tri[0].face][loop.vert] for loop in tri)
                for tri in temporary.calc_loop_triangles()]
    finally:
        temporary.free()


def uv_triangle_area(triangle, coordinates):
    a, b, c = (coordinates[loop] for loop in triangle)
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def rectangle_patch_chart(faces, chart, marked_corners=None):
    """Map one disk boundary to a rectangle and solve a positive-weight interior.

    Four ordered boundary vertices become corners. Tessellation ears must be
    corners, otherwise their triangles would collapse onto a straight side.
    Unsupported topology/UV cuts cancel before touching the user's mesh.
    """
    faces = list(faces)
    if getattr(chart, 'rectangular', False):
        return chart
    selected = set(faces)
    vertices = list(dict.fromkeys(v for face in faces for v in face.verts))
    edges = {edge for face in faces for edge in face.edges}
    if not faces or len(vertices)-len(edges)+len(faces) != 1:
        raise ValueError("Fit Rectangle needs one connected patch without holes; select a smaller patch")
    if len(list(connected_face_patches(faces))) != 1:
        raise ValueError("Fit Rectangle needs one connected patch; map disconnected islands separately")
    outgoing, incoming, boundary_edges = {}, {}, set()
    for face in faces:
        for loop in face.loops:
            linked = [f for f in loop.edge.link_faces if f in selected]
            if len(linked) > 2:
                raise ValueError("Fit Rectangle needs a manifold patch")
            if len(linked) == 2:
                other = next(l for l in linked[0 if linked[1] == face else 1].loops if l.edge == loop.edge)
                if other.vert == loop.vert:
                    raise ValueError("Fit Rectangle needs consistent face winding; recalculate normals first")
                continue
            a, b = loop.vert, loop.link_loop_next.vert
            if a in outgoing or b in incoming:
                raise ValueError("Fit Rectangle needs a single boundary without touching branches")
            outgoing[a], incoming[b] = b, a
            boundary_edges.add(frozenset((a, b)))
    if len(outgoing) < 4 or set(outgoing) != set(incoming):
        raise ValueError("Fit Rectangle needs at least four boundary vertices")
    points = {}
    for face in faces:
        for loop in face.loops:
            uv = tuple(chart[loop])
            if not all(math.isfinite(x) for x in uv):
                raise ValueError("Fit Rectangle needs finite UV coordinates")
            if loop.vert in points and max(abs(a-b) for a,b in zip(points[loop.vert],uv)) > 1e-5:
                raise ValueError("Fit Rectangle needs one continuous UV chart; split at UV seams or use Surface")
            points[loop.vert] = uv
    low = tuple(min(uv[i] for uv in points.values()) for i in (0,1))
    span = tuple(max(uv[i] for uv in points.values())-low[i] for i in (0,1))
    if min(span) <= max(span)*1e-8:
        raise ValueError("Fit Rectangle needs a chart with width and height")
    points = {v: tuple((uv[i]-low[i])/span[i] for i in (0,1)) for v,uv in points.items()}
    start = min(outgoing, key=lambda v: (points[v], tuple(v.co)))
    boundary, visited, current = [], set(), start
    while current not in visited:
        boundary.append(current)
        visited.add(current)
        current = outgoing[current]
    if current != start or len(boundary) != len(outgoing):
        raise ValueError("Fit Rectangle needs one boundary; holes and separate islands cannot fill one tile")
    signed = sum(points[a][0]*points[b][1]-points[b][0]*points[a][1]
                 for a,b in zip(boundary,boundary[1:]+boundary[:1]))
    if abs(signed) <= 1e-10:
        raise ValueError("Fit Rectangle cannot use an overlapping or collapsed chart")
    orientation = 1 if signed > 0 else -1
    if orientation < 0:
        boundary.reverse()
    triangles = patch_triangles(faces)
    normalized = {loop: points[loop.vert] for face in faces for loop in face.loops}
    if any(uv_triangle_area(tri, normalized)*orientation <= 1e-12 for tri in triangles):
        raise ValueError("Fit Rectangle needs an unfolded chart without flipped or collapsed triangles")
    adjacency = {v:set() for v in vertices}
    required = set()
    for tri in triangles:
        a,b,c = (loop.vert for loop in tri)
        for v,w in ((a,b),(b,c),(c,a)):
            adjacency[v].add(w);adjacency[w].add(v)
        for v,w,z in ((a,b,c),(b,c,a),(c,a,b)):
            if frozenset((v,w)) in boundary_edges and frozenset((w,z)) in boundary_edges:
                required.add(w)
    if len(required) > 4:
        raise ValueError("Fit Rectangle needs more than four corners for this triangulation; add interior geometry or split the patch")
    corners = ((0.0,0.0),(1.0,0.0),(1.0,1.0),(0.0,1.0))
    count = len(boundary)
    def cost(vertex, corner):
        return sum((a-b)**2 for a,b in zip(points[vertex],corner))
    starts = sorted(range(count),key=lambda i:(cost(boundary[i],corners[0]),points[boundary[i]]))[:32]
    starts = sorted(set(starts) | {i for i,v in enumerate(boundary) if v in required})
    candidates = []
    for offset in (starts if marked_corners is None else ()):
        ring = boundary[offset:]+boundary[:offset]
        # Ordered dynamic programming: exactly four corners, including every ear.
        dp = {1:(cost(ring[0],corners[0]),(0,))}
        for i,vertex in enumerate(ring[1:],1):
            previous = dp
            dp = {} if vertex in required else dict(previous)
            for size,(score,indices) in previous.items():
                if size == 4:
                    continue
                candidate = (score+cost(vertex,corners[size]),indices+(i,))
                if size+1 not in dp or candidate < dp[size+1]:
                    dp[size+1] = candidate
        if 4 in dp:
            candidates.append((dp[4][0],offset,dp[4][1]))
    if marked_corners is not None:
        if len(marked_corners)!=4 or len(set(marked_corners))!=4 or any(v not in outgoing for v in marked_corners):
            raise ValueError('Marked corners must be four different vertices on this patch boundary')
        if not required.issubset(set(marked_corners)):
            raise ValueError('These corners would collapse boundary triangles; use Automatic or add interior geometry')
        offset=boundary.index(marked_corners[0]);indices=tuple((boundary.index(v)-offset)%count for v in marked_corners)
        if not (indices[0]==0<indices[1]<indices[2]<indices[3]):
            raise ValueError('Mark BL, BR, TR, TL in boundary order; crossing or mirrored corners cannot be fitted safely')
        candidates=[(0.,offset,indices)]
    if not candidates:
        raise ValueError("Fit Rectangle could not find four safe boundary corners")
    fixed = set(boundary)
    interior = [v for v in vertices if v not in fixed]
    indices = {v:i for i,v in enumerate(interior)}
    neighbours = [[indices[w] for w in adjacency[v] if w in indices] for v in interior]
    degrees = [len(adjacency[v]) for v in interior]

    def solve(values, axis):
        if not interior:
            return
        rhs = [sum(values[w][axis] for w in adjacency[v] if w in fixed) for v in interior]
        x = [points[v][axis] for v in interior]
        def multiply(vector):
            return [degrees[i]*value-sum(vector[j] for j in neighbours[i]) for i,value in enumerate(vector)]
        def dot(a,b):
            return math.fsum(x*y for x,y in zip(a,b))
        residual = [b-a for b,a in zip(rhs,multiply(x))]
        z = [r/d for r,d in zip(residual,degrees)]
        direction = list(z);rz = dot(residual,z)
        tolerance = 1e-20*max(1.0,dot(rhs,rhs))
        for _ in range(min(4096,4*len(interior)+64)):
            if dot(residual,residual) <= tolerance:
                break
            product = multiply(direction)
            denominator = dot(direction,product)
            if denominator <= 0:
                raise ValueError("Fit Rectangle could not solve the interior; split the patch")
            alpha = rz/denominator
            x = [a+alpha*b for a,b in zip(x,direction)]
            residual = [a-alpha*b for a,b in zip(residual,product)]
            z = [r/d for r,d in zip(residual,degrees)]
            new_rz = dot(residual,z)
            beta = new_rz/rz
            direction = [a+beta*b for a,b in zip(z,direction)]
            rz = new_rz
        else:
            raise ValueError("Fit Rectangle did not converge; select a smaller patch")
        for vertex,value in zip(interior,x):
            values[vertex][axis] = value

    for _score,offset,anchors in sorted(candidates):
        ring = boundary[offset:]+boundary[:offset]
        values = {v:[0.0,0.0] for v in vertices}
        valid = True
        for side in range(4):
            begin,end = anchors[side], (anchors[side+1] if side < 3 else count)
            segment = ring[begin:end+1] if side < 3 else ring[begin:]+[ring[0]]
            lengths = [math.hypot(points[b][0]-points[a][0],points[b][1]-points[a][1])
                       for a,b in zip(segment,segment[1:])]
            if not lengths or min(lengths) <= 1e-12:
                valid = False;break
            distance,total = 0.0,sum(lengths)
            a,b = corners[side],corners[(side+1)%4]
            for i,vertex in enumerate(segment[:-1]):
                t = distance/total
                values[vertex] = [a[j]+(b[j]-a[j])*t for j in (0,1)]
                distance += lengths[i]
        if not valid:
            continue
        solve(values,0);solve(values,1)
        result = PatchChart({loop:tuple(values[loop.vert]) for face in faces for loop in face.loops})
        areas = [uv_triangle_area(tri,result)*orientation for tri in triangles]
        if min(areas) <= 1e-12 or abs(sum(areas)-2.0) > 1e-6:
            continue
        result.rectangular = True
        result.triangles = triangles
        result.orientation = orientation
        return result
    raise ValueError("Fit Rectangle would collapse or flip triangles; add interior geometry or split the patch")


def patch_tile_uvs(faces, local_uvs, col, row, tile_w_px, tile_h_px,
                   atlas_width, atlas_height, rotation=0, flip_u=False,
                   flip_v=False, inset_px=0.0, projection='SURFACE', fit_mode='FILL'):
    """Plan the actual float32 destination without touching a UV layer."""
    faces = list(faces)
    validate_tile_dimensions(tile_w_px, tile_h_px, atlas_width, atlas_height)
    if fit_mode == 'RECTANGLE':
        local_uvs = rectangle_patch_chart(faces, local_uvs,getattr(local_uvs,'rectangle_corners',None))
    if projection == 'EXISTING':
        # Reusing a chart must not apply the same latched rotation or mirror
        # again on every tile swap. Edit its orientation in the UV Editor.
        rotation, flip_u, flip_v = 0, False, False
    col = max(0, min(max(1, int(atlas_width / tile_w_px)) - 1, col))
    row = max(0, min(max(1, int(atlas_height / tile_h_px)) - 1, row))
    u_start, v_start, span_u, span_v = tile_uv_bounds(
        col, row, tile_w_px, tile_h_px, atlas_width, atlas_height, inset_px)
    scale_u = scale_v = 1.0
    if fit_mode == 'KEEP_SHAPE':
        ratio = getattr(local_uvs, 'aspect_ratio', 1.0)
        if not math.isfinite(ratio) or ratio <= 0:
            raise ValueError("Patch proportions must be finite and positive")
        if int(rotation) % 180 == 90:
            ratio = 1.0 / ratio
        target = (span_u * atlas_width) / (span_v * atlas_height)
        if ratio > target:
            scale_v = target / ratio
        else:
            scale_u = ratio / target
    result = {}
    for face in faces:
        for loop in face.loops:
            u, v = apply_tile_transform(*local_uvs[loop], rotation, flip_u, flip_v)
            u = (u - 0.5) * scale_u + 0.5
            v = (v - 0.5) * scale_v + 0.5
            result[loop] = tuple(mathutils.Vector((u_start + u * span_u, v_start + v * span_v)))
    if not all(math.isfinite(value) for uv in result.values() for value in uv):
        raise ValueError("Patch destination contains invalid UV coordinates")
    if fit_mode == 'RECTANGLE':
        orientation = local_uvs.orientation * (-1 if flip_u != flip_v else 1)
        if any(uv_triangle_area(tri,result)*orientation <= 0 for tri in local_uvs.triangles):
            raise ValueError("Fit Rectangle would collapse at this atlas precision; reduce inset or use a larger tile")
    if projection in {'UNFOLD', 'EXISTING'}:
        for face in faces:
            uv = [result[loop] for loop in face.loops]
            u0, v0 = uv[0]
            area = abs(sum((a[0] - u0) * (b[1] - v0) - (b[0] - u0) * (a[1] - v0)
                           for a, b in zip(uv, uv[1:] + uv[:1])))
            if area == 0.0:
                raise ValueError("Mapped UVs would collapse a face; reduce inset, use Fill Tile, or select a smaller area")
    return result


def map_patch_to_tile(faces, uv_layer, matrix_world, col, row,
                      tile_w_px, tile_h_px, atlas_width, atlas_height,
                      rotation=0, flip_u=False, flip_v=False, inset_px=0.0,
                      projection='SURFACE', view_rotation=None, local_uvs=None,
                      fit_mode='FILL'):
    """Fit one whole patch into a tile; the inset belongs to its outside bounds."""
    faces = list(faces)
    validate_tile_dimensions(tile_w_px, tile_h_px, atlas_width, atlas_height)
    if local_uvs is None:
        if projection == 'EXISTING':
            local_uvs = patch_loop_uvs(faces, matrix_world, projection, view_rotation, uv_layer=uv_layer)
            local_uvs.aspect_ratio *= atlas_width / atlas_height
        else:
            local_uvs = patch_loop_uvs(faces, matrix_world, projection, view_rotation)
    coordinates = patch_tile_uvs(faces, local_uvs, col, row, tile_w_px, tile_h_px,
                                  atlas_width, atlas_height, rotation, flip_u, flip_v,
                                  inset_px, projection, fit_mode)
    for face in faces:
        for loop in face.loops:
            loop[uv_layer].uv = coordinates[loop]


def validate_plain_material_uv(obj, bm, material):
    """Only remove a blend automatically when painting the restored shader's UVs."""
    active = bm.loops.layers.uv.active
    if material.get(SHARED_MATERIAL_TAG):
        texture = shared_nodes(material).get('original')
    else:
        image = image_from_material(material)
        candidates = [node for node in material.node_tree.nodes
                      if node.type=='TEX_IMAGE' and node.image==image and node.outputs['Color'].is_linked] if material.node_tree else []
        texture = candidates[0] if len(candidates)==1 else None
    if texture is None or texture.type!='TEX_IMAGE':
        raise ValueError('Cannot identify the original atlas UV input; restore the source atlas material before painting')
    required = next((layer.name for layer in obj.data.uv_layers if layer.active_render), None)
    vector = texture.inputs['Vector']
    if vector.is_linked:
        source = vector.links[0].from_node
        if source.type=='UVMAP':required = source.uv_map or required
        elif not (source.type=='TEX_COORD' and vector.links[0].from_socket.name=='UV'):
            raise ValueError('This atlas uses a custom coordinate input; remove the blend and choose the original UV layout before painting')
    if active is None or active.name!=required:
        raise ValueError('Material reads UV map "'+str(required)+'"; activate that original UV map before painting over the blend')


def plain_paint_binding(obj, bm, face):
    """Validate replacing a visible blend with ordinary atlas mapping."""
    active = bm.loops.layers.uv.active
    if active is not None and active.name in BLEND_UV_NAMES+(SHARED_FACTOR_UV,SHARED_EDGE_UV):
        raise ValueError('Select the original UV map before ordinary painting; blend UV maps are internal')
    material = obj.material_slots[face.material_index].material if face.material_index < len(obj.material_slots) else None
    if material is None:
        return False, face.material_index
    if material.get('sprotile_blend_material'):
        history = bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL)
        slot = face[history]-1 if history is not None else -1
        if not 0 <= slot < len(obj.material_slots):
            raise ValueError('This separate blend has no valid original material; assign the source atlas material before painting')
        original = obj.material_slots[slot].material
        if (original is None or original.get('sprotile_blend_material')
                or obj.material_slots[slot].link != 'DATA'
                or image_from_material(original) != image_from_material(material)):
            raise ValueError('Restore the source atlas material before painting over this separate blend')
        validate_plain_material_uv(obj,bm,original)
        return True, slot
    if material.get(SHARED_MATERIAL_TAG):
        membership = bm.faces.layers.int.get(SHARED_PATCH_ID)
        factor = bm.loops.layers.uv.get(SHARED_FACTOR_UV)
        enabled = (membership is not None and face[membership] > 0) or (
            factor is not None and any(loop[factor].uv.y != 0 for loop in face.loops))
        if enabled:validate_plain_material_uv(obj,bm,material)
        return bool(enabled), face.material_index
    return False, face.material_index


def clear_painted_blend(bm, face, binding):
    if not binding[0]:
        return
    face.material_index = binding[1]
    for name in (SHARED_PATCH_ID, BLEND_ORIGINAL_MATERIAL):
        layer = bm.faces.layers.int.get(name)
        if layer is not None:face[layer] = 0
    factor = bm.loops.layers.uv.get(SHARED_FACTOR_UV)
    if factor is not None:
        for loop in face.loops:loop[factor].uv = (0.0,0.0)


def paint_blend_snapshot(bm, face):
    metadata = {name:face[layer] for name in (SHARED_PATCH_ID,BLEND_ORIGINAL_MATERIAL)
                for layer in (bm.faces.layers.int.get(name),) if layer is not None}
    factor = bm.loops.layers.uv.get(SHARED_FACTOR_UV)
    return face.material_index, metadata, [tuple(loop[factor].uv) for loop in face.loops] if factor else None


def map_selected_patches_to_active(context):
    """Plan every chart first, so an invalid patch cancels without partial edits."""
    scene = context.scene
    projection = scene.sprotile_patch_projection
    view_rotation = None
    if projection == 'VIEW':
        rv3d = get_region_3d(context.area)
        if rv3d is None or is_quad_view(context.area):
            raise ValueError("View projection needs a single 3D Viewport; use Surface in Quad View")
        view_rotation = rv3d.view_rotation.copy()

    plans = []
    existing_groups = defaultdict(list)
    seen_meshes = set()
    bindings = {}
    tile_dimensions = get_tile_dims(scene)
    for obj in mapping_edit_mesh_objects(context):
        if obj.data.as_pointer() in seen_meshes:
            continue
        seen_meshes.add(obj.data.as_pointer())
        bm = bmesh.from_edit_mesh(obj.data)
        bm.faces.index_update()
        by_atlas = defaultdict(list)
        images = {}
        slot_images = {}
        for face in bm.faces:
            if not face.select or face.hide:
                continue
            bindings[(obj.data.as_pointer(),face.index)] = plain_paint_binding(obj,bm,face)
            if face.material_index not in slot_images:
                image = atlas_for_material_index(obj, face.material_index)
                dimensions = image_size(image)
                if image is None or min(dimensions) <= 0:
                    raise ValueError("Each selected patch needs a material with a loaded atlas image")
                validate_tile_dimensions(*tile_dimensions, *dimensions)
                slot_images[face.material_index] = image
            image = slot_images[face.material_index]
            key = image.as_pointer()
            images[key] = image
            by_atlas[key].append(face)
        for key, faces in by_atlas.items():
            image = images[key]
            if projection == 'EXISTING':
                chart = patch_loop_uvs(faces, obj.matrix_world, projection,
                                      uv_layer=bm.loops.layers.uv.active)
                coordinates = [[chart[loop] for loop in face.loops] for face in faces]
                existing_groups[key].append((obj, bm, faces, image, coordinates, chart.source_bounds))
                continue
            for patch in connected_face_patches(faces):
                # Validate before adding a UV layer or changing any mesh.
                chart = patch_loop_uvs(patch, obj.matrix_world, projection, view_rotation)
                # Creating the first UV layer can relocate BMLoop customdata.
                # Cache plain values in face-loop order, never old loop keys.
                coordinates = [[chart[loop] for loop in face.loops] for face in patch]
                plans.append((obj, bm, patch, image, coordinates,
                              getattr(chart, 'aspect_ratio', 1.0)))

    # Existing UVs already supplies a common coordinate system. Retain one
    # layout per atlas across selected islands and separate objects, rather
    # than stretching each disconnected panel into a fresh copy of the tile.
    for entries in existing_groups.values():
        u0 = min(entry[5][0] for entry in entries)
        v0 = min(entry[5][1] for entry in entries)
        width = max((entry[5][0] - u0) + entry[5][2] for entry in entries)
        height = max((entry[5][1] - v0) + entry[5][3] for entry in entries)
        atlas_width, atlas_height = image_size(entries[0][3])
        aspect_ratio = (width / height) * (atlas_width / atlas_height)
        for obj, bm, faces, image, coordinates, bounds in entries:
            chart_u0, chart_v0, chart_width, chart_height = bounds
            coordinates = [[(((chart_u0 - u0) + uv[0] * chart_width) / width,
                             ((chart_v0 - v0) + uv[1] * chart_height) / height)
                            for uv in values] for values in coordinates]
            plans.append((obj, bm, faces, image, coordinates, aspect_ratio))

    tile_w_px, tile_h_px = get_tile_dims(scene)
    rotation, flip_u, flip_v = get_tile_transform(scene)
    # Validate the stored precision of every destination before allocating
    # even the first source UV layer or changing a previously planned mesh.
    destinations = []
    for obj, bm, patch, image, coordinates, aspect_ratio in plans:
        chart = PatchChart({loop: uv for face, values in zip(patch, coordinates)
                            for loop, uv in zip(face.loops, values)}, aspect_ratio=aspect_ratio)
        if scene.sprotile_patch_fit=='RECTANGLE' and scene.sprotile_rectangle_corner_mode=='MARKED':
            chart.rectangle_corners=read_rectangle_corners(obj.data,bm,patch)
        target_uvs = patch_tile_uvs(patch, chart, scene.sprotile_active_col, scene.sprotile_active_row,
                       tile_w_px, tile_h_px, *image_size(image), rotation, flip_u, flip_v,
                       get_uv_inset(scene), projection, scene.sprotile_patch_fit)
        destinations.append([(face.index, [target_uvs[loop] for loop in face.loops]) for face in patch])
    changed = {}
    for (obj, bm, patch, image, coordinates, aspect_ratio), destination in zip(plans, destinations):
        uv_layer = bm.loops.layers.uv.verify()
        # First UV allocation may relocate loop wrappers. Retain only indices
        # and validated numeric coordinates across it, then use fresh loops.
        bm.faces.ensure_lookup_table()
        for index, values in destination:
            clear_painted_blend(bm,bm.faces[index],bindings[(obj.data.as_pointer(),index)])
            for loop, uv in zip(bm.faces[index].loops, values):
                loop[uv_layer].uv = uv
        _recent_tiles.remember(scene, image, scene.sprotile_active_col, scene.sprotile_active_row)
        changed[obj.data.as_pointer()] = obj.data
    for mesh in changed.values():
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    if plans:
        tag_redraw_view3d()
    return bool(plans)


def map_selected_faces_to_active(context, mapping_mode=None):
    """Map the selected faces of every mesh in Edit Mode to the active tile.

    Faces are grouped by material slot so a selection spanning two atlases is
    mapped against the correct one for each face.
    """
    scene = context.scene
    mode = mapping_mode or scene.sprotile_mapping_mode
    if mode == 'PATCH':
        return map_selected_patches_to_active(context)
    col = scene.sprotile_active_col
    row = scene.sprotile_active_row
    tile_w_px, tile_h_px = get_tile_dims(scene)
    rotation, flip_u, flip_v = get_tile_transform(scene)
    inset_px = get_uv_inset(scene)

    plans = []
    seen_meshes = set()
    for obj in mapping_edit_mesh_objects(context):
        me = obj.data
        if me.as_pointer() in seen_meshes:
            continue
        seen_meshes.add(me.as_pointer())
        bm = bmesh.from_edit_mesh(me)
        selected = [f for f in bm.faces if f.select and not f.hide]
        if not selected:
            continue

        by_material = defaultdict(list)
        bindings = {}
        for face in selected:
            bindings[face] = plain_paint_binding(obj,bm,face)
            by_material[face.material_index].append(face)

        orientation = paint_orientation_matrix(obj)
        for material_index, faces in by_material.items():
            image = atlas_for_material_index(obj, material_index)
            if image is None or min(image_size(image)) <= 0:
                raise ValueError("Each selected face needs a material with a loaded atlas image")
            atlas_width, atlas_height = image_size(image)
            validate_tile_dimensions(tile_w_px, tile_h_px, atlas_width, atlas_height)
            coordinates = [upright_face_uvs(face, orientation) for face in faces]
            plans.append((me, bm, faces, image, atlas_width, atlas_height, coordinates, [bindings[f] for f in faces]))

    changed = {}
    for me, bm, faces, image, atlas_width, atlas_height, coordinates, bindings in plans:
        uv_layer = bm.loops.layers.uv.verify()
        for face, local_uvs, binding in zip(faces, coordinates, bindings):
            clear_painted_blend(bm,face,binding)
            map_face_to_tile(face, uv_layer, col, row, tile_w_px, tile_h_px,
                             atlas_width, atlas_height, rotation, flip_u, flip_v,
                             inset_px=inset_px, local_uvs=local_uvs)
        _recent_tiles.remember(scene, image, col, row)
        changed[me.as_pointer()] = me
    for me in changed.values():
        bmesh.update_edit_mesh(me, loop_triangles=False, destructive=False)
    if plans:
        tag_redraw_view3d()
    return bool(plans)


def area_is_alive(area):
    """True while `area` still exists somewhere in the file.

    Comparing bpy_struct wrappers only compares the underlying pointer, so this
    stays safe even for an area that has already been closed.
    """
    if area is None:
        return False
    try:
        for screen in bpy.data.screens:
            for other in screen.areas:
                if other == area:
                    return other.type == 'VIEW_3D'
    except Exception:
        return False
    return False


def get_window_region(area):
    if area is None:
        return None
    try:
        for region in area.regions:
            if region.type == 'WINDOW' and region.width > 0 and region.height > 0:
                return region
    except Exception:
        return None
    return None


def is_quad_view(area):
    """True when the viewport is split into four views sharing one region.

    The brush projects through a single view matrix, so in Quad View it would
    raycast with the wrong one and paint faces nowhere near the cursor.  Better
    to say so than to silently misbehave.
    """
    try:
        space = area.spaces.active
        return bool(space is not None and space.type == 'VIEW_3D'
                    and len(space.region_quadviews) > 0)
    except Exception:
        return False


def get_region_3d(area):
    """Fetch the view matrix holder fresh - never cache it across events."""
    try:
        space = area.spaces.active
        if space is not None and space.type == 'VIEW_3D':
            return space.region_3d
    except Exception:
        return None
    return None


# ---------------------------------------------------------------------------
# Sprotile Map Selected Operator (Bound to Keymap)
# ---------------------------------------------------------------------------

class MESH_OT_sprotile_map_selected(bpy.types.Operator):
    """Map currently selected faces in the 3D Viewport to the active texture tile"""
    bl_idname = "mesh.sprotile_map_selected"
    bl_label = "Sprotile Map Selected"
    bl_options = {'REGISTER', 'UNDO'}

    mapping_mode: EnumProperty(
        name="Mapping",
        items=[('DEFAULT', "Use Sidebar Mode", "Use the current selection mapping mode"),
               ('PER_FACE', "Per Face", "Map a separate tile onto every selected face"),
               ('PATCH', "Patch", "Unfold or project each connected selection across one tile")],
        default='DEFAULT',
    )

    @classmethod
    def poll(cls, context):
        return is_editable_mesh(context.active_object)

    def execute(self, context):
        mode = context.scene.sprotile_mapping_mode if self.mapping_mode == 'DEFAULT' else self.mapping_mode
        try:
            mapped = map_selected_faces_to_active(context, mode)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if not mapped:
            self.report({'WARNING'}, "Ensure a mesh is in Edit Mode, faces are selected, and material has a texture.")
            return {'CANCELLED'}
        self.report({'INFO'}, "Mapped connected patches to active tile" if mode == 'PATCH'
                    else "Mapped selected faces to active tile")
        return {'FINISHED'}


class MESH_OT_sprotile_map_patch(bpy.types.Operator):
    """Fit an existing UV layout, or unfold/project selected connected faces (experimental)"""
    bl_idname = "mesh.sprotile_map_patch"
    bl_label = "Map as Patch"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return is_editable_mesh(context.active_object)

    def execute(self, context):
        try:
            mapped = map_selected_faces_to_active(context, 'PATCH')
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if not mapped:
            self.report({'WARNING'}, "Select faces with an atlas material in Edit Mode")
            return {'CANCELLED'}
        self.report({'INFO'}, "Mapped connected patches to active tile")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Tile transform operators (keymap-able; nothing is bound by default so that
# R, X and Y keep their normal meaning in the viewport)
# ---------------------------------------------------------------------------

class MESH_OT_sprotile_rotate(bpy.types.Operator):
    """Rotate the tile that gets painted, in 90 degree steps"""
    bl_idname = "mesh.sprotile_rotate"
    bl_label = "Sprotile Rotate Tile"
    bl_options = {'REGISTER'}

    steps: IntProperty(
        name="Steps",
        description="Number of 90 degree steps; negative rotates the other way",
        default=1,
    )

    def execute(self, context):
        cycle_rotation(context.scene, self.steps)
        tag_redraw_view3d()
        return {'FINISHED'}


class MESH_OT_sprotile_flip(bpy.types.Operator):
    """Mirror the tile that gets painted"""
    bl_idname = "mesh.sprotile_flip"
    bl_label = "Sprotile Flip Tile"
    bl_options = {'REGISTER'}

    axis: EnumProperty(
        name="Axis",
        items=[('U', "U", "Mirror horizontally"), ('V', "V", "Mirror vertically")],
        default='U',
    )

    def execute(self, context):
        scene = context.scene
        if self.axis == 'U':
            scene.sprotile_flip_u = not scene.sprotile_flip_u
        else:
            scene.sprotile_flip_v = not scene.sprotile_flip_v
        tag_redraw_view3d()
        return {'FINISHED'}


class MESH_OT_sprotile_reset_transform(bpy.types.Operator):
    """Clear rotation and both flips"""
    bl_idname = "mesh.sprotile_reset_transform"
    bl_label = "Sprotile Reset Tile Orientation"
    bl_options = {'REGISTER'}

    def execute(self, context):
        scene = context.scene
        scene.sprotile_rotation = '0'
        scene.sprotile_flip_u = False
        scene.sprotile_flip_v = False
        tag_redraw_view3d()
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Persistent Preview Background Helper Operator
# ---------------------------------------------------------------------------

def remember_preview_view(preview):
    key = getattr(preview, 'view_key', None)
    if key is not None:
        if key not in _preview_views and len(_preview_views) >= 64:
            _preview_views.pop(next(iter(_preview_views)))
        _preview_views[key] = (preview.zoom, preview.offset_x, preview.offset_y)


def set_preview_image(preview, scene, image):
    width, height = image_size(image)
    key = (scene.session_uid, image.session_uid, width, height) if image is not None else None
    if key != getattr(preview, 'view_key', None):
        remember_preview_view(preview)
        preview.zoom, preview.offset_x, preview.offset_y = _preview_views.get(key, (1.0, 0.0, 0.0))
        preview.view_key = key
    preview.image = image
    preview.atlas_width, preview.atlas_height = width, height


def visible_atlas_grid(rect, tile_width, tile_height, cols, rows, rows_total, clip):
    """Generate only visible lines, omitting an unreadably dense zoomed-out grid."""
    if min(tile_width, tile_height) < 4.0:
        return ()
    x0, y0, x1, y1 = clip
    left, top = rect[0], rect[1] + rect[3]
    bottom, right = top - rows*tile_height, left + cols*tile_width
    lo_x, hi_x, lo_y, hi_y = max(left,x0), min(right,x1), max(bottom,y0), min(top,y1)
    if lo_x > hi_x or lo_y > hi_y:
        return ()
    result = []
    for i in range(max(0,math.ceil((lo_x-left)/tile_width)), min(cols,math.floor((hi_x-left)/tile_width))+1):
        x = left + i*tile_width
        result.extend(((x,lo_y),(x,hi_y)))
    for i in range(max(0,math.ceil((top-hi_y)/tile_height)), min(rows,math.floor((top-lo_y)/tile_height))+1):
        y = top - i*tile_height
        result.extend(((lo_x,y),(hi_x,y)))
    return tuple(result)


class MESH_OT_sprotile_preview_helper(bpy.types.Operator):
    """Manages the persistent texture atlas sidebar and its zoom/pan/click interactions"""
    bl_idname = "mesh.sprotile_preview_helper"
    bl_label = "Sprotile Preview Helper"
    bl_options = {'INTERNAL'}

    # -- lifecycle ----------------------------------------------------------

    def invoke(self, context, event):
        global _preview_operator, _preview_draw_handle

        if _preview_operator is not None:
            return {'CANCELLED'}
        if context.area is None or context.area.type != 'VIEW_3D':
            self.report({'ERROR'}, "Start the Sprotile preview from a 3D Viewport")
            return {'CANCELLED'}

        self.area = context.area
        self.stop_requested = False
        self.is_panning = False
        self.panel_drag = None
        self.pan_start_x = 0
        self.pan_start_y = 0
        self.hover_col = -1
        self.hover_row = -1
        self.mouse_pos = (-1, -1)
        self.image = None
        self.atlas_width = 0
        self.atlas_height = 0
        self.last_click_time = 0.0
        self.last_click_tile = (-1, -1)
        self.draw_handle = None

        # View state lives on the operator, not on the Scene: writing Scene
        # properties on every scroll/pan event dirtied the file and fought
        # with the undo system.
        self.zoom = 1.0
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.view_key = None
        self.grid_key = None
        self.grid_batch = None
        set_preview_image(self, context.scene, resolve_atlas_image(context.active_object))

        self.draw_handle = bpy.types.SpaceView3D.draw_handler_add(
            self.draw_callback, (), 'WINDOW', 'POST_PIXEL'
        )
        _preview_draw_handle = self.draw_handle
        _preview_operator = self

        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def finish(self, context=None):
        global _preview_operator, _preview_draw_handle
        remember_preview_view(self)
        self.grid_batch = None
        self.grid_key = None
        if getattr(self, 'draw_handle', None) is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self.draw_handle, 'WINDOW')
            except Exception:
                pass
            if _preview_draw_handle is self.draw_handle:
                _preview_draw_handle = None
            self.draw_handle = None
        if _preview_operator is self:
            _preview_operator = None
        self.panel_drag = None
        self.image = None
        tag_redraw_view3d()

    def cancel(self, context):
        # Called by Blender whenever the modal operator is torn down for us.
        self.finish(context)

    # -- layout -------------------------------------------------------------

    def atlas_rect(self, scene, region):
        """Where the atlas image is drawn: (x, y, w, h) or None.

        Single source of truth so hit testing and drawing can never drift.
        """
        if self.atlas_width <= 0 or self.atlas_height <= 0:
            return None

        left, width, top = preview_panel_rect(scene, region)
        margin = 20
        max_w = max(1.0, width - margin * 2)
        max_h = max(1.0, top - margin * 2)

        aspect = self.atlas_width / self.atlas_height
        base_w = max_w
        base_h = base_w / aspect
        if base_h > max_h:
            base_h = max_h
            base_w = base_h * aspect

        display_width = base_w * self.zoom
        display_height = base_h * self.zoom
        if display_width <= 0.0 or display_height <= 0.0:
            return None

        center_x = left + (width / 2.0)
        center_y = top / 2.0
        start_x = center_x - (display_width / 2.0) + self.offset_x
        start_y = center_y - (display_height / 2.0) + self.offset_y
        return start_x, start_y, display_width, display_height

    def tile_metrics(self, scene, rect):
        """Tile geometry on screen: (cols, rows, rows_total, tile_w, tile_h).

        Tiles are drawn at their true size relative to the atlas, anchored to
        its left and top edges - matching exactly what map_face_to_tile() does
        in UV space.  The grid used to be stretched to fill the whole image
        instead, so on an atlas whose size is not an exact multiple of the tile
        size the picker drew tile boundaries where the UV maths did not agree,
        and clicking selected the wrong tile.

        `rows_total` is deliberately fractional: row 0 sits flush against the
        top of the atlas and any remainder falls off the bottom, which is the
        convention the UV mapping and the pipette both already use.
        """
        if self.atlas_width <= 0 or self.atlas_height <= 0:
            return 0, 0, 0.0, 0.0, 0.0
        display_width, display_height = rect[2], rect[3]
        tile_w_px, tile_h_px = get_tile_dims(scene)
        cols = max(0, int(self.atlas_width / tile_w_px))
        rows = max(0, int(self.atlas_height / tile_h_px))
        rows_total = self.atlas_height / tile_h_px
        tile_w_disp = display_width * tile_w_px / self.atlas_width
        tile_h_disp = display_height * tile_h_px / self.atlas_height
        return cols, rows, rows_total, tile_w_disp, tile_h_disp

    @staticmethod
    def tile_origin(rect, rows_total, tile_w_disp, tile_h_disp, col, row):
        """Bottom-left corner of one tile, in region pixels."""
        return (rect[0] + col * tile_w_disp,
                rect[1] + (rows_total - 1 - row) * tile_h_disp)

    # -- interaction --------------------------------------------------------

    def update_hover(self, context, mouse_x, mouse_y):
        self.hover_col = -1
        self.hover_row = -1

        if self.image is None:
            return

        region = get_window_region(self.area)
        if region is None:
            return

        rect = self.atlas_rect(context.scene, region)
        if rect is None:
            return
        start_x, start_y, display_width, display_height = rect

        if (mouse_x < start_x or mouse_x > start_x + display_width or
                mouse_y < start_y or mouse_y > start_y + display_height):
            return

        cols, rows, rows_total, tile_w_disp, tile_h_disp = self.tile_metrics(context.scene, rect)
        if cols <= 0 or rows <= 0 or tile_w_disp <= 0.0 or tile_h_disp <= 0.0:
            return

        # Same formulas the pipette uses, so what you click is what gets mapped.
        col = int((mouse_x - start_x) / tile_w_disp)
        row = int(rows_total - ((mouse_y - start_y) / tile_h_disp))

        # Outside the gridded region (the remainder strip on an atlas that is
        # not an exact multiple of the tile size) selects nothing.
        if not (0 <= col < cols and 0 <= row < rows):
            return

        self.hover_col = col
        self.hover_row = row

    def mouse_over_other_region(self, event):
        """True if the mouse sits over a non-WINDOW region (toolbar, N-panel,
        the floating 'Adjust Last Operation' popup...).  Those overlap the
        preview rectangle visually but belong to Blender's own UI handling."""
        if self.area is None:
            return False
        try:
            regions = self.area.regions
        except Exception:
            return False

        mx, my = event.mouse_x, event.mouse_y  # window space, like region.x/y
        for region in regions:
            if region.type == 'WINDOW' or region.width <= 0 or region.height <= 0:
                continue
            if (region.x <= mx <= region.x + region.width and
                    region.y <= my <= region.y + region.height):
                return True
        return False

    def map_selected(self, context):
        """Run the mapping as a real operator so it lands on the undo stack.

        Calling the worker function directly (as the original did) changed UVs
        with no undo step behind them - Ctrl+Z could not take the mapping back.
        """
        try:
            if bpy.ops.mesh.sprotile_map_selected.poll():
                bpy.ops.mesh.sprotile_map_selected()
        except Exception:
            traceback.print_exc()

    def modal(self, context, event):
        try:
            return self._modal(context, event)
        except Exception:
            # An exception escaping modal() tears the operator down without
            # ever removing the draw handler - that is the stuck overlay.
            traceback.print_exc()
            self.finish(context)
            return {'CANCELLED'}

    def _modal(self, context, event):
        if self.stop_requested:
            self.finish(context)
            return {'FINISHED'}

        # The viewport we were launched in may have been closed, replaced by a
        # different editor, or had its whole workspace swapped out.  Bail
        # cleanly instead of poking a dangling pointer.
        if not area_is_alive(self.area):
            self.finish(context)
            return {'FINISHED'}

        region = get_window_region(self.area)
        if region is None:
            return {'PASS_THROUGH'}

        # Only act on events that belong to our own viewport.
        if context.area is None or context.area != self.area:
            if not self.is_panning and getattr(self, 'panel_drag', None) is None:
                if self.mouse_pos != (-1, -1):
                    self.mouse_pos = (-1, -1)
                    self.area.tag_redraw()
                self.hover_col = -1
                self.hover_row = -1
                return {'PASS_THROUGH'}

        scene = context.scene
        # Unrelated keyboard/timer events need no atlas lookup or redraw.
        if event.type not in {'MOUSEMOVE', 'LEFTMOUSE', 'MIDDLEMOUSE', 'RIGHTMOUSE',
                              'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'R', 'X', 'Y', 'HOME', 'ESC', 'WINDOW_DEACTIVATE'}:
            return {'PASS_THROUGH'}
        if not self.is_panning and getattr(self, 'panel_drag', None) is None:
            left, width, top = preview_panel_rect(scene, region)
            mx, my = event.mouse_x-region.x, event.mouse_y-region.y
            recent = _recent_tiles.layout(scene, region, self.area, self.image)
            over = (left <= mx <= left+width and 0 <= my <= top) or (recent is not None and recent.contains(mx,my))
            if self.mouse_over_other_region(event) or not over:
                if self.mouse_pos != (-1, -1):
                    self.mouse_pos = (-1, -1)
                    self.hover_col = self.hover_row = -1
                    self.area.tag_redraw()
                return {'PASS_THROUGH'}
        self.area.tag_redraw()

        # event.mouse_region_* is relative to whichever region produced the
        # event (sidebar, toolbar, another area...).  Derive our own region
        # coordinates from window space so the picker never jumps.
        mouse_x = event.mouse_x - region.x
        mouse_y = event.mouse_y - region.y
        self.mouse_pos = (mouse_x, mouse_y)

        # A layout drag owns events until release, even over the sidebar or
        # another viewport. No tile picking, mapping or image panning can fire.
        drag = getattr(self, 'panel_drag', None)
        if drag is not None:
            if event.type == 'MOUSEMOVE':
                drag.update(event.mouse_x)
            elif event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
                drag.update(event.mouse_x)
                drag.commit()
                self.panel_drag = None
            elif (event.type in {'ESC', 'WINDOW_DEACTIVATE'} or
                  (event.type == 'RIGHTMOUSE' and event.value == 'PRESS')):
                self.panel_drag = None
            return {'RUNNING_MODAL'}

        set_preview_image(self, scene, resolve_atlas_image(context.active_object))
        if self.image is None:
            self.atlas_width = 0
            self.atlas_height = 0
            self.hover_col = -1
            self.hover_row = -1
            if self.is_panning and event.type in {'MIDDLEMOUSE', 'RIGHTMOUSE'} and event.value == 'RELEASE':
                self.is_panning = False
        else:
            self.atlas_width, self.atlas_height = image_size(self.image)

        # Drag panning owns the mouse until the button comes back up.
        if self.is_panning:
            if event.type == 'MOUSEMOVE':
                self.offset_x += event.mouse_x - self.pan_start_x
                self.offset_y += event.mouse_y - self.pan_start_y
                self.pan_start_x = event.mouse_x
                self.pan_start_y = event.mouse_y
                return {'RUNNING_MODAL'}
            if event.type in {'MIDDLEMOUSE', 'RIGHTMOUSE'} and event.value == 'RELEASE':
                self.is_panning = False
                return {'RUNNING_MODAL'}
            if event.type in {'ESC', 'WINDOW_DEACTIVATE'}:
                # Never stay stuck in pan mode if the release is swallowed.
                self.is_panning = False
                return {'RUNNING_MODAL'}
            return {'RUNNING_MODAL'}

        if self.mouse_over_other_region(event):
            self.hover_col = -1
            self.hover_row = -1
            self.mouse_pos = (-1, -1)
            return {'PASS_THROUGH'}

        left, width, top = preview_panel_rect(scene, region)
        in_region = 0 <= mouse_x <= region.width and 0 <= mouse_y <= region.height
        in_preview = in_region and (left <= mouse_x <= left + width) and (0 <= mouse_y <= top)
        recent_layout = _recent_tiles.layout(scene, region, self.area, self.image)
        in_recent = in_region and recent_layout is not None and recent_layout.contains(mouse_x, mouse_y)

        if not in_preview or in_recent:
            self.hover_col = -1
            self.hover_row = -1
        if not in_preview and not in_recent:
            return {'PASS_THROUGH'}

        if event.type == 'MOUSEMOVE':
            if not in_recent:
                self.update_hover(context, mouse_x, mouse_y)
                if mouse_x >= left + width - PANEL_RESIZE_HANDLE:
                    self.hover_col = self.hover_row = -1
            return {'RUNNING_MODAL'}

        if in_recent and event.type in {'LEFTMOUSE', 'MIDDLEMOUSE', 'RIGHTMOUSE',
                                         'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                tile = recent_layout.tile_at(mouse_x, mouse_y)
                if tile is not None:
                    _recent_tiles.select(scene, self.image, tile)
                    self.last_click_tile = (-1, -1)
                    self.last_click_time = 0.0
                    if event.ctrl:
                        self.map_selected(context)
            # Consume the panel background, gaps and releases as well.
            return {'RUNNING_MODAL'}

        if event.type in {'MIDDLEMOUSE', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self.is_panning = True
            self.pan_start_x = event.mouse_x
            self.pan_start_y = event.mouse_y
            return {'RUNNING_MODAL'}

        if event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE'}:
            self.zoom_at(scene, region, mouse_x, mouse_y,
                         1.15 if event.type == 'WHEELUPMOUSE' else 0.85)
            self.update_hover(context, mouse_x, mouse_y)
            return {'RUNNING_MODAL'}

        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS':
                self.update_hover(context, mouse_x, mouse_y)
                resizing = mouse_x >= left + width - PANEL_RESIZE_HANDLE
                if resizing or self.hover_col < 0 or self.hover_row < 0:
                    self.panel_drag = PreviewPanelDrag(
                        scene, region, event.mouse_x, 'RESIZE' if resizing else 'MOVE',
                    )
                    self.hover_col = self.hover_row = -1
                    self.last_click_tile = (-1, -1)
                    self.last_click_time = 0.0
                else:
                    self.on_click(context, event, mouse_x, mouse_y)
            # Swallow the release too, otherwise the viewport (or the Sprotile
            # brush tool) reacts to a click that was meant for the picker.
            return {'RUNNING_MODAL'}

        # Tile orientation, only while the cursor is over the picker - R, X and
        # Y keep their normal viewport meaning everywhere else.
        if event.value == 'PRESS':
            if event.type == 'R':
                cycle_rotation(scene, -1 if event.shift else 1)
                return {'RUNNING_MODAL'}
            if event.type == 'X':
                scene.sprotile_flip_u = not scene.sprotile_flip_u
                return {'RUNNING_MODAL'}
            if event.type == 'Y':
                scene.sprotile_flip_v = not scene.sprotile_flip_v
                return {'RUNNING_MODAL'}
            if event.type == 'ESC':
                self.finish(context)
                return {'FINISHED'}
            if event.type == 'HOME':
                self.zoom = 1.0
                self.offset_x = 0.0
                self.offset_y = 0.0
                return {'RUNNING_MODAL'}

        return {'PASS_THROUGH'}

    def on_click(self, context, event, mouse_x, mouse_y):
        scene = context.scene
        self.update_hover(context, mouse_x, mouse_y)
        if self.hover_col < 0 or self.hover_row < 0:
            return

        tile = (self.hover_col, self.hover_row)
        scene.sprotile_active_col = self.hover_col
        scene.sprotile_active_row = self.hover_row
        _recent_tiles.remember(scene, self.image, *tile)

        if event.ctrl:
            self.map_selected(context)
            return

        # Double click only counts as one when both clicks land on the same
        # tile - browsing quickly across the atlas used to fire a mapping.
        now = time.time()
        if (tile == self.last_click_tile
                and now - self.last_click_time < DOUBLE_CLICK_SECONDS):
            self.map_selected(context)
            self.last_click_time = 0.0
            self.last_click_tile = (-1, -1)
        else:
            self.last_click_time = now
            self.last_click_tile = tile

    def zoom_at(self, scene, region, mouse_x, mouse_y, factor):
        rect = self.atlas_rect(scene, region)
        if rect is None:
            self.zoom = max(0.1, min(100.0, self.zoom * factor))
            return

        start_x, start_y, old_w, old_h = rect
        rel_x = (mouse_x - start_x) / old_w
        rel_y = (mouse_y - start_y) / old_h

        self.zoom = max(0.1, min(100.0, self.zoom * factor))

        new_rect = self.atlas_rect(scene, region)
        if new_rect is None:
            return
        new_x, new_y, new_w, new_h = new_rect

        self.offset_x -= (new_x + rel_x * new_w) - mouse_x
        self.offset_y -= (new_y + rel_y * new_h) - mouse_y

    # -- drawing ------------------------------------------------------------

    def draw_panel_handle(self, shader, left, width, top):
        edge = left + width
        drag = getattr(self, 'panel_drag', None)
        hovered = edge - PANEL_RESIZE_HANDLE <= self.mouse_pos[0] <= edge and 0 <= self.mouse_pos[1] <= top
        active = hovered or (drag is not None and drag.mode == 'RESIZE')
        shader.bind()
        shader.uniform_float("color", (0.12, 0.12, 0.12, 1.0))
        draw_rect_fill(shader, edge - PANEL_RESIZE_HANDLE, 0, edge, top)
        shader.uniform_float("color", (0.15, 0.75, 1.0, 1.0) if active else (0.5, 0.5, 0.5, 1.0))
        for offset in (3, 6):
            draw_line(shader, edge - offset, max(0, top / 2 - 18),
                      edge - offset, min(top, top / 2 + 18))

    def draw_orientation_marker(self, shader, x, y, w, h, rotation, flip_u, flip_v):
        """Little arrow showing which way up the tile will be painted."""
        if w < 16 or h < 16:
            return
        pos = []
        for lu, lv in ((0.5, 0.80), (0.35, 0.58), (0.65, 0.58)):
            tu, tv = apply_tile_transform(lu, lv, rotation, flip_u, flip_v)
            pos.append((x + tu * w, y + tv * h))
        batch = batch_for_shader(shader, 'TRIS', {"pos": pos})
        batch.draw(shader)

    def draw_callback(self):
        """Runs for every 3D viewport - bail out unless it is ours.

        No `context` is captured here.  Storing the invoke-time context and
        using it later is undefined behaviour in Blender and was a direct
        cause of hard crashes.
        """
        scissor_on = False
        blend_on = False
        try:
            context = bpy.context
            if context.area is None or context.area != self.area:
                return
            region = context.region
            if region is None or region.type != 'WINDOW':
                return
            if region.width <= 0 or region.height <= 0:
                return

            scene = context.scene
            left, width, top = preview_panel_rect(scene, region)

            shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            shader.bind()

            gpu.state.blend_set('ALPHA')
            blend_on = True

            # 1. Base panel
            shader.uniform_float("color", (0.07, 0.07, 0.07, 0.96))
            draw_rect_fill(shader, left, 0, left + width, top)

            shader.uniform_float("color", (0.2, 0.2, 0.2, 1.0))
            draw_line(shader, left, 0, left, top)
            draw_line(shader, left + width, 0, left + width, top)
            self.draw_panel_handle(shader, left, width, top)

            # Reserve the grip and clip the atlas and labels to the panel as
            # it shrinks. Recent tiles are drawn after this scissor is removed.
            sc_x = max(0, min(int(left), region.width))
            sc_w = max(0, min(int(width) - PANEL_RESIZE_HANDLE, region.width - sc_x))
            sc_h = max(0, min(int(top), region.height))
            if sc_w > 0 and sc_h > 0:
                gpu.state.scissor_test_set(True)
                gpu.state.scissor_set(sc_x, 0, sc_w, sc_h)
                scissor_on = True

            set_preview_image(self, scene, resolve_atlas_image(context.active_object))
            if self.image is not None:
                self.atlas_width, self.atlas_height = image_size(self.image)
            else:
                self.atlas_width = 0
                self.atlas_height = 0

            if self.image is None or self.atlas_width <= 0 or self.atlas_height <= 0:
                font_id = 0
                blf_size(font_id, 11)
                blf.color(font_id, 0.5, 0.5, 0.5, 1.0)
                blf.position(font_id, left + 20, top // 2, 0)
                blf.draw(font_id, "No active image found.")
                blf.position(font_id, left + 20, (top // 2) - 20, 0)
                blf.draw(font_id, "Select a mesh with a texture.")
                return

            rect = self.atlas_rect(scene, region)
            if rect is None:
                return
            start_x, start_y, display_width, display_height = rect

            # 2. Atlas texture
            try:
                texture = gpu.texture.from_image(self.image)
                tex_shader = get_image_shader()
                tex_shader.bind()
                tex_shader.uniform_sampler("image", texture)
                draw_image_quad(tex_shader, start_x, start_y,
                                start_x + display_width, start_y + display_height)
            except Exception as exc:
                print(f"Sprotile: texture drawing error: {exc}")

            tile_w_px, tile_h_px = get_tile_dims(scene)
            rotation, flip_u, flip_v = get_tile_transform(scene)
            keeps_layout = (scene.sprotile_mapping_mode == 'PATCH'
                            and scene.sprotile_patch_projection == 'EXISTING')
            cols, rows, rows_total, tile_w_disp, tile_h_disp = self.tile_metrics(scene, rect)

            shader.bind()

            # 3. Grid, drawn at true tile size and anchored top-left.  Any
            # remainder is left ungridded rather than stretched over.
            if cols > 0 and rows > 0 and tile_w_disp > 0.0 and tile_h_disp > 0.0:
                shader.uniform_float("color", (1.0, 1.0, 1.0, 0.2))
                grid_key = (rect, tile_w_disp, tile_h_disp, cols, rows, rows_total, left, width, top)
                if grid_key != self.grid_key:
                    grid_vertices = visible_atlas_grid(rect, tile_w_disp, tile_h_disp, cols, rows, rows_total,
                                                       (left,0,left+width-PANEL_RESIZE_HANDLE,top))
                    self.grid_batch = batch_for_shader(shader, 'LINES', {"pos": grid_vertices}) if grid_vertices else None
                    self.grid_key = grid_key
                if self.grid_batch is not None:
                    self.grid_batch.draw(shader)

                # 4. Active (locked-in) tile - cyan, with its orientation arrow
                active_col = scene.sprotile_active_col
                active_row = scene.sprotile_active_row
                if 0 <= active_col < cols and 0 <= active_row < rows:
                    tx, ty = self.tile_origin(rect, rows_total, tile_w_disp, tile_h_disp,
                                              active_col, active_row)
                    shader.uniform_float("color", (0.0, 0.6, 1.0, 0.35))
                    draw_rect_fill(shader, tx, ty, tx + tile_w_disp, ty + tile_h_disp)
                    shader.uniform_float("color", (0.0, 0.8, 1.0, 0.95))
                    draw_rect_outline(shader, tx, ty, tx + tile_w_disp, ty + tile_h_disp)
                    if not keeps_layout and not transform_is_default(rotation, flip_u, flip_v):
                        shader.uniform_float("color", (0.6, 0.95, 1.0, 0.9))
                        self.draw_orientation_marker(
                            shader, tx, ty, tile_w_disp, tile_h_disp,
                            rotation, flip_u, flip_v,
                        )

                # 5. Hover tile - yellow
                if 0 <= self.hover_col < cols and 0 <= self.hover_row < rows:
                    tx, ty = self.tile_origin(rect, rows_total, tile_w_disp, tile_h_disp,
                                              self.hover_col, self.hover_row)
                    shader.uniform_float("color", (1.0, 0.9, 0.0, 0.3))
                    draw_rect_fill(shader, tx, ty, tx + tile_w_disp, ty + tile_h_disp)

            # 6. Header text
            font_id = 0
            blf_size(font_id, 11)

            title = f"Tile: {scene.sprotile_active_col}, {scene.sprotile_active_row} ({tile_w_px}x{tile_h_px})"
            if keeps_layout:
                title += "  Existing UV layout"
            elif not transform_is_default(rotation, flip_u, flip_v):
                title += f"  {transform_label(rotation, flip_u, flip_v)}"
            blf.color(font_id, 0.95, 0.95, 0.95, 1.0)
            blf.position(font_id, left + 10, region.height - 65, 0)
            blf.draw(font_id, title)

            name = self.image.name
            if len(name) > 22:
                name = name[:21] + "..."
            blf.color(font_id, 0.55, 0.8, 1.0, 1.0)
            blf.position(font_id, left + 10, region.height - 85, 0)
            blf.draw(font_id, f"Atlas: {name}  {cols}x{rows} tiles")

            y = region.height - 105

            # An atlas that is not a whole number of tiles loses its last
            # column/row.  Say so rather than quietly showing a short grid.
            remainder_w = self.atlas_width - cols * tile_w_px
            remainder_h = self.atlas_height - rows * tile_h_px
            if cols <= 0 or rows <= 0:
                blf.color(font_id, 1.0, 0.55, 0.4, 1.0)
                blf.position(font_id, left + 10, y, 0)
                blf.draw(font_id, f"Tile {tile_w_px}x{tile_h_px} is larger than the atlas")
                y -= 20
            elif remainder_w or remainder_h:
                blf.color(font_id, 1.0, 0.75, 0.3, 1.0)
                blf.position(font_id, left + 10, y, 0)
                blf.draw(font_id, f"{self.atlas_width}x{self.atlas_height} leaves {remainder_w}x{remainder_h}px unused")
                y -= 20

            blf.color(font_id, 0.6, 0.6, 0.6, 1.0)
            blf.position(font_id, left + 10, y, 0)
            blf.draw(font_id, "MMB/RMB: Pan | Wheel: Zoom | Home: Reset")
            blf.position(font_id, left + 10, y - 20, 0)
            blf.draw(font_id, "R / Shift+R: Rotate | X / Y: Flip")
            blf.position(font_id, left + 10, y - 40, 0)
            blf.draw(font_id, "Ctrl+LMB / Double-Click: Map | Esc: Close")
            blf.position(font_id, left + 10, y - 60, 0)
            blf.draw(font_id, "LMB Drag empty space: Move | Right edge: Resize")

            if scissor_on:
                gpu.state.scissor_test_set(False)
                scissor_on = False

            # Draw after removing the atlas scissor so this independent panel
            # remains visible at the bottom-right of the viewport.
            _recent_tiles.draw(scene, region, self.area, self.image, self.mouse_pos)

        except Exception:
            # An exception escaping a draw handler leaves the GPU state broken
            # and repeats on every single redraw.
            traceback.print_exc()
        finally:
            try:
                if scissor_on:
                    gpu.state.scissor_test_set(False)
                if blend_on:
                    gpu.state.blend_set('NONE')
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Sprotile Pipette (Eyedropper) Operator
# ---------------------------------------------------------------------------

class MESH_OT_sprotile_pipette(bpy.types.Operator):
    """Sample tile coordinates and orientation from the active or selected face"""
    bl_idname = "mesh.sprotile_pipette"
    bl_label = "Pipette Active Tile"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return is_editable_mesh(context.active_object)

    def execute(self, context):
        obj = context.active_object
        me = obj.data
        bm = bmesh.from_edit_mesh(me)
        uv_layer = bm.loops.layers.uv.active
        if uv_layer is None:
            self.report({'WARNING'}, "Mesh has no UV map to sample; map a tile first.")
            return {'CANCELLED'}

        # Prefer the active face - that is the one you clicked last.  Otherwise
        # fall back to the original rule of exactly one selected face.
        face = bm.faces.active
        if face is None or not face.is_valid or not face.select or face.hide:
            selected_faces = [f for f in bm.faces if f.select and not f.hide]
            if len(selected_faces) != 1:
                self.report({'WARNING'}, "Select one face (or make the face you want active) to pipette from.")
                return {'CANCELLED'}
            face = selected_faces[0]

        material = obj.material_slots[face.material_index].material if face.material_index < len(obj.material_slots) else None
        membership = bm.faces.layers.int.get(SHARED_PATCH_ID)
        if material and (material.get('sprotile_blend_material') or
                         (material.get(SHARED_MATERIAL_TAG) and membership is not None and face[membership] > 0)):
            try:copy_blend_to_scene(context)
            except ValueError as error:
                self.report({'WARNING'},str(error));return {'CANCELLED'}
            self.report({'INFO'},'Copied A/B blend and settings; rotate the copy or apply it to another patch')
            return {'FINISHED'}

        # Sample against the atlas this face actually uses, not just the first
        # image node on the object.
        image = atlas_for_material_index(obj, face.material_index)
        if image is None:
            self.report({'ERROR'}, "No active image found inside materials.")
            return {'CANCELLED'}

        atlas_width, atlas_height = image_size(image)
        if atlas_width <= 0 or atlas_height <= 0:
            self.report({'ERROR'}, "Atlas image has no pixel data.")
            return {'CANCELLED'}

        scene = context.scene
        tile_w_px, tile_h_px = get_tile_dims(scene)
        try:
            validate_tile_dimensions(tile_w_px, tile_h_px, atlas_width, atlas_height)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}

        uvs = [loop[uv_layer].uv.copy() for loop in face.loops]
        if not uvs:
            self.report({'WARNING'}, "Selected face has no valid UV coordinates.")
            return {'CANCELLED'}
        if not all(math.isfinite(value) for uv in uvs for value in uv):
            self.report({'WARNING'}, "Selected face has invalid UV coordinates; repair or remap it first.")
            return {'CANCELLED'}

        u_center = sum(uv.x for uv in uvs) / len(uvs)
        v_center = sum(uv.y for uv in uvs) / len(uvs)

        tile_u = tile_w_px / atlas_width
        tile_v = tile_h_px / atlas_height
        rows_total = atlas_height / tile_h_px
        cols_total = atlas_width / tile_w_px

        col = int(u_center / tile_u)
        row = int(rows_total - (v_center / tile_v))

        # Clamp calculations within valid grid limits
        col = max(0, min(int(cols_total) - 1, col))
        row = max(0, min(int(rows_total) - 1, row))

        # A centroid alone invents a tile for a face spanning many cells or
        # lying outside the atlas. A tile pipette needs one unambiguous cell.
        raw_u, raw_v, raw_w, raw_h = tile_uv_bounds(
            col, row, tile_w_px, tile_h_px, atlas_width, atlas_height)
        tolerance_u, tolerance_v = 0.01 / atlas_width, 0.01 / atlas_height
        if any(uv.x < raw_u - tolerance_u or uv.x > raw_u + raw_w + tolerance_u
               or uv.y < raw_v - tolerance_v or uv.y > raw_v + raw_h + tolerance_v
               for uv in uvs):
            self.report({'WARNING'}, "Face UVs do not fit one tile; check Tile Size or choose another face.")
            return {'CANCELLED'}

        # Read the orientation back out of the face's own UVs.  Every rotation
        # and flip keeps the tile centre fixed, so col/row above are unaffected.
        # Undo the same inset used for painting before comparing orientations.
        u_start, v_start, span_u, span_v = tile_uv_bounds(
            col, row, tile_w_px, tile_h_px, atlas_width, atlas_height,
            get_uv_inset(scene),
        )
        local_uvs = [((uv.x - u_start) / span_u, (uv.y - v_start) / span_v) for uv in uvs]
        try:
            reference = upright_face_uvs(face, paint_orientation_matrix(obj))
        except ValueError:
            reference = None
        rotation, flip_u, flip_v = detect_tile_transform(local_uvs, reference)
        # A triangle inside a shared chart covers only part of the tile. Its
        # corners cannot tell us the orientation of the whole patch reliably.
        canonical = [apply_tile_transform(*(reference[i] if reference is not None else base_local_uv(i, len(local_uvs))),
                                          rotation, flip_u, flip_v)
                     for i in range(len(local_uvs))]
        full_face = reference is not None and max((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2
                        for a, b in zip(local_uvs, canonical)) < 1e-8

        scene.sprotile_active_col = col
        scene.sprotile_active_row = row
        if full_face:
            scene.sprotile_rotation = str(rotation)
            scene.sprotile_flip_u = flip_u
            scene.sprotile_flip_v = flip_v
        _recent_tiles.remember(scene, image, col, row)

        orientation = transform_label(rotation, flip_u, flip_v) if full_face else "partial tile; current orientation kept"
        self.report({'INFO'}, f"Pipetted Tile: ({col}, {row}) {orientation}")
        tag_redraw_view3d()
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Start / Stop Operators
# ---------------------------------------------------------------------------

def focus_preview_tile(preview, scene, region, col, row, tile_width, tile_height):
    if region is None or region.width <= 1 or region.height <= 1:
        raise ValueError('The 3D Viewport is unavailable; reopen the atlas in a visible viewport')
    validate_tile_dimensions(tile_width,tile_height,preview.atlas_width,preview.atlas_height)
    # Match painting after the grid size changes and leaves a stale tile index.
    col = max(0,min(preview.atlas_width//tile_width-1,col))
    row = max(0,min(preview.atlas_height//tile_height-1,row))
    bounds = tile_uv_bounds(col,row,tile_width,tile_height,preview.atlas_width,preview.atlas_height)
    focus_preview_bounds(preview,scene,region,bounds)


def focus_preview_bounds(preview,scene,region,bounds):
    if region is None or region.width <= 1 or region.height <= 1:
        raise ValueError('The 3D Viewport is unavailable')
    preview.zoom, preview.offset_x, preview.offset_y = 1.0, 0.0, 0.0
    rect = preview.atlas_rect(scene,region)
    if rect is None:
        return
    left,width,top = preview_panel_rect(scene,region)
    target = max(16.0,min(width-40.0,top-40.0)*.7)
    preview.zoom = max(.1,min(100.0,target/max(rect[2]*bounds[2],rect[3]*bounds[3])))
    rect = preview.atlas_rect(scene,region)
    preview.offset_x = left+width/2 - (rect[0]+(bounds[0]+bounds[2]/2)*rect[2])
    preview.offset_y = top/2 - (rect[1]+(bounds[1]+bounds[3]/2)*rect[3])


class MESH_OT_sprotile_focus_atlas(bpy.types.Operator):
    """Find a tile in the atlas without changing its selection or mapping"""
    bl_idname = 'mesh.sprotile_focus_atlas'
    bl_label = 'Focus Atlas Tile'
    target: EnumProperty(items=[('CURRENT','Current','Current tile'),('A','A','Captured A'),
                                ('B','B','Captured B'),('ALL','All','Fit the complete atlas')],default='CURRENT')

    def execute(self,context):
        image = resolve_atlas_image(context.active_object)
        if image is None or context.area is None or context.area.type != 'VIEW_3D':
            self.report({'WARNING'},'Select a textured mesh in a 3D Viewport')
            return {'CANCELLED'}
        scene = context.scene
        sampled_bounds = None
        if self.target in {'A','B'}:
            try:tile = validated_blend_tile(getattr(scene,'sprotile_blend_'+self.target.lower()))
            except ValueError as error:
                self.report({'WARNING'},str(error));return {'CANCELLED'}
            if tile['image'] != image:
                self.report({'WARNING'},'This capture uses another atlas; select a mesh using that atlas first')
                return {'CANCELLED'}
            col,row,tw,th = tile['col'],tile['row'],tile['width_px'],tile['height_px']
            if tile.get('is_sampled',False):sampled_bounds = sample_uv_bounds(tile['sample_uv'])
        else:
            col,row = scene.sprotile_active_col,scene.sprotile_active_row
            tw,th = get_tile_dims(scene)
        region = get_window_region(context.area)
        if region is None or region.width <= 1 or region.height <= 1:
            self.report({'WARNING'},'The 3D Viewport is unavailable')
            return {'CANCELLED'}
        try:
            if self.target != 'ALL' and sampled_bounds is None:
                validate_tile_dimensions(tw,th,*image_size(image))
            elif min(image_size(image)) <= 0:
                raise ValueError('The atlas image has no pixel data')
        except ValueError as error:
            self.report({'WARNING'},str(error));return {'CANCELLED'}
        if _preview_operator is None:
            bpy.ops.mesh.sprotile_preview_start('INVOKE_DEFAULT')
        preview = _preview_operator
        if preview is None or preview.area != context.area:
            self.report({'WARNING'},'Use Focus in the viewport where the atlas preview is open')
            return {'CANCELLED'}
        set_preview_image(preview,scene,image)
        if self.target == 'ALL':
            preview.zoom,preview.offset_x,preview.offset_y = 1.0,0.0,0.0
        else:
            try:
                if sampled_bounds is not None:focus_preview_bounds(preview,scene,region,sampled_bounds)
                else:focus_preview_tile(preview,scene,region,col,row,tw,th)
            except ValueError as error:
                self.report({'WARNING'},str(error));return {'CANCELLED'}
        reset_preview_interaction()
        return {'FINISHED'}


class MESH_OT_sprotile_preview_start(bpy.types.Operator):
    """Open and run the persistent Sprotile texture picker panel"""
    bl_idname = "mesh.sprotile_preview_start"
    bl_label = "Show Sprotile Preview"

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D'

    def execute(self, context):
        global _preview_operator
        if _preview_operator is not None:
            # Stale global from a run that died without cleanup - reset it so
            # the picker is not locked out for the rest of the session.
            if area_is_alive(getattr(_preview_operator, 'area', None)):
                self.report({'INFO'}, "The Sprotile preview is already open in another viewport")
                return {'CANCELLED'}
            force_cleanup()
        bpy.ops.mesh.sprotile_preview_helper('INVOKE_DEFAULT')
        return {'FINISHED'}


class MESH_OT_sprotile_preview_stop(bpy.types.Operator):
    """Close the persistent Sprotile texture picker panel"""
    bl_idname = "mesh.sprotile_preview_stop"
    bl_label = "Hide Sprotile Preview"

    def execute(self, context):
        global _preview_operator
        if _preview_operator is not None:
            _preview_operator.stop_requested = True
            # If the modal no longer receives events (its area went away) it
            # will never see the flag - tear it down directly.
            if not area_is_alive(getattr(_preview_operator, 'area', None)):
                force_cleanup()
        else:
            force_cleanup()
        tag_redraw_view3d()
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Brush paint targets
#
# One per mesh in Edit Mode.  The BVH is built from the BMesh itself, so hits
# map straight back to editable faces - unlike scene.ray_cast, whose polygon
# index refers to the evaluated (post-modifier) mesh and silently points at the
# wrong face as soon as a Mirror/Array/Subsurf modifier is in the stack.
# ---------------------------------------------------------------------------

def hit_within_face_bounds(point, face):
    """Cheap sanity check that a BVH hit belongs to the face it reported.

    Bounding box only - a plane test would reject legitimate hits on the
    slightly non-planar quads that tiling meshes are full of.
    """
    try:
        verts = [v.co for v in face.verts]
        if not verts:
            return False
        size = 0.0
        for axis in range(3):
            size = max(size, max(c[axis] for c in verts) - min(c[axis] for c in verts))
        tol = max(1e-4, size * 1e-3)
        for axis in range(3):
            lo = min(c[axis] for c in verts) - tol
            hi = max(c[axis] for c in verts) + tol
            if not (lo <= point[axis] <= hi):
                return False
        return True
    except Exception:
        return True


class _BrushSceneOccluder:
    """Evaluated scene geometry used only to block a brush ray.

    Its polygon indices must never be interpreted as editable BMesh indices.
    A copied BVH also avoids retaining temporary evaluated meshes.
    """

    def __init__(self, evaluated_object, matrix, depsgraph):
        self.matrix = matrix.copy()
        try:
            self.matrix_inv = self.matrix.inverted()
        except ValueError:
            self.matrix_inv = None
        mesh = evaluated_object.to_mesh(preserve_all_data_layers=False, depsgraph=depsgraph)
        try:
            if mesh is None or not mesh.polygons:
                raise ValueError("object has no evaluated surface")
            self.bvh = BVHTree.FromPolygons(
                [vertex.co.copy() if self.matrix_inv is not None else self.matrix @ vertex.co
                 for vertex in mesh.vertices],
                [tuple(polygon.vertices) for polygon in mesh.polygons],
                all_triangles=False,
            )
        finally:
            evaluated_object.to_mesh_clear()

    def distance(self, origin_world, direction_world):
        origin = origin_world if self.matrix_inv is None else self.matrix_inv @ origin_world
        direction = direction_world if self.matrix_inv is None else self.matrix_inv.to_3x3() @ direction_world
        if direction.length_squared == 0:
            return None
        location, _normal, _index, _distance = self.bvh.ray_cast(origin, direction.normalized())
        if location is None:
            return None
        world_hit = location if self.matrix_inv is None else self.matrix @ location
        return (world_hit - origin_world).length


def _brush_scene_occluders(context, area, targets):
    """Visible non-edited surfaces, including modifier results and instances."""
    depsgraph = context.evaluated_depsgraph_get()
    viewport = area.spaces.active
    edited_objects = {target.obj.original.as_pointer() for target in targets}
    occluders = []
    for instance in depsgraph.object_instances:
        evaluated_object = instance.object
        source = evaluated_object.original
        if source.as_pointer() in edited_objects:
            continue
        if evaluated_object.type not in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'}:
            continue
        # Object display overrides deliberately expose the surface behind it.
        if source.display_type in {'WIRE', 'BOUNDS'}:
            continue
        visibility_source = instance.parent.original if instance.is_instance and instance.parent else source
        try:
            if not visibility_source.visible_get(view_layer=context.view_layer, viewport=viewport):
                continue
            # visible_get honours local view in current Blender versions; the
            # explicit test also supports older versions of its Python API.
            if viewport.local_view is not None and not visibility_source.local_view_get(viewport):
                continue
            occluders.append(_BrushSceneOccluder(evaluated_object, instance.matrix_world, depsgraph))
        except (ReferenceError, RuntimeError, ValueError):
            continue  # deleted object or unsupported conversion
    return occluders


class PaintTarget:
    """One editable mesh: its BMesh, BVH, matrices and per-slot atlas sizes."""

    def __init__(self, obj, shared_uv_state=None):
        self.obj = obj
        self.me = obj.data
        self.bm = bmesh.from_edit_mesh(self.me)
        self.bm.faces.ensure_lookup_table()
        if not self.bm.faces:
            raise ValueError("mesh has no faces")
        # Building a target is a read-only operation. A rejected brush launch
        # or a stroke over empty space must not create a UV map with no undo
        # step behind it. Allocate the layer only when a valid face is painted.
        self._uv_state = shared_uv_state if shared_uv_state is not None else {}
        self._uv_state.setdefault('layer', self.bm.loops.layers.uv.active)
        self._uv_state.setdefault('original_uvs', {})
        self._uv_state.setdefault('original_blends', {})
        self._uv_state.setdefault('created', False)
        # Omit hidden faces at construction. Stepping through hidden hits with
        # a fixed count skipped visible surfaces behind eight hidden layers,
        # and a fixed epsilon could skip close or very small visible faces.
        self._faces = tuple(face for face in self.bm.faces if not face.hide)
        self.bm.verts.ensure_lookup_table()
        vertex_indices = {vertex: index for index, vertex in enumerate(self.bm.verts)}
        self.matrix = obj.matrix_world.copy()
        self.orientation_matrix = paint_orientation_matrix(obj).copy()
        try:
            self.matrix_inv = self.matrix.inverted()
        except ValueError:
            self.matrix_inv = None
        # Flattened objects can have a perfectly valid XY surface with zero Z
        # scale. Raycast these in world space rather than inventing an inverse
        # or rejecting the valid surface. Truly collapsed faces have no hits.
        vertices = [vertex.co.copy() if self.matrix_inv is not None else self.matrix @ vertex.co
                    for vertex in self.bm.verts]
        self.bvh = BVHTree.FromPolygons(
            vertices,
            [tuple(vertex_indices[vertex] for vertex in face.verts) for face in self._faces],
            all_triangles=False,
        )
        self._atlas_cache = {}
        self._orientation_cache = {}  # Numeric coordinates only, scoped to this stroke.
        self._mesh_users = self.me.users
        self._counts = (len(self.bm.verts), len(self.bm.edges), len(self.bm.faces))

    # Linked objects can share one edit BMesh while needing separate world
    # transforms/BVHs. Their UV layer and rollback journal belong to the mesh,
    # so creating or restoring a layer through either object updates both.
    @property
    def _uv_layer(self):
        return self._uv_state['layer']

    @_uv_layer.setter
    def _uv_layer(self, value):
        self._uv_state['layer'] = value

    @property
    def _original_uvs(self):
        return self._uv_state['original_uvs']

    @property
    def _created_uv_layer(self):
        return self._uv_state['created']

    @_created_uv_layer.setter
    def _created_uv_layer(self, value):
        self._uv_state['created'] = value

    @property
    def uv_layer(self):
        if self._uv_layer is None:
            self._uv_layer = self.bm.loops.layers.uv.verify()
            self._created_uv_layer = True
        return self._uv_layer

    @property
    def is_valid(self):
        try:
            if not self.bm.is_valid:
                return False
            active_uv = self.bm.loops.layers.uv.active
            same_uv = ((active_uv is None and self._uv_layer is None)
                       or (active_uv is not None and self._uv_layer is not None
                           and active_uv.name == self._uv_layer.name))
            return (self.bm.is_valid and self.obj.data == self.me
                    and self.me.is_editmode
                    and self.me.users == self._mesh_users
                    and self.obj.matrix_world == self.matrix
                    and (len(self.bm.verts), len(self.bm.edges), len(self.bm.faces)) == self._counts
                    and same_uv)
        except Exception:
            return False

    def map_face(self, face, col, row, tile_w_px, tile_h_px, atlas_width, atlas_height,
                 rotation, flip_u, flip_v, inset_px):
        """Paint once, journalling only real changes so Escape can restore them."""
        binding = plain_paint_binding(self.obj,self.bm,face)
        col = max(0, min(max(1, int(atlas_width / tile_w_px)) - 1, col))
        row = max(0, min(max(1, int(atlas_height / tile_h_px)) - 1, row))
        u_start, v_start, span_u, span_v = tile_uv_bounds(
            col, row, tile_w_px, tile_h_px, atlas_width, atlas_height, inset_px)
        signature = tuple(tuple(loop.vert.co) for loop in face.loops)
        local_uvs = self._orientation_cache.get(signature)
        if local_uvs is None:
            try:
                local_uvs = tuple(upright_face_uvs(face, self.orientation_matrix))
            except ValueError:
                return False  # A collapsed face cannot define an upright direction.
            if len(self._orientation_cache) >= 512:
                self._orientation_cache.clear()
            self._orientation_cache[signature] = local_uvs
        expected = []
        for uv in local_uvs:
            u, v = apply_tile_transform(*uv, rotation, flip_u, flip_v)
            expected.append((u_start + u * span_u, v_start + v * span_v))
        # UV coordinates use float32 storage, so compare at that precision.
        if not binding[0] and self._uv_layer is not None and all(
                abs(loop[self._uv_layer].uv.x - uv[0]) < 1e-7
                and abs(loop[self._uv_layer].uv.y - uv[1]) < 1e-7
                for loop, uv in zip(face.loops, expected)):
            return False
        if self._uv_layer is not None and face not in self._original_uvs:
            self._original_uvs[face] = tuple(tuple(loop[self._uv_layer].uv) for loop in face.loops)
        if binding[0] and face not in self._uv_state['original_blends']:
            self._uv_state['original_blends'][face] = paint_blend_snapshot(self.bm,face)
        layer = self.uv_layer
        clear_painted_blend(self.bm,face,binding)
        for loop, uv in zip(face.loops, expected):
            loop[layer].uv = uv
        return True

    def restore(self):
        """Restore authored UVs, or remove the UV map this stroke created."""
        if not self.is_valid:
            return False
        if any(not face.is_valid or len(face.loops) != len(values)
               for face, values in self._original_uvs.items()):
            return False
        for face,(_slot,metadata,factors) in self._uv_state['original_blends'].items():
            if (not face.is_valid or any(self.bm.faces.layers.int.get(name) is None for name in metadata)
                    or (factors is not None and (len(face.loops)!=len(factors) or self.bm.loops.layers.uv.get(SHARED_FACTOR_UV) is None))):
                return False
        if not self._created_uv_layer and not self._original_uvs and not self._uv_state['original_blends']:
            return True
        if self._created_uv_layer:
            self.bm.loops.layers.uv.remove(self._uv_layer)
            self._uv_layer = None
            self._created_uv_layer = False
        else:
            for face, values in self._original_uvs.items():
                if not face.is_valid:
                    return False
                for loop, uv in zip(face.loops, values):
                    loop[self._uv_layer].uv = uv
        self._original_uvs.clear()
        for face,(slot,metadata,factors) in self._uv_state['original_blends'].items():
            face.material_index = slot
            for name,value in metadata.items():face[self.bm.faces.layers.int[name]] = value
            if factors is not None:
                factor = self.bm.loops.layers.uv[SHARED_FACTOR_UV]
                for loop,uv in zip(face.loops,factors):loop[factor].uv = uv
        self._uv_state['original_blends'].clear()
        bmesh.update_edit_mesh(self.me, loop_triangles=False, destructive=False)
        return True

    def atlas_dims(self, material_index):
        dims = self._atlas_cache.get(material_index)
        if dims is None:
            image = atlas_for_material_index(self.obj, material_index)
            dims = image_size(image) if image is not None else (0, 0)
            self._atlas_cache[material_index] = dims
        return dims

    def has_atlas(self):
        return any(self.atlas_dims(i)[0] > 0
                   for i in range(max(1, len(self.obj.material_slots))))

    def raycast(self, origin_world, direction_world):
        """Nearest non-hidden face hit, as (face, world_distance) or None."""
        origin = origin_world if self.matrix_inv is None else self.matrix_inv @ origin_world
        direction = direction_world if self.matrix_inv is None else self.matrix_inv.to_3x3() @ direction_world
        if direction.length_squared == 0.0:
            return None
        direction = direction.normalized()

        location, _normal, index, _dist = self.bvh.ray_cast(origin, direction)
        if location is None or index is None or not (0 <= index < len(self._faces)):
            return None
        face = self._faces[index]
        if (not face.is_valid or face.hide
                or (self.matrix_inv is not None and not hit_within_face_bounds(location, face))):
            return None
        world_hit = location if self.matrix_inv is None else self.matrix @ location
        return face, (world_hit - origin_world).length


# ---------------------------------------------------------------------------
# Sprotile Paint Brush Operator
# ---------------------------------------------------------------------------

class MESH_OT_sprotile_brush_paint(bpy.types.Operator):
    """Paint selected locked-in texture tile onto faces with a viewport brush"""
    bl_idname = "mesh.sprotile_brush_paint"
    bl_label = "Sprotile Brush Paint"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return (is_editable_mesh(context.active_object)
                and context.area is not None and context.area.type == 'VIEW_3D')

    def invoke(self, context, event):
        if context.area is None or context.area.type != 'VIEW_3D':
            return {'CANCELLED'}

        objects = edit_mesh_objects(context)
        if not objects:
            self.report({'ERROR'}, "Active object must be a Mesh in Edit Mode")
            return {'CANCELLED'}

        self.area = context.area
        if is_quad_view(self.area):
            self.report({'ERROR'}, "Sprotile Paint does not support Quad View")
            return {'CANCELLED'}
        if get_region_3d(self.area) is None:
            return {'CANCELLED'}

        self.stop_requested = False
        self.draw_handle = None
        self.painted = False
        self.targets = []
        self.occluders = []

        mesh_uv_states = {}
        for obj in objects:
            if not obj.visible_get(view_layer=context.view_layer, viewport=self.area.spaces.active):
                continue
            try:
                shared_uv_state = mesh_uv_states.setdefault(obj.data.as_pointer(), {})
                target = PaintTarget(obj, shared_uv_state=shared_uv_state)
            except ValueError:
                continue  # empty mesh, nothing to paint on
            except Exception as exc:
                print(f"Sprotile: skipping {obj.name}: {exc}")
                continue
            # Every edited mesh blocks the brush ray, including meshes with
            # no paintable atlas. Filtering them out lets strokes pass through
            # the front object and repaint a textured object behind it.
            self.targets.append(target)

        if not any(target.has_atlas() for target in self.targets):
            self.targets = []
            self.report({'ERROR'}, "No active image found inside materials")
            return {'CANCELLED'}

        region = get_window_region(self.area)
        if region is None:
            return {'CANCELLED'}

        try:
            self.occluders = _brush_scene_occluders(context, self.area, self.targets)
            self.mouse_pos = (event.mouse_x - region.x, event.mouse_y - region.y)

            self.draw_handle = bpy.types.SpaceView3D.draw_handler_add(
                self.draw_callback, (), 'WINDOW', 'POST_PIXEL'
            )
            _brush_draw_handles.append(self.draw_handle)
            _active_brush_operators.append(self)

            self.paint_at_mouse(context)
            context.window_manager.modal_handler_add(self)
        except ValueError as exc:
            restored = self.restore_stroke()
            self.cleanup(context)
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'} if restored else {'FINISHED'}
        except Exception:
            traceback.print_exc()
            restored = self.restore_stroke()
            self.cleanup(context)
            self.report({'WARNING'}, "Brush stopped after an error; stroke reverted" if restored
                        else "Brush stopped after an error; use Undo to restore the stroke")
            return {'CANCELLED'} if restored else {'FINISHED'}
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        try:
            return self._modal(context, event)
        except ValueError as exc:
            restored = self.restore_stroke()
            self.cleanup(context)
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'} if restored else {'FINISHED'}
        except Exception:
            traceback.print_exc()
            restored = self.restore_stroke()
            self.cleanup(context)
            return {'CANCELLED'} if restored else {'FINISHED'}

    def _modal(self, context, event):
        # force_cleanup() sets this when the addon is being torn down under us.
        if self.stop_requested:
            changed = self.painted
            self.cleanup(context)
            return {'FINISHED'} if changed else {'CANCELLED'}

        # Anything that invalidates the live BMesh (leaving Edit Mode, an undo
        # step, switching object, closing the viewport) must stop the stroke -
        # using the stale BMesh afterwards crashes Blender outright.
        if not self.state_is_valid(context):
            changed = self.painted
            self.cleanup(context)
            return {'FINISHED'} if changed else {'CANCELLED'}

        self.area.tag_redraw()

        if event.type == 'MOUSEMOVE':
            region = get_window_region(self.area)
            if region is not None:
                self.mouse_pos = (event.mouse_x - region.x, event.mouse_y - region.y)
                self.paint_at_mouse(context)
            return {'RUNNING_MODAL'}

        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            changed = self.painted
            self.cleanup(context)
            return {'FINISHED'} if changed else {'CANCELLED'}

        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            restored = self.restore_stroke()
            self.cleanup(context)
            return {'CANCELLED'} if restored else {'FINISHED'}

        if event.type == 'WINDOW_DEACTIVATE':
            changed = self.painted
            self.cleanup(context)
            return {'FINISHED'} if changed else {'CANCELLED'}

        return {'RUNNING_MODAL'}

    def state_is_valid(self, context):
        if context.mode != 'EDIT_MESH':
            return False
        if not area_is_alive(self.area):
            return False
        if not self.targets:
            return False
        for target in self.targets:
            if not target.is_valid:
                return False
        return True

    def restore_stroke(self):
        # If Undo or a mode change has invalidated an edit mesh, do not touch
        # its old BMesh. Finish in that exceptional case so retained changes
        # still get an undo step instead of being silently committed by cancel.
        if not all(target.is_valid and all(
                face.is_valid and len(face.loops) == len(values)
                for face, values in target._original_uvs.items()) for target in self.targets):
            return False
        for target in self.targets:
            if not target.restore():
                return False
        self.painted = False
        return True

    def cleanup(self, context=None):
        if getattr(self, 'draw_handle', None) is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self.draw_handle, 'WINDOW')
            except Exception:
                pass
            if self.draw_handle in _brush_draw_handles:
                _brush_draw_handles.remove(self.draw_handle)
            self.draw_handle = None

        if self in _active_brush_operators:
            _active_brush_operators.remove(self)

        if self.painted:
            for target in self.targets:
                try:
                    if target.is_valid:
                        bmesh.update_edit_mesh(target.me, loop_triangles=False, destructive=False)
                except Exception:
                    pass
        self.targets = []
        self.occluders = []
        tag_redraw_view3d()

    def cancel(self, context):
        self.restore_stroke()
        self.cleanup(context)

    def blocked_by_preview(self, scene, region, mouse_x, mouse_y):
        """Don't paint through the picker panel - but only while it is open.

        The old build applied this cutoff unconditionally, which made the whole
        left edge of the viewport unpaintable even with the panel closed.
        """
        # The sidebar/tool shelf can overlap the WINDOW region. A running
        # stroke receives mouse moves there too, even with the picker closed.
        window_x, window_y = region.x + mouse_x, region.y + mouse_y
        for other in self.area.regions:
            if other.type == 'WINDOW' or other.width <= 1 or other.height <= 1:
                continue
            if (other.x <= window_x < other.x + other.width
                    and other.y <= window_y < other.y + other.height):
                return True
        if _preview_operator is None:
            return False
        if getattr(_preview_operator, 'area', None) != self.area:
            return False
        left, width, top = preview_panel_rect(scene, region)
        if left <= mouse_x <= left + width and 0 <= mouse_y <= top:
            return True
        recent_layout = _recent_tiles.layout(scene, region, self.area, _preview_operator.image)
        return recent_layout is not None and recent_layout.contains(mouse_x, mouse_y)

    def paint_at_mouse(self, context):
        from bpy_extras.view3d_utils import (
            region_2d_to_vector_3d, region_2d_to_origin_3d, location_3d_to_region_2d,
        )

        scene = context.scene
        region = get_window_region(self.area)
        rv3d = get_region_3d(self.area)
        if region is None or rv3d is None:
            return

        mouse_x, mouse_y = self.mouse_pos
        if not (0 <= mouse_x <= region.width and 0 <= mouse_y <= region.height):
            return
        if self.blocked_by_preview(scene, region, mouse_x, mouse_y):
            return

        mouse_coord = (mouse_x, mouse_y)
        mouse_vec = mathutils.Vector(mouse_coord)

        # 1. Project screen space ray
        ray_origin = region_2d_to_origin_3d(region, rv3d, mouse_coord)
        ray_direction = region_2d_to_vector_3d(region, rv3d, mouse_coord)
        if ray_origin is None or ray_direction is None:
            return

        def nearest_hit(origin, direction):
            best = None
            for candidate in self.targets:
                if not candidate.is_valid:
                    continue
                hit = candidate.raycast(origin, direction)
                if hit is not None and (best is None or hit[1] < best[2]):
                    best = (candidate, hit[0], hit[1])
            if best is not None:
                for occluder in getattr(self, 'occluders', ()):
                    distance = occluder.distance(origin, direction)
                    # Avoid numerical flicker when a scene surface coincides
                    # with the editable one (for example duplicate geometry).
                    if distance is not None and distance < best[2] - max(1e-6, best[2] * 1e-7):
                        return None
            return best

        # 2. Nearest hit across every mesh being edited.
        best = nearest_hit(ray_origin, ray_direction)

        if best is None:
            return
        target, hit_face, _distance = best

        col = scene.sprotile_active_col
        row = scene.sprotile_active_row
        tile_w_px, tile_h_px = get_tile_dims(scene)
        rotation, flip_u, flip_v = get_tile_transform(scene)
        inset_px = get_uv_inset(scene)

        radius_pixels = scene.sprotile_brush_radius
        matrix_world = target.matrix

        def is_face_in_brush(face):
            """Require both brush overlap and a visible point on this face.

            Screen overlap alone floods around folded geometry onto its hidden
            back. Cast a fresh ray at each sample instead of using its normal:
            curved surfaces can remain visible at very different face angles.
            Move boundary samples slightly inward to avoid shared-edge ties.
            """
            center = face.calc_center_median()
            samples = [center]
            samples.extend(vertex.co.lerp(center, 0.001) for vertex in face.verts)
            samples.extend(((edge.verts[0].co + edge.verts[1].co) * 0.5).lerp(center, 0.001)
                           for edge in face.edges)
            for sample in samples:
                p2d = location_3d_to_region_2d(region, rv3d, matrix_world @ sample)
                if p2d is None or (p2d - mouse_vec).length > radius_pixels:
                    continue
                if not (0 <= p2d.x < region.width and 0 <= p2d.y < region.height):
                    continue
                origin = region_2d_to_origin_3d(region, rv3d, p2d)
                direction = region_2d_to_vector_3d(region, rv3d, p2d)
                if origin is None or direction is None:
                    continue
                hit = nearest_hit(origin, direction)
                if hit is not None and hit[0] is target and hit[1] is face:
                    return True
            return False

        # BFS across edge-connected, visible faces that fall inside the brush
        queue = deque((hit_face,))
        visited = {hit_face}
        faces_to_paint = [hit_face]  # the face under the cursor always paints

        iterations = 0
        while queue and iterations < BRUSH_MAX_FACES:
            iterations += 1
            face = queue.popleft()
            for edge in face.edges:
                for nf in edge.link_faces:
                    if nf in visited:
                        continue
                    visited.add(nf)
                    if nf.hide:
                        continue
                    if is_face_in_brush(nf):
                        faces_to_paint.append(nf)
                        queue.append(nf)

        painted_here = False
        painted_materials = set()
        # Materials/images can be reloaded between modal events by scripts.
        target._atlas_cache.clear()
        for f in faces_to_paint:
            atlas_width, atlas_height = target.atlas_dims(f.material_index)
            if (atlas_width <= 0 or atlas_height <= 0
                    or tile_w_px > atlas_width or tile_h_px > atlas_height):
                continue
            changed = target.map_face(
                f, col, row,
                tile_w_px, tile_h_px,
                atlas_width, atlas_height,
                rotation, flip_u, flip_v,
                inset_px=inset_px,
            )
            if changed:
                painted_here = True
                painted_materials.add(f.material_index)

        if painted_here:
            for material_index in painted_materials:
                image = atlas_for_material_index(target.obj, material_index)
                _recent_tiles.remember(scene, image, col, row)
            self.painted = True
            bmesh.update_edit_mesh(target.me, loop_triangles=False, destructive=False)

    def draw_callback(self):
        blend_on = False
        try:
            context = bpy.context
            if context.area is None or context.area != self.area:
                return
            region = context.region
            if region is None or region.type != 'WINDOW':
                return

            radius = context.scene.sprotile_brush_radius
            x, y = self.mouse_pos

            gpu.state.blend_set('ALPHA')
            blend_on = True

            shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            shader.bind()

            # Inner brush fill
            shader.uniform_float("color", (1.0, 0.9, 0.0, 0.04))
            draw_disc(shader, x, y, radius)

            # Brush outline
            shader.uniform_float("color", (1.0, 0.85, 0.0, 0.7))
            batch_line = batch_for_shader(shader, 'LINE_STRIP', {"pos": circle_points(x, y, radius)})
            batch_line.draw(shader)
        except Exception:
            traceback.print_exc()
        finally:
            try:
                if blend_on:
                    gpu.state.blend_set('NONE')
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Sprotile Paint Workspace Toolbar Definition
# ---------------------------------------------------------------------------

class MESH_WT_sprotile_paint_tool(bpy.types.WorkSpaceTool):
    """Integrate Sprotile Painting directly as a brush tool in the main Edit Toolbar"""
    bl_space_type = 'VIEW_3D'
    bl_context_mode = 'EDIT_MESH'
    bl_idname = "mesh.sprotile_paint_tool"
    bl_label = "Sprotile Paint"
    bl_description = "Paint locked texture atlas tiles onto faces with a brush"
    bl_icon = "ops.paint.texture_paint"
    bl_widget = None
    bl_keymap = (
        ("mesh.sprotile_brush_paint", {"type": 'LEFTMOUSE', "value": 'PRESS'}, None),
    )


# ---------------------------------------------------------------------------
# Viewport Panel (Sidebar)
# ---------------------------------------------------------------------------

class VIEW3D_PT_atlas_mapper_panel(bpy.types.Panel):
    """Sidebar HUD panel for adjusting settings and toggling atlas previews"""
    bl_label = "Sprotile Paint HUD"
    bl_idname = "VIEW3D_PT_atlas_mapper"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Sprotile'

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        obj = context.active_object

        # The toggle is always available.  Previously it only appeared in Edit
        # Mode, so leaving Edit Mode with the preview open stranded the overlay
        # on screen with no way to switch it back off.
        col = layout.column(align=True)
        if _preview_operator is None:
            col.operator("mesh.sprotile_preview_start", text="Open Atlas Preview", icon='IMAGE_DATA')
        else:
            col.operator("mesh.sprotile_preview_stop", text="Close Atlas Preview", icon='PANEL_CLOSE')
        col.prop(scene, "sprotile_show_recent_tiles")

        in_edit = is_editable_mesh(obj)
        if not in_edit:
            layout.separator()
            layout.label(text="Select mesh in Edit Mode", icon='INFO')
            return

        col = layout.column(align=True)
        col.separator()
        row = col.row(align=True)
        row.prop(scene, "sprotile_tile_size", text="Size")
        row.prop(scene, "sprotile_tile_mode", text="")
        col.prop(scene, "sprotile_brush_radius")

        layout.separator()
        box = layout.box()
        box.label(text="Picker / 4 Key", icon='UV')
        box.row(align=True).prop(scene, "sprotile_mapping_mode", expand=True)
        box.prop(scene, "sprotile_patch_projection", text="Method")
        box.prop(scene, "sprotile_patch_fit", text="Fit")
        row = box.row(align=True)
        row.operator("mesh.sprotile_map_selected", text="Map Per Face").mapping_mode = 'PER_FACE'
        row.operator("mesh.sprotile_map_patch", text="Map as Patch")

        row = layout.row(align=True)
        row.label(text=f"Tile: ({scene.sprotile_active_col}, {scene.sprotile_active_row})", icon='PINNED')
        row.operator("mesh.sprotile_pipette", text="Pipette", icon='EYEDROPPER')
        row = layout.row(align=True)
        row.operator('mesh.sprotile_focus_atlas',text='Focus Tile',icon='ZOOM_IN').target='CURRENT'
        row.operator('mesh.sprotile_focus_atlas',text='Fit Atlas',icon='VIEWZOOM').target='ALL'
        header, box = layout.panel('sprotile_mapping_options', default_closed=True)
        header.label(text='Mapping Options')
        if box:
            self.draw_mapping_options(box, scene, obj)
        header, body = layout.panel('sprotile_workflow_guide', default_closed=True)
        header.label(text='Quick Help', icon='INFO')
        if body:
            for line in ('Open Atlas Preview; select faces.',
                         'Ctrl-click / double-click tile: map.',
                         '4: apply Picker mode. Brush: per face.',
                         'Over picker: R rotates; X / Y flip.',
                         'Blend: pick tiles, Capture A / B.',
                         'Use Apply to paste a copied blend.',
                         'Apply A/B; use Material Preview.',
                         'Select a patch face to edit its blend.'):
                body.label(text=line)

    @staticmethod
    def draw_mapping_options(box, scene, obj):
        if scene.sprotile_patch_fit=='RECTANGLE':
            box.prop(scene,'sprotile_rectangle_corner_mode',text='Corners')
            box.operator('mesh.sprotile_preview_rectangle',text='Preview Rectangle Fit',icon='UV')
            if scene.sprotile_rectangle_corner_mode=='MARKED':
                row=box.row(align=True)
                for i,label in enumerate(('BL','BR','TR','TL'),1):row.operator('mesh.sprotile_mark_corner',text=label).corner=i
                box.operator('mesh.sprotile_mark_corner',text='Clear Corner Marks').clear=True
                box.label(text='Select a vertex, then assign its corner')
                box.label(text='Select patch faces before mapping')
        active_uv = obj.data.uv_layers.active
        box.label(text="UV layer: " + (active_uv.name if active_uv is not None else "created on apply"))
        render_uv = next((layer for layer in obj.data.uv_layers if layer.active_render), None)
        if active_uv is not None and render_uv is not None and render_uv != active_uv:
            box.label(text="Render UV: " + render_uv.name, icon='INFO')
        if scene.sprotile_patch_projection == 'UNFOLD':
            box.label(text="Unfold follows surface bends")
        elif scene.sprotile_patch_projection == 'EXISTING':
            box.label(text="One selected layout per atlas")
            box.label(text="Keeps orientation; ignores R / flips")
        box.label(text="Brush paints per face")
        box.label(text="Ordinary paint replaces blends on hit faces")
        box.prop(scene, "sprotile_use_uv_inset")
        inset_row = box.row()
        inset_row.enabled = scene.sprotile_use_uv_inset
        inset_row.prop(scene, "sprotile_uv_inset_px")
        box.label(text="Prevents texture seams", icon='INFO')

        header = box.row(align=True)
        header.label(text="Tile Orientation:", icon='ORIENTATION_GIMBAL')
        if not transform_is_default(*get_tile_transform(scene)):
            header.operator("mesh.sprotile_reset_transform", text="", icon='LOOP_BACK')
        box.row(align=True).prop(scene, "sprotile_rotation", expand=True)
        flip_row = box.row(align=True)
        flip_row.prop(scene, "sprotile_flip_u", toggle=True)
        flip_row.prop(scene, "sprotile_flip_v", toggle=True)
        box.label(text="Applies when painting or mapping", icon='INFO')



# ---------------------------------------------------------------------------
# Live two-texture blending
# ---------------------------------------------------------------------------

BLEND_UV_NAMES = ('SprotileBlend_A', 'SprotileBlend_B', 'SprotileBlend_Mask')
SHARED_FACTOR_UV = 'SprotileBlend_Factor'
SHARED_EDGE_UV = 'SprotileBlend_Edge'
SHARED_PATCH_ID = 'sprotile_blend_patch_id'
SHARED_PATCH_FLOATS = {'position': 'sprotile_blend_position', 'width': 'sprotile_blend_width',
                       'angle': 'sprotile_blend_angle', 'edge_height':'sprotile_edge_height', 'edge_frequency':'sprotile_edge_frequency'}
SHARED_PATCH_FLAGS = 'sprotile_blend_flags'
# Integer hints only: never retain BMesh/RNA wrappers across Undo or topology
# changes. Each lookup validates current membership, with a bounded fallback.
_shared_patch_hints = {}
SHARED_HINT_LIMIT = 512
BlendSettings = namedtuple('BlendSettings', ('direction', 'position', 'width', 'smooth', 'angle','edge_style','edge_height','edge_frequency'), defaults=(0.0,'PLAIN',.12,8.))
SHARED_MATERIAL_TAG = 'sprotile_shared_blend'
BLEND_DIRECTIONS = [
    ('LEFT_RIGHT', "Left to Right", "Texture A at low U, texture B at high U"),
    ('RIGHT_LEFT', "Right to Left", "Texture A at high U, texture B at low U"),
    ('BOTTOM_TOP', "Bottom to Top", "Texture A at low V, texture B at high V"),
    ('TOP_BOTTOM', "Top to Bottom", "Texture A at high V, texture B at low V"),
    ('ANGLE', "Angle", "Rotate the transition: 0 degrees left to right, 90 degrees bottom to top")]
BLEND_MESH_TAG = 'sprotile_blend_uv_version'
BLEND_ORIGINAL_MATERIAL = 'sprotile_blend_previous_material'
EDGE_STYLES=[('PLAIN','Straight','Standard straight transition'),('GRASS','Grass Edge','Pointed tufts from texture A extend into B'),
             ('SNOW','Snow Drift','Rounded rises and dips from texture A into B; use a low Wave Count for broad drifts')]
BLEND_CONTROL_FIELDS = ('direction', 'position', 'width', 'smooth', 'angle','edge_style','edge_height','edge_frequency')
BLEND_TILE_FIELDS = ('image', 'col', 'row', 'width_px', 'height_px',
                     'atlas_width', 'atlas_height', 'rotation', 'flip_u', 'flip_v', 'inset_px',
                     'is_sampled', 'sample_uv')


def validate_blend_settings(settings):
    """One boundary check for saved recipes, sampled patches and application."""
    limits={'position':(0.,1.),'width':(0.,2.),'angle':(0.,struct.unpack('f',struct.pack('f',math.tau))[0]),
            'edge_height':(0.,.5),'edge_frequency':(1.,64.)}
    for name,(low,high) in limits.items():
        value=settings[name]
        if not math.isfinite(value) or not low<=value<=high:
            raise ValueError('Blend '+name.replace('_',' ')+' is invalid or outside its range; restore the settings or save a new preset')
    if settings['direction'] not in {item[0] for item in BLEND_DIRECTIONS} or settings['edge_style'] not in {item[0] for item in EDGE_STYLES}:
        raise ValueError('Blend direction or edge style is invalid; restore the settings')
    return settings


def validated_blend_settings(controls):
    return validate_blend_settings({name:getattr(controls,name) for name in BLEND_CONTROL_FIELDS})


def blend_nodes(material):
    if material is None or not material.use_nodes or material.node_tree is None:
        return {}
    return {node.get('sprotile_blend_role'): node for node in material.node_tree.nodes
            if node.get('sprotile_blend_role')}


def blend_axis(controls):
    """Linear UV projection and reversal, preserving the four legacy directions."""
    if controls.direction == 'ANGLE':
        x, y = math.cos(controls.angle), math.sin(controls.angle)
        # Exact cardinal coefficients avoid visible noise at narrow widths.
        x, y = (0.0 if abs(value) < 1e-6 else value for value in (x, y))
        return x, y, .5 - .5 * (x + y), False
    horizontal = controls.direction in {'LEFT_RIGHT', 'RIGHT_LEFT'}
    return (1.0 if horizontal else 0.0), (0.0 if horizontal else 1.0), 0.0, controls.direction in {'RIGHT_LEFT', 'TOP_BOTTOM'}


def blend_direction_flag(index):
    # Bit 2 already stores smoothing in older files; custom angle uses bit 3.
    return 8 if index == 4 else index


def update_blend_graph(controls, _context=None):
    """Material-owned controls stay live without changing mesh UVs or colours."""
    material = controls.id_data
    if not isinstance(material, bpy.types.Material) or not material.get('sprotile_blend_material'):
        return
    nodes = blend_nodes(material)
    gradient, axis = nodes.get('gradient'), nodes.get('mask_axis')
    if gradient is None or axis is None:
        return  # A user may have edited the generated graph manually.
    x, y, offset, reverse = blend_axis(controls)
    links = material.node_tree.links
    if controls.direction == 'ANGLE':
        if not axis.inputs[0].is_linked:
            return
        source = axis.inputs[0].links[0].from_socket
        dot, shift = nodes.get('angle_dot'), nodes.get('angle_offset')
        if dot is None:
            dot = material.node_tree.nodes.new('ShaderNodeVectorMath')
            dot['sprotile_blend_role'] = 'angle_dot'
            dot.label = 'Blend Angle'; dot.location = (-660, -420)
        if shift is None:
            shift = material.node_tree.nodes.new('ShaderNodeMath')
            shift['sprotile_blend_role'] = 'angle_offset'
            shift.label = 'Angle Centre'; shift.location = (-430, -420)
        dot.operation = 'DOT_PRODUCT'; shift.operation = 'ADD'
        dot.inputs[1].default_value = (x, y, 0.0)
        shift.inputs[1].default_value = offset
        links.new(source, dot.inputs[0]); links.new(dot.outputs['Value'], shift.inputs[0])
        output = shift.outputs[0]
    else:
        output = axis.outputs[0 if x else 1]
    if controls.edge_style!='PLAIN':
        mask=nodes.get('mask_uv')
        if mask is None:return
        node=lambda kind,role: edge_node(material,'sprotile_blend_role',kind,role)
        dot=node('ShaderNodeVectorMath','edge_tangent_dot');dot.operation='DOT_PRODUCT'
        tx,ty=(-y,x) if not reverse else (y,-x)
        tx*=controls.edge_frequency;ty*=controls.edge_frequency
        dot.inputs[1].default_value=(tx,ty,0);links.new(mask.outputs[0],dot.inputs[0])
        center=node('ShaderNodeMath','edge_tangent_center');center.operation='ADD';center.inputs[1].default_value=-.5*(tx+ty)
        links.new(dot.outputs['Value'],center.inputs[0])
        amount=node('ShaderNodeValue','edge_strength');amount.outputs[0].default_value=controls.edge_height*(-1 if reverse else 1)
        output=edge_profile_nodes(material,'sprotile_blend_role',center.outputs[0],amount.outputs[0],output,snow=controls.edge_style=='SNOW')
    for link in list(gradient.inputs[0].links):
        links.remove(link)
    links.new(output, gradient.inputs[0])
    width = max(controls.width, 1e-6)
    gradient.inputs[1].default_value = controls.position - width * 0.5
    gradient.inputs[2].default_value = controls.position + width * 0.5
    gradient.inputs[3].default_value = 1.0 if reverse else 0.0
    gradient.inputs[4].default_value = 0.0 if reverse else 1.0
    gradient.clamp = True
    gradient.interpolation_type = 'SMOOTHSTEP' if controls.smooth else 'LINEAR'
    material.update_tag()


class SprotileBlendTile(bpy.types.PropertyGroup):
    image: PointerProperty(type=bpy.types.Image)
    col: IntProperty(default=0, min=0)
    row: IntProperty(default=0, min=0)
    width_px: IntProperty(default=0, min=0)
    height_px: IntProperty(default=0, min=0)
    atlas_width: IntProperty(default=0, min=0)
    atlas_height: IntProperty(default=0, min=0)
    rotation: IntProperty(default=0)
    flip_u: BoolProperty(default=False)
    flip_v: BoolProperty(default=False)
    inset_px: FloatProperty(default=0.0, min=0.0)
    is_sampled: BoolProperty(default=False)
    sample_uv: FloatVectorProperty(size=6, default=(1,0,0,0,1,0))


class SprotileBlendControls(bpy.types.PropertyGroup):
    feather_percent: FloatProperty(name='Feather',description='Total fade width as a percentage of the patch; 2% fades about 1% on each side of the edge',
        subtype='PERCENTAGE',min=0,max=200,get=lambda self:self.width*100,set=lambda self,value:setattr(self,'width',value/100))
    direction: EnumProperty(name="Direction", items=BLEND_DIRECTIONS,
        default='TOP_BOTTOM', update=update_blend_graph)
    position: FloatProperty(name="Position", description="Transition centre in patch UV space",
                            default=0.5, min=0.0, max=1.0, update=update_blend_graph)
    width: FloatProperty(name="Blend Width", description="Transition width as a fraction of the patch",
                         default=0.35, min=0.0, max=2.0, update=update_blend_graph)
    smooth: BoolProperty(name="Smooth Transition", default=True, update=update_blend_graph)
    angle: FloatProperty(name="Angle", description="Blend direction in patch UVs: 0 degrees right, 90 degrees up",
                         subtype='ANGLE', default=0.0, min=0.0, max=math.tau, update=update_blend_graph)
    edge_style: EnumProperty(name='Edge',items=EDGE_STYLES,default='PLAIN',update=update_blend_graph)
    edge_height: FloatProperty(name='Tuft Height',default=.12,min=0,max=.5,update=update_blend_graph)
    edge_frequency: FloatProperty(name='Tuft Count',default=8,min=1,max=64,update=update_blend_graph)


def read_rectangle_corners(mesh,bm,faces):
    layer=bm.verts.layers.int.get(RECTANGLE_CORNER_LAYER)
    if layer is None or not mesh.get(RECTANGLE_CORNER_TAG):
        raise ValueError('Assign BL, BR, TR and TL in Vertex Select mode before using marked corners')
    found={}
    for vertex in {v for face in faces for v in face.verts}:
        corner=vertex[layer]
        if corner:
            if corner not in (1,2,3,4) or corner in found:
                raise ValueError('Corner markers are duplicated or invalid; clear and reassign them')
            found[corner]=vertex
    if len(found)!=4:raise ValueError('The selected patch must include all four marked corners')
    return tuple(found[i] for i in (1,2,3,4))


def draw_rectangle_corners():
    context=bpy.context
    try:
        if (context.area is None or context.area.type!='VIEW_3D' or context.region is None
                or context.region.type!='WINDOW' or context.scene.sprotile_rectangle_corner_mode!='MARKED'
                or not is_editable_mesh(context.active_object)):return
        from bpy_extras.view3d_utils import location_3d_to_region_2d
        obj=context.active_object;bm=bmesh.from_edit_mesh(obj.data);layer=bm.verts.layers.int.get(RECTANGLE_CORNER_LAYER)
        if layer is None or not obj.data.get(RECTANGLE_CORNER_TAG):return
        for vertex in bm.verts:
            corner=vertex[layer]
            if corner not in (1,2,3,4) or vertex.hide:continue
            point=location_3d_to_region_2d(context.region,context.space_data.region_3d,obj.matrix_world@vertex.co)
            if point is None:continue
            blf_size(0,13);blf.color(0,1.,.72,.18,1.);blf.position(0,point.x+7,point.y+7,0)
            blf.draw(0,('BL','BR','TR','TL')[corner-1])
    except (ReferenceError,RuntimeError,AttributeError):return


def ensure_corner_overlay():
    global _corner_draw_handle
    if _corner_draw_handle is None and not bpy.app.background:
        _corner_draw_handle=bpy.types.SpaceView3D.draw_handler_add(draw_rectangle_corners,(),'WINDOW','POST_PIXEL')


class MESH_OT_sprotile_mark_corner(bpy.types.Operator):
    """Assign the active vertex to a tile corner; then select the patch faces and map"""
    bl_idname='mesh.sprotile_mark_corner';bl_label='Mark Rectangle Corner';bl_options={'UNDO'}
    corner: IntProperty(default=1,min=1,max=4)
    clear: BoolProperty(default=False)
    @classmethod
    def poll(cls,context):return is_editable_mesh(context.active_object)
    def execute(self,context):
        obj=context.active_object;mesh=obj.data;bm=bmesh.from_edit_mesh(mesh)
        layer=bm.verts.layers.int.get(RECTANGLE_CORNER_LAYER)
        if mesh.attributes.get(RECTANGLE_CORNER_LAYER) is not None and (layer is None or not mesh.get(RECTANGLE_CORNER_TAG)):
            self.report({'WARNING'},'Reserved corner attribute already exists; rename that user attribute first');return {'CANCELLED'}
        if self.clear:
            if layer is not None:bm.verts.layers.int.remove(layer)
            context.scene.sprotile_rectangle_corner_mode='AUTO'
        else:
            vertex=bm.select_history.active
            if not isinstance(vertex,bmesh.types.BMVert) or not vertex.select or vertex.hide:
                vertices=[v for v in bm.verts if v.select and not v.hide]
                if len(vertices)!=1:
                    self.report({'WARNING'},'In Vertex Select mode, select one vertex or make the intended vertex active');return {'CANCELLED'}
                vertex=vertices[0]
            bm.verts.index_update();index=vertex.index
            if layer is None:layer=bm.verts.layers.int.new(RECTANGLE_CORNER_LAYER)
            bm.verts.ensure_lookup_table()
            for v in bm.verts:
                if v[layer]==self.corner:v[layer]=0
            bm.verts[index][layer]=self.corner;mesh[RECTANGLE_CORNER_TAG]=1
            context.scene.sprotile_rectangle_corner_mode='MARKED';context.scene.sprotile_patch_fit='RECTANGLE'
            self.report({'INFO'},('BL','BR','TR','TL')[self.corner-1]+' assigned; mark the other corners, then select patch faces')
        bmesh.update_edit_mesh(mesh,loop_triangles=False,destructive=False);ensure_corner_overlay();tag_redraw_view3d();return {'FINISHED'}


class SprotileBlendPreset(bpy.types.PropertyGroup):
    name: StringProperty(name='Preset name',default='Blend preset')
    uid: StringProperty()
    preview_data: StringProperty()
    a: PointerProperty(type=SprotileBlendTile)
    b: PointerProperty(type=SprotileBlendTile)
    settings: PointerProperty(type=SprotileBlendControls)
    material_mode: EnumProperty(items=[('SHARED','Existing Material',''),('SEPARATE','Separate Material','')],default='SHARED')


def capture_blend_tile(scene, slot, image):
    width, height = image_size(image)
    if image is None or min(width, height) <= 0:
        raise ValueError("Select a mesh with an atlas image, pick a tile, then capture A or B")
    tile_w, tile_h = get_tile_dims(scene)
    validate_tile_dimensions(tile_w, tile_h, width, height)
    record = getattr(scene, 'sprotile_blend_' + slot.lower())
    record.image = image
    record.col = max(0, min(width // tile_w - 1, scene.sprotile_active_col))
    record.row = max(0, min(height // tile_h - 1, scene.sprotile_active_row))
    record.width_px, record.height_px = tile_w, tile_h
    record.atlas_width, record.atlas_height = width, height
    record.rotation, record.flip_u, record.flip_v = get_tile_transform(scene)
    record.inset_px = get_uv_inset(scene)
    record.is_sampled = False
    record.sample_uv = (1,0,0,0,1,0)
    invalidate_clipboard_slot(scene, slot.lower())


def validated_blend_tile(record):
    image = record.image
    width, height = image_size(image)
    if image is None or min(width, height) <= 0:
        raise ValueError("Pick a loaded atlas and capture both texture A and texture B")
    if (width, height) != (record.atlas_width, record.atlas_height):
        raise ValueError("A captured atlas changed size; capture its blend tile again")
    if record.is_sampled:
        sample_uv_bounds(record.sample_uv)
        return {name: (tuple(getattr(record,name)) if name == 'sample_uv' else getattr(record,name)) for name in BLEND_TILE_FIELDS}
    validate_tile_dimensions(record.width_px, record.height_px, width, height)
    if (record.col + 1) * record.width_px > width or (record.row + 1) * record.height_px > height:
        raise ValueError("A captured blend tile is outside the atlas; capture it again")
    return {name: getattr(record, name) for name in BLEND_TILE_FIELDS}


def active_blend_material(context):
    obj = context.active_object
    if obj is None or obj.type != 'MESH':
        return None
    if is_editable_mesh(obj):
        bm = bmesh.from_edit_mesh(obj.data)
        face = bm.faces.active
        if face is not None and face.is_valid and face.select and not face.hide:
            if 0 <= face.material_index < len(obj.material_slots):
                material = obj.material_slots[face.material_index].material
                return material if material and material.get('sprotile_blend_material') else None
    material = obj.active_material
    return material if material and material.get('sprotile_blend_material') else None


def build_blend_material(tile_a, tile_b, settings, use_tint):
    """Standard Blender nodes; a saved blend renders without this add-on."""
    material = bpy.data.materials.new("Sprotile Blend: " + tile_a['image'].name + " + " + tile_b['image'].name)
    try:
        material.use_nodes = True
        material.use_backface_culling = True
        material['sprotile_blend_material'] = True
        material['sprotile_blend_tint_used'] = use_tint
        nodes, links = material.node_tree.nodes, material.node_tree.links
        nodes.clear()

        def node(kind, role, location):
            result = nodes.new(kind)
            result['sprotile_blend_role'] = role
            result.label = role.replace('_', ' ').title()
            result.location = location
            return result

        textures = []
        for index, (tile, role) in enumerate(((tile_a, 'texture_a'), (tile_b, 'texture_b'))):
            uv = node('ShaderNodeUVMap', role + '_uv', (-900, 420 - index * 230))
            uv.uv_map = BLEND_UV_NAMES[index]
            texture = node('ShaderNodeTexImage', role, (-660, 420 - index * 230))
            texture.image = tile['image']
            texture.interpolation = 'Closest'
            texture.extension = 'EXTEND'
            links.new(uv.outputs[0], texture.inputs[0])
            textures.append(texture)
        mask = node('ShaderNodeUVMap', 'mask_uv', (-900, -160))
        mask.uv_map = BLEND_UV_NAMES[2]
        axis = node('ShaderNodeSeparateXYZ', 'mask_axis', (-660, -160))
        links.new(mask.outputs[0], axis.inputs[0])
        gradient = node('ShaderNodeMapRange', 'gradient', (-430, -140))
        gradient.data_type = 'FLOAT'
        mix = node('ShaderNodeMixRGB', 'texture_mix', (-120, 320))
        mix.blend_type = 'MIX'
        links.new(gradient.outputs[0], mix.inputs[0])
        links.new(textures[0].outputs[0], mix.inputs[1])
        links.new(textures[1].outputs[0], mix.inputs[2])
        colour = mix.outputs[0]
        if use_tint:
            tint = node('ShaderNodeVertexColor', 'tint', (-120, -20))
            tint.layer_name = 'Tint'
            multiply = node('ShaderNodeMixRGB', 'tint_multiply', (130, 320))
            multiply.blend_type = 'MULTIPLY'
            multiply.inputs[0].default_value = 1.0
            links.new(colour, multiply.inputs[1])
            links.new(tint.outputs[0], multiply.inputs[2])
            double = node('ShaderNodeMixRGB', 'ps1_double', (370, 320))
            double.blend_type = 'ADD'
            double.inputs[0].default_value = 1.0
            links.new(multiply.outputs[0], double.inputs[1])
            links.new(multiply.outputs[0], double.inputs[2])
            colour = double.outputs[0]
        emission = node('ShaderNodeEmission', 'unlit', (620, 320))
        links.new(colour, emission.inputs[0])
        output = node('ShaderNodeOutputMaterial', 'output', (840, 320))
        links.new(emission.outputs[0], output.inputs[0])
        nodes.active = textures[0]
        controls = material.sprotile_blend_controls
        for name in BLEND_CONTROL_FIELDS:
            setattr(controls, name, settings[name])
        update_blend_graph(controls)
        return material
    except Exception:
        bpy.data.materials.remove(material, do_unlink=True)
        raise


def _blend_target_chart(faces, chart, tile, method, fit):
    if tile.get('is_sampled',False):
        # The sample already includes the source tile's fit, rotation and inset.
        mask = patch_tile_uvs(faces,chart,0,0,1,1,1,1,projection=method)
        result = {loop:tuple(mathutils.Vector(affine_uv(tile['sample_uv'],uv))) for loop,uv in mask.items()}
        for face in faces:
            a = result[face.loops[0]]
            area = abs(sum((result[l][0]-a[0])*(result[l.link_loop_next][1]-a[1])-
                           (result[l.link_loop_next][0]-a[0])*(result[l][1]-a[1]) for l in face.loops))
            if area == 0:
                raise ValueError('Copied blend would collapse a face at this atlas precision')
        return result
    return patch_tile_uvs(faces, chart, tile['col'], tile['row'], tile['width_px'], tile['height_px'],
                          tile['atlas_width'], tile['atlas_height'], tile['rotation'],
                          tile['flip_u'], tile['flip_v'], tile['inset_px'], method, fit)


def blend_mesh_version(mesh, bm):
    """Recognise generated data after Join drops the mesh's ownership marker.

    Names alone are never proof: require the complete UV set, typed face
    metadata and a tagged generated material actually referencing these maps.
    This is read-only; successful application writes the marker transactionally.
    """
    version = mesh.get(BLEND_MESH_TAG, 0)
    if version >= 2 or any(bm.loops.layers.uv.get(name) is None for name in BLEND_UV_NAMES):
        return version
    def uv_nodes_match(material, role_key, required):
        if material is None or not material.use_nodes or material.node_tree is None:
            return False
        nodes = {node.get(role_key):node for node in material.node_tree.nodes if node.get(role_key)}
        return all(role in nodes and nodes[role].type == 'UVMAP' and nodes[role].uv_map == name
                   for role,name in required.items())
    shared = (bm.loops.layers.uv.get(SHARED_FACTOR_UV) is not None
              and bm.faces.layers.int.get(SHARED_PATCH_ID) is not None
              and bm.faces.layers.int.get(SHARED_PATCH_FLAGS) is not None
              and all(bm.faces.layers.float.get(SHARED_PATCH_FLOATS[key]) is not None for key in ('position','width')))
    for material in mesh.materials:
        if material and shared and material.get(SHARED_MATERIAL_TAG) and uv_nodes_match(
                material, 'sprotile_shared_role', {'uv_0':BLEND_UV_NAMES[0], 'uv_1':BLEND_UV_NAMES[1], 'factor':SHARED_FACTOR_UV}):
            if (bm.loops.layers.uv.get(SHARED_EDGE_UV) is not None
                    and all(bm.faces.layers.float.get(SHARED_PATCH_FLOATS[key]) is not None for key in ('edge_height','edge_frequency'))
                    and uv_nodes_match(material,'sprotile_shared_role',{'edge_uv':SHARED_EDGE_UV})):return 3
            return 2
        if (material and not version and bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL) is not None
                and material.get('sprotile_blend_material') and uv_nodes_match(material, 'sprotile_blend_role',
                    {'texture_a_uv':BLEND_UV_NAMES[0], 'texture_b_uv':BLEND_UV_NAMES[1], 'mask_uv':BLEND_UV_NAMES[2]})):
            version = 1
    return version


def prepare_blend_plans(context, tile_a, tile_b):
    """All geometry, atlas and destination checks precede source mutations."""
    scene = context.scene
    method = scene.sprotile_patch_projection
    view_rotation = None
    if method == 'VIEW':
        region = get_region_3d(context.area)
        if region is None or is_quad_view(context.area):
            raise ValueError("View blending needs a single 3D Viewport; choose Surface or Unfold")
        view_rotation = region.view_rotation.copy()
    raw, existing, seen, versions = [], [], set(), {}
    for obj in edit_mesh_objects(context):
        mesh = obj.data
        if mesh.as_pointer() in seen:
            continue
        seen.add(mesh.as_pointer())
        if mesh.library is not None:
            raise ValueError("Make linked library mesh data editable before blending")
        bm = bmesh.from_edit_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bm.faces.index_update()
        faces = [face for face in bm.faces if face.select and not face.hide]
        if not faces:
            continue
        blend_version = blend_mesh_version(mesh, bm)
        versions[mesh.as_pointer()] = blend_version
        if bm.loops.layers.uv.get(SHARED_EDGE_UV) is not None and blend_version<3:
            raise ValueError('Reserved grass-edge UV map already exists; rename that user map first')
        if not blend_version and any(bm.loops.layers.uv.get(name) for name in BLEND_UV_NAMES):
            raise ValueError("Reserved SprotileBlend UV names already exist; rename those user maps first")
        if (not blend_version
                and mesh.attributes.get(BLEND_ORIGINAL_MATERIAL) is not None):
            raise ValueError("Reserved blend material-history attribute already exists; rename that user attribute first")
        # Separate mode also clears shared membership/factors when converting.
        # Reject user-owned names in either mode before any of those writes.
        if blend_version < 2:
            shared_names = (SHARED_PATCH_ID, SHARED_PATCH_FLAGS) + tuple(SHARED_PATCH_FLOATS.values())
            if (bm.loops.layers.uv.get(SHARED_FACTOR_UV) is not None
                    or any(mesh.attributes.get(name) is not None for name in shared_names)):
                raise ValueError("Reserved shared-blend data already exists; rename those user maps or attributes first")
        if (mesh.attributes.get(BLEND_ORIGINAL_MATERIAL) is not None
                and bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL) is None):
            raise ValueError("The blend material-history attribute has an incompatible type")
        if any(face.material_index >= max(1, len(mesh.materials)) for face in bm.faces):
            raise ValueError("Mesh has an invalid material slot index; repair its slots first")
        use_tint = bool(scene.sprotile_blend_use_tint and (
            mesh.color_attributes.get('Tint') is not None
            or bm.loops.layers.color.get('Tint') or bm.loops.layers.float_color.get('Tint')))
        if method == 'EXISTING':
            chart = patch_loop_uvs(faces, obj.matrix_world, method, uv_layer=bm.loops.layers.uv.active)
            existing.append((obj, bm, faces, chart, use_tint))
        else:
            for patch in connected_face_patches(faces):
                chart = patch_loop_uvs(patch, obj.matrix_world, method, view_rotation)
                raw.append((obj, bm, patch, chart, use_tint))
    if existing:
        u0 = min(item[3].source_bounds[0] for item in existing)
        v0 = min(item[3].source_bounds[1] for item in existing)
        width = max(item[3].source_bounds[0] - u0 + item[3].source_bounds[2] for item in existing)
        height = max(item[3].source_bounds[1] - v0 + item[3].source_bounds[3] for item in existing)
        aspect = width / height * tile_a['atlas_width'] / tile_a['atlas_height']
        for obj, bm, faces, chart, use_tint in existing:
            x, y, w, h = chart.source_bounds
            chart = PatchChart({loop: ((x - u0 + uv[0] * w) / width,
                                       (y - v0 + uv[1] * h) / height)
                                for loop, uv in chart.items()}, aspect_ratio=aspect)
            raw.append((obj, bm, faces, chart, use_tint))
    plans = {}
    for obj, bm, faces, chart, use_tint in raw:
        if scene.sprotile_patch_fit == 'RECTANGLE':
            corners=read_rectangle_corners(obj.data,bm,faces) if scene.sprotile_rectangle_corner_mode=='MARKED' else None
            chart = rectangle_patch_chart(faces, chart,corners)
        a = _blend_target_chart(faces, chart, tile_a, method, scene.sprotile_patch_fit)
        b = _blend_target_chart(faces, chart, tile_b, method, scene.sprotile_patch_fit)
        mask = patch_tile_uvs(faces, chart, 0, 0, 1, 1, 1, 1, projection=method)
        key = obj.data.as_pointer()
        plan = plans.setdefault(key, dict(obj=obj, bm=bm, faces=[], patches=[], use_tint=use_tint,
                                         blend_version=versions[key],
                                         recovered=not obj.data.get(BLEND_MESH_TAG)))
        plan['patches'].append([face.index for face in faces])
        for face in faces:
            plan['faces'].append((face.index, [[values[loop] for loop in face.loops] for values in (a, b, mask)]))
    return list(plans.values())


def _blend_snapshot(plan):
    mesh, bm = plan['obj'].data, plan['bm']
    bm.faces.ensure_lookup_table()
    layers = {name: bm.loops.layers.uv.get(name) for name in BLEND_UV_NAMES + (SHARED_FACTOR_UV,SHARED_EDGE_UV)}
    previous = bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL)
    patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
    metadata = {name: bm.faces.layers.float.get(name) for name in SHARED_PATCH_FLOATS.values()}
    metadata[SHARED_PATCH_FLAGS] = bm.faces.layers.int.get(SHARED_PATCH_FLAGS)
    return dict(materials=tuple(mesh.materials), active_material=plan['obj'].active_material_index,
                active_uv=bm.loops.layers.uv.active.name if bm.loops.layers.uv.active else None,
                render_uv=next((layer.name for layer in mesh.uv_layers if layer.active_render), None),
                tag=mesh.get(BLEND_MESH_TAG), existing_layers={name for name, layer in layers.items() if layer},
                history_existed=previous is not None,
                patch_existed=patch is not None,
                patch_count=len(mesh.sprotile_blend_patches),
                patch_ids={index: bm.faces[index][patch] if patch else 0 for index, _ in plan['faces']},
                metadata_layers={name for name, layer in metadata.items() if layer is not None},
                metadata={index: {name: bm.faces[index][layer] for name, layer in metadata.items() if layer is not None}
                          for index, _ in plan['faces']},
                faces=[(index, face.material_index, face[previous] if previous else 0,
                        {name: [tuple(loop[layer].uv) for loop in face.loops]
                         for name, layer in layers.items() if layer})
                       for index, _ in plan['faces'] for face in (bm.faces[index],)])


def _blend_restore_uv_choice(mesh, snapshot):
    if snapshot['active_uv'] is not None:
        for index, layer in enumerate(mesh.uv_layers):
            if layer.name == snapshot['active_uv']:
                mesh.uv_layers.active_index = index
                break
    if snapshot['render_uv'] is not None:
        layer = mesh.uv_layers.get(snapshot['render_uv'])
        if layer is not None:
            layer.active_render = True


def _blend_restore_plan(plan, snapshot):
    mesh, bm = plan['obj'].data, plan['bm']
    for name in BLEND_UV_NAMES + (SHARED_FACTOR_UV,SHARED_EDGE_UV):
        layer = bm.loops.layers.uv.get(name)
        if layer is not None and name not in snapshot['existing_layers']:
            bm.loops.layers.uv.remove(layer)
    previous = bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL)
    bm.faces.ensure_lookup_table()
    for index, material_index, history, values in snapshot['faces']:
        face = bm.faces[index]
        face.material_index = material_index
        if previous is not None:
            face[previous] = history
        for name, coordinates in values.items():
            layer = bm.loops.layers.uv.get(name)
            for loop, uv in zip(face.loops, coordinates):
                loop[layer].uv = uv
    if previous is not None and not snapshot['history_existed']:
        bm.faces.layers.int.remove(previous)
    patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
    if patch is not None:
        bm.faces.ensure_lookup_table()
        for index, value in snapshot['patch_ids'].items():
            bm.faces[index][patch] = value
        if not snapshot['patch_existed']:
            bm.faces.layers.int.remove(patch)
    while len(mesh.sprotile_blend_patches) > snapshot['patch_count']:
        mesh.sprotile_blend_patches.remove(len(mesh.sprotile_blend_patches) - 1)
    for name in tuple(SHARED_PATCH_FLOATS.values()) + (SHARED_PATCH_FLAGS,):
        collection = bm.faces.layers.int if name == SHARED_PATCH_FLAGS else bm.faces.layers.float
        layer = collection.get(name)
        if layer is None:
            continue
        if name not in snapshot['metadata_layers']:
            collection.remove(layer)
        else:
            bm.faces.ensure_lookup_table()
            for index, values in snapshot['metadata'].items():
                bm.faces[index][layer] = values[name]
    while len(mesh.materials) > len(snapshot['materials']):
        mesh.materials.pop(index=len(mesh.materials) - 1)
    if snapshot['tag'] is None:
        if BLEND_MESH_TAG in mesh:
            del mesh[BLEND_MESH_TAG]
    else:
        mesh[BLEND_MESH_TAG] = snapshot['tag']
    plan['obj'].active_material_index = snapshot['active_material']
    bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    _blend_restore_uv_choice(mesh, snapshot)


def apply_separate_texture_blend(context):
    settings=validated_blend_settings(active_blend_settings(context))
    tile_a = validated_blend_tile(context.scene.sprotile_blend_a)
    tile_b = validated_blend_tile(context.scene.sprotile_blend_b)
    plans = prepare_blend_plans(context, tile_a, tile_b)
    if not plans:
        return False
    for plan in plans:
        uvs = plan['bm'].loops.layers.uv
        missing = sum(uvs.get(name) is None for name in BLEND_UV_NAMES)
        if len(uvs) + missing > 8:
            raise ValueError("Separate Material needs three blend UV maps; Blender's eight-map limit would be exceeded")
    snapshots = [_blend_snapshot(plan) for plan in plans]
    materials, touched = {}, []
    try:
        for use_tint in {plan['use_tint'] for plan in plans}:
            materials[use_tint] = build_blend_material(tile_a, tile_b, settings, use_tint)
        for plan, snapshot in zip(plans, snapshots):
            touched.append((plan, snapshot))
            obj, bm = plan['obj'], plan['bm']
            mesh = obj.data
            if not mesh.materials:
                mesh.materials.append(None)  # Keep unselected, previously untextured faces untextured.
            material = materials[plan['use_tint']]
            mesh.materials.append(material)
            slot = len(mesh.materials) - 1
            for name in BLEND_UV_NAMES:
                if bm.loops.layers.uv.get(name) is None:
                    bm.loops.layers.uv.new(name)
            previous = bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL) or bm.faces.layers.int.new(BLEND_ORIGINAL_MATERIAL)
            layers = [bm.loops.layers.uv.get(name) for name in BLEND_UV_NAMES]
            patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
            factor = bm.loops.layers.uv.get(SHARED_FACTOR_UV)
            # First face-domain custom data can relocate BMFace wrappers.
            # Plans retain indices and plain UV values, never stale wrappers.
            bm.faces.ensure_lookup_table()
            for index, coordinates in plan['faces']:
                face = bm.faces[index]
                old = obj.material_slots[face.material_index].material if face.material_index < len(obj.material_slots) else None
                if plan['recovered'] or not face[previous] or old is None or not old.get('sprotile_blend_material'):
                    face[previous] = face.material_index + 1
                for layer, values in zip(layers, coordinates):
                    for loop, uv in zip(face.loops, values):
                        loop[layer].uv = uv
                if patch is not None:
                    face[patch] = 0
                if factor is not None:
                    for loop in face.loops:
                        loop[factor].uv = (0.0, 0.0)
                face.material_index = slot
            mesh[BLEND_MESH_TAG] = max(1, plan['blend_version'])
            obj.active_material_index = slot
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
            _blend_restore_uv_choice(mesh, snapshot)
    except Exception:
        for plan, snapshot in reversed(touched):
            _blend_restore_plan(plan, snapshot)
        for material in materials.values():
            if material.users == 0:
                bpy.data.materials.remove(material)
        raise
    tag_redraw_view3d()
    return True


def shared_factor_mapper(controls):
    """Prepare direction/angle once, then map every corner using plain numbers."""
    x, y, offset, reverse = blend_axis(controls)
    position, width = controls.position, max(controls.width, 1e-6)
    mode = 2.0 if controls.smooth else 1.0
    def coordinate(uv):
        value = (uv[0]*x + uv[1]*y + offset - position)/width + .5
        return (1.0-value if reverse else value), mode
    return coordinate


def shared_factor_coordinate(uv, controls):
    return shared_factor_mapper(controls)(uv)


def grass_profile(value):
    triangle=1-abs(2*(value%1)-1)
    return triangle**3*(.8+.2*math.cos(value*2.399963))


def snow_profile(value):
    """Smooth unequal lobes, symmetric so aligned patch endpoints agree."""
    return .5+.35*math.cos(value*math.tau)+.15*math.cos(value*math.pi)


def snow_profile_math(math_node,tangent):
    wave=math_node('snow_phase','MULTIPLY',tangent,math.tau)
    wave=math_node('snow_wave','COSINE',wave)
    wave=math_node('snow_primary','MULTIPLY_ADD',wave,.35,.5)
    broad=math_node('snow_broad_phase','MULTIPLY',tangent,math.pi)
    broad=math_node('snow_broad_wave','COSINE',broad)
    broad=math_node('snow_broad','MULTIPLY',broad,.15)
    return math_node('snow_profile','ADD',wave,broad)


def shared_edge_mapper(controls):
    x,y,_offset,reverse=blend_axis(controls)
    if reverse:x,y=-x,-y
    frequency=controls.edge_frequency
    amount=controls.edge_height/max(controls.width,1e-6) if controls.edge_style!='PLAIN' else 0.
    if controls.edge_style=='SNOW':amount=-amount  # The same edge UV map encodes both styles.
    return lambda uv: ((-y*(uv[0]-.5)+x*(uv[1]-.5))*frequency,amount)


def edge_node(material,key,kind,role):
    node=next((n for n in material.node_tree.nodes if n.get(key)==role),None)
    if node is None:
        node=material.node_tree.nodes.new(kind);node[key]=role;node.label='Sprotile '+role.replace('_',' ').title()
        node.location=(-900+(len(material.node_tree.nodes)%5)*190,-1700-(len(material.node_tree.nodes)//5)*140)
    return node


def edge_profile_nodes(material,key,tangent,amount,base,snow=False):
    links=material.node_tree.links
    def math_node(role,operation,a,b=None,c=None):
        node=edge_node(material,key,'ShaderNodeMath',role);node.operation=operation
        for i,value in enumerate((a,b,c)):
            if value is None:continue
            if isinstance(value,(int,float)):node.inputs[i].default_value=value
            else:links.new(value,node.inputs[i])
        return node.outputs[0]
    if snow:
        profile=snow_profile_math(math_node,tangent)
        return math_node('snow_result','SUBTRACT',base,math_node('snow_amount','MULTIPLY',profile,amount))
    phase=math_node('edge_phase','MULTIPLY',tangent,2.)
    triangle=math_node('edge_triangle','PINGPONG',phase,1.)
    tip=math_node('edge_tip','POWER',triangle,3.)
    variation=math_node('edge_variation_phase','MULTIPLY',tangent,2.399963)
    variation=math_node('edge_variation_wave','COSINE',variation)
    variation=math_node('edge_variation','MULTIPLY_ADD',variation,.2,.8)
    profile=math_node('edge_profile','MULTIPLY',tip,variation)
    displacement=math_node('edge_amount','MULTIPLY',profile,amount)
    return math_node('edge_result','SUBTRACT',base,displacement)


def validate_grass_profile(material,key,tangent,amount,base,snow=False):
    roles={n.get(key):n for n in material.node_tree.nodes if n.get(key)}
    def check(role,operation,*inputs):
        node=roles.get(role)
        if node is None or node.bl_idname!='ShaderNodeMath' or node.operation!=operation or node.mute or node.use_clamp:
            raise ValueError('The grass-edge shader was edited; restore its generated nodes before copying or applying')
        for i,value in enumerate(inputs):
            socket=node.inputs[i]
            if isinstance(value,(int,float)):
                if socket.is_linked or socket.default_value!=struct.unpack('f',struct.pack('f',value))[0]:raise ValueError('Grass-edge shader parameters were edited')
            elif len(socket.links)!=1 or socket.links[0].from_socket!=value:raise ValueError('Grass-edge shader connections were edited')
        return node.outputs[0]
    if snow:
        profile=snow_profile_math(check,tangent)
        return check('snow_result','SUBTRACT',base,check('snow_amount','MULTIPLY',profile,amount))
    phase=check('edge_phase','MULTIPLY',tangent,2.)
    tip=check('edge_tip','POWER',check('edge_triangle','PINGPONG',phase,1.),3.)
    variation=check('edge_variation_phase','MULTIPLY',tangent,2.399963)
    variation=check('edge_variation_wave','COSINE',variation)
    variation=check('edge_variation','MULTIPLY_ADD',variation,.2,.8)
    profile=check('edge_profile','MULTIPLY',tip,variation)
    return check('edge_result','SUBTRACT',base,check('edge_amount','MULTIPLY',profile,amount))


def shared_snow_nodes(material,validate=False):
    """Extend old grass graphs without changing their nodes or positive-strength result."""
    key='sprotile_shared_role';roles=shared_nodes(material);links=material.node_tree.links
    def math_node(role,operation,*values):
        node=roles.get(role) if validate else edge_node(material,key,'ShaderNodeMath',role)
        if validate:
            if node is None or node.bl_idname!='ShaderNodeMath' or node.operation!=operation or node.mute or node.use_clamp:
                raise ValueError('Snow-edge shader nodes were edited; restore them before copying or applying')
        else:node.operation=operation
        for i,value in enumerate(values):
            socket=node.inputs[i]
            if validate:
                if isinstance(value,(int,float)):
                    if socket.is_linked or socket.default_value!=struct.unpack('f',struct.pack('f',value))[0]:raise ValueError('Snow-edge parameters were edited')
                elif len(socket.links)!=1 or socket.links[0].from_socket!=value:raise ValueError('Snow-edge connections were edited')
            elif isinstance(value,(int,float)):socket.default_value=value
            else:links.new(value,socket)
        return node.outputs[0]
    tangent,amount=roles['edge_axes'].outputs['X'],roles['edge_axes'].outputs['Y']
    profile=snow_profile_math(math_node,tangent)
    negative=math_node('snow_negative','MULTIPLY',amount,-1.)
    strength=math_node('snow_strength','MAXIMUM',negative,0.)
    combined=math_node('snow_correction_profile','ADD',roles['edge_profile'].outputs[0],profile)
    correction=math_node('snow_correction','MULTIPLY',combined,strength)
    return math_node('snow_result','SUBTRACT',roles['edge_result'].outputs[0],correction)


def validate_shared_grass(material,require_snow=False):
    roles=shared_nodes(material)
    if not {'edge_uv','edge_axes','factor_axes','gradient_linear','gradient_smoothstep'}.issubset(roles):raise ValueError('Grass-edge shader support is missing')
    uv,axes=roles['edge_uv'],roles['edge_axes']
    if uv.type!='UVMAP' or uv.uv_map!=SHARED_EDGE_UV or uv.mute or axes.mute or axes.bl_idname!='ShaderNodeSeparateXYZ' or len(axes.inputs[0].links)!=1 or axes.inputs[0].links[0].from_socket!=uv.outputs[0]:
        raise ValueError('Grass-edge UV connections were edited')
    output=validate_grass_profile(material,'sprotile_shared_role',axes.outputs['X'],axes.outputs['Y'],roles['factor_axes'].outputs['X'])
    if 'snow_result' in roles:output=shared_snow_nodes(material,validate=True)
    elif require_snow:raise ValueError('Snow-edge shader support is missing; reapply this patch')
    if any(len(roles[name].inputs['Value'].links)!=1 or roles[name].inputs['Value'].links[0].from_socket!=output for name in ('gradient_linear','gradient_smoothstep')):
        raise ValueError('Grass-edge gradient connections were edited')


def restore_edge_support(journal):
    material=journal['material'];nodes=material.node_tree.nodes;links=material.node_tree.links
    for node in list(nodes):
        if node.as_pointer() not in journal['nodes']:nodes.remove(node)
    for source,destination in journal['links']:links.new(source,destination)
    nodes.active=journal['active']


def ensure_shared_edge_support(material,snow=False):
    roles=shared_nodes(material);links=material.node_tree.links
    if 'edge_result' in roles:
        required={'edge_uv','edge_axes','edge_phase','edge_triangle','edge_tip','edge_variation_phase','edge_variation_wave','edge_variation','edge_profile','edge_amount'}
        if not required.issubset(roles) or roles['edge_uv'].uv_map!=SHARED_EDGE_UV:
            raise ValueError('Grass edge shader support was edited; repair the material before applying')
        validate_shared_grass(material)
        if not snow or 'snow_result' in roles:return None
    destinations=[roles[name].inputs['Value'] for name in ('gradient_linear','gradient_smoothstep')]
    source=roles['edge_result'].outputs[0] if 'edge_result' in roles else roles['factor_axes'].outputs['X']
    if any(len(socket.links)!=1 or socket.links[0].from_socket!=source for socket in destinations):
        raise ValueError('The shared gradient was edited; restore it before adding a grass edge')
    journal=dict(material=material,nodes={n.as_pointer() for n in material.node_tree.nodes},links=[(source,d) for d in destinations],active=material.node_tree.nodes.active)
    try:
        result=source
        if 'edge_result' not in roles:
            uv=edge_node(material,'sprotile_shared_role','ShaderNodeUVMap','edge_uv');uv.uv_map=SHARED_EDGE_UV
            axes=edge_node(material,'sprotile_shared_role','ShaderNodeSeparateXYZ','edge_axes');links.new(uv.outputs[0],axes.inputs[0])
            result=edge_profile_nodes(material,'sprotile_shared_role',axes.outputs['X'],axes.outputs['Y'],source)
        if snow:result=shared_snow_nodes(material)
        for destination in destinations:links.new(result,destination)
        material.node_tree.nodes.active=journal['active']
        return journal
    except Exception:restore_edge_support(journal);raise


def shared_patch_face(mesh, patch_id, faces, membership):
    key = (mesh.as_pointer(), getattr(mesh, 'session_uid', 0), patch_id, mesh.is_editmode)
    hint = _shared_patch_hints.get(key, -1)
    if mesh.is_editmode:
        faces.ensure_lookup_table()
        value = lambda face: face[membership]
    else:
        value = lambda face: membership.data[face.index].value
    if 0 <= hint < len(faces) and value(faces[hint]) == patch_id:
        return faces[hint]
    for index, face in enumerate(faces):
        if value(face) == patch_id:
            if len(_shared_patch_hints) >= SHARED_HINT_LIMIT:
                _shared_patch_hints.clear()
            _shared_patch_hints[key] = index
            return face
    _shared_patch_hints.pop(key, None)
    return None


def update_shared_patch(controls, _context=None, *, change=None):
    """Only this patch's factor UVs change; Tint and authored/sample UVs stay intact."""
    mesh = controls.id_data
    if not isinstance(mesh, bpy.types.Mesh) or controls.patch_id <= 0:
        return
    values = {name: getattr(controls, name) for name in BLEND_CONTROL_FIELDS}
    if change is not None:
        field, value = change
        values[field] = BLEND_DIRECTIONS[value][0] if field == 'direction' else (EDGE_STYLES[value][0] if field=='edge_style' else value)
    settings = BlendSettings(**values)
    x, y, offset, reverse = blend_axis(settings)
    width = max(settings.width, 1e-6)
    mode = 2.0 if settings.smooth else 1.0
    changed = False

    def metadata(previous):
        if change[0] == 'direction':
            return (int(previous) & ~11) | blend_direction_flag(int(change[1]))
        if change[0] == 'smooth':
            return (int(previous) & ~4) | (4 if change[1] else 0)
        if change[0] == 'edge_style':
            return (int(previous) & ~48) | (16 if change[1]==1 else 32 if change[1]==2 else 0)
        return change[1]

    def coordinate(uv):
        value = (uv[0] * x + uv[1] * y + offset - settings.position) / width + 0.5
        return (1.0 - value if reverse else value), mode
    edge_coordinate=shared_edge_mapper(settings)
    if mesh.is_editmode:
        bm = bmesh.from_edit_mesh(mesh)
        patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
        mask, factor = (bm.loops.layers.uv.get(name) for name in (BLEND_UV_NAMES[2], SHARED_FACTOR_UV))
        edge=bm.loops.layers.uv.get(SHARED_EDGE_UV)
        if patch is None or mask is None or factor is None:
            return
        data = None
        if change is not None:
            field = change[0]
            data = (bm.faces.layers.float if field in SHARED_PATCH_FLOATS else bm.faces.layers.int).get(
                SHARED_PATCH_FLOATS.get(field, SHARED_PATCH_FLAGS))
            if data is None and field in {'angle','edge_height','edge_frequency'}:
                data = bm.faces.layers.float.new(SHARED_PATCH_FLOATS[field])
            if data is None:
                return
        for face in bm.faces:
            if face[patch] == controls.patch_id:
                changed = True
                if data is not None:
                    face[data] = metadata(face[data])
                for loop in face.loops:
                    loop[factor].uv = coordinate(loop[mask].uv)
                    if edge is not None:loop[edge].uv=edge_coordinate(loop[mask].uv)
        if changed:
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    else:
        patch = mesh.attributes.get(SHARED_PATCH_ID)
        mask, factor = (mesh.uv_layers.get(name) for name in (BLEND_UV_NAMES[2], SHARED_FACTOR_UV))
        edge=mesh.uv_layers.get(SHARED_EDGE_UV)
        if patch is None or mask is None or factor is None:
            return
        data = mesh.attributes.get(SHARED_PATCH_FLOATS.get(change[0], SHARED_PATCH_FLAGS)) if change else None
        if change and change[0] in {'angle','edge_height','edge_frequency'} and data is None:
            data = mesh.attributes.new(SHARED_PATCH_FLOATS[change[0]], 'FLOAT', 'FACE')
        if change is not None and data is None:
            return
        for face in mesh.polygons:
            if patch.data[face.index].value == controls.patch_id:
                changed = True
                if data is not None:
                    entry = data.data[face.index]
                    entry.value = metadata(entry.value)
                for index in face.loop_indices:
                    factor.data[index].uv = coordinate(mask.data[index].uv)
                    if edge is not None:edge.data[index].uv=edge_coordinate(mask.data[index].uv)
        if changed:
            mesh.update()
    if changed:
        tag_redraw_view3d()


def shared_patch_property(controls, field, default):
    """Face data participates in Blender's mesh Undo; collection ID props alone do not."""
    mesh = controls.id_data
    if controls.patch_id > 0:
        name = SHARED_PATCH_FLOATS.get(field, SHARED_PATCH_FLAGS)
        if mesh.is_editmode:
            bm = bmesh.from_edit_mesh(mesh)
            patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
            data = (bm.faces.layers.float if field in SHARED_PATCH_FLOATS else bm.faces.layers.int).get(name)
            face = shared_patch_face(mesh, controls.patch_id, bm.faces, patch) if patch is not None else None
            value = face[data] if face is not None and data is not None else None
        else:
            patch, data = mesh.attributes.get(SHARED_PATCH_ID), mesh.attributes.get(name)
            face = shared_patch_face(mesh, controls.patch_id, mesh.polygons, patch) if patch is not None else None
            value = data.data[face.index].value if face is not None and data is not None else None
        if value is not None:
            if field=='edge_style':return 2 if int(value)&32 else 1 if int(value)&16 else 0
            if field=='edge_frequency' and value<1:return 8.
            return (4 if int(value) & 8 else int(value) & 3) if field == 'direction' else (bool(int(value) & 4) if field == 'smooth' else value)
        if field == 'angle' and face is not None:
            return 0.0  # Old files and Undo before the angle layer was created.
        if field in {'edge_height','edge_frequency'} and face is not None:
            return .12 if field=='edge_height' else 8.
    return controls.get(field, default)


def set_shared_patch_property(controls, field, value):
    if field in SHARED_PATCH_FLOATS:
        value = struct.unpack('f', struct.pack('f', value))[0]
    if controls.patch_id <= 0:
        controls[field] = value
        return
    if field=='edge_style' and value in (1,2):
        mesh=controls.id_data
        exists=(bmesh.from_edit_mesh(mesh).loops.layers.uv.get(SHARED_EDGE_UV) is not None if mesh.is_editmode else mesh.uv_layers.get(SHARED_EDGE_UV) is not None)
        if not exists:raise ValueError('Choose New Blend, select an edge style and Apply before editing this patch')
        if mesh.is_editmode:
            bm=bmesh.from_edit_mesh(mesh);membership=bm.faces.layers.int.get(SHARED_PATCH_ID)
            slots={f.material_index for f in bm.faces if membership is not None and f[membership]==controls.patch_id}
        else:
            membership=mesh.attributes.get(SHARED_PATCH_ID)
            slots={f.material_index for f in mesh.polygons if membership is not None and membership.data[f.index].value==controls.patch_id}
        for slot in slots:
            if slot>=len(mesh.materials) or mesh.materials[slot] is None:raise ValueError('The patch material is missing; reapply before changing edge style')
            validate_shared_grass(mesh.materials[slot],require_snow=value==2)
    if shared_patch_property(controls, field, None) == value:
        return  # No UV writes, dependency-graph update or redraw for a no-op.
    controls[field] = value
    update_shared_patch(controls, change=(field, value))


class SprotileBlendPatch(bpy.types.PropertyGroup):
    feather_percent: FloatProperty(name='Feather',description='Total fade width as a percentage of the patch; 2% fades about 1% on each side of the edge',
        subtype='PERCENTAGE',min=0,max=200,get=lambda self:self.width*100,set=lambda self,value:setattr(self,'width',value/100))
    patch_id: IntProperty(default=0)
    direction: EnumProperty(name="Direction", items=BLEND_DIRECTIONS,
        get=lambda self: shared_patch_property(self, 'direction', 3),
        set=lambda self, value: set_shared_patch_property(self, 'direction', value))
    position: FloatProperty(name="Position", min=0.0, max=1.0,
        get=lambda self: shared_patch_property(self, 'position', 0.5),
        set=lambda self, value: set_shared_patch_property(self, 'position', value))
    width: FloatProperty(name="Blend Width", min=0.0, max=2.0,
        get=lambda self: shared_patch_property(self, 'width', 0.35),
        set=lambda self, value: set_shared_patch_property(self, 'width', value))
    smooth: BoolProperty(name="Smooth Transition",
        get=lambda self: shared_patch_property(self, 'smooth', True),
        set=lambda self, value: set_shared_patch_property(self, 'smooth', value))
    angle: FloatProperty(name="Angle", description="Blend direction in patch UVs: 0 degrees right, 90 degrees up",
        subtype='ANGLE', min=0.0, max=math.tau,
        get=lambda self: shared_patch_property(self, 'angle', 0.0),
        set=lambda self, value: set_shared_patch_property(self, 'angle', value))
    edge_style: EnumProperty(name='Edge',items=EDGE_STYLES,
        get=lambda self:shared_patch_property(self,'edge_style',0),set=lambda self,value:set_shared_patch_property(self,'edge_style',value))
    edge_height: FloatProperty(name='Tuft Height',min=0,max=.5,
        get=lambda self:shared_patch_property(self,'edge_height',.12),set=lambda self,value:set_shared_patch_property(self,'edge_height',value))
    edge_frequency: FloatProperty(name='Tuft Count',min=1,max=64,
        get=lambda self:shared_patch_property(self,'edge_frequency',8.),set=lambda self,value:set_shared_patch_property(self,'edge_frequency',value))


def active_shared_patch(context):
    obj = context.active_object
    if not is_editable_mesh(obj):
        return None
    bm = bmesh.from_edit_mesh(obj.data)
    face, patch = bm.faces.active, bm.faces.layers.int.get(SHARED_PATCH_ID)
    if patch is None:
        return None
    if face is None or not face.select or face.hide:
        # Vertex/edge selection often has no active BMFace. A single selected
        # patch is unambiguous and must still expose its live controls.
        face = None
        for item in bm.faces:
            if item.select and not item.hide:
                if item[patch] == 0 or (face is not None and item[patch] != face[patch]):
                    return None
                if face is None:
                    face = item
        if face is None:
            return None
    if face.material_index >= len(obj.material_slots):
        return None
    material = obj.material_slots[face.material_index].material
    if material is None or not material.get(SHARED_MATERIAL_TAG):
        return None
    return next((item for item in obj.data.sprotile_blend_patches if item.patch_id == face[patch]), None)


def shared_nodes(material):
    if material is None or not material.use_nodes or material.node_tree is None:
        return {}
    return {node.get('sprotile_shared_role'): node for node in material.node_tree.nodes
            if node.get('sprotile_shared_role')}


def shared_atlas_node(material, image):
    if material is None or material.library is not None or not material.use_nodes or material.node_tree is None:
        raise ValueError("Shared blending needs an editable atlas material on every selected face")
    if material.get(SHARED_MATERIAL_TAG):
        roles = shared_nodes(material)
        required = {'original', 'uv_0', 'uv_1', 'texture_a', 'texture_b', 'factor', 'factor_axes',
                    'gradient_linear', 'gradient_smoothstep', 'smooth', 'curve', 'tiles', 'enabled', 'result'}
        if not required.issubset(roles) or any(roles[key].image != image for key in ('original', 'texture_a', 'texture_b')):
            raise ValueError("The shared blend graph was changed or uses another atlas; repair it or use Separate Material")
        return roles['original']
    candidates = [node for node in material.node_tree.nodes
                  if node.type == 'TEX_IMAGE' and node.image == image and node.outputs['Color'].is_linked]
    if len(candidates) != 1:
        raise ValueError("Shared blending needs one connected atlas image node; use Separate Material for complex/grouped shaders")
    # Avoid changing an image used only for a normal/displacement branch.
    if image_from_material(material) != image:
        raise ValueError("The selected material's visible atlas does not match A/B")
    return candidates[0]


def upgrade_shared_material(material, original):
    """Insert before existing Tint/lighting. Return a rollback journal, never clear user nodes."""
    if material.get(SHARED_MATERIAL_TAG):
        return None
    nodes, links = material.node_tree.nodes, material.node_tree.links
    journal = dict(material=material, nodes=set(node.as_pointer() for node in nodes),
                   original=original, destinations=[link.to_socket for link in original.outputs['Color'].links],
                   role=original.get('sprotile_shared_role'), active=nodes.active)
    try:
        original['sprotile_shared_role'] = 'original'
        origin = original.location.copy()

        def node(kind, role, x, y):
            item = nodes.new(kind)
            item['sprotile_shared_role'] = role
            item.label = 'Sprotile ' + role.replace('_', ' ').title()
            item.location = (origin.x + x, origin.y + y)
            return item

        samples = []
        for index, name in enumerate(BLEND_UV_NAMES[:2]):
            uv = node('ShaderNodeUVMap', 'uv_' + str(index), -600, -300 - index * 240)
            uv.uv_map = name
            tex = node('ShaderNodeTexImage', 'texture_a' if index == 0 else 'texture_b', -380, -300 - index * 240)
            tex.image = original.image
            tex.interpolation = original.interpolation
            tex.extension = original.extension
            links.new(uv.outputs[0], tex.inputs[0])
            samples.append(tex)
        uv = node('ShaderNodeUVMap', 'factor', -900, -850)
        uv.uv_map = SHARED_FACTOR_UV
        axis = node('ShaderNodeSeparateXYZ', 'factor_axes', -680, -850)
        links.new(uv.outputs[0], axis.inputs[0])
        gradients = []
        for index, interpolation in enumerate(('LINEAR', 'SMOOTHSTEP')):
            gradient = node('ShaderNodeMapRange', 'gradient_' + interpolation.lower(), -420, -850 - index * 260)
            gradient.data_type = 'FLOAT'
            gradient.interpolation_type = interpolation
            gradient.clamp = True
            links.new(axis.outputs['X'], gradient.inputs['Value'])
            gradients.append(gradient)
        smooth = node('ShaderNodeMath', 'smooth', -420, -1420)
        smooth.operation = 'GREATER_THAN'; smooth.inputs[1].default_value = 1.5
        links.new(axis.outputs['Y'], smooth.inputs[0])
        factor = node('ShaderNodeMixRGB', 'curve', -120, -850)
        links.new(smooth.outputs[0], factor.inputs[0])
        links.new(gradients[0].outputs[0], factor.inputs[1])
        links.new(gradients[1].outputs[0], factor.inputs[2])
        mix = node('ShaderNodeMixRGB', 'tiles', -100, -300)
        links.new(factor.outputs[0], mix.inputs[0])
        links.new(samples[0].outputs['Color'], mix.inputs[1])
        links.new(samples[1].outputs['Color'], mix.inputs[2])
        enabled = node('ShaderNodeMath', 'enabled', -120, -1150)
        enabled.operation = 'GREATER_THAN'; enabled.inputs[1].default_value = 0.5
        links.new(axis.outputs['Y'], enabled.inputs[0])
        result = node('ShaderNodeMixRGB', 'result', 150, -100)
        links.new(enabled.outputs[0], result.inputs[0])
        links.new(original.outputs['Color'], result.inputs[1])
        links.new(mix.outputs[0], result.inputs[2])
        for socket in journal['destinations']:
            links.new(result.outputs[0], socket)
        material[SHARED_MATERIAL_TAG] = 1
        nodes.active = journal['active']
        return journal
    except Exception:
        restore_shared_material(journal)
        raise


def restore_shared_material(journal):
    material = journal['material']
    nodes, links = material.node_tree.nodes, material.node_tree.links
    for node in list(nodes):
        if node.as_pointer() not in journal['nodes']:
            nodes.remove(node)
    original = journal['original']
    for socket in journal['destinations']:
        links.new(original.outputs['Color'], socket)
    if journal['role'] is None:
        if 'sprotile_shared_role' in original:
            del original['sprotile_shared_role']
    else:
        original['sprotile_shared_role'] = journal['role']
    if SHARED_MATERIAL_TAG in material:
        del material[SHARED_MATERIAL_TAG]
    nodes.active = journal['active']


def apply_shared_texture_blend(context):
    settings=validated_blend_settings(active_blend_settings(context))
    tile_a = validated_blend_tile(context.scene.sprotile_blend_a)
    tile_b = validated_blend_tile(context.scene.sprotile_blend_b)
    if tile_a['image'] != tile_b['image']:
        raise ValueError("Existing Material blends two tiles from the same atlas; choose Separate Material for different images")
    # Check every selected instance before mesh deduplication, including objects
    # whose linked mesh is visited through a different Data-linked instance.
    edited = edit_mesh_objects(context)
    edited_meshes = {obj.data.as_pointer() for obj in edited}
    instances = list(edited)
    for obj in getattr(context, 'selected_objects', ()):
        if obj.type == 'MESH' and obj.data.as_pointer() in edited_meshes and obj not in instances:
            instances.append(obj)
    for obj in instances:
        bm = bmesh.from_edit_mesh(obj.data)
        for face in bm.faces:
            if face.select and not face.hide and face.material_index < len(obj.material_slots):
                if obj.material_slots[face.material_index].link != 'DATA':
                    raise ValueError("Shared blending needs Data-linked material slots; switch the slot link or use Separate Material")
    plans = prepare_blend_plans(context, tile_a, tile_b)
    if not plans:
        return False
    upgrades = {}
    for plan in plans:
        obj, bm = plan['obj'], plan['bm']
        if bm.loops.layers.uv.active is None:
            raise ValueError("Existing Material needs an original UV map; use Separate Material for an untextured mesh")
        if plan['blend_version'] < 2 and bm.loops.layers.uv.get(SHARED_FACTOR_UV):
            raise ValueError("Reserved SprotileBlend_Factor UV map already exists; rename that user map first")
        required_uvs=BLEND_UV_NAMES+(SHARED_FACTOR_UV,)+((SHARED_EDGE_UV,) if settings['edge_style']!='PLAIN' else ())
        missing_uvs = sum(bm.loops.layers.uv.get(name) is None for name in required_uvs)
        if len(bm.loops.layers.uv) + missing_uvs > 8:
            raise ValueError("Existing Material needs "+('five' if settings['edge_style']!='PLAIN' else 'four')+" blend UV maps; Blender's eight-map limit would be exceeded")
        attribute = obj.data.attributes.get(SHARED_PATCH_ID)
        patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
        if attribute is not None and (patch is None or plan['blend_version'] < 2):
            raise ValueError("Reserved patch-id attribute already exists or has an incompatible type")
        for name in tuple(SHARED_PATCH_FLOATS.values()) + (SHARED_PATCH_FLAGS,):
            collection = bm.faces.layers.int if name == SHARED_PATCH_FLAGS else bm.faces.layers.float
            if obj.data.attributes.get(name) is not None and (collection.get(name) is None or plan['blend_version'] < 2):
                raise ValueError("Reserved blend-settings attribute already exists or has an incompatible type")
        history = bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL)
        plan['slots'] = {}
        for index, _ in plan['faces']:
            face = bm.faces[index]
            slot = face.material_index
            material = obj.material_slots[slot].material if slot < len(obj.material_slots) else None
            if material and material.get('sprotile_blend_material'):
                if plan['recovered']:
                    raise ValueError("The original material binding was lost after a mesh edit; assign the source atlas material or use Separate Material")
                if history is None or face[history] <= 0:
                    raise ValueError("This separate blend has no original atlas binding; restore an atlas material first")
                slot = face[history] - 1
                material = obj.material_slots[slot].material if slot < len(obj.material_slots) else None
            if slot < len(obj.material_slots) and obj.material_slots[slot].link != 'DATA':
                raise ValueError("Shared blending needs Data-linked material slots; switch the slot link or use Separate Material")
            key = material.as_pointer() if material is not None else None
            if key not in upgrades:
                original = shared_atlas_node(material, tile_a['image'])
                upgrades[key] = (material, original)
            plan['slots'][index] = slot
    snapshots = [_blend_snapshot(plan) for plan in plans]
    journals, touched, edge_journals = [], [], []
    try:
        for material, original in upgrades.values():
            journal = upgrade_shared_material(material, original)
            if journal is not None:
                journals.append(journal)
            if settings['edge_style']!='PLAIN':
                edge_journal=ensure_shared_edge_support(material,snow=settings['edge_style']=='SNOW')
                if edge_journal is not None:edge_journals.append(edge_journal)
        for plan, snapshot in zip(plans, snapshots):
            touched.append((plan, snapshot))
            mesh, bm = plan['obj'].data, plan['bm']
            for name in BLEND_UV_NAMES + (SHARED_FACTOR_UV,) + ((SHARED_EDGE_UV,) if settings['edge_style']!='PLAIN' else ()):
                if bm.loops.layers.uv.get(name) is None:
                    bm.loops.layers.uv.new(name)
            if bm.faces.layers.int.get(SHARED_PATCH_ID) is None:
                bm.faces.layers.int.new(SHARED_PATCH_ID)
            for name in SHARED_PATCH_FLOATS.values():
                if bm.faces.layers.float.get(name) is None:
                    bm.faces.layers.float.new(name)
            if bm.faces.layers.int.get(SHARED_PATCH_FLAGS) is None:
                bm.faces.layers.int.new(SHARED_PATCH_FLAGS)
            layers = [bm.loops.layers.uv.get(name) for name in BLEND_UV_NAMES]
            factor = bm.loops.layers.uv.get(SHARED_FACTOR_UV)
            edge=bm.loops.layers.uv.get(SHARED_EDGE_UV)
            patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
            metadata = {key: bm.faces.layers.float.get(name) for key, name in SHARED_PATCH_FLOATS.items()}
            flags = bm.faces.layers.int.get(SHARED_PATCH_FLAGS)
            bm.faces.ensure_lookup_table()
            records = {item.patch_id: item for item in mesh.sprotile_blend_patches}
            counts = defaultdict(int)
            for face in bm.faces:
                counts[face[patch]] += 1
            largest = max(max(records, default=0), max(counts, default=0))
            patch_settings = {}
            for indices in plan['patches']:
                candidate = bm.faces[indices[0]][patch]
                controls = records.get(candidate)
                if (controls is None or counts[candidate] != len(indices)
                        or any(bm.faces[index][patch] != candidate for index in indices)):
                    controls = mesh.sprotile_blend_patches.add()
                    for name, value in settings.items():
                        setattr(controls, name, value)
                    largest += 1
                    controls.patch_id = largest
                    controls.name = 'Patch ' + str(controls.patch_id)
                # A complete existing patch can reuse its record. Keeping old
                # records for partial splits preserves Edit Mode Undo history.
                for index in indices:
                    patch_settings[index] = controls
            patch_values = BlendSettings(*(settings[name] for name in BLEND_CONTROL_FIELDS))
            factor_coordinate = shared_factor_mapper(patch_values)
            edge_coordinate=shared_edge_mapper(patch_values) if edge is not None else None
            for index, coordinates in plan['faces']:
                face = bm.faces[index]
                controls = patch_settings[index]
                for layer, values in zip(layers, coordinates):
                    for loop, uv in zip(face.loops, values):
                        loop[layer].uv = uv
                for loop in face.loops:
                    loop[factor].uv = factor_coordinate(loop[layers[2]].uv)
                    if edge is not None:loop[edge].uv=edge_coordinate(loop[layers[2]].uv)
                for key, layer in metadata.items():
                    face[layer] = getattr(patch_values, key)
                face[flags] = blend_direction_flag([item[0] for item in BLEND_DIRECTIONS].index(patch_values.direction)) | (4 if patch_values.smooth else 0) | (32 if patch_values.edge_style=='SNOW' else 16 if patch_values.edge_style=='GRASS' else 0)
                face[patch] = controls.patch_id
                face.material_index = plan['slots'][index]
            mesh[BLEND_MESH_TAG] = 3 if edge is not None else 2
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
            _blend_restore_uv_choice(mesh, snapshot)
    except Exception:
        for plan, snapshot in reversed(touched):
            _blend_restore_plan(plan, snapshot)
        for journal in reversed(edge_journals):restore_edge_support(journal)
        for journal in reversed(journals):
            restore_shared_material(journal)
        raise
    tag_redraw_view3d()
    return True


def active_blend_settings(context):
    """Preserve the active blend's appearance when changing material modes."""
    if context.scene.sprotile_blend_settings_source == 'NEW':
        return context.scene.sprotile_blend_defaults
    patch = active_shared_patch(context)
    if patch is not None:
        return patch
    material = active_blend_material(context)
    return material.sprotile_blend_controls if material else context.scene.sprotile_blend_defaults


def blend_uv_usage(mesh, shared, grass=False):
    """Read live Edit Mode layers without scanning faces or creating UV data."""
    layers = bmesh.from_edit_mesh(mesh).loops.layers.uv if mesh.is_editmode else mesh.uv_layers
    required = BLEND_UV_NAMES + ((SHARED_FACTOR_UV,) if shared else ()) + ((SHARED_EDGE_UV,) if shared and grass else ())
    return len(layers), sum(layers.get(name) is None for name in required)


def apply_texture_blend(context):
    if context.scene.sprotile_blend_material_mode == 'SEPARATE':
        applied = apply_separate_texture_blend(context)
    else:
        applied = apply_shared_texture_blend(context)
    if applied:
        context.scene.sprotile_blend_settings_source = 'ACTIVE'
    return applied


def affine_uv(coefficients, uv):
    a,b,c,d,e,f = coefficients
    return a*uv[0]+b*uv[1]+c, d*uv[0]+e*uv[1]+f


def sample_uv_bounds(coefficients):
    if not all(math.isfinite(x) for x in coefficients):
        raise ValueError('Copied blend has invalid UV coordinates; pipette it again')
    a,b,c,d,e,f = coefficients
    if abs(a*e-b*d) <= 1e-16:
        raise ValueError('Copied blend has collapsed UVs; pipette a valid patch')
    corners = [affine_uv(coefficients,uv) for uv in ((0,0),(1,0),(1,1),(0,1))]
    low = tuple(min(uv[i] for uv in corners) for i in (0,1))
    high = tuple(max(uv[i] for uv in corners) for i in (0,1))
    if min(low) < -2e-6 or max(high) > 1+2e-6:
        raise ValueError('Copied blend samples outside the atlas; repair its UVs first')
    return low[0],low[1],high[0]-low[0],high[1]-low[1]


def sampled_uv_transforms(loops, mask, layers):
    """Sample A/B together without duplicate per-corner coordinate arrays."""
    if not loops:
        raise ValueError('There are no blend corners to copy')
    p = tuple(loops[0][mask].uv)
    j,furthest = 0,-1.0
    for i,loop in enumerate(loops):
        uv = loop[mask].uv
        if not all(math.isfinite(value) for value in uv):
            raise ValueError('Blend contains invalid UVs')
        distance = (uv[0]-p[0])**2+(uv[1]-p[1])**2
        if distance > furthest:j,furthest = i,distance
    q = tuple(loops[j][mask].uv)
    def determinant(r):return (q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])
    k,largest = 0,-1.0
    for i,loop in enumerate(loops):
        area = abs(determinant(loop[mask].uv))
        if area > largest:k,largest = i,area
    r = tuple(loops[k][mask].uv);det = determinant(r)
    if abs(det) <= 1e-12:
        raise ValueError('Blend mask is collapsed; pick a complete valid patch')
    transforms = []
    for layer in layers:
        target = [tuple(loops[index][layer].uv) for index in (0,j,k)]
        if not all(math.isfinite(value) for uv in target for value in uv):
            raise ValueError('Blend contains invalid UVs')
        coefficients = []
        for axis in (0,1):
            v0,v1,v2 = (uv[axis] for uv in target)
            a = ((v1-v0)*(r[1]-p[1])-(v2-v0)*(q[1]-p[1]))/det
            b = ((q[0]-p[0])*(v2-v0)-(r[0]-p[0])*(v1-v0))/det
            coefficients.extend((a,b,v0-a*p[0]-b*p[1]))
        sample_uv_bounds(coefficients)
        transforms.append(tuple(coefficients))
    for loop in loops:
        uv = loop[mask].uv
        for layer,coefficients in zip(layers,transforms):
            actual = loop[layer].uv
            if not all(math.isfinite(value) for value in actual):
                raise ValueError('Blend contains invalid UVs')
            expected = affine_uv(coefficients,uv)
            if max(abs(a-b) for a,b in zip(actual,expected)) > 2e-6:
                raise ValueError('This patch has mixed or hand-edited tile layouts; pick one consistent blend patch')
    return transforms


def sampled_uv_transform(loops, mask, layer):
    return sampled_uv_transforms(loops,mask,[layer])[0]


def validate_copy_gradient(material, settings):
    """Reject a custom separate-material gradient that no longer matches its controls."""
    nodes = blend_nodes(material)
    gradient, axis, mask = (nodes.get(name) for name in ('gradient','mask_axis','mask_uv'))
    if (gradient is None or gradient.bl_idname!='ShaderNodeMapRange'
            or axis is None or axis.bl_idname!='ShaderNodeSeparateXYZ'
            or mask is None or mask.bl_idname!='ShaderNodeUVMap' or mask.uv_map!=BLEND_UV_NAMES[2]
            or any(node.mute for node in (gradient,axis,mask))):
        raise ValueError('The blend gradient nodes were edited; restore the generated gradient before copying')
    controls = BlendSettings(**settings)
    x,y,offset,reverse = blend_axis(controls)
    width = max(controls.width,1e-6)
    expected = (controls.position-width*.5,controls.position+width*.5,1.0 if reverse else 0.0,0.0 if reverse else 1.0)
    expected = tuple(struct.unpack('f',struct.pack('f',value))[0] for value in expected)
    if (gradient.data_type!='FLOAT' or not gradient.clamp
            or gradient.interpolation_type!=('SMOOTHSTEP' if controls.smooth else 'LINEAR')
            or any(gradient.inputs[i].is_linked for i in range(1,5))
            or tuple(gradient.inputs[i].default_value for i in range(1,5))!=expected):
        raise ValueError('The shader gradient differs from its controls; reapply this blend before copying')
    def connected(destination, source):
        return len(destination.links)==1 and destination.links[0].from_socket==source
    if not connected(axis.inputs[0],mask.outputs[0]):
        raise ValueError('The blend mask connection was edited; restore it before copying')
    source = axis.outputs[0 if x else 1]
    if controls.direction=='ANGLE':
        dot,shift = nodes.get('angle_dot'),nodes.get('angle_offset')
        if (dot is None or dot.bl_idname!='ShaderNodeVectorMath' or dot.operation!='DOT_PRODUCT'
                or shift is None or shift.bl_idname!='ShaderNodeMath' or shift.operation!='ADD'
                or dot.mute or shift.mute or shift.use_clamp
                or dot.inputs[1].is_linked or shift.inputs[1].is_linked
                or not connected(dot.inputs[0],mask.outputs[0])
                or not connected(shift.inputs[0],dot.outputs['Value'])
                or tuple(dot.inputs[1].default_value)!=tuple(struct.unpack('f',struct.pack('f',v))[0] for v in (x,y,0))
                or shift.inputs[1].default_value!=struct.unpack('f',struct.pack('f',offset))[0]):
            raise ValueError('The blend angle nodes were edited; restore them before copying')
        source = shift.outputs[0]
    if controls.edge_style!='PLAIN':
        dot,center,strength=(nodes.get(name) for name in ('edge_tangent_dot','edge_tangent_center','edge_strength'))
        tx,ty=(-y,x) if not reverse else (y,-x);tx*=controls.edge_frequency;ty*=controls.edge_frequency
        f32=lambda v:struct.unpack('f',struct.pack('f',v))[0]
        if (dot is None or dot.bl_idname!='ShaderNodeVectorMath' or dot.operation!='DOT_PRODUCT'
                or center is None or center.bl_idname!='ShaderNodeMath' or center.operation!='ADD'
                or strength is None or strength.bl_idname!='ShaderNodeValue'
                or tuple(dot.inputs[1].default_value)!=tuple(f32(v) for v in (tx,ty,0))
                or center.inputs[1].default_value!=f32(-.5*(tx+ty))
                or strength.outputs[0].default_value!=f32(controls.edge_height*(-1 if reverse else 1))
                or not connected(dot.inputs[0],mask.outputs[0]) or not connected(center.inputs[0],dot.outputs['Value'])):
            raise ValueError('Grass-edge controls differ from their shader; reapply before copying')
        source=validate_grass_profile(material,'sprotile_blend_role',center.outputs[0],strength.outputs[0],source,snow=controls.edge_style=='SNOW')
    if not connected(gradient.inputs[0],source):
        raise ValueError('The blend gradient connection was edited; restore it before copying')


def read_blend_recipe(context):
    obj = context.active_object
    if not is_editable_mesh(obj):
        raise ValueError('Select a blended face in Edit Mode')
    bm = bmesh.from_edit_mesh(obj.data)
    selected = [f for f in bm.faces if f.select and not f.hide]
    face = bm.faces.active
    if face is None or not face.select or face.hide:
        if len(selected) != 1:
            raise ValueError('Make a face in the blend active, or select just one face to pipette')
        face = selected[0]
    return blend_recipe_from_face(obj,bm,face)


def blend_recipe_from_face(obj,bm,face,source_faces=None):
    material = obj.material_slots[face.material_index].material if face.material_index < len(obj.material_slots) else None
    if material is None:
        raise ValueError('The active face has no blend material')
    separate = bool(material.get('sprotile_blend_material'))
    membership = bm.faces.layers.int.get(SHARED_PATCH_ID)
    if separate:
        if source_faces is None:
            eligible = [f for f in bm.faces if f.material_index == face.material_index]
            faces = next(patch for patch in connected_face_patches(eligible) if face in patch)
        else:faces = source_faces
        nodes = blend_nodes(material)
        settings = {key:getattr(material.sprotile_blend_controls,key) for key in BLEND_CONTROL_FIELDS}
    elif material.get(SHARED_MATERIAL_TAG) and membership is not None and face[membership] > 0:
        faces = source_faces if source_faces is not None else [f for f in bm.faces if f[membership] == face[membership]]
        flags = bm.faces.layers.int.get(SHARED_PATCH_FLAGS)
        fields = {key:bm.faces.layers.float.get(name) for key,name in SHARED_PATCH_FLOATS.items()}
        if flags is None or any(fields[key] is None for key in ('position','width')):
            raise ValueError('Blend settings are incomplete; reapply the patch before copying it')
        def values(f):
            bits = f[flags]
            if bits&48==48:raise ValueError('Patch edge flags are inconsistent; reapply before copying')
            return dict(direction=BLEND_DIRECTIONS[4 if bits & 8 else bits & 3][0],smooth=bool(bits & 4),edge_style='SNOW' if bits&32 else 'GRASS' if bits&16 else 'PLAIN',
                        **{key:({'edge_height':.12,'edge_frequency':8.}[key] if key in {'edge_height','edge_frequency'} and not bits&48 else
                                (f[layer] if layer is not None else {'angle':0.,'edge_height':.12,'edge_frequency':8.}[key])) for key,layer in fields.items()})
        settings = values(face)
        if any(values(f) != settings for f in faces):
            raise ValueError('Patch IDs contain mixed settings after mesh edits; reapply this patch before copying it')
        nodes = shared_nodes(material)
    else:
        raise ValueError('The active face is not a Sprotile blend; use the ordinary tile pipette')
    validate_blend_settings(settings)
    if separate:
        validate_copy_gradient(material,settings)
    images = [getattr(nodes.get(role),'image',None) for role in ('texture_a','texture_b')]
    if any(image is None or min(image_size(image)) <= 0 for image in images):
        raise ValueError('The blend source images are missing; repair the material first')
    for slot in {f.material_index for f in faces}:
        other = obj.material_slots[slot].material if slot < len(obj.material_slots) else None
        roles = blend_nodes(other) if separate else (shared_nodes(other) if other and other.use_nodes and other.node_tree else {})
        if [getattr(roles.get(role),'image',None) for role in ('texture_a','texture_b')] != images:
            raise ValueError('This patch contains different source images; reapply it before copying')
        if not separate and settings['edge_style']!='PLAIN':validate_shared_grass(other,require_snow=settings['edge_style']=='SNOW')
        for i,role in enumerate(('texture_a','texture_b')):
            texture = roles[role]
            uv = roles.get(role+'_uv' if separate else 'uv_'+str(i))
            if (uv is None or uv.type != 'UVMAP' or uv.uv_map != BLEND_UV_NAMES[i]
                    or texture.type != 'TEX_IMAGE' or texture.projection != 'FLAT'
                    or not any(link.from_node == uv for link in texture.inputs['Vector'].links)):
                raise ValueError('The blend sampling nodes were edited; restore the generated UV connections before copying')
    layers = [bm.loops.layers.uv.get(name) for name in BLEND_UV_NAMES]
    if any(layer is None for layer in layers):
        raise ValueError('Blend UV maps are missing; reapply the blend before copying it')
    loops = [loop for f in faces for loop in f.loops]
    if not separate:
        factor = bm.loops.layers.uv.get(SHARED_FACTOR_UV)
        if factor is None:
            raise ValueError('Blend factor map is missing; reapply before copying')
        expected_factor = shared_factor_mapper(BlendSettings(**settings))
        if not all(math.isfinite(value) for loop in loops for value in loop[factor].uv):
            raise ValueError('Blend factor map contains invalid values; reapply this patch before copying')
        if any(abs(a-b) > 2e-6*max(1.0,abs(b)) for loop in loops
               for a,b in zip(loop[factor].uv,expected_factor(loop[layers[2]].uv))):
            raise ValueError('Blend factors differ from their saved settings; reapply this patch before copying')
        if settings['edge_style']!='PLAIN':
            edge=bm.loops.layers.uv.get(SHARED_EDGE_UV);expected_edge=shared_edge_mapper(BlendSettings(**settings))
            if edge is None or any(not math.isfinite(a) or abs(a-b)>2e-6*max(1.,abs(b)) for loop in loops for a,b in zip(loop[edge].uv,expected_edge(loop[layers[2]].uv))):
                raise ValueError('Grass-edge coordinates differ from their settings; reapply before copying')
    transforms = sampled_uv_transforms(loops,layers[2],layers[:2])
    recipe = dict(settings=settings,mode='SEPARATE' if separate else 'SHARED')
    for slot,image,transform in zip(('a','b'),images,transforms):
        width,height = image_size(image)
        recipe[slot] = dict(image=image,col=0,row=0,atlas_width=width,atlas_height=height,width_px=0,height_px=0,
                            rotation=0,flip_u=False,flip_v=False,inset_px=0.,sample_uv=transform,is_sampled=True)
    return recipe


def write_blend_recipe(scene,recipe):
    for slot in ('a','b'):
        record = getattr(scene,'sprotile_blend_'+slot)
        for key,value in recipe[slot].items():setattr(record,key,value)
        invalidate_clipboard_slot(scene, slot)
    for key,value in recipe['settings'].items():setattr(scene.sprotile_blend_defaults,key,value)
    scene.sprotile_blend_material_mode = recipe['mode']
    scene.sprotile_blend_settings_source = 'NEW'


def copy_blend_to_scene(context):
    write_blend_recipe(context.scene,read_blend_recipe(context))
    reset_preview_interaction()


class MESH_OT_sprotile_pick_blend(bpy.types.Operator):
    """Copy both tile layouts and transition settings without changing the source patch"""
    bl_idname = 'mesh.sprotile_pick_blend'
    bl_label = 'Pick Blend'
    bl_options = {'UNDO'}
    @classmethod
    def poll(cls,context):return is_editable_mesh(context.active_object)
    def execute(self,context):
        try:copy_blend_to_scene(context)
        except ValueError as error:
            self.report({'WARNING'},str(error));return {'CANCELLED'}
        self.report({'INFO'},'Blend copied; select a target, optionally rotate the copy, then Apply')
        return {'FINISHED'}


class MESH_OT_sprotile_rotate_blend_copy(bpy.types.Operator):
    """Rotate both copied texture layouts and their transition; apply to commit"""
    bl_idname = 'mesh.sprotile_rotate_blend_copy'
    bl_label = 'Rotate Blend Copy'
    bl_options = {'UNDO'}
    quarter_turns: IntProperty(default=1,min=-1,max=1)
    def execute(self,context):
        scene = context.scene
        if not (scene.sprotile_blend_a.is_sampled and scene.sprotile_blend_b.is_sampled):
            self.report({'WARNING'},'Use Pick Blend on an existing blend first');return {'CANCELLED'}
        try:tiles = [validated_blend_tile(record) for record in (scene.sprotile_blend_a,scene.sprotile_blend_b)]
        except ValueError as error:
            self.report({'WARNING'},str(error));return {'CANCELLED'}
        rotation = self.quarter_turns*90
        transformed = []
        for tile in tiles:
            points = [affine_uv(tile['sample_uv'],apply_tile_transform(*uv,rotation,False,False))
                      for uv in ((0,0),(1,0),(0,1))]
            coefficients = tuple(value for axis in (0,1) for value in
                                 (points[1][axis]-points[0][axis],points[2][axis]-points[0][axis],points[0][axis]))
            sample_uv_bounds(coefficients);transformed.append(coefficients)
        controls = scene.sprotile_blend_defaults
        try:settings = validated_blend_settings(controls)
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        x,y,offset,reverse = blend_axis(controls)
        if reverse:x,y = -x,-y
        settings['direction'] = 'ANGLE'
        settings['angle'] = (math.atan2(y,x)-math.radians(rotation)) % math.tau
        if reverse:settings['position'] = 1-settings['position']
        for record,coefficients in zip((scene.sprotile_blend_a,scene.sprotile_blend_b),transformed):record.sample_uv = coefficients
        for key,value in settings.items():setattr(scene.sprotile_blend_defaults,key,value)
        scene.sprotile_blend_settings_source = 'NEW'
        reset_preview_interaction()
        self.report({'INFO'},'Copy rotated; Apply A/B to Selected Faces to use it')
        return {'FINISHED'}


def tile_as_sample(tile):
    if tile['is_sampled']:return dict(tile)
    u,v,w,h = tile_uv_bounds(tile['col'],tile['row'],tile['width_px'],tile['height_px'],
                            tile['atlas_width'],tile['atlas_height'],tile['inset_px'])
    points = [apply_tile_transform(*p,tile['rotation'],tile['flip_u'],tile['flip_v']) for p in ((0,0),(1,0),(0,1))]
    points = [(u+x*w,v+y*h) for x,y in points]
    coeff = tuple(value for axis in (0,1) for value in
                  (points[1][axis]-points[0][axis],points[2][axis]-points[0][axis],points[0][axis]))
    sample_uv_bounds(coeff)
    return dict(tile,is_sampled=True,sample_uv=coeff,width_px=0,height_px=0,col=0,row=0,rotation=0,flip_u=False,flip_v=False,inset_px=0.)


def preset_recipe(preset):
    recipe = dict(a=tile_as_sample(validated_blend_tile(preset.a)),b=tile_as_sample(validated_blend_tile(preset.b)),
                  settings=validated_blend_settings(preset.settings),mode=preset.material_mode)
    return recipe


def selected_preset(scene):
    index = scene.sprotile_preset_index
    if not 0 <= index < len(scene.sprotile_blend_presets):raise ValueError('Select a saved blend preset first')
    return scene.sprotile_blend_presets[index]


def recipes_match(first,second):
    sa,sb=first['settings'],second['settings']
    if sa['edge_style']!=sb['edge_style']:return False
    if sa['edge_style']!='PLAIN' and any(abs(sa[k]-sb[k])>2e-6 for k in ('edge_height','edge_frequency')):return False
    for slot in ('a','b'):
        a,b = first[slot],second[slot]
        if a['image']!=b['image'] or max(abs(x-y) for x,y in zip(a['sample_uv'],b['sample_uv']))>2e-6:return False
    def normalized(settings):
        c=BlendSettings(**settings);x,y,_offset,reverse=blend_axis(c)
        return (-x if reverse else x,-y if reverse else y,1-c.position if reverse else c.position,c.width,c.smooth)
    a,b=normalized(first['settings']),normalized(second['settings'])
    return a[-1]==b[-1] and max(abs(x-y) for x,y in zip(a[:-1],b[:-1]))<2e-6


def clear_preset_previews():
    global _preset_previews
    if _preset_previews is not None:
        from bpy.utils import previews
        previews.remove(_preset_previews)
        _preset_previews=None


def preset_preview_key(scene,preset):
    # Undo can restore different pixels under the same preset UID.
    return str(scene.session_uid)+':'+preset.uid+':'+str(hash(preset.preview_data))


def image_rgb_sampler(image,uv_bounds=None):
    width,height=image_size(image);data=image.pixels
    channels=len(data)//(width*height) if width and height else 0
    if channels<1:raise ValueError('Atlas pixels are not available for a preview')
    # Individual RNA pixel reads repeatedly validate the entire image buffer.
    # Read the tile's row span once; keep compact floats, not a full atlas copy.
    bounds=list(uv_bounds) if uv_bounds is not None else [(0.,0.),(1.,1.)]
    if not bounds or any(not math.isfinite(v) for uv in bounds for v in uv):raise ValueError('Preview UV bounds are invalid')
    xmin=max(0,min(width-1,int(min(uv[0] for uv in bounds)*width)-1))
    xmax=max(0,min(width-1,int(max(uv[0] for uv in bounds)*width)+1))
    ymin=max(0,min(height-1,int(min(uv[1] for uv in bounds)*height)-1))
    ymax=max(0,min(height-1,int(max(uv[1] for uv in bounds)*height)+1))
    start=(ymin*width+xmin)*channels;end=(ymax*width+xmax+1)*channels
    if end-start>8*1024*1024:raise ValueError('The preview covers too much of the atlas; use a smaller tile region')
    pixels=array('f',data[start:end])
    def sample(uv):
        x=max(0,min(width-1,int(uv[0]*width)));y=max(0,min(height-1,int(uv[1]*height)))
        if not (xmin<=x<=xmax and ymin<=y<=ymax):raise ValueError('Preview coordinates changed outside the sampled region')
        offset=(y*width+x)*channels-start
        return tuple(pixels[offset+c] for c in range(3)) if channels>=3 else (pixels[offset],)*3
    return sample


def encode_preview_pixels(pixels):
    # Clamp before quantising. Float atlases can contain infinities or NaNs.
    # max(0, NaN) keeps zero, while +/-infinity saturates at the endpoints.
    raw = bytes(round(min(1.0, max(0.0, value)) * 255) for value in pixels)
    return '1:' + base64.b64encode(zlib.compress(raw)).decode('ascii')


def refresh_preset_preview(scene,preset):
    global _preset_previews
    recipe=preset_recipe(preset)
    key=preset_preview_key(scene,preset)
    if _preset_previews is not None and key in _preset_previews:del _preset_previews[key]
    size=48
    mapper=shared_factor_mapper(BlendSettings(**recipe['settings']))
    edge_mapper=shared_edge_mapper(BlendSettings(**recipe['settings']))
    sources=[(recipe[s],image_rgb_sampler(recipe[s]['image'],
             [affine_uv(recipe[s]['sample_uv'],uv) for uv in ((0,0),(1,0),(1,1),(0,1))])) for s in ('a','b')]
    pixels=[]
    for y in range(size):
        for x in range(size):
            uv=((x+.5)/size,(y+.5)/size);factor,mode=mapper(uv)
            if recipe['settings']['edge_style']!='PLAIN':
                tangent,amount=edge_mapper(uv);factor-=abs(amount)*(snow_profile(tangent) if recipe['settings']['edge_style']=='SNOW' else grass_profile(tangent))
            factor=max(0.,min(1.,factor))
            if mode>1.5:factor=factor*factor*(3-2*factor)
            colors=[]
            for tile,sample in sources:colors.append(sample(affine_uv(tile['sample_uv'],uv)))
            pixels.extend(tuple(a+(b-a)*factor for a,b in zip(*colors))+(1.,))
    preset.preview_data = encode_preview_pixels(pixels)
    preset_icon(scene,preset)


def preset_icon(scene,preset):
    return stored_preview_icon(preset_preview_key(scene,preset),preset.preview_data)


def stored_preview_icon(key,text):
    global _preset_previews
    if bpy.app.background:return None
    if _preset_previews is not None and key in _preset_previews:return _preset_previews[key]
    if not text.startswith('1:') or len(text)>40000:return None
    try:
        raw=base64.b64decode(text[2:],validate=True);raw=zlib.decompressobj().decompress(raw,48*48*4+1)
        if len(raw)!=48*48*4:return None
    except (ValueError,zlib.error):return None
    from bpy.utils import previews
    if _preset_previews is None:_preset_previews=previews.new()
    if len(_preset_previews)>=128:
        old=next((k for k in _preset_previews if k!='rectangle-preview'),None)
        if old is not None:del _preset_previews[old]
    item=_preset_previews.new(key);item.image_size=(48,48);item.image_pixels_float=[value/255 for value in raw]
    return item


def clipboard_preview_source(scene,slot):
    tile=tile_as_sample(validated_blend_tile(getattr(scene,'sprotile_blend_'+slot)))
    image=tile['image']
    return tile,(image.session_uid,tile['atlas_width'],tile['atlas_height'],tuple(tile['sample_uv']),image.is_dirty)


def process_clipboard_previews():
    if not _clipboard_preview_pending:return None
    key,signature=next(iter(_clipboard_preview_pending.items()));del _clipboard_preview_pending[key]
    scene=next((scene for scene in bpy.data.scenes if scene.session_uid==key[0]),None)
    if scene is not None:
        try:
            tile,current=clipboard_preview_source(scene,key[1])
            if signature==current:
                sample=image_rgb_sampler(tile['image'],[affine_uv(tile['sample_uv'],uv) for uv in ((0,0),(1,0),(1,1),(0,1))])
                pixels=[]
                for y in range(48):
                    for x in range(48):pixels.extend((*sample(affine_uv(tile['sample_uv'],((x+.5)/48,(y+.5)/48))),1.))
                payload = encode_preview_pixels(pixels)
                if len(_clipboard_previews)>=32:_clipboard_previews.pop(next(iter(_clipboard_previews)))
                _clipboard_previews[key]=(signature,payload)
        except (ValueError,RuntimeError,ReferenceError):
            # Remember a failed preview until its input changes; don't retry every redraw.
            if len(_clipboard_previews)>=32:_clipboard_previews.pop(next(iter(_clipboard_previews)))
            _clipboard_previews[key]=(signature,'')
    tag_redraw_view3d()
    return .01 if _clipboard_preview_pending else None


def clipboard_preview_icon(scene,slot):
    if bpy.app.background:return None
    try:_tile,signature=clipboard_preview_source(scene,slot)
    except (ValueError,RuntimeError,ReferenceError):return None
    key=(scene.session_uid,slot);cached=_clipboard_previews.get(key)
    if cached is not None and cached[0]==signature:
        return stored_preview_icon('clipboard:'+str(key)+':'+str(hash(cached[1])),cached[1])
    if len(_clipboard_preview_pending)>=32:_clipboard_preview_pending.pop(next(iter(_clipboard_preview_pending)))
    _clipboard_preview_pending[key]=signature
    if not bpy.app.timers.is_registered(process_clipboard_previews):bpy.app.timers.register(process_clipboard_previews,first_interval=.05)
    return None


def rectangle_preview_signature(context):
    obj=context.active_object
    if not is_editable_mesh(obj):raise ValueError('Select a patch in Edit Mode')
    if any(other.data != obj.data for other in edit_mesh_objects(context)):
        raise ValueError('Preview one edited mesh at a time')
    bm=bmesh.from_edit_mesh(obj.data);bm.faces.index_update();bm.verts.index_update();bm.edges.index_update()
    faces=[f for f in bm.faces if f.select and not f.hide]
    scene=context.scene;layer=bm.loops.layers.uv.active;corners=bm.verts.layers.int.get(RECTANGLE_CORNER_LAYER)
    settings=tuple(getattr(scene,name) for name in ('sprotile_patch_projection','sprotile_patch_fit','sprotile_rectangle_corner_mode',
        'sprotile_active_col','sprotile_active_row','sprotile_tile_size','sprotile_tile_mode','sprotile_rotation',
        'sprotile_flip_u','sprotile_flip_v','sprotile_use_uv_inset','sprotile_uv_inset_px'))
    uv=tuple(tuple(l[layer].uv) for f in faces for l in f.loops) if layer and scene.sprotile_patch_projection=='EXISTING' else ()
    marks=tuple((v.index,v[corners]) for v in bm.verts if v[corners]) if corners else ()
    view=get_region_3d(context.area) if scene.sprotile_patch_projection=='VIEW' else None
    bindings = []
    for slot in sorted({face.material_index for face in faces}):
        material = obj.material_slots[slot].material if slot < len(obj.material_slots) else None
        image = atlas_for_material_index(obj, slot)
        bindings.append((slot, material.session_uid if material else None,
                         (image.session_uid, image_size(image)) if image else None))
    vertices = {vertex for face in faces for vertex in face.verts}
    geometry = (tuple((v.index, tuple(v.co)) for v in sorted(vertices, key=lambda v: v.index)),
                tuple((f.index, f.material_index, tuple(v.index for v in f.verts)) for f in faces))
    return (obj.session_uid, obj.data.session_uid, layer.name if layer else None, geometry,
            tuple(value for row in obj.matrix_world for value in row),settings,uv,marks,tuple(bindings),tuple(view.view_rotation) if view else (),
            tuple(sorted({(e.index,e.seam) for f in faces for e in f.edges})))


def rectangle_preview_pixels(context,size=160):
    obj=context.active_object;bm=bmesh.from_edit_mesh(obj.data);scene=context.scene
    faces=[f for f in bm.faces if f.select and not f.hide]
    if not faces:raise ValueError('Select a patch to preview')
    slot_images = {}
    for face in faces:
        plain_paint_binding(obj,bm,face)
        if face.material_index not in slot_images:
            image = atlas_for_material_index(obj, face.material_index)
            if image is None:raise ValueError('Every face needs an atlas image')
            slot_images[face.material_index] = image
    image = next(iter(slot_images.values()))
    if any(other != image for other in slot_images.values()):raise ValueError('Preview one atlas at a time')
    method=scene.sprotile_patch_projection;view=None
    if method=='VIEW':
        rv=get_region_3d(context.area)
        if rv is None or is_quad_view(context.area):raise ValueError('View preview needs one 3D Viewport')
        view=rv.view_rotation.copy()
    chart=patch_loop_uvs(faces,obj.matrix_world,method,view,uv_layer=bm.loops.layers.uv.active)
    if scene.sprotile_rectangle_corner_mode=='MARKED':chart.rectangle_corners=read_rectangle_corners(obj.data,bm,faces)
    width,height=image_size(image);tw,th=get_tile_dims(scene)
    col=max(0,min(width//tw-1,scene.sprotile_active_col));row=max(0,min(height//th-1,scene.sprotile_active_row))
    target=patch_tile_uvs(faces,chart,col,row,tw,th,width,height,*get_tile_transform(scene),get_uv_inset(scene),method,'RECTANGLE')
    sample=image_rgb_sampler(image,target.values());pixels=[0.]*(size*size*4)
    for tri in patch_triangles(faces):
        a,b,c=[chart[loop] for loop in tri];ta,tb,tc=[target[loop] for loop in tri]
        det=(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
        if abs(det)<1e-12:continue
        xmin=max(0,int(min(a[0],b[0],c[0])*size));xmax=min(size-1,int(max(a[0],b[0],c[0])*size))
        ymin=max(0,int(min(a[1],b[1],c[1])*size));ymax=min(size-1,int(max(a[1],b[1],c[1])*size))
        for y in range(ymin,ymax+1):
            for x in range(xmin,xmax+1):
                u,v=(x+.5)/size-a[0],(y+.5)/size-a[1]
                s=(u*(c[1]-a[1])-v*(c[0]-a[0]))/det;t=((b[0]-a[0])*v-(b[1]-a[1])*u)/det
                if s < -1e-8 or t < -1e-8 or s+t > 1+1e-8:continue
                uv=tuple((1-s-t)*ta[i]+s*tb[i]+t*tc[i] for i in (0,1));offset=(y*size+x)*4
                pixels[offset:offset+4]=list(sample(uv)) + [1.]
    return pixels


class MESH_OT_sprotile_preview_rectangle(bpy.types.Operator):
    """Preview atlas colour on the flattened chart without changing UVs; OK applies"""
    bl_idname='mesh.sprotile_preview_rectangle';bl_label='Preview Rectangle Fit';bl_options={'UNDO'}
    @classmethod
    def poll(cls,context):return is_editable_mesh(context.active_object) and context.scene.sprotile_patch_fit=='RECTANGLE'
    def invoke(self,context,event):
        global _preset_previews
        try:
            self.signature=rectangle_preview_signature(context);pixels=rectangle_preview_pixels(context)
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        from bpy.utils import previews
        if _preset_previews is None:_preset_previews=previews.new()
        key='rectangle-preview'
        if key in _preset_previews:del _preset_previews[key]
        item=_preset_previews.new(key);item.image_size=(160,160);item.image_pixels_float=pixels
        self.icon_id=item.icon_id
        return context.window_manager.invoke_props_dialog(self,width=360)
    def draw(self,context):
        self.layout.template_icon(icon_value=self.icon_id,scale=12)
        self.layout.label(text='Colour preview on flattened chart; no Tint/lighting')
        self.layout.label(text='OK applies the fit. Cancel leaves UVs unchanged.')
    def execute(self,context):
        try:
            if getattr(self,'signature',None)!=rectangle_preview_signature(context):raise ValueError('Selection changed; preview the fit again')
            if not map_selected_patches_to_active(context):raise ValueError('No selected faces to map')
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        return {'FINISHED'}


class SPROTILE_UL_blend_presets(bpy.types.UIList):
    def filter_items(self,context,data,propname):
        items=getattr(data,propname);helper=bpy.types.UI_UL_list
        flags=helper.filter_items_by_name(self.filter_name,self.bitflag_filter_item,items,'name') if self.filter_name else []
        order=helper.sort_items_by_name(items,'name') if self.use_filter_sort_alpha else []
        return flags,order
    def draw_item(self,context,layout,data,item,icon,active_data,active_propname,index):
        cached=preset_icon(context.scene,item)
        if cached:layout.label(text='',icon_value=cached.icon_id)
        else:layout.label(text='',icon='TEXTURE')
        layout.prop(item,'name',text='',emboss=False)


class MESH_OT_sprotile_save_preset(bpy.types.Operator):
    """Save a named recipe in this Blend file without linking existing patches to it"""
    bl_idname='mesh.sprotile_save_preset';bl_label='Save Blend Preset';bl_options={'UNDO'}
    source: EnumProperty(items=[('ACTIVE','Active Blend','Read the selected existing blend'),('CURRENT','A/B Choices','Save the next-application choices')],default='ACTIVE')
    ask_name: BoolProperty(default=False,options={'SKIP_SAVE'})
    preset_name: StringProperty(name='Name',options={'SKIP_SAVE'})
    def invoke(self,context,event):
        if not self.ask_name:return self.execute(context)
        try:recipe=read_blend_recipe(context)
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        self.source='ACTIVE'
        self.preset_name=context.scene.sprotile_preset_name
        if self.preset_name=='New blend':self.preset_name=dict((item[0],item[1]) for item in EDGE_STYLES)[recipe['settings']['edge_style']]
        return context.window_manager.invoke_props_dialog(self,width=300)
    def draw(self,context):
        self.layout.prop(self,'preset_name')
    def execute(self,context):
        scene=context.scene
        try:
            if self.source=='ACTIVE':recipe=read_blend_recipe(context)
            else:recipe=dict(a=tile_as_sample(validated_blend_tile(scene.sprotile_blend_a)),
                             b=tile_as_sample(validated_blend_tile(scene.sprotile_blend_b)),
                             settings=validated_blend_settings(active_blend_settings(context)),
                             mode=scene.sprotile_blend_material_mode)
            name=(self.preset_name if self.ask_name else scene.sprotile_preset_name).strip()
            if not name:raise ValueError('Enter a name for the preset')
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        names={p.name for p in scene.sprotile_blend_presets};base=name;suffix=2
        while name in names:name=base+' '+str(suffix);suffix+=1
        preset=scene.sprotile_blend_presets.add();preset.name=name;preset.uid=uuid.uuid4().hex
        try:
            for slot in ('a','b'):
                for key,value in recipe[slot].items():setattr(getattr(preset,slot),key,value)
            for key,value in recipe['settings'].items():setattr(preset.settings,key,value)
            preset.material_mode=recipe['mode']
        except Exception:
            scene.sprotile_blend_presets.remove(len(scene.sprotile_blend_presets)-1);raise
        scene.sprotile_preset_index=len(scene.sprotile_blend_presets)-1
        try:refresh_preset_preview(scene,preset)
        except (ValueError,RuntimeError,ReferenceError):pass
        tag_redraw_view3d();self.report({'INFO'},'Saved preset: '+name);return {'FINISHED'}


class MESH_OT_sprotile_load_preset(bpy.types.Operator):
    """Prepare this recipe for Apply; existing faces are not changed"""
    bl_idname='mesh.sprotile_load_preset';bl_label='Load Preset';bl_options={'UNDO'}
    def execute(self,context):
        try:
            preset=selected_preset(context.scene);recipe=preset_recipe(preset)
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        write_blend_recipe(context.scene,recipe);reset_preview_interaction()
        self.report({'INFO'},'Loaded '+preset.name+'; select target faces and Apply');return {'FINISHED'}


class MESH_OT_sprotile_remove_preset(bpy.types.Operator):
    """Remove a saved recipe from the library; placed blends stay unchanged"""
    bl_idname='mesh.sprotile_remove_preset';bl_label='Remove Saved Preset';bl_options={'UNDO'}
    def execute(self,context):
        try:preset=selected_preset(context.scene)
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        key=preset_preview_key(context.scene,preset)
        context.scene.sprotile_blend_presets.remove(context.scene.sprotile_preset_index)
        context.scene.sprotile_preset_index=max(0,min(context.scene.sprotile_preset_index,len(context.scene.sprotile_blend_presets)-1))
        if _preset_previews is not None and key in _preset_previews:del _preset_previews[key]
        tag_redraw_view3d();return {'FINISHED'}


class MESH_OT_sprotile_refresh_presets(bpy.types.Operator):
    bl_idname='mesh.sprotile_refresh_presets';bl_label='Refresh Preset Previews'
    all_presets: BoolProperty(default=False)
    def execute(self,context):
        skipped=0
        try:presets=context.scene.sprotile_blend_presets if self.all_presets else [selected_preset(context.scene)]
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        for preset in presets:
            try:refresh_preset_preview(context.scene,preset)
            except (ValueError,RuntimeError,ReferenceError):skipped+=1
        tag_redraw_view3d()
        if skipped:self.report({'WARNING'},str(skipped)+' previews could not be refreshed; check their atlas images')
        return {'FINISHED'}


def matching_recipe_faces(obj,bm,recipe):
    groups={};separate={};membership=bm.faces.layers.int.get(SHARED_PATCH_ID)
    bm.faces.ensure_lookup_table();bm.faces.index_update()
    for face in bm.faces:
        material=obj.material_slots[face.material_index].material if face.material_index<len(obj.material_slots) else None
        if material and material.get('sprotile_blend_material'):separate.setdefault(face.material_index,[]).append(face)
        elif material and material.get(SHARED_MATERIAL_TAG) and membership is not None and face[membership]>0:
            groups.setdefault(('SHARED',face[membership]),[]).append(face)
    candidates=list(groups.values())
    for faces in separate.values():candidates.extend(connected_face_patches(faces))
    matches=set();skipped=0
    for faces in candidates:
        try:actual=blend_recipe_from_face(obj,bm,faces[0],faces)
        except (ValueError,RuntimeError):skipped+=1;continue
        if recipes_match(recipe,actual):matches.update(f.index for f in faces if not f.hide)
    return matches,skipped


class MESH_OT_sprotile_find_preset(bpy.types.Operator):
    """Select faces matching this recipe's images, layouts and transition settings"""
    bl_idname='mesh.sprotile_find_preset';bl_label='Find Preset Uses';bl_options={'UNDO'}
    @classmethod
    def poll(cls,context):return context.mode in {'OBJECT','EDIT_MESH'}
    def execute(self,context):
        try:recipe=preset_recipe(selected_preset(context.scene))
        except ValueError as error:self.report({'WARNING'},str(error));return {'CANCELLED'}
        editing=context.mode=='EDIT_MESH'
        objects=edit_mesh_objects(context) if editing else [o for o in context.view_layer.objects if o.type=='MESH' and o.library is None and o.data.library is None and not o.hide_select and o.visible_get(view_layer=context.view_layer)]
        found={};matched_objects=[];skipped=0;scanned={}
        for obj in objects:
            materials=tuple(slot.material for slot in obj.material_slots)
            if not any(mat and (mat.get('sprotile_blend_material') or mat.get(SHARED_MATERIAL_TAG)) for mat in materials):continue
            scan_key=(obj.data.as_pointer(),tuple(mat.as_pointer() if mat else 0 for mat in materials))
            if scan_key in scanned:
                matches,bad=scanned[scan_key]
                if matches:found.setdefault(obj.data.as_pointer(),set()).update(matches);matched_objects.append(obj)
                continue
            bm=bmesh.from_edit_mesh(obj.data) if obj.data.is_editmode else bmesh.new()
            temporary=not obj.data.is_editmode
            try:
                if temporary:bm.from_mesh(obj.data)
                matches,bad=matching_recipe_faces(obj,bm,recipe);skipped+=bad
                scanned[scan_key]=(matches,bad)
                if matches:found.setdefault(obj.data.as_pointer(),set()).update(matches);matched_objects.append(obj)
            finally:
                if temporary:bm.free()
        if not found:
            self.report({'WARNING'},'No exact matching blend found'+(' ('+str(skipped)+' unreadable groups skipped)' if skipped else ''));return {'CANCELLED'}
        if not editing:
            before=list(context.selected_objects);active=context.view_layer.objects.active
            bpy.ops.object.select_all(action='DESELECT')
            for obj in matched_objects:obj.select_set(True)
            context.view_layer.objects.active=matched_objects[0]
            try:bpy.ops.object.mode_set(mode='EDIT')
            except RuntimeError:
                for obj in matched_objects:obj.select_set(False)
                for obj in before:obj.select_set(True)
                context.view_layer.objects.active=active
                self.report({'WARNING'},'Matching objects could not enter Edit Mode');return {'CANCELLED'}
        context.tool_settings.mesh_select_mode=(False,False,True)
        seen=set()
        for obj in edit_mesh_objects(context):
            key=obj.data.as_pointer()
            if key in seen:continue
            seen.add(key);bm=bmesh.from_edit_mesh(obj.data);bm.faces.ensure_lookup_table();bm.faces.index_update()
            for face in bm.faces:face.select_set(face.index in found.get(key,set()))
            bm.select_mode={'FACE'};bm.select_flush_mode()
            bm.faces.active=next((f for f in bm.faces if f.select),None)
            bmesh.update_edit_mesh(obj.data,loop_triangles=False,destructive=False)
        tag_redraw_view3d();self.report({'INFO'},'Selected '+str(sum(len(v) for v in found.values()))+' matching faces'+(' • '+str(skipped)+' unreadable groups skipped' if skipped else ''))
        return {'FINISHED'}


class VIEW3D_PT_sprotile_presets(bpy.types.Panel):
    bl_label='Blend Preset Library';bl_idname='VIEW3D_PT_sprotile_presets'
    bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='Sprotile';bl_parent_id='VIEW3D_PT_sprotile_blend'
    def draw(self,context):
        layout=self.layout;scene=context.scene
        layout.label(text='Saved in this Scene',icon='FILE_BLEND')
        if scene.sprotile_blend_presets:
            layout.template_list('SPROTILE_UL_blend_presets','',scene,'sprotile_blend_presets',scene,'sprotile_preset_index',rows=3)
            row=layout.row(align=True);row.operator('mesh.sprotile_load_preset',text='Load');row.operator('mesh.sprotile_find_preset',text='Find Uses')
            header,body=layout.panel('sprotile_preset_preview',default_closed=True);header.label(text='Larger Preview')
            if body:
                try:
                    icon=preset_icon(scene,selected_preset(scene))
                    if icon:body.template_icon(icon_value=icon.icon_id,scale=5)
                except ValueError:pass
            header,manage=layout.panel('sprotile_preset_manage',default_closed=True);header.label(text='Save / Manage')
        else:manage=layout
        if manage:
            manage.prop(scene,'sprotile_preset_name',text='Name')
            row=manage.row(align=True)
            row.operator('mesh.sprotile_save_preset',text='Save Active').source='ACTIVE'
            row.operator('mesh.sprotile_save_preset',text='Save A/B').source='CURRENT'
            if scene.sprotile_blend_presets:
                row=manage.row(align=True);row.operator('mesh.sprotile_refresh_presets',text='Refresh Selected');row.operator('mesh.sprotile_remove_preset',text='Remove')
                manage.operator('mesh.sprotile_refresh_presets',text='Refresh All Previews').all_presets=True
            manage.label(text='Load prepares a copy; Apply places it')


def invalidate_clipboard_slot(scene, slot):
    key = (scene.session_uid, slot)
    _clipboard_previews.pop(key, None)
    _clipboard_preview_pending.pop(key, None)


def reset_preview_interaction():
    """A capture starts a new picker interaction, retaining its zoom and pan."""
    preview = _preview_operator
    if preview is not None:
        preview.is_panning = False
        preview.panel_drag = None
        preview.last_click_time = 0.0
        preview.last_click_tile = (-1, -1)
        preview.hover_col = preview.hover_row = -1
    tag_redraw_view3d()


class MESH_OT_sprotile_capture_blend_tile(bpy.types.Operator):
    """Remember the atlas tile currently selected in Sprotile, including orientation and inset"""
    bl_idname = 'mesh.sprotile_capture_blend_tile'
    bl_label = 'Capture Blend Tile'
    # Captures are bookmarks, not parameterised redo operations. A last-op
    # popup overlays the picker and changing its slot can recapture a new tile.
    bl_options = {'UNDO'}
    slot: EnumProperty(items=[('A', 'A', 'Texture A'), ('B', 'B', 'Texture B')], default='A')

    def execute(self, context):
        try:
            capture_blend_tile(context.scene, self.slot, resolve_atlas_image(context.active_object))
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        reset_preview_interaction()
        self.report({'INFO'}, 'Captured texture ' + self.slot)
        return {'FINISHED'}


class MESH_OT_sprotile_swap_blend_tiles(bpy.types.Operator):
    """Exchange the two captured texture choices"""
    bl_idname = 'mesh.sprotile_swap_blend_tiles'
    bl_label = 'Swap A and B'
    bl_options = {'UNDO'}

    def execute(self, context):
        a, b = context.scene.sprotile_blend_a, context.scene.sprotile_blend_b
        first = {name: tuple(getattr(a,name)) if name=='sample_uv' else getattr(a, name) for name in BLEND_TILE_FIELDS}
        second = {name: tuple(getattr(b,name)) if name=='sample_uv' else getattr(b, name) for name in BLEND_TILE_FIELDS}
        for name in BLEND_TILE_FIELDS:
            setattr(a, name, second[name])
            setattr(b, name, first[name])
        return {'FINISHED'}


class MESH_OT_sprotile_apply_blend(bpy.types.Operator):
    """Blend A/B across selected patches; Existing Material preserves the source shader and Tint"""
    bl_idname = 'mesh.sprotile_apply_blend'
    bl_label = 'Apply A/B to Selection'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return is_editable_mesh(context.active_object)

    def execute(self, context):
        try:
            applied = apply_texture_blend(context)
        except (ValueError, RuntimeError, MemoryError) as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        if not applied:
            self.report({'WARNING'}, 'Select visible faces in Edit Mode first')
            return {'CANCELLED'}
        self.report({'INFO'}, 'Blend applied; use Material Preview and adjust the active blend controls')
        return {'FINISHED'}


class MESH_OT_sprotile_remove_blend(bpy.types.Operator):
    """Restore selected blended faces to their recorded previous material; retain reusable UV maps"""
    bl_idname = 'mesh.sprotile_remove_blend'
    bl_label = 'Remove Blend from Selection'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return is_editable_mesh(context.active_object)

    def execute(self, context):
        changed, seen = False, set()
        for obj in edit_mesh_objects(context):
            if obj.data.as_pointer() in seen:
                continue
            seen.add(obj.data.as_pointer())
            bm = bmesh.from_edit_mesh(obj.data)
            previous = bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL)
            patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
            factor = bm.loops.layers.uv.get(SHARED_FACTOR_UV)
            for face in bm.faces:
                if not face.select or face.hide:
                    continue
                material = obj.material_slots[face.material_index].material if face.material_index < len(obj.material_slots) else None
                if material and material.get(SHARED_MATERIAL_TAG) and patch is not None and face[patch] and factor is not None:
                    face[patch] = 0
                    for loop in face.loops:
                        loop[factor].uv = (0.0, 0.0)
                    if previous is not None:
                        face[previous] = 0
                    changed = True
                    continue
                if previous is None or not face[previous]:
                    continue
                old_slot = face[previous] - 1
                if material and material.get('sprotile_blend_material') and 0 <= old_slot < len(obj.material_slots):
                    face.material_index = old_slot
                    face[previous] = 0
                    changed = True
            bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        tag_redraw_view3d()
        if not changed:
            self.report({'WARNING'}, 'No selected blended faces to restore')
        return {'FINISHED'} if changed else {'CANCELLED'}


class MESH_OT_sprotile_feather(bpy.types.Operator):
    """Set a small, smooth fade band; existing textures and shape stay in place"""
    bl_idname='mesh.sprotile_feather';bl_label='Set Edge Feather';bl_options={'UNDO'}
    percent: FloatProperty(default=2,min=0,max=200)
    def execute(self,context):
        controls=active_blend_settings(context)
        if abs(controls.feather_percent-self.percent)>1e-6:controls.feather_percent=self.percent
        if not controls.smooth:controls.smooth=True
        tag_redraw_view3d();return {'FINISHED'}


class VIEW3D_MT_sprotile_feather(bpy.types.Menu):
    bl_label='Edge Feather'
    def draw(self,context):
        for value,label in ((0,'Hard edge — 0%'),(2,'Small fade — 2%'),(5,'Soft edge — 5%'),(10,'Broad fade — 10%')):
            self.layout.operator('mesh.sprotile_feather',text=label).percent=value


def draw_blend_inputs(layout,scene):
    layout.operator('mesh.sprotile_pick_blend',text='Pick Blend from Active Face',icon='EYEDROPPER')
    row=layout.row(align=True)
    row.operator('mesh.sprotile_capture_blend_tile',text='Capture A',icon='EYEDROPPER').slot='A'
    row.operator('mesh.sprotile_capture_blend_tile',text='Capture B',icon='EYEDROPPER').slot='B'
    row.operator('mesh.sprotile_swap_blend_tiles',text='',icon='ARROW_LEFTRIGHT')
    box=layout.box();a,b=scene.sprotile_blend_a,scene.sprotile_blend_b
    if a.image and a.image==b.image:box.label(text=a.image.name,icon='IMAGE_DATA')
    thumbs=box.row(align=True)
    for slot in ('A','B'):
        record=getattr(scene,'sprotile_blend_'+slot.lower());col=thumbs.column(align=True)
        if record.image:
            col.label(text=slot+(': copied' if record.is_sampled else f': ({record.col}, {record.row})'))
            icon=clipboard_preview_icon(scene,slot.lower())
            if icon:col.template_icon(icon_value=icon.icon_id,scale=3)
            col.operator('mesh.sprotile_focus_atlas',text='Find '+slot,icon='VIEWZOOM').target=slot
        else:col.label(text='Capture '+slot,icon='IMAGE_DATA')
    if a.image!=b.image:
        for slot,record in (('A',a),('B',b)):
            if record.image:box.label(text=slot+': '+record.image.name,icon='IMAGE_DATA')
    if a.image and a.image==b.image and a.is_sampled==b.is_sampled and (
            tuple(a.sample_uv)==tuple(b.sample_uv) if a.is_sampled else
            (a.col,a.row,a.width_px,a.height_px,a.rotation,a.flip_u,a.flip_v,a.inset_px)==(b.col,b.row,b.width_px,b.height_px,b.rotation,b.flip_u,b.flip_v,b.inset_px)):
        box.label(text='A and B are the same tile',icon='INFO')
    if a.is_sampled and b.is_sampled:
        row=layout.row(align=True)
        row.operator('mesh.sprotile_rotate_blend_copy',text='Rotate Copy -90°').quarter_turns=-1
        row.operator('mesh.sprotile_rotate_blend_copy',text='Rotate Copy +90°').quarter_turns=1
        layout.label(text='Rotates both tiles and transition')


class VIEW3D_PT_sprotile_blend(bpy.types.Panel):
    bl_label = 'Texture Blend'
    bl_idname = 'VIEW3D_PT_sprotile_blend'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Sprotile'

    def draw(self, context):
        layout, scene = self.layout, context.scene
        shared = scene.sprotile_blend_material_mode == 'SHARED'
        patch = active_shared_patch(context)
        material = active_blend_material(context) if patch is None else None
        has_active = patch is not None or material is not None
        editing = has_active and scene.sprotile_blend_settings_source == 'ACTIVE'
        if has_active:
            layout.row(align=True).prop(scene, 'sprotile_blend_settings_source', expand=True)
        if not has_active:layout.label(text='New Blend')
        if not editing:draw_blend_inputs(layout,scene)
        controls = scene.sprotile_blend_defaults
        if editing:
            controls = patch if patch is not None else material.sprotile_blend_controls
        box = layout.box()
        if editing:
            row=box.row(align=True)
            row.label(text=patch.name if patch is not None else material.name)
            save=row.row(align=True);save.enabled=is_editable_mesh(context.active_object);save.operator_context='INVOKE_DEFAULT'
            op=save.operator('mesh.sprotile_save_preset',text='Save This Blend');op.source='ACTIVE';op.ask_name=True
        else:box.label(text='New Blend Settings')
        box.label(text='Changes this blend immediately' if editing else 'Used when you click Apply', icon='INFO')
        box.use_property_split = True
        box.use_property_decorate = False
        if not editing:box.prop(controls,'edge_style',text='Edge')
        else:box.label(text=dict((item[0],item[1]) for item in EDGE_STYLES)[controls.edge_style])
        row=box.row(align=True);row.prop(controls,'feather_percent',text='Feather',slider=True)
        row.menu('VIEW3D_MT_sprotile_feather',text='',icon='DOWNARROW_HLT')
        box.prop(controls, 'position', slider=True)
        box.prop(controls, 'direction')
        if controls.direction == 'ANGLE':box.prop(controls, 'angle')
        if controls.edge_style!='PLAIN':
            box.prop(controls,'edge_height',text='Drift Height' if controls.edge_style=='SNOW' else 'Tuft Height',slider=True)
            box.prop(controls,'edge_frequency',text='Wave Count' if controls.edge_style=='SNOW' else 'Tuft Count')
        if editing:
            layout.operator('mesh.sprotile_pick_blend',text='Copy This Blend',icon='EYEDROPPER')
            header,inputs=layout.panel('sprotile_next_blend_tiles',default_closed=True)
            header.label(text='Tiles for next blend')
            if inputs:
                draw_blend_inputs(inputs,scene)
                inputs.label(text='Choose New Blend to apply these tiles')
        else:
            layout.operator('mesh.sprotile_apply_blend', text='Apply A/B to Selected Faces', icon='SHADING_RENDERED')
            layout.label(text='Same material; independent patches' if shared else 'Creates a new material on Apply', icon='MATERIAL')
        header, body = layout.panel('sprotile_blend_options', default_closed=True)
        header.label(text='Blend Options')
        if body:
            body.prop(controls,'smooth',text='Smooth Feather')
            if editing:body.operator('mesh.sprotile_apply_blend',text='Reapply A/B with Active Settings',icon='SHADING_RENDERED')
            body.prop(scene, 'sprotile_patch_projection', text='Method')
            body.prop(scene, 'sprotile_patch_fit', text='Fit')
            if scene.sprotile_patch_fit=='RECTANGLE':
                body.prop(scene,'sprotile_rectangle_corner_mode',text='Corners')
            body.prop(scene, 'sprotile_blend_material_mode', text='Material')
            objects = edit_mesh_objects(context)
            active = context.active_object
            if not objects and active is not None and active.type == 'MESH':
                objects = [active]
            meshes = {obj.data.as_pointer(): obj.data for obj in objects}
            if not meshes:
                body.label(text='Select a mesh to see UV slots', icon='INFO')
            for mesh in meshes.values():
                used, needed = blend_uv_usage(mesh, shared, controls.edge_style!='PLAIN')
                if len(meshes) > 1:
                    body.label(text=mesh.name, icon='MESH_DATA')
                body.label(text=f'UV slots: {used}/8 used, +{needed} needed')
                shortage = used + needed - 8
                if shortage > 0:
                    body.label(text=f'Needs {shortage} more slot' + ('s' if shortage != 1 else ''), icon='ERROR')
            if not shared:
                body.prop(scene, 'sprotile_blend_use_tint')
            body.operator('mesh.sprotile_remove_blend', icon='LOOP_BACK')
            body.label(text='Preview: Material Preview / Rendered')
            body.label(text='Direction follows patch UVs')


# ---------------------------------------------------------------------------
# Cleanup / handlers
# ---------------------------------------------------------------------------

def force_cleanup():
    """Shut down every modal operator we own and remove its draw handler.

    Modal operators are killed without calling cancel() in several situations
    (loading a file, reloading scripts, closing the window).  Without this the
    overlay keeps drawing forever and the picker can never be reopened.
    """
    global _preview_operator, _preview_draw_handle, _image_shader, _corner_draw_handle
    if _corner_draw_handle is not None:
        try:bpy.types.SpaceView3D.draw_handler_remove(_corner_draw_handle,'WINDOW')
        except (ValueError,ReferenceError):pass
        _corner_draw_handle=None

    if _preview_operator is not None:
        try:
            _preview_operator.stop_requested = True
            _preview_operator.draw_handle = None
            _preview_operator.view_key = None
            _preview_operator.grid_batch = None
        except Exception:
            pass
        _preview_operator = None

    if _preview_draw_handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_preview_draw_handle, 'WINDOW')
        except Exception:
            pass
        _preview_draw_handle = None

    for operator in list(_active_brush_operators):
        try:
            operator.stop_requested = True
            operator.cleanup()
        except Exception:
            pass
    _active_brush_operators.clear()

    for handle in list(_brush_draw_handles):
        try:
            bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
        except Exception:
            pass
    _brush_draw_handles.clear()

    _image_shader = None
    _recent_tiles.clear()
    _shared_patch_hints.clear()
    _preview_views.clear()
    if bpy.app.timers.is_registered(process_clipboard_previews):bpy.app.timers.unregister(process_clipboard_previews)
    _clipboard_previews.clear();_clipboard_preview_pending.clear()
    clear_preset_previews()
    tag_redraw_view3d()


@persistent
def _sprotile_load_pre(_dummy):
    force_cleanup()


@persistent
def _sprotile_load_post(_dummy):
    force_cleanup()
    ensure_corner_overlay()


# ---------------------------------------------------------------------------
# Registration / Unregistration
# ---------------------------------------------------------------------------

classes = (
    MESH_OT_sprotile_preview_helper,
    MESH_OT_sprotile_pipette,
    MESH_OT_sprotile_map_selected,
    MESH_OT_sprotile_map_patch,
    MESH_OT_sprotile_rotate,
    MESH_OT_sprotile_flip,
    MESH_OT_sprotile_reset_transform,
    MESH_OT_sprotile_preview_start,
    MESH_OT_sprotile_preview_stop,
    MESH_OT_sprotile_focus_atlas,
    MESH_OT_sprotile_brush_paint,
    MESH_OT_sprotile_capture_blend_tile,
    MESH_OT_sprotile_swap_blend_tiles,
    MESH_OT_sprotile_pick_blend,
    MESH_OT_sprotile_rotate_blend_copy,
    MESH_OT_sprotile_apply_blend,
    MESH_OT_sprotile_remove_blend,
    MESH_OT_sprotile_mark_corner,
    MESH_OT_sprotile_preview_rectangle,
    SPROTILE_UL_blend_presets,
    MESH_OT_sprotile_save_preset,
    MESH_OT_sprotile_load_preset,
    MESH_OT_sprotile_remove_preset,
    MESH_OT_sprotile_refresh_presets,
    MESH_OT_sprotile_find_preset,
    MESH_OT_sprotile_feather,
    VIEW3D_MT_sprotile_feather,
    VIEW3D_PT_atlas_mapper_panel,
    VIEW3D_PT_sprotile_blend,
    VIEW3D_PT_sprotile_presets,
)

_BLEND_PROPERTY_CLASSES = (SprotileBlendTile, SprotileBlendControls, SprotileBlendPatch, SprotileBlendPreset)

_PROPERTY_NAMES = (
    'sprotile_blend_presets',
    'sprotile_preset_index',
    'sprotile_preset_name',
    'sprotile_rectangle_corner_mode',
    "sprotile_blend_a",
    "sprotile_blend_b",
    "sprotile_blend_defaults",
    "sprotile_blend_use_tint",
    "sprotile_blend_material_mode",
    "sprotile_blend_settings_source",
    "sprotile_mapping_mode",
    "sprotile_patch_projection",
    "sprotile_patch_fit",
    "sprotile_tile_size",
    "sprotile_tile_mode",
    "sprotile_brush_radius",
    "sprotile_use_uv_inset",
    "sprotile_uv_inset_px",
    "sprotile_rotation",
    "sprotile_flip_u",
    "sprotile_flip_v",
    "sprotile_preview_width",
    "sprotile_preview_left",
    "sprotile_show_recent_tiles",
    "sprotile_active_col",
    "sprotile_active_row",
)


def _register_properties():
    bpy.types.Scene.sprotile_rectangle_corner_mode=EnumProperty(name='Rectangle Corners',items=[
        ('AUTO','Automatic','Choose four safe boundary corners'),('MARKED','Marked Vertices','Use your BL, BR, TR and TL vertex marks')],default='AUTO')
    bpy.types.Scene.sprotile_blend_presets=CollectionProperty(type=SprotileBlendPreset)
    bpy.types.Scene.sprotile_preset_index=IntProperty(default=0,min=0)
    bpy.types.Scene.sprotile_preset_name=StringProperty(name='Preset name',default='New blend')
    bpy.types.Scene.sprotile_blend_settings_source = EnumProperty(
        name='Blend Controls', default='ACTIVE', items=[
            ('ACTIVE', 'Edit Active', 'Adjust the selected blend immediately; Apply uses these settings'),
            ('NEW', 'New Blend', 'Prepare settings without changing an existing blend until Apply')])
    bpy.types.Scene.sprotile_blend_a = PointerProperty(type=SprotileBlendTile)
    bpy.types.Scene.sprotile_blend_b = PointerProperty(type=SprotileBlendTile)
    bpy.types.Scene.sprotile_blend_defaults = PointerProperty(type=SprotileBlendControls)
    bpy.types.Scene.sprotile_blend_use_tint = BoolProperty(
        name="Use Existing Tint Lighting",
        description="Multiply by existing Tint RGB and the PS1 2x factor when the mesh has Tint; keep colour data unchanged",
        default=True)
    bpy.types.Material.sprotile_blend_controls = PointerProperty(type=SprotileBlendControls)
    bpy.types.Mesh.sprotile_blend_patches = CollectionProperty(type=SprotileBlendPatch)
    bpy.types.Scene.sprotile_blend_material_mode = EnumProperty(
        name="Material Mode", default='SHARED', items=[
            ('SHARED', "Existing Material", "Keep the atlas material and its Tint/lighting; independent settings per patch"),
            ('SEPARATE', "Separate Material", "Advanced: create a material per application; allows different images")])
    bpy.types.Scene.sprotile_patch_fit = EnumProperty(
        name="Patch Fit",
        description="Fill the tile or preserve the chart's proportions in texture pixels",
        items=[('FILL', "Fill Tile", "Stretch chart bounds to the tile; irregular outlines still leave unused corners"),
               ('KEEP_SHAPE', "Keep Proportions", "Preserve chart proportions and centre it; may use only part of the tile"),
               ('RECTANGLE', "Fit Rectangle", "Stretch one continuous patch to all four tile edges; may distort the texture")],
        default='FILL',
    )
    bpy.types.Scene.sprotile_mapping_mode = EnumProperty(
        name="Picker and 4 Key",
        description="How the picker and 4 key map selected faces; the brush always paints per face",
        items=[('PER_FACE', "Per Face", "Repeat the tile separately on every selected face (original behavior)"),
               ('PATCH', "Patch", "Experimental: unfold or project one tile across each connected selected area")],
        default='PER_FACE',
    )
    bpy.types.Scene.sprotile_patch_projection = EnumProperty(
        name="Patch Method",
        description="Unfold bent faces or project onto a plane, then fit the chart to the full tile bounds",
        items=[('UNFOLD', "Unfold (Bent)", "Unwrap the connected surface before fitting the tile; respects UV seams"),
               ('EXISTING', "Existing UVs", "Fit all selected UVs per atlas, including disconnected objects; keep orientation and ignore tile rotation/flips"),
               ('SURFACE', "Surface (Planar)", "Project onto the patch's average surface plane; keep walls upright"),
               ('VIEW', "View (Planar)", "Orthographic projection along the viewport direction; turn the view face-on")],
        default='UNFOLD',
    )
    bpy.types.Scene.sprotile_show_recent_tiles = BoolProperty(
        name="Recently-used Tiles",
        description="Show up to 32 recent tiles at the bottom-right while the atlas preview is open. "
                    "History is kept per atlas for this session",
        default=True,
    )
    bpy.types.Scene.sprotile_tile_size = IntProperty(
        name="Tile Size",
        description="Base size of a full square tile in pixels",
        default=64,
        min=1,
        soft_max=1024,
    )
    bpy.types.Scene.sprotile_tile_mode = EnumProperty(
        name="Tile Mode",
        description="Shape of the tile to paint",
        items=[
            ('FULL', "Full Tile", "Full square tile (e.g. 64x64)"),
            ('HALF_WIDE', "Half Tile - Wide", "Landscape half tile (e.g. 64x32)"),
            ('HALF_TALL', "Half Tile - Tall", "Portrait half tile (e.g. 32x64)"),
        ],
        default='FULL',
    )
    bpy.types.Scene.sprotile_brush_radius = FloatProperty(
        name="Brush Radius",
        description="Viewport radius of the brush in screen pixels",
        default=30.0,
        min=1.0,
        max=500.0,
    )
    bpy.types.Scene.sprotile_use_uv_inset = BoolProperty(
        name="UV Inset",
        description="Leave a centered buffer inside each tile to reduce texture bleeding. "
                    "Applies when painting or mapping; disable for continuous tiling",
        default=True,
    )
    bpy.types.Scene.sprotile_uv_inset_px = FloatProperty(
        name="Inset per Side (px)",
        description="Buffer on each side in atlas pixels: 0.25 maps a 64px tile to 63.5px. "
                    "Clamped below half the smaller tile dimension; re-map faces to apply",
        default=0.25,
        min=0.0,
        soft_max=2.0,
        precision=2,
        step=5,
    )
    bpy.types.Scene.sprotile_rotation = EnumProperty(
        name="Rotation",
        description="Rotate the tile as it is painted onto the face. "
                    "Faces already mapped are not changed - re-map them to apply it",
        items=[
            ('0', "0", "No rotation"),
            ('90', "90", "Quarter turn"),
            ('180', "180", "Half turn"),
            ('270', "270", "Three-quarter turn"),
        ],
        default='0',
    )
    bpy.types.Scene.sprotile_flip_u = BoolProperty(
        name="Flip U",
        description="Mirror the tile horizontally as it is painted",
        default=False,
    )
    bpy.types.Scene.sprotile_flip_v = BoolProperty(
        name="Flip V",
        description="Mirror the tile vertically as it is painted",
        default=False,
    )
    bpy.types.Scene.sprotile_preview_width = IntProperty(
        name="Preview Width",
        description="Width of the texture preview column in pixels",
        default=300,
        min=PANEL_MIN_WIDTH,
        soft_max=1200,
    )
    bpy.types.Scene.sprotile_preview_left = IntProperty(
        name="Preview Left Offset",
        description="Horizontal spacing from the left screen edge in pixels",
        default=50,
        min=0,
        soft_max=400,
    )
    bpy.types.Scene.sprotile_active_col = IntProperty(
        name="Active Column",
        default=0,
        min=0,
    )
    bpy.types.Scene.sprotile_active_row = IntProperty(
        name="Active Row",
        default=0,
        min=0,
    )


def register():
    global _tool_registered

    for cls in _BLEND_PROPERTY_CLASSES:
        bpy.utils.register_class(cls)
    _register_properties()

    for cls in classes:
        bpy.utils.register_class(cls)
    ensure_corner_overlay()

    try:
        bpy.utils.register_tool(
            MESH_WT_sprotile_paint_tool,
            after={"builtin.select_circle"},
            separator=True,
            group=True,
        )
        _tool_registered = True
    except Exception as exc:
        _tool_registered = False
        print(f"Sprotile: could not register workspace tool: {exc}")

    # Keymaps: native addon config, remappable in Preferences > Keymap.
    # Only the map-selected shortcut is bound by default - rotate and flip are
    # registered as operators so they can be bound without stealing R/X/Y.
    addon_keymaps.clear()
    wm = bpy.context.window_manager
    if wm is not None and wm.keyconfigs is not None:
        kc = wm.keyconfigs.addon
        if kc is not None:
            km = kc.keymaps.new(name='Mesh', space_type='EMPTY')
            kmi = km.keymap_items.new(
                MESH_OT_sprotile_map_selected.bl_idname,
                type='FOUR',
                value='PRESS',
            )
            addon_keymaps.append((km, kmi))

    if _sprotile_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_sprotile_load_pre)
    if _sprotile_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_sprotile_load_post)


def unregister():
    global _tool_registered

    # Kill running modal operators and their draw handlers *before* the classes
    # they belong to go away, otherwise Blender dereferences freed types.
    force_cleanup()

    if _sprotile_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_sprotile_load_pre)
    if _sprotile_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_sprotile_load_post)

    for km, kmi in addon_keymaps:
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    addon_keymaps.clear()

    if _tool_registered:
        try:
            bpy.utils.unregister_tool(MESH_WT_sprotile_paint_tool)
        except Exception as exc:
            print(f"Sprotile: could not unregister workspace tool: {exc}")
        _tool_registered = False

    for cls in reversed(classes):
        try:
            bpy.utils.unregister_class(cls)
        except Exception as exc:
            print(f"Sprotile: could not unregister {cls.__name__}: {exc}")

    for name in _PROPERTY_NAMES:
        if hasattr(bpy.types.Scene, name):
            try:
                delattr(bpy.types.Scene, name)
            except Exception:
                pass

    if hasattr(bpy.types.Material, 'sprotile_blend_controls'):
        del bpy.types.Material.sprotile_blend_controls
    if hasattr(bpy.types.Mesh, 'sprotile_blend_patches'):
        del bpy.types.Mesh.sprotile_blend_patches
    for cls in reversed(_BLEND_PROPERTY_CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except Exception as exc:
            print(f"Sprotile: could not unregister {cls.__name__}: {exc}")


if __name__ == "__main__":
    register()

