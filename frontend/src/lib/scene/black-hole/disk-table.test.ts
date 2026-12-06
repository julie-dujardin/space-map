import { describe, expect, it } from 'vitest';
import { deflectionSampler } from './deflection-table';
import { diskCrossing, tableCrossing } from './disk-crossing';
import {
	DISK_TABLE_SIZE,
	diskSampler,
	diskSpan,
	diskTable,
	tableInverseRadius
} from './disk-table';
import { MU, orbitInverseRadius, sweptAngle } from './geodesic';

describe('the reference orbit', () => {
	it('is a straight line far from the hole', () => {
		// A line that passes at b: u = sin(φ) / b.
		const b = 1e4;
		for (const phi of [0.3, 1.2, Math.PI / 2, 2.4]) {
			expect(orbitInverseRadius(1 / (b * b), phi)! * b).toBeCloseTo(Math.sin(phi), 3);
		}
	});

	it('inverts the swept angle, before the apsis and after it', () => {
		for (const e2 of [1e-6, 0.01, 0.1, 0.9 * MU, 1.5 * MU, 3]) {
			for (const u of [1e-3, 0.02, 0.2, 0.3]) {
				if (e2 < u * u * (1 - u)) continue;
				const phi = sweptAngle(e2, u);
				expect(orbitInverseRadius(e2, phi)).toBeCloseTo(u, 9);
			}
		}
	});

	it('comes in, turns and leaves', () => {
		const e2 = 0.05;
		const path: number[] = [];
		for (let phi = 0.01; ; phi += 0.01) {
			const u = orbitInverseRadius(e2, phi);
			if (u === null) break;
			path.push(u);
		}
		const top = Math.max(...path);
		// The whole turn is past π by the ray's bend.
		expect(path.length * 0.01).toBeGreaterThan(Math.PI);
		expect(path[0]).toBeLessThan(top / 50);
		expect(path.at(-1)).toBeLessThan(top / 50);
		expect(path.indexOf(top) / path.length).toBeCloseTo(0.5, 1);
	});

	it('has no radius once the ray has left or reached the horizon', () => {
		expect(orbitInverseRadius(1e-4, 2 * Math.PI)).toBeNull();
		expect(orbitInverseRadius(3, 5)).toBeNull();
	});
});

describe('the inverse radius table', () => {
	const sample = diskSampler();

	it('is finite and holds a square', () => {
		const table = diskTable();
		expect(table.length).toBe(DISK_TABLE_SIZE * DISK_TABLE_SIZE);
		expect(table.every(Number.isFinite)).toBe(true);
	});

	it('ends inside 3 radii for a ray that the hole takes', () => {
		for (const e2 of [1.01 * MU, 1, 100]) {
			expect(tableInverseRadius(sample, e2, diskSpan(e2))).toBeGreaterThan(1 / 3);
		}
	});

	// The shader reads the way out of a ray as its way in, mirrored.
	it('follows the reference to 1e-4 of the radius on the way in, outside 3 radii', () => {
		let worst = 0;
		for (let i = 0; i < 120; i++) {
			const e = 10 ** (-5 + (7 * (i + 0.5)) / 120);
			const e2 = e * e;
			if (Math.abs(e2 / MU - 1) < 1e-3) continue;
			let last = 0;
			for (let j = 1; j < 60; j++) {
				const phi = (diskSpan(e2) * j) / 60;
				const want = orbitInverseRadius(e2, phi);
				if (want === null || want < last) break;
				last = want;
				if (want > 1 / 3 || want < 1e-9) continue;
				worst = Math.max(worst, Math.abs(tableInverseRadius(sample, e2, phi) / want - 1));
			}
		}
		expect(worst).toBeLessThan(1e-4);
	}, 60_000);
});

describe('a disk crossing from the two tables', () => {
	const deflection = deflectionSampler('rg16f');
	const disk = diskSampler();
	const TURNS = [0.05, 0.2, 1, 1.57, 2.5, 3];
	/** Largest error of the crossing, as the angle (rad) of the view ray that
	 *  moves the reference by it, for a camera at `r`. */
	function worstAngle(r: number, order: number): number {
		let worst = 0;
		for (let i = 1; i < 300; i++) {
			const psi = (Math.PI * i) / 300;
			const e2 = (1 - 1 / r) / (r * r * Math.sin(psi) ** 2);
			if (Math.abs(1 - e2 / MU) < 1e-3) continue;
			for (const base of TURNS) {
				const turn = base + (order - 1) * Math.PI;
				const want = diskCrossing(r, psi, turn);
				const got = tableCrossing(deflection, disk, 1 / r, Math.sin(psi), Math.cos(psi), turn);
				if (want === null || want > 1 / 3 || want < 1e-6) {
					// No disk in the reference: none well inside one in the table.
					expect(got > 2e-6 && got < 0.32 && want === null).toBe(false);
					continue;
				}
				const [a, b] = [diskCrossing(r, psi + 1e-6, turn), diskCrossing(r, psi - 1e-6, turn)];
				if (a === null || b === null) continue;
				worst = Math.max(worst, Math.abs(got - want) / (Math.abs(a - b) / 2e-6));
			}
		}
		return worst;
	}

	it('is within 1.5 px of 1 mrad of the geodesic in the direct image', () => {
		for (const r of [1.2, 2, 2.9, 3.5, 5, 10, 30, 100, 1e3, 1e5]) {
			expect(worstAngle(r, 1), `r = ${r}`).toBeLessThan(1.5e-3);
		}
	}, 60_000);

	it('is within 1.5 px of 1 mrad of the geodesic in the image around the hole', () => {
		for (const r of [2, 3.5, 5, 10, 30, 100, 1e3, 1e5]) {
			expect(worstAngle(r, 2), `r = ${r}`).toBeLessThan(1.5e-3);
		}
	}, 60_000);

	it('meets no disk on a ray that stays under the photon sphere', () => {
		const got = tableCrossing(deflection, disk, 1 / 1.2, Math.sin(0.3), Math.cos(0.3), 1);
		expect(got).toBeGreaterThan(1 / 3);
	});
});
