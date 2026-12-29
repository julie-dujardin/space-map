import { afterEach, describe, expect, it, vi } from 'vitest';
import { LiveSearch } from './live.svelte';

afterEach(() => vi.restoreAllMocks());

/** Resolves once the promises under way have settled. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('LiveSearch', () => {
	it('tells a request that failed from one that found nothing, and recovers on retry', async () => {
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		const run = vi.fn<(query: string) => Promise<string[]>>();
		const live = new LiveSearch(run);
		live.query = ' ceres ';

		run.mockRejectedValueOnce(new Error('503'));
		live.retry();
		expect(live).toMatchObject({ searching: true, failed: false });
		await settle();
		expect(live).toMatchObject({ searching: false, failed: true, hits: [] });

		run.mockResolvedValueOnce([]);
		live.retry();
		await settle();
		expect(live).toMatchObject({ searching: false, failed: false, hits: [] });

		run.mockResolvedValueOnce(['Ceres']);
		live.retry();
		await settle();
		expect(live).toMatchObject({ searching: false, failed: false, hits: ['Ceres'] });
		expect(run.mock.lastCall?.[0]).toBe('ceres');
	});

	it('drops the failure of a request that a newer one replaced', async () => {
		let fail: (reason: Error) => void = () => {};
		const run = vi
			.fn<() => Promise<string[]>>()
			.mockReturnValueOnce(new Promise((_, reject) => (fail = reject)))
			.mockResolvedValueOnce(['Vesta']);
		const live = new LiveSearch(run);
		live.query = 'vesta';
		live.retry();
		live.retry();
		await settle();
		fail(new Error('late'));
		await settle();
		expect(live).toMatchObject({ failed: false, hits: ['Vesta'] });
	});

	it('runs from its shortest query on', () => {
		const live = new LiveSearch(async () => []);
		live.query = 'a';
		expect(live.active).toBe(false);
		live.query = 'ab';
		expect(live.active).toBe(true);
		const eager = new LiveSearch(async () => [], 1);
		eager.query = 'a';
		expect(eager.active).toBe(true);
	});
});
