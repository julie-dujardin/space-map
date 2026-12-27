import { describe, expect, it } from 'vitest';
import { featureCredits } from './feature-sources.ts';

describe('featureCredits', () => {
	it('credits a telescope only for what its entry is from', () => {
		expect(featureCredits({ source: 'telescopes', wikidata_qid: 'Q1' })).toEqual(['wikidata']);
		expect(featureCredits({ source: 'telescopes', position_source: 'openstreetmap' })).toEqual([
			'openstreetmap'
		]);
		expect(featureCredits({ source: 'telescopes' })).toEqual([]);
	});

	it('credits the IAU for the names of its features', () => {
		expect(featureCredits({ source: 'iau' })).toEqual(['iau-naming']);
		expect(featureCredits({ source: 'iau', wikidata_qid: 'Q1' })).toEqual([
			'iau-naming',
			'wikidata'
		]);
	});
});
