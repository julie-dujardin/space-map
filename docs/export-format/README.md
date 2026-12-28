# Export Format (v1 directory, position binary v10, attitude binary v1)

All files are served under `/data/v1/` and are gzip-compressed unless noted.

Every file under `position/` shares one binary format (`SMAP` v10, common
24-byte header + 8-byte format-specific extension); the format byte at offset 6
of the header dispatches between the columnar **elements** payload (Keplerian /
Parabolic / SGP4), the per-body **chebyshev** segments, and the per-probe
**probes** payload (mixed Kepler-with-drift + Chebyshev sub-chunks). One file
carries exactly one payload kind — bodies covered by chebyshev are excluded from
elements files entirely (no ride-along), since the frontend can derive
osculating Kepler elements from chebyshev positions when it needs to. Probe
**attitude** streams use a separate `ATTI` binary (see [Probe attitude](probe-attitude.md)).

## Directory structure

```
v1/
  metadata.json                                   (not gzipped) entry point — zone manifest, bundle counts, versions
  credits.json                                    (not gzipped) aggregated attribution for the /credits page
  status.json                                     (not gzipped) per-source download dates for the /status page
  about-data.json                                 (not gzipped) count, size and sources of each kind of object, resolution and size of each map, ring bundle and 3D model, for the /about/data page
  seo/sitemap.xml                                 (not gzipped) sitemap index of the files below
  seo/sitemap-<n>.xml                             (not gzipped) notable-object, group and planet URLs for search engines
  seo/pages.json.gz                               SSR meta inputs of each sitemap page, for the site's build
  labels/{lang}.gz                                pre-interaction labels for the promoted set (one per language)
  labels/x/{lang}.gz                              names of the extrasolar objects that differ from their global names
  position/
    {zone}/[{zoom}/]{part}.bin.gz                 static parted        — small_bodies/{class} (zoomed), small_body_moons (zoomed), Earth-orbit spacecraft
    {zone}/[{zoom}/]{label}/{part}.bin.gz         time-chunked + parted — earth (date label, flat), moons (chunk-idx label, flat)
    {zone}/[{zoom}/]{chunk}.bin.gz                time-chunked, unparted — chebyshev zones (only major is zoomed; major_asteroids, moons/{parent} are flat)
    probes/{zone}/{chunk}.bin.gz                  time-chunked, always flat — interplanetary probes (format byte = 2)
  attitude/{probe_id}/{N}.bin.gz                  probe orientation keyframe streams (ATTI format)
  objects/__global__/{bucket}.json.gz             global object details, hash-bucketed
  objects/{lang}/{bucket}.json.gz                 localized details, hash-bucketed
  groups/__index__.json                           (not gzipped) slug → {type, applies_to, member count, culture of a sky page}
  groups/__global__/{bucket}.json.gz              global group details, hash-bucketed
  groups/{lang}/{bucket}.json.gz                  localized group details, hash-bucketed
  groups/__orbit_samples__.json.gz                small-body orbit-class scatter samples
  groups/__sat_orbit_samples__.json.gz            earth-sat orbit-class scatter samples
  groups/__planet_plot__.json.gz                  every planet's mass, radius and semi-major axis (cat-planets charts)
  membership/earth.json.gz                        earth-sat group inverted index (slug → [object_id])
  nomenclature/positions/{body_id}.bin.gz         surface-feature marker positions (SMNF format)
  nomenclature/slugs/{body_id}.txt.gz             feature ids, one line per position record, for a body with ids that are slugs
  nomenclature/labels/{lang}/{body_id}.txt.gz     per-body marker labels, one line per position record
  nomenclature/details/__global__/{bucket}.json.gz   feature detail bundles, hash-bucketed by `{body_id}:{feature_id}`
  nomenclature/details/{lang}/{bucket}.json.gz       localized feature details, hash-bucketed
  nomenclature/observatories/__global__.json.gz   observatories, ground stations and telescopes with what each found
  nomenclature/observatories/{lang}.json.gz       their localized names
  images/{filename}/{label}.{ext}                 thumbnail variants (label = s | m | xl); license/artist metadata embedded in EXIF
  images/{filename}/sidecar.json.gz               metadata fallback, only for bundles whose variants can't embed (SVG/WebM, oversize)
  images/{filename}/metadata.json.gz              per-image license + variants map (completion marker; excluded from deploys)
  textures/{id}/{tier}.webp                       tier = low | medium | high (single-frame)
  textures/{id}/{tier}_{NN}.webp                  monthly frames (type = cylindrical_monthly), NN = 01..frames
  textures/{id}/metadata.json                     texture source + exports
  textures/{id}_clouds/{tier}_{YYYYMMDDHH}.webp   cloud-overlay snapshots (type = clouds_overlay), older layout
  textures/{id}_clouds/metadata.json              cloud-overlay source + tier/frame inventory of both sets
  textures/{id}_cloudstack/{tier}_{YYYYMMDDHH}.webp   the same snapshots, opacity over cloud-top height
  textures/{id}_cloudstack/model_{YYYYMMDDHH}.webp    cloud layers of the weather model, per snapshot
  textures/{id}_specular/{tier}.webp              specular/roughness map (type = cylindrical_specular)
  textures/{id}_specular/metadata.json            specular source + exports
  textures/stars/{tier}_{face}.webp               cubemap-skybox faces (type = cubemap_skybox), face ∈ px|nx|py|ny|pz|nz
  textures/stars/metadata.json                    skybox source + per-face exports
  textures/stars_starless/{tier}_{face}.webp      the skybox without its bright stars (type = cubemap_starless), for the glow
  textures/stars_starless/metadata.json           its source + per-face exports
  tiles/{id}/metadata.json                        tile-pyramid descriptor; the tiles are published apart from the export, see tiles.md
  x/…                                             extrasolar record tiles, render trees, sky cultures and planets, published apart from the export, see extrasolar.md
  dust/…                                          the 3D dust nest, published beside x/, see dust.md
  glow/…                                          the catalogue light grid, the model light and the emission, published beside x/, see glow.md
  rings/{id}/{channel}.webp                       channel = backscattered | forwardscattered | unlitside | transparency | color
  rings/{id}/metadata.json                        ring source + geometry + per-channel files
  models/{slug}/{tier}.glb                        tier = high | low — Meshopt geometry + WebP textures; metadata (kind, missions, per-tier credit) in asset.extras.spacemap
  models/index.json                               every non-DAMIT bundle with its tiers, span and the Objects that draw it
  models/tiers.json                               per bundle with a low or a restricted tier: its tiers, their distribution, the high's size
  panoramas/{id}.webp                             equirectangular surface panorama; left edge north, transparent where unobserved
  panoramas/{id}-preview.webp                     the observed strip at thumbnail size
  systems/global.json                             (not gzipped) always-loaded: per-body GMs + IAU nutation angles
  systems/{barycenter_id}.json                    per-system body metadata, loaded on system entry
  atmospheres.json                                (not gzipped) always-loaded: per-body scattering params + shared aerosol phase LUTs
  surface-maps.json                               (not gzipped) the maps of each body that has more than one, see textures.md
  spacecraft.json                                 (not gzipped) always-loaded: launch-vehicle C3 curves + spacecraft Δv primitives
  spacecraft/{lang}.json                          (not gzipped) vehicle names + Wikidata one-liners, one bundle per locale
```

## Sections

| File | Covers |
|------|--------|
| [metadata.md](metadata.md) | `metadata.json` entry point: zone manifest shapes, `shape → URL` dispatch, bundle counts, content-hash versioning & caching. |
| [zones.md](zones.md) | Zone catalogue and zoom levels; incremental-export sidecars/skip gates; the two time-segmented zones (`earth`, `moons`). |
| [position-binary.md](position-binary.md) | The 24-byte common header shared by every `position/` file, and the format-byte dispatch. |
| [elements.md](elements.md) | Elements payload (format 0): Keplerian / Parabolic / SGP4 columnar layouts, units, precision rationale. |
| [chebyshev.md](chebyshev.md) | Chebyshev payload (format 1): per-body headers, polynomial segments, evaluation. |
| [probes.md](probes.md) | Probes payload (format 2): per-probe sub-chunks (Kepler-pure / Kepler-drift / Chebyshev / uncoverable), fit centres, probe-id stability. |
| [probe-attitude.md](probe-attitude.md) | Probe orientation streams: `ATTI` binary format and the `attitude` manifest key. |
| [object-ids.md](object-ids.md) | How consumers rebuild full Object IDs (`naif-399`, `spkid-…`, `probe-…`) from the binary id-type bytes. |
| [labels.md](labels.md) | `labels/{lang}.gz` pre-interaction promoted-set labels; `labels/x/{lang}.gz` names of the extrasolar objects by language. |
| [objects.md](objects.md) | Object detail bundles: global + localized hash-bucketed JSON schemas. |
| [groups.md](groups.md) | Group (`/g/<slug>`) detail bundles, the index, orbit-sample scatter sets, and the membership index. |
| [nomenclature.md](nomenclature.md) | Surface features (IAU names, launch sites and pads, telescopes): markers (eager) + feature detail bundles (lazy). |
| [images.md](images.md) | Per-image thumbnail bundles, size variants, and image metadata. |
| [textures.md](textures.md) | Surface/cloud/specular/skybox textures, tiers, and metadata. |
| [tiles.md](tiles.md) | Surface tile pyramids of all layers: grid, colour and height tiles, sources, descriptor. |
| [extrasolar.md](extrasolar.md) | Objects outside the solar system, published apart under `v1/x/`: the container, record tiles and split tables, the star systems, the stars' interiors, the galaxies, star clusters and groups, the render trees of the Milky Way and of the galaxies and their name trees, the sky cultures, the planets and their systems, tokens, the lookup of an ID. |
| [dust.md](dust.md) | The 3D dust nest, published apart under `v1/dust/`: the levels, the frame, the R8 encoding and the layers. |
| [glow.md](glow.md) | The catalogue light grid, the model light and the emission, published apart under `v1/glow/`: the Sun-centred grid, the two RGBA16F textures, how to read a cut, the model's two R16F boxes, H-alpha near the Sun, the J of scattered light and the far H II regions. |
| [rings.md](rings.md) | Ring radial-profile channels and metadata. |
| [models.md](models.md) | 3D spacecraft/satellite glTF bundles and metadata. |
| [systems.md](systems.md) | `systems/global.json` lookups + per-system `systems/{barycenter_id}.json`. |
| [atmospheres.md](atmospheres.md) | `atmospheres.json` per-body scattering parameters + aerosol phase LUTs. |
| [spacecraft.md](spacecraft.md) | `spacecraft.json` vehicle catalogue: launcher C3 curves, spacecraft mass/Isp/thrust, crew, cost, plus the per-locale name bundles. |
| [credits.md](credits.md) | `credits.json` aggregated attribution manifest. |
| [status.md](status.md) | `status.json` per-source download-freshness report. |
| [about-data.md](about-data.md) | `about-data.json` count, size and sources of each kind of object, and resolution and size of each map, each ring bundle and each 3D model. |
| [sitemap.md](sitemap.md) | `seo/sitemap.xml` index and `seo/sitemap-<n>.xml` notable-object, group and planet URL set and its selection rule; `seo/pages.json.gz` page records. |
| [consuming.md](consuming.md) | End-to-end consumer walkthrough. |
