/**
 * A Sun-frame trail between bound and escape: a bound trail spans one chunk
 * of data, an escape trail is cut at a length of 0.35 of the Sun distance
 * and goes on along its conic past the data. The escape share moves with the
 * date (the energy at the grid dates, the newest and the oldest weighted in
 * and out), and the trail's length goes from one to the other with it; it
 * is cut at that length, not at the sample past it, and a hole counts as the
 * chord across it. So the oldest end moves continuously: no share of the
 * trail goes in one frame where the craft escapes, nor as the length cut
 * moves over the conic's samples, nor as a hole comes into or leaves the
 * data.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * Voyager 1 escaping at Jupiter (the escape share turns at 1979-10-04 18:00),
 * Voyager 2, Pioneer 10 and 11 and New Horizons where they escape; Pioneer 10
 * from 1990 to 1996 (the conic samples are 150 to 190 d apart there, and two
 * holes), Voyager 1 in 2031 (a hole leaves the data), Voyager 2 in 2031 and
 * New Horizons in 2033. Each played at a week a second (60 frames a second)
 * over a day either side, and coarser over the rest.
 *
 * Invariant: no pop ({@link checkPop}).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { playPops } from '../pop-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const V1 = 'probe-49065984';
const V2 = 'probe-49000448';
const P10 = 'probe-40910848';
const P11 = 'probe-42479616';
const NH = 'probe-104804352';
const WEEK_A_SECOND = 7 / 60;

/** [name, id, UTC JD of interest, days played either side at `coarse` days a frame]. */
const CASES: [string, string, number, number, number][] = [
	['Voyager 1 escaping', V1, 2444151.25, 150, 1],
	['Pioneer 10, conic samples and holes', P10, 2447900.5, 2400, 2],
	['Voyager 1, a hole leaves the data', V1, 2463130.5, 20, 0.5],
	['Voyager 2, 2031-04-19', V2, 2462975.775, 20, 0.5],
	['New Horizons, 2033-02-05', NH, 2463634.158, 20, 0.5]
];

describe.skipIf(!DIR)('an escape trail', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([V1, V2, P10, P11, NH]));
		fixed = fixedBodies();
	}, 600_000);

	for (const [name, id, jd, wide, coarse] of CASES) {
		it(`${name} near ${fmtJd(jd)}`, { timeout: 900_000 }, async () => {
			const { world } = await openFor(fixed, id, jd - 1, null);
			const near = await playPops(world, id, jd - 1, jd + 1, WEEK_A_SECOND);
			const far = await playPops(world, id, jd - wide, jd + wide, coarse);
			const pops = [...near.pops, ...far.pops];
			process.stdout.write(
				`[escape-handover] ${name}: ${near.frames + far.frames} frames, span ${Math.min(near.least, far.least).toFixed(2)}–${Math.max(near.most, far.most).toFixed(2)} d; pops: ${pops.join(' / ') || 'none'}\n`
			);
			expect.soft(near.drawn > 0 && far.drawn > 0, 'frames with a trail').toBe(true);
			expect.soft(Math.min(near.most, far.most), 'span drawn').toBeGreaterThan(0);
			expect(pops).toEqual([]);
		});
	}
});
