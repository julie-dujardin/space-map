/**
 * A trail's span moves with the date: no large share of it goes within a
 * second of play.
 *
 * A capture whose data has a hole between the approach and the orbit: the
 * approach past the hole is open, and how much of it the last revolution
 * holds is unknown, so the trail ends at the hole. Drawn whole, it would go
 * in one frame once the orbit the head is on has swept a full turn by
 * itself.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * Galileo at Jupiter, Mars Global Surveyor, Mars Reconnaissance Orbiter and
 * Mars Express, each halved to a second around the moment the orbit closes,
 * and played over half a day around it.
 *
 * Invariant: the days drawn a second later are at least 0.9 of those before;
 * no pop ({@link checkPop}).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { sceneToKm, turns } from '../oracle';
import type { ProbeTrail } from '../probe-trail-harness';
import { kmToScene } from '#lib/math/units.ts';
import type { Camera, FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { playPops } from '../pop-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

interface Case {
	name: string;
	id: string;
	frame: string;
	system: string;
	/** Camera distance from the frame body, km. */
	camKm: number;
	/** UTC JDs either side of the moment the approach leg goes. */
	before: number;
	after: number;
}

const CASES: Case[] = [
	{
		name: 'Galileo at Jupiter, hole 1995-11-19/20',
		id: 'probe-76308480',
		frame: 'naif-599',
		system: 'naif-5',
		camKm: 60_000_000,
		before: 2450246.0,
		after: 2450246.05
	},
	{
		name: 'Mars Global Surveyor, hole 1997-09-11/12',
		id: 'probe-80715776',
		frame: 'naif-499',
		system: 'naif-4',
		camKm: 3_000_000,
		before: 2450706.37,
		after: 2450706.39
	},
	{
		name: 'Mars Reconnaissance Orbiter, hole 2006-03-07/10',
		id: 'probe-90857472',
		frame: 'naif-499',
		system: 'naif-4',
		camKm: 3_000_000,
		before: 2453806.97,
		after: 2453806.99
	},
	{
		name: 'Mars Express, hole 2003-12-21 to 2004-01-17',
		id: 'probe-93536256',
		frame: 'naif-499',
		system: 'naif-4',
		camKm: 3_000_000,
		before: 2453022.88,
		after: 2453022.89
	}
];

function drawn(trail: ProbeTrail): { days: number; km: number } {
	let days = 0;
	let len = 0;
	for (let i = 0; i + 1 < trail.verts.length; i++) {
		if (trail.breaks.includes(i)) continue;
		const a = trail.verts[i];
		const b = trail.verts[i + 1];
		days += Math.abs(a.jd - b.jd);
		len += Math.hypot(a.pos[0] - b.pos[0], a.pos[1] - b.pos[1], a.pos[2] - b.pos[2]);
	}
	return { days, km: sceneToKm(len) };
}

describe.skipIf(!DIR)('a capture with a hole before the orbit', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.map((c) => c.id)));
		fixed = fixedBodies();
	}, 600_000);

	for (const c of CASES) {
		it(c.name, { timeout: 600_000 }, async () => {
			const d = kmToScene(c.camKm) / 4.3;
			const camera: Camera = {
				around: c.frame,
				eye: [0, d * 1.5, d * 4],
				target: [0, 0, 0],
				fovDeg: 50,
				heightPx: 1080
			};
			const read = async (jd: number) => {
				const { world, trail } = await openFor(fixed, c.id, jd, c.system, { camera });
				expect(world.bodyObjects.get(c.id)?.body.data.parentId).toBe(c.frame);
				expect(trail).not.toBeNull();
				return { jd, trail: trail!, ...drawn(trail!) };
			};
			let a = await read(c.before);
			let b = await read(c.after);
			while ((b.jd - a.jd) * 86400 > 1) {
				const m = await read((a.jd + b.jd) / 2);
				if (a.days - m.days > m.days - b.days) b = m;
				else a = m;
			}
			const say = (r: typeof a) =>
				`${r.days.toFixed(4)} d, ${Math.round(r.km).toLocaleString('en')} km drawn in ${r.trail.breaks.length + 1} run(s), ${r.trail.verts.length} vertices, ${turns(r.trail).toFixed(3)} turns, oldest ${fmtJd(r.trail.verts[r.trail.verts.length - 1].jd)}`;
			const from = c.before - 0.25;
			const { world } = await openFor(fixed, c.id, from, c.system, { camera });
			const play = await playPops(world, c.id, from, c.after + 0.25, 0.01);
			process.stdout.write(
				`[capture-hole] ${c.name}: at ${fmtJd(a.jd)} ${say(a)}; ${((b.jd - a.jd) * 86400).toFixed(2)} s later ${say(b)}; played ${play.drawn} of ${play.frames} frames drawn, pops: ${play.pops.join(' / ') || 'none'}\n`
			);
			expect.soft(b.days, 'days drawn a second later').toBeGreaterThan(0.9 * a.days);
			expect.soft(play.drawn, 'frames with a trail').toBeGreaterThan(0);
			expect(play.pops).toEqual([]);
		});
	}
});
