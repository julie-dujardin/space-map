// A shallow `goto` takes Kit's navigation token and aborts a link navigation in
// flight. pushState and replaceState do not take the token.
import { pushState as sveltePushState, replaceState as svelteReplaceState } from '$app/navigation';
import {
	DEFAULT_VIEW,
	PAGED_LISTS,
	UrlType,
	isOverView,
	type DrawerTab,
	type MapViewState,
	type NavPlace,
	type PagedList
} from './view';
import {
	applyClose,
	applyFeature,
	applyFocus,
	applyGroup,
	isCameraFree,
	applyGallery,
	applyImage,
	applyNav,
	applyQuad,
	applyTab,
	parseUrl,
	serializeUrl,
	urlTypeFromId,
	type FocusOpen,
	type GroupOpen,
	type NavEnd
} from './url';
import type { ShelfPicture } from '#lib/fetch/objects/galleries.ts';
import { serializeSearchSuffix, type SearchUrlState } from '#lib/search/url.ts';
import { serializeTripSuffix, type TripState } from '#lib/travel/trip.ts';

// The sim clock ticks ~2×/s, so its URL writes are throttled (trailing).
// Everything else writes immediately — camera settles, focus changes and search
// edits are discrete and infrequent.
export const DATE_THROTTLE_MS = 2_500;

type ViewCamera = Pick<MapViewState, 'latitude' | 'longitude' | 'zoom' | 'pitch' | 'bearing'>;

/**
 * Single source of truth for URL-backed app state. Components call targeted
 * setters (setCamera / setDate / setFocus / setImage) instead of assembling a
 * whole MapViewState and calling replaceState themselves — the setter is what
 * knows how to merge its field(s) and sync the URL.
 *
 * setCamera/setSearch use replaceState immediately (in-place updates, no history
 * entry). setDate uses replaceState too but throttled, since it streams.
 * setFocus uses pushState (new object = new history entry, browser back works).
 * setImage uses pushState only when opening/closing the viewer; within-viewer
 * navigation uses replaceState so 10-image galleries don't pollute history.
 */
/** Whether two views describe the same pair of ends. A body and a feature are
 *  not the whole of one: moving between two pads of a launch range changes
 *  neither, and is still a different trip. */
function sameEnds(a: MapViewState, b: MapViewState): boolean {
	const place = (p: NavPlace | null) => (p ? `${p.latDeg},${p.lonDeg}` : '');
	return (
		a.navFrom === b.navFrom &&
		a.navTo === b.navTo &&
		a.navFromFeature === b.navFromFeature &&
		a.navToFeature === b.navToFeature &&
		place(a.navFromPlace) === place(b.navFromPlace) &&
		place(a.navToPlace) === place(b.navToPlace)
	);
}

export class AppState {
	view = $state<MapViewState>(DEFAULT_VIEW);

	// Pending throttled clock write; any immediate write subsumes and clears it.
	private dateTimer: ReturnType<typeof setTimeout> | undefined;
	// Ephemeral search query/filters as a `&q=…&f=…` suffix. Rides along on
	// in-place (replaceState) writes so a camera nudge doesn't drop it; cleared on
	// navigation (pushState) so a new history entry starts without stale search.
	private searchSuffix = '';

	/** False on a state that drives a panel somewhere else — the compare page's
	 *  maximized object, say. The view is still the panel's source of truth; the
	 *  page it sits on owns the address bar, and a write here would overwrite it
	 *  with a map URL. False too after {@link release}. */
	private ownsUrl: boolean;

	/** Whether the view's camera is one to write down: the URL gave it, or the
	 *  scene has reported it. Before that it is the default one, and a link
	 *  that carried it would open there in place of a framing of its target. */
	private cameraKnown: boolean;

	private popHeld = false;

	/** The camera over a body that the trip in view does not open on, until
	 *  the view names that body. */
	private aside: { id: string; camera: ViewCamera } | null = null;

	constructor(initial: MapViewState, opts?: { ownsUrl?: boolean }) {
		this.view = initial;
		this.ownsUrl = opts?.ownsUrl ?? true;
		this.cameraKnown = initial.framed !== undefined;
	}

	/** Give the address bar up, for good: the page that made this state is
	 *  gone. A date write waits out its throttle, and callers hold the state
	 *  across a fetch, so a write can come after the page — onto the URL of the
	 *  next one. */
	release() {
		clearTimeout(this.dateTimer);
		this.dateTimer = undefined;
		this.ownsUrl = false;
	}

	/** Hold URL writes until {@link syncFromPopState}. The browser is on
	 *  another history entry, and a write now puts the old view on it. */
	awaitPopState() {
		clearTimeout(this.dateTimer);
		this.dateTimer = undefined;
		this.popHeld = true;
	}

	/** True from {@link awaitPopState} to {@link syncFromPopState}. */
	get awaitingPopState(): boolean {
		return this.popHeld;
	}

	private replaceNow() {
		this.takeAside();
		clearTimeout(this.dateTimer);
		this.dateTimer = undefined;
		if (!this.ownsUrl || this.popHeld) return;
		const url = serializeUrl(this.view) + this.searchSuffix;
		// $state.snapshot unwraps the reactive proxy — history.state must be
		// structured-cloneable, and proxies aren't.
		void svelteReplaceState(url, { view: $state.snapshot(this.view) });
	}

	private pushNow() {
		this.takeAside();
		clearTimeout(this.dateTimer);
		this.dateTimer = undefined;
		// Navigation starts a fresh entry — search doesn't carry across it.
		this.searchSuffix = '';
		if (!this.ownsUrl || this.popHeld) return;
		const url = serializeUrl(this.view);
		void sveltePushState(url, { view: $state.snapshot(this.view) });
	}

	/** Mirror the live search panel state into the URL (replaceState, immediate).
	 *  Pass null to clear. No-op when the serialized form is unchanged, so the
	 *  driving effect can fire freely without spamming history.replaceState. */
	setSearch(search: SearchUrlState | null) {
		const suffix = serializeSearchSuffix(search);
		if (suffix === this.searchSuffix) return;
		this.searchSuffix = suffix;
		this.replaceNow();
	}

	/** Where the camera orbits the body `id`; a report with no angles is a
	 *  level view. A trip's link opens on the end that it names, so it takes no
	 *  camera over another body. */
	setCamera(
		cam: Omit<ViewCamera, 'pitch' | 'bearing'> & Partial<ViewCamera>,
		id: string = this.view.id
	) {
		const camera = { pitch: 0, bearing: 0, ...cam };
		if (this.view.type === UrlType.Nav && id !== this.view.id) {
			this.aside = { id, camera };
			return;
		}
		this.aside = null;
		this.view = { ...this.view, ...camera };
		this.cameraKnown = true;
		this.replaceNow();
	}

	/** Give the view the camera held aside, once it names the body of that. */
	private takeAside() {
		if (this.aside?.id !== this.view.id) return;
		this.view = { ...this.view, ...this.aside.camera };
		this.aside = null;
		this.cameraKnown = true;
	}

	/** `flush` is for a deliberate one-off jump (now button, date picker): it
	 *  bypasses the throttle so the URL matches what the user just asked for,
	 *  instead of landing somewhere inside the window already in flight. */
	setDate(date: Date, isNow: boolean, flush = false) {
		// `now` serialises the same whatever the date, so a live clock never
		// touches history.
		const stillNow = isNow && this.view.isNow;
		this.view = { ...this.view, date, isNow };
		if (stillNow) return;
		if (flush) {
			this.replaceNow();
			return;
		}
		// Throttle: the clock streams updates, so coalesce into one trailing write
		// per window. An immediate write (camera/focus) meanwhile flushes the
		// current date and resets the window. Already scheduled → nothing to do.
		if (this.dateTimer) return;
		this.dateTimer = setTimeout(() => {
			this.dateTimer = undefined;
			this.replaceNow();
		}, DATE_THROTTLE_MS);
	}

	setFocus(focus: FocusOpen) {
		this.view = applyFocus(this.view, focus);
		this.pushNow();
	}

	/** Put another object in the view in place of this one, in the same
	 *  history entry: an alias whose live object the page opens instead. */
	replaceFocus(id: string, name: string) {
		this.view = applyFocus(this.view, { type: urlTypeFromId(id), id, name });
		this.replaceNow();
	}

	/** Open the /g/<slug> group view over the body in view. `tab` opens
	 *  on that drawer tab. */
	setGroup(slug: string, name: string, open?: GroupOpen) {
		this.view = applyGroup(this.view, slug, name, open);
		this.pushNow();
	}

	/** The camera of the open group is settled: a reload or a history entry
	 *  keeps it from here. */
	settleCamera() {
		if (!isCameraFree(this.view)) return;
		this.view = { ...this.view, framed: 'link' };
		this.replaceNow();
	}

	/** Move the camera's subject under the open page: to a member of its group,
	 *  or to the page's own object. The page stays, so this is a camera move,
	 *  not a navigation. */
	setPageFocus(id: string) {
		if (id === this.view.id && this.view.featureId === null) return;
		// On its own object the page is no longer over the view.
		const pageId = id === this.view.pageId ? null : this.view.pageId;
		this.view = { ...this.view, id, featureId: null, pageId };
		this.replaceNow();
	}

	/** Tear down every panel; the URL parks on what the camera is on. */
	closeDetail(anchorId: string) {
		this.view = applyClose(this.view, anchorId);
		this.pushNow();
	}

	/** Drop a page over the view whose object did not load. The entry parks on
	 *  the camera's subject: a push would leave the broken entry behind it. */
	dropPage() {
		this.view = applyClose(this.view, this.view.id);
		this.replaceNow();
	}

	/** Open the trip planner, or move one of its ends. Either end may be null —
	 *  a trip is described one end at a time. `terms` sets the fields the entry
	 *  point is about, so a link naming an orbit opens on it. Pushes: each trip
	 *  is its own destination, so browser-back returns to the body you set out
	 *  from. */
	setNav(
		from: string | NavEnd | null,
		to: string | NavEnd | null = null,
		terms?: Partial<TripState>
	) {
		const next = applyNav(this.view, from, to, terms);
		if (
			this.view.type === UrlType.Nav &&
			sameEnds(this.view, next) &&
			serializeTripSuffix(this.view.trip) === serializeTripSuffix(next.trip)
		)
			return;
		this.view = next;
		this.pushNow();
	}

	/** Put in the view the objects that the trip's ends lead to, in the same
	 *  history entry. An alias leads to its live object, and a star system to
	 *  its primary star. */
	replaceNav(from: NavEnd | null, to: NavEnd | null) {
		this.view = applyNav(this.view, from, to);
		this.replaceNow();
	}

	/**
	 * Mirror the travel panel's terms into the URL, so a planned trip shares and
	 * reloads as the trip that was planned.
	 *
	 * replaceState: refining a trip is the same destination, and browser-back
	 * should leave the planner rather than undo one field of it. No-op when the
	 * serialized form is unchanged, so the panel's driving effect can fire on
	 * every keystroke without spamming history.
	 */
	setTrip(trip: TripState) {
		if (serializeTripSuffix(trip) === serializeTripSuffix(this.view.trip)) return;
		this.view = { ...this.view, trip };
		this.replaceNow();
	}

	/** Open a nomenclature feature on its parent body. */
	setFeature(focus: { bodyId: string; featureId: number; featureName: string }) {
		this.view = applyFeature(this.view, focus);
		this.pushNow();
	}

	/** Drop a feature the body's nomenclature lacks: the body's view, or the
	 *  page's with the camera on the body. A correction, so no history entry. */
	clearFeature(bodyName: string) {
		if (isOverView(this.view)) {
			this.view = { ...this.view, featureId: null };
			this.replaceNow();
			return;
		}
		this.view = {
			...this.view,
			type: UrlType.Body,
			name: bodyName,
			featureId: null,
			imageIndex: null,
			gallery: null,
			tab: null,
			memberPage: null,
			xRayPage: null,
			quad: null,
			featureType: null,
			ring: null
		};
		this.replaceNow();
	}

	/** Give the view the export's name for its subject, read after the view
	 *  was set: the title and the URL catch up without growing history. The
	 *  name can come before the scene has a camera to report; the URL then
	 *  takes it with the first camera write. */
	replaceFocusName(name: string) {
		if (this.view.name === name) return;
		this.view = { ...this.view, name };
		if (this.cameraKnown) this.replaceNow();
	}

	/** Turn the camera's north (null = the planetary system's). replaceState:
	 *  the place is the same, and browser-back belongs to it. */
	setNorth(ref: string | null) {
		if (ref === this.view.north) return;
		this.view = { ...this.view, north: ref };
		if (this.cameraKnown) this.replaceNow();
	}

	/** Switch tabs (replaceState — no history spam). Resets the depth reached
	 *  inside a tab — member page, open gallery, open picture — so a manual
	 *  switch lands at the top, including a switch to the tab already showing.
	 *  Pass 'overview' to clear. */
	setTab(tab: DrawerTab) {
		const next = tab === 'overview' ? null : tab;
		if (
			next === this.view.tab &&
			this.view.memberPage === null &&
			this.view.xRayPage === null &&
			this.view.gallery === null &&
			this.view.imageIndex === null
		) {
			return;
		}
		this.view = applyTab(this.view, tab);
		this.replaceNow();
	}

	/** Select (or clear, with null) the Surface tab's quadrangle. Resets member
	 *  depth — the list underneath is a different set. */
	setQuad(code: string | null) {
		if (code === this.view.quad) return;
		this.view = applyQuad(this.view, code);
		this.replaceNow();
	}

	/** Narrow the Surface tab's list to one IAU feature type (null = all). */
	setFeatureType(code: string | null) {
		if (code === this.view.featureType) return;
		this.view = { ...this.view, featureType: code, memberPage: null };
		this.replaceNow();
	}

	/** Follow the Rings tab into a feature, or back out with null. replaceState:
	 *  the panel keeps its own breadcrumb, so browser-back belongs to the body,
	 *  not to every ringlet opened on the way down. */
	setRing(slug: string | null) {
		if (slug === this.view.ring) return;
		this.view = { ...this.view, ring: slug };
		this.replaceNow();
	}

	/** Persist the scroll depth of the paginated `list` so a shared link
	 *  restores it. replaceState; no-op when unchanged. */
	setMemberPage(page: number, list: PagedList = 'members') {
		const field = PAGED_LISTS[list];
		const next = page > 1 ? page : null;
		if (next === this.view[field]) return;
		this.view = { ...this.view, [field]: next };
		this.replaceNow();
	}

	/** Open one image gallery under the Images tab, or go back to the shelf
	 *  index with null. Opening pushes, so browser-back returns to the index the
	 *  way it closes the viewer; clearing replaces, since it only ever undoes a
	 *  link that named no shelf here. */
	setGallery(key: string | null) {
		if (key === this.view.gallery && this.view.imageIndex === null) return;
		this.view = applyGallery(this.view, key);
		if (key === null) this.replaceNow();
		else this.pushNow();
	}

	/** Open the viewer on one picture, or close it with null. Pass a gallery key
	 *  to open it on another shelf — the index counts into that gallery. */
	setImage(index: ShelfPicture | null, gallery?: string) {
		const prev = this.view.imageIndex;
		const base = gallery === undefined ? this.view : applyGallery(this.view, gallery);
		this.view = applyImage(base, index);
		// Push on open/close so browser-back toggles the viewer; replace on
		// in-viewer navigation so each arrow-press doesn't grow history.
		const toggled = (prev === null) !== (index === null);
		if (toggled) this.pushNow();
		else this.replaceNow();
	}

	/** Take the view of a history entry, or of a re-parse, and return it whole.
	 *  An entry that an older build saved lacks the fields added since. Null
	 *  keeps the view. Either way the URL writes start again. */
	syncFromPopState(popped: MapViewState | null): MapViewState | null {
		this.popHeld = false;
		if (!popped) return null;
		const view = { ...DEFAULT_VIEW, ...popped };
		this.view = view;
		this.aside = null;
		return view;
	}
}

/** Convenience: parse the current URL once and hand back an AppState wrapping it. */
export function createAppState(): AppState {
	return new AppState(parseUrl() ?? DEFAULT_VIEW);
}
