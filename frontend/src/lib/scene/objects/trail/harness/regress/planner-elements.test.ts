/**
 * The trip planner re-derives a probe end's elements at a trip date from the
 * chunks it reads (`TravelDrawer.refineBody`): the window's, its own far-date
 * loads and the copies it pinned of chunks the window had. The placer and
 * the trails read no pinned copy, so the planner asks for its own read
 * (`rederiveElements(jd, true)`); else a date whose chunk is only pinned
 * finds the fit `probeForPlanner` found and then no elements.
 *
 * The data: the layer-1 ellipse world; the planner warms the date on show,
 * then the clock goes 200 d away past the trail's grace, so the window lets
 * the date's chunks go and only the planner's copies hold them.
 *
 * Invariant: where `probeForPlanner` answers, the planner's re-derive gives
 * the elements the window's chunks gave.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, scenarios } from '../scenarios';
import { openTrailWorld } from '../probe-trail-harness';
import { advanceFrameTime, holdFrameTime } from '#lib/scene/animation/frame-time.ts';
import type { OrbitalElements } from '#lib/types/objects.ts';

holdFrameTime();

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

beforeAll(() => {
	for (const [k, v] of GM) gm.set(k, v);
});

const s = scenarios().find((x) => x.name === 'ellipse')!;

type Rederive = (jd: number, planner?: boolean) => OrbitalElements | null;

describe('the planner re-derives a probe end at a pinned date', () => {
	it('gets the elements its read of the date finds', async () => {
		const jd = s.jds[0];
		const world = await openTrailWorld(s.data, FIXED, s.camera, jd, {
			activeSystemId: s.activeSystemId,
			focusedId: s.probeId
		});
		await world.settledFrame(jd);
		const body = world.bodies.get(s.probeId)!;
		const rederive = body.rederiveElements as Rederive;
		const resident = rederive(jd);
		await world.store.warmAt(jd);
		for (let k = 0; k < 4; k++) {
			await world.frame(jd + 200);
			world.bodyObjects.get(s.probeId)!.trail!.visible = world.placed(s.probeId) !== null;
			advanceFrameTime(3000);
		}
		const windowHas = world.store.probeWithCenter(s.probeId, jd) !== null;
		const plannerHas = world.store.probeForPlanner(s.probeId, jd) !== null;
		const pinned = rederive(jd, true);
		process.stdout.write(
			`[planner-elements] resident elements: a ${resident?.a.toExponential(6)} AU, e ${resident?.e.toFixed(5)}; 200 d away: window reads the date ${windowHas}, planner ${plannerHas}; planner's re-derive: ${pinned ? `a ${pinned.a.toExponential(6)} AU, e ${pinned.e.toFixed(5)}` : 'null'}\n`
		);
		expect(resident, 'elements while the window has the chunk').not.toBeNull();
		expect.soft(windowHas, 'the window let the chunk go').toBe(false);
		expect.soft(plannerHas, 'the planner reads its copy').toBe(true);
		expect(pinned, "the planner's re-derive").toEqual(resident);
	});
});
