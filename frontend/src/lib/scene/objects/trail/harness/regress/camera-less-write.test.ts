/**
 * A probe line written with no camera is written against the basis and
 * knows no camera it rounds finely for, so the next refresh with a camera
 * writes it again, even where the window holds. Here the basis is 2 AU from
 * the craft (vertices round to ~18 km) and the camera comes to 10,000 km,
 * near enough to see that, far enough that the window refines nothing new.
 *
 * Invariant I9: gated drawing within 0.3 px of a float64 rewrite.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { refreshProbeTrail } from '#lib/scene/objects/trail/probe-line.ts';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import { cameraOffset, polylineGapPx, projector } from '../oracle';
import { FIXED, GM, kmScene, scenarios } from '../scenarios';
import type { Vec3 } from '../synthetic';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'ellipse')!;

describe('a write with no camera, then a camera', () => {
	it('is written again for the camera', async () => {
		const jd = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		const bo = world.bodyObjects.get(s.probeId)!;
		const body = readProbeTrail(world, s.probeId)!.body!;
		const far: Vec3 = kmScene([3e8, 0, 0]);
		const basis = world.focus.focusTruePos;
		for (let k = 0; k < 3; k++) basis[k] += far[k];
		refreshProbeTrail(bo.body, bo.trail!, basis, jd);
		const up = Math.hypot(...kmScene([0, 0, 10000]));
		world.camera = {
			around: 'naif-499',
			eye: [body[0], body[1] + up, body[2]],
			target: body,
			fovDeg: 50,
			heightPx: 1080
		};
		refreshProbeTrail(bo.body, bo.trail!, basis, jd, world.trailView(jd, basis));
		const drawn = readProbeTrail(world, s.probeId)!;
		const fresh = redrawUngated(world, s.probeId)!;
		const px = polylineGapPx(
			drawn,
			fresh,
			projector(world.camera, cameraOffset(world, 'naif-499'))
		);
		process.stdout.write(`[camera-less-write] I9 ${px.toFixed(3)} px\n`);
		expect(px, 'I9 px from a float64 rewrite').toBeLessThan(0.3);
	});
});
