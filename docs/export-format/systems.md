# System files

These are the files of the solar system's planetary systems. The star systems, with their held stars and the orbits of their pairs, are the System table of the extrasolar export: see [extrasolar.md](extrasolar.md), "System (table 3)" and "Systems index".

## Systems global (`systems/global.json`)

A single tiny top-level file fetched once at app start, paired with the per-system files below. Holds context-independent lookups the frontend needs regardless of which system the user is viewing.

```json
{
  "gm": {
    "0": 1.32712440041e11,
    "10": 1.32712440041e11,
    "3": 4.0350323562548e5,
    "399": 3.98600435507e5,
    "5": 1.267127641e8
  },
  "nut_prec_angles": {
    "1": [174.791086, 4.092335, 349.582171, 8.184670],
    "3": [125.045, -0.0529921, 250.089, -0.1059842],
    "4": [190.72646643, 15917.10818695, 0, 21.4689247, 31834.27934054, 0],
    "5": [73.32, 91472.9, 24.62, 45137.2]
  },
  "nut_prec_phase_degree": {
    "4": 2
  }
}
```

- **`gm`** — gravitational parameters (km³/s²) per body NAIF id, sourced from SPICE PCK (`gm_de440.tpc`). Includes a synthesized SSB row (`"0"`) reusing the Sun's GM so chebyshev-only bodies that orbit SSB resolve correctly. Used by the chebyshev trail-buffer sizing path to estimate orbital periods via Kepler's third law (`n = √(GM/a³)`) for any parent NAIF id.
- **`nut_prec_angles`** — IAU nutation/precession angles per "owner" body, the planetary system barycenter. A body's owner is `naif_id // 100` if `naif_id ≥ 100`, else `naif_id`. Each angle is a polynomial in T with `degree + 1` coefficients (degrees, degrees/century, degrees/century²), flattened in angle order.
- **`nut_prec_phase_degree`** — the polynomial degree per owner, from the kernel's `BODY<owner>_MAX_PHASE_DEGREE`. An owner that is absent has degree 1. pck00011 sets 2 for Mars.

  Combined with each body's `nut_prec` coefficient arrays, with `k = degree + 1`:

  ```
  θ_i(T) = Σ_j angles[k·i + j] · T^j    (j = 0..degree, T = Julian centuries since J2000)
  α(T)  += Σ nut_prec.ra[i]  · sin(θ_i(T))
  δ(T)  += Σ nut_prec.dec[i] · cos(θ_i(T))
  W(d)  += Σ nut_prec.pm[i]  · sin(θ_i(T))
  ```

## System metadata (`systems/{barycenter_id}.json`)

Generated during export (not ingest). One file per planetary system, keyed by barycenter ID (e.g. `naif-3` for Earth-Moon, `naif-5` for Jupiter). Per-body entries carry available texture tiers, texture attribution, orientation (pole/spin polynomial, tagged with the `source` that published it — see `objects.md`), nutation/precession coefficients, and triaxial radii when known: the size that the body's panel shows, from the same sources (`objects.md`, `radii`), not a placeholder kernel's where a paper measured the body. They also carry `color`, `geometric_albedo` and `lunar_weight_scale` as the body's global object does (a small body's from its `sbdb` block) (`objects.md`, "Surface colour"), so that a body out of focus has its measured albedo and the law of its ground.

```json
{
  "naif-399": {
    "tiers": ["high", "low", "medium"],
    "texture": {
      "source": "https://dataspace.copernicus.eu/",
      "organisation": "Copernicus",
      "type": "cylindrical_monthly",
      "frames": 4
    },
    "clouds": {
      "id": "naif-399_clouds",
      "tiers": ["low", "medium"],
      "frames": ["2026050100", "2026050103", "..."],
      "source": "https://view.eumetsat.int/",
      "organisation": "EUMETSAT, NOAA, University of Bremen, DWD",
      "credits": [{ "organisation": "EUMETSAT", "source": "https://view.eumetsat.int/", "license": "CC BY 4.0", "attribution": "…" }, …],
      "type": "clouds_overlay",
      "attribution": "Contains modified EUMETSAT data. Polar clouds: NOAA JPSS VIIRS Enterprise cloud products. Sea ice: Spreen, Kaleschke and Heygster 2008, University of Bremen, CC BY 4.0. Cloud layers: modified from Deutscher Wetterdienst ICON, CC BY 4.0. Cloud layers: modified from NOAA GFS",
      "tiles": {
        "id": "naif-399_clouds",
        "tile_size": 1024,
        "max_level": 3,
        "version": "d1cbffbc4b",
        "since": "2026050100",
        "patches": [{ "id": "north", "cap": "north", "max_level": 4, "…": "…" }, "…"],
        "…": "…"
      },
      "stack": {
        "id": "naif-399_cloudstack",
        "tiers": ["low", "medium"],
        "frames": ["2026050100", "2026050103", "..."],
        "height_km": 20.0,
        "model": { "frames": ["2026050100", "..."], "…": "…" },
        "tiles": { "id": "naif-399_cloudstack", "version": "d7434cf634", "…": "…" }
      }
    },
    "specular": {
      "id": "naif-399_specular",
      "tiers": ["low", "medium", "high"],
      "source": "https://osmdata.openstreetmap.de/data/water-polygons.html",
      "organisation": "OpenStreetMap, Copernicus, GSHHG",
      "type": "cylindrical_specular",
      "license": "ODbL 1.0, Copernicus data policy (free and open), LGPL 3",
      "attribution": "Coastline water polygons © OpenStreetMap contributors, available under the Open Database License. Inland water: contains modified Copernicus Land Monitoring Service information 2025–2026 (Water Bodies, global, monthly, 100 m, version 1; doi:10.2909/86c14646-c0b6-4b82-a82f-cbb23b331743). Estuaries and lagoons: GSHHG 2.3.7 shorelines, Wessel and Smith (1996), LGPL, where NOAA NCEI ETOPO 2022 shows low ground.",
      "credits": [
        { "organisation": "OpenStreetMap", "source": "https://osmdata.openstreetmap.de/data/water-polygons.html", "…": "…" },
        { "organisation": "Copernicus", "…": "…" },
        { "organisation": "GSHHG", "…": "…" }
      ]
    },
    "orientation": {
      "pole_ra_0": 0.0, "pole_ra_1": -0.641,
      "pole_dec_0": 90.0, "pole_dec_1": -0.557,
      "w0": 190.147, "w1": 360.9856235, "w2": 0.0,
      "source": "pck"
    },
    "nut_prec": { "ra": [], "dec": [], "pm": [] },
    "radii": { "a": 6378.1366, "b": 6378.1366, "c": 6356.7519 }
  },
  "naif-301": {
    "tiers": ["low"],
    "color": "#6f5e54",
    "geometric_albedo": 0.12,
    "texture": { "source": "…", "organisation": "NASA", "type": "cylindrical" },
    "displacement": {
      "id": "naif-301_displacement",
      "tiers": ["low", "medium", "high"],
      "scale_km": 19.9,
      "bias_km": -9.13,
      "absolute_radius": false,
      "source": "https://svs.gsfc.nasa.gov/4720/",
      "organisation": "NASA",
      "type": "cylindrical_displacement",
      "attribution": "NASA's Scientific Visualization Studio. Elevation: Lunar Orbiter Laser Altimeter (LOLA), LRO.",
      "tiles": {
        "id": "naif-301_displacement",
        "tile_size": 1024,
        "max_level": 6,
        "version": "3f9a1c2e07",
        "scale_km": 32.7675,
        "bias_km": -9.13,
        "source": "https://astrogeology.usgs.gov/search/map/moon_lro_lola_dem_118m",
        "organisation": "NASA",
        "license": "Public domain",
        "attribution": "NASA/GSFC/USGS. Elevation: Lunar Orbiter Laser Altimeter (LOLA), LRO, …"
      }
    }
  },
  "naif-699": {
    "rings": {
      "source": "https://bjj.mmedia.is/data/s_rings/index.html",
      "organisation": "Björn Jónsson",
      "attribution": "Saturn ring profiles created by Björn Jónsson …",
      "inner_radius_km": 74510.0,
      "outer_radius_km": 140390.0,
      "sample_count": 13177,
      "color_space": "srgb",
      "channels": {
        "backscattered":    "backscattered.webp",
        "forwardscattered": "forwardscattered.webp",
        "unlitside":        "unlitside.webp",
        "transparency":     "transparency.webp",
        "color":            "color.webp"
      }
    }
  }
}
```

The frontend fetches this when entering a system: it preloads low-res textures for every listed body, applies the full IAU rotation polynomial + nutation sums to meshes, (where `radii` differ) flattens bodies into oblate ellipsoids, and shows per-organisation imagery attribution for bodies currently in view. `texture` mirrors the shape embedded in each body's global detail file.

When a body carries a `displacement` block, the frontend loads the height map as the material's `displacementMap`. `scale_km`/`bias_km` map each texel to a value — `km = bias_km + scale_km · texel` — which the renderer converts to scene units, so relief is physically scaled and tracks the per-frame sphere-LOD tessellation. When `absolute_radius` is true the value is radius-from-centre rather than elevation: the renderer subtracts the body's own sphere radius and skips triaxial flattening, letting the DEM carry the whole shape (used for irregular bodies like Vesta and Ceres). Ships as a sibling bundle (`textures/{host_id}_displacement/`) credited independently from the surface texture.

A body with a `glow` block has an emissive map that the renderer draws on the lit and the unlit side, at full intensity; `night` glows on the unlit side only. Both have the shape of `specular`.

The `clouds` block's `stack.frames` are the frames of `frames` that have the height of their cloud tops; a frame outside them draws from the older set. Its credit names the models of the model pictures (`stack.model`). See [textures.md](textures.md).

A block with `artist_impression: true` restates a map that an artist made ([textures.md](textures.md)).

A `texture`, `displacement`, `night`, `glow` or `specular` block has a `tiles` block when the tile pyramid of the layer is built. The pyramid holds the layer at the full detail of its source. It has its own credit fields and, for heights, its own `scale_km`/`bias_km`. See [tiles.md](tiles.md).

`space-map-export --only systems` rewrites the system files and `surface-maps.json` ([textures.md](textures.md)). It also rewrites `texture`, `alternates`, `layers` and `displacement` on the global object bundles in place, because the bundles repeat these blocks and are the only copy for a body that is not in a system file. On an exoplanet's entry (`x-<host>-b-<n>`) it rewrites every texture key of [objects.md](objects.md): `map_texture_available`, `tiers`, `texture`, `alternates`, `layers` and each sibling block. Then it refreshes the `objects` version token. The planet records of the extrasolar export ([extrasolar.md](extrasolar.md)) change only when that export runs again.

When a body carries a `rings` block, the frontend builds an annulus aligned to its IAU pole, fetches `${DATA_BASE}/v1/rings/{body_id}/{channels[name]}` for each channel, and routes the credit fields through the same per-organisation attribution path as textures. The `channels` map is flat (channel → filename) rather than tier-nested because rings ship at a single resolution.
