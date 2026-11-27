<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import type { GlobalGroupData } from '#lib/fetch/groups/details.ts';
	import { fetchGroupIndex, type GroupIndex } from '#lib/fetch/groups/registry.ts';
	import { fetchOrbitSamples } from '#lib/fetch/groups/orbit-samples.ts';
	import { fetchSatOrbitSamples } from '#lib/fetch/groups/sat-orbit-samples.ts';
	import {
		plotTypeForSlug,
		scatterIncOnlySlugs,
		classNameFromSlug,
		orbitClassLabel,
		type OrbitSample,
		type EarthOrbitSample,
		type PlotType
	} from '#lib/charts/orbit-zones.ts';
	import { getContext } from 'svelte';
	import { Skeleton } from '#lib/components/ui/skeleton/index.js';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import OrbitClassScatter from './OrbitClassScatter.svelte';
	import EarthOrbitScatter from './EarthOrbitScatter.svelte';
	import SeeAllLink from '../members/SeeAllLink.svelte';
	import ZoneChip from '../sections/kit/ZoneChip.svelte';

	interface Props {
		global: GlobalGroupData | null;
		/** Category pages force the plot (their slug isn't an orbit class). */
		plotOverride?: PlotType;
		/** The category the map is a sample of, for a "see all" link. */
		seeAll?: string;
		title?: string;
	}
	let { global, plotOverride, seeAll, title = m.scatter_membership_title() }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');

	let plotType = $derived(plotOverride ?? (global ? plotTypeForSlug(global.slug) : null));
	let samples = $state<OrbitSample[] | null>(null);
	let satSamples = $state<EarthOrbitSample[] | null>(null);
	let groupIndex = $state<GroupIndex | null>(null);
	let populationBySlug = $derived.by(() => {
		const out: Record<string, number> = {};
		if (!groupIndex) return out;
		for (const [slug, entry] of Object.entries(groupIndex)) {
			out[slug] = entry.n;
		}
		return out;
	});

	$effect(() => {
		if (plotType == null) return;
		if (plotType === 'peri-apo') {
			if (satSamples == null) fetchSatOrbitSamples().then((s) => (satSamples = s));
		} else if (samples == null) {
			fetchOrbitSamples().then((s) => (samples = s));
		}
		if (groupIndex == null) fetchGroupIndex().then((g) => (groupIndex = g));
	});

	function handleZoneClick(slug: string) {
		if (!appState) return;
		appState.setGroup(slug, slug);
	}

	// Inc-only classes (no clickable region) fold in below the chart as chips.
	let incOnlyChips = $derived.by(() => {
		if (plotType == null) return [];
		return scatterIncOnlySlugs(plotType)
			.filter((slug) => (populationBySlug[slug] ?? 0) > 0)
			.map((slug) => ({
				slug,
				name: orbitClassLabel(classNameFromSlug(slug) ?? slug),
				n: populationBySlug[slug]
			}));
	});
</script>

{#if global && plotType}
	<div class="flex flex-col gap-1">
		<div class="flex items-baseline justify-between gap-2">
			<h3 class="text-sm font-medium">{title}</h3>
			{#if seeAll}
				<SeeAllLink slug={seeAll} heading={title} />
			{/if}
		</div>
		<div class="border-border/60 border-t"></div>
		<div class="pt-1">
			{#if plotType === 'peri-apo' && satSamples}
				<EarthOrbitScatter
					samples={satSamples}
					focusedSlug={global.slug}
					{populationBySlug}
					onZoneClick={handleZoneClick}
				/>
			{:else if plotType !== 'peri-apo' && samples}
				<OrbitClassScatter
					{samples}
					focusedSlug={global.slug}
					{plotType}
					{populationBySlug}
					onZoneClick={handleZoneClick}
				/>
			{:else}
				<Skeleton
					class="w-full rounded-md"
					style="height: {plotType === 'peri-apo' ? 280 : 240}px"
				/>
			{/if}
		</div>
		{#if incOnlyChips.length}
			<div class="flex flex-wrap gap-1.5 pt-1">
				{#each incOnlyChips as c (c.slug)}
					<ZoneChip slug={c.slug} name={c.name} n={c.n} active={global.slug === c.slug} />
				{/each}
			</div>
		{/if}
	</div>
{/if}
