import { describe, expect, it } from 'vitest';
import {
	TUCANAE_COLUMNS,
	TUCANAE_MEMBERS,
	tucanaeRecord
} from '#lib/fetch/extrasolar/__fixtures__/places.ts';
import { clusterRow, clusterSize, isCluster } from '#lib/fetch/extrasolar/clusters.ts';
import { memberIds } from '#lib/fetch/extrasolar/lookup.ts';
import type { StarSection } from '../star/star-rows';
import { clusterSections, clusterStats } from './cluster-rows';

/** The text without its bidi isolates and word joiners, with plain spaces. */
const CONTROLS = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('\\u00a0', 'g');
const plain = (s: string) => s.replace(CONTROLS, '').replace(NO_BREAK, ' ');

const tucanae = () => clusterRow(tucanaeRecord());

function rowsOf(all: StarSection[], key: string): [string, string][] {
	const section = all.find((s) => s.key === key);
	return (section?.rows ?? []).map((r) => [r.label, plain(r.value)]);
}

/** The columns of 47 Tuc without these. */
const without = (...names: string[]) =>
	TUCANAE_COLUMNS.filter(({ name }) => !names.some((n) => name.startsWith(n)));

describe('the sections of a star cluster', () => {
	it.each(['disc', 'halo'])('names the host and its %s model', (method) => {
		const cluster = tucanae()!;
		const sections = clusterSections(
			{ ...cluster, adopted: { ...cluster.adopted!, method } },
			'M 31'
		);
		expect(rowsOf(sections, 'distance').map(([, value]) => value)).toContain(
			`Depth from the host galaxy’s ${method} model (M 31)`
		);
	});
	it('come in panel order', () => {
		expect(clusterSections(tucanae()).map((s) => [s.key, s.title])).toEqual([
			['classification', 'Classification'],
			['distance', 'Distance'],
			['structure', 'Structure'],
			['mass', 'Mass'],
			['motion', 'Motion'],
			['brightness', 'Brightness'],
			['position', 'Position']
		]);
	});

	it('show the Population row in light years, billions of years and solar masses', () => {
		const all = clusterSections(tucanae());
		expect(rowsOf(all, 'classification')).toEqual([
			['Age', '11.8 billion years'],
			['Metallicity [Fe/H]', '-0.720 ± 0.020 dex'],
			['Extinction (A_V)', '0.12']
		]);
		expect(rowsOf(all, 'distance')).toEqual([
			['Distance', '14,750 ± 100 light-years'],
			['Method', 'Parallax'],
			['Parallax', '0.2320 ± 0.0090 mas']
		]);
		expect(rowsOf(all, 'structure')).toEqual([
			['Core radius', '1.17 light-years'],
			['Half-light radius', '13.5 light-years'],
			['Tidal radius', '183 light-years']
		]);
		expect(rowsOf(all, 'mass')).toEqual([
			['Mass', '(895,000 ± 6,000)× Sun'],
			['Members', '46,123']
		]);
		expect(rowsOf(all, 'motion')).toEqual([
			['Proper motion in RA', '5.252 ± 0.021 mas/yr'],
			['Proper motion in Dec', '-2.551 ± 0.021 mas/yr'],
			['Radial velocity', '-17.45 ± 0.16 km/s']
		]);
	});

	it('leave out a section with no value, and are none where the row is barred', () => {
		const keys = clusterSections(clusterRow(tucanaeRecord(without('pm', 'radial', 'motion')))).map(
			(s) => s.key
		);
		expect(keys).not.toContain('motion');
		expect(clusterSections(null)).toEqual([]);
	});
});

describe('the age of a star cluster', () => {
	/** 47 Tuc with these age bounds in Myr in place of its age. */
	const bounded = (bounds: Record<string, number>) =>
		clusterRow(
			tucanaeRecord([
				...TUCANAE_COLUMNS.filter(({ name }) => name !== 'age'),
				...Object.entries(bounds).map(([name, value]) => ({
					name,
					type: 'float32' as const,
					values: [value]
				}))
			])
		);
	const ageOf = (cluster: ReturnType<typeof clusterRow>) => {
		const row = clusterSections(cluster)[0].rows.find((r) => r.label === 'Age');
		const card = clusterStats(cluster)
			.flat()
			.find((c) => c.label === 'Age');
		return {
			row: row && plain(row.value),
			card: card && plain(card.value),
			tooltip: card?.tooltip && plain(card.tooltip)
		};
	};

	it('prints a range as its ends, in words in the row and the tooltip of the card', () => {
		expect(ageOf(bounded({ age_lower: 1, age_upper: 10 }))).toEqual({
			row: '1–10 million years',
			card: '1–10 Ma',
			tooltip: '1–10 million years'
		});
	});

	it('prints a limit as a bound', () => {
		expect(ageOf(bounded({ age_upper: 2 }))).toMatchObject({
			row: '< 2 million years',
			card: '< 2 Ma'
		});
		expect(ageOf(bounded({ age_lower: 1000 }))).toMatchObject({
			row: '> 1 billion years',
			card: '> 1 Ga'
		});
	});

	it('prints a measured age at three figures, also with the bound columns of a newer export', () => {
		const cluster = clusterRow(
			tucanaeRecord([
				...TUCANAE_COLUMNS,
				{ name: 'age_lower', type: 'float32', values: [null] },
				{ name: 'age_upper', type: 'float32', values: [null] }
			])
		);
		expect(ageOf(cluster)).toEqual({
			row: '11.8 billion years',
			card: '11.8 Ga',
			tooltip: '11.8 billion years'
		});
	});
});

describe('the cards of a star cluster', () => {
	it('are its distance, its age and its mass', () => {
		const cards = clusterStats(tucanae()).flat();
		expect(cards.map((c) => [c.label, plain(c.value)])).toEqual([
			['Distance', '14,700 ly'],
			['Age', '11.8 Ga'],
			['Mass', '895,000× Sun']
		]);
	});

	it('count the members where the mass is unknown', () => {
		const cards = clusterStats(clusterRow(tucanaeRecord(without('mass')))).flat();
		expect(cards.at(-1)).toEqual({ label: 'Members', value: '46,123' });
	});
});

describe('a star cluster record', () => {
	it('is a cluster, and lists its members in the order of its row', () => {
		expect(isCluster(tucanaeRecord())).toBe(true);
		expect(memberIds(tucanaeRecord())).toEqual(TUCANAE_MEMBERS);
	});

	it('is framed by its half-member radius, else its half-light radius, else its diameter', () => {
		expect(clusterSize(tucanae()!)).toBeCloseTo(4.15, 5);
		const radiusless = clusterRow(
			tucanaeRecord([
				...without('radius', 'radii'),
				{ name: 'diameter', type: 'float32', values: [60] }
			])
		)!;
		// Half of a degree at 4,521 pc.
		expect(clusterSize(radiusless)).toBeCloseTo(4521 * Math.tan(Math.PI / 360), 1);
		expect(clusterSize(clusterRow(tucanaeRecord(without('radius', 'radii')))!)).toBeNull();
	});
});
