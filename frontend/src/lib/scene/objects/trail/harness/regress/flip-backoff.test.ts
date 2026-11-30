/**
 * A chunk that fails waits out its backoff before it is asked for again,
 * and after three failures in a row (or one lasting answer) it is given up
 * on, so a recorded frame stops waiting for it. That holds while the chunk
 * flips in and out of what the window wants, as a neighbour of a clock that
 * plays back and forth over a chunk edge does: its failures are kept until
 * nothing has asked for it for a while.
 *
 * The data: one zone of 30 chunks, chunk 14 answering 503 and chunk 15
 * answering 404, the clock alternating between chunks 12 and 13 (so 14 is a
 * neighbour every other frame), then between 13 and 14 (15 likewise), at
 * 100 ms a frame for 40 s.
 *
 * Invariant: no load inside a backoff wait; the 503 chunk is given up on
 * after its third failure; the 404 chunk is listed as given up whenever it
 * is wanted after its first.
 */

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { ChunkWindow } from '#lib/fetch/position/chunk-window.ts';
import { StatusError } from '#lib/fetch/retry-backoff.ts';

interface Params {
	chunks: number;
	chunk_days: number;
	start_jd: number;
}

const ZONE = 'probes/test';
const START_JD = 2450000;
const at = (idx: number) => START_JD + 10 * idx + 5;
const flush = async () => {
	for (let k = 0; k < 5; k++) await Promise.resolve();
};

class Window extends ChunkWindow<{ idx: number }, Params> {
	readonly fetched: [number, number][] = [];

	protected isLoadable(): boolean {
		return true;
	}

	protected fetchChunk(_zone: string, _params: Params, idx: number): Promise<{ idx: number }> {
		this.fetched.push([idx, Date.now()]);
		if (idx === 14) return Promise.reject(new StatusError(503, 'Unavailable'));
		if (idx === 15) return Promise.reject(new StatusError(404, 'Not Found'));
		return Promise.resolve({ idx });
	}
}

describe('a failing chunk that flips in and out of the window', () => {
	let warn: ReturnType<typeof vi.spyOn>;
	beforeAll(() => {
		vi.useFakeTimers();
		warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
	});
	afterAll(() => {
		vi.useRealTimers();
		warn.mockRestore();
	});

	for (const [chunk, a, b] of [
		[14, 12, 13],
		[15, 13, 14]
	]) {
		it(`chunk ${chunk}`, async () => {
			const win = new Window(new Map([[ZONE, { chunks: 30, chunk_days: 10, start_jd: START_JD }]]));
			const t0 = Date.now();
			const listed: boolean[] = [];
			for (let k = 0; k < 400; k++) {
				const clock = k % 2 === 0 ? b : a;
				win.ensure(at(clock));
				await flush();
				if (clock === b) listed.push(win.givenUp().includes(`${ZONE}:${chunk}`));
				vi.advanceTimersByTime(100);
			}
			const tries = win.fetched.filter(([i]) => i === chunk).map(([, t]) => (t - t0) / 1000);
			const gaps = tries.slice(1).map((t, i) => t - tries[i]);
			const firstListed = listed.indexOf(true);
			process.stdout.write(
				`[flip-backoff] chunk ${chunk}: ${tries.length} loads in 40 s, at [${tries.slice(0, 8).map((t) => t.toFixed(1))}${tries.length > 8 ? ', …' : ''}] s; listed as given up from wanted frame ${firstListed} of ${listed.length}, ${listed.filter(Boolean).length} frames\n`
			);
			// The shortest wait is 2 s less a quarter.
			expect.soft(Math.min(...gaps), 'loads inside a wait').toBeGreaterThanOrEqual(1.5);
			expect.soft(firstListed, 'given up on').toBeGreaterThanOrEqual(0);
			expect(listed[listed.length - 1], 'still given up on at the end').toBe(true);
		});
	}
});
