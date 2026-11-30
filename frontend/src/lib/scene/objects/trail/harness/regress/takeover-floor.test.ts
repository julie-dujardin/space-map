/**
 * At every date behind the head the trail draws the record that answers
 * there by the placer's rule (the best-ranked record that covers the date),
 * and what it draws under play is what a rewrite draws.
 *
 * The data: a Mars orbiter in the Mars zone (1-day sub-chunks), and a record
 * of another fit, further out, in a zone ranked above it and stamped to
 * Mars, that ends on day 9.3 (closed case, 0.1-day grid) or day 12.5 (open
 * case, 2.5-day grid). The head is the first frame at or past the end of the
 * higher record, within 0.1 ms of it: a frame at 1x lands there once in
 * about 170 crossings (16.7 ms a frame).
 *
 * Invariants I1 / I5 (the record drawn at a date is the one that answers
 * there) and I6 / I9 on the frames after.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { jdToEt } from '#lib/time/jd.ts';
import { FIXED, GM, START, ZONES, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import { cameraOffset, polylineGapPx, projector, sameTrail, sceneToKm } from '../oracle';
import {
	buildChunks,
	chebyshevSub,
	conicKm,
	keplerSub,
	tdbJdToEt,
	type Conic,
	type ZoneSpec
} from '../synthetic';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));
beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const PROBE = 'probe-1001';
const mu = GM.get(499)!;
const orbit = (days: number): Conic => ({
	qKm: Math.cbrt(mu * ((days * 86400) / (2 * Math.PI)) ** 2),
	e: 0,
	iDeg: 30,
	omDeg: 20,
	wDeg: 0,
	tPeriEt: tdbJdToEt(START),
	mu
});
const FRAME = 1 / 86400 / 60;
const startEt = tdbJdToEt(START);

interface Case {
	name: string;
	/** Periods of the lower and the higher record's orbits, days. */
	own: number;
	other: number;
	/** Sub-chunk grid of the higher zone and the higher record's range, days. */
	grid: number;
	from: number;
	to: number;
	lower: 'Kepler' | 'Chebyshev';
}

const CASES: Case[] = [
	{
		name: 'closed orbit, Kepler',
		own: 0.4,
		other: 0.8,
		grid: 0.1,
		from: 9,
		to: 9.25,
		lower: 'Kepler'
	},
	{
		name: 'closed orbit, Chebyshev',
		own: 0.4,
		other: 0.8,
		grid: 0.1,
		from: 9,
		to: 9.25,
		lower: 'Chebyshev'
	},
	{
		name: 'open orbit, Kepler',
		own: 300,
		other: 600,
		grid: 2.5,
		from: 2.5,
		to: 11,
		lower: 'Kepler'
	},
	{
		name: 'open orbit, Chebyshev',
		own: 300,
		other: 600,
		grid: 2.5,
		from: 2.5,
		to: 11,
		lower: 'Chebyshev'
	}
];

describe('a head just past the end of a higher-ranked record', () => {
	it.each(CASES)('$name', { timeout: 300_000 }, async (c) => {
		const own = orbit(c.own);
		const other = orbit(c.other);
		const HIGHER: ZoneSpec = {
			name: 'probes/stamped',
			fitCenterNaif: 10,
			startJd: START,
			chunkDays: 90,
			subDays: c.grid,
			chunks: 2,
			float64: true
		};
		const data = buildChunks(
			[HIGHER, ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
			[
				{
					zone: HIGHER.name,
					id: PROBE,
					fromJd: START + c.from,
					toJd: START + c.to,
					fitCenter: 'naif-499',
					sub: (s, e) => chebyshevSub((et) => conicKm(other, et), s, e, 8, false)
				},
				{
					zone: ZONES.mars.name,
					id: PROBE,
					fromJd: START,
					toJd: START + 60,
					sub: (s, e) =>
						c.lower === 'Kepler'
							? keplerSub(own, s)
							: chebyshevSub((et) => conicKm(own, et), s, e, 24, true)
				}
			]
		);
		const base = scenarios().find((x) => x.name === 'ellipse')!;
		const camera: Camera = {
			...base.camera,
			eye: base.camera.eye.map((x) => (x * other.qKm) / 3790) as [number, number, number]
		};
		const ends = data.chunk(HIGHER.name, 0)!.probes[0].subEndEt;
		const endEt = ends[ends.length - 1];
		const endDay = (endEt - startEt) / 86400;
		// The first JD at or past the end of the higher record.
		let jd = utc(START) + endDay - 2 ** -24;
		while (!(jdToEt(jd) >= endEt)) jd += 2 ** -31;
		const past = (jdToEt(jd) - endEt) * 1000;
		const world = await openTrailWorld(data, FIXED, camera, jd, { focusedId: PROBE });
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const first = readProbeTrail(world, PROBE)!;
		// The last sub-chunk of the higher record, its edge samples included:
		// every vertex dated there lies on the higher record's orbit.
		const inside = first.verts.slice(1).filter((v) => {
			const day = v.jd - utc(START);
			return day >= endDay - c.grid - 1e-9 && day < endDay;
		});
		const wrong = inside.filter(
			(v) => Math.abs(sceneToKm(Math.hypot(...v.pos)) - other.qKm) > 0.1 * other.qKm
		);
		let differ = 0;
		let px = 0;
		const FRAMES = 600;
		for (let k = 0; k < FRAMES; k++) {
			jd += FRAME;
			await world.frame(jd);
			const drawn = readProbeTrail(world, PROBE)!;
			const fresh = redrawUngated(world, PROBE)!;
			if (sameTrail(drawn, fresh)) continue;
			differ++;
			px = Math.max(
				px,
				polylineGapPx(drawn, fresh, projector(world.camera, cameraOffset(world, drawn.frameKey)))
			);
		}
		process.stdout.write(
			`[takeover-floor ${c.name}] head ${past.toFixed(3)} ms past the end of the higher record (day ${endDay.toFixed(1)}): ` +
				`${wrong.length} of the ${inside.length} vertices dated in its last ${c.grid} d lie on the lower record's orbit ` +
				`(${own.qKm.toFixed(0)} km, the higher one's is ${other.qKm.toFixed(0)} km); then at 1x ${differ} of ${FRAMES} frames differ from a rewrite, ${px.toFixed(1)} px\n`
		);
		expect.soft(past, 'ms past the end').toBeLessThan(0.1);
		expect.soft(inside.length, 'vertices dated in the last sub-chunk').toBeGreaterThan(0);
		expect
			.soft(wrong.length, 'vertices drawn from the lower record where the higher answers')
			.toBe(0);
		expect.soft(differ, 'I6: frames at 1x whose drawn trail is not a rewrite').toBe(0);
	});
});
