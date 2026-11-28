import { describe, expect, it } from 'vitest';
import { Quaternion, Vector3 } from 'three';
import { AU_SCALE } from '#lib/math/units.ts';
import {
	bodyCentre,
	GroundDirections,
	resolveAnchor,
	rotateByQuaternion,
	surfaceDirection
} from './anchor';
import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
import { OrbitalSource } from '#lib/fetch/position/format.ts';
import type { PositionedBody } from '#lib/types/objects.ts';
import type { Vec3 } from '#lib/scene/animation/math.ts';

const AU_KM = 149597870.7;

/** A body at a known place, with a measured radius and no orientation data —
 *  the surface path then falls back to the unrotated sphere. */
function fakeCtx(
	body: Partial<PositionedBody> & { position: [number, number, number] | null }
): ContextManager {
	const full = {
		data: { id: 'test', radiusKm: 1000 },
		...body
	} as unknown as PositionedBody;
	return {
		getBody: (id: string) => (id === 'test' ? full : undefined),
		place: (asked: PositionedBody) => asked.position
	} as unknown as ContextManager;
}

describe('resolveAnchor', () => {
	it('is the body itself without an offset', () => {
		const ctx = fakeCtx({ position: [1, 2, 3] });
		expect(resolveAnchor({ body: 'test' }, ctx, 2460000)).toEqual([1, 2, 3]);
	});

	it('is null while the body is not loaded', () => {
		const ctx = fakeCtx({ position: [0, 0, 0] });
		expect(resolveAnchor({ body: 'elsewhere' }, ctx, 2460000)).toBeNull();
	});

	it('is null while the body has no place', () => {
		const ctx = fakeCtx({ position: null });
		expect(resolveAnchor({ body: 'test' }, ctx, 2460000)).toBeNull();
		expect(resolveAnchor({ body: 'test', latitude: 0, longitude: 0 }, ctx, 2460000)).toBeNull();
	});

	it('turns an ecliptic offset in km into the scene axes', () => {
		const ctx = fakeCtx({ position: [0, 0, 0] });
		const oneAu = resolveAnchor({ body: 'test', offsetKm: [AU_KM, 0, 0] }, ctx, 2460000);
		expect(oneAu?.[0]).toBeCloseTo(AU_SCALE, 6);
		// Ecliptic +z is scene +y, and ecliptic +y is scene −z.
		const north = resolveAnchor({ body: 'test', offsetKm: [0, 0, AU_KM] }, ctx, 2460000);
		expect(north?.[1]).toBeCloseTo(AU_SCALE, 6);
		const along = resolveAnchor({ body: 'test', offsetKm: [0, AU_KM, 0] }, ctx, 2460000);
		expect(along?.[2]).toBeCloseTo(-AU_SCALE, 6);
	});

	it('reads a time-dependent offset at the date of the frame', () => {
		const ctx = fakeCtx({ position: [0, 0, 0] });
		const anchor = { body: 'test', offsetKm: (jd: number) => [jd - 2460000, 0, 0] as const };
		expect(resolveAnchor(anchor, ctx, 2460001)?.[0]).toBeCloseTo(AU_SCALE / AU_KM, 12);
	});

	it('puts a surface anchor one radius out, and altitude above that', () => {
		const ctx = fakeCtx({ position: [0, 0, 0] });
		const surface = resolveAnchor({ body: 'test', latitude: 0, longitude: 0 }, ctx, 2460000)!;
		expect(Math.hypot(...surface)).toBeCloseTo((1000 * AU_SCALE) / AU_KM, 12);
		const up = resolveAnchor(
			{ body: 'test', latitude: 0, longitude: 0, altitudeKm: 1000 },
			ctx,
			2460000
		)!;
		expect(Math.hypot(...up)).toBeCloseTo((2000 * AU_SCALE) / AU_KM, 12);
	});

	it('sends the north pole to scene +y and the prime meridian to +x', () => {
		const ctx = fakeCtx({ position: [0, 0, 0] });
		const scale = (1000 * AU_SCALE) / AU_KM;
		const pole = resolveAnchor({ body: 'test', latitude: 90, longitude: 0 }, ctx, 2460000)!;
		expect(pole[1]).toBeCloseTo(scale, 12);
		const meridian = resolveAnchor({ body: 'test', latitude: 0, longitude: 0 }, ctx, 2460000)!;
		expect(meridian[0]).toBeCloseTo(scale, 12);
	});
});

describe('surfaceDirection', () => {
	it('is a unit vector for any place', () => {
		for (const [lat, lon] of [
			[0, 0],
			[45, 30],
			[-60, 200],
			[90, 0]
		]) {
			expect(Math.hypot(...surfaceDirection(lat, lon))).toBeCloseTo(1, 12);
		}
	});

	it('sends longitude east, away from scene +z', () => {
		const east = surfaceDirection(0, 90);
		expect(east[0]).toBeCloseTo(0, 12);
		expect(east[2]).toBeCloseTo(-1, 12);
	});
});

describe('on a drawn ellipsoid', () => {
	const MARS = { a: 3396.19, b: 3396.19, c: 3376.2 };
	/** Latitude of a direction from the centre. */
	const centric = ([x, y, z]: Vec3) => (Math.atan2(y, Math.hypot(x, z)) * 180) / Math.PI;

	it('points at the place the mesh draws at that latitude', () => {
		// Jezero: the mesh puts 18.44 degrees at a direction 0.1 degrees nearer
		// the equator, 6 km on the ground.
		const dir = surfaceDirection(18.44, 77.45, MARS);
		const lat = (18.44 * Math.PI) / 180;
		const lon = (77.45 * Math.PI) / 180;
		const drawn = new Vector3(
			MARS.a * Math.cos(lat) * Math.cos(lon),
			MARS.c * Math.sin(lat),
			-MARS.b * Math.cos(lat) * Math.sin(lon)
		).normalize();
		expect(dir[0]).toBeCloseTo(drawn.x, 12);
		expect(dir[1]).toBeCloseTo(drawn.y, 12);
		expect(dir[2]).toBeCloseTo(drawn.z, 12);
		expect(centric(dir)).toBeCloseTo(18.3387, 4);
	});

	it('keeps the direction on a sphere', () => {
		const sphere = { a: 1000, b: 1000, c: 1000 };
		const dir = surfaceDirection(40, 10, sphere);
		const plain = surfaceDirection(40, 10);
		dir.forEach((v, i) => expect(v).toBeCloseTo(plain[i], 12));
	});

	it('places a surface anchor where the mesh draws its latitude', () => {
		const ctx = fakeCtx({ position: [0, 0, 0], drawnRadii: MARS });
		const at = resolveAnchor({ body: 'test', latitude: 18.44, longitude: 77.45 }, ctx, 2460000)!;
		expect(centric(at)).toBeCloseTo(18.3387, 4);
	});

	it('moves a set of directions once for the same radii', () => {
		const ground = new GroundDirections();
		const dirs = new Float64Array(surfaceDirection(18.44, 77.45));
		const first = ground.of(dirs, MARS);
		expect(ground.of(dirs, MARS)).toBe(first);
		expect(centric([first[0], first[1], first[2]])).toBeCloseTo(18.3387, 4);
		expect(ground.of(dirs, undefined)).toBe(dirs);
	});
});

describe('rotateByQuaternion', () => {
	it('turns a vector the way three does', () => {
		const q = new Quaternion().setFromAxisAngle(new Vector3(0, 1, 0), Math.PI / 3);
		const expected = new Vector3(1, 2, 3).applyQuaternion(q);
		const out = [0, 0, 0];
		rotateByQuaternion(q, 1, 2, 3, out, 0);
		expect(out[0]).toBeCloseTo(expected.x, 12);
		expect(out[1]).toBeCloseTo(expected.y, 12);
		expect(out[2]).toBeCloseTo(expected.z, 12);
	});

	it('writes where it is told to', () => {
		const out = new Float64Array(6);
		rotateByQuaternion(new Quaternion(), 1, 2, 3, out, 3);
		expect([...out]).toEqual([0, 0, 0, 1, 2, 3]);
	});
});

describe('bodyCentre', () => {
	const JD = 2460000;
	/** A scene that answers each read with the next of `places`, and keeps what
	 *  it was asked. */
	const sceneCtx = (...places: (Vec3 | null)[]) => {
		const asked: [PositionedBody, number][] = [];
		const ctx = {
			place: (body: PositionedBody, jd: number) => {
				asked.push([body, jd]);
				return places.shift() ?? null;
			}
		} as unknown as ContextManager;
		return { ctx, asked };
	};
	const moon = { data: { id: 'moon' }, position: [1, 1, 1] } as unknown as PositionedBody;

	it('is where the scene places the body at the date asked, not where it was left', () => {
		// The frame loop skips a hidden body, so its `position` can be of another date.
		const { ctx, asked } = sceneCtx([5, 2, 0]);
		expect(bodyCentre(moon, ctx, JD)).toEqual([5, 2, 0]);
		expect(asked).toEqual([[moon, JD]]);
	});

	it('is nowhere while the scene has no place for the body', () => {
		const { ctx } = sceneCtx(null);
		expect(bodyCentre(moon, ctx, JD)).toBeNull();
	});

	it('is nowhere for a probe until the scene can place it, and asks on every read', () => {
		const probe = {
			data: { id: 'probe', orbitalSource: OrbitalSource.SPICE_PROBE },
			position: null
		} as unknown as PositionedBody;
		const { ctx, asked } = sceneCtx(null, [1, 2, 3]);
		expect(bodyCentre(probe, ctx, JD)).toBeNull();
		expect(bodyCentre(probe, ctx, JD)).toEqual([1, 2, 3]);
		expect(asked).toEqual([
			[probe, JD],
			[probe, JD]
		]);
	});
});
