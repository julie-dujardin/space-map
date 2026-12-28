import { MeshStandardMaterial, RedFormat, RGFormat, TextureLoader, type DataTexture } from 'three';
import { afterEach, expect, it, vi } from 'vitest';
import type { BodyObjects } from '#lib/scene/types.ts';
import { renderedSeatAt } from '#lib/scene/position/rendered-surface.ts';
import {
	attachDisplacementMap,
	bilinearHeightTexel,
	mipChain,
	swapDisplacementTier,
	type DisplacementMeta
} from './displacement';

vi.mock('#lib/fetch/objects/object-data.ts', () => ({
	fetchObjectDetail: async () => ({ global: {} })
}));

/** Four columns and two rows of grey and alpha, north row first. */
const PIXELS = [
	[200, 255],
	[37, 0],
	[42, 0],
	[200, 255],
	[100, 255],
	[41, 0],
	[36, 0],
	[100, 255]
];

function stubTier(): void {
	const data = Uint8ClampedArray.from(PIXELS.flatMap(([grey, alpha]) => [grey, grey, grey, alpha]));
	vi.stubGlobal('fetch', async () => new Response(new Blob()));
	vi.stubGlobal('createImageBitmap', async () => ({ width: 4, height: 2, close: () => {} }));
	vi.stubGlobal('document', {
		hidden: true,
		createElement: () => ({
			getContext: () => ({ drawImage: () => {}, getImageData: () => ({ data }) })
		})
	});
}

const plain: DisplacementMeta = {
	id: 'naif-901_displacement',
	scale_km: 25.5,
	bias_km: -4,
	absolute_radius: false
} as DisplacementMeta;
const gappy: DisplacementMeta = { ...plain, null_km: 0 };

afterEach(() => vi.unstubAllGlobals());

it('averages the height and the mapped part of each pixel on its own', () => {
	const chain = mipChain(Float32Array.of(4, 1, 1, 0, 6, 1, 1, 0, 2, 1, 1, 0, 8, 1, 1, 0), 4, 2);
	expect(chain.map(({ data }) => [...(data as Float32Array)])).toEqual([
		[4, 1, 1, 0, 6, 1, 1, 0, 2, 1, 1, 0, 8, 1, 1, 0],
		[2, 0.5, 4, 0.5],
		[3, 0.5]
	]);
});

it('halves a map of one channel by the mean of its pixels', () => {
	const chain = mipChain(Float32Array.of(0, 2, 4, 6, 8, 10, 12, 14), 4, 2);
	expect(chain.map(({ data }) => [...(data as Float32Array)])).toEqual([
		[0, 2, 4, 6, 8, 10, 12, 14],
		[5, 9],
		[7]
	]);
});

it('reads the height alone from a map of two channels', () => {
	const one = Float32Array.of(1, 2, 3, 4);
	const two = Float32Array.of(1, 9, 2, 9, 3, 9, 4, 9);
	for (const [x, y] of [
		[0.25, 0.5],
		[-0.5, 0],
		[1.5, 1.5]
	]) {
		expect(bilinearHeightTexel(two, 2, 2, x, y)).toBe(bilinearHeightTexel(one, 2, 2, x, y));
	}
});

it('keeps one channel for a map without unmapped ground', async () => {
	stubTier();
	const bo = {
		displacementMeta: plain,
		mesh: { material: new MeshStandardMaterial() },
		displacementMap: {},
		displacementTier: 'low'
	} as unknown as BodyObjects;
	await swapDisplacementTier(bo, 'medium');
	const map = bo.displacementMap as DataTexture;
	expect(map.format).toBe(RedFormat);
	expect(map.userData).toEqual({});
	expect([...(map.image.data as Uint8Array)]).toEqual([100, 41, 36, 100, 200, 37, 42, 200]);
});

it('stands the mesh and a seat at one height on unmapped ground', async () => {
	stubTier();
	const material = new MeshStandardMaterial();
	const map = (await attachDisplacementMap(
		material,
		gappy,
		'low',
		new TextureLoader(),
		1,
		1
	)) as DataTexture;
	expect(map.format).toBe(RGFormat);
	// 0 km is 40 of 255 in this coding.
	expect(map.userData.nullTexel).toBeCloseTo(40 / 255, 12);
	expect([...(map.image.data as Uint8Array)]).toEqual([
		100, 255, 40, 0, 40, 0, 100, 255, 200, 255, 40, 0, 40, 0, 200, 255
	]);

	const vertexKm = map.userData.nullTexel * material.displacementScale + material.displacementBias;
	expect(vertexKm).toBeCloseTo(0, 6);
	const bo = {
		displacementMeta: gappy,
		displacementMap: map,
		currentSegments: 360
	} as unknown as BodyObjects;
	const seat = () => renderedSeatAt(bo, 'naif-901', 606, 0, 0);
	await vi.waitFor(() => expect(seat()).not.toBeNull());
	expect(seat()!.pointKm[0]).toBeCloseTo(606 + vertexKm, 6);
});
