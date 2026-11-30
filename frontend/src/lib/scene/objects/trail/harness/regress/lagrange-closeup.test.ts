/**
 * A camera close to the head of a halo trail, where the loop of one period
 * earlier passes too. The trail is drawn co-rotating with the Sun–Earth line
 * and refined in that frame, so the old loop, near the camera only there, is
 * refined as finely as the new one.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, START, scenarios, utc } from '../scenarios';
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
import { kmToScene } from '#lib/math/units.ts';
import type { Camera } from '../world';
import type { Vec3 } from '../synthetic';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'lagrange')!;
const SEC = 1 / 86400;

describe('a halo trail seen from beside its head', () => {
	it('refines the old loop near the camera too', { timeout: 120_000 }, async () => {
		// A period after the record starts: the loop before it is drawn too.
		const jd = utc(START + 290.3);
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, { focusedId: s.probeId });
		await world.settledFrame(jd);
		const truth = truthInFrame(world, s.probeId, s.frameKey, jd);
		const head = truth(jd)!;
		const eye: Vec3 = [head[0], head[1] + kmToScene(3000), head[2]];
		const camera: Camera = { ...s.camera, around: s.frameKey, eye, target: head };
		world.camera = camera;
		await world.settledFrame(jd + SEC);
		const trail = readProbeTrail(world, s.probeId)!;
		const fresh = redrawUngated(world, s.probeId)!;
		const proj = projector(camera, cameraOffset(world, trail.frameKey));
		const lag = truthInFrame(world, s.probeId, s.frameKey, world.jd);
		const near = checkChords(trail, lag, proj).filter((v) => {
			const a = trail.verts.find((x) => x.jd === v.t0)!;
			return sceneToKm(Math.hypot(a.pos[0] - eye[0], a.pos[1] - eye[1], a.pos[2] - eye[2])) < 2e5;
		});
		const old = near.filter((v) => world.jd - v.t0 > 90);
		process.stdout.write(
			`[lagrange-closeup] ${trail.verts.length} verts; I2 within 200,000 km: ${say(worst(near))} ` +
				`(${near.length}, of which ${old.length} older than 90 d)\n`
		);
		expect.soft(say(worst(near)), 'I2 near the camera').toBe('ok');
		expect.soft(sameTrail(trail, fresh), 'I6 same as fresh').toBe(true);
	});
});
