"""Blends on This Mesh: the cached overview, the list, Select Faces and its panel.
"""

import bpy
import bmesh
import re
import time
from array import array
from collections import defaultdict
from bpy.app.handlers import persistent
from bpy.props import IntProperty, BoolProperty


# ---------------------------------------------------------------------------
# Blends on This Mesh: every shared blend patch, its style and faces
# ---------------------------------------------------------------------------

_draw_cache = {}
DRAW_CACHE_SECONDS = 2.0
_path_topology = {}  # Only integer counts. Never retain face or mesh wrappers across Undo.
_updating_paths = False


def draw_cached(kind, mesh, compute):
    """A per-mesh result for panel drawing. Sidebar redraws (hovering, scrolling) reuse it; any data change,
    Undo or Redo drops it (_sprotile_data_changed), and it expires after DRAW_CACHE_SECONDS as a backstop."""
    key = (kind, mesh.as_pointer(), mesh.is_editmode)
    now = time.monotonic()
    hit = _draw_cache.get(key)
    if hit is not None and now - hit[0] < DRAW_CACHE_SECONDS:
        return hit[1]
    if len(_draw_cache) > 32:
        _draw_cache.clear()
    value = compute()
    _draw_cache[key] = (now, value)
    return value


@persistent
def _sprotile_data_changed(*args):
    """After a dependency-graph update, Undo or Redo: drop what was worked out from the old data."""
    _draw_cache.clear()
    release_held_bmeshes(only_invalid=True)
    # A dependency-graph update names what changed; Undo and Redo do not, so they forget every kept occluder.
    graph = next((item for item in args if isinstance(item, bpy.types.Depsgraph)), None)
    forget_occluders(graph)
    if graph is None:
        _path_topology.clear()
    elif not _updating_paths and graph.mode == 'VIEWPORT' and graph.id_type_updated('MESH'):
        # Collect first. Writing a repaired mesh can invalidate the updates iterator.
        meshes = [update.id.original for update in graph.updates
                  if update.is_updated_geometry and isinstance(update.id, bpy.types.Mesh)]
        check_path_copies(meshes)


@persistent
def _sprotile_frame_changed(*_args):
    forget_occluders()   # animated objects move and deform between frames


_CHANGE_HANDLERS = ('depsgraph_update_post', 'undo_post', 'redo_post')


PATCH_STYLE_ICONS = {'PLAIN': 'IPO_LINEAR', 'GRASS': 'STRANDS', 'SNOW': 'FREEZE', 'PATH': 'CURVE_PATH',
                     'OVERLAY': 'IMAGE_RGB_ALPHA', 'PATH_BRUSH': 'BRUSH_DATA', 'SEAM': 'MOD_EDGESPLIT'}
_patch_overview_cache = {}


def patch_style_from_flags(bits):
    style = {16: 'GRASS', 32: 'SNOW', OVERLAY_FLAG: 'OVERLAY'}.get(bits & (48 | OVERLAY_FLAG), 'PLAIN')
    return 'PATH' if bits & PATH_FLAG and style != 'OVERLAY' else style


def blend_patch_overview(mesh):
    """{patch id: (face count, hidden count, style)} from one pass over the faces."""
    result = {}
    if mesh.is_editmode:
        bm = bmesh.from_edit_mesh(mesh)
        patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
        flags = bm.faces.layers.int.get(SHARED_PATCH_FLAGS)
        if patch is None:
            return result
        for face in bm.faces:
            identifier = face[patch]
            if identifier > 0:
                count, hidden, bits = result.get(identifier, (0, 0, face[flags] if flags is not None else 0))
                result[identifier] = (count + 1, hidden + face.hide, bits)
    else:
        patch = mesh.attributes.get(SHARED_PATCH_ID)
        if patch is None or patch.domain != 'FACE' or len(patch.data) != len(mesh.polygons):
            return result
        count = len(mesh.polygons)
        ids = array('i', [0]) * count
        patch.data.foreach_get('value', ids)
        hide = array('b', [0]) * count
        mesh.polygons.foreach_get('hide', hide)
        flags = mesh.attributes.get(SHARED_PATCH_FLAGS)
        bits = array('i', [0]) * count
        if flags is not None and len(flags.data) == count:
            flags.data.foreach_get('value', bits)
        for identifier, hidden, value in zip(ids, hide, bits):
            if identifier > 0:
                faces, hidden_faces, first = result.get(identifier, (0, 0, value))
                result[identifier] = (faces + 1, hidden_faces + hidden, first)
    return {identifier: (count, hidden, patch_style_from_flags(bits))
            for identifier, (count, hidden, bits) in result.items()}


def path_groups(mesh):
    """{patch id: the id that stands for its path} for the patches the Path brush made. Path faces
    (PATH_PAINT_ATTRIBUTE > 0) that touch at a corner form one path, whatever their patch ids (a seam made by Blend
    This Seam is grouped the same way, apart from any path it touches); the lowest patch id
    with a record stands for it, so the list shows one row per path instead of one per edge face."""
    return _path_groups_and_seams(mesh)[0]


def _face_ints(mesh, name):
    attribute = mesh.attributes.get(name)
    if (attribute is None or attribute.domain != 'FACE' or attribute.data_type != 'INT'
            or len(attribute.data) != len(mesh.polygons)):
        return None
    result = array('i', [0]) * len(mesh.polygons)
    attribute.data.foreach_get('value', result)
    return result


def _path_faces(mesh, bm, *, include_bands=False):
    """Group brush trails, seams and (during repair) individual Path bands separately.

    The second result reserves IDs that already belong to ordinary blends on a joined mesh.
    BMVert references live only for this scan.
    """
    pairs, ordinary = [], set()
    if bm is not None:
        paint = bm.faces.layers.int.get(PATH_PAINT_ATTRIBUTE)
        patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
        flags = bm.faces.layers.int.get(SHARED_PATCH_FLAGS) if include_bands else None
        if patch is None or (paint is None and flags is None):
            return pairs, ordinary
        # Use vertices themselves because newly added vertices may all have index -1.
        for index, face in enumerate(bm.faces):
            identifier = face[patch]
            if identifier <= 0:
                continue
            mark = face[paint] if paint is not None else 0
            if mark in (PAINTED, BORDER, SEAM):
                pairs.append((index, identifier, mark == SEAM, tuple(face.verts)))
            elif flags is not None and face[flags] & PATH_FLAG:
                pairs.append((index, identifier, ('band', identifier), tuple(face.verts)))
            elif include_bands:
                ordinary.add(identifier)
    else:
        paint = _face_ints(mesh, PATH_PAINT_ATTRIBUTE)
        flags = _face_ints(mesh, SHARED_PATCH_FLAGS) if include_bands else None
        if paint is None and flags is None:
            return pairs, ordinary
        ids = _face_ints(mesh, SHARED_PATCH_ID)
        if ids is None:
            return pairs, ordinary
        for i, identifier in enumerate(ids):
            if identifier <= 0:
                continue
            mark = paint[i] if paint is not None else 0
            if mark in (PAINTED, BORDER, SEAM):
                pairs.append((i, identifier, mark == SEAM, mesh.polygons[i].vertices[:]))
            elif flags is not None and flags[i] & PATH_FLAG:
                pairs.append((i, identifier, ('band', identifier), mesh.polygons[i].vertices[:]))
            elif include_bands:
                ordinary.add(identifier)
    return pairs, ordinary


def _path_components(pairs):
    """Group by shared corners within each tool. Coincident but separate vertices stay separate."""
    parent = list(range(len(pairs)))

    def root(item):
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item
    owners = defaultdict(dict)
    for position, (_index, _identifier, kind, vertices) in enumerate(pairs):
        owner = owners[kind]
        for vertex in vertices:
            other = owner.setdefault(vertex, position)
            a, b = root(position), root(other)
            if a != b:
                parent[max(a, b)] = min(a, b)
    components = {}
    for position, (index, identifier, _kind, _vertices) in enumerate(pairs):
        components.setdefault(root(position), {}).setdefault(identifier, []).append(index)
    return components.values()


def _path_groups_and_seams(mesh):
    """Return group membership and seam IDs without relying on user-editable patch names."""
    bm = bmesh.from_edit_mesh(mesh) if mesh.is_editmode else None
    pairs, _ = _path_faces(mesh, bm)
    if not pairs:
        return {}, set()
    seam_ids = {identifier for _, identifier, seam, _ in pairs if seam}
    recorded = {record.patch_id for record in mesh.sprotile_blend_patches}
    result = {}
    for identifiers in _path_components(pairs):
        listed = [identifier for identifier in identifiers if identifier in recorded]
        if listed:
            lead = min(listed)
            for identifier in identifiers:
                result.setdefault(identifier, lead)
    return result, seam_ids


def _band_footprint(mesh, bm, mask, indices):
    """Shift+D repeats a face's mask coordinates. Cutting a gap in a strip does not."""
    if bm is not None:
        return {tuple(sorted(tuple(loop[mask].xy) for loop in bm.faces[i].loops)) for i in indices}
    return {tuple(sorted(tuple(mask.data[j].vector.xy) for j in mesh.polygons[i].loop_indices)) for i in indices}


def _copy_groups(mesh, bm, records, mask, pairs, ordinary):
    """Brush islands own their fill and borders. A regular Path band owns a layout."""
    # Ctrl+J can give a brush trail and a band the same patch ID. Only two
    # actual band fragments can be parts of one deliberately split layout.
    band_faces = {index for index, _, kind, _ in pairs if isinstance(kind, tuple)}
    seen, footprints, copies = {}, {}, []
    for component in _path_components(pairs):
        for source in sorted(component):
            indices = component[source]
            # Joining meshes preserves the recipient's records only. Reserve
            # IDs used by ordinary blends and recover unlisted path patches.
            if source in ordinary or source not in records:
                copies.append((source, indices))
                continue
            if source not in seen:
                seen[source] = indices
                continue
            if indices[0] in band_faces and seen[source][0] in band_faces:
                if records[source].parts > 1:
                    continue   # Existing UVs intentionally grouped several distinct islands.
                if source not in footprints:
                    footprints[source] = _band_footprint(mesh, bm, mask, seen[source])
                current = _band_footprint(mesh, bm, mask, indices)
                if footprints[source].isdisjoint(current):
                    footprints[source].update(current)
                    continue
            copies.append((source, indices))
    return copies


def _split_path_copies(mesh, bm, mask):
    pairs, ordinary = _path_faces(mesh, bm, include_bands=True)
    if not pairs:
        return False
    if bm is not None:
        bm.faces.ensure_lookup_table()
    patch = bm.faces.layers.int[SHARED_PATCH_ID] if bm is not None else mesh.attributes[SHARED_PATCH_ID]
    records = {}
    for record in mesh.sprotile_blend_patches:
        records.setdefault(record.patch_id, record)
    copies = _copy_groups(mesh, bm, records, mask, pairs, ordinary)
    if not copies:
        return False
    live = ordinary.union(identifier for _, identifier, _, _ in pairs)
    seams = {i for i, _, kind, _ in pairs if kind is True}
    # Shift+D can snapshot face IDs before our update. Redo can then restore
    # the old IDs while retaining the new list records. Reuse only our own
    # inactive records for this source, never a different blend's Undo data.
    spare = {}
    for identifier, record in records.items():
        if identifier not in live and record.get('_path_copy_of'):
            spare[record['_path_copy_of'], record.name] = identifier
    largest = max(max(records), max(live))
    names = {r.name for r in records.values() if r.patch_id in live}
    additions, edits = [], []
    last_id = 0
    for source, indices in copies:
        original = records.get(source)
        if original is None or source in ordinary:
            largest += 1
            tool = 'Seam' if indices[0] in seams else 'Path'
            additions.append((largest, source, f'{tool} {largest}', 1))
            edits.append((indices, source, largest))
            last_id = largest
            continue
        base = original.name or f'Path {source}'
        if original.get('_path_copy_of'):
            # Keep successive duplicates readable, e.g. Walk copy, Walk copy 2.
            base = re.sub(r' copy(?: \d+)?$', '', base)
        name = base + ' copy'
        suffix = 2
        while name in names:
            name = f'{base} copy {suffix}'
            suffix += 1
        names.add(name)
        new_id = spare.get((source, name))
        # Keep the copied lead (and its custom name) first, even if a removed
        # path left only some of its former records available for reuse.
        if new_id is None or new_id <= last_id:
            largest += 1
            new_id = largest
            additions.append((new_id, source, name, original.parts))
        last_id = new_id
        edits.append((indices, source, new_id))

    # Only names, membership IDs and the source hint change. The settings,
    # texture coordinates, original tiles, selection and visibility stay put.
    collection = mesh.sprotile_blend_patches
    start = len(collection)
    def write_ids(restore=False):
        for indices, source, identifier in edits:
            value = source if restore else identifier
            for index in indices:
                if bm is not None:
                    bm.faces[index][patch] = value
                else:
                    patch.data[index].value = value

    try:
        for identifier, source, name, parts in additions:
            record = collection.add()
            record.patch_id, record.name, record.parts = identifier, name, parts
            record['_path_copy_of'] = source
        write_ids()
        if bm is not None:
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
            keep_undo_in_step()
        else:
            mesh.update()
    except Exception:
        write_ids(restore=True)
        while len(collection) > start:
            collection.remove(len(collection) - 1)
        raise
    _shared_patch_hints.clear()
    _draw_cache.clear()
    _patch_overview_cache.pop(mesh.as_pointer(), None)
    return True


def check_open_paths():
    """One pass after enabling or upgrading with an existing file already open."""
    check_path_copies(bpy.data.meshes)


def check_path_copies(meshes):
    """Repair copied IDs on topology changes, outside all UI drawing code."""
    global _updating_paths
    if _updating_paths:
        return
    _updating_paths = True
    changed = False
    try:
        for mesh in meshes:
            if (mesh.library is not None or not mesh.is_editable or not mesh.sprotile_blend_patches
                    or mesh.get(BLEND_MESH_TAG) not in (2, 3)):
                continue
            try:
                bm = bmesh.from_edit_mesh(mesh) if mesh.is_editmode else None
                key = mesh.session_uid
                counts = ((len(bm.verts), len(bm.edges), len(bm.faces)) if bm is not None else
                          (len(mesh.vertices), len(mesh.edges), len(mesh.polygons)))
                if _path_topology.get(key) == counts:
                    continue
                if len(_path_topology) >= 128:
                    _path_topology.clear()
                layers = edit_blend_layers(mesh, bm) if bm is not None else object_blend_layers(mesh)
                if any(layer is None for layer in (layers.b, layers.mask, layers.base, layers.factor)):
                    continue
                changed |= _split_path_copies(mesh, bm, layers.mask)
            except (RuntimeError, ValueError, ReferenceError, TypeError, OverflowError) as error:
                print('Sprotile: could not separate path copies on', mesh.name, error)
                continue
            _path_topology[key] = counts
    finally:
        _updating_paths = False
    if changed:
        tag_redraw_view3d()


def live_patch_records(mesh, overview=None):
    """The record each live patch uses (the first with its id, as Edit Active does)."""
    overview = blend_patch_overview(mesh) if overview is None else overview
    seen, records = set(), []
    for index, record in enumerate(mesh.sprotile_blend_patches):
        if record.patch_id in overview and record.patch_id not in seen:
            seen.add(record.patch_id)
            records.append((index, record))
    return records


def patch_list_visibility(mesh, name_filter='', overview=None, groups=None):
    """Which patch records the list shows: live ones, matching the name filter, and for a path only the record that
    stands for it. Caches counts for drawing (a path's row counts all its faces)."""
    overview = blend_patch_overview(mesh) if overview is None else overview
    paths, seam_ids = _path_groups_and_seams(mesh) if groups is None else groups
    if paths:
        overview = dict(overview)
        totals = {}
        for identifier, lead in paths.items():
            count, hidden, _style = overview.get(identifier, (0, 0, 'PLAIN'))
            total = totals.get(lead, (0, 0))
            totals[lead] = (total[0] + count, total[1] + hidden)
        for lead, (count, hidden) in totals.items():
            overview[lead] = (count, hidden, 'SEAM' if lead in seam_ids else 'PATH_BRUSH')
    if len(_patch_overview_cache) > 16:
        _patch_overview_cache.clear()   # only the meshes being drawn need an entry
    _patch_overview_cache[mesh.as_pointer()] = overview
    live = {index for index, _record in live_patch_records(mesh, overview)}
    needle = (name_filter or '').lower()
    return [index in live and paths.get(record.patch_id, record.patch_id) == record.patch_id
            and (not needle or needle in record.name.lower())
            for index, record in enumerate(mesh.sprotile_blend_patches)]


class SPROTILE_UL_blend_patches(bpy.types.UIList):
    """Shared blend patches on the active mesh; records kept only for Undo are hidden"""
    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        overview = draw_cached('overview', data, lambda: blend_patch_overview(data))
        groups = draw_cached('paths', data, lambda: _path_groups_and_seams(data))
        flags = [self.bitflag_filter_item if shown else 0
                 for shown in patch_list_visibility(data, self.filter_name, overview, groups)]
        order = bpy.types.UI_UL_list.sort_items_by_name(items, 'name') if self.use_filter_sort_alpha else []
        return flags, order

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        count, hidden, style = _patch_overview_cache.get(data.as_pointer(), {}).get(item.patch_id, (0, 0, 'PLAIN'))
        row = layout.row(align=True)
        row.label(text='', icon=PATCH_STYLE_ICONS[style])
        row.prop(item, 'name', text='', emboss=False)
        label = f'{count} face' + ('s' if count != 1 else '')
        if style in {'PATH_BRUSH', 'SEAM'}:
            label = ('seam, ' if style == 'SEAM' else 'path, ') + label
        if hidden:
            label += f' ({hidden} hidden)'
        row.label(text=label)


def selected_patch_record(context):
    obj = context.active_object
    if obj is None or obj.type != 'MESH':
        return None
    records = obj.data.sprotile_blend_patches
    index = context.scene.sprotile_patch_list_index
    return records[index] if 0 <= index < len(records) else None


class MESH_OT_sprotile_separate_blend_copies(bpy.types.Operator):
    """Give each copy of a duplicated or joined blend its own entry, so changing one no longer changes the others"""
    bl_idname = 'mesh.sprotile_separate_blend_copies'
    bl_label = 'Separate Blend Copies'
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return is_editable_mesh(context.active_object)

    def execute(self, context):
        count, seen = 0, set()
        for obj in edit_mesh_objects(context):
            if obj.data.as_pointer() in seen or obj.data.library is not None:
                continue
            seen.add(obj.data.as_pointer())
            count += separate_selected_blend_copies(obj.data, bmesh.from_edit_mesh(obj.data))
        if not count:
            self.report({'INFO'}, 'The selected blends have no copies')
            return {'CANCELLED'}
        self.report({'INFO'}, ('1 copy' if count == 1 else f'{count} copies') + ' separated; each now has its own row')
        return {'FINISHED'}


class MESH_OT_sprotile_select_blend_patch(bpy.types.Operator):
    """Select every face of this blend patch, make one of them active and frame them, so Edit Active shows the blend"""
    bl_idname = 'mesh.sprotile_select_blend_patch'
    bl_label = 'Select Blend Faces'
    bl_options = {'REGISTER', 'UNDO'}
    patch_id: IntProperty(name='Patch', default=0, min=0, options={'SKIP_SAVE'})
    extend: BoolProperty(name='Extend', description='Add to the current selection', default=False, options={'SKIP_SAVE'})
    frame: BoolProperty(name='Frame', description='Zoom the view to the selected faces', default=True, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == 'MESH' and obj.library is None and obj.data.library is None

    def execute(self, context):
        obj = context.active_object
        patch_id = self.patch_id
        if not patch_id:
            record = selected_patch_record(context)
            patch_id = record.patch_id if record is not None else 0
        if not patch_id:
            self.report({'WARNING'}, 'Choose a blend in the list first')
            return {'CANCELLED'}
        mesh = obj.data
        editing = obj.mode == 'EDIT'
        if editing:
            bm = bmesh.from_edit_mesh(mesh)
            layer = bm.faces.layers.int.get(SHARED_PATCH_ID)
            faces = bm.faces
        else:
            layer = mesh.attributes.get(SHARED_PATCH_ID)
            if layer is not None and (layer.domain != 'FACE' or layer.data_type != 'INT'
                                      or len(layer.data) != len(mesh.polygons)):
                layer = None
            faces = mesh.polygons
        if layer is None:
            self.report({'WARNING'}, 'This mesh has no shared blends')
            return {'CANCELLED'}
        # A path's row stands for every patch the Path brush made for that path.
        paths = path_groups(mesh)
        lead = paths.get(patch_id)
        wanted = {identifier for identifier, owner in paths.items() if owner == lead} if lead is not None else {patch_id}
        # A stale or all-hidden row must not clear the current selection or switch modes. A visible copy also needs
        # to keep the listed id when Separate Blend Copies runs below, even if an earlier copy is hidden.
        visible, hidden = None, 0
        for face in faces:
            identifier = face[layer] if editing else layer.data[face.index].value
            if identifier not in wanted:
                continue
            if face.hide:
                hidden += 1
            elif visible is None:
                visible = face
                break
        if visible is None:
            self.report({'WARNING'}, f'All {hidden} faces of this blend are hidden; reveal them with Alt+H'
                        if hidden else 'No faces use this blend any more')
            return {'CANCELLED'}
        if not editing:
            index = visible.index
            bpy.ops.object.mode_set(mode='EDIT')
            bm = bmesh.from_edit_mesh(mesh)
            bm.faces.ensure_lookup_table()
            layer = bm.faces.layers.int.get(SHARED_PATCH_ID)
            visible = bm.faces[index]
        # Copies made by duplicating or joining get their own rows, so this selects only the listed blend.
        separated = separate_blend_copies(mesh, bm, [patch_id], keep=(visible,)) if mesh.library is None and lead is None else 0
        targets, hidden = [], 0
        for face in bm.faces:
            if face[layer] not in wanted:
                continue
            if face.hide:
                hidden += 1
            else:
                targets.append(face)
        if not targets:
            self.report({'WARNING'}, f'All {hidden} faces of this blend are hidden; reveal them with Alt+H'
                        if hidden else 'No faces use this blend any more')
            return {'CANCELLED'}
        if not self.extend:
            for element in (*bm.verts, *bm.edges, *bm.faces):
                element.select = False
        first = next((face for face in targets if face[layer] == patch_id), targets[0])
        for face in targets:
            face.select_set(True)
        selected = len(targets)
        bm.faces.active = first
        bm.select_flush_mode()
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        context.scene.sprotile_blend_settings_source = 'ACTIVE'
        if self.frame and context.area is not None and context.area.type == 'VIEW_3D':
            region = next((r for r in context.area.regions if r.type == 'WINDOW'), None)
            if region is not None:
                with context.temp_override(area=context.area, region=region):
                    bpy.ops.view3d.view_selected()
        message = f'{selected} face' + ('s' if selected != 1 else '') + ' selected'
        if separated:
            message += '; ' + (f'{separated} copies' if separated != 1 else '1 copy') + ' now listed separately'
        self.report({'INFO'}, message + (f'; {hidden} hidden' if hidden else ''))
        return {'FINISHED'}


class VIEW3D_PT_sprotile_blend_list(bpy.types.Panel):
    bl_label = 'Blends on This Mesh'
    bl_idname = 'VIEW3D_PT_sprotile_blend_list'
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Sprotile'
    bl_parent_id = 'VIEW3D_PT_sprotile_blend'
    @classmethod
    def poll(cls, context):
        return feature_enabled(context, 'show_blends')


    def draw(self, context):
        layout, scene = self.layout, context.scene
        obj = context.active_object
        if obj is None or obj.type != 'MESH':
            layout.label(text='Select a mesh', icon='INFO')
            return
        mesh = obj.data
        if not live_patch_records(mesh, draw_cached('overview', mesh, lambda: blend_patch_overview(mesh))):
            layout.label(text='No shared blends on this mesh', icon='INFO')
        else:
            layout.template_list('SPROTILE_UL_blend_patches', '', mesh, 'sprotile_blend_patches',
                                 scene, 'sprotile_patch_list_index', rows=4)
            row = layout.row(align=True)
            row.operator('mesh.sprotile_select_blend_patch', text='Select Faces', icon='RESTRICT_SELECT_OFF')
            add = row.operator('mesh.sprotile_select_blend_patch', text='Add', icon='ADD')
            add.extend = True
            add.frame = False
            layout.label(text='Double-click a name to rename it', icon='INFO')
        separate = sorted({m.name for m in mesh.materials if m is not None and m.get('sprotile_blend_material')})
        if separate:
            layout.label(text=f'{len(separate)} Separate Material blend(s):', icon='MATERIAL')
            for name in separate[:6]:
                layout.label(text='  ' + name)
            layout.label(text='Select them in Material Properties')


# Names from other Sprotile modules, used when functions run. Imported after this module's own
# definitions so that modules which use each other can load (see __init__.py).
from .blend_settings import (BLEND_MESH_TAG, OVERLAY_FLAG, PATH_FLAG, SHARED_PATCH_FLAGS,
                             SHARED_PATCH_ID, _shared_patch_hints)
from .tiles import edit_mesh_objects, is_editable_mesh
from .blend_shared import separate_blend_copies, separate_selected_blend_copies
from .core import feature_enabled, keep_undo_in_step, release_held_bmeshes
from .path_brush import PATH_PAINT_ATTRIBUTE, PAINTED, BORDER
from .blend_storage import edit_blend_layers, object_blend_layers
from .seam import SEAM
from .brush import forget_occluders
from .draw import tag_redraw_view3d
