/**
 * A recording draws each frame once nothing it shows is on its way
 * (`Recorder.settle` over `SceneRenderer.loadsPending`, which asks
 * `probeLoadsPending` for the probes). A trail draws from the chunks it
 * holds past the clock's window, and asks for them only once the chunks
 * before them are in, so a frame is not ready while such a chunk is in
 * flight or while a shown trail has not yet read what came: a recorded
 * frame draws what a settled load draws at its date. A chunk that is not
 * there to be had (a 404) is not waited for, so a missing file does not
 * hold a recording.
 *
 * The data: the harness's halo world (200-day Lagrange trail over 30-day
 * chunks), the held chunks kept in flight as a slow link keeps them, then let
 * in one at a time; and the same world with one held chunk answering 404.
 *
 * Invariant I6 for a recorded frame: with nothing pending, the trail is the
 * settled one.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { probeLoadsPending } from '#lib/scene/position/update-positions.ts';
import { FIXED, GM, START, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import type { TrailWorld } from '../world';
import { drawnDays } from '../history-kit';
import { StatusError } from '#lib/fetch/retry-backoff.ts';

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

/** The recorder's loop: frames at one instant until two checks in a row
 *  find nothing pending. Returns the frames drawn, or NaN at `most`. */
async function settle(world: TrailWorld, most: number): Promise<number> {
	let quiet = 0;
	for (let frames = 1; frames <= most; frames++) {
		await world.frame(jd);
		const pending = probeLoadsPending(world.store, world.bodyObjects);
		quiet = pending.length > 0 ? 0 : quiet + 1;
		if (quiet === 2) return frames;
	}
	return NaN;
}

describe('a recorded frame with held chunks on their way', () => {
	it('waits for its trail, then draws the settled one', { timeout: 300_000 }, async () => {
		const settled = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		for (let k = 0; k < 4; k++) await settled.settledFrame(jd);
		const want = readProbeTrail(settled, s.probeId)!;

		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		for (let k = 0; k < 7; k++) world.store.hold(zone, k);
		const early = await settle(world, 20);
		const stuck = readProbeTrail(world, s.probeId)!;
		// A slow link: the held chunks come one at a time, a few frames apart.
		const order = [6, 5, 4, 3, 2, 1, 0];
		let frames = 0;
		let quiet = 0;
		while (quiet < 2 && frames < 200) {
			if (frames % 3 === 0 && order.length > 0) world.store.release(zone, order.shift()!);
			await world.frame(jd);
			frames++;
			quiet = probeLoadsPending(world.store, world.bodyObjects).length > 0 ? 0 : quiet + 1;
		}
		const shot = readProbeTrail(world, s.probeId)!;
		process.stdout.write(
			`[recorder-wait] held chunks in flight: ready after ${early} frames, ${drawnDays(stuck).toFixed(1)} d drawn; ` +
				`let in one at a time: ready after ${frames} frames, ${drawnDays(shot).toFixed(1)} d (${shot.verts.length} vertices), ` +
				`a settled load ${drawnDays(want).toFixed(1)} d (${want.verts.length}); resident [${world.store.residentIndices(zone)}]\n`
		);
		expect.soft(early, 'ready with held chunks in flight').toBeNaN();
		expect.soft(quiet, 'ready once they are in').toBe(2);
		expect.soft(drawnDays(shot), 'days the recorded frame draws').toBeGreaterThan(199);
		expect(sameTrail(shot, want), 'I6: the recorded frame draws the settled trail').toBe(true);
	});

	it('does not wait for a chunk that is not there', { timeout: 300_000 }, async () => {
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		const store = world.store as unknown as {
			fetchChunk: (z: string, p: unknown, i: number) => Promise<unknown>;
		};
		const real = store.fetchChunk.bind(world.store);
		store.fetchChunk = (z, p, i) =>
			z === zone && i === 3 ? Promise.reject(new StatusError(404, 'Not Found')) : real(z, p, i);
		const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
		let frames: number;
		try {
			frames = await settle(world, 40);
		} finally {
			warn.mockRestore();
		}
		process.stdout.write(
			`[recorder-wait] a held chunk answering 404: ready after ${frames} frames, ${drawnDays(readProbeTrail(world, s.probeId)).toFixed(1)} d drawn\n`
		);
		expect(frames, 'frames to ready').toBeLessThan(40);
	});
});
