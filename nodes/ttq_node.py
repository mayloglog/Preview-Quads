import math
import time

import bmesh
import bpy
from bpy.app.translations import pgettext_iface as iface_
from bpy.props import BoolProperty, FloatProperty

from .utils import GeometryNode

DEFAULT_FACE_ANGLE = math.pi
DEFAULT_SHAPE_ANGLE = math.pi


def _tree_contains(root, target):
    if root is None:
        return False
    if root == target:
        return True
    for node in root.nodes:
        if node.type == "GROUP" and node.node_tree is not None:
            if _tree_contains(node.node_tree, target):
                return True
    return False


def _find_ttq_node(tree, seen=None):
    """Recursively find a Tris to Quads node inside a node tree."""
    if tree is None:
        return None
    if seen is None:
        seen = set()
    ptr = tree.as_pointer()
    if ptr in seen:
        return None
    seen.add(ptr)
    for node in tree.nodes:
        if node.bl_idname == "GeometryNodePreviewQuads":
            return node
    for node in tree.nodes:
        sub = getattr(node, "node_tree", None)
        if sub is not None:
            found = _find_ttq_node(sub, seen)
            if found is not None:
                return found
    return None


def _find_owner(node):
    tree = node.id_data
    candidates = [bpy.context.active_object] + list(bpy.data.objects)
    seen = set()
    for obj in candidates:
        if obj is None or obj.name in seen:
            continue
        seen.add(obj.name)
        for mod in obj.modifiers:
            if mod.type == "NODES" and _tree_contains(mod.node_group, tree):
                return obj, mod
    return None, None


def _sync_enable(node):
    tree = getattr(node, "node_tree", None)
    if tree is None:
        return
    switch = tree.nodes.get("PQ Switch")
    if switch is not None:
        switch.inputs["Switch"].default_value = bool(node.enable)


def _enable_update(self, context):
    del context
    _sync_enable(self)


def _find_modifier_for_node(obj, node):
    target = getattr(node, "id_data", None)
    if target is None:
        return None
    for mod in obj.modifiers:
        if mod.type == "NODES" and _tree_contains(mod.node_group, target):
            return mod
    return None


def _bake_object(node, obj, report=None):
    """Bake one object's quad result into its dedicated cache object.

    Runs without an operator/UNDO step and reports only when asked, so it is
    safe to call from the automatic exit-edit-mode handler.
    """
    mod = _find_modifier_for_node(obj, node)

    # Each object gets its own dedicated cache object, so several objects
    # sharing the same node group never overwrite one another's result.
    cache_name = "PreviewQuads_Bake_" + obj.name
    bake_obj = bpy.data.objects.get(cache_name)
    if bake_obj is None:
        mesh = bpy.data.meshes.new(cache_name + "_Mesh")
        bake_obj = bpy.data.objects.new(cache_name, mesh)
        bake_obj.hide_viewport = True
        bake_obj.hide_render = True

    was_visible = mod.show_viewport if mod else None
    work = None
    try:
        if mod:
            mod.show_viewport = False
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
        work = mesh.copy()
        eval_obj.to_mesh_clear()
    finally:
        if mod:
            mod.show_viewport = was_visible
            bpy.context.evaluated_depsgraph_get().update()

    if work is None:
        if report is not None:
            report({"ERROR"}, iface_("Could not read upstream geometry"))
        return None

    bm = bmesh.new()
    try:
        bm.from_mesh(work)
        faces = [face for face in bm.faces if len(face.verts) == 3]
        for face in bm.faces:
            face.select_set(True)
        if faces:
            bmesh.ops.join_triangles(
                bm,
                faces=faces,
                angle_face_threshold=getattr(node, "face_angle", DEFAULT_FACE_ANGLE),
                angle_shape_threshold=getattr(node, "shape_angle", DEFAULT_SHAPE_ANGLE),
                topology_influence=getattr(node, "topology_influence", 0.0),
                cmp_uvs=bool(getattr(node, "cmp_uvs", False)),
                cmp_vcols=bool(getattr(node, "cmp_vcols", False)),
                cmp_seam=bool(getattr(node, "cmp_seam", False)),
                cmp_sharp=bool(getattr(node, "cmp_sharp", False)),
                cmp_materials=bool(getattr(node, "cmp_materials", False)),
                deselect_joined=False,
            )
        tri_before = len(faces)
        bm.to_mesh(work)
    finally:
        bm.free()

    old_mesh = bake_obj.data
    bake_obj.data = work
    if old_mesh is not None and old_mesh.users == 0:
        bpy.data.meshes.remove(old_mesh)

    # Bind this per-object cache to this object's modifier instance. Because
    # the value lives on the modifier (not on the shared node group), other
    # objects sharing the node group keep pointing at their own caches.
    if mod is not None:
        socket_id = GeometryNodePreviewQuads.ensure_top_socket(node)
        bpy.context.view_layer.update()
        if socket_id is not None:
            getattr(mod.properties.inputs, socket_id).value = bake_obj

    tri_after = sum(1 for poly in work.polygons if len(poly.vertices) == 3)
    if report is not None:
        report(
            {"INFO"},
            iface_("Bake complete: triangles %d -> %d, faces %d") % (tri_before, tri_after, len(work.polygons)),
        )
    return (tri_before, tri_after, len(work.polygons))


class NODE_OT_PreviewQuadsBake(bpy.types.Operator):
    bl_idname = "node.preview_quads_bake"
    bl_label = "Bake / Update Quads"
    bl_description = "Bake the native tris-to-quads result into this node"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        node = getattr(context, "node", None)
        if node is None:
            tree = getattr(context.space_data, "edit_tree", None)
            node = tree.nodes.active if tree else None
        if node is None or not hasattr(node, "enable"):
            self.report({"ERROR"}, iface_("Select a Tris to Quads node first"))
            return {"CANCELLED"}

        obj, _ = _find_owner(node)
        if obj is None:
            obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, iface_("Could not find the object using this node group"))
            return {"CANCELLED"}

        if _bake_object(node, obj, report=self.report) is None:
            return {"CANCELLED"}
        return {"FINISHED"}


class GeometryNodePreviewQuads(GeometryNode):
    bl_idname = "GeometryNodePreviewQuads"
    bl_label = "Tris to Quads"
    bl_description = "Toggleable geometry node using Blender's native tris-to-quads algorithm"
    bl_icon = "MESH_DATA"

    enable: BoolProperty(default=True, update=_enable_update)
    face_angle: FloatProperty(default=DEFAULT_FACE_ANGLE, min=0.0, max=math.pi, subtype="ANGLE")
    shape_angle: FloatProperty(default=DEFAULT_SHAPE_ANGLE, min=0.0, max=math.pi, subtype="ANGLE")
    topology_influence: FloatProperty(default=1.1, min=0.0, max=200.0)
    cmp_uvs: BoolProperty(default=True)
    cmp_vcols: BoolProperty(default=True)
    cmp_seam: BoolProperty(default=True)
    cmp_sharp: BoolProperty(default=True)
    cmp_materials: BoolProperty(default=True)

    def init(self, context):
        self.getNodetree(self.name + "_preview_quads")
        _sync_enable(self)
        # The cache port is internal plumbing; hide it from the node face so
        # the node still shows only a Mesh input and a Mesh output.
        port = self.inputs.get("PQ Cache")
        if port is not None:
            port.hide = True

    CACHE_SOCKET_NAME = "PQ Cache"

    @classmethod
    def _top_socket_id(cls, node_tree):
        """Return the interface identifier of the cache input on a tree."""
        if node_tree is None:
            return None
        for item in node_tree.interface.items_tree:
            if (item.item_type == "SOCKET" and item.in_out == "INPUT"
                    and item.name == cls.CACHE_SOCKET_NAME):
                return item.identifier
        return None

    @classmethod
    def ensure_top_socket(cls, node):
        """Ensure the top-level group exposes a hidden per-object cache input
        wired to this node, and return its interface identifier."""
        top = node.id_data
        if top is None:
            return None
        sock_id = cls._top_socket_id(top)
        if sock_id is None:
            sc = top.interface.new_socket(
                name=cls.CACHE_SOCKET_NAME, in_out="INPUT",
                socket_type="NodeSocketObject",
            )
            sc.hide_in_modifier = True
            sock_id = sc.identifier
        port = node.inputs.get(cls.CACHE_SOCKET_NAME)
        if port is not None and not port.is_linked:
            group_input = None
            for nd in top.nodes:
                if nd.bl_idname == "NodeGroupInput":
                    group_input = nd
                    break
            if group_input is None:
                group_input = top.nodes.new("NodeGroupInput")
            out = group_input.outputs.get(cls.CACHE_SOCKET_NAME)
            if out is not None:
                top.links.new(out, port)
        return sock_id

    def _sock(self, name, in_out, socket_type, default=None, minimum=None, maximum=None, subtype=None):
        sock = self.node_tree.interface.new_socket(
            name=name, in_out=in_out, socket_type=socket_type
        )
        if default is not None:
            sock.default_value = default
        if minimum is not None:
            sock.min_value = minimum
        if maximum is not None:
            sock.max_value = maximum
        if subtype is not None:
            sock.subtype = subtype
        return sock

    def createNodetree(self, name):
        node_tree = self.node_tree = bpy.data.node_groups.new(
            "." + name, "GeometryNodeTree"
        )
        node_tree.color_tag = "GEOMETRY"
        node_tree.description = "Native tris-to-quads, toggleable"

        self._sock("Mesh", "INPUT", "NodeSocketGeometry")
        cache_sock = self._sock("PQ Cache", "INPUT", "NodeSocketObject")
        cache_sock.hide_value = True
        cache_sock.hide_in_modifier = True
        self._sock("Mesh", "OUTPUT", "NodeSocketGeometry")

        group_input = node_tree.nodes.new("NodeGroupInput")
        group_input.location = (-640, 0)
        group_output = node_tree.nodes.new("NodeGroupOutput")
        group_output.location = (460, 0)

        # Guard: when the cache is empty (node just added, before the first
        # bake), pass the input geometry through so the object stays visible.
        info = node_tree.nodes.new("GeometryNodeObjectInfo")
        info.name = "PQ Object Info"
        info.label = iface_("Baked cache (click the node button to update)")
        info.location = (-420, -260)

        domain_size = node_tree.nodes.new("GeometryNodeAttributeDomainSize")
        domain_size.name = "PQ Cache Size"
        domain_size.location = (-200, -260)

        cache_ok = node_tree.nodes.new("FunctionNodeCompare")
        cache_ok.name = "PQ Cache Valid"
        cache_ok.data_type = "INT"
        cache_ok.operation = "GREATER_THAN"
        cache_ok.location = (0, -260)
        cache_ok.inputs["B"].default_value = 0

        cache_switch = node_tree.nodes.new("GeometryNodeSwitch")
        cache_switch.name = "PQ Cache Switch"
        cache_switch.label = iface_("Use cached result only when available")
        cache_switch.input_type = "GEOMETRY"
        cache_switch.location = (220, -120)

        switch = node_tree.nodes.new("GeometryNodeSwitch")
        switch.name = "PQ Switch"
        switch.label = iface_("Enable / disable (disabled passes input through)")
        switch.input_type = "GEOMETRY"
        switch.location = (440, 0)
        switch.inputs["Switch"].default_value = True

        node_tree.links.new(group_input.outputs["PQ Cache"], info.inputs["Object"])
        node_tree.links.new(info.outputs["Geometry"], domain_size.inputs["Geometry"])
        node_tree.links.new(domain_size.outputs["Point Count"], cache_ok.inputs["A"])
        node_tree.links.new(cache_ok.outputs["Result"], cache_switch.inputs["Switch"])
        node_tree.links.new(group_input.outputs["Mesh"], cache_switch.inputs["False"])
        node_tree.links.new(info.outputs["Geometry"], cache_switch.inputs["True"])
        node_tree.links.new(cache_switch.outputs["Output"], switch.inputs["True"])
        node_tree.links.new(group_input.outputs["Mesh"], switch.inputs["False"])
        node_tree.links.new(switch.outputs["Output"], group_output.inputs["Mesh"])

    def draw_buttons(self, context, layout):
        del context
        layout.prop(self, "enable", text=iface_("Enable"))
        layout.prop(self, "face_angle", text=iface_("Max Face Angle"))
        layout.prop(self, "shape_angle", text=iface_("Max Shape Angle"))
        layout.prop(self, "topology_influence", text=iface_("Topology Influence"))
        layout.separator()
        layout.prop(self, "cmp_uvs", text=iface_("Compare UVs"))
        layout.prop(self, "cmp_vcols", text=iface_("Compare Color Attributes"))
        layout.prop(self, "cmp_seam", text=iface_("Compare Seam"))
        layout.prop(self, "cmp_sharp", text=iface_("Compare Sharp"))
        layout.prop(self, "cmp_materials", text=iface_("Compare Materials"))
        layout.separator()
        layout.operator(
            "node.preview_quads_bake",
            text=iface_("Bake / Update Quads"),
            icon="FILE_REFRESH",
        )
        layout.label(text=iface_("Disabled passes the original geometry through"), icon="INFO")


def menu_draw(self, context):
    del context
    props = self.layout.operator("node.add_node", text=iface_(GeometryNodePreviewQuads.bl_label))
    props.type = GeometryNodePreviewQuads.__name__
    props.use_transform = True


node_classes = (
    NODE_OT_PreviewQuadsBake,
    GeometryNodePreviewQuads,
)


_last_mode = [None]
_edit_session_objects = []
_pending_objects = []
_timer_active = [False]
_auto_baking = [False]
_health_retry = {}


def _current_mode():
    """Read bpy.context.mode defensively (may be restricted during register)."""
    try:
        return bpy.context.mode
    except Exception:
        return None


def _tree_ready(top, node):
    """False while the node tree is still half-wired; avoid baking empty geometry."""
    if top is None or node is None:
        return False
    mesh_in = node.inputs.get("Mesh")
    if mesh_in is None or not mesh_in.is_linked:
        return False
    for nd in top.nodes:
        if nd.bl_idname == "NodeGroupOutput":
            return any(sock.is_linked for sock in nd.inputs)
    return False


def _needs_health_bake(obj, mod, node):
    """True when the modifier's cache is missing or belongs to another object."""
    if not getattr(node, "enable", True):
        return False
    top = node.id_data
    if not _tree_ready(top, node):
        return False
    if len(obj.data.vertices) == 0:
        return False
    expected = "PreviewQuads_Bake_" + obj.name
    cache = bpy.data.objects.get(expected)
    if cache is None or cache.data is None or len(cache.data.vertices) == 0:
        return True
    sock_id = GeometryNodePreviewQuads._top_socket_id(top)
    if sock_id is None:
        return True
    try:
        val = getattr(mod.properties.inputs, sock_id).value
    except Exception:
        return True
    return val is None or val.name != expected


def _schedule_auto_bake(delay):
    if _auto_baking[0] or _timer_active[0]:
        return
    _timer_active[0] = True
    bpy.app.timers.register(_run_auto_bake, first_interval=delay)


@bpy.app.handlers.persistent
def _auto_bake_on_exit_edit(scene, depsgraph):
    """Refresh caches on Edit Mode exit and heal missing/foreign caches."""
    del scene, depsgraph
    if _auto_baking[0]:
        return
    mode = _current_mode()
    prev = _last_mode[0]
    _last_mode[0] = mode
    if mode is None:
        return

    # Remember exactly which objects entered Edit Mode, so unrelated selected
    # objects are never re-baked on exit.
    if prev == "OBJECT" and mode == "EDIT_MESH":
        _edit_session_objects[:] = [
            obj.name for obj in getattr(bpy.context, "selected_editable_objects", [])
            if obj.type == "MESH"
        ]
        return
    if mode != "OBJECT":
        return

    if prev == "EDIT_MESH" and mode == "OBJECT":
        names = _edit_session_objects[:]
        _edit_session_objects.clear()
        if not names:
            names = [obj.name for obj in getattr(bpy.context, "selected_objects", [])
                     if obj.type == "MESH"]
        _pending_objects[:] = names
        _schedule_auto_bake(0.05)
    else:
        # New modifier, copied modifier, added node or renamed object.
        _schedule_auto_bake(0.15)


def _run_auto_bake():
    """Run queued bakes outside the depsgraph callback to avoid re-entrancy."""
    _timer_active[0] = False
    if _current_mode() != "OBJECT":
        return None
    _auto_baking[0] = True
    done = []
    try:
        names = list(_pending_objects)
        _pending_objects.clear()
        for name in names:
            obj = bpy.data.objects.get(name)
            if obj is None:
                continue
            try:
                for mod in obj.modifiers:
                    if mod.type != "NODES":
                        continue
                    node = _find_ttq_node(mod.node_group)
                    if node is not None:
                        if getattr(node, "enable", True) and _tree_ready(node.id_data, node):
                            _bake_object(node, obj)
                            done.append(name)
                        break
            except Exception as e:
                print(f"[PreviewQuads] auto bake failed on '{name}': {e!r}")

        # Heal objects whose cache is missing or points at another object's
        # cache (first node added, Ctrl+L Copy Modifiers, duplicated/renamed object).
        for obj in bpy.data.objects:
            if obj.type != "MESH":
                continue
            for mod in obj.modifiers:
                if mod.type != "NODES" or mod.node_group is None:
                    continue
                node = _find_ttq_node(mod.node_group)
                if node is None:
                    continue
                key = (obj.name, mod.node_group.as_pointer())
                if not _needs_health_bake(obj, mod, node):
                    break
                now = time.monotonic()
                if now - _health_retry.get(key, 0.0) < 2.0:
                    break
                try:
                    _bake_object(node, obj)
                    _health_retry.pop(key, None)
                    done.append(obj.name)
                except Exception as e:
                    _health_retry[key] = now
                    print(f"[PreviewQuads] auto bake failed on '{obj.name}': {e!r}")
                break
    finally:
        _auto_baking[0] = False
    if done:
        print("[PreviewQuads] auto-baked:", ", ".join(dict.fromkeys(done)))
    return None


def register_auto_bake():
    _last_mode[0] = _current_mode()
    _edit_session_objects.clear()
    _pending_objects.clear()
    _timer_active[0] = False
    _auto_baking[0] = False
    _health_retry.clear()
    handlers = bpy.app.handlers.depsgraph_update_post
    if _auto_bake_on_exit_edit not in handlers:
        handlers.append(_auto_bake_on_exit_edit)
    if _last_mode[0] == "OBJECT":
        _schedule_auto_bake(0.2)


def unregister_auto_bake():
    handlers = bpy.app.handlers.depsgraph_update_post
    while _auto_bake_on_exit_edit in handlers:
        handlers.remove(_auto_bake_on_exit_edit)
    _last_mode[0] = None
    _edit_session_objects.clear()
    _pending_objects.clear()
    _timer_active[0] = False
    _auto_baking[0] = False
    _health_retry.clear()
