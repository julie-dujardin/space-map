import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { getLocale, overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { eventReading } from './activity';
import { ageParts, spellAgo, timeReading, yearsReading } from './age';
import { published, written } from './published';
import { joinParts } from './quantities';
import { withBounds } from './star';

/** The text without its bidi isolates and with plain spaces. */
const INVISIBLES = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('[\\u00a0\\u202f]', 'g');
const plain = (value: string) => value.replace(INVISIBLES, '').replace(NO_BREAK, ' ');

const base = getLocale;
afterEach(() => overwriteGetLocale(base));

describe('the date of an event', () => {
	it('is some billions, millions or years ago', () => {
		expect(plain(spellAgo({ value: 3.5e9 }))).toBe('3.5 billion years ago');
		expect(plain(spellAgo({ value: 6e8 }))).toBe('600 million years ago');
		expect(plain(spellAgo({ value: 9.996e8 }))).toBe('1 billion years ago');
		expect(plain(spellAgo({ value: 5.3e4 }))).toBe('53,000 years ago');
	});

	it('gives its range at the scale of its value', () => {
		expect(plain(spellAgo({ value: 6e8, range: [2.5e8, 1e9] }))).toBe(
			'600 (250–1,000) million years ago'
		);
	});

	it('keeps what the source said, but not a second "upper limit"', () => {
		const limit = eventReading({ value: 1e8, upper_limit: true });
		expect(plain(limit.value)).toBe('Less than 100 million years ago');
		expect(limit.tooltip).toBeUndefined();
		const modelled = eventReading({ value: 6e8, modelled: true });
		expect(plain(modelled.value)).toBe('600 million years ago');
		expect(modelled.tooltip).toBe("Scaled from another body's record.");
	});
});

describe('the length of a time', () => {
	const words = (years: number) => plain(yearsReading(years).value);

	it('is not "ago"', () => {
		expect(words(2.5e6)).toBe('2.5 million years');
		expect(words(9.996e8)).toBe('1 billion years');
		expect(words(1_260)).toBe('1,260 years');
	});

	it('says the unit once after its bounds', () => {
		const reading = timeReading(13.28e9, (factor) =>
			withBounds(13.28e9 * factor, 11.93e9 * factor, 13.5e9 * factor)
		);
		expect(plain(reading.value)).toBe('13.28 (11.93–13.50) billion years');
	});

	it('has the symbol on a card, and the words in its tooltip', () => {
		const { value, tooltip } = yearsReading(1.18e10, { card: true });
		expect(plain(value)).toBe('11.8 Ga');
		expect(plain(tooltip!)).toBe('11.8 billion years');
	});

	it.each([
		['fr', "1,5 milliard d'années", "2,5 millions d'années", '53 000 ans'],
		['es', '1,5 mil millones de años', '2,5 millones de años', '53.000 años'],
		['it', '1,5 miliardi di anni', '2,5 milioni di anni', '53.000 anni'],
		['pt', '1,5 mil milhões de anos', '2,5 milhões de anos', '53.000 anos'],
		['de', '1,5 Milliarden Jahre', '2,5 Millionen Jahre', '53.000 Jahre'],
		['pl', '1,5 miliarda lat', '2,5 miliona lat', '53 000 lat'],
		['ru', '1,5 миллиарда лет', '2,5 миллиона лет', '53 000 лет'],
		['he', '1.5 מיליארד שנה', '2.5 מיליון שנה', '53,000 שנה'],
		['ar', '1.5 مليار سنة', '2.5 مليون سنة', '53,000 سنة'],
		['ja', '15億年', '250万年', '53,000年'],
		['zh', '15亿年', '250万年', '53,000年']
	] as const)('agrees with the scale word in %s', (locale, billions, millions, thousands) => {
		overwriteGetLocale(() => locale);
		expect(words(1.5e9)).toBe(billions);
		expect(words(2.5e6)).toBe(millions);
		expect(words(5.3e4)).toBe(thousands);
	});

	it.each([
		['fr', "Il y a 1,5 milliard d'années"],
		['de', 'Vor 1,5 Milliarden Jahren'],
		['pl', '1,5 miliarda lat temu'],
		['ja', '15億年前']
	] as const)('dates an event in %s', (locale, text) => {
		overwriteGetLocale(() => locale);
		expect(plain(spellAgo({ value: 1.5e9 }))).toBe(text);
	});
});

describe('a time in Japanese', () => {
	beforeEach(() => overwriteGetLocale(() => 'ja'));

	it('keeps the bounds and the digits of a paper in millions of years', () => {
		const read = (fact: { value?: number; lower?: number; upper?: number }) => {
			const write = written(fact)!;
			const years = (fact.value ?? fact.upper ?? fact.lower!) * 1e6;
			return plain(
				timeReading(years, (factor) => write(published('', { factor: 1e6 * factor }))).value
			);
		};
		expect(read({ value: 4567.35, lower: 4567.07, upper: 4567.63 })).toBe('45.6735 ± 0.0028億年');
		expect(read({ value: 1.8, lower: 0.8, upper: 2.7 })).toBe('180 (80–270)万年');
		expect(read({ upper: 20 })).toBe('< 2,000万年');
	});

	it('has the same words on a card, with no tooltip', () => {
		const { value, tooltip } = yearsReading(1.18e10, { card: true });
		expect(plain(value)).toBe('118億年');
		expect(tooltip).toBeUndefined();
	});

	it('has them on a chart', () => {
		expect(plain(joinParts(ageParts(5.3e4)))).toBe('5.3万年');
		expect(plain(joinParts(ageParts(500)))).toBe('500 年');
	});
});

describe('a time on a chart', () => {
	it('has the symbol of its scale', () => {
		const symbol = (years: number) => plain(joinParts(ageParts(years)));
		expect(symbol(9.996e8)).toBe('1 Ga');
		expect(symbol(6e8)).toBe('600 Ma');
		expect(symbol(5.3e4)).toBe('53 ka');
		expect(symbol(500)).toBe('500 a');
	});
});
