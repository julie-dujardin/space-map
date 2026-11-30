/**
 * An escape trail is cut by length, and a hole in its data counts as the
 * chord across it: the hole rule that ends a bound trail at an open leg
 * past a hole does not apply. So the trail goes on past the hole over real
 * data to the length asked, and the conic past 32 AU starts only where the
 * data ends: it never stands in for data the window has.
 *
 * The data: two synthetic hyperbolic escapes about the Sun with one 7-day
 * sub-chunk uncoverable inside the trail's chunk, one 21 AU out (cut in its
 * data at 0.35 of the Sun distance), one 60 AU out (all its data, then the
 * conic), both with a leg past the hole that reads open; and on the exported data (`SPACE_MAP_PROBE_DATA`; skipped without
 * it) the real holes of Voyager 1 (2030, 112 d) and Pioneer 10 (1989, 56 d).
 *
 * Invariant: the trail reaches past the hole; inside 32 AU its length is the
 * escape length; past 32 AU its data reaches back a chunk, and every conic
 * vertex is older than the oldest data vertex.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { AU_KM } from '#lib/math/units.ts';
import { ESCAPE_TRAIL_SUN_SHARE } from '#lib/fetch/position/probes/trail.ts';
import { FIXED, GM, START, kmScene, utc } from '../scenarios';
import {
	UNCOVERABLE,
	buildChunks,
	chebyshevSub,
	conicKm,
	tdbJdToEt,
	type Conic,
	type ZoneSpec
} from '../synthetic';
import { openTrailWorld, readProbeTrail, type ProbeTrail } from '../probe-trail-harness';
import type { Camera, FixedBody } from '../world';
import { DIR, fixedBodies, fmtJd, init, openFor } from '../data-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const ZONE: ZoneSpec = {
	name: 'probes/interplanetary',
	fitCenterNaif: 10,
	startJd: START - 364 * 8,
	chunkDays: 364,
	subDays: 7,
	chunks: 10,
	float64: true
};
const CAMERA: Camera = {
	around: 'naif-10',
	eye: kmScene([0, 0, 120 * AU_KM]),
	target: [0, 0, 0],
	fovDeg: 50,
	heightPx: 1080
};

/** An escape with the sub-chunk holding `holeJd` (TDB) uncoverable. */
function escapeWithHole(c: Conic, holeJd: number) {
	const hole = tdbJdToEt(holeJd);
	return buildChunks(
		[ZONE],
		[
			{
				zone: ZONE.name,
				id: PROBE,
				fromJd: ZONE.startJd,
				toJd: START + 364,
				sub: (s, e) =>
					s <= hole && hole < e ? UNCOVERABLE : chebyshevSub((et) => conicKm(c, et), s, e, 16, true)
			}
		]
	);
}

const len = (a: readonly number[], b: readonly number[]) =>
	Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

/** Length along every segment, gaps as their chords, scene units. */
function lengthOf(t: ProbeTrail): number {
	let d = 0;
	for (let i = 0; i + 1 < t.verts.length; i++) d += len(t.verts[i].pos, t.verts[i + 1].pos);
	return d;
}

function summary(t: ProbeTrail) {
	const data = t.verts.filter((v, i) => i > 0 && !v.model);
	const model = t.verts.filter((v) => v.model);
	return {
		oldest: t.verts[t.verts.length - 1].jd,
		oldestData: Math.min(...data.map((v) => v.jd)),
		newestModel: model.length > 0 ? Math.max(...model.map((v) => v.jd)) : -Infinity,
		model: model.length
	};
}

describe('an escape trail with a hole in its chunk', () => {
	beforeAll(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});

	const base = { iDeg: 20, omDeg: 40, wDeg: 300, mu: GM.get(10)! };
	const jd = utc(START + 300);

	it('inside 32 AU goes on past the hole to its length', { timeout: 300_000 }, async () => {
		const c: Conic = { ...base, qKm: 0.2 * AU_KM, e: 3, tPeriEt: tdbJdToEt(START - 100) };
		const holeJd = START + 240;
		const world = await openTrailWorld(escapeWithHole(c, holeJd), FIXED, CAMERA, jd, {
			focusedId: PROBE
		});
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const t = readProbeTrail(world, PROBE)!;
		const r = Math.hypot(...t.verts[0].pos);
		const want = ESCAPE_TRAIL_SUN_SHARE * r;
		const got = lengthOf(t);
		const s = summary(t);
		process.stdout.write(
			`[escape-hole 21 AU] head ${(r / kmScene([AU_KM, 0, 0])[0]).toFixed(2)} AU, hole ${(jd - utc(holeJd)).toFixed(1)} d back; trail ${(jd - s.oldest).toFixed(1)} d back, ${t.breaks.length} breaks, length ${(got / want).toFixed(4)} of the escape length\n`
		);
		expect.soft(s.oldest, 'reaches past the hole').toBeLessThan(utc(holeJd) - 7);
		expect(Math.abs(got - want), 'the escape length').toBeLessThan(2 ** -9 * r);
	});

	it('past 32 AU draws its data before the conic', { timeout: 300_000 }, async () => {
		const c: Conic = { ...base, qKm: 5 * AU_KM, e: 3, tPeriEt: tdbJdToEt(START - 15 * 365.25) };
		const holeJd = START + 200;
		const world = await openTrailWorld(escapeWithHole(c, holeJd), FIXED, CAMERA, jd, {
			focusedId: PROBE
		});
		await world.settledFrame(jd);
		await world.settledFrame(jd);
		const t = readProbeTrail(world, PROBE)!;
		const s = summary(t);
		process.stdout.write(
			`[escape-hole 60 AU] hole ${(jd - utc(holeJd)).toFixed(1)} d back; data to ${(jd - s.oldestData).toFixed(1)} d back, ${s.model} conic vertices, the newest ${(jd - s.newestModel).toFixed(1)} d back\n`
		);
		expect.soft(s.oldestData, 'data a chunk back').toBeLessThan(jd - 364 + 7.5);
		expect(s.newestModel, 'conic only past the data').toBeLessThanOrEqual(s.oldestData);
	});
});

/** [name, id, UTC JD with the hole in the chunk behind it, hole start and end]. */
const DATA: [string, string, number, number, number][] = [
	['Voyager 1', 'probe-49065984', 2462978.5, 2462766.5, 2462878.5],
	['Pioneer 10', 'probe-40910848', 2448048.5, 2447842.5, 2447898.5]
];

describe.skipIf(!DIR)('an escape trail over a real hole', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(DATA.map((d) => d[1])));
		fixed = fixedBodies();
	}, 600_000);

	for (const [name, id, jd, from, to] of DATA) {
		it(`${name} at ${fmtJd(jd)}`, { timeout: 300_000 }, async () => {
			const { world } = await openFor(fixed, id, jd, null);
			await world.settledFrame(jd);
			const t = readProbeTrail(world, id)!;
			const s = summary(t);
			process.stdout.write(
				`[escape-hole data] ${name} at ${fmtJd(jd)}, hole ${fmtJd(from)} to ${fmtJd(to)}: data to ${fmtJd(s.oldestData)} (${(jd - s.oldestData).toFixed(1)} d back), ${s.model} conic vertices, the newest ${fmtJd(s.newestModel)}\n`
			);
			expect.soft(s.oldestData, 'data past the hole').toBeLessThan(from);
			expect(s.newestModel, 'conic only past the data').toBeLessThanOrEqual(s.oldestData);
		});
	}
});
