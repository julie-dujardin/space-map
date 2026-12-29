<script lang="ts">
	import { onMount, getContext, untrack } from 'svelte';
	import type { SceneRenderer } from '#lib/scene/renderer.ts';
	import type { Arrival, LaunchSelect, SpaceMap } from '#lib/scene/space-map.svelte.ts';
	import { calibrationUi } from '#lib/scene/perf/calibration-state.svelte.ts';
	import type { PositionedBody } from '#lib/types/objects.ts';
	import { page } from '$app/state';
	import { kmToScene } from '#lib/math/units.ts';
	import { navEndOf, parseUrl, urlTypeFromId } from '#lib/state/url.ts';
	import { UrlType, isOverView, type MapViewState } from '#lib/state/view.ts';
	import { viewPageKey } from '#lib/state/focusable.ts';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { MapCover } from '#lib/state/map-cover.svelte.ts';
	import { dateToJD, jdToDate } from '#lib/time/jd.ts';
	import { getSettings } from '#lib/state/settings.svelte.ts';
	import * as m from '#lib/paraglide/messages.js';
	import LoadingBar from './LoadingBar.svelte';
	import ReloadButton from './ReloadButton.svelte';
	import type { Impression } from '#lib/scene/notice.ts';
	import { dismissNotice, noticeDateJump, showNotice } from '#lib/state/notices.ts';
	import { isLaunchSiteSlug } from '#lib/travel/launch-pad.ts';
	import { setTiltTuning } from '#lib/scene/camera/two-finger.ts';

	const settings = getSettings();

	// Debug overlays are dev-only, gated behind settings toggles most users never
	// flip — lazy-load them so they stay out of the main map chunk.
	let DebugMenu = $state<typeof import('./DebugMenu.svelte').default | null>(null);
	let SkyboxDebugSliders = $state<typeof import('./SkyboxDebugSliders.svelte').default | null>(
		null
	);
	let LightingDebugSliders = $state<typeof import('./LightingDebugSliders.svelte').default | null>(
		null
	);
	$effect(() => {
		if (settings.showDebugInfo && !DebugMenu) {
			import('./DebugMenu.svelte').then((mod) => (DebugMenu = mod.default));
		}
		if (settings.showSkyboxAlign && !SkyboxDebugSliders) {
			import('./SkyboxDebugSliders.svelte').then((mod) => (SkyboxDebugSliders = mod.default));
		}
		if (settings.showLightingTuner && !LightingDebugSliders) {
			import('./LightingDebugSliders.svelte').then((mod) => (LightingDebugSliders = mod.default));
		}
	});

	// The debug menu's tilt tuning, kept across reloads.
	$effect(() => setTiltTuning(settings.tiltTuning));

	/** The map itself lives in the controller; this component gives it a box,
	 *  keeps the URL in step with it, and draws the panels over it. */
	interface Props {
		map: SpaceMap;
		northRefId?: string | null;
		onFocusChange?: (body: PositionedBody | undefined) => void;
		/** How a navigation this component made ended: browser back and forward.
		 *  `name` is the object's, where the entry holds it. */
		onArrival?: (arrival: Arrival, id: string, name?: string) => void;
		onUserPromotedChange?: (count: number) => void;
		onFeatureSelect?: (
			bodyId: string,
			featureId: number,
			lat: number,
			lon: number,
			diameterM: number
		) => void;
		onLaunchSelect?: (site: LaunchSelect) => void;
		onConstellationSelect?: (slug: string, figure: string, name: string) => void;
		/** The artist's impression in view, or null for none. */
		onImpression?: (impression: Impression | null) => void;
	}

	let {
		map,
		northRefId = null,
		onFocusChange,
		onArrival,
		onUserPromotedChange,
		onFeatureSelect,
		onLaunchSelect,
		onConstellationSelect,
		onImpression
	}: Props = $props();

	const appState = getContext<AppState>('appState');
	const mapCover = getContext<MapCover>('mapCover');
	// The map is fixed for the component's life; its parts are read once.
	// svelte-ignore state_referenced_locally
	const { ctx, clock } = map;

	let container: HTMLDivElement;
	const getRenderer = (): SceneRenderer | undefined => map.renderer ?? undefined;

	/** Ways back under way: a second one can start before the first ends. */
	let waysBack = 0;

	// Kit sets `page.state` of a popped entry after an await, with a new object on
	// each pop. This effect applies the view when Kit sets it.
	$effect(() => {
		const state = page.state;
		if (!appState.awaitingPopState) return;
		untrack(() => applyPopState(state.view ?? parseUrl()));
	});

	// A star clicked before a page opened over the view must not close that page
	// when its body lands.
	const coverKey = $derived(isOverView(appState.view) ? viewPageKey(appState.view) : null);
	$effect(() => {
		if (coverKey !== null) map.renderer?.dropPendingPick();
	});

	function applyPopState(popped: MapViewState | null) {
		const { id: oldId, groupSlug: oldSlug } = appState.view;
		const view = appState.syncFromPopState(popped);
		if (!view) return;
		// Launch sites are all on Earth, each with its own ground to go back to.
		const betweenSites =
			view.groupSlug !== oldSlug && [view.groupSlug, oldSlug].some(isLaunchSiteSlug);
		if (view.id === oldId && !betweenSites) return;
		if (view.isNow && !clock.live) clock.now();
		waysBack++;
		void map
			.goTo(view.id, {
				camera: 'cut',
				at: view.isNow ? undefined : dateToJD(view.date),
				// A trip owns its dates: the clock stays on the entry's.
				clock: view.type === UrlType.Nav ? 'keep' : 'snap',
				view: () => ({
					distance: view.zoom,
					latitude: view.latitude,
					longitude: view.longitude,
					angles: { pitch: view.pitch, bearing: view.bearing }
				})
			})
			// Under a page over the view the entry's name is the page's.
			.then((arrival) => onArrival?.(arrival, view.id, isOverView(view) ? undefined : view.name))
			.finally(() => {
				waysBack--;
			});
	}

	onMount(() => {
		// Listeners first: mounting builds the renderer, which settles the opening
		// focus synchronously — a deep link's only `focuschange` fires in there.
		const off = [
			map.on('focuschange', ({ body, initial, feature, picked }) => {
				// A move onto a feature focuses its host — the URL/drawer are set by
				// the setFeature caller, so just report the host upward and skip the
				// generic body auto-setFocus below. The map reports its own view of a
				// body; the app works on the scene's, which a group filter can take out
				// of the index while the map holds it.
				const sceneBody = body && (ctx.getBody(body.id) ?? map.focusedBody);
				onFocusChange?.(sceneBody);
				// A pick ends the way back, and is the reader's own.
				const returning = waysBack > 0 && !picked;
				if (feature || initial || returning || !body || !sceneBody) return;
				const inActiveGroup =
					appState.view.type === UrlType.Group &&
					appState.view.groupSlug !== null &&
					ctx.isMemberOfActiveGroup(sceneBody);
				const pageStays = inActiveGroup || body.id === appState.view.pageId;
				// A page over the view hides the page of the camera's own body: a click
				// on that body opens it, once it is known not to be a member.
				const uncovers =
					picked && isOverView(appState.view) && !pageStays && inActiveGroup !== undefined;
				// Programmatic navigators (search, deep links) push their target state
				// first: landing on the body the URL names keeps it. A camera that left
				// a feature for its host has left the feature, though.
				if (body.id === appState.view.id && !uncovers) {
					if (appState.view.featureId === null) return;
					if (isOverView(appState.view)) appState.setPageFocus(body.id);
					else
						appState.setFocus({ type: urlTypeFromId(body.id), id: body.id, name: body.name ?? '' });
					return;
				}
				// A trip stays a trip: settling on a body inside one moves where the
				// trip goes, since that is the question the page is asking.
				if (appState.view.type === UrlType.Nav) {
					// Where you set out from is not somewhere to go — that click just
					// moves the camera, as the endpoint search declines to offer it.
					if (body.id !== appState.view.navFrom) {
						appState.setNav(navEndOf(appState.view, 'from'), body.id);
					}
					return;
				}
				if (pageStays) {
					// The page stays. The URL records what the camera moved to.
					appState.setPageFocus(body.id);
					return;
				}
				appState.setFocus({
					type: urlTypeFromId(body.id),
					id: body.id,
					// The page puts the export's name in its place once that is read.
					name: body.name ?? ''
				});
			}),
			map.on('camera', ({ lat, lon, distanceKm, pitch, bearing }) => {
				const focused = map.focusedBody;
				if (!focused) return;
				// The URL carries scene units, which is what a shared link has always
				// meant by zoom; the map reports kilometres.
				const zoom = kmToScene(distanceKm);
				appState.setCamera(
					{ latitude: lat, longitude: lon, zoom, pitch, bearing },
					focused.data.id
				);
			}),
			map.on('userpromoted', (count) => onUserPromotedChange?.(count)),
			map.on('featureselect', ({ bodyId, featureId, lat, lon, diameterM }) =>
				onFeatureSelect?.(bodyId, featureId, lat, lon, diameterM)
			),
			map.on('launchselect', (site) => onLaunchSelect?.(site)),
			map.on('constellationselect', ({ slug, figure, name }) =>
				onConstellationSelect?.(slug, figure, name)
			),
			// The page shows the artist's impression in a box of its own.
			map.on('notice', (notice) => {
				if (notice.topic === 'artist-impression' || notice.topic === 'orbital-placement')
					onImpression?.(notice);
				else showNotice(notice);
			}),
			map.on('noticedismiss', (topic) => {
				if (topic === 'artist-impression' || topic === 'orbital-placement') onImpression?.(null);
				else dismissNotice(topic);
			})
		];
		map.mount(container);

		// Keep the URL's date on the sim clock so reload/share preserves the
		// moment; a clock still on wall-clock time keeps writing `now`.
		const clockSyncId = setInterval(() => {
			// On the way back the URL has the entry's date before the clock does.
			if (!map.focusedBody || waysBack > 0) return;
			appState.setDate(jdToDate(clock.jd), clock.live);
		}, 500);

		const onPopState = (event: PopStateEvent) => {
			// Kit sets no `page.state` for an entry that it did not write.
			if (event.state === null) return;
			appState.awaitPopState();
		};
		window.addEventListener('popstate', onPopState);

		return () => {
			clearInterval(clockSyncId);
			window.removeEventListener('popstate', onPopState);
			for (const stop of off) stop();
			map.unmount();
			onImpression?.(null);
			dismissNotice('out-of-range');
			dismissNotice('coverage-pause');
		};
	});

	// A deliberate jump (now button, date picker) shouldn't wait out the poll or
	// the throttle window: the URL gets it the moment it happens, and the notices
	// start over.
	let seenJumps = 0;
	$effect(() => {
		const jumps = clock.jumps;
		if (jumps === seenJumps) return;
		seenJumps = jumps;
		noticeDateJump();
		untrack(() => {
			if (map.focusedBody) appState.setDate(jdToDate(clock.jd), clock.live, true);
		});
	});

	$effect(() => {
		map.setNorthReference(northRefId);
	});

	// Read before the call, so the flag stays a dependency while the renderer is unset.
	$effect(() => {
		const hidden = mapCover.covered;
		map.setCovered(hidden);
	});
</script>

<div bind:this={container}>
	{#if map.webglError}
		<div
			role="alert"
			class="absolute inset-0 z-30 flex flex-col items-center justify-center gap-3 bg-bg px-6 text-center text-text"
		>
			<h2 class="text-lg font-semibold">{m.webgl_unavailable_title()}</h2>
			<p class="max-w-md text-sm text-muted-foreground">{m.webgl_unavailable_body()}</p>
		</div>
	{:else if map.contextLost}
		<div
			role="alert"
			class="absolute inset-0 z-30 flex flex-col items-center justify-center gap-4 bg-bg/90 px-6 text-center text-text backdrop-blur"
		>
			<h2 class="text-lg font-semibold">{m.webgl_context_lost_title()}</h2>
			<p class="max-w-md text-sm text-muted-foreground">{m.webgl_context_lost_body()}</p>
			<ReloadButton />
		</div>
	{/if}
	{#if calibrationUi.progress !== null}
		<div
			class="absolute inset-0 z-20 flex flex-col items-center justify-center gap-4 bg-bg/60 backdrop-blur-sm"
		>
			<p class="text-sm text-text">{m.settings_recalibrate_running()}</p>
			<LoadingBar value={calibrationUi.progress} label={m.settings_recalibrate_running()} />
		</div>
	{/if}
	{#if settings.showDebugInfo && DebugMenu}
		<DebugMenu {getRenderer} {ctx} {clock} />
	{/if}
	<!-- Stacked on a phone, where either one takes the full width. -->
	<div
		class="contents max-md:absolute max-md:top-24 max-md:end-3 max-md:z-20 max-md:flex max-md:flex-col
			max-md:items-end max-md:gap-2 max-md:max-h-[calc(100dvh-7rem-var(--sheet-height))]"
	>
		{#if settings.showSkyboxAlign && SkyboxDebugSliders}
			<SkyboxDebugSliders {getRenderer} />
		{/if}
		{#if settings.showLightingTuner && LightingDebugSliders}
			<LightingDebugSliders {getRenderer} />
		{/if}
	</div>
</div>
