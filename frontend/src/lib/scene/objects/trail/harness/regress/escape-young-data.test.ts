/**
 * An escape test is read once per grid date, not once per chunk that loads
 * elsewhere: the store rebuilds its records when any chunk arrives, and the
 * test's answers stay while what they read is the same.
 *
 * A craft whose data is young does not make the escape test ask for the
 * chunks of the Sun-frame zones that cannot hold it: the dates before its
 * first record are read in the zone of that record alone, since no other zone
 * has the craft before it exists.
 *
 * The data: a bound orbit about the Sun whose data starts between the grid's
 * third and fourth newest dates, in one zone, and a second Sun-frame zone
 * whose chunks hold another craft that ends before the first one's data starts.
 *
 * Invariant: the escape test reads the first zone only, and is not read again
 * after the store's held records are rebuilt unchanged.
 */

import { describe, expect, it, vi } from 'vitest';
import { AU_KM } from '#lib/math/units.ts';
import { SECONDS_PER_DAY } from '#lib/time/jd.ts';
import { FIXED, GM, START, kmScene, utc } from '../scenarios';
import {
	buildChunks,
	chebyshevSub,
	conicKm,
	etToTdbJd,
	tdbJdToEt,
	type Conic,
	type Vec3,
	type ZoneSpec
} from '../synthetic';
import { openTrailWorld } from '../probe-trail-harness';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const OTHER = 'probe-1002';
const ZONE: ZoneSpec = {
	name: 'probes/interplanetary',
	fitCenterNaif: 10,
	startJd: START - 364 * 8,
	chunkDays: 364,
	subDays: 7,
	chunks: 10,
	float64: true
};
const CAMERA: Camera = {
	around: 'naif-10',
	eye: kmScene([0, 0, 6 * AU_KM]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};
const OTHER_ZONE: ZoneSpec = { ...ZONE, name: 'probes/other' };
const SUB_S = ZONE.subDays * SECONDS_PER_DAY;
/** The escape grid's step: an eighth of a chunk. */
const GRID_S = (ZONE.chunkDays * SECONDS_PER_DAY) / 8;
/** Half way between two grid dates: the newest date's weight is a half. */
const T_END = (Math.round(tdbJdToEt(START + 300) / GRID_S) + 1) * GRID_S;
const JD = utc(etToTdbJd(T_END));
const ZONE_ET = tdbJdToEt(ZONE.startJd);
const onGrid = (et: number) => ZONE_ET + Math.floor((et - ZONE_ET) / SUB_S) * SUB_S;
/** Grid date `j` back from the newest. */
const gridDate = (j: number) => T_END - (j + 0.5) * GRID_S;
/** Between the third and fourth newest dates. */
const DATA_FROM = onGrid(gridDate(2) - 0.4 * GRID_S);

const conic: Conic = {
	qKm: AU_KM,
	e: 0.2,
	iDeg: 5,
	omDeg: 40,
	wDeg: 300,
	tPeriEt: tdbJdToEt(START + 100),
	mu: GM.get(10)!
};

const orbit = (et: number): Vec3 => conicKm(conic, et);

const data = buildChunks(
	[ZONE, OTHER_ZONE],
	[
		{
			zone: ZONE.name,
			id: PROBE,
			fromJd: etToTdbJd(DATA_FROM),
			toJd: START + 364,
			sub: (s, e) => chebyshevSub(orbit, s, e, 16, false)
		},
		{
			zone: OTHER_ZONE.name,
			id: OTHER,
			fromJd: OTHER_ZONE.startJd,
			toJd: etToTdbJd(DATA_FROM) - 1,
			sub: (s, e) => chebyshevSub(orbit, s, e, 16, false)
		}
	]
);

describe('a craft whose data is young', () => {
	it('reads no zone that cannot hold it', { timeout: 600_000 }, async () => {
		for (const [k, v] of GM) gm.set(k, v);
		const world = await openTrailWorld(data, FIXED, CAMERA, JD, { focusedId: PROBE });
		await world.settledFrame(JD);
		await world.settledFrame(JD);
		const { escaped } = world.bodies.get(PROBE)!.probeTrail as unknown as {
			escaped: { zones: Map<string, [number, number]> };
		};
		const zones = [...escaped.zones.keys()];
		process.stdout.write(
			`[escape-young-data] data from ${((T_END - DATA_FROM) / SECONDS_PER_DAY).toFixed(1)} d back; escape test reads zones ${zones.join(', ')}\n`
		);
		expect(zones, 'zones the escape test reads').toEqual([ZONE.name]);
	});

	it('keeps its answers when the held records are rebuilt unchanged', async () => {
		for (const [k, v] of GM) gm.set(k, v);
		const world = await openTrailWorld(data, FIXED, CAMERA, JD, { focusedId: PROBE });
		await world.settledFrame(JD);
		const trail = world.bodies.get(PROBE)!.probeTrail as unknown as { escaped: object };
		const before = trail.escaped;
		world.store.registerCarried({
			id: 'probe-9999',
			carriedFrom: { object_id: OTHER, start_jd: START, end_jd: START + 1 }
		});
		await world.settledFrame(JD + 1);
		expect(trail.escaped, 'escape test answers').toBe(before);
	});
});
