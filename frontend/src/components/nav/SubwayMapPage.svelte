<!--
  The Δv subway map itself: the origin's trunk and one line per destination,
  every stop a link into the planner for that trip. On a wide screen the
  controls stand in a sidebar beside the rows; on a phone they are a sheet over
  the foot of one strip scrolled sideways. The page around it draws before this
  does, so it takes the payload already resolved.
-->
<script lang="ts">
	import { goto, refreshAll } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { MediaQuery } from 'svelte/reactivity';
	import ChevronDownIcon from '@lucide/svelte/icons/chevron-down';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import XIcon from '@lucide/svelte/icons/x';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale, getTextDirection } from '#lib/paraglide/runtime.js';
	import { ltrIsolate } from '#lib/format/bidi.ts';
	import { SITE_GUTTER } from './site';
	import LoadError from '../LoadError.svelte';
	import SubwayDiagram from './SubwayDiagram.svelte';
	import BodySearch from './BodySearch.svelte';
	import VehicleField from '../detail/travel/VehicleField.svelte';
	import * as Popover from '#lib/components/ui/popover/index.js';
	import SubwaySheet from './SubwaySheet.svelte';
	import { ScrollArea } from '#lib/components/ui/scroll-area/index.js';
	import { isSearchEnabled } from '#lib/search/client.ts';
	import { formatNavEnd } from '#lib/state/nav-end.ts';
	import { formatDv, formatDvFigure } from '#lib/travel/format.ts';
	import { craftReach } from '#lib/travel/subway-reach.ts';
	import { drawRows, drawStrip, type DrawText } from '#lib/travel/subway-draw.ts';
	import { buildTree, type TreeStop } from '#lib/travel/subway-tree.ts';
	import { DEFAULT_TRIP, serializeTripSuffix, type EndpointMode } from '#lib/travel/trip.ts';
	import { ensureVehicles, vehicleCatalogue } from '#lib/travel/vehicles.ts';
	import { canDepartFrom, EMPTY_MANIFEST, type Vehicle } from '#lib/math/travel/index.ts';
	import { planetSystemId } from '#lib/constants.ts';
	import type { SubwayPageData } from '../../routes/nav/+page';

	interface Props {
		data: SubwayPageData;
	}

	let { data }: Props = $props();

	const map = $derived(data.map);
	const names = $derived(data.names);
	const tree = $derived(buildTree(map, names, data.colors));

	function name(id: string): string {
		return names[id] ?? id;
	}

	/** A system of several bodies by the name of its page: a planet's is its
	 *  barycenter's. */
	function systemName(id: string): string {
		const system = planetSystemId(id);
		return (system && names[system]) || name(id);
	}

	// The catalogue is fetched here rather than in the loader: a link can name a
	// craft, so the map has to grey itself as soon as it lands, but nothing
	// about the map waits on it.
	let vehicles = $state<readonly Vehicle[]>([]);
	let vehiclesReady = $state(false);
	$effect(() => {
		void ensureVehicles()
			.then(() => (vehicles = vehicleCatalogue()))
			.catch((e) => console.warn('[nav] no spacecraft catalogue:', e))
			.finally(() => (vehiclesReady = true));
	});

	/** Craft the map can weigh: those that leave from an orbit, since the count
	 *  starts there, and state a Δv budget to spend once they are in one. A
	 *  launcher states a payload curve instead, which is a different question. */
	const offered = $derived(
		vehicles.filter((v) => canDepartFrom(v, 'orbit') && (v.unlimitedDv || v.dvKms !== undefined))
	);
	const craft = $derived(offered.find((v) => v.id === data.craft) ?? null);
	const reach = $derived(craft ? craftReach(tree, craft) : null);
	let craftOpen = $state(false);
	/** Where the sidebar fits beside rows still wide enough to read. */
	const wide = new MediaQuery('(min-width: 1024px)');

	const text: DrawText = $derived({
		stop: {
			transfer: m.delta_v_stop_intercept(),
			escape: m.delta_v_stop_capture(),
			orbit: m.travel_mode_low_orbit(),
			surface: m.delta_v_station_surface(),
			stationary: m.travel_mode_stationary()
		},
		hint: {
			transfer: m.delta_v_hint_intercept(),
			escape: m.delta_v_hint_capture(),
			orbit: m.delta_v_hint_low_orbit()
		},
		escape: m.delta_v_station_escape(),
		gto: m.travel_mode_transfer(),
		totals: m.travel_total_dv(),
		rootEscape: m.delta_v_solar_escape()
	});

	/** The planner opened on the trip a stop stands for: origin to the row's
	 *  body, ending the way the stop says. A trunk stop only sets the departure. */
	function plannerHref(stop: TreeStop, targetId: string): string | null {
		const onTrunk = targetId === map.originId && tree.trunk.some((t) => t.station === stop.station);
		const origin: EndpointMode = onTrunk
			? (stop.mode ?? DEFAULT_TRIP.ends.origin.mode)
			: DEFAULT_TRIP.ends.origin.mode;
		const target: EndpointMode = onTrunk
			? DEFAULT_TRIP.ends.target.mode
			: (stop.mode ?? DEFAULT_TRIP.ends.target.mode);
		const trip = {
			...DEFAULT_TRIP,
			ends: {
				origin: { ...DEFAULT_TRIP.ends.origin, mode: origin },
				target: { ...DEFAULT_TRIP.ends.target, mode: target }
			}
		};
		const path = resolve('/nav/[[from]]/[[to]]', {
			from: formatNavEnd(map.originId, null),
			to: onTrunk ? undefined : formatNavEnd(targetId, null)
		});
		return `${path}?at=now${serializeTripSuffix(trip)}`;
	}

	const draw = $derived({
		tree,
		text,
		fmt: formatDvFigure,
		// Isolated: in a right-to-left label a Latin unit would trade places
		// with its figure.
		fmtTotal: (kms: number) => ltrIsolate(formatDv(kms)),
		link: plannerHref,
		reach,
		mirror: getTextDirection(getLocale()) === 'rtl'
	});
	const rows = $derived(drawRows(draw));
	const strip = $derived(drawStrip(draw));

	/** Every body on offer, for the origin picker: the origin first. */
	const bodies = $derived(
		[map.originId, ...data.systems.flatMap((s) => s.members)].map((id) => ({ id, name: name(id) }))
	);
	const visible = $derived(new Set(data.visible));

	/** The page for an origin, a set of switched-off bodies, the destinations
	 *  asked for beyond the default set, and the craft the map is read against. */
	function pageHref(
		from: string,
		hidden: readonly string[],
		extra: readonly string[] = data.extra,
		craftId: string | null = data.craft
	): string {
		const query = new URLSearchParams({ from });
		if (hidden.length) query.set('hide', hidden.join(','));
		if (extra.length) query.set('to', extra.join(','));
		if (craftId) query.set('craft', craftId);
		return `${resolve('/nav')}?${query}`;
	}

	/** The map is redrawn for the craft, and the trips it links to are the same
	 *  trips, so the choice rides in the query rather than in a new history
	 *  entry for every craft tried. */
	function pickCraft(id: string | null): void {
		void goto(pageHref(map.originId, data.hidden, data.extra, id), { replace: true, reset: false });
	}

	function pickOrigin(event: Event): void {
		goto(pageHref((event.currentTarget as HTMLSelectElement).value, data.hidden));
	}

	/** The page with one more destination on it, switched on: a body found by
	 *  search is wanted drawn, whatever the reader last hid. */
	function addTargetHref(id: string): string {
		const extra = data.extra.includes(id) ? data.extra : [...data.extra, id];
		return pageHref(
			map.originId,
			data.hidden.filter((hidden) => hidden !== id),
			extra
		);
	}

	const searchEnabled = isSearchEnabled();
	/** The closed look of every field in the controls, the craft's included. */
	const FIELD =
		'flex h-9 items-center gap-2 rounded-lg border border-border bg-background px-3 text-start text-sm font-medium transition-colors hover:bg-muted';
	let originOpen = $state(false);

	/** Bodies the origin search should not offer: the origin it would replace. */
	const originExclude = $derived(new Set([map.originId]));
	/** Bodies the target search should not offer: what is already drawn, and the
	 *  origin, which is never a destination. */
	const targetExclude = $derived(new Set([map.originId, ...data.visible]));

	/** Destinations on the map that the kernel could not route to. They are
	 *  simply absent from the drawing, so say so rather than leave a pick with
	 *  no visible effect. */
	const unrouted = $derived.by(() => {
		if (data.blank) return [];
		const routed = new Set(map.routes.map((route) => route.targetId));
		return data.visible.filter((id) => !routed.has(id));
	});

	/** Switch bodies on or off: the map is rewritten with the new set. */
	function setVisible(ids: readonly string[], on: boolean): void {
		const next = on
			? data.hidden.filter((id) => !ids.includes(id))
			: [...data.hidden, ...ids.filter((id) => !data.hidden.includes(id))];
		goto(pageHref(map.originId, next));
	}

	/** What to call a system: its body under the Sun, unless that body is not
	 *  on offer (the origin, say) and one moon stands alone. */
	function systemLabelId(system: { id: string; members: string[] }): string {
		if (system.members.includes(system.id) || system.members.length !== 1) return system.id;
		return system.members[0];
	}

	/** How much of a system is drawn: none, some, or all of it. */
	function systemState(members: readonly string[]): 'none' | 'some' | 'all' {
		const on = members.filter((id) => visible.has(id)).length;
		return on === 0 ? 'none' : on === members.length ? 'all' : 'some';
	}

	/** Whether the targets are anything but the default set. */
	const changed = $derived(data.hidden.length > 0 || data.extra.length > 0);
	let sheetPx = $state(132);
	let expanded = $state(new Set<string>());

	function toggleExpanded(id: string): void {
		const next = new Set(expanded);
		if (next.has(id)) next.delete(id);
		else next.add(id);
		expanded = next;
	}
</script>

{#snippet origin()}
	<!-- The origin picker outlives a failure: an origin the catalogue cannot
	     place routes nowhere, and changing it is the only way back. -->
	{#if searchEnabled}
		<!-- Search over the whole catalogue, with the bodies already drawn listed
		     under it: the usual origin still needs no typing. -->
		<div class="flex items-center gap-2 text-sm text-muted-foreground">
			<span id="nav-origin-label">{m.travel_from()}</span>
			<Popover.Root bind:open={originOpen}>
				<Popover.Trigger aria-labelledby="nav-origin-label" class="{FIELD} min-w-0 flex-1">
					<span dir="auto" class="min-w-0 flex-1 truncate text-foreground"
						>{name(map.originId)}</span
					>
					<ChevronDownIcon class="size-4 shrink-0 text-muted-foreground" />
				</Popover.Trigger>
				<Popover.Content
					align="start"
					sideOffset={6}
					class="w-[20rem] max-w-[calc(100vw-2rem)] gap-0 p-2"
				>
					<BodySearch
						label={m.travel_from()}
						excludeIds={originExclude}
						names={data.names}
						hrefFor={(id) => pageHref(id, data.hidden)}
						onNavigate={() => (originOpen = false)}
					>
						{#snippet browse()}
							<ScrollArea viewportClasses="max-h-56">
								<ul class="flex flex-col">
									{#each bodies as body (body.id)}
										<li>
											<a
												href={pageHref(body.id, data.hidden)}
												onclick={() => (originOpen = false)}
												aria-current={body.id === map.originId ? 'true' : undefined}
												dir="auto"
												class="block truncate rounded-md px-2 py-1.5 text-xs hover:bg-muted {body.id ===
												map.originId
													? 'bg-muted font-medium'
													: ''}"
											>
												{body.name}
											</a>
										</li>
									{/each}
								</ul>
							</ScrollArea>
						{/snippet}
					</BodySearch>
				</Popover.Content>
			</Popover.Root>
		</div>
	{:else}
		<label class="flex items-center gap-2 text-sm text-muted-foreground">
			{m.travel_from()}
			<select
				class="h-9 min-w-0 flex-1 rounded-lg border border-border bg-background px-3 text-sm font-medium text-foreground"
				value={map.originId}
				onchange={pickOrigin}
			>
				{#each bodies as body (body.id)}
					<option value={body.id}>{body.name}</option>
				{/each}
			</select>
		</label>
	{/if}
{/snippet}

{#snippet craftField()}
	<!-- What you are flying decides what the map can reach, so it sits under
	     the origin rather than among the targets. -->
	<div class="flex items-center gap-1">
		<!-- The field's trigger is full-width, so it needs a track of its own
		     to share the line with the button that clears it. -->
		<div class="min-w-0 flex-1">
			<VehicleField
				fullscreen={!wide.current}
				triggerClass="{FIELD} w-full"
				vehicles={offered}
				loaded={vehiclesReady}
				selected={craft}
				route={null}
				manifest={EMPTY_MANIFEST}
				passengers={0}
				departureMode="orbit"
				onSelect={pickCraft}
				open={craftOpen}
				onOpenChange={(next: boolean) => (craftOpen = next)}
			/>
		</div>
		{#if craft}
			<button
				type="button"
				class="text-muted-foreground hover:bg-accent hover:text-foreground shrink-0 rounded-md p-1.5 transition-colors"
				aria-label={m.delta_v_any_craft()}
				title={m.delta_v_any_craft()}
				onclick={() => pickCraft(null)}
			>
				<XIcon class="size-4" />
			</button>
		{/if}
	</div>
{/snippet}

{#snippet targets()}
	<div class="flex h-7 items-center gap-2">
		<h2 class="flex-1 text-[13px] font-semibold">{m.tab_targets()}</h2>
		{#if changed}
			<a
				class="text-xs text-muted-foreground hover:text-foreground"
				title={m.delta_v_reset_targets()}
				href={pageHref(map.originId, [], [])}
			>
				{m.delta_v_reset()}
			</a>
		{/if}
	</div>
	<!-- The list below is planets and large moons; any other destination is
	     found rather than browsed for. -->
	{#if searchEnabled}
		<BodySearch
			label={m.delta_v_add_target()}
			placeholder={m.delta_v_add_target()}
			autofocus={false}
			excludeIds={targetExclude}
			names={data.names}
			hrefFor={addTargetHref}
		/>
	{/if}
	<ul class="-ms-2 flex flex-col">
		{#each data.systems as system (system.id)}
			{@const state = systemState(system.members)}
			{@const open = expanded.has(system.id)}
			{@const labelId = systemLabelId(system)}
			<li>
				<div class="flex h-9 items-center gap-1">
					{#if system.members.length > 1}
						<button
							type="button"
							class="flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
							aria-expanded={open}
							aria-label={m.tab_members()}
							onclick={() => toggleExpanded(system.id)}
						>
							<ChevronRightIcon
								class="size-4 transition-transform {open ? 'rotate-90' : 'rtl:rotate-180'}"
							/>
						</button>
					{:else}
						<span class="size-7"></span>
					{/if}
					<label class="flex flex-grow cursor-pointer items-center gap-2.5 text-sm font-medium">
						<input
							type="checkbox"
							class="size-4 accent-foreground"
							checked={state === 'all'}
							indeterminate={state === 'some'}
							onchange={(e) => setVisible(system.members, e.currentTarget.checked)}
						/>
						<span
							class="size-2.5 rounded-full"
							style="background: {data.colors[labelId] ?? 'currentColor'}"
						></span>
						{system.members.length > 1 ? systemName(system.id) : name(labelId)}
					</label>
				</div>
				{#if open && system.members.length > 1}
					<!-- Under the system's name, a step in from its own checkbox. -->
					<ul class="mb-1 flex flex-col ps-[3.625rem]">
						{#each system.members as id (id)}
							<li>
								<label class="flex h-8 cursor-pointer items-center gap-2.5 text-sm">
									<input
										type="checkbox"
										class="size-4 accent-foreground"
										checked={visible.has(id)}
										onchange={(e) => setVisible([id], e.currentTarget.checked)}
									/>
									<span
										class="size-2.5 rounded-full"
										style="background: {data.colors[id] ?? 'currentColor'}"
									></span>
									{name(id)}
								</label>
							</li>
						{/each}
					</ul>
				{/if}
			</li>
		{/each}
	</ul>
{/snippet}

{#snippet notes()}
	{#if unrouted.length}
		<!-- A destination with no route is simply absent from the drawing, so a
		     pick that landed on one would otherwise look like nothing happened. -->
		<p class="mb-4 text-sm text-muted-foreground">
			{m.delta_v_no_route({ bodies: unrouted.map(name).join(', ') })}
		</p>
	{/if}
	{#if data.blank === 'failed'}
		<LoadError title={m.delta_v_error()} body={m.search_error_hint()} onretry={refreshAll} />
	{:else if data.blank}
		<p class="text-sm text-muted-foreground">
			{m.travel_unknown_orbit({ name: name(map.originId) })}
		</p>
	{:else if craft}
		<p class="text-muted-foreground mb-4 text-xs">
			<span class="cursor-help" title={m.delta_v_craft_note_hint()}>
				{m.delta_v_craft_note()}
			</span>
		</p>
	{/if}
{/snippet}

{#if wide.current}
	<div class="{SITE_GUTTER} flex items-start gap-12">
		<aside class="flex w-72 shrink-0 flex-col gap-3">
			<div class="flex flex-col gap-2.5">
				{@render origin()}
				{#if !data.blank}{@render craftField()}{/if}
			</div>
			{#if !data.blank}
				<div class="my-1 h-px bg-border"></div>
				{@render targets()}
			{/if}
		</aside>
		<div class="min-w-0 flex-1 pt-3">
			{@render notes()}
			{#if !data.blank}
				<SubwayDiagram drawing={rows} label={m.nav_delta_v()} />
			{/if}
		</div>
	</div>
{:else}
	<!-- Room under the map for the collapsed sheet to stand in, and no more:
	     the page's own foot would scroll blank space up from under it. -->
	<div style="padding-bottom: {sheetPx}px; margin-bottom: calc(-2.5rem - var(--safe-bottom))">
		<div class={SITE_GUTTER}>{@render notes()}</div>
		{#if !data.blank}
			<!-- The level names are pinned to the start edge while the map scrolls
			     under them, so the rungs are always named. -->
			<div class="flex">
				<div class="shrink-0">
					<SubwayDiagram drawing={strip.legend} fixed />
				</div>
				<div class="overflow-x-auto">
					<SubwayDiagram drawing={strip.map} fixed label={m.nav_delta_v()} />
				</div>
			</div>
		{/if}
	</div>
	<SubwaySheet label={m.nav_delta_v()} bind:collapsedPx={sheetPx}>
		{#snippet head()}
			<div class="flex flex-col gap-2.5">
				{@render origin()}
				{#if !data.blank}{@render craftField()}{/if}
			</div>
		{/snippet}
		{#if !data.blank}
			<div class="flex flex-col gap-3">
				<div class="h-px bg-border"></div>
				{@render targets()}
			</div>
		{/if}
	</SubwaySheet>
{/if}
