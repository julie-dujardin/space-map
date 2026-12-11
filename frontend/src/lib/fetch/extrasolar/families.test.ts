import { describe, expect, it } from 'vitest';
import { familiesOf, familyLinks, solarPlanetFamilyLinks, starFamilyLinks } from './families';
import type { ExtrasolarFamily } from './files';

function family(slug: string, parents: string[], stars: number): ExtrasolarFamily {
	return { slug, wikidata: [], parents, published: stars, estimated: 0 };
}

const FAMILIES = [
	family('classification', [], 100),
	family('giant', ['classification'], 50),
	family('red-giant', ['giant'], 40),
	family('barium-star', ['classification'], 2),
	family('dwarf', ['classification'], 60),
	family('main-sequence', ['dwarf'], 55),
	family('g-type-main-sequence', ['main-sequence'], 20)
];

describe('familiesOf', () => {
	it('reads bit n as entry n', () => {
		expect(familiesOf(0b1010n, FAMILIES)).toEqual(['giant', 'barium-star']);
	});
});

describe('familyLinks', () => {
	it('keeps the families that contain none of the others', () => {
		const links = familyLinks(
			'star_family',
			['classification', 'dwarf', 'main-sequence', 'g-type-main-sequence'],
			[],
			FAMILIES
		);
		expect(links).toEqual([
			{ type: 'star_family', slug: 'star-g-type-main-sequence', estimated: false }
		]);
	});

	it('puts the published first, then the families with fewer stars', () => {
		const links = familyLinks(
			'star_family',
			['classification', 'giant', 'red-giant'],
			['barium-star', 'dwarf', 'main-sequence'],
			FAMILIES
		);
		expect(links.map((link) => link.slug)).toEqual([
			'star-red-giant',
			'star-barium-star',
			'star-main-sequence'
		]);
		expect(links.map((link) => link.estimated)).toEqual([false, true, true]);
	});

	it('keeps a published family that only an estimate refines', () => {
		const links = familyLinks(
			'star_family',
			['classification', 'dwarf', 'main-sequence'],
			['g-type-main-sequence'],
			FAMILIES
		);
		expect(links).toEqual([
			{ type: 'star_family', slug: 'star-main-sequence', estimated: false },
			{ type: 'star_family', slug: 'star-g-type-main-sequence', estimated: true }
		]);
	});

	it('links a planet to the planet- pages', () => {
		const links = familyLinks(
			'planet_family',
			['classification', 'giant'],
			['red-giant'],
			FAMILIES
		);
		expect(links).toEqual([
			{ type: 'planet_family', slug: 'planet-giant', estimated: false },
			{ type: 'planet_family', slug: 'planet-red-giant', estimated: true }
		]);
	});

	it('links a galaxy to the galaxy- pages, past a row kind to the family above it', () => {
		const galaxies = [
			family('active', [], 900),
			family('blazar', ['active'], 840),
			family('bl-lac', ['blazar'], 790),
			{ ...family('flat-spectrum-radio-quasar', ['blazar'], 50), page: false },
			family('spiral', [], 70000),
			family('barred-spiral', ['spiral'], 15000)
		];
		const links = familyLinks(
			'galaxy_family',
			['active', 'blazar', 'flat-spectrum-radio-quasar', 'spiral'],
			['barred-spiral'],
			galaxies
		);
		expect(links).toEqual([
			{ type: 'galaxy_family', slug: 'galaxy-blazar', estimated: false },
			{ type: 'galaxy_family', slug: 'galaxy-spiral', estimated: false },
			{ type: 'galaxy_family', slug: 'galaxy-barred-spiral', estimated: true }
		]);
	});

	it('links a nebula to its most specific nebula- page', () => {
		const tree = [
			family('planetary', [], 10),
			family('bipolar', ['planetary'], 3),
			family('supernova-remnant', [], 5)
		];
		const links = familyLinks('nebula_family', familiesOf(0b011n, tree), [], tree);
		expect(links).toEqual([{ type: 'nebula_family', slug: 'nebula-bipolar', estimated: false }]);
	});

	it('gives nothing without the tree', () => {
		const old = FAMILIES.map((entry) => ({ ...entry, parents: undefined }));
		expect(familyLinks('star_family', ['classification', 'giant'], [], old)).toEqual([]);
	});
});

describe('starFamilyLinks', () => {
	const COMPACT = [
		family('compact-object', [], 10),
		family('neutron-star', ['compact-object'], 8),
		family('pulsar', ['neutron-star'], 6),
		family('millisecond-pulsar', ['pulsar'], 2),
		family('white-dwarf', ['compact-object'], 2)
	];
	const meta = { families: FAMILIES, compact_families: COMPACT };
	const row = {
		families: 0n,
		familiesEstimated: 0n,
		compactFamilies: 0b1111n,
		compactFamiliesEstimated: 0n
	};

	it('reads the compact-object masks against their own list', () => {
		expect(starFamilyLinks(row, meta)).toEqual([
			{ type: 'compact_family', slug: 'star-millisecond-pulsar', estimated: false }
		]);
	});

	it('links both trees of a star that is in both', () => {
		const both = { ...row, families: 0b0011n, compactFamiliesEstimated: 0b10001n };
		expect(starFamilyLinks(both, meta).map((link) => link.slug)).toEqual([
			'star-millisecond-pulsar',
			'star-giant',
			'star-white-dwarf'
		]);
	});

	it('gives no compact family from an export without the list', () => {
		expect(starFamilyLinks(row, { families: FAMILIES })).toEqual([]);
	});
});

describe('solarPlanetFamilyLinks', () => {
	const index = {
		'planet-terrestrial-planet': { type: 'planet_family', applies_to: 'planet', n: 1098 },
		'planet-goldilocks-planet': { type: 'planet_family', applies_to: 'planet', n: 217 }
	} as const;

	it('puts the family with fewer planets first', () => {
		const links = solarPlanetFamilyLinks(['terrestrial-planet', 'goldilocks-planet'], index);
		expect(links).toEqual([
			{ type: 'planet_family', slug: 'planet-goldilocks-planet', estimated: false },
			{ type: 'planet_family', slug: 'planet-terrestrial-planet', estimated: false }
		]);
	});

	it('leaves out a family with no page', () => {
		expect(solarPlanetFamilyLinks(['ice-giant'], index)).toEqual([]);
	});
});
