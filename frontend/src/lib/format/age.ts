/** Times in words: the length of one ("4.6 billion years"), as of an age, and
 *  the date of an event ("4.6 billion years ago"). A card and a chart have room
 *  for the geologists' symbols only ("4.6 Ga"). */

import * as m from '#lib/paraglide/messages.js';
import type { Measurement } from '#lib/fetch/objects/object-data.ts';
import {
	countedParts,
	countedReading,
	formatBound,
	formatCatalogueQuantity,
	formatLowerBound,
	formatSpan,
	isolatedQuantity,
	sigFigures,
	type PartsOf
} from './quantities';
import type { Reading } from './readings';

const SYMBOLS = [
	[1e9, m.symbol_gigaannum],
	[1e6, m.symbol_megaannum],
	[1e3, m.symbol_kiloannum],
	[1, m.symbol_annum]
] as const;

const LENGTH = { words: m.spelled_years, symbols: SYMBOLS };
const AGO = { words: m.ago_years, symbols: SYMBOLS };
/** The date of an event with an upper limit. */
const AGO_UNDER = { words: m.ago_under_years, symbols: SYMBOLS };

/** Years on the axis of a chart. */
export const ageParts: PartsOf = (years) => countedParts(years, LENGTH);

/** Years in a unit of the papers. */
export const PAPER_YEARS = { Gyr: 1e9, Myr: 1e6 };

/** A time whose figures the caller writes, each in years times `factor`:
 *  its length, or with `ago` the date of an event. `years` sets the scale and
 *  the plural. */
export function timeReading(
	years: number,
	figures: (factor: number) => string,
	{ ago, card }: { ago?: boolean; card?: boolean } = {}
): Reading {
	return countedReading(Number(years.toPrecision(3)), figures, ago ? AGO : LENGTH, { card });
}

/** The length of a time in years, at three figures. */
export function yearsReading(years: number, options?: { card?: boolean }): Reading {
	return timeReading(years, (factor) => sigFigures(years * factor), options);
}

/** "600 (250–1,000) million years ago", "Less than 100 million years ago":
 *  the date of an event from a measurement in years, with its range at the
 *  scale of its value. */
export function spellAgo({ value, range, upper_limit }: Measurement): string {
	const figures = (factor: number) => {
		const parts = (years: number) => ({ value: sigFigures(years * factor), unit: '' });
		const shown = parts(value).value;
		if (!range || upper_limit) return shown;
		return `${shown} (${formatSpan(parts(range[0]), parts(range[1]))})`;
	};
	return countedReading(Number(value.toPrecision(3)), figures, upper_limit ? AGO_UNDER : AGO).value;
}

/** An age in Ga as a paper prints it. A range has no value. A limit has one
 *  bound and no value. */
export interface PrintedAge {
	value: number | null;
	lower: number | null;
	upper: number | null;
}

/** Significant figures a float32 column holds. */
const FLOAT32_DIGITS = 7;

/** "228 (220–238) million years", "7–10 billion years", "> 5 billion years":
 *  a star's age at the scale of its value, else of its upper bound, with the
 *  decimals of the paper. Null with no figure. */
export function printedAge(age: PrintedAge, options?: { card?: boolean }): Reading | null {
	const leading = age.value ?? age.upper ?? age.lower;
	if (leading === null) return null;
	const printed = (figure: number) => Number(figure.toPrecision(FLOAT32_DIGITS));
	const figures = (factor: number): string => {
		const at = (ga: number | null) => (ga === null ? null : printed(ga * 1e9 * factor));
		const [value, lower, upper] = [at(age.value), at(age.lower), at(age.upper)];
		const quantity = (figure: number) => ({ value: sigFigures(figure), unit: '' });
		if (value !== null) {
			const [above, below] =
				lower === null || upper === null
					? [null, null]
					: [printed(upper - value), printed(value - lower)];
			return formatCatalogueQuantity(value, above, below, '');
		}
		if (lower !== null && upper !== null) return formatSpan(quantity(lower), quantity(upper));
		return lower === null
			? formatBound(isolatedQuantity(quantity(upper!)))
			: formatLowerBound(isolatedQuantity(quantity(lower)));
	};
	return timeReading(leading * 1e9, figures, options);
}
