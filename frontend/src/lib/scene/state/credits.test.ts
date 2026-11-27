import { afterEach, describe, expect, it } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { CreditsStore } from './credits.svelte';

const map = { source: 'https://example.org/map', organisation: 'USGS' };
const mosaic = { source: 'https://example.org/mosaic', organisation: 'NASA' };

describe('CreditsStore.registerImagery', () => {
	afterEach(() => configureHost({}));

	it('credits a surface map and the other work in its tile pyramid', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const credits = new CreditsStore();
		credits.registerImagery('surface', 'naif-499', 'naif-4', { ...map, tiles: mosaic });
		const organisations = credits.imageryOf('surface').map((credit) => credit.organisation);
		expect(organisations).toEqual(['USGS', 'NASA']);
	});

	it('credits the map alone where the host draws no tiles', () => {
		const credits = new CreditsStore();
		credits.registerImagery('surface', 'naif-499', 'naif-4', { ...map, tiles: mosaic });
		expect(credits.imageryOf('surface')).toHaveLength(1);
	});

	it('credits a height map and the other work in its tile pyramid', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const credits = new CreditsStore();
		credits.registerImagery('topography', 'naif-301', 'naif-3', { ...map, tiles: mosaic });
		const organisations = credits.imageryOf('topography').map((credit) => credit.organisation);
		expect(organisations).toEqual(['USGS', 'NASA']);
	});

	it('keeps the first surface map a body registers', () => {
		const credits = new CreditsStore();
		credits.registerImagery('surface', 'naif-499', 'naif-4', map);
		credits.registerImagery('surface', 'naif-499', 'naif-4', mosaic);
		expect(credits.imageryOf('surface').map((credit) => credit.source)).toEqual([map.source]);
	});

	it('keeps every work of a ring bundle', () => {
		const credits = new CreditsStore();
		credits.registerImagery('rings', 'naif-699', 'naif-6', map);
		credits.registerImagery('rings', 'naif-699', 'naif-6', mosaic);
		expect(credits.imageryOf('rings')).toHaveLength(2);
	});
});

describe('CreditsStore.setGalaxyModel', () => {
	it('starts off and follows the last call', () => {
		const credits = new CreditsStore();
		expect(credits.galaxyModel).toBe(false);
		credits.setGalaxyModel(true);
		expect(credits.galaxyModel).toBe(true);
		credits.setGalaxyModel(false);
		expect(credits.galaxyModel).toBe(false);
	});
});
