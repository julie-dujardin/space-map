/** Thin Meilisearch wrapper for the search bar.
 *  Returns an empty hit list when the env isn't configured, so the UI can
 *  render a disabled state without special-casing the absence. */

import type { Meilisearch } from 'meilisearch';
import { toast } from 'svelte-sonner';
import { PUBLIC_MEILI_SEARCH_KEY, PUBLIC_MEILI_URL } from '$app/env/public';
import * as m from '#lib/paraglide/messages.js';
import type { Locale } from '#lib/paraglide/runtime.js';
import { startProof } from './proof.svelte';
import { pickedThumbnailUrl, type PickedThumbnail } from '#lib/fetch/objects/images.ts';
import {
	CAT_GALAXIES,
	CAT_NEBULAE,
	CAT_PLANETARY_SYSTEMS,
	CAT_PLANETS,
	CAT_ROCKETS,
	CAT_SOLAR_SYSTEM,
	CAT_STAR_SYSTEMS,
	CAT_STARS,
	CLASS_SLUG_PREFIX,
	FEATURE_TYPE_SLUG_PREFIX,
	LAUNCH_VEHICLE_SLUG_PREFIX,
	featureTypeCode,
	isFamilySlug
} from '#lib/fetch/groups/registry.ts';
import { DEFAULT_SKY_CULTURE, SUN_ID } from '#lib/constants.ts';
import { READ_MS } from '#lib/lasting-toast.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { tilesBase } from '#lib/fetch/data-base.ts';

/** Pre-resolved thumbnail descriptor written by the search indexer.
 *  Already narrowed to a single emitted variant — the frontend doesn't pick
 *  a size here, the dropdown always wants the smallest available. */
export type SearchThumbnail = PickedThumbnail;

/** The per-locale name and description the indexer writes beside the canonical
 *  ones. Every locale the project declares, so a reader of any of them type-
 *  checks the same way. */
type LocalizedHitFields = Partial<Record<`name_${Locale}` | `description_${Locale}`, string>>;

/** What every catalog hit carries, whatever its kind. */
interface BaseHit extends LocalizedHitFields {
	id: string;
	name: string;
	thumbnail?: SearchThumbnail;
}

export interface FeatureHit extends BaseHit {
	kind: 'feature';
	feature_id: FeatureId;
	body_id: string;
	feature_type: string;
	/** The group whose page stands in for that of the feature. */
	group?: string;
	center_lat: number;
	center_lon: number;
	diameter_km?: number;
}

export interface ObjectHit extends BaseHit {
	kind: 'object';
	type: string;
	parent_id?: string;
	priority?: number;
	designations?: string[];
	ops_status?: string;
	/** Group slugs this object belongs to (small-body class/flags, earth-sat
	 *  collections, families) — the filter key behind a group's "show all
	 *  members". */
	groups?: string[];
	/** Wikidata sitelink count; prominence rank for member listings. */
	sitelinks_count?: number;
	diameter_km?: number;
	/** Absolute magnitude (SBDB H, else Wikidata) — brightness tiebreak. */
	magnitude?: number;
	/** Sortable YYYYMMDD int: discovery/launch/inception. */
	inception?: number;
	/** An object of the extrasolar catalogue that has planets or a star system. */
	extrasolar?: boolean;
	/** Its planets of the IAU class planet, on a planetary system. */
	planet_count?: number;
	/** Its stars, on a star system. */
	star_count?: number;
	/** The moons of its planet, on a satellite system. */
	moon_count?: number;
	/** The key of the system, on a held star. */
	system_id?: string;
	/** The name of the system, on a held star; null when it has none. */
	system_name?: string | null;
}

/** A planet of the extrasolar catalogue. `id` is its scene id, `x-<host>-b-<n>`. */
export interface PlanetHit extends BaseHit {
	kind: 'planet';
	/** Scene id of the star it orbits, `x-<host>`. */
	host_id: string;
	number: number;
	/** Scene id of the key star of its system file. */
	system_id: string;
	/** The global name of its star's page; `host_name_{lang}` has the others.
	 *  Read with `planetHostName`. */
	host_name: string;
	designation: string | null;
	/** planet | brown dwarf | sub-brown dwarf */
	class: string | null;
	status: string | null;
	aliases?: string[];
	discovery_year?: number;
	discovery_method?: string;
	diameter_km?: number;
}

/** The feature that a group's page stands in for: a launch range. */
interface GroupFeature extends LocalizedHitFields {
	feature_id: FeatureId;
	body_id: string;
	name: string;
}

/** Constellation / organization / asteroid-class collection. The Meili primary
 *  key is ``slug``; we mirror it into ``id`` so the rest of the search UI
 *  can treat all hit kinds uniformly. */
export interface GroupHit extends BaseHit {
	kind: 'group';
	/** Mirrors `slug`. */
	id: string;
	slug: string;
	type: string;
	applies_to: string;
	member_count: number;
	/** A constellation: the culture slug and the figure of its page. */
	culture?: string;
	figure?: string;
	/** A family: the pages of the families that contain it, else its category. */
	parents?: string[];
	feature?: GroupFeature;
}

/** The page a group hit opens. */
export function groupHitPage(hit: GroupHit): { slug: string; figure?: string } {
	return hit.culture ? { slug: hit.culture, figure: hit.figure } : { slug: hit.slug };
}

export type SearchHit = FeatureHit | ObjectHit | GroupHit | PlanetHit;

/** What a trip can start or end at: no collection, and nothing of another system. */
export type EndpointHit = ObjectHit | FeatureHit | PlanetHit;

// A dead search bar is indistinguishable from a healthy site: the UI renders its
// disabled state and nothing throws. Say why, once, so the cause is one console
// line rather than a bisect.
let warned = false;
function warnOnce(reason: string) {
	if (warned) return;
	warned = true;
	console.warn(`[search] unavailable: ${reason}`);
}

/** Gives a short-lived key in exchange for proof of a person. */
const KEY_ENDPOINT = '/api/search-key';
/** A key is dropped this long before it expires. */
const KEY_MARGIN_MS = 60_000;
/** No new request for this long after a failed one. A typed query calls for a
 *  key at each letter. */
const KEY_RETRY_MS = 30_000;

/** A request with no answer by then has failed. */
const TIMEOUT_MS = 15_000;

let minted: { key: string; until: number } | null = null;
let minting: Promise<string> | null = null;
let mintFailedAt = -Infinity;

/** Lets the next request ask for a key at once: the reader chose to try again. */
export function endKeyHold(): void {
	mintFailedAt = -Infinity;
}

/** The visitor is told once. A list that loads in the background fails as often as it retries. */
let toldUnverified = false;

function askForKey(proof: string | null): Promise<Response> {
	return fetch(KEY_ENDPOINT, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ proof }),
		signal: AbortSignal.timeout(TIMEOUT_MS)
	});
}

async function mint(): Promise<string> {
	const proof = await startProof();
	try {
		let res = await askForKey((await proof?.quiet) ?? null);
		// 403: the endpoint requires proof and got none that holds. Only now is
		// the visitor asked for the click that Cloudflare may want.
		if (res.status === 403) {
			const token = await proof?.click();
			if (token) res = await askForKey(token);
		}
		if (!res.ok) {
			if (res.status === 403 && !toldUnverified) {
				toldUnverified = true;
				toast.error(m.search_unverified(), { duration: READ_MS });
			}
			throw new Error(`${KEY_ENDPOINT} answered ${res.status}`);
		}
		const { key, ttl } = (await res.json()) as { key: string; ttl: number };
		minted = { key, until: Date.now() + ttl * 1000 - KEY_MARGIN_MS };
		return key;
	} finally {
		proof?.end();
	}
}

/** `PUBLIC_MEILI_SEARCH_KEY` when the deployment has one, else a key from the endpoint. */
function searchKey(): string | Promise<string> {
	if (PUBLIC_MEILI_SEARCH_KEY) return PUBLIC_MEILI_SEARCH_KEY;
	if (minted && Date.now() < minted.until) return minted.key;
	// Checked here, outside the request: a call during the hold must not restart it.
	if (!minting && Date.now() - mintFailedAt < KEY_RETRY_MS) {
		return Promise.reject(new Error('search key: retry is on hold'));
	}
	minting ??= mint()
		.catch((e) => {
			mintFailedAt = Date.now();
			warnOnce(String(e));
			throw e;
		})
		.finally(() => (minting = null));
	return minting;
}

// The Meilisearch SDK (~40 kB gzip) is dynamically imported so it splits out of
// the main map chunk — it only loads once the user actually searches.
let client: { key: string; meili: Meilisearch } | null = null;
let probed = false;
async function getClient(): Promise<Meilisearch | null> {
	if (!isSearchEnabled()) return null;
	const apiKey = await searchKey();
	if (client?.key !== apiKey) {
		const { Meilisearch } = await import('meilisearch');
		client = {
			key: apiKey,
			meili: new Meilisearch({ host: PUBLIC_MEILI_URL!, apiKey, timeout: TIMEOUT_MS })
		};
	}
	if (!probed) {
		probed = true;
		// One unawaited probe on first use. Covers what the env check can't:
		// unreachable host, CORS rejection, revoked key, missing index.
		client.meili
			.index(INDEX)
			.search('', { limit: 0 })
			.catch((e) => warnOnce(`${PUBLIC_MEILI_URL} unreachable — ${e}`));
	}
	return client.meili;
}

/** Enablement is a pure env check — no client instantiation, so callers stay
 *  synchronous and the SDK isn't pulled in just to render the disabled state. */
export function isSearchEnabled(): boolean {
	const enabled = Boolean(PUBLIC_MEILI_URL);
	// Runtime vars, so a build that passed CI still ships search dark.
	if (!enabled) warnOnce('PUBLIC_MEILI_URL is unset');
	return enabled;
}

/** Unified index name. Objects, surface features and group/collection pages
 *  all live in one index, discriminated by `kind`, so a single query ranks
 *  them together. */
const INDEX = 'catalog';

/** Meili's `maxTotalHits` cap — `estimatedTotalHits` is clamped to it, so a
 *  count that reaches it means "this many or more" and is shown as "N+". */
export const MAX_TOTAL_HITS = 1000;

type RawHit = Record<string, unknown>;

/** Flatten a stored catalog doc into the kind-specific hit the UI consumes:
 *  shared fields stay at the root, per-kind fields lift out of the nested
 *  `object`/`feature`/`group` key, and `id` becomes the natural identifier the
 *  frontend routes on (the doc's root `id` is the URL-form Meili primary key). */
function toObjectHit(d: RawHit): ObjectHit {
	const o = (d.object ?? {}) as RawHit;
	return { ...d, ...o, kind: 'object', id: (o.id as string) ?? String(d.id) } as ObjectHit;
}

function toFeatureHit(d: RawHit): FeatureHit {
	const f = (d.feature ?? {}) as RawHit;
	return {
		...d,
		kind: 'feature',
		feature_id: f.feature_id as FeatureId,
		body_id: f.body_id as string,
		feature_type: f.type as string,
		group: f.group as string | undefined,
		center_lat: f.center_lat as number,
		center_lon: f.center_lon as number
	} as FeatureHit;
}

function toGroupHit(d: RawHit): GroupHit {
	const g = (d.group ?? {}) as RawHit;
	return {
		...d,
		kind: 'group',
		id: g.slug as string,
		slug: g.slug as string,
		type: g.type as string,
		applies_to: g.applies_to as string,
		member_count: (g.member_count as number) ?? 0,
		culture: g.culture as string | undefined,
		figure: g.figure as string | undefined,
		parents: g.parents as string[] | undefined
	} as GroupHit;
}

/** The planet's fields lift out of `planet`; its key is its scene id. */
export function toPlanetHit(d: RawHit): PlanetHit {
	const p = (d.planet ?? {}) as RawHit;
	return { ...d, ...p, kind: 'planet', id: String(d.id) } as PlanetHit;
}

export function toHit(d: RawHit): SearchHit {
	if (d.kind === 'group') return toGroupHit(d);
	if (d.kind === 'feature') return toFeatureHit(d);
	if (d.kind === 'planet') return toPlanetHit(d);
	return toObjectHit(d);
}

/** Whether a hit is a star or a planet of another system. Where the host
 *  serves no extrasolar export, neither is a comparison entry or a trip end.
 *  A query can leave out the stars by type, but a host of another class (a
 *  pulsar, a white dwarf) only by `object.extrasolar`, which needs that
 *  setting in the index. */
export function isExtrasolarHit(hit: SearchHit): boolean {
	return hit.kind === 'planet' || (hit.kind === 'object' && hit.extrasolar === true);
}

/** Full-text search across the unified catalog. Objects, surface features and
 *  group/collection pages are ranked together (relevance, then Wikidata
 *  prominence), so a prominent body outranks a niche group of the same name. */
export async function search(
	query: string,
	locale: string,
	limit: number = 8
): Promise<SearchHit[]> {
	const c = await getClient();
	if (!c || !query.trim()) return [];
	const res = await c.index(INDEX).search(query, { limit, locales: [locale] });
	return (res.hits ?? []).map((h) => toHit(h as RawHit));
}

/**
 * Leaves out the objects of the extrasolar catalogue by type: a planet host
 * and a star system take the type of their class, so pulsars, magnetars, brown
 * dwarfs, binary and multiple stars and black holes go too, and so do galaxies,
 * star clusters, groups of galaxies and nebulae. The Sun is the one star with
 * an orbit the kernel can read. It uses only attributes that every deployed
 * index can filter on; `object.extrasolar` is not one, and only planet hosts
 * carry it.
 */
const NOT_EXTRASOLAR = `(object.type NOT IN ["star", "pulsar", "binary_pulsar", "magnetar", "white_dwarf", "brown_dwarf", "binary_star", "multiple_star", "black_hole", "galaxy", "star_cluster", "galaxy_group", "nebula"] OR object.id = "${SUN_ID}")`;

/**
 * Everywhere a trip can start or end, for the planner's endpoint pickers.
 *
 * Collections are left out, because a trip cannot leave from one or go to
 * one. The stars, star systems, planets, galaxies, star clusters, groups of
 * galaxies and nebulae of the extrasolar catalogue are trip ends only where the
 * host serves the extrasolar export.
 */
export async function searchEndpoints(
	query: string,
	locale: string,
	limit: number = 8
): Promise<EndpointHit[]> {
	const filter = 'kind != "group"';
	const hits = await searchServed(query, locale, limit, filter, 'kind != "planet"');
	return hits as EndpointHit[];
}

/** A search whose extrasolar hits drop out where the host serves no extrasolar
 *  export: `filter` everywhere, `localFilter` and the types there too. */
async function searchServed(
	query: string,
	locale: string,
	limit: number,
	filter: string,
	localFilter?: string
): Promise<SearchHit[]> {
	const c = await getClient();
	if (!c || !query.trim()) return [];
	const extrasolar = tilesBase() !== '';
	const local = [filter, ...(localFilter ? [localFilter] : []), NOT_EXTRASOLAR].join(' AND ');
	const res = await c.index(INDEX).search(query, {
		limit,
		locales: [locale],
		filter: extrasolar ? filter : local
	});
	const hits = (res.hits ?? []).map((h) => toHit(h as RawHit));
	return extrasolar ? hits : hits.filter((h) => !isExtrasolarHit(h));
}

/**
 * What the comparison row can draw. The index marks these (`object.drawable`)
 * by the test `resolveObject` applies, so a craft with no size never takes a
 * hit's place.
 */
export async function searchDrawable(
	query: string,
	locale: string,
	limit: number = 8
): Promise<ObjectHit[]> {
	const hits = await searchServed(
		query,
		locale,
		limit,
		'kind = "object" AND object.drawable = true'
	);
	return hits as ObjectHit[];
}

/**
 * Object types the Δv map can price a trip to.
 *
 * A well to climb out of and an orbit the kernel can read are what a stop on
 * the map needs, so this is the natural bodies. A spacecraft or a piece of
 * debris is carried by a trip rather than being one end of it, and a
 * barycentre is a place rather than a body. A star of the extrasolar
 * catalogue has no orbit the kernel can read.
 */
const NAVIGABLE_TYPES = ['star', 'planet', 'dwarf_planet', 'moon', 'comet', 'asteroid'] as const;

/**
 * Bodies the Δv map can draw, for its origin and destination pickers.
 *
 * Narrower than `searchEndpoints`: the map is drawn between bodies, so a
 * crater or a launch pad — a real end of a *trip* — is not a stop it can hold.
 */
export async function searchBodies(
	query: string,
	locale: string,
	limit: number = 8
): Promise<ObjectHit[]> {
	const c = await getClient();
	if (!c || !query.trim()) return [];
	const res = await c.index(INDEX).search(query, {
		limit,
		locales: [locale],
		filter: `kind = "object" AND object.type IN [${NAVIGABLE_TYPES.map(quote).join(', ')}] AND ${NOT_EXTRASOLAR}`
	});
	return (res.hits ?? []).map((h) => toObjectHit(h as RawHit));
}

/** One page of a group's members from the catalog index. A member can be of any
 *  kind: an earth-sat zone lists constellations, and a feature-type page
 *  features. */
export interface GroupMemberPage {
	hits: SearchHit[];
	/** Capped at the index's maxTotalHits (1000). */
	estimatedTotalHits: number;
}

// Notable-first: prominence → size → brightness → age. Docs missing a key
// sort last for it. prominence/size are shared root fields; magnitude/inception
// are object-only, so they live under the nested `object` key.
const MEMBER_SORT = [
	'sitelinks_count:desc',
	'diameter_km:desc',
	'object.magnitude:asc',
	'object.inception:asc'
];

// Only launch sites and pads have launches.
const FEATURE_SORT = ['feature.launches:desc', 'sitelinks_count:desc', 'diameter_km:desc'];

async function searchMemberPage(
	filter: string,
	offset: number,
	limit: number,
	locale: string,
	sort = MEMBER_SORT
): Promise<GroupMemberPage> {
	const c = await getClient();
	if (!c) return { hits: [], estimatedTotalHits: 0 };
	const res = await c.index(INDEX).search('', {
		filter,
		sort,
		offset,
		limit,
		locales: [locale]
	});
	const hits = (res.hits ?? []).map((h) => toHit(h as RawHit));
	return { hits, estimatedTotalHits: res.estimatedTotalHits ?? hits.length };
}

// Category roots the indexer leaves untagged in `object.groups` (it tags only
// cat-moons/satellites/probes). Filter on `object.type` instead — mirrors the
// export's "comet classes → comets, else asteroids" split.
const CATEGORY_MEMBER_FILTER: Record<string, string> = {
	'cat-asteroids': 'object.type = "asteroid"',
	'cat-comets': 'object.type = "comet"',
	[CAT_ROCKETS]: 'group.type = "launch_vehicle"',
	'cat-spacecraft': 'object.groups IN ["cat-satellites", "cat-probes"]',
	[CAT_SOLAR_SYSTEM]: `kind = "object" AND ${NOT_EXTRASOLAR}`
};

/** The category pages that `classes` tags, as it does the family pages. */
const CLASS_PAGES: ReadonlySet<string> = new Set([
	CAT_STARS,
	CAT_GALAXIES,
	CAT_PLANETS,
	CAT_STAR_SYSTEMS,
	CAT_PLANETARY_SYSTEMS,
	CAT_NEBULAE
]);

/** A paginated slice of a group's members (small-body class/flag, earth-sat
 *  collection, or a top-level category), ranked notable-first. Empty when search
 *  is unconfigured or the slug tags no objects (e.g. split-comet families, whose
 *  baked member lists are already complete). */
export async function searchGroupMembers(
	slug: string,
	offset: number,
	limit: number,
	locale: string
): Promise<GroupMemberPage> {
	if (isFamilySlug(slug) || CLASS_PAGES.has(slug)) {
		// Their members open pages of the extrasolar export.
		if (tilesBase() === '') return { hits: [], estimatedTotalHits: 0 };
		return searchMemberPage(`classes = ${quote(slug)}`, offset, limit, locale);
	}
	// Feature types tag no object — their members are the features themselves,
	// matched on the type code the group index carries for the slug.
	if (slug.startsWith(FEATURE_TYPE_SLUG_PREFIX)) {
		const code = await featureTypeCode(slug);
		if (!code) {
			console.warn(`[search] No type code for ${slug} in the group index — no members.`);
			return { hits: [], estimatedTotalHits: 0 };
		}
		return searchMemberPage(`feature.type = "${code}"`, offset, limit, locale, FEATURE_SORT);
	}
	// A rocket page lists what the rocket launched; `object.groups` holds its stages.
	// An upper stage that is its own family, such as Fregat, has stages only.
	if (slug.startsWith(LAUNCH_VEHICLE_SLUG_PREFIX)) {
		const filter = `object.launch_vehicle = ${quote(slug)}`;
		const payloads = await searchMemberPage(filter, offset, limit, locale);
		if (payloads.estimatedTotalHits > 0) return payloads;
	}
	// Earth-sat zones (class-*) also surface the constellations that call them
	// home, interleaved with sats by the shared sitelinks_count sort. (Small-body
	// classes share the prefix but no group points at them, so the OR is inert.)
	const memberFilter = slug.startsWith(CLASS_SLUG_PREFIX)
		? `object.groups = "${slug}" OR group.orbit_classes = "${slug}"`
		: `object.groups = "${slug}"`;
	const filter = CATEGORY_MEMBER_FILTER[slug] ?? memberFilter;
	return searchMemberPage(filter, offset, limit, locale);
}

/** A paginated slice of a body's surface features, ranked notable-first —
 *  the same order the feature's own `ft-` type page lists it in. `quad` narrows
 *  to one IAU quadrangle (the Surface tab's hero selection). */
export function searchBodyFeatures(
	bodyId: string,
	offset: number,
	limit: number,
	locale: string,
	quad?: string,
	featureType?: string
): Promise<GroupMemberPage> {
	const filter = bodyFeatureFilter(bodyId, quad, featureType);
	return searchMemberPage(filter, offset, limit, locale, FEATURE_SORT);
}

function bodyFeatureFilter(bodyId: string, quad?: string, featureType?: string): string {
	const parts = [`feature.body_id = ${quote(bodyId)}`];
	if (quad) parts.push(`feature.quad = ${quote(quad)}`);
	if (featureType) parts.push(`feature.type = ${quote(featureType)}`);
	return parts.join(' AND ');
}

/** Feature counts per type for one body, narrowed to a quadrangle when one
 *  is picked — the Surface tab's type chips and their tallies. */
export async function bodyFeatureTypeCounts(
	bodyId: string,
	quad?: string
): Promise<Record<string, number>> {
	const c = await getClient();
	if (!c) return {};
	const res = await c.index(INDEX).search('', {
		filter: bodyFeatureFilter(bodyId, quad),
		facets: ['feature.type'],
		limit: 0
	});
	return ((res.facetDistribution ?? {}) as FacetDistribution)['feature.type'] ?? {};
}

/** A paginated slice of a body's moons, ranked notable-first. `parentId` is the
 *  host body's Object id (a planet/dwarf-planet; its barycenter's moons are
 *  re-parented to it in the index). The planet itself shares that parent_id, so
 *  the `type` clause keeps moons only. */
export function searchChildMembers(
	parentId: string,
	offset: number,
	limit: number,
	locale: string
): Promise<GroupMemberPage> {
	return searchMemberPage(
		`object.parent_id = "${parentId}" AND object.type = "moon"`,
		offset,
		limit,
		locale
	);
}

// ── faceted catalog search (Option D panel) ──────────────────────────────

/** Active sort. `relevance` uses Meili's default ranking (+ sitelinks
 *  tiebreaker); the rest map to a sortable attribute. */
export type SortId = 'relevance' | 'name' | 'size' | 'brightness' | 'date';

/** Numeric range facets. Values are in display units (km, magnitude H, calendar
 *  year, light-years, a count); `RANGE_FIELDS` maps them to the Meili
 *  attribute(s)/value. */
export type RangeFacet =
	| 'diameter'
	| 'magnitude'
	| 'inception'
	| 'distance'
	| 'stars'
	| 'planets'
	| 'moons';
export interface RangeBound {
	min?: number;
	max?: number;
}

/** Active once either edge is set. A shared fn, not inlined — the Svelte
 *  compiler mangles the `!= null` parens and derefs a nullish `b`. */
export function hasBound(b: RangeBound | undefined): boolean {
	return b != null && (b.min != null || b.max != null);
}

/** One facet row: the Meili attribute it filters on, the short `f=` URL token
 *  it serializes as, and whether the index faceting covers it — a filterable
 *  attribute with no facet distribution has nothing to recount. */
interface FacetSpec {
	attr: string;
	token: string;
	faceted: boolean;
}

/**
 * Multi-value facets, keyed by their `CatalogFilters` field. Values OR within
 * one facet and AND across facets.
 *
 * This order is the `f=` segment order, so a shared link keeps its shape.
 */
export const ARRAY_FACETS = {
	/** object | feature | group */
	kind: { attr: 'kind', token: 'kind', faceted: true },
	/** A document's type and its star, planet and system pages, so that any two
	 *  classes OR. */
	type: { attr: 'classes', token: 'type', faceted: true },
	/** Group slugs: orbit class, constellation, country, family, category, … */
	groups: { attr: 'object.groups', token: 'groups', faceted: true },
	/** The rocket family that launched a spacecraft, by group slug. */
	launchVehicle: { attr: 'object.launch_vehicle', token: 'lv', faceted: true },
	/** The body a moon orbits. */
	moonHost: { attr: 'object.moon_host', token: 'mhost', faceted: true },
	/** planetary | minor_planet */
	moonClass: { attr: 'object.moon_class', token: 'mclass', faceted: true },
	/** Feature-type codes. */
	featureType: { attr: 'feature.type', token: 'ftype', faceted: true },
	/** The body a surface feature sits on. */
	featureBody: { attr: 'feature.body_id', token: 'fbody', faceted: true },
	/** IAU quadrangle code, scoped to one body. Not faceted: the Surface tab's
	 *  hero gets its per-cell counts from the exported quadrangle index. */
	featureQuad: { attr: 'feature.quad', token: 'fquad', faceted: false },
	/** Collection types, and the fleets and breakup clouds of `constellation`. */
	groupType: { attr: 'group.types', token: 'gtype', faceted: true },
	/** IAU abbreviation of the constellation an extrasolar object is in. */
	constellation: { attr: 'constellation', token: 'con', faceted: true },
	/** How an exoplanet was found, as the catalogues name it. */
	planetMethod: { attr: 'planet.discovery_method', token: 'pmethod', faceted: true },
	/** confirmed | controversial */
	planetStatus: { attr: 'planet.status', token: 'pstatus', faceted: true }
} as const satisfies Record<string, FacetSpec>;

/** Boolean flags, serialized as a bare `f=` token. */
export const BOOL_FACETS = {
	/** Moons only: carries an IAU name rather than a provisional designation. */
	named: { attr: 'object.iau_named', token: 'named', faceted: true },
	neo: { attr: 'object.neo', token: 'neo', faceted: true },
	pha: { attr: 'object.pha', token: 'pha', faceted: true }
} as const satisfies Record<string, FacetSpec>;

export type ArrayFacet = keyof typeof ARRAY_FACETS;
export type BoolFacet = keyof typeof BOOL_FACETS;

export const ARRAY_FACET_KEYS = Object.keys(ARRAY_FACETS) as ArrayFacet[];
export const BOOL_FACET_KEYS = Object.keys(BOOL_FACETS) as BoolFacet[];

/** Selected facet values; ranges AND a min/max on a numeric field. */
export type CatalogFilters = Partial<Record<ArrayFacet, string[]>> &
	Partial<Record<BoolFacet, boolean>> & {
		ranges?: Partial<Record<RangeFacet, RangeBound>>;
	};

/** A range facet's Meili attribute, plus how a display value maps onto it. */
interface RangeTarget {
	field: string;
	encode?: (v: number, edge: 'min' | 'max') => number;
}

// `object.inception` is a YYYYMMDD int, so a year widens to its whole span.
const yearSpan = (v: number, edge: 'min' | 'max') =>
	edge === 'min' ? v * 10000 : v * 10000 + 1231;

// A facet with several targets ORs across them: each kind dates by whatever
// field it actually has, so one year slider covers objects (discovery/launch)
// surface features (IAU name approval) and planets alike.
const RANGE_FIELDS: Record<RangeFacet, RangeTarget[]> = {
	diameter: [{ field: 'diameter_km' }],
	magnitude: [{ field: 'object.magnitude' }],
	inception: [
		{ field: 'object.inception', encode: yearSpan },
		{ field: 'feature.named' },
		{ field: 'planet.discovery_year' }
	],
	distance: [{ field: 'distance_ly' }],
	// Each is on one kind of system only, so a range leaves that kind.
	stars: [{ field: 'star_count' }],
	planets: [{ field: 'planet_count' }],
	moons: [{ field: 'moon_count' }]
};

/** A facet value → match-count map, keyed by facet attribute. */
export type FacetDistribution = Record<string, Record<string, number>>;

export interface CatalogResult {
	hits: SearchHit[];
	/** Capped at the index's maxTotalHits (1000). */
	estimatedTotalHits: number;
	facets: FacetDistribution;
}

/** The attributes the index facets, which is what a distribution can be asked
 *  for. Order carries no meaning. */
const FACETED_ATTRS = new Set<string>(
	[...Object.values(ARRAY_FACETS), ...Object.values(BOOL_FACETS)]
		.filter((f) => f.faceted)
		.map((f) => f.attr)
);
const FACETS = [...FACETED_ATTRS];

// Sortable attribute + its "natural" first direction (reversed by the toggle).
const SORT_FIELD: Record<Exclude<SortId, 'relevance'>, [string, boolean]> = {
	name: ['name', false],
	size: ['diameter_km', true],
	brightness: ['object.magnitude', false], // lower H = brighter
	date: ['object.inception', true]
};

function buildSort(sort: SortId, reverse: boolean): string[] {
	if (sort === 'relevance') return [];
	const [field, desc] = SORT_FIELD[sort];
	const dir = reverse ? !desc : desc;
	return [`${field}:${dir ? 'desc' : 'asc'}`];
}

// Backslash has to be escaped too, or a trailing one escapes the closing quote.
function quote(v: string): string {
	return `"${v.replace(/[\\"]/g, '\\$&')}"`;
}

function orClause(field: string, vals: string[] | undefined): string | null {
	if (!vals || vals.length === 0) return null;
	return `(${vals.map((v) => `${field} = ${quote(v)}`).join(' OR ')})`;
}

/** Per-facet filter clauses, keyed by the facet attribute. Values within one
 *  facet OR together (inside `orClause`); facets AND when joined. Keyed so a
 *  facet's own clause can be dropped for its disjunctive recount. */
function filterClauses(f: CatalogFilters): Map<string, string> {
	const out = new Map<string, string>();
	for (const key of ARRAY_FACET_KEYS) {
		const { attr } = ARRAY_FACETS[key];
		const clause = orClause(attr, f[key]);
		if (clause) out.set(attr, clause);
	}
	for (const key of BOOL_FACET_KEYS) {
		const { attr } = BOOL_FACETS[key];
		if (f[key]) out.set(attr, `${attr} = true`);
	}
	return out;
}

/** Range clauses — always applied (no facet distribution to recount). */
function rangeClauses(f: CatalogFilters): string[] {
	const out: string[] = [];
	for (const [facet, b] of Object.entries(f.ranges ?? {}) as [RangeFacet, RangeBound][]) {
		const perField = RANGE_FIELDS[facet].map(({ field, encode }) => {
			const bits: string[] = [];
			if (b.min != null) bits.push(`${field} >= ${encode ? encode(b.min, 'min') : b.min}`);
			if (b.max != null) bits.push(`${field} <= ${encode ? encode(b.max, 'max') : b.max}`);
			return bits.join(' AND ');
		});
		if (perField.length === 1) out.push(perField[0]);
		else out.push(`(${perField.map((c) => `(${c})`).join(' OR ')})`);
	}
	return out;
}

/** AND the facet clauses (minus `except`) with the always-on `ranges`. */
function joinClauses(
	clauses: Map<string, string>,
	ranges: string[],
	except?: string
): string | undefined {
	const parts = [...clauses].filter(([k]) => k !== except).map(([, v]) => v);
	parts.push(...ranges);
	return parts.length ? parts.join(' AND ') : undefined;
}

/** One page of the faceted catalog: ranked hits, a facet distribution (drives
 *  counts + the filter tree), and the capped total.
 *
 *  Facets are disjunctive: each faceted attribute with an active selection gets
 *  its distribution recomputed with its own clause dropped, so its sibling values
 *  keep the true counts you'd get by OR-ing them in — instead of collapsing to
 *  the one selected value. Facets with no selection use the main distribution. */
export async function searchCatalog(opts: {
	query: string;
	filters: CatalogFilters;
	sort: SortId;
	reverse: boolean;
	page: number;
	pageSize: number;
	locale: string;
	/** When false, fetch only hits (skip the facet recount) — used by infinite
	 *  scroll for pages past the first, where facets/total are already known. */
	facets?: boolean;
}): Promise<CatalogResult> {
	const c = await getClient();
	if (!c) return { hits: [], estimatedTotalHits: 0, facets: {} };
	const sort = buildSort(opts.sort, opts.reverse);
	const clauses = filterClauses(opts.filters);
	const ranges = rangeClauses(opts.filters);
	// Only a faceted attribute has a distribution to recount; a filter-only one
	// (feature.quad) would spend a query on a facet the index doesn't keep.
	const active = [...clauses.keys()].filter((attr) => FACETED_ATTRS.has(attr));

	// Hits-only fast path: one plain search, no facet recount fan-out.
	if (opts.facets === false) {
		const res = await c.index(INDEX).search(opts.query, {
			filter: joinClauses(clauses, ranges),
			sort: sort.length ? sort : undefined,
			offset: (opts.page - 1) * opts.pageSize,
			limit: opts.pageSize,
			locales: [opts.locale]
		});
		return {
			hits: (res.hits ?? []).map((h) => toHit(h as RawHit)),
			estimatedTotalHits: res.estimatedTotalHits ?? 0,
			facets: {}
		};
	}

	const { results } = await c.multiSearch({
		queries: [
			{
				indexUid: INDEX,
				q: opts.query,
				filter: joinClauses(clauses, ranges),
				sort: sort.length ? sort : undefined,
				facets: FACETS,
				offset: (opts.page - 1) * opts.pageSize,
				limit: opts.pageSize,
				locales: [opts.locale]
			},
			// One recount per selected facet: same query, all clauses except its own.
			...active.map((facet) => ({
				indexUid: INDEX,
				q: opts.query,
				filter: joinClauses(clauses, ranges, facet),
				facets: [facet],
				limit: 0,
				locales: [opts.locale]
			}))
		]
	});

	const main = results[0];
	const facets: FacetDistribution = { ...((main.facetDistribution ?? {}) as FacetDistribution) };
	active.forEach((facet, i) => {
		facets[facet] = ((results[i + 1].facetDistribution ?? {}) as FacetDistribution)[facet] ?? {};
	});

	return {
		hits: (main.hits ?? []).map((h) => toHit(h as RawHit)),
		estimatedTotalHits: main.estimatedTotalHits ?? 0,
		facets
	};
}

let facetUniverse: Promise<FacetDistribution> | null = null;

/**
 * Facet distribution of the whole catalog, with no query and no filter. A
 * bounded facet (kind, type, flags) lists every value from it, at 0 when a
 * query narrows that value away.
 *
 * One request serves every caller. A failure is not kept.
 */
export function catalogFacets(): Promise<FacetDistribution> {
	facetUniverse ??= (async () => {
		const c = await getClient();
		if (!c) return {};
		const res = await c.index(INDEX).search('', { facets: FACETS, limit: 0 });
		return (res.facetDistribution ?? {}) as FacetDistribution;
	})().catch((e) => {
		facetUniverse = null;
		throw e;
	});
	return facetUniverse;
}

/**
 * Total documents in the catalog, for the idle "N entries in catalog" hint.
 * Every document has a `kind`, so the counts of that facet add up to the total.
 * `estimatedTotalHits` stops at `maxTotalHits`, and the search key cannot read
 * the index stats.
 *
 * Null when the index cannot be reached. The failure is not cached.
 */
export async function catalogCount(): Promise<number | null> {
	if (!isSearchEnabled()) return null;
	try {
		const kinds = (await catalogFacets())[ARRAY_FACETS.kind.attr] ?? {};
		return Object.values(kinds).reduce((sum, n) => sum + n, 0);
	} catch {
		return null;
	}
}

// The groups an object can be filtered by, fetched once per locale to label
// the filter tree (slug → name/type) without a round-trip per facet value.
// These types tag no object, and without them the rest fit under maxTotalHits.
const UNTAGGING_GROUP_TYPES = ['feature_type', 'sky_culture', 'sky_constellation'];
const groupCatalogCache = new Map<string, GroupHit[]>();

export async function fetchGroupCatalog(locale: string): Promise<GroupHit[]> {
	const cached = groupCatalogCache.get(locale);
	if (cached) return cached;
	const c = await getClient();
	if (!c) return [];
	const res = await c.index(INDEX).search('', {
		filter: `kind = "group" AND group.type NOT IN [${UNTAGGING_GROUP_TYPES.map(quote).join(', ')}]`,
		sort: ['group.member_count:desc'],
		limit: MAX_TOTAL_HITS,
		locales: [locale]
	});
	const groups = (res.hits ?? []).map((h) => toGroupHit(h as RawHit));
	groupCatalogCache.set(locale, groups);
	return groups;
}

// The culture of the constellation pages whose figures are IAU abbreviations.
const IAU_CULTURE = `culture-${DEFAULT_SKY_CULTURE}`;
const constellationCache = new Map<string, Promise<Map<string, string>>>();

/**
 * Localized name of each IAU constellation, by its abbreviation ("Ori"), which
 * is what the `constellation` facet counts. The names are those of the
 * constellation pages. A failure is not kept.
 */
export function fetchConstellationNames(locale: string): Promise<Map<string, string>> {
	let names = constellationCache.get(locale);
	if (!names) {
		names = (async () => {
			const c = await getClient();
			if (!c) return new Map<string, string>();
			const res = await c.index(INDEX).search('', {
				filter: 'kind = "group" AND group.type = "sky_constellation"',
				limit: MAX_TOTAL_HITS,
				locales: [locale]
			});
			const out = new Map<string, string>();
			for (const raw of res.hits ?? []) {
				const g = toGroupHit(raw as RawHit);
				if (g.culture === IAU_CULTURE && g.figure) out.set(g.figure, localizedName(g, locale));
			}
			return out;
		})().catch((e) => {
			constellationCache.delete(locale);
			throw e;
		});
		constellationCache.set(locale, names);
	}
	return names;
}

// Object id → localized name, filled on demand. Filter leaves are labelled by
// id (a facet value), and the scene only knows bodies it has loaded — most
// minor planets aren't among them — so names come from the catalog instead.
const objectNameCache = new Map<string, string>();

/** Localized names for the given object ids, from cache plus one batched
 *  lookup for the rest. Ids the catalog doesn't carry are simply absent. */
export async function fetchObjectNames(
	ids: string[],
	locale: string
): Promise<Map<string, string>> {
	const missing = ids.filter((id) => !objectNameCache.has(`${locale}:${id}`));
	if (missing.length) {
		const c = await getClient();
		if (!c) return new Map();
		const res = await c.index(INDEX).search('', {
			filter: `object.id IN [${missing.map(quote).join(', ')}]`,
			limit: missing.length,
			locales: [locale]
		});
		for (const raw of res.hits ?? []) {
			const hit = toObjectHit(raw as RawHit);
			objectNameCache.set(`${locale}:${hit.id}`, localizedName(hit, locale));
		}
		// Most minor planets with a moon are too obscure to be indexed
		// themselves, so a second pass reads the host name their moons carry.
		const stillMissing = missing.filter((id) => !objectNameCache.has(`${locale}:${id}`));
		if (stillMissing.length) {
			const moons = await c.index(INDEX).search('', {
				filter: `object.moon_host IN [${stillMissing.map(quote).join(', ')}]`,
				limit: 1000,
				locales: [locale]
			});
			for (const raw of moons.hits ?? []) {
				const o = ((raw as RawHit).object ?? {}) as RawHit;
				const host = o.moon_host as string | undefined;
				const name = (o[`moon_host_name_${locale}`] ?? o.moon_host_name) as string | undefined;
				if (host && name) objectNameCache.set(`${locale}:${host}`, name);
			}
		}
		// Blank-cache what neither pass could name, so a re-render doesn't
		// re-query it forever.
		for (const id of missing) {
			const key = `${locale}:${id}`;
			if (!objectNameCache.has(key)) objectNameCache.set(key, '');
		}
	}
	const out = new Map<string, string>();
	for (const id of ids) {
		const name = objectNameCache.get(`${locale}:${id}`);
		if (name) out.set(id, name);
	}
	return out;
}

/** A hit, or the feature that a group hit carries. */
type NamedFields = LocalizedHitFields & { name: string };

/** One localized field, or undefined when the hit has nothing for that locale.
 *  `locale` is a plain string: it arrives from the page, not from the union. */
function localizedField(
	hit: NamedFields,
	prefix: 'name' | 'description',
	locale: string
): string | undefined {
	const v = hit[`${prefix}_${locale}` as keyof LocalizedHitFields];
	return typeof v === 'string' && v ? v : undefined;
}

/** Display name for a hit in the active locale, falling back to canonical. */
export function localizedName(hit: NamedFields, locale: string): string {
	return localizedField(hit, 'name', locale) ?? hit.name;
}

/** The name of a planet's star in `locale`, else its global one. */
export function planetHostName(hit: PlanetHit, locale: string): string {
	const v = (hit as PlanetHit & Record<string, unknown>)[`host_name_${locale}`];
	return typeof v === 'string' && v ? v : hit.host_name;
}

/** Localized Wikidata description for a hit, or undefined. Falls back to
 *  English when the active locale has no description. */
export function localizedDescription(hit: SearchHit, locale: string): string | undefined {
	return localizedField(hit, 'description', locale) ?? localizedField(hit, 'description', 'en');
}

/** URL for the dropdown thumbnail, or undefined when the hit has no image. */
export function thumbnailUrl(hit: SearchHit): string | undefined {
	const t = hit.thumbnail;
	if (!t) return undefined;
	return pickedThumbnailUrl(t);
}
