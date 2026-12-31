import { describe, it, expect, vi } from 'vitest';

import {
	fetchAboutData,
	heightLimit,
	listedSources,
	mapFigures,
	modelFigures,
	objectRows,
	patchesBySource,
	totals,
	type AboutData,
	type MapPatch,
	type MapPyramid,
	type MapSource,
	type Model,
	type WorldMap
} from './data-payload';

function pyramid(overrides: Partial<MapPyramid> = {}): MapPyramid {
	return {
		max_level: 2,
		width: 8192,
		height: 4096,
		m_per_px: 100,
		tiles: 52,
		size_bytes: 5000,
		sources: [{ role: 'base', width: 8000, m_per_px: 100 }],
		...overrides
	};
}

function map(overrides: Partial<WorldMap> = {}): WorldMap {
	return {
		id: 'naif-499',
		layer: 'surface',
		source: 'https://example.org/map',
		organisation: 'USGS',
		tiers: [
			{ name: 'low', width: 2048, height: 1024, size_bytes: 10, m_per_px: 400 },
			{ name: 'high', width: 4096, height: 2048, size_bytes: 30, m_per_px: 200 }
		],
		...overrides
	};
}

function model(overrides: Partial<Model> = {}): Model {
	return {
		slug: 'ace',
		tiers: [
			{ name: 'low', triangles: 300, size_bytes: 10 },
			{ name: 'high', triangles: 900, size_bytes: 30 }
		],
		sources: [{ organisation: 'NASA' }],
		...overrides
	};
}

describe('objectRows', () => {
	it('lists every black hole in one row and in no other', () => {
		const star = { id: 'star', count: 1000, size_bytes: 900, sources: [] };
		const supermassive = {
			id: 'supermassive_black_hole',
			count: 218,
			size_bytes: 40,
			sources: [
				{ key: 'van-den-bosch-2016', objects: 165 },
				{ key: 'wikidata', objects: 2 }
			]
		};
		const holes = {
			id: 'black_hole',
			count: 368,
			size_bytes: 2,
			part_of: ['star', 'supermassive_black_hole'],
			sources: [
				{ key: 'van-den-bosch-2016', objects: 165 },
				{ key: 'blackcat', objects: 5 }
			]
		};
		expect(objectRows([supermassive, star, holes])).toEqual([
			{ ...star, count: 850 },
			{
				id: 'black_hole',
				count: 368,
				size_bytes: 42,
				sources: [...holes.sources, { key: 'wikidata', objects: 2 }]
			}
		]);
		// Before their family holds them, the supermassive ones keep their row.
		const apart = [supermassive, star, { ...holes, count: 150, part_of: ['star'] }];
		expect(objectRows(apart).map(({ id, count }) => [id, count])).toEqual([
			['supermassive_black_hole', 218],
			['star', 850],
			['black_hole', 150]
		]);
	});
});

describe('mapFigures', () => {
	it('states the pyramid where a map has one, and counts the images in its size', () => {
		expect(mapFigures(map({ tiles: pyramid() }))).toEqual({
			m_per_px: 100,
			width: 8192,
			height: 4096,
			tiles: 52,
			size_bytes: 5040
		});
	});

	it('states the finest image of a map with no pyramid', () => {
		const figures = mapFigures(map());
		expect(figures).toMatchObject({ m_per_px: 200, width: 4096, height: 2048, size_bytes: 40 });
		expect(figures.tiles).toBeUndefined();
	});

	it('has no size in pixels for a map with no image', () => {
		expect(mapFigures(map({ tiers: [] }))).toMatchObject({ width: undefined, size_bytes: 0 });
	});
});

describe('heightLimit', () => {
	const heights = (figures?: Partial<MapPyramid>) =>
		map({
			layer: 'topography',
			height_step_m: 116,
			tiles: figures && pyramid({ height_step_m: 1, ...figures })
		});

	it('is the step of the images for a map with no pyramid', () => {
		expect(heightLimit(heights())).toEqual({ by: 'step', metres: 116 });
	});

	it('is the accuracy of the source where the tiles are finer', () => {
		const limit = heightLimit(heights({ height_accuracy_m: 4, height_accuracy_nearby_m: 2 }));
		expect(limit).toEqual({ by: 'source', metres: 4, nearby: 2 });
	});

	it('is the step of the tiles where the source is finer', () => {
		expect(heightLimit(heights({ height_accuracy_m: 0.5 }))).toEqual({ by: 'step', metres: 1 });
	});

	it('is unknown where the source states no accuracy', () => {
		expect(heightLimit(heights({}))).toBeUndefined();
	});

	it('is absent for a map without heights', () => {
		expect(heightLimit(map({ tiles: pyramid() }))).toBeUndefined();
	});
});

describe('listedSources', () => {
	const colour: MapSource = { role: 'base', width: 23059, m_per_px: 925 };

	it('lists nothing for a pyramid of one source', () => {
		expect(listedSources(pyramid())).toEqual([]);
	});

	it('keeps the band of a source that covers part of the body', () => {
		const detail: MapSource = { role: 'detail', width: 4267800, m_per_px: 5, lat_range: [-88, 88] };
		expect(listedSources(pyramid({ sources: [colour, detail] }))).toEqual([colour, detail]);
	});

	it('joins bands of one pixel size that cover the body between them', () => {
		const bands: [number, number][] = [
			[-60, 60],
			[60, 90],
			[-90, -60]
		];
		const details = bands.map(
			(lat_range): MapSource => ({ role: 'detail', width: 109440, m_per_px: 100, lat_range })
		);
		expect(listedSources(pyramid({ sources: [colour, ...details] }))).toEqual([
			colour,
			{ role: 'detail', width: 109440, m_per_px: 100 }
		]);
	});

	it('lists an inset with its band beside the map it replaces', () => {
		const base: MapSource = { role: 'base', width: 92160, m_per_px: 118 };
		const inset: MapSource = { role: 'inset', width: 184320, m_per_px: 59, lat_range: [-60, 60] };
		expect(listedSources(pyramid({ sources: [base, inset] }))).toEqual([base, inset]);
	});
});

describe('modelFigures', () => {
	it('states the triangles of the high file and the size of each file', () => {
		expect(modelFigures(model())).toEqual({ triangles: 900, low_triangles: 300, size_bytes: 40 });
	});

	it('states one count where the two files have the same', () => {
		const tiers = [
			{ name: 'low', triangles: 900, size_bytes: 30 },
			{ name: 'high', triangles: 900, size_bytes: 30 }
		];
		expect(modelFigures(model({ tiers })).low_triangles).toBeUndefined();
	});

	it('states one count for a model of one file', () => {
		const tiers = [{ name: 'high', triangles: 1144, size_bytes: 9 }];
		expect(modelFigures(model({ tiers }))).toEqual({
			triangles: 1144,
			low_triangles: undefined,
			size_bytes: 9
		});
	});
});

describe('totals', () => {
	it('adds maps, patches, rings and models, and takes the worlds as stated', () => {
		const patched = pyramid({
			patches: [
				{
					id: 'site',
					name: 'Site',
					source: 'https://example.org/site',
					organisation: 'NASA',
					max_level: 5,
					lat: 0,
					lon: 0,
					tiles: 20,
					size_bytes: 500,
					structures: {
						tiles: 9,
						size_bytes: 60,
						credits: [{ organisation: 'OpenStreetMap', source: 'https://example.org/osm' }]
					}
				}
			]
		});
		const data: AboutData = {
			generated_at: '2026-10-13T18:00:00+00:00',
			names: {},
			worlds: 12,
			objects: [
				{ id: 'asteroid', count: 4, size_bytes: 300, localized: {}, sources: [] },
				{ id: 'probe', count: 2, size_bytes: 100, localized: {}, sources: [] },
				// A part of other kinds adds neither objects nor bytes.
				{ id: 'white_dwarf', count: 3, size_bytes: 50, part_of: ['star'], sources: [] }
			],
			rings: [
				{
					id: 'naif-699',
					name: 'Saturn',
					rings: [
						{
							id: 'primary',
							inner_radius_km: 74510,
							outer_radius_km: 140390,
							samples: 13177,
							km_per_sample: 5,
							size_bytes: 7,
							sources: []
						}
					]
				}
			],
			models: {
				worlds: [
					{ id: 'naif-401', name: 'Phobos', models: [{ ...model(), provenance: 'missions' }] }
				],
				craft: [{ kind: 'probe', models: [{ ...model(), objects: 0 }] }],
				lightcurve: { models: 9, worlds: 8, triangles: 9000, size_bytes: 90, sources: [] }
			},
			systems: [
				{
					id: 'naif-4',
					name: 'Mars',
					worlds: [
						{ id: 'naif-499', name: 'Mars', maps: [map({ tiles: patched }), map({ id: 'x' })] }
					]
				},
				{ id: null, name: null, worlds: [{ id: 'naif-2000001', name: 'Ceres', maps: [map()] }] }
			]
		};
		expect(totals(data)).toEqual({
			objects: 6,
			worlds: 12,
			maps: 3,
			patches: 1,
			tiles: 81,
			rings: 1,
			models: 11,
			size_bytes: 300 + 100 + 5040 + 500 + 60 + 40 + 40 + 7 + 40 + 40 + 90,
			datasets: 3
		});
	});
});

describe('totals: datasets', () => {
	const empty: AboutData = {
		generated_at: '2026-10-13T18:00:00+00:00',
		names: {},
		worlds: 0,
		objects: [],
		systems: [],
		rings: [],
		models: { worlds: [], craft: [] }
	};

	it('counts a source of the objects once, and leaves out the umbrella keys', () => {
		const sources = [
			{ key: 'gaia-dr4', objects: 3 },
			{ key: 'literature', objects: 2 },
			{ key: 'star-systems', objects: 1 }
		];
		const kind = { id: 'star', count: 6, size_bytes: 1, localized: {}, sources };
		const data = { ...empty, objects: [kind, { ...kind, id: 'planet' }] };
		expect(totals(data).datasets).toBe(1);
	});

	it('counts a page shared by two maps once, and a patch of its own', () => {
		const patched = pyramid({
			patches: [
				{
					id: 'site',
					name: 'Site',
					source: 'https://example.org/site',
					organisation: 'NASA',
					max_level: 5,
					lat: 0,
					lon: 0,
					tiles: 1,
					size_bytes: 1
				}
			]
		});
		const worlds = [{ id: 'naif-499', name: 'Mars', maps: [map({ tiles: patched }), map()] }];
		const systems = [{ id: 'naif-4', name: 'Mars', worlds }];
		expect(totals({ ...empty, systems }).datasets).toBe(2);
	});

	it('counts world shapes but not craft models, and skips a model with no page', () => {
		const model = (source?: string) => ({
			slug: 'm',
			tiers: [],
			sources: [{ organisation: 'NASA', source }]
		});
		const shape = (source?: string) => ({ ...model(source), provenance: 'missions' });
		const craft = { ...model('https://example.org/craft'), objects: 1 };
		const models = {
			worlds: [{ id: 'b', name: 'Bennu', models: [shape('https://example.org/shape'), shape()] }],
			craft: [{ kind: 'probe', models: [craft] }]
		};
		expect(totals({ ...empty, models }).datasets).toBe(1);
	});
});

describe('patchesBySource', () => {
	it('puts the sites of one source together, apart from a sharper or another source', () => {
		const patch = (id: string, overrides: Partial<MapPatch> = {}): MapPatch => ({
			id,
			name: id,
			source: 'https://example.org/wide',
			organisation: 'ESA',
			max_level: 11,
			m_per_px: 10,
			lat: 0,
			lon: 0,
			tiles: 1,
			size_bytes: 1,
			...overrides
		});
		const groups = patchesBySource([
			patch('a'),
			patch('photo', { source: 'https://example.org/photo' }),
			patch('b'),
			patch('sharp', { m_per_px: 1 })
		]);
		expect(groups.map((group) => group.map((one) => one.id))).toEqual([
			['a', 'b'],
			['photo'],
			['sharp']
		]);
	});
});

describe('fetchAboutData', () => {
	const current = { objects: [{ id: 'star', count: 3 }], names: {} };
	const serve = (...bodies: (object | number)[]) => {
		const fetch = vi.fn<typeof globalThis.fetch>();
		for (const body of bodies) {
			fetch.mockResolvedValueOnce(
				typeof body === 'number' ? new Response(null, { status: body }) : Response.json(body)
			);
		}
		return fetch;
	};

	// In this order: the report is kept once it is read.
	it('refuses a file of an older export, and a failed read, and keeps neither', async () => {
		const fetch = serve({ worlds: [] }, { objects: [] }, 503);
		await expect(fetchAboutData(fetch)).rejects.toThrow('older than the page');
		await expect(fetchAboutData(fetch)).rejects.toThrow('older than the page');
		await expect(fetchAboutData(fetch)).rejects.toThrow('503');
		expect(fetch).toHaveBeenCalledTimes(3);
	});

	it('reads the report once for every reader', async () => {
		const fetch = serve(current);
		const first = fetchAboutData(fetch);
		expect(fetchAboutData()).toBe(first);
		expect(await first).toEqual(current);
		expect(fetchAboutData(fetch)).toBe(first);
		expect(fetch).toHaveBeenCalledTimes(1);
	});
});
