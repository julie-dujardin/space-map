import { describe, expect, it } from 'vitest';
import {
	VIRGO_COLUMNS,
	VIRGO_MEMBERS,
	virgoRecord
} from '#lib/fetch/extrasolar/__fixtures__/places.ts';
import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';
import { groupRow, isGalaxyGroup } from '#lib/fetch/extrasolar/groups.ts';
import { memberIds } from '#lib/fetch/extrasolar/lookup.ts';
import { recordName } from '#lib/format/star.ts';
import { galaxyCredits } from '#lib/credits/star-sources.ts';
import type { StarSection } from '../star/star-rows';
import { groupSections, groupStats } from './group-rows';

/** The text without its bidi isolates and word joiners, with plain spaces. */
const CONTROLS = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('\\u00a0', 'g');
const plain = (s: string) => s.replace(CONTROLS, '').replace(NO_BREAK, ' ');

const virgo = () => groupRow(virgoRecord());

function rowsOf(all: StarSection[], key: string): [string, string, string?][] {
	const section = all.find((s) => s.key === key);
	return (section?.rows ?? []).map((r) => [r.label, plain(r.value), r.note]);
}

describe('the sections of a cluster of galaxies', () => {
	it('show its distance, redshift and modulus', () => {
		expect(rowsOf(groupSections(virgo()), 'distance')).toEqual([
			['Distance', '53.8 ± 2.6 million light-years', undefined],
			['Method', 'Measured', undefined],
			['Redshift', '0.003600 ± 0.000090', 'in the frame of the cosmic microwave background'],
			['Distance modulus', '31.09 ± 0.05', undefined]
		]);
	});

	it("show its catalogue's member count, mass and dynamics, the mass with what it is the mass of", () => {
		expect(rowsOf(groupSections(virgo()), 'mass')).toEqual([
			['Members in the catalogue', '1,386', undefined],
			['Mass', '(630 ± 120) trillion times the Sun', 'virial'],
			['Velocity dispersion', '757 km/s', undefined],
			['R500 radius', '2.52 million light-years', undefined],
			['Richness', '88', undefined],
			['Richness class', '1', undefined]
		]);
	});

	it('leave out what the row does not give, and are none where it is barred', () => {
		const bare = groupRow(
			virgoRecord(VIRGO_COLUMNS.filter(({ name }) => !/^(mass|r500|richness)/.test(name)))
		);
		expect(rowsOf(groupSections(bare), 'mass').map(([label]) => label)).toEqual([
			'Members in the catalogue',
			'Velocity dispersion'
		]);
		expect(groupSections(null)).toEqual([]);
	});
});

describe('the cards of a cluster of galaxies', () => {
	it('are its distance, its members and its mass, the mass at two figures with no error or note', () => {
		const cards = groupStats(virgo()).flat();
		expect(cards.map((c) => [c.label, plain(c.value), c.note])).toEqual([
			['Distance', '53.8 Mly', undefined],
			['Members', '3', undefined],
			['Mass', '630T× Sun', undefined]
		]);
		expect(plain(cards[0].tooltip!)).toBe('53.8 million light-years');
		expect(plain(cards[2].tooltip!)).toBe('630 trillion times the Sun');
	});

	it('count the members that the row lists, and none where it lists none', () => {
		expect(virgo()?.held).toBe(VIRGO_MEMBERS.length);
		const empty = groupRow(
			virgoRecord(VIRGO_COLUMNS.filter(({ name }) => !name.startsWith('members')))
		);
		expect(empty?.memberCount?.value).toBe(1386);
		expect(
			groupStats(empty)
				.flat()
				.map((c) => c.label)
		).toEqual(['Distance', 'Mass']);
	});
});

describe('a cluster of galaxies record', () => {
	it('is a group, and lists its members in the order of its row', () => {
		expect(isGalaxyGroup(virgoRecord())).toBe(true);
		expect(memberIds(virgoRecord())).toEqual(VIRGO_MEMBERS);
	});

	it('goes by its class where it has no name, and a star with none by its ID', () => {
		const nameless = virgoRecord();
		nameless.metadata = { ...nameless.metadata, name: null };
		expect(recordName(nameless)).toBe('Galaxy cluster');
		expect(recordName(virgoRecord())).toBe('Virgo Cluster');
		const star = { ...nameless, home: 'point-source' };
		expect(recordName(star)).toBe(String(star.id));
	});
});

describe('the sources of a place', () => {
	const credit = (name: string, source: string): ExtrasolarCredit => ({
		name,
		kind: 'catalogue',
		organisation: 'Test',
		source
	});
	const credits = [
		credit('Tully 2015', 'https://cdsarc.cds.unistra.fr/viz-bin/cat/J/AJ/149/171'),
		credit('Cosmicflows-4', 'https://edd.ifa.hawaii.edu/'),
		credit('Abell', 'https://cdsarc.cds.unistra.fr/viz-bin/cat/VII/110A'),
		credit('MCXC-II', 'https://cdsarc.cds.unistra.fr/viz-bin/cat/J/A+A/688/A187'),
		credit('2M++', 'https://cosmicflows.iap.fr/download/'),
		credit('HECATE', 'https://hecate.ia.forth.gr/')
	];

	it('credit the catalogue that each source column names, once', () => {
		const labels = galaxyCredits(virgoRecord(undefined, credits), []).map((c) => c.label);
		expect(labels).toEqual(['Cosmicflows-4', 'Tully 2015', 'Abell', 'MCXC-II']);
	});

	it('credit the flow model of a redshift distance, then the papers', () => {
		const columns = [
			...VIRGO_COLUMNS.filter(({ name }) => name !== 'adopted_method'),
			{ name: 'adopted_method', type: 'dict' as const, values: ['redshift'] }
		];
		const paper = { short: 'Smith 2020', title: 'A paper', url: 'https://example.org/paper' };
		const labels = galaxyCredits(virgoRecord(columns, credits), [paper]).map((c) => c.label);
		expect(labels.slice(-2)).toEqual(['2M++', 'A paper']);
	});
});
