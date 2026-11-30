/**
 * Whether a Sun-frame trail is an escape trail is read from chunks the trail
 * holds, escape or not: an answer whose chunks went with it would take its
 * own evidence away. On a clock that stands still the resident chunks and the
 * trail stop changing a few frames after a load.
 *
 * The data: a craft 40 AU out whose speed swings about the escape speed
 * every 200 days, in two Sun-centred zones: interplanetary records (364-day
 * chunks) with gaps between them, and a daily zone (28-day chunks) that
 * covers the gaps. The escape test reads eight dates over the last 364
 * days; those in a gap are answered only by a daily chunk, past the daily
 * zone's clock window.
 *
 * Invariant I6 (a function of probe, frame, date and camera: constant on a
 * still clock, and the same after a play as after a load), and no chunk
 * fetched twice at one date.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { ProbeLineState } from '#lib/scene/objects/trail/probe-line.ts';
import { FIXED, GM } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import { drawnDays, sunTwoZone } from '../history-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

describe('a craft near escape speed whose older dates lie in held chunks', () => {
	it('settles on a still clock', { timeout: 300_000 }, async () => {
		const s = sunTwoZone();
		const jd = 2460670.499095;
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		let fetched = 0;
		const store = world.store as unknown as {
			fetchChunk: (z: string, p: unknown, i: number) => Promise<unknown>;
		};
		const real = store.fetchChunk.bind(world.store);
		store.fetchChunk = (z, p, i) => {
			fetched++;
			return real(z, p, i);
		};
		const FRAMES = 60;
		const seen: string[] = [];
		let lastChange = -1;
		let fetchedLate = 0;
		for (let k = 0; k < FRAMES; k++) {
			const v = world.store.version;
			const f0 = fetched;
			await world.frame(jd);
			if (world.store.version !== v) lastChange = k;
			if (k >= 20) fetchedLate += fetched - f0;
			if (k >= FRAMES - 4) {
				const st = world.bodyObjects.get(s.probeId)!.trail!.userData.probeLine as ProbeLineState;
				const t = readProbeTrail(world, s.probeId);
				seen.push(
					`${st.window?.fullReach ? 'escape' : 'bound'} ${drawnDays(t).toFixed(0)} d/${t?.verts.length} v [${world.store.residentIndices('probes/small-bodies')}]`
				);
			}
		}
		process.stdout.write(
			`[escape-hold-loop] chunks last came or went on frame ${lastChange} of ${FRAMES}; ${fetchedLate} chunk fetches over frames 20 to ${FRAMES - 1}; ` +
				`last frames (kind, days drawn/vertices [daily chunks resident]): ${seen.join(' | ')}\n`
		);
		expect.soft(fetchedLate, 'chunk fetches after frame 20 of a still clock').toBe(0);
		expect.soft(lastChange, 'last frame a chunk came or went').toBeLessThan(20);
		expect.soft(new Set(seen).size, 'different trails over the last four frames').toBe(1);
	});

	it('draws the same after a play as after a load', { timeout: 300_000 }, async () => {
		const s = sunTwoZone();
		const jd = 2461564.999191;
		const kind = (world: Awaited<ReturnType<typeof openTrailWorld>>) => {
			const st = world.bodyObjects.get(s.probeId)!.trail!.userData.probeLine as ProbeLineState;
			const t = readProbeTrail(world, s.probeId)!;
			return `${st.window?.fullReach ? 'an escape' : 'a bound'} trail, ${t.verts.length} vertices, ${t.breaks.length} gaps, daily chunks [${world.store.residentIndices('probes/small-bodies')}]`;
		};
		const fresh = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		for (let k = 0; k < 12; k++) await fresh.frame(jd);
		const played = await openTrailWorld(s.data, FIXED, s.camera, jd - 12, {
			focusedId: s.probeId
		});
		for (let t = jd - 12; t < jd; t += 0.5) await played.frame(t);
		for (let k = 0; k < 12; k++) await played.frame(jd);
		process.stdout.write(
			`[escape-hold-loop fresh] a load draws ${kind(fresh)}; after 12 days of play ${kind(played)}\n`
		);
		expect(
			sameTrail(readProbeTrail(fresh, s.probeId)!, readProbeTrail(played, s.probeId)!),
			'I6: the played trail is the loaded one'
		).toBe(true);
	});
});
