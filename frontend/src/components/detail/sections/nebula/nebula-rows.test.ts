import { describe, expect, it } from 'vitest';
import type { NebulaRow } from '#lib/fetch/extrasolar/nebulae.ts';
import { getLocale, overwriteGetLocale } from '#lib/paraglide/runtime.js';
import type { ExtrasolarCredit } from '#lib/fetch/extrasolar/files.ts';
import {
	angularSize,
	methodLabel,
	morphologyLabel,
	nebulaCredits,
	nebulaSections,
	nebulaStats,
	physicalSize
} from './nebula-rows';

/** Strips the bidi isolates that wrap a figure. */
const plain = (s: string | null | undefined) =>
	s?.replace(/[\u2060⁦-⁩]/g, '').replace(/\u00a0/g, ' ') ?? null;

function row(over: Partial<NebulaRow> = {}): NebulaRow {
	return {
		ra: 83.633,
		dec: 22.0145,
		axes: {
			value: { major: 420, minor: 290, radius: false },
			source: 'green-2024',
			reference: null
		},
		areaDeg2: null,
		positionAngle: null,
		adopted: {
			value: { pc: 2000, errorPc: 500, method: 'parallax', lowAccuracy: false },
			source: 'ranasinghe-leahy-2022',
			reference: '1973PASP...85..579T'
		},
		own: {
			value: { pc: 2000, errorPc: 500, method: 'parallax', lowAccuracy: false },
			source: 'ranasinghe-leahy-2022',
			reference: '1973PASP...85..579T'
		},
		status: null,
		morphology: { value: 'filled', source: 'green-2024', reference: null },
		brightnessClass: null,
		opacityClass: null,
		peakExtinction: null,
		flux1Ghz: { value: { jy: 1040, lowerLimit: false }, source: 'green-2024', reference: null },
		localBubbleWall: null,
		centralStar: null,
		pulsar: 42,
		illuminatingStar: null,
		ionisingCluster: null,
		parts: [],
		families: 0n,
		shape: { file: 'crab', kind: 'measured', reference: 'Martin et al. 2021, MNRAS 502, 1864' },
		citations: [
			{
				source: 'ranasinghe-leahy-2022',
				reference: '1973PASP...85..579T',
				short: 'Trimble 1973',
				title: 'The distance to the Crab Nebula and NP 0532 (PASP 85, 579)',
				url: 'https://doi.org/10.1086/129507'
			}
		],
		...over
	};
}

describe('a nebula’s panel', () => {
	it('writes its size on the sky in the unit of its major axis', () => {
		expect(plain(angularSize(row()))).toBe('7′ × 4.83′');
		const small = row({
			axes: { value: { major: 30, minor: 30, radius: false }, source: null, reference: null }
		});
		expect(plain(angularSize(small))).toBe('30″');
	});

	it('writes its size in space at its adopted distance, the major axis alone on its card', () => {
		// 420″ at 2 kpc is 4.07 pc, 13.3 ly.
		expect(plain(physicalSize(row())!.value)).toBe('13.3 × 9.17 light-years');
		expect(physicalSize(row({ adopted: null }))).toBeNull();
		const [[, size]] = nebulaStats(row());
		expect(plain(size.value)).toBe('13.3 ly');
	});

	it('marks a distance of low accuracy on its card, as for a star', () => {
		const [[, , distance]] = nebulaStats(
			row({
				adopted: {
					value: { pc: 2000, errorPc: null, method: 'kinematic', lowAccuracy: true },
					source: 'ranasinghe-leahy-2022',
					reference: null
				}
			})
		);
		expect(distance.tooltip).toMatch(/^Uncertain\./);
		const [[, , sure]] = nebulaStats(row());
		expect(plain(sure.tooltip!)).toBe('6,520 light-years');
	});

	it('names each of the export’s methods in the reader’s language', () => {
		expect(methodLabel('disc', 'M 33')).toContain('M 33');
		expect(methodLabel('star')).toBe('Parallax of its star');
		expect(methodLabel('proper-motion')).toBe('Proper motion');
		expect(methodLabel('spiral-arm')).toBe('Position in a spiral arm');
		const base = getLocale;
		overwriteGetLocale(() => 'ja');
		try {
			expect(methodLabel('expansion')).toBe('膨張視差');
			expect(methodLabel('galactic-centre')).toBe('銀河系中心の距離');
		} finally {
			overwriteGetLocale(base);
		}
	});

	it('names each catalogue’s morphology in words, Green’s uncertain ones marked', () => {
		expect(morphologyLabel('B')).toBe('Bipolar');
		expect(morphologyLabel('S')).toBe('Quasi-stellar');
		expect(morphologyLabel('filled')).toBe('Filled-centre');
		expect(morphologyLabel('composite?')).toBe('Composite (uncertain)');
		expect(morphologyLabel('circular')).toBe('Circular');
		expect(plain(morphologyLabel('Z?'))).toBe('Z?');
		const classification = nebulaSections(row(), null, new Map(), null).find(
			(s) => s.key === 'classification'
		)!;
		expect(classification.rows.map((r) => r.value)).toContain('Filled-centre');
	});

	it('keeps the source’s words for a method it does not know', () => {
		expect(plain(methodLabel('Proper motion + v _shock'))).toBe('Proper motion + v _shock');
		expect(methodLabel(null)).toBeNull();
	});

	it('writes its own distance with its method, in the locale’s brackets', () => {
		const own = (locale: 'en' | 'zh') => {
			const base = getLocale;
			overwriteGetLocale(() => locale);
			try {
				const sections = nebulaSections(
					row({
						adopted: {
							value: { pc: 1500, errorPc: null, method: 'star', lowAccuracy: false },
							source: 'gaia-dr4',
							reference: null
						}
					}),
					null,
					new Map(),
					null
				);
				const rows = sections.find((s) => s.key === 'position')!.rows;
				return plain(rows.at(-1)!.value);
			} finally {
				overwriteGetLocale(base);
			}
		};
		expect(own('en')).toBe('6,500 ± 1,600 light-years (Parallax)');
		expect(own('zh')).toMatch(/（视差）$/);
	});

	it('links its pulsar, its whole and its parts by their names', () => {
		const names = new Map([
			[42, 'PSR B0531+21'],
			[7, 'Veil Nebula']
		]);
		const sections = nebulaSections(row({ parts: [8, 9] }), 7, names, null);
		const links = sections.find((s) => s.key === 'links')!;
		expect(links.rows.map((r) => r.entities?.map((e) => e.name))).toEqual([
			['PSR B0531+21'],
			['Veil Nebula'],
			['8', '9']
		]);
		expect(links.rows[0].entities![0]).toMatchObject({ primary_type: 'x', primary_id: '42' });
	});

	/** The export's lines: no [O III], so no shape draws it. */
	const LINES = Object.fromEntries(
		['halpha', 'nii_6548', 'nii_6584', 'sii_6716', 'sii_6731', 'hbeta'].map((line) => [
			line,
			{ display_per_cgs: 1, rgb: [1, 0, 0] as [number, number, number], k: 1 }
		])
	);

	it('tells what its 3D shape rests on and what it lacks', () => {
		const header = {
			kind: 'measured',
			source: 'Martin et al. 2021',
			brightness: 'measured flux of each voxel',
			assumes: ['homologous expansion'],
			lacks: ['[O III] and H-beta', 'the synchrotron glow'],
			bands: [
				{ id: 'halpha', lines: ['halpha'], total: { flux_cgs: 1, observed: false, citation: '' } },
				{
					id: 'nii',
					lines: ['nii_6548', 'nii_6584'],
					total: { flux_cgs: 2, observed: false, citation: '' }
				},
				{ id: 'sii', lines: ['sii_6716', 'sii_6731'], total: null },
				{ id: 'oiii', lines: ['oiii_5007'], total: { flux_cgs: 1, observed: false, citation: '' } }
			],
			role: 'coarse' as const,
			regions: [],
			referenceDistancePc: 2000,
			depthScalesWithDistance: false,
			centreIcrsDeg: null,
			gaussians: 4000
		};
		const info = { header, lines: LINES };
		const shape = nebulaSections(row(), null, new Map(), info).find((s) => s.key === 'shape')!;
		// A band with no total, or a line the export cannot light, draws nothing.
		expect(shape.rows.map((r) => [r.label, plain(r.value)])).toEqual([
			['Built from', 'Measured structure'],
			['Lines', 'Hα, [N II]'],
			['Lines it lacks', '[S II], [O III], Hβ']
		]);
		// Each symbol is isolated, so brackets keep their order in a right-to-left list.
		expect(shape.rows[1].value).toBe('\u2066Hα\u2069, \u2066[N II]\u2069');
		expect(shape.notes).toEqual([
			{ label: 'Brightness', items: ['measured flux of each voxel'] },
			{ label: 'Assumes', items: ['homologous expansion'] },
			{ label: 'Lacks', items: ['[O III] and H-beta', 'the synchrotron glow'] }
		]);
		expect(
			nebulaSections(row({ shape: null }), null, new Map(), null).some((s) => s.key === 'shape')
		).toBe(false);
	});

	const credits: ExtrasolarCredit[] = [
		{
			key: 'green-2024',
			name: 'Green 2024',
			kind: 'catalogue',
			organisation: 'Green 2025',
			source: 'https://green'
		},
		{
			key: 'ranasinghe-leahy-2022',
			name: 'R&L',
			kind: 'catalogue',
			organisation: 'Ranasinghe & Leahy 2022',
			source: 'https://rl'
		},
		{
			key: 'hash',
			name: 'HASH',
			kind: 'catalogue',
			organisation: 'Parker et al. 2016',
			source: 'https://hash'
		},
		{
			name: '3D shape of Crab Nebula (measured)',
			kind: 'catalogue',
			organisation: 'Martin et al. 2021',
			source: 'https://github.com/thomasorb/M1_paper',
			citation: 'Martin et al. 2021, MNRAS 502, 1864',
			license: 'GPL-3.0'
		},
		{
			name: 'Gaia DR4',
			kind: 'catalogue',
			organisation: 'ESA',
			source: 'https://www.cosmos.esa.int/web/gaia/dr4'
		}
	];

	it('tells an H-alpha that follows the H-beta geometry, and credits its total', () => {
		const total = (source?: string) => ({ flux_cgs: 1, observed: false, citation: '', source });
		const header = {
			kind: 'rebuilt-from-paper',
			source: 'Guerrero et al. 2004',
			brightness: null,
			assumes: ["H-alpha follows the H-beta geometry; its total is Frew et al. 2016's"],
			lacks: [],
			bands: [
				{ id: 'hbeta', lines: ['hbeta'], total: total() },
				{ id: 'halpha', lines: ['halpha'], total: total('frew-2016'), follows: 'hbeta' }
			],
			role: 'whole' as const,
			regions: [],
			referenceDistancePc: 800,
			depthScalesWithDistance: true,
			centreIcrsDeg: null,
			gaussians: 2000
		};
		const shape = nebulaSections(row(), null, new Map(), { header, lines: LINES }).find(
			(s) => s.key === 'shape'
		)!;
		expect(plain(shape.rows[1].value)).toBe('Hα (scaled from Hβ), Hβ');
		const frew: ExtrasolarCredit = {
			key: 'frew-2016',
			name: 'Frew',
			kind: 'catalogue',
			organisation: 'Frew et al. 2016',
			source: 'f'
		};
		const labels = nebulaCredits(row(), [...credits, frew], { header, lines: LINES }).map(
			(c) => c.label
		);
		expect(labels).toContain('Frew');
		expect(nebulaCredits(row(), [...credits, frew], null).map((c) => c.label)).not.toContain(
			'Frew'
		);
	});

	it('credits the papers behind its drawn light, each once, and those of its extinction', () => {
		const work = (short: string, url: string | null) => ({ short, citation: `${short}, J`, url });
		const davidson = work('Davidson 1987', 'https://ads/d');
		const macalpine = work('MacAlpine & Uomoto 1991', 'https://doi/m');
		const total = (works: ReturnType<typeof work>[]) => ({
			flux_cgs: 1,
			observed: true,
			citation: '',
			works
		});
		const header = {
			kind: 'measured',
			source: 'Martin et al. 2021',
			brightness: null,
			assumes: [],
			lacks: [],
			bands: [
				{ id: 'halpha', lines: ['halpha'], total: total([davidson, macalpine]) },
				{ id: 'nii', lines: ['nii_6548', 'nii_6584'], total: total([davidson]) },
				// Not drawn: no line of the export's table.
				{ id: 'oiii', lines: ['oiii_5007'], total: total([work('Kaler 1978', null)]) }
			],
			extinction: {
				citation: '',
				works: [work('Davidson & Fesen 1985', 'https://doi/f'), davidson]
			},
			role: 'whole' as const,
			regions: [],
			referenceDistancePc: 2000,
			depthScalesWithDistance: true,
			centreIcrsDeg: null,
			gaussians: 4000
		};
		const light = nebulaCredits(row(), credits, { header, lines: LINES }).slice(4);
		expect(light.map((c) => [c.label, c.url, plain(c.note ?? null)])).toEqual([
			['Davidson 1987, J', 'https://ads/d', 'Total flux of Hα, [N II]'],
			['MacAlpine & Uomoto 1991, J', 'https://doi/m', 'Total flux of Hα'],
			['Davidson & Fesen 1985, J', 'https://doi/f', 'Extinction of its light']
		]);
	});

	it('credits the catalogue of each value, then the papers they cite by their titles', () => {
		const cited = nebulaCredits(row(), credits, null);
		expect(cited.map((c) => c.label)).toEqual([
			'Green 2024',
			'R&L',
			'3D shape of Crab Nebula (measured)',
			'The distance to the Crab Nebula and NP 0532 (PASP 85, 579)'
		]);
		expect(cited[2]).toMatchObject({
			url: 'https://github.com/thomasorb/M1_paper',
			note: 'Martin et al. 2021 · GPL-3.0'
		});
		expect(cited[3]).toMatchObject({
			url: 'https://doi.org/10.1086/129507',
			note: 'Trimble 1973 · Distance'
		});
	});

	it('names no paper by its bibcode alone, and keeps a catalogue’s own words', () => {
		const unknown = row({
			citations: [],
			morphology: { value: 'S', source: 'green-2024', reference: 'Anderson & Bania (2009a)' }
		});
		const labels = nebulaCredits(unknown, credits, null).map((c) => c.label);
		expect(labels).not.toContain('1973PASP...85..579T');
		expect(labels).toContain('Anderson & Bania (2009a)');
	});

	it('credits what gave the distance it shows, and its own distance on a row of its own', () => {
		const starred = row({
			adopted: {
				value: { pc: 1500, errorPc: 20, method: 'star', lowAccuracy: false },
				source: 'gaia-dr4',
				reference: null
			}
		});
		const cited = nebulaCredits(starred, credits, null);
		expect(cited.map((c) => c.label)).toEqual([
			'Green 2024',
			'R&L',
			'Gaia DR4',
			'3D shape of Crab Nebula (measured)',
			'The distance to the Crab Nebula and NP 0532 (PASP 85, 579)'
		]);
		expect(cited[4].note).toBe('Trimble 1973 · Own distance');
		const position = nebulaSections(starred, null, new Map(), null).find(
			(s) => s.key === 'position'
		)!;
		expect(position.rows.map((r) => r.label)).toContain('Own distance');
		const own = nebulaSections(row(), null, new Map(), null).find((s) => s.key === 'position')!;
		expect(own.rows.map((r) => r.label)).not.toContain('Own distance');
	});
});
