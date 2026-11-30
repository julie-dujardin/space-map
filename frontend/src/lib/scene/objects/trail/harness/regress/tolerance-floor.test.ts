/**
 * Data that puts a craft at its frame body's centre, here bobbing 0.15–0.45
 * km from Mars's centre for most of a day before the head leaves (as Venera 1
 * at Venus in an old export). The base tolerance is a share of the distance
 * from the body, never finer than at the body's radius, so it asks for no
 * sub-metre chords there: the window fits at the base tolerance and stays
 * within a pixel of the data from a camera outside the body.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	describe as say,
	projector,
	truthInFrame,
	worst
} from '../oracle';
import { FIXED, GM, START, ZONES, kmScene } from '../scenarios';
import { buildChunks, chebyshevSub, tdbJdToEt, type Vec3 } from '../synthetic';
import type { Camera } from '../world';
import { MAX_TRAIL_SAMPLES } from '#lib/fetch/position/probes/trail.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const PROBE = 'probe-1001';
const T_REF = tdbJdToEt(START + 60);

/** In and out along one line through the centre, every 10 minutes, then
 *  straight out from the last 2 hours of the day to 5,000 km: the head is
 *  outside the body, the data it reaches back over is not. */
function atCentre(et: number): Vec3 {
	const out = Math.max(0, et - (T_REF + 22 * 3600)) / 7200;
	const r = 0.3 + 0.15 * Math.sin((2 * Math.PI * (et - T_REF)) / 600) + 5000 * out * out;
	return [0.6 * r, 0.8 * r, 0];
}

describe('data at the frame body centre', () => {
	it('fits the budget at the base tolerance', { timeout: 120_000 }, async () => {
		const data = buildChunks(
			[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
			[
				{
					zone: ZONES.mars.name,
					id: PROBE,
					fromJd: START + 60,
					toJd: START + 61,
					sub: (s, e) => chebyshevSub(atCentre, s, e, 288, false)
				}
			]
		);
		const camera: Camera = {
			around: 'naif-499',
			eye: kmScene([0, -8000, 20000]),
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		const jd = START + 60.999;
		const world = await openTrailWorld(data, FIXED, camera, jd, {
			activeSystemId: 'naif-4',
			focusedId: PROBE
		});
		await world.settledFrame(jd);
		const trail = readProbeTrail(world, PROBE)!;
		const truth = truthInFrame(world, PROBE, trail.frameKey);
		const i2 = worst(checkChords(trail, truth, projector(camera, cameraOffset(world, 'naif-499'))));
		process.stdout.write(
			`[tolerance-floor] ${trail.verts.length} verts, scale ${trail.scale}/${trail.viewScale}, ` +
				`${(jd - trail.verts[trail.verts.length - 1].jd).toFixed(3)} d; I2 ${say(i2)}\n`
		);
		expect.soft(trail.scale, 'base tolerance multiple').toBe(1);
		expect.soft(trail.viewScale, 'camera tolerance multiple').toBe(1);
		expect.soft(trail.verts.length, 'vertices').toBeLessThan(MAX_TRAIL_SAMPLES);
		expect.soft(say(i2), 'I2').toBe('ok');
	});
});
