import {
	ObjectType,
	type BodyData,
	type PositionedBody,
	type StarAnchor
} from '#lib/types/objects.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
import { pointOf, systemRoot } from '#lib/fetch/extrasolar/systems.ts';
import {
	ADOPTED_HOMES,
	GALAXY_GROUP_SLUG,
	POPULATION_SLUG,
	SYSTEM_SLUG,
	astrometricOrbit,
	extrasolarLookup,
	homeRow,
	systemPrimary,
	type ExtrasolarLookup,
	type ExtrasolarRecord
} from '#lib/fetch/extrasolar/lookup.ts';
import { adoptedDistance, isGalaxy, spriteShape } from '#lib/fetch/extrasolar/galaxies.ts';
import { GALAXY_TREE, MILKY_WAY_TREE } from '#lib/fetch/extrasolar/files.ts';
import { clusterRow, clusterSize } from '#lib/fetch/extrasolar/clusters.ts';
import { groupSize } from '#lib/fetch/extrasolar/groups.ts';
import { cartesianToSpherical } from '#lib/math/spherical.ts';
import { kmToScene } from '#lib/math/units.ts';
import { diskDraws, holeDisk } from '#lib/scene/black-hole/disk.ts';
import { NEUTRON_STAR_VIEW_RADII, lensRsKm, neutronStar } from '#lib/scene/black-hole/compact.ts';
import { HOLE_DISK_VIEW_RADII, HOLE_VIEW_RS } from '#lib/scene/black-hole/hole.ts';
import { nebulaRow, nebulaSemiAxesPc, type NebulaRow } from '#lib/fetch/extrasolar/nebulae.ts';
import type { Vec3 } from '#lib/scene/dust/octahedral.ts';
import { galacticNorthVector } from '#lib/scene/camera/north-reference.ts';
import { planeView } from '#lib/scene/exoplanets/view.ts';
import { PC_SCENE, icrsToTree, treeToScene } from '#lib/scene/starfield/tree.ts';
import {
	adoptedPlace,
	drawnAbsoluteG,
	renderBpRp,
	starPlace,
	starRadiusKm,
	starTeff
} from '#lib/scene/starfield/record.ts';

/** The camera's distance from a star it frames, scene units: 1,000 AU. A
 *  star there outshines the sky around it, and its neighbours stay a sky. */
export const STAR_VIEW_DISTANCE = 1e4;

/** The camera's distance from the point of a galaxy it frames, scene units:
 *  60 kpc. The disc of the Milky Way then fits the width of a phone screen. */
export const GALAXY_VIEW_DISTANCE = 6e4 * PC_SCENE;

/** The camera's distance from a framed star cluster, in its radii
 *  (`clusterSize`): the core fills the middle of the screen, the halo the rest. */
const CLUSTER_FRAMES = 15;
/** The radius of a cluster that gives none, pc. */
const CLUSTER_SIZE = 5;

/** The camera's distance from a framed group, in its radii (`groupSize`): the
 *  radius fills about half the height of the screen. */
const GROUP_FRAMES = 3;
/** The radius of a group that gives none, pc. */
const GROUP_SIZE = 1e6;

/** The camera distance (scene units) that frames the disk of a black hole,
 *  where it is farther than the distance that frames its shadow; else null. */
export function holeDiskView({ lensRsKm: rsKm, holeDisk: disk }: StarAnchor): number | null {
	if (!rsKm || !disk || !diskDraws(disk, rsKm)) return null;
	const km = HOLE_DISK_VIEW_RADII * disk.outerKm;
	return km > HOLE_VIEW_RS * rsKm ? kmToScene(km) : null;
}

/** The camera's distance from a nebula it frames, in its major semi-axis: the
 *  ellipse then fills about a third of the view's height. */
const NEBULA_VIEW_SEMI_AXES = 6;

/** Where the scene places a nebula: at its adopted distance along its point. */
export function nebulaPlace(row: NebulaRow): { tree: Vec3; scene: Vec3 } | null {
	const { ra, dec, adopted } = row;
	if (ra === null || dec === null || !adopted) return null;
	const tree = icrsToTree(ra, dec, adopted.value.pc);
	const s = treeToScene(tree[0], tree[1], tree[2], { x: 0, y: 0, z: 0 });
	return { tree, scene: [s.x, s.y, s.z] };
}

/** A camera place about an object: scene units, and body-fixed degrees where
 *  the direction matters. */
export interface ExtrasolarView {
	distance: number;
	latitude?: number;
	longitude?: number;
}

/** The camera place that frames an extrasolar object with no planetary system
 *  to show. A star has a distance only, and a nebula one from its size. So
 *  has a neutron star, from its radius, and a black hole: where its shadow is
 *  a disc, or farther where its disk
 *  needs that to fit the view. In a star system that farther place can be on
 *  a companion's drawn orbit, and only `ExoplanetStore.view`, which holds the
 *  system's plan, knows whether one draws. A galaxy is seen from above the
 *  Galactic plane, the one plane of a disc that the scene knows. A star
 *  cluster is framed by its size, and a group of galaxies by its size from
 *  the side of the Sun, so that its members spread out as the sky shows them. */
export function extrasolarView(body: PositionedBody): ExtrasolarView {
	const extrasolar = body.extrasolar;
	if (extrasolar?.neutronStar) {
		return { distance: kmToScene(NEUTRON_STAR_VIEW_RADII * extrasolar.neutronStar.drawnKm) };
	}
	if (extrasolar?.lensRsKm) {
		const disk = systemRoot(extrasolar.record) === null ? holeDiskView(extrasolar) : null;
		return { distance: disk ?? kmToScene(HOLE_VIEW_RS * extrasolar.lensRsKm) };
	}
	const nebula = extrasolar && nebulaRow(extrasolar.record);
	if (nebula) {
		const major = nebulaSemiAxesPc(nebula)?.[0] ?? 0;
		return { distance: Math.max(STAR_VIEW_DISTANCE, NEBULA_VIEW_SEMI_AXES * major * PC_SCENE) };
	}
	const scene = extrasolar?.scene;
	if (!extrasolar || !scene) return { distance: STAR_VIEW_DISTANCE };
	const { record } = extrasolar;
	if (isGalaxy(record)) {
		const pole = galacticNorthVector();
		return planeView(scene, [pole.x, pole.y, pole.z], GALAXY_VIEW_DISTANCE);
	}
	if (record.home === GALAXY_GROUP_SLUG) {
		const sun = cartesianToSpherical([-scene[0], -scene[1], -scene[2]], [0, 0, 0]);
		const distance = GROUP_FRAMES * (groupSize(record) ?? GROUP_SIZE) * PC_SCENE;
		return { distance, latitude: sun.latitude, longitude: sun.longitude };
	}
	if (record.home === POPULATION_SLUG) {
		const cluster = clusterRow(record);
		const size = (cluster && clusterSize(cluster)) ?? CLUSTER_SIZE;
		return { distance: CLUSTER_FRAMES * size * PC_SCENE };
	}
	return { distance: STAR_VIEW_DISTANCE };
}

/** The radius of a place, pc: a galaxy's at the isophote of its diameter,
 *  a group's or a star cluster's as a view frames it. Undefined for no place,
 *  for a galaxy drawn as a point, which has no disc to take over from its
 *  halo, and for a place with no size: the Milky Way's row has no diameter,
 *  which is an angle seen from the Sun. */
function placeRadiusPc(record: ExtrasolarRecord): number | undefined {
	if (isGalaxy(record)) {
		const row = homeRow(record);
		const shape = spriteShape(record);
		const adopted = row && adoptedDistance(row);
		if (!shape || !adopted) return undefined;
		return adopted.pc * Math.tan(((shape.diameter / 120) * Math.PI) / 180);
	}
	if (record.home === GALAXY_GROUP_SLUG) return groupSize(record) ?? undefined;
	if (record.home === POPULATION_SLUG) {
		const cluster = clusterRow(record);
		return (cluster && clusterSize(cluster)) ?? undefined;
	}
	return undefined;
}

/** The starfield draws extrasolar bodies at their catalogue positions. A
 *  resolved system, a held star, a nebula or a lens body of any home table
 *  has a place but no point, so it draws nothing, and has no radius for the
 *  camera to frame. A neutron star with a measured magnitude keeps its point
 *  (`hasStarPoint`). A held star takes its radius where its system draws it
 *  (`holdStarSystem`), a nebula draws in the nebula trees. A galaxy or a star
 *  cluster is at its adopted distance, and its point is its row of a render
 *  tree, found by place and class: a cluster of the galaxy `homeGalaxy` (the
 *  export's Milky Way), or of none, in the stars' tree, any other in the
 *  galaxies'. A group of galaxies, a nebula, the central black hole of a
 *  galaxy and a ULX candidate are at their adopted distance too, but no tree
 *  draws them. The Metadata row gives the radius and says whether the object
 *  bundles hold a localized entry. */
export function makeStarBody(record: ExtrasolarRecord, homeGalaxy: number | null): PositionedBody {
	const nebula = nebulaRow(record);
	const home = homeRow(record);
	const orbit = astrometricOrbit(record);
	const rowClass = isGalaxy(record)
		? 'galaxy'
		: record.home === POPULATION_SLUG
			? 'star_cluster'
			: undefined;
	const parent = record.metadata.parent;
	const rowTree =
		rowClass === 'star_cluster' && (parent === null || parent === homeGalaxy)
			? MILKY_WAY_TREE
			: GALAXY_TREE;
	const group = record.home === GALAXY_GROUP_SLUG;
	const adopted = group || ADOPTED_HOMES.has(record.home ?? '');
	const star = home !== null && rowClass === undefined && !adopted && nebula === null;
	const place = nebula
		? nebulaPlace(nebula)
		: home && (star ? starPlace(home, orbit) : adoptedPlace(home));
	const neutron = neutronStar(record);
	const lens = lensRsKm(record, neutron);
	const disk = holeDisk(record);
	const absMag = star ? drawnAbsoluteG(home, orbit) : null;
	const dark = lens !== undefined && !(neutron && absMag !== null);
	const pointless = record.home === SYSTEM_SLUG || adopted || nebula !== null || dark;
	const radiusKm =
		pointless || rowClass !== undefined || lens !== undefined
			? null
			: starRadiusKm(record.metadata);
	const placeRadius = placeRadiusPc(record);
	return {
		data: extrasolarData(
			extrasolarObjectId(record.id),
			record.metadata.name,
			radiusKm ?? NaN,
			record.metadata.object
		),
		position: null,
		extrasolar: {
			id: record.id,
			record,
			scene: place?.scene ?? null,
			tree: pointless ? null : (place?.tree ?? null),
			absMag: dark ? null : absMag,
			...(rowClass && { rowClass, rowTree }),
			point: pointOf(record),
			colour: star ? renderBpRp(home) : null,
			radiusKm,
			teff: star ? starTeff(home) : null,
			...(lens === undefined ? {} : { lensRsKm: lens }),
			...(neutron && { neutronStar: neutron }),
			...(lens && disk && !neutron ? { holeDisk: disk } : {})
		},
		...(placeRadius === undefined ? {} : { placeRadiusPc: placeRadius })
	};
}

/** The data of an extrasolar object: no orbit, valid at every date. */
export function extrasolarData(
	id: string,
	name: string | null,
	radiusKm = NaN,
	hasLocalized = false
): BodyData {
	return {
		id,
		name,
		objectType: ObjectType.EXTRASOLAR,
		parentId: '',
		radiusKm,
		hasLocalized,
		a: 0,
		e: 0,
		i: 0,
		om: 0,
		w: 0,
		ma: 0,
		n: 0,
		epoch: 0,
		validityStart: -Infinity,
		validityEnd: Infinity,
		orbitalSource: OrbitalSource.UNKNOWN
	};
}

/** The body of `record`, as {@link makeStarBody} makes it. A held star takes
 *  its node's place, as a held host takes its point's (`holdStarSystem`):
 *  its own row's can sit a fraction of a mas off, which shows up close. */
export async function loadStarBody(
	record: ExtrasolarRecord,
	homeGalaxy: number | null,
	lookup: Pick<ExtrasolarLookup, 'live'> = extrasolarLookup
): Promise<PositionedBody> {
	const body = makeStarBody(record, homeGalaxy);
	const anchor = body.extrasolar!;
	const held = record.home === SYSTEM_SLUG && systemPrimary(record) === null;
	const node = held ? (homeRow(record)?.number('parent') ?? null) : null;
	if (node === null) return body;
	try {
		const found = await lookup.live(node);
		const at =
			found.kind === 'live' ? makeStarBody(found.record, homeGalaxy).extrasolar!.scene : null;
		if (at) anchor.scene = at;
	} catch (e) {
		console.warn(`[extrasolar] ${record.id}: its node ${node} did not load:`, e);
	}
	return body;
}
