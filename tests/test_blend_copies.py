"""Pipette, Copy Blend and the features around them, in situations real level work produces (5.13.2 audit).

Duplicated (Shift+D) and joined blends, partly replaced blends, subdivided and cut patches, every blend style,
plain tiles in every turn and flip, patch-mapped tiles, presets, Remove Blend, Per Face switching and Prepare UVs.

blender -b --factory-startup --python-exit-code 1 --python tests/test_blend_copies.py [-- <out.json>]

Each case prints PASS / FAIL / NOTE with what it saw. FAIL means Sprotile did something a user would call wrong:
copied or sampled a different tile or blend than the face shows, or changed faces that weren't selected. NOTE
records known behaviour that is by design.
"""
import sys, json, math, traceback
from pathlib import Path
import bpy, bmesh

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sprotile_loader
addon = sprotile_loader.load('sprotile_audit')
addon.register()
OUT = sys.argv[sys.argv.index('--') + 1] if '--' in sys.argv else str(HERE / 'blend_copies_results.json')
scene = bpy.context.scene
RESULTS = []


def record(name, status, detail=''):
    RESULTS.append(dict(case=name, status=status, detail=str(detail)[:600]))
    print(f'AUDIT {status}: {name}: {detail}')


# ---------------------------------------------------------------- fixtures

def atlas_image():
    img = bpy.data.images.get('Audit atlas')
    if img: return img
    img = bpy.data.images.new('Audit atlas', 256, 256)
    img.colorspace_settings.name = 'Non-Color'
    px = []
    for y in range(256):
        for x in range(256):
            c, r = x // 64, y // 64
            px += [c / 3, r / 3, ((x // 8 + y // 8) % 2) * .5 + .2, 1]
    img.pixels.foreach_set(px)
    return img


def atlas_material(img, name='Audit atlas mat'):
    mat = bpy.data.materials.new(name); mat.use_nodes = True
    nt = mat.node_tree; nt.nodes.clear()
    tex = nt.nodes.new('ShaderNodeTexImage'); tex.image = img; tex.interpolation = 'Closest'
    emit = nt.nodes.new('ShaderNodeEmission'); out = nt.nodes.new('ShaderNodeOutputMaterial')
    nt.links.new(tex.outputs['Color'], emit.inputs[0]); nt.links.new(emit.outputs[0], out.inputs[0])
    nt.nodes.active = tex
    return mat


def leave():
    if bpy.context.object and bpy.context.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')


def reset():
    leave()
    for o in list(bpy.data.objects): bpy.data.objects.remove(o)
    for m in list(bpy.data.meshes): bpy.data.meshes.remove(m)
    for m in list(bpy.data.materials): bpy.data.materials.remove(m)
    scene.sprotile_tile_size = 64; scene.sprotile_tile_mode = 'FULL'
    scene.sprotile_rotation = '0'; scene.sprotile_flip_u = scene.sprotile_flip_v = False
    scene.sprotile_use_uv_inset = True; scene.sprotile_uv_inset_px = .25
    scene.sprotile_patch_projection = 'SURFACE'; scene.sprotile_patch_fit = 'FILL'
    scene.sprotile_blend_material_mode = 'SHARED'; scene.sprotile_blend_settings_source = 'NEW'
    c = scene.sprotile_blend_defaults
    c.edge_style = 'PLAIN'; c.direction = 'LEFT_RIGHT'; c.position = .5; c.feather_percent = 30
    c.smooth = True; c.path = False; c.tiles = 'PATCH'; c.opacity = 100


def grid(name, nx=4, ny=3, offset=(0, 0, 0), mat=None):
    me = bpy.data.meshes.new(name)
    verts = [(x + offset[0], y + offset[1], offset[2]) for y in range(ny + 1) for x in range(nx + 1)]
    faces = [(y*(nx+1)+x, y*(nx+1)+x+1, (y+1)*(nx+1)+x+1, (y+1)*(nx+1)+x) for y in range(ny) for x in range(nx)]
    me.from_pydata(verts, [], faces)
    me.uv_layers.new(name='UVMap')
    obj = bpy.data.objects.new(name, me); scene.collection.objects.link(obj)
    me.materials.append(mat)
    return obj


def edit(objs, active=None):
    leave(); bpy.ops.object.select_all(action='DESELECT')
    for o in objs: o.select_set(True)
    bpy.context.view_layer.objects.active = active or objs[0]
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)


def select(obj, indices, active=None):
    bm = bmesh.from_edit_mesh(obj.data); bm.faces.ensure_lookup_table()
    for f in bm.faces: f.select_set(f.index in indices)
    bm.faces.active = bm.faces[active if active is not None else indices[0]] if indices else None
    bmesh.update_edit_mesh(obj.data)
    return bm


def map_tile(col, row, mode='FULL', rot='0', fu=False, fv=False, how='PER_FACE'):
    scene.sprotile_tile_mode = mode; scene.sprotile_active_col = col; scene.sprotile_active_row = row
    scene.sprotile_rotation = rot; scene.sprotile_flip_u = fu; scene.sprotile_flip_v = fv
    if how == 'PER_FACE':
        r = bpy.ops.mesh.sprotile_map_selected(mapping_mode='PER_FACE')
    else:
        r = bpy.ops.mesh.sprotile_map_patch()
    assert r == {'FINISHED'}, r


def capture(slot, col, row, rot='0', fu=False, fv=False, mode='FULL'):
    scene.sprotile_tile_mode = mode; scene.sprotile_active_col = col; scene.sprotile_active_row = row
    scene.sprotile_rotation = rot; scene.sprotile_flip_u = fu; scene.sprotile_flip_v = fv
    addon.capture_blend_tile(scene, slot, atlas_image())
    scene.sprotile_rotation = '0'; scene.sprotile_flip_u = scene.sprotile_flip_v = False


def apply_blend(**settings):
    scene.sprotile_blend_settings_source = 'NEW'
    c = scene.sprotile_blend_defaults
    for k, v in settings.items(): setattr(c, k, v)
    r = bpy.ops.mesh.sprotile_apply_blend()
    assert r == {'FINISHED'}, r


def pipette():
    return bpy.ops.mesh.sprotile_pipette()


def picked():
    return (scene.sprotile_tile_mode, scene.sprotile_active_col, scene.sprotile_active_row,
            scene.sprotile_rotation, scene.sprotile_flip_u, scene.sprotile_flip_v)


def layers(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    return bm, addon.edit_blend_layers(obj.data, bm)


def corner(loop, layer):
    return tuple(addon.corner_uv(loop, layer))


def face_uvs(obj, idx, role):
    bm, st = layers(obj); bm.faces.ensure_lookup_table()
    layer = {'A': st.a, 'B': st.b, 'MASK': st.mask, 'BASE': st.base, 'FACTOR': bm.loops.layers.uv.get('SprotileBlend_Factor'),
             'EDGE': bm.loops.layers.uv.get('SprotileBlend_Edge')}[role]
    if layer is None: return None
    return [tuple(round(v, 5) for v in corner(l, layer)) for l in bm.faces[idx].loops]


def patch_ids(obj):
    bm = bmesh.from_edit_mesh(obj.data); lay = bm.faces.layers.int.get(addon.SHARED_PATCH_ID)
    return [f[lay] if lay else 0 for f in bm.faces]


def snapshot(obj, idxs, roles=('A', 'B', 'FACTOR')):
    return {r: [face_uvs(obj, i, r) for i in idxs] for r in roles}


def close(a, b, tol=2e-5):
    if a is None or b is None: return a == b
    fa = [v for face in a for uv in face for v in uv]; fb = [v for face in b for uv in face for v in uv]
    return len(fa) == len(fb) and all(abs(x - y) <= tol for x, y in zip(fa, fb))


def case(fn):
    try:
        reset(); fn()
    except Exception:
        record(fn.__name__, 'ERROR', traceback.format_exc(limit=4))
    return fn


# ---------------------------------------------------------------- plain tile pipette

@case
def plain_per_face_roundtrip():
    mat = atlas_material(atlas_image()); obj = grid('Plain', 4, 3, mat=mat); edit([obj])
    plan = []
    modes = ['FULL', 'HALF_WIDE', 'HALF_TALL']
    for i in range(12):
        mode = modes[i % 3]; col = i % 4; row = (i // 4) % (4 if mode != 'HALF_WIDE' else 8)
        if mode == 'HALF_WIDE': row = (i // 4) % 8
        if mode == 'HALF_TALL': col = i % 8
        rot = ('0', '90', '180', '270')[i % 4]; fu = bool(i & 1); fv = bool(i & 2)
        select(obj, [i]); map_tile(col, row, mode, rot, fu, fv)
        plan.append((mode, col, row, rot, fu, fv))
    bad, equivalent = [], 0
    probe = grid('Probe', 1, 1, offset=(0, -3, 0), mat=mat)
    for i, want in enumerate(plan):
        leave(); edit([obj]); select(obj, [i]); scene.sprotile_active_col = 3; scene.sprotile_rotation = '0'
        r = pipette(); got = picked()
        if r != {'FINISHED'}: bad.append((i, want, got, r)); continue
        if got == want: continue
        # Another name for the same placement (180° + flip V is flip U): map both onto a probe face and compare.
        leave(); edit([probe]); select(probe, [0]); map_tile(got[1], got[2], got[0], *got[3:]); a = face_uvs(probe, 0, 'A')
        map_tile(want[1], want[2], want[0], *want[3:]); b = face_uvs(probe, 0, 'A')
        if close([a], [b]): equivalent += 1
        else: bad.append((i, want, got))
    record('plain tile: 12 faces, Full/Half, every turn and flip', 'FAIL' if bad else 'PASS',
           bad or f'12/12 map back identically ({equivalent} read as an equivalent turn + flip)')


@case
def plain_active_face_wins():
    mat = atlas_material(atlas_image()); obj = grid('Plain', 4, 1, mat=mat); edit([obj])
    for i in range(4):
        select(obj, [i]); map_tile(i, 1)
    select(obj, [0, 1, 2, 3], active=2); pipette()
    ok = picked()[1:3] == (2, 1)
    record('plain tile: four selected, the active one is sampled', 'PASS' if ok else 'FAIL', picked())
    # The active face was deselected (box-deselect): one other face left selected.
    bm = select(obj, [1]); bm.faces.active = bm.faces[3]; bm.faces[3].select_set(False); bmesh.update_edit_mesh(obj.data)
    pipette(); ok = picked()[1:3] == (1, 1)
    record('plain tile: stale active face is ignored', 'PASS' if ok else 'FAIL', picked())


@case
def plain_patch_mapped():
    mat = atlas_material(atlas_image()); obj = grid('Patch', 3, 3, mat=mat); edit([obj])
    out = {}
    for mode, col, row in (('FULL', 2, 1), ('HALF_WIDE', 1, 5), ('HALF_TALL', 5, 2)):
        select(obj, list(range(9))); map_tile(col, row, mode, how='PATCH')
        res = []
        for i in range(9):
            select(obj, [i]); scene.sprotile_tile_mode = 'FULL'; scene.sprotile_active_col = 0; scene.sprotile_active_row = 0
            r = pipette(); res.append((r == {'FINISHED'}, picked()[:3]))
        wrong = [(i, g) for i, (ok, g) in enumerate(res) if ok and g != (mode, col, row)]
        refused = [i for i, (ok, g) in enumerate(res) if not ok]
        out[mode] = dict(wrong=wrong, refused=refused)
    bad = any(v['wrong'] for v in out.values())
    record('plain tile: one tile mapped as a 3x3 patch, pipette each ninth', 'FAIL' if bad else 'PASS', out)


# ---------------------------------------------------------------- blends

def blend_pair():
    """Source grid at x 0..4 and an identical target grid at y 10."""
    img = atlas_image(); mat = atlas_material(img)
    src = grid('Source', 4, 3, mat=mat); dst = grid('Target', 4, 3, offset=(0, 10, 0), mat=mat)
    edit([src]); select(src, list(range(12))); map_tile(0, 0)
    leave(); edit([dst]); select(dst, list(range(12))); map_tile(0, 0)
    leave(); edit([src])
    return src, dst


VARIANTS = [
    ('straight, angle 37°', dict(direction='ANGLE', angle=.65, position=.4), ('A', 1, 2, '90', True, False), ('B', 3, 0, '0', False, True)),
    ('grass edge', dict(edge_style='GRASS', direction='BOTTOM_TOP'), ('A', 2, 2, '0', False, False), ('B', 1, 3, '180', False, False)),
    ('snow drift', dict(edge_style='SNOW', direction='TOP_BOTTOM'), ('A', 0, 3, '270', False, False), ('B', 2, 1, '0', True, True)),
    ('overlay 60%', dict(edge_style='OVERLAY', opacity=60), ('A', 3, 3, '0', False, False), ('B', 0, 1, '90', False, False)),
    ('path', dict(path=True, path_width_percent=40, direction='LEFT_RIGHT'), ('A', 1, 1, '0', False, False), ('B', 3, 2, '0', False, False)),
    ('Per Face tiles', dict(tiles='FACE', direction='BOTTOM_TOP'), ('A', 2, 0, '90', False, False), ('B', 0, 2, '0', False, False)),
]


@case
def blend_copy_roundtrip():
    for label, settings, a, b in VARIANTS:
        reset(); src, dst = blend_pair()
        faces = [1, 2, 5, 6, 9, 10]
        select(src, faces)
        capture(*a); capture(*b); apply_blend(**settings)
        roles = ('A', 'B', 'FACTOR') + (('EDGE',) if settings.get('edge_style') in ('GRASS', 'SNOW') else ())
        source = snapshot(src, faces, roles)
        # Scramble the picker and New Blend so nothing leaks from the setup.
        capture('A', 3, 3); capture('B', 3, 3); scene.sprotile_blend_defaults.position = .9
        select(src, [faces[3]]); r = pipette()
        if r != {'FINISHED'}:
            record(f'blend copy: {label}', 'FAIL', f'pipette refused: {r}'); continue
        leave(); edit([dst]); select(dst, faces); r2 = bpy.ops.mesh.sprotile_apply_blend()
        target = snapshot(dst, faces, roles)
        diff = [role for role in roles if not close(source[role], target[role])]
        record(f'blend copy: {label}', 'FAIL' if diff or r2 != {'FINISHED'} else 'PASS',
               f'differs in {diff}' if diff else 'A, B and factor identical on the twin')


@case
def blend_pipette_sets_picker():
    src, dst = blend_pair(); select(src, [1, 2]); capture('A', 2, 1); capture('B', 1, 2); apply_blend()
    select(src, [0]); map_tile(3, 3)       # an unrelated plain tile elsewhere
    scene.sprotile_active_col, scene.sprotile_active_row = 3, 3
    select(src, [1]); pipette()
    note = f'after pipetting the blend the picker\'s current tile is {picked()[1:3]}; A was (2, 1)'
    record('blend pipette: the picker follows tile A', 'FAIL' if picked()[1:3] != (2, 1) else 'PASS', note)


@case
def blend_after_turn_textures():
    src, dst = blend_pair(); faces = [1, 2, 5, 6]; select(src, faces)
    capture('A', 1, 1); capture('B', 2, 2); apply_blend(direction='LEFT_RIGHT')
    select(src, [faces[0]]); assert bpy.ops.mesh.sprotile_turn_blend_texture(slot='B', action='CW') == {'FINISHED'}
    source = snapshot(src, faces)
    select(src, [faces[2]]); r = pipette()
    leave(); edit([dst]); select(dst, faces); bpy.ops.mesh.sprotile_apply_blend()
    ok = r == {'FINISHED'} and all(close(source[k], snapshot(dst, faces)[k]) for k in source)
    record('blend copy after Turn Textures on B', 'PASS' if ok else 'FAIL', r)


@case
def blend_partly_reapplied():
    src, dst = blend_pair(); select(src, [0, 1, 2, 3])
    capture('A', 1, 0); capture('B', 2, 0); apply_blend(position=.3)
    first = snapshot(src, [0, 1])
    select(src, [2, 3]); capture('A', 0, 2); capture('B', 3, 1); apply_blend(position=.7)
    select(src, [0]); r = pipette()
    leave(); edit([dst]); select(dst, [0, 1]); bpy.ops.mesh.sprotile_apply_blend()
    same = close(first['A'], snapshot(dst, [0, 1])['A']) and close(first['B'], snapshot(dst, [0, 1])['B'])
    record('blend copy: the half of a blend left after another blend replaced its other half',
           'PASS' if r == {'FINISHED'} and same else 'NOTE',
           f'pipette {r}; copy matches the remaining half: {same} (the copy is the whole original blend, by design)')


@case
def separate_material_copy():
    src, dst = blend_pair(); scene.sprotile_blend_material_mode = 'SEPARATE'
    faces = [5, 6, 9, 10]; select(src, faces); capture('A', 2, 3); capture('B', 0, 0); apply_blend(direction='BOTTOM_TOP')
    source = snapshot(src, faces, ('A', 'B'))
    select(src, [faces[1]]); r = pipette()
    leave(); edit([dst]); select(dst, faces); bpy.ops.mesh.sprotile_apply_blend()
    ok = r == {'FINISHED'} and all(close(source[k], snapshot(dst, faces, ('A', 'B'))[k]) for k in source)
    record('blend copy: Separate Material', 'PASS' if ok else 'FAIL', r)


# ---------------------------------------------------------------- after ordinary mesh edits

@case
def duplicated_blend():
    """Shift+D on blended faces copies their patch id. Do later edits stay on the faces you select?"""
    src, dst = blend_pair(); select(src, [0, 1])
    capture('A', 1, 1); capture('B', 2, 2); apply_blend(position=.5)
    bm = select(src, [0, 1])
    geom = [f for f in bm.faces if f.select]
    dup = bmesh.ops.duplicate(bm, geom=geom)
    new_faces = [g for g in dup['geom'] if isinstance(g, bmesh.types.BMFace)]
    bmesh.ops.translate(bm, verts=[g for g in dup['geom'] if isinstance(g, bmesh.types.BMVert)], vec=(0, 5, 0))
    bmesh.update_edit_mesh(src.data); bm.faces.ensure_lookup_table(); bm.faces.index_update()
    new_idx = [f.index for f in new_faces]
    ids = patch_ids(src)
    shared_id = ids[0] == ids[new_idx[0]] != 0
    record('duplicate (Shift+D) of a blend: same patch id as the original', 'NOTE' if shared_id else 'PASS',
           f'original id {ids[0]}, duplicate id {ids[new_idx[0]]}')
    before = snapshot(src, [0, 1], ('A', 'B', 'FACTOR'))
    # Live-edit the duplicate only.
    select(src, new_idx); scene.sprotile_blend_settings_source = 'ACTIVE'; controls = addon.active_blend_settings(bpy.context)
    controls.position = .2
    after = snapshot(src, [0, 1], ('A', 'B', 'FACTOR'))
    changed = not close(before['FACTOR'], after['FACTOR'])
    record('duplicate, not yet separated: Edit Blend on the copy also changes the original', 'NOTE' if changed else 'PASS',
           'expected until the copies are separated; the panel now warns and offers Separate Blend Copies' if changed else 'original untouched')
    select(src, new_idx[:1]); bpy.ops.mesh.sprotile_turn_blend_texture(slot='A', action='CW')
    after2 = snapshot(src, [0, 1], ('A',))
    turned = not close(after['A'], after2['A'])
    record('duplicate: Turn Textures on the copy also turns the original', 'FAIL' if turned else 'PASS',
           'original A turned' if turned else 'original untouched')
    select(src, [0]); r = pipette()
    record('duplicate: pipette on the original afterwards', 'PASS' if r == {'FINISHED'} else 'FAIL', r)


def patch_ids_obj(obj):
    lay = obj.data.attributes.get(addon.SHARED_PATCH_ID)
    return [d.value for d in lay.data] if lay else []


@case
def joined_objects():
    img = atlas_image(); mat = atlas_material(img)
    one = grid('One', 2, 1, mat=mat); two = grid('Two', 2, 1, offset=(0, 4, 0), mat=mat)
    for obj, (a, b) in ((one, ((1, 0), (2, 0))), (two, ((0, 3), (3, 3)))):
        leave(); edit([obj]); select(obj, [0, 1]); map_tile(0, 0)
        capture('A', *a); capture('B', *b); apply_blend()
    leave()
    ids = (patch_ids_obj(one), patch_ids_obj(two))
    bpy.ops.object.select_all(action='DESELECT'); one.select_set(True); two.select_set(True)
    bpy.context.view_layer.objects.active = one; bpy.ops.object.join()
    edit([one]); joined = patch_ids(one)
    clash = len(set(joined)) < len(set(ids[0]) | {i + 1000 for i in ids[1]})
    record('Ctrl+J two blended objects: patch ids collide', 'NOTE' if clash else 'PASS', f'before {ids}, after {joined}')
    want = snapshot(one, [2, 3], ('A', 'B'))
    select(one, [2]); r = pipette()
    record('joined: pipette on the second object\'s blend', 'PASS' if r == {'FINISHED'} else 'FAIL', r)
    before = snapshot(one, [0, 1, 2, 3], ('FACTOR',))
    select(one, [2, 3]); bpy.ops.mesh.sprotile_separate_blend_copies(); scene.sprotile_blend_settings_source = 'ACTIVE'
    controls = addon.active_blend_settings(bpy.context)
    if controls is not None:
        controls.position = .15
        after = snapshot(one, [0, 1, 2, 3], ('FACTOR',))
        moved_other = not close([before['FACTOR'][0], before['FACTOR'][1]], [after['FACTOR'][0], after['FACTOR'][1]])
        record('joined, after Separate Blend Copies: Edit Blend on one blend leaves the other', 'FAIL' if moved_other else 'PASS',
               'the first object\'s blend changed too' if moved_other else 'independent')
    lst = addon.mesh_blend_patches(one.data) if hasattr(addon, 'mesh_blend_patches') else len(one.data.sprotile_blend_patches)
    record('joined: Blends on This Mesh records', 'NOTE', f'{len(one.data.sprotile_blend_patches)} records')


@case
def subdivided_after_apply():
    src, dst = blend_pair(); faces = [1, 2]; select(src, faces)
    capture('A', 1, 2); capture('B', 2, 1); apply_blend(direction='LEFT_RIGHT')
    bm = select(src, faces)
    bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if e.select], cuts=1, use_grid_fill=True)
    bmesh.update_edit_mesh(src.data); bm.faces.ensure_lookup_table()
    blended = [f.index for f in bm.faces if patch_ids(src)[f.index]]
    select(src, [blended[0]]); r = pipette()
    record('subdivide a blend, then pipette it', 'PASS' if r == {'FINISHED'} else 'FAIL', r)


@case
def per_face_after_loopcut():
    src, dst = blend_pair(); faces = [1, 2]; select(src, faces)
    capture('A', 1, 2); capture('B', 2, 1); apply_blend(tiles='FACE')
    bm = select(src, faces)
    bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if e.select and abs(e.verts[0].co.y - e.verts[1].co.y) < 1e-6],
                              cuts=1, use_grid_fill=True)
    bmesh.update_edit_mesh(src.data); bm.faces.ensure_lookup_table()
    blended = [f.index for f in bm.faces if patch_ids(src)[f.index]]
    select(src, [blended[0]]); r = pipette()
    record('Per Face blend cut in half, then pipette it', 'PASS' if r == {'FINISHED'} else 'NOTE',
           f'{r} (a refusal is fine; a wrong copy is not)')


# ---------------------------------------------------------------- other complicated features

@case
def remove_restores_only_selection():
    src, dst = blend_pair(); select(src, [0, 1, 2, 3]); map_tile(2, 2)
    base = snapshot(src, [0, 1, 2, 3], ('A',))
    capture('A', 1, 1); capture('B', 3, 3); apply_blend()
    blended = snapshot(src, [0, 1, 2, 3], ('A',))
    select(src, [1, 2]); bpy.ops.mesh.sprotile_remove_blend()
    after = snapshot(src, [0, 1, 2, 3], ('A',))
    ok = close([after['A'][1], after['A'][2]], [base['A'][1], base['A'][2]]) and close([after['A'][0], after['A'][3]], [blended['A'][0], blended['A'][3]])
    record('Remove Blend: selected faces get their old tile back, the rest keep the blend', 'PASS' if ok else 'FAIL')


@case
def preset_roundtrip():
    src, dst = blend_pair(); faces = [1, 2, 5, 6]; select(src, faces)
    capture('A', 2, 3); capture('B', 1, 0, '90'); apply_blend(edge_style='GRASS', direction='BOTTOM_TOP')
    source = snapshot(src, faces, ('A', 'B', 'FACTOR', 'EDGE'))
    select(src, [faces[0]]); assert bpy.ops.mesh.sprotile_save_preset(source='ACTIVE', ask_name=True, preset_name='Audit') == {'FINISHED'}
    capture('A', 3, 3); capture('B', 3, 3)
    assert bpy.ops.mesh.sprotile_load_preset() == {'FINISHED'}
    leave(); edit([dst]); select(dst, faces); bpy.ops.mesh.sprotile_apply_blend()
    ok = all(close(source[k], snapshot(dst, faces, ('A', 'B', 'FACTOR', 'EDGE'))[k]) for k in source)
    select(dst, faces[:1]); found = bpy.ops.mesh.sprotile_find_preset()
    record('preset: save, load, apply gives the same blend; Find Uses runs', 'PASS' if ok and found == {'FINISHED'} else 'FAIL', found)


@case
def live_per_face_switch():
    src, dst = blend_pair(); faces = [1, 2, 5, 6]; select(src, faces)
    capture('A', 1, 1); capture('B', 2, 2); apply_blend(tiles='PATCH')
    stretch = snapshot(src, faces, ('A',))
    select(src, faces[:1]); c = addon.active_blend_settings(bpy.context); c.tiles = 'FACE'; c.tiles = 'PATCH'
    back = snapshot(src, faces, ('A',))
    record('Edit Blend: Stretch → Per Face → Stretch returns the same tiles', 'PASS' if close(stretch['A'], back['A']) else 'FAIL')


@case
def prepare_unreal_idempotent():
    src, dst = blend_pair(); select(src, [1, 2]); capture('A', 1, 1); capture('B', 2, 2); apply_blend(edge_style='SNOW')
    leave(); src.select_set(True); bpy.context.view_layer.objects.active = src
    r1 = bpy.ops.mesh.sprotile_prepare_unreal(); names1 = [u.name for u in src.data.uv_layers]
    r2 = bpy.ops.mesh.sprotile_prepare_unreal(); names2 = [u.name for u in src.data.uv_layers]
    rep = addon.unreal_report(src.data)
    ok = names1 == names2 and rep['ordered'] and names1[1:4] == ['SprotileBlend_B', 'SprotileBlend_Factor', 'SprotileBlend_Edge']
    record('Prepare UVs for Unreal: order is right and running it twice changes nothing', 'PASS' if ok else 'FAIL', names1)


@case
def undo_after_pipette():
    src, dst = blend_pair(); select(src, [1, 2]); capture('A', 1, 1); capture('B', 2, 2); apply_blend()
    before = snapshot(src, [1, 2])
    select(src, [1]); pipette()
    bpy.ops.ed.undo_push(message='after pipette')
    ok = close(before['A'], snapshot(src, [1, 2])['A'])
    record('pipette leaves the mesh untouched', 'PASS' if ok else 'FAIL')


@case
def duplicate_then_separate():
    """After the fix: turning or copying one copy leaves the other alone, and the panel warns before live edits."""
    src, dst = blend_pair(); select(src, [0, 1])
    capture('A', 1, 1); capture('B', 2, 2); apply_blend(position=.5)
    bm = select(src, [0, 1])
    dup = bmesh.ops.duplicate(bm, geom=[f for f in bm.faces if f.select])
    bmesh.ops.translate(bm, verts=[g for g in dup['geom'] if isinstance(g, bmesh.types.BMVert)], vec=(0, 5, 0))
    bmesh.update_edit_mesh(src.data); bm.faces.ensure_lookup_table(); bm.faces.index_update()
    copy_faces = [f.index for f in bm.faces if f.index >= 12]
    pid = patch_ids(src)[0]
    n = len(addon.blend_copies(src.data, bm, pid))
    record('copies: found two copies on one id', 'PASS' if n == 2 else 'FAIL', n)
    original = snapshot(src, [0, 1], ('A',))
    select(src, copy_faces[:1]); r = bpy.ops.mesh.sprotile_turn_blend_texture(slot='A', action='CW')
    ok = close(original['A'], snapshot(src, [0, 1], ('A',))['A'])
    ids = patch_ids(src)
    record('copies: Turn Textures on the copy leaves the original alone', 'PASS' if ok and ids[0] != ids[copy_faces[0]] else 'FAIL',
           f'{r}; ids {ids[0]} / {ids[copy_faces[0]]}; records {[(i.patch_id, i.name) for i in src.data.sprotile_blend_patches]}')
    before = snapshot(src, [0, 1], ('FACTOR',))
    select(src, copy_faces[:1]); scene.sprotile_blend_settings_source = 'ACTIVE'; c = addon.active_blend_settings(bpy.context); c.position = .2
    ok = close(before['FACTOR'], snapshot(src, [0, 1], ('FACTOR',))['FACTOR'])
    record('copies: once separated, Edit Blend on the copy leaves the original alone', 'PASS' if ok else 'FAIL')


@case
def duplicate_warning_and_operator():
    src, dst = blend_pair(); select(src, [0, 1])
    capture('A', 1, 1); capture('B', 2, 2); apply_blend()
    bm = select(src, [0, 1])
    dup = bmesh.ops.duplicate(bm, geom=[f for f in bm.faces if f.select])
    bmesh.ops.translate(bm, verts=[g for g in dup['geom'] if isinstance(g, bmesh.types.BMVert)], vec=(0, 5, 0))
    bmesh.update_edit_mesh(src.data)
    select(src, [0]); scene.sprotile_blend_settings_source = 'ACTIVE'
    patch = addon.active_shared_patch(bpy.context)
    count = addon.active_patch_copies(bpy.context, patch)
    r = bpy.ops.mesh.sprotile_separate_blend_copies()
    after = addon.active_patch_copies(bpy.context, addon.active_shared_patch(bpy.context))
    record('copies: panel count, then Separate Blend Copies', 'PASS' if count == 2 and r == {'FINISHED'} else 'FAIL',
           f'count {count} → {r} → {after}; records {[(i.patch_id, i.name) for i in src.data.sprotile_blend_patches]}')


@case
def deleted_middle_stays_one():
    """Deleting faces from the middle of a blend leaves two parts that must stay one blend."""
    src, dst = blend_pair(); select(src, [4, 5, 6, 7])
    capture('A', 1, 1); capture('B', 2, 2); apply_blend()
    bm = select(src, [5, 6])
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.select], context='FACES_ONLY')
    bmesh.update_edit_mesh(src.data); bm.faces.ensure_lookup_table()
    left = [f.index for f in bm.faces if patch_ids(src)[f.index]]
    pid = patch_ids(src)[left[0]]
    n = len(addon.blend_copies(src.data, bm, pid))
    select(src, left[:1]); r = pipette()
    record('a blend with its middle deleted stays one blend and copies', 'PASS' if n == 1 and r == {'FINISHED'} else 'FAIL', (n, r))


@case
def existing_uvs_multi_part():
    """Existing UVs over separate faces that share one UV place is one blend in several parts: never split."""
    img = atlas_image(); mat = atlas_material(img); obj = grid('Parts', 5, 1, mat=mat); edit([obj])
    select(obj, [0, 2, 4]); map_tile(1, 1)
    scene.sprotile_patch_projection = 'EXISTING'
    capture('A', 2, 2); capture('B', 3, 1); apply_blend()
    bm = bmesh.from_edit_mesh(obj.data); pid = patch_ids(obj)[0]
    n = len(addon.blend_copies(obj.data, bm, pid)); rec = addon.patch_record(obj.data, pid)
    select(obj, [2]); r = bpy.ops.mesh.sprotile_turn_blend_texture(slot='A', action='CW')
    ids = patch_ids(obj)
    record('Existing UVs blend in three separate parts stays one blend', 'PASS' if n == 1 and len({ids[0], ids[2], ids[4]}) == 1 else 'FAIL',
           f'parts recorded {rec.parts if rec else None}; copies seen {n}; ids {ids}; turn {r}')


results = [dict(name=r['case'], passed=r['status'] not in ('FAIL', 'ERROR'), detail=r['status'] + ': ' + r['detail'])
           for r in RESULTS]
report = dict(results=results, passed=sum(r['passed'] for r in results), total=len(results))
Path(OUT).write_text(json.dumps(report, indent=2))
print(f"AUDIT DONE: {report['total']} checks, {report['total'] - report['passed']} failing")
leave(); addon.unregister()
if report['passed'] != report['total']:
    raise SystemExit(1)
