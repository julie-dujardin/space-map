import { expect, it } from 'vitest';
import { reliefPixels, reliefTilePixels } from './relief-picture';

const scale = {
	stops: [
		[0, '#000000'],
		[10, '#ff0000']
	]
} as const;

it('colours the grey of a whole-body picture by its height', () => {
	const pixels = new Uint8ClampedArray([0, 0, 0, 255, 255, 255, 255, 255]);
	reliefPixels({ scale, scale_km: 20, bias_km: -10 })(pixels);
	expect([...pixels]).toEqual([0, 0, 0, 255, 255, 0, 0, 255]);
});

it('puts the north row of a height tile first', () => {
	const south = [0, 0];
	const north = [65535, 65535];
	const pixels = reliefTilePixels([...south, ...north], 2, { scale, scale_km: 10, bias_km: 0 });
	expect([...pixels.slice(0, 4)]).toEqual([255, 0, 0, 255]);
	expect([...pixels.slice(8, 12)]).toEqual([0, 0, 0, 255]);
});
