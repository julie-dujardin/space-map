import { readFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { ContainerFormatError } from './container';
import {
	ExtrasolarStaleError,
	ExtrasolarStatusError,
	extrasolarAllowed,
	extrasolarPath,
	extrasolarPermanent,
	extrasolarUrl,
	fetchExtrasolarFile,
	fetchExtrasolarJson,
	fetchExtrasolarMetadata,
	onExtrasolarStale
} from './files';

const TOKEN = '0123456789abcdef';
const node = readFileSync(new URL('./__fixtures__/node.bin.gz', import.meta.url));

function serveFixture(): ReturnType<typeof vi.fn> {
	const fetch = vi.fn(async () => new Response(node, { status: 200 }));
	vi.stubGlobal('fetch', fetch);
	return fetch;
}

afterEach(() => {
	vi.unstubAllGlobals();
	configureHost({});
});

describe('extrasolar files', () => {
	it('builds URLs under the host base with the token', () => {
		configureHost({ tilesUrl: 'https://x.example/' });
		expect(extrasolarUrl(extrasolarPath('mw/node/{name}.bin.gz', { name: 'r07' }), TOKEN)).toBe(
			`https://x.example/v1/x/mw/node/r07.bin.gz?v=${TOKEN}`
		);
		expect(extrasolarPath('point-source/{level}/{pixel}.bin.gz', { level: 8, pixel: 335040 })).toBe(
			'point-source/8/335040.bin.gz'
		);
		expect(() => extrasolarPath('mw/node/{name}.bin.gz', {})).toThrow();
	});

	it('has no metadata and makes no request without a base URL', async () => {
		const fetch = serveFixture();
		expect(await fetchExtrasolarMetadata()).toBeNull();
		expect(fetch).not.toHaveBeenCalled();
	});

	it('gates on the distribution ladder of the host', () => {
		configureHost({ textures: 'open' });
		expect(extrasolarAllowed({ distribution: 'non-commercial' })).toBe(false);
		expect(extrasolarAllowed({})).toBe(true);
		configureHost({ textures: 'non-commercial' });
		expect(extrasolarAllowed({ distribution: 'non-commercial' })).toBe(true);
	});

	it('decodes a file whose token matches', async () => {
		configureHost({ tilesUrl: '/data' });
		const fetch = serveFixture();
		const container = await fetchExtrasolarFile('mw/node/r.bin.gz', TOKEN);
		expect(container.rows).toBe(5);
		expect(fetch.mock.calls[0][0]).toBe(`/data/v1/x/mw/node/r.bin.gz?v=${TOKEN}`);
	});

	it('rejects a file from another export and tells the stale listeners once', async () => {
		configureHost({ tilesUrl: '/data' });
		serveFixture();
		const stale = vi.fn();
		const off = onExtrasolarStale(stale);
		await expect(fetchExtrasolarFile('mw/node/r.bin.gz', 'ffffffffffffffff')).rejects.toThrow(
			ExtrasolarStaleError
		);
		await expect(fetchExtrasolarFile('mw/node/r0.bin.gz', 'ffffffffffffffff')).rejects.toThrow(
			ExtrasolarStaleError
		);
		expect(stale).toHaveBeenCalledTimes(1);
		off();
	});

	it('reads another export of the tree by its prefix, with the same token check', async () => {
		configureHost({ tilesUrl: '/data' });
		const fetch = serveFixture();
		const container = await fetchExtrasolarFile('levels/0.bin.gz', TOKEN, { prefix: 'dust' });
		expect(container.rows).toBe(5);
		expect(fetch.mock.calls[0][0]).toBe(`/data/v1/dust/levels/0.bin.gz?v=${TOKEN}`);
		expect(extrasolarUrl('a.bin.gz', TOKEN, 'dust')).toBe(`/data/v1/dust/a.bin.gz?v=${TOKEN}`);
		await expect(
			fetchExtrasolarFile('levels/0.bin.gz', 'eeeeeeeeeeeeeeee', { prefix: 'dust' })
		).rejects.toThrow(ExtrasolarStaleError);
	});

	it('decodes a JSON file and checks its token field', async () => {
		configureHost({ tilesUrl: '/data' });
		const body = gzipSync(JSON.stringify({ token: TOKEN, hosts: [] }));
		const fetch = vi.fn<(url: string) => Promise<Response>>(
			async () => new Response(body, { status: 200 })
		);
		vi.stubGlobal('fetch', fetch);
		expect(await fetchExtrasolarJson('planets/index.json.gz', TOKEN)).toEqual({
			token: TOKEN,
			hosts: []
		});
		expect(fetch.mock.calls[0][0]).toBe(`/data/v1/x/planets/index.json.gz?v=${TOKEN}`);
		await expect(fetchExtrasolarJson('planets/index.json.gz', 'ffffffffffffffff')).rejects.toThrow(
			ExtrasolarStaleError
		);
	});

	it('tells a failure that the next read meets too from one that can pass', async () => {
		configureHost({ tilesUrl: '/data' });
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => new Response('', { status: 404 }))
		);
		const missing = await fetchExtrasolarJson('a.json.gz', TOKEN).catch((e: unknown) => e);
		expect(missing).toBeInstanceOf(ExtrasolarStatusError);
		expect(extrasolarPermanent(missing)).toBe(true);
		expect(extrasolarPermanent(new ExtrasolarStaleError('a', 'b', 'c'))).toBe(true);
		expect(extrasolarPermanent(new ContainerFormatError('payload too short'))).toBe(true);
		for (const status of [408, 429, 500, 503])
			expect(extrasolarPermanent(new ExtrasolarStatusError('a', status))).toBe(false);
		expect(extrasolarPermanent(new TypeError('Failed to fetch'))).toBe(false);
	});
});
