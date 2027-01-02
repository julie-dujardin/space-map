import { describe, expect, it, vi } from 'vitest';

vi.mock('#lib/fetch/gz.ts', () => ({
	memoizedGzJson: () => async () => ({
		'lv-falcon': ['a', 'b'],
		'lv-ariane': ['c'],
		'const-starlink': ['d']
	})
}));

import { fetchEarthGroupMembers } from './membership';

describe('fetchEarthGroupMembers', () => {
	it('gives the Rockets page the stages of every rocket', async () => {
		expect([...(await fetchEarthGroupMembers('cat-rockets'))]).toEqual(['a', 'b', 'c']);
		expect([...(await fetchEarthGroupMembers('lv-ariane'))]).toEqual(['c']);
	});
});
