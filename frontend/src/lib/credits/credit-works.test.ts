import { describe, expect, it } from 'vitest';
import { creditSources, creditWorks } from './credit-works';

const satellites = { source: 'https://example.org/satellites', organisation: 'NOAA' };
const ice = { source: 'https://example.org/ice', organisation: 'University of Bremen' };
const model = { source: 'https://example.org/model', organisation: 'NOAA' };

describe('creditWorks', () => {
	it('is the works that a layer lists, else the one its fields state', () => {
		const joined = { ...satellites, organisation: 'NOAA, University of Bremen' };
		expect(creditWorks({ ...joined, credits: [satellites, ice] })).toEqual([satellites, ice]);
		expect(creditWorks(ice)).toEqual([ice]);
	});
});

describe('creditSources', () => {
	it('names an organisation once, by its first work', () => {
		expect(creditSources([satellites, ice, model])).toEqual([
			{ href: satellites.source, name: 'NOAA' },
			{ href: ice.source, name: 'University of Bremen' }
		]);
	});
});
