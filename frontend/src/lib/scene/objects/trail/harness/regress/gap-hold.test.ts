/**
 * A stretch with no data asks for every zone of the frame, since a chunk not
 * yet held may answer there; a chunk once read that has no row of the craft
 * cannot, and is not held for it. Each such chunk is read once, then left to
 * the clock's window: holding it would keep the coefficients of other craft
 * for nothing.
 *
 * The data: a craft stamped to Mars in a zone of 365-day chunks, open (it
 * sweeps no turn), arriving on day 200; before that it has no record in the
 * Mars frame. The Mars zone holds another craft over the whole year.
 *
 * Invariant: no Mars-zone chunk outside the clock's window stays resident,
 * and the trail is what a fresh window draws (I6).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, ZONES, kmScene, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import { buildChunks, chebyshevSub, keplerSub, tdbJdToEt, type ZoneSpec } from '../synthetic';
import type { Camera } from '../world';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const PROBE = 'probe-1001';
const OTHER = 'probe-1002';
/** Ahead of Mars in the metadata order, stamped to Mars. */
const STAMPED: ZoneSpec = {
	name: 'probes/stamped',
	fitCenterNaif: 10,
	startJd: START,
	chunkDays: 365,
	subDays: 1,
	chunks: 2,
	float64: true
};
const T0 = tdbJdToEt(START + 200);
/** A straight pass 200,000 km from Mars at 0.5 km/s: a quarter turn in 100 d. */
const pass = (et: number): [number, number, number] => [200000, 0.5 * (et - T0), 30000];
const mu = GM.get(499)!;
const data = buildChunks(
	[STAMPED, ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
	[
		{
			zone: STAMPED.name,
			id: PROBE,
			fromJd: START + 200,
			toJd: START + 700,
			fitCenter: 'naif-499',
			sub: (s, e) => chebyshevSub(pass, s, e, 2, false)
		},
		{
			zone: ZONES.mars.name,
			id: OTHER,
			fromJd: START,
			toJd: START + 400,
			sub: (s) =>
				keplerSub(
					{
						qKm: 9000,
						e: 0.1,
						iDeg: 20,
						omDeg: 10,
						wDeg: 30,
						tPeriEt: tdbJdToEt(START + 0.2),
						mu
					},
					s
				)
		}
	]
);
const camera: Camera = {
	around: 'naif-499',
	eye: kmScene([0, -2e6, 6e6]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};

describe('a stretch with no data in a frame whose zone never had the craft', () => {
	it('holds no chunk of that zone past the clock', { timeout: 300_000 }, async () => {
		const jd = utc(START + 300.3);
		const world = await openTrailWorld(data, FIXED, camera, jd, { focusedId: PROBE });
		for (let k = 0; k < 4; k++) await world.settledFrame(jd);
		const trail = readProbeTrail(world, PROBE)!;
		const clock = chunkIndexForJd(data.params.get(ZONES.mars.name)!, jd);
		const resident = world.store.residentIndices(ZONES.mars.name);
		const past = resident.filter((i) => Math.abs(i - clock) > 1);
		const same = sameTrail(trail, redrawUngated(world, PROBE)!);
		process.stdout.write(
			`[gap-hold] ${trail.frameKey}, ${(jd - trail.verts[trail.verts.length - 1].jd).toFixed(1)} d drawn; ` +
				`Mars zone resident [${resident}], clock chunk ${clock}; same as a fresh window: ${same}\n`
		);
		expect.soft(trail.frameKey).toBe('naif-499');
		expect.soft(past, 'Mars-zone chunks held past the clock window').toEqual([]);
		expect.soft(same, 'I6: the trail is a fresh window').toBe(true);
	});
});
