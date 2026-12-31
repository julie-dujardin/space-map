import { afterEach, describe, expect, it } from 'vitest';
import {
	inSceneCredits,
	isGalaxyCredit,
	isInteriorCredit,
	isStarCredit,
	type CreditKind,
	type ExtrasolarCredit,
	type ExtrasolarMetadata
} from '#lib/fetch/extrasolar/files.ts';
import { configureHost } from '#lib/host.ts';
import type { StarInterior } from '#lib/fetch/extrasolar/interior.ts';
import {
	BLACK_HOLE_MASS_SLUG,
	ExtrasolarLookup,
	SYSTEM_SLUG,
	TableRow,
	ULX_SLUG,
	X_RAY_BINARY_SLUG,
	withDistanceGroup,
	type ExtrasolarRecord,
	type StarRadius,
	type StarRadiusSource
} from '#lib/fetch/extrasolar/lookup.ts';
import {
	HAS_EXPORT,
	diskSource,
	exportMetadata,
	readExportJson,
	systemKeyOf
} from '#lib/fetch/extrasolar/__fixtures__/export.ts';
import {
	SURFACE_STARS,
	pointSourceRecord,
	resolvedSystemRecord,
	tableRow,
	valueColumns
} from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import type { PlanetSystem } from '#lib/fetch/extrasolar/planets.ts';
import type { SystemNode } from '#lib/fetch/extrasolar/systems.ts';
import { STAR } from '#lib/fetch/extrasolar/__fixtures__/synthetic.ts';
import {
	PULSAR,
	binaryPulsarSystem,
	heldRecord
} from '#lib/fetch/extrasolar/__fixtures__/binary-pulsar.ts';
import {
	heldValues,
	member,
	pairOrbit,
	systemNodeOf
} from '#lib/fetch/extrasolar/__fixtures__/system-node.ts';
import {
	CENSUS_PAGES,
	CREDIT_PAGES,
	GALAXY_SOURCE_PAGES,
	SOURCE_PAGES,
	citationCredits,
	compareCatalogueCredits,
	galaxyCredits,
	hostDistanceCredits,
	localizedStarCredit,
	planetCredits,
	shownStarCredits,
	depthCredits,
	showsHostDistance,
	starCredits,
	starInteriorCredits,
	starSourceName
} from './star-sources';
import { censusCredits, paperCredits, referenceCount, referenceRows } from './star-sources';
import { REFERENCE_SECTIONS } from './credits-payload';

describe('star sources', () => {
	it('names the sources the tables name', () => {
		expect(starSourceName('gaia-dr4')).toBe('Gaia DR4');
		expect(starSourceName('hipparcos-2007')).toBe('Hipparcos (2007)');
		expect(starSourceName('cosmicflows-4')).toBe('Cosmicflows-4');
		expect(starSourceName('gaia-dr4-gspphot')).toBe('Gaia DR4 GSP-Phot');
		expect(starSourceName('gaia-dr4-flame')).toBe('Gaia DR4 FLAME');
		expect(starSourceName('gaia-dr4-flame-spec')).toBe('Gaia DR4 FLAME (GSP-Spec)');
		expect(starSourceName('jmdc')).toBe('JMDC');
		expect(starSourceName('gaia-dr4-nss')).toBe('Gaia DR4 orbit solution');
		expect(starSourceName('hipparcos-1997')).toBe('Hipparcos (1997)');
		expect(starSourceName('simbad')).toBe('SIMBAD');
		expect(starSourceName('simbad-hip')).toBe('SIMBAD');
		expect(starSourceName('reyle-2021')).toBe('Reylé et al. 2021');
		expect(starSourceName('ultracoolsheet')).toBe('UltracoolSheet');
		expect(starSourceName('hunt-reffert-2024')).toBe('Hunt & Reffert 2024');
		expect(starSourceName('magellanic-clouds')).toBe('Magellanic Clouds');
		expect(starSourceName('literature')).toBe('Published paper');
		expect(starSourceName('nasa-exoplanet-archive')).toBe('NASA Exoplanet Archive');
		expect(starSourceName('exoplanet-eu')).toBe('exoplanet.eu');
		expect(starSourceName('open-exoplanet-catalogue')).toBe('Open Exoplanet Catalogue');
		expect(starSourceName('iau-nameexoworlds')).toBe('IAU NameExoWorlds');
		expect(starSourceName('gcvs-5.1')).toBe('GCVS 5.1 (Samus et al. 2017)');
		expect(starSourceName('spicy')).toBe('SPICY (Kuhn et al. 2021)');
		expect(starSourceName('atnf-psrcat')).toBe('ATNF Pulsar Catalogue (Manchester et al. 2005)');
		expect(starSourceName('mcgill-magnetars')).toBe(
			'McGill Online Magnetar Catalog (Olausen & Kaspi 2014)'
		);
		expect(starSourceName('fast-gpps')).toBe('FAST GPPS survey (Han et al. 2021)');
		expect(starSourceName('gentile-fusillo-2021')).toBe('Gentile Fusillo et al. 2021');
		expect(starSourceName('obrien-2024')).toBe("O'Brien et al. 2024");
		expect(starSourceName('desi-dr1-white-dwarfs')).toBe(
			'DESI DR1 white dwarfs (Swan et al. 2026)'
		);
		expect(starSourceName('vincent-2024')).toBe('Vincent et al. 2024');
		expect(starSourceName('fortin-lmxb')).toBe('Fortin et al. 2024');
		expect(starSourceName('fortin-hmxb')).toBe('Fortin et al. 2023');
		expect(starSourceName('watchdog')).toBe('WATCHDOG (Tetarenko et al. 2016)');
		expect(starSourceName('blackcat')).toBe('BlackCAT (Corral-Santana et al. 2016)');
		expect(starSourceName('unknown')).toBe('unknown');
	});

	it('credits Gaia where the record has an orbit', () => {
		const gaia: ExtrasolarCredit = {
			name: 'Gaia Data Release 4',
			kind: 'catalogue',
			organisation: 'ESA/Gaia/DPAC',
			source: 'https://www.cosmos.esa.int/web/gaia/dr4'
		};
		const record = pointSourceRecord(
			[{ name: 'parallax', type: 'float32', values: [10] }],
			[gaia],
			[{ name: 'orbit_source', type: 'dict', values: ['gaia-dr4'] }]
		);
		expect(starCredits(record).map((c) => c.label)).toEqual([gaia.name]);
	});

	it('credits the catalogues of the joined rows and their ids', () => {
		const credits: ExtrasolarCredit[] = [
			{
				name: 'PASTEL',
				kind: 'catalogue',
				organisation: 'a',
				source: 'https://cdsarc.cds.unistra.fr/viz-bin/cat/B/pastel'
			},
			{
				name: 'SIMBAD',
				kind: 'catalogue',
				organisation: 'b',
				source: 'https://simbad.cds.unistra.fr/simbad/'
			},
			{
				name: 'LAMOST M dwarfs',
				kind: 'catalogue',
				organisation: 'c',
				source: 'https://doi.org/10.5281/zenodo.14030249'
			},
			{
				name: 'LAMOST M stars',
				kind: 'catalogue',
				organisation: 'd',
				source: 'https://www.lamost.org/dr10/v2.0/'
			},
			{
				name: 'APOGEE DR17',
				kind: 'catalogue',
				organisation: 'e',
				source: 'https://www.sdss4.org/dr17/irspec/'
			},
			{
				name: 'GCVS 5.1',
				kind: 'catalogue',
				organisation: 'f',
				source: 'http://www.sai.msu.su/gcvs/gcvs/'
			},
			{
				name: 'SPICY',
				kind: 'catalogue',
				organisation: 'g',
				source: 'https://doi.org/10.26131/IRSA556'
			},
			{
				name: 'ATNF Pulsar Catalogue',
				kind: 'catalogue',
				organisation: 'h',
				source: 'https://www.atnf.csiro.au/research/pulsar/psrcat'
			}
		];
		const labels = (column: string) =>
			starCredits(
				pointSourceRecord([{ name: column, type: 'dict', values: ['gaia-dr4'] }], credits)
			).map((c) => c.label);
		expect(labels('pastel_source')).toEqual(['PASTEL', 'SIMBAD']);
		expect(labels('lamost_source')).toEqual(['LAMOST M dwarfs', 'LAMOST M stars']);
		expect(labels('apogee_source')).toEqual(['APOGEE DR17']);
		expect(labels('gcvs_source')).toEqual(['SIMBAD', 'GCVS 5.1']);
		expect(labels('spicy_source')).toEqual(['SPICY']);
	});

	it('credits the catalogue of a Pulsar timing row', () => {
		const credits: ExtrasolarCredit[] = [
			{
				name: 'ATNF Pulsar Catalogue',
				kind: 'catalogue',
				organisation: 'a',
				source: 'https://www.atnf.csiro.au/research/pulsar/psrcat'
			},
			{
				name: 'McGill Online Magnetar Catalog',
				kind: 'catalogue',
				organisation: 'b',
				source: 'http://www.physics.mcgill.ca/~pulsar/magnetar/main.html'
			},
			{
				name: 'GPPS',
				kind: 'catalogue',
				organisation: 'c',
				source: 'http://zmtt.bao.ac.cn/GPPS/GPPSnewPSR.html'
			}
		];
		const labels = (source: string) => {
			const record = pointSourceRecord([], credits);
			const timing = tableRow('pulsar-timing', 7, [
				{ name: 'timing_source', type: 'dict', values: [source] }
			]);
			const rows = new Map([...record.rows, ['pulsar-timing', timing]]);
			return starCredits({ ...record, rows }).map((c) => c.label);
		};
		expect(labels('atnf-psrcat')).toEqual(['ATNF Pulsar Catalogue']);
		expect(labels('mcgill-magnetars')).toEqual(['McGill Online Magnetar Catalog']);
		expect(labels('fast-gpps')).toEqual(['GPPS']);
	});
});

describe('star credits', () => {
	// One credit per page, labelled with its page's key.
	const credits: ExtrasolarCredit[] = Object.entries(CREDIT_PAGES).map(([key, page]) => ({
		name: key,
		kind: 'catalogue',
		organisation: 'Test',
		source: `https://example.org${page}`
	}));
	const paper = { short: 'Smith 2020', title: 'Radii', url: 'https://example.org/paper' };
	const sized = (
		source: StarRadiusSource,
		columns = valueColumns({ angular_diameter_source: 'jmdc' })
	) => pointSourceRecord(columns, credits, undefined, { solar: 1, source });
	const radiusLabels = (source: StarRadiusSource) =>
		starCredits(sized(source), { paper_radius: [paper] }).map((c) => c.label);

	it('credits the source of the radius that the export picked', () => {
		expect(radiusLabels('jmdc')).toEqual(['jmdc']);
		expect(radiusLabels('gaia-dr4-flame')).toEqual(['gaia']);
		expect(radiusLabels('gaia-dr4-flame-spec')).toEqual(['gaia']);
		expect(radiusLabels('gaia-dr4-gspphot')).toEqual(['gaia']);
		expect(radiusLabels('nasa-exoplanet-archive')).toEqual(['nasaExoplanetArchive']);
		expect(radiusLabels('exoplanet-eu')).toEqual(['exoplanetEu']);
		expect(radiusLabels('open-exoplanet-catalogue')).toEqual(['openExoplanetCatalogue']);
		expect(radiusLabels('literature')).toEqual(['Radii']);
	});

	it('cites the paper of a relation estimate under its own groups', () => {
		const pineda = { short: 'Pineda et al. 2021', title: 'MUSS', url: 'https://doi.org/p' };
		const references = {
			relation_radius: [pineda],
			relation_mass: [pineda],
			paper_radius: [paper]
		};
		const labels = (columns: ReturnType<typeof valueColumns>) =>
			starCredits(sized('literature-relation', columns), references).map((c) => c.label);
		expect(labels(valueColumns({ mass_relation: 0.11 }))).toEqual(['MUSS']);
		expect(labels(valueColumns({ mass_flame: 0.2 }))).toEqual(['MUSS']);
	});

	it('cites the paper of the point that gives a held star its radius', () => {
		const point = systemNodeOf(1, { point: true, paperRadius: true, radiusPapers: [paper] });
		const star = sized('literature', []);
		expect(starCredits(star, undefined, [], point).map((c) => c.label)).toEqual(['Radii']);
	});
	const record = (
		values: Record<string, number | string | boolean>,
		nameSource: string | null,
		radius: StarRadius | null = null
	): ExtrasolarRecord => {
		const star = pointSourceRecord(valueColumns(values), credits, undefined, radius);
		return { ...star, metadata: { ...star.metadata, nameSource } };
	};
	const labels = (values: Record<string, number | string | boolean>, nameSource: string | null) =>
		starCredits(record(values, nameSource)).map((c) => c.label);
	const noParallax = { parallax: 0.01, parallax_error: 0.05 };
	/** A record at home in `home`, with one row of `values` there. */
	const homeRecord = (home: string, values: Record<string, string>): ExtrasolarRecord => ({
		...record({}, null),
		home,
		rows: new Map([[home, tableRow(home, 2, valueColumns(values))]])
	});
	const smith = { short: 'Smith 2006', title: 'The Homunculus', url: 'https://doi.org/x' };

	it('credits SIMBAD and the paper of the cloud', () => {
		const smc = {
			distance: 62_440,
			distance_source: 'magellanic-clouds',
			distance_method: 'galaxy'
		};
		expect(labels({ ...noParallax, ...smc, astrometry_source: 'simbad' }, 'simbad')).toEqual([
			'simbad',
			'smc'
		]);
		const lmc = {
			distance: 49_590,
			distance_source: 'magellanic-clouds',
			distance_method: 'galaxy'
		};
		const gaia = { astrometry_source: 'gaia-dr4', gaia_photometry_source: 'gaia-dr4' };
		expect(labels({ ...noParallax, ...lmc, ...gaia }, 'gaia-dr4')).toEqual(['gaia', 'lmc']);
	});

	it("credits the works of a Cloud's surface", () => {
		const surface = {
			distance: 51_200,
			distance_lower: 50_700,
			distance_upper: 51_700,
			distance_source: 'magellanic-clouds',
			distance_method: 'surface',
			magellanic_cloud: 'lmc',
			magellanic_population: 'young',
			magellanic_floored: false,
			magellanic_warp: 0.3
		};
		const gaia = { astrometry_source: 'gaia-dr4', gaia_photometry_source: 'gaia-dr4' };
		expect(labels({ ...noParallax, ...surface, ...gaia }, 'gaia-dr4')).toEqual([
			'gaia',
			'lmc',
			'jacyszynDobrzeniecka2016',
			'padoan2001',
			'choi2018',
			'saroon2022'
		]);
		const old = { ...surface, magellanic_cloud: 'smc', magellanic_population: 'old' };
		expect(labels({ ...noParallax, ...old, magellanic_warp: 0, ...gaia }, 'gaia-dr4')).toEqual([
			'gaia',
			'smc',
			'jacyszynDobrzeniecka2017'
		]);
	});

	it("credits the paper of an X-ray binary's distance where the panel shows it", () => {
		const binary = (source: string, reference: string, title: string | null) =>
			tableRow(X_RAY_BINARY_SLUG, 4, [
				{ name: 'distance_reference', type: 'list', values: [1] },
				{ name: 'distance_reference.source', type: 'dict', values: [source] },
				{ name: 'distance_reference.reference', type: 'string', values: [reference] },
				{ name: 'distance_reference.short', type: 'dict', values: [title && 'Bradshaw 1999'] },
				{ name: 'distance_reference.title', type: 'dict', values: [title] },
				{ name: 'distance_reference.url', type: 'dict', values: [null] }
			]);
		const shown = (row: Record<string, number | string | boolean>, xray: TableRow) => {
			const star = record({ ...noParallax, ...row }, null);
			const rows = new Map([...star.rows, [X_RAY_BINARY_SLUG, xray]]);
			return starCredits({ ...star, rows }).map((c) => c.label);
		};
		const fortin = { distance: 2_800, distance_source: 'fortin-lmxb' };
		const paper = binary('literature', 'bradshaw_1999', 'A VLBA parallax of Sco X-1');
		expect(shown(fortin, paper)).toEqual(['fortinLmxb', 'A VLBA parallax of Sco X-1']);
		// A 5σ parallax gives the distance.
		const measured = { ...fortin, parallax: 0.38, parallax_error: 0.01 };
		expect(shown(measured, paper)).toEqual([]);
		const cloud = { distance: 49_590, distance_source: 'fortin-hmxb' };
		expect(shown(cloud, binary('magellanic-clouds', 'lmc', null))).toEqual(['fortinHmxb']);
	});

	it('credits each distance catalogue when the panel shows its distance', () => {
		const pages = {
			'simbad-parallax': 'simbad',
			'reyle-2021': 'reyle',
			ultracoolsheet: 'ultracoolsheet',
			'hunt-reffert-2024': 'huntReffert'
		};
		for (const [source, page] of Object.entries(pages)) {
			const row = { ...noParallax, distance: 20, distance_source: source };
			expect(labels(row, null)).toEqual([page]);
		}
	});

	it('leaves out the distance catalogue where a 5σ parallax gives the distance', () => {
		const row = { parallax: 500, parallax_error: 0.1, distance: 2, distance_source: 'reyle-2021' };
		expect(labels({ ...row, astrometry_source: 'gaia-dr4' }, 'gaia-dr4')).toEqual(['gaia']);
	});

	it('credits the Hipparcos catalogue of 1997 for its entries', () => {
		const row = {
			astrometry_source: 'hipparcos-1997',
			hipparcos_photometry_source: 'hipparcos-1997'
		};
		expect(labels(row, 'hipparcos-1997')).toEqual(['hipparcosPhotometry']);
	});

	it('credits the Hipparcos photometry for the spectral type it gives', () => {
		const typed = (values: Record<string, string>, shown: string) => {
			const star = record({ ...noParallax, ...values }, null);
			const spectral = { ...star, metadata: { ...star.metadata, spectralType: shown } };
			return starCredits(spectral).map((c) => c.label);
		};
		expect(typed({ sp_type: 'K0III' }, 'K0III')).toEqual(['hipparcosPhotometry']);
		// SIMBAD's type, and the type of its system, come first.
		expect(typed({ sp_type: 'K0III', simbad_sp_type: 'K0III' }, 'K0III')).toEqual([]);
		expect(typed({ sp_type: 'K0III', simbad_system_sp_type: 'K0III' }, 'K0III')).toEqual([]);
		expect(typed({ sp_type: 'K0III' }, 'K1III')).toEqual([]);
	});

	it('credits the catalogue of each value of a planet host', () => {
		const host = {
			...noParallax,
			host_star_source: 'nasa-exoplanet-archive',
			host_teff_source: 'exoplanet-eu',
			host_mass_source: 'open-exoplanet-catalogue',
			host_metallicity_source: 'nasa-exoplanet-archive',
			host_logg_source: 'nasa-exoplanet-archive',
			host_age_source: 'nasa-exoplanet-archive'
		};
		expect(labels(host, null)).toEqual([
			'nasaExoplanetArchive',
			'exoplanetEu',
			'openExoplanetCatalogue'
		]);
		expect(labels({ ...noParallax, host_teff_source: 'exoplanet-eu' }, null)).toEqual([
			'exoplanetEu'
		]);
	});

	it("credits only the name and distance catalogue of a point's host values, which it does not show", () => {
		const star = record(
			{
				...noParallax,
				host_star_source: 'nasa-exoplanet-archive',
				host_teff_source: 'exoplanet-eu'
			},
			null
		);
		const node = {
			...star,
			rows: new Map([...star.rows, ['system', star.rows.get('point-source')!]])
		};
		expect(starCredits(node).map((c) => c.label)).toEqual(['nasaExoplanetArchive']);
	});

	it('credits the planet catalogue of each value of a held star', () => {
		const held = systemNodeOf(1, {
			star: heldValues({
				massSource: 'nasa-exoplanet-archive',
				teffSource: 'exoplanet-eu',
				spectralTypeSource: 'literature'
			})
		});
		const star = sized('literature', []);
		expect(starCredits(star, undefined, [held]).map((c) => c.label)).toEqual([
			'nasaExoplanetArchive',
			'exoplanetEu'
		]);
	});

	it('cites the papers of a distance from the literature table', () => {
		const row = { ...noParallax, distance: 2350, distance_source: 'literature' };
		const found = starCredits(record(row, null), { distance: [smith] });
		expect(found).toEqual([
			{ key: smith.url, label: smith.title, url: smith.url, note: 'Smith 2006' }
		]);
		// The entry has not loaded.
		expect(starCredits(record(row, null))).toEqual([]);
		// A paper's distance beats a 5σ parallax, so it is still cited.
		const parallax = { ...row, parallax: 500, parallax_error: 0.1 };
		expect(starCredits(record(parallax, null), { distance: [smith] })).toEqual(found);
	});

	describe("of a distance that is its system's", () => {
		const ROOT = 55692301;
		const inSystem = (method: string, distance = 2.67) => {
			const star = record(
				{ ...noParallax, distance, distance_source: 'star-systems', distance_method: method },
				null
			);
			return { ...star, metadata: { ...star.metadata, system: ROOT } };
		};
		const root = (values: Partial<SystemNode>) => systemNodeOf(ROOT, values);

		it('credits the catalogues its root weighs, once the root is at hand', () => {
			const sources = root({ distanceSources: ['gaia-dr4', 'hipparcos-2007'] });
			const star = inSystem('system-parallax');
			expect(starCredits(star, undefined, [sources]).map((c) => c.label)).toEqual([
				'gaia',
				'hipparcos'
			]);
			expect(starCredits(star)).toEqual([]);
		});

		it("credits an orbit's parallax to Gaia, and a pulsar's to its catalogue", () => {
			const sources = root({ distanceSources: ['atnf-psrcat', 'gaia-dr4-orbits'] });
			const star = inSystem('system-parallax');
			expect(starCredits(star, undefined, [sources]).map((c) => c.label)).toEqual(['gaia', 'atnf']);
		});

		it('credits the paper of a cloud by the distance', () => {
			const clouds = root({ distance: 62_440, distanceSources: ['magellanic-clouds'] });
			const star = inSystem('system-estimate', 62_440);
			expect(starCredits(star, undefined, [clouds]).map((c) => c.label)).toEqual(['smc']);
		});

		it("credits the works of the Cloud's surface that places its root", () => {
			const clouds = root({
				distance: 49_590,
				distanceMethod: 'surface',
				distanceSources: ['magellanic-clouds']
			});
			const star = inSystem('surface', 49_590);
			expect(starCredits(star, undefined, [clouds]).map((c) => c.label)).toEqual(
				expect.arrayContaining(['lmc', 'jacyszynDobrzeniecka2016', 'jacyszynDobrzeniecka2017'])
			);
		});

		it('cites the paper of the star whose paper sets it', () => {
			// Sirius B takes Sirius A's distance.
			const bond = {
				short: 'Bond et al. 2017',
				title:
					'The Sirius System and its Astrophysical Puzzles: Hubble Space Telescope and Ground-Based Astrometry (ApJ 840, 70)',
				url: 'https://doi.org/10.3847/1538-4357/aa6af8'
			};
			const sirius = root({
				distancePaper: 22137869,
				distanceSources: ['literature'],
				distancePapers: [bond]
			});
			const siriusB = { ...inSystem('system-paper'), id: 559008781 };
			expect(starCredits(siriusB, undefined, [sirius])).toEqual([
				{ key: bond.url, label: bond.title, url: bond.url, note: bond.short }
			]);
		});

		it("credits a node's and a held star's from the root", () => {
			const sources = root({ distanceSources: ['reyle-2021'] });
			const resolved = resolvedSystemRecord(ROOT, null);
			const rows = new Map([
				[SYSTEM_SLUG, tableRow(SYSTEM_SLUG, 3, valueColumns({ distance: 2.67 }))]
			]);
			const node = { ...resolved, rows, credits };
			expect(starCredits(node, undefined, [sources]).map((c) => c.label)).toEqual(['reyle']);
			const held = { ...node, id: 2, metadata: { ...node.metadata, id: 2, system: ROOT } };
			expect(starCredits(held, undefined, [sources]).map((c) => c.label)).toEqual(['reyle']);
			// A system with no shared distance.
			expect(starCredits(node, undefined, [root({})])).toEqual([]);
		});

		it("leaves out the root's catalogues where a paper of the star's own gives it", () => {
			const sources = root({ distanceSources: ['gaia-dr4'] });
			const own = record({ ...noParallax, distance: 2.64, distance_source: 'literature' }, null);
			const star = { ...own, metadata: { ...own.metadata, system: ROOT } };
			expect(starCredits(star, { distance: [smith] }, [sources]).map((c) => c.label)).toEqual([
				smith.title
			]);
		});
	});

	it('cites the papers of a radius and a mass from the literature table, each once', () => {
		const radius = {
			short: 'Arroyo-Torres et al. 2013',
			title: 'UY Sct',
			url: 'https://doi.org/a'
		};
		const mass = { short: 'Joyce et al. 2020', title: 'Betelgeuse', url: 'https://doi.org/b' };
		// The export took the paper's radius.
		const paperRadius = { solar: 1708, source: 'literature' } as const;
		const cited = (row: Record<string, number>, references: Record<string, (typeof radius)[]>) =>
			starCredits(record({ ...noParallax, ...row }, null, paperRadius), references).map(
				(c) => c.note
			);
		const paperMass = { mass_literature: 8.5 };
		expect(cited(paperMass, { paper_radius: [radius], paper_mass: [mass] })).toEqual([
			'Arroyo-Torres et al. 2013',
			'Joyce et al. 2020'
		]);
		// One work gives both values of UY Sct.
		expect(cited(paperMass, { paper_radius: [radius], paper_mass: [radius] })).toEqual([
			'Arroyo-Torres et al. 2013'
		]);
		// A FLAME mass that the panel shows cites no paper mass.
		expect(cited({ mass_flame: 1 }, { paper_mass: [mass] })).toEqual([]);
		// The age of a system cites the age, then the work that binds the star.
		const age = { short: 'Joyce & Chaboyer 2018', title: 'α Cen', url: 'https://doi.org/c' };
		const bond = { short: 'Kervella et al. 2017', title: 'Proxima', url: 'https://doi.org/d' };
		expect(cited({ age_literature_lower: 5 }, { paper_age: [age, bond] })).toEqual([
			'Joyce & Chaboyer 2018',
			'Kervella et al. 2017'
		]);
		expect(cited({ mass_flame: 1 }, { paper_age: [age, bond] })).toEqual([]);
	});

	it('credits each surface value by its source', () => {
		const { flame, proxima, tauCeti, arcturus, twoStars } = SURFACE_STARS;
		expect(labels(flame, 'gaia-dr4')).toEqual(['gaia', 'riello']);
		expect(labels(proxima, 'gaia-dr4')).toEqual(['gaia', 'simbad', 'nasaExoplanetArchive']);
		// B − V and V from Hipparcos, and the paper of the radius.
		const bond = { short: 'Bond et al. 2017', title: 'Sirius', url: 'https://doi.org/bond' };
		const tau = starCredits(record(tauCeti, null), { paper_radius: [bond] });
		expect(tau.map((c) => c.label)).toEqual([
			'hipparcos',
			'hipparcosPhotometry',
			'casagrande',
			'Sirius'
		]);
		// SIMBAD's B − V and V, the relations, and the diameter of JMDC.
		const jmdc = { solar: 25.4, source: 'jmdc' } as const;
		expect(starCredits(record(arcturus, null, jmdc)).map((c) => c.label)).toEqual([
			'jmdc',
			'simbad',
			'hipparcos',
			'flower',
			'torres'
		]);
		expect(labels(twoStars, 'gaia-dr4')).toEqual(['gaia', 'riello']);
	});

	it('credits the catalogue of the age that the panel shows', () => {
		const { flame } = SURFACE_STARS;
		// Stock et al. rank before Casagrande et al.
		const giant = labels({ ...flame, age_stock: 3.1, age_casagrande: 2.9 }, 'gaia-dr4');
		expect(giant).toContain('stock');
		expect(giant).not.toContain('casagrande2011');
		// A paper's age is shown, so no catalogue is credited for one.
		const dated = labels({ ...flame, age_literature: 5.3, age_stock: 3.1 }, 'gaia-dr4');
		expect(dated).not.toContain('stock');
	});

	it("cites the papers of a white dwarf's values, each once", () => {
		const { whiteDwarf, sampleWhiteDwarf } = SURFACE_STARS;
		const bond = { short: 'Bond et al. 2017', title: 'Sirius', url: 'https://doi.org/bond' };
		const obrien = { short: "O'Brien et al. 2024", title: '40 pc', url: 'https://doi.org/obrien' };
		const all = (paper: typeof bond) => ({
			paper_teff: [paper],
			paper_logg: [paper],
			paper_mass: [paper],
			paper_radius: [paper]
		});
		const sirius = starCredits(record(whiteDwarf, null), all(bond));
		expect(sirius.map((c) => c.label)).toEqual(['gaia', 'simbad', 'Sirius']);
		const sample = { paper_teff: [obrien], paper_logg: [obrien], paper_mass: [obrien] };
		const fromMassAndGravity = starCredits(record(sampleWhiteDwarf, null), sample);
		expect(fromMassAndGravity.map((c) => c.label)).toEqual(['gaia', 'riello', '40 pc']);
		// Without the object entry, the panel cites no paper.
		expect(labels(sampleWhiteDwarf, null)).toEqual(['gaia', 'riello']);
	});

	it('credits the catalogue that gives a white dwarf its class', () => {
		const classed = (classSource: string) => {
			const star = record(noParallax, null);
			const metadata = { ...star.metadata, class: 'white dwarf', classSource };
			return starCredits({ ...star, metadata }).map((c) => c.label);
		};
		expect(classed('gentile-fusillo-2021')).toEqual(['gentileFusillo']);
		expect(classed('obrien-2024')).toEqual(['obrien']);
		expect(classed('desi-dr1-white-dwarfs')).toEqual(['desiWhiteDwarfs']);
		const star = record(noParallax, null);
		const metadata = { ...star.metadata, classSource: 'gentile-fusillo-2021' };
		expect(starCredits({ ...star, metadata })).toEqual([]);
	});

	it('credits the catalogue of an X-ray binary, for its class and for its system', () => {
		const star = record(noParallax, null);
		const classed = (classSource: string) => {
			const metadata = { ...star.metadata, class: 'X-ray binary', classSource };
			return starCredits({ ...star, metadata }).map((c) => c.label);
		};
		expect(classed('fortin-lmxb')).toEqual(['fortinLmxb']);
		expect(classed('fortin-hmxb')).toEqual(['fortinHmxb']);
		expect(classed('watchdog')).toEqual(['watchdog']);
		expect(classed('blackcat')).toEqual(['blackcat']);
		const node = systemNodeOf(1, { sources: ['blackcat'] });
		expect(starCredits(star, undefined, [node]).map((c) => c.label)).toEqual(['blackcat']);
	});

	it('credits the sources of the timing of a pulsar and of the fit of a white dwarf', () => {
		const withRow = (slug: string, number: number, values: Record<string, string>) => {
			const star = record(noParallax, null);
			const rows = new Map([...star.rows, [slug, tableRow(slug, number, valueColumns(values))]]);
			return starCredits({ ...star, rows }).map((c) => c.label);
		};
		expect(withRow('pulsar-timing', 7, { spin_source: 'atnf-psrcat' })).toEqual(['atnf']);
		const fit = { fit_source: 'gentile-fusillo-2021', spectral_class_source: 'vincent-2024' };
		expect(withRow('white-dwarf-fit', 9, fit)).toEqual(['gentileFusillo', 'vincent']);
	});

	it("credits the catalogue and each paper of a central black hole's mass, also for its galaxy", () => {
		const hole = tableRow(BLACK_HOLE_MASS_SLUG, 11, [
			{ name: 'mass_source', type: 'dict', values: ['van-den-bosch-2016'] },
			{ name: 'mass_reference', type: 'list', values: [2] },
			{ name: 'mass_reference.source', type: 'dict', values: ['van-den-bosch-2016', null] },
			{ name: 'mass_reference.reference', type: 'string', values: ['a', '2012MNRAS.419.2497B'] },
			{ name: 'mass_reference.short', type: 'dict', values: ['Nowak et al. 2010', null] },
			{ name: 'mass_reference.title', type: 'dict', values: ['NGC 3368', null] },
			{ name: 'mass_reference.url', type: 'dict', values: [null, null] }
		]);
		const star = record(noParallax, null);
		const page = {
			...star,
			home: BLACK_HOLE_MASS_SLUG,
			rows: new Map([[BLACK_HOLE_MASS_SLUG, hole]])
		};
		const expected = ['vanDenBosch', 'NGC 3368', '2012MNRAS.419.2497B'];
		expect(starCredits(page).map((c) => c.label)).toEqual(expected);
		expect(galaxyCredits(star, [], hole).map((c) => c.label)).toEqual(expected);
		expect(galaxyCredits(star, [])).toEqual([]);
	});

	it('uses the hosted surface even across the Cloud boundary', () => {
		const cluster = homeRecord('population', {
			adopted_method: 'surface',
			magellanic_cloud: 'smc',
			magellanic_population: 'old'
		});
		expect(galaxyCredits(cluster, []).map((c) => c.label)).toEqual([
			'smc',
			'jacyszynDobrzeniecka2017'
		]);
	});

	it('credits the orientation once and the warp only for a disc', () => {
		const values = {
			depth_pa: 'hecate',
			depth_tilt: 'hecate',
			depth_side: 'galaxy-literature-claims',
			depth_rings: 'Corbelli et al. 2010'
		};
		const cluster = homeRecord('population', { adopted_method: 'halo' });
		const nebula = homeRecord('extended', { adopted_method: 'disc', ...values });
		expect(showsHostDistance(cluster, [])).toBe(true);
		expect(showsHostDistance(nebula, [])).toBe(true);
		expect(depthCredits(cluster)).toEqual([]);
		expect(depthCredits(nebula).map((c) => c.label)).toEqual([
			'hecate',
			'Iye et al. 2024',
			'Corbelli et al. 2010'
		]);
	});

	it("credits Walton et al. on a ULX candidate and on the galaxy that lists it, and the host's distance", () => {
		const star = record(noParallax, null);
		const ulx = {
			...star,
			home: ULX_SLUG,
			rows: new Map([
				[ULX_SLUG, tableRow(ULX_SLUG, 12, valueColumns({ ulx_source: 'walton-2022-ulx' }))]
			])
		};
		expect(starCredits(ulx).map((c) => c.label)).toEqual(['walton']);
		expect(galaxyCredits(star, [], null, true).map((c) => c.label)).toEqual(['walton']);
		const host = (values: Record<string, string>) =>
			hostDistanceCredits({ galaxy: homeRecord('galaxy', values), group: null, works: [] }).map(
				(c) => c.label
			);
		const measured = {
			measured_distance_method: 'trgb',
			measured_distance_source: 'cosmicflows-4'
		};
		expect(host({ ...measured, adopted_method: 'trgb', distance_source: 'hecate' })).toEqual([
			'cosmicflows'
		]);
		expect(host({ adopted_method: 'redshift', redshift_source: 'sdss-dr17' })).toEqual([
			'sdss',
			'flow'
		]);
		expect(hostDistanceCredits(null)).toEqual([]);
	});

	it("credits the catalogue of the group's distance that the host galaxy takes", () => {
		const galaxy = (method: string) =>
			homeRecord('galaxy', {
				adopted_method: method,
				measured_distance_method: 'trgb',
				measured_distance_source: 'lvdb',
				redshift_source: 'hecate'
			});
		const group = homeRecord('galaxy-group', {
			group_distance_source: 'cosmicflows-4-groups',
			redshift_source: 'tully-2015'
		});
		const credits = (method: string) =>
			hostDistanceCredits({ galaxy: galaxy(method), group, works: [] }).map((c) => c.label);
		expect(credits('group')).toEqual(['cosmicflows']);
		expect(credits('group-redshift')).toEqual(['tully', 'flow']);
		expect(hostDistanceCredits({ galaxy: galaxy('group'), group: null, works: [] })).toEqual([]);
	});

	it('cites the works of a distance of the galaxy list that the host galaxy takes', () => {
		const galaxy = homeRecord('galaxy', {
			adopted_method: 'dynamical',
			distance_method: 'dynamical',
			distance_source: 'galaxy-literature'
		});
		const gravity = { short: 'GRAVITY 2022', title: 'R0', url: 'https://doi.org/g' };
		const credits = hostDistanceCredits({ galaxy, group: null, works: [gravity] });
		expect(credits.map((c) => c.label)).toEqual(['R0']);
	});

	it('cites the paper of a magnitude from the literature table', () => {
		const mcgill = { short: 'Olausen & Kaspi 2014', title: 'McGill', url: 'https://doi.org/m' };
		const magnetar = record({ mag_literature: 25.7, paper_mag_source: 'literature' }, null);
		expect(starCredits(magnetar, { paper_mag: [mcgill] }).map((c) => c.label)).toEqual(['McGill']);
	});

	it('credits the model of a pulsar placed by its dispersion measure', () => {
		const pulsar = (method: string) => {
			const timing = tableRow(
				'pulsar-timing',
				7,
				valueColumns({ distance: 1821, distance_method: method, distance_source: 'atnf-psrcat' })
			);
			const star = record({}, null);
			const rows = new Map([['pulsar-timing', timing]]);
			return starCredits({ ...star, rows, home: 'pulsar-timing' }).map((c) => c.label);
		};
		expect(pulsar('ymw16')).toEqual(['atnf', 'ymw16']);
		expect(pulsar('cluster')).toEqual(['atnf']);
	});

	it("credits the paper of a Cloud for a pulsar or an X-ray binary at the Cloud's distance", () => {
		const timing = tableRow(
			'pulsar-timing',
			7,
			valueColumns({ distance: 62_440, distance_method: 'galaxy', distance_source: 'atnf-psrcat' })
		);
		const star = record({}, null);
		const rows = new Map([['pulsar-timing', timing]]);
		const pulsar = starCredits({ ...star, rows, home: 'pulsar-timing' });
		expect(pulsar.map((c) => c.label)).toEqual(['smc']);
		const xRay = { distance: 49_590, distance_source: 'watchdog', distance_method: 'galaxy' };
		expect(labels({ ...noParallax, ...xRay, astrometry_source: 'simbad' }, 'simbad')).toEqual([
			'simbad',
			'lmc'
		]);
	});

	it("credits the papers, not a Cloud, for an X-ray binary at a farther galaxy's distance", () => {
		const xRay = { distance: 852_500, distance_source: 'xrb-papers', distance_method: 'galaxy' };
		expect(labels({ ...noParallax, ...xRay, astrometry_source: 'simbad' }, 'simbad')).toEqual([
			'simbad',
			'literature'
		]);
	});

	it("takes the credit of a farther galaxy's distance from that galaxy, not of a Cloud", () => {
		const at = (pc: number, method = 'galaxy') =>
			record(
				{ ...noParallax, distance: pc, distance_source: 'xrb-papers', distance_method: method },
				null
			);
		expect(showsHostDistance(at(852_500), [])).toBe(true);
		expect(showsHostDistance(at(49_590), [])).toBe(false);
		expect(showsHostDistance(at(852_500, 'cluster'), [])).toBe(false);
		const nodes = [...binaryPulsarSystem().nodes.values()];
		const pulsar = heldRecord(PULSAR);
		const root = { ...nodes[0], distance: 768_983, distanceMethod: 'galaxy' };
		expect(showsHostDistance(pulsar, [root])).toBe(true);
		expect(showsHostDistance(pulsar, [{ ...root, distance: 49_590 }])).toBe(false);
		expect(showsHostDistance(pulsar, nodes)).toBe(false);
		expect(showsHostDistance({ ...at(1, 'cluster'), home: ULX_SLUG }, [])).toBe(true);
		expect(showsHostDistance({ ...at(1, 'cluster'), home: BLACK_HOLE_MASS_SLUG }, [])).toBe(true);
	});

	it("credits the model where a pulsar's Point source row reads its timing distance", () => {
		const timing = tableRow(
			'pulsar-timing',
			7,
			valueColumns({ distance: 1821, distance_method: 'ymw16', distance_source: 'atnf-psrcat' })
		);
		const star = record({}, null);
		const rows = withDistanceGroup(new Map([...star.rows, ['pulsar-timing', timing]]));
		expect(starCredits({ ...star, rows }).map((c) => c.label)).toEqual(['atnf', 'ymw16']);
	});

	it("credits the model where a held pulsar shows its node's timing distance", () => {
		const nodes = [...binaryPulsarSystem().nodes.values()];
		const pulsar = { ...heldRecord(PULSAR), credits };
		expect(starCredits(pulsar, undefined, nodes).map((c) => c.label)).toContain('ymw16');
	});

	it("credits the paper of a Cloud for a node at the Cloud's distance", () => {
		const nodes = [...binaryPulsarSystem().nodes.values()];
		const root = { ...nodes[0], distance: 49_590, distanceMethod: 'galaxy' };
		const pulsar = { ...heldRecord(PULSAR), credits };
		expect(starCredits(pulsar, undefined, [root]).map((c) => c.label)).toContain('lmc');
		expect(starCredits(pulsar, undefined, nodes).map((c) => c.label)).not.toContain('lmc');
	});

	it("credits GSP-Phot's extinction of an absolute V where the export takes it", () => {
		const far = {
			parallax: 2,
			parallax_error: 0.01,
			astrometry_source: 'hipparcos-2007',
			apparent_v: 9,
			apparent_v_source: 'simbad',
			absolute_v: 0.3,
			extinction_source: 'gaia-dr4-gspphot'
		};
		expect(labels(far, null)).toEqual(['gaia', 'simbad', 'hipparcos']);
		for (const source of ['negligible', 'unknown']) {
			expect(labels({ ...far, extinction_source: source }, null)).toEqual(['simbad', 'hipparcos']);
		}
	});

	it("names the credit of the literature table in the reader's language", () => {
		const literature = credits.find((c) => c.name === 'literature')!;
		expect(localizedStarCredit(literature)).toEqual({
			...literature,
			name: 'Published papers',
			organisation: "cited on each star's page"
		});
		const gaia = credits.find((c) => c.name === 'gaia')!;
		expect(localizedStarCredit(gaia)).toBe(gaia);
	});
});

describe.skipIf(!HAS_EXPORT)('star credits from the real export', () => {
	const lookup = new ExtrasolarLookup(diskSource());
	const labels = async (id: number) => {
		const result = await lookup.lookup(id);
		if (result.kind !== 'live') throw new Error(`${id} not found`);
		return starCredits(result.record).map((c) => c.label);
	};

	it('finds a credit in the export for each catalogue', () => {
		const metadata = exportMetadata() as ExtrasolarMetadata & {
			objects: Record<string, { sources: Record<string, number> }>;
		};
		const sources = metadata.credits.map((c) => c.source);
		const fed = new Set(
			Object.values(metadata.objects).flatMap((kind) => Object.keys(kind.sources))
		);
		// The export can be older than a catalogue, which then feeds nothing in it.
		const isNewer = (name: string) => {
			const keys = [SOURCE_PAGES, GALAXY_SOURCE_PAGES, CENSUS_PAGES]
				.flatMap((pages) => Object.entries(pages))
				.flatMap(([key, page]) => ([page].flat().some((p) => p === name) ? [key] : []));
			return keys.length > 0 && !keys.some((key) => fed.has(key));
		};
		for (const [name, page] of Object.entries(CREDIT_PAGES)) {
			const found = sources.filter((s) => s.includes(page));
			if (found.length === 0 && isNewer(name)) continue;
			// ORB6's page is under the WDS's.
			expect(found, name).toHaveLength(name === 'wds' ? 2 : 1);
		}
	});

	it('credits the catalogues behind each star', async () => {
		// Sirius's [Fe/H] is from PASTEL, by its SIMBAD id, beside XHIP's. Its
		// Teff is from the Hipparcos B − V by Flower's relation, and its V is
		// Hipparcos's.
		expect(await labels(22137869)).toEqual([
			'The PASTEL catalogue, 2020 version (B/pastel)',
			'JMDC: JMMC Measured Stellar Diameters Catalogue (II/345)',
			'SIMBAD astronomical database',
			'Hipparcos, the new reduction (I/311)',
			'The Hipparcos and Tycho Catalogues (I/239)',
			'Extended Hipparcos Compilation, XHIP (V/137D)',
			'IAU Catalog of Star Names',
			'Transformations from theoretical Hertzsprung-Russell diagrams to color-magnitude diagrams',
			'On the use of empirical bolometric corrections for stars'
		]);
		// The panel shows Proxima's GCVS name (V645 Cen), Gaia's fits, its
		// Hipparcos V and the values of its exoplanet catalogue.
		expect(await labels(27424668)).toEqual([
			'Gaia Data Release 4',
			'The PASTEL catalogue, 2020 version (B/pastel)',
			'SIMBAD astronomical database',
			'General Catalogue of Variable Stars, GCVS 5.1',
			'The Hipparcos and Tycho Catalogues (I/239)',
			'NASA Exoplanet Archive, Planetary Systems Composite Parameters',
			'IAU Catalog of Star Names'
		]);
		// A faint Gaia star: its V is converted from G and BP − RP.
		expect(await labels(7544072308)).toEqual([
			'Gaia Data Release 4',
			'Gaia Early Data Release 3: Photometric content and validation'
		]);
	});
});

describe.skipIf(!HAS_EXPORT)('planet credits from the real export', () => {
	const credits = HAS_EXPORT ? exportMetadata().credits : [];

	it('finds a credit in the export for each exoplanet catalogue', () => {
		const sources = credits.map((c) => c.source);
		for (const page of [
			CREDIT_PAGES.nasaExoplanetArchive,
			CREDIT_PAGES.exoplanetEu,
			CREDIT_PAGES.openExoplanetCatalogue,
			CREDIT_PAGES.nameExoWorlds
		]) {
			expect(sources.filter((s) => s.includes(page))).toHaveLength(1);
		}
	});

	it('credits the catalogues behind a planet, and those behind its star', async () => {
		const alphaCen = readExportJson<PlanetSystem>(`planets/${systemKeyOf(27424668)}.json.gz`);
		const proximaB = alphaCen.planets.find((p) => p.number === 1 && p.host === 27424668)!;
		expect(planetCredits(proximaB, credits).map((c) => c.label)).toEqual([
			'NASA Exoplanet Archive, Planetary Systems Composite Parameters',
			'Open Exoplanet Catalogue'
		]);
		const lookup = new ExtrasolarLookup(diskSource());
		const lich = await lookup.lookup('1634188199');
		if (lich.kind !== 'live') throw new Error('Lich not found');
		expect(starCredits(lich.record).map((c) => c.label)).toContain(
			'NASA Exoplanet Archive, Planetary Systems Composite Parameters'
		);
	});
});

describe('the credits of a star system', () => {
	const credits: ExtrasolarCredit[] = [
		['WDS', 'https://www.astro.gsu.edu/wds/'],
		['MSC', 'http://www.ctio.noirlab.edu/~atokovin/stars/'],
		['ORB6', 'https://www.astro.gsu.edu/wds/orb6.html'],
		['SBX', 'https://astro.ulb.ac.be/sbx/'],
		['El-Badry', 'https://doi.org/10.5281/zenodo.4435257'],
		['XHIP', 'https://cdsarc.cds.unistra.fr/viz-bin/cat/V/137D']
	].map(([name, source]) => ({ name, source, organisation: '', license: null }) as never);
	const record = (columns: Record<string, string>, node = false) => {
		const star = pointSourceRecord(valueColumns(columns), credits);
		return node
			? { ...star, rows: new Map([...star.rows, ['system', star.rows.get('point-source')!]]) }
			: star;
	};

	it('credits the trees and the sources of the elements a panel shows', () => {
		const node = systemNodeOf(1, {
			sources: ['wds', 'el-badry-2021'],
			members: [member(2, { source: 'msc' })],
			orbit: pairOrbit({ periodSource: 'orb6', semiMajorAxisSource: 'sbx' })
		});
		const labels = starCredits(record({}), undefined, [node]).map((c) => c.label);
		expect(labels).toEqual(expect.arrayContaining(['WDS', 'MSC', 'ORB6', 'SBX', 'El-Badry']));
		expect(starCredits(record({}), undefined, [systemNodeOf(1, { sources: ['wds'] })])).toEqual([
			expect.objectContaining({ label: 'WDS' })
		]);
	});

	it('leaves out a metallicity on a node, which shows none', () => {
		const columns = { xhip_metallicity_source: 'xhip' };
		expect(starCredits(record(columns)).map((c) => c.label)).toEqual(['XHIP']);
		expect(starCredits(record(columns, true))).toEqual([]);
	});

	it('cites a work by its title, else by its key, linked when it has a link', () => {
		const out = citationCredits([
			{
				source: 'msc',
				reference: 'x',
				short: 'Doyle et al. 2011',
				title: 'Title',
				url: 'https://a'
			},
			{ source: 'orb6', reference: 'Krv2017', short: null, title: null, url: null },
			{ source: 'sbx', reference: 'y', short: null, title: null, url: 'https://a' }
		]);
		expect(out).toEqual([
			{ key: 'https://a', label: 'Title', url: 'https://a', note: 'Doyle et al. 2011' },
			{ key: 'Krv2017', label: 'Krv2017', url: undefined, note: undefined }
		]);
	});

	it('names a work by a later citation with a title, in the place of the first', () => {
		const out = citationCredits([
			{ source: 'sbx', reference: 'y', short: null, title: null, url: 'https://a' },
			{ source: 'orb6', reference: 'Krv2017', short: null, title: null, url: null },
			{ source: 'msc', reference: 'x', short: 'One', title: 'Title', url: 'https://a' },
			{ source: 'msc', reference: 'z', short: 'Two', title: 'Other', url: 'https://a' }
		]);
		expect(out.map((work) => work.label)).toEqual(['Title', 'Krv2017']);
		expect(out[0].note).toBe('One');
	});
});

describe('inSceneCredits', () => {
	const source = 'https://example.org/';

	it("keeps the catalogues, a paper's too, and leaves papers and Wikidata to /credits", () => {
		const credits: ExtrasolarCredit[] = [
			{ name: 'Gaia Data Release 4', kind: 'catalogue', organisation: 'ESA/Gaia/DPAC', source },
			{
				name: 'The 10 parsec sample',
				kind: 'catalogue',
				organisation: 'Reylé et al. 2021',
				source
			},
			{ name: 'YMW16', kind: 'paper', organisation: 'Yao, Manchester & Wang 2017', source },
			{ name: 'Wide binaries', kind: 'catalogue', organisation: 'El-Badry, Rix & Heintz', source },
			{
				name: 'Published papers',
				kind: 'paper',
				organisation: 'Cited on each page',
				source: `${source}constants/stars/literature.py`
			},
			{
				name: 'Wikidata',
				kind: 'catalogue',
				organisation: 'Wikidata contributors',
				source: 'https://www.wikidata.org/'
			}
		];
		expect(credits.filter(inSceneCredits).map((c) => c.name)).toEqual([
			'Gaia Data Release 4',
			'The 10 parsec sample',
			'Wide binaries'
		]);
	});
});

describe('censusCredits', () => {
	const credit = (source: string, key?: string): ExtrasolarCredit => ({
		key,
		name: source,
		kind: 'catalogue',
		organisation: source,
		source
	});
	const credits = [
		credit('https://cdsarc.cds.unistra.fr/viz-bin/cat/VII/20', 'sharpless-1959'),
		credit('https://www.cosmos.esa.int/web/gaia/dr4'),
		credit('https://doi.org/10.5281/zenodo.14030249'),
		credit('https://www.lamost.org/dr10/v2.0/'),
		credit('https://www.legacysurvey.org/sga/sga2020/')
	];
	const sources = (key: string) => censusCredits(key, credits).map(({ source }) => source);

	it('finds a nebula catalogue by its key', () => {
		expect(sources('sharpless-1959')).toEqual([credits[0].source]);
	});

	it('finds the star, galaxy and census keys by their page', () => {
		expect(sources('gaia-dr4')).toEqual([credits[1].source]);
		expect(sources('gaia-dr4-nss')).toEqual([credits[1].source]);
		expect(sources('lamost-dr10')).toEqual([credits[2].source, credits[3].source]);
		expect(sources('sga-2020')).toEqual([credits[4].source]);
	});

	it('finds nothing for a key of no credit', () => {
		expect(sources('star-systems')).toEqual([]);
		expect(sources('apogee-dr17')).toEqual([]);
	});
});

describe('referenceCount', () => {
	const credit = (kind: CreditKind, organisation: string, source: string, citation?: string) => ({
		name: organisation,
		kind,
		organisation,
		source,
		citation
	});
	const row = (url: string) => ({ title: url, url, contribution: 'x' });

	it('counts a work of two sections once, and the papers of the catalogues', () => {
		const credits = {
			systems: [],
			ephemeris_archives: [],
			ring_references: [row('https://doi.org/a')],
			star_references: [row('https://doi.org/a'), row('https://doi.org/b')]
		};
		const stars = [
			credit('paper', 'Torres 2010', 'https://doi.org/b', 'Torres 2010, cited'),
			credit('paper', 'Flower 1996', 'https://doi.org/c', 'Flower 1996, cited'),
			// A catalogue is no reference, whoever publishes it.
			credit('catalogue', 'Hunt & Reffert 2024', 'https://doi.org/d', 'Hunt & Reffert 2024')
		];
		expect(referenceCount(credits, stars)).toBe(3);
	});

	it('keeps the acknowledgement that a paper credit asks for', () => {
		const hash = {
			...credit('paper', 'Parker et al. 2016', 'https://hashpn.space', 'Parker et al. 2016, cited'),
			attribution: 'This research has made use of the HASH PN database'
		};
		const empty = { systems: [], ephemeris_archives: [] };
		const [row] = referenceRows(empty, 'star_references', [{ ...hash, objects: ['nebula'] }]);
		expect(row.attribution).toBe(hash.attribution);
	});
});

describe('the references of the galaxies', () => {
	const row = (url: string) => ({ title: url, url, contribution: 'x' });
	const credits = {
		systems: [],
		ephemeris_archives: [],
		star_references: [row('https://doi.org/a')],
		galaxy_references: [row('https://doi.org/a'), row('https://doi.org/g')]
	};

	it('are a section of /credits after the stars, under its own title', () => {
		const keys = REFERENCE_SECTIONS.map((section) => section.key);
		expect(keys.slice(-2)).toEqual(['star_references', 'galaxy_references']);
		expect(REFERENCE_SECTIONS.at(-1)?.label()).toBe('Galaxies');
	});

	const paper = (organisation: string, source: string, objects: string[]) => ({
		name: organisation,
		kind: 'paper' as const,
		organisation,
		source,
		citation: `${organisation}, cited`,
		objects
	});
	const stars = [
		paper('Hunt & Reffert 2024', 'https://doi.org/s', ['star', 'star_cluster']),
		paper('Tully 2015', 'https://doi.org/t', ['galaxy_group']),
		paper('Pace 2025', 'https://doi.org/p', ['galaxy', 'star_cluster'])
	];

	it('lead with the papers of the galaxy catalogues, and leave those of the stars to the stars', () => {
		const urls = (section: 'star_references' | 'galaxy_references') =>
			referenceRows(credits, section, stars).map((ref) => ref.url);
		expect(urls('galaxy_references')).toEqual([
			'https://doi.org/t',
			'https://doi.org/p',
			'https://doi.org/a',
			'https://doi.org/g'
		]);
		// A catalogue of galaxies and of star clusters is a paper of both.
		expect(urls('star_references')).toEqual([
			'https://doi.org/s',
			'https://doi.org/p',
			'https://doi.org/a'
		]);
		expect(referenceRows({ systems: [], ephemeris_archives: [] }, 'galaxy_references', [])).toEqual(
			[]
		);
	});

	it('count once with the same work of another section', () => {
		expect(referenceCount(credits, [])).toBe(2);
	});
});

describe('the papers of a panel', () => {
	it('are listed by title, with the authors and year as the note', () => {
		const paper = { short: 'Cautun et al. 2020', title: 'A title', url: 'https://doi.org/c' };
		expect(paperCredits([paper])).toEqual([
			{ key: 'https://doi.org/c', label: 'A title', url: 'https://doi.org/c', note: paper.short }
		]);
	});
});

describe('the credits of a star interior', () => {
	// As the export writes them: the models, then the works of the colour routes.
	const credits: ExtrasolarCredit[] = [
		{
			name: 'Gaia Data Release 4',
			kind: 'catalogue',
			organisation: 'ESA/Gaia/DPAC',
			source: 'https://www.cosmos.esa.int/web/gaia/dr4'
		},
		{
			name: 'JMDC',
			kind: 'catalogue',
			organisation: 'Chelli et al. 2016',
			source: 'https://cdsarc.cds.unistra.fr/viz-bin/cat/II/345'
		},
		{
			name: 'SIMBAD',
			kind: 'catalogue',
			organisation: 'CDS',
			source: 'https://simbad.cds.unistra.fr/'
		},
		{
			name: 'Hipparcos 2007',
			kind: 'catalogue',
			organisation: 'van Leeuwen 2007',
			source: 'https://cdsarc.cds.unistra.fr/viz-bin/cat/I/311'
		},
		{
			name: 'Hipparcos 1997',
			kind: 'catalogue',
			organisation: 'ESA 1997',
			source: 'https://cdsarc.cds.unistra.fr/viz-bin/cat/I/239'
		},
		{
			name: 'NASA Exoplanet Archive',
			kind: 'catalogue',
			organisation: 'NExScI',
			source: 'https://exoplanetarchive.ipac.caltech.edu/'
		},
		{
			name: 'MIST v2.5 stellar evolution tracks',
			kind: 'catalogue',
			organisation: 'MESA Isochrones and Stellar Tracks',
			source: 'https://mist.science/',
			citation: 'Dotter et al. 2026, ApJS 283, 64; Choi et al. 2016, ApJ 823, 102'
		},
		{
			name: 'Teff scale',
			kind: 'paper',
			organisation: 'Casagrande et al. 2010',
			source: 'https://doi.org/10.1051/0004-6361/200913204'
		},
		{
			name: 'Transformations',
			kind: 'paper',
			organisation: 'Flower 1996',
			source: 'https://doi.org/10.1086/177785'
		},
		{
			name: 'Bolometric corrections',
			kind: 'paper',
			organisation: 'Torres 2010',
			source: 'https://doi.org/10.1088/0004-6256/140/5/1158'
		}
	];
	const fit = (over: Partial<StarInterior>): StarInterior => ({
		id: 1,
		tier: 2,
		curated: null,
		stage: 'main_sequence',
		feh: 0,
		fehSource: 'assumed-solar',
		teff: 5800,
		teffSource: 'gaia-dr4-gspphot',
		luminositySource: 'gaia-dr4-flame',
		mass: { value: 1, range: null },
		radius: { value: 1, range: null },
		envelopeBaseRadius: { value: 0.7, range: null },
		envelopeBaseMass: { value: 0.98, range: null },
		convectiveCoreMass: null,
		heliumCoreMass: null,
		centreTemperature: { value: null, range: null },
		centreDensity: { value: null, range: null },
		centreX: null,
		centreY: null,
		...over
	});

	// A Hipparcos star at 10 pc, with no Gaia values.
	const HIPPARCOS = {
		parallax: 100,
		parallax_error: 0.5,
		astrometry_source: 'hipparcos-2007',
		hipparcos_photometry_source: 'hipparcos-2007',
		v_mag: 4.4,
		b_v: 0.65
	};
	const star = (values: Record<string, number | string> = {}) =>
		pointSourceRecord(valueColumns(values), credits);
	const paper = { short: 'Boyajian et al. 2012', title: 'Radii', url: 'https://doi.org/10.1/r' };
	const labels = (
		over: Partial<StarInterior>,
		values: Record<string, number | string> = HIPPARCOS,
		references = {}
	) => starInteriorCredits(fit(over), star(values), references).map((c) => c.label);

	it('credits the models first, then the catalogues of the inputs', () => {
		expect(labels({}, {})).toEqual(['MIST v2.5 stellar evolution tracks', 'Gaia Data Release 4']);
	});

	it('credits the relations and the photometry that a Teff from B − V came from', () => {
		expect(labels({ teffSource: 'casagrande-2010' })).toEqual([
			'MIST v2.5 stellar evolution tracks',
			'Gaia Data Release 4',
			'Hipparcos 1997',
			'Teff scale'
		]);
		const simbad = { ...HIPPARCOS, b_v: Number.NaN, simbad_b_mag: 5, simbad_v_mag: 4.4 };
		expect(labels({ teffSource: 'flower-1996' }, simbad)).toContain('SIMBAD');
	});

	it('credits the V and the distance of a luminosity from a bolometric correction', () => {
		expect(
			labels({ teffSource: 'flower-1996', luminositySource: 'bolometric-correction' })
		).toEqual([
			'MIST v2.5 stellar evolution tracks',
			'Hipparcos 2007',
			'Hipparcos 1997',
			'Transformations',
			'Bolometric corrections'
		]);
	});

	it('credits the source of the radius that a luminosity came from', () => {
		const radius = { teffSource: 'host-star', luminositySource: 'radius' };
		const host = {
			...HIPPARCOS,
			host_star_source: 'exoplanet-eu',
			host_teff_source: 'nasa-exoplanet-archive'
		};
		expect(labels(radius, { ...host, radius_literature: 1.1 }, { paper_radius: [paper] })).toEqual([
			'MIST v2.5 stellar evolution tracks',
			'NASA Exoplanet Archive',
			'Radii'
		]);
		expect(labels(radius, { ...host, angular_diameter: 1.5 })).toEqual([
			'MIST v2.5 stellar evolution tracks',
			'JMDC',
			'Hipparcos 2007',
			'NASA Exoplanet Archive'
		]);
	});

	it('cites the papers of a curated interior, from its block', () => {
		const curated = {
			structure: 'fluid',
			layers: [],
			sources: [{ title: 'Paper 2002 (A&A 1)', url: 'https://doi.org/10.1/x', note: 'layers' }]
		};
		expect(starInteriorCredits(fit({ tier: 0, curated }), star())).toEqual([
			{
				key: 'https://doi.org/10.1/x',
				label: 'Paper 2002 (A&A 1)',
				url: 'https://doi.org/10.1/x',
				note: 'layers'
			}
		]);
	});

	it('keeps the models out of the scene credits, which draw no interior', () => {
		expect(credits.filter(inSceneCredits).map((c) => c.name)).toEqual([
			'Gaia Data Release 4',
			'JMDC',
			'SIMBAD',
			'Hipparcos 2007',
			'Hipparcos 1997',
			'NASA Exoplanet Archive'
		]);
		expect(credits.filter(isInteriorCredit).map((c) => c.name)).toEqual([
			'MIST v2.5 stellar evolution tracks'
		]);
	});

	it('names the inputs of a fit', () => {
		expect(starSourceName('gaia-dr4-flame')).toBe('Gaia DR4 FLAME');
		expect(starSourceName('flower-1996')).toBe('B − V, Flower 1996');
		expect(starSourceName('radius')).toBe('Measured radius');
		expect(starSourceName('host-star')).toBe('Planet catalogues');
	});
});

describe('the star credits that /credits lists', () => {
	afterEach(() => configureHost({}));
	const credit = (name: string, source: string) =>
		({ name, source, organisation: 'X', license: null }) as never as ExtrasolarCredit;
	const meta = {
		tables: {
			'point-source': { distribution: 'non-commercial' },
			interior: { distribution: 'site-only' }
		},
		credits: [
			credit('Gaia', 'https://www.cosmos.esa.int/web/gaia/dr4'),
			credit('MIST', 'https://mist.science/'),
			credit('Flower', 'https://doi.org/10.1086/177785')
		]
	} as never as ExtrasolarMetadata;

	it('lists the models of the Interior table only where the host may show it', () => {
		// Flower's relations give the surface values of the Point source table too.
		configureHost({ textures: 'non-commercial' });
		expect(shownStarCredits(meta).map((c) => c.name)).toEqual(['Gaia', 'Flower']);
		configureHost({ textures: 'site-only' });
		expect(shownStarCredits(meta).map((c) => c.name)).toEqual(['Gaia', 'MIST', 'Flower']);
		configureHost({ textures: 'open' });
		expect(shownStarCredits(meta)).toEqual([]);
	});
});

describe('the sections of the catalogue credits', () => {
	const serving = (...objects: string[]) => ({ objects }) as never as ExtrasolarCredit;
	const sections = (credit: ExtrasolarCredit) => [isStarCredit(credit), isGalaxyCredit(credit)];

	it('lists a credit under the galaxies when it serves galaxies or their groups', () => {
		expect(sections(serving('galaxy'))).toEqual([false, true]);
		expect(sections(serving('galaxy', 'galaxy_group'))).toEqual([false, true]);
	});

	it('lists the catalogues of stars, star clusters and planets under the stars', () => {
		expect(sections(serving('star', 'star_system'))).toEqual([true, false]);
		expect(sections(serving('star_cluster'))).toEqual([true, false]);
		expect(sections(serving('planet'))).toEqual([true, false]);
	});

	it('lists a credit of both under each', () => {
		expect(sections(serving('star', 'galaxy'))).toEqual([true, true]);
		expect(sections(serving('galaxy', 'star_cluster'))).toEqual([true, true]);
	});

	it('lists a credit that names no kind under the stars', () => {
		expect(sections(serving())).toEqual([true, false]);
		expect(sections({} as never as ExtrasolarCredit)).toEqual([true, false]);
	});
});

describe('the catalogues that a compare row credits', () => {
	afterEach(() => configureHost({}));
	const credit = (name: string, objects: string[], kind: CreditKind = 'catalogue') =>
		({ name, kind, source: name, organisation: name, objects }) as never as ExtrasolarCredit;
	const meta = {
		tables: { 'point-source': { number: 1, distribution: 'non-commercial' } },
		credits: [
			credit('Gaia', ['star', 'star_system', 'planet']),
			credit('HECATE', ['galaxy']),
			credit('SDSS', ['star', 'galaxy']),
			credit('Abell', ['galaxy_group']),
			credit('YMW16', ['star'], 'paper')
		]
	} as never as ExtrasolarMetadata;
	const names = (ids: string[]) => compareCatalogueCredits(meta, ids).map((c) => c.name);

	it('credits the star catalogues for a star, and no catalogue of galaxies alone', () => {
		configureHost({ textures: 'non-commercial' });
		expect(names([`x-${STAR}`, 'naif-399'])).toEqual(['Gaia', 'SDSS']);
		expect(names(['naif-399'])).toEqual([]);
		expect(compareCatalogueCredits(null, [`x-${STAR}`])).toEqual([]);
	});
});
