import { afterEach, describe, expect, it, vi } from 'vitest';

/** A fresh module per test: the feed is cached at module level. */
async function fetchWith(body: string) {
	vi.stubGlobal(
		'fetch',
		vi.fn(async () => new Response(body, { headers: { 'content-type': 'application/json' } }))
	);
	vi.resetModules();
	const { fetchActivity } = await import('#lib/fetch/activity.ts');
	return fetchActivity();
}

const entry = { last_contact: '2018-10-31', precision: 'day' };

describe('fetchActivity', () => {
	afterEach(() => {
		vi.unstubAllGlobals();
		vi.restoreAllMocks();
	});

	it('keeps both tables of a complete feed', async () => {
		const file = await fetchWith(
			JSON.stringify({ generated_at: 'x', sources: {}, objects: {}, history: { a: entry } })
		);
		expect(file?.history).toEqual({ a: entry });
		expect(file?.generated_at).toBe('x');
	});

	it('reads a feed from a poller older than `history` as having none', async () => {
		const file = await fetchWith(JSON.stringify({ generated_at: 'x', sources: {}, objects: {} }));
		expect(file?.history).toEqual({});
		expect(file?.history['probe-101912576']).toBeUndefined();
	});

	it('reads a table of the wrong shape as empty', async () => {
		const file = await fetchWith(JSON.stringify({ objects: null, history: [] }));
		expect(file?.objects).toEqual({});
		expect(file?.history).toEqual({});
	});

	it('gives null for a body that is not a feed', async () => {
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		expect(await fetchWith('[]')).toBeNull();
		expect(await fetchWith('<html>')).toBeNull();
	});
});
