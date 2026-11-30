/**
 * A hold keeps slack at its ends: the chunk a trail reads its oldest days
 * from stays a little past the date the window's start leaves it, so a clock
 * scrubbed back and forth over that date does not fetch and drop it on every
 * pass. What is drawn does not depend on the slack: the chunk lies outside
 * what the window reads.
 *
 * The data: JWST alone, 2024: the clock alternates 0.01 d either side of the
 * date where the window's start crosses the end of the oldest chunk held, for
 * 200 frames, and again where that chunk is let go (found by halving).
 *
 * Invariant: at most two fetches in each scrub; the trail after each step
 * back draws its full span. Skipped without `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { advanceFrameTime, holdFrameTime } from '#lib/scene/animation/frame-time.ts';
import { probeLoadsPending } from '#lib/scene/position/update-positions.ts';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { DIR, FAR, fixedBodies, fmtJd, init, names, sourceFor } from '../data-kit';
import type { FixedBody } from '../world';
import { drawnDays } from '../history-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

holdFrameTime();

const ZONE = 'probes/earth-moon';
const WANT = 'James Webb';
const START = 2460400.5;
/** Where the window's start crosses the end of chunk 897. */
const CROSSING = 2460422.49918;

describe.skipIf(!DIR)('a clock scrubbed over the old end of a hold', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm);
		fixed = fixedBodies();
	}, 300_000);

	it('does not fetch a chunk on every pass', { timeout: 600_000 }, async () => {
		let id = '';
		for (const [pid, n] of names) {
			if (pid.startsWith('probe-') && n.name.includes(WANT)) {
				id = pid;
				break;
			}
		}
		const src = sourceFor(new Set([id]));
		const world = await openTrailWorld(src, fixed, FAR, START, {
			activeSystemId: 'naif-3',
			focusedId: 'naif-399'
		});
		const fetched: number[] = [];
		const store = world.store as unknown as {
			fetchChunk: (z: string, p: unknown, i: number) => Promise<unknown>;
		};
		const real = store.fetchChunk.bind(world.store);
		store.fetchChunk = (z, p, i) => {
			if (z === ZONE) fetched.push(i);
			return real(z, p, i);
		};
		const oldest = async (jd: number) => {
			for (let k = 0; k < 4; k++) await world.settledFrame(jd);
			return world.store.residentIndices(ZONE)[0];
		};
		// The date where the oldest chunk held changes.
		let lo = START;
		const first = await oldest(lo);
		let hi = lo;
		for (let k = 0; k < 200 && (await oldest(hi)) === first; k++) hi += 0.5;
		lo = hi - 0.5;
		while (hi - lo > 1e-4) {
			const mid = (lo + hi) / 2;
			if ((await oldest(mid)) === first) lo = mid;
			else hi = mid;
		}
		const edge = (lo + hi) / 2;
		// Where the window's start crosses the end of the oldest chunk held,
		// and where that chunk is let go.
		for (const at of [CROSSING, edge]) {
			await oldest(at - 0.01);
			const beforeDays = drawnDays(readProbeTrail(world, id));
			fetched.length = 0;
			let shortFrames = 0;
			let leastDays = Infinity;
			let pendingFrames = 0;
			for (let k = 0; k < 200; k++) {
				advanceFrameTime(16);
				await world.frame(at + (k % 2 === 0 ? 0.01 : -0.01));
				const days = drawnDays(readProbeTrail(world, id));
				if (k % 2 === 1) {
					leastDays = Math.min(leastDays, days);
					if (days < beforeDays - 0.5) shortFrames++;
				}
				if (probeLoadsPending(world.store, world.bodyObjects).length > 0) pendingFrames++;
			}
			process.stdout.write(
				`[edge-scrub] ${names.get(id)!.name}: 200 frames ±0.01 d over ${fmtJd(at)} (chunk ${first} let go at ${fmtJd(edge)}): ${fetched.length} fetches; after each step back ${leastDays.toFixed(2)} d drawn at least (${beforeDays.toFixed(2)} before), short on ${shortFrames} of 100; a recorder would wait on ${pendingFrames} frames\n`
			);
			expect.soft(shortFrames, 'frames after a step back that draw short').toBe(0);
			expect(fetched.length, `fetches over ${fmtJd(at)}`).toBeLessThanOrEqual(2);
		}
	});
});
