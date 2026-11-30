/**
 * A probe taken out of the scene (demoted, torn down) is never refreshed
 * again, so its trail cannot wait out a hold grace: dropping the trail lets
 * go of the chunks it holds at once. The chunks past the clock's window go,
 * and no longer count toward the per-zone cap of the trails that stay.
 *
 * Invariant (REWRITE "Held chunks"): only visible trails hold chunks.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, ZONES, scenarios } from '../scenarios';
import { openTrailWorld } from '../probe-trail-harness';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'lagrange')!;

describe('a halo trail whose probe leaves the scene', () => {
	it('lets go of its chunks at once', async () => {
		const jd = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const held = world.store.residentIndices(ZONES.earthMoon.name);
		const bo = world.bodyObjects.get(s.probeId)!;
		bo.body.probeTrail!.drop();
		world.bodyObjects.delete(s.probeId);
		await world.settledFrame(jd);
		const after = world.store.residentIndices(ZONES.earthMoon.name);
		process.stdout.write(`[drop-hold] held [${held}], after the drop [${after}]\n`);
		expect(held.length, 'chunks held past the clock window').toBeGreaterThan(3);
		expect(after.length, 'chunks after the drop: the clock window').toBeLessThanOrEqual(3);
	});
});
