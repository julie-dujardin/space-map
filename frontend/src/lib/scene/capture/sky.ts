/**
 * The scene at one date, as a scenario reads it: where bodies are, which way
 * they face and where the Sun stands, and searches over dates for a moment.
 */

import { bodyQuaternion } from '#lib/math/orientation.ts';
import { kmToScene } from '#lib/math/units.ts';
import { effectiveRadiusKm } from '#lib/types/objects.ts';
import { dateToJD } from '#lib/time/jd.ts';
import { SUN_ID } from '#lib/constants.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { rotateByQuaternion, surfaceDirection } from '#lib/scene/extensions/anchor.ts';
import { cross, dot, normalize, scale, sub } from './path';

const RAD = Math.PI / 180;

export interface Sky {
	jd: number;
	/** The body's centre, in scene units from the barycentre. */
	centre(id: string): Vec3;
	radiusKm(id: string): number;
	/** Body-fixed east, north and up at a place on the body, on scene axes. */
	localFrame(id: string, lat: number, lon: number): { east: Vec3; north: Vec3; up: Vec3 };
	/** How high the Sun stands over a place, in degrees. */
	sunElevation(id: string, lat: number, lon: number): number;
	/** Which way `id` moves against `from`, as a unit vector. It reads both
	 *  a second either side, which leaves them placed there for the rest of
	 *  the frame: read it after their places. */
	heading(id: string, from: string): Vec3;
	/** Body-fixed latitude and east longitude of the point under the Sun. */
	subsolar(id: string): { lat: number; lon: number };
}

/** The last heading each body was seen to take, for a frame that cannot tell. */
const lastHeading = new Map<string, Vec3>();

export function makeSky(ctx: ContextManager, jd: number): Sky {
	const body = (id: string) => {
		const b = ctx.getBody(id);
		if (!b) throw new Error(`[capture] ${id} is not loaded`);
		return b;
	};
	const centre = (id: string): Vec3 => {
		const at = ctx.place(body(id), jd);
		if (!at) throw new Error(`[capture] ${id} has no place at jd ${jd}`);
		return at;
	};
	/** `v` turned from the body's own axes onto the scene's, or back. */
	const turn = (id: string, v: Vec3, back = false): Vec3 => {
		const b = body(id);
		const q = b.orientation ? bodyQuaternion(b.orientation, jd, b.nutPrec) : null;
		if (!q) return v;
		const out: Vec3 = [0, 0, 0];
		rotateByQuaternion(back ? q.clone().invert() : q, v[0], v[1], v[2], out, 0);
		return out;
	};
	const localFrame = (id: string, lat: number, lon: number) => {
		const up = normalize(turn(id, surfaceDirection(lat, lon)));
		const pole = normalize(turn(id, [0, 1, 0]));
		const east = normalize(cross(pole, up));
		return { east, north: cross(up, east), up };
	};
	return {
		jd,
		centre,
		radiusKm: (id) => effectiveRadiusKm(body(id).data),
		localFrame,
		heading(id, from) {
			const dt = 1 / 86400;
			const rel = (at: number) => {
				const a = ctx.place(body(id), at);
				const b = ctx.place(body(from), at);
				return a && b ? sub(a, b) : null;
			};
			const before = rel(jd - dt);
			const after = rel(jd + dt);
			const key = `${id}|${from}`;
			const step = before && after ? sub(after, before) : null;
			if (step && Math.hypot(...step) > 0) lastHeading.set(key, normalize(step));
			// While the scene holds its date every date reads the same place.
			const known = lastHeading.get(key);
			if (!known) throw new Error(`[capture] ${id} does not move against ${from} at jd ${jd}`);
			return known;
		},
		subsolar(id) {
			const [x, y, z] = turn(id, normalize(sub(centre(SUN_ID), centre(id))), true);
			return { lat: Math.asin(y) / RAD, lon: Math.atan2(-z, x) / RAD };
		},
		sunElevation(id, lat, lon) {
			const { up } = localFrame(id, lat, lon);
			const toSun = normalize(sub(centre(SUN_ID), centre(id)));
			return Math.asin(dot(up, toSun)) / RAD;
		}
	};
}

export const jdOf = (iso: string): number => dateToJD(new Date(iso));

/** The first date from `from` in steps of `stepDays` at which `test` holds,
 *  bisected down to a second. */
export function firstWhen(
	skyAt: (jd: number) => Sky,
	from: number,
	test: (sky: Sky) => boolean,
	{ stepDays = 1 / 1440, maxDays = 2 } = {}
): number {
	let a = from;
	if (test(skyAt(a))) return a;
	for (let b = from + stepDays; b <= from + maxDays; b += stepDays) {
		if (test(skyAt(b))) {
			let lo = a;
			let hi = b;
			while (hi - lo > 1 / 86400) {
				const mid = (lo + hi) / 2;
				if (test(skyAt(mid))) hi = mid;
				else lo = mid;
			}
			return hi;
		}
		a = b;
	}
	throw new Error(`[capture] nothing found within ${maxDays} days of jd ${from}`);
}

/** Whether `body` stands in the shadow of `of`, which is a sphere here. */
export function shadowed(sky: Sky, body: string, of: string): boolean {
	const sun = sky.centre(SUN_ID);
	const at = sub(sky.centre(body), sky.centre(of));
	const away = normalize(sub(sky.centre(of), sun));
	const along = dot(at, away);
	if (along <= 0) return false;
	const off = Math.hypot(...sub(at, scale(away, along)));
	return off < kmToScene(sky.radiusKm(of));
}
