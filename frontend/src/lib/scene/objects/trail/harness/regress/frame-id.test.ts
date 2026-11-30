/**
 * What a trail keeps per drawn frame (the walk back, the sweep tables) is
 * keyed on the frame's name, not on the function a request carries: a caller
 * that builds that function afresh for each request still gets a window that
 * holds, and the tables do not grow by one set a frame.
 *
 * Invariants I6 (the trail is the same either way) and I7 (at most 64
 * evaluations of `window()` a frame at 1x).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, scenarios } from '../scenarios';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import { evals } from '../synthetic';
import type { TrailRequest } from '#lib/fetch/position/probes/trail.ts';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'lagrange')!;

/** The same frame through a function made for this request. */
function fresh(frame: unknown): TrailRequest['toCameraFrame'] {
	if (typeof frame === 'function') {
		return ((...args: unknown[]) => frame(...args)) as unknown as TrailRequest['toCameraFrame'];
	}
	const f = frame as NonNullable<TrailRequest['toCameraFrame']> | undefined;
	return f && { id: f.id, at: (et, x, y, z) => f.at(et, x, y, z) };
}

describe('a Lagrange trail asked with a new frame function each frame', () => {
	it('holds its window', { timeout: 300_000 }, async () => {
		const jd0 = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd0, { focusedId: s.probeId });
		await world.settledFrame(jd0);
		const pt = world.bodyObjects.get(s.probeId)!.body.probeTrail!;
		const inner = pt.window.bind(pt);
		let asked = 0;
		pt.window = (req) => {
			asked++;
			return inner({ ...req, toCameraFrame: fresh(req.toCameraFrame) });
		};
		const frames = 60;
		evals.n = 0;
		let jd = jd0;
		for (let k = 0; k < frames; k++) await world.frame((jd += 1 / 86400 / 60));
		const perFrame = evals.n / frames;
		const trail = readProbeTrail(world, s.probeId)!;
		pt.window = inner;
		const same = sameTrail(trail, redrawUngated(world, s.probeId)!);
		process.stdout.write(
			`[frame-id] ${asked} requests over ${frames} frames at 1x: ${perFrame.toFixed(1)} evaluations a frame; ` +
				`same as a fresh window: ${same}\n`
		);
		expect.soft(trail.lagrange, 'drawn co-rotating').toBe(true);
		expect.soft(same, 'I6: the trail is a fresh window').toBe(true);
		expect.soft(perFrame, 'I7: evaluations a frame at 1x').toBeLessThanOrEqual(64);
	});
});
