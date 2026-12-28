<script lang="ts">
	/** The sizes of telescopes by the year of first light, with a legend. */
	import KindScatter from '../../charts/KindScatter.svelte';
	import type { TelescopePlot } from '#lib/charts/telescope-plot.ts';
	import { EARTH_ID } from '#lib/constants.ts';

	interface Props {
		title: string;
		plot: TelescopePlot;
		legend: { label: string; colour: string }[];
		/** The legend of the plot's line. */
		stepLabel?: string;
		/** How many telescopes the plot has. */
		meta?: string;
	}
	let { title, plot, legend, stepLabel, meta }: Props = $props();
</script>

<div class="flex flex-col gap-1">
	<div class="flex items-baseline justify-between gap-2">
		<h3 class="text-sm font-medium">{title}</h3>
		{#if meta}
			<span class="text-muted-foreground shrink-0 text-xs tabular-nums">{meta}</span>
		{/if}
	</div>
	<div class="border-border/60 border-t"></div>
	<div class="pt-1">
		<KindScatter
			config={plot.config}
			data={plot.data}
			steps={plot.steps}
			ariaLabel={title}
			target={(id) => ({ id: EARTH_ID, feature_id: id })}
		/>
	</div>
	<div class="text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-1 pt-1 text-xs">
		{#each legend as item (item.label)}
			<span class="flex items-center gap-1.5">
				<svg class="size-2" viewBox="0 0 8 8" aria-hidden="true">
					<circle cx="4" cy="4" r="3.5" fill={item.colour} />
				</svg>
				{item.label}
			</span>
		{/each}
		{#if stepLabel}
			<span class="flex items-center gap-1.5">
				<svg class="h-2 w-3" viewBox="0 0 12 8" aria-hidden="true">
					<path d="M1 6H6V2H11" fill="none" class="stroke-muted-foreground" stroke-width="1.2" />
				</svg>
				{stepLabel}
			</span>
		{/if}
	</div>
</div>
