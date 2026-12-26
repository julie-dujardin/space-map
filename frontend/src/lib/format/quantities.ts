import * as m from '#lib/paraglide/messages.js';
import { getLocale } from '#lib/paraglide/runtime.js';
import { ltrIsolate, quantityIsolate } from './bidi';
import type { Reading } from './readings';

export function ucfirst(s: string): string {
	return s.charAt(0).toUpperCase() + s.slice(1);
}

/** The symbol of an exported unit, such as "km". */
export function formatUnit(unit: string): string {
	const symbolKey = `unit_symbol_${unit}`;
	const fn = (m as unknown as Record<string, (() => string) | undefined>)[symbolKey];
	if (!fn) {
		console.warn(`Missing unit symbol: ${symbolKey}`);
		return unit.replace(/_/g, ' ');
	}
	return fn();
}

/**
 * A figure and the unit it is quoted in, kept apart.
 *
 * Two things need the split: a stat tile that sets the unit in its own type,
 * and a span that says the unit once. `unit` is empty for a bare count.
 *
 * A unit is always a symbol standing alone, never a message with the figure
 * baked into it. A "{value} kg/s" message can only wrap a string that is
 * already finished, so a range comes out "200 (170–230) kg/s" beside a
 * prefixed unit's "15.8 GW (12.7–18.9 GW)" — the same reading punctuated two
 * ways, which is how the two forms drifted apart in the first place.
 */
export interface Parts {
	value: string;
	unit: string;
	/** Degrees and their like bind to the digits with no space between. */
	tight?: boolean;
}

/** How a quantity of one kind picks its unit — watts to terawatts, pascals to
 *  bar. The argument is the raw SI figure. */
export type PartsOf = (value: number) => Parts;

/** "15.8 GW", "4°", "1,196" — the pair as one string. */
export function joinParts(parts: Parts): string {
	if (!parts.unit) return parts.value;
	return parts.tight ? `${parts.value}${parts.unit}` : `${parts.value} ${parts.unit}`;
}

/** `joinParts` with a no-break space. In running text a line end must not
 *  part a figure from its unit. */
export function joinPartsNoBreak(parts: Parts): string {
	if (!parts.unit) return parts.value;
	return parts.tight ? `${parts.value}${parts.unit}` : `${parts.value}\u00a0${parts.unit}`;
}

/** An en dash between two figures, with no line break after it. */
const SPAN_DASH = '–\u2060';

/** Figures as an LTR isolate, then their unit, with no line break between
 *  them. The figures keep the order of their digits, signs and brackets in
 *  RTL text. A power of ten goes with the figures, before a spaced unit. */
function isolatedParts(figures: string, unit: Omit<Parts, 'value'>, power?: number): string {
	const value = ltrIsolate(power === undefined ? figures : `${figures}×10${superscript(power)}`);
	const word = unit.unit.replaceAll(' ', '\u00a0');
	return joinPartsNoBreak({ value, unit: word, tight: power === undefined && unit.tight });
}

/** A figure and its unit in the direction of the unit's script, the figure
 *  LTR. A bare figure is an LTR isolate. */
export function isolatedQuantity(parts: Parts): string {
	return parts.unit ? quantityIsolate(isolatedParts(parts.value, parts)) : ltrIsolate(parts.value);
}

/** The ends of a span without the isolate of the whole. A span of two units
 *  can wrap after its dash, but not before it. Unbroken, it is wider than a
 *  panel's value column. */
function spanBody(low: Parts, high: Parts): string {
	if (low.unit === high.unit && low.tight === high.tight) {
		return isolatedParts(`${low.value}${SPAN_DASH}${high.value}`, high);
	}
	return `${isolatedParts(low.value, low)}\u00a0– ${isolatedParts(high.value, high)}`;
}

/**
 * Two readings as one span, low end first.
 *
 * The unit is said once where both ends carry the same one, and twice where
 * they do not: Earth's stratosphere runs 0.226 bar to 66.9 Pa, and one unit
 * across that is off by four orders of magnitude. The wider form takes the
 * wider separator, so "250 Ma – 1 Ga" doesn't read as one hyphenated quantity.
 * The span takes the direction of its unit's script; its figures stay LTR.
 */
export function formatSpan(low: Parts, high: Parts): string {
	return quantityIsolate(spanBody(low, high));
}

/** "500 Ma (250 Ma – 1 Ga)": a reading and its span, in the direction of the
 *  unit's script. */
export function formatReadingSpan(value: Parts, low: Parts, high: Parts): string {
	return quantityIsolate(`${isolatedParts(value.value, value)} (${spanBody(low, high)})`);
}

/**
 * The same span for a message that sets its own separator — "{low}–{high}".
 *
 * A few spans are written inside a sentence a translator owns, and the
 * separator is part of that sentence: Japanese writes 24〜57 where the others
 * write 24–57. The message keeps the punctuation and this keeps the rule about
 * the unit, which is the half that kept coming out different per call site.
 */
export function spanFields(low: Parts, high: Parts): { low: string; high: string } {
	const once = low.unit === high.unit && low.tight === high.tight;
	return { low: once ? low.value : joinParts(low), high: joinParts(high) };
}

/** Intl rounding options that keep ~3 digits of precision (4+ digit integers unchanged). */
export function precisionOptions(
	n: number
): Pick<Intl.NumberFormatOptions, 'maximumFractionDigits'> {
	const intDigits = Math.floor(Math.abs(n)) === 0 ? 0 : Math.floor(Math.log10(Math.abs(n))) + 1;
	return { maximumFractionDigits: Math.max(0, 3 - intDigits) };
}

export function formatNumber(n: number): string {
	if (!Number.isFinite(n)) return String(n);
	return n.toLocaleString(getLocale(), precisionOptions(n));
}

/** Fraction digits that show an uncertainty to two significant figures. With
 *  `roundLarge`, an error of 100 or more rounds to tens or more: a value
 *  scaled into a much smaller unit has no more digits than its fit. */
export function errorDecimals(error: number, roundLarge = false): number {
	if (!(error > 0) || !Number.isFinite(error)) return 2;
	// A float32 0.01 is 0.0099999998: its decade is still the hundredths.
	const decimals = Math.min(8, 1 - Math.floor(Math.log10(error) + 1e-6));
	return roundLarge ? decimals : Math.max(0, decimals);
}

/** A value with exactly this many fraction digits; fewer than none rounds to
 *  tens and more. */
export function fixed(value: number, decimals: number): string {
	const scale = decimals < 0 ? 10 ** -decimals : 1;
	const rounded = decimals < 0 ? Math.round(value / scale) * scale : value;
	const fractionDigits = Math.max(0, decimals);
	return new Intl.NumberFormat(getLocale(), {
		minimumFractionDigits: fractionDigits,
		maximumFractionDigits: fractionDigits
	}).format(rounded);
}

/**
 * A percentage split from its sign, so a span can say the sign once.
 *
 * The sign carries whatever the locale sets around it — French's no-break
 * space, Arabic's marks — so the pair still joins back to exactly what Intl
 * wrote. A locale that leads with the sign has nothing to split off and keeps
 * the whole reading as its figure.
 */
export function percentParts(fraction: number, significantDigits = 2): Parts {
	const parts = new Intl.NumberFormat(getLocale(), {
		style: 'percent',
		maximumSignificantDigits: significantDigits
	}).formatToParts(fraction);
	const text = (from: number, to?: number) =>
		parts
			.slice(from, to)
			.map((p) => p.value)
			.join('');

	const sign = parts.findIndex((p) => p.type === 'percentSign');
	if (sign <= 0) return { value: text(0), unit: '' };
	// The space before the sign belongs to the sign, not to the digits.
	let cut = sign;
	while (cut > 0 && parts[cut - 1].type === 'literal') cut--;
	return { value: text(0, cut), unit: text(cut), tight: true };
}

/** "12%", from a 0–1 fraction. */
export function formatPercent(fraction: number, significantDigits = 2): string {
	return joinParts(percentParts(fraction, significantDigits));
}

/**
 * The significant digits for a percentage: two, or more when a figure under 100
 * would round up to 100. "100" says that nothing remains, which is false.
 */
export function digitsUnderHundred(percent: number, maxDigits: number): number {
	let digits = 2;
	while (percent < 100 && Number(percent.toPrecision(digits)) >= 100 && digits < maxDigits) {
		digits++;
	}
	return digits;
}

/** The most significant digits a share takes. */
const SHARE_MAX_DIGITS = 6;

/**
 * One share among several: "99.7%" beside "0.35%", never "100%" beside
 * anything. A share alone is all there is, so it takes two digits.
 */
export function formatShare(fraction: number, alone = false): string {
	if (alone) return formatPercent(fraction);
	return formatPercent(fraction, digitsUnderHundred(fraction * 100, SHARE_MAX_DIGITS));
}

/** The locale's percent sign on a figure the caller wrote — a chart's share
 *  picks its own digits where `percentParts` takes Intl's. */
export function asPercent(figure: string): Parts {
	return { ...percentParts(0), value: figure };
}

/**
 * A percentage too small to write plainly — Venus's added cancer risk is
 * 0.0000000036%, which nobody can take a size from.
 */
export function formatTinyPercent(fraction: number): string {
	return joinParts(asPercent(scientificNotation(fraction * 100)));
}

/**
 * A non-detection: "< 0.78 nT".
 *
 * The space is what separates a bound from a quantity that happens to start
 * with a sign, and it is the same space in every panel that has one.
 */
export function formatBound(text: string): string {
	return `< ${text}`;
}

/** The same space for a lower bound. */
export function formatLowerBound(text: string): string {
	return `> ${text}`;
}

/** The same space for a lower limit that the quantity can equal. */
export function formatAtLeast(text: string): string {
	return `≥ ${text}`;
}

/**
 * An angle. The sign binds to the digits, and the figure is the caller's: a
 * published measurement keeps its own digits where a stat cell rounds.
 */
export function angleParts(figure: string): Parts {
	return { value: figure, unit: m.symbol_degree(), tight: true };
}

/** "23.4°" — an angle at the precision the panels read at. */
export function formatDegrees(degrees: number): string {
	return joinParts(angleParts(formatNumber(degrees)));
}

export function arcsecondParts(figure: string): Parts {
	return { value: figure, unit: m.symbol_arcsecond(), tight: true };
}

export function formatArcseconds(arcseconds: number): string {
	return joinParts(arcsecondParts(formatNumber(arcseconds)));
}

/** Locale-aware compact notation ("1.34M"), ~3 significant digits. */
export function formatCompactNumber(n: number): string {
	if (!Number.isFinite(n)) return String(n);
	return compactFormat(n, false).format(n);
}

function compactFormat(n: number, long: boolean, numberingSystem?: string): Intl.NumberFormat {
	return new Intl.NumberFormat(long ? scaleWordLocale() : getLocale(), {
		notation: 'compact',
		compactDisplay: long ? 'long' : 'short',
		maximumSignificantDigits: 3,
		numberingSystem
	});
}

/** The pt messages are European Portuguese. Intl 'pt' is Brazilian and uses
 *  the short scale, where "trilhão" is 10¹². */
function scaleWordLocale(): string {
	const locale = getLocale();
	return locale === 'pt' ? 'pt-PT' : locale;
}

/** Bidi marks that Intl puts around a he or ar figure. The isolates of the
 *  caller set the direction, and a mark inside them reorders a span. */
const BIDI_MARKS = /[\u200e\u200f\u061c]/g;

/** A compact number as its figure and its magnitude word, "100" and "B", or
 *  "billion" when `long`. A span then says the word once, and the word sets
 *  the direction of the span. */
export function compactParts(n: number, { long = false }: { long?: boolean } = {}): Parts {
	if (!Number.isFinite(n)) return { value: String(n), unit: '' };
	const parts = compactFormat(n, long)
		.formatToParts(n)
		.map((part) => ({ ...part, value: part.value.replaceAll(BIDI_MARKS, '') }))
		.filter((part) => part.value);
	const text = (from: number, to?: number) =>
		parts
			.slice(from, to)
			.map((part) => part.value)
			.join('');
	const word = parts.findIndex((part) => part.type === 'compact');
	// A number with no word, or a word that is not last, stays one figure.
	if (word !== parts.length - 1) return { value: text(0), unit: '' };
	const spaced = parts[word - 1]?.type === 'literal';
	return { value: text(0, spaced ? word - 1 : word), unit: parts[word].value, tight: !spaced };
}

/** "+42": how many more there are than the ones on show. */
export function formatMoreCount(n: number): string {
	const parts = compactParts(n);
	return isolatedQuantity({ ...parts, value: `+${parts.value}` });
}

/** A compact count that stops at `cap`, where it reads "1K+". */
export function formatCappedCount(n: number, cap: number): string {
	const parts = compactParts(n);
	if (n < cap) return isolatedQuantity(parts);
	return isolatedQuantity(
		parts.unit ? { ...parts, unit: `${parts.unit}+` } : { ...parts, value: `${parts.value}+` }
	);
}

/** Whether the compact form of `n` rounds it. */
export function compactRounds(n: number): boolean {
	return Number(n.toPrecision(3)) !== n;
}

/** The long scale word of `n` and the power of ten that it stands for: 4.3
 *  million is 4.3 and 10⁶ in English, 430 and 10⁴ in Japanese. Null where the
 *  locale writes `n` with no word. */
function scaleWord(n: number): (Omit<Parts, 'value'> & { power: number }) | null {
	const { unit, tight } = compactParts(n, { long: true });
	if (!unit) return null;
	const figure = compactFormat(n, true, 'latn')
		.formatToParts(n)
		.filter((part) => ['integer', 'decimal', 'fraction'].includes(part.type))
		.map((part) => (part.type === 'decimal' ? '.' : part.value))
		.join('');
	return { unit, tight, power: Math.round(Math.log10(n / Number(figure))) };
}

/** An exported quantity as a figure and its label, for spans and stat tiles. */
export function quantityParts(q: { value: number; unit: string }): Parts {
	return { value: formatNumber(q.value), unit: formatUnit(q.unit) };
}

export function formatQuantity(q: { value: number; unit: string }): string {
	return isolatedQuantity(quantityParts(q));
}

export interface MeasuredQuantity {
	value: number;
	/** Positive errors above and below the value. */
	upperError?: number | null;
	lowerError?: number | null;
	/** A display-ready unit symbol. */
	unit?: string;
	tight?: boolean;
	/** The catalogue value before unit conversion. */
	rawValue?: number;
	maxSignificantDigits?: number;
	/** Caps digits at the precision published by the catalogue. */
	publishedDecimals?: number | null;
	/** Used when no uncertainty is available. */
	fixedDecimals?: number;
	/** Rounds an error of 100 or more to two figures, as `errorDecimals` does
	 *  with `roundLarge`. */
	roundLargeErrors?: boolean;
	/** Writes the figures as multiples of this power of ten: "(8.21 ± 0.41)×10²⁴ kg". */
	power?: number;
	/** Brackets a ± reading, for a factor that follows it: "(1.06 ± 0.06)× Earth". */
	group?: boolean;
}

const SYMMETRIC_ERROR = 0.1;

/** A unit after a power of ten the figures are multiples of: "×10²⁴ kg". The
 *  power binds to the figures; the unit follows it after a space. */
export function powerUnit(unit: string, power: number): Omit<Parts, 'value'> {
	return { unit: joinParts({ value: `×10${superscript(power)}`, unit }), tight: true };
}

function publishedDigits(value: number): number {
	const mantissa = Math.abs(value).toExponential().split('e')[0];
	return Math.max(1, mantissa.replace('.', '').replace(/0+$/, '').length);
}

/** Fraction digits carried by a published decimal. */
export function fractionDigits(value: number): number {
	const [mantissa, exponent] = Math.abs(value).toExponential().split('e');
	const digits = (mantissa.split('.')[1] ?? '').replace(/0+$/, '').length;
	return Math.max(0, digits - Number(exponent));
}

/** A value with symmetric or asymmetric uncertainty, using the normal quantity path. */
export function formatMeasuredQuantity(q: MeasuredQuantity): string {
	const scale = 10 ** -(q.power ?? 0);
	const { unit, tight } =
		q.power === undefined
			? { unit: q.unit ?? '', tight: q.tight }
			: powerUnit(q.unit ?? '', q.power);
	const parts = (value: string) => joinParts({ value, unit, tight });
	const value = q.value * scale;
	const error = (e: number | null | undefined) => (e != null && e > 0 ? e * scale : null);
	const up = error(q.upperError);
	const low = error(q.lowerError);
	const unitParts = { unit: q.unit ?? '', tight: q.tight };
	if (up === null && low === null) {
		const figure =
			q.fixedDecimals === undefined
				? sigFigures(
						value,
						Math.min(publishedDigits(q.rawValue ?? value), q.maxSignificantDigits ?? 9)
					)
				: fixed(value, q.fixedDecimals);
		return q.unit ? quantityIsolate(isolatedParts(figure, unitParts, q.power)) : parts(figure);
	}

	const hi = up ?? low!;
	const lo = low ?? up!;
	const half = (hi + lo) / 2;
	const decimals = (error: number) =>
		q.publishedDecimals === null || q.publishedDecimals === undefined
			? errorDecimals(error, q.roundLargeErrors)
			: Math.min(errorDecimals(error), q.publishedDecimals);
	if (Math.abs(hi - lo) <= SYMMETRIC_ERROR * half) {
		const d = decimals(half);
		const figure = fixed(value, d);
		const width = fixed(half, d);
		if (q.power !== undefined || q.group) {
			return quantityIsolate(isolatedParts(`(${figure} ±\u00a0${width})`, unitParts, q.power));
		}
		if (tight) return ltrIsolate(`${parts(figure)} ±\u00a0${parts(width)}`);
		return quantityIsolate(isolatedParts(`${figure} ±\u00a0${width}`, unitParts));
	}

	return formatValueSpan(
		value,
		value - lo,
		value + hi,
		decimals(Math.min(hi, lo)),
		unitParts,
		q.power
	);
}

/** "301 pc (258–360 pc)": a value and the span of its uncertainty. The whole
 *  takes the direction of the unit's script; each figure stays LTR. `power`
 *  as for `formatMeasuredQuantity`, on figures already scaled to it. */
export function formatValueSpan(
	value: number,
	from: number,
	to: number,
	decimals: number,
	unit: Omit<Parts, 'value'>,
	power?: number
): string {
	// Spaced where an end is negative: "−0.18–−0.17" jams the dash against a sign.
	const separator = from < 0 || to < 0 ? `\u00a0${SPAN_DASH}\u00a0` : SPAN_DASH;
	const span = `${fixed(from, decimals)}${separator}${fixed(to, decimals)}`;
	const parts = (figures: string) => isolatedParts(figures, unit, power);
	return quantityIsolate(`${parts(fixed(value, decimals))} (${parts(span)})`);
}

/** A catalogue quantity at the precision of its published decimals. */
export function formatCatalogueQuantity(
	value: number,
	upperError: number | null,
	lowerError: number | null,
	unit: string,
	tight = false
): string {
	return formatMeasuredQuantity({
		value,
		upperError,
		lowerError,
		unit,
		tight,
		rawValue: value,
		publishedDecimals: Math.max(...[value, upperError ?? 0, lowerError ?? 0].map(fractionDigits))
	});
}

export function formatCurrency(q: { value: number; currency: string }): string {
	return new Intl.NumberFormat(getLocale(), {
		style: 'currency',
		currency: q.currency
	}).format(q.value);
}

/** "$148M" — a price whose last six digits are noise beside what it buys. */
export function formatCompactCurrency(q: { value: number; currency: string }): string {
	return new Intl.NumberFormat(getLocale(), {
		style: 'currency',
		currency: q.currency,
		notation: 'compact',
		maximumSignificantDigits: 3
	}).format(q.value);
}

/** Locale-formatted to `digits` significant figures, no trailing zeros. */
export function sigFigures(value: number, digits = 3): string {
	return new Intl.NumberFormat(getLocale(), { maximumSignificantDigits: digits }).format(value);
}

const SUPERSCRIPTS = '⁰¹²³⁴⁵⁶⁷⁸⁹';

/** The power of ten that leaves `value` one digit before the point at `digits`
 *  significant figures. */
export function powerOfTen(value: number, digits = 2): number {
	const exponent = Math.floor(Math.log10(Math.abs(value)));
	// Rounding the mantissa carries: Pluto's 9.96×10⁸ km³ of water at two
	// figures is "10×10⁸", the right number written the wrong way.
	return Math.abs(Number((value / 10 ** exponent).toPrecision(digits))) >= 10
		? exponent + 1
		: exponent;
}

/** An exponent in superscript digits: "⁻⁶". */
export function superscript(exponent: number): string {
	const digits = [...String(Math.abs(exponent))].map((d) => SUPERSCRIPTS[Number(d)]).join('');
	return `${exponent < 0 ? '⁻' : ''}${digits}`;
}

/** "1.90×10²⁷ kg": three fixed figures on the value's power of ten, for a
 *  quantity whose neighbours run over many of them. Fixed, as Jupiter's "1.9"
 *  beside Earth's "5.97" reads as less known. */
export function scientificParts(value: number, unit: string): Parts {
	return {
		value: formatMeasuredQuantity({ value, power: powerOfTen(value, 3), fixedDecimals: 2 }),
		unit
	};
}

/** "1.7×10⁻⁶" — Intl's own scientific notation renders as "1.7E-6". */
export function scientificNotation(value: number, digits = 2): string {
	const exponent = powerOfTen(value, digits);
	return `${sigFigures(value / 10 ** exponent, digits)}×10${superscript(exponent)}`;
}

/**
 * A ratio against Earth: a multiple at or above parity, a percentage below it.
 * Above parity a percentage is hard to read ("9,070% of Earth's"). Below it a
 * multiple puts two multiplication signs in one string ("1.1×10⁻⁵× Earth").
 *
 * Null at parity, within rounding, because a comparison of Earth with itself
 * says nothing. A multiple from a million takes a scale word, "1.08 trillion".
 */
export function earthRatioParts(ratio: number): EarthRatio | null {
	if (atParity(ratio)) return null;
	if (ratio >= 1) return { multiple: multipleFigure(ratio, multipleScale(ratio)) };
	return { percent: percentFigure(ratio) };
}

function multipleFigure(ratio: number, scale: Scale): string {
	return withScale(sigFigures(ratio / 10 ** (scale?.power ?? 0), MULTIPLE_DIGITS), scale);
}

function percentFigure(ratio: number): string {
	// Under a hundredth of a percent Intl spells out a row of leading zeros, and
	// Mercury's exosphere is 5×10⁻¹³ of Earth's pressure.
	return ltrIsolate(
		ratio >= TINY_RATIO ? formatPercent(ratio, PERCENT_DIGITS) : formatTinyPercent(ratio)
	);
}

const MULTIPLE_DIGITS = 3;
const PERCENT_DIGITS = 2;
const TINY_RATIO = 1e-4;
const SPELLED_MULTIPLE = 1e6;

type Scale = ReturnType<typeof scaleWord>;

/** The scale word of a multiple from a million, at the figures it shows. */
function multipleScale(ratio: number): Scale {
	return Number(ratio.toPrecision(MULTIPLE_DIGITS)) < SPELLED_MULTIPLE ? null : scaleWord(ratio);
}

/** The figures of a multiple, then its scale word. */
function withScale(figures: string, scale: Scale): string {
	return scale ? isolatedQuantity({ value: figures, ...scale }) : ltrIsolate(figures);
}

/** A unit in words and in symbols. */
export interface CountedUnit {
	/** "{value} years", with the plural of `count`. */
	words: (inputs: { value: string; count: number }) => string;
	/** The symbols, each with the number of units it stands for, largest first. */
	symbols: readonly (readonly [per: number, symbol: () => string])[];
}

/** A count that takes the plural of a figure with a scale word: "4,6 milliards
 *  d'années", not "ans". */
const SCALED_COUNT = 1e6;

/** A hyphen inside a word, where a line would break. */
const WORD_HYPHEN = /(?<=\p{L})-(?=\p{L})/gu;

/** `n` of a unit in words, "4.5 (2.0–8.0) billion years". `figures` writes the
 *  figure and its bounds, each times `factor`. A `card` has the symbol, and
 *  the words in its tooltip. */
export function countedReading(
	n: number,
	figures: (factor: number) => string,
	unit: CountedUnit,
	{ card }: { card?: boolean } = {}
): Reading {
	const scale = multipleScale(n);
	const figure = ltrIsolate(figures(10 ** -(scale?.power ?? 0)));
	// A plain space: a narrow row breaks inside a word that is glued to its figure.
	const value = scale ? joinParts({ value: figure, ...scale }) : figure;
	const words = unit
		.words({ value, count: scale ? SCALED_COUNT : n })
		.replace(WORD_HYPHEN, '-\u2060');
	if (!card || tightScaleWords()) return { value: words };
	const [per, symbol] = symbolOf(n, unit);
	return {
		value: isolatedQuantity({ value: figures(1 / per), unit: symbol() }),
		tooltip: words
	};
}

/** `n` of a unit as a figure and its symbol, for an axis. */
export function countedParts(n: number, unit: CountedUnit): Parts {
	const scale = tightScaleWords() ? scaleWord(n) : null;
	if (scale) {
		const [, symbol] = unit.symbols.at(-1)!;
		return {
			value: sigFigures(n / 10 ** scale.power),
			unit: `${scale.unit}${symbol()}`,
			tight: true
		};
	}
	const [per, symbol] = symbolOf(n, unit);
	return { value: sigFigures(n / per), unit: symbol() };
}

function symbolOf(n: number, { symbols }: CountedUnit): CountedUnit['symbols'][number] {
	const shown = Number(n.toPrecision(3));
	return symbols.find(([per]) => shown >= per) ?? symbols.at(-1)!;
}

/** Japanese and Chinese write a scale word as one character on the figure
 *  ("46億年"), which is as short as a symbol. */
function tightScaleWords(): boolean {
	return scaleWord(SPELLED_MULTIPLE)?.tight === true;
}

/** Within rounding of 1 at `digits` significant figures, where a comparison
 *  says nothing. */
export function atParity(ratio: number, digits = MULTIPLE_DIGITS): boolean {
	return Math.abs(ratio - 1) < 0.5 * 10 ** (1 - digits);
}

export type EarthRatio = { multiple: string } | { percent: string };

/** The words around a ratio: "{value}× Earth", "{value} of Earth's". A value
 *  that ends in a scale word is `spelled` and reads "{value} times Earth". */
export interface RatioWords {
	times: (inputs: { value: string; spelled: Spelled }) => string;
	percent: (inputs: { value: string }) => string;
}

/** The words of a multiple alone. */
export type MultipleWords = Pick<RatioWords, 'times'>;

type Spelled = 'yes' | 'no';

function spelledBy(scale: Scale): Spelled {
	return scale ? 'yes' : 'no';
}

const EARTH_WORDS: RatioWords = { times: m.earth_times, percent: m.earth_percent };

interface RatioErrors {
	upperError?: number | null;
	lowerError?: number | null;
}

/** `value` with its errors at the decimals of its rounded figure. Null where
 *  the errors are finer than its last digit. `published` figures show no
 *  more decimals than their source. */
function measuredFigure(
	value: number,
	{ upperError = null, lowerError = null }: RatioErrors,
	digits: number,
	style: Pick<MeasuredQuantity, 'unit' | 'tight' | 'group'>,
	published = false
): string | null {
	// From the rounded figure: 9.996 reads "10", one decimal fewer than 9.99.
	const decimals = digits - 1 - powerOfTen(value, digits);
	const errors = [upperError, lowerError].filter((e): e is number => !!e && e > 0);
	if (!errors.some((e) => Math.round(e * 10 ** decimals) !== 0)) return null;
	// An error of 100 or more still rounds to two figures: "(300 ± 230)".
	const shown = Math.min(decimals, errorDecimals(Math.min(...errors), true));
	// The figures to 12 digits: a difference of two bounds has a float residue.
	const source = () =>
		Math.max(...[value, ...errors].map((n) => fractionDigits(Number(n.toPrecision(12)))));
	return formatMeasuredQuantity({
		value,
		upperError,
		lowerError,
		publishedDecimals: published ? Math.min(shown, source()) : shown,
		...style
	});
}

/** The errors of a ratio, scaled by `factor`. */
function scaledErrors({ upperError = null, lowerError = null }: RatioErrors, factor: number) {
	return {
		upperError: upperError && upperError * factor,
		lowerError: lowerError && lowerError * factor
	};
}

/**
 * A ratio in words, against Earth or the body of `words`: "14× Earth",
 * "0.63% of Earth's". Errors take the digits of the value: "(1.06 ± 0.06)×
 * Earth". Errors finer than the last digit are left out, because a
 * comparison gives only a feel for the size.
 */
export function earthRatio(
	ratio: number,
	{ words = EARTH_WORDS, ...errors }: { words?: RatioWords } & RatioErrors = {}
): string | null {
	if (atParity(ratio)) return null;
	if (ratio >= 1) return formatMultiple(ratio, { words, ...errors });
	const measured =
		ratio >= TINY_RATIO &&
		measuredFigure(ratio * 100, scaledErrors(errors, 100), PERCENT_DIGITS, {
			unit: percentParts(0).unit,
			tight: true
		});
	return words.percent({ value: measured || percentFigure(ratio) });
}

/**
 * A ratio as a multiple at any size, for a value given in the units of a
 * body: "0.6× Sun", "(1.06 ± 0.06)× Earth". A scale word follows the
 * errors: "1.08 (0.94–1.28) trillion times the Sun". `published` figures
 * keep the decimals of their source. A `card` writes a scaled multiple short
 * and without its errors, "4.3M× Sun", to fit a stat card.
 */
export function formatMultiple(
	ratio: number,
	{
		words = EARTH_WORDS,
		published = false,
		card = false,
		...errors
	}: { words?: MultipleWords; published?: boolean; card?: boolean } & RatioErrors = {}
): string {
	const scale = multipleScale(ratio);
	if (card && scale)
		return words.times({ value: isolatedQuantity(compactParts(ratio)), spelled: 'no' });
	const factor = 10 ** -(scale?.power ?? 0);
	const measured = measuredFigure(
		ratio * factor,
		scaledErrors(errors, factor),
		MULTIPLE_DIGITS,
		{ group: true },
		published
	);
	const value =
		measured === null
			? multipleFigure(ratio, scale)
			: scale
				? withScale(measured, scale)
				: measured;
	return words.times({ value, spelled: spelledBy(scale) });
}

/** A span of multiples in the words of `formatMultiple`, on the scale of its
 *  high end: "0.94–1.28 trillion times the Sun". One figure where the ends
 *  round alike. */
export function earthRatioSpan(
	low: number,
	high: number,
	{ words = EARTH_WORDS }: { words?: MultipleWords } = {}
): string {
	const scale = multipleScale(high);
	const [a, b] = [low, high].map((ratio) =>
		sigFigures(ratio / 10 ** (scale?.power ?? 0), MULTIPLE_DIGITS)
	);
	return words.times({
		value: withScale(a === b ? a : `${a}${SPAN_DASH}${b}`, scale),
		spelled: spelledBy(scale)
	});
}
