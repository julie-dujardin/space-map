/** A value that a paper gives, as the paper prints it: with its bounds, as a
 *  range, or as a limit. */

import type { BoundedValue } from '#lib/fetch/extrasolar/galaxies.ts';
import type { PublishedValue } from '#lib/fetch/objects/object-data.ts';
import {
	formatAtLeast,
	formatBound,
	formatMeasuredQuantity,
	formatSpan,
	fractionDigits,
	isolatedQuantity,
	powerOfTen,
	scientificNotation,
	sigFigures,
	type Parts
} from './quantities';

/** Significant figures of a power of ten that has no bounds. */
const POWER_DIGITS = 3;

/** How a quantity is written: one figure of it, and a value with its bounds. */
export interface Quantity {
	figure(value: number): Parts;
	reading(value: BoundedValue): string;
}

/** A product or a difference of published figures, without its float residue. */
function exact(value: number): number {
	return Number(value.toPrecision(12));
}

/** A value at the decimals that its paper prints, in the paper's unit. With
 *  `power`, as multiples of the power of ten of the value. `unit` can be
 *  another than the paper's, which `factor` converts to. */
export function published(
	unit: string,
	{ power = false, factor = 1 }: { power?: boolean; factor?: number } = {}
): Quantity {
	const figure = (value: number): Parts => ({
		value: power ? scientificNotation(value * factor, POWER_DIGITS) : sigFigures(value * factor),
		unit
	});
	return {
		figure,
		reading: (paper) => {
			const { lower, upper } = paper;
			if (lower === null || upper === null) return isolatedQuantity(figure(paper.value));
			const value = exact(paper.value * factor);
			const exponent = power ? powerOfTen(value, POWER_DIGITS) : undefined;
			const scale = 10 ** -(exponent ?? 0);
			const upperError = exact(upper * factor - value);
			const lowerError = exact(value - lower * factor);
			const decimals = [value, upperError, lowerError].map((n) => fractionDigits(exact(n * scale)));
			return formatMeasuredQuantity({
				value,
				upperError,
				lowerError,
				unit,
				power: exponent,
				publishedDecimals: Math.max(...decimals)
			});
		}
	};
}

/** A published value in a given quantity. */
export type Written = (quantity: Quantity) => string;

/** How a published value is written: a value with its bounds, a range, or a
 *  limit. Null for one with neither a value nor a bound. */
export function written({ value, lower, upper }: PublishedValue): Written | null {
	if (value !== undefined) {
		return (quantity) => quantity.reading({ value, lower: lower ?? null, upper: upper ?? null });
	}
	if (lower === undefined) {
		if (upper === undefined) return null;
		return (quantity) => formatBound(isolatedQuantity(quantity.figure(upper)));
	}
	if (upper === undefined) {
		return (quantity) => formatAtLeast(isolatedQuantity(quantity.figure(lower)));
	}
	return (quantity) => formatSpan(quantity.figure(lower), quantity.figure(upper));
}
