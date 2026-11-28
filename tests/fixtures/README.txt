COMPATIBILITY FIXTURES

These sources are used by the current compatibility and comparison tests.

5.5.3/sprotile.py comes from sprotile-5.5.3-quality.zip.
SHA-256 1b05b1441f0b457107d1100a19b2145ef1e501c8ae78b628b296e177cac76507

test_blend_angles.py uses it to create shared and separate blend files
before loading them with the current add-on. It checks angle upgrades,
Undo and saved-file behavior.

5.7.0/sprotile.py comes from Sprotile-5.7.0.zip.
SHA-256 0a443523a3d872afcdc993f8666854a0f14060366e206fc8b177d1575b721207

test_snow_edge.py uses it to create an old grass blend before checking
that the current add-on can add snow without changing the grass.

The test runner builds these old Blend files in its temporary directory.
The fixtures should stay here when clearing old releases or backups.

5.6.0/sprotile.py checks how a pre-copy release handles a copied tile.
SHA-256 71fc79267db33feec7f8b946b029b16a8a8ca0cabcf208d9a7db7d6434e51588

5.7.4/sprotile.py is the optional quality comparison baseline.
SHA-256 5ebbc1159ba4841ffb3a70606b30b113eb96869a1a7b7e5eaf820e5b97bb0609

5.7.5/sprotile.py checks that adding overlays preserves an older shader.
SHA-256 801e653606ac0a289aba7fe09429b0b427150b1c49f7533ff66c25e464065cd3
