import { describe, expect, it } from 'vitest';
import { dotted, ltrSeparator } from './bidi';

const FSI = String.fromCharCode(0x2068);
const PDI = String.fromCharCode(0x2069);
const LRM = String.fromCharCode(0x200e);

describe('dotted', () => {
	it('isolates each part and leaves the dots to the line', () => {
		expect(dotted(['NASA', 'ESA'])).toBe(`${FSI}NASA${PDI} · ${FSI}ESA${PDI}`);
	});

	it('is empty with no parts', () => {
		expect(dotted([])).toBe('');
	});
});

describe('ltrSeparator', () => {
	it('has a left-to-right mark on each side', () => {
		expect(`1${ltrSeparator(' / ')}4`).toBe(`1${LRM} / ${LRM}4`);
	});
});
