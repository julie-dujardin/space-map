/**
 * A trail hidden for a frame (a focus switch, a fade) keeps its hold for
 * `HOLD_GRACE_MS`, so it shows again as it was, with no refetch. Under the
 * per-zone cap the shown owners' chunks come first for what is loaded
 * (`regress/shown-cap`), but that ranking must not evict what a hidden
 * owner already has: the grace would hold nothing.
 *
 * The data: one zone of 50 chunks, the clock on chunk 20, owner A holding
 * 22–27 and owner B 12–17, both shown, so the cap of eight splits their
 * chunks by distance from the clock (A 22–26, B 15–17). A is hidden for one
 * frame, then shown.
 *
 * Invariant: A's resident chunks stay resident through the hidden frame, and
 * none of them is fetched again.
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
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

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

describe('a trail hidden for one frame', () => {
	it('keeps its resident chunks', async () => {
		const win = new Window(new Map([[ZONE, { chunks: 50, chunk_days: 10, start_jd: START_JD }]]));
		await win.load(at(20));
		win.holdChunks('A', new Map([[ZONE, [22, 27]]]));
		win.holdChunks('B', new Map([[ZONE, [12, 17]]]));
		for (let k = 0; k < 3; k++) {
			win.ensure(at(20));
			await flush();
		}
		const range = (a: number, b: number) => Array.from({ length: b - a + 1 }, (_, i) => a + i);
		const had = range(22, 27).filter((i) => win.resident(i));
		const fetchedBefore = win.fetched.length;
		// One hidden frame, then shown again.
		win.setHoldShown('A', false);
		await flush();
		const hidden = had.filter((i) => win.resident(i));
		win.setHoldShown('A', true);
		for (let k = 0; k < 3; k++) {
			win.ensure(at(20));
			await flush();
		}
		const again = win.fetched.slice(fetchedBefore).filter((i) => had.includes(i));
		process.stdout.write(
			`[hide-keep] A resident [${had}]; while hidden [${hidden}]; fetched again after showing [${again}]\n`
		);
		expect.soft(hidden, 'A keeps its chunks while hidden').toEqual(had);
		expect(again, 'none of A’s chunks is fetched again').toEqual([]);
	});
});
