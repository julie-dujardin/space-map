import { describe, expect, it } from 'vitest';
import {
	DEFLECTION_CRITICAL_GAP,
	DEFLECTION_SIZE,
	deflectionSampler,
	deflectionTable,
	lensMargin,
	tableBend
} from './deflection-table';
import { apsisDeflection, MU, shadowAngle, traceRay } from './geodesic';

const RADII = [1.01, 1.1, 1.4, 1.5, 1.6, 3, 10, 1e3, 1e6];

/** Largest error (rad) of the table's bend at `r`, off the critical column. */
function worstError(sample: ReturnType<typeof deflectionSampler>, r: number): number {
	const u = 1 / r;
	const edge = shadowAngle(r);
	let worst = 0;
	const check = (psi: number) => {
		const reference = traceRay(r, psi);
		const s = Math.sin(psi);
		const c = Math.cos(psi);
		const margin = lensMargin(u, s, c);
		// On the photon sphere the ray at 90° is the edge itself.
		if (Math.abs(margin) > 1e-12) expect(margin > 0).toBe(!reference.captured);
		const e2 = (u * u * (1 - u)) / (s * s);
		if (reference.captured || Math.abs(1 - e2 / MU) < DEFLECTION_CRITICAL_GAP) return;
		worst = Math.max(worst, Math.abs(tableBend(sample, u, s, c) - reference.bend));
	};
	for (let i = 1; i < 400; i++) check((Math.PI * i) / 400);
	for (let i = 0; i <= 30; i++) {
		check(edge * (1 + 10 ** (-6 + i / 6)));
		check(edge * (1 - 10 ** (-6 + i / 6)));
	}
	return worst;
}

describe('deflectionTable', () => {
	const table = deflectionTable();

	it('holds D / e at the apsis in the last row of the left half', () => {
		// Column 255 is e = 0, where the half deflection is e.
		expect(table[(DEFLECTION_SIZE - 1) * DEFLECTION_SIZE + 255]).toBeCloseTo(1, 6);
		const s = (0.5 * 100) / 255;
		const e2 = MU * (1 - Math.exp(-50 * s * s));
		expect(table[(DEFLECTION_SIZE - 1) * DEFLECTION_SIZE + 155] * Math.sqrt(e2)).toBeCloseTo(
			apsisDeflection(e2),
			10
		);
	});

	it('has no deflection at infinity and on the radial ray', () => {
		for (let i = 0; i < DEFLECTION_SIZE; i++) expect(table[i]).toBe(0);
		for (let j = 0; j < DEFLECTION_SIZE; j++) expect(table[j * DEFLECTION_SIZE + 256]).toBe(0);
		expect(table.every(Number.isFinite)).toBe(true);
	});
});

describe('tableBend', () => {
	it('is within 1 mrad of the geodesic from 1.01 to 1e6 radii in two half floats', () => {
		const sample = deflectionSampler('rg16f');
		for (const r of RADII) expect(worstError(sample, r)).toBeLessThan(1e-3);
	});

	it('is as good in two half floats as in a float', () => {
		const split = deflectionSampler('rg16f');
		const float = deflectionSampler('r32f');
		for (const r of [1.01, 3, 1e3]) {
			expect(worstError(split, r)).toBeLessThan(1.05 * worstError(float, r) + 1e-6);
		}
	});

	it('loses the photon ring to one half float', () => {
		expect(worstError(deflectionSampler('r16f'), 3)).toBeGreaterThan(2e-3);
	});

	it('keeps the weak field to a part in 1e3 of the bend', () => {
		const sample = deflectionSampler('rg16f');
		for (const r of [1e3, 1e6]) {
			for (const psi of [0.05, 1, 2, 3]) {
				const { bend } = traceRay(r, psi);
				const got = tableBend(sample, 1 / r, Math.sin(psi), Math.cos(psi));
				expect(Math.abs(got / bend - 1)).toBeLessThan(1e-3);
			}
		}
	});
});
