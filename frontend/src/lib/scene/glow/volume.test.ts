import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { KIND_VOLUME } from '#lib/fetch/extrasolar/container.ts';
import { NestFormatError } from '#lib/scene/dust/nest.ts';
import type { GlowModel } from './model';
import { DataUtils } from 'three';
import { CLOUD_LAYERS, type CloudMapEntry } from './cloud-maps';
import { fetchGlowMetadata, fetchGlowVolume, type GlowMetadata } from './volume';

const fetchFile = vi.hoisted(() => vi.fn());
const fetchFar = vi.hoisted(() => vi.fn());

vi.mock('#lib/fetch/extrasolar/files.ts', async (importActual) => ({
	...(await importActual<typeof import('#lib/fetch/extrasolar/files.ts')>()),
	fetchExtrasolarFile: fetchFile
}));

vi.mock('./far-dust', async (importActual) => ({
	...(await importActual<typeof import('./far-dust')>()),
	fetchFarDust: fetchFar
}));

const box = (size: [number, number, number], path: string) => ({ size, path, bytes: 1 });
const MODEL: GlowModel = {
	model: true,
	texture_scale: 16384,
	centre_pc: [8277, 0, -21],
	boxes: {
		inner: { half_extent_pc: [24000, 24000, 3000], z_map: 'asinh', z_scale_pc: 150 },
		outer: { half_extent_pc: [64000, 64000, 64000], z_map: 'linear', z_scale_pc: 0 }
	},
	tiers: {
		high: {
			inner: box([2, 2, 2], 'high/model-inner.bin.gz'),
			outer: box([2, 2, 2], 'high/model-outer.bin.gz')
		},
		low: {
			inner: box([2, 2, 2], 'low/model-inner.bin.gz'),
			outer: box([2, 2, 2], 'low/model-outer.bin.gz')
		}
	},
	colour: {
		radius_step_pc: 1000,
		radii: 2,
		height_step_pc: 1000,
		heights: 2,
		reach_pc: 30000,
		shells_pc: [],
		rgb: Array.from({ length: 5 }, () => [0.3, 0.3, 0.4] as [number, number, number])
	},
	fainter: {
		magnitudes: [-20, -19.5],
		share: [
			[1, 1, 1],
			[0.5, 0.5, 0.5]
		]
	},
	far_side_arms: 1
};
const META: GlowMetadata = {
	format: 2,
	token: '0123456789abcdef',
	distribution: 'open',
	inputs: { dust: 'cda0ccc3900bbf23' },
	model: MODEL
};

afterEach(() => {
	fetchFile.mockReset();
	fetchFar.mockReset();
	vi.unstubAllGlobals();
	configureHost({});
});

let hosts = 0;

/** Each call serves from a base URL of its own, so no test reads the metadata
 *  another one kept. */
function serve(status: number, body: unknown = META) {
	configureHost({ tilesUrl: `https://data${++hosts}.example` });
	const fetch = vi.fn(async () => new Response(JSON.stringify(body), { status }));
	vi.stubGlobal('fetch', fetch);
	return fetch;
}

describe('the glow metadata', () => {
	it('is read from v1/glow/', async () => {
		const fetch = serve(200);
		expect(await fetchGlowMetadata()).toEqual(META);
		expect(String((fetch.mock.calls[0] as unknown[])[0])).toContain('/v1/glow/metadata.json');
	});

	it('is none where the host has no glow or no model, with no error', async () => {
		serve(404);
		expect(await fetchGlowMetadata()).toBeNull();
		serve(200, { ...META, model: undefined });
		expect(await fetchGlowMetadata()).toBeNull();
	});

	it('refuses a format it cannot read, the one before 2 too', async () => {
		serve(200, { ...META, format: 4 });
		await expect(fetchGlowMetadata()).rejects.toThrow(NestFormatError);
		serve(200, { ...META, format: 1 });
		await expect(fetchGlowMetadata()).rejects.toThrow(NestFormatError);
	});

	it('reads format 3 with its Cloud maps, and refuses it without them', async () => {
		serve(200, META3);
		expect(await fetchGlowMetadata()).toEqual(META3);
		serve(200, { ...META3, clouds: undefined });
		await expect(fetchGlowMetadata()).rejects.toThrow(NestFormatError);
	});

	it('is asked for once per host', async () => {
		const fetch = serve(200);
		const first = await fetchGlowMetadata();
		expect(await fetchGlowMetadata()).toBe(first);
		expect(fetch).toHaveBeenCalledTimes(1);
	});

	it('refuses a model the march cannot read', async () => {
		const fainter = { ...MODEL.fainter, magnitudes: [-20, -18], share: [[1, 1, 1]] };
		serve(200, { ...META, model: { ...MODEL, fainter } });
		await expect(fetchGlowMetadata()).rejects.toThrow(NestFormatError);
	});
});

describe('the glow volume', () => {
	it('is the model and the far dust of the tier, and no grid', async () => {
		fetchFile.mockResolvedValue({ kind: KIND_VOLUME, uint16: () => new Uint16Array(8) });
		fetchFar.mockResolvedValue(null);
		const volume = await fetchGlowVolume(META, 'low');
		expect(volume.model.inner.data).toHaveLength(8);
		expect(fetchFile.mock.calls.map((call) => call[0])).toEqual([
			'low/model-inner.bin.gz',
			'low/model-outer.bin.gz'
		]);
		expect(fetchFar).toHaveBeenCalledWith('low');
		expect(volume.emission).toBeNull();
		expect(volume.cloudMaps).toEqual([]);
	});

	it('takes the Clouds from their maps in format 3, at half size on the low tier', async () => {
		fetchFile.mockImplementation(async (path: string) =>
			path === 'lmc.bin.gz'
				? { kind: KIND_VOLUME, info: CLOUD_INFO, uint16: () => cloudTexels() }
				: { kind: KIND_VOLUME, uint16: () => new Uint16Array(8) }
		);
		fetchFar.mockResolvedValue(null);
		const high = await fetchGlowVolume(META3, 'high');
		expect(high.clouds).toEqual([]);
		expect(high.cloudMaps.map(({ name, size }) => [name, size])).toEqual([['lmc', 2]]);
		const low = await fetchGlowVolume(META3, 'low');
		expect(low.cloudMaps[0].size).toBe(1);
	});
});

const CLOUD: CloudMapEntry = {
	path: 'lmc.bin.gz',
	bytes: 1,
	texture: 6,
	size: 2,
	half_kpc: 12,
	frame: [
		[7.5748, -41.0121, -26.829],
		[0.819, -0.211, 0.533],
		[-0.565, -0.139, 0.813],
		[-0.0976, -0.9676, -0.2328]
	],
	outside_diffuse_share: 0.0004,
	layers: CLOUD_LAYERS,
	foreground_a0: 0.2
};
const META3: GlowMetadata = { ...META, format: 3, clouds: { lmc: CLOUD } };

/** VOLUME_INFO: columns, rows, layers, texture, tier. */
const CLOUD_INFO = new DataView(Uint8Array.from([2, 0, 2, 0, 4, 0, 6, 0]).buffer);

/** Every texel lit: one profile 1 kpc deep at the plane. */
function cloudTexels(): Uint16Array {
	const layer = [
		[10, 5, 1, 0.8],
		[0.7, 0.2, 0, 1],
		[0, 1, 0, 1],
		[1, 0.9, 0, 0]
	];
	return Uint16Array.from({ length: 4 * 4 * 4 }, (_, i) =>
		DataUtils.toHalfFloat(layer[Math.floor(i / 16)][i % 4])
	);
}
