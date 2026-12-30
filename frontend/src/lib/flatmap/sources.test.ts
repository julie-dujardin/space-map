import { afterEach, describe, expect, it, vi } from 'vitest';
import { dateToJD } from '#lib/time/jd.ts';
import { layerInfo, surfaceMapInfo } from './layers';
import {
	bestTier,
	bundleUrl,
	fromRecord,
	loadBodySources,
	lowerTier,
	stackedAt,
	tierForWidth
} from './sources';

describe('choosing a resolution tier', () => {
	it('takes the smallest tier that covers the width on screen', () => {
		expect(tierForWidth(900)).toBe('low');
		expect(tierForWidth(2048)).toBe('low');
		expect(tierForWidth(4096)).toBe('medium');
		expect(tierForWidth(9000)).toBe('high');
	});

	it('takes the largest tier there is for a width past all of them', () => {
		expect(tierForWidth(40000)).toBe('high');
	});

	it('takes the coarser of two tiers', () => {
		expect(lowerTier('high', 'medium')).toBe('medium');
		expect(lowerTier('low', 'high')).toBe('low');
	});

	it('never asks for a tier the bundle does not have', () => {
		expect(bestTier(['low', 'medium'], 'high')).toBe('medium');
		expect(bestTier(['low'], 'medium')).toBe('low');
	});
});

describe('a body outside every system file', () => {
	const texture = { source: 'https://example.org', organisation: 'NASA', type: 'cylindrical' };
	const tiers = async () => ['low', 'medium'];

	it('reads its map off its own record', async () => {
		const sources = await fromRecord(
			'naif-2000001',
			{ map_texture_available: true, texture, radii: { a: 483, b: 481, c: 446 } },
			tiers
		);
		expect(sources.surface).toMatchObject({ id: 'naif-2000001', tiers: ['low', 'medium'] });
		expect(sources.radiusKm).toBeCloseTo(470, 0);
	});

	it('reads the colour of the ground, which a small body has under sbdb', async () => {
		const record = { map_texture_available: true, texture };
		const colourOf = async (more: object) =>
			(await fromRecord('x', { ...record, ...more }, tiers)).color;
		expect(await colourOf({ sbdb: { color: '#91887a' } })).toBe('#91887a');
		expect(await colourOf({ color: '#474541' })).toBe('#474541');
	});

	it('draws a map that a globe does not', async () => {
		const record = { map_texture_available: true, texture: { ...texture, flat_only: true } };
		expect((await fromRecord('x', record, tiers)).surface?.id).toBe('x');
	});

	it('has none when the record says so, or names no file that exists', async () => {
		expect(await fromRecord('x', null, tiers)).toEqual({});
		expect(await fromRecord('x', { map_texture_available: false, texture }, tiers)).toEqual({});
		expect(await fromRecord('x', { map_texture_available: true, texture }, async () => [])).toEqual(
			{}
		);
	});

	it('walks down to a map this viewer may serve', async () => {
		const sources = await fromRecord(
			'x',
			{
				map_texture_available: true,
				texture: { ...texture, distribution: 'site-only' },
				alternates: [{ ...texture, id: 'x_alt-usgs', tiers: ['low'] }]
			},
			tiers
		);
		expect(sources.surface).toMatchObject({ id: 'x_alt-usgs', tiers: ['low'] });
	});
});

describe('a body of a system file', () => {
	afterEach(() => vi.unstubAllGlobals());

	it('draws its clouds from the tiers, without their tiles', async () => {
		const picture = { source: 'https://example.org', organisation: 'NASA', type: 'cylindrical' };
		const clouds = { ...picture, id: 'naif-399_clouds', tiers: ['low'], tiles: { max_level: 3 } };
		const system = { 'naif-399': { texture: picture, tiers: ['low'], clouds } };
		vi.stubGlobal('fetch', async () => Response.json(system));

		const sources = await loadBodySources('naif-399');

		expect(sources.clouds?.id).toBe('naif-399_clouds');
		expect(sources.clouds?.tiles).toBeUndefined();
	});

	it('draws each snapshot of its clouds from the set that has it', async () => {
		const picture = { source: 'https://example.org', organisation: 'NASA', type: 'cylindrical' };
		const stack = {
			id: 'naif-399_cloudstack',
			tiers: ['low', 'medium'],
			frames: ['2026121918'],
			height_km: 20,
			tiles: { max_level: 3 }
		};
		const clouds = {
			...picture,
			id: 'naif-399_clouds',
			tiers: ['low', 'medium', 'high'],
			frames: ['2026121915', '2026121918'],
			coverage: [['2026121915', '2026121918']],
			stack
		};
		const system = { 'naif-399': { texture: picture, tiers: ['low'], clouds } };
		vi.stubGlobal('fetch', async () => Response.json(system));

		const sources = await loadBodySources('naif-399');
		const bundle = sources.clouds!;
		const at15 = dateToJD(new Date('2026-12-19T16:00:00Z'));
		const at18 = dateToJD(new Date('2026-12-19T19:00:00Z'));

		expect(bundle).toMatchObject({ id: 'naif-399_clouds', organisation: 'NASA' });
		expect(bundleUrl(bundle, 'high', at15)).toContain(
			'/v1/textures/naif-399_clouds/high_2026121915.webp'
		);
		expect(stackedAt(bundle, at15)).toBe(false);
		// The stacked set has no high tier: its best below.
		expect(bundleUrl(bundle, 'high', at18)).toContain(
			'/v1/textures/naif-399_cloudstack/medium_2026121918.webp'
		);
		expect(stackedAt(bundle, at18)).toBe(true);
	});

	it('draws every snapshot from the older set while the stack has none', () => {
		const bundle = {
			source: 'https://example.org',
			organisation: 'EUMETSAT',
			type: 'clouds_overlay',
			id: 'naif-399_clouds',
			tiers: ['low'],
			frames: ['2026121918'],
			stack: { id: 'naif-399_cloudstack', tiers: [], frames: [], height_km: 20 }
		};
		const at18 = dateToJD(new Date('2026-12-19T19:00:00Z'));
		expect(bundleUrl(bundle, 'low', at18)).toContain(
			'/v1/textures/naif-399_clouds/low_2026121918.webp'
		);
		expect(stackedAt(bundle, at18)).toBe(false);
	});
});

describe('a body with a choice of maps', () => {
	afterEach(() => vi.unstubAllGlobals());

	const credit = { source: 'https://example.org', organisation: 'NASA', type: 'cylindrical' };
	const scale = {
		unit: 'milligal',
		stops: [[-500, '#000000'] as const, [500, '#ffffff'] as const]
	};
	const night = { ...credit, id: 'night', tiers: ['low'] };
	const world = (id: string, types: string[]) => ({
		[id]: {
			texture: credit,
			tiers: ['low'],
			night,
			layers: types.map((map_type) => ({
				...credit,
				id: `${id}_layer-${map_type}`,
				tiers: ['low'],
				map_type,
				kind: 'fields',
				name: `${map_type}-${id}`,
				scale
			}))
		}
	});
	const files: Record<string, object> = {
		'naif-3': world('naif-301', ['gravity', 'iron']),
		'naif-4': world('naif-499', ['gravity']),
		'naif-6': world('naif-606', ['radar'])
	};
	const stub = () =>
		vi.stubGlobal('fetch', async (url: string) =>
			Response.json(files[/(naif-\d)\.json/.exec(url)![1]])
		);

	it('finds the map of one type on each body, and the default one without it', async () => {
		stub();
		const drawn = async (bodyId: string) => (await loadBodySources(bodyId, 'gravity')).surface;
		expect(await drawn('naif-301')).toMatchObject({ id: 'naif-301_layer-gravity', chosen: true });
		expect(await drawn('naif-499')).toMatchObject({ id: 'naif-499_layer-gravity', chosen: true });
		const titan = await loadBodySources('naif-606', 'gravity');
		expect(titan.surface?.id).toBe('naif-606');
		expect(titan.surface?.chosen).toBeUndefined();
		expect(titan.night).toBeDefined();
	});

	it('tells a host what a map of a type shows, and nothing of the default one', async () => {
		stub();
		const info = async (choice: string | null) => {
			const surface = (await loadBodySources('naif-301', choice)).surface!;
			return layerInfo({
				kind: 'raster',
				id: 'surface',
				label: 'Surface',
				visible: true,
				opacity: 1,
				blend: 'normal',
				tiers: surface.tiers,
				url: () => '',
				surfaceMap: surfaceMapInfo(surface)
			});
		};
		expect((await info('gravity')).surfaceMap).toEqual({ type: 'gravity', kind: 'fields', scale });
		expect(await info(null)).not.toHaveProperty('surfaceMap');
	});
});
