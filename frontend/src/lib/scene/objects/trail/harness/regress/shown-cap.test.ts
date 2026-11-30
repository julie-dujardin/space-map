/**
 * Per zone at most `MAX_HELD_PER_ZONE` held chunks of all owners stay past
 * the clock's window. A hidden trail keeps its hold for `HOLD_GRACE_MS`, so
 * a refetch does not shrink it when it shows again after a frame or two; but
 * after the clock moves, that hold may lie nearer the clock than what a shown
 * trail reads. The shown trails come first under the cap: they draw what a
 * load at that date draws, and a frame that waits for its data waits for
 * their chunks. A hidden owner's chunks fill what is left.
 *
 * The data: one zone of 50 chunks, the clock on chunk 20, a shown owner
 * holding 10–17 (eight chunks, three to ten behind the clock), a hidden one
 * holding 22–27 (two to seven ahead); and on the exported data
 * (`SPACE_MAP_PROBE_DATA`) Euclid, JWST and SOHO after a cut from 2023-12-22
 * back to 2023-05-21, before Euclid's launch, where Euclid's trail is hidden
 * (`visibility/update.ts`: a body that is not drawn shows no trail).
 *
 * Invariant: the shown owner's chunks are all held and in; on the data, the
 * recorded frame (nothing pending) draws the trail a load draws (I6).
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';
import { ChunkWindow } from '#lib/fetch/position/chunk-window.ts';
import { advanceFrameTime, holdFrameTime } from '#lib/scene/animation/frame-time.ts';
import { probeLoadsPending } from '#lib/scene/position/update-positions.ts';
import { HOLD_GRACE_MS } from '#lib/fetch/position/probes/trail.ts';
import { openTrailWorld, readProbeTrail } from '../probe-trail-harness';
import { sameTrail } from '../oracle';
import { DIR, FAR, fixedBodies, init, names, sourceFor } from '../data-kit';
import type { FixedBody, TrailWorld } from '../world';
import { drawnDays } from '../history-kit';

const gm = vi.hoisted(() => new Map<number, number>());
vi.mock('#lib/fetch/systems-global.ts', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/fetch/systems-global.ts')>()),
	getGmKm3s2: (id: number) => gm.get(id)
}));

holdFrameTime();

interface Params {
	chunks: number;
	chunk_days: number;
	start_jd: number;
}

const ZONE = 'probes/test';
const START_JD = 2450000;
const at = (idx: number) => START_JD + 10 * idx + 5;
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

class Window extends ChunkWindow<{ idx: number }, Params> {
	protected isLoadable(): boolean {
		return true;
	}

	protected fetchChunk(_zone: string, _params: Params, idx: number): Promise<{ idx: number }> {
		return Promise.resolve({ idx });
	}

	resident(idx: number): boolean {
		return this.isResident(ZONE, idx);
	}
}

describe('a hidden owner holds chunks nearer the clock than a shown one', () => {
	it('keeps the shown owner’s chunks under the cap', async () => {
		const win = new Window(new Map([[ZONE, { chunks: 50, chunk_days: 10, start_jd: START_JD }]]));
		await win.load(at(30));
		// The hidden trail's hold, taken while it was shown at the old date.
		win.holdChunks('hidden', new Map([[ZONE, [22, 27]]]));
		win.setHoldShown('hidden', false);
		// The cut back: the clock on 20, a shown trail reading 10–17.
		await win.load(at(20));
		win.holdChunks('shown', new Map([[ZONE, [10, 17]]]));
		const shown = (owner: string) => owner === 'shown';
		for (let k = 0; k < 5; k++) {
			win.ensure(at(20));
			await flush();
		}
		const missing = [10, 11, 12, 13, 14, 15, 16, 17].filter((i) => !win.resident(i));
		const hiddenIn = [22, 23, 24, 25, 26, 27].filter((i) => win.resident(i));
		process.stdout.write(
			`[shown-cap] shown owner's chunks missing: [${missing}]; hidden owner's resident: [${hiddenIn}]; pending ${win.loadsPending(shown)}\n`
		);
		expect(missing, 'the shown owner’s chunks are in').toEqual([]);
		expect(win.loadsPending(shown), 'nothing pending').toBe(false);
	});
});

const EM = 'probes/earth-moon';
const A = 2460300.5;
const B = 2460085.5;

const idOf = (name: string): string => {
	for (const [id, n] of names) if (n.name.includes(name) && id.startsWith('probe-')) return id;
	throw new Error(`no probe named ${name}`);
};

/** The recorder's loop: frames at one instant until two checks in a row
 *  find nothing pending. */
async function settle(world: TrailWorld, jd: number, most: number): Promise<number> {
	let quiet = 0;
	for (let frames = 1; frames <= most; frames++) {
		advanceFrameTime(16);
		await world.frame(jd);
		quiet = probeLoadsPending(world.store, world.bodyObjects).length > 0 ? 0 : quiet + 1;
		if (quiet === 2) return frames;
	}
	return NaN;
}

describe.skipIf(!DIR)('a cut back in time with a trail that hides there', () => {
	let fixed: FixedBody[];
	beforeAll(() => {
		init(gm);
		fixed = fixedBodies();
	}, 300_000);

	it('draws the shown trails as a load does', { timeout: 300_000 }, async () => {
		const EUCLID = idOf('Euclid');
		const others = [idOf('James Webb'), idOf('Heliospheric Observatory')];
		const src = sourceFor(new Set([EUCLID, ...others]));
		const open = (jd: number) =>
			openTrailWorld(src, fixed, FAR, jd, { activeSystemId: 'naif-3', focusedId: others[0] });

		const fresh = await open(B);
		for (let k = 0; k < 4; k++) await fresh.settledFrame(B);
		const want = others.map((id) => readProbeTrail(fresh, id)!);

		const world = await open(A);
		for (let k = 0; k < 4; k++) {
			advanceFrameTime(16);
			await world.settledFrame(A);
		}
		world.setTrailVisible(EUCLID, false);
		const frames = await settle(world, B, 60);
		const shot = others.map((id) => readProbeTrail(world, id)!);
		const res = world.store.residentIndices(EM);
		advanceFrameTime(HOLD_GRACE_MS);
		await settle(world, B, 60);
		const end = others.map((id) => readProbeTrail(world, id)!);
		process.stdout.write(
			`[shown-cap data] cut to ${B}: ready after ${frames} frames, resident [${res}], a load [${fresh.store.residentIndices(EM)}]\n` +
				others
					.map(
						(id, k) =>
							`[shown-cap data]   ${names.get(id)!.name}: recorded ${drawnDays(shot[k]).toFixed(1)} d, after the grace ${drawnDays(end[k]).toFixed(1)} d, a load ${drawnDays(want[k]).toFixed(1)} d\n`
					)
					.join('')
		);
		expect(frames, 'the recorder leaves its wait').not.toBeNaN();
		for (let k = 0; k < others.length; k++) {
			const name = names.get(others[k])!.name;
			expect.soft(sameTrail(shot[k], want[k]), `${name}: I6, recorded frame`).toBe(true);
			expect.soft(sameTrail(end[k], want[k]), `${name}: I6, after the grace`).toBe(true);
		}
	});
});
