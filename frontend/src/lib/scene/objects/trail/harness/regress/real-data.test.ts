/**
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it),
 * through the production store, placer and trail in the harness world: a
 * halo trail across a chunk edge, phasing and unsteady orbits that span their
 * last revolution, and trails on their path seen from a camera on the probe.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import {
	checkChords,
	checkCoverage,
	describe as say,
	projector,
	revolutionDays,
	truthInFrame,
	turns,
	worst
} from '../oracle';
import { kmToScene } from '#lib/math/units.ts';
import { jdToEt } from '#lib/time/jd.ts';
import { LAGRANGE_TRAIL_SPAN_DAYS } from '#lib/fetch/position/probes/trail.ts';
import { readProbeTrail } from '../probe-trail-harness';
import type { Camera } from '../world';
import { DIR, fixedBodies, init, openFor } from '../data-kit';
import type { FixedBody } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const JWST = 'probe-115347456';
const CAPSTONE = 'probe-116109312';
const VIKRAM = 'probe-111718400';
const ODYSSEY = 'probe-84353024';
const PARKER = 'probe-110309376';
const MAVEN = 'probe-120983552';
const CH3_PM = 'probe-117669888';

describe.skipIf(!DIR)('real data', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([JWST, CAPSTONE, VIKRAM, ODYSSEY, PARKER, MAVEN, CH3_PM]));
		fixed = fixedBodies();
	}, 120_000);

	const spanDays = async (id: string, jd: number) => {
		const { trail } = await openFor(fixed, id, jd, 'naif-3');
		if (!trail || trail.verts.length < 2) throw new Error('no trail');
		return {
			span: trail.verts[0].jd - trail.verts[trail.verts.length - 1].jd,
			lagrange: trail.lagrange,
			n: trail.verts.length
		};
	};

	/** A halo trail spans 200 days over 30-day chunks: the store holds them all. */
	it('a halo trail spans the 200 days of one halo loop (JWST, 2023)', async () => {
		// TDB JD 2460132.5 is a chunk boundary of the earth-moon zone.
		const before = await spanDays(JWST, 2460132.49);
		const after = await spanDays(JWST, 2460132.51);
		expect(before.lagrange).toBe(true);
		expect.soft(before.span, 'days drawn before the chunk boundary').toBeGreaterThan(190);
		expect.soft(after.span, 'days drawn after the chunk boundary').toBeGreaterThan(190);
		expect
			.soft(Math.abs(after.span - before.span), 'days the trail changes by over 29 minutes')
			.toBeLessThan(1);
	});

	/** A month-long orbit about Earth with many phasing orbits behind it: the
	 *  trail covers its last revolution as the dense truth sweeps it, for a
	 *  Lagrange trail (in the L1/L2 envelope) co-rotating, within 200 days. */
	it.each([
		['CAPSTONE', CAPSTONE, 2459772.50614],
		['Vikram (Chandrayaan-2)', VIKRAM, 2458722.23281]
	])('%s: the trail covers its span (I5)', async (_name, id, jd) => {
		const { world, trail } = await openFor(fixed, id, jd, 'naif-3');
		if (!trail) throw new Error('no trail');
		const truth = truthInFrame(
			world,
			id,
			trail.frameKey,
			trail.share > 0 ? jd : undefined,
			undefined,
			trail.share
		);
		const cap = trail.lagrange
			? LAGRANGE_TRAIL_SPAN_DAYS
			: world.store.probeInFrame(id, jdToEt(jd), trail.frameKey)!.record.chunkS / 86400;
		const rev = revolutionDays(truth, jd, cap);
		const span = rev.days;
		process.stdout.write(
			`[real-data] ${_name}: ${(jd - trail.verts[trail.verts.length - 1].jd).toFixed(2)} d drawn, ` +
				`${trail.lagrange ? 'Lagrange, ' : ''}revolution ${rev.days.toFixed(2)} d (closed ${rev.closed}), ` +
				`${turns(trail).toFixed(2)} turns\n`
		);
		expect.soft(trail.verts.length, 'vertices (cap is 8192 samples + head)').toBeLessThan(8193);
		expect.soft(say(worst(checkCoverage(trail, truth, span))), 'I5 coverage').toBe('ok');
		expect(rev.closed, 'the truth closes a turn').toBe(true);
		expect.soft(turns(trail), 'turns about the frame body').toBeLessThan(1.1);
	});
	/** The head's sub-chunk is not one orbit: MAVEN's last Mars day falls in
	 *  from 220,000 km, Chandrayaan-3 PM's last Moon day leaves the Moon. Each
	 *  spans the last turn its data sweeps, not a chunk of loops. */
	it.each([
		['MAVEN', MAVEN, 'naif-4', 2461095.4972],
		['Chandrayaan-3 PM', CH3_PM, 'naif-3', 2460255.4972]
	])('%s: an unsteady head sub-chunk spans its last revolution', async (_n, id, sys, jd) => {
		const { world, trail } = await openFor(fixed, id, jd, sys);
		if (!trail) throw new Error('no trail');
		const drawn = jd - trail.verts[trail.verts.length - 1].jd;
		const truth = truthInFrame(world, id, trail.frameKey);
		const cap = world.store.probeInFrame(id, jdToEt(jd), trail.frameKey)!.record.chunkS / 86400;
		const rev = revolutionDays(truth, jd, cap);
		process.stdout.write(
			`[real-data] ${_n}: ${drawn.toFixed(3)} d, revolution ${rev.days.toFixed(3)} d, ${turns(trail).toFixed(2)} turns\n`
		);
		expect.soft(rev.closed, 'the truth closes a turn').toBe(true);
		expect.soft(drawn, 'days drawn').toBeGreaterThan(rev.days * 0.98);
		expect.soft(drawn, 'days drawn').toBeLessThan(rev.days * 1.1);
		expect.soft(turns(trail), 'turns about the frame body').toBeLessThan(1.1);
	});
	/** One period back the trail of a closed orbit comes home to the probe,
	 *  where a camera on the probe is. Its oldest segment is refined too. */
	it.each([
		['2001 Mars Odyssey', ODYSSEY, 'naif-4', 2461371.4401, 300],
		['Parker Solar Probe', PARKER, null, 2460021.53, 20000]
	])('%s: a camera on the probe sees the trail on its path (I2)', async (_n, id, sys, jd, km) => {
		const { world } = await openFor(fixed, id, jd, sys);
		const body = world.bodyObjects.get(id)!.body;
		const rel = [0, 1, 2].map((k) => body.position![k] - body.orbitCenter![k]) as [
			number,
			number,
			number
		];
		const d = kmToScene(km);
		const camera: Camera = {
			around: body.data.parentId,
			eye: [rel[0], rel[1] + d * 0.6, rel[2] + d * 0.8],
			target: rel,
			fovDeg: 50,
			heightPx: 1080
		};
		world.camera = camera;
		world.pausedFrame();
		const trail = readProbeTrail(world, id)!;
		const truth = truthInFrame(world, id, trail.frameKey);
		const found = checkChords(trail, truth, projector(camera)).filter(
			(v) => !v.note?.includes('data jump')
		);
		const oldest = trail.verts[trail.verts.length - 1].jd;
		expect.soft(say(worst(found)), 'I2 chord vs dense truth').toBe('ok');
		expect
			.soft(found.filter((v) => v.t1 !== oldest).length, 'violations away from the oldest segment')
			.toBe(0);
	});
});
