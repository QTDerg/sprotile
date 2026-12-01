# Sprotile guide

Press **N** in your current 3D Viewport and choose **Sprotile > Map Tiles > Open Picker** to pick tiles directly over the mesh. Most workflows start in Edit Mode. Use **Material Preview** to see textures and blends.

## Put brick and a leaf on a cube

Start with Blender’s default cube. You’ll map a brick tile to every face, then add a leaf to just one face. The practice atlas comes with Sprotile and packs into your project when you use it.

![The practice atlas has three square tiles. Moss is on the left, brick in the middle, and a leaf on transparent pixels on the right.](../sprotile/assets/practice-atlas.png)

1. With the cube selected, press **Tab**, then **3** on the number row for Face Select. Press **A** over the mesh to select all six faces.
2. Press **N**, open **Sprotile > Map Tiles**, and click **Use Practice Atlas**. Click **Open Picker** to see the three tiles inside this 3D Viewport. If you switch workspaces or split the view, **Open Picker** moves it to the viewport you’re using.
3. Click the middle **brick** tile, then click **Map Per Face**. Switch to **Material Preview**. Every side of the cube should now show a full brick tile.
4. Open **Texture Blend** and choose **Overlay cell** under **Quick start**. With brick still selected in the picker, click **Capture A**. A is the background that will show through the leaf.
5. In **Overlay Browser**, choose **Mesh Atlas** and click **Scan Overlay Cells**. The leaf is the only result, at column 2, row 0. Click **Use as B**.
6. Click one cube face in the viewport, then click **Apply Blend** in Texture Blend. The leaf should sit over the brick on that face. Check a neighbouring face to see the plain brick.

![Completed practice cube with a leaf over the front brick face and plain brick on the top and right faces.](images/practice-cube.png)

If the picker grid cuts through your own artwork, set **Map Tiles > Tile Size** to the width of one cell in pixels. If the cube looks grey, check the viewport shading before mapping again.

## Choose a tool for the job

| What you want to see | Tool to use |
| --- | --- |
| A whole floor tile repeated on each selected face | **Map Per Face** |
| One sign or image spanning several faces | **Map as Patch** |
| Replace surface tiles as you drag across the mesh | Pick a tile and drag **Sprotile Paint** over the faces |
| Some of the original texture showing through your brushwork | **Paint B by hand** to paint the amount of B over A |
| A band of B across a selected strip | **Path** in Texture Blend |
| A trail you can draw, extend and erase on tiled ground | **Path brush** in Texture Blend |

## Map or paint a tile

1. In Face Select, select the faces you want to texture. If they need an atlas, choose **Map Tiles > Set Up Atlas…** and open an image. Existing atlas materials can be used directly.
2. Set **Tile Size** to the side of a full tile in pixels. Choose **Full Tile**, **Half Tile - Wide**, or **Half Tile - Tall** to match the atlas grid.
3. Open the picker and click a tile to select it. **Map Per Face** repeats the whole tile on each selected face. **Map as Patch** spans the selection with one tile.
4. For brush painting, press **T** to show the toolbar and choose **Sprotile Paint** in Edit Mode. Drag over the visible mesh. **[** and **]** change the brush radius. Each stroke is one Undo step. The brush paints per face and replaces blends on the faces it paints.

| Picker control | Action |
| --- | --- |
| Click | Select a tile |
| Ctrl-click or double-click | Map it immediately using **Picker Click and 4 Key** |
| **4** over the viewport | Map the current tile using the same setting |
| Mouse wheel | Zoom around the pointer |
| Middle-drag or right-drag over the atlas | Pan |
| **Home** or **Fit Atlas** | Fit the atlas in the picker |
| **Focus Tile** | Centre and enlarge the current tile |
| **R** / **Shift+R**, **X**, **Y** | Turn the next tile or flip it horizontally or vertically |
| **A** / **B** over a tile | Capture that tile for a blend |
| **Esc** over the picker | Close it |

Drag the right edge to resize the picker. Drag blank space inside it to move it horizontally. **Recently-used Tiles** recalls picks from the current atlas. **Pipette** or **Alt+P** samples the active selected face. For a placed regular tile, select its face and use **Alt+R** or **Alt+Shift+R** to turn it.

On a mesh with several UV maps, atlas setup activates the render UV map so your next mapping appears on the material. If it switches maps, the status message names the map it selected. Setup acts on the active mesh when editing several meshes together.

## Fit one tile across a patch

Select the patch faces and choose a **Patch Method** before clicking **Map as Patch**.

- **Surface (Planar)** projects onto the patch's average plane. Use it for walls and signs.
- **View (Planar)** projects from the current viewport. Face the surface you want to map.
- **Unfold (Bent)** follows the surface through bends and uses marked UV seams as cuts.
- **Existing UVs** fits the current layout to a new tile while keeping its arrangement and orientation.

Under **Patch Fit**, choose how the projected outline fills the tile. If adjacent tiles bleed onto the face, try a small **UV Inset** under **Mapping Options**. If UVs move but the visible texture stays the same, check which UV map the material reads.

## Blend two tiles

1. Under **Texture Blend**, choose **Fade between two tiles** in **Quick start**. Choose the first tile in the picker and click **Capture A**, then choose the second and click **Capture B**.
2. Select the target faces and click **Apply Blend**. Use **Feather** to set how much of the patch the transition covers.
3. Select a blended face and switch to **Edit Blend** to adjust that placed blend. **Copy Blend**, the blend pipette, and **Load Preset** open the copied settings under **Custom**. Select the destination faces, then click **Apply Blend**.

**Grass or snow edge** shapes the transition. **Path** makes a band of B with A along both sides of a selected patch.

### Paint B by hand

1. Capture **B**, select the faces in Edit Mode and choose **Paint B on Selected Faces**. A new paint area uses the tile already on each face as its base. An existing shared blend uses its own B. Deselect faces with Separate Material blends before starting.
2. In Vertex Paint, **Show B** reveals the tile and **Hide B** brushes it back. Switching direction keeps your brush strength. Enable **Selected Faces** or **Selected Vertices** to limit the stroke and the clear action.
3. To remove paint, use **Clear Selected Faces**, **Clear Selected Vertices**, or **Clear Visible Painting**, depending on the active mask. An empty mask clears nothing. Tint RGB is preserved. On a point-domain Tint, faces that share a vertex share its painted value.
4. Use **Return to Edit Mode** to continue mapping. The painted-alpha **Strength** setting controls how far B extends on patches using the same shared material. Presets remember this setting. Each mesh stores its own strokes in the Tint attribute.

## Paint paths and blend seams

- **Path brush** works on already tiled ground. In **Quick start**, choose **Path brush**, capture the path tile as B, and click **Path Brush** in Edit Mode. Drag to lay B over faces and blend neighbouring faces into it. **Ctrl-drag** erases. **[** and **]** resize the brush, and **Enter**, **Esc**, or right-click finishes the tool. **Ctrl+Z** undoes a stroke.
- **Paint Selected** and **Clear Selected** adjust the local path. Where two different path tiles meet, an existing border keeps its tile while a matching painted face still supports it. To intentionally apply the captured tile, style and feather across the active mesh's paths, use **Reapply B to All Paths**.
- **Blend a seam** uses the tiles already placed on both sides. Select the edges where they meet, or select the faces on both sides, then click **Blend This Seam**. Choose which side changes with **Sides** and adjust how far the fade reaches with **Feather**.

## Layer an overlay

1. Under **Texture Blend > Quick start**, choose **Overlay cell**. Capture the base tile as **A**.
2. Open **Overlay Browser** and choose a source. **Mesh Atlas** uses the captured A image, or the active face's atlas if A is empty. Its cell size is **Tile Size** in Map Tiles. For a second image, choose **Separate Sheet**, select a loaded image or click **Open Sheet…**, and set **Cell Size** to the width of a square tile on that sheet. You can use 16 px decals on a 64 px mesh atlas.
3. Click **Scan Overlay Cells**. The list contains whole cells with both clear and solid pixels. Choose a **Kind** to filter the list, select a row and inspect its checkerboard preview. **Use as B** captures that cell. Opening the sheet or selecting a row keeps the previous B available until you make that choice.
4. Select the destination faces and click **Apply Blend**. Adjust **Opacity** to control how strongly B shows over A. With a shared material, different cells from one sheet use one overlay texture slot in Unreal.

![The Separate Sheet browser showing a selected overlay cell and its checkerboard preview.](images/overlay-sheet.png)

**Scan with Less Memory** appears below the regular scan button on Blender builds with OpenImageIO, for single 8-bit RGBA images of at least 4,194,304 pixels (for example, 2048 × 2048). It supports sRGB and Non-Color images with **View as Render** switched off. Use it when RAM is tight. Blender writes a temporary uncompressed TIFF from the current pixels, including unsaved paint edits. Allow about 64 MiB of temporary disk space for a 4096 × 4096 sheet. The file is removed after reading. Both buttons use the same cell grid, filter and thumbnail rules.

For a single cutout that fills a PNG, choose **Open PNG as B**. **Soften B** generates a soft edge from a captured tile. If Blender cannot write beside the project, Sprotile packs the overlay into the project. To get a separate PNG, save the project in a writable folder and run **Soften B** again with the same settings. For artwork with a pure black background, the PNG file selector also offers **Pure black key**.

Scan again after painting or reloading the sheet. Replacing its source file, changing **Alpha Mode** or changing **Color Space** also requires a fresh scan before **Use as B** becomes available. Saved scans from 6.3.1 and earlier need one rescan. Your selected coordinates stay selected if the cell still matches the filter. Rescanning refreshes the A and B thumbnails that use this image, including captures in other scenes.

If the scan is empty, check **Alpha Mode** first. **None** tells Blender to ignore transparency. A 1 px grid cell cannot contain both a clear and a solid pixel. A qualifying cell has at least one pixel below 50% alpha and one at or above 50%. Incomplete cells along the right and bottom edges are skipped. A B tile captured from a large scan can reuse its reduced preview. Rescanning restores those previews after reopening a file. Pack external images into the Blender file or keep their paths available when moving the project.

## Export blends to Unreal

1. Open **Sprotile > Unreal Export** and select the meshes you want to export. Use **Prepare UVs for Unreal** if the report asks you to reorder the maps. It puts the render map (including A), B, Factor, and optional Edge in UV channels 0–3.
2. Export with Blender's FBX exporter. For Paint B, export vertex colours with **Tint** active.
3. In Unreal, turn off generated lightmap UVs or set their destination to an unused channel at index 4 or higher. Use a material built around Sprotile's blend decoder and copy the reported material settings and overlay slots from Blender's panel. [Unreal Custom node HLSL](unreal/SprotileBlend.hlsl)
