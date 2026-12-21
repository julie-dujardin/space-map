import { Mesh, RedFormat, SRGBColorSpace } from 'three';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { hookClouds } from './cloud-tiles';
import {
	type CloudCoverage,
	type CloudMeta,
	cloudFrameForJd,
	cloudLayer,
	loadCloudNode,
	loadCloudTexture
} from './clouds';
import { dateToJD } from '#lib/time/jd.ts';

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
	const stacked: CloudMeta = {
		...older,
		stack: {
			id: 'naif-399_cloudstack',
			tiers: ['low'],
			frames: ['2026121918'],
			height_km: 20,
			tiles: { id: 'naif-399_cloudstack', since: '2026121918' } as CloudMeta['tiles']
		}
	};

	afterEach(() => vi.unstubAllGlobals());

	it('is the stacked set for a snapshot it has, else the older set with no heights', () => {
		expect(cloudLayer(stacked, '2026121918')).toEqual({
			id: 'naif-399_cloudstack',
			tiers: ['low'],
			tiles: stacked.stack!.tiles,
			heightKm: 20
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
			stack: { ...stacked.stack!, frames: [], tiers: [] }
		};
		for (const frame of older.frames)
			expect(cloudLayer(empty, frame)).toEqual(cloudLayer(older, frame));
		const node = (await loadCloudNode(new Mesh(), 1, empty, '2026121918'))!;
		node.lastSwapMs = undefined;
		await loadCloudTexture(node, 'medium', '2026121915');
		expect(urls.every((url) => url.includes('/naif-399_clouds/'))).toBe(true);
		expect(urls).toHaveLength(2);
		expect(node.heightKm).toBeUndefined();
	});

	it('loads the grey tier of the stacked set', async () => {
		const { urls, decodes } = stubTier();
		const node = await loadCloudNode(new Mesh(), 1, stacked, '2026121918');
		expect(urls[0]).toContain('/v1/textures/naif-399_cloudstack/low_2026121918.webp');
		// The opacity half: rows 0 to 1023.
		expect(decodes[0].slice(1, 5)).toEqual([0, 0, 2048, 1024]);
		expect(node?.material.map?.format).toBe(RedFormat);
		expect(node?.heightKm).toBe(20);
		expect(node?.tiles?.id).toBe('naif-399_cloudstack');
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
			expect(node?.tiles?.id).toBe('naif-399_clouds');
		}
		expect(hookClouds).not.toHaveBeenCalled();
	});

	it('swaps the set with the snapshot', async () => {
		const { urls } = stubTier();
		const node = (await loadCloudNode(new Mesh(), 1, stacked, '2026121918'))!;

		node.lastSwapMs = undefined;
		await loadCloudTexture(node, 'medium', '2026121915');
		expect(urls.at(-1)).toContain('/v1/textures/naif-399_clouds/medium_2026121915.webp');
		expect(node).toMatchObject({ id: 'naif-399_clouds', textureFrame: '2026121915' });
		expect(node.material.map?.colorSpace).toBe(SRGBColorSpace);
		expect(node.heightKm).toBeUndefined();
		expect(node.tiles).toBe(older.tiles);
		expect(node.availableTiers).toBe(older.tiers);

		node.lastSwapMs = undefined;
		await loadCloudTexture(node, 'low', '2026121918');
		expect(urls.at(-1)).toContain('/v1/textures/naif-399_cloudstack/low_2026121918.webp');
		expect(node.material.map?.format).toBe(RedFormat);
		expect(node).toMatchObject({ id: 'naif-399_cloudstack', heightKm: 20 });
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
