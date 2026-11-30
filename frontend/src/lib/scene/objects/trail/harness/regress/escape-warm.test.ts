/**
 * An escape trail reads one chunk of data back from its head, fixed by the
 * date, then its conic. A chunk the trip planner warmed years before the
 * clock is not read: no hole, no extra reach.
 *
 * Invariant I6: the trail is a function of (probe, frame, jd, camera), with
 * and without the warm; and an escape trail is one line, cut by length.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { chunkIndexForJd } from '#lib/fetch/metadata.ts';
import { FIXED, GM, scenarios } from '../scenarios';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { cameraOffset, polylineGapPx, projector, sameTrail, sceneToKm } from '../oracle';
import { AU_KM } from '#lib/math/units.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'escape')!;
const ZONE = 'probes/interplanetary';

const drawnDays = (t: { jd: number; verts: { jd: number }[] }) =>
	t.verts.length < 2 ? 0 : t.jd - t.verts[t.verts.length - 1].jd;

function lengthAu(verts: { pos: [number, number, number] }[], breaks: number[]): number {
	let sum = 0;
	for (let i = 0; i + 1 < verts.length; i++) {
		if (breaks.includes(i)) continue;
		sum += Math.hypot(
			verts[i + 1].pos[0] - verts[i].pos[0],
			verts[i + 1].pos[1] - verts[i].pos[1],
			verts[i + 1].pos[2] - verts[i].pos[2]
		);
	}
	return sceneToKm(sum) / AU_KM;
}

describe('escape trail with a planner-warmed chunk behind it', () => {
	it.each([[3], [4], [5]])('draws what a fresh load draws (chunk %i back)', async (back) => {
		const jd = s.jds[1];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const fresh = readProbeTrail(world, s.probeId)!;
		const params = s.data.params.get(ZONE)!;
		const idx = chunkIndexForJd(params, jd) - back;
		// What `ProbeStore.warmAt` does for a planner query at that date.
		world.store.warm(ZONE, idx);
		(world.store as unknown as { heldGen: number }).heldGen++;
		await world.frame(jd);
		await world.settledFrame(jd);
		const after = readProbeTrail(world, s.probeId)!;
		const proj = projector(world.camera, cameraOffset(world, after.frameKey));
		const headAu = sceneToKm(Math.hypot(...after.verts[0].pos)) / AU_KM;
		const reach = (t: typeof after) =>
			sceneToKm(
				Math.hypot(
					t.verts[0].pos[0] - t.verts[t.verts.length - 1].pos[0],
					t.verts[0].pos[1] - t.verts[t.verts.length - 1].pos[1],
					t.verts[0].pos[2] - t.verts[t.verts.length - 1].pos[2]
				)
			) / AU_KM;
		process.stdout.write(
			`[escape-warm] chunk ${idx} warmed: ${fresh.verts.length} -> ${after.verts.length} verts, ` +
				`${drawnDays(fresh).toFixed(0)} -> ${drawnDays(after).toFixed(0)} d back, ` +
				`breaks [${fresh.breaks}] -> [${after.breaks}], drawn length ${lengthAu(fresh.verts, fresh.breaks).toFixed(2)} -> ` +
				`${lengthAu(after.verts, after.breaks).toFixed(2)} AU, head to tail ${reach(fresh).toFixed(2)} -> ${reach(after).toFixed(2)} AU ` +
				`(head at ${headAu.toFixed(1)} AU, limit ${(0.35 * headAu).toFixed(2)} AU), ` +
				`${polylineGapPx(after, fresh, proj).toFixed(1)} px apart\n`
		);
		expect.soft(after.breaks, 'holes in the trail').toEqual(fresh.breaks);
		expect
			.soft(reach(after), 'AU from head to tail (the fresh trail is cut by length)')
			.toBeLessThanOrEqual(reach(fresh) * 1.01);
		expect.soft(polylineGapPx(after, fresh, proj), 'px from the fresh trail').toBeLessThan(1);
		expect.soft(sameTrail(after, fresh), 'I6: the same trail with and without the warm').toBe(true);
	});
});
