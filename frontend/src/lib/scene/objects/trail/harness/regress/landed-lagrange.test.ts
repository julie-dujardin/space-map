/**
 * A landed craft's trail is the last day of its flight before touchdown,
 * shrinking to nothing over the day after (`LANDED_TRAIL_DAYS`). A craft
 * that left the L1/L2 envelope shortly before it landed is no exception:
 * the reach back to its Lagrange trail that eases the leaving is for a craft
 * in flight.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * Genesis's return capsule, carried by Genesis until 2004-09-08, which left
 * the envelope about L2 nine days before touchdown, played from touchdown to
 * 1.2 days after at 15 minutes a frame. (Hayabusa's capsule, whose carrier
 * left the envelope four days before it landed, has no place after its ride
 * ends, so it draws no landed trail.)
 *
 * Invariant: after touchdown no vertex is older than a day (and a leaf)
 * before the clock, and no pop ({@link checkPop}).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import type { PassengerGraft } from '#lib/fetch/position/probes/passenger.ts';
import type { FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { playPops, spanOf } from '../pop-kit';
import { readProbeTrail } from '../probe-trail-harness';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

/** [name, craft, carrier, ride start and end (UTC JD), touchdown (UTC JD)]. */
const CASES: [string, string, string, number, number, number][] = [
	[
		'Genesis capsule',
		'probe-84856834',
		'probe-84873216',
		2452130.1761574075,
		2453256.5,
		2453257.1654
	]
];
const STEP = 15 / 1440;
/** The oldest vertex starts the refined leaf that holds the window start. */
const LEAF = 0.05;

describe.skipIf(!DIR)('a craft lands soon after leaving the Lagrange envelope', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.flatMap((c) => [c[1], c[2]])));
		fixed = fixedBodies();
	}, 600_000);

	for (const [name, id, carrier, from, to, landing] of CASES) {
		it(`${name} lands ${fmtJd(landing)}`, { timeout: 600_000 }, async () => {
			const ride: PassengerGraft = {
				id,
				carriedFrom: { object_id: carrier, start_jd: from, end_jd: to }
			};
			const jd0 = landing + 0.001;
			const { world } = await openFor(fixed, id, jd0, 'naif-3', { rides: [ride] });
			let most = 0;
			let over = '';
			for (let jd = jd0; jd <= landing + 1.2; jd += STEP) {
				await world.settledFrame(jd);
				const t = readProbeTrail(world, id);
				if (!t || t.verts.length < 2) continue;
				const back = spanOf(t);
				most = Math.max(most, back);
				if (back > 1 + LEAF && !over) over = `${back.toFixed(2)} d back at ${fmtJd(jd)}`;
			}
			const play = await playPops(world, id, jd0, landing + 1.2, STEP);
			process.stdout.write(
				`[landed-lagrange] ${name}: ${play.drawn} of ${play.frames} frames drawn, most ${most.toFixed(3)} d back${over ? ` (first over a day: ${over})` : ''}; pops: ${play.pops.join(' / ') || 'none'}\n`
			);
			expect.soft(play.drawn, 'frames with a trail').toBeGreaterThan(0);
			expect.soft(over, 'a vertex older than a day').toBe('');
			expect(play.pops).toEqual([]);
		});
	}
});
