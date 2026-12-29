import { expect, it } from 'vitest';
import { fetchPanoramaIndex } from './panoramas';

it('reads the page of a traverse, and the craft in an index with no page', async () => {
	const missions = [
		{ mission: 'apollo11', page: 'mission-apollo-11' },
		{ mission: 'curiosity', probe: 'probe-1' },
		{ mission: 'lunokhod1' }
	];
	const index = await fetchPanoramaIndex(async () =>
		Response.json({ bodies: [{ id: 'naif-301', missions }] })
	);
	expect(index[0].missions.map((summary) => summary.page)).toEqual([
		'mission-apollo-11',
		'probe-1',
		undefined
	]);
});
