/**
 * Views: where the camera stands and what it looks at, set against bodies at
 * one date.
 */

import { kmToScene } from '#lib/math/units.ts';
import { eclipticToScene } from '#lib/math/travel/state.ts';
import { SUN_ID } from '#lib/constants.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import { add, cross, dot, normalize, scale, sub, type ScenePose } from './path';
import type { View } from './scenario';
import type { Sky } from './sky';

const RAD = Math.PI / 180;
const ECLIPTIC_NORTH: Vec3 = [0, 1, 0];
/** Kilometres in a parsec. */
const PC_KM = 3.085677581491367e13;

/** A direction given on ecliptic J2000 axes, on scene axes. */
export function eclipticDir(v: Vec3): Vec3 {
	const [x, y, z] = eclipticToScene(v);
	return normalize([x, y, z]);
}

/** `heading` degrees from north toward east and `pitch` above the horizon,
 *  in a local frame. */
function pointing(
	{ east, north, up }: { east: Vec3; north: Vec3; up: Vec3 },
	heading: number,
	pitch: number
): Vec3 {
	const h = heading * RAD;
	const v = pitch * RAD;
	return add(
		scale(add(scale(north, Math.cos(h)), scale(east, Math.sin(h))), Math.cos(v)),
		scale(up, Math.sin(v))
	);
}

/** Looking at `body` from `distanceKm` along the line from `from`, raised by
 *  `elevation` degrees out of the ecliptic and swung by `swing` degrees. It
 *  does not turn with the body. */
export const facing =
	(
		body: string,
		from: string,
		p: { distanceKm: number; elevation?: number; swing?: number }
	): View =>
	(sky) => {
		const toward = normalize(sub(sky.centre(from), sky.centre(body)));
		const lon = (Math.atan2(-toward[2], toward[0]) / RAD + (p.swing ?? 0)) * RAD;
		const lat = (Math.asin(toward[1]) / RAD + (p.elevation ?? 0)) * RAD;
		const dir = eclipticDir([
			Math.cos(lat) * Math.cos(lon),
			Math.cos(lat) * Math.sin(lon),
			Math.sin(lat)
		]);
		return {
			ref: body,
			eye: scale(dir, kmToScene(p.distanceKm)),
			look: [0, 0, 0],
			up: ECLIPTIC_NORTH
		};
	};

export interface GroundParams {
	lat: number;
	lon: number;
	/** Above the body's mean radius. */
	altKm: number;
	/** Degrees from north toward east. */
	heading: number;
	/** Degrees above the horizontal; negative looks down. */
	pitch: number;
	/** How far off the point looked at is: what the view takes in. */
	rangeKm?: number;
}

/** Over a place on the body, turning with it. */
export const ground =
	(body: string, p: GroundParams): View =>
	(sky) => {
		const frame = sky.localFrame(body, p.lat, p.lon);
		const eye = scale(frame.up, kmToScene(sky.radiusKm(body) + p.altKm));
		const range = kmToScene(p.rangeKm ?? Math.max(p.altKm * 4, 20));
		const look = add(eye, scale(pointing(frame, p.heading, p.pitch), range));
		return { ref: body, eye, look, up: frame.up };
	};

/** Standing at a place on `host`, looking toward `target` and `dropDeg`
 *  below it, with the place's vertical up. The point looked at is `rangeKm`
 *  off along that line: what a move to or from this view takes as its size. */
export const groundTo =
	(
		host: string,
		p: { lat: number; lon: number; altKm: number; rangeKm?: number; dropDeg?: number },
		target: string
	): View =>
	(sky) => {
		const { up } = sky.localFrame(host, p.lat, p.lon);
		const eye = scale(up, kmToScene(sky.radiusKm(host) + p.altKm));
		let dir = normalize(sub(sub(sky.centre(target), sky.centre(host)), eye));
		if (p.dropDeg) {
			const raise = normalize(sub(up, scale(dir, dot(up, dir))));
			const d = p.dropDeg * RAD;
			dir = sub(scale(dir, Math.cos(d)), scale(raise, Math.sin(d)));
		}
		return { ref: host, eye, look: add(eye, scale(dir, kmToScene(p.rangeKm ?? 50))), up };
	};

export interface AroundParams {
	distanceKm: number;
	/** Degrees from north toward east, of the eye seen from the target. */
	azimuth: number;
	/** Degrees of the eye above the target's horizon. */
	elevation: number;
	/** How high above the target's origin the view is centred. */
	lookUpKm?: number;
	/** How far east and north of the target's origin the view is centred:
	 *  on a part of it, such as a rover's arm. */
	eastKm?: number;
	northKm?: number;
	/** Degrees the view is turned about its own axis, its top to the right. */
	roll?: number;
}

/** Looking at `target`, which stands at `lat`, `lon` on `host`, from a place
 *  set in the host's local frame there: a rover on its ground, say. */
export const around =
	(target: string, host: string, lat: number, lon: number, p: AroundParams): View =>
	(sky) => {
		const frame = sky.localFrame(host, lat, lon);
		const { east, north, up } = frame;
		const look = add(
			scale(up, kmToScene(p.lookUpKm ?? 0)),
			add(scale(east, kmToScene(p.eastKm ?? 0)), scale(north, kmToScene(p.northKm ?? 0)))
		);
		const dir = pointing(frame, p.azimuth, p.elevation);
		const r = (p.roll ?? 0) * RAD;
		// The eye looks along -dir.
		const right = normalize(cross(up, dir));
		const top = r ? add(scale(up, Math.cos(r)), scale(right, Math.sin(r))) : up;
		return { ref: target, eye: add(look, scale(dir, kmToScene(p.distanceKm))), look, up: top };
	};

export interface ChaseParams {
	/** Behind `body` on the line from what it heads for. */
	backKm: number;
	/** Off that line, toward the ecliptic north and to the side. */
	upKm?: number;
	sideKm?: number;
	/** 0 looks at `toward`, 1 at `body`. */
	lookBack?: number;
}

/** Just behind `body`, looking past it at `toward`. */
export const chase =
	(body: string, toward: string, p: ChaseParams): View =>
	(sky) => {
		const ahead = sub(sky.centre(toward), sky.centre(body));
		const dir = normalize(ahead);
		const side = normalize(cross(dir, ECLIPTIC_NORTH));
		const up = cross(side, dir);
		const eye = add(
			add(scale(dir, -kmToScene(p.backKm)), scale(up, kmToScene(p.upKm ?? 0))),
			scale(side, kmToScene(p.sideKm ?? 0))
		);
		const look = scale(ahead, 1 - (p.lookBack ?? 0));
		return { ref: body, eye, look, up };
	};

export interface TrailParams {
	/** Behind `body` along its motion against `host`. */
	backKm: number;
	/** Away from `host`'s centre. */
	upKm: number;
	/** To the side, right of the motion with `host` below. */
	sideKm?: number;
	/** The point looked at, ahead of `body` along its motion. */
	aheadKm?: number;
}

/** Following `body` as it moves against `host`, with `host` below. */
export const trailing =
	(body: string, host: string, p: TrailParams): View =>
	(sky) => {
		const radial = normalize(sub(sky.centre(body), sky.centre(host)));
		const dir = sky.heading(body, host);
		const side = normalize(cross(dir, radial));
		const up = cross(side, dir);
		const eye = add(
			add(scale(dir, -kmToScene(p.backKm)), scale(up, kmToScene(p.upKm))),
			scale(side, kmToScene(p.sideKm ?? 0))
		);
		return { ref: body, eye, look: scale(dir, kmToScene(p.aheadKm ?? 0)), up };
	};

/** Galactic longitude and latitude to a scene direction (IAU 1958 pole and
 *  origin, through J2000 equatorial and ecliptic axes). */
export function galacticDir(l: number, b: number): Vec3 {
	const cb = Math.cos(b * RAD);
	const g: Vec3 = [cb * Math.cos(l * RAD), cb * Math.sin(l * RAD), Math.sin(b * RAD)];
	// Galactic to equatorial J2000: the transpose of the usual matrix.
	const m = [
		[-0.0548755604, -0.8734370902, -0.4838350155],
		[0.4941094279, -0.44482963, 0.7469822445],
		[-0.867666149, -0.1980763734, 0.4559837762]
	];
	const eq: Vec3 = [
		m[0][0] * g[0] + m[1][0] * g[1] + m[2][0] * g[2],
		m[0][1] * g[0] + m[1][1] * g[1] + m[2][1] * g[2],
		m[0][2] * g[0] + m[1][2] * g[1] + m[2][2] * g[2]
	];
	// Equatorial to ecliptic: a turn about x by the obliquity.
	const e = 23.4392911 * RAD;
	return eclipticDir([
		eq[0],
		Math.cos(e) * eq[1] + Math.sin(e) * eq[2],
		-Math.sin(e) * eq[1] + Math.cos(e) * eq[2]
	]);
}

/** Galactic longitude and latitude of a scene direction, in degrees. */
export function galacticOf(v: Vec3): { l: number; b: number } {
	const d = normalize(v);
	const x = dot(d, galacticDir(0, 0));
	const y = dot(d, galacticDir(90, 0));
	const z = dot(d, galacticDir(0, 90));
	return { l: (Math.atan2(y, x) / RAD + 360) % 360, b: Math.asin(z) / RAD };
}

/** Kiloparsecs in scene units. */
const kpc = (v: number): number => kmToScene(v * 1000 * PC_KM);

/** Placed in the Galaxy, with the Galactic north up: the eye and the point
 *  looked at in kpc from the Sun toward the Galactic centre, toward
 *  longitude 90° and toward the north pole. */
export const galactic =
	(p: { eye: [number, number, number]; look: [number, number, number] }): View =>
	() => {
		const x = galacticDir(0, 0);
		const y = galacticDir(90, 0);
		const z = galacticDir(0, 90);
		const at = (v: [number, number, number]): Vec3 =>
			add(add(scale(x, kpc(v[0])), scale(y, kpc(v[1]))), scale(z, kpc(v[2])));
		return { ref: SUN_ID, eye: at(p.eye), look: at(p.look), up: z };
	};

/** A point `pc` parsecs from the Sun toward Galactic `l`, `b`, as kpc on the
 *  axes of {@link galactic}. */
export function galacticPoint(l: number, b: number, pc: number): [number, number, number] {
	const cb = Math.cos(b * RAD);
	const k = pc / 1000;
	return [k * cb * Math.cos(l * RAD), k * cb * Math.sin(l * RAD), k * Math.sin(b * RAD)];
}

/** `view` as it stands at `jd()`, kept there against its body's centre: a
 *  start that does not follow moons the clock now whirls round. */
export function frozen(view: View, skyAt: (jd: number) => Sky, jd: () => number): View {
	let pose: ScenePose | null = null;
	return () => (pose ??= view(skyAt(jd())));
}

/** `view` as it stands at `jd()`, held there against the Sun: a way that
 *  bodies the clock now races along do not carry off. */
export function pinned(view: View, skyAt: (jd: number) => Sky, jd: () => number): View {
	let pose: ScenePose | null = null;
	return () => {
		if (pose) return pose;
		const sky = skyAt(jd());
		const p = view(sky);
		const c = sub(sky.centre(p.ref), sky.centre(SUN_ID));
		pose = { ref: SUN_ID, eye: add(p.eye, c), look: add(p.look, c), up: p.up };
		return pose;
	};
}
