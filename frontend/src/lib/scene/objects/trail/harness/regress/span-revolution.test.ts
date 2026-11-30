/**
 * A closed orbit's trail covers its last revolution as the positions sweep
 * it, whatever the fit's two-body energy says: a 2-hour loop about Mars read
 * with a GM that calls it open (a perturbed or small-body fit), or with one
 * that calls it a 10-minute orbit, draws one loop. The sweep is linear in
 * time inside a step, so the span moves with the date and its oldest end
 * never steps back under forward play; a departure keeps one loop of the
 * orbit it left.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { FIXED, GM, START, ZONES, kmScene } from '../scenarios';
import { turns } from '../oracle';
import { buildChunks, chebyshevSub, tdbJdToEt, type Vec3 } from '../synthetic';
import type { Camera } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const T_REF = tdbJdToEt(START + 60);
const DEPART = tdbJdToEt(START + 70);
const PERIOD_S = 7200;
const SEC = 1 / 86400;

/** A 2-hour loop 4,000 km about Mars; from {@link DEPART} on, straight out
 *  along the loop's tangent there. */
function path(et: number): Vec3 {
	const t = Math.min(et, DEPART);
	const th = (2 * Math.PI * (t - T_REF)) / PERIOD_S;
	const p: Vec3 = [4000 * Math.cos(th), 4000 * Math.sin(th), 300 * Math.sin(th / 7)];
	if (et <= DEPART) return p;
	const v = (2 * Math.PI * 4000) / PERIOD_S;
	return [p[0] - v * Math.sin(th) * (et - DEPART), p[1] + v * Math.cos(th) * (et - DEPART), p[2]];
}

const data = buildChunks(
	[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
	[
		{
			zone: ZONES.mars.name,
			id: PROBE,
			fromJd: START + 60,
			toJd: START + 75,
			sub: (s, e) => chebyshevSub(path, s, e, 48, false)
		}
	]
);

const camera: Camera = {
	around: 'naif-499',
	eye: kmScene([0, -20000, 60000]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};

async function trailAt(jd: number) {
	const world = await openTrailWorld(data, FIXED, camera, jd, {
		activeSystemId: 'naif-4',
		focusedId: PROBE
	});
	await world.settledFrame(jd);
	return { world, trail: readProbeTrail(world, PROBE)! };
}

const days = (t: { jd: number; verts: { jd: number }[] }) => t.jd - t.verts[t.verts.length - 1].jd;

describe('the span is the last revolution of the positions', () => {
	beforeEach(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});

	it.each([
		['the true GM', 1],
		['a GM that calls it open', 1e-6],
		['a GM that calls it a 10-minute orbit', 30]
	])('a 2-hour loop with %s spans one loop', async (_name, share) => {
		gm.set(499, GM.get(499)! * share);
		for (const jd of [START + 62.3, START + 65.71, START + 68.05]) {
			const { trail } = await trailAt(jd);
			const d = days(trail);
			process.stdout.write(
				`[span-revolution ${_name}] jd ${jd}: ${(d * 24).toFixed(3)} h, ${turns(trail).toFixed(3)} turns, ${trail.verts.length} verts\n`
			);
			expect.soft(d * 86400, 'seconds drawn').toBeGreaterThanOrEqual(PERIOD_S * 0.98);
			expect.soft(d * 86400, 'seconds drawn').toBeLessThan(PERIOD_S * 1.1);
			expect.soft(turns(trail), 'turns').toBeLessThan(1.1);
		}
	});

	it('moves with the date: the oldest end never steps back', async () => {
		gm.set(499, GM.get(499)! * 1e-6);
		const jd0 = START + 64.2;
		const { world } = await trailAt(jd0);
		let last = -Infinity;
		let back = 0;
		let lo = Infinity;
		let hi = 0;
		for (let k = 0; k <= 600; k++) {
			const jd = jd0 + k * 20 * SEC;
			await world.frame(jd);
			const t = readProbeTrail(world, PROBE)!;
			const oldest = t.verts[t.verts.length - 1].jd;
			if (oldest < last - 1e-9) back++;
			last = oldest;
			lo = Math.min(lo, days(t));
			hi = Math.max(hi, days(t));
		}
		process.stdout.write(
			`[span-revolution play] span ${(lo * 24).toFixed(3)}–${(hi * 24).toFixed(3)} h, steps back ${back}\n`
		);
		expect(back, 'frames whose oldest end moved back').toBe(0);
		expect(hi - lo, 'days the span varies by').toBeLessThan(0.05);
	});

	it('a departure keeps one loop of the orbit it left', async () => {
		gm.set(499, GM.get(499)! * 1e-6);
		const jd = START + 71.5;
		const { trail } = await trailAt(jd);
		const back = (jd - (START + 70)) * 86400;
		// The straight leg out sweeps atan(distance / radius); the rest of the
		// turn is the orbit it left.
		const v = (2 * Math.PI * 4000) / PERIOD_S;
		const loop = 1 - Math.atan((v * back) / 4000) / (2 * Math.PI);
		const d = days(trail) * 86400;
		process.stdout.write(
			`[span-revolution departure] ${(d / 3600).toFixed(2)} h back (${(back / 3600).toFixed(2)} h out), ` +
				`${turns(trail).toFixed(3)} turns, loop share ${loop.toFixed(3)}\n`
		);
		expect(d, 'seconds drawn').toBeGreaterThan(back + 0.97 * loop * PERIOD_S);
		expect(d, 'seconds drawn').toBeLessThan(back + 1.03 * loop * PERIOD_S);
		expect(turns(trail), 'turns').toBeLessThan(1.05);
	});
});
