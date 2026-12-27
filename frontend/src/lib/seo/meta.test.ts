import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { gzipSync } from 'node:zlib';

// As on the server: a path is relative to the request. Each request here is
// three segments deep, and that of a planet, a figure or a feature five.
const deep = vi.hoisted(() => ({ feature: false }));
vi.mock('$app/paths', () => ({
	resolve: (route: string, params: Record<string, string | undefined>) =>
		(deep.feature || /\[n\]|\[figure\]/.test(route) ? '../../../..' : '../..') +
		route
			.replace('[type]', params.type ?? '')
			.replace('[id]', params.id ?? '')
			.replace('[n]', params.n ?? '')
			.replace('[figure]', params.figure ?? '')
			.replace('[featureId]', params.featureId ?? '')
			.replace('/[[name]]', params.name ? `/${params.name}` : '')
}));

import { HEADER_SIZE, RECORD_SIZE } from '#lib/fetch/nomenclature/parse.ts';
import { configureHost } from '#lib/host.ts';
import {
	catalogueSeo,
	configureSeoPages,
	loadFeatureSeo,
	loadGroupSeo,
	loadObjectSeo,
	loadPlanetSeo,
	loadFigureSeo,
	loadStarSeo,
	minimalSeo,
	homeSeo
} from './meta';
import {
	ALPHA_CEN,
	INDEX,
	MERGED_HOST,
	planet
} from '#lib/scene/exoplanets/__fixtures__/system.ts';
import type { PlanetSystem } from '#lib/fetch/extrasolar/planets.ts';
import {
	ALIAS,
	RETIRED,
	SECOND,
	STAR,
	syntheticExport
} from '#lib/fetch/extrasolar/__fixtures__/synthetic.ts';

import { GALAXY, galaxyExport } from '#lib/fetch/extrasolar/__fixtures__/galaxy.ts';
import { GALAXY_TREE, type ExtrasolarTree } from '#lib/fetch/extrasolar/files.ts';
import * as m from '#lib/paraglide/messages.js';

const ORIGIN = 'https://spacemap.test';
/** A request for the page: the name in it is not the export's. */
const request = (path: string) => new URL(`${ORIGIN}${path}/Planet%20Nine%20Found`);
const DATA = 'https://data.test';

const gz = (value: unknown) => new Response(gzipSync(JSON.stringify(value)));

/** An export with one object and one group, in one bucket each. A path it
 *  does not list is a 404, as on the CDN. */
function stubExport(files: Record<string, () => Response>) {
	vi.stubGlobal(
		'fetch',
		vi.fn(async (input: string) => {
			const path = new URL(input).pathname;
			return files[path]?.() ?? new Response('', { status: 404 });
		})
	);
}

const METADATA = {
	object_bundles: { global: 1, en: 1 },
	group_bundles: { global: 1, en: 1 }
};

const EXPORT: Record<string, () => Response> = {
	'/v1/metadata.json': () => Response.json(METADATA),
	'/v1/objects/__global__/0.json.gz': () => gz({ 'naif-399': { name: 'Earth', type: 'planet' } }),
	'/v1/objects/en/0.json.gz': () =>
		gz({ 'naif-399': { name: 'Earth', description: 'third planet' } }),
	'/v1/groups/__global__/0.json.gz': () => gz({ 'const-starlink': {} }),
	'/v1/groups/en/0.json.gz': () => gz({ 'const-starlink': { name: 'Starlink' } })
};

beforeEach(() => {
	configureHost({ dataUrl: DATA });
});
afterEach(() => {
	vi.unstubAllGlobals();
	configureHost({});
	configureSeoPages(null);
});

/** The site's static assets, holding these page records. */
function stubPages(records: Record<string, unknown>) {
	configureSeoPages(async (path) => {
		const key = path.replace(/^\/_seo\//, '').replace(/\.json$/, '');
		return key in records ? Response.json(records[key]) : new Response('', { status: 404 });
	});
}

const EARTH_RECORD = {
	v: 'img1',
	global: {
		name: 'Earth',
		type: 'planet',
		images: [{ file: 'Earth.jpg', kind: 'photo', attr: 'free', variants: { m: 'webp' } }]
	},
	localized: { en: { name: 'Earth', description: 'third planet' }, fr: { name: 'Terre' } },
	credits: {}
};

describe('page records', () => {
	it('builds the meta of a page from its record, without the export', async () => {
		stubExport({});
		stubPages({ 'o/naif-399': EARTH_RECORD });
		expect(await loadObjectSeo('naif-399', request('/b/399'))).toEqual({
			title: 'Earth - Space Map',
			description: 'Third planet',
			canonical: `${ORIGIN}/b/399/Earth`,
			image: 'https://images.spacemap.co/v1/images/Earth.jpg/m.webp?v=img1',
			ogType: 'article'
		});
		expect(fetch).not.toHaveBeenCalled();
	});

	it('names the page in the language of the request', async () => {
		stubPages({ 'o/naif-399': EARTH_RECORD });
		configureHost({ dataUrl: DATA, locale: () => 'fr' });
		expect(await loadObjectSeo('naif-399', request('/b/399'))).toMatchObject({
			title: 'Terre - Space Map',
			canonical: `${ORIGIN}/b/399/Terre`
		});
	});

	it('credits a card image from the record', async () => {
		stubExport({});
		stubPages({
			'o/naif-499': {
				global: {
					name: 'Mars',
					type: 'planet',
					images: [{ file: 'Mars.png', kind: 'photo', attr: 'credit', variants: { m: 'webp' } }]
				},
				localized: { en: { name: 'Mars', description: 'fourth planet' } },
				credits: { 'Mars.png': { license: { name: 'CC BY 4.0' }, artist: 'Kevin M. Gill' } }
			}
		});
		const seo = await loadObjectSeo('naif-499', request('/b/499'));
		expect(seo?.description).toBe('Image: Kevin M. Gill (CC BY 4.0). Fourth planet');
		expect(seo?.image).toBe('https://images.spacemap.co/v1/images/Mars.png/m.webp');
	});

	it('reads the export for a page that has no record', async () => {
		stubExport(EXPORT);
		stubPages({});
		expect(await loadObjectSeo('naif-399', request('/b/399'))).toMatchObject({
			title: 'Earth - Space Map',
			description: 'Third planet'
		});
	});

	it('names a feature from its record', async () => {
		stubExport({});
		stubPages({
			'f/naif-301/7': {
				global: { origin: 'Tycho Brahe, Danish astronomer' },
				localized: {},
				credits: {},
				names: { en: 'Tycho' }
			}
		});
		expect(await loadFeatureSeo('naif-301', 7, request('/b/301/f/7'))).toMatchObject({
			title: 'Tycho - Space Map',
			description: 'Tycho Brahe, Danish astronomer.'
		});
	});

	it('names a group from its record', async () => {
		stubExport({});
		stubPages({
			'g/const-starlink': { global: {}, localized: { en: { name: 'Starlink' } }, credits: {} }
		});
		expect(await loadGroupSeo('const-starlink', request('/g/const-starlink'))).toMatchObject({
			title: 'Starlink - Space Map',
			canonical: `${ORIGIN}/g/const-starlink/Starlink`
		});
	});
});

describe('loadObjectSeo', () => {
	it('names the object and its canonical link as the export does', async () => {
		stubExport(EXPORT);
		expect(await loadObjectSeo('naif-399', request('/b/399'))).toMatchObject({
			title: 'Earth - Space Map',
			description: 'Third planet',
			canonical: `${ORIGIN}/b/399/Earth`
		});
	});

	it('names it in the language of the request', async () => {
		stubExport({
			...EXPORT,
			'/v1/metadata.json': () => Response.json({ object_bundles: { global: 1, en: 1, fr: 1 } }),
			'/v1/objects/fr/0.json.gz': () => gz({ 'naif-399': { name: 'Terre' } })
		});
		configureHost({ dataUrl: DATA, locale: () => 'fr' });
		expect(await loadObjectSeo('naif-399', request('/b/399'))).toMatchObject({
			title: 'Terre - Space Map',
			canonical: `${ORIGIN}/b/399/Terre`
		});
	});

	it('says when and by whom a small body was discovered, else first observed', async () => {
		const describeBody = async (entry: object, localized: object = {}) => {
			const body = { name: '2003 UB313', type: 'asteroid_tno', ...entry };
			stubExport({
				...EXPORT,
				'/v1/objects/__global__/0.json.gz': () => gz({ 'spkid-1': body }),
				'/v1/objects/en/0.json.gz': () => gz({ 'spkid-1': { name: body.name, ...localized } })
			});
			return (await loadObjectSeo('spkid-1', request('/b/1')))?.description;
		};
		const sbdb = { class: 'TNO', first_obs: '1954-09-03' };
		const mpc_discovery = { date: '2003-10-21', discoverers: 'M. E. Brown' };
		const noun = 'Trans-Neptunian object';
		expect(await describeBody({ sbdb, mpc_discovery })).toBe(
			`${noun} discovered in 2003 by M. E. Brown.`
		);
		expect(
			await describeBody({ sbdb, mpc_discovery }, { discoverers: [{ name: 'Mike Brown' }] })
		).toBe(`${noun} discovered in 2003 by Mike Brown.`);
		expect(await describeBody({ sbdb, wikidata: { discovery_date: ['2003-10-21'] } })).toBe(
			`${noun}, discovered in 2003.`
		);
		expect(await describeBody({ sbdb })).toBe(`${noun} first observed in 1954.`);
	});

	it('names the page of a barycenter as the export does', async () => {
		stubExport({
			...EXPORT,
			'/v1/objects/__global__/0.json.gz': () =>
				gz({ 'naif-5': { name: 'Jupiter system', type: 'barycenter' } })
		});
		expect(await loadObjectSeo('naif-5', request('/b/5'))).toMatchObject({
			title: 'Jupiter system - Space Map',
			canonical: `${ORIGIN}/b/5/Jupiter%20system`
		});
	});

	it('names the host of a moon and the mission of a craft in the language', async () => {
		stubExport({
			...EXPORT,
			'/v1/metadata.json': () => Response.json({ object_bundles: { global: 1, en: 1, fr: 1 } }),
			'/v1/objects/__global__/0.json.gz': () =>
				gz({
					'naif-501': { name: 'Io', type: 'moon', parent_name: 'Jupiter' },
					'probe-150': {
						name: 'Huygens',
						type: 'spacecraft',
						part_of_mission: { name: 'Cassini–Huygens', primary_id: 'mission-cassini' }
					}
				}),
			'/v1/objects/fr/0.json.gz': () =>
				gz({
					'naif-501': { parent_name: 'Jupiter (planète)' },
					'probe-150': { link_names: { 'mission-cassini': 'Cassini-Huygens' } }
				})
		});
		configureHost({ dataUrl: DATA, locale: () => 'fr' });
		const io = await loadObjectSeo('naif-501', request('/b/501'));
		expect(io?.description).toContain('Jupiter (planète)');
		const huygens = await loadObjectSeo('probe-150', request('/o/probe-150'));
		expect(huygens?.description).toContain('Cassini-Huygens');
	});

	it('is null for an object the export does not hold', async () => {
		stubExport(EXPORT);
		expect(await loadObjectSeo('naif-99999999', request('/b/99999999'))).toBeNull();
	});

	it('throws when a bucket the metadata counts is not there', async () => {
		// An export in the middle of an upload: the object is not known to be absent.
		stubExport({
			...EXPORT,
			'/v1/objects/__global__/0.json.gz': () => new Response('', { status: 404 })
		});
		await expect(loadObjectSeo('naif-399', request('/b/399'))).rejects.toThrow('is missing');
	});

	it('throws when the export cannot be read', async () => {
		stubExport({ ...EXPORT, '/v1/metadata.json': () => new Response('', { status: 503 }) });
		await expect(loadObjectSeo('naif-399', request('/b/399'))).rejects.toThrow('503');
		stubExport({
			...EXPORT,
			'/v1/objects/__global__/0.json.gz': () => new Response('', { status: 500 })
		});
		await expect(loadObjectSeo('naif-399', request('/b/399'))).rejects.toThrow('500');
	});
});

describe('loadGroupSeo', () => {
	it('is null for a slug the export does not hold', async () => {
		stubExport(EXPORT);
		expect(await loadGroupSeo('const-nope', request('/g/const-nope'))).toBeNull();
		expect(await loadGroupSeo('const-starlink', request('/g/const-starlink'))).toMatchObject({
			title: 'Starlink - Space Map',
			canonical: `${ORIGIN}/g/const-starlink/Starlink`
		});
	});
});

describe('loadFeatureSeo', () => {
	const positions = () => {
		const view = new DataView(new ArrayBuffer(HEADER_SIZE + 2 * RECORD_SIZE));
		new Uint8Array(view.buffer).set(new TextEncoder().encode('SMNF'));
		view.setUint16(4, 1, true);
		view.setUint32(8, 2, true);
		return new Response(gzipSync(new Uint8Array(view.buffer)));
	};
	const lines = (...names: string[]) => new Response(gzipSync(names.join('\n')));

	afterEach(() => {
		deep.feature = false;
	});
	beforeEach(() => {
		deep.feature = true;
		stubExport({
			...EXPORT,
			'/v1/metadata.json': () =>
				Response.json({ ...METADATA, feature_bundles: { global: 1, en: 1 } }),
			'/v1/nomenclature/details/__global__/0.json.gz': () =>
				gz({
					'naif-399:mauna-kea': {},
					'naif-399:baikonur-lc1': { source: 'gcat', group: 'site-baikonur' }
				}),
			'/v1/nomenclature/details/en/0.json.gz': () =>
				gz({ 'naif-399:mauna-kea': { description: 'volcano in Hawaii' } }),
			'/v1/nomenclature/positions/naif-399.bin.gz': positions,
			'/v1/nomenclature/labels/en/naif-399.txt.gz': () => lines('LC1', 'Mauna Kea'),
			'/v1/nomenclature/slugs/naif-399.txt.gz': () => lines('baikonur-lc1', 'mauna-kea')
		});
	});

	it('names a feature by its slug', async () => {
		expect(
			await loadFeatureSeo('naif-399', 'mauna-kea', request('/b/399/f/mauna-kea'))
		).toMatchObject({
			title: 'Mauna Kea - Space Map',
			description: 'Volcano in Hawaii',
			canonical: `${ORIGIN}/b/399/f/mauna-kea/Mauna%20Kea`
		});
	});

	it('sends a feature with a group to the page of the group, query and all', async () => {
		const url = new URL(`${ORIGIN}/b/399/f/baikonur-lc1/LC1?lang=en`);
		const page = loadFeatureSeo('naif-399', 'baikonur-lc1', url);
		await expect(catalogueSeo(page, url, '/b/399/f/baikonur-lc1')).rejects.toMatchObject({
			status: 301,
			location: '/g/site-baikonur?focus=naif-399-f-baikonur-lc1&lang=en'
		});
	});

	it('is null for a slug that the export does not hold', async () => {
		expect(await loadFeatureSeo('naif-399', 'no-such', request('/b/399/f/no-such'))).toBeNull();
	});
});

describe('catalogueSeo', () => {
	const url = request('/b/399');
	const found = minimalSeo(url, '/b/399');

	it('hands the meta through', async () => {
		expect(await catalogueSeo(Promise.resolve(found), url, '/b/399')).toBe(found);
	});

	it('answers 404 for a subject the export does not hold', async () => {
		await expect(catalogueSeo(Promise.resolve(null), url, '/b/399')).rejects.toMatchObject({
			status: 404
		});
	});

	it('opens the page on bare meta when the export cannot be read', async () => {
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		const seo = await catalogueSeo(Promise.reject(new Error('503')), url, '/b/399');
		expect(seo).toEqual({
			title: 'Space Map',
			description: 'Space Map, an interactive 3D map of the solar system.',
			canonical: `${ORIGIN}/b/399`,
			ogType: 'website'
		});
	});
});

describe('homeSeo', () => {
	it('gives the home page a card of its own, whatever the query', async () => {
		const seo = await homeSeo(new URL(`${ORIGIN}/?q=ceres`));
		expect(seo).toMatchObject({
			title: 'Space Map',
			canonical: `${ORIGIN}/`,
			image: `${ORIGIN}/og-home.jpg`,
			video: { url: `${ORIGIN}/og-home.mp4` },
			ogType: 'website'
		});
	});

	it('gives the count of objects as the about page does', async () => {
		stubPages({ home: { objects: 260_771_654 } });
		expect((await homeSeo(new URL(ORIGIN))).description).toContain(': 260m mapped objects');
	});

	it('gives no count without a record, or when it cannot be read', async () => {
		expect((await homeSeo(new URL(ORIGIN))).description).toContain(': mapped objects');
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		configureSeoPages(() => Promise.reject(new Error('no assets')));
		expect((await homeSeo(new URL(ORIGIN))).description).toContain(': mapped objects');
	});
});

describe('loadFigureSeo', () => {
	const XS_BASE = 'https://stars.test';
	const TOKEN = 'cafe';
	const figures = [
		{ id: 'CON t Ori', names: [{ english: 'Hearth' }], lines: [], page: 'sky-orion', slug: 'Ori' },
		{
			id: 'CON t 2',
			names: [{ english: 'Owl' }],
			lines: [],
			slug: '2',
			description: 'A night bird.'
		},
		{ id: 'CON t 3', names: [{ english: 'Ray' }], lines: [], ray_helper: true }
	];
	const table = (group: string | null) => ({
		token: TOKEN,
		file: 'skycultures/{key}.json.gz',
		cultures: [{ key: 'maya', group, distribution: 'open' }]
	});

	beforeEach(() => {
		configureHost({ dataUrl: DATA, tilesUrl: XS_BASE, textures: 'site-only' });
		stubExport({
			'/v1/metadata.json': () => Response.json(METADATA),
			'/v1/groups/__global__/0.json.gz': () =>
				gz({
					'sky-orion': {
						home_figure: { culture: 'modern_iau', figure: 'Ori', name: 'Orion' }
					}
				}),
			'/v1/groups/en/0.json.gz': () =>
				gz({ 'sky-orion': { name: 'Orion', description: 'constellation' } }),
			'/v1/x/metadata.json': () =>
				Response.json({ format: 1, skycultures: table('central-america') }),
			'/v1/x/skycultures/maya.json.gz': () =>
				gz({ token: TOKEN, key: 'maya', members: [], figures, names: [] })
		});
	});

	it('takes its name and text from the culture file', async () => {
		const url = request('/g/culture-maya/f/2');
		expect(await loadFigureSeo('culture-maya', '2', url)).toMatchObject({
			title: 'Owl - Space Map',
			description: 'A night bird.',
			canonical: `${ORIGIN}/g/culture-maya/f/2/Owl`
		});
	});

	it('names the home figure as the page of a constellation', async () => {
		const url = request('/g/culture-maya/f/Ori');
		expect(await loadFigureSeo('culture-maya', 'Ori', url)).toMatchObject({
			title: 'Hearth - Space Map',
			canonical: `${ORIGIN}/g/culture-modern_iau/f/Ori/Orion`
		});
	});

	it('finds no page for a figure with no slug, or in an unknown culture', async () => {
		expect(await loadFigureSeo('culture-maya', '3', request('/g/x'))).toBeNull();
		expect(await loadFigureSeo('culture-other', '2', request('/g/x'))).toBeNull();
	});
});

describe('loadStarSeo', () => {
	const XS = 'https://xs.test';

	/** The object entry of STAR, whose Metadata row has `object`. */
	const STAR_ENTRY: Record<string, () => Response> = {
		'/v1/metadata.json': () => Response.json(METADATA),
		'/v1/objects/__global__/0.json.gz': () =>
			gz({ [`x-${STAR}`]: { id: `x-${STAR}`, type: 'star', name: 'Test Star' } }),
		'/v1/objects/en/0.json.gz': () =>
			gz({ [`x-${STAR}`]: { name: 'Teststern', description: 'star near the Sun' } })
	};

	/** The synthetic extrasolar export at XS, and the object entries at DATA;
	 *  `broken` paths answer 503, and all of DATA with `entryDown`. */
	function stubStars(
		options: {
			metaDistribution?: string;
			broken?: string[];
			stale?: string;
			entryDown?: boolean;
		} = {}
	) {
		const { meta, payloads } = syntheticExport(options);
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: string) => {
				const url = new URL(input);
				if (url.origin === DATA) {
					if (options.entryDown) return new Response('', { status: 503 });
					return STAR_ENTRY[url.pathname]?.() ?? new Response('', { status: 404 });
				}
				expect(url.origin).toBe(XS);
				const path = url.pathname.replace(/^\/v1\/x\//, '');
				if (options.broken?.includes(path)) return new Response('', { status: 503 });
				if (path === 'metadata.json') return Response.json(meta);
				const payload = payloads[path];
				if (!payload) return new Response('', { status: 404 });
				const bytes = Uint8Array.from(payload);
				if (options.stale === path) bytes.set(new TextEncoder().encode('f'.repeat(16)), 8);
				return new Response(gzipSync(bytes));
			})
		);
	}

	beforeEach(() => configureHost({ dataUrl: DATA, tilesUrl: XS, textures: 'site-only' }));

	it('takes the title and canonical link from the Metadata row', async () => {
		stubStars();
		const page = await loadStarSeo(String(SECOND), request(`/x/${SECOND}`));
		expect(page).toEqual({
			kind: 'page',
			seo: {
				title: `Star ${SECOND} - Space Map`,
				description: expect.stringContaining(`Star ${SECOND}`),
				canonical: `${ORIGIN}/x/${SECOND}/Star%20${SECOND}`,
				ogType: 'article'
			}
		});
		// The Metadata table alone: no data table and no object entry is read.
		const urls = vi.mocked(fetch).mock.calls.map(([input]) => new URL(String(input)));
		expect(urls.some((u) => u.pathname.includes('point-source'))).toBe(false);
		expect(urls.some((u) => u.origin === DATA)).toBe(false);
	});

	it('takes the name and the Wikidata description of its object entry', async () => {
		stubStars();
		const page = await loadStarSeo(String(STAR), request(`/x/${STAR}`));
		expect(page).toEqual({
			kind: 'page',
			seo: {
				title: 'Teststern - Space Map',
				description: 'Star near the Sun',
				canonical: `${ORIGIN}/x/${STAR}/Teststern`,
				ogType: 'article'
			}
		});
	});

	it('takes the Metadata row when its object entry does not load', async () => {
		stubStars({ entryDown: true });
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		const page = await loadStarSeo(String(STAR), request(`/x/${STAR}`));
		expect(page).toEqual({
			kind: 'page',
			seo: {
				title: 'Test Star - Space Map',
				description: expect.stringContaining('Test Star'),
				canonical: `${ORIGIN}/x/${STAR}/Test%20Star`,
				ogType: 'article'
			}
		});
	});

	it('takes its card image from its page record, without the bundles', async () => {
		stubStars();
		stubPages({
			[`o/x-${STAR}`]: {
				v: 'img1',
				global: {
					name: 'Test Star',
					type: 'star',
					images: [{ file: 'Star.jpg', kind: 'photo', attr: 'free', variants: { m: 'webp' } }]
				},
				localized: { en: { description: 'star near the Sun' } },
				credits: {}
			}
		});
		const page = await loadStarSeo(String(STAR), request(`/x/${STAR}`));
		expect(page).toMatchObject({
			kind: 'page',
			seo: {
				title: 'Test Star - Space Map',
				description: 'Star near the Sun',
				image: expect.stringContaining('/v1/images/Star.jpg/m.webp?v=img1')
			}
		});
		const urls = vi.mocked(fetch).mock.calls.map(([input]) => new URL(String(input)));
		expect(urls.some((u) => u.origin === DATA)).toBe(false);
	});

	it("sends an alias to its live ID's page, query and all", async () => {
		stubStars();
		const url = new URL(`${ORIGIN}/x/${ALIAS}/Old?at=now,1,2,3`);
		expect(await loadStarSeo(String(ALIAS), url)).toEqual({
			kind: 'alias',
			location: `/x/${STAR}/Test%20Star?at=now,1,2,3`
		});
	});

	it('has no page for a retired ID, or where the host may not show the table', async () => {
		stubStars();
		expect(await loadStarSeo(String(RETIRED), request(`/x/${RETIRED}`))).toBeNull();
		configureHost({ dataUrl: DATA, tilesUrl: XS, textures: 'open' });
		stubStars({ metaDistribution: 'non-commercial' });
		expect(await loadStarSeo(String(STAR), request(`/x/${STAR}`))).toBeNull();
	});

	it('throws where the export cannot be read, or a file is from another export', async () => {
		stubStars({ broken: ['metadata.json'] });
		await expect(loadStarSeo(String(STAR), request(`/x/${STAR}`))).rejects.toThrow();
		stubStars({ stale: 'metadata/0/0.bin.gz' });
		await expect(loadStarSeo(String(STAR), request(`/x/${STAR}`))).rejects.toThrow('token');
	});
});

describe('loadStarSeo on a galaxy', () => {
	const XS = 'https://xs.test';
	const entry = (localized: object): Record<string, () => Response> => ({
		'/v1/metadata.json': () => Response.json(METADATA),
		'/v1/objects/__global__/0.json.gz': () =>
			gz({ [`x-${GALAXY}`]: { id: `x-${GALAXY}`, type: 'galaxy', name: 'Milky Way' } }),
		'/v1/objects/en/0.json.gz': () => gz({ [`x-${GALAXY}`]: localized })
	});

	/** The galaxy export at XS, and its object entry at DATA. With `hero`, the
	 *  galaxy tree names a survey picture, with these bytes or with none. */
	function stubGalaxy(localized: object | null, hero?: Uint8Array | null) {
		const { meta, payloads } = galaxyExport();
		if (hero !== undefined) {
			const image = { tree: 'gximg', hero: 'hero/{id}.webp', token: 'img', distribution: 'open' };
			meta.trees[GALAXY_TREE] = { image } as unknown as ExtrasolarTree;
		}
		const files = localized ? entry(localized) : {};
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: string) => {
				const url = new URL(input);
				if (url.origin === DATA)
					return files[url.pathname]?.() ?? new Response('', { status: 404 });
				if (hero && url.pathname === `/v1/gximg/hero/${GALAXY}.webp`) {
					return new Response(Uint8Array.from(hero));
				}
				const path = url.pathname.replace(/^\/v1\/x\//, '');
				if (path === 'metadata.json') return Response.json(meta);
				const payload = payloads[path];
				return payload ? new Response(gzipSync(payload)) : new Response('', { status: 404 });
			})
		);
	}

	beforeEach(() => configureHost({ dataUrl: DATA, tilesUrl: XS, textures: 'site-only' }));

	it('takes the name and the Wikidata description of its entry, as a star does', async () => {
		stubGalaxy({ name: 'Voie lactée', description: 'galaxie contenant le Système solaire' });
		const page = await loadStarSeo(String(GALAXY), request(`/x/${GALAXY}`));
		expect(page).toEqual({
			kind: 'page',
			seo: {
				title: 'Voie lactée - Space Map',
				description: 'Galaxie contenant le Système solaire',
				canonical: `${ORIGIN}/x/${GALAXY}/Voie%20lact%C3%A9e`,
				ogType: 'article'
			}
		});
	});

	it('writes the description of a galaxy, not of a star, where Wikidata has none', async () => {
		stubGalaxy({});
		const page = await loadStarSeo(String(GALAXY), request(`/x/${GALAXY}`));
		const seo = page?.kind === 'page' ? page.seo : null;
		expect(seo?.title).toBe('Milky Way - Space Map');
		expect(seo?.description).toBe(m.seo_galaxy_description({ name: 'Milky Way' }));
		expect(seo?.description).not.toBe(m.seo_star_description({ name: 'Milky Way' }));
	});

	const credit = (artist: string) => {
		const json = JSON.stringify({
			source_url: 'https://survey.test',
			license: { name: 'CC BY 4.0' },
			artist
		});
		return new TextEncoder().encode(`RIFF....SPACEMAP-META:v1:${json.length}:${json}`);
	};
	const HERO = `https://xs.test/v1/gximg/hero/${GALAXY}.webp?v=img`;

	it('takes its survey picture as its card image, credited, with no object entry', async () => {
		stubGalaxy(null, credit('Survey team'));
		const page = await loadStarSeo(String(GALAXY), request(`/x/${GALAXY}`));
		const seo = page?.kind === 'page' ? page.seo : null;
		expect(seo?.image).toBe(HERO);
		expect(seo?.description).toMatch(/^Image: Survey team \(CC BY 4\.0\)\. /);
	});

	it('leads with a photograph of its entry over its survey picture', async () => {
		stubGalaxy({}, credit('Survey team'));
		stubPages({
			[`o/x-${GALAXY}`]: {
				v: 'img1',
				global: {
					name: 'Milky Way',
					images: [
						{
							file: 'Sky.jpg',
							kind: 'photo',
							attr: 'credit',
							variants: { m: 'webp' },
							survey: true
						},
						{ file: 'Photo.jpg', kind: 'photo', attr: 'credit', variants: { m: 'webp' } }
					]
				},
				localized: {},
				credits: { 'Photo.jpg': { license: { name: 'CC0' }, artist: 'Photographer' } }
			}
		});
		const page = await loadStarSeo(String(GALAXY), request(`/x/${GALAXY}`));
		const seo = page?.kind === 'page' ? page.seo : null;
		expect(seo?.image).toContain('/v1/images/Photo.jpg/m.webp');
		expect(seo?.description).toMatch(/^Image: Photographer/);
	});

	it('falls back to the pictures of its entry where its survey picture is missing', async () => {
		stubGalaxy({}, null);
		stubPages({
			[`o/x-${GALAXY}`]: {
				v: 'img1',
				global: {
					name: 'Milky Way',
					images: [
						{
							file: 'Sky.jpg',
							kind: 'photo',
							attr: 'credit',
							variants: { m: 'webp' },
							survey: true
						}
					]
				},
				localized: {},
				credits: { 'Sky.jpg': { license: { name: 'CC BY 4.0' }, artist: 'SDSS' } }
			}
		});
		const page = await loadStarSeo(String(GALAXY), request(`/x/${GALAXY}`));
		const seo = page?.kind === 'page' ? page.seo : null;
		expect(seo?.image).toContain('/v1/images/Sky.jpg/m.webp');
		expect(seo?.description).toMatch(/^Image: SDSS/);
	});

	it('has no card image where its survey picture is missing', async () => {
		stubGalaxy(null, null);
		const page = await loadStarSeo(String(GALAXY), request(`/x/${GALAXY}`));
		const seo = page?.kind === 'page' ? page.seo : null;
		expect(seo?.image).toBeUndefined();
		expect(seo?.description).toBe(m.seo_galaxy_description({ name: 'Milky Way' }));
	});
});

describe('loadPlanetSeo', () => {
	const XS = 'https://xs.test';
	const TOKEN = '0000000000000000';
	const META = {
		format: 1,
		exported: '',
		registry: { ingest: 1, host: 'test' },
		tables: {},
		trees: {},
		credits: [],
		planets: {
			token: TOKEN,
			index: 'planets/index.json.gz',
			system: 'planets/{key}.json.gz',
			systems: 2,
			hosts: 3,
			planets: 5,
			distribution: 'non-commercial'
		}
	};
	/** The pulsar of the index, whose number 3 is an alias of 2. */
	const PULSAR: PlanetSystem = {
		token: TOKEN,
		system: 1091633172,
		hosts: [
			{
				...ALPHA_CEN.hosts[0],
				id: 1091633172,
				name: 'PSR B0943+10',
				names: { ru: 'PSR B0943+10 (пульсар)' },
				planets: [1, 2]
			}
		],
		planets: [
			{ ...planet(1091633172, 1, null), names: { ru: 'PSR B0943+10 (пульсар) b' } },
			planet(1091633172, 2, null)
		]
	};
	const FILES: Record<string, unknown> = {
		'planets/index.json.gz': INDEX,
		'planets/27424668.json.gz': ALPHA_CEN,
		'planets/1091633172.json.gz': PULSAR
	};

	/** The planet files at XS; `broken` paths answer 503, `stale` ones carry another token. */
	function stubPlanets(options: { broken?: string[]; stale?: string } = {}) {
		vi.stubGlobal(
			'fetch',
			vi.fn(async (input: string) => {
				const url = new URL(input);
				expect(url.origin).toBe(XS);
				const path = url.pathname.replace(/^\/v1\/x\//, '');
				if (options.broken?.includes(path)) return new Response('', { status: 503 });
				if (path === 'metadata.json') return Response.json(META);
				const file = FILES[path] as { token: string } | undefined;
				if (!file) return new Response('', { status: 404 });
				const token = options.stale === path ? 'f'.repeat(16) : file.token;
				return gz({ ...file, token });
			})
		);
	}
	const planetRequest = (path: string, query = '') =>
		new URL(`${ORIGIN}${path}/Planet%20Nine%20Found${query}`);

	beforeEach(() => configureHost({ dataUrl: DATA, tilesUrl: XS, textures: 'site-only' }));

	it('takes the title and canonical link from the system file', async () => {
		stubPlanets();
		expect(await loadPlanetSeo(27424668, 1, planetRequest('/x/27424668/b/1'))).toEqual({
			kind: 'page',
			seo: {
				title: 'Planet 27424668 1 - Space Map',
				description: expect.stringContaining('Planet 27424668 1'),
				canonical: `${ORIGIN}/x/27424668/b/1/Planet%2027424668%201`,
				ogType: 'article'
			}
		});
		// The second star of a system file has pages of its own.
		const toliman = await loadPlanetSeo(564339647, 1, planetRequest('/x/564339647/b/1'));
		expect(toliman).toMatchObject({ seo: { title: 'Planet 564339647 1 - Space Map' } });
	});

	it('names the planet and its star in the language of the request', async () => {
		stubPlanets();
		configureHost({ dataUrl: DATA, tilesUrl: XS, textures: 'site-only', locale: () => 'ru' });
		const page = await loadPlanetSeo(1091633172, 1, planetRequest('/x/1091633172/b/1'));
		expect(page).toMatchObject({
			kind: 'page',
			seo: {
				title: 'PSR B0943+10 (пульсар) b - Space Map',
				canonical: `${ORIGIN}/x/1091633172/b/1/${encodeURIComponent('PSR B0943+10 (пульсар) b')}`
			}
		});
		expect(page?.kind === 'page' && page.seo.description).toContain('PSR B0943+10 (пульсар)');
	});

	it("sends an alias number to its live planet's page, query and all", async () => {
		stubPlanets();
		const url = planetRequest('/x/1091633172/b/3', '?at=now,1,2,3');
		expect(await loadPlanetSeo(1091633172, 3, url)).toEqual({
			kind: 'alias',
			location: '/x/1091633172/b/2/Planet%201091633172%202?at=now,1,2,3'
		});
	});

	it('sends an alias to its live planet on another host', async () => {
		stubPlanets();
		const url = planetRequest(`/x/${MERGED_HOST}/b/1`, '?at=now,1,2,3');
		expect(await loadPlanetSeo(MERGED_HOST, 1, url)).toEqual({
			kind: 'alias',
			location: '/x/27424668/b/2/Planet%2027424668%202?at=now,1,2,3'
		});
		expect(await loadPlanetSeo(MERGED_HOST, 2, planetRequest(`/x/${MERGED_HOST}/b/2`))).toBeNull();
	});

	it('has no page for a number the star never had, or a star with no planets', async () => {
		stubPlanets();
		expect(await loadPlanetSeo(27424668, 9, planetRequest('/x/27424668/b/9'))).toBeNull();
		expect(await loadPlanetSeo(22137869, 1, planetRequest('/x/22137869/b/1'))).toBeNull();
	});

	it('throws where the export cannot be read, or a file is from another export', async () => {
		stubPlanets({ broken: ['planets/index.json.gz'] });
		await expect(loadPlanetSeo(27424668, 1, planetRequest('/x/27424668/b/1'))).rejects.toThrow();
		stubPlanets({ stale: 'planets/27424668.json.gz' });
		await expect(loadPlanetSeo(27424668, 1, planetRequest('/x/27424668/b/1'))).rejects.toThrow(
			'token'
		);
	});
});
