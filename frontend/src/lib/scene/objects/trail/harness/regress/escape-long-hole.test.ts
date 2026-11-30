/**
 * An escaping craft stays escaping across a long hole in its data: a date of
 * the escape grid that no record answers is left out of the share, not
 * counted as bound, so a hole that holds most of the grid does not turn the
 * trail into a bound one ending at the hole.
 *
 * The data: Pioneer 10, 202 AU out, after its 252-day Sun-frame hole
 * (2049-12-19 to 2050-08-28), played to 2051-01-05 at 4 d a frame.
 *
 * Invariant: the trail is at least 90 % of the escape length (0.35 of the
 * distance from the Sun) on every frame, as before the hole. Skipped without
 * `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { ESCAPE_TRAIL_SUN_SHARE } from '#lib/fetch/position/probes/trail.ts';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import type { FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PIONEER_10 = 'probe-40910848';

/** Drawn length over the escape length. */
function share(t: ProbeTrail): number {
	let len = 0;
	for (let i = 0; i + 1 < t.verts.length; i++) {
		if (t.breaks.includes(i)) continue;
		const a = t.verts[i].pos;
		const b = t.verts[i + 1].pos;
		len += Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
	}
	return len / (ESCAPE_TRAIL_SUN_SHARE * Math.hypot(...t.body!));
}

describe.skipIf(!DIR)('an escaping craft after a long hole', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([PIONEER_10]));
		fixed = fixedBodies();
	}, 600_000);

	it('Pioneer 10, 2050-08-28 on', { timeout: 300_000 }, async () => {
		const from = 2470046.5;
		const { world } = await openFor(fixed, PIONEER_10, from, null);
		const rows: string[] = [];
		let least = { share: Infinity, jd: NaN };
		let frames = 0;
		for (let jd = from; jd <= 2470176.5; jd += 4) {
			await world.settledFrame(jd);
			const t = readProbeTrail(world, PIONEER_10);
			if (!t || t.verts.length < 2 || !t.body) continue;
			frames++;
			const s = share(t);
			if (s < least.share) least = { share: s, jd };
			if (rows.length < 6 || s < 0.9) rows.push(`${fmtJd(jd)} ${s.toFixed(3)}`);
		}
		process.stdout.write(
			`[escape-long-hole] Pioneer 10: ${frames} frames, least ${least.share.toFixed(3)} of the escape length at ${fmtJd(least.jd)}; ${rows.slice(0, 12).join(', ')}\n`
		);
		expect(frames).toBeGreaterThan(20);
		expect(least.share, 'share of the escape length drawn').toBeGreaterThan(0.9);
	});
});
