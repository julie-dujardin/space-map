/**
 * The trip planner's `warmAt(jd)` resolves once the chunks covering `jd` can
 * be read (`TravelDrawer.refineBody` reads `probeForPlanner` right after it),
 * and they stay readable while the planner keeps them, whatever the clock's
 * window and the trails' holds do. It shares a load in flight with the
 * window, and a chunk the window already has: what it waited for is kept,
 * though a trail's hold that asked for it first goes before it lands. The
 * window's chunks are kept apart from the planner's own far dates, whose
 * places they do not take.
 *
 * The data: one zone of 60 chunks, the clock on chunk 12, a trail holding
 * chunks 4 to 10, over a slow link and a fast one; 24 far chunks warmed.
 *
 * Invariant: after `warmAt(jd)` resolves, the chunk of `jd` answers the
 * planner (`probeForPlanner`), and it still does once the trail has let go; warming the
 * window's own chunks drops none of the far ones.
 */

import { describe, expect, it, vi } from 'vitest';
import type { FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import { ProbeStore } from '#lib/fetch/position/probes/store.ts';

const net = vi.hoisted(() => ({
	held: new Map<number, () => void>(),
	slow: new Set<number>(),
	fetched: [] as number[]
}));
vi.mock('#lib/fetch/position/probes/fetch.ts', () => ({
	fetchProbes: (_zone: string, idx: number): Promise<FetchedProbes> => {
		net.fetched.push(idx);
		// One sub-chunk over every date, so a chunk held answers at any.
		const probe = { id: 'probe-1', subStartEt: [-1e12], subEndEt: [1e12], subChunks: [{}] };
		const chunk = {
			startJd: 0,
			endJd: 0,
			subchunkDays: 1,
			probes: [probe],
			ids: ['probe-1']
		} as unknown as FetchedProbes;
		if (!net.slow.has(idx)) return Promise.resolve(chunk);
		return new Promise((resolve) => net.held.set(idx, () => resolve(chunk)));
	}
}));

const ZONE = 'probes/test';
const START_JD = 2450000;
const at = (idx: number) => START_JD + 10 * idx + 5;
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

class Store extends ProbeStore {
	resident(idx: number): boolean {
		return this.isResident(ZONE, idx);
	}
}

const make = () =>
	new Store(
		new Map([
			[
				ZONE,
				{
					chunks: 60,
					chunk_days: 10,
					start_jd: START_JD,
					end_jd: START_JD + 600,
					float64_coeffs: true,
					fit_center_naif_id: 10,
					present: [[0, 59]] as [number, number][]
				}
			]
		])
	);

const answers = (store: Store, idx: number) => store.probeForPlanner('probe-1', at(idx)) !== null;

describe('the planner warms a chunk a trail holds', () => {
	it('has it after a held load in flight lands unwanted', async () => {
		net.fetched.length = 0;
		const store = make();
		await store.load(at(12));
		await flush();
		net.slow.add(6);
		store.holdChunks('trail', new Map([[ZONE, [4, 10]]]));
		await flush();
		// The planner asks while the trail's load of chunk 6 is in flight.
		const warm = store.warmAt(at(6));
		// The trail is hidden past its grace: the hold goes.
		store.releaseChunks('trail');
		net.held.get(6)!();
		await warm;
		await flush();
		const got = answers(store, 6);
		process.stdout.write(
			`[warm-keep in flight] warmAt resolved; chunk 6 answers: ${got}, resident ${store.resident(6)}, fetches of chunk 6: ${net.fetched.filter((i) => i === 6).length}\n`
		);
		expect(got, 'chunk 6 answers after warmAt').toBe(true);
	});

	it('still has it once the trail lets go of a resident chunk', async () => {
		net.fetched.length = 0;
		net.slow.clear();
		const store = make();
		await store.load(at(12));
		await flush();
		store.holdChunks('trail', new Map([[ZONE, [4, 10]]]));
		await flush();
		await store.warmAt(at(6));
		const before = answers(store, 6);
		store.releaseChunks('trail');
		await flush();
		const after = answers(store, 6);
		process.stdout.write(
			`[warm-keep resident] chunk 6 answers after warmAt: ${before}; after the trail lets go: ${after}\n`
		);
		expect.soft(before, 'chunk 6 answers after warmAt').toBe(true);
		expect(after, 'chunk 6 answers after the hold goes').toBe(true);
	});

	it('keeps its far chunks when it warms the window’s', async () => {
		net.slow.clear();
		const store = make();
		await store.load(at(12));
		await flush();
		const far = Array.from({ length: 24 }, (_, i) => 30 + i);
		for (const idx of far) await store.warmAt(at(idx));
		for (const idx of [11, 12, 13]) await store.warmAt(at(idx));
		const lost = far.filter((idx) => !answers(store, idx));
		process.stdout.write(`[warm-keep far] far chunks lost after warming the window's: [${lost}]\n`);
		expect(lost).toEqual([]);
	});
});
