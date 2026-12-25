import { describe, expect, it, vi } from 'vitest';
import { Container, ContainerFormatError } from './container';
import { ExtrasolarStaleError, ExtrasolarStatusError } from './files';
import {
	ExtrasolarLookup,
	MANY_IN_FLIGHT,
	astrometricOrbit,
	distanceParallax,
	hasDistance,
	homeRow,
	starDistance,
	systemPrimary,
	withDistanceGroup,
	type LookupSource,
	type TableRow
} from './lookup';
import { timingRow } from './__fixtures__/binary-pulsar';
import {
	ALIAS,
	BINARY,
	ORBIT_FLAGS,
	RETIRED,
	SECOND,
	STAR,
	SYSTEM,
	WITH_TABLE_2,
	idOf,
	pointSourceRow,
	syntheticExport,
	type ObjectColumn
} from './__fixtures__/synthetic';
import { HAS_EXPORT, diskSource, own } from './__fixtures__/export';
import { pointSourceRecord, tableRow } from './__fixtures__/record';
import type { ColumnSpec } from './__fixtures__/writer';

// In level-0 pixel 0, the one tile of each synthetic table.
interface Synthetic {
	source: LookupSource & { reads: string[] };
	fail: Set<string>;
}

/** The synthetic export behind a lookup source. */
function synthetic(
	options: { metaDistribution?: string; tokenOff?: string; objectColumn?: ObjectColumn } = {}
): Synthetic {
	const { meta, payloads } = syntheticExport(options);
	const files = Object.fromEntries(
		Object.entries(payloads).map(([path, payload]) => [path, new Container(own(payload))])
	);
	const reads: string[] = [];
	const fail = new Set<string>();
	return {
		fail,
		source: {
			reads,
			metadata: async () => meta,
			file: async (path, token) => {
				reads.push(path);
				if (fail.has(path)) throw new Error(`${path} returned 503`);
				const file = files[path];
				if (!file) throw new Error(`${path} returned 404`);
				const found = options.tokenOff === path ? 'f'.repeat(16) : file.token;
				if (found !== token) throw new ExtrasolarStaleError(path, found, token);
				return file;
			},
			allowed: (entry) => entry.distribution !== 'site-only'
		}
	};
}

describe('ExtrasolarLookup on synthetic tiles', () => {
	it('fetches the Metadata row and the home row together, and only those', async () => {
		const { source } = synthetic();
		const result = await new ExtrasolarLookup(source).lookup(String(STAR));
		expect(result.kind).toBe('live');
		if (result.kind !== 'live') return;
		const { record } = result;
		expect(record.metadata.name).toBe('Test Star');
		expect(record.metadata.crossIds).toEqual([
			{ catalogue: 'gaia', release: 'dr4', catalogueId: '42' },
			{ catalogue: 'wikidata', release: 'qid', catalogueId: 'Q86' }
		]);
		expect(record.metadata.mask).toBe(2);
		expect(record.metadata.object).toBe(true);
		expect(record.metadata.radius).toEqual({ solar: expect.closeTo(1.711, 6), source: 'jmdc' });
		expect(record.home).toBe('point-source');
		expect(homeRow(record)?.number('parallax')).toBeCloseTo(379.21, 4);
		expect(starDistance(homeRow(record)!, null)?.pc).toBeCloseTo(1000 / 379.21, 4);
		expect(hasDistance(record)).toBe(true);
		expect(record.credits).toHaveLength(1);
		expect(new Set(source.reads)).toEqual(
			new Set([
				'metadata/split.bin.gz',
				'point-source/split.bin.gz',
				'metadata/0/0.bin.gz',
				'point-source/0/0.bin.gz'
			])
		);
	});

	it('fetches the other tables the mask names, where the host may show them', async () => {
		const { source } = synthetic();
		source.allowed = () => true;
		const result = await new ExtrasolarLookup(source).lookup(WITH_TABLE_2);
		expect(result.kind === 'live' && [...result.record.rows.keys()].sort()).toEqual([
			'binary-orbit',
			'point-source'
		]);
		const orbit = result.kind === 'live' ? result.record.rows.get('binary-orbit') : undefined;
		expect(orbit?.number('parallax')).toBe(7);
		expect(orbit?.text('nss_solution_type')).toBe('Orbital');
		expect(orbit?.bigint('flags')).toBe(ORBIT_FLAGS);
		const vector = orbit?.floats('corr_vec');
		expect(vector && [vector[0], Number.isNaN(vector[1]), vector[2], vector.length]).toEqual([
			0.5,
			true,
			-0.25,
			3
		]);
		expect(orbit?.floats('no_such_column')).toBeNull();

		const barred = synthetic();
		const second = await new ExtrasolarLookup(barred.source).lookup(WITH_TABLE_2);
		expect(second.kind === 'live' && [...second.record.rows.keys()]).toEqual(['point-source']);
		expect(barred.source.reads).not.toContain('binary-orbit/0/0.bin.gz');
	});

	it('reads a point that holds two stars, and a resolved system at home in table 3', async () => {
		const lookup = new ExtrasolarLookup(synthetic().source);
		const point = await lookup.lookup(BINARY);
		expect(point.kind === 'live' && [...point.record.rows.keys()].sort()).toEqual([
			'point-source',
			'system'
		]);
		if (point.kind !== 'live') return;
		expect(homeRow(point.record)?.slug).toBe('point-source');
		expect(hasDistance(point.record)).toBe(true);
		expect(systemPrimary(point.record)).toBe(BINARY);
		expect(point.record.metadata.system).toBe(SYSTEM);

		const resolved = await lookup.lookup(SYSTEM);
		expect(resolved.kind).toBe('live');
		if (resolved.kind !== 'live') return;
		const { record } = resolved;
		expect(record.home).toBe('system');
		expect(record.metadata.class).toBe('multiple star');
		// A node of a star system has no radius.
		expect(record.metadata.radius).toBeNull();
		expect(hasDistance(record)).toBe(true);
		expect(systemPrimary(record)).toBe(BINARY);
		expect(record.metadata.system).toBeNull();
		const row = homeRow(record)!;
		const [start, end] = row.container.list('members').items(row.row)!;
		const ids = row.container.ids('members.id');
		const kinds = row.container.dict('members.kind');
		expect([end - start, ids[start], kinds.get(start), kinds.get(start + 1)]).toEqual([
			2,
			BINARY,
			'system',
			'star'
		]);
	});

	it('answers an alias with its live ID, and live() follows it', async () => {
		const { source } = synthetic();
		const lookup = new ExtrasolarLookup(source);
		expect(await lookup.lookup(ALIAS)).toEqual({ kind: 'alias', id: ALIAS, target: STAR });
		const live = await lookup.live(ALIAS);
		expect(live.kind === 'live' && live.record.id).toBe(STAR);
	});

	it('gives no page to an ID with no Metadata row, or one this export cannot hold', async () => {
		const lookup = new ExtrasolarLookup(synthetic().source);
		expect(await lookup.lookup(RETIRED)).toEqual({ kind: 'missing', reason: 'no-row' });
		expect(await lookup.lookup(idOf(0, 4))).toEqual({ kind: 'missing', reason: 'id' });
		expect(await lookup.lookup('0')).toEqual({ kind: 'missing', reason: 'id' });
		expect(await lookup.lookup('0' + STAR)).toEqual({ kind: 'missing', reason: 'id' });
		expect(await lookup.lookup(1.5)).toEqual({ kind: 'missing', reason: 'id' });
	});

	it('bars every ID where the host may not show the Metadata table', async () => {
		const lookup = new ExtrasolarLookup(synthetic({ metaDistribution: 'site-only' }).source);
		expect(await lookup.lookup(STAR)).toEqual({ kind: 'missing', reason: 'barred' });
	});

	it('answers unconfigured where the host has no export', async () => {
		const { source } = synthetic();
		source.metadata = async () => null;
		expect(await new ExtrasolarLookup(source).lookup(STAR)).toEqual({
			kind: 'missing',
			reason: 'unconfigured'
		});
	});

	it('reads only the Metadata table for a page title', async () => {
		const { source } = synthetic();
		const result = await new ExtrasolarLookup(source).lookup(STAR, { data: false });
		expect(result.kind === 'live' && result.record.rows.size).toBe(0);
		expect(source.reads.sort()).toEqual(['metadata/0/0.bin.gz', 'metadata/split.bin.gz']);
	});

	it('reads exports from before the object column', async () => {
		const result = await new ExtrasolarLookup(
			synthetic({ objectColumn: 'object_file' }).source
		).lookup(STAR);
		expect(result.kind === 'live' && result.record.metadata.object).toBe(false);
	});

	it('reads 0 for the galaxy family masks of a tile with no such columns', async () => {
		const result = await new ExtrasolarLookup(synthetic().source).lookup(STAR);
		const metadata = result.kind === 'live' ? result.record.metadata : null;
		expect([metadata?.galaxyFamilies, metadata?.galaxyFamiliesEstimated]).toEqual([0n, 0n]);
	});

	it('reads exports from before object files were added', async () => {
		const result = await new ExtrasolarLookup(synthetic({ objectColumn: 'none' }).source).lookup(
			STAR
		);
		expect(result.kind === 'live' && result.record.metadata.object).toBe(false);
	});

	it('keeps the split tables and tiles, and a result', async () => {
		const { source } = synthetic();
		const lookup = new ExtrasolarLookup(source);
		await lookup.lookup(STAR);
		const after = source.reads.length;
		await lookup.lookup(SECOND);
		await lookup.lookup(STAR);
		expect(source.reads.length).toBe(after);
	});

	it('drops tiles past its limit, oldest first', async () => {
		const { source } = synthetic();
		const lookup = new ExtrasolarLookup(source, { tiles: 1, results: 1 });
		await lookup.lookup(STAR);
		const after = source.reads.length;
		await lookup.lookup(SECOND);
		expect(source.reads.length).toBe(after + 2);
	});

	it('keeps no failure: the next lookup reads again', async () => {
		const { source, fail } = synthetic();
		const lookup = new ExtrasolarLookup(source);
		fail.add('point-source/0/0.bin.gz');
		await expect(lookup.lookup(STAR)).rejects.toThrow('503');
		fail.clear();
		expect((await lookup.lookup(STAR)).kind).toBe('live');
	});

	it('rejects a file from another export', async () => {
		const lookup = new ExtrasolarLookup(synthetic({ tokenOff: 'metadata/0/0.bin.gz' }).source);
		await expect(lookup.lookup(STAR)).rejects.toBeInstanceOf(ExtrasolarStaleError);
	});
});

describe('many lookups', () => {
	it('gives the result of each ID, live or not', async () => {
		const lookup = new ExtrasolarLookup(synthetic().source);
		const found = await lookup.many([STAR, RETIRED, SECOND], { data: false });
		expect(found.map((r) => r?.kind)).toEqual(['live', 'missing', 'live']);
	});

	it('answers in the order of the IDs, null where a lookup fails, a few at a time', async () => {
		const lookup = new ExtrasolarLookup(synthetic().source);
		let running = 0;
		let most = 0;
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		vi.spyOn(lookup, 'lookup').mockImplementation(async (id) => {
			running++;
			most = Math.max(most, running);
			await new Promise((resolve) => setTimeout(resolve, Number(id) % 3));
			running--;
			if (Number(id) === 13) throw new Error('503');
			return { kind: 'alias', id: Number(id), target: Number(id) };
		});
		const ids = Array.from({ length: 40 }, (_, k) => k + 1);
		const found = await lookup.many(ids);
		expect(found.map((r) => (r?.kind === 'alias' ? r.id : null))).toEqual(
			ids.map((id) => (id === 13 ? null : id))
		);
		expect(most).toBe(MANY_IN_FLIGHT);
		vi.restoreAllMocks();
	});

	it('tells an ID that no later lookup can read from one that failed for now', async () => {
		const lookup = new ExtrasolarLookup(synthetic().source);
		vi.spyOn(console, 'warn').mockImplementation(() => {});
		const errors: Record<number, Error> = {
			1: new ExtrasolarStatusError('a', 404),
			2: new ContainerFormatError('payload too short'),
			3: new ExtrasolarStatusError('a', 503),
			4: new TypeError('Failed to fetch')
		};
		vi.spyOn(lookup, 'lookup').mockImplementation(async (id) => {
			throw errors[Number(id)];
		});
		const unreadable = { kind: 'missing', reason: 'unreadable' };
		expect(await lookup.many([1, 2, 3, 4])).toEqual([unreadable, unreadable, null, null]);
		vi.restoreAllMocks();
	});
});

describe('the distance of a binary star', () => {
	const single = (parallax: number, error: number): ColumnSpec[] => [
		{ name: 'parallax', type: 'float32', values: [parallax] },
		{ name: 'parallax_error', type: 'float32', values: [error] }
	];
	const orbit = (type: string, parallax: number, error: number): ColumnSpec[] => [
		{ name: 'nss_solution_type', type: 'dict', values: [type] },
		{ name: 'parallax_nss', type: 'float32', values: [parallax] },
		{ name: 'parallax_nss_error', type: 'float32', values: [error] }
	];

	it('takes the parallax of an astrometric orbit solution', () => {
		const types = ['Orbital', 'OrbitalAlternative', 'AstroSpectroSB1', 'AstroSpectroSB2', 'VIMO'];
		for (const type of types) {
			const record = pointSourceRecord(single(10, 0.125), [], orbit(type, 12.5, 0.0625));
			const solution = astrometricOrbit(record);
			expect(solution, type).not.toBeNull();
			expect(distanceParallax(homeRow(record)!, solution)).toEqual({
				parallax: 12.5,
				error: 0.0625,
				fromOrbit: true
			});
			expect(starDistance(homeRow(record)!, solution)?.pc).toBe(80);
		}
	});

	it('keeps the single-star parallax for another solution or a weak orbit parallax', () => {
		const spectroscopic = pointSourceRecord(single(10, 0.125), [], orbit('SB1', 12.5, 0.0625));
		expect(astrometricOrbit(spectroscopic)).toBeNull();
		// The export keeps no DR4 OrbitalPoorlyConstrained orbit.
		const poor = pointSourceRecord(
			single(10, 0.125),
			[],
			orbit('OrbitalPoorlyConstrained', 12.5, 0.0625)
		);
		expect(astrometricOrbit(poor)).toBeNull();
		const weak = pointSourceRecord(single(10, 0.125), [], orbit('Orbital', 0.5, 0.125));
		expect(distanceParallax(homeRow(weak)!, astrometricOrbit(weak))).toEqual({
			parallax: 10,
			error: 0.125,
			fromOrbit: false
		});
		expect(starDistance(homeRow(weak)!, null)?.pc).toBe(100);
	});

	it('gives no distance where the single-star parallax gives none, as the tree draws none', () => {
		const record = pointSourceRecord(single(0.5, 0.125), [], orbit('Orbital', 12.5, 0.0625));
		expect(starDistance(homeRow(record)!, astrometricOrbit(record))).toBeNull();
	});

	it("gives a planet host the orbit parallax before its catalogue's distance", () => {
		const host: ColumnSpec[] = [
			...single(0.5, 0.125),
			{ name: 'host_distance', type: 'float32', values: [70] },
			{ name: 'host_star_source', type: 'dict', values: ['nasa-exoplanet-archive'] }
		];
		const record = pointSourceRecord(host, [], orbit('Orbital', 12.5, 0.0625));
		const distance = starDistance(homeRow(record)!, astrometricOrbit(record));
		expect(distance && [distance.from, distance.pc]).toEqual(['parallax', 80]);
		expect(starDistance(homeRow(record)!, null)?.from).toBe('catalogue');
	});
});

describe.skipIf(!HAS_EXPORT)('ExtrasolarLookup on the real export', () => {
	const lookup = new ExtrasolarLookup(diskSource());

	it.each([
		[22137869, 'Sirius', 379.21],
		[20593262, 'Vega', 130.23],
		[27424668, 'Proxima Centauri', 768.0239],
		[564339647, 'Toliman', 796.92],
		[7544072308, 'Gaia DR4 6103567647708210176', 2.7403],
		[27879543, 'Gaia DR4 6103569159536374400', 0.31638]
	])('finds %i (%s)', async (starId, name, parallax) => {
		const result = await lookup.lookup(String(starId));
		expect(result.kind).toBe('live');
		if (result.kind !== 'live') return;
		expect(result.record.metadata.name).toBe(name);
		expect(result.record.metadata.class).toBe('star');
		expect(result.record.metadata.mask).toBe(2);
		expect(result.record.metadata.aliasTarget).toBeNull();
		expect(homeRow(result.record)?.number('parallax')).toBeCloseTo(parallax, 3);
	});

	it('names the catalogue ids of Proxima', async () => {
		const result = await lookup.lookup('27424668');
		const ids = result.kind === 'live' ? result.record.metadata.crossIds : [];
		expect(ids).toContainEqual({
			catalogue: 'gaia',
			release: 'dr3',
			catalogueId: '5853498713190525696'
		});
		expect(ids).toContainEqual({ catalogue: 'hip', release: '2007', catalogueId: '70890' });
	});

	it('gives no distance to a Hipparcos star with a parallax under 5σ', async () => {
		const result = await lookup.lookup('17174899');
		expect(result.kind === 'live' && hasDistance(result.record)).toBe(false);
	});

	it.each([
		[String(999 * 2 ** 29 + 22137869), 'no-row'],
		[String(30 * 2 ** 24 + 5), 'id'],
		['022137869', 'id'],
		['9007199254740992', 'id']
	])('has no page for %s', async (text, reason) => {
		expect(await lookup.lookup(text)).toEqual({ kind: 'missing', reason });
	});

	it('bars the IDs where the host may not show non-commercial tables', async () => {
		const barred = new ExtrasolarLookup(diskSource((entry) => entry.distribution === undefined));
		expect(await barred.lookup('22137869')).toEqual({ kind: 'missing', reason: 'barred' });
	});
});

describe("a star's distance, by the render tree's rule", () => {
	const from = (values: Record<string, number | string | boolean>) => {
		const distance = starDistance(pointSourceRow(values), null);
		return distance && [distance.from, distance.pc, distance.source];
	};
	const parallax = { parallax: 10, parallax_error: 0.1 };
	const group = { distance: 50, distance_source: 'hunt-reffert-2024' };
	const suspect = { astrometry_source: 'gaia-dr4', ruwe: 2 };
	const flagged = { ...suspect, simbad_photometry_source: 'simbad' };

	it('takes a trusted 5σ parallax before the group', () => {
		expect(from({ ...parallax, ...group })).toEqual(['parallax', 100, null]);
		const passes = { astrometry_source: 'gaia-dr4', ruwe: 1.4, unreliable_astrometry: false };
		expect(from({ ...parallax, ...group, ...passes })).toEqual(['parallax', 100, null]);
	});

	it("takes a measured parallax in the group that is more precise than the row's", () => {
		// α Cen B: Hipparcos 2007 ±3%, the 10 pc sample ±0.2%.
		const toliman = {
			astrometry_source: 'hipparcos-2007',
			parallax: 796.92,
			parallax_error: 25.9,
			distance: 1.3459,
			distance_lower: 1.3435,
			distance_upper: 1.3483,
			distance_source: 'reyle-2021',
			distance_method: 'parallax'
		};
		expect(from(toliman)?.[0]).toBe('group');
		expect(from(toliman)?.[1]).toBeCloseTo(1.3459, 4);
		const looser = { distance_lower: 45, distance_upper: 55, distance_method: 'parallax' };
		expect(from({ ...parallax, ...group, ...looser })).toEqual(['parallax', 100, null]);
	});

	it('takes the group over a Gaia parallax only when it is twice as precise', () => {
		const reyle = { distance: 50, distance_source: 'reyle-2021', distance_method: 'parallax' };
		const gaia = { ...parallax, astrometry_source: 'gaia-dr4' };
		const tight = { distance_lower: 49.8, distance_upper: 50.2 };
		const close = { distance_lower: 49.6, distance_upper: 50.4 };
		expect(from({ ...gaia, ...reyle, ...tight })?.[0]).toBe('group');
		expect(from({ ...gaia, ...reyle, ...close })?.[0]).toBe('parallax');
		const simbad = { ...parallax, astrometry_source: 'simbad' };
		expect(from({ ...simbad, ...reyle, ...close })?.[0]).toBe('group');
	});

	it("never takes SIMBAD's parallax over the row's own", () => {
		const simbadParallax = {
			distance: 50,
			distance_lower: 49.9,
			distance_upper: 50.1,
			distance_source: 'simbad-parallax',
			distance_method: 'parallax'
		};
		expect(from({ ...parallax, ...simbadParallax })).toEqual(['parallax', 100, null]);
	});

	it("weighs a compact object's own parallax against the Gaia parallax with no margin", () => {
		// The Gaia parallax is 1%: 0.8% wins, 1.2% loses.
		const gaia = { ...parallax, astrometry_source: 'gaia-dr4', distance_method: 'parallax' };
		const tight = { distance: 50, distance_lower: 49.6, distance_upper: 50.4 };
		const loose = { distance: 50, distance_lower: 49.4, distance_upper: 50.6 };
		for (const distance_source of ['watchdog', 'atnf-psrcat']) {
			expect(from({ ...gaia, ...tight, distance_source })?.[0]).toBe('group');
			expect(from({ ...gaia, ...loose, distance_source })?.[0]).toBe('parallax');
		}
	});

	it("takes an X-ray binary's cluster over the Gaia parallax, and no other distance", () => {
		const gaia = { ...parallax, astrometry_source: 'gaia-dr4' };
		const xRay = { distance: 50, distance_source: 'fortin-lmxb' };
		const loose = { distance_lower: 40, distance_upper: 60 };
		const tight = { distance_lower: 49.9, distance_upper: 50.1 };
		expect(from({ ...gaia, ...xRay, ...loose, distance_method: 'cluster' })?.[0]).toBe('group');
		for (const distance_method of ['independent', 'estimate', 'geometric', 'galaxy']) {
			expect(from({ ...gaia, ...xRay, ...tight, distance_method })?.[0]).toBe('parallax');
		}
	});

	it('keeps the parallax before a more precise distance from a prior or a cluster', () => {
		const tight = { distance_lower: 49.9, distance_upper: 50.1 };
		for (const distance_method of ['geometric', 'cluster']) {
			expect(from({ ...parallax, ...group, ...tight, distance_method })).toEqual([
				'parallax',
				100,
				null
			]);
		}
	});

	it('takes a distance from a paper before any parallax', () => {
		const paper = { distance: 2350, distance_source: 'literature' };
		expect(from({ ...parallax, ...paper })).toEqual(['group', 2350, 'literature']);
		expect(from({ ...parallax, ...paper, ...flagged })).toEqual(['group', 2350, 'literature']);
	});

	it('takes the group where the parallax is under 5σ', () => {
		const weak = { parallax: 0.1, parallax_error: 0.1 };
		expect(from({ ...weak, ...group })).toEqual(['group', 50, 'hunt-reffert-2024']);
		expect(from(weak)).toBeNull();
	});

	it("keeps a distance group's published percentiles", () => {
		const distance = starDistance(
			pointSourceRow({
				distance: 1220,
				distance_lower: 1200,
				distance_upper: 1230,
				distance_lower_percentile: 2.5,
				distance_upper_percentile: 97.5,
				distance_source: 'literature'
			}),
			null
		);
		expect(distance).toMatchObject({ lowerPercentile: 2.5, upperPercentile: 97.5 });
	});

	it('takes the group before a flagged parallax, then the parallax', () => {
		expect(from({ ...parallax, ...group, ...flagged })).toEqual(['group', 50, 'hunt-reffert-2024']);
		expect(from({ ...parallax, ...flagged })).toEqual(['suspect parallax', 100, null]);
		const unreliable = { ...flagged, ruwe: 1, unreliable_astrometry: true };
		expect(from({ ...parallax, ...unreliable })).toEqual(['suspect parallax', 100, null]);
	});

	it('gives a flagged row no distance without a Hipparcos, SIMBAD or planet match', () => {
		expect(from({ ...parallax, ...group, ...suspect })).toBeNull();
		const hipparcos = { ...suspect, hipparcos_photometry_source: 'hipparcos-2007' };
		expect(from({ ...parallax, ...hipparcos })?.[0]).toBe('suspect parallax');
		const paper = { distance: 2350, distance_source: 'literature' };
		expect(from({ ...parallax, ...suspect, ...paper })).toEqual(['group', 2350, 'literature']);
	});

	it("gives a flagged row a distance when a white-dwarf spectrum or an X-ray binary's distance saw it", () => {
		const spectrum = { ...suspect, white_dwarf_spectrum_source: 'desi-white-dwarfs' };
		expect(from({ ...parallax, ...spectrum })?.[0]).toBe('suspect parallax');
		const xray = { distance: 8020, distance_source: 'fortin-lmxb' };
		expect(from({ ...parallax, ...suspect, ...xray })).toEqual(['group', 8020, 'fortin-lmxb']);
	});

	it('flags only a Gaia parallax', () => {
		const hipparcos = { astrometry_source: 'hipparcos-2007', ruwe: 2 };
		expect(from({ ...parallax, ...group, ...hipparcos })).toEqual(['parallax', 100, null]);
	});

	it("takes a planet host's catalogue distance after the group, before a suspect parallax", () => {
		const host = {
			host_distance: 40,
			host_distance_error: 2,
			host_star_source: 'nasa-exoplanet-archive'
		};
		expect(from({ ...host })).toEqual(['catalogue', 40, 'nasa-exoplanet-archive']);
		expect(starDistance(pointSourceRow(host), null)).toMatchObject({ lower: 38, upper: 42 });
		expect(from({ ...host, ...group })).toEqual(['group', 50, 'hunt-reffert-2024']);
		expect(from({ ...host, ...parallax, ...suspect })).toEqual([
			'catalogue',
			40,
			'nasa-exoplanet-archive'
		]);
	});
});

describe("a pulsar's Point source row with no distance group", () => {
	const rows = (ps: TableRow, timing = timingRow()) =>
		withDistanceGroup(
			new Map([
				['point-source', ps],
				['pulsar-timing', timing]
			])
		);
	const placed = (map: Map<string, TableRow>) => {
		const distance = starDistance(map.get('point-source')!, null);
		return (
			distance && [distance.pc, distance.source, map.get('point-source')!.text('distance_method')]
		);
	};

	it('reads the distance group of its Pulsar timing row', () => {
		expect(placed(rows(pointSourceRow({ ra: 1, dec: 2 })))).toEqual([1500, 'atnf-psrcat', 'ymw16']);
		expect(
			rows(pointSourceRow({ ra: 1, dec: 2 }))
				.get('point-source')!
				.number('ra')
		).toBe(1);
	});

	it('keeps its own group, and none where the timing row has none', () => {
		const own = pointSourceRow({ distance: 80, distance_source: 'literature' });
		expect(placed(rows(own))).toEqual([80, 'literature', null]);
		const none = rows(pointSourceRow({ ra: 1 }), timingRow({ distance: Number.NaN }));
		expect(starDistance(none.get('point-source')!, null)).toBeNull();
	});
});

describe("an X-ray binary's Point source row with no distance group", () => {
	const binary = (adopted: number | null, error: number | null = 15_700) =>
		tableRow('x-ray-binary', 9, [
			{ name: 'adopted_distance', type: 'float64', values: [adopted] },
			{ name: 'adopted_distance_error', type: 'float64', values: [error] },
			{ name: 'adopted_method', type: 'dict', values: ['galaxy'] },
			{ name: 'x_ray_binary_source', type: 'dict', values: ['xrb-papers'] }
		]);
	const point = (ps: TableRow, xrb: TableRow, timing?: TableRow) =>
		withDistanceGroup(
			new Map([
				['point-source', ps],
				['x-ray-binary', xrb],
				...(timing ? [['pulsar-timing', timing] as const] : [])
			])
		).get('point-source')!;

	it("reads its X-ray binary row's adopted distance, as `placement.xray_distances` does", () => {
		const ps = point(pointSourceRow({ ra: 23.5 }), binary(852_526));
		expect(starDistance(ps, null)).toMatchObject({
			from: 'group',
			pc: 852_526,
			lower: 852_526 - 15_700,
			upper: 852_526 + 15_700,
			source: 'xrb-papers'
		});
		expect(ps.text('distance_method')).toBe('galaxy');
		expect(ps.number('ra')).toBe(23.5);
	});

	it('has no bounds where the adopted distance has no error', () => {
		const ps = point(pointSourceRow({ ra: 23.5 }), binary(852_526, null));
		expect(starDistance(ps, null)).toMatchObject({ pc: 852_526, lower: null, upper: null });
	});

	it("keeps its own group, a timing row's first, and none with no adopted distance", () => {
		const own = point(pointSourceRow({ distance: 80, distance_source: 'literature' }), binary(1));
		expect(starDistance(own, null)).toMatchObject({ pc: 80, source: 'literature' });
		const timed = point(pointSourceRow({ ra: 1 }), binary(852_526), timingRow());
		expect(starDistance(timed, null)).toMatchObject({ pc: 1500, source: 'atnf-psrcat' });
		expect(starDistance(point(pointSourceRow({ ra: 1 }), binary(null)), null)).toBeNull();
	});
});
