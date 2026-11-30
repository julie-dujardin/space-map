/**
 * Where a craft's Lagrange share reaches or leaves 1, its trail's oldest end
 * does not jump. Part way in, the trail ends where the blend towards the
 * Lagrange reach puts it, and that reach rises no faster than about ten
 * times the date; all the way in, it must end at the same place, or the
 * end jumps by however far the reach itself ran ahead.
 *
 * The data: a synthetic craft near Sun–Earth L2 swinging ±0.7 rad about the
 * Sun line as seen from Earth, 6 days at each end and 4 between, so its
 * Lagrange reach closes a turn in about 45 days and runs 6 days ahead in
 * moments each time that turn's end meets a dwell; just after one, it leaves
 * the envelope. Played over both at 3 h a frame.
 *
 * Invariant: no pop ({@link playPops}), the narrowed check where the share
 * reaches or leaves 1 included.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { earthHeliocentric } from '#lib/scene/objects/trail/lagrange-frame.ts';
import { tdbToUtc } from '#lib/time/jd.ts';
import { kmToScene } from '#lib/math/units.ts';
import { FIXED, GM, START, ZONES, utc } from '../scenarios';
import { buildChunks, chebyshevSub, etToTdbJd, type KmAt } from '../synthetic';
import { openTrailWorld } from '../probe-trail-harness';
import { playPops } from '../pop-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const PROBE = 'probe-1001';
/** Just after the reach runs ahead over a dwell (traced: 57.9 d), mid-ramp. */
const EXIT = 58;

/** ±0.7 rad about the Sun line, 6 days at each end and 4 between. */
function wave(d: number): number {
	const u = ((d % 20) + 20) % 20;
	const ramp = (x: number) => 0.7 * Math.cos((Math.PI * x) / 4);
	if (u < 6) return 0.7;
	if (u < 10) return ramp(u - 6);
	if (u < 16) return -0.7;
	return -ramp(u - 16);
}

const swing: KmAt = (et) => {
	const jd = tdbToUtc(etToTdbJd(et));
	const { lon } = earthHeliocentric(jd);
	const d = jd - START;
	const theta = d < EXIT ? wave(d) : wave(EXIT) + 0.55 * (d - EXIT);
	const r = 1.5e6 + Math.max(0, d - EXIT) * 4e6;
	const along = r * Math.cos(theta);
	const side = r * Math.sin(theta);
	return [
		along * Math.cos(lon) - side * Math.sin(lon),
		along * Math.sin(lon) + side * Math.cos(lon),
		0
	];
};

const camera = {
	around: 'naif-399',
	eye: [0, kmToScene(3e6), kmToScene(0.1e6)] as [number, number, number],
	target: [0, 0, 0] as [number, number, number],
	fovDeg: 50,
	heightPx: 1080
};

describe('a Lagrange share reaching or leaving 1', () => {
	it('moves the oldest end smoothly', { timeout: 600_000 }, async () => {
		const ZONE_LIST = [ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars];
		const data = buildChunks(ZONE_LIST, [
			{
				zone: ZONES.earthMoon.name,
				id: PROBE,
				fromJd: START,
				toJd: START + 120,
				sub: (s, e) => chebyshevSub(swing, s, e, 4, false)
			}
		]);
		const from = utc(START + EXIT - 8);
		const world = await openTrailWorld(data, FIXED, camera, from, { focusedId: PROBE });
		const [a, b] = [utc(START), utc(START + 120)];
		const r = await playPops(
			world,
			PROBE,
			from,
			utc(START + EXIT + 2),
			0.125,
			undefined,
			() => (jd) => jd >= a && jd < b
		);
		process.stdout.write(
			`[lagrange-share-one] ${r.frames} frames (${r.drawn} drawn), span ${r.least.toFixed(2)}–${r.most.toFixed(2)} d; pops: ${r.pops.join(' / ') || 'none'}; moves: ${r.moves.length}\n`
		);
		expect(r.drawn).toBeGreaterThan(0);
		expect(r.pops).toEqual([]);
	});
});
