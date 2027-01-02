/**
 * Per-group detail bundle loader: global + (optionally) localized, same
 * hash-bucketing scheme as object bundles (sha256-first-4-bytes % N).
 */

import { getLocale } from '#lib/host.ts';
import {
	fetchBundlePair,
	GROUP_BUNDLES,
	prefetchBundlePair,
	type BundlePair
} from '#lib/fetch/bundle-pair.ts';
import type {
	CitedWork,
	EntityRef,
	ImageGalleryData,
	NotableMemberEntry,
	ObjectImage
} from '#lib/fetch/objects/object-data.ts';
import type { FeatureSource } from '#lib/fetch/nomenclature/details.ts';
import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { isExtrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';
import type { StarChartPicture } from '#lib/fetch/objects/galleries.ts';
import type { GroupCategory, GroupType, OrganizationRole, SatelliteCategory } from './registry';

export type { NotableMemberEntry };

export interface LaunchSiteEntry extends EntityRef {
	n: number;
}

export interface ConstellationEntry extends EntityRef {
	n: number;
}

/** One GCAT launch-vehicle variant (e.g. "Atlas V 551") with its launch tally
 *  and physical specs from lv.tsv. Specs are present only when GCAT records them. */
export interface LaunchVehicleVariant {
	name: string;
	/** Distinct launches flown by this variant. */
	n: number;
	launch_mass_t?: number;
	leo_capacity_kg?: number;
	gto_capacity_kg?: number;
	thrust_kn?: number;
	length_m?: number;
	/** The craft body within `length_m`, booms excluded; absent ⇒ the same. */
	body_length_m?: number;
	diameter_m?: number;
}

/** One GCAT place inside a SATCAT launch range, with its own point and pads.
 *  A range is not one place — the Eastern Range spans Canaveral, Kennedy and
 *  the commercial pads — so there is no range-level coordinate to fall back on. */
export interface GcatSite {
	/** GCAT unified site code, e.g. "CC", "KSC". */
	code: string;
	name?: string;
	/** Wikidata entity, where one was matched. */
	qid?: string;
	lat?: number;
	lon?: number;
	/** GCAT's stated uncertainty on the site point; coarse even at 0.05°. */
	error_deg?: number;
	/** Distinct launches from this place; sums to the range's launch_count. */
	launches: number;
	pads?: GcatPad[];
}

export interface GcatPad {
	/** GCAT launch-point code, e.g. "LC39A" — the chart's row label. */
	code: string;
	name: string;
	/** The name with the place it sits in trimmed off its tail, where that
	 *  leaves anything — the page holding it already says where it is. */
	label?: string;
	lat: number;
	lon: number;
	/** Distinct launches from this pad. Zero is common and real. */
	launches: number;
	/** The pad as a surface feature of Earth. */
	feature_id: FeatureId;
	qid?: string;
}

export interface ReusableVehicle {
	/** Vehicle id, also the display label (Shuttle orbiter / Falcon core serial). */
	name: string;
	/** Flights flown by this individual vehicle. */
	n: number;
	first_flight?: string;
	last_flight?: string;
}

/** One landform family: its constants key, its feature total, and the `ft-`
 *  slugs it holds (most-populated type first). */
export interface FeatureFamily {
	key: string;
	/** A name of its own, where the key does not give one. */
	name?: string;
	n: number;
	types: string[];
}

export interface CultureText {
	text: string;
	distribution: string;
	credit: ExtrasolarCredit;
	/** The text in the languages that Stellarium translates it to. */
	translations?: Record<string, string>;
	/** Who wrote `translations`. */
	translation_credit?: ExtrasolarCredit;
}

/** The member of a kind page with the most or the least of a value. `value`
 *  is in the unit of `record` (export-format/groups.md). */
export interface GroupRecord {
	record: string;
	primary_id: string;
	name: string;
	value: number;
	/** The compact-object page: the family of a `nearest` record. */
	family?: string;
}

export interface GlobalGroupData {
	slug: string;
	type: GroupType;
	applies_to: GroupCategory;
	member_count: number;
	/** Earth-orbiter groups only: the `cat-` slug the breadcrumb climbs to.
	 *  `applies_to` can't say — satellites and debris share it. */
	parent_category?: string;
	/** Star, planet, galaxy and nebula families only: the families that
	 *  contain this one. The breadcrumb climbs to the first. A top family names
	 *  `cat-stars`, `cat-planets`, `cat-galaxies` or `cat-nebulae` here. */
	parent_families?: string[];
	/** Star family pages: the root family of the page's tree, `classification`
	 *  or `compact-object`. */
	family_tree?: string;
	/** Culture pages and figure pages: the page above this one. */
	parent_group?: string;
	/** Culture pages: the culture's own text. Figure pages: the figure's. Its
	 *  licence decides which hosts may show it. */
	culture_text?: CultureText;
	/** Constellation data: the figure whose URL is the page of this constellation. */
	home_figure?: { culture: string; figure: string; name: string | null };
	/** Figure pages: the culture that draws the figure, built in the browser. */
	figure_credit?: ExtrasolarCredit;
	/** Figure pages: the figure has places in the sky, so a chart can draw it. */
	star_chart?: StarChartPicture;
	/** Star families only: the stars that only an estimate puts in the
	 *  family, of `member_count`. */
	estimated_star_count?: number;
	/** The Stars page: the stars with a catalogued family. */
	published_star_count?: number;
	/** The Stars page: the star with an entry and the largest radius. */
	largest_star?: { primary_id: string; name: string; radius_sun: number };
	/** Planet families only: the planets whose family needs an estimated
	 *  value, of `member_count`. */
	estimated_planet_count?: number;
	/** Galaxy families only: the galaxies that only an estimate (Galaxy Zoo
	 *  DESI) puts in the family, of `member_count`. */
	estimated_galaxy_count?: number;
	/** Compact, galaxy and nebula kind pages: the members that hold a
	 *  record, most telling first. */
	records?: GroupRecord[];
	/** Organization-only: role tags (operator and/or manufacturer) for badges. */
	roles?: OrganizationRole[];
	/** IAU-named members; present (when > 0) on asteroid orbit_class groups and the Asteroids category. */
	named_count?: number;
	wikidata_qid?: string;
	/** Fallback external URL when a group has no Wikidata QID. */
	url?: string;
	/** Wikidata P856 — official site. */
	website?: string;
	/** Constellation-only: CelesTrak-style top-level use cases (communications, navigation, …). */
	categories?: SatelliteCategory[];
	/** Launches per year across SATCAT members, sorted by year ascending. */
	launch_histogram?: Record<string, number>;
	/** Rockets and lv- only: the launches of ``launch_histogram`` that failed. */
	failure_histogram?: Record<string, number>;
	/** Earliest SATCAT ``launch_date`` across members (ISO date string, precision may vary). */
	first_launch_date?: string;
	/** Members with ``ops_status`` operational/partial/extended and no decay. On
	 *  Rockets, the families that flew in the last two calendar years. */
	active_count?: number;
	/** Members with a SATCAT decay_date. */
	decayed_count?: number;
	/** Launch-vehicle only: distinct GCAT launches (deduped by launch_tag). For lv-
	 *  groups ``launch_histogram`` / ``first_launch_date`` come from the launchlog
	 *  (the full history), not just the spent stages still catalogued in orbit. */
	launch_count?: number;
	/** Launch-vehicle only: payload rows across all launches (many per launch). */
	payload_count?: number;
	/** Launch-vehicle only: the payloads with a page, which the Payloads tab lists. */
	payload_page_count?: number;
	/** Launch-vehicle only: launches with a successful outcome (GCAT Launch_Code). */
	success_count?: number;
	/** Launch-vehicle only: launches with a failure outcome. */
	failure_count?: number;
	/** Launch-vehicle only: latest launch date (ISO string). */
	last_launch_date?: string;
	/** Launch-vehicle only: per-variant breakdown, most-launched first, with GCAT specs. */
	variants?: LaunchVehicleVariant[];
	/** Launch-vehicle only: top individual reusable vehicles (orbiters/boosters) by flights. */
	reusable_vehicles?: ReusableVehicle[];
	/** Launch-site only: the GCAT places this range covers, busiest first. */
	gcat_sites?: GcatSite[];
	/** Launch-site only: pads GCAT lists across the range, including unplaced ones. */
	pad_count?: number;
	/** Discoveries per year across SBDB members (orbit_class / NEO / PHA): the MPC's date, else
	 *  Wikidata's, else the first observation. */
	discovery_histogram?: Record<string, number>;
	/** Discoveries listed below the histogram rather than counted in it,
	 *  earliest first: Uranus, Neptune and the comets seen before the Common Era,
	 *  which would stretch its axis. */
	listed_discoveries?: { id: string; name: string; year: number }[];
	/** Biggest member by diameter; absent when nothing has a measured size.
	 *  The export links the Object.id (`object`). A bare `spkid` needs the
	 *  prefix: group bundles are unversioned, so a cached one can be older. */
	largest_body?: {
		name: string;
		diameter_km: number;
		primary_type: 'spkid' | 'object';
		primary_id: string;
	};
	/** PHA subset of this orbit_class group; absent on flag-pha (self-link suppressed) and when zero. */
	pha?: { n: number; primary_type: 'group'; primary_id: 'flag-pha' };
	/** Top 20 members picked at export time (image/sitelinks/diameter rank); small-body groups only. */
	notable_members?: NotableMemberEntry[];
	/** Probes sent to anything in this collection, latest arrival first, each
	 *  carrying the members it reached. Small-body classes, the Asteroids and
	 *  Comets roll-ups over them, the NEO/PHA flags and split-comet families. */
	probes?: NotableMemberEntry[];
	/** Present iff `probes` is. */
	probe_count?: number;
	/** Moons category only: moons per planet/dwarf host, ordered by heliocentric
	 *  distance. Drives the moons-per-planet bar chart. */
	moon_counts?: { name: string; primary_type: 'object'; primary_id: string; n: number }[];
	/** Probes category only: probes sent per target, most-visited first, ties by
	 *  sitelink count. The Sun-Earth libration points have no object of their
	 *  own, so those rows point at their `class-` collection instead. */
	probe_targets?: {
		name: string;
		primary_type?: 'object' | 'group';
		primary_id?: string;
		n: number;
	}[];
	/** Feature-type only: distinct bodies carrying this feature type. Also set on
	 *  the Surface Features category, where it counts bodies across every type. */
	body_count?: number;
	/** Surface Features category only: feature types with at least one feature
	 *  (its child chips). Marks the page whose members are features. */
	feature_type_count?: number;
	/** Surface Features category only: the curated landform families its type
	 *  chips group into, in the export's narrative order. */
	feature_families?: FeatureFamily[];
	/** Surface Features category only: features per name etymology (IAU
	 *  `ethnicity`), most-named first, capped at the top 60. */
	naming_origins?: { name: string; n: number }[];
	/** Feature-type only: features of this type per body, most first — every body
	 *  it appears on, uncapped (the gazetteer covers ~50). Shares the
	 *  ``moon_counts`` row shape; both drive CountPerBodyChart. */
	feature_bodies?: { name: string; primary_type: 'object'; primary_id: string; n: number }[];
	/** Feature-type only: biggest example by IAU diameter; routes to the feature. */
	largest_feature?: {
		name: string;
		diameter_km: number;
		primary_type: string;
		primary_id: string;
		secondary_type: 'feature';
		secondary_id: string;
	};
	/** Feature-type only: who lists its features. */
	source?: FeatureSource;
	/** Feature-type only: earliest / latest IAU name approval (ISO date strings). */
	first_approval_date?: string;
	last_approval_date?: string;
	/** Feature-type only: IAU name approvals per year, sorted ascending. */
	approval_histogram?: Record<string, number>;
	/** Mission groups: focus redirect to the primary probe, see `leadMemberId`. */
	primary?: { primary_type: 'object'; primary_id: string };
	/** Wikidata P571 — programme/operator inception (ISO date string). */
	inception?: string;
	/** Wikidata P576 — programme dissolution (ISO date string). */
	dissolved?: string;
	/** Earth orbit zones: typical perigee of the population, in km. */
	median_perigee_km?: number;
	/** Small-body flags: typical Earth MOID, in AU. */
	median_moid_au?: number;
	/** Feature types: typical diameter of the landform, in km. Absent when too
	 *  few members carry a measured one (albedo features). */
	median_diameter_km?: number;
	/** Planets (the Solar System's only) / Dwarf planets categories: moons
	 *  hosted across the category. */
	moon_total?: number;
	/** Planets only: the eight of the Solar System in heliocentric order, with
	 *  the lineup fields. Their localized names are in `notable_member_names`. */
	solar_members?: NotableMemberEntry[];
	/** Launch vehicles only: the best-known spacecraft it launched. Their
	 *  localized names are in `notable_member_names`. */
	notable_payloads?: NotableMemberEntry[];
	/** Spacecraft page only: the craft of its lineup. */
	craft_members?: NotableMemberEntry[];
	/** Spacecraft page only: the rocket bundles of its lineup. */
	craft_rockets?: string[];
	/** Planets only: 8. */
	solar_member_count?: number;
	/** Planets only: the exoplanets of the IAU class planet. */
	exoplanet_count?: number;
	/** Planets only: the largest measured radius of any planet. */
	largest_planet?: PlanetRecord & { radius_earth: number };
	/** Planets only: the exoplanet with the earliest discovery year. */
	first_exoplanet?: PlanetRecord & { discovery_year: number };
	/** Star Systems only: the systems of three or more stars. */
	multiple_star_system_count?: number;
	/** Planetary Systems only: the systems of two or more planets. */
	multi_planet_system_count?: number;
	/** Star Systems only: the system of the most stars. */
	most_stars_system?: PlanetRecord & { stars: number };
	/** Planetary Systems only: the exoplanet host with the most planets. */
	most_planets_system?: PlanetRecord & { planets: number };
	/** Planets only: planet families with at least one planet. */
	planet_family_count?: number;
	/** Kind pages and their roots: the keys of their scatter plots, the plot
	 *  that lights the most points first. */
	scatter_plots?: string[];
	/** Extrasolar kind pages: the charts of the values of all their members,
	 *  which the export bins. */
	value_charts?: ValueChart[];
	/** Moons category: distinct planet/dwarf hosts that have a moon. */
	host_count?: number;
	/** Categories that list child groups: Comets → split families, Probes →
	 *  missions. The label comes from the page, not the field. */
	child_group_count?: number;
	/** Missions: launch year. Probes category: the first probe launch. */
	launch_year?: number;
	/** Missions: state of the primary craft. */
	mission_status?: 'operating' | 'lost' | 'ended';
	/** Split-comet families: year the parent was first observed. Ring Systems:
	 *  the year the earliest system was found. */
	discovery_year?: number;
	/** Ring Systems: rows in the ring catalogue across every system — the rings
	 *  the tiles count plus the gaps, ringlets and arcs inside them. */
	ring_feature_count?: number;
	/** Ring Systems: the catalogue tables the page's counts, spans and masses
	 *  come from — its credit line, since it ships none of the per-body bundles
	 *  that carry them. Same shape as `GlobalObjectData.ring_sources`. */
	ring_sources?: Array<{ title: string; url: string; organisation: string }>;
	/** Ring Systems: the system reaching furthest from its host; the card links
	 *  to its Rings tab. */
	widest_rings?: {
		name: string;
		span_km: number;
		primary_type: 'object';
		primary_id: string;
	};
	/** Split-comet families: parent perihelion distance, in AU. */
	perihelion_au?: number;
	/** Atmospheres: kinds of envelope across the members — the `atmosphere.type`
	 *  vocabulary in use. The chart under it plots pressure, not this. */
	atmosphere_type_count?: number;
	/** Atmospheres: the air reaching highest, over the layers the cross-section
	 *  draws to scale. Thermospheres, exospheres and coronae are excluded — the
	 *  same three the chart caps — or Earth wins at 10,000 km on a gas too thin
	 *  to draw. */
	tallest_atmosphere?: {
		name: string;
		km: number;
		primary_type: 'object';
		primary_id: string;
	};
	/** Oceans: every listed ocean added up, in km³. Reads as a multiple of
	 *  Earth's, the only comparison that makes the figure mean anything. */
	ocean_volume_km3?: number;
	/** Oceans: the thickest one. Not what the chart ranks by — that is volume,
	 *  which a large cold moon wins on area as much as on depth. */
	deepest_ocean?: BodyRef & { thickness_km: number };
	/** Volcanism: the bodies caught in the act, sorted by global name. A list
	 *  because four is few enough that a reader wants to know which.
	 *  `notable_member_names` names them in the language. */
	erupting_now_refs?: BodyRef[];
	/** Volcanism / Tidal heating: the body losing the most heat. Io on both. */
	hottest_body?: BodyRef & { watts: number };
	/** Volcanism: vents, edifices and thermal sources anyone has mapped. */
	known_centres?: number;
	/** Tectonics: how many ways a crust behaves across the members — five,
	 *  with Earth alone in one of them. */
	tectonic_style_count?: number;
	/** Tectonics: members whose crust is moving now, not probably or once. */
	tectonic_active_count?: number;
	/** Magnetic fields: members generating one now, rather than induced,
	 *  remanent or absent. */
	dynamo_count?: number;
	/** Magnetic fields: strongest surface field. Non-detection bounds excluded. */
	strongest_field?: BodyRef & { tesla: number };
	/** Magnetic fields: the dipole furthest off its rotation axis — Uranus, 59°. */
	most_tilted_field?: BodyRef & { degrees: number };
	/** Tidal heating: members whose heat budget the tide *is*. */
	tide_dominant_count?: number;
	/** Radiation: members a dosimeter has been landed on and read out as a dose
	 *  to a body, sorted by global name. Three of seven, which is the page's
	 *  first fact. `notable_member_names` names them in the language. */
	radiation_measured_refs?: BodyRef[];
	/** Radiation: the least irradiated surface. The chart cannot show it — Venus
	 *  is nine decades under the Moon, so its bar is zero pixels wide. */
	quietest_surface?: BodyRef & { sv_per_day: number };
	/** Radiation: the works every dose on the page is read off. The page's own
	 *  bibliography — its figures come from papers, not from a catalogue. */
	radiation_sources?: CitedWork[];
	/** Same Commons pipeline / bundle layout as ``GlobalObjectData.images``. */
	images?: ObjectImage[];
	/** One shelf per notable member, keyed by its Object.id. */
	galleries?: ImageGalleryData[];
	/** One shelf per tab on another item, keyed by the tab; the tab's hero. */
	tab_galleries?: ImageGalleryData[];
}

/** A planet a Planets stat card points at: `naif-<n>99` or `x-<host>-b-<n>`. */
interface PlanetRecord {
	primary_type: 'object';
	primary_id: string;
	name: string;
}

/** A stat card that points at one body. */
interface BodyRef {
	name: string;
	primary_type: 'object';
	primary_id: string;
}

export interface ChildGroupEntry extends EntityRef {
	/** Child group's type, so a category can section its children (orbit classes vs constellations). */
	role: GroupType;
	/** Child group's member count, for the chip. */
	n: number;
}

export interface LocalizedGroupData {
	name?: string;
	/** The name of `parent_group`, where the app has none of its own. */
	parent_group_name?: string;
	description?: string;
	wikipedia?: {
		extract?: string;
		description?: string;
		url?: string;
	};
	operators?: EntityRef[];
	/** Constellation-only: primes that build this constellation's hardware. */
	manufacturers?: EntityRef[];
	country_of_origin?: EntityRef[];
	instance_of?: EntityRef[];
	/** Top launch sites by member count, or by launches on Rockets, with localized name. */
	launch_sites?: LaunchSiteEntry[];
	/** Rockets only: launches by the country of the rocket. */
	launch_countries?: LaunchSiteEntry[];
	/** Rockets only: the strongest version of each family, `n` being kg to LEO. */
	leo_capacities?: LaunchSiteEntry[];
	/** Top constellations represented in this group's fleet (non-constellation groups only). */
	constellations?: ConstellationEntry[];
	/** Category-only: the child groups this category lists (zones, families, classes, constellations). */
	child_groups?: ChildGroupEntry[];
	/** lv- only: variant GCAT name → its Wikipedia ref, for variants matched to a more-specific Wikidata entity than the family. Keyed by the global `variants[].name`. */
	variant_refs?: Record<string, EntityRef>;
	/** lv- only: reusable-vehicle name → Wikipedia ref (Shuttle orbiters; cores have none). Keyed by `reusable_vehicles[].name`. */
	reusable_vehicle_refs?: Record<string, EntityRef>;
	/** site- only: GCAT pad code → Wikipedia ref. The pad chart keeps the GCAT
	 *  code as its label and uses this only for the link — a Wikipedia title is
	 *  often the parent complex's, shared by pads GCAT keeps apart. */
	pad_refs?: Record<string, EntityRef>;
	/** Kind pages: value chart key → its Wikipedia refs, by chart label; the
	 *  key "" links the chart's title. Only what has an article in the locale. */
	value_chart_refs?: Record<string, Record<string, EntityRef>>;
	/** member Object.id → localized label for notable_members, only where it differs from the global name. */
	/** Commons filename → localized picture title; covers the collection's own
	 *  pictures and its member shelves alike. */
	image_titles?: Record<string, string>;
	notable_member_names?: Record<string, string>;
	/** Satellite Systems only: member id → the name of the system's page in
	 *  this language, where it differs from `system_name`. */
	member_system_names?: Record<string, string>;
	/** member Object.id → localized Wikidata short description, for the lineup hero's hover tooltip. */
	notable_member_descriptions?: Record<string, string>;
	/** Planets only: the text of the Exoplanets tab, from the item exoplanet. */
	exoplanets?: {
		name?: string;
		description?: string;
		wikipedia?: { extract?: string; description?: string; url?: string };
	};
	/** probe Object.id → localized label for `probes`, only where it differs. */
	probe_names?: Record<string, string>;
	/** Object.id → localized body label: the `feature_bodies` rows on an ft-
	 *  page, `moon_counts` on the Moons category, `probe_targets` on the Probes
	 *  category, the body of `largest_body`, the planets of `largest_planet`
	 *  and `first_exoplanet`, the systems of the Star Systems and Planetary
	 *  Systems cards, and the targets each row of a collection's
	 *  `probes` list names. */
	body_names?: Record<string, string>;
	/** Feature-type pages: the name of `largest_feature` in this language,
	 *  where it differs from the global one. */
	largest_feature_name?: string;
}

/** The member that the camera flies to when the group opens: a mission's
 *  primary probe, or the best-known member where that is outside the Solar
 *  System. A constellation figure is seen from here. */
export function leadMemberId(global: GlobalGroupData | null | undefined): string | undefined {
	if (global?.primary) return global.primary.primary_id;
	if (global?.type === 'sky_constellation') return undefined;
	const best = global?.notable_members?.[0]?.id;
	return best && isExtrasolarObjectId(best) ? best : undefined;
}

export type GroupDetailData = BundlePair<GlobalGroupData, LocalizedGroupData>;

export function fetchGroupDetail(slug: string, lang = getLocale()): Promise<GroupDetailData> {
	return fetchBundlePair<GlobalGroupData, LocalizedGroupData>(GROUP_BUNDLES, slug, lang);
}

/** Warm a group's detail bundle ahead of the drawer that will read it. */
export function prefetchGroupDetail(slug: string): Promise<void> {
	return prefetchBundlePair(GROUP_BUNDLES, slug);
}

/** The units of a binned value chart. */
export type ValueUnit = 'solar_mass' | 'watt' | 'year' | 'light_year';

/** Counts in bins: bin i holds edges[i] ≤ v < edges[i + 1]. */
export interface BinnedChart {
	key: string;
	unit: ValueUnit;
	scale: 'log' | 'linear';
	edges: number[];
	counts: number[];
}

/** Counts of each label, in the order to draw. */
export interface CountedChart {
	key: string;
	labels: string[];
	counts: number[];
}

export type ValueChart = BinnedChart | CountedChart;
