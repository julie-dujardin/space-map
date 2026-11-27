/**
 * The shape a route has in space, as opposed to what it costs (`Route`: legs,
 * Δv, dates). Rebuilds the geometry from the same deterministic inputs the
 * route was priced from, so re-solving reproduces the priced arc exactly
 * without carrying it across the worker boundary.
 *
 * Everything is in the transfer frame: km, ecliptic J2000, centred on
 * `centerId` — bar an end drawn planet-frame, which says so via its own
 * `anchorId` (see {@link TrajectoryFrame}).
 */

import { AU_KM } from '#lib/math/units.ts';
import { sphereOfInfluenceKm, type TravelBody } from './body';
import { CAPTURE_APOAPSIS_RADII, GM_SUN_KM3_S2, SEC_PER_DAY } from './constants';
import { solveFlyby } from './flyby';
import { sampleHeldDrive, samplePoweredFlight, type HeldDriveSample } from './held-drive';
import {
	coastShape,
	crossingElapsed,
	crossingStretches,
	endOffsetKm,
	starPlaceKm,
	heldLine,
	hyperbolaThrough,
	orbitStateAt,
	type CrossingStretch,
	type SystemEnd,
	type WellConic
} from './interstellar';
import { solveLambert, transferArc } from './lambert';
import { rebuildSpiral } from './low-thrust';
import {
	aeroPassRadiusKm,
	endArrivalOrbit,
	endDepartureOrbit,
	endOrbitNormal,
	parkingOrbit,
	turnNodeTrueAnomaly,
	parkingRadiusKm,
	type EndOrbit
} from './maneuvers';
import { namesArgPeri, passageNode, planeAboutNode } from './passage-node';
import { propagateState } from './propagate';
import { LEG_END, routeDurationDays, type Route, type RouteLeg, type RouteOptions } from './route';
import { elementsToState } from './state';
import { primaryEndOrbit, relativeState, solveRadialArc, type RadialArc } from './system-transfer';
import {
	add,
	angleAbout,
	cross,
	dot,
	norm,
	normalize,
	perpendicularTo,
	rotateAbout,
	scale,
	sub,
	type Vec3
} from './vec3';

/** A point on the trip worth marking: burns and encounters, not every leg —
 *  an ascent and its injection happen in the same place, so one marker does. */
export type PathStopKind = 'departure' | 'assist' | 'arrival';

export interface PathStop {
	kind: PathStopKind;
	jd: number;
	/** Position in the transfer frame, km. */
	r: Vec3;
	/** The body the stop happens at. */
	bodyId: string;
	/** Δv spent here, km/s — the legs of the ladder that fall at this point. */
	dvKms: number;
}

/**
 * How a stretch of the trip is flown. `cruise` coasts; `boost`/`brake` are the
 * halves of a held drive; `spiral` is a low-thrust crossing, with `spiral-out`/
 * `spiral-in` drawn as the body's own path since a spiral is thousands of
 * loops inside a dot at transfer scale.
 */
export type PathArcKind = 'cruise' | 'boost' | 'brake' | 'spiral' | 'spiral-out' | 'spiral-in';

export interface PathArc {
	kind: PathArcKind;
	/** Positions in the transfer frame, km, in flight order. */
	points: Vec3[];
	/**
	 * When each of `points` is passed, JD. Same length, increasing. Carried
	 * rather than inferred from the index: only a coasting arc is sampled evenly
	 * in time — a held drive is even along its line, a system transfer even in
	 * true anomaly.
	 */
	jds: number[];
	startJd: number;
	endJd: number;
	/** The place half way along, on a line whose samples crowd toward its ends.
	 *  The middle sample stands in for it on every other arc. */
	middle?: Vec3;
}

/**
 * Which frame the ends of a trip are drawn in — a choice that cannot be had
 * both ways. Between the sphere of influence and periapsis the craft is on two
 * curves at once: a hyperbola about the body, and a worldline about the Sun,
 * which differ by the body's own motion (three million km over a Mars
 * capture's day and a half — wider than its sphere of influence).
 *
 * - `interplanetary` measures from the crossing's own centre: the passage
 *   carries on from the crossing exactly, and the end orbit draws as the
 *   trochoid it really is rather than a closed ring.
 * - `planetary` measures each end from its own body, held still: the passage
 *   is the bare hyperbola and the orbit closes, but the crossing outside
 *   cannot follow and fades out before the two would visibly disagree.
 */
export type TrajectoryFrame = 'interplanetary' | 'planetary';

/**
 * An end of a trip, drawn round the body it happens at: the orbit the craft is
 * in there, and the passage between that orbit and the crossing. A launch or
 * landing carries the line on to the ground, since pricing routes both through
 * the parking orbit too. Only a flyby ends nowhere.
 */
export interface EndOrbitPath {
	at: 'departure' | 'arrival';
	bodyId: string;
	/**
	 * What `points` and `approach` are measured from — the path's own centre when
	 * `interplanetary`, this end's `bodyId` when `planetary`. Not a translation
	 * the renderer could apply itself: a planet-frame end holds still round
	 * wherever the body is *now*, where an interplanetary one sits frozen at the
	 * encounter.
	 */
	anchorId: string;
	/** The orbit, closed or trochoid by frame, km. */
	points: Vec3[];
	/**
	 * The escape or capture between the sphere of influence and the orbit's
	 * periapsis, in flight order and the same frame, sharing periapsis with the
	 * orbit so the two meet along one tangent. At a surface end it keeps going:
	 * the ground leg (coast to the deorbit point plus the half-ellipse to the
	 * site, or the reverse) is part of this line rather than its own ring. A held
	 * drive climbs out under thrust rather than along an asymptote, so its
	 * departure is flown instead of derived; its arrival is the ordinary conic
	 * the capture was priced against. Empty where there is no passage at all: a
	 * spiral is under thrust the whole way, an in-system transfer never escapes
	 * the primary's parking orbit, and at a star the hyperbola of a coast is the
	 * crossing itself.
	 */
	approach: Vec3[];
	/** When each of `approach` is passed, JD. Same length, increasing, but not
	 *  evenly spaced — the steps crowd at periapsis. */
	jds: number[];
	/**
	 * The stretch of the crossing this passage replaces, as a half-open range of
	 * sample indices into the arc that meets this body — the drawer keeps only
	 * `[trimFrom, trimTo)` and lets `approach` finish it, or the arc would run to
	 * the body's centre and cut through the orbit round it. The full range where
	 * there is nothing to replace.
	 */
	trimFrom: number;
	trimTo: number;
	/**
	 * The body's centre in the *transfer* frame, km — where the encounter
	 * happens, regardless of which frame the end is drawn in. Planet-frame, the
	 * drawn orbit no longer sits here; it's round the body wherever it is now.
	 */
	center: Vec3;
	/**
	 * The date the craft is at this end's periapsis, matching where `center`
	 * places the body. At a departure this is the route's own date (the
	 * injection burn); at an arrival it's solved, since the crossing was priced
	 * to the body's centre — a place the craft never goes — and real periapsis
	 * comes hours earlier.
	 */
	periJd: number;
	/** The orbit's widest radius, km — the orbit's own size, not the drawn
	 *  line's, so a trochoid smeared over millions of km still reads as the same
	 *  small orbit not worth drawing at system scale. */
	radiusKm: number;
	/** When the craft passes each of `points`, JD — the one revolution after it
	 *  settles into an arrival orbit, or before it leaves a departure one. What
	 *  lets a reader keep the craft on the orbit past the trip's own line.
	 *  Absent without a μ to date the revolution. */
	pointJds?: number[];
	/** When the craft is on the ground at this end — touchdown, or liftoff. Only
	 *  at a surface end, whose `approach` runs all the way to it. */
	surfaceJd?: number;
	/** The stretches of `approach` inside the rendered atmosphere — the ground
	 *  leg, and every dip an aero arrival flies below the shell — as half-open
	 *  index ranges in order, so they can be composited under the atmosphere's
	 *  glow instead of erased by it. */
	ground?: { from: number; to: number }[];
	/** The stretch of `approach` already flown in the end orbit's own shape,
	 *  waiting on the node the plane is turned at. It belongs to the orbit rather
	 *  than to the trip, and is drawn as one. */
	turn?: { from: number; to: number };
	/** When the plane is turned: the node that coast ends at, or sets out from at
	 *  a departure. Absent where no plane is turned. */
	turnJd?: number;
	/** When the burn at the other end of that coast is made — the insertion or
	 *  the raise at an arrival, the injection at a departure. The turn is a
	 *  manoeuvre of its own, hours from the burn it is charged with. */
	turnBurnJd?: number;
}

export interface TrajectoryPath {
	/** The body every position here is measured from, bar an end that says
	 *  otherwise with its own `anchorId`. */
	centerId: string;
	/** Which frame the ends are drawn in. The crossing is always the centre's. */
	frame: TrajectoryFrame;
	arcs: PathArc[];
	stops: PathStop[];
	/** The orbits at either end, where those ends are orbits. */
	endOrbits: EndOrbitPath[];
	/** Sphere-of-influence radius, km, per body the trip calls at. The scene
	 *  flips in-system by moon orbits, and this is its reach for a moonless end. */
	soiKm: Record<string, number>;
	/** Where the destination is at the moment the craft gets there — without it,
	 *  an arc ending nowhere near today's position reads as missing. */
	meeting: { bodyId: string; jd: number; r: Vec3 };
}

/** Somewhere on the drawn trajectory to look at. */
export interface PathViewpoint {
	/** Position, km, measured from `centerId` — the path's own centre unless a
	 *  planet-frame end anchors the spot to its body instead. */
	r: Vec3;
	/** Set when the spot is measured from somewhere other than the path's centre. */
	centerId?: string;
}

/**
 * Where to point the camera for the stretch of trip between `startJd` and
 * `endJd`. An instant (the two equal) lands on the stop or arc end it names; a
 * stretch lands mid-arc, the one place the whole of it is in view. Deliberately
 * not "where the craft is at a given moment" — samples aren't evenly timed
 * across arc kinds, and the camera wants a place on the line, not a claim
 * about the craft.
 */
export function pathViewpoint(
	path: TrajectoryPath,
	startJd: number,
	endJd: number
): PathViewpoint | null {
	if (path.arcs.length === 0) return null;

	// A stretch: the arc alongside it, or failing an exact match, the one its
	// middle falls inside. Spiral ends are skipped — framing a body's own orbit
	// would point the camera anywhere but at the body the craft is circling.
	if (endJd > startJd) {
		const middle = (startJd + endJd) / 2;
		const crossings = path.arcs.filter((a) => a.kind !== 'spiral-out' && a.kind !== 'spiral-in');
		const arc =
			crossings.find((a) => a.startJd <= startJd + 1e-6 && a.endJd >= endJd - 1e-6) ??
			crossings.find((a) => a.startJd <= middle && a.endJd >= middle);
		if (arc) return { r: arc.middle ?? arc.points[Math.floor(arc.points.length / 2)] };
		// Past the last arc there can still be trip: an aerobraking campaign is
		// flown on the arrival end's own line, after the crossing is over.
		const arrival = path.endOrbits.find((end) => end.at === 'arrival');
		if (arrival && arrival.jds.length > 0 && middle >= arrival.jds[0]) {
			let i = arrival.jds.length - 1;
			while (i > 0 && arrival.jds[i] > middle) i--;
			return { r: arrival.approach[i], centerId: arrival.anchorId };
		}
		return null;
	}

	// A surface end owns its instant: the nearby stop is the body's centre at the
	// *priced* date, which the live planet has since moved on from.
	const ground = path.endOrbits.find(
		(end) =>
			end.surfaceJd !== undefined &&
			Math.abs(end.surfaceJd - startJd) < 1e-6 &&
			end.approach.length > 0
	);
	if (ground) {
		return {
			r: ground.approach[ground.at === 'departure' ? 0 : ground.approach.length - 1],
			centerId: ground.anchorId
		};
	}

	// An instant: a stop names one exactly, and every stop is an arc end.
	const stop = path.stops.find((s) => Math.abs(s.jd - startJd) < 1e-6);
	const nearest = path.arcs.reduce((best, arc) =>
		Math.abs(arc.startJd - startJd) < Math.abs(best.startJd - startJd) ? arc : best
	);
	const r =
		stop?.r ??
		(Math.abs(nearest.startJd - startJd) <= Math.abs(nearest.endJd - startJd)
			? nearest.points[0]
			: nearest.points[nearest.points.length - 1]);
	return { r };
}

export interface PathOptions extends RouteOptions {
	/** The body every position is measured from — the Sun for an ordinary
	 *  transfer, the primary for a trip inside one system. */
	centerId: string;
	/** Bodies a swing-by route passes. Only the one named by the route's flyby is
	 *  read; without it the second arc cannot be rebuilt. */
	vias?: readonly TravelBody[];
	/** Points per arc. The default draws a smooth ellipse at any zoom the map
	 *  reaches; a caller sampling for something other than a line may want fewer. */
	samples?: number;
	/** Which frame to draw the ends in. Defaults to `interplanetary`, which is the
	 *  frame the crossing itself is in and the only one that joins onto it. */
	frame?: TrajectoryFrame;
	/** Where `centerId` is on a route between two systems, km, in the frame of
	 *  the stars. The solar-system barycentre when absent. */
	centerKm?: Vec3;
	/** The two ends of a route between two systems, as the route was priced. Such
	 *  a route has no geometry without them. */
	systems?: { origin: SystemEnd; target: SystemEnd };
	/**
	 * Where the Sun is from the solar-system barycentre at a date, km. The kernel
	 * keeps the Sun at the barycentre, and the map does not. Read once for each
	 * solar end of a route between two systems, at the date of that end. Null or
	 * absent means no offset: past its ephemeris the map places no solar body.
	 */
	sunOffsetKm?: (jd: number) => Vec3 | null;
	/**
	 * Where a surface end touches its body: the site's position from the body's
	 * centre, km, in the transfer frame's axes, at a given date. A function of
	 * time because the body spins under the trip — read at the touchdown/liftoff
	 * the geometry works out, not the priced date — which keeps rotation models
	 * out of the kernel; the caller owns them. Without one, a landing still
	 * reaches the ground (opposite periapsis in its own plane), just unaimed.
	 */
	surfaceSites?: {
		departure?: (jd: number) => Vec3 | null;
		arrival?: (jd: number) => Vec3 | null;
	};
}

const DEFAULT_SAMPLES = 180;

/** Δv charged at one end of the trip, km/s — what the dot drawn there is worth. */
function dvAt(route: Route, end: 'departure' | 'arrival'): number {
	return route.legs.reduce((sum, leg) => (LEG_END[leg.kind] === end ? sum + leg.dvKms : sum), 0);
}

/**
 * Sample the conic through `r`/`v` over `days`. Endpoints are placed exactly
 * rather than propagated to — they're where the route was solved against, and
 * a propagator that drifts a few km over a year shouldn't move the marker off
 * the planet.
 */
function sampleConic(
	r: Vec3,
	v: Vec3,
	days: number,
	mu: number,
	samples: number,
	endpoint: Vec3
): Vec3[] | null {
	const points: Vec3[] = [r];
	const totalSec = days * SEC_PER_DAY;
	for (let i = 1; i < samples - 1; i++) {
		const point = propagateState(r, v, (totalSec * i) / (samples - 1), mu);
		// A propagation that will not settle mid-arc leaves a gap no line can be
		// drawn across honestly, so the whole arc goes rather than part of it.
		if (!point) return null;
		points.push(point);
	}
	points.push(endpoint);
	return points;
}

/** `count` dates spread evenly over `days` from `startJd`. */
function evenJds(startJd: number, days: number, count: number): number[] {
	const jds: number[] = [];
	for (let i = 0; i < count; i++) jds.push(startJd + (days * i) / (count - 1));
	return jds;
}

/** The coast from `r`/`v` to `endpoint`, sampled as an arc. */
function conicArc(
	r: Vec3,
	v: Vec3,
	endpoint: Vec3,
	startJd: number,
	days: number,
	mu: number,
	samples: number
): PathArc | null {
	const points = sampleConic(r, v, days, mu, samples, endpoint);
	if (!points) return null;
	// `sampleConic` propagates in equal time steps, so the dates are even too.
	return {
		kind: 'cruise',
		points,
		jds: evenJds(startJd, days, points.length),
		startJd,
		endJd: startJd + days
	};
}

/** The Lambert arc between two bodies, sampled. */
function lambertArc(
	from: { r: Vec3; v: Vec3 },
	to: { r: Vec3; v: Vec3 },
	startJd: number,
	days: number,
	mu: number,
	samples: number
): PathArc | null {
	const arc = transferArc(from, to, days * SEC_PER_DAY, mu);
	if (!arc) return null;
	return conicArc(from.r, arc.v1, to.r, startJd, days, mu, samples);
}

/** The stretch of `arc` from sample `from` up to `to`, half-open. */
function trimmedArc(arc: PathArc, from: number, to: number): PathArc {
	const points = arc.points.slice(from, to);
	const jds = arc.jds.slice(from, to);
	return { ...arc, points, jds, startJd: jds[0], endJd: jds[jds.length - 1] };
}

/** A trajectory before the orbits at its ends are hung off it — what each of the
 *  builders below answers with. */
type PathGeometry = Omit<TrajectoryPath, 'endOrbits' | 'frame' | 'soiKm'>;

/**
 * Rebuild the geometry of `route`. Null when the arc can't be reproduced — a
 * swing-by whose via body wasn't supplied, a route between two systems without
 * its ends, or a solve that no longer converges — since a straight line between
 * the ends wouldn't be the route.
 */
export function buildTrajectoryPath(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	options: PathOptions
): TrajectoryPath | null {
	const frame = options.frame ?? 'interplanetary';
	if (route.interstellar) {
		const crossing = crossingBetweenSystems(departure, target, route, options);
		return crossing && withEnds(crossing.path, frame, crossing.endOrbits, crossing.soiKm);
	}
	const path = buildCrossing(departure, target, route, options);
	if (!path) return null;
	const endOrbits = endOrbitPaths(departure, target, route, options, path);
	const soiKm: Record<string, number> = {};
	for (const body of [departure, target, ...(options.vias ?? [])]) {
		const soi = sphereOfInfluenceKm(
			body,
			options.centralMu ?? GM_SUN_KM3_S2,
			Math.abs(body.elements.a) * AU_KM
		);
		if (Number.isFinite(soi)) soiKm[body.id] = soi;
	}
	return withEnds(path, frame, endOrbits, soiKm);
}

/** A trajectory with the orbits at its ends hung off it. An arrival passage
 *  re-dates the encounter, so the meeting follows it or it would mark a spot the
 *  body has already left. Stops stay priced: they are where the arcs end, which
 *  is where the scrubbed craft ends up. */
function withEnds(
	path: PathGeometry,
	frame: TrajectoryFrame,
	endOrbits: EndOrbitPath[],
	soiKm: Record<string, number>
): TrajectoryPath {
	const arrival = endOrbits.find((end) => end.at === 'arrival' && end.approach.length > 0);
	if (!arrival) return { ...path, frame, endOrbits, soiKm };
	return {
		...path,
		frame,
		meeting: { ...path.meeting, jd: arrival.periJd, r: arrival.center },
		endOrbits,
		soiKm
	};
}

function buildCrossing(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	options: PathOptions
): PathGeometry | null {
	const {
		centerId,
		centralMu = GM_SUN_KM3_S2,
		systemPrimary,
		orbitChange,
		vias = [],
		samples = DEFAULT_SAMPLES
	} = options;

	if (orbitChange) return orbitChangePath(departure, route, centerId, samples);
	if (route.lowThrust) {
		// A spiral inside one system is thousands of revolutions deep, which is a
		// shape rather than a line: there is nothing to draw between the two ends
		// that would not be a lie about how many times round it went.
		if (systemPrimary) return null;
		return spiralPath(departure, target, route, centerId, centralMu);
	}
	if (systemPrimary) {
		return systemPath(departure, target, route, centerId, systemPrimary, samples);
	}
	if (route.constantThrust != null) {
		return heldDrivePath(departure, target, route, centerId, centralMu, samples);
	}

	const from = elementsToState(departure.elements, route.departJd);
	const to = elementsToState(target.elements, route.arriveJd);
	if (!from || !to) return null;

	const departureStop: PathStop = {
		kind: 'departure',
		jd: route.departJd,
		r: from.r,
		bodyId: departure.id,
		dvKms: dvAt(route, 'departure')
	};
	const arrivalStop: PathStop = {
		kind: 'arrival',
		jd: route.arriveJd,
		r: to.r,
		bodyId: target.id,
		dvKms: dvAt(route, 'arrival')
	};
	const meeting = { bodyId: target.id, jd: route.arriveJd, r: to.r };

	const flyby = route.flybys?.[0];
	if (flyby) {
		const via = vias.find((body) => body.id === flyby.bodyId);
		if (!via) return null;
		const mid = elementsToState(via.elements, flyby.jd);
		if (!mid) return null;

		const tof1 = flyby.jd - route.departJd;
		const tof2 = route.arriveJd - flyby.jd;
		const normal = cross(from.r, from.v);
		const out = solveLambert(from.r, mid.r, tof1 * SEC_PER_DAY, centralMu, normal);
		const back = solveLambert(mid.r, to.r, tof2 * SEC_PER_DAY, centralMu, normal);
		if (!out || !back) return null;
		const first = conicArc(from.r, out.v1, mid.r, route.departJd, tof1, centralMu, samples);
		const second = conicArc(mid.r, back.v1, to.r, flyby.jd, tof2, centralMu, samples);
		if (!first || !second) return null;

		// The two arcs were solved to the body's centre, a place the craft never
		// goes — really it flies the priced hyperbola. Replaces the corner where
		// that can be rebuilt; otherwise (a pass at the sphere's edge, really a
		// burn) the corner is the truer picture.
		const passage = assistPassage({
			via,
			mid,
			vIn: out.v2,
			vOut: back.v1,
			first,
			second,
			flybyJd: flyby.jd,
			centralMu
		});
		const arcs = passage
			? [
					trimmedArc(first, 0, passage.cutIn + 1),
					{
						kind: 'cruise' as const,
						points: passage.points,
						jds: passage.jds,
						startJd: passage.jds[0],
						endJd: passage.jds[passage.jds.length - 1]
					},
					trimmedArc(second, passage.cutOut, second.points.length)
				]
			: [first, second];

		return {
			centerId,
			arcs,
			stops: [
				departureStop,
				{
					kind: 'assist',
					jd: flyby.jd,
					// The burn is made at periapsis, so that is where the dot belongs —
					// the centre is only where the pricing had to put it.
					r: passage?.peri ?? mid.r,
					bodyId: via.id,
					dvKms: flyby.dvKms
				},
				arrivalStop
			],
			meeting
		};
	}

	const arc = lambertArc(from, to, route.departJd, route.tofDays, centralMu, samples);
	if (!arc) return null;
	return { centerId, arcs: [arc], stops: [departureStop, arrivalStop], meeting };
}

/** Points round an end orbit. Enough that the ring is a curve at the zoom it
 *  starts being drawn at, which is a body filling a good part of the screen. */
const RING_SAMPLES = 96;

/** Samples along the coast from a passage to the node it turns plane at. */
const TURN_SAMPLES = 48;
/** Points along a passage. Spread evenly in true anomaly, so they crowd where
 *  the path is bending and thin out where it is already its own asymptote. */
const PASSAGE_SAMPLES = 160;
/** How far out a passage is drawn when the sphere of influence cannot be worked
 *  out, and the most it is ever drawn to. Earth's own sphere is 140 parking
 *  radii, so this only ever catches the bodies whose orbit is not known. */
const PASSAGE_MAX_RADII = 200;

/**
 * The orbits at the ends of a trip, and the passages joining them to the
 * crossing. Both sit where the body is at that end's periapsis date — the
 * route's own date at a departure, solved by the passage at an arrival (which
 * knows where the crossing really left off).
 *
 * Patched conics, drawn as flown: the two radii and excess speed are fixed by
 * pricing; the plane is free, taken as near the arc's own plane as an
 * asymptote allows so the passage reads as that line continuing. Where there
 * is a passage it also fixes the orbit's low point, since the insertion burn
 * happens there and the two curves should meet along the same tangent.
 */
function endOrbitPaths(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	options: PathOptions,
	path: PathGeometry
): EndOrbitPath[] {
	const centers = endCenters(departure, target, route, options);
	const first = path.arcs[0];
	const last = path.arcs[path.arcs.length - 1];
	if (!centers || !first || !last) return [];

	const { centralMu = GM_SUN_KM3_S2, systemPrimary } = options;
	// What each end body's sphere of influence is measured against: the primary
	// inside one system, the Sun elsewhere.
	const primaryMu =
		options.orbitChange || systemPrimary
			? (systemPrimary === 'target' ? target : departure).mu
			: centralMu;
	const approaches = endApproaches(departure, target, route, options, path);

	// A trip that stays at one body never leaves an orbit, it joins another, and
	// nothing else places those rings — there is no passage at either end to read
	// them off. The arc sets out from one apsis of its own orbit and meets the
	// other at the apsis on the side it climbs to, unless it turns between two
	// planes on the way, which can only be done where the planes cross.
	const change = route.orbitChange;
	const joins = change
		? {
				from: (change.climb ? 'periapsis' : 'apoapsis') as JoinPoint,
				to: (change.turnDeg > 0 ? 'node' : change.climb ? 'apoapsis' : 'periapsis') as JoinPoint
			}
		: systemJoin(departure, target, route, systemPrimary);
	return orbitsAtEnds(departure, target, route, options, path.centerId, {
		from: {
			center: centers.from,
			arc: first,
			approach: approaches.from,
			primaryMu,
			join: joins?.from
		},
		to: { center: centers.to, arc: last, approach: approaches.to, primaryMu, join: joins?.to }
	});
}

/** Where a same-system arc joins an ellipse at the primary: its low point, which
 *  the arc starts from. Any point of a circle does. */
function systemJoin(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	systemPrimary: 'departure' | 'target' | undefined
): { from?: JoinPoint; to?: JoinPoint } | undefined {
	if (!systemPrimary) return undefined;
	const outbound = systemPrimary === 'departure';
	const orbit = primaryEndOrbit(outbound ? departure : target, outbound, route);
	if (!(orbit.rApoKm > orbit.rPeriKm)) return undefined;
	return outbound ? { from: 'periapsis' } : { to: 'periapsis' };
}

/** What an end is measured against, on top of what the route says of it. */
interface EndSetting {
	/** Where the body is on the route's date, measured as `arc` is. */
	center: Vec3;
	/** The stretch of crossing that meets this end. */
	arc: PathArc;
	approach?: EndApproach;
	/** μ of what the body goes round. Its sphere of influence is measured against this. */
	primaryMu: number;
	/** Where the arc joins this end's orbit. Set only for a trip that stays at one
	 *  body, which has no passage to read the ring off: the shared point is the
	 *  whole of what places it. A node where the trip turns between two planes,
	 *  and an apsis where it stays in one. */
	join?: JoinPoint;
	/** What takes a point from the frame of `center` to the path's, km. An end of
	 *  a crossing between two systems is measured from its own star. */
	shiftKm?: Vec3;
	/** True at a star: it has no ground, and it holds only an orbit the route names. */
	star?: boolean;
	/** The plane and the low point of a ring that no passage places. */
	plane?: { normal: Vec3; periapsis: Vec3 };
	/** True where the crossing stops at the orbit and not at the body's centre. */
	trimAtOrbit?: boolean;
}

/** The orbits that the two ends ask for, and the passages to them. A launch or a
 *  landing is priced through the parking orbit, so a surface end takes that orbit
 *  and carries the line on to the ground. */
function orbitsAtEnds(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	options: PathOptions,
	centerId: string,
	ends: { from: EndSetting; to: EndSetting }
): EndOrbitPath[] {
	const { frame = 'interplanetary' } = options;
	const orbits: EndOrbitPath[] = [];
	const sites = options.surfaceSites ?? {};
	const from = orbitLeft(departure, route, ends.from.star);
	if (from) {
		orbits.push(
			endOrbitPath({
				...ends.from,
				...from,
				at: 'departure',
				body: departure,
				periJd: route.departJd,
				frame,
				centerId,
				surface: from.ground ? { siteAt: sites.departure } : undefined
			})
		);
	}
	const to = orbitReached(target, route, ends.to.star);
	if (to) {
		orbits.push(
			endOrbitPath({
				...ends.to,
				...to,
				at: 'arrival',
				body: target,
				periJd: route.arriveJd,
				frame,
				centerId,
				surface: to.ground ? { siteAt: sites.arrival } : undefined,
				aero: arrivalAero(target, route)
			})
		);
	}
	return orbits;
}

/** The orbit a trip leaves, and whether the line carries on to the ground. Null
 *  where neither is true. */
function orbitLeft(
	body: TravelBody,
	route: Route,
	star = false
): { orbit: EndOrbit; ground: boolean } | null {
	const ground = route.departureMode === 'surface' && !star;
	const orbit =
		star && !route.departureOrbit
			? null
			: endDepartureOrbit(body, route.departureMode, route.departureOrbit);
	return orbit || ground ? { orbit: orbit ?? parkingOrbit(body), ground } : null;
}

/** The orbit a trip reaches, and whether the line carries on to the ground. Null
 *  where neither is true. */
function orbitReached(
	body: TravelBody,
	route: Route,
	star = false
): { orbit: EndOrbit; ground: boolean } | null {
	const ground = route.arrivalMode === 'landing' && !star;
	const orbit =
		star && !route.targetOrbit ? null : endArrivalOrbit(body, route.arrivalMode, route.targetOrbit);
	return orbit || ground ? { orbit: orbit ?? parkingOrbit(body), ground } : null;
}

/**
 * How the craft meets each end body, re-solved rather than carried, like the
 * arcs themselves. The body comes as a function of time, not a frozen state,
 * because the passage needs it twice: {@link soiCrossingJd} chases it to find
 * where the crossing really enters the sphere of influence, and
 * {@link hyperbolicPassage} carries its true displacement so the drawn line is
 * the patched-conic worldline, not a straight-line stand-in.
 *
 * Absent wherever there's no passage to draw: a spiral crosses under thrust
 * the whole way, and inside one system the transfer ellipse already leaves its
 * end orbit at periapsis, tangent to the arc with nothing in between.
 */
interface EndApproach {
	/** Excess velocity, km/s: the craft's own less the body's. Zero at an end
	 *  climbed out of under thrust, which has no asymptote to fall along. */
	vInf: Vec3;
	/** The body's position at `jd` in the transfer frame, km. */
	bodyAt: (jd: number) => Vec3 | null;
	/** Where the crossing puts the craft at a date, km — chased to find where it
	 *  really crosses the sphere of influence. A conic for a coasting route; a
	 *  held drive is under thrust, so it reads its own flown samples instead. */
	craftAt: (jd: number) => Vec3 | null;
	/** This end's priced date, where that chase starts. */
	jd: number;
	/** Set where the craft leaves under thrust rather than on a conic: the
	 *  drive's inertial direction and what it holds, km/s². `fromRest` says that
	 *  the crossing it joins starts at rest and leaves out the body's motion. */
	drive?: { dir: Vec3; accelKmS2: number; fromRest?: boolean };
}

/** Where the crossing conic puts the craft, for the ends flown on one. */
function conicCraftAt(
	craft: { r: Vec3; v: Vec3; jd: number },
	mu: number
): (jd: number) => Vec3 | null {
	return (jd) => propagateState(craft.r, craft.v, (jd - craft.jd) * SEC_PER_DAY, mu);
}

function endApproaches(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	options: PathOptions,
	path: PathGeometry
): { from?: EndApproach; to?: EndApproach } {
	const { centralMu = GM_SUN_KM3_S2, systemPrimary, vias = [] } = options;
	if (route.lowThrust) return {};
	if (route.constantThrust != null) {
		return heldDriveApproaches(departure, target, route, options, path);
	}
	// A trip that stays at one body crosses no sphere of influence, so neither
	// end is approached from outside one.
	if (options.orbitChange) return {};

	if (systemPrimary) {
		// Only the way out: coming home, pricing uses the *outward* leg's excess
		// speed at the satellite, not the drawn arc's own — and this module never
		// draws a shape it isn't pricing.
		if (systemPrimary !== 'departure') return {};
		const state = relativeState(target, departure, route.arriveJd);
		if (!state) return {};
		const arc = solveRadialArc(
			departure.mu,
			primaryEndOrbit(departure, true, route).rPeriKm,
			norm(state.r),
			route.tofDays
		);
		const normal = cross(state.r, state.v);
		if (!arc || !(norm(normal) > 0)) return {};
		// The arc's velocity at the satellite, rebuilt from the two components it
		// was solved in: climbing, and going round.
		const outward = normalize(state.r);
		const along = normalize(cross(normal, outward));
		const vArc = add(scale(outward, arc.vFarRadialKms), scale(along, arc.vFarTangentialKms));
		return {
			to: {
				vInf: sub(vArc, state.v),
				bodyAt: (jd) => relativeState(target, departure, jd)?.r ?? null,
				craftAt: conicCraftAt({ r: state.r, v: vArc, jd: route.arriveJd }, departure.mu),
				jd: route.arriveJd
			}
		};
	}

	const from = elementsToState(departure.elements, route.departJd);
	const to = elementsToState(target.elements, route.arriveJd);
	if (!from || !to) return {};
	const departureAt = (jd: number) => elementsToState(departure.elements, jd)?.r ?? null;
	const targetAt = (jd: number) => elementsToState(target.elements, jd)?.r ?? null;

	const flyby = route.flybys?.[0];
	if (flyby) {
		const via = vias.find((body) => body.id === flyby.bodyId);
		const mid = via ? elementsToState(via.elements, flyby.jd) : null;
		if (!mid) return {};
		const normal = cross(from.r, from.v);
		const out = solveLambert(
			from.r,
			mid.r,
			(flyby.jd - route.departJd) * SEC_PER_DAY,
			centralMu,
			normal
		);
		const back = solveLambert(
			mid.r,
			to.r,
			(route.arriveJd - flyby.jd) * SEC_PER_DAY,
			centralMu,
			normal
		);
		if (!out || !back) return {};
		return {
			from: {
				vInf: sub(out.v1, from.v),
				bodyAt: departureAt,
				craftAt: conicCraftAt({ r: from.r, v: out.v1, jd: route.departJd }, centralMu),
				jd: route.departJd
			},
			to: {
				vInf: sub(back.v2, to.v),
				bodyAt: targetAt,
				craftAt: conicCraftAt({ r: to.r, v: back.v2, jd: route.arriveJd }, centralMu),
				jd: route.arriveJd
			}
		};
	}

	const arc = transferArc(from, to, route.tofDays * SEC_PER_DAY, centralMu);
	if (!arc) return {};
	return {
		from: {
			vInf: sub(arc.v1, from.v),
			bodyAt: departureAt,
			craftAt: conicCraftAt({ r: from.r, v: arc.v1, jd: route.departJd }, centralMu),
			jd: route.departJd
		},
		to: {
			vInf: sub(arc.v2, to.v),
			bodyAt: targetAt,
			craftAt: conicCraftAt({ r: to.r, v: arc.v2, jd: route.arriveJd }, centralMu),
			jd: route.arriveJd
		}
	};
}

/** Where the drawn crossing puts the craft at `jd`, read between the samples it
 *  was flown at. What stands in for a conic where there isn't one: a held drive
 *  is under thrust, so nothing closed-form follows it. */
function arcCraftAt(arcs: readonly PathArc[]): (jd: number) => Vec3 | null {
	const jds: number[] = [];
	const points: Vec3[] = [];
	for (const arc of arcs) {
		for (let i = 0; i < arc.jds.length; i++) {
			// Neighbouring stretches share the state they meet at.
			if (jds.length > 0 && arc.jds[i] <= jds[jds.length - 1]) continue;
			jds.push(arc.jds[i]);
			points.push(arc.points[i]);
		}
	}
	return (jd) => {
		if (jds.length < 2 || jd < jds[0] || jd > jds[jds.length - 1]) return null;
		let hi = 1;
		while (hi < jds.length - 1 && jds[hi] < jd) hi++;
		const span = jds[hi] - jds[hi - 1];
		const along = span > 0 ? (jd - jds[hi - 1]) / span : 0;
		return add(points[hi - 1], scale(sub(points[hi], points[hi - 1]), along));
	};
}

/**
 * How a held drive meets each end. The two are not the same shape because the
 * pricing is not: the ship climbs out of the first well under thrust at no
 * excess speed at all, and falls into the second carrying whatever the crossing
 * left it with, paying an ordinary capture for it. So the departure is flown
 * and the arrival is the conic that capture was priced against.
 *
 * The arrival's excess speed is the route's own; only its *direction* is read
 * off the crossing, from the last step it takes against the body's motion over
 * the same moment.
 */
function heldDriveApproaches(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	options: PathOptions,
	path: PathGeometry
): { from?: EndApproach; to?: EndApproach } {
	const { systemPrimary } = options;
	const last = path.arcs[path.arcs.length - 1];
	if (route.constantThrust == null || !last || last.points.length < 2) return {};
	// Inside one system the crossing already runs between the primary's parking
	// orbit and the satellite, so only the satellite is met from outside a
	// sphere of influence — and coming home it is left rather than met.
	if (systemPrimary === 'target') return {};
	const inSystem = systemPrimary === 'departure';
	const targetAt = inSystem
		? (jd: number) => relativeState(target, departure, jd)?.r ?? null
		: (jd: number) => elementsToState(target.elements, jd)?.r ?? null;
	const craftAt = arcCraftAt(path.arcs);

	const from: EndApproach | undefined =
		inSystem || !route.thrustDir
			? undefined
			: heldLeaving(
					route,
					[route.thrustDir[0], route.thrustDir[1], route.thrustDir[2]],
					(jd) => elementsToState(departure.elements, jd)?.r ?? null,
					craftAt
				);
	return { from, to: heldMeeting(route, last, targetAt, craftAt) };
}

/** How a held drive leaves: flown out along `dir`, with no excess speed. */
function heldLeaving(
	route: Route,
	dir: Vec3,
	bodyAt: EndApproach['bodyAt'],
	craftAt: EndApproach['craftAt'],
	fromRest?: boolean
): EndApproach {
	return {
		vInf: [0, 0, 0],
		bodyAt,
		craftAt,
		jd: route.departJd,
		drive: { dir, accelKmS2: route.constantThrust! / 1000, fromRest }
	};
}

/** How a held drive meets its target, read off `last`, the stretch that reaches
 *  it. Undefined where it brakes to a stop, or where the step has no direction. */
function heldMeeting(
	route: Route,
	last: PathArc,
	bodyAt: EndApproach['bodyAt'],
	craftAt: EndApproach['craftAt']
): EndApproach | undefined {
	const count = last.points.length;
	const before = bodyAt(last.jds[count - 2]);
	const after = bodyAt(last.jds[count - 1]);
	if (!before || !after) return undefined;
	const step = sub(sub(last.points[count - 1], last.points[count - 2]), sub(after, before));
	if (!(norm(step) > 0) || !(route.vInfArrKms > 0)) return undefined;
	return {
		vInf: scale(normalize(step), route.vInfArrKms),
		bodyAt,
		craftAt,
		jd: route.arriveJd
	};
}

/** Where each end's body is, in the transfer frame, on the date the trip is
 *  there. Null when either cannot be placed, which is when nothing is drawn. */
function endCenters(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	options: PathOptions
): { from: Vec3; to: Vec3 } | null {
	const { systemPrimary } = options;
	// Both ends are the body the frame is centred on, so both are the origin.
	if (options.orbitChange) return { from: [0, 0, 0], to: [0, 0, 0] };
	// Inside one system the primary *is* the frame, so it sits at the origin and
	// only the satellite has to be placed.
	if (systemPrimary) {
		const outbound = systemPrimary === 'departure';
		const primary = outbound ? departure : target;
		const satellite = outbound ? target : departure;
		const state = relativeState(satellite, primary, outbound ? route.arriveJd : route.departJd);
		if (!state) return null;
		const center: Vec3 = [0, 0, 0];
		return outbound ? { from: center, to: state.r } : { from: state.r, to: center };
	}
	const from = elementsToState(departure.elements, route.departJd);
	const to = elementsToState(target.elements, route.arriveJd);
	if (!from || !to) return null;
	return { from: from.r, to: to.r };
}

/**
 * One end of a trip: the orbit, and the passage down to it where there is one.
 * Plane and direction of travel come from the two samples of the crossing
 * nearest this body, in flight order — without an approach, that's all there
 * is, and the orbit's low point is put on the side the craft comes from.
 *
 * `arc` is the stretch of crossing meeting this body; `periJd` is the route's
 * date for this end, which the passage may re-date, and the crossing's last
 * step is cut against whichever date stands.
 */
function endOrbitPath(
	end: EndSetting & {
		at: 'departure' | 'arrival';
		body: TravelBody;
		orbit: EndOrbit;
		periJd: number;
		frame: TrajectoryFrame;
		centerId: string;
		/** Present when this end is the ground rather than the orbit — the trip still
		 *  passes through the orbit, and the drawn line carries on to the site. */
		surface?: { siteAt?: (jd: number) => Vec3 | null };
		/** How the atmosphere takes part in an aero-assisted arrival. */
		aero?: AeroArrival;
	}
): EndOrbitPath {
	const { at, body, center, orbit, arc, periJd, approach, primaryMu, frame, centerId, surface } =
		end;
	const { shiftKm, plane, trimAtOrbit } = end;
	// The atmosphere's part of the arrival hangs off the pass, so with no
	// passage to place it on the end draws as if unassisted.
	const aero = at === 'arrival' && approach ? end.aero : undefined;
	const outward = at === 'departure';
	const count = arc.points.length;
	// A satellite in a heliocentric plan flies on borrowed elements, so the
	// priced centre is its ancestor's position, nowhere near the body itself.
	// Drawn off the live body instead, planet-frame style — the passage still
	// holds wherever the body actually is.
	const anchored = frame === 'planetary' || body.borrowedElements === true;
	// The two samples this end meets the body at, in flight order.
	const a = outward ? arc.points[0] : arc.points[count - 2];
	const b = outward ? arc.points[1] : arc.points[count - 1];
	// The ecliptic's own normal for an arc with no plane to read — two samples on
	// top of each other, or a radial arc seen exactly edge on.
	const crossed = cross(a, b);
	const arcNormal = norm(crossed) > 0 ? normalize(crossed) : ([0, 0, 1] as Vec3);

	// Where the arc meets this end's orbit, as a direction from the body. The one
	// thing the two shapes share, so it is what an end with no passage is placed
	// by — and a plane holding it leans away from the arc about that very line,
	// which is what a plane change at a node is.
	const joinDir = end.join
		? normalize(sub(outward ? arc.points[0] : arc.points[count - 1], center))
		: undefined;

	// An aerocaptured arrival never burns at the orbit's periapsis: the pass
	// itself is the insertion, flown at the entry interface.
	const rPassKm = aero?.mode === 'aerocapture' ? aero.rEntryKm : orbit.rPeriKm;

	// An orbit that says where its low point sits has spent the freedom the two
	// planes would otherwise share, so both are solved together: the node they
	// must meet on decides the passage's plane and the orbit's at once. This is
	// the same solve the price was taken from, so what is drawn is what was paid
	// for. Null where no node line reaches the phase the angle asks for, which
	// leaves the end drawn as free as it is priced.
	const pinned =
		approach && namesArgPeri(orbit)
			? passageNode({ body, orbit, vInf: approach.vInf, rPeriKm: rPassKm, outward })
			: null;

	// The plane the end orbit is really flown in, where it names one — a
	// stationary orbit hangs over the equator whatever direction the trip came
	// from. Undefined leaves the passage free to pick its own plane and the ring
	// to keep it, which is every end that names none.
	const orbitPlane =
		pinned?.orbitNormal ??
		(orbit.incDeg !== undefined && body.poleEcliptic
			? endOrbitNormal(orbit, body.poleEcliptic, approach?.vInf ?? joinDir, arcNormal)
			: undefined);
	const passageOf = (planeHint?: Vec3) => {
		if (!approach) return null;
		// An end left under thrust has no asymptote to fall along, so it is flown
		// out rather than derived.
		const drive = approach.drive;
		return drive && outward
			? poweredEscape({
					body,
					approach,
					drive,
					rPeriKm: rPassKm,
					arcNormal,
					primaryMu,
					arc,
					endJd: periJd,
					frame,
					planeHint
				})
			: hyperbolicPassage({
					body,
					approach,
					rPeriKm: rPassKm,
					arcNormal,
					at,
					primaryMu,
					center,
					arc,
					endJd: periJd,
					frame,
					planeHint,
					plane: pinned?.normal
				});
	};
	// The node is a direction the passage's plane has to contain, which is exactly
	// what a hint is for.
	let passage = passageOf(pinned?.node);
	// A landing is aimed somewhere, so the plane's free choice is spent holding
	// the site rather than the crossing's own plane. Read at a rough touchdown;
	// the ground leg re-reads it exactly and works off-plane residue out along
	// the descent.
	if (surface?.siteAt && passage) {
		const halfDays =
			(Math.PI * Math.sqrt(((rPassKm + body.radiusKm) / 2) ** 3 / body.mu)) / SEC_PER_DAY;
		const roughDays = halfDays + (aero?.campaignDays ?? 0);
		const site = surface.siteAt(passage.periJd + (outward ? -roughDays : roughDays));
		if (site && norm(site) > 0) passage = passageOf(normalize(site)) ?? passage;
	}
	const normal = passage?.normal ?? plane?.normal ?? arcNormal;
	const periapsis = passage?.periapsis ?? plane?.periapsis ?? approachSide(arcNormal, a, b);
	// A passage re-dates its end, and the encounter is where the body then is;
	// without one the priced date stands.
	const ringCenter = passage?.center ?? center;
	const pathCenter = shiftKm ? add(ringCenter, shiftKm) : ringCenter;
	const endPeriJd = passage?.periJd ?? periJd;

	// An anchored end measures everything straight off its body; otherwise it all
	// hangs where the encounter puts the body, which is somewhere along the
	// crossing.
	const origin: Vec3 = anchored ? [0, 0, 0] : pathCenter;

	// Direct entry: the pass that would have captured the craft puts it on the
	// ground instead, so the ground leg falls straight from the entry interface
	// with no parking coast in between.
	const directEntry = aero?.mode === 'aerocapture' && surface != null && passage != null;
	const aeroLegs =
		aero && passage && !directEntry
			? aeroArrivalLegs({ aero, body, orbit, normal, periapsis, periJd: endPeriJd })
			: null;
	// Everything inward of an aerobraking pass is frozen where the body was at
	// the encounter: the campaign lasts months, and carrying the body's real
	// motion would smear the revolutions over half its orbit. The seam is safe —
	// the passage's carried offset is zero at periapsis by construction.
	const frozen = aeroLegs != null;

	// The coast to the node where the plane is turned. A plane change can only
	// happen where the two planes meet, so it is not flown at the low point the
	// passage came in on, and the stretch in between belongs to the line.
	//
	// An aero campaign flies its revolutions in the plane it entered in, so it
	// sets out from the apoapsis it ends on rather than from the passage. A
	// surface end never reaches the orbit and names no plane, so it has none.
	const turned =
		orbitPlane && (passage || plane) && !surface
			? planeTurn({
					orbit,
					normal,
					periapsis,
					ringNormal: orbitPlane,
					mu: body.mu,
					startNu: aeroLegs ? Math.PI : 0,
					startJd: aeroLegs?.endJd ?? endPeriJd,
					outward,
					bodyAt: anchored || frozen ? undefined : approach?.bodyAt,
					center: ringCenter,
					preferNode: pinned?.node
				})
			: null;

	const ground = surface
		? surfaceLeg({
				outward,
				body,
				rParkKm: directEntry && aero ? aero.rEntryKm : orbit.rPeriKm,
				normal,
				// After a campaign the craft leaves from the final apoapsis, on the
				// far side of the line of apsides from where the passage came in.
				periapsis: aeroLegs ? scale(periapsis, -1) : periapsis,
				periJd: aeroLegs?.endJd ?? endPeriJd,
				siteAt: surface.siteAt,
				bodyAt: anchored || frozen ? undefined : approach?.bodyAt,
				center: ringCenter,
				includePeriapsis: !passage && !aeroLegs
			})
		: null;

	// The passage and the ground stretch are one line, in flight order: up off the
	// ground and out, or in and down onto it. Both own their boundary sample when
	// the coast between them vanishes, so the seam drops whichever date repeats.
	const approachPoints: Vec3[] = [];
	const approachJds: number[] = [];
	let groundKept = 0;
	const append = (part: { points: Vec3[]; jds: number[] } | null, isGround = false) => {
		const from = approachPoints.length;
		if (!part) return { from, to: from };
		for (let i = 0; i < part.points.length; i++) {
			const jd = part.jds[i];
			if (approachJds.length > 0 && jd <= approachJds[approachJds.length - 1] + 1e-9) continue;
			approachPoints.push(add(origin, part.points[i]));
			approachJds.push(jd);
			if (isGround) groundKept++;
		}
		return { from, to: approachPoints.length };
	};
	let coastRange: { from: number; to: number };
	if (outward) {
		append(ground, true);
		coastRange = append(turned?.coast ?? null);
		append(passage);
	} else {
		append(passage);
		append(aeroLegs);
		coastRange = append(turned?.coast ?? null);
		append(ground, true);
	}
	const groundRanges =
		ground && groundKept > 0
			? outward
				? [{ from: 0, to: groundKept }]
				: [{ from: approachPoints.length - groundKept, to: approachPoints.length }]
			: [];
	const airRanges = aero
		? underShell(groundRanges, approachPoints, origin, body, aero)
		: groundRanges;

	// A surface end with no passage still owns the last of its crossing, or the
	// arc would run through the body's centre and the ground stretch that
	// finishes the trip. A passage-less borrowed end is left alone instead — its
	// radius is measured about the ancestor, and the arc is right to run there.
	const borrowed = body.borrowedElements === true;
	const stopsAtOrbit = (ground != null || trimAtOrbit === true) && !borrowed;
	const trimFrom =
		passage && outward
			? passage.cut
			: stopsAtOrbit && outward
				? radiusCut(arc, ringCenter, orbit.rPeriKm, outward)
				: 0;
	const trimTo =
		passage && !outward
			? passage.cut + 1
			: stopsAtOrbit && !outward
				? radiusCut(arc, ringCenter, orbit.rPeriKm, outward)
				: count;

	// An aero arrival meets its orbit at apoapsis, so the revolution's own
	// clock starts half a period later, at the first periapsis it settles on.
	const halfOrbitDays =
		body.mu > 0
			? (Math.PI * Math.sqrt(((orbit.rPeriKm + orbit.rApoKm) / 2) ** 3 / body.mu)) / SEC_PER_DAY
			: 0;
	// An end joined at a point rather than approached from outside: the ring hangs
	// off that point, leaning into the plane the orbit named.
	//
	// Where the orbit says where its periapsis sits, the point is a node and the
	// ring is built about it — the plane hinged on the node line, the low point
	// the named angle round from it. That is the whole of what hangs a Molniya's
	// apogee over a hemisphere rather than over the equator. Where it does not,
	// the point is an apsis and the ring is simply laid on it.
	const joined =
		end.join && joinDir ? placeRing(orbit, body, end.join, joinDir, endPeriJd, arcNormal) : null;

	// A surface end draws no ring of its own: the stretch of orbit the trip
	// actually rides is part of the line above.
	const ringNormal = turned?.normal ?? joined?.normal ?? normal;
	const ring = surface
		? null
		: orbitRing({
				origin,
				orbit,
				normal: ringNormal,
				periapsis: turned?.periapsis ?? joined?.periapsis ?? periapsis,
				mu: body.mu,
				periJd:
					turned?.ringPeriJd ??
					joined?.periJd ??
					(aeroLegs ? aeroLegs.endJd + halfOrbitDays : endPeriJd),
				// A closed ring is only closed in the body's own frame; elsewhere it
				// needs the body's motion. An end with no passage has no way to ask for
				// it — and an aero arrival's is frozen with the rest of its campaign —
				// so it closes anyway and stays honest only by being small.
				bodyAt: anchored || frozen ? undefined : approach?.bodyAt,
				center: ringCenter,
				outward
			});

	return {
		at,
		bodyId: body.id,
		anchorId: anchored ? body.id : centerId,
		points: ring?.points ?? [],
		pointJds: ring?.jds,
		approach: approachPoints,
		jds: approachJds,
		trimFrom,
		trimTo,
		center: pathCenter,
		periJd: endPeriJd,
		radiusKm: orbit.rApoKm,
		surfaceJd: ground?.groundJd,
		ground: airRanges.length > 0 ? airRanges : undefined,
		turn: coastRange.to > coastRange.from ? coastRange : undefined,
		turnJd: turned ? (outward ? turned.coast?.jds[0] : turned.coast?.jds.at(-1)) : undefined,
		turnBurnJd: turned ? (outward ? turned.coast?.jds.at(-1) : turned.coast?.jds[0]) : undefined
	};
}

/**
 * Where the crossing gives way to a surface end with no passage: its last
 * sample still outside the parking orbit. Past that radius the two-body solve
 * would cut the arc straight through the ground leg drawn over it.
 */
function radiusCut(arc: PathArc, center: Vec3, rKm: number, outward: boolean): number {
	const count = arc.points.length;
	if (outward) {
		for (let i = 0; i < count; i++) {
			if (norm(sub(arc.points[i], center)) > rKm) return Math.min(i, count - 2);
		}
		return 0;
	}
	for (let i = count - 1; i >= 0; i--) {
		if (norm(sub(arc.points[i], center)) > rKm) return Math.max(i + 1, 2);
	}
	return count;
}

/**
 * How the atmosphere takes part in an arrival, read off the priced route — the
 * geometry is re-derived from the same terms the pricing used, never carried.
 */
interface AeroArrival {
	mode: 'aerocapture' | 'aerobraking';
	/** Radius the braking pass is flown at, km. */
	rEntryKm: number;
	/** Days the aerobraking campaign takes; zero for a single pass. */
	campaignDays: number;
	/** Apoapsis of the loose ellipse an aerobraking capture burn drops into, km. */
	rApoLooseKm: number;
	/** Altitude the rendered shell tops out at, km, when known. */
	shellTopKm?: number;
}

/** The aero part of a route's arrival, when the pricing actually flew one — a
 *  request the body ignored (no air, or a pass that wouldn't fit under the
 *  orbit) leaves the drawing propulsive too. */
function arrivalAero(body: TravelBody, route: Route): AeroArrival | undefined {
	if (route.aero === 'none' || !route.legs.some((leg: RouteLeg) => leg.aerobraked)) {
		return undefined;
	}
	return {
		mode: route.aero,
		rEntryKm: aeroPassRadiusKm(body),
		campaignDays: route.legs.find((leg) => leg.kind === 'aerobrake')?.days ?? 0,
		rApoLooseKm: CAPTURE_APOAPSIS_RADII * body.radiusKm,
		shellTopKm: body.aeroShellTopKm
	};
}

/** Fewest points per half revolution of an aero arrival's ellipses; the wide
 *  ones get more — a campaign's loose ellipse spans tens of radii on screen,
 *  where this few reads as a polygon. */
const AERO_HALF_SAMPLES = 32;
const AERO_HALF_SAMPLES_MAX = 128;

/** Points for half a revolution, scaled up with how far the ellipse reaches,
 *  so the wide ones stay as smooth per unit of screen as the small ones. */
function aeroHalfSamples(rp: number, ra: number): number {
	const scaled = Math.round(AERO_HALF_SAMPLES * Math.sqrt(ra / Math.max(rp, 1)));
	return Math.min(AERO_HALF_SAMPLES_MAX, Math.max(AERO_HALF_SAMPLES, scaled));
}
/** Drawn revolutions standing in for an aerobraking campaign's hundreds — one
 *  per few weeks of campaign, within reason. */
const AEROBRAKE_MIN_REVS = 4;
const AEROBRAKE_MAX_REVS = 10;

/**
 * What an aero arrival flies between the pass and the orbit it was priced
 * into, in flight order from the passage's periapsis, body-relative km.
 * Aerocapture: the post-pass ellipse out to apoapsis, where the trim burn
 * lifts periapsis clear of the air. Aerobraking: the loose capture ellipse out
 * to the walk-in, then drag's shrinking revolutions — a few drawn in place of
 * the real hundreds, spread over the campaign's true dates so a scrub rides
 * them. Every ellipse shares the line of apsides (drag at periapsis doesn't
 * turn it), so each seam lands on a shared apsis exactly.
 */
function aeroArrivalLegs(leg: {
	aero: AeroArrival;
	body: TravelBody;
	orbit: EndOrbit;
	normal: Vec3;
	periapsis: Vec3;
	periJd: number;
}): { points: Vec3[]; jds: number[]; endJd: number } | null {
	const { aero, body, orbit, normal, periapsis, periJd } = leg;
	if (!(body.mu > 0)) return null;
	const inPlane = normalize(cross(normal, periapsis));
	const points: Vec3[] = [];
	const jds: number[] = [];
	const put = (point: Vec3, jd: number) => {
		if (jds.length > 0 && jd <= jds[jds.length - 1] + 1e-9) return;
		points.push(point);
		jds.push(jd);
	};
	const halfPeriodDays = (rp: number, ra: number) =>
		Math.PI / Math.sqrt(body.mu / ((rp + ra) / 2) ** 3) / SEC_PER_DAY;
	// Half a revolution, dated by Kepler: periapsis to apoapsis, or apoapsis
	// down. Stepped in eccentric anomaly, whose parameterisation is a squashed
	// circle — even steps in true anomaly crowd the line's turning at periapsis
	// and leave the wide side as long straight chords. `stretch` rescales the
	// dates, standing a drawn revolution in for many real ones. Returns the
	// date at the far apsis.
	const half = (rp: number, ra: number, descending: boolean, jd0: number, stretch = 1) => {
		const a = (rp + ra) / 2;
		const e = (ra - rp) / (ra + rp);
		const b = a * Math.sqrt(1 - e * e);
		const meanMotion = Math.sqrt(body.mu / a ** 3);
		const fromPeri = (E: number) => (E - e * Math.sin(E)) / meanMotion / SEC_PER_DAY;
		const count = aeroHalfSamples(rp, ra);
		for (let i = 1; i <= count; i++) {
			const E = (descending ? Math.PI : 0) + (Math.PI * i) / count;
			const elapsed = fromPeri(E) - (descending ? fromPeri(Math.PI) : 0);
			put(
				add(scale(periapsis, a * (Math.cos(E) - e)), scale(inPlane, b * Math.sin(E))),
				jd0 + elapsed * stretch
			);
		}
		return jd0 + fromPeri(Math.PI) * stretch;
	};

	if (aero.mode === 'aerocapture') {
		// One pass leaves the craft on an ellipse whose periapsis is still in the
		// air; it coasts out to apoapsis, and the trim burn there hands over to
		// the priced orbit along their shared apsis.
		const endJd = half(aero.rEntryKm, orbit.rApoKm, false, periJd);
		return { points, jds, endJd };
	}

	// Aerobraking: the engine captured at the orbit's own periapsis into the
	// loose ellipse; the walk-in at its apoapsis drops periapsis into the air.
	const revs = Math.max(
		AEROBRAKE_MIN_REVS,
		Math.min(AEROBRAKE_MAX_REVS, Math.round(aero.campaignDays / 25))
	);
	const apoAt = (k: number) => aero.rApoLooseKm * (orbit.rApoKm / aero.rApoLooseKm) ** (k / revs);
	let natural = 0;
	for (let k = 0; k < revs; k++) {
		natural +=
			halfPeriodDays(aero.rEntryKm, apoAt(k)) + halfPeriodDays(aero.rEntryKm, apoAt(k + 1));
	}
	const stretch = natural > 0 && aero.campaignDays > 0 ? aero.campaignDays / natural : 1;
	let jd = half(orbit.rPeriKm, aero.rApoLooseKm, false, periJd);
	for (let k = 0; k < revs; k++) {
		jd = half(aero.rEntryKm, apoAt(k), true, jd, stretch);
		jd = half(aero.rEntryKm, apoAt(k + 1), false, jd, stretch);
	}
	// The walk-out at the final apoapsis lifts periapsis clear; the priced orbit
	// takes over from the same apsis.
	return { points, jds, endJd: jd };
}

/**
 * Where the drawn line is inside the rendered atmosphere: the ground stretch
 * it arrives holding, plus every dip an aero arrival flies below the shell —
 * which the overlay must composite under the glow, or the shell's depth write
 * erases them. Judged by radius, so a shell the pass skims above marks
 * nothing, which is right: that stretch isn't occluded either.
 */
function underShell(
	ranges: { from: number; to: number }[],
	points: readonly Vec3[],
	origin: Vec3,
	body: TravelBody,
	aero: AeroArrival
): { from: number; to: number }[] {
	const topKm = body.radiusKm + (aero.shellTopKm ?? 2 * (aero.rEntryKm - body.radiusKm));
	const inAir = new Array<boolean>(points.length).fill(false);
	for (const range of ranges) {
		for (let i = range.from; i < range.to; i++) inAir[i] = true;
	}
	// Carried motion inflates a sample's apparent radius, never shrinks it to
	// shell scale, so the test stays honest for the passage's outer reaches.
	for (let i = 0; i < points.length; i++) {
		if (norm(sub(points[i], origin)) < topKm) inAir[i] = true;
	}
	const merged: { from: number; to: number }[] = [];
	for (let i = 0; i < inAir.length; i++) {
		if (!inAir[i]) continue;
		const last = merged[merged.length - 1];
		if (last && last.to === i) last.to = i + 1;
		else merged.push({ from: i, to: i + 1 });
	}
	return merged;
}

/** Points down a ground leg's half-ellipse. Fewer than a ring: it is half of
 *  one, and its whole extent is a body's own scale. */
const DESCENT_SAMPLES = 48;

/**
 * The ground stretch of a surface end, in flight order, measured from the
 * body: coast round the parking orbit from periapsis to the deorbit point and
 * fall down the half-ellipse to the site, or the reverse on departure.
 *
 * The two radii are pricing's (parking orbit, body surface); the rest is a
 * drawing choice made as flown: the half-ellipse is tangent to the parking
 * orbit at the deorbit point and touches the ground at the site. The site
 * depends on the touchdown/liftoff date this geometry itself produces, so the
 * date is iterated to a fixpoint. A site off the orbit's plane is reached by
 * bending the fall out of plane — all the bend at the ground, none at the
 * deorbit point, which still has an orbit to be tangent to.
 *
 * Null with no ground to draw to: a parking radius not above the site, or a
 * body with no μ to date the fall.
 */
function surfaceLeg(leg: {
	outward: boolean;
	body: TravelBody;
	rParkKm: number;
	normal: Vec3;
	periapsis: Vec3;
	periJd: number;
	siteAt?: (jd: number) => Vec3 | null;
	bodyAt?: (jd: number) => Vec3 | null;
	center: Vec3;
	/** Whether the leg owns the periapsis sample — a passage already puts one
	 *  there, and two dates the same would stall anything reading the line. */
	includePeriapsis: boolean;
}): { points: Vec3[]; jds: number[]; groundJd: number } | null {
	const { outward, body, rParkKm, normal, periapsis, periJd, siteAt, bodyAt, center } = leg;
	const { includePeriapsis } = leg;
	if (!(body.mu > 0) || !(rParkKm > 0)) return null;
	const periodDays = (2 * Math.PI) / Math.sqrt(body.mu / rParkKm ** 3) / SEC_PER_DAY;

	// One pass of the geometry for a given site: angles and times, so the ground
	// date can be iterated before anything is sampled.
	const shape = (site: Vec3 | null) => {
		const s = site && norm(site) > 0 ? site : scale(periapsis, -body.radiusKm);
		const rSite = norm(s);
		if (!(rParkKm > rSite)) return null;
		const sHat = scale(s, 1 / rSite);
		const off = dot(sHat, normal);
		const inPlane = sub(sHat, scale(normal, off));
		const flat = norm(inPlane);
		// A site at the orbit's own pole has no in-plane shadow to steer by; land
		// opposite periapsis and let the bend carry the whole reach.
		const sPlane = flat > 1e-9 ? scale(inPlane, 1 / flat) : scale(periapsis, -1);
		const tilt = flat > 1e-9 ? off / flat : 0;
		// The half-ellipse spans π, so it leaves the orbit opposite the site.
		const gate = scale(sPlane, -1);
		const coast = outward
			? angleAbout(gate, periapsis, normal)
			: angleAbout(periapsis, gate, normal);
		const a = (rParkKm + rSite) / 2;
		const e = (rParkKm - rSite) / (rParkKm + rSite);
		const meanMotion = Math.sqrt(body.mu / a ** 3);
		return {
			sHat,
			rSite,
			sPlane,
			tilt,
			gate,
			coastDays: (coast / (2 * Math.PI)) * periodDays,
			coast,
			e,
			p: a * (1 - e * e),
			meanMotion,
			halfDays: Math.PI / meanMotion / SEC_PER_DAY
		};
	};

	let geo = shape(siteAt?.(periJd) ?? null);
	if (!geo) return null;
	const sign = outward ? -1 : 1;
	const groundOf = (g: { coastDays: number; halfDays: number }) =>
		periJd + sign * (g.coastDays + g.halfDays);
	let groundJd = groundOf(geo);
	if (siteAt) {
		// The ground date has to solve its own geometry: the site is read at that
		// date, but moving the date spins the site under the orbit — and with it
		// the coast to the deorbit gate. On a fast rotator that feedback is far
		// too steep for re-iteration to settle, and a date taken from one site
		// read with angles from another dates the coast past the ground, which
		// drops the whole fall. So solve outright: scan the revolution of
		// candidate dates for a crossing and bisect it, skipping the seams where
		// the coast angle wraps.
		const miss = (t: number): number | null => {
			const g = shape(siteAt(t));
			return g ? groundOf(g) - t : null;
		};
		const SCAN = 512;
		const span = periodDays + 2 * geo.halfDays;
		let tA: number | null = null;
		let tB = 0;
		let missA = 0;
		let best = groundJd;
		let bestMiss = Infinity;
		let prevT: number | null = null;
		let prevMiss: number | null = null;
		for (let i = 0; i <= SCAN; i++) {
			const t = periJd + (sign * (span * i)) / SCAN;
			const m = miss(t);
			if (m === null) {
				prevT = null;
				prevMiss = null;
				continue;
			}
			if (Math.abs(m) < bestMiss) {
				bestMiss = Math.abs(m);
				best = t;
			}
			if (
				prevT !== null &&
				prevMiss !== null &&
				prevMiss * m <= 0 &&
				Math.abs(m - prevMiss) < periodDays / 2
			) {
				tA = prevT;
				tB = t;
				missA = prevMiss;
				break;
			}
			prevT = t;
			prevMiss = m;
		}
		// No clean crossing found (a spin the scan can't resolve): the nearest
		// miss still yields a consistent line below, just aimed at a slightly
		// stale site.
		let t = best;
		if (tA !== null) {
			let lo = tA;
			let hi = tB;
			let missLo = missA;
			for (let i = 0; i < 48; i++) {
				const mid = (lo + hi) / 2;
				const m = miss(mid);
				if (m === null) break;
				if (missLo * m <= 0) hi = mid;
				else {
					lo = mid;
					missLo = m;
				}
			}
			t = (lo + hi) / 2;
		}
		const settled = shape(siteAt(t));
		if (!settled) return null;
		geo = settled;
		// From the settled geometry, not `t`: the sampled coast and fall must
		// agree with the date they are laid against, or the dedupe below eats
		// whichever samples land out of order.
		groundJd = groundOf(geo);
	}
	const { sHat, rSite, sPlane, tilt, gate, coastDays, coast, e, p, meanMotion } = geo;

	// Kepler on the half-ellipse: seconds from its periapsis — the ground — to
	// true anomaly `nu` in [0, π].
	const climbSeconds = (nu: number): number => {
		const E =
			2 * Math.atan2(Math.sqrt(1 - e) * Math.sin(nu / 2), Math.sqrt(1 + e) * Math.cos(nu / 2));
		return (E - e * Math.sin(E)) / meanMotion;
	};

	const points: Vec3[] = [];
	const jds: number[] = [];
	const put = (point: Vec3, jd: number) => {
		// A coast of no angle puts its samples on one date; anything reading the
		// line needs the dates increasing, so those fold into their neighbour.
		if (jds.length > 0 && jd <= jds[jds.length - 1] + 1e-9) return;
		// The same carried motion as the passage and the ring: without it the leg
		// would hang frozen at the encounter while the body sails on.
		const moved = bodyAt?.(jd);
		points.push(moved ? add(point, sub(moved, center)) : point);
		jds.push(jd);
	};
	// The ellipse point `phi` of the way from ground to gate; the ground sample
	// is the site itself, exactly as read.
	const ellipsePoint = (phi: number, inPlaneDir: Vec3): Vec3 => {
		if (phi === 0) return scale(sHat, rSite);
		const radius = p / (1 + e * Math.cos(phi));
		const reach = seamBlend(1 - phi / Math.PI) * tilt;
		return scale(normalize(add(inPlaneDir, scale(normal, reach))), radius);
	};

	const coastSamples = Math.max(2, Math.ceil((coast / (2 * Math.PI)) * RING_SAMPLES));
	if (outward) {
		// Ground first: climb `phi` from 0 at the site towards π at the gate — the
		// gate itself opens the coast — then round to the injection burn.
		for (let i = 0; i < DESCENT_SAMPLES; i++) {
			const phi = (Math.PI * i) / DESCENT_SAMPLES;
			put(
				ellipsePoint(phi, rotateAbout(sPlane, normal, phi)),
				groundJd + climbSeconds(phi) / SEC_PER_DAY
			);
		}
		const top = includePeriapsis ? coastSamples : coastSamples - 1;
		for (let i = 0; i <= top; i++) {
			const theta = (coast * i) / coastSamples;
			// Anchored on periapsis, so the top sample meets the passage on its date.
			put(
				scale(rotateAbout(gate, normal, theta), rParkKm),
				periJd - coastDays + (theta / (2 * Math.PI)) * periodDays
			);
		}
	} else {
		// Periapsis first: coast forward to the gate, then fall — `phi` runs π at
		// the gate down to 0 at the site.
		for (let i = includePeriapsis ? 0 : 1; i <= coastSamples; i++) {
			const theta = (coast * i) / coastSamples;
			put(
				scale(rotateAbout(periapsis, normal, theta), rParkKm),
				periJd + (theta / (2 * Math.PI)) * periodDays
			);
		}
		for (let i = 1; i <= DESCENT_SAMPLES; i++) {
			const phi = Math.PI - (Math.PI * i) / DESCENT_SAMPLES;
			// Anchored on the ground, so the last sample is the site on its date.
			put(
				ellipsePoint(phi, rotateAbout(gate, normal, Math.PI - phi)),
				groundJd - climbSeconds(phi) / SEC_PER_DAY
			);
		}
	}
	return { points, jds, groundJd };
}

/**
 * The orbit at an end of a trip, as the frame it is drawn in has it. A parking
 * orbit closes only in the frame of the body it goes round; drawn from
 * anywhere else it's a trochoid — Mars covers five million km in the two days
 * a capture orbit takes, smearing one revolution into a shallow scallop.
 *
 * Closed when the frame is the body's own, or when there's no way to ask where
 * the body was: `bodyAt` comes off the passage, and an end without one isn't
 * drawn at body scale anyway.
 */
function orbitRing(ring: {
	origin: Vec3;
	orbit: EndOrbit;
	normal: Vec3;
	periapsis: Vec3;
	mu: number;
	periJd: number;
	bodyAt?: (jd: number) => Vec3 | null;
	center: Vec3;
	outward: boolean;
}): { points: Vec3[]; jds?: number[] } {
	const { origin, orbit, normal, periapsis, mu, periJd, bodyAt, center, outward } = ring;
	const closed = closedOrbit(origin, orbit, normal, periapsis);
	const semiMajor = (orbit.rPeriKm + orbit.rApoKm) / 2;
	if (!(mu > 0) || !(semiMajor > 0)) return { points: closed };

	const e = (orbit.rApoKm - orbit.rPeriKm) / (orbit.rApoKm + orbit.rPeriKm);
	const periodDays = (2 * Math.PI * Math.sqrt(semiMajor ** 3 / mu)) / SEC_PER_DAY;

	const jds: number[] = [];
	const smeared: Vec3[] = [];
	let broken = false;
	for (let i = 0; i <= RING_SAMPLES; i++) {
		const nu = (Math.PI * 2 * i) / RING_SAMPLES;
		// Kepler's equation dates each ring point. A departure is in this orbit
		// *before* it leaves, so its revolution runs up to periapsis, not away.
		const anomaly =
			2 * Math.atan2(Math.sqrt(1 - e) * Math.sin(nu / 2), Math.sqrt(1 + e) * Math.cos(nu / 2));
		const mean = anomaly - e * Math.sin(anomaly);
		const days = (periodDays * mean) / (Math.PI * 2) - (outward ? periodDays : 0);
		jds.push(periJd + days);
		if (broken || !bodyAt) continue;
		const moved = bodyAt(periJd + days);
		if (!moved) {
			broken = true;
			continue;
		}
		smeared.push(add(closed[i], sub(moved, center)));
	}
	return { points: bodyAt && !broken ? smeared : closed, jds };
}

/**
 * The turn from the plane a passage is flown in to the plane the end orbit is.
 *
 * A plane can only be turned where two planes cross, so the burn is at a node
 * and not at the low point the passage ends on. Between the two the craft
 * already flies the end orbit's shape, in the plane it arrived in — that coast
 * is what joins the passage to the ring. The ring is then laid with its own low
 * point the same way round from the node, since a turn changes an orbit's plane
 * and nothing else about it, which leaves its dates where they were.
 *
 * Null where the two are one plane, which is every end that names no plane.
 */
function planeTurn(turn: {
	orbit: EndOrbit;
	normal: Vec3;
	periapsis: Vec3;
	ringNormal: Vec3;
	mu: number;
	/** True anomaly the craft is already at when the turn is asked for: the low
	 *  point a passage inserts at, or the high one a campaign ends on. */
	startNu: number;
	startJd: number;
	outward: boolean;
	bodyAt?: (jd: number) => Vec3 | null;
	center: Vec3;
	/** Which end of the node line to turn at, where the price has already picked
	 *  one. Both leave the ring in the same place, so the choice is only ever
	 *  about what the turn costs — and that is not the coast's to make once it
	 *  has been paid for. */
	preferNode?: Vec3;
}): {
	normal: Vec3;
	periapsis: Vec3;
	ringPeriJd: number;
	coast: { points: Vec3[]; jds: number[] } | null;
} | null {
	const { orbit, normal, periapsis, ringNormal, mu, startNu, startJd, outward, bodyAt, center } =
		turn;
	const line = cross(normal, ringNormal);
	const semiMajor = (orbit.rPeriKm + orbit.rApoKm) / 2;
	if (!(norm(line) > 1e-9) || !(mu > 0) || !(semiMajor > 0)) return null;

	const e = (orbit.rApoKm - orbit.rPeriKm) / (orbit.rApoKm + orbit.rPeriKm);
	const p = semiMajor * (1 - e * e);
	const periodDays = (2 * Math.PI * Math.sqrt(semiMajor ** 3 / mu)) / SEC_PER_DAY;
	/** Days after the low point that the orbit reaches true anomaly `nu`, over
	 *  however many revolutions `nu` runs to. */
	const daysAt = (nu: number) => {
		const revs = Math.floor(nu / (Math.PI * 2));
		const wrapped = nu - revs * Math.PI * 2;
		let anomaly =
			2 *
			Math.atan2(
				Math.sqrt(1 - e) * Math.sin(wrapped / 2),
				Math.sqrt(1 + e) * Math.cos(wrapped / 2)
			);
		if (anomaly < 0) anomaly += Math.PI * 2;
		return revs * periodDays + (periodDays * (anomaly - e * Math.sin(anomaly))) / (Math.PI * 2);
	};

	// Both nodes, of which the trip takes whichever is the shorter coast: the
	// first one reached from where the craft already is arriving, the last one
	// before the low point it leaves from.
	const ahead = normalize(line);
	const behind = scale(ahead, -1);
	const nuAhead = angleAbout(periapsis, ahead, normal);
	const nuBehind = angleAbout(periapsis, behind, normal);
	/** The same node one revolution on, where the craft has already passed it. */
	const next = (nu: number) => (nu > startNu + 1e-9 ? nu : nu + Math.PI * 2);
	// The shorter coast, unless the price has already said which end it paid for.
	const takeAhead = turn.preferNode
		? dot(turn.preferNode, ahead) >= 0
		: outward
			? nuAhead > nuBehind
			: next(nuAhead) < next(nuBehind);
	const node = takeAhead ? ahead : behind;
	const nuNode = takeAhead
		? outward
			? nuAhead
			: next(nuAhead)
		: outward
			? nuBehind
			: next(nuBehind);

	const inPlane = normalize(cross(normal, periapsis));
	const from = outward ? nuNode : startNu;
	const to = outward ? Math.PI * 2 : nuNode;
	const points: Vec3[] = [];
	const jds: number[] = [];
	for (let i = 0; i <= TURN_SAMPLES; i++) {
		const nu = from + ((to - from) * i) / TURN_SAMPLES;
		const jd = startJd + daysAt(nu) - (outward ? periodDays : daysAt(startNu));
		const radius = p / (1 + e * Math.cos(nu));
		const direction = add(scale(periapsis, Math.cos(nu)), scale(inPlane, Math.sin(nu)));
		const moved = bodyAt?.(jd);
		const point = scale(direction, radius);
		points.push(moved ? add(point, sub(moved, center)) : point);
		jds.push(jd);
	}

	return {
		normal: ringNormal,
		periapsis: rotateAbout(node, ringNormal, -nuNode),
		// The coast is the same orbit in the plane it came from, so the ring it
		// hands over to keeps that orbit's own low point.
		ringPeriJd: outward ? startJd : startJd - daysAt(startNu),
		coast: { points, jds }
	};
}

/** Index of the last date at or before `jd`, or -1 when there is none. */
function lastBefore(jds: readonly number[], jd: number): number {
	let index = -1;
	for (let i = 0; i < jds.length; i++) if (jds[i] <= jd) index = i;
	return index;
}

/** Index of the first date at or after `jd`, or -1 when there is none. */
function firstAfter(jds: readonly number[], jd: number): number {
	for (let i = 0; i < jds.length; i++) if (jds[i] >= jd) return i;
	return -1;
}

/** Which way the craft came from, in the plane, for an end with no passage to
 *  take a low point from. */
function approachSide(normal: Vec3, a: Vec3, b: Vec3): Vec3 {
	const back = scale(sub(b, a), -1);
	const along = sub(back, scale(normal, dot(normal, back)));
	return norm(along) > 0 ? normalize(along) : perpendicularTo(normal);
}

/**
 * Where an end orbit's ring sits when an arc joins it at one point: the plane
 * it is flown in, the direction of its low point, and the date its own clock
 * starts at.
 *
 * A named argument of periapsis pins the orbit to its nodes, so the join is one
 * of them and the ring is built outward from there. The node line itself is
 * free — nothing in the model fixes a longitude — which is what lets it be put
 * exactly where the arc arrives.
 */
function placeRing(
	orbit: EndOrbit,
	body: TravelBody,
	join: JoinPoint,
	joinDir: Vec3,
	joinJd: number,
	planeNormal: Vec3
): { normal: Vec3; periapsis: Vec3; periJd: number } {
	const nu = joinTrueAnomaly(orbit, join);
	const pole = body.poleEcliptic;
	// Turned into from another plane: the join is the node the two share, so the
	// ring is hinged on it and the low point set the named angle round from
	// there. Which node it is decides which way the plane hangs, and with it
	// which hemisphere the high point ends up over.
	if (join === 'node' && pole && orbit.incDeg !== undefined) {
		const ascending = normalize(nu < 0 ? joinDir : scale(joinDir, -1));
		const normal = planeAboutNode(normalize(pole), ascending, orbit.incDeg);
		return {
			normal,
			periapsis: apsisDirection(orbit, normal, ascending, 'periapsis'),
			periJd: joinJd - daysFromPeriapsis(body.mu, orbit, nu)
		};
	}
	// Flown in the one plane the arc is already in, and met at an apsis of it —
	// which the arc was drawn to reach, so the direction is simply that.
	return {
		normal: planeNormal,
		periapsis: join === 'apoapsis' ? scale(joinDir, -1) : joinDir,
		periJd: joinJd - daysFromPeriapsis(body.mu, orbit, nu)
	};
}

/** Where the arc joins an end's orbit: an apsis of it, or the node it shares
 *  with the plane the arc was flown in. */
type JoinPoint = 'periapsis' | 'apoapsis' | 'node';

/** True anomaly the arc joins an orbit at, radians: a node where the orbit has
 *  pinned them, and the apsis the arc reaches otherwise. */
function joinTrueAnomaly(orbit: EndOrbit, join: JoinPoint): number {
	if (join === 'node') return turnNodeTrueAnomaly(orbit);
	return join === 'apoapsis' ? Math.PI : 0;
}

/** Days from periapsis to true anomaly `nu`, over whatever part of a revolution
 *  that is. Kepler's equation, so it answers for a negative angle too — the
 *  same phase read backwards. */
function daysFromPeriapsis(mu: number, orbit: EndOrbit, nu: number): number {
	const semiMajor = (orbit.rPeriKm + orbit.rApoKm) / 2;
	if (!(mu > 0) || !(semiMajor > 0)) return 0;
	const e = (orbit.rApoKm - orbit.rPeriKm) / (orbit.rApoKm + orbit.rPeriKm);
	const periodDays = (2 * Math.PI * Math.sqrt(semiMajor ** 3 / mu)) / SEC_PER_DAY;
	const anomaly =
		2 * Math.atan2(Math.sqrt(1 - e) * Math.sin(nu / 2), Math.sqrt(1 + e) * Math.cos(nu / 2));
	return (periodDays * (anomaly - e * Math.sin(anomaly))) / (Math.PI * 2);
}

/** A bound orbit as a closed ring about `center`, low point along `periapsis`. */
function closedOrbit(center: Vec3, orbit: EndOrbit, normal: Vec3, periapsis: Vec3): Vec3[] {
	const inPlane = normalize(cross(normal, periapsis));
	const semiMajor = (orbit.rPeriKm + orbit.rApoKm) / 2;
	const e = (orbit.rApoKm - orbit.rPeriKm) / (orbit.rApoKm + orbit.rPeriKm);
	const p = semiMajor * (1 - e * e);

	const points: Vec3[] = [];
	for (let i = 0; i <= RING_SAMPLES; i++) {
		const nu = (Math.PI * 2 * i) / RING_SAMPLES;
		const radius = p / (1 + e * Math.cos(nu));
		const direction = add(scale(periapsis, Math.cos(nu)), scale(inPlane, Math.sin(nu)));
		points.push(add(center, scale(direction, radius)));
	}
	return points;
}

/** One end's join between the orbit round a body and the crossing outside it. */
interface Passage {
	/** Measured from the body, in flight order — the caller puts them wherever
	 *  that body is in the frame it is drawing. */
	points: Vec3[];
	jds: number[];
	periapsis: Vec3;
	normal: Vec3;
	/** The crossing sample the passage takes over at. */
	cut: number;
	center: Vec3;
	periJd: number;
}

/**
 * The escape or capture an end of a trip is flown on, from the crossing down
 * to periapsis or back out. Conic is derived (eccentricity from excess speed
 * and periapsis, asymptote angle from eccentricity); plane is chosen as the
 * nearest to the crossing's own among those holding the asymptote.
 *
 * Dates are its own, not the route's: pricing treats an arrival as the
 * crossing reaching the body's centre, a place the craft never goes. Really it
 * leaves the crossing at the moving sphere of influence and reaches periapsis
 * a hyperbolic fall later, hours before the priced date — `periJd`/`center`
 * carry that correction. A departure keeps its priced date, since its
 * periapsis is the injection burn.
 *
 * **The frame decides what this curve is.** `interplanetary` carries the
 * body's own motion, returning the patched-conic worldline continuing on from
 * the crossing (drawn about the Sun); `planetary` drops it, returning the bare
 * hyperbola off a body held still — the only difference between the two, so a
 * frame change moves the picture, never the craft. The handover sits on a
 * crossing sample, not a radius, and the two solvers' mutual disagreement
 * there is worked off along the fall in both frames.
 *
 * Null where there's no passage to draw: no μ, zero excess speed, or a
 * crossing too short to give one up.
 */
function hyperbolicPassage(end: {
	body: TravelBody;
	approach: EndApproach;
	rPeriKm: number;
	arcNormal: Vec3;
	at: 'departure' | 'arrival';
	primaryMu: number;
	center: Vec3;
	arc: PathArc;
	endJd: number;
	frame: TrajectoryFrame;
	/** A direction the plane should hold besides the asymptote — a landing site.
	 *  The plane is the passage's one free choice, and an end that is aimed
	 *  somewhere spends it there rather than on the crossing's own plane. */
	planeHint?: Vec3;
	/** The plane itself, where it has already been solved for. A hint leaves the
	 *  sense of the plane to the crossing; an end whose orbit named where its low
	 *  point sits has had the sense settled too, and taking the other one would
	 *  fly the passage the wrong way round and land the orbit somewhere else. */
	plane?: Vec3;
}): Passage | null {
	const { body, approach, rPeriKm, arcNormal, at, primaryMu, arc, endJd, frame, planeHint } = end;
	const { vInf, bodyAt } = approach;
	const speed = norm(vInf);
	if (!(speed > 0) || !(body.mu > 0) || !(rPeriKm > 0)) return null;

	const outward = at === 'departure';
	const asymptote = normalize(vInf);

	const e = 1 + (rPeriKm * speed * speed) / body.mu;
	if (!(e > 1)) return null;
	const p = rPeriKm * (1 + e);
	// True anomaly of the asymptote: departs that far after periapsis, arrives
	// that far before.
	const nuInf = Math.acos(-1 / e);

	const off = planeHint
		? cross(asymptote, planeHint)
		: sub(arcNormal, scale(asymptote, dot(arcNormal, asymptote)));
	let normal = norm(off) > 0 ? normalize(off) : perpendicularTo(asymptote);
	// Of the two senses the hinted plane allows, keep the crossing's own — unless
	// the sense was solved for too, in which case it is not a free choice.
	if (end.plane) normal = normalize(end.plane);
	else if (planeHint && dot(normal, arcNormal) < 0) normal = scale(normal, -1);
	const periapsis = outward
		? rotateAbout(asymptote, normal, -nuInf)
		: rotateAbout(scale(asymptote, -1), normal, nuInf);
	const inPlane = normalize(cross(normal, periapsis));

	const outer = passageRadiusKm(body, primaryMu, rPeriKm);
	const nuOuter = Math.acos(Math.max(-1, Math.min(1, (p / outer - 1) / e)));
	if (!(nuOuter > 0)) return null;

	// Where the crossing really crosses the sphere, chased against the moving
	// body; the hyperbola's own clock stands in if the chase fails.
	const meanMotion = Math.sqrt(body.mu / Math.abs(p / (1 - e * e)) ** 3);
	const fallDays = hyperbolicSeconds(e, nuOuter, meanMotion) / SEC_PER_DAY;
	const crossJd =
		soiCrossingJd(approach, outer, outward) ?? endJd + (outward ? fallDays : -fallDays);
	const periJd = outward ? endJd : crossJd + fallDays;
	const center = bodyAt(periJd);
	if (!center) return null;

	// Where the crossing gives way: its last sample still outside the sphere.
	const cut = outward ? firstAfter(arc.jds, crossJd) : lastBefore(arc.jds, crossJd);
	// One sample either side at least, or there is no line left to draw.
	if (cut < 1 || cut > arc.points.length - 2) return null;

	// Sampled in time and squared so samples crowd at periapsis where the line
	// bends; even steps in true anomaly would put a million km between the
	// first two, out where the body's own motion dominates.
	const joinDays = arc.jds[cut] - periJd;
	const sample = (days: number): Vec3 => {
		const nu = hyperbolicTrueAnomaly(e, days * SEC_PER_DAY * meanMotion);
		const radius = p / (1 + e * Math.cos(nu));
		const direction = add(scale(periapsis, Math.cos(nu)), scale(inPlane, Math.sin(nu)));
		return scale(direction, radius);
	};
	const carried = (days: number): Vec3 | null => {
		const moved = bodyAt(periJd + days);
		return moved ? sub(moved, center) : null;
	};
	const joinCarried = carried(joinDays);
	if (!joinCarried) return null;
	// What the patched conic misses the crossing by at the join — two models
	// agreeing only to solver tolerance. Worked off along the way down so the
	// join is seamless and periapsis stays where the burn was priced.
	const miss = sub(sub(arc.points[cut], center), add(sample(joinDays), joinCarried));
	// A borrowed end is drawn about its live body, so it takes the planet-frame
	// shape rather than the ancestor's carried motion.
	const solar = frame === 'interplanetary' && body.borrowedElements !== true;

	const points: Vec3[] = [];
	const jds: number[] = [];
	for (let i = 0; i < PASSAGE_SAMPLES; i++) {
		const along = i / (PASSAGE_SAMPLES - 1);
		const fraction = outward ? along : 1 - along;
		const days = joinDays * fraction * fraction;
		const point = sample(days);
		jds.push(periJd + days);
		const seam = seamBlend((norm(point) - rPeriKm) / (outer - rPeriKm));
		const corrected = add(point, scale(miss, seam));
		// Planet-frame leaves out only the body's motion; the correction stays, or
		// the craft would move on a frame change.
		if (!solar) {
			points.push(corrected);
			continue;
		}
		const moved = carried(days);
		if (!moved) return null;
		points.push(add(corrected, moved));
	}
	return { points, jds, periapsis, normal, cut, center, periJd };
}

/** How much of the two models' disagreement a passage point still carries —
 *  all at the handover, none by periapsis — flat at both ends so the line
 *  meets the orbit and crossing along a tangent, not an angle. */
function seamBlend(x: number): number {
	const t = Math.max(0, Math.min(1, x));
	return t * t * (3 - 2 * t);
}

/** RK4 steps walked between one drawn point of a climb and the next. The drive
 *  is constant and the field smooth, so a handful holds it to metres. */
const ESCAPE_STEPS = 8;

/**
 * The climb out of a well under thrust — how a held drive leaves, the drive
 * being on from the parking orbit onwards. There is no asymptote to fall
 * along and no conic to derive, so it is flown: away from periapsis at the
 * escape speed the well was priced at (v∞ = 0), with the drive pointing where
 * the crossing says it points, until the date the crossing leaves the sphere
 * of influence.
 *
 * The burn is placed where the orbit already runs along the drive, which is
 * the one point on it an injection costs what it was priced at — and leaves
 * the ring and the climb sharing a tangent.
 *
 * Same frames and the same seam as {@link hyperbolicPassage}: the crossing
 * reckons the ship free of the body from the first moment, this one holds it
 * back, and the whole of their disagreement is worked off between the join and
 * periapsis.
 */
function poweredEscape(end: {
	body: TravelBody;
	approach: EndApproach;
	drive: { dir: Vec3; accelKmS2: number; fromRest?: boolean };
	rPeriKm: number;
	arcNormal: Vec3;
	primaryMu: number;
	arc: PathArc;
	endJd: number;
	frame: TrajectoryFrame;
	planeHint?: Vec3;
}): Passage | null {
	const { body, approach, drive, rPeriKm, arcNormal, primaryMu, arc, endJd, frame } = end;
	if (!(body.mu > 0) || !(rPeriKm > 0) || !(norm(drive.dir) > 0) || !(drive.accelKmS2 > 0)) {
		return null;
	}
	const along = normalize(drive.dir);
	const off = end.planeHint
		? cross(along, end.planeHint)
		: sub(arcNormal, scale(along, dot(arcNormal, along)));
	let normal = norm(off) > 0 ? normalize(off) : perpendicularTo(along);
	if (end.planeHint && dot(normal, arcNormal) < 0) normal = scale(normal, -1);
	// A quarter turn back from the drive, so the orbit's own motion there is the
	// way the ship is going.
	const periapsis = normalize(cross(along, normal));

	const outer = passageRadiusKm(body, primaryMu, rPeriKm);
	// The speed the walk steps by: how fast the drive alone crosses the sphere,
	// since the excess speed every other end is scaled from is zero here.
	const crossJd = soiCrossingJd(approach, outer, true, Math.sqrt((outer * drive.accelKmS2) / 2));
	if (crossJd === null) return null;
	const joinDays = crossJd - endJd;
	if (!(joinDays > 0)) return null;
	const center = approach.bodyAt(endJd);
	if (!center) return null;

	// Where the crossing gives way: its first sample past the sphere.
	const cut = firstAfter(arc.jds, crossJd);
	if (cut < 1 || cut > arc.points.length - 2) return null;

	// Sampled squared in time, so the steps crowd at periapsis where the line
	// bends — the integration follows them, which is what keeps the first
	// revolution's worth of curve honest under a drive too weak to dominate it.
	const spans: number[] = [];
	for (let i = 0; i < PASSAGE_SAMPLES; i++) {
		const fraction = i / (PASSAGE_SAMPLES - 1);
		spans.push(joinDays * fraction * fraction);
	}
	const flown = samplePoweredFlight(
		{ r: scale(periapsis, rPeriKm), v: scale(along, Math.sqrt((2 * body.mu) / rPeriKm)) },
		scale(along, drive.accelKmS2),
		body.mu,
		spans.map((days) => days * SEC_PER_DAY),
		ESCAPE_STEPS
	);
	if (flown.length < PASSAGE_SAMPLES) return null;
	const carried = (days: number): Vec3 | null => {
		const moved = approach.bodyAt(endJd + days);
		return moved ? sub(moved, center) : null;
	};
	const joinCarried = carried(joinDays);
	if (!joinCarried) return null;
	const miss = sub(sub(arc.points[cut], center), add(flown[flown.length - 1], joinCarried));
	const solar = frame === 'interplanetary' && body.borrowedElements !== true;
	// A crossing that starts at rest leaves the sphere early, by the body's own
	// motion, so the climb can end inside the sphere and still has to join it.
	const seamKm = drive.fromRest ? norm(flown[flown.length - 1]) : outer;

	const points: Vec3[] = [];
	const jds: number[] = [];
	for (let i = 0; i < PASSAGE_SAMPLES; i++) {
		const days = spans[i];
		const point = flown[i];
		jds.push(endJd + days);
		const seam = seamBlend((norm(point) - rPeriKm) / (seamKm - rPeriKm));
		const corrected = add(point, scale(miss, seam));
		if (!solar) {
			points.push(corrected);
			continue;
		}
		const moved = carried(days);
		if (!moved) return null;
		points.push(add(corrected, moved));
	}
	return { points, jds, periapsis, normal, cut, center, periJd: endJd };
}

/** Points along each branch of a swing-by pass. The two share periapsis, so the
 *  drawn passage is one sample short of twice this. */
const FLYBY_BRANCH_SAMPLES = 80;

/**
 * The pass a swing-by is actually flown on, replacing the corner the two arcs
 * make at the body's centre. The same solve pricing ran fixes everything: the
 * periapsis radius comes from `solveFlyby` on the same excess velocities, and
 * each side of the pass is the hyperbola that speed and periapsis make — two
 * conics, since a powered pass changes speed at the low point. The plane is
 * the one both excess velocities lie in (the plane the turn happens in); the
 * shared periapsis sits where the incoming asymptote demands.
 *
 * Like an end's passage, it's the patched-conic worldline: body displacement
 * carried along it, each handover chased to the moving sphere of influence,
 * and the models' mutual miss worked off down to periapsis so the passage
 * meets both arcs at a shared sample.
 *
 * Null with no pass to draw: solve failure, periapsis at the sphere's edge
 * (really a burn wearing the name), a turn too small to pick a plane, or a
 * crossing too short to give up its end. The corner is the honest fallback.
 */
function assistPassage(pass: {
	via: TravelBody;
	/** The via body's state at the priced pass date. */
	mid: { r: Vec3; v: Vec3 };
	/** The craft's heliocentric velocity arriving at the body, off the first arc. */
	vIn: Vec3;
	/** And leaving it, off the second. */
	vOut: Vec3;
	first: PathArc;
	second: PathArc;
	flybyJd: number;
	centralMu: number;
}): {
	/** In the transfer frame, in flight order. */
	points: Vec3[];
	jds: number[];
	/** The first arc keeps `[0, cutIn]`, the second `[cutOut, end)`. */
	cutIn: number;
	cutOut: number;
	/** The drawn low point, transfer frame. */
	peri: Vec3;
	periJd: number;
} | null {
	const { via, mid, vIn, vOut, first, second, flybyJd, centralMu } = pass;
	const vInfIn = sub(vIn, mid.v);
	const vInfOut = sub(vOut, mid.v);
	const soi = sphereOfInfluenceKm(via, centralMu, Math.abs(via.elements.a) * AU_KM);
	if (!Number.isFinite(soi) || !(soi > 0)) return null;

	const solved = solveFlyby(via, vInfIn, vInfOut, soi);
	if (!solved || !(solved.periapsisKm < soi * 0.99)) return null;
	const rPeri = solved.periapsisKm;

	const crossed = cross(vInfIn, vInfOut);
	if (!(norm(crossed) > 0)) return null;
	const normal = normalize(crossed);

	const speedIn = norm(vInfIn);
	const speedOut = norm(vInfOut);
	const eIn = 1 + (rPeri * speedIn * speedIn) / via.mu;
	const eOut = 1 + (rPeri * speedOut * speedOut) / via.mu;
	if (!(eIn > 1) || !(eOut > 1)) return null;

	// The craft comes in along `vInfIn`, so periapsis is the asymptote's true
	// anomaly on from the opposite direction; the outgoing branch lines up with
	// the other asymptote by the same geometry — exactly what periapsis was
	// solved for.
	const nuInfIn = Math.acos(-1 / eIn);
	const periapsis = rotateAbout(normalize(vInfIn), normal, nuInfIn - Math.PI);
	const inPlane = normalize(cross(normal, periapsis));

	const branch = (e: number) => {
		const p = rPeri * (1 + e);
		const meanMotion = Math.sqrt(via.mu / Math.abs(p / (1 - e * e)) ** 3);
		const nuSoi = Math.acos(Math.max(-1, Math.min(1, (p / soi - 1) / e)));
		const fallDays = hyperbolicSeconds(e, nuSoi, meanMotion) / SEC_PER_DAY;
		const sample = (days: number): Vec3 => {
			const nu = hyperbolicTrueAnomaly(e, days * SEC_PER_DAY * meanMotion);
			const radius = p / (1 + e * Math.cos(nu));
			return scale(add(scale(periapsis, Math.cos(nu)), scale(inPlane, Math.sin(nu))), radius);
		};
		return { fallDays, sample };
	};
	const inward = branch(eIn);
	const outward = branch(eOut);
	if (!(inward.fallDays > 0) || !(outward.fallDays > 0)) return null;

	const viaAt = (jd: number) => elementsToState(via.elements, jd)?.r ?? null;
	const chase = (v: Vec3, vInf: Vec3, leaving: boolean) =>
		soiCrossingJd(
			{
				vInf,
				bodyAt: viaAt,
				craftAt: conicCraftAt({ r: mid.r, v, jd: flybyJd }, centralMu),
				jd: flybyJd
			},
			soi,
			leaving
		);
	const entryJd = chase(vIn, vInfIn, false) ?? flybyJd - inward.fallDays;
	const exitJd = chase(vOut, vInfOut, true) ?? flybyJd + outward.fallDays;
	// One clock for the whole pass, anchored on the entry: periapsis is a fall
	// after it, and the way out is read off that same low point.
	const periJd = entryJd + inward.fallDays;

	const cutIn = lastBefore(first.jds, entryJd);
	const cutOut = firstAfter(second.jds, exitJd);
	// At least one sample must stay either side, or there is no arc left to join.
	if (cutIn < 1 || cutOut < 0 || cutOut > second.points.length - 2) return null;

	const center = viaAt(periJd);
	if (!center) return null;
	const carried = (days: number): Vec3 | null => {
		const moved = viaAt(periJd + days);
		return moved ? sub(moved, center) : null;
	};

	const joinIn = first.jds[cutIn] - periJd;
	const joinOut = second.jds[cutOut] - periJd;
	if (!(joinIn < 0) || !(joinOut > 0)) return null;
	const carriedIn = carried(joinIn);
	const carriedOut = carried(joinOut);
	if (!carriedIn || !carriedOut) return null;
	// What each conic misses its own arc by at the handover — see the end
	// passage's seam for why it is worked off along the way down.
	const missIn = sub(sub(first.points[cutIn], center), add(inward.sample(joinIn), carriedIn));
	const missOut = sub(sub(second.points[cutOut], center), add(outward.sample(joinOut), carriedOut));

	const points: Vec3[] = [];
	const jds: number[] = [];
	const push = (days: number, half: typeof inward, miss: Vec3): boolean => {
		const point = half.sample(days);
		const moved = carried(days);
		if (!moved) return false;
		const seam = seamBlend((norm(point) - rPeri) / (soi - rPeri));
		points.push(add(center, add(point, add(moved, scale(miss, seam)))));
		jds.push(periJd + days);
		return true;
	};
	// Squared along each branch so the samples crowd at periapsis, where the line
	// bends hardest.
	for (let i = 0; i < FLYBY_BRANCH_SAMPLES; i++) {
		const fraction = 1 - i / (FLYBY_BRANCH_SAMPLES - 1);
		if (!push(joinIn * fraction * fraction, inward, missIn)) return null;
	}
	for (let i = 1; i < FLYBY_BRANCH_SAMPLES; i++) {
		const fraction = i / (FLYBY_BRANCH_SAMPLES - 1);
		if (!push(joinOut * fraction * fraction, outward, missOut)) return null;
	}
	return { points, jds, cutIn, cutOut, peri: add(center, scale(periapsis, rPeri)), periJd };
}

/**
 * When the crossing crosses the body's sphere of influence, as a date. Solved
 * against the moving body rather than read off the hyperbola's clock, since
 * the crossing was solved to the body's centre and the body doesn't wait
 * there. Walked out from the centre-meeting date (certainly inside the
 * sphere), then bisected.
 *
 * Null when the walk never leaves the sphere or either curve can't be
 * evaluated; the caller falls back to the hyperbola's own clock.
 */
/** Doublings the walk out to the sphere takes, and the share of its first guess
 *  it starts from — the same number, so the walk still reaches far past that
 *  guess when the sphere is crossed slower than the excess speed suggests. */
const WALK_STEPS = 16;

function soiCrossingJd(
	approach: EndApproach,
	soiKm: number,
	outward: boolean,
	speedKms?: number
): number | null {
	const { bodyAt, craftAt, jd: fromJd } = approach;
	const speed = speedKms ?? norm(approach.vInf);
	if (!(speed > 0) || !(soiKm > 0)) return null;

	const separation = (jd: number): number | null => {
		const r = craftAt(jd);
		const body = bodyAt(jd);
		return r && body ? norm(sub(r, body)) - soiKm : null;
	};

	const direction = outward ? 1 : -1;
	// Doubled out from well inside the excess speed's own estimate of the
	// crossing: under thrust the craft covers the sphere far faster than that,
	// and a first probe past the end of what can be evaluated finds nothing.
	let step = soiKm / speed / SEC_PER_DAY / WALK_STEPS;
	let inside = fromJd;
	let outside: number | null = null;
	for (let i = 0; i < WALK_STEPS && outside === null; i++) {
		const jd = fromJd + direction * step;
		const apart = separation(jd);
		if (apart === null) return null;
		if (apart >= 0) outside = jd;
		else inside = jd;
		step *= 2;
	}
	if (outside === null) return null;

	let edge = outside;
	for (let i = 0; i < 48; i++) {
		const mid = (inside + edge) / 2;
		const apart = separation(mid);
		if (apart === null) return null;
		if (apart >= 0) edge = mid;
		else inside = mid;
	}
	return (inside + edge) / 2;
}

/** Hyperbolic anomaly at true anomaly `nu`, signed with `nu`. */
function hyperbolicAnomaly(e: number, nu: number): number {
	const tanHalf = Math.sqrt((e - 1) / (e + 1)) * Math.tan(nu / 2);
	return 2 * Math.atanh(Math.max(-1 + 1e-15, Math.min(1 - 1e-15, tanHalf)));
}

/** How long after periapsis a hyperbola is at true anomaly `nu`, seconds, signed
 *  with `nu`. A passage needs these dates to blend with the arc next to it. */
function hyperbolicSeconds(e: number, nu: number, meanMotion: number): number {
	const H = hyperbolicAnomaly(e, nu);
	return (e * Math.sinh(H) - H) / meanMotion;
}

/** The other way round: true anomaly at mean anomaly `m`, by Newton. */
function hyperbolicTrueAnomaly(e: number, m: number): number {
	let H = Math.asinh(m / e) || 0;
	for (let i = 0; i < 32; i++) {
		const f = e * Math.sinh(H) - H - m;
		const step = f / (e * Math.cosh(H) - 1);
		H -= step;
		if (Math.abs(step) < 1e-12) break;
	}
	return 2 * Math.atan(Math.sqrt((e + 1) / (e - 1)) * Math.tanh(H / 2));
}

/** How far out a passage is drawn: to the edge of the body's sphere of
 *  influence, which is where a patched conic stops meaning anything. */
function passageRadiusKm(body: TravelBody, primaryMu: number, rPeriKm: number): number {
	const soi = sphereOfInfluenceKm(body, primaryMu, Math.abs(body.elements.a) * AU_KM);
	const cap = rPeriKm * PASSAGE_MAX_RADII;
	return Number.isFinite(soi) && soi > rPeriKm ? Math.min(soi, cap) : cap;
}

/**
 * A drive held all the way, re-flown. The crossing is integrated under the
 * primary's pull, so drawing it means flying it again; the route carries the
 * one thing that can't be re-derived — where the drive pointed — so this is a
 * single forward pass, not a second shooting solve, and draws exactly the arc
 * priced. Falls back to the chord for a route with no direction on it (built
 * before this module answered in curves).
 */
function heldDrivePath(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	centerId: string,
	centralMu: number,
	samples: number
): PathGeometry | null {
	const from = elementsToState(departure.elements, route.departJd);
	const to = elementsToState(target.elements, route.arriveJd);
	if (!from || !to) return null;

	const burnDays = route.legs.find((leg) => leg.kind === 'boost')?.days;
	if (!route.thrustDir || route.constantThrust == null || burnDays === undefined) {
		return straightCrossing(from.r, to.r, route, centerId, departure.id, target.id, samples);
	}

	const points = sampleHeldDrive(
		from,
		{
			burnSeconds: burnDays * SEC_PER_DAY,
			coastSeconds: (route.legs.find((leg) => leg.kind === 'cruise')?.days ?? 0) * SEC_PER_DAY,
			flips: route.legs.some((leg) => leg.kind === 'brake'),
			thrustDir: [route.thrustDir[0], route.thrustDir[1], route.thrustDir[2]]
		},
		route.constantThrust / 1000,
		centralMu,
		Math.max(2, Math.round(samples / 2))
	);
	return flownCrossing(points, route, centerId, departure.id, target.id, from.r, to.r);
}

/** Points along a drawn spiral, and the most revolutions worth drawing. Past a
 *  few dozen loops there are not enough points left per revolution for the line
 *  to be one, and the honest picture is none. */
const SPIRAL_DRAW_STEPS = 1024;
const SPIRAL_MAX_REVOLUTIONS = 40;

/** Points along a stretch spent going round a body: enough to read as its orbit
 *  rather than as a chord across it. */
const RIDING_SAMPLES = 64;

/** The stretch of trip spent at `body` between two dates, as the body's own
 *  path. Null when there's no stretch to draw — a spiral taking an afternoon
 *  is a point, and a flyby has no arrival spiral at all. */
function ridingWith(
	body: TravelBody,
	fromJd: number,
	toJd: number,
	centralMu: number,
	kind: PathArcKind
): PathArc | null {
	if (!(toJd > fromJd)) return null;
	const points: Vec3[] = [];
	const jds: number[] = [];
	for (let i = 0; i < RIDING_SAMPLES; i++) {
		const jd = fromJd + ((toJd - fromJd) * i) / (RIDING_SAMPLES - 1);
		const state = elementsToState(body.elements, jd);
		if (!state) return null;
		points.push(state.r);
		jds.push(jd);
	}
	return { kind, points, jds, startJd: fromJd, endJd: toJd };
}

/**
 * The crossing of a spiral route: the orbit opening out from one body's to the
 * other's over however many revolutions that takes. Radii and angle come from
 * the same priced transfer, rebuilt not carried. Imposed on top: the model
 * matches circular orbits, but the bodies are eccentric and inclined, so the
 * arc is stretched onto where they actually are — a few percent correction, or
 * the picture would miss the destination planet.
 *
 * The two end spirals are drawn as the body's own path over the months they
 * take. They're a dot at this scale, inside a sphere of influence, but a third
 * of the trip — leaving them out stopped the craft dead at the encounter while
 * the clock ran on for another year.
 */
function spiralPath(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	centerId: string,
	centralMu: number
): PathGeometry | null {
	const rebuilt = rebuildSpiral(
		departure,
		target,
		route,
		{ arrivalMode: route.arrivalMode, centralMu },
		SPIRAL_DRAW_STEPS
	);
	if (!rebuilt) return null;
	const { transfer, startJd } = rebuilt;

	const revolutions = transfer.sweepRad / (Math.PI * 2);
	if (!(revolutions <= SPIRAL_MAX_REVOLUTIONS)) return null;

	const from = elementsToState(departure.elements, startJd);
	const to = elementsToState(target.elements, route.arriveJd);
	if (!from || !to) return null;

	const u0 = normalize(from.r);
	const u1 = normalize(to.r);
	const normal = normalize(cross(from.r, from.v));
	if (!(norm(u0) > 0) || !(norm(u1) > 0) || !(norm(normal) > 0)) return null;

	// Revolutions come from the model; where the target sits on the last one
	// comes from the target. They agree to within a fraction of a turn (that's
	// what the departure date was solved for), so the drawn sweep rounds the
	// modelled one onto the arrival.
	const closing = angleAbout(u0, u1, normal);
	const turns = Math.max(0, Math.round((transfer.sweepRad - closing) / (Math.PI * 2)));
	const sweep = closing + turns * Math.PI * 2;
	if (!(sweep > 0)) return null;

	// The two orbits aren't coplanar, so the arc turns out of the departure's
	// plane as it goes.
	const planarEnd = rotateAbout(u0, normal, sweep);
	const tilt = Math.acos(Math.max(-1, Math.min(1, dot(planarEnd, u1))));
	const tiltAxis = normalize(cross(planarEnd, u1));

	const startRadius = norm(from.r);
	const endRadius = norm(to.r);
	const modelStart = transfer.radiiKm[0];
	const modelEnd = transfer.radiiKm[transfer.radiiKm.length - 1];
	if (!(modelStart > 0) || !(modelEnd > 0)) return null;

	const points: Vec3[] = [];
	const jds: number[] = [];
	const count = transfer.radiiKm.length;
	for (let i = 0; i < count; i++) {
		// Along the arc by angle, which is what both corrections are spread over.
		const along =
			transfer.sweepRad > 0 ? transfer.sweptRad[i] / transfer.sweepRad : i / (count - 1);
		let direction = rotateAbout(u0, normal, sweep * along);
		if (tilt > 0 && norm(tiltAxis) > 0) {
			direction = rotateAbout(direction, tiltAxis, tilt * along);
		}
		const stretch = (startRadius / modelStart) * (1 - along) + (endRadius / modelEnd) * along;
		points.push(scale(direction, transfer.radiiKm[i] * stretch));
		jds.push(startJd + transfer.elapsedDays[i]);
	}
	if (points.length < 2) return null;

	// Climbing out of one well and dropping into the other: the craft rounds a
	// body that itself rounds the Sun, so a heliocentric picture can only show
	// the body's own path over those months.
	const arcs: PathArc[] = [];
	const climb = ridingWith(departure, route.departJd, startJd, centralMu, 'spiral-out');
	if (climb) arcs.push(climb);
	arcs.push({ kind: 'spiral', points, jds, startJd, endJd: route.arriveJd });
	const drop = ridingWith(
		target,
		route.arriveJd,
		route.departJd + routeDurationDays(route),
		centralMu,
		'spiral-in'
	);
	if (drop) arcs.push(drop);

	return {
		centerId,
		arcs,
		stops: [
			{
				kind: 'departure',
				jd: route.departJd,
				r: arcs[0].points[0],
				bodyId: departure.id,
				dvKms: dvAt(route, 'departure')
			},
			{
				kind: 'arrival',
				jd: route.arriveJd,
				r: to.r,
				bodyId: target.id,
				dvKms: dvAt(route, 'arrival')
			}
		],
		meeting: { bodyId: target.id, jd: route.arriveJd, r: to.r }
	};
}

/** The sampled arc, cut into one drawable stretch per phase. */
function flownCrossing(
	samples: HeldDriveSample[],
	route: Route,
	centerId: string,
	departureId: string,
	targetId: string,
	startR: Vec3,
	endR: Vec3
): PathGeometry | null {
	if (samples.length < 2) return null;

	const arcs: PathArc[] = [];
	let run: HeldDriveSample[] = [samples[0]];
	const flush = () => {
		if (run.length < 2) return;
		arcs.push({
			kind: run[0].kind,
			points: run.map((sample) => sample.r),
			jds: run.map((sample) => route.departJd + sample.elapsed / SEC_PER_DAY),
			startJd: route.departJd + run[0].elapsed / SEC_PER_DAY,
			endJd: route.departJd + run[run.length - 1].elapsed / SEC_PER_DAY
		});
	};
	for (const sample of samples.slice(1)) {
		if (sample.kind !== run[run.length - 1].kind) {
			run.push({ ...sample, kind: run[run.length - 1].kind });
			flush();
			// Stretches share the state they meet at.
			run = [{ ...sample }];
			continue;
		}
		run.push(sample);
	}
	flush();
	if (arcs.length === 0) return null;

	return {
		centerId,
		arcs,
		stops: [
			{
				kind: 'departure',
				jd: route.departJd,
				r: startR,
				bodyId: departureId,
				dvKms: dvAt(route, 'departure')
			},
			{
				kind: 'arrival',
				jd: route.arriveJd,
				r: endR,
				bodyId: targetId,
				dvKms: dvAt(route, 'arrival')
			}
		],
		meeting: { bodyId: targetId, jd: route.arriveJd, r: endR }
	};
}

/** The stretches of a held drive between two fixed points. */
function straightCrossing(
	start: Vec3,
	end: Vec3,
	route: Route,
	centerId: string,
	departureId: string,
	targetId: string,
	samples: number
): PathGeometry | null {
	const span = sub(end, start);
	if (!(norm(span) > 0)) return null;

	// Nothing to slow down for at a flyby, so the drive never flips and the
	// crossing is one arc; a coast between burns is the other shape change,
	// and both are read back off the legs.
	const flips = route.legs.some((leg) => leg.kind === 'brake');
	const boostDays = route.legs.find((leg) => leg.kind === 'boost')?.days ?? route.tofDays;
	const coastDays = route.legs.find((leg) => leg.kind === 'cruise')?.days ?? 0;
	const half = Math.max(2, Math.round(samples / 2));

	/**
	 * A stretch of the line, sampled evenly along it — *not* evenly in time,
	 * since a drive covers ground as ½at² and crawls at the start of a burn.
	 * `timeFraction` turns a sample's place on the line into the fraction of the
	 * stretch's time it's reached at, which the dates are built from.
	 */
	const line = (
		fromT: number,
		toT: number,
		count: number,
		fromJd: number,
		toJd: number,
		timeFraction: (along: number) => number
	): { points: Vec3[]; jds: number[] } => {
		const points: Vec3[] = [];
		const jds: number[] = [];
		for (let i = 0; i < count; i++) {
			const along = i / (count - 1);
			points.push(add(start, scale(span, fromT + (toT - fromT) * along)));
			jds.push(fromJd + (toJd - fromJd) * timeFraction(along));
		}
		return { points, jds };
	};

	// Accelerating from rest, distance goes as time squared, so time is the
	// square root of distance. Braking runs the same backwards; a coast is even
	// in both.
	const accelerating = (along: number) => Math.sqrt(along);
	const braking = (along: number) => 1 - Math.sqrt(Math.max(0, 1 - along));
	const even = (along: number) => along;

	// Ground each stretch covers (½at² under thrust, vt coasting), in whatever
	// units `boostDays` is in — only the shares matter, so acceleration cancels
	// and is never needed here.
	const stretches: {
		kind: PathArcKind;
		reach: number;
		days: number;
		count: number;
		timeFraction: (along: number) => number;
	}[] = [
		{
			kind: 'boost',
			reach: (boostDays * boostDays) / 2,
			days: boostDays,
			count: flips ? half : samples,
			timeFraction: accelerating
		}
	];
	// Even in both space and time, so two points describe it exactly.
	if (coastDays > 0) {
		stretches.push({
			kind: 'cruise',
			reach: boostDays * coastDays,
			days: coastDays,
			count: 2,
			timeFraction: even
		});
	}
	if (flips) {
		stretches.push({
			kind: 'brake',
			reach: (boostDays * boostDays) / 2,
			days: boostDays,
			count: half,
			timeFraction: braking
		});
	}

	const reached = stretches.reduce((sum, stretch) => sum + stretch.reach, 0);
	if (!(reached > 0)) return null;

	const arcs: PathArc[] = [];
	let along = 0;
	let jd = route.departJd;
	for (const [index, stretch] of stretches.entries()) {
		// Pinned to the far end rather than accumulated, so rounding can't leave
		// the arc short of the body it arrives at.
		const last = index === stretches.length - 1;
		const toT = last ? 1 : along + stretch.reach / reached;
		const endJd = last ? route.arriveJd : jd + stretch.days;
		arcs.push({
			kind: stretch.kind,
			...line(along, toT, stretch.count, jd, endJd, stretch.timeFraction),
			startJd: jd,
			endJd
		});
		along = toT;
		jd = endJd;
	}

	return {
		centerId,
		arcs,
		stops: [
			{
				kind: 'departure',
				jd: route.departJd,
				r: start,
				bodyId: departureId,
				dvKms: dvAt(route, 'departure')
			},
			{
				kind: 'arrival',
				jd: route.arriveJd,
				r: end,
				bodyId: targetId,
				dvKms: dvAt(route, 'arrival')
			}
		],
		meeting: { bodyId: targetId, jd: route.arriveJd, r: end }
	};
}

/** The sample nearest an end of a crossing, km, and the ratio from one sample to
 *  the next one out. A passage takes over at a sample, so the samples crowd
 *  toward an end, down to below any orbit about it. */
const END_SAMPLE_KM = 100;
const END_SAMPLE_RATIO = 1.15;

/** How far outside a ring a line that stops at it ends, as a share of the radius. */
const RING_CLEARANCE = 1e-6;

/**
 * One end of a crossing between two systems, measured from its own star as an
 * end inside one system is. So the machinery of an end meets one star at a time,
 * and nothing near a far star is built from a far-away absolute.
 */
interface CrossingEnd {
	at: 'departure' | 'arrival';
	system: SystemEnd;
	/** The date of this end on the route. */
	jd: number;
	/** The hyperbola of a coast at this end. */
	conic: WellConic | null;
	/** Where the crossing starts or stops, km about the star. */
	innerKm: Vec3;
	/** From the star to the path's frame, km. */
	shiftKm: Vec3;
}

function crossingEnd(
	at: CrossingEnd['at'],
	system: SystemEnd,
	jd: number,
	conic: WellConic | null,
	options: PathOptions,
	standOffKm: Vec3
): CrossingEnd {
	const { centerKm, sunOffsetKm } = options;
	const star = starPlaceKm(system, jd);
	const placed = centerKm ? sub(star, centerKm) : star;
	// The kernel puts the star of a solar end, and no other, at the barycentre.
	const sun = norm(system.starKm) === 0 ? sunOffsetKm?.(jd) : null;
	return {
		at,
		system,
		jd,
		conic,
		innerKm: conic?.r ?? add(endOffsetKm(system, jd), standOffKm),
		shiftKm: sun ? add(placed, sun) : placed
	};
}

/**
 * A trip between two star systems, between its real ends: from the origin body
 * at departure to the target body at arrival, in the frame of the stars. Each
 * end then takes its orbit and its passage as a trip inside one system does.
 */
function crossingBetweenSystems(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	options: PathOptions
): { path: PathGeometry; endOrbits: EndOrbitPath[]; soiKm: Record<string, number> } | null {
	const { systems, samples = DEFAULT_SAMPLES, centerId } = options;
	if (!systems) return null;
	const shape = coastShape(route, systems.origin, systems.target);
	const line = shape ?? heldLine(systems.origin, systems.target, route);
	const from = crossingEnd(
		'departure',
		systems.origin,
		route.departJd,
		shape?.departure ?? null,
		options,
		line.originStandOffKm
	);
	const to = crossingEnd(
		'arrival',
		systems.target,
		route.arriveJd,
		shape?.arrival ?? null,
		options,
		line.targetStandOffKm
	);
	const count = Math.max(2, Math.round(samples / 2));
	const arcs = shape ? coastArcs(route, from, to, count) : heldArcs(route, from, to, count);
	if (!arcs || arcs.length === 0) return null;

	const first = arcs[0];
	const last = arcs[arcs.length - 1];
	const start = first.points[0];
	const end = last.points[last.points.length - 1];
	const path: PathGeometry = {
		centerId,
		arcs,
		stops: [
			{
				kind: 'departure',
				jd: route.departJd,
				r: start,
				bodyId: departure.id,
				dvKms: dvAt(route, 'departure')
			},
			{
				kind: 'arrival',
				jd: route.arriveJd,
				r: end,
				bodyId: target.id,
				dvKms: dvAt(route, 'arrival')
			}
		],
		meeting: { bodyId: target.id, jd: route.arriveJd, r: end }
	};

	const along = normalize(sub(end, start));
	const flown = arcCraftAt(arcs);
	const ends = {
		from: crossingSetting(from, route, first, along, flown),
		to: crossingSetting(to, route, last, along, flown)
	};
	const soiKm: Record<string, number> = {};
	for (const [body, { primaryMu }] of [
		[departure, ends.from],
		[target, ends.to]
	] as const) {
		const soi = sphereOfInfluenceKm(body, primaryMu, Math.abs(body.elements.a) * AU_KM);
		if (Number.isFinite(soi)) soiKm[body.id] = soi;
	}
	const endOrbits = orbitsAtEnds(departure, target, route, options, centerId, ends);
	return {
		path,
		endOrbits: arcs.length === 1 ? keepingTheArc(endOrbits, first.points.length) : endOrbits,
		soiKm
	};
}

/** The ends of a trip with one arc, whose two trims fall on it. Two ends that
 *  would leave no line between them give up their trims: a line drawn twice
 *  beats a trip with a hole. */
function keepingTheArc(endOrbits: EndOrbitPath[], count: number): EndOrbitPath[] {
	const from = endOrbits.find((end) => end.at === 'departure')?.trimFrom ?? 0;
	const to = endOrbits.find((end) => end.at === 'arrival')?.trimTo ?? count;
	if (to - from >= 2) return endOrbits;
	return endOrbits.map((end) => ({ ...end, trimFrom: 0, trimTo: count }));
}

/** What the end of a crossing gives the machinery of an end: everything measured
 *  from its star. `meeting` is the arc that reaches it. */
function crossingSetting(
	end: CrossingEnd,
	route: Route,
	meeting: PathArc,
	along: Vec3,
	flown: EndApproach['craftAt']
): EndSetting {
	const { system, conic, jd, shiftKm } = end;
	const arc = { ...meeting, points: meeting.points.map((point) => sub(point, shiftKm)) };
	const craftAt: EndApproach['craftAt'] = (date) => {
		const place = flown(date);
		return place && sub(place, shiftKm);
	};
	return {
		center: endOffsetKm(system, jd),
		arc,
		approach: crossingApproach(end, route, arc, along, craftAt),
		primaryMu: orbitStateAt(system, jd)?.mu ?? system.starMu ?? 0,
		shiftKm,
		star: system.atStar,
		plane: system.atStar ? starPlane(end, along) : undefined,
		trimAtOrbit: !conic
	};
}

/** How the craft meets the body at an end of a crossing, against that body. A
 *  coast at a star has none: its hyperbola is the crossing itself. */
function crossingApproach(
	end: CrossingEnd,
	route: Route,
	arc: PathArc,
	along: Vec3,
	craftAt: EndApproach['craftAt']
): EndApproach | undefined {
	const { at, system, conic, jd } = end;
	const outward = at === 'departure';
	const bodyAt = (date: number) => endOffsetKm(system, date);
	if (route.constantThrust != null) {
		return outward
			? heldLeaving(route, along, bodyAt, craftAt, true)
			: heldMeeting(route, arc, bodyAt, craftAt);
	}
	if (system.atStar) return undefined;
	const craftKms = conic
		? scale(conic.v, outward ? 1 : -1)
		: scale(along, route.interstellar!.cruiseKms);
	const body = orbitStateAt(system, jd);
	const excess = body ? sub(craftKms, body.v) : craftKms;
	const speed = outward ? route.vInfDepKms : route.vInfArrKms;
	return { vInf: scale(normalize(excess), speed), bodyAt, craftAt, jd };
}

/** The plane of an orbit at a star, and its low point. Nothing is invented: it is
 *  the plane of the hyperbola that reaches the orbit. A held drive has only a
 *  line, and any plane through a line serves. */
function starPlane({ at, conic }: CrossingEnd, along: Vec3): EndSetting['plane'] {
	const sense = at === 'departure' ? 1 : -1;
	if (!conic) return { normal: perpendicularTo(along), periapsis: scale(along, sense) };
	return {
		normal: normalize(cross(conic.r, scale(conic.v, sense))),
		periapsis: normalize(conic.r)
	};
}

/** Distances from the end of a line that a sample has to hold near it, km. */
function crowdedKms(stepKm: number): number[] {
	const kms: number[] = [];
	for (let km = END_SAMPLE_KM; km < stepKm; km *= END_SAMPLE_RATIO) kms.push(km);
	return kms;
}

/** Where to sample a line, km along it, ascending: `count` even steps, and the
 *  distances from each end that `nearStart` and `nearEnd` ask for. */
function lineKms(
	lengthKm: number,
	count: number,
	nearStart: readonly number[],
	nearEnd: readonly number[]
): number[] {
	const kms = [...nearStart, ...nearEnd.map((km) => lengthKm - km)]
		.filter((km) => km > 0 && km < lengthKm)
		.concat(Array.from({ length: count }, (_, i) => (lengthKm * i) / (count - 1)))
		.sort((a, b) => a - b);
	return kms.filter((km, i) => i === 0 || i === kms.length - 1 || km > kms[i - 1]);
}

/** How far from the body a line that stops at an end's orbit stops, km. The line
 *  needs a sample there, or it ends a step short of the ring. Zero with no orbit. */
function ringKm({ at, system }: CrossingEnd, route: Route): number {
	const outward = at === 'departure';
	const held = (outward ? orbitLeft : orbitReached)(system.body, route, system.atStar);
	return held ? held.orbit.rPeriKm * (1 + RING_CLEARANCE) : 0;
}

/**
 * The part of a held line outside the rings at its ends, km along it. The line stops
 * at a ring at a star, because an offer draws its whole arc and no line reaches the
 * centre of a star. At a planet a passage takes over, so the line goes on and the
 * trim of the end stops it, unless the ring is wider than the stretch next to it.
 * Rings that leave no line each give up the same share.
 */
function clearOfRings(
	stretches: readonly CrossingStretch[],
	from: CrossingEnd,
	to: CrossingEnd,
	route: Route
): { startKm: number; stopKm: number } {
	const first = stretches[0];
	const last = stretches[stretches.length - 1];
	const totalKm = last.toKm;
	const fromRingKm = ringKm(from, route);
	const toRingKm = ringKm(to, route);
	const ringsKm = fromRingKm + toRingKm;
	if (ringsKm >= totalKm) {
		const share = totalKm / 2 / ringsKm;
		return { startKm: fromRingKm * share, stopKm: totalKm - toRingKm * share };
	}
	const cutsStart = from.system.atStar || fromRingKm >= first.toKm;
	const cutsStop = to.system.atStar || toRingKm >= totalKm - last.fromKm;
	return {
		startKm: cutsStart ? fromRingKm : 0,
		stopKm: cutsStop ? totalKm - toRingKm : totalKm
	};
}

/**
 * The stretches of a held drive, on the straight line between the two ends. Each
 * takes its dates from the motion of the kernel along it, which is relativistic.
 * The arcs end on the dates of their legs, so that they agree with the timeline. A
 * line cut short by a ring keeps the date of its end, so the arcs span the trip.
 */
function heldArcs(
	route: Route,
	from: CrossingEnd,
	to: CrossingEnd,
	count: number
): PathArc[] | null {
	const crossing = route.interstellar;
	const stretches = crossingStretches(route);
	if (!crossing || !stretches || !(crossing.distanceKm > 0)) return null;
	const start = add(from.innerKm, from.shiftKm);
	const end = add(to.innerKm, to.shiftKm);
	const span = sub(end, start);
	const totalKm = crossing.distanceKm;
	const at = (km: number): Vec3 =>
		km <= 0 ? start : km >= totalKm ? end : add(start, scale(span, km / totalKm));

	const spans: { startJd: number; endJd: number }[] = [];
	let jd = route.departJd;
	for (const leg of route.legs) {
		if (leg.kind === 'boost' || leg.kind === 'cruise' || leg.kind === 'brake') {
			spans.push({ startJd: jd, endJd: jd + leg.days });
		}
		jd += leg.days;
	}
	if (spans.length !== stretches.length) return null;

	const fromRingKm = ringKm(from, route);
	const toRingKm = ringKm(to, route);
	const { startKm, stopKm } = clearOfRings(stretches, from, to, route);
	const kept = stretches
		.map((stretch, index) => ({
			...stretch,
			...spans[index],
			fromKm: Math.max(stretch.fromKm, startKm),
			toKm: Math.min(stretch.toKm, stopKm)
		}))
		.filter((stretch) => stretch.toKm > stretch.fromKm);
	kept[0].startJd = route.departJd;
	kept[kept.length - 1].endJd = route.arriveJd;

	const elapsedDays = (km: number): number => crossingElapsed(route, km)?.days ?? 0;
	// A flyby has no end orbit, so nothing takes over from the last stretch.
	const stops = route.arrivalMode !== 'flyby';
	return kept.map(({ kind, fromKm, toKm, startJd, endJd }, index) => {
		const lengthKm = toKm - fromKm;
		const crowd = crowdedKms(lengthKm / (count - 1));
		const kms = lineKms(
			lengthKm,
			count,
			index === 0 ? [...crowd, fromRingKm - fromKm] : [],
			index === kept.length - 1 && stops ? [...crowd, toRingKm - (totalKm - toKm)] : []
		).map((km) => fromKm + km);
		const lastIndex = kms.length - 1;
		kms[lastIndex] = toKm;
		return {
			kind,
			points: kms.map(at),
			jds: kms.map((km, i) =>
				i === 0 ? startJd : i === lastIndex ? endJd : route.departJd + elapsedDays(km)
			),
			startJd,
			endJd,
			middle: at((fromKm + toKm) / 2)
		};
	});
}

/**
 * The times to sample a hyperbola at, s from its inner end, ascending. Even steps
 * of true anomaly hold the bend, and even steps of hyperbolic anomaly hold the
 * long straight part and a path that runs nearly through the star. Steps of radius
 * cannot serve, because the radius can fall before it rises. `crowd` adds what a
 * passage from a body at the inner end needs.
 */
function wellSeconds(conic: WellConic, count: number, crowd: boolean): number[] {
	const { r, v, speedKms, seconds, joinKm, starKm } = conic;
	const { e, latusKm, anomalyAt, secondsBetween } = hyperbolaThrough(conic, speedKms);
	const rKm = norm(r);
	const toKm = norm(sub(joinKm, starKm));
	const sense = Math.sign(dot(r, v));

	const trueAt = (km: number) => Math.acos(Math.max(-1, Math.min(1, (latusKm / km - 1) / e)));
	const fromH = sense * anomalyAt(rKm);
	const toH = anomalyAt(toKm);
	const fromNu = sense * trueAt(rKm);
	const toNu = trueAt(toKm);

	const times: number[] = [];
	for (let i = 1; i < count - 1; i++) {
		const part = i / (count - 1);
		times.push(secondsBetween(fromH, fromH + (toH - fromH) * part));
		times.push(secondsBetween(fromH, hyperbolicAnomaly(e, fromNu + (toNu - fromNu) * part)));
	}
	const inside = times.filter((time) => time > 0 && time < seconds).sort((a, b) => a - b);
	const speed = norm(v);
	const near = crowd ? crowdedKms(speed * (inside[0] ?? seconds)).map((km) => km / speed) : [];
	return [0, ...near, ...inside, seconds];
}

/**
 * A hyperbola of a coast as an arc, in flight order. Undefined where an end has
 * none to draw. Null where one will not settle, since a gap in it could not be
 * drawn across honestly.
 */
function wellArc(end: CrossingEnd, count: number): PathArc | null | undefined {
	const { at, conic, jd, shiftKm } = end;
	if (!conic || !(conic.seconds > 0)) return undefined;
	const { r, v, mu } = conic;
	const outward = at === 'departure';
	const seconds = wellSeconds(conic, count, !end.system.atStar);
	const points: Vec3[] = [];
	for (const time of seconds) {
		const place = time > 0 ? propagateState(r, v, time, mu) : r;
		if (!place) return null;
		points.push(add(place, shiftKm));
	}
	const jds = seconds.map((time) => jd + ((outward ? 1 : -1) * time) / SEC_PER_DAY);
	if (!outward) {
		points.reverse();
		jds.reverse();
	}
	return { kind: 'cruise', points, jds, startJd: jds[0], endJd: jds[jds.length - 1] };
}

/**
 * A coast: a hyperbola about each star, where it has one, and the line between
 * them. The whole of it is one cruise leg of the route, and the arcs together
 * span that leg's dates.
 */
function coastArcs(
	route: Route,
	from: CrossingEnd,
	to: CrossingEnd,
	count: number
): PathArc[] | null {
	const out = wellArc(from, count);
	const back = wellArc(to, count);
	if (out === null || back === null) return null;

	const start = out ? out.points[out.points.length - 1] : add(from.innerKm, from.shiftKm);
	const stop = back ? back.points[0] : add(to.innerKm, to.shiftKm);
	const startJd = out?.endJd ?? route.departJd;
	const endJd = back?.startJd ?? route.arriveJd;
	const span = sub(stop, start);
	const lengthKm = norm(span);
	if (!(lengthKm > 0)) return [out, back].filter((arc) => arc !== undefined);

	// The line only reaches an end that has no hyperbola to take it there.
	const crowd = crowdedKms(lengthKm / (count - 1));
	const kms = lineKms(lengthKm, count, out ? [] : crowd, back ? [] : crowd);
	const lastIndex = kms.length - 1;
	const line: PathArc = {
		kind: 'cruise',
		points: kms.map((km, i) => (i === lastIndex ? stop : add(start, scale(span, km / lengthKm)))),
		jds: kms.map((km, i) =>
			i === lastIndex ? endJd : startJd + ((endJd - startJd) * km) / lengthKm
		),
		startJd,
		endJd,
		middle: add(start, scale(span, 0.5))
	};
	return [out, line, back].filter((arc) => arc !== undefined);
}

/**
 * A trip between a body and one of its own satellites. Pricing fixes the arc's
 * energy and two radii but not its plane. The drawing needs one, so it takes the
 * satellite's own plane. The arc leaves the priced orbit at its low point and
 * climbs to the satellite where it is.
 */
function systemPath(
	departure: TravelBody,
	target: TravelBody,
	route: Route,
	centerId: string,
	systemPrimary: 'departure' | 'target',
	samples: number
): PathGeometry | null {
	const outbound = systemPrimary === 'departure';
	const primary = outbound ? departure : target;
	const satellite = outbound ? target : departure;
	// The satellite's distance is read at the end of the trip it is at, matching
	// how the route was priced.
	const meetJd = outbound ? route.arriveJd : route.departJd;
	const state = relativeState(satellite, primary, meetJd);
	if (!state) return null;

	const rFar = norm(state.r);
	const rNear = primaryEndOrbit(primary, outbound, route).rPeriKm;
	if (!(rFar > 0) || !(rNear > 0)) return null;

	const meeting = {
		bodyId: target.id,
		jd: route.arriveJd,
		r: outbound ? state.r : ([0, 0, 0] as Vec3)
	};
	const departureStop: PathStop = {
		kind: 'departure',
		jd: route.departJd,
		r: outbound ? scale(normalize(state.r), rNear) : state.r,
		bodyId: departure.id,
		dvKms: dvAt(route, 'departure')
	};
	const arrivalStop: PathStop = {
		kind: 'arrival',
		jd: route.arriveJd,
		r: outbound ? state.r : scale(normalize(state.r), rNear),
		bodyId: target.id,
		dvKms: dvAt(route, 'arrival')
	};

	if (route.constantThrust != null) {
		// A held drive has no transfer ellipse. It crosses straight between the
		// priced orbit and the satellite.
		const near = scale(normalize(state.r), rNear);
		return straightCrossing(
			outbound ? near : state.r,
			outbound ? state.r : near,
			route,
			centerId,
			departure.id,
			target.id,
			samples
		);
	}

	const arc = solveRadialArc(primary.mu, rNear, rFar, route.tofDays);
	if (!arc) return null;

	// The plane is the satellite's, and the arc's far end is where it is.
	const normal = normalize(cross(state.r, state.v));
	if (!(norm(normal) > 0)) return null;
	const sampled = radialArcSamples(
		arc,
		rNear,
		rFar,
		normalize(state.r),
		normal,
		route,
		outbound,
		samples
	);
	if (!sampled) return null;

	// A stop is an arc end. A parking orbit keeps its stop on the satellite's
	// bearing, because a gap of two parking radii at most does not show on the arc.
	const nearStop = outbound ? departureStop : arrivalStop;
	if (rNear !== parkingRadiusKm(primary)) {
		nearStop.r = sampled.points[outbound ? 0 : sampled.points.length - 1];
	}

	return {
		centerId,
		arcs: [{ ...sampled, kind: 'cruise', startJd: route.departJd, endJd: route.arriveJd }],
		stops: [departureStop, arrivalStop],
		meeting
	};
}

/**
 * Sample a radial arc from its periapsis out to `rFarKm`, and date every point.
 *
 * The conic is placed by its far end: periapsis sits behind `farDir` by the
 * true anomaly the arc reaches it at, in the plane `normal` describes. Read
 * outbound the points run from periapsis outwards, and inbound they are the
 * same arc reversed — the way home is the way out flown backwards.
 */
function radialArcSamples(
	arc: RadialArc,
	rNearKm: number,
	rFarKm: number,
	farDir: Vec3,
	normal: Vec3,
	route: Route,
	outbound: boolean,
	samples: number = DEFAULT_SAMPLES
): { points: Vec3[]; jds: number[] } | null {
	const a = 1 / arc.inverseAKm;
	const e = 1 - rNearKm * arc.inverseAKm;
	const p = a * (1 - e * e);
	if (!isFinite(p) || !(p > 0)) return null;

	// True anomaly where the arc reaches the far radius, from the conic equation.
	const cosNu = (p / rFarKm - 1) / (e || 1e-12);
	const nuFar = Math.acos(Math.max(-1, Math.min(1, cosNu)));
	if (!isFinite(nuFar)) return null;

	// Rotate `farDir` back by nuFar about the normal (Rodrigues, on unit vectors).
	const cosBack = Math.cos(-nuFar);
	const sinBack = Math.sin(-nuFar);
	const periapsis = normalize(
		add(
			add(scale(farDir, cosBack), scale(cross(normal, farDir), sinBack)),
			scale(normal, dot(normal, farDir) * (1 - cosBack))
		)
	);
	return sweepSamples(
		e,
		p,
		nuFar,
		periapsis,
		normalize(cross(normal, periapsis)),
		route,
		outbound,
		samples
	);
}

/**
 * The arc of a trip between two orbits about one body.
 *
 * Drawn in the body's own equator: the pricing charges a named plane's turn,
 * but no node is tracked, so the one plane the drawing can honestly claim is
 * the one the body itself turns in. Where the two orbits already meet there is
 * no arc to draw at all, and what is drawn is the half turn the craft coasts
 * to reach the burn.
 */
function orbitChangePath(
	body: TravelBody,
	route: Route,
	centerId: string,
	samples: number
): PathGeometry | null {
	const ends = route.orbitChange;
	if (!ends) return null;

	// The body's equator where its pole is published, the ecliptic where it is
	// not: an unstated pole is not a claim that the orbit lies anywhere else.
	const pole = normalize(body.poleEcliptic ?? ([0, 0, 1] as Vec3));
	if (!(norm(pole) > 0)) return null;
	// Nothing in the model fixes a longitude, so the node line goes wherever the
	// axes put it: every trip draws the same shape whichever way round it lies.
	const nodeLine = normalize(cross(pole, Math.abs(pole[0]) < 0.9 ? [1, 0, 0] : [0, 1, 0]));
	// The arc lies in the plane the trip is priced as flying — the departure's,
	// which for a launch is the plane the ascent climbs into. Only a trip that
	// turns is flown in two planes, and it turns at the far end.
	const normal = planeAboutNode(pole, nodeLine, ends.arcIncDeg ?? 0);

	// Where the arc is pinned. A turn can only be made where the two planes cross,
	// so a trip that turns ends on the node line whatever else it wanted.
	//
	// Staying in one plane, the arc has a single rotation to spend and one of its
	// ends gets it. It goes to whichever orbit says where its low point sits,
	// since that is the end with something to lose: the other is free to meet the
	// arc wherever it arrives. The arrival is asked first, both because it is the
	// orbit the trip is for and because it is where the picture is read.
	const joinApsis = ends.climb ? 'apoapsis' : 'periapsis';
	const startApsis = ends.climb ? 'periapsis' : 'apoapsis';
	const anchor: Anchor =
		ends.turnDeg > 0
			? { dir: nodeLine, at: 'last' }
			: namesArgPeri(ends.to) || !namesArgPeri(ends.from)
				? { dir: apsisDirection(ends.to, normal, nodeLine, joinApsis), at: 'last' }
				: { dir: apsisDirection(ends.from, normal, nodeLine, startApsis), at: 'first' };

	const rNear = Math.min(ends.rFromKm, ends.rToKm);
	const rFar = Math.max(ends.rFromKm, ends.rToKm);
	const sampled = ends.singleBurn
		? sweepAnchored(
				eccentricityOf(ends.from),
				semiLatusRectumOf(ends.from),
				Math.PI,
				normal,
				anchor,
				route,
				true,
				samples
			)
		: sweepFromArc(body, rNear, rFar, normal, anchor, route, ends.climb, samples);
	if (!sampled) return null;

	const { points, jds } = sampled;
	const stops: PathStop[] = [
		{
			kind: 'departure',
			jd: route.departJd,
			r: points[0],
			bodyId: body.id,
			dvKms: dvAt(route, 'departure')
		},
		{
			kind: 'arrival',
			jd: route.arriveJd,
			r: points[points.length - 1],
			bodyId: body.id,
			dvKms: dvAt(route, 'arrival')
		}
	];
	return {
		centerId,
		arcs: [{ kind: 'cruise', points, jds, startJd: route.departJd, endJd: route.arriveJd }],
		stops,
		// The destination is the body the whole trip is measured from, so it never
		// moves under the arc: the meeting is at its centre.
		meeting: { bodyId: body.id, jd: route.arriveJd, r: [0, 0, 0] as Vec3 }
	};
}

/** Eccentricity and semi-latus rectum of a named orbit — the two numbers a
 *  sweep needs, from the two radii an end is described by. */
function eccentricityOf(orbit: EndOrbit): number {
	const sum = orbit.rApoKm + orbit.rPeriKm;
	return sum > 0 ? (orbit.rApoKm - orbit.rPeriKm) / sum : 0;
}

function semiLatusRectumOf(orbit: EndOrbit): number {
	const sum = orbit.rApoKm + orbit.rPeriKm;
	return sum > 0 ? (2 * orbit.rApoKm * orbit.rPeriKm) / sum : 0;
}

/** The transfer ellipse between two radii about one body, sampled in a plane
 *  that nothing else fixes. Climbing it runs outwards; coming down it is the
 *  same arc read backwards. */
function sweepFromArc(
	body: TravelBody,
	rNearKm: number,
	rFarKm: number,
	normal: Vec3,
	anchor: Anchor,
	route: Route,
	climb: boolean,
	samples: number
): { points: Vec3[]; jds: number[] } | null {
	const arc = solveRadialArc(body.mu, rNearKm, rFarKm, route.tofDays);
	if (!arc) return null;
	const a = 1 / arc.inverseAKm;
	const e = 1 - rNearKm * arc.inverseAKm;
	const p = a * (1 - e * e);
	if (!isFinite(p) || !(p > 0)) return null;
	const cosNu = (p / rFarKm - 1) / (e || 1e-12);
	const nuFar = Math.acos(Math.max(-1, Math.min(1, cosNu)));
	if (!isFinite(nuFar)) return null;
	return sweepAnchored(e, p, nuFar, normal, anchor, route, climb, samples);
}

/** The end of a sweep that is pinned to a direction, and which end it is in
 *  flight order. The other end lands wherever the shape then puts it. */
interface Anchor {
	dir: Vec3;
	at: 'first' | 'last';
}

/**
 * The same sweep, turned in its plane so that the anchored sample lands along
 * `anchor.dir` — the point the arc shares with the orbit that fixed it.
 *
 * Which true anomaly that sample sits at is the whole of the arithmetic:
 * climbing, the sweep runs from its low point out to `nuEnd`; coming down it is
 * the same sweep read backwards, so the ends swap.
 */
function sweepAnchored(
	e: number,
	p: number,
	nuEnd: number,
	normal: Vec3,
	anchor: Anchor,
	route: Route,
	outbound: boolean,
	samples: number
): { points: Vec3[]; jds: number[] } | null {
	const first = outbound ? 0 : nuEnd;
	const nuAnchor = anchor.at === 'first' ? first : outbound ? nuEnd : 0;
	const periapsis = normalize(rotateAbout(anchor.dir, normal, -nuAnchor));
	return sweepSamples(
		e,
		p,
		nuEnd,
		periapsis,
		normalize(cross(normal, periapsis)),
		route,
		outbound,
		samples
	);
}

/** Which way an orbit's apsis points, given the plane it is flown in and where
 *  that plane crosses the equator. An argument of periapsis measures from the
 *  ascending node; without one the low point sits on the node itself. */
function apsisDirection(
	orbit: EndOrbit,
	normal: Vec3,
	ascendingNode: Vec3,
	apsis: 'periapsis' | 'apoapsis'
): Vec3 {
	const arg = (orbit.argPeriDeg ?? 0) * (Math.PI / 180);
	const peri = normalize(rotateAbout(ascendingNode, normal, arg));
	return apsis === 'periapsis' ? peri : scale(peri, -1);
}

/**
 * Points and dates along a conic, from its periapsis through `nuEnd` of true
 * anomaly. `outbound` reads it away from the body; false reads the same sweep
 * backwards, which is the way home.
 */
function sweepSamples(
	e: number,
	p: number,
	nuEnd: number,
	periapsis: Vec3,
	inPlane: Vec3,
	route: Route,
	outbound: boolean,
	samples: number
): { points: Vec3[]; jds: number[] } | null {
	const points: Vec3[] = [];
	// Time from periapsis to each sample, recovering dates from a sweep taken
	// evenly in angle rather than time (Kepler's equation; units cancel below).
	const sincePeriapsis: number[] = [];
	for (let i = 0; i < samples; i++) {
		const nu = (nuEnd * i) / (samples - 1);
		const radius = p / (1 + e * Math.cos(nu));
		if (!isFinite(radius) || radius <= 0) return null;
		points.push(scale(add(scale(periapsis, Math.cos(nu)), scale(inPlane, Math.sin(nu))), radius));
		const anomaly =
			2 * Math.atan2(Math.sqrt(1 - e) * Math.sin(nu / 2), Math.sqrt(1 + e) * Math.cos(nu / 2));
		sincePeriapsis.push(anomaly - e * Math.sin(anomaly));
	}

	// Scaled to the flight time the route was solved for rather than to a period
	// derived here, so the ends land exactly on the two dates it names.
	const sweep = sincePeriapsis[samples - 1];
	const elapsed = sincePeriapsis.map((mean) =>
		sweep > 0 && isFinite(sweep) ? (route.tofDays * mean) / sweep : 0
	);
	const jds = outbound
		? elapsed.map((days) => route.departJd + days)
		: elapsed.map((days) => route.arriveJd - days).reverse();
	if (!outbound) points.reverse();
	return { points, jds };
}
