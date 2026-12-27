import { Matrix4, Vector3 } from 'three';
import { describe, expect, it } from 'vitest';
import { CASCADES, depthRange, lightTurn, planCascades } from './shadow-cascades';

const RAD = Math.PI / 180;
/** A Sun that many degrees high, in the south-east. */
const sunAt = (height: number) =>
	new Vector3(Math.cos(height * RAD), Math.SQRT2 * Math.sin(height * RAD), Math.cos(height * RAD))
		.divideScalar(Math.SQRT2)
		.normalize();

describe('lightTurn', () => {
	it.each([1, 30, 89.9, 90])('is a turn that takes z to a Sun %d° high', (height) => {
		const sun = height === 90 ? new Vector3(0, 1, 0) : sunAt(height);
		const turn = lightTurn(sun, new Matrix4());
		expect(turn.determinant()).toBeCloseTo(1, 9);
		expect(new Vector3(0, 0, 1).applyMatrix4(turn).distanceTo(sun)).toBeLessThan(1e-9);
	});

	it('puts a place in shadow under what casts on it', () => {
		const sun = sunAt(5);
		const toLight = lightTurn(sun, new Matrix4()).transpose();
		const top = new Vector3(20, 160, -30);
		const tip = top.clone().addScaledVector(sun, -top.y / sun.y);
		expect(tip.distanceTo(top)).toBeGreaterThan(1800);
		top.applyMatrix4(toLight);
		tip.applyMatrix4(toLight);
		expect(tip.x).toBeCloseTo(top.x, 6);
		expect(tip.y).toBeCloseTo(top.y, 6);
		expect(tip.z).toBeLessThan(top.z);
	});
});

describe('planCascades', () => {
	/** The corners of the picture at `reach`, for a picture as wide as high. */
	function corners(eye: Vector3, ahead: Vector3, spread: number, reach: number): Vector3[] {
		const right = new Vector3(0.3, 1, 0.2).cross(ahead).normalize();
		const up = new Vector3().crossVectors(ahead, right);
		return [0, 1, 2, 3].map((i) => {
			const angle = (i / 2 + 0.25) * Math.PI;
			return eye
				.clone()
				.addScaledVector(ahead, reach)
				.addScaledVector(right, reach * spread * Math.cos(angle))
				.addScaledVector(up, reach * spread * Math.sin(angle));
		});
	}

	it.each([
		['wide', 1.18, 1.7],
		['wide, high up', 1.18, 2000],
		['narrow', 0.5, 1.7]
	])('holds the whole view to 4 km and past the nearest thing: %s', (_, spread, nearest) => {
		const eye = new Vector3(8123.4, -4567.8, 910);
		for (let i = 0; i < 40; i++) {
			const ahead = new Vector3(Math.sin(i), Math.cos(i * 1.7), Math.sin(i * 0.6)).normalize();
			const squares = planCascades(eye, ahead, spread, nearest);
			const holds = (k: number, reach: number) =>
				[eye, ...corners(eye, ahead, spread, reach)].every(
					({ x, y }) =>
						Math.max(Math.abs(x - squares[k].x), Math.abs(y - squares[k].y)) <=
						squares[k].half * (1 + 1e-9)
				);
			expect(holds(0, Math.max(1.5 * nearest, 40))).toBe(true);
			expect(holds(CASCADES - 1, 4000)).toBe(true);
			for (let k = 1; k < CASCADES; k++) {
				expect(squares[k].half).toBeGreaterThan(squares[k - 1].half * 1.9);
			}
		}
	});

	it('stays put while the camera moves a little, and then moves by whole texels', () => {
		const eye = new Vector3(8000, 300, 0);
		const ahead = new Vector3(0, 0, -1);
		const seen = new Set<number>();
		for (let i = 0; i < 200; i++) {
			const [{ x, half }] = planCascades(eye, ahead, 1.18, 1.7 + i * 1e-3);
			const texels = (x / (2 * half)) * 1024;
			expect(Math.abs(texels - Math.round(texels))).toBeLessThan(1e-6);
			seen.add(x);
			eye.x += 0.25;
		}
		expect(seen.size).toBeGreaterThan(1);
		expect(seen.size).toBeLessThan(8);
	});
});

describe('depthRange', () => {
	it('spans every corner of the boxes', () => {
		const sun = sunAt(20);
		const boxes = [
			[-10, 0, -10, 10, 160, 10],
			[5000, -6, 200, 5300, 40, 500]
		];
		const { low, high } = depthRange(boxes, sun);
		const depths = boxes.flatMap((b) =>
			[0, 1, 2, 3, 4, 5, 6, 7].map((i) =>
				new Vector3(b[i & 1 ? 3 : 0], b[i & 2 ? 4 : 1], b[i & 4 ? 5 : 2]).dot(sun)
			)
		);
		expect(low).toBeCloseTo(Math.min(...depths), 6);
		expect(high).toBeCloseTo(Math.max(...depths), 6);
	});
});
