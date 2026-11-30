/**
 * Over a stretch where no held record answers, a trail holds every zone that
 * may answer in its frame: the zones of the records it has and the zones fit
 * against the frame body, whether or not a chunk of them is held. So a zone
 * whose rows for the craft all lie outside the clock's window is asked for on
 * a fresh load too, and a load draws what a session that played in draws.
 *
 * The data: one frame (Mars) in two zones. A stamped zone (90-day chunks,
 * ranked first) has the craft from day 99.75; the Mars zone (30-day chunks)
 * has it up to day 100 and nothing after. An open orbit, so the window is
 * one 90-day chunk of the head's zone.
 *
 * Invariants I6 (the trail is a function of probe, frame, date and camera)
 * and I5 (data of the frame inside the span is drawn once the store settles).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, ZONES, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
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
/** Ahead of Mars in the metadata order, stamped to Mars. */
const STAMPED: ZoneSpec = {
	name: 'probes/stamped',
	fitCenterNaif: 10,
	startJd: START,
	chunkDays: 90,
	subDays: 0.75,
	chunks: 4,
	float64: true
};
const mu = GM.get(499)!;
const a = Math.cbrt(mu * ((300 * 86400) / (2 * Math.PI)) ** 2);
const conic: Conic = {
	qKm: a * 0.8,
	e: 0.2,
	iDeg: 40,
	omDeg: 20,
	wDeg: 80,
	tPeriEt: tdbJdToEt(START + 3.3),
	mu
};
const data = buildChunks(
	[STAMPED, ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
	[
		{
			zone: STAMPED.name,
			id: PROBE,
			fromJd: START + 99.75,
			toJd: START + 360,
			fitCenter: 'naif-499',
			sub: (s, e) => chebyshevSub((et) => conicKm(conic, et), s, e, 8, false)
		},
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START,
			toJd: START + 100,
			sub: (s) => keplerSub(conic, s)
		}
	]
);
const base = scenarios().find((x) => x.name === 'ellipse')!;
const camera: Camera = {
	...base.camera,
	eye: base.camera.eye.map((x) => (x * a) / 3790) as [number, number, number]
};
const drawnDays = (t: ProbeTrail) => t.jd - t.verts[t.verts.length - 1].jd;

describe('a frame in two zones, the lower one out of the clock window', () => {
	it('draws the same after a play as after a load', { timeout: 300_000 }, async () => {
		const jd = utc(START + 170.3);
		const fresh = await openTrailWorld(data, FIXED, camera, jd, { focusedId: PROBE });
		for (let k = 0; k < 4; k++) await fresh.settledFrame(jd);
		const loaded = readProbeTrail(fresh, PROBE)!;

		let t = utc(START + 125.3);
		const played = await openTrailWorld(data, FIXED, camera, t, { focusedId: PROBE });
		for (let k = 0; k < 4; k++) await played.settledFrame(t);
		while (t < jd - 0.5) await played.frame((t += 1));
		for (let k = 0; k < 4; k++) await played.settledFrame(jd);
		const after = readProbeTrail(played, PROBE)!;

		process.stdout.write(
			`[zone-unasked] day 170.3: a load draws ${drawnDays(loaded).toFixed(1)} d, Mars zone chunks [${fresh.store.residentIndices(ZONES.mars.name)}]; ` +
				`after a play ${drawnDays(after).toFixed(1)} d, Mars zone chunks [${played.store.residentIndices(ZONES.mars.name)}]\n`
		);
		expect.soft(sameTrail(loaded, after), 'I6: the played trail is the loaded one').toBe(true);
		// The Mars zone has the craft from day 80.3 to day 99.75 of this window.
		expect.soft(drawnDays(loaded), 'I5: days a load draws of the 90 with data').toBeGreaterThan(88);
	});
});
