/** A family's row holds every version with a model, the comparison one of each. */
import { describe, expect, it } from 'vitest';
import { ROCKETS, ROCKET_MODELS, rocketBySlug, rocketsCompareHref, rocketsOf } from './rockets';

describe('rocket versions', () => {
	const versions = ROCKET_MODELS.filter((r) => r.of);

	it('lists each model once', () => {
		const slugs = ROCKET_MODELS.map((r) => r.slug);
		expect(new Set(slugs).size).toBe(slugs.length);
	});

	it.each(versions.map((r) => [r.slug, r] as const))(
		'%s opens the comparison on a rocket of its family',
		(slug, version) => {
			expect(rocketBySlug(slug)).toBeUndefined();
			expect(rocketBySlug(version.of!)?.group).toBe(version.group);
			expect(rocketsCompareHref(version)).toMatch(new RegExp(`&on=${version.of}$`));
		}
	);

	it('names a family row by version and the comparison by rocket', () => {
		const label = (r?: { label: () => string }) => r?.label();
		expect(label(rocketsOf('lv-atlas').find((r) => r.slug === 'atlas-v'))).toBe('Atlas V 401');
		expect(label(ROCKETS.find((r) => r.slug === 'atlas-v'))).toBe('Atlas V');
	});
});
