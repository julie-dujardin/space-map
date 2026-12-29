import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const searchCatalog = vi.hoisted(() => vi.fn());
vi.mock('./client', async (original) => ({
	...(await original<typeof import('./client')>()),
	searchCatalog
}));

import { CHUNK, SearchModel } from './model.svelte';

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

const QUERY = { query: 'rock', filters: {}, sort: 'relevance', reverse: false, locale: 'en' };

/** Answers every page of a catalogue of `total` hits. */
function answer(total: number) {
	searchCatalog.mockImplementation(async ({ page }: { page: number }) => ({
		hits: [{ kind: 'object', id: `p${page}`, name: `p${page}` }],
		estimatedTotalHits: total,
		facets: {}
	}));
}

beforeEach(() => vi.spyOn(console, 'warn').mockImplementation(() => {}));
afterEach(() => vi.restoreAllMocks());

describe('a search that fails', () => {
	it('is an error, not an empty result, and a retry runs the same query', async () => {
		const model = new SearchModel();
		searchCatalog.mockRejectedValue(new Error('offline'));
		model.runSearch(QUERY as never);
		await settle();
		expect(model).toMatchObject({ error: true, loading: false });

		answer(1);
		model.retry();
		await settle();
		expect(model).toMatchObject({ error: false, total: 1 });
		expect(model.hits.map((h) => h.id)).toEqual(['p1']);
		expect(searchCatalog.mock.lastCall?.[0]).toMatchObject({ query: 'rock', page: 1 });
	});

	it('stops at a later page that fails until a retry, which resumes there', async () => {
		const model = new SearchModel();
		answer(3 * CHUNK);
		model.runSearch(QUERY as never);
		await settle();

		searchCatalog.mockRejectedValue(new Error('503'));
		model.ensureNext();
		await settle();
		expect(model).toMatchObject({ error: false, nextFailed: true, prevFailed: false });
		expect(model.hits.map((h) => h.id)).toEqual(['p1']);

		answer(3 * CHUNK);
		searchCatalog.mockClear();
		model.ensureNext();
		expect(searchCatalog).not.toHaveBeenCalled();

		model.retry();
		await settle();
		expect(model.nextFailed).toBe(false);
		expect(model.hits.map((h) => h.id)).toEqual(['p1', 'p2']);
	});
});
