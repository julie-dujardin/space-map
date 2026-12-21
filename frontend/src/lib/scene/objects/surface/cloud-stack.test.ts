import { afterEach, describe, expect, it, vi } from 'vitest';
import { Mesh, RedFormat, Texture, Vector4, WebGLRenderTarget } from 'three';
import { coverPixels, decodeHalf, decodeStack, stackHalves, webpSize } from './cloud-stack';
import { type CloudNode, mountCloudSphere } from './clouds';
import { CLOUD_TILES, cloudTierGrey, cloudTileKind } from './cloud-tiles';
import { cloudTopKm } from './cloud-weather';
import { type TileChain, createChain } from './tile-chain';

afterEach(() => vi.unstubAllGlobals());

describe('stackHalves', () => {
	it('splits a tile of 1024 into halves of 1024 rows', () => {
		expect(stackHalves(1024, 2080)).toEqual({ rows: 1024, heightRow: 1056 });
	});

	it('splits a tier into halves of half its width', () => {
		expect(stackHalves(2048, 2080).rows).toBe(1024);
		expect(stackHalves(8192, 8224)).toEqual({ rows: 4096, heightRow: 4128 });
	});

	it('refuses a square tile and a tier of the older layout', () => {
		expect(() => stackHalves(1024, 1024)).toThrow();
		expect(() => stackHalves(2048, 1024)).toThrow();
		expect(() => stackHalves(1024, 2081)).toThrow();
	});
});

/** The first 30 bytes of a WebP file with the chunk `tag`, and `body` at byte 20. */
function header(tag: string, body: number[]): Uint8Array {
	const bytes = new Uint8Array(30);
	bytes.set(
		[...'RIFF'].map((c) => c.charCodeAt(0)),
		0
	);
	bytes.set(
		[...'WEBP'].map((c) => c.charCodeAt(0)),
		8
	);
	bytes.set(
		[...tag].map((c) => c.charCodeAt(0)),
		12
	);
	bytes.set(body, 20);
	return bytes;
}

describe('webpSize', () => {
	it('reads a lossy picture', () => {
		// The medium tier's header, as the export writes it.
		const bytes = header('VP8 ', [0x30, 0xcc, 0xa4, 0x9d, 0x01, 0x2a, 0x00, 0x20, 0x20, 0x20]);
		expect(webpSize(bytes)).toEqual({ width: 8192, height: 8224 });
	});

	it('reads a lossless picture', () => {
		const bits = (1024 - 1) | ((2080 - 1) << 14);
		const body = [0x2f, bits & 255, (bits >> 8) & 255, (bits >> 16) & 255, bits >>> 24];
		expect(webpSize(header('VP8L', body))).toEqual({ width: 1024, height: 2080 });
	});

	it('reads an extended picture', () => {
		const body = [0, 0, 0, 0, 0xff, 0x0f, 0, 0x1f, 0x08, 0];
		expect(webpSize(header('VP8X', body))).toEqual({ width: 4096, height: 2080 });
	});

	it('refuses another file', () => {
		expect(() => webpSize(new Uint8Array(30))).toThrow();
	});
});

/** A tier of 2048 as a blob, and the crops asked of the decoder. */
function stubTier(refuseResize = false) {
	const lossy = header('VP8 ', [0, 0, 0, 0x9d, 0x01, 0x2a, 0x00, 0x08, 0x20, 0x08]);
	const blob = new Blob([lossy.slice()]);
	const crops: { sy: number; sh: number; options: ImageBitmapOptions }[] = [];
	const closed: number[] = [];
	vi.stubGlobal(
		'createImageBitmap',
		async (
			_blob: Blob,
			_sx: number,
			sy: number,
			_sw: number,
			sh: number,
			options: ImageBitmapOptions
		) => {
			if (refuseResize && options.resizeWidth) throw new TypeError('no resize');
			crops.push({ sy, sh, options });
			return { width: options.resizeWidth ?? 2048, close: () => closed.push(sy) };
		}
	);
	return { blob, crops, closed };
}

describe('decodeHalf', () => {
	it('crops the rows of the file before the flip', async () => {
		const { blob, crops } = stubTier();
		await decodeStack(blob, true);
		expect(crops.map(({ sy, sh }) => [sy, sh])).toEqual([
			[0, 1024],
			[1056, 1024]
		]);
		expect(crops.every(({ options }) => options.imageOrientation === 'flipY')).toBe(true);
	});

	it('decodes only the opacity where no heights are asked for', async () => {
		const { blob, crops } = stubTier();
		const halves = await decodeStack(blob, false);
		expect(crops).toHaveLength(1);
		expect(halves.height).toBeUndefined();
	});

	it('shrinks the half as it decodes it', async () => {
		const { blob, crops } = stubTier();
		await decodeHalf(blob, false, { width: 512 });
		expect(crops[0].options).toMatchObject({ resizeWidth: 512, resizeHeight: 256 });
		expect(crops[0].options.imageOrientation).toBeUndefined();
	});

	it('decodes the half whole where the browser refuses the resize', async () => {
		const { blob, crops } = stubTier(true);
		const half = await decodeHalf(blob, false, { width: 512 });
		expect(half.width).toBe(2048);
		expect(crops[0].options.resizeWidth).toBeUndefined();
	});
});

describe('coverPixels', () => {
	it('turns grey opacity into the alpha of white', () => {
		const data = new Uint8ClampedArray([0, 0, 0, 255, 128, 128, 128, 255, 255, 255, 255, 255]);
		coverPixels(data);
		expect([...data]).toEqual([255, 255, 255, 0, 255, 255, 255, 128, 255, 255, 255, 255]);
	});
});

/** A cloud layer as the bundle mounts it: the stacked set's grey tier with
 *  `heightKm`, the older set's RGBA without. */
function node(heightKm?: number): CloudNode {
	const map = new Texture();
	if (heightKm) map.format = RedFormat;
	const mounted = mountCloudSphere(new Mesh(), 1, map);
	mounted.heightKm = heightKm;
	return mounted;
}

describe('cloudTileKind', () => {
	it('keeps the square tiles of the older set', () => {
		expect(cloudTileKind(node(), true)).toBe(CLOUD_TILES);
	});

	it('holds the height plane only when asked', () => {
		const stacked = node(20);
		expect(cloudTileKind(stacked, false)).not.toBe(CLOUD_TILES);
		expect(cloudTileKind(stacked, false).heights).toBeFalsy();
		expect(cloudTileKind(stacked, true).heights).toBe(true);
	});
});

describe('cloudTopKm', () => {
	/** A chain that draws a window, with a store that holds heights or not. */
	const drawing = (heights: boolean, stale = 0): TileChain => {
		const chain = createChain(CLOUD_TILES);
		chain.uniforms.window.value[0] = new Vector4(0, 0, 0, 1);
		chain.store = {
			heights: heights ? {} : undefined,
			stale: new Set(Array(stale).keys())
		} as TileChain['store'];
		return chain;
	};

	it('is 0 for a bundle without heights', () => {
		expect(cloudTopKm(node())).toBe(0);
	});

	it('waits for the height of the tier', () => {
		const stacked = node(20);
		expect(cloudTopKm(stacked)).toBe(0);
		stacked.tops = new WebGLRenderTarget(1, 1);
		expect(cloudTopKm(stacked)).toBe(20);
	});

	it('waits for tiles that hold heights where windows are drawn', () => {
		const stacked = node(20);
		stacked.tops = new WebGLRenderTarget(1, 1);
		stacked.tileChain = drawing(false);
		expect(cloudTopKm(stacked)).toBe(0);
		stacked.tileChain = drawing(true, 3);
		expect(cloudTopKm(stacked)).toBe(0);
		stacked.tileChain = drawing(true);
		expect(cloudTopKm(stacked)).toBe(20);
	});

	it('does not wait for a chain that draws no window', () => {
		const stacked = node(20);
		stacked.tops = new WebGLRenderTarget(1, 1);
		stacked.tileChain = createChain(CLOUD_TILES);
		expect(cloudTopKm(stacked)).toBe(20);
	});
});

describe("a host's cloud picture over a bundle with heights", () => {
	it('is read as colour and opacity, and gives no heights', () => {
		const stacked = node(20);
		stacked.tops = new WebGLRenderTarget(1, 1);
		expect(cloudTierGrey(stacked)).toBe(1);
		// As `applyClouds` does: the host's RGBA picture replaces the tier.
		stacked.material.map = new Texture();
		stacked.availableTiers = [];
		expect(cloudTierGrey(stacked)).toBe(0);
		expect(cloudTopKm(stacked)).toBe(0);
	});
});
