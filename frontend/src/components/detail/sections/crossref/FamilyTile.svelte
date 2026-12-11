<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import { familyLabel, groupTypeLabel } from '#lib/format/group.ts';
	import type { FamilyLink, FamilyType } from '#lib/fetch/extrasolar/families.ts';
	import GroupTile from './GroupTile.svelte';

	interface Props {
		link: FamilyLink;
		/** Extra classes, e.g. `col-span-2` to span a 2-col grid row. */
		class?: string;
	}
	let { link, class: className }: Props = $props();

	// No estimate puts a nebula in a family.
	const ESTIMATED: Partial<Record<FamilyType, () => string>> = {
		star_family: m.crossref_star_family_estimated,
		compact_family: m.crossref_compact_family_estimated,
		planet_family: m.crossref_planet_family_estimated,
		galaxy_family: m.crossref_galaxy_family_estimated
	};
	let estimated = $derived(link.estimated ? ESTIMATED[link.type] : undefined);
</script>

<GroupTile
	slug={link.slug}
	name={familyLabel(link.slug)}
	label={estimated ? estimated() : groupTypeLabel(link.type, link.slug)}
	class={className}
/>
