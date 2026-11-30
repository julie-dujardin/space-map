/**
 * Where a craft crosses the Lagrange envelope, its trail turns into or out
 * of the frame co-rotating with the Sun–Earth line continuously: the share
 * of the co-rotating turn it is drawn with is the share of the last 22.5 days
 * the data has it inside the envelope, so the drawing is a function of the
 * date and moves no faster than the clock. A turn taken in one frame moves
 * every vertex at once (Gaia's 200 days by up to 3 million km) while the old
 * end stays where it was, which the pop check cannot see.
 *
 * The data: Gaia, CAPSTONE, Lunar Flashlight, STEREO-A and EQUULEUS (out,
 * in, and out again 1.8 days later) at the frame the placer's flag flips,
 * found by halving, played over it at 1x, 1 h/s, 1 d/s and 1 w/s (60 frames
 * a second), and backwards at 1 d/s.
 *
 * Invariant: no whole-trail move ({@link checkMove}), no pop. Skipped without
 * `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { FixedBody, TrailWorld } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { playPops } from '../pop-kit';
import { readProbeTrail } from '../probe-trail-harness';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

/** [name, id, UTC JD of the edge to the minute]. */
const CASES: [string, string, number][] = [
	['Gaia leaves', 'probe-103354368', 2460809.616],
	['CAPSTONE leaves', 'probe-116109312', 2459873.367],
	['Lunar Flashlight leaves', 'probe-116789248', 2460003.316],
	['STEREO-A leaves', 'probe-92659712', 2454133.899],
	['EQUULEUS leaves', 'probe-116682755', 2460160.899],
	['EQUULEUS enters', 'probe-116682755', 2460194.648],
	['EQUULEUS leaves again', 'probe-116682755', 2460196.45]
];

/** Clock days per frame at 60 frames a second, and how many frames either
 *  side of the edge. */
const RATES: [string, number, number][] = [
	['1x', 1 / 86400 / 60, 120],
	['1 h/s', 1 / 1440, 60],
	['1 d/s', 1 / 60, 60],
	['1 w/s', 7 / 60, 60],
	['1 d/s back', -1 / 60, 60]
];

async function flagAt(world: TrailWorld, id: string, jd: number): Promise<boolean | null> {
	await world.settledFrame(jd);
	const t = readProbeTrail(world, id);
	return t && t.verts.length >= 2 ? t.lagrange : null;
}

describe.skipIf(!DIR)('a craft crosses the Lagrange envelope', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.map((c) => c[1])));
		fixed = fixedBodies();
	}, 600_000);

	for (const [name, id, near] of CASES) {
		it(`${name} near ${fmtJd(near)}`, { timeout: 900_000 }, async () => {
			const { world } = await openFor(fixed, id, near - 0.05, 'naif-3');
			let lo = near - 0.05;
			let hi = near + 0.05;
			const before = await flagAt(world, id, lo);
			expect(before, 'drawn before the edge').not.toBeNull();
			expect(await flagAt(world, id, hi), 'the flag flips').toBe(!before);
			while (hi - lo > 1 / 86400) {
				const mid = (lo + hi) / 2;
				if ((await flagAt(world, id, mid)) === before) lo = mid;
				else hi = mid;
			}
			const edge = (lo + hi) / 2;
			const found: string[] = [];
			for (const [rate, step, frames] of RATES) {
				const from = edge - step * frames;
				const r = await playPops(world, id, from, edge + step * frames, step, 1 / 86400);
				expect.soft(r.drawn, `${rate}: frames drawn`).toBeGreaterThan(frames);
				for (const m of r.moves) found.push(`${rate} move ${m}`);
				for (const p of r.pops) found.push(`${rate} pop ${p}`);
			}
			process.stdout.write(
				`[lagrange-turn] ${name}: flag ${before ? 'on → off' : 'off → on'} at ${fmtJd(edge)}; ${found.length ? found.join(' / ') : 'no move, no pop'}\n`
			);
			expect(found).toEqual([]);
		});
	}
});
