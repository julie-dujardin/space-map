/**
 * During a focus fly the basis is the fly's own point, millions of km from the
 * craft the camera looks at. Vertices are written against the camera, not the
 * basis, so they round finely where they are seen from: against the basis they
 * would round to ~100 m, pixels from 60 km.
 *
 * Invariants I4 (the head is the body) and I9 (gated drawing within 0.3 px of
 * a float64 rewrite).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import { cameraOffset, polylineGapPx, projector, truthInFrame } from '../oracle';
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
const SEC = 1 / 86400;

describe('a basis far from the camera', () => {
	it('keeps the trail on the craft seen from 60 km', async () => {
		let jd = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		const body = readProbeTrail(world, s.probeId)!.body!;
		const up = Math.hypot(...kmScene([0, 0, 60]));
		world.camera = {
			around: 'naif-499',
			eye: [body[0], body[1] + up, body[2]],
			target: body,
			fovDeg: 50,
			heightPx: 1080
		};
		// A fly holds the basis where it is; it lies 2.9 million km away.
		const far: Vec3 = kmScene([2.9e6, 0, 0]);
		const basis = world.focus.focusTruePos;
		for (let k = 0; k < 3; k++) basis[k] += far[k];
		world.focus.focusStartTime = performance.now();
		world.focus.focusDurationMs = 1e12;
		let worst = 0;
		let head = 0;
		const truth = truthInFrame(world, s.probeId, 'naif-499');
		for (let f = 0; f < 60; f++) {
			// Ten minutes a frame, so the window and its write change each frame,
			// with the camera kept 60 km from the craft.
			jd += 600 * SEC;
			const at = truth(jd)!;
			world.camera = { ...world.camera, eye: [at[0], at[1] + up, at[2]], target: at };
			await world.frame(jd);
			const trail = readProbeTrail(world, s.probeId)!;
			const fresh = redrawUngated(world, s.probeId)!;
			const proj = projector(world.camera, cameraOffset(world, 'naif-499'));
			worst = Math.max(worst, polylineGapPx(trail, fresh, proj));
			const a = proj(trail.verts[0].pos);
			const b = proj(trail.body!);
			if (a && b) head = Math.max(head, Math.hypot(a[0] - b[0], a[1] - b[1]));
		}
		process.stdout.write(
			`[basis-lag] I9 worst ${worst.toFixed(3)} px, head ${head.toFixed(3)} px\n`
		);
		expect.soft(worst, 'I9 px from a float64 rewrite').toBeLessThan(0.3);
		expect.soft(head, 'I4 px from the head vertex to the body').toBeLessThan(0.3);
	});
});
