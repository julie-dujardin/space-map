/**
 * A halo craft's leg past a hole is part of its orbit, so a hole in its data
 * never cuts its 200-day trail to the days since the hole. A Lagrange trail
 * reads such a leg's shape about Earth in the inertial frame, where a halo
 * is a near-circle about Earth and a flyby a hyperbola; in the Sun–Earth
 * frame it is drawn in, a halo loops round L1 or L2 and fits no conic about
 * Earth either way.
 *
 * The data: SOHO, Gaia and Euclid as exported but for one 12-hour sub-chunk
 * served uncoverable, read 10, 100 and 180 days after it.
 *
 * Invariant: the trail reaches back at least 190 of its 200 days. Skipped
 * without `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { jdToEt } from '#lib/time/jd.ts';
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

describe.skipIf(!DIR)('a halo leg past a hole', () => {
	beforeAll(() => init(gm, new Set(CASES.map((c) => c[1]))), 600_000);

	for (const [name, id, inHole] of CASES) {
		it(name, { timeout: 300_000 }, async () => {
			const hole: [number, number] = [NaN, NaN];
			const holed = withHole(sourceFor(new Set([id])), id, jdToEt(inHole), hole);
			await readAt(holed, id, 'naif-3', inHole + 3);
			expect(hole[0], 'the hole was made').not.toBeNaN();
			const spans: string[] = [];
			let least = Infinity;
			for (const d of [10, 100, 180]) {
				const jd = jdAtEt(hole[1]) + d;
				const r = await readAt(holed, id, 'naif-3', jd);
				const span = r?.span ?? 0;
				least = Math.min(least, span);
				spans.push(`+${d} d ${span.toFixed(1)} d (legs ${r?.legs.join(',') || '-'})`);
			}
			process.stdout.write(
				`[halo-hole] ${name}: hole ${fmtJd(jdAtEt(hole[0]))} to ${fmtJd(jdAtEt(hole[1]))}; ${spans.join('; ')}\n`
			);
			expect(least, 'days drawn after the hole').toBeGreaterThan(190);
		});
	}
});
