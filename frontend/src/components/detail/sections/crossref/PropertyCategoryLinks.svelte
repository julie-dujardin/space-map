<script lang="ts">
	/**
	 * Where else this body is listed for what it is made of and what it is
	 * doing — the Structure & Activity pages it is a member of.
	 *
	 * Two at most, because this is a footer to the tab and not a second index,
	 * and picked in the order the tab reads: the shells first, then the heat
	 * that moves through them. Membership is derived from the same fields the
	 * exporter filters on, so a body that would not appear on a page is not
	 * offered one.
	 *
	 * Fewer than two matches falls back to the meta node, which is never a lie
	 * — every body with anything on this tab belongs under it.
	 */
	import type { GlobalObjectData } from '#lib/fetch/objects/object-data.ts';
	import {
		CAT_ATMOSPHERES,
		CAT_MAGNETIC_FIELDS,
		CAT_OCEANS,
		CAT_RADIATION,
		CAT_STRUCTURE_ACTIVITY,
		CAT_TECTONICS,
		CAT_TIDAL_HEATING,
		CAT_VOLCANISM
	} from '#lib/fetch/groups/registry.ts';
	import PropertyTile from './PropertyTile.svelte';

	interface Props {
		global: GlobalObjectData | null;
	}
	let { global }: Props = $props();

	const SHOWN = 2;

	/** Ordered as the Structure tab is: what the body is made of, then what is
	 *  still happening in it. Each test mirrors that page's membership rule. */
	const PAGES: { slug: string; has: (g: GlobalObjectData) => boolean }[] = [
		{ slug: CAT_OCEANS, has: (g) => !!g.interior?.layers?.some((l) => l.role === 'ocean') },
		{ slug: CAT_ATMOSPHERES, has: (g) => !!g.atmosphere?.pressure },
		// Both halves matter. A `kind` alone is a characterised environment with
		// no number, which the page no longer lists; a figure alone is the cosmic
		// ray model answering for any airless rock in sunlight, which would put
		// several hundred asteroids on it.
		{
			slug: CAT_RADIATION,
			has: (g) =>
				!!g.radiation?.kind && !!(g.radiation.surface_dose || g.radiation.modelled_surface_dose)
		},
		{ slug: CAT_TECTONICS, has: (g) => !!g.activity?.tectonics },
		{ slug: CAT_VOLCANISM, has: (g) => !!g.activity?.volcanism },
		{ slug: CAT_MAGNETIC_FIELDS, has: (g) => !!g.activity?.magnetism?.surface_field_t },
		{ slug: CAT_TIDAL_HEATING, has: (g) => !!g.activity?.tidal }
	];

	let slugs = $derived.by(() => {
		if (!global) return [];
		const matched = PAGES.filter((p) => p.has(global)).map((p) => p.slug);
		return matched.length >= SHOWN
			? matched.slice(0, SHOWN)
			: [...matched, CAT_STRUCTURE_ACTIVITY].slice(0, SHOWN);
	});
</script>

{#if slugs.length > 0}
	<div class="grid grid-cols-2 gap-2">
		{#each slugs as slug (slug)}
			<!-- The drawings follow the width: four across a tile that spans the
			     row, two where it is half of one and four 44 px discs would leave
			     the name nowhere to sit. -->
			{@const wide = slugs.length === 1}
			<PropertyTile {slug} shown={wide ? 4 : 2} class={wide ? 'col-span-2' : ''} />
		{/each}
	</div>
{/if}
