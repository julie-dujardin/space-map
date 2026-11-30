/**
 * A flyby's trail holds that flyby: no arc of an earlier pass, months
 * before, drawn next to it.
 *
 * While an Earth flyby crosses the L1/L2 envelope the craft is drawn as a
 * Lagrange craft, whose span is 200 days rather than one chunk (30 d). The
 * pass before lies past a hole, and an open leg past a hole ends the trail,
 * so that span does not reach it.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * Deep Impact's Earth flybys of 2009-06-29, 2009-12-28 and 2010-06-27.
 *
 * Invariant: one run of data, less than a chunk back.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { kmToScene } from '#lib/math/units.ts';
import type { Camera, FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const DEEP_IMPACT = 'probe-89989120';
/** UTC JDs during the Earth flybys of 2009-06-29, 2009-12-28 and 2010-06-27. */
const DATES = [2455011.0, 2455193.0, 2455380.0];

describe.skipIf(!DIR)('a Lagrange-flagged Earth flyby', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([DEEP_IMPACT]));
		fixed = fixedBodies();
	}, 600_000);

	for (const jd of DATES) {
		it(`Deep Impact at ${fmtJd(jd)}`, { timeout: 300_000 }, async () => {
			const d = kmToScene(6_000_000) / 4.3;
			const camera: Camera = {
				around: 'naif-399',
				eye: [0, d * 1.5, d * 4],
				target: [0, 0, 0],
				fovDeg: 50,
				heightPx: 1080
			};
			const { trail } = await openFor(fixed, DEEP_IMPACT, jd, 'naif-3', { camera });
			expect(trail).not.toBeNull();
			const verts = trail!.verts;
			const runs: string[] = [];
			let start = 0;
			for (const e of [...trail!.breaks, verts.length - 1]) {
				if (e > start) runs.push(`${fmtJd(verts[start].jd)} back to ${fmtJd(verts[e].jd)}`);
				start = e + 1;
			}
			const span = jd - verts[verts.length - 1].jd;
			process.stdout.write(
				`[flyby-lagrange] Deep Impact ${fmtJd(jd)}: frame ${trail!.frameKey} lagrange ${trail!.lagrange}, ${verts.length} vertices, ${span.toFixed(2)} d back, runs: ${runs.join('; ')}\n`
			);
			expect(trail!.breaks.length, 'runs of data besides the flyby').toBe(0);
			expect(span, 'days back').toBeLessThan(31);
		});
	}
});
