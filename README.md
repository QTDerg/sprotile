# Sprotile 6.5.0

Sprotile maps tiles from a texture atlas onto meshes in Blender 4.4 and later. Paint individual faces, fit one tile across a patch, or blend two tiles along a path or seam.

**[Search tutorials, guides and shortcuts](sprotile/assets/guide.html)** · [Read the illustrated guide](docs/Guide.md) · [6.5.0 changes](docs/Sprotile-6.5.0-Notes.txt)

**Change one trail.** Select a centre or border face in Edit Mode. Choose **Texture Blend → New Blend → Quick start → Path brush**, capture B from the same atlas and set **Style** and **Feather**. Click **Reapply B to Selected Paths** to change the whole trail and keep disconnected copies intact. [Step-by-step example](docs/Guide.md#change-one-path)

**Duplicate a path.** In Edit Mode, choose the path in **Blends on This Mesh** and click **Select Faces**. Press **Shift+D**, move the copy and confirm. The copy gets its own row for selection, renaming and edits. [Step-by-step example](docs/Guide.md#duplicate-a-path)

In Blender, press **F3** and choose **Search Sprotile Help**, or open **Sprotile → Map Tiles → Quick Help**. Search works offline. Try **soft brush**, **old tile**, **Shift D** or **v6.5**. Click the search box or press **/** to browse by topic type. Press **Esc** to return to your article.

When browsing the repository on GitHub, download the HTML file and open it locally to use search. The [Markdown guide](docs/Guide.md) has the same steps and pictures.

## Install

1. Download **Sprotile-6.5.0.zip** under **Assets** on [GitHub Releases](https://github.com/QTDerg/sprotile/releases/latest). To build this checkout locally, run `python build.py` in the repository root with Python 3.11 or later. It creates `dist/Sprotile-6.5.0.zip`.
2. If you're upgrading from the original single-file add-on, including upstream 5.3, disable and remove it in **Edit > Preferences > Add-ons**, then restart Blender. If you already use the Sprotile Extension, install the new ZIP over it.
3. Drag the ZIP into Blender and follow the installation prompt. You can also select **Install from Disk** from the menu in **Edit > Preferences > Get Extensions**.

If Blender reports `module loaded with no associated file` after installing an older GitHub **Source code** ZIP, quit and reopen Blender, then install the named release ZIP.

## Map your first tile

1. Select a mesh, press **Tab** for Edit Mode, switch to Face Select, and select the faces to texture.
2. Press **N** in the 3D Viewport and open **Sprotile > Map Tiles**. On a fresh mesh, **Use Practice Atlas** gives you moss, brick and a leaf decal at the default 64 px tile size. To use your own image, click **Set Up Atlas…**. Faces with an atlas material are ready for the picker.
3. Set **Tile Size** to the atlas cell size in pixels, choose its tile shape, then click **Open Picker**. Click a tile and choose **Map Per Face**. Switch the viewport to **Material Preview** to see the result.

## Paint a decal from a separate sheet

1. Choose **Texture Blend → Quick start → Overlay cell**. Pick the background in the atlas and click **Capture A**.
2. In **Overlay Browser**, choose **Separate Sheet**. Open the PNG and set **Cell Size** to the size of one decal. The mesh atlas keeps its own grid.
3. Click **Scan Overlay Cells**, select a row and click **Use as B**. Select the destination faces and click **Apply Blend**. [Overlay walkthrough](docs/Guide.md#layer-an-overlay)

For large 8-bit sheets, **Scan with Less Memory** trades a temporary disk copy for lower peak RAM. [Practice on a cube](docs/Guide.md#put-brick-and-a-leaf-on-a-cube) · [Draw a path](docs/Guide.md#paint-paths-and-blend-seams) · [Blender release checks](tests/README.md)

## Maintain the guide

Edit [Guide.md](docs/Guide.md), then run `python -B docs/build_guide.py`. The generator combines each topic, its keyword comment, the supplied illustrations, the Unreal shader and 6.x notes into one self-contained HTML file. For a new topic, add its heading slug to the appropriate group in [build_guide.py](docs/build_guide.py). Run `python -B docs/build_guide.py --check` before packaging to catch missing or stale content. The extension includes the generated guide.

## Credits

Sprotile was created by **QTDerg** for the Spaghetti Spyro community, inspired by **Sprytile**. Its name combines Spro and Sprytile. **CrystalFissure** contributed fixes and the 6.x extension updates. [Spro](https://www.reddit.com/r/Spyro/comments/132t3ac/spro/) · [Sprytile](https://github.com/Sprytile/Sprytile)

Released under the MIT License. [License](LICENSE)
