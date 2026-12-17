<script lang="ts">
	/**
	 * The scatter plots of a page, by their keys (`#lib/charts/kind-plot.ts`),
	 * one under another. A plot's file loads the first time the plot shows on
	 * the tab in view.
	 */
	import { untrack } from 'svelte';
	import { Skeleton } from '#lib/components/ui/skeleton/index.js';
	import {
		classLegend,
		KIND_PLOTS,
		LINE_STYLES,
		PLOT_COLOURS,
		plotPoints,
		type KindPlotConfig
	} from '#lib/charts/kind-plot.ts';
	import { fetchKindPlot, type KindPlotFile } from '#lib/fetch/groups/kind-plot.ts';
	import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
	import { familyLabel } from '#lib/format/group.ts';
	import { formatNumber } from '#lib/format/quantities.ts';
	import * as m from '#lib/paraglide/messages.js';
	import type { Source } from '../sections/SourcesFooter.svelte';
	import KindScatter from './KindScatter.svelte';

	interface Props {
		keys: readonly string[];
		/** The family page whose points light up; null for a root page. */
		page: string | null;
		/** Localized names of the page's listed objects, by object id. */
		names: Record<string, string>;
		/** The page's members, of which a plot lights those with both values. */
		memberCount?: number;
		/** The overview is the tab in view. */
		active: boolean;
		/** The works behind the lines of the plots shown, for the footer. */
		onCredits?: (credits: Source[]) => void;
	}
	let { keys, page, names, memberCount, active, onCredits }: Props = $props();

	// A key that a newer export adds has no config yet.
	let configs = $derived(keys.flatMap((key) => (KIND_PLOTS[key] ? [KIND_PLOTS[key]] : [])));

	let files = $state.raw<Record<string, KindPlotFile | null>>({});
	let visible = $derived(configs.filter((c) => files[c.file] !== null));

	$effect(() => {
		if (!active) return;
		let live = true;
		for (const file of new Set(visible.map((c) => c.file))) {
			if (untrack(() => file in files)) continue;
			fetchKindPlot(file).then(
				(f) => {
					if (live) files = { ...files, [file]: f };
				},
				(e: unknown) => {
					console.warn('[kind plots] no plot file:', e);
					// Without the file the plot goes, rather than pulse as if still loading.
					if (live) files = { ...files, [file]: null };
				}
			);
		}
		return () => {
			live = false;
		};
	});

	/** The landmarks' names in the reader's language, from their object entries. */
	let landmarkNames = $state.raw<Record<string, string>>({});
	$effect(() => {
		const ids = Object.values(files).flatMap((f) => f?.landmarks?.id ?? []);
		let live = true;
		Promise.all(
			ids.map((id) =>
				fetchObjectDetail(`x-${id}`, true, undefined, true).then(
					(detail): [string, string][] =>
						detail.localized?.name ? [[`x-${id}`, detail.localized.name]] : [],
					(): [string, string][] => []
				)
			)
		).then((found) => {
			if (live) landmarkNames = Object.fromEntries(found.flat());
		});
		return () => {
			live = false;
		};
	});

	function plotOf(config: KindPlotConfig) {
		const file = files[config.file];
		if (!file) return null;
		const data = plotPoints(file, config, page, { ...landmarkNames, ...names });
		return {
			data,
			lines: config.lines?.() ?? [],
			legend: page === null ? classLegend(file, config) : [],
			// Only an orange ring counts. A grey ring is one of the others.
			rings: data.points.some((p) => p.ring && p.top)
		};
	}
	let plots = $derived(visible.map((config) => ({ config, plot: plotOf(config) })));

	$effect(() => {
		const works = new Map<string, Source>();
		for (const { plot } of plots) {
			for (const { source } of plot?.lines ?? []) {
				if (source) {
					const { url } = source;
					works.set(url, { key: url, label: source.label(), url, note: source.note() });
				}
			}
		}
		onCredits?.([...works.values()]);
		return () => onCredits?.([]);
	});
</script>

{#each plots as { config, plot } (config.title())}
	{@const counted =
		plot && memberCount !== undefined && page !== null && plot.data.lit < memberCount
			? m.group_chart_counted({
					counted: formatNumber(plot.data.lit),
					total: formatNumber(memberCount)
				})
			: undefined}
	<div class="flex flex-col gap-1">
		<div class="flex items-baseline justify-between gap-2">
			<h3 class="text-sm font-medium">{config.title()}</h3>
			{#if counted}
				<span class="text-muted-foreground text-xs tabular-nums">{counted}</span>
			{/if}
		</div>
		<div class="border-border/60 border-t"></div>
		<p class="text-muted-foreground text-xs">{config.about()}</p>
		<div class="pt-1">
			{#if plot}
				<KindScatter {config} data={plot.data} lines={plot.lines} ariaLabel={config.title()} />
			{:else}
				<Skeleton
					class="w-full rounded-md"
					style={config.aspect ? `aspect-ratio: 1 / ${config.aspect}` : 'height: 240px'}
				/>
			{/if}
		</div>
		{#if plot}
			<div class="text-muted-foreground flex flex-wrap items-center gap-x-3 gap-y-1 pt-1 text-xs">
				{#each plot.legend as item (item.label)}
					<span class="flex items-center gap-1.5">
						<svg class="size-2" viewBox="0 0 8 8" aria-hidden="true">
							<circle cx="4" cy="4" r="3.5" fill={item.colour} />
						</svg>
						{item.label}
					</span>
				{/each}
				{#if page !== null}
					<span class="flex items-center gap-1.5">
						<svg class="size-2" viewBox="0 0 8 8" aria-hidden="true">
							<circle cx="4" cy="4" r="3" fill={PLOT_COLOURS.lit} />
						</svg>
						{familyLabel(page)}
					</span>
					{#if plot.rings}
						<span class="flex items-center gap-1.5">
							<svg class="size-2" viewBox="0 0 8 8" aria-hidden="true">
								<circle cx="4" cy="4" r="2.5" fill="none" stroke={PLOT_COLOURS.minimum} />
							</svg>
							{m.kind_plot_legend_family_minimum({ family: familyLabel(page) })}
						</span>
					{/if}
					<span class="flex items-center gap-1.5">
						<svg class="size-2" viewBox="0 0 8 8" aria-hidden="true">
							<circle cx="4" cy="4" r="3" fill={PLOT_COLOURS.other} />
						</svg>
						{m.kind_plot_legend_others()}
					</span>
				{:else if config.pointLabel}
					<span class="flex items-center gap-1.5">
						<svg class="size-2" viewBox="0 0 8 8" aria-hidden="true">
							<circle cx="4" cy="4" r="3" fill={PLOT_COLOURS.lit} />
						</svg>
						{config.pointLabel()}
					</span>
				{/if}
				{#if page === null && plot.rings && config.ringLabel}
					<span class="flex items-center gap-1.5">
						<svg class="size-2" viewBox="0 0 8 8" aria-hidden="true">
							<circle cx="4" cy="4" r="2.5" fill="none" stroke={PLOT_COLOURS.minimum} />
						</svg>
						{config.ringLabel()}
					</span>
				{/if}
				{#if config.named?.legend && plot.data.named.length > 0}
					<span class="flex items-center gap-1.5">
						<svg class="size-2" viewBox="0 0 8 8" aria-hidden="true">
							<circle cx="4" cy="4" r="3.5" class="fill-foreground" />
						</svg>
						{config.named.legend()}
					</span>
				{/if}
				{#each plot.lines as set (set.legend())}
					{@const style = LINE_STYLES[set.style]}
					<span class="flex items-center gap-1.5">
						<svg class="h-2 w-3" viewBox="0 0 12 8" aria-hidden="true">
							<line
								x1="1"
								y1="4"
								x2="11"
								y2="4"
								class="stroke-muted-foreground"
								stroke-width={style.width + 0.2}
								stroke-dasharray={style.dash}
								stroke-linecap={style.cap}
							/>
						</svg>
						{set.legend()}
					</span>
				{/each}
				{#if plot.data.estimated > 0}
					<span class="ms-auto">
						{m.planet_plot_estimated({ count: formatNumber(plot.data.estimated) })}
					</span>
				{/if}
			</div>
			{#if config.sample}
				<p class="text-muted-foreground text-xs">{config.sample(plot.data.background)}</p>
			{/if}
		{/if}
	</div>
{/each}
