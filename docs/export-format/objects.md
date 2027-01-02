# Object detail files

Object details are grouped into **hash-bucketed bundles** to keep the file
count manageable. The bundle count per tier (`N_global`, one `N_{lang}` per
language) is chosen at export time so average members-per-bundle stays near
target K (`K_global = 100`, `K_localized = 200`) regardless of DB size. The
resulting Ns are published in `metadata.json → object_bundles` so the
frontend can reconstruct URLs from an id alone — needed for deep links where
no element file has been loaded yet.

The bucket id for an object in tier T (global or a specific language) is:

```
bucket = sha256(id)[:4] as big-endian uint32, mod N_tier
```

Each bundle is a gzipped JSON object keyed by object id:
`{ "<id>": ObjectData, ... }`. Bundles split by hash — no zone structure in
the path, no co-location guarantee, but tight uniformity (max bundle ≈ 1.3×
average at K=100).

## Global (`objects/__global__/{bucket}.json.gz`)

Written for every exported object. `bucket = sha256(id)[:4] % N_global`. Each
bundle is a JSON object `{ "<id>": GlobalObjectData, ... }`.

`GlobalObjectData` contains cross-references, orbit source data, SBDB physical
parameters, and Wikidata quantities:

```typescript
interface GlobalObjectData {
  id: string;
  type: string;                       // ObjectType name
  name: string;                       // the global (English) name, from `export/names.py` (see "Names" below)
  parent_name?: string;               // moons only: the global name of the host's page (`export/names.py`). The host of a planet's moon is the planet, not the system barycenter that is its parent. Lets the breadcrumb name the host when it is not in the scene. Other languages: LocalizedObjectData.parent_name
  color?: string;                     // moons only — #rrggbb surface colour: a measured hue at a luminance of `geometric_albedo` (see "Surface colour" below). Absent on planets and on moons with no known albedo. Small bodies carry theirs under `sbdb.color`. Absent → frontend generic tint
  color_method?: "spectrum" | "albedo"; // moons only — source of the hue (present iff color is): TCT measured reflectance, else neutral
  geometric_albedo?: number;          // planets and moons — V-band geometric albedo at phase 0; can be above 1 (Enceladus 1.375). A planet has it and no `color`. Small bodies carry theirs under `sbdb`
  lunar_weight_scale?: number;        // factor on the lunar weight of McEwen (1996) in the lunar-Lambert law of the ground, from a published disk-resolved fit (`constants/disk_photometry.py`). Absent → McEwen's weight
  star_families?: string[];           // the Sun only — the most specific star families of its MK type (`SUN_SPECTRAL_TYPE` in `constants/stars/families.py`): those that contain none of the others
  planet_families?: string[];         // the eight planets only — the most specific of the planet families that the exoplanet rules publish for it (`export/solar_planets.py`), in family order: those that contain none of the others. Each is a `/g/planet-<family>` page
  orbital_period_days?: number;       // the eight planets only — the sidereal period that JPL publishes (`constants/planets/periods.py`). The osculating period of an outer planet swings by up to 1 % with the pull of the others
  map_texture_available?: boolean;    // only present if true
  texture?: {                         // only when map_texture_available; mirrors systems/{bary}.json
    source: string;                   // source page URL
    organisation: string;             // short canonical label, deduplicable (e.g. "NASA", "USGS", "Björn Jónsson")
    type: string;                     // texture kind (cylindrical, cylindrical_monthly, cylindrical_tile, …)
    frames?: number;                  // only on cylindrical_monthly; frame count (1-based, files end in _01..frames)
    attribution?: string;             // long-form credit line; omitted when unavailable
    description?: string;
    tiles?: TilesBlock;               // tile pyramid of this map, with its own credit; see tiles.md
    observers?: Observer[];           // the spacecraft that made the map; see textures.md
    flat_only?: true;                 // for flat maps, not for a globe or a shape model; see textures.md
  };
  alternates?: SurfaceMap[];          // the maps for a viewer that may not serve `texture`; see textures.md
  layers?: Layer[];                   // the instrument layers that the reader can choose; see textures.md
  model_name?: string;                // slug under /v1/models/{model_name}/ when this body ships a 3D-model bundle (see models.md); shared by bodies that reuse one model
  model_source?: {                    // shape-model provenance (natural bodies only), denormalized from the bundle. Consumed by the scene's attribution popover, which credits the mesh it draws — not by the detail sidebar, whose sources list covers only what the sidebar itself renders
    provenance: "missions" | "radar" | "lightcurve" | "reconstruction"; // technique tier: spacecraft mission, Earth-based radar, lightcurve inversion, or an approximate reconstruction
    technique?: "lightcurve_convex" | "lightcurve_resolved"; // DAMIT bundles only: a convex hull from lightcurves alone, or a non-convex solution that also needed resolved data (adaptive optics, radar, occultations)
    author?: string;                  // who derived the shape ("Vernazza et al. (2021)"), when that isn't the archive under another name. DAMIT distributes other people's inversions, so its bundles name the paper's authors; a mission bundle whose credit repeats its archive omits this
    archive?: string;                 // archive the mesh came from (free text, e.g. "PDS SBN (NEAR)")
    archive_url?: string;
    mission?: { name: string; primary_type: "object"; primary_id: string }; // observing spacecraft (mission shapes only); primary_id is "probe-<id>"; `name` is the global name of the craft's page, other languages in LocalizedObjectData.link_names
  };
  render_quality?: "high" | "medium" | "low"; // best-available-asset render tier: high = faithful 3D model (spacecraft/mission/radar), map texture, or procedural star surface; medium = approximate 3D model only (lightcurve inversion or reconstruction); low = size-only sphere/ellipsoid of the `body_radius` pick (`radii`, or `sbdb.diameter` where SBDB is the best size). Absent → no known physical extent, halo/point at best
  atmosphere?: {                      // cited atmospheric facts for the ~24 bodies with a measured envelope (see below)
    type: string;                     // "stellar_atmosphere" | "gas_giant_envelope" | "thick_atmosphere" | "thin_atmosphere" | "tenuous_collisional" | "tenuous_exosphere" | "exosphere" | "transient_exosphere" | "localized_plume" | "frozen_collapsed" | "none_detected"
    note?: string;                    // what sustains or varies it ("volcanic", "seasonal_orbit", "sputtered_ice", …); the frontend holds the sentence
    pressure?: {
      pa: number;                     // pressure at the level below
      level: string;                  // "surface" | "sea_level" | "areoid" | "cloud_top" | "one_bar" | "photosphere"
      qualifier?: "upper_limit" | "approximate" | "variable";
    };
    composition?: {                   // omitted below two species — a share needs something to be a share of
      unit: "volume_fraction" | "mass_fraction" | "column_density" | "number_density";
      species: Array<{
        formula: string;              // "CO2", "He-4" (isotopes keep the mass number)
        share: number;                // normalized over the listed species, descending
        limit?: boolean;              // non-detection upper limit, not a measured abundance
      }>;
    };
    structure?: {                     // named vertical layers, for the Structure tab's cross-section (12 bodies)
      datum: "surface" | "one_bar" | "photosphere"; // what altitude 0 means; giants hang off 1 bar and run negative below it
      datum_temperature_k?: number;   // temperature at the datum, so the lowest layer has a base as well as a top
      datum_pressure_pa?: number;     // and the pressure there — the block's own `pressure` where it is quoted at the datum, 1 bar on the giants
      layers: Array<{                 // lowest first; a layer's base is the one below's top, the lowest one's base is `datum`
        role: string;                 // "boundary_layer" | "troposphere" | "stratosphere" | "mesosphere" | "thermosphere" | "exosphere" | "photosphere" | "chromosphere" | "transition_region" | "corona"
        top_km?: number;              // height of the boundary above `datum`
        top_km_range?: [number, number]; // where it actually sits — Earth's tropopause runs 9 km polar to 17 km equatorial
        top_pressure_pa?: number;
        top_temperature_k?: number;
        top_temperature_range_k?: [number, number]; // spread over latitude and solar cycle, not an error bar
        note?: string;                // "well_mixed", "heterosphere", "exobase", "diffuse_top", …; the frontend holds the sentence
        species?: Array<{             // only where a layer's abundance differs from the body's
          formula: string;
          value: number;              // raw mixing ratio in the block's `composition.unit` — NOT a normalized share
        }>;
      }>;
      homopause_km?: number;          // above it species sort by mass and the body's single composition stops meaning anything
      homopause_pressure_pa?: number; // stated in pressure on the giants, where it is a model level rather than a measured height
      scale_height_km?: number;       // exosphere-only bodies: how fast it thins, in place of boundaries it has none of
    };
    sources: Array<{ title: string; url: string; note?: string }>; // works the values are read off, deduped, pressure source first
                                    // `note` is a few words on what this one gave, for the panel's credit line; the credits page keeps the full sentence
  };
  interior?: {                        // what the body is made of, by mass (see below)
    structure?: string;               // "differentiated" | "partially_differentiated" | "undifferentiated" | "rubble_pile" | "fluid"; absent on the estimate route
    estimated?: true;                 // present iff this came from a spectral class rather than a layer model
    analogue?: string;                // estimate route: meteorite group key, e.g. "ordinary_chondrite"
    taxonomy_class?: string;          // estimate route: class as reported, e.g. "Sq"
    taxonomy_scheme?: string;         // estimate route: which taxonomy that letter belongs to
    taxonomy_sources?: string[];      // estimate route: "ssodnet", optionally "mahlke" — ids, not citations
    note?: string;                    // "subsurface_ocean", "hydrated_rock"; only the ocean note is rendered, the rest is provenance metadata
    centre_temperature_k?: number;    // at r=0; closes the innermost layer's span. Present where a body has a published centre rather than a boundary — the Sun and the four giants, whose dilute cores have no radius to hang a boundary on
    centre_temperature_range_k?: [number, number]; // usually the whole claim, the value above being absent: Jupiter's 15000–36000 K is classical adiabat against post-Juno model, not an error bar
    centre_density_g_cm3?: number;    // at r=0, g/cm³; the stars of the Interior table (extrasolar.md) whose paper gives it
    centre_density_range_g_cm3?: [number, number];
    centre_composition?: Array<{      // mass fractions at r=0, as the source gives them: no sliver cut, no renormalization. A fraction the source does not give is absent, so the sum can be below 1 (Sirius A has hydrogen only)
      material: string;
      share: number;
      share_range?: [number, number];
    }>;
    composition?: Array<{             // whole-body roll-up, descending; omitted where a layer has no mass (the Sun, the stars of the Interior table)
      material: string;               // "metal" | "sulfide" | "silicate" | "water" | "volatile" | "organic" | "hydrogen" | "helium" | "heavy_elements"
      share: number;                  // normalized over the materials listed
    }>;
    layers?: Array<{                  // outermost first; layer-model route only, for the Structure tab's cross-section
      role: string;                   // "crust" | "oceanic_crust" | "ice_shell" | "ocean" | "sea" | "mantle" | "ice_mantle" | "magma" | "envelope" | "metallic_hydrogen" | "radiative_zone" | "convective_zone" | "convective_core" | "core" | "outer_core" | "inner_core" | "bulk"
                                      // a role can repeat within one body: the Moon's mantle ships twice, solid over partly molten
                                      // "convective_core" is the mixed core of a star over ~1.1 M☉ (Interior table, extrasolar.md); "core" is the Sun's region below 0.2 R☉
                                      // "ocean" is liquid water at any depth — Earth's is on the surface, everyone else's is under an ice shell. "sea" is standing liquid that is not water, i.e. Titan's maria, which sit 100 km above Titan's own "ocean"
      outer_radius_km: number;        // the source's own R, which is not the body's exported mean radius — normalize the disc to the outermost layer
      area_fraction?: number;         // share of the globe the layer covers, on the layers that are patches rather than shells. Earth's ocean 0.709, continental crust 0.412, oceanic crust 0.588; Titan's seas 0.011. Layers carrying one are still ordered by radius, but they overlap in depth — Earth's two crusts meet at a coastline, not at a boundary
      base_radius_km?: number;        // where the layer stops, on the layers whose floor is not the next one's top: under Earth's ocean is the sea floor, not the continental crust that follows it. Always present with `area_fraction`, and the two close the arithmetic — area × thickness × 4πR² comes back to the published volume
      mass_fraction?: number;         // of the whole body; absent where a source gives geometry but no mass (the Sun). A star of the Interior table can have it on its core alone
      mass_fraction_range?: [number, number]; // the published width, where there is one
      state?: string;                 // "solid" | "liquid" | "partial_melt" | "fluid" | "plasma"; absent where nobody knows
      phase?: string;                 // "ice_i" | "ice_iii" | "ice_v" | "ice_vi" | "ice_vii" — which crystal structure a solid took, where the pressure picks one and the source names it; the high-pressure ice mantles of Ganymede, Callisto and Titan today
      rock?: string;                  // "basalt" | "andesite" | "anorthosite" | "peridotite" — the name a petrologist gives the whole layer, where the literature has agreed on one; 9 layers on 5 bodies today (Venus, Earth, Mars, Moon, Vesta)
      note?: string;                  // "core_size_disputed", "shell_thickness_modelled", …; provenance metadata, except "continental_crust_only" which renames the layer
      derived?: true;                 // the mass is our arithmetic on the source's radii and densities, not a number it quotes
      diffuse?: true;                 // no boundary to draw: `outer_radius_km` is where it fades out, not where it ends
      outer_temperature_k?: number;   // at `outer_radius_km` — geotherms are published at boundaries (Moho, 660 km, CMB, ICB), not averaged over shells. A layer's span is this against the next layer's; the innermost one's inner end is `centre_temperature_k`. On the outermost layer it is the surface: a body leaves it out there, as `temperatures` measures it; a star of the Interior table (extrasolar.md) has its paper's Teff there
      outer_temperature_range_k?: [number, number]; // usually the whole claim, the value above being absent — most of these are a spread across models or experiments rather than an error bar on one
      composition: Array<{            // of this layer, same materials and same sliver cut as the roll-up
        material: string;
        share: number;
        share_range?: [number, number];
      }>;
      detail?: {                      // finer chemistry where the literature gives one (7 layers today)
        unit: "oxide_weight" | "element_weight" | "mineral_volume" | "compound_weight" | "compound_volume";
                                      // whichever the layer's own source publishes; nothing is converted between them. The compound units carry whole molecules — seawater as H₂O and salt, Titan's seas as CH₄/N₂/C₂H₆ — and dissolved ions appear there under their neutral formula
        entries: Array<{ species: string; fraction: number }>; // descending, as the source tabulates them
      };
    }>;
    sources: Array<{ title: string; url: string; note?: string }>; // works the values are read off, deduped, structure source first
                                    // `note` as above; absent on a hand-authored overlay's own citations, which need not carry one
  };
  activity?: {                        // what the body is still doing — 23 bodies (see below)
    // Every number below is a Measurement, never a bare float: in this subject
    // the qualifier is usually the finding.
    //   { value, range?: [lo, hi], upper_limit?: true, modelled?: true, as_of?: string }
    // `range` is the published width, not an error bar. `modelled` marks a
    // scaling or extrapolation rather than an observation of this body.
    // `as_of` is the survey cut-off or database version a count belongs to,
    // English free text — "through mid-2023", "Cassini ISS, 6.5 yr survey".
    volcanism?: {                     // 15 bodies
      kind: "silicate" | "cryo" | "both" | "none";
      status: "active" | "probable" | "suspected" | "dormant" | "extinct" | "none";
                                      // the interesting field, and the only one every body has. Five rungs because Venus, Mars and Earth are three different claims
      known_centres?: Measurement;    // everything mapped that could erupt; what counts as a centre is the survey's definition
      eruptions_per_year?: Measurement;
      erupted_volume_km3_per_year?: Measurement;
      plumes?: Measurement;           // jets or plumes observed, on the bodies where a plume is the only countable thing
      plume_mass_kg_per_s?: Measurement;
      endogenic_power_w?: Measurement; // total heat leaving the body from inside
      heat_flux_w_per_m2?: Measurement; // the same over its area — Io against Earth is 2× in power and 30× in flux
      youngest_activity_years?: Measurement; // age of the youngest dated activity, years before present. What separates "extinct" from "dormant"
      note?: string;                  // "no_eruption_observed", "cerberus_fossae", …; provenance metadata, not rendered yet
    };
    tectonics?: {                     // 10 bodies; rides with `volcanism`, never alone
      style: "plate_tectonics" | "stagnant_lid" | "contractional_lid" | "mobile_lid" | "ice_shell_tectonics" | "impact_dominated" | "none";
                                      // not a ladder: an ice shell cracking over an ocean and a planet shrinking onto its core are different machines
      status: string;                 // same six rungs as `volcanism.status`
      radial_contraction_km?: Measurement; // how much the planet has shrunk as its core cooled — the measure of a contractional lid
      note?: string;
    };
    tidal?: {                         // 11 bodies
      raised_by: string;              // object id of what raises the tide
      role: "dominant" | "significant" | "minor" | "negligible" | "past"; // how much of the heat budget it is. The honest resolution for most of the list, since the rate itself is rarely measured
      power_w?: Measurement;
      flux_w_per_m2?: Measurement;
      k2?: Measurement;               // tidal Love number — how much the body deforms. Large means soft
      q?: Measurement;                // tidal quality factor; small dissipates hard. Io's ~11 is the lowest measured anywhere
      resonance_with?: string[];      // object ids of the partners keeping the eccentricity up, without which the tide switches itself off
      explains_heat_output?: true;    // `power_w` and `volcanism.endogenic_power_w` are one measurement, not two — show one row (see below)
      note?: string;
    };
    magnetism?: {                     // 15 bodies, including the Sun and the four giants, which have no other activity entry
      kind: "dynamo" | "induced" | "remanent" | "none";
                                      // "induced" is eddy currents in a conductive shell answering the field it sits in — evidence about an ocean, not about a core
      dipole_moment_a_m2?: Measurement; // of the equivalent centred dipole. The one figure that compares across bodies; arithmetic on the published surface field where a source gives only that
      surface_field_t?: Measurement;  // at the surface on the magnetic equator. `range` is the spread over the real surface where the field is far from a dipole — Uranus runs 0.1 to 1.1 G depending where you stand
      dipole_tilt_deg?: Measurement;  // between the dipole and rotation axes. What separates Saturn from Uranus, and the hardest thing for dynamo models to make
      dipole_offset_radii?: Measurement; // displacement of the equivalent dipole from the body's centre, in body radii
      dynamo_ended_years?: Measurement; // years before present, for the bodies carrying only remanence now
      note?: string;
    };
    sources: Array<{ title: string; url: string; note?: string }>; // works the values are read off, deduped, volcanic-status source first
  };
  ages?: Array<{                      // published ages of the body, each of what it dates (see below)
    kind: "formation" | "accretion_midpoint" | "core_formation" | "differentiation" | "surface" | "oldest_surface" | "ring_exposure" | "parent_body_accretion";
    frame: "before_present" | "after_cais"; // what the age counts from
    unit: "Gyr" | "Myr";              // the unit that the paper prints
    value?: number;                   // absent for a limit and for a range
    lower?: number;                   // the bounds that the paper gives; one bound alone is a limit,
    upper?: number;                   // both bounds with no `value` are a range
    feature?: string;                 // `surface` only: the IAU name of the feature that the age is of
    references: Array<{ title: string; url: string }>;
  }>;
  rings?: RingBlock[];                // ring render bundles, inner → outer — same blocks as `rings` in systems/{bary}.json (see rings.md)
  ring_features?: Record<string, {    // named rings, divisions, gaps, ringlets and arcs — the eight ringed bodies only (see below)
    // Keyed by slug ("cassini-division"), the same key the localized bundle
    // and panel URLs use. Keys run inner → outer, but a parent can follow its
    // children, so a consumer groups by `parent` rather than walking order.
    name: string;                     // English name from the PDS table; the localized bundle overrides it where an entity has a label
    kind: "ring" | "division" | "gap" | "ringlet" | "region" | "arc" | "dust";
    parent?: string;                  // key of the containing feature
    inner_radius_km?: number;         // absent where the source publishes only a radius (the co-orbital rings)
    outer_radius_km?: number;
    mid_radius_km: number;            // always present, derived where the source tabulates boundaries
    width_km?: number;
    radius_approximate?: true;        // the radius is the source moon's orbit, not a measured edge
    optical_depth?: {                 // normal optical depth, as the source qualifies it
      low: number;
      high?: number;                  // absent for a single stated value
      approximate?: true;             // source wrote "~"
      upper_limit?: true;             // source wrote "<"; `low` bounds it from above
    };
    thickness_km?: number;            // full vertical extent, where tabulated
    eccentricity?: number;            // fitted shapes of the Uranian narrow rings
    inclination_deg?: number;
    designation?: string;             // provisional designation still in use ("1986 U2R")
    particles?: "dense" | "dusty";    // macroscopic (back-scatter bright) vs µm dust (forward-scatter bright)
    moons?: Array<{ name: string; id?: string }>; // shepherds, embedded and source moons; `id` absent when the moon isn't in the export. With an `id`, `name` is the global name of the moon's page (other languages in LocalizedObjectData.link_names); without, the PDS table's name
    wikidata_qid?: string;
    note?: string;                    // the PDS table's own description, English, language-independent
  }>;
  ring_sources?: Array<{              // present with `ring_features`: the tables the catalogue was transcribed from, for the panel's credit line
    title: string;                    // the work, e.g. "PDS Ring-Moon Systems Node vital statistics for Saturn's rings"
    url: string;
    organisation: string;
  }>;
  ring_stats?: {                      // present with `ring_features`: system-wide figures behind the Rings tab's stat cards; each key absent where no source states one
    discovery_year?: number;         // the *observation* year, not the publication year (see below)
    mass?: {                          // total mass of the ring system, in kilograms
      low_kg: number;
      high_kg?: number;               // set for a published range; mutually exclusive with `uncertainty_kg`
      approximate?: true;             // source gave a round order of magnitude
      upper_limit?: true;             // `low_kg` bounds the mass from above
      uncertainty_kg?: number;        // published ±; Saturn's is the only one
    };
    thickness?: {                     // vertical extent of the *main* rings, in metres
      low_m: number;
      high_m?: number;                // set where the source gives a range across the main rings
      feature?: string;               // slug of the feature the figure describes, where it is one ring
    };
  };
  ring_images?: ObjectImage[];        // pictures of the ring system, same shape as an `images` entry (see below)
  panoramas?: PanoramaEntry[];        // surface panoramas taken on this body, mission by mission in time order (see `panoramas` below)
  temperatures?: {                    // absent only when even the estimate can't be computed (no heliocentric distance)
    // Flat rather than grouped by part: a body's readings all plot on one bar,
    // and a reading needs its part, its kind and what produced it together.
    // Ordered headline-part first (surface, cloud_top, photosphere, corona,
    // core), then min/mean/max. Always kelvin, whatever unit the source used —
    // the scale's stellar segment is logarithmic and only a ratio scale
    // survives that.
    readings: Array<{
      part: "surface" | "cloud_top" | "photosphere" | "corona" | "core";
      kind: "min" | "mean" | "max";
      k: number;                      // kelvin
      // What produces the extreme, where bare min/max would misread: Mercury's
      // are its night and day sides, Earth's are one-off weather records.
      condition?: "night" | "day" | "record" | "modelled"; // "modelled" marks the core bracket — model spread, not a measurement
    }>;
    // `core` readings always come as a min/max pair, read off the interior
    // model's deepest core boundary — `interior.centre_temperature_*` where a
    // body has one, otherwise the innermost core layer's
    // `outer_temperature_*`. The pair is model spread rather than measurement
    // error: nobody has measured a planetary core. They ride
    // in this list so the export shape stays one array, but the panel draws
    // them under Interior rather than on the temperature scale: the Sun's core
    // is 15.5 million K against a 5772 K photosphere, and one bar holding both
    // flattens everything else to a point.
    // Whole-block, not per reading. "estimated" is a radiative equilibrium
    // calculation from heliocentric distance and albedo, which is what most of
    // the catalogue gets; mixing one into measured readings would leave the bar
    // readable as neither. Estimated blocks carry no sources — nothing to cite.
    origin: "measured" | "estimated";
    sources?: Array<{ title: string; url: string; note?: string }>;
  };
  has_rings?: boolean;                // only present if true; full ring metadata (channels, geometry, attribution) lives in systems/{bary}.json
  clouds?: {                          // only when a cloud overlay was ingested for this body; mirrors systems/{bary}.json
    id: string;                       // export bundle id, e.g. "naif-399_clouds" — used to compose /v1/textures/{id}/{tier}_{frame}.webp
    tiers: string[];                  // sorted tier names (low | medium | high)
    frames: string[];                 // available snapshot ids (YYYYMMDDHH, sorted ascending); frontend picks the closest to simulation time
    source: string;
    organisation: string;
    type: string;                     // always "clouds_overlay" today
    attribution?: string;
    credits?: object[];               // the works of a layer made from several; see credits.md
    description?: string;
    stack?: object;                   // the same snapshots with the height of the cloud tops, in their own bundle: see textures.md
  };
  provisional_designation?: string;
  iau_named?: boolean;                // moons only: true when the DB names the moon, false when it has only a designation. The page name cannot tell: it can be a Wikidata label
  sbdb_primary_designation?: string;  // SBDB MPC designation (e.g. "2000 RU65")
  sitelinks_count?: number;           // Wikidata sitelink count; notability rank (omitted when 0)
  discovery_year?: number;            // natural moons, from the JPL satellite-discovery table; Uranus and Neptune, from Wikidata P575
  cross_refs?: {
    wikidata_qid?: string;
    naif_id?: number;
    spkid?: number;
    mpc_designation?: string;
    norad_cat_id?: number;
    cospar_id?: string;
  };
  nasa_science_url?: string;          // URL to science.nasa.gov page
  images?: ObjectImage[];             // from Wikidata P18/P154 + all Wikipedia languages
  galleries?: ImageGallery[];         // pooled shelves beside `images` (see below)
  orientation?: {                     // IAU rotation polynomial: SPICE PCK, else DAMIT lightcurve spin, else an occultation-fitted ring pole
    // α(T) = pole_ra_0 + pole_ra_1·T   (T = Julian centuries since J2000)
    // δ(T) = pole_dec_0 + pole_dec_1·T
    // W(d) = w0 + w1·d + w2·d²         (d = days since J2000)
    pole_ra_0: number; pole_ra_1: number;
    pole_dec_0: number; pole_dec_1: number;
    w0: number; w1: number; w2: number;
    source?: "pck" | "lightcurve" | "occultation"; // who published these elements; absent on pre-`source` bundles (treat as "pck"). The three sets are disjoint and indistinguishable once merged, so the sidebar credits the pole from this and not from the fact that an orientation exists
    reference?: { title: string; url: string };    // `occultation` only: the paper the pole is fitted in (no kernel covers these four bodies)
  };
  nut_prec?: {                        // SPICE PCK nutation/precession sums (paired with `nut_prec_angles` in /v1/systems/global.json)
    // α += Σ ra[i]  · sin(θ_i(T)),  δ += Σ dec[i] · cos(θ_i(T)),  W += Σ pm[i] · sin(θ_i(T))
    ra: number[]; dec: number[]; pm: number[];
  };
  radii?: {                           // semi-axes (km, body-fixed X/Y/Z) from `export/objects/body_radius.py`; a = b = c for a source that gives one size. Absent where SBDB's diameter is the best size (it stays in `sbdb.diameter`)
    a: number; b: number; c: number;
  };
  radii_source?: "literature" | "pck" | "occultation" | "photometry" | "ssodnet" | "astersat" | "johnston" | "wikidata"; // with `radii`, best source first: a paper (`constants/body_literature.py`), the SPICE PCK or a fitted ellipsoid, the SsODNet best estimate, SBDB (not written here), AsterSat for a satellite, Johnston's Archive, AsterSat for a primary, Wikidata P2120 (else half of P2386), then nominal only: a Johnston diameter the archive estimated, a radius from a placeholder kernel (JUICE `juice_jup*`, Cassini `cpck_rock_*`, New Horizons `nh_stars_kbo_centaur_*`)
  radii_reference?: { title: string; url: string }; // the work behind a `literature`, `occultation` or `photometry` size
  radii_nominal?: true;               // the size is a placeholder or an estimate, not a measurement
  mass_kg?: number;                   // the body's mass from `export/objects/body_mass.py`. Absent on craft (their launch mass stays in `wikidata.mass`)
  mass_source?: "jpl_satellite_physical" | "pck" | "literature" | "sbdb" | "ssodnet" | "astersat" | "johnston" | "estimate" | "wikidata"; // with `mass_kg`, best source first: JPL's satellite physical parameters table (`pck` where `gm_de440.tpc` holds the same GM to more digits), `gm_de440.tpc`, another kernel (mission target PCKs; `literature` for the paper GMs of `constants/body_literature.py`, which the project's own `smallbody_gm_patch.tpc`/`smallbody_gm_systems.tpc` carry), SBDB GM and SsODNet of a body with no satellite (neither says whether a binary's mass is its own or its system's), the AsterSat system mass, the Johnston system mass, then nominal: SsODNet with no error, Johnston `[*A]`/`[*E]`, `Gravity.tpc` (NAIF), `estimate` (volume × an assumed density, made for the probe fits: no work to credit), and last Wikidata P2067 with a P248/P854 reference. A binary primary that a kernel gives apart from its system (`gm_de440.tpc` `9_20xxxxxx`) takes its own GM. Never on a barycentre
  mass_reference?: string | { title: string; url: string }; // the ephemeris of a `jpl_satellite_physical` GM ("PLU060"), the kernel file of a `pck` GM ("gm_de440.tpc"), or the paper of a `literature` GM
  mass_nominal?: true;                // the mass is an upper limit, an estimate or a value its source does not constrain
  mass_system?: true;                 // the mass of the body and its satellites together: AsterSat, Johnston, `smallbody_gm_systems.tpc`, a `gm_de440.tpc` system GM equal to its primary's
  mean_density_g_cm3?: number;        // `mass_kg` over the volume 4/3·π·a·b·c of the shown size (`radii`, else the sphere of `sbdb.diameter`), or over the volume of a paper's shape model where it has one (`constants/body_literature.py` `VOLUMES`); with `mass_system`, over the summed volumes of the body and its moons. 4 significant digits. No range check
  mean_density_nominal?: true;        // `mass_nominal`, a nominal size with no shape-model volume, or a moon of a system mass with no size
  mean_density_volume_references?: { title: string; url: string }[]; // the papers of the shape-model volumes the density is over
  pointing?: {                        // hand-edited per-spacecraft attitude (spacecraft-orientation.yaml)
    // The frontend aims the focused model's `primary.axis` exactly at the
    // `primary.target` direction, then rolls so `secondary.axis` points as
    // close as possible at `secondary.target`. Absent → south-toward-parent.
    primary:    { axis: "+x"|"-x"|"+y"|"-y"|"+z"|"-z"; target: "parent"|"sun"|"velocity" };
    secondary?: { axis: "+x"|"-x"|"+y"|"-y"|"+z"|"-z"; target: "parent"|"sun"|"velocity" };
  };
  gm?: number;                        // SPICE PCK gravitational parameter (km^3/s^2), for the dynamics: the whole system of a binary; the body's mass is `mass_kg`
  luminosity_w?: number;              // the Sun only — the IAU 2015 Resolution B3 nominal solar luminosity, 3.828e26 W
  luminosity_reference?: { title: string; url: string; note: string }; // the Sun only — the credit of `luminosity_w`
  orbit?: {
    epoch_jd: number; e: number; i: number;
    om: number; w: number;
    scale: "planet" | "system";
    /** Full parent `Object.id` (e.g. `"naif-399"`, `"spkid-2000004"`). */
    parent_id: string;
    source: "horizons" | "sbdb" | "celestrak" | "spice" | "sbdb_moons";
    // Keplerian (standard orbits):
    a?: number; ma?: number; n?: number;
    // Parabolic (e=1 comets):
    q?: number; tp?: number;
    // SGP4 init fields (CelesTrak-sourced earth sats only) — feed into
    // satellite.js `json2satrec` so URL-navigated sats can build a satrec
    // before their element file arrives.
    bstar?: number;           // 1 / Earth radius
    mean_motion_dot?: number; // rev/day²
    mean_motion_ddot?: number; // rev/day³
    element_set_no?: number;
    rev_at_epoch?: number;
  };
  sbdb?: {
    neo?: boolean;   pha?: boolean;
    class?: string;  // OrbitClass enum *name* (e.g. "MBA", "APO") — same id used to name the export zone
    sats?: number;   diameter?: number;  // km
    extent?: string; albedo?: number; rot_per?: number;  // hours
    GM?: number;     // km^3/s^2; the body's mass is the top-level `mass_kg`
    mass?: { value: number; unit: string };  // for the deployed frontend until it reads `mass_kg`
    H?: number; G?: number;
    spec_B?: string; spec_T?: string;
    color?: string;  // #rrggbb surface colour: the best hue known at a luminance of the V-band geometric albedo (see "Surface colour" below). Absent → frontend generic tint
    color_method?: "spectrum" | "photometry" | "taxonomy" | "albedo";  // source of the hue (present iff color is): TCT spectrum, SBDB B-V/U-B, Bus-DeMeo class, neutral
    geometric_albedo?: number;  // V-band geometric albedo, only where the hex of `color` cannot hold it (a full channel and a luminance short of the albedo)
    BV?: number; UB?: number; IR?: number;
    moid?: number;   // AU, Earth MOID
    moid_jup?: number; t_jup?: number;
    per_y?: number;  // orbital period, years
    ad?: number;  // AU, aphelion distance
    prefix?: string; // comet prefix
    M1?: number; M2?: number; K1?: number; K2?: number; PC?: number;
    first_obs?: string;
    last_obs?: string;
    data_arc?: number;   // observation arc span, days
    n_obs_used?: number; // number of observations used
  };
  mpc_discovery?: {      // numbered minor planets: the official discovery circumstances of the Minor Planet Center
    date: string;        // YYYY-MM-DD, the discovery observation: later than `sbdb.first_obs` where the orbit uses older plates, and earlier than the find itself where the plates were read later (Pluto)
    site?: EntityRef;    // links to the observatory's page on Earth where there is one. `name` is the MPC's spelling, which varies for one place ("Mauna Kea", "Maunakea") and can be cut at 18 characters
    discoverers: string; // "E. W. Elst, G. Pizarro", or a survey or an observatory
  };
  celestrak?: {                       // SATCAT metadata for CelesTrak-sourced satellites
    object_type?: string;             // payload / rocket_body / debris / unknown
    ops_status?: string;              // operational / nonoperational / partial / backup / spare / extended_mission / decayed / unknown
    data_status?: string;             // no_current_elements / no_initial_elements / no_elements_available
    launch_date?: string;             // ISO date
    decay_date?: string;              // ISO date
    period?: number;                  // minutes
    apogee?: number;                  // km
    perigee?: number;                 // km
    rcs?: number;                     // m²
    orbit_center?: string;            // earth / jupiter / moon / … / docked
    orbit_center_docked_to?: number;  // NORAD of host (only when orbit_center == "docked")
    launch_site_code?: string;        // SATCAT short code, see constants/earth_sats/launch_sites.py
    owner?: string;                   // SATCAT OWNER short code, see constants/earth_sats/sources.py
    constellation_slug?: string;      // see constants/earth_sats/constellations.py
    bus_slug?: string;                // satellite bus / platform, see constants/earth_sats/satellite_models.py
    categories?: string[];            // SatelliteCategory values
    country_codes?: string[];         // ISO 3166-1 alpha-2 (feed into Intl.DisplayNames)
  };
  launch_vehicle?: string;            // spacecraft only: group slug of the rocket family that launched it ("lv-falcon"), from the GCAT launchlog. Backs the search filter and the payload list of the rocket's page; the localized `launch_vehicle` names the version
  wikidata?: {
    discovery_date?: string;  // ISO 8601
    launch_date?: string;
    mass?: QuantityWithUnit;        // a craft's launch mass; on a body only until the frontend reads `mass_kg`
    density?: QuantityWithUnit;     // on a body only until the frontend reads `mean_density_g_cm3`
    surface_gravity?: QuantityWithUnit;
    absolute_magnitude?: number;
    apparent_magnitude?: number;
    website?: string;
    blog?: string;
    capital_cost?: CurrencyQuantity;
    length?: QuantityWithUnit;
    width?: QuantityWithUnit;
  };

  // Notable moons of this body, picked at export time, ordered by
  // (image_available, sitelinks_count, diameter desc, id). Present on the
  // planet/dwarf-planet (a planet's moons are gathered from its barycenter)
  // and on asteroids with satellites. Denormalized so the strip + moons list
  // render without per-moon fetches; per-language label overrides live in
  // LocalizedObjectData.notable_moon_names. Shares the NotableEntry shape
  // with GlobalGroupData.notable_members.
  notable_moons?: NotableEntry[];
  moon_count?: number;                // total moons of this body (drives the "+N more" tile); present iff notable_moons is
  named_moon_count?: number;          // moons with an IAU name; present when > 0 (asteroid moonlets and provisional
                                      // outer-planet moons are unnamed, so this is < moon_count for those hosts)

  // Named surface features of this body (see nomenclature.md). `has_nomenclature`
  // gates the map's label layer; the two below drive the Features tab —
  // notable_features is the same NotableEntry shape as a ft- page's members
  // (host `id` + `feature_id`, a number or a slug), ranked by (sitelinks, diameter) and capped at
  // 20, with per-language overrides in LocalizedObjectData.notable_feature_names.
  has_nomenclature?: true;
  notable_features?: NotableEntry[];
  feature_count?: number;             // renderable features on this body; drives the tab badge

  // Curated featured satellites (Earth only). The Moons section is relabelled
  // "Satellites" and renders these after the Moon; the "+N more" tile links to
  // the Satellites browse page (`satellites_group`) instead of an in-drawer
  // tab. NotableEntry shape, but a constellation entry carries `group` (a slug)
  // instead of `id`. Per-language overrides live in notable_satellite_names.
  notable_satellites?: NotableEntry[];
  satellite_count?: number;           // total tracked artificial satellites (spacecraft + debris), folded into "+N more"
  satellites_group?: string;          // group slug the "+N more" tile opens (cat-satellites)

  // Split-comet fragments. On an intact parent comet (e.g. 73P/Schwassmann-
  // Wachmann 3) `fragments` lists its pieces — same NotableEntry shape + strip
  // UI as notable_moons, ranked by (image_available, sitelinks_count, id) and
  // capped at 20; `fragment_count` is the full total. Per-language label
  // overrides live in LocalizedObjectData.fragment_names.
  fragments?: NotableEntry[];
  fragment_count?: number;
  // Present on each fragment object (a `<pdes>-<letters>` body): the comet it
  // broke off, for the "Fragment of <parent>" stat card + breadcrumb. Points
  // at the parent's object page when the intact body is catalogued, else at
  // the synthetic split-comet group page (primary_type "group"). `name` is the
  // global name of that page: the parent's names, else the labels of the
  // comet's Wikidata item (from a fragment's item or the designation match
  // files), else a fragment's name without its letters. The group page names
  // itself the same way. Other languages: LocalizedObjectData.link_names.
  fragment_of?: {
    name: string;
    primary_type: "object" | "group";
    primary_id: string;            // parent Object.id ("object") or family group slug ("group")
    thumbnail?: PickedThumbnail;   // parent thumbnail (object parents only)
  };

  // Probe missions (probe objects only). The primary probe carries `mission`
  // + a `mission_members` strip (siblings, primary excluded) + count; each
  // member carries `part_of_mission`. Both link to the /g/mission-<slug> page,
  // whose `primary` redirect (see GlobalGroupData) focuses the primary probe.
  // Per-language label overrides: LocalizedObjectData.mission_member_names.
  // The link has the global name of the mission page (`names.mission`): the
  // labels of the mission's Wikidata item, else the names of its primary
  // craft. The group page names itself the same way. Other languages:
  // LocalizedObjectData.link_names.
  mission?: { name: string; primary_type: "group"; primary_id: string };
  mission_members?: NotableEntry[];
  mission_member_count?: number;
  part_of_mission?: { name: string; primary_type: "group"; primary_id: string };

  // A craft that rides another one over part of its life (Huygens on
  // Cassini): the carrier, with the global name of its page. Other
  // languages: LocalizedObjectData.link_names.
  carried_by?: { name: string; primary_type: "object"; primary_id: string };

  // Probes only: the curated mission events. An event's `target` is a link
  // `{name, primary_type, primary_id}` (the id split at its first "-") when
  // the body or craft has an object entry, with the global name of its page,
  // else `{name}` with the name of the events file. Other languages of a
  // link: LocalizedObjectData.link_names, keyed by the Object.id.
  events?: { status: object; items: object[] };

  // Every probe whose curated events target this body, latest arrival first.
  // Each row carries `date` (the probe's launch) and a `visit`:
  // {kind, arrival, end?} — the most involved thing it did there. Per-language
  // label overrides: LocalizedObjectData.probe_names.
  //
  // A planetary system's barycenter (naif-1 … naif-9) carries the roll-up
  // instead: every probe sent to the primary, to any of its moons, or to the
  // barycenter itself (the Earth-Moon L2 halo orbiters target NAIF 3). One row
  // per probe, and each carries `visits` — the members it reached, latest
  // arrival first — in place of `visit`, since across a system the bodies are
  // what the row has room to say. Their labels live in
  // LocalizedObjectData.body_names.
  probes?: NotableEntry[];
  probe_count?: number;              // present iff `probes` is

  // The clock dates at which the map can place the object (see `coverage`
  // below). Absent: the map can never place it, and no other field says
  // otherwise.
  coverage?: {
    windows: [number | null, number | null][]; // [start JD, end JD], sorted and disjoint; null = no limit on that side
    start_jd?: number;                // probes only: first window's start …
    end_jd?: number;                  // … and last window's end
    position_from?: {                 // probes only: a craft that rides another one over part of its life
      object_id: string;              // the carrier, "probe-<id>"
      start_jd: number;
      end_jd: number;
    };
  };
  // Only on an object with no `coverage`: the Object.id of the body or craft
  // it sits at or orbits, when the catalogue names one.
  host_id?: string;
}

// Images collected from Wikidata P18/P154 + Wikipedia pageimages (all languages)
interface ObjectImage {
  file: string;           // Commons filename, used as the bundle directory name
  source_url: string;     // Commons file page URL, or the page that a hand-placed picture is from
  kind: "photo" | "logo" | "locator" | "radar";  // "locator" feature-only; "radar" = small-body shape-model render
  variants: { [label in "s" | "m" | "xl"]?: string };  // label → extension
  attr: "free" | "credit" | "other";  // attribution tier for social-card use (see images.md)
  width?: number;         // source pixel dimensions (omitted for SVG/WebM passthrough)
  height?: number;
  subject?: string | number;  // what it's a picture of, in a pooled gallery: an Object.id or a feature_id
}

// One pooled shelf in the Images tab, beside the object's own `images`
interface ImageGallery {
  key: "features" | "moons";  // URL token (`&gal=`); collections also key by member Object.id, and a group's `tab_galleries` by tab ("exoplanets")
  subject?: string;           // set when the whole shelf is about one object (collections) — pooled shelves put it per-image instead
  name?: string;              // the subject's base-language name; collections only, where the shelf subject is usually not a notable member
  images: ObjectImage[];
}
// Quantities use best-fit SI units (e.g. "ronnagram", "kilometre"); a value
// Wikidata gives in Earth, Jupiter or solar masses or radii is converted
interface QuantityWithUnit { value: number; unit: string; }
// Currencies use ISO 4217 codes (e.g. "EUR", "USD")
interface CurrencyQuantity { value: number; currency: string; }
```

### Names

`export/names.py` holds one rule for each kind of object. The object's page
(`name` here and in the localized bundles) and every list, stat card, chart
and map that names the object take its names from that rule. The global
`name` is the English one.

- A catalogue object takes the labels of its Wikidata item, else its
  catalogue name. Its item is its own, else the item of its SATCAT row for an
  Earth satellite that is not a probe. A probe that the registry files under
  its mission takes the item of the craft (`constants/object_names.py`:
  NAIF -76 is "Curiosity"). A moon with no IAU name has its designation in the
  IAU form ("S/2019 S 37") in every language, not a Wikidata label: such a
  label is a description ("Moon of 38628 Huya") or a designation that can
  disagree with the DB. A moon with an IAU name takes no label that is a
  designation ("S/2009 (317) 1" for Olympias). A label loses its
  disambiguator ("エリス (準惑星)" is "エリス"), except for a comet or a global
  name with parentheses: there they hold a discoverer or a designation
  ("C/1997 J2 (Meunier-Dupouy)", "99677 (2002 JC15)"). An object with no name
  at all has its id.
- A planetary system barycenter (`naif-1` … `naif-9`) is the page of the whole
  system: "<planet> system" in each language, from the app's message
  `planetary_system_title` (`planetary_system_title_earth_moon` for `naif-3`).
- A hand-authored object takes the labels of its item, else its entry name.
- A star takes the name of its Metadata row (the registry's pick: the IAU
  name, else the Wikidata label, see [extrasolar.md](extrasolar.md)). Another
  language takes the item's label where it is a name, not a catalogue
  number ("HR 753"), and differs from the English label; the label loses its
  disambiguator ("カペラ (恒星)" is "カペラ"). A star with an IAU name keeps it
  in every language, except in ja, zh, ru, ar and he for a label in the
  script of that language ("りゅう座シグマ星" for Alsafi). Such a label can
  hold Latin letters ("きりん座BE星"), but no letter of a third script ("りゅう
  座σ星"). In en, de, es, fr, it, pl and pt, a label that the IAU name
  replaces is an alias in that language ("Beteigeuze" in de).
- A planet with an IAU name (NameExoWorlds) keeps it in every language, also
  when it is controversial. Another controversial planet keeps its catalogue
  name in every language: the name is the claim of that catalogue, and the
  planet has no agreed letter. Its form after its host stays as an alias. A
  planet whose letter another planet of its
  host has keeps its catalogue name in every language, because a page name
  points to one page. Every planet of the host counts, also a controversial
  one. Any other planet takes the name of its host's
  page in each language and its letter ("Proxima Centauri b"), also when the
  host has an IAU name ("Titawin e"). The host's page is its entry, else its
  Metadata name in the served extrasolar export. The planet's catalogue name
  is an alias in each language whose name is not that designation spelled
  another way. A planet with no letter keeps its catalogue name. The rule
  names every planet, with an entry or without one: the system files of the
  extrasolar export carry the same names ([extrasolar.md](extrasolar.md)).
- A surface feature takes the IAU name in en, de, es, fr, it, pl and pt, in
  the IAU's spelling with diacritics. In ja, zh, ru, ar and he it takes its
  Wikidata label where it is in the script of that language, Latin letters
  included ("メスティングA"), else the IAU name. In the languages of the Latin
  alphabet, a label that the IAU name replaces is an alias. A feature
  of another source takes its Wikidata label, else the name in its source
  ([nomenclature.md](nomenclature.md)).

A label and a name compare without case and without a trailing
disambiguator in parentheses ("Tycho (Mondkrater)" is "Tycho"). An alias
never repeats the name of the page in its language.

### Surface colour

`color` (top level for moons, `sbdb.color` for small bodies) is a hue at a
linear luminance equal to the body's V-band geometric albedo, sRGB-encoded.
The hue comes from TrueColorTools (`constants/small_body_colors.json`): a
measured spectrum, else SBDB B-V/U-B, else the Bus-DeMeo class, else neutral.
It is the colour of the surface in sunlight with the sunlight shown white:
the generator adapts the flat spectrum (Illuminant E) to the D65 white of
sRGB, so a grey surface is grey.
The albedo is the first one known of:

1. `constants/geometric_albedos.py` — published values with their source
   (Mallama et al. 2017 for the planets, Verbiscer et al. 2007 for Saturn's
   inner moons, Helfenstein and Verbiscer 2025 for Pluto and Charon);
2. JPL Horizons for a moon (`constants/moon_albedos.json`), SBDB `albedo` for a
   small body;
3. the albedo of the TrueColorTools entry.

A small body with none takes 0.10; a moon with none gets no colour. A planet
gets `geometric_albedo` and no colour, so that its map keeps its own hue. A
colour too bright for a hex keeps its hue at the brightest value a hex holds;
`geometric_albedo` then carries the true value. Planets and moons always have
`geometric_albedo` where an albedo is known; a small body or a dwarf planet has
it (under `sbdb`) only where its hex falls short. The frontend draws a body with
no surface map at this albedo, and a body as a source of planetshine at it;
a surface map keeps the brightness it is published at.

### `atmosphere`

Hand-curated in `data/src/space_map_data/constants/atmosphere/facts.py`, one
entry per body with a measured gaseous envelope (24 today), each value citing a
key in `ATMOSPHERE_FACT_SOURCES`. Distinct from `v1/atmospheres.json`, which
states the same atmospheres at whichever level their shell is *rendered* from —
Venus at its cloud top, the giants at a ~0.3 bar deck. This block quotes the
level a reader expects: the surface where there is one, the 0.1 bar cloud deck
for the giants, the photosphere for the Sun. Where the two disagree at the same
level, `tests/export/test_atmosphere_facts.py` fails.

`note` names *why* an atmosphere behaves as it does where the classification
leaves that unsaid — Io's snowing out each eclipse, Pluto's following its orbit.
Only the key ships, so the sentence stays translatable.

`share` is normalized over the species listed, so what it is a share *of*
depends on `unit`: a real mixing ratio for volume/mass fractions, but for the
thin envelopes a ratio of column or number densities measured separately, at
different times and geometries. The frontend says so in a tooltip and hatches
`limit` species.

`structure` is the vertical axis that pressure sits on, from
`constants/atmosphere/structure.py` — twelve bodies, the ones whose layers
anyone has named. Each layer is described by its *top*, because a boundary is
almost always a turning point in temperature rather than a surface, and what a
source pins is sometimes a height, sometimes a pressure, rarely both. Every
field is optional for that reason; every internal boundary does have a height.

A layer's `species` are raw mixing ratios in the block's own `composition.unit`,
**not** normalized shares — a layer lists a species only where its abundance
differs from the body's, and Titan's stratospheric methane normalized against
itself would draw a pure-methane layer. Composition otherwise stays on the
block: below the homopause an atmosphere is well mixed, and repeating the
body's numbers per layer would be one measurement written five times.

Every reading on a layer is its **top**, so a layer is only readable as a layer
once the base is chained in: it is the layer below's `top_temperature_k` or
`top_pressure_pa`, and for the lowest one it is `datum_temperature_k` or
`datum_pressure_pa`. Skip that and Venus's troposphere reads 245 K, its
tropopause, on a planet whose surface is 737 K. `datum_temperature_k` is the
body's measured surface temperature — the same value the `temperatures` block
carries — except on the four giants, whose datum is the 1 bar level and who
state one of their own. `datum_pressure_pa` is the block's own `pressure`,
shipped only where that is quoted at the datum (never a `cloud_top`, never an
`upper_limit`); on the giants it is 1 bar by definition of the datum. Either
end can still be missing where nobody measured it: nothing pins Neptune's
profile between its tropopause and its thermosphere, and no exosphere has a
top.

The cross-section draws to scale up to the highest layer that is *not*
`thermosphere`, `exosphere` or `corona`; those three are capped to a fixed band
with their real height in the label, because they hold no mass and Earth's
exosphere alone is 100× its mesosphere. That boundary always has a `top_km`.
The one body with nothing below the cap is Callisto, an exosphere by itself,
which carries `scale_height_km` instead.

### `interior`

Three routes, one shape. Bodies a mission or a seismometer actually constrained
have a hand-curated layer model in
`data/src/space_map_data/constants/interior/bodies.py` (31 today); asteroids
that only have a spectrum get their meteorite analogue's bulk chemistry from
`taxonomy.py`, keyed on the SsODNet class we ingest, and carry `estimated`
so the panel can say "estimated from its S-type spectrum" rather than "is". A
layer model always wins where a body has both — Dawn's gravity beats the fact
that V-types look like HEDs.

The third is for objects that have no database row to hang a constant off: the
hand-authored overlay carries the layer model in the entry itself, along with
its own citations, and it reaches this same shape through the same roll-up and
the same checks. Nothing in the exported block says which route it took.

Two shapes ship with it. The roll-up, one share per material summed over the
layers, is what the Overview's composition chart draws and all the estimate
route can offer. `layers` underneath it is what the Structure tab's
cross-section draws, and only the layer-model route carries it — the ~150,000
asteroids on the estimate route have no layers to spend bytes on.

`outer_radius_km` is the source's own R rather than the body's exported mean
radius; the two disagree by a few km on Europa depending on the paper. Normalize
the disc to the outermost layer's radius, not to the body's, or the stack shows
a gap or an overshoot at the surface. `derived` marks a mass that is our own
arithmetic on the source's radii and densities, and `diffuse` a layer with no
boundary at all — Jupiter's core is heavy elements smeared through the envelope,
so its radius is where it fades out.

`state` is the state of matter; `phase` is which crystal structure a solid took,
and only appears where the pressure picks one and the source names it. "Solid
water" is true of an icy moon's shell and of the ice mantle 800 km below it, and
that difference is the whole reason the second layer exists — so a consumer with
a `phase` should say "ice VI" and drop the state, rather than print both.

`rock` is the third level of composition, above the coarse `material` and the
`detail` oxide table, and it outranks both for a reader: "solid silicate" is the
same phrase on Earth's continents, its ocean floor, the lunar highlands and
Vesta, and those four are not the same rock. Treat it as `phase` is treated —
where it is present, print it instead of the state-and-material phrase. It is
absent far more often than not, and the absences are deliberate: Mercury's crust
has none because the same MESSENGER chemistry is read as komatiite, norite *and*
boninite by three sets of authors, and the mantles of Mercury, Venus, the Moon
and Io have none because no source names a rock for them. Cores, ice shells,
oceans and the giants are outside the vocabulary entirely — `state` and `phase`
already describe those.

Temperature runs on the boundaries rather than on the shells, because that is
the form the literature publishes: a geotherm is quoted at the Moho, at 660 km,
at the core-mantle boundary. A layer's two ends are its own
`outer_temperature_*` and the next layer down's, and the innermost layer closes
against `centre_temperature_*` on the body — the same contract the atmosphere
layers use, where each is described by its top and the lowest closes against the
datum. Twenty readings across seventeen bodies carry one today; everything else
has none, and a layer with no number should draw none rather than interpolate.
A body's outermost layer never carries one: its boundary is the surface, which
`temperatures` already measures. A star of the Interior table has no
`temperatures`, so its outermost layer carries the paper's Teff, and a client
takes that for the surface.

The roll-up is a mass balance over layers rather than an elemental one — water
bound in a phyllosilicate counts as water, not as oxygen shared out among the
rocks — so a reader gets "two-thirds rock, one-third water" rather than an
oxide table. `heavy_elements` is the astronomer's Z, everything above helium,
and says the split is unresolved: an ice giant's are 0.76 of the planet as
rock and 0.89 as ice with nothing choosing between them.

Materials below 0.5% are dropped and the rest renormalized — Tethys's 0.1% of
rock drew an invisible sliver with a legend entry. The cut runs per bar, so a
material can miss the whole-body roll-up and still fill its own layer: a
sulphur-bearing core a percent of the body is 20% of the core and 0.2% of the
planet.

`sources` is the works behind what the panel shows, not the whole model: the
structure, every layer the cross-section draws, and the chemistry of the
materials that survived the sliver cut somewhere. The full bibliography is in
`credits.json` as `interior_references`.

`taxonomy_sources` credits the class letter rather than the composition, and
ships ids because 171,000 asteroids carry it — full citations would be
megabytes of bundle for two names that never vary. Always `"ssodnet"`, plus
`"mahlke"` where the class was reported under Mahlke's scheme or where the
albedo cut resolved an X into an E or an M. The frontend resolves both from
`$lib/credits/taxonomy-sources`, and the credits page lists them under object
metadata rather than in `interior_references`.

### `activity`

Four tables from `data/src/space_map_data/constants/activity/` in one block,
because they are four views of one question: is there heat left inside, and does
it reach the surface. Volcanism and tectonics are what the heat builds, tidal
heating is where it comes from on the small worlds, and a dynamo is the same
heat leaving a core by convection. Io has all four entries for one reason;
Callisto has one for the same reason.

**The shape is deliberately lopsided, and a consumer should plan for it.** The
categorical fields are complete — every body has a volcanic status, a tectonic
style, a tidal role or a field type — and the numbers are not. Across the 23
bodies: `surface_field_t` on 11, `dipole_moment_a_m2` on 9, `dipole_tilt_deg`
on 7, `youngest_activity_years` on 6, `dipole_offset_radii` on 5, and everything
else on one to three. Earth carries eight measurements, Io seven, Mercury six;
Europa, Callisto, Mimas, Dione and Charon carry none at all, which is the honest
state of the literature for them rather than a gap in the transcription. Lead
with the status and treat every number as optional.

Quantities only Earth can fill are not carried at all — plate count and crustal
production rate were both dropped for that reason. The block is for comparing
bodies, and a field with one body in it compares nothing.

Each number is an object rather than a bare float because the qualifier is
usually the finding. `range` is the width the source published — Venus erupts
0.1 to 10 km³ a year across estimates, not 1 km³ ± an error bar.
`upper_limit` marks a non-detection's bound, which is all Titan's and Venus's
magnetic moments have ever been. `modelled` marks a scaling rather than an
observation of this body: Venus's 120 eruptions a year is Earth's 1980-2021
record multiplied by a mass ratio, and without the flag it would draw exactly
like Earth's own catalogue. `as_of` pins a count to the survey that made it —
"343 hot spots" is a property of the last global map, not of Io.

`explains_heat_output` is the block's one derived field, and it exists to stop
the same watts being printed twice. On Io and Enceladus the tidal power and the
endogenic power are one measurement: the observed heat loss *is* taken as the
production, because on those two the tide dominates everything else by orders of
magnitude. That identity is the finding, so those bodies should draw one heat
row saying the tide accounts for all of it, rather than two rows of 105 TW.
Earth is the counter-case and carries no flag — 3.7 TW of ocean tide against
47 TW of internal heat is a twelfth of the budget, and the two rows stay apart.

Units are SI throughout, which is not how any of these papers publish: planetary
magnetism quotes gauss or nT scaled to the body's own radius, and volcanology
quotes km³ and years. Dipole moments are arithmetic on the published surface
field and radius, `M = (4π/μ₀)·R³·B_eq`, which adds no assumption and is the
only form that lets Mercury and Jupiter sit in one column. Ages
(`youngest_activity_years`, `dynamo_ended_years`) are years before present. The
age of a surface is in `ages`.

`raised_by` and `resonance_with` are object ids, so a panel can name and link
what raises the tide and what keeps the eccentricity from damping away. Every
`note` is a key into a vocabulary the frontend holds the sentence for, the same
contract the interior and atmosphere notes use; nothing renders them yet, and
they ship as provenance metadata in the meantime.

`sources` is the works behind what the block shows, deduped, the volcanic
status's first because that is the line a panel opens with. The full
bibliography is in `credits.json` as `activity_references`.

### `ages`

The ages of a body that papers give, from `constants/body_ages.py`, keyed
there by NAIF id. An age is of one kind, and a body can have several: a
formation age, a core formation time and a surface age are different facts,
and a consumer must label each as its `kind`.

| `kind` | What the age dates |
|---|---|
| `formation` | the body formed |
| `accretion_midpoint` | the body reached about half of its mass |
| `core_formation` | the core separated from the mantle, or grew (Jupiter: to about 20 Earth masses) |
| `differentiation` | the mantle separated from the crust |
| `surface` | crater-retention age of the surface, or of the feature that `feature` names |
| `oldest_surface` | crater-retention age of the oldest terrain |
| `ring_exposure` | the time the rings have collected micrometeoroid dust. It is not the age of the rings |
| `parent_body_accretion` | the body that this one is a fragment of formed |

`frame` says what the age counts from. `before_present` is an age in the
usual sense. `after_cais` is a time after the calcium-aluminium-rich
inclusions formed, the oldest dated solids, which these papers take as the
start of the Solar System. The export does not convert it to a date: the
paper does not print one.

`value`, `lower` and `upper` are in `unit`, as the paper prints them:

- a value with both bounds is a measurement with its error (the Sun: 4567.35
  Myr, 4567.07 to 4567.63);
- both bounds and no value are a range (the Moon: 4.43 to 4.53 Gyr). A range
  is the span of the cases or the models that the work does not choose
  between, not an error bar;
- `upper` alone is an upper limit (Triton's surface: under 100 Myr), `lower`
  alone a lower limit (Pluto's oldest terrain: 4 Gyr or older);
- a value alone has no published error.

A work is cited only for a result that it gives itself. Where papers
disagree and their evidence does not settle it, the entry is the range of a
work that weighs them (the Moon), or the body has no age of that kind
(Saturn's rings have an exposure time and no formation age). The reasons are
beside the entries in `constants/body_ages.py`. The bibliography is in
`credits.json` as `age_references`.

### `radiation`

How much ionizing radiation the place delivers, from
`data/src/space_map_data/constants/radiation/`. Everything is a dose *rate* —
a body is somewhere you stay, not something you cross — and everything is a
dose equivalent in sieverts per day.

`kind` is the block's most useful field and the one with full coverage on the
bodies that have an entry: `cosmic` (galactic cosmic rays, the floor
everywhere), `trapped` (a planetary field holding particles in place) or
`shielded` (enough atmosphere overhead that little of either reaches the
ground). It names what is in charge of the dose, which is what decides whether
shielding helps — and it is the field a consumer should branch on, because a
`trapped` body's dose is deterministic injury delivered in hours where a
`cosmic` one is stochastic risk accumulated over years.

**Three tiers of number, and they must not be drawn alike.** `surface_dose` and
`orbit_dose` are published: four measured by an instrument that sat there
(Earth's ground, low Earth orbit, the lunar surface, Gale crater) and two
computed by somebody else for a body-sized water target (Europa, Venus's
surface). Both carry `shielding_g_cm2` where the source states one, and the
shielding is part of the number rather than context for it — against cosmic
rays a hull barely matters, against trapped particles it is the whole
difference, and a figure quoted without it makes those two look alike.

`modelled_surface_dose` is this project's own arithmetic, present only where no
published figure exists and only where the cosmic-ray field model is
answerable. It is a cycle *mean*, with `range` being the solar cycle's own
swing — a factor of 2.4 between a quiet Sun and an active one, which is larger
than every other uncertainty in the model put together and is why it ships as a
band. `extrapolated` marks a body beyond 9.5 au, where the radial gradient is a
straight line continued past the Cassini data that fitted it. The body's size
never enters: standing on a surface leaves exactly half the sky open whatever
the radius, so Ceres and Mercury differ only by where they are.

**A body inside a magnetosphere gets no `modelled_surface_dose` at all**, and
this is the block's most important omission. The cosmic-ray field returns
about 1 mSv/day for Europa where the published figure is 1,000 Sv/day, so a
computed number there is a floor rather than an estimate — and a floor drawn
beside real ones reads as a ranking. Every moon of Jupiter, Saturn, Uranus,
Neptune and Earth is excluded, along with any body whose `kind` is `trapped`.
The rule is deliberately blunt: Titan and Iapetus really do orbit outside
Saturn's belts, and losing their figures costs less than getting one wrong by
six orders of magnitude.

`belt` appears on the six bodies with trapped-particle regions. Extents
(`inner_radii`, `peak_radii`, `outer_radii`) are in planetary radii on the
magnetic equator, which is how this literature reports them, and are frequently
absent on purpose — Jupiter's belts have no outer edge, they just fade.
`crossing_dose_sv` is the exception to the rate rule: a dose somebody actually
flew, which only Earth has.

Every `note` is a key into a vocabulary the frontend holds the sentence for,
the same contract the interior, atmosphere and activity notes use. `sources` is
the works behind what the block shows, deduped, the `kind` source first because
that is the line a panel opens with; the full bibliography is in `credits.json`
as `radiation_references`.

### `ring_features`

The catalogue behind the ring panel, from
`data/src/space_map_data/constants/rings/catalog.py`. For the four giants it is
every named feature the PDS Ring-Moon Systems Node's "vital statistics" tables
carry, cross-checked against the IAU Gazetteer's ring page. For Chariklo,
Haumea, Quaoar and Chiron there is no such table and the rows come from the
occultation papers instead, so those four carry only a handful of features
each, no IAU names, and — for Chiron — rings that the sources agree are not
permanent. Saturn's 43 rows are the largest table, so the whole thing rides
the object bundle rather than a lazily fetched tier like surface features do.

It is a catalogue, not a render manifest. The `rings` array says what the
scene draws; this says what the rings are, and includes features the renderer
deliberately omits — Saturn's Phoebe ring (it sits in Phoebe's orbital plane,
not Saturn's equator) and the arcs of Neptune, Quaoar and Chiron (azimuthal
structure a radial strip cannot carry). Where both describe
the same ring they agree by test, not by construction: the render tables carry
their own tuning and occasionally split a row (the E ring ships as two bundle
halves so its optical depth peaks at Enceladus).

Per-feature prose is split by whether it has a language. `note` is the PDS
table's own sentence and is English wherever it appears; the localized bundle
carries the Wikipedia extract for the locales that have an article. That
coverage is thin and lopsided — English Wikipedia folds every ring into "Rings
of X", so only the Cassini Division has an English article, while French and
Italian have nearly the full set. A panel showing one feature therefore has,
in order: the localized extract, else the English `note`, else nothing but
numbers.

Both the global and localized blocks are keyed by the same slug, so a feature
reads as one lookup in each. The keys are emitted inner → outer for
legibility, but that ordering does not put a parent before its children —
Uranus' ζ dust extensions lie inside the ζ ring they belong to — so a
consumer builds the tree by grouping on `parent` and sorting siblings by
radius.

`ring_sources` rides alongside: the same works the credits page lists for this
body's catalogue — PDS and IAU tables for the giants, the occultation papers
for the small bodies — trimmed to title and link so the panel can credit what
it shows without pulling the whole credits bundle. The per-source `contribution`
sentence stays on the credits page.

`ring_stats` carries the three system-wide figures the Rings tab shows as
stat cards, each present only where a source states one. **Mass** is measured
for Saturn alone (Cassini's Grand Finale weighed the rings against the
planet); everything else is an order-of-magnitude estimate, and Haumea's and
Quaoar's are scaled from ring area rather than observed — which is what
`approximate` and `upper_limit` are for. Jupiter's is the dust, as every mass
read off an optical depth is; estimates that instead count the unseen parent
bodies shedding it reach ~10¹³ kg. Neptune and Chiron have no mass at all: no
source gives one even to an order of magnitude.

**`discovery_year` is the year of the observation**, never the paper. The
small-body rings were announced one to two years after the occultation that
caught them, and dating half the table by publication would put Quaoar's rings
(detected 2021, announced 2023) after Haumea's (2017) when the detections ran
the other way. `method` is the closest thing these systems have to a
visibility scale: Saturn's rings
show in any telescope, Uranus' were caught only because a star blinked behind
them, and Jupiter's took a spacecraft flying past and looking back.

**Thickness** is the main rings', in metres, and exists for two bodies:
Saturn's 5–20 m (NSSDCA's own column, bracketing the per-region figures the
strip generator draws with) and Jupiter's main ring at 100 km. It is the one
dimension the panel's radial chart has no axis for.

`ring_images` are pictures of the *rings*, kept apart from the body's own
`images` (portraits of the planet): they are selected from the "Rings of X"
topic item rather than the body's, and the first opens the Rings tab. Same
shape as an `images` entry, resolving against the same `/v1/images/<file>/`
bundles — including the credit, which rides in the variant's own metadata. Two
of the eight ringed bodies have none, since neither Haumea's nor Quaoar's rings
have an article in any language; the tab and the collection tile fall back to
the ring-plane chart. The same selection is pooled onto the `cat-ring-systems`
page — see `docs/export-format/groups.md`.

`galleries` are the *pooled* shelves: `features` takes one picture of each of
the body's notable surface features, `moons` up to two of each notable moon,
both walked in the ranking those lists already carry and interleaved so a
capped shelf still spans the system. Each picture's `subject` names what it is
of — a `feature_id` under `features`, an `Object.id` under `moons` — which is
what the tile is labelled by and what the viewer links out to. Files already
shown under `images` or `ring_images` are not repeated, and IAU locator maps
are dropped: they are outline drawings, not pictures of the feature. Shelf
sizes are `FEATURE_GALLERY_LIMIT` / `MOON_GALLERY_LIMIT` in
`export/objects/galleries.py`.

### `panoramas`

Surface panoramas taken on the body, from the `space-map-downloads/derived/panoramas` cache built by
`space_map_data.panoramas`. Only products the viewer can place ship: a rover
position, a capture time, a known north and archival sphere geometry. Entries
sort by mission then time, so neighbours in the list are neighbours on the
traverse; one entry per `(time, lat, lon)`, since that triple is the viewer's
URL key. Texture files live under `panoramas/{id}.webp` (equirectangular, left
edge north, azimuth clockwise, transparent where the mosaic never looked) with
a `panoramas/{id}-preview.webp` thumbnail of the observed strip.

```ts
interface PanoramaEntry {
  id: string;
  mission?: string;                   // slug of the traverse (`perseverance`, `curiosity`)
  instrument?: string;
  sol?: number;
  time: string;                       // capture start, ISO 8601 to the second
  time_end?: string;
  lat: number;                        // planetocentric latitude, degrees
  lon: number;                        // east longitude, degrees
  elevation_m?: number;
  title?: string;
  north_offset_deg: number;           // image azimuth of true north, degrees clockwise from the left edge
  azimuth_start_deg?: number;         // image azimuth where the observed span begins …
  hfov_deg?: number;                  // … and the width of the mosaic's frame, which may hold far less; absent without archival coverage geometry
  horizon_deg?: number;               // degrees of azimuth where the sphere's pixels hold the horizon; 340 or more has no real gap, 0 is a ring of ground; a tilted arc reads short
  sphere_percent?: number;            // share of the sphere the mosaic covers
  color?: string;                     // `rgb` | `grayscale`
  distribution?: "non-commercial";    // the sphere's terms stop short of commercial reuse; absent = any use
  credit?: string;
  credit_url?: string;                // the archive's reuse terms
  source_url?: string;                // the archive record the product came from
}
```

`space-map-export --only panoramas` copies the textures, rewrites `panoramas`
on every global bundle in place (set where the cache has some, cleared where
it no longer does) and refreshes the `objects` and `panoramas` version tokens.

### `coverage` and `host_id`

`coverage.windows` lists the clock dates at which the map can place the
object. For a date strictly inside a window, the position file the frontend
loads for that date holds the object, and the row passes the file's validity
window and its own launch or discovery gate. A window edge itself is not
guaranteed. An object with no `coverage` is in no position file, or in one
that can never show it; the frontend must not infer placement from any other
field (`orbit`, `celestrak`, the id prefix).

Bounds are Julian Dates on the scale of the file they come from, the same
numbers the position headers and rows carry: UTC days for the `earth` zone and
for a launch or discovery gate, TDB for chebyshev segments and the probe
block. `null` means the window has no limit on that side.

The export computes the windows from the written position files, as listed in
`metadata.json → position.zones`, not from the database
(`export/position/coverage.py`). The rule depends on how the frontend selects
a file:

| Zone shape | Window of one row |
|---|---|
| `earth` (date labels) | The clock dates for which its snapshot is the nearest label (the earlier one on a tie; the first and last snapshot also serve every date beyond them), cut to the part file's validity window, to the row's launch gate and to the SATCAT `decay_date`. Snapshots that follow each other join into one window. |
| `parted` elements zones | From the row's discovery gate to the end of the file's validity window. Both are usually absent, which gives `[gate, null]` or `[null, null]`. |
| `moons` (chunk index) | The chunk's validity window after the row's discovery gate, joined across chunks. |
| chebyshev zones | Where the body's segments in the chunk for that date cover the clock, after its discovery gate. |
| probe zones | Built by the probes writer from the fit plan, see [probes.md](probes.md). Probes also keep the `start_jd`/`end_jd` envelope and `position_from`. |

An object that ships in more than one zone gets the union. A small body with
a chebyshev overlay thus takes the window of its element row, which carries
it outside the overlay's span.

A window of the `earth` zone that reaches the last snapshot has a `null` end,
unless the object re-entered inside that snapshot's validity window. A later
export can add snapshots without a rewrite of the bundles, so the frontend
clamps a `null` end to the zone's own end (`end_date` plus the validity
slack).

Three cases get no `coverage` although the catalogue knows the object:

- A row with a missing element (an SBDB orbit of condition code 9).
- A satellite in a file that can never show it: it was launched after the
  clock dates its only snapshots serve, or SATCAT dates its re-entry before
  them.
- A craft docked to a station, which is left out of the position files.

A hand-authored object (`extra-<n>`) is in no position file. The frontend
places it from its `orbit` block, so it carries `windows: [[null, null]]`.

### Extrasolar objects (`x-<id>`, `x-<host>-b-<n>`)

An object of the extrasolar catalogue ([extrasolar.md](extrasolar.md)) has an
entry when a Wikidata item with an article in one of the site's languages
names it, or, for a star, when the literature table of the repo
(`constants/stars/literature.py`) gives it a value, or, for a galaxy, when it
is in the galaxy list of the repo (`constants/galaxies/literature.py`). The
entry holds metadata only: no orbit and no coverage, because its place is in
its record, and no catalogue values, which stay in the record tiles and the
planet files under their own terms. Wikidata gives no quantity, spectral type
or distance here.

- A star's id is `x-` and its extrasolar ID. Its Metadata row has `object`.
  A star system is an extrasolar object too, and has an entry when a Wikidata
  item about the system goes to it: an item goes to a star or to a node of a
  system by its classes and its ids (`cross_ids` in
  [extrasolar.md](extrasolar.md)).
  An item of a galaxy, a nebula, a cluster or another object that is not a
  star names none, unless Wikidata also gives it the type of a star or a star
  system. A star with no Wikidata item has a global entry only.
- A galaxy's id is `x-` and its extrasolar ID too. Its Metadata row has
  `object` and the class `galaxy`. Its item is the one that the galaxy list
  names (the Milky Way: Q321), never one that the star list finds.
- A planet's id is `x-<host>-b-<number>`, as its scene id. Its row in the
  planets table has a `wikidata/qid` id and its entry in its system file has
  `object` ([extrasolar.md](extrasolar.md)). Only a planet that the extrasolar
  export serves has an entry.

The global entry holds:

- `id`, `type` (`star`; `binary_star` or `multiple_star` for a node of a star
  system whose Metadata class is `binary star` or `multiple star`, and
  `binary_star` for an `X-ray binary` with bit 3 of its Metadata `mask`;
  `black_hole` for the class `black hole`; `galaxy`;
  `star_cluster` for an ID of Population, `galaxy_group` for one of
  Galaxy group and `nebula` for one of Extended ([extrasolar.md](extrasolar.md));
  or `exoplanet`), `name` (a star or a galaxy: the name of its Metadata row; a planet: its
  global name, see "Names", as in its system file) and `cross_refs.wikidata_qid` when it has an
  item;
- `sitelinks_count`, the item's sitelinks on all Wikimedia projects, as for a
  body;
- `images`, from the item's P18 and the lead images of its Wikipedia
  articles, chosen as a body's are (`space-map-ingest --targets images` keys
  them by QID in `star_images.json`). An image that more than two stars or
  planets would share is left out: it shows a constellation, a cluster or a
  whole planetary system, most often the constellation chart of a Wikipedia
  infobox. A planet also leaves out an image that shows only planets of other
  host stars: Commons names them by `depicts` (P180) or by the Commons
  category (P373) of their item;
- `wikidata.discovery_date` (P575);
- on a star, `references`, the works that the literature table cites for the
  values of the record, by column group: `{"distance": [{"short": "Smith
  2006", "title": "…", "url": "https://doi.org/…"}]}`. A value from a paper
  has the source `literature` in its `*_source` column; the star page cites
  the work beside it. A paper's estimate from an empirical relation is under
  `relation_teff`, `relation_luminosity`, `relation_radius` or
  `relation_mass`;
- on a galaxy of the galaxy list, `references`, the works that the list cites
  for the values of its Redshift row, by column group (`position`, `distance`,
  `w1`, `colour`, `morphology`, `stellar_mass`, `total_mass`,
  `star_formation_rate`). A group can cite two works: the distance of the
  Milky Way has its value from one and its systematic error from another. A
  value of the list has the source `galaxy-literature` in its `*_source`
  column, and `galaxy-literature-claims` on a galaxy of the catalogues that an
  entry of the list adds values to (M 31's `colour`);
- on a galaxy of the galaxy list, `facts`, the values that no table holds
  because no galaxy catalogue gives them (below);
- on a planet with a map, `map_texture_available: true` and the texture keys
  of a body of `systems/{bary}.json`: `tiers`, `texture`, `alternates`, `layers`,
  `clouds`, `night`, `glow`, `specular`, `displacement`
  ([textures.md](textures.md)), as its system file record has them. An artist's impression has `artist_impression: true`
  in each block.

The localized entry holds `name` where the name in that language (see
"Names") differs from the global `name`, which is also the `name` of the
Metadata row of a star and of the system file record of a planet: the app
falls back to it. `labels/x/{lang}.gz` ([labels.md](labels.md)) holds these
names of the stars, galaxies and the other objects that are not planets. It holds `description` and `wikipedia` from
Wikidata, and `aliases`: the names that the page's name replaces (see
"Names"), a planet's label in that language that is not one of its names or
designations nor a name of its star (a nickname, "Osiris"), then the
Wikidata aliases without SIMBAD's `NAME`, `*`, `**`, `V*` or `Cl*` prefix,
each once as names compare (see "Names"). The entry holds these references,
as `EntityRef`:

- `instance_of` (P31), without the generic types, the survey detections
  ("infrared source") and the types of another kind of object ("exoplanet").
  A type that is a spectral or luminosity class, or a direct subclass of one
  ("G-type main-sequence star"), restates a catalogue value and is left out;
- `named_after` (P138), `discoverers` (P61), `discovery_site` (P65) and
  `part_of` (P361);
- `iau_constellation` (P59), the IAU constellation the star lies in. It is not
  `constellation`, which names a satellite constellation. An IAU constellation
  links to its figure in `modern_iau` (`primary_type` `group` with the culture's
  slug, `secondary_type` `figure` with the figure's `slug`, extrasolar.md) under
  the name that page takes. The galaxy of the Sun has none: it is in every
  direction of the sky.

A reference to a star or a planet with an entry links to its page
(`primary_type` `x`) under the name that page takes, and one to an observatory
or a telescope to its page on Earth (nomenclature.md). `space-map-export --only
star-objects` rewrites the star, galaxy and planet entries in the written
bundles, with the bundle counts as they are.

`facts` of a galaxy maps a name to a value:

```ts
facts?: Record<string, {
  value?: number;      // absent for a limit and for a range
  lower?: number;      // the bounds that the works give; `lower` alone is a lower limit,
  upper?: number;      // both bounds with no `value` are a range
  estimate?: true;     // the export works the value out from the values of `references`; no paper prints it. `lower` and `upper` are then the rounded ends of a range, not bounds
  references: Array<{ short: string; title: string; url: string }>;
}>;
```

The names and their units (`FACTS` in `constants/galaxies/literature.py`). A
galaxy has only the facts that its entry in the list gives. The values are
those of the Milky Way. The mass of its central black hole is that of the
object Sgr A* (`black-hole-mass` in `extrasolar.md`):

| Name | Unit | Value | Work |
|---|---|---|---|
| `age` | Gyr | 13, since the old disc began to form; no error | Xiang & Rix 2022 |
| `scale_length` | pc | 2640 ± 130, of the exponential disc | Licquia & Newman 2016 |
| `thin_disc_scale_height`, `thick_disc_scale_height` | pc | 300 ± 60 and 900 ± 180, near the Sun | Jurić et al. 2008 |
| `half_light_radius` | pc | 5750 ± 380 | Lian et al. 2024 |
| `disc_radius` | pc | over 26,000: disc stars are found past this radius (99.7% confidence). A lower limit | López-Corredoira et al. 2018 |
| `bar_half_length` | pc | 5000 ± 200 | Wegg, Gerhard & Portail 2015 |
| `stellar_halo_mass` | solar masses | 1.4 ± 0.4 × 10⁹ | Deason, Belokurov & Sanders 2019 |
| `circular_speed` | km/s | 236 ± 7, at the radius of the Sun's orbit | Reid et al. 2019 |
| `supernova_rate` | per century | 1.63 ± 0.46, core-collapse supernovae | Rozwadowska, Vissani & Cappellaro 2021 |
| `globular_clusters` | count | 157 | Harris 2010 |
| `satellite_galaxies` | count | at least 65. A lower limit | Pace 2025 |
| `planets_per_star` | planets | 1.6 (+0.72, −0.89): bound planets of 5 M⊕ to 10 MJ at 0.5 to 10 AU | Cassan et al. 2012 |
| `free_floating_planets_per_star` | planets | 21 (+23, −13): free-floating or on very wide orbits, 0.33 to 6660 M⊕ | Sumi et al. 2023 |
| `star_count` | stars and stellar remnants | 1 to 2 × 10¹¹. An estimate, a range with no `value` | Cautun et al. 2020, Chabrier 2003 |
| `planet_count` | bound planets | 0.8 to 5 × 10¹¹. An estimate, a range with no `value` | Cautun et al. 2020, Chabrier 2003, Cassan et al. 2012 |
| `orbital_period` | Myr | 212 (202 to 223), of a circular orbit at the Sun's radius. An estimate | Reid et al. 2019 |

No paper counts the stars or the planets of the Milky Way, so the export
estimates them (`extrasolar/sources/galaxies.py`). The range of an estimate
takes each input at the end of its range. Each end is then rounded to the
nearest digit that the inputs support, up or down, so `lower` and `upper` of
an estimate are not bounds: the stars come to 1.06 to 2.06 × 10¹¹ and read 1
to 2 × 10¹¹. The estimates:

- `star_count` is the stellar mass of the Redshift row over the mean mass of
  a star or stellar remnant near the Sun, 0.33 M☉ (0.27 to 0.43): 0.047 ±
  0.004 M☉ pc⁻³ over 0.141 ± 0.021 pc⁻³ (Chabrier 2003, Table 3, disc column,
  without the brown dwarfs). It takes the mix of stars near the Sun for the
  whole galaxy;
- `planet_count` is `star_count` times `planets_per_star`. It counts only the
  planets of that mass and orbit range, so it is a floor;
- `orbital_period` is 2π · R0 over `circular_speed`, with both from one fit:
  8.15 ± 0.15 kpc and 236 ± 7 km/s (Reid et al. 2019, Table 3, fit A5). The
  speed was fitted at that R0, and the period depends on their ratio, so the
  `distance` of the Redshift row, which is of another work, plays no part.
  Only the galaxy of the Sun has it (`sun_orbit_radius` of its list entry).

A count is a range with no `value`, each end to one digit: its inputs do not
support one number. The often quoted 400 billion stars has no paper behind
it. The period has a value, to three digits.

`host_id` goes on an object with no `coverage` when the catalogue says what
it sits at or orbits: the primary of an asteroid moon, the station a docked
craft is docked to (`norad_satcat-<orbit_center_docked_to>`), else the body
SATCAT gives as the centre of the orbit (`naif-399` for `earth`). It is
absent when that centre is not a body (a Lagrange point, an unnamed asteroid,
an escape trajectory) and when the object has no SATCAT row.

## Localized (`objects/{lang}/{bucket}.json.gz`)

Per-language bundles. `bucket = sha256(id)[:4] % N_{lang}` where `N_{lang}`
is that language's count in `metadata.object_bundles`. An object appears in
the language's bundle only when it has text in that language: Wikidata or
Wikipedia data, or a name in that language of its host or of a page it links
to (`parent_name`, `link_names`). The link names of the `events` targets go
only onto an entry that exists for other reasons, as the passes after the
object data do (`mission_member_names`, `probe_names`, …). The binary
`has_localized` column/byte tells the frontend whether
*any* language has data, gating the fetch attempt; on a 404 (locale has no
bundle for this object) the frontend gives up — there is no English fallback
tier.

Each bundle is a JSON object `{ "<id>": LocalizedObjectData, ... }`. Entity
references link to Wikipedia where available.

```typescript
interface LocalizedObjectData {
  name?: string;          // the name in the target lang, from `export/names.py` (see "Names" below). Omitted when the language has none of its own.
  description?: string;
  aliases?: string[];
  instance_of?: EntityRef[];
  discoverers?: EntityRef[];
  named_after?: EntityRef;
  discovery_site?: EntityRef;     // links to the page on Earth where the site has one, as every reference to one of those observatories does
  minor_planet_group?: EntityRef;
  spectral_type?: EntityRef;
  asteroid_family?: EntityRef;
  operators?: EntityRef[];        // merged from Wikidata P137 + CelesTrak, deduped; links to /g/org-<slug>
  constellation?: EntityRef;      // CelesTrak-derived; ROCKET constellations link to /g/lv-<slug> (a spent stage's vehicle), others to /g/const-<slug>
  iau_constellation?: EntityRef;  // extrasolar stars only: Wikidata P59, the IAU constellation the star lies in
  bus?: EntityRef;                // CelesTrak-derived; links to /g/bus-<slug>
  manufacturer?: EntityRef;       // CelesTrak-derived; links to /g/org-<slug>
  launch_vehicle?: EntityRef;     // Wikidata P375; links to the family /g/lv-<slug> for both family QIDs and known specific configurations (name stays the variant, e.g. "Atlas V 401"), else a plain Wikipedia ref. Without P375, the version the GCAT launchlog names
  launch_site?: EntityRef;        // CelesTrak-derived takes precedence over Wikidata P1427
  developer?: EntityRef[];
  funder?: EntityRef[];
  country_of_origin?: EntityRef[];
  launch_contractor?: EntityRef[];
  part_of?: EntityRef[];          // Wikidata P361; QIDs already shown via a CelesTrak-derived field (constellation, bus, launch_site, operators, manufacturer) are dropped
  ring_features?: Record<string, {  // same keys as the global `ring_features` map; only the features this locale has anything for
    name?: string;                  // Wikidata label in this language. Never present for `en`: the catalogue name is the English name, and Wikidata's English labels are translations of the fr/it article titles ("Huygens Division" for the IAU's Huygens Gap)
    extract?: string;               // Wikipedia lead extract; absent when the locale has no article
    url?: string;                   // article URL
  }>;
  ring_system?: {                   // the "Rings of X" article — the ring panel's opening blurb. Unlike the individual features, all four exist in every shipped language
    name?: string;
    extract?: string;
    url?: string;
  };
  interior_page?: {                 // "Internal structure of X" — the Structure tab's interior blurb. 10 bodies, 7 of them Italian-only
    extract: string;                // always set: an article whose intro extract comes back empty is dropped rather than shipped as a bare link
    url?: string;
  };
  atmosphere_page?: {               // "Atmosphere of X" — the Structure tab's atmosphere blurb. 17 bodies, 12 with an English article
    extract: string;
    url?: string;
  };
  wikipedia?: {
    extract?: string;
    description?: string;
    url?: string;        // URL
  };
  notable_moon_names?: Record<string, string>; // notable-moon Object.id → localized label, only where it differs from the global name
  notable_moon_descriptions?: Record<string, string>; // notable-moon Object.id → localized Wikidata short description, for the planet-page moon lineup hover tooltip
  notable_feature_names?: Record<string, string>; // notable-feature "<body_id>:<feature_id>" → localized label, only where it differs
  notable_satellite_names?: Record<string, string>; // featured-satellite id-or-slug → localized label, only where it differs
  fragment_names?: Record<string, string>;     // fragment Object.id → localized label, only where it differs from the global name
  mission_member_names?: Record<string, string>; // mission-member Object.id → localized label, only where it differs from the global name
  probe_names?: Record<string, string>;        // probe Object.id → localized label, only where it differs from the global name
  body_names?: Record<string, string>;         // Object.id → localized label for the bodies a system's probe rows name in `visits`
  parent_name?: string;   // moons only: the host's name in this language, where it differs from the global `parent_name`
  // The pages that this page links to by name, keyed by the page id of the
  // link: the Object.id of an object, the slug of a group. Each value is the
  // name in this language where it differs from the `name` of the link in
  // the global entry. Covers `fragment_of`, `mission`, `part_of_mission`,
  // `carried_by`, `model_source.mission`, the moons of `ring_features` and
  // the targets of `events`. A key can have no link on the page (a carried
  // craft whose own record covers its ride); a consumer reads only the keys
  // of the links it shows.
  link_names?: Record<string, string>;
}

interface EntityRef { name: string; short_name?: string; wikipedia?: string; }
```
