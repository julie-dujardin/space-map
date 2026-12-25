<script lang="ts">
	/** The charts of the values of all the members of a kind page: a histogram
	 *  for a measured value, bars for a class. */
	import * as m from '#lib/paraglide/messages.js';
	import { formatNumber } from '#lib/format/quantities.ts';
	import type { ValueChart } from '#lib/fetch/groups/details.ts';
	import type { EntityRef } from '#lib/fetch/objects/object-data.ts';
	import Hinted from './kit/Hinted.svelte';
	import Link from './kit/Link.svelte';
	import PagedBarList from '../charts/PagedBarList.svelte';
	import ValueHistogramChart from '../charts/ValueHistogramChart.svelte';
	import { chartHint, chartLabel, chartTitle, isBinned, unitSymbol } from '../charts/value-charts';

	interface Props {
		charts: ValueChart[];
		/** The page's members. A chart counts those with the value. */
		memberCount: number;
		/** The Wikipedia refs of each chart, by label; "" for its title. */
		refs?: Record<string, Record<string, EntityRef>>;
	}
	let { charts, memberCount, refs = {} }: Props = $props();

	let shown = $derived(
		charts.flatMap((chart) => {
			const title = chartTitle(chart);
			return title ? [{ chart, title }] : [];
		})
	);

	/** "84 of 144" where some members have no value. */
	function counted(chart: ValueChart): string | undefined {
		const n = chart.counts.reduce((sum, c) => sum + c, 0);
		return n < memberCount
			? m.group_chart_counted({ counted: formatNumber(n), total: formatNumber(memberCount) })
			: undefined;
	}
</script>

{#each shown as { chart, title } (chart.key)}
	{#if isBinned(chart)}
		{@const symbol = unitSymbol(chart.unit)}
		{@const hint = counted(chart)}
		<div class="flex flex-col gap-1">
			<div class="flex items-baseline justify-between gap-2">
				<h3 class="text-sm font-medium">{title}</h3>
				<div class="text-muted-foreground flex items-baseline gap-2 text-xs tabular-nums">
					{#if symbol}<span dir="ltr">{symbol}</span>{/if}
					{#if hint}<span>{hint}</span>{/if}
				</div>
			</div>
			<div class="border-border/60 border-t"></div>
			<div class="pt-1">
				<ValueHistogramChart {chart} {title} />
			</div>
		</div>
	{:else}
		<PagedBarList
			entries={chart.labels.map((label, i) => ({
				name: label,
				n: chart.counts[i],
				text: chartLabel(chart, label),
				hint: chartHint(chart, label),
				href: refs[chart.key]?.[label]?.wikipedia
			}))}
			{title}
			titleHref={refs[chart.key]?.['']?.wikipedia}
		>
			{#snippet label(e)}
				<span dir="auto" class="min-w-0 truncate">
					<Link href={e.href} external>
						{#if e.hint}<Hinted text={e.text} hint={e.hint} inLink={!!e.href} />{:else}{e.text}{/if}
					</Link>
				</span>
			{/snippet}
			{#snippet action()}
				{@const hint = counted(chart)}
				{#if hint}
					<span class="text-muted-foreground text-xs tabular-nums">{hint}</span>
				{/if}
			{/snippet}
		</PagedBarList>
	{/if}
{/each}
