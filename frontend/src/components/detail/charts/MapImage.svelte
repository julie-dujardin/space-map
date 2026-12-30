<script lang="ts">
	/** A body's map picture. A greyscale one gets the measured hue of its ground,
	 *  as the globe and the flat map give it. A coloured one keeps its colours. */

	import { mapGain } from '#lib/scene/objects/body/texture-tint.ts';

	interface Props {
		url: string;
		/** The measured colour of the ground. */
		colour?: string;
		onerror: () => void;
		class?: string;
	}
	let { url, colour, onerror, class: className }: Props = $props();

	const id = $props.id();
	// A new object per load, so that a new picture in the same element counts.
	let loaded = $state.raw<{ picture: HTMLImageElement }>();
	let gain = $derived(loaded && mapGain(loaded.picture, colour));
</script>

{#if gain}
	<svg class="absolute size-0" aria-hidden="true">
		<filter {id} x="0" y="0" width="1" height="1" color-interpolation-filters="sRGB">
			<feComponentTransfer>
				<feFuncR type="linear" slope={gain[0]} />
				<feFuncG type="linear" slope={gain[1]} />
				<feFuncB type="linear" slope={gain[2]} />
			</feComponentTransfer>
		</filter>
	</svg>
{/if}
<!-- `crossorigin` lets the tint read the pixels. -->
<img
	src={url}
	alt=""
	crossorigin="anonymous"
	loading="lazy"
	decoding="async"
	onload={(e) => (loaded = { picture: e.currentTarget as HTMLImageElement })}
	{onerror}
	class={className}
	style:filter={gain && `url(#${id})`}
/>
