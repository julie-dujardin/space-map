/**
 * An eccentric Chebyshev-fit orbit (e = 0.9) through periapsis. The span is
 * the last revolution the positions sweep, linear in time inside each sweep
 * step, so the trail keeps one orbit at every date (I5) and its length does
 * not swing.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, scenarios, utc } from '../scenarios';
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

describe('takeover scenario (e = 0.9 about Mars, Chebyshev), through a periapsis', () => {
	it('keeps one orbit of trail at every date', async () => {
		const s = scenarios().find((x) => x.name === 'takeover')!;
		// Periapsis of the scenario's orbit, one period after its first.
		const peri = utc(START + 100.4) + s.spanDays;
		const world = await openTrailWorld(s.data, FIXED, s.camera, peri - 0.2, {
			activeSystemId: s.activeSystemId,
			focusedId: s.probeId
		});
		const rows: string[] = [];
		let worstMiss = null as ReturnType<typeof worst>;
		let least = Infinity;
		let most = 0;
		for (let k = -20; k <= 20; k++) {
			const jd = peri + k * 0.01;
			await world.frame(jd);
			await world.frame(jd);
			const trail = readProbeTrail(world, s.probeId)!;
			const drawn = jd - trail.verts[trail.verts.length - 1].jd;
			least = Math.min(least, drawn);
			most = Math.max(most, drawn);
			if (k % 4 === 0) rows.push(`${(k * 0.01).toFixed(2)} d: ${drawn.toFixed(3)}`);
			const truth = truthInFrame(world, s.probeId, trail.frameKey);
			const v = worst(checkCoverage(trail, truth, s.spanDays));
			if (v) worstMiss = v;
		}
		process.stdout.write(
			`[periapsis-span] period ${s.spanDays.toFixed(3)} d; drawn days by time from periapsis: ` +
				`${rows.join(', ')}; least ${least.toFixed(3)}, most ${most.toFixed(3)}; I5 ${say(worstMiss)}\n`
		);
		expect.soft(say(worstMiss), 'I5').toBe('ok');
		expect.soft(most - least, 'days the trail length swings by').toBeLessThan(0.02 * s.spanDays);
	});
});
