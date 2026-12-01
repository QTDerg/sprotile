# Sprotile

Sprotile maps tiles from a texture atlas onto meshes in Blender 4.4 and later. Paint individual faces, fit one tile across a patch, or blend two tiles along a path or seam.

## Install

1. Download the named `Sprotile-<version>.zip` under **Assets** on the [Releases page](https://github.com/QTDerg/sprotile/releases/latest). To build an installer from a checkout, run `python build.py` from the repository root with Python 3.11 or later. It writes the ZIP to `dist/`.
2. If you're upgrading from the original single-file add-on, including upstream 5.3, disable and remove it in **Edit > Preferences > Add-ons**, then restart Blender. If you already use the Sprotile Extension, install the new ZIP over it.
3. Drag the ZIP into Blender and follow the installation prompt. You can also select **Install from Disk** from the menu in **Edit > Preferences > Get Extensions**.

If Blender reports `module loaded with no associated file` after installing an older GitHub **Source code** ZIP, quit and reopen Blender, then install the named release ZIP.

## Map your first tile

1. Select a mesh, press **Tab** for Edit Mode, switch to Face Select, and select the faces to texture.
2. Press **N** in the 3D Viewport and open **Sprotile > Map Tiles**. On a fresh mesh, **Use Practice Atlas** gives you moss, brick and a leaf decal at the default 64 px tile size. To use your own image, click **Set Up Atlas…**. Faces with an atlas material are ready for the picker.
3. Set **Tile Size** to the atlas cell size in pixels, choose its tile shape, then click **Open Picker**. Click a tile and choose **Map Per Face**. Switch the viewport to **Material Preview** to see the result.

## Paint a decal from a separate sheet

Capture the mesh tile as A, then choose **Separate Sheet** in **Texture Blend > Overlay Browser**. Pick an image or open a PNG and set the size of its cells. Scan, select a cell, and click **Use as B**. The sheet and mesh atlas can use different tile sizes. [Overlay walkthrough](docs/Guide.md#layer-an-overlay)

For large 8-bit sheets, **Scan with Less Memory** trades a temporary disk copy for lower peak RAM. The practice lesson uses a small atlas and walks through placing a leaf on a brick cube. [Practice lesson](docs/Guide.md#put-brick-and-a-leaf-on-a-cube) · [6.3.4 patch notes](docs/Sprotile-6.3.4-Notes.txt) · [Blender release checks](tests/README.md)

## Credits

Sprotile was created by **QTDerg** for the Spaghetti Spyro community, inspired by **Sprytile**. Its name combines Spro and Sprytile. **CrystalFissure** contributed fixes and the 6.x extension updates. [Spro](https://www.reddit.com/r/Spyro/comments/132t3ac/spro/) · [Sprytile](https://github.com/Sprytile/Sprytile)

Released under the MIT License. [License](LICENSE)
