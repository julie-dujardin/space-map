# Surface features

The named places on a body's ground live in two tiers so the marker render path
stays cheap. `source` in the detail tier tells who lists a feature:

- `iau`: the IAU's gazetteer of planetary nomenclature (craters, maria, valles, …).
- `gcat`: the launch sites and pads of the General Catalog of Artificial Space
  Objects, on Earth (`ingest/providers/launch_places.py`).
- `telescopes`: the observatories, ground stations and telescopes on Earth, from
  the hand-made list `constants/nomenclature/observatories.yaml` and the overlay
  `sources/metadata/manual/places.yaml` of the download dir.

A feature id is the IAU's number, or a slug (`[a-z0-9-]+`, never digits only)
for a feature of another source. Slugs are in URLs, so they do not depend on
row order or on launch counts. Two features with one slug stop the ingest,
whatever their sources.

A feature has a page of its own (`/b/<body>/f/<id>/<name>`) unless its detail
entry has `group`: that group page stands in for it. Such a feature is on the
map and in the search, but not in the sitemap or in the features of its body,
and its entry has no Wikidata item, article or pictures.

## Marker tier (eager, per body)

Loaded when a body's surface comes into view. Two or three files per body that
has any feature, joined **by index**: line *i* of a labels or slugs file belongs
to record *i* of the positions binary (all are written from one ordered feature
list: by IAU number, then the other features by launches, fewest first, then
telescopes by aperture, smallest first, then the sites, and by id). Where two
labels collide, the smaller feature keeps its label, and of two with the same size
the later record. So the most launched pad wins, the largest telescope, and an
observatory over a telescope beside it that is no part of it.

- `nomenclature/positions/{body_id}.bin.gz` — **SMNF** binary
  (`feature_id` + center lat/lon + diameter + 2-character type code + flags per
  record; see `data/src/space_map_data/export/nomenclature/format.py`).
  `feature_id` is 0 where the id is a slug. `diameter_m` is a measured diameter
  only on a feature of the IAU. On another it is the size of the label, which
  must not be shown as a diameter. Bit 0 of the flags byte (`FLAG_NO_LABEL`,
  offset 18 of the record) is set on a feature that has no label: the map shows
  it only while it is selected. The other bits are 0.
- `nomenclature/slugs/{body_id}.txt.gz` — one `\n`-separated id per record, an
  IAU number included. Only for a body that has an id that is a slug.
- `nomenclature/labels/{lang}/{body_id}.txt.gz` — one `\n`-separated display
  name per record (`export/names.py`): in en, de, es, fr, it, pl and pt the
  IAU name in the IAU's spelling with diacritics ("Aśvaghoṣa"); in ja, zh,
  ru, ar and he the feature's Wikidata label in `lang` without a trailing
  disambiguator ("エイトケン (クレーター)" → "エイトケン", also with
  full-width "（…）") where it is in the script of that language, Latin
  letters included ("メスティングA", "Liberalia 山"), else the IAU name. A
  feature of another source has its Wikidata label in each language, else the
  name in its source. That is the GCAT code for a launch pad ("LC39A"). A
  feature of `telescopes` has the name of the list in English and in each language
  that its Wikidata item has no label in.

Features missing `object_id`, `center_lat`/`center_lon`, or `feature_type_code`
are dropped at build time (with a single aggregate log line per cause). The
same filter defines a `ft-` feature-type group's member set
(`renderable_feature_filter`), so group counts can't drift from what the map
carries.

## Detail tier (lazy, hash-bucketed)

Fetched on drawer open. Bucket key is `{body_id}:{feature_id}` so features on
the same body cluster — opening one warms the bundle for its neighbours. Bucket
counts ship in `metadata.json → feature_bundles` so a frontend can recompute
the bucket from a URL.

- `nomenclature/details/__global__/{bucket}.json.gz` — global per-feature
  enrichment (naming facts, image manifest with
  `kind: 'photo' | 'locator'`, Wikidata cross-link, physical-quantity claims):

  ```typescript
  interface FeatureGlobalData {
    source: 'iau' | 'gcat' | 'telescopes';
    group?: string;                // slug of the group page that stands in for the feature's own ("site-cape-canaveral"); a feature without it has a page
    approval_date?: string;        // ISO date the IAU approved the name
    origin?: string;               // IAU "Named for ..." prose (trailing period stripped)
    wikidata_qid?: string;
    sitelinks_count?: number;      // Wikidata prominence; ranks features in search + ft- member lists
    launches?: number;             // launch sites and pads: distinct launches, absent for none; ranks launch sites in lists
    // The next seven are of `telescopes`, where known. A site has only the last two.
    kind?: 'optical' | 'radio' | 'solar' | 'radar' | 'gamma-ray' | 'cosmic-ray' | 'neutrino' | 'gravitational-wave';
    aperture_m?: number;           // diameter of the main mirror, lens or dish; of an array, that of one of its largest elements
    first_light?: string;          // partial ISO date: "1973", "1973-02" or "1973-02-27"
    ended?: string;                // partial ISO date of the last observation; absent for one that still works, and where the date is not known
    under_construction?: true;     // it does not observe yet; no `first_light` or `ended`
    mpc_code?: string;             // observatory code of the Minor Planet Center
    works?: { title: string; url: string }[]; // what a hand-written entry is from; the page cites them
    position_source?: 'openstreetmap' | 'mpc-observatories'; // who to credit for the position, if not the Wikidata item; OpenStreetMap's licence (ODbL) requires it. Absent for the item's position and for one set by hand
    parent_feature?: EntityRef;    // same body: parent of an IAU satellite feature, or what holds a launch place, a pad or a telescope
    satellite_features?: EntityRef[]; // inverse of parent_feature, without those that have `group`; largest telescope first, else by name
    contains?: EntityRef[];        // inverse of the localized `inside_of`
    // The three lists above name each feature by the global name of its page
    // (`export/names.py`: the IAU spelling, "Aśvaghoṣa"); `feature_names` of
    // the localized entry has the other languages.
    images?: ObjectImage[];        // P18 → 'photo', P242 → 'locator'; the feature's Images tab
    wikidata?: {                   // of an observatory, a ground station or a telescope: only `elevation`
      length?: QuantityWithUnit;
      width?: QuantityWithUnit;
      height?: QuantityWithUnit;
      area?: QuantityWithUnit;
      elevation?: QuantityWithUnit;
      vertical_depth?: QuantityWithUnit;
    };
  }
  ```

- `nomenclature/details/{lang}/{bucket}.json.gz` — per-language overlay; a
  feature appears here only when it has at least one localized field in that
  language, `feature_names` included.

  ```typescript
  interface FeatureLocalizedData {
    description?: string;
    aliases?: string[];            // the Wikidata label in `lang` that the IAU name replaces (en, de, es, fr, it, pl, pt; not the IAU name without case or a trailing "(…)"), then the Wikidata aliases, each without a trailing "(…)"; never the name in the labels file, and never an alias that contains that name as whole words, case-insensitive ("Cratere Tycho" for "Tycho"). With `group`: only the longer name of the source ("Launch Complex 39A")
    operators?: EntityRef[];       // who runs a site or a telescope: a link to the `org-` page, else to the feature's page if it is a feature itself (an observatory), else to the Wikipedia article; one without a page or a label in this language is left out
    instance_of?: EntityRef[];     // resolved P31 refs, then the `types` of a hand-written entry
    named_after?: EntityRef[];     // resolved P138 refs
    part_of?: EntityRef[];         // resolved P361 refs
    inside_of?: EntityRef[];       // containing feature(s): Wikidata P706/P361, else derived from bbox/radius geometry. A feature or a body of the map has the name of its page in this language, and the features are sorted by it
    feature_names?: Record<string, string>; // feature_id → name in this language of a feature that the global `parent_feature`, `satellite_features` or `contains` names, where it differs from the global name
    quadrangle?: EntityRef;        // IAU map quadrangle; links to Wikipedia when the quad has a QID
    wikipedia?: { extract?: string; description?: string; url?: string };
  }
  ```

The IAU `parent_feature` graph (from the satellite-feature matching pass)
takes priority over Wikidata `P706` as the canonical "this feature sits on
that one" link — `P706` is much sparser (~1%) and is folded into `inside_of`
as supplemental metadata rather than as the authoritative parent.

## Launch sites and pads

Three levels on Earth (`naif-399`), linked by `parent_feature`:

- A **range** of `LAUNCH_SITES` (type `L1`), with the slug of its `site-` group.
- A **place** in it that is not the range itself under another name
  (`labelled_places`; type `L1`): `<range>-<GCAT code>`.
- A **pad** (type `L2`): `<range>-<GCAT code>`. `PAD_ID_CODES` has other codes
  for the pads whose own is taken in the range.

All have `group`, the page of the range. Its chart and lists of pads link to the
pads' articles ([groups.md](groups.md)).

- A range or a place is on the midpoint of its pads that launched, or of all its
  placed pads where GCAT names none per launch, and its label spans them. The
  label has a least size, 40 km and 8 km, so that it shows before its pads do.
  With no pads it is on GCAT's own point for the place.
- The size of a pad is 2 km. Of the pads on one point, only the most launched
  has a label, and a pad with no launch and a stated error above 0.01° has none.
- Svobodny is left out: it is the same GCAT place as Vostochny.

## Observatories, ground stations and telescopes

Two levels on Earth, linked by `parent_feature`. Each has a page of its own.

- A **site**: an observatory (type `O1`) or a ground station (`O2`).
- A **telescope** (`O3`): also a dish, an array, a radar or a particle detector.
  One with no other telescope around it has no parent: it is its own site.

The label of a site, or of a telescope without a parent, is 20 km, and that of a
telescope in a site 1 km. A fact without a source in the list is from the Wikidata
item. Many places have no item, so a page credits Wikidata only with
`wikidata_qid`, and the source of the position only with `position_source`.

### Observatory index

`nomenclature/observatories/__global__.json.gz` (~60 kB) has every place of the
list with its facts and what it found, for the pages of the places and of their
feature types. One that the map labels only while it is selected is not in it. An absent field is not known.

```typescript
interface Observatories {
  places: Record<string /* feature id */, {
    name: string;
    type: "observatory" | "ground-station" | "telescope";
    parent?: string;             // feature id of its site
    country?: string;            // ISO 3166, a territory under its state; on a place without a parent
    opened?: number;             // years, of a site
    closed?: number;
    kind?: string;               // of a telescope, as in the detail tier
    light?: ("gamma-ray" | "visible" | "infrared" | "millimetre" | "radio")[];
    aperture_m?: number;
    first_light?: string;        // partial ISO dates
    ended?: string;
    under_construction?: true;
    thumbnail?: { file: string; label: "s" | "m" | "xl"; ext: string };
    asteroids?: {
      n: number;
      by_year: Record<string, number>;
      found_by: { name: string; n: number }[];  // 10 at most, most asteroids first
    };
    comets?: { n: number; names: string[] };    // names: the surveys, as in the comets' names
    exoplanets?: { id: string; year: number | null }[];              // by year
    moons?: { id: string; parent: string; date: string | null; shared?: true }[];  // by date
    signals?: {                  // of a dish of the Deep Space Network
      by_month: Record<string /* YYYY-MM */, number>;
      last: string;              // day
      spacecraft: { id: string; days: number }[];  // most days first
    };
  }>;
  objects: Record<string /* object id */, string>;  // names of the ids above
  signals?: { since: string; until: string };       // days that the record of signals covers
}
```

No source has every discovery, so a page names the kind it counts, never "discoveries",
and has no sum of kinds:

- `asteroids`: numbered ones, from the Minor Planet Center's list. One with several
  discoverers counts for each in `found_by`.
- `comets`: those with the name of a survey that has one place. One found there but
  named otherwise is missing.
- `exoplanets`: those served, by the facility of the NASA Exoplanet Archive. One found
  by several observatories, or by a survey with several places, is at none.
- `moons`: moons of asteroids, by the facility of Johnston's archive. `shared` marks
  one that other places found too.
- `signals`: from the posts of Russ Garrett's bot, which start once data arrives. A
  pass without data is missing, so the counts are minimums.

A site has the discoveries of its telescopes too. A telescope has only those whose
source tells the telescope (`constants/nomenclature/discovery_places.py`).

`nomenclature/observatories/{lang}.json.gz` has the names that differ from the global
ones: `{ places: Record<string, string>, objects: Record<string, string> }`.

Written by every export, and on its own by `space-map-export --only observatories`
(additive).

## Quadrangle index

`nomenclature/quadrangles/__global__.json.gz` — one small file (~4 kB) covering
every body on an IAU quadrangle grid: Mercury's 15 `H-` charts, Venus' 62 `v`, Mars' 30
`mc`, the Moon's 144 `LAC`. It backs the body drawer's Surface tab hero, which
draws the cells over the body's map texture and narrows the feature list to a
selected one.

```typescript
type Quadrangles = Record<string /* body id */, {
  quads: {
    code: string;      // IAU quadrangle code, e.g. "mc09"
    name: string;      // IAU chart name, else the code when no feature names it
    n: number;         // renderable features inside it
    lat_min: number;
    lat_max: number;
    lon_min: number;   // east-positive; a cell straddling the prime meridian
    lon_span: number;  // has lon_min + lon_span > 360
  }[];
  overrides: Record<string /* feature_id */, string /* code */>;
}>
```

Cell geometry is generated from the row specs in
`constants/nomenclature/quadrangle_grid.py`, reconstructed from the gazetteer
itself — every feature carrying a `quad_code` falls inside the derived box for
that code, bar eleven classical Mars albedo features centred exactly on a cell
edge. Those ride in `overrides`, where the gazetteer's own assignment wins; the
search index applies them on top of its geometric lookup (`feature.quad`).

`nomenclature/quadrangles/{lang}.json.gz` — the charts' Wikipedia intros,
keyed `"<body id>:<code>"`, fetched only once a chart is picked:

```typescript
type QuadrangleTexts = Record<string, { extract: string; url?: string }>
```

Only Mercury, Venus and Mars charts are mapped to Wikidata (see
`constants/nomenclature/quadrangles.py`); the Moon's 144 LAC sheets have no
articles, and coverage is patchy per language — 8 languages ship a file, the
largest 16 kB. A quadrangle has no page of its own in the frontend: it's shown
as part of its parent body, on that body's Surface tab.

Written by the nomenclature tier, and on its own by
`space-map-export --only quadrangles` (additive — nothing else is touched).

Feature-type collection pages (`/g/ft-<slug>`, one per type code) are documented
in [groups.md](groups.md). A type marked `has_page=False` in
`constants/nomenclature/feature_types.py` has none: its code is not in the group
index, so no list or filter of types shows it. Launch pads are such a type.
