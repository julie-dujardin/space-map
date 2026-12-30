# Credits (`credits.json`)

Aggregated attribution manifest read by the standalone `/credits` page. A
single non-gzipped JSON file so the page can render everything in one fetch
without walking per-system or per-body files.

```typescript
interface Credits {
  // The names of the entries in the other languages: language → entry id
  // (a system's `id`, an entry's `body_id`, a `primary_id`) → its name in that language, only
  // where it differs from the entry's `name`.
  names: Record<string, Record<string, string>>;
  systems: Array<{
    id: string | null;           // barycenter object ID ("naif-3", …), host star of exoplanets ("x-558442032"), or null for the standalone bucket
    name: string | null;         // global name of the primary planet's page ("Earth", "Jupiter", …) or of the host star's page; null for standalones
    textures?: Array<{
      body_id: string;           // e.g. "naif-399"
      name: string;              // global (English) name of the body's page (`export/names.py`); other languages in `names`
      source: string;            // attribution source URL
      organisation: string;      // short label, deduplicable (e.g. "NASA", "USGS")
      license?: string;          // Wikimedia-style short license ("Public domain", "CC BY 4.0", …) when known
      type: string;              // cylindrical / cylindrical_monthly / cylindrical_tile / …
      frames?: number;           // only on cylindrical_monthly; frame count
      attribution?: string;      // long-form credit line when available
      description?: string;      // optional one-liner about the dataset
      artist_impression?: true;  // an artist made the map (textures.md)
      observers?: ObserverRef[]; // the spacecraft whose observations the map is made from; every imagery entry of a system can have it
      tiles?: TilesBlock;        // the tile pyramid of this map and its own credit, see tiles.md; with `observers` where its source is another than the map's
    }>;
    alternates?: Array<…>;       // the maps ranked below a body's best (shape of `textures`, no `tiles`), drawn where a host may not show the best; `textures` holds only the map a body draws
    layers?: Array<…>;           // the instrument layers (shape of `textures`), with `layer: { kind, name }` (textures.md); a relief is in `displacement`
    rings?: Array<{
      body_id: string;           // real Object.id of the ringed host (e.g. "naif-699"); the array name is the disambiguator, not a synthetic "-rings" suffix
      name: string;              // English display name of the host body
      source: string;
      organisation: string;
      license?: string;          // Wikimedia-style short license when known
      attribution?: string;
      description?: string;
    }>;
    clouds?: Array<{
      body_id: string;           // host body id (e.g. "naif-399"), NOT the "_clouds"-suffixed export id; same disambiguation as rings
      name: string;              // English display name of the host body
      source: string;
      organisation: string;
      license?: string;          // Wikimedia-style short license when known
      attribution?: string;
      credits?: Array<{          // on any layer made from several works: each of them. The fields above then join them
        source: string;
        organisation: string;
        license?: string;
        attribution?: string;
      }>;
      description?: string;
    }>;
    night?: Array<SiblingCredit>;        // night-lights overlay ("_night" bundle)
    glow?: Array<SiblingCredit>;         // emissive map lit on both sides ("_glow" bundle)
    specular?: Array<SiblingCredit>;     // specular/roughness mask ("_specular" bundle)
    displacement?: Array<SiblingCredit>; // height map ("_displacement" bundle)
  }>;
  // `night`, `glow`, `specular` and `displacement` share the `clouds` shape:
  // the host body's real id, its English name, and the credit fields from the
  // sibling bundle's metadata.json, with `artist_impression?: true`. A
  // `displacement` entry also has `tiles?: TilesBlock` when the height map has
  // a tile pyramid.
  //
  // The buckets: the planetary systems Mercury to Pluto, then one bucket per
  // host star of the exoplanets with a map (`x-<host>`, by name), whose
  // entries have the planets' page ids (`x-<host>-b-<n>`), then standalones.
  // A host page with no name takes the name of its first mapped planet, and
  // a planet page with no name its page id.
  spacecraft: Array<{            // one entry per spacecraft or constellation, by name
    primary_type: "object" | "group"; // "group" for a constellation
    primary_id: string;          // "probe-88592384", "const-goes"
    name: string;                // global (English) name of its page; other languages in `names`, by `primary_id`
    works: Array<{               // what the app takes from its observations; empty for a craft with discoveries alone
      title: string;             // "Titan surface map", "Gaia Data Release 4"
      url: string;               // the page of the source
      kind: "map" | "catalogue" | "data";
      body_id?: string;          // on a map of a body
      layer?: { kind: string; name: string }; // on an instrument layer, as on its imagery entry
      instrument?: string;
      partial?: true;            // other data went into the work too
    }>;
    discoveries?: Array<{        // what it discovered, among the objects of the app
      kind: "comet" | "exoplanet";
      count: number;
      group: { primary_type: "group"; primary_id: string }; // the page that lists every object of the kind
    }>;
  }>;
  atmosphere_references: Array<{ // literature behind the derived scattering params
    title: string;               // "Fulchignoni et al. 2005 (Nature 438)"
    url: string;                 // DOI or stable publisher/archive link
    contribution: string;        // one-liner: what the pipeline takes from it
  }>;
  spacecraft_references: Array<Reference>;  // launch performance, spacecraft masses & engines, plus the novels behind the fictional entries
  ring_references: Array<Reference>;        // works behind the ring profiles
  temperature_references: Array<Reference>; // measured temperatures + core estimates
  interior_references: Array<Reference>;    // gravity/seismic/meteorite work behind the interior blocks
  activity_references: Array<Reference>;    // volcanism, tectonics, tidal heating and planetary magnetism
  age_references: Array<Reference>;         // papers behind the ages of the bodies (`constants/body_ages.py`); `contribution` is what the ages date
  radiation_references: Array<Reference>;   // trapped-particle belts and the doses behind the radiation blocks
  traverse_references: Array<Reference>;    // rover routes and landing sites that place probes on the ground
  star_references: Array<Reference>;        // papers behind the hand-curated star values (`constants/stars/`); `title` is the short name of the work, `contribution` its title
  galaxy_references: Array<Reference>;      // papers behind the galaxy list (`constants/galaxies/literature.py`), in the shape of `star_references`
  models?: Array<{               // 3D-model source catalogs (one entry per catalog with ≥ 1 bundle)
    name: string;                // "NASA-3D-Resources", "ESA SciFleet"
    url: string;                 // user-facing catalog landing page
    license?: string;            // Wikimedia-style short license when known
    models: number;              // model bundles that take a tier from the catalog
  }>;
  model_contributors?: Array<{   // authors of models that no catalog covers, one entry each
    name: string;                // "tashtego / Sketchfab", "NASA/JPL-Caltech"
    url?: string;                // the source page, or the author's own page when they have several models
    licenses: string[];          // every short license their models carry, sorted
    models: number;              // model bundles that take a tier from the author
  }>;
  skybox?: {                     // whole-sky cubemap backdrop — single global asset, no host body
    source: string;
    organisation: string;
    license?: string;            // Wikimedia-style short license when known
    attribution?: string;
    description?: string;
    observers?: ObserverRef[];
  };
}

interface ObserverRef {
  name: string;                  // global (English) name of the page; other languages in `names`, by `primary_id`
  primary_type: "object" | "group";
  primary_id: string;
  instrument?: string;           // "ISS", "MSI"
  partial?: true;                // other data went into the work too
}
```

`observers` and `spacecraft` (`export/observers.py`) come from the `observers` of
the texture and catalogue manifests and of the download providers. An imagery
entry takes those of the manifest entry with its body, its type and its source,
else those of the provider whose page is its source. The credit inside `tiles`
has its own where its source is another one. A source with no `observers` was made without a spacecraft, or does not
name it. Where several sources share a page, `works` lists it once, but once per
map. A `url` in `works` is the `source` of the credit of that work in
`extrasolar/metadata.json` and the dust and glow metadata, where it has one, so a
client can join them.

A comet counts for the spacecraft that it is named after ("C/2020 S3 (SOHO)"),
unless the year of its designation is before the launch: such a comet has the
name of a person. A numbered comet ("461P/WISE") has no such year and is not
counted. An exoplanet of the Planets page counts for the
`disc_facility` that the NASA Exoplanet Archive gives; K2's count for Kepler.

Systems are ordered Mercury → Pluto by barycenter NAIF ID; a final `id: null`
bucket collects standalones (sun-orbiting dwarf planets or asteroids such as
Ceres and Bennu). Each system's `textures` and `rings` lists are alphabetised
by body name; either array is omitted entirely when no entries exist for
that bucket. Only bodies whose `metadata.json` exists on disk (under
`textures/` or `rings/`) are included. Static credits (orbital providers,
SPICE/IAU rotation kernels, Wikidata, Wikipedia, Wikimedia Commons, IAU
nomenclature) live in the frontend page itself and don't need to be emitted
here. The top-level `skybox` block is emitted whenever a cubemap-skybox bundle
exists under `textures/stars/` and mirrors the credit fields from its metadata.

`license` is a short, Wikimedia-Commons-style string ("Public domain", "CC BY
4.0", "CC BY-NC-SA 3.0", "Free use with attribution", …) sourced from each
texture's `license:` manifest field. It's omitted whenever the source license is
unresolved or restrictive enough to need manual review, so absence means
"unknown/flagged", not "unrestricted".

`atmosphere_references` is the flat literature list behind `atmospheres.json`
(curated in `data/src/space_map_data/constants/atmosphere/references.py` — one
row per work numbers are actually taken from, English-only like the rest of
this payload).

`spacecraft_references`, `ring_references`, `traverse_references`,
`temperature_references`, `radiation_references`, `activity_references`,
`age_references` and `interior_references` are the same shape, one per constants package under
`data/src/space_map_data/constants/`. Each per-body panel credits only the works
its own numbers come from; these lists are the whole bibliography in one place,
for the credits page.

The lists are deduplicated against each other by `url`, in the order
`spacecraft` → `ring` → `traverse` → `temperature` → `radiation` → `age` →
`activity` → `interior` → `atmosphere`, so a shared
work stays in the list that would notice losing it. A work cited by two packages
— Huygens' descent measured Titan's surface pressure and its temperature, Juno's
Love number for Io constrains both its interior and the tide that heats it —
appears once, with the other list's `contribution` appended after a semicolon.
So a list is not an exhaustive index of its topic: to find every work behind one
topic, read the `contribution` strings across all of them.

`interior_references` is interior work only. SsODNet and Mahlke, which supply
and define the spectral classes the estimate route reads, are not shipped
here — the credits page lists them under object metadata, and objects point at
them through `interior.taxonomy_sources`.

The top-level `models` array credits each 3D-model source catalog (NASA-3D-Resources,
ESA SciFleet, …) with one entry per catalog whose attribution matched at least
one model bundle under `models/{slug}/`. The catalog license is what matters, not
per-body attribution, so no item list is emitted. Models whose `attribution`
doesn't match a known catalog log a warning during export so the catalog list
stays maintained.

`model_contributors` credits the models that come from outside those catalogs
(Sketchfab, Thingiverse, one-off NASA pages), which carry per-model terms. It
has one entry per author, sorted by name. The note on what was changed
("…, painted") is dropped from the name so one author's models share an entry;
the per-model credit in the bundle's GLBs ([models.md](models.md)) keeps it.
