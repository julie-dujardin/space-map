/**
 * A window over the sample budget holds like any other. A tolerance finer
 * than the one it was drawn at still overflows while its samples stay in the
 * window, so the window is rebuilt only when its own leaves change, and at
 * its own tolerance. The data: a craft bobbing in and out along a slowly
 * turning line at Mars, which sweeps no turn (a chunk of span) and needs many
 * samples. Clementine's phasing loops need the data.
 *
 * Invariants I6 (a held window is what a fresh one draws) and I7 (bounded CPU
 * per frame).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import { FIXED, GM, START, ZONES, kmScene } from '../scenarios';
import { buildChunks, chebyshevSub, tdbJdToEt, type Vec3 } from '../synthetic';
import { DIR, fixedBodies, init, openFor } from '../data-kit';
import { ProbeTrail, type TrailRequest } from '#lib/fetch/position/probes/trail.ts';
import type { ProbeLineState } from '#lib/scene/objects/trail/probe-line.ts';
import type { Camera, FixedBody, TrailWorld } from '../world';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const PROBE = 'probe-1001';
const T_REF = tdbJdToEt(START + 60);

/** In and out by 5,000 km every 2 hours along a line that turns once in
 *  90 days, 20,000 km from Mars. */
function bob(et: number): Vec3 {
	const t = et - T_REF;
	const phi = (2 * Math.PI * t) / (90 * 86400);
	const r = 20000 + 5000 * Math.sin((2 * Math.PI * t) / 7200);
	return [r * Math.cos(phi), r * Math.sin(phi), 0];
}

/** Play `frames` frames of `per` days from where `world` is and time the
 *  trail's `window()`: per frame, per rebuild, and for a fresh build of the
 *  last request (median of 5). */
async function play(world: TrailWorld, id: string, per: number, frames: number) {
	const line = world.bodyObjects.get(id)!.trail!;
	const st = line.userData.probeLine as ProbeLineState;
	const pt = world.bodyObjects.get(id)!.body.probeTrail!;
	const inner = pt.window.bind(pt);
	let ms = 0;
	let asked: TrailRequest | null = null;
	pt.window = (req) => {
		asked = req;
		const a = performance.now();
		const w = inner(req);
		ms += performance.now() - a;
		return w;
	};
	let jd = world.jd;
	let rebuilds = 0;
	let differ = 0;
	let last = st.window;
	for (let k = 0; k < frames; k++) {
		jd += per;
		await world.frame(jd);
		if (st.window !== last) rebuilds++;
		last = st.window;
		if (k % 10 === 0 && !sameTrail(readProbeTrail(world, id)!, redrawUngated(world, id)!)) differ++;
	}
	pt.window = inner;
	// A new trail over the same store builds from the finest tolerance.
	const fresh: number[] = [];
	for (let i = 0; i < 5; i++) {
		const a = performance.now();
		new ProbeTrail(id, world.store).window(asked!);
		fresh.push(performance.now() - a);
	}
	fresh.sort((x, y) => x - y);
	return {
		ms: ms / frames,
		perRebuild: ms / Math.max(1, rebuilds),
		fresh: fresh[2],
		rebuilds,
		differ
	};
}

describe('a capped window under play', () => {
	beforeAll(() => {
		for (const [k, v] of GM) gm.set(k, v);
	});

	it.each([
		['1 min/s', 1 / 86400],
		['1 h/s', 1 / 1440]
	])('is rebuilt only when its leaves change (%s)', { timeout: 300_000 }, async (label, per) => {
		const data = buildChunks(
			[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
			[
				{
					zone: ZONES.mars.name,
					id: PROBE,
					fromJd: START + 60,
					toJd: START + 120,
					sub: (s, e) => chebyshevSub(bob, s, e, 96, false)
				}
			]
		);
		const camera: Camera = {
			around: 'naif-499',
			eye: kmScene([0, -20000, 80000]),
			target: [0, 0, 0],
			fovDeg: 50,
			heightPx: 1080
		};
		const jd0 = START + 100.3;
		const world = await openTrailWorld(data, FIXED, camera, jd0, {
			activeSystemId: 'naif-4',
			focusedId: PROBE
		});
		await world.settledFrame(jd0);
		const first = readProbeTrail(world, PROBE)!;
		const r = await play(world, PROBE, per, 120);
		process.stdout.write(
			`[capped-play ${label}] scale ${first.scale}/${first.viewScale}, ${first.verts.length} verts, ` +
				`${(jd0 - first.verts[first.verts.length - 1].jd).toFixed(1)} d; window() ${r.ms.toFixed(2)} ms/frame, ` +
				`${r.perRebuild.toFixed(1)} ms/rebuild against ${r.fresh.toFixed(1)} fresh, ` +
				`${r.rebuilds} rebuilds in 120 frames, ${r.differ} of 12 checks differ from a fresh window\n`
		);
		expect(first.scale, 'over the budget at the base tolerance').toBeGreaterThan(1);
		expect.soft(r.differ, 'I6: frames differing from a fresh window').toBe(0);
		expect.soft(r.rebuilds, 'rebuilds in 120 frames').toBeLessThan(60);
		// A rebuild at its own step costs a tenth of one from the finest. A
		// ratio, since a shared CI runner is several times slower.
		expect.soft(r.perRebuild / r.fresh, 'a rebuild as a share of a fresh build').toBeLessThan(0.3);
	});
});

const CLEMENTINE = 'probe-73691136';

describe.skipIf(!DIR)('real data: Clementine, 1994-01-30', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set([CLEMENTINE]));
		fixed = fixedBodies();
	}, 300_000);

	it.each([
		['1 h/s', 1 / 1440],
		['1 d/s', 1 / 60]
	])('window() stays within a frame budget at %s', { timeout: 300_000 }, async (label, per) => {
		const { world } = await openFor(fixed, CLEMENTINE, 2449382.499, 'naif-3');
		const r = await play(world, CLEMENTINE, per, 120);
		process.stdout.write(
			`[capped-play Clementine ${label}] window() ${r.ms.toFixed(2)} ms/frame, ${r.rebuilds} rebuilds, ${readProbeTrail(world, CLEMENTINE)!.verts.length} verts\n`
		);
		expect.soft(r.differ, 'I6: frames differing from a fresh window').toBe(0);
		// One revolution, ~1,000 vertices, rebuilt as the head moves: under a
		// millisecond on an idle machine (27 ms when capped from the finest).
		expect.soft(r.ms, 'ms of window() per frame').toBeLessThan(2);
	});
});
