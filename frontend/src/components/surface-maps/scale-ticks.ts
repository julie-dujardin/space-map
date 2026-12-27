import type { NumericScale } from '#lib/fetch/surface-maps.ts';
import { rampPlace, rampRange } from '#lib/scene/objects/surface/colour-ramp.ts';

export interface Tick {
	value: number;
	/** Place on the ramp, from 0 to 1. */
	at: number;
}

/** Part of the ramp that a label needs to itself. */
const LABEL_PART = 0.17;
/** Part of the narrowest ramp, the phone's, under one digit. */
const DIGIT_PART = 0.04;

/** Part of the narrowest ramp under the label of `value`. */
function widthOf(value: number): number {
	const text = String(value);
	// A sign or a point is half as wide as a digit.
	return (DIGIT_PART * (text.length + text.replace(/\D/g, '').length)) / 2;
}

/** The powers of ten from `low` to `high`. */
function decades(low: number, high: number): number[] {
	const values = [];
	for (let n = Math.ceil(Math.log10(low)); 10 ** n < high; n++) values.push(10 ** n);
	return values;
}

/** The multiples of a round step from `low` to `high`. */
function evenSteps(low: number, high: number): number[] {
	const span = high - low;
	const decade = 10 ** Math.floor(Math.log10(span));
	const step = [0.2, 0.5, 1, 2, 5].map((part) => part * decade).find((s) => span / s <= 4) ?? span;
	const values = [];
	for (let n = Math.ceil(low / step); n * step < high; n++) {
		// A float step leaves 0.6000000000000001.
		values.push(Number((n * step).toPrecision(6)));
	}
	return values;
}

/** The two ends of `scale`, and the round values between them that have room. */
export function scaleTicks(scale: NumericScale): Tick[] {
	const [low, high] = rampRange(scale);
	const middle = (scale.log ? decades : evenSteps)(low, high)
		.map((value) => ({ value, at: rampPlace(scale, value) }))
		.filter(({ value, at }) => {
			const half = widthOf(value) / 2;
			return (
				at > Math.max(LABEL_PART, widthOf(low) + half) &&
				at < 1 - Math.max(LABEL_PART, widthOf(high) + half)
			);
		});
	return [{ value: low, at: 0 }, ...middle, { value: high, at: 1 }];
}
