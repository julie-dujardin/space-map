/**
 * A hole in a halo craft's data does not take it out of the Lagrange
 * envelope: a stretch with no data counts as the data that ends it, so the
 * Lagrange share of a craft inside the envelope on both sides of a hole
 * stays 1, and the trail is drawn co-rotating throughout, whatever the
 * hole's length against the ramp.
 *
 * The data: SOHO, Gaia and Euclid as exported, with one sub-chunk served
 * uncoverable (12 hours; Gaia's is 7 days), read 0.1 to 20 days after it;
 * and with 40 days served uncoverable, read 0.25 to 20 days after.
 *
 * Invariant: wherever the placer flags the craft at L1/L2, its share is 1.
 * Skipped without `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { SECONDS_PER_DAY, jdToEt } from '#lib/time/jd.ts';
import { DIR, fmtJd, init, jdAtEt, sourceFor } from '../data-kit';
import { readAt, withHole } from '../hole-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const CASES: [name: string, id: string, inHole: number][] = [
	['SOHO', 'probe-76357632', 2458000],
	['Gaia', 'probe-103354368', 2458000],
	['Euclid', 'probe-117612544', 2461000]
];

const HOLES: [what: string, days: number, after: number[]][] = [
	['one sub-chunk', 0, [0.1, 1, 5, 11, 20]],
	['40 days', 40, [0.25, 1, 5, 11, 20]]
];

describe.skipIf(!DIR)('the Lagrange share across a hole', () => {
	beforeAll(() => init(gm, new Set(CASES.map((c) => c[1]))), 600_000);

	for (const [name, id, inHole] of CASES) {
		for (const [what, days, after] of HOLES) {
			it(`${name}, hole of ${what}`, { timeout: 300_000 }, async () => {
				const hole: [number, number] = [NaN, NaN];
				const from = jdToEt(inHole);
				const holed = withHole(
					sourceFor(new Set([id])),
					id,
					from,
					hole,
					from + days * SECONDS_PER_DAY
				);
				// The hole's ends are known once the chunks either side are read.
				await readAt(holed, id, 'naif-3', inHole - 3);
				await readAt(holed, id, 'naif-3', inHole + days + 3);
				expect(hole[0], 'the hole was made').not.toBeNaN();
				const rows: string[] = [];
				let least = Infinity;
				let flagged = 0;
				for (const d of after) {
					const jd = jdAtEt(hole[1]) + d;
					const r = await readAt(holed, id, 'naif-3', jd);
					rows.push(
						`+${d} d ${r ? `${r.lagrange ? 'L' : '-'} ${r.share.toFixed(4)}` : 'no trail'}`
					);
					if (!r?.lagrange) continue;
					flagged++;
					least = Math.min(least, r.share);
				}
				process.stdout.write(
					`[halo-share-hole] ${name}, hole of ${what} ${fmtJd(jdAtEt(hole[0]))} to ${fmtJd(jdAtEt(hole[1]))}: ${rows.join('; ')}\n`
				);
				expect(flagged, 'dates the placer flags at L1/L2').toBe(after.length);
				expect(least, 'least share while flagged').toBe(1);
			});
		}
	}
});
