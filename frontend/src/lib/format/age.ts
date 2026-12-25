/** Times in words: the length of one ("4.6 billion years"), as of an age, and
 *  the date of an event ("4.6 billion years ago"). A card and a chart have room
 *  for the geologists' symbols only ("4.6 Ga"). */

import * as m from '#lib/paraglide/messages.js';
import type { Measurement } from '#lib/fetch/objects/object-data.ts';
import { ltrIsolate } from './bidi';
import {
	formatBound,
	formatCatalogueQuantity,
	formatLowerBound,
	formatSpan,
	isolatedQuantity,
	sigFigures,
	type PartsOf
} from './quantities';
import type { Reading } from './readings';

/** `count` sets the plural. */
type Words = (inputs: { value: string; count: number }) => string;

interface Scale {
	years: number;
	symbol: () => string;
	length: Words;
	ago: Words;
	/** The date of an event with an upper limit. */
	agoUnder: Words;
}

const SCALES = {
	Gyr: {
		years: 1e9,
		symbol: m.symbol_gigaannum,
		length: m.spelled_billion_years,
		ago: m.ago_billion_years,
		agoUnder: m.ago_under_billion_years
	},
	Myr: {
		years: 1e6,
		symbol: m.symbol_megaannum,
		length: m.spelled_million_years,
		ago: m.ago_million_years,
		agoUnder: m.ago_under_million_years
	},
	yr: {
		years: 1,
		symbol: m.symbol_annum,
		length: m.spelled_years,
		ago: m.ago_years,
		agoUnder: m.ago_under_years
	}
} satisfies Record<string, Scale>;

type TimeUnit = keyof typeof SCALES;

/** The unit of `years` at the three figures that a row shows, so 999.6
 *  million years read 1 billion. */
function unitOf(years: number): TimeUnit {
	const shown = Number(years.toPrecision(3));
	if (shown >= SCALES.Gyr.years) return 'Gyr';
	return shown >= SCALES.Myr.years ? 'Myr' : 'yr';
}

/** Years on the scale of a chart, which writes thousands as "ka". */
export const ageParts: PartsOf = (years) => {
	const unit = unitOf(years);
	const shown = Number(years.toPrecision(3));
	if (unit === 'yr' && shown >= 1e3) {
		return { value: sigFigures(years / 1e3), unit: m.symbol_kiloannum() };
	}
	const scale = SCALES[unit];
	return { value: sigFigures(years / scale.years), unit: scale.symbol() };
};

interface TimeWords {
	unit: TimeUnit;
	/** The figure that sets the plural, in `unit`. */
	count: number;
	/** The date of an event, not the length of a time. */
	ago?: boolean;
	card?: boolean;
}

/** A time whose figures the caller writes, with its bounds, in a unit that
 *  `figures` takes. A `card` has the symbol, and the words in its tooltip. */
export function timeReading(
	figures: (unit: string) => string,
	{ unit, count, ago, card }: TimeWords
): Reading {
	const { symbol, length, ago: date } = SCALES[unit];
	const words = (ago ? date : length)({ value: ltrIsolate(figures('')), count });
	return card ? { value: figures(symbol()), tooltip: words } : { value: words };
}

/** The length of a time in years, at three figures. */
export function yearsReading(years: number, { card }: { card?: boolean } = {}): Reading {
	const unit = unitOf(years);
	const count = Number((years / SCALES[unit].years).toPrecision(3));
	return timeReading((symbol) => isolatedQuantity({ value: sigFigures(count), unit: symbol }), {
		unit,
		count,
		card
	});
}

/** "600 (250–1,000) million years ago", "Less than 100 million years ago":
 *  the date of an event from a measurement in years, with its range at the
 *  scale of its value. */
export function spellAgo({ value, range, upper_limit }: Measurement): string {
	const scale = SCALES[unitOf(value)];
	const figure = (years: number) => sigFigures(years / scale.years);
	const count = Number((value / scale.years).toPrecision(3));
	if (upper_limit) return scale.agoUnder({ value: ltrIsolate(figure(value)), count });
	const text = range ? `${figure(value)} (${figure(range[0])}–${figure(range[1])})` : figure(value);
	return scale.ago({ value: ltrIsolate(text), count });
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
export function printedAge(age: PrintedAge, { card }: { card?: boolean } = {}): Reading | null {
	const leading = age.value ?? age.upper ?? age.lower;
	if (leading === null) return null;
	const unit = unitOf(leading * 1e9);
	const printed = (figure: number) => Number(figure.toPrecision(FLOAT32_DIGITS));
	const at = (ga: number | null) => (ga === null ? null : printed((ga * 1e9) / SCALES[unit].years));
	const [value, lower, upper] = [at(age.value), at(age.lower), at(age.upper)];
	const figures = (symbol: string): string => {
		const quantity = (figure: number) => ({ value: sigFigures(figure), unit: symbol });
		if (value !== null) {
			const [above, below] =
				lower === null || upper === null
					? [null, null]
					: [printed(upper - value), printed(value - lower)];
			return formatCatalogueQuantity(value, above, below, symbol);
		}
		if (lower !== null && upper !== null) return formatSpan(quantity(lower), quantity(upper));
		return lower === null
			? formatBound(isolatedQuantity(quantity(upper!)))
			: formatLowerBound(isolatedQuantity(quantity(lower)));
	};
	return timeReading(figures, { unit, count: at(leading)!, card });
}
