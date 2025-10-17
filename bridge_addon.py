bl_info = {
    "name": "Codex Bridge",
    "author": "GPT-5-Codex",
    "version": (0, 1, 0),
    "blender": (3, 3, 0),
    "location": "View3D > Sidebar > Codex Bridge",
    "category": "Node",
    "description": "Apply Geometry Nodes operations from Codex watch folder",
}

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import bpy
from bpy.props import (
    BoolProperty,
    FloatProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import Operator, Panel, PropertyGroup


def _log(message: str):
    print(f"[Codex Bridge] {message}")


class CodexBridgeSettings(PropertyGroup):
    watch_folder: StringProperty(
        name="Watch Folder",
        subtype="DIR_PATH",
        description="Folder containing inbox, results, and ref subfolders",
        default="",
    )

    auto_apply: BoolProperty(
        name="Auto Apply",
        description="Automatically poll and apply pending Geometry Nodes operations",
        default=False,
        update=lambda self, context: ensure_timer_running(self),
    )

    screenshot_after_apply: BoolProperty(
        name="Screenshot After Apply",
        description="Capture a viewport screenshot after successful apply",
        default=False,
    )

    poll_seconds: FloatProperty(
        name="Poll Seconds",
        description="Interval between automatic polls of the watch folder",
        default=1.0,
        min=0.1,
        max=10.0,
    )


def get_settings(context) -> Optional["CodexBridgeSettings"]:
    scene = context.scene if context else bpy.context.scene
    if scene is None or not hasattr(scene, "codex_bridge_settings"):
        return None
    return scene.codex_bridge_settings


def ensure_group_io(node_tree: bpy.types.NodeTree) -> Tuple[bpy.types.Node, bpy.types.Node]:
    inputs = node_tree.nodes.get("Group Input")
    outputs = node_tree.nodes.get("Group Output")
    if inputs is None:
        inputs = node_tree.nodes.new("NodeGroupInput")
        inputs.location = (-400, 0)
    if outputs is None:
        outputs = node_tree.nodes.new("NodeGroupOutput")
        outputs.location = (400, 0)
    return inputs, outputs


def ensure_geometry_nodes_modifier(
    obj: bpy.types.Object,
    modifier_name: str,
    group_name: str,
) -> Tuple[bpy.types.Modifier, bpy.types.NodeTree]:
    modifier = obj.modifiers.get(modifier_name)
    if modifier is None or modifier.type != "NODES":
        if modifier is not None and modifier.type != "NODES":
            obj.modifiers.remove(modifier)
        modifier = obj.modifiers.new(modifier_name, "NODES")

    node_tree = bpy.data.node_groups.get(group_name)
    if node_tree is None or node_tree.bl_idname != "GeometryNodeTree":
        node_tree = bpy.data.node_groups.new(group_name, "GeometryNodeTree")
        ensure_group_io(node_tree)

    if modifier.node_group != node_tree:
        modifier.node_group = node_tree

    return modifier, node_tree


def find_node(node_tree: bpy.types.NodeTree, node_id: str) -> Optional[bpy.types.Node]:
    if not node_id:
        return None
    return node_tree.nodes.get(node_id)


def set_node_name(node: bpy.types.Node, node_id: str):
    node.name = node_id
    node.label = node_id


def find_socket(
    node: bpy.types.Node, socket_name: str, *, is_output: bool
) -> Optional[bpy.types.NodeSocket]:
    sockets = node.outputs if is_output else node.inputs
    for socket in sockets:
        if socket.name == socket_name:
            return socket
    return None


def set_socket_default(socket: bpy.types.NodeSocket, value):
    try:
        socket.default_value = value
    except Exception as exc:
        raise RuntimeError(f"Failed to set default for socket '{socket.name}': {exc}")


def expose_input(
    node_tree: bpy.types.NodeTree,
    target_socket: bpy.types.NodeSocket,
    name: str,
    default_value=None,
):
    group_input, _ = ensure_group_io(node_tree)

    interface_socket = node_tree.inputs.get(name)
    if interface_socket is None:
        socket_type = getattr(target_socket, "bl_socket_idname", target_socket.bl_idname)
        interface_socket = node_tree.inputs.new(socket_type, name)
    else:
        interface_socket.name = name

    output_socket = None
    for socket in group_input.outputs:
        if socket.name == interface_socket.name:
            output_socket = socket
            break
    if output_socket is None:
        node_tree.update_tag()
        for socket in group_input.outputs:
            if socket.name == interface_socket.name:
                output_socket = socket
                break
    if output_socket is None:
        raise RuntimeError(f"Failed to expose input '{name}'")

    if default_value is not None:
        try:
            interface_socket.default_value = default_value
        except Exception:
            pass

    node_tree.links.new(output_socket, target_socket)


def layout_nodes(node_tree: bpy.types.NodeTree, grid: float):
    if grid <= 0:
        return
    for node in node_tree.nodes:
        x, y = node.location
        node.location = (
            round(x / grid) * grid,
            round(y / grid) * grid,
        )


def capture_viewport_screenshot(results_dir: Path) -> Tuple[bool, str]:
    filepath = results_dir / "last_view.png"
    wm = bpy.context.window_manager

    for window in wm.windows:
        screen = window.screen
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            for region in area.regions:
                if region.type == "WINDOW":
                    override = {
                        "window": window,
                        "screen": screen,
                        "area": area,
                        "region": region,
                    }
                    try:
                        bpy.ops.screen.screenshot(
                            override,
                            filepath=str(filepath),
                            check_existing=False,
                        )
                        return True, str(filepath)
                    except Exception as exc:
                        return False, f"Screenshot failed: {exc}"
    return False, "No VIEW_3D region available"


def _coerce_value(value):
    if value is None:
        return None
    if isinstance(value, (int, float, bool, str)):
        return value
    if hasattr(value, "to_tuple"):
        try:
            return list(value)
        except Exception:
            pass
    if isinstance(value, (tuple, list)):
        return [_coerce_value(v) for v in value]
    try:
        return list(value)
    except Exception:
        return str(value)


def snapshot_socket(socket: bpy.types.NodeSocket) -> Dict:
    data = {
        "name": socket.name,
        "type": getattr(socket, "bl_socket_idname", socket.bl_idname),
        "is_linked": socket.is_linked,
    }
    if hasattr(socket, "default_value"):
        try:
            data["default"] = _coerce_value(socket.default_value)
        except Exception:
            data["default"] = None
    return data


def write_node_snapshot(
    node_tree: bpy.types.NodeTree,
    results_path: Path,
    object_name: Optional[str],
    modifier_name: str,
    group_name: str,
) -> Path:
    results_path.mkdir(parents=True, exist_ok=True)
    data = {
        "object": object_name,
        "modifier": modifier_name,
        "group": group_name,
        "nodes": [],
        "links": [],
        "time": time.time(),
    }

    for node in node_tree.nodes:
        data["nodes"].append(
            {
                "name": node.name,
                "label": node.label,
                "type": node.bl_idname,
                "location": [float(node.location[0]), float(node.location[1])],
                "inputs": [snapshot_socket(sock) for sock in node.inputs],
                "outputs": [snapshot_socket(sock) for sock in node.outputs],
            }
        )

    for link in node_tree.links:
        data["links"].append(
            {
                "from_node": link.from_node.name,
                "from_socket": link.from_socket.name,
                "to_node": link.to_node.name,
                "to_socket": link.to_socket.name,
            }
        )

    snapshot_path = results_path / "gn_snapshot.json"
    with snapshot_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    return snapshot_path


@dataclass
class ApplyContext:
    target_object: Optional[bpy.types.Object]
    modifier_name: str
    group_name: str
    node_tree: Optional[bpy.types.NodeTree]


def ensure_context(
    data: Dict,
    view_layer: bpy.types.ViewLayer,
) -> ApplyContext:
    modifier_name = data.get("modifier_name") or "GN_Main"
    group_name = data.get("group_name") or modifier_name

    target_name = data.get("target_object")
    if target_name:
        target_object = bpy.data.objects.get(target_name)
    else:
        target_object = view_layer.objects.active

    if target_object is None:
        raise RuntimeError("No target object specified and no active object available")

    _, node_tree = ensure_geometry_nodes_modifier(target_object, modifier_name, group_name)

    return ApplyContext(
        target_object=target_object,
        modifier_name=modifier_name,
        group_name=node_tree.name,
        node_tree=node_tree,
    )


def execute_operation(apply_ctx: ApplyContext, op: Dict) -> str:
    node_tree = apply_ctx.node_tree
    nodes = node_tree.nodes
    links = node_tree.links

    operation = op.get("op")
    if operation == "ensure_gn_modifier":
        ensure_geometry_nodes_modifier(
            apply_ctx.target_object,
            apply_ctx.modifier_name,
            apply_ctx.group_name,
        )
        return "ok"

    if operation == "gn_add_node":
        node_type = op.get("type")
        node_id = op.get("id")
        if not node_type or not node_id:
            raise RuntimeError("gn_add_node requires 'type' and 'id'")
        node = nodes.new(node_type)
        set_node_name(node, node_id)
        ui = op.get("ui")
        if ui and len(ui) == 2:
            node.location = (float(ui[0]), float(ui[1]))
        return "ok"

    if operation == "gn_set_prop":
        node_id = op.get("id")
        props = op.get("props", {})
        node = find_node(node_tree, node_id)
        if node is None:
            raise RuntimeError(f"Node '{node_id}' not found")
        for key, value in props.items():
            if hasattr(node, key):
                setattr(node, key, value)
                continue
            socket = find_socket(node, key, is_output=False)
            if socket:
                set_socket_default(socket, value)
                continue
            socket = find_socket(node, key, is_output=True)
            if socket:
                set_socket_default(socket, value)
                continue
            raise RuntimeError(f"Property '{key}' not found on node '{node_id}'")
        return "ok"

    if operation == "gn_set_input":
        node_id = op.get("id")
        socket_name = op.get("socket")
        value = op.get("value")
        node = find_node(node_tree, node_id)
        if node is None:
            raise RuntimeError(f"Node '{node_id}' not found")
        socket = find_socket(node, socket_name, is_output=False)
        if socket is None:
            raise RuntimeError(f"Input socket '{socket_name}' not found on node '{node_id}'")
        if socket.is_linked:
            raise RuntimeError(f"Input socket '{socket_name}' on node '{node_id}' already linked")
        set_socket_default(socket, value)
        return "ok"

    if operation == "gn_link":
        src = op.get("from", {})
        dst = op.get("to", {})
        src_node = find_node(node_tree, src.get("id"))
        dst_node = find_node(node_tree, dst.get("id"))
        if src_node is None or dst_node is None:
            raise RuntimeError("Link nodes not found")
        out_socket = find_socket(src_node, src.get("socket"), is_output=True)
        in_socket = find_socket(dst_node, dst.get("socket"), is_output=False)
        if out_socket is None or in_socket is None:
            raise RuntimeError("Link sockets not found")
        links.new(out_socket, in_socket)
        return "ok"

    if operation == "gn_link_to_output":
        src = op.get("from", {})
        src_node = find_node(node_tree, src.get("id"))
        if src_node is None:
            raise RuntimeError("Output link node not found")
        out_socket = find_socket(src_node, src.get("socket"), is_output=True)
        if out_socket is None:
            raise RuntimeError("Output socket not found")
        _, group_output = ensure_group_io(node_tree)
        geo_input = find_socket(group_output, "Geometry", is_output=False)
        if geo_input is None:
            geo_input = group_output.inputs.new("NodeSocketGeometry", "Geometry")
        # Remove existing links to Geometry input
        for link in list(node_tree.links):
            if link.to_socket == geo_input:
                node_tree.links.remove(link)
        links.new(out_socket, geo_input)
        return "ok"

    if operation == "gn_expose_input":
        node_id = op.get("id")
        socket_name = op.get("socket")
        expose_name = op.get("name")
        default_value = op.get("default")
        node = find_node(node_tree, node_id)
        if node is None:
            raise RuntimeError(f"Node '{node_id}' not found")
        target_socket = find_socket(node, socket_name, is_output=False)
        if target_socket is None:
            raise RuntimeError(f"Input socket '{socket_name}' not found on node '{node_id}'")
        expose_input(node_tree, target_socket, expose_name, default_value)
        return "ok"

    if operation == "gn_delete_node":
        node_id = op.get("id")
        node = find_node(node_tree, node_id)
        if node:
            nodes.remove(node)
        return "ok"

    if operation == "gn_rename_node":
        node_id = op.get("id")
        new_id = op.get("new_id")
        node = find_node(node_tree, node_id)
        if node is None:
            raise RuntimeError(f"Node '{node_id}' not found")
        set_node_name(node, new_id)
        return "ok"

    if operation == "gn_layout":
        grid = float(op.get("grid", 20))
        layout_nodes(node_tree, grid)
        return "ok"

    raise RuntimeError(f"Unknown op '{operation}'")


def process_ops(settings: CodexBridgeSettings) -> Dict:
    if not settings.watch_folder:
        raise RuntimeError("Watch Folder is not configured")

    watch_path = Path(settings.watch_folder).expanduser()
    inbox_path = watch_path / "inbox" / "ops.json"
    results_path = watch_path / "results"
    results_path.mkdir(parents=True, exist_ok=True)

    if not inbox_path.exists():
        raise FileNotFoundError("No ops.json to process")

    with inbox_path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)

    context_info = ensure_context(data, bpy.context.view_layer)
    operations = data.get("operations", [])
    if not isinstance(operations, list):
        raise RuntimeError("'operations' must be a list")

    apply_results: List[Dict[str, str]] = []
    ok = True
    for op in operations:
        try:
            status = execute_operation(context_info, op)
        except Exception as exc:
            ok = False
            status = f"error: {exc}"
        apply_results.append({"op": op.get("op", "?"), "status": status})

    report = {
        "ok": ok,
        "target_object": context_info.target_object.name if context_info.target_object else None,
        "modifier_name": context_info.modifier_name,
        "group_name": context_info.group_name,
        "apply_result": apply_results,
        "screenshot": {"status": "disabled", "path": None},
        "time": time.time(),
    }

    if settings.screenshot_after_apply:
        if ok:
            success, message = capture_viewport_screenshot(results_path)
            if success:
                report["screenshot"] = {"status": "ok", "path": message}
            else:
                report["screenshot"] = {"status": f"screenshot failed: {message}", "path": None}
        else:
            report["screenshot"] = {"status": "skipped: apply failed", "path": None}

    try:
        snapshot_path = write_node_snapshot(
            node_tree=context_info.node_tree,
            results_path=results_path,
            object_name=context_info.target_object.name if context_info.target_object else None,
            modifier_name=context_info.modifier_name,
            group_name=context_info.group_name,
        )
        report["snapshot"] = str(snapshot_path)
    except Exception as exc:
        _log(f"Snapshot failed: {exc}")

    report_path = results_path / "report.json"
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)

    inbox_path.unlink(missing_ok=True)

    bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=1)

    return report


def try_process_ops(settings: CodexBridgeSettings) -> Optional[Dict]:
    try:
        return process_ops(settings)
    except FileNotFoundError:
        return None
    except Exception as exc:
        _log(f"Failed to apply ops: {exc}")
        report = {
            "ok": False,
            "error": str(exc),
            "time": time.time(),
        }
        if settings.watch_folder:
            results_path = Path(settings.watch_folder).expanduser() / "results"
            results_path.mkdir(parents=True, exist_ok=True)
            report_path = results_path / "report.json"
            with report_path.open("w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=2)
        return report


_timer_active = False


def _timer_callback():
    global _timer_active
    settings = get_settings(bpy.context)
    if not settings or not settings.auto_apply:
        _timer_active = False
        return None
    try_process_ops(settings)
    return max(settings.poll_seconds, 0.1)


def ensure_timer_running(settings):
    global _timer_active
    if not settings:
        return
    if settings.auto_apply and not _timer_active:
        bpy.app.timers.register(_timer_callback, first_interval=max(settings.poll_seconds, 0.1))
        _timer_active = True
    elif not settings.auto_apply and _timer_active:
        try:
            bpy.app.timers.unregister(_timer_callback)
        except ValueError:
            pass
        _timer_active = False


class CODEXBRIDGE_OT_apply_now(Operator):
    bl_idname = "codex_bridge.apply_now"
    bl_label = "Apply Pending ops.json"
    bl_description = "Process watch/inbox/ops.json once"

    def execute(self, context):
        settings = get_settings(context)
        report = try_process_ops(settings)
        if report is None:
            self.report({"INFO"}, "No ops.json found")
            return {"CANCELLED"}
        if report.get("ok", False):
            self.report({"INFO"}, "Geometry Nodes operations applied")
        else:
            self.report({"WARNING"}, "Apply completed with errors")
        return {"FINISHED"}


class CODEXBRIDGE_OT_snapshot_now(Operator):
    bl_idname = "codex_bridge.snapshot_now"
    bl_label = "Write GN Snapshot"
    bl_description = "Capture the active object's first Geometry Nodes modifier state"

    def execute(self, context):
        settings = get_settings(context)
        if not settings or not settings.watch_folder:
            self.report({"WARNING"}, "Set Watch Folder before capturing snapshot")
            return {"CANCELLED"}

        obj = context.view_layer.objects.active
        if obj is None:
            self.report({"WARNING"}, "Select an object with a Geometry Nodes modifier")
            return {"CANCELLED"}

        modifier = next((m for m in obj.modifiers if m.type == "NODES" and m.node_group), None)
        if modifier is None:
            self.report({"WARNING"}, "Active object has no Geometry Nodes modifier")
            return {"CANCELLED"}

        results_path = Path(settings.watch_folder).expanduser() / "results"
        try:
            snapshot_path = write_node_snapshot(
                node_tree=modifier.node_group,
                results_path=results_path,
                object_name=obj.name,
                modifier_name=modifier.name,
                group_name=modifier.node_group.name,
            )
        except Exception as exc:
            self.report({"ERROR"}, f"Snapshot failed: {exc}")
            return {"CANCELLED"}

        self.report({"INFO"}, f"Snapshot saved to {snapshot_path.name}")
        return {"FINISHED"}


class CODEXBRIDGE_PT_panel(Panel):
    bl_label = "Codex Bridge"
    bl_idname = "CODEXBRIDGE_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Codex Bridge"

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def draw(self, context):
        layout = self.layout
        settings = get_settings(context)

        if not settings:
            layout.label(text="Codex Bridge unavailable")
            return

        layout.prop(settings, "watch_folder")
        layout.prop(settings, "auto_apply")
        layout.prop(settings, "screenshot_after_apply")
        layout.prop(settings, "poll_seconds")
        layout.operator(CODEXBRIDGE_OT_apply_now.bl_idname, icon="FILE_REFRESH")
        layout.operator(CODEXBRIDGE_OT_snapshot_now.bl_idname, icon="TEXT")


classes = (
    CodexBridgeSettings,
    CODEXBRIDGE_OT_apply_now,
    CODEXBRIDGE_OT_snapshot_now,
    CODEXBRIDGE_PT_panel,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.codex_bridge_settings = PointerProperty(type=CodexBridgeSettings)


def unregister():
    global _timer_active
    if _timer_active:
        try:
            bpy.app.timers.unregister(_timer_callback)
        except ValueError:
            pass
        _timer_active = False
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    if hasattr(bpy.types.Scene, "codex_bridge_settings"):
        del bpy.types.Scene.codex_bridge_settings


if __name__ == "__main__":
    register()
