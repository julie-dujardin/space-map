<!--
  The /about videos, one at a time. A video mounts when first shown and stays
  mounted, so it keeps its place when the reader comes back to it. `?video=`
  names the shown video by its file; the first video has no parameter.
-->
<script lang="ts">
	import ChevronLeft from '@lucide/svelte/icons/chevron-left';
	import ChevronRight from '@lucide/svelte/icons/chevron-right';
	import { page } from '$app/state';
	import { replaceState } from '$app/navigation';
	import { Button } from '#lib/components/ui/button/index.js';
	import { isModifiedClick } from '#lib/modified-click.ts';
	import CuedVideo from './CuedVideo.svelte';
	import { aboutVideos } from '#lib/about/about-videos.svelte.ts';
	import type { AboutFigures } from '#lib/about/about-figures.ts';

	interface Props {
		figures: AboutFigures | undefined;
	}

	let { figures }: Props = $props();

	const videos = aboutVideos(() => figures);
	// A switch writes the URL shallowly, so `page.url` keeps the loaded one.
	const url = $derived(page.shallow?.url ?? page.url);
	const current = $derived(
		Math.max(
			0,
			videos.findIndex((v) => v.file === url.searchParams.get('video'))
		)
	);
	const seen = $state<number[]>([]);
	$effect(() => {
		if (!seen.includes(current)) seen.push(current);
	});

	const href = (index: number) =>
		index === 0 ? url.pathname : `${url.pathname}?video=${videos[index].file}`;

	/** No history entry per switch: the back button leaves the page. */
	function show(e: MouseEvent, index: number) {
		if (isModifiedClick(e)) return;
		e.preventDefault();
		replaceState(href(index), {});
	}
</script>

<!-- Wider than the text column, up to the wide pages' width. -->
<figure class="relative left-1/2 mt-6 w-[min(100vw-3rem,80rem)] -translate-x-1/2">
	<figcaption class="mb-2 flex items-center gap-1">
		<Button
			variant="ghost"
			size="icon-sm"
			aria-label="Previous video"
			href={current > 0 ? href(current - 1) : undefined}
			disabled={current === 0}
			onclick={(e: MouseEvent) => show(e, current - 1)}
		>
			<ChevronLeft />
		</Button>
		<!-- Phones show the current title only. -->
		{#each videos as video, i (video.file)}
			<Button
				variant="ghost"
				size="sm"
				class={i === current
					? 'bg-muted text-foreground'
					: 'hidden text-muted-foreground sm:inline-flex'}
				aria-current={i === current}
				href={href(i)}
				onclick={(e: MouseEvent) => show(e, i)}
			>
				{video.title}
			</Button>
		{/each}
		<Button
			variant="ghost"
			size="icon-sm"
			aria-label="Next video"
			href={current < videos.length - 1 ? href(current + 1) : undefined}
			disabled={current === videos.length - 1}
			onclick={(e: MouseEvent) => show(e, current + 1)}
		>
			<ChevronRight />
		</Button>
	</figcaption>
	{#each videos as video, i (video.file)}
		{#if i === current || seen.includes(i)}
			<CuedVideo {video} shown={i === current} />
		{/if}
	{/each}
</figure>
