/** A relief layer as a picture: heights of the body, in the colours of its scale. */

import type { HeightDatum, NumericScale } from '#lib/fetch/surface-maps.ts';
import {
	MAP,
	chartColumns,
	chartRows,
	chartSinLatitude,
	type Chart
} from '#lib/scene/lod/tile-window.ts';
import {
	NO_DATA_GREY,
	RAMP_SIZE,
	bakeRamp,
	datumTerms,
	rampRange
} from '#lib/scene/objects/surface/colour-ramp.ts';
import { loadHeightTile } from '#lib/scene/relief/client.ts';
import type { TilesBlock } from '#lib/scene/types.ts';

/** The scale that colours a picture of heights, and its heights: a value from
 *  0 to 1 is `bias_km + scale_km · value`, less the radius of `datum`.
 *  `null_km` is there if some of the ground is unmapped, which is grey. */
export interface ReliefColours {
	scale: NumericScale;
	scale_km: number;
	bias_km: number;
	null_km?: number;
	datum?: HeightDatum;
}

/** A tile of a height pyramid: its colours and its place. */
export interface ReliefTile {
	colours: ReliefColours;
	chart: Chart;
	level: number;
	x: number;
	y: number;
}

/** The colours of the tiles of a picture. Their values have their own range. */
export function tileColours(picture: ReliefColours, tiles: TilesBlock): ReliefColours {
	const { scale_km = picture.scale_km, bias_km = picture.bias_km, null_km } = tiles;
	return { ...picture, scale_km, bias_km, null_km };
}

/** Reads a baked ramp: `index` gives the byte of the colour of `value`, from 0
 *  to 1, with the `offset` of its latitude. */
function rampReader({ scale, scale_km, bias_km, datum }: ReliefColours) {
	const [low, high] = rampRange(scale);
	const gain = (scale_km / (high - low)) * (RAMP_SIZE - 1);
	const bias = ((bias_km - low) / (high - low)) * (RAMP_SIZE - 1);
	const [radius, bulge] = datumTerms(datum);
	const drop = (radius / (high - low)) * (RAMP_SIZE - 1);
	return {
		offsetAt: (sinLat: number) => bias - drop / Math.sqrt(1 + bulge * sinLat * sinLat),
		index: (value: number, offset: number) =>
			Math.round(Math.min(Math.max(value * gain + offset, 0), RAMP_SIZE - 1)) * 4
	};
}

/** Turn grey heights into their colours, in place, RGBA. `data` is the strip
 *  from row `top` of a whole-body picture of `width` by `height`. Its alpha is
 *  the part of a pixel that is mapped ground. */
export function reliefPixels(
	colours: ReliefColours
): (data: Uint8ClampedArray, width: number, height: number, top: number) => void {
	const ramp = bakeRamp(colours.scale);
	const { offsetAt, index } = rampReader(colours);
	const byGrey = new Uint16Array(256);
	return (data, width, height, top) => {
		for (let i = 0, y = top; i < data.length; y++) {
			const offset = offsetAt(chartSinLatitude(MAP, 0.5, (y + 0.5) / height));
			for (let grey = 0; grey < 256; grey++) byGrey[grey] = index(grey / 255, offset);
			for (const end = i + width * 4; i < end; i += 4) {
				const at = byGrey[data[i]];
				const known = data[i + 3] / 255;
				for (let c = 0; c < 3; c++) {
					data[i + c] = NO_DATA_GREY + (ramp[at + c] - NO_DATA_GREY) * known;
				}
				data[i + 3] = 255;
			}
		}
	};
}

/** RGBA bytes of a tile of 16-bit steps, north row first. `heights` has its
 *  south row first, and NaN on unmapped ground. */
export function reliefTilePixels(
	heights: ArrayLike<number>,
	size: number,
	{ colours, chart, level, x, y }: ReliefTile
): Uint8ClampedArray<ArrayBuffer> {
	const ramp = bakeRamp(colours.scale);
	const { offsetAt, index } = rampReader(colours);
	const out = new Uint8ClampedArray(size * size * 4);
	const columns = chartColumns(chart, level) * size;
	const rows = chartRows(chart, level) * size;
	const offsetOf = (column: number, row: number) =>
		offsetAt(
			chartSinLatitude(chart, (x * size + column + 0.5) / columns, (y * size + row + 0.5) / rows)
		);
	const oneLatitude = chart === MAP || !colours.datum;
	for (let row = 0, dst = 0; row < size; row++) {
		let src = (size - 1 - row) * size;
		let offset = offsetOf(0, row);
		for (let column = 0; column < size; column++, src++, dst += 4) {
			if (!oneLatitude) offset = offsetOf(column, row);
			if (Number.isNaN(heights[src])) {
				out.fill(NO_DATA_GREY, dst, dst + 3);
				out[dst + 3] = 255;
				continue;
			}
			const at = index(heights[src] / 65535, offset);
			for (let c = 0; c < 4; c++) out[dst + c] = ramp[at + c];
		}
	}
	return out;
}

/** The height tile at `url` in the colours of its scale. */
export async function loadReliefTile(
	url: string,
	tile: ReliefTile,
	signal: AbortSignal
): Promise<ImageBitmap> {
	const nulls = tile.colours.null_km !== undefined;
	const { heights, size } = await loadHeightTile(url, true, nulls, signal);
	return createImageBitmap(new ImageData(reliefTilePixels(heights, size, tile), size, size));
}
