import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ExtrasolarStaleError, ExtrasolarStatusError } from '#lib/fetch/extrasolar/files.ts';
import { NestFormatError } from '#lib/scene/dust/nest.ts';
import { fetchLiteMaps, type LiteMetadata } from './data';

const glow = vi.hoisted(() => ({ fail: null as Error | null }));

vi.mock('#lib/fetch/fetch-timeout.ts', () => ({
	fetchWithTimeout: async () => new Response(new Uint8Array([0]))
}));
vi.mock('#lib/fetch/gz.ts', () => ({ gunzip: (res: Response) => res }));
vi.mock('./png', () => ({
	decodePng: async () => ({ width: 1, height: 1, data: new Uint8Array(4) })
}));
vi.mock('#lib/scene/dust/nest.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/scene/dust/nest.ts')>()),
	fetchStoredMetadata: async () => {
		if (glow.fail) throw glow.fail;
		return null;
	}
}));

const MAP = { file: 'a.png', channels: [null, null, null, null] };
const META = {
	token: 't',
	tiers: {
		'1024': {
			maps: { a: MAP, b: MAP, c: MAP },
			log_ranges: {},
			volume: { file: 'v.bin.gz', size: [1, 1, 1], levels: 1, floor: 1, top: 2 }
		}
	},
	local_dust: { ...MAP, log_ranges: {} },
	thin_colour_lut: [[0, 0, 0]]
} as unknown as LiteMetadata;

describe('the lite maps', () => {
	beforeEach(() => {
		glow.fail = null;
		vi.spyOn(console, 'warn').mockImplementation(() => {});
	});

	it.each([
		['a glow of another format', new NestFormatError('glow metadata.json: format 4')],
		['a stale token', new ExtrasolarStaleError('lmc.bin.gz', 'a', 'b')],
		['a missing file', new ExtrasolarStatusError('lmc.bin.gz', 404)]
	])('load with the analytic Clouds when the glow’s maps fail: %s', async (_, err) => {
		glow.fail = err;
		const maps = await fetchLiteMaps(META, 1024);
		expect(maps).not.toBeNull();
		expect(maps!.clouds).toBeNull();
		expect(console.warn).toHaveBeenCalledWith(expect.stringContaining('analytic Clouds'), err);
	});
});
