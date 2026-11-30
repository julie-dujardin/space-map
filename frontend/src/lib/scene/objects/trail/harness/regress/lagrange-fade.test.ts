/**
 * A trail's fade is spread along the line as drawn. A craft crossing the
 * Lagrange envelope is drawn part way between its own trail and its Lagrange
 * one, while it is laid out in the frame the placer's flag picks; a fade
 * spread over that layout would change all along the trail in the frame the
 * flag flips, though the drawing does not move there.
 *
 * The data: the crossings of `lagrange-turn` (Gaia, CAPSTONE, Lunar
 * Flashlight, STEREO-A, EQUULEUS out, in and out again), at the frame the flag
 * flips, found by halving; played over it at 1 h/s and 1 d/s (60 frames a
 * second), and read a second either side of it.
 *
 * Invariant: on every frame the full-trail alpha falls linearly with the
 * length along the drawn line ({@link checkFade}). Skipped without
 * `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { FixedBody, TrailWorld } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { checkFade, describe as say, fadeJump } from '../oracle';
import { playPops } from '../pop-kit';
import { readProbeTrail, type ProbeTrail } from '../probe-trail-harness';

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

const RATES: [string, number, number][] = [
	['1 h/s', 1 / 1440, 30],
	['1 d/s', 1 / 60, 30]
];

async function trailAt(world: TrailWorld, id: string, jd: number): Promise<ProbeTrail | null> {
	await world.settledFrame(jd);
	const t = readProbeTrail(world, id);
	return t && t.verts.length >= 2 ? t : null;
}

describe.skipIf(!DIR)('the fade where a craft crosses the Lagrange envelope', () => {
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
			const before = (await trailAt(world, id, lo))?.lagrange;
			expect(before, 'drawn before the edge').toBeDefined();
			expect((await trailAt(world, id, hi))?.lagrange, 'the flag flips').toBe(!before);
			while (hi - lo > 1 / 86400) {
				const mid = (lo + hi) / 2;
				const t = await trailAt(world, id, mid);
				expect(t, `drawn at ${fmtJd(mid)}`).not.toBeNull();
				if (t!.lagrange === before) lo = mid;
				else hi = mid;
			}
			const a = (await trailAt(world, id, lo))!;
			const b = (await trailAt(world, id, hi))!;
			expect([a, b], 'drawn either side of the flip').not.toContain(null);
			const jump = fadeJump(a, b);
			const found: string[] = [];
			for (const t of [a, b]) {
				const v = checkFade(t);
				if (v) found.push(`at the flip ${fmtJd(t.jd)} ${say(v)}`);
			}
			for (const [rate, step, frames] of RATES) {
				const from = hi - step * frames;
				const r = await playPops(world, id, from, hi + step * frames, step, 1 / 86400);
				expect.soft(r.drawn, `${rate}: frames drawn`).toBeGreaterThan(frames);
				for (const f of r.fades) found.push(`${rate} ${f}`);
			}
			process.stdout.write(
				`[lagrange-fade] ${name}: flag ${before ? 'on → off' : 'off → on'} at ${fmtJd(hi)}, share ${a.share.toFixed(4)} → ${b.share.toFixed(4)}; alpha moves by up to ${jump.d.toFixed(4)} across the flip (${Number.isNaN(jump.jd) ? '-' : `${(hi - jump.jd).toFixed(2)} d back`}); ${found.length} frames off the drawn ramp${found.length ? ': ' + found.slice(0, 3).join(' / ') : ''}\n`
			);
			expect(found).toEqual([]);
		});
	}
});
