<script lang="ts">
	import { untrack } from 'svelte';
	import {
		CAT_ASTEROIDS,
		CAT_COMETS,
		CAT_CONSTELLATIONS,
		CAT_DEBRIS,
		CAT_DWARF_PLANETS,
		CAT_GALAXIES,
		CAT_MOONS,
		CAT_NEBULAE,
		CAT_PLANETARY_SYSTEMS,
		CAT_STAR_SYSTEMS,
		CAT_SATELLITE_SYSTEMS,
		CAT_PLANETS,
		CAT_PROBES,
		CAT_RING_SYSTEMS,
		CAT_ROCKETS,
		CAT_SATELLITES,
		CAT_SOLAR_SYSTEM,
		CAT_STARS,
		CAT_STRUCTURE_ACTIVITY,
		CAT_SURFACE_FEATURES,
		COMPACT_OBJECTS
	} from '#lib/fetch/groups/registry.ts';
	import { extrasolarObjectId } from '#lib/fetch/extrasolar/ids.ts';
	import type { GalaxyPage } from '#lib/state/breadcrumb.ts';
	import { fetchHomeGalaxy } from '#lib/state/home-galaxy.ts';
	import { Skeleton } from '#lib/components/ui/skeleton/index.js';
	import BodyCategoryTile from './BodyCategoryTile.svelte';
	import BodyTile from './BodyTile.svelte';

	interface Props {
		/** The category whose page this is; its siblings are linked. */
		slug: string;
	}
	let { slug }: Props = $props();

	// The pages that each page links to beside its own tree. Dwarf planets join
	// the planets to the small bodies. Moons pair with rings. The three
	// collections of craft link to each other, and Rockets to what they leave in orbit. A page outside the Solar System
	// in the breadcrumb links to it here. Stars links to the remnants of stars,
	// which have a tree of their own, and to the planetary systems of stars.
	// Constellations links what the sky's constellations hold. Galaxies also
	// links the galaxy that holds the Sun.
	const SIBLINGS: Record<string, string[]> = {
		[CAT_PLANETS]: [CAT_DWARF_PLANETS, CAT_MOONS],
		[CAT_DWARF_PLANETS]: [CAT_PLANETS, CAT_ASTEROIDS],
		[CAT_SOLAR_SYSTEM]: [CAT_PLANETARY_SYSTEMS],
		[CAT_SATELLITE_SYSTEMS]: [CAT_SOLAR_SYSTEM, CAT_MOONS],
		[CAT_MOONS]: [CAT_SOLAR_SYSTEM, CAT_RING_SYSTEMS],
		[CAT_SURFACE_FEATURES]: [CAT_SOLAR_SYSTEM, CAT_STRUCTURE_ACTIVITY],
		[CAT_STRUCTURE_ACTIVITY]: [CAT_SOLAR_SYSTEM, CAT_SURFACE_FEATURES],
		[CAT_ASTEROIDS]: [CAT_COMETS, CAT_DWARF_PLANETS],
		[CAT_COMETS]: [CAT_ASTEROIDS, CAT_DWARF_PLANETS],
		[CAT_STARS]: [CAT_STAR_SYSTEMS, CAT_PLANETARY_SYSTEMS, CAT_CONSTELLATIONS, COMPACT_OBJECTS],
		[CAT_STAR_SYSTEMS]: [CAT_STARS, CAT_PLANETARY_SYSTEMS],
		[CAT_PLANETARY_SYSTEMS]: [CAT_PLANETS, CAT_STAR_SYSTEMS],
		[CAT_GALAXIES]: [CAT_CONSTELLATIONS],
		[CAT_CONSTELLATIONS]: [CAT_STARS, CAT_STAR_SYSTEMS, CAT_GALAXIES, CAT_NEBULAE],
		[CAT_NEBULAE]: [CAT_STARS, CAT_CONSTELLATIONS],
		[CAT_SATELLITES]: [CAT_DEBRIS, CAT_PROBES],
		[CAT_DEBRIS]: [CAT_SATELLITES, CAT_PROBES],
		[CAT_PROBES]: [CAT_SATELLITES, CAT_DEBRIS],
		[CAT_ROCKETS]: [CAT_SATELLITES, CAT_DEBRIS]
	};
	let siblings = $derived(SIBLINGS[slug] ?? []);

	// Undefined while it loads. Null where the export names none.
	let loaded = $state.raw<GalaxyPage | null | undefined>(undefined);
	$effect(() => {
		if (slug !== CAT_GALAXIES) return;
		let current = true;
		untrack(fetchHomeGalaxy).then(
			(galaxy) => {
				if (current) loaded = galaxy;
			},
			(e: unknown) => {
				if (current) loaded = null;
				console.warn('[galaxy] no home galaxy:', e);
			}
		);
		return () => {
			current = false;
		};
	});
	let homeGalaxy = $derived(slug === CAT_GALAXIES ? loaded : null);
	// The home galaxy keeps its slot while it loads, so the grid does not move.
	let first = $derived(homeGalaxy === null ? 0 : 1);
	let count = $derived(siblings.length + first);
	// With an odd count, the last tile fills its row. Mirrors CategoryChildTiles.
	let wideIndex = $derived(count % 2 === 1 ? count - 1 : -1);
</script>

{#if count > 0}
	<div class="grid grid-cols-2 gap-2">
		{#if homeGalaxy}
			<BodyTile
				id={extrasolarObjectId(homeGalaxy.id)}
				name={homeGalaxy.name}
				class={wideIndex === 0 ? 'col-span-2' : ''}
			/>
		{:else if homeGalaxy === undefined}
			<Skeleton aria-hidden="true" class="h-20 rounded-md {wideIndex === 0 ? 'col-span-2' : ''}" />
		{/if}
		{#each siblings as s, i (s)}
			<!-- Every sibling is a Solar System category. -->
			<BodyCategoryTile
				slug={s}
				fromSolarSystem
				class={i + first === wideIndex ? 'col-span-2' : ''}
			/>
		{/each}
	</div>
{/if}
