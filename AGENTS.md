# Agent workflow for deterministic 3D checks

This fork of [mcp-for-blender](https://github.com/ahujasid/mcp-for-blender) (Siddharth Ahuja, GPL-3.0-or-later) adds measurement tools that do not replace `execute_blender_code`. Use the tools below when a part has to meet numbers or go on a printer. Setup is in the README section "Setup for this fork".

## Roles

Keep spec authoring separate from building.

- **Spec author.** Writes the spec and calls `lock_spec` before any geometry is built. Records `job_id` and `spec_hash`. Does not edit the mesh afterward.
- **Builder.** Models with `execute_blender_code`, `csg`, and the surface tools (`normalize_scene`, `deform_lattice`, `edit_panel`, `loft_profile`). Does not call `lock_spec` with a new document. Calls `verify_spec` with no spec argument.
- **Critic.** A separate agent that did not build the part. It does not edit the mesh. It is given the author's `job_id` and `spec_hash` in its prompt.

A builder that calls `lock_spec` with a different document gets `specification_drift`. The original spec stays in force. There is no unlock. A new task uses a new `job_id`. Restarting the MCP server does not clear a lock; locks live in `~/.config/mcp-for-blender/spec-locks.json` (or `BLENDER_MCP_SPEC_LOCK_DIR`).

Work one active zone at a time. Every edit comes from that zone's cropped reference. `request_scope_change` records a proposal to leave the zone. It does not rewrite the lock.

## Loop

1. Author `lock_spec` with assertions `{object, metric, op, value, tol}` and relations (`clearance`, `contact`, `no_floating`). A multi-part job also passes an ordered `zones` queue. Values are Blender units, the same numbers `inspect` returns.
2. The server arms the first zone: it checkpoints the scene and hashes every frozen object. The active-zone line on each tool result is the allowlist.
3. Builder edits only names that match the active zone. `normalize_scene` happens before the first zone is armed.
4. Per zone, climb the verification ladder:
   - **Tier 1.** `verify_spec` (no spec argument) checks frozen-object hashes, the new-object budget, and manifold or seam counts against the armed baseline.
   - **Tier 2.** `compare_views` frames that zone beside `ref_crop` of the reference, from the zone camera. `estimate_depth` adds flare and recess when the depth extra is installed.
   - **Tier 3.** `views` or `look` zoom out across neighboring zones when the crop misses proportions or the camera fails.
5. A tier-1 frozen-object failure restores the zone checkpoint. Other failures name that checkpoint so the builder can `restore` it. Stop after **3** failed cycles. Report the measured values. Do not rewrite the spec.
6. A passing zone is signed off and the next zone is armed. Completion is the author's `job_id` and `spec_hash` with every zone signed off.
7. Critic, on the same `job_id`:
   - `views` for `front`, `right`, `top`, `isometric`, and the section presets (or `preset="all"`).
   - Read the camera `location`, `rotation_euler_xyz_deg`, `direction`, and `ortho_scale` that come back with each image. The images have no grid overlay.
   - `inspect` and `check_fit` for the numbers, and `verify_spec` to confirm `spec_hash` matches the author's hash and `gate` is `pass`.
   - Reject the part if the pictures disagree with the measured values, even when the gate is green.

`gate` is `pass` only when every assertion, relation, and active-zone invariant passes. `drift` and `unlocked` are not success.

## Tools, briefly

| Tool | Use |
|---|---|
| `inspect(obj)` | World AABB, oriented box, dimensions, volume, shells, non-manifold / boundary / degenerate / self-intersection counts, outward normals, minimum wall-thickness estimate. |
| `lock_spec` / `verify_spec` | Lock once. Grade the lock, including the active zone. Do not resubmit a rewritten spec. |
| `request_scope_change(zone, reason)` | Record a proposal to leave the active zone. The locked document stays as written. |
| `check_fit(a, b)` | Interference, overlap volume, minimum distance, contact area, containment, directional gap. |
| `csg` | Watertight operands only. MANIFOLD solver when Blender has it, else EXACT. A failed op leaves the scene unchanged. New objects must be declared on the active zone. |
| `checkpoint` / `restore` | Roll back a failed attempt, including objects created after the snapshot. Zone arm keeps its own checkpoint. |
| `printability(obj, process, orientation)` | Manifold, shells, overhang area above 45° (face indices included), bed contact, thin walls, build-volume fit. Millimetres. Optional PrusaSlicer dry run. |
| `repair_mesh` | Weld, outward normals, small holes. Rejected if dimensions or volume move past tolerance. |
| `views(preset)` | Fixed orthographic cameras and cross-sections, with pose metadata. Tier 3 when a crop is not enough. |
| `normalize_scene` | Uniform scale to a real-world length, before any zone is armed. Returns a short summary unless `verbose` is true. |
| `inspect_parts` | Zones, materials, bounds, and symmetry counts. `limit` caps the list. `detail="summary"` is the default. |
| `deform_lattice` | Lattice FFD on existing panels in the active zone, with X symmetry. |
| `edit_panel` | Proportional edit of a region on an allowed panel, plus shrinkwrap and non-destructive smoothing. |
| `loft_profile` | A lofted surface between sections. The object name must be listed in `allowed_new_objects`. |
| `compare_views` | Clay, matcap, or solid-plus-wire from a preset or a matched camera. `ref_crop` and `target_bbox` put the reference crop beside that zone. |
| `estimate_depth` | Blender Z-depth from the matched camera, plus a reference depth delta when the `depth` extra is installed. |

`check_fit` uses manifold3d and trimesh when those packages import in the MCP server. Otherwise it uses Blender. The result names the engine. Do not treat the two engines as interchangeable beyond the tolerance already in the spec.

## One zone at a time

Imported meshes often arrive at a few centimetres and as hundreds of separate objects. Bounding-box checks will pass a new box glued to the shell. That is not a finished panel.

1. `normalize_scene` first, to a real length in metres (`target_length_m` or `scale_factor`), with scale applied. Optionally ground z and center X/Y.
2. `inspect_parts` names the meshes. The spec's `target_objects` are those names or globs.
3. Edit the active zone with `deform_lattice` and `edit_panel`. A new surface from `loft_profile` is allowed only when `allowed_new_objects` names it.
4. Climb the ladder: invariants, then the cropped `compare_views` / `estimate_depth` check, then `views` or `look` if the crop is the wrong scale.
5. Checkpoint before a lattice apply, a proportional edit, or a loft you may throw away. The zone checkpoint is the one `verify_spec` restores after a frozen-object violation.

A raw cube, cylinder, or unblended box is not a finished panel. Change the existing shell, or loft a surface that meets it, and only where the cropped reference shows the change.

## Do not

- Do not edit a frozen object or create an object the active zone did not declare. Call `request_scope_change` instead.
- Do not voxel-remesh, decimate, or run an automatic "fix mesh" that is not `repair_mesh`.
- Do not treat `repair_mesh` with `accepted: false` as a fix. The mesh was left unchanged.
- Do not apply a boolean that `csg` refused. The operands are not manifold; repair them conservatively or rebuild them.
- Do not hide a failed `verify_spec` by locking a looser spec under a new `job_id` and reporting that hash. The critic checks the author's hash.
- Do not judge a render that has no pose metadata. `views` attaches the camera. `look` is still available for other shading, but it is not the measurement view.
- Do not bolt an unblended primitive onto the shell. Normalize scale, then `deform_lattice` / `edit_panel` / `loft_profile` inside the active zone.
- Do not run a lattice, bevel, or solidify on an imported mesh that is still at centimetre scale. `normalize_scene` first.
- Do not treat `compare_views` or `estimate_depth` as a substitute for `views` or `verify_spec`. The cropped frames judge surface flow. The orthographic measurement views and the locked spec judge the numbers.
