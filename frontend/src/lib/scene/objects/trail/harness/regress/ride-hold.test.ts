/**
 * A trail holds the chunks its window reads, less the ends known to hold no
 * row of its craft or of the craft carrying it. A ride noted after the trail
 * last asked changes which chunks those are, with no chunk coming or going:
 * the trail's next ask must hold the carrier's chunks.
 *
 * The data: one zone of 20 chunks with rows of the carrier only. The
 * passenger's trail reads chunks 5–6 while the clock is on 5 (none held:
 * no row of its own), then on chunk 12; the ride is noted; the trail asks
 * for the same span again.
 *
 * Invariant: chunks 5 and 6 are held and come in, on a still clock.
 */

import { describe, expect, it, vi } from 'vitest';
import type { FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import { ProbeStore } from '#lib/fetch/position/probes/store.ts';
import { jdToEt } from '#lib/fetch/position/probes/propagate.ts';

const fetched = vi.hoisted(() => [] as number[]);
vi.mock('#lib/fetch/position/probes/fetch.ts', () => ({
	fetchProbes: (_zone: string, idx: number): Promise<FetchedProbes> => {
		fetched.push(idx);
		return Promise.resolve({
			startJd: 0,
			endJd: 0,
			subchunkDays: 1,
			probes: [],
			ids: ['probe-carrier']
		});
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

describe('a ride noted after its trail asked', () => {
	it("holds the carrier's chunks", async () => {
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
		const span = new Map<string, [number, number]>([[ZONE, [jdToEt(at(5)), jdToEt(at(6))]]]);
		await store.load(at(5));
		await flush();
		store.holdTrail('probe-passenger', span);
		await store.load(at(12));
		await flush();
		store.holdTrail('probe-passenger', span);
		expect(store.resident(5), 'not held without the ride').toBe(false);

		store.registerCarried({
			id: 'probe-passenger',
			carriedFrom: { object_id: 'probe-carrier', start_jd: START_JD, end_jd: START_JD + 200 }
		});
		fetched.length = 0;
		for (let k = 0; k < 3; k++) {
			store.holdTrail('probe-passenger', span);
			store.ensure(at(12));
			await flush();
		}
		expect(fetched, 'chunks asked for').toEqual(expect.arrayContaining([5, 6]));
		expect(store.resident(5) && store.resident(6), 'chunks 5 and 6 in').toBe(true);
	});
});
