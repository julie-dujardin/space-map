import { describe, expect, it } from 'vitest';
import { CAT_GALAXIES, CAT_NEBULAE, type GroupType } from '#lib/fetch/groups/registry.ts';
import { categoryLabel, familyLabel, groupTypeLabel, groupTypeLabelPlural } from './group';

describe('the label of a group type', () => {
	it('names a galaxy family', () => {
		expect([groupTypeLabel('galaxy_family'), groupTypeLabelPlural('galaxy_family')]).toEqual([
			'Galaxy family',
			'Galaxy families'
		]);
	});

	it('names a nebula family', () => {
		expect([groupTypeLabel('nebula_family'), groupTypeLabelPlural('nebula_family')]).toEqual([
			'Nebula family',
			'Nebula families'
		]);
	});

	it('shows a type from a newer export as it is', () => {
		const type = 'cluster_family' as GroupType;
		expect([groupTypeLabel(type), groupTypeLabelPlural(type)]).toEqual([type, type]);
	});
});

describe('the label of a category', () => {
	it('names the Galaxies page, also as the parent of a top family', () => {
		expect(categoryLabel(CAT_GALAXIES)).toBe('Galaxies');
		expect(familyLabel(CAT_GALAXIES)).toBe('Galaxies');
	});

	it('names the Nebulae page, also as the parent of a top family', () => {
		expect(categoryLabel(CAT_NEBULAE)).toBe('Nebulae');
		expect(familyLabel(CAT_NEBULAE)).toBe('Nebulae');
	});
});
