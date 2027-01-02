# Group detail files

Aggregation entities behind `/g/<slug>` pages (constellations, launch vehicles,
organizations, launch sites, countries, orbit classes, small-body flags, IAU
surface-feature types, star families, planet families, galaxy families,
nebula families, the constellations of the sky and the sky cultures). The group type `constellation` is a satellite
fleet; a constellation of the sky is `sky_constellation`.
Every group type's slug carries a type prefix (`const-`, `lv-`, `org-`, `site-`,
`bus-`, `country-`, `class-`, `flag-`, `cat-`, `comet-family-`, `ft-`, `star-`,
`planet-`, `galaxy-`, `nebula-`, `sky-`, `culture-`) so slugs never collide across types and a slug's type is
recognizable on sight. A launch vehicle (`lv-<slug>`) merges a rocket's spent stages tracked in orbit (the
former ROCKET `const-` page) with its GCAT launchlog history; `UPPER_STAGE`
constellations stay `const-`. Earth orbiters split across two category pages by
object type: working payloads under `cat-satellites`, spent stages and breakup
fragments under `cat-debris` (whose children are the curated breakup clouds).
`cat-rockets` holds the `lv-` families and the roll-up of the whole launch log.
`cat-spacecraft` is the parent of these and of `cat-probes`, and also lists the 12
`lv-` families with the most payloads, `n` being the payloads; it counts satellites,
debris and probes, lists the probes as its notable members and repeats
`cat-debris`'s sources. Its lineup is the 20 most-linked craft and rockets, one
per model bundle: `craft_members` holds the craft and `craft_rockets` the rocket
bundles. The `class-` orbit zones are shared — they're regions of
space, not fleets, so they hold both. An organization
(`org-<slug>`) is the merged company/agency entity that subsumes the former
operator and manufacturer roles; its roles are surfaced as tags rather than
separate pages. Group bundles use the **same hash-bucketing scheme as object
bundles** (sha256 first-4-bytes BE, mod N) so the frontend reuses
`hashBucket` for slug → bundle resolution.

Bucket counts ship in `metadata.json` under `group_bundles` as
`{ global: N, <lang>: N, ... }`. Target bundle sizes: `K_global = 1000`,
`K_localized = 600`. Source: `data/src/space_map_data/export/groups/`.

## `groups/__index__.json`

Small, **ungzipped** map written once. Loaded eagerly to validate
`/g/<slug>` URLs and render group listings without a bundle fetch:

```typescript
interface GroupIndexEntry {
  type: GroupType;            // "constellation" | "launch_vehicle" | "organization" | "launch_site" | "bus" | "country" | "orbit_class" | "small_body_flag" | "split_comet" | "mission" | "feature_type" | "star_family" | "planet_family" | "galaxy_family" | "nebula_family" | "sky_constellation" | "sky_culture"
  applies_to: GroupCategory;  // "earth_sat" | "small_body" | "probe" | "category" | "surface_feature" | "star" | "planet" | "galaxy" | "nebula"
  n: number;                  // member count (surface features on a feature_type group, stars on a star_family group, planets on a planet_family group, galaxies on a galaxy_family group, nebulae on a nebula_family group)
  code?: string;              // feature_type groups only: the 2-letter IAU descriptor code (slug ↔ code without a duplicated table)
}
// File body: Record<slug, GroupIndexEntry>
```

## Global (`groups/__global__/{bucket}.json.gz`)

Written for every group. `bucket = sha256(slug)[:4] % N_global`. Each
bundle is a JSON object `{ "<slug>": GlobalGroupData, ... }`.

A `NotableEntry` is a denormalized record for the detail-page strip + list,
shared by group `notable_members` and object `notable_moons`:

```typescript
interface NotableEntry {
  name: string;                     // global name from `export/names.py`, as on the member's own page; on `cat-satellite-systems` the planet's name, kept for deployed clients, which add " system" themselves
  system_name?: string;             // `cat-satellite-systems` only: the global name of the system's page ("Jupiter system"); per-language names in LocalizedGroupData.member_system_names
  id?: string;                      // full Object.id; route /<type>/<id> (e.g. spkid-2000004, naif-502). Absent on group entries
  group?: string;                   // group slug; route /g/<slug> instead of an object (featured constellations in notable_satellites). With `feature_id`: the group whose page stands in for the feature's own; route /g/<slug>, framed on the feature
  feature_id?: number | string;     // feature id, an IAU number or a slug (feature_type groups); `id` holds the host body — route /<type>/<id>/f/<feature_id>. Label/description overrides key on "<id>:<feature_id>"
  diameter_km?: number;             // equivalent-sphere diameter (members) / mean diameter of `radii` (moons, dwarf planets) / equatorial diameter of a measured radius (exoplanets, 4 significant digits)
  mass_kg?: number;                 // body mass, the object bundle's `mass_kg` (category body members)
  mass_source?: string;             // with `mass_kg`, the object bundle's `mass_source`, `mass_reference`, `mass_nominal` and `mass_system`
  mass_reference?: string | { title: string; url: string };
  mass_nominal?: true;
  mass_system?: true;
  radii?: { a: number; b: number; c: number; source?: "literature" | "pck" | "occultation" | "photometry" | "ssodnet" | "astersat" | "johnston" | "wikidata"; reference?: { title: string; url: string }; nominal?: true }; // semi-axes km, body-fixed X/Y/Z (equatorial a, polar c), the object bundle's `radii`. `source` is absent for a measured PCK shape; `reference` names the work of a paper size or a fitted ellipsoid; `nominal` as the bundle's `radii_nominal`. Absent where SBDB's diameter is the best size (it is then `diameter_km`)
  estimated_diameter_km?: number;   // exoplanets: diameter of the catalogue's estimated radius, when it has no measured one (4 significant digits)
  pole?: { ra: number; dec: number; source?: "lightcurve" | "occultation" }; // IAU J2000 pole RA/Dec (deg); the lineup's true axial tilt. `source` is present only when the pole isn't the PCK's — small-body members tilt on DAMIT lightcurve poles, which the footer credits to DAMIT rather than to the IAU/NAIF
  albedo?: number;                  // SBDB geometric albedo (small bodies only); see `color`
  spec?: string;                    // SBDB taxonomic type, SMASS else Tholen (small bodies only); see `color`
  color?: string;                   // #rrggbb surface colour, as on the object: a measured hue at a luminance of the V-band geometric albedo (objects.md, "Surface colour"). Absent → frontend generic tint
  geometric_albedo?: number;        // V-band geometric albedo, as on the object: planets and moons, and small bodies whose hex cannot hold it; can be above 1
  lunar_weight_scale?: number;      // factor on the lunar weight of the ground, as on the object
  date?: string;                    // YYYY-MM-DD or YYYY, shown as the year of the row (moons omit it). A small body: the MPC's discovery date, else the earliest Wikidata P575 (`-YYYY-MM-DD` before the Common Era), else SBDB's `first_obs`. An exoplanet: its discovery year. A `probes` entry: the probe's launch. A surface feature: the approval of its name
  visits?: {                        // `probes` entries only: the members this probe reached, latest arrival first, uncapped
    id: string;                     // member Object.id; per-language label overrides in LocalizedGroupData.body_names
    name: string;                   // the member's global name (`export/names.py`)
    arrival: string;                // ISO date of the first event at that member
    end?: string;                   // departure or end of mission there; absent while the visit is ongoing
  }[];
  model?: string;                   // model bundle slug (v1/models/<slug>/); lineup renders the mesh instead of a sphere. A body's shape model, or — when `length_m` is beside it — the spacecraft model that is the member itself
  length_m?: number;                // spacecraft members only: the model bundle's high-tier `scale_meters`, its mesh's longest real dimension, everything the mesh draws included. The size the lineup scales the mesh by, and its presence is what marks the member as a craft. Set from Object.model_name, so the lineup draws the same mesh the map does
  body_length_m?: number;           // spacecraft members only, and only when it differs: the craft body inside `length_m`, booms and wire antennas excluded (the bundle's `body_span_ratio` applied). The size the lineup places the craft on, so a boom overhangs its slot instead of shrinking the craft to fit
  texture?: boolean;                // v1/textures/<id>/ surface map exists; explicit false ⇒ lineup skips the fetch. Absent only on pre-flag bundles (and mission/fragment strips), which the lineup still probes
  ring_mass?: RingMass;             // mass of the member's *rings*, not the member; `cat-ring-systems` only, and only for the six systems a source puts a figure on. Same shape as the object bundle's `ring_stats.mass` (see objects.md)
  // Structure & Activity pages: the figure that page's chart ranks its members
  // by. Each is set only on its own page's members — the collections are
  // bodies-carrying-a-property, and the property is the chart.
  ocean?: Ocean;                    // `cat-oceans` only; 8 bodies
  atmosphere_pressure?: Pressure;   // `cat-atmospheres` only; on all 20 members — a published pressure is what makes a body one. Same shape as the object bundle's `atmosphere.pressure` (see objects.md)
  // What the member's tile draws instead of a photograph: two photographs of
  // icy moons are two grey discs, while their cutaways are a 375 km ocean and a
  // 132 km one. Trimmed to what a 44 px drawing uses — no labels, no scale, no
  // citations; a reader who wants those is one click from the body's own
  // Structure tab. ~11 KiB across both pages before gzip.
  cutaway?: InteriorLayer[];        // `cat-oceans` + the three heat pages; the layer stack, geometry + phase + one material each
  limb?: MemberLimb;                // `cat-atmospheres`; 17 of the 20 members
  activity?: MemberActivity;        // `cat-volcanism` / `cat-tectonics` / `cat-magnetic-fields` / `cat-tidal-heating`
  radiation?: MemberRadiation;      // `cat-radiation` only; on all 7 members. `kind` and the figure, nothing else:
                                    // the object bundle's `radiation` block (see objects.md) also carries the works,
                                    // the belt's extents and a note naming what dominates, all of them prose or
                                    // geometry a row has no room for. `kind` decides which of the page's two charts
                                    // the row draws on and which reading hangs off its figure.
  thumbnail?: { file: string; label: "s" | "m" | "xl"; ext: string }; // smallest emitted variant, same picker as search cards
}
```

```typescript
// The body's ocean, as one row of the cat-oceans chart. Only the `ocean` layer
// role qualifies: Titan also has `sea`, 100 km higher and made of liquid
// methane, and the page names those in prose rather than charting them as water.
interface Ocean {
  // Geometry off the same layer radii the Structure tab's cross-section draws
  // — the layer's own outer radius against its floor (its `base_radius_km`, or
  // the next layer's top), times `area_fraction` where it is a patch rather
  // than a shell. Computed here so the chart and the cross-section cannot
  // disagree, and because nobody publishes all eight.
  volume_km3: number;
  thickness_km: number;
  // Under something — true on all but Earth's, which is the point of the page.
  subsurface: boolean;
  mass_fraction?: number;           // of the whole body; absent where the source gives geometry but no mass
}
```

```typescript
// A tile-sized limb. `structure` is absent on the bodies with no named boundary
// anywhere — the tenuous exospheres, Mercury's and the Moon's, half the page —
// which draw one graded shell in the right colour instead: it says there is air
// and what it looks like, and claims no structure nobody has measured.
interface MemberLimb {
  // Normalized shares, descending. Here only because the sky's colour is keyed
  // off what the air is mostly made of.
  species?: { formula: string; share: number }[];
  structure?: {
    datum: "surface" | "one_bar" | "photosphere";
    // Role and height only — the labelled chart's temperatures, pressures,
    // spans and notes stay on the object bundle.
    layers: { role: string; top_km?: number }[];
  };
}
```

```typescript
// One row shared by the three heat pages, because a body is usually on more
// than one of them and the three constants tables are three views of one
// question — is there heat left inside, and does it reach the surface.
// Headline values only: the published widths, qualifiers and citations that
// ride on the object bundle's `activity` have no room in a collection row.
interface MemberActivity {
  volcanism?: {
    kind: "silicate" | "cryo" | "both" | "none";
    status: "active" | "probable" | "suspected" | "dormant" | "extinct" | "none";
    endogenic_power_w?: number;       // 2 of 15 members
    youngest_activity_years?: number; // 6 of 15
    known_centres?: number;           // 3 of 15
  };
  // `cat-tectonics` ranks on these two: 10 of volcanism's 15 members have a
  // published style, and the page lists only those. There is no number
  // anywhere in tectonics — a style and a status is the whole record.
  tectonics?: { style: string; status: string };
  tidal?: { role: string; raised_by: string; power_w?: number };  // power on 3 of 11
  magnetism?: {
    kind: "dynamo" | "induced" | "remanent" | "none";
    // A surface field is what makes a body a member of `cat-magnetic-fields`,
    // so it is on all 11 of them. Venus and the three Jovian moons with induced
    // fields have none published and are not listed.
    surface_field_t?: number;         // 11 of 11 members
    dipole_moment_a_m2?: number;      // 8 of 11
    dipole_tilt_deg?: number;         // 7 of 11
    // A non-detection's bound rather than a measurement — Titan's field is how
    // tightly nobody found one. Never plotted; the row prints it as "< x".
    surface_field_t_upper_limit?: true;
    dipole_moment_a_m2_upper_limit?: true;
  };
}
```

An `InteriorLayer` under `cutaway` carries `role`, `outer_radius_km`, and only
the optional `base_radius_km` / `area_fraction` / `state` / `phase` / `diffuse`
that are set, plus a one-entry `composition` — the cutaway's colour keys off the
dominant material alone. Same field names as `interior.layers` in objects.md, so
one renderer draws both.

```typescript
interface GlobalGroupData {
  slug: string;
  type: GroupType;
  applies_to: GroupCategory;
  member_count: number;
  // Earth-orbiter groups only: the `cat-` slug the breadcrumb climbs to.
  // `applies_to` can't say — `cat-satellites` and `cat-debris` share `earth_sat`.
  // Rockets (`lv-`) go to `cat-rockets`, breakup clouds to `cat-debris`, every
  // other earth-sat group (fleets, operators, launch sites, orbit zones) to
  // `cat-satellites`.
  parent_category?: string;
  // IAU-named members; present (when > 0) on asteroid orbit_class groups and
  // the Asteroids category — asteroids are only ~1.7 % named. Comets are
  // omitted: they all carry a designation, so named/total is meaningless.
  named_count?: number;
  wikidata_qid?: string;
  url?: string;                     // Fallback external URL when no Wikidata QID
  website?: string;                 // Wikidata P856
  categories?: SatelliteCategory[]; // Constellation-only; top-level use cases (communications, navigation, ...)
  orbit_classes?: string[];         // Constellation-only; the zone slug(s) it calls home, so it lists among that zone's members
  roles?: ("operator" | "manufacturer")[]; // Organization-only; role tags shown as header badges

  // Earth-sat groups (constellation / organization / launch_site / country).
  // Computed from SATCAT; absent on small-body groups. Also present on the
  // Satellites and Debris categories, each summed over the primary shape
  // classes (LEO/MEO/...) for its own side of the payload/debris split.
  launch_histogram?: Record<string, number>;  // year string → count, sorted ascending
  first_launch_date?: string;                 // Earliest SATCAT launch_date among members (ISO date string)
  active_count?: number;                      // Members with ops_status operational/partial/extended and no decay
                                              // Also on cat-satellites, summed over the primary shape classes.
                                              // Not on cat-debris: the few fragments SATCAT still calls
                                              // operational are a data lag, not a fact about the population.
                                              // On cat-rockets, the families that flew in the last two
                                              // calendar years of the launch log.
  decayed_count?: number;                     // Members with a SATCAT decay_date. Absent on the zone (class-)
                                              // and category pages: that scan counts current occupancy only.

  // Launch-vehicle groups (lv-<slug>) only. Computed from the GCAT launchlog,
  // not SATCAT — so launch_histogram + first_launch_date above are overridden
  // with the full launch history (the satcat figures only see spent stages
  // still catalogued in orbit; active_count / decayed_count keep that view).
  // Launches dedupe by GCAT launch_tag; payloads are the raw per-object rows
  // (many share one launch). Outcome from GCAT Launch_Code char 2 (S/F).
  // cat-rockets has the same fields, except `payload_count`, `variants` and
  // `reusable_vehicles`, over every launch, also those of a vehicle with no family.
  launch_count?: number;                      // Distinct launches (also emitted on site- groups, see below)
  payload_count?: number;                     // Payload rows across all launches
  success_count?: number;                     // Launches with a success outcome
  failure_count?: number;                     // Launches with a failure outcome
  failure_histogram?: Record<string, number>; // The launches of launch_histogram that failed, by year
  last_launch_date?: string;                  // Latest launch date (ISO string)
  variants?: {                                // Per-variant breakdown, most-launched first (top 48, paginated)
    name: string;                             // GCAT lv_type, or its version ("Falcon 9 Block 5") — also the join key into LocalizedGroupData.variant_refs
    n: number;                                // Distinct launches of this variant
    launch_mass_t?: number;                   // lv.tsv specs, present when GCAT records them
    leo_capacity_kg?: number;                 // Payload of the fully expended vehicle; absent where only a reusable figure is published (Starship)
    gto_capacity_kg?: number;                 // Same rule
    thrust_kn?: number;
    length_m?: number;
    body_length_m?: number;
    diameter_m?: number;
  }[];
  reusable_vehicles?: {                        // Top individual reusable vehicles by flights (top 40, paginated); Shuttle orbiters + Falcon cores
    name: string;                             // Vehicle id + display: orbiter name ("Discovery") or Falcon core serial ("B1067"); join key into LocalizedGroupData.reusable_vehicle_refs
    n: number;                                // Flights flown by this vehicle
    first_flight?: string;                    // ISO date of first/last flight
    last_flight?: string;
  }[];

  // Launch-site groups (site-<slug>) only. Position and pads come from GCAT's
  // sites.tsv / lp.tsv, bridged to the SATCAT site code that drives membership
  // by a curated map (constants/earth_sats/launch_sites.py `gcat_sites`) — the
  // two catalogues carve the world up differently, so one SATCAT site can span
  // several GCAT ones (the Eastern Range covers Canaveral, Kennedy and the
  // commercial pads alike). Absent for the mobile platforms and air-launch
  // release boxes, which have no fixed position; a site can also have pads but
  // no point of its own, so treat the two as independent.
  // There is deliberately no range-level coordinate. A SATCAT site names a
  // range, not a place, so any single pin would be one of the GCAT sites below
  // picked arbitrarily — and a misleading one: Canaveral's point is 18 km from
  // LC39A, Baikonur's 28 km from Gagarin's Start. Place the sites, or the pads.
  gcat_sites?: {                              // The GCAT places this SATCAT range covers, busiest first.
                                              // Usually one; the Eastern Range has three (Canaveral, Kennedy,
                                              // the commercial pads), Wallops three, Vandenberg two.
    code: string;                             // GCAT unified site code, e.g. "CC", "KSC"
    name?: string;                            // GCAT full name. Absent if GCAT has no row for the code.
    qid?: string;                             // Wikidata entity, from the curated constants/earth_sats/gcat_qids.py
                                              // table — no property carries a GCAT code. Absent for most places:
                                              // Wikidata has an entity for a few hundred of GCAT's several thousand.
    lat?: number;                             // This place's own point. Absent for the sea and airspace areas
    lon?: number;                             // GCAT declines to place.
    error_deg?: number;                       // GCAT's uncertainty on this point. Still coarse for a big site
                                              // (0.05° at Canaveral) — a pad is the precise figure.
    launches: number;                         // Distinct launchlog launches from this place, deduped by launch_tag.
                                              // Sums to launch_count across the range.
    pads?: {                                  // Every pad GCAT gives a position for here, busiest first
      code: string;                           // GCAT launch-point code, e.g. "LC39A"
      name: string;                           // GCAT full name, e.g. "Launch Complex 39A, NASA Kennedy Space Center"
      lat: number;                            // Degrees; pads are typically good to a few metres
      lon: number;                            // Degrees, east-positive
      launches: number;                       // Distinct launches from this pad. Zero is common and real: GCAT
                                              // names a pad for the site but not per launch for some countries.
      feature_id: string;                     // The pad as a surface feature of Earth (nomenclature.md), e.g.
                                              // "cape-canaveral-lc39a". Svobodny's pads are those of Vostochny.
      qid?: string;                           // Wikidata entity, curated. Several GCAT pads can share one where
                                              // GCAT is the finer catalogue (Wallops' LA2 launchers are one item).
    }[];
  }[];
  pad_count?: number;                         // Pads GCAT lists across the range, including ones it cannot place
                                              // (so it can exceed the summed gcat_sites[].pads.length)

  // Small-body groups (orbit_class / small_body_flag).
  // By the year of the MPC's discovery date for a numbered asteroid, else of
  // the earliest Wikidata P575, else of SBDB's `first_obs`, the start of the
  // orbit's arc; the Dwarf Planets category counts by the same date. A comet
  // seen before the Common Era is in `listed_discoveries` instead.
  // Rows without a date are excluded from the histogram but
  // still count in member_count. NEO/PHA flags overlap with the orbit
  // class an object belongs to, so the same row contributes to multiple
  // small-body histograms. Also present on the Asteroids and Comets
  // categories, summed over their constituent orbit classes (flags excluded).
  // The Planets category and each planet- family count their served
  // exoplanets by discovery year, a family its published and its estimated
  // members alike; the Solar System planets are left out (most have no
  // year, and Uranus and Neptune would stretch the axis back to 1781: they
  // are in `listed_discoveries` instead). The
  // Planetary Systems category counts each host by the year its first planet
  // was found; the Solar System has none. A compact star- page below the
  // root counts its members, published and estimated, of the X-ray binary
  // rows by `discovery_year` and of the ULX rows by the year of
  // `first_detection`; the compact-object page has none. Other stars and
  // galaxies carry no discovery year, so the Stars, Star Systems, Galaxies,
  // the other star- pages and the galaxy- pages have no histogram.
  discovery_histogram?: Record<string, number>;  // year string → count, sorted ascending
  // Discoveries named below the histogram rather than counted in it, earliest
  // first: Uranus and Neptune on the Planets category and on their planet-
  // families, and on each page that counts them the comets seen before the
  // Common Era (Halley), whose `year` is negative.
  listed_discoveries?: {
    id: string;    // Object.id
    name: string;  // the global name (`export/names.py`); per-language names in LocalizedGroupData.body_names
    year: number;
  }[];

  // Biggest member by diameter; absent when nothing has a measured size.
  // Present on orbit_class groups, flag-neo/flag-pha, and the Asteroids /
  // Comets / Planets / Dwarf planets / Moons categories. The small-body ones
  // inherit the largest of whatever classes partition them, measured from
  // SBDB; the major-body categories rank the PCK radii the renderer uses and
  // report 2 × the mean of the three axes.
  largest_body?: {
    name: string;        // the body's global name (`export/names.py`); per-language names in LocalizedGroupData.body_names, keyed by Object.id
    diameter_km: number; // equivalent-sphere diameter
    primary_type: "object";
    primary_id: string;  // Object.id → /<type>/<id>, also for a small body (Ceres is naif-2000001)
  };

  // PHA member count for orbit_class groups and the Asteroids category;
  // absent when 0 and on flag-pha itself (self-link suppressed). NEO is
  // intentionally not shipped — by definition it's 100 % on IEO/ATE/APO/AMO
  // and 0 % on every other class.
  pha?: { n: number; primary_type: "group"; primary_id: "flag-pha" };

  // Top 20 members picked at export time, ordered by
  // (image_available, sitelinks_count, diameter desc, H asc, spkid).
  // Present on small-body orbit_class groups, flag-neo/flag-pha, the Asteroids
  // (dwarf planets excluded) + Comets categories, and every earth-sat zone
  // (earth_orbit_class) — where the list is sitelink-ranked and mixes in member
  // constellations (carrying `group` instead of `id`). Denormalized so
  // the strip + members list render without per-object bundle fetches.
  // Names are the English Wikidata label (matching object bundles), with
  // per-language overrides in LocalizedGroupData.notable_member_names.
  // Shares the NotableEntry shape with GlobalObjectData.notable_moons.
  // On a `split_comet` group (slug `comet-family-<pdes>`) these are the
  // family's fragments — the parentless counterpart to the `fragments` list a
  // catalogued parent comet carries on its own object page. On a `mission`
  // group (slug `mission-<slug>`) these are the mission's craft, primary first.
  // On the `cat-dwarf-planets` / `cat-moons` category pages these are the
  // bodies the lineup hero renders, by prominence. On `cat-planets` they are
  // every planet as the planet family pages rank them (see Planets, below);
  // the lineup hero takes `solar_members`.
  // On `cat-ring-systems` these are every body the ring catalogue covers, in
  // its curated order (the four giants outward, then the four small bodies);
  // the page tiles them onto their Rings tabs and charts their `ring_mass`
  // against each other. They are counted by their own categories too, so the
  // tally stays out of the `cat-solar-system` total.
  // On the Structure & Activity children these are the bodies the constants
  // hold a *figure* for, ranked by the one the page charts: pressure
  // descending, ocean volume descending, surface field descending. A body the
  // property is known of but unmeasured is not a member — it would print
  // "Unknown" or the kind of field where every other row has a number. That
  // drops the four exospheres from `cat-atmospheres` (24 → 20) and Venus plus
  // the three induced-field Jovian moons from `cat-magnetic-fields` (15 → 11).
  // `cat-volcanism` and `cat-tidal-heating` keep every body: their rows fall
  // back to a status rung and a role, which are what their sources commit to.
  // `cat-radiation` needs both halves — a characterised environment *and* a
  // figure (14 → 7). Without the first, the cosmic ray field answers for every
  // airless rock in sunlight and the page becomes several hundred asteroids
  // ranked by distance from the Sun; without the second, seven rows read
  // "worst in the solar system" beside six numbers. Ranked by dose across both
  // mechanisms, though the page charts them separately.
  // `cat-tectonics` is the sixth child, split out of Volcanism & Tectonics
  // because the two were not the same size — volcanism is 15 bodies and five
  // fields, tectonics 10 and two, so tectonics had been a suffix on the other's
  // rows. It ranks by status rung then style, so the five ice shells sit together.
  // Like the ring systems they are counted by their own categories too, so the
  // tallies stay out of the `cat-solar-system` total, and
  // `cat-structure-activity` counts the union of its children rather than the sum.
  // On a `feature_type` group (slug `ft-<slug>`) these are surface features
  // (carrying `feature_id` beside their host body `id`), ranked by the
  // launches (launch sites only), then its own Wikidata sitelink count, then
  // diameter. One with no page of its own has `group` too: launch sites. A range
  // has the thumbnail of its group; a place in one has none.
  notable_members?: NotableEntry[];
  // Launch vehicles only: the spacecraft it launched (top 20, probes included),
  // ranked as `notable_members`, which here are its spent stages. The page lists
  // these in place of the stages, and search holds the rest (`object.launch_vehicle`).
  // Absent when no payload has a page (Fregat, an upper stage): the page lists the stages.
  notable_payloads?: NotableEntry[];

  // Probes sent to anything in this collection, latest arrival first, each
  // carrying the members it reached in `visits`. Read off the same curated
  // events as a body's own `probes` list (objects.md), one collection out, so
  // a probe that reached several members appears once. Set on the small-body
  // orbit classes, the `cat-asteroids` / `cat-comets` roll-ups over them, the
  // NEO/PHA flags and the split-comet families — absent where nothing has been
  // sent. The Sun-Earth libration zones say the same thing through
  // `notable_members`: no object sits at L1/L2, so their probes *are* the
  // membership.
  probes?: NotableEntry[];
  probe_count?: number;             // present iff `probes` is

  // Feature-type groups (ft-<slug>, one per type with a page) only. Computed
  // over the same features the map and search index carry (matched to a body,
  // with a position and a type code), so member_count is the feature tally. A
  // type the IAU defines but the current gazetteer doesn't use still gets a
  // page, with these fields absent. The types on Earth have no size and no
  // approval dates.
  source?: 'iau' | 'gcat' | 'telescopes';     // Who lists the features of the type (nomenclature.md)
  body_count?: number;                        // Distinct bodies carrying this feature type
  feature_bodies?: {                          // Bar-chart rows, most features first — every body the type appears on (paginated)
    name: string;                             // the body's global name (`export/names.py`); per-language overrides in LocalizedGroupData.body_names
    n: number;                                // Features of this type on that body
    primary_type: "object";
    primary_id: string;                       // Object.id; route /<type>/<id>
  }[];
  largest_feature?: {                         // Biggest example by measured diameter; absent when none is measured
    name: string;                             // IAU feature name in the IAU spelling (`export/names.py`); other languages in LocalizedGroupData.largest_feature_name
    diameter_km: number;
    primary_type: string;                     // host body id type ("naif")
    primary_id: string;                       // host body id value; route /<type>/<id>/f/<secondary_id>
    secondary_type: "feature";
    secondary_id: string;                     // feature id
  };
  first_approval_date?: string;               // Earliest IAU name-approval date among the features (ISO date)
  last_approval_date?: string;                // Latest IAU name-approval date (ISO date)
  approval_histogram?: Record<string, number>; // Approval year string → count, sorted ascending
  median_diameter_km?: number;                // Typical size of the landform; absent when under 5 members
                                              // — or under half of them — carry a measured diameter

  // `cat-surface-features` (the browse node above the ft- pages) only. Its
  // member_count is the tally of the features of all types with a page, `body_count` above
  // spans every type, and `approval_histogram` sums every type's approvals.
  feature_type_count?: number;                // Types with at least one feature (= its child chips)
  feature_families?: {                        // Curated families of types (constants/nomenclature/families.py), narrative order
    key: string;                              // family key; the frontend localizes it (`feature_family_<key>`)
    n: number;                                // features across the family's types
    types: string[];                          // ft- slugs, most-populated first; unused types are omitted
  }[];
  naming_origins?: {                          // Name etymology (IAU `ethnicity`), most-named first, top 60 — the tail is one-offs
    name: string;                             // IAU-supplied English label ("Germany", "Greek", …); not localized
    n: number;
  }[];

  // Star families (star-<family>, one per family of the extrasolar export's
  // Metadata `families` and `compact_families` masks) only. The counts are
  // the served extrasolar export's `metadata.json` `families` and
  // `compact_families` entries, read under the export's shared
  // lock, so the pages count what the site serves; with no export served they
  // are absent and the page has its text only, and a served export without
  // `families` or without `families.json` stops the tier. member_count is
  // their sum: the two masks of a star never share a family. The Sun is in no
  // catalogue of that export, so it adds one published star to each family of
  // its spectral type (`SUN_SPECTRAL_TYPE` in `constants/stars/families.py`).
  // `notable_members` (top 20, `id` = `x-<id>`, or `naif-10` for the Sun) are
  // the stars that a *published* family puts here: first the stars with a
  // Wikipedia article in one of the site's languages and the Sun, most
  // sitelinks first; then the stars of the family in the export's
  // `families.json` (extrasolar.md) that are not listed yet, brightest first.
  // So a family with fewer than 20 published stars lists them all, except a
  // held star with no magnitude in a star family, which `families.json`
  // leaves out. A star
  // with an entry takes its Wikidata entity and pictures from that entry; a
  // star without one has the `name` of its Metadata row, no thumbnail and no
  // localized name. A star entry has no `diameter_km` and no `date`; the
  // Sun has its lineup fields. `galleries` has a shelf for each listed star
  // that has pictures. `child_groups` (localized) lists the families it
  // contains that have stars, most stars first; a page of the compact tree
  // lists every family it contains, also one with no stars, so the tree is
  // whole with no export served. The root family `classification` has no
  // page: `cat-stars` is above every star family without another parent. The
  // root of the compact objects, `star-compact-object`, has a page with no
  // parent family; `cat-astronomical-objects` lists it in `child_groups`.
  // The Stars page's member_count is every star (`objects.star.count` of
  // metadata.json, with no node of a star system) and the Sun, and its
  // `published_star_count` and `estimated_star_count` are the root family's,
  // the classified stars.
  // `notable_members` are the 20 best-known stars with a published family.
  // A star listed here or on a family page, with a known size, also has `radii` (a = b = c, km, three
  // figures, rounded once from the Metadata value): its Metadata `radius` in the
  // extrasolar export, with `source` (its `radius_source`) and the `reference`
  // to credit: the paper of a `literature` radius (of the star's literature
  // cross-id, else of a held star's pair, else of the point whose measurement
  // the held star takes), the paper of a `literature-relation` estimate (of
  // the star's literature cross-id, else of the point that the held star
  // stands for), JMDC, the planet catalogue, or Gaia DR4; a radius that none
  // of these traces has no `reference`. It then has
  // `teff` (`host_teff`, else `teff_gspphot`, else a held star's `star.teff`)
  // and `bp_rp` as the render tree takes it, where it has them.
  // Its diagram is `groups/__star_plot__.json.gz` (Kind scatter plots, below).
  parent_families?: string[];       // the star-, planet-, galaxy- or nebula- pages of the families that contain this one; the breadcrumb takes the first; `cat-stars`, `cat-planets`, `cat-galaxies` or `cat-nebulae` on a family without a parent family
  family_tree?: "classification" | "compact-object"; // star- pages only: the root family of the page's tree
  published_star_count?: number;    // stars that a catalogued classification puts in the family
  estimated_star_count?: number;    // the other stars, which only an estimate (Gaia DR4 or a SIMBAD candidate type) puts there
  distribution?: string;            // star- pages and cat-stars, with an extrasolar export served: the `distribution` of the extrasolar files (`non-commercial`), since the pages show Gaia values; galaxy- pages and cat-galaxies: the stricter of the served Metadata and Redshift tiers; nebula- pages and cat-nebulae: the stricter of the served Metadata and Extended tiers
  largest_star?: { primary_type: "object"; primary_id: string; name: string; radius_sun: number }; // cat-stars only: the star with an entry and the largest Metadata `radius` that is precise: a measurement (`literature`, `jmdc`), a planet catalogue's radius whose larger error (`host_radius_error`, a held star's `star.host_radius_error`) is within 10%, or FLAME (either run) or a relation estimate (`literature-relation`) with both bounds within 10% (for a held star, those of the point it stands for); never GSP-Phot; a point that stands for a held star has none

  // Planet families (planet-<family>, one per family of the planet records'
  // `families` lists) only. The exoplanet counts are the `families` entry of
  // `planets` in the served extrasolar export's `metadata.json`, read under
  // the export's shared lock, as for the star families; a served planet
  // without `families` or `families_estimated` stops the tier. The eight
  // Solar System planets get their families from the same rules
  // (`export/solar_planets.py`: SPICE GM and equatorial radius, Horizons
  // mean elements, insolation 1/a², the heavy-element fraction of the
  // interior models, around the Sun) and add to the published count, as the
  // Sun does on the star family pages. With no planets served, the pages
  // count and list the Solar System only. member_count is the sum of the
  // two counts.
  // `notable_members` (top 20) are the planets that a *published* family
  // puts here: first the planets with a Wikipedia article in one of the
  // site's languages, most sitelinks first (so the Solar System planets
  // lead); then other planets of the family, nearest host first (hosts with
  // no distance last). Each planet has the names of its page
  // (`export/names.py`): `name`, and `notable_member_names` where a language
  // differs. An exoplanet (`id` = `x-<host>-b-<n>`) takes its Wikidata entity
  // and pictures from its object entry, and without one it has no thumbnail.
  // It has `diameter_km` when its radius is measured (no estimate, no limit,
  // no assumed value), else `estimated_diameter_km` when its radius is an
  // estimate, and `date` when it has a discovery year. A Solar
  // System planet (`id` = `naif-<n>99`) is the entry of the `cat-planets`
  // lineup. `galleries` has a shelf for each listed planet that has
  // pictures. `child_groups` (localized) lists the families it contains that
  // have planets, most planets first. There is no root family: a family
  // without a parent family has `cat-planets` in `parent_families`, and
  // `cat-planets` lists it in `child_groups`.
  published_planet_count?: number;  // planets that measured values put in the family; on cat-planets, planets with a published family
  estimated_planet_count?: number;  // the other planets, whose family needs an estimate; on cat-planets, planets with only estimated families

  // Galaxy families (galaxy-<family>, one per family of
  // `GALAXY_FAMILY_PAGES` in `constants/galaxies/families.py`, the families of
  // the Metadata `galaxy_families` mask with a Wikidata item). A row kind
  // (`page: false` in metadata.json, extrasolar.md) has no page. The counts
  // are the served extrasolar export's `metadata.json` `galaxy_families`
  // entry, read under the export's shared lock, as for the star families; a
  // served export without `galaxy_families` or without `galaxy-families.json`
  // stops the whole main export (the tier-B fingerprint reads them first) and
  // the search build. member_count is their sum: the two masks of a galaxy never
  // share a family. `notable_members` (top 20, `id` = `x-<id>`) are the
  // galaxies that a *published* family puts here: first the galaxies with a
  // Wikipedia article in one of the site's languages, most sitelinks first;
  // then the galaxies of the family in `galaxy-families.json` that are not
  // listed yet, brightest first. A galaxy with an entry takes its Wikidata
  // entity and pictures from that entry; one without has the `name` of its
  // Metadata row. A galaxy entry has no `diameter_km` and no `date`.
  // `child_groups` (localized) lists the families it contains that have
  // galaxies, most galaxies first. There is no root family: a family without
  // a parent family has `cat-galaxies` in `parent_families`.
  published_galaxy_count?: number;  // galaxies that catalogue values put in the family
  estimated_galaxy_count?: number;  // the other galaxies, which only an estimate (Galaxy Zoo DESI) puts there
  scatter_plots?: string[];         // star-, galaxy-, nebula- and planet- pages, cat-stars, cat-galaxies, cat-planets, cat-nebulae and cat-star-systems: the keys of the scatter plots the page has (Kind scatter plots, below), at most 2, most relevant first; absent for a page with none

  // Galaxies (`cat-galaxies`): a category under `cat-astronomical-objects`.
  // member_count is every served galaxy (`objects.galaxy.count` of
  // metadata.json), also those in no family. `child_groups` lists the families
  // without a parent family that have galaxies, most galaxies first.
  // `notable_members` are the 20 served galaxies with a Wikipedia article and
  // the most sitelinks, in any family or none. It has `distribution`, as the
  // galaxy- pages.

  // Nebula families (nebula-<family>, one per family of
  // `NEBULA_FAMILY_PAGES` in `constants/nebulae/families.py`, the families of
  // the Extended `nebula_families` mask, which leaves out the parts of
  // nebulae; extrasolar.md). member_count is the
  // family's `published` in the served extrasolar export's `metadata.json`
  // `nebula_families`, read under the export's shared lock; no estimate puts
  // a nebula in a family, so a page has no published or estimated count. A
  // served export without `nebula_families` stops the whole main export (the
  // tier-B fingerprint reads it first) and the search build. `notable_members`
  // (top 20, `id` = `x-<id>`) are the nebulae with a Wikipedia article in one
  // of the site's languages, most sitelinks first, with no `diameter_km` and
  // no `date`. `child_groups` (localized) lists the families it contains
  // that have nebulae, most nebulae first. A family without a parent family
  // has `cat-nebulae` in `parent_families`. It has `distribution`.

  // Nebulae (`cat-nebulae`): a category under `cat-astronomical-objects`.
  // member_count is every served nebula (`objects.nebula.count` of
  // metadata.json, 0 when the export has none), also those in no family.
  // `child_groups` lists the families without a parent family that have
  // nebulae, most nebulae first. `notable_members` are the 20 served nebulae
  // with a Wikipedia article and the most sitelinks. It has `distribution`, as
  // the nebula- pages.

  // Records (`export/groups/records.py`) of the compact star- pages
  // (`family_tree` compact-object), the galaxy- pages, cat-galaxies, the
  // nebula- pages and cat-nebulae, with an extrasolar export served: the
  // member of the page with the most or the least of a value, over every
  // served member that has it. Only a published
  // member holds a record; the home galaxy holds none. A page with no member
  // that has the value has no such record. Each page lists its records most
  // telling first; a client shows the first that fit its row of cards.
  // - `nearest`: distance in pc, where the object page places it, at any
  //   distance: a white dwarf at its place in the `mw` tree, a galaxy at
  //   its place in `gx`, a pulsar by `extrasolar.placement` on its Point
  //   source row with its timing distance, if any, as the distance group,
  //   else its timing distance, a
  //   held star with a `class_basis` (the black holes) at its System
  //   `distance`, a supermassive black hole and a nebula at their adopted
  //   distance. A distance of method `bounds`, `ymw16` or `galaxy`,
  //   from a suspect parallax, or with `adopted_low_accuracy` holds none.
  // - `hottest` (K) and `most_massive` (M☉) of the white dwarfs: the
  //   White-dwarf fit of a `confirmed` row, with the atmosphere of its
  //   spectral class (helium for a main letter B, O, C, Q or Z, else hydrogen).
  // - `most_massive` and `lightest` (M☉) of the black holes: a held star's
  //   `star.mass` unless `star.assumed` holds it, a Black-hole mass row's
  //   `mass`.
  // - `fastest_spin` and `slowest_spin` (s): Pulsar timing `period`;
  //   `strongest_field` (T): `b_surface`.
  // - `shortest_orbit` (d): X-ray binary `orbital_period` that is not
  //   `orbital_period_assumed`; `most_massive_compact` (M☉): `compact_mass`.
  // - galaxies: `nearest`, `most_massive` (M☉): Redshift `stellar_mass` of a
  //   galaxy with an entry.
  // - nebulae: `nearest`, `largest` (pc): the major axis (else twice the
  //   radius, else the diameter of a disc of the area) at a distance that is
  //   not `adopted_low_accuracy`, `brightest_halpha` (W m⁻²): 10^`log_halpha_flux`
  //   without `halpha_confused`.
  // The records of a compact page are those of each subtree that holds its
  // family: white-dwarf (`nearest`, `hottest`, `most_massive`), neutron-star
  // (`nearest`, `fastest_spin`, `strongest_field`, `slowest_spin`),
  // black-hole (`most_massive`, `nearest`, `lightest`), x-ray-binary
  // (`shortest_orbit`, `most_massive_compact`). The compact-object page has
  // the `nearest` of the white-dwarf, black-hole and neutron-star pages, with
  // that `family`. A galaxy page has `nearest`, `most_massive`; a nebula page
  // `nearest`, `largest`, `brightest_halpha`. `body_names` holds the
  // localized names of the objects: those of an entry, else the Metadata
  // name, else a held compact object's class in its system (`held_names`).
  records?: {
    record: string;
    primary_type: "object";
    primary_id: string;             // x-<id>
    name: string;
    value: number;                  // 4 significant figures, in the unit of `record`
    family?: string;                // the compact-object page only
  }[];

  // Constellations of the sky (sky-<slug>, from `sky_constellation_pages` in
  // `constants/stars/constellations.py`): the 88 of the IAU, and the Chinese
  // mansions, the nakshatras and the historical Western constellations that
  // have a figure in a culture. A sky- key is data with no URL: every figure
  // with this `page` shows its text, description and pictures at the figure's
  // own URL, /g/culture-<key>/f/<figure>. `notable_members` lists the stars of
  // the figure in its home culture, the stars with the most sitelinks first,
  // and member_count counts them. Each has an extrasolar ID: a line end with
  // none is left out. A client lists the stars of the figure on screen, and
  // reads this list for the names and pictures it holds.
  // The home culture is `modern_iau`, or else `SKY_PAGE_CULTURES`, and it can
  // be one that the picker leaves out.
  home_figure?: { culture: string; figure: string; name: string | null };  // the figure in the home culture: its `slug` and its name in the base locale. Search, the sitemap and the canonical link of each figure of the constellation name this page
  // The localized `name` is the figure's `labels` (extrasolar.md): for an IAU
  // page the curated `POLISH_CONSTELLATION_NAMES` in `pl`, else the Wikidata
  // label; for another page Stellarium's name, else the Wikidata label. There
  // is no `group_name_` message. A client gets the key from the figure's
  // `page`. A star's `iau_constellation` links to the home figure (objects.md).
  // A key goes into the search index only with a Wikipedia extract in the base
  // locale. Its document names the page in `group.culture` and `group.figure`.
  // `applies_to` is `star`, and a page filters nothing on the map.
  parent_group?: string;  // the page above: `culture-<key>` of its home culture on a sky- key (`modern` has no page, so `culture-modern_iau`), `cat-constellations` on a culture- page

  // Sky cultures (culture-<key>, one per culture of the picker,
  // `SKY_CULTURE_REGIONS` in `constants/stars/cultures.py`). member_count is the
  // culture's figures, `figures` in extrasolar.md. The localized `name` is the
  // picker's. A client lists a culture's figures from its culture file, each
  // with a page there, and `cat-constellations` has the culture pages in
  // `child_groups`. A culture in
  // `SKY_CULTURE_ARTICLES` has the item of that article; another has no item.
  // Every culture page goes into the search index, with or without a Wikipedia
  // extract. A sky- key goes in only with an extract in the base locale.
  culture_text?: {
    text: string;      // the start of the source's own introduction, in English, with no markup; "\n" between paragraphs
    distribution: "open" | "non-commercial";  // the licence's tier of the text. The culture's data has its own tier in extrasolar.md
    credit: ExtrasolarCredit;                 // as `credit` in extrasolar.md; `license` is the source's licence
    // The same text by site language: Stellarium's translation of the
    // introduction (`stellarium-skycultures-descriptions`, zh_CN for zh, pt and
    // never pt_BR for pt). An entry translates the whole introduction, so a
    // language is here only when `text` holds whole paragraphs, and the entry
    // has as many paragraphs as the source and is not 1.5 times longer: an
    // entry can be older than the English. A culture flagged no-derivatives,
    // no-licence or tk-labels has none.
    translations?: Record<string, string>;
    translation_credit?: ExtrasolarCredit;    // with `translations`
  };

  // Constellations (`cat-constellations`): the sky cultures as `child_groups`,
  // `modern_iau` first. member_count counts them. Its parent in the breadcrumb
  // is `cat-stars`. A client groups them by `group` of `skycultures` in
  // extrasolar.md, as the layer's picker does.

  // Planets (`cat-planets`) only: every planet, the eight of the Solar
  // System and every served exoplanet of the IAU class `planet` (dwarf
  // planets are `cat-dwarf-planets`; brown dwarfs are in no category).
  // member_count is solar_member_count + exoplanet_count, so it also counts
  // the planets in no family. It is the root of the planet family tree and
  // has no parent page. The `cat-solar-system` page still lists it in
  // `child_groups`, with `n` = solar_member_count. `largest_body` and
  // `moon_total` stay about the Solar System planets. The plot of all
  // planets is `groups/__planet_plot__.json.gz` (Kind scatter plots, below).
  solar_members?: NotableEntry[];    // the eight Solar System planets in heliocentric order, with the lineup fields (mass_kg, radii, pole, …); their localized names are in notable_member_names
  solar_member_count?: number;       // 8
  exoplanet_count?: number;          // served exoplanets of the IAU class planet
  largest_planet?: {                 // the largest measured radius (no estimate, no limit) whose error bars are within 10% of it; a Solar System planet always qualifies
    primary_type: "object"; primary_id: string; name: string;  // id `naif-<n>99` or `x-<host>-b-<n>`; name is the global one (`export/names.py`), other languages in LocalizedGroupData.body_names
    radius_earth: number;            // R⊕, 4 significant digits
  };
  first_exoplanet?: {                // the exoplanet with the earliest discovery year; in a tie, one with an object entry, then the lowest id
    primary_type: "object"; primary_id: string; name: string;
    discovery_year: number;
  };
  planet_family_count?: number;      // planet families with at least one planet
  // `cat-astronomical-objects` (Q6999) lists `cat-planetary-systems`,
  // `cat-stars`, `cat-star-systems`, `star-compact-object`, `cat-galaxies` and
  // `cat-nebulae` in `child_groups`, with a member_count of 0. `cat-star-systems` lists
  // `star-x-ray-binary`, which is also in the compact tree.
  multiple_star_system_count?: number;  // cat-star-systems: the systems of three or more stars
  multi_planet_system_count?: number;   // cat-planetary-systems: the systems of two or more planets, the Solar System too
  most_stars_system?: { primary_type: "object"; primary_id: string; name: string; stars: number };     // cat-star-systems
  most_planets_system?: { primary_type: "object"; primary_id: string; name: string; planets: number }; // cat-planetary-systems: the exoplanet host with the most; in a tie, one with an object entry
  exoplanets_qid?: "Q44559";         // the item of the Exoplanets tab; its text is the localized `exoplanets`

  // The charts of the values of a kind page's members
  // (`export/groups/distributions.py`). They count every member with the
  // value, also those the page does not list, from the served extrasolar
  // export: the White-dwarf fit, X-ray binary, Black hole mass, ULX, System,
  // Redshift and Extended tiles and the planet files. The members of a page
  // are those its member count counts: the Metadata rows with the page's bit
  // in the published or the estimated mask (`compact_families`,
  // `galaxy_families`), a nebula's Extended `nebula_families` (a part of a
  // nebula is on no page), and on a planet page the planets of the IAU class
  // planet. A member has the values of its row of the chart's table, a held
  // star those of its System row. `CHARTS` there says
  // which chart goes on which page and the pages below it:
  //   star-white-dwarf and below: white_dwarf_mass (M☉, the fit of the
  //     atmosphere of the spectral class: helium for DB, DO, DC, DQ, DZ, else
  //     hydrogen; 0.05 M☉ bins; no held star's), white_dwarf_class (DA, DB,
  //     DC, DO, DQ, DZ, `other`; the letter after the D of the fit's class or
  //     the held star's spectral type)
  //   star-black-hole and below: black_hole_mass (M☉, 4 bins a decade): the
  //     held black holes' `mass`, unless `assumed`, and the central black
  //     holes' `mass`, else `paper_mass`, on one axis
  //   star-x-ray-binary and below: x_ray_binary_compact_object (`black-hole`,
  //     `neutron-star`, `unknown` for the catalogue's "compact object"; a
  //     binary whose newest paper finds a star there counts in no bar),
  //     x_ray_binary_variability (`transient`, `persistent`; a binary whose
  //     catalogue says neither counts in no bar)
  //   star-ultraluminous-x-ray-source: ulx_peak_luminosity (W, the largest
  //     of the three catalogues' peaks, 4 bins a decade)
  //   cat-galaxies and every galaxy- page: galaxy_light_travel_time (years,
  //     the Redshift `light_travel_time`, 4 bins a decade)
  //   cat-nebulae and every nebula- page: nebula_size (light years, the
  //     major axis of `semi_axes` at the adopted distance, 4 bins a decade);
  //     nebula-dark: nebula_opacity_class (Lynds 1 to 6)
  //   cat-star-systems: star_system_size (stars of each root: 2, 3, 4, 5+)
  //   cat-planets and every planet- page: planet_discovery_method (the
  //     catalogue's method, lower case)
  // A numeric chart's bins sit on one grid for each key, so the pages of a
  // tree share their edges; a page has the bins from its smallest value to
  // its largest, empty ones too. A page has a chart with 20 values or more,
  // and a categorical chart with two labels or more; the charts are in
  // `CHARTS` order. A source whose table is not served gives no chart.
  value_charts?: (
    | {
        key: string;
        unit: "solar_mass" | "watt" | "year" | "light_year";
        scale: "log" | "linear";
        edges: number[];   // the n + 1 bin edges, 4 significant digits; bin i holds edges[i] ≤ v < edges[i + 1]
        counts: number[];  // n
      }
    | {
        key: string;
        labels: string[];  // in the order of the key's fixed labels, else most first (a tie by label), "other" last
        counts: number[];
      }
  )[];

  // `mission` groups only — focus redirect to the primary probe (not a filter).
  primary?: { primary_type: "object"; primary_id: string };  // "probe-<id>"

  // Stat-row facts, one page family each (export/groups/stats.py). Every one
  // is optional and only the pages listed emit it.
  median_perigee_km?: number;   // earth_orbit_class — typical perigee of the zone's population
  median_moid_au?: number;      // flag-neo / flag-pha — typical Earth MOID
  moon_total?: number;          // cat-planets (Solar System planets only) / cat-dwarf-planets — moons hosted across the category
  host_count?: number;          // cat-moons — planet/dwarf hosts that have at least one moon
  payload_page_count?: number;  // lv- — the payloads with a page, out of `payload_count`
  child_group_count?: number;   // cat-comets (split families), cat-probes (missions),
                                // cat-debris (distinct fragment sources)
  launch_year?: number;         // mission- (its launch), cat-probes (the first probe launch),
                                // cat-spacecraft (the first launch of any craft)
  mission_status?: "operating" | "lost" | "ended";  // mission- — the primary craft's curated status
  discovery_year?: number;      // comet-family- — earliest discovery among the fragments, dated as in `discovery_histogram`;
                                // cat-ring-systems — the year the earliest system was found (1610)
  perihelion_au?: number;       // comet-family- — smallest fragment perihelion (the family's orbit)
  ring_feature_count?: number;  // cat-ring-systems — rows in the ring catalogue across every
                                // system: the rings the tiles count plus the gaps, divisions,
                                // ringlets, regions and arcs inside them
  // cat-ring-systems — the system reaching furthest from its host, diffuse rows included
  // (Saturn's answer is the Phoebe ring). The card links to that body's Rings tab.
  widest_rings?: { name: string; span_km: number; primary_type: "object"; primary_id: string };
  // cat-ring-systems — the catalogue tables behind everything on the page (the tiles'
  // ring counts, the span and discovery cards, the mass chart), deduped by URL across
  // the systems listed and in catalogue order. Same shape as the per-body
  // `ring_sources` in objects.md, which this page ships none of.
  ring_sources?: Array<{ title: string; url: string; organisation: string }>;
  atmosphere_type_count?: number;   // cat-atmospheres — kinds of envelope across the members
                                    // (the `atmosphere.type` vocabulary in use, exosphere to
                                    // stellar atmosphere). The chart below plots pressure.
  // cat-atmospheres — the atmosphere reaching highest, over the layers the cross-section
  // draws to scale. Thermospheres, exospheres and coronae are excluded, the same three the
  // chart caps: counting them makes Earth the tallest at 10,000 km, which is true of a gas
  // too thin to draw and false of anything a reader means by air.
  tallest_atmosphere?: { name: string; km: number; primary_type: "object"; primary_id: string };
  ocean_volume_km3?: number;        // cat-oceans — every listed ocean added up. Reads as a
                                    // multiple of Earth's, which is the only thing that makes
                                    // the figure mean anything (it is ~41×, and Earth's own
                                    // ocean is the fifth largest of the eight)
  // cat-oceans — the thickest one. Not what the chart ranks by: that is volume, which a
  // large cold moon wins on area as much as on depth.
  deepest_ocean?: { name: string; thickness_km: number; primary_type: "object"; primary_id: string };
  // cat-volcanism — the bodies caught in the act, sorted by name. A list rather than a
  // count: four is few enough that a reader wants to know which, and the card names them in
  // its tooltip. `erupting_now` holds their global names, as deployed clients read it;
  // `erupting_now_refs` links them, in the same order. Each is a member of the page, so
  // `notable_member_names` localizes both.
  erupting_now?: string[];
  erupting_now_refs?: { name: string; primary_type: "object"; primary_id: string }[];
  known_centres?: number;           // cat-volcanism — vents, edifices and thermal sources
                                    // anyone has mapped, summed over the members. What counts
                                    // as one is each survey's definition, not ours.
  // cat-volcanism and cat-tidal-heating — the body losing the most heat. Io on both, for one
  // reason: on Io the tidal power and the endogenic power are one measurement.
  hottest_body?: { name: string; watts: number; primary_type: "object"; primary_id: string };
  tectonic_style_count?: number;    // cat-tectonics — how many ways a crust behaves across the
                                    // members: five, with Earth alone in plate tectonics
  tectonic_active_count?: number;   // cat-tectonics — members whose crust is moving now, rather
                                    // than probably or once
  dynamo_count?: number;            // cat-magnetic-fields — members generating a field now,
                                    // as opposed to induced, remanent or absent
  // cat-magnetic-fields — strongest surface field. Non-detection bounds are excluded: Titan's
  // 0.78 nT is the tightness of a null result, and this is the one card where that would be
  // invisible.
  strongest_field?: { name: string; tesla: number; primary_type: "object"; primary_id: string };
  // cat-magnetic-fields — the dipole furthest off its rotation axis. Uranus, at 59°.
  most_tilted_field?: { name: string; degrees: number; primary_type: "object"; primary_id: string };
  tide_dominant_count?: number;     // cat-tidal-heating — members whose heat budget the tide
                                    // *is*, rather than contributes to
  // cat-radiation — members a dosimeter has been landed on and read out as a dose to a body,
  // sorted by name. Three of seven, which is the page's first fact; everything else is a
  // transport code's output. The card names them in its tooltip. `radiation_measured` holds
  // their global names, as deployed clients read it; `radiation_measured_refs` links them, in
  // the same order. `notable_member_names` localizes both.
  radiation_measured?: string[];
  radiation_measured_refs?: { name: string; primary_type: "object"; primary_id: string }[];
  // cat-radiation — the least irradiated surface. The chart cannot show it: Venus is nine decades
  // under the Moon, so its bar is zero pixels wide and this card is where its figure reads.
  quietest_surface?: { name: string; sv_per_day: number; primary_type: "object"; primary_id: string };
  // cat-radiation — every work behind a dose on the page, deduped and scoped to the members. The
  // page's own bibliography:
  // unlike the other Structure & Activity pages, whose figures come from catalogues their members'
  // bundles already credit, every number here is read off a paper. Same shape as the object
  // bundle's `radiation.sources`.
  radiation_sources?: Array<{ title: string; url: string; note?: string }>;

  inception?: string;               // Wikidata P571 — programme/operator inception (ISO date); like `dissolved`, not on ft- pages, whose items date the first of a kind
  dissolved?: string;               // Wikidata P576 — programme dissolution (ISO date)
  images?: ObjectImage[];           // Same pipeline / layout as GlobalObjectData.images
  galleries?: ImageGallery[];       // one shelf per member, keyed by its Object.id
  tab_galleries?: ImageGallery[];   // one shelf per tab on another item, keyed by the tab (`exoplanets`: the pictures of `exoplanets_qid`); the tab shows it as its hero. The member shelves leave out its files
}
```

On `cat-ring-systems` the images are the per-body `ring_images` pooled (see
`docs/export-format/objects.md`), selected from the "Rings of X" topic items
(`constants/rings/wikidata.py`) rather than from the group's own Wikidata item
or its members: the item is the generic "planetary ring" concept, and member
portraits of Jupiter and Saturn are not a page about rings.
Saturn's article leads, since the first image is what the collection's tile
shows. Haumea and Quaoar contribute nothing — neither has a ring article in any
language.

`galleries` gives a collection's Images tab one shelf per member rather than
one undifferentiated pile: a member's `key` and `subject` are both its
`Object.id`, so the shelf is named after it and links to its page. Members come
from two rankings unioned — the top of the notable list, and the whole
collection's best-photographed members. The second ranking is what carries a
collection with no notable list of its own (every country, most
constellations); ranking it reads the raw selection rather than building each
member's bundle, so it resolves `MEMBER_GALLERY_CANDIDATES` deep to cover
members that turn out to have no bundle. Files the group's own `images` already
show are dropped. Counts are `MEMBER_GALLERY_COUNT` (per ranking) and
`MEMBER_GALLERY_IMAGES` (per shelf) in `export/groups/bundles.py`. The
localized bundles carry `image_titles` for both, keyed by filename — see
`docs/export-format/objects.md`.

Each shelf carries its subject's `name`, and `notable_member_names` in the
localized bundles carries the per-language override where it differs — the same
id-keyed map the notable list uses, since a shelf subject is a member too, just
usually not a notable one.

A collection's `images` are its own Wikidata item's, and many collections have
none — a country's item is a locator map, and most constellations have no item
at all. Those pages are their member shelves; the frontend takes the leading
shelf's first picture wherever it needs one picture to stand for the page
(tile, header, OG card).

The result is photographs only: cutaway schemes and belt maps are dropped for
every subject except an individual craft, since they restate what the scene and
the charts already draw, and they exist once per language
(`image_exclusion_reason(drop_subject_diagrams=...)`). That applies across the
tiers, not just here — a body, an orbit zone or a category no longer selects
one.

## `groups/__orbit_samples__.json.gz`

Shared sample set for the orbit-class scatter plot shown on small-body
group pages. Fetched once and cached. Population per orbit class is read
from `__index__.json` (the `n` field) — counts are not duplicated here.

Allocation is sqrt-weighted by class population with a per-class floor of
`5` (or the class's population, whichever is smaller). No upper cap, so
MBA naturally dominates the chart. Target total ≈ 1000; actual count
typically lands in the 1000–1100 range. Source:
`build_orbit_class_samples` in
`data/src/space_map_data/export/groups/small_body.py`.

```typescript
interface OrbitClassSample {
  slug: string;        // class-<OrbitClass.name>, e.g. "class-Main-belt"
  name: string;        // global name of the body's page (`export/names.py`)
  names?: Record<string, string>; // its name by language where it differs from `name`; absent when none does
  a: number | null;    // Semi-major axis [AU]; null for parabolic (e = 1) comets
  e: number;           // Eccentricity
  q: number;           // Perihelion distance [AU]
  i: number | null;    // Inclination to ecliptic [deg]
  neo: boolean;
  pha: boolean;
}
interface OrbitSamplesFile {
  samples: OrbitClassSample[];
}
```

## `groups/__solar_system_map__.json.gz`

The Solar System minimap — the lineup hero on the `cat-solar-system` page. Sun +
planets + dwarf planets + the largest main-belt asteroids on a log
heliocentric-distance axis at true relative diameters, each nudged vertically by
its inclination, plus the Main-belt and Kuiper-belt bands. Fetched once and cached (tiny). Belt extents are robust
quantiles of the in-memory orbit-class samples (no extra catalog scan); the far
scattered dwarfs (Eris, Sedna) are still exported and clip off the chart's right
edge on the frontend. Source: `build_solar_system_map` in
`data/src/space_map_data/export/groups/solar_system_map.py`.

Planet `a`/`i` come from JPL Horizons mean elements baked at download time
(`planet_elements.json`; the majors carry no SBDB row); dwarf `a`/`i` from SBDB
(Pluto falls back to the same Horizons table); diameters from PCK radii (Sun +
planets) or Wikidata (dwarfs). `color` is set only for SBDB-tracked
small bodies — the frontend tints the rest from its shared palette.

```typescript
interface SolarSystemMapObject {
  id: string;          // Object.id — routing/focus id and localized-name key
  qid: string | null;  // Wikidata QID
  name: string;        // global name (`export/names.py`)
  names?: Record<string, string>; // lang → name, only where it differs from `name`
  kind: 'star' | 'planet' | 'dwarf' | 'asteroid' | 'moon';
  a: number;           // Semi-major axis [AU] — log x (moons inherit their planet's)
  i: number;           // Inclination to ecliptic [deg] — vertical offset (0 for moons)
  diameter_km: number;
  color: string | null; // resolved small-body tint; null → frontend palette
  // Moons only — major moons (≥1000 km, ≤4/planet) stacked above their planet:
  parent?: string;      // parent planet Object.id (placement anchor + link target)
  link_parent?: boolean; // true → link to the planet's moons tab; false → the moon
  // Ringed planets only (Saturn): ring span as multiples of the equatorial radius:
  rings?: { inner: number; outer: number };
  moon_count?: number;  // planets: total moons, shown in the moon tooltip
}
interface SolarSystemMapBelt {
  slug: string;        // linked group slug (class-MBA / class-TNO)
  label: string;       // displayed band label ("Main belt" / "Kuiper belt")
  kind: 'asteroid_belt' | 'kuiper_belt';
  inner_au: number;
  outer_au: number;
}
interface SolarSystemMapFile {
  objects: SolarSystemMapObject[];
  belts: SolarSystemMapBelt[];
}
```

## Kind scatter plots (`groups/__*_plot__.json.gz`)

The scatter plots of the extrasolar kind pages and of `cat-planets`
(`export/groups/kind_plots.py`). One gzipped JSON file per plotted table. A
page reads its plots from its bundle's `scatter_plots`; each key names a file
and the two columns of its axes:

| Key | File | x | y | Pages |
|---|---|---|---|---|
| `planet-mass-radius` | `__planet_plot__.json.gz` | `mass` | `radius` | `cat-planets`, planet families |
| `planet-mass-axis` | `__planet_plot__.json.gz` | `semi_major_axis` | `mass` | `cat-planets`, planet families |
| `x-ray-binary-corbet` | `__x_ray_binary_plot__.json.gz` | `orbital_period` | `spin_period` | X-ray binaries, X-ray pulsars and their kinds |
| `x-ray-binary-donor` | `__x_ray_binary_plot__.json.gz` | `orbital_period` | `donor_mass` | X-ray binaries, X-ray pulsars and their kinds |
| `pulsar-companion` | `__pulsar_plot__.json.gz` | `binary_period` | `companion_mass` | binary pulsars |
| `pulsar-p-pdot` | `__pulsar_plot__.json.gz` | `period` | `period_derivative` | `star-compact-object`, neutron stars and their kinds |
| `white-dwarf-teff-mass` | `__white_dwarf_plot__.json.gz` | `teff` | `mass` | `star-compact-object`, white dwarfs and their kinds |
| `black-hole-host-mass` | `__black_hole_plot__.json.gz` | `host_stellar_mass` | `mass` | black holes and their kinds |
| `black-hole-host-ks` | `__black_hole_plot__.json.gz` | `host_abs_ks` | `mass` | black holes and their kinds |
| `star-hr` | `__star_plot__.json.gz` | `bp_rp` | `abs_g` | `cat-stars`, star classification families |
| `galaxy-colour-magnitude` | `__galaxy_plot__.json.gz` | `abs_r` | `g_r` | `cat-galaxies`, galaxy families |
| `nebula-sigma-d` | `__nebula_plot__.json.gz` | `diameter` | `surface_brightness` | `cat-nebulae`, nebula families |
| `system-e-period` | `__system_plot__.json.gz` | `period` | `eccentricity` | `cat-star-systems` |

A page has a plot of the pages it belongs to (`Plot.subjects`: the pages
named and those under them; `Plot.own`: the pages named alone, so the
compact-object page has the P–Ṗ and white dwarf plots that its other kinds do
not) when the plot lights at least 5 of its points with both values
(`MIN_LIT`), neither an estimate (`<column>_flag` 2); the root pages
(`cat-stars`, `cat-galaxies`, `cat-planets`, `cat-nebulae`,
`cat-star-systems`) count their background points too. A page has at most 2
(`MAX_PLOTS`), the first in the order of the table.

### Shape

Every file is an object of columns, one item per point, in the same order:

```typescript
interface KindPlot {
  id: (number | string)[];          // the extrasolar ID (object id `x-<id>`); in __planet_plot__ the object id itself (`naif-399`, `x-<host>-b-<n>`)
  name: (string | null)[];          // the Metadata name; null for none and for a survey's number (name_source gaia-dr4, desi-dr1, sdss-dr17), which says nothing the ID does not. In __planet_plot__ the global name of the planet's page
  // ...the value columns of the file, below: number or null
  family_set?: (number | null)[];   // index into family_sets: the family pages that light this point; null for none. Absent in __system_plot__
  family_sets?: { published: string[]; estimated: string[] }[]; // each distinct set of page slugs once. `published`: the point is a catalogued member of these families; `estimated`: only an estimate puts it there (a page counts both in member_count). The sets hold the pages of the parent families too; never a root page (cat-…)
  extra?: {                         // __star_plot__, __galaxy_plot__, __white_dwarf_plot__ only: the points a family lights beyond the background (below)
    id: number[];
    name: (string | null)[];
    // ...the same value columns
    family_set: (number | null)[];  // index into the file's family_sets
  };
  distribution: string;             // reuse tier: the stricter of the Metadata tier and that of each table the file reads (the star plot: that of the extrasolar files, `non-commercial`)
}
```

**Drawing a page.** The top-level columns are the background. Draw each of
its points with both values in grey; on a family page, draw a point lit when
`family_sets[family_set[i]]` holds the page's slug in `published` or
`estimated`. Then draw each point of `extra` that the page lights, lit, and
skip the others: an extra point is in the file for another family's page.
A root page draws the background alone. A value is null where the source has
none, and a point with one null value is in no plot of those two columns.

**Sampling.** A background is either every row of a small table
(__pulsar_plot__, __x_ray_binary_plot__, __black_hole_plot__,
__nebula_plot__, __planet_plot__) or a random sample of a large one:

- __star_plot__: the stars of 40 random Point source tiles (about 16,000),
  each with a colour and an absolute magnitude.
- __galaxy_plot__: the galaxies of 30 random Redshift tiles (about 17,000)
  with both values.
- __white_dwarf_plot__: the fits whose ID hash is below 6,000 / the number of
  fits (about 6,000 of 284,000), with both values.
- __system_plot__: the pair orbits of the nodes of 160 random System tiles.

The export sizes the tiles by row count, so random tiles are a random sample
of the rows. A family page lights each of its members in the background, and
up to 300 more of its members (`extra`): a member whose ID hash (SplitMix64
of the ID, as a share of 2⁶⁴) is below 300 / the family's member count. So
each page lights a random sample of its family, and a family of 300 members
or fewer lights every member that has the two values. Each tree takes its
families from its Metadata masks (`families`, `compact_families`,
`galaxy_families` and their `_estimated`; Nebula: the Extended
`nebula_families`), which a scan of every Metadata tile reads.

### Value columns

`__star_plot__.json.gz`, the HR diagram. Values to 3 decimals.

```typescript
  bp_rp: number[];               // Gaia BP − RP (mag)
  abs_g: number[];               // absolute G (mag) from the parallax; no extinction removed: Gaia's estimate of it is missing for one star in eight
  stage: (number | null)[];      // index into `stages`: the first of its published or estimated families; null for none
  stages: string[];              // ["white-dwarf", "supergiant", "giant", "subgiant", "main-sequence"]
  named: { id: string; bp_rp: number; abs_g: number }[]; // the Sun (`naif-10`, Casagrande & VandenBerg 2018) and the stars that cat-stars lists, with Gaia colours, for labels
```

`extra` has `bp_rp`, `abs_g` and `stage` too. Its families are those of the
star classification tree; the compact objects have their own files.
Deployed clients read `bp_rp`, `abs_g`, `stage`, `stages`, `named` and
`distribution` alone, which keep their meaning.

`__planet_plot__.json.gz`: every planet `cat-planets` counts, the Solar
System planets first in heliocentric order, then the served exoplanets of the
IAU class `planet`, by system file and planet number. No `extra`. A value has
4 significant digits.

```typescript
  mass: (number | null)[];                 // M⊕
  mass_flag: (0 | 1 | 2 | null)[];         // 0 measured (true mass), 1 minimum mass, 2 estimated
  radius: (number | null)[];               // R⊕ (equatorial for the Solar System)
  radius_flag: (0 | 2 | null)[];           // 0 measured, 2 estimated
  semi_major_axis: (number | null)[];      // AU
  semi_major_axis_flag: (0 | 2 | null)[];  // 0 measured (a computed axis is measured), 2 estimated
  solar: string[];                         // object ids of the first rows: the Solar System planets, for their labels
```

A limit (`x<`, `x>`) and an assumed value are no value: the value and its
flag are null. A row with no value at all still counts in the page's
`member_count`. It has no `distribution`.

The other files have 4 significant digits.

`__pulsar_plot__.json.gz`: every row of Pulsar timing (ATNF, McGill, GPPS).

```typescript
  period: (number | null)[];             // spin period P (s)
  period_derivative: (number | null)[];  // Ṗ (s/s) as published; some are negative (a pulsar in a globular cluster): a log axis leaves them out
  binary_period: (number | null)[];      // orbital period (d)
  companion_mass: (number | null)[];     // M☉: ATNF's measured M2, else the minimum mass (below)
  companion_mass_flag: (0 | 1 | null)[]; // 0 measured M2, 1 minimum mass; null with no companion mass
```

The minimum mass is ATNF's derived MINMASS: the mass function f = 4π² x³ /
(T☉ Pb²) of the projected semi-major axis x (light-seconds) and the orbital
period, T☉ = G M☉ / c³ = 4.925490947 µs, solved for m in m³ / (1.35 + m)² =
f: an orbit seen edge-on about a pulsar of 1.35 M☉. Draw it as a lower limit.

`__white_dwarf_plot__.json.gz`: the White-dwarf fit rows (Gentile Fusillo et
al. 2021), with `extra`.

```typescript
  teff: number[];   // K, of the pure-hydrogen fit (`teff_h`)
  mass: number[];   // M☉, of the pure-hydrogen fit (`mass_h`)
```

`__x_ray_binary_plot__.json.gz`: every row of X-ray binary. A binary lights
its own families and those of its System `members`, as the pages count the
members: a neutron star held in it puts it on `star-x-ray-pulsar`.

```typescript
  orbital_period: (number | null)[];  // d; null where Fortin flags it assumed
  spin_period: (number | null)[];     // pulse period of the compact object (s)
  donor_mass: (number | null)[];      // M☉; null where Fortin flags it assumed
```

`__black_hole_plot__.json.gz`: every row of Black-hole mass. The host is the
hole's Metadata `parent`, a galaxy with a Redshift row.

```typescript
  mass: (number | null)[];               // M☉: `mass` at the host's distance, else `paper_mass`
  host_stellar_mass: (number | null)[];  // M☉: the host's Redshift `stellar_mass`
  host_abs_ks: (number | null)[];        // the host's absolute Ks (Vega mag): `ks_mag` − 5 log10(d_L / 10 pc), no K-correction
```

`__galaxy_plot__.json.gz`: the colour–magnitude diagram, with `extra`.

```typescript
  g_r: number[];    // g − r (AB mag)
  abs_r: number[];  // absolute r (AB mag) of the whole galaxy (below)
  z: (number | null)[];  // the redshift as its source gives it, null where it gives none; lets a page cut the sample by depth
  landmarks: {           // the galaxies to name (below), by ID; every page draws them
    id: number[];
    name: string[];      // the global name of the object entry; a client localizes it from the entry
    g_r: number[];
    abs_r: number[];
  };
```

`abs_r` takes the survey's r, or the r of the galaxy's W1, Ks or LVDB V
where that is brighter, as the `gx` tree takes its V
(`galaxy_tree.band_v`). A survey's g and r of a large galaxy measure a part
of it: the survey's r alone puts Local Group dwarfs 5 to 10 mag too faint. V
converts to r by V = g + 0.045 − 0.629 (g − r), at the K-corrected g − r,
else the atlas's typical one. d_L, the luminosity distance, is the adopted
comoving distance times 1 + z of that distance (`galaxy_tree.absolute`), as
for `host_abs_ks`. The survey's g and r are not K-corrected, so the colours
of galaxies at z ≳ 0.1 are those of a bluer rest-frame band; no extinction is
applied. The Redshift table has a stellar mass and a star formation rate for
the galaxies of the galaxy list alone, so there is no mass–star formation
plot.

`landmarks` are the galaxies of the galaxy list
(`constants/galaxies/literature.py`) with a whole-galaxy `Colour`: the Milky
Way (Licquia et al. 2015) and M 31 (Tempel et al. 2011). Their values come
from their Redshift rows through the same `galaxy_values` as the other
points, so `abs_r` takes the same r and the same distance (M 31's adopted
distance, 747 kpc). Their colours differ from the survey ones in two ways.
The Milky Way's g − r and M_r are rest-frame and free of dust: those of its
analogues, at h = 0.7. M 31's are with its own dust and less the Milky
Way's.

`__nebula_plot__.json.gz`: the Σ–D relation, of every Extended row with a
1 GHz flux. Its families are the Extended `nebula_families`.

```typescript
  surface_brightness: (number | null)[];  // Σ at 1 GHz (W m⁻² Hz⁻¹ sr⁻¹): flux_1ghz over the ellipse of the axes, π/4 · major · minor; null for a lower limit of the flux or no major axis
  diameter: (number | null)[];            // pc: the adopted distance times the geometric mean of the axes; a missing minor axis is the major one
```

`__system_plot__.json.gz`: the pair orbits (System `orbit`) of the sampled
nodes. No families.

```typescript
  period: number[];        // d
  eccentricity: number[];  // an element that `orbit.assumed` names is no value, and its point is left out
```

## `groups/__sat_orbit_samples__.json.gz`

Earth-sat scatter samples. Same role as `__orbit_samples__.json.gz` but for
the 17-zone Earth orbit-class chart (`class-LEO` … `class-EQU`). Sampled
per shape class (one per sat: VLEO/LEO/MEO/HEO/GSO/GEO/IGSO/GRA/MOL/TUN/
GTO/CIS/VHEO, most specific wins) with sqrt-weighted allocation and a
per-class floor; total ≈ 1000. Each dot also carries its inclination band
(SSO/Polar/Retrograde/Equatorial, low orbits only) via `classes` so band
zones light up the same dots when focused. Source:
`build_earth_orbit_classes` in
`data/src/space_map_data/export/groups/earth_sat.py`.

Source data:
- Perigee/apogee (km altitude above Earth surface) from CelesTrak SATCAT
  (`satcat.perigee`, `satcat.apogee`).
- Inclination from the latest CelesTrak GP snapshot on disk
  (`gp-active.csv` + `groups/*.csv`); ~45 % of currently-active SATCAT
  rows have no GP entry and therefore no inclination — those park in the
  apogee/perigee-driven fallbacks (GSO/GTO/HEO instead of GEO/IGSO/MOL/
  TUN) and carry no inclination band. Space-Track ingest is planned to
  close that gap.
- Decayed sats (`decay_date` set) and non-Earth-centred orbits
  (`orbit_center != EARTH`) are excluded.

```typescript
interface EarthOrbitSample {
  slug: string;                  // Shape class slug, e.g. "class-LEO"
  name: string;                  // global name of the sat's page (`export/names.py`)
  names?: Record<string, string>; // its name by language where it differs from `name`; absent when none does
  perigee_km: number;            // km above Earth surface
  apogee_km: number;             // km above Earth surface
  inclination_deg: number | null; // deg; null when no GP row
  classes: string[];             // Shape class + optional inclination band
}
interface EarthOrbitSamplesFile {
  samples: EarthOrbitSample[];
}
```

## Earth-sat orbit-class groups (`class-LEO`, `class-SSO`, …)

The 17 Earth orbit zones from
`data/src/space_map_data/constants/earth_sats/orbit_class.py` ship as
`GroupType.EARTH_ORBIT_CLASS` groups with bundles, membership entries in
`membership/earth.json.gz`, and bucket pages under `groups/__global__/`
and `groups/{lang}/` — the same shape as constellation/organization/etc.
groups. Per-class bundles carry `launch_histogram`, `first_launch_date`,
`active_count`, `median_perigee_km`, plus a localized `constellations` cross-link table
(no `launch_sites` breakdown). An object holds exactly one shape class plus at most
one inclination band (e.g. VLEO + SSO) — membership rules in
`classify_earth_orbit`.

Each zone also bakes a `notable_members` list (top 20, sitelink-ranked) that
merges its most-notable sats with the constellations whose dominant zone it is
(those carry `group` instead of `id`, routing to `/g/const-<slug>`). The
members tab continues the same mixed, sitelink-ranked list from the search index
— sats via `object.groups`, constellations via `group.orbit_classes`.

## Localized (`groups/{lang}/{bucket}.json.gz`)

Per-language bundles. `bucket = sha256(slug)[:4] % N_{lang}` where
`N_{lang}` is that language's count in `metadata.group_bundles`. A group
appears in a language only when it has Wikidata/Wikipedia data for that
language. On a 404 the frontend gives up — there is no English fallback
tier.

```typescript
interface LocalizedGroupData {
  name?: string;                      // Localized Wikidata label. Categories use a hand-set plural; orbit_class groups omit it (frontend uses `orbit_class_<NAME>` i18n keys, keeping IMB/MBA/OMB distinct). A mission page and a split-comet page have the names that the probes and the fragments that link to them carry (`mission`, `fragment_of` in objects.md), in every language.
  parent_group_name?: string;         // Sky constellation pages: the localized name of `parent_group`, which the app has no message for
  description?: string;
  wikipedia?: { extract?: string; description?: string; url?: string };
  operators?: EntityRef[];            // Constellation operators (constants, not Wikidata P137); link to /g/org-<slug>
  manufacturers?: EntityRef[];        // Constellation hardware primes; on a bus page, the bus's single manufacturer; link to /g/org-<slug>
  country_of_origin?: EntityRef[];    // Omitted on country pages (would be self)
  instance_of?: EntityRef[];
  launch_sites?: { name: string; n: number; primary_type: "group"; primary_id: string }[];   // Top sites by member count (top 24, paginated); on cat-rockets by launches, from the launchlog
  launch_countries?: { name: string; n: number; primary_type: "group"; primary_id: string }[]; // cat-rockets only: launches by the state that GCAT gives the rocket, the most first
  leo_capacities?: { name: string; short_name?: string; n: number; primary_type: "group"; primary_id: string }[];  // cat-rockets only: the strongest flown version of each family by its payload to LEO, fully expended (`n`, kg; top 24). Linked to the family. A family with no published figure is absent
  constellations?: { name: string; n: number; primary_type: "group"; primary_id: string }[]; // Top constellations represented (top 24, or 40 on the Satellites category page; paginated). A ROCKET constellation has no `const-` page, so its row points at the `lv-` one instead. On `cat-debris` this is the "where the fragments came from" breakdown (breakup clouds + rocket families), counted once per object.
  child_groups?: { name: string; n: number; primary_type: "group"; primary_id: string; role: GroupType }[]; // Child groups rendered as chips, sectioned by role: a category's zones/families/classes/constellations, an organization's satellite buses, and a constellation's buses, then the rockets that launched its spacecraft (n = within-constellation count, not the child's global total). `cat-rockets` lists every family that flew, n being its launches. `cat-surface-features` lists every non-empty `ft-` type, most features first; its own member_count is the feature total (features aren't objects, so it stays out of the `cat-solar-system` tally)
  variant_refs?: Record<string, EntityRef>;  // lv-<slug> only: GCAT variant name (from the global `variants` list) → its Wikipedia ref, for variants matched to a more-specific Wikidata entity than the family. The breakdown keeps the GCAT name as its label and uses this only for the per-variant link; absent for family-level / unmatched variants.
  reusable_vehicle_refs?: Record<string, EntityRef>;  // lv-<slug> only: reusable-vehicle name (from `reusable_vehicles`) → its Wikipedia ref. Shuttle orbiters resolve; Falcon cores have no article so are absent (shown as serial + count).
  pad_refs?: Record<string, EntityRef>;       // site-<slug> only: GCAT pad code (from `gcat_sites[].pads[].code`) → its Wikipedia ref, for the merged pad chart. Keyed across the whole range, so it survives the chart merging the GCAT sites away. The chart keeps the GCAT code as its label and uses this only for the link: a pad's Wikipedia title is often the parent complex's (Wallops' eight LA2 launcher rows are one article), and coverage outside en/de/ru is thin — `he` has none at all.
  value_chart_refs?: Record<string, Record<string, EntityRef>>;  // kind pages: value chart key → the Wikipedia ref of each chart label with an article in this locale (`constants/planets/wikidata.py`), and of the chart's title under the key "". No English fallback
  notable_member_names?: Record<string, string>; // notable-member Object.id → localized label, only where it differs from the global name (feature members key on "<body id>:<feature_id>"); also covers `solar_members` on cat-planets and `notable_payloads`. On `cat-satellite-systems` the planets' names, kept for deployed clients
  notable_member_descriptions?: Record<string, string>; // same keys → the member's Wikidata description; for a launch place the name of the range that holds it ("Cape Canaveral")
  member_system_names?: Record<string, string>;  // `cat-satellite-systems` only: member Object.id → the name of the system's page in this language, only where it differs from `system_name`
  exoplanets?: { name?: string; description?: string; wikipedia?: { extract?: string; description?: string; url?: string } }; // cat-planets only: the label, description and Wikipedia text of `exoplanets_qid` in this language, for the Exoplanets tab
  probe_names?: Record<string, string>;       // `probes` entry Object.id → localized label, only where it differs from the global name
  body_names?: Record<string, string>;        // Object.id → name in this language where it differs from the global one (`export/names.py`): `feature_bodies` rows on ft-<slug>, `moon_counts` rows on cat-moons, `probe_targets` rows on cat-probes, the body of `largest_body`, the planets of `largest_planet` and `first_exoplanet` on cat-planets, the planets of `listed_discoveries`, the systems of `most_stars_system` and `most_planets_system`, the objects of `records`, and the members each `probes` entry names in `visits`
  largest_feature_name?: string;              // the name of `largest_feature` in this language, where it differs from the global one
}
```

## Membership index (`membership/earth.json.gz`)

A single gzipped inverted index for **earth-sat** groups, merging every
earth-sat group type (constellation, organization, launch_site, country,
earth orbit class) into one `{slug: [object_id, ...]}` map. Built from a
single SATCAT scan and consumed by the group page to list members without a
per-member fetch. Its content hash feeds the `membership` versioned class.

```typescript
// membership/earth.json.gz
type EarthMembership = Record<string /* group slug */, string[] /* Object.ids */>;
```

Small-body and probe group membership is **not** shipped here — those pages
resolve members at runtime through the search (Meili `objects`) index, which
scales past what a static inverted index can hold.
