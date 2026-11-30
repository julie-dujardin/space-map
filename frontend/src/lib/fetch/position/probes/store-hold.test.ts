/**
 * What a trail's hold keeps past the clock's window: the chunks over the ET
 * range it reads per zone, less those known to hold no row of the craft,
 * and, where an end moves inwards, the chunk it leaves until the range is a
 * sixteenth of a chunk past it. That chunk lies outside what the trail reads,
 * so no frame waits for it.
 */

import { describe, expect, it, vi } from 'vitest';
import type { FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import { ProbeStore } from '#lib/fetch/position/probes/store.ts';
import { jdToEt } from '#lib/time/jd.ts';

const net = vi.hoisted(() => ({
	held: new Map<number, () => void>(),
	slow: new Set<number>(),
	lacking: new Set<number>(),
	fetched: [] as number[]
}));
vi.mock('#lib/fetch/position/probes/fetch.ts', () => ({
	fetchProbes: (_zone: string, idx: number): Promise<FetchedProbes> => {
		net.fetched.push(idx);
		const has = !net.lacking.has(idx);
		const probe = { id: 'probe-1', subStartEt: [-1e12], subEndEt: [1e12], subChunks: [{}] };
		const chunk = {
			startJd: 0,
			endJd: 0,
			subchunkDays: 1,
			probes: has ? [probe] : [],
			ids: has ? ['probe-1'] : []
		} as unknown as FetchedProbes;
		if (!net.slow.has(idx)) return Promise.resolve(chunk);
		return new Promise((resolve) => net.held.set(idx, () => resolve(chunk)));
	}
}));

const ZONE = 'probes/test';
const START_JD = 2450000;
const CHUNK_DAYS = 10;
/** ET at `x` chunks into the zone. */
const et = (x: number) => jdToEt(START_JD + CHUNK_DAYS * x);
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

class Store extends ProbeStore {
	resident(idx: number): boolean {
		return this.isResident(ZONE, idx);
	}
}

function make(): Store {
	net.slow.clear();
	net.lacking.clear();
	net.held.clear();
	net.fetched.length = 0;
	return new Store(
		new Map([
			[
				ZONE,
				{
					chunks: 60,
					chunk_days: CHUNK_DAYS,
					start_jd: START_JD,
					end_jd: START_JD + 60 * CHUNK_DAYS,
					float64_coeffs: true,
					fit_center_naif_id: 10,
					present: [[0, 59]] as [number, number][]
				}
			]
		])
	);
}

/** The clock on chunk 20, its window in. */
async function atTwenty(): Promise<Store> {
	const store = make();
	await store.load(START_JD + CHUNK_DAYS * 20.5);
	await flush();
	return store;
}

const hold = (store: Store, from: number, to: number) =>
	store.holdTrail('probe-1', new Map([[ZONE, [et(from), et(to)]]]));

describe('ProbeStore.holdTrail', () => {
	it('keeps the chunk an end leaves till the range is a sixteenth of a chunk past it', async () => {
		const store = await atTwenty();
		hold(store, 12.5, 20.5);
		await flush();
		expect(store.resident(12), 'held').toBe(true);
		hold(store, 13.02, 20.5);
		await flush();
		expect(store.resident(12), 'a fiftieth of a chunk past').toBe(true);
		hold(store, 13.1, 20.5);
		await flush();
		expect(store.resident(12), 'a tenth past').toBe(false);
		// Coming back over the edge asks for it again.
		hold(store, 12.98, 20.5);
		await flush();
		expect(store.resident(12)).toBe(true);
		expect(net.fetched.filter((i) => i === 12)).toHaveLength(2);
	});

	it('does not wait for the chunk an end leaves', async () => {
		const store = await atTwenty();
		net.slow.add(12);
		hold(store, 12.5, 20.5);
		await flush();
		expect(store.loadsPending(), 'while chunk 12 is read').toBe(true);
		hold(store, 13.02, 20.5);
		await flush();
		expect(store.loadsPending(), 'once nothing reads it').toBe(false);
		net.held.get(12)!();
		await flush();
		expect(store.resident(12), 'kept when it lands').toBe(true);
	});

	it('leaves out chunks read and found to lack the craft, at an end or inside', async () => {
		const store = await atTwenty();
		for (const i of [11, 14, 15]) net.lacking.add(i);
		hold(store, 11.5, 20.5);
		await flush();
		// Read once; now the store knows.
		hold(store, 11.5, 20.5);
		await flush();
		const kept = [10, 11, 12, 13, 14, 15, 16, 17, 18].filter((i) => store.resident(i));
		expect(kept).toEqual([12, 13, 16, 17, 18]);
		expect(store.loadsPending()).toBe(false);
	});
});
