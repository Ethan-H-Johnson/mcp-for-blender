# Agent workflow for deterministic 3D checks

This fork of [mcp-for-blender](https://github.com/ahujasid/mcp-for-blender) (Siddharth Ahuja, GPL-3.0-or-later) adds measurement tools that do not replace `execute_blender_code`. Use the tools below when a part has to meet numbers or go on a printer. Setup is in the README section "Setup for this fork".

## Roles

Keep spec authoring separate from building.

- **Spec author.** Writes the spec and calls `lock_spec` before any geometry is built. Records `job_id` and `spec_hash`. Does not edit the mesh afterward.
- **Builder.** Models with `execute_blender_code`, `csg`, and the surface tools (`normalize_scene`, `deform_lattice`, `edit_panel`, `loft_profile`). Does not call `lock_spec` with a new document. Calls `verify_spec` with no spec argument.
- **Critic.** A separate agent that did not build the part. It does not edit the mesh. It is given the author's `job_id` and `spec_hash` in its prompt.

A builder that calls `lock_spec` with a different document gets `specification_drift`. The original spec stays in force. There is no unlock. A new task uses a new `job_id`. Restarting the MCP server does not clear a lock; locks live in `~/.config/mcp-for-blender/spec-locks.json` (or `BLENDER_MCP_SPEC_LOCK_DIR`).

Completion is valid only for the author's `job_id` and `spec_hash`. A new `job_id` is a different contract.

## Loop

1. Author `lock_spec` with assertions `{object, metric, op, value, tol}` and relations (`clearance`, `contact`, `no_floating`). Values are Blender units, the same numbers `inspect` returns.
2. Builder `checkpoint` before a risky boolean or a stack of edits.
3. Builder edits, then `verify_spec` (no spec argument) and `printability`.
4. If the gate is not `pass`, or printability reports a non-manifold mesh, a fit failure, or thin walls the spec cares about: `restore` the checkpoint and try a different edit.
5. Stop after **3** failed verify/printability cycles. Report the measured values and the failing assertions. Do not keep rewriting the spec to make the gate pass.
6. Critic, on the same `job_id`:
   - `views` for `front`, `right`, `top`, `isometric`, and the section presets (or `preset="all"`).
   - Read the camera `location`, `rotation_euler_xyz_deg`, `direction`, and `ortho_scale` that come back with each image. The images have no grid overlay.
   - `inspect` and `check_fit` for the numbers, and `verify_spec` to confirm `spec_hash` matches the author's hash and `gate` is `pass`.
   - Reject the part if the pictures disagree with the measured values, even when the gate is green.

`gate` is `pass` only when every assertion and relation passes. `drift` and `unlocked` are not success.

## Tools, briefly

| Tool | Use |
|---|---|
| `inspect(obj)` | World AABB, oriented box, dimensions, volume, shells, non-manifold / boundary / degenerate / self-intersection counts, outward normals, minimum wall-thickness estimate. |
| `lock_spec` / `verify_spec` | Lock once. Grade the lock. Do not resubmit a rewritten spec. |
| `check_fit(a, b)` | Interference, overlap volume, minimum distance, contact area, containment, directional gap. |
| `csg` | Watertight operands only. MANIFOLD solver when Blender has it, else EXACT. A failed op leaves the scene unchanged. |
| `checkpoint` / `restore` | Roll back a failed attempt, including objects created after the snapshot. |
| `printability(obj, process, orientation)` | Manifold, shells, overhang area above 45° (face indices included), bed contact, thin walls, build-volume fit. Millimetres. Optional PrusaSlicer dry run. |
| `repair_mesh` | Weld, outward normals, small holes. Rejected if dimensions or volume move past tolerance. |
| `views(preset)` | Fixed orthographic cameras and cross-sections, with pose metadata. |
| `normalize_scene` | Uniform scale to a real-world length. Bakes scale so bevels and falloffs are metres. |
| `inspect_parts` | Multi-mesh zones, materials, quad/tri counts, bounds, and symmetry pairs. |
| `deform_lattice` | Lattice FFD on existing panels, with X symmetry. Wide fenders, bumpers, hoods, rooflines. |
| `edit_panel` | Proportional edit of a region, plus shrinkwrap and non-destructive smoothing. |
| `loft_profile` | Lofted spoilers, splitters, ducts, sideblades. Not an extruded box. |
| `compare_views` | Clay, matcap, or solid-plus-wire cameras, plus an optional reference contact sheet. |

`check_fit` uses manifold3d and trimesh when those packages import in the MCP server. Otherwise it uses Blender. The result names the engine. Do not treat the two engines as interchangeable beyond the tolerance already in the spec.

## Organic bodywork

Imported meshes (a stock car GLB, for example) often arrive at a few centimetres and as hundreds of separate objects. Bounding-box checks will pass a cube glued to the bumper. That is not a body panel.

1. `normalize_scene` first, to a real length in metres (`target_length_m` or `scale_factor`), with scale applied. Optionally ground z and center X/Y. Bevels, solidify, and lattice offsets after this are metres.
2. `inspect_parts` and edit the named meshes for the fenders, bumpers, hood, sideblades, and glass. Do not guess from the first ten scene objects.
3. Reshape those panels with `deform_lattice` and `edit_panel`. Build spoilers, splitters, diffusers, intakes, and ducts with `loft_profile`.
4. Checkpoint before a lattice apply, a proportional edit, or a loft you may throw away.
5. `compare_views` (clay or `solid_wire`, and the concept image when one was given) must agree with the silhouette and the surface flow. `views` and `verify_spec` still judge the numbers.

A raw cube, cylinder, or unblended box used as a spoiler, skirt, splitter, chin, or bumper is not a finished panel. Those parts are deformations of the existing shell or lofted surfaces that meet it.

## Do not

- Do not voxel-remesh, decimate, or run an automatic "fix mesh" that is not `repair_mesh`.
- Do not treat `repair_mesh` with `accepted: false` as a fix. The mesh was left unchanged.
- Do not apply a boolean that `csg` refused. The operands are not manifold; repair them conservatively or rebuild them.
- Do not hide a failed `verify_spec` by locking a looser spec under a new `job_id` and reporting that hash. The critic checks the author's hash.
- Do not judge a render that has no pose metadata. `views` attaches the camera. `look` is still available for other shading, but it is not the measurement view.
- Do not bolt an unblended primitive onto a body shell and call it a fender, bumper, spoiler, splitter, skirt, or duct. Normalize scale, then `deform_lattice` / `edit_panel` / `loft_profile`.
- Do not run a lattice, bevel, or solidify on an imported mesh that is still at centimetre scale. `normalize_scene` first.
- Do not treat `compare_views` as a substitute for `views` or `verify_spec`. Clay and wire frames judge surface flow; the orthographic measurement views and the locked spec judge the numbers.
