<!-- The surface maps, as pages inside Layers: the worlds with a choice, then the
     maps of one. -->
<script lang="ts">
	import CheckIcon from '@lucide/svelte/icons/check';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import { Button } from '#lib/components/ui/button/index.js';
	import { ScrollArea } from '#lib/components/ui/scroll-area/index.js';
	import { isCoarsePointer } from '#lib/device.ts';
	import { chosenMap, type MappedWorld, type SurfaceMapEntry } from '#lib/fetch/surface-maps.ts';
	import { formatNumber } from '#lib/format/quantities.ts';
	import * as m from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { getSettings } from '#lib/state/settings.svelte.ts';
	import SearchBox from '../detail/travel/SearchBox.svelte';
	import BackPill from '../search/BackPill.svelte';
	import {
		groupPlanet,
		groupWorlds,
		mapName,
		mapsByKind,
		matchWorld,
		observerLine,
		observerSubject
	} from './map-list';
	import { askNames, nameOf } from './names.svelte';

	interface Props {
		worlds: readonly MappedWorld[];
		onPicked?: () => void;
		onBack: () => void;
	}
	let { worlds, onPicked, onBack }: Props = $props();

	const settings = getSettings();
	const locale = getLocale();

	let world = $state.raw<MappedWorld | null>(null);
	let query = $state('');
	let input = $state<HTMLInputElement | null>(null);

	const changed = $derived(worlds.some((entry) => chosenMap(entry, settings.surfaceMaps)));
	const searching = $derived(query.trim().length > 0);
	const groups = $derived(groupWorlds(worlds, nameOf, locale));
	const hits = $derived(
		groups
			.flatMap((group) => group.worlds)
			.filter((entry) => matchWorld(entry, query.trim(), nameOf))
	);

	$effect(() => {
		askNames(
			worlds.flatMap(({ bodyId }) => [bodyId, groupPlanet(bodyId)].filter((id) => id !== undefined))
		);
	});
	$effect(() => {
		if (!world) return;
		const maps = [...(world.standard ? [world.standard] : []), ...world.choices];
		askNames(maps.flatMap((map) => (map.observers ?? []).map(observerSubject)));
	});

	// Autofocus is a desktop gesture: on touch it throws the keyboard over the list.
	$effect(() => {
		if (!isCoarsePointer()) input?.focus();
	});

	function pick(on: MappedWorld, map: SurfaceMapEntry): void {
		settings.setSurfaceMap(on.bodyId, map === on.standard ? null : map.id);
		onPicked?.();
	}
</script>

{#snippet header(label: string, count?: number)}
	<div
		class="bg-popover max-md:bg-background sticky top-0 z-[1] flex justify-between gap-2 px-2 pt-2 pb-1 text-2xs font-semibold tracking-[0.12em] text-muted-foreground uppercase rtl:text-xs rtl:tracking-normal"
	>
		<span>{label}</span>
		{#if count !== undefined}
			<span class="font-mono font-normal tracking-normal tabular-nums">{formatNumber(count)}</span>
		{/if}
	</div>
{/snippet}

{#snippet face(title: string, second: string)}
	<span class="min-w-0 flex-1">
		<span class="block truncate"><bdi>{title}</bdi></span>
		{#if second}
			<span class="text-muted-foreground block truncate text-xs leading-[14px]">{second}</span>
		{/if}
	</span>
{/snippet}

{#snippet worldRow(entry: MappedWorld)}
	{@const shown = chosenMap(entry, settings.surfaceMaps)}
	<button
		type="button"
		onclick={() => (world = entry)}
		class="hover:bg-muted flex min-h-11 w-full min-w-0 cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-start text-sm transition-colors md:min-h-0"
	>
		{@render face(nameOf(entry.bodyId), shown ? mapName(entry, shown) : '')}
		<span class="text-muted-foreground shrink-0 font-mono text-xs tabular-nums"
			>{formatNumber(entry.choices.length + (entry.standard ? 1 : 0))}</span
		>
		<ChevronRightIcon
			class="text-muted-foreground size-3.5 shrink-0 rtl:rotate-180"
			aria-hidden="true"
		/>
	</button>
{/snippet}

{#snippet mapRow(on: MappedWorld, map: SurfaceMapEntry)}
	{@const selected = map === (chosenMap(on, settings.surfaceMaps) ?? on.standard)}
	<button
		type="button"
		aria-pressed={selected}
		onclick={() => pick(on, map)}
		class="hover:bg-muted flex min-h-11 w-full min-w-0 cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-start text-sm transition-colors md:min-h-0 {selected
			? 'bg-muted'
			: ''}"
	>
		{@render face(mapName(on, map), observerLine(map, nameOf))}
		{#if selected}<CheckIcon class="size-3.5 shrink-0" aria-hidden="true" />{/if}
	</button>
{/snippet}

<div class="flex h-[640px] max-h-full min-h-0 flex-1 flex-col">
	<!-- The end padding is the room of the panel's close button. -->
	<div
		class="flex h-[60px] shrink-0 items-center gap-1 ps-3 pe-13 md:h-[42px] md:border-b md:border-border md:ps-2 md:pe-11"
	>
		{#if world}
			<BackPill label={nameOf(world.bodyId)} onclick={() => (world = null)} />
		{:else}
			<BackPill label={m.surface_maps_title()} onclick={onBack} />
			{#if changed}
				<Button
					variant="ghost"
					size="sm"
					class="text-muted-foreground ms-auto shrink-0 px-2 text-sm max-md:min-h-11"
					onclick={() => settings.resetSurfaceMaps()}
				>
					<!-- The outer span has the text size of the pill, so both share a baseline. -->
					<span><span class="text-xs">{m.delta_v_reset()}</span></span>
				</Button>
			{/if}
		{/if}
	</div>
	<div class="flex min-h-0 flex-1 flex-col gap-2 p-3 pt-0 md:p-2">
		{#if !world}
			<SearchBox
				bind:input
				bind:value={query}
				label={m.surface_maps_search()}
				class="shrink-0"
				dir="auto"
			/>
		{/if}
		{#key world}
			<ScrollArea
				class="flex min-h-0 flex-1 flex-col"
				viewportClasses="min-h-0 flex-1 [&>div]:pe-2.5"
			>
				{#if world}
					{#each mapsByKind(world) as group (group.label)}
						{#if group.label}{@render header(group.label)}{/if}
						{#each group.maps as map (map.id)}
							{@render mapRow(world, map)}
						{/each}
					{/each}
				{:else if searching}
					{#each hits as entry (entry.bodyId)}
						{@render worldRow(entry)}
					{:else}
						<p class="text-muted-foreground px-2 text-xs">{m.travel_search_empty()}</p>
					{/each}
				{:else}
					{#each groups as group (group.key)}
						{@render header(group.label, group.worlds.length)}
						{#each group.worlds as entry (entry.bodyId)}
							{@render worldRow(entry)}
						{/each}
					{/each}
				{/if}
			</ScrollArea>
		{/key}
	</div>
</div>
