<!--
  The long tour, from Curiosity's arm to outside the Milky Way, with tiles
  under it for what is on screen and, beside them, what the map does there.
-->
<script lang="ts">
	import CrossRefCard from '../detail/sections/crossref/CrossRefCard.svelte';
	import { bodyHref, featureHref, groupHref } from '#lib/state/page-href.ts';
	import { CAT_SOLAR_SYSTEM } from '#lib/fetch/groups/registry.ts';
	import { fetchObjectDetail } from '#lib/fetch/objects/object-data.ts';
	import { fetchFeatureDetail } from '#lib/fetch/nomenclature/details.ts';
	import { fetchGroupDetail } from '#lib/fetch/groups/details.ts';
	import { fade, fly } from 'svelte/transition';
	import { heroImage } from '#lib/fetch/objects/galleries.ts';
	import { pickImageUrl } from '#lib/fetch/objects/images.ts';
	import { shortCount, type AboutFigures } from '#lib/about/about-figures.ts';
	import type { ObjectImage } from '#lib/fetch/objects/object-data.ts';

	interface Props {
		figures: AboutFigures | undefined;
	}

	let { figures }: Props = $props();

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
	const VALLES_MARINERIS = 6288;
	// Wikidata has no depth for it; NASA: https://science.nasa.gov/mars/valles-marineris/
	const VALLES_MARINERIS_DEPTH_KM = 8;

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
		body([0, 66], MARS, 'Mars', 'Planet'),
		feature([0, 22], 2071, 'Gale', 'Crater'),
		body([0, 22], 'probe-100265984', 'Curiosity', 'Rover'),
		feature([42, 47], VALLES_MARINERIS, 'Valles Marineris', 'Canyon system'),
		body([47, 66], 'naif-401', 'Phobos', 'Moon'),
		group([68, 82], 'class-MBA', 'Main belt', 'Asteroids'),
		body([68, 73], 'spkid-20000004', '4 Vesta', 'Asteroid'),
		body([68, 79], 'naif-2000001', 'Ceres', 'Dwarf planet'),
		body([82, 100], 'naif-699', 'Saturn', 'Planet'),
		body([89, 100], 'naif-618', 'Pan', 'Moon'),
		body([100, 118], 'naif-999', 'Pluto', 'Dwarf planet'),
		body([102, 112], 'naif-901', 'Charon', 'Moon'),
		body([102, 118], 'probe-104804352', 'New Horizons', 'Probe'),
		body([134, END], 'x-74489380', 'Milky Way', 'Galaxy'),
		group([118, 139], CAT_SOLAR_SYSTEM, 'Solar System', 'Planetary system')
	];

	// One fetch per cue, kept for when the video comes back to it.
	const heroes = new Map<Cue, Promise<string | undefined>>();
	function heroOf(cue: Cue): Promise<string | undefined> {
		let hero = heroes.get(cue);
		if (!hero) heroes.set(cue, (hero = cue.hero()));
		return hero;
	}

	const SATURN = 'naif-699';
	let saturnMoons = $state<number>();
	fetchObjectDetail(SATURN).then((d) => (saturnMoons = d.global?.moon_count));

	let canyonWidth = $state<number>();
	fetchFeatureDetail(MARS, VALLES_MARINERIS).then(
		({ global }) => (canyonWidth = global?.wikidata?.width?.value)
	);

	interface Callout {
		from: number;
		/** Long enough to read when left out. */
		to?: number;
		/** Undefined until the figures it quotes are in. */
		text: () => string | undefined;
	}

	const READ_SECONDS = 7;
	/** The times above keep to it; past it the newest win. */
	const AT_ONCE = 2;
	const n = (value: number | undefined) => (value === undefined ? undefined : shortCount(value));
	const m = (value: number | undefined) =>
		value === undefined ? undefined : String(Number(value.toPrecision(2)));
	const quote = (parts: TemplateStringsArray, ...values: (string | undefined)[]) =>
		values.every((v) => v !== undefined)
			? parts.reduce((out, part, i) => out + values[i - 1] + part)
			: undefined;
	const km = (value: number | undefined) => value?.toLocaleString('en');
	const plain = (text: string) => () => text;

	// Times are the video's, as for the tiles. A callout starts a second after
	// the one it replaces, or the fading one makes a third for a moment.
	const CALLOUTS: Callout[] = [
		{ from: 3.5, text: () => quote`${n(figures?.craftModels)} spacecraft 3D models` },
		{
			from: 3.5,
			text: () => quote`Historical positions for ${n(figures?.spacecraft)} spacecraft`
		},
		{
			from: 11.5,
			text: () =>
				quote`Imagery for landing sites: up to ${m(figures?.siteColourM)}m per pixel (color), ${m(figures?.siteHeightM)}m per pixel (height)`
		},
		{ from: 16, text: plain('Data-driven atmospheric rendering') },
		{ from: 21, to: 27, text: plain('Terrain self-shadowing') },
		{ from: 24, to: 28, text: plain('Smooth blend of imagery from ground level to space') },
		{
			from: 28,
			to: 34,
			text: () =>
				quote`${m(figures?.marsDetailM)}m per pixel global Mars texture (MRO CTX) with level-of-detail streaming`
		},
		{ from: 29, to: 37, text: plain('Surface feature names from IAU') },
		{ from: 35, to: 47, text: plain('System-scale lighting with sunsets, eclipses, and more') },
		{
			from: 42,
			to: 48,
			text: () =>
				quote`Valles Marineris: one of the largest canyons in the solar system. Up to ${km(VALLES_MARINERIS_DEPTH_KM)}km deep, ${km(canyonWidth)}km across`
		},
		{ from: 54, text: plain("Mars's red light shines onto Phobos's night side") },
		{
			from: 57,
			text: () => quote`3D models for ${n(figures?.shapedBodies)} moons, asteroids, and comets`
		},
		{
			from: 68,
			text: () =>
				quote`${n(figures && figures.asteroids + figures.comets)} asteroids and comets, all clickable and drawn in real time along their orbit`
		},
		{
			from: 83,
			text: () =>
				quote`${n(figures?.moons)} moons in the solar system, including ${n(saturnMoons)} orbiting Saturn`
		},
		{
			from: 85,
			text: () => quote`${n(figures?.ringedWorlds)} ring systems in the solar system`
		},
		{
			from: 91,
			to: 96,
			text: plain("Ringshine on Saturn's night side, ring shadows on the day side")
		},
		{ from: 94, text: plain("Saturn's moon Pan orbiting inside a gap in the rings") },
		{ from: 103, text: plain("New Horizons' 2015 Pluto flyby") },
		{ from: 113, to: 118, text: plain("Pluto's very faint atmosphere") },
		{
			from: 119,
			text: () =>
				quote`${n(figures?.solarObjects)} objects in the solar system, in one continuous zoom`
		},
		{
			from: 129,
			to: 139,
			text: plain(
				'The edge of the solar system: Kuiper Belt, Pioneers, Voyagers, non-periodic comets'
			)
		},
		{
			from: 140,
			text: () => quote`${n(figures?.stars)} stars from Gaia DR4 & Hipparcos: also all clickable`
		},
		{
			from: 144,
			text: () =>
				quote`${n(figures && figures.starSystems + figures.starClusters)} star systems & star clusters`
		},
		{ from: 148, text: () => quote`${n(figures?.nebulae)} dust clouds & nebulae` },
		{ from: 155, to: Infinity, text: plain('Volumetric 3D model of the Milky Way') }
	];

	let time = $state(0);
	const shown = $derived(CUES.filter((c) => c.from <= time && time < c.to));
	const said = $derived(
		CALLOUTS.filter((c) => c.from <= time && time < (c.to ?? c.from + READ_SECONDS))
			.flatMap((c) => c.text() ?? [])
			.slice(-AT_ONCE)
			// The newest nearest the video.
			.reverse()
	);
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
	<figcaption class="mt-3 flex flex-col gap-3 sm:flex-row sm:justify-between">
		<div class="flex h-20 gap-2">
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
		</div>
		<!-- Not a list: the page styles its lists as prose. -->
		<div class="flex flex-col gap-1.5 sm:items-end">
			{#each said as text (text)}
				<div
					class="rounded-md border border-border/60 bg-muted px-3 py-1.5 text-sm text-foreground"
					in:fly={{ y: -6, duration: 200 }}
					out:fade={{ duration: 200 }}
				>
					{text}
				</div>
			{/each}
		</div>
	</figcaption>
</figure>
