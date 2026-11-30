/**
 * A chunk an owner held, still in flight when the hold cap gives its place to
 * nearer chunks of another owner, is dropped when it lands. Until then a
 * trail reads it as still to come and stops there; once it is dropped the
 * trail must read again, and on a paused clock nothing but the window's
 * version tells it to.
 *
 * The data: one zone, the clock on chunk 5; owner A holds chunk 20, whose
 * load is held in flight; owner B then holds the eight chunks 7–14, which
 * fill the cap; chunk 20 lands.
 *
 * Invariant: when chunk 20 stops being still to come, the version changes.
 */

import { describe, expect, it } from 'vitest';
import { ChunkWindow, MAX_HELD_PER_ZONE } from '#lib/fetch/position/chunk-window.ts';

interface Params {
	chunks: number;
	chunk_days: number;
	start_jd: number;
}

const ZONE = 'probes/test';
const START_JD = 2450000;
const FAR = 20;
const flush = async () => {
	for (let k = 0; k < 8; k++) await Promise.resolve();
};

class Window extends ChunkWindow<{ idx: number }, Params> {
	readonly waiting = new Map<number, () => void>();

	protected isLoadable(): boolean {
		return true;
	}

	protected fetchChunk(_zone: string, _params: Params, idx: number): Promise<{ idx: number }> {
		if (idx !== FAR) return Promise.resolve({ idx });
		return new Promise((resolve) => this.waiting.set(idx, () => resolve({ idx })));
	}

	coming(idx: number): boolean {
		return this.toCome(ZONE, idx);
	}
}

describe('a held chunk dropped on landing', () => {
	it('changes the version when it stops being still to come', async () => {
		const win = new Window(new Map([[ZONE, { chunks: 40, chunk_days: 10, start_jd: START_JD }]]));
		win.ensure(START_JD + 55);
		await flush();
		win.holdChunks('A', new Map([[ZONE, [FAR, FAR]]]));
		await flush();
		expect(win.waiting.has(FAR), 'chunk 20 in flight').toBe(true);
		win.holdChunks('B', new Map([[ZONE, [7, 6 + MAX_HELD_PER_ZONE]]]));
		await flush();
		const comingBefore = win.coming(FAR);
		const version = win.version;
		win.waiting.get(FAR)!();
		await flush();
		const comingAfter = win.coming(FAR);
		process.stdout.write(
			`[hold-drop-version] chunk ${FAR} still to come: ${comingBefore} → ${comingAfter}; version ${version} → ${win.version}\n`
		);
		expect(comingBefore).toBe(true);
		expect(comingAfter).toBe(false);
		expect(win.version).not.toBe(version);
	});
});
