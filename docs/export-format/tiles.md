# Surface tiles

A tile pyramid holds one surface layer of a body at the full detail of its source. The renderer fetches only the tiles that its camera needs.

Each surface layer of each body has a pyramid: the colour map (one pyramid for each frame of a map with frames), the height map, the night-lights map and the specular mask. Earth's cloud overlay has one pyramid for each snapshot: see *Clouds*. The star map has one too, on the same grid: see *Star map*. A specular mask can instead be the alpha of the colour tiles of its body: see *Alpha*.

Ingest builds the pyramids (`space-map-ingest --targets tiles`). They are not part of the export directory: a pyramid is thousands of files, and the host of the export has a file limit. They are written to `space-map-tiles/`, which has the same `v1/` layout as the export. The tile host (`infrastructure/tiles/`) serves that directory as it is, so a pyramid is public when its build ends.

**Path:** `tiles/{id}/{z}/{x}/{y}.webp` for the map, and `tiles/{id}/{cap}/{z}/{x}/{y}.webp` for a polar cap (`cap` = `north` or `south`). A map with frames has one such tree for each frame, in `tiles/{id}/{NN}/` (`NN` = `01`..`frames`). The frames divide the year into equal parts, from January: with 12 frames, frame `01` is January, and with 4 frames, frame `01` is January to March and frame `04` is October to December. A sparse pyramid also has a file `presence.bin` in the root of the map and of each cap: see *Sparse pyramids*.

`id` is the id of the [texture](textures.md) bundle of the same layer: `naif-499` for the colour map of Mars, `naif-499_displacement` for its height map. The tiers of that bundle stay in the export and are the fallback when the tile host is not available.

## Grid

All pyramids use the same grid. A tile is 1024 × 1024 px. Level `z` covers the body with `2^(z+1)` columns and `2^z` rows of tiles, in the equirectangular projection and the alignment of the tiers: 180°W at the left edge, east to the right, north at the top.

| Level | Tiles     | Full size (px)   |
|-------|-----------|------------------|
| 0     | 2 × 1     | 2048 × 1024      |
| 1     | 4 × 2     | 4096 × 2048      |
| 2     | 8 × 4     | 8192 × 4096      |
| `z`   | `2^(z+1)` × `2^z` | `2048·2^z` × `1024·2^z` |

`x` counts columns to the east from 180°W. `y` counts rows to the south from the north pole. Tile `(z, x, y)` covers the same area as the four tiles `(z+1, 2x..2x+1, 2y..2y+1)`.

The finest level (`max_level`) is the first one that is as wide as the finest source. A source that is less than 10% wider than a level is resampled down to that level. Each level below the finest is the 2 × 2 average of the level above it. Tiles do not overlap, and a level joins without a seam across the ±180° meridian.

## Polar caps

Near a pole the columns of the grid come together, and a tile is much narrower on the ground than it is high. Thus each pyramid also has a cap for each pole, in a projection that does not stretch there. The renderer uses the caps at latitudes above approximately 60°: it goes to a cap at 62° and back to the map at 58°. Between the two, a patch near the camera decides: the renderer uses the chart that the patch is on.

A cap is a square in the polar stereographic projection, with the pole at its centre. The middle of each side touches latitude 45°, and the corners are at latitude 29°. The cap shows the ground as seen from above its pole, with the prime meridian to the right. East is counter-clockwise on the north cap and clockwise on the south cap.

Level `z` of a cap has `2^(z-1)` × `2^(z-1)` tiles, from level 1 (one tile) to `max_level`. A pyramid with `max_level` 0 has no caps. `x` counts columns from the left and `y` counts rows from the top. At a level, a cap has 1/8 of the tiles of the map, so the two caps add 25% to a pyramid.

For a point at latitude `φ` and east longitude `λ`:

```
r = tan((90° − |φ|) / 2) / tan(22.5°)
u = (1 + r·cos λ) / 2
v = (1 − r·sin λ) / 2      north cap
v = (1 + r·sin λ) / 2      south cap
```

`u` and `v` are fractions of the width and the height of the cap, from its top-left corner. Tile `(z, x, y)` covers `u` from `x / 2^(z-1)` to `(x + 1) / 2^(z-1)`, and `v` from `y / 2^(z-1)` to `(y + 1) / 2^(z-1)`.

At the pole, a pixel of a cap is 5% larger on the ground than a pixel of the map at the same level. Away from the pole it becomes smaller, by 15% at the middle of a side.

## Star map

The star map (`stars`, type `cubemap_skybox`) has a pyramid of the whole sky, from the same HDR file as its cube faces. The cube faces stay in the export: they are the backdrop of the 3D scene, and the fallback of a star chart when the tile host is not available. The pyramid holds the map at the pixel size of its source (64K: level 5, 182 px per degree at the equator), where a cube face has 45 px per degree.

The grid and the caps are those of a body, with the celestial sphere in place of the body. The frame is ICRS (`frame` of the `skybox` block). The east longitude of the grid is minus the right ascension: `λ = −α`, and the latitude is the declination `δ`. The map thus shows the sky as seen from inside the sphere, with north up and east to the left: right ascension 12h is at the left and right edges, 0h is in the middle, and it increases to the left.

For a unit vector `(x, y, z)` in ICRS axes, as fractions of the width and the height of a level from its top-left corner:

```
u = (0.5 − atan2(y, x) / 360°) mod 1
v = acos(z) / 180°
```

On a cap, with `r` as in *Polar caps* and `α` the right ascension:

```
u = (1 + r·cos α) / 2
v = (1 + r·sin α) / 2      north cap
v = (1 − r·sin α) / 2      south cap
```

A cap shows the sky around its pole as seen from inside the sphere. Right ascension increases clockwise on the north cap and counter-clockwise on the south cap.

The tiles hold linear light, not a picture for display: see *Tile content*. The source states the light of the sky from 0 to 1. It shows a bright star as a larger disc, not as a brighter pixel: the middle of the disc is 1 for each of them. The brightness of a star is thus the sum of its light, which the levels keep. The star map has no patches.

## Clouds

Each snapshot of Earth's clouds has its own pyramid in each of the two sets of the [tiers](textures.md), with the name of the frame: `tiles/naif-399_clouds/{YYYYMMDDHH}/` in the older set, `tiles/naif-399_cloudstack/{YYYYMMDDHH}/` in the stacked set. `max_level` is 3, the full detail of the infrared picture. The polar passes are sharper, so each cap has a level 4 too. It is a patch on the cap with `map_levels` 0, and has the tiles 1 to 6 on both axes, which is the ground past 60° of latitude. See *Patches*.

A tile of the older set is grey, lossy WebP, `tile_size` square. Its value is the opacity of the cloud, from 0 to 255. Its tiers have the opacity in their alpha instead. Readers deployed before the stacked set read it, and it is written for them only.

A tile of the stacked set is grey, lossy WebP, `tile_size` wide and `2 · tile_size + 32` high. With `H = tile_size`, its rows are:

| Rows | Content |
| --- | --- |
| `0` to `H − 1` | The opacity of the cloud, 0 to 255. |
| `H` to `H + 15` | The last row of the opacity, again. |
| `H + 16` to `H + 31` | The first row of the height, again. |
| `H + 32` to `2H + 31` | The height of the cloud tops above sea level, over the same ground as the opacity: `km = height_km · value / 255`. |

The 32 rows between the halves are the gutter. The encoder smooths about 3 rows on each side of the edges of its 16-pixel blocks. The gutter puts the step between the halves 16 rows away from each half, so each half keeps its own values. To sample a point at `v` (0 to 1, from the top of the tile), a renderer takes the texel row `y = v · H` for the opacity and `y = H + 32 + v · H` for the height, and clamps `y` to half a texel inside that half: `[0.5, H − 0.5]` or `[H + 32.5, 2H + 31.5]`. The texture coordinate is `y / (2H + 32)`. Mipmap levels 1 to 4 keep the halves apart. A coarser level mixes them.

The height comes from the infrared picture: how much colder the cloud is than the clear sky at that place and hour. It is right to about a kilometre for thick cloud, and too low for thin high cloud. Where the infrared picture does not reach, past about 76° of latitude, it is one value per pole: the usual height of the cloud at 62 to 70° of that hemisphere. The height has half the detail of the opacity. A texel's height is the mean height of its cloud, weighted by the opacity. Where there is no cloud, the height is that of the nearest cloud, so a filter at the edge of a cloud mixes only cloud heights.

The tiers of the stacked set have the same layout.

The older set's `tiles` block is in the `clouds` block of the body, the stacked set's in its `stack` block, whose `height_km` is the height of the value 255. A block's `since` is the first snapshot with a pyramid: each snapshot from there on has one, and a renderer draws an older snapshot from the tiers alone. All snapshots and both patches of a set have the same `version`. It changes with the recipe of the mask or of the tiles, and in the stacked set of the height.

## Patches

A landing site can have a mosaic that is much sharper than the map of its body. A patch holds such a mosaic: it continues the pyramid past `max_level`, but only over the ground that the mosaic covers.

A patch uses the grid and the paths of the map: `tiles/{id}/{z}/{x}/{y}.webp`, with `z` from `max_level + 1` to the `max_level` of the patch. At its finest level, the patch has the tiles from column `x[0]` to `x[1]` and from row `y[0]` to `y[1]`. At a level `n` levels above that, it has the tiles from `x[0] >> n` to `x[1] >> n` and from `y[0] >> n` to `y[1] >> n`. No other tile of these levels exists, and a renderer must not ask for one.

A patch does not have to fill that rectangle. Its `rows` then give the first and the last column of each row of tiles at one of its levels, from row `y[0]` down. At a finer level, a row has the tiles under those of `rows`. At a coarser level, it has the tiles from the first to the last column over the rows that it contains.

The ground around a fine patch can be on a wider, coarser patch: a 0.3 m photo of a launch site in 10 m satellite imagery, for example. The fine patch then has a `min_level`, its first level, which is after the `max_level` of the wider patch. There can be levels between the two: they have no tiles there. Its range at coarser levels has no tiles of its own.

The builder makes a patch from the finest tiles of the pyramid and from the mosaic. The colour and the tone at large scales are those of the tiles, so a patch joins the map around it without a step. All detail below a set scale comes from the mosaic alone. The map and a mosaic of another team can disagree on the position of a feature by some pixels of the map, and a mix of their detail would show the feature twice. At the edge of the mosaic the patch fades into the map. A tile of a patch that the mosaic covers only in part shows the enlarged map in the remaining part.

A patch also shows in the finest levels of the pyramid: `map_levels` of them, from `max_level` of the pyramid up. Without this, a view that goes in would change one picture of the ground for another at the first level of the patch. The builder draws the patch over each tile of these levels that the mosaic touches, with the same fade at the edge of the mosaic. The scale below which the mosaic gives the detail is half as many pixels at each coarser level. `map_levels` is the number of levels where this scale is more than one pixel: 4 levels for the default of 16 pixels, and none for 1 pixel or less. A patch of a height pyramid has none: its tiles hold heights in three bytes, which cannot be mixed as colours are. These tiles keep their paths. The builder keeps the tile that the pyramid made in `.map/{z}/{x}/{y}.webp` and the picture that each patch draws over it in `.over/{patch id}/{z}/{x}/{y}.webp`, both in the directory of the pyramid. It makes the tile again from these when a patch changes, and puts the tile of the pyramid back when no patch touches it. A renderer does not read these two directories.

Apart from such a pair, two patches of one pyramid have no tile in common past `max_level` of the pyramid. At the first level of a patch a tile is large, so two mosaics that are near each other can touch the same tile. The builder refuses the second of two such patches: mosaics that are this near belong in one patch. The height patches of the launch site builder are the exception: see below.

A renderer draws the levels of a patch when a window of that level reaches the tiles of the patch, also from a point beside the patch. These levels have no tiles around the patch, so a renderer keeps some windows on the levels of the pyramid for the ground there.

A height pyramid can have patches too. Such a patch holds a terrain model of the site, and the builder makes it in the same way, with sums in place of ratios. The heights at large scales are those of the pyramid. The terrain model gives the relief below the set scale. A terrain model and the map of its body are tied to the body by different measurements, and one can be some metres above the other. The builder thus measures the difference between them at the set scale and removes it. Two terrain models of one patch can also be some decimetres apart where they meet. A later model thus replaces an earlier one gradually, across 16 pixels of the finest level from each edge of its data. A height patch of a site usually has the `id` of the colour patch of that site, but the two are not related: each has its own tile ranges and its own `max_level`.

The launch sites of Earth and some observatories have patches from a builder of their own, `space_map_data.launch_imagery`, and are not in `textures.json`. They are patches of a pyramid with frames and water: each frame has the tiles of every patch, in the colours of its season, and the alpha of a tile is the water mask of that season. The sites are the launch ranges whose pads GCAT places well, and the observatories that the configuration of the builder names. Pads that are near enough to share a picture are one site, and a range with pads far apart has several. A pad in open sea has none. A site has a patch of 10 m satellite imagery and, where there is an open photo from a plane or a satellite, a patch of that photo on it. An observatory has the same patches as a launch site. A test site or an observatory can be near another site, its host. If all of its photo is on the 10 m patch of the host, it has only a patch of that photo. This patch starts one level later than the others, so that it shares no tile with the photo of the host. If all of its photo is off the tiles of the host, it has a 10 m patch too, without those tiles: this patch has `rows`, and both patches fade into the map where they meet. The builder refuses a photo that is over the edge of the patch of the host, and a site that is on the tiles of another one without a host. The photos are those of the USDA (NAIP) and of NOAA in the United States, of LINZ in New Zealand, of the GSI in Japan, of the Australian Capital Territory, of the IGN of Spain and that of France, of the DGT in Portugal, of swisstopo in Switzerland, of Geobasis NRW, the LDBV, the LGB, the LGV, the HVBG and the LGLN in Germany, of the BEV in Austria, of the Regione Toscana in Italy, of Beeldmateriaal in the Netherlands, of the SPW and of Digitaal Vlaanderen in Belgium, of the Maa- ja Ruumiamet in Estonia, of the LĢIA in Latvia, of the GUGiK in Poland, of the ČÚZK in Czechia, of Lantmäteriet in Sweden, of GeoDanmark in Denmark, of the DGU in Croatia, of AGEA and the Regione Basilicata in Italy, of the GDI-Th in Germany, of the NLS in Finland, of the Environment Agency in England, of the AWI and the DLR at Ny-Ålesund, of New South Wales, Tasmania and Geoscience Australia in Australia, of the IGN of Argentina, and of the province of Ontario, the Northwest Territories and Géomont in Canada. Where no open aerial photo is there, the photo can be from a satellite: CBERS-4A of INPE, with pixels of 2 m, or Satellogic, with pixels of 1 m. The `organisation` of a patch says whose photo it has. One photo serves all seasons, in the colours of each. The photo does not fade into the map at its edge: it ends along a line that the builder finds, on roads, shores and other edges that both pictures show. A photo can have no data in a part of its patch, for example far from the shore. The tiles there show the satellite imagery, or the older NAIP photo on a site whose own photo is NOAA's. Where the photo shows, it also gives the edge of the water: from its near infrared, or from red over blue for the photos of the GSI, the Australian Capital Territory, the IGN of Spain, the LDBV, the HVBG, the BEV, the ČÚZK, Géomont, the NLS, the Environment Agency (its RGB photos), the Northwest Territories, AGEA, the Regione Basilicata, the IGN of Argentina, the DGU, New South Wales, Tasmania, Geoscience Australia, swisstopo before 2026 and the Maa- ja Ruumiamet after 2024, which have none. NOAA's have none either: there, the near infrared of an older NAIP photo gives it. At a site that is marked as lava, water off the shore must also be greener than it is infrared: black lava and shaded cliffs pass for it otherwise. At a site that is marked for its cliffs, a reflectance near or below zero becomes a dark colour, and a season in shade does not replace what another season shows in the sun. These patches keep no `.over`: the builder draws the last levels of the map from the first level of the 10 m patches, and can draw two sites in one tile.

A site whose pads are all at or above 60° of latitude is on the cap of that pole: its 10 m patch, its photo, its ground and its meshes. Any other site is on the map with all of these. The levels 10 and 11 of the cap have almost the same pixel size as those of the map: 9.7 m at 69° and 9.5 m at 63°, at level 11. The builder resamples the satellite images, the photo and the lidar one time only, from their own grid to that of the cap. The ground of a site from its lidar must be on one side of 60°, because a renderer takes the heights of a vertex from the map up to that latitude and from the cap past it. The builder refuses other ground.

The colours of a site are those of its own quarter. Where the satellite mosaic of a quarter has a hole, the site shows the quarter before, then the quarters after, as the map around it does. In a quarter whose sun stays below 20° at noon, slopes in shadow look like water. There, the mask has water only where a quarter with a higher sun shows water too. A lake that is under ice in one or two quarters keeps its water in the others.

A tall building leans in an aerial photo, and hides ground. A site can have a survey of its buildings: lidar, or the shadows in the photo and a map of tree heights, with mapped outlines and the photos of other years. The builder then puts each roof back over its walls and takes the ground that it hid from the other photos. The credit line of the patch names all these works. Such a site also has its buildings and trees as meshes: see *Structures*.

A site with lidar also has a patch of `naif-399_displacement`, with the `id` of its photo patch. The heights of Earth are 76 m wide in a pixel, and are those of treetops, so they show no dish or pit. The builder takes the lidar points of the ground, averages them to 2.4 m, and makes a height patch of them as described above, with a set scale of 8 pixels of the pyramid (600 m) and a `max_level` of 12 (4.8 m). A finer level would have no use: a vertex of the renderer on a globe as large as Earth is not exact enough. The level of the ground is thus still that of the pyramid at large scales, and can be some metres above the lidar where the pyramid has forest. The patch has ground only where the lidar has it, within 600 m of the edge it fades into the pyramid, and it is moved with the photo. The meshes of the site stand on its tiles of `max_level`. Two sites can be on one tile of these patches. The tile then has the ground of both, and each patch lists it: a renderer can take it from either. The `version` of a patch changes when a site is added to or removed from its tiles. The builder keeps the tiles of each site alone in `.sites/{patch id}/{z}/{x}/{y}.webp`, in the directory of the pyramid, and makes the served tiles from these. In the descriptor, `builder` marks these patches, and the ingest of the other patches does not touch them. `build` is the version of the site, `pyramid` that of the heights under it, and `blocks` lists the tiles of level 14 with lidar. A new height pyramid has none of these patches until the sites are built again.

`space-map-download --sources launch_imagery` fetches the photos of the sites, and the survey of a site that has one. `space-map-ingest --targets tiles` then builds each site that the pyramid does not have, or has from other sources, other pads or another `version` of the pyramid, and takes out the sites that are gone. A site is made from the tiles of the pyramid, so a new pyramid for Earth has no patches until that ingest runs.

A patch can also be on a polar cap. Its files are then in the polar stereographic projection about that pole, and the patch continues the cap past `max_level` in the same way: `tiles/{id}/{cap}/{z}/{x}/{y}.webp`, with `x` and `y` on the grid of the cap. Its tiles of the cap's own levels and the `.map` and `.over` directories are in the directory of the cap. A renderer draws such a patch when its own windows are on that cap: see *Polar caps*.

## Structures

The patch of a site can have the buildings and trees that stand on its ground, as mesh tiles. They are on the tile host, beside the pyramids: `structures/{patch id}/{z}/{x}/{y}.glb`, and one list of them, `structures/{patch id}/site.json`. Ingest installs them with the photo tiles of the patch, and takes them out with the patch.

A mesh tile is on the grid of the site's photo, which is that of the map or of a cap: `{z}/{x}/{y}` is the ground of the photo tile of that name. `cap` in `site.json` is `north` or `south` for a site on a cap, and is absent for a site on the map. The axes of the meshes are the same in both cases: x is east, y is up and z is south at the origin. A building is made of parts: one for each height of its roof, with the walls under it. A dome that the lidar shows is a part with the drum under it. Each part is whole in the tile that has its middle, so it can reach over the edge, and the parts of one building can be in different tiles. A part that reaches more than one finest tile from its middle is cut. The levels go from `top` to 16. A tile has all that the tiles under it have, with less detail, so a renderer draws a tile or those under it, never both. A tile above the finest level with no tiles under it already has every detail of its ground.

```json
{
  "lat": 28.56995,
  "lon": -80.62317,
  "top": 13,
  "error": {"13": 8, "14": 3.5, "15": 1.5, "16": 0},
  "tiles": {
    "16/36168/22362": {"triangles": 31608, "box": [-3580, -3.2, 2116.5, -3311.4, 19.2, 2421.6], "bytes": 281492}
  }
}
```

- `lat`, `lon` — the origin of the meshes, on the ellipsoid. Positions are in metres: x to the east, y up, z to the south, at the origin.
- `top` — the coarsest level.
- `error` — for each level, the number of metres that a renderer compares with the size of a pixel to decide if it draws the tiles under a tile. It is not a limit on what a level leaves out. Level 13 has only the parts that are higher than 25 m or larger than 2500 m², and no trees. Level 14 has those higher than 10 m or larger than 300 m². Levels 15 and 16 have all of them. The trees have a coarser surface at each level above 16. The pictures of walls have a quarter of their width at level 13 and half at level 14.
- `tiles` — every tile: its number of `triangles`, its `box` (least corner, then greatest) and the `bytes` of its file. The box of a tile holds the boxes of the tiles under it. A tile with 0 triangles is only there for those under it, and has no file.

A GLB has Meshopt geometry (`EXT_meshopt_compression`, `KHR_mesh_quantization`) and WebP pictures (`EXT_texture_webp`). Its material tells how a mesh gets its colour:

- `photo` — roofs and trees. They have no picture: they show the colour tiles that the ground has at their place. These are the photo tiles of the patch where it has them, and coarser tiles around it. `TEXCOORD_0` is the place on the map or the cap, counted in tiles from the north-west corner of this tile. It can reach into the tiles around it, so -1 to 2 is packed in 0 to 1: `place = 3 · uv - 1`.
- `walls` — walls, domes, towers and tanks. `COLOR_0` is a linear colour. Where the material has a picture, it holds the walls that an aerial photo shows from the side, and `COLOR_0` is white there.
- Any other material belongs to a model that was placed by hand.

The heights are over the ellipsoid, on the ground of the height pyramid. A renderer must thus displace the ground by that pyramid at full scale.

## Tile content

- **Colour** (`cylindrical`, `cylindrical_monthly`, `cylindrical_night_lights`, `cylindrical_specular`): lossy WebP, quality 80, RGB. A colour pyramid with `alpha` has RGBA tiles: see *Alpha*.
- **Height** (`cylindrical_displacement`): lossless WebP that holds a 16-bit value. Red is the high byte and green is the low byte. Blue counts 256ths of one step of that value.

  ```
  km = bias_km + scale_km · (256·R + G + B/256) / 65535
  ```

  `bias_km` and `scale_km` apply to all tiles of the pyramid and of its patches, so adjacent tiles and adjacent levels agree. They are not the values of the tier bundle, which has 8 bits. The step is the smallest height difference that the source can state (1 m for the Mars DEM, 0.5 m for the lunar DEMs), unless the height range needs a larger one to fit in 16 bits. A decoder must read the bytes unchanged: no colour-space conversion and no premultiplied alpha.

  In the tiles of the pyramid, blue is 0, or 255 where there is no height (see `null_km` below). Only the tiles of a patch use it as a part of the height. A pixel of a patch can be 100 times smaller than a pixel of the pyramid, and a full step between two such pixels would show as a staircase. A tile that is `n` levels below `max_level` of the pyramid states its heights to `1/2^n` of a step, and to 1/256 from 8 levels down. The step thus has the same ratio to the pixel at each level. A decoder that ignores blue gets the height rounded down to a full step.

  A pyramid with ground that nobody measured has `null_km`: the km at which the globe stands there, as on the [tiers](textures.md). In each of its tiles, blue is 255 on that ground and 0 elsewhere. Red and green hold a height of no meaning there, the lowest of the map or 0 km, so a decoder must read blue first and must not filter such a pixel with its neighbours. A pixel has a height where at least half of it was measured, and the height is the mean of that part. No gap is filled, however narrow. Such a pyramid has no insets and no patches. In a pyramid with no `null_km`, blue is 0 in each tile up to `max_level`.

- **Light** (`cubemap_skybox`): lossy WebP, quality 80, RGB. Each channel holds linear light on a power curve:

  ```
  light = (byte / 255) ^ light_gamma
  ```

  `light_gamma` is 4, so half of the byte range is for light below 1/16, where the Milky Way is. The cube faces have another curve (a Reinhard tonemap, then sRGB), which is made for a dim backdrop and makes the bright stars almost equal. The builder resamples and averages the light before it applies the curve. A level is thus the true mean of the level above it, and the sum of the light of a star is the same at each level. A decoder must read the bytes unchanged and apply the curve itself: the tile is not sRGB. A renderer that filters the bytes before it applies the curve gets a star that is too faint.

## Sources of a pyramid

By default a pyramid comes from the same file as the tiers of its bundle. A manifest entry with `tiles: only` replaces that entry for the pyramid, and the tiers do not change. It refines the bundle whose tiers come from the file that it names, which can be the best map of the body or an alternate one. If no bundle comes from that file, it refines the best map. Such an entry can combine files:

- **Insets** replace the first file over a band of latitude, with a blend 1° wide at each edge that is not a pole. A later inset goes over an earlier one. Where an inset has no data, the map under it shows. The lunar height pyramid uses LOLA for the whole body and SLDEM2015 between 60°S and 60°N.
- **Brightness layers** give a colour map the detail that it is too coarse to hold. The builder divides the brightness map by a copy of itself that is blurred to the resolution of the colour map. The result holds only the detail that the colour map cannot show. The builder then multiplies the colour map by this ratio in linear light. The tone and the colour stay those of the colour map, so the coarse levels agree with the tiers. Where the brightness map has no data, the colour map does not change. Where two brightness layers overlap, the later one is used where it has data. The lunar colour pyramid uses the 400 m colour map and the 100 m LROC wide-angle mosaic, which is normalised to one lighting and thus has no cast shadows.

A brightness layer can be one file, a grid of adjacent files, or a polar stereographic image of one cap (PDS3 label), which the builder reprojects. The Mars colour pyramid uses the 925 m Viking colour map and the 3,960 quads of the 5 m CTX mosaic.

Earth's height pyramid comes from one file: the `earth_glo90` downloader merges the 26,475 1° tiles of Copernicus DEM GLO-90 into a global grid at 3″, one compressed TIFF tile per 1° cell, with the sea at 0 m. The builder reads such a file by window. Its rows are those of GLO-90, whose points lie on whole degrees, so the grid reaches half a row past 90°N: `lat_range` and `lon_at_left_deg` on the entry place it.

## Alpha

A specular entry with `tiles_alpha` gives no pyramid of its own. The file that `tiles_alpha` names becomes the alpha of each tile of the best colour pyramid of its body, in all frames. Its `file` still gives the tiers.

Earth's colour tiles hold the water of their own frame: each quarter has a water mask, which is the alpha of that frame's tiles. A mask is 432000 × 216000 px (1/1200°, 92 m at the equator), as a tiled grey TIFF: the sea and coastline from OpenStreetMap; the GSHHG ocean (the sea mask of the Copernicus Water Bodies) where it is wider than about 1 km and ETOPO 2022 puts it at most 1 m above sea level, which adds the estuaries and lagoons that OpenStreetMap's coastline closes; and inland water as the share of the quarter's months in which the Water Bodies saw it (0, 85, 170 or 255), or 255 where they saw it in half of all twelve months. A reservoir that was drained that season is land in its frame, and a floodplain under water for one month of it is a third water. The tiers have one static mask, the mean of the four.

Ice is no mirror, so the alpha is the water times the share of the colour that is not ice. The ice is the sea ice painted from the AMSR2 concentration, and the Sentinel-2 pixels over water as bright as the ice the builder keeps: snow on sea and lake ice, or grey ice where the sea-ice grids see ice. Surf and white sand flats are as bright and count too. A lake whose ice Sentinel-2 sees grey, with no sea-ice grid over it, keeps its water. The tiers' static mask has no ice.

The builder resamples the mask apart from the colour, clears it under ice, and adds it as a fourth channel. The alpha is lossy: it keeps 12 levels. The RGB under a clear pixel is kept as it is, so a decoder that does not premultiply gets the whole colour map. A tile that is opaque everywhere has no alpha in the file, and decodes with alpha 255.

A renderer that draws the tiles as colour must ignore their alpha. A 2D canvas keeps no colour under a clear pixel: remove the `ALPH` chunk (and the `VP8X` header) before such a decode, which leaves a WebP in the simple format.

## Sparse pyramids

A colour pyramid can be sparse: it has tiles only where its source has data. Earth's colour pyramid has no tiles over the open ocean. In place of a tile that does not exist, the renderer draws the colour `ocean` of the descriptor.

A tile of `max_level` exists when its source has data in the tile or within 8 pixels of it. Where a tile that exists has no data, it shows the ocean colour. Within 8 pixels of the data, the colour of the nearest pixel with data fades into the ocean colour, so the water at a coast has no edge. A pixel with data over a part of its area shows its own colour over that part. A tile of a coarser level exists when one of the four tiles under it exists. It is the average of these four, with the ocean colour for each one that does not exist. Thus a tile exists if and only if a tile of `max_level` under it exists.

The alpha of a tile that exists holds the mask as in *Alpha*. The ground of a tile that does not exist is open water.

**Presence:** `presence.bin` tells which tiles of `max_level` exist. There is one in the root of the map and one in the root of each cap: `tiles/{id}/presence.bin` and `tiles/{id}/{cap}/presence.bin`, after `{NN}/` for a map with frames. The renderer appends `?v=` to its URL as to a tile.

The file is a zlib stream (RFC 1950, `DecompressionStream("deflate")` in a browser). Its data has one bit for each tile of `max_level`, in rows from the top, and in each row from the left. Tile `(x, y)` is bit `y·W + x`, where `W` is the number of columns: `2^(max_level+1)` on the map and `2^(max_level-1)` on a cap. Bit 0 is the high bit of the first byte. A set bit means that the tile exists. For Earth at level 9, the data of the map is 1024 × 512 bits (64 KiB), and that of a cap is 256 × 256 bits (8 KiB).

Tile `(z, x, y)` exists when a bit is set in the square of `max_level` tiles under it: columns `x·2^n` to `(x+1)·2^n − 1` and rows `y·2^n` to `(y+1)·2^n − 1`, with `n = max_level − z`. A renderer reads `presence.bin` before it requests a tile of the map or of the cap, and does not request a tile that does not exist. The tile host gives 404 for such a tile. To test a coarse tile in one step, a renderer can make the bits of each coarser level once: a bit is set when one of the four bits under it is set.

## Build

The builder resamples the finest level from the sources one row of tiles at a time. It makes each level below from the level above.

The star map is an EXR file of 12 GiB when decoded. The builder decodes it in bands of 64 lines and keeps 3.5 GiB of them: a row of cap tiles through a pole reads the lines from the pole to 46°, 3.3 GiB, and no band of that row is decoded twice. A build of the star map's pyramid holds about 10 GiB, so the ingest needs a memory cap of at least 12 GiB for it.

A level wider than 524,288 px (level 9 and up) is too large to hold one row of. The builder makes it in blocks of 16 × 16 tiles. Each block gives its tiles for four levels, and one tile of the fifth level down. A row of these tiles then continues as a normal row. After each row of blocks the builder saves its progress. If the build stops, the next run continues from the last saved row, as long as the sources did not change.

The builder makes each cap from the sources, not from the tiles of the map, so a cap is as sharp as the map. It reads an equirectangular source in patches that become narrower towards the pole, where the source has many more columns than the cap has pixels. A polar stereographic source goes into a cap with a rotation and a scale only. Brightness layers are applied on the grid of the cap, where the blur has the same width on the ground in all directions.

The map and the two caps of a pyramid are built one after the other. A part that is complete is not built again when a stopped build continues.

## Descriptor (`tiles/{id}/metadata.json`)

Build metadata. It is in the metadata mirror, not in the tile tree.

```json
{
  "id": "naif-301",
  "source": "https://data.lroc.im-ldi.com/lroc/view_rdr/WAC_EMP",
  "organisation": "NASA",
  "license": "Public domain",
  "attribution": "NASA/GSFC/Arizona State University. Detail: LROC Wide Angle Camera …",
  "type": "cylindrical",
  "version": "88ef1344cc",
  "tile_size": 1024,
  "max_level": 6,
  "layers": [
    { "file": "lroc_color_poles.tif", "source": "https://…", "dimensions": [27360, 13680], "full_width": 27360, "lat_range": null },
    { "files": ["WAC_EMP_643NM_E300N0450_304P.IMG", "…"], "source": "https://…", "dimensions": [109440, 36480], "full_width": 109440, "lat_range": [-60, 60], "role": "brightness" }
  ],
  "levels": [
    { "level": 0, "tiles": 2, "size_bytes": 220000 },
    { "level": 1, "tiles": 8, "size_bytes": 790000 }
  ],
  "cap_levels": [
    { "level": 1, "tiles": 2, "size_bytes": 190000 }
  ],
  "processed_at": "2026-10-07T00:00:00+00:00"
}
```

- `version` — a digest of the inputs that decide the bytes of the tiles: source files, alignment, level limit and the build recipe. The renderer appends it to each tile URL as `?v=`, so tiles can be cached with no expiry.
- `layers` — the source files. The first one covers the whole body. An entry with no `role` after it is an inset. An entry with `"role": "brightness"` is a brightness layer. An entry with `"role": "alpha"` is the mask in the alpha of the tiles; on a map whose frames each have their own mask, its `files` are the masks in frame order. `dimensions` is the size of the files in pixels. `full_width` is the width that a map of the whole body has at the pixel size of the layer: for an equirectangular layer it is the width of the files, and for a polar stereographic image it follows from the pixel size at the pole.
- `levels` — the tiles of the map. `cap_levels` — the tiles of the two caps together, from level 1.
- `frames` — maps with frames only: the number of frames, which divide the year into equal parts from January. `levels` and `cap_levels` count the tiles of all frames.
- `alpha` — the layer that the alpha of the tiles holds: `specular`. Absent when the tiles have no alpha.
- `ocean` — sparse pyramids only: the colour `[r, g, b]` (sRGB, 0–255) of the tiles that do not exist and of the ground with no data in the tiles that exist. See *Sparse pyramids*. `levels` and `cap_levels` count only the tiles that exist.
- `patches` — present when the pyramid has patches. Each has an `id`, a display `name`, its own credit fields (`source`, `organisation`, `license`, `attribution`), a `version`, its `max_level`, the tile ranges `x` and `y` at that level, its `map_levels`, its source `files` (absent for the launch sites) and its `levels`. `cap` is `north` or `south` for a patch on a cap, and is absent for a patch on the map. `structures` is for a patch with meshes on its ground: the `version` of their files, their number of `tiles`, their `size_bytes` and their `credits`. `full_width` is that of its finest file, as on a layer. `bounds` are the `west`, `east`, `south` and `north` edges of its files together, in degrees. For a file on a cap they are the edges of the ground along its border.
- `observers` — the spacecraft whose observations the pyramid is made from, as the manifest names them; `null` where it names none. The export serves them on the block of the map: see *Observers* in [textures.md](textures.md).
- `displacement_bias_km`, `displacement_scale_km`, `absolute_radius` — height pyramids only. See *Tile content*.
- `null_km` — height pyramids with gaps only: the height at which the globe stands where there is none. See *Tile content*.
- `height_accuracy_m`, `height_accuracy_nearby_m` — the vertical accuracy that the source of a height pyramid states, and the same between nearby points on gentle slopes; `null` or absent where it states none. From the manifest.
- `light_gamma` — the star map only: the exponent of the curve of its tiles. See *Tile content*.

The export copies the fields that the renderer needs into a `tiles` block, inside the block of the layer (`texture`, `displacement`, `night`, `specular`) in `systems/{bary}.json`, in the object bundle and in `credits.json`:

```json
"displacement": {
  "id": "naif-499_displacement",
  "tiers": ["high", "low", "medium"],
  "scale_km": 29.44,
  "bias_km": -8.2,
  "tiles": {
    "id": "naif-499_displacement",
    "tile_size": 1024,
    "max_level": 6,
    "version": "316261e010",
    "scale_km": 65.535,
    "bias_km": -8.528,
    "source": "https://…",
    "organisation": "USGS",
    "license": "Public domain",
    "attribution": "…"
  }
}
```

A pyramid with patches has a `patches` array in the block. Each patch has `id`, `max_level`, `map_levels`, `x`, `y`, `version` and its credit fields, and, where they apply, `cap` for a patch on a cap, `min_level` for a patch on a wider one, and `rows` (`level`, and `x`: a list of `[first, last]`) for a patch that does not fill its rectangle:

```json
"patches": [
  {
    "id": "jezero",
    "max_level": 16,
    "map_levels": 4,
    "x": [93652, 93783],
    "y": [25970, 26102],
    "version": "5c0a91d2e7",
    "source": "https://…",
    "organisation": "USGS",
    "license": "Public domain",
    "attribution": "…"
  }
]
```

A patch with meshes on its ground has `structures`: the `version` that the files under `structures/{patch id}/` take in `?v=`, which changes with any byte of them, and their `credits`. A credit has the fields `source`, `organisation`, `license` and `attribution`. One of them can have the `source` of the patch:

```json
"structures": {
  "version": "9d2f6b01c4",
  "credits": [
    {
      "organisation": "OpenStreetMap",
      "source": "https://www.openstreetmap.org/copyright",
      "license": "ODbL 1.0",
      "attribution": "…"
    }
  ]
}
```

The tiles of a patch use the `version` of the patch in `?v=`, not that of the pyramid. A patch also changes tiles of the pyramid: the tiles of the map that are in its range at the last `map_levels` levels of the pyramid, with the range found as for the levels of the patch. Such a tile uses the versions of the patches that have it, in the order of the array, with a `.` between them. A patch on a cap changes the tiles of that cap in the same way.

The `tiles` block has its own credit fields because a pyramid can come from a different source than the tiers. The star map is not a layer of a body: its `tiles` block is in the `skybox` block of [`metadata.json`](metadata.md), with `light_gamma`. `scale_km` and `bias_km` are present for height pyramids only, `null_km` for those with gaps, `frames` for maps with frames only, `alpha` for a colour pyramid whose tiles hold a mask in their alpha, and `ocean` for a sparse pyramid. `distribution` is present when the source has a restricted licence, with the same meaning as on a texture.

## Manifest fields

No field is necessary to get a pyramid. These fields change how it is built:

- `tiles: only` — the entry is the source of the pyramid of its body, in place of the entry that the tiers come from. It makes no tiers.
- `tiles: external` — the pyramid of the bundle has a builder of its own, and ingest keeps it as it is. Earth's colour pyramid is built by `build_earth`, whose `--install` puts a finished build in place. It also writes level 4 of each frame of the pyramid as one image, 32768 × 16384 px with the `ocean` colour for the tiles that do not exist, which is the `file` of the entry: the tiers and the tiles show the same map. Earth's specular entry has it too: its quarterly masks go in the alpha of those tiles.
- `tiles: false` — no pyramid, for a map whose detail the tiers hold whole. A map of units (`units`) and most maps of values (`colour_from_scale`) need it: see [textures.md](textures.md).
- `tiles_max_level` — limit on the finest level.
- `lat_range` — `[south, north]` edges of the file of the entry, when they are not the poles. On a colour map the ground outside them is grey (`#484848`). On the other maps the edge rows repeat there.
- `null_km` — height maps only: the km at which the globe stands where the source has no height. The ingest stops at a source with gaps whose entry does not have it. It goes with neither `insets` nor `patches`.
- `repair_gaps: true` — height maps only, and not with `null_km`: takes gaps up to 8 pixels wide from the heights around them. Mars has it, for a part of one column of its 200 m map at 180°. Wider gaps still stop the ingest.
- `tiles_alpha` — specular entries only: the file of the mask that goes in the alpha of the colour tiles of the body, in place of a pyramid of its own. See *Alpha*.
- `tiles_ocean` — colour maps only: the colour `[r, g, b]` that makes the pyramid sparse. See *Sparse pyramids*. Each layer of the pyramid must then give RGBA: A is the part of the pixel that has data, and RGB is the colour of that part.
- `frames` — `cylindrical_monthly` entries only: the number of frames, 12 by default. It must divide 12. In `file`, `grid` and `download_dir`, `{frame}` is the number of the frame from 1, and `{month}` and `{month_name}` are the first month of the frame: `4` and `april` for frame 2 of 4.
- `sharpen_sigma` — width of the blur that separates the detail of the brightness layers from the colour map, in pixels of the colour map. The default is 0.7. Use a larger value when the colour map is much softer than its pixel size.
- `soften_colour` — blurs the colour map by `sharpen_sigma` before the brightness layers go on it. Use it when the colour map and a brightness layer disagree on the position of features by some pixels of the colour map: the colour map then gives the tint only, and no feature shows twice. It has no effect on an entry without brightness layers.
- `insets` — list of finer maps, each with `file`, `source` and `lat_range: [south, north]`.
- `brightness` — list of brightness layers (colour maps only). Each has `source`, `lat_range`, and one of:
  - `file` — one equirectangular raster (PDS3 `.IMG` or greyscale TIFF),
  - `grid` — rows of adjacent files of one size, north to south, each row west to east,
  - `file` with `projection: polar_stereographic` — a PDS3 image of one cap,
  - `quads` — a regular grid of square files, each named by its south-west corner: `step_deg`, a `file` name pattern, and optionally an `archive` URL pattern for a zip that holds the file. `{lon}` and `{lat}` are the corner in whole degrees, padded with zeros, with a minus sign for west and south.

  `dir` is a directory below the source directory of the entry that holds the files. `gamma` is the display curve of integer samples that are stretched for viewing, such as 2.2; the builder removes it. `lon_at_left_deg` and `west_positive` state the alignment of the layer, as on an entry.
- `patches` — list of patches (colour maps and height maps). Each has an `id`, a display `name`, credit fields, and `files`: a list of greyscale rasters in the equirectangular projection (GeoTIFF, compressed or not, or PDS3 image with an attached label), each with `file` and optionally `dir`, `download_url`, `gamma`, `shift_m` and `fill_zeros`. A patch whose files are GeoTIFFs in the polar stereographic projection is a patch of the cap of their pole. All the files of one patch are on the map, or all on one cap. A later file goes over an earlier one, so mosaics that overlap belong in one patch, and so do mosaics that touch the same tile at the level after the finest level of the pyramid. `sharpen_sigma` is the scale below which the files give all the detail, in pixels of the finest level of the pyramid (default 16). `tiles_max_level` limits the finest level of the patch. A change to a patch does not rebuild the pyramid, and the tiles of the patch stay until the new ones are complete.

  A GeoTIFF must count metres from the equator and the central meridian, with its tiepoint at the first pixel, and its samples must be a grey scale with black at zero. A PDS3 image must count longitude east. In integer samples, zero means no data. In float samples, only the null value of the file means no data: a value at or below zero is ground in shadow. A polar stereographic GeoTIFF must have its pole at the origin of its plane, a scale at the pole (not a latitude of true scale), square pixels, and a central meridian that is a multiple of 90°. The builder refuses a file that does not obey these rules, and builds the other patches.

  `shift_m` moves a file `[north, east]` on the ground, in metres; a polar stereographic file moves by the shift at its middle. Use it when the file puts the ground away from where the maps of the pyramid have it. The shift is part of the `version` of the patch.

  `fill_zeros: true` is for a file with integer samples that stores zero for the ground it does not show, and also for some of the ground it shows: its deepest shadows, and the seams between its detectors. Inside the outline of the image, zeros in a region of zeros at least 9 pixels wide, or within 4 pixels of such a region, are shadow and read as one, the darkest step of ground. Narrower zeros are a seam. They and the ground within 2 pixels of them, into which resampling has mixed the zeros, read as a mean of the other ground within 8 pixels, weighted by a Gaussian of 8/3 pixels. The outline runs along blocks of 16 pixels: a block of zeros only that the edge of the file reaches through such blocks is outside, and a zero in a block that touches one of them stays no data. The key is part of the `version` of the patch.

  The files of a patch of a height map are terrain models, in the same projection and file formats. Each can have `height_unit`, `height_scale`, `height_offset` and `height_nodata`, with the same meaning as on the entry. The default is the value of the entry, then the value that the file states, and metres for the unit. A file with integer samples must have a value for no data. `gamma` does not apply. Some terrain models fill their gaps with a coarser model, enlarged to square blocks of one height. Each block edge is then a step in the ground, and where the two models meet they can stand apart by metres. `fill_block` gives the side of these blocks in pixels, with the blocks aligned to the first pixel of the file. A pixel that has the height of a neighbour in its row and of a neighbour in its column is part of the fill, and so are the pixels that touch it with the same height. The builder reads the fill as the smooth surface through the means of the blocks. At each border with the measured model, it compares the fill with a plane through the measured pixels around it, so that the slope of the ground is not part of the offset. It smooths that offset along the border over 5 blocks, and moves the fill by it. The move becomes less with distance and is zero 15 blocks from the border. Within one block of the fill, a measured pixel is a mix of the smooth surface and its own height, by its distance from the fill: the relief of the measured model, cut at the border, would otherwise be a step. Further in, the measured pixels keep their heights.
- `download_url` — direct link to a file, on an entry, an inset, a brightness layer or a file of a patch. A `grid` uses `download_dir`, the URL of the directory that holds its files, and `quads` use `archive`. `space-map-download --sources texture_files` fetches the linked files, four at a time, and can resume a partial download. A link to a JPEG 2000 image (`.jp2`) for a `file` that is a `.tif` is converted once on download to a tiled GeoTIFF with deflate compression, with the GeoTIFF tags of the image's GeoJP2 box. The builder cannot read a part of a JPEG 2000 image.
