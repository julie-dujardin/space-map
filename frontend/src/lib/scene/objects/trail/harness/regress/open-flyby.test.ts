/**
 * A Jupiter flyby at 10 km/s is in the planet's frame for four months. An
 * open orbit never sweeps a turn, so it spans one chunk of its zone: the
 * trail reaches back to where the frame's data starts, and holds no chunk
 * past the clock's window.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import { FIXED, GM, START, ZONES, kmScene, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	checkCoverage,
	describe as say,
	projector,
	truthInFrame,
	worst
} from '../oracle';
import { buildChunks, chebyshevSub, conicKm, tdbJdToEt, type Conic } from '../synthetic';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const PROBE = 'probe-1001';
const TP = START + 200.5;
const MU = GM.get(599)!;
// v∞ = 10 km/s past a 1,000,000 km periapsis.
const FLYBY: Conic = {
	qKm: 1e6,
	e: 1 + (1e6 * 100) / MU,
	iDeg: 5,
	omDeg: 40,
	wDeg: 80,
	tPeriEt: tdbJdToEt(TP),
	mu: MU
};
const FROM = TP - 60;
const TO = TP + 60;
const data = buildChunks(
	[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
	[
		{
			zone: ZONES.jupiter.name,
			id: PROBE,
			fromJd: FROM,
			toJd: TO,
			sub: (s, e) => chebyshevSub((et) => conicKm(FLYBY, et), s, e, 8, true)
		}
	]
);
const camera: Camera = {
	around: 'naif-599',
	eye: kmScene([0, -3e7, 9e7]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};

describe('an open orbit in a giant planet frame', () => {
	it.each([[TP + 50], [TP + 5]])(
		'at TDB %f draws its frame data back to the start',
		async (tdb) => {
			const jd = utc(tdb);
			const world = await openTrailWorld(data, FIXED, camera, jd, {
				activeSystemId: 'naif-5',
				focusedId: PROBE
			});
			await world.settledFrame(jd);
			await world.settledFrame(jd);
			const trail = readProbeTrail(world, PROBE)!;
			expect(trail.frameKey).toBe('naif-599');
			const truth = truthInFrame(world, PROBE, trail.frameKey);
			const proj = projector(camera, cameraOffset(world, trail.frameKey));
			const back = tdb - FROM;
			const days = jd - trail.verts[trail.verts.length - 1].jd;
			const params = data.params.get(ZONES.jupiter.name)!;
			const center = chunkIndexForJd(params, jd);
			const past = world.store
				.residentIndices(ZONES.jupiter.name)
				.filter((i) => Math.abs(i - center) > 1);
			process.stdout.write(
				`[open-flyby] ${back.toFixed(1)} d of data, ${days.toFixed(2)} d drawn\n`
			);
			expect.soft(say(worst(checkCoverage(trail, truth, back, 512, 0.005))), 'I5').toBe('ok');
			expect.soft(say(worst(checkChords(trail, truth, proj))), 'I2').toBe('ok');
			expect.soft(past, 'resident past the clock window').toEqual([]);
		}
	);
});
