/**
 * A Chebyshev fit that steps between two of its segments, inside the leaf
 * that holds an end of the window: the step bounds that leaf, and the end's
 * samples are taken on the side of the step the end is on. As the clock plays
 * the head over the step, then the window start over it, no frame draws a
 * segment across the step, and the held window draws what a fresh one draws.
 */

import { describe, expect, it, vi } from 'vitest';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	describe as say,
	projector,
	sameTrail,
	truthInFrame,
	worst,
	type Violation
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
const SEG = 13;
const SEC = 1 / 86400;
const PERIOD_S = 2 * Math.PI * Math.sqrt(3790 ** 3 / GM.get(499)!);

/** A Mars orbiter whose fit steps by 200 km before segment 13 of 24 in the
 *  sub-chunk of day 100, and stays stepped after it. */
function stepped() {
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
							const moved = s > stepSub + 1 || (Math.abs(s - stepSub) < 1 && k >= SEG);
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

/** Play 1 s frames over `[from, to]` (UTC JD). Returns the worst I2 among
 *  the segments `pick` keeps, held or fresh, and the frames where the two
 *  differ. */
async function play(
	from: number,
	to: number,
	pick: (v: Violation, headJd: number) => boolean,
	step = SEC
) {
	const world = await openTrailWorld(stepped(), FIXED, camera, from, {
		activeSystemId: 'naif-4',
		focusedId: PROBE
	});
	await world.settledFrame(from);
	let bad: Violation | null = null;
	let badFrames = 0;
	let differ = 0;
	let frames = 0;
	const count = Math.round((to - from) / step);
	for (let k = 0; k <= count; k++) {
		const jd = from + k * step;
		await world.frame(jd);
		frames++;
		const trail = readProbeTrail(world, PROBE)!;
		const fresh = redrawUngated(world, PROBE)!;
		if (!sameTrail(trail, fresh)) differ++;
		const truth = truthInFrame(world, PROBE, trail.frameKey);
		const proj = projector(camera, cameraOffset(world, trail.frameKey));
		// The fresh trail too: a held window may hide what a rebuild draws.
		const w = worst(
			[trail, fresh].flatMap((t) =>
				checkChords(t, truth, proj).filter((v) => pick(v, t.verts[0].jd))
			)
		);
		if (w) {
			badFrames++;
			if (!bad || w.px > bad.px) bad = w;
		}
	}
	return { bad: say(bad), badFrames, differ, frames };
}

describe('Chebyshev step inside the leaf of a window end', () => {
	const edge = utc(START + 100 + SEG / 24);

	it('the head plays over the step', { timeout: 120_000 }, async () => {
		const r = await play(edge - 90 * SEC, edge + 120 * SEC, (v, head) => v.t0 === head);
		process.stdout.write(
			`[cheb-cut head] ${r.frames} frames, I2 head segment ${r.bad} on ${r.badFrames}, ` +
				`differing from fresh ${r.differ}\n`
		);
		expect.soft(r.bad, 'I2 segment out of the head').toBe('ok');
		expect.soft(r.differ, 'I6 frames differing from fresh').toBe(0);
	});

	it.each([
		['forward', 1],
		['backward', -1]
	] as const)('the head steps over the step and its edge samples by 1 ms, %s', async (_n, dir) => {
		const ms = SEC / 1000;
		const r = await play(
			edge - dir * 12 * ms,
			edge + dir * 12 * ms,
			(v, head) => v.t0 === head,
			dir * ms
		);
		expect.soft(r.frames).toBe(25);
		expect.soft(r.bad, 'I2 segment out of the head').toBe('ok');
		expect.soft(r.differ, 'I6 frames differing from fresh').toBe(0);
	});

	it('the window start plays over the step', { timeout: 300_000 }, async () => {
		// The window spans one period, read from the fit: play wide of it.
		const t0Over = edge + PERIOD_S * SEC;
		const r = await play(t0Over - 300 * SEC, t0Over + 300 * SEC, () => true);
		process.stdout.write(
			`[cheb-cut tail] ${r.frames} frames, I2 ${r.bad} on ${r.badFrames}, ` +
				`differing from fresh ${r.differ}\n`
		);
		expect.soft(r.bad, 'I2').toBe('ok');
		expect.soft(r.differ, 'I6 frames differing from fresh').toBe(0);
	});
});
