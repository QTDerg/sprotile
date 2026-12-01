"""Set up an atlas on selected, untextured faces of the active edit mesh."""

from pathlib import Path

import bmesh
import bpy
from bpy.props import BoolProperty, StringProperty

from .blend_settings import BLEND_ORIGINAL_MATERIAL, SHARED_PATCH_ID
from .blend_shader import shared_atlas_node
from .blend_storage import check_atlas_reads_render_map, face_is_blended, render_uv_name
from .core import IMAGE_PATH_OPTIONS, MATERIALS_ALWAYS_USE_NODES, load_project_image
from .draw import tag_redraw_view3d
from .tiles import atlas_for_material_index, edit_mesh_objects, image_size, is_editable_mesh

PRACTICE_ATLAS = Path(__file__).with_name('assets') / 'practice-atlas.png'


def untextured_selection(obj, bm):
    selected = [face for face in bm.faces if face.select and not face.hide]
    if not selected:
        raise ValueError('Select the faces that need an atlas on the active mesh')
    patch = bm.faces.layers.int.get(SHARED_PATCH_ID)
    previous = bm.faces.layers.int.get(BLEND_ORIGINAL_MATERIAL)
    available = {i for i in {f.material_index for f in selected} if atlas_for_material_index(obj, i) is None}
    faces = [f for f in selected if f.material_index in available and not face_is_blended(f, patch, previous)]
    if not faces:
        raise ValueError('These faces already have a texture or blend. Open Picker to map a tile')
    if obj.data.users > 1:
        # A face index is shared by all instances, but an object-linked material can differ between them.
        slots = {f.material_index for f in faces}
        for instance in bpy.data.objects:
            if instance.type == 'MESH' and instance.data == obj.data and any(
                    i < len(instance.material_slots) and instance.material_slots[i].link == 'OBJECT' for i in slots):
                raise ValueError('This mesh has linked instances with material overrides. Make it single-user first')
    return faces, len(selected) - len(faces)


def new_atlas_material(image):
    material = bpy.data.materials.new(f'{bpy.path.display_name_from_filepath(image.name)} Atlas')
    try:
        if not MATERIALS_ALWAYS_USE_NODES:
            material.use_nodes = True
        nodes = material.node_tree.nodes
        shader = next(node for node in nodes if node.type == 'BSDF_PRINCIPLED')
        texture = nodes.new('ShaderNodeTexImage')
        texture.image = image
        texture.interpolation = 'Closest'
        texture.location = (shader.location.x - 340, shader.location.y)
        material.node_tree.links.new(texture.outputs['Color'], shader.inputs['Base Color'])
        nodes.active = texture
        material['sprotile_atlas_material'] = True
    except Exception:
        bpy.data.materials.remove(material)
        raise
    return material


def atlas_setup_slot_matches(mesh, slot, image):
    material = slot.material
    if slot.link != 'DATA' or material is None or not material.get('sprotile_atlas_material'):
        return False
    try:
        texture = shared_atlas_node(material, image)
        check_atlas_reads_render_map(mesh, texture)
    except ValueError:
        return False
    return True


def assign_atlas(obj, bm, faces, image):
    mesh = obj.data
    previous_slots = [(f, f.material_index) for f in faces]
    old_index, old_active = obj.active_material_index, bm.faces.active
    uv_layers = mesh.uv_layers
    old_uv_name = uv_layers.active.name if uv_layers.active is not None else None
    original_count = len(mesh.materials)
    slot = next((i for i, s in enumerate(obj.material_slots) if atlas_setup_slot_matches(mesh, s, image)), None)
    material = None
    new_uv = None
    switched_uv = None
    try:
        if slot is None:
            material = new_atlas_material(image)
            if not original_count and len(faces) < len(bm.faces):
                mesh.materials.append(None)  # unselected faces already use slot zero
            slot = len(mesh.materials)
            mesh.materials.append(material)
        if not bm.loops.layers.uv:
            new_uv = bm.loops.layers.uv.new('UVMap')
        # The atlas samples the render UV while ordinary mapping writes the active edit UV.
        render = uv_layers[render_uv_name(mesh)]
        if uv_layers.active != render:
            uv_layers.active = render
            switched_uv = render.name
        for face in faces:
            face.material_index = slot
        if old_active not in faces:
            bm.faces.active = faces[0]
        obj.active_material_index = slot
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    except Exception:
        for face, index in previous_slots:
            face.material_index = index
        bm.faces.active = old_active
        if new_uv is not None:
            bm.loops.layers.uv.remove(new_uv)
        elif switched_uv is not None and old_uv_name is not None:
            uv_layers.active = uv_layers[old_uv_name]
        while len(mesh.materials) > original_count:
            mesh.materials.pop(index=len(mesh.materials) - 1)
        obj.active_material_index = old_index
        if material is not None and not material.users:
            bpy.data.materials.remove(material)
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        raise
    return switched_uv


class MESH_OT_sprotile_setup_atlas(bpy.types.Operator):
    """Choose an image and assign a nearest-filtered atlas material to selected untextured faces on the active mesh"""
    bl_idname = 'mesh.sprotile_setup_atlas'
    bl_label = 'Set Up Atlas'
    bl_options = {'REGISTER', 'UNDO'}

    filepath: StringProperty(subtype='FILE_PATH', options=IMAGE_PATH_OPTIONS)
    practice: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    filter_glob: StringProperty(default='*.png;*.jpg;*.jpeg;*.tga;*.bmp;*.tif;*.tiff;*.webp;*.exr',
                                options={'HIDDEN'})

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return is_editable_mesh(obj) and obj.data.is_editable

    @classmethod
    def description(cls, context, properties):
        if properties.practice:
            return 'Assign the bundled moss, brick and leaf atlas and select its first 64 px tile'
        return 'Choose an atlas image for the selected untextured faces on the active mesh'

    def invoke(self, context, event):
        if self.practice:
            return self.execute(context)
        try:
            untextured_selection(context.active_object, bmesh.from_edit_mesh(context.active_object.data))
        except ValueError as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        self._mesh_uid = context.active_object.data.session_uid
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        obj = context.active_object
        if not self.poll(context):
            self.report({'WARNING'}, 'Select an editable mesh and enter Edit Mode')
            return {'CANCELLED'}
        if getattr(self, '_mesh_uid', obj.data.session_uid) != obj.data.session_uid:
            self.report({'WARNING'}, 'The active mesh changed. Choose Set Up Atlas on the intended mesh')
            return {'CANCELLED'}
        bm = bmesh.from_edit_mesh(obj.data)
        image = None
        try:
            faces, skipped = untextured_selection(obj, bm)
            path = PRACTICE_ATLAS if self.practice else Path(bpy.path.abspath(self.filepath))
            if not path.is_file():
                raise ValueError('Choose an atlas image file')
            existing = {item.as_pointer() for item in bpy.data.images}
            if self.practice:
                image = bpy.data.images.load(str(path), check_existing=True)
            else:
                image = load_project_image(self.filepath)
            if min(image_size(image)) <= 0:
                raise ValueError('Blender could not read pixels from that image')
            if self.practice and not image.packed_file:
                image.pack()
            switched_uv = assign_atlas(obj, bm, faces, image)
        except (OSError, RuntimeError, ValueError, MemoryError) as error:
            if image is not None and image.as_pointer() not in existing and not image.users:
                bpy.data.images.remove(image)
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        if self.practice:
            scene = context.scene
            scene.sprotile_tile_size, scene.sprotile_tile_mode = 64, 'FULL'
            scene.sprotile_active_col, scene.sprotile_active_row = 0, 0
        tag_redraw_view3d()
        message = f'{image.name} assigned to {len(faces)} face(s)'
        if skipped:
            message += f' ({skipped} already textured)'
        if switched_uv is not None:
            message += f'. Activated render UV "{switched_uv}" for mapping'
        if any(other.data != obj.data and other.data.total_face_sel for other in edit_mesh_objects(context)):
            message += '. Setup applies to the active mesh only. Set up any other selected untextured faces before mapping'
        else:
            message += '. Open Picker to choose a tile'
        self.report({'INFO'}, message)
        return {'FINISHED'}
