<script lang="ts">
	/**
	 * One scatter plot of a kind page (`#lib/charts/kind-plot.ts`): the points
	 * on a canvas, the axes, reference lines and named points in SVG. A point
	 * under the pointer shows its values and links to its page.
	 */
	import { getContext } from 'svelte';
	import { scaleLinear, scaleLog } from 'd3-scale';
	import {
		clipSegment,
		LINE_STYLES,
		tooltipRows,
		type LineSet,
		type NamedPoint,
		type PlotPoint,
		type PlotPoints,
		type ScatterConfig
	} from '#lib/charts/kind-plot.ts';
	import {
		logDomain,
		logExtent,
		logTicks,
		placeLabels,
		powerOfTenLabel
	} from '#lib/charts/scatter-scale.ts';
	import { createScrub } from '#lib/charts/scrub.ts';
	import { scatterTooltipLeft, SCATTER_TOOLTIP_MAX_W } from '#lib/charts/scatter-tooltip.ts';
	import { quantityIsolate } from '#lib/format/bidi.ts';
	import { formatNumber } from '#lib/format/quantities.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusFeature, FocusObject } from '#lib/state/focusable.ts';
	import { targetClick, targetHref, type LinkTarget } from '#lib/state/focus-link.ts';
	import ScatterAxes from './ScatterAxes.svelte';

	interface Props {
		config: ScatterConfig;
		data: PlotPoints;
		lines?: LineSet[];
		/** A line that holds each value until the next point, by x. */
		steps?: { x: number; y: number }[];
		ariaLabel: string;
		/** What the id of a point links to: an object by default. */
		target?: (id: string) => LinkTarget;
	}
	let {
		config,
		data,
		lines = [],
		steps = [],
		ariaLabel,
		target = (id) => ({ id })
	}: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');
	const focusFeature = getContext<FocusFeature | undefined>('focusFeature');
	let nav = $derived({ appState, focusObject, focusFeature });

	const HEIGHT = 240;
	const M = { top: 8, right: 10, bottom: 32 };
	// The left margin holds the widest y tick and the axis title.
	const MIN_LEFT = 34;
	const TITLE_ROOM = 22;
	const TICK_FONT = 11;
	const LABEL_FONT = 11;
	const LINE_FONT = 10;
	// The pick radius around a dot, squared: the size of a finger.
	const PICK_R2 = 12 * 12;
	// Dots of the other points, a root page's points and a family page's own.
	// A dense sample builds up its shade from faint squares.
	const DOTS = {
		fine: {
			back: { r: 0.8, alpha: 0.16 },
			top: { r: 0.8, alpha: 0.16 },
			lit: { r: 1.4, alpha: 0.75 }
		},
		normal: {
			back: { r: 1.2, alpha: 0.35 },
			top: { r: 1.5, alpha: 0.55 },
			lit: { r: 1.5, alpha: 0.55 }
		}
	};
	const LIT_DENSITY = 20;
	// A family of few points draws them larger, to stand out from the others.
	const FEW = 200;
	const FEW_SCALE = 1.6;
	const RING = { r: 1.8, width: 0.9, alpha: 0.7, backAlpha: 0.3 };
	// A tinted plot area: its colour at full, and the share of the page's
	// background over it at the faint end of x.
	const TINT = { opacity: 0.35, fade: 0.9, stops: 24 };
	const uid = $props.id();

	let width = $state(0);
	let height = $derived(config.aspect ? width * config.aspect : HEIGHT);
	let innerH = $derived(Math.max(0, height - M.top - M.bottom));
	let y = $derived(axisScale(config.y, data.ys, innerH, true));
	let yFormat = $derived(config.y.tick ?? tickFormat(y.ticks));
	let left = $derived(
		Math.max(MIN_LEFT, ...y.ticks.map((t) => textWidth(yFormat(t), TICK_FONT, 400) + TITLE_ROOM))
	);
	let innerW = $derived(Math.max(0, width - left - M.right));

	function axisScale(
		axis: ScatterConfig['x'],
		values: number[],
		length: number,
		vertical: boolean
	) {
		const range: [number, number] = vertical === !axis.reversed ? [length, 0] : [0, length];
		if (axis.scale === 'log') {
			const extent = axis.domain ?? logExtent(values);
			return {
				scale: scaleLog()
					.domain(axis.domain ?? logDomain(extent, length))
					.range(range),
				ticks: axis.ticks ?? logTicks(extent, vertical ? 5 : 7)
			};
		}
		if (axis.domain) {
			return {
				scale: scaleLinear().domain(axis.domain).range(range),
				ticks: axis.ticks ?? scaleLinear().domain(axis.domain).ticks(5)
			};
		}
		let lo = Infinity;
		let hi = -Infinity;
		for (const v of values) {
			if (v < lo) lo = v;
			if (v > hi) hi = v;
		}
		if (!Number.isFinite(lo)) [lo, hi] = [0, 1];
		// A pad of 12 px at each end, so no point touches the frame.
		const pad = length > 48 ? ((hi - lo || 1) * 12) / (length - 24) : 0;
		const scale = scaleLinear()
			.domain([lo - pad, hi + pad])
			.range(range);
		return {
			scale,
			ticks: scaleLinear()
				.domain([lo, hi])
				.ticks(vertical ? 5 : 6)
		};
	}

	let x = $derived(axisScale(config.x, data.xs, innerW, false));

	/** The tint's colour along y and its fade along x, in pixels. */
	let tint = $derived.by(() => {
		if (!config.tint || innerW === 0) return null;
		const [y0, y1] = y.scale.domain();
		const [x0, x1] = x.scale.domain();
		const [faint, bright] = x0 > x1 ? [x0, x1] : [x1, x0];
		return {
			y0: y.scale(y0),
			y1: y.scale(y1),
			stops: Array.from({ length: TINT.stops }, (_, i) => {
				const t = i / (TINT.stops - 1);
				return { offset: t, colour: config.tint!(y0 + t * (y1 - y0)) };
			}),
			faint: x.scale(faint),
			bright: x.scale(bright)
		};
	});

	/** Powers of ten as 10ⁿ where the axis has only those; plain numbers else. */
	function tickFormat(ticks: number[]): (v: number) => string {
		const powers = ticks.every((t) => Number.isInteger(Math.log10(t)));
		return (v) => (powers ? (powerOfTenLabel(v) ?? formatNumber(v)) : formatNumber(v));
	}
	let xFormat = $derived(config.x.tick ?? tickFormat(x.ticks));

	let canvas = $state<HTMLCanvasElement | null>(null);
	$effect(() => {
		if (!canvas || innerW === 0) return;
		const ratio = window.devicePixelRatio || 1;
		canvas.width = innerW * ratio;
		canvas.height = innerH * ratio;
		const ctx = canvas.getContext('2d');
		if (!ctx) return;
		ctx.scale(ratio, ratio);
		const dots = config.fine ? DOTS.fine : DOTS.normal;
		// A dense family fades, so its own structure shows.
		const litAlpha = Math.min(dots.lit.alpha, Math.max(0.2, LIT_DENSITY / Math.sqrt(data.lit)));
		const litR = dots.lit.r * (data.lit < FEW ? FEW_SCALE : 1);
		// Sparse plots draw each kind of dot opaque on a layer, then the layer
		// at its alpha, so overlaps do not darken. Dense ones build up shade.
		const layer = config.fine ? null : document.createElement('canvas').getContext('2d');
		if (layer) {
			layer.canvas.width = canvas.width;
			layer.canvas.height = canvas.height;
			layer.scale(ratio, ratio);
		}
		let alpha = 0;
		const flush = () => {
			if (!layer) return;
			ctx.save();
			ctx.setTransform(1, 0, 0, 1, 0, 0);
			ctx.globalAlpha = alpha;
			ctx.drawImage(layer.canvas, 0, 0);
			ctx.restore();
			layer.clearRect(0, 0, innerW, innerH);
		};
		let kind = '';
		for (const p of data.points) {
			const dot = !p.top ? dots.back : data.family ? dots.lit : dots.top;
			const pointAlpha = p.ring
				? p.top
					? RING.alpha
					: RING.backAlpha
				: dot === dots.lit
					? litAlpha
					: dot.alpha;
			const pointKind = `${p.colour}${p.ring}${pointAlpha}`;
			if (pointKind !== kind) {
				flush();
				kind = pointKind;
				alpha = pointAlpha;
			}
			const target = layer ?? ctx;
			target.globalAlpha = layer ? 1 : pointAlpha;
			const px = x.scale(p.x);
			const py = y.scale(p.y);
			if (p.ring) {
				target.strokeStyle = p.colour;
				target.lineWidth = RING.width;
				target.beginPath();
				target.arc(px, py, RING.r, 0, 2 * Math.PI);
				target.stroke();
			} else if (config.fine && dot !== dots.lit) {
				target.fillStyle = p.colour;
				target.fillRect(px, py, 2 * dot.r, 2 * dot.r);
			} else {
				target.fillStyle = p.colour;
				target.beginPath();
				target.arc(px, py, dot === dots.lit ? litR : dot.r, 0, 2 * Math.PI);
				target.fill();
			}
		}
		flush();
	});

	type Pixel = { px: number; py: number };
	let namedR = $derived(config.named?.r ?? 0);
	let named = $derived(data.named.map((p) => ({ ...p, px: x.scale(p.x), py: y.scale(p.y) })));

	let measure: CanvasRenderingContext2D | null = null;
	function textWidth(text: string, size = LABEL_FONT, weight = 500): number {
		if (typeof document === 'undefined') return text.length * size * 0.6;
		measure ??= document.createElement('canvas').getContext('2d');
		if (!measure) return text.length * size * 0.6;
		measure.font = `${weight} ${size}px ${getComputedStyle(document.body).fontFamily}`;
		return measure.measureText(text).width;
	}
	let labelled = $derived(named.filter((p) => p.labelled));
	let labels = $derived(
		innerW > 0
			? placeLabels(
					labelled.map((s) => ({
						px: s.px,
						py: s.py,
						width: textWidth(s.name, LABEL_FONT, s.own ? 700 : 500)
					})),
					innerW,
					innerH,
					{ lineHeight: LABEL_FONT, dotRadius: namedR + 1, drop: config.named?.dropCrowded }
				)
			: []
	);

	/** Each reference line inside the frame, labelled at the end its set names. */
	let drawnLines = $derived.by(() => {
		if (innerW === 0) return [];
		const [x0, x1] = x.scale.domain();
		return lines.flatMap((set, s) =>
			set.lines.flatMap((line, l) => {
				const seg = clipSegment(
					[x.scale(x0), y.scale(line.y(x0))],
					[x.scale(x1), y.scale(line.y(x1))],
					innerW,
					innerH
				);
				if (!seg) return [];
				const [a, b] = seg[0][0] > seg[1][0] ? [seg[1], seg[0]] : seg;
				// Too short a piece for its label.
				if (Math.hypot(b[0] - a[0], b[1] - a[1]) < textWidth(line.label, LINE_FONT) + 8) return [];
				const angle = (Math.atan2(b[1] - a[1], b[0] - a[0]) * 180) / Math.PI;
				const start = set.labelAt === 'start';
				const at = start ? a : b;
				return [{ key: `${s}-${l}`, a, b, angle, start, at, label: line.label, set }];
			})
		);
	});

	/** The path of `steps`, to the right end of the frame. */
	let stepPath = $derived.by(() => {
		if (innerW === 0 || steps.length === 0) return null;
		const [first, ...rest] = steps;
		const turns = rest.map((p) => `H${x.scale(p.x)}V${y.scale(p.y)}`);
		return `M${x.scale(first.x)},${y.scale(first.y)}${turns.join('')}H${innerW}`;
	});

	type Hit = { point: PlotPoint | NamedPoint; px: number; py: number; named: boolean };
	let hit = $state<Hit | null>(null);
	let mouse = $state({ x: 0, y: 0 });
	let containerEl = $state<HTMLDivElement | null>(null);

	/** The dot nearest the pointer within a finger's reach: a named one
	 *  first, then the page's own, then the others. */
	function hitAt(clientX: number, clientY: number) {
		if (!containerEl) return;
		const rect = containerEl.getBoundingClientRect();
		mouse = { x: clientX - rect.left, y: clientY - rect.top };
		const mx = mouse.x - left;
		const my = mouse.y - M.top;
		let best: Hit | null = null;
		let bestD = PICK_R2;
		const scan = (
			points: Pixel[] | null,
			raw: readonly (PlotPoint | NamedPoint)[],
			top?: boolean
		) => {
			for (let i = 0; i < raw.length; i++) {
				const p = raw[i] as PlotPoint;
				if (top !== undefined && p.top !== top) continue;
				const px = points ? points[i].px : x.scale(p.x);
				const py = points ? points[i].py : y.scale(p.y);
				const d = (mx - px) ** 2 + (my - py) ** 2;
				if (d < bestD) {
					bestD = d;
					best = { point: p, px, py, named: points !== null };
				}
			}
		};
		scan(named, data.named);
		if (best === null) scan(null, data.points, true);
		if (best === null) scan(null, data.points, false);
		hit = best;
	}

	const scrub = createScrub({ onScrub: hitAt, onEnd: () => (hit = null) });

	let hitName = $derived(hit?.point.name ?? null);
	let hitId = $derived(hit?.point.id ?? null);
	let tipRows = $derived(hit ? tooltipRows(config, hit.point) : []);

	/** A tap lands on the chart, not on a point's link. */
	function onclick(e: MouseEvent) {
		if (!hitId || (e.target as Element).closest('a')) return;
		targetClick(nav, target(hitId), hitName ?? '')(e);
	}
</script>

<div
	class="relative w-full touch-pan-y"
	bind:this={containerEl}
	bind:clientWidth={width}
	style:height="{height}px"
	onmousemove={(e) => hitAt(e.clientX, e.clientY)}
	onmouseleave={() => (hit = null)}
	{onclick}
	{...scrub}
	data-vaul-no-drag
	role="group"
	aria-label={ariaLabel}
>
	{#if width > 0}
		<!-- The axes read left to right in every language: they are scales, not
		     text. Their titles keep the direction of their own script. -->
		<div dir="ltr" class="absolute inset-0">
			{#if tint}
				<svg
					class="pointer-events-none absolute"
					style:left="{left}px"
					style:top="{M.top}px"
					width={innerW}
					height={innerH}
					aria-hidden="true"
				>
					<defs>
						<linearGradient
							id="{uid}-tint"
							gradientUnits="userSpaceOnUse"
							x1="0"
							y1={tint.y0}
							x2="0"
							y2={tint.y1}
						>
							{#each tint.stops as stop (stop.offset)}
								<stop offset={stop.offset} stop-color={stop.colour} />
							{/each}
						</linearGradient>
						<linearGradient
							id="{uid}-fade"
							gradientUnits="userSpaceOnUse"
							x1={tint.faint}
							y1="0"
							x2={tint.bright}
							y2="0"
						>
							<stop offset="0" class="fade-stop" stop-opacity={TINT.fade} />
							<stop offset="1" class="fade-stop" stop-opacity="0" />
						</linearGradient>
					</defs>
					<rect width={innerW} height={innerH} fill="url(#{uid}-tint)" opacity={TINT.opacity} />
					<rect width={innerW} height={innerH} fill="url(#{uid}-fade)" />
				</svg>
			{/if}
			<canvas
				bind:this={canvas}
				class={['pointer-events-none absolute', !config.fine && !tint && 'bg-muted/10']}
				style:left="{left}px"
				style:top="{M.top}px"
				style:width="{innerW}px"
				style:height="{innerH}px"
			></canvas>
			<svg {width} {height} viewBox="0 0 {width} {height}" class="absolute inset-0">
				<g transform="translate({left},{M.top})">
					<rect width={innerW} height={innerH} fill="none" class="stroke-border" stroke-width="1" />
					{#if stepPath}
						<path
							d={stepPath}
							fill="none"
							class="stroke-muted-foreground/60 pointer-events-none"
							stroke-width="1.2"
						/>
					{/if}
					{#each drawnLines as line (line.key)}
						{@const style = LINE_STYLES[line.set.style]}
						<line
							x1={line.a[0]}
							y1={line.a[1]}
							x2={line.b[0]}
							y2={line.b[1]}
							class="stroke-muted-foreground/50 pointer-events-none"
							stroke-width={style.width}
							stroke-dasharray={style.dash}
							stroke-linecap={style.cap}
						/>
					{/each}
					<!-- Over every line, so no other line crosses a label. -->
					{#each drawnLines as line (line.key)}
						{#if line.label}
							<text
								transform="translate({line.at[0]},{line.at[1]}) rotate({line.angle})"
								x={line.start ? 4 : -4}
								y={-3}
								text-anchor={line.start ? 'start' : 'end'}
								class="line-label pointer-events-none"
							>
								{quantityIsolate(line.label)}
							</text>
						{/if}
					{/each}
					{#each named as s, i (s.id)}
						{@const r = s.own ? namedR + 1.5 : namedR}
						{@const label = s.labelled ? labels[labelled.indexOf(s)] : undefined}
						<a
							href={targetHref(appState, target(s.id), s.name)}
							onclick={targetClick(nav, target(s.id), s.name)}
							aria-label={s.name}
						>
							<circle
								cx={s.px}
								cy={s.py}
								r={hit?.named && hit.point === data.named[i] ? r + 1.5 : r}
								class="fill-foreground stroke-background"
								stroke-width="1.5"
							/>
							{#if label}
								<text
									x={label.x}
									y={label.y}
									text-anchor={label.anchor}
									dominant-baseline="central"
									class="point-label"
									style:font-weight={s.own ? 700 : undefined}
								>
									{s.name}
								</text>
							{/if}
						</a>
					{/each}
					<ScatterAxes
						{innerW}
						{innerH}
						marginLeft={left}
						marginBottom={M.bottom}
						xScale={x.scale}
						yScale={y.scale}
						xTicks={x.ticks}
						yTicks={y.ticks}
						formatTick={xFormat}
						formatYTick={yFormat}
						xLabel={quantityIsolate(config.x.label())}
						yLabel={quantityIsolate(config.y.label())}
					/>
					{#if hit && !hit.named}
						{#if hitId}
							<a
								href={targetHref(appState, target(hitId), hitName ?? '')}
								onclick={targetClick(nav, target(hitId), hitName ?? '')}
								aria-label={hitName ?? hitId}
							>
								<circle cx={hit.px} cy={hit.py} r={12} fill="transparent" />
							</a>
						{/if}
						<circle
							cx={hit.px}
							cy={hit.py}
							r={4}
							fill="none"
							class="stroke-foreground pointer-events-none"
							stroke-width="1"
						/>
					{/if}
				</g>
			</svg>
		</div>
	{/if}

	{#if hit}
		<div
			class="bg-foreground text-background pointer-events-none absolute z-50 -translate-y-full rounded-md px-2 py-1 text-xs shadow-md"
			style:left="{scatterTooltipLeft(mouse.x, width)}px"
			style:top="{mouse.y - 10}px"
			style:max-width="{SCATTER_TOOLTIP_MAX_W}px"
		>
			{#if hitName}
				<div class="font-semibold">{hitName}</div>
			{/if}
			{#each tipRows as [label, value] (label)}
				<div class="tabular-nums">
					<span class="text-background/70">{label}</span>
					{value}
				</div>
			{/each}
		</div>
	{/if}
</div>

<style>
	.fade-stop {
		stop-color: var(--color-background);
	}
	.point-label {
		font-size: 11px;
		font-weight: 500;
		fill: var(--color-foreground);
		paint-order: stroke;
		stroke: var(--color-background);
		stroke-width: 3px;
		stroke-linejoin: round;
	}
	.line-label {
		font-size: 10px;
		fill: var(--color-muted-foreground);
		paint-order: stroke;
		stroke: var(--color-background);
		stroke-width: 3px;
		stroke-linejoin: round;
	}
</style>
