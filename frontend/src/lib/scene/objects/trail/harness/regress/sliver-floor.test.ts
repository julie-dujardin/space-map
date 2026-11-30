/**
 * Behind a date, the walk steps back 0.1 ms to find the record that answers
 * there, and stops that record where a higher-ranked record's coverage ends.
 * A higher record whose coverage ends at the walk's date but is shorter than
 * the step back (a sliver of a sub-chunk) answers nowhere the walk reads: it
 * must not stop the record below it there, or the walk makes no headway and
 * the trail ends at the sliver.
 *
 * The data: a Mars orbiter (0.4-day period, Kepler, 1-day sub-chunks), and a
 * record of another fit in a zone ranked above it and stamped to Mars over
 * days 9–9.3 (0.1-day sub-chunks), each cut to its last 0.05 ms. The head is
 * on day 9.35, past the last of them.
 *
 * Invariant I5: the trail draws the revolution behind the head, as it does
 * with no higher record.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, ZONES, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { buildChunks, chebyshevSub, conicKm, keplerSub, tdbJdToEt, type Conic } from '../synthetic';
import type { ZoneSpec } from '../synthetic';
import { drawnDays } from '../history-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const PROBE = 'probe-1001';
const mu = GM.get(499)!;
const orbit = (days: number): Conic => ({
	qKm: Math.cbrt(mu * ((days * 86400) / (2 * Math.PI)) ** 2),
	e: 0,
	iDeg: 30,
	omDeg: 20,
	wDeg: 0,
	tPeriEt: tdbJdToEt(START),
	mu
});

describe('a higher record of slivers behind the head', () => {
	it('does not stop the walk', { timeout: 300_000 }, async () => {
		const own = orbit(0.4);
		const other = orbit(0.8);
		const HIGHER: ZoneSpec = {
			name: 'probes/stamped',
			fitCenterNaif: 10,
			startJd: START,
			chunkDays: 90,
			subDays: 0.1,
			chunks: 2,
			float64: true
		};
		const lower = {
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START,
			toJd: START + 60,
			sub: (s: number) => keplerSub(own, s)
		};
		const zones = [HIGHER, ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars];
		const data = buildChunks(zones, [
			{
				zone: HIGHER.name,
				id: PROBE,
				fromJd: START + 9,
				toJd: START + 9.3,
				fitCenter: 'naif-499',
				sub: (s, e) => chebyshevSub((et) => conicKm(other, et), s, e, 8, false)
			},
			lower
		]);
		const higher = data.chunk(HIGHER.name, 0)!.probes[0];
		for (let i = 0; i < higher.subEndEt.length; i++) {
			higher.subStartEt[i] = higher.subEndEt[i] - 5e-5;
		}
		const base = scenarios().find((x) => x.name === 'ellipse')!;
		const jd = utc(START + 9.35);
		const world = await openTrailWorld(data, FIXED, base.camera, jd, { focusedId: PROBE });
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const trail = readProbeTrail(world, PROBE)!;
		const alone = await openTrailWorld(buildChunks(zones, [lower]), FIXED, base.camera, jd, {
			focusedId: PROBE
		});
		await alone.settledFrame(jd);
		await alone.settledFrame(jd);
		const want = drawnDays(readProbeTrail(alone, PROBE));
		process.stdout.write(
			`[sliver-floor] ${higher.subEndEt.length} slivers of 0.05 ms in days 9–9.3: ` +
				`${drawnDays(trail).toFixed(3)} d drawn behind day 9.35 (${trail.verts.length} vertices), ${want.toFixed(3)} d with no higher record\n`
		);
		expect(drawnDays(trail), 'days drawn').toBeCloseTo(want, 3);
	});
});
