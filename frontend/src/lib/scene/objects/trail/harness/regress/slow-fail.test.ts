/**
 * A chunk that fails three times in a row is given up on, however long each
 * try takes to fail: a failure is not forgotten while a try of its chunk is
 * in flight, so a try slower than the forget delay does not start the count
 * again, and a recorded frame stops waiting for it.
 *
 * The data: one zone, the clock on chunk 5, chunk 6 (a neighbour, wanted all
 * along) failing 20 s and 70 s after each try starts.
 *
 * Invariant: given up on (listed by `givenUp`, `loadsPending` false) after
 * three failures.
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
	for (let k = 0; k < 8; k++) await Promise.resolve();
};

class Window extends ChunkWindow<{ idx: number }, Params> {
	readonly tries: number[] = [];
	failAfterMs = 0;

	protected isLoadable(): boolean {
		return true;
	}

	protected fetchChunk(_zone: string, _params: Params, idx: number): Promise<{ idx: number }> {
		if (idx !== 6) return Promise.resolve({ idx });
		this.tries.push(Date.now());
		return new Promise((_, reject) =>
			setTimeout(() => reject(new StatusError(503, 'Unavailable')), this.failAfterMs)
		);
	}
}

describe('a chunk whose tries fail slowly', () => {
	let warn: ReturnType<typeof vi.spyOn>;
	beforeAll(() => {
		vi.useFakeTimers();
		warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
	});
	afterAll(() => {
		vi.useRealTimers();
		warn.mockRestore();
	});

	for (const seconds of [20, 70]) {
		it(`is given up on after three failures (${seconds} s a try)`, async () => {
			const win = new Window(new Map([[ZONE, { chunks: 30, chunk_days: 10, start_jd: START_JD }]]));
			win.failAfterMs = seconds * 1000;
			const t0 = Date.now();
			let gaveUpAt = NaN;
			let pendingFrames = 0;
			// A frame every 100 ms for 20 minutes, the clock standing on chunk 5.
			for (let k = 0; k < 12_000; k++) {
				win.ensure(at(5));
				await flush();
				if (win.loadsPending()) pendingFrames++;
				if (Number.isNaN(gaveUpAt) && win.givenUp().includes(`${ZONE}:6`)) {
					gaveUpAt = (Date.now() - t0) / 1000;
				}
				vi.advanceTimersByTime(100);
			}
			const tries = win.tries.map((t) => ((t - t0) / 1000).toFixed(0));
			process.stdout.write(
				`[slow-fail] ${seconds} s a try: ${tries.length} tries in 20 min at [${tries.slice(0, 10)}${tries.length > 10 ? ', …' : ''}] s; given up on at ${gaveUpAt.toFixed(0)} s; loadsPending on ${pendingFrames} of 12000 frames, at the end ${win.loadsPending()}\n`
			);
			expect.soft(gaveUpAt, 'given up on').not.toBeNaN();
			expect(win.loadsPending(), 'still waited for after 20 minutes').toBe(false);
		});
	}
});
