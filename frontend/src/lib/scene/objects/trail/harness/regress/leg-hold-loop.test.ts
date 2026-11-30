/**
 * A trail holds the chunks it reads, so what it draws is a fixed point: on
 * a clock that stands still the resident chunks and the trail stop changing
 * a few frames after a load.
 *
 * The data: an L2 craft (Lagrange trail, 200 days back over 30-day chunks)
 * that looped about Earth every 6.7 days until day 66.5, with no data for
 * the half day after, then its halo. The turn closes past the hole, in the
 * loops; telling the loops an orbit reads them further back than that, across
 * a chunk edge (day 60), so the chunk that decided must stay held.
 *
 * Invariant I6 (a function of probe, frame, date and camera, so constant on
 * a still clock), and no chunk fetched twice at one date.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, ZONES, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { drawnDays, loopsHoleHalo } from '../history-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = loopsHoleHalo();
const PROBE = s.probeId;
const zone = ZONES.earthMoon.name;
const data = s.data;

describe('a halo craft whose loops lie past a hole', () => {
	const camera = scenarios().find((x) => x.name === 'lagrange')!.camera;
	it.each([130.3, 150.3, 200.3])(
		'day %f: the store and the trail settle on a still clock',
		{ timeout: 300_000 },
		async (day) => {
			const jd = utc(START + day);
			const world = await openTrailWorld(data, FIXED, camera, jd, { focusedId: PROBE });
			const seen: string[] = [];
			let fetched = 0;
			const fetchChunk = world.store as unknown as {
				fetchChunk: (z: string, p: unknown, i: number) => Promise<unknown>;
			};
			const real = fetchChunk.fetchChunk.bind(world.store);
			fetchChunk.fetchChunk = (z, p, i) => {
				fetched++;
				return real(z, p, i);
			};
			const FRAMES = 60;
			let lastChange = -1;
			let fetchedLate = 0;
			for (let k = 0; k < FRAMES; k++) {
				const v = world.store.version;
				const f0 = fetched;
				await world.frame(jd);
				if (world.store.version !== v) lastChange = k;
				if (k >= 20) fetchedLate += fetched - f0;
				const t = readProbeTrail(world, PROBE);
				if (k >= FRAMES - 6) {
					seen.push(
						`${drawnDays(t).toFixed(1)} d/${t?.verts.length} v [${world.store.residentIndices(zone)}]`
					);
				}
			}
			const lagrange = readProbeTrail(world, PROBE)?.lagrange;
			process.stdout.write(
				`[leg-hold-loop day ${day}] lagrange ${lagrange}; chunks last came or went on frame ${lastChange} of ${FRAMES}; ` +
					`${fetchedLate} chunk fetches over frames 20 to ${FRAMES - 1}; last frames (days drawn/vertices [resident]): ${seen.join(' | ')}\n`
			);
			expect.soft(lagrange).toBe(true);
			expect.soft(fetchedLate, 'chunk fetches after frame 20 of a still clock').toBe(0);
			expect.soft(lastChange, 'last frame a chunk came or went').toBeLessThan(20);
			expect.soft(new Set(seen).size, 'different trails over the last six frames').toBe(1);
		}
	);
});
