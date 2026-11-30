/**
 * A hole in a halo craft's data that another zone marks uncoverable is still
 * a hole: no data anywhere, so it counts as the data that ends it, and the
 * craft stays inside the Lagrange envelope across it. An uncoverable
 * sub-chunk has no place to give, so it does not tell an arrival from
 * elsewhere.
 *
 * The data: a halo about Sun–Earth L2 in the Earth–Moon zone with a 10-day
 * hole (TDB START + 140 to + 150), and an interplanetary record of the same
 * craft over START + 133 to + 154 whose sub-chunks are all uncoverable.
 * Read 5 days after the hole, when the ramp holds all of it.
 *
 * Invariant: the trail's Lagrange share is 1, as without the uncoverable
 * record.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { earthHeliocentric } from '#lib/scene/objects/trail/lagrange-frame.ts';
import { tdbToUtc } from '#lib/time/jd.ts';
import { FIXED, GM, START, ZONES, utc } from '../scenarios';
import {
	UNCOVERABLE,
	buildChunks,
	chebyshevSub,
	etToTdbJd,
	type KmAt,
	type RecordSpec
} from '../synthetic';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { kmToScene } from '#lib/math/units.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const PROBE = 'probe-1001';

const halo: KmAt = (et) => {
	const jd = tdbToUtc(etToTdbJd(et));
	const { lon } = earthHeliocentric(jd);
	const ph = ((2 * Math.PI) / 180) * (jd - START);
	const along = 1.5e6 + 2e5 * Math.cos(ph);
	const side = 7e5 * Math.sin(ph);
	const up = 4e5 * Math.cos(ph);
	return [
		along * Math.cos(lon) - side * Math.sin(lon),
		along * Math.sin(lon) + side * Math.cos(lon),
		up
	];
};

const ZONE_LIST = [ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars];
const camera = {
	around: 'naif-399',
	eye: [0, kmToScene(3e6), kmToScene(0.1e6)] as [number, number, number],
	target: [0, 0, 0] as [number, number, number],
	fovDeg: 50,
	heightPx: 1080
};

async function shareAt(withUncoverable: boolean): Promise<{ share: number; lagrange: boolean }> {
	const records: RecordSpec[] = [
		{
			zone: ZONES.earthMoon.name,
			id: PROBE,
			fromJd: START,
			toJd: START + 140,
			sub: (s, e) => chebyshevSub(halo, s, e, 1, true)
		},
		{
			zone: ZONES.earthMoon.name,
			id: PROBE,
			fromJd: START + 150,
			toJd: START + 360,
			sub: (s, e) => chebyshevSub(halo, s, e, 1, true)
		}
	];
	if (withUncoverable) {
		records.push({
			zone: ZONES.inter.name,
			id: PROBE,
			fromJd: START + 133,
			toJd: START + 154,
			sub: () => UNCOVERABLE
		});
	}
	const data = buildChunks(ZONE_LIST, records);
	const jd = utc(START + 155);
	const world = await openTrailWorld(data, FIXED, camera, jd, { focusedId: PROBE });
	await world.settledFrame(jd);
	const t = readProbeTrail(world, PROBE)!;
	return { share: t.share, lagrange: t.lagrange };
}

describe('a halo hole marked uncoverable in another zone', () => {
	it('keeps the Lagrange share across it', { timeout: 120_000 }, async () => {
		const plain = await shareAt(false);
		const marked = await shareAt(true);
		process.stdout.write(
			`[halo-uncoverable] share 5 d after a 10-d hole: ${plain.share.toFixed(4)} without the uncoverable record, ${marked.share.toFixed(4)} with it (Lagrange flag ${plain.lagrange}/${marked.lagrange})\n`
		);
		expect(plain.share).toBe(1);
		expect(marked.share).toBe(plain.share);
	});
});
