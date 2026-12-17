<script lang="ts">
	import { groupTypeLabel, categoryLabel } from '#lib/format/group.ts';
	import { CAT_SOLAR_SYSTEM } from '#lib/fetch/groups/registry.ts';
	import { solarSystemTab } from '#lib/state/category-config.ts';
	import GroupTile from './GroupTile.svelte';
	import SolarSystemMap from '../../charts/SolarSystemMap.svelte';

	interface Props {
		/** Category slug (`cat-…`) this tile links to, or the root family page
		 *  of the compact objects. */
		slug: string;
		/** The tile is on the Solar System or one of its bodies: a page with a
		 *  Solar System tab opens on it. */
		fromSolarSystem?: boolean;
		/** Extra classes, e.g. `col-span-2` to span a 2-col grid row. */
		class?: string;
	}
	let { slug, fromSolarSystem = false, class: className }: Props = $props();

	let name = $derived(categoryLabel(slug));
	// The Solar System tile uses the minimap diagram as its backdrop instead of
	// the group's lead image (a stray planet photo).
	let isSolarSystem = $derived(slug === CAT_SOLAR_SYSTEM);
</script>

<GroupTile
	{slug}
	{name}
	label={groupTypeLabel('category')}
	tab={fromSolarSystem ? solarSystemTab(slug) : undefined}
	class={className}
	background={isSolarSystem ? solarSystemBg : undefined}
/>

{#snippet solarSystemBg()}
	<SolarSystemMap ariaLabel="" variant="background" />
{/snippet}
