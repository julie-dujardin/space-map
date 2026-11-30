import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { ChunkWindow } from '#lib/fetch/position/chunk-window.ts';
import { StatusError } from '#lib/fetch/retry-backoff.ts';

interface TestParams {
	chunks: number;
	chunk_days: number;
	start_jd: number;
	/** Which indices have a file, by index. */
	present: boolean[];
}

const ZONE = 'test/zone';
const START_JD = 2450000;

/** Window over chunks that never resolve until `settle` is called, so a test
 *  can observe the state between the request and the store. */
class TestWindow extends ChunkWindow<{ idx: number }, TestParams> {
	readonly requested: string[] = [];
	private pending: (() => void)[] = [];
	private failing: ((status?: number) => void)[] = [];

	protected isLoadable(params: TestParams, chunkIdx: number): boolean {
		return params.present[chunkIdx] ?? false;
	}

	protected fetchChunk(
		zone: string,
		_params: TestParams,
		chunkIdx: number,
		priority: RequestPriority
	): Promise<{ idx: number }> {
		this.requested.push(`${zone}:${chunkIdx}:${priority}`);
		return new Promise((resolve, reject) => {
			this.pending.push(() => resolve({ idx: chunkIdx }));
			this.failing.push((status) =>
				reject(
					status === undefined
						? new Error(`no chunk ${chunkIdx}`)
						: new StatusError(status, `no chunk ${chunkIdx}`)
				)
			);
		});
	}

	/** Fail every fetch in flight: with an error status, or as a dropped
	 *  connection. */
	fail(status?: number): void {
		const jobs = this.failing;
		this.pending = [];
		this.failing = [];
		for (const job of jobs) job(status);
	}

	settle(): void {
		const jobs = this.pending;
		this.pending = [];
		this.failing = [];
		for (const job of jobs) job();
	}

	holds(chunkIdx: number): boolean {
		return this.isResident(ZONE, chunkIdx);
	}
}

function windowOf(present: boolean[]): TestWindow {
	return new TestWindow(
		new Map([[ZONE, { chunks: present.length, chunk_days: 10, start_jd: START_JD, present }]])
	);
}

/** Drain the microtask queue so the neighbour tail and awaited `done` land. */
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('ChunkWindow.loadingAt', () => {
	it('is true from the request for a chunk to its arrival', async () => {
		const win = windowOf([true, true, true]);
		expect(win.loadingAt(START_JD + 5)).toBe(false);
		const done = win.load(START_JD + 5);
		expect(win.loadingAt(START_JD + 5)).toBe(true);
		expect(win.loadingAt(START_JD + 5, ZONE)).toBe(true);
		expect(win.loadingAt(START_JD + 5, 'other/zone')).toBe(false);
		// The chunk of another date is not on its way.
		expect(win.loadingAt(START_JD + 25)).toBe(false);
		win.settle();
		await done;
		expect(win.loadingAt(START_JD + 5)).toBe(false);
	});

	it('is false for a date with no file', () => {
		const win = windowOf([true, false, true]);
		win.ensure(START_JD + 15);
		expect(win.loadingAt(START_JD + 15)).toBe(false);
	});
});

describe('ChunkWindow.request', () => {
	it('loads the chunk for a date and keeps the chunks of the window', async () => {
		const win = windowOf(Array(8).fill(true));
		win.ensure(START_JD + 5);
		win.settle();
		await flush();
		win.request(START_JD + 65);
		expect(win.loadingAt(START_JD + 65)).toBe(true);
		win.settle();
		await flush();
		expect(win.loadingAt(START_JD + 65)).toBe(false);
		expect(win.holds(0)).toBe(true);
		expect(win.holds(6)).toBe(true);
		// The window moves with the next `ensure`.
		win.ensure(START_JD + 65);
		expect(win.holds(0)).toBe(false);
		expect(win.holds(6)).toBe(true);
	});

	it('asks for nothing where no file is', () => {
		const win = windowOf([true, false]);
		win.request(START_JD + 15);
		expect(win.requested).toEqual([]);
	});
});

describe('ChunkWindow.load', () => {
	it('makes a repeat call on the same jd wait for the first call’s fetches', async () => {
		const win = windowOf([true, true, true]);
		win.ensure(START_JD + 5);
		let settled = false;
		const second = win.load(START_JD + 5).then(() => {
			settled = true;
		});
		await flush();
		// The chunk is still in flight: a second awaiter must not be told it can
		// query the store.
		expect(settled).toBe(false);
		expect(win.requested).toEqual([`${ZONE}:0:high`]);
		win.settle();
		await second;
		expect(win.holds(0)).toBe(true);
	});

	it('warms neighbours only once the current chunk has landed', async () => {
		const win = windowOf([true, true, true]);
		const done = win.load(START_JD + 15);
		expect(win.requested).toEqual([`${ZONE}:1:high`]);
		win.settle();
		await done;
		await flush();
		expect(win.requested).toEqual([`${ZONE}:1:high`, `${ZONE}:0:low`, `${ZONE}:2:low`]);
	});

	it('skips indices with no file and resolves without them', async () => {
		const win = windowOf([false, false, true]);
		// Nothing to fetch for the current chunk, so the caller can query at once.
		await win.load(START_JD + 15);
		await flush();
		expect(win.requested).toEqual([`${ZONE}:2:low`]);
	});
});

describe('ChunkWindow after a failed load', () => {
	/** Past the longest first wait, jitter included. */
	const FIRST_WAIT_MS = 2500;

	beforeEach(() => {
		vi.useFakeTimers();
	});
	afterEach(() => {
		vi.useRealTimers();
	});

	/** One chunk, asked for and failed. */
	async function failedWindow(): Promise<TestWindow> {
		const win = windowOf([true]);
		const done = win.load(START_JD + 5);
		win.fail();
		await expect(done).rejects.toThrow('no chunk 0');
		return win;
	}

	it('does not ask again while the clock runs, till the wait is over', async () => {
		const win = await failedWindow();
		// A frame loop: a new jd on every call.
		for (let frame = 1; frame <= 100; frame++) win.ensure(START_JD + 5 + frame * 1e-6);
		expect(win.requested).toEqual([`${ZONE}:0:high`]);
		await vi.advanceTimersByTimeAsync(FIRST_WAIT_MS);
		win.ensure(START_JD + 6);
		expect(win.requested).toEqual([`${ZONE}:0:high`, `${ZONE}:0:high`]);
	});

	it('asks again for a clock that stands still, once the wait is over', async () => {
		const win = await failedWindow();
		const version = win.version;
		win.ensure(START_JD + 5);
		expect(win.requested).toHaveLength(1);
		await vi.advanceTimersByTimeAsync(FIRST_WAIT_MS);
		// What brings the renderer back to a date it has already placed.
		expect(win.version).toBe(version + 1);
		win.ensure(START_JD + 5);
		expect(win.requested).toHaveLength(2);
		// One time: the chunk is in flight.
		win.ensure(START_JD + 5);
		expect(win.requested).toHaveLength(2);
	});

	it('says what failed, for a loop that reads no outcome', async () => {
		const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
		await failedWindow();
		expect(warn).toHaveBeenCalledWith(
			`[position] chunk ${ZONE}:0 did not load:`,
			expect.objectContaining({ message: 'no chunk 0' })
		);
		warn.mockRestore();
	});

	it('still awaits the chunk through its wait and its next try', async () => {
		const win = await failedWindow();
		// Not on its way, and not for good either.
		expect(win.loadingAt(START_JD + 5)).toBe(false);
		expect(win.awaitedAt(START_JD + 5)).toBe(true);
		expect(win.awaitedAt(START_JD + 5, 'other/zone')).toBe(false);
		await vi.advanceTimersByTimeAsync(FIRST_WAIT_MS);
		win.ensure(START_JD + 5);
		expect(win.awaitedAt(START_JD + 5)).toBe(true);
		win.settle();
		await vi.advanceTimersByTimeAsync(0);
		expect(win.awaitedAt(START_JD + 5)).toBe(false);
	});

	it('asks at once for a scene that holds its date on the chunk', async () => {
		const win = await failedWindow();
		win.request(START_JD + 5);
		expect(win.requested).toHaveLength(2);
		expect(win.loadingAt(START_JD + 5)).toBe(true);
	});

	it('asks at once for a caller that waits, and is not loading the chunk till then', async () => {
		const win = await failedWindow();
		expect(win.loadingAt(START_JD + 5)).toBe(false);
		const again = win.load(START_JD + 5);
		expect(win.requested).toHaveLength(2);
		win.settle();
		await again;
		expect(win.holds(0)).toBe(true);
	});

	it('waits longer after each failure in a row', async () => {
		const win = await failedWindow();
		await vi.advanceTimersByTimeAsync(FIRST_WAIT_MS);
		win.ensure(START_JD + 5);
		win.fail();
		await vi.advanceTimersByTimeAsync(FIRST_WAIT_MS);
		// The second wait is twice the first.
		win.ensure(START_JD + 5);
		expect(win.requested).toHaveLength(2);
		await vi.advanceTimersByTimeAsync(FIRST_WAIT_MS);
		win.ensure(START_JD + 5);
		expect(win.requested).toHaveLength(3);
	});
});

describe('ChunkWindow.holdChunks', () => {
	/** Clock at chunk 20 of 40, every chunk loaded that is asked for. */
	async function atTwenty(): Promise<TestWindow> {
		const win = windowOf(new Array(40).fill(true));
		const done = win.load(START_JD + 205);
		win.settle();
		await done;
		await flush();
		win.settle();
		await flush();
		return win;
	}

	it('loads the held chunks after the clock chunks, at low priority, and keeps them', async () => {
		const win = await atTwenty();
		win.requested.length = 0;
		win.holdChunks('trail', new Map([[ZONE, [15, 20]]]));
		await flush();
		expect(win.requested).toEqual([15, 16, 17, 18].map((i) => `${ZONE}:${i}:low`).reverse());
		win.settle();
		await flush();
		// The clock moves one chunk on: the held ones stay.
		win.ensure(START_JD + 215);
		for (const i of [15, 16, 17, 18, 19, 20, 21]) expect(win.holds(i), `chunk ${i}`).toBe(true);
	});

	it('holds the chunks nearest the clock, up to the cap', async () => {
		const win = await atTwenty();
		win.requested.length = 0;
		win.holdChunks('trail', new Map([[ZONE, [0, 20]]]));
		await flush();
		const asked = win.requested.map((r) => Number(r.split(':')[1]));
		expect(asked.sort((a, b) => a - b)).toEqual([11, 12, 13, 14, 15, 16, 17, 18]);
	});

	it('lets the chunks go on release, unless another owner holds them', async () => {
		const win = await atTwenty();
		win.holdChunks('a', new Map([[ZONE, [15, 20]]]));
		win.holdChunks('b', new Map([[ZONE, [17, 20]]]));
		await flush();
		win.settle();
		await flush();
		const version = win.version;
		win.releaseChunks('a');
		expect(win.version).toBeGreaterThan(version);
		expect(win.holds(15)).toBe(false);
		expect(win.holds(16)).toBe(false);
		expect(win.holds(17)).toBe(true);
		win.releaseChunks('b');
		expect(win.holds(17)).toBe(false);
		expect(win.holds(19)).toBe(true);
	});

	it('keeps a chunk asked for by request() through a hold change', async () => {
		const win = await atTwenty();
		// The scene waits for chunk 30 before the clock jumps there.
		win.request(START_JD + 305);
		win.settle();
		await flush();
		expect(win.holds(30)).toBe(true);
		win.holdChunks('trail', new Map([[ZONE, [15, 20]]]));
		expect(win.holds(30), 'after a hold').toBe(true);
		win.releaseChunks('trail');
		expect(win.holds(30), 'after a release').toBe(true);
		// The jump: the window moves onto it.
		win.ensure(START_JD + 305);
		expect(win.holds(30), 'after the jump').toBe(true);
	});

	it('leaves out the chunks it is told to skip, as they were when told', async () => {
		const win = await atTwenty();
		win.requested.length = 0;
		const skip = new Map([[ZONE, new Set([16])]]);
		win.holdChunks('trail', new Map([[ZONE, [15, 18]]]), skip);
		await flush();
		win.settle();
		await flush();
		expect(win.requested.map((r) => Number(r.split(':')[1])).sort((a, b) => a - b)).toEqual([
			15, 17, 18
		]);
		// The caller reuses its map: what the window holds changes only when
		// it is told again.
		skip.get(ZONE)!.add(17);
		expect(win.holds(17), 'before it is told').toBe(true);
		win.holdChunks('trail', new Map([[ZONE, [15, 18]]]), skip);
		expect(win.holds(16)).toBe(false);
		expect(win.holds(17), 'once told').toBe(false);
		expect(win.holds(18)).toBe(true);
	});

	it('drops a held chunk that lands after its hold was released', async () => {
		const win = await atTwenty();
		win.holdChunks('trail', new Map([[ZONE, [15, 20]]]));
		await flush();
		win.releaseChunks('trail');
		const version = win.version;
		win.settle();
		await flush();
		for (const i of [15, 16, 17, 18]) expect(win.holds(i), `chunk ${i}`).toBe(false);
		expect(win.holds(19)).toBe(true);
		// Nothing came, but what was still to come is not any more.
		expect(win.version, 'the dropped loads end').not.toBe(version);
	});
});

describe('ChunkWindow.loadsPending', () => {
	it('waits for the clock chunk and its neighbours, the neighbours asked after it', async () => {
		const win = windowOf([true, true, true]);
		expect(win.loadsPending(), 'before any pass').toBe(false);
		const done = win.load(START_JD + 15);
		expect(win.loadsPending(), 'clock chunk in flight').toBe(true);
		win.settle();
		await done;
		// The neighbours are not asked for yet, and are still to come.
		expect(win.holds(1)).toBe(true);
		expect(win.loadsPending(), 'neighbours not yet asked').toBe(true);
		await flush();
		expect(win.loadsPending(), 'neighbours in flight').toBe(true);
		win.settle();
		await flush();
		expect(win.loadsPending(), 'all in').toBe(false);
	});

	it('waits for held chunks till they land, and not for released ones', async () => {
		const win = windowOf(new Array(40).fill(true));
		const done = win.load(START_JD + 205);
		win.settle();
		await done;
		await flush();
		win.settle();
		await flush();
		expect(win.loadsPending()).toBe(false);
		win.holdChunks('trail', new Map([[ZONE, [15, 20]]]));
		expect(win.loadsPending(), 'held, not yet asked').toBe(true);
		await flush();
		expect(win.loadsPending(), 'held, in flight').toBe(true);
		win.releaseChunks('trail');
		expect(win.loadsPending(), 'released while in flight').toBe(false);
		win.holdChunks('trail', new Map([[ZONE, [15, 20]]]));
		win.settle();
		await flush();
		win.settle();
		await flush();
		expect(win.loadsPending(), 'held and in').toBe(false);
	});

	it('does not wait for what a hidden owner holds', async () => {
		const win = windowOf(new Array(40).fill(true));
		const done = win.load(START_JD + 205);
		win.settle();
		await done;
		await flush();
		win.settle();
		await flush();
		win.holdChunks('hidden', new Map([[ZONE, [15, 16]]]));
		win.holdChunks('shown', new Map([[ZONE, [10, 10]]]));
		await flush();
		const shown = (owner: string) => owner === 'shown';
		expect(win.loadsPending(shown), 'both in flight').toBe(true);
		win.releaseChunks('shown');
		expect(win.loadsPending(shown), "the hidden one's in flight").toBe(false);
		expect(win.loadsPending(), 'every owner counted').toBe(true);
	});

	it('does not wait for a chunk that is not there, nor through its next try', async () => {
		vi.useFakeTimers();
		try {
			const win = windowOf([true, true, true]);
			const done = win.load(START_JD + 15);
			win.fail(404);
			await expect(done).rejects.toThrow('no chunk 1');
			await vi.advanceTimersByTimeAsync(0);
			win.fail(404);
			await vi.advanceTimersByTimeAsync(0);
			expect(win.loadsPending(), 'failed').toBe(false);
			// Its wait over, it is asked for again and fails again.
			await vi.advanceTimersByTimeAsync(2500);
			win.ensure(START_JD + 15);
			expect(win.loadsPending(), 'asked again').toBe(false);
			win.fail(404);
			await vi.advanceTimersByTimeAsync(0);
			expect(win.loadsPending()).toBe(false);
		} finally {
			vi.useRealTimers();
		}
	});

	it('waits through a dropped load and its next try, till three fail in a row', async () => {
		vi.useFakeTimers();
		try {
			const win = windowOf([true]);
			const done = win.load(START_JD + 5);
			win.fail();
			await expect(done).rejects.toThrow('no chunk 0');
			expect(win.loadsPending(), 'waiting to ask again').toBe(true);
			await vi.advanceTimersByTimeAsync(2500);
			win.ensure(START_JD + 5);
			expect(win.loadsPending(), 'asked again').toBe(true);
			win.fail();
			await vi.advanceTimersByTimeAsync(0);
			expect(win.loadsPending(), 'two in a row').toBe(true);
			await vi.advanceTimersByTimeAsync(5000);
			win.ensure(START_JD + 5);
			win.fail();
			await vi.advanceTimersByTimeAsync(0);
			expect(win.loadsPending(), 'three in a row').toBe(false);
			await vi.advanceTimersByTimeAsync(10_000);
			win.ensure(START_JD + 5);
			win.settle();
			await vi.advanceTimersByTimeAsync(0);
			expect(win.holds(0), 'still asked for, and in').toBe(true);
		} finally {
			vi.useRealTimers();
		}
	});
});
