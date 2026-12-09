<!--
  One of the /about videos, with tiles under it for what is on screen and,
  beside them, what the map does there.
-->
<script lang="ts">
	import CrossRefCard from '../detail/sections/crossref/CrossRefCard.svelte';
	import { fade, fly } from 'svelte/transition';
	import type { AboutVideo, Cue } from '#lib/about/about-videos.svelte.ts';

	interface Props {
		video: AboutVideo;
		/** Pauses when false. */
		shown: boolean;
	}

	let { video, shown }: Props = $props();

	// Browsers without AV1 skip to the H.264 copy.
	const AV1 = 'video/mp4; codecs="av01.0.09M.08"';
	const H264 = 'video/mp4; codecs="avc1.640020"';

	const READ_SECONDS = 7;
	/** The callouts' times keep to it; past it the newest win. */
	const AT_ONCE = 2;

	// One fetch per cue, kept for when the video comes back to it.
	const heroes = new Map<Cue, Promise<string | undefined>>();
	function heroOf(cue: Cue): Promise<string | undefined> {
		let hero = heroes.get(cue);
		if (!hero) heroes.set(cue, (hero = cue.hero()));
		return hero;
	}

	let time = $state(0);
	let paused = $state(true);
	$effect(() => {
		if (!shown) paused = true;
	});

	const shownCues = $derived(video.cues.filter((c) => c.from <= time && time < c.to));
	const said = $derived(
		video.callouts
			.filter((c) => c.from <= time && time < (c.to ?? c.from + READ_SECONDS))
			.flatMap((callout) => {
				const text = callout.text(time);
				return text === undefined ? [] : [{ callout, text }];
			})
			.slice(-AT_ONCE)
			// The newest nearest the video.
			.reverse()
	);
</script>

<div class={shown ? undefined : 'hidden'}>
	<video
		class="aspect-video w-full rounded-md bg-black"
		controls
		playsinline
		preload="metadata"
		poster="/about/{video.file}-poster.webp"
		bind:currentTime={time}
		bind:paused
	>
		<source src="/about/{video.file}-av1.mp4" type={AV1} />
		<source src="/about/{video.file}-h264.mp4" type={H264} />
	</video>
	<div class="mt-3 flex flex-col gap-3 sm:flex-row sm:justify-between">
		<div class="flex h-20 gap-2">
			{#each shownCues as cue (cue)}
				<div class="w-56 min-w-0" in:fade={{ duration: 150 }}>
					<CrossRefCard
						href={cue.href}
						title={cue.name}
						hero={heroOf(cue)}
						display={cue.name}
						label={cue.label}
					/>
				</div>
			{/each}
		</div>
		<!-- Not a list: the page styles its lists as prose. -->
		<div class="flex flex-col gap-1.5 sm:items-end">
			<!-- Keyed by callout: a text that changes in place keeps its box. -->
			{#each said as { callout, text } (callout)}
				<div
					class="rounded-md border border-border/60 bg-muted px-3 py-1.5 text-sm text-foreground"
					in:fly={{ y: -6, duration: 200 }}
					out:fade={{ duration: 200 }}
				>
					{text}
				</div>
			{/each}
		</div>
	</div>
</div>
