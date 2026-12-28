<script lang="ts">
	/** The spectrum from the shortest waves to the longest, with the bands that
	 *  a telescope sees filled in. */
	import type { LightBand } from '#lib/fetch/nomenclature/observatories.ts';
	import * as m from '#lib/paraglide/messages.js';

	interface Props {
		light: LightBand[];
	}
	let { light }: Props = $props();

	const BANDS: { label: () => string; band?: LightBand }[] = [
		{ label: m.telescope_light_gamma, band: 'gamma-ray' },
		{ label: m.telescope_light_x_ray },
		{ label: m.telescope_light_ultraviolet },
		{ label: m.telescope_light_visible, band: 'visible' },
		{ label: m.telescope_light_infrared, band: 'infrared' },
		{ label: m.telescope_light_microwave, band: 'millimetre' },
		{ label: m.telescope_light_radio, band: 'radio' }
	];
	let seen = $derived(new Set(light));
</script>

<div class="flex flex-col gap-1">
	<h3 class="text-sm font-medium">{m.telescope_light()}</h3>
	<div class="border-border/60 border-t"></div>
	<!-- Left to right in every language, as the axes of the charts. -->
	<ul dir="ltr" class="flex gap-px pt-2">
		{#each BANDS as { label, band } (label())}
			{@const on = band !== undefined && seen.has(band)}
			<li class="flex min-w-0 flex-auto flex-col items-center gap-1.5">
				<span class={['h-2.5 w-full', on ? 'bg-foreground/80' : 'bg-muted']}></span>
				<span
					class={['px-0.5 text-2xs', on ? 'text-foreground font-medium' : 'text-muted-foreground']}
				>
					{label()}{#if on}<span class="sr-only"> ✓</span>{/if}
				</span>
			</li>
		{/each}
	</ul>
</div>
