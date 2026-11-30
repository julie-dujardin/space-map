/**
 * The escape conic past 32 AU is a function of the data that changes only as
 * fast as the data: it grows from nothing at the 32 AU cut as the oldest data
 * sample passes it (the far end never steps back), and one bad state at the
 * oldest sample does not drop it (the anchor falls back to the nearest state
 * whose hyperbola the data a day on agrees with). Voyager 1 and 2 have a
 * kernel seam the fit rings across, 2020-12-31 and 2021-01-04, which is
 * the oldest sample of their trails a chunk later.
 *
 * Invariant: the far end does not step back by a day in a 72-minute frame;
 * the trail keeps 90 % of its length frame to frame. Skipped without
 * `SPACE_MAP_PROBE_DATA`.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { sceneToKm } from '../oracle';
import { kmToScene } from '#lib/math/units.ts';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';
import { readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import type { Camera, FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

interface Case {
	name: string;
	id: string;
	system: string | null;
	frame: string;
	camKm: number;
	from: number;
	to: number;
	step: number;
}

interface Frame {
	jd: number;
	trail: ProbeTrail;
	span: number;
	km: number;
	tailKm: number;
}

const out = (s: string) => process.stdout.write(s + '\n');

const lengthKm = (t: ProbeTrail): { km: number; tailKm: number } => {
	let km = 0;
	let tailKm = 0;
	for (let i = 0; i + 1 < t.verts.length; i++) {
		if (t.breaks.includes(i)) continue;
		const a = t.verts[i].pos;
		const b = t.verts[i + 1].pos;
		tailKm = sceneToKm(Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]));
		km += tailKm;
	}
	return { km, tailKm };
};

async function play(fixed: FixedBody[], c: Case): Promise<Frame[]> {
	const d = kmToScene(c.camKm) / 4.3;
	const camera: Camera = {
		around: c.frame,
		eye: [0, d * 1.5, d * 4],
		target: [0, 0, 0],
		fovDeg: 50,
		heightPx: 1080
	};
	const { world } = await openFor(fixed, c.id, c.from, c.system, { camera });
	const frames: Frame[] = [];
	for (let jd = c.from; jd <= c.to + 1e-9; jd += c.step) {
		await world.settledFrame(jd);
		const trail = readProbeTrail(world, c.id);
		if (!trail || trail.verts.length < 2 || trail.frameKey !== c.frame) continue;
		frames.push({
			jd,
			trail,
			span: jd - trail.verts[trail.verts.length - 1].jd,
			...lengthKm(trail)
		});
	}
	return frames;
}

const SUN = 'naif-10';

const CONIC: Case[] = [
	{ name: 'Voyager 1, 1988-10-29', id: 'probe-49065984', from: 2447463.5, to: 2447465.5 },
	{ name: 'Pioneer 10, 1985-01-26', id: 'probe-40910848', from: 2446091.5, to: 2446093.5 },
	{ name: 'Pioneer 11, 1991-11-16', id: 'probe-42479616', from: 2448576.5, to: 2448578.5 },
	{ name: 'New Horizons, 2016-03-26', id: 'probe-104804352', from: 2457473.5, to: 2457475.5 },
	{ name: 'New Horizons, 2016-11-05', id: 'probe-104804352', from: 2457697.5, to: 2457699.5 }
].map((c) => ({ ...c, system: null, frame: SUN, camKm: 5e9, step: 0.05 }));

const COLLAPSE: Case[] = [
	{ name: 'Voyager 1, 2021-12-31', id: 'probe-49065984', from: 2459579.45, to: 2459579.6 },
	{ name: 'Voyager 2, 2022-01-04', id: 'probe-49000448', from: 2459583.45, to: 2459583.65 }
].map((c) => ({ ...c, system: null, frame: SUN, camKm: 5e9, step: 0.002 }));

describe.skipIf(!DIR)('the escape conic', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([...CONIC, ...COLLAPSE].map((c) => c.id)));
		fixed = fixedBodies();
	}, 600_000);

	describe('the far end of an escape trail does not step back when its conic comes in', () => {
		for (const c of CONIC) {
			it(c.name, { timeout: 300_000 }, async () => {
				const frames = await play(fixed, c);
				expect(frames.length).toBeGreaterThan(10);
				let worst = { back: 0, a: frames[0], b: frames[0] };
				for (let i = 1; i < frames.length; i++) {
					const a = frames[i - 1];
					const b = frames[i];
					const back = a.jd - a.span - (b.jd - b.span);
					if (back > worst.back) worst = { back, a, b };
				}
				out(
					`[escape-conic] ${c.name}: far end ${worst.back.toFixed(2)} d back between ${fmtJd(worst.a.jd)} and ${fmtJd(worst.b.jd)}: ${worst.a.span.toFixed(2)} → ${worst.b.span.toFixed(2)} d, ${Math.round(worst.a.km / 1e6)} → ${Math.round(worst.b.km / 1e6)} million km (+${((100 * (worst.b.km - worst.a.km)) / worst.a.km).toFixed(1)} %)`
				);
				expect(worst.back, 'days the far end steps back in one 72-minute frame').toBeLessThan(1);
			});
		}
	});

	describe('an escape trail keeps its length from one frame to the next', () => {
		for (const c of COLLAPSE) {
			it(c.name, { timeout: 300_000 }, async () => {
				const frames = await play(fixed, c);
				expect(frames.length).toBeGreaterThan(10);
				const most = frames.reduce((w, f) => (f.km > w.km ? f : w));
				const short = frames.filter((f) => f.km < 0.5 * most.km);
				const least = frames.reduce((w, f) => (f.km < w.km ? f : w));
				out(
					`[escape-conic] ${c.name}: ${Math.round(most.km / 1e6).toLocaleString('en')} million km (${most.span.toFixed(0)} d) drawn; ${Math.round(least.km / 1e6).toLocaleString('en')} million km (${least.span.toFixed(0)} d, ${((100 * least.km) / most.km).toFixed(1)} %) from ${short.length ? fmtJd(short[0].jd) : '-'} to ${short.length ? fmtJd(short[short.length - 1].jd) : '-'} (${(short.length * c.step * 1440).toFixed(0)} min)`
				);
				expect(least.km, 'shortest trail of the play, km').toBeGreaterThan(0.9 * most.km);
			});
		}
	});
});
