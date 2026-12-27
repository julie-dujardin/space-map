<!--
  The sidebar shell the travel panel lives in on `/nav/<from>/<to>`. Mirrors
  DetailDrawer's frame — Vaul sheet on mobile, fixed aside on desktop — but
  has no tabs: a trip is one panel, and its two ends are the URL rather than
  a selection inside the app.
-->
<script lang="ts">
	import { getContext, onMount, untrack } from 'svelte';
	import { Drawer as Vaul } from 'vaul-svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { ScrollArea } from '#lib/components/ui/scroll-area/index.js';
	import XIcon from '@lucide/svelte/icons/x';
	import Share2Icon from '@lucide/svelte/icons/share-2';
	import { resolve } from '$app/paths';
	import * as m from '#lib/paraglide/messages.js';
	import type { BodyData } from '#lib/types/objects.ts';
	import { DRAWER_TOP_GAP_PX, TRIP_SHEET_MID, trackSheetCover } from '#lib/drawer.ts';
	import type { MapCover } from '#lib/state/map-cover.svelte.ts';
	import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import { fetchObjectDetail, type GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
	import { fetchGroupDetail } from '#lib/fetch/groups/details.ts';
	import { CAT_SOLAR_SYSTEM } from '#lib/fetch/groups/registry.ts';
	import type { Timeline } from '#lib/travel/timeline.ts';
	import type { Hazard } from '#lib/travel/hazards.ts';
	import type { OrbitPreview } from '#lib/scene/objects/travel/orbit-preview.ts';
	import { withinValidity } from '#lib/math/orbit/offset.ts';
	import type { LabelledPath } from '#lib/travel/labelled-path.ts';
	import type { EphemerisSamples, TrajectoryFrame } from '#lib/math/travel/index.ts';
	import { unplannedEnds } from '#lib/travel/travel-body.ts';
	import { DEFAULT_TRIP } from '#lib/travel/trip.ts';
	import { resolveTripBodies } from '#lib/travel/resolve.ts';
	import type { ExtrasolarEnd } from '#lib/travel/extrasolar-end.ts';
	import { isExtrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
	import { ASSIST_BODY_IDS } from '#lib/travel/assist-bodies.ts';
	import { fetchFeatureGroup } from '#lib/fetch/nomenclature/details.ts';
	import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
	import {
		fetchBodyNomenclature,
		type NomenclatureFeature
	} from '#lib/fetch/nomenclature/fetch.ts';
	import { LAST_DATE_JD } from '#lib/time/jd.ts';
	import type { EndSite, TravelEndpointPick } from '#lib/travel/endpoint.ts';
	import { EARTH_ID } from '#lib/constants.ts';
	import { fetchLaunchPads, padAt, type LaunchPad } from '#lib/travel/launch-pad.ts';
	import type { NavPlace } from '#lib/state/view.ts';
	import { navEndOf, type NavEnd } from '#lib/state/url.ts';
	import { fetchPageName } from '#lib/state/page-name.ts';
	import { landedEnd, type LandedEnd } from '#lib/travel/probe-end.ts';
	import { probeSamples } from '#lib/travel/probe-samples.ts';
	import { shareUrl } from '#lib/share.ts';
	import type { Crumb } from '#lib/state/breadcrumb.ts';
	import DrawerTitle from '../frame/DrawerTitle.svelte';
	import { routeLabel } from './route-labels';
	import TravelPanel from './TravelPanel.svelte';

	interface Props {
		/** Departure and destination ids, straight off the route. Either is null
		 *  when that end has not been chosen. */
		fromId: string | null;
		toId: string | null;
		/** Feature ids when an end is a named place on its body's surface. */
		fromFeatureId: FeatureId | null;
		toFeatureId: FeatureId | null;
		/** Bare coordinates when an end is given by them alone. */
		fromPlace: NavPlace | null;
		toPlace: NavPlace | null;
		/** The app's clock, as a Julian Date. Live — see `nowJd` below. */
		clockJd: number;
		/** The same clock once it comes to rest — see {@link SimClock.settledJd}. */
		clockSettledJd: number;
		isMobile: boolean;
		/** Which frame the map draws the trip's ends in — the map's own control
		 *  owns it; this only carries it through to the solve. */
		viewFrame: TrajectoryFrame;
		inert?: boolean;
		onClose: () => void;
		/** How much of the viewport the mobile sheet covers, so the map's floating
		 *  controls can get out of its way. */
		onSheetResize?: (heightDvh: number) => void;
		/** The trajectory being read, labelled at both ends, for the scene to draw;
		 *  null when there is none. */
		onPathChange: (plan: LabelledPath | null) => void;
		/** The trajectories still on offer, for the scene to draw behind it; empty
		 *  once one of them is being read. */
		onOptionsChange: (options: readonly LabelledPath[]) => void;
		/** Which trajectory the reader is pointing at; null when none. */
		onHoverChange: (id: string | null) => void;
		/** The same trajectory as its legs and its end names, for the timeline
		 *  under the map. */
		onTimelineChange: (timeline: Timeline | null) => void;
		/** What that trajectory puts the craft through, for the map to band it with. */
		onHazardsChange: (hazards: readonly Hazard[]) => void;
		/** The orbits the trip's ends are being met in, for the map to draw round
		 *  the live bodies while the trip is still being put together. `frame`
		 *  names the ring being interacted with, for the camera to frame. */
		onOrbitPreview?: (
			previews: readonly OrbitPreview[],
			frame: { bodyId: string; radiusKm: number } | null
		) => void;
	}
	let {
		fromId,
		toId,
		fromFeatureId,
		toFeatureId,
		fromPlace,
		toPlace,
		clockJd,
		clockSettledJd,
		isMobile,
		viewFrame,
		inert = false,
		onClose,
		onSheetResize,
		onPathChange,
		onOptionsChange,
		onHoverChange,
		onTimelineChange,
		onHazardsChange,
		onOrbitPreview
	}: Props = $props();

	// The planner reasons from a captured "now" rather than the live clock, which
	// moves every frame while the sim plays and would re-solve a whole porkchop
	// grid each time. `untrack` alone is not enough — the ends come off the app's
	// view object, which is replaced just as often, so anything touching them
	// goes stale too. The two keys below change only when the answer would.
	//
	// A trip left at yesterday's "now" is a wrong answer rather than a stale one,
	// so the capture follows the clock wherever it comes to rest, and follows the
	// ends the moment they change: a destination picked mid-playback deserves the
	// date on screen, not the one the reader last stopped on.
	let endsKey = $derived(`${fromId}|${toId}`);
	let nowJd = $state(untrack(() => clockJd));
	$effect(() => {
		void endsKey;
		void clockSettledJd;
		// The clock rests on its last date when a trip runs on past it, and no trip
		// leaves then: taking that date would solve the trip again from it.
		untrack(() => {
			if (clockJd < LAST_DATE_JD) nowJd = clockJd;
		});
	});

	const ctx = getContext<ContextManager | undefined>('ctx');
	const appState = getContext<AppState | undefined>('appState');

	// Read off the view rather than taken as a prop: the ends come down from the
	// page because the scene needs them too, but the terms are the panel's alone.
	let trip = $derived(appState?.view.trip ?? DEFAULT_TRIP);

	// The two ends and their chains up to the Sun. Not derived from the scene: a
	// trip end is any catalogue object, most of them nowhere near what is drawn.
	// Keyed on the ids alone, so bodies streaming in do not re-solve the grid.
	let tripBodies = $state(new Map<string, BodyData>());
	/** The ends outside the solar system, by id. */
	let extrasolarEnds = $state.raw(new Map<string, ExtrasolarEnd>());
	let sunGroup = $state<number | null | undefined>(undefined);
	let resolving = $state(true);

	// What the scene already holds, as a row the kernel can use. A probe's chunk
	// carries sampled positions rather than elements, so its own row is zeroed and
	// the osculating fit beside it is what describes the orbit; returning null
	// sends the resolver to the catalogue instead.
	function residentBody(id: string): BodyData | null {
		const found = ctx?.getBody(id);
		if (!found) return null;
		if (found.data.a > 0) return found.data;
		const elements = found.orbitElements ?? found.rederiveElements?.(nowJd) ?? null;
		return elements ? { ...found.data, ...elements } : null;
	}

	/**
	 * One end read again at a date the search has reached, when the row in hand
	 * does not describe it there.
	 *
	 * A planet's ellipse is good for centuries; a probe's is a fit over the weeks
	 * its chunk covers, so a transfer arriving years later needs a fresh one.
	 * Nothing comes back for a probe that goes round another primary by then:
	 * elements about a different centre are a different trip, not a correction.
	 */
	async function refineBody(id: string, jd: number): Promise<BodyData | null> {
		const found = ctx?.getBody(id);
		const rederive = found?.rederiveElements;
		if (!found || !rederive) return null;
		if (withinValidity(found.data, jd)) return null;

		const store = ctx?.probeStore;
		if (store && id.startsWith('probe-')) {
			await store.warmAt(jd);
			const there = store.probeForPlanner(id, jd);
			if (!there) {
				console.debug(
					`[travel] ${id} has no fit covering the trip's own dates — keeping the last.`
				);
				return null;
			}
			const here = store.probeForPlanner(id, nowJd);
			if (here && here.fitCenterNaifId !== there.fitCenterNaifId) {
				console.debug(
					`[travel] ${id} goes round naif-${there.fitCenterNaifId} by then, not this trip.`
				);
				return null;
			}
		}
		// The planner's read: the date's chunk may be one only it still holds.
		const elements = rederive(jd, true);
		return elements ? { ...found.data, ...elements } : null;
	}

	/** Where a probe really is over the dates a trip can reach, for the ends whose
	 *  conic about their primary is not one. See {@link probeSamples}. */
	function sampleEnd(id: string, centerId: string): Promise<EphemerisSamples | null> {
		return probeSamples(ctx?.probeStore, id, centerId, nowJd);
	}

	/**
	 * Each end as a probe parked on a surface, when that is what it is.
	 *
	 * A landed probe is a place, not a body: it has no orbit, and the trip flies
	 * to the body holding it. The end is swapped for its host here, once, and the
	 * probe survives as the site the arc reaches — the same role a named crater
	 * already plays.
	 */
	let fromLanded = $state.raw<LandedEnd | null>(null);
	let toLanded = $state.raw<LandedEnd | null>(null);

	/** Where a probe is parked. Nothing else has a place to be, so nothing else
	 *  costs a fetch. */
	async function locateEnd(id: string | null): Promise<LandedEnd | null> {
		if (id === null || !id.startsWith('probe-')) return null;
		const store = ctx?.probeStore;
		if (!store) return null;
		// The renderer warms this window every frame, so only a cold deep link
		// waits on a fetch this started. A probe whose chunk does not load is
		// priced as the body it is: the panel must not wait on it for good.
		await store
			.load(nowJd)
			.catch((e) => console.warn(`[travel] no probe data at jd ${nowJd} to place ${id}:`, e));
		return landedEnd(store, id, nowJd);
	}

	$effect(() => {
		const ends = [fromId, toId];
		let cancelled = false;
		resolving = true;
		void (async () => {
			const [from, to] = await Promise.all(ends.map(locateEnd));
			if (cancelled) return;
			fromLanded = from;
			toLanded = to;
			// Swing-by candidates ride along with the trip's own ends: they are the
			// planets, so the scene almost always has them and the resolver caches
			// for the session — a walk, not a fetch.
			const ids = [
				...[from?.hostId ?? ends[0], to?.hostId ?? ends[1]].filter((id) => id !== null),
				...ASSIST_BODY_IDS
			];
			// Untracked: `residentBody` reads the scene synchronously, which moves.
			// Without this the effect depends on every body it looked up and re-runs
			// forever as they change; the ids above are the whole real dependency.
			const found = await untrack(() => resolveTripBodies(ids, residentBody));
			const { bodies, extrasolar } = found;
			if (cancelled || followEnds(extrasolar)) return;
			// A later pass keeps a body that it cannot find. The scene's index is
			// empty for a moment while it rebuilds, and a lost end stops the panel.
			for (const [id, body] of tripBodies) {
				if (ids.includes(id) && !bodies.has(id)) bodies.set(id, body);
			}
			for (const [id, end] of extrasolarEnds) {
				if (ids.includes(id) && !extrasolar.has(id)) extrasolar.set(id, end);
			}
			tripBodies = bodies;
			extrasolarEnds = extrasolar;
			sunGroup = found.sunGroup;
			resolving = false;
		})();
		return () => {
			cancelled = true;
		};
	});

	/** Put in the URL the object that an extrasolar end leads to, when the end
	 *  names another. The ends then resolve again. True when an end moved. */
	function followEnds(extrasolar: ReadonlyMap<string, ExtrasolarEnd>): boolean {
		if (!appState) return false;
		const follow = (end: NavEnd | null): NavEnd | null => {
			const live = end ? extrasolar.get(end.id)?.body.id : undefined;
			return end && live && live !== end.id ? { ...end, id: live } : end;
		};
		const from = navEndOf(appState.view, 'from');
		const to = navEndOf(appState.view, 'to');
		const [nextFrom, nextTo] = [follow(from), follow(to)];
		if (nextFrom === from && nextTo === to) return false;
		appState.replaceNav(nextFrom, nextTo);
		return true;
	}

	/** The body each end is priced against: the host when the end is parked on
	 *  one, else the end itself. */
	let originId = $derived(fromLanded?.hostId ?? fromId);
	let targetId = $derived(toLanded?.hostId ?? toId);

	let origin = $derived(originId === null ? null : (tripBodies.get(originId) ?? null));
	let target = $derived(targetId === null ? null : (tripBodies.get(targetId) ?? null));
	let originAway = $derived(originId === null ? null : (extrasolarEnds.get(originId) ?? null));
	let targetAway = $derived(targetId === null ? null : (extrasolarEnds.get(targetId) ?? null));

	/** Where on its body each end sits, for the panel to aim the ground leg at. */
	let originSite = $derived<EndSite | null>(siteOf(fromLanded, fromFeatureId, fromPlace));
	let targetSite = $derived<EndSite | null>(siteOf(toLanded, toFeatureId, toPlace));

	function siteOf(
		landed: LandedEnd | null,
		featureId: FeatureId | null,
		place: NavPlace | null
	): EndSite | null {
		if (landed) return { kind: 'point', latDeg: landed.latDeg, lonDeg: landed.lonDeg };
		if (place) return { kind: 'point', latDeg: place.latDeg, lonDeg: place.lonDeg };
		return featureId === null ? null : { kind: 'feature', featureId };
	}

	/**
	 * Whether the panel has ever had an origin to show. Once it has, it stays
	 * mounted regardless of what the lookup does afterwards — it owns state that
	 * cannot be rebuilt (which endpoint box is open, the solved grid, a
	 * hand-picked trajectory), and unmounting would silently throw all of that
	 * away, including a click still in progress over it.
	 */
	let resolvedOnce = $state(false);
	$effect(() => {
		if (origin || fromId === null) resolvedOnce = true;
	});

	// Bodies to test the search results against. The scene's own, since only
	// something already loaded can be compared cheaply. See `unplannedEnds`.
	let sceneBodies = $derived.by((): Map<string, BodyData> => {
		void ctx?.bodies.minorBodyVersion;
		const out = new Map<string, BodyData>();
		if (!ctx) return out;
		for (const [id, body] of ctx.bodies.bodiesById) out.set(id, body.data);
		return out;
	});

	// Localized planet names come from the solar-system category's member map —
	// one cached fetch for the whole dropdown, instead of a localized object
	// bundle per candidate.
	let names = $state<Record<string, string>>({});
	$effect(() => {
		let cancelled = false;
		fetchGroupDetail(CAT_SOLAR_SYSTEM)
			.then((d) => {
				if (!cancelled) names = d.localized?.notable_member_names ?? {};
			})
			.catch((e) => console.warn('[travel] no localized body names, falling back to export:', e));
		return () => {
			cancelled = true;
		};
	});

	// Each end has the name of its page, in the reader's language where the
	// export has one. Asked by the id in the URL, so an end that never resolves
	// still reads as what was chosen, and by the object an extrasolar end leads to.
	let pageNames = $state<Record<string, string>>({});
	function loadPageName(id: string | null) {
		if (id === null || untrack(() => pageNames[id])) return;
		let cancelled = false;
		fetchPageName({ kind: 'body', id })
			.then((name) => {
				if (name && !cancelled) pageNames = { ...pageNames, [id]: name };
			})
			.catch((e) => console.warn(`[travel] could not name ${id}:`, e));
		return () => {
			cancelled = true;
		};
	}
	$effect(() => loadPageName(fromId));
	$effect(() => loadPageName(toId));
	$effect(() => loadPageName(originAway?.body.id ?? null));
	$effect(() => loadPageName(targetAway?.body.id ?? null));

	function displayName(body: BodyData): string {
		return names[body.id] ?? pageNames[body.id] ?? body.name ?? body.id;
	}

	let excludeForOrigin = $derived(unplannedEnds(target, sceneBodies));
	let excludeForTarget = $derived(unplannedEnds(origin, sceneBodies));

	// A feature endpoint is labelled by the place, not by the planet under it.
	// Resolved from the body's nomenclature so a shared link reads correctly on
	// load, when no pick handed us a name. A launch pad or place has the slug of
	// the site it is in.
	let endFeatures = $state<Record<string, NomenclatureFeature & { siteSlug?: string }>>({});

	function featureOf(id: string | null, featureId: FeatureId | null) {
		return featureId === null ? undefined : endFeatures[`${id}:${featureId}`];
	}

	function loadFeature(bodyId: string, featureId: FeatureId | null) {
		if (featureId === null) return;
		const key = `${bodyId}:${featureId}`;
		if (endFeatures[key]) return;
		let cancelled = false;
		Promise.all([fetchBodyNomenclature(bodyId), fetchFeatureGroup(bodyId, featureId)])
			.then(([features, siteSlug]) => {
				const found = features.find((f) => f.featureId === featureId);
				if (cancelled) return;
				if (!found) {
					console.warn(`[travel] feature ${featureId} is not in ${bodyId}'s nomenclature.`);
					return;
				}
				endFeatures = { ...endFeatures, [key]: { ...found, siteSlug } };
			})
			.catch((e) => console.warn(`[travel] could not name feature ${featureId} on ${bodyId}:`, e));
		return () => {
			cancelled = true;
		};
	}

	$effect(() => {
		if (fromId === null) return;
		return loadFeature(fromId, fromFeatureId);
	});
	$effect(() => {
		if (toId === null) return;
		return loadFeature(toId, toFeatureId);
	});

	// A probe parked on a surface is labelled by the probe rather than by the
	// planet under it: the trip is to Mars 6, which happens to be at Mars.
	let landedNames = $state<Record<string, string>>({});
	function loadLandedName(id: string | null, landed: LandedEnd | null) {
		if (id === null || !landed || landedNames[id]) return;
		let cancelled = false;
		fetchObjectDetail(id, false)
			.then((d) => {
				const name = d.localized?.name ?? d.global?.name;
				if (name && !cancelled) landedNames = { ...landedNames, [id]: name };
			})
			.catch((e) => console.warn(`[travel] could not name landed probe ${id}:`, e));
		return () => {
			cancelled = true;
		};
	}
	$effect(() => loadLandedName(fromId, fromLanded));
	$effect(() => loadLandedName(toId, toLanded));

	/** The launch site each end is in. */
	let fromSite = $derived(fromPlace?.siteSlug ?? featureOf(fromId, fromFeatureId)?.siteSlug);
	let toSite = $derived(toPlace?.siteSlug ?? featureOf(toId, toFeatureId)?.siteSlug);

	/** The pads of a site name an end, and are offered beside it. The trip flies
	 *  without them, so a site that will not load costs the label and nothing
	 *  else. */
	let padsBySlug = $state<Record<string, LaunchPad[]>>({});
	function loadPads(slug: string | undefined) {
		if (!slug || padsBySlug[slug]) return;
		let cancelled = false;
		void fetchLaunchPads(slug).then((pads) => {
			if (!cancelled) padsBySlug = { ...padsBySlug, [slug]: pads };
		});
		return () => {
			cancelled = true;
		};
	}
	$effect(() => loadPads(fromSite));
	$effect(() => loadPads(toSite));

	let originPads = $derived((fromSite && padsBySlug[fromSite]) || []);
	let targetPads = $derived((toSite && padsBySlug[toSite]) || []);
	let originPad = $derived(padOf(originPads, fromPlace, fromFeatureId));
	let targetPad = $derived(padOf(targetPads, toPlace, toFeatureId));

	/** The pad an end stands on, or null. */
	function padOf(
		pads: readonly LaunchPad[],
		place: NavPlace | null,
		featureId: FeatureId | null
	): LaunchPad | null {
		if (place) return padAt(pads, place.latDeg, place.lonDeg, place.padCode);
		return pads.find((p) => p.featureId === featureId) ?? null;
	}

	/** Put one end somewhere else and leave the other exactly as it stands —
	 *  read back off the view, since an end is more than its body. */
	function moveNav(end: NavEnd | null, at: 'from' | 'to') {
		if (!appState) return;
		const other = navEndOf(appState.view, at === 'from' ? 'to' : 'from');
		appState.setNav(at === 'from' ? end : other, at === 'from' ? other : end);
	}

	/** What the picker chose, as an end. */
	function pickedEnd(pick: TravelEndpointPick): NavEnd {
		return { id: pick.bodyId, featureId: pick.featureId };
	}

	/** What an end is called: the probe, the named place or the pad when it is one
	 *  of those, else the body. */
	function endpointName(
		body: BodyData,
		id: string | null,
		featureId: FeatureId | null,
		pad: LaunchPad | null
	): string {
		if (id !== null && landedNames[id]) return landedNames[id];
		// The place is the subject; what it holds goes on the line under it.
		if (pad) return pad.siteName;
		return featureOf(body.id, featureId)?.name ?? displayName(body);
	}

	// Only the atmosphere is read, and only to decide whether an arrival gets an
	// aerocapture discount and a departure a drag loss. A failed fetch prices the
	// end airless, so it is logged rather than surfaced.
	let originDetail = $state<GlobalObjectData | null>(null);
	let targetDetail = $state<GlobalObjectData | null>(null);

	/** Which end each bundle was fetched for, and the guard that drops a
	 *  superseded fetch. Plain variables, not state: they are read inside the
	 *  effects below, and a reactive read there would make each depend on its
	 *  own writes. */
	let loadedFor = {
		origin: undefined as string | null | undefined,
		target: undefined as string | null | undefined
	};
	let detailToken = { origin: 0, target: 0 };

	/**
	 * Fetch the detail bundle for one end, unless it is already the one fetched
	 * for. The early return keeps a re-run from clearing a good bundle: anything
	 * shown on the strength of having one would flicker, and a control that
	 * vanishes between a press and its release swallows the click. Superseded
	 * fetches are dropped by token rather than cancelled on teardown, so an
	 * unrelated re-run cannot abandon a load in flight.
	 */
	function loadDetail(
		end: 'origin' | 'target',
		id: string | null,
		set: (d: GlobalObjectData | null) => void
	): void {
		if (loadedFor[end] === id) return;
		loadedFor[end] = id;
		set(null);
		if (id === null) return;

		const token = ++detailToken[end];
		fetchObjectDetail(id, false)
			.then((d) => {
				if (token === detailToken[end]) set(d.global);
			})
			.catch((e) => {
				console.warn(`[travel] no detail bundle for ${id}, pricing it airless:`, e);
				if (token === detailToken[end]) set(null);
			});
	}

	$effect(() => loadDetail('origin', originId, (d) => (originDetail = d)));
	$effect(() => loadDetail('target', targetId, (d) => (targetDetail = d)));

	// The header carries the panel's step back, rather than the panel growing a
	// second one under it: reading a trajectory, the crumb returns to the list;
	// choosing between them, it climbs to the Δv map the trip was picked from,
	// opened on the same origin. Which step that is comes off the trip's own
	// terms, so nothing has to be handed up.
	let reading = $derived(trip.profile);
	// The Δv map holds the solar system only.
	let mapHref = $derived(
		originId === null || isExtrasolarObjectId(originId)
			? resolve('/nav')
			: `${resolve('/nav')}?${new URLSearchParams({ from: originId })}`
	);
	let crumb = $derived<Crumb | null>(
		reading
			? { label: m.travel_all_trajectories(), target: { kind: 'trip' } }
			: { label: m.nav_delta_v(), target: { kind: 'page', href: mapHref } }
	);
	let title = $derived(reading ? routeLabel(reading) : m.travel_title());

	// Mobile snap points: chrome-only collapsed (measured, so it tracks the real
	// header), mid, full. Unlike the detail sheet this opens at the top — a trip
	// is what the page is for — but still has to drag down, or the map it plans
	// a route across is unreachable.

	let innerH = $state(typeof window === 'undefined' ? 800 : window.innerHeight);
	let headerEl = $state<HTMLDivElement | null>(null);
	// Close to the rendered size (icon-lg row + handle + paddings) so the collapsed
	// snap is sane before the first measurement.
	const HEADER_GUESS_PX = 68;
	let headerHeightPx = $state(HEADER_GUESS_PX);
	let collapsedSnap = $derived(`${headerHeightPx}px`);
	let topSnap = $derived(`${Math.max(1, innerH - DRAWER_TOP_GAP_PX)}px`);
	let snapPoints = $derived([collapsedSnap, TRIP_SHEET_MID, topSnap]);
	let activeSnapPoint = $state<number | string | null>(`${HEADER_GUESS_PX}px`);
	let isAtTop = $derived(activeSnapPoint === topSnap);

	let covers = $state(false);
	const cover = trackSheetCover((c) => (covers = c));
	$effect(() => {
		const mobile = isMobile;
		const atTop = isAtTop;
		cover.setAtTop(mobile && atTop);
	});
	$effect(() => () => cover.dispose());
	getContext<MapCover>('mapCover').hold(() => covers);

	// Opening the trip opens the sheet all the way — moved there after mount
	// rather than started there, since vaul opens at its *first* snap point
	// regardless of the bound value. Moving it is also what animates it up.
	onMount(() => {
		const frame = requestAnimationFrame(() => (activeSnapPoint = topSnap));
		return () => cancelAnimationFrame(frame);
	});

	$effect(() => {
		let prev = window.innerHeight;
		const update = () => {
			const next = window.innerHeight;
			// Re-pin a top-snapped sheet to the new height. Otherwise a viewport resize
			// (the mobile keyboard) leaves activeSnapPoint on a px string that is no
			// longer in snapPoints, and vaul silently refuses to re-snap.
			if (activeSnapPoint === `${Math.max(1, prev - DRAWER_TOP_GAP_PX)}px`) {
				activeSnapPoint = `${Math.max(1, next - DRAWER_TOP_GAP_PX)}px`;
			}
			prev = next;
			innerH = next;
		};
		window.addEventListener('resize', update);
		return () => window.removeEventListener('resize', update);
	});

	$effect(() => {
		const el = headerEl;
		if (!el) return;
		const measure = () => {
			const h = Math.ceil(el.getBoundingClientRect().height);
			if (h === headerHeightPx) return;
			// Follow the new height when parked on the collapsed snap, so vaul is not
			// left on a snap point that no longer exists.
			const wasCollapsed = activeSnapPoint === collapsedSnap;
			headerHeightPx = h;
			if (wasCollapsed) activeSnapPoint = `${h}px`;
		};
		measure();
		const ro = new ResizeObserver(measure);
		ro.observe(el);
		return () => ro.disconnect();
	});

	// Report the snap target rather than sampling during the drag: a per-frame
	// getBoundingClientRect loop thrashes layout and makes the transition jank.
	$effect(() => {
		if (!isMobile) {
			onSheetResize?.(0);
			return;
		}
		const s = activeSnapPoint;
		let dvh = 0;
		if (typeof s === 'number') {
			dvh = s * 100;
		} else if (typeof s === 'string') {
			const px = parseFloat(s);
			if (!Number.isNaN(px)) dvh = (px / innerH) * 100;
		}
		onSheetResize?.(dvh);
	});

	// Hand the viewport back on the way out, however the trip was left — otherwise
	// the map's controls stay parked above a sheet that is no longer there.
	$effect(() => () => onSheetResize?.(0));
</script>

{#snippet toolbar()}
	<Button variant="secondary" size="icon-lg" class="rounded-full" onclick={() => shareUrl(title)}>
		<Share2Icon />
		<span class="sr-only">{m.share()}</span>
	</Button>
	<Button variant="secondary" size="icon-lg" class="rounded-full" onclick={onClose}>
		<XIcon />
		<span class="sr-only">{m.close()}</span>
	</Button>
{/snippet}

{#snippet body(contentClass: string)}
	<div class={contentClass}>
		{#if origin || fromId === null || resolvedOnce}
			<TravelPanel
				{isMobile}
				{sunGroup}
				ends={{
					origin: {
						body: origin,
						name:
							fromId === null
								? null
								: origin
									? endpointName(origin, fromId, fromFeatureId, originPad)
									: (pageNames[fromId] ?? fromId),
						site: originSite,
						pads: originPads,
						padId: originPad?.featureId ?? null,
						onPadPick: (pad: LaunchPad) =>
							moveNav({ id: EARTH_ID, featureId: pad.featureId }, 'from'),
						picked: fromId !== null,
						exclude: excludeForOrigin,
						detail: originDetail,
						extrasolar: originAway,
						onChange: (pick: TravelEndpointPick) => moveNav(pickedEnd(pick), 'from')
					},
					target: {
						body: target,
						name:
							toId === null
								? null
								: target
									? endpointName(target, toId, toFeatureId, targetPad)
									: // Named but unplaceable: a destination that reads as empty would
										// look like nothing was chosen.
										(pageNames[toId] ?? toId),
						site: targetSite,
						pads: targetPads,
						padId: targetPad?.featureId ?? null,
						onPadPick: (pad: LaunchPad) =>
							moveNav({ id: EARTH_ID, featureId: pad.featureId }, 'to'),
						picked: toId !== null,
						exclude: excludeForTarget,
						detail: targetDetail,
						extrasolar: targetAway,
						onChange: (pick: TravelEndpointPick) => moveNav(pickedEnd(pick), 'to')
					}
				}}
				{refineBody}
				{sampleEnd}
				{nowJd}
				bodiesById={tripBodies}
				{trip}
				{viewFrame}
				{onPathChange}
				{onOptionsChange}
				{onHoverChange}
				{onTimelineChange}
				{onHazardsChange}
				{onOrbitPreview}
				resolveBodyName={(id) => names[id] ?? pageNames[id] ?? ctx?.getBody(id)?.data.name ?? id}
				onTripChange={(next) => appState?.setTrip(next)}
				onSwap={() => {
					if (!appState) return;
					appState.setNav(navEndOf(appState.view, 'to'), navEndOf(appState.view, 'from'));
				}}
			/>
		{:else if resolving}
			<p class="text-muted-foreground text-xs">{m.travel_locating_ends()}</p>
		{:else}
			<p class="text-muted-foreground text-xs">
				{m.travel_unknown_orbit({ name: (fromId && pageNames[fromId]) || fromId || '' })}
			</p>
		{/if}
	</div>
{/snippet}

{#if isMobile}
	<!-- Non-modal: the sheet shares the screen with the map, which keeps its
	     own pointer events under it. It ignores taps outside: handled, their
	     click is cancelled, and a native checkbox or link does nothing. -->
	<Vaul.Root
		open={true}
		modal={false}
		{snapPoints}
		bind:activeSnapPoint
		shouldScaleBackground={false}
		dismissible={false}
		repositionInputs={false}
		onDrag={cover.onDrag}
		onRelease={cover.onRelease}
	>
		<Vaul.Portal>
			<Vaul.Content
				{inert}
				trapFocus={false}
				interactOutsideBehavior="ignore"
				aria-labelledby="travel-drawer-title"
				class="bg-background fixed inset-x-0 bottom-0 z-50 flex h-dvh max-h-dvh flex-col rounded-t-xl border-t shadow-lg outline-none"
			>
				<div bind:this={headerEl} class="flex flex-col items-center gap-2 px-4 pt-3 pb-2">
					<div class="bg-muted-foreground/40 h-1 w-10 rounded-full"></div>
					<div class="flex w-full items-center justify-between gap-2">
						<DrawerTitle {crumb} {title} id="travel-drawer-title" />
						<div class="flex items-center gap-1.5">{@render toolbar()}</div>
					</div>
				</div>
				<div
					class="min-h-0 flex-1 {isAtTop ? 'overflow-y-auto' : 'overflow-hidden'}"
					style="padding-bottom: calc(1rem + {DRAWER_TOP_GAP_PX}px + var(--safe-bottom));"
				>
					{@render body('px-4 pt-4')}
				</div>
			</Vaul.Content>
		</Vaul.Portal>
	</Vaul.Root>
{:else}
	<aside
		{inert}
		aria-labelledby="travel-drawer-title"
		class="bg-background fixed start-0 top-0 z-50 flex h-full w-[var(--detail-panel)] max-w-[90vw] flex-col border-e shadow-lg"
	>
		<!-- pt aligns the title row with the top-4 featured chips beside it. -->
		<div class="flex items-center justify-between gap-2 px-4 pt-[18px] pb-2">
			<DrawerTitle {crumb} {title} id="travel-drawer-title" />
			<div class="flex items-center gap-1.5">{@render toolbar()}</div>
		</div>
		<ScrollArea class="min-h-0 flex-1">
			{@render body('px-4 pt-4 pb-4')}
		</ScrollArea>
	</aside>
{/if}
