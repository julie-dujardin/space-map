<script lang="ts">
	/** A body's global map, filling the frame with nothing drawn on it — the tile
	 *  backdrop for the Surface tab, which opens on the same texture under its
	 *  chart grid. */

	import { textureFrameForJd, textureUrlFor } from '#lib/scene/objects/body/textures.ts';
	import MapImage from './MapImage.svelte';
	import type { SimClock } from '#lib/scene/state/clock.svelte.ts';

	interface Props {
		bodyId: string;
		/** Number of seasonal frames of the map; absent for a still one. */
		frames?: number;
		/** The measured colour of the ground. */
		colour?: string;
		clock: SimClock;
	}
	let { bodyId, frames, colour, clock }: Props = $props();

	let failed = $state(false);
	let mapUrl = $derived(textureUrlFor(bodyId, 'low', textureFrameForJd(clock.jd, frames)));
	$effect(() => {
		void mapUrl;
		failed = false;
	});
</script>

<div class="size-full bg-[#05070e]">
	{#if !failed}
		<!-- Cropped rather than fitted: the tile is wider than the 2:1 map, and
		     letterboxing a texture reads as a missing picture. -->
		<MapImage
			url={mapUrl}
			{colour}
			onerror={() => (failed = true)}
			class="size-full object-cover"
		/>
	{/if}
</div>
