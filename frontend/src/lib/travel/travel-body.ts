/**
 * Turning what the app already knows about a body into what the trajectory
 * kernel needs.
 *
 * The one subtlety is which orbit to hand over. A transfer is between two
 * *heliocentric* orbits, but Earth's own elements describe its motion about
 * the Earth-Moon barycentre, not the Sun. So the elements come from the
 * body's heliocentric ancestor, while mass, radius and atmosphere — every
 * quantity the departure and arrival burns are priced against — come from the
 * body itself.
 */

import { Vector3 } from 'three';
import { naifId } from '#lib/constants.ts';
import type { BodyData } from '#lib/types/objects.ts';
import type { GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
import { getAtmosphereParams } from '#lib/fetch/atmospheres.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { getGmKm3s2, nutPrecFor } from '#lib/fetch/systems-global.ts';
import { bodyQuaternion, type NutPrec, type Orientation } from '#lib/math/orientation.ts';
import { dateToJD } from '#lib/time/jd.ts';
import {
	estimateMu,
	GM_SUN_KM3_S2,
	muFromElements,
	type TravelBody,
	type Well
} from '#lib/math/travel/index.ts';
import { AU_KM } from '#lib/math/units.ts';
import { systemOf } from '#lib/state/nav-end.ts';
import type { Vec3 } from '#lib/math/travel/vec3.ts';

const DEG2RAD = Math.PI / 180;
const SEC_PER_DAY = 86400;

/** How fast the body turns, rad/s, sign dropped — a retrograde spin is still a
 *  free ride, taken the other way round. */
function spinRadPerSec(orientation: Orientation | undefined): number | undefined {
	if (!orientation) return undefined;
	const rate = (Math.abs(orientation.w1) * DEG2RAD) / SEC_PER_DAY;
	return rate > 0 ? rate : undefined;
}

/** The body's north pole as a unit vector in ecliptic J2000 axes. Taken from
 *  the same quaternion the globe is drawn with, so the equator the kernel
 *  measures against is the one the map shows. Read today, as the map mostly
 *  draws it: with its nutation terms Triton's pole turns 5° from J2000 to 2026. */
function poleEcliptic(
	orientation: Orientation | undefined,
	nutPrec: NutPrec | undefined
): Vec3 | undefined {
	if (!orientation) return undefined;
	const jd = dateToJD(new Date());
	const p = new Vector3(0, 1, 0).applyQuaternion(bodyQuaternion(orientation, jd, nutPrec));
	// Scene axes back to ecliptic: the inverse of `eclipticToScene`.
	return [p.x, -p.z, p.y];
}

/** NAIF ids at or below this are the Sun and the planetary barycentres. */
const SUN_ID = 10;
const SSB_ID = 0;
const SUN_OBJECT_ID = `naif-${SUN_ID}`;
const SSB_OBJECT_ID = `naif-${SSB_ID}`;

/** True for the Sun or the solar-system barycentre — the roots of the walk. */
export function isHeliocentricRoot(objectId: string): boolean {
	const id = naifId(objectId);
	return id === SUN_ID || id === SSB_ID;
}

/** How the walk finds a parent. A function rather than a map, since the bodies
 *  a trip needs come from several places — the scene's own index, and the
 *  catalogue for anything it never loaded. */
export type BodyLookup = (id: string) => BodyData | null | undefined;

/** The lookup a plain map makes. */
export function lookupIn(bodiesById: ReadonlyMap<string, BodyData>): BodyLookup {
	return (id) => bodiesById.get(id);
}

/** How many links up the chain to follow. Real chains are three or four; the
 *  cap only guards against a cycle in malformed data. */
const MAX_HOPS = 8;

/** The ancestor whose orbit is about the Sun: Earth resolves to the Earth-Moon
 *  barycentre, Europa to the Jupiter barycentre, an asteroid to itself. Null
 *  when the chain can't be walked — a body whose parent the lookup can't
 *  produce has no heliocentric orbit we can name. */
export function heliocentricAncestor(body: BodyData, lookup: BodyLookup): BodyData | null {
	const chain = ancestry(body, lookup);
	return chain ? chain[chain.length - 1] : null;
}

/**
 * Levels that are a reading at the surface, whatever shape that surface is
 * given. Mirrors `_DATUM_OF_LEVEL` in the exporter's atmosphere module — Earth
 * quotes sea level and Mars the areoid, and both are the ground.
 *
 * `one_bar` and `cloud_top` are deliberately absent: they're levels inside an
 * envelope with no surface under them, so the giants have no ground to ascend
 * from or land on however their pressure is quoted. What they do have is an
 * atmosphere, which `hasAtmosphere` carries separately.
 */
const SURFACE_LEVELS: ReadonlySet<string> = new Set(['surface', 'sea_level', 'areoid']);

/** Surface pressure in bar, or undefined when there is no reading at a surface. */
function surfacePressureBar(detail: GlobalObjectData | null): number | undefined {
	const pressure = detail?.atmosphere?.pressure;
	if (!pressure) return undefined;
	if (!SURFACE_LEVELS.has(pressure.level)) return undefined;
	if (!Number.isFinite(pressure.pa) || pressure.pa <= 0) return undefined;
	return pressure.pa / 1e5;
}

/** Whether any envelope at all has been detected — Mercury's exosphere counts.
 *  Not the braking-pass question, which `aeroPressurePa` answers from the
 *  measured pressure: this one only marks that an envelope exists, telling a
 *  gas giant apart from an airless body. A body whose detail never loaded
 *  reports nothing rather than no. */
export function hasAtmosphere(detail: GlobalObjectData | null): boolean | undefined {
	const pressure = detail?.atmosphere?.pressure;
	if (!pressure) return undefined;
	return Number.isFinite(pressure.pa) && pressure.pa > 0;
}

/**
 * Pressure of the envelope at the level the body's radius names — the surface,
 * or the 1 bar datum on a giant — in Pa. What a braking pass is judged and
 * priced against, so it reports nothing for readings that aren't an envelope
 * to fly through: an upper limit (Mercury's, for instance) is a non-detection
 * dressed as a number, and a stellar photosphere has no top to skim and come
 * back out of.
 */
export function aeroPressurePa(detail: GlobalObjectData | null): number | undefined {
	const atmosphere = detail?.atmosphere;
	const pressure = atmosphere?.pressure;
	if (!pressure || pressure.qualifier === 'upper_limit') return undefined;
	const structure = atmosphere.structure;
	if ((structure?.datum ?? pressure.level) === 'photosphere') return undefined;
	const pa = structure?.datum_pressure_pa ?? pressure.pa;
	return Number.isFinite(pa) && pa > 0 ? pa : undefined;
}

/**
 * Which orbit describes the body in the frame its trip is solved in: the one
 * about the Sun, or its own about whatever it goes round. A trip across the
 * solar system needs the first; a trip inside one system needs the second.
 */
export type OrbitChoice = 'heliocentric' | 'own';

/**
 * What a body's Hill sphere is measured against: the Sun, or the NAIF id of
 * the body it goes round. A barycentre is never the answer: the planet *of*
 * one — 399 in 3 — only wobbles about it and is really in orbit about the Sun,
 * while a moon in the same barycentre — 301 in 3 — is held by the planet
 * inside it. Reading "parent is a barycentre" as "this is a planet" gives the
 * Moon a heliocentric Hill radius twenty times too big, and with it a
 * stationary orbit it cannot hold.
 */
export function hillPrimaryOf(body: BodyData): 'sun' | number | null {
	const parentNaif = naifId(body.parentId);
	const bodyNaif = naifId(body.id);
	if (isHeliocentricRoot(body.parentId)) return 'sun';
	if (parentNaif === null) return null;
	const barycentre = parentNaif >= 1 && parentNaif <= 9;
	if (!barycentre) return parentNaif;
	return bodyNaif === parentNaif * 100 + 99 ? 'sun' : parentNaif * 100 + 99;
}

/** Hill radius from the orbit the body is on: its own about its planet for a
 *  moon, its heliocentric one for a planet, because a planet's orbit about its
 *  barycentre does not limit what it holds. The Sun goes round nothing, so it has
 *  none. Its row is a fit about the barycentre, and that gives a radius under its
 *  surface. */
function hillRadiusKm(body: BodyData, mu: number, lookup: BodyLookup): number | undefined {
	if (isHeliocentricRoot(body.id)) return undefined;
	const primary = hillPrimaryOf(body);
	if (primary === null) return undefined;
	const primaryMu = primary === 'sun' ? GM_SUN_KM3_S2 : getGmKm3s2(primary);
	// About the Sun it's the heliocentric orbit, not the wobble; about a planet
	// it's the body's own.
	const orbit = primary === 'sun' ? (heliocentricAncestor(body, lookup) ?? body) : body;
	return hillRadiusAboutKm(orbit, mu, primaryMu);
}

/** Hill radius, km, of a body of `mu` on `orbit` about a primary of
 *  `primaryMu`; undefined when one of them is unknown. */
export function hillRadiusAboutKm(
	orbit: Pick<BodyData, 'a' | 'e'>,
	mu: number,
	primaryMu: number | undefined
): number | undefined {
	const aKm = orbit.a * AU_KM;
	if (!primaryMu || !(primaryMu > 0) || !(aKm > 0) || !(mu > 0)) return undefined;
	const e = Number.isFinite(orbit.e) ? Math.min(Math.max(orbit.e, 0), 0.99) : 0;
	return aKm * (1 - e) * Math.cbrt(mu / (3 * primaryMu));
}

/** Build the kernel's view of `body`. `detail` is optional — without it the
 *  body is treated as airless, which only changes whether the arrival gets an
 *  aerocapture discount. Returns null when the body has no orbit of the
 *  requested kind. */
export function toTravelBody(
	body: BodyData,
	lookup: BodyLookup,
	detail: GlobalObjectData | null = null,
	orbit: OrbitChoice = 'heliocentric'
): TravelBody | null {
	const chain = orbit === 'own' ? [body] : ancestry(body, lookup);
	if (!chain) return null;
	const ancestor = chain[chain.length - 1];
	// Propagated years ahead, so the Sun-centred fit wins wherever one exists —
	// see `helioElements`. `own` orbits are already about the body they go round.
	const source = (orbit === 'own' ? undefined : ancestor.helioElements) ?? ancestor;

	const radiusKm = Number.isFinite(body.radiusKm) && body.radiusKm > 0 ? body.radiusKm : 1;
	const id = naifId(body.id);
	const measuredMu = id === null ? undefined : getGmKm3s2(id);
	const aeroPa = aeroPressurePa(detail);

	const travel: TravelBody = {
		id: body.id,
		// Most of the catalogue has no measured mass; an assumed density is close
		// enough that capture and landing stay in the right order of magnitude.
		mu: measuredMu && measuredMu > 0 ? measuredMu : estimateMu(radiusKm),
		muEstimated: !(measuredMu && measuredMu > 0),
		radiusKm,
		elements: {
			a: source.a,
			e: source.e,
			i: source.i,
			om: source.om,
			w: source.w,
			ma: source.ma,
			n: source.n,
			epoch: source.epoch,
			omDot: source.omDot,
			wDot: source.wDot,
			// A parabolic comet carries these instead of a/ma/n; without them the
			// propagator has nothing to work from and the body cannot be a trip end.
			q: source.q,
			tp: source.tp,
			equatorial: source.equatorial
		},
		surfacePressureBar: surfacePressureBar(detail),
		hasAtmosphere: hasAtmosphere(detail),
		aeroPressurePa: aeroPa,
		// The render pipeline's fitted scale height — the one per-body vertical
		// profile the app ships — so the kernel can put the pass where the density
		// is instead of at one Mars-calibrated altitude.
		aeroScaleHeightKm:
			aeroPa === undefined ? undefined : getAtmosphereParams(body.id)?.rayleighScaleHeightKm,
		aeroShellTopKm: aeroPa === undefined ? undefined : getAtmosphereParams(body.id)?.topAltitudeKm,
		spinRadPerSec: spinRadPerSec(detail?.orientation),
		poleEcliptic: poleEcliptic(detail?.orientation, nutPrecFor(body.id, detail?.nut_prec)),
		parentId: body.parentId
	};
	travel.hillKm = hillRadiusKm(body, travel.mu, lookup);
	travel.borrowedElements = straysFromElements(chain, travel);
	return travel;
}

/**
 * Whether the elements put the body somewhere it is not.
 *
 * Every body in a heliocentric plan flies on an ancestor's ellipse, so "the
 * elements are someone else's" can't be the test — a planet borrows its own
 * system barycentre, which for the Earth-Moon pair sits 4700 km from Earth's
 * centre, inside the planet. The body itself is the scale that decides: a
 * centre under the surface is close enough at any zoom a trip is drawn at,
 * while the Moon, Europa and Charon are whole orbits away from theirs.
 */
function straysFromElements(chain: readonly BodyData[], travel: TravelBody): boolean {
	// The farthest the body gets from the borrowed centre: every orbit on the way
	// up to it, each at its own apoapsis.
	const offsetKm = chain.slice(0, -1).reduce((sum, link) => sum + link.a * (1 + link.e) * AU_KM, 0);
	return offsetKm > travel.radiusKm;
}

/**
 * What kind of transfer a pair of ends needs, or why it has none.
 *
 * - `interstellar`: the ends are in the systems of two different stars. Each
 *   system is named by the scene id of its star (see {@link systemOf}).
 * - `heliocentric`: the ends go round the Sun in two different orbits. The arc
 *   goes round the Sun.
 * - `system`: one end is the body that the other end goes round. The arc is an
 *   ellipse from the orbit the trip names at that body, or else its parking orbit.
 *   `centralMu` is set at another star, whose body has no μ of its own until it
 *   is known here.
 * - `sibling`: both ends go round a third body, such as Io and Europa, or two
 *   planets of another star. The arc goes round that body.
 * - `orbit-change`: both ends are at one body. The arc joins two of its orbits
 *   and has no window.
 */
export type TransferPlan =
	| { kind: 'interstellar'; originSystem: string; targetSystem: string }
	| { kind: 'heliocentric' }
	| { kind: 'system'; primary: 'origin' | 'target'; centralMu?: number }
	| { kind: 'sibling'; centreId: string; centralMu: number }
	| { kind: 'orbit-change' }
	/** `bodyId` is what the trip cannot be priced without: an end with no orbit,
	 *  or the body of unknown mass that both ends go round. */
	| { kind: 'blocked'; reason: 'unknown-orbit' | 'unknown-primary'; bodyId: string };

/** How the kernel is pointed at a pair: which orbit describes each end, which
 *  end the arc goes round when one of them does, and μ of whatever it goes
 *  round. */
export interface TransferFrame {
	orbit: OrbitChoice;
	systemPrimary?: 'departure' | 'target';
	/** μ of the body the transfer orbits, km³/s². Absent means the Sun's. */
	centralMu?: number;
	/** Set when both ends are the same body — the arc joins two of its orbits. */
	orbitChange?: boolean;
}

const HELIOCENTRIC_FRAME: TransferFrame = { orbit: 'heliocentric' };

/** The frame a plan implies. A blocked or an interstellar plan never reaches a
 *  solve, so it takes the heliocentric frame. */
export function transferFrame(plan: TransferPlan | null): TransferFrame {
	if (plan?.kind === 'system') {
		const systemPrimary = plan.primary === 'origin' ? 'departure' : 'target';
		return { orbit: 'own', systemPrimary, centralMu: plan.centralMu };
	}
	if (plan?.kind === 'sibling') return { orbit: 'own', centralMu: plan.centralMu };
	if (plan?.kind === 'orbit-change') return { orbit: 'own', orbitChange: true };
	return HELIOCENTRIC_FRAME;
}

/**
 * The body a transfer's positions are measured from, for anything that has to
 * place them in the scene. Null when the plan has no frame at all.
 *
 * This is the frame the *elements* are in, which isn't always the body the
 * pricing calls its centre — get it wrong and the arc lands offset by however
 * far the two origins are apart, the better part of a million km for the Sun
 * and the barycentre. Two moons of one planet have the same story at their
 * shared barycentre.
 *
 * A heliocentric arc has two sets of elements and so two frames to agree on —
 * asking the origin alone would make the answer depend on which way round the
 * trip is read, silently drawing the other end a barycentre offset away.
 */
export function transferCenterId(
	plan: TransferPlan,
	origin: BodyData,
	target: BodyData,
	lookup: BodyLookup
): string | null {
	if (plan.kind === 'blocked') return null;
	// The places of the stars are about the barycentre. A trip that never
	// touches the solar system is drawn about the star it leaves.
	if (plan.kind === 'interstellar') {
		const solar = plan.originSystem === SUN_OBJECT_ID || plan.targetSystem === SUN_OBJECT_ID;
		return solar ? SSB_OBJECT_ID : plan.originSystem;
	}
	// One end is the centre, and `relativeState` differences the other against
	// it, so the positions come out about the body itself.
	if (plan.kind === 'system') return plan.primary === 'origin' ? origin.id : target.id;
	// Both ends are that centre.
	if (plan.kind === 'orbit-change') return origin.id;
	// Siblings keep their own elements, which are about the parent they share. A
	// planet of another star has that star as its parent.
	if (plan.kind === 'sibling') return origin.parentId;
	const from = heliocentricAncestor(origin, lookup);
	const to = heliocentricAncestor(target, lookup);
	if (!from || !to) return null;
	const fromCenter = heliocentricCenterOf(from);
	const toCenter = heliocentricCenterOf(to);
	if (fromCenter === toCenter) return fromCenter;
	// No anchor suits both — the solve already mixed two frames. Reconciling on
	// the barycentre would be possible (a body with `helioElements` still
	// carries its SSB fit) but is the worse trade: that fit is not an orbit at
	// all and walks millions of km per year, against the ~0.8M km the frame
	// offset costs. So the end with a real orbit keeps it, and the anchor
	// follows it to the Sun.
	reportMixedFrames(from, to);
	return SUN_OBJECT_ID;
}

/**
 * The body a heliocentric orbit's elements are actually measured from.
 *
 * Not `parentId`, which says where the body hangs in the scene tree rather
 * than where its elements were taken: the shipped perturbing asteroids are
 * filed under the barycentre to match their Chebyshev ephemeris, yet the
 * catalogue row the resolver falls back on describes them with SBDB's
 * Sun-centred orbit. Only the raw Chebyshev fit is genuinely barycentric, and
 * only until `helioElements` supersedes it — everything else already goes
 * round the Sun.
 */
function heliocentricCenterOf(ancestor: BodyData): string {
	const barycentricFit =
		ancestor.parentId === SSB_OBJECT_ID &&
		ancestor.orbitalSource === OrbitalSource.SPICE &&
		!ancestor.helioElements;
	return barycentricFit ? SSB_OBJECT_ID : SUN_OBJECT_ID;
}

/** Pairs already reported — the solve re-runs several times a second. */
const reportedMixedFrames = new Set<string>();

function reportMixedFrames(from: BodyData, to: BodyData): void {
	const key = `${from.id}>${to.id}`;
	if (reportedMixedFrames.has(key)) return;
	reportedMixedFrames.add(key);
	console.debug(
		`[travel] ${from.id} and ${to.id} carry elements in different frames — solving about the Sun.`
	);
}

/**
 * The body at the centre of a planetary barycentre, by the NAIF numbering the
 * export uses throughout: barycentre `naif-N` holds planet `naif-N99`. Null for
 * anything that is not one of the nine.
 */
function primaryBodyOf(barycentreId: string): string | null {
	const id = naifId(barycentreId);
	if (id === null || id < 1 || id > 9) return null;
	return `naif-${id}99`;
}

/** The body and every ancestor up to its heliocentric orbit, nearest first. */
function ancestry(body: BodyData, lookup: BodyLookup): BodyData[] | null {
	const chain: BodyData[] = [];
	let current = body;
	for (let hop = 0; hop < MAX_HOPS; hop++) {
		chain.push(current);
		if (isHeliocentricRoot(current.parentId)) return chain;
		const parent = lookup(current.parentId);
		if (!parent) return null;
		current = parent;
	}
	return null;
}

/**
 * The wells between a body and the Sun, the outermost first: Earth's for the
 * Moon, none for a planet. A barycentre is not a well, so each one is the body
 * that `hillPrimaryOf` names. Null when the chain cannot be walked.
 */
export function wellsAbove(body: BodyData, lookup: BodyLookup): Well[] | null {
	const chain = ancestry(body, lookup);
	if (!chain) return null;
	const wells: Well[] = [];
	for (const link of chain) {
		const primary = hillPrimaryOf(link);
		if (primary === 'sun') continue;
		const centreId = primary === null ? link.parentId : `naif-${primary}`;
		wells.unshift({ mu: centralMuFor(centreId, link), radiusKm: link.a * AU_KM });
	}
	return wells;
}

/** Bodies already reported. The search exclusions ask about every body in the
 *  scene on every render, and the answer does not change between them. */
const reportedUnwalkable = new Set<string>();

function reportUnwalkableChain(id: string): void {
	if (reportedUnwalkable.has(id)) return;
	reportedUnwalkable.add(id);
	console.debug(`[travel] no heliocentric ancestor for ${id}`);
}

/**
 * The plan of a trip inside the system of another star. The catalogue has no moons
 * of other stars, so each end is the star or goes round it. μ is `starMu`, or else
 * Kepler's third law on a planet's own orbit. A planet with no period has no state
 * to fly to, however its place is known.
 */
function planAtStar(
	origin: BodyData,
	target: BodyData,
	star: string,
	starMu: number | null | undefined
): TransferPlan {
	const planets = [origin, target].filter((body) => body.id !== star);
	const unplaced = planets.find((planet) => !(planet.n > 0));
	if (unplaced) return { kind: 'blocked', reason: 'unknown-orbit', bodyId: unplaced.id };
	const centralMu = starMu && starMu > 0 ? starMu : muFromElements(planets[0]);
	if (origin.id === star) return { kind: 'system', primary: 'origin', centralMu };
	if (target.id === star) return { kind: 'system', primary: 'target', centralMu };
	return { kind: 'sibling', centreId: star, centralMu };
}

/** `starMu` is μ of the star of a trip inside the system of another star, where
 *  the mass is known. The bodies in `lookup` stop at the Sun, and such a star has
 *  no row there. */
export function transferPlan(
	origin: BodyData,
	target: BodyData,
	lookup: BodyLookup,
	starMu?: number | null
): TransferPlan {
	const originSystem = systemOf(origin.id);
	const targetSystem = systemOf(target.id);
	if (originSystem !== targetSystem) return { kind: 'interstellar', originSystem, targetSystem };
	// One body, both ends: nothing to cross, so the ends themselves are the trip.
	if (origin.id === target.id) return { kind: 'orbit-change' };
	if (originSystem !== SUN_OBJECT_ID) return planAtStar(origin, target, originSystem, starMu);
	const from = ancestry(origin, lookup);
	const to = ancestry(target, lookup);
	if (!from || !to) {
		const bodyId = (from ? target : origin).id;
		reportUnwalkableChain(bodyId);
		return { kind: 'blocked', reason: 'unknown-orbit', bodyId };
	}
	if (from[from.length - 1].id !== to[to.length - 1].id) return { kind: 'heliocentric' };

	// One system: the transfer is about the nearest body both ends go round —
	// either one of them, or, meeting at a barycentre, the planet inside it.
	const shared = new Set(to.map((b) => b.id));
	const meeting = from.find((b) => shared.has(b.id));
	if (!meeting) return { kind: 'blocked', reason: 'unknown-primary', bodyId: from.at(-1)!.id };
	const centre =
		meeting.id === origin.id || meeting.id === target.id
			? meeting.id
			: (primaryBodyOf(meeting.id) ?? meeting.id);
	if (centre === origin.id) return { kind: 'system', primary: 'origin' };
	if (centre === target.id) return { kind: 'system', primary: 'target' };

	// Siblings: both ends orbit the centre, so their elements already share a
	// frame and the kernel is only missing the mass at its focus.
	const centralMu = centralMuFor(centre, origin);
	if (!(centralMu > 0)) {
		reportUnknownCentre(centre);
		return { kind: 'blocked', reason: 'unknown-primary', bodyId: centre };
	}
	return { kind: 'sibling', centreId: centre, centralMu };
}

/**
 * The bodies of `bodies` that the search must not offer as the other end of a trip
 * from `against`: those with no plan. Only loaded bodies can be tested up front, and
 * the panel says why once any other pick resolves. The other end's own body stays,
 * because a trip from one of its orbits to another is a trip.
 */
export function unplannedEnds(
	against: BodyData | null,
	bodies: ReadonlyMap<string, BodyData>
): ReadonlySet<string> {
	const out = new Set<string>();
	if (!against) return out;
	const lookup = lookupIn(bodies);
	for (const body of bodies.values()) {
		if (transferPlan(body, against, lookup).kind === 'blocked') out.add(body.id);
	}
	return out;
}

/** μ of the body that `satellite` goes round, km³/s². The measured GM when the
 *  export has one, else Kepler's third law on the satellite's own orbit,
 *  because a moon of an asteroid has no measured GM. */
function centralMuFor(centreId: string, satellite: BodyData): number {
	const id = naifId(centreId);
	const measured = id === null ? undefined : getGmKm3s2(id);
	return measured && measured > 0 ? measured : muFromElements(satellite);
}

/** Centres already reported, on the same footing as `reportedUnwalkable`. */
const reportedCentres = new Set<string>();

function reportUnknownCentre(centreId: string): void {
	if (reportedCentres.has(centreId)) return;
	reportedCentres.add(centreId);
	console.debug(`[travel] no mass for ${centreId} — cannot solve about it.`);
}
