<!--
  The travel panel: describe a trip, get trajectories.

  Two steps. The first describes the trip and lists what could fly it, with all
  those trajectories drawn on the map at once. Choosing one replaces the form
  with that trajectory in detail, and the map with that arc and its timeline.
  `panel.selectedRoute` is which step is showing.

  The whole trip is a link: its two ends are the path (`/nav/<from>/<to>`) and
  everything else — when to go, what to fly, which trajectory is read — is the
  query. The panel owns the live state and mirrors it out; the URL is how it
  comes back.
-->
<script lang="ts">
	import { untrack } from 'svelte';
	import * as m from '#lib/paraglide/messages.js';
	import ArrowUpDownIcon from '@lucide/svelte/icons/arrow-up-down';
	import CircleAlertIcon from '@lucide/svelte/icons/circle-alert';
	import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';
	import MoveRightIcon from '@lucide/svelte/icons/move-right';
	import type { BodyData } from '#lib/types/objects.ts';
	import type { GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
	import { formatJulianDate } from '#lib/format/date.ts';
	import {
		buildTrajectoryPath,
		canDepartFrom,
		checkFeasibility,
		hohmannArcDays,
		endOrbitPreviewRing,
		nextTransferWindows,
		orbitChangeEnds,
		SAME_RADIUS_KM,
		primaryEndOrbit,
		systemArcBounds,
		transferScale,
		travelConstants,
		type AeroAssist,
		type EndOrbit,
		type EphemerisSamples,
		type Route,
		type TrajectoryFrame,
		type SystemEnd,
		type TrajectoryPath,
		type TravelBody,
		type Vec3
	} from '#lib/math/travel/index.ts';
	import { sunPlaceKm } from '#lib/scene/extensions/ephemeris.ts';
	import type { OrbitPreview } from '#lib/scene/objects/travel/orbit-preview.ts';
	import { jdToDate, LAST_DATE_JD } from '#lib/time/jd.ts';
	import {
		aeroPressurePa,
		lookupIn,
		toTravelBody,
		transferCenterId,
		transferFrame,
		transferPlan,
		wellsAbove,
		type TransferPlan
	} from '#lib/travel/travel-body.ts';
	import {
		crossingDeadlineJd,
		interstellarRequestKey,
		solveRequestKey,
		TravelPanelState,
		type BlockReason,
		type InterstellarRequest,
		type SolveRequest
	} from '#lib/travel/panel.svelte.ts';
	import { ASSIST_BODY_IDS } from '#lib/travel/assist-bodies.ts';
	import {
		ORIGIN_MODES,
		serializeTripSuffix,
		type EndpointMode,
		type RouteOption,
		type TimeMode,
		type TripRole,
		type TripState
	} from '#lib/travel/trip.ts';
	import type { EndSite, TravelEndpointPick } from '#lib/travel/endpoint.ts';
	import {
		extrasolarTravelBody,
		systemEndOf,
		type ExtrasolarEnd
	} from '#lib/travel/extrasolar-end.ts';
	import type { FeatureId } from '#lib/fetch/nomenclature/feature-id.ts';
	import type { LaunchPad } from '#lib/travel/launch-pad.ts';
	import { surfaceSiteAt } from '#lib/travel/surface-site.ts';
	import { cosmicReach } from '#lib/travel/cosmic-reach.ts';
	import { fetchBodyNomenclature } from '#lib/fetch/nomenclature/fetch.ts';
	import {
		choicePriceKms,
		hasGround,
		maxCustomAltitudeKm,
		minCustomAltitudeKm,
		orbitChoices,
		orbitFacts,
		settledMode,
		type OrbitChoice
	} from '#lib/travel/orbits.ts';
	import {
		activeFamily,
		familyOf,
		routeTabs,
		type RouteFamily
	} from '#lib/travel/route-families.ts';
	import { buildTimeline, type DrawnDates, type Timeline } from '#lib/travel/timeline.ts';
	import { routeHazards, type Hazard } from '#lib/travel/hazards.ts';
	import type { LabelledPath } from '#lib/travel/labelled-path.ts';
	import { formatAcceleration, formatTripDate } from '#lib/travel/format.ts';
	import { Button } from '#lib/components/ui/button/index.js';
	import InlineMenu from './InlineMenu.svelte';
	import VehicleField from './VehicleField.svelte';
	import TimingField from './TimingField.svelte';
	import ManifestField from './ManifestField.svelte';
	import EndpointField from './EndpointField.svelte';
	import RouteList from './RouteList.svelte';
	import CruiseBox from './CruiseBox.svelte';
	import RouteTabs from './RouteTabs.svelte';
	import RouteDetail from './RouteDetail.svelte';
	import { endpointModeLabel, groundLabel } from './endpoint-labels';
	import { hazardKey, routeKey, timelineKey } from './route-keys';
	import { pastCalendarText, refusalText } from './route-blocked';

	/** One end of the trip as the page describes it. Everything here comes from
	 *  the URL and the catalogue; how the end is *met* is the panel's own. */
	interface EndProps {
		/** The body this end is; null until one is chosen. */
		body: BodyData | null;
		/** Its localized label. */
		name: string | null;
		/** Where on its body the end sits, when it sits somewhere: a named feature,
		 *  or a probe parked on the surface. */
		site: EndSite | null;
		/** The pads an end standing on a launch range could stand on instead,
		 *  busiest first, and which one it stands on now. Empty for every other
		 *  kind of end. */
		pads: readonly LaunchPad[];
		padId: FeatureId | null;
		onPadPick?: (pad: LaunchPad) => void;
		/** Whether the URL names this end at all. Tells the two silences apart:
		 *  nothing chosen yet, versus somewhere with no orbit to meet. */
		picked: boolean;
		/** Bodies it may not be — the other end, plus anything the kernel cannot
		 *  solve a transfer against it. */
		exclude: ReadonlySet<string>;
		/** Its detail bundle; null until it lands. Only the atmosphere is read, so
		 *  a route just prices airless until then. */
		detail: GlobalObjectData | null;
		/** What the extrasolar export says about an end outside the solar system;
		 *  null for any other end. */
		extrasolar: ExtrasolarEnd | null;
		/** Move it. The URL owns the ends, so the panel asks. */
		onChange: (pick: TravelEndpointPick) => void;
	}

	interface Props {
		/** Whether the panel is in the phone layout. Its pickers take the whole
		 *  screen there rather than opening a popover over a drawer's width. */
		isMobile?: boolean;
		/** The trip's two ends. Both are described the same way, so everything
		 *  below reads one of them by role rather than by name. */
		ends: Record<TripRole, EndProps>;
		/** The two ends and their chains up to the Sun, for resolving primaries. */
		bodiesById: Map<string, BodyData>;
		/** What gravity holds the solar system in, as `ExtrasolarEnd.group`. */
		sunGroup: number | null | undefined;
		/** Now, on the app's clock, as a Julian Date. */
		nowJd: number;
		/** The trip's terms as the URL has them — what the panel opens on, and what
		 *  browser-back restores it to. */
		trip: TripState;
		/**
		 * Which frame the trip's ends are drawn in. The map's control owns it — it
		 * changes the picture, not the trip. Only the plan is drawn in it: an
		 * alternative is a shape rather than an itinerary, and the hazard scan reads
		 * distances from the Sun, the one frame they mean anything in.
		 */
		viewFrame: TrajectoryFrame;
		/** Exchange the two ends. */
		onSwap: () => void;
		/** Hand the terms back out after any change, for the URL to mirror. */
		onTripChange: (trip: TripState) => void;
		/** The trajectory being read, as geometry with a label for each of its ends,
		 *  for the map to draw. Null whenever there is nothing to show. */
		onPathChange: (plan: LabelledPath | null) => void;
		/** Every trajectory still on offer, as geometry with a label for each of its
		 *  ends — what the map shows while the choice between them is open, and how
		 *  one is taken off the map. Empty once one has been chosen. */
		onOptionsChange: (options: readonly LabelledPath[]) => void;
		/** Which trajectory the reader is pointing at, by whichever end of the link
		 *  they touched. Null when none. */
		onHoverChange: (id: string | null) => void;
		/** The same trajectory as its legs and the names of its two ends, for the
		 *  timeline along the bottom of the map. */
		onTimelineChange: (timeline: Timeline | null) => void;
		/** What the trajectory being read puts the craft through, for the map to band
		 *  its arc with. Trajectory only — the craft's own reading of them stays in
		 *  the detail. */
		onHazardsChange: (hazards: readonly Hazard[]) => void;
		/** The orbits the two ends are being met in, as rings for the map to draw
		 *  round the live bodies while the trip is still being put together —
		 *  hovered row standing in for its end while an endpoint's list is up.
		 *  `frame` names the ring being interacted with, for the camera to put on
		 *  screen. Empty once a trajectory is chosen: the path draws its own. */
		onOrbitPreview?: (
			previews: readonly OrbitPreview[],
			frame: { bodyId: string; radiusKm: number } | null
		) => void;
		/** What a body passed on the way is called. The two ends name themselves;
		 *  this is for the ones in between — the body a swing-by goes past. */
		resolveBodyName: (bodyId: string) => string;
		/** An end as it is described at a date the search reached, when the row in
		 *  hand does not describe it there. See `RefineEnd`. */
		refineBody?: (id: string, jd: number) => Promise<BodyData | null>;
		/** Where an end really is over the dates a trip can reach, for the ends no
		 *  conic about their primary describes. See `EphemerisSamples`. */
		sampleEnd?: (id: string, centerId: string) => Promise<EphemerisSamples | null>;
	}
	let {
		isMobile = false,
		ends,
		bodiesById,
		sunGroup,
		nowJd,
		trip,
		viewFrame,
		onSwap,
		onTripChange,
		onPathChange,
		onOptionsChange,
		onHoverChange,
		onTimelineChange,
		onHazardsChange,
		onOrbitPreview,
		resolveBodyName,
		refineBody,
		sampleEnd
	}: Props = $props();

	// Seeded once; from here on the two are kept in step by the effects below.
	const panel = new TravelPanelState(untrack(() => trip));

	/** One empty list, shared. A fresh `[]` per read would make every consumer of
	 *  "no hazards" look like a change and re-run on the clock. */
	const NO_HAZARDS: readonly Hazard[] = [];

	// The panel holds the live trip and the URL mirrors it; back/forward is the
	// one direction that flows the other way. Both sides compare the serialized
	// form, so a write that changes nothing the URL carries — a date under "leave
	// now" — cannot come back as a change and start the two echoing.
	$effect(() => {
		const next = panel.trip;
		untrack(() => onTripChange(next));
	});
	$effect(() => {
		const incoming = trip;
		untrack(() => {
			if (serializeTripSuffix(incoming) !== serializeTripSuffix(panel.trip)) {
				panel.applyTrip(incoming);
			}
		});
	});
	let openField = $state<TripRole | 'craft' | null>(null);

	/**
	 * Only one box is open at a time, and the one closing may not be the one that
	 * just opened: clicking the other box opens it and *then* tells this one it
	 * closed, so an unguarded assignment shuts the box the click was for.
	 */
	function setOpenField(field: TripRole | 'craft', open: boolean) {
		if (open) openField = field;
		else if (openField === field) openField = null;
	}
	// Whether each end is a place rather than a whole body; the panel state mirrors
	// it so the mode getters and the field's own rendering agree.
	$effect(() => {
		panel.ends.origin.atSite = ends.origin.site !== null;
		panel.ends.target.atSite = ends.target.site !== null;
	});

	// Where each end sits on its globe, so the drawn trajectory can reach the spot
	// rather than the body. A probe or a pad brings its own coordinates; a feature
	// is named and has to be looked up, so it arrives late like the names do and
	// the geometry key carries it.
	let sitePlaces = $state<Record<TripRole, { lat: number; lon: number } | null>>({
		origin: null,
		target: null
	});
	function loadSitePlace(role: TripRole, bodyId: string | undefined, site: EndSite | null) {
		sitePlaces[role] = null;
		if (!bodyId || !site) return;
		if (site.kind === 'point') {
			sitePlaces[role] = { lat: site.latDeg, lon: site.lonDeg };
			return;
		}
		const featureId = site.featureId;
		fetchBodyNomenclature(bodyId)
			.then((features) => {
				const found = features.find((f) => f.featureId === featureId);
				// Still the end it was asked for: a fetch outlives the pick that
				// started it.
				const still = ends[role].body?.id === bodyId && ends[role].site === site;
				if (found && still) sitePlaces[role] = { lat: found.lat, lon: found.lon };
			})
			.catch((e) => console.warn(`[travel] could not place feature ${featureId} on ${bodyId}:`, e));
	}
	// One effect each: a lookup is a fetch, and moving one end must not re-run the
	// other's.
	$effect(() => {
		const { body, site } = ends.origin;
		untrack(() => loadSitePlace('origin', body?.id, site));
	});
	$effect(() => {
		const { body, site } = ends.target;
		untrack(() => loadSitePlace('target', body?.id, site));
	});
	// The same coordinates price the trip: where a launch leaves from decides how
	// much of the body's spin it keeps, and a landing pays the same in reverse.
	$effect(() => {
		panel.ends.origin.siteLatDeg = sitePlaces.origin?.lat ?? null;
		panel.ends.target.siteLatDeg = sitePlaces.target?.lat ?? null;
	});

	/** Where an end stands, as the kernel reads a spot on a surface. */
	function siteAtOf(role: TripRole) {
		const { body, detail } = ends[role];
		const place = sitePlaces[role];
		return body && place ? surfaceSiteAt(body, detail, place.lat, place.lon) : null;
	}
	let siteAt = $derived.by(() => ({ origin: siteAtOf('origin'), target: siteAtOf('target') }));

	// The trajectory under the pointer, wherever the pointer is: its mark on the
	// launch-window field, or one of its labels out on the map. Both write here and
	// both read it back, which is what makes the two pictures one.
	let hoveredProfile = $state<string | null>(null);
	$effect(() => {
		const id = hoveredProfile;
		untrack(() => onHoverChange(id));
	});
	$effect(() => () => onHoverChange(null));

	// A link can name a craft, and the picker is where the catalogue would
	// otherwise be fetched — without this the trip reads as having no craft until
	// someone opens a list they have no reason to open.
	$effect(() => {
		if (panel.vehicleId !== null && panel.vehicles.length === 0) void panel.loadVehicles();
	});

	// The picker shows the craft that can fly the trip. A craft must leave the way
	// the trip does and have the Δv and endurance for the open route. A craft that
	// cannot be judged stays. The chosen craft always stays, because a hidden
	// selection looks lost.
	let shownVehicles = $derived.by(() => {
		const route = pickerRoute;
		return panel.vehicles.filter((vehicle) => {
			if (vehicle.id === panel.vehicleId) return true;
			if (!canDepartFrom(vehicle, panel.departureMode)) return false;
			if (!route) return true;
			const fit = checkFeasibility(vehicle, route, panel.manifest);
			if (fit.status === 'insufficient-dv' || fit.status === 'over-c3') return false;
			return fit.enduranceRatio === undefined;
		});
	});

	// What kind of transfer this pair needs — across the solar system, out to a
	// body's own moon, or between two moons of one planet — and so which orbit
	// each end is described by and what the arc goes round.
	let lookup = $derived(lookupIn(bodiesById));
	// A star end has only its own record, and a planet's fit can fill its mass.
	let starMu = $derived(
		ends.target.extrasolar?.star.muKm3S2 ?? ends.origin.extrasolar?.star.muKm3S2
	);
	let plan = $derived<TransferPlan | null>(
		ends.origin.body && ends.target.body
			? transferPlan(ends.origin.body, ends.target.body, lookup, starMu)
			: null
	);
	let frame = $derived(transferFrame(plan));
	let interstellar = $derived(plan?.kind === 'interstellar');

	/** What the expansion of the universe leaves of a trip between two systems.
	 *  An end in the solar system has no star place. */
	let reach = $derived.by(() => {
		if (!interstellar) return 'bound';
		const at = (role: TripRole) => ends[role].extrasolar?.star.positionKm ?? null;
		const group = (role: TripRole) => {
			const end = ends[role].extrasolar;
			return end ? end.group : sunGroup;
		};
		// An end whose group did not load is not refused for it.
		const [origin, target] = [group('origin'), group('target')];
		const sameGroup =
			origin === undefined || target === undefined || (origin !== null && origin === target);
		return cosmicReach(at('origin'), at('target'), sameGroup);
	});

	// The route the picker judges each craft against. Between stars each craft
	// flies a route of its own, so the chosen craft's route says nothing about
	// the others.
	let pickerRoute = $derived(interstellar ? null : panel.selectedRoute);

	/**
	 * Which end a same-system transfer crosses to, when that end is measured
	 * rather than modelled — a satellite whose conic about its primary is a
	 * fiction, like anything held at a Lagrange point, has to be read off its own
	 * positions. A key rather than the pair itself: the bodies come off a map
	 * replaced as the catalogue streams in, and a fresh object every time would
	 * re-read a hundred positions for an unchanged trip.
	 */
	let measuredKey = $derived.by(() => {
		const primary = frame.systemPrimary;
		if (!primary) return null;
		const satellite = primary === 'departure' ? ends.target.body : ends.origin.body;
		const centre = primary === 'departure' ? ends.origin.body : ends.target.body;
		if (!satellite?.id.startsWith('probe-') || !centre) return null;
		return `${satellite.id}|${centre.id}`;
	});

	// Landing after the first solve, the way the names and the site coordinates
	// do: the search runs against the elements and re-runs once these are in.
	let samples = $state.raw<{ forId: string; samples: EphemerisSamples } | null>(null);
	$effect(() => {
		const key = measuredKey;
		let stale = false;
		samples = null;
		if (key === null || !sampleEnd) return;
		const [id, centerId] = key.split('|');
		void sampleEnd(id, centerId).then((found) => {
			if (!stale && found) samples = { forId: id, samples: found };
		});
		return () => (stale = true);
	});

	/** The measured positions, once they are for the body being asked about. */
	function measured(body: TravelBody | null): TravelBody | null {
		if (!body || samples?.forId !== body.id) return body;
		return { ...body, samples: samples.samples };
	}

	/** The kernel's view of one end, rebuilt whenever its body or its detail
	 *  changes. */
	function travelOf(role: TripRole): TravelBody | null {
		const { body, detail, extrasolar } = ends[role];
		if (extrasolar) return extrasolarTravelBody(extrasolar, frame.centralMu);
		return measured(body ? toTravelBody(body, lookup, detail, frame.orbit) : null);
	}
	let travel = $derived.by(() => ({ origin: travelOf('origin'), target: travelOf('target') }));

	/** The kernel's view of one end on a trip between two systems. */
	function systemEndFor(role: TripRole, view: TravelBody): SystemEnd {
		const { body, extrasolar } = ends[role];
		const wells = body ? wellsAbove(body, lookup) : null;
		return systemEndOf(view, extrasolar, wells ?? []);
	}

	// The same two ends the routes were priced against. A body that does not
	// keep still is re-described at the trip's own dates, so anything read back
	// off a route has to ask the same body — drawing against the ends as they
	// stand now put a system transfer's satellite out of its own cruise reach.
	// One each rather than a pair in a wrapper: everything below reads both, and a
	// fresh wrapper would re-run the arc builders after every solve that described
	// the same two bodies.
	let solved = $derived(panel.pricedEnds);
	let pathOrigin = $derived(solved?.origin ?? travel.origin);
	let pathTarget = $derived(solved?.target ?? travel.target);

	/** Only a body with a surface can be landed on or left from the ground. */
	function hasGroundAt(role: TripRole): boolean {
		const body = travel[role];
		return body ? hasGround(body) : true;
	}

	/** What a body contributes to which orbits it can hold: its spin, from the
	 *  detail bundle, and how much room it has, from the orbit it is itself on.
	 *  What a star offers turns on the trip: see `OrbitFacts.crossing`. */
	function factsOf(role: TripRole) {
		const { body, detail } = ends[role];
		const known = travel[role];
		if (!body || !known) return null;
		return { ...orbitFacts(body, known, detail), crossing: interstellar };
	}
	let facts = $derived.by(() => ({ origin: factsOf('origin'), target: factsOf('target') }));

	/** Every way one end can be met. A named place on a surface has already
	 *  answered how it is met, so its box offers nothing — which is what an empty
	 *  list means to `EndpointField`. */
	function choicesOf(role: TripRole): OrbitChoice[] {
		const body = travel[role];
		const known = facts[role];
		const end = panel.ends[role];
		if (!body || !known || end.atSite) return [];
		return orbitChoices(body, known, role, {
			hasSurface: hasGroundAt(role),
			customAltKm: end.altKm,
			customApoAltKm: end.apoAltKm,
			incDeg: end.incDeg,
			argPeriDeg: end.argPeriDeg
		});
	}

	/** Whether an arrival is somewhere other than where the trip already is.
	 *  Asked of the destination alone: the departure is where you are, and a
	 *  departure list that dropped it would drop the only end it has. */
	function awayFromHere(choice: OrbitChoice): boolean {
		if (choice.kind === 'flyby') return false;
		if (choice.kind === 'surface') return panel.departureMode !== 'surface';
		const from = panel.ends.origin.orbit;
		if (!from || !choice.orbit) return true;
		return (
			Math.abs(choice.orbit.rPeriKm - from.rPeriKm) > SAME_RADIUS_KM ||
			Math.abs(choice.orbit.rApoKm - from.rApoKm) > SAME_RADIUS_KM
		);
	}

	let choices = $derived.by<Record<TripRole, OrbitChoice[]>>(() => {
		const arrivals = choicesOf('target');
		return {
			origin: choicesOf('origin'),
			// Where the trip already is is not somewhere to go: on a same-body trip the
			// departure's own orbit drops out of the arrivals, along with the two that
			// mean nothing at home — flying past where you are, and landing back on the
			// ground you lifted off.
			target: frame.orbitChange ? arrivals.filter(awayFromHere) : arrivals
		};
	});

	/**
	 * Replace a mode that the body cannot hold, such as a stationary orbit at
	 * Venus.
	 *
	 * The spin that gives a stationary orbit comes with the detail bundle, so
	 * the check waits for the bundle. An end outside the solar system has no
	 * bundle.
	 */
	function settleMode(role: TripRole) {
		const list = choices[role];
		const settled = !!ends[role].detail || !!ends[role].extrasolar;
		if (!settled || !list.length) return;
		const end = panel.ends[role];
		end.mode = settledMode(list, end.mode);
	}
	// One effect each, so neither end's list can retire the other's mode.
	$effect(() => {
		settleMode('origin');
	});
	$effect(() => {
		settleMode('target');
	});

	/** Which pad an end stands on, when it stands on one — the row the box shows
	 *  as pressed, and the line under the body's name. */
	function padOf(role: TripRole) {
		const { pads, padId } = ends[role];
		return pads.find((p) => p.featureId === padId) ?? null;
	}
	let standingPad = $derived.by(() => ({ origin: padOf('origin'), target: padOf('target') }));
	let groundLines = $derived.by(() => ({
		origin: groundLabel('origin', standingPad.origin, sitePlaces.origin),
		target: groundLabel('target', standingPad.target, sitePlaces.target)
	}));

	/** How an end is met, in words. Null if there was no choice: a named place,
	 *  or a body with no data. */
	function endLabel(role: TripRole): string | null {
		const list = choices[role];
		const { mode, atSite } = panel.ends[role];
		// A place answered "how" by being where it is. The trajectory line names
		// the place and stops there — which pad of a range, or which corner of a
		// crater, is the picker's business and would treble the line's height.
		if (atSite || list.length === 0) return null;
		// Use the priced shape. A body has a maximum orbit height, and both ends of
		// a custom orbit come off it.
		const priced = list.find((c) => c.kind === mode);
		return endpointModeLabel(mode, role, priced?.periAltKm ?? null, priced?.apoAltKm ?? null);
	}
	let modeLabels = $derived.by(() => ({ origin: endLabel('origin'), target: endLabel('target') }));

	// The orbit each end is met in, handed to the panel so every builder prices
	// the same one. A mode with no orbit of its own — a landing, a flyby — leaves
	// it unset and the kernel falls back to its parking orbit.
	function handOverOrbit(role: TripRole) {
		const end = panel.ends[role];
		panel.setEndOrbit(role, choices[role].find((c) => c.kind === end.mode)?.orbit);
	}
	$effect(() => {
		handOverOrbit('origin');
	});
	$effect(() => {
		handOverOrbit('target');
	});

	/** What each endpoint's list is showing, reported by the field: null while
	 *  the list is closed, a null orbit for an open list on a row naming none.
	 *  Replaced wholesale rather than written into, the way the orbits it carries
	 *  are. */
	let openLists = $state.raw<Record<TripRole, { orbit: EndOrbit | null } | null>>({
		origin: null,
		target: null
	});
	// Untracked: the field posts from an effect of its own, and reading the pair
	// to replace it there would make that effect its own dependency.
	function showList(role: TripRole, shown: { orbit: EndOrbit | null } | null) {
		const next = { ...untrack(() => openLists) };
		next[role] = shown;
		openLists = next;
	}

	/** An end's orbit as a ring round its live body: the row its open list is
	 *  showing, else the picked one. The ring is the picked shape in the picked
	 *  plane — the flown plane waits for a solve, and the settled trajectory
	 *  draws that itself. */
	function endRing(role: TripRole): OrbitPreview | null {
		const list = openLists[role];
		const body = ends[role].body;
		const known = travel[role];
		const orbit = list ? list.orbit : panel.ends[role].orbit;
		if (!orbit || !body || !known) return null;
		return {
			bodyId: body.id,
			pointsKm: endOrbitPreviewRing(orbit, known.poleEcliptic),
			radiusKm: orbit.rApoKm
		};
	}

	// Both ends' rings ride the map through the whole choosing state, not just
	// while a list is up — which orbit a trajectory ends in is part of reading
	// it. The camera only moves for the end being interacted with.
	$effect(() => {
		if (!onOrbitPreview) return;
		if (chosen) {
			onOrbitPreview([], null);
			return;
		}
		const rings: OrbitPreview[] = [];
		let frame: { bodyId: string; radiusKm: number } | null = null;
		for (const role of ['origin', 'target'] as const) {
			const ring = endRing(role);
			if (!ring) continue;
			rings.push(ring);
			if (openLists[role] && openField === role) {
				frame = { bodyId: ring.bodyId, radiusKm: ring.radiusKm };
			}
		}
		onOrbitPreview(rings, frame);
	});
	$effect(() => () => onOrbitPreview?.([], null));

	/**
	 * What one orbit would cost at this end, on the trajectory being read.
	 * Priced from the chosen route's excess speed, so the figures move with the
	 * trajectory rather than standing for a trip nobody picked — and there are
	 * none before the first solve, since "how much is a stationary orbit" has no
	 * answer without an arc.
	 */
	function priceEnd(role: TripRole, choice: OrbitChoice): number | null {
		// Before a trajectory is chosen the balanced one stands in for the trip:
		// which orbit is cheap depends on how fast the arc is going when it gets
		// there, and the fast route's excess speed would price every choice as
		// though the reader had already picked the most expensive way to travel.
		const route =
			panel.selectedRoute ??
			panel.offered.find((o) => o.profile === 'balanced')?.route ??
			panel.offered[0]?.route ??
			null;
		const body = travel[role];
		if (!route || !body) return null;
		return choicePriceKms(route, body, role, choice, panel.effectiveAero, !!facts[role]?.isStar);
	}

	// A flyby never slows down, so there is nothing for an atmosphere to do. A
	// destination whose envelope the kernel would ignore must not show the
	// control either — the same gate `canAeroBrake` applies. Asked of the detail
	// bundle rather than the kernel's own view of it, which is rebuilt from the scene's body
	// index and briefly resolves to nothing; a control that vanishes and comes
	// back between a press and its release swallows the click.
	let targetHasAir = $derived(
		(aeroPressurePa(ends.target.detail) ?? 0) >= travelConstants.AERO_MIN_PRESSURE_PA
	);
	let isLanding = $derived(panel.ends.target.atSite || panel.ends.target.mode === 'surface');
	// A held stop between two systems reaches the planet at rest, so the air has no
	// part in it.
	let heldStop = $derived.by(() => {
		const route = panel.selectedRoute ?? panel.offered[0]?.route;
		return route?.interstellar !== undefined && !(route.vInfArrKms > 0);
	});
	let showAero = $derived(targetHasAir && panel.ends.target.mode !== 'flyby' && !heldStop);
	// Ordered by how much of the arrival is still flown on the engine: all of it,
	// then the capture burn only, then none of it. Aerobraking walks a loose orbit
	// down into a tight one, so it is only on offer when a tight one is what was
	// asked for.
	let aeroChoices = $derived([
		{ value: 'none' as const, label: m.travel_aero_none() },
		...(panel.aerobrakingApplies
			? [{ value: 'aerobraking' as const, label: m.travel_aero_aerobraking() }]
			: []),
		{
			value: 'aerocapture' as const,
			label: isLanding ? m.travel_aero_direct_entry() : m.travel_aero_aerocapture()
		}
	]);
	// A trip that was aerobraking and is now landing is not braking on the way in
	// at all until it says so again — and what the control shows is exactly what
	// the routes are priced with.
	let aeroValue = $derived(panel.effectiveAero);
	// Candidates for a swing-by. Only a heliocentric trip gets any: inside one
	// system the transfer already goes round the only body massive enough to
	// bend it. No detail bundle is fetched for them — the only thing one would
	// add is an atmosphere, and nothing lands on a body it swings past.
	let assistBodies = $derived.by<TravelBody[]>(() => {
		const bodies = bodiesById;
		const heliocentric = frame.orbit === 'heliocentric';
		// Untracked, and load-bearing: a candidate on screen is the scene's own row,
		// rewritten as the clock runs, so reading it here would make the search a
		// function of the clock — and it takes about a second, so a list that
		// changed twice a second would never finish one.
		return untrack(() => {
			if (!heliocentric) return [];
			const lookup = lookupIn(bodies);
			const out: TravelBody[] = [];
			for (const id of ASSIST_BODY_IDS) {
				const body = bodies.get(id);
				if (!body) continue;
				const travel = toTravelBody(body, lookup);
				if (travel) out.push(travel);
			}
			return out;
		});
	});

	// A trip at one body with no arc between its ends: the same orbit twice, or
	// two points on the ground, which is a hop rather than an orbit change.
	let samePlace = $derived(
		plan?.kind === 'orbit-change' &&
			travel.origin !== null &&
			orbitChangeEnds(travel.origin, {
				departureMode: panel.departureMode,
				arrivalMode: panel.arrivalMode,
				...panel.endTerms
			}) === null
	);
	/** Which of the two same-body nothings it is: a hop between two points on the
	 *  ground, or the one orbit named at both ends. */
	let surfaceHop = $derived(panel.departureMode === 'surface' && panel.arrivalMode === 'landing');

	/** Whether an end is a planet of another star with neither a mass nor a radius. */
	function sizeless(role: TripRole): boolean {
		return ends[role].extrasolar?.planet?.size === null;
	}

	// An end that never resolved is an end with no orbit, not an empty form. The
	// destination is asked for first: it is the question the panel exists to
	// answer, and a departure with nowhere to go prices nothing.
	let block = $derived<BlockReason | null>(
		plan === null
			? !ends.target.picked
				? 'no-target'
				: !ends.origin.picked
					? 'no-origin'
					: 'unknown-orbit'
			: samePlace
				? surfaceHop
					? 'surface-hop'
					: 'same-place'
				: plan.kind === 'blocked'
					? plan.reason
					: reach !== 'bound'
						? reach
						: sizeless('origin') || sizeless('target')
							? 'unknown-size'
							: null
	);

	/** The name of a body of the trip: an end by the name the page gives it. */
	function nameOf(id: string): string {
		for (const role of ['origin', 'target'] as const) {
			if (ends[role].body?.id === id) return ends[role].name ?? id;
		}
		return resolveBodyName(id);
	}

	/** The end with no orbit to fly: one that did not resolve, the one the plan
	 *  blocks on, else, for a search with no window, one whose orbit is no
	 *  closed ellipse. */
	function orbitlessEnd(): TripRole {
		const roles = ['origin', 'target'] as const;
		const unresolved = roles.find((role) => !ends[role].body || !travel[role]);
		if (unresolved) return unresolved;
		if (plan?.kind === 'blocked') {
			return ends.origin.body?.id === plan.bodyId ? 'origin' : 'target';
		}
		const { a, e } = travel.origin!.elements;
		return a > 0 && e < 1 ? 'target' : 'origin';
	}

	/** What the block is about, by name, for its message. */
	let blockedName = $derived.by(() => {
		const reason = panel.blocked;
		if (reason === 'unknown-primary' && plan?.kind === 'blocked') return nameOf(plan.bodyId);
		if (reason === 'unknown-size') return ends[sizeless('origin') ? 'origin' : 'target'].name ?? '';
		if (reason !== 'unknown-orbit') return '';
		return ends[orbitlessEnd()].name ?? '';
	});

	// A trip out to a body's own moon waits for nothing: the satellite comes round
	// every orbit, so every departure date is a window and naming one would be
	// noise. Two moons of one planet do have alignments, just fast ones.
	let nextWindowJd = $derived.by(() => {
		// A trip between two orbits about one body waits for nothing either: the
		// pair of burns is there on every revolution.
		const { origin, target } = travel;
		if (!origin || !target || block || interstellar || frame.systemPrimary || frame.orbitChange) {
			return null;
		}
		const windows = nextTransferWindows(origin, target, nowJd, 1, frame.centralMu);
		return windows.length > 0 ? windows[0] : null;
	});

	// A deadline in the present admits nothing. In one system "arrive by" opens
	// one slowest transfer out, so the search sees its whole window. Between two
	// systems it opens on the end of the fastest crossing, the first date with a
	// route.
	function defaultPickedJd(mode: TimeMode): number {
		const { origin, target } = travel;
		if (mode !== 'arrive' || !origin || !target) return nowJd;
		if (interstellar) {
			const deadlineJd = 'interstellar' in job ? crossingDeadlineJd(job.interstellar) : null;
			return deadlineJd ?? nowJd;
		}
		if (frame.orbitChange) {
			// The half-ellipse between the two orbits is the slowest crossing here,
			// and the only one a deadline has to admit.
			const arc = orbitChangeEnds(origin, {
				departureMode: panel.departureMode,
				arrivalMode: panel.arrivalMode,
				...panel.endTerms
			});
			if (!arc || arc.singleBurn) return nowJd;
			return (
				nowJd +
				hohmannArcDays(
					origin.mu,
					Math.min(arc.rFromKm, arc.rToKm),
					Math.max(arc.rFromKm, arc.rToKm)
				)
			);
		}
		const outbound = frame.systemPrimary === 'departure';
		const primary = outbound ? origin : target;
		const slowest = frame.systemPrimary
			? (systemArcBounds(
					primary,
					outbound ? target : origin,
					primaryEndOrbit(primary, outbound, {
						departureMode: panel.departureMode,
						...panel.endTerms
					}),
					nowJd
				)?.slowestDays ?? null)
			: (transferScale(origin, target, nowJd, frame.centralMu)?.days ?? null);
		return nowJd + (slowest ?? 0);
	}

	// The kernel's view of an end at one of the dates the search arrived at. The
	// two ends are read at different dates on purpose: what a transfer needs is
	// where the origin is when it leaves and where the destination is when it
	// gets there, and for anything that does not keep still those are described
	// by different elements.
	async function refineEnd(role: TripRole, jd: number): Promise<TravelBody | null> {
		const { body, detail } = ends[role];
		if (!body || !refineBody) return null;
		const fresh = await refineBody(body.id, jd);
		if (!fresh) return null;
		// Measured positions outrank any re-description of the elements, and the
		// pass they are handed to prices the whole crossing against them.
		return measured(toTravelBody(fresh, lookup, detail, frame.orbit));
	}

	/** What to put to the panel: one whole question, a trip between two systems,
	 *  or the reason there is no question. An end that never resolved has no
	 *  orbit to leave from. */
	let job = $derived<
		{ block: BlockReason } | { interstellar: InterstellarRequest } | { request: SolveRequest }
	>(
		block
			? { block }
			: travel.origin && travel.target
				? interstellar
					? {
							interstellar: panel.interstellarRequest(
								systemEndFor('origin', travel.origin),
								systemEndFor('target', travel.target),
								nowJd
							)
						}
					: {
							request: {
								origin: travel.origin,
								target: travel.target,
								nowJd,
								frame,
								terms: panel.solveTerms
							}
						}
				: { block: 'unknown-orbit' }
	);

	// One effect owns re-solving, and it turns on this key alone. Content, not
	// identity: the ends are rebuilt whenever the scene re-describes a body, and
	// a porkchop is far too expensive to redo because an equal object arrived.
	let solveKey = $derived(
		'block' in job
			? `blocked|${job.block}`
			: 'interstellar' in job
				? `interstellar|${interstellarRequestKey(job.interstellar)}`
				: solveRequestKey(job.request)
	);

	$effect(() => {
		void solveKey;
		untrack(() => {
			if ('block' in job) panel.block(job.block);
			else if ('interstellar' in job) panel.solveInterstellar(job.interstellar);
			else void panel.solve(job.request, refineEnd);
		});
	});

	// The two trajectories that come off the craft are their own effect: they
	// turn on the ship, which the solve above deliberately ignores, and answer
	// without a worker so they cost nothing to redo. Cargo is read for the
	// spiral alone — the one trajectory a loaded hold makes slower as well as
	// dearer.
	$effect(() => {
		const from = pathOrigin;
		const to = pathTarget;
		const payloadKg = panel.payloadKg;
		const siteLats = [panel.ends.origin.siteLatDeg, panel.ends.target.siteLatDeg];
		void payloadKg;
		void siteLats;
		// A trip between two systems gets its arcs from its own solve.
		if (interstellar) return;
		if (block || !from || !to) {
			panel.torchPresets = [];
			panel.torchCustom = null;
			panel.spiral = null;
			return;
		}
		panel.updateTorch(from, to, nowJd, frame);
		panel.updateSpiral(from, to, nowJd, frame);
	});

	// A fourth effect for the coast alone. It is the one input that moves under a
	// drag, and a drag must not solve the presets or the trip between two systems
	// again on every frame.
	$effect(() => {
		const coast = panel.coastFraction;
		void coast;
		if (interstellar) {
			panel.updateInterstellarCustom();
			return;
		}
		const from = pathOrigin;
		const to = pathTarget;
		if (block || !from || !to) {
			panel.torchCustom = null;
			return;
		}
		panel.updateTorchCustom(from, to, nowJd, frame);
	});

	// And the swing-by hunt is a third, for the same reason again: it sweeps a
	// decade of departures per candidate body and answers about a second later, so
	// the three direct routes must not be held up waiting for it. The craft is not
	// among its inputs — a different ship flies the same trajectory.
	$effect(() => {
		const from = pathOrigin;
		const to = pathTarget;
		const vias = assistBodies;
		const departure = panel.ends.origin.mode;
		const arrival = panel.ends.target.mode;
		// Braking is among them: the hunt is judged against the direct routes, and
		// they are priced with it.
		const braking = panel.effectiveAero;
		const siteLats = [panel.ends.origin.siteLatDeg, panel.ends.target.siteLatDeg];
		void departure;
		void arrival;
		void braking;
		void siteLats;

		// A swing-by buys speed towards somewhere else; a trip that stays at one
		// body has nowhere for it to buy speed towards.
		if (block || interstellar || !from || !to || vias.length === 0 || frame.orbitChange) {
			panel.clearAssist();
			return;
		}
		void panel.updateAssist(from, to, vias, nowJd, { centralMu: frame.centralMu });
	});

	$effect(() => () => panel.dispose());

	// The frame every drawn arc is measured from — which is not the body the
	// pricing calls the centre, but the one the elements are referenced to.
	let centerId = $derived.by(() => {
		if (!plan || !ends.origin.body || !ends.target.body) return null;
		const center = transferCenterId(plan, ends.origin.body, ends.target.body, lookup);
		// A star on an orbit would carry a crossing with it.
		const leaving = ends.origin.extrasolar?.star;
		return interstellar && leaving?.id === center ? leaving.fixedId : center;
	});

	/** A route as the map takes it: geometry, plus what to write at each end.
	 *  `onSelect` is what makes it an offer rather than the plan. */
	function labelled(
		id: string,
		route: Route,
		path: TrajectoryPath,
		offer?: { onSelect: () => void; onHover: (hovered: boolean) => void }
	): LabelledPath {
		return {
			id,
			path,
			departure: { name: ends.origin.name ?? '', when: formatJulianDate(route.departJd) },
			arrival: {
				name: ends.target.name ?? '',
				when: formatTripDate(route.arriveJd, route.departJd)
			},
			...offer
		};
	}

	// Where the Sun is on the dates of the solar ends on offer. The kernel keeps the
	// Sun at the barycentre, so the line misses a solar body by up to 0.01 au until
	// this lands, late like the site coordinates. Whole days: the Sun moves about
	// 1,100 km a day, and a drag of the coast moves a date on every frame.
	let sunPlaces = $state.raw<ReadonlyMap<number, Vec3 | null>>(new Map());
	let sunDays = $derived.by(() => {
		const days = new Set<number>();
		if (!interstellar) return days;
		for (const route of [panel.selectedRoute, ...panel.offered.map((choice) => choice.route)]) {
			if (route && !ends.origin.extrasolar) days.add(Math.round(route.departJd));
			if (route && !ends.target.extrasolar) days.add(Math.round(route.arriveJd));
		}
		return days;
	});
	let sunDaysKey = $derived([...sunDays].join());
	$effect(() => {
		void sunDaysKey;
		untrack(() => {
			const wanted = [...sunDays].filter((day) => !sunPlaces.has(day));
			if (wanted.length === 0) return;
			const reads = wanted.map(async (day): Promise<[number, Vec3 | null]> => {
				if (day >= LAST_DATE_JD) return [day, null];
				return [day, await sunPlaceKm(jdToDate(day)).catch(() => null)];
			});
			void Promise.all(reads).then((found) => (sunPlaces = new Map([...sunPlaces, ...found])));
		});
	});

	/** One route as geometry, or null when it cannot be drawn. */
	function buildPath(
		route: Route,
		center: string,
		pathFrame: TrajectoryFrame = 'interplanetary'
	): TrajectoryPath | null {
		if (!pathOrigin || !pathTarget) return null;
		const leaving = ends.origin.extrasolar?.star;
		return buildTrajectoryPath(pathOrigin, pathTarget, route, {
			centerId: center,
			// A trip between two other stars is drawn about the star it leaves.
			centerKm: leaving?.fixedId === center ? leaving.positionKm : undefined,
			systems: interstellar
				? {
						origin: systemEndFor('origin', pathOrigin),
						target: systemEndFor('target', pathTarget)
					}
				: undefined,
			sunOffsetKm: (jd) => sunPlaces.get(Math.round(jd)) ?? null,
			centralMu: frame.centralMu,
			systemPrimary: frame.systemPrimary,
			orbitChange: frame.orbitChange,
			frame: pathFrame,
			// A swing-by route is drawn as two arcs meeting at a body neither end
			// is, so the geometry needs the same candidates the search had.
			vias: assistBodies,
			surfaceSites: {
				departure: siteAt.origin ?? undefined,
				arrival: siteAt.target ?? undefined
			}
		});
	}

	// The site coordinates land after the geometry is first drawn, the way the
	// names land after the labels; their arrival has to re-aim the ground leg.
	let sitesKey = $derived((siteAt.origin ? 'o' : '') + (siteAt.target ? 't' : ''));

	let pathKey = $derived.by(() => {
		const route = panel.selectedRoute;
		if (!route || !centerId) return null;
		// The end names are on the labels, and they land after the geometry does.
		return [
			ends.origin.name ?? '',
			ends.target.name ?? '',
			viewFrame,
			sitesKey,
			sunPlaces.size,
			panel.pricedRevision,
			routeKey(route, centerId, frame)
		].join(';');
	});

	// The dates the drawn plan knows better than the priced legs — the timeline's
	// cards take these, so picking one shows the place its line is drawn at
	// instead of piling every arrival instant on the crossing's own date.
	let planDrawn = $state<DrawnDates | null>(null);

	// One effect owns the drawn path, the way one owns the solve. Everything it
	// reads beyond the key is untracked, so a route object replaced with an equal
	// one cannot get the geometry rebuilt behind the key's back.
	$effect(() => {
		const key = pathKey;
		untrack(() => {
			const route = panel.selectedRoute;
			if (key === null || !route || !centerId) {
				planDrawn = null;
				onPathChange(null);
				return;
			}
			const path = buildPath(route, centerId, viewFrame);
			if (!path) {
				console.warn(
					`[travel] no drawable path for ${route.departureId} → ${route.targetId} ` +
						`(depart ${route.departJd}, ${route.tofDays} d)`
				);
				planDrawn = null;
				onPathChange(null);
				return;
			}
			const departureEnd = path.endOrbits.find((end) => end.at === 'departure');
			const arrivalEnd = path.endOrbits.find((end) => end.at === 'arrival');
			planDrawn = {
				liftoffJd: departureEnd?.surfaceJd,
				touchdownJd: arrivalEnd?.surfaceJd,
				cruiseJd: departureEnd?.jds.at(-1),
				turnOutJd: departureEnd?.turnJd,
				captureJd: arrivalEnd?.periJd,
				// The line's last date is the raise only while the trip ends in
				// orbit and turns no plane; a landing's runs on to the ground, and a
				// plane change coasts on past the raise to the node it is made at.
				raiseJd:
					arrivalEnd?.surfaceJd === undefined
						? (arrivalEnd?.turnBurnJd ?? arrivalEnd?.jds.at(-1))
						: undefined,
				turnInJd: arrivalEnd?.surfaceJd === undefined ? arrivalEnd?.turnJd : undefined
			};
			onPathChange(labelled(panel.selectedProfile ?? 'plan', route, path));
		});
	});

	// Every other trajectory on offer, which is what the map is for while the list
	// is up: a trajectory is a shape long before it is a set of figures, and seeing
	// the five of them at once is how the list gets read. They stay after one is
	// taken — the scene draws them faint by then — so the plan can be read against
	// what it beat.
	//
	// Keyed like the one above, and separately, so opening a trajectory does not
	// re-propagate the others and a re-solve that changes nothing rebuilds nothing.
	let alternatives = $derived(
		panel.offered.filter((choice) => choice.profile !== panel.selectedProfile)
	);
	let optionsKey = $derived.by(() => {
		if (!centerId) return null;
		const keys = alternatives.map((choice) => routeKey(choice.route, centerId, frame));
		// The end names are on the labels, and they land after the geometry does.
		return keys.length > 0
			? [
					ends.origin.name ?? '',
					ends.target.name ?? '',
					sitesKey,
					sunPlaces.size,
					panel.pricedRevision,
					...keys
				].join(';')
			: null;
	});

	$effect(() => {
		const key = optionsKey;
		untrack(() => {
			if (key === null || !centerId) {
				onOptionsChange([]);
				return;
			}
			const options: LabelledPath[] = [];
			for (const choice of alternatives) {
				const path = buildPath(choice.route, centerId);
				// A route that cannot be drawn is still a route: it keeps its row in the
				// list and simply contributes no line.
				if (!path) continue;
				const profile = choice.profile;
				options.push(
					labelled(profile, choice.route, path, {
						onSelect: () => panel.choose(profile),
						onHover: (hovered) => (hoveredProfile = hovered ? profile : null)
					})
				);
			}
			onOptionsChange(options);
		});
	});

	// What every trajectory on offer puts the craft through, not just the one
	// being read. Keyed separately from the two above: nothing here depends on
	// the end names, so a late-landing label must not cost six scans.
	let hazardsKey = $derived.by(() => {
		if (!centerId) return null;
		const keys = panel.offered.map((choice) => hazardKey(choice.route, centerId, frame));
		// The frame decides whether a distance from the centre is a distance from
		// the Sun, which is what half of these are read off.
		return keys.length > 0 ? [frame.orbit, panel.pricedRevision, ...keys].join(';') : null;
	});

	let hazardsByProfile = $state.raw<ReadonlyMap<RouteOption, Hazard[]>>(new Map());

	// A row measures its chips again when it gets a new array, so a route that did
	// not change keeps the array of the last scan. Without this, every row would
	// flash while the cruise slider moves the custom arc. A change of context
	// drops the arrays, because the same route can then read differently.
	let hazardCache = new WeakMap<Route, Hazard[]>();
	let hazardCacheContext: string | null = null;

	$effect(() => {
		const key = hazardsKey;
		untrack(() => {
			if (key === null || !centerId || !pathOrigin || !pathTarget) {
				hazardsByProfile = new Map();
				return;
			}
			const context = {
				centerId,
				centralMu: frame.centralMu,
				systemPrimary: frame.systemPrimary,
				orbitChange: frame.orbitChange,
				// A swing-by route is two arcs meeting at a body neither end is, so the
				// scan needs the same candidates the search had to rebuild the second.
				vias: assistBodies
			};
			const contextKey = [centerId, frame.orbit, panel.pricedRevision].join(';');
			if (contextKey !== hazardCacheContext) {
				hazardCache = new WeakMap();
				hazardCacheContext = contextKey;
			}
			const next = new Map<RouteOption, Hazard[]>();
			for (const choice of panel.offered) {
				let hazards = hazardCache.get(choice.route);
				if (!hazards) {
					hazards = routeHazards(pathOrigin, pathTarget, choice.route, context);
					hazardCache.set(choice.route, hazards);
				}
				next.set(choice.profile, hazards);
			}
			hazardsByProfile = next;
		});
	});

	// The chosen trajectory's own. Null profile is the list still being read, which
	// is a map with nothing to mark on it.
	let selectedHazards = $derived.by(() => {
		const profile = panel.selectedProfile;
		if (profile === null) return NO_HAZARDS;
		return hazardsByProfile.get(profile) ?? NO_HAZARDS;
	});

	$effect(() => {
		onHazardsChange(selectedHazards);
	});

	// The trip as its legs rather than as geometry. Keyed the same way and for the
	// same reason, but separately: a trajectory whose arc cannot be rebuilt still
	// has dates, and a timeline is the one part of it that can always be shown.
	let selectedTimelineKey = $derived.by(() => {
		const route = panel.selectedRoute;
		if (!route) return null;
		return timelineKey(route, ends.origin.name, ends.target.name, timelineBodies, planDrawn);
	});

	/** The two ends as the kernel knows them, once both are known. What the orbit
	 *  each end is flown from or into is derived from. */
	let timelineBodies = $derived(
		pathOrigin && pathTarget ? { departure: pathOrigin, target: pathTarget } : null
	);

	$effect(() => {
		const key = selectedTimelineKey;
		untrack(() => {
			const route = panel.selectedRoute;
			if (key === null || !route) {
				onTimelineChange(null);
				return;
			}
			onTimelineChange({
				entries: buildTimeline(
					route,
					(bodyId) => {
						for (const role of ['origin', 'target'] as const) {
							const end = ends[role];
							if (bodyId === end.body?.id && end.name) return end.name;
						}
						return resolveBodyName(bodyId);
					},
					timelineBodies,
					planDrawn
				),
				names: { origin: ends.origin.name ?? '', target: ends.target.name ?? '' }
			});
		});
	});

	// Leaving the planner takes its trajectories off the map with it.
	$effect(() => () => onPathChange(null));
	$effect(() => () => onOptionsChange([]));
	$effect(() => () => onTimelineChange(null));
	$effect(() => () => onHazardsChange(NO_HAZARDS));

	// One end is enough: exchanging it with an empty one turns "going to Mars"
	// into "leaving Mars", which is how half a trip gets turned round.
	let anyEnd = $derived(ends.origin.picked || ends.target.picked);

	// Which of the two steps is showing. A trajectory is chosen or it is not, and
	// that is the whole of it — there is no third state where the form and the
	// trajectory are both up.
	let chosen = $derived(panel.selected);

	// Which family of trajectory is being read. Kept here rather than in the list,
	// which goes away whenever one is opened: stepping back should land on the tab
	// it was left on.
	let wantedFamily = $state<RouteFamily | null>(null);
	let tabs = $derived(routeTabs(panel.offered, panel.assistSearching));
	let family = $derived(activeFamily(tabs, wantedFamily));

	// A crossing that ends past the last date that can be shown misses every
	// deadline, and a longer coast only makes it later. So the note says that a
	// date does not help, and the cruise slider is not offered.
	let lateNote = $derived(
		panel.crossingPastCalendar ? pastCalendarText() : m.travel_no_routes_by_date()
	);
	let cruiseRecovers = $derived(panel.lateCrossing === 'torch' && !panel.crossingPastCalendar);

	// Opening a trajectory says which tab the reader is in as surely as picking
	// one does — including a link that opened straight onto a swing-by, which
	// otherwise steps back to a tab it was never on.
	$effect(() => {
		const profile = chosen?.profile;
		if (profile) untrack(() => (wantedFamily = familyOf(profile)));
	});

	function swap() {
		// Every term rides along with the end it belongs to — a plane is measured
		// against its own body's equator, and an altitude against its own surface.
		const departing = panel.ends.origin.terms;
		const arriving = panel.ends.target.terms;
		// Every departure mode is also an arrival one, so only the mode coming back
		// needs a fallback, for the three a departure cannot be: a flyby, a capture
		// ellipse, a transfer orbit.
		panel.ends.origin.apply({
			...arriving,
			mode: ORIGIN_MODES.includes(arriving.mode) ? arriving.mode : 'low-orbit'
		});
		panel.ends.target.apply(departing);
		onSwap();
	}
</script>

<!-- The active family's rows, and the one control that belongs to a family
     rather than to a trajectory. -->
{#snippet trajectories()}
	<RouteList
		state={panel}
		{family}
		nameOf={resolveBodyName}
		hazardsFor={(profile) => hazardsByProfile.get(profile) ?? NO_HAZARDS}
		hovered={hoveredProfile}
		onHover={(id) => (hoveredProfile = id)}
		{nextWindowJd}
		onUseWindow={(jd: number) => {
			panel.timeMode = 'depart';
			panel.pickedJd = jd;
		}}
	/>
{/snippet}

<!-- One endpoint box, rendered once for each end: the two differ in what they
     are, not in how they are described. -->
{#snippet endpointBox(role: TripRole)}
	{@const end = ends[role]}
	{@const terms = panel.ends[role]}
	{@const known = travel[role]}
	{@const room = facts[role]}
	<EndpointField
		{role}
		fullscreen={isMobile}
		bodyName={end.name}
		placeholder={role === 'origin' ? m.travel_choose_origin() : m.travel_choose_target()}
		isFeature={terms.atSite}
		mode={terms.mode}
		onModeChange={(mode: EndpointMode) => (terms.mode = mode)}
		choices={choices[role]}
		customAltKm={terms.altKm}
		customApoAltKm={terms.apoAltKm}
		minAltKm={known && room ? minCustomAltitudeKm(known, room) : 1}
		maxAltKm={known && room ? maxCustomAltitudeKm(known, room) : 0}
		onCustomAlt={(km: number) => (terms.altKm = km)}
		onCustomApoAlt={(km: number) => (terms.apoAltKm = km)}
		incDeg={terms.incDeg}
		onIncChange={(deg: number | null) => (terms.incDeg = deg)}
		hasPlane={!room?.noPole}
		onPreview={(shown) => showList(role, shown)}
		argPeriDeg={terms.argPeriDeg}
		onArgPeriChange={(deg: number | null) => (terms.argPeriDeg = deg)}
		priceKms={(choice: OrbitChoice) => priceEnd(role, choice)}
		open={openField === role}
		onOpenChange={(next: boolean) => setOpenField(role, next)}
		excludeIds={end.exclude}
		pads={end.pads}
		padId={end.padId}
		groundLine={groundLines[role]}
		onPadPick={end.onPadPick}
		onPick={(pick) => {
			end.onChange(pick);
			// A feature has already answered "how"; anything else moves on to it.
			if (pick.featureId !== null) openField = null;
		}}
	/>
{/snippet}

<div class="flex flex-col gap-5">
	{#if chosen}
		{@const pass = chosen.route.flybys?.[0] ?? null}
		<!-- The title above names the trajectory. This line gives the two ends, their
		     modes and the dates. The picker is not on the screen in this step. -->
		<div class="flex flex-col gap-0.5">
			{#if ends.origin.name && ends.target.name}
				<!-- Each end is one block: a line too long for the drawer breaks
				     between them rather than mid-name, and both ends named in full
				     beats one of them cut off. -->
				<p class="text-sm">
					<span class="inline-block"
						>{ends.origin.name}{#if modeLabels.origin}<span
								class="text-muted-foreground ms-1.5 text-xs">{modeLabels.origin}</span
							>{/if}</span
					>
					<span class="inline-block"
						><MoveRightIcon
							class="inline size-[1em] align-[-0.125em] rtl:rotate-180"
							aria-hidden="true"
						/>&nbsp;{ends.target.name}{#if modeLabels.target}<span
								class="text-muted-foreground ms-1.5 text-xs">{modeLabels.target}</span
							>{/if}{#if chosen.route.constantThrust}<span
								class="text-muted-foreground ms-1.5 text-xs tabular-nums"
								>{formatAcceleration(chosen.route.constantThrust)}</span
							>{:else if pass}<span class="text-muted-foreground ms-1.5 text-xs"
								>{m.travel_via({ body: resolveBodyName(pass.bodyId) })}</span
							>{/if}</span
					>
				</p>
			{/if}
			<p class="text-muted-foreground text-xs tabular-nums">
				{formatJulianDate(chosen.route.departJd)}
				<MoveRightIcon
					class="inline size-[1em] align-[-0.125em] rtl:rotate-180"
					aria-hidden="true"
				/>
				{formatTripDate(chosen.route.arriveJd, chosen.route.departJd)}
			</p>
		</div>

		{#if travel.origin && travel.target}
			<RouteDetail
				route={chosen.route}
				origin={travel.origin}
				target={travel.target}
				state={panel}
				nameOf={resolveBodyName}
				originName={ends.origin.name}
				hazards={selectedHazards}
			/>
		{/if}
	{:else}
		<!-- Every setup control is now a single row, so they take one even gap
		     between them rather than the wider one that separated blocks. -->
		<div class="flex flex-col gap-2.5">
			<!-- Three rows: origin, connector, destination. The swap sits beside all
	     three and spans them, so it reads as acting on the pair rather than on
	     the join between them, and stays centred however tall either box grows. -->
			<div class="grid grid-cols-[1fr_2rem] gap-x-2 gap-y-1.5">
				<div class="col-start-1 row-start-1 min-w-0">
					{@render endpointBox('origin')}
				</div>

				<div class="col-start-1 row-start-2">
					<!-- 18px puts the stub under the endpoint markers' centre: the boxes'
				     px-2.5 plus half their size-3.5 marker cell. -->
					<span class="bg-border ms-[18px] block h-2.5 w-px" aria-hidden="true"></span>
				</div>

				<div class="col-start-1 row-start-3 min-w-0">
					{@render endpointBox('target')}
				</div>

				<div class="col-start-2 row-span-3 row-start-1 flex items-center justify-end">
					<Button
						variant="outline"
						size="icon"
						onclick={swap}
						disabled={!anyEnd}
						class="text-muted-foreground"
						aria-label={m.travel_swap()}
					>
						<ArrowUpDownIcon />
					</Button>
				</div>
			</div>

			<!-- When and how it arrives are one line: two phrases with their menus,
		     rather than two banks of buttons. Both are terms of the trip that most
		     readers never change, so they state the answer and stay out of the way
		     of the trajectories.

		     The line always stands as tall as the date pill, which only two of the
		     three timing modes show — otherwise picking one of them would shunt
		     everything below it down by ten pixels.

		     It wraps rather than holding one line at any cost: on a narrow phone a
		     date and a braking mode together outrun the width, and a control shoved
		     off the end is gone rather than merely cramped. -->
			<div class="flex min-h-6.5 flex-wrap items-center gap-2">
				<TimingField
					mode={panel.timeMode}
					jd={panel.pickedJd ?? defaultPickedJd(panel.timeMode)}
					onModeChange={(mode: TimeMode) => {
						panel.timeMode = mode;
						// Seed the date on the way in, so the mode means something the moment
						// it is chosen rather than after a second click.
						if (mode !== 'now' && panel.pickedJd == null) panel.pickedJd = defaultPickedJd(mode);
					}}
					onDateChange={(jd: number) => (panel.pickedJd = jd)}
				/>
				{#if showAero}
					<!-- Trailing, muted, and second: braking answers the arrival, which is
				     the later half of the same sentence the timing starts. Pushed to the
				     end by its own margin rather than by a spacer, which would eat a
				     whole line to itself once the row wraps. -->
					<span class="ms-auto">
						<InlineMenu
							options={aeroChoices}
							value={aeroValue}
							onchange={(aero: AeroAssist) => (panel.aero = aero)}
							ariaLabel={m.travel_aero_assist()}
							align="end"
							muted
						/>
					</span>
				{/if}
			</div>

			<div class="flex flex-col gap-2.5">
				<!-- Above the craft, and beside it rather than inside it: what you are
			     taking is a fact about the trip that stands on its own before one is
			     chosen, and it is what narrows the catalogue down — so it is asked
			     first, and the list below it is already the list that can carry it. -->
				<ManifestField
					passengers={panel.passengers}
					payloadKg={panel.payloadKg}
					fit={panel.manifestFit}
					onPassengersChange={(value) => (panel.passengers = value)}
					onPayloadChange={(value) => (panel.payloadKg = value)}
				/>

				<VehicleField
					fullscreen={isMobile}
					vehicles={shownVehicles}
					loaded={panel.vehiclesReady}
					selected={panel.vehicle}
					route={pickerRoute}
					manifest={panel.manifest}
					passengers={panel.passengers}
					departureMode={panel.departureMode}
					onSelect={(id) => panel.selectVehicle(id)}
					open={openField === 'craft'}
					onOpenChange={(next: boolean) => {
						setOpenField('craft', next);
						// Nothing waits on this — the routes are already solved, and the list
						// fills in when it lands.
						if (next) void panel.loadVehicles();
					}}
				/>
			</div>

			{#if panel.status === 'blocked'}
				<!-- An end left blank is a prompt, not a failure — no alert icon on it. -->
				{#if panel.blocked === 'no-target'}
					<p class="text-muted-foreground text-xs">{m.travel_no_target()}</p>
				{:else if panel.blocked === 'no-origin'}
					<p class="text-muted-foreground text-xs">{m.travel_no_origin()}</p>
					<!-- Also a prompt rather than a failure: the two ends are the same place,
			     and moving either one is the whole fix. -->
				{:else if panel.blocked === 'same-place'}
					<p class="text-muted-foreground text-xs">{m.travel_same_place()}</p>
				{:else if panel.blocked === 'surface-hop'}
					<p class="text-muted-foreground text-xs">{m.travel_surface_hop()}</p>
					<!-- Not a gap in the data: the place is out of any flat-space price. -->
				{:else if panel.blocked === 'receding' || panel.blocked === 'beyond-horizon'}
					<p class="text-muted-foreground flex items-start gap-2 text-xs">
						<TriangleAlertIcon class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
						<span>
							{panel.blocked === 'receding' ? m.travel_receding() : m.travel_beyond_horizon()}
						</span>
					</p>
				{:else}
					<p class="text-muted-foreground flex items-start gap-2 text-xs">
						<CircleAlertIcon class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
						<span>
							{panel.blocked === 'unknown-primary'
								? m.travel_unknown_primary({ name: blockedName })
								: panel.blocked === 'unknown-size'
									? m.travel_unknown_size({ name: blockedName })
									: m.travel_unknown_orbit({ name: blockedName })}
						</span>
					</p>
				{/if}
				<!-- Counted against everything offered rather than against the search: a
		     constant-thrust arc needs no grid, so it can be the only answer there
		     is while the porkchop is still running. -->
			{:else if panel.status === 'solving' && panel.offered.length === 0}
				<p class="text-muted-foreground text-xs">{m.travel_solving()}</p>
			{:else if panel.status !== 'idle' && panel.offered.length === 0}
				<!-- On the offer list rather than on `status`: a route can be withdrawn
			     after a solve answered — a longer coast missing the deadline — and
			     the panel still has to say so rather than go blank. -->
				<!-- One line says why there is no route. The craft cannot fly between the
			     stars, every route arrives late, or the pair has no route. -->
				<p class="text-muted-foreground text-xs">
					{panel.interstellarRefusal
						? refusalText(panel.interstellarRefusal)
						: panel.missedDeadline
							? lateNote
							: interstellar
								? m.travel_no_interstellar_route()
								: m.travel_no_routes()}
				</p>
				<!-- A coast long enough to miss the deadline is what took the arc off the
			     list, so the control that did it has to outlive the list. -->
				{#if cruiseRecovers}<CruiseBox state={panel} />{/if}
			{:else if panel.offered.length > 0}
				<!-- Said above the list rather than instead of it: what is left when the
			     search found nothing in time is a hand-picked point or a craft's own
			     arc, and neither of them answers for the search. -->
				{#if panel.missedDeadline}
					<p class="text-muted-foreground text-xs">{lateNote}</p>
				{/if}
				<!-- The arc is gone, so its tab is too, and the control that took it has
			     nowhere left to live but over the list. -->
				{#if cruiseRecovers}<CruiseBox state={panel} />{/if}
				<!-- One family of trajectory is on offer often enough — a chemical craft
			     with no swing-by to be had — that a single tab would be a control
			     with nothing to choose. -->
				{#if tabs.length > 1}
					<RouteTabs {tabs} active={family} onSelect={(next) => (wantedFamily = next)}>
						{@render trajectories()}
					</RouteTabs>
				{:else}
					<div class="flex flex-col gap-2">{@render trajectories()}</div>
				{/if}
			{/if}
		</div>
	{/if}
</div>
