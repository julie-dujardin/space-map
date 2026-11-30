/**
 * A trail that reaches past the clock's chunk keeps its length when the clock
 * crosses a chunk edge: a halo orbit, because the store holds the chunks its
 * window reads, and a heliocentric cruise, because it spans one chunk of its
 * zone, which the clock's window always holds.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import { checkNoShrink, describe as say, worst } from '../oracle';
import { buildChunks, chebyshevSub, conicKm, tdbJdToEt, type Conic } from '../synthetic';
import { AU_KM, kmToScene } from '#lib/math/units.ts';
import type { Camera, ChunkSource } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const SEC = 1 / 86400;

/** Days of trail drawn behind the head, either side of `edge` (TDB JD), and
 *  the trails themselves. */
async function across(
	data: ChunkSource,
	camera: Camera,
	probeId: string,
	edge: number
): Promise<{
	before: number;
	after: number;
	verts: [number, number];
	trails: [ProbeTrail, ProbeTrail];
}> {
	const jd0 = utc(edge) - 60 * SEC;
	const world = await openTrailWorld(data, FIXED, camera, jd0, { focusedId: probeId });
	const drawn = (): [number, number] => {
		const t = readProbeTrail(world, probeId)!;
		return [t.jd - t.verts[t.verts.length - 1].jd, t.verts.length];
	};
	// One-second frames up to the edge, then over it.
	for (let k = 0; k <= 58; k++) await world.frame(jd0 + k * SEC);
	const [before, nBefore] = drawn();
	const first = readProbeTrail(world, probeId)!;
	for (let k = 59; k <= 62; k++) await world.frame(jd0 + k * SEC);
	// The chunk ahead has come in by now; one more frame draws from it.
	await world.frame(jd0 + 63 * SEC);
	const [after, nAfter] = drawn();
	return {
		before,
		after,
		verts: [nBefore, nAfter],
		trails: [first, readProbeTrail(world, probeId)!]
	};
}

describe('a trail longer than a chunk, as the clock crosses a chunk edge', () => {
	it('Lagrange halo (200 d span, 30 d chunks) keeps its length', async () => {
		const s = scenarios().find((x) => x.name === 'lagrange')!;
		const r = await across(s.data, s.camera, s.probeId, START + 180);
		process.stdout.write(
			`[chunk-pop lagrange] drawn ${r.before.toFixed(2)} d before the edge, ` +
				`${r.after.toFixed(2)} d four seconds later (span 200 d, data from 180 d back); ` +
				`vertices ${r.verts[0]} -> ${r.verts[1]}\n`
		);
		expect.soft(Math.abs(r.before - r.after), 'days lost between two frames').toBeLessThan(1);
		expect.soft(r.after, 'days drawn of the 180 d of data behind the head').toBeGreaterThan(170);
	});

	it('heliocentric cruise (624 d period, 364 d chunks) keeps one chunk', async () => {
		const zone = {
			name: 'probes/interplanetary',
			fitCenterNaif: 10,
			startJd: START - 364 * 4,
			chunkDays: 364,
			subDays: 7,
			chunks: 8,
			float64: true
		};
		const c: Conic = {
			qKm: AU_KM,
			e: 0.3,
			iDeg: 5,
			omDeg: 40,
			wDeg: 30,
			tPeriEt: tdbJdToEt(START - 500),
			mu: GM.get(10)!
		};
		const id = 'probe-1001';
		const data = buildChunks(
			[zone],
			[
				{
					zone: zone.name,
					id,
					fromJd: zone.startJd,
					toJd: zone.startJd + 364 * 8,
					sub: (s0, e0) => chebyshevSub((et) => conicKm(c, et), s0, e0, 4, false)
				}
			]
		);
		const eye = kmToScene(6 * AU_KM);
		const camera: Camera = {
			around: 'naif-10',
			eye: [0, eye, 0.01 * eye],
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		const r = await across(data, camera, id, START + 364);
		process.stdout.write(
			`[chunk-pop cruise] drawn ${r.before.toFixed(1)} d before the edge, ` +
				`${r.after.toFixed(1)} d four seconds later (period 624 d, chunk 364 d); ` +
				`vertices ${r.verts[0]} -> ${r.verts[1]}\n`
		);
		// The window start crosses the chunk edge a year back with the head, so
		// the tail sample, the grid point before it, steps by a leaf: compare
		// what each draws inside the window.
		const lost = worst(checkNoShrink(r.trails[0], r.trails[1], 364));
		expect.soft(say(lost), 'dates drawn before, not after').toBe('ok');
		expect.soft(r.after, 'days drawn: one chunk').toBeGreaterThan(364 * 0.98);
		expect.soft(r.after, 'days drawn: one chunk').toBeLessThan(364 + 7);
	});
});
