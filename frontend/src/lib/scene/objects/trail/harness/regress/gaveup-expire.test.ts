/**
 * A chunk that failed three times in a row is given up on: a recorded frame
 * does not wait for it (`ChunkWindow.loadsPending`, `RetryBackoff.gaveUp`),
 * or a file that is not there would hold the recording for good. That answer
 * is about the outage it failed in: a failure nothing asks again for a minute
 * past its wait is forgotten, and when a trail comes to hold the chunk again
 * it is waited for like any other. While it is given up on and wanted, a
 * frame lists it (`givenUp`, the recorder's `givenUp`): it is drawn without
 * that chunk, and a later try may still bring it.
 *
 * The data: one zone of 20 chunks, the clock on chunk 12, a trail holding
 * chunks 4 to 8. Chunk 6 drops three times; the trail lets go; the link
 * recovers; ten minutes later the trail holds chunks 4 to 8 again over a
 * slow link.
 *
 * Invariant: `givenUp` names the held chunk while it is given up on, and
 * `loadsPending()` is true while it is in flight after the trail holds it
 * again.
 */

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import type { FetchedProbes } from '#lib/fetch/position/probes/fetch.ts';
import { ProbeStore } from '#lib/fetch/position/probes/store.ts';

const net = vi.hoisted(() => ({
	held: new Map<number, () => void>(),
	slow: new Set<number>(),
	down: new Set<number>(),
	fetched: [] as number[]
}));
vi.mock('#lib/fetch/position/probes/fetch.ts', () => ({
	fetchProbes: (_zone: string, idx: number): Promise<FetchedProbes> => {
		net.fetched.push(idx);
		if (net.down.has(idx)) return Promise.reject(new Error('connection dropped'));
		const chunk = { startJd: 0, endJd: 0, subchunkDays: 1, probes: [], ids: [] };
		if (!net.slow.has(idx)) return Promise.resolve(chunk);
		return new Promise((resolve) => net.held.set(idx, () => resolve(chunk)));
	}
}));

const ZONE = 'probes/test';
const START_JD = 2450000;
const at = (idx: number) => START_JD + 10 * idx + 5;
const flush = async () => {
	for (let k = 0; k < 5; k++) await Promise.resolve();
};

class Store extends ProbeStore {
	resident(idx: number): boolean {
		return this.isResident(ZONE, idx);
	}
}

describe('a chunk given up on in an outage', () => {
	let warn: ReturnType<typeof vi.spyOn>;
	beforeAll(() => {
		vi.useFakeTimers();
		warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
	});
	afterAll(() => {
		vi.useRealTimers();
		warn.mockRestore();
	});

	it('waits for it while it loads', async () => {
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
		const hold = () => store.holdChunks('trail', new Map([[ZONE, [4, 8]]]));
		await store.load(at(12));
		await flush();
		// The outage: chunk 6 drops on every try while the trail holds it.
		net.down.add(6);
		hold();
		const pendingDuring: boolean[] = [];
		const listed: string[] = [];
		for (let k = 0; k < 40; k++) {
			store.ensure(at(12));
			await flush();
			pendingDuring.push(store.loadsPending());
			if (!store.loadsPending()) listed.push(store.givenUp().join());
			vi.advanceTimersByTime(500);
		}
		const tries = net.fetched.filter((i) => i === 6).length;
		const gaveUpAfter = pendingDuring.indexOf(false) * 0.5;
		// The trail lets go; the link recovers; ten minutes pass.
		store.releaseChunks('trail');
		await flush();
		net.down.clear();
		for (let k = 0; k < 60; k++) {
			vi.advanceTimersByTime(10_000);
			store.ensure(at(12));
			await flush();
		}
		const triesAway = net.fetched.filter((i) => i === 6).length - tries;
		// The trail is shown again, over a slow link.
		net.slow.add(6);
		hold();
		await flush();
		store.ensure(at(12));
		await flush();
		const inFlight = net.held.has(6);
		const pending = store.loadsPending();
		net.held.get(6)?.();
		await flush();
		store.ensure(at(12));
		await flush();
		process.stdout.write(
			`[gaveup-expire] outage: ${tries} tries of chunk 6, not waited for after ${gaveUpAfter} s; let go: ${triesAway} tries in ten minutes; held again on a working link: chunk 6 in flight ${inFlight}, loadsPending ${pending}; listed while given up [${[...new Set(listed)]}]; then resident ${store.resident(6)}, loadsPending ${store.loadsPending()}\n`
		);
		expect.soft(inFlight, 'chunk 6 is on its way').toBe(true);
		expect.soft(store.resident(6), 'chunk 6 lands').toBe(true);
		expect
			.soft(listed.length > 0 && listed.every((l) => l === `${ZONE}:6`), 'listed as given up')
			.toBe(true);
		expect(pending, 'a frame waits for the held chunk in flight').toBe(true);
	});
});
