<script lang="ts">
	/** The counts of a binned value chart (`value_charts`): one bar a bin, the
	 *  axis labelled at the bin edges. */
	import { formatNumber } from '#lib/format/quantities.ts';
	import BinnedBars from '#lib/charts/BinnedBars.svelte';
	import type { BinnedChart } from '#lib/fetch/groups/details.ts';
	import { binText, edgeText, edgeTicks } from './value-charts';

	interface Props {
		chart: BinnedChart;
		title: string;
	}
	let { chart, title }: Props = $props();

	let bins = $derived(chart.counts.map((count, x) => ({ x, count })));
	let ticks = $derived(edgeTicks(chart));
</script>

<BinnedBars
	data={bins}
	x="x"
	ariaLabel={title}
	{ticks}
	format={(x) => edgeText(chart.unit, chart.edges[Number(x)])}
	atStart
>
	{#snippet tooltip(d)}
		{@const x = Number(d.x)}
		<div class="font-semibold tabular-nums">
			{binText(chart.unit, chart.edges[x], chart.edges[x + 1])}
		</div>
		<div class="text-muted-foreground tabular-nums">
			{formatNumber(Number(d.count))}
		</div>
	{/snippet}
</BinnedBars>
