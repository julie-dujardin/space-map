import { afterEach, describe, expect, it, vi } from 'vitest';
import { configureHost } from '#lib/host.ts';
import { fetchImageMetadata, imageSrcset, pickImageUrl } from '#lib/fetch/objects/images.ts';
import { Container } from './container';
import type { GalaxyImages } from './files';
import {
	catalogueCounts,
	centralHoleId,
	galaxyHero,
	galaxyRow,
	hostDistance,
	hostGalaxy,
	isGalaxy,
	xRayCandidates,
	xRayMembers
} from './galaxies';
import { ExtrasolarLookup, hasDistance, homeRow, starDistance, type LookupSource } from './lookup';
import { own } from './__fixtures__/export';
import {
	ABOUT_KINDS,
	GALAXY,
	GALAXY_FAMILIES,
	GALAXY_FAMILIES_ESTIMATED,
	galaxyExport,
	galaxyRecord
} from './__fixtures__/galaxy';
import { pointSourceRecord, tableRow, valueColumns } from './__fixtures__/record';
import { idOf, table } from './__fixtures__/synthetic';

/** The galaxy export behind a lookup source, with the paths it reads. */
function source(): LookupSource & { reads: string[] } {
	const { meta, payloads } = galaxyExport();
	const files = Object.fromEntries(
		Object.entries(payloads).map(([path, payload]) => [path, new Container(own(payload))])
	);
	const reads: string[] = [];
	return {
		reads,
		metadata: async () => meta,
		file: async (path) => {
			reads.push(path);
			const file = files[path];
			if (!file) throw new Error(`${path} returned 404`);
			return file;
		},
		allowed: () => true
	};
}

describe('the lookup of a galaxy', () => {
	it('reads its Metadata row and its Redshift row, the home table that metadata.json names', async () => {
		const from = source();
		const result = await new ExtrasolarLookup(from).lookup(String(GALAXY));
		expect(result.kind).toBe('live');
		if (result.kind !== 'live') return;
		const { record } = result;
		expect(record.home).toBe('redshift');
		expect(record.metadata.class).toBe('galaxy');
		expect(record.metadata.mask).toBe(16);
		expect(record.metadata.object).toBe(true);
		expect([...record.rows.keys()]).toEqual(['redshift']);
		expect(isGalaxy(record)).toBe(true);
		expect(new Set(from.reads)).toEqual(
			new Set([
				'metadata/split.bin.gz',
				'redshift/split.bin.gz',
				'metadata/0/0.bin.gz',
				'redshift/0/0.bin.gz'
			])
		);
	});

	it('reads its galaxy family masks whole', async () => {
		const result = await new ExtrasolarLookup(source()).lookup(String(GALAXY));
		const metadata = result.kind === 'live' ? result.record.metadata : null;
		expect(metadata?.galaxyFamilies).toBe(GALAXY_FAMILIES);
		expect(metadata?.galaxyFamiliesEstimated).toBe(GALAXY_FAMILIES_ESTIMATED);
	});

	it('gives no page to a table-4 ID that was never minted', async () => {
		const result = await new ExtrasolarLookup(source()).lookup(String(idOf(7, 4)));
		expect(result).toEqual({ kind: 'missing', reason: 'no-row' });
	});

	it('knows no table 4 in an export from before the galaxies', async () => {
		const from = source();
		const meta = (await from.metadata())!;
		const tables = Object.fromEntries(
			Object.entries(meta.tables).filter(([slug]) => slug !== 'redshift')
		);
		from.metadata = async () => ({ ...meta, tables });
		const result = await new ExtrasolarLookup(from).lookup(String(GALAXY));
		expect(result).toEqual({ kind: 'missing', reason: 'id' });
	});
});

describe('the Redshift row of a galaxy', () => {
	it('reads each column group, a float32 at the figures it holds', async () => {
		const result = await new ExtrasolarLookup(source()).lookup(GALAXY);
		const row = result.kind === 'live' ? galaxyRow(result.record) : null;
		expect(row).toEqual({
			ra: 266.4168076,
			dec: -29.007839,
			positionSource: 'galaxy-literature',
			distance: { value: 8277, lower: 8243, upper: 8311 },
			distanceMethod: 'dynamical',
			adopted: { pc: 8277, error: null, method: null },
			lightTravelTime: null,
			redshift: null,
			measured: null,
			w1: null,
			v: null,
			shape: null,
			morphologicalType: 'SAB(rs)bc',
			morphologySource: 'galaxy-literature',
			stellarMass: { value: 5.04e10, lower: 4.52e10, upper: 5.47e10 },
			totalMass: { value: 1.08e12, lower: 0.94e12, upper: 1.28e12 },
			starFormationRate: { value: 1.65, lower: 1.46, upper: 1.84 },
			bar: null,
			ring: null,
			interacting: null,
			inVoid: null,
			activityClass: null,
			radioClass: null,
			absoluteV: null
		});
	});

	it('reads the kind values with the catalogue of each flag', () => {
		const row = galaxyRow(
			galaxyRecord([
				{ name: 'bar', type: 'bool', values: [true] },
				{ name: 'bar_source', type: 'dict', values: ['galaxy-zoo-desi'] },
				{ name: 'ring', type: 'bool', values: [false] },
				{ name: 'ring_source', type: 'dict', values: ['buta-2015'] },
				{ name: 'interacting', type: 'bool', values: [null] },
				{ name: 'interaction_source', type: 'dict', values: [null] },
				{ name: 'in_void', type: 'bool', values: [true] },
				{ name: 'void_source', type: 'dict', values: ['pustilnik-2019'] },
				{ name: 'activity_class', type: 'dict', values: ['seyfert-1.9'] },
				{ name: 'radio_class', type: 'dict', values: ['fsrq'] },
				{ name: 'dwarf_sample', type: 'dict', values: ['dwarf_mw'] },
				{ name: 'absolute_v_mag', type: 'float32', values: [-5.4] }
			])
		);
		expect(row).toMatchObject({
			bar: { value: true, source: 'galaxy-zoo-desi' },
			ring: { value: false, source: 'buta-2015' },
			interacting: null,
			inVoid: { value: true, source: 'pustilnik-2019' },
			activityClass: 'seyfert-1.9',
			radioClass: 'fsrq',
			absoluteV: -5.4
		});
	});

	it('leaves a group with no value null', () => {
		const row = galaxyRow(
			galaxyRecord([
				{ name: 'ra', type: 'float64', values: [10] },
				{ name: 'dec', type: 'float64', values: [20] },
				{ name: 'stellar_mass', type: 'float32', values: [null] }
			])
		);
		expect(row).toMatchObject({ ra: 10, distance: null, stellarMass: null, totalMass: null });
		expect(row?.morphologicalType).toBeNull();
	});

	it('is null for a star, and for a galaxy whose table the host may not show', () => {
		expect(galaxyRow(pointSourceRecord([]))).toBeNull();
		expect(isGalaxy(pointSourceRecord([]))).toBe(false);
		expect(galaxyRow({ ...galaxyRecord(), rows: new Map() })).toBeNull();
	});

	it('places the galaxy as a star is placed, at the distance of its point', () => {
		const record = galaxyRecord();
		expect(hasDistance(record)).toBe(true);
		expect(starDistance(homeRow(record)!, null)).toMatchObject({
			pc: 8277,
			lower: 8243,
			upper: 8311,
			source: 'galaxy-literature'
		});
	});
});

describe('what the catalogue holds', () => {
	it('counts the stars, the star systems and the planets as /about/data does', () => {
		expect(catalogueCounts(ABOUT_KINDS)).toEqual({
			stars: 180_622_691,
			starSystems: 1_689_592,
			planets: 7_538
		});
	});

	it('has no count for a kind that the report lacks', () => {
		expect(catalogueCounts([{ id: 'star', count: 3 }])).toEqual({
			stars: 3,
			starSystems: null,
			planets: null
		});
	});
});

describe('the central black hole of a galaxy', () => {
	it('is the member at home in the Black-hole mass table', () => {
		const tables = { 'black-hole-mass': table('black-hole-mass', 11, 'e'.repeat(16)) };
		const hole = idOf(3, 11);
		expect(centralHoleId([idOf(0, 1), hole, idOf(1, 1)], { tables })).toBe(hole);
		expect(centralHoleId([idOf(0, 1)], { tables })).toBeNull();
		expect(centralHoleId([hole], { tables: {} })).toBeNull();
	});
});

describe('the X-ray sources of a galaxy', () => {
	const tables = {
		'point-source': table('point-source', 1, 'a'.repeat(16)),
		system: table('system', 3, 'b'.repeat(16)),
		ulx: table('ulx', 12, 'c'.repeat(16))
	};
	const compact_families = [
		{ slug: 'x-ray-binary', wikidata: [], parents: [], published: 1, estimated: 0 },
		{ slug: 'ultraluminous-x-ray-source', wikidata: [], parents: [], published: 1, estimated: 0 }
	];
	const [satellite, binary, star, simbadUlx] = [idOf(0, 4), idOf(1, 3), idOf(2, 1), idOf(3, 1)];
	const [ulxA, ulxB] = [idOf(4, 12), idOf(5, 12)];
	const members = [satellite, ulxA, binary, star, ulxB, simbadUlx];
	/** The records of the stars and systems, by their compact families. */
	const families: Record<number, bigint> = { [binary]: 1n, [star]: 0n, [simbadUlx]: 2n };
	const lookup = {
		many: async (ids: readonly number[]) =>
			ids.map((id) => ({
				kind: 'live' as const,
				record: {
					...pointSourceRecord([]),
					id,
					metadata: {
						...pointSourceRecord([]).metadata,
						compactFamilies: families[id],
						compactFamiliesEstimated: 0n
					}
				}
			}))
	};

	it('can be any ULX candidate, star or system among its members', () => {
		expect(xRayCandidates(members, { tables })).toEqual(
			new Set([ulxA, binary, star, ulxB, simbadUlx])
		);
	});

	it('are its X-ray binaries and its stars that are ULXs, then its ULX candidates', async () => {
		expect(await xRayMembers(members, { tables, compact_families }, lookup)).toEqual([
			binary,
			simbadUlx,
			ulxA,
			ulxB
		]);
	});
});

describe('the galaxy of a record', () => {
	const GALAXY_ID = 67887833;
	const ROOT = 30619198169;
	const at = (id: number, parent: number | null, system: number | null = null) => {
		const base = pointSourceRecord([]);
		return { ...base, id, metadata: { ...base.metadata, id, parent, system } };
	};
	const records = new Map([
		[GALAXY_ID, at(GALAXY_ID, null)],
		[ROOT, at(ROOT, GALAXY_ID)]
	]);
	const reads: number[] = [];
	const lookup = {
		live: async (id: string | number) => {
			reads.push(Number(id));
			const record = records.get(Number(id));
			return record
				? { kind: 'live' as const, record }
				: { kind: 'missing' as const, reason: 'no-row' as const };
		}
	};

	it('is its parent, or for a held star the parent of its root', async () => {
		expect((await hostGalaxy(at(ROOT, GALAXY_ID), lookup))?.id).toBe(GALAXY_ID);
		reads.length = 0;
		expect((await hostGalaxy(at(587981529, null, ROOT), lookup))?.id).toBe(GALAXY_ID);
		expect(reads).toEqual([ROOT, GALAXY_ID]);
	});

	it('is none for a record with no parent or one the lookup cannot find', async () => {
		expect(await hostGalaxy(at(1, null), lookup)).toBeNull();
		expect(await hostGalaxy(at(1, 5), lookup)).toBeNull();
	});
});

describe('what gives the distance of the galaxy of a record', () => {
	const at = (id: number, parent: number | null, home: string, values = {}) => {
		const base = pointSourceRecord([]);
		return {
			...base,
			id,
			home,
			metadata: { ...base.metadata, id, parent },
			rows: new Map([[home, tableRow(home, 4, valueColumns(values))]])
		};
	};
	const [STAR, SATELLITE, HOST, GROUP, MILKY_WAY] = [1, 2, 3, 4, 5];
	const listed = { adopted_method: 'dynamical', distance_method: 'dynamical' };
	const records = new Map([
		[SATELLITE, at(SATELLITE, HOST, 'redshift', { adopted_method: 'group' })],
		[HOST, at(HOST, GROUP, 'redshift', { adopted_method: 'group' })],
		[GROUP, at(GROUP, null, 'galaxy-group')],
		[MILKY_WAY, at(MILKY_WAY, GROUP, 'redshift', listed)]
	]);
	const lookup = {
		live: async (id: string | number) => {
			const record = records.get(Number(id));
			return record
				? { kind: 'live' as const, record }
				: { kind: 'missing' as const, reason: 'no-row' as const };
		}
	};
	const noWorks = async () => {
		throw new Error('no distance of the galaxy list');
	};

	it("is the group above the galaxy, through its hosts, for a group's distance", async () => {
		const found = await hostDistance(at(STAR, SATELLITE, 'ulx'), lookup, noWorks);
		expect([found?.galaxy.id, found?.group?.id, found?.works]).toEqual([SATELLITE, GROUP, []]);
	});

	it("reads the galaxy's works for a distance of the galaxy list only", async () => {
		const gravity = { short: 'GRAVITY 2022', title: 'R0', url: 'https://doi.org/g' };
		const found = await hostDistance(at(STAR, MILKY_WAY, 'black-hole-mass'), lookup, async () => [
			gravity
		]);
		expect([found?.group, found?.works]).toEqual([null, [gravity]]);
	});
});

describe('galaxyHero', () => {
	const IMAGES: GalaxyImages = {
		tree: 'gximg',
		card: 'card/{id}.webp',
		map: 'map/{id}.webp',
		hero: 'hero/{id}.webp',
		token: 'tok',
		distribution: 'non-commercial',
		tiers: { 9: 'non-commercial' }
	};
	const HERO_URL = 'https://tiles.test/v1/gximg/hero/7.webp?v=tok';

	afterEach(() => {
		configureHost({});
		vi.unstubAllGlobals();
	});

	it('is the picture of the tree at its URL, credited, as its one variant', () => {
		configureHost({ tilesUrl: 'https://tiles.test', textures: 'open' });
		const hero = galaxyHero(IMAGES, 7)!;
		expect(hero).toEqual({
			file: 'hero/7.webp',
			url: HERO_URL,
			kind: 'photo',
			attr: 'credit',
			variants: { s: 'webp' }
		});
		const image = { ...hero, source_url: '' };
		expect([pickImageUrl(image, 2000), imageSrcset(image)]).toEqual([HERO_URL, `${HERO_URL} 512w`]);
	});

	it("is none where the host may not show the galaxy's tier, or the tree has none", () => {
		configureHost({ tilesUrl: 'https://tiles.test', textures: 'open' });
		expect(galaxyHero(IMAGES, 9)).toBeNull();
		expect(galaxyHero({ ...IMAGES, tiers: undefined }, 7)).toBeNull();
		expect(galaxyHero({ ...IMAGES, hero: undefined }, 7)).toBeNull();
		expect(galaxyHero(undefined, 7)).toBeNull();
		configureHost({ tilesUrl: 'https://tiles.test', textures: 'non-commercial' });
		expect(galaxyHero(IMAGES, 9)?.file).toBe('hero/9.webp');
	});

	it('takes its credit from its own file, and reads no sidecar', async () => {
		configureHost({ tilesUrl: 'https://tiles.test', textures: 'open' });
		const credit = { source_url: 'https://survey.test/terms', artist: 'Survey' };
		const json = JSON.stringify(credit);
		const bytes = new TextEncoder().encode(`RIFF....SPACEMAP-META:v1:${json.length}:${json}`);
		const image = { ...galaxyHero(IMAGES, 7)!, source_url: '' };
		const served = vi.fn<(url: string) => Promise<Response>>(async () => new Response(bytes));
		vi.stubGlobal('fetch', served);
		expect(await fetchImageMetadata(image)).toEqual(credit);
		const missing = vi.fn<(url: string) => Promise<Response>>(
			async () => new Response('', { status: 404 })
		);
		vi.stubGlobal('fetch', missing);
		expect(await fetchImageMetadata(image)).toBeNull();
		expect([...served.mock.calls, ...missing.mock.calls].map(([url]) => url)).toEqual([
			HERO_URL,
			HERO_URL
		]);
	});
});
