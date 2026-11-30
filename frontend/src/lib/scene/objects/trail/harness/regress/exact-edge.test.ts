/**
 * A frame exactly on a sub-chunk edge where the data jumps (2.5 rad of
 * phase). The bound on a sub-chunk's end is exclusive, so the head reads the
 * new fit and the trail behind it the old one, and no segment joins them.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { jdToEt } from '#lib/time/jd.ts';
import { FIXED, GM, START, scenarios, utc } from '../scenarios';
import { openTrailWorld, readProbeTrail, redrawUngated } from '../probe-trail-harness';
import {
	cameraOffset,
	checkChords,
	checkCrossings,
	describe as say,
	projector,
	sameTrail,
	spheresAround,
	truthInFrame,
	worst
} from '../oracle';
import { tdbJdToEt } from '../synthetic';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const SEC = 1 / 86400;

describe('a frame exactly on a sub-chunk edge with a data jump', () => {
	it.each([
		['after playing up to it', true],
		['on a fresh load (control)', false]
	] as const)('draws no segment across the jump, %s', async (_n, played) => {
		const s = scenarios().find((x) => x.name === 'jump')!;
		const edge = START + 101;
		const jd = utc(edge);
		expect(jdToEt(jd), 'the frame date is the edge itself').toBe(tdbJdToEt(edge));
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd - 3 * SEC, {
			activeSystemId: s.activeSystemId,
			focusedId: s.probeId
		});
		if (played) for (let k = 3; k >= 1; k--) await world.frame(jd - k * SEC);
		await world.frame(jd);
		const trail = readProbeTrail(world, s.probeId)!;
		const fresh = redrawUngated(world, s.probeId)!;
		const truth = truthInFrame(world, s.probeId, trail.frameKey);
		const proj = projector(s.camera, cameraOffset(world, trail.frameKey));
		const chord = worst(checkChords(trail, truth, proj));
		const cross = worst(checkCrossings(trail, truth, spheresAround(world, trail.frameKey)));
		process.stdout.write(
			`[exact-edge ${played ? 'played' : 'fresh'}] breaks held [${trail.breaks}] fresh [${fresh.breaks}], ` +
				`verts ${trail.verts.length}/${fresh.verts.length}; I2 ${say(chord)}; I3 ${say(cross)}\n`
		);
		expect.soft(say(chord), 'I2').toBe('ok');
		expect.soft(say(cross), 'I3').toBe('ok');
		expect.soft(sameTrail(trail, fresh), 'I6 same as a rewrite from nothing').toBe(true);
	});
});
