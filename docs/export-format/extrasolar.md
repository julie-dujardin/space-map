# Extrasolar objects (`v1/x/`)

The objects outside the solar system: their record tiles, one tree per table, the render trees of the Milky Way and of the galaxies, the constellation figures of the sky cultures, and the exoplanets with one file per planetary system. The star systems are a table of their own: a binary is a system of two, and the pairs inside a system are systems too. The galaxies, the star clusters and the groups of galaxies have a table each. `space-map-export --only extrasolar` builds them from the extrasolar registry and its tables. They are not part of the main export: the stars alone are over half a million files, and the host of the main export has a file limit. They are written to the tile tree, `space-map-tiles/v1/x/`, and are served with the surface tiles, from `PUBLIC_TILES_URL`. Without that URL a client has no stars and no `/x/` pages.

An object has one ID for all its files. The ID, its URL form and its check are in the design of the registry: `id = serial·2^29 + table·2^24 + cell`, with `cell` the HEALPix level-10 nested cell (ICRS) and `table` the home table. A client decodes it with division, never with bit operators: `cell = id % 2^24`, `table = floor(id / 2^24) % 32`, `serial = floor(id / 2^29)`.

## Directory structure

```
v1/x/
  metadata.json                          (not gzipped) entry point: format, tokens, tables, trees, credits
  families.json                          (not gzipped) the brightest stars of each family, for the main export; clients do not read it
  metadata/split.bin.gz                  split table of the Metadata tiles
  metadata/{level}/{pixel}.bin.gz        Metadata record tiles
  point-source/split.bin.gz              split table of the Point source tiles
  point-source/{level}/{pixel}.bin.gz    Point source record tiles (table 1)
  binary-orbit/split.bin.gz              split table of the Binary orbit tiles
  binary-orbit/{level}/{pixel}.bin.gz    Binary orbit record tiles (table 2)
  system/split.bin.gz                    split table of the System tiles
  system/{level}/{pixel}.bin.gz          System record tiles (table 3): the star systems
  redshift/split.bin.gz                  split table of the Redshift tiles
  redshift/{level}/{pixel}.bin.gz        Redshift record tiles (table 4): the galaxies
  population/split.bin.gz                split table of the Population tiles
  population/{level}/{pixel}.bin.gz      Population record tiles (table 5): star clusters and associations
  galaxy-group/split.bin.gz              split table of the Galaxy group tiles
  galaxy-group/{level}/{pixel}.bin.gz    Galaxy group record tiles (table 6): groups, clusters and superclusters of galaxies
  pulsar-timing/split.bin.gz             split table of the Pulsar timing tiles
  pulsar-timing/{level}/{pixel}.bin.gz   Pulsar timing record tiles (table 7): the pulsars and magnetars
  white-dwarf-fit/split.bin.gz           split table of the White-dwarf fit tiles
  white-dwarf-fit/{level}/{pixel}.bin.gz White-dwarf fit record tiles (table 9)
  interior/split.bin.gz                  split table of the Interior tiles
  interior/{level}/{pixel}.bin.gz        Interior record tiles: the stars' interiors, curated or fitted
  mw/node/{name}.bin.gz                  Milky Way render nodes
  mw/id/{name}.bin.gz                    the ID column of each render node
  gx/node/{name}.bin.gz                  galaxy render nodes
  gx/id/{name}.bin.gz                    the ID column of each galaxy render node
  gx/shape/{name}.bin.gz                 the shapes of the galaxies of a galaxy render node
  skycultures/{key}.json.gz              a sky culture: figures, members and star names
  skycultures/stars/{shard}.json.gz      the figures of each star, in every culture
  planets/index.json.gz                  every planet host: its system, planet numbers, place and outer orbit
  planets/{key}.json.gz                  one planetary system: its hosts and planets, with orbits in the scene's frame
  systems/index.json.gz                  the star systems that a page draws up close, with their held stars
```

Each `.bin.gz` file is gzip around one payload in the container format below. A `.json.gz` file is gzip around UTF-8 JSON. The server sends it as `application/octet-stream` with no `Content-Encoding`, and the client decodes it with `DecompressionStream('gzip')`. A client fetches each file as `{PUBLIC_TILES_URL}/v1/x/{path}?v={token}`, with the token of its table or tree.

## Container

All numbers are little-endian. The payload starts with a header of 32 bytes:

| Offset | Type     | Field |
|--------|----------|-------|
| 0      | char[4]  | Magic `SMXS` |
| 4      | uint16   | Format version (1) |
| 6      | uint8    | Kind: `1` record tile, `2` split table, `3` render node, `4` render IDs, `5` volume of the dust nest ([dust.md](dust.md)) or the light grid ([glow.md](glow.md)), `6` table of the light grid's H II regions ([glow.md](glow.md)), `7` render shapes |
| 7      | uint8    | 0 |
| 8      | char[16] | Token of the table or tree, 16 ASCII hex digits |
| 24     | uint32   | Row count `n` |
| 28     | uint16   | Column count |
| 30     | uint16   | Info length `h`, a multiple of 8 |
| 32     | `h` bytes | Info block of the kind (below) |

The column directory follows the info block. For each column:

| Type | Field |
|------|-------|
| uint8 | Type code (below) |
| uint8 | Flags. Bit 0: the first buffer is a validity bitmap |
| uint8 | Buffer count `b` |
| uint8 | Name length `L` |
| `L` bytes | Column name, UTF-8 |
| `b` × (uint32, uint32) | Byte offset and byte length of each buffer, from the start of the payload |

The directory entries are not aligned; read them with a `DataView`. Each buffer starts at a multiple of 8 bytes from the start of the payload. If the payload is the start of its own `ArrayBuffer`, as `await response.arrayBuffer()` gives, a client makes each buffer a typed array without a copy: `new Float32Array(buffer, offset, length / 4)`.

The validity bitmap has `ceil(n / 8)` bytes. Row `i` has a value when bit `i & 7` of byte `i >> 3` is 1. When there is no bitmap, every row has a value. A float with no value is also NaN in the data, and an integer with no value is 0.

| Code | Type | Buffers after the bitmap | Read as |
|------|------|--------------------------|---------|
| 1 | `bool` | `n` bytes, 0 or 1 | `Uint8Array` |
| 2 | `int8` | `n` values | `Int8Array` |
| 3 | `int16` | `n` values | `Int16Array` |
| 4 | `int32` | `n` values | `Int32Array` |
| 5 | `uint8` | `n` values | `Uint8Array` |
| 6 | `uint16` | `n` values | `Uint16Array` |
| 7 | `uint32` | `n` values | `Uint32Array` |
| 8 | `float32` | `n` values | `Float32Array` |
| 9 | `float64` | `n` values | `Float64Array` |
| 10 | `id` | `n` float64 values, each an integer below 2^53 | `Float64Array`: exact JS numbers, no BigInt |
| 11 | `string` | offsets (`n + 1` × uint32), UTF-8 bytes | row `i` is bytes `offsets[i]` to `offsets[i + 1]`, through `TextDecoder` |
| 12 | `dict` | codes (`n` × uint16), dictionary offsets (`k + 1` × uint32), dictionary UTF-8 | row `i` is dictionary string `codes[i]` |
| 13 | `cross_ids` | list offsets (`n + 1` × uint32), codes (`m` × uint16), id offsets (`m + 1` × uint32), id UTF-8, pair offsets (`2k + 1` × uint32), pair UTF-8 | see below |
| 14 | `bits` | `ceil(n / 8)` bytes, bit `i & 7` of byte `i >> 3` | the split table |
| 15 | `uint64` | `n` values | `BigUint64Array`: exact integers past 2^53, as BigInt |
| 16 | `float32_list` | offsets (`n + 1` × uint32), values (`m` × float32) | row `i` is values `offsets[i]` to `offsets[i + 1]`: `values.subarray(offsets[i], offsets[i + 1])` |
| 17 | `list` | offsets (`n + 1` × uint32) | row `i` is items `offsets[i]` to `offsets[i + 1] − 1` of its item columns (below) |
| 18 | `float16` | `n` IEEE half floats | `Uint16Array`, as a WebGL half float attribute or through a decoder |

A `list` column holds only the item offsets of its rows; `m = offsets[n]` is its item count. Its items are the columns that follow it in the directory, named with a dot after its name: `<list>.<field>` for each field of a struct item (`members.id`, `members.kind`, …), or `<list>.item` for a list of plain values (`sources.item`). An item column is a column of any type with `m` rows, and has its own validity bitmap of `ceil(m / 8)` bytes. It can be a `list` in turn: `members.known` lists the words of each member, in `members.known.item`. A client reads an item column with the reader of its type, at item rows: the members of row `i` are rows `offsets[i]` to `offsets[i + 1] − 1` of `members.id`, `members.kind` and the other `members.` columns. A null row has no items. `metadata.json` lists the item columns after their list, in file order.

A `cross_ids` column lists the catalogue ids of each row, as (catalogue, release, catalogue id). The entries of row `i` are `j = list[i]` to `list[i + 1] − 1`. Entry `j` has catalogue `pair[2·codes[j]]`, release `pair[2·codes[j] + 1]` and catalogue id string `j` of the id strings. `pair` is the string list of the last two buffers. The entries of a row are sorted by catalogue, release and catalogue id.

The bytes are deterministic: gzip with mtime 0 and level 9. The first 32 bytes of the payload sit in a stored deflate block of their own.

### Kinds

| Kind | Info block | Columns |
|------|------------|---------|
| 1 record tile | 8 bytes: uint32 pixel, uint8 level, uint8 table number (0 for Metadata and Interior, which have none), 2 bytes 0 | every column of the table, in the order that `metadata.json` lists |
| 2 split table | none | `split` (`bits`), one row per pixel of the tile tree |
| 3 render node | 80 bytes, 120 in a tree with shapes (`gx`), below | `x`, `y`, `z`, `range`, `mag`, `colour` (`float32`), `class` (`uint8`), `size` (`float32`) |
| 4 render IDs | none | `id` (`id`), the rows of its node in the same order |
| 6 table | none | the columns that its section names, one row an item: the H II regions of [glow.md](glow.md) |
| 7 render shapes | none | the `shape_columns` of its tree, a row for each row of its node, in the same order |

Info block of a render node:

| Offset | Type | Field |
|--------|------|-------|
| 0 | float64 × 3 | Centre of the node's box (pc) |
| 24 | float64 | Half size: distance from the centre to each face (pc) |
| 32 | float32 | Smallest visibility range of the node's rows (pc) |
| 36 | float32 | Largest visibility range of the node's rows (pc) |
| 40 | float32 × 8 | For child octant `k`, the largest visibility range in its subtree, 0 when there is no child |
| 72 | uint8 | Depth (root 0) |
| 73 | uint8 | Child mask: bit `k` is set when child `k` exists |
| 74 | 6 bytes | 0 |
| 80 | float32 | `gx` only: the node's shape range, 0 with no shape file |
| 84 | float32 × 8 | `gx` only: for child octant `k`, the child's shape range |
| 116 | 4 bytes | `gx` only: 0 |

## Tokens

Each table and each tree has a token: the first 16 hex digits of SHA-256 over, for each of its files sorted by path, the path relative to `v1/x/`, a zero byte and the SHA-256 of the payload with the token field set to zeros. The split table is one of the files of its table, and the ID files are files of their tree. `metadata.json` and `families.json` are not in any token.

`metadata.json` lists the tokens, every URL carries its token as `?v=`, and every file repeats it in its header. A file whose header token is not the one that the client expects comes from another export: the client shows the reload prompt. This also catches an edge cache that serves a new file under an old URL. A table that did not change keeps its token, and its files stay cached. A table that changed gets a new token and new URLs for all its files.

## Record tiles

A table is cut into HEALPix nested pixels, ICRS. A tile at level `L` (0 to 10) and pixel `p` holds the rows whose ID has its cell (level 10) in that pixel: cells `p · 4^(10 − L)` to `(p + 1) · 4^(10 − L) − 1`. The 12 level-0 pixels are the roots. A pixel splits into its four children `4p` to `4p + 3` at level `L + 1` while it holds more rows than `max_rows` of the table, down to level 10, the level of the cells. A leaf of this tree is a tile. Every leaf has a file, also a leaf with no rows.

The split table has one bit per pixel of the tree, also for the leaves and the level-10 pixels. The bits are in pre-order: root 0, then the subtrees of its children if it splits, then root 1, and so on to root 11. A client walks the bits once when it loads the split table:

```ts
const leaves: { level: number; pixel: number; first: number }[] = [];
let at = 0;
function visit(level: number, pixel: number) {
	const split = (bits[at >> 3] >> (at & 7)) & 1;
	at++;
	if (split) for (let k = 0; k < 4; k++) visit(level + 1, 4 * pixel + k);
	else leaves.push({ level, pixel, first: pixel * 4 ** (10 - level) });
}
for (let root = 0; root < 12; root++) visit(0, root);
// at === row count of the split table
```

The leaves come out in cell order, so the tile of a cell is the last leaf whose `first` is not above the cell: a binary search on `first`. The tile is at `{slug}/{level}/{pixel}.bin.gz`.

The rows of a tile are sorted by ID, so a client finds a row by binary search on the `id` column. Each tile holds the columns of its table, less those that Point source leaves out, then the columns that the export computes (Metadata's families, Point source's surface values); `metadata.json` lists them with their types.

### Metadata

Every live ID has a row. The ID is in the `id` column; there is no table number.

| Column | Type | |
|--------|------|-|
| `id` | id | |
| `name` | string | IAU proper name (the WGSN list, which holds the NameExoWorlds star names; a NameExoWorlds star name outside that list comes with the host rows), else for a planet host the name in its exoplanet catalogue, else the English label of its Wikidata item when that is no catalogue number ("T Tauri", "Teegarden's Star", "Gliese 105"), else a Bayer or Flamsteed designation with the Greek letter spelled out ("Alpha Canis Majoris"), a WR number, a GCVS name, the designation of the star system that the star alone stands for (a SIMBAD system with one point), `HD n` or `HIP n` (the star's, else those of the system whose primary it is, within 10″), a SIMBAD NAME, a designation in a cluster where SIMBAD's main identifier is from a survey, SIMBAD's main identifier, a Wikidata label that is a catalogue number (HD, HR, HIP, BD, CD, TYC, UCAC, 2MASS, IRAS and the like: "2MASS J03140344+1603056", `name_source` `wikidata`), or `Gaia DR4 n`. A Wikidata label that is a Gaia id or a SIMBAD identifier names nothing. A star whose SIMBAD identifiers hold one Gaia DR3 id takes `Gaia DR4 n` over a main identifier from a survey (2MASS, Tycho, UCAC, WISE …). A name has no SIMBAD prefix: no `NAME` and no object type (`V*`, `**`, `EM*`, `Cl*`). Where the object type is the whole catalogue acronym (`C* 2905`), the identifier keeps it. A resolved star system (System, below) takes the label of the Wikidata item about it, else SIMBAD's designation of the system object without a component letter ("Alpha Centauri", "Castor"), else `WDS J<WDS id><letters>`, else none: a client then composes a name from its primary. A point keeps its own name. An IAU name is the component's that the WGSN list names: Castor is the point that holds Castor Aa and Ab. A galaxy of the galaxy list (Redshift, below) has its name there ("Milky Way"). Any other galaxy takes the label of its Wikidata item, else SIMBAD's main identifier or the name in its catalogue, from the first of LVDB, LVG, HECATE, Cosmicflows-4, NED-LVS, DESI DR1 (`DESI J…`) and SDSS DR17 (`SDSS J…`, from the plug position, truncated as SDSS's names are) that holds it. A cluster or a supercluster of galaxies takes the label of its Wikidata item, else SIMBAD's main identifier or the name in its catalogue, from the first of Einasto 2001 (the names in common use, with "Supercluster": "Shapley Supercluster", "Hercules Supercluster"; such a name beats a SIMBAD main identifier that is a designation), MSCC, SSCC, Abell, MCXC-II, PSZ2, eRASS1 and the clusters of MSCC's input catalogue that holds it. The Wikidata label of a galaxy, a cluster or a supercluster that repeats one of the item's SIMBAD identifiers or SIMBAD's main identifier of its object, where that is a designation, names nothing. A designation is a SIMBAD identifier with no `NAME` prefix ("SCl 205", "ACO 1656"), or SIMBAD's upper-case short form of a name ("NAME SUPERCL UMA"). A label that spells out such a form with "Supercluster" ("Caelum Supercluster" for "NAME CAELUM SUPERCL") repeats nothing. Such a name of a galaxy, a star cluster, a cluster or a supercluster, and its Wikidata label, are in one style: NGC, IC, UGC, UGCA, PGC, LEDA, AGC, Markarian and ESO numbers with no zero padding and a space after the acronym, as SIMBAD writes them ("NGC 296" for HyperLEDA's "NGC0296"); a space before the J of a survey's coordinates ("SDSS J025957.65+001545.4"); a Greek letter before a constellation spelled out as in a star's Bayer designation ("Beta Pictoris Moving Group" for "beta Pic Moving Group", "Nu Scorpii" for "ν Sco"); SIMBAD's upper-case form of a supercluster in words ("Aquarius A Supercluster" for "AQR A SUPERCL"). Other designations keep their catalogue's format ("MCG+00-08-066", "FSR 0031"). A group of galaxies takes the label of its Wikidata item (through SIMBAD's object of the group, below), else the name of its dominant, brightest galaxy and "Group" ("NGC 4697 Group"): the name that the galaxy catalogues give the galaxy, else SIMBAD's main identifier of it. A group of Tempel 2017 that joins no other catalogue's group takes the name of the SIMBAD galaxy within 1.5″ of the brightest of its own galaxies (a galaxy that a Tully catalogue lists is in that catalogue's group). The galaxy names a group only when its identifier is a common name (SIMBAD's `NAME`) or a designation of Messier, NGC, IC, UGC, UGCA, Markarian (`Mrk`), ESO, MCG, CGCG or Zwicky (`Z`); a survey designation (2MASX, SDSS, WISEA, NVSS, 6dF …) gives the group no name. A group with no such name takes the PGC number of the galaxy, in SIMBAD's spelling ("LEDA 1181248 Group"): that number is the 1PGC that keys a group of the Tully catalogues, so each of those groups has a name. An association of groups takes the name of the dominant galaxy of its most luminous group by the same rule, and "Association" ("M 81 Association"), as Kourkchi & Tully 2017 name their associations. An X-ray binary that Gaia sees takes the label of its Wikidata item, else its catalogue name (X-ray binary, below), before SIMBAD's, whose best name is often its donor's; the root of one that Gaia does not see takes its catalogue name |
| `name_source` | dict | the source of the name: `iau-wgsn`, `nasa-exoplanet-archive`, `exoplanet-eu`, `open-exoplanet-catalogue`, `wikidata`, `star-systems` (a resolved system's name from its trees), `galaxy-literature` (the galaxy list), the catalogues of galaxies, star clusters, clusters and superclusters (`lvdb`, `hecate`, `harris`, `einasto-2001`, `mscc`, `abell-aco`, `erass1-clusters` and the like), `fortin-lmxb`, `fortin-hmxb`, `watchdog`, `blackcat` (an X-ray binary's catalogue name), `simbad`, `mcgill-magnetars`, `atnf-psrcat`, `fast-gpps` (a pulsar that SIMBAD does not list, Pulsar timing below), `hipparcos-2007` (designations from XHIP), `hipparcos-1997`, `gaia-dr4` |
| `class` | dict | what the object is: `star`, `white dwarf`, `brown dwarf`, `pulsar`, `magnetar`, `binary pulsar` (a pulsar and a companion that no catalogue resolves, Pulsar timing below), `black hole` or `neutron star` (a held star only, Held stars below), `X-ray binary` (a point that holds an X-ray binary whose compact object is not known, or the root of one that Gaia does not see) or `galaxy`, and for a node of a star system, point or resolved, `binary star` (two stars below it) or `multiple star` (three or more). A node is always `binary star` or `multiple star`, also a point that a catalogue calls a white dwarf, brown dwarf or pulsar: its members tell what its objects are. Any other object takes a specific class from any source first (`white dwarf`, `brown dwarf`, `pulsar`, `binary pulsar`, `magnetar`; the last three from the pulsar catalogues, Pulsar timing below), then `star`, so the default `star` of one source never replaces the specific class of another. A white-dwarf catalogue gives the class `white dwarf` to its confirmed and candidate white dwarfs; the White-dwarf fit row's `class_basis` tells them apart (White-dwarf fit, below). A point that holds one object keeps the class of that object. A group of galaxies is `galaxy group`, a cluster of galaxies `galaxy cluster` (also a group that is a cluster), a supercluster `supercluster`, an association of groups `galaxy association` |
| `class_source` | dict | the source of the class, in source order within each step of `class`: `star-systems` (the class of a node, and of a held star: `star` or `black hole`), `galaxy-literature` (a galaxy), `fortin-lmxb`, `fortin-hmxb`, `watchdog` and `blackcat` (`X-ray binary`), the catalogues of galaxies, then of clusters, superclusters and associations of galaxies before those of groups (a group that is a cluster is a `galaxy cluster`), then of star clusters, the exoplanet catalogues, `mcgill-magnetars`, `atnf-psrcat`, `fast-gpps` (Pulsar timing below), `simbad` (its object type: `WD*` is a white dwarf, `BD*` a brown dwarf; the candidate types `WD?` and `BD?` give no class), the catalogues of white-dwarf spectra `obrien-2024`, `gentile-fusillo-2021` and `desi-dr1-white-dwarfs` (a confirmed or candidate white dwarf), `gaia-dr4`, `hipparcos-2007`, `hipparcos-1997` |
| `system` | id | the root of the ID's star system, for every node but the root and every star of a system; null for a root and for an ID in no system. A client finds the whole system in the root's System row |
| `parent` | id | the next level up in the tree of galaxies and clusters: the host galaxy of a satellite or of a star cluster, the group of a galaxy, the supercluster or association above a group or a cluster of galaxies, the supercluster that holds a piece of a supercluster, the cluster of a star. A star of a system has none: the root of its system holds it. Null at the top, for the Milky Way's stars outside any cluster, and for a galaxy in no group. The `members` of a Population or Galaxy group row list its children |
| `cross_ids` | cross_ids | every catalogue id of the object: catalogues `gaia/dr4`, `gaia/dr3` (the DR3 id that the star's DR4 row claims), `hip/2007`, `hd/1949`, `simbad/oid`, `iau/wgsn`, `wikidata/qid`, `literature/star`, `atnf/psrcat`, `mcgill/magnetar`, `gpps/number` (the pulsar catalogues, Pulsar timing below), on a star that the WDS gives by position only `wds/component` (`<WDS id> <letter>`; never on the object of a WDS node that holds it, or of a component near it in its WDS system, such as the point that holds its pair), on a star that the MSC gives by position only `msc/component` (alike), and on a resolved star system its catalogue ids under the catalogue `star-system`, with the catalogue of the id as the release: `star-system/msc` (`14396-6050 AB`), `star-system/wds` (`14396-6050` or `14396-6050 AB`), `star-system/simbad` (the oid of SIMBAD's system object, such as `* alf Cen`), `star-system/el-badry` (the pair, `<source_id>+<source_id>`), and for a system that no catalogue names `star-system/primary` (`<catalogue>/<release>/<id> <rank>`: an id of its primary, and the number of resolved systems of that primary inside it, 0 for the innermost). A star never has a `star-system` id, so the row of a star never takes the ID of a system. A resolved system keeps its ID from one ingest to the next by these ids. An object has at most one `wikidata/qid` id. The classes of an item (P31) tell what it is about: a star, a system, both, or neither; a class that is a kind of star and of star system, such as an eclipsing binary, counts as a star class. Of the items that reach one object, an item about a star wins, then one about neither, then one about both, then one about a system; then the claim by HIP, Gaia DR3 and HD, in this order; then the most articles in the site's languages; then the lowest QID. An item about a star stays on its star. Any other item goes to the node of its system that its ids name (SIMBAD's system object of its HIP or HD number), else to the root of the system of its star, when that node has no item of its own; an item about neither stays on its star when its ids name no node, also when it loses the star to an item that goes to a node and no better item stays on the star. These items stay where their claim leads: the winner of a point that holds several stars, an item whose label names a component ("Alpha Centauri B"), and on a star in no system an item about both or about a system only, until a source gives the star's system (Mira, typed only binary star, with no Mira B in the trees). An item that finds its node taken stays on its star when it is about both and the star has no item, else it is left off. A `literature/star` id is the key of the star in the literature table of the repo (`constants/stars/literature.py`): `gaia/dr3/<source_id>`, `hip/2007/<n>` or `hd/1949/<n>`. A `galaxy/key` id is the key of a galaxy in the galaxy list (`constants/galaxies/literature.py`): `milky-way`. A galaxy keeps its ID from one ingest to the next by it. A `galaxy/claim` id is the key of an entry of the list that adds values to a galaxy of the catalogues (`m31`); each ingest makes it again from the list. The Wikidata item of a galaxy is the one that the list names. A galaxy of a catalogue has `pgc/leda` (its PGC number), `simbad/oid`, and the key of each catalogue that holds it: `lvdb/key`, `lvg/name`, `hecate/pgc`, `cosmicflows-4/pgc`, `ned-lvs/name` (NED's name of the object), `desi/targetid` (DESI's TARGETID) and `sdss/specobjid` (SDSS's SPECOBJID). A group of galaxies has `pgc-group/1pgc`, the PGC number of its dominant galaxy, and `tempel-group/2017` (Tempel 2017's group id) when it holds a Tempel group, and an association of groups `pgc-association/1pgc`, the 1PGC of its most luminous group. A cluster of galaxies has the id of each catalogue row that it holds: `aco/1989` (`ACO 1656`, `ACO S 373`), `mscc-cluster/2014` (a line-of-sight component of an Abell cluster in the input catalogue of MSCC: `A1656`, `A1367B`), `mcxc/ii` (`MCXC J1259.7+2756`), `psz2/2016` (`PSZ2 G057.80+88.00`), `erass1/dr1` (`1eRASS J000056.7-682010`), `simbad/oid` (never SIMBAD's `pgc/leda` ids of a cluster: they are galaxy keys), and `pgc-group/1pgc` or `tempel-group/2017` when it is a group. A supercluster has `mscc/2014` (`MSCC 310`), `sscc/2014` (`SSCC 12`) and `einasto-scl/2001` (`SCl 124`; `SCl X1` for a supercluster of table B2) |
| `mask` | uint32 | bit `n` is set when data table `n` has a row for the ID: bit 3 for a node of a star system, bit 4 for a galaxy, bit 5 for a star cluster or an association, bit 6 for a group, a cluster or a supercluster of galaxies or an association of groups, bit 7 for a pulsar, bit 8 for an X-ray binary, bit 9 for a star of a white-dwarf catalogue |
| `object` | bool | true when the site's object bundles hold an entry `x-<id>` for the ID ([objects.md](objects.md)): today, when it has a `wikidata/qid`, a `literature/star`, a `galaxy/key` or a `galaxy/claim` id |
| `alias_target` | id | null for a live ID |
| `families` | uint64 | the published families of the star: bit `n` is entry `n` of `families` in `metadata.json` (below); for a pulsar homed in Pulsar timing (table 7), those of its `class`; 0 for a node of a star system and for a galaxy |
| `families_estimated` | uint64 | the families that need an estimate (a Gaia DR4 estimate, the class of a candidate, or a Metadata class whose White-dwarf fit `class_basis` is `candidate`) and are not in `families`; 0 for a node of a star system |
| `spectral_type` | string | the MK spectral type that the families read (Families, below): the first of `simbad_sp_type`, `simbad_system_sp_type`, `sp_type` and `host_spectral_type` of the Point source row that holds, or the `star.spectral_type` of a held star; null where none holds, for a node of a star system and for any other row without a Point source row |
| `radius` | float32 | the star's radius in nominal solar radii, with the digits of its source: a client rounds it to show it (Radius, below): the one radius that a client draws and shows for the star; null for a star with none, a resolved star system, a point that holds several stars and stands for a held star, and any other row without a Point source row or a held star's `star` |
| `radius_source` | dict | where `radius` comes from: `literature` (a paper of the literature table), `jmdc` (an angular diameter), `literature-relation` (a paper's estimate from an empirical relation), `nasa-exoplanet-archive`, `exoplanet-eu`, `open-exoplanet-catalogue` (a planet host), `gaia-dr4-flame`, `gaia-dr4-flame-spec` or `gaia-dr4-gspphot` |

An alias is a row at the alias's own cell with only `id`, `mask` 0 and `alias_target`, which is the live ID at the end of its chain: a chain A → B → C is written A → C. A retired ID has no row, and its URL is a 404. An alias whose chain ends at an ID that is not live has no row either.

#### Families

The export computes the two family masks from the Point source row and the Metadata class of a star; the rules are in `constants/stars/families.py`. A star is in every family that its data supports, and a family adds its parents (a G-type main-sequence star is also `main-sequence` and `dwarf`). Every family is below the root family `classification` (stellar classification), so a star with a published family has it in `families`, and a star with only estimated families has it in `families_estimated`. A node of a star system, point or resolved, is no star. It has 0 in both and a null `spectral_type`, also when a catalogue gives its point a type. Its stars have the families. A held star has no Point source row, so its `star.spectral_type` is its MK spectral type. That type and the Metadata class go through the same rules, and the rules that read other Point source columns give nothing. A star with its own point reads its Point source row. A pulsar homed in Pulsar timing has no Point source row either: its `class` alone gives its published families (`pulsar` and `binary pulsar` give `pulsar`, `magnetar` gives `magnetar`, both below `neutron-star`), and it ranks after every star with a magnitude in `families.json`. Any other row without a Point source row, such as an alias, has 0 in both. The export writes the MK type that the rules read as `spectral_type`, so a client shows the type that gives the families. A client reads a mask as a `BigUint64Array` and tests bit `n` with `(mask >> BigInt(n)) & 1n`.

#### Radius

The export computes `radius` once, with one source order (`export/extrasolar/radius.py`), for the Metadata rows. The hosts of the planet files and the pages read it from there:

1. a measurement: `radius_literature`, then `angular_diameter` at the star's distance: its `distance` when `distance_source` is `literature` or `star-systems`, else `1000 / parallax` when `parallax_error` is over 0 and the parallax is over 5σ;
2. `radius_relation`, a paper's estimate from an empirical relation: a study of the star itself, not a measurement;
3. `host_radius`, the planet catalogues' radius of a host (`host_radius_source`);
4. `radius_flame`, then `radius_flame_spec`, then `radius_gspphot`.

A host of a planet with `transits` true (Planets, below) takes `host_radius` first, before a measurement: the catalogue derives the planet's radius from that star radius, so the two stay consistent.

The Gaia radii do not count for a compact star, one in the `neutron-star` or `white-dwarf` family (published or estimated, `families.compact`): what Gaia sees of a pulsar is mostly its companion. The star panel's values (Point source, "Surface values") and the Interior fit take the same test. `host_radius` does not count for a `neutron-star`: the catalogues give a pulsar the radius of a model neutron star. A held star reads its `star.radius` from `literature` as a measurement, and its `star.host_radius` as `host_radius`, so a transit host with a paper radius takes the catalogue's first too. A held star whose `star.dominant` is true (System, below) stands for its point, whose light is then its own: it takes the point's measurement when no paper gives its own, the point's relation estimate (`radius_relation`), and the point's Gaia radii unless the point is in a compact family, also when the point's Point source row is in another sky region. A star with none of these has no radius and draws as a point. A point that holds several stars stands for its first member when that held star's `star.dominant` is true, and then has no radius of its own. Else it takes its radius by the same order: also when its light can blend (Capella), and when its members are entries only (Megrez). A client that sizes a point reads the star that it stands for, its first member (`members[0].id` of its System row) when that held star's `star.dominant` is true, else the point itself, as a resolved system stands for its `primary`; the colour is that star's, else the point's. The search index's `drawable` and `diameter_km` follow the same rule.

A published family comes from catalogued classifications only:

- the MK spectral type, the first of `simbad_sp_type`, `simbad_system_sp_type`, `sp_type` (Hipparcos) and `host_spectral_type`. The letter and the luminosity class give the family (`K2 III` is `giant` and `red-giant`, `M4 V` is `red-dwarf`); a composite type gives its first star. A class without a luminosity class gives only the families of its letter: D (`white-dwarf`), W (`wolf-rayet`), C, R and N (`carbon-star`), S, MS and SC (`s-type-star`), L, T and Y. A white dwarf has no luminosity class: the V of `DAV` marks a pulsating star. `K5+III` is K5 III, SIMBAD's `G2_0` is class 0, `F(6)V` is F6 V and `ON8.5V` is O8.5 V. An Am type gives its hydrogen type: `kA2hA5mA7V` is A5 V. Where only one type comes before the metal type, that type is the hydrogen type: `A0mA1Va` is A0 Va. `Ba` after an F to M type marks a `barium-star`. The star-system trees use the same type;
- `simbad_otype`, `simbad_system_otype` and `host_simbad_otype`, one listed code each (`Mi*` is `mira-variable`, `Psr` is `pulsar`); a candidate type gives an estimate only (below). A stage that the object type gives joins the MK letter as a luminosity class does (`K0` with `MS*` is `k-type-main-sequence`);
- the Metadata class: `white dwarf`, `brown dwarf`, `pulsar` and `binary pulsar` as the object types `WD*`, `BD*` and `Psr`, `magnetar` as `magnetar` and `neutron-star`;
- `logg_literature` over 6.5 (`white-dwarf`): a paper's white dwarf. Main-sequence stars and giants are below 5, and the white dwarfs of O'Brien et al. 2024 above 6.7;
- `vartype_gcvs`, the GCVS type: UV or UVN, alone, with a subtype in brackets (`UVN(YY)`) or in a combined type (`UV+BY`), is `flare-star`; a type with `:` is uncertain and gives none (`UV:`).

A white-dwarf type in `simbad_system_sp_type` or `simbad_system_otype` gives nothing to a star with BP − RP over 1.4 that ESP-ELS does not tag a white dwarf (below; with no absolute G, the line cannot rule ESP-ELS out, and its tag alone keeps the type). In a pair of a white dwarf and an M dwarf, the M dwarf is often the brighter star (`PG 1210+464A`, BP − RP 1.79). Of the catalogued white dwarfs, 1% have BP − RP over 1.4.

Where the object type (or the object type `WD*`, `BD*` or `Psr` of the Metadata class) and the MK class give stages that cannot both hold, the source that independent evidence finds right more often wins, and the stage families of the other source are dropped (an object type keeps `variable-star`). A rule covers some MK letters only where the evidence differs by letter. The evidence is M_G against the main sequence of Mamajek (version 2022.04.16) at the star's BP − RP, both corrected with the extinction of GSP-Phot; the spectroscopic log g of APOGEE, GSP-Spec, LAMOST or ESP-HS; and the CatWISE W1 − W2 excess. For a pre-main-sequence type, the share of stars that are over-luminous (M_G more than 1 mag above the main sequence) or have a W1 − W2 over 0.3 is compared with that of MK stars of the same class and letters without such a type; the share above that background is the share of pre-main-sequence stars. The object type wins:

- `HB*`, `RG*` and `RR*` over V and IV: of the stars with evidence, 222 of 227 `HB*` and 181 of 183 `RG*` with V, 431 of 438 `RG*` and 192 of 195 `HB*` with IV, and 14 of 16 `RR*` with V are evolved (log g under 3.5, or M_G more than 2.5 mag above the main sequence);
- `HB*`, `RG*`, `RR*`, `AB*`, `Mi*` and `WV*` over I and 0: these are low-mass giants, often in globular clusters, and 31 of 35 with M_G are fainter than −3.5;
- `Or*` and `TT*` over V for F to M: 69% of these `Or*` stars and 64% of these `TT*` stars are pre-main-sequence stars;
- `Ae*` over V for B to M (64% for B, 52% for A, 81% for F to M) and over IV for A (64% of 6 stars);
- `BD*` over V for L3 and later, T and Y: from L3 on, a field dwarf is a brown dwarf (Dieterich et al. 2014, AJ 147, 94), and its V marks the gravity. 53 of the 111 `BD*` stars with V are of these types;
- `WR*` over an O or B first star that has a WN class too (`Ofpe/WN9`, `O2If*/WN5`, `O2If*-WN6`, `O2.5If*/WN6+OB`): these are Wolf-Rayet stars of a late WN type (Crowther & Smith 1997; Crowther & Walborn 2011). 28 of the 43 `WR*` stars with an O or B first star have one.

The MK class wins:

- over `Y*O` with V or IV for B to M: 44% (B), none (A) and none (F to M) of the stars with V are pre-main-sequence stars, and at most 10% of those with IV;
- over `Or*` with V for B and A: 45% and 32%;
- over `Or*` and `TT*` with IV for F to M: the background is MK class IV, because a subgiant is over-luminous too. 2% of these `Or*` stars and none of these `TT*` stars are pre-main-sequence stars;
- over `Y*O`, `Or*`, `TT*` and `Ae*` with III to 0: 26 of the 28 O and B stars are more than 1 mag over the main sequence, and 5 of the 7 A to M stars with a log g are giants;
- over `s*b` with II or III: 6 of the 7 stars with M_G are fainter than −5.

Other pairs are both true (`HB*` with III, a Cepheid with I, `BD*` with an L type) or have too little evidence, and keep the families of both: `AB*`, `Mi*` and Cepheids with V (5 stars for MK, 3 for the object type); `BD*` from M7 to L2 with V (58 stars), where the stars and the brown dwarfs meet; pre-main-sequence types of O stars, where the test does not work (the O stars without such a type are over-luminous against the Mamajek sequence too), and letter groups of fewer than 5 stars with evidence; `WR*` with an O or B first star without a WN class (`O3If*`, `B0I+WN`).

An estimated family uses at least one estimate:

- the SIMBAD candidate type `BD?` (`brown-dwarf`) or `WD?` (`white-dwarf`) in `simbad_otype` or `host_simbad_otype`. A `BD?` star with a Gaia M_G under 13 gets none: all 244 `BD*` stars with a parallax are fainter (M_G 13.9 and over), and the 5 `BD?` stars with a G magnitude and a 5σ parallax are brighter (M_G 7.6 to 12.0). M_G comes from a 5σ parallax, else from `distance`, else from `host_distance`: OGLE-2012-BLG-0358L, at 1,760 pc in its exoplanet catalogue, has M_G 6.5. A `WD?` star gets none where Gaia finds it red and not a white dwarf, as for the white-dwarf type of a system (above); none of the 6 `WD?` stars with a colour is. 5 of the 6 `WD?` stars with a colour lie on the white-dwarf sequence;
- the ESP-ELS spectral type tag `spectraltype_espels`, where `flags_espels_spectraltype` is 1 to 4: the data model advises caution for 5 and 6. F, G, K and M count. O, B and A do not: ESP-ELS confuses O tags with B tags, and most B tags fainter than G 15 are cooler than 7,000 K (Gaia DR4 documentation, Sect. 16.4.3.3). `AGBC` gives the letter C, only with the quality 0, which marks the golden sample of carbon stars. The quality 7 marks a tag set from a GSP-Phot Teff over 7,500 K, and no tag counts with it;
- the stage of an O or B star (an MK letter) from ESP-HS: `main-sequence` where `logg_esphs` is from 3.5 to 4.5, `giant` below 3.5. 3.5 is the lowest log g of the main sequence in the MIST v1.2 solar tracks with rotation (3.41 to 3.55 from 7,500 to 30,000 K). Above 4.5 there is no stage: the MIST main sequence stops at 4.33, and of the O and B stars with an MK class above 4.5, fewer than half are on the main sequence (the others are mostly hot subdwarfs and white dwarfs). ESP-HS gives supergiants the log g of giants, so a supergiant can have the `giant` stage. `teff_esphs` must be in the range of the letter's ESP-ELS tag (Creevey et al. 2023, A&A 674, A26, Table A.1): 9,790 to 30,000 K for B. O goes from 22,500 to 50,000 K (the hottest ESP-HS spectra): ESP-HS fits O stars too cool, and 95% of the MK O stars with ESP-HS values are over 22,500 K (76% over 30,000 K, the edge of the O tag). An emission-line star has no stage, because its emission lowers its log g: `classlabel_espels` `beStar`, `simbad_otype` or `simbad_system_otype` `Be*`, `Be?`, `Em*`, `Ae*` or `Ae?`, or an `e` after the first star of one of the MK types (`B2Ve`, `B(0/3)ne`, `B5+IIIe`). With an MK class V, 33% (`Em*`) to 58% (`beStar`) of these stars have a log g under 3.5, against 6% of the other O and B stars. Against catalogued MK classes, the main-sequence stage is right for 68% of the B stars and 72% of the O stars, the giant stage (classes III to I) for 80% and 76%. FLAME gives these stars no stage. Its models stop at 10 M☉, and its GSP-Phot temperature is too low for hot stars. An ESP-ELS O or B tag gives no letter, so FLAME gives the stage of a star with such a tag and no MK letter: on such stars with an MK class, FLAME and ESP-HS give the right stage equally often (62%);
- the FLAME stage of the other stars, from `flame_spec` before `flame`, where the fit has a mass and a stage of 100 or more. Below 420 is `main-sequence`, below 490 `subgiant`, then `giant`;
- the ESP-ELS tag `WD`, where `flags_espels_spectraltype` is 1 to 4, with an absolute G over 5 + 3.5 (BP − RP), below the main sequence (`white-dwarf`): ESP-ELS also tags hot subdwarfs `WD`, and tags only stars brighter than G = 18.25. M_G comes from a 5σ parallax, else from `distance`, else from `host_distance`;
- `classlabel_espels`: `TTauri`, `HerbigStar`, `RedDwarfEmStar` (`red-dwarf`), `wC` and `wN` (`wolf-rayet`);
- `class_spicy`: `ClassI` and `FS` (flat spectrum) are `protostar`. SPICY lists candidates.

Of two of these labels that state the same, the first of the candidate type, `classlabel_espels`, the ESP-ELS tag `WD` and `class_spicy` counts: a SPICY protostar with the ESP-ELS label `TTauri` is an estimated `t-tauri`. SIMBAD types a star with both as a pre-main-sequence star (`Y*O`, `Or*`, `TT*`, `Ae*`) or gives it no stage.

Each family states the spectral letter of a star, its stage, both or neither. A published family or MK value stops each estimate of what it states: a star typed `K2 III` gets no estimated letter or stage, and a star typed `K0` can get an estimated stage. An estimate joins the published value of the other: `MS*` with the Gaia tag K is an estimated `k-type-main-sequence`. A variable star states neither, so it stops nothing.

### Point source (table 1)

Gaia DR4, Hipparcos, SIMBAD, the literature table, the distance catalogues, the metallicity catalogues, the class catalogues and the host stars of the exoplanet catalogues, with every field and its uncertainty. The columns come in groups. Each group comes from one source, named in its `*_source` column; all columns of a group are null when no source has a value. Units: positions in degrees (ICRS at `epoch`, a Julian year: 2017.5 for Gaia, 1991.25 for Hipparcos, 2000.0 for SIMBAD), position errors in mas (`ra_error` on ra·cos dec), parallax in mas, proper motion in mas/yr (`pmra` on ra·cos dec), magnitudes in mag, radial velocity and broadening in km/s, temperature in K, `logg` in log(cm/s²), metallicity in dex, GSP-Phot distance in pc, radii in nominal solar radii (695,700 km), FLAME luminosity in nominal solar luminosities (3.828 × 10²⁶ W), mass in solar masses, age in Gyr, gravitational redshift in km/s and bolometric correction in mag, `nu_eff_used_in_astrometry` and `pseudocolour` in 1/µm. Except for distance, whose percentiles are explicit columns, and `mass_literature`, whose bounds are a paper's, `*_lower` and `*_upper` are the 16th and 84th percentiles. `unreliable_astrometry` is DR4's flag of a likely spurious astrometric solution (`astrometric_quality` group). `metadata.json` lists the columns in order.

A planet host also has the group `host_star`, the star as its exoplanet catalogue gives it (`host_star_source`: `nasa-exoplanet-archive`, else `exoplanet-eu`, else `open-exoplanet-catalogue`): `host_name`, `host_distance` and `host_distance_error` (pc, the larger of the two errors), `host_v_mag`, `host_g_mag`, `host_k_mag` (mag), `host_spectral_type` and `host_simbad_otype` (the SIMBAD object type of the host's SIMBAD object from the exoplanet name resolution; the star families read it as they read `simbad_otype`). Its values are one group each, so each comes from the first catalogue in that order that has it, named in its own source column: `host_teff` (K), `host_radius` and `host_mass` (solar), `host_metallicity` (dex), `host_logg` (cgs), `host_age` (Gyr), with `host_teff_source` and so on. The `host_radius` group also has `host_radius_error`, the larger of the catalogue's two errors. Every other star has nulls there. When each planet of a point that holds several stars moves to a held star (System, below; a record drawn as its star does not count), the held stars that they move to take these values in their `star`, and the point has nulls in these groups. It keeps its `host_star` group: the catalogue's name, distance and magnitudes of the point. A point that keeps a planet keeps the values. A host that no other catalogue gives is a literature star. A host with no Gaia DR3 id or HIP number claims its SIMBAD object when that object has a row and no other host holds it. The host and the row are then one star, which keeps SIMBAD's astrometry group and the `host_star` group. Any other host without a Gaia or Hipparcos row takes its astrometry group from the exoplanet catalogue (`astrometry_source`), before SIMBAD, with RA, Dec, parallax and proper motion as the catalogue gives them and epoch 2015.5 for the archive (its positions are Gaia DR2's) or 2000.0 for exoplanet.eu and OEC. A planet host can also take its Metadata name and class from these catalogues (`name_source`, `class_source`); a literature star's class is `star`, `brown dwarf`, `white dwarf` or `pulsar`.

The `gspphot` group, with `radius_gspphot` and its bounds, and the `flame` group come from Gaia DR4's `ap_xp`, joined to `gaia_source` by `source_id`. They are model estimates, not resolved measurements, and stay null where Gaia has none. FLAME (Creevey et al. 2026b) derives the luminosity from G, `ag_gspphot`, the bolometric correction `bc_flame` and the parallax or the GSP-Phot distance, and the radius from the luminosity and `teff_gspphot`. The mass, the age and `evolstage_flame` come from BaSTI tracks fitted with the metallicity free. The tracks stop at the tip of the red giant branch, so a red clump star gets the parameters of a lower giant. `evolstage_flame` counts the phases of the BaSTI tracks from 100 at the zero-age main sequence: main sequence below 390, turn-off from 390, subgiant from 420 and giant from 490. The tracks end near 1300 at the tip of the red giant branch, but a few values run up to about 1770, and stars without a mass have a stage as well. `flags_flame` is as published: four digits ABCD (DR4 documentation, Sect. 16.3.5.7). A (0 to 3) rates the input from outside Apsis, B (0 or 1) warns on the Apsis input, C (0 to 3) warns on the uncertainties or on a mass under 0.5 M☉, where "one should be aware that ages are very uncertain" (C is 2 or 3 for every such mass and for no other), and D (0 to 6) names the values removed for being out of range, which are null. A non-zero digit does not drop a value.

A client shows the most accurate mass of a star, by its method: `mass_literature` (a paper on the star), then `host_mass` (the planet catalogue's, from a study of the host, such as Mann et al. 2019's relation for M dwarfs), then FLAME's grid fit, `mass_flame` before `mass_flame_spec`, a run whose C is 2 or 3 after the other run, then the star mass of a planet's fit (`star_mass`, Planets). A compact star takes no FLAME mass. The ranking does not weigh errors: the planet catalogues give none for the mass, and FLAME's percentiles leave out the systematics of its grid. The age is `age_literature` first (below), then `host_age`, then FLAME's. The stage and the gravitational redshift take FLAME's runs in the order of the mass, a run whose C is 2 or 3 after the other. A client shows no FLAME age of a run whose C is 2 or 3: the documentation calls these ages very uncertain. The column keeps the value.

The `flame_spec` group is FLAME's second run, on the temperature, gravity and metallicity that GSP-Spec measured on the RVS spectra. It comes from DR4 `ap_rvs` and has the columns of `flame` with `_spec` added (`radius_flame_spec`, `radius_flame_spec_lower`, …), in the same units. `flags_flame_spec` has the digits of `flags_flame`, and `evolstage_flame_spec` is 0 for some stars without a mass.

The `esphs` group holds `teff_esphs` (K) and `logg_esphs` (log(cm/s²)) of ESP-HS from DR4 `ap_hot` (method: Fouesneau et al. 2023, A&A 674, A28). ESP-HS fits the BP/RP spectra, and the RVS spectrum where it is good enough, with a solar composition. It runs on the stars brighter than G = 17.65 that ESP-ELS tags O, B or A, except the emission-line stars other than Be stars. The first digit of `flags_esphs` gives the mode: 0 with the RVS spectrum, 1 with BP/RP only. Against literature values, the temperature below 25,000 K has offsets of a few hundred K and a scatter of 300 K (A stars) to 2,000 K (B stars); above, it is 1,000 to 5,000 K too low. Log g has offsets up to 0.1 dex and a scatter of 0.2 to 0.4 dex. The group has no uncertainties: with the RVS spectrum, Gaia's are 5 to 10 times too small.

Close rendering takes `radius_flame`, else `radius_gspphot`, and `teff_gspphot` for a smooth, limb-darkened photosphere, with photometric colour as a fallback. Stars without a radius remain points.

The `gaia_classification` group also holds the class tags of Gaia DR4, as published: the ESP-ELS spectral type tag `spectraltype_espels` (`ap_xp`: O, B, A, F, G, K, M, `UCD`, `AGBC` or `WD`, for stars brighter than G = 18.25) with its quality `flags_espels_spectraltype` (1 best to 6, 0 for the golden sample of carbon stars, 7 for a tag set from a GSP-Phot Teff over 7,500 K), `flags_esphs` of ESP-HS (`ap_hot`), and the emission-line class `classlabel_espels` with `classlabel_espels_flag` (`ap_emission`, where the flag is `flags_espels_classlabel`).

Five more groups hold metallicities from spectra. Each group keeps the published values, and the reader applies the quality cuts. `gspspec` comes with the Gaia rows and `xhip_metallicity` with the Hipparcos rows. PASTEL, APOGEE and LAMOST join the Gaia rows by the DR3 `source_id` that the row claims at each ingest, and PASTEL also joins the Hipparcos rows by HIP number. A row that joins no star is left out. These three catalogues mint no ID and have no `cross_ids` entry. Their own ids are the columns `pastel_designation`, `apogee_id` and `lamost_id`. `pastel_source`, `apogee_source` and `lamost_source` name the row that the values joined: `gaia-dr4` (also a SIMBAD star or a planet host without a 5σ parallax) or `hipparcos-2007`.

- `gspspec`: Gaia DR4 GSP-Spec from the RVS spectra (`ap_rvs`, with [Fe/M] from `ap_chem`, joined by `source_id`; provenance `gspspec_source`). `mh_gspspec`, `fem_gspspec` and `logg_gspspec` with their percentiles, and `flags_gspspec`, the 58-character flag chain, as published. `mh_gspspec_calibrated` is DR4's calibrated [M/H] (`mh_gspspec_calib`). `feh_gspspec_calibrated` is DR4's calibrated [Fe/M] plus that [M/H] (`fem_gspspec_calib + mh_gspspec_calib`), null where the flags give extrapol > 0, FeUpLim > 0 or FeUncer > 1, or where `fem_gspspec` is null. Both are null where `mh_gspspec` is null, and outside the medium-quality sample of the DR4 documentation (Eq. 16.28) on the calibrated values: the vbroad and vrad flags (the first 6) at most 1, fluxNoise (the 7th) at most 3, extrapol (the 8th) at most 2, neg_flux (the 9th) at most 1, nanFlux, emission and nullFluxErr (the 10th to 12th) 0, Mflag (the 15th) at most 2; Teff over 3,500 K, log g between 0 and 5 and [M/H] at most 0.75; the Teff and log g terms that remove the cool giants; half-widths under 375 K in Teff, 0.5 in log g and 0.25 dex in [M/H].
- `xhip_metallicity`: the [Fe/H] of XHIP (Anderson & Francis 2012, V/137D) on the Hipparcos rows, provenance `xhip_metallicity_source`. `feh_xhip_error` is null where XHIP gives none. `feh_xhip_quality` is A (calibrated), B (calibrated, no error) or C (uncalibrated).
- `pastel`: PASTEL, 2020 version (Soubiran et al. 2016, B/pastel). A star gives the median of its [Fe/H] determinations (`feh_pastel`), their lowest and highest (`feh_pastel_min`, `feh_pastel_max`), their number (`feh_pastel_count`) and their bibcodes, space-separated (`pastel_bibcodes`). A few determinations are [M/H] or [Fe II/H]; they count as [Fe/H]. A designation gets its star by the first route that holds:
  1. Its HD or HIP number, through the Gaia best neighbour. When SIMBAD puts the name on another Gaia source within 10″ of the Hipparcos star, the SIMBAD source wins. It is the other component of a double. A Hipparcos star without a best neighbour also takes the SIMBAD source. When that source has no Gaia row (no 5σ parallax), the star joins the Hipparcos star by its HIP number, with all of its designations.
  2. Its J2000 position. Gaia and Hipparcos stars move to J2000.0 by their proper motion and must be within 3″. Where PASTEL gives V, the V of the candidate must agree to 0.3 mag; for a Gaia source, V comes from G and BP − RP (Riello et al. 2021). Where PASTEL gives no V, the candidate must be the only one and within 1″. When SIMBAD gives the name a Gaia source that is not a candidate, the match must also be within 1″. Of several candidates, the SIMBAD source wins, else the nearest.
  3. The Gaia DR3 id that SIMBAD gives the name.

  The designations of one star make one row. When SIMBAD has them as different objects, only the designations that SIMBAD puts on the Gaia source of the star stay; with none, the star has no row. `pastel_designation` is the HD or HIP designation where there is one, else the first.
- `apogee`: APOGEE DR17 (Abdurro'uf et al. 2022), the named ASPCAP values of `allStarLite`: `mh_apogee`, `feh_apogee`, `teff_apogee` and `logg_apogee` with their errors, and `snr_apogee`. SDSS leaves them blank where it flags the fit as bad. A star observed more than once keeps its row with the best S/N. A row joins by its Gaia EDR3 id, which APOGEE took from a cross-match of its 2MASS source. In crowded fields that id can name another star. So a row is left out when its G − H is more than 2.0 mag above the median G − H at its BP − RP, or more than 1.0 mag above it with a BP − RP more than 0.35 mag bluer than a dwarf at the ASPCAP Teff (Pecaut & Mamajek 2013).
- `lamost`: the LAMOST DR10 M dwarfs of Zhang, Zhang, Ting et al. 2025 (ApJS 277, 47; Zenodo 14030249, CC BY 4.0): `lamost_id` (the LAMOST designation), `mh_lamost`, `teff_lamost` and `logg_lamost` with their errors, `snr_i_lamost`, `activity_lamost` (Hα emission, for which the authors advise caution) and `vbflag_lamost` (0 none, 1 variable, 2 binary). A spectrum takes its Gaia DR3 id from the LAMOST DR10 v2.0 LRS catalogue of M stars, by `obsid`. A spectrum without one is left out, and so is one where the G of that catalogue differs from the G of Zhang et al. by more than 0.0001 mag: the two then name different sources, and the values belong to the source of Zhang et al. A spectrum without either G is left out too. A star with several spectra keeps the one with the best S/N in i, then the lowest `obsid`.

PASTEL, APOGEE and the LAMOST catalogue of M stars state no licence, so they are `non-commercial`, as the whole table is.

Two groups hold the classes of catalogues that do not measure the star: `gcvs` and `spicy`. They join the Gaia rows by the DR3 `source_id` that the row claims at each ingest, as PASTEL, APOGEE and LAMOST do, and `gcvs` also joins the Hipparcos rows by HIP number, as PASTEL does. A row that joins no star is left out, they mint no ID and have no `cross_ids` entry, and `gcvs_source` and `spicy_source` name the row that the values joined (`gaia-dr4`, `hipparcos-2007` or `hipparcos-1997`).

- `gcvs`: the General Catalogue of Variable Stars, GCVS 5.1 (Samus et al. 2017, Astronomy Reports 61, 80), from the Sternberg Astronomical Institute. `gcvs_name` is the designation as SIMBAD spells it (`V645 Cen`, `alf02 CVn`, `chi Cyg`, `EQ Peg A`), `vartype_gcvs` the variability type as published (`UV`, `BY+UV`, `M`, `EA/RS` …; `:` marks an uncertain type). The `V*` identifier of an entry names a SIMBAD object, from the SIMBAD star list or else from a query of all GCVS designations. The star is the one SIMBAD row that holds the light of that object: the object, the Gaia or Hipparcos point that holds it, or the only row of a system. A system of several rows is left out, because the GCVS does not say which component varies. The star joins by the Gaia DR3 id of that row, else by its HIP number, its own or the one of a system whose primary it is (within 10″). An object outside the SIMBAD star list joins by its HIP number, unless the Gaia best neighbour of that number is another source, because its Gaia DR3 id can lack a 5σ parallax. An entry without an id or a type, or that the GCVS marks as not existing or as another GCVS entry, is left out; a designation in another galaxy (`=LMC V1970`) does not mark one. Two entries that reach one star, by its Gaia DR3 id or its HIP number, keep the first in GCVS order.
- `spicy`: the Spitzer/IRAC candidate young stellar objects of the inner Galactic midplane, SPICY (Kuhn et al. 2021, ApJS 254, 33; IRSA, doi:10.26131/IRSA556). `spicy_id` is the SPICY number, `class_spicy` the class as published (`ClassI`, `FS` for flat spectrum, `ClassII`, `ClassIII` or `uncertain`), `alpha_spicy` the spectral index of the infrared SED that gives the class. SPICY lists candidates, so some are evolved stars or planetary nebulae with the same infrared excess. A candidate takes the Gaia DR2 counterpart that SPICY gives it, and that id goes to the nearest Gaia DR3 source in `gaiadr3.dr2_neighbourhood`, by angular distance, then magnitude difference. A candidate without one is left out; when two candidates reach one DR3 source, the one whose DR2 source is nearer stays.


GCVS and SPICY state no licence, so they are `non-commercial` too.

The distance group and the SIMBAD photometry:

| Column | Type | |
|---|---|---|
| `distance` | float32 | distance (pc) from a paper, the star's system, a SIMBAD parallax or a distance catalogue |
| `distance_lower`, `distance_upper` | float32 | bounds of the uncertainty (pc); either can be null. For `galaxy`, the error of the galaxy's distance, not its depth. For the distance of the star's system (`system-*`), the 1σ bounds of the system's distance, wider by the sky radius of each node above the star, so they hold the star |
| `distance_lower_percentile`, `distance_upper_percentile` | float32 | percentile (0–100) of each bound where published; null when a bound is an error or its percentile is unspecified |
| `distance_method` | dict | `parallax`, `photometric`, `cluster` (the distance of the host cluster), `association` (the distance of the star's OB association or cloud), `galaxy` (the distance of the host galaxy), `geometric` (parallax with a Galaxy prior), `expansion` (expansion parallax of a nebula), `dynamical` (parallax from a binary's orbit and masses), `model` (a fit to the object), or for the shared distance of the star's system, what gives the system its distance: `system-paper` (the most precise paper of a point of the system), `system-parallax` (a mean of measured parallaxes), `system-flagged` (a mean of flagged 5σ parallaxes: step 3 of the render tree) or `system-estimate` (a mean of distances that are no measured parallax: priors, groups of stars, host distances). The root's System row says more (`distance_sources`, `distance_paper`) |
| `distance_source` | dict | the first of `literature` (a paper chosen for the star, cited in its object entry), `star-systems` (the shared distance of the star's system, step 2 of the placement), `simbad-parallax` (a 5σ parallax that SIMBAD gives a weak named star: the `gaia-dr4` row of a SIMBAD star or a planet host with no 5σ Gaia parallax), `reyle-2021` (the 10 pc sample, Reylé et al. 2021), `ultracoolsheet` (Best et al.), `hunt-reffert-2024` (cluster members), `fortin-lmxb`, `fortin-hmxb`, `watchdog` and `blackcat` (the catalogue distance of an X-ray binary, whose `distance_catalogue` names the catalogue that gives it; its `distance_method` is null), `magellanic-clouds` (LMC and SMC members after Luri et al. 2021, at the distances of Pietrzyński et al. 2019 and Graczyk et al. 2020) that has the star. A value under `star-systems` is not kept |
| `simbad_b_mag`, `simbad_v_mag`, `simbad_g_mag` | float32 | B, V and Gaia G that SIMBAD compiles from the literature (mag) |
| `simbad_sp_type` | string | the spectral type as SIMBAD gives it |
| `simbad_otype` | dict | SIMBAD's object type code (`*`, `**`, `V*`, `Em*` …), set for every star that SIMBAD lists |
| `simbad_system_sp_type` | string | the spectral type of the nearest SIMBAD system above the star that has one, when the star has no `simbad_sp_type`, is the brightest component of that system and has a magnitude (`NAME VY CMa A` takes M5Iae from `V* VY CMa`). A system with a composite type (a second star after a `+`, as in `DA2+dM`; `K5+III` is one star) gives none, and a system gives nothing to a Gaia point above it |
| `simbad_system_otype` | dict | the object type of the nearest such system, when it is a type of one star (not `**`, `SB*`, `EB*` or another type below `**` in SIMBAD's tree) and the star's own `simbad_otype` is `*` or a candidate type (`BD?` and `WD?` take only `BD*` and `WD*`) |
| `simbad_photometry_source` | dict | `simbad` for every star that SIMBAD lists |

The distance group is also filled for some stars with a good parallax. The render tree places a star by its parallax first, unless the distance comes from the literature or from its star system, or is a more precise measured parallax or X-ray binary distance; see below.

A star of a star system can have the group `member` (`member_source` `star-systems`). `composite_moved` is true when the star's own spectral type in the catalogues (`simbad_sp_type`, `sp_type`) is the composite type of its system, which then is on the System row. `member_spectral_type` is the star's own type in the trees, null when none gives one. A client shows `member_spectral_type` in place of the catalogue type when `composite_moved` is true. The catalogue columns stay as published.

A white dwarf can have three groups from papers, each with the source `literature` (`paper_teff_source`, `paper_logg_source`, `paper_mass_source`): `teff_literature` (K) and `logg_literature` (log(cm/s²)), each with its 1σ error (`teff_literature_error`, `logg_literature_error`), and `mass_literature` (M☉) with its lower and upper bound (`mass_literature_lower`, `mass_literature_upper`, the value ∓ the 1σ error for these stars). The error and the bounds are null where the paper gives none. Gaia fits no white dwarf. A paper on the one star comes first: Bond et al. 2017 (Sirius B) and Bond et al. 2015 (Procyon B, keyed by its SIMBAD oid, as no Gaia, HIP or HD id holds it alone). The other white dwarfs of the 40 pc sample of O'Brien et al. 2024 (MNRAS 527, 8687; CC BY 4.0) take the adopted Gaia DR3 values of its Table A1, the paper's fit to the Gaia photometry before its low-mass correction. The ingest reads the table from its download (`obrien_white_dwarfs`); a row without a fit gives nothing. The work of each value is in the star's object entry, under the group's name. Sirius B and Procyon B also have `radius_literature` from the same papers.

98 bright stars that Gaia FLAME saturates on, and that no other catalogue here gives a mass, have `mass_literature` from a paper: a dynamical, asteroseismic or interferometric mass where one exists, else a catalogue of isochrone masses. A published range is its middle. `mass_literature_lower` and `mass_literature_upper` hold the spread that the paper or its online table prints: the value ∓ a symmetric 1σ error, the value with an asymmetric error (Vega), bounds as printed (the 68% bounds of David & Hillenbrand 2015, the 1σ bounds of Stock 2018), or the ends of a range. Both are null where the paper prints no spread (the isochrone means of Luck 2015, and Miaplacidus, whose table rounds its error to 0.00). A point that holds an unresolved pair takes the mass of its primary.

104 stars have an age from a paper in the group `paper_age` (`paper_age_source` `literature`): `age_literature` (Gyr) with `age_literature_lower` and `age_literature_upper`, as the paper prints them. A value with a symmetric 1σ error has the value ∓ the error as its bounds, and a value with an asymmetric error or printed bounds has those bounds. A value with no printed error has null bounds. A range has both bounds and a null value (Barnard's Star, 7 to 10 Gyr). A limit has one bound and a null value: a lower limit has `age_literature_lower` only (LHS 1140, more than 5 Gyr). The value is never the middle of a range. A paper on the star comes before a catalogue of ages, and a seismic, dynamical-mass or white-dwarf cooling age comes before an activity, rotation or isochrone age. The stars of a pair that one paper dates have one age. Errors given as a random and a systematic part are added in quadrature. `age_literature_system` is true where no paper dates the star itself and the age is the age of its system, for a star that a second paper shows to be bound to the dated stars: Proxima Centauri has the age of α Centauri AB (Joyce & Chaboyer 2018), to which Kervella, Thévenin & Lovis 2017 show it is bound. It is false on the other stars with an age, and null with no age. The object entry of such a star cites both works under `paper_age`, the age first. A client labels such an age as the age of the system.

Six groups hold the ages of catalogues, each for the class of star that its authors validate. Each has `age_<catalogue>` in Gyr with `age_<catalogue>_lower` and `age_<catalogue>_upper`, except `mamajek_hillenbrand`, whose table prints no error. No catalogue sets a prior at the age of the universe, so an age or an upper bound can be above 13.8 Gyr. The catalogues join the pass rows at each ingest and hold no catalogue id: `apokasc3` and `xiang_rix` join the Gaia rows by DR3 `source_id` (`<group>_source` is `gaia-dr4`), the other four join the Hipparcos rows by HIP number (`hipparcos-2007`, else `hipparcos-1997`). Two rows of a catalogue with one HIP number are the components of a pair, and both are left out. The ingest log counts the rows that each cut leaves out. The cuts, with the sentences of the papers that they rest on, are in the docstring of each source (`data/src/space_map_data/extrasolar/sources/`).

- `apokasc3`: APOKASC-3 (Pinsonneault et al. 2025, ApJS 276, 69), asteroseismic ages of the red giants of the Kepler field. `apokasc3_id` is the KIC number. `state_apokasc3` is the state that the age is for, `RGB` (lower red giant branch) or `RC` (red clump). A luminous giant that can be on the red giant or the asymptotic giant branch has two ages in the catalogue and none here. The bounds are the age with the table's lower and upper error; the upper bound is null where the table gives its fill value. `category_apokasc3` is the sample, `Gold` (median age error 11%) or `Silver`. `numax_apokasc3` is νmax in µHz, 1 to 220 for every row.
- `xiang_rix`: Xiang & Rix 2022 (Nature 603, 599), isochrone ages of subgiants from LAMOST DR7 spectra and Gaia EDR3 parallaxes (median error 7.5%, ages from 1.5 Gyr up). The bounds are the age ∓ its error. `xiang_rix_id` is the LAMOST spectrum. The table has a J2000 position and no Gaia id: a row takes the one positionable Gaia DR3 source within 1″ of that position (the source moved to J2000.0) whose parallax times the row's distance is between 0.6 and 1.4. A row with no such source or with several has no star, as have two rows that take one source.
- `david_hillenbrand`: David & Hillenbrand 2015 (ApJ 804, 146), ages of B0 to F5 stars of luminosity class IV and V from Strömgren photometry. The age is the median of the posterior, and the bounds are its 68% interval. `age_david_hillenbrand_interval` is the percentage that the bounds hold: 68, or less where the paper could not get the true interval. A star below the main sequence, where the paper finds the Bayesian age too old, has the paper's interpolated age: `age_david_hillenbrand_interpolated` is true, and the bounds and the interval are null.
- `mamajek_hillenbrand`: Mamajek & Hillenbrand 2008 (ApJ 687, 1264), activity ages (`tau2`) of the nearest F7 to K2 dwarfs. Only a star with 0.5 < B − V < 0.9 and log R'HK < −4.3 has a row. The table prints no error, so the age has no bounds: the paper gives only a "conservative estimate of the typical age uncertainty" of about 50%. `bv_mamajek_hillenbrand` and `rhk_mamajek_hillenbrand` are the B − V and the log R'HK of the table.
- `stock`: Stock, Reffert & Quirrenbach 2018 (A&A 616, A33), Bayesian ages of the giants of the Lick planet search. The catalogue has a solution on the red giant branch and one on the horizontal branch. The row is the more probable one: `stage_stock` (`RGB` or `HB`) with `stage_probability_stock`. The age is the mode of the posterior and the bounds are its 1σ limits. A star has no row when its two stages are equally probable, or when the paper flags the age posterior (several modes, or the mean outside the 1σ limits). The paper checks its stages and masses against asteroseismology, not its ages.
- `casagrande`: Casagrande et al. 2011 (A&A 530, A138), the Geneva-Copenhagen Survey again. The age is the BaSTI expectation age and the bounds are its 16% and 84% ages. Only an age that the paper calls good has a row: half the width of the bounds under 1 Gyr, or under 25% of the age.

A client shows one age of a star, the first that the star has of: `age_literature` (a paper on the star), `age_apokasc3` (asteroseismology), `age_xiang_rix` (subgiants), `age_mamajek_hillenbrand` (solar-type dwarfs), `age_stock` (giants), `age_casagrande` (F, G and K dwarfs), `age_david_hillenbrand` (B0 to F5), `host_age` (the planet catalogue's), then FLAME's `age_flame`. Each catalogue holds only the class of star that its authors validate, so few stars have two of these ages. Two pairs of catalogues share stars. Casagrande et al. and David & Hillenbrand share 1,981 F stars: the first comes first, because David & Hillenbrand state that "for individual stars, large uncertainties may remain, particularly for the later types, owing almost entirely to the difficulty in determining both precise and accurate surface gravities" and assume solar metallicity, while a good age of Casagrande et al. comes from the Hipparcos parallax and the star's own metallicity (on those stars its bounds are narrower for 94%). Mamajek & Hillenbrand and Casagrande et al. share 10 dwarfs: the activity age comes first, because Casagrande et al. state that at low masses "reliable ages are difficult to derive" from isochrones. The backend picks no age: each group is exported as it is.

A neutron star that Gaia does not see can have the group `paper_mag` (`paper_mag_source` `literature`): its optical magnitude from a paper, keyed by its SIMBAD oid. `mag_literature_band` is the band that the paper prints: a Johnson-Cousins letter (`U`, `B`, `V`, `R`, `I`) or an HST filter (`F475W`, `F606W`, `50CCD`, the clear STIS CCD). `mag_literature_system` is `Vega` or `STMAG`, null where the paper names none. `mag_literature` has its 1σ error (`mag_literature_error`, null where the paper gives none); for a variable source it is the middle of the brightest and faintest detections, `mag_literature_brightest` and `mag_literature_faintest`. Of the magnitudes that a star's papers print, it keeps V, else the band nearest V. No band is converted to another: the colour relations of stars do not hold for a neutron star. The work of the value is in the star's object entry, under `paper_mag`.

A star can have four groups of estimates that a paper derives from empirical relations, each with the source `literature` (`relation_teff_source`, `relation_luminosity_source`, `relation_radius_source`, `relation_mass_source`): `teff_relation` (K), `luminosity_relation` (L☉, IAU 2015 nominal), `radius_relation` (nominal solar radii) and `mass_relation` (M☉), each with the bounds of its central 68% interval (`_lower`, `_upper`). They are not measurements: no reader counts `radius_relation` as a measured radius, and a paper value of the groups above comes first. The 67 field M dwarfs of Pineda et al. 2021 (ApJ 918, 40, Table 3) have them: the luminosity from a measured bolometric flux where the star has one, else from the J-band bolometric correction of Mann et al. 2015; the mass from the M_Ks relation of Mann et al. 2019; the radius from the paper's mass-radius relation (3.1% scatter) and, for 21 of them, an interferometric angular diameter; and the Teff from that radius and luminosity. The paper prints the luminosity in 10³¹ erg/s. The work of each value is in the star's object entry, under the group's name (`relation_teff`, …).

#### Surface values

The export computes these columns of each row, after the columns of the table, for the Surface section of the star's panel. Each value names its source. Teff and the luminosity are those of the Interior fit ("The inputs" under [Interior](#interior)): the same routes, in the same order, the same values. `teff` is the one Teff of the export: the render colour of a star with no measured colour, the host `teff` of the system files, the Teff of the habitable zone and the star lineup take it. The fit leaves out compact stars and young stellar objects, and these columns do not. A compact star (a white dwarf or a neutron star, the test of Radius, above) takes Teff, log g and the luminosity from a paper or the exoplanet catalogue only: GSP-Phot and FLAME fit it as a main-sequence star. A point that holds two or more stars (it has a System row) has `apparent_v`, `apparent_v_source`, `absolute_v` and `extinction_source`, and `teff` and `teff_source` only where it hosts a planet: the exoplanet catalogue's Teff of the host (`host-star`). The other one-star values do not hold for the light of two stars, nor does GSP-Phot's A_V, a one-star fit: its extinction is `negligible` or `unknown`. A client shows V and absolute V only for such a point.

| Column | Type | |
|---|---|---|
| `teff`, `teff_lower`, `teff_upper` | float32 | Teff (K). The bounds are published ones: the 16th and 84th percentiles of GSP-Phot, the value ± the 1σ error of a paper, APOGEE or LAMOST, or the 68% interval of a relation estimate. Null for the other sources |
| `teff_source` | dict | `literature`, `literature-relation` (a paper's estimate from an empirical relation), `gaia-dr4-gspphot`, `host-star` (the planet catalogue of `host_teff_source`), `apogee-dr17`, `lamost-dr10`, `gaia-dr4-esphs`, or a relation of B − V: `casagrande-2010`, `flower-1996`. A client calls the last two estimated |
| `luminosity`, `luminosity_lower`, `luminosity_upper` | float32 | L (L☉, IAU 2015 nominal). The bounds are FLAME's 16th and 84th percentiles, or the 68% interval of a relation estimate; null for the other sources |
| `luminosity_source` | dict | `literature-relation` (a paper's estimate from an empirical relation), `gaia-dr4-flame`, `gaia-dr4-flame-spec`, `radius` (from a measured radius and the Teff), `mass-gravity` (from the radius of a paper's mass and log g, and the Teff), or `bolometric-correction` (from V, the distance and Flower's BC). A client calls the last one estimated |
| `logg`, `logg_lower`, `logg_upper` | float32 | log g (log(cm/s²)): that of the source of `teff` where it has one (`logg_literature`, `logg_gspphot`, `host_logg`, `logg_apogee`, `logg_lamost`, `logg_esphs`), else `logg_gspphot` (not for a white dwarf), else `host_logg`. The bounds are published ones, as for Teff |
| `logg_source` | dict | the source of `logg`, with the names of `teff_source` (`host-star`: the planet catalogue of `host_logg_source`) |
| `apparent_v` | float32 | Johnson V (mag, to 0.001): Hipparcos `v_mag`, else `simbad_v_mag`, else `host_v_mag`, else from `phot_g_mean_mag` and BP − RP by the G − V polynomial of Riello et al. 2021 (Table C.2), only for −0.5 ≤ BP − RP ≤ 5.0 |
| `apparent_v_source` | dict | the source of the row's group of that V: `hipparcos_photometry_source` (`hipparcos-2007`, `hipparcos-1997`), `simbad_photometry_source` (`simbad`), `host_star_source` (the exoplanet catalogue), or `riello-2021` (converted from Gaia) |
| `absolute_v` | float32 | `apparent_v` − 5 log₁₀(d / 10 pc) − A_V (mag, to 0.001), at the distance d that the star renders at. A_V is the extinction of the Interior inputs: 0 within 100 pc or for `apparent_v` ≤ 6, else `azero_gspphot` (not for a point of two or more stars), else 0. Null without a distance |
| `extinction_source` | dict | the source of that A_V, which the B − V Teff and the luminosity from V also take: `negligible` (0 within 100 pc or for `apparent_v` ≤ 6), `gaia-dr4-gspphot` (`azero_gspphot`), or `unknown` (no A0, taken as 0). Null where `apparent_v` is null |
| `compact` | bool | the compact-star test (Radius, above). A client leaves out GSP-Phot's and FLAME's fits of these stars, as these columns do. Null for a point of two or more stars |

The values come from Gaia (CC BY-NC 3.0 IGO), SIMBAD (ODbL), Hipparcos, the exoplanet catalogues and the papers above, row by row. The table's `distribution` is already the strictest of these.

The tiles leave out registry columns that no client reads: `phot_g_mean_flux_over_error`, `phot_bp_mean_flux_over_error`, `phot_rp_mean_flux_over_error`, `grvs_mag`, `grvs_mag_error`, `hp_mag_error`, `b_v_error`, `v_i_error`, `host_k_mag`, `ag_gspphot`, `ebpminrp_gspphot` with their bounds, `bc_flame` and `bc_flame_spec`. The registry keeps them.

### Binary orbit (table 2)

The Gaia DR4 orbit of a binary star: one solution of `nss_two_body_orbit` for each star that has one, and the masses of its two stars from `nss_masses` (Gaia DR4 documentation, chapter 11). The table never mints. A row joins its star in the `gaia-dr4` pass by `source_id`, so the row has the star's ID, the home table is 1, and bit 2 of the star's `mask` is set. A solution of a source with no ID has no row: a source without a 5σ parallax, or one that fails the DR4 cut (step 3 of the render tree), gets an ID only when another catalogue claims it. A weak named row (a SIMBAD star or a planet host without a 5σ parallax) has no orbit.

Most columns keep the names of the Gaia DR4 data model of `nss_two_body_orbit` and `nss_masses`, so a reader finds each one there. These keep their DR3 names: `nss_solution_type` (`solution_type`), `corr_vec` (`correlations`), `obj_func` (`obj_func_value`), `goodness_of_fit` (`gof`), `r_spher_sum` (`r_sphere_sum`), `ecl_time_primary` and `ecl_time_secondary` (`eclipse_time_*`), `ecl_dur_primary` and `ecl_dur_secondary` (`eclipse_duration_*`), and `mass_correlations` (`correlations` of `nss_masses`). Two groups: `orbit`, every published column of the solution, with provenance `orbit_source`, and `masses`, with provenance `masses_source`. The solution has its own astrometry at J2017.5, the position, parallax and proper motion of the system's barycentre in the orbit model. Point source holds the single-star solution of `gaia_source` under the same names, so here these columns have the suffix `_nss`: `ra_nss`, `dec_nss`, `parallax_nss`, `pmra_nss`, `pmdec_nss`, each with its `_error` (as `ra_nss_error`).

The distance of a star with an astrometric solution (`AstroSpectroSB2`, `AstroSpectroSB1`, `Orbital`, `VIMO`, `OrbitalAlternative`) comes from `parallax_nss`, where `parallax_nss / parallax_nss_error > 5`. The orbit fit takes out the motion of the light centre, which the single-star fit of `gaia_source` takes as noise or as part of the parallax. Where the render tree places the star by its parallax, or a planet host by its catalogue distance, it takes this one, and a client takes the star's distance and absolute magnitude from it too. Point source keeps Gaia's single-star values, and they still decide whether a parallax places the star (see the Milky Way render tree). A star with a spectroscopic or eclipsing solution keeps its Point source parallax.

Units are as published: angles in degrees, times and periods in days, `t_periastron` and the eclipse times from J2017.5 (JD 2457936.875), `semi_major_axis` and Thiele-Innes `A`, `B`, `F`, `G` in mas, velocities in km/s, masses in solar masses. A column is `float32` where float32 rounding stays under 1% of each published error. `ra_nss`, `dec_nss`, `period`, `inclination`, `temperature_ratio`, `flux_factor_cms_vim`, `largest_gap_in_phase`, `esinw` and `ecosw` are `float64`. `solution_id` and `flags` are `uint64`; `flags` is a bit field. `bit_index` is `uint32`. `corr_vec` is a `float32_list`: the published upper triangle of the correlation matrix, column by column, over the parameters that `bit_index` names, NaN entries included. `mass_correlations` is the `float32_list` of the correlations of `nss_masses`. `mass_function` and `highest_peaks_ratio` are `float32_list`s and `n_significant_periods` is a `list` of int32 (item column `n_significant_periods.item`), each with the two published values: the first for the first model of the radial velocities, the second for the model of its residuals (Gaia DR4 documentation, section 11.5.7). The second is NaN or 0 when there is no second model.

A star with more than one solution keeps one. The order is: `AstroSpectroSB2`, `AstroSpectroSB1`, `Orbital`, `VIMO`, `OrbitalAlternative`; `SB2`, `SB2ScanAngleK1`, `SB2ScanAngleK12`, `SB1`, `SB1ScanAngleK1`, `SB1ScanAngleK12`; `EclipsingSpectroSB2`, `EclipsingSpectroSB1`; `EclipsingBinary`. Astrometric solutions come first, because only they give the orbit in space. `Pulsation`, `PulsationScanAngleK1` and `PulsationScanAngleK12` model a pulsating star, and an `OrbitalPoorlyConstrained` orbit can be noise: these solutions give no row. The ingest logs the solutions it leaves out by type pair.

`m1`, `m2` and `fluxratio` (the secondary over the primary in G) have bounds `_lower` and `_upper`, for the masses the 16th and 84th percentiles. `combination_method` names the solutions that gave the masses, as `ORBITAL_M1`: the astrometric orbit with a primary mass that `m1_ref` names (`IsocLum` for isochrones, `FLAME` …). Where a source has two mass rows, the row keeps the one whose method names the kept solution most closely, else one that names another two-body solution of it: `SB1_M1` beside an `Orbital` solution. A row whose method names no two-body solution (`PAIR`, `LIA`) or whose `m1_ref` is an inner pair's mass (`Multiple…`) gives no masses.

What each kind of solution lets a client draw:

| `nss_solution_type` | Gives | A client can draw |
|---|---|---|
| `Orbital`, `OrbitalAlternative` | the Campbell elements `semi_major_axis`, `inclination`, `arg_periastron`, `pos_ascending_node`, and `period`, `t_periastron`, `eccentricity`; also the Thiele-Innes `a_thiele_innes`, `b_…`, `f_…`, `g_…` | the full orbit of the light centre about the barycentre, with its orientation on the sky. Without velocities, `pos_ascending_node` is the node with a position angle from 0° to 180°, which can be the descending one |
| `AstroSpectroSB1`, `AstroSpectroSB2` | the same, fitted with the radial velocities | the full orbit, with the true ascending node |
| `VIMO` | the Campbell elements and `period`, `t_periastron`, `eccentricity`; `semi_major_axis` is that of the variable star | the orientation of the orbit on the sky, not the orbit of the light centre |
| `SB1`, `SB2` and their `ScanAngleK1`, `ScanAngleK12` forms | `period`, `eccentricity`, `arg_periastron`, `t_periastron`, `semi_amplitude_primary` (and `_secondary` for SB2); `subtype` marks a circular orbit | the shape and phase of the orbit and its size along the line of sight (a sin i). No orientation on the sky |
| `EclipsingBinary`, `EclipsingSpectroSB1`, `EclipsingSpectroSB2` | the light-curve fit: `period`, `inclination`, `eccentricity`, radii and eclipse times; `EclipsingSpectro…` adds the velocities | the inclination; with the velocities also the size. No orientation on the sky |

The astrometric orbit from the Thiele-Innes elements: at time `t` (days from J2017.5), solve `E − e sin E = 2π (t − t_periastron) / period` and take `X = cos E − e`, `Y = √(1 − e²) sin E`. The light centre is then `Δα* = B X + G Y` and `Δδ = A X + F Y` (mas) from the barycentre. Divide by `parallax_nss` (mas) to get AU.

The masses place the companion. With the mass fraction `μ = m2 / (m1 + m2)` and the light fraction `β = fluxratio / (1 + fluxratio)` (0 for a dark companion), the light centre is at `(β − μ)` times the separation from the primary to the secondary. So the primary is at `μ / (μ − β)` times the light-centre offset, and the secondary at `−(1 − μ) / (μ − β)` times it, on the other side of the barycentre.

Table 2 keeps the masses as published. An `ORBITAL_M1` row with a null `fluxratio` and `fluxratio_upper` 0 has a dark companion: DR4 tests the flux ratios from `fluxratio_lower` to `fluxratio_upper`, and only 0 fits. Its `m2_lower` and `m2_upper` are the 16th and 84th percentiles of the companion's mass at the flux ratio 0. A companion is also dark when a combined solution measures its flux ratio (`ASTROSPECTROSB1_M1`, `ORBITAL_SB1_M1`, `ORBITAL_LIA_M1`) and `fluxratio_upper` is under 0.1. The star systems give a dark companion the flux ratio 0, also where the measured one is below 0, and its `m2`, else `m2_lower`, so the orbit places the companion and it is a held star (System, below). A dark companion is a black hole when `m2_lower` is over 3 M☉ and over twice `m1_upper` (`constants/stars/black_holes.py`).

### System (table 3)

The star systems. A system is a tree, and each node of the tree has a row:

- a **point** that holds two or more stars (Capella, Mizar A, a star with a Gaia DR4 orbit). It keeps the ID of its point, so its home table is 1, and bit 3 of its `mask` is set;
- a **resolved system**, which has no point of its own (α Cen AB; α Cen itself is AB and Proxima). Its ID has home table 3 and the cell of its primary's position at the Gaia epoch of the ingest that minted it (J2016.0 for IDs minted from DR3, J2017.5 from DR4). It has no Point source row, so the render tree does not draw it: its stars are drawn;
- a **held star**, a star with no point of its own that has an ID (below). Its ID has home table 3 and the cell of its node's position, its `ra` and `dec` are its node's, and `stars` is 1.

The members of a node are stars (points that hold one star, which have no System row), nodes, held stars and entries. A held star and an entry are stars with no point of their own: a star inside its node's point (Capella Aa and Ab), or one that only a catalogue gives. A held star has an ID because the orbit of its pair is drawn, or because a source gives it a letter or a name and more is known of it: a name of its own (SIMBAD, a planet catalogue), a mass, a radius, a temperature or a spectral type. An entry has no ID. A star that is only a letter of the WDS or the MSC stays an entry, also with a magnitude or a separation, and so do the two stars of a Gaia DR4 orbit that is not drawn, with the masses of the orbit. A client lists an entry as a line of its system, with no page. The name of a held star is the one that SIMBAD or a planet catalogue gives it, unless that is the name of its pair or root, else its root's name and its letter ("Castor Ba"). A held star with no letter is A in its pair when it is the heavier star (the first member when the masses do not tell, the letter that the other member leaves when that one is A or B), else B, and takes its pair's name ("HD 1234 A"). One type covers every level: a binary is a system of two, and a pair inside a system is a node too. A system whose hierarchy no source gives is a flat list of members. A star is a member of one node at most, and every node but the root has one parent. The root's row holds the whole tree, so one record gives the system.

A companion can be two things at once: a planet record of its host (a planet catalogue lists companions up to 60 MJ) and a star of a star catalogue. The export draws it once. A record of class `brown dwarf`, or with no mass, is drawn as its star when its discovery method saw the companion itself (`Imaging`, `Other`, or none given): it is in no planet file, and its page 404s. Its star stays a member of the system, and takes the record's Wikidata item when Wikidata classes the item as a star or a brown dwarf and the star has no item of its own. It takes the component of the MSC or the WDS that lies where it lies from the host, within 7″, so a system has one line for it. A component with no measured separation gives no place. Else it joins the top of the host's system, or the host joins the top of the star's and goes first, as a brown dwarf is no primary. A wide binary of El-Badry that holds the one that joins comes with it. With neither in a system, the two make one, a `binary star`, whose `sources` are the planet catalogues. A star whose parallax clearly disagrees with its host's is another star, reached by a wrong id: it stays as it is, with no link. A star or a host that a Gaia DR4 orbit or a SIMBAD type shows as a close pair is exempt, as a close orbit can throw off the parallax. A star that hosts a planet record is a star, so a record that reaches it is drawn as it. Any other record is drawn as a planet: the star it reaches leaves every tree and the render tree, keeps its Metadata and Point source rows, and has no object entry. Two stars are other stars, reached by a wrong id, and stay as they are: one whose parallax clearly disagrees with the host's, as above, and one with Gaia or Hipparcos astrometry that a companion found through its host reaches (transit, radial velocity, astrometry, timing): such a companion has no point of its own, so the star it reaches can only be a catalogue entry of it. No other record brings such a star back: a brown dwarf record of it leaves with it, and is drawn as a planet too. A record that reaches several stars is the first of them, by ID. A companion with no point of its own can be an entry of its host's point (a SIMBAD component inside the host's light): when the record's ids reach no other point and one entry carries one of them and no id of the host, the record and that entry are one. The entry is the record's held star when the record is drawn as its star by the rule above, or when its pair is drawn or planets orbit it. Else the record is drawn as a planet and the entry stays an entry, with no ID.

The trees come from these sources, in source order: Tokovinin's Multiple Star Catalogue (MSC), SIMBAD's hierarchy of objects without the objects that are not of a stellar type (the links of a cluster to its members are no hierarchy), the systems of the planet catalogues, the Washington Double Star Catalog (WDS) without the pairs that it notes as optical or bogus, the wide binaries of El-Badry, Rix & Heintz 2021 with a chance-alignment probability under 0.1, and the Gaia DR4 orbits of table 2. A member joins its star by a catalogue id (Gaia DR3 `source_id`, the DR4 `source_id` of a Gaia orbit, HIP, HD, SIMBAD oid, WDS id), else by position and magnitude, but never the star of a WDS node that holds it, or of a WDS component near it. The MSC and the WDS do not share component letters, so an MSC and a WDS component of one WDS id and letter share a star only when their separations from their primaries agree: the MSC separation is within a factor of 5 of the first and last WDS measures, or 1.5 for a pair that the MSC knows only by common proper motion. A component with no separation shares a star by the letter alone. Before that, an MSC component with no star matches by position and magnitude, within 1.5″ (5σ of an error of 0.3″), as MSC places are Gaia places. One that still has none takes the star of the WDS component of its WDS id at its place, within 1.5″ and at most half the way to the next star, whatever the letters. A component that has its star by place neither takes one by its letter nor lends it. A row of the MSC's `comp.tsv` for a letter with no node of its own (comp A of a tree with only Aa and Ab) gives its place, ids and values to the lowest node above the labels of that letter, when all the stars of that node are of that letter. A node of the MSC matches by position like a component, as the MSC's place sits on the node when its stars are unresolved. A star over 10′ from the WDS id of its member (past the widest separation above that member) and over 60″ from the member's own place is a wrong id, and the member does not take it. Each test allows for the star's motion from J2000. A component of the MSC, the WDS or SIMBAD whose stars all left the trees is a planet (above), no member. A member that reaches no star is an entry. An entry that its sibling's star cannot split from it is inside that star's point, unless it has a period and a visual orbit and the point already holds a pair. It then stays beside the point, so that both orbits can be drawn. An entry is a star of its system when its separation from its primary and its position angle agree with that star's, or when its magnitude agrees and its separation agrees within the motion of an orbit. The best agreement wins. An entry of a node is also the star inside a point of its system that has its WDS component id (the WDS id and letter, as the WDS or the MSC gives it), unless their separations disagree. It is also the star that another source lists inside its primary at its separation: within half the larger separation, at most 2″, or within 5× when both rows know a visual orbit. An entry with a period stays, so that its orbit can be drawn. So does one with a visual orbit, unless the star inside knows that orbit too. So the system lists each star once, and a node left with one member is that member. A point holds several stars when it has a Gaia DR4 orbit whose companion is no planet that the planet catalogues give it (a period within 5%), when a catalogue lists a pair inside it, or when its SIMBAD type is one that only a close pair shows (`EB*`, `SB*` …) and no companion of it is a point of its own. An acceleration solution of Gaia without an orbit adds no member.

A member leaves its node when its parallax and its primary's clearly disagree: both from Gaia or Hipparcos, each over 5σ, apart by more than 5σ (6σ at 4″ and closer) and by more than 10% of the larger one. A Gaia solution with a RUWE over 1.4 does not fit its star, so its error counts multiplied by its RUWE, up to 4 times, in the 5σ tests too: on pairs that radial velocity shows real, the gap stops growing with the RUWE at about 3 raw errors. Of the pairs that this frees, 65% agree in Gaia radial velocity within 5 km/s, against 12% of the pairs that the veto still refutes. This veto applies to every source, El-Badry's pairs too. It skips an orbit pair: an orbit proves a pair. A point that holds a close pair gets no such pass, as the scale covers what a close pair does to its astrometry: of the pairs of such a point that these tests refute, 12% agree in radial velocity, the chance level. A member that its source does not give as physical (a WDS pair with no note that it is physical) stays only when it and its primary pass the bound-pair test of El-Badry, Rix & Heintz 2021 (section 2), or when its primary's point holds it: the source gives a separation that the point cannot split. A dubious member never stays. A member that does not stay waits for another source to give the pair, and keeps its inner system as a system of its own. An interior of such members gives way to a Gaia DR4 orbit, a SIMBAD close type, or another source's interior.

A member also leaves when it is not bound to its primary: when any of its stars is over 2 pc of projected separation away, at the distance of the brighter star (the tidal radius of 2 M☉ is 1.7 pc, Jiang & Tremaine 2010), or when its motion is apart from its primary's by over 8 km/s beyond an orbit plus 3σ. The errors of a Gaia motion count as in the veto. Gaia's and Hipparcos's motions count, a Hipparcos motion only under a 5σ parallax, as a star with none has no distance to turn its motion into km/s. The motion test skips an orbit pair and pairs under 4″, where Gaia's motions are not reliable. A member leaves too when it and its primary are members of one open or globular cluster and any of its stars is over 10,000 AU of projected separation away: in a cluster shared motion is no evidence, because every member has it. A member here is a star of the member list of Hunt & Reffert 2024 (A&A 686, A42) inside the tidal or the Jacobi radius, at any membership probability, as bright stars have low ones. This test skips only an orbit pair, as it reads no astrometry that a close pair can throw off, and applies to El-Badry's pairs too. A moving group is no cluster. A star with no Gaia DR3 row is on no member list, so a pair with such a star never fails it. A primary with no star of its own tests nothing, so the first star of the node that stays stands for it. A refuted member stays an entry when its star is far from the catalogue's separation (over 5 times and 60″): the star is real, and the id reached the wrong one. A separation alone refutes no pair. A point that a source gives to a group beside its members leaves the same way, when it is over 2 pc from the main star, over 10,000 AU from it in one cluster, when its motion is apart from the main star's as above and no member has an orbit, or when its parallax disagrees with a member's.

| Column | Type | |
|---|---|---|
| `id` | id | |
| `point` | bool | true for a point, false for a resolved system or a held star |
| `depth` | int16 | 0 at the root |
| `stars` | int32 | the stars below the node: its member stars, held stars and entries, and those of its member nodes; 1 for a held star |
| `ra`, `dec` | float64 | the ICRS position at J2017.5 of the node's primary point, or the catalogue position of an X-ray binary that Gaia does not see (deg) |
| `label` | string | the component letters (`AB`, `Aab`), or the name that a source gives the pair; a held star's letter |
| `spectral_type` | string | the composite spectral type of the node's stars ("F5IV-V+DQZ") |
| `evidence` | dict | a point: the source that shows that it holds several stars |
| `sources` | list | the trees that list the node, first in source order: the X-ray binary catalogue (`fortin-lmxb`, `fortin-hmxb`, `watchdog` or `blackcat`) of the root of a binary that is no point, or of the node of a point that holds a binary's pair, then `msc`, `simbad`, `planet-catalogues`, `wds`, `el-badry-2021`, `gaia-dr4-orbits`, `simbad-type` (item column `sources.item`, dict) |
| `tree_source` | dict | `star-systems` |
| `parent` | id | the node that lists this one; null at the root |
| `root` | id | the root of the system, its own ID at the root |
| `primary` | id | the primary point of the node; null for a held star and for the root of an X-ray binary that Gaia does not see |
| `distance` | float64 | the node's shared distance (pc, step 2 of the placement), else the distance that places the primary point (Milky Way render tree, below), such as the catalogue distance of a point that is an X-ray binary; a held star has its node's. With `ra` and `dec` it places a row that has no Point source row: a resolved system or a held star. Null when no star of the node has a distance |
| `distance_method` | dict | on the root of a system with a shared distance, what gives it: `system-paper`, `system-parallax`, `system-flagged` or `system-estimate`, as the stars that take the distance have it in Point source, or `system-catalogue`, the catalogue distance of an X-ray binary that Gaia does not see (X-ray binary, below); null on every other row |
| `distance_paper` | id | on a root whose distance is `system-paper`, the star whose paper gives it, which cites the paper in its object entry (`references.distance`); null on every other row |
| `distance_sources` | list | on the root of a system with a shared distance, the catalogues of the votes that the distance weighs, each once, sorted: `*_source` values (below); null on every other row (item column `distance_sources.item`, dict) |
| `members` | list | the direct members, in member order: item columns `members.<field>` (below); empty for a held star |
| `tree` | list | in the root's row, every node of the system, sorted by ID; null in every other row: item columns `tree.<field>` (below) |
| `orbit` | list | on a pair whose orbit can be drawn, a node of two members or a point of three stars: one item, the orbit of member `second` about member `first` (item columns `orbit.<field>`, below); null on every other row |
| `star` | list | on a held star: one item, its values (item columns `star.<field>`, below); null on every other row |
| `disk` | list | on the held black hole of an X-ray binary: one item, its accretion disk (item columns `disk.<field>`, Accretion disks below); null on every other row |

The container has no struct type, so `orbit`, `star` and `disk` are lists of at most one item: row `i` has a value when `offsets[i + 1] > offsets[i]`, and the value is item `offsets[i]` of the item columns.

A member:

| Field | Type | |
|---|---|---|
| `id` | id | the ID of the star, the node or the held star; null for an entry |
| `kind` | dict | `star`, `system`, `held star` or `entry` |
| `letter` | dict | its component letter (`A`, `Ba`); null when another member of the system keeps the letter (below) |
| `inner` | string | for an entry inside a point, its letters within the point (`Ca` of `Cab`) |
| `label` | string | a name that the source gives it |
| `source` | dict | the tree whose values the member has |
| `spectral_type` | string | |
| `v_mag`, `g_mag` | float32 | V and Gaia G (mag) |
| `mass` | float32 | solar masses |
| `separation` | float64 | from the node's primary (arcsec) |
| `position_angle` | float32 | deg |
| `period` | float64 | days |
| `eccentricity` | float32 | |
| `semi_major_axis` | float32 | arcsec |
| `known` | list | how the member is known: `visual`, `visual orbit`, `common proper motion`, `common parallax`, `spectroscopic`, `spectroscopic orbit`, `eclipsing`, `astrometric`, `astrometric orbit`, `occultation`, `catalogue`, `x-ray` (the compact object of an X-ray binary) (item column `members.known.item`, dict) |
| `ids` | cross_ids | the catalogue ids of an entry |

A node of the tree has `id`, `parent` (null at the root), `point`, `stars` and `label` as its own row has them, and `class`, its Metadata class (`star`, `black hole` or `neutron star` for a held star).

Component letters are consistent within one system only: the catalogues do not share them. A letter stays with one member of a system, an entry too. A star keeps it before a node, whose letter is that of its main star. Then the earlier tree source keeps it, in the order above, then the first member. Another member with that letter has a null `letter` and `inner`, and a null `label` when the label only repeats the letter. A name that a source gives stays in `label`. A letter of a pair (A or B of a held star that no source gives a letter) is no source's letter, so it does not count.

#### Held stars

A held star has a Metadata row with its name, its class and the `system` of its root, and a System row, its home: no Point source row. Its class is `star`, or `black hole` for the dark companion of a Gaia DR4 orbit whose masses pass the rule of Binary orbit (above). A paper that gives both masses of the pair decides, else the Gaia masses do; `star.class_basis` says which. The point keeps its own class. The point of a resolved X-ray binary (X-ray binary, below), or its root where Gaia does not see it, holds two held stars of its catalogue (`fortin-lmxb`, `fortin-hmxb`, `watchdog` or `blackcat`): the donor, a `star` with the name of its point before the binary's (null when that is a Gaia number, and with no point), and the compact object, a `black hole` or a `neutron star` with no name and no letter: a client names it by the binary's name and its class ("Cyg X-1 black hole"). The compact object has the `known` word `x-ray`; its mass and the pair's period and eccentricity are those of the X-ray binary row. Its page places it at its System row's `ra`, `dec` and `distance`, those of its node.

A held star keeps its ID from ingest to ingest by its claim: its node, and what of its own names it in the node. That is the letter or label that its source gives it, also when another member of the system keeps the letter, else its side of its Gaia DR4 orbit (`primary`, `secondary`) or of its X-ray binary (`donor`, `compact object`), else the letter of a paper or of OEC. A star that nothing of its own names, or whose claim another held star makes too, gets no ID and stays an entry.

A held star is a star like any other in the family masks and lists: its `star.spectral_type` gives its families and its Metadata `spectral_type` (Families, above), and its `star.g_mag`, else `star.v_mag`, gives its place in `families.json`.

Its names, in this order:

- the name that SIMBAD or a planet catalogue gives it, unless that is the name of its pair or of its root;
- its root's name and its letter, when it keeps a letter that a source gives: the letters of the WDS and the MSC name the components of the whole system ("Castor Ba"). A root that takes its primary's name drops the primary's component letter first ("HQ Tau Aa", not "HQ Tau A Aa");
- else its pair's name and A or B ("Kepler-16 A", "HIP 14164 B"): A is the heavier star of the pair, B the other. With no masses, or equal ones, A is the first member, and also when the other is a dark companion or a black hole, as the papers name them. When the other member has the letter A or B, it takes the letter that is left. A star with no letter in a node of three or more members has no name.

`star` holds its values. Each comes from the first source that has it: a paper (`literature`), the host values of the planet catalogues in their order (for the held star that planets orbit), OEC (`open-exoplanet-catalogue`, its binaries and its own stars), the tree source of the member, then the masses of its Gaia DR4 orbit (`gaia-dr4-orbits`). The Teff of a held star that planets orbit is the planet catalogue's where its error is smaller than the paper's, or the paper gives none. The two stars of a paper or of OEC go to the members by their letters; with no letters that agree, the paper's primary goes to the first member.

The planets of a point that holds several stars orbit one of its held stars, which then hosts them (`/x/<held star>/b/<n>`) and takes the planet catalogues' values of their host (`extrasolar/systems/host_stars.py`). The ingest picks the star by the strongest evidence: a catalogue id of the host on the member (a catalogue key, the Gaia DR3 id, the HIP number, the SIMBAD object), else the component letter at the end of the catalogues' names of the host, else the brightest member of the point, else the point's first member when each host id with a key is the point's and that member dominates the point's light (`star.dominant`, below). Any evidence needs the catalogue's mass (within 20 % or twice its error) and Teff (within 10 % of the member's own Teff, else of the dwarf Teff of its spectral type for a dwarf or a type with no class, Mamajek 2022) to agree with the member where both have them. Two letters in the catalogues' names keep the planet on the point. An id that the point carries too does not count: a member often carries the Gaia DR3 id of its point, as the catalogue host does, and that id names the point, not one of its stars. When the catalogues give one letter, the member must have it, also for an id. A letter that no member or several members have keeps the planet on the point too. The brightest member must be brighter than every other member by 0.5 mag in one band that all of them have (G, else the MSC's own V of each star, else V; V does not count when one member has an own V), and it needs one value that agrees with it and not with the next brightest member. Two catalogue stars that pick one member both stay on the point. A planet around both stars of its pair (`P-type`, or a planet or host name of two stars such as "Kepler-451 (AB) b") stays on the pair, and so does a planet with no evidence or with values that disagree; the systems report lists each case with its reason.

| Field | Type | |
|---|---|---|
| `mass` | float32 | solar masses |
| `radius` | float32 | nominal solar radii; a client reads the star's radius from its Metadata `radius`, which this feeds |
| `host_radius` | float32 | the first radius of a planet catalogue (nasa-exoplanet-archive, exoplanet-eu, open-exoplanet-catalogue), also when a paper gives `radius` |
| `host_radius_error` | float32 | the larger error of `host_radius` in its source, null where the source gives none |
| `teff` | float32 | K |
| `metallicity` | float32 | dex |
| `logg` | float32 | log(cm/s²) |
| `age` | float32 | Gyr |
| `spectral_type` | string | a paper's type is what it prints for that star, in the form that the family rules read: `dM` for "M dwarf", `GV` for "main sequence G-type star"; a letter alone (`K`) gives no family |
| `mass_source`, `radius_source`, `host_radius_source`, `teff_source`, `metallicity_source`, `logg_source`, `age_source`, `spectral_type_source` | dict | the source of each value |
| `references` | list | the works of the values from a paper, also a work that gives only the type: item columns `star.references.<field>` (a citation, below) |
| `v_mag`, `g_mag` | float32 | V and G of its member (mag), which rank it in the star families |
| `dominant` | bool | true for the first member of a point when it dominates the point's light, so that the point's measurements are its own: each other member is fainter by 2.5 mag in the first band that both have (G, else V), else under 0.7 of its mass. A dark companion of a Gaia DR4 orbit or a black hole adds no light and does not count. When a member has the MSC's own V of the star alone, V is each member's own V and a mass does not count. An MSC mass from V does not count. With neither, the light can blend, and it is false. The values are those that the planets' host is compared with, before any planet catalogue's |
| `dark` | bool | true for the dark companion of a Gaia DR4 orbit (Binary orbit, above) and for a black hole: it has none of the point's light |
| `class_basis` | dict | what the class `black hole` rests on: `candidate` (the masses of its Gaia DR4 orbit) or `confirmed` (a paper's masses, which `references` cites), or for an X-ray binary its `compact_status`. Null for a star and a neutron star |
| `assumed` | list | the values that a rule fills in place of a measurement (item column `star.assumed.item`, dict): `mass` for the compact object of an X-ray binary whose mass is a range, which takes the middle. The X-ray binary row of its parent keeps the range (`compact_mass_lower`, `compact_mass_upper`) |

#### Accretion disks

`disk` is on the System row of a held black hole that is the compact object of an X-ray binary: the disk that a client draws around it, derived from the binary's X-ray binary row at export (`export/extrasolar/disks.py`, which gives each rule and its source). It is a list of at most one item, with the item columns `disk.<field>`. It is null on every other row, also for a dormant black hole, and for a hole with no `star.mass` (a lower limit gives none), with no orbital period, with a donor that is not low-mass and has no mass, or whose inner edge lies outside its outer edge (a quiescent disk starts at 1,000 Schwarzschild radii, beyond the outer edge of some close orbits). The disk is in one state: that of a transient between its outbursts, or that of a persistent source.

| Field | Type | |
|---|---|---|
| `state` | dict | `quiescent` for a transient, `bright` for a persistent source (the binary's `variability`); `quiescent` with no `variability` |
| `inner_radius` | float64 | km. `bright`: 3 Schwarzschild radii, the innermost stable orbit of a hole with no spin. `quiescent`: 1,000 Schwarzschild radii, where a hot flow replaces the disk |
| `outer_radius` | float64 | km, from the separation by Kepler's third law (the period, the hole's mass and the donor's). `bright`: 0.9 of the hole's Roche lobe (Eggleton 1983). `quiescent`: 0.65 of the distance from the hole to the inner Lagrangian point, between the two places of the hot spot at the disk's edge in XTE J1118+480 (0.55 and 0.75, Calvelo et al. 2009). A low-mass donor with no mass is the main-sequence star that fills its lobe, 0.11 M☉ per hour of period, at most 1 M☉ |
| `inclination` | float32 | deg, 0 to 90: the angle between the line of sight and the disk's axis, the orbit's inclination of the X-ray binary row, the middle of a range. With none, 60°; with a limit, 60° held inside it. The sources do not give the sense of the rotation |
| `inclination_source` | dict | the row's `inclination_source`: `literature` (a paper, which `references` cites), `watchdog` or `blackcat`; null for an assumed inclination |
| `position_angle`, `position_angle_error` | float32 | deg east of north (ICRS), with the 1σ error: the node of the disk, where its gas crosses the plane of the sky away from the Sun. It is 90° less than the binary's `disk_axis`, the position angle of the end of the disk's axis on the Sun's side of the plane of the sky. Null where no paper measures the axis: a client draws its own convention |
| `position_angle_source` | dict | the binary's `disk_axis_kind`: `orbit` (a paper measures the axis of the orbit) or `jet` (the position angle of the approaching jet stands for the axis); null with no `position_angle`. A client says of a `jet` that the orientation on the sky is taken from the jet, and of a null that it is not measured |
| `abs_mag` | float32 | the absolute magnitude of the disk alone at this inclination, as Gaia G. The first of: (1) BlackCAT's magnitude of the state in B, V, R, I, g, r or i, less the dust of `reddening` (Schlegel et al. 1998, table 6; the middle of a range) and the distance modulus of the row's `distance`, that of its binary, where a client places the hole. The band's magnitude stands for G with no colour term, and the 0.1 mag between the zero points of the AB system (BlackCAT) and of Vega's (Gaia G) is ignored. The catalogue gives the light of a quiescent binary, not of its disk: the disk has 0.4 of it, the share of the disk of A0620-00 in V (35.8 ± 6.6 %, Zheng et al., arXiv:2112.07842; 37 ± 13 % at 550 nm, Shahbaz et al. 2004). The rule does not apply with no `distance`, with only a limit on `reddening`, or where the light may be the donor's: a donor that the binary's `donor_spectral_type` puts hotter than a K star (O, B, A, F or G) or off the main sequence (a luminosity class other than V), or a quiescent magnitude that is not between those of the disk at 3,000 K and at 6,000 K (with no readable type, the only guard against a hot donor); (2) `bright`: a steady thin disk (Shakura & Sunyaev 1973) that radiates the binary's `mean_luminosity`, with no heating by the X-rays, so a lower bound of the light; (3) `quiescent`: a disk at 3,700 K all over. A bright disk with neither (1) nor (2) is not served |
| `abs_mag_source` | dict | `blackcat` (1, bright: the catalogue's magnitude is the disk's), `blackcat-system` (1, quiescent: the catalogue's magnitude is the binary's, and the disk's share is assumed), `watchdog` (2), null (3) |
| `assumed` | list | the fields that a rule fills in place of a measurement, of `state`, `inner_radius`, `outer_radius`, `inclination`, `position_angle`, `abs_mag` (item column `disk.assumed.item`, dict). `state` with no `variability`; `inner_radius` of a quiescent disk; `outer_radius` with an assumed donor mass or period (`donor_mass_assumed`, `orbital_period_assumed`, or no `donor_mass`) and for a high-mass binary, whose disk a wind feeds; `inner_radius` and `outer_radius` when the hole's mass is the middle of a range (`star.assumed`); `inclination` with no value and no range; `position_angle` when null, and from a `jet`: a jet follows the spin of the hole, and the outer disk the orbit; `abs_mag` by rules 2 and 3, for a quiescent disk, and with no `reddening`, where it keeps its dust |
| `references` | list | the papers of `inclination` and of `position_angle`: item columns `disk.references.<field>` (a citation, below) |

#### Pair orbits

`orbit` is the orbit of a pair's second member about its first, ready to draw. `first` and `second` give the two members. A point of three stars of two sides (the `inner` of one is null, the other two share theirs) holds the pair of the first star of each side, as Gaia sees the outer pair of a close triple. Its second star stands for both stars of its side, so neither star takes the pair's values of a star. An orbit at the period of the inner pair stays off, as that pair has no node, unless a paper gives it: then the point holds the pair of its two stars with one `inner`. Each element comes from the first orbit that has it: a paper, the MSC, ORB6, SBX, OEC, then Gaia DR4; within one source, the orbit with the most elements first. A measured `e` or `ω` comes before an assumed one. An orbit names a pair by a component id or by a point that holds the pair. An MSC and a WDS id that are equal name one star unless their separations disagree. Then each source reads its own catalogue: the MSC's for the MSC, the WDS's for ORB6 and SBX. A star that stands in both trees takes the MSC's member, unless only the WDS's is in a pair. An orbit that names a host reaches the pair of the host and its brown dwarf only at the period of the record, within 5%: the host can have a companion that no tree lists. An orbit is drawn when it has `period`, a semi-major axis, `inclination` and, unless it is circular, `arg_periastron`. An angular semi-major axis takes `distance`; with none, Kepler's third law gives it from the total mass of a paper, of Gaia DR4 or of OEC (`computed`). The scene's elements (`a` to `phase`) are on the ecliptic and the mean equinox of J2000, as the planets' elements (Planets, "Elements"); the sky's elements are on the plane of the sky.

| Field | Type | |
|---|---|---|
| `first`, `second` | int8 | the places of the first and the second member in the node's `members`, from 0: 0 and 1 on a node of two members, and on a point of three stars the two stars of its pair |
| `a` | float64 | semi-major axis of the relative orbit (AU) |
| `e` | float64 | eccentricity |
| `i`, `om`, `w` | float64 | inclination, longitude of the ascending node, and argument of periastron of the second member, on the ecliptic of J2000 (deg) |
| `ma` | float64 | mean anomaly at `epoch` (deg) |
| `n` | float64 | mean motion (deg/day) |
| `epoch` | float64 | JD of `ma`, in the time scale of its source |
| `phase` | dict | what fixes `ma`: `periastron`, `eclipse` (the second member in front of the first at the primary eclipse), `osculating` (the epoch of a photometric-dynamical fit), or `assumed` (no epoch: periastron at J2000) |
| `period` | float64 | days |
| `semi_major_axis` | float64 | AU, as `a` |
| `semi_major_axis_arcsec` | float64 | the angular semi-major axis that gave `semi_major_axis` with `distance` (arcsec); null when a source gives AU or Kepler's third law gives it |
| `eccentricity` | float64 | as `e` |
| `inclination` | float64 | to the plane of the sky (deg); under 90 the second member turns from north to east |
| `node` | float64 | the position angle of the node, from north through east (deg) |
| `node_ascending` | bool | true when `node` is the ascending node, where the second member moves away from us; false when it can be either node |
| `arg_periastron` | float64 | of the second member, from `node` (deg) |
| `periastron_time` | float64 | JD of a periastron |
| `barycentre` | float64 | the place of the barycentre on the line from the first member to the second, as a share of their separation: m2 / (m1 + m2). 0 with no mass ratio |
| `centre` | dict | `barycentre`; `primary` when no source gives a mass ratio: the first member stays at the centre, and the second moves on the relative orbit |
| `mass_ratio_source` | dict | the source of `barycentre` |
| `period_source`, `semi_major_axis_source`, `eccentricity_source`, `inclination_source`, `node_source`, `arg_periastron_source`, `epoch_source` | dict | the source of each element: `literature`, `msc`, `orb6`, `sbx`, `open-exoplanet-catalogue` or `gaia-dr4-orbits`. When Kepler's third law gives the semi-major axis, the source of the masses |
| `assumed` | list | the elements that a rule fills (item column `orbit.assumed.item`, dict): `eccentricity` (0), `arg_periastron` (90° on a circular orbit), `epoch` (J2000, `phase` `assumed`), `node` (below) |
| `computed` | list | the elements that other values give: `semi_major_axis` by Kepler's third law (item column `orbit.computed.item`, dict) |
| `references` | list | the works of the elements, one per source, in source order: item columns `orbit.references.<field>` (a citation, below) |

The mass ratio of the barycentre comes from the first of: the two masses of a paper, the K1 and K2 of an MSC or an SBX orbit, the two masses of Gaia DR4 (`nss_masses`), the two masses of OEC, then the two masses of the pair in the MSC (`sys.tsv`, `msc`). An MSC mass with the code `m` is the minimum mass of the secondary of a single-lined orbit, so it gives no ratio.

A pair with no node on the sky has the node of its planets: one angle per system, from a hash of the ID of its root (Planets, the `assumed` field), named `node` in `assumed`. A circumbinary planet with no node of its own takes its pair's node. So the pair and its planet are in one plane.

ORB6 and the MSC can give either node (`node_ascending` false). ORB6 flags an ascending node: `*` where it is identified, `q` where ORB6 turned the published node by 180°. An orbit of the pair whose ω is fixed by its velocities or by an eclipse settles it: when its ω and the visual orbit's are more than 90° apart, `node` and `arg_periastron` turn by 180°, and `node_ascending` is then true. An assumed ω, of either orbit, settles nothing.

A citation:

| Field | Type | |
|---|---|---|
| `source` | dict | the source of the elements or values that it cites |
| `reference` | string | the source's key of the work: a paper key of the constants (`literature`), the note of the orbit (`msc`: "SB9_2192 2002AJ....124.1144L", "NSS SB1"), a WDS reference code (`orb6`: "Msn2023"), a bibcode (`sbx`), or a solution id (`gaia-dr4-orbits`) |
| `short` | dict | the authors and the year ("Doyle et al. 2011"); null when the export does not know the work |
| `title` | dict | the title, with the journal |
| `url` | dict | a DOI or an ADS page |

A page shows `short` and `title`, else `reference`, and links them to `url`. A paper key has its work from the constants (`constants/stars/binaries.py`, `constants/stars/compact_masses.py`, `constants/stars/disk_axes.py`, `literature.py`). A Gaia DR4 orbit cites the DR4 release paper, Gaia Collaboration 2026b (Gaia Data Release 4: Content and properties). An MSC note of a Gaia orbit (`NSS …`, `DR3 …`) cites Gaia Collaboration, Arenou et al. 2023: the MSC takes those orbits from DR3. A bibcode, also one inside an MSC note, links to its ADS page with no `short` or `title`. An ORB6 code has no citation yet: its work is in the WDS reference file, which the export does not read.

A client reads a system from the root's row: the tree gives every node and its parent, and the row of each node gives its members. From any star or node, Metadata `system` names the root. The row of a point in Point source keeps the fits that assume one star (FLAME, GSP-Phot). Its System row (bit 3 of `mask`) says that they do not hold, and so does its class `binary star` or `multiple star`. A resolved system keeps its ID from one ingest to the next by the catalogue ids in its Metadata `cross_ids`, under the rule of every ID. A point keeps its own ID.

### Redshift (table 4)

The galaxies. A galaxy is one point: a chosen place inside it. The point of the Milky Way is Sgr A*. The ID of a galaxy has home table 4 and the cell of its point's position at the Gaia epoch of the ingest that minted it (J2016.0 for IDs minted from DR3, J2017.5 from DR4). A galaxy has a Metadata row with the class `galaxy` and bit 4 of its `mask`, and no row in another table. It draws in the galaxy tree (`gx`, below), and the Milky Way draws there at Sgr A*.

The sources, in pass order: the galaxy list of the repo (`constants/galaxies/literature.py`, source `galaxy-literature`), a hand-made list of values read from papers, in this pass of the galaxies that no catalogue holds; the Local Volume Database (`lvdb`, Pace 2025); the Catalog and Atlas of the Local Volume Galaxies (`lvg`, Karachentsev, Makarov & Kaisina 2013); the Heraklion Extragalactic Catalogue (`hecate`, Kovlakas et al. 2021), the HyperLEDA galaxies to about 200 Mpc; Cosmicflows-4 (`cosmicflows-4`, Tully et al. 2023); the NED Local Volume Sample (`ned-lvs`, Cook et al. 2023, version 2026-04-24), the galaxies of NED within 1000 Mpc. NED-LVS gives a galaxy (type `G`; pairs and triples are groups) that has a spectroscopic redshift that NED does not flag as unreliable, or a redshift-independent distance; a photometric redshift is left out, and so is a distance of Tully's Nearby Galaxies Catalog (`Tully est`, a velocity through a model). Two more redshifts count as flagged: a redshift of exactly 0 with no uncertainty, which is no measurement (Cook et al. 2023, App. A.2.2), and a DESI redshift (NED's reference `2023arXiv230606308D`, the Early Data Release) under 300 km/s, which the DESI reader leaves out too. Such a row stays only with a redshift-independent distance. A NED-LVS row links through SIMBAD by its name, else it matches a galaxy by its centre (3σ of 1″ and the galaxy's error) at the same redshift (300 km/s); inside a galaxy's ellipse at its redshift, off the centre, it is a part of it and mints nothing, and so is a row at the centre of a galaxy that another row holds (NED lists some galaxies twice). A row that keeps its SIMBAD links is never a part. A NED-LVS row drops a SIMBAD link to a PGC number that HECATE or Cosmicflows-4 puts far from it (SIMBAD gives some objects the number of another galaxy), and a row far from where they and SIMBAD put each PGC number of its object mints nothing. A HECATE galaxy with a Gaia star on its centre is a galaxy, and the star stays a star. A HECATE row matches within its astrometric precision (its flag F: 10^F″, at least 10″). HECATE's distances are not read: its measured ones are NED-D's. The exception is a member of the Virgo cluster (the Extended Virgo Cluster Catalog) with no NED-D distance, HECATE's distance method `Zv`: its distance is that of the cluster's members with a measured distance at its velocity, with their scatter as the error (Kovlakas et al. 2021, Sect. 3.2.1), a `membership` distance. A member's velocity is its motion in the cluster, so the flow model puts these 617 galaxies from 0.1 to 40 Mpc. A HECATE or NED-LVS row slower than 300 km/s either way loses its redshift when an SDSS DR17 spectrum of class STAR with no warning sits within 1.5″ of its centre at its velocity (300 km/s): such a row is mostly a foreground star, or a galaxy behind a star whose redshift is the star's, and SDSS classes some Virgo dwarfs as stars. The row still mints when SIMBAD types it as a galaxy, and matches within 1.5″ (the reach of the star spectrum); another source's redshift or distance places it, else it has no distance. A row that SIMBAD does not type as a galaxy mints nothing. Then DESI Data Release 1 (`desi-dr1`, the redshift catalogue `zall-pix-iron`) and SDSS DR17 (`sdss-dr17`, `specObj-dr17`), the spectroscopic surveys. DESI gives a galaxy (`SPECTYPE` GALAXY) with no warning (`ZWARN` 0), the best spectrum of its target (`ZCAT_PRIMARY`), on a target fibre, whose Δχ² passes the floor of one of its target classes: 40 for the bright galaxy survey, 15 for the luminous red galaxies under z = 1.5 (DESI Collaboration 2024, AJ 168, 58, Sect. 4.2), and 40 for the others, whose own criterion needs a line flux that the catalogue lacks. Under z = 0.002, where Redrock chooses between a star and a galaxy template (the good `STAR` fits of DR1 span cz −588 to 588 km/s), a DESI galaxy stays only when its Tractor profile has an extent (`MORPHTYPE` not `PSF` or `DUP`, and a radius). SDSS gives a galaxy (`CLASS` GALAXY) with no warning (`ZWARNING` 0) and a valid fit (`Z_ERR` not negative), the best spectrum of its object (`SPECPRIMARY`). A survey galaxy with a cz under 300 km/s, every blueshifted one included, is left out: such rows are mostly stars, but about 133 DESI rows near M 87 are blueshifted Virgo members. Of two rows of one survey within 1.5″ at the same redshift (300 km/s), one galaxy under two targets, the one with the larger Δχ² (DESI) or median signal-to-noise ratio (SDSS) stays. A survey row matches a galaxy by its centre (3σ of 0.5″ and the galaxy's error) at the same redshift (300 km/s), so a DESI and an SDSS spectrum of one galaxy are one ID; inside a galaxy's ellipse, off the centre, at its redshift within 500 km/s (the galaxy's rotation), it is a part and mints nothing, and so is a row within 1.5″ of the centre of a galaxy that another row holds. Survey rows have no SIMBAD names. Then AllWISE (`allwise`, the AllWISE Source Catalog at IRSA), which adds a W1 to the SDSS galaxies that no other catalogue gives one: an SDSS galaxy with no DESI galaxy and no HECATE or NED-LVS galaxy with a W1 within 1.5″ takes its nearest AllWISE source within 2.5″, when no other such galaxy is nearer to that source; the row claims the galaxy's `sdss/specobjid` and adds nothing else, and AllWISE's designation is no cross id. Then the Siena Galaxy Atlas 2020 (`sga-2020`, Moustakas et al. 2023), which adds g and r to the galaxy of its PGC number: its row claims `pgc/leda` and adds nothing else, and mints nothing; a row far from where HECATE or Cosmicflows-4 and SIMBAD put its PGC number adds nothing, and of the rows that reach one galaxy, the one with the largest `D26` adds its g and r. A row adds nothing where the atlas marks its photometry as unreliable: a failed, skipped or rejected ellipse fit (`ELLIPSEBIT`), a bright star on its centre (`MASKBITS` BRIGHT), more than 30% of it masked in g or r (`FRACMASKED`), or a saturated or masked centre in g or r (`MASKBITS` SATUR, ALLMASK) on a galaxy under 4′ (on a larger one it is the nucleus). Last, the entries of the galaxy list with a PGC number (`galaxy-literature-claims`). Such an entry adds its paper's values to the galaxy of the catalogues that holds that number (the claim of HECATE or Cosmicflows-4, or the SIMBAD link of another catalogue's row) and mints nothing; it stages at the first catalogue row of the number in pass order. An entry whose number no catalogue row has, or whose claim reaches no galaxy, fails the ingest. Its values win each group that they fill (`w1`, `colour`, `morphology`, the masses and the star formation rate), as a paper's measurement of that galaxy over the catalogues' photometry, compiled types and type colours; it gives no position, distance, name or class. Each group has its source column, as in Point source, and all columns of a group are null when no source has a value. A group takes the first source in its order, except the measured distance, which takes the smallest error. The object entry of a galaxy of the list cites the paper of each of its groups in `references`, by group name ([objects.md](objects.md)).

| Column | Type | |
|---|---|---|
| `id` | id | |
| `ra`, `dec` | float64 | ICRS position of the point at J2017.5 (deg). The Milky Way: the position of Sgr A* at 2020.0 from Xu et al. 2022, moved back 2.5 years with the proper motion of the same paper (−3.152 and −5.586 mas/yr, the reflex of the Sun's orbit) |
| `position_source` | dict | `galaxy-literature`, `lvdb`, `lvg`, `hecate`, `cosmicflows-4`, `ned-lvs`, `desi-dr1` (the target position), `sdss-dr17` (the plug position) |
| `distance`, `distance_lower`, `distance_upper` | float64 | a distance of the galaxy list from the Sun to the point, with its 1σ bounds (pc). The Milky Way: `R0` of the pipeline (`galaxy/geometry.py`), 8,277 ± 34 pc (GRAVITY Collaboration 2022; the statistical 9 pc and the systematic 33 pc of GRAVITY Collaboration 2021 in quadrature) |
| `distance_method`, `distance_source` | dict | `dynamical` (the orbits of stars about the central black hole); `galaxy-literature` |
| `z`, `z_error` | float64, float32 | the redshift as the source gives it, with its 1σ error |
| `z_frame` | dict | `heliocentric` or `cmb` |
| `z_technique` | dict | how the source measured it, in its words; null when it does not say |
| `redshift_source` | dict | `lvdb`, `lvg`, `hecate`, `cosmicflows-4`, `ned-lvs` (NED's fiducial heliocentric redshift; `z_technique` `SPEC`), `desi-dr1`, `sdss-dr17` (heliocentric; `z_technique` `SPEC`) |
| `distance_modulus`, `distance_modulus_error` | float32 | a measured luminosity distance from one method (mag), with its 1σ error. A catalogue value with no error takes the typical error of its method (`galaxies/distance.py`, `TYPICAL_ERRORS`) |
| `measured_distance_method` | dict | `trgb`, `cepheid`, `maser`, `sbf`, `sn-ia`, `sn-ii`, `supernova`, `tully-fisher`, `baryonic-tully-fisher`, `fundamental-plane`, `brightest-stars`, `numerical-action`, `rr-lyrae`, `eclipsing-binary` and the other methods of the catalogues' own lists (`membership`: the distance of the group or cluster where the catalogue puts the galaxy); `measured` when the catalogue names none |
| `measured_distance_reference` | dict | the paper of the distance as the catalogue cites it (a bibcode or the catalogue's reference key), null when it cites none |
| `measured_distance_source` | dict | the source with the smallest `distance_modulus_error`: `lvdb`, `lvg`, `cosmicflows-4`, `ned-lvs` (the weighted average of NED-D's primary indicators, else its secondary ones, as a luminosity distance; methods `primary-average` and `secondary-average` for an average of several methods, `median` for NED's median of a mix; an error of 0 counts as none; the error is at least the typical error of the indicator, 10% for a primary and 25% for a secondary one, as Cook et al. 2023 give them, since an average's stated error treats its measurements as independent), `hecate` (the `membership` distance of a Virgo cluster member, only when no other source gives one) |
| `w1_mag`, `w1_mag_error`, `w1_partial`, `w1_source` | float32, float32, bool, dict | apparent WISE W1 (3.4 µm, Vega mag): `galaxy-literature`, `galaxy-literature-claims` (a paper's total), `hecate` (the WISE forced photometry), `ned-lvs` (AllWISE's 22″ aperture or profile fit, or the z0MGS total of about 15,000 galaxies within 50 Mpc), `desi-dr1` (the Tractor model's flux in unWISE, a total, so never partial; AB − 2.699; none under a signal-to-noise ratio of 3), `allwise` (the profile fit `w1mpro`; none under a signal-to-noise ratio of 3, or when the band-1 artefact flag marks a spike, persistence, a halo or a ghost). An `allwise` W1 counts only where no other source gives one; then a W1 that is not `w1_partial` wins before the source order. `w1_partial`: the photometry misses part of the light, for a HECATE galaxy that it treats as a point source or whose D25 semi-major axis is 1′ or more (there the median Ks − W1 is −1.4 to −3.2 mag, against 0.3 to 0.4 below 1′), and for a NED-LVS AllWISE W1 of a galaxy whose diameter is 1.5′ or more, also one that NED flags as uncertain (the median Ks − W1 falls from 0.30 under 0.5′ to −0.02 at 1.5–2′ and −0.26 at 3–5′; z0MGS stays 0.26 to 0.33 at every size), and for an AllWISE W1 that AllWISE resolves (`ext_flg` above 0, or a profile fit with a reduced χ² of 2 or more: against DESI's Tractor W1 it misses 0.30 to 0.71 mag, a point-like fit 0.09). The Milky Way's is its absolute W1, −23.53 ± 0.20 (Fielder et al. 2021, Table 1, at h = 0.7), moved to the distance of its point, so the rule of the other galaxies gives its absolute W1 back |
| `v_mag`, `v_mag_error`, `v_source` | float32, dict | apparent V (Vega mag): `lvdb` |
| `ks_mag`, `ks_mag_error`, `ks_estimated`, `ks_source` | float32, float32, bool, dict | apparent 2MASS Ks (Vega mag): `hecate`, `lvg` (no error), `ned-lvs` (the total of the Large Galaxy Atlas or the Extended Source Catalog; a Point Source Catalog Ks in a 4″ aperture is left out). `ks_estimated`: the LVG estimates it from B and the type, as 2MASS has none |
| `b_mag`, `b_mag_error`, `b_source` | float32, dict | apparent total B (Vega mag): `hecate` |
| `g_mag`, `r_mag`, `colour_source` | float32, dict | apparent g and r (AB mag): `galaxy-literature`, `galaxy-literature-claims` (a paper's total of the galaxy: the band it prints and its g − r, the other band from the two), `sga-2020` (the cumulative magnitudes `G_MAG_SB26`, `R_MAG_SB26` within the r-band isophote of 26 mag/arcsec², else within the outermost isophote down to 22 mag/arcsec² that the profile reaches, where the median g − r is up to 0.05 redder; none under a signal-to-noise ratio of 3), `hecate` (SDSS), `desi-dr1` (Legacy Surveys DR9; none under a signal-to-noise ratio of 3). HECATE's and DESI's photometry is of one survey source, which in a large galaxy is a part of it (M 51's DESI row: r 19.0). The catalogues' g and r are as observed, with the Milky Way's extinction in them; a paper's is as it prints it, which can remove that extinction (M 31's does). The Milky Way's come from the galaxies like it in stellar mass and star formation rate, in the SDSS passbands at rest (Licquia, Newman & Brinchmann 2015, Table 1): r is its absolute r at h = 0.7, −21.77, and g that r plus the paper's g − r, 0.682 (+0.066, −0.056), which the paper measures directly rather than as the difference of its absolute g and r; both moved to the distance of its point as its W1. M 31: g 3.86 and g − r 0.80 (Tempel et al. 2011, Table 2: their integral photometry from the SDSS mosaics, the visible colours, with the Milky Way's extinction removed and M 31's own dust kept) |
| `diameter`, `diameter_definition`, `axis_ratio`, `position_angle`, `inclination`, `shape_source` | float32, dict | the major axis (arcmin), what it measures, in this order of sources: `hecate` (`d25`, the isophote of 25 B mag/arcsec²: HyperLEDA's D25, and the other catalogues' sizes that HECATE rescales to it, Kovlakas et al. 2021, Sect. 2); `lvg` (`holmberg`, the isophote of about 26.5 B mag/arcsec², measured by eye on calibrated images, Karachentsev et al. 2013, Sect. 3); `ned-lvs` (NED's fiducial diameter: `d25-r`, the isophote of 25 r mag/arcsec² of the Siena Galaxy Atlas, else of SDSS; else `total-ks`, 2MASS's total diameter in Ks, out to where its light profile is extrapolated; else `d25`, the plates' 25 B isophote; none where NED flags it as uncertain); `lvdb` (`half-light`, twice the half-light radius along the major axis); `lvg` (`below-holmberg`, the size of a dwarf at a level fainter than the Holmberg isophote: for a dwarf fainter than the isophote at its centre it "rather corresponds to the exponential scale", and those of the faint dwarf spheroidals were estimated at a much fainter level, Karachentsev et al. 2013, Sects. 3 and 6; the catalogue's mean B surface brightness within the diameter marks it when fainter than 26.5, as a diameter at the isophote encloses a brighter mean); `desi-dr1` (`half-light`, twice the half-light radius of DESI's Tractor profile; none for a point source; its b/a and angle from the profile's ellipticity). An isophotal diameter comes first. A half-light one measures a smaller part of the galaxy, and no single factor turns it into an isophote: on ingest 14, DESI's is 0.39 of HECATE's D25 (median; 0.25 to 0.57 from the 16th to the 84th percentile, 47,553 galaxies), the LVDB's 0.77 (0.49 to 1.60, 302). The isophotal ones agree to about 20 to 30%: against HECATE's D25, the LVG's is 1.18 (0.94 to 1.65, 902), NED-LVS's 1.19 (0.94 to 1.50, 166,177; SDSS 0.99, the Atlas 1.22, 2MASS 1.29, plates 1.09). A client that needs one definition reads `diameter_definition`. Then b/a; the position angle of the major axis east of north (deg); the inclination from face-on (deg). HECATE gives no b/a and no angle where its ellipse is a circle by default (its size flag 2) |
| `morphological_type`, `morphology_source` | dict | the revised Hubble type as published (`galaxy-literature`, `galaxy-literature-claims`), or the LVG's dwarf class (`Ir`, `Im`, `BCD`, `Tr`, `Sph`, `dE` …), else the revised Hubble type of HECATE's numerical type T, rounded half up (`E`, `E+`, `S0-` … `Im`; de Vaucouleurs et al. 1991). The Milky Way: `SAB(rs)bc` (de Vaucouleurs & Pence 1978) |
| `bulge_share`, `bulge_sersic_index`, `bulge_radius_ratio`, `bulge_fit_quality`, `bulge_source` | float32, int8, dict | the bulge of the 3.6 µm model of `salo-2015` (Salo et al. 2015, table 7), a galaxy of S4G: B/T, the bulge's fraction of the model's total flux, 0 in a model with no bulge (a bar, a nucleus or a lens is a component of its own, outside B/T); the bulge's Sérsic n (1 for an exponential bulge); the bulge's half-light radius over the scale length of the model's disc (its largest exponential or edge-on disc), null with no such disc; the paper's quality flag, 5 (good), 4 (good, but near edge-on or with discs that may be degenerate) or 3 (an uncertain model). Null for a galaxy with no model |
| `stellar_mass`, `stellar_mass_lower`, `stellar_mass_upper`, `stellar_mass_source` | float32, dict | the mass of the stars, with the bounds that the source prints (solar masses). The Milky Way: 5.04 (+0.43, −0.52) × 10¹⁰, the bulge and the two discs of the mass model of Cautun et al. 2020 |
| `total_mass`, `total_mass_lower`, `total_mass_upper`, `total_mass_source` | float32, dict | M200, all the mass inside the radius where the mean density is 200 times the critical density (solar masses). The Milky Way: 1.08 (+0.20, −0.14) × 10¹² (Cautun et al. 2020) |
| `star_formation_rate`, `star_formation_rate_lower`, `star_formation_rate_upper`, `star_formation_rate_source` | float32, dict | the present star formation rate (solar masses per year). The Milky Way: 1.65 ± 0.19 (Licquia & Newman 2015) |
| `adopted_distance`, `adopted_distance_error` | float64 | the comoving distance where the galaxy is drawn, with its 1σ error (pc). NaN error: a catalogue distance with no error whose method has no published typical error. NaN distance: no candidate. A redshift below what the flow model predicts at the observer (a velocity near zero) gives none, and nor does a redshift whose distance is not larger than its error, so a galaxy with only such a redshift is not drawn |
| `adopted_method` | dict | what gives it: a `measured_distance_method`, `dynamical` (the galaxy list), `group` (the measured distance of its group), `group-redshift` (its group's velocity through the flow model), `redshift` (its own velocity through the flow model) |
| `light_travel_time` | float64 | the time the light took to reach us from the adopted distance (years) |
| `members` | list of id | the IDs of the direct members: satellite galaxies and star clusters, whose `parent` is this galaxy, brightest first (below). Null for none |

The adopted distance is the candidate with the smallest error of four: the galaxy's measured distance (the modulus, or a distance of the galaxy list), its group's measured distance, its group's velocity and its own velocity, each through the 2M++ flow model of Carrick et al. 2015 at H0 = 74.6 km/s/Mpc. A member of a group of two or more galaxies never takes its own velocity, and nor does a galaxy whose distance has no error or is a `membership` distance. A group above the Milky Way gives no candidate. The error of a velocity distance holds the flow model's leftover scatter (150 km/s), the velocity's own error and the bias of the flow model within about 12 Mpc. A velocity distance that is not larger than its error is no candidate, as the velocity does not tell it from zero: under 3.0 Mpc for a galaxy and 3.5 Mpc for a group (the scatter alone is 2.0 Mpc). Against the TRGB, Cepheid, maser, SBF and SN Ia distances of the galaxies in no group of two or more, 51% of the 35 velocity distances under 3.0 Mpc are within a factor of 2, and 89% of the 135 from 3.0 to 10 Mpc. Its value, the comoving distance, places the galaxy; `light_travel_time` is the time that a panel shows.

The table has no size column for the Milky Way. The one isophotal diameter of the Milky Way in the literature rests on a disc scale length twice today's, so the size of the Milky Way is told by measured values in the `facts` of its object entry: the half-light radius, the scale length, the scale heights and the extent of the disc. That entry also has the values that no galaxy catalogue gives, such as the age, and the estimates of its stars and planets.

### Population (table 5)

Star clusters and associations. The ID has home table 5, and the Metadata row bit 5 of its `mask`. The sources, in their order: the globular clusters of Baumgardt (4th version, `baumgardt`), Baumgardt's clusters of the LMC, the SMC, Fornax and M 31 (`baumgardt-local-group`), the globular clusters of the Local Volume Database in the Milky Way and in other galaxies (`lvdb-clusters`) and of Harris 2010 (`harris`); the open clusters, moving groups and associations of Hunt & Reffert 2024 (`hunt-reffert-clusters`), MOCAdb (`mocadb`) and the UCC (`ucc`); the OB associations of Quintana et al. 2026 (`quintana`) and Wright 2020 (`wright`); the clusters and associations of the SMC and the Magellanic Bridge of Bica et al. 2020 (`bica-2020`) and of the Magellanic Clouds of Bica et al. 2008 (`bica-2008`); the confirmed globular clusters of M 31 of the Revised Bologna Catalogue V.5 (`bologna-rbc`). One cluster has one ID across them (`extrasolar/clusters/match.py`). The Metadata `class` is `globular cluster`, `open cluster`, `moving group`, `stellar association`, `OB association`, or `star cluster` for a cluster too far to classify and for a cluster of another galaxy that no catalogue calls globular. `star cluster` is generic: a specific class of any source beats it, as a specific class beats `star`. The Metadata `parent` of a cluster of another galaxy is that galaxy, as its catalogue names it: Bica 2020 names the SMC for the Bridge too, and a Bica 2008 row takes the Cloud whose centre is nearer on the sky. Each group has its source column.

| Column | Type | |
|---|---|---|
| `id` | id | |
| `ra`, `dec`, `position_source` | float64, dict | ICRS centre (deg) as its catalogue gives it, not moved to the frame's epoch |
| `distance`, `distance_error`, `distance_method`, `distance_source` | float64, dict | the distance (pc) with its 1σ error, and how: `parallax` (the members' mean parallax), `kinematic-model` (the centre of MOCAdb's BANYAN Σ model of the members), `isochrone`, `sed-fitting` (of the members), `horizontal-branch`, `host` (of the host galaxy) or a method of a galaxy distance. The smallest error wins across the sources. A distance from the members' mean Gaia parallax (Hunt & Reffert) holds a parallax systematic of 0.011 mas in quadrature (Vasiliev & Baumgardt 2021). A MOCAdb distance has no stated error and takes 8% of the distance, the typical difference from Hunt & Reffert. A row of Hunt & Reffert, MOCAdb or the UCC of a globular cluster, or of a cluster that a globular cluster row joins, has no distance and no `radius_50`: Baumgardt, the LVDB and Harris place the globular clusters (Hunt & Reffert put C 0422−213 at 5 kpc, Baumgardt at 85 kpc; MOCAdb's BANYAN Σ model is made for young nearby groups) |
| `parallax`, `parallax_error`, `pmra`, `pmra_error`, `pmdec`, `pmdec_error`, `motion_source` | float32, dict | the members' mean parallax (mas) and proper motion (mas/yr, `pmra` on ra·cos dec) |
| `radial_velocity`, `radial_velocity_error`, `radial_velocity_source` | float32, dict | km/s |
| `radius_core`, `radius_50`, `radius_half_light`, `radius_tidal`, `radii_source` | float32, dict | pc: `radius_50` holds half the members (for MOCAdb and Quintana, that of a round Gaussian with the members' spread), `radius_half_light` half the light |
| `diameter`, `axis_ratio`, `position_angle`, `shape_source` | float32, dict | the size on the sky of a catalogue that gives no radius in pc (Bica): the major axis (arcmin), b/a, and the angle of the major axis east of north (deg) |
| `age`, `age_error`, `age_source` | float32, dict | Myr; the smallest error wins |
| `metallicity`, `metallicity_error`, `metallicity_source` | float32, dict | [Fe/H] (dex); [M/H] for Bica 2020 |
| `extinction`, `extinction_error`, `extinction_source` | float32, dict | A_V (mag) |
| `mass`, `mass_error`, `mass_source` | float32, dict | solar masses |
| `integrated_v_mag`, `brightness_source` | float32, dict | the integrated apparent V (mag) |
| `integrated_g_mag`, `member_brightness_source` | float32, dict | the apparent G (mag) of the summed flux of the members in a member list at its probability cut (Hunt & Reffert, UCC). Of two lists the brighter sum wins: a list only misses light |
| `member_count`, `member_count_source` | int32, dict | the catalogue's count of members, also those with no ID |
| `adopted_distance`, `adopted_distance_error`, `adopted_method` | float64, dict | as in Redshift. A cluster in a galaxy that does not hold the Sun and with no distance of its own takes the galaxy's adopted distance (`host`), so most clusters of the Magellanic Clouds and of M 31 sit at their galaxy's distance. A row of Hunt & Reffert, MOCAdb or the UCC gives no `distance`, `radius_50` or `class` to a cluster that any catalogue places in another galaxy: these Gaia catalogues of the Milky Way fit the foreground stars. |
| `members` | list of id | the IDs of the direct members: stars, star systems (their roots) and clusters. The member stars come from Vasiliev & Baumgardt 2021 (globular clusters), Hunt & Reffert 2024 and the UCC, by their Gaia DR3 id, at a membership probability of 0.5 or more (`extrasolar/clusters/members.py`). A star in two lists is a member of the cluster where its probability is higher. A listed star with no ID is not a member. Brightest first (below) |

### Galaxy group (table 6)

Groups, clusters and superclusters of galaxies and associations of groups, one level each. The ID has home table 6, and the Metadata row bit 6 of its `mask`. A group or a cluster draws no point: it is no light source.

Groups. Kourkchi & Tully 2017 within 3,500 km/s (`kourkchi-tully-2017`), Tully 2015 for the 2MASS galaxies (`tully-2015`) and Cosmicflows-4 (`cosmicflows-4-groups`, table 4) key a group by its 1PGC, the PGC number of its dominant galaxy, so a key is one ID across them (cross id `pgc-group/1pgc`). A galaxy is a member of the group of the first of the three that lists it, also when that catalogue has it alone; a group exists when two or more galaxies are its members. The catalogues list a galaxy by its PGC number; a listed galaxy whose PGC number no ID holds is the galaxy at its place (within 3σ of 1″ on each side, at the same redshift within 300 km/s where the catalogue gives the galaxy's velocity, as Tully 2015 does) that holds no PGC number, such as a NED-LVS galaxy that SIMBAD does not name. Kourkchi & Tully split the Local Group into the groups of M 31 and of the Milky Way; here both are the Local Group, keyed by M 31 (PGC 2557), with its centre at the luminosity-weighted centre of the two (table 2: Ks luminosity and distance), as Kourkchi & Tully place a group. Tempel et al. 2017 (`tempel-2017`) group the SDSS main sample (r < 17.77, z < 0.2) and come last: a Tempel galaxy at the place of a galaxy that one of the three lists takes that catalogue's group, also a group of one; the listed galaxy is at the redshift that the galaxy catalogues give it, else at its catalogue's velocity (Tully 2015 gives PGC 42052 20,000 km/s, HECATE 13,233). A Tempel group joins the group that holds its brightest galaxy (rank 1) when that group exists; of two Tempel groups whose brightest galaxies are in one group, the one with more galaxies joins. Else it is a group of its own (cross id `tempel-group/2017`) when two or more of its galaxies are left to it. Tempel names no PGC number, so each member is the galaxy at its place, as above, at the same redshift.

Clusters. Abell, Corwin & Olowin 1989 (`abell-aco`, tables 3 to 5), the line-of-sight components of Abell clusters below z = 0.15 in the input catalogue of MSCC (`mscc-clusters`, Andernach's redshift compilation; the component with the most spectroscopic members is Abell's cluster), MCXC-II (`mcxc-ii`), PSZ2 (`planck-psz2`) and eRASS1 (`erass1-clusters`), in this pass order. One ID per cluster: a row joins a cluster of an earlier catalogue by the id that its catalogue gives it in another (the component of an Abell cluster), else by a name of the row or its SIMBAD object at the same redshift (eRASS1's `MatchName`, MCXC-II's other names, PSZ2's redshift counterpart and MCXC name, Abell numbers), else by position within 1 R500 at the same redshift. Redshifts agree within 1,500 km/s or three times their combined errors; R500 is the larger of the two rows', else 0.9 Mpc. A group whose centre and redshift fall inside a cluster by the same rule is that cluster: a group of the three Tully catalogues first, then a Tempel group of its own with five or more galaxies (smaller ones joined clusters by chance in 13–30% of cases, with the groups moved 3°), the group with the most galaxies first. Every other group (of the Tully catalogues, or a Tempel group of its own of any size) whose centre is inside a cluster's R500, else inside the radius of the cluster's group, else within 0.9 Mpc, at its redshift, is a member of that cluster (its Metadata `parent`): Tempel splits some clusters into groups that no Tully group holds, and one ID holds only one id of a catalogue. A cluster exists when it is a group, or when a row of it has a redshift that counts: a measured redshift (no estimated one of the Abell components or of MCXC-II), and for eRASS1 a contamination probability below 0.5. Coma is one ID with `aco/1989/ACO 1656`, `mscc-cluster/2014/A1656`, `mcxc/ii/MCXC J1259.7+2756`, `psz2/2016/PSZ2 G057.80+88.00` and the group `pgc-group/1pgc/44715`; eRASS1 covers only the western Galactic hemisphere, which Coma is not in.

Superclusters. MSCC (`mscc`) and SSCC (`sscc`) of Chow-Martínez et al. 2014, and Einasto et al. 2001 (`einasto-2001`: tables A1 and B2), in this order, candidates left out. Members are compared as line-of-sight components of the input catalogue of MSCC: an Einasto member, an Abell cluster, is its main component. A supercluster of a later catalogue is one of an earlier catalogue when an MSCC or SSCC row names it (their Einasto numbers), or when more than half of the members of one of the two are members of the other; each earlier one takes at most one, a name first, then the most shared members. The registry holds one row of a catalogue per ID, so a later supercluster that is part of an earlier one (named by it, or with more than half of its members in earlier superclusters) but loses has an ID of its own, a piece under that one: the earlier supercluster that ranks first in the same order is its `parent`. A supercluster's members are the clusters that its catalogue lists, and its pieces. A supercluster row links its SIMBAD object within its extent: half of MSCC's or SSCC's largest separation of two members, else the largest separation of a member's Abell centre from the supercluster's centre.

A group of Kourkchi & Tully, Tully 2015 or Cosmicflows-4 holds SIMBAD's object of the group (cross id `simbad/oid`), and so its Wikidata item, when SIMBAD's hierarchy gives that object (type `GrG` or below) as the parent of more than half of the group's galaxies that SIMBAD has, and gives more than half of the object's children among the listed galaxies to this group. Clusters and superclusters take their objects from their own catalogues.

Associations. Kourkchi & Tully 2017 join their groups in associations (`kourkchi-tully-2017-associations`, table 4), keyed by the 1PGC of the most luminous group (cross id `pgc-association/1pgc`). An association exists when two or more of its groups exist. Its distance is table 4's, the weighted mean of its galaxies' Cosmicflows-3 distances with its error in percent: no later catalogue gives an association a distance.

The parent of a cluster or a group is its supercluster (MSCC, then SSCC, then Einasto 2001), else its association. The parent of a piece of a supercluster is that supercluster. Laniakea is no catalogue entry, so it has no ID.

| Column | Type | |
|---|---|---|
| `id` | id | |
| `ra`, `dec`, `centre_source` | float64, dict | ICRS centre (deg) as its catalogue gives it, not moved to the frame's epoch, in this order: eRASS1's and MCXC-II's X-ray centre, Kourkchi & Tully's from Galactic coordinates, Tully 2015's luminosity-weighted from supergalactic coordinates, Cosmicflows-4's, Tempel's, PSZ2's, Abell's, then the supercluster's and the association's own (Einasto's from B1950) |
| `z`, `z_error`, `z_frame`, `redshift_source` | float64, float32, dict | the group's redshift, as for a galaxy: Kourkchi & Tully's heliocentric mean of its members; Tully 2015's median CMB redshift of its table 5 galaxies as the galaxy catalogues give them (table 5's velocities have errors of thousands of km/s), else its table 3 group velocity in the CMB frame with the cosmological adjustment of Tully et al. 2013 (eq. 14) taken off; the CMB mean of Cosmicflows-4 and of Tempel; then the heliocentric redshift of the cluster catalogues (MSCC's components, MCXC-II, eRASS1 with its error, PSZ2, Abell; a redshift that does not count, an estimated one of MSCC's components or of MCXC-II or one of unknown type of MCXC-II, gives none), the supercluster catalogues (Einasto's from its distance in h⁻¹ Mpc) and the association (from its velocity in the Local Sheet frame) |
| `distance_modulus`, `distance_modulus_error`, `group_distance_source` | float32, dict | the luminosity distance from the members with a measured distance (mag): Cosmicflows-4's of a group, then Kourkchi & Tully's of an association (table 4). Kourkchi & Tully's distance of a group is from Cosmicflows-3, Tully 2015's from the velocity, so neither is read |
| `member_count`, `member_count_source` | int32, dict | the catalogue's count of members: of a group, all of Kourkchi & Tully's galaxies, the 2MASS ones of Tully 2015, those of Cosmicflows-4 table 2, the SDSS ones of Tempel; of an association, the galaxies of its groups; of a supercluster, its clusters. Kourkchi & Tully's Local Group counts the members of its two groups, M 31's and the Milky Way's |
| `velocity_dispersion`, `velocity_dispersion_source` | float32, dict | along the line of sight (km/s): Kourkchi & Tully, Tully 2015, Tempel. A group that its catalogue gives one galaxy has none |
| `mass`, `mass_lower`, `mass_upper`, `mass_definition`, `mass_source` | float32, dict | solar masses with the published bounds; `m500`, `virial`, `luminosity` or `m200`. In this order: eRASS1, MCXC-II and PSZ2 (`m500`; PSZ2's from the SZ signal), Kourkchi & Tully, Tully 2015 (`luminosity`, from the Ks luminosity), Tempel (`m200`, from the velocity dispersion and the extent, inside 200 times the mean density of the Universe) and the associations (`luminosity`) |
| `r500`, `r500_source` | float32, dict | pc: eRASS1, MCXC-II. An eRASS1 M500 at the edge of its mass grid (10¹² or 10¹⁶ solar masses) or with no spread is no measurement: that row gives no mass and no R500 |
| `radius`, `radius_definition`, `radius_source` | float32, dict | pc: the catalogue's own size of a group, an association or a supercluster, as published: `second-turnaround` (Kourkchi & Tully 2017's R2t from the luminosity mass, Tully 2015's projected R2t), `first-turnaround` (Kourkchi & Tully 2017's associations, R1t), `r200` (Tempel 2017, inside 200 times the mean density of the Universe), `half-largest-separation` (MSCC and SSCC: half the largest separation of two member clusters, h₇₀⁻¹ Mpc at H0). Cosmicflows-4, the cluster catalogues and Einasto 2001 give none. A client frames a group by `r500`, else `radius`, else its members' extent |
| `richness`, `richness_class`, `richness_source` | float32, int8, dict | Abell's count of members between m3 and m3 + 2 and its richness class |
| `adopted_distance`, `adopted_distance_error`, `adopted_method` | float64, dict | as in Redshift: the group's measured distance (`group`) or its velocity through the flow model (`redshift`). A group above the galaxy of the Sun, the Local Group, is seen from inside, so its catalogue distance is no distance: it takes the distance of the luminosity-weighted centre of the galaxies below it, each at its adopted distance with the weight of its W1 luminosity (`members`). Its `ra` and `dec` stay the catalogue's |
| `members` | list of id | the IDs of the members, brightest first (below): the galaxies, groups and clusters whose `parent` is this row, and the galaxies below its member galaxies (a satellite's `parent` is its host, and the group catalogues count it as a member). It lists the members that have an ID, so it can differ from `member_count`. Null for none |

The `members` of Redshift, Population and Galaxy group are in order of apparent brightness, brightest first, so a client that draws or lists the first n members gets the brightest n (`galaxies/tree.py`). A galaxy counts by the apparent W1 that `gx` draws it by (`galaxies/brightness.py`: W1, else Ks, V, Ks from B or a partial W1, each less the typical offset of its broad type), a star cluster by its `integrated_v_mag`, else its `integrated_g_mag`, a star by its Gaia G in the member list that makes it a member. A member with none of these (a group, a cluster of galaxies, a galaxy with no band) comes last. Ties go by ID. The bands differ, so the order of a galaxy against a star cluster is rough.

### Pulsar timing (table 7)

The pulsars and magnetars, as their timing gives them. Three catalogues feed it, each a pass of the star ingest after SIMBAD, in this order:

- `atnf-psrcat`: the ATNF Pulsar Catalogue (Manchester et al. 2005, AJ 129, 1993; https://www.atnf.csiro.au/research/pulsar/psrcat), cross-id `atnf/psrcat/<J name>`. GPL v3 or later, so it is `open`;
- `mcgill-magnetars`: the McGill Online Magnetar Catalog (Olausen & Kaspi 2014), cross-id `mcgill/magnetar/<name>`. A candidate (a name marked `#`) is left out. A magnetar is the ATNF pulsar within 5′ whose period agrees within 1% at P, 2P or P/2 (a magnetar spins down by about that much in a decade), and then claims its J name;
- `fast-gpps`: the new pulsars of the FAST Galactic Plane Pulsar Snapshot survey (Han et al. 2021, RAA 21, 107), cross-id `gpps/number/<number>`, the survey's number (`gpps0867`), since the page gives a few J names to two pulsars; the J name is the pulsar's name. ATNF lists most of them, by J name, as `Jhhmm±ddmm_P`, or within 5′ with its period within 0.1% at a harmonic and its DM within the larger of 5% and 3 pc cm⁻³; such a pulsar claims ATNF's J name, so the ID that it minted before ATNF listed it stays.

A pulsar in the Large or Small Magellanic Cloud (ATNF `EXGAL:LMC`/`EXGAL:SMC`, McGill's association, and the ATNF pulsar of such a McGill magnetar) is no row: it waits for the galaxies.

A pulsar is the object of an earlier pass when one holds it, and that object keeps its ID and home: the SIMBAD object of its names (as below), and the Gaia DR3 id that SIMBAD gives that object; else, for a position error of at most 1″, what lies within 3σ of its position carried to J2017.5 by its timing proper motion: a SIMBAD row of a neutron-star type with no Gaia row (the pulsar under another SIMBAD object, RX J0720.4-3125 for PSR J0720-3125), else one Gaia star. Two candidates mean none. Any other pulsar has its home in table 7, also one that no distance places: placement decides what draws, as for a SIMBAD star. A query of SIMBAD resolves the J name and the B name (`PSR J0534+2200`, `PSR B0531+21`) of every ATNF pulsar. A pulsar takes the object of its J name, else of its B name. SIMBAD also gives the short form of a J name (`J0537-69`) to the pulsar of the full name (`J0537-6910`), and ATNF can list another pulsar under that short form. So of two pulsars with one object, the one whose J name has more declination digits keeps it; with equal digits, neither does.

The Metadata class is `magnetar` for a McGill magnetar or a certain ATNF `AXP` code (`AXP,NRAD`, not `NRAD,AXP(?)`), else `binary pulsar` for an ATNF pulsar with `PB`, `FB0` or `BINARY` (the pulsar and its companion, which no catalogue resolves), else `pulsar`. The name is McGill's, else `PSR` and the ATNF B name, else the J name, after SIMBAD's in the name order.

Each group has its source column, as in Point source, and takes its values from the first source in the order given that has any:

| Group | Columns | Sources |
|---|---|---|
| `timing` | `pulsar_name` (J name), `pulsar_b_name`, `ra`, `dec` (deg, ICRS at `epoch`, a Julian year), `ra_error` (on ra·cos dec), `dec_error` (mas), `pmra` (on ra·cos dec), `pmdec`, their errors (mas/yr) | ATNF, McGill, GPPS |
| `spin` | `period` (s), `period_derivative` (s/s), their errors, `age` (yr), `b_surface` (G), `edot` (erg/s) | ATNF, McGill, GPPS |
| `dispersion` | `dm`, `dm_error` (pc cm⁻³), `distance_ymw16` (pc) | ATNF, GPPS |
| `binary` | `binary_model`, `binary_period` (d), `projected_semi_major_axis` (light-seconds), `eccentricity`, `companion_mass` (median, M☉), `companion_type` | ATNF |
| `distance` | `distance`, `distance_lower`, `distance_upper` (pc), `distance_method`, `distance_catalogue`, `distance_reference` | McGill, ATNF, GPPS |
| `emission` | `type_atnf`, `radio`, `gamma_ray`, `x_ray`, `axp` | McGill, ATNF, GPPS |

An ATNF error counts in units of the last digit of its value, a sexagesimal one in units of its last written field (`+69:43 18` is 18′). The table holds `ra_error` and `dec_error` in mas, every other error in its value's units. `age`, `b_surface` and `edot` are ATNF's derived values for Ṗ > 0: P/2Ṗ, 3.2·10¹⁹ (PṖ)^½ and 4π²·10⁴⁵ Ṗ/P³; McGill gives its own. `period` and `period_derivative` come from `F0` and `F1` where ATNF gives no `P0`, `binary_period` from `FB0` where it gives no `PB`, and `eccentricity` from `EPS1` and `EPS2` where it gives no `ECC`. GPPS gives a beam position with no error, a period and a DM. `binary_model` and `companion_type` are ATNF's `BINARY` and `BINCOMP`. `type_atnf` is ATNF's type as published: codes (`AXP`, `HE`, `NRAD`, `RRAT`, `XINS`) between commas, each with an optional reference in brackets, `(?)` for an uncertain code. `radio` is false for ATNF's certain `NRAD`, true for every GPPS pulsar and for a McGill magnetar with pulsed radio (`R` in its bands). `gamma_ray` is true for a pulsar of the third Fermi LAT pulsar catalogue (Smith et al. 2023), by J name. `x_ray` is true for an `AXP` or `XINS` and for every McGill magnetar, `axp` for an `AXP` and every McGill magnetar.

`distance_ymw16` is ATNF's `DIST_DM`, from the YMW16 free-electron model; 25,000 pc is the model's edge, where it means "beyond". `distance` is where the pulsar is placed, with its 1σ bounds. `distance_method` is what it rests on, the first that holds:

1. `cluster`: a pulsar in a globular cluster (ATNF `GC:`, or a J name of Freire's list of cluster pulsars) takes the distance and error of the cluster of Baumgardt's catalogue whose centre is nearest, within its tidal radius; `distance_reference` names the cluster;
2. the measured distance with the smallest error: `parallax` (ATNF's `PX` or a parallax of Chatterjee's list at Cornell, with a parallax of 5σ, the inverse parallax with its 1σ bounds) or `independent` (ATNF's `DIST_A`, McGill's distance with its errors; a McGill distance marked `~` has no error). A distance with no error ranks last;
3. `bounds`: ATNF's `DIST_AMN` and `DIST_AMX`. They place the pulsar at their middle only when (max − min) / middle is at most 0.3; else `distance` is null and the bounds stay;
4. `ymw16`: `distance_ymw16`, below the edge.

`bounds` and `ymw16` are of low accuracy: a client grades them so. A pulsar with none of these has no `distance` and draws nowhere. GPPS gives no distance: a GPPS row's `distance_ymw16` is YMW16's for its beam position and DM (Yao, Manchester & Wang 2017, the model as pygedm builds it), which gives ATNF's `DIST_DM` for ATNF's position and DM.

### X-ray binary (table 8)

The X-ray binaries of Fortin et al.'s low-mass (2024, A&A 684, A124) and high-mass (2023, A&A 671, A149) catalogues, with what WATCHDOG (Tetarenko et al. 2016) and BlackCAT (Corral-Santana et al. 2016: the online catalogue, its current edition, then the paper's tables for each value that the online table lacks or gives as a limit, and the transients that only one of them lists) add to their black holes (`sources/xray_binaries.py`). A binary in both of Fortin's catalogues has the low-mass catalogue's row: a high-mass row is left out when a low-mass row shares its Gaia DR3 id, or a name or a position within 30″ (a shared name farther apart is a neighbour's). One with no position has no row. WATCHDOG and BlackCAT join a Fortin row by a name of their object, else by position: within 3σ of Fortin's position error, at least 4″ and at most 30″. A Galactic black hole that joins none has a row of its own catalogue: `watchdog`, with what BlackCAT adds when it lists it too, else `blackcat`. Its `kind` is null. One in the field of the LMC or the SMC, unless its distance puts it nearer (LMC X-1, LMC X-3), waits for the galaxies and has no row.

Gaia sees a binary when the Gaia DR3 counterpart that Fortin names is the one Gaia star of the ingest within 2″ of the catalogue position, with the star moved by its proper motion to the epoch of Gaia DR3: a catalogue can name a neighbour, or an id that Gaia DR3 lacks. Else SIMBAD sees it when a SIMBAD row of the ingest is the object of its `Main_ID` (SIMBAD's main identifier in Fortin's catalogues), or the one SIMBAD row within 1″ of the catalogue position; an object is one binary's. A binary that Gaia or SIMBAD sees is the point of that object, which keeps its ID: it has this row, a Point source row and, when it is resolved, a System row. Any other binary is a system of its own: the root of a System row at its catalogue position (`primary` null, `sources` its catalogue, Metadata class `X-ray binary`), with the catalogue distance as its `distance` (`distance_method` `system-catalogue`, `distance_sources` its catalogue), and no Point source row. A resolved one holds the donor and the compact object as held stars, as a point does. It keeps its ID by its catalogue id: its claim is `star-system`, with the catalogue as the release.

The compact object is a `star` when the newest paper of `constants/stars/compact_masses.py` finds a star in its place: the binary has none, and its point keeps the Metadata class of its other sources. Else it is a `black hole` when a catalogue (Fortin's type `BH`, a WATCHDOG class, a BlackCAT transient) or a paper says so. It is `confirmed` when a dynamical mass puts it over 3 M☉: WATCHDOG class A, BlackCAT's dynamical flag, or a paper of `constants/stars/compact_masses.py` whose mass, range or lower limit is over 3 M☉ from the donor's radial velocities. It is a `candidate` when nothing confirms it, or when a source disagrees: a paper's mass or range under 3 M☉, an older paper that finds a star in its place, Fortin's type `NS`, pulsations or type I bursts. A mass from the width of the Hα line confirms nothing. Fortin's `Status` says whether the binary is real, not its black hole. Else the compact object is a `neutron star` when it pulses (a spin period) or bursts, else a `compact object`: the catalogues do not know. A binary with a black hole or a neutron star is resolved: its point or its root holds the donor and the compact object (System, Held stars). Any other is unresolved, and its point's Metadata class is `X-ray binary`.

The catalogue distance (a point's Point source `distance`, step 3 of the placement, or a root's System `distance`) is the one with the smallest relative error among WATCHDOG's (not its assumed 5 ± 3 kpc), BlackCAT's (not a limit or an uncertain value) and Fortin's (not an assumed one). A Fortin distance with no error comes last, with null bounds. Fortin writes -1 or -99 for no error, and the high-mass catalogue 0: such an error is null throughout this table. Fortin's Gaia distances are Bailer-Jones et al.'s from the DR3 parallax, which the point's DR4 parallax supersedes.

| Column | Type | |
|---|---|---|
| `id` | id | |
| `kind` | dict | `low-mass` or `high-mass`: the Fortin catalogue that lists it; null for a black hole that only WATCHDOG or BlackCAT lists |
| `donor_class` | dict | the high-mass catalogue's class of the donor as published (`Be`, `sg`, `SFXT`, …) |
| `donor_spectral_type` | string | as published |
| `donor_mass` | float32 | solar masses |
| `orbital_period`, `orbital_period_error` | float64 | d. Fortin's low-mass catalogue gives hours and the high-mass one days |
| `orbital_period_assumed`, `donor_mass_assumed` | bool | true where Fortin's low-mass catalogue flags the value as assumed in the scope of a model (its flag 2), limits too |
| `eccentricity` | float32 | |
| `spin_period`, `spin_period_error` | float64 | the pulse period of a pulsing compact object (s) |
| `variability` | dict | `transient` or `persistent` (WATCHDOG); a BlackCAT binary is `transient` |
| `discovery_year` | int16 | WATCHDOG's, else BlackCAT's |
| `outbursts` | list | WATCHDOG's outbursts of 1996-2015: `label` (its code, as `1998` or `1993a`), `start` and `end` (MJD, null when its data do not cover them) |
| `peak_flux` | float32 | BlackCAT's 2-10 keV flux at the peak of the discovery outburst (erg s⁻¹ cm⁻²) |
| `compact_type` | dict | `black hole`, `neutron star`, `compact object` (the catalogues do not know) or `star` (the newest paper finds a star in its place) |
| `compact_status` | dict | `confirmed` or `candidate` for a black hole, else null |
| `compact_evidence` | list | what each source says: `source` (`fortin-lmxb`, `fortin-hmxb`, `watchdog`, `blackcat`, `literature`), `evidence` (`black hole`, `neutron star`, `pulsations`, `type I bursts`, `class A`, `class B`, `class C`, `dynamical`, and for a paper `confirms`, `disagrees`, `mass` (neither) or `not compact`), `reference` (a paper's key of `constants/stars/compact_masses.py`) |
| `compact_mass`, `compact_mass_lower`, `compact_mass_upper` | float32 | solar masses, with 1σ bounds; a range or a lower limit has no `compact_mass`. The held compact object of a range has its middle as `star.mass`, named in `star.assumed` (System, Held stars); a lower limit gives it no mass. From the latest paper that gives one (the mass of the star, where it finds a star; after such a paper with no mass, none), else Fortin's unless it is assumed |
| `compact_mass_source` | dict | `literature` or the Fortin catalogue |
| `compact_mass_reference` | string | the paper's key, or Fortin's reference code |
| `distance_catalogue` | dict | `watchdog`, `blackcat` or the Fortin catalogue: the catalogue of the catalogue distance |
| `gaia_association` | int8 | Fortin's flag of how the low-mass catalogue found the Gaia counterpart: 0 a secure position, 1 a Swift position, 2 a historical one |
| `inclination`, `inclination_lower`, `inclination_upper` | float32 | the inclination of the orbit (deg, 0 to 90), with 1σ bounds. A range has the two bounds and no `inclination`; a limit has one bound. A paper's (`constants/stars/compact_masses.py`, `INCLINATIONS`) comes first. Else WATCHDOG's (table 13) or BlackCAT's (table A4): the tighter one, in this order: a value with bounds, a range, a value alone, a limit, then the narrower. WATCHDOG's is first among equals |
| `inclination_source` | dict | `literature`, `watchdog` or `blackcat` |
| `inclination_reference` | string | the paper's key |
| `mean_luminosity`, `mean_luminosity_lower`, `mean_luminosity_upper` | float64 | WATCHDOG's bolometric luminosity, the mean over 1996-2015 with its outbursts (table 9, erg s⁻¹), with 1σ bounds |
| `outburst_mag`, `outburst_mag_error`, `outburst_band` | float32, float32, dict | BlackCAT's magnitude at the peak of an outburst (AB) and its band as published (`V`, `R`, `i'`, …). A limit or a magnitude that is not in the AB system is null |
| `quiescent_mag`, `quiescent_mag_error`, `quiescent_band` | float32, float32, dict | BlackCAT's magnitude in quiescence, as `outburst_mag` |
| `reddening`, `reddening_lower`, `reddening_upper` | float32 | BlackCAT's E(B−V) (mag). A range has the two bounds and no `reddening`; a limit has one bound. The paper's tables give it, the online catalogue does not |
| `disk_axis`, `disk_axis_error` | float32 | the position angle of the axis of the accretion disk (deg east of north, ICRS) with its 1σ error, from a paper of `constants/stars/disk_axes.py`: the end of the axis on the Sun's side of the plane of the sky. No catalogue gives it |
| `disk_axis_kind` | dict | what the paper measures: `orbit` (the axis of the orbit, MAXI J1820+070) or `jet` (the approaching jet, where a paper resolves it and says which side approaches). A jet whose angle changes, a fit of a precession model and an angle that only a later paper quotes are not entered |
| `disk_axis_references` | list | the papers' keys, the paper of the angle first |
| `x_ray_binary_source` | dict | `fortin-lmxb`, `fortin-hmxb`, `watchdog` or `blackcat` |

### White-dwarf fit (table 9)

The confirmed and candidate white dwarfs of the white-dwarf catalogues (`class_basis`). The table never mints: a row is for a star that the ingest stores, with its home in Point source, and bit 9 of the star's `mask` is set. A catalogue keys its stars by Gaia DR3 id (EDR3 ids are the same), and a row reaches its star by the `gaia/dr3` id that the star's DR4 row claims. A star that the ingest does not store has no row, and neither has a star that is neither confirmed nor a candidate. Of the 1,285,025 stars of the catalogues, 55,011 are confirmed and 305,083 are candidates. Each group has its source column, as in Point source, and all columns of a group are null when no source has a value.

The catalogues:

- `gentile-fusillo-2021`: the Gaia EDR3 white-dwarf catalogue of Gentile Fusillo et al. 2021 (MNRAS 508, 3877), 1,280,266 stars, most of them no white dwarf: `pwd` tells. Its fits, and the class by eye of its SDSS spectra: a star with several spectra takes the class of the one with the best S/N among those that classify it. A star of its reduced proper motion extension has a class and no fit.
- `obrien-2024`: the spectral types of the 40 pc sample (O'Brien et al. 2024, MNRAS 527, 8687, Table A1), each from a paper on the star.
- `desi-dr1-white-dwarfs`: the DESI DR1 white dwarfs (Swan et al. 2026), the class of each primary spectrum. A star that the catalogue designates by its Gaia DR2 id (`Gaia DR2 n`, 277 primary spectra) takes the nearest DR3 source of Gaia's `dr2_neighbourhood` table, and is left out without one.
- `vincent-2024`: the classes that Vincent et al. 2024 (A&A 682, A5) give from Gaia XP spectra by machine learning.

A class that classifies nothing (`Unreliable`, which the catalogue prints as `Unreli`, `UNKN`, `UNCLASS`, `JUNK`) is left out. The Montreal White Dwarf Database is no source: it states no source for each spectral type, and most of the types that it adds to these catalogues are those of Vincent et al. 2024.

| Column | Type | |
|---|---|---|
| `id` | id | |
| `pwd` | float32 | the probability of being a white dwarf, from where the star lies in Gaia's absolute magnitude and colour |
| `teff_h`, `teff_h_error` | float32 | Teff (K) of the fit of the Gaia G, BP and RP absolute fluxes, dereddened, with pure-H atmospheres, and its 1σ error |
| `logg_h`, `logg_h_error` | float32 | log g (log(cm/s²)) of that fit |
| `mass_h`, `mass_h_error` | float32 | the mass (M☉) of that fit, from the mass-radius relation |
| `teff_he`, `logg_he`, `mass_he` and their `_error` | float32 | the same with pure-He atmospheres |
| `fit_source` | dict | `gentile-fusillo-2021` |
| `spectral_class` | dict | the class as its catalogue prints it (`DA`, `DAH:`, `DA_MS`, `WD+MS`, `CV`, `STAR` …). A class from a spectrum comes first: `obrien-2024`, then `gentile-fusillo-2021`, then `desi-dr1-white-dwarfs`; then `vincent-2024` |
| `spectral_class_source` | dict | its catalogue |
| `class_basis` | dict | what makes the star a white dwarf: `confirmed`, a spectrum (the first `spectral_class` from a catalogue of spectra) of a white dwarf alone, or `candidate`, a `pwd` over 0.75 with no class from a spectrum (the selection that Gentile Fusillo et al. 2021 advise). Every row has one: a star whose spectrum shows no white dwarf (`STAR`, `QSO`, `GALAXY`, `EXGAL`) or a white dwarf with a companion (`_MS`, `+MS`, `CV`, where the Gaia point is the pair) has no row, whatever its `pwd`. The rules are in `constants/stars/white_dwarfs.py` |
| `class_basis_source` | dict | the catalogue of the spectrum for `confirmed`, `gentile-fusillo-2021` for `candidate` |

A confirmed white dwarf takes the Metadata class `white dwarf` from the catalogue of its spectrum, a candidate from `gentile-fusillo-2021`. The class gives a confirmed white dwarf the published family `white-dwarf`, and a candidate the estimated one (`families_estimated`), as a candidate object type does.

### Interior

The interior of a star, for each star whose interior is known from a paper or fitted to a grid of stellar models. The export builds the table itself from Point source, after it reads the registry. It has no table number, mints no ID and has no bit in `mask`, so a client looks up a star's row in the tile of its cell, as in any table, when it shows the star's interior. `distribution` is `site-only`: the grid, MIST v2.5 (Dotter et al. 2026, ApJS 283, 64; Choi et al. 2016, ApJ 823, 102), states no licence and asks for a citation.

| Column | Type | |
|--------|------|-|
| `id` | id | a live ID with its home in Point source |
| `tier` | int8 | 0: from a paper, in `curated`. 1 to 3: fitted to the grid (below) |
| `curated` | string | tier 0 only: JSON in the shape of a body's `interior` block ([objects.md](objects.md)): `structure`, `layers`, `centre_temperature_k`, `centre_density_g_cm3` and `centre_composition` where the paper gives them, `sources`. Null on a fitted row |
| `stage` | dict | the most likely stage of the fit: `main_sequence` (ZAMS to TAMS), `red_giant_branch` (TAMS to the tip, the subgiants too), `core_helium_burning`, `asymptotic_giant_branch` (to the first thermal pulse) |
| `feh` | float32 | the [Fe/H] that the fit used, dex: the star's metallicity, else 0 |
| `feh_source` | dict | the source of that metallicity, as the star's panel names it: `pastel-2020`, `apogee-dr17`, `xhip`, `gaia-dr4-gspspec`, `lamost-dr10` (spectra), `gaia-dr4-gspphot` (GSP-Phot [M/H] from the XP spectra, with a width of at least 0.25 dex; an OBA star takes it only where `phot_g_mean_mag` is under 16, with a width of at least 0.3 dex); `assumed-solar` where the star has none of these, with a width of 0.25 dex |
| `teff` | float32 | the Teff that the fit used, K, to the whole kelvin. A client draws the zones of the star up to this Teff and takes the star's own Teff only where the row has none. Null on a curated row: the outermost layer of its block has the paper's Teff (below) |
| `teff_source` | dict | the source of that Teff (below): `literature`, `literature-relation`, `gaia-dr4-gspphot`, `host-star`, `apogee-dr17`, `lamost-dr10`, `gaia-dr4-esphs`, `casagrande-2010`, `flower-1996`. Null on a curated row |
| `luminosity_source` | dict | the source of the luminosity that the fit used: `literature-relation`, `gaia-dr4-flame`, `gaia-dr4-flame-spec`, `radius`, `mass-gravity`, `bolometric-correction`. Null on a curated row |
| `mass`, `mass_lower`, `mass_upper` | float32 | the current mass, M☉ |
| `radius`, `radius_lower`, `radius_upper` | float32 | the radius of the fit, R☉. A client draws the interior at the star's own radius (Point source) and takes this one only where the star has none |
| `envelope_base_radius`, `_lower`, `_upper` | float32 | where the outer convective zone starts, as r/R. 0: convective throughout. Near 1: a thin surface zone, as in an A star. 1: no surface zone, as in a B star |
| `envelope_base_mass`, `_lower`, `_upper` | float32 | the mass coordinate m/M of that base |
| `convective_core_mass_lower`, `_upper` | float32 | M☉; 0 with no convective core. A fully convective star has its whole mass here |
| `helium_core_mass_lower`, `_upper` | float32 | M☉, the mass below which hydrogen is gone |
| `centre_temperature`, `_lower`, `_upper` | float32 | K; null on tier 3 |
| `centre_density`, `_lower`, `_upper` | float32 | g/cm³; null on tier 3 |
| `centre_x_lower`, `_upper`, `centre_y_lower`, `_upper` | float32 | the hydrogen and helium mass fractions at the centre; null on tier 3 |

The core masses and the centre abundances are ranges only. On the main sequence the age of a star from its Teff and luminosity is weak, and a value would hide that.

The values are rounded to what their ranges hold: `teff` to 1 K, masses (M☉), the r/R and m/M fractions and the centre abundances to 0.001, `feh` to 0.01 dex, the radius and the centre temperature and density to 3 significant digits. An envelope base above 0 never rounds to 0, which means convective throughout: it takes 0.001. The lowest base of a MIST point that is not fully convective is 0.0009 R (on the AGB at [Fe/H] +0.5; 0.004 R on the red giant branch, 0.26 R on the main sequence), so only a lower bound gets there.

A fitted row's tier says how far it holds. The rules count over Point source:

- 1: a single FGK or M dwarf (RUWE under 1.4 and `non_single_star` 0; the kind of the star's panel from its measured BP − RP and absolute G), its distance known to 10%, its metallicity from a spectrum;
- 2: a single star, or one with no RUWE (a Hipparcos or SIMBAD star, whose multiplicity is unknown), its distance known to 25%, its metallicity from a spectrum or from GSP-Phot;
- 3: every other star. Its metallicity is assumed solar where it has none from a spectrum or GSP-Phot, so it holds the radius, the zone radii and the masses only.

A Teff from B − V or a luminosity from a bolometric correction keeps a star out of tier 1. These two routes need the star's extinction, and where it is not known, the star is tier 3. GSP-Phot's Teff and FLAME's luminosity correct for extinction, so a star with these needs no extinction estimate. A star that renders at a suspect parallax (step 6 under [Milky Way render tree](#milky-way-render-tree-mw): Gaia astrometry that fails the DR4 cut) is tier 3, as its Gaia solution can be spurious.

The distance error is that of the distance that the star renders at (the steps under [Milky Way render tree](#milky-way-render-tree-mw)): the parallax error over the parallax (of the orbit solution where it gives the distance), half the bounds of the distance group over its distance, or `host_distance_error` over `host_distance`. A point that holds two or more stars (it has a System row) has no row: its light is that of two stars. Nor has a compact star (Radius, above), a young stellar object (a SPICY id, or a SIMBAD type `Y*O`, `Y*?`, `TT*`, `TT?`, `Ae*`, `Ae?`, `Or*`, `pr*`, `pr?`), a star with no colour or no absolute G, a star whose distance error is unknown or over 50%, a star with no Teff, no luminosity, or one outside the grid. Nor has a star whose Teff width is over 0.1 dex or whose luminosity width is over 0.4 dex: these inputs do not place it on the HR diagram. Fitted again at these widths, the naked-eye stars with narrow inputs move by more than 0.1 dex in mass for a quarter of them, and their median mass range doubles. Gaia's own widths stay below them (GSP-Phot's Teff 0.05 dex and FLAME's luminosity 0.19 dex at the 99.9th percentile in region 652). B − V gives an OBA star such widths, as B − V barely changes over the B types (Rigel: 0.47 dex).

The kind takes the measured colour only: Gaia BP − RP, else BP − RP from the Hipparcos V − I. A Teff gives no colour here, because the Teff choice depends on the kind. A star with neither colour has no kind. A compact star (Radius, above) has the kind `compact`.

The inputs. Gaia saturates on the brightest stars, so each input takes the first source that the star has with a width; a Teff or luminosity with no width counts as none:

- Teff: for a planet host, `host_teff` first (width 0): the catalogue derives its planets' insolation, equilibrium temperature and radius from that Teff, so the system stays consistent. A planet host is a row with a `host_teff`: the exoplanet catalogues give it only to the star that their planets orbit, and a point whose planets all moved to a held star has none (Systems). A point of two or more stars takes `host_teff` only. Every other star: `teff_literature` (width: its error; a value with no error counts as none), `teff_relation` (width: half its 68% interval), `teff_gspphot` (width: half its 16th to 84th percentile range); then, where they hold for the star's kind, APOGEE DR17 (FGK and M dwarfs, giants; its error), LAMOST DR10 (M dwarfs; its error), ESP-HS (OBA stars; 0.03 dex, from the 300 K to 2000 K that Fouesneau et al. 2023 find against the literature). Then B − V, Hipparcos `b_v` else SIMBAD B − V: Casagrande et al. 2010 (Table 4, with the fit's [Fe/H]) for an FGK dwarf with B − V 0.18 to 1.29, else Flower 1996 with the coefficients of Torres 2010 (Table 2, main-sequence stars, subgiants and giants) for an FGK dwarf, a giant or an OBA star with B − V −0.35 to 1.80. The widths are the published 73 K for Casagrande, and for Flower the rms of the relation within 100 pc: 0.012 dex against APOGEE for 163 giants, 0.043 dex against ESP-HS for 96 OBA stars; each is combined with the Hipparcos B − V error through the slope of the relation, one-sided at the ends of its colour range. An M dwarf takes no Teff from B − V.
- Luminosity: `luminosity_relation` (width: half its 68% interval), a paper's study of the star itself; `lum_flame`, `lum_flame_spec`; then L = R²(Teff/5772 K)⁴ from a measured radius, the first step of `radius` (Radius, above: `radius_literature`, else `angular_diameter` at the star's distance), with 4 times the Teff width; then the same from the radius R = √(GM/g) of `mass_literature` and `logg_literature`, with the nominal GM☉ and R☉ of IAU 2015 Resolution B3 and the log g error and half the log width of the mass bounds, none where one is missing (`mass-gravity`); then from V (Hipparcos `v_mag`, else SIMBAD V), the render distance and the BC_V of Flower 1996 at the Teff (Torres 2010, Table 1), with Mbol⊙ = 4.73, the value that Torres gives for this BC scale. Its width holds the distance error and the change of BC over the Teff width. An M dwarf takes no luminosity from a BC: Torres finds Flower's BCs wrong for M dwarfs. A compact star (the test above) has a kind of its own, `compact`, that no relation takes, so it takes no Teff, no luminosity and no metallicity that need a kind: these relations and surveys are for the main sequence and the giants. Nor does it take `teff_gspphot` or FLAME's luminosity, whose models are for these stars too. The fit has no row for it, and the star panel takes these values (Point source, "Surface values").
- Extinction, for the B − V Teff and the luminosity from V only: none within 100 pc or for a star with V ≤ 6 (the V of the star panel, `apparent_v`), where it is small; farther and fainter, GSP-Phot's `azero_gspphot` stands for A_V, with E(B − V) = A_V / 3.1. A star on one of these routes with none of these takes no extinction and is tier 3.

The fit. The grid is the MIST v2.5 EEP tracks with [α/Fe] = 0 and v/vcrit = 0.4, at 17 [Fe/H] from −4 to +0.5, from the ZAMS to the first thermal pulse. Three tracks are interpolated at equal EEP between each two grid masses. Where one of the two is fully convective and the other is not, the envelope base and the convective core come from the nearer of the two. MIST writes 0 in every `conv_env_*` column of a point with no outer convection zone, and on some EEPs its outer zone is a zone deep inside the star: a point whose outer zone has its top below 0.9 of the radius has no surface zone, and its envelope base is at 1 (r/R and m/M). Every model point has a prior weight: the Kroupa (2001) initial mass function times the time that the point stands for, up to 13.8 Gyr, with a sum of 1 over each [Fe/H]. For each [Fe/H] the export bins the points on a grid of log Teff (step 0.005) and log L (step 0.02) and keeps summed-area tables of the count, the weight, the weight times each quantity and its square, the weight of each stage, and the weight of the fully convective points. A star weighs the points by its own widths (half the published 16th to 84th percentile range of each input), with 0.0075 dex in log Teff and 0.03 dex in log L, the grid's resolution, added in quadrature. Over the HR diagram the weight is a stack of three boxes at 1, 2 and 3 widths on each side of the star, a step version of a Gaussian (the step of a band is the Gaussian at its middle). Over [Fe/H] it is a Gaussian sampled at every half width out to 3, each sample shared linearly between the two nearest grid [Fe/H]; a sample off the grid's [Fe/H] counts for nothing. The value is the weighted mean of the points, and the range is one weighted standard deviation on each side, so it holds the spread in age and stage and the input errors. The radius is the mean and standard deviation of log R. The envelope base can have two modes, 0 for the fully convective points and above 0 for the others: its posterior is the fully convective share at 0 plus a Gaussian with the mean and standard deviation of the other points. The value is 0 where that share is half or more, else the mean of the other points, and the range runs between the percentiles of this mixture at one standard deviation on each side (15.9 and 84.1). So the value is never a mean of the two modes. With no fully convective weight this is the mean and standard deviation. The stage is the one of most weight. A star with no model point within 3 of its widths (its [Fe/H] samples miss the grid, or its outer boxes hold no point) is outside the grid. The tables live in `space-map-cache/interiors/mist-v2-5-<hash>/`, where the hash is that of the 17 tarballs (their URLs, sizes and SHA-256) and the build parameters. The SHA-256 of a tarball is taken once and kept in `checksums.json` beside the directories, with the size and mtime that it holds for. So a download of the same bytes again keeps the tables. The export stops when the download is not exactly the manifest's 17 tarballs at the sizes that its record gives. It builds a missing directory beside its place and renames it into place when it is whole, so a directory never changes and two builds of other versions keep their own. A process that reads a directory holds a shared lock on its `.lease` file until it exits, and the export deletes the other `mist-v2-5-*` directories that no process holds.

A curated row comes from `constants/interior/stars.py`, keyed by the star's HIP number. Its star must have its home in Point source and must not be a point of two or more stars, a compact star or a young stellar object, as the frontend shows no interior for these: the export stops on such an entry. Its block is the one that a body's bundle carries, with these differences: only a core can have a `mass_fraction` (Procyon A, ν Eri), so there is no `composition` bar; a layer's `composition` is empty where the paper gives no abundances for it, and a layer has no `outer_radius_km` where the paper gives no top for it (the radiative zone of μ Ara, the convective core of β CMa). The abundances at the centre are in `centre_composition`, also those of a mixed convective core, whose own `composition` is then empty. It holds only the fractions that the paper gives: H, He and the rest by difference where it gives two of them, else one fraction alone (H of Sirius A, ν Eri and β CMa; He of μ Ara). The outermost layer has the paper's Teff as its `outer_temperature_k`, with `outer_temperature_range_k` where it has one. It is the model's Teff, or the observed Teff that the model fits where the paper gives no model Teff (α Cen A and B). A client takes it for the surface in place of the star's own Teff. The roles are `convective_zone`, `radiative_zone` and `convective_core`. A `convective_core` is the mixed core of a star of more than about 1.1 M☉. It is not the Sun's `core`, which is the region below 0.2 R☉ where fusion runs.

In sky region 652 (1,074,941 Point source rows, with α Cen A and B), the export writes 793,533 fitted rows (2,060 tier 1, 326,285 tier 2, 465,188 tier 3) and 2 curated ones, which take the place of their fits. 118,032 rows have no Teff and 137,939 no luminosity; 41 have inputs too wide; 13,539 are outside the grid by their HR place, 2 by their [Fe/H]; 11,855 have no tier, 1,813 of them points of two or more stars. The rows take about 40 B each in the tiles.

## Lookup of an ID

For a URL `/x/{id}/{name}` or a click:

1. Load `metadata.json` once.
2. Check the ID: a bare decimal with no leading zero, under 2^53, with a cell under 12,582,912 and a table whose number `metadata.json` lists. Anything else is a 404.
3. Take `cell = id % 2^24` and `table = floor(id / 2^24) % 32`. The home table is the one with that `number`.
4. Load the split tables of Metadata and of the home table once each, and find the leaf of the cell in each.
5. Fetch the two tiles in parallel. Check the token in each header against `metadata.json`; a mismatch shows the reload prompt.
6. Find the ID in the Metadata tile by binary search. No row: 404.
7. A row with an `alias_target`: go on with that ID (redirect to its URL). The target is live, so there is at most one redirect.
8. Find the ID in the home tile. For each other bit `n` set in `mask`, fetch the tile of the same cell from table `n` in parallel and find the ID there.

Most objects have rows only in their home table, so a lookup is one round trip after the split tables. The Interior table has no bit in `mask`: a client fetches its tile of the cell only when it shows the star's interior. A point of a star system also has a System row (bit 3 of its mask). A resolved system and a held star have their home in table 3 and no other row: their System row gives their place (`ra`, `dec`, `distance`), and a held star's values are in `star`. A galaxy has its home in table 4 and no other row: its Redshift row gives its place (`ra`, `dec`, `adopted_distance`). A star cluster has its home in table 5, a group of galaxies in table 6, and no other row. A pulsar with no star of another catalogue has its home in table 7 and no other row: its Pulsar timing row gives its place; a pulsar that is a star of another catalogue keeps that home and also has a Pulsar timing row (bit 7 of its mask). A star of a white-dwarf catalogue also has a White-dwarf fit row (bit 9). The ID of the Milky Way is `home_galaxy` in `metadata.json`.

## Milky Way render tree (`mw`)

An octree by visibility range for the objects of the Milky Way. It holds the stars of Point source with a distance, and the star clusters of Population with an adopted distance that no other galaxy holds (below). A point that holds several stars is one row, as before. A resolved star system has no Point source row, so it has no render row: its stars have theirs, and a star with no distance of its own can take its system's (step 3 below).

- **Frame.** Positions are in parsecs, in ICRS equatorial axes, with the origin at the solar system barycentre, at epoch J2017.5 (the Gaia DR4 epoch): x to RA 0° Dec 0°, y to RA 90° Dec 0°, z to Dec +90°. The client rotates them to its own frame.
- **Root.** A cube with `half_size` 262,144 pc (2^18) from the centre to each face. Its `centre` is 87,381.33203125 pc on each axis (`half_size` / 3 to the nearest 1/256 pc), not the barycentre. So the Sun is about a third of a node from each face of its node at every depth, because 1/3 is 0.0101… in binary. With the root at the barycentre, the Sun would be on a corner of 8 nodes at every depth, and all of them would load from the solar system. The root holds from −174,762.67 pc to +349,525.33 pc on each axis, and every node centre is exact in float64.
- **Children.** Child octant `k` of a node has bit 0 set when it is on the +x side of the centre, bit 1 the +y side, bit 2 the +z side. Its centre is the parent's centre ± half/2 on each axis, and its half size is half of the parent's.
- **Names.** The root is `r`. A child adds its digit `k` (0 to 7) to the name of its parent: `r`, `r0` … `r7`, `r00` … The node is at `mw/node/{name}.bin.gz` and its IDs at `mw/id/{name}.bin.gz`. There is no index: the client knows the root and reads the children from each header.
- **Selection.** A node keeps the `node_rows` (10,000) objects with the largest visibility range of the objects in its box that no ancestor keeps, and passes the rest to its children. Ties go by the order of the Point source table. A node at depth 21 would keep all its rows. So every object of a child has a range no larger than the smallest range of its parent.
- **Rows.** In order of visibility range, the largest first, then by ID.

| Column | Type | |
|--------|------|-|
| `x`, `y`, `z` | float32 | position relative to the node's centre (pc) |
| `range` | float32 | visibility range (pc) |
| `mag` | float32 | absolute magnitude, a multiple of 1/1024 mag: Gaia G for a star; for a star cluster, as below |
| `colour` | float32 | Gaia BP − RP (mag), a multiple of 1/1024 mag; NaN when unknown |
| `class` | uint8 | `1` star, `3` star cluster, from `classes` in `metadata.json` |
| `size` | float32 | the radius of a star cluster (pc): `radius_50`, else `radius_half_light`, else half the `diameter` at the adopted distance; NaN for a star and for a cluster with no radius |

- **Visibility range.** For a light source, the distance at which its apparent magnitude reaches `range_limit_mag` (6.5): `range = 10 pc · 10^((6.5 − mag) / 5)`. A client that draws objects down to another limit `m` multiplies every range, in the files and the headers, by `10^((m − 6.5) / 5)`.
- **Loading.** The client loads the root. It loads child `k` of a loaded node when the distance from the camera to the child's box is at most `child_range[k]` (scaled as above). It can drop a node when the camera is farther than that from its box.
- **IDs.** The ID file of a node has the same token and row count as the node file. A client loads it on the first click in the node; row `i` of both files is the same object.
- **Precision.** A float32 position relative to the centre is off by up to half · 2^-24: about 13 AU for a star in a node of half size 1,024 pc, 0.8 AU in a node of half size 64 pc. A client that goes near one star takes its position from the star's record, with the distance rule below.

Which stars are drawn, and where (`extrasolar.placement`; the ingest report counts the planet hosts by the same rule):

1. A star whose `distance_source` is `literature` is at `distance`: that value was chosen for the star from a paper. This holds for every star, flagged or not.
2. Else a star whose `distance_source` is `star-systems` is at `distance`, with `distance_method` `system-paper`, `system-parallax`, `system-flagged` or `system-estimate`: the shared distance of its star system. Parallax noise puts the stars of a system further apart in depth than they are on the sky, so the system outranks the star's own parallax, but not a paper. See "The shared distance of a system" below. Point source keeps the star's own `parallax`.
3. Else a star with `parallax / parallax_error > 5` that is not flagged is at `1000 / p`, unless its distance group is a more precise measured parallax: `distance_method` is `parallax`, `distance_source` is not `simbad-parallax`, and `(distance_upper − distance_lower) / (2 · distance)` is under `parallax_error / parallax`, or under half of it for Gaia astrometry. That star is at `distance` (step 4). The distance catalogues copy Gaia's parallax with its error rounded down, hence the margin. An X-ray binary's catalogue distance (`distance_source` an X-ray binary catalogue) is its own measurement, of any method: it wins when its error is under `parallax_error / parallax`, with no margin; one with no bounds never does. SIMBAD's parallax on a row with its own is Gaia DR2's, with errors too small. A distance from a prior (`geometric`), a cluster or a galaxy stays below the star's own parallax. A star is flagged when its `astrometry_source` is `gaia-dr4` and it fails the DR4 cut against spurious stars: its `unreliable_astrometry` is true or its `ruwe` is over 1.4. A null `ruwe` passes: DR4 gives none for NSS, crowded-field and two-parameter astrometry. A Hipparcos, SIMBAD or exoplanet catalogue parallax is never flagged, even when the row has the `unreliable_astrometry` and `ruwe` of a Gaia source.
4. Else a star with `distance` is at `distance`.
5. Else a planet host with a `host_distance` is at `host_distance`, along its RA and Dec, or at `1000 / parallax_nss` when it has a 5σ astrometric orbit solution.
6. A flagged star is drawn only when Hipparcos, SIMBAD or an exoplanet catalogue saw it (`hipparcos_photometry_source`, `simbad_photometry_source` or `host_star_source` not null), or by step 1. Its parallax is suspect, so steps 4 and 5 come first, also for a star that Hipparcos or SIMBAD saw. Else it is at `1000 / p` when `parallax` is 5σ.
7. A star with no distance from these steps has an ID and a record, but no render row. So has a star with no magnitude, unless it is a planet host, and a star that a planet record also is when the record is drawn as a planet (System, above).

In steps 3 and 6, `p` is `parallax_nss` of table 2 for a star with an astrometric orbit solution whose `parallax_nss` is over 5 times its error (see Binary orbit), else `parallax`. The single-star `parallax` and `parallax_error` still decide whether step 3 or 6 holds. The planet files say how each host is placed (`placement`).

Positions are at J2017.5: a row at another `epoch` (J1991.25 for Hipparcos, J2000.0 for SIMBAD) moves by its proper motion. A row without proper motion stays at its epoch. The absolute magnitude takes the distance `d` used: `mag = G − 5 log10(d / 10 pc)`, with no correction for extinction. G is the first of: `phot_g_mean_mag`; `simbad_g_mag`; the estimate of G from the Hipparcos V and B − V, else from Hp, that the ingest uses for matching (`g_estimate` of the Hipparcos source); the same estimate from `simbad_v_mag` and `simbad_b_mag − simbad_v_mag`; for a planet host, `host_g_mag`, else `host_v_mag` taken as G; `mag_literature` taken as G, in its own band. A planet host with no magnitude at all (most microlensing and pulsar hosts) takes absolute G 15.0, a placeholder that keeps it in the tree and draws it only near its system. The colour is `phot_bp_mean_mag − phot_rp_mean_mag`; for a star without Gaia colours, BP − RP from the Hipparcos V − I (Riello et al. 2021, Table C.2: −0.01612 + 1.274 x − 0.08143 x², x = V − I from −0.5 to 3.5); else BP − RP of a dwarf of the star's computed `teff` (Point source, "Surface values") by the dwarf sequence of Pecaut & Mamajek (2013, table version 2022.04.16, B9V to M8.5V, linear between rows, the nearest end outside them); else NaN. SIMBAD's B − V gives no colour: Riello et al. 2021 give no BP − RP from B − V.

A star cluster draws in `mw` when its Metadata `parent` is the Milky Way, or no galaxy (`export/extrasolar/population.py`). A cluster of another galaxy draws in `gx`, also a satellite's cluster inside the root of `mw` (M 54 in the Sagittarius dwarf). The row is at the cluster's `adopted_distance` along its `ra` and `dec`. Its absolute magnitude is `integrated_v_mag − 5 log10(d / 10 pc)`, else `integrated_g_mag − 5 log10(d / 10 pc)`, with no correction for extinction. A cluster with neither takes `a + b log10(size / pc)` by its Metadata `class` and its kind of size: −4.80 − 1.28 log10(size) for a globular cluster; −2.94 − 3.05 log10(size) for another cluster whose size is half its `diameter`; −1.08 − 0.27 log10(size) for the rest. These are least-squares fits over the clusters with a magnitude and a size: 295 globular clusters of the Milky Way and the Magellanic Clouds; the 337 clusters of the Clouds with a V and a `diameter`, the brightest of Bica's clusters, so the fit is too bright for the others; 9,807 others, the Milky Way's by their members' G and the Clouds' by V. The residual scatter is 2.9, 1.2 and 2.1 mag. A cluster with no V, no G and no radius takes absolute −5, a faint globular cluster. The radius is `radius_50`, else `radius_half_light`, else half the `diameter` at the adopted distance. The colour is NaN. A client fades the point of a cluster by its angular radius `size` / distance from the camera: whole under 0.1°, gone over 0.5°, where the member stars carry the light.

### The shared distance of a system

A system of two or more points takes a distance, from the root of its tree down. A point alone in its system keeps its own place.

- The members of the tree share. The tests of membership have already refuted a star that lies far from its primary, so a vote that still disagrees is a poor parallax of a real pair, and the mean outweighs it.
- A point votes with what steps 1 and 3 to 6 give it. A paper comes first: the most precise, where a node has two. Then a measured parallax: a star's own, with a 5σ `parallax_nss` in its place, or a distance group of `distance_method` `parallax` that step 3 prefers. Then a flagged 5σ parallax (step 3), which counts only when the node has no measured parallax. Then any other distance, which counts only when the node has neither: a distance from a prior or a group of stars, a `host_distance`.
- A node's own distance is the inverse-variance mean of the best votes below it, in parallax. A point counts once, however many stars it holds. A Gaia error counts as in the veto of the Star systems section. A Hipparcos parallax weighs by its own error. A distance with no error counts as ±100%.
- The root takes its own distance. Each member takes its parent's distance plus its own offset, shrunk by its error σ to `offset × cap² / (cap² + σ²)` and held within ±cap. The cap is the sky radius of the parent: the widest separation of a member from the parent's primary, at the parent's distance. So a member whose error is far above the cap stays near its parent, as most do, and a star that resolves its own depth keeps it: Proxima stays nearer than α Cen A and B. A close pair inside a wide system stays close. A node takes the same rule with the error of its own distance. A member with no distance of its own takes its parent's.
- A star with its own paper keeps that distance (step 1). The others take the system's.
- The root's System row says what the distance rests on, and so does the `distance_method` of each star that takes it. `system-paper` is a paper: `distance_paper` names the star of the most precise one. Else the rank of the votes that the mean weighs: `system-parallax` for measured parallaxes, `system-flagged` for flagged ones, `system-estimate` for the other distances. `distance_sources` lists the catalogue of each vote of that rank, as a `*_source` value: a star's own parallax is its `astrometry_source` (`gaia-dr4`, `hipparcos-2007`, `hipparcos-1997`, `simbad` or an exoplanet catalogue), a 5σ `parallax_nss` is `gaia-dr4-orbits`, a distance group is its `distance_source` (`literature` for a paper), and a `host_distance` is the `host_star_source` of the host.

## Galaxy render tree (`gx`)

The galaxies, and the star clusters of galaxies other than the Milky Way, in the octree of the Milky Way tree (`export/extrasolar/galaxy_tree.py`). The Milky Way's own clusters, and the clusters with no host galaxy, are in `mw`. Groups, clusters and superclusters of galaxies are no light sources, so they draw no point; their members do.

- **Frame.** Positions are comoving distances in megaparsecs, on the ICRS equatorial axes of `mw`, with the origin at the barycentre: the adopted distance (Redshift, Population) along the row's `ra` and `dec`.
- **Root.** `half_size` 8,192 Mpc (2^13), past the farthest DESI galaxies (about 4.5 Gpc comoving). Its `centre` is 2,730.66667175293 Mpc on each axis, `half_size` / 3 to the nearest 2^-16 Mpc, for the same reason as in `mw`. The keys resolve 21 levels, so the deepest node is about 8 kpc wide.
- **Children, names, selection, rows, loading, IDs.** As in `mw`, with `gx` in the paths: `gx/node/{name}.bin.gz` and `gx/id/{name}.bin.gz`. Ties go by the order of the rows in each region: Redshift, then Population.
- **Offsets.** `offsets` is `nearest-to-origin`: the `x`, `y`, `z` of a row start from the point of its node's box nearest the barycentre, not from the node's centre. On each axis that point is 0 clamped to [centre − half, centre + half], so it is the barycentre for a node that holds it. Few galaxies are near the Sun, so the Local Group is in the root and other shallow nodes, where an offset from the centre is thousands of Mpc.
- **Precision.** An offset is at most twice the row's distance from the barycentre on each axis, so a float32 place is off by at most √3 · 2^-23 (2 × 10^-7) of that distance at every depth: 0.01 pc for the LMC, 0.15 pc for M 31, 21 pc at 100 Mpc, 0.04″ seen from the Sun.

| Column | Type | |
|--------|------|-|
| `x`, `y`, `z` | float32 | position relative to the point of the node nearest the barycentre (Mpc) |
| `range` | float32 | visibility range (Mpc) |
| `mag` | float32 | absolute V, a multiple of 1/1024 mag, rest-frame for a galaxy (below); for a star cluster, as in `mw` |
| `colour` | float32 | rest-frame g − r (AB mag), a multiple of 1/1024 mag; NaN when unknown, drawn neutral |
| `class` | uint8 | `2` galaxy, `3` star cluster, from `classes` in `metadata.json` |
| `size` | float32 | the radius of a star cluster (Mpc), as in `mw`; for a galaxy its proper half-light radius (Mpc, below); NaN with none |

- **Magnitude.** `mag = V − 5 log10(d_L / 10 pc)`, with `d_L = (1 + z) · d` the luminosity distance of the adopted comoving distance `d`, `z` its cosmological redshift, and `V` rest-frame (`extrasolar/galaxies/appearance.py`). V is the brighter of two. From `g_mag` and `r_mag`, `V = g + 0.045 − 0.629 (g − r)`, with g and g − r K-corrected (0.03 mag rms over the 129 SEDs of Brown et al. 2014). From the first band `m` of the chain below, `V = W1 + 2.46 + 1.44 (g − r)` (robust rms 0.38 mag) with the rest g − r of the colour rule (below; the atlas median 0.615 for a galaxy with none), W1 K-corrected by the table of the same atlas. Over HECATE, V from g and r is 0.26 mag brighter in the median than V from W1, but survey photometry misses the light of large or faint extended galaxies (DESI galaxies of 2 to 5′ are 5.6 mag fainter from g and r at the 84th percentile). The chain: `w1_mag` that is not `w1_partial`; a measured `ks_mag` less the median Ks − W1 of the galaxy's broad morphological type in HECATE (E 0.31, S0 0.31, Sab 0.37, Sbc 0.43, Scd 0.55, Im 0.64, none 0.40 mag); the LVDB's `v_mag`, which is taken as V as it is, against a W1 that is not partial, else the measured Ks less its offset (E 2.30, S0 3.12, Sab 3.13, Sbc 2.97, Scd 2.42, Im 2.29, none 2.36 mag); an `ks_estimated` Ks less its offset; a `w1_partial` W1; else none: the galaxy takes absolute W1 −12, a faint dwarf, as V by its colour, so it draws only near. The LVDB's V wins over W1 and Ks when it gives the brighter magnitude: each fails on the faint side, W1 and Ks by the light of faint extended dwarfs that they miss (WLM by 5.8 mag), V by dust, extinction or a bad value (M 105 by 4.4 mag). The rest follow their scatter against W1: 0.28 mag for measured Ks, 0.94 for the LVG's Ks from B. Below z 0.2 the K-correction of g is that of Chilingarian, Melchior & Zolotukhin 2010; from z 0.3, and for W1 at every z, the tables of the atlas, which keep their z 1.5 row past it; between z 0.2 and 0.3 a linear mix of the two. The Milky Way's `w1_mag` is at the distance of its point, so the same rule gives its absolute V. A star cluster takes the magnitude of the `mw` rule, with `d_L` for `d`: so its `mag` is the same in both trees.
- **Visibility range.** `range = 10 pc · 10^((range_limit_mag − mag) / 5)`, in Mpc. `range_limit_mag` is 6.5, the naked-eye V of `mw`: every row is a V, so a star cluster has the same range in both trees. The formula leaves out the (1 + z) of the luminosity distance and K_V, from the barycentre or any camera. They dim a galaxy (K_V brightens one by 0.005 mag at most), so the range only makes a client load more rows than it draws. A client scales the ranges by its own limit, as in `mw`.
- **Colour.** The rest-frame g − r: the row's `g_mag − r_mag` less `K_g − K_r` (Chilingarian et al. 2010 below z 0.2; from z 0.3 the observed g − r of the Brown atlas inverted; a linear mix between; an observed g − r outside the atlas's at that z, or a rest g − r outside the atlas's −0.35 to 0.90, counts as none), else the g − r at z = 0 of its broad morphological type (Fukugita, Shimasaku & Ichikawa 1995, Table 3): E, dE, dSph and Sph 0.77; S0 0.68; Sa to Sab 0.66; Sb to Sbc 0.52; Sc to Sd 0.48; Sdm, Sm, Im, Ir, Irr and BCD 0.20. A transition dwarf (`Tr`), an HI cloud, a cluster and a galaxy with no type have NaN. A client reddens the colour again by the redshift between the galaxy and the camera.
- **Size.** A galaxy's proper half-light radius along its major axis: half its `diameter` over a factor of its `shape_source`, times `d / (1 + z)`. The factor is 1.84 for an isophotal D25 (`hecate`, and `ned-lvs`, whose diameters are mostly isophotal), the R25 / r_e of a pure exponential disc of central surface brightness 21.65 B mag/arcsec² (Freeman 1970); 2.66 for the Holmberg diameter of the LVG (26.5 mag/arcsec²); 1 for `lvdb` and `desi-dr1`, whose diameters are twice the half-light radius. A galaxy with no diameter, or of another source, has NaN.
- **What is left out.** A row with no adopted distance, and a row outside the root. The export report counts them.

### Shapes

The level-1 shape of each galaxy: a thick disc with a bulge, or a spheroid (`extrasolar/galaxies/structure.py`). A node with a galaxy that has a size has a shape file `gx/shape/{name}.bin.gz` (kind 7) with a row for each row of the node, in the same order. A star cluster, and a galaxy with no size, has a NaN `radius` and 0 in the rest.

| Column | Type | |
|--------|------|-|
| `radius` | float16 | half-light radius along the major axis (kpc, comoving): the row's `size` times 1 + z, so it spans its catalogue angle from the barycentre |
| `normal_u`, `normal_v` | int16 | octahedral unit vector, each over 32,767: a disc's normal on its near side (ICRS); an elliptical's major axis |
| `thickness` | uint8 | over 255: a disc's intrinsic h_z / h_R; an elliptical's axis ratio b/a on the sky |
| `bulge` | uint8 | over 255: the bulge's share of the light (B/T); the disc has the rest, a bar's and a nucleus's light too; 255 for an elliptical |
| `bulge_index` | uint8 | the bulge's Sérsic n, an elliptical's spheroid's: `2^(b / 32 − 3)` of the byte `b` (0.125 to 31.4, 2.2% a step) |
| `bulge_ratio` | uint8 | the bulge's half-light radius over the disc's scale length h, where h is the half-light radius `radius` over 1.6783: `2^(b / 32 − 6)` (0.0156 to 3.92). An elliptical's is 1.6783, its spheroid's half-light radius is `radius` |
| `type` | uint8 | broad type: 0 none, 1 E, 2 S0, 3 Sab, 4 Sbc, 5 Scd, 6 Im |
| `flags` | uint8 | bit 0 near side measured, 1 thickness measured, 2 B/T measured (`bulge` of the galaxy's own model), 3 orientation from the ID hash, 4 inclination from the axis ratio, 5 no type, 6 bulge shape measured (`bulge_index` and `bulge_ratio` both of the galaxy's own model) |

- **Octahedral.** `(u, v)` is a point of the square [−1, 1]². With `z = 1 − |u| − |v|`, where `z < 0` the point folds back: `u ← (1 − |v|) · sign(u)`, `v ← (1 − |u|) · sign(v)` from the original values. The vector is `(u, v, z)` normalized. A sign of 0 counts as +.
- **Orientation.** At position angle `PA` (east of north) and inclination `i` (0 face-on), with `l` the line of sight from the barycentre and `N`, `E` north and east on the sky, the major axis is `a = cos PA · N + sin PA · E`, the sky minor axis `b = −sin PA · N + cos PA · E`, and the normal `n = −cos i · l − s · sin i · b`, `s = ±1` the near side. `i` is the Redshift `inclination`, else that of the axis ratio for a disc of its thickness `q0`: `cos² i = (q² − q0²) / (1 − q0²)`, 90° under `q0` (Hubble 1926). No measure of the near side is in the registry yet, so bit 63 of the SplitMix64 hash of the ID picks `s`. A galaxy with neither inclination nor axis ratio takes `cos i` from bits 0 to 23 of the hash, and one with no position angle takes `PA` from bits 24 to 47; bit 3 flags either.
- **Thickness and bulge.** Relations by broad type, derived here from the catalogues. For the thickness and B/T each is a median with its 16th to 84th percentiles, and each galaxy draws its own from a split normal through the three, at the normal deviate of a hash byte (bits 48 to 55 for `h / z0`, drawn in log, and 56 to 62 for B/T). Thickness `h_z / h_R = z0 / (2h)`, from the r-band `h / z0` of the edge-on discs of Bizyaev et al. 2014 (table 4) by its own type: S0 and Sab 2.27 (SA, 1.80 to 3.15), Sbc 3.35 (SB, 2.32 to 4.97), Scd 3.72 (SC and SD, 2.39 to 5.68), Im 4.23 (IR, 3.03 to 6.10), none 3.45 (2.28 to 5.39). Bulge share, the 3.6 µm B/T of the decompositions of quality 5 of Salo et al. 2015 (table 7: the bulge's fraction of the total model flux, 0 in a model with no bulge) by the mean T of Buta et al. 2015: S0 0.23 (0 to 0.45), Sab 0.069 (0 to 0.21), Sbc 0.011 (0 to 0.11), Scd 0 (0 to 0.009), Im 0 (0 to 0), none 0 (0 to 0.10). Salo fits a bar or a nucleus as its own component, so their light is outside B/T. The bulge's Sérsic n and Re / h are the medians by type of the same fits with a bulge and a disc, of those whose n and Re a galaxy takes (below): none 1.39 and 0.163, S0 2.22 and 0.199, Sab 1.35 and 0.134, Sbc 1.26 and 0.114, Scd 0.96 and 0.186, Im 0.75 and 0.338; an elliptical is de Vaucouleurs, n = 4. Each model's roles come from its name (`Mod`): in 12 models a component label B contradicts the name, which holds no bulge.
- **A galaxy's own bulge.** A galaxy whose Redshift row has a `salo-2015` bulge takes values of its own model by the paper's quality flag. Quality 5: B/T, n and Re / h. Quality 4: B/T and n; Salo et al. find its multi-component parameters good and its disc scale lengths uncertain (near edge-on galaxies, degenerate discs), so Re / h, over the disc's h, is the type's. Quality 3: none. An n of 19 or more, or of 0.03 or less, is the end of a fit that failed (the paper shows a fit that did not converge at n = 20): the galaxy takes the type's n and Re / h. A bulge radius of 0 is no radius: the galaxy takes the type's Re / h. Bit 2 says B/T is the model's, bit 6 that n and Re / h both are. A model with no bulge gives B/T 0 and the type's n and Re / h. A model that is all bulge gives a disc type Re / h 1.6783, the galaxy's half-light radius. An elliptical keeps B/T 1, and takes the n of a model that is all bulge, as Salo fits ellipticals; a model of an elliptical with a disc gives it nothing. M 51 is B/T 0.128, n 0.995, Re / h 0.257.
- **Shape range.** A galaxy's shape range is the distance (Mpc) at which its half-light diameter spans `shape_pixel` (in `metadata.json`, rad): one pixel of a 1,080 px view 60° high. A node's is the largest of its galaxies', 0 with no shape file; its parent's header has it too. A loaded node's shape file loads when the camera is within the node's shape range of the node's box, times `shape_pixel` over the client's pixel. The shape ranges do not scale with the limit magnitude.

## Sky cultures (`skycultures`)

The constellations and asterisms of the sky cultures, with their lines and the star names of each culture. One file per culture, at `skycultures/{key}.json.gz`. `skycultures` in `metadata.json` lists them, and the `dataset` of each says where it comes from: `stellarium` (Stellarium desktop's sky cultures) or `bucur` (Doina Bucur's constellation-lines dataset). Stellarium's international star names, which a culture with `fallback_to_international_names` falls back to, are in `skycultures/common_star_names.json.gz`, a file with names and no figures.

All files share one directory, so a key names one culture:

- A Bucur culture with the key of a Stellarium culture, in any case, is left out: Stellarium's wins.
- A Bucur culture that is a copy of a Stellarium culture under another key is left out. A copy shares at least half of its line segments with the Stellarium culture (Jaccard: shared segments over all segments of the two), and the Stellarium culture has at least half of its figure names (English or native, in any case). A Bucur culture that adds figures of its own shares less and stays.

The export logs each culture that it leaves out, with the reason and the two shares. The matched cultures of the ingest keep them all. In the export of 2026-10-24, three Bucur cultures are copies: `anuta` of `anutan` (0.78 of the segments, 0.81 of the names), `iau` of `modern_iau` (0.98, 0.99) and `romania` of `romanian` (0.83, 0.66). Each of their figures has a figure of the same name in the Stellarium culture, and the segments they do not share join other stars within those figures. No other Bucur culture shares more than 0.38 of its segments with a Stellarium culture.

A file is gzip around one JSON object:

```json
{
  "token": "495f0eea0c17aae7",
  "dataset": "stellarium",
  "key": "modern",
  "name": "Modern",
  "members": [
    { "id": 24592883, "position": [6.517253887958679, -11.840880957963618, 1.517162498208393] },
    { "id": 26486783 },
    { "ref": "DSO:M44", "reason": "deep-sky", "designation": "M44", "position": [-111.1, 132.2, 61.6], "stand_in": "hunt-reffert-2024" },
    { "ra_hours": 19.43791, "dec": -23.807, "position": [18.5, -46.8, -22.2], "stand_in": "culture-stars" }
  ],
  "figures": [
    {
      "id": "CON modern Aql",
      "kind": "constellation",
      "names": [{ "native": "Aquila", "english": "Eagle" }],
      "lines": [[0, 1, 2], [1, 3]]
    }
  ],
  "names": [{ "member": 0, "names": [{ "native": "Altair", "english": "Altair" }] }]
}
```

- **`members`.** Each object that a figure or a star name points to, once, in order of first use. It is one of:
  - a star: `id` is its extrasolar ID, and `position` its position in parsecs, in the frame of the render tree (ICRS axes, origin at the barycentre, J2017.5), as float64. The position is the one that the tree build computes for the star, from the same code over the same rows, so a line ends on the rendered star: it is the float64 value that the node stores as the node's centre plus a float32 offset. A star that the tree does not draw has an `id` and no `position`: a star with no distance (no 5σ parallax and no `distance`), a flagged star that neither Hipparcos nor SIMBAD saw, or a star with no magnitude (see the render tree). A named Gaia source without a 5σ parallax (the weak `gaia-dr4` row of a SIMBAD star or a planet host) has an `id`, and the tree draws it when it has a `distance`.
  - an object with no ID: `ref` as the source writes it, `reason` (below), and `designation` for a deep-sky object or a planet. A line that passes through it keeps its index, so no line is cut; a client skips the segments to a member without a position.
  - a point of the sky that a Stellarium figure gives in place of a star: `ra_hours` and `dec` (degrees) as published.

  A deep-sky object and a point of the sky have a stand-in position until the registry holds an object for them: `position` as for a star, and `stand_in`, the source of its distance. A deep-sky object takes its direction from SIMBAD (the local export), else OpenNGC, and its distance from `baumgardt-globular-clusters`, `hunt-reffert-2024` (the median, of a row of `Type` o, g or d; a row's own `Name` goes before an alias that rows share) or `hecate`, the first that lists one of its SIMBAD identifiers. With no such distance, and for each point of the sky, `stand_in` is `culture-stars`: the distance is the median of the culture's stars, so that a figure of sky points keeps its shape from near the Sun and stays among the culture's stars from afar. A stand-in is no star: it is in no shard, in no page's stars, and has no ID. A `solar-system` member, `NAME Milky Way` (a band, no point) and `PK080-06.1` (not in the local catalogues) have no position.
- **`figures`.** `kind` is `constellation` or `asterism`. `names` lists the names of the figure, each with the fields that the source gives of `native` (in the culture's script), `english`, `pronounce`, `transliteration` and `IPA`. `lines` is a list of chains; each chain is a list of member indexes, joined in order. A Bucur figure can have `group`, member indexes of a star group with no lines, and `iau`, the IAU constellation that holds a figure whose stars are not known. In `modern`, `modern_iau`, `modern_st` and `modern_chinese`, each constellation has `iau`, its IAU abbreviation. `modern_journey_to_the_west` has the IDs of the 88, but draws figures of its own, so it has no `iau`.

  `slug` is the figure's segment in the URL of its page, `/g/culture-<key>/f/<slug>`, which a client builds from this file. It is the last word of the `id`, with no marks and with `-` for what a URL escapes, after `ast-` on an asterism: an asterism can share that word with a constellation. A source can repeat an ID, and two words can differ in their marks alone, so a later figure with the same slug takes `-2`, in the order of the source. In the export of 2026-10-31 that is `ast-BdQd-2` in `arabic_al-sufi`, `Zbn1-2` in `arabic_arabian_peninsula`, `Sara-2` in `indian`, `05A-2` in `japanese`, `H19-2` in `korean` and `019-2` in `pardhi`. A ray helper has no `slug`, and neither has a figure of a culture that the picker leaves out, unless it is the home of its `page` (`sky-quadrans-muralis` in `modern`): a figure with no `slug` has no page.

  `description` is the source's text on the figure, as the source writes it, on a culture whose licence lets the site show text (`text_allowed`, the rule of `culture_text` in [groups.md](groups.md)). Only Bucur's figures have one, and no catalogue of Stellarium's translates them. The culture's `credit` credits it.

  `page` is the key of the figure's group data ([groups.md](groups.md)), the article and the pictures of the constellation it is. It has no URL. The constellations of those four cultures have one by their Latin `native` name, and the figures of `dien` and `ruelle` by their Latin `english` name, with `(eq)` on the second chart of a constellation. A Chinese mansion, a nakshatra and a historical Western constellation have one by figure ID (`sky_figure_pages` in `constants/stars/constellations.py`). `iau` alone names no page: a Bucur figure can lie inside the constellation that it names.

  `labels` is the name of the figure by site language, in the languages that have one. A figure with an IAU page has the Wikidata name, and `en`. Another figure of a Stellarium culture has Stellarium's translation, found as Stellarium finds it: by the name's `english` and its `context` (msgid and msgctxt in the `stellarium-skycultures` catalogue, `zh_CN` for `zh`, `pt` and never `pt_BR` for `pt`). A value equal to the English or a native name is left out, and so is one in `WRONG_SENSE` (`skycultures/translations.py`). A culture flagged `no-derivatives`, `no-licence` or `tk-labels` has no translations: a translation is an adaptation of the culture's names. A figure with a page fills its gaps from the Wikidata label of the page, and keeps a value equal to a native name, as the page reads it. A client shows a native name in the reader's script first, then `labels`, then the English name.

  A Stellarium asterism with `ray_helper` is a line that helps find stars (a pointer), which Stellarium draws apart from the figures.
- **`names`.** The star names of the culture: `member` is a member index, and `names` lists its names with the same fields as a figure's.

| `reason` | |
|----------|-|
| `deep-sky` | a cluster, nebula or galaxy; the registry has no deep-sky objects yet |
| `solar-system` | the Sun, the Moon or a planet |
| `not-in-registry` | a HIP, Gaia DR3 or HD number with no live ID: not in Hipparcos 2007, or a Gaia DR3 source with no certain DR4 match, or a Gaia source with no 5σ parallax that SIMBAD's list of stars does not hold, or one that fails the DR4 cut (step 3 of the render tree) and that no other catalogue matches |
| `component` | a component letter other than A after a HIP number |
| `not-in-simbad` | SIMBAD has no object with this identifier |
| `no-star-number` | a SIMBAD star with no HIP, Gaia DR3 or HD number |
| `unknown-designation` | a designation of no known form |

The matching runs at ingest: the `extrasolar` target of `space-map-ingest` ends with it, and `--targets skycultures` runs it alone. A HIP number goes through the registry's `hip/2007` catalogue ids and a Gaia DR3 source_id through `gaia/dr3`. Bucur names stars by SIMBAD identifier; SIMBAD gives the star's HIP number, else its Gaia DR3 or HD number, else the HIP number of the star system that holds it.

A star's page reads the figures of the star from one small file, and no culture file. There are `star_shards` of them, at the pattern `star_figures` with `shard` = the star's ID modulo `star_shards`:

```json
{
  "token": "495f0eea0c17aae7",
  "stars": {
    "22821649": {
      "modern_iau": [{ "names": [{ "native": "Orion", "english": "Hunter" }], "labels": { "fr": "Orion" }, "slug": "Ori" }],
      "aztec": [{ "names": [{ "english": "The New fire" }] }]
    }
  }
}
```

Each star that a figure's lines or `group` use has its figures by culture key, in the culture's order, with `names` (`native`, `english` and `pronounce` only), and `labels` and `slug` as in a culture file. No ray helper is here. The shards hold all cultures: a client leaves out what it does not show, by `group` and `distribution` of the table. A star that is in no figure is in no shard. In the export of 2026-10-31, 3,824 stars are in 33,927 figure memberships, and a shard is 10 to 32 KB, 1.4 MB in all.

The token of `skycultures` covers all its files: SHA-256 over each file's path, a zero byte and the SHA-256 of its JSON with `token` set to 16 zeros (`"0000000000000000"`), as for the containers. Each file's `token` field holds the token; a client checks it as it checks a container header.

## Planets (`planets`)

The planets and the substellar companions up to 60 Jupiter masses that the NASA Exoplanet Archive, exoplanet.eu and the Open Exoplanet Catalogue (OEC) list as confirmed or controversial around a star. Candidates, retracted objects and free-floating objects are not in it. A planet's page is `/x/{host}/b/{n}`: `host` is the extrasolar ID of the star it orbits, and `n` its number within that host, from 1. A number is never given twice: a planet that every catalogue drops retires, and its number then is a 404. A number can become an alias of another planet: when two numbers turn out to be one planet, or when the planet's host changes, which gives the planet a number on its live host. A host changes when its ID merges into another ID, when a catalogue moves the planet, or when a paper in the cited table below moves it. The old page then redirects.

Where a catalogue puts a row on the wrong star, or lists one planet twice, a cited table corrects it (`constants/stars/planet_hosts.py`): the row takes the star of its paper and that star's ID, or joins the planet that the paper names. A row that takes a star loses the star columns of its catalogue row, also when they are right. An orbit value that the ingest computes then uses the mass of the new star, and is missing when that star has none. A star row with a wrong position, or with a name that resolves to no object, takes the key and position of its star.

The planets of one planetary system share one file, keyed by an ID (`system`). For a host in a star system (System, above), that is the root of its system, which can be a resolved system with an ID of table 3: α Cen's file holds the planets of Proxima and of α Cen B. For a single star, it is the host. For other hosts that a planet catalogue puts in one system, it is the first star in OEC's hierarchy that has planets, else the star without a component letter or with `A`, and the root of that star's system when the star is in a star system. So a planet around each star of a binary is in one file, and each orbits its own host. A planet around both stars of a binary (P-type) orbits the node that holds both: a point when Gaia sees one source for the pair (Kepler-16), else the resolved pair, whose ID is of table 3 (`/x/<pair>/b/<n>`). The resolved pair is not drawn as a star, and its planets are drawn at the place of one of its stars (System file, below). The hosts of one system can be in two regions of the sky, and their file is the same.

### Index

`planets/index.json.gz` is gzip around one JSON object:

```json
{
  "token": "3f0c…",
  "hosts": [
    { "id": 27424668, "system": 27424668, "planets": [1], "position": [-0.4732, -0.3644, -1.1576], "outer_orbit": 0.04848 },
    { "id": 564339647, "system": 27424668, "planets": [1], "position": […], "outer_orbit": null },
    { "id": 1234567890, "system": 1234567890, "planets": [1, 3], "position": null, "outer_orbit": 1.2 }
  ],
  "aliases": { "1234567890/2": [1234567890, 1], "987654321/1": [1234567890, 3] }
}
```

- `hosts`: every host with a planet, sorted by `id`. A key with no planets of its own is in its system file and not here.
- `system`: the key of the host's system file.
- `planets`: the live numbers of the host, ascending.
- `aliases`: every alias number, keyed `"{host}/{n}"`, with the live planet it leads to as `[host, n]`. The target can be on another host (the second example: host 987654321 merged into 1234567890). The target is always a planet that the index lists, so there is one redirect; an alias whose end is not served is left out (a 404). The host of an alias key can be missing from `hosts`: a merged ID has no live planets.
- `position`: in parsecs, in the frame of the render tree (ICRS axes, origin at the barycentre, J2017.5), the float64 position that the tree build computes for the host. The node stores it as its centre plus a float32 offset, so the drawn point is off by up to half · 2^-24 of the node. Null when the host has no distance (not drawn). A resolved star system has the position of one of its points (System file, below).
- `outer_orbit`: in AU, the largest semi-major axis of the host's planets; null when none has one.

To find a planet `/x/{host}/b/{n}`: load the index once; when `aliases` has `"{host}/{n}"`, redirect to `/x/{target host}/b/{target n}`; else find the host in `hosts` and check that `n` is in its `planets` (else a 404); load `planets/{system}.json.gz` and take the planet with that `host` and `number`.

### System file

`planets/{key}.json.gz`, with `key` the key ID of the system:

```json
{
  "token": "3f0c…",
  "system": 27424668,
  "hosts": [ { "id": 27424668, "name": "Proxima Centauri", "…": "…" }, { "id": 564339647, "…": "…" } ],
  "planets": [ { "host": 27424668, "number": 1, "name": "Proxima Cen b", "…": "…" }, { "host": 564339647, "number": 1, "…": "…" } ]
}
```

`hosts` has the key first, then the other hosts by ID. `planets` is sorted by host, then number. A float with no value is `null`. A host or a key that is a resolved star system or a held star has no point, so the render tree does not draw it as a star. Its record has its Metadata values, `ra` and `dec` from its System row at `epoch` 2017.5, and the `position` and `distance` of its primary point (a held star: of its point), else of the first of its member points that the render tree draws, in member order. A held star has the values of its `star`; every other field is null, `placement` too. Its planets are drawn about that place. With no such point, `position` and `distance` are null.

A host:

| Field | | |
|-------|-|-|
| `id` | number | extrasolar ID |
| `name`, `name_source` | string | the Metadata name and its source. It is the global name of the host's page (`export/names.py`) |
| `names` | object | the name of the host's page in each language where it differs from `name`, by language code: the Wikidata labels of a star with an object entry; else empty. A client shows `names[lang]`, else `name` |
| `class` | string | the Metadata class: `star`, `brown dwarf`, `white dwarf`, `pulsar`, or `binary star` and `multiple star` for a node of a star system |
| `cross_ids` | list | the Metadata cross-ids, each `{catalogue, release, catalogue_id}` |
| `planets` | list | its live numbers; empty for a key with no planets |
| `placement` | string | how its distance is known, by the steps of the render tree: `parallax` (its own, or a 5σ orbit parallax), the `distance_source` of its distance group (as `literature`, `hunt-reffert-2024` or `star-systems`), `catalogue distance`, `parallax flagged as spurious`, or null when the render tree does not draw it: it has no distance, or it is a resolved star system |
| `position` | [x, y, z] | as in the index (pc) |
| `distance` | number | pc, as the render tree has it: `1000 / parallax_nss` with a 5σ astrometric orbit solution, else `1000 / parallax` for `parallax` and `host_distance` for `catalogue distance` |
| `ra`, `dec`, `epoch` | number | the Point source astrometry: degrees, ICRS at `epoch` (Julian year) |
| `teff`, `teff_source` | number, string | K: the computed `teff` and `teff_source` of the host's Point source row ("Surface values"), a catalogue's Teff with its catalogue (`host_teff_source`): for a point of two or more stars, the catalogue's Teff only; a held star's `star.teff`; null for a resolved system |
| `radius`, `radius_source` | number, string | the star's Metadata `radius` and `radius_source`, by the same order (Radius, above); for a point that holds several stars and keeps its planets and stands for a held star, its `host_radius` (no neutron-star rule: such a point has no families); null for a resolved star system |
| `mass`, `mass_source` | number, string | solar masses, `host_mass` (`host_mass_source`); a held star's `star.mass` |
| `metallicity`, `metallicity_source` | number, string | dex, `host_metallicity` (`host_metallicity_source`); a held star's `star.metallicity` |
| `age`, `age_source` | number, string | Gyr, `host_age` (`host_age_source`); a held star's `star.age` |
| `spectral_type` | string | `host_spectral_type`; a held star's `star.spectral_type` |
| `bp_rp` | number | Gaia BP − RP, when Gaia measured both |
| `catalogue`, `catalogue_name` | string | `host_star_source`, the catalogue of the star's name and distance, and its name there (`host_name`) |

A planet:

| Field | | |
|-------|-|-|
| `host`, `number` | number | its page `/x/{host}/b/{number}` |
| `object` | bool | true when the site's object bundles hold an entry `x-{host}-b-{number}` for the planet ([objects.md](objects.md)): when it has a `wikidata/qid` id |
| `name` | string | the global name of the planet's page (`export/names.py`), with an object entry or without one: the IAU name (`iau-nameexoworlds`); else the catalogue name (`designation`) of a `controversial` planet, whose letter nobody agrees on, and of each planet whose `letter` another planet of its host has, counting every planet of the host, as a page name points to one page; else the global name of its host's page and its letter (`Proxima Centauri b` for `Proxima Cen b`). A planet with no letter keeps its catalogue name. `designation` keeps the catalogue name |
| `name_source` | string | the source of the planets table name: `iau-nameexoworlds`, else the catalogue of the designation |
| `names` | object | the name of the planet's page in each language where it differs from `name`, by language code: the host's name in that language and the letter. An IAU name or a catalogue name has none. A client shows `names[lang]`, else `name` |
| `designation` | string | the archive's name, else exoplanet.eu's, else OEC's |
| `letter` | string | `b`, `c`, … or null. A letter of a star goes to its first planet, by the source order of the catalogues. Another planet with that letter takes another letter of its catalogue rows if one is free, else null. exoplanet.eu's capitals (`GJ 1001 B`) are no letters. A row with a host from a paper has none |
| `aliases` | list | the IAU name and every catalogue name of the planet; for a `controversial` planet also its host's name and its letter |
| `cross_ids` | list | `{catalogue, release, catalogue_id}`: the archive's `objectid`, exoplanet.eu's name, OEC's first name, `iau/nameexoworlds/<name>`, and `wikidata/qid/<QID>`. Each ingest links the Wikidata items with an article in one of the site's languages again: an item names a planet by its NASA archive name (P5667), which is the planet's designation, or by its exoplanet.eu page (P5653). An item whose ids name two planets names none, and of the items that name one planet, the item with the most articles keeps it, then the lowest QID |
| `class` | string | after the IAU: `planet` (under 13 MJ, mass ratio to its star under 2/(25+√621) ≈ 0.04), `brown dwarf` (13 MJ or more), `sub-brown dwarf` (under 13 MJ with a larger mass ratio) |
| `class_basis` | string | `true mass`, `minimum mass`, `estimated mass`, `no mass` |
| `mass_ratio` | number | planet over central object, null without a star mass |
| `status` | string | `confirmed` or `controversial` |
| `elements` | object | the orbit in the scene's frame (below), or null when the planet has no semi-major axis: the client draws it as a fixed dot |
| `values` | object | every other value of the planets table that the planet has (below) |
| `sources` | object | the source of each group: `status`, `discovery`, `orbit`, `sky`, `mass`, `radius`, `physical`, `atmosphere`, `stellar`, `binary` → `nasa-exoplanet-archive`, `exoplanet-eu`, `open-exoplanet-catalogue`, or `gaia-dr4` for `sky` |
| `assumed` | list | the values that are defaults, not published: `eccentricity` (0, also an exact 0 with no error), `omega` (90°), `inclination` (a transiting planet of the same host, else 90°), `node` (one angle per system, from a hash of the ID of its key), `periastron_time` (J2000.0: the position on the orbit is unknown) |
| `estimated` | list | values that a catalogue estimates (the archive's "Calculated Value", a mass–radius relation, exoplanet.eu's "Theoretical") |
| `computed` | list | `period` or `semi_major_axis` from Kepler's third law, or `semi_major_axis` from an angular separation and the distance; `tidally_locked` when that field is not null |
| `limits` | list | `<name><` for an upper limit, `<name>>` for a lower limit |
| `families` | list | the published families of the planet, as slugs in the order of `families` of `planets` in `metadata.json`, with their parents (Families, below); empty when none |
| `families_estimated` | list | the families that need an estimate and are not in `families` |
| `tidally_locked` | bool | true when the planet is tidally locked to its host (Tidal lock, below); null when `semi_major_axis`, `mass`, `radius` or a star mass is missing, or `eccentricity` is outside [0, 1) |
| `tiers`, `texture`, `alternates`, `clouds`, `night`, `glow`, `specular`, `displacement` | | only for a planet with a map: the keys of a body of `systems/{bary}.json` in the main export ([systems.md](systems.md), [textures.md](textures.md)), from the texture bundles `textures/x-{host}-b-{number}*` there. Each block of an artist's impression has `artist_impression: true` |

### Tidal lock

`tidally_locked` compares the despinning time of Gladman et al. 1996 (Icarus 122, 166) with the age of the host, and the spin of a despun planet with its orbit:

    t_lock = ω a⁶ I Q / (3 G M*² k₂ R⁵),  I = 0.4 m R²

with ω = 2π / 12 h, the planet's `semi_major_axis` a, `mass` m and `radius` R, and the star mass M* of the planet's fit (`star_mass`), else the host's `mass`. A planet under 1.6 R⊕ is rocky (Q = 100, k₂ = 0.3), else it has an envelope (Q = 10⁵, k₂ = 0.5). It is despun when t_lock is shorter than the host's `age`, else than 1 Gyr. A despun planet spins pseudo-synchronously, at Ω_ps / n = (1 + 15/2 e² + 45/8 e⁴ + 5/16 e⁶) / ((1 + 3e² + 3/8 e⁴)(1 − e²)^{3/2}) times its mean motion (Hut 1981, A&A 99, 126, eq. 42), with e its `eccentricity`. It is locked when Ω_ps / n is within 5% of 1, about e < 0.09. An assumed eccentricity is 0. Estimated values count. The constants are in `export/extrasolar/tidal_lock.py`. The renderer may turn a locked planet so that longitude 0 faces its star; an unlocked one has no defined rotation.

`values` has the columns of the planets table with a value, by these names and units: `discovery_method`, `discovery_year`, `discovery_facility`; `period` (d), `semi_major_axis` (AU), `eccentricity`, `inclination` (deg), `omega` (deg), `periastron_time` and `transit_time` (JD, as published, mostly BJD), `time_system` (the archive's system of the transit time: `BJD`, `BJD-TDB`, `HJD`, `JD`, …); `node` (deg), `node_inclination` (deg) and `node_solution` (Gaia's `nss_solution_type`); `mass` (Jupiter masses), `mass_kind` (`true`, `minimum`, `estimate`); `radius` (Jupiter radii); `equilibrium_temperature` (K), `insolation` (Earth's), `density` (g/cm³); `molecules` (a list); `star_mass` (solar), `star_radius` (solar), `star_teff` (K), `star_metallicity` (dex), the star of the fits; `binary_type` (`S-type` or `P-type`); `transits` (the archive's `tran_flag`: true when the planet transits its star, false when it does not; the other catalogues give no such flag). A measured value `x` can have `x_error_upper` and `x_error_lower`, both positive. The defaults of `assumed` are in `values` too. `eccentricity` is as published, also when it is outside [0, 1).

### Families

The export tags each planet with the planet families of `constants/planets/families.py`, from the planet's `values`, its flags and its host's `class`. A family adds its parents (a hot Jupiter is also `gas-giant` and `giant-planet`). There is no root family: the families without a parent are below the Planets category page (`cat-planets`, groups.md). A family is in one list only: `families` when the values that its rule reads are measured, else `families_estimated` when the rule needs an estimate. Only the class `planet` gets families: a brown dwarf or a sub-brown dwarf has empty lists.

The rules, in Earth masses (M⊕) and radii (R⊕), with 1 MJ = 317.828 M⊕ and 1 RJ = 11.209 R⊕:

| Family | Parent | Rule |
|---|---|---|
| `terrestrial-planet` | — | R ≤ 1.5 R⊕; when the radius does not decide, M < 2 M⊕ |
| `sub-earth` | `terrestrial-planet` | M < 1 M⊕ and R < 1 R⊕ |
| `mega-earth` | `terrestrial-planet` | M ≥ 10 M⊕, 2.1 ≤ R ≤ 5 R⊕, density above Earth's (5.51 g/cm³) |
| `super-earth` | — | 1.9 ≤ M ≤ 10 M⊕ and 1.25 ≤ R < 2 R⊕ |
| `mini-neptune` | — | 2 ≤ R < 3.88 R⊕ (Neptune's radius) |
| `super-puff` | — | M < 10 M⊕ and R > 3.88 R⊕ |
| `giant-planet` | — | M ≥ 10 M⊕ and R ≥ 3.88 R⊕ |
| `ice-giant` | `giant-planet` | giant planet, more than half (to 99 %) of its mass heavier than helium; no catalogue gives this, so only the Solar System planets have it |
| `super-neptune` | `giant-planet` | 20 ≤ M ≤ 100 M⊕ and 4 ≤ R ≤ 8 R⊕ |
| `hot-neptune` | `giant-planet` | 10 M⊕ ≤ M < 0.25 MJ, 3.88 ≤ R < 8 R⊕, period under 10 days |
| `gas-giant` | `giant-planet` | M ≥ 0.25 MJ and R ≥ 8 R⊕ |
| `super-jupiter` | `gas-giant` | gas giant, M > 2 MJ |
| `hot-jupiter` | `gas-giant` | gas giant, period under 10 days |
| `warm-jupiter` | `gas-giant` | gas giant, period 10 to 200 days |
| `cold-jupiter` | `gas-giant` | gas giant, semi-major axis above 1 AU |
| `jupiter-analogue` | `cold-jupiter` | gas giant, M ≥ 0.3 MJ, semi-major axis 3 to 12 AU |
| `eccentric-jupiter` | `gas-giant` | gas giant, eccentricity 0.1 or more |
| `puffy-planet` | `gas-giant` | gas giant, density at most Saturn's (0.687 g/cm³) |
| `ultra-short-period-planet` | — | period under 1 day |
| `circumbinary-planet` | — | `binary_type` `P-type` |
| `pulsar-planet` | — | the host's `class` is `pulsar` |
| `goldilocks-planet` | — | `insolation` in the conservative habitable zone of Kopparapu et al. 2014 for the star's Teff (2,600 to 7,200 K) |

The evidence:

- A value is measured when it is not in `estimated` or `assumed`. A computed period or semi-major axis is measured. An assumed value is never used: an assumed eccentricity makes no eccentric Jupiter.
- A limit `x<` puts the value between 0 and x, and `x>` above x. A limit decides a rule only when it puts the value wholly inside or outside the range. Else the other value of the rule can still decide.
- A minimum mass (`mass_kind` `minimum`) is a lower bound. It passes "M ≥ X" as published. For "M < X" it stands in for the mass, and the family is estimated. An upper limit on a minimum mass gives no bound.
- An estimated mass or radius is used only when neither the mass nor the radius is measured, and the family is then estimated. So a measured value stops the estimate of the other, in every rule.
- A rule on mass and radius is published when each of the two that decides it is in range.
- A density is the measured `density`, else one from a measured mass and radius. It never comes from an estimate, so an estimated radius makes no puffy planet.
- A rule of several parts is published when all parts are published, and estimated when one part is estimated and no part fails.
- The Teff and the star's radius of `goldilocks-planet` are the host's `teff` and `radius`, so every planet of a host takes the same star, and a planet host's values are the catalogue's where the catalogue gives them. A resolved system has no Teff, so its planets have no verdict. With no catalogue insolation, the insolation comes from the star's radius, the Teff and `semi_major_axis`, and the family is estimated.

### Elements

`elements` is the orbit of the planet around its host on the ecliptic and mean equinox of J2000, the frame of the scene, with the obliquity 23.4392911° (`elements_frame` in `metadata.json`):

| Field | |
|-------|-|
| `a` | semi-major axis (AU) |
| `e` | eccentricity |
| `i` | inclination to the ecliptic (deg) |
| `om` | longitude of the ascending node on the ecliptic (deg) |
| `w` | argument of periastron (deg) |
| `ma` | mean anomaly at `epoch` (deg) |
| `n` | mean motion, 360 / period (deg/day); 0 when the period is unknown, and the planet then stays at its place at `epoch` |
| `epoch` | JD TDB |
| `phase` | what fixes `ma`: `transit`, `periastron`, or `assumed` when the position on the orbit is unknown |
| `replaced` | present only when an element is not as published: `["eccentricity"]` when the published eccentricity is outside [0, 1), and the orbit is drawn with `e` 0 |

These are the fields of the frontend's `OrbitalElements` (`orbitalElementsToPositionJD`), relative to the host. The conversion from the catalogues:

- **The plane of the sky.** The catalogues give `inclination` i to the plane of the sky, `node` Ω as a position angle from north through east, and `omega` ω. The axes are north, east, and the line of sight away from us: the ascending node is where the body moves away from us, and an orbit with i < 90° turns from north to east. The export turns this plane at the host's direction (its `position`, else its RA and Dec) into the ecliptic, once per planet.
- **ω is the star's.** Most radial-velocity and transit fits give the argument of periastron of the star; the planet's is ω + 180°, with the same Ω and i. The elements use ω + 180°, except for a planet found by imaging (`discovery_method` `Imaging`), whose ω is fitted to the planet's own positions and is taken as is. ω and Ω are reduced to [0°, 360°).
- **Inclination.** `inclination`, but when it is assumed and the sky solution has one (`node_inclination`, from Gaia or OEC), that one.
- **Node.** `node`: Gaia's photocentre orbit (in [0°, 180°), as astrometry gives it) when its period matches the planet's within 5%, else OEC's, else the assumed angle of the system.
- **Phase.** With a `transit_time`, `epoch` is that time and `ma` is the mean anomaly of the inferior conjunction, where the planet is nearest us (ω + ν = 270° for the planet's ω): for a transiting planet the planet is in front of its star at `epoch`. Else `epoch` is the `periastron_time` and `ma` is 0. A planet with neither has the assumed periastron at J2000.0, and `phase` is `assumed`. Times are as observed from the solar system, so light time is not removed; the time systems of the catalogues differ by minutes and all are taken as JD TDB.

### Token and checks

The token of `planets` covers the index and every system file, as for the sky cultures: SHA-256 over each file's path, a zero byte and the SHA-256 of its JSON with `token` set to 16 zeros. Each file's `token` field holds it, and a client fetches each file with `?v={token}`. A file whose token is not the one in `metadata.json` comes from another export: the client shows the reload prompt.

The export refuses to publish when a planet number is given twice, when a host is in two systems, when a host or a system key is not a live ID, has no Metadata row, or has neither a Point source nor a System row, when the file of a host in a star system, or a file keyed by a star in one, is not keyed by the root of that system, or when a planet or alias that the served index lists is gone and the registry's Planets part does not say it retired or became an alias, and its host is still live.

### Sitemap

The site's sitemap lists the page of every planet and of every planet host that this export serves, from the planet index and the system files: see [sitemap.md](sitemap.md). An alias number has no page in it.

## Systems index (`systems`)

`systems/index.json.gz` lists each root of a star system that holds a held star, a drawn orbit or a planet host: the systems that a page draws up close. Search makes no document from it: a root or held star is in search only when its object entry has a Wikipedia extract, as a star's is, and that document then takes the facts of the index. A client can read it to list these systems.

```json
{
  "token": "9a41…",
  "systems": [
    {
      "id": 20657986,
      "name": "Kepler-16",
      "class": "binary star",
      "stars": 2,
      "held": [{ "id": 54212418, "name": "Kepler-16 A" }, { "id": 591083330, "name": "Kepler-16 B" }]
    }
  ]
}
```

- `systems`: sorted by `id`, the root's ID. `name` and `class` are its Metadata `name` (null when it has none) and `class`; `stars` is its System `stars`.
- `held`: the held stars of the system that have a name, sorted by ID.

The token of `systems` is the SHA-256 of the file's path, a zero byte and the SHA-256 of its JSON with `token` set to 16 zeros, as for the planets.

## `metadata.json`

```json
{
  "format": 1,
  "exported": "2026-10-23T08:45:48+00:00",
  "registry": { "ingest": 2, "host": "tycho" },
  "tables": {
    "metadata": {
      "number": null,
      "token": "fff783096c2f5daf",
      "split": "metadata/split.bin.gz",
      "tile": "metadata/{level}/{pixel}.bin.gz",
      "max_rows": 7500,
      "rows": 180949689,
      "tiles": 52206,
      "columns": [{ "name": "id", "type": "id" }, { "name": "name", "type": "string" }, "…"],
      "distribution": "non-commercial"
    },
    "point-source": { "number": 1, "…": "…" },
    "redshift": { "number": 4, "…": "…", "distribution": "non-commercial" },
    "population": { "number": 5, "…": "…", "distribution": "non-commercial" },
    "galaxy-group": { "number": 6, "…": "…", "distribution": "open" }
  },
  "trees": {
    "mw": {
      "token": "dba0e081a896895f",
      "root": "mw/node/r.bin.gz",
      "node": "mw/node/{name}.bin.gz",
      "ids": "mw/id/{name}.bin.gz",
      "centre": [87381.33203125, 87381.33203125, 87381.33203125],
      "half_size": 262144,
      "offsets": "centre",
      "node_rows": 10000,
      "range_limit_mag": 6.5,
      "units": "pc",
      "frame": "ICRS equatorial axes, origin at the solar system barycentre, epoch J2017.5",
      "classes": { "star": 1, "star_cluster": 3 },
      "nodes": 61487,
      "depth": 14,
      "rows": 180923672,
      "columns": [{ "name": "x", "type": "float32" }, "…"],
      "id_columns": [{ "name": "id", "type": "id" }],
      "distribution": "non-commercial"
    },
    "gx": {
      "token": "…",
      "root": "gx/node/r.bin.gz",
      "node": "gx/node/{name}.bin.gz",
      "ids": "gx/id/{name}.bin.gz",
      "shape": "gx/shape/{name}.bin.gz",
      "shape_columns": [{ "name": "radius", "type": "float16" }, "…"],
      "shape_pixel": 0.0009696273622190719,
      "centre": [2730.6666717529297, 2730.6666717529297, 2730.6666717529297],
      "half_size": 8192,
      "offsets": "nearest-to-origin",
      "node_rows": 10000,
      "range_limit_mag": 6.5,
      "units": "Mpc",
      "frame": "ICRS equatorial axes, origin at the solar system barycentre, comoving",
      "classes": { "galaxy": 2, "star_cluster": 3 },
      "…": "…",
      "distribution": "non-commercial"
    }
  },
  "families": [
    { "slug": "a-type-main-sequence", "wikidata": ["Q471805"], "parents": ["main-sequence"], "published": 5469, "estimated": 919817 },
    "…"
  ],
  "objects": {
    "star": { "count": 180980312, "size_bytes": 54754808312, "sources": { "gaia-dr4": 180973358, "…": "…" } },
    "star_system": { "count": 1288914, "size_bytes": 40118020, "sources": { "star-systems": 1288914 } },
    "planet": { "count": 7581, "size_bytes": 7136718, "sources": { "nasa-exoplanet-archive": 6444, "…": "…" } },
    "galaxy": { "count": 1, "sources": { "literature": 1 }, "…": "…" }
  },
  "home_galaxy": 74489380,
  "skycultures": {
    "token": "495f0eea0c17aae7",
    "file": "skycultures/{key}.json.gz",
    "star_figures": "skycultures/stars/{shard}.json.gz",
    "star_shards": 64,
    "international_names": "skycultures/common_star_names.json.gz",
    "international_names_distribution": "non-commercial",
    "units": "pc",
    "frame": "ICRS equatorial axes, origin at the solar system barycentre, epoch J2017.5",
    "commits": { "stellarium": "0d956aacee305c29a92498860bc394ed21e0e731", "bucur": "711e06943f342e9340807885016b4ea14e2fe45e" },
    "cultures": [
      {
        "dataset": "stellarium",
        "key": "modern_chinese",
        "name": "Modern (Chinese)",
        "region": "Eastern Asia",
        "subregion": null,
        "group": "modern",
        "labels": { "fr": "Moderne (chinoise)", "…": "…" },
        "packaged": true,
        "fallback_to_international_names": false,
        "file": "skycultures/modern_chinese.json.gz",
        "licence": {
          "parts": [{ "applies_to": "data", "licence": "CC BY-SA 4.0" }, { "applies_to": "illustrations", "licence": "Free Art License" }],
          "distribution": "open"
        },
        "distribution": "non-commercial",
        "flags": [],
        "credit": { "name": "Modern (Chinese)", "kind": "catalogue", "organisation": "Stellarium", "source": "https://github.com/Stellarium/stellarium/tree/0d956aa…/skycultures/modern_chinese", "license": "CC BY-SA 4.0 (data); Free Art License (illustrations)", "authors": ["Sun Shuwei"] },
        "figures": 415,
        "members": 3131,
        "positioned": 3095,
        "stand_ins": 0,
        "unresolved": 11
      },
      "…"
    ],
    "credits": [{ "name": "Stellarium sky cultures", "…": "…" }, { "name": "Constellation line figures in sky cultures across the world", "…": "…" }, { "name": "SIMBAD astronomical database", "deep_sky": true, "…": "…" }]
  },
  "planets": {
    "token": "3f0c…",
    "index": "planets/index.json.gz",
    "system": "planets/{key}.json.gz",
    "systems": 5801,
    "hosts": 5809,
    "planets": 7595,
    "units": { "position": "pc", "distance": "pc", "a": "AU", "angles": "deg", "n": "deg/day", "epoch": "JD TDB" },
    "elements_frame": "ecliptic and mean equinox of J2000, the planet around its host; obliquity 23.4392911 deg",
    "families": [
      { "slug": "terrestrial-planet", "wikidata": ["Q128207"], "parents": [], "published": 1065, "estimated": 29 },
      { "slug": "hot-jupiter", "wikidata": ["Q382979"], "parents": ["gas-giant"], "published": 798, "estimated": 2 },
      "…"
    ],
    "frame": "ICRS equatorial axes, origin at the solar system barycentre, epoch J2017.5",
    "distribution": "non-commercial"
  },
  "systems": {
    "token": "9a41…",
    "index": "systems/index.json.gz",
    "systems": 32310,
    "held": 58262,
    "distribution": "non-commercial"
  },
  "credits": [
    { "name": "Gaia Data Release 4", "organisation": "ESA/Gaia/DPAC", "source": "https://www.cosmos.esa.int/web/gaia/dr4", "license": "CC BY-NC 3.0 IGO", "attribution": "…", "citation": "…", "kind": "catalogue", "objects": ["star", "star_system", "planet"] },
    "…"
  ]
}
```

- `tables`: keyed by slug. `number` is the table number in the IDs, null for Metadata and Interior, which mint no IDs. `max_rows` is the split threshold. `rows` counts the rows of all tiles.
- `trees`: keyed by name; `mw` is the Milky Way, `gx` the galaxies (above). `gx` is absent when it holds no row. `units` is `pc` for `mw` and `Mpc` for `gx`, the unit of the positions, ranges, `centre` and `half_size`. `offsets` names the point of a node that its rows' offsets start from: `centre` (`mw`) or `nearest-to-origin` (`gx`). `shape`, `shape_columns` and `shape_pixel` are in `gx` only (Shapes, above).
- `families`: the star families in bit order: entry `n` is bit `n` of the Metadata masks. `wikidata` holds the topic items of the family, `parents` the slugs of the families that contain it (empty on the root), `published` and `estimated` count the stars with the bit set in `families` and in `families_estimated`. The brightest stars of each family are in `families.json` (below).
- `home_galaxy`: the ID of the galaxy that holds the Sun, the Milky Way: the entry of the galaxy list with `holds_sun`. No row names the galaxy of a star, so a client that shows it above a star, a star system or the Solar System takes it from here. Absent when the registry holds no such galaxy; a client then shows none. The export finds the ID in the region of the galaxy's point in the list, and refuses to publish when the registry holds it in another region.
- `objects`: the census of the export for `/about/data` ([about-data.md](about-data.md)), by kind. Each ID counts once. A node of a star system is no star. `star_system` is a node: a live ID of table 3 or a point that holds two or more stars, each of class `binary star` or `multiple star`. `star` is any other live ID of table 1, or a held star, which has no Point source row, also of the class `white dwarf`, `brown dwarf`, `pulsar` or `black hole`. `planet` is a row of the planets table. `galaxy` is a live ID of table 4, `star_cluster` of table 5, `galaxy_group` of table 6. A kind with no object has no entry. `size_bytes` holds the files of the kind: Point source, Binary orbit, White-dwarf fit and Interior for the stars, the planet files for the planets, the systems index for the star systems, the Redshift, Population and Galaxy group tiles for the galaxies, the star clusters and the groups, the Milky Way tree split between the stars and the star clusters by its rows, the galaxy tree split between the galaxies and the star clusters by its rows, and the Metadata and System tiles split between the kinds by their rows. The sky cultures, `metadata.json` and `families.json` are not counted. `sources` counts the objects that each source feeds with at least one value, most objects first. The source of a value is the source column of its group, with another pass of a catalogue as that catalogue (`simbad-hip` and `simbad-parallax` are `simbad`; `lvdb-clusters` is `lvdb`; `hunt-reffert-clusters` is `hunt-reffert-2024`; `baumgardt-local-group` is `baumgardt`; `mscc-clusters` and `sscc` are `mscc`; `kourkchi-tully-2017-associations` is `kourkchi-tully-2017`; `cosmicflows-4-groups` is `cosmicflows-4`). The galaxy list counts as `literature`, as the literature table of the stars does: both hold values from papers. A group of a star table that a pass carries for a catalogue of its own counts for that catalogue: `pastel` for `pastel-2020`, `apogee` for `apogee-dr17`, `lamost` for `lamost-dr10`, `gcvs` for `gcvs-5.1`, `spicy` for `spicy`, `xhip_metallicity` for `xhip`, `orbit` and `masses` for `gaia-dr4-nss`. Wikidata is left out: every object with an item has an object entry, and the main export counts the items from the entries.
- `distribution`: who may serve the data, with the meaning that it has on a texture ([textures.md](textures.md)): the strictest tier of the sources whose values the files hold. A source that states no licence takes the tier of its makers: `open` when none is in the EEA, the UK, Russia or South Korea, where a database right covers it, else `non-commercial`. A source whose terms ask only for a citation is `open`, because every tier credits it; a VizieR table is one (`constants/manifests/catalogues.py`). Gaia DR4 is CC BY-NC 3.0 IGO, and every table and tree holds Gaia values. The star system catalogues reach Metadata (`system`, the classes and names), Point source (the system distance, `member`), System, the render tree and the planet files: the WDS and the MSC state no licence, so they are `non-commercial`, and El-Badry, Rix & Heintz 2021 is CC BY 4.0, though it repeats Gaia EDR3 values, which come from Gaia here. So all are `non-commercial`. The catalogues of white-dwarf spectra (Gentile Fusillo et al. 2021, O'Brien et al. 2024, the DESI DR1 white dwarfs) reach Metadata (`class`) and White-dwarf fit, and Vincent et al. 2024 White-dwarf fit: each asks only for credit or is CC BY 4.0, but each carries values derived from Gaia (fits to its photometry and parallaxes, classes from its XP spectra), so each is `non-commercial`. The Interior table is `site-only`, the tier of the MIST tracks. The Redshift, Population and Galaxy group tables hold no Gaia value: each takes the strictest tier of the sources of its groups and of its adopted distance, with no open fallback. The tier of a source is the `distribution` of its entry in `constants/manifests/catalogues/galaxies.yaml`, `galaxy-structure.yaml` or `star-clusters.yaml`, and AllWISE's that of its provider (`open`: no licence, made in the United States). The adopted distance takes the 2M++ flow model, a galaxy's also its group's rows, a group's also its galaxies' rows (the `members` distance), and a cluster's also its galaxy's and that galaxy's group's rows (`DISTANCE_INPUTS` in `export/extrasolar/build.py`). The LVG is `non-commercial` (the Russian database right), and HECATE too (CC BY 4.0, built on HyperLEDA, whose data are for non-commercial use); the galaxy list, the LVDB (CC0), DESI DR1 (CC BY 4.0), SDSS DR17 (public domain), Cosmicflows-4, NED-LVS, Kourkchi & Tully 2017 and Tully 2015 (no licence, made outside the EU, the UK and Russia), the Siena Galaxy Atlas 2020 (no licence, made in the United States and Canada; the values read are its photometry of the Legacy Surveys images, CC BY 4.0, and its HyperLEDA columns, for non-commercial use, are not read), Salo et al. 2015 (the CDS asks only for credit), Tempel 2017 (the CDS asks only for credit) and 2M++ (only an input) are `open`. Of the cluster catalogues, Harris 2010 and Bica 2008 and 2020 (no licence, made outside the EU, the UK and Russia), Wright 2020 and the Revised Bologna Catalogue (each asks only for credit) and the LVDB are `open`; Baumgardt, Hunt & Reffert, MOCAdb, the UCC and Quintana derive from Gaia, so they are `non-commercial`. The catalogues of clusters and superclusters of galaxies are `open`: Abell, MSCC and SSCC (no licence, made outside the EU, the UK and Russia), Einasto 2001 (its EU database right ran out in 2016), MCXC-II, PSZ2 and eRASS1 (each asks only for credit). So Redshift and Population are `non-commercial`, and Galaxy group too, through the galaxies' rows. The `gx` tree takes the strictest tier of Redshift and Population, and the `mw` tree also takes the tier of Population. A table with a source that has no manifest entry, or an `undecided` one, refuses to build.
- `credits`: each source with `name`, `organisation`, `source` (URL), and `license`, `attribution` and `citation` when known: Gaia DR4 (ESA's acknowledgement, and the release paper, Gaia Collaboration 2026b), PASTEL, SIMBAD, APOGEE DR17, the LAMOST DR10 M dwarfs of Zhang et al. 2025, the LAMOST DR10 catalogue of M stars, GCVS 5.1, SPICY, the six age catalogues (APOKASC-3, Xiang & Rix 2022, David & Hillenbrand 2015, Mamajek & Hillenbrand 2008, Stock et al. 2018, Casagrande et al. 2011), the ATNF Pulsar Catalogue with the reference and URL that it asks for, Hipparcos I/311 and I/239, XHIP V/137D, the distance catalogues (Reylé et al. 2021, the UltracoolSheet, Hunt & Reffert 2024, the LMC and SMC distances of Pietrzyński et al. 2019 and Graczyk et al. 2020), the star system catalogues (the Washington Double Star Catalog with the acknowledgement it asks for, Tokovinin's Multiple Star Catalogue, the wide binaries of El-Badry, Rix & Heintz 2021; the orbit catalogues ORB6, with the WDS acknowledgement, and SBX, CC BY 4.0), the white-dwarf catalogues (Gentile Fusillo et al. 2021, J/MNRAS/508/3877; O'Brien et al. 2024, CC BY 4.0; the DESI DR1 white dwarfs with the citation of Swan et al. 2026 that they ask for; Vincent et al. 2024, J/A+A/682/A5), the X-ray binaries of Fortin et al. 2024 and 2023 (CC BY-SA 4.0), WATCHDOG and BlackCAT, one credit for the papers of the literature table (its `source` is the table in the repo; each star's object entry cites its own papers), the IAU Catalog of Star Names, the galaxy catalogues (the Local Volume Database, the LVG, HECATE, Cosmicflows-4, NED-LVS with its DOI, DESI DR1 with the acknowledgement that DESI asks for, SDSS DR17 with the acknowledgements of SDSS-I/II, SDSS-III and SDSS-IV, whose spectra it holds), the Siena Galaxy Atlas 2020 (its acknowledgement, the Legacy Surveys one that it asks for, and its paper, Moustakas et al. 2023), the S4G decompositions of Salo et al. 2015, AllWISE with the acknowledgements that WISE and IRSA ask for, the group catalogues (Kourkchi & Tully 2017, Tully 2015, Tempel 2017 with its DOI), the cluster catalogues (Abell, MCXC-II, PSZ2, eRASS1 with the acknowledgement that it asks for), the supercluster catalogues (MSCC and SSCC, Einasto 2001) and the 2M++ flow model of the redshift distances (no value of its grid is served), Wikidata; the MIST v2.5 tracks when the Interior table holds a fitted row, Casagrande et al. 2010, Flower 1996 and Torres 2010 when a row's `teff_source` or `luminosity_source` (Point source, "Surface values") names them, and Riello et al. 2021 when a row's `apparent_v_source` does; with planets also the NASA Exoplanet Archive (its acknowledgement, and the DOI of Planetary Systems Composite Parameters, 10.26133/NEA13), exoplanet.eu (CC BY 4.0), the Open Exoplanet Catalogue (MIT) and the IAU's NameExoWorlds. The planet catalogues also fill the host rows of Point source and Metadata, so their credits are in this list. Each catalogue has one credit, and its `source` names it. `objects` holds the kinds of object that the credit serves, as `objects` above names them, in its order: for a catalogue, each kind whose `sources` count it, or one of the passes that carry its values (the pulsar works under the ATNF catalogue, the YMW16 model under the GPPS pulsars, the star system and orbit catalogues under `star-systems`, the cloud distances under `magellanic-clouds`, the globular cluster members under `baumgardt`). A catalogue that feeds no object has an empty list. The works that the census does not count state their kinds: the 2M++ model `galaxy` and `galaxy_group`, the works of the Interior table `star`, Wikidata every kind with IDs. A client lists a credit under the heading of each kind it serves. `kind` says what the credit is: `catalogue`, a data set (a catalogue, a database, a survey release or a map), which a client credits in its scene while the objects draw, or `paper`, a work that is not a data set (a relation, a calibration, a model, a measurement, the papers of the literature table), which a client cites on its credits page only. A catalogue that a paper publishes is a catalogue. The papers are the YMW16 model, the LMC and SMC distances, the credit of the literature table and the relations of the Interior table (Casagrande et al. 2010, Flower 1996, Torres 2010, Riello et al. 2021); every other credit is a catalogue, the MIST tracks too. Each credit states its kind where the code defines it, and the export refuses to build with a credit that has none.
- `planets`: absent when the registry has no planets table. `index` and `system` (a pattern with `{key}`) are paths. `systems`, `hosts` and `planets` count the system files, the hosts with planets and the planets. `frame` is the frame of the positions, `elements_frame` that of the elements. `families` lists the planet families in the order of the planet records' lists, as the star families are listed: `wikidata` holds the topic items of the family, `parents` the slugs of the families that contain it (empty on a family without a parent), `published` and `estimated` count the served planets with the family in `families` and in `families_estimated`. `distribution` is `non-commercial`: the host positions come from Gaia DR4.
- `systems`: the systems index. `index` is its path; `systems` and `held` count its systems and held stars.
- `skycultures`: absent when the export had no matched cultures. `file` is the path pattern, `star_figures` and `star_shards` lead to the figures of a star (Sky cultures, above), and `cultures` lists each culture with its file:
  - `licence`: the licence of the culture's data and illustrations as it states it (`applies_to` is `all`, `data` or `illustrations`; the files hold no illustrations yet), and the tier that this licence alone allows. A culture that states no licence has no parts and the tier `non-commercial`, with the flag `no-licence`. A statement that the ingest cannot read gives the tier `undecided`, which no client may serve.
  - `distribution`: the tier of the file, the strictest of the culture's licence and of Gaia DR4 (`non-commercial`), because the positions come from Gaia. `undecided` stays `undecided`.
  - `flags`: `no-derivatives` (a CC ND licence: only unchanged copies), `non-commercial` (a CC NC licence or a Traditional Knowledge NC label), `tk-labels` (Traditional Knowledge labels add terms to the licence), `no-licence` (the culture states no licence, so it is non-commercial), `unknown-licence`.
  - `group`: the region group of the culture picker, from `SKY_CULTURE_REGIONS` in `constants/stars/cultures.py`: `modern`, `northern-africa`, `southern-africa`, `northern-america`, `central-america`, `south-america`, `eastern-asia`, `northern-asia`, `south-eastern-asia`, `southern-asia`, `western-asia`, `eastern-europe`, `northern-europe`, `southern-europe`, `western-europe`, `australasia`, `melanesia` or `polynesia`. `region` and `subregion` keep the words of the dataset. `null` on a culture that a picker leaves out (`modern`, `modern_hlad`, `modern_rey`, `modern_st`, `modern_sternenkarten`: western near-copies of `modern_iau`).
  - `labels`: the name of the culture by site language, for the languages that have one of their own. The others, and English, read `name`. A Stellarium culture has Stellarium's translation (`stellarium-skycultures-descriptions`), fixed by hand where it does not work (`SKY_CULTURE_NAME_FIXES`). A gap, and each Bucur culture, reads the hand table `SKY_CULTURE_LABELS` or a Wikidata label, fixed by hand where one does not work as a name; an edition reads the translated name of its culture, then its edition; a culture with no matching item has none. A people's label names the culture only: it does not make that item the culture's astronomy.
  - `packaged`: false for a culture that Stellarium leaves out of its standard package.
  - `credit`: the culture's own credit, a `kind: catalogue` like the section's credits: its source at the pinned commit, its licence, and for Stellarium `authors`, the plain names of the people that the culture's description names as its makers, with no Markdown, addresses or links.
  - `figures`, `members`, `positioned` (members with a position), `stand_ins` (those that are stand-ins) and `unresolved` (members with no ID, sky points left out).
  - `credits` of the section: Stellarium, Bucur's dataset, SIMBAD, which matched Bucur's identifiers, and the catalogues of the deep-sky stand-ins (Hunt & Reffert 2024, Baumgardt & Hilker 2018, HECATE, OpenNGC). `deep_sky: true` marks a credit that places these stand-ins (SIMBAD and those four); a culture with a figure that draws a stand-in credits these too.

## `families.json`

```json
{
  "brightest": {
    "a-type-main-sequence": [{ "id": 20593262, "name": "Vega" }, "…"],
    "…": "…"
  }
}
```

The main export reads this file for the family pages ([groups.md](groups.md)). Clients do not read it, so it is apart from `metadata.json`, which a client fetches at each load. The export writes both files into the same staging directory, so they come from the same run. A full export stops when the served export has no `families.json`: run the extrasolar export first. Its IDs and names come from the Metadata tiles, so it is `non-commercial`, as they are.

`brightest` has a key for each family with a listed star, in bit order, except the root. Every star with a published family is in the root, so the root lists no stars. Each list holds the 20 brightest stars with the bit set in `families`, brightest first, each with its `id` and the `name` of its Metadata row (null when the row has none). The brightness is the G of the render tree (`MAG_SOURCES` in `export/extrasolar/render.py`): Gaia G, else SIMBAD G, else G estimated from Hipparcos or from SIMBAD V and B − V, else the G or V of an exoplanet catalogue. A held star takes the `g_mag`, else the `v_mag`, of its member in its node's `members`, with no estimate. A held star with neither stays in its families and their counts, but no list holds it, and the export logs how many there are. Any other star without a brightness comes last, and a tie goes by ID.

## Sizes

The export of 2026-10-23 (registry ingest 2, 180,949,689 IDs, all live):

| Part | Files | Size | Median file | p90 | Max |
|------|-------|------|-------------|-----|-----|
| Metadata tiles (`max_rows` 7,500) | 52,206 | 4.3 GB | 73 kB, 3,063 rows | 133 kB | 175 kB |
| Point source tiles (`max_rows` 900) | 437,445 | 32.7 GB | 64 kB, 349 rows | 125 kB | 162 kB |
| Split tables | 2 | 1.7 kB and 11.6 kB (69,604 and 583,256 bits) | | | |
| Render nodes | 61,487 | 2.8 GB | 24 kB, 1,372 rows | 141 kB | 160 kB |
| Render IDs | 61,487 | 0.63 GB | 5 kB | 34 kB | 42 kB |

The export of 2026-10-26 (a new registry, 180,980,643 IDs) adds both FLAME groups and the metallicity groups to Point source: 437,532 tiles, 47.0 GB, median 92 kB and 349 rows, p90 178 kB, max 237 kB, about 260 B per row.

Binary orbit tiles (`max_rows` 300), an estimate from the tile writer and the split rule over the 394,046 orbits of the positionable stars: 3,045 tiles, 118 MB, median 34 kB and 112 rows, p90 64 kB, max 111 kB.

White-dwarf fit tiles (`max_rows` 1,500, the count of System): not measured yet; no export holds the table.

Redshift tiles (`max_rows` 1,500, the count of System: the table holds too few rows to measure): the 12 root tiles and the split table, 4.1 kB together with the one row of the Milky Way (a test export of 2026-11-15).

The galaxies to 1000 Mpc with the star clusters of the Local Group (a scratch export of 2026-12-03: the galaxy list, the LVDB, the LVG, HECATE, Cosmicflows-4, NED-LVS, the groups of Kourkchi & Tully 2017, Tully 2015 and Cosmicflows-4, the clusters of galaxies, the superclusters, Kourkchi & Tully's associations, and the star-cluster catalogues): 1,412,253 Redshift rows, 101 MB of tiles; 27,523 Galaxy group rows (10,405 groups, 16,084 clusters, 863 superclusters, 171 associations), 1.8 MB; 20,991 Population rows, 1.6 MB. The galaxy tree has 523 nodes to depth 10: 1,409,979 galaxies and 9,179 star clusters, 25 MB with the IDs.

Pulsar timing tiles (`max_rows` 1,500, the count of System: not measured yet).

System tiles (`max_rows` 1,500), an estimate from the tile writer and the split rule over the 1,697,320 nodes of a dry run of the tree builder on registry ingest 1 (1,678,427 systems, 3,396,784 members): 2,385 tiles, 138 MB, median 51 kB and 624 rows, p90 94 kB, max 124 kB, about 82 B per row. That estimate is from before the held stars and the `distance`, `orbit` and `star` columns.

The systems index, an estimate from a dry run of the tree builder: 32,310 roots with a held star or a drawn orbit, before the roots of planet hosts, and 58,262 named held stars.

The sky cultures of registry ingest 4 (Stellarium at `0d956aa`, Bucur at `711e069`): 101 culture files (64 from Stellarium, 37 from Bucur) and the international names, 1.76 MB together. The median culture file is 3.7 kB; the largest are `chinese` (166 kB, 312 figures, 3,079 members) and `modern_chinese` (141 kB). 4,820 of the 4,864 stars of all cultures have a position.

A test export of 2026-10-25 (about 7,600 planets on 5,800 hosts): about 5,800 system files, 6.8 MB together, median 1.2 kB, largest 3.6 kB; the index 256 kB.

A full render node of 10,000 stars is about 143 kB, of which the float32 positions take about 107 kB. 180,923,672 stars are in the tree, at depths 0 to 14. A plain octree gives 61,487 nodes against a minimum of 18,093; 7,761 nodes are full and 26,246 hold under 1,000 rows.

With a limit of 7.5 mag, a client at the barycentre loads 59 nodes and 581,094 stars by the loading rule above. At 10 pc from it, it loads 57 to 62 nodes, and at 1 kpc, 22 to 47 nodes (0.21 M to 0.45 M stars), depending on the direction.

## Checks before the files go live

The export builds into `v1/.x-staging/` and replaces `v1/x/` only when all checks pass:

- no ingest of the registry has merges that no one has reviewed (`space-map-extrasolar review`);
- every row holds an ID that the registry has, with the status that the row shows (live, or alias for an alias row), and every alias target is live;
- every ID that the previous export serves is still served with all its catalogue ids, or is an alias or retired in the registry. The `wikidata/qid` ids are not checked: each ingest links the Wikidata items again, so an item can move to another star. The previous export stands for the live site until the serving is decided;
- the matched sky cultures come from the registry ingest that the export reads. Each extrasolar ingest matches them at its end, so this fails only when that step failed; `space-map-ingest --targets skycultures` matches them again;
- the star systems hold together. A System ID has one row; a member star has no System row, a member node has one and names this node as its parent, and a node's parent lists it; an ID is a member of one node at most; the parents of a node lead to its `root` with no cycle, and `depth` counts the steps; only a root has a `tree`, and it holds every node with that root as their rows give them; a node's primary is in its system. In Metadata, every node and member star has a live row whose `system` is its root (null for the root itself), every node has bit 3 of its `mask`, and no other ID has a `system` or bit 3. These checks run before the tiles are written. The IDs of the systems are under the rule of every ID above;
- every Redshift, Population and Galaxy group row has a live Metadata row, and bit 4, 5 or 6 of the Metadata `mask` is set on the IDs with a row in that table and on no other;
- the ID of the galaxy of the Sun is in the region of its point in the galaxy list. An ID in another region means that the list gives another point than the ingest had; `home_galaxy` would otherwise go missing with no sign. This check runs before the tiles are written;
- the planet checks (see Planets, "Token and checks").

A failed run leaves the served export as it was.

The export holds a shared lock on `registry/lock` for the whole run, and an ingest holds the same lock exclusively. So an export does not start while an ingest runs, an ingest does not start while an export runs, and every file comes from the registry state that `registry` in `metadata.json` names.
