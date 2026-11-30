/**
 * A camera close to the head of a Kepler trail while the clock plays both
 * ways. A window holds only while its end leaves and the camera's slack do,
 * so the held window draws what a fresh trail draws at the same date and
 * camera (I6), and the segments at both ends stay on the path (I2).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, scenarios } from '../scenarios';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	describe as say,
	polylineGapPx,
	projector,
	sameTrail,
	truthInFrame,
	worst
} from '../oracle';
import { kmToScene } from '#lib/math/units.ts';
import type { Camera } from '../world';
import type { Vec3 } from '../synthetic';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const SEC = 1 / 86400;

describe.each([
	['ellipse', 150, 1],
	['ellipse', 150, -1],
	['high-e', 300, 1]
] as const)('%s, camera %i km from the head, direction %i', (name, camKm, dir) => {
	it('draws the fresh trail at every frame of a 1 s/frame play', { timeout: 120_000 }, async () => {
		const s = scenarios().find((x) => x.name === name)!;
		const jd0 = s.jds[0];
		const frames = 150;
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd0, {
			activeSystemId: s.activeSystemId,
			focusedId: s.frameKey
		});
		await world.frame(jd0);
		// The camera stands still in the planet's frame, beside where the head
		// is half way through the play, looking along the orbit normal: a chord
		// that cuts the curve shows side on.
		const truth = truthInFrame(world, s.probeId, s.frameKey);
		const mid = truth(jd0 + (dir * frames * SEC) / 2)!;
		const ahead = truth(jd0 + (dir * frames * SEC) / 2 + SEC)!;
		const vel = ahead.map((x, k) => x - mid[k]);
		const nrm: Vec3 = [
			mid[1] * vel[2] - mid[2] * vel[1],
			mid[2] * vel[0] - mid[0] * vel[2],
			mid[0] * vel[1] - mid[1] * vel[0]
		];
		const len = Math.hypot(...nrm);
		const camera: Camera = {
			...s.camera,
			around: s.frameKey,
			eye: mid.map((x, k) => x + (nrm[k] / len) * kmToScene(camKm)) as Vec3,
			target: mid
		};
		world.camera = camera;
		let differ = 0;
		let worstGap = 0;
		let worstGapAt = 0;
		let headChord = null as ReturnType<typeof worst>;
		let tailChord = null as ReturnType<typeof worst>;
		for (let k = 1; k <= frames; k++) {
			const jd = jd0 + dir * k * SEC;
			await world.frame(jd);
			const trail = readProbeTrail(world, s.probeId)!;
			const fresh = redrawUngated(world, s.probeId)!;
			const proj = projector(camera, cameraOffset(world, trail.frameKey));
			if (!sameTrail(trail, fresh)) {
				differ++;
				const px = polylineGapPx(trail, fresh, proj);
				if (px > worstGap) {
					worstGap = px;
					worstGapAt = k;
				}
			}
			// The segment out of the head, and the rest (the window's old end
			// passes the camera too: the orbit closes).
			const all = checkChords(trail, truth, proj);
			const h = worst(all.filter((v) => v.t0 === trail.verts[0].jd));
			const t = worst(all.filter((v) => v.t0 !== trail.verts[0].jd));
			if (h && (!headChord || h.px > headChord.px)) headChord = h;
			if (t && (!tailChord || t.px > tailChord.px)) tailChord = t;
		}
		process.stdout.write(
			`[closeup ${name} ${dir}] frames differing from fresh: ${differ}/${frames}, ` +
				`worst gap ${worstGap.toFixed(2)} px at frame ${worstGapAt}; ` +
				`I2 head segment: ${say(headChord)}; I2 elsewhere: ${say(tailChord)}\n`
		);
		expect.soft(say(headChord), 'I2 segment out of the head').toBe('ok');
		expect.soft(say(tailChord), 'I2 other segments').toBe('ok');
		expect.soft(worstGap, 'I6 px between held and fresh').toBeLessThanOrEqual(0.5);
		expect.soft(differ, 'I6 frames differing from fresh').toBe(0);
	});
});
