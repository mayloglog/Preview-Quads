English | [简体中文](README_zh-CN.md)

![Tris to Quads node in Geometry Nodes](image/image1.png)

![Tris to Quads node in Chinese UI](image/image2.png)

**Preview Quads** is a non-destructive, real-time triangulated-to-quad preview tool. It lets you see how a triangulated mesh will look after conversion to quads without modifying the original mesh, and apply the result with a single click once you are satisfied.

In my own workflow, it serves as a pre-conversion step to manually clean up edges that Blender's built-in **Tris to Quads** algorithm handles incorrectly before performing the actual quad conversion.

Besides the sidebar panel, the add-on also provides a **Tris to Quads** node in the Geometry Nodes editor. It brings the same native conversion into a node-based, modifier-style workflow: feed in a Mesh and the quadded result flows downstream automatically once wired; click **Bake / Update Quads** on the node to refresh manually. The node exposes only a Mesh input and a Mesh output, with all parameters editable on the node body. This makes it easy to combine quad conversion with other geometry nodes or reuse it across objects through the modifier stack.

## Features

- **Non-destructive**: The original triangulated mesh is fully preserved. Toggle the preview on and off at any time, and revert instantly.
  
- **One-click apply**: Write the conversion result back to the source mesh when satisfied. Supports **Ctrl+Z** undo.
  
- **Consistent with the native algorithm**: Uses Blender's built-in **Tris to Quads** algorithm under the hood, producing results identical to the operation in Edit Mode.
  
- **Full parameter control**: Supports face angle threshold, shape angle threshold, and consistency comparison for UVs, color attributes, seams, sharp edges, and materials.
  
- **Geometry Nodes integration**: A new **Tris to Quads** node is available in the Geometry Nodes editor. It uses Blender's native tris-to-quads algorithm. The node has only a Mesh input and a Mesh output; all parameters are editable directly on the node body. The cache is maintained automatically (first wiring, leaving Edit Mode, Ctrl+L modifier copy/link, duplicating or renaming objects); click **Bake / Update Quads** on the node for other changes.

## Geometry Nodes node

Add **Tris to Quads** from `Add > Mesh > Operations` in the Geometry Nodes editor.

- The node takes a Mesh input and outputs Mesh. All other controls live on the node body, not as sockets. Internally the node group also carries a hidden Object input named **PQ Cache** to bind each object's dedicated cache; it is hidden from both the node and the modifier panel.
- **Enable** off passes the original geometry through; on outputs the baked quad result.
- Adjustable properties on the node: **Max Face Angle**, **Max Shape Angle**, **Topology Influence**, and comparison toggles for UVs, color attributes, seams, sharp edges, and materials.
- The first bake runs automatically once the node is wired into a modifier. Click **Bake / Update Quads** on the node to recompute the result with Blender's native algorithm. The bake button reads the geometry upstream of the current Geometry Nodes modifier, runs the native conversion, and stores the result in an internal cache object.
- The cache is refreshed automatically when you leave Edit Mode on the edited object(s), covering both single-object and multi-object editing. Copying or linking a modifier with Ctrl+L, duplicating or renaming an object also heals its cache automatically. While the cache is empty the node passes the input geometry through, so the object never disappears. Healing runs on a short delay (~0.05–0.15 s), so a copied modifier may briefly show the source object's cached geometry before switching to its own; it is skipped while **Enable** is off, while the node tree is not fully wired, or on empty meshes.
- The result is cache-based rather than re-evaluated every frame, but the Enable toggle is live. To switch it on and off like a modifier, disable the Geometry Nodes modifier itself.

## Use Cases

- **Architectural and hard-surface modeling**: Quickly restore clean quad topology from triangulated meshes produced by CAD imports or boolean operations.
  
- **Game asset optimization**: Check the quad conversion result before export, or reverse-convert to a clean, sculptable quad mesh.
  
- **Scan and sculpt post-processing**: Handle high-density triangulated meshes and evaluate the feasibility of quad conversion.
  
- **Teaching and demonstration**: Visually compare the topological differences between triangulated and quad meshes.

## Known Limitations

### Sidebar (N-panel) mode

- You cannot toggle the preview while in Edit Mode.
- Edits made to the preview object cannot be transferred back to the original object.
- If you have a better approach to handle these limitations, feel free to submit a change to me on GitHub.

### Geometry Nodes mode

- The result is a baked cache and is not re-evaluated every frame. Cache setup and Edit Mode edits are handled automatically, but **automatic updates do not cover all cases**. Click **Bake / Update Quads** on the node manually in these situations:
  - Node parameters changed (angle thresholds, topology influence, or comparison toggles).
  - Upstream modifiers or their settings changed outside Edit Mode, or the node group wiring changed.
  - Undo/Redo (Ctrl+Z / Ctrl+Shift+Z) reverted mesh edits, or the mesh was modified in Object Mode (for example via Python).
- The **Enable** toggle itself is live, but only the toggle is live; the cached result does not update automatically. Automatic baking is skipped while **Enable** is off, and turning it back on triggers an automatic catch-up bake.
- The node only processes mesh geometry. Non-mesh content in the input such as curves, instances, and volumes is neither converted nor preserved in the baked output.
- Each object gets its own bake cache, so multiple objects can share the same node group without conflicts. Missing or foreign caches are healed automatically. Renaming an object creates a new cache automatically, but the old hidden cache object (`PreviewQuads_Bake_<old name>`) remains in the file (hidden, no render impact).
- The baked result depends on a hidden cache object created by the add-on. When opening the file in Blender without this add-on installed, the node will appear undefined and the cached result may be unavailable.
- The limitations of Blender's native operator still apply: for example, when UV, color, seam, sharp, or material comparison is enabled, some triangles may not be merged; an odd number of triangles may also leave unmerged triangles.
