# Blender workflow checks

## Run a release check from a fresh checkout

Use Python 3.11 or later and an installed Blender executable. Run `python -B docs/build_guide.py --check` to check that the bundled help matches its source. If you edited the guide, rebuild it with `python -B docs/build_guide.py`. From the repository root, the following command runs all 67 runtime suites on one version.

```sh
python -B tests/run_quality_suite.py --blender "/path/to/blender"
```

For an install-tested release ZIP, run the command below with Blender 4.4, 5.1 and 5.2 installed in their standard Windows locations. On other installations, supply a separate `--blender` argument for each executable. The historical source fixtures and upgrade ZIPs are included for offline use.

```sh
python -B tests/run_quality_suite.py --package
```

The runner gives each Blender process its own profile and temporary directory, including when your shell sets custom Blender user paths. The installer checks the active extension repository and legacy add-on paths before it changes them. Per-suite logs go into `tests/results/`, and `validation.json` records the runtime results. A successful package run writes the ZIP and its installation report to `dist/`. For the Python-only tests of the release runner, use `python -B tests/check_release_pipeline.py`.

## Run one workflow

Run these checks in an isolated Blender process from the repository root. For example, this command starts with an empty mesh, assigns an atlas, maps a tile, applies a blend, and checks Undo and Redo.

```sh
blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python tests/test_atlas_setup.py
```

Use the same command with any of the following scripts. Each suite creates its own synthetic meshes and images, writes a JSON report under `tests/`, and returns a failing exit code if a check fails.

| Script | Coverage |
| --- | --- |
| `test_atlas_setup.py` | First tile, render UV selection, practice atlas through overlay placement, compatible material reuse, failure rollback and Undo |
| `test_quick_start_ui.py` | Offline help entry point and file, Quick start transitions, preferences, Paint B and Path |
| `test_blend_list.py` | Hidden and stale row selection, joins with overlapping IDs, visible copies, counts and filters |
| `test_speed_and_tools.py` | Picker capture after panning, brush controls, UV selection and Undo |
| `test_paint_and_path.py` | Reapply B to one or more paths, preserve disconnected copies, custom names, hidden faces and removed borders, reject wrong atlases, Undo/Redo, save/reopen and rollback |
| `test_path.py` | Path band copies, cut bands, intentional multi-part UV layouts, shader settings and export |
| `test_painted_alpha.py` | Paint B preflight and rollback, masked clear, Tint RGB, brush strength and Vertex Paint controls |
| `test_adversarial_brush.py` | Occlusion, repainting reassigned faces, preservation of artist attributes, stroke cancellation |
| `test_seam_and_hints.py` | Seam copies, painting and refreshing a trail beside a seam, preservation of neighbouring blends and panel guidance |
| `test_shared_blend.py` | Shared materials, stored face data, rollback and Undo |
| `test_compact_storage.py` | UV storage, opening older blends and FBX export |
| `test_overlay_browser.py` | Atlas scans, filters, file replacements, relative paths after Save As, stale alpha and colour settings, tile bounds, pixel colours and thumbnails |
| `test_overlay_maker.py` | Soft-edged overlays and preparing UVs for Unreal |
| `test_external_overlay_workflows.py` | External overlay cell size through placement, turning, copying, saving, Join and rollback |
| `test_overlay_sheet_render.py` | Rendered pixels from two overlay cells before and after reopening the packed project |
| `test_workflow_ui_574.py` | Editing controls, deferred previews, large captured B cells and rescan invalidation across scenes |
| `test_blend_library_auto.py` | Automatic preset reuse, editable source grids and painted strength matching |
