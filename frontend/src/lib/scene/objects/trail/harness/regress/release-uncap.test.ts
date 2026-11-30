/**
 * Per zone at most `MAX_HELD_PER_ZONE` of all owners' chunks are held, those
 * nearest the clock first. When one owner lets go, a chunk of another that
 * the cap kept out comes in under it: it is held, so a frame that waits for
 * its data waits for it, and it must then be asked for, though the clock
 * stands still and runs no pass.
 *
 * The data: one zone of 50 chunks, the clock on chunk 39, owner B holding
 * 30–37 (the cap's eight), owner A holding 20, outside the cap. B lets go.
 *
 * Invariant: on a still clock, `loadsPending` clears, with chunk 20 in.
 */

import { describe, expect, it } from 'vitest';
import { ChunkWindow } from '#lib/fetch/position/chunk-window.ts';

interface Params {
	chunks: number;
	chunk_days: number;
	start_jd: number;
}

const ZONE = 'probes/test';
const START_JD = 2450000;
const at = (idx: number) => START_JD + 10 * idx + 5;

class Window extends ChunkWindow<{ idx: number }, Params> {
	readonly fetched: number[] = [];

	protected isLoadable(): boolean {
		return true;
	}

	protected fetchChunk(_zone: string, _params: Params, idx: number): Promise<{ idx: number }> {
		this.fetched.push(idx);
		return Promise.resolve({ idx });
	}

	resident(idx: number): boolean {
		return this.isResident(ZONE, idx);
	}
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('an owner lets go of chunks', () => {
	it('loads the chunk of another owner the cap kept out', async () => {
		const win = new Window(new Map([[ZONE, { chunks: 50, chunk_days: 10, start_jd: START_JD }]]));
		await win.load(at(39));
		win.holdChunks('B', new Map([[ZONE, [30, 37]]]));
		win.holdChunks('A', new Map([[ZONE, [20, 20]]]));
		await flush();
		expect(win.loadsPending(), 'B held and in, A capped out').toBe(false);
		expect(win.fetched.includes(20), 'A capped out').toBe(false);

		win.releaseChunks('B');
		// Still frames: the clock's pass is skipped on an unchanged date.
		for (let k = 0; k < 5; k++) {
			win.ensure(at(39));
			await flush();
		}
		expect(win.fetched.includes(20), 'chunk 20 asked for').toBe(true);
		expect(win.resident(20), 'chunk 20 in').toBe(true);
		expect(win.loadsPending(), 'nothing pending on a still clock').toBe(false);
	});
});
