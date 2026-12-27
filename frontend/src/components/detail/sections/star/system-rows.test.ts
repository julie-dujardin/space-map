import { describe, expect, it } from 'vitest';
import {
	A,
	AB,
	B,
	ROOT,
	heldValues,
	member,
	pairOrbit,
	systemNodeOf,
	threeStars
} from '#lib/fetch/extrasolar/__fixtures__/system-node.ts';
import {
	SURFACE_STARS,
	pointSourceRecord,
	resolvedSystemRecord,
	valueColumns
} from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import { systemRows, type StarSystem } from '#lib/state/star-system.ts';
import {
	COMPANION,
	POINT,
	PULSAR,
	binaryPulsarPoint,
	binaryPulsarSystem,
	heldRecord
} from '#lib/fetch/extrasolar/__fixtures__/binary-pulsar.ts';
import type { ExtrasolarRecord, StarRadius, TableRow } from '#lib/fetch/extrasolar/lookup.ts';
import { tableRow } from '#lib/fetch/extrasolar/__fixtures__/record.ts';
import { BH1_HOLE, gaiaBh1Lookup } from '#lib/scene/black-hole/__fixtures__/gaia-bh1.ts';
import type { DiskRecord } from '#lib/scene/black-hole/disk.ts';
import { systemNode } from '#lib/fetch/extrasolar/systems.ts';
import { memberFigures, systemCitations, systemSections, systemStats } from './system-rows';
import type { StarRowEntry, StarSection } from './star-rows';
import type { Stat } from '../kit/StatCard.svelte';

/** The text without its bidi isolates and with plain spaces. */
const INVISIBLES = new RegExp('[\\u2060\\u2066-\\u2069]', 'g');
const NO_BREAK = new RegExp('\\u00a0', 'g');
const plain = (s: string) => s.replace(INVISIBLES, '').replace(NO_BREAK, ' ');

const UNCERTAIN =
	'Uncertain. This star has no reliable parallax, so the distance comes from another source.';
const SUSPECT = 'Uncertain. The astrometry of this star may be spurious.';

const section = (sections: StarSection[], key: string) => sections.find((s) => s.key === key);
const entry = (rows: StarRowEntry[] | undefined, label: string) =>
	rows?.find((r) => r.label === label);

/** The Point source row of a point that holds two stars: fits that assume one. */
const point = () =>
	pointSourceRecord(
		valueColumns({
			...SURFACE_STARS.twoStars,
			radius_flame: 0.68,
			mass_flame: 0.7,
			age_flame: 3.2,
			evolstage_flame: 300,
			azero_gspphot: 0.55,
			distance_gspphot: 75,
			host_teff: 4450
		})
	);
const pointNode = (values = {}) =>
	systemNodeOf(1, { point: true, primary: 1, distance: 75.3, ...values });

describe('the cards of a node', () => {
	it('count what it holds, with no one-star fits', () => {
		const [cards] = systemStats(point(), pointNode(), 1);
		expect(cards.map((c) => c.label)).toEqual(['Stars', 'Planets', 'Distance']);
		expect(cards[0].value).toBe('2');
		expect(cards[1].value).toBe('1');
	});

	it('leave out the planets of a system with none', () => {
		const [cards] = systemStats(point(), pointNode(), 0);
		expect(cards.map((c) => c.label)).toEqual(['Stars', 'Distance']);
	});

	it('take the distance of the System row with no Point source row', () => {
		const [cards] = systemStats(
			resolvedSystemRecord(ROOT, A),
			systemNodeOf(ROOT, { distance: 1.3459 }),
			0
		);
		expect(plain(cards[1].value)).toBe('4.39 ly');
	});
});

describe('the sections of a node', () => {
	it('keep what is true of the point and leave out the fits of one star', () => {
		const sections = systemSections(point(), pointNode(), null);
		expect(sections.map((s) => s.key)).toEqual(['position', 'brightness']);
		const position = section(sections, 'position')?.rows;
		expect(entry(position, 'Parallax')).toBeDefined();
		expect(entry(position, 'Distance from photometry')).toBeUndefined();
		const brightness = section(sections, 'brightness')?.rows;
		expect(brightness?.map((r) => [r.label, r.value])).toEqual([
			['Apparent magnitude (V)', '7.20'],
			['Absolute magnitude (V)', '5.69'],
			['Variability', 'Variable']
		]);
	});

	it('give the X-ray values of a ULX row once, before the place', () => {
		const ulx = tableRow('ulx', 12, [{ name: 'peak_flux_4xmm', type: 'float64', values: [1e-15] }]);
		const record = point();
		const sections = systemSections(
			{ ...record, rows: new Map([...record.rows, ['ulx', ulx]]) },
			pointNode(),
			null
		);
		expect(sections.map((s) => s.key)).toEqual(['ulx-flux', 'position', 'brightness']);
	});

	it('give no spectral type: that belongs to the members', () => {
		const sections = systemSections(point(), pointNode({ spectralType: 'F5IV-V+DQZ' }), null);
		expect(section(sections, 'classification')).toBeUndefined();
	});

	it('place a resolved node by its System row', () => {
		const node = systemNodeOf(ROOT, { ra: 219.87, dec: -60.83, distance: 1.3459 });
		const sections = systemSections(resolvedSystemRecord(ROOT, A), node, null);
		const rows = section(sections, 'position')!.rows;
		expect(rows.map((r) => r.label)).toEqual([
			'Right ascension',
			'Declination',
			'Epoch',
			'Distance'
		]);
		expect(entry(rows, 'Epoch')?.value).toBe('J2017.5');
		expect(entry(rows, 'Distance')?.note).toBeUndefined();
	});

	it('mark the distance of a root by what it rests on', () => {
		const record = resolvedSystemRecord(ROOT, A);
		const tooltips = (distanceMethod: string) => {
			const node = systemNodeOf(ROOT, { dec: -60.83, distance: 1.3459, distanceMethod });
			const [cards] = systemStats(record, node, 0);
			const rows = section(systemSections(record, node, null), 'position')!.rows;
			return [plain(cards[1].tooltip!), entry(rows, 'Distance')?.tooltip];
		};
		expect(tooltips('system-paper')).toEqual(['4.39 light-years', undefined]);
		expect(tooltips('system-parallax')).toEqual(['4.39 light-years', undefined]);
		expect(tooltips('system-catalogue')).toEqual(['4.39 light-years', undefined]);
		expect(tooltips('system-flagged')).toEqual([SUSPECT, SUSPECT]);
		expect(tooltips('system-estimate')).toEqual([UNCERTAIN, UNCERTAIN]);
	});

	it('name the surface model of the Cloud that places a root', () => {
		const record = resolvedSystemRecord(ROOT, A);
		const node = systemNodeOf(ROOT, { distance: 62_440, distanceMethod: 'surface' });
		const [cards] = systemStats(record, node, 0);
		expect(cards.map((c) => c.value).at(-1)).toBe('Low');
		const rows = section(systemSections(record, node, null), 'position')!.rows;
		expect(entry(rows, 'Distance')?.tooltip).toMatch(/Small Magellanic Cloud surface model/);
	});
});

describe('the orbit of a node', () => {
	const rows = (orbit: ReturnType<typeof pairOrbit>) =>
		section(systemSections(point(), pointNode({ orbit }), null), 'orbit')!.rows;

	it('shows each element, and names no source on it: the works are in the footer', () => {
		const out = rows(pairOrbit());
		expect(plain(entry(out, 'Orbital period')!.value)).toBe('41.0792 d');
		// The Julian day of the epoch is all a tooltip says here.
		const hinted = out.filter((r) => r.tooltip !== undefined).map((r) => r.label);
		expect(hinted).toEqual(['Time of periastron']);
		expect(out.map((r) => r.tooltip).join(' ')).not.toContain('Source');
	});

	it('says when the node can be either one', () => {
		const ascending = rows(pairOrbit());
		expect(entry(ascending, 'Longitude of either node')).toBeUndefined();
		const either = rows(pairOrbit({ nodeAscending: false }));
		expect(entry(either, 'Longitude of ascending node')).toBeUndefined();
		expect(entry(either, 'Longitude of either node')).toBeDefined();
	});

	it('gives the time of periastron in UTC, with its Julian day to under a second', () => {
		// JD 2455190.56935 is 1:39:52 TDB, 1:38:46 UTC.
		const time = entry(rows(pairOrbit()), 'Time of periastron');
		expect(plain(time!.value)).toMatch(/^Dec 25, 2009 1:39\sAM UTC$/);
		expect(plain(time!.tooltip!)).toBe('Julian day 2455190.56935');
	});

	it('gives a whole Julian day as a date', () => {
		const time = entry(rows(pairOrbit({ periastronTime: 2451545 })), 'Time of periastron');
		expect([plain(time!.value), plain(time!.tooltip!)]).toEqual([
			'Jan 1, 2000',
			'Julian day 2451545'
		]);
	});

	it('writes a long period in years', () => {
		expect(plain(entry(rows(pairOrbit({ period: 29187.1275 })), 'Orbital period')!.value)).toBe(
			'79.91 y'
		);
	});

	it('marks an assumed element and a computed one', () => {
		const out = rows(
			pairOrbit({ assumed: ['eccentricity', 'epoch'], computed: ['semi_major_axis'] })
		);
		expect(entry(out, 'Eccentricity')?.note).toBe('assumed');
		expect(entry(out, 'Time of periastron')?.note).toBe('assumed');
		expect(entry(out, 'Semi-major axis')?.note).toBe('computed');
		expect(entry(out, 'Inclination')?.note).toBeUndefined();
	});

	it('marks the axis assumed where it rests on an assumed pulsar mass', () => {
		const out = rows(pairOrbit({ assumed: ['node', 'masses'], computed: ['semi_major_axis'] }));
		expect(entry(out, 'Semi-major axis')?.note).toBe('assumed');
		expect(entry(out, 'Orbital period')?.note).toBeUndefined();
	});

	it('says so when the first member stays at the centre', () => {
		expect(entry(rows(pairOrbit()), 'Centre of orbit')).toBeUndefined();
		expect(entry(rows(pairOrbit({ centre: 'primary' })), 'Centre of orbit')?.value).toBe(
			'Primary star'
		);
	});

	it('gives the angle of an axis that comes from one', () => {
		const axis = entry(rows(pairOrbit({ semiMajorAxisArcsec: 17.57 })), 'Semi-major axis');
		expect(axis?.tooltip).toBe('17.6″');
	});
});

describe('a held star', () => {
	const held = systemNodeOf(A, {
		stars: 1,
		parent: AB,
		root: ROOT,
		distance: 1.3459,
		ra: 219.87,
		dec: -60.83,
		star: heldValues()
	});
	/** A held star whose Metadata row has `radius`. */
	const heldRecord = (radius: StarRadius | null): ExtrasolarRecord => {
		const base = resolvedSystemRecord(A, null);
		return { ...base, metadata: { ...base.metadata, class: 'star', radius } };
	};
	const record = heldRecord({ solar: 0.6489, source: 'literature' });
	const inPair = (orbit = pairOrbit()): StarSystem => {
		const base = threeStars();
		const pair = base.nodes.get(AB)!;
		return { ...base, nodes: new Map([...base.nodes, [AB, { ...pair, orbit }]]) };
	};

	it('shows its own values on its cards', () => {
		const [cards] = systemStats(record, held, 0);
		expect(cards.map((c) => c.label)).toEqual(['Diameter', 'Distance', 'Temperature']);
		expect(plain(cards[2].tooltip!)).toMatch(/of the Sun's temperature$/);
	});

	it("says that its distance is its star system's on its row", () => {
		const [cards] = systemStats(record, held, 0);
		expect(cards[1].note).toBeUndefined();
		const position = section(systemSections(record, held, null), 'position')?.rows;
		expect(entry(position, 'Distance')?.note).toBe('from its star system');
	});

	describe('at a distance with no method on its node', () => {
		const rooted = (distanceMethod: string): StarSystem => {
			const base = threeStars();
			const root = { ...base.root, distanceMethod };
			return { ...base, root, nodes: new Map([...base.nodes, [ROOT, root]]) };
		};
		const place = (system: StarSystem) =>
			entry(section(systemSections(record, held, system), 'position')?.rows, 'Distance')!;

		it("marks it by what its root's rests on, once its system loads", () => {
			const system = rooted('system-flagged');
			expect(systemStats(record, held, 0, system)[0][1].tooltip).toBe(SUSPECT);
			const { tooltip, note } = place(system);
			expect([tooltip, note]).toEqual([SUSPECT, 'from its star system']);
			expect(plain(systemStats(record, held, 0)[0][1].tooltip!)).toBe('4.39 light-years');
		});

		it("gives it an accuracy card at the distance of its root's galaxy", () => {
			const system = rooted('galaxy');
			const cards = systemStats(record, held, 0, system)[0];
			expect(cards.map((c) => c.value).at(-1)).toBe('Low');
			expect(plain(cards.find((c) => c.label === 'Distance')!.tooltip!)).toBe('4.39 light-years');
			expect(place(system).tooltip).toMatch(/host galaxy/);
		});
	});

	it('shows its Metadata radius, not the radius of its System row', () => {
		const archive = heldRecord({ solar: 2, source: 'nasa-exoplanet-archive' });
		const [cards] = systemStats(archive, held, 0);
		expect(cards[0].value).toBe('2.78M km');
		const surface = section(systemSections(archive, held, null), 'surface')?.rows;
		expect(plain(entry(surface, 'Diameter')!.tooltip!)).toBe('2× Sun');
	});

	it('gives a catalogue radius as the page of a star gives it, with its error', () => {
		const host = { ...held, star: heldValues({ hostRadiusError: 0.046 }) };
		const radius = { solar: 1.657, source: 'nasa-exoplanet-archive' } as const;
		const surface = section(systemSections(heldRecord(radius), host, null), 'surface')?.rows;
		expect(plain(entry(surface, 'Diameter')!.value)).toBe('2,306,000 ± 64,000 km');
	});

	it('falls back to mass and spectral type', () => {
		const star = heldValues({ teff: null });
		const [cards] = systemStats(heldRecord(null), { ...held, star }, 0);
		expect(cards.map((c) => c.label)).toEqual(['Mass', 'Distance', 'Spectral type']);
	});

	it("shows a held host's catalogue values", () => {
		const archive = 'nasa-exoplanet-archive';
		const star = heldValues({
			logg: 4.5,
			loggSource: archive,
			metallicity: 0.2,
			metallicitySource: archive,
			age: 4.5,
			ageSource: 'exoplanet-eu'
		});
		const sections = systemSections(record, { ...held, star }, null);
		expect(sections.map((s) => s.key)).toEqual([
			'classification',
			'atmosphere',
			'surface',
			'interior',
			'position'
		]);
		const age = entry(section(sections, 'classification')?.rows, 'Age')!;
		expect(plain(age.value)).toBe('4.5 billion years');
		expect(section(sections, 'atmosphere')!.rows).toHaveLength(1);
		const gravity = entry(section(sections, 'surface')?.rows, 'Gravity')!;
		expect(plain(gravity.value)).toBe('32 g');
		const tooltips = sections.flatMap((s) => s.rows.map((r) => r.tooltip ?? ''));
		expect(tooltips.join(' ')).not.toContain('Source');
	});

	it('gives each value, and what it comes to, with no source on it', () => {
		const sections = systemSections(record, held, null);
		expect(sections.map((s) => s.key)).toEqual([
			'classification',
			'surface',
			'interior',
			'position'
		]);
		const surface = section(sections, 'surface');
		expect(plain(entry(surface?.rows, 'Diameter')!.tooltip!)).toBe("65% of the Sun's");
		expect(surface?.temperature?.valueTooltip).toBeUndefined();
		const interior = section(sections, 'interior')?.rows;
		expect(plain(entry(interior, 'Mass')!.tooltip!)).toMatch(/of the Sun's$/);
		expect(entry(interior, 'density')).toBeDefined();
		expect(section(sections, 'classification')?.rows[0].tooltip).toBeUndefined();
	});

	it('says how a dark companion faint beside its star is drawn, and not one too bright for that', () => {
		const dark = { ...held, star: heldValues({ mass: 0.3, teff: null, dark: true }) };
		const withPartner = (
			mass: number,
			gMag: number | null = 5,
			distance: number | null = 1.3459
		): StarSystem => {
			const base = inPair();
			const pair = base.nodes.get(AB)!;
			const members = [member(A), member(B, { mass, gMag })];
			return {
				...base,
				nodes: new Map([...base.nodes, [AB, { ...pair, members, distance }]])
			};
		};
		const notes = (system: StarSystem) =>
			section(systemSections(record, dark, system), 'surface')?.notes;
		expect(notes(withPartner(1.1))?.map((n) => n.label)).toEqual(['Appearance']);
		expect(notes(withPartner(0.4))).toBeUndefined();
		// A partner with no light of its own outside a point leaves it dark.
		expect(notes(withPartner(1.1, null))).toBeUndefined();
		// Nor does a pair with no distance, which turns no magnitude into light.
		expect(notes(withPartner(1.1, 5, null))).toBeUndefined();
	});

	it('draws no remnant by its mass, and no lens body gives it light', () => {
		const dark = { ...held, star: heldValues({ mass: 0.3, teff: null, dark: true }) };
		const base = inPair();
		const pair = base.nodes.get(AB)!;
		const members = [member(A), member(B, { mass: 1.1, gMag: 5 })];
		const lit = {
			...base,
			nodes: new Map([...base.nodes, [AB, { ...pair, members, distance: 1.3459 }]])
		};
		const notes = (cls: string, system: StarSystem) => {
			const own = { ...record, metadata: { ...record.metadata, class: cls } };
			return section(systemSections(own, dark, system), 'surface')?.notes;
		};
		expect(notes('star', lit)).toBeDefined();
		for (const cls of ['white dwarf', 'neutron star', 'compact object']) {
			expect(notes(cls, lit)).toBeUndefined();
		}
		const partner = { id: B, parent: AB, point: false, stars: 1, label: null, class: 'pulsar' };
		const pulsar = { ...lit, root: { ...lit.root, tree: [partner] } };
		expect(notes('star', pulsar)).toBeUndefined();
	});

	it('names its pair and its orbit partner, with the orbit of the pair', () => {
		const rows = section(systemSections(record, held, inPair()), 'orbit')!.rows;
		expect(rows.map((r) => r.label)).toEqual([
			'Pair',
			'Orbit partner',
			'Orbital period',
			'Semi-major axis'
		]);
		expect(rows[0].entities).toEqual([
			{ name: 'Alpha Centauri AB', primary_type: 'x', primary_id: String(AB) }
		]);
		expect(rows[1].entities).toEqual([
			{ name: 'Toliman', primary_type: 'x', primary_id: String(B) }
		]);
	});

	it('names an orbit partner with no ID, unlinked', () => {
		const base = inPair();
		const pair = base.nodes.get(AB)!;
		const members = [member(A), member(null, { kind: 'entry', label: 'Gliese 1 B' })];
		const nodes = new Map([...base.nodes, [AB, { ...pair, members }]]);
		const rows = section(systemSections(record, held, { ...base, nodes }), 'orbit')!.rows;
		expect(rows[1].entities).toEqual([{ name: 'Gliese 1 B' }]);
	});

	it('has no pair in a node of three members with no orbit', () => {
		const base = inPair();
		const pair = base.nodes.get(AB)!;
		const members = [member(A), member(B), member(300)];
		const nodes = new Map([...base.nodes, [AB, { ...pair, members, orbit: null }]]);
		const rows = section(systemSections(record, held, { ...base, nodes }), 'orbit')!.rows;
		expect(rows.map((r) => r.label)).toEqual(['part of']);
	});

	it('names the pair of a point of three by its orbit, and its third star is part of it', () => {
		const base = inPair(pairOrbit({ second: 2 }));
		const pair = base.nodes.get(AB)!;
		const members = [member(A), member(300, { kind: 'held star' }), member(B)];
		const system = { ...base, nodes: new Map([...base.nodes, [AB, { ...pair, members }]]) };
		const rows = section(systemSections(record, held, system), 'orbit')!.rows;
		expect(rows.map((r) => r.label)).toEqual([
			'Pair',
			'Orbit partner',
			'Orbital period',
			'Semi-major axis'
		]);
		expect(rows[1].entities).toEqual([
			{ name: 'Toliman', primary_type: 'x', primary_id: String(B) }
		]);
		const third = { ...held, id: 300 };
		const thirdRows = section(systemSections(record, third, system), 'orbit')!.rows;
		expect(thirdRows.map((r) => r.label)).toEqual(['part of']);
	});

	it('has no pair rows before the system loads', () => {
		expect(section(systemSections(record, held, null), 'orbit')).toBeUndefined();
	});

	it('grades the class of a black hole by what it rests on', () => {
		const base = resolvedSystemRecord(A, null);
		const hole = { ...base, metadata: { ...base.metadata, class: 'black hole', radius: null } };
		const star = heldValues({ teff: null, spectralType: null, mass: 9.62 });
		const classRow = (classBasis: string) =>
			section(
				systemSections(hole, { ...held, star: { ...star, classBasis } }, null),
				'classification'
			)!.rows[0];
		expect(classRow('candidate')).toMatchObject({
			label: 'Class',
			value: 'Black hole',
			note: 'Candidate',
			dot: 'bg-amber-400'
		});
		expect(classRow('candidate').tooltip).toMatch(/^Classed from the Gaia orbit alone/);
		expect(classRow('confirmed')).toMatchObject({ note: 'Confirmed', dot: 'bg-emerald-400' });
	});

	it('grades the black hole of an X-ray binary by its X-ray evidence', () => {
		const base = resolvedSystemRecord(A, null);
		const hole = { ...base, metadata: { ...base.metadata, class: 'black hole', radius: null } };
		const star = heldValues({ teff: null, spectralType: null, mass: 21.2 });
		const tooltip = (classBasis: string) =>
			section(
				systemSections(
					hole,
					{ ...held, sources: ['fortin-hmxb'], star: { ...star, classBasis } },
					null
				),
				'classification'
			)!.rows[0].tooltip;
		expect(tooltip('candidate')).toMatch(/^Classed from its X-ray behaviour/);
		expect(tooltip('confirmed')).toMatch(/^Classed from a dynamical mass/);
	});

	it('shows no class row for a star', () => {
		const rows = section(systemSections(record, held, null), 'classification')!.rows;
		expect(entry(rows, 'Class')).toBeUndefined();
	});

	describe('the compact object of an X-ray binary', () => {
		const binary = tableRow(
			'x-ray-binary',
			8,
			valueColumns({ compact_mass_lower: 2.3, compact_mass_upper: 9.5 })
		);
		const withBinary = (): StarSystem => {
			const base = threeStars();
			const pair = { ...base.nodes.get(AB)!, xRayBinary: binary };
			return { ...base, nodes: new Map([...base.nodes, [AB, pair]]) };
		};
		const massRow = (star: ReturnType<typeof heldValues>, system: StarSystem | null) =>
			entry(
				section(systemSections(heldRecord(null), { ...held, star }, system), 'interior')?.rows,
				'Mass'
			);
		const middle = heldValues({ mass: 5.9, assumed: ['mass'] });
		/** The plain text without the word joiner that keeps a span on one line. */
		it('shows the range of a mass taken from its middle, and flags the mass', () => {
			const mass = massRow(middle, withBinary())!;
			expect(plain(mass.value)).toBe('1.17×10³¹ kg (0.46–1.89×10³¹ kg)');
			expect(plain(mass.tooltip!)).toBe('2.3–9.5× Sun');
			expect(mass.note).toBe('assumed');
		});

		it('shows no such mass on a row until the range is known, and flags its card', () => {
			expect(massRow(middle, null)).toBeUndefined();
			const [cards] = systemStats(heldRecord(null), { ...held, star: middle }, 0);
			expect(cards.find((c) => c.label === 'Mass')?.note).toBe('assumed');
		});

		it('shows a measured mass as it is', () => {
			const mass = massRow(heldValues({ mass: 5.9 }), withBinary())!;
			expect(plain(mass.value)).not.toMatch(/[±–]/);
			expect(mass.note).toBeUndefined();
		});
	});

	describe('the disk of a black hole', () => {
		const DISK: DiskRecord = {
			state: 'quiescent',
			innerKm: 2e4,
			outerKm: 1.2e6,
			inclination: 60,
			positionAngle: 70.3,
			nodeSource: 'orbit',
			absMag: 7,
			assumed: ['inner_radius'],
			references: [
				{
					source: 'literature',
					reference: 'casares2022',
					short: 'Casares et al. 2022',
					title: 'A title',
					url: 'https://example.org/casares'
				}
			]
		};
		const hole = async (disk: DiskRecord | null, node?: number | null) => {
			const found = await gaiaBh1Lookup(undefined, disk, node).lookup(BH1_HOLE);
			if (found.kind !== 'live') throw new Error('no hole');
			return found.record;
		};
		const note = async (disk: DiskRecord | null, node?: number | null) => {
			const star = heldValues({ teff: null, spectralType: null, mass: 9.62 });
			return section(systemSections(await hole(disk, node), { ...held, star }, null), 'disk');
		};

		it('says how its orientation on the sky is known', async () => {
			expect((await note(DISK))?.notes).toEqual([
				{
					label: 'Orientation',
					items: ['Its orientation on the sky is measured from the orbit of the binary.']
				}
			]);
			expect((await note({ ...DISK, nodeSource: 'jet' }))?.notes?.[0].items[0]).toMatch(
				/taken from the jet/
			);
			expect((await note({ ...DISK, nodeSource: 'other' }))?.notes?.[0].items[0]).toBe(
				'Its orientation on the sky is measured.'
			);
			const none = { ...DISK, nodeSource: null, assumed: ['position_angle' as const] };
			expect((await note(none, null))?.notes?.[0].items).toEqual([
				'Its orientation on the sky has not been measured; it is drawn with its long axis east–west.'
			]);
		});

		it('says when its inclination is assumed', async () => {
			const tilted = { ...DISK, assumed: ['inclination' as const] };
			expect((await note(tilted))?.notes?.[0].items[1]).toBe(
				'Its inclination has not been measured; it is drawn at 60°.'
			);
		});

		it('has no section for a hole with no disk', async () => {
			expect(await note(null)).toBeUndefined();
		});

		it('cites the papers of its orientation after those of the System rows', async () => {
			const star = heldValues({ references: [DISK.references[0]] });
			const orbit = pairOrbit({ references: [{ ...DISK.references[0], short: 'Orbit 2020' }] });
			const nodes = [{ ...held, star }, systemNodeOf(1, { orbit })];
			const cited = systemCitations(await hole(DISK), nodes);
			expect(cited.map(({ short }) => short)).toEqual([
				'Casares et al. 2022',
				'Orbit 2020',
				'Casares et al. 2022'
			]);
			expect(systemCitations(await hole(null), [])).toEqual([]);
		});
	});
});

describe('memberFigures', () => {
	const rows = systemRows(threeStars(), ROOT);

	it('counts the stars of a member node', () => {
		expect(memberFigures(rows[0])).toEqual({ what: '2 stars', where: '' });
	});

	it('gives what a star is and where it is', () => {
		const { what, where } = memberFigures({
			...rows[3],
			member: { ...rows[3].member, period: 282230501.25 }
		});
		expect(plain(what)).toBe('M5.5Ve · 0.12× Sun');
		expect(plain(where)).toBe('7,860″ · 773,000 y');
	});

	it('falls back to the values of a held star', () => {
		const held = heldValues({ spectralType: 'K', mass: 0.69 });
		expect(plain(memberFigures({ ...rows[1], held }).what)).toBe('K · 0.69× Sun');
	});

	it('names a class other than star', () => {
		const held = heldValues({ spectralType: null, mass: 9.62 });
		const hole = { ...rows[1], held, class: 'black hole' };
		expect(plain(memberFigures(hole).what)).toBe('Black hole · 9.62× Sun');
		expect(plain(memberFigures({ ...hole, class: 'star' }).what)).toBe('9.62× Sun');
	});

	it('gives what the class of a black hole rests on', () => {
		const graded = (classBasis: string) => {
			const held = heldValues({ spectralType: null, mass: 9.62, classBasis });
			return plain(memberFigures({ ...rows[1], held, class: 'black hole' }).what);
		};
		expect(graded('candidate')).toBe('Black hole, candidate · 9.62× Sun');
		expect(graded('confirmed')).toBe('Black hole, confirmed · 9.62× Sun');
	});
});

describe('a binary pulsar', () => {
	const system = binaryPulsarSystem();

	it('lists the pulsar and its white dwarf by their classes', () => {
		const rows = systemRows(system, POINT);
		expect(rows.map((r) => [r.name, plain(memberFigures(r).what)])).toEqual([
			['PSR J1012+5307', 'Pulsar'],
			['PSR J1012+5307 white dwarf', 'White dwarf · 0.11× Sun']
		]);
	});

	it("shows the timing and the binary orbit on the point's page", () => {
		const point = binaryPulsarPoint();
		const keys = systemSections(point, system.nodes.get(POINT)!, system).map((s) => s.key);
		expect(keys).toEqual(['timing', 'binary', 'position']);
	});

	it("leaves out of the point's timing orbit what its orbital elements show", () => {
		const point = { ...system.nodes.get(POINT)!, orbit: pairOrbit() };
		const sections = systemSections(binaryPulsarPoint(), point, system);
		expect(section(sections, 'orbit')!.rows.map((r) => r.label)).toContain('Eccentricity');
		const binary = section(sections, 'binary')!.rows.map((r) => r.label);
		expect(binary).toContain('Projected semi-major axis');
		expect(binary).not.toContain('Orbital period');
		expect(binary).not.toContain('Eccentricity');
	});

	it("shows its point's timing on the page of the held pulsar only", () => {
		const page = (id: typeof PULSAR | typeof COMPANION) =>
			systemSections(heldRecord(id), system.nodes.get(id)!, system);
		const timing = section(page(PULSAR), 'timing')?.rows.map((r) => r.label);
		expect(timing?.[0]).toBe('Rotation period');
		const orbit = section(page(PULSAR), 'orbit')!.rows.map((r) => r.label);
		expect(orbit).toContain('Projected semi-major axis');
		expect(new Set(orbit).size).toBe(orbit.length);
		expect(section(page(COMPANION), 'timing')).toBeUndefined();
	});

	it('gives a held neutron star the spin of its X-ray binary, and its donor none', () => {
		const binary = tableRow('x-ray-binary', 8, [
			{ name: 'spin_period', type: 'float64', values: [0.417032] }
		]);
		const point = { ...system.nodes.get(POINT)!, timing: null, xRayBinary: binary };
		const xRay = { ...system, nodes: new Map([...system.nodes, [POINT, point]]) };
		const timing = (record: ExtrasolarRecord, id: typeof PULSAR | typeof COMPANION) =>
			section(systemSections(record, xRay.nodes.get(id)!, xRay), 'timing')?.rows;
		const pulsar = heldRecord(PULSAR);
		const neutronStar = { ...pulsar, metadata: { ...pulsar.metadata, class: 'neutron star' } };
		expect(timing(neutronStar, PULSAR)?.map((r) => [r.label, plain(r.value)])).toEqual([
			['Rotation period', '417.032 ms']
		]);
		expect(timing(heldRecord(COMPANION), COMPANION)).toBeUndefined();
	});

	it('cites the paper of the spin where the spin of an X-ray binary shows', () => {
		const binary = tableRow('x-ray-binary', 8, [
			{ name: 'spin_period', type: 'float64', values: [0.4183891] },
			{ name: 'spin_period_reference', type: 'list', values: [1] },
			{ name: 'spin_period_reference.source', type: 'dict', values: ['xrb-papers'] },
			{ name: 'spin_period_reference.reference', type: 'dict', values: ['israel_2017'] },
			{ name: 'spin_period_reference.short', type: 'dict', values: ['Israel et al. 2017'] }
		]);
		const point = { ...system.nodes.get(POINT)!, timing: null, xRayBinary: binary };
		const pulsar = heldRecord(PULSAR);
		const neutronStar = { ...pulsar, metadata: { ...pulsar.metadata, class: 'neutron star' } };
		const cited = (record: ExtrasolarRecord, id: typeof PULSAR | typeof COMPANION) =>
			systemCitations(record, [{ ...system.nodes.get(id)!, orbit: null }, point]).map(
				(c) => c.short
			);
		expect(cited(neutronStar, PULSAR)).toEqual(['Israel et al. 2017']);
		expect(cited(heldRecord(COMPANION), COMPANION)).toEqual([]);
		const page = (rows: [string, TableRow][]) => {
			const record = binaryPulsarPoint();
			return systemCitations({ ...record, rows: new Map(rows) }, []).map((c) => c.short);
		};
		expect(page([['x-ray-binary', binary]])).toEqual(['Israel et al. 2017']);
		expect(
			page([
				['x-ray-binary', binary],
				['pulsar-timing', binary]
			])
		).toEqual([]);
	});

	describe('the neutron star of a held pulsar', () => {
		const cite = (field: string, short: string) => [
			{ name: `${field}_reference`, type: 'list' as const, values: [1] },
			{ name: `${field}_reference.source`, type: 'dict' as const, values: ['papers'] },
			{ name: `${field}_reference.short`, type: 'dict' as const, values: [short] }
		];
		/** The pulsar's page, its point's Pulsar timing row of `values`, its
		 *  System-row `mass` and the values that a rule fills there. */
		function page(
			values: Record<string, number>,
			mass: number | null = null,
			assumed: string[] = [],
			xRayBinary: TableRow | null = null
		) {
			const record = heldRecord(PULSAR, [], mass, assumed);
			const timing = tableRow('pulsar-timing', 7, [
				...valueColumns(values),
				...cite('mass', 'Freire')
			]);
			const point = { ...system.nodes.get(POINT)!, timing, xRayBinary };
			const node = systemNode(record)!;
			const nodes = new Map([...system.nodes, [POINT, point], [PULSAR, node]]);
			const sections = systemSections(record, node, { ...system, nodes });
			return {
				mass: entry(section(sections, 'neutron-star')?.rows, 'Mass')!,
				rows: section(sections, 'neutron-star')!.rows,
				cited: systemCitations(record, [node, point]).map((c) => c.short)
			};
		}

		it("reads its point's timing row, with its bounds and papers", () => {
			const { rows, mass, cited } = page({
				mass: 1.72,
				mass_lower: 1.56,
				mass_upper: 1.88,
				surface_temperature: 3e5
			});
			expect(rows.map((r) => [r.label, r.note ?? null])).toEqual([
				['Mass', null],
				['Surface temperature', null]
			]);
			expect(plain(mass.tooltip!)).toMatch(/[±–]/);
			expect(cited).toEqual(['Freire']);
		});

		it('takes the timing mass over a System-row mass that a rule fills', () => {
			const { mass, cited } = page({ mass: 1.72 }, 1.5, ['mass']);
			expect(plain(mass.value)).toMatch(/^3\.42/);
			expect(mass.note).toBeUndefined();
			expect(cited).toEqual(['Freire']);
		});

		it('shows a measured System-row mass with none of the timing bounds or papers', () => {
			const { mass, cited } = page({ mass: 1.72, mass_lower: 1.56, mass_upper: 1.88 }, 1.5);
			expect(plain(mass.value)).toMatch(/^2\.98/);
			expect(plain(mass.tooltip!)).not.toMatch(/[±–]/);
			expect(cited).toEqual([]);
		});

		it('shows the X-ray binary range of a System-row mass that a rule fills', () => {
			const binary = tableRow(
				'x-ray-binary',
				8,
				valueColumns({ compact_mass_lower: 1.1, compact_mass_upper: 2.5 })
			);
			const { mass } = page({ period: 1 }, 1.8, ['mass'], binary);
			expect(mass.note).toBe('assumed');
			expect(plain(mass.value)).toMatch(/–/);
			expect(plain(mass.tooltip!)).toMatch(/^1\.1\D+2\.5× Sun$/);
		});
	});

	it("places a held star at its point's distance", () => {
		const held = system.nodes.get(PULSAR)!;
		const [cards] = systemStats(heldRecord(PULSAR), held, 0, system);
		expect(cards.find((c) => c.label === 'Distance')).toBeDefined();
		const position = section(systemSections(heldRecord(PULSAR), held, system), 'position')?.rows;
		expect(plain(entry(position, 'Distance')!.value)).toBe('4,890 light-years');
		expect(entry(position, 'Distance')!.tooltip).toMatch(/YMW16/);
		expect(systemStats(heldRecord(COMPANION), held, 0, null)[0].map((c) => c.label)).not.toContain(
			'Distance'
		);
	});

	it('grades the place of a held star on an orbit of measured elements', () => {
		const point = { ...system.nodes.get(POINT)!, distanceMethod: null };
		const card = (assumed: string[], nodeAscending = true) => {
			const orbit = pairOrbit({ assumed, nodeAscending });
			const nodes = new Map([...system.nodes, [POINT, { ...point, orbit }]]);
			const [cards] = systemStats(heldRecord(PULSAR), nodes.get(PULSAR)!, 0, {
				...system,
				nodes
			});
			return cards.find((c) => c.label === 'Position accuracy');
		};
		expect(card([])?.value).toBe('High');
		expect(card([], false)?.value).toBe('Medium');
		expect([card(['node'])?.value, card(['node'])?.tooltip]).toEqual([
			'Medium',
			'The two bodies are placed on their orbit from its measured elements.' +
				' Assumed: the orientation on the sky.'
		]);
		expect(card(['epoch'])).toBeUndefined();
	});

	it('gives a distance from YMW16 an accuracy card, as a lone pulsar has', () => {
		const accuracy = (cards: Stat[]) => {
			expect(cards.map((c) => c.label)).toContain('Distance');
			expect(plain(cards.find((c) => c.label === 'Distance')!.tooltip!)).toMatch(/ light-years$/);
			const card = cards.at(-1)!;
			expect([card.label, card.value]).toEqual(['Position accuracy', 'Low']);
			expect(card.tooltip).toMatch(/YMW16/);
			return cards.map((c) => c.label);
		};
		const held = system.nodes.get(PULSAR)!;
		// A neutron star of class defaults has no mass or temperature card.
		expect(accuracy(systemStats(heldRecord(PULSAR), held, 0, system)[0])).toEqual([
			'Distance',
			'Position accuracy'
		]);
		const point = system.nodes.get(POINT)!;
		expect(accuracy(systemStats(binaryPulsarPoint(), point, 1, system)[0])).toEqual([
			'Stars',
			'Distance',
			'Position accuracy'
		]);
	});
});
