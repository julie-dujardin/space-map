import { afterEach, describe, expect, it } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { patchCredits, siteCredits, structureCredits, tileCredit } from './tile-credit';

const map = { source: 'https://example.org/map', organisation: 'USGS', attribution: 'Map' };
const mosaic = { source: 'https://example.org/mosaic', organisation: 'NASA' };

describe('tileCredit', () => {
	afterEach(() => configureHost({}));

	it('is the credit of a pyramid that holds another work than the map', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		expect(tileCredit({ ...map, tiles: mosaic })).toBe(mosaic);
	});

	it('counts a pyramid from the same source with its own credit line', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const detailed = { ...map, attribution: 'Map, detail from a mosaic' };
		expect(tileCredit({ ...map, tiles: detailed })).toBe(detailed);
	});

	it('is nothing for a pyramid of the map itself', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		expect(tileCredit({ ...map, tiles: { ...map } })).toBeUndefined();
		expect(tileCredit(map)).toBeUndefined();
	});

	it('is nothing where the host draws no tiles', () => {
		configureHost({});
		expect(tileCredit({ ...map, tiles: mosaic })).toBeUndefined();
	});

	it('is nothing for a pyramid this host may not serve', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org', textures: 'open' });
		const held = { ...mosaic, distribution: 'site-only' as const };
		expect(tileCredit({ ...map, tiles: held })).toBeUndefined();
	});
});

describe('patchCredits', () => {
	afterEach(() => configureHost({}));

	const jezero = { source: 'https://example.org/jezero', organisation: 'USGS' };
	const gale = { source: 'https://example.org/gale', organisation: 'USGS' };
	const tiles = { ...mosaic, patches: [jezero, gale, { ...jezero }] };

	it('is the credit of each patch, one for each source', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		expect(patchCredits({ ...map, tiles }).map((c) => c.source)).toEqual([
			jezero.source,
			gale.source
		]);
	});

	it('is nothing for a pyramid without patches', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		expect(patchCredits({ ...map, tiles: mosaic })).toEqual([]);
		expect(patchCredits(map)).toEqual([]);
	});

	it('is nothing where the host draws no tiles', () => {
		configureHost({});
		expect(patchCredits({ ...map, tiles })).toEqual([]);
	});
});

describe('siteCredits', () => {
	it('keeps the line of the photo over its line among the structures', () => {
		const photo = { source: 'https://example.org/naip', organisation: 'USDA' };
		const patch = {
			...photo,
			id: 'cape',
			attribution: 'Imagery. Buildings put upright.',
			structures: { credits: [{ ...photo, attribution: 'Imagery.' }] }
		};
		expect(siteCredits({ pyramid: mosaic, patches: [patch] })).toEqual([patch]);
	});
});

describe('structureCredits', () => {
	afterEach(() => configureHost({}));

	const osm = { source: 'https://example.org/osm', organisation: 'OpenStreetMap' };
	const lidar = { source: 'https://example.org/lidar', organisation: 'USGS' };
	const cape = { ...mosaic, structures: { credits: [osm, lidar] } };
	const tiles = { ...mosaic, patches: [mosaic, cape, { ...cape, structures: { credits: [osm] } }] };

	it('is the credit of what stands on each patch, one for each source', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		expect(structureCredits({ ...map, tiles })).toEqual([osm, lidar]);
		expect(structureCredits({ ...map, tiles: mosaic })).toEqual([]);
	});

	it('leaves out the works that the patches themselves show', () => {
		configureHost({ tilesUrl: 'https://tiles.example.org' });
		const photo = { ...mosaic, source: osm.source };
		expect(structureCredits({ ...map, tiles: { ...mosaic, patches: [cape, photo] } })).toEqual([
			lidar
		]);
	});

	it('is nothing where the host draws no tiles', () => {
		configureHost({});
		expect(structureCredits({ ...map, tiles })).toEqual([]);
	});
});
