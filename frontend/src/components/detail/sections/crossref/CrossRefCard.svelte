<script lang="ts">
	import type { Snippet } from 'svelte';

	interface Props {
		href?: string;
		onclick?: (e: MouseEvent) => void;
		/** Full name — shown as the tile title (the display text may be truncated). */
		title?: string;
		/** Hero image URL, or a promise resolving to one (fetched lazily). */
		hero?: string | Promise<string | undefined>;
		/** Custom background (e.g. a diagram), rendered instead of the hero image. */
		background?: Snippet;
		/** Compact text shown on the tile. */
		display: string;
		label: string;
		/** Extra classes — e.g. `col-span-2` to span a full grid row. */
		class?: string;
	}

	let {
		href,
		onclick,
		title,
		hero,
		background,
		display,
		label,
		class: className
	}: Props = $props();

	const TILE_CLASS =
		'border-border/60 bg-muted relative block h-20 overflow-hidden rounded-md border';
</script>

<!-- A tile with nowhere to go stays a tile: the name and the hero are worth
     showing, but an <a> without an href reads as a link to everything that
     inspects it and clicks as nothing. -->
{#if href}
	<a {href} {onclick} {title} class="{TILE_CLASS} {className}">{@render tile()}</a>
{:else}
	<div {title} class="{TILE_CLASS} {className}">{@render tile()}</div>
{/if}

{#snippet tile()}
	{#if background}
		<div class="absolute inset-0">{@render background()}</div>
	{:else}
		{#await Promise.resolve(hero) then src}
			{#if src}
				<img
					{src}
					alt=""
					loading="lazy"
					decoding="async"
					class="absolute inset-0 size-full object-cover"
				/>
			{/if}
		{:catch}
			<!-- The tile stands without its image. With no catch block a rejection
			     replaces the whole page with the error page. -->
		{/await}
	{/if}
	<div class="absolute inset-0 bg-gradient-to-t from-black/85 via-black/30 to-transparent"></div>
	<div class="absolute inset-x-0 bottom-0 flex flex-col gap-0.5 p-2.5">
		<span dir="auto" class="truncate text-sm font-semibold text-white">{display}</span>
		<span class="truncate text-2xs uppercase text-white/70">{label}</span>
	</div>
{/snippet}
