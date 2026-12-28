<script lang="ts">
	/** The signals that a dish received, month by month over the whole record:
	 *  a silent month is an empty one. */
	import BinnedBars from '#lib/charts/BinnedBars.svelte';
	import { formatIsoDate } from '#lib/format/date.ts';
	import { formatNumber } from '#lib/format/quantities.ts';
	import * as m from '#lib/paraglide/messages.js';

	interface Props {
		byMonth: Record<string, number>;
		/** ISO dates of the ends of the record. */
		since: string;
		until: string;
	}
	let { byMonth, since, until }: Props = $props();

	let data = $derived.by(() => {
		const out: { month: string; count: number }[] = [];
		const last = until.slice(0, 7);
		let [year, month] = since.split('-').map(Number);
		for (;;) {
			const key = `${year}-${String(month).padStart(2, '0')}`;
			if (key > last) return out;
			out.push({ month: key, count: byMonth[key] ?? 0 });
			if (++month > 12) [year, month] = [year + 1, 1];
		}
	});
	let ticks = $derived(data.map((d) => d.month).filter((key) => /-0[17]$/.test(key)));
	const label = (key: unknown) => formatIsoDate(String(key), 'short');
</script>

<div class="flex flex-col gap-1">
	<div class="flex items-baseline justify-between gap-2">
		<h3 class="text-sm font-medium">{m.dish_signals()}</h3>
		<span class="text-muted-foreground flex items-center gap-1 text-xs">
			<span class="bg-foreground inline-block size-2 rounded-[1px] opacity-70"></span>
			{m.legend_per_month()}
		</span>
	</div>
	<div class="border-border/60 border-t"></div>
	<BinnedBars {data} x="month" ariaLabel={m.dish_signals()} {ticks} format={label}>
		{#snippet tooltip(d)}
			<div class="font-semibold tabular-nums">{label(d.month)}</div>
			<div class="text-muted-foreground tabular-nums">
				{m.dish_signals_count({ count: formatNumber(Number(d.count)) })}
			</div>
		{/snippet}
	</BinnedBars>
</div>
