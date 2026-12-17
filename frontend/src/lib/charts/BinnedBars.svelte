<script lang="ts">
	/** Counts as bars on a band axis, with a tooltip on hover: the frame of the
	 *  year histograms and of the value histograms. Each datum has its bar's
	 *  name under `x` and its height under `count`. */
	import { LayerCake, Svg, Html } from 'layercake';
	import { scaleBand } from 'd3-scale';
	import type { Snippet } from 'svelte';
	import Bars from './Bars.svelte';
	import AxisX from './AxisX.svelte';
	import BarHover from './BarHover.svelte';
	import HoverTooltip from './HoverTooltip.svelte';

	interface Props {
		data: Record<string, unknown>[];
		x: string;
		ariaLabel: string;
		/** The bars that the axis labels, by their x value. */
		ticks: unknown[];
		format: (x: unknown) => string;
		/** The labels name the edges at the start of their bars. */
		atStart?: boolean;
		height?: number;
		tooltip: Snippet<[Record<string, unknown>]>;
		/** Drawn over the bars, in the chart's context. */
		overlay?: Snippet;
	}
	let {
		data,
		x,
		ariaLabel,
		ticks,
		format,
		atStart = false,
		height = 110,
		tooltip,
		overlay
	}: Props = $props();

	const PADDING = { top: 18, right: 4, bottom: 16, left: 4 };

	let hoveredIndex = $state<number | null>(null);
</script>

<div
	style:height="{height}px"
	role="group"
	aria-label={ariaLabel}
	onmouseleave={() => (hoveredIndex = null)}
>
	<LayerCake
		padding={PADDING}
		{x}
		y="count"
		xScale={scaleBand().paddingInner(0.15).paddingOuter(0)}
		xDomain={data.map((d) => d[x] as string | number)}
		yDomain={[0, null]}
		{data}
	>
		<Svg>
			<Bars />
			{@render overlay?.()}
			<AxisX {ticks} {format} {atStart} />
			<BarHover onHover={(i) => (hoveredIndex = i)} />
		</Svg>
		<Html pointerEvents={false}>
			<HoverTooltip index={hoveredIndex} body={tooltip} />
		</Html>
	</LayerCake>
</div>
