<script lang="ts">
	import { getContext } from 'svelte';
	import type { Readable } from 'svelte/store';

	interface BandScale {
		(d: unknown): number;
		bandwidth: () => number;
	}
	interface Ctx {
		data: Readable<Array<Record<string, unknown>>>;
		xGet: Readable<(d: Record<string, unknown>) => number>;
		yGet: Readable<(d: Record<string, unknown>) => number>;
		xScale: Readable<BandScale>;
		yScale: Readable<(n: number) => number>;
		height: Readable<number>;
	}

	interface Props {
		/** Each datum's height in the chart's own scale, in place of its `count`. */
		field?: string;
		fill?: string;
		minBarHeightPx?: number;
	}
	let { field, fill, minBarHeightPx = 2 }: Props = $props();

	const { data, xGet, yGet, xScale, yScale, height } = getContext<Ctx>('LayerCake');
</script>

<g class="bars">
	{#each $data as d, i (i)}
		{@const x = $xGet(d)}
		{@const y = field ? $yScale(Number(d[field])) : $yGet(d)}
		{@const w = $xScale.bandwidth()}
		{@const rawH = $height - y}
		{@const h = rawH > 0 ? Math.max(rawH, minBarHeightPx) : 0}
		<rect
			{x}
			y={$height - h}
			width={w}
			height={h}
			rx="1.5"
			class="bar"
			style:fill
			style:opacity={fill && 1}
		/>
	{/each}
</g>

<style>
	.bar {
		fill: var(--color-foreground);
		opacity: 0.7;
	}
</style>
