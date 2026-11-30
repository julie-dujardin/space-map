/**
 * When the first orbit after a capture closes, the approach leaves the trail
 * continuously: the oldest end is the place on the path at the window's
 * start, not the start of the leaf that holds it, which on a straight
 * approach is a whole sub-chunk.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it):
 * eight closures, camera near the frame body, played over the closure with
 * the pop invariant narrowed to a millisecond; and the three of Mars at one
 * second a frame (1x), where no frame may take a tenth of the drawn length.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { sceneToKm } from '../oracle';
import { kmToScene } from '#lib/math/units.ts';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { playPops } from '../pop-kit';
import { readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import type { Camera, FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

interface Closure {
	name: string;
	id: string;
	system: string;
	frame: string;
	camKm: number;
	/** UTC JD range over which the first orbit closes, and the frame step. */
	from: number;
	to: number;
	step: number;
	/** Also played at one second a frame. */
	realTime?: boolean;
}

const CLOSURES: Closure[] = [
	{
		name: '2001 Mars Odyssey, 2001-10-24',
		id: 'probe-84353024',
		system: 'naif-4',
		frame: 'naif-499',
		camKm: 5e4,
		from: 2452207.329,
		to: 2452207.337,
		step: 0.001,
		realTime: true
	},
	{
		name: 'MAVEN, 2014-09-23',
		id: 'probe-120983552',
		system: 'naif-4',
		frame: 'naif-499',
		camKm: 5e4,
		from: 2456923.981,
		to: 2456923.989,
		step: 0.001,
		realTime: true
	},
	{
		name: 'ExoMars TGO, 2016-10-23',
		id: 'probe-109281280',
		system: 'naif-4',
		frame: 'naif-499',
		camKm: 5e4,
		from: 2457685.314,
		to: 2457685.322,
		step: 0.001,
		realTime: true
	},
	{
		name: 'Mars Hope, 2021-02-10',
		id: 'probe-113205248',
		system: 'naif-4',
		frame: 'naif-499',
		camKm: 5e4,
		from: 2459255.98,
		to: 2459256.6,
		step: 0.005
	},
	{
		name: 'Mars Orbiter Mission, 2014-09-27',
		id: 'probe-103178240',
		system: 'naif-4',
		frame: 'naif-499',
		camKm: 5e4,
		from: 2456926.98,
		to: 2456927.6,
		step: 0.005
	},
	{
		name: 'Mars Climate Orbiter, 1999-09-23',
		id: 'probe-80879616',
		system: 'naif-4',
		frame: 'naif-499',
		camKm: 5e4,
		from: 2451444.93,
		to: 2451445.55,
		step: 0.005
	},
	{
		name: 'MESSENGER, 2011-03-18',
		id: 'probe-89325568',
		system: 'naif-1',
		frame: 'naif-199',
		camKm: 3e4,
		from: 2455638.66,
		to: 2455639.28,
		step: 0.005
	},
	{
		name: 'THEMIS-B at the Moon, 2011-06-27',
		id: 'probe-93134849',
		system: 'naif-3',
		frame: 'naif-301',
		camKm: 2e4,
		from: 2455739.99,
		to: 2455740.61,
		step: 0.005
	}
];

const lengthOf = (t: ProbeTrail): number => {
	let len = 0;
	for (let i = 0; i + 1 < t.verts.length; i++) {
		if (t.breaks.includes(i)) continue;
		const [a, b] = [t.verts[i].pos, t.verts[i + 1].pos];
		len += Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
	}
	return sceneToKm(len);
};

describe.skipIf(!DIR)('the approach at the first closed orbit', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CLOSURES.map((c) => c.id)));
		fixed = fixedBodies();
	}, 600_000);

	const near = (c: Closure): Camera => {
		const d = kmToScene(c.camKm) / 4.3;
		return {
			around: c.frame,
			eye: [0, d * 1.5, d * 4],
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
	};

	for (const c of CLOSURES) {
		it(`${c.name}: no pop`, { timeout: 600_000 }, async () => {
			const { world } = await openFor(fixed, c.id, c.from, c.system, { camera: near(c) });
			const r = await playPops(world, c.id, c.from, c.to, c.step);
			process.stdout.write(
				`[capture-closure] ${c.name}: ${r.drawn} of ${r.frames} frames drawn, span ${r.least.toFixed(3)}–${r.most.toFixed(3)} d; ${r.pops.join(' / ') || 'no pop'}\n`
			);
			expect(r.drawn).toBeGreaterThan(0);
			expect(r.pops).toEqual([]);
		});

		if (!c.realTime) continue;
		it(`${c.name}: no frame at 1x drops a tenth of the trail`, { timeout: 600_000 }, async () => {
			const { world } = await openFor(fixed, c.id, c.from, c.system, { camera: near(c) });
			const second = 1 / 86400;
			let prev: ProbeTrail | null = null;
			let worst = { share: 0, jd: c.from, km: 0 };
			const n = Math.floor((c.to - c.from) / second);
			for (let k = 0; k <= n; k++) {
				const jd = c.from + k * second;
				await world.settledFrame(jd);
				const cur = readProbeTrail(world, c.id);
				if (!cur || cur.verts.length < 2 || cur.frameKey !== c.frame) continue;
				if (prev) {
					const was = lengthOf(prev);
					const lost = (was - lengthOf(cur)) / was;
					if (lost > worst.share) worst = { share: lost, jd, km: was - lengthOf(cur) };
				}
				prev = cur;
			}
			process.stdout.write(
				`[capture-closure] ${c.name}: worst one-second frame drops ${(100 * worst.share).toFixed(1)} % (${Math.round(worst.km)} km) at ${fmtJd(worst.jd)}\n`
			);
			expect(prev).not.toBeNull();
			expect(worst.share).toBeLessThan(0.1);
		});
	}
});
