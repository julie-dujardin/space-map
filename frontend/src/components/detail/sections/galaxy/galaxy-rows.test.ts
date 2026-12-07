import { describe, expect, it } from 'vitest';
import {
	ABOUT_KINDS,
	MILKY_WAY_COLUMNS,
	MILKY_WAY_ENTRY,
	galaxyRecord
} from '#lib/fetch/extrasolar/__fixtures__/galaxy.ts';
import { catalogueCounts, galaxyRow } from '#lib/fetch/extrasolar/galaxies.ts';
import { ANDROMEDA_MEMBERS, andromedaRecord } from '#lib/fetch/extrasolar/__fixtures__/places.ts';
import { memberIds } from '#lib/fetch/extrasolar/lookup.ts';
import {
	CAT_PLANETARY_SYSTEMS,
	CAT_SOLAR_SYSTEM,
	CAT_STARS,
	CAT_STAR_SYSTEMS
} from '#lib/fetch/groups/registry.ts';
import { getLocale, overwriteGetLocale } from '#lib/paraglide/runtime.js';
import type { StarSection } from '../star/star-rows';
import { HOME_GALAXY_TILES, galaxySections, galaxyStats, galaxyWorks } from './galaxy-rows';
import { magnitudeValue } from './place-rows';
import type { ColumnSpec } from '#lib/fetch/extrasolar/__fixtures__/writer.ts';

/** The text without its bidi isolates and word joiners, with plain spaces. */
const CONTROLS = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('\\u00a0', 'g');
const plain = (s: string) => s.replace(CONTROLS, '').replace(NO_BREAK, ' ');
const BIDI_MARKS = new RegExp('[\\u200e\\u200f\\u061c]');

const row = () => galaxyRow(galaxyRecord());
const counts = () => catalogueCounts(ABOUT_KINDS);
const sections = () => galaxySections(row(), MILKY_WAY_ENTRY, { home: true, counts: counts() });

/** The rows of a section as label, value and note. */
function rowsOf(all: StarSection[], key: string): [string, string, string?][] {
	const section = all.find((s) => s.key === key);
	return (section?.rows ?? []).map((r) => [r.label, plain(r.value), r.note]);
}

describe('the sections of a galaxy', () => {
	it('come in panel order, each under its title', () => {
		expect(sections().map((s) => [s.key, s.title])).toEqual([
			['classification', 'Classification'],
			['structure', 'Structure'],
			['mass', 'Mass'],
			['rotation', 'Rotation'],
			['population', 'Stars and planets'],
			['companions', 'Companions'],
			['position', 'Position'],
			['catalogue', 'In this catalogue']
		]);
	});

	it('show the Redshift row at the figures of its papers', () => {
		const all = sections();
		expect(rowsOf(all, 'classification')).toEqual([
			['Morphological type', 'SAB(rs)bc', undefined],
			['Bar', 'Yes', undefined],
			['Age', '13 Ga', undefined]
		]);
		expect(rowsOf(all, 'mass')).toEqual([
			['Total mass', '1.08×10¹² M☉ (0.94–1.28×10¹² M☉)', undefined],
			['Stellar mass', '5.04×10¹⁰ M☉ (4.52–5.47×10¹⁰ M☉)', undefined],
			['Stellar halo mass', '(1.4 ± 0.4)×10⁹ M☉', undefined],
			['Central black hole mass', '(4.297 ± 0.012)×10⁶ M☉', undefined]
		]);
		expect(rowsOf(all, 'position')).toEqual([
			['Right ascension', '17ʰ 45ᵐ 40.03ˢ', undefined],
			['Declination', '-29° 00′ 28.2″', undefined],
			['Epoch', 'J2017.5', undefined],
			['Distance to the centre', '27,000 ± 110 ly', undefined]
		]);
	});

	it('show a length that a paper gives in parsecs in light years', () => {
		expect(rowsOf(sections(), 'structure')).toEqual([
			['Half-light radius', '18,800 ± 1,200 ly', undefined],
			['Disc scale length', '8,610 ± 420 ly', undefined],
			['Thin disc scale height', '980 ± 200 ly', undefined],
			['Thick disc scale height', '2,940 ± 590 ly', undefined],
			['Disc radius', '≥ 84,800 ly', undefined],
			['Bar half-length', '16,310 ± 650 ly', undefined]
		]);
	});

	it('mark an estimate, and show a count that is a range as a range', () => {
		const all = sections();
		expect(rowsOf(all, 'population')).toEqual([
			['Stars', '100–200B', 'estimated'],
			['Star formation rate', '1.65 ± 0.19 M☉/yr', undefined],
			['Core-collapse supernovae', '1.63 ± 0.46 per century', undefined],
			['Planets per star', '1.60 (0.71–2.32)', undefined],
			['Free-floating planets per star', '21 (8–44)', undefined],
			['Planets', '80–500B', 'estimated']
		]);
		expect(rowsOf(all, 'rotation')).toEqual([
			['Rotation speed at the Sun', '236 ± 7 km/s', undefined],
			['Orbital period of the Sun', '212 ± 11 Ma', 'estimated']
		]);
	});

	it('show a lower limit as one', () => {
		expect(rowsOf(sections(), 'companions')).toEqual([
			['Globular clusters', '157', undefined],
			['Satellite galaxies', '≥ 65', undefined]
		]);
	});

	it('write a count in the digits of the locale', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'de');
		try {
			const all = sections();
			expect(rowsOf(all, 'population')[0][1]).toBe('100–200 Mrd.');
			const stars = all.flatMap((s) => s.rows).find((r) => r.label === 'Sterne');
			expect(plain(stars!.tooltip!)).toBe('100–200 Milliarden');
			expect(rowsOf(all, 'catalogue')[0][1]).toBe('180.622.691');
		} finally {
			overwriteGetLocale(base);
		}
	});

	it('write a Hebrew span with no bidi marks, in logical order', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'he');
		try {
			const stars = sections().find((s) => s.key === 'population')!.rows[0];
			expect(plain(stars.value)).toBe('100–200B');
			expect(plain(stars.tooltip!)).toBe('100–200 מיליארד');
			expect(stars.value + stars.tooltip).not.toMatch(BIDI_MARKS);
		} finally {
			overwriteGetLocale(base);
		}
	});

	it('give only the exact count where the value already spells the word', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'ja');
		try {
			const stars = sections().find((s) => s.key === 'population')!.rows[0];
			expect([plain(stars.value), stars.tooltip]).toEqual(['1000–2000億', undefined]);
		} finally {
			overwriteGetLocale(base);
		}
	});

	it.each([
		['ru', '≥ 84 800 световых лет'],
		['pl', '≥ 84 800 lat świetlnych']
	] as const)('take the plural of a light year from the figure shown in %s', (locale, text) => {
		const base = getLocale;
		overwriteGetLocale(() => locale);
		try {
			const radius = sections().find((s) => s.key === 'structure')!.rows[4];
			expect(plain(radius.tooltip!)).toBe(text);
		} finally {
			overwriteGetLocale(base);
		}
	});

	it('write the scale words of a Portuguese mass on the long scale, as its age', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'pt');
		try {
			const tooltips = sections().flatMap((s) => s.rows.map((r) => r.tooltip && plain(r.tooltip)));
			expect(tooltips).toContain('Formou-se há 13 mil milhões de anos');
			expect(tooltips).toContain('1,08 (0,94–1,28) biliões de vezes o Sol');
		} finally {
			overwriteGetLocale(base);
		}
	});

	it('name no source on a value: the works are in the footer', () => {
		const rows = sections().flatMap((s) => s.rows);
		expect(rows.length).toBeGreaterThan(20);
		const tooltips = rows.filter((r) => r.tooltip !== undefined);
		expect(tooltips.map((r) => [r.label, plain(r.tooltip!)])).toEqual([
			['Age', 'Formed 13 billion years ago'],
			['Half-light radius', '18,800 ± 1,200 light-years'],
			['Disc scale length', '8,610 ± 420 light-years'],
			['Thin disc scale height', '980 ± 200 light-years'],
			['Thick disc scale height', '2,940 ± 590 light-years'],
			['Disc radius', '≥ 84,800 light-years'],
			['Bar half-length', '16,310 ± 650 light-years'],
			['Total mass', '1.08 (0.94–1.28) trillion times the Sun'],
			['Stellar mass', '50.4 (45.2–54.7) billion times the Sun'],
			['Stellar halo mass', '(1.40 ± 0.40) billion times the Sun'],
			['Central black hole mass', '(4.30 ± 0.01) million times the Sun'],
			['Stars', '100–200 billion'],
			['Planets', '80–500 billion'],
			['Distance to the centre', '27,000 ± 110 light-years']
		]);
	});

	it('keep the figure of a lower limit left to right beside a unit in Arabic letters', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'ar');
		try {
			const [LRI, FSI, PDI] = [0x2066, 0x2068, 0x2069].map((code) => String.fromCharCode(code));
			const value = (key: string, label: number) =>
				sections().find((s) => s.key === key)!.rows[label].value;
			// Disc radius: the unit is outside the isolate of the figure.
			const radius = value('structure', 4);
			expect(radius.startsWith(`≥ ${FSI}${LRI}84,800${PDI}\u00a0`)).toBe(true);
			expect(radius.endsWith(PDI)).toBe(true);
			// Satellite galaxies: a bare figure.
			expect(value('companions', 1)).toBe(`≥ ${LRI}65${PDI}`);
		} finally {
			overwriteGetLocale(base);
		}
	});

	it('label what the catalogue holds as the catalogue, and cite no paper for it', () => {
		const catalogue = sections().find((s) => s.key === 'catalogue');
		expect(catalogue?.title).toBe('In this catalogue');
		expect(catalogue?.rows.map((r) => [r.label, r.value, r.tooltip, r.note])).toEqual([
			['Stars', '180,622,691', undefined, undefined],
			['Star systems', '1,689,592', undefined, undefined],
			['Planets', '7,538', undefined, undefined]
		]);
	});

	it('put the groups of the galaxy under its classification, not under its discovery', () => {
		const groups = [{ name: 'Milky Way subgroup' }, { name: 'Local Group' }];
		const all = galaxySections(row(), MILKY_WAY_ENTRY, { home: true, partOf: groups });
		expect(all.find((s) => s.key === 'classification')?.rows.at(-1)).toEqual({
			label: 'part of',
			value: '',
			entities: groups
		});
		// With no other row, the groups still have their section.
		expect(galaxySections(null, null, { partOf: groups }).map((s) => s.key)).toEqual([
			'classification'
		]);
	});

	it('leave out the catalogue for a galaxy whose objects it does not hold', () => {
		const keys = galaxySections(row(), MILKY_WAY_ENTRY, { home: true }).map((s) => s.key);
		expect(keys).not.toContain('catalogue');
	});

	it('show only the facts that the entry has', () => {
		const entry = {
			references: MILKY_WAY_ENTRY.references,
			facts: { age: MILKY_WAY_ENTRY.facts!.age }
		};
		expect(galaxySections(row(), entry, { home: true }).map((s) => s.key)).toEqual([
			'classification',
			'mass',
			'population',
			'position'
		]);
		expect(rowsOf(galaxySections(row(), entry, { home: true }), 'population')).toEqual([
			['Star formation rate', '1.65 ± 0.19 M☉/yr', undefined]
		]);
	});

	it('show the row of a galaxy with no entry, and nothing where the row is barred', () => {
		expect(rowsOf(galaxySections(row(), null, { home: true }), 'classification')).toEqual([
			['Morphological type', 'SAB(rs)bc', undefined],
			['Bar', 'Yes', undefined]
		]);
		expect(galaxySections(null, null)).toEqual([]);
	});

	it('show a value with no bounds at its own figures', () => {
		const bare = MILKY_WAY_COLUMNS.filter(
			({ name }) => !name.endsWith('_lower') && !name.endsWith('_upper')
		);
		const all = galaxySections(galaxyRow(galaxyRecord(bare)), null, { home: true });
		expect(rowsOf(all, 'mass')).toEqual([
			['Total mass', '1.08×10¹² M☉', undefined],
			['Stellar mass', '5.04×10¹⁰ M☉', undefined]
		]);
		expect(rowsOf(all, 'position').at(-1)).toEqual([
			'Distance to the centre',
			'27,000 ly',
			undefined
		]);
	});
});

describe('a galaxy of the catalogues', () => {
	const andromeda = () => galaxyRow(andromedaRecord());

	it('lists its satellites and star clusters in the order of its Redshift row', () => {
		expect(memberIds(andromedaRecord())).toEqual(ANDROMEDA_MEMBERS);
	});

	it('has its distance, its shape and its brightness', () => {
		const all = galaxySections(andromeda(), null);
		expect(all.map((s) => s.key)).toEqual([
			'classification',
			'distance',
			'structure',
			'brightness',
			'position'
		]);
		expect(rowsOf(all, 'distance')).toEqual([
			['Distance', '2.495 ± 0.036 Mly', undefined],
			['Method', 'Cepheid variables', undefined],
			['Light travel time', '2.5 Ma', undefined],
			['Redshift', '-0.001001 ± 0.000013', 'heliocentric']
		]);
		expect(rowsOf(all, 'structure')).toEqual([
			['Apparent diameter', '191′', 'D25 isophote, B band'],
			['Axis ratio', '0.32', undefined],
			['Inclination', '77°', undefined],
			['Position angle', '35°', undefined]
		]);
		expect(rowsOf(all, 'brightness')).toEqual([
			['Apparent magnitude (V)', '3.44 ± 0.04', undefined],
			['Infrared magnitude (W1)', '0.72 ± 0.02', "Misses part of the galaxy's light"]
		]);
	});

	it('spells out a distance in millions of light years, and when its light left', () => {
		const rows = galaxySections(andromeda(), null).find((s) => s.key === 'distance')!.rows;
		expect(rows.map((r) => r.tooltip && plain(r.tooltip))).toEqual([
			'2.495 ± 0.036 million light years',
			undefined,
			'2.5 million years ago',
			undefined
		]);
	});

	it('has a distance card before its type', () => {
		const cards = galaxyStats(andromeda(), null).flat();
		expect(cards.map((c) => [c.label, plain(c.value)])).toEqual([
			['Distance', '2.5 Mly'],
			['Type', 'SA(s)b']
		]);
	});

	it('gives the galaxy of the Sun the distance to its centre, and no distance of its own', () => {
		const keys = galaxySections(row(), MILKY_WAY_ENTRY, { home: true }).map((s) => s.key);
		expect(keys).not.toContain('distance');
		const away = galaxySections(row(), MILKY_WAY_ENTRY);
		expect(rowsOf(away, 'distance')[0]).toEqual(['Distance', '27,000 ly', undefined]);
		expect(rowsOf(away, 'position').map(([label]) => label)).not.toContain(
			'Distance to the centre'
		);
	});
});

describe('the kinds of a galaxy', () => {
	const flag = (name: string, value: boolean, source: string): ColumnSpec[] => [
		{ name, type: 'bool', values: [value] },
		{
			name: `${name === 'interacting' ? 'interaction' : name}_source`,
			type: 'dict',
			values: [source]
		}
	];
	const kinded = (more: ColumnSpec[]) => galaxyRow(galaxyRecord([...MILKY_WAY_COLUMNS, ...more]));

	it('follow the type, each with its own row', () => {
		const row = kinded([
			...flag('bar', false, 'galaxy-zoo-desi'),
			...flag('ring', false, 'buta-2015'),
			...flag('interacting', true, 'nair-abraham-2010'),
			{ name: 'in_void', type: 'bool', values: [false] },
			{ name: 'void_source', type: 'dict', values: ['desivast'] },
			{ name: 'activity_class', type: 'dict', values: ['seyfert-1.9'] },
			{ name: 'radio_class', type: 'dict', values: ['fsrq'] }
		]);
		expect(rowsOf(galaxySections(row, MILKY_WAY_ENTRY), 'classification')).toEqual([
			['Morphological type', 'SAB(rs)bc', undefined],
			['Bar', 'Yes', undefined],
			['Ring', 'No', undefined],
			['Interacting', 'Yes', undefined],
			['In a void', 'No', undefined],
			['Nuclear activity', 'Seyfert 1.9', undefined],
			['Radio class', 'Flat-spectrum radio quasar', undefined],
			['Age', '13 Ga', undefined]
		]);
	});

	it('name each radio class and each class of the nucleus', () => {
		const value = (column: string, text: string) =>
			rowsOf(
				galaxySections(kinded([{ name: column, type: 'dict', values: [text] }]), null),
				'classification'
			)[2][1];
		expect(
			['fr-i', 'fr-ii', 'radio-galaxy', 'bl-lac', 'blazar'].map((c) => value('radio_class', c))
		).toEqual(['FR I', 'FR II', 'Radio galaxy', 'BL Lac', 'Blazar of uncertain type']);
		expect(['seyfert', 'seyfert-2', 'liner'].map((c) => value('activity_class', c))).toEqual([
			'Seyfert',
			'Seyfert 2',
			'LINER'
		]);
	});

	it('give a dwarf the class that has no page, and its absolute V', () => {
		const row = kinded([{ name: 'absolute_v_mag', type: 'float32', values: [-5.4] }]);
		const all = galaxySections(row, null, {
			kinds: ['dwarf', 'dwarf-spheroidal', 'ultra-faint-dwarf', 'satellite']
		});
		expect(rowsOf(all, 'classification')[1]).toEqual([
			'Dwarf class',
			'Ultra-faint dwarf',
			undefined
		]);
		expect(rowsOf(all, 'brightness')).toEqual([['Absolute magnitude (V)', '-5.40', undefined]]);
		const transition = galaxySections(row, null, { kinds: ['dwarf', 'transition-dwarf'] });
		expect(rowsOf(transition, 'classification')[1][1]).toBe('Transition dwarf');
	});

	it('have no rows where the catalogues say nothing', () => {
		const labels = rowsOf(
			galaxySections(row(), MILKY_WAY_ENTRY, { kinds: ['spiral'] }),
			'classification'
		);
		expect(labels.map(([label]) => label)).toEqual(['Morphological type', 'Bar', 'Age']);
	});

	it('take the bar of the family masks from a type that states a family', () => {
		const bar = (type: string, source: string, vote?: boolean) => {
			const columns = [
				...MILKY_WAY_COLUMNS.filter(({ name }) => !name.startsWith('morpholog')),
				{ name: 'morphological_type', type: 'dict', values: [type] },
				{ name: 'morphology_source', type: 'dict', values: [source] },
				...(vote === undefined ? [] : flag('bar', vote, 'galaxy-zoo-desi'))
			] satisfies ColumnSpec[];
			const all = galaxySections(galaxyRow(galaxyRecord(columns)), null);
			return rowsOf(all, 'classification').find(([label]) => label === 'Bar');
		};
		expect(bar('SA(s)b', 'hecate', true)).toEqual(['Bar', 'No', undefined]);
		expect(bar('SB(r)c', 'hecate', false)).toEqual(['Bar', 'Yes', undefined]);
		expect(bar('SAB(rs)bc', 'galaxy-literature')).toEqual(['Bar', 'Yes', undefined]);
		// An estimated type keeps the vote. An estimated type alone gives an estimate.
		expect(bar('SA(s)b', 'galaxy-zoo-desi', true)).toEqual(['Bar', 'Yes', 'estimated']);
		expect(bar('SB(s)b', 'galaxy-zoo-desi')).toEqual(['Bar', 'Yes', 'estimated']);
		expect(bar('Sb', 'hecate', true)).toEqual(['Bar', 'Yes', 'estimated']);
		expect(bar('Sb', 'hecate')).toBeUndefined();
	});
});

describe('the works of a galaxy', () => {
	it('lists each cited work once', () => {
		const works = galaxyWorks(row(), MILKY_WAY_ENTRY, true);
		const shorts = works.map((work) => work.short);
		expect(new Set(shorts).size).toBe(shorts.length);
		expect(shorts).toHaveLength(20);
		expect(shorts).toContain('Xu et al. 2022');
		expect(shorts).toContain('Chabrier 2003');
	});

	it('lists the works of every column group and every fact of the entry', () => {
		const urls = new Set(galaxyWorks(row(), MILKY_WAY_ENTRY, true).map((work) => work.url));
		const cited = [
			...Object.values(MILKY_WAY_ENTRY.references ?? {}).flatMap((works) => works ?? []),
			...Object.values(MILKY_WAY_ENTRY.facts ?? {}).flatMap((fact) => fact?.references ?? [])
		];
		expect(cited.length).toBeGreaterThan(20);
		expect(cited.filter((work) => !urls.has(work.url))).toEqual([]);
	});

	it('leaves out the works of a fact with no row', () => {
		const entry = { facts: { age: MILKY_WAY_ENTRY.facts!.age } };
		expect(galaxyWorks(row(), entry, true).map((work) => work.short)).toEqual(['Xiang & Rix 2022']);
	});
});

describe('the age tooltip of a galaxy', () => {
	it.each([
		['ar', 'تشكّلت'],
		['he', 'נוצרה']
	] as const)('agrees with a feminine galaxy in %s', (locale, formed) => {
		const base = getLocale;
		overwriteGetLocale(() => locale);
		try {
			const age = sections()[0].rows.find((r) => r.tooltip !== undefined);
			expect(age?.tooltip).toContain(formed);
		} finally {
			overwriteGetLocale(base);
		}
	});
});

describe('the cards of a galaxy', () => {
	it('are one row of three: its stars as an estimate, its width and its type', () => {
		const rows = galaxyStats(row(), MILKY_WAY_ENTRY, true);
		expect(rows.map((cards) => cards.map((c) => [c.label, plain(c.value), c.note]))).toEqual([
			[
				['Stars', '100–200B', 'estimated'],
				['Diameter', '≥ 170,000 ly', undefined],
				['Type', 'SAB(rs)bc', undefined]
			]
		]);
		expect(rows.flat().map((card) => card.tooltip && plain(card.tooltip))).toEqual([
			'100–200 billion',
			'≥ 170,000 light-years',
			undefined
		]);
	});

	it('give a measured radius twice over, with no limit sign', () => {
		const entry = { facts: { disc_radius: { value: 26000, references: [] } } };
		const [[diameter]] = galaxyStats(null, entry);
		expect(plain(diameter.value)).toBe('170,000 ly');
	});

	it('write out a count that the compact form rounds, unless it is an estimate', () => {
		const stars = (estimate?: true) => {
			const entry = { facts: { star_count: { value: 123_456_789, estimate, references: [] } } };
			return plain(galaxyStats(null, entry)[0][0].tooltip!);
		};
		expect(stars()).toBe('123 million — 123,456,789');
		expect(stars(true)).toBe('123 million');
	});

	it('write out a count under a million, with no tooltip', () => {
		const entry = { facts: { star_count: { value: 450000, references: [] } } };
		const [[stars]] = galaxyStats(null, entry);
		expect([plain(stars.value), stars.tooltip]).toEqual(['450,000', undefined]);
	});

	it('keep each figure left to right beside a unit in Arabic letters', () => {
		const base = getLocale;
		overwriteGetLocale(() => 'ar');
		try {
			const cards = galaxyStats(row(), MILKY_WAY_ENTRY, true).flat();
			const [LRI, FSI, PDI] = [0x2066, 0x2068, 0x2069].map((code) => String.fromCharCode(code));
			// The word is outside the isolate of the figures, so it follows them in reading order.
			expect(cards[0].value).toBe(`${FSI}${LRI}100–\u2060200${PDI}\u00a0مليار${PDI}`);
			expect(cards[1].value).toContain(`${FSI}${LRI}170,000${PDI}`);
		} finally {
			overwriteGetLocale(base);
		}
	});

	it('are the type alone for a galaxy with no entry', () => {
		const rows = galaxyStats(row(), null, true);
		expect(rows.map((cards) => cards.map((c) => c.label))).toEqual([['Type']]);
	});

	it('are none for a galaxy with no row and no entry', () => {
		expect(galaxyStats(null, null)).toEqual([]);
	});
});

describe('the tiles of the galaxy of the Sun', () => {
	it('are the four pages of what it holds, two rows of two', () => {
		expect(HOME_GALAXY_TILES).toEqual([
			CAT_SOLAR_SYSTEM,
			CAT_STARS,
			CAT_STAR_SYSTEMS,
			CAT_PLANETARY_SYSTEMS
		]);
		expect(HOME_GALAXY_TILES.length % 2).toBe(0);
	});
});

describe('a magnitude', () => {
	it('reads to the hundredth, as a star does, with its error where the error reaches that digit', () => {
		expect(plain(magnitudeValue(0.1654, 0.0029))).toBe('0.17');
		expect(plain(magnitudeValue(3.44, 0.04))).toBe('3.44 ± 0.04');
		expect(plain(magnitudeValue(12.3, 0.15))).toBe('12.30 ± 0.15');
		expect(plain(magnitudeValue(31.048, 0.008))).toBe('31.05 ± 0.01');
		expect(plain(magnitudeValue(9.5, null))).toBe('9.50');
	});
});
