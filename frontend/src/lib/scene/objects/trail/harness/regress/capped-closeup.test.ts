/**
 * Windows over the sample budget coarsen the base tolerance first and the
 * camera's only after the coarsest base, so where the budget goes on a month
 * of bobbing far from the camera, the segments near the camera stay as fine
 * as the camera asks. Where a finer tolerance starts to fit as the clock
 * plays, the held window is what a fresh one draws, since it holds only
 * inside the bounds of every finer step that overflowed.
 */

import { describe, expect, it, vi } from 'vitest';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	describe as say,
	projector,
	sameTrail,
	sceneToKm,
	truthInFrame,
	worst
} from '../oracle';
import { FIXED, GM, START, ZONES, kmScene } from '../scenarios';
import { buildChunks, chebyshevSub, tdbJdToEt, type Vec3 } from '../synthetic';
import type { Camera } from '../world';
import { MAX_TRAIL_SAMPLES } from '#lib/fetch/position/probes/trail.ts';

vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => GM.get(id)
}));

const PROBE = 'probe-1001';
const T_REF = tdbJdToEt(START + 70);
const SEC = 1 / 86400;

/** In and out by 5,000 km every `periodS` along a line that turns once in
 *  90 days, 20,000 km from Mars, growing `grow` times in ten days. It sweeps
 *  no turn, so its trail is a chunk of bobbing: over the budget. */
function bob(grow: number, periodS: number): (et: number) => Vec3 {
	return (et) => {
		const t = et - T_REF;
		const phi = (2 * Math.PI * t) / (90 * 86400);
		const r = 20000 * grow ** (t / (10 * 86400)) + 5000 * Math.sin((2 * Math.PI * t) / periodS);
		return [r * Math.cos(phi), r * Math.sin(phi), 0];
	};
}

/** Where the last day's loops circle, a million km out. */
const FAR: Vec3 = [1e6, 0, 0];

/** A 2-hour loop 5,000 km about {@link FAR}. */
function farLoop(et: number): Vec3 {
	const th = (2 * Math.PI * (et - T_REF)) / 7200;
	return [FAR[0] + 5000 * Math.cos(th), FAR[1] + 5000 * Math.sin(th), FAR[2]];
}

/** {@link bob} up to `toJd`; from `farFrom` on, sub-chunks loop about
 *  {@link FAR} instead. */
function dataFor(grow: number, periodS: number, toJd: number, farFrom = Infinity) {
	const farEt = tdbJdToEt(farFrom);
	return buildChunks(
		[ZONES.earthMoon, ZONES.inter, ZONES.jupiter, ZONES.mars],
		[
			{
				zone: ZONES.mars.name,
				id: PROBE,
				fromJd: START + 70,
				toJd,
				sub: (s, e) => chebyshevSub(s >= farEt - 1 ? farLoop : bob(grow, periodS), s, e, 96, false)
			}
		]
	);
}

describe('a capped window with the camera at its head', () => {
	it('keeps the camera tolerance near the camera', { timeout: 300_000 }, async () => {
		// A month of bobbing at Mars spends the budget; the camera is 150 km
		// from the head, on the last day's loops a million km out.
		const jd = START + 105.8;
		const data = dataFor(1, 7200, START + 106, START + 105);
		const head = farLoop(tdbJdToEt(jd));
		const eye: Vec3 = [head[0], head[1], head[2] + 150];
		const camera: Camera = {
			around: 'naif-499',
			eye: kmScene(eye),
			target: kmScene(head),
			fovDeg: 50,
			heightPx: 1080
		};
		const world = await openTrailWorld(data, FIXED, camera, jd, {
			activeSystemId: 'naif-4',
			focusedId: PROBE
		});
		await world.settledFrame(jd);
		const trail = readProbeTrail(world, PROBE)!;
		const truth = truthInFrame(world, PROBE, trail.frameKey);
		const proj = projector(camera, cameraOffset(world, trail.frameKey));
		const camScene = kmScene(eye);
		// Segments within 2,000 km of the camera, held to 1 px unscaled.
		const near = checkChords({ ...trail, viewScale: 1 }, truth, proj).filter((v) => {
			const a = trail.verts.find((x) => x.jd === v.t0)!;
			const d = Math.hypot(a.pos[0] - camScene[0], a.pos[1] - camScene[1], a.pos[2] - camScene[2]);
			return sceneToKm(d) < 2000;
		});
		const days = jd - trail.verts[trail.verts.length - 1].jd;
		process.stdout.write(
			`[capped-closeup] ${trail.verts.length} verts, scale ${trail.scale}, view ${trail.viewScale}, ` +
				`${days.toFixed(2)} d; I2 near the camera ${say(worst(near))} (${near.length})\n`
		);
		expect(trail.scale, 'window over the budget at the base tolerance').toBeGreaterThan(1);
		expect(trail.verts.length).toBeLessThan(MAX_TRAIL_SAMPLES);
		expect.soft(days, 'days drawn').toBeGreaterThan(29);
		expect.soft(say(worst(near)), 'I2 near the camera at 1 px').toBe('ok');
	});

	it(
		'draws the fresh window where the budget lets a finer one fit',
		{ timeout: 600_000 },
		async () => {
			const data = dataFor(4, 3600, START + 130);
			const camera: Camera = {
				around: 'naif-499',
				eye: kmScene([0, -20000, 60000]),
				target: [0, 0, 0],
				fovDeg: 50,
				heightPx: 1080
			};
			const open = async (jd: number) => {
				const world = await openTrailWorld(data, FIXED, camera, jd, {
					activeSystemId: 'naif-4',
					focusedId: PROBE
				});
				await world.settledFrame(jd);
				return world;
			};
			// Newer bobbing is farther out and takes fewer samples: somewhere a
			// finer tolerance starts to fit. Find that date to the second.
			const scan = await open(START + 105);
			const scaleAt = async (jd: number) => {
				await scan.settledFrame(jd);
				return redrawUngated(scan, PROBE)!.scale;
			};
			let lo = START + 105;
			let hi = START + 129.5;
			const coarse = await scaleAt(lo);
			expect(await scaleAt(hi), 'a finer tolerance fits later').toBeLessThan(coarse);
			while (hi - lo > SEC) {
				const mid = (lo + hi) / 2;
				if ((await scaleAt(mid)) === coarse) lo = mid;
				else hi = mid;
			}
			const world = await open(lo - 120 * SEC);
			let differ = 0;
			const scales = new Set<number>();
			for (let k = -120; k <= 120; k++) {
				await world.frame(lo + k * SEC);
				const trail = readProbeTrail(world, PROBE)!;
				const fresh = redrawUngated(world, PROBE)!;
				scales.add(fresh.scale);
				if (!sameTrail(trail, fresh)) differ++;
			}
			process.stdout.write(
				`[capped-closeup play] flip at jd ${lo.toFixed(6)}, scales [${[...scales]}], differ ${differ}/241\n`
			);
			expect(scales.size, 'the play crosses the flip').toBeGreaterThan(1);
			expect.soft(differ, 'I6 frames differing from fresh').toBe(0);
		}
	);
});
