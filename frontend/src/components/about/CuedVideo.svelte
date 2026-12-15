<!--
  One of the /about videos, with tiles under it for what is on screen and,
  beside them, what the map does there.
-->
<script lang="ts">
	import CrossRefCard from '../detail/sections/crossref/CrossRefCard.svelte';
	import { fade, fly } from 'svelte/transition';
	import { saidAt, type AboutVideo, type Cue } from '#lib/about/about-videos.svelte.ts';
	import { calloutCues, vttCue } from '#lib/about/callout-track.ts';

	interface Props {
		video: AboutVideo;
		/** Pauses when false. */
		shown: boolean;
	}

	let { video, shown }: Props = $props();

	// Browsers without AV1 skip to the H.264 copy.
	const AV1 = 'video/mp4; codecs="av01.0.09M.08"';
	const H264 = 'video/mp4; codecs="avc1.640020"';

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
	// The newest nearest the video.
	const said = $derived(saidAt(video, time).reverse());

	// The callouts again as a text track, for fullscreen, where the page's boxes
	// are not shown. Rebuilt as the figures they quote come in. Added from here,
	// not by a <track>: the CSP lets no blob: media load.
	let player = $state<HTMLVideoElement>();
	let duration = $state<number>();
	const cues = $derived(
		duration !== undefined && Number.isFinite(duration) ? calloutCues(video, duration) : []
	);
	let track = $state<TextTrack>();
	$effect(() => {
		if (player) track = player.addTextTrack('captions', 'Notes', 'en');
	});
	$effect(() => {
		const t = track;
		if (!t) return;
		const added = cues.map(vttCue);
		for (const cue of added) t.addCue(cue);
		return () => {
			for (const cue of added) t.removeCue(cue);
		};
	});

	let fullscreen = $state(false);
	$effect(() => {
		const v = player;
		if (!v) return;
		// Safari before 16.4 has only the prefixed names.
		const doc = document as Document & { webkitFullscreenElement?: Element | null };
		const sync = () =>
			(fullscreen = (document.fullscreenElement ?? doc.webkitFullscreenElement) === v);
		// iPhones have no element fullscreen: Safari takes the video alone.
		const begin = () => (fullscreen = true);
		const end = () => (fullscreen = false);
		document.addEventListener('fullscreenchange', sync);
		document.addEventListener('webkitfullscreenchange', sync);
		v.addEventListener('webkitbeginfullscreen', begin);
		v.addEventListener('webkitendfullscreen', end);
		return () => {
			document.removeEventListener('fullscreenchange', sync);
			document.removeEventListener('webkitfullscreenchange', sync);
			v.removeEventListener('webkitbeginfullscreen', begin);
			v.removeEventListener('webkitendfullscreen', end);
		};
	});
	// Hidden inline, where the boxes under the video say the same, even when the
	// player's own captions button turns it on; in fullscreen that button rules.
	$effect(() => {
		const t = track;
		if (!t) return;
		t.mode = fullscreen ? 'showing' : 'hidden';
		if (fullscreen) return;
		const keepHidden = () => {
			if (t.mode === 'showing') t.mode = 'hidden';
		};
		t.addEventListener('change', keepHidden);
		player?.textTracks.addEventListener('change', keepHidden);
		return () => {
			t.removeEventListener('change', keepHidden);
			player?.textTracks.removeEventListener('change', keepHidden);
		};
	});
</script>

<div class={shown ? undefined : 'hidden'}>
	<video
		class="aspect-video w-full rounded-md bg-black"
		controls
		playsinline
		preload="metadata"
		poster="/about/{video.file}-poster.webp"
		bind:this={player}
		bind:currentTime={time}
		bind:duration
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
