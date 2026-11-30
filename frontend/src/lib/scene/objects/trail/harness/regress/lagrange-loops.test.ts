/**
 * A Lagrange trail spans its last revolution as it is drawn, co-rotating with
 * the Sun–Earth line, within 200 days. A halo circles the Sun–Earth line at
 * under about 30° from Earth, so it sweeps well under a turn about Earth in a
 * halo period and keeps its 200 days; the launch, phasing and petal loops a
 * craft flew before it are turns about Earth, so the trail closes one loop
 * into them and the rest are not read. The window then fits the sample
 * budget at the base tolerance, from afar and from Earth.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it).
 * Invariants I2 (at both cameras), I5 (the co-rotating revolution is drawn)
 * and I7 (at most 4096 evaluations for a fresh window, and at most
 * {@link PLAY_EVALS} a frame at 1 d/s: a held window reads only its head).
 * The ms are printed, not asserted: they swing with the machine's load.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { kmToScene } from '#lib/math/units.ts';
import {
	checkChords,
	checkCoverage,
	describe as say,
	MAX_COARSE_TURNS,
	projector,
	revolutionDays,
	truthInFrame,
	turns,
	worst
} from '../oracle';
import { LAGRANGE_TRAIL_SPAN_DAYS } from '#lib/fetch/position/probes/trail.ts';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import type { Camera, FixedBody } from '../world';
import { DIR, FAR, counting, evals, fixedBodies, init, sourceFor } from '../data-kit';
import { saySeen, seenChords, worstSeen } from '../seen-kit';

/** Evaluations of `window()` a frame at 1 d/s, on average. */
const PLAY_EVALS = 64;

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

/** [name, id, UTC JD]: on the halo or the petals, within 200 d of the loops. */
const CASES: [string, string, number][] = [
	['LISA Pathfinder 2016-04-26', 'probe-106278912', 2457505.34311],
	['LISA Pathfinder 2016-06-20', 'probe-106278912', 2457560.0],
	['Aditya-L1 2024-02-01', 'probe-117874688', 2460342.15274],
	['Aditya-L1 2024-03-20', 'probe-117874688', 2460390.0],
	['Wind 1995-05-21', 'probe-74735616', 2449858.0],
	['CAPSTONE 2022-10-16', 'probe-116109312', 2459869.0]
];

describe.skipIf(!DIR)('real data: a Lagrange trail after phasing loops', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.map((c) => c[1])));
		fixed = fixedBodies();
	}, 300_000);

	it.each(CASES)('%s', { timeout: 300_000 }, async (name, id, jd0) => {
		evals.n = 0;
		const world = await openTrailWorld(counting(sourceFor(new Set([id]))), fixed, FAR, jd0, {
			activeSystemId: 'naif-3',
			focusedId: id
		});
		await world.settledFrame(jd0);
		const fresh = evals.n;
		const far = readProbeTrail(world, id)!;
		const r = Math.hypot(...far.body!);
		for (const [where, d] of [
			['four trail radii out', r],
			['three Earth radii from Earth', kmToScene(19134) / 4.3]
		] as const) {
			const camera: Camera = {
				around: far.frameKey,
				eye: [0, d * 1.5, d * 4],
				target: [0, 0, 0],
				fovDeg: 50,
				heightPx: 1080
			};
			world.camera = camera;
			world.pausedFrame();
			const trail = readProbeTrail(world, id)!;
			const truth = truthInFrame(world, id, trail.frameKey, jd0);
			const rev = revolutionDays(
				truth,
				jd0,
				LAGRANGE_TRAIL_SPAN_DAYS,
				trail.verts.map((v) => v.jd)
			);
			const i2 = worst(checkChords(trail, truth, projector(camera)));
			const i5 = worst(checkCoverage(trail, truth, rev.days));
			const seen = worstSeen(seenChords(trail, truth, camera));
			process.stdout.write(
				`[lagrange-loops] ${name}, camera ${where}: ${(jd0 - trail.verts[trail.verts.length - 1].jd).toFixed(1)} d, ` +
					`${turns(trail).toFixed(2)} turns, ${trail.verts.length} vertices, scale ${trail.scale}/${trail.viewScale}; ` +
					`revolution ${rev.closed ? rev.days.toFixed(1) : 'open'}; I2 ${say(i2)}; I5 ${say(i5)}; as seen ${saySeen(seen)}\n`
			);
			expect.soft(trail.lagrange, 'drawn co-rotating').toBe(true);
			expect.soft(say(i2), `I2, camera ${where}`).toBe('ok');
			expect.soft(say(i5), `I5, camera ${where}`).toBe('ok');
			expect.soft(saySeen(seen), `I2 as seen, camera ${where}`).toBe('ok');
			expect.soft(trail.scale, `base tolerance multiple, camera ${where}`).toBe(1);
			expect.soft(trail.viewScale, `camera tolerance multiple, camera ${where}`).toBe(1);
			expect
				.soft(turns(trail), `turns about Earth, camera ${where}`)
				.toBeLessThan(MAX_COARSE_TURNS);
		}
		world.camera = FAR;
		await world.settledFrame(jd0);
		const pt = world.bodyObjects.get(id)!.body.probeTrail!;
		const inner = pt.window.bind(pt);
		let ms = 0;
		let played = 0;
		pt.window = (req) => {
			const a = performance.now();
			const e = evals.n;
			const w = inner(req);
			played += evals.n - e;
			ms += performance.now() - a;
			return w;
		};
		for (let k = 0, jd = jd0; k < 120; k++) await world.frame((jd += 1 / 60));
		pt.window = inner;
		process.stdout.write(
			`[lagrange-loops] ${name}: fresh window ${fresh} evaluations; at 1 d/s ${(played / 120).toFixed(1)} evaluations ` +
				`and ${(ms / 120).toFixed(2)} ms of window() a frame\n`
		);
		expect.soft(fresh, 'I7: evaluations of a fresh window').toBeLessThanOrEqual(4096);
		expect
			.soft(played / 120, 'I7: evaluations of window() a frame at 1 d/s')
			.toBeLessThanOrEqual(PLAY_EVALS);
	});
});
