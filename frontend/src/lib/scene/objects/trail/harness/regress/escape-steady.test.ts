/**
 * How far a Sun-frame trail is an escape trail (cut by length, faded over its
 * whole reach, carried on along its conic) is a property of the last chunk of
 * data, not of the head's instant: the two-body energy is read at eight dates
 * fixed in ET over that chunk, weighted so the share moves with the date. A
 * flyby, a burn or a seam in the data (where a fit's slope is off for
 * minutes) moves one date at most, which starts no escape, so a bound craft
 * keeps its revolution through it. A craft that leaves for good turns into an
 * escape trail once, over a few grid steps, and what a built window holds on
 * includes its fade, so the window is rebuilt as it turns.
 *
 * Invariants I5 (the span holds through a kick and through the data's seams)
 * and I6 (the drawn trail is a rewrite's, its fade included).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { AU_KM } from '#lib/math/units.ts';
import { jdToEt } from '#lib/time/jd.ts';
import { ProbeTrail as TrailWindow } from '#lib/fetch/position/probes/trail.ts';
import { probeSubStateKm } from '#lib/fetch/position/probes/propagate.ts';
import { trailRequest, type ProbeLineState } from '#lib/scene/objects/trail/probe-line.ts';
import { FIXED, GM, START, ZONES, scenarios, utc } from '../scenarios';
import {
	openTrailWorld,
	readProbeTrail,
	redrawUngated,
	type ProbeTrail
} from '../probe-trail-harness';
import {
	checkCoverage,
	describe as say,
	revolutionDays,
	sameTrail,
	sceneToKm,
	trailLengthKm,
	truthInFrame,
	worst
} from '../oracle';
import { buildChunks, chebyshevSub, tdbJdToEt, type Vec3, type ZoneSpec } from '../synthetic';
import type { Camera, FixedBody, TrailWorld } from '../world';
import { DIR, fixedBodies, init, openFor } from '../data-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const MU = GM.get(10)!;
const DAY = 86400;
const zone: ZoneSpec = { ...ZONES.inter, startJd: START - 364 * 2, chunks: 4 };

/** Days drawn back from the head. */
const drawn = (t: ProbeTrail) => t.jd - t.verts[t.verts.length - 1].jd;

/** How far the drawn window and a new trail's window fade over their whole
 *  reach, as an escape trail does. */
function fades(world: TrailWorld): { drawn: number; fresh: number } {
	const bo = world.bodyObjects.get(PROBE)!;
	const st = bo.trail!.userData.probeLine as ProbeLineState;
	const basis = world.focus.focusTruePos;
	const req = trailRequest(bo.body, basis, world.jd, world.trailView(world.jd, basis))!;
	const fresh = new TrailWindow(PROBE, world.store).window(req)!;
	return { drawn: st.window!.fullReach, fresh: fresh.fullReach };
}

describe('a bound craft kicked past escape speed', () => {
	beforeAll(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});
	// A 0.7 AU circle (a 215-day revolution) with a 3.5-day tangential bump
	// that adds up to 20 km/s: the fit's own velocity is past escape speed for
	// most of a day.
	const R = 0.7 * AU_KM;
	const W = Math.sqrt(MU / (R * R * R));
	const K0 = tdbJdToEt(START + 100.6);
	const T = 3.5 * DAY;
	const D = (20 * T) / Math.PI;
	const path = (et: number): Vec3 => {
		const u = (et - K0) / T;
		const bump = u > 0 && u < 1 ? D * Math.sin(Math.PI * u) ** 2 : 0;
		const c = Math.cos(W * et);
		const s = Math.sin(W * et);
		return [R * c - bump * s, R * s + bump * c, 0];
	};
	const data = buildChunks(
		[zone],
		[
			{
				zone: zone.name,
				id: PROBE,
				fromJd: zone.startJd,
				toJd: START + 364 * 2,
				sub: (s, e) => chebyshevSub(path, s, e, 8, false)
			}
		]
	);
	const camera = scenarios().find((x) => x.name === 'helio')!.camera;

	it('keeps its revolution through the kick', { timeout: 300_000 }, async () => {
		const before = utc(START + 99);
		const world = await openTrailWorld(data, FIXED, camera, before, { focusedId: PROBE });
		await world.settledFrame(before);
		const was = drawn(readProbeTrail(world, PROBE)!);
		let unbound = 0;
		for (const day of [101.2, 101.4, 101.6, 101.8]) {
			const jd = utc(START + day);
			await world.settledFrame(jd);
			const trail = readProbeTrail(world, PROBE)!;
			const fix = world.store.probeInFrame(PROBE, jdToEt(jd), 'naif-10')!;
			const st = probeSubStateKm(fix.record.probe, fix.subIdx, jdToEt(jd), MU)!;
			const v = Math.hypot(...st.velocity) / DAY;
			if ((v * v) / 2 >= MU / Math.hypot(...st.position)) unbound++;
			const truth = truthInFrame(world, PROBE, 'naif-10');
			const rev = revolutionDays(truth, jd, 364);
			const i5 = worst(checkCoverage(trail, truth, rev.days));
			process.stdout.write(
				`[escape-steady kick] day ${day}: ${drawn(trail).toFixed(2)} d drawn (${was.toFixed(2)} d before the kick), revolution ${rev.days.toFixed(2)} d; I5 ${say(i5)}\n`
			);
			expect.soft(rev.closed, 'a closed orbit by positions').toBe(true);
			expect.soft(say(i5), `I5 on day ${day}`).toBe('ok');
			expect.soft(drawn(trail), `days drawn on day ${day}`).toBeGreaterThan(0.9 * was);
		}
		expect(unbound, 'dates whose fit velocity reads unbound').toBeGreaterThan(0);
	});
});

describe('a craft passing escape speed for good', () => {
	beforeAll(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});
	const R0 = 40 * AU_KM;
	/** The head passes escape speed here: a long low-thrust burn 40 AU out. */
	const T_FLIP = START + 101.5;
	const path = (et: number): Vec3 => {
		const t = et - tdbJdToEt(T_FLIP);
		const vEsc = Math.sqrt((2 * MU) / R0);
		const s = vEsc * (t + (t * t) / (2 * 2000 * DAY));
		return [R0 + 0.8 * s, 0.6 * s, 0];
	};
	const data = buildChunks(
		[zone],
		[
			{
				zone: zone.name,
				id: PROBE,
				fromJd: zone.startJd,
				toJd: START + 364 * 2,
				sub: (s, e) => chebyshevSub(path, s, e, 16, false)
			}
		]
	);
	const camera = scenarios().find((x) => x.name === 'escape')!.camera;

	/** Frames of an hour over `days` from `from` whose drawn trail is not a
	 *  rewrite's. */
	async function play(world: TrailWorld, from: number, days: number): Promise<string[]> {
		const bad: string[] = [];
		await world.settledFrame(from);
		await world.settledFrame(from);
		for (let jd = from; jd < from + days; ) {
			await world.frame((jd += 1 / 24));
			const f = fades(world);
			const same = sameTrail(readProbeTrail(world, PROBE)!, redrawUngated(world, PROBE)!);
			if (f.drawn !== f.fresh || !same) {
				bad.push(`${(jd - utc(T_FLIP)).toFixed(2)} d (fade ${f.drawn}/${f.fresh}, same ${same})`);
			}
		}
		return bad;
	}

	it(
		'draws a rewrite on every frame, through the head crossing and the turn',
		{ timeout: 600_000 },
		async () => {
			// The day the trail turns into an escape trail, read on fresh windows.
			let jd = utc(T_FLIP - 1);
			const scan = await openTrailWorld(data, FIXED, camera, jd, { focusedId: PROBE });
			await scan.settledFrame(jd);
			let turned = NaN;
			let was = fades(scan).fresh;
			expect(was, 'bound before the head crossing').toBe(0);
			for (; jd < utc(T_FLIP + 364); ) {
				await scan.frame((jd += 1));
				const now = fades(scan).fresh;
				if (now > 0 && was === 0 && Number.isNaN(turned)) turned = jd;
				was = now;
			}
			process.stdout.write(
				`[escape-steady turn] head past escape speed at day 0, escape trail from day ${(turned - utc(T_FLIP)).toFixed(0)}\n`
			);
			expect.soft(was, 'an escape trail a chunk later').toBe(1);
			expect.soft(turned - utc(T_FLIP), 'turns after the head crossing').toBeGreaterThan(1);

			const bad: string[] = [];
			for (const from of [utc(T_FLIP) - 1.5, ...(turned > utc(T_FLIP) + 5 ? [turned - 2.5] : [])]) {
				const world = await openTrailWorld(data, FIXED, camera, from, { focusedId: PROBE });
				bad.push(...(await play(world, from, 4)));
			}
			process.stdout.write(
				`[escape-steady play] ${bad.length} frames differ: ${bad.slice(0, 4).join(', ')}\n`
			);
			expect(bad, 'frames whose drawn trail is not a rewrite').toEqual([]);
		}
	);
});

/** [name, id, UTC JD on a seam, UTC JD a few minutes before it]. */
const SEAMS = [
	['Parker Solar Probe 2026-12-13T00:00', 'probe-110309376', 2461387.5, 2461387.4975],
	['Parker Solar Probe 2025-06-29T00:00', 'probe-110309376', 2460855.5005, 2460855.4975],
	['Parker Solar Probe 2022-06-12T00:00', 'probe-110309376', 2459742.5005, 2459742.4975],
	['STEREO-A 2012-07-27T00:00', 'probe-92659712', 2456135.5005, 2456135.4975],
	['Psyche 2026-11-30T16:27', 'probe-118050816', 2461375.186, 2461375.17],
	['Pioneer 11 1976-05-26T08:23', 'probe-42479616', 2442924.85, 2442924.79]
] as const;

describe.skipIf(!DIR)('real data: a bound craft on a seam in its data', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(SEAMS.map((c) => c[1])));
		fixed = fixedBodies();
	}, 120_000);

	/** The trail at `jd`, built and read with one camera four radii out. */
	const view = async (id: string, jd: number) => {
		const { world, trail: first } = await openFor(fixed, id, jd, null);
		if (!first || first.verts.length < 2) throw new Error('no trail');
		const r = Math.hypot(...first.body!);
		const camera: Camera = {
			around: first.frameKey,
			eye: [0, r * 1.5, r * 4],
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		world.camera = camera;
		world.pausedFrame();
		return { world, trail: readProbeTrail(world, id)! };
	};

	it.each(SEAMS)('%s: the trail keeps its span', async (name, id, jd, before) => {
		const was = await view(id, before);
		const { world, trail } = await view(id, jd);
		const truth = truthInFrame(world, id, trail.frameKey);
		// Bound by positions alone: the speed over the two days before the seam.
		const p0 = truth(jd - 3)!;
		const p1 = truth(jd - 1)!;
		const speed = sceneToKm(Math.hypot(p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])) / (2 * DAY);
		const escape = Math.sqrt((2 * gm.get(10)!) / sceneToKm(Math.hypot(...p1)));
		const chunk = world.store.probeInFrame(id, jdToEt(jd), trail.frameKey)!.record.chunkS / DAY;
		const rev = revolutionDays(
			truth,
			jd,
			chunk,
			trail.verts.map((v) => v.jd)
		);
		const i5 = worst(checkCoverage(trail, truth, rev.closed ? rev.days : chunk));
		process.stdout.write(
			`[escape-steady seam] ${name}: ${drawn(trail).toFixed(2)} d, ${(trailLengthKm(trail) / AU_KM).toFixed(3)} AU drawn; ` +
				`minutes before ${drawn(was.trail).toFixed(2)} d; ${rev.closed ? `revolution ${rev.days.toFixed(2)} d` : `open, ${chunk} d`}; I5 ${say(i5)}\n`
		);
		expect.soft(trail.frameKey).toBe('naif-10');
		expect.soft(speed, 'bound: slower than the escape speed').toBeLessThan(escape);
		expect.soft(say(i5), 'I5').toBe('ok');
		expect
			.soft(drawn(trail), 'days drawn, against minutes before')
			.toBeGreaterThan(0.9 * drawn(was.trail));
	});
});
