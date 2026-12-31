import {
	Mesh,
	RedFormat,
	SRGBColorSpace,
	Texture,
	Vector3,
	type WebGLRenderer,
	WebGLRenderTarget
} from 'three';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
	type CloudModel,
	type CloudModelMeta,
	MODEL_FIELDS,
	disposeCloudModel,
	fetchCloudModel
} from './cloud-model';
import { disposeCloudTiles, hookClouds } from './cloud-tiles';
import {
	type CloudCoverage,
	type CloudMeta,
	cloudFrameForJd,
	cloudHold,
	cloudLayer,
	dropCloudModel,
	loadCloudModel,
	loadCloudNode,
	loadCloudTexture,
	mountCloudSphere,
	restoreCloudNode
} from './clouds';
import { dateToJD } from '#lib/time/jd.ts';

vi.mock('./cloud-model', async (original) => ({
	...(await original<typeof import('./cloud-model')>()),
	fetchCloudModel: vi.fn(),
	disposeCloudModel: vi.fn()
}));

vi.mock('./cloud-tiles', () => ({ disposeCloudTiles: vi.fn(), hookClouds: vi.fn() }));

/**
 * A frame is the start of the span it covers, not a sample point: it holds
 * until the next one is published. These pin that down across a frozen
 * upstream and across a hole where nothing was published at all.
 */

const jd = (iso: string) => dateToJD(new Date(iso));

// Shaped like the real export: a run holding 05-05, nothing until 08-03.
const FRAMES = ['2026050500', '2026050512', '2026080300', '2026080306'];
const COVERAGE: CloudCoverage = [
	['2026050500', '2026050512'],
	['2026080300', '2026080306']
];

/** The tier URLs fetched, and the decodes asked of the browser. */
function stubTier() {
	// A lossy WebP header of 2048 × 2080: a stacked tier.
	const bytes = new Uint8Array(30);
	bytes.set(
		[...'RIFF'].map((c) => c.charCodeAt(0)),
		0
	);
	bytes.set(
		[...'WEBPVP8 '].map((c) => c.charCodeAt(0)),
		8
	);
	bytes.set([0, 0, 0, 0x9d, 0x01, 0x2a, 0x00, 0x08, 0x20, 0x08], 20);
	const urls: string[] = [];
	const decodes: unknown[][] = [];
	vi.stubGlobal('fetch', async (url: string) => {
		urls.push(url);
		return new Response(new Blob([bytes]));
	});
	vi.stubGlobal('createImageBitmap', async (...args: unknown[]) => {
		decodes.push(args);
		return { width: 2048, height: 1024, close() {} };
	});
	return { urls, decodes };
}

describe('cloudFrameForJd', () => {
	it('holds a frame until the next one is published', () => {
		expect(cloudFrameForJd(jd('2026-05-05T00:00:00Z'), FRAMES, COVERAGE)).toBe('2026050500');
		expect(cloudFrameForJd(jd('2026-05-05T09:00:00Z'), FRAMES, COVERAGE)).toBe('2026050500');
		expect(cloudFrameForJd(jd('2026-05-05T11:59:00Z'), FRAMES, COVERAGE)).toBe('2026050500');
	});

	it('never shows a frame before it was published', () => {
		// Past the midpoint, a nearest-match pick would flip to the 12:00 frame
		// five hours early — the failure dedup makes visible.
		expect(cloudFrameForJd(jd('2026-05-05T07:00:00Z'), FRAMES, COVERAGE)).toBe('2026050500');
	});

	it('takes a frame exactly at its own timestamp', () => {
		expect(cloudFrameForJd(jd('2026-05-05T12:00:00Z'), FRAMES, COVERAGE)).toBe('2026050512');
	});

	it('holds the last frame of a run to the end of its slot', () => {
		expect(cloudFrameForJd(jd('2026-08-03T08:59:00Z'), FRAMES, COVERAGE)).toBe('2026080306');
	});

	it('does not hold a frame across a gap with no data', () => {
		// Mid-June sits in no run. Holding would answer 05-05's 12:00 frame;
		// the diurnal fallback matches the sim's hour instead.
		expect(cloudFrameForJd(jd('2026-06-15T06:00:00Z'), FRAMES, COVERAGE)).toBe('2026080306');
	});

	it('falls back to the frame span when the export states no coverage', () => {
		expect(cloudFrameForJd(jd('2026-05-05T09:00:00Z'), FRAMES)).toBe('2026050500');
	});

	it('has no answer without frames', () => {
		expect(cloudFrameForJd(jd('2026-05-05T00:00:00Z'), [])).toBeUndefined();
	});

	// Venus ships one frame and no runs, so the export omits `coverage`.
	it('resolves a static bundle that ships no coverage', () => {
		expect(cloudFrameForJd(jd('2026-09-12T12:00:00Z'), ['static'])).toBe('static');
	});

	it('resolves a static bundle given an empty coverage list', () => {
		expect(cloudFrameForJd(jd('2026-09-12T12:00:00Z'), ['static'], [])).toBe('static');
	});
});

describe('mountCloudSphere', () => {
	it('keeps every facet over the highest mountain of Earth', () => {
		const radiusKm = 6371;
		const { mesh } = mountCloudSphere(new Mesh(), radiusKm, new Texture());
		const { position } = mesh.geometry.attributes;
		const index = mesh.geometry.index!;
		const corner = (i: number) => new Vector3().fromBufferAttribute(position, index.getX(i));
		let lowest = Infinity;
		for (let i = 0; i < index.count; i += 3) {
			const [a, b, c] = [corner(i), corner(i + 1), corner(i + 2)];
			// A facet is lowest at the middle of its longest edge, the diagonal.
			for (const [p, q] of [
				[a, b],
				[b, c],
				[c, a]
			])
				lowest = Math.min(lowest, p.clone().add(q).length() / 2);
		}
		expect(lowest * mesh.scale.x - radiusKm).toBeGreaterThan(8.85);
	});
});

describe('loadCloudModel', () => {
	const renderer = {} as WebGLRenderer;
	const fetchModel = vi.mocked(fetchCloudModel);
	const model = (frame: string, width: number) => ({ frame, width }) as CloudModel;
	const node = () => {
		const n = mountCloudSphere(new Mesh(), 1, new Texture());
		n.modelMeta = {
			frames: ['2026121912', '2026121915'],
			coverage: [['2026121912', '2026121915']],
			fields: [...MODEL_FIELDS],
			height_km: 20,
			wind_ms: 100
		};
		n.textureFrame = '2026121912';
		return n;
	};

	beforeEach(() => {
		fetchModel.mockReset();
		vi.mocked(disposeCloudModel).mockReset();
	});

	it('keeps the fields of the last snapshot until the next are packed', async () => {
		const n = node();
		fetchModel.mockImplementation(async (_id, _meta, frame, _r, width) => model(frame, width));
		await loadCloudModel(n, renderer, 2048);
		const first = n.model;
		let finish: (m: CloudModel) => void = () => {};
		fetchModel.mockImplementation(() => new Promise((resolve) => (finish = resolve)));
		n.textureFrame = '2026121915';
		const next = loadCloudModel(n, renderer, 2048);
		expect(n.model).toBe(first);
		finish(model('2026121915', 2048));
		await next;
		expect(n.model?.frame).toBe('2026121915');
		expect(disposeCloudModel).toHaveBeenCalledWith(first);
	});

	it('loads again for another width', async () => {
		const n = node();
		fetchModel.mockImplementation(async (_id, _meta, frame, _r, width) => model(frame, width));
		await loadCloudModel(n, renderer, 2048);
		await loadCloudModel(n, renderer, 1024);
		expect(n.model?.width).toBe(1024);
		expect(fetchModel).toHaveBeenCalledTimes(2);
	});

	it('asks again for a snapshot that failed, after a while', async () => {
		const n = node();
		const now = vi.spyOn(performance, 'now').mockReturnValue(1000);
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		fetchModel.mockRejectedValueOnce(new Error('offline'));
		await loadCloudModel(n, renderer, 2048);
		await loadCloudModel(n, renderer, 2048);
		expect(fetchModel).toHaveBeenCalledTimes(1);
		fetchModel.mockImplementation(async (_id, _meta, frame, _r, width) => model(frame, width));
		now.mockReturnValue(1000 + 61_000);
		await loadCloudModel(n, renderer, 2048);
		expect(n.model?.frame).toBe('2026121912');
		now.mockRestore();
	});

	it('drops a load under way when the fields are dropped, as on a lost context', async () => {
		const n = node();
		let finish: (m: CloudModel) => void = () => {};
		fetchModel.mockImplementation(() => new Promise((resolve) => (finish = resolve)));
		const load = loadCloudModel(n, renderer, 2048);
		dropCloudModel(n);
		const stale = model('2026121912', 2048);
		finish(stale);
		await load;
		expect(n.model).toBeUndefined();
		expect(disposeCloudModel).toHaveBeenCalledWith(stale);
		fetchModel.mockImplementation(async (_id, _meta, frame, _r, width) => model(frame, width));
		await loadCloudModel(n, renderer, 2048);
		expect(n.model?.frame).toBe('2026121912');
	});

	it('frees the fields where they are not asked for', async () => {
		const n = node();
		fetchModel.mockImplementation(async (_id, _meta, frame, _r, width) => model(frame, width));
		await loadCloudModel(n, renderer, 2048);
		await loadCloudModel(n, false, 0);
		expect(n.model).toBeUndefined();
	});
});

describe('restoreCloudNode', () => {
	it('frees what a restored context lost, so the next pass loads it again', async () => {
		const n = mountCloudSphere(new Mesh(), 1, new Texture());
		const stack = {
			id: 'naif-399_cloudstack',
			tiers: ['low'],
			frames: ['2026121912'],
			height_km: 20
		};
		Object.assign(n, {
			meta: { id: 'naif-399_clouds', tiers: ['low'], frames: stack.frames, stack },
			id: stack.id,
			availableTiers: ['low'],
			availableFrames: stack.frames,
			heightKm: 20,
			textureTier: 'low',
			textureFrame: '2026121912',
			lastSwapMs: performance.now()
		});
		const tops = new WebGLRenderTarget(4, 4);
		const freed = vi.spyOn(tops, 'dispose');
		const model = { frame: '2026121912', width: 2048 } as CloudModel;
		n.tops = tops;
		n.model = model;
		restoreCloudNode(n);
		expect(freed).toHaveBeenCalled();
		expect(n.tops).toBeUndefined();
		expect(n.model).toBeUndefined();
		expect(disposeCloudModel).toHaveBeenCalledWith(model);
		expect(disposeCloudTiles).toHaveBeenCalledWith(n);
		// The same tier and frame, with its tops missing: asked again at once.
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		const fetched = vi.spyOn(globalThis, 'fetch').mockRejectedValue(new Error('offline'));
		await loadCloudTexture(n, 'low', '2026121912', {} as WebGLRenderer);
		expect(fetched).toHaveBeenCalledTimes(1);
		fetched.mockRestore();
	});
});

describe('the set a reader draws', () => {
	const older: CloudMeta = {
		id: 'naif-399_clouds',
		source: 'https://example.org',
		organisation: 'EUMETSAT',
		type: 'clouds_overlay',
		tiers: ['low', 'medium'],
		frames: ['2026121915', '2026121918'],
		coverage: [['2026121915', '2026121918']],
		tiles: { id: 'naif-399_clouds', since: '2026121915' } as CloudMeta['tiles']
	};
	const model = { frames: ['2026121918'], fields: [...MODEL_FIELDS] } as CloudModelMeta;
	const stacked: CloudMeta = {
		...older,
		stack: {
			id: 'naif-399_cloudstack',
			tiers: ['low'],
			frames: ['2026121918'],
			height_km: 20,
			tiles: { id: 'naif-399_cloudstack', since: '2026121918' } as CloudMeta['tiles'],
			model
		}
	};

	afterEach(() => vi.unstubAllGlobals());

	it('is the stacked set for a snapshot it has, else the older set with no heights', () => {
		expect(cloudLayer(stacked, '2026121918')).toEqual({
			id: 'naif-399_cloudstack',
			tiers: ['low'],
			tiles: stacked.stack!.tiles,
			heightKm: 20,
			model
		});
		expect(cloudLayer(stacked, '2026121915')).toEqual({
			id: 'naif-399_clouds',
			tiers: older.tiers,
			tiles: older.tiles
		});
		expect(cloudLayer(older, '2026121918')).toEqual(cloudLayer(stacked, '2026121915'));
	});

	it('draws a bundle whose stack has no snapshots yet as one without a stack', async () => {
		const { urls } = stubTier();
		const empty: CloudMeta = {
			...older,
			stack: { ...stacked.stack!, frames: [], tiers: [], model: undefined }
		};
		for (const frame of older.frames)
			expect(cloudLayer(empty, frame)).toEqual(cloudLayer(older, frame));
		const node = (await loadCloudNode(new Mesh(), 1, empty, '2026121918'))!;
		node.lastSwapMs = undefined;
		await loadCloudTexture(node, 'medium', '2026121915', {} as WebGLRenderer);
		expect(urls.every((url) => url.includes('/naif-399_clouds/'))).toBe(true);
		expect(urls).toHaveLength(2);
		expect(node.heightKm).toBeUndefined();
		expect(node.modelMeta).toBeUndefined();
	});

	it('loads the grey tier of the stacked set, and its model', async () => {
		const { urls, decodes } = stubTier();
		const node = await loadCloudNode(new Mesh(), 1, stacked, '2026121918');
		expect(urls[0]).toContain('/v1/textures/naif-399_cloudstack/low_2026121918.webp');
		// The opacity half: rows 0 to 1023.
		expect(decodes[0].slice(1, 5)).toEqual([0, 0, 2048, 1024]);
		expect(node?.material.map?.format).toBe(RedFormat);
		expect(node?.heightKm).toBe(20);
		expect(node?.tiles?.id).toBe('naif-399_cloudstack');
		expect(node?.modelMeta).toBe(model);
		expect(node?.availableFrames).toBe(older.frames);
		expect(hookClouds).toHaveBeenCalledWith(node);
	});

	it('loads the RGBA tier of the older set as deployed readers do', async () => {
		const { urls, decodes } = stubTier();
		vi.mocked(hookClouds).mockClear();
		for (const [meta, frame] of [
			[older, '2026121918'],
			[stacked, '2026121915']
		] as const) {
			const node = await loadCloudNode(new Mesh(), 1, meta, frame);
			expect(urls.at(-1)).toContain(`/v1/textures/naif-399_clouds/low_${frame}.webp`);
			expect(decodes.at(-1)).toEqual([
				expect.any(Blob),
				{ imageOrientation: 'flipY', premultiplyAlpha: 'none' }
			]);
			expect(node?.material.map?.colorSpace).toBe(SRGBColorSpace);
			expect(node?.heightKm).toBeUndefined();
			expect(node?.modelMeta).toBeUndefined();
			expect(node?.tiles?.id).toBe('naif-399_clouds');
		}
		expect(hookClouds).not.toHaveBeenCalled();
	});

	it("swaps the set with the snapshot, and drops the last set's tops and model", async () => {
		const { urls } = stubTier();
		const renderer = {} as WebGLRenderer;
		const node = (await loadCloudNode(new Mesh(), 1, stacked, '2026121918'))!;
		const tops = new WebGLRenderTarget(4, 4);
		const freed = vi.spyOn(tops, 'dispose');
		const fields = { frame: '2026121918', width: 2048 } as CloudModel;
		node.tops = tops;
		node.model = fields;
		vi.mocked(disposeCloudModel).mockClear();

		node.lastSwapMs = undefined;
		await loadCloudTexture(node, 'medium', '2026121915', renderer);
		expect(urls.at(-1)).toContain('/v1/textures/naif-399_clouds/medium_2026121915.webp');
		expect(node).toMatchObject({ id: 'naif-399_clouds', textureFrame: '2026121915' });
		expect(node.material.map?.colorSpace).toBe(SRGBColorSpace);
		expect(node.heightKm).toBeUndefined();
		expect(node.tiles).toBe(older.tiles);
		expect(node.availableTiers).toBe(older.tiers);
		expect(freed).toHaveBeenCalled();
		expect(node.tops).toBeUndefined();
		expect(node.model).toBeUndefined();
		expect(node.modelMeta).toBeUndefined();
		expect(disposeCloudModel).toHaveBeenCalledWith(fields);

		node.lastSwapMs = undefined;
		await loadCloudTexture(node, 'low', '2026121918');
		expect(urls.at(-1)).toContain('/v1/textures/naif-399_cloudstack/low_2026121918.webp');
		expect(node.material.map?.format).toBe(RedFormat);
		expect(node).toMatchObject({ id: 'naif-399_cloudstack', heightKm: 20, modelMeta: model });
		expect(node.tiles).toBe(stacked.stack!.tiles);
	});

	it('asks for no tier the set of the snapshot lacks', async () => {
		const { urls } = stubTier();
		const node = (await loadCloudNode(new Mesh(), 1, stacked, '2026121915'))!;
		node.lastSwapMs = undefined;
		await loadCloudTexture(node, 'medium', '2026121918');
		expect(urls).toHaveLength(1);
		expect(node.textureFrame).toBe('2026121915');
	});
});

describe('a held cloud date', () => {
	afterEach(() => {
		cloudHold.jd = undefined;
		vi.unstubAllGlobals();
	});

	it('holds the model to the snapshot it holds', async () => {
		stubTier();
		const fetchModel = vi.mocked(fetchCloudModel);
		fetchModel.mockReset();
		fetchModel.mockImplementation(
			async (_id, _meta, frame, _r, width) => ({ frame, width }) as CloudModel
		);
		const frames = ['2026121912', '2026121915', '2026121918'];
		const meta: CloudMeta = {
			id: 'naif-399_clouds',
			source: 'https://example.org',
			organisation: 'EUMETSAT',
			type: 'clouds_overlay',
			tiers: ['low'],
			frames,
			coverage: [['2026121912', '2026121918']],
			stack: {
				id: 'naif-399_cloudstack',
				tiers: ['low'],
				frames,
				height_km: 20,
				model: {
					frames,
					coverage: [['2026121912', '2026121918']],
					fields: [...MODEL_FIELDS],
					height_km: 20,
					wind_ms: 100
				}
			}
		};
		cloudHold.jd = jd('2026-12-19T13:00:00Z');
		const now = jd('2026-12-19T19:00:00Z');
		const frame = cloudFrameForJd(now, meta.frames, meta.coverage)!;
		const node = (await loadCloudNode(new Mesh(), 1, meta, frame))!;
		await loadCloudModel(node, {} as WebGLRenderer, 1024);
		expect(node.textureFrame).toBe('2026121912');
		expect(node.model?.frame).toBe('2026121912');
	});
});
