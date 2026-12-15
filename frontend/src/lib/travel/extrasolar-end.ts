/**
 * A trip end outside the solar system: a star or a planet of the extrasolar
 * catalogue, or a galaxy, a star cluster, a group of galaxies or a nebula,
 * which is the point where the map places it. A star system is not an end. A
 * trip to a star system goes to its primary star. An end is made from the bodies that the scene's own loaders
 * make (`loadStarBody`, `makePlanetBodies`), so the planner puts an end where
 * the map draws it.
 *
 * Positions are in km on the ecliptic and equinox of J2000, with the origin at
 * the solar-system barycentre. This is the frame of `eclipticToScene`. A star
 * moves only on the orbits the map draws for its system.
 *
 * A planet has the mass and the radius of its catalogue. When the catalogue
 * gives one of the two, the other comes from the mass–radius relation of Chen
 * & Kipping (2017, ApJ 834, 17). A planet with neither has no size. A star with
 * a μ and no radius takes the radius of the same relation. A star with no mass
 * takes a μ from the orbit of its pair.
 */

import {
	EXTRASOLAR_PREFIX,
	extrasolarObjectId,
	planetObjectId,
	planetOfObjectId
} from '#lib/fetch/extrasolar/ids.ts';
import {
	extrasolarLookup,
	homeRow,
	isPlace,
	systemPrimary,
	type ExtrasolarRecord
} from '#lib/fetch/extrasolar/lookup.ts';
import { planetCatalogue, type Planet } from '#lib/fetch/extrasolar/planets.ts';
import { loadSystemNodes, systemRoot, type SystemNode } from '#lib/fetch/extrasolar/systems.ts';
import { isGalaxy } from '#lib/fetch/extrasolar/galaxies.ts';
import { isGalaxyGroup } from '#lib/fetch/extrasolar/groups.ts';
import {
	GM_SUN_KM3_S2,
	type SystemEnd,
	type TravelBody,
	type Vec3,
	type Well
} from '#lib/math/travel/index.ts';
import { JUPITER_RADIUS_KM, SOLAR_RADIUS_KM } from '#lib/math/units.ts';
import { sceneToEcliptic } from '#lib/scene/extensions/camera.ts';
import { hostScene, makePlanetBodies } from '#lib/scene/exoplanets/bodies.ts';
import {
	carryingOrbits,
	drawnPairs,
	listedMass,
	memberMu,
	nodePlace,
	placeNodes
} from '#lib/scene/exoplanets/pair-orbits.ts';
import { loadStarBody } from '#lib/scene/focus/star-focus.ts';
import { isNebula } from '#lib/fetch/extrasolar/nebulae.ts';
import { starMass, starRadiusKm, type StarMass } from '#lib/scene/starfield/record.ts';
import type {
	BodyData,
	OrbitalElements,
	PlanetAnchor,
	PositionedBody,
	StarAnchor
} from '#lib/types/objects.ts';
import { systemOf } from '#lib/state/nav-end.ts';
import { hillRadiusAboutKm } from './travel-body';

/** How a mass or a radius is known. `minimum` is the mass times the sine of the
 *  orbit's inclination. `estimated` is the estimate of a catalogue. `forecast`
 *  comes from the other value by the mass–radius relation. */
export type ValueBasis = 'measured' | 'minimum' | 'estimated' | 'forecast';

/** The star of an end: the end itself, or the host of a planet. */
export interface ExtrasolarStar {
	/** Scene id. */
	id: string;
	/** Where the map draws it, km. A star on an orbit turns about this place. */
	positionKm: Vec3;
	/** The orbits that carry it, innermost first. Empty for a star at `positionKm`. */
	orbits: readonly OrbitalElements[];
	/** The object at `positionKm`: the star, or the barycentre it turns about. */
	fixedId: string;
	/** km³/s², from the mass, else from the orbit of its pair. Null with neither. */
	muKm3S2: number | null;
	/** Null when unknown. */
	radiusKm: number | null;
	/** The Metadata class: `star`, `white dwarf`, `brown dwarf`, `pulsar`,
	 *  `binary star`, `multiple star` or `X-ray binary`. */
	class: string | null;
}

export interface PlanetSize {
	/** km³/s², from the mass. */
	muKm3S2: number;
	massBasis: ValueBasis;
	radiusKm: number;
	radiusBasis: ValueBasis;
}

export interface ExtrasolarPlanet {
	/** The orbit about the host star: AU, degrees, degrees per day and JD TDB.
	 *  A planet with no published orbit has the fixed place that the map gives it. */
	elements: OrbitalElements;
	/** False when the catalogue gives no semi-major axis. */
	orbitKnown: boolean;
	/** Null when the catalogue gives neither a mass nor a radius. */
	size: PlanetSize | null;
	/** The IAU class: `planet`, `brown dwarf` or `sub-brown dwarf`. */
	class: string | null;
	/** What the class rests on: `true mass`, `minimum mass`, `estimated mass` or `no mass`. */
	classBasis: string | null;
	/** True when the planet is small enough to be rock. See {@link ROCKY_RADIUS_EARTH}. */
	rocky: boolean;
}

export interface ExtrasolarEnd {
	/** The scene row of the end. */
	body: BodyData;
	/** The system of the end. See `systemOf`. */
	systemId: string;
	star: ExtrasolarStar;
	/** Null for a star. */
	planet: ExtrasolarPlanet | null;
	/** What gravity holds the end in, as `boundGroupOf` gives it. Undefined
	 *  until `readEnd` reads it. */
	group: number | null | undefined;
}

/** IAU 2015 nominal values, km³/s² and km. */
const GM_EARTH_KM3_S2 = 3.986004e5;
const GM_JUPITER_KM3_S2 = 1.2668653e8;
const EARTH_RADIUS_KM = 6378.1;

/** Most planets above this radius, in Earth radii, have a thick envelope and
 *  are not rock (Rogers 2015, ApJ 801, 41). */
const ROCKY_RADIUS_EARTH = 1.6;

/** The mass–radius relation of Chen & Kipping (2017), Table 1: R = scale · M^slope
 *  in Earth radii and Earth masses on the Terran branch, then continuous across
 *  the Neptunian branch from 2.04 Earth masses, the Jovian branch from 0.414
 *  Jupiter masses and the Stellar branch from 0.0800 solar masses. */
const TERRAN = { scale: 10 ** 0.00346, slope: 0.279 };
const NEPTUNIAN = { from: 2.04, slope: 0.589 };
const JOVIAN = { from: 131.6, slope: -0.044 };
const STELLAR = { from: (0.08 * GM_SUN_KM3_S2) / GM_EARTH_KM3_S2, slope: 0.881 };

export function radiusFromMassEarth(massEarth: number): number {
	const terran = (m: number) => TERRAN.scale * m ** TERRAN.slope;
	if (massEarth < NEPTUNIAN.from) return terran(massEarth);
	const neptunian = (m: number) => terran(NEPTUNIAN.from) * (m / NEPTUNIAN.from) ** NEPTUNIAN.slope;
	if (massEarth < JOVIAN.from) return neptunian(massEarth);
	const jovian = (m: number) => neptunian(JOVIAN.from) * (m / JOVIAN.from) ** JOVIAN.slope;
	if (massEarth < STELLAR.from) return jovian(massEarth);
	return jovian(STELLAR.from) * (massEarth / STELLAR.from) ** STELLAR.slope;
}

/** Radius of a body of `mu` by the mass–radius relation, km. */
function forecastRadiusKm(mu: number): number {
	return radiusFromMassEarth(mu / GM_EARTH_KM3_S2) * EARTH_RADIUS_KM;
}

/** The inverse of {@link radiusFromMassEarth}. A radius above the Neptunian
 *  branch gives no mass on the Jovian branch, so it takes the mass at the
 *  start of that branch. */
export function massFromRadiusEarth(radiusEarth: number): number {
	const neptunianFrom = radiusFromMassEarth(NEPTUNIAN.from);
	if (radiusEarth < neptunianFrom) return (radiusEarth / TERRAN.scale) ** (1 / TERRAN.slope);
	const radius = Math.min(radiusEarth, radiusFromMassEarth(JOVIAN.from));
	return NEPTUNIAN.from * (radius / neptunianFrom) ** (1 / NEPTUNIAN.slope);
}

function positive(value: unknown): number | null {
	return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : null;
}

function massBasis(planet: Planet): ValueBasis {
	const kind = planet.values.mass_kind;
	if (kind === 'estimate' || planet.estimated.includes('mass')) return 'estimated';
	return kind === 'minimum' ? 'minimum' : 'measured';
}

function planetSize(planet: Planet): PlanetSize | null {
	const massJupiter = positive(planet.values.mass);
	const radiusJupiter = positive(planet.values.radius);
	if (massJupiter === null && radiusJupiter === null) return null;
	const muKm3S2 =
		massJupiter !== null
			? massJupiter * GM_JUPITER_KM3_S2
			: massFromRadiusEarth((radiusJupiter! * JUPITER_RADIUS_KM) / EARTH_RADIUS_KM) *
				GM_EARTH_KM3_S2;
	const radiusKm =
		radiusJupiter !== null
			? radiusJupiter * JUPITER_RADIUS_KM
			: radiusFromMassEarth(muKm3S2 / GM_EARTH_KM3_S2) * EARTH_RADIUS_KM;
	return {
		muKm3S2,
		massBasis: massJupiter === null ? 'forecast' : massBasis(planet),
		radiusKm,
		radiusBasis:
			radiusJupiter === null
				? 'forecast'
				: planet.estimated.includes('radius')
					? 'estimated'
					: 'measured'
	};
}

function elementsOf(body: BodyData): OrbitalElements {
	const { a, e, i, om, w, ma, n, epoch } = body;
	return { a, e, i, om, w, ma, n, epoch };
}

function muOf(mass: StarMass | null): number | null {
	return mass && mass.solar * GM_SUN_KM3_S2;
}

/** A galaxy, a star cluster, a group or a nebula: a trip goes to the point
 *  where the map places it. That point is inside it, and no mass of its own
 *  sits there, so it has no μ and no radius: the kernel prices no orbit about it. */
function isRegion(record: ExtrasolarRecord): boolean {
	return isPlace(record) || isNebula(record);
}

function starEnd(body: PositionedBody, star: StarAnchor): ExtrasolarEnd | null {
	if (!star.scene) return null;
	const region = isRegion(star.record);
	return {
		body: body.data,
		systemId: systemOf(body.data.id),
		star: {
			id: body.data.id,
			positionKm: sceneToEcliptic(star.scene),
			orbits: [],
			fixedId: body.data.id,
			muKm3S2: region ? null : muOf(starMass(homeRow(star.record))),
			radiusKm: star.radiusKm,
			class: star.record.metadata.class
		},
		planet: null,
		group: undefined
	};
}

/** A planet end. Its star has the radius of the system file's host, and the
 *  place and mass of `host`, the scene's anchor of the host. The fits of the
 *  planet fill a mass that the host lacks. Without `host`, the star is where
 *  the system file puts it. */
function planetEnd(
	body: PositionedBody,
	anchor: PlanetAnchor,
	host: StarAnchor | null
): ExtrasolarEnd | null {
	const { planet, hostRecord } = anchor;
	const at = host?.scene ?? hostScene(hostRecord);
	if (!at) return null;
	const size = planetSize(planet);
	return {
		body: body.data,
		systemId: systemOf(body.data.id),
		star: {
			id: extrasolarObjectId(anchor.host),
			positionKm: sceneToEcliptic(at),
			orbits: [],
			fixedId: extrasolarObjectId(anchor.host),
			muKm3S2: muOf(starMass(host && homeRow(host.record), planet)),
			radiusKm: hostRecord.radius && hostRecord.radius * SOLAR_RADIUS_KM,
			class: hostRecord.class
		},
		planet: {
			elements: elementsOf(body.data),
			orbitKnown: planet.elements !== null,
			size,
			class: planet.class,
			classBasis: planet.class_basis,
			rocky:
				planet.class === 'planet' &&
				size !== null &&
				size.radiusKm <= ROCKY_RADIUS_EARTH * EARTH_RADIUS_KM
		},
		group: undefined
	};
}

/** The end that a body of the scene is. `host` is the scene's body of a
 *  planet's host star. Null for a body of the solar system, and for a star or a
 *  planet that the map does not place. */
export function extrasolarEndOf(
	body: PositionedBody,
	host: PositionedBody | null = null
): ExtrasolarEnd | null {
	if (body.exoplanet) return planetEnd(body, body.exoplanet, host?.extrasolar ?? null);
	if (body.extrasolar) return starEnd(body, body.extrasolar);
	return null;
}

/** A star or a star system, placed by its own record as `ensureExtrasolarBody`
 *  places it. */
async function recordBody(objectId: string): Promise<PositionedBody | null> {
	const found = await extrasolarLookup.live(objectId.slice(EXTRASOLAR_PREFIX.length));
	return found.kind === 'live'
		? loadStarBody(found.record, await extrasolarLookup.homeGalaxy())
		: null;
}

/** A star or a star system, placed as the scene places it. A host with no
 *  distance of its own takes the place that the planet index gives it. */
async function starBody(objectId: string): Promise<PositionedBody | null> {
	const body = await recordBody(objectId);
	const star = body?.extrasolar;
	if (star) star.scene ??= hostScene((await planetCatalogue.index())?.host(star.record.id));
	return body;
}

/** The star that a trip to a star or a star system goes to. A system's primary
 *  is a point, so one step reaches a star. */
async function tripStarBody(objectId: string): Promise<PositionedBody | null> {
	const body = await starBody(objectId);
	const star = body?.extrasolar;
	const primary = star ? systemPrimary(star.record) : null;
	return primary === null || primary === star!.id ? body : starBody(extrasolarObjectId(primary));
}

/** The live planet that a planet's page leads to, maybe through an alias. */
async function planetBody(host: number, n: number): Promise<PositionedBody | null> {
	const found = await planetCatalogue.planet(host, n);
	if (!found) return null;
	const id = planetObjectId(found.planet.host, found.planet.number);
	return makePlanetBodies(found.system).find((b) => b.data.id === id) ?? null;
}

/** The host star of a planet, as the scene draws it. A host that does not load
 *  leaves the planet's star where the system file puts it. */
function hostBody(planet: PositionedBody): Promise<PositionedBody | null> {
	return starBody(extrasolarObjectId(planet.exoplanet!.host)).catch((e) => {
		console.warn(`[travel] no record of the host of ${planet.data.id}:`, e);
		return null;
	});
}

/** The stars of the node `id`, also those of its inner nodes. */
function nodeStars(id: number, nodes: ReadonlyMap<number, SystemNode>): number[] {
	return (nodes.get(id)?.members ?? []).flatMap(({ id: member, kind }) => {
		if (member === null) return [];
		if (kind === 'held star' || kind === 'star') return [member];
		return kind === 'system' ? nodeStars(member, nodes) : [];
	});
}

/** The clearance of a node, km: the largest radius of the stars it holds. A
 *  node has no radius of its own, and a circumbinary planet's host is one. */
async function nodeRadiusKm(
	id: number,
	nodes: ReadonlyMap<number, SystemNode>
): Promise<number | null> {
	const found = await Promise.all(nodeStars(id, nodes).map((star) => extrasolarLookup.live(star)));
	const radii = found.flatMap((f) => (f.kind === 'live' && starRadiusKm(f.record.metadata)) || []);
	return radii.length > 0 ? Math.max(...radii) : null;
}

/** The orbits `star` is drawn on in its system, the place they turn about, the
 *  μ of a star of unknown mass, and its clearance: a held star's own radius,
 *  which the scene gives it only where it draws, or a node's stars'.
 *  The system's tables give μ before the pair's orbit, because Kepler's sum goes
 *  as a³ and a poor orbit gives a mass far off. A system that does not load
 *  leaves the star at its catalogue place, and so does a barycentre with no
 *  place of its own. The planner draws a crossing about that object, so the map
 *  must be able to place it. */
async function onItsOrbits(
	star: ExtrasolarStar,
	record: ExtrasolarRecord
): Promise<ExtrasolarStar> {
	const root = systemRoot(record);
	if (root === null) return star;
	try {
		const nodes = new Map((await loadSystemNodes(root)).map((row) => [row.id, row]));
		const pairs = drawnPairs(nodes);
		const listed = listedMass(record.id, nodes);
		const mu = listed === null ? memberMu(record.id, pairs) : listed * GM_SUN_KM3_S2;
		const radiusKm =
			star.radiusKm ?? starRadiusKm(record.metadata) ?? (await nodeRadiusKm(record.id, nodes));
		const weighed = { ...star, muKm3S2: star.muKm3S2 ?? mu, radiusKm };
		const { orbits, top } = carryingOrbits(record.id, pairs);
		if (!top) return weighed;
		const ids = placeNodes(top.node.id, pairs);
		const bodies = await Promise.all(ids.map((id) => recordBody(extrasolarObjectId(id))));
		const scenes = new Map(ids.map((id, i) => [id, bodies[i]?.extrasolar?.scene ?? null]));
		const fixed = nodePlace(top.node.id, pairs, (id) => scenes.get(id) ?? null);
		if (!fixed || !scenes.get(top.node.id)) return weighed;
		const fixedId = extrasolarObjectId(top.node.id);
		return { ...weighed, positionKm: sceneToEcliptic(fixed), orbits, fixedId };
	} catch (e) {
		console.warn(`[travel] no system of ${star.id}:`, e);
		return star;
	}
}

/** Gravity holds a group or a cluster of galaxies together; the superclusters
 *  and associations above them recede. */
const BOUND_CLASSES = new Set(['galaxy group', 'galaxy cluster']);

/** How many places up the tree to walk before calling it a cycle. */
const MAX_HOPS = 8;

/**
 * What gravity holds a record in: the first group or cluster of galaxies up
 * its `parent`s, the record itself included, else the outermost galaxy on the
 * way. A star of a system climbs from its root, which holds the `parent`. A
 * parentless object that is no galaxy and no group, as most stars, is in the
 * Sun's galaxy, and so is the solar system: a null `record`. Null for none,
 * as at a supercluster; undefined when a place on the way does not load.
 */
export async function boundGroupOf(
	record: ExtrasolarRecord | null
): Promise<number | null | undefined> {
	try {
		let at = record;
		let galaxy: number | null = null;
		for (let hop = 0; hop < MAX_HOPS; hop++) {
			if (at?.metadata.class && BOUND_CLASSES.has(at.metadata.class)) return at.id;
			if (at && isGalaxy(at)) galaxy = at.id;
			const root = at && systemRoot(at);
			let up = at === null ? null : (at.metadata.parent ?? (root !== at.id ? root : null));
			if (up === null) {
				if (galaxy !== null || (at && isGalaxyGroup(at))) return galaxy;
				up = await extrasolarLookup.homeGalaxy();
			}
			if (up === null || up === at?.id) return undefined;
			const found = await extrasolarLookup.live(up, { data: false });
			if (found.kind !== 'live') return undefined;
			at = found.record;
		}
	} catch (e) {
		console.warn(`[travel] a place above ${record?.id ?? 'the Sun'} did not load:`, e);
	}
	return undefined;
}

/** The end that a scene id names, read from the extrasolar export, and the record
 *  of its star. The end of an alias is its live object, and the end of a star
 *  system is its primary star. Null when the export has no such object, when the
 *  map does not place it, or when a file does not load. */
async function readEnd(
	objectId: string
): Promise<{ end: ExtrasolarEnd; record?: ExtrasolarRecord } | null> {
	try {
		const planet = planetOfObjectId(objectId);
		const body = planet ? await planetBody(planet.host, planet.n) : await tripStarBody(objectId);
		const host = body?.exoplanet ? await hostBody(body) : null;
		const end = body && extrasolarEndOf(body, host);
		if (!end) {
			console.debug(`[travel] ${objectId} has no place in the extrasolar export.`);
			return null;
		}
		const record = (host ?? body)?.extrasolar?.record;
		return { end: { ...end, group: record ? await boundGroupOf(record) : undefined }, record };
	} catch (e) {
		console.warn(`[travel] could not read ${objectId} from the extrasolar export:`, e);
		return null;
	}
}

/** The end that a scene id names, with its star on the orbits the map draws. */
export async function resolveExtrasolarEnd(objectId: string): Promise<ExtrasolarEnd | null> {
	const found = await readEnd(objectId);
	// A system row would give a region the mass of a pair it lists.
	if (!found?.record || isRegion(found.record)) return found?.end ?? null;
	return { ...found.end, star: await onItsOrbits(found.end.star, found.record) };
}

/** The end that a scene id names, with its star at its catalogue place. The orbits
 *  cost a read of the whole system, and a caller that wants the body needs none. */
export async function extrasolarEndAtRest(objectId: string): Promise<ExtrasolarEnd | null> {
	return (await readEnd(objectId))?.end ?? null;
}

/** The kernel's view of an end; null for a planet with no size. `starMu` is μ of
 *  its star, which a trip inside the system can know from a planet's period when
 *  the mass is unknown. A star with no μ has a μ of 0, and the kernel prices no
 *  orbit about it, so its radius moves no price. */
export function extrasolarTravelBody(
	end: ExtrasolarEnd,
	starMu = end.star.muKm3S2
): TravelBody | null {
	const { body, star, planet } = end;
	if (!planet) {
		return {
			id: body.id,
			mu: starMu ?? 0,
			muEstimated: true,
			radiusKm: star.radiusKm ?? (starMu ? forecastRadiusKm(starMu) : 1),
			elements: elementsOf(body)
		};
	}
	const size = planet.size;
	if (!size) return null;
	return {
		id: body.id,
		mu: size.muKm3S2,
		muEstimated: size.massBasis !== 'measured',
		radiusKm: size.radiusKm,
		elements: planet.elements,
		// A planet that is not rock has an envelope and no ground under it.
		hasAtmosphere: planet.rocky ? undefined : true,
		hillKm: planet.orbitKnown
			? hillRadiusAboutKm(planet.elements, size.muKm3S2, starMu ?? undefined)
			: undefined,
		parentId: star.id
	};
}

/** The kernel's view of an end on a trip between two systems. `extrasolar` is
 *  null for an end in the solar system. The kernel keeps the Sun at the
 *  barycentre, so that `endPlaceKm` of such an end is its place about the Sun.
 *  `wells` are the wells of such an end below the Sun (see `wellsAbove`). The
 *  catalogue has no moons of other stars. */
export function systemEndOf(
	body: TravelBody,
	extrasolar: ExtrasolarEnd | null,
	wells: readonly Well[]
): SystemEnd {
	return {
		body,
		starKm: extrasolar ? extrasolar.star.positionKm : [0, 0, 0],
		starOrbits: extrasolar?.star.orbits,
		starMu: extrasolar ? (extrasolar.star.muKm3S2 ?? undefined) : GM_SUN_KM3_S2,
		atStar: systemOf(body.id) === body.id,
		wells: extrasolar ? [] : wells
	};
}
