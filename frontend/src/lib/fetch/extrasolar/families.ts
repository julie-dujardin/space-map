/**
 * The families that a star's, a planet's, a galaxy's or a nebula's page links
 * to, from the family trees of `metadata.json`.
 */

import {
	GALAXY_FAMILY_SLUG_PREFIX,
	NEBULA_FAMILY_SLUG_PREFIX,
	PLANET_FAMILY_SLUG_PREFIX,
	STAR_FAMILY_SLUG_PREFIX,
	type GroupIndex
} from '#lib/fetch/groups/registry.ts';
import type { ExtrasolarFamily, ExtrasolarMetadata } from './files';
import type { MetadataRow } from './lookup';

/** Compact-object families share the star-family page prefix. */
export type FamilyType =
	| 'star_family'
	| 'compact_family'
	| 'planet_family'
	| 'galaxy_family'
	| 'nebula_family';

const SLUG_PREFIX: Record<FamilyType, string> = {
	star_family: STAR_FAMILY_SLUG_PREFIX,
	compact_family: STAR_FAMILY_SLUG_PREFIX,
	planet_family: PLANET_FAMILY_SLUG_PREFIX,
	galaxy_family: GALAXY_FAMILY_SLUG_PREFIX,
	nebula_family: NEBULA_FAMILY_SLUG_PREFIX
};

export interface FamilyLink {
	type: FamilyType;
	/** The family's page: `star-`, `planet-`, `galaxy-` or `nebula-<family>`. */
	slug: string;
	/** True when only an estimate puts the object in it. */
	estimated: boolean;
}

/** Fewer members first: the rarer family says more about the object. */
function rarestFirst(members: (slug: string) => number): (a: string, b: string) => number {
	return (a, b) => members(a) - members(b) || a.localeCompare(b);
}

/** The families whose bits the star, galaxy or nebula mask `mask` sets. */
export function familiesOf(mask: bigint, families: readonly ExtrasolarFamily[]): string[] {
	return families.filter((_, n) => (mask >> BigInt(n)) & 1n).map((family) => family.slug);
}

/**
 * The most specific of an object's families with a page. First come the
 * published families that contain no other published family. A published
 * family keeps its tile when only an estimate is more specific. Then come the
 * estimated families that contain none of the object's families. Within each,
 * the family with fewer members comes first. The lists hold every parent of
 * their families. A row kind has no page, so the family above it takes its
 * tile. Empty without the tree.
 */
export function familyLinks(
	type: FamilyType,
	published: readonly string[],
	estimated: readonly string[],
	families: readonly ExtrasolarFamily[]
): FamilyLink[] {
	if (families.some((family) => !family.parents)) return [];
	const bySlug = new Map(families.map((family) => [family.slug, family]));
	const paged = (slugs: readonly string[]) =>
		slugs.filter((slug) => bySlug.get(slug)?.page !== false);
	const sure = paged(published);
	const guessed = paged(estimated);
	const parentsOf = (slugs: readonly string[]) =>
		new Set(slugs.flatMap((slug) => bySlug.get(slug)?.parents ?? []));
	const members = (slug: string) => {
		const family = bySlug.get(slug);
		return family ? family.published + family.estimated : 0;
	};
	const pick = (slugs: readonly string[], contained: Set<string>, isEstimate: boolean) =>
		slugs
			.filter((slug) => !contained.has(slug))
			.sort(rarestFirst(members))
			.map((slug) => ({ type, slug: `${SLUG_PREFIX[type]}${slug}`, estimated: isEstimate }));
	return [
		...pick(sure, parentsOf(sure), false),
		...pick(guessed, parentsOf([...sure, ...guessed]), true)
	];
}

/**
 * The family tiles of a star, by the rule of `familyLinks`, from the masks of
 * both trees. The trees share no family, and both have `star-` pages. A tile
 * of the compact-object tree is a `compact_family`.
 */
export function starFamilyLinks(
	row: Pick<
		MetadataRow,
		'families' | 'familiesEstimated' | 'compactFamilies' | 'compactFamiliesEstimated'
	>,
	meta: Pick<ExtrasolarMetadata, 'families' | 'compact_families'> | null
): FamilyLink[] {
	const stars = meta?.families ?? [];
	const compact = meta?.compact_families ?? [];
	const compactPages = new Set(compact.map(({ slug }) => `${STAR_FAMILY_SLUG_PREFIX}${slug}`));
	return familyLinks(
		'star_family',
		[...familiesOf(row.families, stars), ...familiesOf(row.compactFamilies, compact)],
		[
			...familiesOf(row.familiesEstimated, stars),
			...familiesOf(row.compactFamiliesEstimated, compact)
		],
		[...stars, ...compact]
	).map((link) => (compactPages.has(link.slug) ? { ...link, type: 'compact_family' } : link));
}

/**
 * The family tiles of a Solar System planet, by the rule of `familyLinks`.
 * Its bundle names only its most specific families. The group index counts
 * their members, with the Solar System planets. A family with no page is left
 * out.
 */
export function solarPlanetFamilyLinks(
	families: readonly string[],
	index: GroupIndex
): FamilyLink[] {
	const slugs = families
		.map((family) => `${PLANET_FAMILY_SLUG_PREFIX}${family}`)
		.filter((slug) => index[slug]);
	return slugs
		.sort(rarestFirst((slug) => index[slug].n))
		.map((slug) => ({ type: 'planet_family', slug, estimated: false }));
}
