<script lang="ts">
	import { getContext, untrack } from 'svelte';
	import FragmentOf from '../../sections/FragmentOf.svelte';
	import FeatureGroupLinks from '../../sections/crossref/FeatureGroupLinks.svelte';
	import PlanetGroupLinks from '../../sections/crossref/PlanetGroupLinks.svelte';
	import DwarfPlanetGroupLinks from '../../sections/crossref/DwarfPlanetGroupLinks.svelte';
	import MoonGroupLinks from '../../sections/crossref/MoonGroupLinks.svelte';
	import BodyCategoryTile from '../../sections/crossref/BodyCategoryTile.svelte';
	import SmallBodyGroupLinks from '../../sections/crossref/SmallBodyGroupLinks.svelte';
	import SystemGroupLinks from '../../sections/crossref/SystemGroupLinks.svelte';
	import { STRIP_CAPACITY } from '../../members/MemberStrip.svelte';
	import SatCrossRefs from '../../sections/SatCrossRefs.svelte';
	import FamilyTile from '../../sections/crossref/FamilyTile.svelte';
	import { fetchExtrasolarMetadata, type ExtrasolarMetadata } from '#lib/fetch/extrasolar/files.ts';
	import {
		familiesOf,
		familyLinks,
		starFamilyLinks,
		type FamilyLink
	} from '#lib/fetch/extrasolar/families.ts';
	import { isGalaxy } from '#lib/fetch/extrasolar/galaxies.ts';
	import type { ExtrasolarRecord } from '#lib/fetch/extrasolar/lookup.ts';
	import { isNebula, nebulaRow } from '#lib/fetch/extrasolar/nebulae.ts';
	import type { Planet } from '#lib/fetch/extrasolar/planets.ts';
	import { isStarSystem } from '#lib/fetch/extrasolar/systems.ts';
	import { CAT_SOLAR_SYSTEM, STAR_FAMILY_SLUG_PREFIX } from '#lib/fetch/groups/registry.ts';
	import { ObjectType, type OrbitalElements, type PositionedBody } from '#lib/types/objects.ts';
	import { moonHost } from '#lib/state/breadcrumb.ts';
	import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
	import type { ObjectDetailData } from '#lib/fetch/objects/object-data.ts';
	import type { MembersState } from '../../state/members-state.svelte';
	import type { PlanetarySystemState } from '../../charts/planetary-system.svelte';
	import type { Focusable } from '#lib/state/focusable.ts';

	type FocusedFeature = Extract<Focusable, { kind: 'feature' }>['feature'];

	interface Props {
		body: PositionedBody | null;
		feature: FocusedFeature | null;
		featureType: { slug: string; label: string } | null;
		data: ObjectDetailData | null;
		members: MembersState;
		orbitElements: OrbitalElements | undefined;
		planetarySystem: PlanetarySystemState;
		/** The records of an extrasolar star. */
		star: ExtrasolarRecord | null;
		/** The record of an extrasolar planet. */
		planet: Planet | null;
		/** The system categories of `star`: star, planetary, or both. */
		systemCategories: string[];
		/** The category pages of what a galaxy holds, for a galaxy's page. */
		galaxyTiles?: string[];
	}

	let {
		body,
		feature,
		featureType,
		data,
		members,
		orbitElements,
		planetarySystem,
		star,
		planet,
		systemCategories,
		galaxyTiles = []
	}: Props = $props();

	const ctx = getContext<ContextManager>('ctx');

	let fragmentOf = $derived(members.fragmentOf);
	// Small body → its SBDB orbit-class group. Suppressed on fragments: they
	// point to their parent comet instead
	let orbitClass = $derived(fragmentOf ? undefined : data?.global?.sbdb?.class);
	// NEO/PHA crossref tile alongside the orbit-class one (rendered only under the
	// `orbitClass` branch, so no group/fragment guard needed). PHA is the NEO
	// subset, so prefer it when both apply — a single flag tile, never two.
	let smallBodyFlag = $derived(
		data?.global?.sbdb?.pha
			? ('pha' as const)
			: data?.global?.sbdb?.neo
				? ('neo' as const)
				: undefined
	);
	let isPlanetBody = $derived(body?.data.objectType === ObjectType.PLANET);
	let isDwarfPlanetBody = $derived(body?.data.objectType === ObjectType.DWARF_PLANET);
	let isMoonBody = $derived(body?.data.objectType === ObjectType.MOON);
	// A moon's host (the planet, past the barycenter) for its tile.
	let moonParent = $derived(
		isMoonBody && body ? moonHost(ctx, body.data.parentId, data) : undefined
	);
	let isStarBody = $derived(body?.data.objectType === ObjectType.STAR);
	// A planetary barycenter stands for its whole system, so it cross-refs the
	// primary and the moon list rather than the barycenter's own (empty) pages.
	let system = $derived(planetarySystem.isSystemPage ? planetarySystem.system : null);

	// The most specific families of a star, a planet, a galaxy or a nebula. Two
	// tiles at most, as three in a row look uneven. A system's category or the
	// Sun's Solar System tile takes one of them.
	let sunLinks = $derived(
		(isStarBody ? (data?.global?.star_families ?? []) : []).slice(0, 1).map(
			(family): FamilyLink => ({
				type: 'star_family',
				slug: `${STAR_FAMILY_SLUG_PREFIX}${family}`,
				estimated: false
			})
		)
	);
	let familyTiles = $state.raw<FamilyLink[]>([]);
	$effect(() => {
		const nebula = star && isNebula(star) ? nebulaRow(star) : null;
		// A node is in no star family, but it can be in a compact family.
		const row =
			star && isStarSystem(star)
				? { ...star.metadata, families: 0n, familiesEstimated: 0n }
				: star?.metadata;
		const galaxy = star !== null && isGalaxy(star);
		const record = planet;
		familyTiles = [];
		const linksOf = nebula
			? (meta: ExtrasolarMetadata | null) => {
					const families = meta?.nebula_families ?? [];
					return familyLinks('nebula_family', familiesOf(nebula.families, families), [], families);
				}
			: row
				? galaxy
					? (meta: ExtrasolarMetadata | null) => {
							const families = meta?.galaxy_families ?? [];
							return familyLinks(
								'galaxy_family',
								familiesOf(row.galaxyFamilies, families),
								familiesOf(row.galaxyFamiliesEstimated, families),
								families
							);
						}
					: (meta: ExtrasolarMetadata | null) => starFamilyLinks(row, meta)
				: record
					? (meta: ExtrasolarMetadata | null) =>
							familyLinks(
								'planet_family',
								record.families,
								record.families_estimated,
								meta?.planets?.families ?? []
							)
					: null;
		if (!linksOf) return;
		let current = true;
		untrack(fetchExtrasolarMetadata).then(
			(meta) => {
				if (current) familyTiles = linksOf(meta).slice(0, 2);
			},
			(e: unknown) => console.warn('[families] no export metadata:', e)
		);
		return () => {
			current = false;
		};
	});
</script>

{#if fragmentOf}
	<FragmentOf {fragmentOf} />
{/if}
{#if feature && body}
	<FeatureGroupLinks typeSlug={featureType?.slug} typeLabel={featureType?.label} />
{:else if isPlanetBody}
	<PlanetGroupLinks
		families={data?.global?.planet_families}
		systemId={planetarySystem.systemId ?? undefined}
		system={planetarySystem.system ?? undefined}
		systemName={planetarySystem.systemName}
	/>
{:else if isDwarfPlanetBody}
	<DwarfPlanetGroupLinks
		{orbitClass}
		systemId={planetarySystem.systemId ?? undefined}
		system={planetarySystem.system ?? undefined}
		systemName={planetarySystem.systemName}
	/>
{:else if isMoonBody}
	<MoonGroupLinks
		parentId={moonParent?.id}
		parentName={moonParent?.name}
		systemId={planetarySystem.systemId ?? undefined}
		system={planetarySystem.system ?? undefined}
		systemName={planetarySystem.systemName}
	/>
{:else if system}
	<SystemGroupLinks
		primaryId={system.planet.data.id}
		primaryName={system.planetName}
		hasMoons={system.moonCount > STRIP_CAPACITY}
		moonDiscs={system.moonDiscs}
		hasRings={system.hasRingCatalog}
	/>
{:else if isStarBody}
	<div class="grid grid-cols-2 gap-2">
		<BodyCategoryTile slug={CAT_SOLAR_SYSTEM} class={sunLinks.length ? '' : 'col-span-2'} />
		{#each sunLinks as link (link.slug)}
			<FamilyTile {link} />
		{/each}
	</div>
{:else if galaxyTiles.length}
	{@const wide = (galaxyTiles.length + familyTiles.length) % 2 === 1}
	<div class="grid grid-cols-2 gap-2">
		{#each galaxyTiles as slug (slug)}
			<BodyCategoryTile {slug} />
		{/each}
		{#each familyTiles as link, i (link.slug)}
			<FamilyTile {link} class={wide && i === familyTiles.length - 1 ? 'col-span-2' : ''} />
		{/each}
	</div>
{:else if systemCategories.length || familyTiles.length}
	{@const families = familyTiles.slice(0, 2 - systemCategories.length)}
	{@const wide = systemCategories.length + families.length === 1 ? 'col-span-2' : ''}
	<div class="grid grid-cols-2 gap-2">
		{#each systemCategories as slug (slug)}
			<BodyCategoryTile {slug} class={wide} />
		{/each}
		{#each families as link (link.slug)}
			<FamilyTile {link} class={wide} />
		{/each}
	</div>
{:else if orbitClass}
	<SmallBodyGroupLinks {orbitClass} flag={smallBodyFlag} />
{/if}
{#if body}
	<SatCrossRefs
		global={data?.global ?? null}
		localized={data?.localized ?? null}
		{orbitElements}
		{body}
	/>
{/if}
