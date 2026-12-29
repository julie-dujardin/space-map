<script lang="ts">
	import { page } from '$app/state';
	import { onDestroy, onMount, setContext, tick, untrack } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { MD_UP } from '#lib/breakpoint.ts';
	import Scene from './Scene.svelte';
	import { lockPageZoom } from '#lib/page-zoom.ts';
	import { SpaceMap, lookOf, type Arrival } from '#lib/scene/space-map.svelte.ts';
	import {
		effectiveRadiusKm,
		isDiscless,
		ObjectType,
		type FeatureAnchor,
		type PositionedBody
	} from '#lib/types/objects.ts';
	import { loadRadii } from '#lib/scene/position/rendered-surface.ts';
	import { featureStandoff } from '#lib/scene/objects/surface/nomenclature.ts';
	import { minCameraDistance } from '#lib/scene/visibility/camera-limits.ts';
	import { DEFAULT_VIEW, UrlType, isOverView, pageOf } from '#lib/state/view.ts';
	import type { Impression } from '#lib/scene/notice.ts';
	import { UNPLACED_TOAST, showClockMoved } from '#lib/state/notices.ts';
	import {
		DEFAULT_FRAMING_LAT,
		DEFAULT_FRAMING_LON,
		DEFAULT_VIEW_ELEVATION_DEG,
		SUN_VIEW_ZOOM
	} from '#lib/scene/framing.ts';
	import { EARTH_ID, SUN_ID, dominantPlanetId } from '#lib/constants.ts';
	import { createAppState } from '#lib/state/app-state.svelte.ts';
	import { MapCover } from '#lib/state/map-cover.svelte.ts';
	import { getSettings } from '#lib/state/settings.svelte.ts';
	import {
		fetchBodyNomenclature,
		type NomenclatureFeature
	} from '#lib/fetch/nomenclature/fetch.ts';
	import {
		viewPageKey,
		type Focusable,
		type FocusFeature,
		type FocusObject
	} from '#lib/state/focusable.ts';
	import type { LabelledPath, PathStep } from '#lib/travel/labelled-path.ts';
	import { craftPositionAt } from '#lib/math/travel/path-sample.ts';
	import { legLabel } from './detail/travel/leg-labels';
	import type { TrajectoryFrame } from '#lib/math/travel/index.ts';
	import SegmentedPill from './map-pill/SegmentedPill.svelte';
	import { fetchMappedWorlds, type MappedWorld } from '#lib/fetch/surface-maps.ts';
	import { layerHint, layerMeasure } from '#lib/format/surface-map.ts';
	import { craftPill, mapsOfCraft, type CraftPick } from './surface-maps/craft-maps';
	import { askNames, initialsOf, nameOf } from './surface-maps/names.svelte';
	import ScaleLegend from './surface-maps/ScaleLegend.svelte';
	import { frameOptions } from './travel-frame/frame-options';
	import { ringBrightnessOptions } from './rings/brightness-options';
	import { clearSkyOptions } from './layers/clear-sky-options';
	import { nebulaColourOptions } from './nebulae/colour-options';
	import { constellationsWanted } from '#lib/scene/settings.svelte.ts';
	import type { Hazard } from '#lib/travel/hazards.ts';
	import { labelHazards } from '#lib/travel/hazard-labels.ts';
	import { formatTripDate } from '#lib/travel/format.ts';
	import type { Timeline, TimelineEntry, TimelineFocus } from '#lib/travel/timeline.ts';
	import { SHEET_COLLAPSED_PX, TRIP_SHEET_MID, detailPanelPx } from '#lib/drawer.ts';
	import { prefetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
	import { prefetchFeatureDetail } from '#lib/fetch/nomenclature/details.ts';
	import { prefetchGroupDetail } from '#lib/fetch/groups/details.ts';
	import { extrasolarAlias, fetchPageName, type PageSubject } from '#lib/state/page-name.ts';
	import { systemOf } from '#lib/state/nav-end.ts';
	import { starRingKm, tripBall } from '#lib/travel/trip-ball.ts';
	import type { ScreenInsets } from '#lib/scene/focus/trip-view.ts';
	// Not lazy: the placeholder's whole job is to be on screen before the drawer
	// chunk is.
	import DrawerSkeleton from './detail/DrawerSkeleton.svelte';
	// Lazy-loaded on first focus so its charts (d3-scale/d3-shape/layercake) and
	// member lists split out of the initial map chunk.
	let DetailDrawer = $state<typeof import('./detail/DetailDrawer.svelte').default | null>(null);
	// Same treatment for the trip planner: its Lambert kernel and porkchop chart
	// only load on /nav.
	let TravelDrawer = $state<typeof import('./detail/travel/TravelDrawer.svelte').default | null>(
		null
	);
	// The trip's own bottom bar, loaded with it rather than with the map.
	let TripTimeline = $state<typeof import('./detail/travel/TripTimeline.svelte').default | null>(
		null
	);
	// The same strip, for a spacecraft's own record — kept off while the
	// Targets tab carries it; flip to bring the strip back.
	const SHOW_PROBE_TIMELINE = false;
	let ProbeTimeline = $state<typeof import('./detail/probes/ProbeTimeline.svelte').default | null>(
		null
	);
	// The chosen trajectory as the planner gives it. The timeline shows its legs
	// and end names, and puts the camera on the arc from its geometry.
	let timeline = $state.raw<Timeline | null>(null);
	let travelPlan = $state.raw<LabelledPath | null>(null);
	// The mounted timeline, so a step dot on the map can press the card it
	// stands for — playback stop included.
	let tripTimeline = $state<{ pickId: (id: string) => void } | null>(null);

	/**
	 * Which frame the drawn trip's ends are measured from. The map owns it
	 * since it changes the picture, not the trip. Only offered where the two
	 * frames would actually differ: a trip that escapes or captures.
	 */
	let viewFrame = $state<TrajectoryFrame>('planetary');
	let framesDiffer = $derived(
		travelPlan?.path.endOrbits.some((end) => end.approach.length > 1) ?? false
	);
	// The trajectories still being chosen between, drawn behind whatever is chosen
	// and labelled at both ends so either one can be taken off the map.
	let travelOptions = $state.raw<readonly LabelledPath[]>([]);
	// What the chosen trajectory puts the craft through, to band its arc with.
	let travelHazards = $state.raw<readonly Hazard[]>([]);
	import MyLocation from './MyLocation.svelte';
	import ClearPromoted from './ClearPromoted.svelte';
	import CompassNorthSelector from './CompassNorthSelector.svelte';
	import {
		defaultNorthChoice,
		getNorthChoices,
		northRefHolds,
		resolveNorthChoice
	} from '#lib/scene/camera/north-reference.ts';
	import AttributionBar from './attribution/AttributionBar.svelte';
	import TimeControls from './time/TimeControls.svelte';
	import ImpressionNotice from './ImpressionNotice.svelte';
	import TimeMenuButton from './time/TimeMenuButton.svelte';
	import SiteMenuButton from './nav/SiteMenuButton.svelte';
	import SiteMenu from './nav/SiteMenu.svelte';
	import LayersButton from './layers/LayersButton.svelte';
	import PanoramaTraces from './panorama/PanoramaTraces.svelte';
	import SearchIcon from '@lucide/svelte/icons/search';
	import SearchBar from './search/SearchBar.svelte';
	import FeaturedBar from './search/FeaturedBar.svelte';
	import { groupHitPage, isSearchEnabled, localizedName } from '#lib/search/client.ts';
	import { onOpenSearch } from '#lib/search/proof.svelte.ts';
	import { parseSearchSuffix } from '#lib/search/url.ts';
	import { isSearchShortcut } from '#lib/search/shortcut.ts';
	import { coverageOf } from '#lib/fetch/coverage.ts';
	import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
	import { watchDataVersion } from '#lib/fetch/version-check.ts';
	import { fetchGroupDetail, leadMemberId } from '#lib/fetch/groups/details.ts';
	import { localName } from '#lib/format/name.ts';
	import { fetchLaunchRange, PAD_DIAMETER_M } from '#lib/fetch/groups/launch-labels.ts';
	import { isLaunchSiteSlug } from '#lib/travel/launch-pad.ts';
	import { isModelBearing } from '#lib/scene/objects/body/model.ts';
	import {
		groupAnchor,
		isCameraFree,
		isSkyPage,
		pageSkyOf,
		urlTypeFromId
	} from '#lib/state/url.ts';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import * as m from '#lib/paraglide/messages.js';
	import { loadProgress } from '#lib/scene/state/load-progress.svelte.ts';
	import { calibrationUi } from '#lib/scene/perf/calibration-state.svelte.ts';
	import LoadingBar from './LoadingBar.svelte';
	import ReloadButton from './ReloadButton.svelte';
	import { endLastingToast, showLastingToast } from '#lib/lasting-toast.ts';
	import { lazyImport } from '#lib/lazy-import.ts';
	import { kmToScene, sceneToKm } from '#lib/math/units.ts';
	import * as Tooltip from '#lib/components/ui/tooltip/index.js';
	import { jdToDate } from '#lib/time/jd.ts';
	import { isExtrasolarObjectId, isStarObjectId } from '#lib/fetch/extrasolar/ids.ts';
	import { extrasolarView, type ExtrasolarView } from '#lib/scene/focus/star-focus.ts';

	const searchEnabled = isSearchEnabled();
	/** A link to a search opens on the search, with no panel for the body behind it. */
	const openedOnSearch = searchEnabled && parseSearchSuffix(page.url.searchParams) !== null;
	/** The opening view's focus moves are the page's own, not a reader's pick. */
	let searchLinkOpening = openedOnSearch;

	const appState = createAppState();
	setContext('appState', appState);
	// The next page owns the address bar from the moment this one goes.
	onDestroy(() => appState.release());
	const map = new SpaceMap({
		date: appState.view.date,
		live: appState.view.isNow,
		view: {
			body: appState.view.id,
			lat: appState.view.latitude,
			lon: appState.view.longitude,
			distanceKm: sceneToKm(appState.view.zoom),
			pitch: appState.view.pitch,
			bearing: appState.view.bearing
		}
	});
	const ctx = map.ctx;
	const clock = map.clock;
	setContext('ctx', ctx);
	const mapCover = new MapCover();
	setContext('mapCover', mapCover);
	const settings = getSettings();

	/** Longest wait for a name after a load that failed. The bundle with the
	 *  name can be the load that failed: on a link that stalls, the message
	 *  would wait for it as long again. */
	const FAILED_NAME_WAIT_MS = 1500;

	/** The name the export gives `id`, or undefined when it gives none, or
	 *  none in time when `hurried`. */
	async function exportedName(id: string, hurried: boolean): Promise<string | undefined> {
		const name = isExtrasolarObjectId(id)
			? fetchPageName({ kind: 'body', id }).then(
					(found) => found || undefined,
					() => undefined
				)
			: fetchObjectDetail(id).then(
					(detail) => detail.localized?.name,
					() => undefined
				);
		if (!hurried) return name;
		return Promise.race([
			name,
			new Promise<undefined>((resolve) => setTimeout(resolve, FAILED_NAME_WAIT_MS))
		]);
	}

	const NO_POSITION_TOAST = 'object-no-position';
	const GROUP_FILTER_TOAST = 'group-filter-failed';
	// They tell of the map's view, so they go with the map, and what a load
	// ends with after that is not said.
	let gone = false;
	onMount(() => () => {
		gone = true;
		endLastingToast(NO_POSITION_TOAST);
		endLastingToast(GROUP_FILTER_TOAST);
	});

	/** Say what a navigation did that the reader did not ask for: it changed
	 *  the date, the object has no place, or its data did not load. */
	async function reportArrival(arrival: Arrival, id: string, name?: string): Promise<void> {
		const superseded = arrival.outcome === 'superseded';
		if (superseded && !arrival.clockMoved) return;
		const { jumps } = clock;
		// A bare `/e/<id>` link carries no name; the view has the export's once
		// the page has read it, and the catalogue and the localized bundle do.
		// Under a page over the view, the view's name is the page's.
		const viewed = !isOverView(appState.view) && appState.view.id === id;
		const known =
			(name && name !== id ? name : undefined) ??
			arrival.body?.data.name ??
			(viewed && appState.view.name ? appState.view.name : undefined);
		const label = known ?? (await exportedName(id, arrival.outcome === 'failed')) ?? id;
		if (gone) return;
		if (arrival.clockMoved) {
			// A later navigation moved the clock while the name loaded.
			if (clock.jumps !== jumps)
				return reportArrival({ ...arrival, clockMoved: undefined }, id, label);
			showClockMoved(label, arrival.clockMoved.from, arrival.clockMoved.to);
		}
		// What replaced it says the rest.
		if (superseded) return;
		const noPosition =
			arrival.outcome === 'failed'
				? m.object_load_failed({ name: label })
				: arrival.outcome === 'nowhere'
					? m.object_position_unknown({ name: label })
					: arrival.outcome === 'missing'
						? m.object_not_found({ name: label })
						: null;
		if (noPosition) showLastingToast('warning', NO_POSITION_TOAST, noPosition);
		else endLastingToast(NO_POSITION_TOAST);
		// Its own id: the out-of-range notice clears it once the date places the object.
		if (arrival.outcome === 'unplaced') {
			showLastingToast('warning', UNPLACED_TOAST, m.object_no_position({ name: label }));
		} else endLastingToast(UNPLACED_TOAST);
	}

	/** A system barycenter has no radius of its own, and for every planet but
	 *  Pluto it sits inside the primary — framing on it would put the camera under
	 *  the cloud tops. Frame the primary instead, so a system page opens where its
	 *  planet's page does. */
	function framingBody(body: PositionedBody): PositionedBody {
		const planetId = dominantPlanetId(body.data.id);
		return (planetId ? ctx.getBody(planetId) : undefined) ?? body;
	}

	/** Camera distance that frames `body`, or its primary when it is a barycenter.
	 *  A barycenter whose primary has not streamed in yet would otherwise frame on
	 *  a zero radius, which is the inside-the-planet case again — hold at the
	 *  default distance until there is a body to measure. */
	function framingZoom(body: PositionedBody): number {
		const framed = framingBody(body);
		if (framed.data.radiusKm <= 0) return DEFAULT_VIEW.zoom;
		return minCameraDistance(framed) * 5;
	}

	/** The view a link to an object of another star lands on: its planetary
	 *  system where one is drawn, else the star at a distance. */
	function starSystemView(body: PositionedBody): ExtrasolarView {
		if (body.extrasolar?.rowClass === 'galaxy' && map.renderer)
			return map.renderer.galaxyView(body);
		return ctx.exoplanets.view(body.data.id) ?? extrasolarView(body);
	}

	function frameStarSystem(body: PositionedBody): void {
		const view = starSystemView(body);
		map.focusOnBody(body.data.id, view.distance, view.latitude, view.longitude);
	}

	// Default camera distance: dive close to model/cuboid bodies, hold back for
	// bare markers. Sync (isModelBearing, no fetch) so the camera moves at once.
	function framingDistanceFor(type: string, body: PositionedBody): number {
		if (type === UrlType.Extrasolar) return extrasolarView(body).distance;
		if (type === UrlType.Probe || type === UrlType.EarthSatellite) {
			return isModelBearing(body) ? minCameraDistance(body) * 5 : 0.005;
		}
		return framingZoom(body);
	}

	// Generic focus for the search bar, featured chips, and in-drawer links.
	const focusObject: FocusObject = (id, name, opts) => {
		void (async () => {
			const type = urlTypeFromId(id);
			const craft = type === UrlType.Probe || type === UrlType.EarthSatellite;
			// `moveCamera: false` re-anchors the focus with no fly (comet fragments).
			// A star with its halo in view is in sight already: the view turns to it.
			const turns = opts?.moveCamera === false || (isStarObjectId(id) && map.haloOnScreen(id));
			const arrival = await map.goTo(id, {
				// A page over the view leaves the camera on its object.
				camera: opts?.keepView ? 'none' : turns ? 'pan' : 'fly',
				// A star with planets, or a planet, frames its planetary system.
				view: (body) =>
					type === UrlType.Extrasolar
						? turns || opts?.keepView
							? {}
							: starSystemView(body)
						: (ctx.exoplanets.view(body.data.id) ?? {
								distance: framingDistanceFor(type, body),
								...(craft ? { latitude: DEFAULT_FRAMING_LAT, longitude: DEFAULT_FRAMING_LON } : {})
							}),
				// An extrasolar object lands on its live object, an alias too, under
				// the name of its record.
				commit: (body) =>
					appState.setFocus({
						type,
						id: body.extrasolar ? body.data.id : id,
						name: body.extrasolar ? (body.data.name ?? '') : name,
						tab: opts?.tab,
						featureType: opts?.featureType,
						keepView: opts?.keepView
					})
			});
			void reportArrival(arrival, id, name);
		})();
	};
	setContext('focusObject', focusObject);
	// Dev-only handle, beside the map's own: a headless test navigates the way a link does.
	if (import.meta.env.DEV || import.meta.env.VITE_BENCH_HOOK) {
		(window as unknown as Record<string, unknown>).__smFocusObject = focusObject;
	}

	// Feature picks from a collection page cross bodies: bring the host in and
	// point selectedBody at it, then the resolve effect below fetches its
	// nomenclature and frames the feature.
	const focusFeature: FocusFeature = (bodyId, featureId, name) => {
		void (async () => {
			const arrival = await map.goTo(bodyId, { camera: 'none' });
			void reportArrival(arrival, bodyId);
			if (!arrival.body) return;
			selectedBody = arrival.body;
			appState.setFeature({ bodyId, featureId, featureName: name });
		})();
	};
	setContext('focusFeature', focusFeature);

	type LaunchGround = { lat: number; lon: number; diameterM: number };

	async function rangeGround(slug: string): Promise<LaunchGround | null> {
		const range = await fetchLaunchRange(slug);
		return range && { lat: range.lat, lon: range.lon, diameterM: range.diameter_m };
	}

	/** Whether the page is still that of `slug`, with the camera on its planet. */
	const onLaunchSite = (slug: string) =>
		appState.view.groupSlug === slug && appState.view.id === EARTH_ID;

	// Open a /g/<slug> group view and take the camera to it, or to `place` on
	// the ground of a launch range.
	function openGroup(
		slug: string,
		name: string,
		{ figure, place }: { figure?: string; place?: LaunchGround } = {}
	) {
		flownSlug = slug;
		appState.setGroup(slug, name, { figure });
		void flyToGroup(slug, { orAnchor: true, place });
	}

	// `.raw`: see SpaceMap's `focusedBody` (avoids deep proxying of
	// position/satrec, which the renderer and SGP4 mutate).
	let selectedBody = $state.raw<PositionedBody | undefined>();
	/**
	 * Whether the ring-brightness pill is on screen: only on the ring
	 * catalogue tab, where the true optical depths (e.g. Jupiter, Uranus)
	 * show next to nothing. Both flags read outright so both stay tracked.
	 */
	let ringPillShown = $derived.by(() => {
		const rings = !!selectedBody && appState.view.tab === 'rings';
		const frames = framesDiffer;
		return rings && !frames;
	});
	// Leaving the tab takes the overexposed picture with it: it is not the
	// physical one, and nothing off this tab explains why the rings are lit.
	$effect(() => {
		if (!ringPillShown) settings.setOverexposeRings(false);
	});
	// Layer switches are not reactive state, and the sky pill follows them.
	const shownLayers = () => new Set(map.getLayers().filter((id) => map.isLayerVisible(id)));
	let visibleLayers = $state.raw(shownLayers());
	$effect(() => map.on('layerschange', () => (visibleLayers = shownLayers())));

	// The map takes every pinch on it, so a page zoomed by one elsewhere could not
	// be zoomed back.
	$effect(lockPageZoom);
	let clearSkyPillShown = $derived(constellationsWanted(settings, (id) => visibleLayers.has(id)));
	let nebulaPillShown = $derived(ctx.nebulaColoursShown);

	let mappedWorlds = $state.raw<readonly MappedWorld[]>([]);
	$effect(() => {
		fetchMappedWorlds()
			.then((worlds) => (mappedWorlds = worlds))
			.catch((err) => console.warn('[map] no surface maps:', err));
	});
	const scaledMap = $derived(ctx.scaledMap);
	/** The craft in focus, where it made a map that a reader can choose. */
	const mapCraft = $derived.by(() => (isNav ? undefined : selectedBody));
	const craftMaps = $derived(mapCraft ? mapsOfCraft(mappedWorlds, mapCraft.data.id) : []);
	let craftInitials = $state<string>();
	$effect(() => {
		craftInitials = undefined;
		if (!mapCraft || !craftMaps.length) return;
		const { id, name } = mapCraft.data;
		askNames([id, ...craftMaps.map(({ world }) => world.bodyId)]);
		let left = false;
		initialsOf(id, name ?? '')
			.then((initials) => {
				if (!left) craftInitials = initials;
			})
			.catch((err) => console.warn(`[map] no short name for ${id}:`, err));
		return () => (left = true);
	});
	const surfacePill = $derived.by(() => {
		if (!mapCraft || !craftMaps.length || framesDiffer) return null;
		const craft = nameOf(mapCraft.data.id) || mapCraft.data.name || '';
		return craftPill(craftMaps, { craft, short: craftInitials }, settings.surfaceMaps, nameOf);
	});
	/** A pick puts one map on its world. The default goes back on each world of the craft. */
	function pickCraftMap(picked: CraftPick | 'other'): void {
		if (picked === 'other') return;
		if (picked) settings.setSurfaceMap(picked.world.bodyId, picked.map.id);
		else for (const { world } of craftMaps) settings.setSurfaceMap(world.bodyId, null);
	}

	// A pill row above the nebula pill pushes it down among the phone buttons.
	let pillAboveNebula = $derived(
		framesDiffer || ringPillShown || surfacePill !== null || clearSkyPillShown
	);
	let mapPillShown = $derived(pillAboveNebula || nebulaPillShown);
	// A runtime switch: it hides the stars, and they go on loading as the camera moves.
	$effect(() => {
		map.setLayerVisible('starfield', settings.showStarfield);
	});
	// Camera-truth focus: stays set after the drawer closes since the renderer
	// keeps tracking that body. Drives what belongs to the body on screen, not
	// to the drawer: compass-north choices and the panorama traces.
	let cameraFocus = $state.raw<PositionedBody | undefined>();
	// The object of a page open over the view. The camera is on another object,
	// so no focus change brings it.
	const pageId = $derived(appState.view.pageId);
	/** Counts the loads that ended: the scene's bodies are not reactive. */
	let pageLoads = $state(0);
	// Read with the view, not after it: a body in the scene keeps the drawer mounted.
	const pageBody = $derived.by(() => {
		void pageLoads;
		return pageId === null ? undefined : ctx.getBody(pageId);
	});
	$effect(() => {
		const id = pageId;
		// The scene adds no object before its opening view.
		if (id === null || !cameraPlaced) return;
		return untrack(() => {
			if (pageBody) return;
			let cancelled = false;
			let error: unknown;
			void ctx
				.ensureBody(id, jdToDate(clock.jd))
				.catch((e: unknown) => {
					error = e;
				})
				.then(() => {
					if (cancelled) return;
					pageLoads++;
					if (ctx.getBody(id)) return;
					// Reported as a navigation to it. The camera's object keeps the entry.
					const outcome = error === undefined ? 'missing' : 'failed';
					console.warn(`[map] the page of ${id} did not open: ${outcome}`, error);
					void reportArrival({ outcome, error, flightMs: 0 }, id);
					appState.dropPage();
				});
			return () => {
				cancelled = true;
			};
		});
	});
	/** The body of the panel's object. A page over the view has its own. */
	const panelBody = $derived(pageId === null ? selectedBody : pageBody);
	/** `cameraFocus` is a landed probe: the camera orbits the body it stands on. */
	const cameraLanded = $derived(
		!!cameraFocus && !!map.cameraBody && map.cameraBody.data.id !== cameraFocus.data.id
	);
	let drawerHeightDvh = $state(0);
	let searchExpanded = $state(false);
	let searchBar = $state<SearchBar>();
	// The search overlay is fullscreen-modal on mobile but a non-modal side panel
	// on desktop, so only mobile inerts the background behind it.
	const desktop = new MediaQuery(MD_UP);
	const isMobileViewport = $derived(!desktop.current);
	const bgInert = $derived(searchExpanded && isMobileViewport);
	// False when the time bar would run into the bottom-end buttons.
	let timeBarFits = $state(true);
	// That search overlay is opaque, so the map under it can stop drawing.
	mapCover.hold(() => bgInert);
	let userPromotedCount = $state(0);
	/** The artist's impression in view, for its warning. */
	let impression = $state<Impression | null>(null);

	// Resolved feature record for the currently URL-pinned featureId. Driven by
	// the effect below; cleared when the URL has no feature or the lookup fails.
	let activeFeature = $state.raw<NomenclatureFeature | null>(null);
	// Plain (non-reactive) flag: only the URL-load case snaps the camera so
	// the page opens already-framed; in-session picks (search, label clicks,
	// browser nav) fly. Not `$state` so toggling it inside the effect doesn't
	// re-trigger it.
	let firstFeatureResolve = appState.view.featureId !== null;
	// URL camera for the feature snap, captured before boot-time camera syncs
	// overwrite appState.view, to restore a shared link's exact framing.
	const initialFeatureView =
		firstFeatureResolve && appState.view.framed
			? {
					latitude: appState.view.latitude,
					longitude: appState.view.longitude,
					zoom: appState.view.zoom,
					look: lookOf(appState.view)
				}
			: null;
	// Feature whose camera a 3D label click already drove (a pan in place). The
	// resolve effect skips re-driving it so the pan isn't restarted a beat later.
	let panFeatureId: number | null = null;
	// Ground framed before its host's spin landed sits in an unrotated frame:
	// it is framed again, the same way, once the spin arrives. Other bodies'
	// spins landing must not move a camera framed on a real pole.
	let reframe: {
		anchor: FeatureAnchor;
		move: 'turn' | 'snap';
		view: typeof initialFeatureView;
		/** Whether the page still asks for this ground. */
		wanted: () => boolean;
	} | null = null;

	/** Move the camera onto `anchor`, now and again once its host's spin is in. */
	function frameGround(
		anchor: FeatureAnchor,
		move: 'turn' | 'snap',
		wanted: () => boolean,
		view: typeof initialFeatureView = null
	) {
		const { hostId, featureId, lat, lon, diameterM } = anchor;
		reframe = ctx.getBody(hostId)?.orientation ? null : { anchor, move, view, wanted };
		map.focusOnFeature(hostId, featureId, lat, lon, diameterM, move, view);
	}

	/** The same for the ground of a launch label, under the page of its range. */
	function frameLaunch(slug: string, { lat, lon, diameterM }: LaunchGround, move: 'turn' | 'snap') {
		frameGround({ hostId: EARTH_ID, featureId: null, lat, lon, diameterM }, move, () =>
			onLaunchSite(slug)
		);
	}

	const northChoices = $derived.by(() => {
		void ctx.bodies.orientationVersion; // re-run when system data lands orientation
		void ctx.bodies.planeVersion; // and when an extrasolar system lands its plane
		return getNorthChoices(cameraFocus, ctx, cameraLanded);
	});
	// Primitives, so the view's clock ticks wake neither.
	const northRef = $derived(appState.view.north);
	const viewId = $derived(appState.view.id);
	const northChoice = $derived(resolveNorthChoice(northChoices, northRef));

	// One derived per end, not one object: `view` ticks twice a second, and an
	// object derived from it would get a fresh identity each tick, waking every
	// consumer's effects. Primitives compare equal.
	// `isNav`, not the presence of both ends, decides which sidebar renders —
	// the destination is null on the empty form.
	const isNav = $derived(appState.view.type === UrlType.Nav);
	const navFrom = $derived(isNav ? appState.view.navFrom : null);
	const navTo = $derived(isNav ? appState.view.navTo : null);
	const navFromFeature = $derived(isNav ? appState.view.navFromFeature : null);
	const navToFeature = $derived(isNav ? appState.view.navToFeature : null);
	const navFromPlace = $derived(isNav ? appState.view.navFromPlace : null);
	const navToPlace = $derived(isNav ? appState.view.navToPlace : null);
	// A star has a page here, so a click on one takes the focus. Not on a trip,
	// which would take the star as its end.
	$effect(() => map.setStarSelectEnabled(!isNav));
	// The Sun's name stands for a solar system end from outside. A star or a
	// planet of another system has only its own.
	$effect(() => {
		map.setTripEnds([navFrom, navTo].filter((id) => id !== null));
	});

	// Group route wins over body focus: the camera may be parked on the anchor
	// body. A trip owns the sidebar outright: the destination is focused, but
	// the panel beside it is about the journey, not the body.
	const focusable = $derived.by((): Focusable | null => {
		if (isNav) return null;
		const page = pageOf(appState.view);
		if (page.kind === 'group') return page;
		const body = panelBody;
		if (!body?.data.id) return null;
		// The view's own feature only: a camera that left it may report the host first.
		if (page.kind === 'feature' && activeFeature?.featureId === page.featureId) {
			return { kind: 'feature', body, feature: activeFeature };
		}
		const star = body.extrasolar;
		if (star) return { kind: 'star', body, record: star.record };
		const planet = body.exoplanet;
		if (planet) return { kind: 'planet', body, anchor: planet };
		return { kind: 'body', body };
	});

	/** The drawer's feature, where it has one, as the camera finds it on its host. */
	const drawerFeature = $derived.by((): FeatureAnchor | null => {
		if (focusable?.kind !== 'feature') return null;
		const { featureId, lat, lon, diameterM } = focusable.feature;
		return { hostId: focusable.body.data.id, featureId, lat, lon, diameterM };
	});

	/** How far over a feature its zoom button puts the camera. */
	function featureFraming(feature: FeatureAnchor, host: PositionedBody): number {
		return featureStandoff(feature.diameterM, effectiveRadiusKm(host.data));
	}

	/** Whether the camera frames the drawer's feature or landed probe. Measured
	 *  from the object, because the camera orbits the host's centre. Undefined
	 *  for other objects. */
	const groundFramed = $derived.by((): boolean | undefined => {
		void appState.view.zoom;
		void appState.view.latitude;
		void appState.view.longitude;
		const body = panelBody;
		if (!body) return undefined;
		const feature = drawerFeature;
		const range = map.groundRange(feature ?? body.data.id);
		if (range === null) return feature ? false : undefined;
		return range <= (feature ? featureFraming(feature, body) : framingZoom(body)) * 4;
	});

	/** The opening view has no panel yet. A page of the catalogue opens with
	 *  one, and its name may not be known: the URL's is not read. */
	let opening = $state(!openedOnSearch);
	$effect(() => {
		if (focusable) opening = false;
	});
	/** Whether the view promises a detail panel. `focusable` only fills once
	 *  the scene has streamed the body in and framed it, seconds later on a cold
	 *  load. Closing the drawer keeps what the camera is on (a body, or a
	 *  feature) and drops the name, so past the opening a name or a group is
	 *  what marks a panel rather than an anchor. */
	const panelNamed = $derived(opening || Boolean(appState.view.groupSlug || appState.view.name));
	// Two steps: the compiler has dropped the parentheses of an `&&` over an
	// `||` group inside one `$derived`.
	const panelPromised = $derived(!isNav && panelNamed);
	/** The placeholder frame is up: the panel is promised but not built yet. */
	const sidebarPending = $derived(panelPromised && !focusable);
	/** How much of the viewport the mobile sheet takes, the placeholder's own
	 *  collapsed height included, so the buttons it lifts don't drop and rise
	 *  again as the real sheet takes over. */
	const panelHeightDvh = $derived(
		sidebarPending && isMobileViewport
			? (SHEET_COLLAPSED_PX / window.innerHeight) * 100
			: drawerHeightDvh
	);
	/** The placeholder frame is on screen — either promised by the URL, or
	 *  standing in while the drawer chunk arrives. */
	const placeholderUp = $derived(sidebarPending || (Boolean(focusable) && !DetailDrawer));
	/** Latched for as long as the panel lives: the real drawer mounts on the tick
	 *  the placeholder leaves, and has to know it is taking over a frame that is
	 *  already drawn (see MobileSheet's `inPlace`). */
	let placeholderHeld = $state(false);
	$effect(() => {
		if (placeholderUp) placeholderHeld = true;
		else if (!focusable) placeholderHeld = false;
	});
	/** What the panel will be about, for chrome that has to guess before the
	 *  focusable exists. */
	const pendingKind = $derived.by((): 'body' | 'feature' | 'group' | 'star' => {
		const page = pageOf(appState.view);
		if (page.kind !== 'object') return page.kind;
		return isStarObjectId(page.id) ? 'star' : 'body';
	});

	// The drawer chunk loads the first time anything is focused — or the first
	// time the URL says something will be, so the fetch overlaps the scene boot
	// instead of following it. Latched, not scheduled: `focusable` takes a fresh
	// identity on every view reassignment (twice a second), and a re-run that
	// cancelled an idle callback to book another one never let the first mature.
	//
	// Holding it back to the end of phase 1 was measured and dropped: the parse
	// only lands further into minor streaming, which costs the same, and the
	// panel arrives ~1.5s later.
	let drawerRequested = false;
	$effect(() => {
		if (drawerRequested || DetailDrawer || (!focusable && !sidebarPending)) return;
		drawerRequested = true;
		void lazyImport(() => import('./detail/DetailDrawer.svelte')).then((mod) => {
			if (mod) DetailDrawer = mod.default;
		});
	});

	/** What the panel is about, while one is up or promised. A primitive:
	 *  `view` is replaced twice a second. */
	const panelSubject = $derived.by(() => {
		if (!panelPromised && !focusable) return null;
		return viewPageKey(appState.view);
	});

	// The payload the drawer will read and the name of its subject, asked for
	// from what the view names rather than when the scene has streamed that
	// body in and the chunk has landed. Keyed by URL in the bundle cache, so
	// the drawer's own load joins these requests.
	$effect(() => {
		const key = panelSubject;
		if (key === null) return;
		untrack(() => {
			const page = pageOf(appState.view);
			let subject: PageSubject;
			if (page.kind === 'group' && page.figure) {
				subject = { kind: 'figure', slug: page.slug, figure: page.figure };
			} else if (page.kind === 'group') {
				void prefetchGroupDetail(page.slug);
				subject = { kind: 'group', slug: page.slug };
			} else if (page.kind === 'feature') {
				void prefetchFeatureDetail(page.bodyId, page.featureId);
				subject = page;
			} else {
				// A star's records are the page's own lookup, already on their way.
				if (!isExtrasolarObjectId(page.id)) void prefetchObjectDetail(page.id);
				subject = { kind: 'body', id: page.id, localized: ctx.getBody(page.id)?.data.hasLocalized };
			}
			// The view takes the export's name as soon as it is read, and the title
			// and the URL with it.
			fetchPageName(subject).then(
				(name) => {
					if (panelSubject === key) appState.replaceFocusName(name);
				},
				// The panel's own load reports a bundle that does not come.
				() => {}
			);
		});
	});

	/** The focused craft, when one is focused and the planner isn't up — the
	 *  strip is one slot, and a trip being planned owns it. */
	let focusedProbeId = $derived(
		!isNav && selectedBody?.data.id.startsWith('probe-') ? selectedBody.data.id : null
	);
	/** What the strip calls the craft. Under a page over the view, the view's
	 *  name is the page's. */
	const focusedProbeName = $derived(
		isOverView(appState.view) ? selectedBody?.data.name : appState.view.name
	);

	// Latched like the drawer, so that a re-run cannot start a second load.
	let tripRequested = false;
	let probeTimelineRequested = false;
	$effect(() => {
		if (isNav && !tripRequested) {
			tripRequested = true;
			void lazyImport(() => import('./detail/travel/TravelDrawer.svelte')).then((mod) => {
				if (mod) TravelDrawer = mod.default;
			});
			void lazyImport(() => import('./detail/travel/TripTimeline.svelte')).then((mod) => {
				if (mod) TripTimeline = mod.default;
			});
		}
		if (SHOW_PROBE_TIMELINE && focusedProbeId && !probeTimelineRequested) {
			probeTimelineRequested = true;
			void lazyImport(() => import('./detail/probes/ProbeTimeline.svelte')).then((mod) => {
				if (mod) ProbeTimeline = mod.default;
			});
		}
	});

	// The planner hands out the plan, its options, and its hazards separately,
	// and choosing a trajectory changes all three, so the redraw waits for
	// them to settle rather than building the whole overlay three times.
	let travelDrawQueued = false;
	function drawTravel(): void {
		if (travelDrawQueued) return;
		travelDrawQueued = true;
		queueMicrotask(() => {
			travelDrawQueued = false;
			map.setTravelPath(travelPlan, travelOptions, labelHazards(travelHazards), travelSteps());
		});
	}

	/** The trip's steps, as the map draws them: dots on the arc that press their
	 *  own timeline card, a phase at its start. The end orbits stay off it: they
	 *  are rings, not things that happen on it.
	 *
	 *  Steps at one instant and one body are one burn the engine made as one —
	 *  a plane change and the insertion or raise it rides — so they share a dot
	 *  named for both rather than stacking two labels on the same point. A phase
	 *  or the arrival at a step's instant is already marked by that step's dot. */
	function travelSteps(): PathStep[] {
		if (!travelPlan) return [];
		const steps: PathStep[] = [];
		const entries = timeline?.entries ?? [];
		for (const entry of entries) {
			if (entry.kind === 'start-orbit' || entry.kind === 'final-orbit') continue;
			const together = steps[steps.length - 1];
			if (together && together.jd === entry.startJd) {
				if (entry.isPhase || entry.kind === 'arrival') continue;
				if (together.bodyId === entry.bodyId) {
					together.name += m.travel_list_separator() + legLabel(entry.kind);
					continue;
				}
			}
			steps.push({
				id: entry.id,
				kind: entry.kind,
				bodyId: entry.bodyId,
				jd: entry.startJd,
				name: legLabel(entry.kind),
				when: formatTripDate(entry.startJd, entries[0].startJd),
				onPick: () => pickStep(entry)
			});
		}
		return steps;
	}

	/** What pressing a step dot does: the timeline's own pick when it is up,
	 *  otherwise the same seek by hand. */
	function pickStep(entry: TimelineEntry): void {
		if (tripTimeline) {
			tripTimeline.pickId(entry.id);
			return;
		}
		clock.setJD(entry.startJd);
		const path = travelPlan?.path;
		const craft = path ? craftPositionAt(path, entry.startJd) : null;
		if (craft) {
			focusTimeline({ kind: 'point', centerId: craft.centerId, r: craft.r, track: true });
		} else if (entry.bodyId) {
			focusTimeline({ kind: 'body', bodyId: entry.bodyId });
		}
	}

	/** Look at whatever part of the trip the timeline was asked about. Never an
	 *  approach fly: reading a trip is picking places on a map from the vantage
	 *  built to read it from, and a fly throws that vantage away, especially
	 *  under autoplay. A tracked point moves now; the rest swings over. */
	function focusTimeline(target: TimelineFocus): void {
		if (target.kind === 'body') focusCameraOn(target.bodyId);
		else if (target.track) map.trackPathPoint(target.centerId, target.r);
		else map.focusOnPathPoint(target.centerId, target.r);
	}

	/** For a navigation inside the planner, whose panel tells the rest: only a
	 *  load that failed is the page's to say. */
	function reportFailed(arrival: Arrival, id: string): void {
		if (arrival.outcome === 'failed') void reportArrival(arrival, id);
		// The message of an earlier failure goes once a navigation ends well.
		else if (arrival.outcome !== 'superseded') endLastingToast(NO_POSITION_TOAST);
	}

	// Look at a body without touching the URL. On /nav the trip owns the URL, so
	// the ordinary focus path would close the planner to look at one of its own
	// waypoints.
	function focusCameraOn(id: string): void {
		// The trip owns the date: the clock stays.
		void map
			.goTo(id, { clock: 'keep', camera: 'pan' })
			.then((arrival) => reportFailed(arrival, id));
	}

	/** True when a trip opens with the whole of it on screen. Inside the solar
	 *  system the vantage stays the reader's. */
	function framedWhole(from: string | null, to: string | null): boolean {
		if (from === null || to === null) return false;
		return systemOf(from) !== SUN_ID || systemOf(to) !== SUN_ID;
	}

	/** Where a trip takes the camera to show it whole, as the `view` of `goTo`.
	 *  Null when the camera can stay where it is. */
	function tripViewOf(from: string | null, to: string | null) {
		const start = from === null ? null : ctx.getBody(from)?.data;
		const end = to === null ? null : ctx.getBody(to)?.data;
		if (!start || !end || !framedWhole(start.id, end.id)) return null;
		const { trip } = appState.view;
		const ball = tripBall(start, end, trip);
		if (ball) return map.tripBallView(end.id, ball, tripInsets());
		return map.tripView(start.id, end.id, tripInsets(), starRingKm(start, end, trip));
	}

	/** The trip timeline's band at the foot of a desktop map, rem: its lift off
	 *  the edge and one row of cards. */
	const TRIP_TIMELINE_REM = 17;

	/** What the page covers of the map on a trip: the sidebar and the trip
	 *  timeline on a desktop, the sheet at its middle stop on a phone. The
	 *  timeline comes up only once a route is picked, so its band is kept clear
	 *  from the start. */
	function tripInsets(): ScreenInsets {
		const style = getComputedStyle(document.documentElement);
		const rem = parseFloat(style.fontSize) || 16;
		if (isMobileViewport) {
			return { top: 4 * rem, right: rem, bottom: TRIP_SHEET_MID * window.innerHeight, left: rem };
		}
		const panel = detailPanelPx(style);
		const side = 4.5 * rem;
		const rtl = style.direction === 'rtl';
		return {
			top: 4 * rem,
			right: rtl ? panel : side,
			bottom: TRIP_TIMELINE_REM * rem,
			left: rtl ? side : panel
		};
	}

	// The opening view frames a whole trip on the ends it reads once the renderer
	// is up. The trip effect frames the ends after those.
	let viewOpened = false;
	/** The stream of the latest ends of the trip. */
	let tripEnds: Promise<unknown> = Promise.resolve();

	/** Wait till the latest ends of the trip are streamed in. The planner can
	 *  move an end while an earlier one streams. */
	async function latestTripEnds(): Promise<void> {
		let ends: Promise<unknown>;
		do {
			ends = tripEnds;
			await ends;
		} while (ends !== tripEnds);
	}

	// A non-resident trip end (probe, small body) has no elements to transfer
	// from: stream it in like focusObject would, then frame the destination.
	// Covers swaps and origin changes, which bypass setFocus.
	$effect(() => {
		if (!isNav) return;
		const to = navTo;
		// The clock ticks twice a second; reading it tracked would re-run this on
		// every tick.
		const at = jdToDate(untrack(() => clock.jd));
		const ends = [navFrom, to].filter((id) => id !== null);
		// Neither end chosen: nothing to stream, nothing to re-frame.
		if (ends.length === 0) return;
		// A vantage on a whole trip needs both of its ends.
		const whole = framedWhole(navFrom, to);
		const opening = !viewOpened;
		// With nowhere to go yet, the departure is the subject.
		const framed = to ?? ends[0];
		const streamed = Promise.all(
			ends.map((id) => {
				// `goTo` streams in the end it goes to. A vantage needs both ends before that.
				const leftToGoTo = id === framed && !whole;
				return leftToGoTo || ctx.getBody(id)
					? Promise.resolve()
					: ctx
							.ensureBody(id, at)
							.catch((e) => console.warn(`[map] trip end ${id} could not be streamed in:`, e));
			})
		);
		tripEnds = streamed;
		let cancelled = false;
		void (async () => {
			await streamed;
			// The opening view frames a whole trip.
			if (cancelled || (whole && opening)) return;
			// The camera goes only as far as the trip needs.
			const view = tripViewOf(navFrom, to);
			if (!view && untrack(() => cameraFocus?.data.id) === framed) return;
			// Else the camera pans and keeps the vantage of the reader. The trip owns the date.
			const camera = view ? { camera: 'fly' as const, view } : { camera: 'pan' as const };
			reportFailed(await map.goTo(framed, { clock: 'keep', ...camera }), framed);
		})();
		// Older ends must not move the camera after newer ones.
		return () => {
			cancelled = true;
		};
	});

	// Everything the panel displaces moves on this, the placeholder frame
	// included, so the chrome settles at first paint rather than jumping when
	// the real drawer lands. It also stands in for the collapsed search pill,
	// which the sidebar covers on desktop.
	const sidebarOpen = $derived(Boolean(focusable) || isNav || sidebarPending);

	// Desktop inset: park chips just past the detail sidebar (and the search
	// button beside it) when open, else the collapsed 240px search bar. Mobile
	// stacks them below instead.
	const featuredStart = $derived(
		sidebarOpen ? 'calc(var(--detail-panel) + 3.5rem)' : 'calc(240px + 2rem)'
	);

	// The toasts are the layout's, so the map tells them where its controls leave
	// room: beside the button column, below the pills, and below the chips where
	// these reach under them.
	let pillsPx = $state(0);
	let chipsSparePx = $state(0);
	const chipsShown = $derived(
		searchEnabled && !searchExpanded && !(isMobileViewport && mapPillShown)
	);
	const chipsReachToasts = $derived.by(() => {
		if (!chipsShown) return false;
		const root = getComputedStyle(document.documentElement);
		// The chip row ends 3.5rem past the toasts, and a gap of 1rem stays between.
		const toastsPx =
			parseFloat(root.getPropertyValue('--toast-width')) + 4.5 * parseFloat(root.fontSize);
		return chipsSparePx < toastsPx;
	});
	$effect(() => {
		const searchRow = isMobileViewport && searchEnabled;
		const row = searchRow
			? // A phone's open search has its filter row where the chips were.
				chipsReachToasts || searchExpanded
				? '7.5rem'
				: '4.125rem'
			: chipsReachToasts
				? '4rem'
				: '1rem';
		const pills = mapPillShown ? `4.125rem + ${pillsPx}px + 0.5rem` : '0rem';
		// A desktop shows the search or the sidebar at the start side, never both.
		const beside = isMobileViewport
			? 'var(--safe-start)'
			: searchExpanded
				? 'var(--safe-start) + 1rem + var(--search-panel)'
				: sidebarOpen
					? 'var(--detail-panel)'
					: 'var(--safe-start)';
		const place = {
			'--toast-top': `calc(var(--safe-top) + max(${row}, ${pills}))`,
			'--toast-start': `calc(${beside} + 1rem)`,
			'--toast-end': 'calc(var(--safe-end) + 4.5rem)',
			// Over a phone's sheets and search, under its fullscreen menus. On a
			// desktop, under the menus that open as popovers over the same corner.
			'--toast-z': isMobileViewport ? '58' : '40'
		};
		const { style } = document.documentElement;
		for (const [name, value] of Object.entries(place)) style.setProperty(name, value);
		return () => {
			for (const name of Object.keys(place)) style.removeProperty(name);
		};
	});

	// Desktop shows the sidebar or search, never both: the one opened last stays.
	$effect(() => {
		if (sidebarOpen && !isMobileViewport) searchBar?.collapse();
	});

	function openSearchBesideSidebar() {
		// Not closeTravel: it lands on a trip's end, whose panel would open.
		closeDetail(false);
		searchBar?.open();
	}

	function openSearch() {
		if (sidebarOpen && !isMobileViewport) openSearchBesideSidebar();
		else searchBar?.open();
	}

	// The toast that asks for the human check opens search as the page does.
	$effect(() => onOpenSearch(openSearch));

	function onWindowKey(e: KeyboardEvent) {
		if (!searchEnabled || !isSearchShortcut(e)) return;
		e.preventDefault();
		openSearch();
	}

	// `refocusMain` off when the caller takes focus itself; otherwise focus
	// silently falls to <body> once the drawer unmounts.
	function closeDetail(refocusMain = true) {
		// One teardown path: no second drawer left under a feature/group close.
		// The feature stays resolved, for the camera may stay on it.
		const anchorId = selectedBody?.data.id ?? appState.view.id;
		selectedBody = undefined;
		opening = false;
		appState.closeDetail(anchorId);
		drawerHeightDvh = 0;
		if (refocusMain) tick().then(() => document.getElementById('main-content')?.focus());
	}

	function closeTravel(refocusMain = true) {
		// Closing a trip lands on whichever end is framed, or on the body the
		// camera was left with when neither end is chosen.
		const id = navTo ?? navFrom ?? appState.view.id;
		appState.setFocus({ type: urlTypeFromId(id), id, name: '' });
		if (refocusMain) tick().then(() => document.getElementById('main-content')?.focus());
	}

	// A ref is dropped only once the place surely cannot give it: one whose
	// data is still on its way stays, so a link keeps its north meanwhile.
	$effect(() => {
		void ctx.bodies.orientationVersion; // re-ask as system data lands
		void ctx.bodies.planeVersion; // and as a star system's plan does
		const ref = northRef;
		const focus = cameraFocus;
		if (ref === null || !focus || focus.data.id !== viewId) return;
		if (northRefHolds(ref, focus, ctx, cameraLanded) === false) appState.setNorth(null);
	});

	// Repopulate selectedBody from ctx when a feature is picked on the body a
	// closed drawer left the camera on: same-body picks emit no onFocusChange.
	// A closed drawer's feature has no name, and no panel.
	$effect(() => {
		if (selectedBody) return;
		if (appState.view.featureId === null || !appState.view.name) return;
		const target = ctx.getBody(appState.view.id);
		if (target) selectedBody = target;
	});

	$effect(() => {
		void ctx.bodies.orientationVersion;
		void activeFeature;
		const r = reframe;
		if (!r || !ctx.getBody(r.anchor.hostId)?.orientation) return;
		if (untrack(r.wanted)) frameGround(r.anchor, r.move, r.wanted, r.view);
		else reframe = null;
	});

	// Resolve `view.featureId` → `activeFeature`: the one path that frames the
	// feature and names it, panel or not. A feature id the body's nomenclature
	// lacks is cleaned out of the URL, with a log so it isn't silent.
	$effect(() => {
		const fid = appState.view.featureId;
		if (fid === null) {
			activeFeature = null;
			map.setSelectedFeature(null);
			return;
		}
		// The camera has the host once it lands; a cross-body pick hands it to
		// the panel first. Until either has it, wait.
		const body = [cameraFocus, selectedBody].find((b) => b?.data.id === viewId);
		if (!body) return;
		// Same feature already resolved: skip the refetch.
		if (activeFeature?.featureId === fid) return;
		const bodyId = body.data.id;
		let cancelled = false;
		fetchBodyNomenclature(bodyId)
			.then((features) => {
				if (cancelled || appState.view.featureId !== fid) return;
				const found = features.find((f) => f.featureId === fid);
				if (found) {
					activeFeature = found;
					map.setSelectedFeature(fid);
					// A label click already panned the camera in place; re-driving here
					// would restart the animation a beat later and hitch. Only the
					// effect-only paths (deep-link, browser nav) drive from here.
					if (panFeatureId === fid) {
						panFeatureId = null;
						reframe = null;
					} else {
						const move = firstFeatureResolve ? 'snap' : 'turn';
						const view = firstFeatureResolve ? initialFeatureView : null;
						const { lat, lon, diameterM } = found;
						frameGround(
							{ hostId: bodyId, featureId: fid, lat, lon, diameterM },
							move,
							() => activeFeature?.featureId === fid,
							view
						);
					}
					firstFeatureResolve = false;
				} else {
					console.warn(
						`[map] Feature ${fid} not found on ${bodyId}; clearing URL feature selection.`
					);
					appState.clearFeature(body.data.name ?? '');
				}
			})
			.catch((err) => {
				// A failed fetch says nothing of the feature: the URL keeps it, but
				// the one it was replacing is gone.
				if (cancelled) return;
				console.warn(`[map] Failed to resolve feature ${fid} on ${bodyId}:`, err);
				activeFeature = null;
				map.setSelectedFeature(null);
			});
		return () => {
			cancelled = true;
		};
	});

	// Prompt a reload when data looks stale after a redeploy (rotated `?v=`
	// tokens): on a tab-refocus version change or repeated refresher failures.
	// The whole tab is stale then, so the toast outlives the map.
	onMount(() => {
		const showStale = () =>
			showLastingToast('warning', 'data-stale', m.new_data_available(), {
				action: { label: m.reload(), onClick: () => location.reload() }
			});
		const off = map.on('datastale', showStale);
		const stopWatch = watchDataVersion(showStale);
		return () => {
			off();
			stopWatch();
		};
	});

	let openingView = Promise.resolve();
	onMount(() => {
		openingView = openInitialView()
			.catch((e) => {
				// Before the scene is up, a failure here is the page's: with no error
				// to show, the loading bar would stay for good.
				if (ctx.loading) ctx.fail(e);
				else console.error('[map] the opening view failed:', e);
			})
			.finally(() => {
				viewOpened = true;
				cameraPlaced = true;
				searchLinkOpening = false;
				map.showOpeningView();
			});
	});

	async function openInitialView(): Promise<void> {
		// An alias opens its live object where the server could not redirect it.
		// The planner moves the ends of a trip itself.
		if (!isNav && isExtrasolarObjectId(appState.view.id)) await followAlias(appState.view.id);
		const initialId = appState.view.id;
		// URL camera framing, restored onto the real target once it loads: the
		// renderer settles its initial focus on the parent while the target's
		// chunk is still streaming.
		const {
			latitude,
			longitude,
			zoom,
			pitch,
			bearing,
			framed,
			groupSlug: siteSlug
		} = appState.view;
		// Pre-load the filter so the first earth-zone pass lands filtered: no
		// flash of full SATCAT before the reload kicks in.
		if (appState.view.type === UrlType.Group && appState.view.groupSlug) {
			await ctx.applyGroupFilter(appState.view.groupSlug);
		}
		const openingSite =
			siteSlug && isLaunchSiteSlug(siteSlug) && initialId === EARTH_ID && !framed
				? {
						slug: siteSlug,
						ground: Promise.all([rangeGround(siteSlug), loadRadii(EARTH_ID)]).then(([at]) => at)
					}
				: null;
		// Home faces the Sun, which needs no spin and nothing more loaded: it
		// shows as soon as the map draws, not after the rest of the opening.
		const home =
			!isNav &&
			!openingSite &&
			initialId === EARTH_ID &&
			!framed &&
			appState.view.featureId === null;
		const homeShown = home
			? map.open().then(
					() => {
						const shown = map.snapToBodyFacing(
							EARTH_ID,
							SUN_ID,
							DEFAULT_VIEW_ELEVATION_DEG,
							DEFAULT_VIEW.zoom
						);
						if (shown) map.showOpeningView();
						return shown;
					},
					// The opening below reports it.
					() => false
				)
			: Promise.resolve(false);
		// The opening navigation: the clock goes to a date the target has a place
		// at before the scene loads, so the load is for that date. The camera is
		// placed below, by what the URL asks for.
		// A trip owns its dates, and its panel tells what the map cannot place.
		const arrival = await map.goTo(initialId, { camera: 'none', clock: isNav ? 'keep' : 'snap' });
		// Error screen already shown: no toast over it. A later navigation (the
		// trip's own, a mission's) owns the camera from here.
		if (ctx.error) return;
		if (!isNav) void reportArrival(arrival, initialId);
		if (arrival.outcome === 'superseded') return;
		const placed = arrival.outcome === 'placed' ? arrival.body : undefined;
		if (placed && appState.view.featureId !== null) {
			// Feature deep-link: the featureId→activeFeature effect frames the
			// camera on the feature seat. Skip host framing here, it runs after
			// that effect and would clobber the feature focus.
		} else if (placed) {
			const trip = isNav && !framed;
			// The vantage needs the place of both ends, and the planner can move an
			// end while the page opens.
			if (trip && framedWhole(navFrom, navTo)) await latestTripEnds();
			const target = navTo ?? initialId;
			// The trip effect frames the ends that move after this read.
			viewOpened = true;
			const view = trip ? tripViewOf(navFrom, navTo) : null;
			const ground = await openingSite?.ground;
			if (openingSite && !onLaunchSite(openingSite.slug)) {
				// Left while its ground loaded: the camera belongs to the new page.
			} else if (openingSite && ground) {
				frameLaunch(openingSite.slug, ground, 'snap');
			} else if (openingSite) {
				// A range with no ground of its own: the whole Earth.
				map.snapToBody(initialId, latitude, longitude, zoom);
			} else if (view) {
				// A trip opens with the whole of it on screen.
				reportFailed(await map.goTo(target, { clock: 'keep', camera: 'fly', view }), target);
			} else if (initialId === EARTH_ID && !framed) {
				// Home view (`/` redirects here): Earth looking sunward, tilted above the
				// ecliptic. Once on screen it is the reader's to turn: placed again only
				// for a clock that moved since.
				if (!(await homeShown) || arrival.clockMoved)
					map.snapToBodyFacing(initialId, SUN_ID, DEFAULT_VIEW_ELEVATION_DEG, DEFAULT_VIEW.zoom);
			} else if (isExtrasolarObjectId(initialId) && !framed) {
				// A planetary system or a galaxy from above its plane. A star without
				// planets from the Sun's side: behind it, the sky it is seen against from home.
				const framing = starSystemView(placed);
				if (framing.latitude !== undefined && framing.longitude !== undefined) {
					map.snapToBody(initialId, framing.latitude, framing.longitude, framing.distance);
				} else {
					map.snapToBodyFrom(initialId, SUN_ID, framing.distance);
				}
			} else if (!framed) {
				// No URL camera: frame by the target's size/model, same as search. The
				// target's own type, since on a group page the view's is the group's.
				const distance = framingDistanceFor(urlTypeFromId(initialId), placed);
				map.snapToBody(initialId, DEFAULT_FRAMING_LAT, DEFAULT_FRAMING_LON, distance);
			} else if (cameraFocus?.data.id !== initialId) {
				// Explicit URL camera, but the renderer settled on the parent while
				// the target streamed: snap onto it (no fly, opens already framed).
				map.snapToBody(initialId, latitude, longitude, zoom, { pitch, bearing });
			}
		} else if (isNav) {
			// A trip end the scene cannot place is the panel's story to tell.
			// Falling back to the default view would drop the whole trip out of
			// the URL, so only the camera moves, onto the other end, which is
			// what the empty form frames anyway.
			const fromId = navFrom;
			const departure = fromId === null ? null : ctx.getBody(fromId);
			if (fromId && departure) {
				map.snapToBody(
					fromId,
					DEFAULT_FRAMING_LAT,
					DEFAULT_FRAMING_LON,
					framingDistanceFor(urlTypeFromId(fromId), departure)
				);
			}
		} else if (arrival.outcome === 'missing') {
			// An unknown URL opens home. `reportArrival` said why.
			appState.setFocus({ type: DEFAULT_VIEW.type, id: DEFAULT_VIEW.id, name: DEFAULT_VIEW.name });
			map.snapToBodyFacing(DEFAULT_VIEW.id, SUN_ID, DEFAULT_VIEW_ELEVATION_DEG, DEFAULT_VIEW.zoom);
		} else if (arrival.body) {
			// No place to open on: the default view, and the object keeps the focus.
			map.snapToBodyFacing(
				DEFAULT_VIEW.id,
				SUN_ID,
				DEFAULT_VIEW_ELEVATION_DEG,
				DEFAULT_VIEW.zoom,
				initialId
			);
		}
	}

	/** Put the live object of an alias in the view, in place of the alias. */
	async function followAlias(id: string): Promise<void> {
		const live = await extrasolarAlias(id);
		if (!live) return;
		// Under a page over the view the alias is the camera's, not the page's.
		if (isOverView(appState.view)) appState.setPageFocus(live.id);
		else appState.replaceFocus(live.id, live.name);
	}

	// A primitive: `view` is replaced twice a second, and the filter is asked
	// for when the group changes, not on each of those.
	const groupSlug = $derived(
		appState.view.type === UrlType.Group && appState.view.groupSlug ? appState.view.groupSlug : null
	);
	const figure = $derived(appState.view.figure);
	$effect(() => applyGroupFilter(groupSlug));

	// A sky page shows its sky for as long as it is in view. It waits for the
	// opening view, which places the camera.
	let cameraPlaced = $state(false);
	let skyOpening = true;
	$effect(() => {
		if (!cameraPlaced) return;
		const slug = groupSlug;
		const sky = pageSkyOf(slug, skyOpening, figure);
		skyOpening = false;
		settings.setPageSky(sky);
	});
	// The setting outlives this map, and the next one must not open on it.
	$effect(() => () => settings.setPageSky(null));

	function applyGroupFilter(slug: string | null): void {
		const name = untrack(() => appState.view.name) || (slug ?? '');
		endLastingToast(GROUP_FILTER_TOAST);
		ctx.applyGroupFilter(slug).catch((e) => {
			// On the opening view this is the load's failure, shown as one. A group
			// the reader left has nothing to say.
			if (gone || ctx.loading || ctx.error || slug !== groupSlug) return;
			console.warn(`[map] group filter for ${slug} did not load:`, e);
			// The scene shows every object till then, so the way back is on the toast.
			showLastingToast('warning', GROUP_FILTER_TOAST, m.object_load_failed({ name }), {
				action: { label: m.retry(), onClick: () => applyGroupFilter(slug) }
			});
		});
	}

	// A page opened by a link, in the map or to it, moves the camera to the lead
	// member only, and one that came with its camera does not move it.
	let flownSlug: string | null = null;
	$effect(() => {
		const slug = groupSlug;
		const ready = cameraPlaced && map.renderer !== null;
		if (!slug) flownSlug = null;
		if (!slug || !ready || slug === flownSlug) return;
		flownSlug = slug;
		untrack(() => {
			if (isCameraFree(appState.view)) void flyToGroup(slug);
		});
	});

	/** Whether the camera can be on an object: it has a place at some date. */
	async function hasPlace(id: string): Promise<boolean> {
		const windows = await coverageOf(id).catch((e) => {
			console.warn(`[map] no place read for ${id}:`, e);
			return [];
		});
		return windows.length > 0;
	}

	/** Fly to the lead member of the open group: a mission's primary probe, the
	 *  best known of a kind of star or galaxy. A camera already on a member
	 *  stays, as does one among the stars when the lead is there too: a page
	 *  lists only its best-known members. Without a lead to fly to, `orAnchor`
	 *  frames the group's anchor: for a launch range its ground, or `place` on it. */
	async function flyToGroup(
		slug: string,
		{ orAnchor = false, place }: { orAnchor?: boolean; place?: LaunchGround } = {}
	): Promise<void> {
		// The opening view places the camera first.
		await openingView;
		if (appState.view.groupSlug !== slug) return;
		if (orAnchor && isLaunchSiteSlug(slug)) await moveToLaunchSite(slug, place);
		else await moveToGroup(slug, orAnchor);
		if (appState.view.groupSlug === slug) appState.settleCamera();
	}

	async function moveToLaunchSite(slug: string, place?: LaunchGround): Promise<void> {
		const viewId = appState.view.id;
		// The `goTo` starts first: started after the reads, it would cancel that of
		// an object picked during them.
		const flight = map.goTo(EARTH_ID, {
			camera: 'none',
			cancelled: () => appState.view.groupSlug !== slug || appState.view.id !== viewId,
			commit: () => appState.setPageFocus(EARTH_ID)
		});
		const { navigationId } = map;
		const [arrival, ground] = await Promise.all([
			flight,
			place ?? rangeGround(slug),
			loadRadii(EARTH_ID)
		]);
		void reportArrival(arrival, EARTH_ID);
		if (!arrival.body || !onLaunchSite(slug) || map.navigationId !== navigationId) return;
		if (ground) frameLaunch(slug, ground, 'turn');
		else frameAnchor(slug);
	}

	function frameAnchor(slug: string): void {
		const anchor = groupAnchor(slug);
		appState.setPageFocus(anchor.id);
		map.focusOnBody(anchor.id, anchor.zoom, DEFAULT_FRAMING_LAT, DEFAULT_FRAMING_LON);
	}

	async function moveToGroup(slug: string, orAnchor: boolean): Promise<void> {
		const { navigationId } = map;
		const viewId = appState.view.id;
		const heldIds = [viewId, cameraFocus?.data.id].filter((id) => id !== undefined);
		// The reads take time, and the reader can leave the page or pick an object.
		const left = () => appState.view.groupSlug !== slug || appState.view.id !== viewId;
		const overtaken = () => left() || map.navigationId !== navigationId;
		// The panel reports a page that does not load.
		const detail = await fetchGroupDetail(slug).catch(() => null);
		const lead = leadMemberId(detail?.global);
		if (lead) {
			const memberIds = new Set((detail?.global?.notable_members ?? []).map((mm) => mm.id));
			for (const id of heldIds) {
				const stays = isExtrasolarObjectId(id)
					? isExtrasolarObjectId(lead) && (await hasPlace(id))
					: memberIds.has(id);
				if (stays) return;
			}
			if (await hasPlace(lead)) {
				if (overtaken()) return;
				const arrival = await map.goTo(lead, {
					cancelled: left,
					view: (body) =>
						isExtrasolarObjectId(body.data.id)
							? starSystemView(body)
							: { distance: framingZoom(body) },
					// The page stays: the scene opens the page of a body the URL does not name.
					commit: (body) => appState.setPageFocus(body.data.id)
				});
				void reportArrival(arrival, lead);
				return;
			}
		}
		// The sky is in view from anywhere, so the camera stays on its body.
		if (overtaken() || !orAnchor || isSkyPage(slug)) return;
		frameAnchor(slug);
	}
</script>

<!-- The phone's site menu rides in the search pill: -my-2 -me-2 fills the
     pill's own padding so the button is the pill's full height. -->
{#snippet phoneMenu()}
	<SiteMenu current="map" scope="map" class="-my-2 -me-2 h-9 w-9 shrink-0 text-foreground" />
{/snippet}

<svelte:window onkeydown={onWindowKey} />

<svelte:head>
	<title
		>{selectedBody && appState.view.name
			? `${appState.view.name} - ${m.page_title()}`
			: m.page_title()}</title
	>
</svelte:head>

{#if ctx.loading || calibrationUi.bootPending}
	<div
		class="flex h-dvh flex-col items-center justify-center gap-3 bg-bg text-text"
		role="status"
		aria-live="polite"
	>
		{#if ctx.loading}
			<span class="text-sm">{m.loading_data()}</span>
			<LoadingBar value={loadProgress.value} label={m.loading_data()} />
		{:else}
			<span class="text-sm">{m.settings_recalibrate_running()}</span>
			<LoadingBar
				value={calibrationUi.progress ?? undefined}
				label={m.settings_recalibrate_running()}
			/>
		{/if}
	</div>
{:else if ctx.error}
	<div
		role="alert"
		class="flex h-dvh flex-col items-center justify-center gap-4 bg-bg px-6 text-center"
	>
		<p class="max-w-md text-sm text-text-error">{m.error_prefix({ error: ctx.error })}</p>
		<ReloadButton />
	</div>
{:else}
	<Tooltip.Provider delayDuration={300}>
		<a
			href="#main-content"
			inert={bgInert}
			class="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:start-2 focus:z-[100] focus:rounded-md focus:bg-background focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-foreground focus:shadow-lg focus:outline-none focus:ring-2 focus:ring-ring"
		>
			{m.skip_to_content()}
		</a>
		<main id="main-content" tabindex="-1" class="relative w-full h-dvh outline-none">
			<!-- Visually-hidden h1 so screen readers get a stable page-title
			     landmark even when the drawer is closed. -->
			<h1 class="sr-only">{appState.view.name || m.page_title()}</h1>
			<!-- display:contents wrapper so mobile's fullscreen search can inert the
			     scene without adding a layout box. The debug panels in it end above
			     the sheet. -->
			<div class="contents" style:--sheet-height="{panelHeightDvh}dvh" inert={bgInert}>
				<Scene
					{map}
					northRefId={northChoice.id}
					onFocusChange={(body) => {
						cameraFocus = body;
						if (!searchLinkOpening) selectedBody = body;
					}}
					onArrival={(arrival, id, name) => {
						// A trip's panel tells the rest, as on any navigation inside it.
						if (isNav) reportFailed(arrival, id);
						else void reportArrival(arrival, id, name);
					}}
					onFeatureSelect={async (bodyId, fid, lat, lon, d) => {
						const features = await fetchBodyNomenclature(bodyId);
						const f = features.find((x) => x.featureId === fid);
						if (!f) {
							console.warn(`[map] Clicked feature ${fid} on ${bodyId} not in fetched list.`);
							return;
						}
						// A visible label was clicked → pan in place, and tell the resolve
						// effect not to re-drive (which would restart the pan).
						panFeatureId = fid;
						appState.setFeature({
							bodyId,
							featureId: fid,
							featureName: f.name
						});
						// The $effect above resolves activeFeature; kick the camera here
						// so the click feels instant instead of waiting on it.
						map.focusOnFeature(bodyId, fid, lat, lon, d);
					}}
					onLaunchSelect={async ({ slug, ...place }) => {
						// An open page has its name from the export already.
						const open = appState.view.groupSlug === slug ? appState.view.name : '';
						const range = await fetchLaunchRange(slug);
						openGroup(slug, open || (range ? localName(range) : place.name), { place });
					}}
					onConstellationSelect={(slug, figure, name) => appState.setGroup(slug, name, { figure })}
					onUserPromotedChange={(count) => (userPromotedCount = count)}
					onImpression={(found) => (impression = found)}
				/>
			</div>
			{#if !isMobileViewport}
				<TimeControls {clock} panelOpen={sidebarOpen} onFitChange={(v) => (timeBarFits = v)} />
			{/if}
			{#if impression}
				<!-- On a desktop its gap to the time bar matches the bar's gap to the
				     screen edge. On a phone it sits beside the button column and rides up
				     with the sheet, as the column does. -->
				<div
					inert={bgInert}
					style:--panel-inset={!isMobileViewport && sidebarOpen
						? 'calc(var(--detail-panel) + 0.75rem)'
						: '0px'}
					style:bottom={isMobileViewport
						? `calc(${Math.min(panelHeightDvh, 12)}dvh + 1.5rem + var(--safe-bottom))`
						: undefined}
					class="fixed z-10 transition-[opacity,bottom] duration-300 ease-in-out
						max-md:start-[calc(var(--safe-start)_+_1rem)] max-md:end-[calc(var(--safe-end)_+_4.5rem)]
						md:center-clear-of-panel md:left-1/2 md:bottom-[calc(var(--safe-bottom)_+_5.5rem)] md:w-[min(44rem,calc(100vw_-_var(--panel-inset)_-_2rem))]
						{isMobileViewport && panelHeightDvh > 12 ? 'pointer-events-none opacity-0' : ''}"
				>
					<ImpressionNotice {impression} collapsible={isMobileViewport} />
				</div>
			{/if}
			<!-- Inert under the sidebar: Tab would open search behind it. -->
			<div
				inert={!searchExpanded && sidebarOpen && !isMobileViewport}
				class="fixed top-[calc(var(--safe-top)_+_1rem)] start-[calc(var(--safe-start)_+_1rem)] end-[calc(var(--safe-end)_+_1rem)] md:end-auto md:w-[var(--search-panel)] {searchExpanded
					? 'z-[55]'
					: 'z-10'}"
			>
				<SearchBar
					bind:this={searchBar}
					trailing={isMobileViewport ? phoneMenu : undefined}
					onExpandedChange={(v) => (searchExpanded = v)}
					onSelect={async (hit) => {
						const name = localizedName(hit, getLocale());
						if (hit.kind === 'feature') {
							focusFeature(hit.body_id, hit.feature_id, name);
							return;
						}
						if (hit.kind === 'group') {
							const { slug, figure } = groupHitPage(hit);
							openGroup(slug, name, { figure });
							return;
						}
						// A pad has no page of its own — the range holding it is what
						// there is to read, and the planner is where a pad is a place.
						if (hit.kind === 'pad') {
							const { lat, lon } = hit;
							openGroup(hit.site_slug, hit.site_name, {
								place: { lat, lon, diameterM: PAD_DIAMETER_M }
							});
							return;
						}
						focusObject(hit.id, name);
					}}
				/>
			</div>
			{#if searchEnabled && !searchExpanded && sidebarOpen}
				<!-- Desktop only: on mobile the sidebar is a sheet that leaves the
				     search bar in the clear. h-10 box with the chip strip's own bottom
				     padding, so the circle lands on the chips' centre line. -->
				<button
					type="button"
					class="fixed top-[calc(var(--safe-top)_+_1rem)] z-10 hidden h-10 items-center pb-1 md:flex md:start-[calc(var(--detail-panel)_+_1rem)]"
					title={m.search_placeholder()}
					aria-label={m.search_placeholder()}
					onclick={openSearchBesideSidebar}
				>
					<span
						class="flex h-8 w-8 items-center justify-center rounded-full border border-border bg-popover/90 text-muted-foreground shadow-lg backdrop-blur-md transition-colors hover:bg-accent hover:text-foreground"
					>
						<SearchIcon class="size-4" />
					</span>
				</button>
			{/if}
			{#if searchEnabled && !searchExpanded}
				<!-- Chips beside whatever's shown (sidebar/search bar); mobile stacks below.
				     A phone has one row there, so the map pill takes it when it appears:
				     shortcuts away from the map matter less than the control for what the
				     reader is looking at. -->
				<div
					class="fixed start-[calc(var(--safe-start)_+_1rem)] end-[calc(var(--safe-end)_+_1rem)] top-[calc(var(--safe-top)_+_4.125rem)] z-10 md:end-[calc(var(--safe-end)_+_1rem)] md:top-[calc(var(--safe-top)_+_1rem)] md:flex md:h-10 md:items-center md:start-[var(--featured-start)]
						{mapPillShown ? 'max-md:hidden' : ''}"
					style="--featured-start: {featuredStart}"
				>
					<FeaturedBar
						onSpareChange={(px) => (chipsSparePx = px)}
						onObject={(id, name) => focusObject(id, name)}
						onGroup={openGroup}
						onFeature={focusFeature}
					/>
				</div>
			{/if}
			<div
				inert={bgInert}
				class="fixed end-[calc(var(--safe-end)_+_1rem)] z-10 flex flex-col items-end gap-3 {searchEnabled
					? 'top-[calc(var(--safe-top)_+_7.5rem)] md:top-[calc(var(--safe-top)_+_1rem)]'
					: 'top-[calc(var(--safe-top)_+_1rem)]'}"
			>
				{#if !searchEnabled || !isMobileViewport}
					<SiteMenuButton />
				{/if}
				<LayersButton />
				<PanoramaTraces {map} focused={cameraFocus ?? null} />
			</div>
			{#if isNav && TravelDrawer}
				<TravelDrawer
					fromId={navFrom}
					toId={navTo}
					fromFeatureId={navFromFeature}
					toFeatureId={navToFeature}
					fromPlace={navFromPlace}
					toPlace={navToPlace}
					clockJd={clock.jd}
					clockSettledJd={clock.settledJd}
					isMobile={isMobileViewport}
					{viewFrame}
					inert={bgInert}
					onPathChange={(plan) => {
						travelPlan = plan;
						drawTravel();
					}}
					onOptionsChange={(options) => {
						travelOptions = options;
						drawTravel();
					}}
					onHoverChange={(id) => map.setTravelHover(id)}
					onTimelineChange={(next) => {
						timeline = next;
						drawTravel();
					}}
					onHazardsChange={(hazards) => {
						travelHazards = hazards;
						drawTravel();
					}}
					onOrbitPreview={(previews, frame) => map.setOrbitPreview(previews, frame)}
					onClose={() => closeTravel()}
					onSheetResize={(h) => (drawerHeightDvh = h)}
				/>
			{/if}
			{#if SHOW_PROBE_TIMELINE && focusedProbeId && ProbeTimeline}
				<div inert={bgInert} class="contents">
					<ProbeTimeline
						objectId={focusedProbeId}
						name={focusedProbeName || focusedProbeId}
						localized={selectedBody?.data.hasLocalized}
						{clock}
					/>
				</div>
			{/if}
			{#if isNav && TripTimeline && timeline && timeline.entries.length > 1}
				<div inert={bgInert} class="contents">
					<TripTimeline
						bind:this={tripTimeline}
						entries={timeline.entries}
						names={timeline.names}
						path={travelPlan?.path ?? null}
						{clock}
						onFocus={focusTimeline}
					/>
				</div>
			{/if}
			{#if placeholderUp}
				<DrawerSkeleton
					kind={pendingKind}
					title={appState.view.name}
					onClose={() => closeDetail()}
				/>
			{/if}
			{#if focusable && DetailDrawer}
				<DetailDrawer
					{focusable}
					{clock}
					inert={bgInert}
					inPlace={placeholderHeld}
					onClose={() => closeDetail()}
					framed={groundFramed}
					onMaximize={() => {
						const body = panelBody;
						if (!body) return;
						// On the ground the camera flies down over it: a move to it would
						// only turn the view where it already looks over its host.
						if (drawerFeature) {
							map.frameFeature(drawerFeature);
							return;
						}
						if (map.frameLanded(body.data.id, framingZoom(body)) !== null) return;
						if (isDiscless(body.data)) frameStarSystem(body);
						else map.focusOnBody(body.data.id, framingZoom(body));
					}}
					onMinimize={() => {
						const body = panelBody;
						if (!body) return;
						// Back out over the feature until its host is framed whole.
						if (drawerFeature) {
							const height = framingZoom(body) - kmToScene(effectiveRadiusKm(body.data));
							map.frameFeature(
								drawerFeature,
								Math.max(height, featureFraming(drawerFeature, body) * 5)
							);
							return;
						}
						if (isExtrasolarObjectId(body.data.id)) {
							frameStarSystem(body);
							return;
						}
						// Planets and dwarf planets nominally orbit their planetary
						// barycenter, but are treated as sun-orbiters here so the minimize
						// framing is the whole solar system, not just the subsystem.
						const { parentId, objectType } = body.data;
						const isSunOrbiter =
							parentId === 'naif-0' ||
							parentId === 'naif-10' ||
							objectType === ObjectType.PLANET ||
							objectType === ObjectType.DWARF_PLANET;
						const distance = isSunOrbiter ? SUN_VIEW_ZOOM : 0.005;
						map.focusOnBody(body.data.id, distance);
					}}
					onSheetResize={(h) => (drawerHeightDvh = h)}
				/>
			{/if}
			<div
				inert={bgInert}
				class="fixed end-[calc(var(--safe-end)_+_1rem)] z-10 flex flex-col-reverse items-end gap-3 transition-[opacity,bottom] duration-300 ease-in-out
					{panelHeightDvh > 12 ? 'opacity-0 pointer-events-none' : 'opacity-100'}"
				style="bottom: calc({Math.min(panelHeightDvh, 12)}dvh + 1.5rem + var(--safe-bottom));"
			>
				{#if isMobileViewport || !timeBarFits}
					<TimeMenuButton {clock} isMobile={isMobileViewport} />
				{/if}
				<MyLocation
					onLocate={(zoom: number, lat?: number, lng?: number) => {
						if (lat !== undefined && lng !== undefined) map.setUserLocation(lat, lng);
						return map.focusOnBody('naif-399', zoom, lat, lng) ?? 0;
					}}
				/>
				<CompassNorthSelector
					choices={northChoices}
					selectedId={northChoice.id}
					heading={map.heading}
					onSelect={(choice) => {
						appState.setNorth(
							choice.id === defaultNorthChoice(northChoices).id ? null : choice.ref
						);
						map.resetNorth();
					}}
					onResetNorth={() => map.resetNorth()}
				/>
				{#if userPromotedCount > 0}
					<ClearPromoted count={userPromotedCount} onClear={() => map.clearUserPromoted()} />
				{/if}
			</div>
			{#if scaledMap?.scale && scaledMap.name}
				<!-- Beside the column of round buttons, above the attribution and
				     the time bar. -->
				<div
					inert={bgInert || panelHeightDvh > 12}
					class="pointer-events-none fixed end-[calc(var(--safe-end)_+_4.25rem)] z-10 transition-[opacity,bottom] duration-300 ease-in-out
						{panelHeightDvh > 12 ? 'opacity-0' : 'opacity-100'}"
					style="bottom: calc({Math.min(panelHeightDvh, 12)}dvh + {isMobileViewport || !timeBarFits
						? 2.25
						: 5.25}rem + var(--safe-bottom));"
				>
					<ScaleLegend
						title={layerMeasure(scaledMap.name)}
						hint={layerHint(scaledMap.name)}
						scale={scaledMap.scale}
						phone={isMobileViewport}
					/>
				</div>
			{/if}
			{#if mapPillShown}
				<!-- Centred on the window, not the map area beside the panel: measured
				     off that, it would slide sideways as the panel opens and closes. It
				     only leaves centre when the panel would otherwise cover it. -->
				<div
					inert={bgInert}
					bind:offsetHeight={pillsPx}
					style:--panel-inset={!isMobileViewport && sidebarOpen
						? 'calc(var(--detail-panel) + 0.75rem)'
						: '0px'}
					class="center-clear-of-panel pointer-events-none fixed left-1/2 z-10 flex w-max max-w-[calc(100vw_-_2rem)] flex-col items-center gap-2
						top-[calc(var(--safe-top)_+_4.125rem)] md:top-[calc(var(--safe-top)_+_4rem)]"
				>
					<!-- One slot for these two: the planner and a body's ring catalogue are
					     not open at the same time. The sky pill can show with either. -->
					{#if framesDiffer}
						<SegmentedPill
							label={m.travel_frame()}
							options={frameOptions(isExtrasolarObjectId(travelPlan?.path.centerId ?? ''))}
							value={viewFrame}
							onSelect={(next) => (viewFrame = next)}
						/>
					{:else if ringPillShown}
						<SegmentedPill
							label={m.rings_brightness()}
							shortLabel={m.tab_rings()}
							options={ringBrightnessOptions()}
							value={settings.overexposeRings}
							onSelect={(next) => settings.setOverexposeRings(next)}
						/>
					{/if}
					{#if surfacePill}
						<SegmentedPill
							label={surfacePill.label}
							shortLabel={m.surface_maps_short()}
							options={surfacePill.options}
							value={surfacePill.value}
							onSelect={pickCraftMap}
						/>
					{/if}
					{#if clearSkyPillShown}
						<div
							class="flex justify-center {framesDiffer || ringPillShown || surfacePill
								? 'max-md:clear-of-phone-buttons'
								: ''}"
						>
							<SegmentedPill
								label={m.layers_clear_sky()}
								shortLabel={m.layers_clear_sky_short()}
								alwaysLabelled
								options={clearSkyOptions()}
								value={settings.clearSky}
								onSelect={(next) => settings.setClearSky(next)}
							/>
						</div>
					{/if}
					{#if nebulaPillShown}
						<div
							class="flex justify-center {pillAboveNebula ? 'max-md:clear-of-phone-buttons' : ''}"
						>
							<SegmentedPill
								label={m.nebula_colour()}
								shortLabel={m.nebula_colour_short()}
								options={nebulaColourOptions()}
								value={settings.nebulaColour}
								onSelect={(next) => settings.set('nebulaColour', next)}
							/>
						</div>
					{/if}
				</div>
			{/if}
			<div
				inert={bgInert}
				class="fixed end-[var(--safe-end)] z-10 max-w-[calc(100vw_-_var(--safe-start)_-_var(--safe-end)_-_var(--panel-inset))] transition-opacity duration-300 ease-in-out
					{panelHeightDvh > 12 ? 'opacity-0 pointer-events-none' : 'opacity-100'}"
				style="bottom: calc({Math.min(panelHeightDvh, 12)}dvh + var(--safe-bottom));"
				style:--panel-inset={!isMobileViewport && sidebarOpen ? 'var(--detail-panel)' : '0px'}
			>
				<AttributionBar />
			</div>
		</main>
	</Tooltip.Provider>
{/if}
