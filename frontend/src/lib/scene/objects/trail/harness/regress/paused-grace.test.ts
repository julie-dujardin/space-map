/**
 * On a paused clock a trail hidden and shown again starts its hold grace
 * afresh at the next hide (the deferred refresh marks every shown trail), so
 * a short second hide keeps its held chunks too.
 *
 * Invariant (REWRITE "Held chunks"): a trail hidden for less than
 * HOLD_GRACE_MS keeps the chunks it holds.
 */

import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { HOLD_GRACE_MS } from '#lib/fetch/position/probes/trail.ts';
import { FIXED, GM, ZONES, scenarios } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});
afterEach(() => vi.restoreAllMocks());

const s = scenarios().find((x) => x.name === 'lagrange')!;
const ZONE = ZONES.earthMoon.name;

const drawnDays = (t: { jd: number; verts: { jd: number }[] } | null) =>
	!t || t.verts.length < 2 ? 0 : t.jd - t.verts[t.verts.length - 1].jd;

describe('hold grace on a paused clock', () => {
	it('a second short hide keeps the held chunks', async () => {
		let now = 1e6;
		vi.spyOn(performance, 'now').mockImplementation(() => now);
		const jd = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const line = world.bodyObjects.get(s.probeId)!.trail!;
		const held = world.store.residentIndices(ZONE);
		const before = drawnDays(readProbeTrail(world, s.probeId));
		// The renderer's frame on a paused clock: no position pass, the
		// visibility pass, then the deferred refresh.
		const pausedFrame = (visible: boolean) => {
			now += 16;
			line.visible = visible;
			world.pausedFrame();
		};
		// Orbits toggled off and on again: two frames hidden.
		pausedFrame(false);
		pausedFrame(false);
		pausedFrame(true);
		const afterFirst = world.store.residentIndices(ZONE);
		// The user looks at the scene for a while, the trail shown.
		for (let k = 0; k < 4; k++) {
			now += HOLD_GRACE_MS / 2;
			pausedFrame(true);
		}
		// Hidden again for one frame.
		pausedFrame(false);
		const afterSecond = world.store.residentIndices(ZONE);
		// The store changed, so the renderer runs a position pass; then it shows.
		world.setTrailVisible(s.probeId, true);
		await world.frame(jd);
		const shown = drawnDays(readProbeTrail(world, s.probeId));
		process.stdout.write(
			`[paused-grace] held [${held}] after first hide [${afterFirst}] ` +
				`after second hide (16 ms) [${afterSecond}]; drawn ${before.toFixed(1)} d -> ${shown.toFixed(1)} d\n`
		);
		expect(held.length, 'chunks held past the clock window').toBeGreaterThan(3);
		expect.soft(afterFirst, 'chunks after the first short hide').toEqual(held);
		expect.soft(afterSecond, 'chunks after a 16 ms hide').toEqual(held);
		expect.soft(shown, 'days drawn on the frame it shows again').toBeGreaterThan(before - 1);
	});
});
