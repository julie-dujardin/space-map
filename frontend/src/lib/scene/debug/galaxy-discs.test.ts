import { Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { discAxes, edgeAngle, farSide } from './galaxy-discs';
import type { Vec3 } from '#lib/scene/starfield/tree.ts';

const DEG = Math.PI / 180;

/** ICRS direction of an ra/dec (degrees). */
function sky(ra: number, dec: number): Vec3 {
	return [
		Math.cos(dec * DEG) * Math.cos(ra * DEG),
		Math.cos(dec * DEG) * Math.sin(ra * DEG),
		Math.sin(dec * DEG)
	];
}

/** The part of `v` across the line of sight `dir`. */
function onSky(v: Vector3, dir: Vec3): Vector3 {
	const sight = new Vector3(...dir);
	return v.clone().addScaledVector(sight, -v.dot(sight));
}

function close(a: Vector3, b: Vec3): void {
	expect(a.distanceTo(new Vector3(...b))).toBeLessThan(1e-9);
}

const FACE_ON = { axisRatio: null, positionAngle: 0, inclination: 0 };
/** Two IDs on either side of the hash. */
const FAR = [1, 2, 3, 4, 5, 6, 7, 8].find((id) => farSide(id) === 1)!;
const NEAR = [1, 2, 3, 4, 5, 6, 7, 8].find((id) => farSide(id) === -1)!;

describe('a galaxy disc in ICRS', () => {
	it('lays the major axis north at PA 0 and east at PA 90', () => {
		const at = sky(0, 0);
		close(discAxes(at, FACE_ON, FAR).major, [0, 0, 1]);
		close(discAxes(at, { ...FACE_ON, positionAngle: 90 }, FAR).major, [0, 1, 0]);
		// At ra 90°, east is toward ra 180°.
		close(discAxes(sky(90, 0), { ...FACE_ON, positionAngle: 90 }, FAR).major, [-1, 0, 0]);
	});

	it('takes north toward the pole away from the equator', () => {
		// At dec +60° on ra 0, north points back over the pole: −x and +z.
		const { major } = discAxes(sky(0, 60), FACE_ON, FAR);
		close(major, [-Math.sin(60 * DEG), 0, Math.cos(60 * DEG)]);
	});

	it('faces the Sun at inclination 0', () => {
		const at = sky(123, -45);
		const { normal } = discAxes(at, FACE_ON, FAR);
		expect(Math.abs(normal.dot(new Vector3(...at)))).toBeCloseTo(1, 12);
	});

	it('shows the axis ratio as cos i across the major axis', () => {
		const at = sky(10.68, 41.27);
		const tilted = discAxes(at, { axisRatio: null, positionAngle: 38, inclination: 77 }, FAR);
		expect(onSky(tilted.minor, at).length()).toBeCloseTo(Math.cos(77 * DEG), 12);
		expect(onSky(tilted.major, at).length()).toBeCloseTo(1, 12);
		expect(tilted.major.dot(tilted.minor)).toBeCloseTo(0, 12);
		// The sky part of the minor axis is 90° east of the major axis.
		const east = discAxes(at, { ...FACE_ON, positionAngle: 38 + 90 }, FAR).major;
		expect(onSky(tilted.minor, at).normalize().dot(east)).toBeCloseTo(1, 12);
	});

	it('takes the inclination from the axis ratio when HECATE gives none', () => {
		const at = sky(200, 10);
		const fromRatio = discAxes(at, { axisRatio: 0.5, positionAngle: 20, inclination: null }, FAR);
		const given = discAxes(at, { axisRatio: 0.5, positionAngle: 20, inclination: 60 }, FAR);
		close(fromRatio.minor, [given.minor.x, given.minor.y, given.minor.z]);
		// HECATE's inclination wins over the axis ratio.
		const hecate = discAxes(at, { axisRatio: 0.5, positionAngle: 20, inclination: 80 }, FAR);
		expect(onSky(hecate.minor, at).length()).toBeCloseTo(Math.cos(80 * DEG), 12);
	});

	it('is face-on with no axis ratio and no inclination', () => {
		const at = sky(50, 5);
		const { minor } = discAxes(at, { axisRatio: null, positionAngle: 70, inclination: null }, FAR);
		expect(minor.dot(new Vector3(...at))).toBeCloseTo(0, 12);
	});

	it('has unit axes at the celestial pole', () => {
		const { major, minor, normal } = discAxes([0, 0, 1], { ...FACE_ON, inclination: 40 }, FAR);
		for (const v of [major, minor, normal]) expect(v.length()).toBeCloseTo(1, 12);
	});
});

describe('the near side of a disc', () => {
	it('is fixed by the ID', () => {
		for (const id of [74489380, 101356816, 1e15 + 7]) expect(farSide(id)).toBe(farSide(id));
	});

	it('takes both sides across IDs', () => {
		const sides = new Set(Array.from({ length: 64 }, (_, k) => farSide(1_000_000 + k)));
		expect(sides).toEqual(new Set([1, -1]));
	});

	it('tips the minor axis away from the Sun or toward it by the hash', () => {
		const at = sky(30, 20);
		const shape = { axisRatio: null, positionAngle: 10, inclination: 50 };
		const sight = new Vector3(...at);
		expect(discAxes(at, shape, FAR).minor.dot(sight)).toBeCloseTo(Math.sin(50 * DEG), 12);
		expect(discAxes(at, shape, NEAR).minor.dot(sight)).toBeCloseTo(-Math.sin(50 * DEG), 12);
	});
});

describe('the edge of a disc', () => {
	const ARCMIN = DEG / 60;

	it('is the end of an isophotal diameter or of an LVG size below the Holmberg isophote', () => {
		const definitions = ['d25', 'd25-r', 'holmberg', 'below-holmberg', 'total-ks', null] as const;
		for (const definition of definitions) {
			expect(edgeAngle({ diameter: 10, definition })).toBeCloseTo(5 * ARCMIN, 15);
		}
	});

	it('puts a half-light radius at the half-light radius of its exponential', () => {
		// The shader draws exp(−3 r / edge); an exponential without an edge holds half its light within 1.678 scale lengths.
		const edge = edgeAngle({ diameter: 2, definition: 'half-light' });
		const x = (3 * ARCMIN) / edge;
		expect((1 + x) * Math.exp(-x)).toBeCloseTo(0.5, 3);
	});
});
