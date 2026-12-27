/**
 * Server-side SEO meta for a content page.
 *
 * Runs only during SSR (crawlers, first paint) — see the `browser` guard in the
 * page loads. Shares the bundle-pair descriptors and loader with the client but
 * injects its own fetcher: the client fetch layer leans on module-singleton
 * caches, unsuited to a per-request server load.
 *
 * Fetches use the global `fetch` against an absolute URL, NOT the load's
 * `event.fetch`: in dev the data path (`/data/...`) collides with the
 * `[type]/[id]` route, and event.fetch dispatches it to the router (returning
 * HTML) instead of the vite proxy. A real network request to the origin hits
 * the proxy in dev and the CDN in prod.
 *
 * A page of the sitemap reads its record from the site's own static assets
 * instead: one file of a few KB in place of buckets of a few MB, whose parsing
 * was most of the Worker's CPU time (`scripts/seo-pages.mjs`).
 *
 * Nothing here comes from the name in the request path: a subject the export
 * does not hold is a 404, and its name is the export's, in the language of the
 * request. The canonical link is built from that name too, so a made-up URL
 * cannot put its own words on this site.
 */

import { error, redirect } from '@sveltejs/kit';
import * as m from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/host.ts';
import { dataBase, imagesBase, tilesBase } from '#lib/fetch/data-base.ts';
import { extractEmbeddedImageMetadata, smallestRasterVariant } from '#lib/fetch/objects/images.ts';
import {
	FEATURE_BUNDLES,
	GROUP_BUNDLES,
	loadBundlePair,
	OBJECT_BUNDLES,
	type BundleMetadata,
	type BundlePair,
	type BundlePairDescriptor
} from '#lib/fetch/bundle-pair.ts';
import { heroImage, withGalaxyHero } from '#lib/fetch/objects/galleries.ts';
import { shortCount } from '#lib/about/about-figures.ts';
import { diameterKmFromH } from '#lib/math/h-magnitude.ts';
import { formatKm } from '#lib/format/distance.ts';
import { discoveryRecord } from '#lib/format/discovery-record.ts';
import { localName } from '#lib/format/name.ts';
import type {
	EntityRef,
	GlobalObjectData,
	LocalizedObjectData,
	ObjectImage
} from '#lib/fetch/objects/object-data.ts';
import type { GlobalGroupData, LocalizedGroupData } from '#lib/fetch/groups/details.ts';
import {
	featureBucketKey,
	type FeatureGlobalData,
	type FeatureLocalizedData
} from '#lib/fetch/nomenclature/details.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { loadNomenclature } from '#lib/fetch/nomenclature/fetch.ts';
import { gunzip, gunzipJson } from '#lib/fetch/gz.ts';
import { bodyHref, featureHref, groupHref, planetHref } from '#lib/state/page-href.ts';
import { groupPageName, objectPageName } from '#lib/state/page-name.ts';
import { Container } from '#lib/fetch/extrasolar/container.ts';
import {
	EXTRASOLAR_FORMAT,
	ExtrasolarStaleError,
	GALAXY_TREE,
	extrasolarAllowed,
	extrasolarPath,
	type ExtrasolarMetadata
} from '#lib/fetch/extrasolar/files.ts';
import { findFigure, figurePageName } from '#lib/fetch/extrasolar/figures.ts';
import { extrasolarObjectId, planetObjectId } from '#lib/fetch/extrasolar/ids.ts';
import type { SkyCultureFile } from '#lib/fetch/extrasolar/skycultures.ts';
import { SKY_CULTURE_SLUG_PREFIX } from '#lib/fetch/groups/registry.ts';
import { ExtrasolarLookup } from '#lib/fetch/extrasolar/lookup.ts';
import { galaxyHero, isGalaxy, type GalaxyHero } from '#lib/fetch/extrasolar/galaxies.ts';
import { isNebula } from '#lib/fetch/extrasolar/nebulae.ts';
import { PlanetCatalogue } from '#lib/fetch/extrasolar/planets.ts';

/** Localized shapes share this description source (object + group bundles).
 *  `description` is the CC0 Wikidata short description — the Wikipedia extract
 *  is deliberately absent here (CC BY-SA, no credit surface in a card). */
type Describable = { description?: string } | null;

export interface SeoMeta {
	title: string;
	description: string;
	/** Absolute canonical URL. */
	canonical: string;
	/** Absolute OG image URL, when the object has one. */
	image?: string;
	/** A clip for the cards that play one: H.264, which every client decodes. */
	video?: { url: string; width: number; height: number };
	ogType: 'website' | 'article';
}

/** What this file reads of an image. */
type SeoImage = Pick<ObjectImage, 'file' | 'kind' | 'attr' | 'variants' | 'url' | 'survey'>;

// What this file reads of each bundle entry. A page record carries these
// fields alone, so `export/seo_pages.py` keeps the same lists.
type SeoObjectGlobal = Pick<
	GlobalObjectData,
	'name' | 'type' | 'parent_name' | 'discovery_year'
> & {
	images?: SeoImage[];
	sbdb?: Pick<
		NonNullable<GlobalObjectData['sbdb']>,
		'class' | 'first_obs' | 'diameter' | 'H' | 'spec_B' | 'spec_T'
	>;
	mpc_discovery?: Pick<NonNullable<GlobalObjectData['mpc_discovery']>, 'date' | 'discoverers'>;
	wikidata?: Pick<NonNullable<GlobalObjectData['wikidata']>, 'discovery_date' | 'launch_date'>;
	celestrak?: Pick<
		NonNullable<GlobalObjectData['celestrak']>,
		'object_type' | 'launch_date' | 'orbit_center'
	>;
	part_of_mission?: Pick<NonNullable<GlobalObjectData['part_of_mission']>, 'name' | 'primary_id'>;
	mission?: Pick<NonNullable<GlobalObjectData['mission']>, 'name' | 'primary_id'>;
};
type SeoObjectLocalized = Pick<
	LocalizedObjectData,
	'name' | 'description' | 'parent_name' | 'link_names'
> & {
	discoverers?: Pick<EntityRef, 'name'>[];
};
type SeoGroupGlobal = {
	images?: SeoImage[];
	galleries?: { images?: SeoImage[] }[];
	home_figure?: GlobalGroupData['home_figure'];
};
type SeoGroupLocalized = Pick<LocalizedGroupData, 'name' | 'description'>;
// `group` is not in a record: a feature that has one has no page.
type SeoFeatureGlobal = Pick<FeatureGlobalData, 'origin' | 'group'> & { images?: SeoImage[] };
type SeoFeatureLocalized = Pick<FeatureLocalizedData, 'description'>;

/** The credit metadata an image embeds. */
type ImageCreditMeta = { license?: { name?: string }; artist?: string | Record<string, string> };

/**
 * A page's record, which the build writes into the site's static assets for
 * each page of the sitemap. Any other page reads the bundles.
 */
interface SeoPage<G, L> {
	/** `images` version token of the export the record comes from. */
	v?: string;
	global: G | null;
	localized: Record<string, L>;
	/** Of the card images that need a credit, by file. */
	credits: Record<string, ImageCreditMeta>;
	/** Features only: the page's name, by language. */
	names?: Record<string, string>;
}

/** Reads a file of the site's static assets; null where the platform has none. */
let readAsset: ((path: string) => Promise<Response>) | null = null;

/** Point the lookups at the site's static assets, which hold the page records. */
export function configureSeoPages(read: ((path: string) => Promise<Response>) | null): void {
	readAsset = read;
}

async function readRecord<T>(key: string): Promise<T | null> {
	if (!readAsset) return null;
	const res = await readAsset(`/_seo/${key}.json`);
	return res.ok ? ((await res.json()) as T) : null;
}

const readSeoPage = <G, L>(key: string) => readRecord<SeoPage<G, L>>(key);

/** Where a card image resolves: its URL, and its credit when it needs one. */
interface CardSource {
	/** The request the meta is for. */
	url: URL;
	lang: string;
	/** `images` version token. */
	imagesVersion: string | undefined;
	/** Null when the credit cannot be read. */
	credit: (image: SeoImage) => Promise<string | null>;
}

/** A page's bundle entries, and where its card image resolves. */
interface SeoSubject<G, L> extends BundlePair<G, L> {
	cards: CardSource;
}

function pageSubject<G, L>(page: SeoPage<G, L>, url: URL): SeoSubject<G, L> {
	const lang = getLocale();
	return {
		global: page.global,
		localized: page.localized[lang] ?? null,
		cards: {
			url,
			lang,
			imagesVersion: page.v,
			credit: async (image) => {
				const meta = page.credits[image.file];
				return meta ? buildCredit(meta, lang) : null;
			}
		}
	};
}

// OG images want ~1200px; prefer the medium bucket, fall back either way.
const OG_LABELS = ['m', 'xl', 's'] as const;

const DESCRIPTION_MAX = 200;

/** Longest wait for all the files of one page: a slow origin costs the page
 *  its meta, not its response. */
const LOOKUP_TIMEOUT_MS = 5_000;

/** The export as one page lookup reads it. */
interface SeoExport {
	/** The request the lookup is for. */
	url: URL;
	/** Absolute root of the data. */
	base: string;
	meta: BundleMetadata;
	/** Language of the request, as `hooks.server.ts` resolved it. A crawler
	 *  that states none reads English. */
	lang: string;
	/** Ends every fetch of the lookup at its one deadline. */
	signal: AbortSignal;
}

/** One file of the export. Null when the export does not have it; throws when
 *  it cannot be read, which says nothing about what the export holds. */
async function fetchExport(url: string, signal: AbortSignal): Promise<Response | null> {
	const res = await fetch(url, { signal });
	if (res.status === 404) return null;
	if (!res.ok) throw new Error(`${url} returned ${res.status} ${res.statusText}`);
	return res;
}

/** Absolute for a cross-origin CDN base; else resolved against the request. */
function absolutize(url: string, origin: string): string {
	return /^https?:\/\//i.test(url) ? url : `${origin}${url}`;
}

/** The absolute address of an app path. On the server, `$app/paths` gives a
 *  path relative to the request. */
function absoluteHref(href: string, url: URL): string {
	return new URL(href, url).href;
}

async function openExport(url: URL): Promise<SeoExport> {
	const signal = AbortSignal.timeout(LOOKUP_TIMEOUT_MS);
	const base = absolutize(dataBase(), url.origin);
	const res = await fetchExport(`${base}/v1/metadata.json`, signal);
	if (!res) throw new Error(`${base}/v1/metadata.json is missing`);
	return { url, base, meta: (await res.json()) as BundleMetadata, lang: getLocale(), signal };
}

function exportCards(exp: SeoExport): CardSource {
	return {
		url: exp.url,
		lang: exp.lang,
		imagesVersion: exp.meta.versions?.images,
		credit: (image) => fetchImageCredit(image, exp)
	};
}

function versioned(url: string, token: string | undefined): string {
	return token ? `${url}?v=${token}` : url;
}

interface OgPick {
	url: string;
	image: SeoImage;
	attr: 'free' | 'credit';
}

// Longest artist string inlined into a card credit before we truncate it.
const CREDIT_ARTIST_MAX = 60;

// Prefer attribution-free images; fall back to a credit-tier image, which the
// caller must attribute in the description. `other` (uncreditable) is skipped.
// Keeps ingest rank order; prefers photo over logo.
function pickOgImage(images: SeoImage[] | undefined, cards: CardSource): OgPick | undefined {
	const pick = (tier: 'free' | 'credit') =>
		images?.find((i) => i.kind === 'photo' && i.attr === tier) ??
		images?.find((i) => i.kind === 'logo' && i.attr === tier);
	const img = pick('free') ?? pick('credit');
	if (img?.attr !== 'free' && img?.attr !== 'credit') return undefined;
	for (const label of OG_LABELS) {
		const ext = img.variants[label];
		if (!ext) continue;
		const path = `/v1/images/${encodeURIComponent(img.file)}/${label}.${ext}`;
		const url = img.url ?? versioned(`${imagesBase()}${path}`, cards.imagesVersion);
		return { url: absolutize(url, cards.url.origin), image: img, attr: img.attr };
	}
	return undefined;
}

function pickLocale(
	v: string | Record<string, string> | undefined,
	lang: string
): string | undefined {
	if (!v || typeof v === 'string') return v || undefined;
	return v[lang] ?? v.en ?? Object.values(v)[0];
}

/** Front-loadable credit for a `credit`-tier card image, or null when the
 *  author is missing — a license name alone can't attribute it. */
function buildCredit(meta: ImageCreditMeta, lang: string): string | null {
	const license = meta.license?.name;
	const artistRaw = pickLocale(meta.artist, lang);
	if (!license || !artistRaw) return null;
	const artist = truncate(stripHtml(artistRaw), CREDIT_ARTIST_MAX);
	return artist ? `Image: ${artist} (${license})` : null;
}

/** Fetch the chosen image's metadata and build its credit line.
 *
 * Metadata is embedded in the variants' EXIF; the imported helpers are pure
 * functions, so no client cache is touched. The sidecar fallback covers bundles
 * that couldn't embed. */
async function fetchImageCredit(image: SeoImage, exp: SeoExport): Promise<string | null> {
	const base = `${imagesBase()}/v1/images/${encodeURIComponent(image.file)}`;
	const file = (name: string) =>
		fetchExport(
			absolutize(versioned(`${base}/${name}`, exp.meta.versions?.images), exp.url.origin),
			exp.signal
		);
	const label = smallestRasterVariant(image.variants);
	if (label) {
		const res = await file(`${label}.${image.variants[label]}`);
		if (res) {
			const meta = extractEmbeddedImageMetadata(new Uint8Array(await res.arrayBuffer()));
			if (meta) return buildCredit(meta, exp.lang);
		}
	}
	const sidecar = await file('sidecar.json.gz');
	return sidecar ? buildCredit(await gunzipJson(sidecar), exp.lang) : null;
}

/** The credit of a picture served whole at `url`, from its EXIF. */
async function urlCredit(url: string, lang: string): Promise<string | null> {
	const res = await fetchExport(url, AbortSignal.timeout(LOOKUP_TIMEOUT_MS));
	const meta = res && extractEmbeddedImageMetadata(new Uint8Array(await res.arrayBuffer()));
	return meta ? buildCredit(meta, lang) : null;
}

/** Resolve the card image + description together: a `credit`-tier image is only
 *  used when we can front-load its attribution; otherwise it's dropped so the
 *  card degrades to no image rather than an uncredited one. */
async function resolveOgCard(
	images: SeoImage[] | undefined,
	baseDescription: string,
	cards: CardSource
): Promise<{ image?: string; description: string }> {
	const pick = pickOgImage(images, cards);
	if (!pick) return { description: baseDescription };
	if (pick.attr === 'free') return { image: pick.url, description: baseDescription };
	// An image whose credit cannot be read is one that cannot be credited. A
	// galaxy's survey picture may not exist: the pictures behind it stand.
	const credit = await (
		pick.image.url ? urlCredit(pick.url, cards.lang) : cards.credit(pick.image)
	).catch(() => null);
	if (!credit && pick.image.url) {
		return resolveOgCard(
			images?.filter((image) => image !== pick.image),
			baseDescription,
			cards
		);
	}
	if (!credit) return { description: baseDescription };
	return { image: pick.url, description: `${credit}. ${baseDescription}` };
}

// A single pass leaves a tag behind whenever one was nested inside another
// ("<<b>i>" collapses to "<i>"), so strip to a fixpoint.
function stripHtml(raw: string): string {
	let out = raw;
	let prev: string;
	do {
		prev = out;
		out = out.replace(/<[^>]*>/g, '');
	} while (out !== prev);
	return out.replace(/\s+/g, ' ').trim();
}

function truncate(text: string, max: number): string {
	if (text.length <= max) return text;
	const cut = text.slice(0, max);
	const lastSpace = cut.lastIndexOf(' ');
	return `${cut.slice(0, lastSpace > 0 ? lastSpace : max).trimEnd()}…`;
}

function cleanDescription(raw: string): string {
	return truncate(stripHtml(raw), DESCRIPTION_MAX);
}

// Wikidata short descriptions are sentence-case ("moon of Saturn"); capitalize
// at display like the sidebar (ObjectHeader) rather than mutate the source.
function ucfirst(s: string): string {
	return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

function genericDescription(name: string): string {
	return m.seo_generic_named({ name });
}

/** Group/feature description: the CC0 Wikidata short description or a generic
 *  line. The Wikipedia extract is deliberately absent (CC BY-SA, no card credit
 *  surface). Objects get richer treatment via {@link describeObject}. */
function describe(name: string, localized: Describable): string {
	const raw = localized?.description;
	if (raw) return ucfirst(cleanDescription(raw));
	return genericDescription(name);
}

// --- Auto-built descriptions for objects lacking a Wikidata short description ---
// Composed from exported physical/orbital data so the long tail (provisional
// asteroids, debris, uncatalogued moons) still gets a factual card line.

/** The year of an ISO-ish date string, none before the Common Era. */
function yearOf(date: string | undefined): string | undefined {
	return date?.match(/^\+?(\d{4})/)?.[1];
}

// Lead noun keyed on the coarse export `type`; small bodies refine via sbdb.class.
const TYPE_NOUN: Record<string, () => string> = {
	asteroid: m.seo_noun_asteroid,
	asteroid_main_belt: m.seo_noun_main_belt_asteroid,
	asteroid_inner: m.seo_noun_near_earth_asteroid,
	asteroid_trojan: m.seo_noun_jupiter_trojan,
	asteroid_centaur: m.seo_noun_centaur,
	asteroid_tno: m.seo_noun_trans_neptunian_object,
	comet: m.seo_noun_comet
};

// sbdb.class → noun, authoritative over `type` for the dynamical family.
const CLASS_NOUN: Record<string, () => string> = {
	MCA: m.seo_noun_mars_crossing_asteroid,
	IMB: m.seo_noun_main_belt_asteroid,
	MBA: m.seo_noun_main_belt_asteroid,
	OMB: m.seo_noun_main_belt_asteroid,
	APO: m.seo_noun_near_earth_asteroid,
	AMO: m.seo_noun_near_earth_asteroid,
	ATE: m.seo_noun_near_earth_asteroid,
	IEO: m.seo_noun_near_earth_asteroid,
	TJN: m.seo_noun_jupiter_trojan,
	CEN: m.seo_noun_centaur,
	TNO: m.seo_noun_trans_neptunian_object,
	COM: m.seo_noun_comet,
	HYA: m.seo_noun_comet,
	PAA: m.seo_noun_comet,
	JFC: m.seo_noun_comet,
	HTC: m.seo_noun_comet,
	ETC: m.seo_noun_comet,
	CTC: m.seo_noun_comet,
	PAR: m.seo_noun_comet,
	HYP: m.seo_noun_comet
};

const CELESTRAK_NOUN: Record<string, () => string> = {
	rocket_body: m.seo_noun_rocket_body,
	debris: m.seo_noun_orbital_debris,
	payload: m.seo_noun_satellite
};

// One clause for both units: the sentence says "across", the quantity says
// which unit it is across in, the way every panel does it.
function diameterClause(km: number): string {
	return m.seo_attr_diameter({ value: formatKm(km) });
}

function joinNames(names: string[]): string {
	if (names.length === 1) return names[0];
	if (names.length === 2) return m.seo_discoverers_two({ a: names[0], b: names[1] });
	return m.seo_discoverers_many({ first: names[0] });
}

function smallBodyDescription(
	global: SeoObjectGlobal,
	localized: SeoObjectLocalized | null
): string | null {
	const sbdb = global.sbdb;
	if (!sbdb) return null;
	const noun = (
		(sbdb.class && CLASS_NOUN[sbdb.class]) ||
		TYPE_NOUN[global.type] ||
		m.seo_noun_asteroid
	)();

	const { discovered, firstObserved, discoverers } = discoveryRecord(global, localized);
	const year = yearOf(discovered);
	const firstYear = yearOf(firstObserved);
	const who =
		typeof discoverers === 'string'
			? discoverers
			: discoverers && joinNames(discoverers.map((d) => d.name));
	const parts = [noun];
	if (year && who) parts[0] = m.seo_lead_discovered({ noun, year, who });
	else if (year) parts.push(m.seo_attr_discovered({ year }));
	else if (firstYear) parts[0] = m.seo_lead_first_observed({ noun, year: firstYear });

	const km = sbdb.diameter ?? (sbdb.H != null ? diameterKmFromH(sbdb.H) : undefined);
	if (km != null) parts.push(diameterClause(km));
	const spec = sbdb.spec_B ?? sbdb.spec_T;
	if (spec) parts.push(m.seo_attr_spectral_type({ spec }));
	return `${parts.join(', ')}.`;
}

function moonDescription(
	global: SeoObjectGlobal,
	localized: SeoObjectLocalized | null
): string | null {
	if (global.type !== 'moon') return null;
	const parent = localized?.parent_name ?? global.parent_name;
	const noun = parent ? m.seo_noun_moon_of({ parent }) : m.seo_noun_moon();
	return global.discovery_year != null
		? `${noun}, ${m.seo_attr_discovered({ year: String(global.discovery_year) })}.`
		: `${noun}.`;
}

function satelliteDescription(global: SeoObjectGlobal): string | null {
	const ct = global.celestrak;
	if (!ct) return null;
	const noun = (CELESTRAK_NOUN[ct.object_type ?? ''] ?? m.seo_noun_orbiting_object)();
	const year = yearOf(ct.launch_date);
	const parts = [year ? m.seo_lead_launched({ noun, year }) : noun];
	if (ct.orbit_center) parts.push(m.seo_attr_orbiting({ center: ucfirst(ct.orbit_center) }));
	return `${parts.join(', ')}.`;
}

function spacecraftDescription(
	global: SeoObjectGlobal,
	localized: SeoObjectLocalized | null
): string | null {
	if (global.type !== 'spacecraft') return null;
	const noun = m.seo_noun_spacecraft();
	const year = yearOf(global.wikidata?.launch_date);
	const parts = [year ? m.seo_lead_launched({ noun, year }) : noun];
	const link = global.part_of_mission ?? global.mission;
	const mission = link && (localized?.link_names?.[link.primary_id] ?? link.name);
	if (mission) parts.push(m.seo_attr_part_of_mission({ mission }));
	return `${parts.join(', ')}.`;
}

function dynamicObjectDescription(
	global: SeoObjectGlobal,
	localized: SeoObjectLocalized | null
): string | null {
	return (
		smallBodyDescription(global, localized) ??
		moonDescription(global, localized) ??
		satelliteDescription(global) ??
		spacecraftDescription(global, localized)
	);
}

/** Object description: Wikidata short description, else a factual line built from
 *  exported data, else the generic fallback. */
function describeObject(
	name: string,
	global: SeoObjectGlobal,
	localized: SeoObjectLocalized | null
): string {
	const raw = localized?.description;
	if (raw) return ucfirst(cleanDescription(raw));
	const dynamic = dynamicObjectDescription(global, localized);
	return dynamic ? cleanDescription(dynamic) : genericDescription(name);
}

/** Title from an object/collection name, matching the client's `<title>`. */
export function pageTitle(name: string): string {
	return name ? `${name} - Space Map` : 'Space Map';
}

/** Meta for a page with no subject of its own to describe: a title and
 *  canonical still make it shareable. `href` is the page's app path. */
export function minimalSeo(url: URL, href: string): SeoMeta {
	return {
		title: pageTitle(''),
		description: 'Space Map, an interactive 3D map of the solar system.',
		canonical: absoluteHref(href, url),
		ogType: 'website'
	};
}

/** Card image of the home page, in the site's static assets: 1200 by 630. */
const HOME_IMAGE = '/og-home.jpg';
const HOME_VIDEO = '/og-home.mp4';

/** Meta for the home page, which has the whole map for its subject. Its record
 *  has the number of objects; without one the card gives no number. */
export async function homeSeo(url: URL): Promise<SeoMeta> {
	const record = await readRecord<{ objects: number }>('home').catch((e) => {
		console.warn('[seo] home record not readable:', e);
		return null;
	});
	const count = record ? `${shortCount(record.objects)} ` : '';
	return {
		title: pageTitle(''),
		description: `A real-time, real-scale 3D map of the solar system and the Milky Way: ${count}mapped objects & locations, navigation, streetview, and more.`,
		canonical: absoluteHref('/', url),
		image: absoluteHref(HOME_IMAGE, url),
		video: { url: absoluteHref(HOME_VIDEO, url), width: 1280, height: 720 },
		ogType: 'website'
	};
}

/**
 * Meta for a page of the catalogue, from one of the loaders below. Answers
 * 404 when the export does not hold the subject, and a redirect when another
 * page stands in for its own. When the export cannot be
 * read the page opens all the same, on bare meta at `href`, its path with no
 * name: the app reports its own load, and the reader may reach the data where
 * the server did not.
 */
export async function catalogueSeo(
	lookup: Promise<SeoMeta | PageAlias | null>,
	url: URL,
	href: string
): Promise<SeoMeta> {
	let seo: SeoMeta | PageAlias | null;
	try {
		seo = await lookup;
	} catch (e) {
		console.warn(`[seo] ${url.pathname}: export not readable, bare meta:`, e);
		return minimalSeo(url, href);
	}
	if (!seo) error(404, 'Not found');
	if ('kind' in seo) redirect(301, seo.location);
	return seo;
}

/**
 * Both bundles holding `key`, per request: no shared cache.
 *
 * Metadata counts the buckets, so one that is not there is an export in the
 * middle of an upload. It throws: only a bucket that was read can say that a
 * key is not in it.
 */
function loadSeoPair<G, L>(
	exp: SeoExport,
	desc: BundlePairDescriptor,
	key: string
): Promise<BundlePair<G, L>> {
	return loadBundlePair<G, L>(desc, key, {
		meta: exp.meta,
		lang: exp.lang,
		fetchBundle: async (path, versionClass) => {
			const token = versionClass ? exp.meta.versions?.[versionClass] : undefined;
			const url = versioned(`${exp.base}${path}`, token);
			const res = await fetchExport(url, exp.signal);
			if (!res) throw new Error(`${url} is missing`);
			return gunzipJson(res);
		}
	});
}

type ObjectPair = BundlePair<GlobalObjectData, LocalizedObjectData>;

function loadObjectPair(exp: SeoExport, fileId: string): Promise<ObjectPair> {
	return loadSeoPair<GlobalObjectData, LocalizedObjectData>(exp, OBJECT_BUNDLES, fileId);
}

/** An object's subject from the bundles. */
async function exportObject(
	fileId: string,
	url: URL
): Promise<SeoSubject<GlobalObjectData, LocalizedObjectData>> {
	const exp = await openExport(url);
	return { ...(await loadObjectPair(exp, fileId)), cards: exportCards(exp) };
}

/** Build one object's meta. Null when the export holds no such object. */
export async function loadObjectSeo(fileId: string, url: URL): Promise<SeoMeta | null> {
	const page = await readSeoPage<SeoObjectGlobal, SeoObjectLocalized>(`o/${fileId}`);
	const own: SeoSubject<SeoObjectGlobal, SeoObjectLocalized> = page
		? pageSubject(page, url)
		: await exportObject(fileId, url);
	const { global, localized } = own;
	// An object with no global entry is unknown, whatever a stray localized
	// entry says.
	if (!global) return null;

	const name = objectPageName(own);
	const card = await resolveOgCard(
		global.images,
		describeObject(name, global, localized),
		own.cards
	);
	return {
		title: pageTitle(name),
		description: card.description,
		canonical: absoluteHref(bodyHref(fileId, name), url),
		image: card.image,
		ogType: 'article'
	};
}

/** The name the body's gazetteer gives the feature, or null when it lists no
 *  such feature. The detail bundles carry no name. */
async function featureName(
	exp: SeoExport,
	bodyId: string,
	featureId: FeatureId
): Promise<string | null> {
	const features = await loadNomenclature(bodyId, exp.lang, (path) =>
		fetchExport(
			versioned(`${exp.base}/v1/nomenclature/${path}`, exp.meta.versions?.nomenclature),
			exp.signal
		)
	);
	return features.find((f) => f.featureId === featureId)?.name ?? null;
}

/** A feature's subject and name from the bundles and the gazetteer. */
async function exportFeature(
	bodyId: string,
	featureId: FeatureId,
	url: URL
): Promise<[SeoSubject<FeatureGlobalData, FeatureLocalizedData>, string | null]> {
	const exp = await openExport(url);
	const [pair, name] = await Promise.all([
		loadSeoPair<FeatureGlobalData, FeatureLocalizedData>(
			exp,
			FEATURE_BUNDLES,
			featureBucketKey(bodyId, featureId)
		),
		featureName(exp, bodyId, featureId)
	]);
	return [{ ...pair, cards: exportCards(exp) }, name];
}

/** Meta for a surface-feature page (`/<type>/<id>/f/<featureId>/<name>`).
 *  Null when the body has no such feature, and an alias when the page of a
 *  group stands in for its own.
 *
 * Description order: the CC0 Wikidata short description, then the IAU
 * name-origin blurb — public-domain gazetteer text, and the one line that
 * actually distinguishes one anonymous crater from the next. The Wikipedia
 * extract stays out for the licensing reason noted above. */
export async function loadFeatureSeo(
	bodyId: string,
	featureId: FeatureId,
	url: URL
): Promise<SeoMeta | PageAlias | null> {
	const page = await readSeoPage<SeoFeatureGlobal, SeoFeatureLocalized>(`f/${bodyId}/${featureId}`);
	const [{ global, localized, cards }, name]: [
		SeoSubject<SeoFeatureGlobal, SeoFeatureLocalized>,
		string | null
	] = page
		? [pageSubject(page, url), page.names?.[getLocale()] ?? null]
		: await exportFeature(bodyId, featureId, url);
	if (global?.group) return aliasPage(featureHref(bodyId, featureId, '', global.group), url);
	if (name === null) {
		// In the bundles and not in the gazetteer: an export in the middle of an
		// upload, not an unknown feature.
		if (global) throw new Error(`no gazetteer entry for ${bodyId}:${featureId}`);
		return null;
	}

	const description = localized?.description
		? ucfirst(cleanDescription(localized.description))
		: global?.origin
			? cleanDescription(ucfirst(global.origin.replace(/\.?$/, '.')))
			: genericDescription(name);
	const card = await resolveOgCard(global?.images, description, cards);
	return {
		title: pageTitle(name),
		description: card.description,
		canonical: absoluteHref(featureHref(bodyId, featureId, name), url),
		image: card.image,
		ogType: 'article'
	};
}

async function exportGroup(
	slug: string,
	url: URL
): Promise<SeoSubject<GlobalGroupData, LocalizedGroupData>> {
	const exp = await openExport(url);
	const pair = await loadSeoPair<GlobalGroupData, LocalizedGroupData>(exp, GROUP_BUNDLES, slug);
	return { ...pair, cards: exportCards(exp) };
}

/** Meta for a /g/<slug> collection page, or null when the export holds no such
 *  collection. The display name lives in the localized bundle; the global
 *  bundle carries images. Group bundles are unversioned. */
export async function loadGroupSeo(slug: string, url: URL): Promise<SeoMeta | null> {
	const page = await readSeoPage<SeoGroupGlobal, SeoGroupLocalized>(`g/${slug}`);
	const { global, localized, cards }: SeoSubject<SeoGroupGlobal, SeoGroupLocalized> = page
		? pageSubject(page, url)
		: await exportGroup(slug, url);
	if (!global && !localized) return null;

	const name = groupPageName(slug, localized?.name);
	const lead = heroImage(global);
	const card = await resolveOgCard(lead ? [lead] : undefined, describe(name, localized), cards);
	return {
		title: pageTitle(name),
		description: card.description,
		canonical: absoluteHref(groupHref(slug, name), url),
		image: card.image,
		ogType: 'website'
	};
}

/**
 * Meta for the page of a figure of a sky culture, or null when the culture has
 * no such page. A constellation drawn by several cultures has one canonical
 * page, in its home culture, as the sitemap lists it.
 */
export async function loadFigureSeo(
	slug: string,
	segment: string,
	url: URL
): Promise<SeoMeta | null> {
	const key = slug.slice(SKY_CULTURE_SLUG_PREFIX.length);
	const files = requestFiles(url);
	const table = (await files.metadata()).skycultures;
	const entry = table?.cultures.find((culture) => culture.key === key);
	if (!table || !entry || !extrasolarAllowed(entry)) return null;
	const path = extrasolarPath(table.file, { key });
	const file = await gunzipJson<SkyCultureFile>(await files.response(path, table.token));
	if (file.token !== table.token) throw new ExtrasolarStaleError(path, file.token, table.token);
	const figure = findFigure(file, segment);
	if (!figure) return null;

	const name = figurePageName(figure, getLocale());
	const own = figure.description ? cleanDescription(figure.description) : genericDescription(name);
	const meta: SeoMeta = {
		title: pageTitle(name),
		description: own,
		canonical: absoluteHref(groupHref(slug, name, segment), url),
		ogType: 'website'
	};
	if (!figure.page) return meta;

	const page = await readSeoPage<SeoGroupGlobal, SeoGroupLocalized>(`g/${figure.page}`);
	const { global, localized, cards }: SeoSubject<SeoGroupGlobal, SeoGroupLocalized> = page
		? pageSubject(page, url)
		: await exportGroup(figure.page, url);
	const home = global?.home_figure;
	const lead = heroImage(global);
	const card = await resolveOgCard(lead ? [lead] : undefined, describe(name, localized), cards);
	return {
		...meta,
		description: card.description,
		canonical: home
			? absoluteHref(
					groupHref(
						`${SKY_CULTURE_SLUG_PREFIX}${home.culture}`,
						localized?.name ?? home.name ?? name,
						home.figure
					),
					url
				)
			: meta.canonical,
		image: card.image
	};
}

/** Another page that a request goes on to. */
interface PageAlias {
	kind: 'alias';
	location: string;
}

/** What the server render of an extrasolar page is: its meta, or where its
 *  alias goes. */
export type ExtrasolarPage = { kind: 'page'; seo: SeoMeta } | PageAlias;

/**
 * Meta for a page of the extrasolar catalogue, from one of the loaders below:
 * a 404 for a subject with no live page, a permanent redirect for an alias,
 * and bare meta at `href` when the export cannot be read.
 */
export async function extrasolarSeo(
	lookup: Promise<ExtrasolarPage | null>,
	url: URL,
	href: string
): Promise<SeoMeta> {
	let page: ExtrasolarPage | null;
	try {
		page = await lookup;
	} catch (e) {
		console.warn(`[seo] ${url.pathname}: extrasolar export not readable, bare meta:`, e);
		return minimalSeo(url, href);
	}
	if (!page) error(404, 'Not found');
	if (page.kind === 'alias') redirect(301, page.location);
	return page.seo;
}

/** The files of the extrasolar export as one request reads them. */
interface RequestFiles {
	metadata(): Promise<ExtrasolarMetadata>;
	response(path: string, token: string): Promise<Response>;
}

/**
 * The files of the extrasolar export for one request. The URLs are absolute
 * (see the top of this file), the fetches share one deadline, and
 * `metadata.json` is read once. A missing file throws, as an unreadable one
 * does: neither says what the export holds.
 */
function requestFiles(url: URL): RequestFiles {
	const signal = AbortSignal.timeout(LOOKUP_TIMEOUT_MS);
	const base = `${absolutize(tilesBase(), url.origin)}/v1/x`;
	let metadata: Promise<ExtrasolarMetadata> | null = null;
	return {
		metadata: () =>
			(metadata ??= (async () => {
				const res = await fetchExport(`${base}/metadata.json`, signal);
				if (!res) throw new Error(`${base}/metadata.json is missing`);
				const meta = (await res.json()) as ExtrasolarMetadata;
				if (meta.format !== EXTRASOLAR_FORMAT) throw new Error(`extrasolar format ${meta.format}`);
				return meta;
			})()),
		response: async (path, token) => {
			const res = await fetchExport(`${base}/${path}?v=${token}`, signal);
			if (!res) throw new Error(`${base}/${path} is missing`);
			return res;
		}
	};
}

/** The lookup of the client over one request's files, with its own caches. A
 *  file from another export throws. */
function requestLookup(files: RequestFiles): ExtrasolarLookup {
	return new ExtrasolarLookup(
		{
			metadata: files.metadata,
			file: async (path, token) => {
				const file = new Container(await gunzip(await files.response(path, token)).arrayBuffer());
				if (file.token !== token) throw new ExtrasolarStaleError(path, file.token, token);
				return file;
			},
			allowed: extrasolarAllowed
		},
		{ tiles: 4, results: 4 }
	);
}

/** The planet files of one request, as the client reads them. */
function requestPlanets(url: URL): PlanetCatalogue {
	const files = requestFiles(url);
	return new PlanetCatalogue(
		{
			metadata: files.metadata,
			json: async <T extends { token: string }>(path: string, token: string) => {
				const value = await gunzipJson<T>(await files.response(path, token));
				if (value.token !== token) throw new ExtrasolarStaleError(path, value.token, token);
				return value;
			},
			allowed: extrasolarAllowed
		},
		1
	);
}

function starDescription(name: string): string {
	return m.seo_star_description({ name });
}

function galaxyDescription(name: string): string {
	return m.seo_galaxy_description({ name });
}

function nebulaDescription(name: string): string {
	return m.seo_nebula_description({ name });
}

/** Where an alias goes: the live page, with its query and the request's. */
export function aliasPage(href: string, url: URL): PageAlias {
	const to = new URL(href, url);
	const query = [to.search, url.search].map((part) => part.slice(1)).filter(Boolean);
	const search = query.length ? `?${query.join('&')}` : '';
	return { kind: 'alias', location: `${to.pathname}${search}` };
}

/**
 * A star page's meta from its Metadata row and its object entry, or the page
 * its alias goes to. Null when the export has no live row for the ID: a 404.
 * Throws when the extrasolar export cannot be read. Without the object bundles
 * the Metadata row alone gives the meta.
 */
export async function loadStarSeo(idText: string, url: URL): Promise<ExtrasolarPage | null> {
	const files = requestFiles(url);
	const found = await requestLookup(files).live(idText, { data: false });
	if (found.kind !== 'live') return null;
	const { id, metadata } = found.record;
	const fileId = extrasolarObjectId(id);
	if (String(id) !== idText) {
		return aliasPage(absoluteHref(bodyHref(fileId, metadata.name ?? ''), url), url);
	}
	const galaxy = isGalaxy(found.record);
	const meta = await entryMeta(
		metadata.object ? fileId : null,
		metadata.name ?? '',
		galaxy ? galaxyDescription : isNebula(found.record) ? nebulaDescription : starDescription,
		url,
		{ hero: galaxy ? galaxyHero((await files.metadata()).trees[GALAXY_TREE]?.image, id) : null }
	);
	return {
		kind: 'page',
		seo: {
			title: pageTitle(meta.name),
			description: meta.description,
			canonical: absoluteHref(bodyHref(fileId, meta.name), url),
			image: meta.image,
			ogType: 'article'
		}
	};
}

/**
 * The meta of a star or a planet page. With an object entry (`fileId`), it
 * takes its name and its card image from it, as a body does, and with
 * `wikidataDescription` the Wikidata description in the reader's language.
 * Else `name`, and the description that `describe` writes. Without the object
 * bundles the entry is left out. A galaxy's survey picture (`hero`) joins the
 * entry's pictures.
 */
async function entryMeta(
	fileId: string | null,
	name: string,
	describe: (name: string) => string,
	url: URL,
	{
		wikidataDescription = true,
		hero = null
	}: { wikidataDescription?: boolean; hero?: GalaxyHero | null } = {}
): Promise<{ name: string; description: string; image?: string }> {
	const entry = fileId
		? await entrySubject(fileId, url).catch((e: unknown) => {
				console.warn(`[seo] ${url.pathname}: object bundles not readable:`, e);
				return null;
			})
		: null;
	const own = entry?.localized?.name ?? name;
	const description =
		wikidataDescription && entry?.localized?.description
			? ucfirst(cleanDescription(entry.localized.description))
			: describe(own);
	if (!entry && !hero) return { name: own, description };
	// The survey picture has its own URL and credit. It reads no bundle.
	const cards: CardSource = entry?.cards ?? {
		url,
		lang: getLocale(),
		imagesVersion: undefined,
		credit: async () => null
	};
	const images = withGalaxyHero<SeoImage>(entry?.global?.images, hero);
	return { name: own, ...(await resolveOgCard(images, description, cards)) };
}

/** An extrasolar object entry from its page record, else from the bundles. */
async function entrySubject(
	fileId: string,
	url: URL
): Promise<SeoSubject<SeoObjectGlobal, SeoObjectLocalized>> {
	const page = await readSeoPage<SeoObjectGlobal, SeoObjectLocalized>(`o/${fileId}`);
	return page ? pageSubject(page, url) : exportObject(fileId, url);
}

/**
 * A planet page's meta from its system file, found through the planet index,
 * and its object entry, or the page of the live planet an alias names, maybe
 * on another host. Null when the host has no planet of that number: a 404.
 * Throws when the extrasolar export cannot be read.
 */
export async function loadPlanetSeo(
	host: number,
	n: number,
	url: URL
): Promise<ExtrasolarPage | null> {
	const found = await requestPlanets(url).planet(host, n);
	if (!found) return null;
	const { planet, system } = found;
	if (planet.host !== host || planet.number !== n) {
		return aliasPage(
			absoluteHref(planetHref(planet.host, planet.number, localName(planet)), url),
			url
		);
	}
	const star = system.hosts.find((h) => h.id === planet.host);
	const hostName = (star && localName(star)) ?? '';
	// Wikidata describes nearly every planet as "extrasolar planet"; the
	// sentence names its star.
	const meta = await entryMeta(
		planet.object ? planetObjectId(planet.host, planet.number) : null,
		localName(planet),
		(name) => m.seo_planet_description({ name, host: hostName }),
		url,
		{ wikidataDescription: false }
	);
	return {
		kind: 'page',
		seo: {
			title: pageTitle(meta.name),
			description: meta.description,
			canonical: absoluteHref(planetHref(planet.host, planet.number, meta.name), url),
			image: meta.image,
			ogType: 'article'
		}
	};
}
