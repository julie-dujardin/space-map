<script lang="ts">
	import { getContext } from 'svelte';
	import type { ObjectImage } from '#lib/fetch/objects/object-data.ts';
	import { imageSrcset, smallestVariantUrl } from '#lib/fetch/objects/images.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import { imageHref } from '#lib/state/focus-link.ts';
	import { isModifiedClick } from '#lib/modified-click.ts';
	import type { StarChartPicture } from '#lib/fetch/objects/galleries.ts';
	import StarChart from './StarChart.svelte';

	interface Props {
		images: ObjectImage[];
		/** The chart of a figure, before the images. */
		chart?: StarChartPicture;
		alt: string;
		/** Gallery key the viewer indexes into — what `&gal=` carries. */
		gallery: string;
		/** How each tile is captioned; see `imageTitle`. */
		label: (image: ObjectImage) => string;
	}

	let { images, chart, alt, gallery, label }: Props = $props();

	const appState = getContext<AppState>('appState');

	function open(e: MouseEvent, i: number) {
		if (isModifiedClick(e)) return;
		e.preventDefault();
		appState.setImage(i, gallery);
	}
</script>

<div class="gallery">
	{#if chart}
		<!-- A tile among the others holds no names: the lines alone. -->
		<StarChart
			picture={chart}
			name={alt}
			labels={false}
			{gallery}
			class="mb-2 break-inside-avoid rounded-md"
		/>
	{/if}
	{#each images as image, i (image.file)}
		<a
			href={imageHref(appState, i, gallery)}
			class="tile"
			onclick={(e) => open(e, i)}
			style:aspect-ratio={image.width && image.height
				? `${image.width} / ${image.height}`
				: undefined}
		>
			<img
				src={smallestVariantUrl(image)}
				srcset={imageSrcset(image)}
				sizes="(min-width: 768px) 180px, 45vw"
				width={image.width}
				height={image.height}
				loading="lazy"
				decoding="async"
				alt={label(image) || alt}
				class="tile-img"
			/>
			<span class="tile-label">{label(image)}</span>
		</a>
	{/each}
</div>

<style>
	/* Column-based masonry, not `grid-template-rows: masonry` — unsupported in
	   Chrome (early 2026). Reading order goes column-major, fine for a small
	   drawer gallery. */
	.gallery {
		column-count: 2;
		column-gap: 0.5rem;
	}

	.tile {
		break-inside: avoid;
		display: block;
		width: 100%;
		margin-bottom: 0.5rem;
		padding: 0;
		border: 0;
		border-radius: 6px;
		background: rgba(0, 0, 0, 0.25);
		position: relative;
		overflow: hidden;
		cursor: pointer;
	}
	.tile:focus-visible {
		outline: 2px solid var(--color-ring);
		outline-offset: 2px;
	}

	.tile-img {
		display: block;
		width: 100%;
		height: 100%;
		object-fit: cover;
	}

	.tile-label {
		position: absolute;
		inset-inline: 0;
		bottom: 0;
		padding: 1.25rem 0.625rem 0.5rem;
		font-size: 0.75rem;
		line-height: 1.2;
		color: rgba(255, 255, 255, 0.95);
		text-align: start;
		background: linear-gradient(to top, rgba(0, 0, 0, 0.7) 0%, rgba(0, 0, 0, 0) 100%);
		pointer-events: none;
	}
</style>
