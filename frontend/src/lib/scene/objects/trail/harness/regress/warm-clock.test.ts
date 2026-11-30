/**
 * The trip planner warms chunks for dates away from the clock, and shares the
 * load in flight with the clock's window, so one chunk is never fetched
 * twice. When the clock moves onto a chunk the planner is still loading, the
 * window waits on that load, and the chunk must land in the window: the
 * window is what a frame that waits for its data asks about.
 *
 * The data: one zone of 20 chunks, the clock on chunk 2, the planner warming
 * chunk 10 over a slow link, the clock moved to chunk 10 before it lands.
 *
 * Invariant: once the load lands, chunk 10 is resident and `loadsPending`
 * clears on a still clock.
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
		const chunk = { startJd: 0, endJd: 0, subchunkDays: 1, probes: [], ids: [] };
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

describe('the clock moves onto a chunk the planner is loading', () => {
	it('lands it in the window', async () => {
		const store = new Store(
			new Map([
				[
					ZONE,
					{
						chunks: 20,
						chunk_days: 10,
						start_jd: START_JD,
						end_jd: START_JD + 200,
						float64_coeffs: true,
						fit_center_naif_id: 10,
						present: [[0, 19]] as [number, number][]
					}
				]
			])
		);
		await store.load(at(2));
		await flush();
		net.slow.add(10);
		const warm = store.warmAt(at(10));
		store.ensure(at(10));
		expect(net.fetched.filter((i) => i === 10).length, 'one fetch of chunk 10').toBe(1);
		net.held.get(10)!();
		await warm;
		for (let k = 0; k < 5; k++) {
			store.ensure(at(10));
			await flush();
		}
		expect(store.resident(10), 'chunk 10 in the window').toBe(true);
		expect(store.loadsPending(), 'nothing pending on a still clock').toBe(false);
	});
});
