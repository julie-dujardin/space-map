<script lang="ts">
	import { getContext } from 'svelte';
	import type { Readable } from 'svelte/store';

	interface BandScale {
		(d: unknown): number;
		bandwidth: () => number;
		domain: () => unknown[];
	}
	interface Ctx {
		xScale: Readable<BandScale>;
		width: Readable<number>;
		height: Readable<number>;
	}

	interface Props {
		/** The bars to label, by their x value. */
		ticks: unknown[];
		format?: (d: unknown) => string;
		/** A label at the start of its bar names the edge there, not the bar. */
		atStart?: boolean;
	}
	let { ticks, format = (d) => String(d), atStart = false }: Props = $props();

	const { xScale, width, height } = getContext<Ctx>('LayerCake');

	/** With `atStart`, a tick past the last bar names the edge at its end. */
	function at(t: unknown): number {
		if (!atStart) return $xScale(t) + $xScale.bandwidth() / 2;
		return $xScale.domain().includes(t) ? $xScale(t) : $width;
	}

	let axisEl = $state<SVGGElement | null>(null);
	// Under `direction: rtl` the browser swaps start and end, so the anchor
	// swaps back.
	let rtl = $derived(!!axisEl && getComputedStyle(axisEl).direction === 'rtl');
	const MIRRORED = { start: 'end', end: 'start', middle: 'middle' } as const;

	/** A label on an end of the axis stays within the chart. */
	function anchor(x: number): 'start' | 'middle' | 'end' {
		const side = x <= 0 ? 'start' : x >= $width ? 'end' : 'middle';
		return rtl ? MIRRORED[side] : side;
	}
</script>

<g bind:this={axisEl} class="axis-x" transform="translate(0, {$height + 4})">
	{#each ticks as t (String(t))}
		{@const x = at(t)}
		<text {x} y="0" text-anchor={anchor(x)} dominant-baseline="hanging">{format(t)}</text>
	{/each}
</g>

<style>
	text {
		fill: var(--color-muted-foreground);
		font-size: 11px;
		font-variant-numeric: tabular-nums;
	}
</style>
