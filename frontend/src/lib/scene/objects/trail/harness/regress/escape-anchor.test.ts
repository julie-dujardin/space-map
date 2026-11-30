/**
 * An escape trail is drawn from one chunk of data and goes on along the
 * conic through its oldest data sample. The window start (one chunk behind
 * the head) picks that sample, so the drawn trail depends on it; the trail
 * drawn under play must be what a rewrite over the same store draws.
 *
 * The data: the harness's `escape` world (a hyperbola 60 AU out, Chebyshev,
 * 7-day sub-chunks, 364-day chunks, so the window start crosses a sub-chunk
 * edge when the head does). Play at 1x and at 30 s a frame, both ways, from
 * a head on a sub-chunk edge and from one three frames off it (the fourth
 * frame is on it).
 *
 * Invariants I6 / I9.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import { cameraOffset, polylineGapPx, projector, sameTrail } from '../oracle';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const SEC = 1 / 86400;

describe('an escape trail whose window start passes a sub-chunk edge', () => {
	const s = scenarios().find((x) => x.name === 'escape')!;
	const cases: [string, number, number, number][] = [];
	for (const off of [0, 3]) {
		cases.push(
			[`reverse, 30 s a frame, ${off} off`, -1, 30 * SEC, off],
			[`reverse, 1x, ${off} off`, -1, SEC / 60, off],
			[`forward, 30 s a frame, ${off} off`, 1, 30 * SEC, off],
			[`forward, 1x, ${off} off`, 1, SEC / 60, off]
		);
	}
	it.each(cases)('%s', { timeout: 300_000 }, async (name, dir, per, OFF) => {
		// Day 70 is on the 7-day grid, and so is the window start 364 d before.
		const edge = utc(START + 70);
		let jd = edge - dir * OFF * per;
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		let differ = 0;
		let last = 0;
		let px = 0;
		let note = '';
		const frame = async (step: number, k: number) => {
			jd += dir * step;
			await world.frame(jd);
			const drawn = readProbeTrail(world, s.probeId)!;
			const fresh = redrawUngated(world, s.probeId)!;
			if (sameTrail(drawn, fresh)) return;
			differ++;
			last = k;
			const proj = projector(world.camera, cameraOffset(world, drawn.frameKey));
			px = Math.max(px, polylineGapPx(drawn, fresh, proj));
			note ||= `first: ${drawn.verts.length} vertices drawn, ${fresh.verts.length} in a rewrite`;
		};
		for (let k = 0; k < 40; k++) await frame(per, k);
		// On at an hour a frame for ten days.
		for (let k = 0; k < 240; k++) await frame(1 / 24, 40 + k);
		process.stdout.write(
			`[escape-anchor ${name}] ${differ} of 280 frames drawn differ from a rewrite (last at frame ${last}), ${px.toFixed(3)} px; ${note}\n`
		);
		expect(differ, 'frames whose drawn trail is not a rewrite').toBe(0);
	});
});
