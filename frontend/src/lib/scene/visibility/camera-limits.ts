import { ObjectType, effectiveRadiusKm, type PositionedBody } from '#lib/types/objects.ts';
import { kmToScene, sceneToKm } from '#lib/math/units.ts';
import { CAMERA_LIMIT_RS } from '#lib/scene/black-hole/hole.ts';
import type { PerspectiveCamera, Quaternion } from 'three';
import { Vector3 } from 'three';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { BodyObjects } from '#lib/scene/types.ts';
import { tilesDrawable } from '#lib/scene/objects/surface/tile-overlay.ts';
import { cartesianToSpherical, clampLongitude, sphericalToCartesian } from '#lib/math/spherical.ts';
import { galaxyShape, isGalaxy } from '#lib/fetch/extrasolar/galaxies.ts';
import { homeRow } from '#lib/fetch/extrasolar/lookup.ts';

/** Default surface clearance in km, by object type. */
const SURFACE_CLEARANCE_KM: Partial<Record<ObjectType, number>> = {
	[ObjectType.STAR]: 1000,
	[ObjectType.PLANET]: 100,
	[ObjectType.DWARF_PLANET]: 10,
	[ObjectType.ASTEROID]: 0.1,
	[ObjectType.ASTEROID_INNER]: 0.1,
	[ObjectType.ASTEROID_MAIN_BELT]: 0.1,
	[ObjectType.ASTEROID_CENTAUR]: 1,
	[ObjectType.ASTEROID_TROJAN]: 1,
	[ObjectType.ASTEROID_TNO]: 1,
	[ObjectType.COMET]: 1,
	[ObjectType.MOON]: 1
};

/** Clearance between the near-plane rectangle and the terrain under a landed
 *  probe's camera. Covers the mesh's float32 vertex rounding (~0.4 m worst on
 *  Mars-sized bodies) — the CPU terrain samples are exact doubles. */
export const LANDED_KEEP_AWAY_KM = 0.0005;

/** How to evaluate the rendered surface under the camera: the displaced DEM
 *  for a sphere-meshed body, a mesh cast for a mounted shape model. */
export interface SurfaceClampContext {
	/** Scene-frame → body-fixed rotation (inverse of the body's `bodyQuaternion`). */
	invQuat: Quaternion;
	/** Rendered-surface distance (km) from the body centre along a body-fixed
	 *  unit direction; null while its data loads (fallback: the sphere). */
	radialKm: (dir: [number, number, number]) => number | null;
	/** A view down at the ground: guard the whole near-plane rectangle and
	 *  floor it on the terrain, instead of the eye alone. */
	seated?: boolean;
	/** Radius (km) of a sphere the surface certainly fits inside. Outside it the
	 *  clamp returns without sampling — a shape model reaches past the body's
	 *  quoted radius, so that alone can't gate the sampling. Only a gate: where
	 *  the sampler finds nothing the wall stays at the quoted radius. */
	outerRadiusKm?: number;
	/** Where the sampler measures its radii from, offset from the body centre
	 *  in scene units. A shape model is drawn recentred on its bounding box,
	 *  which sits kilometres off the model's own origin on a lopsided body —
	 *  measuring the camera's radial from the wrong point walls it inside the
	 *  mesh. Absent (the DEM's case) means the body centre. */
	centerOffsetScene?: Vec3;
}

const _dirBF = new Vector3();
const _corner = new Vector3();

/** Clearance per km of the finest map pixel: from that height a pixel of the
 *  map spans about three of a 1000 px tall view. */
const CLEARANCE_PER_TEXEL = 300;

/** Cap on the clearance, in body radii: a type's fixed clearance would hold
 *  the camera far off a body much smaller than its kind, like an 80 m moonlet
 *  under a moon's 1 km. */
const MAX_CLEARANCE_RADII = 0.25;

/** The radius in km that the camera keeps off `body`: its horizon for a black
 *  hole, else its measured or nominal radius. */
export function cameraRadiusKm(body: PositionedBody): number {
	return body.extrasolar?.holeRsKm || effectiveRadiusKm(body.data);
}

/**
 * Surface clearance in km for a body. A black hole's puts the camera at
 * `CAMERA_LIMIT_RS`. Any other body has its type's, capped at a share of its
 * radius so max zoom-in stays proportional to real size.
 *
 * Maps finer than that let the camera down until their finest pixel spans a
 * few on screen. One floor for the whole body, so it does not move from place
 * to place.
 */
export function surfaceClearanceKm(body: PositionedBody, finestTexelKm?: number): number {
	const rsKm = body.extrasolar?.holeRsKm;
	if (rsKm) return (CAMERA_LIMIT_RS - 1) * rsKm;
	const typical = Math.min(
		SURFACE_CLEARANCE_KM[body.data.objectType] ?? Infinity,
		effectiveRadiusKm(body.data) * MAX_CLEARANCE_RADII
	);
	return finestTexelKm === undefined
		? typical
		: Math.min(typical, finestTexelKm * CLEARANCE_PER_TEXEL);
}

/** Ground size in km of the finest pixel the body's drawn tile pyramids hold,
 *  patches included. Undefined without one. */
export function finestTexelKm(bo: BodyObjects): number | undefined {
	const radiusKm = effectiveRadiusKm(bo.body.data);
	if (!(radiusKm > 0)) return undefined;
	let widest = 0;
	for (const tiles of [bo.surfaceTiles, bo.displacementMeta?.tiles]) {
		if (!tiles || !tilesDrawable(tiles)) continue;
		const level = Math.max(tiles.max_level, ...(tiles.patches ?? []).map((p) => p.max_level));
		// Level z is 2^(z+1) tiles around the equator.
		widest = Math.max(widest, tiles.tile_size * 2 ** (level + 1));
	}
	return widest > 0 ? (2 * Math.PI * radiusKm) / widest : undefined;
}

/** Nearest and farthest the drawn relief comes to the body's centre, in km.
 *  Undefined for a body drawn without one. */
export function reliefRadiiKm(bo: BodyObjects): { min: number; max: number } | undefined {
	const meta = bo.displacementMeta;
	if (!meta) return undefined;
	const low = meta.bias_km;
	const high = meta.bias_km + meta.scale_km;
	if (meta.absolute_radius) return { min: low, max: high };
	const axes = bo.semiAxesScene?.map(sceneToKm);
	return {
		min: smallestRadiusKm(bo) + Math.min(low, 0),
		max: (axes ? Math.max(...axes) : effectiveRadiusKm(bo.body.data)) + Math.max(high, 0)
	};
}

/** The body's smallest radius, in km: its shortest semi-axis where it has
 *  three, else its quoted radius. */
export function smallestRadiusKm(bo: BodyObjects): number {
	const axes = bo.semiAxesScene;
	return axes ? sceneToKm(Math.min(...axes)) : cameraRadiusKm(bo.body);
}

/** Closest the orbit controls may bring the camera to a focus with no body: it
 *  has no surface to keep off. */
export const POINT_MIN_DISTANCE = kmToScene(0.01);

/** One resolution element of the images that the galaxy shapes come from:
 *  the seeing of the surveys, 0.6″. */
export const GALAXY_RESOLUTION_RAD = (0.6 / 3600) * (Math.PI / 180);
/** Pixels that a resolution element may span. */
const GALAXY_RESOLUTION_PX = 2;
/** The shape sources whose diameter the export turns into a half-light
 *  radius, so that the galaxy has a sprite (`HALF_LIGHT_PER_RADIUS` in
 *  `export/extrasolar/galaxy_tree.py`). */
const SPRITE_SHAPE_SOURCES = new Set(['hecate', 'ned-lvs', 'lvg', 'lvdb', 'desi-dr1']);

/** A CSS pixel at the middle of the view of `camera`, `heightCss` px high, in
 *  radians. */
export function centrePixelRad(camera: PerspectiveCamera, heightCss: number): number {
	return (2 * Math.tan(((camera.fov / 2) * Math.PI) / 180)) / camera.zoom / heightCss;
}

/**
 * Closest the camera may come to a focused galaxy, scene units: where one
 * resolution element of its data spans GALAXY_RESOLUTION_PX pixels at the
 * middle of the view of `camera`, `heightCss` px high. Closer, the view would
 * show detail that no data holds. The element spans its angle from the Sun,
 * at the galaxy's comoving distance. 0 for an object that is not a galaxy
 * with a sprite.
 */
export function galaxyZoomFloor(
	body: PositionedBody,
	camera: PerspectiveCamera,
	heightCss: number
): number {
	const extrasolar = body.extrasolar;
	const scene = extrasolar?.scene;
	if (!extrasolar || !scene || !isGalaxy(extrasolar.record)) return 0;
	const row = homeRow(extrasolar.record);
	const source = row && galaxyShape(row)?.source;
	if (!source || !SPRITE_SHAPE_SOURCES.has(source)) return 0;
	const size = GALAXY_RESOLUTION_RAD * Math.hypot(...scene);
	return size / (GALAXY_RESOLUTION_PX * centrePixelRad(camera, heightCss));
}

/** Closest the orbit controls may bring the camera to `body`'s centre.
 *  `minRadiusKm` (a shape model's inscribed radius) replaces the quoted radius:
 *  the fence is a sphere, so an elongated model would otherwise wall the camera
 *  off far from its narrow sides — {@link clampCameraOutsideBody} holds the
 *  real surface there. */
export function minCameraDistance(
	body: PositionedBody,
	minRadiusKm?: number,
	finestTexelKm?: number
): number {
	return kmToScene((minRadiusKm ?? cameraRadiusKm(body)) + surfaceClearanceKm(body, finestTexelKm));
}

/**
 * Pushes the camera off `body`'s surface (+ clearance) if it penetrated —
 * stops tunnelling into the focused object's parent (e.g. Earth while
 * focused on the ISS). Mutates `camera.position`; no-op for zero-radius bodies.
 *
 * For an orbiter, the wall never exceeds the focused object's own distance,
 * so a very-low orbiter's clearance doesn't fence the camera off from it.
 *
 * Without a `surface` sampler the wall is a sphere at the body's radius; with
 * one it follows the rendered surface along the camera's own radial, which is
 * what a shape model needs — its mesh reaches well past that sphere.
 *
 * A `seated` view floors on the surface with no orbiter cap, and guards the
 * near-plane rectangle rather than the eye — terrain crossing it near-clips
 * into a see-through hole. Each corner is checked against its own radial and
 * the camera lifted by the worst deficit.
 */
export function clampCameraOutsideBody(
	camera: PerspectiveCamera,
	body: PositionedBody,
	focusTruePos: Vec3,
	surface?: SurfaceClampContext,
	clearanceKm = surfaceClearanceKm(body)
): void {
	const radiusKm = body.data.radiusKm;
	const at = body.position;
	if (!Number.isFinite(radiusKm) || radiusKm <= 0 || !at) return;

	// Body center relative to the focus origin (camera.position shares this frame).
	const bx = at[0] - focusTruePos[0];
	const by = at[1] - focusTruePos[1];
	const bz = at[2] - focusTruePos[2];
	// The focused object's distance from this body's centre: an orbiter's,
	// which the wall must not pass.
	const focusDist = Math.hypot(bx, by, bz);

	// Radii are measured — and the camera pushed — from where the surface is
	// centred, which a recentred shape model puts off the body centre. The
	// offset carries no rotation: the mount only scales.
	const off = surface?.centerOffsetScene;
	const cx = bx + (off ? off[0] : 0);
	const cy = by + (off ? off[1] : 0);
	const cz = bz + (off ? off[2] : 0);

	let dx = camera.position.x - cx;
	let dy = camera.position.y - cy;
	let dz = camera.position.z - cz;
	const dist = Math.hypot(dx, dy, dz);

	if (surface?.seated) {
		if (dist < 1e-9) {
			// Camera exactly at center: pick an arbitrary radial to escape along.
			camera.position.set(cx, cy + kmToScene(radiusKm + LANDED_KEEP_AWAY_KM), cz);
			return;
		}
		const hh = Math.tan((camera.fov * Math.PI) / 360) * camera.near;
		const hw = hh * camera.aspect;
		let lift = 0;
		for (const [ox, oy, oz] of [
			[0, 0, 0],
			[-hw, -hh, -camera.near],
			[hw, -hh, -camera.near],
			[-hw, hh, -camera.near],
			[hw, hh, -camera.near]
		]) {
			_corner.set(ox, oy, oz).applyQuaternion(camera.quaternion);
			const px = dx + _corner.x;
			const py = dy + _corner.y;
			const pz = dz + _corner.z;
			const r = Math.hypot(px, py, pz);
			if (r < 1e-12) continue;
			_dirBF.set(px / r, py / r, pz / r).applyQuaternion(surface.invQuat);
			const sKm = surface.radialKm([_dirBF.x, _dirBF.y, _dirBF.z]);
			const wall = kmToScene((sKm ?? radiusKm) + LANDED_KEEP_AWAY_KM);
			if (wall - r > lift) lift = wall - r;
		}
		if (lift <= 0) return;
		// Radial lift raises every sample point by ~the same amount (they sit
		// metres apart on a planet-sized radius), so one pass settles it.
		const k = lift / dist;
		camera.position.set(
			camera.position.x + dx * k,
			camera.position.y + dy * k,
			camera.position.z + dz * k
		);
		return;
	}

	// The bounding sphere gates the sampling, but never becomes the wall: for a
	// lumpy model it sits well outside the surface, and falling back to it would
	// fling a close-up camera out by most of a radius.
	if (dist >= kmToScene((surface?.outerRadiusKm ?? radiusKm) + clearanceKm)) return;

	let wallKm = radiusKm;
	if (surface && dist > 1e-9) {
		_dirBF.set(dx / dist, dy / dist, dz / dist).applyQuaternion(surface.invQuat);
		wallKm = surface.radialKm([_dirBF.x, _dirBF.y, _dirBF.z]) ?? radiusKm;
	}
	// The cap keeps the focused object itself reachable; clamping against the
	// focused body (focusDist 0) has nothing to stay clear of.
	const wallScene = kmToScene(wallKm + clearanceKm);
	const wall = focusDist > 0 ? Math.min(wallScene, focusDist) : wallScene;
	if (dist >= wall) return;

	if (dist < 1e-9) {
		// Camera exactly at center: pick an arbitrary radial to escape along.
		dx = 0;
		dy = wall;
		dz = 0;
	} else {
		// The push is radial, so it leaves the sampled direction — and the wall
		// on it — unchanged; one pass settles.
		const k = wall / dist;
		dx *= k;
		dy *= k;
		dz *= k;
	}
	camera.position.set(cx + dx, cy + dy, cz + dz);
}

/**
 * The band of sky the reader may look from, in the frame {@link
 * clampCameraToLimits} works in: scene units for the distance, body-fixed
 * degrees for the angles — the same degrees the camera reports back.
 */
export interface CameraBand {
	minDistance?: number;
	maxDistance?: number;
	minLat?: number;
	maxLat?: number;
	minLon?: number;
	maxLon?: number;
}

/**
 * Hold the place the camera orbits from inside the band the host allows the
 * reader. It is given from the origin's body, so it reads straight off as the
 * lat, lon and distance {@link SpaceMap.getCamera} reports, and goes back the
 * same way.
 *
 * Reader input only: the caller decides when a move is the reader's, and a
 * programmatic flight is never clamped. Run it before the surface clamps —
 * those push the camera out along its own radial and so leave lat and lon as
 * this left them, where the other order would let a limit push the camera
 * through the ground.
 */
export function clampCameraToLimits(
	cam: Vector3,
	band: CameraBand,
	bodyQuat?: [number, number, number, number]
): void {
	const { latitude, longitude, distance } = cartesianToSpherical(
		[cam.x, cam.y, cam.z],
		[0, 0, 0],
		bodyQuat
	);
	const lat = Math.min(Math.max(latitude, band.minLat ?? -90), band.maxLat ?? 90);
	const lon = clampLongitude(longitude, band.minLon, band.maxLon);
	const dist = Math.min(
		Math.max(distance, band.minDistance ?? 0),
		band.maxDistance ?? Number.POSITIVE_INFINITY
	);
	if (lat === latitude && lon === longitude && dist === distance) return;
	const [x, y, z] = sphericalToCartesian([0, 0, 0], lat, lon, dist, bodyQuat);
	cam.set(x, y, z);
}
