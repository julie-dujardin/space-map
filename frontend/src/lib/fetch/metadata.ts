/** Shared, memoized loader for `/data/v1/metadata.json` — every consumer
 *  shares the same fetch. */

import type { ChebyshevZoneParams } from './position/chebyshev/store';
import type { ProbeZoneParams } from './position/probes/store';
import { dataBase, setDataVersions } from './data-base';
import { fetchWithTimeout } from './fetch-timeout';
import { sha256 } from './sha256';
import type { TilesBlock } from '#lib/scene/types.ts';
import { tdbToUtc, utcToTdb } from '#lib/time/jd.ts';

/**
 * Bucket counts for hash-bucketed object detail bundles. `global` counts
 * `/data/v1/objects/__global__/{bucket}.json.gz`; each language key counts
 * that language's localized detail dir. The export picks N so average
 * members-per-bundle hits a fixed K; consumers locate a bundle via
 * `hash(id) % N`.
 */
export type ObjectBundles = {
	global: number;
} & Record<string, number>;

/** Static parted zone: `position/{zone}/[{zoom}/]{part}.bin.gz` (the `{zoom}`
 *  segment only for multi-zoom zones — see {@link zoneLayers}). */
export interface PartedZoom {
	shape: 'parted';
	parts: number;
}

/** Time-chunked + parted, ISO-date label (currently `earth`):
 *  `position/{zone}/[{zoom}/]{YYYY-MM-DD}/{part}.bin.gz`. Snapshot dates are
 *  sparse and irregular, so `parts_by_date` doubles as the date index — its
 *  keys are the exported snapshots, each with its own part count. `parts` is
 *  the max across dates, a convenience bound. */
export interface DateSegmentedZoom {
	shape: 'chunked-parted';
	label: 'date';
	start_date: string;
	end_date: string;
	parts: number;
	parts_by_date: Record<string, number>;
}

/** Time-chunked + parted, integer chunk-idx label (currently `moons`):
 *  `position/{zone}/[{zoom}/]{chunk_idx}/{part}.bin.gz`. */
export interface ChunkIndexedZoom {
	shape: 'chunked-parted';
	label: 'index';
	chunks: number;
	chunk_days: number;
	start_jd: number;
	parts: number;
}

/** Chebyshev-only zone, no parts axis:
 *  `position/{zone}/[{zoom}/]{chunk_idx}.bin.gz` (the `{zoom}` segment only for
 *  `major`, which shares its zone with the Horizons elements tiers). */
export interface ChebyshevZoom {
	shape: 'chunked';
	chunks: number;
	chunk_days: number;
	start_jd: number;
	end_jd: number;
	/** Each body's kernel reach inside the zone: sorted, disjoint `[start, end]`
	 *  spans, JD TDB. A chunk holds a body when one of its spans overlaps it. */
	bodies: Record<string, [number, number][]>;
}

/** Probe zones — emitted directly at zone level (no `zooms` wrapper), URL
 *  `position/{zone}/{chunk}.bin.gz`. The `probes` shape tag distinguishes
 *  them from flat chebyshev zones, which also sit at zone level. */
export interface ProbeZoneMetadata {
	shape: 'probes';
	chunks: number;
	chunk_days: number;
	start_jd: number;
	end_jd: number;
	subchunk_days: number;
	float64_coeffs: boolean;
	/** NAIF ID of the body each probe's position is relative to (10=Sun for
	 *  interplanetary, 199=Mercury for probes/mercury, …). */
	fit_center_naif_id: number;
	parent_id_type?: string;
	/** Inclusive `[start, end]` chunk-index ranges that actually have a
	 *  `.bin.gz`. Zones are sparse (Pluto = New Horizons flyby only, …); a
	 *  chunk outside every range is authoritatively absent — skip the GET.
	 *  Sorted ascending, non-overlapping. */
	present: [number, number][];
}

/** Per-zoom metadata. Tagged union dispatched on the `shape` field. */
export type ZoomMetadata = PartedZoom | DateSegmentedZoom | ChunkIndexedZoom | ChebyshevZoom;

export function isParted(zoom: ZoomMetadata): zoom is PartedZoom {
	return zoom.shape === 'parted';
}

export function isDateSegmented(zoom: ZoomMetadata): zoom is DateSegmentedZoom {
	return zoom.shape === 'chunked-parted' && zoom.label === 'date';
}

export function isChunkIndexed(zoom: ZoomMetadata): zoom is ChunkIndexedZoom {
	return zoom.shape === 'chunked-parted' && zoom.label === 'index';
}

export function isChebyshev(zoom: ZoomMetadata): zoom is ChebyshevZoom {
	return zoom.shape === 'chunked';
}

/** Minimal shape needed to map a JD to a chunk index. `start_jd` is TDB. */
export interface ChunkRange {
	chunks: number;
	chunk_days: number;
	start_jd: number;
}

/**
 * Resolve an app (UTC) JD to a chunk index, clamped so boundary JDs map onto
 * the last chunk instead of overflowing.
 */
export function chunkIndexForJd(zone: ChunkRange, jd: number): number {
	const idx = Math.floor((utcToTdb(jd) - zone.start_jd) / zone.chunk_days);
	return Math.max(0, Math.min(zone.chunks - 1, idx));
}

/** ID-type prefix for col-2 (parent) numeric values across a zone's files. The
 *  frontend rebuilds full parent ids as `${prefix}-${col2}`. Defaults to
 *  `"naif"` when absent (legacy zones predate the field). */
interface HasParentIdType {
	parent_id_type?: string;
}

/** Multi-zoom zone (`major`, `small_bodies/{class}`, `small_body_moons`):
 *  shapes nested under a `zooms` map, URL keeps a `{zoom}` segment. */
export interface ZoneMetadata extends HasParentIdType {
	zooms: Record<string, ZoomMetadata>;
}

/** Structurally single-zoom zone: the shape sits at zone level, URL drops the
 *  `{zoom}` segment. */
export type FlatZoneMetadata = ZoomMetadata & HasParentIdType;

export type ZoneOrProbeMetadata = ZoneMetadata | FlatZoneMetadata | ProbeZoneMetadata;

export function isProbeZone(entry: ZoneOrProbeMetadata): entry is ProbeZoneMetadata {
	return 'shape' in entry && entry.shape === 'probes';
}

export function isZoomedZone(entry: ZoneOrProbeMetadata): entry is ZoneMetadata {
	return 'zooms' in entry;
}

/** A zone's loadable layers, normalized across flat and multi-zoom entries.
 *  `zoom` is null for flat zones (URL omits the segment). Probe zones yield
 *  nothing — they load through the ProbeStore. */
export interface ZoneLayer {
	zoom: number | null;
	data: ZoomMetadata;
}

export function zoneLayers(entry: ZoneOrProbeMetadata): ZoneLayer[] {
	if (isProbeZone(entry)) return [];
	if (isZoomedZone(entry))
		return Object.entries(entry.zooms).map(([z, data]) => ({ zoom: Number(z), data }));
	return [{ zoom: null, data: entry }];
}

/** The lone ZoomMetadata of a flat zone; undefined for multi-zoom or probe zones. */
export function flatZoom(entry: ZoneOrProbeMetadata): ZoomMetadata | undefined {
	return !isZoomedZone(entry) && !isProbeZone(entry) ? entry : undefined;
}

/** Sorted UTC-midnight ms of every available snapshot date, memoised per zoom
 *  (the metadata object is stable for the session). */
const sortedDateMsCache = new WeakMap<DateSegmentedZoom, number[]>();

function sortedDateMs(zoom: DateSegmentedZoom): number[] {
	let arr = sortedDateMsCache.get(zoom);
	if (!arr) {
		arr = Object.keys(zoom.parts_by_date)
			.map((d) => Date.parse(`${d}T00:00:00Z`))
			.sort((a, b) => a - b);
		sortedDateMsCache.set(zoom, arr);
	}
	return arr;
}

/**
 * ISO `YYYY-MM-DD` of the exported snapshot nearest `date`. Snaps to the
 * closest available date rather than truncating — dates are sparse and
 * irregular, so day-truncation would miss non-daily exports. Out-of-range
 * dates clamp to the first/last snapshot.
 */
export function snapshotDate(zoom: DateSegmentedZoom, date: Date): string {
	const dates = sortedDateMs(zoom);
	const t = date.getTime();
	const toIso = (ms: number) => new Date(ms).toISOString().slice(0, 10);
	if (t <= dates[0]) return toIso(dates[0]);
	if (t >= dates[dates.length - 1]) return toIso(dates[dates.length - 1]);
	let lo = 0;
	let hi = dates.length - 1;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (dates[mid] < t) lo = mid + 1;
		else hi = mid;
	}
	// dates[lo] is the first >= t; pick whichever neighbor is closer.
	const prev = dates[lo - 1];
	const next = dates[lo];
	return toIso(t - prev <= next - t ? prev : next);
}

/** SGP4 elements stay valid ±this many days around their epoch (mirrors the
 *  exporter's `SGP4_VALIDITY_SLACK_DAYS`). Bounds gap detection and how far
 *  coverage reaches past the last snapshot. */
const SNAPSHOT_VALIDITY_SLACK_DAYS = 14;

/**
 * Satellite-zone coverage at a time, from the available snapshots (each
 * ±slack) rather than a resident chunk's window. `covered`: a snapshot's
 * slack reaches it, or it predates the first (pre-space-age, no warning).
 * `after`: past the last snapshot's slack, `lastMs` the render cutoff.
 * `gap`: inside the span but no snapshot's slack reaches it.
 */
export type DateCoverage =
	| { kind: 'covered' }
	| { kind: 'after'; lastMs: number }
	| { kind: 'gap' };

/** Last instant a date-segmented zone places anything at: the slack of its
 *  last snapshot. */
export function lastCoveredMs(zoom: DateSegmentedZoom): number {
	const dates = sortedDateMs(zoom);
	return dates[dates.length - 1] + SNAPSHOT_VALIDITY_SLACK_DAYS * 86400000;
}

export function dateCoverage(zoom: DateSegmentedZoom, date: Date): DateCoverage {
	const dates = sortedDateMs(zoom);
	const t = date.getTime();
	const slackMs = SNAPSHOT_VALIDITY_SLACK_DAYS * 86400000;
	const first = dates[0];
	const last = dates[dates.length - 1];
	if (t < first) return { kind: 'covered' };
	if (t > last + slackMs) return { kind: 'after', lastMs: last + slackMs };
	if (t >= last) return { kind: 'covered' }; // within the last snapshot's slack
	// Interior: a far nearest snapshot = real gap.
	let lo = 0;
	let hi = dates.length - 1;
	while (lo < hi) {
		const mid = (lo + hi) >> 1;
		if (dates[mid] < t) lo = mid + 1;
		else hi = mid;
	}
	const next = dates[lo];
	const prev = lo > 0 ? dates[lo - 1] : next;
	const nearestMs = Math.min(t - prev, next - t);
	if (nearestMs > slackMs) return { kind: 'gap' };
	return { kind: 'covered' };
}

/** Part count for a specific snapshot date, capped by `cap` (0 = uncapped).
 *  `isoDate` must be a key of `parts_by_date` (i.e. from {@link snapshotDate});
 *  falls back to the zone max otherwise. */
export function partsForDate(zoom: DateSegmentedZoom, isoDate: string, cap = 0): number {
	const parts = zoom.parts_by_date[isoDate] ?? zoom.parts;
	return cap > 0 ? Math.min(parts, cap) : parts;
}

/**
 * The dates the map can place an object at. Lives on the `__global__` entry
 * of the object. The pipeline writes it from the position files it ships. An
 * object with no block has no place at any date.
 */
export interface Coverage {
	/** Spans a date resolves to a position in, sorted and disjoint. A null
	 *  bound is open on that side. */
	windows: [number | null, number | null][];
	/** Set on a craft with no trajectory of its own over part of its life:
	 *  it was bolted to `object_id` and is drawn wherever that craft is,
	 *  until it separates. */
	position_from?: CarriedFrom;
}

/** The craft a passenger borrows its position from, and for how long. */
export interface CarriedFrom {
	object_id: string;
	start_jd: number;
	end_jd: number;
}

export interface PositionMetadata {
	zones: Record<string, ZoneOrProbeMetadata>;
}

/**
 * Cubemap-skybox bundle metadata embedded at the top level. The renderer
 * picks the largest tier whose per-face size fits the device's max texture
 * dimension and loads the six face WebPs (`/v1/textures/{skybox.id}/
 * {tier}_{face}.webp`) into a `CubeTexture` as `scene.background`.
 */
export interface SkyboxMetadata {
	id: string;
	type: 'cubemap_skybox';
	encoding: 'webp';
	frame: string;
	faces: string[];
	tiers: string[];
	tier_face_size: Record<string, number>;
	source: string;
	organisation: string;
	license?: string;
	attribution?: string;
	description?: string;
	/** The faces hold the light of the star map as `e·light / (1 + e·light)`,
	 *  then sRGB. Absent in an export made before the star charts. */
	exposure?: number;
	/** The same sky without its bright stars, at the size the glow reads it past
	 *  the solar system: `/v1/textures/{starless.id}/{tier}_{face}.webp`. Absent
	 *  in an export made before it. */
	starless?: {
		id: string;
		tiers: string[];
		tier_face_size: Record<string, number>;
	};
	/** The star map as a tile pyramid on the tile host, for the star charts
	 *  (docs/export-format/tiles.md). Absent where it is not built. */
	tiles?: TilesBlock & { light_gamma: number };
}

export interface Metadata {
	position: PositionMetadata;
	object_bundles: ObjectBundles;
	/** Bucket counts for `nomenclature/details/{__global__|<lang>}/{bucket}.json.gz`.
	 *  Bucket id is `hash("${bodyId}:${featureId}") % N`, so a body's features
	 *  cluster into one bundle. Optional — a pre-feature-details export degrades
	 *  gracefully without it. */
	feature_bundles?: ObjectBundles;
	/** Bucket counts for `groups/{__global__|<lang>}/{bucket}.json.gz`. Bucket
	 *  id is `hashBucket(slug, N)`. Optional — a pre-groups export degrades
	 *  gracefully. */
	group_bundles?: ObjectBundles;
	/** Per-content-class cache-busting tokens, appended as `?v=` on URLs for
	 *  classes served under an immutable `Cache-Control` rule. Optional — a
	 *  pre-versioning export degrades to the revalidating default. Mirrors
	 *  `VERSIONED_CLASSES` in `data/.../pipeline/orchestrator.py`. */
	versions?: Record<string, string>;
	skybox?: SkyboxMetadata;
}

let pending: Promise<Metadata> | null = null;

export function fetchMetadata(): Promise<Metadata> {
	if (pending) return pending;
	const p = fetchWithTimeout(`${dataBase()}/v1/metadata.json`)
		.then((r) => {
			if (!r.ok) throw new Error(`Failed to fetch metadata: ${r.status}`);
			return r.json() as Promise<Metadata>;
		})
		.then((meta) => {
			// Publish version tokens before the resolved metadata reaches any
			// consumer, so `versionedUrl` always sees them.
			setDataVersions(meta.versions);
			return meta;
		});
	pending = p;
	// Evict on rejection so a boot-time blip doesn't brick every downstream
	// fetch (all await metadata) with a permanently-rejected memo.
	p.catch(() => {
		if (pending === p) pending = null;
	});
	return pending;
}

/**
 * Chebyshev zones from `metadata.position.zones`, as `ChebyshevStore`'s
 * per-zone params. Cheb lives at `zooms['0']` for `major`, at zone level for
 * flat zones; `zoom` records which (0 vs null) for the URL.
 */
export function chebyshevZoneParams(meta: Metadata): Map<string, ChebyshevZoneParams> {
	const out = new Map<string, ChebyshevZoneParams>();
	for (const [zone, zoneData] of Object.entries(meta.position.zones)) {
		if (isProbeZone(zoneData)) continue;
		const zoom = isZoomedZone(zoneData) ? 0 : null;
		const cheb = zoom === 0 ? (zoneData as ZoneMetadata).zooms['0'] : (zoneData as ZoomMetadata);
		if (!cheb || !isChebyshev(cheb)) continue;
		out.set(zone, {
			zoom,
			chunks: cheb.chunks,
			chunk_days: cheb.chunk_days,
			start_jd: cheb.start_jd,
			end_jd: cheb.end_jd,
			bodies: cheb.bodies
		});
	}
	return out;
}

/** The span of the planets' ephemeris, the `major` zone, in app (UTC) JD. The
 *  TDB start is read as UTC: that is minutes inside the true one, and prints
 *  as the date the export was asked for. */
export function majorSpan(meta: Metadata): [start: number, end: number] | null {
	const major = chebyshevZoneParams(meta).get('major');
	return major ? [major.start_jd, tdbToUtc(major.end_jd)] : null;
}

/**
 * Probe zones (`probes/*`) as `ProbeStore`'s per-zone params.
 * `interplanetary` is inserted last so `ProbeStore`'s first-match-wins
 * resolution prefers a planet-centric zone over the catch-all heliocentric
 * one — a flyby probe is emitted into both at the same jd, and Sun-relative
 * elements would render as a meaningless near-hyperbolic curve while it's
 * captured around a planet.
 */
export function probeZoneParams(meta: Metadata): Map<string, ProbeZoneParams> {
	const out = new Map<string, ProbeZoneParams>();
	const entries = Object.entries(meta.position.zones)
		.filter(([, z]) => isProbeZone(z))
		.sort(([a], [b]) => {
			const aLast = a === 'probes/interplanetary' ? 1 : 0;
			const bLast = b === 'probes/interplanetary' ? 1 : 0;
			return aLast - bLast || a.localeCompare(b);
		});
	for (const [zone, zoneData] of entries) {
		if (!isProbeZone(zoneData)) continue;
		out.set(zone, {
			chunks: zoneData.chunks,
			chunk_days: zoneData.chunk_days,
			start_jd: zoneData.start_jd,
			end_jd: zoneData.end_jd,
			float64_coeffs: zoneData.float64_coeffs,
			fit_center_naif_id: zoneData.fit_center_naif_id,
			present: zoneData.present
		});
	}
	return out;
}

/**
 * Deterministic bucket from an object id. Must mirror `hash_bucket` in
 * `data/src/space_map_data/export/objects/writer.py` — same sha256, same
 * first-4-bytes-big-endian, same modulo.
 */
export async function hashBucket(id: string, nBuckets: number): Promise<number> {
	const bytes = new TextEncoder().encode(id);
	// `crypto.subtle` is withheld outside a secure origin, which a dev server
	// reached by LAN address is not.
	const digest = crypto.subtle
		? await crypto.subtle.digest('SHA-256', bytes)
		: sha256(bytes).buffer;
	return new DataView(digest).getUint32(0, false) % nBuckets;
}
