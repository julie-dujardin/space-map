import { describe, expect, it } from 'vitest';
import {
	binaryPulsarPoint,
	timingRow,
	whiteDwarfFitRow
} from '#lib/fetch/extrasolar/__fixtures__/binary-pulsar.ts';
import {
	pointSourceRecord,
	tableRow,
	valueColumns
} from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import {
	ULX_SLUG,
	WHITE_DWARF_FIT_SLUG,
	X_RAY_BINARY_SLUG,
	type ExtrasolarRecord,
	type TableRow
} from '#lib/fetch/extrasolar/lookup.ts';
import {
	centralHoleSections,
	neutronStarCitations,
	neutronStarSections,
	neutronStarStats,
	pulsarRows,
	ulxSections,
	ulxStats,
	ulxXRaySections,
	whiteDwarfRows
} from './compact-rows';
import { neutronStar } from '#lib/scene/black-hole/compact.ts';
import { starIdentifiers, starSections, type StarRowEntry, type StarSection } from './star-rows';

const INVISIBLES = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('\\u00a0', 'g');
const plain = (s: string) => s.replace(INVISIBLES, '').replace(NO_BREAK, ' ');

const values = (rows: StarRowEntry[]) => rows.map((r) => [r.label, plain(r.value)]);
const section = (sections: StarSection[], key: string) => sections.find((s) => s.key === key);

/** A star with one row of the table `slug`. */
function withRow(slug: string, row: TableRow): ExtrasolarRecord {
	const record = pointSourceRecord(valueColumns({ parallax: 10, parallax_error: 0.1 }));
	return { ...record, rows: new Map([...record.rows, [slug, row]]) };
}

describe('the timing of a pulsar', () => {
	it('gives its spin, what that comes to and its dispersion measure', () => {
		const { timing } = pulsarRows(timingRow());
		expect(values(timing)).toEqual([
			['Rotation period', '5.255749014 ms'],
			['Period derivative', '(1.70000 ± 0.00020)×10⁻²⁰'],
			['Characteristic age', '4.9 billion years'],
			['Surface magnetic field', '3×10⁴ T'],
			['Spin-down luminosity', '4.70×10²⁶ W'],
			['Dispersion measure', '9.0230 ± 0.0005 pc cm⁻³']
		]);
	});

	it('says what its spin, field, axis and companion come to', () => {
		const { timing, orbit } = pulsarRows(timingRow());
		const tooltips = (rows: StarRowEntry[]) => rows.map((r) => r.tooltip && plain(r.tooltip));
		expect(tooltips(timing)[0]).toBe('190 turns a second');
		expect(tooltips(timing)[3]).toMatch(/× Earth|×Earth|Earth/);
		expect(tooltips(orbit)[1]).toMatch(/km$/);
		expect(tooltips(orbit)[3]).not.toMatch(/ — /);
		const planet = pulsarRows(timingRow({ companion_mass: 0.002 })).orbit[3];
		expect(plain(planet.tooltip ?? '')).toMatch(/^The median mass.* — .*Jupiter/);
		const slow = pulsarRows(timingRow({ period: 120 })).timing[0];
		expect(plain(slow.tooltip ?? '')).toBe('30 turns an hour');
	});

	it('takes the unit of an age after rounding it', () => {
		const age = pulsarRows(timingRow({ age: 999.6e6 })).timing[2];
		expect([age.label, plain(age.value)]).toEqual(['Characteristic age', '1 billion years']);
	});

	it('gives the error of a period it can show to ten figures', () => {
		const row = timingRow({ period: 1.5, period_error: 0.002 });
		expect(plain(pulsarRows(row).timing[0].value)).toBe('1.5000 ± 0.0020 s');
	});

	it('gives the orbit of a binary pulsar and what its companion is', () => {
		const { orbit } = pulsarRows(timingRow());
		expect(values(orbit)).toEqual([
			['Orbital period', expect.stringMatching(/^14\.5121\d* h$/)],
			['Projected semi-major axis', '0.5818172 lt-s'],
			['Eccentricity', '0.0000012'],
			['Companion mass', '0.11× Sun'],
			['Companion', 'Helium white dwarf']
		]);
		expect(orbit[3].tooltip).toMatch(/^The median mass/);
	});

	it('names no companion whose code is uncertain or whose codes disagree', () => {
		const companion = (companion_type: string) =>
			pulsarRows(timingRow({ companion_type })).orbit.find((r) => r.label === 'Companion');
		expect(companion('He(?)')).toBeUndefined();
		expect(companion('He[a+1],CO[b+2]')).toBeUndefined();
		expect(companion('NS[a+1],NS[b+2]')?.value).toBe('Neutron star');
	});

	it('has no rows for a star with no timing', () => {
		expect(pulsarRows(null)).toEqual({ timing: [], orbit: [] });
	});

	it('gives the spin of the pulsar of an X-ray binary that has no timing row', () => {
		const binary = tableRow(X_RAY_BINARY_SLUG, 8, [
			{ name: 'spin_period', type: 'float64', values: [0.417032] }
		]);
		const { timing, orbit } = pulsarRows(null, binary);
		expect(values(timing)).toEqual([['Rotation period', '417.032 ms']]);
		expect(timing[0].tooltip).toBe('2.4 turns a second');
		expect(orbit).toEqual([]);
		const page = section(starSections(withRow(X_RAY_BINARY_SLUG, binary)), 'timing');
		expect(values(page!.rows)).toEqual([['Rotation period', '417.032 ms']]);
		expect(pulsarRows(null, tableRow(X_RAY_BINARY_SLUG, 8, []))).toEqual({
			timing: [],
			orbit: []
		});
	});

	it('shows on the page of a binary-pulsar point, after its position', () => {
		const keys = starSections(binaryPulsarPoint(), {
			node: { id: 300 } as never
		}).map((s) => s.key);
		expect(keys).toEqual(['timing', 'binary', 'position']);
	});
});

describe('the fit of a white dwarf', () => {
	const fit = (values = {}) =>
		whiteDwarfRows(withRow(WHITE_DWARF_FIT_SLUG, whiteDwarfFitRow(values)));

	it('gives its spectral class, and says that a machine classed it', () => {
		const [cls] = fit().classification;
		expect([cls.label, plain(cls.value)]).toEqual(['Spectral class', 'DA']);
		expect(cls.tooltip).toMatch(/machine learning/);
		expect(fit({ spectral_class_source: 'obrien-2024' }).classification[0].tooltip).toBeUndefined();
	});

	it('leaves out a class that its spectral type already gives', () => {
		const typed = (spectralType: string, values = {}) => {
			const record = withRow(WHITE_DWARF_FIT_SLUG, whiteDwarfFitRow(values));
			return whiteDwarfRows({ ...record, metadata: { ...record.metadata, spectralType } });
		};
		expect(typed('DA2.5').classification).toEqual([]);
		expect(typed('DAH3', { spectral_class: 'DAH' }).classification).toEqual([]);
		expect(values(typed('DA2', { spectral_class: 'DAZ' }).classification)).toEqual([
			['Spectral class', 'DAZ']
		]);
		expect(values(typed('DC9', { spectral_class: 'DA' }).classification)).toEqual([
			['Spectral class', 'DA']
		]);
	});

	it('applies the fit that its spectral class gives, then shows the other', () => {
		const [applied, other] = fit().sections;
		expect(applied.title).toBe('White-dwarf fit');
		expect(values(applied.rows).map(([label]) => label)).toEqual([
			'Atmosphere',
			'Temperature',
			'Gravity',
			'Mass'
		]);
		expect(plain(applied.rows[0].value)).toBe('Hydrogen');
		expect(applied.rows[0].tooltip).toMatch(/hydrogen lines/);
		expect(plain(applied.rows[1].value)).toBe('12,500 ± 250 K');
		expect(other.title).toBe('Fit with a helium atmosphere');
		expect(plain(other.rows[0].value)).toBe('12,000 ± 240 K');
	});

	it('takes the helium fit for a helium class, and hydrogen without a class', () => {
		const [dq, dqOther] = fit({ spectral_class: 'hotDQ' }).sections;
		expect(plain(dq.rows[0].value)).toBe('Helium');
		expect(plain(dq.rows[1].value)).toBe('12,000 ± 240 K');
		expect(dqOther.title).toBe('Fit with a hydrogen atmosphere');
		const [unknown] = fit({ spectral_class: 'WD' }).sections;
		expect(plain(unknown.rows[0].value)).toBe('Hydrogen');
		expect(unknown.rows[0].tooltip).toMatch(/^Its atmosphere is not known/);
	});

	it('shows on the page of one white dwarf, after its classification', () => {
		const record = withRow(WHITE_DWARF_FIT_SLUG, whiteDwarfFitRow());
		const sections = starSections(record, {});
		const keys = sections.map((s) => s.key);
		expect(keys.slice(0, 3)).toEqual([
			'classification',
			'white-dwarf-fit',
			'white-dwarf-fit-other'
		]);
		const classification = section(sections, 'classification')!.rows;
		expect(classification.some((r) => r.label === 'Spectral class')).toBe(true);
	});
});

describe('the mass of a central black hole', () => {
	/** The Mass rows of a hole of the paper's mass, 40 million solar masses, at `paper` pc. */
	function massRows(
		mass: number,
		paper: number,
		adopted: number,
		fitted = false,
		method = 'maser'
	): StarRowEntry[] {
		const columns = [
			...valueColumns({ paper_mass: 4e7, mass, mass_method: method }),
			{ name: 'paper_distance', type: 'float64' as const, values: [paper] },
			{ name: 'paper_distance_fitted', type: 'bool' as const, values: [fitted] },
			{ name: 'adopted_distance', type: 'float64' as const, values: [adopted] }
		];
		const hole = tableRow('black-hole-mass', 11, columns);
		const record = { ...pointSourceRecord([]), home: 'black-hole-mass' };
		return section(centralHoleSections(record, hole), 'mass')!.rows;
	}

	it("gives the paper's distance, and the paper's mass where it is scaled", () => {
		const scaled = massRows(3.9e7, 7.6e6, 7.4e6);
		expect(values(scaled)).toEqual([
			['Mass', '39 million times the Sun'],
			['Method', 'Water maser disc'],
			['Distance in the paper', '24.8 million light-years']
		]);
		expect(plain(scaled[2].tooltip!)).toContain('a mass of 40 million times the Sun');
	});

	it('leaves out the distance where the masses and the distances agree', () => {
		expect(massRows(4e7, 7.6e6, 7.6e6).map((r) => r.label)).toEqual(['Mass', 'Method']);
	});

	it('gives the distance of a scaled mass whose distances agree to 3 figures', () => {
		// M96: the mass is scaled to the angular-diameter distance, which is less than the adopted one.
		const rows = massRows(3.99e7, 1.04e7, 1.042e7);
		expect(rows[2].label).toBe('Distance in the paper');
		expect(plain(rows[2].tooltip!)).toContain('a mass of 40 million times the Sun');
	});

	it("says that a mass with a fitted distance is the paper's", () => {
		// NGC 4258: the masers fit the distance with the mass.
		const rows = massRows(4e7, 7.6e6, 7.53e6, true);
		expect(rows[2].tooltip).toBe("The mass here is the paper's, as measured at this distance.");
	});

	it("says that a mass the export does not scale is the paper's", () => {
		// A reverberation mass does not depend on the distance.
		const rows = massRows(4e7, 7.6e6, 9.1e6, false, 'reverberation');
		expect(values(rows).slice(1)).toEqual([
			['Method', 'Reverberation mapping'],
			['Distance in the paper', '24.8 million light-years']
		]);
		expect(rows[2].tooltip).toBe("The mass here is the paper's, as measured at this distance.");
	});
});

describe('a ULX candidate', () => {
	/** Walton's row of 2CXO J140332.3+542102 (M101 ULX-1), at M101's distance
	 *  and at the paper's `paper` pc. */
	function ulx(paper = 6950240): TableRow {
		return tableRow(ULX_SLUG, 12, [
			...valueColumns({
				class_basis: 'candidate',
				position_catalogue: 'csc2',
				distance_origin: 'CosmicFlows',
				adopted_method: 'galaxy'
			}),
			{ name: 'ra', type: 'float64', values: [210.884965452727] },
			{ name: 'dec', type: 'float64', values: [54.3507897028299] },
			{ name: 'position_error', type: 'float32', values: [0.3623666763305664] },
			{ name: 'csc2_name', type: 'string', values: ['2CXO J140332.3+542102'] },
			{ name: 'swift_name', type: 'string', values: ['2SXPS J140332.6+542103'] },
			{ name: 'peak_luminosity_csc2', type: 'float64', values: [2.2520161703375236e39] },
			{ name: 'peak_luminosity_2sxps', type: 'float64', values: [3.0081391786792886e39] },
			{ name: 'peak_flux_csc2', type: 'float64', values: [3.896e-16] },
			{ name: 'peak_flux_2sxps', type: 'float64', values: [5.205e-16] },
			{ name: 'paper_distance', type: 'float64', values: [paper] },
			{ name: 'adopted_distance', type: 'float64', values: [6752590.117725162] },
			{ name: 'adopted_distance_error', type: 'float64', values: [111760.94467065018] },
			{ name: 'ulx_missions', type: 'int8', values: [2] },
			{ name: 'first_detection', type: 'float64', values: [51629.027786144674] },
			{ name: 'swift_chandra_match', type: 'int8', values: [3] },
			{ name: 'archival_catalogues', type: 'list', values: [2] },
			{ name: 'archival_catalogues.item', type: 'dict', values: ['S04', 'LM05'] }
		]);
	}
	const record = (row: TableRow): ExtrasolarRecord => {
		const base = pointSourceRecord([]);
		return {
			...base,
			home: ULX_SLUG,
			metadata: { ...base.metadata, class: 'ultraluminous X-ray source' },
			rows: new Map([[ULX_SLUG, row]])
		};
	};

	it("has the cards of its brightest peak, its galaxy's distance and the low accuracy of that", () => {
		const [cards] = ulxStats(ulx());
		expect(cards.map((c) => [c.label, plain(c.value)])).toEqual([
			['Peak luminosity', '3.01×10³² W'],
			['Distance', '22 Mly'],
			['Position accuracy', 'Low']
		]);
		expect(cards[2].tooltip).toMatch(/host galaxy/);
	});

	it("lists its catalogue designations, and not Walton et al.'s own key", () => {
		const page = record(ulx());
		const crossIds = [{ catalogue: 'walton-2022-ulx', release: '2022', catalogueId: '1234' }];
		const ids = starIdentifiers({ ...page, metadata: { ...page.metadata, crossIds } });
		expect(ids.map((r) => [r.label, r.value])).toEqual([
			['CSC2', '2CXO J140332.3+542102'],
			['2SXPS', '2SXPS J140332.6+542103']
		]);
	});

	it('is a candidate, with its X-ray values, its distance and its place', () => {
		const sections = ulxSections(record(ulx()), ulx());
		expect(sections.map((s) => s.key)).toEqual([
			'classification',
			'ulx-luminosity',
			'ulx-flux',
			'ulx-detection',
			'distance',
			'position'
		]);
		const [cls] = section(sections, 'classification')!.rows;
		expect([plain(cls.value), cls.note, cls.dot]).toEqual([
			'Ultraluminous X-ray source',
			'Candidate',
			'bg-amber-400'
		]);
		expect(cls.tooltip).toMatch(/Walton et al\. \(2022\)/);
		expect(values(section(sections, 'ulx-luminosity')!.rows)).toEqual([
			['CSC2', '2.25×10³² W'],
			['2SXPS', '3.01×10³² W']
		]);
		expect(section(sections, 'ulx-luminosity')!.rows.map((r) => plain(r.note!))).toEqual([
			'0.5–7 keV',
			'0.3–10 keV'
		]);
		// Walton's measured fluxes, to the four figures of the paper.
		expect(values(section(sections, 'ulx-flux')!.rows)).toEqual([
			['CSC2', '3.896×10⁻¹⁶ W/m²'],
			['2SXPS', '5.205×10⁻¹⁶ W/m²']
		]);
		expect(values(section(sections, 'ulx-detection')!.rows)).toEqual([
			['Missions above the ULX limit', '2 of 3'],
			['First detection', expect.stringMatching(/2000/)],
			['Swift and Chandra match', 'Blend of sources'],
			['Earlier ULX catalogues', 'Swartz et al. 2004, Liu & Mirabel 2005']
		]);
		expect(values(section(sections, 'distance')!.rows)).toEqual([
			['Distance', '22.02 ± 0.36 million light-years'],
			['Method', 'Distance of its host galaxy'],
			['Distance in the paper', '22.7 million light-years']
		]);
		expect(values(section(sections, 'position')!.rows)).toEqual([
			['Right ascension', '14ʰ 03ᵐ 32.392ˢ'],
			['Declination', '+54° 21′ 02.84″'],
			['Position error', '0.36″'],
			['Position from', 'CSC2']
		]);
		const error = section(sections, 'position')!.rows.find((r) => r.label === 'Position error');
		expect(error!.definition).toMatch(/\(1σ\) on each axis/);
	});

	it('shows a measured flux with no luminosity, and no flux that the row lacks', () => {
		const row = tableRow(ULX_SLUG, 12, [
			{ name: 'peak_flux_4xmm', type: 'float64', values: [1.234e-15] },
			{ name: 'paper_distance', type: 'float64', values: [6950240] }
		]);
		const sections = ulxXRaySections(row);
		expect(sections.map((s) => s.key)).toEqual(['ulx-flux']);
		expect(values(sections[0].rows)).toEqual([['4XMM-DR10', '1.234×10⁻¹⁵ W/m²']]);
	});

	it("leaves out the paper's distance where it is the adopted one", () => {
		const rows = section(ulxSections(record(ulx()), ulx(6752590)), 'distance');
		expect(rows!.rows.map((r) => r.label)).toEqual(['Distance', 'Method']);
	});

	it('gives its X-ray values on the page of the X-ray binary that it is', () => {
		const sections = ulxXRaySections(ulx());
		expect(sections.map((s) => s.key)).toEqual(['ulx-luminosity', 'ulx-flux', 'ulx-detection']);
	});

	it('gives its X-ray values on the page of the star of SIMBAD that it is, before its place', () => {
		const star = withRow(ULX_SLUG, ulx());
		const keys = starSections(star).map((s) => s.key);
		expect(keys.filter((key) => key.startsWith('ulx-'))).toEqual([
			'ulx-luminosity',
			'ulx-flux',
			'ulx-detection'
		]);
		expect(keys.indexOf('ulx-detection') + 1).toBe(keys.indexOf('position'));
	});
});

describe('neutronStarSections', () => {
	const pulsar = (timing: Record<string, number | string>) =>
		({
			id: 7,
			home: 'pulsar-timing',
			metadata: { class: 'pulsar' },
			rows: new Map([['pulsar-timing', tableRow('pulsar-timing', 7, valueColumns(timing))]])
		}) as unknown as ExtrasolarRecord;
	const sections = (record: ExtrasolarRecord) => neutronStarSections(neutronStar(record));
	const shown = (record: ExtrasolarRecord) =>
		sections(record)[0].rows.map(({ label, note }) => [label, note ?? null]);

	it('leaves out the class defaults, which only the scene draws', () => {
		expect(sections(pulsar({ period: 1 }))).toEqual([]);
		expect(neutronStarStats(neutronStar(pulsar({ period: 1 }))!)).toEqual([]);
		expect(shown(pulsar({ surface_temperature: 4e5 }))).toEqual([['Surface temperature', null]]);
	});

	it('shows measured values with their bounds, and a temperature from the age estimated', () => {
		const record = pulsar({
			mass: 1.4,
			mass_lower: 1.3,
			mass_upper: 1.5,
			radius: 13,
			radius_lower: 12,
			radius_upper: 14,
			surface_temperature: 4e5,
			surface_temperature_basis: 'age'
		});
		expect(shown(record)).toEqual([
			['Mass', null],
			['Radius', null],
			['Surface temperature', 'estimated']
		]);
		const [mass, radius, temperature] = sections(record)[0].rows;
		expect(plain(mass.tooltip!)).toMatch(/[±–]/);
		expect(radius.value.replace(INVISIBLES, '').replace(NO_BREAK, ' ')).toBe('13.0 ± 1.0 km');
		expect(temperature.tooltip).toMatch(/age/);
	});

	it('shows a temperature in the same unit with bounds as without', () => {
		const temperature = (columns: Record<string, number>) =>
			sections(pulsar({ surface_temperature: 4e5, ...columns }))[0]
				.rows[0].value.replace(INVISIBLES, '')
				.replace(NO_BREAK, ' ');
		const unit = temperature({}).split(' ').at(-1)!;
		const bounded = temperature({ surface_temperature_lower: 3e5, surface_temperature_upper: 5e5 });
		expect(bounded).toMatch(/[±–]/);
		expect(bounded.endsWith(` ${unit}`)).toBe(true);
	});

	it("gives a mass from a System row none of the timing mass's bounds", () => {
		const timed = neutronStar(pulsar({ mass: 1.4, mass_lower: 1.3, mass_upper: 1.5 }))!;
		const held = { ...timed, mass: 1.8, massRow: 'system' as const };
		const [mass] = neutronStarSections(held)[0].rows;
		expect(plain(mass.tooltip!)).not.toMatch(/[±–]/);
	});

	it('takes a mass row in place of its own, and none for null', () => {
		const star = neutronStar(pulsar({ mass: 1.4, radius: 13 }));
		const given = { label: 'Mass', value: 'given' };
		expect(neutronStarSections(star, given)[0].rows[0]).toBe(given);
		expect(neutronStarSections(star, null)[0].rows.map((r) => r.label)).toEqual(['Radius']);
	});

	it('comes first among the sections of a pulsar, and not for a star', () => {
		const record = pulsar({ distance: 100, surface_temperature: 4e5 });
		expect(starSections(record)[0].key).toBe('neutron-star');
		expect(sections(pointSourceRecord([]))).toEqual([]);
	});
});

describe('neutronStarCitations', () => {
	const cite = (field: string, source: string, short: string) => [
		{ name: `${field}_reference`, type: 'list' as const, values: [1] },
		{ name: `${field}_reference.source`, type: 'dict' as const, values: [source] },
		{ name: `${field}_reference.short`, type: 'dict' as const, values: [short] }
	];
	const pulsar = (timing: Record<string, number>) =>
		({
			id: 7,
			home: 'pulsar-timing',
			metadata: { class: 'pulsar' },
			rows: new Map([
				[
					'pulsar-timing',
					tableRow('pulsar-timing', 7, [
						...valueColumns(timing),
						...cite('mass', 'freire-ns-masses', 'Freire'),
						...cite('surface_temperature', 'ioffe-cooling-neutron-stars', 'Potekhin et al. 2020')
					])
				]
			])
		}) as unknown as ExtrasolarRecord;

	it('cites the values of the Pulsar timing row', () => {
		const cited = neutronStarCitations(
			neutronStar(pulsar({ mass: 1.4, surface_temperature: 4e5 }))
		);
		expect(cited.map(({ short }) => short)).toEqual(['Freire', 'Potekhin et al. 2020']);
	});

	it('cites no default, and no timing mass that a System-row mass replaces', () => {
		const cited = neutronStarCitations(neutronStar(pulsar({ surface_temperature: 4e5 })));
		expect(cited.map(({ short }) => short)).toEqual(['Potekhin et al. 2020']);
		expect(neutronStarCitations(neutronStar(pointSourceRecord([])))).toEqual([]);
		const timed = neutronStar(pulsar({ mass: 1.4, surface_temperature: 4e5 }))!;
		const held = neutronStarCitations({ ...timed, mass: 1.8, massRow: 'system' });
		expect(held.map(({ short }) => short)).toEqual(['Potekhin et al. 2020']);
	});
});
