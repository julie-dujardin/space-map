import type { NumericScale } from '#lib/fetch/surface-maps.ts';
import { rampRange } from '#lib/scene/objects/surface/colour-ramp.ts';

export interface Tick {
	value: number;
	/** Place on the ramp, from 0 to 1. */
	at: number;
}

/** Part of the ramp that a label needs to itself. */
const LABEL_PART = 0.17;

/** The two ends of `scale`, and the round values between them that have room. */
export function scaleTicks(scale: NumericScale): Tick[] {
	const [low, high] = rampRange(scale);
	const span = high - low;
	const decade = 10 ** Math.floor(Math.log10(span));
	const step = [0.2, 0.5, 1, 2, 5].map((part) => part * decade).find((s) => span / s <= 4) ?? span;
	const middle: Tick[] = [];
	for (let n = Math.ceil(low / step); n * step < high; n++) {
		// A float step leaves 0.6000000000000001.
		const value = Number((n * step).toPrecision(6));
		const at = (value - low) / span;
		if (at > LABEL_PART && at < 1 - LABEL_PART) middle.push({ value, at });
	}
	return [{ value: low, at: 0 }, ...middle, { value: high, at: 1 }];
}
