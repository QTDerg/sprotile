# Sprotile guide

[Search the illustrated guide offline](../sprotile/assets/guide.html) · [First tile](#put-brick-and-a-leaf-on-a-cube) · [Shortcuts](#picker-and-viewport-shortcuts) · [Troubleshooting](#why-is-the-old-tile-still-showing) · [Unreal](#export-blends-to-unreal)

In Blender, press **F3** and look for **Search Sprotile Help**. You can also open it from **Sprotile → Map Tiles → Quick Help**. In a source checkout, open the HTML file in your browser.

## Put brick and a leaf on a cube
<!-- Tutorial | first tile, beginner, start here, cube, moss, practice atlas, brick, decal, leaf, default, getting started -->

Give all six sides of a cube a brick texture, then put a leaf on just one side. The practice image comes with Sprotile.

![The finished cube has one green leaf on the front. The other sides show plain brick.](images/practice-cube.png)

### Cover the cube in brick

1. Start with the default cube selected. Move the pointer over the 3D Viewport and press **Tab** to enter Edit Mode.
2. Press **3** on the number row for Face Select. Press **A** over the cube to select all six faces.
3. Press **N** to show the sidebar. Open **Sprotile → Map Tiles** and click **Use Practice Atlas**.
4. Click **Open Picker**. Click the middle tile once, then click **Map Per Face**.
5. Choose **Material Preview** in the viewport shading controls. Orbit the cube to check that each side shows a whole brick tile.

![The practice atlas has moss on the left, brick in the middle and a leaf on the right.](../sprotile/assets/practice-atlas.png)

### Put the leaf on one face

1. Keep brick selected in the picker. Open **Texture Blend → Quick start** and choose **Overlay cell**.
2. Click **Capture A**. A is the brick background. The leaf will be B.
3. Expand **Overlay Browser**, choose **Mesh Atlas** and click **Scan Overlay Cells**. Set **Kind** to **All** if the list looks empty.
4. Select the leaf at column **2**, row **0** and click **Use as B**. The count starts at zero.
5. Click one cube face without holding Shift. In **Texture Blend**, click **Apply Blend**.

**Check your result.** One face shows the leaf. Turn the cube to check that the other faces still show brick. If the leaf covers every face, undo once, select a single face and apply again.

## Install or update Sprotile
<!-- Guide | installation, extensions, upgrade, linux, zip, module loaded with no associated file, legacy, enable -->

Use Blender 4.4 or later. The installer is **Sprotile-6.5.0.zip**.

1. For a published build, download the named ZIP under **Assets** on the [releases page](https://github.com/QTDerg/sprotile/releases/latest). For a local build, use the ZIP from the project's **dist** folder.
2. If you used the original single-file add-on, disable and remove that copy in **Edit → Preferences → Add-ons**. Restart Blender. Existing extension users can install over their current version.
3. Drag the ZIP into Blender and confirm the install. Alternatively, open **Edit → Preferences → Get Extensions** and choose **Install from Disk** from the menu.
4. In a 3D Viewport press **N** and open the **Sprotile** tab. Select a mesh and press **Tab** to see the mapping controls.

If Blender says **module loaded with no associated file**, restart it and install the named extension ZIP. If a panel is missing, check the feature switches under **Preferences → Add-ons → Sprotile**.

## Choose a tool for the job
<!-- Guide | overview, glossary, keywords, terminology, atlas, patch, texture, map, which brush, difference, tutorial index, quick start -->

An **atlas** is one image containing a grid of tiles. A **face** is one polygon on the mesh. A **patch** is a set of faces that share a placement or transition.

| Goal | Where to start |
| --- | --- |
| Put one full tile on each face | [Map Per Face](#map-or-paint-a-tile) |
| Stretch one sign across a wall | [Map as Patch](#fit-one-tile-across-a-patch) |
| Brush over whole faces | [Sprotile Paint](#map-or-paint-a-tile) |
| Fade moss into brick | [Blend two tiles](#blend-two-tiles) |
| Brush in a soft worn spot | [Paint B by hand](#paint-b-by-hand) |
| Draw a winding trail | [Path Brush](#paint-paths-and-blend-seams) |
| Make an independent copy of a trail | [Duplicate a path](#duplicate-a-path) |
| Swap the tile or soften the edges of one trail | [Change one path](#change-one-path) |
| Make a straight strip with soft edges | [Path](#make-a-straight-path) |
| Soften the border between tiles already on the mesh | [Blend This Seam](#blend-a-seam) |
| Add a decal or a stain | [Overlay Browser](#layer-an-overlay) or [Soften B](#make-a-soft-moss-stain) |
| Save a look and use it elsewhere | [Blend Preset Library](#reuse-a-blend-with-presets) |

**A** is the base tile. **B** is the second tile or overlay. **Capture** remembers a tile for the next blend. **Apply Blend** places it on the selected faces. When a placed blend is selected, switch from **Edit Blend** to **New Blend** to see Quick start again.

## Map or paint a tile
<!-- Tutorial | set up atlas, mapping, texture, picker, mesh, tile size, half tile, brush, paint tiles, per face, select, set up atlas on untextured faces -->

Use your own atlas to cover a surface with repeated tiles. For a built-in example, try the [cube lesson](#put-brick-and-a-leaf-on-a-cube).

1. Select a mesh, press **Tab**, then **3** on the number row. Select the faces to texture.
2. Open **N → Sprotile → Map Tiles**. On an untextured mesh, click **Set Up Atlas…** and choose the image. If you already see an atlas name, go to the next step.
3. Set **Tile Size** to the side of one square cell in pixels. With a 64 px grid, **Full Tile** is 64 × 64, **Half Tile - Wide** is 64 × 32 and **Half Tile - Tall** is 32 × 64.
4. Click **Open Picker**, then click the tile once. Click **Map Per Face**. Switch to **Material Preview**.
5. To paint other faces, press **T** to show the toolbar, choose **Sprotile Paint** and drag over the visible mesh. Use **[** and **]** to change the brush radius.

**Check your result.** Each painted face shows a complete tile. Painting over a blend replaces it on the faces touched. Press **Ctrl+Z** to undo a stroke.

**Mixed materials.** If an atlas is already visible, use **Mapping Options → Set Up Atlas on Untextured Faces…** to assign an image to remaining bare faces. Setup keeps already textured faces and acts on the active mesh. It activates the render UV map for the new material.

## Picker and viewport shortcuts
<!-- Guide | keymap, hotkeys, keys, keyboard, shortcut, hotkey, rotation, rotate, mirror, flip, pan, zoom, pipette, eyedropper, sample, focus, Alt+P, Alt+R, Shift+R, Ctrl+Z, brush size, 4 -->

The pointer position matters. **A** over the mesh selects all faces. **A** over a picker tile captures that tile for a blend.

| Over the picker | What happens |
| --- | --- |
| Click once | Choose a tile for the next action |
| Ctrl-click or double-click | Map the tile using **Picker Click and 4 Key** |
| **A** or **B** on a tile | Capture that tile into the corresponding blend slot |
| **R** or **Shift+R** | Turn the next tile a quarter turn forward or back |
| **X** or **Y** | Flip the next tile horizontally or vertically |
| Wheel | Zoom around the pointer |
| Middle-drag or right-drag | Pan across the atlas |
| **Home** or **Fit Atlas** | See the whole atlas |
| **Esc** | Close the picker |

| Over the mesh in Edit Mode | What happens |
| --- | --- |
| **4** on the number row | Map the current tile using the **Per Face** or **Patch** setting |
| **Alt+P** | Use **Pipette** to sample the active selected face or copy its blend |
| **Alt+R** or **Alt+Shift+R** | Turn the selected regular tiles forward or back |
| **[** or **]** | Shrink or enlarge the Sprotile Paint or Path brush |
| **Ctrl+Z** or **Ctrl+Shift+Z** | Undo or redo a stroke |

Drag the picker's right edge to resize it. Drag blank space to move it horizontally. **Focus Tile** zooms to the current tile. **Recently-used Tiles** recalls picks for this atlas. Click **Open Picker** in another 3D Viewport to move it there.

If the capture keys do nothing, turn on **Blends** and **A and B capture blend tiles in the picker** in Sprotile preferences. You can always use the capture buttons in **Texture Blend**.

## Fit one tile across a patch
<!-- Tutorial | patch method, sign, wall, planar, UV, rectangle, unfold, bent surface, corners, inset, proportions -->

Make one picture span several faces. Start with adjoining faces on a flat wall and an atlas already assigned.

1. In Edit Mode, select the wall faces. Pick one tile.
2. Under **Map Tiles**, choose **Patch Method → Surface (Planar)** and **Patch Fit → Keep Proportions**.
3. Click **Map as Patch**. Check that the picture crosses the face boundaries once.
4. If you need the picture to reach all four sides, try **Fill Tile**. For an irregular outline, choose **Fit Rectangle** and open **Mapping Options → Preview Rectangle Fit** to check the result.

| Patch Method | Use it when |
| --- | --- |
| **Surface (Planar)** | The patch is mostly flat |
| **View (Planar)** | You can point the viewport straight at the desired projection |
| **Unfold (Bent)** | The surface bends around a corner. Mark UV seams where the layout should split |
| **Existing UVs** | You want to fit the current UV layout to a tile. Selected pieces on the same atlas share the fit, even when disconnected |

**Existing UVs** keeps its orientation when mapping. To control a rectangle manually, choose **Marked Vertices** under **Mapping Options → Corners**. Select one boundary vertex at a time and assign **BL**, **BR**, **TR**, **TL** in order around the patch. Switch back to Face Select and select the patch again before mapping.

## Blend two tiles
<!-- Tutorial | gradient, feather, smooth feather, fade, transition, mix, tile A, tile B, capture, apply blend -->

Try a fade on a plain brick face from the cube lesson. A will be brick and B will be moss.

1. In Edit Mode, select the plain face. Open **Texture Blend**. If the panel is editing an existing blend, choose **New Blend**.
2. Under **Quick start**, choose **Fade between two tiles**.
3. In the picker, click brick and press **Capture A** in the panel. Click moss and press **Capture B**.
4. Set **Feather** to **50%**. Click **Apply Blend**.
5. Select the face and choose **Edit Blend**. Drag **Position** to move the boundary. Increase **Feather** to spread the fade. **Smooth Feather** eases the ends of the transition.

**Check your result.** The texture gradually changes from brick to moss. If you see only one tile, check that the A and B thumbnails differ and that you are in Material Preview.

For several faces, **Tiles → Stretch** places one copy of each tile across the patch. **Per Face** repeats each tile on every face while the transition runs across the patch. Look in **Advanced** for controls hidden by Quick start.

## Paint B by hand
<!-- Tutorial | vertex paint, tint alpha, brush strength, intensity, buffer, blur, falloff, soft brush, worn dirt, show B, hide B, clear painting, mask, paint blend edge -->

Brush moss onto brick while leaving brick visible underneath. This works best on a floor made of several faces.

1. Start on the active mesh in Edit Mode. Select the paint area plus one extra row of faces around it. Leave out overlays and Separate Material blends.
2. In **Texture Blend → New Blend → Quick start**, choose **Paint B by hand**. If the New Blend switch is hidden, go straight to Quick start.
3. Pick moss, click **Capture B** and set Sprotile **Strength** to **1**. Click **Paint B on Selected Faces**. Blender switches to Vertex Paint.
4. Turn on **Selected Faces** to stay inside the selection. Choose **Show B**. Try a large brush with smooth falloff and brush strength around **0.25**. Build up the centre with light passes. Leave the outer row untouched so the fade has room.
5. Use **Hide B** to brush the effect back. Click **Return to Edit Mode** when you finish.

**Check your result.** The centre shows more moss than the edges. A new paint area keeps the tile already on each face as its base. An existing shared blend keeps its own B. See [how to change that tile](#why-is-the-old-tile-still-showing).

### Strength and clearing

Blender's brush strength controls each stroke. Sprotile's **Strength** scales painted alpha across the shared material. At **0** the painted contribution disappears. At **2** a half-erased alpha can already show full B on a new paint area. The effect interpolates between vertices, so a tiny dab in the middle of a large face may miss every vertex.

With a mask active, use **Clear Selected Faces** or **Clear Selected Vertices**. An empty mask clears nothing. Without a mask, **Clear Visible Painting** resets paint across the visible mesh. Clear keeps Tint RGB. If Tint is stored per vertex, adjacent faces share the value at that vertex.

## Paint paths and blend seams
<!-- Tutorial | path brush, trail, dirt road, cobble, paths, grass path, brush size, erase path, paint selected, clear selected, reapply B to all paths, update path edges, draw a path, practice floor -->

Use **Path brush** for a winding road. Each face you paint becomes B. A row of neighbouring faces supplies the soft edge. For a border between two tiles already on the mesh, use [Blend a seam](#blend-a-seam).

### Make a practice floor

1. In Object Mode, add a plane with **Shift+A → Mesh → Plane**. Press **Tab** and **A**.
2. Right-click and choose **Subdivide**. Press **F9** and set **Number of Cuts** to **7**. You now have an 8 × 8 floor.
3. Press **3** on the number row, then **A** over the floor. In **Map Tiles**, click **Use Practice Atlas**. Pick the left moss tile and click **Map Per Face**.

### Draw a brick trail

1. In **Texture Blend → Quick start**, choose **Path brush**. Pick the middle brick tile and click **Capture B**.
2. Choose **Straight** for Style and set **Feather** to **100%** for a wide transition. Click **Path Brush**.
3. Use **[** and **]** until the blue preview covers one or two faces. Drag through the centre of the floor. **Ctrl-drag** erases. Press **Enter**, **Esc** or right-click to finish.
4. Inspect the transition in **Material Preview**. **Ctrl+Z** undoes one stroke.

**Check your result.** The centre is brick. The sides fade back into moss. A smaller brush still paints whole faces. For a softer dab, try [Paint B by hand](#paint-b-by-hand).

**Edit a path.** Use **Paint Selected** to add faces or **Clear Selected** to take faces out. To swap the tile or change the fade along a whole trail, see [Change one path](#change-one-path).

## Duplicate a path
<!-- Tutorial | duplicate paths, Shift+D, copy path, independent edits, rename, disconnected, separate blend copies, duplicated path, seam, join, Ctrl+J, blends on this mesh -->

Start with a [painted path](#paint-paths-and-blend-seams) on a mesh. Finish the brush with **Enter**.

1. In Edit Mode, open **Texture Blend → Blends on This Mesh**. Choose the path row and click **Select Faces** to include its fading borders.
2. Press **Shift+D**, move the copy and click to confirm. Sprotile gives each disconnected copy its own row, even when the two sit on top of each other.
3. Double-click the new row's name to rename it. Click **Select Faces** on each row in turn.

**Check your result.** Each row selects just its own trail and borders. To adjust a single fade, select one edge face of the copy and change **Feather** in **Edit Blend**. To change the entire copy, follow [Change one path](#change-one-path).

The same behaviour applies to duplicated seams and ordinary shared Path bands. Paths joined at a vertex form one continuous brush trail. A band deliberately fitted across several pieces using **Existing UVs** keeps those pieces together. If an older file contains disconnected copies with shared IDs, Sprotile checks them when the file opens. Save the file to keep the new entries.

## Change one path
<!-- Tutorial | reapply B to selected paths, swap texture, replace B, change tile, one trail, individual paths, duplicated path, selected copy, border, edge softness, feather, path brush, repaint, retile, road -->

Use this when you want to change a Path Brush trail without clearing it or repainting its neighbours.

1. In Edit Mode, press **3** on the number row for Face Select. Click one face of the trail. A fading border face works too.
2. In **Texture Blend**, switch to **New Blend** if you see **Edit Blend**. Under **Quick start**, choose **Path brush**.
3. Pick a tile from the same atlas and click **Capture B**. Check the B thumbnail. To keep the same tile, capture the one already on the trail.
4. Choose **Style** and **Feather**. Try **Straight** and **100%** for a wide fade. Click **Reapply B to Selected Paths**.

**Check your result.** In Material Preview, the trail and its fading border use the new settings. The ground tile underneath and disconnected copies stay as they were. Press **Ctrl+Z** to undo.

**Change several trails.** Shift-click one face on each trail before reapplying. Faces that share a corner, including borders, form one trail. To see the full selection first, use **Blends on This Mesh → Select Faces**. Hidden faces keep their old settings. Reveal them with **Alt+H** and select the desired trails again to include them.

**Reapply B to All Paths** updates every Path Brush trail on the active mesh and rebuilds missing borders. For a [straight Path band](#make-a-straight-path) or a [seam](#blend-a-seam), use **Edit Blend** instead.

## Make a straight path
<!-- Tutorial | band, narrow strip, path width, centre, center, direction, angle, wear, path edges -->

Create a strip of B with A on either side. Start with a flat, rectangular selection on a tiled floor.

1. Choose **Texture Blend → Quick start → Path**. Capture the ground as A and the paving as B.
2. Try **Path Width** at **40%** and **Feather** at **10%**.
3. Expand **Advanced**. Set **Centre** to **0.50** and choose a **Direction**. The path runs across that direction. Read the line under the control to check the orientation.
4. Click **Apply Blend**. Select the result and use **Edit Blend** to adjust the width.

**Check your result.** A strip runs through the middle of the selection. If the strip looks faint, reduce Feather below Path Width. If it runs the wrong way, change Direction.

## Blend a seam
<!-- Tutorial | blend this seam, border, boundary, edges, edge loop, one side, other side, both sides, selected faces, seams -->

Start with two neighbouring tiles from the same atlas. On the [practice floor](#paint-paths-and-blend-seams), map the left half to moss and the right half to brick using **Map Per Face**.

1. Press **2** on the number row for Edge Select. Click the common edge of a moss face and a brick face. Shift-click more edges along the border to extend the seam.
2. In **Texture Blend → Quick start**, choose **Blend a seam**. The tool reads the placed tiles directly.
3. Choose **Both sides**, set **Feather** to **50%** and click **Blend This Seam**.
4. Look across the edge in **Material Preview**. The two faces should meet in an even mix, fading back to their original tiles away from the edge.

**Face Select** also works. Select adjacent faces on both sides. Only their shared edges define the seam. To surround one tile, use Edge Select and pick its perimeter. Matching corner faces can join the fade at a bend.

**One side** changes one tile of each pair. On the practice floor it changes moss. **Other side** changes brick. Press **Ctrl+Z** before trying the opposite side. If nothing happens, check that the two faces show different whole or half tiles from the same atlas.

## Grow grass or snow along a wall
<!-- Tutorial | grass edge, snow drift, tuft height, tuft count, drift height, wave count, wall base, cap, grass or snow edge -->

Make tufts climb the bottom of a wall. Use one vertical wall face and two square tiles. Moss and brick from the practice atlas work too.

1. Select the wall face. Choose **Texture Blend → Quick start → Grass or snow edge**.
2. Capture grass or moss as **A** and brick as **B**. Under **Advanced**, choose **Bottom to Top** and set **Position** to **0.25** and **Feather** to **6%**.
3. Try **Tuft Height** of **0.14** and **Tuft Count** of **6**. Click **Apply Blend**.

**Check your result.** The lower part of the wall shows grass with pointed tips. Use **Edit Blend** to adjust the height. For one continuous edge across a wall, select the whole run before applying.

**Try a snow cap.** On a fresh selection, capture snow as A and brick as B. Choose **Advanced → Style → Snow Drift**, then **Top to Bottom**. Try **Position** at **0.78**, **Drift Height** at **0.10** and **Wave Count** at **2.5**. Apply and adjust the height to taste.

## Layer an overlay
<!-- Tutorial | overlay browser, separate sheet, mesh atlas, decal, sticker, leaf, transparent PNG, cell size, alpha, scan overlay cells, use as B -->

Place a single decal from a sheet over an existing tile. The decal image can use a different grid from the mesh.

1. Choose **Texture Blend → Quick start → Overlay cell**. In the picker, select the base tile you want under the decal and click **Capture A**.
2. Expand **Overlay Browser**. Choose **Separate Sheet**, then **Open Sheet…** and select a PNG. For a loaded image, use the image selector instead.
3. Set **Cell Size** to the width of a single square decal. For a 16 px leaf over a 64 px brick, use **16** here and leave **Map Tiles → Tile Size** at **64**.
4. Click **Scan Overlay Cells**. Set **Kind** to **All**. Select a row and check the preview on the checkerboard.
5. Click **Use as B**. Select the destination faces and click **Apply Blend**. Use **Edit Blend → Opacity** to fade the decal.

**Check your result.** The transparent part shows A. Choosing a row only previews it. **Use as B** captures the cell and **Apply Blend** puts it on the mesh.

![Separate Sheet selected in Overlay Browser with a snow cell preview above Use as B.](images/overlay-sheet.png)

**Other sources.** Choose **Mesh Atlas** when the decal is on A's atlas. It uses the grid from **Map Tiles** and falls back to the active face's atlas if A is empty. For one PNG that is entirely a single decal, use **Open PNG as B**.

## Make a soft moss stain
<!-- Tutorial | soften B, soft cobble patch, stain, ragged, round, soft square, rock, transparency, PNG, opacity, save overlay -->

Turn an ordinary square tile into a patch with a soft outline.

1. With a brick face selected, choose **Texture Blend → Quick start → Overlay cell**. Capture brick as A and moss as B.
2. Click **Soften B**. Choose **Ragged** for uneven edges or **Round** for a soft spot. Start with **Soft Edge** at **0.35**.
3. Confirm the dialog and check for transparency around B. Click **Apply Blend**.
4. Lower **Opacity** in **Edit Blend** to let more brick show through.

**Check your result.** The middle has moss and the edges show brick. **Soften B** changes the outline. **Opacity** changes the whole overlay. To try a different outline, repeat Soften B with a new **Variation** under **Ragged**.

Sprotile saves the PNG in **sprotile_overlays** beside a writable project. In an unsaved or read-only location it packs the image. For an external PNG, save the project in a writable folder and repeat **Soften B** with the same settings.

## Reuse a blend with presets
<!-- Tutorial | copy blend, preset library, load preset, find uses, recipe, save as preset, save new blend, turn copy, eyedropper, pipette -->

Use a finished blend as a starting point on another face.

1. In Edit Mode, select a blended face. In **Edit Blend**, click **Save as Preset**, give it a recognisable name and confirm.
2. Open **Blend Preset Library**. Choose your saved row and click **Load**. The settings appear under **New Blend → Custom**.
3. Select the destination faces and click **Apply Blend**. Click **Find Uses** in the library to select matches.

**Check your result.** The original and new faces show the same combination. Editing one independent placement leaves the other unchanged. Save the Blender file to keep the scene's presets.

**Quick copy.** Use **Copy Blend** or press **Alt+P** on a blended face. Check the A and B thumbnails and use **Turn Copy** if needed. Select a destination and click **Apply Blend**. To save captures before placement, use **Save New Blend** in the library. Expand **Save / Manage** if the list already has entries.

## Find and edit a placed blend
<!-- Guide | blends on this mesh, edit blend, select faces, separate blend copies, duplicate, join, shared material, separate material, remove blend, rename, hidden -->

Open **Texture Blend → Blends on This Mesh** to see shared blends on the active mesh. Double-click a row name to rename it.

1. Choose a row and click **Select Faces** to frame its visible faces. **Add** keeps your current selection.
2. For a path or seam, the row covers the group. Click an individual face to edit its own settings.
3. Choose **Edit Blend**. Its sliders update the selected blend immediately. **New Blend** prepares the next placement.

**Shared Material** keeps the atlas material. **Separate Material** creates a material whose controls affect its users. Use Material Properties to select separate material users. For the supplied Unreal blend workflow, use Shared Material.

[Duplicated paths and seams](#duplicate-a-path) get their own rows automatically. For other blend types that show a shared-copy warning, select the copied faces in Edit Mode, press **F3** and run **Separate Blend Copies**. Use **Alt+H** to reveal hidden faces if a row has no visible faces.

## Why is the old tile still showing?
<!-- Troubleshooting | wrong texture, old B, stale tile, swap texture, change tile, change tile B, replace B, repaint, paint blend edge, remove blend, clear, edit blend, reapply -->

Capturing a tile changes the next placement. **Paint Blend Edge** on an existing blend uses that blend's stored B. **Clear** resets the painted amount while keeping the placed tile pair.

**For a Path Brush trail**, select one of its faces, capture B and click **Reapply B to Selected Paths**. [Change one path](#change-one-path) walks through the steps.

### Replace B on an existing blend

1. Select the blended faces and open **Edit Blend**. Click **Copy Blend** to bring the placed A, B and settings into **New Blend**.
2. Pick the replacement tile and click **Capture B**. Check both thumbnails.
3. With the destination faces selected, click **Apply Blend**. Check the result in Material Preview.

### Start a new paint area

To return to the earlier base tile, select only the affected faces and use **Edit Blend → Remove Blend from Selection**. Then use [Paint B by hand](#paint-b-by-hand) and capture the new tile. If old brush marks are still visible, use **Selected Faces** and **Clear Selected Faces** in Vertex Paint before repainting.

For a decal, change **Edit Blend → Opacity**.

## Fix a grey mesh or misaligned tile
<!-- Troubleshooting | grey, gray, black, pink, missing texture, nothing happens, wrong size, bleeding, rotated, render UV, lightmap, grid, untextured, disabled, grayed out -->

| What you see | What to try |
| --- | --- |
| The mesh is grey | Switch to **Material Preview** and confirm a face has an atlas material |
| No **Use Practice Atlas** button | Select an untextured mesh in Edit Mode. If an atlas name is already shown, open the picker or start with a fresh cube |
| The grid cuts through the art | Set **Tile Size** from a single full cell. Check the full or half tile shape |
| The wrong tile bleeds in at an edge | Enable **UV Inset** in **Mapping Options** and try a small inset |
| The UVs move but the texture stays put | Look at **UV layer** and **Render UV** in Mapping Options. Make the map sampled by the material active before mapping |
| The wrong face changes | Check the active mesh and selected faces. Atlas setup and Paint B use the active mesh |
| A button is greyed out | Read the hint beneath it. Check Edit Mode, the selection and the required A or B captures |
| Quick start is missing | Choose **New Blend** if the selection shows **Edit Blend**. Check the Sprotile preferences if a panel is hidden |
| An external image is missing | Relink the file. Pack textures into the project or move them alongside it when using relative paths |

## Fix an empty overlay scan
<!-- Troubleshooting | rescan, scan with less memory, RAM, TIFF, OpenImageIO, empty list, no cells, black background, pure black key, alpha mode, color space, colour space, thumbnails, PNG -->

First set **Kind** to **All** if the filter is visible. Check that the correct source and square cell size are selected, then scan again.

- **No cells.** A complete cell needs a pixel below 50% alpha and a pixel at or above 50%. A 1 px grid cannot contain both. Partial cells along the right and bottom are skipped.
- **No transparency.** Check the image's **Alpha Mode**. **None** ignores transparency. If an artwork file uses solid black as its background, reopen it with **Pure black key**. This packs a copy with exact black transparent and all other colours opaque. Use an 8-bit PNG no larger than 4,194,304 pixels.
- **Old preview.** Click **Rescan Overlay Cells** after painting, reloading or replacing an image, changing Alpha Mode or Color Space, or opening scans saved in 6.3.1 or earlier. A rescan refreshes the thumbnails and keeps a cell selected when it still matches.
- **Large sheet.** Use **Scan with Less Memory** when available. It needs OpenImageIO, one 8-bit RGBA image of at least 4,194,304 pixels, sRGB or Non-Color and **View as Render** off. Allow about 64 MiB of temporary disk space for a 4096 × 4096 sheet. The temporary TIFF includes unsaved paint edits.

## Export blends to Unreal
<!-- Guide | export FBX, unreal engine, ue4, 4.27, vertex color, vertex colours, Tint, lightmap, UV channels, HLSL, materials, overlay slots -->

Use Shared Material blends and an Unreal material set up with the [Sprotile Custom node HLSL](unreal/SprotileBlend.hlsl). The FBX carries mesh data. The Unreal material reads it to rebuild the blend.

1. Select the meshes in Blender. Open **Sprotile → Unreal Export**. Check the active mesh's report and repeat for each mesh.
2. Click **Prepare UVs for Unreal** if the panel asks. Confirm the channel order below before exporting.
3. Export FBX. For Paint B, enable **Vertex Colors**, make **Tint** active and enable **Prioritize Active Color** if Tint is not the first colour attribute.
4. In Unreal, keep generated lightmap UVs off the blend channels. Disable generation or choose an unused destination at index 4 or higher.
5. On the material instance, match **Sprotile Alpha Strength**, **Sprotile Shaped Edges** and each **Overlay** texture slot to the Blender report. Several cells from one sheet share a slot. The supplied material supports eight overlay textures.

| Channel | Data |
| --- | --- |
| UV0 | Ordinary tile or A |
| UV1 | B |
| UV2 | Blend factor and mode |
| UV3 | Edge shape for grass or snow, when needed |

**Check your result.** Compare one plain face, one transition and one painted area against Blender's Material Preview. If the paint disappears, check Tint and Alpha Strength first. If a decal is wrong, check its overlay number and PNG transparency.
