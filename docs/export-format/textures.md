# Textures

Generated during ingest (not export) and written directly to the export directory. An object's `map_texture_available` flag in its global JSON signals whether a texture exists.

**Path:** `textures/{id}/{tier}.webp` (single-frame, default) or `textures/{id}/{tier}_{NN}.webp` (monthly).

| Tier   | Max dimension | Size target | Quality                              | Condition        |
|--------|---------------|-------------|--------------------------------------|------------------|
| low    | 2048 px       | 300 KiB     | lossy 80                             | always generated |
| medium | 8192 px       | 2 MiB       | lossy 80                             | source > 2048 px |
| high   | 16383 px      | 6 MiB       | lossy 80 or lossless if small enough | source > 8192 px |

16,383 px is the WebP hard limit per dimension.

The size is a target, not a hard limit. Some textures go over it.

A body id can be an exoplanet's page id, `x-{host}-b-{number}` ([object-ids.md](object-ids.md)): it has no Object row, so its blocks reach the client through its planet record in the extrasolar export ([extrasolar.md](extrasolar.md), Planets) and its object entry ([objects.md](objects.md)), not through `systems/{bary}.json`. A static cloud bundle (`frames: ["static"]`) takes `artist_impression` from its source sidecar, the other layers from the manifests.

Each layer also has a tile pyramid, which holds the layer at the full detail of its source. The tiers are the fallback when the tile host is not available. See [tiles.md](tiles.md).

## Texture type

The `type` field in the metadata (and mirrored to `systems/{bary}.json` / `credits.json`) discriminates how the renderer should consume the export bundle:

- **`cylindrical`** — single equirectangular frame; one `{tier}.webp` per tier.
- **`cylindrical_monthly`** — seasonal cycle. The frames divide the year into equal parts from January (4 frames: one a quarter, frame `01` January to March). Files are suffixed with the 1-based frame (`{tier}_{NN}.webp`, `NN` = `01`..`frames`); the metadata's `exports` map is nested `{frame: {tier: rec}}`. Earth ships under this type; the renderer picks the frame by calendar month of the simulation date.
- **`clouds_overlay`** — multi-frame cloud-cover overlay, ingested as a separate bundle from the surface texture and refreshed from a real-time source (Earth's case: EUMETSAT-derived snapshot, 3h cadence). Every snapshot the downloader has on disk is exported; files carry a sortable `YYYYMMDDHH` frame suffix (`{tier}_{frame}.webp`). The bundle lives at `textures/{host_id}_clouds/` so it can be served and credited independently; the renderer composites it on top of the surface texture and picks a frame by simulation time. The `_clouds` directory-name suffix is the export-tree convention — in the systems/credits/object payloads the bundle is exposed under its own `clouds` key on the host body (`naif-399`), keyed by host id rather than the suffixed export id.
- **`cylindrical_specular`** — single-frame specular/roughness mask for the host body, derived from a land/water source (Earth's case: OpenStreetMap coastlines, GSHHG shorelines and the Copernicus Water Bodies, rasterised to the fraction of each texel under water, land=0 / open water=255, and averaged over the four quarters of the colour tiles; it has no ice, which only the alpha of the colour tiles clears, see [tiles](tiles.md#alpha)). Ships as a sibling bundle at `textures/{host_id}_specular/{tier}.webp` so it can be served and credited independently from the surface texture; the renderer routes it into whichever material slot (roughness, specular intensity) it sees fit. In the systems payload it surfaces as a `specular` key on the host body, keyed by host id.
- **`cylindrical_night_lights`** — single-frame emissive map (Earth's case: NASA Black Marble). Ships as a sibling bundle at `textures/{host_id}_night/{tier}.webp`, exposed under a `night` key on the host body. The renderer draws it on the unlit side only.
- **`cylindrical_glow`** — single-frame emissive map that glows on the lit and the unlit side, at full intensity (the lava of an artist's impression of an exoplanet). Same shape as `_night`: a sibling bundle at `textures/{host_id}_glow/{tier}.webp`, exposed under a `glow` key on the host body.
- **`cylindrical_displacement`** — single-frame height map for the host body, derived from a topography source (the Moon's case: LRO LOLA, signed half-metres relative to a 1737.4 km reference sphere). The source elevation is stretched to an 8-bit grayscale tile, with alpha 0 where the source has no height (`null_km`); the km that pixel 0 and 255 reconstruct to are recorded as `displacement_bias_km` / `displacement_scale_km` so the renderer can drive `material.displacementMap` at true physical scale. Ships as a sibling bundle at `textures/{host_id}_displacement/{tier}.webp`, exposed under a `displacement` key on the host body, keyed by host id.

## Instrument layers

A layer is a map that the reader chooses in place of the default one, such as a map of the elevation or of the heat at night. It is never the default map and never in `alternates`. `layers`, beside `texture` and `alternates` in `systems/{bary}.json` and the object bundle, lists the layers of a body. There are two sorts:

- **A map of its own.** A `cylindrical` manifest entry with a `layer` block and a `variant` makes one. It has a bundle at `textures/<body>_layer-<variant>/` and a tile pyramid unless its entry has `tiles: false` (the tiers then hold its full detail). Its entry in `layers` has the shape of an entry of `alternates`. The ingest deletes the bundle of a layer or of an alternate when no manifest entry makes it.
- **A relief.** It is the height map of the body, which the renderer colours with `scale`. A `cylindrical_displacement` manifest entry with a `layer` block makes one. It adds no file: its entry in `layers` has `from: "displacement"` and no `tiers` or `tiles`, and the heights are those of the body's `displacement` block. Its `id` is that of the height map. Its credit is that of the height map's tiers, and its `observers` are those of the pyramid where it names some. A renderer that draws the pyramid must credit `displacement.tiles` too.

The entries of `alternates` and `layers`:

```typescript
interface SurfaceMap {                 // an entry of `alternates`
  id: string;                          // bundle id: /v1/textures/{id}/{tier}.webp
  tiers: string[];                     // "low" | "medium" | "high"
  source: string;
  organisation: string;
  type: string;
  license?: string;
  distribution?: "non-commercial" | "site-only";
  artist_impression?: true;
  attribution?: string;
  description?: string;
  frames?: number;                     // only on `cylindrical_monthly`
  tiles?: TilesBlock;                  // see tiles.md
  observers?: Observer[];              // see Observers
  fallback_only?: true;                // stands in for `texture` where that may not be served, never a choice
}
interface LayerMap extends SurfaceMap { map_type: string; kind: string; name: string; scale?: LayerScale }
interface ReliefLayer extends Omit<SurfaceMap, "tiers" | "tiles"> {
  from: "displacement";
  map_type: "elevation";
  kind: "relief";
  name: string;
  scale: LayerScale;
  datum?: { equatorial_radius_km: number; polar_radius_km: number };
}
type Layer = LayerMap | ReliefLayer;
```

The keys of a layer:

- `map_type` — what the map shows, the same word on every world: `hydrogen` on Mars, Ceres and Vesta. A body has at most one layer of a type. It is the `variant` of the manifest entry, and `elevation` for a relief. The SDK takes it to choose a map. `type` is the projection, as on every map.
- `kind` — `visible`, `ultraviolet`, `infrared`, `radar`, `composition`, `relief` (the second sort, always), `fields` (gravity, magnetism, emissivity), `geology` (a geologic map, whose colours are units of ground and not values, or the age of the sea floor) or `historical` (an old map that better ones replaced, shown for its history, such as a chart; it can have no `observers`). The menu groups the maps by it.
- `name` — a slug such as `elevation`. The frontend has a translated label and a hint for each, so two worlds can have two names for one `map_type` (`hydrogen` and `hydrogen-ceres`).
- `datum` — on a relief whose `displacement` block has `absolute_radius: true`, and no other: the ellipsoid that the heights are measured from. The renderer subtracts its radius `a / sqrt(1 + (a²/c² − 1) · sin²(lat))` from each texel, `lat` being the planetocentric latitude, which is that of the rows. Ceres has the mean ellipsoid of its terrain, 482.1 by 445.9 km.
- `scale` — what the colours mean, for a legend. A relief always has one, and its values are in km from the zero of the height map, the reference surface of the source, or from its `datum`. On another layer it is absent where the source does not document it. One of three shapes:

```typescript
type LayerScale =
  | { unit?: string;                     // key of the frontend's `unit_symbol_*` messages, "kilometre" or "parts_per_million"; absent for a pure number
      log?: true;                        // the ramp goes by the logarithm of the value; never on a relief
      stops: Array<[number, string]> }   // value and "#rrggbb", ascending; the ramp is linear in sRGB between two stops, and flat past the ends
  | { ends: [string, string];            // slugs of the labels at the two ends, for a ramp with no numbers
      colours: string[] }               // "#rrggbb", evenly spaced from the first end to the second
  | { classes: Array<{ colour: string;   // "#rrggbb"
                       label: string }> };   // name of a unit in the source, English text to show as it is
```

The `stops` are colour-blind safe ramps with even steps of lightness, and no rainbow: viridis (thorium, the ices of Pluto and Charon, emissivity, hydrogen, crustal thickness, iron, titanium, plagioclase, optical maturity) and magma (rock abundance, thermal inertia, Hubble's maps of the giant planets, the strength of the magnetic fields of the Moon and of Earth's core, the age of Earth's sea floor) from matplotlib, a dark-to-amber ramp of our own for the Moon's radar map, and from Fabio Crameri's scientific colour maps vik for gravity, Mars's magnetic field and Earth's magnetic anomaly, which go both ways from 0, batlow for the elevation of every world but Earth, and the land half of oleron with one dark blue for the sea for Earth. The values of the stops follow the spread of each map, so they are not even. A `log` scale is for values that spread over several powers of ten: `10` is halfway between the stops `1` and `100`, on the map and on a legend.

A source of measured values has `colour_from_scale: true` in its manifest entry. The ingest brings a very large or small raster near the size of the tiers, colours its pixels with the `scale`, then makes the tiers. A picture that is stretched and has no unit takes the `ends` and `colours`, spread over its 256 levels, or between the two values that `values.ends` names: Mars's hydrogen map counts neutrons, and fewer of them is the end with more hydrogen. The legend is exact on the widest tier; a smaller one averages colours, not values. A map of values can have a tile pyramid if its file is plain samples: a `sample` with its `shape`, or an uncompressed GeoTIFF. Each level of the pyramid averages values and then colours them, and where a part of a pixel has no value, that part is grey. The other forms of `values`, and entries with `max`, `corners`, `blank_lats`, `grid`, `masks` or `reduced`, need `tiles: false`. A gap in a map of values is grey (`#484848`), however narrow: nothing fills it. `dead_columns` names the columns of such a source that hold wrong values, up to 8 side by side, and they take the values beside them: Mars's Bouguer gravity has some. `values.max` is the highest value to trust: the ones above it have no value. `values.blank_lats` names the bands of latitude inside the map that nothing saw, which are grey too: the rings hide a strip of Saturn from Hubble. A source in several files names them in its `grid`, as the Moon's titanium map does.

The Moon's detailed iron, plagioclase and optical maturity come from files of 38 GB each, for maps of a few megabytes. `reduced` tells the downloader to fetch one row of every `step`, average as many columns, and keep the small TIFF. The files mark their gaps with an ordinary number (`nodata`) and have spoilt strips beside them, with values that the Moon cannot have (outside `valid`). Both are left out before the average, with the pixels beside them. No file alone shows all the spoilt ground, so `masks` names the files whose gaps a map takes over.

Mars's magnetic field has no raster: its source is a list of spherical harmonic coefficients. `values.harmonics` gives the radius of the model's sphere and the altitude over it, and the ingest draws the radial field there, positive outwards. The Moon's has `strength: true`: the strength of the whole field, at the ground. Venus's gravity is also a list of coefficients: `values.gravity` gives the highest degree to draw, 70, above which the errors of the model are larger than its signal. The ingest draws the free-air anomaly in Gal, on the sphere of the model, with the pull of a planet's bulge left in. Earth's gravity has `ellipsoid: GRS80`: the anomaly is on that ellipsoid and against its pull.

Earth has two magnetic maps. The magnetic anomaly is the part of the field that comes from the rock of the crust, a raster of measurements. The field of the core is the International Geomagnetic Reference Field: `values.harmonics.epoch` is the year to draw, 2025. A new generation of the model comes every five years. Then the epoch, the file and the texts that name the year change together.

Earth's crustal thickness is in a netCDF file with a dataset for each layer of the crust. `values.sum_of` names the ones to add up: the sediments and the crystalline crust, without ice and water.

Charon's water ice has no map at its source, only cubes of infrared images. `values.band_depth` gives the wavelengths of the absorption and of the light beside it, and the ingest draws the share of light that is missing. The `grid` has a row for each scan: its cube, its wavelengths and its geometry. The scans are blurred to the size of a detector pixel of the coarser one, and averaged by their noise. Ground more than 75° from under the Sun or from under the spacecraft is grey, as is the side that New Horizons did not see. The scale has the ends weaker and stronger and no numbers: ice covers all of Charon, and the number is not an amount of it.

Bennu's thermal inertia is a table with a value for each facet of a shape model. `values.facets` names its column, and each cell of the map takes the facet nearest to it.

A map that stops short of the poles has a `lat_range` in its manifest entry. The ground outside it is the same grey (`#484848`), in the tiers and in the tiles. So is the ground where no band of a picture is over the `nodata` level of its entry: 0 on Mars's infrared maps. The gaps of the two colour ratio maps are not evenly black: the Moon's has 18, where its darkest ground has a band at 114, and Vesta's has 60, half the level of its darkest ground, as the edges of its gaps are blurred.

A scanned chart is drawn on the equirectangular grid by the ingest, from values in its manifest entry: the `crop` box of the map on the scan, its `projection` (`mercator`, `orthographic`, `stereographic` about a pole, or none for equirectangular), its `lat_range` and `lon_range`, or the `centre` of a round map, and how far it is `turn`ed clockwise. `reach` cuts an orthographic map before its limb. Other `sheets` fill the ground that the first one leaves blank. With `match_tones` they take the contrast and the colours of the first one, measured where the sheets overlap, as each sheet has paper and inks of its own. What no sheet shows is the same grey, and so are the `blank_columns` of a sheet, which hold no map: Vesta's colour ratio is a sheet with a seam and a border. The lines and names of a chart stay in the picture, upside down where the chart had south at the top. The meridians of a polar sheet get very wide near its pole. The drawn map is kept in `space-map-cache/charts/`, and the tiers and the tiles are both made from it.

A geologic map comes from the zip of its publication: its manifest entry has a `units` block with the `member` of the zip. A picture is taken as it is. A shapefile is drawn with the `colours` that the publication gives its units, and ground with no unit is the same grey, also in the thin gaps between two outlines. The `classes` are all the units with ground on the map, largest first (14 on Io to 49 on the Moon), in the colours of the publication. Two units can share a colour, and each has its class. Ground that the publication left unmapped, or that no outline covers, is grey and has no class.

The heights of some bodies have gaps, which `null_km` on the `displacement` block announces. The scale says nothing about that ground: a renderer gives it no colour and no shading of its own. See *Displacement* below. On Earth the sea is at 0 m, but an 8-bit tier puts it up to 30 m lower, so the blue of the sea reaches down to -30 m and covers low land too.

```json
"layers": [{
  "id": "naif-499_displacement",
  "from": "displacement",
  "map_type": "elevation",
  "kind": "relief",
  "name": "elevation",
  "scale": { "unit": "kilometre", "stops": [[-8, "#011959"], [-5, "#114360"], "…", [21, "#faccfa"]] },
  "source": "https://astrogeology.usgs.gov/search/map/mars_mgs_mola_mex_hrsc_blended_dem_global_200m",
  "organisation": "USGS",
  "type": "cylindrical_displacement",
  "license": "Public domain",
  "observers": [{ "id": "probe-80715776", "instrument": "MOLA" }, { "id": "probe-93536256", "instrument": "HRSC" }]
}]
```

## Maps for flat maps only

`texture.flat_only: true` marks a map that only a flat map draws. The shape model of the body shows the ground better than the picture does, so a globe or a model that draws it looks worse (Ryugu, Eros). `map_texture_available` is true for such a body, and its entry in a lineup has `texture: false`.

## Observers

`texture` and each entry of `alternates` and `layers` have `observers`, absent where the source names no spacecraft:

```typescript
type Observer = ({ id: string } | { group: string }) & {
  instrument?: string;  // "MOLA"
  partial?: true;       // one input among others
};
```

`id` is an object id (`probe-80715776`). `group` is the slug of a constellation, where the source does not say which members (`const-goes`). They are those of the tile pyramid where it names some, as it can have a sharper source than the tiers, else those of the tiers.

## Index of the maps (`surface-maps.json`)

The served bodies that have more than one map to choose from, so that a menu can list them without the system files. An alternate with `fallback_only: true` in its manifest entry is not listed: it adds nothing over the default map, and only draws where that one may not be served. Not gzipped. It has no credits: those are in the blocks.

```typescript
type SurfaceMaps = Record<string /* body id */, Array<{
  id: string;                                // bundle id; a relief has that of the height map
  role: "default" | "alternate" | "layer";   // in this order; one default
  map_type?: string;                         // on a layer, as in `layers`
  kind?: string;                             // on a layer, as in `layers`
  name?: string;                             // on a layer, as in `layers`
  observers?: Observer[];
  distribution?: "non-commercial" | "site-only";
  artist_impression?: true;
}>>;
```

`space-map-export --only systems` rewrites it.

## Texture metadata (`textures/{id}/metadata.json`)

Single-frame (`type: cylindrical`):

```json
{
  "id": "naif-499",
  "source": "https://example.com/mars.tif",
  "organisation": "NASA",
  "attribution": "NASA/JPL-Caltech/MSSS. …",
  "description": "Mars surface map",
  "type": "cylindrical",
  "source_file": "mars_color.tif",
  "source_dimensions": [8192, 4096],
  "processed_at": "2025-01-01T00:00:00+00:00",
  "exports": {
    "low":    { "file": "low.webp",    "width": 2048, "height": 1024, "size_bytes": 290000, "lossless": false },
    "medium": { "file": "medium.webp", "width": 8192, "height": 4096, "size_bytes": 1800000, "lossless": false }
  }
}
```

Monthly (`type: cylindrical_monthly`):

```json
{
  "id": "naif-399",
  "source": "https://dataspace.copernicus.eu/",
  "organisation": "Copernicus",
  "license": "Copernicus Sentinel data legal notice, free and open",
  "attribution": "Contains modified Copernicus Sentinel data 2025–2026 (Sentinel-2 quarterly mosaics); …",
  "type": "cylindrical_monthly",
  "frames": 4,
  "source_file": "earth-quarterly/{frame:02d}.tif",
  "source_dimensions": [32768, 16384],
  "processed_at": "2026-12-17T00:00:00+00:00",
  "exports": {
    "01": {
      "low":    { "file": "low_01.webp",    "width": 2048,  "height": 1024, "size_bytes": 124000, "lossless": false },
      "medium": { "file": "medium_01.webp", "width": 8192,  "height": 4096, "size_bytes": 1490000, "lossless": false },
      "high":   { "file": "high_01.webp",   "width": 16383, "height": 8191, "size_bytes": 5510000, "lossless": false }
    },
    "02": { "...": "..." }
  }
}
```

- `source` — the page URL the texture was obtained from.
- `organisation` — short canonical label used for deduplicated UI attribution (e.g. `"NASA"`, `"USGS"`, `"ESA/DLR/FU Berlin"`, `"The Planetary Society"`, `"Björn Jónsson"`).
- `attribution` — optional long-form credit string. Populated from the texture manifests in `data/src/space_map_data/constants/manifests/textures/` where provided; for NASA/USGS-hosted textures this is expected to be auto-filled from the source page at ingest time. Omitted entirely when unavailable.
- `distribution` — who may serve the map, omitted for the common case of one anyone may. `"non-commercial"` is a licence that forbids commercial reuse, which an embed opts into; `"site-only"` is cleared for spacemap.co alone and no embed may ask for it. Mirrored into the `systems/{bary}.json` texture block, where the renderer reads it before requesting a tier. Attribution does not depend on it — every map is credited, whether or not its licence compels it.
- `artist_impression` — `true` on a map that an artist made, not one made from images of the body; omitted otherwise. Set on every layer of such a body (surface, alternates, clouds, glow, specular) and carried into each block that restates the bundle: the `systems/{bary}.json` and object-bundle blocks, the `tiles` block, the extrasolar planet records and `credits.json`. The site shows a notice with the map, and `about-data.json` leaves the body out of its mapped worlds. Today only exoplanets carry it. An extrasolar body has at most one such surface map, so it has no artist's impression in `alternates`.
- `alternates` — in `systems/{bary}.json` and the object bundle, beside `texture`: the maps ranked below the best one, best first. Each carries its own `id` and `tiers` because it is a separate bundle at `textures/<body>_alt-<variant>/`, plus the same credit fields. A viewer that may not serve the best map walks this list instead of drawing an untextured sphere, and credits whichever one it drew. Absent for the bodies with only one map, which is most of them.
- `layer` — on an instrument layer only: its `kind`, `name` and optional `scale`. See [Instrument layers](#instrument-layers).
- `observers` — the spacecraft whose observations the map is made from, as the manifest names them (`role: partial` is `partial: true` in the served blocks). See [Observers](#observers).
- `drawing` — digest of the manifest values that the tiers are drawn with, besides the file and the alignment: the scale of a map of values, the units of a geologic map, how a chart is placed, `lat_range` and the like. It also covers the version of the code that draws them. The ingest makes the tiers again when it no longer matches the manifest. `null` for a picture that is taken as it is. Not in the served blocks.
- `frames` — only on `cylindrical_monthly`; the number of frames, a divisor of 12 (4 for Earth). Mirrored into the `systems/{bary}.json` texture block.

Cloud overlay (`type: clouds_overlay`): one bundle per host body covering every snapshot the downloader has on disk. The `id` carries the `_clouds` suffix and the frontend composes URLs as `/v1/textures/{clouds.id}/{tier}_{frame}.webp`. Per-frame `size_bytes` / `source_file` / `exports` records are intentionally omitted — the snapshot count grows over time (one per ~3 h) and the tier set is identical across frames, so a flat `tiers` + `frames` pair is the useful summary. No tier is wider than 8192 px. The [tiles](tiles.md) hold the rest of the detail, and their block is in `tiles`.

A tier of the `_clouds` bundle is white, with the opacity in the alpha. Earth's snapshots also come as a second set, the stacked set, in the sibling bundle `naif-399_cloudstack`. The `stack` block of the clouds block describes it: its own `id`, `tiers`, `frames` and `tiles`, `height_km`, and `model`. The credit and `coverage` are the bundle's. Its `frames` are the bundle's frames that have a height, so a subset: a height lands hours to months after its mask, and some slots never get one. A frame outside `stack.frames` draws from the older set; it gets its stacked files on the first ingest after its height lands. The stacked folder has no `metadata.json`: the `_clouds` bundle's describes both sets, with the stacked set's under `stack`.

| Set | Files | Read by |
| --- | --- | --- |
| Older | `textures/naif-399_clouds/{tier}_{frame}.webp`, `tiles/naif-399_clouds/…` | Readers deployed before the stacked set: the published SDKs, and sessions of the site opened before its deploy. Nothing else reads them; they are written for these readers only. |
| Stacked | `textures/naif-399_cloudstack/{tier}_{frame}.webp` and `model_{frame}.webp`, `tiles/naif-399_cloudstack/…` | The site's frontend, wherever the clouds block has `stack`. It reads the older set of an export without one. |

A tier of the stacked set has the layout of a stacked cloud tile (see *Clouds* in [tiles.md](tiles.md)): grey, the opacity on top, a gutter of 32 rows, and the height of the cloud tops above sea level below, `km = height_km · value / 255`. Its width is the tier's size and its height is that width plus 32. The 8192 tier is 8192 by 8224.

A slot of the stacked set can also have a picture of the cloud layers of a weather model: `model_{frame}.webp`, with `frame` the slot's id. The slots of the last day come from DWD ICON, every 3 hours; older slots, every 6 hours, from a public copy of the ICON files where it has the run, else from NOAA GFS. Some of these ICON pictures have the winds of GFS, as the copy lacks ICON's. Both give the same fields, in the same units. The `model` block of `stack` tells which slots have one: `frames` lists each of them, and `coverage` holds the `[first, last]` slot of each run of slots with a picture, 3 hours apart. A slot that repeats the satellite frame before it still has its own model picture, so `model.frames` can hold slots that `frames` leaves out. A slot without a model picture is normal: DWD keeps a run for a day only, GFS has no picture between its 6-hourly runs, and a slot without a height has none. A stacked set without `model` has no such pictures. The satellite gives where the cloud is and its top. The model gives what the satellite cannot see: the base, the layers below the top, and the type. ICON has a grid of 13 km and GFS of 0.25°, so the model's cloud is not where the satellite's is. Each field except `ceiling` and the wind thus describes the nearest cloud of the model: it is the model's value where the model has cloud, and a smooth fill from the cloud around elsewhere. The metadata's `organisation` and `attribution` are the satellite's. The export adds the credit of the models of the exported pictures to the clouds block: the build-only `stack.model_digests` records the models each picture is made of.

The picture is grey, lossless WebP, 2048 wide: about 8 MB. It has the fields of `fields`, in that order, each `H = 1024` rows from 90° N to 90° S and from 180° W to 180° E. Field `i` has the rows `i · (H + 32)` to `i · (H + 32) + H − 1`. Between two fields are 32 rows, the gutter of the tiles. Sample a field as a half of a tile: texel row `y = i · (H + 32) + v · H`, clamped to half a texel inside the field. The picture is 2048 by 12640.

| Field | Content | Value |
| --- | --- | --- |
| `base` | Base of the lowest cloud. | km above sea level, `height_km · value / 255` |
| `lower_top` | Top of the lowest layer. Cloudy model layers with gaps under 0.5 km are one layer. | km, as `base` |
| `upper_base` | Base of the next cloud above the lowest layer. Equal to `lower_top` where there is one layer. | km, as `base` |
| `ceiling` | The highest top of the model's cloud in a box of about 50 km around the texel (more towards the poles, and not across a pole), plus 0.5 km. `height_km` where the model has no cloud that near. | km, as `base` |
| `low`, `mid`, `high` | Cover of the model's layers: ground to 800 hPa, 800 to 400 hPa, above 400 hPa. | `value / 255` |
| `convective` | Share of the cloud around where the model's convection scheme is active: cumulus, not a flat deck. | `value / 255` |
| `u700`, `v700`, `u300`, `v300` | Wind to the east and to the north at 700 hPa (about 3 km) and 300 hPa (about 9 km). Value 127 is no wind. | m/s, `wind_ms · (value − 127) / 127` |

The heights obey these rules in every texel, exactly. "Top" is the smaller of the satellite's height (lowest over the texel of the height map) and `ceiling`.

- `base` is never under the model's ground, and at least 4 values (0.31 km) under the top. Where both cannot hold, because the satellite's top is under the ground, the ground wins.
- `base ≤ lower_top ≤ upper_base ≤ ceiling`, and `ceiling ≥ base` + 4 values. Where the top is above `base`, `lower_top` and `upper_base` are at most the top.
- `upper_base − lower_top` is 0 for one layer, else at least 7 values (0.55 km).

A renderer takes the top as `clamp(satellite height, base + 4 values, ceiling)`. The infrared puts low cloud in cold air kilometres too high, and the ceiling brings it down where the model has no higher cloud near. The lowest layer reaches from `base` to the smaller of `lower_top` and the top. More cloud reaches from `upper_base` to the top. For one layer the two meet, and the cloud reaches from `base` to the top. With filtering, a gap under 0.5 km is the edge of a region of two layers: the renderer opens it down from the top as it grows from 0 to 0.5 km. A layer of the model is cloudy at a cover of 20 % or more.

```json
{
  "id": "naif-399_clouds",
  "source": "https://view.eumetsat.int/",
  "organisation": "EUMETSAT, NOAA",
  "attribution": "Contains modified EUMETSAT data. Polar clouds: NOAA JPSS VIIRS Enterprise cloud products. Sea ice: Spreen, Kaleschke and Heygster 2008, University of Bremen, CC BY 4.0",
  "description": "Near-real-time cloud-cover overlay (3-hour cadence), from geostationary infrared and, over the poles, VIIRS passes.",
  "type": "clouds_overlay",
  "tiers": ["low", "medium"],
  "frames": ["2026050100", "2026050103", "2026050106", "..."],
  "stack": {
    "id": "naif-399_cloudstack",
    "tiers": ["low", "medium"],
    "frames": ["2026050100", "2026050103", "2026050106", "..."],
    "height_km": 20.0,
    "model": {
      "frames": ["2026050100", "2026050103", "2026050106"],
      "coverage": [["2026050100", "2026050106"]],
      "fields": ["base", "lower_top", "upper_base", "ceiling", "low", "mid", "high", "convective", "u700", "v700", "u300", "v300"],
      "height_km": 20.0,
      "wind_ms": 100.0
    }
  },
  "processed_at": "2026-05-11T00:00:00+00:00"
}
```

Specular (`type: cylindrical_specular`): single-frame mask sibling to the surface texture. The `id` carries the `_specular` suffix and the frontend composes URLs as `/v1/textures/{specular.id}/{tier}.webp`. Layout matches the single-frame `cylindrical` shape; only the directory naming and the `specular` key in the systems payload distinguish it.

```json
{
  "id": "naif-399_specular",
  "source": "https://osmdata.openstreetmap.de/data/water-polygons.html",
  "organisation": "OpenStreetMap, Copernicus, GSHHG",
  "license": "ODbL 1.0, Copernicus data policy (free and open), LGPL 3",
  "attribution": "Coastline water polygons © OpenStreetMap contributors, available under the Open Database License. Inland water: contains modified Copernicus Land Monitoring Service information 2025–2026 (Water Bodies, global, monthly, 100 m, version 1; doi:10.2909/86c14646-c0b6-4b82-a82f-cbb23b331743). Estuaries and lagoons: GSHHG 2.3.7 shorelines, Wessel and Smith (1996), LGPL, where NOAA NCEI ETOPO 2022 shows low ground.",
  "credits": [
    { "organisation": "OpenStreetMap", "source": "https://osmdata.openstreetmap.de/data/water-polygons.html", "…": "…" },
    { "organisation": "Copernicus", "…": "…" },
    { "organisation": "GSHHG", "…": "…" }
  ],
  "description": "Water mask built from OpenStreetMap coastlines, the GSHHG shorelines that the Copernicus Water Bodies take their sea from, and the Water Bodies (the share of each quarter's months in which Sentinel-2 saw water, or all of it where it saw water in half the months from October 2025 to September 2026), averaged over the four quarters — bright over water, matte over land, with partial values where water covers part of a texel or part of the year.",
  "type": "cylindrical_specular",
  "source_file": "water-mask.png",
  "source_dimensions": [21600, 10800],
  "processed_at": "2026-05-12T00:00:00+00:00",
  "exports": {
    "low":    { "file": "low.webp",    "width": 2048,  "height": 1024, "size_bytes": 110000,  "lossless": false },
    "medium": { "file": "medium.webp", "width": 8192,  "height": 4096, "size_bytes": 1170000, "lossless": false },
    "high":   { "file": "high.webp",   "width": 16383, "height": 8191, "size_bytes": 3930000, "lossless": false }
  }
}
```

Displacement (`type: cylindrical_displacement`): single-frame height map sibling to the surface texture. The `id` carries the `_displacement` suffix and the frontend composes URLs as `/v1/textures/{displacement.id}/{tier}.webp`. Beyond the single-frame `cylindrical` shape it adds `displacement_bias_km` / `displacement_scale_km`, the km that texel 0 and 1 reconstruct to (`km = bias + scale · texel`), so the renderer scales `material.displacementMap` to true relief. `absolute_radius` marks grids whose value is radius-from-centre rather than elevation (e.g. the Vesta/Ceres DTMs); the renderer then subtracts the body's sphere radius and skips triaxial flattening so the DEM carries the whole shape.

`null_km` is present on a height map with ground that nobody measured (Io, Charon, Pluto, Venus, Enceladus and Ceres), and absent on the others. It is the km at which the globe stands there, on the same zero as the heights: 0, or the polar radius of the `datum` for Ceres, whose heights are radii. A tier of such a map has an alpha: 0 where there is no height, 255 where there is one, and nothing between. The grey under a clear pixel is that of `null_km`. A renderer must not shade that ground, nor colour it from the grey. The grey of a tier is lossy, so a texel beside a gap can be off by a few levels. A pixel of a tier has a height where at least half of it was measured, and the height is the mean of that part. No gap is filled, however narrow. The export copies `null_km` to the `displacement` block of the body.

```json
{
  "id": "naif-301_displacement",
  "source": "https://svs.gsfc.nasa.gov/4720/#media_group_322785",
  "organisation": "NASA",
  "attribution": "NASA's Scientific Visualization Studio. Elevation: Lunar Orbiter Laser Altimeter (LOLA), LRO. Reference sphere radius 1737.4 km.",
  "type": "cylindrical_displacement",
  "displacement_bias_km": -9.13,
  "displacement_scale_km": 19.9,
  "absolute_radius": false,
  "source_file": "ldem_64.tif",
  "source_dimensions": [23040, 11520],
  "processed_at": "2026-06-29T00:00:00+00:00",
  "exports": {
    "low":    { "file": "low.webp",    "width": 2048,  "height": 1024, "size_bytes": 110000,  "lossless": false },
    "medium": { "file": "medium.webp", "width": 8192,  "height": 4096, "size_bytes": 1170000, "lossless": false },
    "high":   { "file": "high.webp",   "width": 16383, "height": 8191, "size_bytes": 3930000, "lossless": false }
  }
}
```
