/**
 * The placer picks a craft's frame and places its head from the same chunks:
 * those the window keeps and the planner's own far-date loads, never the
 * copies the planner pinned of chunks the window had. Else a date the planner
 * asked about, the clock moved away and back while the window loads the chunk
 * again, finds a record to pick the frame by and none to place by, and calls
 * the craft out of range (the camera pans off it). The planner itself still
 * reads what it pinned.
 *
 * The data: the layer-1 ellipse world, focused; the clock 200 d away past the
 * grace, then back with the chunks of the date kept in flight.
 *
 * Invariant: while the clock's chunk is in flight the craft is `loading`,
 * whatever the planner asked before; the planner's read of the date answers.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { FIXED, GM, scenarios } from '../scenarios';
import { openTrailWorld } from '../probe-trail-harness';
import { updatePositions } from '#lib/scene/position/update-positions.ts';
import type { OutOfRangeNotifier } from '#lib/scene/out-of-range-notice.ts';
import { advanceFrameTime, holdFrameTime } from '#lib/scene/animation/frame-time.ts';
import type { TrailWorld } from '../world';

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

function pass(world: TrailWorld, jd: number) {
	world.jd = jd;
	world.frameNo++;
	return updatePositions({
		jd,
		ctx: world.ctx,
		bodyObjects: world.bodyObjects,
		focus: world.focus,
		focusedBody: world.bodies.get(s.probeId),
		placer: world.placer,
		trailView: world.trailView(jd, world.focus.focusTruePos),
		frame: world.frameNo,
		outOfRange: { update: () => {} } as unknown as OutOfRangeNotifier
	});
}

async function comeBack(planner: boolean) {
	const jd = s.jds[0];
	const world = await openTrailWorld(s.data, FIXED, s.camera, jd, {
		activeSystemId: s.activeSystemId,
		focusedId: s.probeId
	});
	await world.settledFrame(jd);
	const zones = [...s.data.params.keys()];
	// The planner asks about the date on show: the window has its chunks.
	if (planner) await world.store.warmAt(jd);
	// The clock goes far away (the window drops the chunks), then is moved
	// back; the window's loads are in flight.
	const away = jd + 200;
	// The visibility pass hides the trail of a craft with no place; its hold
	// goes with the grace.
	for (let k = 0; k < 4; k++) {
		await world.frame(away);
		world.bodyObjects.get(s.probeId)!.trail!.visible = world.placed(s.probeId) !== null;
		advanceFrameTime(3000);
	}
	const gone = zones.map((z) => `${z.slice(7)}[${world.store.residentIndices(z)}]`).join(' ');
	const idx = new Map<string, number>();
	for (const z of zones) {
		const p = s.data.params.get(z)!;
		const i = Math.floor((jd - p.start_jd) / p.chunk_days);
		idx.set(z, i);
		for (const d of [-1, 0, 1]) world.store.hold(z, i + d);
	}
	const body = world.bodies.get(s.probeId)!;
	world.bodyObjects.get(s.probeId)!.trail!.visible = true;
	const first = pass(world, jd);
	const why = body.unplaced;
	const plannerSees = world.store.probeForPlanner(s.probeId, jd) !== null;
	const pending = world.store.loadsPending();
	const awaited = world.store.awaitedAt(jd);
	for (const z of zones) for (const d of [-1, 0, 1]) world.store.release(z, idx.get(z)! + d);
	await world.settle();
	const then = pass(world, jd);
	return {
		gone,
		first,
		why,
		plannerSees,
		pending,
		awaited,
		then,
		placed: body.position !== null
	};
}

describe('a date the planner pinned, the clock moved back onto it', () => {
	it('is loading, as without the planner', async () => {
		const plain = await comeBack(false);
		const pinned = await comeBack(true);
		for (const [name, r] of [
			['no planner', plain],
			['planner asked', pinned]
		] as const) {
			process.stdout.write(
				`[pinned-placer] ${name}: window away ${r.gone}; frame on the date with its chunk in flight: unplaced '${r.why}', focusLoading ${r.first.focusLoading}, focusUnplaced ${r.first.focusUnplaced}, planner reads it ${r.plannerSees}, anchor ${r.first.anchorId}, loadsPending ${r.pending}, awaitedAt ${r.awaited}; once landed: placed ${r.placed}, focusUnplaced ${r.then.focusUnplaced}\n`
			);
		}
		expect.soft(plain.why, 'no planner').toBe('loading');
		expect
			.soft(pinned.why, 'planner asked: the craft while its chunk is in flight')
			.toBe('loading');
		expect.soft(pinned.plannerSees, 'planner asked: its read of the date').toBe(true);
		expect(pinned.first.focusUnplaced, 'planner asked: focus reported as out of range').toBe(false);
	});
});
