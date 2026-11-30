/**
 * A Chebyshev fit that steps between two of its segments has a gap at the
 * step, whether the edge is a node boundary of the dyadic split (12 or 6 of
 * 24) or not (13 of 24): cuts are found by tree position, on a leaf's start
 * as inside it. No segment is drawn across the step.
 */

import { describe, expect, it, vi } from 'vitest';
import { probeTrailVertices } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	checkOnPath,
	describe as say,
	projector,
	sceneToKm,
	truthInFrame,
	worst
} from '../oracle';
import { FIXED, GM, START, ZONES, kmScene, utc } from '../scenarios';
import { buildChunks, chebyshevSub, conicKm, tdbJdToEt, type Conic, type Vec3 } from '../synthetic';
import type { Camera } from '../world';

vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => GM.get(id)
}));

const PROBE = 'probe-1001';
const ORBIT: Conic = {
	qKm: 3790 * 0.99,
	e: 0.01,
	iDeg: 93,
	omDeg: 30,
	wDeg: 270,
	tPeriEt: tdbJdToEt(START + 0.3),
	mu: GM.get(499)!
};
const STEP_KM = 200;

/** A Mars orbiter whose fit steps by 200 km before segment `seg` of 24 in the
 *  sub-chunk of day 100, and stays stepped after it. */
function stepped(seg: number) {
	const stepSub = tdbJdToEt(START + 100);
	return buildChunks(
		[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
		[
			{
				zone: ZONES.mars.name,
				id: PROBE,
				fromJd: START + 90,
				toJd: START + 110,
				sub: (s, e) =>
					chebyshevSub(
						(et, k) => {
							const p = conicKm(ORBIT, et);
							const moved = s > stepSub + 1 || (Math.abs(s - stepSub) < 1 && k >= seg);
							return moved ? ([p[0], p[1], p[2] + STEP_KM] as Vec3) : p;
						},
						s,
						e,
						24,
						true
					)
			}
		]
	);
}

const camera: Camera = {
	around: 'naif-499',
	eye: kmScene([0, -6000, 18000]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};

async function across(seg: number) {
	const edge = utc(START + 100 + seg / 24);
	const jd = edge + 0.5 / 24;
	const { trail, world } = await probeTrailVertices(
		stepped(seg),
		FIXED,
		PROBE,
		'naif-4',
		jd,
		camera
	);
	if (!trail) throw new Error('no trail');
	const truth = truthInFrame(world, PROBE, 'naif-499');
	const proj = projector(camera, cameraOffset(world, 'naif-499'));
	// The drawn segment over the edge, if any.
	let drawnKm = 0;
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		const a = trail.verts[i];
		const b = trail.verts[i + 1];
		if (trail.breaks.includes(i) || !(b.jd <= edge && a.jd >= edge)) continue;
		drawnKm = sceneToKm(Math.hypot(a.pos[0] - b.pos[0], a.pos[1] - b.pos[1], a.pos[2] - b.pos[2]));
		// Seconds flown over that segment: a real flight covers ~3.4 km/s.
		drawnKm /= Math.max((a.jd - b.jd) * 86400, 1e-3);
	}
	return {
		i1: say(worst(checkOnPath(trail, truth, proj))),
		i2: say(worst(checkChords(trail, truth, proj))),
		kmPerS: drawnKm,
		breaks: trail.breaks.length
	};
}

describe('Chebyshev step between fit segments', () => {
	it('control: a step at edge 13 of 24 is a gap', async () => {
		const r = await across(13);
		expect(r.i2).toBe('ok');
		expect(r.breaks).toBeGreaterThan(0);
	});

	it('a step at edge 12 of 24 (mid sub-chunk) is a gap too', async () => {
		const r = await across(12);
		expect.soft(r.breaks, 'gaps in the trail').toBeGreaterThan(0);
		expect.soft(r.i2, 'I2 chord vs dense truth').toBe('ok');
		expect.soft(r.kmPerS, 'km per second drawn across the edge').toBeLessThan(10);
	});

	it('a step at edge 6 of 24 (quarter) is a gap too', async () => {
		const r = await across(6);
		expect.soft(r.breaks, 'gaps in the trail').toBeGreaterThan(0);
		expect.soft(r.i2, 'I2 chord vs dense truth').toBe('ok');
	});
});
