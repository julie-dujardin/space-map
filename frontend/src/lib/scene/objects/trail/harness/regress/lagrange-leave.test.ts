/**
 * A craft that leaves the Lagrange envelope stops being drawn co-rotating,
 * and its trail goes from the Lagrange span (200 d) to its own (one chunk,
 * 30 d). It shortens over a few grid steps from where the data says it left,
 * so leaving drops nothing at once; the trail stays a function of the date.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * Gaia leaving L2 in 2025, CAPSTONE in 2022 and Lunar Flashlight in 2023,
 * played at a week a second (60 frames a second) over the edge and at
 * 6 hours a frame over the chunk after it.
 *
 * Invariant: no pop ({@link checkPop}).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { playPops } from '../pop-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

/** [name, id, UTC JD a little before it leaves the envelope]. */
const CASES: [string, string, number][] = [
	['Gaia', 'probe-103354368', 2460809.4],
	['CAPSTONE', 'probe-116109312', 2459873.2],
	['Lunar Flashlight', 'probe-116789248', 2460003.2]
];
const WEEK_A_SECOND = 7 / 60;

describe.skipIf(!DIR)('a craft leaves the Lagrange envelope', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.map((c) => c[1])));
		fixed = fixedBodies();
	}, 600_000);

	for (const [name, id, jd] of CASES) {
		it(`${name} near ${fmtJd(jd)}`, { timeout: 600_000 }, async () => {
			const { world } = await openFor(fixed, id, jd - 1, 'naif-3');
			const near = await playPops(world, id, jd - 1, jd + 1, WEEK_A_SECOND);
			const after = await playPops(world, id, jd - 1, jd + 30, 0.25);
			process.stdout.write(
				`[lagrange-leave] ${name}: ${near.frames + after.frames} frames, span ${Math.min(near.least, after.least).toFixed(2)}–${Math.max(near.most, after.most).toFixed(2)} d; pops: ${[...near.pops, ...after.pops].join(' / ') || 'none'}\n`
			);
			expect.soft(near.drawn > 0 && after.drawn > 0, 'frames with a trail').toBe(true);
			expect.soft(Math.min(near.most, after.most), 'span drawn').toBeGreaterThan(0);
			expect([...near.pops, ...after.pops]).toEqual([]);
		});
	}
});
