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

	function side(x: number): 'start' | 'middle' | 'end' {
		return x <= 0 ? 'start' : x >= $width ? 'end' : 'middle';
	}

	/** A label on an end of the axis stays within the chart. */
	function anchor(x: number): 'start' | 'middle' | 'end' {
		return rtl ? MIRRORED[side(x)] : side(x);
	}

	const FONT_PX = 11;
	const GAP_PX = 6;
	let measure: CanvasRenderingContext2D | null = null;
	function textWidth(text: string): number {
		measure ??= axisEl && document.createElement('canvas').getContext('2d');
		if (!measure || !axisEl) return text.length * FONT_PX * 0.6;
		measure.font = `${FONT_PX}px ${getComputedStyle(axisEl).fontFamily}`;
		return measure.measureText(text).width;
	}

	/** Every k-th tick, for the smallest k whose labels do not overlap: a
	 *  locale with long unit words ("100 מיליון שנה") gets fewer labels. */
	let shown = $derived.by(() => {
		const spans = ticks.map((t) => {
			const x = at(t);
			const w = textWidth(format(t));
			const from = { start: x, middle: x - w / 2, end: x - w }[side(x)];
			return [from, from + w];
		});
		for (let k = 1; k < ticks.length; k++) {
			const kept = spans.filter((_, i) => i % k === 0);
			if (kept.every((span, i) => i === 0 || kept[i - 1][1] + GAP_PX <= span[0]))
				return ticks.filter((_, i) => i % k === 0);
		}
		return ticks.slice(0, 1);
	});
</script>

<g bind:this={axisEl} class="axis-x" transform="translate(0, {$height + 4})">
	{#each shown as t (String(t))}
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
