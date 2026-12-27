bl_info = {
    "name": "Preview Quads",
    "author": "maylog",
    "version": (1, 1, 2),
    "blender": (5, 0, 0),
    "location": "View3D > Sidebar > Preview Quads",
    "description": "Non-destructive triangulated-to-quad live preview tool",
    "tracker_url": "https://github.com/mayloglog/Preview-Quads",
}

import bpy
import bmesh

from bpy.app.translations import pgettext_iface as iface_

from .nodes import menu_draw, node_classes, register_auto_bake, unregister_auto_bake


# --- Global state ---
_translations_dict = None
_registered_menus = []

EVAL_SUFFIX = "_PreviewQuads_Eval"


# --- i18n ---
def _get_translations_dict():
    """Lazy-load translations so a missing file does not break the add-on."""
    global _translations_dict
    if _translations_dict is None:
        try:
            from . import translations
            _translations_dict = translations.translations_dict
            print(f"[PreviewQuads] translations loaded: {len(_translations_dict)} locales, domain={__name__}")
        except Exception:
            try:
                import translations
                _translations_dict = translations.translations_dict
            except Exception as e:
                print(f"[PreviewQuads] translations not loaded: {e}")
                _translations_dict = {}
    return _translations_dict


# --- Helpers: source mesh resolution ---
def _is_eval_mesh(mesh):
    """True if the given mesh is a preview (eval) mesh produced by this add-on."""
    if mesh is None:
        return False
    name = mesh.name
    return name.endswith(EVAL_SUFFIX) or EVAL_SUFFIX in name


def _get_eval_mesh_name(obj, source_mesh):
    """
    Build a stable-but-object-specific eval mesh name so that two objects
    sharing the same source mesh (Linked Duplicate) do not fight over the
    same preview mesh.
    """
    return f"{source_mesh.name}{EVAL_SUFFIX}_{id(obj):x}"


def _resolve_source_mesh(obj):
    """
    Return the mesh that should be treated as the *source* mesh for this object,
    re-binding obj['source_mesh_name'] when it is stale.

    Rules:
      - If obj.data is an eval mesh, we are in preview state: keep stored name,
        just return the stored source mesh (if it still exists).
      - Otherwise obj.data is the real mesh. The stored name MUST equal
        obj.data.name; if it doesn't (duplicated object, manual mesh swap,
        append, etc.), re-bind to obj.data.name.

    Returns the source Mesh or None if it cannot be resolved.
    """
    if not obj or obj.type != 'MESH':
        return None

    current_mesh = obj.data
    if current_mesh is None:
        return None

    stored_name = obj.get("source_mesh_name")
    in_preview = _is_eval_mesh(current_mesh)

    if in_preview:
        # Preview state: trust the stored name, but verify the mesh exists.
        if not stored_name:
            # Corrupted state (eval mesh but no source recorded). Best effort:
            # treat the object's *current* mesh as source so the user isn't stuck.
            obj["source_mesh_name"] = current_mesh.name
            return current_mesh
        src = bpy.data.meshes.get(stored_name)
        if src is None:
            # Source mesh gone: re-bind to current so preview can at least rebuild.
            obj["source_mesh_name"] = current_mesh.name
            return current_mesh
        return src

    # Not preview state: obj.data is the real mesh.
    if not stored_name or stored_name != current_mesh.name:
        # Stale binding (duplicated object / mesh swapped / appended).
        obj["source_mesh_name"] = current_mesh.name
        return current_mesh

    # Binding matches; still verify the mesh exists.
    src = bpy.data.meshes.get(stored_name)
    if src is None:
        obj["source_mesh_name"] = current_mesh.name
        return current_mesh
    return src


def _cleanup_legacy_eval_meshes(source_mesh):
    """
    Remove old-format eval meshes for a source mesh (name == source + EVAL_SUFFIX),
    left over from previous plugin versions. Harmless if none exist.
    """
    legacy_name = f"{source_mesh.name}{EVAL_SUFFIX}"
    legacy = bpy.data.meshes.get(legacy_name)
    if legacy is not None and legacy.users == 0:
        try:
            bpy.data.meshes.remove(legacy)
        except Exception:
            pass


# --- Core update and conversion logic ---
def update_tris_to_quads_for_object(obj):
    if not obj or obj.type != 'MESH':
        return

    source_mesh = _resolve_source_mesh(obj)
    if source_mesh is None:
        return

    # If preview is disabled, switch back to the source mesh
    if not obj.t2q_enable:
        if obj.data != source_mesh:
            obj.data = source_mesh
        return

    # Read panel parameters
    angle_limit = obj.t2q_angle_limit
    shape_limit = obj.t2q_shape_limit
    cmp_uvs = obj.t2q_cmp_uvs
    cmp_vcols = obj.t2q_cmp_vcols
    cmp_seam = obj.t2q_cmp_seam
    cmp_sharp = obj.t2q_cmp_sharp
    cmp_materials = obj.t2q_cmp_materials

    # Build BMesh from the latest source mesh and convert
    bm = bmesh.new()
    try:
        bm.from_mesh(source_mesh)
        bmesh.ops.join_triangles(
            bm,
            faces=bm.faces,
            cmp_seam=cmp_seam,
            cmp_sharp=cmp_sharp,
            cmp_uvs=cmp_uvs,
            cmp_vcols=cmp_vcols,
            cmp_materials=cmp_materials,
            angle_shape_threshold=shape_limit,
            angle_face_threshold=angle_limit,
        )
    except Exception as e:
        bm.free()
        print(f"[PreviewQuads] preview failed on '{obj.name}': {e}")
        return

    # Prepare or update the preview mesh
    eval_mesh_name = _get_eval_mesh_name(obj, source_mesh)
    eval_mesh = bpy.data.meshes.get(eval_mesh_name)
    if not eval_mesh:
        eval_mesh = bpy.data.meshes.new(eval_mesh_name)
    else:
        eval_mesh.clear_geometry()

    bm.to_mesh(eval_mesh)
    bm.free()

    if obj.data != eval_mesh:
        obj.data = eval_mesh


# --- Apply operation ---
def apply_quads_to_source(obj):
    """Replace the source mesh with the current quad preview result."""
    if not obj or obj.type != 'MESH':
        return False
    if obj.mode != 'OBJECT':
        return False

    source_mesh = _resolve_source_mesh(obj)
    if source_mesh is None:
        return False

    angle_limit = obj.t2q_angle_limit
    shape_limit = obj.t2q_shape_limit
    cmp_uvs = obj.t2q_cmp_uvs
    cmp_vcols = obj.t2q_cmp_vcols
    cmp_seam = obj.t2q_cmp_seam
    cmp_sharp = obj.t2q_cmp_sharp
    cmp_materials = obj.t2q_cmp_materials

    bm = bmesh.new()
    try:
        bm.from_mesh(source_mesh)
        bmesh.ops.join_triangles(
            bm,
            faces=bm.faces,
            cmp_seam=cmp_seam,
            cmp_sharp=cmp_sharp,
            cmp_uvs=cmp_uvs,
            cmp_vcols=cmp_vcols,
            cmp_materials=cmp_materials,
            angle_shape_threshold=shape_limit,
            angle_face_threshold=angle_limit,
        )
    except Exception as e:
        bm.free()
        print(f"[PreviewQuads] apply failed on '{obj.name}': {e}")
        return False

    # Overwrite the source mesh in place
    source_mesh.clear_geometry()
    bm.to_mesh(source_mesh)
    bm.free()
    source_mesh.update()

    # Remove this object's eval mesh if it exists
    eval_mesh_name = _get_eval_mesh_name(obj, source_mesh)
    eval_mesh = bpy.data.meshes.get(eval_mesh_name)
    if eval_mesh is not None:
        if obj.data == eval_mesh:
            obj.data = source_mesh
        bpy.data.meshes.remove(eval_mesh)

    # Clean up any legacy-format eval mesh left from older versions
    _cleanup_legacy_eval_meshes(source_mesh)

    if obj.data != source_mesh:
        obj.data = source_mesh

    obj.t2q_enable = False
    return True


# Property update callback
def on_setting_update(self, context):
    update_tris_to_quads_for_object(self)


# --- UI panel ---
class VIEW3D_PT_PreviewQuadsPanel(bpy.types.Panel):
    bl_label = "Preview Quads"
    bl_idname = "VIEW3D_PT_preview_quads"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Preview Quads"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        # 1. Target object selector
        layout.prop(scene, "t2q_target_object", text=iface_("Target Object"))

        obj = scene.t2q_target_object
        if not obj:
            layout.label(text=iface_("Select a mesh object with triangles"),
                         icon='INFO')
            return

        if obj.type != 'MESH':
            layout.label(text=iface_("Selected object must be a mesh"),
                         icon='ERROR')
            return

        layout.separator()

        # 2. Enable preview toggle
        layout.prop(obj, "t2q_enable", text=iface_("Enable Quad Preview"),
                    icon='MOD_DECIM')

        if obj.t2q_enable:
            box = layout.box()
            box.label(text=iface_("Triangles to Quads"), icon='PREFERENCES')

            box.prop(obj, "t2q_angle_limit", text=iface_("Max Face Angle"))
            box.prop(obj, "t2q_shape_limit", text=iface_("Max Shape Angle"))
            # NOTE: t2q_face_weight is currently not consumed by
            # bmesh.ops.join_triangles; kept for forward compatibility.
            box.prop(obj, "t2q_face_weight", text=iface_("Topology Influence"))

            box.separator()
            box.prop(obj, "t2q_cmp_uvs", text=iface_("Compare UVs"))
            box.prop(obj, "t2q_cmp_vcols", text=iface_("Compare Color Attributes"))
            box.prop(obj, "t2q_cmp_seam", text=iface_("Compare Seam"))
            box.prop(obj, "t2q_cmp_sharp", text=iface_("Compare Sharp"))
            box.prop(obj, "t2q_cmp_materials", text=iface_("Compare Materials"))

        layout.separator()
        col = layout.column()
        col.enabled = (obj.mode == 'OBJECT' and obj.t2q_enable)
        col.operator("object.t2q_apply_quads", text=iface_("Apply Quads"),
                     icon='CHECKMARK')


# --- Operator: apply quads ---
class OBJECT_OT_T2QApplyQuads(bpy.types.Operator):
    bl_idname = "object.t2q_apply_quads"
    bl_label = "Apply Quads"
    bl_description = "Replace the source mesh with the current quad result"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = context.scene.t2q_target_object
        return (
            obj is not None
            and obj.type == 'MESH'
            and obj.mode == 'OBJECT'
        )

    def execute(self, context):
        obj = context.scene.t2q_target_object
        if obj is None:
            self.report({'ERROR'}, iface_("No target object"))
            return {'CANCELLED'}

        ok = apply_quads_to_source(obj)
        if not ok:
            self.report({'ERROR'}, iface_("Failed to apply quads"))
            return {'CANCELLED'}

        self.report({'INFO'}, iface_("Applied quads to '%s'") % obj.name)
        return {'FINISHED'}


# --- Registration ---
classes = (
    VIEW3D_PT_PreviewQuadsPanel,
    OBJECT_OT_T2QApplyQuads,
)


def register():
    # Register translations first so a later failure cannot leave the UI untranslated.
    try:
        bpy.app.translations.register(__name__, _get_translations_dict())
    except Exception as e:
        print(f"[PreviewQuads] translations register failed: {e}")
    for cls in classes:
        bpy.utils.register_class(cls)

    for cls in node_classes:
        bpy.utils.register_class(cls)

    # Place the node under Mesh > Operations in the Geometry Nodes add menu.
    for menu_name in (
        "NODE_MT_geometry_node_GEO_MESH_OPERATIONS",
        "NODE_MT_gn_mesh_operations_base",
    ):
        menu_cls = getattr(bpy.types, menu_name, None)
        if menu_cls is not None and hasattr(menu_cls, "append"):
            menu_cls.append(menu_draw)
            _registered_menus.append(menu_cls)

    bpy.types.Scene.t2q_target_object = bpy.props.PointerProperty(
        type=bpy.types.Object,
        name=iface_("Target Object"),
        description=iface_("Select a mesh object to preview as quads"),
    )

    bpy.types.Object.t2q_enable = bpy.props.BoolProperty(
        name=iface_("Enable Preview"), default=False, update=on_setting_update
    )
    bpy.types.Object.t2q_angle_limit = bpy.props.FloatProperty(
        name=iface_("Max Angle"), default=3.1415927, min=0.0, max=3.1415927,
        subtype='ANGLE', update=on_setting_update,
    )
    bpy.types.Object.t2q_shape_limit = bpy.props.FloatProperty(
        name=iface_("Max Shape Angle"), default=3.1415927, min=0.0, max=3.1415927,
        subtype='ANGLE', update=on_setting_update,
    )
    bpy.types.Object.t2q_face_weight = bpy.props.FloatProperty(
        name=iface_("Face Weight"), default=1.1, min=0, max=2,
        update=on_setting_update,
    )
    bpy.types.Object.t2q_cmp_uvs = bpy.props.BoolProperty(
        name=iface_("Compare UVs"), default=False, update=on_setting_update)
    bpy.types.Object.t2q_cmp_vcols = bpy.props.BoolProperty(
        name=iface_("Compare VCols"), default=False, update=on_setting_update)
    bpy.types.Object.t2q_cmp_seam = bpy.props.BoolProperty(
        name=iface_("Compare Seam"), default=False, update=on_setting_update)
    bpy.types.Object.t2q_cmp_sharp = bpy.props.BoolProperty(
        name=iface_("Compare Sharp"), default=False, update=on_setting_update)
    bpy.types.Object.t2q_cmp_materials = bpy.props.BoolProperty(
        name=iface_("Compare Materials"), default=False, update=on_setting_update)

    register_auto_bake()


def unregister():
    unregister_auto_bake()
    try:
        bpy.app.translations.unregister(__name__)
    except Exception:
        pass

    for menu_cls in _registered_menus:
        menu_cls.remove(menu_draw)
    _registered_menus.clear()
    for cls in reversed(node_classes):
        bpy.utils.unregister_class(cls)

    del bpy.types.Scene.t2q_target_object
    del bpy.types.Object.t2q_enable
    del bpy.types.Object.t2q_angle_limit
    del bpy.types.Object.t2q_shape_limit
    del bpy.types.Object.t2q_face_weight
    del bpy.types.Object.t2q_cmp_uvs
    del bpy.types.Object.t2q_cmp_vcols
    del bpy.types.Object.t2q_cmp_seam
    del bpy.types.Object.t2q_cmp_sharp
    del bpy.types.Object.t2q_cmp_materials

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()