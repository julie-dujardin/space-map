/**
 * The walk back from the head is kept while the head stays in its sub-chunk
 * and the record ranked above it last answered at the same place: where that
 * is bounds the head's own stretch. A record ranked higher that answers for a
 * few hours inside the head's sub-chunk is in the walk on one side of it and
 * not on the other, so a jump across it within the sub-chunk walks again, and
 * the span is the fresh one's.
 *
 * The data: a Mars orbiter (0.4-day period) on 1-day Kepler sub-chunks in the
 * Mars zone, and one record of another fit (0.8-day period) in a zone ranked
 * above it, stamped to Mars, over days 9.0–9.2 and 10.3–10.5 with no
 * sub-chunks between: it is among the frame's records at both ends of the
 * jump, and the record below answers in its hole.
 *
 * Invariant I6: the trail is a function of (probe, frame, jd, camera).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, ZONES, scenarios, utc } from '../scenarios';
import {
	openTrailWorld,
	readProbeTrail,
	redrawUngated,
	type ProbeTrail
} from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import {
	buildChunks,
	chebyshevSub,
	conicKm,
	keplerSub,
	tdbJdToEt,
	type Conic,
	type ZoneSpec
} from '../synthetic';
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
const own = orbit(0.4);
const other = orbit(0.8);
/** Ahead of Mars in the metadata order, on a 0.1-day grid. */
const HIGHER: ZoneSpec = {
	name: 'probes/stamped',
	fitCenterNaif: 10,
	startJd: START,
	chunkDays: 90,
	subDays: 0.1,
	chunks: 2,
	float64: true
};
const data = buildChunks(
	[HIGHER, ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
	[
		{
			zone: HIGHER.name,
			id: PROBE,
			fromJd: START + 9,
			toJd: START + 10.5,
			fitCenter: 'naif-499',
			sub: (s, e) => chebyshevSub((et) => conicKm(other, et), s, e, 2, false)
		},
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START,
			toJd: START + 30,
			sub: (s) => keplerSub(own, s)
		}
	]
);
// Cut the higher record's sub-chunks from day 9.2 to 10.3.
for (const probe of data.chunk(HIGHER.name, 0)!.probes) {
	const keep = probe.subStartEt.map(
		(s) => s < tdbJdToEt(START + 9.2) - 1 || s >= tdbJdToEt(START + 10.3) - 1
	);
	for (const list of [probe.subStartEt, probe.subEndEt, probe.subChunks] as unknown[][]) {
		const kept = list.filter((_, k) => keep[k]);
		list.length = 0;
		list.push(...kept);
	}
}
const base = scenarios().find((x) => x.name === 'ellipse')!;
const camera: Camera = {
	...base.camera,
	eye: base.camera.eye.map((x) => (x * other.qKm) / 3790) as [number, number, number]
};
const span = (t: ProbeTrail) => (t.jd - t.verts[t.verts.length - 1].jd).toFixed(4);

describe('a jump within the head sub-chunk across a higher-ranked stretch', () => {
	it.each([
		['back', 10.8, 10.2],
		['forward', 10.2, 10.8]
	])('%s', { timeout: 300_000 }, async (_, fromDay, toDay) => {
		const from = utc(START + fromDay);
		const world = await openTrailWorld(data, FIXED, camera, from, { focusedId: PROBE });
		await world.settledFrame(from);
		await world.settledFrame(from);
		const to = utc(START + toDay);
		await world.settledFrame(to);
		const drawn = readProbeTrail(world, PROBE)!;
		const fresh = redrawUngated(world, PROBE)!;
		process.stdout.write(
			`[walk-floor ${_}] day ${fromDay} to ${toDay}: drawn ${span(drawn)} d, a rewrite ${span(fresh)} d\n`
		);
		expect(sameTrail(drawn, fresh), 'I6: the drawn trail is a rewrite').toBe(true);
	});
});
