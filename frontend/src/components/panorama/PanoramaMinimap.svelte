<!--
  The traverse on a flat map of the body, bottom left of the viewer: driven
  path in white, the rest in grey, and a wedge for where the reader is looking.
  Small by default; the expand button grows it and opens the timeline. The
  host clips the corners: a caption can sit flush on top of the box.
-->
<script lang="ts">
	import { onMount, untrack } from 'svelte';
	import { fade } from 'svelte/transition';
	import Maximize2Icon from '@lucide/svelte/icons/maximize-2';
	import Minimize2Icon from '@lucide/svelte/icons/minimize-2';
	import * as m from '#lib/paraglide/messages.js';
	import type { PanoramaEntry } from '#lib/fetch/objects/object-data.ts';
	import { FlatMap } from '#lib/flatmap/flat-map.ts';
	import type { FlatMarker, FlatShape } from '#lib/flatmap/overlay.ts';
	import type { LayerCredit } from '#lib/flatmap/layers.ts';
	import { formatKm } from '#lib/format/distance.ts';
	import {
		hasExtent,
		hasHeading,
		lonLatOf,
		scaleBar,
		splitPath,
		traverseFrame,
		viewWedge
	} from '#lib/panorama/minimap.ts';

	interface Props {
		bodyId: string;
		/** The mission's panoramas in traverse order. */
		entries: readonly PanoramaEntry[];
		/** Where the reader stands. Without one the map is just the traverse:
		 *  no wedge, no marker. */
		current?: PanoramaEntry | null;
		/** Mean radius of the body, kilometres; sizes the scale bar. */
		radiusKm: number;
		/** The clock the path is split at. Everything is driven by default. */
		jd?: number;
		headingDeg?: number;
		fovDeg?: number;
		expanded?: boolean;
		/** Height to grow to when expanded, pixels; the box animates to it. */
		height?: number | null;
		/** Fill whatever box the caller gives, rather than sizing itself. The
		 *  scale bar comes along. */
		fill?: boolean;
		onToggle?: () => void;
		/** Who the map's layers are credited to, whenever that changes. */
		onCredits?: (credits: LayerCredit[]) => void;
		onPick?: (entry: PanoramaEntry) => void;
	}

	let {
		bodyId,
		entries,
		current = null,
		radiusKm,
		jd = Infinity,
		headingDeg = 0,
		fovDeg = 0,
		expanded = false,
		height = null,
		fill = false,
		onToggle,
		onCredits,
		onPick
	}: Props = $props();

	/** A traverse of a few hundred metres still gets a frame this wide. */
	const MIN_SPAN_DEG = 0.02;
	/** The frame of a record that never moved, where the map has no tiles. The
	 *  whole-body picture shows craters and mare edges at this span, and only
	 *  larger pixels in a tighter frame. */
	const POINT_SPAN_DEG = 8;
	/** How close a click must land to a panorama, in screen pixels. */
	const PICK_PX = 14;

	const stationary = $derived(!hasExtent(entries));
	/** The span that the box shows at one tile pixel for each of its pixels.
	 *  Null where the surface has no tiles. */
	let tileSpanDeg = $state<number | null>(null);
	const spanDeg = $derived(
		stationary
			? Math.min(Math.max(tileSpanDeg ?? POINT_SPAN_DEG, MIN_SPAN_DEG), POINT_SPAN_DEG)
			: MIN_SPAN_DEG
	);

	let container: HTMLElement;
	let map = $state<FlatMap | null>(null);
	/** The drawings, made once the map is up and moved from then on. */
	let drawn = $state.raw<{
		past: FlatShape;
		future: FlatShape;
		wedge?: FlatShape;
		here?: FlatMarker;
		place?: FlatMarker;
	} | null>(null);
	let scale = $state<{ px: number; label: string } | null>(null);

	onMount(() => {
		const flat = new FlatMap({
			body: bodyId,
			projection: 'orthographic',
			interactive: false,
			layers: { clouds: false, night: false }
		});
		flat.mount(container);
		flat.on('click', (at) => {
			if (!at || !(onPick || onToggle)) return;
			const here = flat.project(at.lon, at.lat);
			if (!here) return;
			let best: PanoramaEntry | null = null;
			let bestPx = PICK_PX;
			for (const entry of entries) {
				const px = flat.project(entry.lon, entry.lat);
				if (!px) continue;
				const d = Math.hypot(px[0] - here[0], px[1] - here[1]);
				if (d < bestPx) {
					best = entry;
					bestPx = d;
				}
			}
			if (best) onPick?.(best);
			else onToggle?.();
		});
		flat.once('ready', () => {
			map = flat;
			onCredits?.(flat.credits);
		});
		flat.on('layerschange', () => {
			onCredits?.(flat.credits);
			// Another map can have finer tiles, or none.
			if (stationary) frame();
		});
		flat.on('error', (error) => console.warn('Minimap:', error));
		void flat.load();
		// The box changes shape as the timeline opens and closes; the frame
		// follows it.
		const observer = new ResizeObserver(() => frame());
		observer.observe(container);
		return () => {
			observer.disconnect();
			flat.remove();
			map = null;
		};
	});

	/** Hold the whole traverse in the box, whatever the projection. */
	function frame(): void {
		if (!map) return;
		const { clientWidth: w, clientHeight: h } = container;
		if (!w || !h) return;
		const step = entries.length ? map.tileStepDeg(entries[0].lon, entries[0].lat) : null;
		tileSpanDeg = step === null ? null : step * Math.min(w, h);
		const box = traverseFrame(entries, spanDeg);
		map.setView({ zoom: 1, centerLon: box.centerLon, centerLat: box.centerLat });
		const a = map.project(box.centerLon - box.lonSpan / 2, box.centerLat - box.latSpan / 2);
		const b = map.project(box.centerLon + box.lonSpan / 2, box.centerLat + box.latSpan / 2);
		if (!a || !b) return;
		map.setView({ zoom: Math.min(w / Math.abs(b[0] - a[0]), h / Math.abs(b[1] - a[1])) });
		const up = map.project(box.centerLon, box.centerLat + 0.01);
		const at = map.project(box.centerLon, box.centerLat);
		const pxPerDeg = up && at ? Math.abs(up[1] - at[1]) / 0.01 : 0;
		if (!radiusKm || !pxPerDeg) {
			scale = null;
			return;
		}
		const bar = scaleBar((radiusKm * 1000 * Math.PI) / 180 / pxPerDeg, w / 3);
		scale = { px: bar.px, label: formatKm(bar.metres / 1000) };
	}

	$effect(() => {
		void entries;
		void radiusKm;
		frame();
	});

	$effect(() => {
		if (!map) return;
		const here = untrack(() => current);
		const d = {
			future: map.addPolyline({ points: [], color: '#9ca3af', widthPx: 2, opacity: 0.9 }),
			past: map.addPolyline({ points: [], color: '#ffffff', widthPx: 2 }),
			...(here
				? {
						wedge: map.addPolygon({
							points: [],
							color: '#facc15',
							widthPx: 1,
							opacity: 0.9,
							fill: '#facc15',
							fillOpacity: 0.3
						}),
						here: map.addMarker({ at: lonLatOf(here), className: 'panorama-minimap-here' })
					}
				: {}),
			// A stationary record draws no path, so without this its map would
			// be empty wherever there is no reader standing on it.
			...(!here && stationary && entries.length
				? {
						place: map.addMarker({
							at: lonLatOf(entries[0]),
							className: 'panorama-minimap-here'
						})
					}
				: {})
		};
		drawn = d;
		return () => {
			for (const shape of Object.values(d)) shape.remove();
			drawn = null;
		};
	});

	$effect(() => {
		if (!drawn) return;
		const { past, future } = splitPath(entries, jd);
		drawn.past.setPoints(past);
		drawn.future.setPoints(future);
	});

	/** How far the wedge reaches, in degrees of latitude: far past what a
	 *  camera sees, so it still reads at the scale of the whole traverse. */
	const reach = $derived(traverseFrame(entries, spanDeg).latSpan * 0.2);

	$effect(() => {
		if (!current) return;
		drawn?.wedge?.setPoints(
			hasHeading(current) ? viewWedge(current, headingDeg, fovDeg, reach) : []
		);
	});

	$effect(() => {
		if (current) drawn?.here?.setPosition(lonLatOf(current));
	});
</script>

<div
	class="relative overflow-hidden bg-black/40 backdrop-blur-sm {fill
		? 'size-full'
		: 'transition-[width,height] duration-250 ease-out motion-reduce:transition-none'}"
	style={fill
		? undefined
		: `width: ${expanded ? '20rem' : '11rem'}; height: ${expanded && height ? `${height}px` : '7rem'}`}
	role="img"
	aria-label={m.panorama_map_label()}
>
	<div
		bind:this={container}
		class="absolute inset-0 {onPick || onToggle ? 'cursor-pointer' : 'pointer-events-none'}"
	></div>
	<span
		class="pointer-events-none absolute top-1 start-1.5 text-2xs font-semibold text-white/70"
		aria-hidden="true">N ↑</span
	>
	{#if (expanded || fill) && scale}
		<div
			class="pointer-events-none absolute bottom-1.5 start-1.5 text-2xs leading-tight text-white/80"
			aria-hidden="true"
			transition:fade={{ duration: 150 }}
		>
			<div class="h-1.5 border-x border-b border-white/80" style="width: {scale.px}px"></div>
			{scale.label}
		</div>
	{/if}
	{#if onToggle}
		<button
			type="button"
			onclick={onToggle}
			class="absolute top-1 end-1 flex size-8 cursor-pointer items-center justify-center rounded bg-black/50 text-white hover:bg-black/70 md:size-6"
			aria-label={expanded ? m.panorama_map_collapse() : m.panorama_map_expand()}
			title={expanded ? m.panorama_map_collapse() : m.panorama_map_expand()}
			aria-expanded={expanded}
		>
			{#if expanded}
				<Minimize2Icon class="size-4 md:size-3.5" />
			{:else}
				<Maximize2Icon class="size-4 md:size-3.5" />
			{/if}
		</button>
	{/if}
</div>

<style>
	:global(.panorama-minimap-here) {
		width: 8px;
		height: 8px;
		border-radius: 9999px;
		background: #facc15;
		box-shadow: 0 0 0 1.5px #000;
	}
</style>
