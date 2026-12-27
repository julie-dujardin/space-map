import { describe, expect, it } from 'vitest';
import { isIauFeature, parseFeatureId } from './feature-id';

describe('parseFeatureId', () => {
	it('reads the number of the IAU as a number, and a slug as it is', () => {
		expect(parseFeatureId('6163')).toBe(6163);
		expect(parseFeatureId('cape-canaveral-lc39a')).toBe('cape-canaveral-lc39a');
		expect(parseFeatureId('baikonur')).toBe('baikonur');
		expect(parseFeatureId('39a')).toBe('39a');
	});

	it('is null for anything else', () => {
		for (const text of ['', '0', '04', '-4', '4.5', '1-2', 'LC39A', 'a--b', 'a-', '-a', 'a b']) {
			expect(parseFeatureId(text), text).toBeNull();
		}
	});
});

describe('isIauFeature', () => {
	it('is the id being a number', () => {
		expect(isIauFeature(6163)).toBe(true);
		expect(isIauFeature('baikonur')).toBe(false);
	});
});
