/**
 * A trail holds every chunk its window's decisions read (the walk, the
 * readings of the legs past its holes, the escape grid), so what it draws is
 * a fixed point of what is resident: once a load has settled, a scene that
 * stands still fetches nothing and lets nothing go, frame after frame. A
 * decision read from a chunk the trail then let go would flip on every
 * frame, and the chunk with it.
 *
 * The worlds: every world of the history explorers (closed orbits with
 * holes, flybys, loops ahead of a halo with and without holes, a Sun-frame
 * craft near escape speed in two zones, slow and fast Mars orbits, two
 * zones, a stamped Moon, a halo, gaps, jumps, takeovers, a capture,
 * heliocentric and escape trails), at four dates each, and dates where a
 * decision sits on a chunk edge.
 *
 * Invariant I6 on a still clock: no chunk fetched and none evicted over
 * {@link FRAMES} frames, and one trail throughout.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import { loopsHoleHalo, sunTwoZone, worlds, worlds4, type W } from '../history-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const FRAMES = 20;
const DATES = [0.13, 0.38, 0.62, 0.87];

/** Dates where a decision rests on a chunk the trail could let go: a turn
 *  closed in loops past a hole, an escape answer from a daily zone over the
 *  interplanetary gaps. */
const EDGE_DATES: { s: () => W['s']; jds: number[] }[] = [
	{ s: loopsHoleHalo, jds: [130.3, 150.3, 200.3].map((d) => utc(START + d)) },
	{ s: sunTwoZone, jds: [2460670.499095] }
];

describe('a settled scene on a still clock', () => {
	const all: [string, W['s'], number[]][] = [
		...[...worlds4(), ...worlds()].map((w): [string, W['s'], number[]] => [
			w.s.name,
			w.s,
			DATES.map((share) => utc(START + w.range[0] + share * (w.range[1] - w.range[0]) + 0.3))
		]),
		...EDGE_DATES.map(({ s, jds }): [string, W['s'], number[]] => [
			`${s().name} (edge dates)`,
			s(),
			jds
		])
	];
	it.each(all)('%s fetches and evicts nothing', { timeout: 300_000 }, async (name, s, jds) => {
		const w = { s };
		const bad: string[] = [];
		for (const jd of jds) {
			const world = await openTrailWorld(w.s.data, FIXED, w.s.camera, jd, {
				focusedId: w.s.probeId,
				activeSystemId: w.s.activeSystemId
			});
			let fetched = 0;
			const store = world.store as unknown as {
				fetchChunk: (z: string, p: unknown, i: number) => Promise<unknown>;
			};
			const real = store.fetchChunk.bind(world.store);
			store.fetchChunk = (z, p, i) => {
				fetched++;
				return real(z, p, i);
			};
			for (let k = 0; k < 3; k++) await world.settledFrame(jd);
			const first = readProbeTrail(world, w.s.probeId);
			const f0 = fetched;
			const v0 = world.store.version;
			let differ = 0;
			for (let k = 0; k < FRAMES; k++) {
				if (k % 2 === 0) await world.frame(jd);
				else world.pausedFrame();
				const t = readProbeTrail(world, w.s.probeId);
				if (!!t !== !!first || (t && first && !sameTrail(t, first))) differ++;
			}
			const fetches = fetched - f0;
			const changes = world.store.version - v0;
			if (fetches || changes || differ) {
				bad.push(
					`jd ${jd.toFixed(5)}: ${fetches} fetches, ${changes} version changes, ${differ} frames draw another trail`
				);
			}
		}
		process.stdout.write(`[paused-still ${name}] ${bad.length ? bad.join('; ') : 'still'}\n`);
		expect(bad).toEqual([]);
	});
});
