/**
 * A Lagrange trail is drawn co-rotating with the Sun–Earth line, where a
 * straight inertial leg bends by the frame's turn (Coriolis 2Ωv, centrifugal
 * Ω²r). Its samples are placed by the chord error of the curve as drawn: the
 * coefficient and Kepler-grid bounds add that bend for the frame's largest
 * turn rate, so a craft that crosses the L1/L2 envelope fast (a flyby or a
 * departure leg) is drawn within the camera's tolerance.
 *
 * On the exported probe data (`SPACE_MAP_PROBE_DATA`; skipped without it).
 * Invariant I2, by the oracle and as seen from a camera near the craft.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { checkChords, describe as say, projector, sceneToKm, truthInFrame, worst } from '../oracle';
import { readProbeTrail } from '../probe-trail-harness';
import type { Camera, FixedBody } from '../world';
import { DIR, fixedBodies, init, openFor } from '../data-kit';
import { saySeen, seenChords, worstSeen } from '../seen-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

const note = (s: string) => process.stdout.write(`[lagrange-chord] ${s}\n`);

/** [name, id, UTC JD, camera distance from the craft as a share of its
 *  distance from Earth]. */
const CASES = [
	['Europa Clipper, Earth flyby 2026-12-03', 'probe-119541760', 2461377.55716, 1 / 3],
	['Juno, Earth flyby 2013-10-09', 'probe-107159552', 2456573.12073, 1 / 3],
	['Cassini, Earth flyby 1999-08-18', 'probe-88592384', 2451410.23256, 1 / 100],
	['Galileo, Earth flyby 1990-12-08', 'probe-76308480', 2448233.06301, 1 / 3],
	['OSIRIS-REx, return 2025-09', 'probe-107429888', 2460945.20001, 1 / 100],
	['Venera 2, departure 1965-11', 'probe-31391744', 2439080.643, 1 / 100]
] as const;

describe.skipIf(!DIR)('real data: a Lagrange trail is sampled for the frame it is drawn in', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm, new Set(CASES.map((c) => c[1])));
		fixed = fixedBodies();
	}, 120_000);

	it.each(CASES)(
		'%s: chords stay within a pixel of the drawn path',
		async (name, id, jd, share) => {
			const { world, trail: first } = await openFor(fixed, id, jd, 'naif-3');
			if (!first || first.verts.length < 2) throw new Error('no trail');
			const rel = first.body!;
			const r = Math.hypot(...rel);
			const d = r * share;
			const camera: Camera = {
				around: first.frameKey,
				eye: [rel[0], rel[1] + d * 0.6, rel[2] + d * 0.8],
				target: rel,
				fovDeg: 50,
				heightPx: 1080
			};
			world.camera = camera;
			world.pausedFrame();
			const trail = readProbeTrail(world, id)!;
			// The path as drawn: co-rotating as of the date.
			const truth = truthInFrame(
				world,
				id,
				trail.frameKey,
				trail.share > 0 ? jd : undefined,
				undefined,
				trail.share
			);
			const seen = worstSeen(seenChords(trail, truth, camera));
			const oracle = worst(checkChords(trail, truth, projector(camera)));
			note(
				`${name} ${jd}: frame ${trail.frameKey} lagrange ${trail.lagrange}, craft ${sceneToKm(r).toFixed(0)} km from Earth, camera ${sceneToKm(d).toFixed(0)} km from it, ` +
					`${trail.verts.length} vertices, scale ${trail.scale}/${trail.viewScale}; as seen: ${saySeen(seen)}; oracle I2: ${say(oracle)}`
			);
			expect.soft(trail.lagrange, 'flagged Lagrange').toBe(true);
			expect.soft(trail.viewScale, 'camera tolerance multiple').toBe(1);
			expect.soft(saySeen(seen), 'I2 as seen (angle from the camera, points in view)').toBe('ok');
			expect.soft(say(oracle), 'I2 (oracle)').toBe('ok');
		}
	);
});
