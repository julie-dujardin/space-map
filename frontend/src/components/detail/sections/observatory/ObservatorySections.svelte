<script lang="ts">
	/** What an observatory, a ground station or a telescope is and found. Each
	 *  section shows where the index has its data, and names the kind of what
	 *  was found: the counts are of one kind each, never of all discoveries. */
	import { getContext } from 'svelte';
	import YearHistogramChart from '../../charts/YearHistogramChart.svelte';
	import PagedBarList from '../../charts/PagedBarList.svelte';
	import Link from '../kit/Link.svelte';
	import FoundList, { type FoundEntry } from './FoundList.svelte';
	import LightStrip from './LightStrip.svelte';
	import SignalMonths from './SignalMonths.svelte';
	import TelescopeList from './TelescopeList.svelte';
	import TelescopeSizes from './TelescopeSizes.svelte';
	import { PLOT_COLOURS } from '#lib/charts/kind-plot.ts';
	import { collectorOf, telescopePlot } from '#lib/charts/telescope-plot.ts';
	import {
		telescopesOf,
		type ObservatoryIndex,
		type ObservatoryPlace
	} from '#lib/fetch/nomenclature/observatories.ts';
	import * as m from '#lib/paraglide/messages.js';
	import type { AppState } from '#lib/state/app-state.svelte.ts';
	import type { FocusObject } from '#lib/state/focusable.ts';
	import { focusClick, focusHref } from '#lib/state/focus-link.ts';

	interface Props {
		id: string;
		place: ObservatoryPlace;
		index: ObservatoryIndex;
	}
	let { id, place, index }: Props = $props();

	const appState = getContext<AppState | undefined>('appState');
	const focusObject = getContext<FocusObject | undefined>('focusObject');

	let plot = $derived(telescopePlot(index, id));
	let telescopes = $derived(telescopesOf(index, id));
	let spacecraft = $derived(
		(place.signals?.spacecraft ?? []).map((s) => ({
			id: s.id,
			name: index.objects[s.id] ?? s.id,
			n: s.days
		}))
	);
	let exoplanets = $derived(
		(place.exoplanets ?? []).map((p): FoundEntry => {
			const name = index.objects[p.id] ?? p.id;
			return { key: p.id, id: p.id, name, label: name, year: p.year?.toString() ?? null };
		})
	);
	// The page of an asteroid tells of its moons.
	let moons = $derived(
		(place.moons ?? []).map((moon): FoundEntry => {
			const name = index.objects[moon.parent] ?? moon.parent;
			return {
				key: moon.id,
				id: moon.parent,
				name,
				label: m.observatory_moon_around({ asteroid: name }),
				year: moon.date?.slice(0, 4) ?? null,
				note: moon.shared ? m.observatory_moon_shared() : undefined
			};
		})
	);
</script>

{#if place.asteroids}
	<div class="flex flex-col gap-1">
		<h3 class="text-sm font-medium">{m.observatory_asteroids_found()}</h3>
		<div class="border-border/60 border-t"></div>
		<div class="pt-1">
			<YearHistogramChart histogram={place.asteroids.by_year} kind="asteroid" />
		</div>
	</div>
	<PagedBarList
		entries={place.asteroids.found_by}
		title={m.observatory_found_by()}
		unit={m.category_name_asteroids()}
		pageSize={5}
	>
		{#snippet label(e)}<span dir="auto" class="truncate">{e.name}</span>{/snippet}
	</PagedBarList>
{/if}
{#if plot}
	<TelescopeSizes
		title={collectorOf(place) === 'dish' ? m.telescope_plot_dishes() : m.telescope_plot_mirrors()}
		{plot}
		legend={[{ label: m.telescope_plot_others(), colour: PLOT_COLOURS.other }]}
		stepLabel={m.telescope_plot_largest()}
	/>
{/if}
{#if place.light?.length}
	<LightStrip light={place.light} />
{/if}
{#if place.signals && index.signals}
	<PagedBarList entries={spacecraft} title={m.dish_spacecraft_heard()} unit={m.dish_days_heard()}>
		{#snippet label(e)}
			<Link
				href={focusHref(appState, e.id, e.name)}
				onclick={focusClick(focusObject, e.id, e.name)}
				dir="auto"
				class="truncate">{e.name}</Link
			>
		{/snippet}
	</PagedBarList>
	<SignalMonths byMonth={place.signals.by_month} {...index.signals} />
{/if}
{#if exoplanets.length > 0}
	<FoundList title={m.observatory_exoplanets_found()} entries={exoplanets} />
{/if}
{#if moons.length > 0}
	<FoundList title={m.observatory_moons_found()} entries={moons} />
{/if}
{#if telescopes.length > 0}
	<TelescopeList {telescopes} />
{/if}
