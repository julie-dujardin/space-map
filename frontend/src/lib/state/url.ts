import { resolve } from '$app/paths';
import { page } from '$app/state';
import {
	CATEGORY_SLUG_PREFIX,
	CAT_DEBRIS,
	CAT_ROCKETS,
	CAT_SATELLITES,
	CLASS_SLUG_PREFIX,
	COMET_FAMILY_SLUG_PREFIX,
	FEATURE_TYPE_SLUG_PREFIX,
	isFamilySlug,
	SKY_CULTURE_SLUG_PREFIX,
	SMALL_BODY_FLAG_SLUG_PREFIX
} from '#lib/fetch/groups/registry.ts';
import { CHART_PICTURE, type ShelfPicture } from '#lib/fetch/objects/galleries.ts';
import { parseFeatureId, type FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
import { SAT_ORBIT_ZONES } from '#lib/charts/orbit-zones.ts';
import { isLagrangeClass } from '#lib/math/orbit/lagrange.ts';
import { DEFAULT_TRIP, parseTrip, serializeTripSuffix, type TripState } from '#lib/travel/trip.ts';
import { EARTH_ID, SUN_ID } from '#lib/constants.ts';
import { isLaunchSiteSlug, LAUNCH_SITE_SLUG_PREFIX } from '#lib/travel/launch-pad.ts';
import { SUN_VIEW_ZOOM } from '#lib/scene/framing.ts';
import type { PageSky } from '#lib/scene/settings.svelte.ts';
import { parseNorth } from './north';
import { formatNavEnd, isBodyId, NAV_UNSET, parseNavEnd } from './nav-end';
import { bodyHref, featureHref, groupHref } from './page-href';
import {
	DEFAULT_VIEW,
	DRAWER_TABS,
	UrlType,
	figureOfRoute,
	objectIdOfRoute,
	planetIdOfRoute,
	urlTypeFromId,
	urlTypeToIdPrefix,
	type DrawerTab,
	type MapViewState,
	type NavPlace
} from './view';

// The grammar of a trip end, and the id ↔ type-segment mapping, live apart so
// route guards and loads — which run where `$app/state` does not — can share
// them.
export { formatNavEnd, isBodyId, NAV_UNSET, parseNavEnd };
export { urlTypeFromId, urlTypeToIdPrefix };

/** Tabs that serialize a `&tab=` block; overview is the null default. */
const DEEP_LINK_TABS: readonly string[] = DRAWER_TABS.filter((t) => t !== 'overview');

function parseTab(raw: string | null): Exclude<DrawerTab, 'overview'> | null {
	return raw && DEEP_LINK_TABS.includes(raw) ? (raw as Exclude<DrawerTab, 'overview'>) : null;
}

/** `&name=N` for a list paged past its first page, which is implicit. */
function pageParam(name: string, page: number | null): string {
	return typeof page === 'number' && Number.isInteger(page) && page > 1 ? `&${name}=${page}` : '';
}

/** Page 1 is implicit, so only integers > 1 carry meaning. */
function parseMemberPage(raw: string | null): number | null {
	if (!raw) return null;
	const n = Number(raw);
	return Number.isInteger(n) && n > 1 ? n : null;
}

/** The picture that `&img=` names; null (viewer closed) for anything invalid. */
function parseImageIndex(raw: string | null): ShelfPicture | null {
	if (!raw) return null;
	if (raw === CHART_PICTURE) return CHART_PICTURE;
	const n = Number(raw);
	return Number.isInteger(n) && n >= 0 ? n : null;
}

/** Where the camera is when the page opens: an object, maybe a feature on it. */
interface PageAnchor {
	id: string;
	featureId: FeatureId | null;
}

/** A page's `&focus=`: what the camera is on. Null for the anchor, which the
 *  path already frames. */
function parsePageFocus(raw: string | null, anchor: PageAnchor): PageAnchor | null {
	const end = raw === null ? null : parseNavEnd(raw);
	if (!end || end.place) return null;
	const { bodyId: id, featureId } = end;
	return id === anchor.id && featureId === anchor.featureId ? null : { id, featureId };
}

/** The camera of an object page: on the object, or on what `&focus=` names
 *  with the page open over it. */
function objectPageCamera(id: string): Pick<MapViewState, 'id' | 'featureId' | 'pageId'> {
	const anchor = { id, featureId: null };
	const focus = parsePageFocus(page.url.searchParams.get('focus'), anchor);
	return focus ? { ...focus, pageId: id } : { ...anchor, pageId: null };
}

/** Earth-system zoom — mirrors MapPage's minimize-from-sat distance. */
const EARTH_GROUP_ZOOM = 0.005;
/** Wide Earth framing for Sun–Earth L-point pages (~3 M km out; the points sit
 *  ~1.5 M km away). */
const LAGRANGE_GROUP_ZOOM = 0.3;
/** `&camera=free` on a group whose camera is not settled, see `isCameraFree`. */
const CAMERA_PARAM = 'camera';

/** Solar-system framing for small-body (orbit-class) groups. */
const SUN_GROUP_ZOOM = SUN_VIEW_ZOOM;

/** Camera anchor + zoom for /g/<slug>. A launch site is the page of the ground
 *  that its slug names: that feature is the anchor, and its size frames it. */
export function groupAnchor(slug: string): PageAnchor & { zoom: number } {
	if (isLaunchSiteSlug(slug)) {
		const featureId = parseFeatureId(slug.slice(LAUNCH_SITE_SLUG_PREFIX.length));
		return { id: EARTH_ID, zoom: EARTH_GROUP_ZOOM, featureId };
	}
	return { ...bodyAnchor(slug), featureId: null };
}

/** The anchor of a group that has a whole body in view. Small-body groups
 *  (orbit class + NEO/PHA designations) frame heliocentrically; every other
 *  category currently centers on Earth. */
function bodyAnchor(slug: string): { id: string; zoom: number } {
	if (slug.startsWith(CATEGORY_SLUG_PREFIX)) {
		// The Earth-orbiter collections frame on Earth; the rest of the tree is
		// heliocentric.
		return slug === CAT_SATELLITES || slug === CAT_DEBRIS || slug === CAT_ROCKETS
			? { id: EARTH_ID, zoom: EARTH_GROUP_ZOOM }
			: { id: SUN_ID, zoom: SUN_GROUP_ZOOM };
	}
	if (slug.startsWith(CLASS_SLUG_PREFIX)) {
		// Sun–Earth L-points frame on Earth but zoomed way out; other earth-orbit
		// classes frame tight on Earth, small-body classes heliocentrically.
		const cls = slug.slice(CLASS_SLUG_PREFIX.length);
		if (isLagrangeClass(cls)) return { id: EARTH_ID, zoom: LAGRANGE_GROUP_ZOOM };
		return cls in SAT_ORBIT_ZONES
			? { id: EARTH_ID, zoom: EARTH_GROUP_ZOOM }
			: { id: SUN_ID, zoom: SUN_GROUP_ZOOM };
	}
	if (slug.startsWith(SMALL_BODY_FLAG_SLUG_PREFIX) || slug.startsWith(COMET_FAMILY_SLUG_PREFIX)) {
		return { id: SUN_ID, zoom: SUN_GROUP_ZOOM };
	}
	// Feature types span every body that carries them — frame the system, not
	// one host.
	if (slug.startsWith(FEATURE_TYPE_SLUG_PREFIX)) {
		return { id: SUN_ID, zoom: SUN_GROUP_ZOOM };
	}
	// A family's members are all over the sky, with no one star to frame, and a
	// constellation is seen from here.
	if (isFamilySlug(slug) || isSkyPage(slug)) {
		return { id: SUN_ID, zoom: SUN_GROUP_ZOOM };
	}
	return { id: EARTH_ID, zoom: EARTH_GROUP_ZOOM };
}

/** The `&fs=`/`&fp=` block saying where a point was picked from, or nothing. */
function placeParams(role: 'f' | 't', place: NavPlace | null): string {
	if (!place?.siteSlug) return '';
	const pad = place.padCode ? `&${role}p=${encodeURIComponent(place.padCode)}` : '';
	return `&${role}s=${encodeURIComponent(place.siteSlug)}${pad}`;
}

/** A parsed point with its collection attached, or null when there is no point
 *  for one to belong to. */
function withSlug(
	place: NavPlace | null | undefined,
	slug: string | null,
	pad: string | null
): NavPlace | null {
	if (!place) return null;
	return slug ? { ...place, siteSlug: slug, padCode: pad } : place;
}

/** Parse current page state → MapViewState, or null. The name segment is not
 *  read: a view takes its name from the export. */
export function parseUrl(): MapViewState | null {
	// /nav has no type segment of its own, and both its ends are optional, so it
	// is recognised by its route id rather than by which params happen to be set.
	if (page.route.id?.startsWith('/nav')) {
		const fromParam = page.params.from;
		const toParam = page.params.to;
		const fromRaw = fromParam === NAV_UNSET ? undefined : fromParam;
		const toRaw = toParam === NAV_UNSET ? undefined : toParam;
		const from = fromRaw === undefined ? undefined : parseNavEnd(fromRaw);
		const to = toRaw === undefined ? undefined : parseNavEnd(toRaw);
		if (from === null || to === null) {
			console.warn(`parseUrl: malformed nav ids (from=${fromRaw}, to=${toRaw})`);
			return null;
		}
		// A bare /nav is a blank form, and Earth is where its traffic leaves from;
		// an unset segment means the departure was cleared on purpose.
		const navFrom = fromParam === undefined ? EARTH_ID : (from?.bodyId ?? null);
		return applySharedParams({
			...DEFAULT_VIEW,
			type: UrlType.Nav,
			// The renderer always frames a body; on a trip that's where you're going,
			// and with nowhere to go yet, where you're setting out from.
			id: to?.bodyId ?? navFrom ?? EARTH_ID,
			name: '',
			navFrom,
			navTo: to?.bodyId ?? null,
			// A feature belongs to the end it was picked at; without that end there
			// is nothing for one to belong to. `ff`/`tf` are the superseded spelling,
			// still read so links shared before the ids merged keep their landing site.
			navFromFeature: from
				? (from.featureId ?? parseFeatureId(page.url.searchParams.get('ff') ?? ''))
				: null,
			navToFeature: to
				? (to.featureId ?? parseFeatureId(page.url.searchParams.get('tf') ?? ''))
				: null,
			// Where the point came from rides the query: the coordinates are the
			// end, and this only names them.
			navFromPlace: withSlug(
				from?.place,
				page.url.searchParams.get('fs'),
				page.url.searchParams.get('fp')
			),
			navToPlace: withSlug(
				to?.place,
				page.url.searchParams.get('ts'),
				page.url.searchParams.get('tp')
			),
			trip: parseTrip(page.url.searchParams)
		});
	}

	// The planet route has a static `x` and no type segment.
	const planetN = page.params.n;
	if (planetN !== undefined) {
		const id = planetIdOfRoute(page.params.id ?? '', planetN);
		if (id === null) {
			console.warn(`parseUrl: no planet at /x/${page.params.id}/b/${planetN}`);
			return null;
		}
		return applySharedParams({
			...DEFAULT_VIEW,
			type: UrlType.Extrasolar,
			...objectPageCamera(id),
			tab: parseTab(page.url.searchParams.get('tab'))
		});
	}

	// So has the figure route, which is always a group's.
	const figureParam = page.params.figure;
	const type = figureParam === undefined ? page.params.type : UrlType.Group;
	const idStr = page.params.id;
	if (!type || !idStr) {
		console.warn(`parseUrl: missing route params (type=${type}, id=${idStr})`);
		return null;
	}

	// Groups ride the body route shape — [id] holds the slug, not a number.
	if (type === UrlType.Group) {
		const figure = figureParam === undefined ? null : figureOfRoute(idStr, figureParam);
		if (figureParam !== undefined && figure === null) {
			console.warn(`parseUrl: no figure at /g/${idStr}/f/${figureParam}`);
			return null;
		}
		const anchor = groupAnchor(idStr);
		// `focus` names what the camera is on instead of the anchor: a member, or
		// a feature in the trip ends' grammar. The anchor zoom only fits the
		// anchor, so a bare link frames it by its size, the way its own page would.
		const focus = parsePageFocus(page.url.searchParams.get('focus'), anchor);
		const on = focus ?? anchor;
		const defaults: MapViewState = {
			...DEFAULT_VIEW,
			type: UrlType.Group,
			id: on.id,
			zoom: focus ? DEFAULT_VIEW.zoom : anchor.zoom,
			// A feature is framed by its size, which is not known here.
			framed: focus === null && anchor.featureId === null ? 'anchor' : undefined,
			groupSlug: idStr,
			figure,
			imageIndex: parseImageIndex(page.url.searchParams.get('img')),
			gallery: page.url.searchParams.get('gal'),
			featureId: on.featureId,
			tab: parseTab(page.url.searchParams.get('tab')),
			memberPage: parseMemberPage(page.url.searchParams.get('mp')),
			xRayPage: parseMemberPage(page.url.searchParams.get('xp')),
			quad: null,
			featureType: null,
			ring: null
		};
		return applySharedParams(defaults);
	}

	const id = objectIdOfRoute(type, idStr);
	if (id === null) {
		console.warn(`parseUrl: no object at /${type}/${idStr}`);
		return null;
	}
	// Feature route /[type]/[id]/f/[featureId]/[[name]] surfaces featureId; the
	// body route /[type]/[id]/[[name]] does not. Discriminate on its presence.
	const featureIdStr = page.params.featureId;
	if (featureIdStr !== undefined) {
		const featureId = parseFeatureId(featureIdStr);
		if (featureId === null) {
			console.warn(`parseUrl: no feature id in "${featureIdStr}"`);
			return null;
		}
		const defaults: MapViewState = {
			...DEFAULT_VIEW,
			type: UrlType.Feature,
			id,
			featureId,
			imageIndex: parseImageIndex(page.url.searchParams.get('img')),
			gallery: page.url.searchParams.get('gal'),
			tab: parseTab(page.url.searchParams.get('tab'))
		};
		return applySharedParams(defaults);
	}

	const imageIndex = parseImageIndex(page.url.searchParams.get('img'));

	const defaults = {
		...DEFAULT_VIEW,
		type,
		...objectPageCamera(id),
		imageIndex,
		gallery: page.url.searchParams.get('gal'),
		tab: parseTab(page.url.searchParams.get('tab')),
		memberPage: parseMemberPage(page.url.searchParams.get('mp')),
		xRayPage: parseMemberPage(page.url.searchParams.get('xp')),
		quad: page.url.searchParams.get('quad'),
		featureType: page.url.searchParams.get('ftype'),
		ring: page.url.searchParams.get('ring')
	};
	return applySharedParams(defaults);
}

/** Overlay the query blocks every route shares, `?at=<date,lat,lon,zoom>`,
 *  `&north=` and `&angle=`, on top of a defaults object. */
function applySharedParams(view: MapViewState): MapViewState {
	const defaults = {
		...view,
		north: parseNorth(page.url.searchParams.get('north')),
		...parseAngle(page.url.searchParams.get('angle'))
	};
	const at = page.url.searchParams.get('at');
	const free = page.url.searchParams.get(CAMERA_PARAM) === 'free';
	if (!at) return defaults;

	const parts = at.split(',');
	const isNow = !parts[0] || parts[0] === 'now';
	const parsed = isNow ? new Date() : new Date(parts[0]);
	const date = isNaN(parsed.getTime()) ? new Date() : parsed;
	if (parts.length < 4) return { ...defaults, date, isNow };

	const latitude = Number(parts[1]);
	const longitude = Number(parts[2]);
	const zoom = Number(parts[3]);

	if (!isFinite(latitude) || !isFinite(longitude) || !isFinite(zoom))
		return { ...defaults, date, isNow };

	return { ...defaults, date, isNow, latitude, longitude, zoom, framed: free ? 'free' : 'link' };
}

/** `&angle=<pitch>,<bearing>` in degrees; a level view for anything else. */
export function parseAngle(raw: string | null): { pitch: number; bearing: number } {
	const parts = (raw ?? '').split(',');
	const [pitch, bearing] = parts.map(Number);
	if (parts.length !== 2 || !Number.isFinite(pitch) || !Number.isFinite(bearing)) {
		return { pitch: 0, bearing: 0 };
	}
	return { pitch, bearing };
}

/** `&angle=` for a view that is not level, to a tenth of a degree. */
function serializeAngle(pitch: number, bearing: number): string {
	const p = pitch.toFixed(1);
	const b = bearing.toFixed(1);
	return Number(p) === 0 && Number(b) === 0 ? '' : `&angle=${p},${b}`;
}

/** Depth reached inside a drawer tab: a member page, a quadrangle or ring
 *  drill, an open picture. It belongs to the tab holding it, so any move that
 *  leaves that tab drops the lot. */
const CLEAR_TAB_SCOPE = {
	imageIndex: null,
	gallery: null,
	memberPage: null,
	xRayPage: null,
	quad: null,
	featureType: null,
	ring: null
} as const;

/** A page open over the camera's subject: a group, a figure of it, or an
 *  object. */
const CLEAR_PAGE_SCOPE = { groupSlug: null, figure: null, pageId: null } as const;

/** The trip on screen, whole: both ends, the place each stands on, and the
 *  terms it is flown on. Leaving the planner leaves no half of one behind. */
const CLEAR_NAV_SCOPE = {
	navFrom: null,
	navTo: null,
	navFromFeature: null,
	navToFeature: null,
	navFromPlace: null,
	navToPlace: null,
	trip: DEFAULT_TRIP
} as const;

/** What a focus opens: an object's page, and how. */
export interface FocusOpen {
	type: string;
	id: string;
	name: string;
	tab?: Exclude<DrawerTab, 'overview'>;
	/** Preselect a quadrangle on the Surface tab (feature → host body link). */
	quad?: string;
	/** Preselect a feature type on the Surface tab (ft- page → host body). */
	featureType?: string;
	/** The page opens over the view. The camera's subject stays, as under a group. */
	keepView?: boolean;
}

/** The feature the camera stays on when another page opens, or none. A launch
 *  site's page stands in for those of its ground, so without it the URL of the
 *  feature would open that page again. */
function keptFeature(current: MapViewState): FeatureId | null {
	const ofPage = current.groupSlug !== null && groupAnchor(current.groupSlug).featureId !== null;
	return ofPage ? null : current.featureId;
}

/** Next view when focusing a body. Mirrors AppState.setFocus's merge so link
 *  hrefs and the committed state stay in lockstep. */
export function applyFocus(current: MapViewState, focus: FocusOpen): MapViewState {
	const { keepView, ...subject } = focus;
	const featureId = keptFeature(current);
	// A camera on the object itself has nothing to stay on.
	const over = keepView === true && (current.id !== focus.id || featureId !== null);
	return {
		...current,
		...CLEAR_TAB_SCOPE,
		...CLEAR_NAV_SCOPE,
		...CLEAR_PAGE_SCOPE,
		...subject,
		id: over ? current.id : focus.id,
		pageId: over ? focus.id : null,
		featureId: over ? featureId : null,
		// Land on a requested tab (e.g. a moon→planet link opening the Moons tab);
		// overview otherwise. Falls back to overview client-side if the tab is absent.
		tab: focus.tab ?? null,
		// A quadrangle or feature type the link asks for outlives the tab scope:
		// it is what the link is for.
		quad: focus.quad ?? null,
		featureType: focus.featureType ?? null
	};
}

/** One end of a trip: the body it is priced against, and the place on it when
 *  the endpoint is somewhere on the surface — a named feature, or a point. */
export interface NavEnd {
	id: string;
	featureId?: FeatureId | null;
	place?: NavPlace | null;
}

/** Accept a bare id where the feature slot doesn't matter, so callers that only
 *  ever mean a whole body stay readable. */
function navEnd(end: string | NavEnd): NavEnd {
	return typeof end === 'string' ? { id: end } : end;
}

/**
 * One end of the trip on screen, whole.
 *
 * An end is more than the body it is priced against: rebuilt from its id and
 * its feature it silently loses the point a launch pad *is*. Anything that
 * keeps one end while moving the other reads it from here.
 */
export function navEndOf(view: MapViewState, at: 'from' | 'to'): NavEnd | null {
	const id = at === 'from' ? view.navFrom : view.navTo;
	if (id === null) return null;
	return {
		id,
		featureId: at === 'from' ? view.navFromFeature : view.navToFeature,
		place: at === 'from' ? view.navFromPlace : view.navToPlace
	};
}

/**
 * Next view when opening the trip planner.
 *
 * The destination doubles as the framed body: you are looking at where you are
 * going, the same way a focus view frames its subject. Either end may be null —
 * a trip is described one end at a time — and the camera falls back to whichever
 * one is there.
 *
 * The trip's terms ride through untouched, bar the ones `terms` names. Moving
 * an end is still the same planner with the same craft loaded the same way, and
 * what a change of ends costs the route choice and the hand pick is the panel's
 * to decide — it holds the grid they are measured against. A link that opens
 * the planner on a named orbit sets that one term, since the orbit is what the
 * link is for.
 */
export function applyNav(
	current: MapViewState,
	from: string | NavEnd | null,
	to: string | NavEnd | null = null,
	terms?: Partial<TripState>
): MapViewState {
	const departure = from === null ? null : navEnd(from);
	const destination = to === null ? null : navEnd(to);
	return {
		...current,
		...CLEAR_TAB_SCOPE,
		type: UrlType.Nav,
		...CLEAR_PAGE_SCOPE,
		id: destination?.id ?? departure?.id ?? current.id,
		name: '',
		trip: terms ? { ...current.trip, ...terms } : current.trip,
		// The planner sets its ends rather than clearing them, so it takes no
		// nav scope of its own.
		navFrom: departure?.id ?? null,
		navTo: destination?.id ?? null,
		navFromFeature: departure?.featureId ?? null,
		navToFeature: destination?.featureId ?? null,
		navFromPlace: departure?.place ?? null,
		navToPlace: destination?.place ?? null,
		featureId: null,
		tab: null
	};
}

/** Next view when switching drawer tabs. Depth reached inside a tab (member
 *  page, quadrangle, ring drill, open picture) belongs to the tab being left,
 *  so it clears. The viewer indexes into a shelf that is about to close, so
 *  leaving it open would re-point it at whatever shelf leads instead. */
export function applyTab(current: MapViewState, tab: DrawerTab): MapViewState {
	// Switching tabs stays on the same subject, so the trip is not its business.
	return { ...current, ...CLEAR_TAB_SCOPE, tab: tab === 'overview' ? null : tab };
}

/** Next view when selecting the Surface tab's quadrangle (null = all of them).
 *  The list underneath is a different set, so paging depth clears. */
export function applyQuad(current: MapViewState, code: string | null): MapViewState {
	return { ...current, quad: code, memberPage: null };
}

/** Next view when opening the image viewer on one picture of the active gallery. */
export function applyImage(current: MapViewState, index: ShelfPicture | null): MapViewState {
	return { ...current, imageIndex: index };
}

/** Next view when opening one gallery (null = back to the shelf index). The
 *  viewer indexes into the gallery, so an open one closes. Opening one also
 *  lands on the Images tab, since that's the only place a shelf renders. */
export function applyGallery(current: MapViewState, key: string | null): MapViewState {
	return {
		...current,
		tab: key === null ? current.tab : 'images',
		gallery: key,
		imageIndex: null
	};
}

/** How a group opens: `frame` parks the camera on the group's anchor, for a
 *  caller about to fly there; `tab` opens a drawer tab other than the overview;
 *  `figure` opens the page of that figure of a culture. */
export interface GroupOpen {
	tab?: Exclude<DrawerTab, 'overview'>;
	figure?: string | null;
}

/** A culture page, or the page of one of its figures. */
export function isSkyPage(slug: string): boolean {
	return slug.startsWith(SKY_CULTURE_SLUG_PREFIX);
}

/** Whether the open group is still to place the camera. A link that gives a
 *  camera, or names what it is on, places it. */
export function isCameraFree(view: MapViewState): boolean {
	return view.framed === 'anchor' || view.framed === 'free';
}

/** What the page shows of the sky: its culture, whatever the reader picked,
 *  and the figure to aim at. */
export function pageSkyOf(
	slug: string | null,
	opening: boolean,
	figure: string | null = null
): PageSky | null {
	if (!slug || !isSkyPage(slug)) return null;
	return {
		culture: slug.slice(SKY_CULTURE_SLUG_PREFIX.length),
		figure,
		opening,
		hidden: false
	};
}

/** Next view when opening a group. `id` stays on the body in view, and a camera
 *  left on a feature on it, until the page moves the camera. The sky is in view
 *  from anywhere, so its pages do not. */
export function applyGroup(
	current: MapViewState,
	slug: string,
	name: string,
	{ tab, figure = null }: GroupOpen = {}
): MapViewState {
	return {
		...current,
		...CLEAR_TAB_SCOPE,
		...CLEAR_NAV_SCOPE,
		type: UrlType.Group,
		featureId: keptFeature(current),
		framed: isSkyPage(slug) ? 'link' : 'free',
		groupSlug: slug,
		figure,
		pageId: null,
		name,
		tab: tab ?? null
	};
}

/** Next view when every panel closes: the camera's subject, `anchorId` or the
 *  feature on it the camera stays with, and nothing of the page around it. The
 *  type comes from the id: anchorId may be a satellite, small body or probe. */
export function applyClose(current: MapViewState, anchorId: string): MapViewState {
	const featureId = anchorId === current.id ? keptFeature(current) : null;
	return {
		...current,
		...CLEAR_TAB_SCOPE,
		...CLEAR_NAV_SCOPE,
		...CLEAR_PAGE_SCOPE,
		type: featureId === null ? urlTypeFromId(anchorId) : UrlType.Feature,
		id: anchorId,
		featureId,
		name: '',
		tab: null
	};
}

/** A surface feature to open. */
export interface FeatureOpen {
	bodyId: string;
	featureId: FeatureId;
	featureName: string;
	/** The group whose page stands in for that of the feature. */
	group?: string;
}

/** Next view when opening a surface feature on its parent body. */
export function applyFeature(
	current: MapViewState,
	{ bodyId, featureId, featureName, group }: FeatureOpen
): MapViewState {
	let page: Partial<MapViewState> = { type: UrlType.Feature, name: featureName };
	if (group) {
		// The group has the name of the feature its page is about. From any other
		// feature on it the name is known only when that page is open.
		const known = current.groupSlug === group ? current.name : '';
		const name = groupAnchor(group).featureId === featureId ? featureName : known;
		page = { type: UrlType.Group, groupSlug: group, name, framed: 'link' };
	}
	return {
		...current,
		...CLEAR_TAB_SCOPE,
		...CLEAR_NAV_SCOPE,
		// A page left open over the view would win over the feature.
		...CLEAR_PAGE_SCOPE,
		...page,
		id: bodyId,
		featureId,
		tab: null
	};
}

/** Produce the route path for the current MapViewState — `/<type>/<id>/<name>`
 *  for bodies and groups (groups carry a slug in the id slot). A page open
 *  over the view writes what the camera is on as `&focus=`: a group when that
 *  is not its anchor, an object when that is not the object itself.
 *  `/g/culture-<key>/f/<figure>/<name>` for figures,
 *  `/x/<host>/b/<n>/<name>` for planets, or
 *  `/<type>/<id>/f/<featureId>/<name>` for features — plus the shared
 *  `?at=<date>,<lat>,<lon>,<zoom>`, `&north=` and `&angle=` query blocks.
 *  Without `camera` the link gives the date only, and the page frames its
 *  subject when it opens. */
export function serializeUrl(state: MapViewState, { camera = true } = {}): string {
	const r = (n: number) => n.toFixed(5);
	const dateStr = state.isNow ? 'now' : state.date.toISOString();
	// The distance is from the body's centre: near the ground, nine digits keep
	// a camera tens of metres up where it was.
	const zoom = String(Number(state.zoom.toPrecision(9))).replace('e+', 'e');
	const at = camera ? `${dateStr},${r(state.latitude)},${r(state.longitude)},${zoom}` : dateStr;
	// The camera's north and its angle go with the camera, on every route.
	const north = camera
		? (state.north ? `&north=${encodeURIComponent(state.north)}` : '') +
			serializeAngle(state.pitch, state.bearing)
		: '';

	const img =
		state.imageIndex === CHART_PICTURE || Number.isInteger(state.imageIndex)
			? `&img=${state.imageIndex}`
			: '';
	// A block is written only where its list or drill shows: `mp` under the
	// members and features tabs and on an overview, `xp` on an overview,
	// `quad`/`ftype` under the features tab, `ring` under the rings tab.
	const tab = state.tab ? `&tab=${state.tab}` : '';
	const surface =
		state.tab === 'features'
			? (state.quad ? `&quad=${encodeURIComponent(state.quad)}` : '') +
				(state.featureType ? `&ftype=${encodeURIComponent(state.featureType)}` : '')
			: '';
	const ring = state.tab === 'rings' && state.ring ? `&ring=${encodeURIComponent(state.ring)}` : '';
	const gal =
		state.tab === 'images' && state.gallery ? `&gal=${encodeURIComponent(state.gallery)}` : '';
	const paginated = state.tab === null || state.tab === 'members' || state.tab === 'features';
	const pages =
		(paginated ? pageParam('mp', state.memberPage) : '') +
		(state.tab === null ? pageParam('xp', state.xRayPage) : '');

	if (state.type === UrlType.Nav) {
		// The departure slot is always written, as an id or as the unset marker:
		// the ends are positional, so `/nav/<x>` would read as a departure.
		const path = resolve('/nav/[[from]]/[[to]]', {
			from: state.navFrom
				? formatNavEnd(state.navFrom, state.navFromFeature, state.navFromPlace)
				: NAV_UNSET,
			to: state.navTo ? formatNavEnd(state.navTo, state.navToFeature, state.navToPlace) : undefined
		});
		const sites = placeParams('f', state.navFromPlace) + placeParams('t', state.navToPlace);
		// A trip is described by its two ends and the terms it is flown on; the rest
		// of the query block belongs to drawer tabs the planner doesn't have.
		return `${path}?at=${at}${north}${sites}${serializeTripSuffix(state.trip)}`;
	}

	if (state.type === UrlType.Group && state.groupSlug !== null) {
		const path = groupHref(state.groupSlug, state.name, state.figure);
		// The path names the group; what the camera is on rides the query.
		// A sky page has no subject of its own to frame, so it always names one.
		const anchor = groupAnchor(state.groupSlug);
		const focused =
			camera &&
			(isSkyPage(state.groupSlug) ||
				state.id !== anchor.id ||
				state.featureId !== anchor.featureId);
		const focus = focused ? `&focus=${formatNavEnd(state.id, state.featureId)}` : '';
		const free = camera && isCameraFree(state) ? `&${CAMERA_PARAM}=free` : '';
		return `${path}?at=${at}${north}${free}${focus}${img}${tab}${gal}${surface}${ring}${pages}`;
	}

	if (state.type === UrlType.Feature && state.featureId !== null) {
		const path = featureHref(state.id, state.featureId, state.name);
		// A feature's own pictures are its only shelf; the rest of the query
		// block belongs to lists and drills it doesn't have.
		return `${path}?at=${at}${north}${img}${tab}${gal}`;
	}

	const focus = state.pageId === null ? '' : `&focus=${formatNavEnd(state.id, state.featureId)}`;
	const path = bodyHref(state.pageId ?? state.id, state.name);
	return `${path}?at=${at}${north}${focus}${img}${tab}${gal}${surface}${ring}${pages}`;
}
