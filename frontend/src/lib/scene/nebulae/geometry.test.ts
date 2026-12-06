import { describe, expect, it } from 'vitest';
import { insideEllipse, nebulaAxes, planeCovariance, principal, skyAxes } from './geometry';

describe('the Gaussian of a nebula', () => {
	it('lays its major axis at the position angle, east of north, at two sigma', () => {
		// At ra 0, dec 0: north is +z, east is +y.
		const north = nebulaAxes([1000, 0, 0], 2, 1, 0)!;
		expect(north.a[2]).toBeCloseTo(1, 12);
		expect(north.b[1]).toBeCloseTo(0.5, 12);
		const east = nebulaAxes([1000, 0, 0], 2, 1, 90)!;
		expect(east.a[1]).toBeCloseTo(1, 12);
		expect(Math.abs(east.a[2])).toBeLessThan(1e-12);
	});

	it('takes the minor semi-axis for its depth, along the line of sight', () => {
		const { c } = nebulaAxes([0, 0, -500], 4, 2, 30)!;
		expect(c).toEqual([0, 0, -1]);
	});

	it('is a circle of the axes’ geometric mean with no angle, and none with no size', () => {
		const round = nebulaAxes([1000, 0, 0], 4, 1, NaN)!;
		expect(Math.hypot(...round.a)).toBeCloseTo(1, 12);
		expect(Math.hypot(...round.b)).toBeCloseTo(1, 12);
		expect(nebulaAxes([1000, 0, 0], NaN, NaN, 0)).toBeNull();
		expect(Math.hypot(...nebulaAxes([1000, 0, 0], 3, NaN, 0)!.b)).toBeCloseTo(1.5, 12);
	});
});

describe('the sky axes at a place', () => {
	it('are east, north and away, right-handed, and none at the Sun', () => {
		const { east, north, away } = skyAxes([0, 500, 500])!;
		expect(east[0]).toBeCloseTo(-1, 12);
		expect(north[2]).toBeCloseTo(Math.SQRT1_2, 12);
		expect(north[1]).toBeCloseTo(-Math.SQRT1_2, 12);
		const cross = [
			east[1] * north[2] - east[2] * north[1],
			east[2] * north[0] - east[0] * north[2],
			east[0] * north[1] - east[1] * north[0]
		];
		cross.forEach((c, j) => expect(c).toBeCloseTo(away[j], 12));
		expect(skyAxes([0, 0, 0])).toBeNull();
	});
});

describe('a Gaussian on the view plane', () => {
	it('is its sigma over its distance, ahead of the camera', () => {
		const ball = [
			[2, 0, 0],
			[0, 2, 0],
			[0, 0, 2]
		] as [number, number, number][];
		const [xx, xy, yy] = planeCovariance([0, 0, -100], ball);
		expect(xx).toBeCloseTo(4e-4, 12);
		expect(yy).toBeCloseTo(4e-4, 12);
		expect(xy).toBe(0);
	});

	it('gives its axes and holds the points within k sigma', () => {
		const covariance: [number, number, number] = [4, 0, 1];
		expect(principal(covariance)).toEqual([4, 1]);
		expect(insideEllipse(covariance, 3.9, 0, 2)).toBe(true);
		expect(insideEllipse(covariance, 0, 2.1, 2)).toBe(false);
		expect(insideEllipse([1, 1, 1], 0, 0, 2)).toBe(false);
	});
});
