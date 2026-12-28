/** The colours of a relief layer: heights through the stops of its scale. */

import type { HeightDatum, MapScale, NumericScale } from '#lib/fetch/surface-maps.ts';

/** Colours in a baked ramp. */
export const RAMP_SIZE = 1024;

/** The sRGB byte of the grey of ground without a value, as the export draws it
 *  in the maps of values. */
export const NO_DATA_GREY = 0x48;

export function isNumeric(scale: MapScale | undefined): scale is NumericScale {
	return !!scale && 'stops' in scale;
}

/** The value of each end of a scale. */
export function rampRange({ stops }: NumericScale): [low: number, high: number] {
	return [stops[0][0], stops[stops.length - 1][0]];
}

/** Where `value` is on the ramp of `scale`, from 0 at its low end to 1. */
export function rampPlace(scale: NumericScale, value: number): number {
	const along = scale.log ? Math.log : (v: number) => v;
	const [low, high] = rampRange(scale).map(along);
	return (along(value) - low) / (high - low);
}

/** The two terms of the radius of `datum` in km at a planetocentric latitude,
 *  `radius / sqrt(1 + bulge · sin²)`. With no datum the radius is 0. */
export function datumTerms(datum: HeightDatum | undefined): [radius: number, bulge: number] {
	if (!datum) return [0, 0];
	const { equatorial_radius_km: equator, polar_radius_km: pole } = datum;
	return [equator, (equator / pole) ** 2 - 1];
}

function bytesOf(hex: string): [number, number, number] {
	const n = parseInt(hex.slice(1), 16);
	return [n >> 16, (n >> 8) & 255, n & 255];
}

/** The sRGB bytes of `value`: linear between two stops, flat past the ends. */
export function rampColour({ stops }: NumericScale, value: number): [number, number, number] {
	const above = stops.findIndex(([at]) => at >= value);
	if (above === 0) return bytesOf(stops[0][1]);
	if (above < 0) return bytesOf(stops[stops.length - 1][1]);
	const [from, low] = stops[above - 1];
	const [to, high] = stops[above];
	const part = (value - from) / (to - from);
	const a = bytesOf(low);
	const b = bytesOf(high);
	return [0, 1, 2].map((i) => Math.round(a[i] + (b[i] - a[i]) * part)) as [number, number, number];
}

const baked = new WeakMap<NumericScale, Uint8Array<ArrayBuffer>>();

/** RGBA bytes of the ramp, its first and last colours on the ends of the
 *  scale. All readers of one scale share them. */
export function bakeRamp(scale: NumericScale): Uint8Array<ArrayBuffer> {
	const held = baked.get(scale);
	if (held) return held;
	const [low, high] = rampRange(scale);
	const out = new Uint8Array(RAMP_SIZE * 4);
	for (let i = 0; i < RAMP_SIZE; i++) {
		out.set(rampColour(scale, low + ((high - low) * i) / (RAMP_SIZE - 1)), i * 4);
		out[i * 4 + 3] = 255;
	}
	baked.set(scale, out);
	return out;
}
