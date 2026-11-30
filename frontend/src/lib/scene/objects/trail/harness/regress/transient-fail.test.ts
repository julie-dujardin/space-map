/**
 * A recording draws each frame once nothing it shows is on its way. A held
 * chunk whose load fails once on a dropped connection is asked for again
 * after its wait, and comes: the frame waits for it through the wait and
 * the next try, or it is recorded with the trail cut. Only a chunk that is
 * not there to be had (a 404, or failure after failure) is not waited for;
 * `recorder-wait` holds that case.
 *
 * The data: the harness's halo world (200-day Lagrange trail over 30-day
 * chunks), with one held chunk whose first load fails.
 *
 * Invariant I6 for a recorded frame: with nothing pending, the trail is the
 * settled one.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { probeLoadsPending } from '#lib/scene/position/update-positions.ts';
import { FIXED, GM, START, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import { drawnDays } from '../history-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'lagrange')!;
const zone = 'probes/earth-moon';
const jd = utc(START + 250.3);

describe('a recorded frame with a held chunk that fails once', () => {
	it('waits through the retry, then draws the settled trail', { timeout: 300_000 }, async () => {
		const settled = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		for (let k = 0; k < 4; k++) await settled.settledFrame(jd);
		const want = readProbeTrail(settled, s.probeId)!;

		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		const store = world.store as unknown as {
			fetchChunk: (z: string, p: unknown, i: number) => Promise<unknown>;
		};
		const real = store.fetchChunk.bind(world.store);
		let failures = 0;
		store.fetchChunk = (z, p, i) => {
			if (z === zone && i === 3 && failures === 0) {
				failures++;
				return Promise.reject(new TypeError('Failed to fetch'));
			}
			return real(z, p, i);
		};
		const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
		let quiet = 0;
		const started = performance.now();
		try {
			// The recorder's loop: frames at one instant, a few ms apart, until
			// two checks in a row find nothing pending.
			while (quiet < 2 && performance.now() - started < 15_000) {
				await world.frame(jd);
				quiet = probeLoadsPending(world.store, world.bodyObjects).length > 0 ? 0 : quiet + 1;
				await new Promise((r) => setTimeout(r, 16));
			}
		} finally {
			warn.mockRestore();
		}
		const shot = readProbeTrail(world, s.probeId)!;
		process.stdout.write(
			`[transient-fail] ${failures} failure, ready after ${((performance.now() - started) / 1000).toFixed(1)} s: ` +
				`${drawnDays(shot).toFixed(1)} d drawn (settled ${drawnDays(want).toFixed(1)} d); resident [${world.store.residentIndices(zone)}]\n`
		);
		expect.soft(failures, 'the chunk failed once').toBe(1);
		expect.soft(quiet, 'ready').toBe(2);
		expect.soft(drawnDays(shot), 'days the recorded frame draws').toBeGreaterThan(199);
		expect(sameTrail(shot, want), 'I6: the recorded frame draws the settled trail').toBe(true);
	});
});
