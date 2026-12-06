/** Times before present: geologists' symbols for a row, words for its tooltip. */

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

type Words = (inputs: { value: string }) => string;

/** A scale of an age: years per unit, the symbol of a stat cell ("53 ka"),
 *  and the words of a tooltip ("53 thousand years ago"), of an upper limit
 *  and of a lower limit ("more than 5 billion years ago").
 *  The symbols come from the `symbol_*` messages, so a locale can write its own. */
interface Scale {
	years: number;
	symbol: () => string;
	words: Words;
	under: Words;
	over: Words;
}

const LADDER: readonly Scale[] = [
	{
		years: 1e9,
		symbol: m.symbol_gigaannum,
		words: m.activity_age_billion_years,
		under: m.age_under_billion_years,
		over: m.age_over_billion_years
	},
	{
		years: 1e6,
		symbol: m.symbol_megaannum,
		words: m.activity_age_million_years,
		under: m.age_under_million_years,
		over: m.age_over_million_years
	},
	{
		years: 1e3,
		symbol: m.symbol_kiloannum,
		words: m.activity_age_thousand_years,
		under: m.age_under_thousand_years,
		over: m.age_over_thousand_years
	}
];

/** The scale of `years` at the three figures that the row shows, so 999.6 Ma
 *  reads 1 Ga; undefined under a thousand years. */
function scaleOf(years: number): Scale | undefined {
	const shown = Number(years.toPrecision(3));
	return LADDER.find((scale) => shown >= scale.years);
}

/** Years before present. */
export const ageParts: PartsOf = (years) => {
	const scale = scaleOf(years);
	if (!scale) return { value: sigFigures(years), unit: m.symbol_annum() };
	return { value: sigFigures(years / scale.years), unit: scale.symbol() };
};

/** "600 (250–1,000) million years ago", "Less than 100 million years ago": a
 *  measurement in years, at the scale of `ageParts`, with its range at the
 *  same scale. */
export function spellAge({ value, range, upper_limit }: Measurement): string {
	const scale = scaleOf(value) ?? LADDER[LADDER.length - 1];
	const figure = (years: number) => sigFigures(years / scale.years);
	if (upper_limit) return scale.under({ value: ltrIsolate(figure(value)) });
	const text = range ? `${figure(value)} (${figure(range[0])}–${figure(range[1])})` : figure(value);
	return scale.words({ value: ltrIsolate(text) });
}

/** "Formed 13.28 (11.93–13.50) billion years ago". `figure` is the age and its
 *  bounds as the row writes them, in Ga. A `galaxy` takes its own words, for
 *  grammatical gender. */
export function formedAgo(figure: string, { galaxy }: { galaxy?: boolean } = {}): string {
	const ago = LADDER[0].words({ value: ltrIsolate(figure) });
	return galaxy ? m.age_formed_galaxy({ ago }) : m.age_formed({ ago });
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

/** "228 Ma (220–238 Ma)", "7–10 Ga", "> 5 Ga": a star's age at the scale of
 *  its value, else of its upper bound, with the decimals of the paper, and
 *  when the star formed. An upper limit has no tooltip. Null with no figure. */
export function printedAge(age: PrintedAge): { value: string; tooltip?: string } | null {
	const leading = age.value ?? age.upper ?? age.lower;
	if (leading === null) return null;
	const scale = scaleOf(leading * 1e9) ?? LADDER[LADDER.length - 1];
	const printed = (figure: number) => Number(figure.toPrecision(FLOAT32_DIGITS));
	const at = (ga: number | null) => (ga === null ? null : printed((ga * 1e9) / scale.years));
	const [value, lower, upper] = [at(age.value), at(age.lower), at(age.upper)];
	const formed = (ago: Words, figure: string) =>
		m.age_formed({ ago: ago({ value: ltrIsolate(figure) }) });
	const unit = scale.symbol();
	if (value !== null) {
		const [above, below] =
			lower === null || upper === null
				? [null, null]
				: [printed(upper - value), printed(value - lower)];
		const figures = (symbol: string) => formatCatalogueQuantity(value, above, below, symbol);
		return { value: figures(unit), tooltip: formed(scale.words, figures('')) };
	}
	if (lower !== null && upper !== null) {
		const span = (symbol: string) =>
			formatSpan(
				{ value: sigFigures(lower), unit: symbol },
				{ value: sigFigures(upper), unit: symbol }
			);
		return { value: span(unit), tooltip: formed(scale.words, span('')) };
	}
	const bound = lower ?? upper;
	if (bound === null) return null;
	const figure = isolatedQuantity({ value: sigFigures(bound), unit });
	return lower === null
		? { value: formatBound(figure) }
		: {
				value: formatLowerBound(figure),
				tooltip: scale.over({ value: ltrIsolate(sigFigures(bound)) })
			};
}
