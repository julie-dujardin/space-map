<script lang="ts">
	// The active tab's hero, rendered above the tab bar in both frames, so the
	// tabs read as sub-navigation under it.
	import { getContext, type Snippet } from 'svelte';
	import HeroSkeleton from '../frame/skeleton/HeroSkeleton.svelte';
	import ObjectHeader from '../frame/ObjectHeader.svelte';
	import SurfaceHero from '../sections/SurfaceHero.svelte';
	import PlacesMap from '../sections/observatory/PlacesMap.svelte';
	import { OBSERVATORY_TYPE_SLUGS } from '#lib/format/feature-type.ts';
	import PanoramaMinimap from '../../panorama/PanoramaMinimap.svelte';
	import GalleryHero from '../sections/GalleryHero.svelte';
	import StarChart from '../frame/StarChart.svelte';
	import BodyLineup from '../charts/BodyLineup.svelte';
	import SolarSystemMap from '../charts/SolarSystemMap.svelte';
	import PlanetarySystemMap from '../charts/PlanetarySystemMap.svelte';
	import {
		groupTypeLabel,
		labelType,
		organizationRoleLabel,
		satelliteCategoryLabel
	} from '#lib/format/group.ts';
	import {
		ATMOSPHERE_GALLERY,
		EXOPLANETS_GALLERY,
		MAIN_GALLERY,
		RINGS_GALLERY
	} from '#lib/fetch/objects/galleries.ts';
	import { groundColour } from '#lib/fetch/objects/object-data.ts';
	import { imageHref, tabHref } from '#lib/state/focus-link.ts';
	import type { CategoryConfig } from '#lib/state/category-config.ts';
	import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
	import type { PositionedBody } from '#lib/types/objects.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { DrawerTab } from '#lib/state/view.ts';
	import type { DetailLoad } from '../state/detail-load.svelte';
	import type { GalleryState } from '../state/gallery-state.svelte';
	import type { SurfaceState } from '../state/surface-state.svelte';
	import type { TraverseState } from '../state/traverse-state.svelte';
	import type { LineupHero } from '../charts/lineup-hero.svelte';
	import type { PlanetarySystemState } from '../charts/planetary-system.svelte';
	import * as m from '#lib/paraglide/messages.js';

	interface Props {
		body: PositionedBody | null;
		clock: SimClock;
		cat: CategoryConfig;
		fallbackName: string;
		activeTab: DrawerTab;
		load: DetailLoad;
		gallery: GalleryState;
		surface: SurfaceState;
		traverse: TraverseState;
		lineup: LineupHero;
		planetarySystem: PlanetarySystemState;
		/** Badges of a page that has no detail bundle to read them from. */
		badges?: string[];
	}

	let {
		body,
		clock,
		cat,
		fallbackName,
		activeTab,
		load,
		gallery,
		surface,
		traverse,
		lineup,
		planetarySystem,
		badges
	}: Props = $props();

	const appState = getContext<AppState>('appState');

	let data = $derived(load.data);
	/** The type of place that a page of observatories or telescopes lists. */
	let placesType = $derived(
		load.observatories && OBSERVATORY_TYPE_SLUGS[load.groupDetail?.global?.slug ?? '']
	);
	let starChart = $derived(load.groupDetail?.global?.star_chart);
	/** Wide enough for names beside the stars, and no taller than the drawer is wide. */
	const HERO_CHART = { minAspect: 1, maxAspect: 1.6, class: 'rounded-md' };
	let ringImages = $derived(data?.global?.ring_images);
	let groupHeaderBadges = $derived.by(() => {
		const g = load.groupDetail?.global;
		if (!g) return undefined;
		const out: string[] = [groupTypeLabel(labelType(g), g.slug)];
		for (const role of g.roles ?? []) out.push(organizationRoleLabel(role));
		for (const c of g.categories ?? []) out.push(satelliteCategoryLabel(c));
		return out;
	});

	// One hero per tab, keyed so a new tab has to say whether it has one.
	// Undefined where this object gives the tab nothing to draw. Overview's
	// loading skeleton stands outside the table: it replaces the hero rather
	// than being one.
	let heroes = $derived<Record<DrawerTab, Snippet | undefined>>({
		overview: load.loadError ? undefined : objectHeaderHero,
		'solar-system': lineup.solarLineup ? solarLineupHero : undefined,
		exoplanets: lineup.exoplanetsLineup
			? exoplanetsLineupHero
			: gallery.exoplanetsGallery
				? exoplanetsHero
				: undefined,
		targets: undefined,
		// A comet has no map to draw a traverse on, and the panel below it
		// already pictures the panoramas.
		traverse: traverse.traverse?.hasMap ? traverseHero : undefined,
		images: undefined,
		features: body && surface.showSurfaceHero ? surfaceQuadHero : undefined,
		structure: gallery.atmosphereGallery ? atmosphereHero : undefined,
		rings: ringImages?.length ? ringGalleryHero : undefined,
		members: lineup.isMoonLineup
			? lineupHeroSnippet
			: lineup.membersLineup
				? membersLineupHero
				: undefined,
		fragments: undefined,
		probes: lineup.probeLineup ? probeLineupHero : undefined
	});
	let hero = $derived(heroes[activeTab]);
</script>

{#snippet lineupHeroSnippet()}
	{#if lineup.hero}
		<BodyLineup
			bodies={lineup.hero.bodies}
			ariaLabel={lineup.hero.ariaLabel}
			perPage={lineup.hero.perPage}
			bandRatio={lineup.hero.bandRatio}
			compare={lineup.hero.compare ?? true}
			align={lineup.hero.align}
		/>
	{/if}
{/snippet}

{#snippet solarSystemMapSnippet()}
	<SolarSystemMap ariaLabel={fallbackName} />
{/snippet}

{#snippet planetarySystemMapSnippet()}
	{#if planetarySystem.isSystemPage && planetarySystem.system}
		<PlanetarySystemMap system={planetarySystem.system} ariaLabel={fallbackName} />
	{/if}
{/snippet}

<!-- A figure of a sky culture is its stars: the chart goes before any picture of it. -->
{#snippet starChartSnippet()}
	{#if starChart}
		<StarChart
			picture={starChart}
			name={data?.localized?.name ?? fallbackName}
			gallery={MAIN_GALLERY}
			{...HERO_CHART}
		/>
	{/if}
{/snippet}

{#snippet placesMapSnippet()}
	{#if load.observatories && placesType}
		<PlacesMap index={load.observatories} type={placesType} />
	{/if}
{/snippet}

{#snippet objectHeaderHero()}
	<ObjectHeader
		global={data?.global ?? null}
		localized={data?.localized ?? null}
		images={gallery.ownImages}
		{fallbackName}
		leadingBadges={groupHeaderBadges ??
			badges ??
			(planetarySystem.isSystemPage ? [m.satellite_system_badge()] : undefined)}
		hero={cat.solarSystem
			? solarSystemMapSnippet
			: planetarySystem.isSystemPage && planetarySystem.system
				? planetarySystemMapSnippet
				: lineup.hero && !lineup.isMoonLineup
					? lineupHeroSnippet
					: starChart
						? starChartSnippet
						: placesType
							? placesMapSnippet
							: undefined}
		galleryHref={imageHref(appState, 0, MAIN_GALLERY)}
		onShowGallery={() => appState.setImage(0, MAIN_GALLERY)}
		listHref={tabHref(appState, 'images')}
		onShowList={() => appState.setTab('images')}
		imageCount={gallery.imageTotal}
	/>
{/snippet}

<!-- The whole ground track on a map of the body, above the panoramas picked
     off it. No marker: the tab is the traverse, not a place on it. -->
{#snippet traverseHero()}
	{#if traverse.traverse}
		<div class="relative aspect-[16/9] w-full overflow-hidden rounded-lg">
			<PanoramaMinimap
				fill
				bodyId={traverse.traverse.bodyId}
				entries={traverse.traverse.entries}
				radiusKm={traverse.traverse.radiusKm}
			/>
		</div>
	{/if}
{/snippet}

<!-- The quadrangle map is the Features tab's hero: picking a chart filters the
     list below it. -->
{#snippet surfaceQuadHero()}
	{#if body}
		<SurfaceHero
			bodyId={body.data.id}
			frames={data?.global?.texture?.frames}
			colour={groundColour(data?.global)}
			{clock}
			quads={surface.quadrangles ?? []}
			selected={surface.selectedQuad}
			onselect={(code) => appState.setQuad(code)}
			markedFeatureId={surface.hoveredFeatureId}
		/>
	{/if}
{/snippet}

<!-- One picture of the ring system, above the chart that anatomises it. -->
{#snippet ringGalleryHero()}
	{#if ringImages?.length}
		<GalleryHero
			images={ringImages}
			alt={data?.localized?.ring_system?.name ?? m.tab_rings()}
			gallery={RINGS_GALLERY}
		/>
	{/if}
{/snippet}

{#snippet exoplanetsHero()}
	{#if gallery.exoplanetsGallery}
		<GalleryHero
			images={gallery.exoplanetsGallery.images}
			alt={m.tab_exoplanets()}
			gallery={EXOPLANETS_GALLERY}
		/>
	{/if}
{/snippet}

<!-- The atmosphere as photographed, above the same atmosphere as a profile. -->
{#snippet atmosphereHero()}
	{#if gallery.atmosphereGallery}
		<GalleryHero
			images={gallery.atmosphereGallery.images}
			alt={m.atmosphere()}
			gallery={ATMOSPHERE_GALLERY}
		/>
	{/if}
{/snippet}

<!-- The Solar System's planets to scale, above what the tab says of them. -->
{#snippet solarLineupHero()}
	{#if lineup.solarLineup}
		<BodyLineup
			bodies={lineup.solarLineup.bodies}
			ariaLabel={lineup.solarLineup.ariaLabel}
			perPage={lineup.solarLineup.perPage}
			compare
		/>
	{/if}
{/snippet}

<!-- The listed exoplanets with a map, to scale. -->
{#snippet exoplanetsLineupHero()}
	{#if lineup.exoplanetsLineup}
		<BodyLineup
			bodies={lineup.exoplanetsLineup.bodies}
			ariaLabel={lineup.exoplanetsLineup.ariaLabel}
			perPage={lineup.exoplanetsLineup.perPage}
			compare
		/>
	{/if}
{/snippet}

<!-- The craft that went there, to scale against each other, above the list
     that dates each visit. -->
{#snippet probeLineupHero()}
	{#if lineup.probeLineup}
		<BodyLineup
			bodies={lineup.probeLineup.bodies}
			ariaLabel={lineup.probeLineup.ariaLabel}
			perPage={lineup.probeLineup.perPage}
			compare
		/>
	{/if}
{/snippet}

<!-- The members drawn to scale, above the list that names them. Its
     imagery/size credits ride at the foot of the panel, where they render. -->
{#snippet membersLineupHero()}
	{#if lineup.membersLineup}
		<BodyLineup
			bodies={lineup.membersLineup.bodies}
			ariaLabel={lineup.membersLineup.ariaLabel}
			perPage={lineup.membersLineup.perPage}
			bandRatio={lineup.membersLineup.bandRatio}
			compare={lineup.membersLineup.compare ?? true}
		/>
	{/if}
{/snippet}

{#if activeTab === 'overview' && load.loading}
	<HeroSkeleton />
{:else if hero}
	<div class="px-4 pt-1 pb-3">{@render hero()}</div>
{/if}
