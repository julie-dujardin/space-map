# About data (`about-data.json`)

The report that the `/about/data` page shows: each kind of object, with its count, its size, its text in each language and its sources, then each map, each ring bundle and each 3D model, how fine it is, and how many files and bytes it takes. It is one JSON file that is not gzipped. `export/about_data.py` writes it last on each full export, and `space-map-export --only about-data` writes it alone.

The export makes the file from the metadata that ingest writes: `textures/{id}/metadata.json` for a [texture](textures.md) bundle, `tiles/{id}/metadata.json` for its [tile pyramid](tiles.md), `rings/{id}/{bundle}/metadata.json` for a [ring](rings.md) bundle and the payload in `models/{slug}/high.glb` for a [model](models.md), with each tier's size from its file. It reads no tile, and of a mesh only its JSON chunk. A cloud overlay is the exception: its metadata does not state the size of its images, so the export reads them from the bundle.

`export/about_objects.py` makes the `objects` rows from the files of the export: the [object](objects.md) bundles, the [position](position-binary.md) files and the [nomenclature](nomenclature.md). A phase that the export skipped as unchanged counts for the files it left there. This is why the file is written last.

```typescript
interface AboutData {
  generated_at: string;            // ISO 8601 UTC
  // Each `name` below is the global (English) name of the page of the object
  // (`export/names.py`); a system's is that of its planet. `names` has the
  // other languages: language → id of the row → its name, only where it
  // differs from the row's `name`.
  names: Record<string, Record<string, string>>;
  worlds: number;                  // bodies with a map, a ring or a shape model; shapes from light curves and artist's impressions do not count
  objects: ObjectKind[];           // the kinds in the order of the page
  rings: Array<{ id: string; name: string; rings: Ring[] }>;   // worlds in the order of the page, bundles innermost first
  models: {
    worlds: Array<{ id: string; name: string; models: ShapeModel[] }>;  // worlds in the order of the page
    craft: Array<{ kind: string; models: CraftModel[] }>;                // models by slug
    lightcurve?: {                 // the shapes from light curves, as one row
      models: number;
      worlds: number;              // one asteroid can have more than one model
      triangles: number;           // high file of each model
      size_bytes: number;
      sources: Credit[];           // the catalogues of the models
    };
  };
  systems: Array<{                 // the maps
    id: string | null;             // system barycentre, "naif-4"; null for the bodies in no planetary system
    name: string | null;           // English name of the planet of the system
    primary_id?: string;           // that planet, "naif-499"
    worlds: Array<{                // no body whose maps are artist's impressions (textures.md)
      id: string;                  // object id
      name: string;                // English name
      radius_km?: number;          // mean radius of the equator; absent when the size of the body is unknown
      no_surface?: true;           // a giant planet: its `surface` map shows its cloud top
      maps: Map[];
    }>;
  }>;
}

interface ObjectKind {
  id: string;                      // "galaxy" | "galaxy_group" | "star_cluster" | "nebula" | "supermassive_black_hole" | "star" | "star_system" | "white_dwarf" | "neutron_star" | "black_hole" | "planet" | "dwarf_planet" | "moon" | "asteroid" | "comet" | "ring_system" | "surface_feature" | "satellite" | "probe" | "debris" | "barycenter", then other kinds by name
  count: number;
  size_bytes: number;              // its object entries, global and localized, its part of the position files, and its part of the served extrasolar files
  position_bytes?: number;         // the part of `size_bytes` in position files
  localized?: Record<string, number>; // items with text of their own, by language; "any" counts each item once. Absent for a part of other kinds
  part_of?: string[];              // the kinds that also count these objects: no sum of the rows adds this one
  sources: Array<{                 // most items first, then by key
    key: string;                   // "orbit:<archive id>" for the archive of the orbit, a provider key of the object panel, "pck", "damit", "wikipedia", "commons", "taxonomy:<id>" or a catalogue of the star panels ("gaia-dr4", "hipparcos-2007", "nasa-exoplanet-archive", …)
    objects: number;               // items that the source feeds
  }>;
  works?: number;                  // distinct URLs of the works that the entries cite
  systems?: number;                // ring_system only: the bodies with catalogued rings
}

interface Credit {
  source?: string;                 // page of the source; a model can have none
  organisation: string;
  attribution?: string;            // credit line
  credits?: Credit[];              // a map made from several works: each of them. The fields above then join them
}

interface Ring {
  id: string;                      // bundle, "inner" | "primary" | "outer"
  inner_radius_km: number;         // from the centre of the body
  outer_radius_km: number;
  samples: number;
  km_per_sample: number;           // radial distance between two samples
  size_bytes: number;              // the strip
  sources: Credit[];               // `attribution` is the title of the cited work
}

interface Model {
  slug: string;
  tiers: Array<{                   // the files, low before high
    name: string;                  // "low" | "high"
    triangles: number;
    size_bytes: number;
  }>;
  extent_m?: number;               // longest dimension; absent for a craft with no measured size
  sources: Credit[];
}

interface ShapeModel extends Model {
  provenance: "missions" | "radar" | "reconstruction";
}

interface CraftModel extends Model {
  objects: number;                 // objects whose `model_name` is the slug
  object?: { id: string; name: string };  // that object, where there is one
}

interface Map extends Credit {
  id: string;                      // bundle id, "naif-499_displacement"
  layer: "surface" | "clouds" | "night" | "glow" | "specular" | "topography";
  alternate?: true;                // a map that ranks below the best map of its body
  instrument?: { kind: string; name: string };  // an instrument layer (textures.md); its `layer` is "surface"
  frames?: number;                 // monthly maps and cloud overlays with more than one frame
  tiers: Array<{                   // the whole-globe images, coarsest first
    name: string;                  // "low" | "medium" | "high"
    width: number;
    height: number;
    size_bytes: number;            // all frames together
    m_per_px?: number;
  }>;
  height_step_m?: number;          // height maps: the step of the whole-globe images, which have 8 bits
  tiles?: {                        // present when the map has a tile pyramid
    max_level: number;
    width: number;                 // pixels of the finest level
    height: number;
    m_per_px?: number;
    tiles: number;                 // the map and its two polar caps, all frames, without the patches
    size_bytes: number;
    sources: Array<{
      role: "base" | "inset" | "detail";
      width: number;               // `full_width` of the source
      m_per_px?: number;
      lat_range?: [number, number];  // south and north edge of a source that covers a band
    }>;
    height_step_m?: number;        // height pyramids: the step of the 16-bit tiles
    height_accuracy_m?: number;    // the vertical accuracy that the source states
    height_accuracy_nearby_m?: number;  // the same between points at most about 1° apart, on gentle slopes
    patches?: Array<Credit & {
      id: string;
      name: string;                // proper noun, shipped as it is
      max_level: number;
      m_per_px?: number;
      lat: number;                 // centre of the mosaic, degrees, east positive
      lon: number;
      width_km?: number;           // east to west at the latitude of the centre
      height_km?: number;
      tiles: number;               // all levels of the patch
      size_bytes: number;
      structures?: {               // the buildings and trees on its ground
        tiles: number;             // mesh tiles, all levels
        size_bytes: number;
        credits: Credit[];         // the works that they are made from
      };
    }>;
  };
}
```

Notes:

- **A kind is the `type` of an object entry**, with these changes: all asteroid zones are one `asteroid` kind, a spacecraft is a `satellite` when its id is a NORAD id, else a `probe`, and an entry of the extrasolar catalogue has the kind of its object in the census (below). A `ring_system` item is a catalogued ring, gap or arc. Its bytes are the ring fields of its body's entries. A `surface_feature` item is a line of a label file of `nomenclature/labels/en`.
- **A gzip file can hold more than one kind.** The export splits its size between them by the raw bytes of their entries, rows or bodies. A probes file is all `probe`. The sizes of all the rows but those with `part_of` add up to the size of `objects/`, `position/` and `nomenclature/`, and the `size_bytes` of the census. Image files are not counted.
- **The extrasolar catalogue counts its own objects**: `galaxy`, `galaxy_group`, `star_cluster`, `nebula`, `supermassive_black_hole`, `star`, `star_system` and `planet` add the `count`, `size_bytes` and `sources` of the census in the served `v1/x/metadata.json` (`objects`, [extrasolar.md](extrasolar.md)). An object entry of the catalogue (`x-<id>`, `x-<host>-b-<n>`) is one of them, so it adds its bytes, text and sources, not its count, and its kind is the one that the census gives it: a point that holds two or more stars and a resolved system are a `star_system`, and a held star, whose home is System, is a `star`, also of the type `black_hole`. An entry goes by its home table where that is Redshift (`galaxy`), Population (`star_cluster`), Galaxy group (`galaxy_group`), Extended (`nebula`) or Black-hole mass (`supermassive_black_hole`), whatever its type. An entry of the type `galaxy` is a `galaxy`: the census gives it the source `literature`, the papers of the galaxy list, and its entry adds `wikidata`, `commons` and `wikipedia`. With no served `v1/x/`, the entries count for their kinds, and the export logs a warning.
- **`white_dwarf`, `neutron_star` and `black_hole` are parts of other kinds** (`part_of`): the members of the `white-dwarf`, `neutron-star` and `black-hole` families, published and estimated, as the `compact_families` list of `metadata.json` counts them and as their family pages show them. White dwarfs and black holes are `star`; a neutron star is also a `star_system` when its pulsar is the node of a resolved binary. Black holes are also `supermassive_black_hole` once the `supermassive-black-hole` family has members, and then take all its `sources`. Their other `sources` are the counts of `star` and `star_system` added for each row's own catalogues, as a catalogue of a binary also feeds its node: the white-dwarf catalogues; the pulsar and magnetar catalogues; BlackCAT and WATCHDOG. Their `size_bytes` are the White-dwarf fit and Pulsar timing tiles, which `star` and `star_system` also count, and none for the black holes. They have no `localized`. The X-ray binaries and ULX candidates have no row: they are star systems or stars. An export without a family has no row for it.
- **An item has text of its own in a language when its entry there has a `description` or a `wikipedia` block.** A name does not count, because a missing label falls back to another language. A ring feature counts when it has an `extract` or a `url`.
- **`sources` follow the source list of the object panel.** A pole with no `source` is from the PCK kernels. Radii are from the PCK kernels unless an occultation or photometry fit gives them: that fit is a cited work, as are the `sources` of the atmosphere, temperature, interior, activity and radiation blocks and the `position_sources`. `wikipedia` counts the items with an article in at least one language.
- **`m_per_px` is the ground size of one pixel at the equator**: `2π · radius_km / width`. It is absent where `radius_km` is absent.
- **The coarser of the grid and the source sets the scale of a pyramid.** The finest level is the first one that is as wide as the finest source, so its pixels can be smaller than those of the source. `tiles.m_per_px` then states the source. A patch follows the same rule: a 0.25 m mosaic sits at level 16, whose pixels are 0.16 m, and its `m_per_px` is 0.25.
- **The coarser of `height_step_m` and `height_accuracy_m` limits the heights of a pyramid.** The step is a property of the tile format, so on its own it does not tell how good the heights are. Without `height_accuracy_m`, the accuracy of the source is unknown.
- **`sources` are the `layers` of the pyramid descriptor.** `base` is the first one and covers the whole body. An `inset` replaces it over a band. A `detail` source is a brightness layer: the colour stays that of the base. An alpha mask is not a source: it is listed as its own map.
- **The credit of a map is that of its pyramid** where it has one, because a pyramid can come from another source than the whole-globe images. A map with no pyramid has the credit of its bundle. A patch has its own. The fields are those of `credits.json`, without the licence.
- **Sizes do not overlap.** `tiers[].size_bytes`, `tiles.size_bytes`, each `patches[].size_bytes` and each `patches[].structures.size_bytes` count different files. The page adds the tiers and the pyramid for the row of a map, and gives each patch a row of its own.
- **Worlds are in the order of the page**: the systems from Mercury to Pluto, the planet before its moons, the moons by number, then the bodies in no system.
- A bundle whose id is not an object, such as the star map, has no row.
- **`km_per_sample` counts the two edges of a ring bundle as samples**: `(outer_radius_km - inner_radius_km) / (samples - 1)`.
- **The `high` file of a model gives the page its triangles.** The ingest picks `low` and `high` by size on disk, so `low` can have more triangles than `high`. The two files can be equal.
- **`extent_m` is `true_scale.max_extent_km` for a shape and the high tier's `scale_meters` for a craft.**
- **The credit of a shape is that of its metadata**, with the citation of the data set as the credit line. A craft model has one credit for each author of its files, the author of `high` first, with the page of the highest file of that author.
- **`craft` holds each model that is not the shape of a world**, in the order of the page: `probe`, `earth_sat`, `station`, `lander`, `robot`, `rocket`, `generic_sat`, `comparable`, then other kinds by name. `objects` counts the `Object` rows that the map draws with the model. Rockets and scale references have none.
- **The shapes from light curves have no rows of their own.** They are too many to list, so `lightcurve` gives their totals. Their credit comes from `MODEL_CATALOGS`.
