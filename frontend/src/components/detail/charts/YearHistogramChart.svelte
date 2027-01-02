<script lang="ts">
	import * as m from '#lib/paraglide/messages.js';
	import { formatNumber } from '#lib/format/quantities.ts';
	import BinnedBars from '#lib/charts/BinnedBars.svelte';
	import OverlayLine from '#lib/charts/OverlayLine.svelte';
	import Bars from '#lib/charts/Bars.svelte';

	type Kind = 'launch' | 'discovery' | 'asteroid' | 'naming';
	interface Props {
		histogram: Record<string, number>;
		/** The launches of `histogram` that failed. */
		failures?: Record<string, number>;
		kind: Kind;
		height?: number;
	}
	let { histogram, failures, kind, height = 110 }: Props = $props();

	function tooltipCount(n: number): string {
		if (kind === 'discovery') return m.tooltip_discoveries_count({ count: n });
		if (kind === 'asteroid') return m.observatory_asteroids_found_count({ count: formatNumber(n) });
		if (kind === 'naming') return m.tooltip_names_approved_count({ count: n });
		return m.tooltip_launches_count({ count: n });
	}

	function ariaLabel(): string {
		if (kind === 'discovery') return m.group_discovery_activity();
		if (kind === 'asteroid') return m.observatory_asteroids_found();
		if (kind === 'naming') return m.group_naming_activity();
		return m.group_launch_activity();
	}

	// Cap bar count so bars stay distinct; long spans bin into NICE_STEPS
	// buckets, up to centuries for ancient comet observations.
	const BAR_TARGET = 40;
	const NICE_STEPS = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000];

	let series = $derived.by(() => {
		const years = Object.keys(histogram)
			.map((y) => parseInt(y, 10))
			.filter((y) => Number.isFinite(y))
			.sort((a, b) => a - b);
		if (years.length === 0) return [];

		const start = years[0];
		const end = years[years.length - 1];
		const span = end - start + 1;
		const target = Math.ceil(span / BAR_TARGET);
		const binSize = NICE_STEPS.find((s) => s >= target) ?? 100;
		// Snap bin starts to multiples of binSize so labels read 1900/1910/…
		const binStartFloor = Math.floor(start / binSize) * binSize;

		let running = 0;
		const out: {
			year: number;
			yearEnd: number;
			count: number;
			failed: number;
			cumulative: number;
			binSize: number;
		}[] = [];
		for (let binStart = binStartFloor; binStart <= end; binStart += binSize) {
			const binEnd = binStart + binSize - 1;
			let count = 0;
			let failed = 0;
			for (let y = binStart; y <= binEnd; y++) {
				count += histogram[String(y)] ?? 0;
				failed += failures?.[String(y)] ?? 0;
			}
			running += count;
			out.push({
				year: binStart,
				yearEnd: Math.min(binEnd, end),
				count,
				failed,
				cumulative: running,
				binSize
			});
		}
		return out;
	});

	let binSize = $derived(series[0]?.binSize ?? 1);

	// Labels on round years, about six across the span.
	let ticks = $derived.by(() => {
		if (series.length === 0) return [];
		const span = series[series.length - 1].year - series[0].year + binSize;
		const target = Math.ceil(span / 6);
		const every = NICE_STEPS.find((s) => s >= target && s >= binSize) ?? 100;
		return series.filter((d) => d.year % every === 0).map((d) => d.year);
	});

	function formatYear(y: unknown): string {
		return String(Number(y));
	}

	function formatBinRange(d: { year: number; yearEnd: number }): string {
		return d.year === d.yearEnd ? String(d.year) : `${d.year}–${d.yearEnd}`;
	}
</script>

{#if series.length > 0}
	<div class="flex flex-col gap-1">
		<div class="text-muted-foreground flex justify-end gap-2 text-xs">
			<span class="flex items-center gap-1">
				<span class="bg-foreground inline-block size-2 rounded-[1px] opacity-70"></span>
				{binSize === 1 ? m.legend_per_year() : m.legend_per_n_years({ n: binSize })}
			</span>
			{#if failures}
				<span class="flex items-center gap-1">
					<span class="bg-rose-500 inline-block size-2 rounded-[1px]"></span>
					{m.legend_failed()}
				</span>
			{/if}
			<span class="flex items-center gap-1">
				<span class="bg-sky-400 inline-block h-px w-2.5"></span>
				{m.legend_cumulative()}
			</span>
		</div>
		<BinnedBars data={series} x="year" ariaLabel={ariaLabel()} {ticks} format={formatYear} {height}>
			{#snippet overlay()}
				{#if failures}
					<Bars field="failed" fill="var(--color-rose-500)" />
				{/if}
				<OverlayLine yAccessor={(d) => Number(d.cumulative)} />
			{/snippet}
			{#snippet tooltip(d)}
				<div class="font-semibold tabular-nums">
					{formatBinRange(d as { year: number; yearEnd: number })}
				</div>
				<div class="text-muted-foreground tabular-nums">
					{tooltipCount(d.count as number)}
				</div>
				{#if d.failed}
					<div class="text-muted-foreground tabular-nums">
						{m.group_stat_failures({ count: d.failed as number })}
					</div>
				{/if}
				<div class="text-muted-foreground tabular-nums">
					{formatNumber(d.cumulative as number)}
					{m.legend_cumulative()}
				</div>
			{/snippet}
		</BinnedBars>
	</div>
{/if}
