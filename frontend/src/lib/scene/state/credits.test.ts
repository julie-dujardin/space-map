import { afterEach, describe, expect, it } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { CreditsStore } from './credits.svelte';

const map = { id: 'naif-499', source: 'https://example.org/map', organisation: 'USGS' };
const mosaic = { source: 'https://example.org/mosaic', organisation: 'NASA' };
const layer = {
	id: 'naif-499_layer-thermal-inertia',
	kind: 'fields',
	name: 'thermal-inertia',
	source: 'https://example.org/layer',
	organisation: 'MIT'
};

describe('CreditsStore imagery', () => {
	afterEach(() => configureHost({}));

	it('credits a surface map and the other work in its tile pyramid', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const credits = new CreditsStore();
		credits.setSurface('naif-499', 'naif-4', { ...map, tiles: mosaic });
		const organisations = credits.imageryOf('surface').map((credit) => credit.organisation);
		expect(organisations).toEqual(['USGS', 'NASA']);
	});

	it('credits the map alone where the host draws no tiles', () => {
		const credits = new CreditsStore();
		credits.setSurface('naif-499', 'naif-4', { ...map, tiles: mosaic });
		expect(credits.imageryOf('surface')).toHaveLength(1);
	});

	it('credits a height map and the other work in its tile pyramid', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const credits = new CreditsStore();
		credits.registerImagery('topography', 'naif-301', 'naif-3', { ...map, tiles: mosaic });
		const organisations = credits.imageryOf('topography').map((credit) => credit.organisation);
		expect(organisations).toEqual(['USGS', 'NASA']);
	});

	it('credits only the last surface map of a body', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const credits = new CreditsStore();
		credits.setSurface('naif-499', 'naif-4', { ...map, tiles: mosaic });
		credits.setSurface('naif-499', 'naif-4', layer);
		expect(credits.imageryOf('surface').map((credit) => credit.source)).toEqual([layer.source]);
		expect(credits.imageryOf('surface')[0].map).toEqual({
			kind: 'fields',
			name: 'thermal-inertia'
		});
	});

	it('credits the new map alone where it shares the source of the one before', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const credits = new CreditsStore();
		credits.setSurface('naif-499', 'naif-4', { ...map, tiles: mosaic });
		credits.setSurface('naif-499', 'naif-4', { ...map, id: layer.id });
		expect(credits.imageryOf('surface').map((credit) => credit.source)).toEqual([map.source]);
	});

	it('credits no surface map on bare ground', () => {
		const credits = new CreditsStore();
		credits.setSurface('naif-499', 'naif-4', map);
		credits.setSurface('naif-499', 'naif-4', undefined);
		expect(credits.imageryOf('surface')).toEqual([]);
		credits.setSurface('naif-499', 'naif-4', map);
		expect(credits.imageryOf('surface')).toHaveLength(1);
	});

	it('keeps the first height map a body registers', () => {
		const credits = new CreditsStore();
		credits.registerImagery('topography', 'naif-499', 'naif-4', map);
		credits.registerImagery('topography', 'naif-499', 'naif-4', mosaic);
		expect(credits.imageryOf('topography').map((credit) => credit.source)).toEqual([map.source]);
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
