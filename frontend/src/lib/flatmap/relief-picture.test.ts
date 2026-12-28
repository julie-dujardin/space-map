import { describe, expect, it } from 'vitest';
import { MAP, NORTH, SOUTH } from '#lib/scene/lod/tile-window.ts';
import { reliefPixels, reliefTilePixels } from './relief-picture';

const scale = {
	stops: [
		[0, '#000000'],
		[10, '#ff0000']
	]
} as const;

it('colours the grey of a whole-body picture by its height', () => {
	const pixels = new Uint8ClampedArray([0, 0, 0, 255, 255, 255, 255, 255]);
	reliefPixels({ scale, scale_km: 20, bias_km: -10 })(pixels, 2, 1, 0);
	expect([...pixels]).toEqual([0, 0, 0, 255, 255, 0, 0, 255]);
});

it('puts the north row of a height tile first', () => {
	const south = [0, 0];
	const north = [65535, 65535];
	const pixels = reliefTilePixels([...south, ...north], 2, {
		colours: { scale, scale_km: 10, bias_km: 0 },
		chart: MAP,
		level: 0,
		x: 0,
		y: 0
	});
	expect([...pixels.slice(0, 4)]).toEqual([255, 0, 0, 255]);
	expect([...pixels.slice(8, 12)]).toEqual([0, 0, 0, 255]);
});

describe('unmapped ground', () => {
	const colours = { scale, scale_km: 10, bias_km: 0, null_km: 0 };

	it('is grey in a whole-body picture, by its part of a pixel', () => {
		const pixels = new Uint8ClampedArray([0, 0, 0, 0, 255, 255, 255, 255, 255, 255, 255, 51]);
		reliefPixels(colours)(pixels, 3, 1, 0);
		// A fifth of the way from the grey, 72, to the red of 10 km.
		expect([...pixels]).toEqual([72, 72, 72, 255, 255, 0, 0, 255, 109, 58, 58, 255]);
	});

	it('is grey in a tile', () => {
		const tile = { colours, chart: MAP, level: 0, x: 0, y: 0 } as const;
		const pixels = reliefTilePixels([NaN, 65535, 0, NaN], 2, tile);
		expect([...pixels.slice(0, 8)]).toEqual([0, 0, 0, 255, 72, 72, 72, 255]);
		expect([...pixels.slice(8)]).toEqual([72, 72, 72, 255, 255, 0, 0, 255]);
	});
});

describe('heights from the ellipsoid of a datum', () => {
	const datum = { equatorial_radius_km: 482, polar_radius_km: 446 };
	const colours = {
		scale: {
			stops: [
				[-10, '#000000'],
				[0, '#808080'],
				[10, '#ffffff']
			]
		},
		scale_km: 50,
		bias_km: 440,
		datum
	} as const;
	/** The value from 0 to 1 that puts the ground on the ellipsoid. */
	const onEllipsoid = (sinLat: number) => {
		const { equatorial_radius_km: a, polar_radius_km: c } = datum;
		const radius = (a * c) / Math.hypot(c * Math.sqrt(1 - sinLat ** 2), a * sinLat);
		return (radius - colours.bias_km) / colours.scale_km;
	};
	const reds = (pixels: Uint8ClampedArray) => [...pixels].filter((_, i) => i % 4 === 0);

	it('colours the equator and the poles of a perfect ellipsoid as zero', () => {
		const height = 64;
		const data = Uint8ClampedArray.from({ length: height * 4 }, (_, i) =>
			i % 4 === 3
				? 255
				: Math.round(onEllipsoid(Math.cos((Math.PI * ((i >> 2) + 0.5)) / height)) * 255)
		);
		// Two strips, as a large picture is painted.
		const paint = reliefPixels(colours);
		paint(data.subarray(0, 80), 1, height, 0);
		paint(data.subarray(80), 1, height, 20);
		// Half a step of the 8 bits is 0.1 km.
		for (const red of reds(data)) expect(Math.abs(red - 128)).toBeLessThanOrEqual(2);
	});

	it.each([
		['the map', MAP, 1, 3, 0],
		['the north cap', NORTH, 2, 1, 0],
		['the south cap', SOUTH, 2, 0, 1]
	] as const)('colours a tile of %s as zero', (_, chart, level, x, y) => {
		const size = 16;
		const heights = Array.from({ length: size * size }, (_, i) => {
			const row = size - 1 - Math.floor(i / size);
			const down = (y + (row + 0.5) / size) / 2;
			if (chart === MAP) return onEllipsoid(Math.cos(Math.PI * down)) * 65535;
			const across = (x + ((i % size) + 0.5) / size) / 2;
			// The sides of a cap touch latitude 45°.
			const colatitude =
				2 * Math.atan(2 * Math.tan(Math.PI / 8) * Math.hypot(across - 0.5, down - 0.5));
			return onEllipsoid(Math.cos(colatitude)) * 65535;
		});
		const pixels = reliefTilePixels(heights, size, { colours, chart, level, x, y });
		for (const red of reds(pixels)) expect(Math.abs(red - 128)).toBeLessThanOrEqual(1);
	});
});
