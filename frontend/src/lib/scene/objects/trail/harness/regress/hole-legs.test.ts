/**
 * A closed orbit's trail is its last revolution, whatever holes its data
 * has: it winds at most once about the frame centre, and its span moves
 * with the date, so no large share of it goes within a second of play.
 *
 * A stretch of data between two holes that is shorter than one revolution
 * (a one-day sub-chunk of a 24.03 h orbit, a half-day one of a 12.01 h
 * orbit, the months between launch and a week with no fit) must not be read
 * as a flyby leg and drawn whole next to the others.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it).
 * Each trail is built and checked with one camera.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { kmToScene } from '#lib/math/units.ts';
import { turns } from '../oracle';
import type { ProbeTrail } from '../probe-trail-harness';
import type { Camera, FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

interface Case {
	name: string;
	id: string;
	frame: string;
	system: string | null;
	/** Camera distance from the frame body, km. */
	camKm: number;
	/** UTC JD where the trail winds more than once. */
	jd: number;
	/** UTC JDs either side of the moment its older loops go. */
	before: number;
	after: number;
}

const CASES: Case[] = [
	{
		name: 'Pioneer Venus Orbiter, 1978-12-17',
		id: 'probe-53637120',
		frame: 'naif-299',
		system: 'naif-2',
		camKm: 300_000,
		jd: 2443860.49943,
		before: 2443860.49943,
		after: 2443860.5059547
	},
	{
		name: 'Lunar Orbiter 4, 1967-06-05',
		id: 'probe-33611776',
		frame: 'naif-301',
		system: 'naif-3',
		camKm: 30_000,
		jd: 2439647.495,
		before: 2439647.5,
		after: 2439647.51
	},
	{
		name: 'Zond 1, 1965-04-12',
		id: 'probe-28979200',
		frame: 'naif-10',
		system: null,
		camKm: 600_000_000,
		jd: 2438863.2,
		before: 2438863.8,
		after: 2438863.82
	},
	{
		name: 'Spektr-R, 2022-08-18',
		id: 'probe-99729408',
		frame: 'naif-399',
		system: 'naif-3',
		camKm: 1_500_000,
		jd: 2459809.9,
		before: NaN,
		after: NaN
	}
];

function drawnDays(trail: ProbeTrail): number {
	let d = 0;
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		if (!trail.breaks.includes(i)) d += Math.abs(trail.verts[i].jd - trail.verts[i + 1].jd);
	}
	return d;
}

describe.skipIf(!DIR)('real data: an orbit cut by holes into legs under one revolution', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.map((c) => c.id)));
		fixed = fixedBodies();
	}, 300_000);

	const read = async (c: Case, jd: number): Promise<ProbeTrail> => {
		const d = kmToScene(c.camKm) / 4.3;
		const camera: Camera = {
			around: c.frame,
			eye: [0, d * 1.5, d * 4],
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		const { trail } = await openFor(fixed, c.id, jd, c.system, { camera });
		expect(trail, `a trail at ${fmtJd(jd)}`).not.toBeNull();
		expect(trail!.frameKey).toBe(c.frame);
		return trail!;
	};

	it.each(CASES)('$name: at most one turn', { timeout: 120_000 }, async (c) => {
		const trail = await read(c, c.jd);
		const runs = trail.breaks.length + 1;
		process.stdout.write(
			`[hole-legs] ${c.name} ${fmtJd(c.jd)}: frame ${trail.frameKey}, ${trail.verts.length} vertices in ${runs} runs, ` +
				`${(c.jd - trail.verts[trail.verts.length - 1].jd).toFixed(3)} d back, ${drawnDays(trail).toFixed(3)} d drawn, ${turns(trail).toFixed(3)} turns\n`
		);
		expect(turns(trail), 'turns about the frame centre').toBeLessThan(1.05);
	});

	it.each(CASES.filter((c) => Number.isFinite(c.before)))(
		'$name: the span does not drop in a second',
		{ timeout: 120_000 },
		async (c) => {
			// Halve onto the larger drop until the two dates are a second apart.
			let ta = c.before;
			let tb = c.after;
			let a = await read(c, ta);
			let b = await read(c, tb);
			while ((tb - ta) * 86400 > 1.01) {
				const tm = (ta + tb) / 2;
				const m = await read(c, tm);
				if (drawnDays(a) - drawnDays(m) >= drawnDays(m) - drawnDays(b)) [b, tb] = [m, tm];
				else [a, ta] = [m, tm];
			}
			process.stdout.write(
				`[hole-legs] ${c.name}: at ${ta.toFixed(7)} (${fmtJd(ta)}) ${drawnDays(a).toFixed(4)} d drawn, ${turns(a).toFixed(3)} turns, ${a.verts.length} vertices; ` +
					`${((tb - ta) * 86400).toFixed(2)} s later ${drawnDays(b).toFixed(4)} d drawn, ${turns(b).toFixed(3)} turns, ${b.verts.length} vertices\n`
			);
			expect(drawnDays(b), 'days drawn a second later').toBeGreaterThan(0.99 * drawnDays(a));
		}
	);
});
