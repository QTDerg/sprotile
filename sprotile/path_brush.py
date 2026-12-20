"""Path Brush paints whole faces with tile B and blends the faces around them.

Spyro builds paths from whole tiles plus transition tiles, and this does the same with shared blends:
- a painted face becomes B (a Painted Only patch at Position 1), keeping its own tile underneath as A;
- every face that shares a corner with a painted face, has the same material and does not bend away by more than
  BORDER_MAX_ANGLE (so a wall beside the path stays as it is), gets its own blend: its corners that touch painted
  faces are B and the rest A, fitted with one straight transition (direction, centre and width) in the face's own
  tile layout. With Grass Edge or Snow Drift the transition gets tufts or drifts.
- painting is remembered per face in PATH_PAINT_ATTRIBUTE (1 painted, 2 border). Strokes and erasing update
  the neighbours of the changed faces. Reapply B can update selected trails or every trail on the mesh.

Both kinds are ordinary shared patches: Remove Blend, Edit Active and Unreal export treat them like any other.
A face's A stays the tile it shows now, and B lies on it with the same turn and flip (Existing UVs per face).
"""

import math
import time
from types import SimpleNamespace

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty

PAINTED, BORDER = 1, 2
BORDER_MAX_ANGLE = math.radians(50.0)
STROKE_FACE_LIMIT = 4096
APPLY_INTERVAL = 0.04   # seconds between batches while the Path Brush drags (a batch now costs what it changes)


def path_layer(mesh, bm, create=True):
    layer = bm.faces.layers.int.get(PATH_PAINT_ATTRIBUTE)
    if layer is None:
        existing = mesh.attributes.get(PATH_PAINT_ATTRIBUTE)
        if existing is not None:
            raise ValueError(f"Reserved attribute '{PATH_PAINT_ATTRIBUTE}' already exists with another type; rename it")
        if not create:
            return None
        layer = bm.faces.layers.int.new(PATH_PAINT_ATTRIBUTE)
    return layer


def plane_fit(points, values):
    """Least-squares (a, b, c) with a*u + b*v + c close to the values, or None when the points are on a line."""
    n = len(points)
    su = sum(p[0] for p in points); sv = sum(p[1] for p in points)
    suu = sum(p[0] * p[0] for p in points); svv = sum(p[1] * p[1] for p in points); suv = sum(p[0] * p[1] for p in points)
    sf = sum(values); suf = sum(p[0] * f for p, f in zip(points, values)); svf = sum(p[1] * f for p, f in zip(points, values))
    matrix = ((suu, suv, su), (suv, svv, sv), (su, sv, n))
    right = (suf, svf, sf)

    def det(m):
        return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    whole = det(matrix)
    if abs(whole) < 1e-12:
        return None
    result = []
    for column in range(3):
        swapped = tuple(tuple(right[r] if c == column else matrix[r][c] for c in range(3)) for r in range(3))
        result.append(det(swapped) / whole)
    return tuple(result)


def border_settings(mask, targets, feather):
    """Blend settings for one border face: B at the corners whose target is 1, A at 0, one straight transition.

    The fit f = a*u + b*v + c over the face's Mask UVs becomes Direction Angle (along (a, b)), Position (where
    f = 0.5) and Width (feather / |(a, b)|, so Feather 100% fades across the whole face)."""
    fit = plane_fit(mask, targets)
    mean = sum(targets) / len(targets)
    if fit is None or math.hypot(fit[0], fit[1]) < 1e-4:
        # Flat: every corner touches the path (a hole in it), or two opposite corners do. Fill it with B.
        return dict(direction='PAINTED', position=1.0 if mean >= .5 else 0.0)
    a, b, c = fit
    length = math.hypot(a, b)
    angle = math.atan2(b, a) % math.tau
    x, y = math.cos(angle), math.sin(angle)
    x, y = (0.0 if abs(value) < 1e-6 else value for value in (x, y))
    offset = .5 - .5 * (x + y)
    centre = (.5 - c) / length
    width = min(2.0, max(0.0, feather / length))
    position = min(1.0, max(0.0, centre + offset))
    limit = 6.2831850051879883   # float32(tau), the property's maximum
    return dict(direction='ANGLE', angle=min(angle, limit), position=position, width=width)


def path_region(bm, painted, usable=lambda face: True, seeds=None):
    """Painted faces plus the faces that blend into them. With seeds (some of the painted faces), only those and
    the faces around them: the part of the region a change near them can alter."""
    region = set(painted if seeds is None else seeds)
    for index in (painted if seeds is None else seeds):
        face = bm.faces[index]
        normal = face.normal
        for vert in face.verts:
            for other in vert.link_faces:
                if other.index in region or other.index in painted or other.hide \
                        or other.material_index != face.material_index:
                    continue
                if normal.length > 0 and other.normal.length > 0 and normal.angle(other.normal) > BORDER_MAX_ANGLE:
                    continue
                if not usable(other):
                    continue
                region.add(other.index)
    return region


def face_components(bm, indices):
    """Groups of the given faces that touch at a corner (each becomes one patch)."""
    remaining, groups = set(indices), []
    while remaining:
        seed = remaining.pop()
        group, queue = [seed], [seed]
        while queue:
            for vert in bm.faces[queue.pop()].verts:
                for other in vert.link_faces:
                    if other.index in remaining:
                        remaining.discard(other.index)
                        group.append(other.index)
                        queue.append(other.index)
        groups.append(sorted(group))
    return groups


def clear_face_blend(face, stored, patch, factor, previous):
    """What Remove Blend does for one shared face: its earlier tile back, no patch."""
    restore_base_tile(face, stored)
    face[patch] = 0
    if factor is not None:
        for loop in face.loops:
            loop[factor].uv = (0.0, 0.0)
    if previous is not None:
        face[previous] = 0


def usable_face_test(obj, image):
    """Faces the Path brush can blend: visible, with an area, and a material that samples B's atlas."""
    slots = obj.material_slots
    verdicts = {}

    def material_ok(index):
        if index not in verdicts:
            material = slots[index].material if index < len(slots) else None
            ok = material is not None and material.use_nodes and material.node_tree is not None and any(
                node.type == 'TEX_IMAGE' and node.image == image for node in material.node_tree.nodes)
            verdicts[index] = ok
        return verdicts[index]

    def usable(face):
        return (not face.hide and len(face.verts) >= 3 and face.calc_area() > 1e-10
                and material_ok(face.material_index))
    return usable


def read_path_marks(bm, layer):
    """{face index: PAINTED or BORDER} for every face the Path brush has marked. (Other values in the layer
    belong to other tools: Blend This Seam marks its faces 3, and a path update leaves those alone.)"""
    if layer is None:
        return {}
    return {face.index: face[layer] for face in bm.faces if face[layer] in (PAINTED, BORDER)}


def selected_path_marks(bm, layer, membership, selected):
    """Follow the same shared corners as Blends on This Mesh, even before duplicate IDs are repaired.

    A visible centre or border can start a selection. Hidden faces connect the trail but keep their data.
    Ignore seams, ordinary blends and stale markers left without a patch.
    """
    if layer is None or membership is None:
        return {}
    queue = [bm.faces[index] for index in selected if not bm.faces[index].hide]
    visited, marks = set(), {}
    while queue:
        face = queue.pop()
        if face.index in marks or face[layer] not in (PAINTED, BORDER) or face[membership] <= 0:
            continue
        marks[face.index] = face[layer]
        for vert in face.verts:
            if vert not in visited:
                visited.add(vert)
                queue.extend(vert.link_faces)
    return marks


def same_path_transform(first, second):
    return first is not None and second is not None and all(abs(a - b) <= 2e-6 for a, b in zip(first, second))


def local_path_borders(obj, bm, scope, base, mark, added, captured, layer, membership):
    """Plan only touched borders, using the tile carried by each surviving painted neighbour."""
    mesh = obj.data
    stored = edit_blend_layers(mesh, bm) if base else None
    transforms = {}
    slot_images = {}
    usability = {}

    def placed_transform(face):
        index = face.index
        if index not in transforms:
            value = None
            if stored and stored.mask is not None and stored.b is not None:
                try:
                    domain = tile_domain([face], stored.mask, True)
                    value = sampled_uv_transforms(list(face.loops), stored.mask, [stored.b], domain)[0]
                except ValueError:
                    pass
            transforms[index] = value
        return transforms[index]

    def atlas(slot):
        if slot not in slot_images:
            material = obj.material_slots[slot].material if slot < len(obj.material_slots) else None
            tex = atlas_node_from_material(material) if material else None
            slot_images[slot] = tex.image if tex else None
        return slot_images[slot]

    def neighbours(face):
        support = {}
        for loop_number, loop in enumerate(face.loops):
            for other in loop.vert.link_faces:
                if other is not face and other.material_index == face.material_index and (
                        not face.normal.length or not other.normal.length
                        or face.normal.angle(other.normal) <= BORDER_MAX_ANGLE):
                    support.setdefault(other, set()).add(loop_number)
        return support

    borders, protected = {}, set()
    for index in sorted(scope):
        face = bm.faces[index]
        if face.hide or mark(index) == PAINTED:
            continue
        tool_mark = face[layer] if layer is not None else 0
        if membership is not None and face[membership] and tool_mark not in (PAINTED, BORDER):
            continue  # seams and ordinary blends take precedence over automatic borders
        material_image = atlas(face.material_index)
        if material_image is None:
            continue
        if material_image not in usability:
            usability[material_image] = usable_face_test(obj, material_image)
        if not usability[material_image](face):
            continue
        support = neighbours(face)
        current = {other: captured['sample_uv'] if other.index in added else placed_transform(other)
                   for other in support if mark(other.index) == PAINTED}
        valid = [other for other in current if current[other] is not None]
        old_border = base.get(index) == BORDER
        old = placed_transform(face) if old_border else None
        previous_owners = [other for other in valid if same_path_transform(old, current[other])]
        if old_border and old is None and current:
            protected.add(index)  # the placed tile could not be recovered
            continue
        if not valid:
            continue
        owner = min(previous_owners or valid, key=lambda other: (-len(support[other]), other.index))
        chosen = current[owner]
        targets = {corner for other in valid if same_path_transform(chosen, current[other])
                   for corner in support[other]}
        if previous_owners:
            previous_targets = {corner for other in support if base.get(other.index) == PAINTED
                                and same_path_transform(old, placed_transform(other)) for corner in support[other]}
            if targets == previous_targets:
                protected.add(index)
                continue
        borders[index] = (material_image, chosen, [float(i in targets) for i in range(len(face.loops))])
    return borders, protected


def update_path(context, obj, add=(), remove=(), refresh=False, session=None, *, refresh_selected=None):
    """Paint faces, erase them or reapply B to all trails or the ones touching refresh_selected.

    Apply calls roll back if a later tile fails. Write path markers after all tiles have been placed.
    Painting skips unusable faces. Reapplying checks all visible targets before changing any of them.
    Returns (faces painted, faces blended at the border, faces skipped).

    The work is in proportion to the faces that change, not to the mesh or to the path so far: only the faces
    around the change are looked at again, and the faces to blend are named to Apply directly, so the selection is
    neither read nor touched. session (a dict the Path Brush keeps while it runs) carries the path markers from
    one batch to the next, which saves reading them from every face each time; session['changed'] is set when
    the mesh was changed."""
    refreshing_selection = refresh_selected is not None
    refresh = refresh or refreshing_selection
    scene = context.scene
    image = scene.sprotile_blend_b.image
    if image is None and (add or refresh):
        raise ValueError('Capture B first: the tile the path is made of')
    if scene.sprotile_blend_defaults.edge_style == 'OVERLAY':
        raise ValueError('The Path Brush draws Straight, Grass Edge or Snow Drift edges; change Style')
    mesh = obj.data
    bm = bmesh.from_edit_mesh(mesh)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    usable = usable_face_test(obj, image)
    layer = path_layer(mesh, bm, create=False)
    membership = bm.faces.layers.int.get(SHARED_PATCH_ID)
    # The markers as they are (base) are only read here; what this call changes is collected in `delta` and
    # written, to the mesh and to the session, once the blends are in place.
    trusted = session is not None and session.get('bm') is bm and session.get('faces') == len(bm.faces)
    if refreshing_selection:
        base = selected_path_marks(bm, layer, membership, refresh_selected)
        if not any(value == PAINTED and not bm.faces[index].hide for index, value in base.items()):
            raise ValueError('Select a Path Brush trail or its border with a visible painted face')
    else:
        base = session['marks'] if trusted else read_path_marks(bm, layer)
    delta = {}

    def mark(index):
        return delta[index] if index in delta else base.get(index, 0)
    changed, skipped = set(), 0
    if not trusted and not refreshing_selection:
        for index, value in base.items():
            # Remove Blend (or an Undo past the blend) took this painted face back to its tile: it is ground again.
            # (While the brush runs nothing else can do that between its batches.)
            if value == PAINTED and (membership is None or not bm.faces[index][membership]):
                delta[index] = 0
                changed.add(index)

    def border_usable(face):
        # Refresh redoes path borders and leaves ordinary blends and seams alone.
        if refreshing_selection and face.index not in base:
            return False  # preserve the footprint, including any manually removed borders
        if not usable(face):
            return False
        tool_mark = face[layer] if layer is not None else 0
        if membership is None or not face[membership]:
            return True
        return tool_mark in (PAINTED, BORDER)

    total = len(bm.faces)
    for index in add:
        if not 0 <= index < total or mark(index) == PAINTED:
            continue
        if not usable(bm.faces[index]):
            skipped += 1
            continue
        delta[index] = PAINTED
        changed.add(index)
    for index in remove:
        if mark(index) == PAINTED:
            delta[index] = 0
            changed.add(index)
    record = scene.sprotile_blend_b
    kept = {name: tuple(record.sample_uv) if name == 'sample_uv' else getattr(record, name)
            for name in BLEND_TILE_FIELDS}
    captured = tile_as_sample(validated_blend_tile(record)) if any(value == PAINTED for value in delta.values()) else None
    protected_border = set()
    local_borders = {}
    if refresh:
        painted = {index for index in set(base) | set(delta) if mark(index) == PAINTED}
        for index in base:
            face = bm.faces[index]
            if face.hide or usable(face):
                continue
            if face.calc_area() <= 1e-10:
                raise ValueError('A path face has no area. Repair the face before reapplying B')
            raise ValueError('Capture B from the same atlas as the path faces')
        region = path_region(bm, painted, border_usable)
        scope = region if refreshing_selection else set(base) | region
        changed |= scope
        border = sorted(index for index in region if mark(index) != PAINTED)
        targets = {index: [float(any(mark(other.index) == PAINTED
                                     and other.material_index == bm.faces[index].material_index
                                     for other in loop.vert.link_faces)) for loop in bm.faces[index].loops]
                   for index in border}
    elif changed:
        # Only faces sharing a corner with a changed face can gain or lose their blend.
        scope = set(changed)
        for index in changed:
            for vert in bm.faces[index].verts:
                scope.update(other.index for other in vert.link_faces)
        added = {index for index, value in delta.items() if value == PAINTED}
        local_borders, protected_border = local_path_borders(
            obj, bm, scope, base, mark, added, captured, layer, membership)
        border = sorted(local_borders)
        targets = {index: data[2] for index, data in local_borders.items()}
    if not changed:
        return 0, 0, skipped
    border_set = set(border)
    # Hidden faces keep what they have: Blender's own tools leave them alone, and so does a blend.
    hidden = {index for index in scope if bm.faces[index].hide}
    fill = sorted(index for index in changed if mark(index) == PAINTED and index not in hidden)
    gone = sorted(index for index in scope if base.get(index) and mark(index) != PAINTED and index not in border_set
                  and index not in hidden and index not in protected_border)
    feather = scene.sprotile_blend_defaults.width
    fill_set = set(fill)
    by_tile = {}
    for index, (atlas, transform, _targets) in local_borders.items():
        # Equivalent transforms can differ by float32 rounding on different faces.
        key = (atlas, tuple(round(value, 6) for value in transform))
        by_tile.setdefault(key, (transform, []))[1].append(index)
    if refresh:
        # Adjacent strokes can already own separate records. Merging them on refresh can
        # discard a custom row name or leave an unused record for every stroke.
        strokes = {}
        for index in fill:
            strokes.setdefault(bm.faces[index][membership], []).append(index)
        groups = [group for stroke in strokes.values() for group in face_components(bm, stroke)]
        batches = [(kept, groups + [[index] for index in border])]
    else:
        batches = [(kept, face_components(bm, fill))]
        for (atlas, _), (transform, indices) in by_tile.items():
            if captured and atlas == captured['image'] and same_path_transform(transform, captured['sample_uv']):
                batches[0][1].extend([index] for index in indices)
                continue
            tile = dict(kept, image=atlas, atlas_width=atlas.size[0], atlas_height=atlas.size[1],
                        is_sampled=True, sample_uv=transform)
            batches.append((tile, [[index] for index in indices]))

    def settings(indices, masks):
        if indices[0] in fill_set:
            return dict(direction='PAINTED', position=1.0)
        return border_settings(masks[indices[0]], targets[indices[0]], feather)

    key = mesh.as_pointer()
    journal = []

    def apply(method, groups, indices):
        return apply_shared_texture_blend(
            context, overrides=dict(tiles='FACE', path=False, alpha_shaping=False, direction='ANGLE'),
            keep_a=True, patch_groups={key: groups}, patch_settings=settings, method=method, fit='FILL',
            patch_name='Path', controls=scene.sprotile_blend_defaults, faces={key: indices},
            preserve_path_marks=True, undo_log=journal)

    try:
        for tile, groups in batches:
            if not groups:
                continue
            for name, value in tile.items():
                setattr(record, name, value)
            indices = [index for group in groups for index in group]
            try:
                apply('EXISTING', groups, indices)
            except ValueError as error:
                if 'Existing UVs' not in str(error):
                    raise
                apply('UNFOLD', groups, indices)
    except Exception:
        rollback_shared_blends(journal)
        raise
    finally:
        for name, value in kept.items():
            setattr(record, name, value)
    bm = bmesh.from_edit_mesh(mesh)
    bm.faces.ensure_lookup_table()
    layer = path_layer(mesh, bm)
    if gone:
        stored = edit_blend_layers(mesh, bm)
        patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
        factor = bm.loops.layers.uv.get(SHARED_FACTOR_UV)
        previous = bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL)
        for index in gone:
            face = bm.faces[index]
            if patch is not None and face[patch]:
                clear_face_blend(face, stored, patch, factor, previous)
    for index in scope:
        if index in protected_border or (index in hidden and mark(index) != PAINTED):
            continue
        value = PAINTED if mark(index) == PAINTED else BORDER if index in border_set else 0
        face = bm.faces[index]
        if face[layer] != value and (value or face[layer] in (PAINTED, BORDER)):
            face[layer] = value
        if value:
            base[index] = value
        else:
            base.pop(index, None)
    if session is not None and not refreshing_selection:
        session.update(bm=bm, faces=len(bm.faces), marks=base, changed=True)
    bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    tag_redraw_view3d()
    return len(fill), len(border), skipped


def _report_result(operator, painted, border, verb='Painted'):
    if painted or border:
        operator.report({'INFO'}, f'{verb} {painted} path face{"s" if painted != 1 else ""} '
                                  f'and {border} border face{"s" if border != 1 else ""}')


class MESH_OT_sprotile_path_from_selection(bpy.types.Operator):
    """Paint or clear faces, or update paths with the current tile B and edge settings"""
    bl_idname = 'mesh.sprotile_path_selection'
    bl_label = 'Path from Selection'
    bl_options = {'REGISTER', 'UNDO'}
    action: EnumProperty(items=[('ADD', 'Paint', 'Make the selected faces part of the path'),
                                ('REMOVE', 'Clear', 'Take the selected faces out of the path'),
                                ('REFRESH', 'Update All Paths', 'Update every Path Brush trail on the active mesh'),
                                ('REFRESH_SELECTED', 'Update Selected Paths', 'Update the trails touching the selection')],
                         default='ADD', options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        if properties.action == 'REFRESH_SELECTED':
            return 'Select a centre or border face to update the whole connected trail with B, Style and Feather'
        if properties.action == 'REFRESH':
            return 'Apply B, Style and Feather to every Path Brush trail on the active mesh, including unselected trails'
        if properties.action == 'REMOVE':
            return 'Take the selected faces out of the path and update the surrounding borders'
        return 'Paint the selected faces with B and blend the surrounding ground into the path'

    @classmethod
    def poll(cls, context):
        if not is_editable_mesh(context.active_object):
            cls.poll_message_set('Enter Edit Mode on a mesh first')   # shown in the greyed-out button's tooltip
            return False
        return True

    def execute(self, context):
        obj = context.active_object
        selected = []
        if self.action != 'REFRESH':
            # Newly made faces can still have index -1. update_path indexes the same order.
            bm = bmesh.from_edit_mesh(obj.data)
            selected = [index for index, face in enumerate(bm.faces) if face.select and not face.hide]
            if not selected:
                self.report({'WARNING'}, 'Select faces first')
                return {'CANCELLED'}
        try:
            painted, border, skipped = update_path(
                context, obj, add=selected if self.action == 'ADD' else (),
                remove=selected if self.action == 'REMOVE' else (), refresh=self.action == 'REFRESH',
                refresh_selected=selected if self.action == 'REFRESH_SELECTED' else None)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        if skipped:
            self.report({'WARNING'}, f'{skipped} selected face{"s" if skipped != 1 else ""} left out: no area, or a '
                        'material without the atlas B comes from')
        if self.action == 'REMOVE':
            self.report({'INFO'}, 'Path cleared from the selection')
        elif not (painted or border):
            self.report({'INFO'}, 'Nothing changed: those faces are already part of the path'
                        if self.action == 'ADD' else 'There is no path on this mesh yet')
        else:
            _report_result(self, painted, border, 'Painted' if self.action == 'ADD' else 'Updated')
        return {'FINISHED'}


def editable_hit(bvh, matrix, occluders, origin, direction):
    """The face of the edited mesh a view ray reaches first, or None when it misses or another visible object is
    in front (as the Paint Tiles brush checks)."""
    inverse = matrix.inverted_safe()
    local_direction = inverse.to_3x3() @ direction
    if local_direction.length_squared == 0:
        return None
    location, _normal, index, _distance = bvh.ray_cast(inverse @ origin, local_direction.normalized())
    if location is None:
        return None
    distance = ((matrix @ location) - origin).length
    for occluder in occluders:
        blocked = occluder.distance(origin, direction)
        if blocked is not None and blocked < distance - max(1e-6, distance * 1e-7):
            return None
    return index


class MESH_OT_sprotile_path_brush(bpy.types.Operator):
    """Drag over faces to paint them with tile B; Ctrl-drag erases. Each stroke is its own Undo step.
    Right-click, Enter or Esc finishes"""
    bl_idname = 'mesh.sprotile_path_brush'
    bl_label = 'Path Brush'
    bl_options = {'REGISTER', 'UNDO', 'BLOCKING'}

    @classmethod
    def poll(cls, context):
        if not is_editable_mesh(context.active_object):
            cls.poll_message_set('Enter Edit Mode on a mesh first')
            return False
        return context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        if context.scene.sprotile_blend_b.image is None:
            self.report({'WARNING'}, 'Capture B first: the tile the path is made of')
            return {'CANCELLED'}
        if is_quad_view(context.area):
            self.report({'WARNING'}, 'The Path Brush does not work in Quad View; switch back to one view (Ctrl Alt Q)')
            return {'CANCELLED'}
        self.obj = context.active_object
        self.obj_name = self.obj.name
        self.area = context.area
        self.region = get_window_region(context.area)
        self.rv3d = get_region_3d(context.area)
        if self.region is None or self.rv3d is None:
            self.report({'WARNING'}, 'Use the Path Brush in a single 3D Viewport')
            return {'CANCELLED'}
        self.mouse = (event.mouse_x - self.region.x, event.mouse_y - self.region.y)
        self.over_ui = False
        self.stroke, self.pending, self.erasing, self.painting, self.total = set(), set(), False, False, 0
        # The faces the next dab would take (world-space corners), shown while the mouse hovers.
        self.hover, self.hover_erase = [], False
        # Undo: every finished stroke is pushed as a step of its own (unsaved: changes not pushed yet). Ctrl+Z
        # inside the brush only steps back through the strokes of this session (steps), and Ctrl+Shift+Z forward
        # again (undone); the brush never lets an Undo reach back before it started.
        self.unsaved, self.steps, self.undone = False, 0, 0
        self.last_apply = 0.0
        self.stop_requested = False
        self.bvh, self.bvh_faces, self.bm, self.cull, self.session = None, (), None, {}, {}
        self.build_bvh()
        # Other visible objects block the brush, as they do for Paint Tiles.
        self.occluders = _brush_scene_occluders(context, self.area, [SimpleNamespace(obj=self.obj)])
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.draw_brush, (), 'WINDOW', 'POST_PIXEL')
        # Registered like Paint Tiles, so loading a file or disabling Sprotile mid-stroke cleans up.
        _brush_draw_handles.append(self.handle)
        _active_brush_operators.append(self)
        context.window_manager.modal_handler_add(self)
        context.area.header_text_set('Path Brush: drag to paint B, Ctrl-drag to erase, [ and ] size, '
                                     'Ctrl+Z undoes a stroke; Right-click, Enter or Esc to finish')
        return {'RUNNING_MODAL'}

    def find_object(self, context):
        """The object being painted. An Undo can replace Blender's data under the brush, which leaves the old
        reference dead; the object is then found again by name."""
        try:
            self.obj.name
            return self.obj
        except AttributeError:
            return None
        except ReferenceError:
            pass
        obj = context.active_object
        if obj is None or obj.type != 'MESH' or obj.name != self.obj_name:
            obj = None
        self.obj, self.bm, self.bvh_faces = obj, None, ()
        self.session.clear()
        return obj

    def build_bvh(self):
        """The tree the brush casts its rays into: the visible faces only, so a hidden face never blocks it."""
        bm = bmesh.from_edit_mesh(self.obj.data)
        bm.faces.ensure_lookup_table()
        bm.faces.index_update()
        self.bm = bm
        self.bvh, self.bvh_faces = visible_face_bvh(bm)

    def cleanup(self, context=None):
        handle = getattr(self, 'handle', None)
        if handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
            except Exception:
                pass
            if handle in _brush_draw_handles:
                _brush_draw_handles.remove(handle)
            self.handle = None
        if self in _active_brush_operators:
            _active_brush_operators.remove(self)
        if getattr(self, 'area', None) is not None:
            try:
                self.area.header_text_set(None)
            except (ReferenceError, RuntimeError, AttributeError):
                pass
        self.occluders = []
        tag_redraw_view3d()

    def finish(self, context):
        self.cleanup(context)

    def cancel(self, context):
        self.cleanup(context)

    def modal(self, context, event):
        try:
            return self._modal(context, event)
        except Exception as error:   # never leave the viewport stuck in a modal state
            self.cleanup(context)
            self.report({'WARNING'}, f'Path Brush stopped: {error}')
            return self.result()

    def result(self):
        """FINISHED makes Blender push an Undo step, so it is returned only for changes no stroke step holds yet."""
        return {'FINISHED'} if self.unsaved else {'CANCELLED'}

    def push_stroke(self):
        """Give the stroke that just ended its own Undo step."""
        if not self.unsaved:
            return
        keep_undo_in_step()
        try:
            bpy.ops.ed.undo_push(message='Path Brush Stroke')
        except Exception:
            return   # the step is pushed when the brush finishes instead
        self.unsaved, self.steps, self.undone = False, self.steps + 1, 0

    def _modal(self, context, event):
        obj = self.find_object(context)
        if (self.stop_requested or obj is None or obj.mode != 'EDIT' or not area_is_alive(self.area)):
            self.cleanup(context)
            return self.result()
        if event.type in {'MIDDLEMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM'} \
                or event.type.startswith('NDOF'):
            return {'PASS_THROUGH'}
        if event.type in {'RIGHTMOUSE', 'ESC', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            self.flush(context)
            self.cleanup(context)
            return self.result()
        if event.type == 'Z' and event.value == 'PRESS' and event.ctrl and not event.alt and not self.painting:
            # Blender's own Undo and Redo run, but only across the strokes of this brush session: those are Edit
            # Mode steps of this mesh. An Undo from before the brush started could replace the objects under it.
            redo = event.shift
            if (self.undone if redo else self.steps) > 0:
                self.steps += 1 if redo else -1
                self.undone += -1 if redo else 1
                self.session.clear()   # the mesh is about to change under the brush
                self.hover = []
                return {'PASS_THROUGH'}
            self.report({'INFO'}, 'Nothing more to redo' if redo else
                        'No stroke left to undo here; finish the brush (Enter) to undo earlier work')
            return {'RUNNING_MODAL'}
        if event.type in {'LEFT_BRACKET', 'RIGHT_BRACKET'} and event.value == 'PRESS':
            scene = context.scene
            scene.sprotile_brush_radius = max(2, scene.sprotile_brush_radius * (0.8 if event.type == 'LEFT_BRACKET' else 1.25))
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type in {'MOUSEMOVE', 'LEFTMOUSE'}:
            self.mouse = (event.mouse_x - self.region.x, event.mouse_y - self.region.y)
            # The sidebar and toolbar can overlap the view: the brush never paints through them.
            self.over_ui = (visible_overlap_region(self.area, event.mouse_x, event.mouse_y) is not None
                            or not (0 <= self.mouse[0] < self.region.width and 0 <= self.mouse[1] < self.region.height))
        if event.type == 'MOUSEMOVE':
            if self.painting and not self.over_ui:
                self.collect(context)
            self.update_hover(context, event.ctrl)
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS':
                if self.over_ui:
                    return {'PASS_THROUGH'}   # a click on the sidebar or a header still works
                self.painting, self.erasing, self.stroke = True, event.ctrl, set()
                self.hover = []
                self.collect(context)
            elif event.value == 'RELEASE' and self.painting:
                self.painting = False
                self.flush(context)
                self.stroke = set()
                self.push_stroke()
                self.update_hover(context, event.ctrl)
            elif event.value == 'RELEASE':
                return {'PASS_THROUGH'}   # the end of a click that began on the sidebar or a header: theirs
            return {'RUNNING_MODAL'}
        return {'RUNNING_MODAL'}

    def update_hover(self, context, erase=False):
        """Remember the faces a click here would take, for draw_brush to show. Nothing while a stroke runs (the
        stroke shows itself) or over the sidebar."""
        self.hover, self.hover_erase = [], bool(erase)
        if self.painting or self.over_ui:
            return
        try:
            faces = self.faces_under_brush(context)
            matrix = self.obj.matrix_world
            self.hover = [[matrix @ vert.co for vert in self.bm.faces[index].verts] for index in sorted(faces)]
        except Exception:
            self.hover = []   # a preview must never stop the brush

    def faces_under_brush(self, context):
        from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_origin_3d, region_2d_to_vector_3d
        from mathutils import Vector
        region, rv3d = self.region, self.rv3d
        matrix = self.obj.matrix_world
        mouse = Vector(self.mouse)
        if not (0 <= mouse.x < region.width and 0 <= mouse.y < region.height):
            return set()
        bm = bmesh.from_edit_mesh(self.obj.data)
        if bm is not self.bm or not self.bvh_faces or not self.bvh_faces[0].is_valid:
            self.build_bvh()   # the edit mesh was replaced under the brush (an Undo): look at the new one
            bm = self.bm
        bm.faces.ensure_lookup_table()
        radius = context.scene.sprotile_brush_radius
        # Every ray goes through the brush circle, so only objects near it on screen can block one.
        occluders = occluders_near(self.occluders, region, rv3d, mouse.x, mouse.y, radius + 2.0, self.cull,
                                   location_3d_to_region_2d)
        faces = self.bvh_faces

        def hit(point2d):
            origin = region_2d_to_origin_3d(region, rv3d, point2d)
            direction = region_2d_to_vector_3d(region, rv3d, point2d)
            if origin is None or direction is None:
                return None
            found = editable_hit(self.bvh, matrix, occluders, origin, direction)
            if found is None or not 0 <= found < len(faces):
                return None
            return faces[found].index
        first = hit(mouse)
        if first is None or first >= len(bm.faces) or bm.faces[first].hide:
            return set()
        found, queue = {first}, [first]
        while queue and len(found) < STROKE_FACE_LIMIT:
            face = bm.faces[queue.pop()]
            for edge in face.edges:
                for other in edge.link_faces:
                    if other.index in found or other.hide:
                        continue
                    centre = location_3d_to_region_2d(region, rv3d, matrix @ other.calc_center_median())
                    if centre is None or (centre - mouse).length > radius:
                        continue
                    if hit(centre) != other.index:
                        continue   # behind something
                    found.add(other.index)
                    queue.append(other.index)
        return {index for index in found if not bm.faces[index].hide}

    def collect(self, context):
        new = self.faces_under_brush(context) - self.stroke
        if new:
            self.stroke |= new
            self.pending |= new
        # Paint as the brush moves, in batches no more often than APPLY_INTERVAL: each batch rewrites the faces
        # around it, which takes a moment on a large level mesh.
        if self.pending and time.monotonic() - self.last_apply >= APPLY_INTERVAL:
            self.flush(context)

    def flush(self, context):
        if self.pending:
            faces, self.pending = self.pending, set()
            self.apply(context, faces)
            self.last_apply = time.monotonic()

    def apply(self, context, faces):
        if self.erasing:
            painted, border, _skipped = update_path(context, self.obj, remove=faces, session=self.session)
        else:
            painted, border, _skipped = update_path(context, self.obj, add=faces, session=self.session)
        self.total += painted + border + (len(faces) if self.erasing else 0)
        # update_path says in the session whether it changed the mesh (erasing a lone face blends nothing new).
        self.unsaved = self.unsaved or bool(self.session.pop('changed', False))

    def draw_brush(self):
        try:
            import gpu
            from gpu_extras.batch import batch_for_shader
            context = bpy.context
            if (context.area != self.area or context.region is None or context.region.type != 'WINDOW'
                    or self.over_ui):
                return
            x, y = self.mouse
            radius = context.scene.sprotile_brush_radius
            shader = gpu.shader.from_builtin('UNIFORM_COLOR')
            gpu.state.blend_set('ALPHA')
            shader.bind()
            if self.hover and not self.painting:
                from bpy_extras.view3d_utils import location_3d_to_region_2d
                triangles = []
                for corners in self.hover:
                    points = [location_3d_to_region_2d(context.region, self.rv3d, corner) for corner in corners]
                    if any(point is None for point in points):
                        continue
                    for second, third in zip(points[1:], points[2:]):
                        triangles += [points[0], second, third]
                if triangles:
                    shader.uniform_float('color', (1.0, .35, .25, .28) if self.hover_erase else (.55, .9, 1.0, .28))
                    batch_for_shader(shader, 'TRIS', {'pos': triangles}).draw(shader)
            colour = (1.0, .35, .25, .8) if self.erasing and self.painting else (.55, .9, 1.0, .8)
            shader.uniform_float('color', colour)
            batch_for_shader(shader, 'LINE_STRIP', {'pos': circle_points(x, y, radius)}).draw(shader)
            gpu.state.blend_set('NONE')
            if status_enabled(context):
                draw_status(path_status(context.scene, self.erasing and self.painting), context.region.width)
        except Exception:
            pass


def draw_path_brush_controls(layout, context):
    """Quick start controls for painting and updating paths."""
    box = layout.box()
    row = box.row()
    row.scale_y = 1.4
    row.operator('mesh.sprotile_path_brush', text='Path Brush', icon='BRUSH_DATA')
    draw_blocker(box, action_blocker(context, 'path_brush'))
    row = box.row(align=True)
    row.operator('mesh.sprotile_path_selection', text='Paint Selected').action = 'ADD'
    row.operator('mesh.sprotile_path_selection', text='Clear Selected').action = 'REMOVE'
    box.operator('mesh.sprotile_path_selection', text='Reapply B to Selected Paths',
                 icon='RESTRICT_SELECT_OFF').action = 'REFRESH_SELECTED'
    box.operator('mesh.sprotile_path_selection', text='Reapply B to All Paths', icon='FILE_REFRESH').action = 'REFRESH'
    box.prop(context.scene, 'sprotile_brush_radius', text='Brush Size')


# Names from other Sprotile modules, used when functions run. Imported after this module's own
# definitions so that modules which use each other can load (see __init__.py).
from .draw import circle_points, tag_redraw_view3d
from .tiles import atlas_node_from_material, is_editable_mesh
from .picker import area_is_alive, get_region_3d, get_window_region, is_quad_view, visible_overlap_region
from .core import _active_brush_operators, _brush_draw_handles, keep_undo_in_step
from .hints import action_blocker, draw_blocker, draw_status, path_status, status_enabled
from .brush import _brush_scene_occluders, occluders_near, visible_face_bvh
from .blend_settings import BLEND_ORIGINAL_MATERIAL, BLEND_TILE_FIELDS, PATH_PAINT_ATTRIBUTE, SHARED_FACTOR_UV, SHARED_PATCH_ID
from .blend_storage import edit_blend_layers, restore_base_tile
from .blend_shared import apply_shared_texture_blend, rollback_shared_blends
from .blend_plan import tile_domain, validated_blend_tile
from .blend_recipes import sampled_uv_transforms
from .presets import tile_as_sample
