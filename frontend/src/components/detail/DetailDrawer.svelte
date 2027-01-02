<script lang="ts">
	import { getContext, untrack, type Snippet } from 'svelte';
	import { MediaQuery } from 'svelte/reactivity';
	import { Button } from '#lib/components/ui/button/index.js';
	import { ScrollArea } from '#lib/components/ui/scroll-area/index.js';
	import { isDiscless, ObjectType } from '#lib/types/objects.ts';
	import * as Tabs from '#lib/components/ui/tabs/index.js';
	import XIcon from '@lucide/svelte/icons/x';
	import Share2Icon from '@lucide/svelte/icons/share-2';
	import { ZoomInIcon, ZoomOutIcon } from '@lucide/svelte';
	import { shareUrl } from '#lib/share.ts';
	import type { ContextManager } from '#lib/scene/state/context-manager.svelte.ts';
	import type { SimClock } from '#lib/scene/state/clock.svelte.ts';
	import { minCameraDistance } from '#lib/scene/visibility/camera-limits.ts';
	import RingStripBar from './charts/RingStripBar.svelte';
	import AtmosphereBandBar from './charts/AtmosphereBandBar.svelte';
	import MoonDiscRow from './charts/MoonDiscRow.svelte';
	import SurfaceMapBar from './charts/SurfaceMapBar.svelte';
	import MobileSheet from './frame/MobileSheet.svelte';
	import { MD_UP } from '#lib/breakpoint.ts';
	import { topSnapPx } from '#lib/drawer.ts';
	import { DetailLoad } from './state/detail-load.svelte';
	import TabsBar from './frame/TabsBar.svelte';
	import ActiveHero from './panels/ActiveHero.svelte';
	import { SurfaceState } from './state/surface-state.svelte';
	import { TraverseState } from './state/traverse-state.svelte';
	import { GalleryState } from './state/gallery-state.svelte';
	import OverviewPanel from './panels/OverviewPanel.svelte';
	import ObjectActions from './panels/overview/ObjectActions.svelte';
	import MembersPanel from './panels/MembersPanel.svelte';
	import SolarSystemPanel from './panels/SolarSystemPanel.svelte';
	import ExoplanetsPanel from './panels/ExoplanetsPanel.svelte';
	import FeaturesPanel from './panels/FeaturesPanel.svelte';
	import RingsPanel from './panels/RingsPanel.svelte';
	import StructurePanel from './panels/StructurePanel.svelte';
	import TargetsPanel from './panels/TargetsPanel.svelte';
	import TraversePanel from './panels/TraversePanel.svelte';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { DrawerTab } from '#lib/state/view.ts';
	import {
		type Focusable,
		focusableFallbackName,
		focusableKey,
		type FocusFeature,
		type FocusObject,
		viewPageKey
	} from '#lib/state/focusable.ts';
	import DrawerTitle from './frame/DrawerTitle.svelte';
	import TravelButton from './travel/TravelButton.svelte';
	import LaunchSiteButton from './travel/LaunchSiteButton.svelte';
	import OrbitZoneButton from './travel/OrbitZoneButton.svelte';
	import { isLaunchSiteSlug } from '#lib/travel/launch-pad.ts';
	import { orbitZoneTarget } from '#lib/travel/orbit-zone-target.ts';
	import {
		parentCrumb,
		type Crumb,
		type GalaxyPage,
		type SitePage
	} from '#lib/state/breadcrumb.ts';
	import { creditWorks } from '#lib/credits/credit-works.ts';
	import { groundColour } from '#lib/fetch/objects/object-data.ts';
	import { fetchHomeGalaxy } from '#lib/state/home-galaxy.ts';
	import { figureKey, type GroupType } from '#lib/fetch/groups/registry.ts';
	import ImageViewer from '../image-viewer/ImageViewer.svelte';
	import ImagesPanel from './frame/ImagesPanel.svelte';
	import {
		ATMOSPHERE_GALLERY,
		FEATURES_GALLERY,
		MOONS_GALLERY,
		RINGS_GALLERY
	} from '#lib/fetch/objects/galleries.ts';
	import MemberList from './members/MemberList.svelte';
	import TopicSummary from './sections/kit/TopicSummary.svelte';
	import SourcesFooter from './sections/SourcesFooter.svelte';
	import { promoteTabs, structureTabPresent, tabList, type TabTable } from './tab-visibility';
	import * as m from '#lib/paraglide/messages.js';
	import { categoryConfig } from '#lib/state/category-config.ts';
	import { LineupHero } from './charts/lineup-hero.svelte';
	import { PlanetarySystemState } from './charts/planetary-system.svelte';
	import { StarSystemLoad } from './state/star-system.svelte';
	import { StarInteriorLoad } from './state/star-interior.svelte';
	import { isGalaxy } from '#lib/fetch/extrasolar/galaxies.ts';
	import { isNebula } from '#lib/fetch/extrasolar/nebulae.ts';
	import { MembersState } from './state/members-state.svelte';
	import { buildLineup, geometryFromMember } from './charts/lineup';
	import { TELESCOPE_TYPE } from '#lib/format/feature-type.ts';
	import { starClassLabel } from '#lib/format/star.ts';
	import { planetBadges } from './sections/planet/planet-rows';

	interface Props {
		focusable: Focusable;
		clock: SimClock;
		onClose: () => void;
		/** Frame the object, and pull back out to its system. Absent where the
		 *  panel stands on a page with no camera to move — the comparison's
		 *  maximized object, which offers the map as a link instead. */
		onMaximize?: () => void;
		onMinimize?: () => void;
		/** Whether the camera frames the object, where its distance to the body
		 *  it orbits cannot tell: a landed probe or a feature, which stand on
		 *  their host's ground. Read from that distance when left out. */
		framed?: boolean;
		/** The map's own page for this object, shown at the top of the overview
		 *  when the panel is open somewhere that is not the map. */
		mapHref?: string;
		onSheetResize?: (heightDvh: number) => void;
		// The mobile drawer portals out of <main>, so the parent's background-inert
		// can't reach it; it inerts itself behind the expanded mobile search.
		inert?: boolean;
		/** The placeholder frame is already standing where the sheet opens, so the
		 *  sheet takes its place instead of sliding in over it. */
		inPlace?: boolean;
	}

	let {
		focusable,
		clock,
		onClose,
		onMaximize,
		onMinimize,
		framed,
		mapHref,
		onSheetResize,
		inert = false,
		inPlace = false
	}: Props = $props();

	// A star or a planet of another system has no bundle. Its records stand in for one.
	let star = $derived(focusable.kind === 'star' ? focusable.record : null);
	let planet = $derived(focusable.kind === 'planet' ? focusable.anchor : null);
	let body = $derived(
		focusable.kind === 'group' || focusable.kind === 'star' || focusable.kind === 'planet'
			? null
			: focusable.body
	);
	let feature = $derived(focusable.kind === 'feature' ? focusable.feature : null);
	/** The physical object of the panel, whatever its kind: what its actions act on. */
	let objectBody = $derived(focusable.kind === 'group' ? null : focusable.body);
	let isFeatureMode = $derived(focusable.kind === 'feature');
	let isGroupMode = $derived(focusable.kind === 'group');
	let groupSlug = $derived.by(() => {
		if (focusable.kind !== 'group') return null;
		return focusable.figure ? figureKey(focusable.slug, focusable.figure) : focusable.slug;
	});
	/** The launch range this page is, when it is one — its pads are places a trip
	 *  can leave from. */
	let launchSiteSlug = $derived(
		focusable.kind === 'group' && isLaunchSiteSlug(focusable.slug) ? focusable.slug : null
	);
	/** The Earth-orbit zone this page is, when the planner holds an orbit in it —
	 *  somewhere a trip ends rather than leaves from. */
	let orbitZoneSlug = $derived(
		focusable.kind === 'group' && orbitZoneTarget(focusable.slug) ? focusable.slug : null
	);
	let cat = $derived(categoryConfig(focusable));

	const ctx = getContext<ContextManager>('ctx');
	const appState = getContext<AppState>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');
	const focusFeature = getContext<FocusFeature | undefined>('focusFeature');
	let parentBody = $derived(body ? ctx?.getBody(body.data.parentId) : undefined);

	// String key so the load effect ignores parent re-derivations that return a
	// new focusable ref with the same logical identity (replaceFocusName churn).
	let focusableId = $derived(focusableKey(focusable));
	const load = new DetailLoad({
		focusable: () => focusable,
		focusableId: () => focusableId
	});
	let data = $derived(load.data);
	let groupDetail = $derived(load.groupDetail);
	let loading = $derived(load.loading);
	// Surface-features model: gazetteer entries, quadrangle grid and the focused
	// feature's type page (see surface-state.svelte.ts).
	const surface = new SurfaceState({
		isGroupMode: () => isGroupMode,
		isFeatureMode: () => isFeatureMode,
		feature: () => feature,
		bodyId: () => body?.data.id,
		data: () => data,
		appState: () => appState
	});
	// The traverse that belongs to this probe or mission: its panoramas live on
	// the body's bundle, so the tab resolves the link itself.
	const traverse = new TraverseState({
		pageId: () => {
			const id = groupSlug ?? body?.data.id;
			return id && /^(probe|mission)-/.test(id) ? id : undefined;
		}
	});

	const desktop = new MediaQuery(MD_UP);
	const isMobile = $derived(!desktop.current);

	// The sheet height, held here so it survives a mobile↔desktop flip
	// unmounting the sheet (see MobileSheet.svelte).
	let activeSnapPoint = $state<number | string | null>('68px');

	// Re-pin a top-snapped sheet to the resized height: otherwise
	// activeSnapPoint is a stale px string absent from snapPoints, and vaul
	// refuses to re-snap. Lives here, not in MobileSheet, so a resize while the
	// sheet is unmounted (desktop interlude) still repairs it.
	$effect(() => {
		let prev = window.innerHeight;
		const update = () => {
			const next = window.innerHeight;
			if (activeSnapPoint === topSnapPx(prev)) activeSnapPoint = topSnapPx(next);
			prev = next;
		};
		window.addEventListener('resize', update);
		return () => window.removeEventListener('resize', update);
	});

	const starSystem = new StarSystemLoad(() => star);
	// A star has no bundle block. Its Structure tab reads its Interior row.
	const starInterior = new StarInteriorLoad(
		() => star,
		() => data?.global?.references
	);

	// Null till it loads, and where the export names none.
	let homeGalaxy = $state.raw<GalaxyPage | null>(null);
	$effect(() => {
		untrack(fetchHomeGalaxy).then(
			(galaxy) => (homeGalaxy = galaxy),
			(e: unknown) => console.warn('[galaxy] no home galaxy:', e)
		);
	});

	let site = $derived.by((): SitePage | 'loading' | null => {
		if (feature?.typeCode !== TELESCOPE_TYPE) return null;
		if (loading) return 'loading';
		const places = load.observatories?.places;
		const id = places?.[feature.featureId]?.parent;
		const name = id && places?.[id]?.name;
		return name ? { featureId: id, name } : null;
	});

	let crumb = $derived(
		parentCrumb(
			focusable,
			ctx,
			data,
			groupDetail?.global ?? null,
			starSystem.root,
			groupDetail?.localized?.parent_group_name,
			homeGalaxy,
			starSystem.place,
			site
		)
	);

	// A star shows its class where Wikidata gives it no type, as a place with no
	// name has none: with no badge the header shows "Object". A galaxy and a
	// nebula always show their class: Wikidata's types of one also call it a
	// celestial body.
	let heroBadges = $derived.by(() => {
		// A feature with no Wikidata type still has the type it is listed under, if any.
		if (isFeatureMode && !data?.localized?.instance_of?.length)
			return [surface.featureType?.label ?? m.surface_feature()];
		if (planet) return planetBadges(planet.planet);
		if (!star) return undefined;
		const typed = !isGalaxy(star) && !isNebula(star) && !!data?.localized?.instance_of?.length;
		return typed ? undefined : [starClassLabel(star.metadata.class)];
	});

	// A record with no name takes the name that its System rows compose, else its page name.
	let fallbackName = $derived(
		(star && (starSystem.system?.names.get(star.id) || starSystem.name)) ||
			focusableFallbackName(focusable)
	);
	// A planetary barycenter is the page for its whole system: the primary plus
	// every moon the scene has under it, drawn as the overview hero.
	const planetarySystem = new PlanetarySystemState({
		body: () => body,
		ctx: () => ctx
	});

	let resolvedName = $derived(data?.localized?.name ?? data?.global?.name ?? fallbackName);
	let displayName = $derived(resolvedName ?? (loading ? m.loading() : focusableKey(focusable)));

	// Flip to minimize well before the maximize target distance, so fly-to
	// overshoot can't strand the camera on the maximize side of an exact threshold.
	// With no disc to close in on, the camera only ever frames the object's system.
	let isMinimized = $derived(
		framed ??
			(appState && objectBody && !isDiscless(objectBody.data)
				? appState.view.zoom <= minCameraDistance(objectBody) * 20
				: false)
	);
	let showCameraButtons = $derived(!!objectBody && !!onMaximize && !!onMinimize);
	// The action row is the map's: elsewhere the panel heads its overview with
	// the way back to the map instead, and a collection is not an object to act on.
	let showActions = $derived(!mapHref && !!objectBody);

	function handleShare() {
		void shareUrl(displayName);
	}

	// The Planets page has a tab for the Solar System's planets and one for the exoplanets.
	let planetsDetail = $derived(cat.planets ? groupDetail : null);
	let showSolarSystemTab = $derived(!!planetsDetail?.global?.solar_members?.length);
	let showExoplanetsTab = $derived(
		!!planetsDetail?.global?.exoplanet_count || !!planetsDetail?.localized?.exoplanets
	);

	// Members model: the shared members tab, fragments, mission craft and the
	// overview strips they feed (see members-state.svelte.ts).
	const members = new MembersState({
		isGroupMode: () => isGroupMode,
		cat: () => cat,
		data: () => data,
		groupDetail: () => groupDetail,
		appState: () => appState
	});
	const OWN_PICTURE: ReadonlySet<GroupType> = new Set([
		'launch_site',
		'launch_vehicle',
		'country',
		'organization'
	]);
	// Sphere-lineup hero + its imagery/metadata credits (see lineup-hero.svelte.ts).
	const lineup = new LineupHero({
		isGroupMode: () => isGroupMode,
		cat: () => cat,
		isPlanetBody: () => body?.data.objectType === ObjectType.PLANET,
		satellitesGroup: () => members.satellitesGroup,
		moonCount: () => data?.global?.moon_count ?? 0,
		fallbackName: () => fallbackName,
		starLineup: () => cat.stars || groupDetail?.global?.type === 'star_family',
		// Opt-in: the two small-body categories say so in their config, and the
		// zones, flags and split-comet families through the category their
		// members belong to — none of them has a config entry.
		sphereLineup: () => cat.sphereLineup || groupDetail?.global?.applies_to === 'small_body',
		satelliteFleet: () => groupDetail?.global?.applies_to === 'earth_sat',
		ownPicture: () => !!groupDetail?.global && OWN_PICTURE.has(groupDetail.global.type),
		launchVehicle: () =>
			isGroupMode && groupDetail?.global?.type === 'launch_vehicle'
				? (groupSlug ?? undefined)
				: undefined,
		notableMembers: () => members.notableMembers,
		solarMembers: () => planetsDetail?.global?.solar_members,
		craftMembers: () => groupDetail?.global?.craft_members,
		craftRockets: () => groupDetail?.global?.craft_rockets,
		probes: () => members.probes,
		probeNames: () => members.probeNames,
		memberNames: () => members.memberNames,
		memberDescriptions: () => members.memberDescriptions,
		moonDescriptions: () => (isGroupMode ? undefined : data?.localized?.notable_moon_descriptions)
	});

	// Galleries + image-viewer model (see gallery-state.svelte.ts). The shelf
	// backdrop snippets stay here in the template, injected as a function.
	const gallery: GalleryState = new GalleryState({
		isGroupMode: () => isGroupMode,
		data: () => data,
		groupDetail: () => groupDetail,
		hero: () => load.hero,
		bodyId: () => body?.data.id,
		displayName: () => displayName,
		appState: () => appState,
		focusObject: () => focusObject,
		focusFeature: () => focusFeature,
		notableMembers: () => members.notableMembers,
		memberNames: () => members.memberNames,
		notableFeatures: () => surface.notableFeatures,
		featureNames: () => surface.featureNames,
		tabPresent: () => tabPresent,
		tabLabels: () => tabLabels,
		backdrop: (key) => shelfBackdrop(key)
	});
	let activeGallery = $derived(gallery.activeGallery);

	// The body cut open, from a layer model or a named atmosphere stack (about 30
	// bodies) or a star's Interior row. An asteroid interior estimated from a
	// spectrum does not open the tab.
	let showStructureTab = $derived(
		structureTabPresent({
			global: data?.global,
			starInterior: starInterior.structure?.block,
			isGroupMode,
			isFeatureMode
		})
	);

	// Named rings, gaps and ringlets — the eight ringed bodies only.
	let ringFeatures = $derived(isGroupMode ? undefined : data?.global?.ring_features);
	let showRingsTab = $derived(Object.values(ringFeatures ?? {}).some((f) => !f.parent));

	// One tab table, keyed by tab: the bar's triggers, the gallery's shelf links,
	// the panels and a promoted tab's header all read off it, so none of them can
	// diverge. Features, rings and members carry no count — five figures of
	// nomenclature (or a collection's 1.38M) would crowd the bar past four tabs,
	// and the page states each of those totals anyway: the members total on a
	// stat card, the others in their own panel.
	let tabTable = $derived<TabTable>({
		overview: { label: m.tab_overview(), present: true, panel: overviewPanel },
		'solar-system': {
			label: m.tab_solar_system(),
			present: showSolarSystemTab,
			panel: solarSystemPanel
		},
		exoplanets: { label: m.tab_exoplanets(), present: showExoplanetsTab, panel: exoplanetsPanel },
		targets: {
			label: m.tab_targets(),
			count: members.targetVisits.length,
			present: members.targetVisits.length > 0,
			panel: targetsPanel
		},
		traverse: {
			label: m.tab_features(),
			present: !!traverse.traverse,
			panel: traversePanel
		},
		images: {
			label: m.tab_images(),
			count: gallery.imageTotal,
			present: gallery.hasImages,
			panel: imagesPanel
		},
		features: { label: m.tab_features(), present: surface.showFeaturesTab, panel: featuresPanel },
		structure: { label: m.tab_structure(), present: showStructureTab, panel: structurePanel },
		rings: { label: m.tab_rings(), present: showRingsTab, panel: ringsPanel },
		members: {
			label: members.membersTabLabel,
			present: members.showMembersTab,
			panel: membersPanel
		},
		fragments: {
			label: m.tab_fragments(),
			count: members.fragmentTotal,
			present: members.showFragmentsTab,
			panel: fragmentsPanel
		},
		probes: {
			label: m.tab_probes(),
			count: members.probeTotal,
			present: members.showProbesTab,
			panel: probesPanel
		}
	});
	let tabItems = $derived(tabList(tabTable));
	let tabPresent = $derived(
		Object.fromEntries(tabItems.map((t) => [t.tab, t.present])) as Record<DrawerTab, boolean>
	);
	let tabCount = $derived(tabItems.filter((t) => t.present).length);
	let tabLabels = $derived(
		Object.fromEntries(tabItems.map((t) => [t.tab, t.label])) as Record<DrawerTab, string>
	);

	/** The body the ring-plane backdrop is drawn from — this page's own. */
	let ringStripId = $derived(body?.data.id);
	/** The air the Structure tab charts, for that shelf's backdrop. Needs the
	 *  layer stack: a composition bar alone has no picture to draw. */
	let shelfAtmosphere = $derived(
		data?.global?.atmosphere?.structure ? data.global.atmosphere : undefined
	);
	/** The body whose global map backs the surface shelf — the same texture the
	 *  Surface tab opens on, under its chart grid. */
	let surfaceMapId = $derived(
		!isGroupMode && data?.global?.map_texture_available ? body?.data.id : undefined
	);
	/** The credit of a map that only the drawer draws: the scene credits the others. */
	let mapCredits = $derived(
		surfaceMapId && data?.global?.texture?.flat_only
			? creditWorks(data.global.texture).map(({ organisation, source }) => ({
					key: organisation,
					label: organisation,
					url: source
				}))
			: []
	);
	/** The moons the shelf is pooled from, for its backdrop. Built here rather
	 *  than taken from `lineup.hero`, which only exists on the bodies that earn
	 *  a sphere lineup — Mars has a moons shelf and two moons to draw. */
	let moonDiscs = $derived(
		isGroupMode
			? []
			: buildLineup(data?.global?.notable_moons ?? [], geometryFromMember, {
					names: data?.localized?.notable_moon_names
				})
	);

	/** The destination tab's own drawing, where it has one for this shelf. */
	function shelfBackdrop(key: string): Snippet | undefined {
		if (key === RINGS_GALLERY) return ringStripId ? ringPlaneTile : undefined;
		if (key === ATMOSPHERE_GALLERY) return shelfAtmosphere ? atmosphereBandTile : undefined;
		if (key === MOONS_GALLERY) return moonDiscs.length ? moonDiscTile : undefined;
		if (key === FEATURES_GALLERY) return surfaceMapId ? surfaceMapTile : undefined;
		return undefined;
	}

	let promotedTabs = $derived(promoteTabs(tabPresent, tabCount, isMobile));

	// URL-backed so it's deep-linkable. A tab whose content this object lacks
	// falls back to overview, never rendering empty.
	let activeTab = $derived<DrawerTab>(
		appState.view.tab && tabPresent[appState.view.tab] ? appState.view.tab : 'overview'
	);
	// A promoted tab drops the bar and takes the header instead: the object's name
	// moves into the crumb and the tab names the view. Still the same tab in the
	// URL — only the chrome around it differs.
	let soloTab = $derived<DrawerTab | null>(promotedTabs.has(activeTab) ? activeTab : null);
	// An open gallery only takes the header when its tab is solo; under the bar
	// the panel headlines it itself.
	let soloGallery = $derived(soloTab === 'images' ? activeGallery : undefined);
	let soloCrumb = $derived<Crumb | null>(
		soloGallery
			? { label: tabLabels.images, target: { kind: 'tab', tab: 'images' } }
			: soloTab
				? { label: displayName, target: { kind: 'tab', tab: 'overview' } }
				: null
	);
	let soloTitle = $derived(
		soloGallery ? soloGallery.title : soloTab ? tabLabels[soloTab] : displayName
	);
	let barTabCount = $derived(tabCount - promotedTabs.size);

	/** A tab earns a place in the bar when the object has it and the bar kept it. */
	function inBar(tab: DrawerTab): boolean {
		return tabPresent[tab] && !promotedTabs.has(tab);
	}

	// URL's focus target, so a tile switching body and tab doesn't get its tab
	// wiped by the scrub below during the gap before the new focusable arrives.
	let viewFocusKey = $derived(viewPageKey(appState.view));
	// Scrub a deep-link tab pointing at absent content (e.g. ?tab=members on a
	// moonless body). The !loading guard avoids wiping a valid link mid-fetch,
	// while showMembersTab is still false.
	$effect(() => {
		const settled = viewFocusKey === focusableId;
		const fetching = [loading, traverse.loading, starInterior.loading].some(Boolean);
		if (settled && !fetching && appState.view.tab && activeTab === 'overview') {
			untrack(() => appState.setTab('overview'));
		}
	});

	// Same for a `&gal=` naming no shelf on this object — a stale link, or a
	// member gallery carried over from the collection it was opened on.
	$effect(() => {
		const settled = viewFocusKey === focusableId;
		if (settled && !loading && appState.view.gallery && !activeGallery) {
			untrack(() => appState.setGallery(null));
		}
	});
</script>

{#snippet tabsBar()}
	<TabsBar {activeTab} {barTabCount} {isMobile} {inBar} items={tabItems} {loading} />
{/snippet}

{#snippet activeHero()}
	<ActiveHero
		{body}
		{clock}
		{cat}
		{fallbackName}
		{activeTab}
		{load}
		{gallery}
		{surface}
		{lineup}
		{planetarySystem}
		{traverse}
		badges={heroBadges}
	/>
{/snippet}

{#snippet ringPlaneTile()}
	<RingStripBar bodyId={ringStripId ?? ''} />
{/snippet}

{#snippet atmosphereBandTile()}
	{#if shelfAtmosphere}
		<AtmosphereBandBar
			structure={shelfAtmosphere.structure}
			species={shelfAtmosphere.composition?.species}
		/>
	{/if}
{/snippet}

{#snippet moonDiscTile()}
	<MoonDiscRow bodies={moonDiscs} />
{/snippet}

{#snippet surfaceMapTile()}
	<SurfaceMapBar
		bodyId={surfaceMapId ?? ''}
		frames={data?.global?.texture?.frames}
		colour={groundColour(data?.global)}
		{clock}
	/>
{/snippet}

{#snippet overviewPanel()}
	<OverviewPanel
		{body}
		{feature}
		{isGroupMode}
		{groupSlug}
		{cat}
		{clock}
		{load}
		{members}
		{surface}
		{lineup}
		{parentBody}
		{planetarySystem}
		{mapHref}
		active={activeTab === 'overview'}
		actions={showActions ? objectActions : undefined}
		{star}
		{planet}
		system={starSystem.system}
		systemCategories={starSystem.categories}
		starStructure={starInterior.structure}
	/>
{/snippet}

{#snippet objectActions()}
	{#if objectBody}
		<ObjectActions
			body={objectBody}
			featureId={feature?.featureId ?? null}
			isFeature={isFeatureMode}
			hasPanoramas={(data?.global?.panoramas?.length ?? 0) > 0}
			{isMinimized}
			onFocus={showCameraButtons
				? () => (isMinimized ? onMinimize?.() : onMaximize?.())
				: undefined}
			onShare={handleShare}
		/>
	{/if}
{/snippet}

{#snippet solarSystemPanel()}
	{#if planetsDetail?.global}
		<SolarSystemPanel
			global={planetsDetail.global}
			localized={planetsDetail.localized}
			{members}
			{lineup}
		/>
	{/if}
{/snippet}

{#snippet exoplanetsPanel()}
	{#if planetsDetail}
		<ExoplanetsPanel detail={planetsDetail} {members} {lineup} />
	{/if}
{/snippet}

{#snippet targetsPanel()}
	<TargetsPanel visits={members.targetVisits} />
{/snippet}

{#snippet traversePanel()}
	{#if traverse.traverse}
		<TraversePanel traverse={traverse.traverse} />
	{/if}
{/snippet}

{#snippet imagesPanel()}
	<ImagesPanel
		galleries={gallery.galleries}
		active={activeGallery}
		headed={!soloGallery}
		alt={displayName}
		subjectName={(subject) => gallery.subjectNames.get(subject)}
		shelfLink={gallery.shelfLink}
		titles={isGroupMode ? groupDetail?.localized?.image_titles : data?.localized?.image_titles}
	/>
	{#if activeGallery?.key === FEATURES_GALLERY}
		<div class="mt-4">
			<SourcesFooter global={null} imagery={mapCredits} />
		</div>
	{/if}
{/snippet}

{#snippet featuresPanel()}
	<FeaturesPanel {body} {surface} {appState} {mapCredits} />
{/snippet}

{#snippet structurePanel()}
	<StructurePanel {data} isBody={focusable.kind === 'body'} star={starInterior.structure} />
{/snippet}

{#snippet ringsPanel()}
	<RingsPanel {ringFeatures} {data} {body} {parentBody} {clock} {planetarySystem} />
{/snippet}

{#snippet membersPanel()}
	<MembersPanel {isGroupMode} {groupDetail} {body} {members} {lineup} />
{/snippet}

{#snippet fragmentsPanel()}
	<div class="flex flex-col gap-4">
		{#if members.notableFragments && members.notableFragments.length > 0}
			<MemberList
				members={members.notableFragments}
				localizedNames={members.fragmentNames}
				focusMovesCamera={false}
			/>
		{/if}
	</div>
{/snippet}

{#snippet probesPanel()}
	<TopicSummary page={data?.localized?.probes_page} />
	{#if members.probes && members.probes.length > 0}
		<MemberList
			members={members.probes}
			localizedNames={members.probeNames}
			targetNames={members.probeTargetNames}
		/>
	{/if}
	<!-- The craft this tab draws are other people's meshes, several of them
	     share-alike; the credit rides where they render. -->
	{#if lineup.probeLineup}
		<SourcesFooter global={null} imagery={lineup.craftImagery} />
	{/if}
{/snippet}

{#snippet drawerToolbar()}
	{#if showCameraButtons}
		<Button
			size="icon-lg"
			class="rounded-full bg-foreground text-background hover:bg-foreground/90 hover:text-background"
			onclick={() => (isMinimized ? onMinimize?.() : onMaximize?.())}
		>
			{#if isMinimized}
				<ZoomOutIcon />
				<span class="sr-only">{m.zoom_out_to_system()}</span>
			{:else}
				<ZoomInIcon />
				<span class="sr-only">{m.go_to_object()}</span>
			{/if}
		</Button>
	{/if}
	<!-- The overview's action row names the same few actions; the corner keeps
	     them as icons so every tab has them. Group panels have no body to fly
	     to — except a launch site, which is a place, and one trips leave from
	     rather than go to, and an Earth-orbit zone, which is where a trip ends
	     without naming a body. -->
	{#if objectBody}
		<TravelButton target={objectBody.data} featureId={feature?.featureId ?? null} />
	{:else if launchSiteSlug}
		<LaunchSiteButton slug={launchSiteSlug} />
	{:else if orbitZoneSlug}
		<OrbitZoneButton slug={orbitZoneSlug} />
	{/if}
	<Button variant="secondary" size="icon-lg" class="rounded-full" onclick={handleShare}>
		<Share2Icon />
		<span class="sr-only">{m.share()}</span>
	</Button>
	<Button variant="secondary" size="icon-lg" class="rounded-full" onclick={onClose}>
		<XIcon />
		<span class="sr-only">{m.close()}</span>
	</Button>
{/snippet}

<!-- A promoted tab's panel, rendered outside Tabs.Root: with no trigger left in
     the bar there is nothing for a tabpanel to be labelled by, so it stops being
     one and becomes the drawer's only content. Same panel body as under the bar,
     different wrapper. -->
{#snippet soloPanel(contentClass: string)}
	<div class={contentClass}>
		{#if soloTab}
			{@render tabTable[soloTab].panel()}
		{/if}
	</div>
{/snippet}

{#snippet tabPanels(contentClass: string | undefined)}
	{#each tabItems as item (item.tab)}
		<Tabs.Content value={item.tab} class={contentClass}>
			{@render item.panel()}
		</Tabs.Content>
	{/each}
{/snippet}

{#if isMobile}
	<MobileSheet
		{inert}
		{inPlace}
		bind:activeSnapPoint
		{onSheetResize}
		tab={activeTab}
		onTabChange={(v) => appState.setTab(v as DrawerTab)}
		solo={!!soloTab}
	>
		{#snippet header()}
			<DrawerTitle
				crumb={soloCrumb ?? crumb}
				title={soloTitle}
				ariaLabel={soloTab ? `${displayName} \u2014 ${soloTitle}` : undefined}
				id="detail-drawer-title"
			/>
			<div class="flex items-center gap-1.5">
				{@render drawerToolbar()}
			</div>
		{/snippet}
		{#if soloTab}
			<!-- A promoted tab keeps its hero: it belongs to the tab, not to the tab
			     bar, so losing the bar must not lose it. -->
			{@render activeHero()}
			{@render soloPanel('px-4 pt-4')}
		{:else}
			{@render activeHero()}
			{@render tabsBar()}
			{@render tabPanels('px-4 pt-4')}
		{/if}
	</MobileSheet>
{:else}
	<aside
		{inert}
		aria-labelledby="detail-drawer-title"
		class="fixed start-0 top-[var(--detail-top,0px)] z-50 flex h-[calc(100%-var(--detail-top,0px))] w-[var(--detail-panel)] max-w-[90vw] flex-col border-e bg-background shadow-lg"
	>
		<!-- pt aligns the title/buttons row with the top-4 featured chips beside it. -->
		<div class="flex items-center justify-between gap-2 px-4 pb-2 pt-[18px]">
			<DrawerTitle
				crumb={soloCrumb ?? crumb}
				title={soloTitle}
				ariaLabel={soloTab ? `${displayName} \u2014 ${soloTitle}` : undefined}
				id="detail-drawer-title"
			/>
			<div class="flex items-center gap-1.5">
				{@render drawerToolbar()}
			</div>
		</div>

		{#if soloTab}
			<div class="flex flex-1 min-h-0 flex-col">
				<ScrollArea class="flex-1 min-h-0">
					{@render activeHero()}
					{@render soloPanel('px-4 pt-4 pb-4')}
				</ScrollArea>
			</div>
		{:else}
			<Tabs.Root
				value={activeTab}
				onValueChange={(v) => appState.setTab(v as DrawerTab)}
				class="flex flex-1 min-h-0 flex-col"
			>
				<ScrollArea class="flex-1 min-h-0">
					{@render activeHero()}
					{@render tabsBar()}
					{@render tabPanels('px-4 pt-4 pb-4')}
				</ScrollArea>
			</Tabs.Root>
		{/if}
	</aside>
{/if}

<!-- Sibling of the drawer, not a descendant: keeps its pointer events out of
     Vaul's drag detection and the drawer's transform context. -->
{#if gallery.viewerActive && gallery.viewerShelf}
	<ImageViewer
		images={gallery.viewerShelf.images}
		chart={gallery.viewerShelf.chart}
		alt={displayName}
		subjectLink={(image) =>
			image.subject === undefined ? undefined : gallery.subjectLink(image.subject)}
	/>
{/if}
