/** A relief layer as a picture: heights of the body, in the colours of its scale. */

import type { NumericScale } from '#lib/fetch/surface-maps.ts';
import { RAMP_SIZE, bakeRamp, rampRange } from '#lib/scene/objects/surface/colour-ramp.ts';
import { loadHeightTile } from '#lib/scene/relief/client.ts';
import type { TilesBlock } from '#lib/scene/types.ts';

/** The scale that colours a picture of heights, and its heights: a value from
 *  0 to 1 is `bias_km + scale_km · value`. */
export interface ReliefColours {
	scale: NumericScale;
	scale_km: number;
	bias_km: number;
}

/** The colours of the tiles of a picture. Their values have their own range. */
export function tileColours(picture: ReliefColours, tiles: TilesBlock): ReliefColours {
	const { scale_km = picture.scale_km, bias_km = picture.bias_km } = tiles;
	return { scale: picture.scale, scale_km, bias_km };
}

/** The byte in a baked ramp of the colour of `value`, from 0 to 1. */
function rampIndex({ scale, scale_km, bias_km }: ReliefColours): (value: number) => number {
	const [low, high] = rampRange(scale);
	const gain = (scale_km / (high - low)) * (RAMP_SIZE - 1);
	const offset = ((bias_km - low) / (high - low)) * (RAMP_SIZE - 1);
	return (value) => Math.round(Math.min(Math.max(value * gain + offset, 0), RAMP_SIZE - 1)) * 4;
}

/** Turn grey heights into their colours, in place, RGBA. */
export function reliefPixels(colours: ReliefColours): (data: Uint8ClampedArray) => void {
	const ramp = bakeRamp(colours.scale);
	const index = rampIndex(colours);
	const byGrey = Uint8Array.from(
		{ length: 256 * 4 },
		(_, i) => ramp[index((i >> 2) / 255) + (i & 3)]
	);
	return (data) => {
		for (let i = 0; i < data.length; i += 4) {
			const at = data[i] * 4;
			data[i] = byGrey[at];
			data[i + 1] = byGrey[at + 1];
			data[i + 2] = byGrey[at + 2];
		}
	};
}

/** RGBA bytes of a tile of 16-bit steps, north row first. `heights` has its
 *  south row first. */
export function reliefTilePixels(
	heights: ArrayLike<number>,
	size: number,
	colours: ReliefColours
): Uint8ClampedArray<ArrayBuffer> {
	const ramp = bakeRamp(colours.scale);
	const index = rampIndex(colours);
	const out = new Uint8ClampedArray(size * size * 4);
	for (let row = 0, dst = 0; row < size; row++) {
		let src = (size - 1 - row) * size;
		for (let x = 0; x < size; x++, src++, dst += 4) {
			const at = index(heights[src] / 65535);
			for (let c = 0; c < 4; c++) out[dst + c] = ramp[at + c];
		}
	}
	return out;
}

/** The height tile at `url` in the colours of its scale. */
export async function reliefTile(
	url: string,
	colours: ReliefColours,
	signal: AbortSignal
): Promise<ImageBitmap> {
	const { heights, size } = await loadHeightTile(url, true, signal);
	return createImageBitmap(new ImageData(reliefTilePixels(heights, size, colours), size, size));
}
