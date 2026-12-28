<script lang="ts">
	/** The telescopes of a site, largest first. */
	import { getContext } from 'svelte';
	import ChartPager from '../../charts/ChartPager.svelte';
	import MemberRow from '../../members/MemberRow.svelte';
	import { EARTH_ID } from '#lib/constants.ts';
	import type { ObservatoryPlace } from '#lib/fetch/nomenclature/observatories.ts';
	import { formatNumber, formatQuantity } from '#lib/format/quantities.ts';
	import * as m from '#lib/paraglide/messages.js';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusFeature } from '#lib/state/focusable.ts';
	import { targetClick, targetHref } from '#lib/state/focus-link.ts';

	interface Props {
		telescopes: [string, ObservatoryPlace][];
	}
	let { telescopes }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusFeature = getContext<FocusFeature | undefined>('focusFeature');

	const PAGE_SIZE = 6;
	let pageCount = $derived(Math.ceil(telescopes.length / PAGE_SIZE));
	let page = $state(0);
	// The list of another site starts at its first page.
	$effect(() => {
		void telescopes;
		page = 0;
	});
	let visible = $derived(telescopes.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE));
</script>

<div class="flex flex-col gap-1">
	<div class="flex items-baseline justify-between gap-2">
		<h3 class="flex items-baseline gap-2 text-sm font-medium">
			{m.site_telescopes()}
			<span class="text-muted-foreground text-xs font-normal tabular-nums"
				>{formatNumber(telescopes.length)}</span
			>
		</h3>
		<ChartPager {page} {pageCount} onpage={(p) => (page = p)} />
	</div>
	<div class="border-border/60 border-t"></div>
	<ul class="flex flex-col">
		{#each visible as [id, t] (id)}
			{@const target = { id: EARTH_ID, feature_id: id }}
			<MemberRow
				name={t.name}
				thumbnail={t.thumbnail}
				href={targetHref(appState, target, t.name)}
				onclick={targetClick({ appState, focusObject: undefined, focusFeature }, target, t.name)}
				valuesClass="tabular-nums"
			>
				{#if t.aperture_m}
					<span>{formatQuantity({ value: t.aperture_m, unit: 'metre' })}</span>
				{/if}
				{#if t.first_light}
					<span class="text-muted-foreground">{t.first_light.slice(0, 4)}</span>
				{/if}
			</MemberRow>
		{/each}
	</ul>
</div>
