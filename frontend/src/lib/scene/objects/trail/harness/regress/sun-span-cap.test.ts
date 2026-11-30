/**
 * A heliocentric trail of a 3.3-year orbit spans one interplanetary chunk, so
 * the clock's own window holds all it reads: no chunk of that zone is
 * resident past the clock's chunk and its neighbours, and the span is the
 * same either side of a chunk edge.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import { FIXED, GM, INTER_CHUNK_DAYS, ZONES, scenarios } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { checkCoverage, describe as say, truthInFrame, worst } from '../oracle';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'helio')!;

describe('heliocentric trail of a multi-year orbit', () => {
	it.each(s.jds.map((jd) => [jd]))('at jd %f spans one chunk, held by the clock', async (jd) => {
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const trail = readProbeTrail(world, s.probeId)!;
		expect(trail.frameKey).toBe('naif-10');
		const spanDays = jd - trail.verts[trail.verts.length - 1].jd;
		const truth = truthInFrame(world, s.probeId, trail.frameKey);
		const params = s.data.params.get(ZONES.inter.name)!;
		const center = chunkIndexForJd(params, jd);
		const resident = world.store.residentIndices(ZONES.inter.name);
		process.stdout.write(
			`[sun-span] jd ${jd.toFixed(2)}: span ${spanDays.toFixed(2)} d, chunk ${center}, ` +
				`resident [${resident}]\n`
		);
		expect
			.soft(spanDays, 'days back to the oldest vertex')
			.toBeGreaterThan(INTER_CHUNK_DAYS * 0.98);
		expect.soft(spanDays, 'days back to the oldest vertex').toBeLessThan(INTER_CHUNK_DAYS + 7);
		expect.soft(say(worst(checkCoverage(trail, truth, INTER_CHUNK_DAYS))), 'I5').toBe('ok');
		expect
			.soft(
				resident.filter((i) => Math.abs(i - center) > 1),
				'resident past the clock window'
			)
			.toEqual([]);
	});
});
