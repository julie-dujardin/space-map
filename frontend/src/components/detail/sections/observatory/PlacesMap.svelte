<script lang="ts">
	/** Where the places of one type stand, on the map of Earth. The Members tab
	 *  lists the same places for the keyboard. */
	import { getContext } from 'svelte';
	import { EARTH_ID } from '#lib/constants.ts';
	import { versionedUrl } from '#lib/fetch/data-base.ts';
	import {
		fetchBodyNomenclature,
		type NomenclatureFeature
	} from '#lib/fetch/nomenclature/fetch.ts';
	import type {
		ObservatoryIndex,
		ObservatoryPlace
	} from '#lib/fetch/nomenclature/observatories.ts';
	import * as m from '#lib/paraglide/messages.js';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusFeature } from '#lib/state/focusable.ts';
	import { targetClick, targetHref } from '#lib/state/focus-link.ts';

	interface Props {
		index: ObservatoryIndex;
		type: ObservatoryPlace['type'];
	}
	let { index, type }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusFeature = getContext<FocusFeature | undefined>('focusFeature');

	// Of Earth's four maps of the year, July to September: the least snow.
	const MAP = `/v1/textures/${EARTH_ID}/low_03.webp`;
	const W = 720;
	const H = W / 2;
	const DOT_R = 4;
	/** How far from a dot the pointer still means it. */
	const HIT_R = 12;

	let features = $state.raw<NomenclatureFeature[]>([]);
	$effect(() => {
		let live = true;
		fetchBodyNomenclature(EARTH_ID).then(
			(found) => {
				if (live) features = found;
			},
			(e: unknown) => console.warn('[observatories] no positions:', e)
		);
		return () => {
			live = false;
		};
	});
	let dots = $derived(
		features
			.filter((f) => index.places[f.featureId]?.type === type)
			.map((f) => ({
				id: String(f.featureId),
				name: f.name,
				x: ((((f.lon + 180) % 360) + 360) % 360) * (W / 360),
				y: (90 - f.lat) * (H / 180)
			}))
	);

	// Dots of close places overlap, so one link takes the nearest to the pointer.
	let nearId = $state<string>();
	let near = $derived(dots.find((d) => d.id === nearId));
	let link = $derived.by(() => {
		if (!near) return {};
		const target = { id: EARTH_ID, feature_id: near.id };
		return {
			href: targetHref(appState, target, near.name),
			onclick: targetClick({ appState, focusObject: undefined, focusFeature }, target, near.name)
		};
	});
	function pick(e: PointerEvent) {
		const box = (e.currentTarget as Element).getBoundingClientRect();
		const x = ((e.clientX - box.left) / box.width) * W;
		const y = ((e.clientY - box.top) / box.height) * H;
		let best = HIT_R;
		nearId = undefined;
		for (const d of dots) {
			const far = Math.hypot(d.x - x, d.y - y);
			if (far < best) [best, nearId] = [far, d.id];
		}
	}
</script>

<div
	class="border-border/60 bg-muted/30 relative aspect-[2/1] w-full overflow-hidden rounded-lg border"
>
	<img
		src={versionedUrl(MAP, 'textures')}
		alt=""
		decoding="async"
		class="absolute inset-0 size-full object-fill"
	/>
	<a
		{...link}
		onpointermove={pick}
		onpointerdown={pick}
		onpointerleave={(e) => {
			// A finger leaves before its click.
			if (e.pointerType === 'mouse') nearId = undefined;
		}}
		title={near?.name}
		aria-label={near?.name ?? m.observatory_map()}
		tabindex="-1"
		class="absolute inset-0"
	>
		<svg viewBox="0 0 {W} {H}" class="size-full" aria-hidden="true">
			{#each dots as dot (dot.id)}
				<circle
					cx={dot.x}
					cy={dot.y}
					r={DOT_R}
					class="fill-white stroke-black/60"
					stroke-width="1"
				/>
			{/each}
			{#if near}
				<circle cx={near.x} cy={near.y} r={DOT_R + 1} class="fill-primary stroke-white" />
			{/if}
		</svg>
	</a>
</div>
