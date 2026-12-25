import { afterEach, describe, expect, it } from 'vitest';
import { getLocale, overwriteGetLocale } from '#lib/paraglide/runtime.js';
import { eventReading } from './activity';
import { ageParts, spellAgo, timeReading, yearsReading } from './age';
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
		const reading = timeReading((unit) => withBounds(13.28, 11.93, 13.5, unit), {
			unit: 'Gyr',
			count: 13.28
		});
		expect(plain(reading.value)).toBe('13.28 (11.93–13.50) billion years');
	});

	it('has the symbol on a card, and the words in its tooltip', () => {
		const { value, tooltip } = yearsReading(1.18e10, { card: true });
		expect(plain(value)).toBe('11.8 Ga');
		expect(plain(tooltip!)).toBe('11.8 billion years');
	});

	it.each([
		['fr', "1,5 milliard d'années", "2,5 milliards d'années", "Il y a 1,5 milliard d'années"],
		['de', '1,5 Milliarden Jahre', '2,5 Milliarden Jahre', 'Vor 1,5 Milliarden Jahren'],
		['pl', '1,5 miliarda lat', '2,5 miliarda lat', '1,5 miliarda lat temu']
	] as const)('takes the plural of %s', (locale, one, two, ago) => {
		overwriteGetLocale(() => locale);
		expect(words(1.5e9)).toBe(one);
		expect(words(2.5e9)).toBe(two);
		expect(plain(spellAgo({ value: 1.5e9 }))).toBe(ago);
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
