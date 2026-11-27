import { describe, expect, it } from 'vitest';
import { monotone, spline, travelPose, zoomPath } from './path';

describe('zoomPath', () => {
	it('starts at the first view and ends at the second', () => {
		const path = zoomPath(1e-6, 1e3, 50);
		const start = path.at(0);
		const end = path.at(path.span);
		expect(start.u).toBeCloseTo(0, 9);
		expect(start.w / 1e-6).toBeCloseTo(1, 9);
		expect(end.u / 50).toBeCloseTo(1, 9);
		expect(end.w / 1e3).toBeCloseTo(1, 9);
	});

	it('pulls out wider than either end to cross a long way', () => {
		const path = zoomPath(1, 1, 1000);
		expect(path.at(path.span / 2).w).toBeGreaterThan(100);
	});

	it('only zooms between two views of one place', () => {
		const path = zoomPath(1, 1e6, 0);
		expect(path.at(path.span / 2).u).toBe(0);
		expect(path.at(path.span).w / 1e6).toBeCloseTo(1, 9);
	});
});

describe('travelPose', () => {
	it('holds each end pose at its end', () => {
		const a = { eye: [0, 0, 10] as const, look: [0, 0, 0] as const, up: [0, 1, 0] as const };
		const b = { eye: [100, 0, 0] as const, look: [100, 0, -2] as const, up: [0, 1, 0] as const };
		const at = (t: number) =>
			travelPose(
				{ eye: [...a.eye], look: [...a.look], up: [...a.up] },
				{ eye: [...b.eye], look: [...b.look], up: [...b.up] },
				t
			);
		at(0).eye.forEach((v, k) => expect(v).toBeCloseTo(a.eye[k], 9));
		at(1).eye.forEach((v, k) => expect(v).toBeCloseTo(b.eye[k], 9));
	});
});

describe('monotone', () => {
	const curve = monotone([
		[0, 0],
		[0.5, 10],
		[0.6, 10],
		[1, -2]
	]);

	it('passes through its points', () => {
		expect(curve(0)).toBe(0);
		expect(curve(0.5)).toBeCloseTo(10, 12);
		expect(curve(1)).toBe(-2);
	});

	it('never overshoots a key', () => {
		for (let x = 0; x <= 1; x += 0.001) {
			expect(curve(x)).toBeLessThanOrEqual(10 + 1e-9);
			expect(curve(x)).toBeGreaterThanOrEqual(-2 - 1e-9);
		}
		for (let x = 0.5; x <= 0.6; x += 0.001) expect(curve(x)).toBeCloseTo(10, 9);
	});
});

describe('spline', () => {
	// Far apart, then close together, round a bend: like a pass slowing for a gap.
	const keys: [number, [number, number, number]][] = [
		[0, [300000, 0, 0]],
		[0.4, [6000, 2000, 0]],
		[0.6, [400, 300, 0]],
		[0.7, [0, 0, 0]],
		[0.8, [-500, -300, -200]],
		[1, [-3000, -9000, -8000]]
	];
	const curve = spline(keys);

	it('passes through its points at their times', () => {
		for (const [x, p] of keys) curve(x).forEach((v, k) => expect(v).toBeCloseTo(p[k], 6));
	});

	it('never turns back on itself', () => {
		let last = curve(0);
		let step = null as [number, number, number] | null;
		for (let x = 0.0005; x <= 1; x += 0.0005) {
			const p = curve(x);
			const d: [number, number, number] = [p[0] - last[0], p[1] - last[1], p[2] - last[2]];
			if (step) {
				const dot = d[0] * step[0] + d[1] * step[1] + d[2] * step[2];
				expect(dot).toBeGreaterThan(0);
			}
			step = d;
			last = p;
		}
	});
});
