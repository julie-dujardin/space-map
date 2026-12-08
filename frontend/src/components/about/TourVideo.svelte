<!--
  The long tour, from Curiosity's arm to outside the Milky Way, with tiles
  under it for what is on screen.
-->
<script lang="ts">
	import CrossRefCard from '../detail/sections/crossref/CrossRefCard.svelte';
	import { bodyHref, featureHref, groupHref } from '#lib/state/page-href.ts';
	import { CAT_SOLAR_SYSTEM } from '#lib/fetch/groups/registry.ts';
	import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
	import { fetchFeatureDetail } from '#lib/fetch/nomenclature/details.ts';
	import { fetchGroupDetail } from '#lib/fetch/groups/details.ts';
	import { fade } from 'svelte/transition';
	import { heroImage } from '#lib/fetch/objects/galleries.ts';
	import { pickImageUrl } from '#lib/fetch/objects/images.ts';
	import type { ObjectImage } from '#lib/fetch/objects/object-data.ts';

	interface Cue {
		/** Seconds into the video it shows from and until. */
		from: number;
		to: number;
		name: string;
		label: string;
		href: string;
		hero: () => Promise<string | undefined>;
	}

	// Browsers without AV1 skip to the H.264 copy.
	const AV1 = 'video/mp4; codecs="av01.0.09M.08"';
	const H264 = 'video/mp4; codecs="avc1.640020"';

	const MARS = 'naif-499';

	type Span = [number, number];
	const END = Infinity;

	type Pictured = { images?: ObjectImage[]; galleries?: { images?: ObjectImage[] }[] };

	async function lead(detail: Promise<{ global?: Pictured | null }>) {
		const img = heroImage((await detail).global);
		return img ? pickImageUrl(img, 300) : undefined;
	}

	const body = ([from, to]: Span, id: string, name: string, label: string): Cue => ({
		from,
		to,
		name,
		label,
		href: bodyHref(id, name),
		hero: () => lead(fetchObjectDetail(id))
	});
	const feature = ([from, to]: Span, id: number, name: string, label: string): Cue => ({
		from,
		to,
		name,
		label,
		href: featureHref(MARS, id, name),
		hero: () => lead(fetchFeatureDetail(MARS, id))
	});
	const group = ([from, to]: Span, slug: string, name: string, label: string): Cue => ({
		from,
		to,
		name,
		label,
		href: groupHref(slug, name),
		hero: () => lead(fetchGroupDetail(slug))
	});

	// Read off the render of `tour` (scenarios/tour.ts), whose legs set these
	// times; a new render of it needs them checked again. What holds the others
	// comes first.
	const CUES: Cue[] = [
		body([0, 69], MARS, 'Mars', 'Planet'),
		feature([0, 22], 2071, 'Gale', 'Crater'),
		body([0, 22], 'probe-100265984', 'Curiosity', 'Rover'),
		feature([43, 51], 6288, 'Valles Marineris', 'Canyon system'),
		body([51, 69], 'naif-401', 'Phobos', 'Moon'),
		group([69, 85], 'class-MBA', 'Main belt', 'Asteroids'),
		body([77, 82], 'naif-2000001', 'Ceres', 'Dwarf planet'),
		body([85, 103], 'naif-699', 'Saturn', 'Planet'),
		body([92, 103], 'naif-618', 'Pan', 'Moon'),
		body([103, 121], 'naif-999', 'Pluto', 'Dwarf planet'),
		body([105, 115], 'naif-901', 'Charon', 'Moon'),
		body([105, 121], 'probe-104804352', 'New Horizons', 'Probe'),
		body([130, END], 'x-74489380', 'Milky Way', 'Galaxy'),
		group([121, 141], CAT_SOLAR_SYSTEM, 'Solar System', 'Planetary system')
	];

	// One fetch per cue, kept for when the video comes back to it.
	const heroes = new Map<Cue, Promise<string | undefined>>();
	function heroOf(cue: Cue): Promise<string | undefined> {
		let hero = heroes.get(cue);
		if (!hero) heroes.set(cue, (hero = cue.hero()));
		return hero;
	}

	let time = $state(0);
	const shown = $derived(CUES.filter((c) => c.from <= time && time < c.to));
</script>

<!-- Wider than the text column, up to the wide pages' width. -->
<figure class="relative left-1/2 mt-6 w-[min(100vw-3rem,80rem)] -translate-x-1/2">
	<video
		class="aspect-video w-full rounded-md bg-black"
		controls
		playsinline
		preload="metadata"
		poster="/about/tour-poster.webp"
		bind:currentTime={time}
	>
		<source src="/about/tour-av1.mp4" type={AV1} />
		<source src="/about/tour-h264.mp4" type={H264} />
	</video>
	<figcaption class="mt-3 flex h-20 gap-2">
		{#each shown as cue (cue)}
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
	</figcaption>
</figure>
